use sha2::{Digest, Sha256};
use zlib_rs::{compress_bound, compress_slice, DeflateConfig, ReturnCode};

// Bitmap's 40-million-pixel limit with three RGB channels.
const MAX_BITMAP_BYTES: usize = 40_000_000 * 3;

#[no_mangle]
pub extern "C" fn pdf_bitmap_deflate_bound_v1(len: usize) -> usize {
    if len == 0 || len > MAX_BITMAP_BYTES {
        return 0;
    }
    compress_bound(len)
}

/// Compress one RGB or grayscale bitmap to zlib at the existing level 6.
/// A zero result delegates to the caller's compressor.
///
/// # Safety
/// `input` must be readable for `len` bytes and `output` writable for `capacity`
/// bytes. The buffers must stay valid and disjoint for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn pdf_bitmap_deflate_v1(
    input: *const u8,
    len: usize,
    output: *mut u8,
    capacity: usize,
) -> usize {
    let bound = pdf_bitmap_deflate_bound_v1(len);
    if input.is_null() || output.is_null() || bound == 0 || capacity != bound {
        return 0;
    }
    let input = unsafe { std::slice::from_raw_parts(input, len) };
    let output = unsafe { std::slice::from_raw_parts_mut(output, capacity) };
    compress_bitmap(input, output)
}

fn compress_bitmap(input: &[u8], output: &mut [u8]) -> usize {
    let (encoded, status) = compress_slice(output, input, DeflateConfig::new(6));
    if status == ReturnCode::Ok {
        encoded.len()
    } else {
        0
    }
}

/// Encode top-down PDFium pixels as tightly packed gray or RGB and return
/// the zlib length. Write the SHA-256 of the uncompressed pixels and the
/// canonical channel count on success. Zero indicates a decline.
///
/// # Safety
/// `input` must be readable for `len` bytes. `output` must be readable and
/// writable for `capacity` bytes, `digest` writable for 32 bytes, and
/// `channels` writable for one byte. The buffers must stay valid and
/// disjoint for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn pdf_bitmap_encode_pixels_v1(
    input: *const u8,
    len: usize,
    width: usize,
    height: usize,
    stride: usize,
    format: u32,
    output: *mut u8,
    capacity: usize,
    digest: *mut u8,
    channels: *mut u8,
) -> usize {
    let source_channels = match format {
        1 => 1,     // FPDFBitmap_Gray
        2 => 3,     // FPDFBitmap_BGR
        3 | 4 => 4, // FPDFBitmap_BGRx and FPDFBitmap_BGRA
        _ => return 0,
    };
    let Some(pixels) = width.checked_mul(height) else {
        return 0;
    };
    if pixels == 0 || pixels > MAX_BITMAP_BYTES / 3 {
        return 0;
    }
    let row_bytes = width * source_channels;
    let Some(input_span) = stride
        .checked_mul(height - 1)
        .and_then(|offset| offset.checked_add(row_bytes))
    else {
        return 0;
    };
    if input.is_null()
        || output.is_null()
        || digest.is_null()
        || channels.is_null()
        || stride < row_bytes
        || stride > isize::MAX as usize
        || len > isize::MAX as usize
        || len < input_span
        || capacity != pdf_bitmap_deflate_bound_v1(pixels * 3)
    {
        return 0;
    }

    let input = unsafe { std::slice::from_raw_parts(input, input_span) };
    let rows = || input.chunks(stride).map(|row| &row[..row_bytes]);
    let mut packed = Vec::new();
    let (raw, channel_count) = match source_channels {
        1 if stride == row_bytes => (input, 1),
        1 => {
            if packed.try_reserve_exact(pixels).is_err() {
                return 0;
            }
            for row in rows() {
                packed.extend_from_slice(row);
            }
            (packed.as_slice(), 1)
        }
        3 => match pack_rows::<3>(input, width, stride, pixels, &mut packed) {
            Some(count) => (packed.as_slice(), count),
            None => return 0,
        },
        _ => match pack_rows::<4>(input, width, stride, pixels, &mut packed) {
            Some(count) => (packed.as_slice(), count),
            None => return 0,
        },
    };

    let output = unsafe { std::slice::from_raw_parts_mut(output, capacity) };
    let size = compress_bitmap(raw, output);
    if size != 0 {
        let hash = Sha256::digest(raw);
        unsafe {
            std::ptr::copy_nonoverlapping(hash.as_ptr(), digest, hash.len());
            channels.write(channel_count);
        }
    }
    size
}

// Specialize both row formats so the inner loop steps by a constant stride.
// A gray page is read once. If color appears, restart at the first pixel
// with RGB output. Ignore the optional fourth byte and row padding.
fn pack_rows<const N: usize>(
    input: &[u8],
    width: usize,
    stride: usize,
    pixels: usize,
    packed: &mut Vec<u8>,
) -> Option<u8> {
    let rows = || {
        input
            .chunks(stride)
            .map(|r| r[..width * N].as_chunks::<N>().0)
    };
    packed.try_reserve_exact(pixels).ok()?;
    for row in rows() {
        for p in row {
            if p[0] != p[1] || p[1] != p[2] {
                packed.clear();
                packed.try_reserve_exact(pixels * 3).ok()?;
                for colors in rows() {
                    for c in colors {
                        packed.extend_from_slice(&[c[2], c[1], c[0]]);
                    }
                }
                return Some(3);
            }
            packed.push(p[0]);
        }
    }
    Some(1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bitmap_compression_is_lossless_and_rejects_invalid_buffers() {
        let data = [0, 12, 45, 255].repeat(1000);
        let cap = pdf_bitmap_deflate_bound_v1(data.len());
        let mut output = vec![0; cap];
        let size =
            unsafe { pdf_bitmap_deflate_v1(data.as_ptr(), data.len(), output.as_mut_ptr(), cap) };
        assert!(0 < size && size < cap);
        let mut decoded = vec![0; data.len()];
        let (bytes, status) = zlib_rs::decompress_slice(
            &mut decoded,
            &output[..size],
            zlib_rs::InflateConfig::default(),
        );
        assert_eq!(status, ReturnCode::Ok);
        assert_eq!(bytes, data);
        assert_eq!(
            unsafe {
                pdf_bitmap_deflate_v1(data.as_ptr(), data.len(), output.as_mut_ptr(), cap - 1)
            },
            0
        );
        assert_eq!(pdf_bitmap_deflate_bound_v1(MAX_BITMAP_BYTES + 1), 0);
    }

    fn assert_pixel_encoding(input: &[u8], stride: usize, format: u32, expected: &[u8]) {
        let cap = pdf_bitmap_deflate_bound_v1(2 * 2 * 3);
        let mut output = vec![0; cap];
        let mut digest = [0; 32];
        let mut channels = 0;
        let size = unsafe {
            pdf_bitmap_encode_pixels_v1(
                input.as_ptr(),
                input.len(),
                2,
                2,
                stride,
                format,
                output.as_mut_ptr(),
                cap,
                digest.as_mut_ptr(),
                &mut channels,
            )
        };
        assert_ne!(size, 0);
        assert_eq!(channels as usize, expected.len() / 4);
        assert_eq!(digest[..], Sha256::digest(expected)[..]);

        let old_cap = pdf_bitmap_deflate_bound_v1(expected.len());
        let mut old_output = vec![0; old_cap];
        let old_size = unsafe {
            pdf_bitmap_deflate_v1(
                expected.as_ptr(),
                expected.len(),
                old_output.as_mut_ptr(),
                old_cap,
            )
        };
        assert_eq!(output[..size], old_output[..old_size]);
    }

    #[test]
    fn encodes_gray_rows_without_padding() {
        let expected = [0, 12, 45, 255];
        assert_pixel_encoding(&expected, 2, 1, &expected);
        assert_pixel_encoding(&[0, 12, 200, 201, 45, 255, 202, 203], 4, 1, &expected);
    }

    #[test]
    fn encodes_bgr_pixels_and_retains_a_single_colored_pixel() {
        let expected = [0, 12, 45, 255];
        let bgr = [0, 0, 0, 12, 12, 12, 200, 45, 45, 45, 255, 255, 255];
        assert_pixel_encoding(&bgr, 7, 2, &expected);

        let mut bgrx = [
            0, 0, 0, 19, 12, 12, 12, 0, 200, 45, 45, 45, 59, 255, 255, 255, 1,
        ];
        for format in [3, 4] {
            assert_pixel_encoding(&bgrx, 9, format, &expected);
        }
        bgrx[13] = 254;
        let colored = [0, 0, 0, 12, 12, 12, 45, 45, 45, 255, 255, 254];
        for format in [3, 4] {
            assert_pixel_encoding(&bgrx, 9, format, &colored);
        }
    }

    #[test]
    fn pixel_encoding_rejects_invalid_spans_without_writing_results() {
        let input = [255; 8];
        let cap = pdf_bitmap_deflate_bound_v1(2 * 2 * 3);
        let mut output = vec![187; cap];
        let mut digest = [188; 32];
        let mut channels = 189;
        for (len, width, height, stride, format, capacity) in [
            (8, 0, 2, 2, 1, cap),
            (8, usize::MAX, 2, 2, 1, cap),
            (8, 40_000_001, 1, 2, 1, cap),
            (8, 2, 2, usize::MAX, 1, cap),
            (8, 2, 2, 1, 1, cap),
            (5, 2, 2, 4, 1, cap),
            (8, 2, 2, 4, 5, cap),
            (8, 2, 2, 4, 1, cap - 1),
        ] {
            assert_eq!(
                unsafe {
                    pdf_bitmap_encode_pixels_v1(
                        input.as_ptr(),
                        len,
                        width,
                        height,
                        stride,
                        format,
                        output.as_mut_ptr(),
                        capacity,
                        digest.as_mut_ptr(),
                        &mut channels,
                    )
                },
                0
            );
        }
        assert_eq!(output, vec![187; cap]);
        assert_eq!(digest, [188; 32]);
        assert_eq!(channels, 189);
    }
}
