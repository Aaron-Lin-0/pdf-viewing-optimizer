"""Opt-in finite-resolution study copies; exact profiles never call this module."""
import hashlib
from contextlib import ExitStack, closing, contextmanager
import importlib.metadata
import json
import math
from pathlib import Path
import re
import shutil
from time import monotonic
import zlib

from lossless_verify import MAX_DECODED_BYTES, MAX_FILE_BYTES, UnsupportedPDF, _stream_digest, strict_parsing, strict_reader
from pdf_runtime import BITMAP_PAPERS, RunBudget, check_qpdf, filehash, qpdf_identity, temporary_directory, _run, build_qpdf_candidate
from rust_optimizer import FlpdfPacker, RustBitmapDeflater
from tools.normalize_boox import CLASSIC_INCREMENTAL_POLICY, STREAM_INCREMENTAL_POLICY, open_direct_input, snapshot_preparation

CONTRACT = 'bitmap-study-2'
MAX_ENCODED_IMAGE_BYTES = MAX_FILE_BYTES // 2
LOSSES = ('Pages become images. Zoom and print detail are limited, layer switching is lost, '
          'and the copy can be larger. Compare equations and small marks with the original. '
          'Handwriting annotations become pixels and lose editability in the copy. '
          'Links, comments, forms and hidden layers are unsupported.')
TEXT_LOSS = 'Visible text becomes pixels. Text search, selection, copying and OCR are lost in the study copy.'


class UnsupportedStudyFeature(ValueError):
    def __init__(self, message):
        super().__init__(message + ' Try Direct for this file.')


def study_losses(flatten_text):
    return LOSSES + ' ' + (TEXT_LOSS if flatten_text else 'PDFs with fonts or searchable text require Flatten text.')


def settings(paper='letter', dpi=300, flatten_text=False):
    if not isinstance(paper, str) or paper not in BITMAP_PAPERS or dpi not in (300, 450, 600):
        raise ValueError('Choose a supported Bitmap paper size and 300, 450 or 600 DPI.')
    if type(flatten_text) is not bool:
        raise ValueError('Flatten text requires an explicit true or false setting.')
    return {'paper': paper, 'dpi': dpi, 'flatten_text': flatten_text}


def acceptance_context(options, identity=None, *, _packer=None, _deflater=None):
    root = Path(__file__).resolve().parent
    names = ('bitmap_study.py', 'optimize_pdf.py', 'pdf_runtime.py', 'lossless_verify.py', 'navigation.py',
             'viewing_copy.py', 'tools/normalize_boox.py')
    packer = _packer or FlpdfPacker.configured()
    deflater = _deflater or RustBitmapDeflater.configured()
    if packer is not None or deflater is not None:
        names += ('rust_optimizer.py',)
    context = {'contract': CONTRACT, 'settings': options,
               'code_sha256': hashlib.sha256(b''.join((root/name).read_bytes() for name in names)).hexdigest(),
               'tools': {name: importlib.metadata.version(name) for name in ('pypdf', 'pypdfium2', 'Pillow')},
               'qpdf': list((identity or qpdf_identity())[1:])}
    if packer is not None:
        context['rust_packer'] = packer.identity
    if deflater is not None:
        context['rust_bitmap_deflater'] = deflater.identity
    return context



DRAWING_RESOURCES = {
    b'Do': '/XObject', b'gs': '/ExtGState', b'sh': '/Shading',
    b'CS': '/ColorSpace', b'cs': '/ColorSpace',
    b'SCN': '/Pattern', b'scn': '/Pattern', b'BDC': '/Properties', b'DP': '/Properties',
}
DEVICE_SPACES = {'/DeviceGray': '/DefaultGray', '/DeviceRGB': '/DefaultRGB', '/DeviceCMYK': '/DefaultCMYK'}
DEVICE_OPERATORS = {b'g': '/DeviceGray', b'G': '/DeviceGray', b'rg': '/DeviceRGB',
                    b'RG': '/DeviceRGB', b'k': '/DeviceCMYK', b'K': '/DeviceCMYK'}
RASTER_GEOMETRY_FIELDS = ('/MediaBox', '/CropBox', '/TrimBox', '/BleedBox', '/ArtBox', '/Rotate', '/UserUnit', '/Group')


def simple_ink_resources(appearance):
    from annotation_ink import inlineable
    from pypdf.generic import DictionaryObject, StreamObject

    resources = appearance.get('/Resources', DictionaryObject()).get_object()
    if not isinstance(resources, DictionaryObject) or set(resources) != {'/ExtGState'}:
        return False
    states = resources['/ExtGState']
    if not isinstance(states, DictionaryObject) or set(states) != {'/GS'}:
        return False
    state = states['/GS']
    if not isinstance(state, DictionaryObject) or isinstance(state, StreamObject) or '/Font' in state:
        return False
    data = appearance.get_data()
    tokens = data.split()
    # The generic walk checks resource operands. Only the initial, resolved /GS
    # selection may use a resource in this complete literal drawing grammar.
    return (tokens[:2] == [b'/GS', b'gs'] and tokens.count(b'gs') == 1 and b'\x0b' not in data
            and inlineable(appearance))


def check_drawing_resources(page, reader, annotation_forms=()):
    """Resolve resources used by page drawing before a renderer can omit them."""
    from pypdf.generic import ArrayObject, ContentStream, DictionaryObject, NameObject, NullObject, StreamObject

    def resolve(resources, category, name):
        entries = resources.get(category, DictionaryObject()).get_object()
        if not isinstance(entries, DictionaryObject) or not isinstance(name, NameObject) or name not in entries:
            raise ValueError(f'Unresolved drawing resource {category} {name}.')
        value = entries[name]
        if isinstance(value, NullObject):
            raise ValueError(f'Unresolved drawing resource {category} {name}.')
        return value

    def color(space, resources, active=(), default=True):
        space = space.get_object()
        if id(space) in active or len(active) >= 64:
            raise ValueError('Cyclic or excessively nested drawing color space.')
        nested = (*active, id(space))
        if isinstance(space, NameObject):
            if space in DEVICE_SPACES:
                entries = resources.get('/ColorSpace', DictionaryObject()).get_object()
                if not isinstance(entries, DictionaryObject):
                    raise ValueError('Invalid drawing color-space resources.')
                if default and DEVICE_SPACES[space] in entries:
                    value = resolve(resources, '/ColorSpace', NameObject(DEVICE_SPACES[space]))
                    color(value, resources, nested, default=False)
            elif space != '/Pattern':
                color(resolve(resources, '/ColorSpace', space), resources, nested, default)
        elif isinstance(space, ArrayObject) and space and isinstance(space[0], NameObject):
            kind = space[0]
            if kind in ('/Indexed', '/Separation', '/DeviceN') or (kind == '/Pattern' and len(space) > 1):
                base = 2 if kind in ('/Separation', '/DeviceN') else 1
                if len(space) <= base:
                    raise ValueError('Drawing color space has no base or alternate space.')
                color(space[base], resources, nested, default)
            elif kind == '/ICCBased':
                if len(space) != 2 or not isinstance(space[1].get_object(), StreamObject):
                    raise ValueError('Unresolved drawing ICC profile.')
                profile = space[1].get_object()
                if '/Alternate' in profile:
                    color(profile['/Alternate'], resources, nested, default)
            elif kind not in ('/CalGray', '/CalRGB', '/Lab', '/Pattern'):
                raise ValueError('Unsupported drawing color space.')
        else:
            raise ValueError('Unresolved drawing color space.')

    def shading(value, resources):
        if not isinstance(value, DictionaryObject) or '/ShadingType' not in value or '/ColorSpace' not in value:
            raise ValueError('Unresolved drawing shading.')
        color(value['/ColorSpace'], resources)

    def font(value):
        if not isinstance(value, DictionaryObject) or value.get('/Subtype') not in (
                '/Type1', '/MMType1', '/TrueType', '/Type0'):
            raise UnsupportedStudyFeature('Unsupported drawing font.')
        if value.get('/Subtype') == '/Type0':
            descendants = value.get('/DescendantFonts', ArrayObject()).get_object()
            if (not isinstance(descendants, ArrayObject) or len(descendants) != 1 or
                    not isinstance(descendants[0].get_object(), DictionaryObject) or
                    descendants[0].get_object().get('/Subtype') not in ('/CIDFontType0', '/CIDFontType2')):
                raise UnsupportedStudyFeature('Unresolved composite drawing font.')

    def image(value, resources, active=()):
        if not isinstance(value, StreamObject) or value.get('/Subtype') != '/Image':
            raise ValueError('Unresolved drawing image or mask.')
        if id(value) in active or len(active) >= 64:
            raise ValueError('Cyclic or excessively nested drawing image mask.')
        if '/ColorSpace' in value:
            color(value['/ColorSpace'], resources)
        for key in ('/Mask', '/SMask'):
            if key in value:
                mask = value[key]
                if (key == '/Mask' and isinstance(mask, ArrayObject)) or mask == '/None':
                    continue
                image(mask, resources, (*active, id(value)))

    page_resources = page.get('/Resources', DictionaryObject()).get_object()
    visited = set()

    def walk(stream, resources, active=()):
        if not isinstance(resources, DictionaryObject):
            raise ValueError('Unresolved drawing resource dictionary.')
        if id(stream) in active or len(active) >= 64:
            raise ValueError('Cyclic or excessively nested drawing stream.')
        key = (id(stream), id(resources))
        if key in visited:
            return
        nested = (*active, id(stream))
        content = stream if isinstance(stream, ContentStream) else ContentStream(stream, reader)
        for operands, op in content.operations:
            if op == b'Tf':
                if len(operands) != 2:
                    raise ValueError('Invalid font selection operands.')
                font(resolve(resources, '/Font', operands[0]))
                continue
            if op in DEVICE_OPERATORS:
                color(NameObject(DEVICE_OPERATORS[op]), resources)
                continue
            if op == b'INLINE IMAGE':
                settings = operands['settings']
                if '/CS' in settings or '/ColorSpace' in settings:
                    space = settings.get('/CS', settings.get('/ColorSpace'))
                    aliases = {'/G': '/DeviceGray', '/RGB': '/DeviceRGB', '/CMYK': '/DeviceCMYK'}
                    if isinstance(space, NameObject) and space in aliases:
                        space = NameObject(aliases[space])
                    color(space, resources)
                continue
            category = DRAWING_RESOURCES.get(op)
            if category is None:
                continue
            if op in (b'BDC', b'DP', b'SCN', b'scn'):
                name = operands[-1] if operands else None
                if op in (b'SCN', b'scn') and not isinstance(name, NameObject):
                    continue
                if op in (b'BDC', b'DP') and len(operands) == 2 and isinstance(name, DictionaryObject):
                    continue
                expected_count = 2 if op in (b'BDC', b'DP') else len(operands)
            else:
                name = operands[0] if len(operands) == 1 else None
                expected_count = 1
            if len(operands) != expected_count or not isinstance(name, NameObject):
                raise ValueError(f'Invalid drawing resource operands for {op.decode()}.')
            if category == '/ColorSpace':
                color(name, resources)
                continue
            value = resolve(resources, category, name)
            if category == '/XObject':
                if isinstance(value, StreamObject) and value.get('/Subtype') == '/Form':
                    form(value, nested)
                else:
                    image(value, resources)
            elif not isinstance(value, DictionaryObject):
                raise ValueError(f'Invalid drawing resource {category} {name}.')
            elif category == '/ExtGState':
                if '/Font' in value:
                    selection = value['/Font']
                    if not isinstance(selection, ArrayObject) or len(selection) != 2:
                        raise ValueError('Invalid graphics-state font selection.')
                    font(selection[0].get_object())
                if '/SMask' in value and value['/SMask'] != '/None':
                    mask = value['/SMask']
                    if not isinstance(mask, DictionaryObject) or '/G' not in mask:
                        raise ValueError('Unresolved drawing soft mask.')
                    form(mask['/G'], nested)
            elif category == '/Shading':
                shading(value, resources)
            elif category == '/Pattern':
                if value.get('/PatternType') == 1 and isinstance(value, StreamObject) and '/Resources' in value:
                    walk(value, value['/Resources'], nested)
                elif value.get('/PatternType') == 2 and '/Shading' in value:
                    shading(value['/Shading'], resources)
                else:
                    raise ValueError('Unresolved drawing pattern.')
        visited.add(key)

    def form(value, active):
        if not isinstance(value, StreamObject) or value.get('/Subtype') != '/Form':
            raise ValueError('Unresolved drawing Form.')
        resources = value['/Resources'] if '/Resources' in value else page_resources
        if '/Group' in value and '/CS' in value['/Group']:
            color(value['/Group']['/CS'], resources)
        walk(value, resources, active)

    contents = page.get_contents()
    if contents is not None:
        walk(contents, page_resources)
    for appearance in annotation_forms:
        if not simple_ink_resources(appearance):
            form(appearance, ())


def study_handwriting(page, visible_layers, page_number):
    from annotation_ink import STATIC_INK_KEYS, boox_handwriting_marker, has_interactive_data, layer_of
    from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NumberObject, StreamObject

    if page.get('/AA'):
        raise UnsupportedStudyFeature('Study copy does not support page actions.')
    references = page.get('/Annots')
    if not references:
        return 0, ()
    references = references.get_object()
    if not isinstance(references, ArrayObject):
        raise UnsupportedStudyFeature('Invalid page annotations.')

    def numbers(values, count=None):
        if not isinstance(values, ArrayObject) or count is not None and len(values) != count:
            return False
        for reference in values:
            value = reference.get_object()
            if not isinstance(value, (NumberObject, FloatObject)) or not math.isfinite(float(value)):
                return False
        return True

    def bounds(box):
        return (numbers(box, 4) and box[0].get_object() < box[2].get_object() and
                box[1].get_object() < box[3].get_object())

    ink_keys = STATIC_INK_KEYS | {'/InkList'}
    boox_keys = ink_keys | {'/OnyxMatrix', '/OnyxRect', '/Rotate', '/onyx_arrow_direction'}
    appearances = []
    for reference in references:
        annotation = reference.get_object()
        if not isinstance(annotation, DictionaryObject) or isinstance(annotation, StreamObject):
            raise UnsupportedStudyFeature('Invalid page annotation.')
        subtype = annotation.get('/Subtype', 'unknown')
        ink = subtype == '/Ink'
        boox = boox_handwriting_marker(annotation)
        if (not (ink or boox) or
                annotation.get('/Type', '/Annot') != '/Annot' or
                set(annotation) - (boox_keys if boox else ink_keys) or has_interactive_data(annotation)):
            raise UnsupportedStudyFeature(f'Page {page_number} has an unsupported {subtype} annotation. '
                                          'Study copy does not support links, comments, forms or other interactive annotations.')
        flags = annotation['/F'] if '/F' in annotation else 0
        # Printing, editing and locking bits do not hide the on-screen mark.
        if not isinstance(flags, int) or flags & ~(4 | 64 | 128 | 512):
            raise UnsupportedStudyFeature('This handwriting annotation uses unsupported visibility flags.')
        layer = layer_of(annotation)
        if layer is not None and id(layer) not in visible_layers:
            raise UnsupportedStudyFeature('This handwriting annotation has an unresolved or unsupported layer.')
        if not bounds(annotation['/Rect'] if '/Rect' in annotation else None):
            raise UnsupportedStudyFeature('This handwriting annotation has an invalid rectangle.')
        opacity = annotation['/CA'] if '/CA' in annotation else 1
        if not isinstance(opacity, (int, FloatObject)) or not 0 <= opacity <= 1:
            raise UnsupportedStudyFeature('This handwriting annotation has invalid opacity.')
        if ink:
            paths = annotation['/InkList'] if '/InkList' in annotation else None
            if not isinstance(paths, ArrayObject) or not paths:
                raise UnsupportedStudyFeature('This handwriting annotation has an invalid ink path.')
            for reference in paths:
                path = reference.get_object()
                if not numbers(path) or len(path) < 4 or len(path) % 2:
                    raise UnsupportedStudyFeature('This handwriting annotation has an invalid ink path.')
            if '/AP' not in annotation:
                continue
        ap = annotation['/AP'] if '/AP' in annotation else None
        if not isinstance(ap, DictionaryObject) or isinstance(ap, StreamObject) or set(ap) != {'/N'}:
            raise UnsupportedStudyFeature('This handwriting annotation needs one normal appearance.')
        form = ap['/N']
        if (not isinstance(form, StreamObject) or form.get('/Subtype') != '/Form' or
                '/OC' in form or not bounds(form['/BBox'] if '/BBox' in form else None)):
            raise UnsupportedStudyFeature('This handwriting annotation has an unsupported appearance.')
        if '/Matrix' in form:
            matrix = form['/Matrix']
            if not numbers(matrix, 6):
                raise UnsupportedStudyFeature('This handwriting appearance has an invalid transform.')
            a, b, c, d, _, _ = (float(value.get_object()) for value in matrix)
            determinant = a*d - b*c
            if not math.isfinite(determinant) or determinant == 0:
                raise UnsupportedStudyFeature('This handwriting appearance has an invalid transform.')
        appearances.append(form)
    return len(references), appearances


def inventory(reader, *, flatten_text=False, progress=None):
    from navigation import _current_objects
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject
    root = reader.trailer['/Root']
    # shortcut: positional navigation needs a calibrated coordinate mapper before support expands.
    if any(key in root for key in ('/AcroForm', '/OpenAction', '/AA', '/Dests', '/StructTreeRoot')):
        raise UnsupportedStudyFeature('Study copy does not yet support forms, actions, named targets or tagged content.')
    names = root['/Names'] if '/Names' in root else {}
    if any(key != '/EmbeddedFiles' for key in names):
        raise UnsupportedStudyFeature('Study copy supports attachment names only; other named features are unsupported.')
    for obj in _current_objects(reader):
        if not isinstance(obj, DictionaryObject): continue
        if obj.get('/Type') == '/OCMD':
            raise UnsupportedStudyFeature('Optional-content membership expressions need separate study-copy qualification.')
        if not flatten_text and (obj.get('/Type') == '/Font' or obj.get('/Font')):
            raise ValueError('Font-bearing input may contain search text. Enable Flatten text for a bitmap copy, or use Direct.')
    outline = root.get('/Outlines')
    bookmark = outline.get_object().get('/First') if outline else None
    visited = set()
    pending = [bookmark] if bookmark else []
    page_count = len(reader.pages)
    page_ids = {(page.indirect_reference.idnum, page.indirect_reference.generation) for page in reader.pages}
    while pending:
        node = pending.pop().get_object()
        if not isinstance(node, DictionaryObject) or id(node) in visited:
            raise UnsupportedStudyFeature('Invalid or cyclic bookmark tree.')
        visited.add(id(node))
        if '/A' in node:
            action = node['/A']
            if ('/Dest' in node or action['/S'] != '/GoTo' or
                    set(action) - {'/Type', '/S', '/D'}):
                raise UnsupportedStudyFeature('Study copy does not support bookmark actions beyond a local page jump.')
            destination = action['/D']
        else:
            destination = node['/Dest'] if '/Dest' in node else None
        if (not isinstance(destination, ArrayObject) or len(destination) != 2 or
                not isinstance(destination[1], NameObject) or destination[1] != '/Fit' or
                not isinstance(destination[0], IndirectObject) or
                (destination[0].idnum, destination[0].generation) not in page_ids):
            raise UnsupportedStudyFeature('Study copy requires whole-page bookmarks that target an existing page directly.')
        pending.extend(node[key] for key in ('/Next', '/First') if key in node)
    layers = root.get('/OCProperties')
    groups = []
    if layers:
        layers = layers.get_object()
        groups = layers['/OCGs'] if '/OCGs' in layers else []
        default = layers['/D'] if '/D' in layers else {}
        if (layers.get('/Configs') or default.get('/BaseState', '/ON') != '/ON' or
                any(default.get(k) for k in ('/OFF', '/AS', '/RBGroups')) or
                any(set(group.get_object().get('/Usage', {})) - {'/CreatorInfo'} for group in groups)):
            raise UnsupportedStudyFeature('Hidden, alternate or automatic layer states are unsupported in study copies.')
    visible_layers = {id(ref.get_object()) for ref in groups if ref.get_object().get('/Type') == '/OCG'}
    ink_counts = []
    for page_number, page in enumerate(reader.pages, 1):
        count, appearances = study_handwriting(page, visible_layers, page_number)
        ink_counts.append(count)
        check_drawing_resources(page, reader, appearances)
        if progress is not None:
            progress(page_number, page_count)
    return {'pages': page_count, 'flattened_layers': len(groups),
            'bookmarks': len(visited), 'attachments': list(reader.attachments), 'page_ink_counts': ink_counts}


def _raster_geometry(reader_page, page, paper, dpi):
    # PDFium reports canvas units before the PDF page's physical unit is applied.
    unit = float(reader_page['/UserUnit']) if '/UserUnit' in reader_page else 1
    canvas_width, canvas_height = page.get_size()
    sw, sh = canvas_width * unit, canvas_height * unit
    pw, ph = BITMAP_PAPERS[paper][1] or (sw, sh)
    if not all(math.isfinite(v) and v > 0 for v in (unit, sw, sh, pw, ph)):
        raise ValueError('This PDF has an invalid page size.')
    scale = min(pw / sw, ph / sh)
    render_scale = scale * unit * dpi / 72
    pixels = math.ceil(canvas_width * render_scale) * math.ceil(canvas_height * render_scale)
    if pixels > 40_000_000:
        raise ValueError('This page is too large at the selected paper size and resolution. Choose a smaller paper size or a lower DPI.')
    return pw, ph, sw * scale, sh * scale, render_scale, pixels


@contextmanager
def open_bitmap_input(source, budget=None):
    with open_direct_input(source, budget) as (reader, policy):
        if policy not in (False, True, CLASSIC_INCREMENTAL_POLICY, STREAM_INCREMENTAL_POLICY):
            raise UnsupportedPDF('This PDF save layout requires Direct optimization.')
        yield reader, policy


def preflight(source, *, paper='letter', dpi=300, flatten_text=False, progress=None):
    import pypdfium2 as pdfium

    settings(paper, dpi, flatten_text)
    with open_bitmap_input(source) as (reader, snapshot):
        summary = inventory(reader, flatten_text=flatten_text, progress=progress)
        summary['current_revision'] = snapshot
        with pdfium.PdfDocument(source) as document:
            if len(document) != summary['pages']:
                raise ValueError('The PDF readers disagree about the number of pages.')
            minimum_bytes = 0
            for index, reader_page in enumerate(reader.pages):
                with closing(document[index]) as page:
                    try:
                        *_, pixels = _raster_geometry(reader_page, page, paper, dpi)
                    except ValueError as exc:
                        raise ValueError(f'Page {index + 1}. {exc}') from exc
                    minimum_bytes += pixels
                    if minimum_bytes > MAX_DECODED_BYTES:
                        raise ValueError(f'By page {index + 1}, even grayscale images exceed the study copy’s decoded-image limit. '
                                         'Choose a smaller paper size, lower the DPI, or use Direct.')
        return summary


def feature_signature(reader, ink_counts=()):
    from navigation import navigation_fingerprint
    excluded_ink = {index: range(count) for index, count in enumerate(ink_counts) if count}
    return navigation_fingerprint(reader, excluded_ink, _omit_catalog=('/OCProperties',),
                                  _omit_page_fields=RASTER_GEOMETRY_FIELDS)


def drop_replaced_page_payloads(reader):
    """Detach discarded page data before cloning. PDFium reads the original bytes."""
    for page in reader.pages:
        # pypdf clones from the catalog's page nodes, not the flattened page views.
        node = page.indirect_reference.get_object()
        for key in ('/Contents', '/Resources', '/Annots'):
            node.pop(key, None)
            page.pop(key, None)


def prepare_source(source, working, identity, budget):
    """Resolve only the known malformed xref wrapper, with complete logical proof."""
    import subprocess
    result = _run([identity[0], '--check', str(source)], 1800, budget, 'source syntax',
                  capture_output=True, text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode == 0 and not result.stderr.strip(): return source, None
    warnings = result.stderr.strip().splitlines()
    prefix = 'WARNING: '+str(source)
    if (result.returncode != 3 or len(warnings) != 3 or
            not re.fullmatch(re.escape(prefix)+r' \(xref stream: object \d+ \d+, offset \d+\): expected endobj', warnings[0]) or
            warnings[1] != prefix+': xref entry for the xref stream itself is missing - a common error handled correctly by qpdf and most other applications' or
            warnings[2] != 'qpdf: operation succeeded with warnings'):
        raise ValueError('Unresolved source syntax warnings: '+result.stderr[-1500:])
    snapshot = working/'source-snapshot.pdf'
    from pypdf.generic import ArrayObject, DecodedStreamObject, NameObject, NumberObject
    from pypdf.generic import IndirectObject
    with strict_parsing(), strict_reader(source) as reader:
        if len(reader.quick_xref_ids) != 1: raise ValueError('Expected one source xref stream.')
        number, generation = next(iter(reader.quick_xref_ids))
        offset = reader._startxref
        original = reader.get_object(IndirectObject(number, generation, reader))
        widths = list(original['/W'])
        index = list(original.get('/Index', [0, original['/Size']]))
        if (generation != 0 or original.get('/Filter') or original.get('/DecodeParms') or
                len(widths) != 3 or any(not 1 <= w <= 8 for w in widths) or len(index) % 2 or
                any(start <= number < start+count for start, count in zip(index[::2], index[1::2])) or
                any(value >= offset for rows in reader.xref.values() for n, value in rows.items() if n and value)):
            raise ValueError('Unsupported xref wrapper layout.')
        raw = original._data
        if len(raw) != sum(index[1::2])*sum(widths) or len(raw) > 16*1024**2:
            raise ValueError('Invalid or oversized xref stream.')
        wrapper = DecodedStreamObject()
        wrapper.update({NameObject(k): v for k, v in original.items() if k != '/Length'})
        wrapper[NameObject('/Index')] = ArrayObject([NumberObject(v) for v in [*index, number, 1]])
        wrapper[NameObject('/Size')] = NumberObject(max(original['/Size'], number+1))
        wrapper.set_data(raw + b''.join(v.to_bytes(w, 'big') for v, w in zip((1, offset, 0), widths)))
        with source.open('rb') as incoming, snapshot.open('xb') as output:
            remaining = offset
            while remaining:
                budget.check('xref byte copy', (working,))
                block = incoming.read(min(1024**2, remaining))
                if not block: raise ValueError('Source ended before its xref stream.')
                output.write(block); remaining -= len(block)
            output.write(f'{number} 0 obj\n'.encode())
            wrapper.write_to_stream(output)
            output.write(f'\nendobj\nstartxref\n{offset}\n%%EOF\n'.encode())
        check_qpdf(snapshot, identity, budget)
        proof = verify_xref_snapshot(source, snapshot, reader, number, offset, budget)
    return snapshot, {'policy': 'study-xref-wrapper-1', 'source_sha256': filehash(source),
                      'snapshot_sha256': filehash(snapshot), 'warnings': warnings, 'preservation': proof}


def verify_xref_snapshot(source, snapshot, reader, number, offset, budget):
    from io import BytesIO
    def trailer_bytes(document):
        from pypdf.generic import DictionaryObject
        output = BytesIO()
        DictionaryObject({k: v for k, v in document.trailer.items() if k != '/Size'}).write_to_stream(output)
        return output.getvalue()
    with source.open('rb') as before, snapshot.open('rb') as after:
        remaining = offset
        while remaining:
            budget.check('xref byte proof', (snapshot,))
            count = min(1024**2, remaining)
            if before.read(count) != after.read(count): raise ValueError('Original object bytes changed.')
            remaining -= count
    with strict_reader(snapshot) as saved:
        actual = {g: dict(rows) for g, rows in saved.xref.items()}
        actual.get(0, {}).pop(number, None)
        if (actual != reader.xref or saved.xref_objStm != reader.xref_objStm or
                trailer_bytes(saved) != trailer_bytes(reader)):
            raise ValueError('Xref bindings or document trailer changed.')
    return {'complete': True, 'method': 'identical object bytes, index bindings and trailer',
            'object_region_bytes': offset}



def optimize_bitmap(source, destination, expected_source_sha256=None, checkpoint=None,
                    time_budget_seconds=None, disk_budget_bytes=None, *, paper='letter', dpi=300, flatten_text=False,
                    skip_verification=False):
    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, DictionaryObject, NameObject, NumberObject, FloatObject,
                               DecodedStreamObject, EncodedStreamObject)
    from PIL import ImageChops
    import pypdfium2 as pdfium

    options = settings(paper, dpi, flatten_text)
    source = Path(source).expanduser().absolute()
    destination = Path(destination).expanduser().absolute()
    targets = [destination, destination.with_suffix('.json'), destination.with_suffix('.md')]
    if any(p.exists() or p.is_symlink() for p in targets):
        raise FileExistsError('Output/report already exists. Choose a new filename.')
    if not destination.parent.is_dir():
        raise ValueError('The output folder does not exist.')
    for value in (time_budget_seconds, disk_budget_bytes):
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise ValueError('Budgets must be finite and positive.')
    checkpoint = Path(checkpoint).absolute() if checkpoint else destination.with_suffix('.checkpoint')
    if checkpoint.is_symlink() or checkpoint.parent.resolve() != destination.parent.resolve():
        raise ValueError('Checkpoint must stay beside the output and must not be a shortcut.')
    budget = RunBudget(time_budget_seconds, disk_budget_bytes, checkpoint)
    source_hash = filehash(source)
    if expected_source_sha256 is not None and (not re.fullmatch('[0-9a-fA-F]{64}', expected_source_sha256) or
                                               source_hash != expected_source_sha256.lower()):
        raise ValueError('Original does not match the reviewed source hash.')
    report = {'status': 'optimized', 'profile': 'bitmap', 'contract': CONTRACT, 'settings': options,
              'source': str(source), 'source_sha256': source_hash, 'source_bytes': source.stat().st_size,
              'losses': study_losses(flatten_text), 'rendering_performance': 'not measured', 'browser_checks': 'not run',
              'semantic_review': 'not performed', 'pages_with_searchable_text_flattened': 0, 'pages': [], 'stages': []}
    if skip_verification:report.update(status='unverified',skip_verification=True)
    with temporary_directory(prefix='pdf-study-', dir=destination.parent) as temporary:
        working = Path(temporary)
        stage_name, stage_started = None, budget.started

        def stage(name):
            nonlocal stage_name, stage_started
            if name == stage_name:
                return
            now = monotonic()
            if stage_name is not None:
                report['stages'].append({'stage': stage_name, 'wall_seconds': now - stage_started})
                stage_started = now
            stage_name = name
            if name is not None:
                print('Stage: '+name, flush=True)
            else:
                report['total_elapsed_seconds'] = now - budget.started

        def check(stage):
            budget.check(stage, (working,))
        def fresh():
            if filehash(source) != source_hash:
                raise ValueError('Original changed during processing.')
        stage('study input checks')
        check('input checks')
        identity = qpdf_identity(budget)
        packer = None if skip_verification else FlpdfPacker.configured()
        deflater = RustBitmapDeflater.configured()
        if deflater is not None:
            report['bitmap_compression'] = {'rust_pages': 0, 'python_pages': 0}
        with ExitStack() as readers:
            reader, snapshot = readers.enter_context(open_bitmap_input(source, budget))
            if snapshot:
                stage('study current-revision snapshot')
                prepared = working/'current.pdf'
                prepare, _ = snapshot_preparation(snapshot, reader)
                proof = prepare(source, prepared, identity=identity, budget=budget, expected_source_sha256=source_hash)
                proof.pop('path')
            else:
                prepared, proof = prepare_source(source, working, identity, budget)
            report['source_preparation'] = proof
            if prepared != source:
                readers.close()
                readers.enter_context(strict_parsing())
                reader = readers.enter_context(strict_reader(prepared))
            def drawing_progress(done, total):
                check('study drawing checks')
                print(f'Study drawing pages checked: {done}/{total}', flush=True)

            stage('study drawing checks')
            report['inventory'] = inventory(reader, flatten_text=flatten_text, progress=drawing_progress)
            ink_counts = report['inventory']['page_ink_counts']
            report['ink_annotations_flattened'] = sum(ink_counts)
            if not skip_verification:
                expected_features = feature_signature(reader, ink_counts)
                report['acceptance_context'] = acceptance_context(options, identity, _packer=packer, _deflater=deflater)
            stage('study writer preparation')
            drop_replaced_page_payloads(reader)
            with closing(PdfWriter(clone_from=reader)) as writer:
                writer._root_object.pop('/OCProperties', None)
                page_count = len(writer.pages)
                encoded_bytes = decoded_bytes = 0
                stage('study rasterization')
                for index, target in enumerate(writer.pages):
                    check('page rasterization')
                    # Reopen per page to release accumulated renderer resources on dense notebooks.
                    with pdfium.PdfDocument(prepared) as document:
                        if len(document) != page_count: raise ValueError('Renderer page count disagrees with parser.')
                        page = document[index]
                        try:
                            if ink_counts[index] and pdfium.raw.FPDFPage_GetAnnotCount(page.raw) != ink_counts[index]:
                                raise ValueError(f'The PDF readers disagree about the handwriting on page {index+1}.')
                            with closing(page.get_textpage()) as text:
                                if text.count_chars():
                                    if not flatten_text:
                                        raise ValueError('Searchable text requires Flatten text for a bitmap copy. Use Direct to keep it searchable.')
                                    report['pages_with_searchable_text_flattened'] += 1
                            pw, ph, width, height, render_scale, _ = _raster_geometry(reader.pages[index], page, paper, dpi)
                            bitmap = page.render(scale=render_scale, draw_annots=True)
                            try:
                                image = bitmap.to_pil().convert('RGB')
                            finally:
                                bitmap.close()
                        finally:
                            page.close()
                    try:
                        channels = image.split()
                        gray = all(ImageChops.difference(channels[0], channel).getbbox() is None for channel in channels[1:])
                        for channel in channels: channel.close()
                        if gray:
                            rgb = image; image = rgb.convert('L'); rgb.close()
                        raw = image.tobytes()
                        decoded_bytes += len(raw)
                        if decoded_bytes > MAX_DECODED_BYTES:
                            raise ValueError('Study document exceeds the total decoded image limit; choose lower DPI or split the input.')
                        encoded = deflater.compress(raw) if deflater is not None else None
                        if deflater is not None:
                            engine = 'python_pages' if encoded is None else 'rust_pages'
                            report['bitmap_compression'][engine] += 1
                        stream = EncodedStreamObject()
                        stream._data = zlib.compress(raw, 6) if encoded is None else encoded
                        encoded_bytes += len(stream._data)
                        if encoded_bytes > MAX_ENCODED_IMAGE_BYTES:
                            raise ValueError('Study document exceeds the total encoded image limit; choose lower DPI or split the input.')
                        stream.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Image'),
                                       NameObject('/Width'): NumberObject(image.width), NameObject('/Height'): NumberObject(image.height),
                                       NameObject('/BitsPerComponent'): NumberObject(8), NameObject('/Filter'): NameObject('/FlateDecode'),
                                       NameObject('/ColorSpace'): NameObject('/DeviceGray' if gray else '/DeviceRGB')})
                        for key in (*RASTER_GEOMETRY_FIELDS, '/Annots'):
                            target.pop(key, None)
                        paper_points = [FloatObject(pw), FloatObject(ph)]
                        target[NameObject('/MediaBox')] = ArrayObject([NumberObject(0), NumberObject(0), *paper_points])
                        target[NameObject('/CropBox')] = target['/MediaBox']
                        target[NameObject('/Rotate')] = NumberObject(0)
                        target[NameObject('/UserUnit')] = NumberObject(1)
                        target[NameObject('/Resources')] = DictionaryObject({NameObject('/XObject'): DictionaryObject({NameObject('/StudyImage'): writer._add_object(stream)})})
                        content = DecodedStreamObject()
                        placement = [FloatObject(value).myrepr() if value else '0'
                                     for value in (width, height, (pw-width)/2, (ph-height)/2)]
                        w, h, x, y = placement
                        content.set_data(f'q {w} 0 0 {h} {x} {y} cm /StudyImage Do Q\n'.encode())
                        target[NameObject('/Contents')] = writer._add_object(content)
                        report['pages'].append({'page': index+1, 'pixels': list(image.size),
                                                'paper_points': [float(value.myrepr()) for value in paper_points],
                                                'image_sha256': hashlib.sha256(raw).hexdigest(), 'color': image.mode,
                                                'content_sha256': hashlib.sha256(content.get_data()).hexdigest(),
                                                'placement_points': list(map(float, placement))})
                    finally:
                        image.close()
                    del raw
                    print(f'Study pages rasterized: {index+1}/{page_count}', flush=True)
                candidate = working/'candidate.pdf'
                from viewing_copy import _prune_unreachable
                _prune_unreachable(writer)
                writer.write(candidate)
                if not skip_verification:stage('study packing')
        def verify_saved(path):
            check('saved verification')
            stage('study saved verification')
            check_qpdf(path, identity, budget)
            with strict_parsing(), strict_reader(path) as saved:
                if len(saved.pages) != len(report['pages']): raise ValueError('Page count changed.')
                decoded_work = [0]
                for page, record in zip(saved.pages, report['pages']):
                    check('image verification')
                    image = page['/Resources']['/XObject']['/StudyImage']
                    if image.get('/Filter') != '/FlateDecode' or '/DecodeParms' in image:
                        raise ValueError('Unexpected transport for saved study image.')
                    count, digest = _stream_digest(image._data, True, lambda: check('image verification'), decoded_work)
                    width, height = record['pixels']
                    channels = 1 if record['color'] == 'L' else 3
                    if (count != width * height * channels or digest.hex() != record['image_sha256'] or
                            [image['/Width'], image['/Height']] != record['pixels'] or
                            hashlib.sha256(page.get_contents().get_data()).hexdigest() != record['content_sha256'] or
                            list(map(float, page.mediabox)) != [0, 0, *record['paper_points']] or
                            list(map(float, page.cropbox)) != [0, 0, *record['paper_points']] or
                            page.rotation != 0 or page.get('/UserUnit', 1) != 1 or
                            image['/BitsPerComponent'] != 8 or image['/ColorSpace'] !=
                            ('/DeviceGray' if record['color'] == 'L' else '/DeviceRGB')):
                        raise ValueError('Saved study image changed.')
                    print(f"Study pages verified: {record['page']}/{page_count}", flush=True)
                if feature_signature(saved) != expected_features:
                    raise ValueError('Metadata, bookmarks, labels, attachments or retained private data changed.')
            return True

        if not skip_verification:check('study packing')
        native = working/'rust-packed.pdf'
        if skip_verification:
            report['verification'] = {'complete': False, 'coverage': 'skipped'}
        elif packer is not None and packer.try_pack(candidate, native, budget, report, verify_saved):
            candidate = native
        else:
            packed = working/'packed.pdf'
            stage('study packing')
            build_qpdf_candidate(candidate, packed, budget, identity, strict=True)
            verify_saved(packed)
            candidate = packed
        candidate_hash = filehash(candidate)
        if (report.get('packing', {}).get('engine') == 'flpdf' and
                candidate_hash != report['packing']['verified_sha256']):
            raise ValueError('The Rust-packed study copy changed after verification.')
        if not skip_verification:
            report['verification'] = {'complete': True, 'coverage': 'all saved image payloads and qpdf syntax; human meaning review pending'}
        report.update(output=str(destination), output_sha256=candidate_hash, output_bytes=candidate.stat().st_size)
        created = []
        try:
            stage('publication')
            fresh(); check('publication')
            if packer is not None: packer.check_identity()
            if deflater is not None: deflater.check_identity()
            with destination.open('xb') as output:
                created.append(destination)
                with candidate.open('rb') as stream: shutil.copyfileobj(stream, output)
            if filehash(destination) != report['output_sha256']: raise ValueError('Published checksum mismatch.')
            stage(None)
            for target, body in ((targets[1], json.dumps(report, indent=2)),
                                 (targets[2], ('# Unverified bitmap study copy' if skip_verification else '# Experimental bitmap study copy')+'\n\n'+report['losses']+'\n\n'+
                                  f"{BITMAP_PAPERS[paper][0]} at {dpi} DPI. {len(report['pages'])} pages.\n\n"+
                                  f"Pages with searchable text flattened: {report['pages_with_searchable_text_flattened']}.\n\n"+
                                  f"Handwriting annotations rasterized: {report['ink_annotations_flattened']}.\n\n"+
                                  (f"Packing engine: {report['packing']['engine']}.\n\n" if 'packing' in report else '')+
                                  (f"Images compressed by Rust: {report['bitmap_compression']['rust_pages']}.\n\n"
                                   if 'bitmap_compression' in report else '')+
                                  f"Source SHA256: {source_hash}\n\nOutput SHA256: {report['output_sha256']}\n\n"+
                                  f"Processing took {report['total_elapsed_seconds']:.2f} s.\n\n"+
                                  ''.join(f"- {row['stage'].removeprefix('study ').capitalize()} took {row['wall_seconds']:.2f} s.\n"
                                          for row in report['stages'])+'\n'+
                                  ('Output verification was skipped. Compare the copy with the original. ' if skip_verification else
                                   'All saved images and placement programs checked. Retained document features compared. ')+
                                  'Viewing performance unmeasured; human meaning review pending.\n')):
                fresh(); check('report publication')
                with target.open('x', encoding='utf-8') as stream:
                    created.append(target); stream.write(body)
            fresh(); check('completion')
        except BaseException:
            for target in created: target.unlink(missing_ok=True)
            raise
    print('Unverified study copy saved.' if skip_verification else
          'Study copy created; human review required. Viewing performance not measured.', flush=True)
    return report['source_bytes'], report['output_bytes']
