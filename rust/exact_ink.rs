use crate::{DIGEST_BYTES, MAX_INPUT_BYTES};
use sha2::{Digest, Sha256};

const CALL_FIELDS: usize = 5;
const MAX_FORM_CALLS: usize = 16_384;

struct Cursor<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> Cursor<'a> {
    fn peek(&self) -> Option<u8> {
        self.data.get(self.pos).copied()
    }

    fn take(&mut self, literal: &[u8]) -> bool {
        if self.data[self.pos..].starts_with(literal) {
            self.pos += literal.len();
            return true;
        }
        false
    }

    fn advance(&mut self, predicate: fn(&u8) -> bool) -> usize {
        let start = self.pos;
        self.pos += self.data[self.pos..]
            .iter()
            .take_while(|byte| predicate(byte))
            .count();
        self.pos - start
    }

    fn number(&mut self) -> Option<&'a [u8]> {
        let start = self.pos;
        if matches!(self.peek(), Some(b'+' | b'-')) {
            self.pos += 1;
        }
        let mut digits = self.advance(u8::is_ascii_digit);
        if self.take(b".") {
            digits += self.advance(u8::is_ascii_digit);
        }
        (digits != 0).then(|| &self.data[start..self.pos])
    }

    fn point(&mut self) -> Option<&'a [u8]> {
        let start = self.pos;
        self.number()?;
        if !self.take(b" ") {
            return None;
        }
        self.number()?;
        Some(&self.data[start..self.pos])
    }
}

fn ink_digest(data: &[u8]) -> Option<[u8; DIGEST_BYTES]> {
    if data.is_empty() || data.len() > MAX_INPUT_BYTES {
        return None;
    }
    let mut cursor = Cursor { data, pos: 0 };
    let mut digest = Sha256::new();
    let mut body_grouped = None;
    while cursor.pos < data.len() {
        let width = cursor.number()?;
        if !cursor.take(b" w") {
            return None;
        }
        let grouped = cursor.take(b"\n");
        if (!grouped && !cursor.take(b" ")) || *body_grouped.get_or_insert(grouped) != grouped {
            return None;
        }
        loop {
            let start = cursor.point()?;
            if !cursor.take(b" m ") {
                return None;
            }
            let end = cursor.point()?;
            let suffix: &[u8] = if grouped { b" l\n" } else { b" l S\n" };
            if !cursor.take(suffix) {
                return None;
            }
            digest.update(width);
            digest.update(b"|");
            digest.update(start);
            digest.update(b"|");
            digest.update(end);
            digest.update(b"\n");
            if !grouped || cursor.take(b"S\n") {
                break;
            }
        }
    }
    Some(digest.finalize().into())
}

fn form_calls(data: &[u8], output: &mut [[u32; CALL_FIELDS]]) -> Option<usize> {
    let mut cursor = Cursor { data, pos: 0 };
    let mut count = 0;
    while cursor.pos < data.len() {
        let start = cursor.pos;
        if !cursor.take(b"q ") {
            return None;
        }
        for operand in 0..6 {
            if operand != 0 && !cursor.take(b" ") {
                return None;
            }
            cursor.number()?;
        }
        let matrix_end = cursor.pos;
        if !cursor.take(b" cm /") {
            return None;
        }
        let name_start = cursor.pos;
        if cursor.advance(u8::is_ascii_alphanumeric) == 0 {
            return None;
        }
        let name_end = cursor.pos;
        if !cursor.take(b" Do Q\n") {
            return None;
        }
        *output.get_mut(count)? =
            [start, matrix_end, name_start, name_end, cursor.pos].map(|offset| offset as u32);
        count += 1;
    }
    Some(count)
}

/// Return the exact ink-body digest. A return of zero delegates to Python.
///
/// # Safety
/// `input` must be readable for `len` bytes, and `output` writable for 32 bytes.
/// The regions must be disjoint and valid for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn pdf_ink_body_digest_v1(
    input: *const u8,
    len: usize,
    output: *mut u8,
) -> i32 {
    if input.is_null() || output.is_null() || len > MAX_INPUT_BYTES {
        return 0;
    }
    let input = unsafe { std::slice::from_raw_parts(input, len) };
    let Some(result) = ink_digest(input) else {
        return 0;
    };
    unsafe { std::ptr::copy_nonoverlapping(result.as_ptr(), output, DIGEST_BYTES) };
    1
}

/// Return contiguous Form call spans as start, matrix end, name start, name end and call end.
/// Zero delegates the entire stream to Python. Partial spans have no meaning on refusal.
///
/// # Safety
/// `input` must be readable for `len` bytes. `output` must be writable for `capacity`
/// aligned records of five `u32` values. The regions must stay valid and disjoint.
#[no_mangle]
pub unsafe extern "C" fn pdf_form_call_spans_v1(
    input: *const u8,
    len: usize,
    output: *mut [u32; CALL_FIELDS],
    capacity: usize,
) -> i32 {
    if input.is_null() || output.is_null() || len > MAX_INPUT_BYTES || capacity > MAX_FORM_CALLS {
        return 0;
    }
    let input = unsafe { std::slice::from_raw_parts(input, len) };
    let output = unsafe { std::slice::from_raw_parts_mut(output, capacity) };
    form_calls(input, output).map_or(0, |count| count as i32)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ink_digest_keeps_literal_numbers_and_segment_order() {
        let separate = b"+1. w -.0 2 m 3 4 l S\n+1. w 3 4 m 3 4 l S\n";
        let grouped = b"+1. w\n-.0 2 m 3 4 l\n3 4 m 3 4 l\nS\n";
        let expected: [u8; 32] = Sha256::digest(b"+1.|-.0 2|3 4\n+1.|3 4|3 4\n").into();
        assert_eq!(ink_digest(separate), Some(expected));
        assert_eq!(ink_digest(grouped), Some(expected));
        for body in [
            b". w 0 0 m 1 1 l S\n".as_slice(),
            b"1 w\nS\n",
            b"1 w 0 0 m 1 1 l S\nQ\n",
        ] {
            assert_eq!(ink_digest(body), None);
        }
    }

    #[test]
    fn form_calls_require_complete_grammar_and_preserve_matrices() {
        let input = b"q 1 0 0 1 0 0 cm /FFT0 Do Q\nq 1 0 0 1 -2.5 .7 cm /Z2 Do Q\n";
        let mut words = [[0; CALL_FIELDS]; 2];
        assert_eq!(form_calls(input, &mut words), Some(2));
        assert_eq!(form_calls(input, &mut words[..1]), None);
        let [start, matrix_end, name_start, name_end, end] = words[1].map(|index| index as usize);
        assert_eq!(&input[start + 2..matrix_end], b"1 0 0 1 -2.5 .7");
        assert_eq!(&input[name_start..name_end], b"Z2");
        assert_eq!(end, input.len());
        assert_eq!(
            form_calls(b"q 1 0 0 1 0 0 cm /A_B Do Q\n", &mut words),
            None
        );
    }
}
