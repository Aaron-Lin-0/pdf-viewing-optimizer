"""The index-warning compatibility exception must not admit other repairs."""
import json
import logging
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, TextStringObject

from lossless_verify import UnsupportedPDF, validate_quick_input
from pdf_runtime import build_qpdf_candidate, filehash, qpdf_identity
from tools.normalize_boox import (CLASSIC_INCREMENTAL_POLICY, FAST_WEB_VIEW_POLICY, FAST_WEB_VIEW_STREAM_POLICY,
                                 normalize_index_warning, validate_direct_input)


class IndexNormalizationTests(unittest.TestCase):
    def fast_web_view(self, folder, *, streams=False):
        from test_quick_lossless import rich_fixture

        plain, linearized = folder/'plain.pdf', folder/'web.pdf'
        rich_fixture(plain)
        options = ['--object-streams=generate'] if streams else []
        subprocess.run([qpdf_identity()[0], '--linearize', '--stream-data=preserve', *options, str(plain), str(linearized)],
                       check=True, capture_output=True)
        return linearized

    def test_fast_web_view_reviews_publishes_and_recovers(self):
        from batch_workflow import BatchController, _save_job, confirmation_text, plan_batch, validate_result
        from bitmap_study import preflight

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            source = self.fast_web_view(Path(tmp))
            original = filehash(source)
            job, = plan_batch([source], profile='quick', skip_verification=False)
            self.assertEqual(job.status, 'ready', job.error)
            self.assertEqual(job.current_revision, FAST_WEB_VIEW_POLICY)
            self.assertIn('Fast Web View', confirmation_text([job]))
            with self.assertRaises(UnsupportedPDF):
                validate_quick_input(source)
            with self.assertRaises(UnsupportedPDF):
                preflight(source)

            result, = BatchController([job]).run()
            self.assertEqual(result.status, 'optimized', result.error)
            receipt = result.output.with_suffix('.json')
            report = json.loads(receipt.read_text(encoding='utf-8'))
            proof = report['source_preparation']
            self.assertEqual(proof['policy'], FAST_WEB_VIEW_POLICY)
            self.assertEqual(proof['source_sha256'], original)
            self.assertTrue(proof['active_index']['agreement'])
            self.assertTrue(proof['preservation']['complete'])
            self.assertTrue(report['verification']['exact'])
            self.assertTrue(all(row['exact'] for row in report['pdfjs_all_pages']))
            self.assertTrue(report['high_resolution_and_print']['detail']['exact'])
            self.assertEqual(filehash(source), original)
            self.assertEqual(filehash(result.output), report['output_sha256'])
            _save_job(replace(result, status='running'))
            self.assertEqual(plan_batch([source], profile='quick', skip_verification=False)[0].status, 'optimized')

            proof['active_index']['agreement'] = False
            receipt.write_text(json.dumps(report), encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, 'verified current-revision preparation'):
                validate_result(job, recovering=True)

    def test_fast_web_view_declines_stale_length_and_disagreeing_index(self):
        from tools import normalize_boox

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self.fast_web_view(root)
            stale = root/'stale.pdf'
            stale.write_bytes(source.read_bytes() + b'\n')
            with self.assertRaises(UnsupportedPDF):
                validate_direct_input(stale)
            inspect = normalize_boox._inspect_qpdf

            def missing_entry(path, identity, budget, option, **kwargs):
                rows = inspect(path, identity, budget, option, **kwargs)
                return rows[1:] if option == '--show-xref' else rows

            with patch.object(normalize_boox, '_inspect_qpdf', side_effect=missing_entry):
                with self.assertRaisesRegex(UnsupportedPDF, 'active index disagrees'):
                    validate_direct_input(source)
                with self.assertRaisesRegex(UnsupportedPDF, 'active index disagrees'):
                    normalize_boox.normalize_fast_web_view(source, root/'snapshot.pdf')
            self.assertFalse((root/'snapshot.pdf').exists())

    def test_fast_web_view_streams_publish_with_only_proven_hint_warnings(self):
        from batch_workflow import BatchController, confirmation_text, plan_batch
        from tools import normalize_boox

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            source = self.fast_web_view(root, streams=True)
            self.assertEqual(validate_direct_input(source), (1, FAST_WEB_VIEW_STREAM_POLICY))
            original = source.read_bytes()
            match = re.search(rb'/E\s+(\d+)', original[:512])
            self.assertIsNotNone(match)
            replacement = str(int(match[1]) - 7).encode().zfill(len(match[1]))
            source.write_bytes(original[:match.start(1)] + replacement + original[match.end(1):])
            digest = filehash(source)
            job, = plan_batch([source], profile='quick', skip_verification=False)
            self.assertEqual(job.status, 'ready', job.error)
            self.assertEqual(job.current_revision, FAST_WEB_VIEW_STREAM_POLICY)
            self.assertIn('Fast Web View', confirmation_text([job]))
            result, = BatchController([job]).run()
            self.assertEqual(result.status, 'optimized', result.error)
            report = json.loads(result.output.with_suffix('.json').read_text(encoding='utf-8'))
            self.assertEqual(report['source_preparation']['policy'], FAST_WEB_VIEW_STREAM_POLICY)
            self.assertTrue(report['source_preparation']['preservation']['complete'])
            self.assertTrue(report['source_preparation']['active_index']['agreement'])
            self.assertIn('end of first page section', report['source_preparation']['qpdf_linearization_warnings'][0])
            self.assertTrue(report['verification']['exact'])
            self.assertTrue(all(page['exact'] for page in report['pdfjs_all_pages']))
            self.assertEqual(filehash(result.output), report['output_sha256'])
            self.assertEqual(filehash(source), digest)

            stale = root/'stale-stream.pdf'
            stale.write_bytes(source.read_bytes() + b'\n')
            with self.assertRaises(UnsupportedPDF):
                validate_direct_input(stale)

            qpdf_check = normalize_boox.check_qpdf

            def extra_warning(path, identity, budget=None, *, verify_warnings=None):
                if Path(path) == source and verify_warnings is not None:
                    result = subprocess.run([identity[0], '--check-linearization', str(source)],
                                            capture_output=True, text=True)
                    verify_warnings(result.stderr.replace('qpdf: operation succeeded with warnings',
                        f'WARNING: {source}: unexpected stream warning\nqpdf: operation succeeded with warnings'))
                else:
                    qpdf_check(path, identity, budget, verify_warnings=verify_warnings)

            rejected = root/'unverified.pdf'
            with patch.object(normalize_boox, 'check_qpdf', side_effect=extra_warning):
                with self.assertRaisesRegex(UnsupportedPDF, 'outside the supported Fast Web View hints'):
                    normalize_boox.normalize_fast_web_view_streams(source, rejected)
            self.assertFalse(rejected.exists())

    def fixture(self, folder, warning=True):
        path = folder / 'source.pdf'
        with PdfWriter() as writer:
            writer.add_blank_page(100, 100)
            writer.add_metadata({'/Producer': 'NeoPdf'})
            writer.write(path)
        if warning:
            data = re.sub(rb'xref\n0 (\d+)\n0000000000 65535 f \n',
                          lambda m: b'xref\n1 ' + str(int(m[1])-1).encode() + b'\n',
                          path.read_bytes())
            path.write_bytes(data)
        return path

    def test_exact_warning_passes_without_changing_default_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = self.fixture(root); digest = filehash(source)
            with self.assertRaisesRegex(UnsupportedPDF, 'zero-indexed'):
                validate_quick_input(source)
            self.assertEqual(validate_direct_input(source), (1, True))
            result = normalize_index_warning(source, root/'out.pdf')
            self.assertTrue(result['preservation']['complete'])
            self.assertEqual(validate_quick_input(root/'out.pdf'), 1)
            self.assertEqual(filehash(source), digest)
            with self.assertRaises(FileExistsError):
                normalize_index_warning(source, root/'out.pdf')

    def test_no_warning_and_other_warning_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = self.fixture(root, False)
            with self.assertRaisesRegex(UnsupportedPDF, 'warning is required'):
                normalize_index_warning(source, root/'out.pdf')
            with patch('tools.normalize_boox.strict_reader', side_effect=lambda _: logging.getLogger('pypdf._reader').warning('Other repair')):
                with self.assertRaisesRegex(UnsupportedPDF, 'Other repair'):
                    normalize_index_warning(source, root/'out.pdf')
            self.assertFalse((root/'out.pdf').exists())

    def test_direct_reviews_and_verifies_incremental_export_against_original(self):
        from batch_workflow import BatchController, _save_job, confirmation_text, plan_batch, validate_result
        from test_overnight import BooxPreprocessingTests

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            source = BooxPreprocessingTests().incremental(root, 'Another exporter')
            digest = filehash(source)
            job, = plan_batch([source], profile='quick', skip_verification=False)
            self.assertEqual(job.status, 'ready', job.error)
            self.assertEqual(job.current_revision, CLASSIC_INCREMENTAL_POLICY)
            self.assertIn('snapshot of the current revision', confirmation_text([job]))
            self.assertEqual(plan_batch([source], optimizer='qpdf', profile='quick', skip_verification=False)[0].status, 'rejected')
            self.assertFalse(job.output.exists())

            result, = BatchController([job]).run()
            self.assertEqual(result.status, 'optimized', result.error)
            report_path = result.output.with_suffix('.json')
            report = json.loads(report_path.read_text(encoding='utf-8'))
            self.assertEqual(report['source_sha256'], digest)
            self.assertEqual(report['source_preparation']['source_sha256'], digest)
            self.assertTrue(report['source_preparation']['preservation']['complete'])
            self.assertTrue(report['source_preparation']['active_index']['agreement'])
            self.assertTrue(report['verification']['exact'])
            self.assertTrue(all(row['exact'] for row in report['pdfjs_all_pages']))
            self.assertTrue(report['high_resolution_and_print']['detail']['exact'])
            self.assertEqual(filehash(source), digest)
            self.assertEqual(filehash(result.output), report['output_sha256'])
            _save_job(replace(result,status='running'))
            self.assertEqual(plan_batch([source], profile='quick', skip_verification=False)[0].status, 'optimized')

            report.pop('source_preparation')
            report_path.write_text(json.dumps(report), encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, 'verified current-revision preparation'):
                validate_result(job, recovering=True)

    def test_latest_bindings_win_across_multiple_classic_saves(self):
        from pypdf import PdfReader
        from pypdf.generic import DecodedStreamObject
        from tools.normalize_boox import normalize_classic_incremental

        def append_save(data, ref=None, body=None):
            previous = int(re.search(rb'startxref\s+(\d+)\s+%%EOF\s*$', data)[1])
            offset = len(data)
            if body is not None:
                data += f'{ref.idnum} 0 obj\n'.encode() + body + b'\nendobj\n'
            entry = f'{offset:010d} 00000 n' if body is not None else '0000000000 00001 f'
            table = f'{ref.idnum} 1\n{entry} \n' if ref else '0 0\n'
            return data + (f'xref\n{table}trailer\n'
                           f'<< /Size {size} /Root {catalog.idnum} 0 R /Info {info.idnum} 0 R /Prev {previous} >>\n'
                           f'startxref\n{len(data)}\n%%EOF\n').encode()

        with tempfile.TemporaryDirectory() as tmp, PdfWriter() as writer:
            root = Path(tmp)
            source, snapshot = root/'source.pdf', root/'snapshot.pdf'
            page = writer.add_blank_page(72, 96)
            stream = DecodedStreamObject()
            stream.set_data(b'1 1 1 1 re f')
            content = writer._add_object(stream)
            page[NameObject('/Contents')] = content
            free = writer._add_object(TextStringObject('retired private object'))
            catalog, info = writer.root_object.indirect_reference, writer._info.indirect_reference
            size = len(writer._objects) + 1
            writer.write(source)
            replacement = b'9 9 9 9 re f'
            updated_stream = f'<< /Length {len(replacement)} >>\nstream\n'.encode() + replacement + b'\nendstream'
            source.write_bytes(append_save(append_save(append_save(source.read_bytes(), content, updated_stream), free)))
            digest = filehash(source)
            self.assertEqual(validate_direct_input(source), (1, CLASSIC_INCREMENTAL_POLICY))
            proof = normalize_classic_incremental(source, snapshot)
            self.assertEqual(proof['active_index']['revisions'], 4)
            self.assertEqual(proof['active_index']['free_entries'], 1)
            self.assertEqual(proof['preservation']['unreferenced_objects_preserved'], 0)
            self.assertEqual(filehash(source), digest)
            with PdfReader(snapshot) as saved:
                self.assertEqual(saved.pages[0].get_contents().get_data(), replacement)

            damaged = root/'damaged.pdf'
            data = source.read_bytes()
            latest = re.search(rb'startxref\s+(\d+)\s+%%EOF\s*$', data)[1]
            start = int(latest)
            damaged.write_bytes(data[:start] + re.sub(rb'/Prev \d+', b'/Prev ' + latest, data[start:]))
            with self.assertRaises(UnsupportedPDF):
                validate_direct_input(damaged)

    def test_snapshot_rejects_review_reader_from_a_different_file(self):
        from tools.normalize_boox import normalize_classic_incremental, open_direct_input
        from test_overnight import BooxPreprocessingTests

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            control = root/'control'
            control.mkdir()
            fixture = BooxPreprocessingTests()
            source = fixture.incremental(root, 'Other Producer A')
            different = fixture.incremental(control, 'Other Producer B')
            snapshot = root/'snapshot.pdf'
            with open_direct_input(different) as (reader, policy):
                self.assertEqual(policy, CLASSIC_INCREMENTAL_POLICY)
                with self.assertRaisesRegex(ValueError, 'since its active index was read'):
                    normalize_classic_incremental(source, snapshot, _reviewed_reader=reader)
            self.assertFalse(snapshot.exists())

    def test_required_tag_tree_link_is_checked_during_batch_review(self):
        from batch_workflow import plan_batch
        from pypdf.generic import DictionaryObject, IndirectObject

        for key in ('/ParentTree', '/IDTree'):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp, PdfWriter() as writer:
                source = Path(tmp)/'tagged.pdf'
                writer.add_blank_page(72, 96)
                tree = DictionaryObject({NameObject('/Type'): NameObject('/StructTreeRoot'),
                                         NameObject(key): IndirectObject(99, 0, writer)})
                writer.root_object[NameObject('/StructTreeRoot')] = writer._add_object(tree)
                writer.write(source)
                job, = plan_batch([source], profile='quick', skip_verification=False)
                self.assertEqual(job.status, 'rejected')
                self.assertIn('missing a structure-tree object', job.error)
                self.assertIsNone(job.output)

    def index_hole_fixture(self, folder, defect=None):
        from contextlib import closing
        from pypdf.generic import DictionaryObject, IndirectObject
        from test_quick_lossless import rich_fixture

        base, source = folder/'base.pdf', folder/'source.pdf'
        rich_fixture(base)
        with closing(PdfWriter(clone_from=base)) as writer:
            tag = DictionaryObject({NameObject('/Type'): NameObject('/StructTreeRoot')})
            tag[NameObject('/IDTree')] = writer._add_object(DictionaryObject())
            tag[NameObject('/ParentTree')] = writer._add_object(DictionaryObject())
            writer.root_object[NameObject('/StructTreeRoot')] = writer._add_object(tag)
            hole_id = len(writer._objects) + 1
            if defect == 'tagged reference':
                tag[NameObject('/ParentTree')] = IndirectObject(hole_id, 0, writer)
            elif defect == 'orphan reference':
                orphan = DictionaryObject()
                writer._add_object(orphan)
                hole_id += 1
                orphan[NameObject('/Data')] = IndirectObject(hole_id, 0, writer)
            elif defect == 'alternate definition':
                writer._add_object(TextStringObject('hidden data'))
            writer.write(source)
        data = source.read_bytes()
        start = int(re.search(rb'startxref\s+(\d+)\s+%%EOF\s*$', data)[1])
        table = data[start:]
        if defect == 'alternate definition':
            lines = table.splitlines(keepends=True)
            lines[hole_id + 2] = b'0000000000 00000 n \n'
            table = b''.join(lines)
        else:
            table = re.sub(rb'\Axref\n0 \d+\n', f'xref\n0 {hole_id + 1}\n'.encode(), table)
            table = table.replace(b'trailer\n', b'0000000000 00000 n \ntrailer\n', 1)
            table = re.sub(rb'/Size \d+', f'/Size {hole_id + 1}'.encode(), table, count=1)
        source.write_bytes(data[:start] + table)
        return source

    def test_unused_classic_index_hole_preserves_tagged_navigation_through_direct(self):
        from pypdf import PdfReader
        from batch_workflow import BatchController, _save_job, confirmation_text, plan_batch, validate_result
        from tools.normalize_boox import UNREFERENCED_INDEX_HOLES_POLICY, normalize_unreferenced_index_holes

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            folder = Path(tmp)
            source = self.index_hole_fixture(folder)
            original = filehash(source)
            snapshot = folder/'snapshot.pdf'
            proof = normalize_unreferenced_index_holes(source, snapshot)
            self.assertTrue(proof['preservation']['complete'])
            differences = [(a, b) for a, b in zip(source.read_bytes(), snapshot.read_bytes(), strict=True) if a != b]
            self.assertEqual(differences, [(ord('n'), ord('f'))])
            job, = plan_batch([source], profile='quick', skip_verification=False)
            self.assertEqual(job.status, 'ready', job.error)
            self.assertEqual(job.current_revision, UNREFERENCED_INDEX_HOLES_POLICY)
            self.assertIn('cross-reference table', confirmation_text([job]))
            result, = BatchController([job]).run()
            self.assertEqual(result.status, 'optimized', result.error)
            report = json.loads(result.output.with_suffix('.json').read_text(encoding='utf-8'))
            self.assertEqual(report['source_preparation']['unreferenced_index_holes'], 1)
            self.assertTrue(report['verification']['complete'])
            self.assertEqual(filehash(source), original)
            self.assertEqual(filehash(result.output), report['output_sha256'])
            _save_job(replace(result, status='running'))
            self.assertEqual(plan_batch([source], profile='quick', skip_verification=False)[0].status, 'optimized')
            report['source_preparation'].pop('unreferenced_index_holes')
            result.output.with_suffix('.json').write_text(json.dumps(report), encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, 'verified current-revision preparation'):
                validate_result(job, recovering=True)
            with PdfReader(result.output) as reader:
                tags = reader.root_object['/StructTreeRoot']
                self.assertEqual(tags['/ParentTree'], {})
                self.assertEqual(tags['/IDTree'], {})

    def test_referenced_index_holes_and_alternate_definitions_fail_review(self):
        from batch_workflow import plan_batch

        for defect, reason in (('tagged reference', 'missing a structure-tree object'),
                               ('orphan reference', 'index hole is still referenced'),
                               ('alternate definition', 'alternate object definition')):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as tmp:
                source = self.index_hole_fixture(Path(tmp), defect)
                job, = plan_batch([source], profile='quick', skip_verification=False)
                self.assertEqual(job.status, 'rejected')
                self.assertIn(reason, job.error)
                self.assertIsNone(job.output)

    def test_incremental_classic_hole_preserves_active_graph_and_refuses_alternate_definition(self):
        from batch_workflow import BatchController, plan_batch
        from test_overnight import BooxPreprocessingTests
        from tools.normalize_boox import UNREFERENCED_INDEX_HOLES_POLICY

        for defect in (None, 'alternate definition'):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
                root = Path(tmp)
                seed = self.index_hole_fixture(root, defect)
                first_save = BooxPreprocessingTests().incremental(root, 'First revision', seed=seed)
                next_folder = root/'next'
                next_folder.mkdir()
                source = BooxPreprocessingTests().incremental(next_folder, 'Latest revision', seed=first_save)
                original = filehash(source)
                job, = plan_batch([source], profile='quick', skip_verification=False)
                if defect:
                    self.assertEqual(job.status, 'rejected')
                    self.assertIn('alternate object definition', job.error)
                    self.assertIsNone(job.output)
                else:
                    self.assertEqual(job.status, 'ready', job.error)
                    self.assertEqual(job.current_revision, UNREFERENCED_INDEX_HOLES_POLICY)
                    result, = BatchController([job]).run()
                    self.assertEqual(result.status, 'optimized', result.error)
                    report = json.loads(result.output.with_suffix('.json').read_text(encoding='utf-8'))
                    preparation = report['source_preparation']
                    self.assertEqual(preparation['active_index']['revisions'], 3)
                    self.assertEqual(preparation['unreferenced_index_holes'], 1)
                    self.assertTrue(preparation['preservation']['complete'])
                    self.assertTrue(report['verification']['complete'])
                    with PdfReader(result.output) as reader:
                        self.assertEqual(reader.metadata.producer, 'Latest revision')
                        self.assertNotIn('/Prev', reader.trailer)
                self.assertEqual(filehash(source), original)

    def test_classic_object_offsets_accept_only_an_immediate_matching_header(self):
        from batch_workflow import BatchController, plan_batch, validate_result
        from test_quick_lossless import rich_fixture
        from tools.normalize_boox import CLASSIC_OBJECT_LINE_POLICY

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            base, source, ambiguous = root/'base.pdf', root/'line-prefix.pdf', root/'ambiguous.pdf'
            rich_fixture(base)
            data = base.read_bytes()
            start = int(re.search(rb'startxref\s+(\d+)\s+%%EOF\s*$', data)[1])
            table = data[start:]
            row = re.search(rb'\n([0-9]{10}) 00000 n ', table)
            offset = int(row[1])
            self.assertEqual(data[offset-1:offset], b'\n')
            self.assertTrue(data[offset:offset+8].startswith(b'1 0 obj'))
            for path, prefix in ((source, 1), (ambiguous, 2)):
                patched = table[:row.start(1)] + f'{offset - prefix:010d}'.encode() + table[row.end(1):]
                path.write_bytes(data[:start] + patched)
            rejected, = plan_batch([ambiguous], profile='quick', skip_verification=False)
            self.assertEqual(rejected.status, 'rejected')
            self.assertIsNone(rejected.output)
            original = filehash(source)
            job, = plan_batch([source], profile='quick', skip_verification=False)
            self.assertEqual(job.status, 'ready', job.error)
            self.assertEqual(job.current_revision, CLASSIC_OBJECT_LINE_POLICY)
            result, = BatchController([job]).run()
            self.assertEqual(result.status, 'optimized', result.error)
            receipt = result.output.with_suffix('.json')
            report = json.loads(receipt.read_text(encoding='utf-8'))
            prep = report['source_preparation']
            self.assertEqual(prep['active_index']['line_prefix_offsets'], 1)
            self.assertTrue(prep['preservation']['complete'])
            self.assertTrue(report['verification']['complete'])
            self.assertEqual(filehash(source), original)
            prep['active_index'].pop('line_prefix_offsets')
            receipt.write_text(json.dumps(report), encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, 'verified current-revision preparation'):
                validate_result(job, recovering=True)

    def test_mixed_index_requires_binding_agreement_and_preserves_carrier_payloads(self):
        from pypdf import PdfReader
        from test_overnight import BooxPreprocessingTests
        from test_quick_lossless import rich_fixture
        from tools import normalize_boox

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plain, packed, snapshot = (root/name for name in ('plain.pdf', 'packed.pdf', 'snapshot.pdf'))
            rich_fixture(plain)
            build_qpdf_candidate(plain, packed, strict=True)
            source = BooxPreprocessingTests().incremental(root, 'Another exporter', seed=packed)
            self.assertEqual(validate_direct_input(source), (1, normalize_boox.STREAM_INCREMENTAL_POLICY))
            inspect = normalize_boox._inspect_qpdf

            def changed_binding(path, identity, budget, option, **kwargs):
                lines = inspect(path, identity, budget, option, **kwargs)
                if option == '--show-xref':
                    return [re.sub(r'(compressed; stream = \d+, index = )(\d+)',
                                   lambda match: match[1] + str(int(match[2])+1), line)
                            for line in lines]
                return lines

            with patch.object(normalize_boox, '_inspect_qpdf', side_effect=changed_binding):
                with self.assertRaisesRegex(UnsupportedPDF, 'active index disagrees'):
                    normalize_boox.normalize_stream_incremental(source, snapshot)
            self.assertFalse(snapshot.exists())
            proof = normalize_boox.normalize_stream_incremental(source, snapshot)
            self.assertTrue(proof['active_index']['agreement'])
            self.assertGreater(proof['preservation']['unreferenced_objects_preserved'], 0)
            with PdfReader(snapshot) as reader:
                self.assertEqual(reader.metadata.producer, 'Another exporter')
                self.assertEqual(reader.attachments['data.bin'], [b'attachment data'])

    def test_classic_snapshot_preserves_valid_layers_and_only_omits_recognized_absent_layer(self):
        from contextlib import closing, redirect_stdout
        from io import StringIO
        from pypdf import PdfReader
        from pypdf.generic import DictionaryObject, IndirectObject
        from quick_lossless import optimize_quick
        from test_overnight import BooxPreprocessingTests
        from test_quick_lossless import rich_fixture
        from tools.normalize_boox import normalize_classic_incremental
        from viewing_copy import VerificationSession, verify_flattened

        for contaminate in (False, True):
            with self.subTest(contaminate=contaminate), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                base, seed, snapshot = (root/name for name in ('base.pdf', 'seed.pdf', 'snapshot.pdf'))
                rich_fixture(base)
                with closing(PdfWriter(clone_from=base)) as writer:
                    page = writer.pages[0]
                    layers = writer.root_object['/OCProperties']
                    layers[NameObject('/D')] = DictionaryObject({NameObject('/BaseState'): NameObject('/OFF')})
                    missing = [IndirectObject(number, 0, writer) for number in (1738407840, -1, 0)]
                    for layer in (*missing, layers['/OCGs'][0]):
                        widget = page['/Annots'][0].get_object()
                        stamp = DictionaryObject({NameObject('/Type'): NameObject('/Annot'),
                                                  NameObject('/Subtype'): NameObject('/Stamp'),
                                                  NameObject('/Name'): NameObject('/#ONYX-STROKE'),
                                                  NameObject('/Rect'): widget.raw_get('/Rect'),
                                                  NameObject('/AP'): widget.raw_get('/AP'), NameObject('/OC'): layer})
                        if layer == missing[1]:
                            stamp[NameObject('/Name')] = NameObject('/BOOX-CUSTOM')
                            stamp[NameObject('/onyxtag')] = TextStringObject('fixture')
                            if contaminate:
                                stamp[NameObject('/UnrelatedMissingField')] = missing[1]
                        page['/Annots'].append(writer._add_object(stamp))
                    writer.write(seed)
                source = BooxPreprocessingTests().incremental(root, 'Another exporter', seed=seed)
                if contaminate:
                    with self.assertRaisesRegex(ValueError, 'outside the proven BOOX layer'):
                        normalize_classic_incremental(source, snapshot)
                    self.assertFalse(snapshot.exists())
                    continue
                self.assertEqual(validate_direct_input(source), (1, CLASSIC_INCREMENTAL_POLICY))
                proof = normalize_classic_incremental(source, snapshot)
                self.assertEqual(proof['normalized_missing_OC'], [(-1, 0), (0, 0), (1738407840, 0)])
                self.assertEqual(proof['qpdf_layer_warnings'], {'check': {'-1 0 R': 1, '0 0 R': 1},
                                                                'rewrite': {'-1 0 R': 1, '0 0 R': 1}})
                with PdfReader(snapshot) as saved:
                    annotations = saved.pages[0]['/Annots']
                    for inactive in annotations[-4:-1]:self.assertNotIn('/OC', inactive.get_object())
                    self.assertEqual(annotations[-1].get_object()['/OC']['/Name'], 'Ink')
                    self.assertEqual(saved.root_object['/OCProperties']['/D']['/BaseState'], '/OFF')
                original_hash = filehash(source)
                compare = VerificationSession.compare
                for reuse in (False, True):
                    with self.subTest(reuse=reuse):
                        viewing = root/f'viewing-{reuse}.pdf'
                        stdout = StringIO()

                        def check_reader_lifetime(session, *args, **kwargs):
                            self.assertEqual(session.reader.stream.closed, reuse)
                            self.assertEqual(inspect.call_args.args[0].stream.closed, reuse)
                            return compare(session, *args, **kwargs)

                        with (patch('quick_lossless.direct_candidate', side_effect=AssertionError('Unnecessary rebuild')),
                              patch('viewing_copy.verify_flattened', wraps=verify_flattened) as inspect,
                              patch.object(VerificationSession, 'compare', check_reader_lifetime),
                              redirect_stdout(stdout)):
                            optimize_quick(source, viewing, expected_source_sha256=original_hash,
                                           _reuse_snapshot_readers=reuse, skip_verification=False)
                        report = json.loads(viewing.with_suffix('.json').read_text(encoding='utf-8'))
                        self.assertEqual(report['status'], 'optimized', report.get('reason'))
                        self.assertEqual(report['acceptance_context'].get('snapshot_readers_reused', False), reuse)
                        self.assertIn('Verified vector content/navigation/appearance: 1/1', stdout.getvalue())
                        self.assertFalse(report['source_preparation']['snapshot_has_inline_opportunity'])
                        self.assertEqual(report['pipeline'], ['verified current-revision snapshot'])
                        self.assertEqual(report['source_preparation']['output_sha256'], report['output_sha256'])
                        self.assertTrue(report['verification']['complete'])
                        self.assertTrue(all(page['exact'] for page in report['pdfjs_all_pages']))
                        self.assertEqual(filehash(source), original_hash)
                        self.assertEqual(filehash(viewing), report['output_sha256'])

                readers = []

                def change_retained_bytes(*args, _reviewed_reader, _retain_snapshot_reader, **kwargs):
                    readers.append(_reviewed_reader)

                    def alter_candidate(reader, scope):
                        readers.append(reader)
                        reader.stream.seek(0, 2)
                        reader.stream.write(b'changed reader bytes')
                        _retain_snapshot_reader(reader, scope)

                    return normalize_classic_incremental(*args, _reviewed_reader=_reviewed_reader,
                                                         _retain_snapshot_reader=alter_candidate, **kwargs)

                changed = root/'changed-reader.pdf'
                with patch('tools.normalize_boox.normalize_classic_incremental', change_retained_bytes):
                    optimize_quick(source, changed, expected_source_sha256=original_hash, _reuse_snapshot_readers=True, skip_verification=False)
                report = json.loads(changed.with_suffix('.json').read_text(encoding='utf-8'))
                self.assertEqual(report['status'], 'no improvement')
                self.assertIn('Retained snapshot reader does not match', report['reason'])
                self.assertFalse(changed.exists())
                self.assertEqual(filehash(source), original_hash)
                self.assertEqual(len(readers), 2)
                self.assertTrue(all(reader.stream.closed for reader in readers))

    def test_layer_snapshot_keeps_supported_inlining(self):
        from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NumberObject
        from quick_lossless import optimize_quick
        from test_inline_handwriting import fixture
        from test_overnight import BooxPreprocessingTests

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            seed, viewing = root/'seed.pdf', root/'viewing.pdf'
            writer, _, leaf = fixture()
            stamp = DictionaryObject({NameObject('/Type'): NameObject('/Annot'),
                                      NameObject('/Subtype'): NameObject('/Stamp'),
                                      NameObject('/Name'): NameObject('/#ONYX-STROKE'),
                                      NameObject('/Rect'): ArrayObject([NumberObject(x) for x in (0, 0, 60, 60)]),
                                      NameObject('/AP'): DictionaryObject({NameObject('/N'): leaf.indirect_reference}),
                                      NameObject('/OC'): IndirectObject(0, 0, writer)})
            writer.pages[0][NameObject('/Annots')] = ArrayObject([writer._add_object(stamp)])
            writer._add_object(TextStringObject('obsolete editor recovery data '*3000))
            writer.write(seed)
            source = BooxPreprocessingTests().incremental(root, 'Another exporter', seed=seed)
            optimize_quick(source, viewing, _reuse_snapshot_readers=True, skip_verification=False)
            report = json.loads(viewing.with_suffix('.json').read_text(encoding='utf-8'))
            self.assertEqual(report['status'], 'optimized', report.get('reason'))
            self.assertNotIn('snapshot_readers_reused', report['acceptance_context'])
            self.assertTrue(report['source_preparation']['snapshot_has_inline_opportunity'])
            self.assertEqual(report['transformations']['kind'], 'direct')
            self.assertEqual(report['transformations']['inlined_form_calls'], 2)

    def test_failed_preparation_stops_before_building_the_viewing_copy(self):
        from quick_lossless import optimize_quick
        from test_overnight import BooxPreprocessingTests

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            source = BooxPreprocessingTests().incremental(root)
            output = root/'out.pdf'
            with patch('tools.normalize_boox.check_qpdf', side_effect=ValueError('qpdf reported unfamiliar warnings')), \
                 patch('quick_lossless.direct_candidate') as transform:
                optimize_quick(source, output, skip_verification=False)
            transform.assert_not_called()
            self.assertFalse(output.exists())
            report = json.loads(output.with_suffix('.json').read_text(encoding='utf-8'))
            self.assertEqual(report['status'], 'no improvement')
            self.assertIn('unfamiliar warnings', report['reason'])

    def test_warning_does_not_hide_a_signature(self):
        from pypdf.generic import DictionaryObject

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'signed.pdf'
            with PdfWriter() as writer:
                writer.add_blank_page(100, 100)
                writer.add_metadata({'/Producer': 'NeoPdf'})
                writer._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Sig')}))
                writer.write(source)
            data = re.sub(rb'xref\n0 (\d+)\n0000000000 65535 f \n',
                          lambda match: b'xref\n1 ' + str(int(match[1])-1).encode() + b'\n',source.read_bytes())
            source.write_bytes(data)
            with self.assertRaisesRegex(ValueError, 'signatures'):
                validate_direct_input(source)

    def test_incremental_history_remains_blocking(self):
        from test_overnight import BooxPreprocessingTests
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = BooxPreprocessingTests().incremental(root)
            with self.assertRaisesRegex(UnsupportedPDF, 'incremental'):
                normalize_index_warning(source, root/'out.pdf')
            self.assertFalse((root/'out.pdf').exists())

    def test_mutation_never_publishes_and_cleans_temporary_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = self.fixture(root)
            def changed(_source, destination, **kwargs):
                with PdfWriter() as writer:
                    writer.add_blank_page(100,100)
                    writer._root_object[NameObject('/LostOriginal')] = TextStringObject('damage')
                    writer.write(destination)
            with patch('tools.normalize_boox.build_qpdf_candidate', side_effect=changed):
                with self.assertRaises(ValueError):
                    normalize_index_warning(source, root/'out.pdf')
            self.assertEqual(list(root.iterdir()), [source])

    def test_source_change_blocks_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = self.fixture(root)
            def changed(source, destination, **kwargs):
                build_qpdf_candidate(source, destination, **kwargs)
                with source.open('ab') as stream:
                    stream.write(b'\n')
            with patch('tools.normalize_boox.build_qpdf_candidate', side_effect=changed):
                with self.assertRaisesRegex(ValueError, 'Original changed'):
                    normalize_index_warning(source, root/'out.pdf')
            self.assertEqual(list(root.iterdir()), [source])
