"""Optional local CUDA experiment. Production exports do not require CUDA."""
from contextlib import closing
import os
import unittest

import pypdfium2 as pdfium

from tools.cuda_pixels import CudaPixels


@unittest.skipUnless(os.environ.get('PDF_TEST_CUDA') == '1', 'Set PDF_TEST_CUDA=1 on Windows with NVIDIA CUDA')
class CudaPixelTests(unittest.TestCase):
    def test_padded_rows_with_color_at_end_and_reset(self):
        with CudaPixels() as device:
            for blocks, threads in ((1, 100), (6, 256), (100, 256), (512, 256)):
                with closing(pdfium.PdfBitmap.new_native(133, 211, pdfium.raw.FPDFBitmap_BGR, stride=400)) as bitmap:
                    for y in range(211):
                        bitmap.buffer[y*400 + 399] = 255
                    end = 210*400 + 132*3
                    bitmap.buffer[end:end+3] = [1, 2, 3]
                    raw, mode = device.convert(bitmap, blocks, threads=threads)
                    self.assertEqual(mode, 'RGB')
                    self.assertEqual(raw, bytes(133*211*3-3) + bytes([3, 2, 1]))
                    bitmap.buffer[end:end+3] = [7, 7, 7]
                    raw, mode = device.convert(bitmap, blocks, threads=threads)
                    self.assertEqual(mode, 'L')
                    self.assertEqual(raw, bytes(133*211-1) + bytes([7]))
                    with self.assertRaises(ValueError):
                        device.convert(bitmap, 0)
        with self.assertRaises(RuntimeError):
            device.convert(None)
