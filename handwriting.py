"""BOOX-specific drawing-call reduction; preserves segments, permits edge shading changes."""
import re

from PIL import ImageChops, ImageStat
import pypdfium2 as pdfium
from pypdf.generic import ContentStream, DecodedStreamObject, DictionaryObject, EncodedStreamObject, NameObject, StreamObject, IndirectObject

NUMBER = rb"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
POINT = NUMBER + rb" " + NUMBER
SEGMENT = re.compile(rb"(" + NUMBER + rb") w (" + POINT + rb") m (" + POINT + rb") l S\n")
PATH = re.compile(rb"(" + POINT + rb") m (" + POINT + rb") l\n")
GROUP = re.compile(rb"(" + NUMBER + rb") w\n((?:" + POINT + rb" m " + POINT + rb" l\n)+)S\n")
RUN_START = re.compile(NUMBER + rb" w(\n| )")
HEADER = b"/GS gs\n0 0 0 RG\n1 j 1 J\n"
DUPLICATE = re.compile(
    rb"q 1 0 0 1 0 0 cm /FFT0 Do Q\n"
    rb"(q\n0 0 0 RG 0 0 0 rg 1 w 0 J 0 j\n/([A-Za-z0-9]+) gs q /FFT0 Do Q\n)"
)
FORM_CALL = re.compile(rb'q ((?:' + NUMBER + rb' ){5}' + NUMBER + rb') cm /([A-Za-z0-9]+) Do Q\n')
PEN_STATE = {'/AIS': False, '/BM': '/Normal', '/CA': 1, '/LC': 2,
             '/Type': '/ExtGState', '/ca': 1}
MAX_PROTECTED_RESOURCE_NODES = 100000
MAX_PROTECTION_VISITS = 2000000


class NoSupportedHandwriting(ValueError):
    """The exact inlining pass found no applicable Form containers."""


def _inline_leaf(form, *, _rust=None):
    if form.get('/Subtype') != '/Form' or list(form['/Matrix'] if '/Matrix' in form else [1, 0, 0, 1, 0, 0]) != [1, 0, 0, 1, 0, 0]:
        return None
    if set(form) - {'/BBox', '/Filter', '/FormType', '/Matrix', '/Resources', '/Subtype', '/Type'}:
        return None
    if form.get('/FormType', 1) != 1:
        return None
    resources = form.get('/Resources', DictionaryObject()).get_object()
    if set(resources) != {'/ExtGState'}:
        return None
    states = resources['/ExtGState']
    if set(states) != {'/GS'} or dict(states['/GS']) != PEN_STATE:
        return None
    data = form.get_data()
    if not data.startswith(HEADER):
        return None
    body = data[len(HEADER):]
    if _rust is None or _rust.ink_digest(body) is None:
        start = RUN_START.match(body)
        if start is None:
            return None
        pattern = GROUP if start[1] == b'\n' else SEGMENT
        runs = list(pattern.finditer(body))
        if not runs or b''.join(run[0] for run in runs) != body:
            return None
    bbox = form['/BBox'] if '/BBox' in form else None
    if bbox is None or len(bbox) != 4 or bbox[0] > bbox[2] or bbox[1] > bbox[3]:
        return None
    # Endpoint literals avoid rounding a subtraction to obtain rectangle width/height.
    x0, y0, x1, y1 = [str(x).encode('ascii') for x in bbox]
    clip = b' '.join([x0, y0, b'm', x1, y0, b'l', x1, y1, b'l', x0, y1, b'l h W n\n'])
    return body, clip, states.raw_get('/GS')


def annotation_appearance_forms(writer):
    """Protect AP Form call graphs without walking unrelated fonts and pen states."""
    pending = [ref.get_object().raw_get('/AP') for page in writer.pages
               for ref in (page['/Annots'] if '/Annots' in page else []) if '/AP' in ref.get_object()]
    seen, forms, visits = set(), set(), 0
    while pending:
        visits += 1
        if visits > MAX_PROTECTION_VISITS:
            raise ValueError('Annotation appearance inventory exceeded its reference/value visit bound.')
        value = pending.pop()
        if isinstance(value, IndirectObject):value = value.get_object()
        if isinstance(value, IndirectObject):
            raise ValueError('Annotation appearance inventory cannot resolve a reference.')
        if not isinstance(value, (dict,list)) or id(value) in seen:continue
        seen.add(id(value))
        if len(seen) > MAX_PROTECTED_RESOURCE_NODES:
            raise ValueError('Annotation appearance inventory exceeded its structural-node bound.')
        if isinstance(value, StreamObject):
            if value.get('/Subtype') != '/Form':continue
            forms.add(id(value))
            resources = value.get('/Resources', DictionaryObject()).get_object()
            xobjects = resources.get('/XObject', DictionaryObject()).get_object()
            pending.extend(xobjects.values())
        else:
            # /AP may contain a state dictionary before reaching a Form stream.
            pending.extend(value.values() if isinstance(value,dict) else value)
    return forms


def _inline_plans(objects, excluded_forms, *, _rust=None):
    cache = {}
    for parent in objects:
        if id(parent) in excluded_forms:
            continue
        if not isinstance(parent, StreamObject) or parent.get('/Subtype') != '/Form' or '/Group' in parent:
            continue
        # pypdf can rewrite encoded streams in place only with a single Flate filter.
        if isinstance(parent, EncodedStreamObject) and parent.get('/Filter') not in ('/FlateDecode', ['/FlateDecode']):
            continue
        resources = parent.get('/Resources', DictionaryObject()).get_object()
        xobjects = resources.get('/XObject', DictionaryObject()).get_object()
        if not xobjects:
            continue
        data = parent.get_data()
        calls = _rust.form_calls(data) if _rust is not None else None
        if calls is None:
            calls = list(FORM_CALL.finditer(data))
            # shortcut: only BOOX containers consisting entirely of isolated Form calls are supported.
            if not calls or b''.join(c[0] for c in calls) != data:
                continue
        leaves = []
        for call in calls:
            form = xobjects.get('/' + call[2].decode())
            if call[1] != b'1 0 0 1 0 0' or form is None:
                leaves.append(None)
                continue
            form = form.get_object()
            if id(form) in excluded_forms:
                leaves.append(None)
                continue
            if id(form) not in cache:
                cache[id(form)] = _inline_leaf(form, _rust=_rust)
            leaves.append(cache[id(form)])
        if any(leaf is not None for leaf in leaves):
            yield parent, resources, xobjects, calls, leaves


def has_supported_inlining(objects):
    return next(_inline_plans(objects, ()), None) is not None


def inline_handwriting(writer, *, excluded_forms=(), _rust=None):
    forms = parents = 0
    for parent, resources, xobjects, calls, leaves in _inline_plans(list(writer._objects), excluded_forms, _rust=_rust):
        new_resources = DictionaryObject(resources)
        states = DictionaryObject(resources.get('/ExtGState', DictionaryObject()).get_object())
        pen_name = '/InlinePen'
        suffix = 0
        while pen_name in states:
            suffix += 1
            pen_name = '/InlinePen' + str(suffix)
        states[NameObject(pen_name)] = next(leaf[2] for leaf in leaves if leaf is not None)
        new_resources[NameObject('/ExtGState')] = states
        prefix = b'q\n' + HEADER.replace(b'/GS', pen_name.encode(), 1)
        parts = []
        active = False
        removed = set()
        retained = set()
        for call, leaf in zip(calls, leaves):
            name = '/' + call[2].decode()
            if leaf is None:
                if active:
                    parts.append(b'Q\n')
                    active = False
                parts.append(call[0])
                retained.add(name)
                continue
            if not active:
                parts.append(prefix)
                active = True
            body, clip, state = leaf
            parts.append(b'q\n' + clip + body + b'Q\n')
            if parts[-1][len(b'q\n' + clip):-len(b'Q\n')] != body:
                raise ValueError('Handwriting bytes changed; candidate rejected.')
            removed.add(name)
            forms += 1
        if active:
            parts.append(b'Q\n')
        kept = DictionaryObject({name: ref for name, ref in xobjects.items()
                                 if name not in removed or name in retained})
        new_resources[NameObject('/XObject')] = kept
        parent[NameObject('/Resources')] = new_resources
        parent.set_data(b''.join(parts))
        parents += 1
    if not forms:
        raise NoSupportedHandwriting('No supported BOOX handwriting Forms found; use the default lossless mode.')
    print(f'Inlined {forms:,} handwriting Form calls in {parents:,} containers; retained every clipping boundary.', flush=True)
    return forms, parents


def batch_segments(data):
    if not data.startswith(HEADER):
        return data, 0, 0
    body = data[len(HEADER):]
    matches = list(SEGMENT.finditer(body))
    if not matches or b"".join(m[0] for m in matches) != body:
        return data, 0, 0
    original = [(m[1], m[2], m[3]) for m in matches]
    parts = []
    width = None
    groups = 0
    for new_width, start, end in original:
        if new_width != width:
            if width is not None:
                parts.append(b"S\n")
            parts.append(new_width + b" w\n")
            width = new_width
            groups += 1
        # Separate subpaths retain every segment's round caps, including zero-length dots.
        parts.append(start + b" m " + end + b" l\n")
    parts.append(b"S\n")
    result = b"".join(parts)
    parsed = list(GROUP.finditer(result))
    reconstructed = [(g[1], p[1], p[2]) for g in parsed for p in PATH.finditer(g[2])]
    if b"".join(g[0] for g in parsed) != result or reconstructed != original:
        raise ValueError("Segment geometry changed; candidate rejected.")
    return HEADER + result, len(original), groups


def duplicate_layer_match(page, writer, eligible_forms=None):
    if '/Group' in page:
        return False
    content = page.get_contents()
    if content is None:
        return False
    data = content.get_data()
    matches = list(DUPLICATE.finditer(data))
    if len(matches) != 1:
        return False
    match = matches[0]
    resources = page.get('/Resources', {})
    if hasattr(resources, 'get_object'):
        resources = resources.get_object()
    state = resources.get('/ExtGState', {}).get('/' + match[2].decode('ascii'))
    if state is None:
        return False
    state = state.get_object()
    if dict(state) != {'/BM': '/Normal', '/CA': 1, '/ca': 1}:
        return False
    layer = resources.get('/XObject', {}).get('/FFT0')
    if layer is None:
        return False
    layer_form = layer.get_object() if hasattr(layer, 'get_object') else layer
    if layer_form.get('/Subtype') != '/Form':
        return False
    if eligible_forms is not None and id(layer_form) not in eligible_forms:
        return False
    if not opaque_drawing(layer_form, writer):
        return False
    # Both invocations must start in the same default graphics state.
    prefix = StreamObject()
    prefix._data = data[:match.start()]
    depth = 0
    for _operands, operator in ContentStream(prefix, writer).operations:
        if operator == b'q':
            depth += 1
        elif operator == b'Q':
            depth -= 1
            if depth < 0:
                return False
        elif depth == 0:
            return False
    if depth:
        return False
    return match


def remove_duplicate_layer(page, writer, eligible_forms=None):
    match = duplicate_layer_match(page, writer, eligible_forms=eligible_forms)
    if not match:
        return False
    data = page.get_contents().get_data()
    updated = DecodedStreamObject()
    updated.set_data(data[:match.start()] + match[1] + data[match.end():])
    # replace_contents nullifies old array members, which other pages may still share.
    page[NameObject('/Contents')] = writer._add_object(updated.flate_encode())
    return True


def opaque_drawing(form, writer, active=None):
    active = set() if active is None else active
    if id(form) in active or '/Group' in form or '/OC' in form:
        return False
    active.add(id(form))
    resources = form.get('/Resources', {}).get_object() if hasattr(form.get('/Resources', {}), 'get_object') else form.get('/Resources', {})
    states = resources.get('/ExtGState', {})
    if hasattr(states,'get_object'):states=states.get_object()
    for state in states.values():
        state = state.get_object()
        if (state.get('/CA',1)!=1 or state.get('/ca',1)!=1 or state.get('/BM','/Normal')!='/Normal'
                or state.get('/SMask','/None')!='/None' or state.get('/OP',False) or state.get('/op',False)):
            active.remove(id(form)); return False
    data = form.get_data()
    if data.startswith(HEADER) and '/GS' not in states:
        active.remove(id(form)); return False
    if data.startswith(HEADER) and (SEGMENT.fullmatch(data[len(HEADER):]) or
            b''.join(m[0] for m in SEGMENT.finditer(data[len(HEADER):])) == data[len(HEADER):] or
            b''.join(m[0] for m in GROUP.finditer(data[len(HEADER):])) == data[len(HEADER):]):
        active.remove(id(form)); return True
    allowed = {b'q',b'Q',b'cm',b'Do',b'gs',b'rg',b'RG',b'g',b'G',b'w',b'J',b'j',b'M',b'd',b'm',b'l',b'c',b'v',b'y',b'h',b're',b'S',b's',b'f',b'f*',b'W',b'W*',b'n'}
    for args, op in ContentStream(form,writer).operations:
        if op not in allowed:
            active.remove(id(form)); return False
        if op == b'gs' and (len(args)!=1 or args[0] not in states):
            active.remove(id(form)); return False
        if op == b'Do':
            target = resources.get('/XObject',{}).get(args[0])
            if target is None or target.get_object().get('/Subtype')!='/Form' or not opaque_drawing(target.get_object(),writer,active):
                active.remove(id(form)); return False
    active.remove(id(form)); return True


def batching_contexts(writer):
    """Intersect opacity proofs over every reachable page/Form invocation."""
    reasons={};visits=0;protected=set();protection_visits=0
    def protect(value,reason):
        nonlocal protection_visits
        protection_visits+=1
        if protection_visits>MAX_PROTECTION_VISITS:
            raise ValueError('Batching resource inventory exceeded its reference/value visit bound.')
        if isinstance(value,IndirectObject):value=value.get_object()
        if isinstance(value,IndirectObject):
            raise ValueError('Batching resource inventory cannot resolve an indirect paint reference.')
        # Terminal numbers, names and strings cannot reference a Form.
        if not isinstance(value,(dict,list)):return
        key=(id(value),reason)
        if key in protected:return
        protected.add(key)
        if len(protected)>MAX_PROTECTED_RESOURCE_NODES:
            raise ValueError('Batching resource inventory exceeded its structural-node bound.')
        if isinstance(value,StreamObject) and value.get('/Subtype')=='/Form':
            reasons.setdefault(id(value),set()).add(reason)
        if isinstance(value,dict):
            for item in value.values():protect(item,reason)
        elif isinstance(value,list):
            for item in value:protect(item,reason)
    defaults={'/SMask':'/None','/BM':'/Normal','/CA':1,'/ca':1,'/OP':False,'/op':False}
    def walk(stream,resources,state,blocked,active):
        nonlocal visits
        visits+=1
        if visits>100000 or len(active)>128:
            raise ValueError('Batching opacity inventory exceeded its work bound.')
        identity=id(stream)
        if identity in active:raise ValueError('Batching opacity inventory found a Form cycle.')
        active=active|{identity}
        for key in ('/Pattern','/Font','/ExtGState'):
            if key in resources:protect(resources[key],'indirect paint resource '+key)
        if '/Font' in resources:
            for ref in resources['/Font'].values():
                font=ref.get_object()
                if font.get('/Subtype')=='/Type3' and ('/Resources' not in font or not font['/Resources']):
                    # A glyph with no resources can draw Forms from its caller or page.
                    for scope in (resources,page_resources):
                        if '/XObject' in scope:protect(scope['/XObject'],'Type 3 glyph resource fallback')
                    break
        stack=[];state=dict(state)
        for args,op in ContentStream(stream,writer).operations:
            if op==b'q':stack.append(dict(state))
            elif op==b'Q':
                if not stack:raise ValueError('Batching opacity inventory found an unmatched Q.')
                state=stack.pop()
            elif op==b'gs':
                states=resources.get('/ExtGState',{}).get_object() if hasattr(resources.get('/ExtGState',{}),'get_object') else resources.get('/ExtGState',{})
                if len(args)!=1 or args[0] not in states:
                    raise ValueError('Batching opacity inventory cannot resolve a graphics state.')
                gs=states[args[0]].get_object()
                for key in defaults:
                    if key in gs:state[key]=gs[key]
                # PDF overprint fill inherits OP when op is absent from this state.
                if '/OP' in gs and '/op' not in gs:state['/op']=gs['/OP']
            elif op==b'Do':
                objects=resources.get('/XObject',{})
                if hasattr(objects,'get_object'):objects=objects.get_object()
                if len(args)!=1 or args[0] not in objects:
                    raise ValueError('Batching opacity inventory cannot resolve an XObject.')
                form=objects[args[0]].get_object()
                if form.get('/Subtype')!='/Form':continue
                child_blocked=set(blocked)
                if '/Group' in form:child_blocked.add('transparency group')
                unsafe=set(child_blocked)
                for key,value in defaults.items():
                    if state[key]!=value:unsafe.add('inherited '+key)
                reasons.setdefault(id(form),set()).update(unsafe)
                child=form.get('/Resources',resources)
                if hasattr(child,'get_object'):child=child.get_object()
                walk(form,child,state,child_blocked,active)
        if stack:raise ValueError('Batching opacity inventory found an unmatched q.')
    for page in writer.pages:
        resources=page.get('/Resources',{})
        if hasattr(resources,'get_object'):resources=resources.get_object()
        page_resources=resources
        content=page.get_contents()
        if content is not None:
            walk(content,resources,defaults,{'transparency group'} if '/Group' in page else set(),set())
        # Annotation appearances can share Forms with page contents. Keep those Forms
        # unchanged until annotation paint-context semantics have their own proof.
        def appearance(value,seen):
            value=value.get_object() if hasattr(value,'get_object') else value
            if id(value) in seen:return
            seen=seen|{id(value)}
            if isinstance(value,StreamObject):
                reasons.setdefault(id(value),set()).add('annotation appearance')
                child=value.get('/Resources',resources)
                if hasattr(child,'get_object'):child=child.get_object()
                walk(value,child,defaults,{'annotation appearance'},set())
            elif isinstance(value,dict):
                for item in value.values():appearance(item,seen)
        for ref in (page['/Annots'] if '/Annots' in page else []):
            annot=ref.get_object()
            if '/AP' in annot:appearance(annot['/AP'],set())
    return reasons


def rewrite_handwriting(writer, eligible_forms=None):
    if eligible_forms is None:
        contexts = batching_contexts(writer)
        eligible_forms = {identity for identity, reasons in contexts.items() if not reasons}
        allow_duplicates = True
    else:
        allow_duplicates = False
    forms = segments = draws = 0
    for obj in list(writer._objects):
        if not isinstance(obj, StreamObject) or obj.get('/Subtype') != '/Form' or '/Group' in obj:
            continue
        if id(obj) not in eligible_forms:
            continue
        state = obj.get('/Resources', {}).get('/ExtGState', {}).get('/GS')
        if state is None:
            continue
        state = state.get_object()
        if dict(state) != {'/AIS': False, '/BM': '/Normal', '/CA': 1, '/LC': 2,
                           '/Type': '/ExtGState', '/ca': 1}:
            continue
        data = obj.get_data()
        updated, count, groups = batch_segments(data)
        if count and updated != data:
            obj.set_data(updated)
            forms += 1
            segments += count
            draws += groups
    duplicates = (sum(remove_duplicate_layer(page, writer, eligible_forms=eligible_forms) for page in writer.pages)
                  if allow_duplicates else 0)
    if not forms and not duplicates:
        raise ValueError('No supported BOOX handwriting patterns found; nothing changed.')
    print(f'Preserved {segments:,} segments in {forms:,} forms; '
          f'batched into {draws:,} stroke calls; removed {duplicates} duplicate layer draws.', flush=True)
    return forms, segments, draws, duplicates


def _render(path, index):
    with pdfium.PdfDocument(path) as document:
        document.init_forms()
        page = document[index]
        try:
            bitmap = page.render(scale=2, draw_annots=True)
            try:
                return bitmap.to_pil().convert('RGB')
            finally:
                bitmap.close()
        finally:
            page.close()


def verify_handwriting(original, candidate):
    with pdfium.PdfDocument(original) as a, pdfium.PdfDocument(candidate) as b:
        if len(a) != len(b):
            raise ValueError('Page count changed; candidate rejected.')
        count = len(a)
    for index in range(count):
        with _render(original, index) as a, _render(candidate, index) as b:
            if a.size != b.size:
                raise ValueError('Page dimensions changed; candidate rejected.')
            with ImageChops.difference(a, b) as difference:
                peak = max(high for low, high in difference.getextrema())
                mean = sum(ImageStat.Stat(difference).mean) / 3
                # shortcut: edge-shading guard at 144 DPI, not a universal visual-equivalence proof.
                if peak > 96 or mean > 1.5:
                    raise ValueError(f'Page {index+1}: shading difference exceeds guard '
                                     f'(peak={peak}, mean={mean:.4f}); candidate rejected.')
        print(f'Checked page {index+1}/{count}: peak shading delta {peak}/255, '
              f'mean {mean:.4f}/255', flush=True)
    return count
