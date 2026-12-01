"""Static annotation runs retain barriers, exact bodies, resources and order."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, DecodedStreamObject, NameObject, NumberObject, TextStringObject

from annotation_ink import compact_ink_runs, verify_ink_runs
from geometry import page_signature
from lossless_verify import _ExactFloat, strict_parsing, strict_reader
from navigation import navigation_fingerprint
from viewing_copy import build_candidate, page_delta, verify_candidate, verify_pdfjs_page


def fixture():
    writer = PdfWriter(); page = writer.add_blank_page(100, 100)
    contents = DecodedStreamObject(); contents.set_data(b'')
    page[NameObject('/Contents')] = writer._add_object(contents)
    refs = ArrayObject(); page[NameObject('/Annots')] = refs

    def ink(offset):
        form = DecodedStreamObject()
        form.set_data(f'/GS gs 0 G 1 w 1 J 1 j 10 {offset} m 90 {offset} l S\n'.encode())
        form.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'),
                     NameObject('/BBox'): ArrayObject([NumberObject(v) for v in (0,0,100,100)]),
                     NameObject('/Resources'): DictionaryObject({NameObject('/ExtGState'): DictionaryObject({
                         NameObject('/GS'): DictionaryObject({NameObject('/CA'): NumberObject(1)})})})})
        annot = DictionaryObject({NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Stamp'),
                                  NameObject('/Name'): NameObject('/#ONYX-STROKE'), NameObject('/F'): NumberObject(4),
                                  NameObject('/Rect'): ArrayObject([NumberObject(v) for v in (0,0,100,100)]),
                                  NameObject('/AP'): DictionaryObject({NameObject('/N'): writer._add_object(form)})})
        refs.append(writer._add_object(annot))
        return annot

    ink(10); ink(20)
    missing = DictionaryObject({NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Stamp'),
                                NameObject('/Name'): NameObject('/#ONYX-STROKE'), NameObject('/F'): NumberObject(4),
                                NameObject('/Rect'): ArrayObject([NumberObject(v) for v in (40,40,43,43)])})
    refs.append(writer._add_object(missing))
    ink(50); ink(60)
    image = DecodedStreamObject(); image.set_data(b'\xff\x00\x00')
    image.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Image'),
                  NameObject('/Width'): NumberObject(1), NameObject('/Height'): NumberObject(1),
                  NameObject('/BitsPerComponent'): NumberObject(8), NameObject('/ColorSpace'): NameObject('/DeviceRGB')})
    barrier = ink(70)
    form = barrier['/AP']['/N']; form.set_data(b'q 30 0 0 1 30 50 cm /Im Do Q\n')
    form['/Resources'][NameObject('/XObject')] = DictionaryObject({NameObject('/Im'): writer._add_object(image)})
    ink(80); ink(90)
    return writer, page


class StaticInkRunTests(unittest.TestCase):
    def test_bounded_inlining_checks_saved_bodies_and_keeps_annotation_barriers(self):
        from pdf_runtime import filehash
        from tools.vector_study_candidate import build_bounded_candidate
        with tempfile.TemporaryDirectory() as tmp:
            source,output=Path(tmp)/'source.pdf',Path(tmp)/'inline.pdf'
            writer,page=fixture()
            page['/Annots'][0].get_object()['/AP']['/N']['/BBox'][0]=_ExactFloat('0.1234567')
            writer.write(source);writer.close()
            digest=filehash(source)
            report=build_bounded_candidate(source,output,digest,inline_forms=True)
            manifest=report['manifest']
            self.assertEqual([run['source_positions'] for run in manifest['ink_runs']],[[0,1],[3,4],[6,7]])
            self.assertEqual(sum(len(run['bodies']) for run in manifest['ink_runs']),6)
            self.assertEqual(filehash(source),digest)
            with strict_parsing(),strict_reader(source) as before,strict_reader(output) as after:
                verify_ink_runs(before,after,manifest,bounded=True,inline_forms=True)
                with self.assertRaisesRegex(ValueError,'policy'):
                    verify_ink_runs(before,after,manifest,bounded=True)

    def test_bounded_candidate_preserves_barriers_and_explicit_native_strokes(self):
        from pdf_runtime import filehash
        from tools.vector_study_candidate import build_bounded_candidate
        with tempfile.TemporaryDirectory() as tmp:
            source,output = Path(tmp)/'source.pdf',Path(tmp)/'bounded.pdf'
            writer,page = fixture()
            for index,entry in enumerate(page['/Annots']):
                if index not in (2,5):
                    form = entry.get_object()['/AP']['/N']
                    form['/BBox'][0] = _ExactFloat('0.1234567')
            writer.write(source);writer.close()
            digest=filehash(source)
            result=build_bounded_candidate(source,output,digest,keep_native={(0,0)})
            runs=result['manifest']['ink_runs']
            self.assertEqual([run['source_positions'] for run in runs],[[3,4],[6,7]])
            self.assertEqual(result['placement']['converted_strokes'],4)
            self.assertEqual(filehash(output),result['candidate_sha256'])
            self.assertEqual(filehash(source),digest)
            with strict_parsing(),strict_reader(source) as before,strict_reader(output) as after:
                self.assertEqual(verify_ink_runs(before,after,result['manifest'],bounded=True),({0:[3,4,6,7]},{0:[3,5]}))
                with self.assertRaisesRegex(ValueError,'policy'):
                    verify_ink_runs(before,after,result['manifest'])

    def test_bounded_verifier_rejects_an_envelope_changed_in_the_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'source.pdf'
            writer,page=fixture();writer.write(source)
            manifest=compact_ink_runs(writer,bounded=True)
            stamp=page['/Annots'][0].get_object()
            stamp['/Rect'][2]=NumberObject(99)
            stamp['/AP']['/N']['/BBox'][2]=NumberObject(99)
            with strict_parsing(),strict_reader(source) as before:
                with self.assertRaisesRegex(ValueError,'source-derived envelope'):
                    verify_ink_runs(before,writer,manifest,bounded=True)
            writer.close()

    def test_selective_static_restores_failed_pages_and_keeps_verified_runs(self):
        from contextlib import contextmanager
        from verification_worker import AppearanceMismatch

        @contextmanager
        def pdfium_screen(source,candidate):
            with strict_reader(candidate) as reader:
                self.assertEqual([len(page.get('/Annots',[])) for page in reader.pages], [5,5,5,0])
            def compare(page,**_):
                if page == 0:
                    raise AppearanceMismatch('PDFium guard rejected this page')
            yield compare

        with tempfile.TemporaryDirectory() as tmp:
            source,output=Path(tmp)/'input.pdf',Path(tmp)/'output.pdf'
            writer,_=fixture()
            rotated,page=fixture();page.rotate(90);writer.add_page(page);rotated.close()
            cropped,page=fixture();page.cropbox.upper_right=(96,98);writer.add_page(page);cropped.close()
            writer.add_blank_page(70,120)
            writer.write(source);writer.close()
            with patch('verification_worker.page_comparisons',side_effect=pdfium_screen),\
                 patch('viewing_copy.verify_pdfjs',return_value=[{'page':2,'ok':True},{'page':3,'ok':False}]) as worker:
                with strict_parsing():
                    manifest=build_candidate(source,output,'direct-static',static_page_fallback=True)
            self.assertEqual(worker.call_args.args[2],[2,3])
            self.assertTrue(worker.call_args.kwargs['collect_mismatches'])
            self.assertEqual([entry['page'] for entry in manifest['static_page_screen']['restored']],[1,3])
            self.assertEqual({run['page'] for run in manifest['ink_runs']},{1})
            with strict_reader(output) as saved:
                self.assertEqual([len(page.get('/Annots',[])) for page in saved.pages],[8,5,8,0])
            self.assertTrue(verify_candidate(source,output,manifest,allow_edges=False)['exact'])
            failed=Path(tmp)/'unavailable.pdf'
            with patch('viewing_copy._static_page_mismatches',side_effect=ValueError('decoder unavailable')):
                with strict_parsing(),self.assertRaisesRegex(ValueError,'decoder unavailable'):
                    build_candidate(source,failed,'direct-static',static_page_fallback=True)
            self.assertFalse(failed.exists())
            self.assertEqual(list(Path(tmp).glob('static-screen-*')),[])

    def test_selective_qualification_retains_direct_when_every_page_differs(self):
        from tools.qualify_static_ink import qualify
        from pdf_runtime import filehash
        with tempfile.TemporaryDirectory() as tmp:
            source,output=Path(tmp)/'source.pdf',Path(tmp)/'report'
            writer,_=fixture();writer.write(source);writer.close()
            digest=filehash(source)
            with patch('viewing_copy._static_page_mismatches',return_value={0:'render differs'}):
                report=qualify(source,output,digest,selective_pages=True)
            self.assertEqual(report['status'],'no additional benefit')
            self.assertEqual(report['retained_verified_candidate']['recipe'],'direct')
            self.assertEqual(report['recipes'][1]['static_page_screen']['restored'],
                             [{'page':1,'reason':'render differs'}])
            self.assertFalse((output/'static/direct.pdf').exists())
            self.assertEqual(filehash(source),digest)

    def test_appearance_protection_keeps_resource_bounds(self):
        from handwriting import annotation_appearance_forms
        for name,limit in (('MAX_PROTECTED_RESOURCE_NODES',1),('MAX_PROTECTION_VISITS',1)):
            writer,_=fixture()
            with self.subTest(bound=name),patch('handwriting.'+name,limit):
                with self.assertRaisesRegex(ValueError,'bound'):annotation_appearance_forms(writer)
            writer.close()

    def test_appearance_protection_ignores_unrelated_resource_graphs(self):
        from handwriting import annotation_appearance_forms
        writer,page=fixture()
        form=page['/Annots'][0].get_object()['/AP']['/N']
        nested=DecodedStreamObject();nested.set_data(b'')
        nested.update({NameObject('/Subtype'):NameObject('/Form'),NameObject('/BBox'):ArrayObject([
            NumberObject(v) for v in (0,0,1,1)]),NameObject('/Resources'):DictionaryObject()})
        font_chain=DictionaryObject()
        cursor=font_chain
        for index in range(100):
            child=DictionaryObject();cursor[NameObject('/F'+str(index))]=child;cursor=child
        form[NameObject('/Resources')]=DictionaryObject({
            NameObject('/XObject'):DictionaryObject({NameObject('/Nested'):writer._add_object(nested)}),
            NameObject('/Font'):font_chain,
            NameObject('/ExtGState'):DictionaryObject({NameObject('/GS'):DictionaryObject()})})
        with patch('handwriting.MAX_PROTECTED_RESOURCE_NODES',30):
            protected=annotation_appearance_forms(writer)
        self.assertTrue({id(form),id(nested)} <= protected)
        self.assertLess(len(protected),30)
        writer.close()

    def test_failed_progress_write_removes_only_its_owned_temporary_file(self):
        from tools.qualify_static_ink import qualify
        from pdf_runtime import filehash
        with tempfile.TemporaryDirectory() as tmp:
            source,output=Path(tmp)/'source.pdf',Path(tmp)/'qualification'
            writer,_=fixture();writer.write(source);writer.close()
            digest=filehash(source)
            with patch('tools.qualify_static_ink.json.dump',side_effect=OSError('write interrupted')):
                with self.assertRaises(OSError):qualify(source,output,digest)
            self.assertFalse((output/'report.tmp').exists())
            self.assertFalse((output/'report.json').exists())
            self.assertEqual(filehash(source),digest)

    def test_storage_gate_accepts_exactly_ten_percent_and_rejects_less(self):
        from tools.qualify_static_ink import qualify
        from pdf_runtime import filehash
        for size,passed in ((900,True),(901,False)):
            with self.subTest(size=size),tempfile.TemporaryDirectory() as tmp:
                source=Path(tmp)/'source.pdf'
                writer,_=fixture();writer.write(source);writer.close()
                def generate(source,working,*args,static_ink=False,**kwargs):
                    path=working/'candidate.pdf'
                    with path.open('xb') as stream:stream.write(b' '*(size if static_ink else 1000))
                    return path,{}
                with patch('tools.qualify_static_ink.acceptance_context',return_value={
                        'recipe':'test','qpdf_version':'qpdf version 12.4.2','pypdf_version':'6.10.0'}),\
                     patch('tools.qualify_static_ink.direct_candidate',side_effect=generate),\
                     patch('tools.qualify_static_ink.check_qpdf'),\
                     patch('tools.qualify_static_ink.verify_direct',return_value={'complete':True}):
                    result=qualify(source,Path(tmp)/'result',filehash(source))
                self.assertEqual(result['storage_gate_passed'],passed)

    def test_no_conversion_keeps_shared_indirect_annotation_array(self):
        writer,page=fixture()
        reference=writer._add_object(ArrayObject([page['/Annots'][0]]))
        page[NameObject('/Annots')]=reference
        writer._root_object[NameObject('/PrivateAnnotationIndex')]=reference
        result=compact_ink_runs(writer)
        self.assertEqual(result['count'],0)
        self.assertIs(page.raw_get('/Annots'),reference)
        writer.close()

    def test_indirect_annotation_array_converts_and_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            source,output=Path(tmp)/'source.pdf',Path(tmp)/'output.pdf'
            writer,page=fixture()
            page[NameObject('/Annots')]=writer._add_object(page['/Annots'])
            writer.write(source);writer.close()
            with strict_parsing():manifest=build_candidate(source,output,'direct-static')
            self.assertEqual(manifest['count'],6)
            self.assertTrue(verify_candidate(source,output,manifest,allow_edges=False)['exact'])

    def test_known_boox_editing_stream_is_removed_only_from_converted_strokes(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp)/'source.pdf', Path(tmp)/'output.pdf'
            writer, page = fixture()
            points = DecodedStreamObject(); points.set_data(b'BOOX editable point data')
            points_ref = writer._add_object(points.flate_encode())
            writer._root_object[NameObject('/PrivatePointData')] = points_ref
            for position in (0,1):
                annot = page['/Annots'][position].get_object()
                annot[NameObject('/onyxpoints')] = points_ref
                annot[NameObject('/onyxpointsObjNum')] = TextStringObject(str(points_ref.idnum))
                annot[NameObject('/Contents')] = TextStringObject('')
            writer.write(source)
            manifest = compact_ink_runs(writer); writer.write(output); writer.close()
            self.assertEqual(manifest['count'],6)
            with strict_parsing(),strict_reader(source) as before,strict_reader(output) as after:
                a,b=verify_ink_runs(before,after,json.loads(json.dumps(manifest)))
                self.assertEqual(navigation_fingerprint(before,a),navigation_fingerprint(after,b))
                self.assertEqual(after.trailer['/Root']['/PrivatePointData'].get_data(),b'BOOX editable point data')
                self.assertNotIn('/onyxpoints',after.pages[0]['/Annots'][0].get_object())

    def test_unrecognized_editing_stream_data_stays_a_barrier(self):
        writer,page=fixture()
        annot=page['/Annots'][0].get_object()
        points=DecodedStreamObject();points.set_data(b'protected file')
        points[NameObject('/Type')]=NameObject('/EmbeddedFile')
        ref=writer._add_object(points)
        annot[NameObject('/onyxpoints')]=ref
        annot[NameObject('/onyxpointsObjNum')]=NumberObject(ref.idnum)
        manifest=compact_ink_runs(writer)
        self.assertNotIn(0,[p for r in manifest['ink_runs'] for p in r['source_positions']])
        self.assertTrue(any('point-data' in b['reason'] for b in manifest['barriers']))
        writer.close()

    def test_invalid_point_stream_hint_stays_a_barrier(self):
        writer,page=fixture()
        annot=page['/Annots'][0].get_object()
        points=DecodedStreamObject();points.set_data(b'BOOX editable point data')
        ref=writer._add_object(points.flate_encode())
        annot[NameObject('/onyxpoints')]=ref
        for value in (TextStringObject('not-a-number'),TextStringObject('0'),NumberObject(0)):
            annot[NameObject('/onyxpointsObjNum')]=value
            manifest=compact_ink_runs(writer)
            self.assertNotIn(0,[p for run in manifest['ink_runs'] for p in run['source_positions']])
            self.assertTrue(any('point-data' in item['reason'] for item in manifest['barriers']))
        writer.close()

    def test_resolved_point_stream_keeps_its_indirect_identity(self):
        writer,page=fixture()
        annot=page['/Annots'][0].get_object()
        points=DecodedStreamObject();points.set_data(b'BOOX editable point data')
        ref=writer._add_object(points.flate_encode())
        annot[NameObject('/onyxpoints')]=ref.get_object()
        annot[NameObject('/onyxpointsObjNum')]=TextStringObject(str(ref.idnum))
        manifest=compact_ink_runs(writer)
        self.assertIn(0,[p for run in manifest['ink_runs'] for p in run['source_positions']])
        writer.close()

    def test_clone_renumbering_uses_original_point_stream_identity(self):
        from pypdf import PdfReader
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'source.pdf'
            writer,page=fixture()
            points=DecodedStreamObject();points.set_data(b'BOOX editable point data')
            ref=writer._add_object(points.flate_encode())
            for position in (0,1):
                annot=page['/Annots'][position].get_object()
                annot[NameObject('/onyxpoints')]=ref
                annot[NameObject('/onyxpointsObjNum')]=TextStringObject(str(ref.idnum))
            writer.write(source);writer.close()
            with PdfReader(source) as original:
                cloned=PdfWriter(clone_from=original)
                self.assertNotEqual(cloned.pages[0]['/Annots'][0].get_object().raw_get('/onyxpoints').idnum,ref.idnum)
                manifest=compact_ink_runs(cloned,original)
                self.assertIn(0,[p for run in manifest['ink_runs'] for p in run['source_positions']])
                cloned.close()

    def test_nested_ordinary_appearance_is_not_rewritten_by_page_inlining(self):
        from test_viewing_copy import annotation_fixture
        with tempfile.TemporaryDirectory() as tmp:
            source,output=Path(tmp)/'source.pdf',Path(tmp)/'output.pdf'
            writer,page,annot=annotation_fixture()
            leaf=annot['/AP']['/N']
            parent=DecodedStreamObject();parent.set_data(b'q 1 0 0 1 0 0 cm /Child Do Q\n')
            parent.update({NameObject('/Type'):NameObject('/XObject'),NameObject('/Subtype'):NameObject('/Form'),
                           NameObject('/BBox'):ArrayObject(leaf['/BBox']),
                           NameObject('/Resources'):DictionaryObject({NameObject('/XObject'):DictionaryObject({
                               NameObject('/Child'):leaf.indirect_reference})})})
            annot['/AP'][NameObject('/N')]=writer._add_object(parent)
            group=writer._add_object(DictionaryObject({NameObject('/Type'):NameObject('/OCG'),
                                                       NameObject('/Name'):TextStringObject('Nested ink')}))
            writer._root_object[NameObject('/OCProperties')]=DictionaryObject({NameObject('/OCGs'):ArrayObject([group])})
            annot[NameObject('/OC')]=group
            page['/Annots'].append(writer._add_object(DictionaryObject(annot)))
            writer.write(source);writer.close()
            with strict_parsing():manifest=build_candidate(source,output,'direct-static')
            self.assertEqual(len(manifest['ink_runs'][0]['ordinary_calls']),2)
            self.assertTrue(verify_candidate(source,output,json.loads(json.dumps(manifest)),allow_edges=False)['exact'])

    def test_unfamiliar_type_and_spacing_keep_original_form_calls(self):
        from annotation_ink import inlineable
        with tempfile.TemporaryDirectory() as tmp:
            source,output=Path(tmp)/'source.pdf',Path(tmp)/'output.pdf'
            writer,page=fixture()
            form=page['/Annots'][0].get_object()['/AP']['/N']
            form.set_data(form.get_data().replace(b'/GS gs',b'/GS\tgs'))
            self.assertFalse(inlineable(form))
            writer.write(source)
            manifest=compact_ink_runs(writer);writer.write(output);writer.close()
            self.assertTrue(verify_candidate(source,output,json.loads(json.dumps(manifest)),allow_edges=False)['exact'])
        for key,value in (('/Type',NameObject('/Unfamiliar')),('/FormType',NumberObject(2))):
            writer,page=fixture();form=page['/Annots'][0].get_object()['/AP']['/N']
            form[NameObject(key)]=value
            self.assertFalse(inlineable(form))
            writer.close()

    def test_identical_runs_keep_distinct_annotation_identities(self):
        with tempfile.TemporaryDirectory() as tmp:
            source,output=Path(tmp)/'source.pdf',Path(tmp)/'output.pdf'
            writer,page=fixture()
            refs=page['/Annots']
            refs[3]=writer._add_object(DictionaryObject(refs[0].get_object()))
            refs[4]=writer._add_object(DictionaryObject(refs[1].get_object()))
            writer.write(source);writer.close()
            with strict_parsing():manifest=build_candidate(source,output,'direct-static')
            with strict_parsing(),strict_reader(output) as saved:
                identifiers=[saved.pages[0]['/Annots'][r['annotation_position']].idnum for r in manifest['ink_runs']]
                self.assertEqual(len(identifiers),len(set(identifiers)))
            self.assertTrue(verify_candidate(source,output,manifest,allow_edges=False)['exact'])

    def test_research_qualification_binds_both_recipes_and_refuses_replacement(self):
        from pdf_runtime import filehash
        from tools.qualify_static_ink import qualify
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp)/'source.pdf', Path(tmp)/'qualification'
            writer, _ = fixture(); writer.write(source); writer.close()
            digest = filehash(source)
            result = qualify(source, output, digest, selective_pages=True)
            self.assertEqual([r['status'] for r in result['recipes']], ['verified','verified'])
            self.assertTrue(all(r['verification']['complete'] for r in result['recipes']))
            self.assertEqual(result['recipes'][1]['transformations']['static_page_screen'],
                             {'screened_pages':[1],'restored':[]})
            self.assertEqual(result['source_sha256'], filehash(source))
            retained = result['retained_verified_candidate']
            self.assertEqual(filehash(retained['path']), retained['sha256'])
            self.assertTrue(any(r['candidate_sha256'] == retained['sha256'] and r['status'] == 'verified'
                                for r in result['recipes']))
            with self.assertRaises(FileExistsError): qualify(source, output, digest)
            with self.assertRaises(ValueError): qualify(source, Path(tmp)/'wrong', '0'*64)

    def test_direct_static_saved_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp)/'source.pdf', Path(tmp)/'output.pdf'
            writer, _ = fixture(); writer.write(source); writer.close()
            with strict_parsing():
                manifest = build_candidate(source, output, 'direct-static')
            self.assertEqual(manifest['count'], 6)
            self.assertFalse(any(run['bodies'] for run in manifest['ink_runs']))
            self.assertEqual(sum(len(run['ordinary_calls']) for run in manifest['ink_runs']),6)
            self.assertTrue(verify_candidate(source, output, manifest, allow_edges=False)['exact'])
            with self.assertRaisesRegex(ValueError,'exact appearance'):
                verify_candidate(source,output,manifest,allow_edges=True)

    def test_retained_dots_images_links_ocr_layers_and_shared_states_are_checked(self):
        for mutation in ('dot','image','link','ocr','layer','shared-state'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmp:
                source, output = Path(tmp)/'source.pdf', Path(tmp)/'output.pdf'
                writer, page = fixture()
                group = writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/OCG'),
                                                             NameObject('/Name'): TextStringObject('Ink')}))
                writer._root_object[NameObject('/OCProperties')] = DictionaryObject({
                    NameObject('/OCGs'): ArrayObject([group]), NameObject('/D'): DictionaryObject({
                        NameObject('/ON'): ArrayObject([group])})})
                page['/Annots'][0].get_object()[NameObject('/OC')] = group
                font = writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                    NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')}))
                page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'):font})})
                content = page['/Contents']; content.set_data(b'BT /F1 8 Tf 3 Tr (Search text) Tj ET')
                link = DictionaryObject({NameObject('/Subtype'): NameObject('/Link'),
                    NameObject('/Rect'): ArrayObject([NumberObject(v) for v in (0,0,10,10)]),
                    NameObject('/A'): DictionaryObject({NameObject('/S'):NameObject('/URI'),
                                                       NameObject('/URI'):TextStringObject('https://example.test/keep')})})
                page['/Annots'].append(writer._add_object(link))
                writer.write(source); manifest = compact_ink_runs(writer)
                if mutation == 'dot': del page['/Annots'][1]
                elif mutation == 'image':
                    page['/Annots'][3].get_object()['/AP']['/N']['/Resources']['/XObject']['/Im'].set_data(b'\x00\x00\x00')
                elif mutation == 'link': link['/A'][NameObject('/URI')] = TextStringObject('https://example.test/changed')
                elif mutation == 'ocr': content.set_data(b'')
                else:
                    form = page['/Annots'][0].get_object()['/AP']['/N']
                    target=form['/Resources']['/XObject'][manifest['ink_runs'][0]['ordinary_calls'][0]['target']]
                    if mutation == 'layer': target.pop('/OC',None)
                    else: target['/Resources']['/ExtGState']['/GS'][NameObject('/CA')] = _ExactFloat('0.5')
                writer.write(output); writer.close()
                with self.assertRaises((ValueError,KeyError)):
                    verify_candidate(source, output, manifest, allow_edges=False)

    def test_saved_runs_preserve_barriers_resources_and_exact_pixels(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp)/'source.pdf', Path(tmp)/'output.pdf'
            writer, page = fixture(); writer.write(source)
            manifest = compact_ink_runs(writer); writer.write(output); writer.close()
            self.assertEqual(manifest['count'], 6)
            self.assertEqual([r['source_positions'] for r in manifest['ink_runs']], [[0,1],[3,4],[6,7]])
            self.assertEqual([b['position'] for b in manifest['barriers']], [2,5])
            with strict_parsing(), strict_reader(source) as before, strict_reader(output) as after:
                a,b = verify_ink_runs(before, after, manifest)
                self.assertEqual(navigation_fingerprint(before,a), navigation_fingerprint(after,b))
                self.assertEqual(page_signature(before,0), page_signature(after,0))
            self.assertTrue(page_delta(source,output,0,False)['exact'])
            self.assertTrue(verify_pdfjs_page(source,output,1)['exact'])

    def test_mutated_body_clip_layer_state_and_order_fail(self):
        for mutation in ('body','clip','state','order'):
            with self.subTest(mutation=mutation),tempfile.TemporaryDirectory() as tmp:
                source=Path(tmp)/'source.pdf';writer,page=fixture();writer.write(source)
                manifest=compact_ink_runs(writer)
                form=page['/Annots'][0].get_object()['/AP']['/N']
                target=form['/Resources']['/XObject'][manifest['ink_runs'][0]['ordinary_calls'][0]['target']]
                if mutation=='body':target.set_data(target.get_data()+b' ')
                elif mutation=='clip':target['/BBox'][0]=NumberObject(1)
                elif mutation=='state':target['/Resources']['/ExtGState']['/GS'][NameObject('/CA')]=_ExactFloat('0.5')
                else:form.set_data(form.get_data()[::-1])
                with strict_parsing(),strict_reader(source) as before:
                    with self.assertRaises(ValueError):verify_ink_runs(before,writer,manifest)
                writer.close()
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'source.pdf';writer,_=fixture();writer.write(source)
            manifest=compact_ink_runs(writer);moved=copy.deepcopy(manifest)
            moved['ink_runs'][0]['annotation_position']=2
            with strict_parsing(),strict_reader(source) as before:
                with self.assertRaises(ValueError):verify_ink_runs(before,writer,moved)
            writer.close()

    def test_external_references_and_transparency_are_barriers(self):
        for change in ('protected','alpha'):
            writer, page = fixture()
            annot = page['/Annots'][0].get_object()
            if change == 'protected':
                page[NameObject('/PrivateInkReference')] = annot.indirect_reference
            else:
                annot['/AP']['/N']['/Resources']['/ExtGState']['/GS'][NameObject('/CA')] = _ExactFloat('0.5')
            manifest = compact_ink_runs(writer)
            self.assertNotIn(0,[p for r in manifest['ink_runs'] for p in r['source_positions']])
            writer.close()

    def test_sub_float_coordinate_change_is_not_hidden_by_fingerprints(self):
        from navigation import Graph
        writer = PdfWriter(); writer.add_blank_page(100,100)
        graph = Graph(writer)
        self.assertNotEqual(graph.value(_ExactFloat('1.00000000000000000001')),
                            graph.value(_ExactFloat('1.00000000000000000002')))
        writer.close()

    def test_self_consistent_manifest_cannot_bless_a_shifted_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'source.pdf'
            writer, page = fixture(); writer.write(source)
            manifest = compact_ink_runs(writer)
            form = page['/Annots'][0].get_object()['/AP']['/N']
            data = form.get_data().replace(b' cm ', b' cm 1 0 0 1 1 0 cm ', 1)
            changed = DecodedStreamObject(); changed.update(form); changed.set_data(data)
            page['/Annots'][0].get_object()['/AP'][NameObject('/N')] = writer._add_object(changed)
            manifest['ink_runs'][0]['sha256'] = hashlib.sha256(data).hexdigest()
            with strict_parsing(), strict_reader(source) as before:
                with self.assertRaisesRegex(ValueError, 'original appearance|clipping'):
                    verify_ink_runs(before, writer, manifest)
            writer.close()
