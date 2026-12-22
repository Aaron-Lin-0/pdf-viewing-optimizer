"""Plan and run verified viewing-copy jobs sequentially."""

from dataclasses import dataclass, field, replace, asdict
from datetime import date
import ctypes
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from navigation import reader_for, validate_input
from pdf_runtime import BITMAP_PAPERS


ROOT = Path(__file__).resolve().parent
DEFAULT_TIME_BUDGET_SECONDS = 6 * 60 * 60
DEFAULT_DISK_BUDGET_BYTES = 10 * 1024 * 1024 * 1024
MAX_BITMAP_REVIEW_BYTES = 1024 * 1024
OPTIMIZER_LABELS = {
    'adaptive': 'PDF Viewing Optimizer (recommended)',
    'qpdf': 'qpdf — lossless compression only',
    'pymupdf': 'PyMuPDF — structural packing only',
}
NOTE_WIDTH_LABELS={'upstream':'Default pen widths','fixed':'Fixed width','scale':'Scale','density-scaled':'Experimental density scaling'}
PROFILE_LABELS = {
    'quick': 'Direct lossless cleanup',
    'thorough': 'Thorough optimization (compare viewing speed)',
    'bitmap': 'Bitmap study copy (pages as images)',
}
PAPER_LABELS = {key: label for key, (label, _) in BITMAP_PAPERS.items()}
RECOVERABLE_STATUSES = {'ready','running','timeout','budget exhausted'}


class JobTimeout(RuntimeError):
    pass


class JobBudgetExceeded(RuntimeError):
    pass


class JobAlreadyRunning(RuntimeError):
    pass


def system_resources():
    logical=os.cpu_count() or 1
    total=available=None
    if sys.platform == 'win32':
        class MemoryStatus(ctypes.Structure):
            _fields_=[('length',ctypes.c_ulong),('load',ctypes.c_ulong),
                      ('total_physical',ctypes.c_ulonglong),('available_physical',ctypes.c_ulonglong),
                      ('total_page_file',ctypes.c_ulonglong),('available_page_file',ctypes.c_ulonglong),
                      ('total_virtual',ctypes.c_ulonglong),('available_virtual',ctypes.c_ulonglong),
                      ('available_extended_virtual',ctypes.c_ulonglong)]
        try:
            status=MemoryStatus();status.length=ctypes.sizeof(status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                raise OSError('GlobalMemoryStatusEx failed')
            total=status.total_physical;available=status.available_physical
        except (AttributeError,OSError):
            pass
    return {'logical_cpu_count':logical,'total_ram_bytes':total,'available_ram_bytes':available}


def resource_summary(workers, resources=None, *, compact=False):
    from viewing_copy import estimated_verification_ram
    resources=resources or system_resources();estimate=estimated_verification_ram(workers)
    gib=lambda value:'unavailable' if value is None else f'{value/1024**3:.1f} GiB'
    lines=[f'Verification workers: {workers}',
           f"Logical CPU count: {resources['logical_cpu_count']}",
           f"Total RAM: {gib(resources['total_ram_bytes'])}",
           f"Available RAM: {gib(resources['available_ram_bytes'])}",
           f'Estimated PDFium verification RAM: {gib(estimate)} (planning estimate, not a measured peak or limit).',
           'PDF.js uses a separate heap allowance, raised when available RAM permits, up to 8 GiB per worker.',
           'Workers may use multiple CPU threads internally; this selection does not reserve or cap CPU cores.']
    if compact:
        lines=[f"Available RAM: {gib(resources['available_ram_bytes'])}  ·  Estimated PDFium RAM: {gib(estimate)}"]
    if resources['available_ram_bytes'] is not None and estimate>resources['available_ram_bytes']:
        lines.append('Warning: the estimate exceeds available RAM; fewer workers are recommended.')
    return '\n'.join(lines)


def dependency_diagnostics(profile='thorough'):
    if profile not in PROFILE_LABELS:raise ValueError('Unknown viewing profile.')
    rows=[]
    required={'pypdf':'6.10.0','pypdfium2':'5.14.0','Pillow':'12.3.0'}
    if profile=='thorough':required['PyMuPDF']='1.28.2'
    for name,expected in required.items():
        try:actual=importlib.metadata.version(name);ok=actual==expected
        except importlib.metadata.PackageNotFoundError:actual='missing';ok=False
        rows.append({'name':name,'ok':ok,'optional':False,'detail':actual,
                     'thorough_only': name == 'PyMuPDF',
                     'action':None if ok else 'Run Setup Dependencies.cmd.'})
    try:
        from viewing_copy import runtime_node
        node=runtime_node()
        child=subprocess.run([node,str(ROOT/'pdfjs_benchmark.mjs'),'unused.pdf','1','preflight','1'],
                             capture_output=True,text=True,timeout=30,
                             creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        payload=json.loads(child.stdout.strip().splitlines()[-1]) if child.returncode==0 else {}
        ok=payload.get('version')=='6.4.299' and payload.get('dependencies')=='ready'
        rows.append({'name':'Node/PDF.js','ok':ok,'optional':False,
                     'detail':f"PDF.js {payload.get('version','unavailable')}",
                     'action':None if ok else 'Run Setup Dependencies.cmd after installing Node.js 22.13 or newer.'})
    except Exception as exc:
        rows.append({'name':'Node/PDF.js','ok':False,'optional':False,'detail':str(exc),
                     'action':'Run Setup Dependencies.cmd after installing Node.js 22.13 or newer.'})
    if profile=='thorough':
        browser=Path(os.environ.get('PDF_BROWSER') or r'C:\Program Files\Mozilla Firefox\firefox.exe')
        rows.append({'name':'Firefox/Zen','ok':browser.is_file(),'optional':False,'thorough_only':True,
                     'detail':str(browser),'action':None if browser.is_file() else
                     'Install Firefox, or set PDF_BROWSER to Firefox or Zen executable.'})
    try:
        from viewing_copy import qpdf_identity
        qpdf,version,_=qpdf_identity()
        rows.append({'name':'qpdf','ok':True,'optional':False,'detail':f'{version} — {qpdf}','action':None})
    except Exception as exc:
        rows.append({'name':'qpdf','ok':False,'optional':False,'detail':str(exc),
                     'action':'Restore the bundled qpdf files or set PDF_QPDF to a working executable.'})
    return tuple(rows)


def dependency_report(rows):
    lines=[]
    for row in rows:
        state='Ready' if row['ok'] else ('Optional' if row['optional'] else 'Needs attention')
        lines.append(f"{state}: {row['name']} — {row['detail']}")
        if row.get('action'):lines.append('  '+row['action'])
    return '\n'.join(lines)


def filehash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _path_key(path):
    return os.path.normcase(str(Path(path).absolute()))


def _targets(output):
    output = Path(output)
    return output, output.with_suffix(".json"), output.with_suffix(".md")


def _targets_available(output, reserved=()):
    reserved = set(reserved)
    return all(_path_key(path) not in reserved and not path.exists() and not path.is_symlink()
               for path in _targets(output))


def _compact_stem(source):
    return 'pdf-' + hashlib.sha256(_path_key(source).encode('utf-8')).hexdigest()[:12]


def _paths_fit(output, profile):
    if os.name != 'nt':
        return True
    checkpoint = output.with_suffix('.checkpoint')
    # Allow for the renderer's strip cache, temporary suffixes and checkpoint entries.
    working = output.parent / ('pdf-quick-XXXXXXXX' if profile == 'quick' else 'pdf-viewing-XXXXXXXX')
    paths = (*_targets(output), checkpoint/'quick'/'state.json',
             working/'source-evidence'/('x'*64 + '.png.4294967295.tmp')/'0000000-0000000.png')
    if profile == 'thorough':
        paths += (checkpoint/('x'*16)/'operations'/('x'*32)/'.complete.4294967295.tmp',)
    return all(len(str(path).encode('utf-16-le')) // 2 <= 259 for path in paths)


def adjacent_output(source, reserved=(), profile='thorough', label='optimized'):
    source = Path(source).absolute()
    number = 1
    compact = False
    while True:
        suffix = f"-{number}" if number > 1 else ""
        if compact:
            output = source.with_name(f"{_compact_stem(source)}.{label}{suffix}.pdf")
        else:
            folder = source.with_name(source.stem + "." + label + "-" + date.today().isoformat() + suffix)
            output = folder / (source.stem + "." + label + ".pdf")
        if not _paths_fit(output, profile):
            if compact:
                raise ValueError("The PDF folder path is too long for optimization. Move the PDF to a shorter folder path and try again.")
            compact = True
            number = 1
            continue
        checkpoint = output.with_suffix('.checkpoint')
        folder_available = compact or (not folder.exists() and not folder.is_symlink())
        if (folder_available and not checkpoint.exists() and not checkpoint.is_symlink()
                and _targets_available(output, reserved)):
            return output
        number += 1


def _job_record(job):
    return job.output.with_suffix('.checkpoint')/'job.json'


def _checkpoint_root(job):
    root=job.output.with_suffix('.checkpoint')
    parent=job.output.parent
    grouped=parent.parent.resolve()==job.source.parent.resolve()
    if parent.is_symlink() or (parent!=job.source.parent and not grouped) or root.is_symlink() or root.parent.resolve()!=parent.resolve():
        raise ValueError('Saved-progress folder is a shortcut or points outside this PDF folder. Rename or remove it, then try again.')
    return root


def _save_job(job):
    if not job.output:return
    root=_checkpoint_root(job);root.mkdir(parents=True,exist_ok=True);record=root/'job.json'
    temporary=record.with_name(f'.job.{os.getpid()}.tmp')
    temporary.write_text(json.dumps({'schema':3 if job.input_kind=='note' else (4 if job.profile=='bitmap' else (2 if job.profile=='quick' else 1)),'source':str(job.source),'output':str(job.output),
                                     'source_sha256':job.source_sha256,'status':job.status,
                                     'optimizer':job.optimizer,
                                     'study_paper':job.study_paper,'study_dpi':job.study_dpi,
                                     'study_flatten_text':job.study_flatten_text,
                                     'skip_verification':job.skip_verification,
                                     'profile':job.profile, 'input_kind':job.input_kind,
                                     'conversion_contract':'boox-gui-1' if job.input_kind=='note' else None,
                                     'note_options':asdict(job.note_options) if job.note_options else None,
                                     'renderer':str(job.renderer) if job.renderer else None,
                                     'renderer_sha256':job.renderer_sha256,
                                     'error':job.error}),encoding='utf-8')
    os.replace(temporary,record)


def _process_alive(pid):
    if sys.platform == 'win32':
        kernel32=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel32.OpenProcess.argtypes=(ctypes.c_ulong,ctypes.c_int,ctypes.c_ulong)
        kernel32.OpenProcess.restype=ctypes.c_void_p
        kernel32.CloseHandle.argtypes=(ctypes.c_void_p,)
        handle=kernel32.OpenProcess(0x100000,False,pid)  # SYNCHRONIZE
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return ctypes.get_last_error()!=87  # ERROR_INVALID_PARAMETER means no such PID.
    try:os.kill(pid,0);return True
    except PermissionError:return True
    except OSError:return False


def _claim_job(job):
    root=_checkpoint_root(job);root.mkdir(parents=True,exist_ok=True);claim=root/'running.json'
    while True:
        try:
            with claim.open('x',encoding='utf-8') as stream:json.dump({'schema':1,'pid':os.getpid()},stream)
            return claim
        except FileExistsError:
            try:pid=int(json.loads(claim.read_text(encoding='utf-8'))['pid'])
            except (KeyError,OSError,ValueError):raise JobAlreadyRunning('This PDF has an unreadable active-run marker. Close other optimizer windows or remove running.json, then try again.') from None
            if _process_alive(pid):raise JobAlreadyRunning('This PDF is already being optimized in another window. Wait for it to finish, then try again.') from None
            claim.unlink(missing_ok=True)


def _release_claim(claim):
    if not claim:return
    try:
        if int(json.loads(claim.read_text(encoding='utf-8'))['pid'])==os.getpid():claim.unlink(missing_ok=True)
    except (KeyError,OSError,ValueError):pass


def _last_stage(job):
    root=_checkpoint_root(job)
    try:
        states=sorted((path for path in root.glob('*/state.json') if not path.is_symlink()),
                      key=lambda path:path.stat().st_mtime,reverse=True)
        for path in states:
            data=json.loads(path.read_text(encoding='utf-8'))
            if data.get('source_sha256')==job.source_sha256:return data.get('stage','the current stage')
    except (OSError,ValueError):pass
    return 'the current stage'


def _recover_job(source,source_hash,optimizer,profile='thorough',study_paper='letter',study_dpi=300,*,
                 current_revision=False,study_flatten_text=False):
    prefix=source.stem+'.optimized-'
    roots=[path/(source.stem+'.optimized.checkpoint') for path in source.parent.iterdir()
           if path.is_dir() and not path.is_symlink() and path.parent.resolve()==source.parent.resolve()
           and path.name.startswith(prefix)]
    # Keep interrupted pre-folder runs resumable.
    roots.extend(path for path in source.parent.iterdir()
                 if path.is_dir() and not path.is_symlink() and path.parent.resolve()==source.parent.resolve()
                 and path.name.startswith((source.stem+'.optimized',_compact_stem(source)+'.optimized'))
                 and path.name.endswith('.checkpoint'))
    for folder in sorted((path for path in roots if path.is_dir() and not path.is_symlink()),
                         key=lambda path:path.stat().st_mtime,reverse=True):
        try:
            data=json.loads((folder/'job.json').read_text(encoding='utf-8'))
            output=Path(data['output']).absolute()
            job=Job(source,output,source_hash,data['status'],data.get('error'),data.get('optimizer','adaptive'),
                    data.get('profile','thorough'),current_revision=current_revision,skip_verification=False)
            if profile=='bitmap':
                job=replace(job,study_paper=data.get('study_paper'),study_dpi=data.get('study_dpi'),
                            study_flatten_text=data.get('study_flatten_text',False))
                if (job.study_paper,job.study_dpi,job.study_flatten_text)!=(study_paper,study_dpi,study_flatten_text):continue
            legacy=output.parent==source.parent
            grouped=output.parent.parent==source.parent and output.parent.name.startswith(prefix)
            if (data.get('schema')!=(4 if profile=='bitmap' else (2 if profile=='quick' else 1)) or Path(data['source']).absolute()!=source or
                    data.get('source_sha256')!=source_hash or not (legacy or grouped) or
                    output.with_suffix('.checkpoint')!=folder.absolute() or job.status not in RECOVERABLE_STATUSES or
                    job.optimizer!=optimizer or job.profile!=profile or data.get('skip_verification')):
                continue
            try:
                status, error = validate_result(job, recovering=True)
                return replace(job, status=status, error=error)
            except Exception:
                if _paths_fit(output, profile) and _targets_available(output):
                    return replace(job,status='ready',error=None)
        except (KeyError,OSError,ValueError):
            continue
    return None


@dataclass(frozen=True)
class NoteOptions:
    mode: str = 'upstream'
    width: str = '0.10mm'
    scale: float = 1.0
    keep_bookmarks: bool = True
    optimize: bool = True

    def validate(self):
        from note_to_pdf import validate_note_options
        validate_note_options(self.mode, self.width, self.scale)


def _plan_note(source, reserved, options, renderer, skip_verification):
    from note_to_pdf import find_renderer, inspect_note
    options.validate()
    binary = find_renderer(renderer)
    help_text = subprocess.run([str(binary), '--help'], capture_output=True, text=True,
                              timeout=10, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if help_text.returncode or any(flag not in help_text.stdout for flag in
                                  ('--strict', '--stroke-mode', '--fixed-stroke-width', '--stroke-scale')):
        raise ValueError('Choose the patched BOOX converter; required options are missing.')
    info = inspect_note(source, renderer=binary)
    if not info['strictly_compatible']:
        raise ValueError('; '.join(info['unsupported_reasons']))
    label = 'unverified' if skip_verification else 'converted'
    return Job(source, adjacent_output(source, reserved, 'quick', label), info['sha256'],
               'ready', profile='quick', input_kind='note', note_options=options,
               renderer=binary, renderer_sha256=filehash(binary), skip_verification=skip_verification)


@dataclass(frozen=True)
class Job:
    source: Path
    output: Path | None
    source_sha256: str | None
    status: str
    error: str | None = None
    optimizer: str = 'adaptive'
    profile: str = 'thorough'
    input_kind: str = 'pdf'
    note_options: NoteOptions | None = None
    renderer: Path | None = None
    renderer_sha256: str | None = None
    study_paper: str = 'letter'
    study_dpi: int = 300
    current_revision: bool | str = False
    study_flatten_text: bool = False
    skip_verification: bool = True
    _bitmap_review: dict | None = field(default=None, repr=False, compare=False)

    @property
    def targets(self):
        return _targets(self.output) if self.output else ()


def plan_batch(sources,optimizer='adaptive',profile='thorough',progress=None,*,note_options=None,renderer=None,
               study_paper='letter',study_dpi=300,study_flatten_text=False,page_progress=None,skip_verification=True):
    if optimizer not in OPTIMIZER_LABELS:raise ValueError('Unknown PDF optimizer.')
    if profile not in PROFILE_LABELS:raise ValueError('Unknown viewing profile.')
    if profile=='bitmap':
        from bitmap_study import settings
        settings(study_paper,study_dpi,study_flatten_text)
        if optimizer!='adaptive':raise ValueError('Bitmap study mode uses the built-in raster pass.')
    elif study_flatten_text:
        raise ValueError('Flatten text requires the bitmap profile.')
    if profile=='quick':
        if optimizer=='pymupdf':raise ValueError('Direct mode supports adaptive transformations or qpdf.')
    jobs, seen, reserved = [], set(), set()
    for selected in sources:
        if progress:progress(selected)
        source = Path(selected).expanduser().absolute()
        key = _path_key(source)
        if key in seen:
            continue
        seen.add(key)
        job = Job(source, None, None, "planned",optimizer=optimizer,profile=profile,study_paper=study_paper,
                  study_dpi=study_dpi,study_flatten_text=study_flatten_text,skip_verification=skip_verification)
        try:
            if not source.is_file():
                raise ValueError("Input must be a PDF file.")
            if source.suffix.lower() == '.note':
                recovered = _plan_note(source, reserved, note_options or NoteOptions(), renderer, skip_verification)
                reserved.update(map(_path_key, recovered.targets))
                jobs.append(recovered)
                continue
            source_hash = filehash(source)
            if skip_verification:
                output = adjacent_output(source, reserved, profile, 'unverified')
                ready = replace(job, output=output, source_sha256=source_hash, status='ready')
                reserved.update(map(_path_key, ready.targets))
                jobs.append(ready)
                continue
            if profile=='bitmap':
                from bitmap_study import preflight
                progress_options = {'progress': lambda done,total: page_progress(source,done,total)} if page_progress else {}
                info=preflight(source, paper=study_paper, dpi=study_dpi, flatten_text=study_flatten_text,
                               _reviewed_source_sha256=source_hash, **progress_options)
                job=replace(job,current_revision=info['current_revision'],_bitmap_review=info.get('_review_evidence'))
            elif profile=='quick' and optimizer=='adaptive':
                from tools.normalize_boox import validate_direct_input
                _,current_revision=validate_direct_input(source)
                job=replace(job,current_revision=current_revision)
            elif profile=='quick':
                from lossless_verify import validate_quick_input
                validate_quick_input(source)
            else:validate_input(reader_for(source))
            recovered = _recover_job(source,source_hash,optimizer,profile,study_paper,study_dpi,
                                     current_revision=job.current_revision,study_flatten_text=study_flatten_text)
            if recovered is None:
                output = adjacent_output(source, reserved, profile)
                recovered = replace(job, output=output, source_sha256=source_hash, status="ready")
            elif recovered.status == 'ready' and job._bitmap_review is not None:
                recovered = replace(recovered, _bitmap_review=job._bitmap_review)
            reserved.update(map(_path_key, recovered.targets))
            jobs.append(recovered)
        except Exception as exc:
            message = str(exc)
            if message == 'Unaccounted data after the final PDF marker.':
                message = 'This PDF looks incomplete. Try exporting it again from the app that created it.\n' + message
            jobs.append(replace(job, status="rejected", error=message, input_kind="note" if source.suffix.lower()==".note" else "pdf"))
    return tuple(jobs)


def confirmation_text(jobs, verification_workers=None, resources=None, parallel_candidates=False):
    pdfs = tuple(j for j in jobs if j.input_kind == 'pdf')
    if len(pdfs) != len(jobs):
        notes = [j for j in jobs if j.input_kind == 'note']
        text = f"{sum(j.status=='ready' for j in jobs)} ready to start; {sum(j.status=='rejected' for j in jobs)} rejected\n\n"
        if pdfs:text += 'PDF files\n' + confirmation_text(pdfs, verification_workers, resources, parallel_candidates)
        text += '\nBOOX notes\n'
        for job in notes:
            opts=job.note_options
            settings=('Not validated' if opts is None else
                      f"Pen widths: {NOTE_WIDTH_LABELS[opts.mode]}{(' '+opts.width) if opts.mode=='fixed' else (' '+str(opts.scale) if opts.mode=='scale' else '')}; bookmarks: {'keep' if opts.keep_bookmarks else 'omit'}; {'convert and Direct optimize' if opts.optimize else 'convert only'}")
            text += f'\n{job.source.name}\n  Source: {job.source}\n  Output: {job.output}\n  Settings: {settings}\n  Converter: {job.renderer}\n  Status: {job.status} {job.error or chr(32)}\n'
            if job.skip_verification:text += '  Output verification is off. Review the converted PDF before use.\n'
        return text + '\nBOOX conversion is experimental. Brush rendering may differ from the tablet. Custom widths change appearance. Originals are retained.'
    bitmap=bool(jobs and jobs[0].profile=='bitmap')
    quick=bool(jobs and jobs[0].profile in ('quick','bitmap'))
    unchecked=bool(jobs and jobs[0].skip_verification)
    if not quick and not unchecked:
        from viewing_copy import default_verification_workers
        verification_workers=default_verification_workers() if verification_workers is None else verification_workers
    ready=sum(job.status == 'ready' for job in jobs)
    recovered=sum(job.status in {'optimized','no improvement','failed'} for job in jobs)
    rejected=sum(job.status == 'rejected' for job in jobs)
    counts = [f'{ready} ready to start']
    if recovered:counts.append(f'{recovered} recovered')
    if rejected:counts.append(f'{rejected} rejected')
    lines = ['  ·  '.join(counts), '', 'Run settings']
    if jobs:
        lines.append(f"Mode: {PROFILE_LABELS[jobs[0].profile]}")
        if not quick or jobs[0].optimizer != 'adaptive':
            lines.append(f"Optimizer: {OPTIMIZER_LABELS[jobs[0].optimizer]}")
    if unchecked:
        lines.append('Output verification is off. Open the unverified copy and compare it with the original before use.')
    if bitmap:
        from bitmap_study import study_losses
        lines.extend((f'Paper size: {PAPER_LABELS[jobs[0].study_paper]} at {jobs[0].study_dpi} DPI',
                      study_losses(jobs[0].study_flatten_text)))
    elif quick:
        if not unchecked:lines.append('Direct saves a smaller copy if it passes preservation checks. Keep using the original when no copy is saved.')
        lines.append('Live annotations stay editable. The adaptive optimizer may remove unused editor or recovery data.'
                     if jobs[0].optimizer == 'adaptive' else 'Compression only. Unreferenced objects are retained.')
    elif unchecked:
        lines.append('Thorough runs the selected optimizer once. Candidate comparisons and benchmarks are skipped.')
    else:
        worker_line, _, resource_details = resource_summary(verification_workers,resources).partition('\n')
        lines.extend((worker_line,'Candidate generation: '+(
            'parallel (higher RAM and disk use)' if parallel_candidates else 'sequential')))
    lines.extend(('', 'Files and outputs'))
    for job in jobs:
        lines.extend((job.source.name, f'  Source: {job.source}'))
        if job.status == "ready":
            lines.append(f"  Planned copy location: {job.output}")
            from tools.normalize_boox import (CLASSIC_OBJECT_LINE_POLICY, FAST_WEB_VIEW_POLICY,
                                              FAST_WEB_VIEW_STREAM_POLICY, UNREFERENCED_INDEX_HOLES_POLICY)
            if job.current_revision in (FAST_WEB_VIEW_POLICY, FAST_WEB_VIEW_STREAM_POLICY):
                lines.append('  A snapshot of the Fast Web View PDF will be verified first.')
            elif job.current_revision == UNREFERENCED_INDEX_HOLES_POLICY:
                lines.append('  Unused entries in the cross-reference tables will be cleared in a verified snapshot.')
            elif job.current_revision == CLASSIC_OBJECT_LINE_POLICY:
                lines.append('  The PDF index will be checked and rewritten in a verified snapshot.')
            elif job.current_revision:
                lines.append('  A snapshot of the current revision will be verified first. The original keeps its save history.')
        elif job.status in {'optimized','no improvement','failed'}:
            detail = f" — {job.error}" if job.error else ""
            lines.append(f"  Recovered: {job.status}{detail}")
        else:
            lines.append(f"  Rejected: {job.error}")
        lines.append('')
    if rejected:
        lines.extend(("PDFs rejected during review do not receive output reports.", ""))
    if not quick and not unchecked:
        lines.extend(('Verification resources',resource_details,''))
    lines.append('Originals and existing outputs are protected from overwrites.')
    return "\n".join(lines)


def _run_reviewed_bitmap():
    """Private worker for evidence from the batch parent's anonymous pipe."""
    from bitmap_study import optimize_bitmap
    from pdf_runtime import DiskBudgetExceeded, TimeBudgetExceeded

    source, output, source_hash, paper, dpi, flatten_text = sys.argv[1:]
    data = sys.stdin.buffer.read(MAX_BITMAP_REVIEW_BYTES + 1)
    try:
        evidence = json.loads(data) if len(data) <= MAX_BITMAP_REVIEW_BYTES else None
    except ValueError:
        evidence = None
    try:
        optimize_bitmap(source, output, source_hash, Path(output).with_suffix('.checkpoint'),
                        DEFAULT_TIME_BUDGET_SECONDS, DEFAULT_DISK_BUDGET_BYTES,
                        paper=paper, dpi=int(dpi), flatten_text=flatten_text == 'True', skip_verification=False, _review_evidence=evidence)
    except Exception as exc:
        print(f'Error: {exc}', file=sys.stderr)
        if isinstance(exc, TimeBudgetExceeded):
            return 2
        if isinstance(exc, DiskBudgetExceeded):
            return 3
        return 1
    return 0


def run_optimizer(job, emit, started, verification_workers=None, parallel_candidates=False):
    command = [sys.executable, str(ROOT / "optimize_pdf.py"), str(job.source), str(job.output),
               "--viewing-copy", "--expected-source-sha256", job.source_sha256,
               "--viewing-optimizer", job.optimizer,
               "--viewing-profile", job.profile,
               "--checkpoint", str(job.output.with_suffix('.checkpoint')),
               "--time-budget-seconds", str(DEFAULT_TIME_BUDGET_SECONDS),
               "--disk-budget-bytes", str(DEFAULT_DISK_BUDGET_BYTES)]
    if job.profile=='bitmap':
        command.extend(('--study-paper',job.study_paper,'--study-dpi',str(job.study_dpi)))
        if job.study_flatten_text:command.append('--study-flatten-text')
    if job.input_kind == 'note':
        opts = job.note_options
        command = [sys.executable, str(ROOT/'note_to_pdf.py'), str(job.source), str(job.output),
                   '--renderer', str(job.renderer), '--expected-source-sha256', job.source_sha256,
                   '--expected-renderer-sha256', job.renderer_sha256,
                   '--time-budget', str(DEFAULT_TIME_BUDGET_SECONDS), '--disk-budget', str(DEFAULT_DISK_BUDGET_BYTES),
                   '--stroke-mode', opts.mode]
        if opts.mode == 'fixed': command.extend(['--fixed-stroke-width', opts.width])
        if opts.mode == 'scale': command.extend(['--stroke-scale', str(opts.scale)])
        if not opts.keep_bookmarks: command.append('--no-toc')
        if not opts.optimize: command.append('--skip-optimize')
    if job.input_kind == 'pdf' and verification_workers is not None:command.extend(("--verification-workers",str(verification_workers)))
    if job.input_kind == 'pdf' and parallel_candidates:command.append('--parallel-candidates')
    command.append('--skip-verification' if job.skip_verification else '--verify')
    review = None
    if (job._bitmap_review is not None and job.input_kind == 'pdf' and job.profile == 'bitmap' and
            job.optimizer == 'adaptive' and not job.skip_verification and
            verification_workers is None and not parallel_candidates):
        payload = json.dumps(job._bitmap_review)
        if len(payload) <= MAX_BITMAP_REVIEW_BYTES:
            review = payload
            worker = 'from batch_workflow import _run_reviewed_bitmap; raise SystemExit(_run_reviewed_bitmap())'
            command = [sys.executable, '-c', worker,
                       str(job.source), str(job.output), job.source_sha256, job.study_paper, str(job.study_dpi),
                       str(job.study_flatten_text)]
    last_error=None
    with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace",
                          stdin=subprocess.PIPE if review is not None else None,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as child:
        started()
        if review is not None:
            try:
                with child.stdin as stream:
                    stream.buffer.write(review.encode('ascii'))
            except BrokenPipeError:
                pass  # The child diagnostics below explain an early exit.
        for line in child.stdout:
            line=line.rstrip()
            if line.startswith('Error: '):last_error=line[7:]
            if job.input_kind=='note' and line.startswith('Reason: '):last_error=line[8:]
            if line.startswith('Stage: '):emit('stage',(line[7:],time.monotonic()))
            emit("output", line)
        returncode = child.wait()
    if job.input_kind=='note' and returncode in (2,3):
        error=JobTimeout if returncode==2 else JobBudgetExceeded
        raise error((last_error or 'Conversion resource limit reached') + '. The original is unchanged; select again to restart.')
    if returncode==2:
        recovery=('Bitmap study mode restarts its raster pass when selected again.' if job.profile=='bitmap' else
                  'The single pass restarts when selected again.' if job.profile=='quick' or job.skip_verification else
                  'Completed checks were saved. Select it again to resume.')
        raise JobTimeout(f'This PDF exceeded the six-hour limit during {_last_stage(job)}. The original is unchanged. '+recovery)
    if returncode==3:raise JobBudgetExceeded(f'This PDF exceeded the 10-GiB working-data limit during {_last_stage(job)}. The copy was not published. Use a drive with more free space or raise the CLI limit.')
    if returncode:
        raise RuntimeError(last_error or f"optimizer exited with code {returncode}")


def validate_result(job,recovering=False):
    output, json_report, readable_report = job.targets
    if not json_report.is_file() or not readable_report.is_file():
        raise RuntimeError("optimizer completed without both reports")
    try:
        report = json.loads(json_report.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"could not read optimizer report: {exc}") from exc
    if job.input_kind == 'note':
        opts = job.note_options
        expected = {'mode':opts.mode, 'width':opts.width if opts.mode=='fixed' else None,
                    'scale':opts.scale if opts.mode=='scale' else None,
                    'keep_bookmarks':opts.keep_bookmarks, 'optimize':opts.optimize}
        final = report.get('final_output', {})
        if (report.get('contract') != 'boox-gui-1' or report.get('status') != 'success' or
            report.get('conversion_verdict') != 'converted' or not report.get('renderer', {}).get('strict') or report.get('requested_options') != expected or
            report.get('skip_verification',False) is not job.skip_verification or
            Path(report.get('source_note', '')).absolute() != job.source or
            report.get('source_note_sha256') != job.source_sha256 or filehash(job.source) != job.source_sha256 or
            report.get('renderer', {}).get('sha256') != job.renderer_sha256 or
            filehash(job.renderer) != job.renderer_sha256 or
            Path(final.get('path', '')).absolute() != output or not output.is_file() or
            final.get('sha256') != filehash(output) or final.get('bytes') != output.stat().st_size):
            raise RuntimeError('Conversion report does not match the reviewed job or output.')
        optimized = report.get('optimization_verdict') == 'smaller-lossless'
        if job.skip_verification and report.get('optimization_verdict') == 'unverified copy':
            proof = report.get('optimization_report', {})
            if (not opts.optimize or proof.get('status') != 'unverified' or
                    proof.get('skip_verification') is not True or proof.get('verification', {}).get('complete') is not False or
                    proof.get('source_sha256') != report.get('conversion_output', {}).get('sha256') or
                    proof.get('output_sha256') != final['sha256']):
                raise RuntimeError('Unchecked optimization report does not match the conversion or output.')
        elif optimized:
            proof = report.get('optimization_report', {})
            from quick_lossless import acceptance_context
            from pdf_runtime import qpdf_identity
            if (proof.get('status') != 'optimized' or proof.get('acceptance_context') != acceptance_context(qpdf_identity(),'adaptive') or
                not opts.optimize or not proof.get('verification', {}).get('complete') or
                proof.get('source_sha256') != report.get('conversion_output', {}).get('sha256') or
                proof.get('output_sha256') != final['sha256']):
                raise RuntimeError('Conversion lacks completed Direct verification.')
        elif final['sha256'] != report.get('conversion_output', {}).get('sha256'):
            raise RuntimeError('Retained conversion hash mismatch.')
        if job.skip_verification:return 'unverified', 'BOOX PDF saved with output verification off.'
        return 'converted', ('Converted and optimized' if optimized else
                             ('Converted only' if not opts.optimize else 'Converted; optimization unavailable or no size benefit'))
    status = report.get("status")
    if status not in ({'unverified'} if job.skip_verification else {'optimized','no improvement'}):
        raise RuntimeError(f"unexpected optimizer status: {status}")
    if Path(report.get("source", "")).absolute() != job.source:
        raise RuntimeError("optimizer report source does not match the reviewed source")
    if report.get("source_sha256") != job.source_sha256 or filehash(job.source) != job.source_sha256:
        raise RuntimeError("source changed after review")
    if report.get('profile','thorough')!=job.profile:
        raise RuntimeError('optimizer report profile does not match the reviewed profile')
    if job.skip_verification:
        if (report.get('skip_verification') is not True or report.get('verification',{}).get('complete') is not False or
                Path(report.get('output','')).absolute()!=output or not output.is_file() or
                report.get('output_sha256')!=filehash(output) or
                (job.profile!='bitmap' and report.get('optimizer')!=job.optimizer)):
            raise RuntimeError('Unverified copy report does not match the reviewed output.')
        if job.profile=='bitmap':
            from bitmap_study import settings
            if report.get('settings')!=settings(job.study_paper,job.study_dpi,job.study_flatten_text):
                raise RuntimeError('Unverified bitmap settings do not match the reviewed job.')
        return 'unverified', None
    if job.profile=='bitmap':
        from bitmap_study import acceptance_context, settings
        if (report.get('acceptance_context') != acceptance_context(settings(job.study_paper,job.study_dpi,job.study_flatten_text)) or
                not report.get('verification',{}).get('complete')):
            raise RuntimeError('Study-copy settings, code/tool context or verification changed.')
    if job.profile=='quick':
        from quick_lossless import acceptance_context
        from pdf_runtime import qpdf_identity
        if recovering and 'acceptance_context' not in report:
            raise RuntimeError('quick result has no reusable acceptance context')
        if 'acceptance_context' in report and report['acceptance_context']!=acceptance_context(qpdf_identity(),job.optimizer):
            raise RuntimeError('quick report acceptance context changed; start a fresh run')
        if status=='optimized' and (not report.get('verification',{}).get('complete') or
                                   'acceptance_context' not in report):
            raise RuntimeError('quick report lacks completed lossless verification')
    if status=='optimized' and job.current_revision:
        from tools.normalize_boox import CLASSIC_OBJECT_LINE_POLICY, CURRENT_REVISION_POLICY, UNREFERENCED_INDEX_HOLES_POLICY
        indexed=isinstance(job.current_revision,str)
        policy=job.current_revision if indexed else CURRENT_REVISION_POLICY
        preparation=report.get('source_preparation') or {}
        active_index=preparation.get('active_index') or {}
        holes=preparation.get('unreferenced_index_holes')
        line_prefixes=active_index.get('line_prefix_offsets')
        if (preparation.get('policy')!=policy or
            preparation.get('source_sha256')!=job.source_sha256 or
            (policy==UNREFERENCED_INDEX_HOLES_POLICY and (type(holes) is not int or holes<=0)) or
            (policy==CLASSIC_OBJECT_LINE_POLICY and (type(line_prefixes) is not int or line_prefixes<=0)) or
            (indexed and not (
                active_index.get('agreement') is True and
                isinstance(preparation.get('output_sha256'),str) and
                re.fullmatch(r'[a-f0-9]{64}',preparation['output_sha256']))) or
            not preparation.get('preservation',{}).get('complete')):
            raise RuntimeError('Optimizer report lacks verified current-revision preparation')
        if report.get('transformations',{}).get('kind')=='direct-snapshot' and (
                preparation.get('snapshot_has_inline_opportunity') is not False or
                preparation.get('output_sha256')!=report.get('output_sha256')):
            raise RuntimeError('Viewing copy does not match its verified snapshot')
    if status == "optimized":
        if Path(report.get("output", "")).absolute() != output or not output.is_file():
            raise RuntimeError("optimizer report output does not match the reviewed output")
        if report.get("output_sha256") != filehash(output):
            raise RuntimeError("published copy hash does not match the optimizer report")
        if job.profile=='quick' and output.stat().st_size>=job.source.stat().st_size:
            raise RuntimeError('quick copy is not smaller')
    elif output.exists() or output.is_symlink():
        raise RuntimeError("no-improvement report unexpectedly published an output")
    classification = report.get('classification')
    if job.profile == 'quick' and status == 'no improvement' and classification in (
            'verification failed', 'unsupported verification'):
        return 'failed', f"{classification.capitalize()}: {report.get('reason') or 'See the report for details.'}"
    if status == 'no improvement':
        reason = report.get('reason')
        return status, reason if isinstance(reason, str) else None
    return status, None


class BatchController:
    def __init__(self, jobs, emit=lambda *_: None, runner=run_optimizer, verification_workers=None,
                 parallel_candidates=False):
        self.jobs = list(jobs)
        self.emit = emit
        self.runner = ((lambda job,emit,started:run_optimizer(job,emit,started,verification_workers,parallel_candidates))
                       if runner is run_optimizer else runner)
        self.verification_workers=verification_workers
        self.parallel_candidates=parallel_candidates
        self._lock = threading.RLock()
        self._busy = False
        self._stop_requested = False
        self._close_requested = False
        self.launches = 0

    def _record(self, index, status, error=None):
        self.jobs[index] = replace(self.jobs[index], status=status, error=error)
        if status != 'skipped' and (status in {'optimized','converted','no improvement','failed','timeout','budget exhausted'} or
                                    _job_record(self.jobs[index]).is_file()):
            try:_save_job(self.jobs[index])
            except (OSError,ValueError):pass
        self.emit("result", self.jobs[index])

    def cancel(self):
        with self._lock:
            for index, job in enumerate(self.jobs):
                if job.status == "ready":
                    self.jobs[index]=replace(job,status='skipped',error='confirmation cancelled')
                    self.emit('result',self.jobs[index])
        return tuple(self.jobs)

    def request_stop(self):
        with self._lock:
            self._stop_requested = True

    def request_close(self):
        with self._lock:
            if self._busy:
                return False
            self._close_requested = True
            self._skip_ready("window closed")
            return True

    def _skip_ready(self, reason):
        for index, job in enumerate(self.jobs):
            if job.status == "ready":
                self._record(index, "skipped", reason)

    def _launch_check(self, job):
        if job.input_kind == 'note' and (not job.renderer.is_file() or filehash(job.renderer) != job.renderer_sha256):
            raise ValueError('BOOX converter changed after review')
        if not job.source.is_file() or filehash(job.source) != job.source_sha256:
            raise ValueError("source changed after review")
        if job.output.parent!=job.source.parent and job.output.parent.exists() and not _job_record(job).is_file():
            raise FileExistsError("run folder appeared after review")
        if not _targets_available(job.output):
            raise FileExistsError("output or report appeared after review")

    def run(self):
        for index in range(len(self.jobs)):
            claim=None
            with self._lock:
                if self._stop_requested or self._close_requested:
                    self._skip_ready("stopped before launch")
                    break
                job = self.jobs[index]
                if job.status != "ready":
                    continue
                self._busy = True
                try:
                    self._launch_check(job)
                    claim=_claim_job(job)
                except Exception as exc:
                    self._record(index, "rejected", str(exc))
                    self._busy = False
                    continue
                try:
                    _save_job(job)
                except OSError as exc:
                    _release_claim(claim)
                    self._record(index, "failed", f"could not save restart checkpoint: {exc}")
                    self._busy = False
                    continue
            self.emit("current", job)
            started = False

            def mark_started():
                nonlocal started
                started = True
                self.launches += 1
                self.jobs[index] = replace(self.jobs[index], status="running")
                self.emit("state", self.jobs[index])

            try:
                self.runner(job, self.emit, mark_started)
                if not started:
                    raise RuntimeError("optimizer runner returned without starting a process")
                status, error = validate_result(job)
                with self._lock:
                    self._record(index, status, error)
            except Exception as exc:
                with self._lock:
                    status="timeout" if isinstance(exc,JobTimeout) else ("budget exhausted" if isinstance(exc,JobBudgetExceeded) else "failed")
                    self._record(index, status, str(exc))
            finally:
                _release_claim(claim)
                with self._lock:
                    self._busy = False
            self.emit("boundary", job)
        with self._lock:
            if self._stop_requested or self._close_requested:
                self._skip_ready("stopped before launch")
        return tuple(self.jobs)
