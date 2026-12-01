const MAX_TOKEN_BYTES: usize = 16 * 1024;
pub(super) const MAX_BATCH_TOKENS: usize = 4096;

fn hex_digit(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    }
}

fn decode_name(input: &[u8], output: &mut [u8]) -> Option<usize> {
    output[0] = b'/';
    let mut written = 1;
    let mut input = input[1..].iter().copied();
    while let Some(byte) = input.next() {
        output[written] = match byte {
            b'#' => (hex_digit(input.next()?)? << 4) | hex_digit(input.next()?)?,
            0
            | b'\t'..=b'\r'
            | b' '
            | b'('
            | b')'
            | b'<'
            | b'>'
            | b'['
            | b']'
            | b'{'
            | b'}'
            | b'/'
            | b'%' => return None,
            _ => byte,
        };
        written += 1;
    }
    Some(written)
}

fn decode_literal(input: &[u8], output: &mut [u8]) -> Option<usize> {
    let mut depth = 1;
    let mut written = 0;
    let mut input = input[1..].iter().copied().peekable();
    while let Some(byte) = input.next() {
        let decoded = match byte {
            b'(' => {
                depth += 1;
                byte
            }
            b')' => {
                depth -= 1;
                if depth == 0 {
                    return input.next().is_none().then_some(written);
                }
                byte
            }
            b'\\' => match input.next()? {
                b'n' => b'\n',
                b'r' => b'\r',
                b't' => b'\t',
                b'b' => 8,
                b'f' => 12,
                escaped @ (b'(' | b')' | b'\\') => escaped,
                b'\r' | b'\n' => {
                    if matches!(input.peek(), Some(b'\r' | b'\n')) {
                        input.next();
                    }
                    continue;
                }
                first @ b'0'..=b'7' => {
                    let mut value = u16::from(first - b'0');
                    for _ in 0..2 {
                        let Some(digit) = input.next_if(|b| matches!(b, b'0'..=b'7')) else {
                            break;
                        };
                        value = value * 8 + u16::from(digit - b'0');
                    }
                    u8::try_from(value).ok()?
                }
                _ => return None,
            },
            _ => byte,
        };
        output[written] = decoded;
        written += 1;
    }
    None
}

fn decode_token(input: &[u8], output: &mut [u8]) -> Option<usize> {
    if input.len() > MAX_TOKEN_BYTES {
        return None;
    }
    match input.first()? {
        b'/' => decode_name(input, output),
        b'(' => decode_literal(input, output),
        _ => None,
    }
}

pub(super) fn decode_batch(
    input: &[u8],
    lengths: &[u32],
    output: &mut [u8],
    decoded: &mut [i32],
) -> bool {
    let total = lengths
        .iter()
        .try_fold(0usize, |sum, &length| sum.checked_add(length as usize));
    if total != Some(input.len()) {
        return false;
    }
    let mut offset = 0;
    for (&length, decoded_length) in lengths.iter().zip(decoded) {
        let end = offset + length as usize;
        *decoded_length = decode_token(&input[offset..end], &mut output[offset..end])
            .map_or(-1, |size| size as i32);
        offset = end;
    }
    true
}

/// Decode framed names and literal strings into byte payloads. Each result starts
/// at its input offset. A decoded length of -1 delegates that token to Python.
/// A return of 0 rejects the batch framing. Decoded bytes keep pypdf's text and
/// name character encoding decisions with the caller.
///
/// # Safety
/// All four buffers must stay valid and disjoint for the duration of the call.
/// `input` and `output` each span `len` bytes. `lengths` and `decoded` each
/// span `count` aligned elements. Output contents for declined tokens are unspecified.
#[no_mangle]
pub unsafe extern "C" fn pdf_decode_tokens_v1(
    input: *const u8,
    len: usize,
    lengths: *const u32,
    count: usize,
    output: *mut u8,
    decoded: *mut i32,
) -> i32 {
    if input.is_null()
        || lengths.is_null()
        || output.is_null()
        || decoded.is_null()
        || len > crate::MAX_INPUT_BYTES
        || count == 0
        || count > MAX_BATCH_TOKENS
    {
        return 0;
    }
    let input = unsafe { std::slice::from_raw_parts(input, len) };
    let lengths = unsafe { std::slice::from_raw_parts(lengths, count) };
    let output = unsafe { std::slice::from_raw_parts_mut(output, len) };
    let decoded = unsafe { std::slice::from_raw_parts_mut(decoded, count) };
    i32::from(decode_batch(input, lengths, output, decoded))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn batch_preserves_offsets_and_marks_partial_coverage() {
        let input = b"/A#20B(\\101\\(b\\)\\n)()(/x) /Bad#";
        let lengths = [6, 13, 2, 5, 5];
        let mut output = vec![0; input.len()];
        let mut decoded = [0; 5];
        assert!(decode_batch(input, &lengths, &mut output, &mut decoded));
        assert_eq!(decoded, [4, 5, 0, -1, -1]);
        assert_eq!(&output[..4], b"/A B");
        assert_eq!(&output[6..11], b"A(b)\n");
    }

    #[test]
    fn rejects_truncated_tokens_and_invalid_frames() {
        for token in [
            b"(unfinished".as_slice(),
            b"(\\777)",
            b"(x)tail",
            b"/broken#2",
            b"/two/names",
        ] {
            let mut output = vec![0; token.len()];
            assert_eq!(decode_token(token, &mut output), None);
        }
        let mut output = [0; 2];
        let mut decoded = [99];
        assert!(!decode_batch(b"/x", &[3], &mut output, &mut decoded));
        assert_eq!(decoded, [99]);
        assert_eq!(output, [0; 2]);
    }
}
