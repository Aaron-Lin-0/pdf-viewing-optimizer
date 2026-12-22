import json
import os
import subprocess
from datetime import date
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from dataclasses import replace

from pypdf import PdfWriter
from viewing_copy_gui import collect_pdf_paths,progress_text

from batch_workflow import (BatchController, Job, JobAlreadyRunning, JobBudgetExceeded, JobTimeout,
                            OPTIMIZER_LABELS,
                            _claim_job, _process_alive, _release_claim, _save_job, confirmation_text,
                            dependency_diagnostics, dependency_report, filehash, plan_batch,
                            resource_summary, run_optimizer, validate_result)


def make_pdf(path, encrypted=False):
    writer = PdfWriter()
    writer.add_blank_page(width=60, height=60)
    if encrypted:
        writer.encrypt("secret")
    writer.write(path)


def make_preview_pdf(path):
    from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject

    def numbers(*values):
        return ArrayObject([NumberObject(value) for value in values])

    with PdfWriter() as writer:
        page = writer.add_blank_page(440, 210)
        page.cropbox.lower_left = (20, 15)
        page.cropbox.upper_right = (420, 195)
        page.rotate(90)
        annotation = DictionaryObject({
            NameObject('/Type'): NameObject('/Annot'),
            NameObject('/Subtype'): NameObject('/Ink'),
            NameObject('/F'): NumberObject(4),
            NameObject('/Rect'): numbers(212, 99, 228, 111),
            NameObject('/InkList'): ArrayObject([numbers(217, 103, 220, 107, 224, 103)]),
            NameObject('/C'): numbers(1, 0, 0),
        })
        page[NameObject('/Annots')] = ArrayObject([writer._add_object(annotation)])
        detail = DecodedStreamObject()
        detail.set_data(b'0 g 223 107 .35 .35 re f 217 101 7 .4 re f')
        page[NameObject('/Contents')] = writer._add_object(detail)
        writer.add_blank_page(100, 65)
        writer.write(path)


class BitmapPreviewTests(unittest.TestCase):
    def test_preview_matches_the_study_raster_at_both_scales_with_rotated_ink(self):
        from contextlib import ExitStack
        from io import BytesIO
        from PIL import Image, ImageChops
        from pypdf import PdfReader
        from bitmap_preview import PREVIEW_DETAIL_SIZE, bitmap_preview
        from bitmap_study import optimize_bitmap

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source = Path(folder) / 'rotated ink.pdf'
            output = Path(folder) / 'rotated ink.study.pdf'
            make_preview_pdf(source)
            source_hash = filehash(source)
            first = bitmap_preview(source, 1, 'letter', 300, False)
            second = bitmap_preview(source, 1, 'letter', 450, False)
            total, paper, box, images = first
            self.assertEqual(total, 2)
            self.assertEqual(first[:3], second[:3])
            self.assertNotEqual(images[3], second[3])
            self.assertEqual(list(Path(folder).iterdir()), [source])
            optimize_bitmap(source, output, skip_verification=False)
            with PdfReader(output) as saved, ExitStack() as stack:
                original, study, original_detail, study_detail = [
                    stack.enter_context(Image.open(BytesIO(image))) for image in images]
                self.assertEqual(original.size, study.size)
                self.assertEqual(original.height, paper[1])
                self.assertLess(original.width, paper[0])
                self.assertLess(original.width, original.height)
                self.assertEqual(original_detail.size, PREVIEW_DETAIL_SIZE)
                self.assertEqual(study_detail.size, PREVIEW_DETAIL_SIZE)
                for image in (original, study, original_detail, study_detail):
                    with ImageChops.subtract(image.getchannel('R'), image.getchannel('G')) as ink:
                        self.assertIsNotNone(ink.getbbox(), 'The red Ink annotation must be visible.')
                payload = saved.pages[0]['/Resources']['/XObject']['/StudyImage']
                size = int(payload['/Width']), int(payload['/Height'])
                raw = stack.enter_context(Image.frombytes('RGB', size, payload.get_data()))
                crop = tuple(fraction * dimension for fraction, dimension in zip(box, size * 2))
                expected_page = stack.enter_context(raw.resize(study.size, Image.Resampling.LANCZOS))
                expected_detail = stack.enter_context(raw.resize(study_detail.size, Image.Resampling.BICUBIC, box=crop))
                self.assertEqual(study.tobytes(), expected_page.tobytes())
                self.assertEqual(study_detail.tobytes(), expected_detail.tobytes())
            selected = bitmap_preview(source, 2, 'source', 300, False, (1, 1))
            self.assertEqual(selected[2][2:], (1, 1))
            self.assertGreater(selected[1][0], selected[1][1])
            self.assertEqual(filehash(source), source_hash)
            with self.assertRaisesRegex(ValueError, 'Choose a page from 1 to 2'):
                bitmap_preview(source, 3, 'letter', 300, False)

    def test_bitmap_window_renders_with_edited_settings_and_clears_with_selection(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from bitmap_preview import start_bitmap_preview
        from viewing_copy_gui import PROFILE_LABELS, main

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source = Path(folder) / 'rotated ink.pdf'
            make_preview_pdf(source)
            other = Path(folder) / 'another page.pdf'
            make_pdf(other)
            processes = []

            def start(request):
                process, results = start_bitmap_preview(request)
                processes.append(process)
                return process, results

            def exercise(root):
                def descendants(widget):
                    for child in widget.winfo_children():
                        yield child
                        yield from descendants(child)

                def wait_for(ready):
                    deadline = time.monotonic() + 10
                    while not ready() and time.monotonic() < deadline:
                        root.update()
                        time.sleep(.01)
                    self.assertTrue(ready())

                widgets = tuple(descendants(root))
                buttons = {str(widget['text']): widget for widget in widgets if isinstance(widget, ttk.Button)}
                profile = next(widget for widget in widgets if isinstance(widget, ttk.Combobox)
                               and PROFILE_LABELS['bitmap'] in widget['values'])
                dpi = next(widget for widget in widgets if isinstance(widget, ttk.Combobox)
                           and '450' in widget['values'])
                preview = buttons['Preview quality…']
                try:
                    wait_for(lambda: buttons['Choose files…'].instate(['!disabled']))
                    profile.set(PROFILE_LABELS['bitmap'])
                    wait_for(lambda: preview.instate(['!disabled']))
                    preview.invoke()
                    dialog = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
                    canvases = [child for child in descendants(dialog) if isinstance(child, tk.Canvas)]
                    ticks = []
                    root.after(5, lambda: ticks.append(True))
                    wait_for(lambda: bool(ticks))
                    wait_for(lambda: all(any(canvas.type(item) == 'image' for item in canvas.find_all())
                                         for canvas in canvases))
                    overview = canvases[0]
                    default_crop = overview.coords(overview.find_all()[-1])
                    overview.event_generate('<Button-1>', x=160, y=90)
                    wait_for(lambda: all(canvas.find_all() for canvas in canvases))
                    chosen_crop = overview.coords(overview.find_all()[-1])
                    self.assertNotEqual(default_crop, chosen_crop)
                    self.assertTrue(dpi.instate(['!disabled']))
                    requests_before = len(processes)
                    dpi.set('600')
                    dpi.set('450')
                    self.assertTrue(all(not canvas.find_all() for canvas in canvases))
                    wait_for(lambda: all(canvas.find_all() for canvas in canvases))
                    self.assertEqual(len(processes), requests_before+1)
                    self.assertEqual(overview.coords(overview.find_all()[-1]), chosen_crop)
                    self.assertTrue(any('450 DPI' in str(child['text']) for child in descendants(dialog)
                                        if isinstance(child, ttk.Label)))
                    file = next(child for child in descendants(dialog) if isinstance(child, ttk.Combobox))
                    file.current(1)
                    file.event_generate('<<ComboboxSelected>>')
                    wait_for(lambda: any(str(child['text']) == 'Page 1 of 1' for child in descendants(dialog)
                                         if isinstance(child, ttk.Label)))
                    dpi.set('600')
                    buttons['Clear selection'].invoke()
                    self.assertFalse(dialog.winfo_exists())
                    self.assertTrue(preview.instate(['disabled']))
                    wait_for(lambda: all(not process.is_alive() for process in processes))
                    self.assertEqual(set(Path(folder).iterdir()), {source, other})
                finally:
                    root.destroy()

            with patch.object(tk.Tk, 'mainloop', exercise), \
                 patch('viewing_copy_gui.dependency_diagnostics', return_value=()), \
                 patch('bitmap_preview.start_bitmap_preview', side_effect=start), \
                 patch('viewing_copy_gui.plan_batch') as planner:
                main((str(source), str(other)))
            planner.assert_not_called()


class WindowsPathTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows path limit')
    def test_long_source_name_has_collision_safe_resumable_output(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            source = root / ('x' * (235 - len(str(root)) - len('.pdf')) + '.pdf')
            self.assertEqual(len(str(source)), 236)
            make_pdf(source)
            first = plan_batch([source], profile='quick', skip_verification=False)[0]
            self.assertEqual(first.status, 'ready', first.error)
            self.assertEqual(first.output.parent, root)
            first.output.touch()
            second = plan_batch([source], profile='quick', skip_verification=False)[0]
            self.assertEqual(second.status, 'ready', second.error)
            self.assertNotEqual(first.output, second.output)
            _save_job(replace(second, status='timeout'))
            self.assertEqual(plan_batch([source], profile='quick', skip_verification=False)[0].output, second.output)

    @unittest.skipUnless(os.name == 'nt', 'Windows path limit')
    def test_deep_folder_is_rejected_in_review(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder) / ('x' * 150)
            root.mkdir()
            source = root / 'notes.pdf'
            make_pdf(source)
            job = plan_batch([source], profile='quick', skip_verification=False)[0]
            self.assertEqual(job.status, 'rejected')
            self.assertIn('shorter folder path', job.error)


def complete(job, status="no improvement", **changes):
    report = {"status": status, "source": str(job.source),
              "source_sha256": job.source_sha256}
    if status == "optimized":
        job.output.write_bytes(b"verified copy")
        report.update(output=str(job.output), output_sha256=filehash(job.output))
    report.update(changes)
    job.output.with_suffix(".json").write_text(json.dumps(report), encoding="utf-8")
    job.output.with_suffix(".md").write_text("report", encoding="utf-8")


class ViewingCopyGuiTests(unittest.TestCase):
    def test_unverified_batch_publishes_from_every_pdf_mode(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source = Path(folder)/'page.pdf'
            make_pdf(source)
            original = filehash(source)
            for profile, optimizer in (('quick','adaptive'), ('quick','qpdf'), ('bitmap','adaptive'),
                                       ('thorough','adaptive'), ('thorough','qpdf'), ('thorough','pymupdf')):
                with self.subTest(profile=profile, optimizer=optimizer):
                    planned, = plan_batch([source], profile=profile, optimizer=optimizer)
                    self.assertTrue(planned.skip_verification)
                    self.assertIn('.unverified.pdf', planned.output.name)
                    self.assertIn('verification is off', confirmation_text((planned,)))
                    result, = BatchController([planned]).run()
                    self.assertEqual(result.status, 'unverified', result.error)
                    report = json.loads(result.output.with_suffix('.json').read_text(encoding='utf-8'))
                    self.assertEqual(report['verification'], {'complete':False,'coverage':'skipped'})
                    self.assertNotIn('acceptance_context', report)
                    self.assertNotIn('pdfjs_all_pages', report)
                    self.assertTrue(result.output.read_bytes().startswith(b'%PDF-'))
                    self.assertEqual(filehash(source), original)
                    with self.assertRaises(RuntimeError):
                        validate_result(replace(result, skip_verification=False))

    def test_unverified_worker_still_rejects_encrypted_source_and_existing_output(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source = Path(folder)/'encrypted.pdf'
            make_pdf(source, encrypted=True)
            for profile in ('quick','bitmap','thorough'):
                with self.subTest(profile=profile):
                    planned, = plan_batch([source], profile=profile, skip_verification=True)
                    result, = BatchController([planned]).run()
                    self.assertEqual(result.status, 'failed')
                    self.assertIn('encrypted', result.error.lower())
                    self.assertFalse(result.output.exists())
                    planned.output.write_bytes(b'existing file')
                    rejected, = BatchController([planned]).run()
                    self.assertEqual(rejected.status, 'rejected')
                    self.assertEqual(planned.output.read_bytes(), b'existing file')

    @unittest.skipUnless(os.name == 'nt', 'Windows launcher')
    def test_launcher_forwards_dropped_paths(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            launcher = root / 'Create Viewing Copies.cmd'
            launcher.write_bytes((Path(__file__).resolve().parents[1] / launcher.name).read_bytes())
            (root / 'viewing_copy_gui.py').write_text(
                'import json, sys\nprint(json.dumps(sys.argv[1:]))\n', encoding='utf-8')
            inputs = [str(root / 'A & B.pdf'), str(root / 'second file.note')]
            env = {**os.environ, 'PDF_PYTHON': sys.executable}
            command = ' '.join(f'"{item}"' for item in [launcher.name, *inputs])
            result = subprocess.run(f'cmd.exe /d /s /c "{command}"', cwd=root, env=env,
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), inputs)

    @unittest.skipUnless(os.name == 'nt', 'Windows shell file drop')
    def test_window_shell_drop_reaches_review_and_clear_selection(self):
        import ctypes as ct
        from ctypes import wintypes as wt
        import struct
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from viewing_copy_gui import main

        user, kernel = ct.WinDLL('user32'), ct.WinDLL('kernel32')
        user.GetParent.argtypes, user.GetParent.restype = (wt.HWND,), wt.HWND
        user.SendMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        user.SendMessageW.restype = ct.c_ssize_t
        kernel.GlobalAlloc.argtypes, kernel.GlobalAlloc.restype = (wt.UINT, ct.c_size_t), wt.HANDLE
        kernel.GlobalLock.argtypes, kernel.GlobalLock.restype = (wt.HANDLE,), ct.c_void_p
        kernel.GlobalUnlock.argtypes = (wt.HANDLE,)

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            sources = tuple(str(Path(folder)/name) for name in ('first page.pdf', 'second π.PDF'))
            for source in sources:make_pdf(source)

            def exercise(root):
                def descendants(widget):
                    for child in widget.winfo_children():
                        yield child
                        yield from descendants(child)

                def wait_for(ready):
                    stop = time.monotonic() + 3
                    while not ready() and time.monotonic() < stop:
                        root.update()
                        time.sleep(.01)
                    self.assertTrue(ready())

                buttons = {str(widget['text']): widget for widget in descendants(root)
                           if isinstance(widget, ttk.Button)}
                review_button = buttons['Review and run…']
                try:
                    wait_for(lambda: buttons['Choose files…'].instate(['!disabled']))
                    data = struct.pack('<IiiII', 20, 0, 0, 0, 1) + ('\0'.join(sources) + '\0\0').encode('utf-16-le')
                    handle = kernel.GlobalAlloc(0x42, len(data))
                    self.assertTrue(handle)
                    ct.memmove(kernel.GlobalLock(handle), data, len(data))
                    kernel.GlobalUnlock(handle)
                    user.SendMessageW(user.GetParent(root.winfo_id()), 0x0233, handle, 0)
                    wait_for(lambda: review_button.instate(['!disabled']))
                    review_button.invoke()
                    wait_for(lambda: review.called and review_button.instate(['!disabled']))
                    self.assertIn(sources[0], review.call_args.args[1])
                    self.assertIn(sources[1], review.call_args.args[1])
                    buttons['Clear selection'].invoke()
                    self.assertTrue(review_button.instate(['disabled']))
                    self.assertEqual(len(list(Path(folder).iterdir())), 2)
                finally:
                    root.destroy()

            with patch.object(tk.Tk, 'mainloop', exercise), \
                 patch('viewing_copy_gui.dependency_diagnostics', return_value=()), \
                 patch('viewing_copy_gui.review_jobs', return_value=False) as review:
                main()

    @unittest.skipUnless(os.name == 'nt', 'Windows launcher')
    def test_launcher_without_setup_gives_instructions_instead_of_traceback(self):
        import subprocess
        import venv

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            launcher = root / 'Create Viewing Copies.cmd'
            launcher.write_bytes((Path(__file__).resolve().parents[1] / launcher.name).read_bytes())
            (root / 'viewing_copy_gui.py').write_text('raise SystemExit(0)\n', encoding='utf-8')
            venv.EnvBuilder(with_pip=False).create(root / 'bare-python')
            env = os.environ.copy()
            env.pop('PYTHONPATH', None)
            env.pop('PDF_PYTHON', None)
            for use_override in (False, True):
                with self.subTest(use_override=use_override):
                    if use_override:
                        env['PDF_PYTHON'] = str(root / 'bare-python' / 'Scripts' / 'python.exe')
                    run = subprocess.run(['cmd.exe', '/d', '/c', 'call', launcher.name], cwd=root, env=env,
                                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
                    self.assertEqual(run.returncode, 1, run.stderr)
                    self.assertIn('run Setup Dependencies.cmd', run.stdout)
                    self.assertEqual(run.stderr, '')

    def test_release_can_inspect_and_preview_pdf_without_checkout_imports(self):
        from tools.build_release import build

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder).resolve()
            release, extracted, source = (root / name for name in ('release', 'extracted', 'input.pdf'))
            make_pdf(source)
            build(release)
            with zipfile.ZipFile(release / 'PDF Optimizer.zip') as archive:
                self.assertNotIn('docs/antigravity-local-handoff.md', archive.namelist())
                archive.extractall(extracted)
            result = subprocess.run(
                [sys.executable, '-I', '-c',
                 'import sys; sys.path.insert(0, ".")\n'
                 'from bitmap_preview import start_bitmap_preview\n'
                 'from viewing_copy_gui import start_inspection\n'
                 'from tools.normalize_boox import validate_direct_input\n'
                 'assert validate_direct_input(sys.argv[1]) == (1, False)\n'
                 'worker, messages = start_inspection(sys.argv[1])\n'
                 'with messages:\n'
                 '    assert messages.recv() == ("inspection progress", (0, 1))\n'
                 '    assert messages.recv() == ("inspection progress", (1, 1))\n'
                 '    kind, report = messages.recv()\n'
                 'worker.join()\n'
                 'assert kind == "inspection complete" and worker.exitcode == 0\n'
                 'worker, result = start_bitmap_preview((sys.argv[1], 1, "letter", 300, False, None))\n'
                 'ok, preview = result.get(timeout=15)\n'
                 'assert ok and preview[0] == 1 and len(preview[3]) == 4 and worker.exitcode == 0\n'
                 'print(report["denominator_tracking"]["total_pages"])',
                 str(source)],
                cwd=extracted, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), '1')

    def test_native_mode_controls_follow_profile_and_preflight(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from viewing_copy_gui import main
        from batch_workflow import PROFILE_LABELS
        def smoke(root):
            root.withdraw()
            try:
                def wait_for(predicate):
                    deadline=time.monotonic()+2
                    while not predicate() and time.monotonic()<deadline:
                        root.update();time.sleep(.01)
                    self.assertTrue(predicate())
                root.update()
                def descendants(widget):
                    for child in widget.winfo_children():
                        yield child;yield from descendants(child)
                combos=[child for child in descendants(root) if isinstance(child,ttk.Combobox)]
                profile=next(child for child in combos if child.get()==PROFILE_LABELS['quick'])
                self.assertEqual(tuple(profile['values']), tuple(PROFILE_LABELS.values()))
                self.assertGreaterEqual(int(profile['width']), max(map(len, profile['values'])))
                optimizer=next(child for child in combos if OPTIMIZER_LABELS['adaptive'] in child['values'])
                worker=next(child for child in optimizer.master.winfo_children() if isinstance(child,ttk.Spinbox))
                self.assertTrue(optimizer.instate(['disabled']));self.assertTrue(worker.instate(['disabled']))
                wait_for(lambda:profile.instate(['!disabled']))
                profile.set(PROFILE_LABELS['thorough'])
                wait_for(lambda:'Thorough needs setup' in root.title())
                verify = next(w for w in descendants(root) if isinstance(w, ttk.Checkbutton)
                              and str(w['text']).startswith('Skip verification'))
                self.assertTrue(verify.instate(['selected']) and worker.instate(['disabled']))
                verify.invoke()
                self.assertTrue(optimizer.instate(['!disabled']) and worker.instate(['!disabled']))
                profile.set(PROFILE_LABELS['quick'])
                wait_for(lambda:optimizer.instate(['disabled']) and worker.instate(['disabled']))
            finally:root.tk.call(root.protocol('WM_DELETE_WINDOW'))
        missing = {'name': 'Firefox/Zen', 'ok': False, 'optional': False, 'thorough_only': True,
                   'detail': 'missing', 'action': 'Install Firefox.'}
        with patch.object(tk.Tk,'mainloop',smoke),\
             patch('viewing_copy_gui.dependency_diagnostics',side_effect=[(), (missing,), ()]) as setup:
            main()
        self.assertEqual([call.args[0] for call in setup.call_args_list],['quick','thorough','quick'])

    def test_compact_screen_keeps_copy_settings_and_review_visible_when_details_are_closed(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from viewing_copy_gui import NOTE_WIDTH_LABELS, PAPER_LABELS, PROFILE_LABELS, main

        folder = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(folder.cleanup)
        pdf = Path(folder.name)/'week one.pdf'
        note = Path(folder.name)/'lecture.note'
        note.touch()

        def exercise(root):
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)

            def wait_for(predicate):
                deadline = time.monotonic() + 3
                while not predicate() and time.monotonic() < deadline:
                    root.update()
                    time.sleep(.01)
                self.assertTrue(predicate())

            widgets = tuple(descendants(root))
            buttons = {str(widget['text']): widget for widget in widgets if isinstance(widget, ttk.Button)}
            combos = [widget for widget in widgets if isinstance(widget, ttk.Combobox)]
            profile = next(widget for widget in combos if PROFILE_LABELS['quick'] in widget['values'])
            paper = next(widget for widget in combos if PAPER_LABELS['letter'] in widget['values'])
            pen = next(widget for widget in combos if NOTE_WIDTH_LABELS['upstream'] in widget['values'])
            verify = next(widget for widget in widgets if isinstance(widget, ttk.Checkbutton)
                          and str(widget['text']).startswith('Skip verification'))
            file_list = next(widget for widget in widgets if isinstance(widget, ttk.Treeview))
            log = next(widget for widget in widgets if isinstance(widget, tk.Text))
            progress = next(widget for widget in widgets if isinstance(widget, ttk.Progressbar))
            review = buttons['Review and run…']
            details = buttons['Show details']
            try:
                wait_for(lambda: review.instate(['!disabled']))
                self.assertTrue(profile.winfo_ismapped() and verify.winfo_ismapped())
                self.assertTrue(verify.instate(['selected']))
                self.assertFalse(log.winfo_ismapped() or paper.winfo_ismapped() or pen.winfo_ismapped())
                self.assertFalse(progress.winfo_ismapped())
                self.assertEqual([file_list.item(item, 'text') for item in file_list.get_children()], [pdf.name])
                self.assertEqual(file_list.set(file_list.get_children()[0], 'folder'), pdf.parent.name)

                buttons['Choose files…'].invoke()
                root.update_idletasks()
                self.assertEqual([file_list.item(item, 'text') for item in file_list.get_children()],
                                 [pdf.name, note.name])
                self.assertTrue(pen.winfo_ismapped())
                profile.set(PROFILE_LABELS['bitmap'])
                wait_for(lambda: review.instate(['!disabled']))
                self.assertTrue(paper.winfo_ismapped())
                self.assertTrue(buttons['Preview quality…'].instate(['!disabled']))
                self.assertTrue(verify.winfo_ismapped())

                details.invoke()
                root.update_idletasks()
                self.assertEqual(str(details['text']), 'Hide details')
                self.assertTrue(log.winfo_ismapped() and buttons['Check setup'].winfo_ismapped())
                self.assertIn(str(note), log.get('1.0', 'end'))
                details.invoke()
                root.update_idletasks()
                self.assertFalse(log.winfo_ismapped())
                self.assertTrue(review.winfo_ismapped() and pen.winfo_ismapped() and paper.winfo_ismapped())

                file_list.focus_force()
                file_list.selection_set(file_list.get_children()[-1])
                root.update()
                file_list.event_generate('<Delete>')
                root.update()
                self.assertEqual([file_list.item(item, 'text') for item in file_list.get_children()], [pdf.name])
                self.assertFalse(pen.winfo_ismapped())
                self.assertTrue(note.exists())
                buttons['Clear selection'].invoke()
                root.update_idletasks()
                self.assertFalse(file_list.get_children())
                self.assertFalse(pen.winfo_ismapped())
                self.assertTrue(review.instate(['disabled']))
                self.assertTrue(buttons['Preview quality…'].instate(['disabled']))
            finally:
                root.destroy()

        with patch.object(tk.Tk, 'mainloop', exercise), \
             patch('viewing_copy_gui.dependency_diagnostics', return_value=()), \
             patch('tkinter.filedialog.askopenfilenames', return_value=(str(note),)), \
             patch('tkinter.messagebox.askyesno', side_effect=AssertionError('Unnecessary picker prompt')):
            main((str(pdf), str(pdf)))

    def test_settings_remain_editable_after_selection_and_back_from_review(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from viewing_copy_gui import PROFILE_LABELS, main
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';make_pdf(source);gate=threading.Event();ticks=[]
            def blocked(selected,optimizer,profile,progress,**kwargs):
                def observe(path):
                    progress(path)
                    gate.wait(2)
                return plan_batch(selected,optimizer,profile,observe,**kwargs)
            def smoke(root):
                root.withdraw()
                def descendants(widget):
                    for child in widget.winfo_children():
                        yield child;yield from descendants(child)
                def wait_for(predicate):
                    deadline=time.monotonic()+2
                    while not predicate() and time.monotonic()<deadline:
                        root.update();time.sleep(.01)
                    self.assertTrue(predicate())
                widgets=list(descendants(root))
                buttons={str(child['text']).rstrip('…'):child for child in widgets if isinstance(child,ttk.Button)}
                choose, review_button, setup_button = (buttons[label] for label in ('Choose files','Review and run','Check setup'))
                bar=next(child for child in widgets if isinstance(child,ttk.Progressbar))
                profile,optimizer=[child for child in widgets if isinstance(child,ttk.Combobox) and (PROFILE_LABELS['quick'] in child['values'] or OPTIMIZER_LABELS['adaptive'] in child['values'])]
                worker=next(child for child in optimizer.master.winfo_children() if isinstance(child,ttk.Spinbox))
                parallel=next(child for child in optimizer.master.winfo_children() if isinstance(child,ttk.Checkbutton))
                try:
                    wait_for(lambda:choose.instate(['!disabled']))
                    choose.invoke()
                    planner.assert_not_called()
                    self.assertTrue(review_button.instate(['!disabled']))
                    profile.set(PROFILE_LABELS['thorough'])
                    wait_for(lambda:review_button.instate(['!disabled']))
                    verify = next(w for w in widgets if isinstance(w, ttk.Checkbutton)
                                  and str(w['text']).startswith('Skip verification'))
                    self.assertTrue(verify.instate(['selected']))
                    verify.invoke()
                    root.setvar(worker['textvariable'], 3)
                    parallel.invoke()
                    review_button.invoke()
                    root.after(10,lambda:ticks.append(True))
                    wait_for(lambda:bool(ticks))
                    self.assertEqual(str(bar['mode']), 'indeterminate')
                    wait_for(lambda:'Checking source.pdf' in root.title())
                    self.assertTrue(choose.instate(['disabled']))
                    self.assertTrue(setup_button.instate(['disabled']))
                    self.assertTrue(optimizer.instate(['disabled']))
                    root.event_generate('<Alt-s>');root.update()
                    self.assertEqual(setup.call_count,2)
                    gate.set()
                    wait_for(lambda:review.call_count==1)
                    self.assertEqual(str(bar['mode']), 'determinate')
                    self.assertIn('Verification workers: 3',review.call_args.args[1])
                    self.assertIn('Candidate generation: parallel',review.call_args.args[1])
                    self.assertTrue(review_button.instate(['!disabled']))
                    root.setvar(worker['textvariable'], 1)
                    optimizer.set(OPTIMIZER_LABELS['qpdf'])
                    review_button.invoke()
                    wait_for(lambda:review.call_count==2)
                    self.assertIn('Verification workers: 1',review.call_args.args[1])
                    self.assertIn('Candidate generation: sequential',review.call_args.args[1])
                    self.assertIn(OPTIMIZER_LABELS['qpdf'],review.call_args.args[1])
                    self.assertEqual([call.args[0] for call in planner.call_args_list],[(str(source),)]*2)
                    picker.assert_called_once()
                    runner.assert_not_called()
                finally:
                    gate.set()
                    root.tk.call(root.protocol('WM_DELETE_WINDOW'))
            with patch.object(tk.Tk,'mainloop',smoke),\
                 patch('viewing_copy_gui.dependency_diagnostics',return_value=()) as setup,\
                 patch('viewing_copy_gui.system_resources',return_value={'logical_cpu_count':4,'total_ram_bytes':None,'available_ram_bytes':None}),\
                 patch('viewing_copy_gui.plan_batch',side_effect=blocked) as planner,\
                 patch('viewing_copy_gui.review_jobs',return_value=False) as review,\
                 patch('batch_workflow.BatchController.run') as runner,\
                 patch('tkinter.filedialog.askopenfilenames',return_value=(str(source),)) as picker,\
                 patch('tkinter.messagebox.askyesno',return_value=False):
                main()

    def test_review_opens_offset_from_current_main_window_position(self):
        import tkinter as tk
        from viewing_copy_gui import review_jobs

        root=tk.Tk()
        try:
            for x,y in ((80,90),(180,120)):
                root.geometry(f'680x460+{x}+{y}')
                root.update()
                positions=[]
                def close_review():
                    dialog=root.winfo_children()[0]
                    controls = dialog.winfo_children()[-1]
                    labels = [button['text'] for button in controls.winfo_children()]
                    positions.append((dialog.winfo_x(),dialog.winfo_y(),labels))
                    dialog.tk.call(dialog.protocol('WM_DELETE_WINDOW'))
                root.after(50,close_review)
                self.assertFalse(review_jobs(root,'Review sample.pdf',can_start=x == 80))
                self.assertEqual(positions[0][:2],(root.winfo_x()+28,root.winfo_y()+28))
                self.assertEqual(positions[0][2],['Back to settings','Start batch'] if x == 80 else ['Back to settings'])
        finally:
            root.destroy()

    @unittest.skipUnless(os.name=='nt','Windows File Explorer')
    def test_batch_summary_shows_saved_paths_and_opens_their_folders(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from viewing_copy_gui import batch_dialog

        root = tk.Tk()
        outputs = (Path(r'C:\Example\First folder\copy.pdf'), Path(r'C:\Example\Second folder\copy.pdf'))
        jobs = (Job(Path('first.pdf'), outputs[0], None, 'optimized'),
                Job(Path('second.pdf'), outputs[1], None, 'no improvement', 'The candidate was not smaller.'),
                Job(Path('blocked.pdf'), None, None, 'rejected', 'Try Direct for this file.'))
        shown = []
        def inspect_summary():
            dialog = root.winfo_children()[0]
            try:
                text = next(child for frame in dialog.winfo_children() for child in frame.winfo_children()
                            if isinstance(child, tk.Text))
                shown.append(text.get('1.0','end'))
                buttons = {str(button['text']): button for frame in text.winfo_children()
                           for button in frame.winfo_children() if isinstance(button, ttk.Button)}
                buttons['Open PDF'].invoke()
                buttons['Open folder'].invoke()
                buttons['Open report'].invoke()
                buttons['Copy path'].invoke()
                shown.append(buttons['Copy path']['text'])
            finally:
                dialog.destroy()
        try:
            with patch('viewing_copy_gui.os.startfile') as open_pdf, \
                 patch('viewing_copy_gui.subprocess.Popen') as launch, \
                 patch.object(tk.Toplevel, 'clipboard_clear'), \
                 patch.object(tk.Toplevel, 'clipboard_append') as copy:
                root.after(100,inspect_summary)
                batch_dialog(root, 'Copies saved: 1\nReports only: 1', jobs=jobs)
                open_pdf.assert_called_once_with(str(outputs[0]))
                self.assertEqual([(Path(call.args[0][0]).name, call.args[0][1]) for call in launch.call_args_list],
                                 [('explorer.exe', str(outputs[0].parent)),
                                  ('notepad.exe', str(outputs[1].with_suffix('.md')))])
                copy.assert_called_once_with(str(outputs[1].with_suffix('.md')))
            for visible in ('first.pdf', 'second.pdf', 'blocked.pdf', 'Keep using the original.',
                            'The candidate was not smaller.', 'Try Direct for this file.',
                            str(outputs[0]), str(outputs[1].with_suffix('.md'))):
                self.assertIn(visible, shown[0])
            self.assertEqual(shown[1], 'Copied')
        finally:
            root.destroy()

    def test_activity_log_only_follows_when_viewing_latest_lines(self):
        import tkinter as tk
        from viewing_copy_gui import append_activity

        root=tk.Tk()
        try:
            log=tk.Text(root,height=5,state='disabled')
            log.pack()
            root.update()
            append_activity(log,'\n'.join(f'Activity {number}' for number in range(40)))
            root.update()
            self.assertEqual(log.yview()[1],1.0)
            log.yview('10.0')
            log.tag_add('sel','10.0','10.end')
            root.update()
            top=log.index('@0,0')
            append_activity(log,'New activity')
            root.update()
            self.assertEqual(log.index('@0,0'),top)
            self.assertEqual(log.get('sel.first','sel.last'),'Activity 9')
            log.tag_remove('sel','1.0','end')
            log.see('end')
            append_activity(log,'Latest activity')
            root.update()
            self.assertEqual(log.yview()[1],1.0)
            self.assertIn('Latest activity',log.get('end-2l','end'))
        finally:
            root.destroy()

    def test_slow_setup_does_not_block_tk_events(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from viewing_copy_gui import main
        gate=threading.Event();ticks=[]
        def blocked(_profile):gate.wait(2);return ()
        def smoke(root):
            root.withdraw();root.after(10,lambda:ticks.append(True));deadline=time.monotonic()+.3
            while time.monotonic()<deadline and not ticks:root.update();time.sleep(.01)
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)
            self.assertTrue(ticks)
            self.assertEqual(str(next(child for child in descendants(root) if isinstance(child,ttk.Progressbar))['mode']),
                             'indeterminate')
            root.tk.call(root.protocol('WM_DELETE_WINDOW'));gate.set()
        with patch.object(tk.Tk,'mainloop',smoke),patch('viewing_copy_gui.dependency_diagnostics',side_effect=blocked):
            main()

    def test_quick_profile_is_reviewed_and_isolated_from_thorough_recovery(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';make_pdf(source)
            quick=plan_batch([source],profile='quick', skip_verification=False)[0]
            self.assertEqual(quick.profile,'quick');self.assertEqual(quick.optimizer,'adaptive')
            text=confirmation_text((quick,))
            self.assertIn('Direct lossless cleanup',text)
            self.assertIn('Direct saves a smaller copy if it passes preservation checks.',text)
            self.assertNotIn('PDFium verification RAM',text)
            _save_job(replace(quick,status='running'))
            self.assertEqual(json.loads(quick.output.with_suffix('.checkpoint').joinpath('job.json').read_text())['schema'],2)
            self.assertEqual(plan_batch([source],profile='quick', skip_verification=False)[0].output,quick.output)
            self.assertNotEqual(plan_batch([source],'qpdf', skip_verification=False)[0].output,quick.output)

    def test_direct_setup_checks_renderers_but_does_not_require_browser(self):
        from unittest.mock import patch
        versions={'pypdf':'6.10.0','pypdfium2':'5.14.0','Pillow':'12.3.0'}
        completed=__import__('subprocess').CompletedProcess([],0,'{"version":"6.4.299","dependencies":"ready"}\n','')
        with patch('batch_workflow.importlib.metadata.version',side_effect=lambda name:versions[name]) as version,\
             patch('viewing_copy.qpdf_identity',return_value=('qpdf.exe','qpdf version 12.4.2','f'*64)),\
             patch('viewing_copy.runtime_node',return_value=__import__('sys').executable),\
             patch('batch_workflow.subprocess.run',return_value=completed):
            rows=dependency_diagnostics('quick')
        self.assertEqual([row['name'] for row in rows],['pypdf','pypdfium2','Pillow','Node/PDF.js','qpdf'])
        self.assertTrue(all(row['ok'] for row in rows));self.assertEqual(version.call_count,3)

    def test_quick_report_requires_complete_verification_and_matching_profile(self):
        from batch_workflow import validate_result
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';make_pdf(source)
            quick=plan_batch([source],profile='quick', skip_verification=False)[0];_save_job(quick)
            complete(quick,'optimized',profile='thorough')
            with self.assertRaisesRegex(RuntimeError,'profile'):validate_result(quick)
            complete(quick,'optimized',profile='quick')
            with self.assertRaisesRegex(RuntimeError,'verification'):validate_result(quick)

    def test_direct_verification_failure_is_distinct_from_no_size_benefit(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            sources = [Path(folder) / name for name in ('renderer.pdf', 'small.pdf')]
            for source in sources:
                make_pdf(source)
            jobs = plan_batch(sources, profile='quick', skip_verification=False)

            def runner(job, emit, started):
                started()
                failed = job.source == sources[0]
                complete(job, 'no improvement', profile='quick',
                         classification='verification failed' if failed else 'no size benefit',
                         reason='Renderer stopped' if failed else 'Candidate was not smaller')

            results = BatchController(jobs, runner=runner).run()
            self.assertEqual([job.status for job in results], ['failed', 'no improvement'])
            self.assertEqual(results[0].error, 'Verification failed: Renderer stopped')
            self.assertEqual(results[1].error, 'Candidate was not smaller')
            self.assertEqual(json.loads(jobs[0].targets[1].read_text())['status'], 'no improvement')

    def test_incremental_pdf_review_shows_thorough_option_and_report_policy(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source, revised = (Path(folder) / name for name in ('source.pdf', 'revised.pdf'))
            make_pdf(source)
            writer = PdfWriter(source, incremental=True)
            writer.add_metadata({'/Title': 'Revision'})
            writer.write(revised)
            job = plan_batch([revised], profile='quick', skip_verification=False)[0]
            self.assertEqual(job.status, 'rejected')
            review = confirmation_text((job,))
            self.assertIn('incremental revisions', review)
            self.assertIn('Select Thorough optimization', review)
            self.assertIn('do not receive output reports', review)
            self.assertEqual(plan_batch([revised], profile='thorough', skip_verification=False)[0].status, 'ready')
            self.assertCountEqual(Path(folder).iterdir(), (source, revised))

    def test_picker_accumulates_pdfs_across_folders(self):
        batches=iter([('first/a.pdf','first/b.pdf'),('second/c.pdf',)])
        prompts=[]
        selected=collect_pdf_paths(lambda:next(batches),lambda count:prompts.append(count) or count<3)
        self.assertEqual(selected,('first/a.pdf','first/b.pdf','second/c.pdf'))
        self.assertEqual(prompts,[2,3])
        batches=iter([('first/a.pdf',),()])
        self.assertEqual(collect_pdf_paths(lambda:next(batches),lambda _count:True),('first/a.pdf',))

    def test_resource_summary_warns_without_blocking_selection(self):
        resources={'logical_cpu_count':8,'total_ram_bytes':16*1024**3,
                   'available_ram_bytes':4*1024**3}
        text=resource_summary(2,resources)
        self.assertIn('Verification workers: 2',text)
        self.assertIn('5.0 GiB',text)
        self.assertIn('exceeds available RAM',text)
        self.assertIn('does not reserve or cap CPU cores',text)

    def test_batch_child_receives_reviewed_worker_count(self):
        from unittest.mock import patch
        class Child:
            stdout=()
            def __enter__(self):return self
            def __exit__(self,*_args):pass
            def wait(self):return 0
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';make_pdf(source);job=plan_batch([source], skip_verification=False)[0]
            with patch('batch_workflow.subprocess.Popen',return_value=Child()) as popen:
                run_optimizer(job,lambda *_:None,lambda:None,3,True)
            command=popen.call_args.args[0]
            self.assertEqual(command[command.index('--verification-workers')+1],'3')
            self.assertIn('--parallel-candidates',command)
            self.assertEqual(command[command.index('--viewing-optimizer')+1],'adaptive')

    def test_optimizer_selection_is_reviewed_and_recovery_specific(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';make_pdf(source)
            qpdf=plan_batch([source],'qpdf', skip_verification=False)[0]
            self.assertEqual(qpdf.optimizer,'qpdf')
            self.assertIn(OPTIMIZER_LABELS['qpdf'],confirmation_text((qpdf,)))
            _save_job(replace(qpdf,status='running'))
            self.assertEqual(plan_batch([source],'qpdf', skip_verification=False)[0].output,qpdf.output)
            adaptive=plan_batch([source], skip_verification=False)[0]
            self.assertEqual(adaptive.optimizer,'adaptive')
            self.assertNotEqual(adaptive.output,qpdf.output)
            with self.assertRaisesRegex(ValueError,'Unknown'):plan_batch([source],'other', skip_verification=False)

    def test_memory_detection_failure_is_reported_as_unavailable(self):
        from unittest.mock import patch
        from batch_workflow import system_resources
        kernel=type('Kernel',(),{'GlobalMemoryStatusEx':lambda *_args:0})()
        with patch('batch_workflow.sys.platform','win32'),patch('batch_workflow.ctypes.windll',create=True) as windll:
            windll.kernel32=kernel;resources=system_resources()
        self.assertIsNone(resources['total_ram_bytes'])
        self.assertIn('Available RAM: unavailable',resource_summary(1,resources))

    def test_progress_copy_is_exact_batch_completion(self):
        self.assertEqual(progress_text(0,0),'No batch running')
        self.assertEqual(progress_text(0,2),'0 of 2 files complete')
        self.assertEqual(progress_text(1,2),'1 of 2 files complete')
        self.assertEqual(progress_text(2,2),'2 of 2 files complete')

    def test_progress_bar_advances_on_stages_and_verified_pages(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from viewing_copy_gui import main

        page_ready, publication_ready, result_ready, second_ready, finish = (
            threading.Event() for _ in range(5))
        saved=[]
        def run(controller):
            job,second=controller.jobs
            controller.emit('current',job)
            controller.emit('stage',('verify preserved content on every page',time.monotonic()))
            page_ready.wait(4)
            controller.emit('output','Verified vector content/navigation/appearance: 1/2')
            publication_ready.wait(4)
            controller.emit('stage',('publication',time.monotonic()))
            result_ready.wait(4)
            result=replace(job,status='optimized')
            saved.append(result.output)
            controller.emit('result',result)
            second_ready.wait(4)
            controller.emit('current',second)
            controller.emit('stage',('quick input checks',time.monotonic()))
            finish.wait(4)
            second_result=replace(second,status='no improvement')
            controller.emit('result',second_result)
            return (result,second_result)

        def smoke(root):
            root.withdraw()
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child;yield from descendants(child)
            def wait_for(predicate):
                deadline=time.monotonic()+3
                while not predicate() and time.monotonic()<deadline:
                    root.update();time.sleep(.01)
                self.assertTrue(predicate())
            widgets=list(descendants(root))
            buttons={str(child['text']).rstrip('…'):child for child in widgets if isinstance(child,ttk.Button)}
            progress=next(child for child in widgets if isinstance(child,ttk.Progressbar))
            try:
                wait_for(lambda:buttons['Choose files'].instate(['!disabled']))
                buttons['Choose files'].invoke()
                buttons['Review and run'].invoke()
                wait_for(lambda:0<progress['value']<1)
                self.assertEqual(progress['maximum'],2)
                stage=progress['value']
                page_ready.set()
                wait_for(lambda:stage<progress['value']<1)
                page=progress['value']
                publication_ready.set()
                wait_for(lambda:page<progress['value']<1)
                result_ready.set()
                wait_for(lambda:progress['value']==1)
                second_ready.set()
                wait_for(lambda:1<progress['value']<2)
                finish.set()
                wait_for(lambda:progress['value']==2)
                wait_for(lambda:summary.called)
                self.assertIn('Copies saved: 1',summary.call_args.args[1])
                self.assertEqual(summary.call_args.kwargs['jobs'][0].output, saved[0])
                self.assertEqual(summary.call_args.kwargs['jobs'][1].status, 'no improvement')
            finally:
                for gate in (page_ready,publication_ready,result_ready,second_ready,finish):gate.set()
                root.tk.call(root.protocol('WM_DELETE_WINDOW'))

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            sources=(Path(folder)/'first.pdf',Path(folder)/'second.pdf')
            for source in sources:make_pdf(source)
            with patch.object(tk.Tk,'mainloop',smoke),\
                 patch('viewing_copy_gui.dependency_diagnostics',return_value=()),\
                 patch('viewing_copy_gui.review_jobs',return_value=True),\
                 patch.object(BatchController,'run',run),\
                 patch('tkinter.filedialog.askopenfilenames',return_value=tuple(map(str,sources))),\
                 patch('tkinter.messagebox.askyesno',return_value=False),\
                 patch('viewing_copy_gui.batch_dialog') as summary:
                main()

    def test_repeated_thorough_stages_leave_room_for_timing_and_publication(self):
        from viewing_copy_gui import stage_progress

        progress=0
        for index in range(12):
            for stage in (f'candidate generation: {index}',f'preservation verification: {index}'):
                start,end=stage_progress(stage,progress)
                self.assertTrue(progress<start<end<58)
                progress=end
        timing,_=stage_progress('balanced performance timing',progress)
        start,end=stage_progress('final acceptance: first',timing)
        retry,_=stage_progress('final acceptance: retry',end)
        publication,_=stage_progress('publication',retry)
        self.assertTrue(progress<timing<start<end<retry<publication<100)

    def test_dependency_preflight_requires_bundled_qpdf(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            browser=Path(folder)/'zen.exe';browser.write_bytes(b'fixture')
            completed=__import__('subprocess').CompletedProcess([],0,'{"version":"6.4.299","dependencies":"ready"}\n','')
            with patch.dict('os.environ',{'PDF_BROWSER':str(browser)},clear=False),\
                 patch('batch_workflow.importlib.metadata.version',side_effect=lambda name:{'pypdf':'6.10.0','pypdfium2':'5.14.0','Pillow':'12.3.0','PyMuPDF':'1.28.2'}[name]),\
                 patch('viewing_copy.runtime_node',return_value=__import__('sys').executable),\
                 patch('viewing_copy.qpdf_identity',return_value=('qpdf.exe','qpdf version 12.4.2','f'*64)) as qpdf,\
                 patch('batch_workflow.subprocess.run',return_value=completed):
                rows=dependency_diagnostics()
                qpdf.side_effect=ValueError('qpdf unavailable')
                missing=dependency_diagnostics()
            self.assertFalse([row for row in rows if not row['ok'] and not row['optional']])
            self.assertEqual(rows[-1]['name'],'qpdf');self.assertFalse(rows[-1]['optional'])
            self.assertIn('Ready: qpdf',dependency_report(rows))
            self.assertFalse(missing[-1]['ok']);self.assertFalse(missing[-1]['optional'])
            self.assertIn('Restore the bundled qpdf files',missing[-1]['action'])

    def test_second_process_claim_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';make_pdf(source);job=plan_batch([source], skip_verification=False)[0]
            claim=_claim_job(job)
            try:
                with self.assertRaisesRegex(JobAlreadyRunning,'already being optimized'):_claim_job(job)
            finally:_release_claim(claim)

    @unittest.skipUnless(sys.platform == 'win32','Windows process probe')
    def test_process_probe_does_not_signal_the_process(self):
        from unittest.mock import patch
        with patch('batch_workflow.os.kill',side_effect=AssertionError('must not signal')):
            self.assertTrue(_process_alive(os.getpid()))

    def test_checkpoint_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root=Path(folder);source=root/'source.pdf';make_pdf(source);job=plan_batch([source], skip_verification=False)[0]
            job.output.parent.mkdir()
            target=root/'elsewhere';target.mkdir()
            try:job.output.with_suffix('.checkpoint').symlink_to(target,target_is_directory=True)
            except OSError:self.skipTest('directory symlinks are unavailable')
            with self.assertRaisesRegex(ValueError,'shortcut'):_save_job(job)

    def test_plan_deduplicates_in_order_and_reserves_complete_output_sets(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            first, second = Path(folder) / "first.pdf", Path(folder) / "second.pdf"
            make_pdf(first); make_pdf(second)
            today=date.today().isoformat()
            first.with_name(f"first.optimized-{today}").mkdir()
            jobs = plan_batch([first, second, first], skip_verification=False)
            self.assertEqual([job.source for job in jobs], [first.absolute(), second.absolute()])
            self.assertEqual(jobs[0].output.parent.name, f"first.optimized-{today}-2")
            self.assertEqual(jobs[0].output.name, "first.optimized.pdf")
            self.assertEqual(jobs[1].output.parent.name, f"second.optimized-{today}")
            self.assertTrue(all(target.parent==job.output.parent for job in jobs for target in job.targets))
            self.assertTrue(all(job.status == "ready" for job in jobs))
            text = confirmation_text(jobs,parallel_candidates=True)
            self.assertLess(text.index('Candidate generation: parallel'),text.index('Files and outputs'))
            self.assertLess(text.index(str(first)), text.index(str(second)))
            self.assertIn(f'Source: {first}',text)
            self.assertIn(f'Planned copy location: {jobs[0].output}',text)
            self.assertIn('Candidate generation: parallel',text)
            self.assertEqual([job.source for job in plan_batch([second, first], skip_verification=False)],
                             [second.absolute(), first.absolute()])

    def test_preflight_rejects_missing_and_encrypted_inputs(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            encrypted, missing = Path(folder) / "locked.pdf", Path(folder) / "missing.pdf"
            make_pdf(encrypted, encrypted=True)
            jobs = plan_batch([encrypted, missing], skip_verification=False)
            self.assertEqual([job.status for job in jobs], ["rejected", "rejected"])
            self.assertIn("Encrypted", jobs[0].error)

    def test_confirmation_cancel_skips_ready_jobs_without_launching(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source = Path(folder) / "source.pdf"; make_pdf(source)
            controller = BatchController(plan_batch([source], skip_verification=False), runner=lambda *_: self.fail("launched"))
            results = controller.cancel()
            self.assertEqual(results[0].status, "skipped")
            self.assertEqual(controller.launches, 0)
            self.assertFalse(results[0].output.with_suffix('.checkpoint').exists())

    def test_launch_recheck_rejects_source_mutation_and_output_race(self):
        for race in ("source", "folder", "output"):
            with self.subTest(race=race), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
                source = Path(folder) / "source.pdf"; make_pdf(source)
                jobs = plan_batch([source], skip_verification=False)
                if race == "source":
                    source.write_bytes(b"changed")
                elif race == "folder":
                    jobs[0].output.parent.mkdir()
                else:
                    jobs[0].output.parent.mkdir()
                    jobs[0].output.with_suffix(".md").write_text("appeared", encoding="utf-8")
                controller = BatchController(jobs, runner=lambda *_: self.fail("launched"))
                result = controller.run()[0]
                self.assertEqual(result.status, "rejected")
                self.assertEqual(controller.launches, 0)

    def test_child_initialization_rejects_mutation_after_controller_recheck(self):
        from viewing_copy import optimize_viewing
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source = Path(folder) / "source.pdf"; make_pdf(source)

            def runner(job, emit, started):
                started()
                source.write_bytes(b"changed after launch")
                optimize_viewing(job.source, job.output, job.source_sha256)

            result = BatchController(plan_batch([source], skip_verification=False), runner=runner).run()[0]
            self.assertEqual(result.status, "failed")
            self.assertIn("reviewed source hash", result.error)
            self.assertFalse(any(path.exists() for path in result.targets))

    def test_output_race_after_launch_fails_without_replacing_file(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source = Path(folder) / "source.pdf"; make_pdf(source)

            def runner(job, emit, started):
                started()
                job.output.write_bytes(b"other process")
                raise FileExistsError("output appeared during processing")

            result = BatchController(plan_batch([source], skip_verification=False), runner=runner).run()[0]
            self.assertEqual(result.status, "failed")
            self.assertEqual(result.output.read_bytes(), b"other process")

    def test_process_start_failure_is_failed_and_later_job_runs(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            sources = [Path(folder) / name for name in ("bad.pdf", "good.pdf")]
            for source in sources: make_pdf(source)

            def runner(job, emit, started):
                if job.source.name == "bad.pdf":
                    raise OSError("could not start")
                started(); complete(job)

            results = BatchController(plan_batch(sources, skip_verification=False), runner=runner).run()
            self.assertEqual([item.status for item in results], ["failed", "no improvement"])

    def test_time_and_disk_budgets_are_typed_terminal_results(self):
        for error,status in ((JobTimeout('late'),'timeout'),(JobBudgetExceeded('large'),'budget exhausted')):
            with self.subTest(status=status), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
                source=Path(folder)/'source.pdf';make_pdf(source)
                def runner(job,emit,started):started();raise error
                result=BatchController(plan_batch([source], skip_verification=False),runner=runner).run()[0]
                self.assertEqual(result.status,status)
                recovered=plan_batch([source], skip_verification=False)[0]
                self.assertEqual(recovered.status,'ready')
                self.assertEqual(recovered.output,result.output)

    def test_stop_and_close_preserve_retry_checkpoint(self):
        for saved_status in ('timeout','budget exhausted'):
            for action in ('stop','close'):
                with self.subTest(saved_status=saved_status,action=action),\
                     tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
                    source=Path(folder)/'source.pdf';make_pdf(source);job=plan_batch([source], skip_verification=False)[0]
                    _save_job(replace(job,status=saved_status,error='saved progress'))
                    retry=plan_batch([source], skip_verification=False)[0]
                    self.assertEqual(retry.output,job.output)
                    controller=BatchController((retry,),runner=lambda *_:self.fail('launched'))
                    if action=='close':self.assertTrue(controller.request_close())
                    else:controller.request_stop();controller.run()
                    self.assertEqual(controller.jobs[0].status,'skipped');self.assertEqual(controller.launches,0)
                    record=json.loads(job.output.with_suffix('.checkpoint').joinpath('job.json').read_text())
                    self.assertEqual(record['status'],saved_status)
                    recovered=plan_batch([source], skip_verification=False)[0]
                    self.assertEqual(recovered.status,'ready');self.assertEqual(recovered.output,job.output)
                    self.assertEqual(recovered.output.with_suffix('.checkpoint'),job.output.with_suffix('.checkpoint'))

    def test_restart_recovers_valid_terminal_report_and_resumes_incomplete_job(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';make_pdf(source)
            job=plan_batch([source], skip_verification=False)[0]
            _save_job(replace(job,status='running'))
            self.assertEqual(plan_batch([source], skip_verification=False)[0].status,'ready')
            complete(job)
            recovered=plan_batch([source], skip_verification=False)[0]
            self.assertEqual(recovered.status,'no improvement')
            self.assertEqual(recovered.output,job.output)

    def test_sequential_failure_isolation_and_reports_only_result(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            sources = [Path(folder) / name for name in ("first.pdf", "bad.pdf", "last.pdf")]
            for source in sources: make_pdf(source)
            active = 0

            def runner(job, emit, started):
                nonlocal active
                self.assertEqual(active, 0); active += 1; started()
                try:
                    if job.source.name == "bad.pdf": raise RuntimeError("broken")
                    complete(job, "optimized" if job.source.name == "first.pdf" else "no improvement")
                finally: active -= 1

            results = BatchController(plan_batch(sources, skip_verification=False), runner=runner).run()
            self.assertEqual([item.status for item in results], ["optimized", "failed", "no improvement"])
            self.assertFalse(results[2].output.exists())

    def test_malformed_missing_and_mismatched_reports_fail_closed(self):
        cases = ("missing", "malformed", "source hash", "output hash", "source path")
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
                source = Path(folder) / "source.pdf"; make_pdf(source)

                def runner(job, emit, started):
                    started()
                    if case == "missing": return
                    if case == "malformed":
                        job.output.with_suffix(".json").write_text("{", encoding="utf-8")
                        job.output.with_suffix(".md").write_text("report", encoding="utf-8")
                    elif case == "source hash": complete(job, source_sha256="0" * 64)
                    elif case == "source path": complete(job, source=str(Path(folder) / "other.pdf"))
                    else: complete(job, "optimized", output_sha256="0" * 64)

                self.assertEqual(BatchController(plan_batch([source], skip_verification=False), runner=runner).run()[0].status, "failed")

    def test_stop_after_current_and_close_boundaries_skip_queue(self):
        for action in ("stop", "close"):
            with self.subTest(action=action), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
                sources = [Path(folder) / name for name in ("first.pdf", "second.pdf")]
                for source in sources: make_pdf(source)
                controller = None

                def emit(kind, value):
                    if action == "close" and kind == "result" and value.status != "skipped":
                        self.assertFalse(controller.request_close())
                    if action == "close" and kind == "boundary":
                        self.assertTrue(controller.request_close())

                def runner(job, emit_event, started):
                    self.assertFalse(controller.request_close())
                    started()
                    self.assertFalse(controller.request_close())
                    complete(job)
                    if action == "stop": controller.request_stop()

                controller = BatchController(plan_batch(sources, skip_verification=False), emit=emit, runner=runner)
                results = controller.run()
                self.assertEqual([item.status for item in results], ["no improvement", "skipped"])
                self.assertEqual(controller.launches, 1)

    def test_inspect_button_can_review_the_same_pdf_and_rejects_a_stale_report(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from viewing_copy_gui import main
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source = Path(folder) / 'source.pdf'
            pending = Path(folder) / 'pending.pdf'
            make_pdf(source)
            make_pdf(pending)
            reviews, errors = [], []

            def review(_root, text, *, can_start):
                self.assertTrue(can_start)
                reviews.append(text)
                return False

            def smoke(root):
                root.withdraw()
                try:
                    def descendants(widget):
                        for child in widget.winfo_children():
                            yield child
                            yield from descendants(child)

                    def wait_for(condition):
                        deadline = time.monotonic() + 5
                        while not condition() and time.monotonic() < deadline:
                            root.update()
                            time.sleep(.01)
                        self.assertTrue(condition(), log.get('1.0', 'end'))

                    widgets = list(descendants(root))
                    buttons = {str(child['text']): child for child in widgets if isinstance(child, ttk.Button)}
                    log = next(child for child in widgets if isinstance(child, tk.Text))
                    inspect_btn = buttons['Inspect PDF…']
                    inspection_review = buttons['Review inspected PDF…']
                    regular_review = buttons['Review and run…']
                    self.assertEqual(inspection_review.winfo_manager(), '')
                    wait_for(lambda: inspect_btn.instate(['!disabled']))
                    buttons['Choose files…'].invoke()
                    inspect_btn.invoke()

                    wait_for(lambda: inspection_review.instate(['!disabled']))
                    self.assertEqual(inspection_review.winfo_manager(), 'grid')
                    log_content = log.get('1.0', 'end')
                    self.assertIn('Drawing Opportunity Inspection', log_content)
                    self.assertIn('Status: NO SUPPORTED OPPORTUNITY', log_content)
                    self.assertIn('Explanation: Document contains no vector drawing operations.', log_content)
                    self.assertIn('Pages: 1 total', log_content)

                    inspection_review.invoke()
                    wait_for(lambda: len(reviews) == 1)
                    self.assertIn('1 page inspected, 0 with drawing opportunities.', reviews[0])
                    self.assertIn(str(source), reviews[0])
                    self.assertNotIn(str(pending), reviews[0])
                    self.assertEqual(set(Path(folder).iterdir()), {source,pending})

                    writer=PdfWriter()
                    writer.add_blank_page(width=61, height=60)
                    writer.write(source)
                    inspection_review.invoke()
                    wait_for(lambda: bool(errors))
                    self.assertIn('changed since inspection', errors[0])
                    self.assertEqual(len(reviews), 1)

                    regular_review.invoke()
                    wait_for(lambda: len(reviews) == 2)
                    self.assertIn(str(pending), reviews[1])
                    self.assertNotIn('Drawing inspection', reviews[1])
                    self.assertEqual(set(Path(folder).iterdir()), {source,pending})
                finally:
                    root.tk.call(root.protocol('WM_DELETE_WINDOW'))

            with patch.object(tk.Tk, 'mainloop', smoke), \
                 patch('viewing_copy_gui.dependency_diagnostics', return_value=()), \
                 patch('viewing_copy_gui.review_jobs', side_effect=review), \
                 patch('tkinter.messagebox.showerror', side_effect=lambda _title, message, **_kw: errors.append(message)), \
                 patch('tkinter.messagebox.askyesno', return_value=False), \
                 patch('tkinter.filedialog.askopenfilenames', return_value=(str(pending),)), \
                 patch('tkinter.filedialog.askopenfilename', return_value=str(source)):
                main()

    def test_inspection_worker_bounds_large_line_width_inventory(self):
        from unittest.mock import MagicMock, patch
        from viewing_copy_gui import inspect_in_worker

        widths=[str(index) for index in range(12_000)]
        report={'source_sha256':'1'*64,'inventory':{'local_widths':widths},
                'first_supported_subset':{},'denominator_tracking':{}}
        messages=MagicMock()
        with patch('experiment_manifest.analyze_drawing_opportunity',return_value=report):
            inspect_in_worker('generated.pdf',messages)

        messages.send.assert_called_once()
        kind,summary=messages.send.call_args.args[0]
        self.assertEqual(kind,'inspection complete')
        self.assertEqual(summary['inventory'],{
            'line_width_summary':'0, 1, 2, 3, 4, 5, 6, 7… (12,000 distinct widths)',
        })

    def test_inspect_shows_overall_progress_until_report_is_ready(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import MagicMock, patch
        from viewing_copy_gui import main
        mock_report = {
            'source_sha256': '1'*64,
            'inventory': {
                'multi_vertex_stroked_paths': 5, 'two_point_segments': 2, 'curves': 0,
                'variable_width_runs': 0, 'filled_outlines': 0, 'image_stamps': 0, 'annotations': 0,
                'raster_content': {'image_calls': 0, 'unique_images': 0},
                'line_width_summary': '0.5, 1.0, 2.5',
                'point_counts': 12, 'paint_calls': 3,
            },
            'first_supported_subset': {
                'status': 'supported drawing opportunity',
                'explanation': 'Opaque constant-width vector strokes found.',
                'skip_reasons': {'device_dependent_hairlines': 0},
            },
            'denominator_tracking': {
                'total_pages': 2, 'pages_with_supported_opportunity': 1,
                'pages_raster_only': 0, 'pages_already_efficient': 0, 'pages_unsupported_or_no_op': 1,
            },
        }
        start_pages = threading.Event()
        finish_pages = threading.Event()
        finish_report = threading.Event()

        def inspection_events():
            if not start_pages.wait(5):
                raise RuntimeError('Inspection test did not start the page scan.')
            yield 'inspection progress', (0, 2)
            yield 'inspection progress', (1, 2)
            if not finish_pages.wait(5):
                raise RuntimeError('Inspection test did not finish the page scan.')
            yield 'inspection progress', (2, 2)
            if not finish_report.wait(5):
                raise RuntimeError('Inspection test did not finish the report.')
            yield 'inspection complete', mock_report

        worker, messages = MagicMock(), MagicMock()
        worker.is_alive.return_value = False
        messages.recv.side_effect = inspection_events()

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'drawing.pdf'
            make_pdf(source)
            def smoke(root):
                root.withdraw()
                try:
                    def descendants(widget):
                        for child in widget.winfo_children():
                            yield child
                            yield from descendants(child)

                    deadline = time.monotonic() + 3
                    inspect_btn = None
                    while time.monotonic() < deadline:
                        root.update(); time.sleep(0.01)
                        inspect_btn = next((child for child in descendants(root)
                                           if isinstance(child, ttk.Button) and 'Inspect PDF' in str(child['text'])), None)
                        if inspect_btn and inspect_btn.instate(['!disabled']):
                            break
                    log = next(child for child in descendants(root) if isinstance(child, tk.Text))
                    bar = next(child for child in descendants(root) if isinstance(child, ttk.Progressbar))
                    inspect_btn.invoke()
                    self.assertEqual(str(bar['mode']), 'indeterminate')
                    self.assertEqual(float(bar['maximum']), 100)
                    start_pages.set()
                    deadline = time.monotonic() + 3
                    while time.monotonic() < deadline:
                        root.update(); time.sleep(0.01)
                        if 'Inspecting page 2 of 2' in root.title():
                            break
                    self.assertEqual(str(bar['mode']), 'determinate')
                    self.assertEqual(float(bar['maximum']), 100)
                    self.assertIn('Inspecting page 2 of 2', root.title())
                    midpoint = float(bar['value'])
                    self.assertTrue(0 < midpoint < 100)
                    labels = [root.getvar(str(child['textvariable'])) for child in descendants(root)
                              if isinstance(child, ttk.Label) and child['textvariable']]
                    self.assertIn(f'Overall inspection · {int(midpoint)}% (approx.)', labels)
                    self.assertTrue(any(label.startswith('Inspection elapsed: ') for label in labels))
                    finish_pages.set()
                    deadline = time.monotonic() + 3
                    while time.monotonic() < deadline:
                        root.update(); time.sleep(0.01)
                        if 'Finishing drawing inspection' in root.title():
                            break
                    self.assertIn('Finishing drawing inspection', root.title())
                    self.assertTrue(midpoint < float(bar['value']) < 100)
                    self.assertNotIn('Drawing Opportunity Inspection', log.get('1.0', 'end'))
                    finish_report.set()
                    deadline = time.monotonic() + 3
                    while time.monotonic() < deadline:
                        root.update(); time.sleep(0.01)
                        if 'Declared line widths: 0.5, 1.0, 2.5' in log.get('1.0', 'end'):
                            break
                    log_content = log.get('1.0', 'end')
                    self.assertIn('Declared line widths: 0.5, 1.0, 2.5', log_content)
                    self.assertIn('Status: SUPPORTED DRAWING OPPORTUNITY', log_content)
                    self.assertEqual(float(bar['value']), 100)
                    self.assertTrue(inspect_btn.instate(['!disabled']))
                finally:
                    start_pages.set()
                    finish_pages.set()
                    finish_report.set()
                    root.tk.call(root.protocol('WM_DELETE_WINDOW'))

            with patch.object(tk.Tk, 'mainloop', smoke), \
                 patch('viewing_copy_gui.dependency_diagnostics', return_value=()), \
                 patch('tkinter.filedialog.askopenfilename', return_value=str(source)), \
                 patch('viewing_copy_gui.start_inspection', return_value=(worker,messages)):
                main()


if __name__ == "__main__":
    unittest.main()
