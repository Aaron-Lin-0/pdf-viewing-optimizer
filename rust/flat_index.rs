//! Bounded helpers for dense, generation-zero classic indexes.

const MAX_COUNT: usize = 500_000;
const MAX_BYTES: usize = 64 * 1024 * 1024;

fn decimal(data: &[u8], pos: &mut usize) -> Option<u64> {
    let start = *pos;
    let mut value = 0_u64;
    while matches!(data.get(*pos).copied(), Some(b'0'..=b'9')) {
        value = value
            .checked_mul(10)?
            .checked_add(u64::from(data[*pos] - b'0'))?;
        *pos += 1;
    }
    if *pos == start {
        None
    } else {
        Some(value)
    }
}

fn literal(data: &[u8], pos: &mut usize, expected: &[u8]) -> bool {
    if data
        .get(*pos..)
        .is_some_and(|tail| tail.starts_with(expected))
    {
        *pos += expected.len();
        true
    } else {
        false
    }
}

/// Compare every ordered qpdf offset with a dense classic index.
///
/// # Safety
/// Caller must supply readable, properly aligned buffers of the specified lengths.
#[no_mangle]
pub unsafe extern "C" fn pdf_bitmap_check_index_v1(
    data: *const u8,
    len: usize,
    offsets: *const u64,
    count: usize,
) -> i32 {
    if data.is_null() || offsets.is_null() || count == 0 || count > MAX_COUNT || len > MAX_BYTES {
        return -1;
    }
    let bytes = std::slice::from_raw_parts(data, len);
    let expected = std::slice::from_raw_parts(offsets, count);
    let mut pos = 0;
    for (index, &offset) in expected.iter().enumerate() {
        if offset == 0
            || decimal(bytes, &mut pos) != Some((index + 1) as u64)
            || !literal(bytes, &mut pos, b"/0: uncompressed; offset = ")
            || decimal(bytes, &mut pos) != Some(offset)
        {
            return -1;
        }
        if pos == bytes.len() {
            if index + 1 != count {
                return -1;
            }
        } else if !literal(bytes, &mut pos, b"\r\n") && !literal(bytes, &mut pos, b"\n") {
            return -1;
        }
    }
    if pos == bytes.len() {
        1
    } else {
        -1
    }
}

/// Format generation-zero rows for the private snapshot table.
///
/// # Safety
/// Caller supplies nonoverlapping aligned readable offsets and writable output buffers.
#[no_mangle]
pub unsafe extern "C" fn pdf_bitmap_index_rows_v1(
    offsets: *const u64,
    count: usize,
    out: *mut u8,
    capacity: usize,
) -> i32 {
    if offsets.is_null()
        || out.is_null()
        || count == 0
        || count > MAX_COUNT
        || capacity != count * 20
    {
        return -1;
    }
    let offsets = std::slice::from_raw_parts(offsets, count);
    // Validate all rows before writing so a decline does not leave partial output.
    if offsets
        .iter()
        .any(|&offset| offset == 0 || offset > 9_999_999_999)
    {
        return -1;
    }
    let output = std::slice::from_raw_parts_mut(out, capacity);
    for (row, &offset) in output.as_chunks_mut::<20>().0.iter_mut().zip(offsets) {
        let mut value = offset;
        for i in (0..10).rev() {
            row[i] = b'0' + (value % 10) as u8;
            value /= 10;
        }
        row[10..].copy_from_slice(b" 00000 n \n");
    }
    1
}

#[cfg(test)]
mod tests {
    use super::*;

    fn check(data: &[u8], offsets: &[u64]) -> i32 {
        unsafe {
            pdf_bitmap_check_index_v1(data.as_ptr(), data.len(), offsets.as_ptr(), offsets.len())
        }
    }

    #[test]
    fn checks_complete_ordered_index() {
        let offsets = [123, 456];
        assert_eq!(
            check(
                b"1/0: uncompressed; offset = 123\r\n2/0: uncompressed; offset = 456",
                &offsets
            ),
            1
        );
        assert_eq!(
            check(
                b"1/0: uncompressed; offset = 123\n2/0: uncompressed; offset = 456\n",
                &offsets
            ),
            1
        );
        for bad in [
            &b"1/0: uncompressed; offset = 123\n"[..],
            &b"2/0: uncompressed; offset = 456\n1/0: uncompressed; offset = 123"[..],
            &b"1/0: uncompressed; offset = 123\n2/1: uncompressed; offset = 456"[..],
            &b"1/0: uncompressed; offset = 123\n2/0: uncompressed; offset = 457"[..],
            &b"1/0: uncompressed; offset = 123\n2/0: uncompressed; offset = 456\n\n"[..],
            &b"1/0: uncompressed; offset = 18446744073709551616"[..],
        ] {
            assert_eq!(check(bad, &offsets), -1);
        }
        assert_eq!(check(b"1/0: uncompressed; offset = 0", &[0]), -1);
        assert_eq!(check(b"", &[]), -1);
        assert_eq!(
            unsafe { pdf_bitmap_check_index_v1(std::ptr::null(), 0, offsets.as_ptr(), 2) },
            -1
        );
        assert_eq!(
            unsafe { pdf_bitmap_check_index_v1(b"x".as_ptr(), MAX_BYTES + 1, offsets.as_ptr(), 2) },
            -1
        );
    }

    #[test]
    fn writes_rows_and_declines_invalid_inputs() {
        let offsets = [1, 9_999_999_999];
        let mut out = [0_u8; 40];
        assert_eq!(
            unsafe { pdf_bitmap_index_rows_v1(offsets.as_ptr(), 2, out.as_mut_ptr(), 40) },
            1
        );
        assert_eq!(&out, b"0000000001 00000 n \n9999999999 00000 n \n");
        for bad in [0, 10_000_000_000] {
            assert_eq!(
                unsafe { pdf_bitmap_index_rows_v1(&bad, 1, out.as_mut_ptr(), 20) },
                -1
            );
        }
        assert_eq!(
            unsafe { pdf_bitmap_index_rows_v1(offsets.as_ptr(), 2, out.as_mut_ptr(), 39) },
            -1
        );
        assert_eq!(
            unsafe {
                pdf_bitmap_index_rows_v1(offsets.as_ptr(), MAX_COUNT + 1, out.as_mut_ptr(), 0)
            },
            -1
        );
        assert_eq!(
            unsafe { pdf_bitmap_index_rows_v1(std::ptr::null(), 1, out.as_mut_ptr(), 20) },
            -1
        );
    }
}
