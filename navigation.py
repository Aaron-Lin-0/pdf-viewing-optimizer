"""Compare PDF navigation without depending on rewritten object numbers."""
import hashlib
from decimal import Decimal
from pypdf import PdfReader
from pypdf.errors import EmptyFileError, PdfReadError
from pypdf.generic import IndirectObject, StreamObject, NullObject, NumberObject, FloatObject


MAX_INPUT_OBJECTS = 500_000
TRAILER_STORAGE_KEYS = {'/Size', '/Prev', '/XRefStm', '/ID'}


class _PreservingReader(PdfReader):
    def _process_xref_stream(self, stream):
        for key, value in stream.items():
            if key not in {'/Type', '/W', '/Index', '/Length', '/Filter', '/DecodeParms'}:
                self.trailer.setdefault(key, value)
        return super()._process_xref_stream(stream)


def reader_for(path):
    try:
        reader=_PreservingReader(path)
        if reader.is_encrypted:return reader
        return _repair_layer_references(reader)
    except EmptyFileError:raise
    except PdfReadError as exc:
        raise ValueError(f'Not a readable PDF; the file may be damaged or incomplete ({exc}).') from exc


def _missing_layer_references(reader):
    valid={(n,g) for g,rows in reader.xref.items() for n,offset in rows.items()
           if n and offset>0 and not reader.xref_free_entry.get(g,{}).get(n,False)}
    valid.update((n,0) for n in reader.xref_objStm)
    for page in reader.pages:
        for ref in (page['/Annots'] if '/Annots' in page else []):
            annot=ref.get_object();oc=annot.get('/OC')
            if isinstance(oc,IndirectObject) and (oc.idnum,oc.generation) not in valid:
                if not (oc.generation==0 and oc.idnum in {-1,0,1738407840} and
                        (annot.get('/Name')=='/#ONYX-STROKE' or '/onyxtag' in annot)):
                    raise ValueError(f'Unrecognized broken layer reference {(oc.idnum,oc.generation)}; transformation blocked.')
                yield annot, (oc.idnum, oc.generation)


def _repair_layer_references(reader):
    missing={identity for _, identity in _missing_layer_references(reader)}
    for n,g in missing:
        reader.resolved_objects[g,n]=NullObject()
    reader.missing_optional_content=sorted(missing)
    return reader


def is_signature_object(obj):
    return isinstance(obj,dict) and (obj.get('/Type')=='/Sig' or obj.get('/FT')=='/Sig' or
                                     '/ByteRange' in obj and '/Contents' in obj)


def _current_objects(reader):
    if not reader.xref_objStm and not any(g and rows for g, rows in reader.xref.items()):
        # In a single generation the index already has unique object numbers.
        # Snapshot the IDs before resolving objects, without a second hash table.
        free = reader.xref_free_entry.get(0, {})
        numbers = [n for n, offset in reader.xref.get(0, {}).items() if n and offset > 0 and not free.get(n, False)]
        count = len(numbers)
        refs = ((n, 0) for n in numbers)
    else:
        refs={(n,g) for g,rows in reader.xref.items() for n,offset in rows.items()
              if n and offset>0 and not reader.xref_free_entry.get(g,{}).get(n,False)}
        refs.update((n,0) for n in reader.xref_objStm)
        count = len(refs)
    if count>MAX_INPUT_OBJECTS:
        raise ValueError('PDF object inventory limit exceeded; signature safety cannot be established.')
    for n,g in refs:
        try:obj=reader.get_object(IndirectObject(n,g,reader))
        except Exception as exc:
            raise ValueError(f'PDF object inventory could not be inspected; signature safety cannot be established ({exc}).') from exc
        if obj is None:
            raise ValueError('PDF object inventory contains an unresolved object; signature safety cannot be established.')
        yield obj


def validate_input(reader):
    if reader.is_encrypted:
        raise ValueError('Encrypted PDFs are not supported; their protection would be lost.')
    if ('/Perms' in reader.trailer['/Root'] or
            any(is_signature_object(obj) for obj in _current_objects(reader)) or
            any(is_signature_object(field) for field in (reader.get_fields() or {}).values())):
        raise ValueError('PDFs with signatures or signature fields are not supported.')
    if not len(reader.pages):
        raise ValueError('Empty PDF: no pages to optimize.')
    for page in reader.pages:
        for ref in (page['/Annots'] if '/Annots' in page else []):
            obj=ref.get_object();seen=set()
            while isinstance(obj,dict) and id(obj) not in seen:
                seen.add(id(obj))
                if is_signature_object(obj):
                    raise ValueError('PDFs with signatures or signature fields are not supported.')
                obj=obj['/Parent'] if '/Parent' in obj else None


class Graph:
    def __init__(self, reader):
        self.reader = reader
        self.pages = {}
        for i, page in enumerate(reader.pages):
            ref = page.indirect_reference
            key = (ref.idnum, ref.generation)
            if key in self.pages:
                raise ValueError('Distinct pages were merged; candidate rejected.')
            self.pages[key] = i
        if hasattr(reader, 'xref'):
            self.valid = {(n, g) for g, rows in reader.xref.items() for n,offset in rows.items()
                          if n and offset>0 and not reader.xref_free_entry.get(g,{}).get(n,False)}
            self.valid.update((n, 0) for n in reader.xref_objStm)
        else:
            self.valid = {(n+1, 0) for n,obj in enumerate(reader._objects) if obj is not None}
        self.memo = {}
        self.active = {}
        self.missing_oc = set()

    def resolve(self, obj, optional=False):
        if not isinstance(obj, IndirectObject):
            return obj
        key = (obj.idnum, obj.generation)
        if key not in self.valid:
            if optional and key in getattr(self.reader,'missing_optional_content',[]):
                self.missing_oc.add(key)
                return None
            raise ValueError(f'Unresolved PDF reference {key}; transformation blocked.')
        value = obj.get_object()
        if value is None and not optional:
            raise ValueError(f'Unresolved PDF reference {key}; transformation blocked.')
        return value

    def value(self, obj, optional=False):
        if isinstance(obj, IndirectObject):
            key = (obj.idnum, obj.generation)
            if key in self.pages:
                return ('page', self.pages[key])
            obj = self.resolve(obj, optional)
        if type(obj) is NumberObject and not hasattr(obj, 'exact_decimal'):
            return ('number', (int(obj), 1))
        if obj is None or isinstance(obj, NullObject):
            return ('null',)
        if not isinstance(obj, (dict, list, tuple)):
            if isinstance(obj,(NumberObject,FloatObject)):
                value = obj.exact_decimal if hasattr(obj, 'exact_decimal') else Decimal(str(obj))
                return ('number', value.as_integer_ratio())
            if isinstance(obj, bytes):
                return ('bytes', hashlib.sha256(obj).hexdigest())
            return (type(obj).__name__, str(obj))
        identity = id(obj)
        if identity in self.active:
            return ('cycle', len(self.active) - self.active[identity])
        if identity in self.memo:
            return self.memo[identity][1]
        self.active[identity] = len(self.active)
        if isinstance(obj, dict):
            is_stream = isinstance(obj, StreamObject)
            skip = {'/Length', '/Filter', '/DecodeParms'} if is_stream else set()
            filters=self.resolve(obj.get('/Filter',[])) if is_stream else []
            filters=filters if isinstance(filters,list) else [filters]
            if any(self.resolve(f) in {'/DCTDecode','/JPXDecode','/JBIG2Decode','/CCITTFaxDecode'} for f in filters):
                skip.discard('/DecodeParms')
            fields = tuple((str(k), self.value(v, k == '/OC'))
                           for k, v in sorted(obj.items()) if k not in skip)
            if is_stream:
                result = ('stream', hashlib.sha256(obj.get_data()).hexdigest(), fields)
                if hasattr(obj, 'decoded_self'):
                    obj.decoded_self = None
            else:
                result = ('dict', fields)
            digest = hashlib.sha256(repr(result).encode()).hexdigest()
        else:
            digest = self._array_digest(obj)
        del self.active[identity]
        self.memo[identity] = (obj, digest)
        return digest

    def _array_digest(self, obj):
        return hashlib.sha256(repr(('array', tuple(self.value(v) for v in obj))).encode()).hexdigest()


def navigation_fingerprint(reader, excluded_ink=None, *, _graph_type=Graph,
                           _omit_catalog=(), _omit_page_fields=()):
    graph = _graph_type(reader)
    root = reader.trailer['/Root']
    if '/OCProperties' in root and '/OCProperties' not in _omit_catalog:
        groups=graph.resolve(root['/OCProperties'].get('/OCGs',[]))
        refs=[(g.idnum,g.generation) for g in groups if isinstance(g,IndirectObject)]
        if len(refs)!=len(set(refs)):
            raise ValueError('Distinct optional-content groups were merged; candidate rejected.')
    seen = set()

    def outline(ref):
        items = []
        while ref:
            node = graph.resolve(ref)
            if id(node) in seen:
                raise ValueError('Cyclic or merged bookmark nodes; candidate rejected.')
            seen.add(id(node))
            fields = {k: v for k, v in node.items()
                      if k not in {'/First', '/Last', '/Next', '/Prev', '/Parent'}}
            items.append((graph.value(fields), outline(node.get('/First'))))
            ref = node.get('/Next')
        return tuple(items)

    outlines = root.get('/Outlines')
    toc = outline(graph.resolve(outlines).get('/First')) if outlines else ()
    outline_root=graph.value({k:v for k,v in graph.resolve(outlines).items() if k not in {'/First','/Last'}}) if outlines else None
    catalog = graph.value({k: v for k, v in root.items() if k not in {'/Pages', '/Outlines', *_omit_catalog}})
    retained = []
    seen_annotations = set()
    for index, page in enumerate(reader.pages):
        refs = graph.resolve(page.get('/Annots', []))
        skip = set((excluded_ink or {}).get(index, []))
        items = []
        for position, ref in enumerate(refs):
            if position in skip:
                continue
            annot = graph.resolve(ref)
            # Merging two independently interactive objects changes editing/action identity.
            if isinstance(ref, IndirectObject):
                key = (ref.idnum, ref.generation)
                if key in seen_annotations:
                    raise ValueError('Distinct retained annotations were merged; candidate rejected.')
                seen_annotations.add(key)
            items.append(graph.value(annot))
        retained.append(tuple(items))
        graph.memo.clear()
    excluded_page_fields = {'/Parent', '/Contents', '/Resources', '/Annots', *_omit_page_fields}
    labels = tuple(graph.value({k:v for k,v in page.items() if k not in excluded_page_fields})
                   for page in reader.pages)
    trailer=graph.value({k:v for k,v in reader.trailer.items()
                         if k not in TRAILER_STORAGE_KEYS | {'/Root','/Info','/Encrypt'}})
    return toc, outline_root, catalog, tuple(retained), labels, graph.value(dict(reader.metadata or {})), trailer
