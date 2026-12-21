use crate::{DIGEST_BYTES, MAX_INPUT_BYTES};
use sha2::{Digest, Sha256};

const CALL_FIELDS: usize = 5;
const MAX_FORM_CALLS: usize = 16_384;
const RESOURCE_FIELDS: usize = 4;
const MAX_RESOURCE_USES: usize = 4096;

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

// Accept only complete, whitespace-separated path programs. Emit every resource
// use in order, including the implicit default color spaces of device colors.
// Strings, inline images, escaped names and unfamiliar operators need pypdf.
fn drawing_resources(data: &[u8], output: &mut [[u32; RESOURCE_FIELDS]]) -> Option<usize> {
    let space = |byte: &u8| matches!(byte, b' ' | b'\t' | b'\n' | b'\r');
    let mut cursor = Cursor { data, pos: 0 };
    let mut count = 0;
    let mut operands = 0;
    let mut name = None;
    while cursor.pos < data.len() {
        cursor.advance(space);
        let start = cursor.pos;
        match cursor.peek() {
            None => break,
            Some(b'+' | b'-' | b'.' | b'0'..=b'9') => {
                if name.is_some() || operands == 6 || cursor.number()?.len() > 32 {
                    return None;
                }
                operands += 1;
            }
            Some(b'/') => {
                if name.is_some() || operands != 0 {
                    return None;
                }
                cursor.pos += 1;
                let length = cursor
                    .advance(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-' | b'.'));
                if !(1..=127).contains(&length) {
                    return None;
                }
                name = Some((start, cursor.pos));
            }
            _ => {
                cursor.advance(|c| c.is_ascii_alphabetic() || *c == b'*');
                let op = &data[start..cursor.pos];
                let arity = match op {
                    b"gs" | b"Do" if name.is_some() => 0,
                    _ if name.is_some() => return None,
                    b"q" | b"Q" | b"h" | b"S" | b"s" | b"n" | b"f" | b"F" | b"f*" | b"B"
                    | b"B*" | b"b" | b"b*" | b"W" | b"W*" => 0,
                    b"w" | b"J" | b"j" | b"M" | b"i" | b"G" | b"g" => 1,
                    b"m" | b"l" => 2,
                    b"RG" | b"rg" => 3,
                    b"v" | b"y" | b"re" | b"K" | b"k" => 4,
                    b"c" | b"cm" => 6,
                    _ => return None,
                };
                if operands != arity {
                    return None;
                }
                if name.is_some() || matches!(op, b"G" | b"g" | b"RG" | b"rg" | b"K" | b"k") {
                    let (first, last) = name.take().unwrap_or((0, 0));
                    *output.get_mut(count)? = [first, last, start, cursor.pos].map(|v| v as u32);
                    count += 1;
                }
                operands = 0;
            }
        }
        if cursor.peek().is_some_and(|c| !space(&c)) {
            return None;
        }
    }
    (operands == 0 && name.is_none()).then_some(count)
}

/// Return the number of resource records, or -1 to parse the entire stream in Python.
/// Each record gives the start and exclusive end of the name and operator.
///
/// # Safety
/// The input must be readable for `len` bytes. The output must be disjoint,
/// aligned and writable for `capacity` records of four u32 fields.
#[no_mangle]
pub unsafe extern "C" fn pdf_bitmap_drawing_resources_v1(
    input: *const u8,
    len: usize,
    output: *mut [u32; RESOURCE_FIELDS],
    capacity: usize,
) -> i32 {
    if input.is_null() || output.is_null() || len > MAX_INPUT_BYTES || capacity > MAX_RESOURCE_USES
    {
        return -1;
    }
    let input = unsafe { std::slice::from_raw_parts(input, len) };
    let output = unsafe { std::slice::from_raw_parts_mut(output, capacity) };
    drawing_resources(input, output).map_or(-1, |count| count as i32)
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
    fn bitmap_scan_retains_resources_and_rejects_partial_programs() {
        let mut records = [[0; RESOURCE_FIELDS]; 3];
        let data = b"/GS gs\n0 0 1 RG 1 J 1 j 1. w -.5 2 m 3 4 l S\nq 1 0 0 1 0 0 cm /F_1 Do Q";
        assert_eq!(drawing_resources(data, &mut records), Some(3));
        let spans = records.map(|r| {
            let [a, b, c, d] = r.map(|n| n as usize);
            (&data[a..b], &data[c..d])
        });
        assert_eq!(spans[0], (&b"/GS"[..], &b"gs"[..]));
        assert_eq!(spans[1], (&b""[..], &b"RG"[..]));
        assert_eq!(spans[2], (&b"/F_1"[..], &b"Do"[..]));
        assert_eq!(drawing_resources(data, &mut records[..2]), None);
        assert_eq!(drawing_resources(b"1 2 m 3 4 l S", &mut records), Some(0));
        for body in [
            b"/GS gs /Missing".as_slice(),
            b"/GS gs BI",
            b"/A#20B Do",
            b"/GS 2 gs",
            b"q%comment\nQ",
            b"1 2m",
            b"1 2 m 3",
            b"/A Do (text) Tj",
            b"1e2 w",
            b"\x0b/Hidden Do",
            b"0 1 rg",
            b"/A /B gs",
            b"0.0.0 w",
            b"0 1 R",
        ] {
            assert_eq!(drawing_resources(body, &mut records), None, "{body:?}");
        }
    }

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
