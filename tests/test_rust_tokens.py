import io
import os
from pathlib import Path
import tempfile
import unittest

from pypdf import PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import NameObject, TextStringObject
from pypdf.generic._utils import read_string_from_stream

from pdf_runtime import filehash
from tools.probe_rust_tokens import MAX_TOKEN_BYTES, RustTokenDecoder, check_tokens


@unittest.skipUnless(os.environ.get('PDF_RUST_NAV_LIBRARY'), 'Rust pilot not built')
class RustTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = Path(os.environ['PDF_RUST_NAV_LIBRARY'])
        cls.decode = RustTokenDecoder(cls.library)

    def test_batch_matches_pinned_name_and_literal_decoding(self):
        names = [b'/', b'/Space#20and#23hash', b'/#e9', b'/#00']
        literals = [b'()', b'(nested (literal))', b'(a\\(b\\)\\\\)',
                    b'(a\\\r\nb\\\nc\\\rd)', b'(raw\r\nline)',
                    b'(\\0x\\07y\\377z\\12)', b'(\xfe\xff\x00x)', b'(\\n\\r\\t\\b\\f)']
        tokens = [*names, *literals]
        expected = [NameObject.unnumber(name) for name in names]
        for literal in literals:
            stream = io.BytesIO(literal)
            expected.append(bytes(read_string_from_stream(stream, 'bytes')))
            self.assertEqual(stream.tell(), len(literal))
        self.assertEqual(self.decode(tokens), expected)

    def test_refusals_do_not_affect_other_batch_results(self):
        declined = [b'', b'(unfinished', b'(done)tail', b'(\\777)', b'(\\&)', b'/short#2',
                    b'/a/b', b'/' + b'x' * MAX_TOKEN_BYTES]
        self.assertEqual(self.decode([b'()', *declined, b'/Valid']),
                         [b'', *([None] * len(declined)), b'/Valid'])

    def test_read_only_probe_checks_a_generated_document(self):
        class LegacyLiteral(TextStringObject):
            def write_to_stream(self, stream, encryption_key=None):
                stream.write(b'(legacy\\&escape)')

        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / 'tokens.pdf'
            with PdfWriter() as writer:
                writer.add_blank_page(200, 300)
                writer.root_object[NameObject('/Research key')] = TextStringObject('Exact (drawing) \\ café')
                writer.root_object[NameObject('/Legacy')] = LegacyLiteral('legacy&escape')
                with source.open('xb') as stream:
                    writer.write(stream)
            original_hash = filehash(source)

            report = check_tokens(source, self.library)

            self.assertEqual(report['pages'], 1)
            self.assertEqual(report['source_sha256'], original_hash)
            self.assertEqual(report['library_sha256'], filehash(self.library))
            self.assertEqual(filehash(source), original_hash)
            self.assertGreater(report['batches'], 0)
            self.assertGreater(report['tokens']['name']['matched'], 0)
            self.assertGreater(report['tokens']['literal']['matched'], 0)
            self.assertEqual(report['tokens']['literal']['python_only'], 1)

            invalid = source.with_name('invalid-escape.pdf')
            with invalid.open('xb') as stream:
                stream.write(source.read_bytes().replace(b'\\&escape', b'\\qescape', 1))
            read_name = NameObject.read_from_stream
            with self.assertRaisesRegex(PdfReadError, 'Unexpected escaped string'):
                check_tokens(invalid, self.library)
            self.assertIs(NameObject.read_from_stream, read_name)
