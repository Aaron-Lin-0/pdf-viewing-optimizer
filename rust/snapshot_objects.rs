const MAX_INPUT_BYTES: usize = 512 * 1024 * 1024;
const MAX_SYNTAX_BYTES: usize = 16 * 1024;
const MAX_TOKENS: usize = 256;
const MAX_NESTED_DEPTH: usize = 8;
// pypdf.filters.MAX_DECLARED_STREAM_LENGTH, also checked by the Python caller.
const MAX_STREAM_BYTES: usize = 75_000_000;

const NAME: u32 = 1;
const INTEGER: u32 = 2;
const REAL: u32 = 3;
const REFERENCE: u32 = 4;
const STRING: u32 = 5;
const TRUE: u32 = 6;
const FALSE: u32 = 7;
const OPEN_DICT: u32 = 8;
const CLOSE_DICT: u32 = 9;
const OPEN_ARRAY: u32 = 10;
const CLOSE_ARRAY: u32 = 11;
const STREAM: u32 = 12;

type Record = [u32; 3];

fn space(byte: &u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\r' | b'\n')
}

fn delimiter(byte: &u8) -> bool {
    space(byte) || matches!(byte, b'/' | b'<' | b'>' | b'(' | b')' | b'[' | b']')
}

struct Cursor<'a> {
    bytes: &'a [u8],
    pos: usize,
}

impl Cursor<'_> {
    fn remaining(&self) -> &[u8] {
        &self.bytes[self.pos..]
    }

    fn take(&mut self, prefix: &[u8]) -> bool {
        if self.remaining().starts_with(prefix) {
            self.pos += prefix.len();
            return true;
        }
        false
    }

    fn advance(&mut self, predicate: fn(&u8) -> bool) -> usize {
        let consumed = self
            .remaining()
            .iter()
            .take_while(|byte| predicate(byte))
            .count();
        self.pos += consumed;
        consumed
    }

    fn newline(&mut self) -> bool {
        self.take(b"\r\n") || self.take(b"\n")
    }

    fn endobj(&mut self) -> bool {
        self.advance(space) > 0
            && self.take(b"endobj")
            && self.remaining().first().is_some_and(space)
    }
}

#[derive(Default)]
struct ObjectEntries {
    annot: bool,
    flate: bool,
    length: Option<usize>,
}

struct Parser<'a, 'b> {
    cursor: Cursor<'a>,
    output: &'b mut [Record],
    count: usize,
    keys: [&'a [u8]; MAX_TOKENS / 2],
    key_count: usize,
    entries: ObjectEntries,
}

impl<'a> Parser<'a, '_> {
    fn emit(&mut self, record: Record) -> Option<()> {
        if self.count >= MAX_TOKENS {
            return None;
        }
        *self.output.get_mut(self.count)? = record;
        self.count += 1;
        Some(())
    }

    fn literal(&mut self) -> Option<(usize, usize)> {
        let start = self.cursor.pos;
        loop {
            let byte = *self.cursor.remaining().first()?;
            self.cursor.pos += 1;
            match byte {
                b')' => return Some((start, self.cursor.pos - 1)),
                b'\\' if matches!(self.cursor.remaining().first(), Some(b'\\' | b'(' | b')')) => {
                    self.cursor.pos += 1;
                }
                b' '..=b'~' if !matches!(byte, b'(' | b'\\') => (),
                _ => return None,
            }
        }
    }

    fn name(&mut self) -> Option<()> {
        let mut length = 0;
        while match self.cursor.remaining().first().copied() {
            Some(b'a'..=b'z' | b'A'..=b'Z' | b'0'..=b'9' | b'_' | b'.' | b'+' | b'-') => {
                self.cursor.pos += 1;
                true
            }
            // A hash has exactly one representation in this subset. Other escapes
            // could decode to a byte allowed directly and obscure duplicate keys.
            Some(b'#') => self.cursor.take(b"#23"),
            _ => false,
        } {
            length += 1;
            if length > 127 {
                return None;
            }
        }
        (length > 0).then_some(())
    }

    fn number(&mut self) -> Option<(u32, usize)> {
        let start = self.cursor.pos;
        let signed = self.cursor.take(b"+") || self.cursor.take(b"-");
        let whole = self.cursor.advance(u8::is_ascii_digit);
        let real = self.cursor.take(b".");
        let fraction = if real {
            self.cursor.advance(u8::is_ascii_digit)
        } else {
            0
        };
        let end = self.cursor.pos;
        if whole + fraction == 0 || end - start > 32 {
            return None;
        }
        if !real
            && !signed
            && whole <= 9
            && self.cursor.bytes[start] != b'0'
            && self.cursor.take(b" 0 R")
        {
            return Some((REFERENCE, end));
        }
        Some((if real { REAL } else { INTEGER }, end))
    }

    fn token(&mut self) -> Option<Record> {
        self.cursor.advance(space);
        let mut start = self.cursor.pos;
        let tag = match self.cursor.remaining().first().copied()? {
            b'/' => {
                self.cursor.pos += 1;
                self.name()?;
                NAME
            }
            b'(' => {
                self.cursor.pos += 1;
                let (literal_start, literal_end) = self.literal()?;
                start = literal_start;
                return self.finish(STRING, start, literal_end);
            }
            b'+' | b'-' | b'.' | b'0'..=b'9' => {
                let (tag, end) = self.number()?;
                return self.finish(tag, start, end);
            }
            b't' if self.cursor.take(b"true") => TRUE,
            b'f' if self.cursor.take(b"false") => FALSE,
            b'<' if self.cursor.take(b"<<") => OPEN_DICT,
            b'>' if self.cursor.take(b">>") => CLOSE_DICT,
            b'[' if self.cursor.take(b"[") => OPEN_ARRAY,
            b']' if self.cursor.take(b"]") => CLOSE_ARRAY,
            _ => return None,
        };
        self.finish(tag, start, self.cursor.pos)
    }

    fn finish(&mut self, tag: u32, start: usize, end: usize) -> Option<Record> {
        let tail = self.cursor.remaining();
        if tag != OPEN_ARRAY
            && !tail.first().is_some_and(delimiter)
            && !(tag == CLOSE_DICT && tail.starts_with(b"stream"))
        {
            return None;
        }
        let record = [tag, start as u32, end as u32];
        self.emit(record)?;
        Some(record)
    }

    fn value(&mut self, [tag, _, _]: Record, depth: usize) -> Option<()> {
        match tag {
            OPEN_DICT if depth <= MAX_NESTED_DEPTH => self.dictionary(depth),
            OPEN_ARRAY if depth <= MAX_NESTED_DEPTH => loop {
                let value = self.token()?;
                if value[0] == CLOSE_ARRAY {
                    return Some(());
                }
                self.value(value, depth + 1)?;
            },
            NAME | INTEGER | REAL | REFERENCE | STRING | TRUE | FALSE => Some(()),
            _ => None,
        }
    }

    fn dictionary(&mut self, depth: usize) -> Option<()> {
        let first_key = self.key_count;
        loop {
            let [tag, start, end] = self.token()?;
            if tag == CLOSE_DICT {
                self.key_count = first_key;
                return Some(());
            }
            if tag != NAME {
                return None;
            }
            let key = &self.cursor.bytes[start as usize..end as usize];
            if self.keys[first_key..self.key_count].contains(&key) {
                return None;
            }
            *self.keys.get_mut(self.key_count)? = key;
            self.key_count += 1;
            let value = self.token()?;
            if depth == 0 {
                self.top_level_entry(key, value);
            }
            self.value(value, depth + 1)?;
        }
    }

    fn top_level_entry(&mut self, key: &[u8], [tag, start, end]: Record) {
        let raw = &self.cursor.bytes[start as usize..end as usize];
        match key {
            b"/Type" => self.entries.annot = tag == NAME && raw == b"/Annot",
            b"/Filter" => self.entries.flate = tag == NAME && raw == b"/FlateDecode",
            b"/Length" if tag == INTEGER => {
                self.entries.length = std::str::from_utf8(raw)
                    .ok()
                    .and_then(|text| text.parse::<i64>().ok())
                    .and_then(|length| usize::try_from(length).ok())
                    .filter(|&length| length <= MAX_STREAM_BYTES);
            }
            _ => (),
        }
    }
}

fn snapshot_object(data: &[u8], number: u32, output: &mut [Record]) -> Option<usize> {
    let mut cursor = Cursor {
        bytes: &data[..data.len().min(MAX_SYNTAX_BYTES)],
        pos: 0,
    };
    if !matches!(cursor.remaining().first(), Some(b'1'..=b'9')) {
        return None;
    }
    let digits = cursor.advance(u8::is_ascii_digit);
    if digits > 10
        || std::str::from_utf8(&data[..digits])
            .ok()?
            .parse::<u32>()
            .ok()?
            != number
        || !cursor.take(b" 0 obj")
        || !cursor.newline()
        || !cursor.take(b"<<")
    {
        return None;
    }

    let mut parser = Parser {
        count: 0,
        keys: [&[]; MAX_TOKENS / 2],
        key_count: 0,
        entries: ObjectEntries::default(),
        output,
        cursor,
    };
    parser.emit([
        OPEN_DICT,
        (parser.cursor.pos - 2) as u32,
        parser.cursor.pos as u32,
    ])?;
    parser.dictionary(0)?;

    let dict_end = parser.cursor.pos;
    if parser.cursor.endobj() {
        return parser.entries.annot.then_some(parser.count);
    }
    parser.cursor.pos = dict_end;
    parser.cursor.advance(space);
    if !parser.entries.flate || !parser.cursor.take(b"stream") || !parser.cursor.newline() {
        return None;
    }

    let start = parser.cursor.pos;
    let end = start.checked_add(parser.entries.length?)?;
    let mut trailer = Cursor {
        bytes: data.get(end..data.len().min(end.saturating_add(MAX_SYNTAX_BYTES)))?,
        pos: 0,
    };
    if !trailer.newline() || !trailer.take(b"endstream") || !trailer.endobj() {
        return None;
    }
    *parser.output.get_mut(parser.count)? = [STREAM, start as u32, end as u32];
    Some(parser.count + 1)
}

/// Write byte spans as `(tag, start, end)` records, returning the number written.
/// Positions are relative to the indexed object start and `end` is exclusive.
/// A return of -1 delegates the object to the strict reader. Ignore partial records.
///
/// # Safety
/// `data` must be readable for `len` bytes. `out` must be writable for `capacity`
/// aligned records of three `u32` values. The regions must stay valid and disjoint.
#[no_mangle]
pub unsafe extern "C" fn pdf_bitmap_snapshot_object_v1(
    data: *const u8,
    len: usize,
    number: u32,
    out: *mut u32,
    capacity: usize,
) -> i32 {
    if data.is_null()
        || out.is_null()
        || len > MAX_INPUT_BYTES
        || capacity == 0
        || capacity > MAX_TOKENS + 1
    {
        return -1;
    }
    let data = unsafe { std::slice::from_raw_parts(data, len) };
    let out = unsafe { std::slice::from_raw_parts_mut(out.cast::<Record>(), capacity) };
    snapshot_object(data, number, out).map_or(-1, |count| count as i32)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scan(data: &[u8], number: u32, capacity: usize) -> (i32, [Record; MAX_TOKENS + 1]) {
        let mut records = [[0; 3]; MAX_TOKENS + 1];
        let count = unsafe {
            pdf_bitmap_snapshot_object_v1(
                data.as_ptr(),
                data.len(),
                number,
                records.as_mut_ptr().cast(),
                capacity,
            )
        };
        (count, records)
    }

    fn spans<'a>(data: &'a [u8], records: &[Record]) -> Vec<(u32, &'a [u8])> {
        records
            .iter()
            .map(|&[tag, start, end]| (tag, &data[start as usize..end as usize]))
            .collect()
    }

    #[test]
    fn annotation_spans_include_the_complete_dictionary() {
        let data = b"4294967295 0 obj\r\n<</Type/Annot/Subtype/Ink/A[42 0 R -8 +2. .125 true false (a\\(b\\)c\\\\)]/B<</A /N#23me>>>>\nendobj\n";
        let (count, records) = scan(data, u32::MAX, MAX_TOKENS + 1);
        let expected: &[(u32, &[u8])] = &[
            (OPEN_DICT, b"<<"),
            (NAME, b"/Type"),
            (NAME, b"/Annot"),
            (NAME, b"/Subtype"),
            (NAME, b"/Ink"),
            (NAME, b"/A"),
            (OPEN_ARRAY, b"["),
            (REFERENCE, b"42"),
            (INTEGER, b"-8"),
            (REAL, b"+2."),
            (REAL, b".125"),
            (TRUE, b"true"),
            (FALSE, b"false"),
            (STRING, b"a\\(b\\)c\\\\"),
            (CLOSE_ARRAY, b"]"),
            (NAME, b"/B"),
            (OPEN_DICT, b"<<"),
            (NAME, b"/A"),
            (NAME, b"/N#23me"),
            (CLOSE_DICT, b">>"),
            (CLOSE_DICT, b">>"),
        ];
        assert_eq!(count, expected.len() as i32);
        assert_eq!(spans(data, &records[..count as usize]), expected);
        assert_eq!(scan(data, 1, MAX_TOKENS + 1).0, -1);
        assert_eq!(scan(data, u32::MAX, (count - 1) as usize).0, -1);
    }

    #[test]
    fn streams_use_the_declared_payload_even_with_marker_bytes_inside_it() {
        let payload = b"\x00\nendstream\nendobj\n\xff";
        let mut data = format!(
            "8 0 obj\n<< /Resources << /Font << >> >> /DecodeParms [ << /Predictor 1 >> ] /Length +{} /Filter /FlateDecode >>stream\r\n",
            payload.len(),
        ).into_bytes();
        let start = data.len();
        data.extend_from_slice(payload);
        let end = data.len();
        data.extend_from_slice(b"\r\nendstream\t\r\nendobj\nold bytes");

        let (count, records) = scan(&data, 8, MAX_TOKENS + 1);
        assert!(count > 1);
        assert_eq!(
            records[count as usize - 1],
            [STREAM, start as u32, end as u32]
        );
        assert_eq!(
            spans(&data, &records[count as usize - 1..count as usize]),
            [(STREAM, payload.as_slice())]
        );
        assert_eq!(scan(&data[..end + 10], 8, MAX_TOKENS + 1).0, -1);
        assert_eq!(scan(&data, 8, (count - 1) as usize).0, -1);

        let empty = b"8 0 obj\n<</Filter/FlateDecode/Length 0>>\nstream\n\nendstream\nendobj\n";
        let (count, records) = scan(empty, 8, MAX_TOKENS + 1);
        assert_eq!(count, 7);
        assert_eq!(records[6][0], STREAM);
        assert_eq!(records[6][1], records[6][2]);
    }

    #[test]
    fn rejects_incomplete_or_unmatched_grammars() {
        let bodies: &[&[u8]] = &[
            b"<</Type /Annot /A 1 /A 2>>\nendobj\n",
            b"<</Type /Annot /A <</B#23 1 /B#23 2>>>>\nendobj\n",
            b"<</Type /Annot /A 1 /#41 2>>\nendobj\n",
            b"<</Type /Annot /A>>\nendobj\n",
            b"<</Type /Annot /A [1 >>\nendobj\n",
            b"<</Type /Annot /A [truefalse]>>\nendobj\n",
            b"<</Type /Annot /A [1.2.3]>>\nendobj\n",
            b"<</Type /Annot /A [1 1 R]>>\nendobj\n",
            b"<</Type /Annot /A (a\\n)>>\nendobj\n",
            b"<</Type /Annot /A ((a))>>\nendobj\n",
            b"<</Type /Annot /A <6162>>>\nendobj\n",
            b"<</Type /Annot /A null>>\nendobj\n",
            b"<</Type /Annot %comment\n >>\nendobj\n",
            b"<</Type /Annot>>\nendobject\n",
            b"<</Type /Annot>>\nendobj",
            b"<</Subtype /Ink /A <</Type /Annot>>>>\nendobj\n",
            b"<</Filter /FlateDecode /Length 6 0 R>>\nstream\n\nendstream\nendobj\n",
            b"<</Filter [/FlateDecode] /Length 0>>\nstream\n\nendstream\nendobj\n",
            b"<</Filter /FlateDecode /Length 0.0>>\nstream\n\nendstream\nendobj\n",
            b"<</Filter /FlateDecode /Length 0>>\nstream\nX\nendstream\nendobj\n",
            b"<</Filter /FlateDecode /Length 1>>\nstream\rX\nendstream\nendobj\n",
            b"<</Filter /FlateDecode /Length 1>>\nstream\nXendstream\nendobj\n",
            b"<</Filter /FlateDecode /Length 1>>\nstream\nX\nendstreamendobj\n",
        ];
        for body in bodies {
            let data = [b"1 0 obj\n".as_slice(), body].concat();
            assert_eq!(scan(&data, 1, MAX_TOKENS + 1).0, -1, "{body:?}");
        }
        for header in [
            b"01 0 obj\n".as_slice(),
            b"1 1 obj\n",
            b"1  0 obj\n",
            b"1 0 obj\r",
        ] {
            let data = [header, b"<</Type /Annot>>\nendobj\n"].concat();
            assert_eq!(scan(&data, 1, MAX_TOKENS + 1).0, -1);
        }
    }

    #[test]
    fn bounds_count_depth_and_dictionary_bytes() {
        for depth in [MAX_NESTED_DEPTH, MAX_NESTED_DEPTH + 1] {
            let data = format!(
                "1 0 obj\n<</Type/Annot/A {}0{}>>\nendobj\n",
                "[".repeat(depth),
                "]".repeat(depth)
            );
            assert_eq!(
                scan(data.as_bytes(), 1, MAX_TOKENS + 1).0 > 0,
                depth == MAX_NESTED_DEPTH
            );
        }
        for count in [MAX_TOKENS, MAX_TOKENS + 1] {
            let data = format!(
                "1 0 obj\n<</Type/Annot/A [{}]>>\nendobj\n",
                "0 ".repeat(count - 7)
            );
            let expected = if count == MAX_TOKENS {
                count as i32
            } else {
                -1
            };
            assert_eq!(scan(data.as_bytes(), 1, MAX_TOKENS + 1).0, expected);
        }
        let large = format!(
            "1 0 obj\n<</Type/Annot/A ({})>>\nendobj\n",
            "x".repeat(MAX_SYNTAX_BYTES)
        );
        assert_eq!(scan(large.as_bytes(), 1, MAX_TOKENS + 1).0, -1);
    }
}
