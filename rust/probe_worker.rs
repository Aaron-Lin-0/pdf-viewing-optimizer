use crate::{array_digest, pdf_tokens, MAX_INPUT_BYTES};
use std::io::{self, Read, Write};

#[derive(Clone, Copy)]
pub enum Probe {
    Navigation,
    Tokens,
}

fn framing_error() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "invalid Rust probe packet")
}

fn decode_tokens(request: &[u8]) -> io::Result<Vec<u8>> {
    let (count, body) = request.split_first_chunk::<4>().ok_or_else(framing_error)?;
    let count = u32::from_le_bytes(*count) as usize;
    if count == 0 || count > pdf_tokens::MAX_BATCH_TOKENS || body.len() < count * 4 {
        return Err(framing_error());
    }
    let (lengths, raw) = body.split_at(count * 4);
    let lengths: Vec<u32> = lengths
        .as_chunks::<4>()
        .0
        .iter()
        .copied()
        .map(u32::from_le_bytes)
        .collect();
    if raw.len() > MAX_INPUT_BYTES {
        return Err(framing_error());
    }
    let mut response = vec![0; count * 4 + raw.len()];
    let (sizes, decoded_bytes) = response.split_at_mut(count * 4);
    let mut decoded_sizes = vec![0; count];
    if !pdf_tokens::decode_batch(raw, &lengths, decoded_bytes, &mut decoded_sizes) {
        return Err(framing_error());
    }
    for (field, length) in sizes.as_chunks_mut::<4>().0.iter_mut().zip(decoded_sizes) {
        *field = length.to_le_bytes();
    }
    Ok(response)
}

pub fn serve_probe(probe: Probe, mut input: impl Read, mut output: impl Write) -> io::Result<()> {
    let limit = match probe {
        Probe::Navigation => MAX_INPUT_BYTES,
        Probe::Tokens => MAX_INPUT_BYTES + 4 * (pdf_tokens::MAX_BATCH_TOKENS + 1),
    };
    output.write_all(b"PNP1")?;
    output.flush()?;
    let mut request = Vec::new();
    let mut header = [0; 4];
    while input.read(&mut header[..1])? != 0 {
        input.read_exact(&mut header[1..])?;
        let length = u32::from_le_bytes(header) as usize;
        if length > limit {
            return Err(framing_error());
        }
        request.resize(length, 0);
        input.read_exact(&mut request)?;
        let response = match probe {
            Probe::Navigation => {
                array_digest(&request).map_or_else(Vec::new, |digest| digest.to_vec())
            }
            Probe::Tokens => decode_tokens(&request)?,
        };
        output.write_all(&(response.len() as u32).to_le_bytes())?;
        output.write_all(&response)?;
        output.flush()?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn persistent_navigation_worker_frames_results_and_refusals() {
        let mut output = Vec::new();
        serve_probe(
            Probe::Navigation,
            &b"\x03\0\0\x001 2\x01\0\0\x00x"[..],
            &mut output,
        )
        .unwrap();
        assert_eq!(&output[..8], b"PNP1\x20\0\0\0");
        assert_eq!(&output[8..40], &array_digest(b"1 2").unwrap());
        assert_eq!(&output[40..], &[0; 4]);
    }

    #[test]
    fn malformed_and_over_limit_frames_fail_closed() {
        for packet in [b"\x04\0\0\x00\x01".as_slice(), b"\xff\xff\xff\xff"] {
            assert!(serve_probe(Probe::Tokens, packet, &mut Vec::new()).is_err());
        }
        assert!(decode_tokens(b"\x01\0\0\0\x03\0\0\x00/x").is_err());
    }
}
