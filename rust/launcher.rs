use pdf_navigation_pilot::{serve_probe, Probe};
use std::env;
use std::ffi::OsString;
use std::fs;
use std::io::{self, BufReader, BufWriter};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};

const HELP: &str = "pdf-rust-probe <navigation|tokens|gui> [INPUT.pdf] [options]\n\
    Runs the read-only Rust research probe with the checkout's Python PDF reader.\n\
    navigation  Compare full navigation fingerprints and report benchmark samples.\n\
    tokens      Compare batched name and literal-string decoding with pypdf.\n\
    gui         Choose a PDF and run either probe from a window.\n\
    PDF_PYTHON selects the Python interpreter.";

fn python_path(root: &Path, executable: &Path) -> io::Result<PathBuf> {
    if let Some(python) = env::var_os("PDF_PYTHON") {
        return Ok(python.into());
    }
    let sidecar = executable.with_extension("python-path");
    match fs::read_to_string(&sidecar) {
        Ok(path) if !path.trim().is_empty() => return Ok(executable.with_file_name(path.trim())),
        Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
        _ => {}
    }
    let relative = if cfg!(windows) {
        ".venv/Scripts/python.exe"
    } else {
        ".venv/bin/python"
    };
    let local = root.join(relative);
    Ok(if local.is_file() {
        local
    } else {
        "python".into()
    })
}

fn run_python(
    script: &str,
    args: &[OsString],
    gui: bool,
    optimizer: bool,
) -> Result<ExitCode, Box<dyn std::error::Error>> {
    let executable = env::current_exe()?;
    let cwd = env::current_dir()?;
    let root = executable
        .ancestors()
        .skip(1)
        .chain(cwd.ancestors())
        .find(|directory| directory.join(script).is_file())
        .ok_or("Keep the executable in the pdf-viewing-optimizer checkout.")?;
    let python = python_path(root, &executable)?;
    let mut command = Command::new(&python);
    command.arg(root.join(script));
    if optimizer {
        let library = executable.with_file_name(format!(
            "{}pdf_navigation_pilot{}",
            env::consts::DLL_PREFIX,
            env::consts::DLL_SUFFIX
        ));
        if !library.is_file() {
            return Err(format!(
                "Rebuild the Rust optimizer. Its library is missing at {}.",
                library.display()
            )
            .into());
        }
        command.env("PDF_RUST_BACKEND", &library);
        if cfg!(feature = "flpdf-pack") {
            let packer =
                executable.with_file_name(format!("pdf-rust-packer{}", env::consts::EXE_SUFFIX));
            if !packer.is_file() {
                return Err(format!(
                    "Rebuild the Rust optimizer. Its packer is missing at {}.",
                    packer.display()
                )
                .into());
            }
            command.env("PDF_RUST_PACKER", packer);
            command.env("PDF_RUST_BITMAP_DEFLATE", library);
        }
        if !gui {
            command.args(["--viewing-copy", "--viewing-profile", "quick"]);
        }
        command.args(args);
    } else {
        command.args(args).arg("--executable").arg(executable);
    }
    let status = if gui {
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        }
        let result = command.env("PYTHONIOENCODING", "utf-8").output().map_err(|error| {
            format!("Could not start {}. Set PDF_PYTHON to a working project interpreter with Tkinter.\n\n{error}", python.display())
        })?;
        if !result.status.success() {
            let diagnostic = String::from_utf8_lossy(&result.stderr);
            return Err(format!(
                "Could not open the Rust PDF application with {}.\n\n{}",
                python.display(),
                diagnostic.trim()
            )
            .into());
        }
        result.status
    } else {
        command.status()?
    };
    Ok(ExitCode::from(
        status
            .code()
            .and_then(|code| u8::try_from(code).ok())
            .unwrap_or(1),
    ))
}

#[cfg(windows)]
fn show_error(title: &str, message: &str) {
    #[link(name = "user32")]
    extern "system" {
        fn MessageBoxW(
            window: *mut std::ffi::c_void,
            text: *const u16,
            title: *const u16,
            flags: u32,
        ) -> i32;
    }
    let title: Vec<u16> = title.encode_utf16().chain(Some(0)).collect();
    let text: Vec<u16> = message.encode_utf16().chain(Some(0)).collect();
    unsafe { MessageBoxW(std::ptr::null_mut(), text.as_ptr(), title.as_ptr(), 0x10) };
}

#[cfg(not(windows))]
fn show_error(title: &str, message: &str) {
    eprintln!("{title}: {message}");
}

#[allow(dead_code)]
pub fn launch(gui_default: bool) -> ExitCode {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let operation = args.first().and_then(|value| value.to_str());
    let result = match operation {
        Some(mode @ ("--navigation-worker" | "--tokens-worker")) => {
            let probe = if mode == "--navigation-worker" {
                Probe::Navigation
            } else {
                Probe::Tokens
            };
            return match serve_probe(
                probe,
                BufReader::new(io::stdin().lock()),
                BufWriter::new(io::stdout().lock()),
            ) {
                Ok(()) => ExitCode::SUCCESS,
                Err(error) => {
                    eprintln!("Rust PDF probe: {error}");
                    ExitCode::FAILURE
                }
            };
        }
        Some("gui") => run_python("tools/rust_probe_gui.py", &args[1..], true, false),
        _ if gui_default => run_python("tools/rust_probe_gui.py", &args, true, false),
        None | Some("--help" | "-h") => {
            println!("{HELP}");
            return ExitCode::SUCCESS;
        }
        Some("navigation") => {
            run_python("tools/probe_rust_navigation.py", &args[1..], false, false)
        }
        Some("tokens") => run_python("tools/probe_rust_tokens.py", &args[1..], false, false),
        _ => Err(format!("Unknown probe command.\n{HELP}").into()),
    };
    match result {
        Ok(code) => code,
        Err(error) => {
            if gui_default {
                show_error("Rust PDF Probe", &error.to_string());
            } else {
                eprintln!("Rust PDF probe: {error}");
            }
            ExitCode::FAILURE
        }
    }
}

#[allow(dead_code)]
pub fn launch_optimizer(gui: bool) -> ExitCode {
    let args: Vec<_> = env::args_os().skip(1).collect();
    let script = if gui {
        "viewing_copy_gui.py"
    } else {
        "optimize_pdf.py"
    };
    match run_python(script, &args, gui, true) {
        Ok(code) => code,
        Err(error) => {
            if gui {
                show_error("PDF Viewing Optimizer (Rust)", &error.to_string());
            } else {
                eprintln!("PDF Viewing Optimizer (Rust): {error}");
            }
            ExitCode::FAILURE
        }
    }
}
