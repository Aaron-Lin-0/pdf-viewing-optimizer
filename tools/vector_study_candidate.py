"""Build and independently verify a research-only bounded-placement PDF."""
from contextlib import closing
from pathlib import Path
import shutil

from pypdf import PdfWriter

from annotation_ink import compact_ink_runs, verify_ink_runs
from geometry import page_signature
from lossless_verify import strict_parsing, strict_reader, verify_lossless
from navigation import navigation_fingerprint
from pdf_runtime import build_qpdf_candidate, check_qpdf, filehash, qpdf_identity, temporary_directory
from viewing_copy import _prune_unreachable


def verify_bounded_candidate(source, candidate, manifest, *, inline_forms=False):
    with strict_parsing(),strict_reader(source) as original,strict_reader(candidate) as saved:
        if len(original.pages) != len(saved.pages):
            raise ValueError('Page count changed.')
        before,after = verify_ink_runs(original,saved,manifest,bounded=True,inline_forms=inline_forms)
        if navigation_fingerprint(original,before) != navigation_fingerprint(saved,after):
            raise ValueError('Retained annotations or document data changed.')
        for page in range(len(original.pages)):
            if page_signature(original,page) != page_signature(saved,page):
                raise ValueError(f'Page {page+1} drawing or resources changed.')
        return {'pages':len(original.pages),'converted_strokes':sum(map(len,before.values())),
                'original_drawing_and_retained_navigation':True,'bounded_saved_operands':True}


def build_bounded_candidate(source, destination, expected_sha256, *, keep_native=(), budget=None, inline_forms=False):
    source, destination = Path(source),Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    if filehash(source) != expected_sha256:
        raise ValueError('Source hash does not match the selected PDF.')
    identity = qpdf_identity(budget)
    check_qpdf(source,identity,budget)
    with temporary_directory(prefix='vector-study-',dir=destination.parent) as name:
        folder = Path(name)
        draft, packed = folder/'draft.pdf',folder/'packed.pdf'
        with strict_parsing(),strict_reader(source) as original,closing(PdfWriter(clone_from=original)) as writer:
            manifest = compact_ink_runs(writer,original,bounded=True,keep_native=keep_native,inline_forms=inline_forms)
            if not manifest['count']:
                return {'status':'no convertible runs','manifest':manifest}
            _prune_unreachable(writer)
            with draft.open('xb') as output:writer.write(output)
        if budget:budget.check('bounded candidate storage',(folder,))
        build_qpdf_candidate(draft,packed,budget,identity,strict=True)
        check_qpdf(packed,identity,budget)
        def check():
            if budget:budget.check('bounded candidate packing proof',(folder,))
        packing = verify_lossless(draft,packed,check)
        selected = min((draft,packed),key=lambda path:path.stat().st_size)
        digest = filehash(selected)
        structure = verify_bounded_candidate(source,selected,manifest,inline_forms=inline_forms)
        if filehash(source)!=expected_sha256 or filehash(selected)!=digest:
            raise ValueError('Source or candidate changed during verification.')
        with destination.open('xb') as output:
            try:
                with selected.open('rb') as copy:shutil.copyfileobj(copy,output)
                output.flush()
                if filehash(destination)!=digest or filehash(source)!=expected_sha256:
                    raise ValueError('Source or output changed during artifact creation.')
            except BaseException:
                output.close()
                destination.unlink()
                raise
    return {'status':'structural research candidate','source_sha256':expected_sha256,'candidate_sha256':digest,
            'bytes':destination.stat().st_size,'placement':structure,'packing':packing,'manifest':manifest}
