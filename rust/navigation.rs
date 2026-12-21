use sha2::{Digest, Sha256};
use std::io::Write;

#[cfg(feature = "flpdf-pack")]
mod bitmap_deflate;
mod exact_ink;
#[cfg(feature = "flpdf-pack")]
mod flat_index;
mod pdf_tokens;
mod probe_worker;
#[cfg(feature = "flpdf-pack")]
mod snapshot_objects;

pub use probe_worker::{serve_probe, Probe};

const MAX_INPUT_BYTES: usize = 1 << 20;
const DIGEST_BYTES: usize = 32;

// Parse the bounded subset of Decimal text accepted by the pilot. Checked
// arithmetic declines numbers outside the native range. No binary float is used.
fn decimal_ratio(text: &str) -> Option<(i128, i128)> {
    let (negative, text) = match text.as_bytes().first()? {
        b'-' => (true, &text[1..]),
        b'+' => (false, &text[1..]),
        _ => (false, text),
    };
    let (mantissa, exponent) = match text.split_once(['e', 'E']) {
        Some((mantissa, exponent)) => (mantissa, exponent.parse::<i32>().ok()?),
        None => (text, 0),
    };
    let mut coefficient = 0_i128;
    let mut fraction = 0_i32;
    let mut has_digit = false;
    let mut after_point = false;
    for byte in mantissa.bytes() {
        match byte {
            b'.' if !after_point => after_point = true,
            b'0'..=b'9' => {
                coefficient = coefficient
                    .checked_mul(10)?
                    .checked_add(i128::from(byte - b'0'))?;
                fraction += i32::from(after_point);
                has_digit = true;
            }
            _ => return None,
        }
    }
    if !has_digit {
        return None;
    }
    if coefficient == 0 {
        return Some((0, 1));
    }
    let scale = exponent.checked_sub(fraction)?;
    let (numerator, denominator) = if scale >= 0 {
        (
            coefficient.checked_mul(10_i128.checked_pow(scale as u32)?)?,
            1,
        )
    } else {
        let denominator = 10_i128.checked_pow(scale.unsigned_abs())?;
        let mut a = coefficient;
        let mut b = denominator;
        while b != 0 {
            (a, b) = (b, a % b);
        }
        (coefficient / a, denominator / a)
    };
    Some((if negative { -numerator } else { numerator }, denominator))
}

fn array_digest(input: &[u8]) -> Option<[u8; DIGEST_BYTES]> {
    let text = std::str::from_utf8(input).ok()?;
    // Match Python's repr(('array', tuple(('number', ratio) ...))).
    let mut repr = b"('array', (".to_vec();
    let mut count = 0;
    for number in text.split_ascii_whitespace() {
        let (numerator, denominator) = decimal_ratio(number)?;
        if count > 0 {
            repr.extend_from_slice(b", ");
        }
        write!(repr, "('number', ({numerator}, {denominator}))").ok()?;
        count += 1;
    }
    if count == 1 {
        repr.push(b',');
    }
    repr.extend_from_slice(b"))");
    Some(Sha256::digest(repr).into())
}

/// Hash a whitespace-separated sequence of exact decimal numbers.
///
/// # Safety
/// `input` must be readable for `len` bytes and `output` writable for 32 bytes.
/// The regions must not overlap and must stay valid for the duration of the call.
#[no_mangle]
pub unsafe extern "C" fn pdf_nav_array_digest_v1(
    input: *const u8,
    len: usize,
    output: *mut u8,
) -> i32 {
    if input.is_null() || output.is_null() || len > MAX_INPUT_BYTES {
        return 0;
    }
    let input = unsafe { std::slice::from_raw_parts(input, len) };
    let Some(digest) = array_digest(input) else {
        return 0;
    };
    unsafe { std::ptr::copy_nonoverlapping(digest.as_ptr(), output, DIGEST_BYTES) };
    1
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ratios_are_exact_and_reduced() {
        for (text, expected) in [
            ("+12.500", (25, 2)),
            ("-.0125e2", (-5, 4)),
            ("03E+4", (30_000, 1)),
            ("-0.000", (0, 1)),
            (
                "1.00000000000000000001",
                (100_000_000_000_000_000_001, 100_000_000_000_000_000_000),
            ),
        ] {
            assert_eq!(decimal_ratio(text), Some(expected));
        }
    }

    #[test]
    fn refuses_values_outside_the_supported_grammar_or_range() {
        for input in ["+", "1.2.3", "1e", "1e-39", "1e999999999999", "NaN", "inf"] {
            assert_eq!(array_digest(input.as_bytes()), None);
        }
    }

    #[test]
    fn tuple_punctuation_and_order_match_python() {
        for (input, repr) in [
            ("", "('array', ())"),
            ("2", "('array', (('number', (2, 1)),))"),
            (
                "2 1.25",
                "('array', (('number', (2, 1)), ('number', (5, 4))))",
            ),
        ] {
            assert_eq!(
                array_digest(input.as_bytes()),
                Some(Sha256::digest(repr).into())
            );
        }
        assert_ne!(array_digest(b"1 2"), array_digest(b"2 1"));
    }
}
