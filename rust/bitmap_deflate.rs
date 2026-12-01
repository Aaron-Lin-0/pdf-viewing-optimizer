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
    let (encoded, status) = compress_slice(output, input, DeflateConfig::new(6));
    if status == ReturnCode::Ok {
        encoded.len()
    } else {
        0
    }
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
}
