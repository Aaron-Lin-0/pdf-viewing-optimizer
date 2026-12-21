"""Distinguish detached editor objects from features present in a Bitmap input.

Signature validation is independent and must still inspect every active object.
"""
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject
from navigation import _current_objects

MAX_WALK_NODES = 1_000_000


class UnsupportedStudyFeature(ValueError):
    def __init__(self, message):
        super().__init__(message + ' Try Direct for this file.')


def _feature(obj, flatten_text):
    if not isinstance(obj, DictionaryObject):
        return None
    if obj.get('/Type') == '/OCMD':
        return 'ocmd'
    if not flatten_text and (obj.get('/Type') == '/Font' or obj.get('/Font')):
        return 'font'
    return None


def _reject(kind):
    if kind == 'ocmd':
        raise UnsupportedStudyFeature('Optional-content membership expressions need separate study-copy qualification.')
    raise ValueError('Font-bearing input may contain search text. Enable Flatten text for a bitmap copy, or use Direct.')


def _simple_fonts(fonts):
    # Only leaf declarations, with no embedded streams, actions or private data.
    if type(fonts) is not DictionaryObject:
        return False
    for ref in fonts.values():
        font = ref.get_object()
        if (type(font) is not DictionaryObject or font.get('/Type') != '/Font'
                or font.get('/Subtype') != '/Type1' or '/BaseFont' not in font
                or set(font) - {'/Type', '/Subtype', '/BaseFont', '/Encoding'}
                or not all(isinstance(value, NameObject) for value in font.values())):
            return False
    return True


def check_feature_inventory(reader, flatten_text=False):
    """A failed reachability proof retains refusal.

    Call only alongside the independent, complete signature scan. The normal
    no-refusal path performs no extra graph walk. Trailer values are traversed
    raw so references are never hidden by automatic dictionary dereferencing.
    """
    first = next((kind for obj in _current_objects(reader) if (kind := _feature(obj, flatten_text))), None)
    if first is None:
        return
    try:
        page_resources = {id(page['/Resources']) for page in reader.pages if '/Resources' in page}
        pending = [reader.trailer]
        refs = set()
        containers = set()
        count = 0
        while pending:
            value = pending.pop()
            count += 1
            if count > MAX_WALK_NODES:
                raise ValueError('Reachability budget exceeded')
            if isinstance(value, IndirectObject):
                if value.pdf is not reader:
                    raise ValueError('Foreign indirect reference')
                key = (value.idnum, value.generation)
                if key in refs:
                    continue
                refs.add(key)
                value = reader.get_object(value)
                if value is None or isinstance(value, IndirectObject):
                    raise ValueError('Unresolved indirect reference')
            if isinstance(value, (DictionaryObject, ArrayObject)):
                identity = id(value)
                if identity in containers:
                    continue
                containers.add(identity)
                kind = _feature(value, flatten_text)
                if count + len(pending) + len(value) > MAX_WALK_NODES:
                    raise ValueError('Reachability budget exceeded')
                if (kind == 'font' and identity in page_resources and value.get('/Type') is None
                        and _simple_fonts(value['/Font'])):
                    # The independent content walk must still reject all text
                    # operators and graphics-state fonts without consent.
                    pending.extend(v for k, v in value.items() if k != '/Font')
                elif kind:
                    _reject(kind)
                elif isinstance(value, DictionaryObject):
                    pending.extend(value.values())
                else:
                    pending.extend(value)
    except UnsupportedStudyFeature:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        # This includes live features, malformed references and budget exhaustion.
        # Retain the prior refusal unless the entire walk succeeds.
        _reject(first)


def check_catalog(root, page_ids):
    if any(key in root for key in ('/AA', '/Dests', '/StructTreeRoot')):
        raise UnsupportedStudyFeature('Study copy does not support actions, named targets or tagged content.')
    if '/AcroForm' in root:
        form = root['/AcroForm']
        if (type(form) is not DictionaryObject or set(form) != {'/Fields'}
                or not isinstance(form['/Fields'], ArrayObject) or len(form['/Fields'])):
            raise UnsupportedStudyFeature('Study copy does not support active forms.')
    if '/OpenAction' in root:
        target = root['/OpenAction']
        if (not isinstance(target, ArrayObject) or len(target) != 2
                or not isinstance(target[1], NameObject) or target[1] != '/Fit'
                or not isinstance(target[0], IndirectObject)
                or (target[0].idnum, target[0].generation) not in page_ids):
            raise UnsupportedStudyFeature('Study copy only supports opening an existing page at whole-page fit.')
