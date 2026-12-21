"""Build, verify and benchmark optional vector viewing copies."""
import gc
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import partial
import hashlib
import importlib.metadata
import json
import logging
import os
import re
from pathlib import Path
import shutil
import statistics
import subprocess
import time
from threading import get_ident
import sys
import multiprocessing
from PIL import ImageChops, ImageFilter, ImageStat
from pypdf import PdfWriter
from pypdf.generic import NameObject, IndirectObject
import pypdfium2 as pdfium
from navigation import navigation_fingerprint, reader_for, validate_input
from annotation_ink import flatten_ink, consolidate_ink, verify_flattened, verify_consolidated
from geometry import page_signature
from tools.evidence_cache import EvidenceCache
import verification_worker
from pdf_runtime import (filesystem_path, temporary_directory, RunBudget, TimeBudgetExceeded, DiskBudgetExceeded, _run,
                         filehash, qpdf_identity as _qpdf_identity, build_qpdf_candidate)
from verification_worker import DeltaAccumulator, bitmap_size, halo, page_delta, render_rows


CHECKPOINT_SCHEMA = 1
CHECKPOINT_CODE = ('viewing_copy.py','handwriting.py','annotation_ink.py','geometry.py',
                   'navigation.py','browser_check.py','pdfjs_benchmark.mjs','browser_harness.html',
                   'verification_worker.py','tools/evidence_cache.py','pdf_runtime.py')


def _version(distribution):
    try:return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:return 'unavailable'


def _code_hash():
    digest=hashlib.sha256();root=Path(__file__).resolve().parent
    for name in CHECKPOINT_CODE:
        data=(root/name).read_bytes();digest.update(name.encode());digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def _context(operation,source_hash,candidate_hash,renderer,renderer_version,details):
    return {'operation':operation,'source_sha256':source_hash,'candidate_sha256':candidate_hash,
            'page':None,'crop':None,'renderer':renderer,'renderer_version':renderer_version,
            'geometry':None,'resolution':details,'background':None,'thresholds':None,
            'metric_version':f'production-{CHECKPOINT_SCHEMA}'}


def _store_candidate(cache,context,path):
    payload=cache.store_file(context,path)
    digest=filehash(payload)
    if filehash(path)!=digest:
        Path(path).unlink();shutil.copyfile(payload,path)
    return digest


def render(path,index,scale=2,crop=None,print_mode=False):
    with pdfium.PdfDocument(path) as doc:
        doc.init_forms();page=doc[index]
        try:
            kwargs={'scale':scale,'draw_annots':True}
            if crop:kwargs['crop']=crop
            if print_mode:kwargs['optimize_mode']='print'
            bitmap=page.render(**kwargs)
            try:return bitmap.to_pil().convert('RGB')
            finally:bitmap.close()
        finally:page.close()


def logical_cpu_count():
    return os.cpu_count() or 1


def default_verification_workers():
    return min(2, logical_cpu_count())


def estimated_verification_ram(workers):
    return 4*1024**3 + workers*512*1024**2


def verification_resources(requested=None):
    logical = logical_cpu_count()
    effective = default_verification_workers() if requested is None else requested
    if not isinstance(effective, int) or isinstance(effective, bool) or not 1 <= effective <= logical:
        raise ValueError(f'Verification workers must be an integer from 1 through {logical}.')
    return {'requested_workers': requested, 'effective_workers': effective,
            'logical_cpu_count': logical, 'estimated_ram_bytes': estimated_verification_ram(effective)}


class VerificationSession:
    def __init__(self, source, directory, workers, budget=None, revision_evidence=None, *, paired=False, source_reader=None,
                 _rust=None):
        from verification_worker import compare_page, compare_paired_page, render_source
        self.source = Path(source).absolute();self.directory = filesystem_path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._owns_reader = source_reader is None
        self.reader = reader_for(self.source) if self._owns_reader else source_reader;self.budget = budget
        self._render_source = render_source;self._compare_page = compare_page
        self._compare_paired_page = compare_paired_page if paired else None
        self.revision_evidence = revision_evidence
        self._rust = _rust
        self.pool = ProcessPoolExecutor(max_workers=workers,
                                        mp_context=multiprocessing.get_context('spawn'))
        self.signatures = {};self.stats = {'source_renders_created': 0,
                                           'source_renders_reused': 0,
                                           'source_signatures_created': 0,
                                           'source_signatures_reused': 0}

    def signature(self, index, normalization=False):
        key = index, bool(normalization)
        if key in self.signatures:
            self.stats['source_signatures_reused'] += 1
            return self.signatures[key]
        value = page_signature(self.reader, index, normalization, _rust=self._rust)
        self.signatures[key] = value;self.stats['source_signatures_created'] += 1
        return value

    def _source_path(self, index, scale=2, crop=None, print_mode=False):
        settings = json.dumps([index, scale, crop, print_mode], separators=(',', ':'))
        return self.directory / (hashlib.sha256(settings.encode()).hexdigest() + '.png')

    def compare(self, candidate, pages, allow_edges=False, scale=2, crop=None, print_mode=False):
        requested = pages
        reused = set()
        if (self.revision_evidence and self.revision_evidence[0] == Path(candidate).absolute() and
                not allow_edges and scale == 2 and crop is None and not print_mode):
            reused = self.revision_evidence[1].intersection(pages)
            pages = [index for index in pages if index not in reused]
        try:
            if self._compare_paired_page is not None:
                # Direct compares one candidate; it can render both strips without saving PNGs.
                results = [self.pool.submit(self._compare_paired_page,
                           (str(self.source), str(candidate), index, allow_edges, scale, crop, print_mode))
                           for index in pages]
            else:
                source_paths = [self._source_path(index, scale, crop, print_mode) for index in pages]
                missing = [(index, path) for index, path in zip(pages, source_paths) if not path.exists()]
                futures = [self.pool.submit(self._render_source,
                           (str(self.source), index, str(path), scale, crop, print_mode))
                           for index, path in missing]
                for future in futures:
                    future.result(timeout=self.budget.timeout(300) if self.budget else 300)
                    self.stats['source_renders_created'] += 1
                    if self.budget:self.budget.check('source rendering reuse', (self.directory,))
                self.stats['source_renders_reused'] += len(pages) - len(missing)
                results = [self.pool.submit(self._compare_page,
                           (str(path), str(candidate), index, allow_edges, scale, crop, print_mode))
                           for index, path in zip(pages, source_paths)]
            ordered = []
            for future in results:
                ordered.append(future.result(timeout=self.budget.timeout(300) if self.budget else 300))
                if self._compare_paired_page is not None:
                    self.stats['source_renders_created'] += 1
                    if self.budget:self.budget.check('paired page verification', (self.directory,))
            if len(ordered) != len(pages) or [row.get('page') for row in ordered] != [i + 1 for i in pages]:
                raise ValueError('Verification worker returned missing or unordered page evidence.')
            if not reused:
                return ordered
            rows = {row['page'] - 1: row for row in ordered}
            return [({'page': index + 1, 'exact': True, 'peak': 0, 'mean': 0, 'reused_revision': True}
                     if index in reused else rows[index]) for index in requested]
        except BaseException:
            self.close(force=True)
            raise

    def close(self, force=False):
        pool = getattr(self, 'pool', None)
        if pool is not None:
            self.pool = None
            if force:
                for process in (getattr(pool, '_processes', None) or {}).values():
                    if process.is_alive():process.terminate()
            pool.shutdown(wait=True, cancel_futures=True)
        stream=getattr(getattr(self,'reader',None),'stream',None)
        if stream and self._owns_reader and hasattr(stream,'close'):stream.close()
        self.reader = None
        gc.collect()

    def __enter__(self):return self
    def __exit__(self, exc_type, _exc, _tb):self.close(force=exc_type is not None)
    def __del__(self):self.close(force=True)


def visual_delta(a,b,allow_edges=False):
    if a.size!=b.size:raise ValueError('Rendered page dimensions changed.')
    delta=DeltaAccumulator(allow_edges);delta.add(a,b,(0,a.height))
    return delta.result()


def detail_crop(source,pages):
    best=None
    with pdfium.PdfDocument(source) as document:
        document.init_forms()
        for number in pages:
            page=document[number-1]
            try:
                width,height=bitmap_size(page);side=min(192,width,height)
                ys=sorted(set(range(0,height-side+1,side))|{height-side})
                xs=sorted(set(range(0,width-side+1,side))|{width-side})
                per=max(1,verification_worker.STRIP_PIXELS//(width*side))
                for group in (ys[i:i+per] for i in range(0,len(ys),per)):
                    low,high=halo(group[0],group[-1]+side,height)
                    with render_rows(page,(low,high),height) as image:
                        ink=image.convert('L').point(lambda p:255 if p<250 else 0)
                        edges=ImageChops.subtract(ink.filter(ImageFilter.MaxFilter(3)),ink.filter(ImageFilter.MinFilter(3)))
                        for y in group:
                            for x in xs:
                                with edges.crop((x,y-low,x+side,y-low+side)) as tile:score=sum(ImageStat.Stat(tile).sum)
                                if best is None or score>best[0]:best=(score,number,(x/2,(height-y-side)/2,(width-x-side)/2,y/2))
            finally:page.close()
    if not best:raise ValueError('No page available for high-resolution acceptance.')
    return best[1],best[2]


def verify_candidate(source,candidate,manifest,allow_edges=False,full=True,session=None,*,_source_reader=None,
                     _saved_reader=None,_release_structural_readers=None,_rust=None):
    if allow_edges and (manifest.get('ink_runs') or manifest.get('kind') == 'direct-static'):
        raise ValueError('Static handwriting requires exact appearance checks.')
    before=session.reader if session else reader_for(source)
    after=reader_for(candidate) if _saved_reader is None else _saved_reader
    if before.is_encrypted:raise ValueError('Protection/page count changed.')
    page_count=len(before.pages)
    if page_count!=len(after.pages):raise ValueError('Protection/page count changed.')
    excluded={int(k):v for k,v in manifest.get('converted',{}).items()}
    run_source, run_output = {}, {}
    if manifest.get('ink_runs'):
        from annotation_ink import verify_ink_runs
        from lossless_verify import strict_parsing, strict_reader
        with strict_parsing(), (_source_reader or strict_reader)(source) as original, strict_reader(candidate) as saved:
            run_source, run_output = verify_ink_runs(original, saved, manifest)
    fingerprint = navigation_fingerprint if _rust is None else partial(navigation_fingerprint, _graph_type=_rust.graph)
    signature = page_signature if _rust is None else partial(page_signature, _rust=_rust)
    if fingerprint(before,run_source or excluded)!=fingerprint(after,run_output):
        raise ValueError('Navigation, retained annotations or catalog data changed; candidate rejected.')
    if manifest.get('consolidated'):verify_consolidated(after,manifest)
    else:verify_flattened(after,manifest.get('evidence',[]))
    pages=list(range(page_count)) if full else sorted({0,min(6,page_count-1),min(28,page_count-1)})
    exact=True;deltas=[]
    for index in pages:
        a,b=before.pages[index],after.pages[index]
        if index in excluded:
            commands=manifest.get('page_commands',{})
            expected=commands.get(index,commands.get(str(index)))
            if expected and hashlib.sha256(b.get_contents().get_data()).hexdigest()!=expected:
                raise ValueError('Converted page placement or drawing order changed.')
            content=a.get_contents();old=content.get_data() if content is not None else b''
            if not b.get_contents().get_data().startswith(b'q\n'+old+b'\nQ\n'):
                raise ValueError('Original page commands changed during annotation conversion.')
            names=[e['target'] for e in manifest['evidence'] if e['page']==index]
            if manifest.get('consolidated'):names.extend(c['name'] for c in manifest['consolidated'] if c['page']==index)
            old_sig=session.signature(index) if session else signature(before,index)
            new_sig=signature(after,index,excluded_names=names)
            if old_sig[1:]!=new_sig[1:]:raise ValueError('Original drawing/text/image resources changed.')
        else:
            old_sig=session.signature(index,allow_edges) if session else signature(before,index,allow_edges)
            if old_sig!=signature(after,index,allow_edges):
                raise ValueError(f'Page {index+1}: saved handwriting/resource geometry changed.')
        if not session:
            delta=page_delta(source,candidate,index,allow_edges)
            exact &= delta['exact'];deltas.append({'page':index+1,**delta})
        if not session:print(f'Verified vector content/navigation/appearance: {index+1}/{page_count}',flush=True)
    missing=getattr(before,'missing_optional_content',[])
    if session:
        if _release_structural_readers is not None:
            _release_structural_readers()
            gc.collect()
        deltas=session.compare(candidate,pages,allow_edges)
        exact=all(delta['exact'] for delta in deltas)
        for index in pages:
            print(f'Verified vector content/navigation/appearance: {index+1}/{page_count}',flush=True)
    if not session:del before
    del after;gc.collect()
    result = {'exact':exact,'pages':deltas,'normalized_missing_OC':missing,'full':full,
              'checks':{'navigation':True,'ordered_geometry_and_resources':True,'pdfium_144_dpi':True}}
    if manifest.get('kind') == 'direct-static':
        result['checks']['source_bound_static_runs'] = True
        result['static_ink'] = {'converted_strokes': manifest['count'], 'runs': len(manifest['ink_runs']),
                                'retained_barriers': len(manifest['barriers'])}
    return result


def runtime_node():
    explicit=os.environ.get('PDF_NODE')
    bundled=Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe'
    requested=explicit or (str(bundled) if bundled.is_file() else 'node')
    node=shutil.which(requested) or (requested if Path(requested).is_file() else None)
    if not node:raise ValueError('Node.js is missing. Run Setup Dependencies.cmd, then try again.')
    return str(Path(node).resolve())


def node_identity(node,budget=None):
    version=_run([node,'--version'],30,budget,'Node.js version check',capture_output=True,text=True,
                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if version.returncode:raise ValueError('Node.js version check failed: '+version.stderr[-500:])
    return {'path':node,'version':version.stdout.strip(),'sha256':filehash(node)}


def qpdf_identity(budget=None):
    return _qpdf_identity(budget,root=Path(__file__).resolve().parent)


def benchmark_worker(path,page,mode,width=1404,budget=None,node=None):
    command=[node or runtime_node(),str(Path(__file__).with_name('pdfjs_benchmark.mjs')),str(Path(path).absolute()),str(page),mode,str(width)]
    child=_run(command,300,budget,'PDF.js benchmark',capture_output=True,text=True,
               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if child.returncode:raise ValueError('PDF.js benchmark failed: '+child.stderr[-1500:])
    return json.loads(child.stdout.strip().splitlines()[-1])


def benchmark_pages(source):
    reader=reader_for(source);cache={};active=set()
    def cost(stream):
        stream=stream.get_object()
        key=id(stream)
        if key in cache:return cache[key][1]
        if key in active:raise ValueError('Cyclic drawing graph in density measurement.')
        active.add(key)
        data=stream.get_data();total=len(data)
        resources=stream.get('/Resources',{})
        if hasattr(resources,'get_object'):resources=resources.get_object()
        objects=resources.get('/XObject',{})
        if hasattr(objects,'get_object'):objects=objects.get_object()
        for name in re.findall(rb'/([^\s/]+)\s+Do\b',data):
            child=objects.get('/'+name.decode('latin1'))
            if child is not None:
                child=child.get_object()
                if child.get('/Subtype')=='/Form':total+=cost(child)
                elif child.get('/Subtype')=='/Image':
                    total+=int(child.get('/Width',0))*int(child.get('/Height',0))
        active.remove(key);cache[key]=(stream,total)
        if hasattr(stream,'decoded_self'):stream.decoded_self=None
        return total
    density=[]
    for page in reader.pages:
        content=page.get_contents()
        if content is not None:
            content[NameObject('/Resources')]=page.get('/Resources',{})
        value=cost(content) if content is not None else 0
        for ref in (page['/Annots'] if '/Annots' in page else []):
            appearance=ref.get_object().get('/AP',{}).get('/N')
            if appearance is not None and hasattr(appearance.get_object(),'get_data'):value+=cost(appearance)
        density.append(value)
    count=len(density)
    complex_pages=[index+1 for index in sorted(range(count),key=lambda index:density[index],reverse=True)
                   if index][:3]
    return sorted([1]+complex_pages)


def benchmarks(paths,pages,runs=3,results=None,checkpoint=None,budget=None,node=None):
    results=[] if results is None else results
    def measure(path,page,mode,run):
        if any(Path(r['file'])==Path(path).absolute() and r['page']==page and r['mode']==mode and r['run']==run+1 for r in results):return
        if budget:budget.check('timing',paths)
        record=benchmark_worker(path,page,mode,budget=budget,node=node);record['run']=run+1;results.append(record)
        if checkpoint:checkpoint(results)
    for page in pages:
        for run in range(runs):
            for path in (paths if run%2==0 else list(reversed(paths))):
                measure(path,page,'render',run)
                if run==0:measure(path,page,'prepare',run)
                print(f'Benchmarked {Path(path).name}, page {page}, run {run+1}/{runs}',flush=True)
    # Re-run the complete comparison if three samples vary substantially.
    if runs==3:
        values={}
        for r in results:
            if r['mode']=='render':values.setdefault((r['file'],r['page']),[]).append(r['cold']['cpu'])
        if any(max(v)>min(v)*1.25 for v in values.values()):
            for page in pages:
                for run in [3,4]:
                    for path in (paths if run%2==0 else list(reversed(paths))):
                        measure(path,page,'render',run)
                        print(f'Noise check: {Path(path).name}, page {page}, run {run+1}/5',flush=True)
    return results


def pdfjs_heap_args(workers=1):
    from batch_workflow import system_resources
    available=system_resources()['available_ram_bytes']
    # Leave half of available RAM for native canvases, PDF buffers and other work.
    mib=min(8192,available//(2*workers*1024**2)) if available else 0
    return [f'--max-old-space-size={mib}'] if mib>4096 else []


def verify_pdfjs_page(source,candidate,page,allow_edges=False,budget=None,node=None):
    command=[node or runtime_node(),*pdfjs_heap_args(),'--expose-gc',str(Path(__file__).with_name('pdfjs_benchmark.mjs')),str(source),str(page),'compare','1404',str(candidate)]
    if allow_edges:command.append('edges')
    child=_run(command,300,budget,f'PDF.js page {page} acceptance',capture_output=True,text=True,
               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if child.returncode:
        rows=child.stdout.strip().splitlines()
        try:row=json.loads(rows[-1]) if rows else {}
        except ValueError:row={}
        if (child.returncode==1 and isinstance(row,dict) and row.get('page')==page and
                row.get('ok') is False and row.get('exact') is False and not row.get('error') and
                not child.stderr.strip()):
            raise verification_worker.AppearanceMismatch(f'PDF.js page {page} changed: '+rows[-1])
        raise ValueError(f'PDF.js page {page} changed: '+child.stdout[-500:]+child.stderr[-500:])
    return json.loads(child.stdout.strip().splitlines()[-1])


def verify_pdfjs(source,candidate,count,allow_edges=False,budget=None,node=None,workers=None,total_pages=None,*,
                 collect_mismatches=False,_batched_gc=False,_page_cache=False):
    if isinstance(count, int):
        page_numbers = list(range(1, count + 1))
        display_total = total_pages or count
    else:
        page_numbers = list(count)
        display_total = total_pages or len(page_numbers)
    if not page_numbers:
        return []
    workers=min(len(page_numbers),verification_resources(workers)['effective_workers'])
    heap_args=pdfjs_heap_args(workers)
    if heap_args:print(f'PDF.js verification: {workers} workers, {heap_args[0]} MiB per worker.',flush=True)
    groups=[page_numbers[start::workers] for start in range(workers)]
    processes=[]
    def run_group(child,pages):
        if budget:budget.check('final PDF.js acceptance',(source,candidate))
        try:
            output,error=child.communicate(''.join(f'{page}\n' for page in pages),
                                           timeout=budget.timeout(300*len(pages)) if budget else 300*len(pages))
        except subprocess.TimeoutExpired as exc:
            child.terminate();child.wait()
            raise ValueError('PDF.js verification worker timed out.') from exc
        if child.returncode:raise ValueError('PDF.js verification worker failed: '+error[-1500:])
        if _page_cache:
            for line in error.splitlines():
                if line.startswith('PDF.js page cache disabled after memory pressure'):
                    print(line,flush=True)
        if budget:budget.check('final PDF.js acceptance',(source,candidate))
        rows=[]
        for line in output.splitlines():
            try:row=json.loads(line)
            except ValueError:continue
            if 'page' in row:rows.append(row)
        if len(rows)!=len(pages):raise ValueError('PDF.js verification worker returned a missing result.')
        for row in rows:
            if row.get('error') or type(row.get('ok')) is not bool:
                raise ValueError(f"PDF.js page {row.get('page')} failed: {row.get('error','invalid comparison result')}")
            if not row['ok'] and not collect_mismatches:
                raise verification_worker.AppearanceMismatch(f"PDF.js page {row['page']} changed: appearance guard failed")
        return rows
    try:
        for _group in groups:
            command=[node or runtime_node(),*heap_args,'--expose-gc',str(Path(__file__).with_name('pdfjs_benchmark.mjs')),
                     str(source),str(candidate),'compare-worker','1404']
            if allow_edges:command.append('edges')
            if _batched_gc:command.append('batched-gc')
            if _page_cache:command.append('page-cache')
            processes.append(subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                               stderr=subprocess.PIPE,text=True,
                                               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
        pool=ThreadPoolExecutor(max_workers=workers)
        futures=[pool.submit(run_group,child,group) for child,group in zip(processes,groups)]
        try:records=[row for future in futures for row in future.result()]
        except BaseException:
            for child in processes:
                if child.poll() is None:child.terminate()
            pool.shutdown(wait=True,cancel_futures=True)
            raise
        pool.shutdown(wait=True)
    except BaseException as exc:
        for child in processes:
            if child.poll() is None:child.terminate()
        for child in processes:child.wait()
        if isinstance(exc,ValueError) and any(marker in str(exc).lower() for marker in
                             ('heap limit','out of memory','allocation failed')):
            print('PDF.js worker exhausted memory; retrying all pages in fresh sequential processes.',flush=True)
            records=[]
            for page in page_numbers:
                try:row=verify_pdfjs_page(source,candidate,page,allow_edges,budget,node)
                except verification_worker.AppearanceMismatch as mismatch:
                    if not collect_mismatches:raise
                    records.append({'page':page,'ok':False,'exact':False,'reason':str(mismatch)})
                    continue
                if row.get('page')!=page or row.get('error') or not row.get('ok'):
                    raise ValueError(f'PDF.js page {page} failed isolated acceptance.') from exc
                records.append(row)
                print(f'PDF.js appearance verified: {page}/{display_total}',flush=True)
            return records
        raise
    records.sort(key=lambda row:row['page'])
    if [row['page'] for row in records]!=sorted(page_numbers):
        raise ValueError('PDF.js verification results were missing or duplicated.')
    for page in page_numbers:print(f'PDF.js appearance verified: {page}/{display_total}',flush=True)
    return records


def medians(results,path):
    records=[r for r in results if Path(r['file'])==Path(path).absolute() and r['mode']=='render']
    values={}
    for page in sorted({r['page'] for r in records}):
        rows=[r for r in records if r['page']==page]
        values[page]={key:statistics.median(r[stage][metric] for r in rows)
                      for key,stage,metric in [('cpu','cold','cpu'),('cold','cold','wall'),('cached','cached','wall')]}
    return values


def choose_candidate(source,candidates,results):
    baseline=medians(results,source);base_cpu=sum(v['cpu'] for v in baseline.values())
    eligible=[]
    for candidate in candidates:
        measured=medians(results,candidate['path'])
        if not measured or set(measured)!=set(baseline):continue
        regression=any(measured[p][key]>baseline[p][key]+max(baseline[p][key]*.1,.05)
                       for p in baseline for key in ['cold','cached'])
        cpu=sum(v['cpu'] for v in measured.values());speedup=1-cpu/base_cpu if base_cpu else 0
        candidate.update({'median':measured,'cpu_reduction':speedup,'regression':regression,
                          'cpu_resolution_limited':not base_cpu})
        if not regression and (speedup>=.1 or (candidate['exact'] and Path(candidate['path']).stat().st_size<Path(source).stat().st_size and cpu<=base_cpu*1.05)):
            eligible.append(candidate)
    if not eligible:return None
    best=min(sum(v['cpu'] for v in c['median'].values()) for c in eligible)
    close=[c for c in eligible if sum(v['cpu'] for v in c['median'].values())<=best*1.05]
    return min(close,key=lambda c:(not c['exact'],Path(c['path']).stat().st_size))


def _reachable_objects(writer, roots):
    pending=list(roots)
    keep=set();seen=set()
    while pending:
        value=pending.pop()
        if isinstance(value,IndirectObject):
            if value.pdf is not writer or not 1<=value.idnum<=len(writer._objects):
                raise ValueError('Cleanup found a foreign or unresolved reference.')
            if value.idnum in keep:continue
            keep.add(value.idnum)
            value=writer._objects[value.idnum-1]
        if isinstance(value,(dict,list)):
            if id(value) in seen:continue
            seen.add(id(value))
            pending.extend(value.values() if isinstance(value,dict) else value)
    return keep


def _prune_unreachable(writer):
    """Discard unreachable graphs without serializing and parsing another root clone."""
    keep=_reachable_objects(writer,(writer._root_object.indirect_reference,writer._info_obj,
                                    getattr(writer,'_ID',None)))
    for index in range(len(writer._objects)):
        if index+1 not in keep:writer._objects[index]=None


def _clone_for_direct(source, reader, budget):
    from lossless_verify import MAX_OBJECTS, strict_parsing, strict_reader
    from pdf_runtime import check_qpdf
    from tools.normalize_boox import _verify_active_index

    source_size=reader.trailer.get('/Size')
    allocations=[]
    thread=get_ident()

    class AllocationWarning(logging.Filter):
        def filter(self, record):
            if record.thread!=thread or not isinstance(source_size,int):
                return True
            match=re.fullmatch(r'Object count (\d+) exceeds defined trailer size (\d+)',record.getMessage())
            if not match or int(match[2])!=source_size or not 0<source_size<int(match[1])<=MAX_OBJECTS:
                return True
            allocations.append(int(match[1]))
            return False

    logger=logging.getLogger('pypdf._writer')
    guard=AllocationWarning()
    with strict_parsing():
        logger.addFilter(guard)
        try:writer=PdfWriter(clone_from=reader)
        finally:logger.removeFilter(guard)
    if not allocations:
        return writer,None
    try:
        with reader.stream.getbuffer() as data:
            original_hash=hashlib.sha256(data).hexdigest()
        if filehash(source)!=original_hash:
            raise ValueError('Source changed during Direct writer allocation.')
        identity=qpdf_identity(budget)
        check_qpdf(source,identity,budget)
        with strict_parsing(),strict_reader(source) as original:
            index=_verify_active_index(source,original,identity,budget)
            uncompressed=(number for generation,entries in original.xref.items() for number,offset in entries.items()
                          if offset>0 and not original.xref_free_entry.get(generation,{}).get(number,False))
            highest=max(max(original.xref_objStm,default=0),max(uncompressed,default=0))
            if original.trailer.get('/Size')!=source_size or highest>=source_size:
                raise ValueError('Source trailer size does not cover its verified active index.')
        if not max(allocations)<=len(writer._objects)<=MAX_OBJECTS or filehash(source)!=original_hash:
            raise ValueError('Direct writer allocation or source identity changed during validation.')
    except BaseException:
        writer.close()
        raise
    return writer,{'input_sha256':original_hash,'original_trailer_size':source_size,
                   'cloned_objects':len(writer._objects),'active_index':index}


class NoVerifiedStaticInk(ValueError):
    """The selective static candidate had no pages eligible for conversion."""

    def __init__(self, message, screen=None):
        super().__init__(message)
        self.screen = screen


def _static_page_mismatches(source, candidate, changed, budget):
    rejected = {}
    with verification_worker.page_comparisons(source,candidate) as compare:
        for page in changed:
            if budget:budget.check('static page screen',(candidate.parent,))
            # Mirror the Direct high-resolution and print scales on changed pages.
            try:
                compare(page,allow_edges=False,scale=2)
                compare(page,allow_edges=False,scale=4)
                compare(page,allow_edges=False,scale=2,print_mode=True)
            except verification_worker.AppearanceMismatch as mismatch:
                rejected[page] = str(mismatch)
    remaining = [page+1 for page in changed if page not in rejected]
    from quick_lossless import VERIFICATION_CHUNK_SIZE
    for start in range(0,len(remaining),VERIFICATION_CHUNK_SIZE):
        rows = verify_pdfjs(source,candidate,remaining[start:start+VERIFICATION_CHUNK_SIZE],
                            budget=budget,collect_mismatches=True)
        rejected.update({row['page']-1:row.get('reason','PDF.js appearance changed.')
                         for row in rows if not row['ok']})
    return rejected


def build_candidate(source,destination,kind,*,static_page_fallback=False,budget=None,_rust=None):
    if static_page_fallback and kind != 'direct-static':
        raise ValueError('Static page fallback requires the static ink recipe.')
    from handwriting import inline_handwriting,rewrite_handwriting,NoSupportedHandwriting
    fingerprint = navigation_fingerprint if _rust is None else partial(navigation_fingerprint, _graph_type=_rust.graph)
    signature = page_signature if _rust is None else partial(page_signature, _rust=_rust)
    reader=reader_for(source)
    if kind=='direct':
        writer,allocation_proof=_clone_for_direct(source,reader,budget)
    else:
        writer=PdfWriter(clone_from=reader)
        allocation_proof=None
    direct=kind in {'direct','direct-static'}
    if direct and writer._info_obj is not None:
        # pypdf's non-incremental writer shallow-copies /Info. Use its existing
        # source-to-writer map so aliases into the catalog retain their identity.
        info=reader.trailer.raw_get('/Info').clone(writer)
        writer._info_obj=info if isinstance(info,IndirectObject) else writer._add_object(info)
    original_pages=[dict(page) for page in writer.pages]
    manifest={'converted':{},'evidence':[],'count':0,'kind':kind}
    if allocation_proof:
        manifest['writer_allocation_proof']=allocation_proof
    run_source, run_output = {}, {}
    if kind == 'direct-static':
        from annotation_ink import compact_ink_runs, verify_ink_runs
        manifest.update(compact_ink_runs(writer,reader))
        run_source, run_output = verify_ink_runs(reader, writer, manifest)
        if static_page_fallback:
            changed = sorted(run_source)
            if not changed:
                writer.close();reader.close()
                raise NoVerifiedStaticInk('No eligible static handwriting runs.')
            try:
                with temporary_directory(prefix='static-screen-',dir=Path(destination).parent) as directory:
                    trial = Path(directory)/'trial.pdf'
                    # Retain the original objects until a page's fallback is decided.
                    with trial.open('xb') as stream:writer.write(stream)
                    if budget:budget.check('static page screen storage',(Path(directory),))
                    rejected = _static_page_mismatches(source,trial,changed,budget)
            except BaseException:
                writer.close();reader.close()
                raise
            for page in rejected:
                writer.pages[page][NameObject('/Annots')] = original_pages[page]['/Annots']
            manifest['ink_runs'] = [run for run in manifest['ink_runs'] if run['page'] not in rejected]
            manifest['count'] = sum(len(run['source_positions']) for run in manifest['ink_runs'])
            manifest['static_page_screen'] = {
                'screened_pages': [page+1 for page in changed],
                'restored': [{'page':page+1,'reason':reason} for page,reason in sorted(rejected.items())],
            }
            if not manifest['count']:
                writer.close();reader.close()
                raise NoVerifiedStaticInk(f'All {len(changed)} converted pages differed during the exact screen.',
                                          manifest['static_page_screen'])
            run_source, run_output = verify_ink_runs(reader,writer,manifest)
    if kind in {'annotations','consolidated','combined'}:
        manifest.update(flatten_ink(writer))
        if not manifest['count']:raise ValueError('No eligible leading BOOX ink annotations.')
        if kind in {'consolidated','combined'}:consolidate_ink(writer,manifest)
        if kind=='combined':inline_handwriting(writer)
    elif kind in {'inline','batched','direct','direct-static'}:
        if kind=='batched':
            from handwriting import batching_contexts
            contexts=batching_contexts(writer)
            eligible={identity for identity,reasons in contexts.items() if not reasons}
            skipped={reason:sum(reason in reasons for reasons in contexts.values())
                     for reason in sorted({reason for reasons in contexts.values() for reason in reasons})}
            manifest['batching']={'reachable_forms':len(contexts),'opaque_forms':len(eligible),
                                  'skipped_forms':sum(bool(v) for v in contexts.values()),'skip_reasons':skipped}
            if not eligible:
                raise ValueError('Batching skipped: no proven opaque Form invocation; '+json.dumps(manifest['batching'],sort_keys=True))
            try:forms,segments,draws,_=rewrite_handwriting(writer,eligible_forms=eligible)
            except ValueError as exc:
                raise ValueError(str(exc)+'; '+json.dumps(manifest['batching'],sort_keys=True)) from exc
            manifest['batching'].update(changed_forms=forms,segments=segments,stroke_calls=draws)
        if kind in {'direct','direct-static','batched'}:
            try:
                if kind == 'direct-static':
                    from handwriting import annotation_appearance_forms
                    forms,parents=inline_handwriting(writer,excluded_forms=annotation_appearance_forms(writer))
                else:
                    forms,parents=inline_handwriting(writer, _rust=_rust) if _rust is not None else inline_handwriting(writer)
                manifest.update(inlined_form_calls=forms,inlined_containers=parents)
            except NoSupportedHandwriting:
                manifest.update(inlined_form_calls=0,inlined_containers=0,
                                inlining_skipped='No supported inlining containers; retain prior transformations, deduplication and cleanup.')
        else:inline_handwriting(writer)
    baseline_navigation=fingerprint(reader,run_source or {int(k):v for k,v in manifest.get('converted',{}).items()})
    if direct:_prune_unreachable(writer)
    unmerged=Path(destination).with_suffix('.unmerged.pdf')
    # pypdf opens paths unbuffered and emits many small writes per object.
    with unmerged.open('xb') as stream:writer.write(stream)
    if manifest.get('converted'):
        restored=[]
        for index in list(manifest['converted']):
            try:
                page_delta(source,unmerged,index,True)
                verify_pdfjs_page(source,unmerged,index+1,True)
            except ValueError as exc:
                writer.pages[index].clear();writer.pages[index].update(original_pages[index])
                restored.append(index)
                manifest['skipped'].append({'page':index+1,'reason':'Original annotations restored: '+str(exc)})
        if restored:
            for index in restored:manifest['converted'].pop(index,None)
            manifest['evidence']=[e for e in manifest['evidence'] if e['page'] not in restored]
            manifest['consolidated']=[e for e in manifest.get('consolidated',[]) if e['page'] not in restored]
            manifest['count']=sum(map(len,manifest['converted'].values()))
            if not manifest['count']:raise ValueError('No annotation conversion passed appearance checks.')
            with unmerged.open('wb') as stream:writer.write(stream)
            baseline_navigation=fingerprint(reader,{int(k):v for k,v in manifest['converted'].items()})
    # Page snapshots retain their writer (and its source reader) through indirect references.
    original_pages.clear()
    info_objects=_reachable_objects(writer,(writer._info_obj,)) if direct else set()
    info_hashes={writer._objects[number-1].hash_value() for number in info_objects}
    writer.compress_identical_objects(remove_duplicates=True,remove_unreferenced=True)
    # The pinned writer records (canonical reference, merged references) per hash.
    metadata_merged=any(writer._idnum_hash[digest][1] for digest in info_hashes
                        if digest in writer._idnum_hash)
    if direct and not metadata_merged:_prune_unreachable(writer)
    # Navigation verification rejects merges of independently interactive identities.
    first=Path(destination).with_suffix('.first.pdf')
    if not metadata_merged:
        with first.open('xb') as stream:writer.write(stream)
    writer.close();del writer,reader;gc.collect()
    selected=first
    merged_reader=unmerged_reader=None
    try:
        if metadata_merged:raise ValueError('Merging altered document metadata identities.')
        merged_reader=reader_for(first)
        if fingerprint(merged_reader,run_output)!=baseline_navigation:raise ValueError('Protected navigation changed.')
        unmerged_reader=reader_for(unmerged)
        for index in range(len(merged_reader.pages)):
            if signature(unmerged_reader,index)!=signature(merged_reader,index):raise ValueError('Deduplication altered drawing resources.')
        if manifest.get('consolidated'):verify_consolidated(merged_reader,manifest)
        else:verify_flattened(merged_reader,manifest.get('evidence',[]))
        if manifest.get('ink_runs'):
            verify_consolidated(merged_reader,{'consolidated':manifest['ink_runs']})
    except (ValueError,AttributeError,KeyError):
        selected=unmerged
        manifest['deduplication_skipped']='Merging altered protected navigation/identities.'
    finally:
        merged_reader=unmerged_reader=None
        gc.collect()
    if direct:
        with selected.open('rb') as stream,Path(destination).open('xb') as output:
            shutil.copyfileobj(stream,output)
    else:
        with selected.open('rb') as stream:
            rebuilt=PdfWriter(clone_from=reader_for(stream));rebuilt.write(destination);rebuilt.close()
        del rebuilt;gc.collect()
    if fingerprint(reader_for(destination),run_output)!=baseline_navigation:
        raise ValueError('Deduplication changed protected navigation/identities; candidate rejected.')
    if not metadata_merged:first.unlink()
    unmerged.unlink()
    return manifest


def report_text(report):
    lines=['# Vector viewing-copy report','',f"Status: {report['status']}",f"Classification: {report.get('classification','no qualifying improvement')}",f"Total elapsed time: {report.get('total_elapsed_seconds',0):.3f}s",f"Optimizer: {report.get('optimizer','adaptive')}",f"Original: {report['source']}",f"Original bytes: {report.get('source_bytes','see source file')}",f"Original SHA256: {report['source_sha256']}",'','OCR/search text retained. If ink annotations are converted, only the viewing copy loses their individual annotation editing. Originals remain unchanged.','', '| Candidate | Bytes | Exact tested appearance | CPU reduction | Regression |','| --- | ---: | --- | ---: | --- |']
    resources=report.get('verification_resources',{});reuse=report.get('source_evidence_reuse',{})
    lines[8:8]=['',f"Verification workers: requested={resources.get('requested_workers','default')}, effective={resources.get('effective_workers','unavailable')}",
                f"PDFium verification RAM estimate: {resources.get('estimated_ram_bytes',0)/1024**3:.1f} GiB (planning estimate, not a measured peak or limit; PDF.js heap allowance is separate).",
                f"Source evidence: {reuse.get('source_renders_created',0)} renders created, {reuse.get('source_renders_reused',0)} reused; {reuse.get('source_signatures_created',0)} signatures created, {reuse.get('source_signatures_reused',0)} reused."]
    for c in report.get('candidates',[]):
        reduction=('unmeasured' if 'cpu_reduction' not in c else
                   'unresolved (timer resolution)' if c.get('cpu_resolution_limited') else f"{c['cpu_reduction']*100:.1f}%")
        lines.append(f"| {c['kind']} | {c['bytes']} | {c.get('exact')} | {reduction} | {c.get('regression','unmeasured')} |")
    viability=report.get('source_browser_viability',{})
    if viability.get('ok') is False:
        lines.extend(['','Source browser blocker: '+viability['error']])
    for c in report.get('candidates',[]):
        if c.get('batching'):lines.append('Batching '+c['kind']+': '+json.dumps(c['batching'],sort_keys=True))
    lines.extend(['','Rejected/skipped passes:']+[f"- {r['kind']}: {r['reason']}" for r in report.get('rejected',[])])
    rows=report.get('measurements',[])
    if rows:
        labels={str(Path(report['source']).absolute()):'original'}
        for c in report.get('candidates',[]):
            for row in rows:
                if Path(row['file']).name==c.get('benchmark_file',Path(c.get('path','')).name):labels[row['file']]=c['kind']
        lines.extend(['','Median fresh-process measurements (seconds; sampled RSS in MiB):','',
          '| Version / page | Load | Operator preparation | Cold render wall / CPU | Cached drawing | Cold wall range | Operators / annotations | RSS |',
          '| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |'])
        for filename in dict.fromkeys(r['file'] for r in rows):
            for page in sorted({r['page'] for r in rows if r['file']==filename}):
                rr=[r for r in rows if r['file']==filename and r['page']==page and r['mode']=='render']
                pp=[r for r in rows if r['file']==filename and r['page']==page and r['mode']=='prepare']
                if not rr or not pp:continue
                median=lambda records,stage,key:statistics.median(r[stage][key] for r in records)
                lines.append(f"| {labels.get(filename,Path(filename).stem)} / {page} | {median(rr,'load','wall'):.3f} | {median(pp,'prepare','wall'):.3f} | {median(rr,'cold','wall'):.3f} / {median(rr,'cold','cpu'):.3f} | {median(rr,'cached','wall'):.3f} | {min(r['cold']['wall'] for r in rr):.3f}–{max(r['cold']['wall'] for r in rr):.3f} | {pp[0]['operators']} / {pp[0]['annotations']['count']} | {statistics.median(r['rss'] for r in rr)/1048576:.1f} |")
    lines.extend(['','Benchmarks separate operator preparation, cold rendering, and cached drawing. They are not summed. Node CPU/RSS and raw individual runs are in the JSON. Browser acceptance is recorded separately.'])
    if report.get('stages'):
        lines.extend(['','Invocation stage wall times (include cache hits):']+
                     [f"- {row['stage']}: {row['wall_seconds']:.3f}s ({row['outcome']})" for row in report['stages']])
    return '\n'.join(lines)+'\n'


def pack_pymupdf(source, destination):
    import pymupdf
    with pymupdf.open(source) as document:
        document.save(destination,garbage=0,deflate=True,use_objstms=1,clean=False,no_new_id=True)


def optimize_viewing(source,destination,expected_source_sha256=None,checkpoint=None,
                     time_budget_seconds=None,disk_budget_bytes=None,verification_workers=None,
                     parallel_candidates=False,optimizer='adaptive'):
    try:importlib.import_module('pymupdf')
    except ImportError as exc:raise ValueError('PyMuPDF is missing. Run Setup Dependencies.cmd, then try again.') from exc
    source,destination=Path(source).expanduser().absolute(),Path(destination).expanduser().absolute()
    resources=verification_resources(verification_workers)
    if optimizer not in {'adaptive','qpdf','pymupdf'}:raise ValueError('Unknown PDF optimizer.')
    if parallel_candidates and optimizer!='adaptive':raise ValueError('Parallel candidate generation is available only for the adaptive optimizer.')
    if time_budget_seconds is not None and time_budget_seconds<=0:raise ValueError('Time budget must be positive.')
    if disk_budget_bytes is not None and disk_budget_bytes<=0:raise ValueError('Disk budget must be positive.')
    if not source.is_file():raise ValueError('Input must be a PDF file.')
    targets=[destination,destination.with_suffix('.json'),destination.with_suffix('.md')]
    if any(p.exists() or p.is_symlink() for p in targets):raise FileExistsError('Output/report already exists. Choose a new filename.')
    if not destination.parent.is_dir():raise ValueError('The output folder does not exist.')
    run_started=time.monotonic()
    source_bytes=source.stat().st_size;source_hash=filehash(source)
    if expected_source_sha256 is not None:
        if not re.fullmatch(r'[0-9a-fA-F]{64}',expected_source_sha256):
            raise ValueError('Expected source SHA256 must be 64 hexadecimal characters.')
        if source_hash != expected_source_sha256.lower():
            raise ValueError('Original does not match the reviewed source hash.')
    node=runtime_node()
    checkpoint=Path(checkpoint).expanduser().absolute() if checkpoint else destination.with_suffix('.checkpoint')
    if checkpoint.is_symlink():raise ValueError('Saved-progress folder is a shortcut. Rename or remove it, then try again.')
    if checkpoint.exists() and not checkpoint.is_dir():raise FileExistsError('Checkpoint path is not a directory.')
    if checkpoint.parent.resolve()!=destination.parent.resolve():raise ValueError('Checkpoint must stay beside the reviewed output.')
    budget=RunBudget(time_budget_seconds,disk_budget_bytes,checkpoint)
    budget.check('renderer preflight')
    print('Stage: renderer preflight',flush=True)
    node_runtime=node_identity(node,budget)
    pdfjs_preflight=benchmark_worker(source,1,'preflight',budget=budget,node=node)
    if filehash(source)!=source_hash:raise ValueError('Original changed during renderer preflight.')
    code_hash=_code_hash()
    run_identity={'schema':CHECKPOINT_SCHEMA,'source_sha256':source_hash,'code_sha256':code_hash,
                  'optimizer':optimizer,
                  'python':sys.version.split()[0],'pypdf':_version('pypdf'),
                  'pypdfium2':_version('pypdfium2'),'pymupdf':_version('pymupdf')}
    run_key=hashlib.sha256(json.dumps(run_identity,sort_keys=True).encode()).hexdigest()[:16]
    checkpoint=checkpoint/run_key
    checkpoint.mkdir(parents=True,exist_ok=True)
    identity_path=checkpoint/'context.json'
    if not identity_path.exists():identity_path.write_text(json.dumps(run_identity,sort_keys=True),encoding='utf-8')
    cache=EvidenceCache(checkpoint/'operations')
    budget.checkpoint=checkpoint
    stage_name=None;stage_started=None;stage_records=[]
    def finish_stage(outcome='complete'):
        nonlocal stage_name,stage_started
        if stage_name is None:return
        elapsed=time.monotonic()-stage_started
        stage_records.append({'stage':stage_name,'outcome':outcome,'wall_seconds':elapsed})
        temporary=checkpoint/'.state.tmp'
        temporary.write_text(json.dumps({'schema':CHECKPOINT_SCHEMA,'status':'running','stage':stage_name,
                                         'stage_outcome':outcome,'stage_elapsed_seconds':elapsed,
                                         'source_sha256':source_hash}),encoding='utf-8')
        os.replace(temporary,checkpoint/'state.json')
        stage_name=stage_started=None
    def stage(name,paths=()):
        nonlocal stage_name,stage_started
        finish_stage()
        budget.check(name,paths)
        stage_name=name;stage_started=time.monotonic()
        print(f'Stage: {name}',flush=True)
        temporary=checkpoint/'.state.tmp'
        temporary.write_text(json.dumps({'schema':CHECKPOINT_SCHEMA,'status':'running','stage':name,
                                         'stage_started':time.time(),'source_sha256':source_hash}),encoding='utf-8')
        os.replace(temporary,checkpoint/'state.json')
    reader=reader_for(source)
    validate_input(reader)
    root=reader.trailer['/Root']
    if '/AcroForm' in root and '/XFA' in root['/AcroForm']:
        raise ValueError('XFA form behavior cannot be verified in viewing-copy mode; retain the original.')
    has_ink=any(ref.get_object().get('/Name')=='/#ONYX-STROKE' or '/onyxtag' in ref.get_object()
                for page in reader.pages for ref in (page['/Annots'] if '/Annots' in page else []))
    count=len(reader.pages)
    del reader;gc.collect()
    pages=benchmark_pages(source)
    kinds=(['dedup']+(['annotations','consolidated','combined'] if has_ink else [])+['inline','batched']) if optimizer=='adaptive' else []
    report={'status':'no improvement','optimizer':optimizer,'source':str(source),'source_bytes':source_bytes,'source_sha256':source_hash,'pages':count,'benchmark_pages':pages,'candidates':[],'rejected':[],
            'renderer_preflight':pdfjs_preflight,
            'checkpoint':{'schema':CHECKPOINT_SCHEMA,'path':str(checkpoint),'resumed':False},
            'budgets':{'time_seconds':time_budget_seconds,'disk_bytes':disk_budget_bytes},
            'verification_resources':resources,
            'candidate_generation':{'parallel':bool(parallel_candidates),
                                    'workers':min(len(kinds),resources['effective_workers']) if parallel_candidates else 1},
            'stage_wall_seconds':{},
            'source_evidence_reuse':{'source_renders_created':0,'source_renders_reused':0,
                                     'source_signatures_created':0,'source_signatures_reused':0}}
    with temporary_directory(prefix='pdf-viewing-',dir=destination.parent) as temporary:
        valid=[];verification_session=None
        evidence_stats={key:0 for key in report['source_evidence_reuse']}
        def session():
            nonlocal verification_session
            if verification_session is None:
                verification_session=VerificationSession(source,Path(temporary)/'source-evidence',
                                                         resources['effective_workers'],budget)
            return verification_session
        def retire_session(force=False):
            nonlocal verification_session
            if verification_session is None:return
            for key,value in verification_session.stats.items():evidence_stats[key]+=value
            verification_session.close(force=force);verification_session=None
        def failure_budget(name,paths):
            try:budget.check(name,paths)
            except (TimeBudgetExceeded,DiskBudgetExceeded):
                retire_session(True)
                raise
        if optimizer=='adaptive' and not has_ink:report['rejected'].append({'kind':'annotation conversion','reason':'No BOOX handwriting annotations detected.'})
        def repository_context(kind):
            recipe=hashlib.sha256(json.dumps({'kind':kind,'code':code_hash},sort_keys=True).encode()).hexdigest()
            return (_context('production-candidate-file',source_hash,recipe,'repository',code_hash,{'kind':kind}),
                    _context('production-candidate-complete',source_hash,recipe,'repository',code_hash,{'kind':kind}))
        generated={};generation_errors={}
        if parallel_candidates:
            stage('parallel candidate generation',(Path(temporary),))
            missing=[]
            for kind in kinds:
                path=Path(temporary)/(kind+'.pdf');file_context,meta_context=repository_context(kind)
                metadata=cache.load_json(meta_context)
                reused=metadata is not None and cache.materialize(file_context,path)
                if reused and filehash(path)==metadata.get('candidate_sha256'):
                    generated[kind]=metadata['manifest'];report['checkpoint']['resumed']=True
                    print(f'Reused completed candidate: {kind}',flush=True)
                else:
                    path.unlink(missing_ok=True);missing.append((kind,path,file_context,meta_context))
            if missing:
                workers=min(len(missing),resources['effective_workers'])
                print(f'Preparing {len(missing)} candidates with {workers} process(es).',flush=True)
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    futures={kind:pool.submit(build_candidate,source,path,kind)
                             for kind,path,_file_context,_meta_context in missing}
                    for kind,path,file_context,meta_context in missing:
                        try:
                            manifest=futures[kind].result()
                            candidate_hash=_store_candidate(cache,file_context,path)
                            cache.store_json(meta_context,{'candidate_sha256':candidate_hash,'manifest':manifest})
                            generated[kind]=manifest
                            budget.check('parallel candidate generation',(Path(temporary),))
                        except Exception as exc:generation_errors[kind]=exc
            finish_stage()
        for kind in kinds:
            path=Path(temporary)/(kind+'.pdf')
            try:
                if parallel_candidates:
                    if kind in generation_errors:raise generation_errors[kind]
                    manifest=generated[kind]
                else:
                    stage(f'candidate generation: {kind}',(Path(temporary),))
                    file_context,meta_context=repository_context(kind)
                    metadata=cache.load_json(meta_context)
                    reused=metadata is not None and cache.materialize(file_context,path)
                    if reused and filehash(path)==metadata.get('candidate_sha256'):
                        manifest=metadata['manifest'];report['checkpoint']['resumed']=True
                        print(f'Reused completed candidate: {kind}',flush=True)
                    else:
                        path.unlink(missing_ok=True)
                        print(f'Preparing candidate: {kind}',flush=True)
                        manifest=build_candidate(source,path,kind)
                        candidate_hash=_store_candidate(cache,file_context,path)
                        cache.store_json(meta_context,{'candidate_sha256':candidate_hash,'manifest':manifest})
                gc.collect()
                stage(f'preservation verification: {kind}',(Path(temporary),))
                candidate_hash=filehash(path);allow_edges=kind in {'batched','annotations','consolidated','combined'}
                verify_context=_context('production-preservation',source_hash,candidate_hash,'pdfium',_version('pypdfium2'),
                                        {'kind':kind,'allow_edges':allow_edges,'manifest':hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest(),'code':code_hash})
                verification=cache.load_json(verify_context)
                if verification is None:
                    print(f'Checking candidate: {kind}',flush=True)
                    verification=verify_candidate(source,path,manifest,allow_edges,full=True,session=session())
                    cache.store_json(verify_context,verification)
                else:
                    report['checkpoint']['resumed']=True
                    print(f'Reused completed preservation check: {kind}',flush=True)
                item={'kind':kind,'path':str(path),'bytes':path.stat().st_size,'exact':verification['exact'],'manifest':manifest,'verification':verification}
                valid.append(item)
            except Exception as exc:
                finish_stage('interrupted' if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)) else 'failed')
                if verification_session and verification_session.pool is None:retire_session(True)
                failure_budget(f'candidate generation or verification: {kind}',(Path(temporary),))
                if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)):
                    retire_session(True)
                    raise
                report['rejected'].append({'kind':kind,'reason':str(exc)})
                print(f'Skipped {kind}: {exc}',flush=True)
            finally:gc.collect()
        # Compression-only candidate keeps the original document graph and stream contents.
        packing_inputs=([(source,{'kind':'packed-original','manifest':{'converted':{},'evidence':[]},'exact':True})]+[(Path(c['path']),c) for c in valid]
                        if optimizer=='adaptive' else
                        [(source,{'kind':'packed-original','manifest':{'converted':{},'evidence':[]},'exact':True})] if optimizer=='pymupdf' else [])
        for path,item in packing_inputs:
            packed=Path(temporary)/(item['kind']+'-packed.pdf')
            try:
                stage(f'candidate generation: {item["kind"]}-packed',(Path(temporary),))
                input_hash=filehash(path)
                recipe=hashlib.sha256(json.dumps({'kind':item['kind']+'-packed','input':input_hash,
                                                   'pymupdf':_version('pymupdf')},sort_keys=True).encode()).hexdigest()
                file_context=_context('production-candidate-file',source_hash,recipe,'pymupdf',_version('pymupdf'),{'kind':item['kind']+'-packed'})
                meta_context=_context('production-candidate-complete',source_hash,recipe,'pymupdf',_version('pymupdf'),{'kind':item['kind']+'-packed'})
                metadata=cache.load_json(meta_context)
                reused=metadata is not None and cache.materialize(file_context,packed)
                if not reused or filehash(packed)!=metadata.get('candidate_sha256'):
                    packed.unlink(missing_ok=True)
                    pack_pymupdf(path,packed)
                    candidate_hash=_store_candidate(cache,file_context,packed)
                    cache.store_json(meta_context,{'candidate_sha256':candidate_hash})
                else:report['checkpoint']['resumed']=True
                if packed.stat().st_size>=path.stat().st_size:continue
                stage(f'preservation verification: {item["kind"]}-packed',(Path(temporary),))
                packed_hash=filehash(packed)
                verify_context=_context('production-preservation',source_hash,packed_hash,'pdfium',_version('pypdfium2'),
                                        {'kind':item['kind']+'-packed','allow_edges':not item['exact'],'code':code_hash})
                check=cache.load_json(verify_context)
                if check is None:
                    check=verify_candidate(source,packed,item['manifest'],not item['exact'],full=True,session=session())
                    cache.store_json(verify_context,check)
                else:report['checkpoint']['resumed']=True
                valid.append({**item,'kind':item['kind']+'-packed','path':str(packed),'bytes':packed.stat().st_size,'exact':check['exact'],'verification':check})
            except Exception as exc:
                finish_stage('interrupted' if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)) else 'failed')
                if verification_session and verification_session.pool is None:retire_session(True)
                failure_budget(f'candidate generation or verification: {item["kind"]}-packed',(Path(temporary),))
                if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)):
                    retire_session(True)
                    raise
                report['rejected'].append({'kind':item['kind']+'-packed','reason':str(exc)})
        if optimizer in {'adaptive','qpdf'}:
            qpdf=Path(temporary)/'qpdf-flate.pdf'
            try:
                stage('candidate generation: qpdf-flate',(Path(temporary),))
                identity=qpdf_identity(budget);executable,version,executable_hash=identity
                recipe=hashlib.sha256(json.dumps({'kind':'qpdf-flate','executable':executable_hash,'version':version},sort_keys=True).encode()).hexdigest()
                file_context=_context('production-candidate-file',source_hash,recipe,'qpdf',version,{'kind':'qpdf-flate','tool_sha256':executable_hash})
                meta_context=_context('production-candidate-complete',source_hash,recipe,'qpdf',version,{'kind':'qpdf-flate','tool_sha256':executable_hash})
                metadata=cache.load_json(meta_context)
                reused=metadata is not None and cache.materialize(file_context,qpdf)
                if not reused or filehash(qpdf)!=metadata.get('candidate_sha256'):
                    qpdf.unlink(missing_ok=True)
                    build_qpdf_candidate(source,qpdf,budget,identity)
                    candidate_hash=_store_candidate(cache,file_context,qpdf)
                    cache.store_json(meta_context,{'candidate_sha256':candidate_hash})
                else:report['checkpoint']['resumed']=True
                stage('preservation verification: qpdf-flate',(Path(temporary),))
                qpdf_hash=filehash(qpdf)
                verify_context=_context('production-preservation',source_hash,qpdf_hash,'pdfium',_version('pypdfium2'),
                                        {'kind':'qpdf-flate','allow_edges':False,'code':code_hash})
                check=cache.load_json(verify_context)
                if check is None:
                    check=verify_candidate(source,qpdf,{'converted':{},'evidence':[]},full=True,session=session())
                    cache.store_json(verify_context,check)
                else:report['checkpoint']['resumed']=True
                valid.append({'kind':'qpdf-flate','path':str(qpdf),'bytes':qpdf.stat().st_size,
                              'exact':check['exact'],'manifest':{'converted':{},'evidence':[]},
                              'verification':check,'tool_version':version})
            except Exception as exc:
                finish_stage('interrupted' if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)) else 'failed')
                if verification_session and verification_session.pool is None:retire_session(True)
                failure_budget('candidate generation or verification: qpdf-flate',(Path(temporary),))
                if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)):
                    retire_session(True)
                    raise
                report['rejected'].append({'kind':'qpdf-flate','reason':str(exc)})
        if verification_session:
            retire_session()
        report['source_evidence_reuse']=evidence_stats
        if valid:
            from browser_check import probe_browser
            stage('source browser viability',(Path(temporary),))
            try:
                source_browser=probe_browser(source,pages,budget.timeout(1200))
                report['source_browser_viability']=source_browser
            except Exception as exc:
                finish_stage('interrupted' if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)) else 'failed')
                budget.check('source browser viability',(Path(temporary),))
                if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)):raise
                report['classification']='source-browser incompatibility: no publishable candidate'
                report['source_browser_viability']={'ok':False,'error':str(exc)}
                report['candidates']=[{k:v for k,v in c.items() if k not in {'path','manifest'}} | {'batching':c['manifest'].get('batching')} for c in valid]
                valid=[]
        if valid:
            stage('balanced performance timing',(Path(temporary),))
            timing_paths=[source]+[Path(c['path']) for c in valid]
            timing_hash=hashlib.sha256(json.dumps([(c['kind'],filehash(c['path'])) for c in valid],sort_keys=True).encode()).hexdigest()
            lock=Path(__file__).with_name('package-lock.json')
            node_context={'pages':pages,'runs':3,'order':[c['kind'] for c in valid],
                          'node':node_runtime,'pdfjs':{'version':pdfjs_preflight.get('version'),
                          'module_hashes':sorted(item.get('sha256') for item in pdfjs_preflight.get('modules',[]) if item.get('sha256'))},
                          'package_lock':filehash(lock) if lock.is_file() else None,'code':code_hash}
            timing_context=_context('production-timing',source_hash,timing_hash,'pdfjs-node',node_runtime['version'],node_context)
            measured=cache.load_json(timing_context)
            if measured is None:
                measured=benchmarks(timing_paths,pages,budget=budget,node=node)
                roles={str(Path(source).absolute()):'source'} | {str(Path(c['path']).absolute()):c['kind'] for c in valid}
                cache.store_json(timing_context,[{**row,'file':roles[row['file']]} for row in measured])
            else:
                current={'source':str(Path(source).absolute())} | {c['kind']:str(Path(c['path']).absolute()) for c in valid}
                measured=[{**row,'file':current[row['file']]} for row in measured]
                report['checkpoint']['resumed']=True
            report['measurements']=measured
            chosen=choose_candidate(source,valid,measured)
            report['candidates']=[{k:v for k,v in c.items() if k not in {'path','manifest'}} | {'benchmark_file':Path(c['path']).name,'converted_annotations':c['manifest'].get('count',0),'batching':c['manifest'].get('batching')} for c in valid]
            while chosen:
                try:
                    stage(f'final acceptance: PDF.js pages ({chosen["kind"]})',(Path(temporary),))
                    acceptance={}
                    acceptance['pdfjs_all_pages']=verify_pdfjs(source,chosen['path'],count,not chosen['exact'],
                                                               budget,node,resources['effective_workers'])
                    stage(f'final acceptance: print and detail ({chosen["kind"]})',(Path(temporary),))
                    for page in pages:
                        budget.check('high-resolution and print acceptance',(Path(temporary),))
                        page_delta(source,chosen['path'],page-1,not chosen['exact'],4)
                        page_delta(source,chosen['path'],page-1,not chosen['exact'],print_mode=True)
                    acceptance['high_dpi_and_print_pages']=pages
                    detail_page,crop=detail_crop(source,pages)
                    budget.check('detail-crop acceptance',(Path(temporary),))
                    delta=page_delta(source,chosen['path'],detail_page-1,not chosen['exact'],8,crop)
                    acceptance['detail_crop']={'page':detail_page,'crop':crop,'dpi':576,**delta}
                    from browser_check import check_browser
                    stage(f'final acceptance: browser navigation ({chosen["kind"]})',(Path(temporary),))
                    acceptance['browser']=check_browser(source,chosen['path'],pages,budget.timeout(1200),source_result=source_browser)
                    report.update(acceptance)
                    break
                except Exception as exc:
                    finish_stage('interrupted' if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)) else 'failed')
                    budget.check(f'final acceptance: {chosen["kind"]}',(Path(temporary),))
                    if isinstance(exc,(TimeBudgetExceeded,DiskBudgetExceeded)):raise
                    report['rejected'].append({'kind':chosen['kind'],'reason':'Final renderer/browser acceptance: '+str(exc)})
                    report['classification']='no publishable candidate: final acceptance failed'
                    valid.remove(chosen)
                    chosen=choose_candidate(source,valid,measured)
            if chosen:
                if filehash(source)!=report['source_sha256']:raise ValueError('Original changed during processing.')
                report.update({'status':'optimized','classification':'faster' if chosen['cpu_reduction']>=.1 else 'storage-only','selected':chosen['kind'],'output':str(destination),'output_sha256':filehash(chosen['path'])})
                report['selected_transformations']={k:chosen['manifest'][k] for k in
                    ['kind','count','converted','skipped','deduplication_skipped','batching'] if k in chosen['manifest']}
        if filehash(source)!=report['source_sha256']:raise ValueError('Original changed during processing.')
        stage('publication',(Path(temporary),))
        report['checkpoint']['stats']=dict(cache.stats)
        created=[]
        try:
            if report['status']=='optimized':
                if expected_source_sha256 and filehash(source)!=expected_source_sha256.lower():raise ValueError('Original changed after review.')
                with destination.open('xb') as out:
                    created.append(destination)
                    with Path(chosen['path']).open('rb') as inp:shutil.copyfileobj(inp,out)
                if filehash(destination)!=report['output_sha256']:raise ValueError('Published copy failed its checksum; output removed.')
            finish_stage()
            report['stages']=stage_records
            report['stage_wall_seconds']={row['stage']:row['wall_seconds'] for row in stage_records}
            report['total_elapsed_seconds']=time.monotonic()-run_started
            for suffix,body in [('.json',json.dumps(report,indent=2)),('.md',report_text(report))]:
                if expected_source_sha256 and filehash(source)!=expected_source_sha256.lower():raise ValueError('Original changed after review.')
                target=destination.with_suffix(suffix)
                with target.open('x',encoding='utf-8') as stream:
                    created.append(target);stream.write(body)
        except BaseException:
            for target in created:target.unlink(missing_ok=True)
            raise
    state_path=checkpoint/'state.json';temporary_state=checkpoint/'.state.tmp'
    temporary_state.write_text(json.dumps({'schema':CHECKPOINT_SCHEMA,'status':report['status'],
                                           'stage':'complete','stage_started':time.time(),
                                           'source_sha256':source_hash}),encoding='utf-8')
    os.replace(temporary_state,state_path)
    print(f"Viewing-copy result: {report['status']}",flush=True)
    return source.stat().st_size,destination.stat().st_size if destination.exists() else source.stat().st_size
