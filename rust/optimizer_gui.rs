#![cfg_attr(windows, windows_subsystem = "windows")]

mod launcher;

fn main() -> std::process::ExitCode {
    launcher::launch_optimizer(true)
}
