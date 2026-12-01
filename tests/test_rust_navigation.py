import io
import os
import unittest

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, NumberObject

from lossless_verify import _ExactFloat
from navigation import Graph, navigation_fingerprint
from tools.probe_rust_navigation import RustArrayDigest, RustNavigationGraph


@unittest.skipUnless(os.environ.get('PDF_RUST_NAV_LIBRARY'), 'Rust navigation pilot not built')
class RustNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.native = RustArrayDigest(os.environ['PDF_RUST_NAV_LIBRARY'])

    def test_exact_numbers_and_unsupported_arrays_match_python(self):
        writer = PdfWriter()
        writer.add_blank_page(200, 100)
        number_ref = writer._add_object(NumberObject(5))
        counts = {'arrays': 0, 'values': 0}
        reference = Graph(writer)
        hybrid = RustNavigationGraph(writer, self.native, counts)
        precise = ArrayObject([NumberObject(-4), FloatObject(-0.0),
                               _ExactFloat('1.00000000000000000001'), _ExactFloat('0.0125')])
        rounded = ArrayObject([*precise[:2], NumberObject(1), precise[-1]])
        large = ArrayObject([*precise[:3], _ExactFloat('1e-39')])
        mixed = ArrayObject([*precise[:3], NameObject('/Mark')])
        referenced = ArrayObject([*precise[:3], number_ref])
        cyclic = ArrayObject(precise[:3])
        cyclic.append(cyclic)
        for array in (precise, rounded, large, mixed, referenced, cyclic):
            self.assertEqual(hybrid.value(array), reference.value(array))
        self.assertNotEqual(hybrid.value(precise), hybrid.value(rounded))
        self.assertEqual(counts, {'arrays': 2, 'values': 8})

    def test_document_fingerprint_tracks_changed_ink_coordinate(self):
        def fingerprint(coordinate):
            writer = PdfWriter()
            page = writer.add_blank_page(200, 100)
            stroke = ArrayObject([NumberObject(1), NumberObject(2), FloatObject(coordinate), NumberObject(4)])
            annot = DictionaryObject({NameObject('/Subtype'): NameObject('/Ink'),
                                      NameObject('/InkList'): ArrayObject([stroke])})
            page[NameObject('/Annots')] = ArrayObject([writer._add_object(annot)])
            stream = io.BytesIO()
            writer.write(stream)
            stream.seek(0)
            with PdfReader(stream) as reader:
                counts = {'arrays': 0, 'values': 0}
                reference = navigation_fingerprint(reader)
                hybrid = navigation_fingerprint(
                    reader, _graph_type=lambda document: RustNavigationGraph(document, self.native, counts))
                self.assertEqual(reference, hybrid)
                self.assertGreaterEqual(counts['values'], 4)
                return hybrid

        self.assertNotEqual(fingerprint(3.25), fingerprint(3.5))
