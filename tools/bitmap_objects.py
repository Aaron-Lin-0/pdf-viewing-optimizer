"""Preload simple, directly indexed PDF dictionaries for Bitmap source review."""
from io import BytesIO
import re
import threading

from pypdf.generic import (ArrayObject, BooleanObject, DictionaryObject, EncodedStreamObject,
                           IndirectObject, NameObject, NumberObject, TextStringObject)
from pypdf.filters import MAX_DECLARED_STREAM_LENGTH

from lossless_verify import _ExactFloat, building_object_cache


# Match a bounded, unambiguous subset. Leave comments, hex strings, indirect
# lengths, complex escapes and unsupported syntax to the ordinary strict reader.
_HEADER = re.compile(rb'([1-9][0-9]{0,9}) 0 obj\r?\n<<')
_TOKEN = re.compile(
    rb'[ \t\r\n]*(?:'
    rb'(?P<name>/(?:[a-zA-Z0-9_.+-]|#[0-9a-fA-F]{2}){1,127})'
    rb'|(?P<ref>[1-9][0-9]{0,8} 0 R)'
    rb'|(?P<number>[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))'
    rb'|(?P<string>\([ -\x27\x2a-\x5b\x5d-\x7e]*(?:\\[\\()][ -\x27\x2a-\x5b\x5d-\x7e]*)*\))'
    rb'|(?P<boolean>true|false)'
    rb'|(?P<container><<|>>|\[|\])'
    rb')(?=[ \t\r\n/<>()\[\]]|(?<=\[)|(?<=>>)stream\b)')
_STREAM = re.compile(rb'[ \t\r\n]*stream\r?\n')
_END = re.compile(rb'[ \t\r\n]+endobj(?=[ \t\r\n])')
_END_STREAM = re.compile(rb'\r?\nendstream[ \t\r\n]+endobj(?=[ \t\r\n])')
_ESCAPE = re.compile(rb'\\([\\()])')


def _dictionary(data, offset, limit, number, reader, names):
    """Return a full object or None. Never cache the result of a partial scan."""
    stop = min(limit, offset + 16384)
    header = _HEADER.match(data, offset, stop)
    if not header or int(header[1]) != number:
        return None
    position = header.end()
    stack = []
    current = DictionaryObject()
    key = None
    for _ in range(256):
        token = _TOKEN.match(data, position, stop)
        if not token:
            return None
        position = token.end()
        kind = token.lastgroup
        raw = token[kind]
        if kind == 'container':
            if raw in (b'<<', b'['):
                if len(stack) >= 8 or (isinstance(current, dict) and key is None):
                    return None
                stack.append((current, key))
                current = DictionaryObject() if raw == b'<<' else ArrayObject()
                key = None
                continue
            if key is not None or (raw == b'>>') != isinstance(current, dict):
                return None
            if not stack:
                break
            value = current
            current, key = stack.pop()
        elif kind == 'name':
            # Only dictionary keys can share the same immutable name. Values
            # remain separate objects, including a name also used as a key.
            is_key = key is None and isinstance(current, dict)
            value = names.get(raw) if is_key else None
            if value is None:
                name = NameObject.unnumber(raw) if b'#' in raw else raw
                if not name.isascii():
                    return None
                value = NameObject(name.decode('ascii'))
                if is_key and len(names) < 512:
                    names[raw] = value
        elif kind == 'number':
            if len(raw) > 32:
                return None
            value = _ExactFloat(raw) if b'.' in raw else NumberObject(raw)
        elif kind == 'ref':
            value = IndirectObject(int(raw[:-4]), 0, reader)
        elif kind == 'boolean':
            value = BooleanObject(raw == b'true')
        else:
            literal = raw[1:-1]
            if b'\\' in literal:
                literal = _ESCAPE.sub(rb'\1', literal)
            # The grammar admits printable ASCII only, identical in PDFDocEncoding.
            value = TextStringObject(literal)
        if isinstance(current, list):
            current.append(value)
        elif key is None:
            if not isinstance(value, NameObject) or value in current:
                return None
            key = value
        else:
            # All keys and values above are already pypdf types, as in
            # DictionaryObject.read_from_stream's bulk dictionary update.
            dict.__setitem__(current, key, value)
            key = None
    else:
        return None

    if _END.match(data, position, stop):
        kind = current.get('/Type')
        return current if isinstance(kind, NameObject) and kind == '/Annot' else None
    stream = _STREAM.match(data, position, stop)
    length = current.get('/Length')
    encoding = current.get('/Filter')
    if (not stream or not isinstance(encoding, NameObject) or encoding != '/FlateDecode' or
            not isinstance(length, NumberObject) or not 0 <= length <= MAX_DECLARED_STREAM_LENGTH):
        return None
    end = stream.end() + length
    if not _END_STREAM.match(data, end, limit):
        return None
    result = EncodedStreamObject()
    del current['/Length']
    result.update(current)
    result._data = bytes(data[stream.end():end])
    return result


def preload_classic_objects(reader, budget=None, progress=None, scanner=None, cache_scope=None):
    """Warm the source cache only. The saved snapshot gets an independent parse."""
    if (len(reader.sections) < 2 or reader.zero_offset_rows or reader.xref_objStm
            or set(reader.xref) != {0} or not isinstance(reader.stream, BytesIO)):
        return
    # A standalone Bitmap worker retains both graphs until the writer has
    # cloned its resources. Scanning them for cycles after each preload is
    # expensive and cannot free live objects. Leave threaded hosts alone.
    if cache_scope is not None and scanner is not None and threading.active_count() == 1:
        cache_scope.enter_context(building_object_cache())
    offsets = sorted((offset, number) for number, offset in reader.xref[0].items())
    total = len(offsets)
    loaded = native = 0
    names = {}
    # A source may have many classic tables. Never let a native scan cross
    # the next table, even when a later revision replaced adjacent objects.
    tables = sorted(start for start, _ in reader.sections)
    table = 0
    with building_object_cache(), reader.stream.getbuffer() as data:
        for i, (offset, number) in enumerate(offsets):
            if i % 4096 == 0:
                if budget is not None:
                    budget.check('Bitmap source objects')
                if i and progress is not None:
                    progress(i, total)
            if (0, number) in reader.resolved_objects:
                continue
            while table < len(tables) and tables[table] <= offset:
                table += 1
            if table == len(tables):
                continue
            limit = min(offsets[i+1][0], tables[table]) if i+1 < total else tables[table]
            obj = None
            if scanner is not None and 0 < offset < limit <= len(data):
                with data[offset:limit] as block:
                    obj = scanner.parse(block, number, reader, names)
                if obj is not None:
                    native += 1
            if obj is None:
                obj = _dictionary(data, offset, limit, number, reader, names)
            if obj is not None:
                reader.cache_indirect_object(0, number, obj)
                loaded += 1
    reader.bitmap_input_scan = {'indexed': total, 'preloaded': loaded}
    if scanner is not None:
        reader.bitmap_index = scanner.index
        reader.bitmap_input_scan.update(rust_objects=native, python_preloaded=loaded-native)
    if total and progress is not None:
        progress(total, total)
