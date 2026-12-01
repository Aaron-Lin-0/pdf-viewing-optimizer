use flpdf::reader::PdfOpenOptions;
use flpdf::{DecodeLevel, ObjectHandle, ObjectStreamMode, Pdf, PdfWriter};
use std::env;
use std::fs::{File, OpenOptions};
use std::io::{BufReader, BufWriter};

fn has_signature(dict: &ObjectHandle) -> flpdf::Result<bool> {
    Ok(dict.try_get_key(b"/Type")?.try_is_name_and_equals(b"Sig")?
        || dict.try_get_key(b"/FT")?.try_is_name_and_equals(b"Sig")?
        || dict.try_has_key(b"/ByteRange")? && dict.try_has_key(b"/Contents")?)
}

fn pack() -> Result<(), Box<dyn std::error::Error>> {
    let mut args = env::args_os().skip(1);
    let source = args
        .next()
        .ok_or("usage: pdf-rust-packer INPUT.pdf OUTPUT.pdf")?;
    let output = args
        .next()
        .ok_or("usage: pdf-rust-packer INPUT.pdf OUTPUT.pdf")?;
    if args.next().is_some() {
        return Err("usage: pdf-rust-packer INPUT.pdf OUTPUT.pdf".into());
    }

    let options = PdfOpenOptions {
        repair: false,
        ..PdfOpenOptions::default()
    };
    let mut pdf = Pdf::open_with_options(BufReader::new(File::open(source)?), options)?;
    if pdf.is_encrypted() || pdf.any_warnings() || !pdf.signatures()?.is_empty() {
        return Err("source is protected or has parser warnings".into());
    }
    let root = pdf.root_handle()?;
    let form = root.try_get_key(b"/AcroForm")?;
    if root.try_has_key(b"/Perms")? || form.try_is_dictionary()? && form.try_has_key(b"/XFA")? {
        return Err("permissions dictionaries and XFA forms are unsupported".into());
    }
    for object in pdf.get_all_objects()? {
        if object.type_name()? == "stream" {
            let dict = object.try_get_stream_dict()?;
            if has_signature(&dict)? {
                return Err("source contains a signature stream".into());
            }
            // flpdf 0.10 can label an empty stream FlateDecode without a zlib payload.
            if dict.try_get_key(b"/Length")?.as_integer() == Some(0) {
                object.set_filter_on_write(false)?;
            }
        } else if object.try_is_dictionary()? && has_signature(&object)? {
            return Err("source contains a signature object".into());
        }
    }
    if pdf.any_warnings() {
        return Err("resolving source objects emitted warnings".into());
    }

    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(output)?;
    {
        let mut writer = PdfWriter::new(&mut pdf);
        writer.set_compress_streams(true);
        writer.set_decode_level(DecodeLevel::None);
        writer.set_compression_level(9);
        writer.set_object_stream_mode(ObjectStreamMode::Generate);
        writer.set_preserve_unreferenced_objects(true);
        writer.set_output_writer(BufWriter::new(file))?;
        writer.write()?;
    }
    if pdf.any_warnings() {
        return Err("packing emitted warnings".into());
    }
    Ok(())
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    pack()
}
