"""Direct exact transformations and verification, without optimizer benchmarks."""
from contextlib import ExitStack, closing, nullcontext
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from lossless_verify import POLICY_VERSION, UnsupportedPDF, strict_parsing, validate_quick_input, verify_lossless
from pdf_runtime import (temporary_directory, RunBudget, TimeBudgetExceeded, DiskBudgetExceeded, filehash,
                         qpdf_identity, build_qpdf_candidate, check_qpdf, _run)
from rust_optimizer import FlpdfPacker, RustDirectBackend, backend_identity, configured_library


PDFJS_PAGE_CACHE_POLICY = 'page-cleanup-v1'


def acceptance_context(identity,optimizer='qpdf',budget=None,*,_rust=None,_packer=None):
    digest=hashlib.sha256();root=Path(__file__).resolve().parent
    names=['quick_lossless.py','lossless_verify.py','pdf_runtime.py','navigation.py']
    if optimizer=='adaptive':
        names+=['viewing_copy.py','handwriting.py','annotation_ink.py','geometry.py',
                'verification_worker.py','pdfjs_benchmark.mjs','tools/revision_pages.py','tools/normalize_boox.py','package-lock.json']
    rust_path = configured_library() if optimizer=='adaptive' else None
    packer = (_packer or FlpdfPacker.configured()) if optimizer=='adaptive' else None
    if rust_path is not None or packer is not None:
        names.append('rust_optimizer.py')
    for name in names:
        digest.update(name.encode())
        path=root/name
        digest.update(b'not shipped' if name=='package-lock.json' and not path.is_file() else path.read_bytes())
    context={'profile':'quick','policy':'direct-viewing-2' if optimizer=='adaptive' else POLICY_VERSION,
            'recipe':'inline-dedup-cleanup-pack-or-verified-snapshot' if optimizer=='adaptive' else 'preserve-encoded-streams',
            'optimizer':optimizer,
            'code_sha256':digest.hexdigest(),
            'qpdf_version':identity[1],'qpdf_sha256':identity[2],
            'pypdf_version':importlib.metadata.version('pypdf')}
    if optimizer=='adaptive':
        from viewing_copy import runtime_node
        node=runtime_node()
        runtime=_run([node,str(root/'pdfjs_benchmark.mjs'),'unused.pdf','1','preflight','1'],
                     30,budget,'renderer dependency check',capture_output=True,text=True,check=True,
                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        renderer=json.loads(runtime.stdout)
        if renderer['version']!='6.4.299':
            raise UnsupportedPDF('Direct optimization requires PDF.js 6.4.299. Run Setup Dependencies.cmd.')
        context.update(pdfium_version=importlib.metadata.version('pypdfium2'),
                       pillow_version=importlib.metadata.version('Pillow'),
                       node_sha256=filehash(node),renderer=renderer)
        if os.environ.get('PDF_PDFJS_BATCHED_GC') == '1':
            context['pdfjs_verifier_gc_interval'] = 4
        if os.environ.get('PDF_PDFJS_PAGE_CACHE') == '1':
            context['pdfjs_verifier_cache'] = PDFJS_PAGE_CACHE_POLICY
    if rust_path is not None:
        context['rust_backend'] = _rust.identity if _rust is not None else backend_identity(rust_path)
    if packer is not None:
        context['rust_packer'] = packer.identity
    return context


def direct_candidate(source,working,identity,budget,stage,report,*,static_ink=False,static_page_fallback=False,
                     _rust=None,_packer=None,_skip_packing=False):
    """One transformation chain; packing is a storage step, not a competitor."""
    from viewing_copy import build_candidate
    transformed=working/'direct.pdf'
    def generate():
        with strict_parsing():
            if static_page_fallback:
                return build_candidate(source,transformed,'direct-static' if static_ink else 'direct',
                                       static_page_fallback=True,budget=budget)
            return build_candidate(source,transformed,'direct-static' if static_ink else 'direct',budget=budget,_rust=_rust)
    manifest=stage('static handwriting, exact inlining, deduplication and cleanup' if static_ink
                   else 'exact inlining, deduplication and cleanup',generate)
    packed=working/'direct-packed.pdf';selected=transformed
    report['transformations']=manifest
    report['pipeline']=['exact supported inlining','safe deduplication','unreferenced-object cleanup','qpdf packing']
    if static_ink:report['pipeline'].insert(0,'consecutive static handwriting runs')
    if _skip_packing:
        report['pipeline'].pop()
        return transformed,manifest
    check=lambda:budget.check('packing equivalence',(working,))
    if _packer is not None:
        native = working/'rust-packed.pdf'

        def verify_native(path):
            proof = verify_lossless(transformed,path,check)
            check_qpdf(path,identity,budget)
            return proof

        proof = stage('try Rust packing', lambda: _packer.try_pack(transformed,native,budget,report,verify_native))
        if proof is not None:
            report['packing_verification'] = proof
            report['pipeline'][-1] = 'flpdf packing'
            return native,manifest
    try:
        stage('pack transformed copy',lambda:build_qpdf_candidate(transformed,packed,budget,identity,strict=True))
        if packed.stat().st_size<transformed.stat().st_size:
            report['packing_verification']=stage('verify lossless packing',lambda:verify_lossless(transformed,packed,check))
            selected=packed
        else:report['packing_skipped']='Packing did not shrink the transformed copy.'
    except (TimeBudgetExceeded,DiskBudgetExceeded):raise
    except Exception as exc:
        report['packing_skipped']='Retained the uncompressed transformed copy: '+str(exc)
    if 'packing' in report and selected == transformed:
        report['packing']['engine'] = 'unpacked'
    return selected,manifest


VERIFICATION_CHUNK_PAGE_THRESHOLD = 50
VERIFICATION_CHUNK_SIZE = 30


def verify_pdfjs_chunked(source, candidate, pages, allow_edges=False, budget=None, workers=None,
                          threshold=VERIFICATION_CHUNK_PAGE_THRESHOLD, chunk_size=VERIFICATION_CHUNK_SIZE,*,
                          _batched_gc=False,_page_cache=False):
    """Verify PDF.js appearance across pages, chunking into sequential batches when pages exceed threshold."""
    from viewing_copy import verify_pdfjs
    tuning = {'_batched_gc':True} if _batched_gc else {}
    if _page_cache:
        tuning['_page_cache'] = True
    total_pages = pages if isinstance(pages, int) else len(pages)
    if total_pages > threshold:
        all_records = []
        page_list = list(range(1, total_pages + 1)) if isinstance(pages, int) else list(pages)
        for i in range(0, len(page_list), chunk_size):
            chunk = page_list[i:i + chunk_size]
            if budget:
                budget.check('PDF.js appearance batch', (source, candidate))
            records = verify_pdfjs(
                source, candidate, chunk,
                allow_edges=allow_edges, budget=budget, workers=workers, total_pages=total_pages, **tuning
            )
            all_records.extend(records)
        all_records.sort(key=lambda row: row['page'])
        return all_records
    return verify_pdfjs(
        source, candidate, pages,
        allow_edges=allow_edges, budget=budget, workers=workers, total_pages=total_pages, **tuning
    )


def verify_direct(source,candidate,manifest,budget,working,stage,report,*,_source_reader=None,original_reader=None,
                  _saved_reader=None,_release_structural_readers=None,_rust=None):
    from viewing_copy import (verify_candidate,detail_crop,
                              VerificationSession,default_verification_workers)
    from verification_worker import page_comparisons
    workers=default_verification_workers()
    report['verification_workers']=workers
    def preserve():
        from tools.revision_pages import revision_evidence
        try:
            evidence,reused=revision_evidence(source,candidate,budget.checkpoint,report['acceptance_context'],
                                             lambda:budget.check('revision page matching',(working,)))
        except (TimeBudgetExceeded,DiskBudgetExceeded):
            raise
        except Exception as exc:
            evidence,reused={},set()
            report['revision_reuse_skipped']=str(exc)
        if evidence:
            report['revision_evidence']=evidence
        if reused:
            print(f'Reused exact 144-DPI comparisons for {len(reused)} unchanged page(s).',flush=True)
        with (original_reader(source) if original_reader else nullcontext()) as structural_reader:
            session=VerificationSession(source,working/'source-evidence',workers,budget,
                                        revision_evidence=(Path(candidate).absolute(),reused),paired=True,
                                        source_reader=structural_reader,_rust=_rust)
            try:return verify_candidate(source,candidate,manifest,allow_edges=False,full=True,session=session,
                                        _source_reader=_source_reader,_saved_reader=_saved_reader,
                                        _release_structural_readers=_release_structural_readers,_rust=_rust)
            finally:session.close(force=True)
    proof=stage('verify preserved content on every page',preserve)
    if not proof['exact']:raise ValueError('Direct optimization requires identical tested pixels.')
    pages=len(proof['pages'])
    context = report.get('acceptance_context', {})
    batched_gc = context.get('pdfjs_verifier_gc_interval')==4
    page_cache = context.get('pdfjs_verifier_cache')==PDFJS_PAGE_CACHE_POLICY
    report['pdfjs_all_pages']=stage('PDF.js appearance on every page',
        lambda:verify_pdfjs_chunked(source,candidate,pages,allow_edges=False,budget=budget,workers=workers,
                                    _batched_gc=batched_gc,_page_cache=page_cache))
    samples=sorted({1,(pages+1)//2,pages})
    def details():
        page,crop=detail_crop(source,samples)
        with page_comparisons(source,candidate) as compare:
            for sample in samples:
                budget.check('high-resolution and print verification',(working,))
                compare(sample-1,allow_edges=False,scale=4)
                compare(sample-1,allow_edges=False,print_mode=True)
            budget.check('detail verification',(working,))
            return {'sample_pages':samples,'detail_page':page,
                    'detail':compare(page-1,allow_edges=False,scale=8,crop=crop)}
    report['high_resolution_and_print']=stage('high-resolution and print verification',details)
    report['visual_checks']='passed: all-page PDFium/PDF.js and high-resolution/print/detail checks'
    proof.update(complete=True,policy=report.get('acceptance_context',{}).get('policy','direct-viewing-2'),rendering_performance='not measured',
                 browser_checks='not run',visual_checks=report['visual_checks'])
    return proof


def report_text(report):
    if report.get('transformations', {}).get('kind')=='direct-snapshot':
        treatment='Verified current-revision snapshot with no supported handwriting inlining opportunity.'
    elif report['optimizer']=='adaptive':
        treatment='Exact inlining, safe deduplication, current-document cleanup and compression.'
    else:
        treatment='Lossless compression only; all unreferenced objects retained.'
    lines=['# Direct viewing-copy report' if report['optimizer']=='adaptive' else '# Compression-only copy report','',f"Status: {report['status']}",
           f"Classification: {report['classification']}",f"Reason: {report.get('reason','All required checks passed.')}",
           f"Original: {report['source']}",f"Original bytes: {report['source_bytes']}",
           f"Candidate bytes: {report.get('candidate_bytes','not generated')}",
           f"Original SHA256: {report['source_sha256']}",
           f"Total elapsed time: {report['total_elapsed_seconds']:.3f}s",'',
           treatment,
           'Rendering performance: not measured. No rendering-speed benchmarks or candidate tournament.',
           'Visual checks: '+report['visual_checks']+'. Browser checks: '+report['browser_checks']+'.',
           ('Live annotations are not flattened; unreachable editor/recovery data may be omitted.' if report['optimizer']=='adaptive'
            else 'Verification: strict document graph, reference identities and stream bytes.'),
           'Unsupported or unresolved preservation prevents publication.','']
    lines.extend(f"- {row['stage']}: {row['wall_seconds']:.3f}s ({row['outcome']})" for row in report['stages'])
    if report.get('skip_verification'):
        lines=['# Unverified viewing copy','',f"Status: {report['status']}",
               f"{report['profile'].capitalize()} using {report['optimizer']}.",
               'Output verification and rendering benchmarks were skipped. Compare the copy with the original.',
               f"Original: {report['source']}",f"Original bytes: {report['source_bytes']}",
               f"Output bytes: {report['candidate_bytes']}",
               f"Total elapsed time: {report['total_elapsed_seconds']:.3f}s",'']
    if report.get('source_preparation'):
        preparation=report['source_preparation']
        lines.extend(('', f"Verified source snapshot ({preparation['policy']}).",
                      f"Snapshot SHA256: {preparation['output_sha256']}"))
    if report.get('revision_evidence'):
        pages=report['revision_evidence']['pdfium_pages_reused']
        lines.append(f"Prior exact 144-DPI page comparisons reused: {len(pages)}.")
    if 'rust_work' in report:
        work = report['rust_work']
        lines.extend(('', 'Rust processed ' + ', '.join(f"{work[key]:,} {label}" for key, label in (
            ('form_calls','Form calls'), ('ink_bodies','ink bodies'), ('arrays','exact numeric arrays'))) + '.'))
    if 'packing' in report:
        packing = report['packing']
        lines.extend(('', f"Packing engine: {packing['engine']}"))
        if 'fallback_reason' in packing:
            lines.append('flpdf declined: '+packing['fallback_reason'])
    return '\n'.join(lines)+'\n'


def optimize_quick(source,destination,expected_source_sha256=None,checkpoint=None,
                   time_budget_seconds=None,disk_budget_bytes=None,optimizer='adaptive',*,_reuse_snapshot_readers=False,
                   skip_verification=False,_profile='quick'):
    if optimizer not in {'adaptive','qpdf'} and not (skip_verification and _profile=='thorough' and optimizer=='pymupdf'):
        raise ValueError('Quick mode supports adaptive or qpdf.')
    source=Path(source).expanduser().absolute();destination=Path(destination).expanduser().absolute()
    if not source.is_file():raise ValueError('Input must be a PDF file.')
    targets=[destination,destination.with_suffix('.json'),destination.with_suffix('.md')]
    if any(p.exists() or p.is_symlink() for p in targets):
        raise FileExistsError('Output/report already exists. Choose a new filename.')
    if not destination.parent.is_dir():raise ValueError('The output folder does not exist.')
    for label,value in (('Time',time_budget_seconds),('Disk',disk_budget_bytes)):
        if value is not None and (not math.isfinite(value) or value<=0):
            raise ValueError(label+' budget must be finite and positive.')
    checkpoint=Path(checkpoint).absolute() if checkpoint else destination.with_suffix('.checkpoint')
    if checkpoint.is_symlink() or checkpoint.parent.resolve()!=destination.parent.resolve():
        raise ValueError('Checkpoint must stay beside the output and must not be a shortcut.')
    budget=RunBudget(time_budget_seconds,disk_budget_bytes,checkpoint)
    source_hash=filehash(source)
    if expected_source_sha256 is not None:
        if not re.fullmatch('[0-9a-fA-F]{64}',expected_source_sha256):
            raise ValueError('Expected source SHA256 must be 64 hexadecimal characters.')
        if source_hash!=expected_source_sha256.lower():raise ValueError('Original does not match the reviewed source hash.')
    report={'status':'no improvement','classification':'not processed','profile':_profile,'optimizer':optimizer,
            'source':str(source),'source_bytes':source.stat().st_size,'source_sha256':source_hash,
            'rendering_performance':'not measured','visual_checks':'not run','browser_checks':'not run',
            'stages':[]}
    if skip_verification:report.update(skip_verification=True,verification={'complete':False,'coverage':'skipped'})
    checkpoint.mkdir(exist_ok=True)
    state_folder=checkpoint/'quick'
    if state_folder.is_symlink():raise ValueError('Quick checkpoint must not be a shortcut.')
    state_folder.mkdir(exist_ok=True)
    def state(stage,status='running',report_sha256=None):
        target=state_folder/'state.json';temporary=state_folder/'.state.tmp'
        # Do not follow a planted checkpoint-file symlink.
        if target.is_symlink() or temporary.is_symlink():raise ValueError('Checkpoint file is a shortcut.')
        temporary.write_text(json.dumps({'schema':1,'status':status,'stage':stage,
            'profile':_profile,'source_sha256':source_hash,'stage_started':time.time(),
            'report_sha256':report_sha256}),encoding='utf-8')
        os.replace(temporary,target)
    def fresh_source():
        if filehash(source)!=source_hash:raise ValueError('Original changed during processing.')
    with (temporary_directory(prefix='pdf-quick-',dir=destination.parent) as temporary,
          ExitStack() as retained_readers):
        working=Path(temporary);candidate=working/'candidate.pdf'
        saved_snapshot_reader=None

        def retain_snapshot_reader(reader, scope):
            nonlocal saved_snapshot_reader
            retained_readers.enter_context(scope.pop_all())
            saved_snapshot_reader=reader

        def check():budget.check('quick lossless verification',(working,))
        def stage(name,operation):
            check();state(name);print('Stage: '+name,flush=True);started=time.monotonic()
            outcome='complete'
            try:return operation()
            except BaseException:
                outcome='failed';raise
            finally:
                report['stages'].append({'stage':name,'wall_seconds':time.monotonic()-started,'outcome':outcome})
        identity=None;candidate_hash=None;rust=None;packer=None
        try:
            normalize_source=False
            source_reader=None
            build_source=source
            with ExitStack() as inputs:
                if optimizer=='adaptive':
                    from tools.normalize_boox import (CLASSIC_INCREMENTAL_POLICY, UNREFERENCED_INDEX_HOLES_POLICY,
                                                      open_direct_input, snapshot_preparation)
                    reviewed_reader,normalize_source=stage('quick input checks',lambda:
                        inputs.enter_context(open_direct_input(source,budget)))
                    report['pages']=len(reviewed_reader.pages)
                    if normalize_source not in (CLASSIC_INCREMENTAL_POLICY, UNREFERENCED_INDEX_HOLES_POLICY):
                        inputs.close()
                elif _profile=='thorough':
                    from navigation import reader_for, validate_input
                    def thorough_input():
                        with closing(reader_for(source)) as reader:
                            validate_input(reader)
                            root=reader.trailer['/Root']
                            if '/AcroForm' in root and '/XFA' in root['/AcroForm']:
                                raise ValueError('XFA PDF forms are unsupported. Keep using the original.')
                            return len(reader.pages)
                    report['pages']=stage('quick input checks',thorough_input)
                else:
                    report['pages']=stage('quick input checks',lambda:validate_quick_input(source))
                if not skip_verification or optimizer=='qpdf' or normalize_source:
                    identity=stage('qpdf preflight',lambda:qpdf_identity(budget))
                    if identity[1]!='qpdf version 12.4.2':
                        raise UnsupportedPDF('Quick mode is qualified with qpdf 12.4.2; restore the bundled runtime.')
                if importlib.metadata.version('pypdf')!='6.10.0':
                    raise UnsupportedPDF('Quick mode requires pypdf 6.10.0. Run Setup Dependencies.cmd.')
                rust_path = configured_library() if optimizer=='adaptive' else None
                if rust_path is not None:
                    rust = stage('Rust backend preflight', lambda: RustDirectBackend(rust_path))
                if not skip_verification:
                    packer = FlpdfPacker.configured() if optimizer=='adaptive' else None
                    report['acceptance_context']=stage('renderer and policy context',lambda:acceptance_context(
                        identity,optimizer,budget,_rust=rust,_packer=packer))
                if normalize_source:
                    build_source=working/'current.pdf'
                    normalize,source_reader=snapshot_preparation(normalize_source,reviewed_reader,
                        retain_snapshot_reader=retain_snapshot_reader if _reuse_snapshot_readers else None)
                    preparation=stage('verify current-revision snapshot',lambda:
                        normalize(source,build_source,identity=identity,budget=budget,expected_source_sha256=source_hash))
                    if saved_snapshot_reader is not None:
                        retained_readers.enter_context(inputs.pop_all())
                    preparation.pop('path',None)
                    report['source_preparation']=preparation
            manifest=None
            if optimizer=='adaptive':
                preparation=report.get('source_preparation',{})
                if preparation.get('snapshot_has_inline_opportunity') is False:
                    candidate=build_source
                    manifest={'kind':'direct-snapshot','inlined_form_calls':0}
                    report['transformations']=manifest
                    report['pipeline']=['verified current-revision snapshot']
                else:
                    packing_options={'_skip_packing':True} if skip_verification else {}
                    candidate,manifest=direct_candidate(build_source,working,identity,budget,stage,report,_rust=rust,
                                                        _packer=packer,**packing_options)
            elif optimizer=='qpdf':stage('quick compression',lambda:build_qpdf_candidate(source,candidate,budget,identity,strict=True))
            else:
                from viewing_copy import pack_pymupdf
                stage('quick compression',lambda:pack_pymupdf(source,candidate))
            check()
            report['candidate_bytes']=candidate.stat().st_size
            if skip_verification:
                if not report['candidate_bytes']:raise ValueError('The optimizer produced an empty PDF.')
                candidate_hash=filehash(candidate)
                report.update(status='unverified',classification='unverified copy',output=str(destination),
                              output_sha256=candidate_hash)
            elif report['candidate_bytes']<report['source_bytes']:
                if report.get('packing', {}).get('engine') == 'flpdf':
                    candidate_hash=filehash(candidate)
                    if candidate_hash != report['packing']['verified_sha256']:
                        raise ValueError('The Rust-packed candidate changed after the qpdf syntax check.')
                else:
                    stage('qpdf validity check',lambda:check_qpdf(candidate,identity,budget))
                    candidate_hash=filehash(candidate)
                if manifest and manifest.get('kind')=='direct-snapshot' and candidate_hash!=preparation['output_sha256']:
                    raise ValueError('Verified snapshot changed before acceptance.')
                if optimizer=='adaptive':
                    if saved_snapshot_reader is not None:
                        fresh_source()
                        with saved_snapshot_reader.stream.getbuffer() as data:
                            if hashlib.sha256(data).hexdigest()!=candidate_hash:
                                raise ValueError('Retained snapshot reader does not match the verified copy.')
                        source_reader=lambda _: nullcontext(reviewed_reader)
                        report['acceptance_context']['snapshot_readers_reused']=True
                    report['verification']=verify_direct(source,candidate,manifest,budget,working,stage,report,
                                                         original_reader=source_reader,_saved_reader=saved_snapshot_reader,
                                                         _release_structural_readers=retained_readers.close
                                                         if saved_snapshot_reader is not None else None,_rust=rust)
                else:report['verification']=stage('lossless graph verification',lambda:verify_lossless(source,candidate,check))
                fresh_source()
                if filehash(candidate)!=candidate_hash:raise ValueError('Candidate changed during verification.')
                report.update(status='optimized',classification='smaller-lossless',output=str(destination),
                              output_sha256=candidate_hash)
            else:
                report.update(classification='no size benefit',reason='The compression candidate was not smaller.')
        except (TimeBudgetExceeded,DiskBudgetExceeded):
            raise
        except Exception as exc:
            if skip_verification:raise
            report.update(status='no improvement',classification='unsupported verification' if isinstance(exc,UnsupportedPDF)
                          else 'verification failed',reason=str(exc))
        finally:
            retained_readers.close()
            if rust is not None:
                report['rust_work'] = dict(rust.counts)
        check();fresh_source();created=[]
        try:
            def publish():
                if report['status'] not in {'optimized','unverified'}:return
                if rust is not None:rust.check_identity()
                if packer is not None:packer.check_identity()
                with destination.open('xb') as output:
                    created.append(destination)
                    with candidate.open('rb') as verified:shutil.copyfileobj(verified,output)
                if filehash(destination)!=candidate_hash:raise ValueError('Published copy failed its checksum.')
                fresh_source();check()
            stage('publication',publish)
            report['total_elapsed_seconds']=time.monotonic()-budget.started
            for suffix,body in (('.json',json.dumps(report,indent=2)),('.md',report_text(report))):
                fresh_source();target=destination.with_suffix(suffix)
                with target.open('x',encoding='utf-8') as output:
                    created.append(target);output.write(body)
            fresh_source();check()
            state('complete',report['status'],filehash(destination.with_suffix('.json')))
        except BaseException:
            for target in created:target.unlink(missing_ok=True)
            raise
    print(f"Quick lossless result: {report['classification']}",flush=True)
    return report['source_bytes'],destination.stat().st_size if report['status'] in {'optimized','unverified'} else report['source_bytes']
