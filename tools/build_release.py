"""Package the maintained program and Codex skill; verify every shipped byte."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
PROGRAM=['tools/build_boox_renderer.py','vendor/boox-renderer/README.md','vendor/boox-renderer/LICENSE',
         'vendor/boox-renderer/source.json','vendor/boox-renderer/fork.patch','note_to_pdf.py','optimize_pdf.py','handwriting.py','invisible_text.py','navigation.py','geometry.py',
         'annotation_ink.py','viewing_copy.py','batch_workflow.py','viewing_copy_gui.py','browser_check.py',
         'pdfjs_benchmark.mjs','browser_harness.html','verification_worker.py','tools/evidence_cache.py',
         'bitmap_study.py','bitmap_eligibility.py','bitmap_render.py','bitmap_preview.py','pdf_runtime.py','quick_lossless.py','lossless_verify.py','rust_optimizer.py',
         'tools/experiment_manifest.py','tools/pdf_characterize.py','tools/revision_pages.py','tools/normalize_boox.py',
         'tools/bitmap_objects.py']
NOTEBOOK_THEMES = "classic-monograph compact compact-reference latex-default modern-engineering textbook times-academic none".split()
NOTEBOOK_MODULES = "__init__ notation_evidence native_equations native_layout page_rasters accuracy engineering_math focused_ocr source_evidence equation_review review_gui review_tools config localvault_console localvault_converter localvault_figures localvault_latex localvault_notebook localvault_notebook_review localvault_notebook_score localvault_notebook_themes localvault_notebook_vision localvault_ocria_benchmark localvault_ocria_render localvault_utils".split()
PROGRAM += ["tools/ocria_matched.py", "tools/score_notebook_fidelity.py", "notebook_pdf.py", "notebook_gui.py", "requirements-notebook.txt",
            "notebook_export/templates/notebook/book.tex.j2", "notebook_export/templates/notebook/native.tex.j2"]
PROGRAM += [f"notebook_export/{name}.py" for name in NOTEBOOK_MODULES]
PROGRAM += [f"notebook_export/templates/notebook/themes/{name}.yaml" for name in NOTEBOOK_THEMES]
PROGRAM += [f"examples/notebook-themes/{theme}.png" for theme in NOTEBOOK_THEMES]
DOCS=["docs/notebooks.md", "docs/notebook-influences.md", "examples/notebook-themes/comparison.png",
      *[f"examples/notebook-themes/{theme}.pdf" for theme in NOTEBOOK_THEMES],
      'docs/boox-note-handoff.md','docs/adr-batch-workflow.md','docs/audit-repair-walkthrough.md','docs/comparison.md',
      'docs/overnight-benchmark.md',
      'docs/design.md','docs/optimizer-comparison-handoff.md','docs/quick-lossless-plan.md',
      'docs/release-v0.2.0.md','docs/roadmap.md','docs/testing.md',
      'docs/validation.json','docs/validation.md']
QPDF=['vendor/qpdf/LICENSE.html','vendor/qpdf/README.md','vendor/qpdf/bin/concrt140.dll','vendor/qpdf/bin/fix-qdf.exe',
      'vendor/qpdf/bin/msvcp140_1.dll','vendor/qpdf/bin/msvcp140_2.dll',
      'vendor/qpdf/bin/msvcp140_atomic_wait.dll','vendor/qpdf/bin/msvcp140_codecvt_ids.dll',
      'vendor/qpdf/bin/msvcp140.dll','vendor/qpdf/bin/qpdf.exe','vendor/qpdf/bin/qpdf30.dll',
      'vendor/qpdf/bin/vcruntime140_1.dll','vendor/qpdf/bin/vcruntime140.dll',
      'vendor/qpdf/bin/zlib-flate.exe']


LAUNCHERS = [
    'Create LaTeX Notebook.cmd',
    'Create Viewing Copies.cmd',
    'Inline Handwriting.cmd',
    'Optimize Handwriting.cmd',
    'Optimize PDF.cmd',
    'Optimize Viewing PDF.cmd',
    'Remove OCR.cmd',
    'Setup Dependencies.cmd',
    'Update PDF Viewing Optimizer.cmd',
]
CACHE_IGNORE = shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo')


def _assert_clean_member(name):
    parts = Path(name).parts
    if '__pycache__' in parts or name.lower().endswith(('.pyc', '.pyo')):
        raise ValueError(f'Forbidden cache/bytecode member in release: {name}')


def build(destination):
    destination=Path(destination).absolute()
    if destination.exists():raise FileExistsError('Release folder already exists; choose a new --output folder.')
    destination.parent.mkdir(parents=True,exist_ok=True)
    files=PROGRAM+QPDF+['README.md','README.txt','requirements.txt','package.json','package-lock.json']
    files += LAUNCHERS
    files += DOCS
    if len(files)!=len(set(files)):raise ValueError('Duplicate release member.')
    for name in files:_assert_clean_member(name)
    with tempfile.TemporaryDirectory(prefix='pdf-release-',dir=destination.parent) as temporary:
        staged=Path(temporary)/'release';staged.mkdir()
        archive_path=staged/'PDF Optimizer.zip'
        with zipfile.ZipFile(archive_path,'x',zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
            for name in files:archive.write(ROOT/name,name)
        skill=staged/'optimize-pdfs'
        shutil.copytree(ROOT/'skill',skill,ignore=CACHE_IGNORE)
        (skill/'scripts').mkdir()
        for name in PROGRAM+QPDF+['requirements.txt']:
            target=skill/'scripts'/name;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/name,target)
        with zipfile.ZipFile(archive_path) as archive:
            if set(archive.namelist())!=set(files):raise ValueError('Release file list mismatch.')
            for name in files:
                if archive.read(name)!=(ROOT/name).read_bytes():raise ValueError(f'ZIP mismatch: {name}')
        for name in PROGRAM+QPDF+['requirements.txt']:
            if (skill/'scripts'/name).read_bytes()!=(ROOT/name).read_bytes():raise ValueError(f'Skill mismatch: {name}')
        for skill_file in skill.rglob('*'):
            if skill_file.is_file():_assert_clean_member(str(skill_file.relative_to(skill)).replace('\\','/'))
        (staged/'file-hashes.json').write_text(json.dumps({name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
                                                       for name in files},indent=2)+'\n',encoding='utf-8')
        if destination.exists():raise FileExistsError('Release folder appeared during packaging.')
        staged.rename(destination)
    print(f'Verified {len(files)} ZIP members and {len(PROGRAM)+len(QPDF)+1} skill runtime files: {destination}')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'dist')
    build(parser.parse_args().output)
