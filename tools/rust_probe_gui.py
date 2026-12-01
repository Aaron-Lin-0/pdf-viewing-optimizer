"""Windows picker and results for the read-only Rust PDF probes."""

import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
import tkinter as tk
from tkinter import filedialog, font, ttk


SCRIPTS = Path(__file__).resolve().parent
NAVIGATION = 'Navigation benchmark'
TOKENS = 'Token decoding check'
HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def command_for(executable, source, mode, repeats, classic):
    source = Path(source.strip().strip('"')).expanduser()
    if source.suffix.lower() != '.pdf' or not source.is_file():
        raise ValueError('Choose an existing PDF file.')
    script = 'probe_rust_navigation.py' if mode == NAVIGATION else 'probe_rust_tokens.py'
    command = [sys.executable, str(SCRIPTS / script), str(source.absolute()), '--executable', str(executable)]
    if mode == NAVIGATION:
        try:
            count = int(repeats)
        except ValueError:
            count = 0
        if count < 1:
            raise ValueError('Enter a positive number of repeats.')
        command.extend(('--repeats', str(count)))
        if classic:
            command.append('--classic-incremental')
    return command


def result_rows(mode, report):
    if mode == NAVIGATION:
        medians = report['median_fingerprint_seconds']
        samples = report['samples']
        return (
            ('Median fingerprint time', f"{medians['python']:.4f} s", f"{medians['rust']:.4f} s"),
            ('Rounds', len(samples['python']), len(samples['rust'])),
            ('Native arrays per round', '—', f"{samples['rust'][0]['arrays']:,}"),
            ('Worker startup', '—', f"{report['worker_startup_seconds'] * 1000:.1f} ms"),
        ), 'Navigation fingerprints match across all rounds.'
    counts = report['tokens']
    return tuple(
        (label, f"{counts[kind]['matched']:,}", f"{counts[kind]['python_only']:,}")
        for kind, label in (('name', 'PDF names'), ('literal', 'Literal strings'))
    ), f"Checked {report['pages']:,} PDF pages. Supported token payloads match."


def stop_owned(process):
    if os.name == 'nt' and process.poll() is None:
        taskkill = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'taskkill.exe'
        with suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run([str(taskkill), '/PID', str(process.pid), '/T', '/F'], timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDDEN)
    if process.poll() is None:
        with suppress(OSError):
            process.terminate()


class ProbeWindow:
    def __init__(self, root, executable, initial_pdf=''):
        self.root = root
        self.executable = executable
        self.process = None
        self.cancelled = self.closing = False
        self.events = Queue()
        self.report = None
        self.source = tk.StringVar(value=initial_pdf)
        self.mode = tk.StringVar(value=NAVIGATION)
        self.repeats = tk.StringVar(value='3')
        self.classic = tk.BooleanVar()
        self.status = tk.StringVar()

        root.title('Rust PDF Probe')
        root.geometry('656x442')
        root.minsize(540, 390)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<Control-o>', lambda _event: self.browse_button.invoke())
        root.bind('<Alt-r>', lambda _event: self.run_button.invoke())
        self.heading = font.nametofont('TkHeadingFont').copy()
        self.heading.configure(size=16, weight='bold')
        frame = ttk.Frame(root, padding=16)
        frame.grid(sticky='nsew')
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(6, weight=1)

        ttk.Label(frame, text='Rust PDF Probe', font=self.heading).grid(row=0, column=0, columnspan=3, sticky='w')
        ttk.Label(frame, text='Read-only navigation and token checks').grid(row=1, column=0, columnspan=3,
                                                                           sticky='w', pady=(3, 15))
        ttk.Label(frame, text='PDF file').grid(row=2, column=0, sticky='w', padx=(0, 12))
        self.path_entry = ttk.Entry(frame, textvariable=self.source)
        self.path_entry.grid(row=2, column=1, sticky='ew')
        self.browse_button = ttk.Button(frame, text='Browse…', command=self.browse)
        self.browse_button.grid(row=2, column=2, padx=(8, 0), sticky='ew')

        ttk.Label(frame, text='Check').grid(row=3, column=0, sticky='w', pady=(9, 0))
        self.mode_box = ttk.Combobox(frame, textvariable=self.mode, values=(NAVIGATION, TOKENS), state='readonly')
        self.mode_box.grid(row=3, column=1, columnspan=2, sticky='ew', pady=(9, 0))
        self.nav_options = ttk.Frame(frame)
        self.nav_options.grid(row=4, column=1, columnspan=2, sticky='ew', pady=(8, 0))
        ttk.Label(self.nav_options, text='Repeats').grid(row=0, column=0, sticky='w')
        self.repeats_box = ttk.Spinbox(self.nav_options, from_=1, to=99, width=5, textvariable=self.repeats)
        self.repeats_box.grid(row=0, column=1, padx=(6, 12))
        self.classic_box = ttk.Checkbutton(self.nav_options, text='Classic incremental PDF', variable=self.classic)
        self.classic_box.grid(row=0, column=2, sticky='w')

        actions = ttk.Frame(frame)
        actions.grid(row=5, column=0, columnspan=3, sticky='ew', pady=(13, 11))
        actions.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(actions, textvariable=self.status, wraplength=390, justify='left')
        self.status_label.grid(row=0, column=0, sticky='ew', padx=(0, 8))
        self.run_button = ttk.Button(actions, text='Run check', command=self.run)
        self.run_button.grid(row=0, column=1, padx=(0, 6), sticky='ne')
        self.cancel_button = ttk.Button(actions, text='Cancel', command=self.cancel)
        self.cancel_button.grid(row=0, column=2, sticky='ne')

        self.table = ttk.Treeview(frame, columns=('metric', 'first', 'second'), show='headings', height=4, selectmode='browse')
        self.table.grid(row=6, column=0, columnspan=3, sticky='nsew')
        self.table.column('metric', width=235, minwidth=150)
        for column in ('first', 'second'):
            self.table.column(column, width=135, minwidth=100, anchor='e')
        self.copy_button = ttk.Button(frame, text='Copy JSON report', command=self.copy_report)
        self.copy_button.grid(row=7, column=0, columnspan=3, sticky='e', pady=(10, 0))
        root.bind('<Configure>', self.resize)
        for variable in (self.source, self.mode, self.repeats, self.classic):
            variable.trace_add('write', self.inputs_changed)
        self.inputs_changed()
        self.path_entry.focus_set()

    def resize(self, event):
        if event.widget is self.root:
            self.status_label.configure(wraplength=max(220, event.width - 225))

    def set_controls(self):
        busy = self.process is not None
        for control in (self.path_entry, self.browse_button, self.mode_box, self.repeats_box, self.classic_box):
            control.state(('disabled',) if busy else ('!disabled',))
        self.run_button.state(('!disabled',) if not busy and self.source.get().strip() else ('disabled',))
        self.cancel_button.state(('!disabled',) if busy and not self.cancelled else ('disabled',))
        self.copy_button.state(('!disabled',) if not busy and self.report else ('disabled',))

    def inputs_changed(self, *_):
        navigation = self.mode.get() == NAVIGATION
        if navigation:
            self.nav_options.grid()
        else:
            self.nav_options.grid_remove()
        self.report = None
        self.table.delete(*self.table.get_children())
        labels = ('Metric', 'Python', 'Rust EXE') if navigation else ('Token', 'Matched in Rust', 'Python only')
        for column, label in zip(self.table['columns'], labels):
            self.table.heading(column, text=label, anchor='w' if column == 'metric' else 'e')
        self.status.set('Ready to run.' if self.source.get().strip() else 'Choose a PDF to start.')
        self.set_controls()

    def browse(self):
        selected = filedialog.askopenfilename(parent=self.root, title='Choose a PDF', filetypes=(('PDF files', '*.pdf'),))
        if selected:
            self.source.set(selected)
            self.run_button.focus_set()

    def run(self):
        if self.process is not None:
            return
        self.report = None
        self.table.delete(*self.table.get_children())
        self.cancelled = False
        try:
            command = command_for(self.executable, self.source.get(), self.mode.get(), self.repeats.get(), self.classic.get())
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                            encoding='utf-8', errors='replace', creationflags=HIDDEN,
                                            env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            self.set_controls()
            return
        self.status.set('Running navigation benchmark…' if self.mode.get() == NAVIGATION else 'Checking token decoding…')
        self.set_controls()
        Thread(target=self.collect, args=(self.process,), daemon=True).start()
        self.root.after(75, self.poll)

    def collect(self, process):
        try:
            output, errors = process.communicate()
        except OSError as error:
            stop_owned(process)
            self.events.put((1, '', str(error)))
        else:
            self.events.put((process.returncode, output, errors))

    def poll(self):
        try:
            code, output, errors = self.events.get_nowait()
        except Empty:
            self.root.after(75, self.poll)
            return
        self.process = None
        if self.closing:
            self.root.destroy()
            return
        if self.cancelled:
            self.status.set('Check cancelled.')
        elif code:
            lines = errors.strip().splitlines()
            self.status.set(lines[-1] if lines else f'The probe exited with status {code}.')
        else:
            try:
                report = json.loads(output)
                rows, message = result_rows(self.mode.get(), report)
            except (ValueError, TypeError, KeyError, IndexError):
                self.status.set('The probe returned an unreadable report.')
            else:
                for row in rows:
                    self.table.insert('', 'end', values=row)
                self.report = report
                self.status.set(message)
        self.set_controls()

    def cancel(self):
        if self.process is None or self.cancelled:
            return
        self.cancelled = True
        self.status.set('Cancelling the check…')
        self.set_controls()
        Thread(target=stop_owned, args=(self.process,), daemon=True).start()

    def close(self):
        if self.process is None:
            self.root.destroy()
        else:
            self.closing = True
            self.cancel()

    def copy_report(self):
        if self.report is not None:
            self.root.clipboard_clear()
            self.root.clipboard_append(json.dumps(self.report, indent=2))
            self.status.set('JSON report copied.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf', nargs='?', default='')
    parser.add_argument('--executable', required=True, type=Path)
    args = parser.parse_args()
    root = tk.Tk()
    ProbeWindow(root, args.executable.resolve(strict=True), args.pdf)
    root.mainloop()


if __name__ == '__main__':
    main()
