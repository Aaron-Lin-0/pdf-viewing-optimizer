"""Accessible Windows picker for sequential viewing-copy jobs."""

import multiprocessing
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
if str(ROOT / 'tools') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tools'))

from bitmap_preview import bitmap_preview_dialog

from batch_workflow import (BatchController, NoteOptions, NOTE_WIDTH_LABELS, OPTIMIZER_LABELS, PAPER_LABELS, PROFILE_LABELS, confirmation_text, dependency_diagnostics,
                            dependency_report, plan_batch, resource_summary, system_resources)

STAGE_PROGRESS = {
    'quick input checks': (2, 5),
    'qpdf preflight': (5, 10),
    'Rust backend preflight': (10, 10),
    'renderer and policy context': (10, 18),
    'verify current-revision snapshot': (18, 21),
    'exact inlining, deduplication and cleanup': (21, 30),
    'pack transformed copy': (30, 36),
    'try Rust packing': (30, 41),
    'verify lossless packing': (36, 41),
    'quick compression': (18, 41),
    'qpdf validity check': (41, 45),
    'lossless graph verification': (45, 95),
    'verify preserved content on every page': (45, 67),
    'PDF.js appearance on every page': (67, 86),
    'high-resolution and print verification': (86, 97),
    'renderer preflight': (2, 8),
    'parallel candidate generation': (8, 15),
    'source browser viability': (58, 68),
    'balanced performance timing': (68, 80),
    'study input checks': (2, 10),
    'study current-revision snapshot': (10, 18),
    'study drawing checks': (18, 24),
    'study writer preparation': (24, 26),
    'study rasterization': (26, 70),
    'study packing': (70, 75),
    'study saved verification': (75, 95),
    'publication': (98, 99),
}
VERIFIED_PAGES = re.compile(
    r'(?:Verified vector content/navigation/appearance|PDF\.js appearance verified|Study input objects scanned|'
    r'Study drawing pages checked|Study pages rasterized|Study pages verified): (\d+)/(\d+)')


def stage_progress(stage, previous, input_kind='pdf'):
    if input_kind == 'note':
        stages={'note inspection':(0,10),'note conversion':(10,30),'note bookmarks':(30,35),
                'note optimization':(35,40),'note publication':(98,99)}
        if stage in stages:return stages[stage]
        low,high=stage_progress(stage,0)
        return 40+low*.55,40+high*.55
    if stage.startswith(('candidate generation: ', 'preservation verification: ')):
        # Thorough can try an unknown number of candidates before timing.
        start=max(previous,8)
        return start+max(0,58-start)*.08, start+max(0,58-start)*.2
    if stage.startswith('final acceptance: '):
        start=max(previous,80)
        return start+max(0,97-start)*.08, start+max(0,97-start)*.6
    return STAGE_PROGRESS.get(stage,(min(98,previous+2),min(99,previous+4)))


def verified_page_fraction(line):
    match=VERIFIED_PAGES.fullmatch(line)
    if match:
        done,total=map(int,match.groups())
        if 0<done<=total:return done/total


def progress_text(completed, total):
    return 'No batch running' if not total else f'{completed} of {total} files complete'


def inspect_in_worker(source, messages):
    with messages:
        try:
            from experiment_manifest import analyze_drawing_opportunity
            report=analyze_drawing_opportunity(source,progress=lambda done,total:
                messages.send(('inspection progress',(done,total))))
            summary={key:report[key] for key in ('source_sha256','inventory','first_supported_subset','denominator_tracking')}
            inventory=summary['inventory']
            widths=inventory.pop('local_widths')
            # Long wrapped lines can stall the activity log after the scan finishes.
            preview=', '.join(str(width) for width in widths[:8])
            if len(widths)>8 or len(preview)>160:
                preview=f'{preview[:160]}… ({len(widths):,} distinct widths)'
            inventory['line_width_summary']=preview or 'none'
            messages.send(('inspection complete',summary))
        except Exception as exc:
            messages.send(('inspection failed',str(exc)))


def start_inspection(source):
    context=multiprocessing.get_context('spawn')
    receive,send=context.Pipe(duplex=False)
    process=context.Process(target=inspect_in_worker,args=(source,send),daemon=True)
    try:
        process.start()
    except BaseException:
        receive.close()
        raise
    finally:
        send.close()
    return process,receive


def collect_pdf_paths(pick,add_more=None):
    selected=[]
    while True:
        batch=pick()
        if not batch:return tuple(selected)
        selected.extend(batch)
        if add_more is None or not add_more(len(selected)):return tuple(selected)


def append_activity(log, text, heading=False):
    follow_tail=log.yview()[1]>=1.0 and not log.tag_ranges('sel')
    log.configure(state='normal')
    log.insert('end',text+'\n',('heading',) if heading else ())
    log.configure(state='disabled')
    if follow_tail:log.see('end')


def review_jobs(parent, text, *, can_start=True):
    return batch_dialog(parent, text, can_start=can_start)


def register_file_drop(root, receive):
    from ctypes import WinDLL, WINFUNCTYPE, c_size_t, c_ssize_t, create_unicode_buffer
    from ctypes.wintypes import BOOL, HANDLE, HWND, LPARAM, LPWSTR, UINT, WPARAM

    shell, controls, user = WinDLL('shell32'), WinDLL('comctl32'), WinDLL('user32')
    callback_type = WINFUNCTYPE(c_ssize_t, HWND, UINT, WPARAM, LPARAM, c_size_t, c_size_t)
    user.GetParent.argtypes, user.GetParent.restype = (HWND,), HWND
    controls.SetWindowSubclass.argtypes = (HWND, callback_type, c_size_t, c_size_t)
    controls.RemoveWindowSubclass.argtypes = (HWND, callback_type, c_size_t)
    controls.SetWindowSubclass.restype = controls.RemoveWindowSubclass.restype = BOOL
    controls.DefSubclassProc.argtypes = (HWND, UINT, WPARAM, LPARAM)
    controls.DefSubclassProc.restype = c_ssize_t
    shell.DragAcceptFiles.argtypes, shell.DragAcceptFiles.restype = (HWND, BOOL), None
    shell.DragQueryFileW.argtypes, shell.DragQueryFileW.restype = (HANDLE, UINT, LPWSTR, UINT), UINT
    shell.DragFinish.argtypes, shell.DragFinish.restype = (HANDLE,), None

    @callback_type
    def on_message(window, message, wparam, lparam, subclass_id, _data):
        if message == 0x0233:  # WM_DROPFILES
            try:
                paths = []
                for index in range(shell.DragQueryFileW(wparam, 0xFFFFFFFF, None, 0)):
                    path = create_unicode_buffer(shell.DragQueryFileW(wparam, index, None, 0) + 1)
                    if shell.DragQueryFileW(wparam, index, path, len(path)):
                        paths.append(path.value)
                receive(tuple(paths))
            finally:
                shell.DragFinish(wparam)
            return 0
        if message == 0x0082:  # WM_NCDESTROY
            shell.DragAcceptFiles(window, False)
            controls.RemoveWindowSubclass(window, on_message, subclass_id)
        return controls.DefSubclassProc(window, message, wparam, lparam)

    # Tk owns an inner HWND. Explorer targets its top-level wrapper.
    root.update_idletasks()
    window = user.GetParent(root.winfo_id())
    if not window or not controls.SetWindowSubclass(window, on_message, 1, 0):
        return None
    shell.DragAcceptFiles(window, True)
    return on_message


def batch_dialog(parent, text, *, jobs=None, can_start=True):
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import messagebox, ttk

    reviewing=jobs is None
    heading='Review batch' if reviewing else 'Batch complete'
    dialog=tk.Toplevel(parent);dialog.withdraw();dialog.title(heading);dialog.minsize(620,360)
    dialog.transient(parent);dialog.columnconfigure(0,weight=1);dialog.rowconfigure(1,weight=1)
    ttk.Label(dialog,text=heading,style='Section.TLabel').grid(row=0,column=0,sticky='w',padx=16,pady=(16,8))
    body=ttk.Frame(dialog);body.grid(row=1,column=0,sticky='nsew',padx=16);body.columnconfigure(0,weight=1);body.rowconfigure(0,weight=1)
    paths=tk.Text(body,wrap='word',height=18,takefocus=True,font='TkDefaultFont',padx=12,pady=10,spacing3=2,
                  relief='flat',highlightthickness=1,highlightbackground='#d6deea')
    scroll=ttk.Scrollbar(body,orient='vertical',command=paths.yview)
    paths.configure(yscrollcommand=scroll.set);paths.grid(row=0,column=0,sticky='nsew');scroll.grid(row=0,column=1,sticky='ns')
    bold=tkfont.nametofont('TkDefaultFont').copy();bold.configure(weight='bold')
    paths.tag_configure('heading',font=bold)
    lines=text.splitlines()
    for index,line in enumerate(lines):
        file_heading=index+1<len(lines) and lines[index+1].startswith('  Source: ')
        tag=('heading',) if index==0 or file_heading or line in {
            'Run settings','Files and outputs','Verification resources'} else ()
        paths.insert('end',line+'\n',tag)
    if jobs is not None:
        def open_location(target, *, report=False, folder=False):
            try:
                windows = Path(os.environ.get('SystemRoot', r'C:\Windows'))
                if report:
                    notepad = windows / 'System32' / 'notepad.exe'
                    subprocess.Popen([str(notepad), str(target)], cwd=target.parent)
                elif folder:
                    subprocess.Popen([str(windows / 'explorer.exe'), str(target)])
                else:
                    os.startfile(str(target))
            except OSError as exc:
                messagebox.showerror('Could not open location', 'Use Copy path to find it manually.\n\n' + str(exc),
                                     parent=dialog)

        def copy_path(target, button):
            dialog.clipboard_clear()
            dialog.clipboard_append(str(target))
            button.configure(text='Copied')

        for job in jobs:
            paths.insert('end', '\n' + job.source.name + '\n', ('heading',))
            is_report = job.status == 'no improvement'
            if job.status in {'optimized', 'converted', 'unverified'}:
                outcomes = {'optimized':'Viewing copy saved.', 'converted':job.error or 'BOOX note converted.',
                            'unverified':'Unverified PDF saved. Compare it with the original before use.'}
                outcome = outcomes[job.status]
                if job.input_kind == 'pdf':
                    try:
                        original_size, copy_size = job.source.stat().st_size, job.output.stat().st_size
                    except OSError:
                        pass
                    else:
                        difference = copy_size - original_size
                        change = f'{abs(difference) / original_size:.1%} {"smaller" if difference < 0 else "larger"}' if original_size and difference else 'same size'
                        outcome += f' {copy_size:,} bytes ({change}).'
                if job.profile == 'bitmap' and job.input_kind == 'pdf':
                    outcome += ' Compare the copy with the original before studying.'
                target = job.output
            elif is_report:
                outcome = 'Keep using the original. ' + (job.error or 'No copy met the selected mode’s checks.')
                target = job.output.with_suffix('.md')
            else:
                outcome = f'{job.status.capitalize()}. Keep using the original.'
                if job.error:
                    outcome += '\n' + job.error
                target = None
            paths.insert('end', outcome + '\n')
            if target is not None:
                paths.insert('end', str(target) + '\n')
                actions = ttk.Frame(paths)
                if os.name == 'nt':
                    if is_report:
                        ttk.Button(actions, text='Open report',
                                   command=lambda target=target: open_location(target, report=True)).pack(side='left')
                    else:
                        ttk.Button(actions, text='Open PDF',
                                   command=lambda target=target: open_location(target)).pack(side='left')
                        ttk.Button(actions, text='Open folder',
                                   command=lambda folder=target.parent: open_location(folder, folder=True)).pack(side='left', padx=(6, 0))
                copy_button = ttk.Button(actions, text='Copy path')
                copy_button.configure(command=lambda target=target, button=copy_button: copy_path(target, button))
                copy_button.pack(side='left', padx=(6, 0))
                paths.window_create('end', window=actions)
                paths.insert('end', '\n')
    paths.configure(state='disabled')
    controls=ttk.Frame(dialog);controls.grid(row=2,column=0,sticky='e',padx=16,pady=16)
    accepted={'value':False}
    def finish(value):accepted['value']=value;dialog.destroy()
    close_button = ttk.Button(controls, text='Back to settings' if reviewing else 'Close',
                              command=lambda:finish(False))
    close_button.grid(row=0, column=0)
    primary = close_button
    if reviewing and can_start:
        primary = ttk.Button(controls, text='Start batch', style='Primary.TButton', underline=0, command=lambda:finish(True))
        primary.grid(row=0, column=1, padx=(8,0))
        dialog.bind('<Alt-s>',lambda _event:finish(True))
    dialog.bind('<Escape>',lambda _event:finish(False))
    dialog.protocol('WM_DELETE_WINDOW',lambda:finish(False))
    dialog.geometry(f'+{parent.winfo_x()+28}+{parent.winfo_y()+28}')
    dialog.deiconify();dialog.grab_set();primary.focus_set();parent.wait_window(dialog)
    return accepted['value']


def _export_theme(root):
    """Use named styles so the picker, review and results share the same controls."""
    from tkinter import ttk
    import tkinter.font as tkfont

    style = ttk.Style(root)
    if os.name == 'nt':
        # Keep the user's native theme and system colors in high contrast mode.
        import ctypes
        flags = (ctypes.c_uint32 * 4)(16, 0, 0, 0)
        if ctypes.windll.user32.SystemParametersInfoW(0x0042, 16, ctypes.byref(flags), 0) and flags[1] & 1:
            return
    if 'clam' in style.theme_names():
        style.theme_use('clam')
    base = tkfont.nametofont('TkDefaultFont')
    if os.name == 'nt':
        base.configure(family='Segoe UI', size=10)
    family = base.actual('family')
    text, muted, border = '#18273d', '#52647c', '#d6deea'
    blue, page, white = '#215aca', '#f3f6fb', '#ffffff'
    root.configure(background=page)
    style.configure('.', font='TkDefaultFont', foreground=text, background=white,
                    bordercolor=border, darkcolor=border, lightcolor=white, focuscolor=blue)
    style.configure('Page.TFrame', background=page)
    style.configure('Card.TFrame', borderwidth=1, relief='solid', bordercolor=border)
    style.configure('Title.TLabel', background=page, font=(family, 17, 'bold'))
    style.configure('Section.TLabel', font=(family, 12, 'bold'))
    style.configure('Hint.TLabel', foreground=muted, font=(family, 9))
    style.configure('Ready.TLabel', foreground='#11664c', font=(family, 10, 'bold'))
    style.configure('Drop.TFrame', background='#f5f8ff')
    style.configure('Drop.TLabel', background='#f5f8ff', foreground='#385c95', font=(family, 10, 'bold'))
    style.configure('TButton', font=(family, 10), padding=(10, 5), relief='solid',
                    background=white, foreground='#233955', borderwidth=1)
    style.map('TButton', background=[('disabled', '#f5f7fa'), ('pressed', '#d7e6ff'), ('active', '#ecf3ff')],
              bordercolor=[('focus', blue), ('active', '#88a7d7')],
              foreground=[('disabled', '#8795a9')], lightcolor=[('!disabled', white)],
              darkcolor=[('!disabled', white)])
    style.configure('Primary.TButton', font=(family, 10, 'bold'), padding=(18, 9), background=blue,
                    foreground=white, bordercolor=blue, focuscolor=white)
    fill = [('disabled', '#dce4f0'), ('pressed', '#123b95'), ('active', '#174ebc'), ('!disabled', blue)]
    style.map('Primary.TButton', foreground=[('disabled', '#60718c'), ('!disabled', white)],
              background=fill, lightcolor=fill, darkcolor=fill, bordercolor=fill)
    style.configure('Add.TButton', foreground=blue, font=(family, 10, 'bold'))
    soft_fill=[('disabled', '#f3f5f8'), ('pressed', '#ccdefc'), ('active', '#dbe9ff'), ('!disabled', '#eaf1ff')]
    style.map('Add.TButton', background=soft_fill, lightcolor=soft_fill, darkcolor=soft_fill,
              bordercolor=[('focus', blue), ('!disabled', '#cedffb')])
    style.configure('TCombobox', padding=(7, 5), arrowsize=14, arrowcolor=muted, bordercolor='#b9c7db')
    style.map('TCombobox', fieldbackground=[('disabled', page), ('readonly', white)],
              foreground=[('disabled', muted), ('readonly', text)],
              selectbackground=[('readonly', white)], selectforeground=[('readonly', text)],
              background=[('readonly', white)], bordercolor=[('focus', blue), ('active', '#88a7d7')])
    style.configure('TCheckbutton', padding=(0, 3), indicatormargin=(0, 1, 7, 1))
    style.map('TCheckbutton', background=[('active', white)], indicatorbackground=[('selected', '#e1ecff')])
    style.configure('Treeview', rowheight=base.metrics('linespace')+14, indent=3, background=white,
                    fieldbackground=white, borderwidth=1)
    style.configure('Treeview.Heading', font=(family, 9, 'bold'), foreground=muted,
                    background=page, padding=(7, 5), relief='flat')
    style.map('Treeview', background=[('selected', '#deebff')], foreground=[('selected', '#163f92')])
    style.configure('Vertical.TScrollbar', arrowsize=12, background='#d6dfed', troughcolor=white,
                    bordercolor=white, darkcolor=white, lightcolor=white, arrowcolor=muted)
    style.configure('Horizontal.TProgressbar', troughcolor='#e5ebf4', background=blue,
                    bordercolor='#e5ebf4', lightcolor=blue, darkcolor=blue, thickness=7)
    root.option_add('*TCombobox*Listbox.font', 'TkDefaultFont')


def main(initial_paths=()):
    import gc
    gc.collect()
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import filedialog, messagebox, ttk

    app_name='PDF Viewing Optimizer (Rust)' if os.environ.get('PDF_RUST_BACKEND') else 'PDF Viewing Optimizer'
    root=tk.Tk();root.title(app_name+' — checking setup');root.geometry('944x458')
    _export_theme(root)
    events=queue.Queue();controller=None;running=False;active_source=None;active_stage=None;setup_ready=False
    closed=False;task_token=0;poll_after=None
    setup_state = 'Checking setup…'
    profile_keys = {label: key for key, label in PROFILE_LABELS.items()}
    paper_keys = {label: key for key, label in PAPER_LABELS.items()}
    batch_total=0;batch_done=0;batch_started=None;inspection_started=None;inspection_process=None
    file_progress=stage_start=stage_end=0
    selected_paths=()
    inspected_pdf=None
    preview_window=refresh_preview=None
    bold=tkfont.nametofont('TkDefaultFont').copy();bold.configure(weight='bold')
    frame=ttk.Frame(root,padding=(20,16),style='Page.TFrame');frame.grid(sticky='nsew');root.columnconfigure(0,weight=1);root.rowconfigure(0,weight=1)
    frame.columnconfigure(0,weight=1);frame.rowconfigure(1,weight=1)
    header=ttk.Frame(frame,style='Page.TFrame')
    header.grid(row=0,column=0,sticky='ew',pady=(0,14))
    header.columnconfigure(1,weight=1)
    icon=tk.Canvas(header,width=32,height=36,highlightthickness=0,
                   background=ttk.Style(root).lookup('Page.TFrame','background'))
    icon.grid(row=0,column=0,padx=(0,9))
    icon.create_polygon(3,2,20,2,29,11,29,34,3,34,fill='#215aca')
    icon.create_polygon(20,2,20,11,29,11,fill='#bcd4ff')
    icon.create_line(9,17,23,17,fill='white',width=2)
    icon.create_line(9,22,23,22,fill='white',width=2)
    icon.create_line(9,27,18,27,fill='white',width=2)
    ttk.Label(header,text='Create viewing copies',style='Title.TLabel').grid(row=0,column=1,sticky='w')
    body=ttk.Frame(frame,style='Page.TFrame')
    body.grid(row=1,column=0,sticky='nsew')
    body.columnconfigure(0,weight=2,minsize=362);body.columnconfigure(1,weight=3);body.rowconfigure(0,weight=1)

    files=ttk.Frame(body,padding=16,style='Card.TFrame')
    files.grid(row=0,column=0,sticky='nsew',padx=(0,14))
    files.columnconfigure(0,weight=1);files.rowconfigure(1,weight=1)
    file_title=ttk.Frame(files)
    file_title.grid(row=0,column=0,columnspan=2,sticky='ew',pady=(0,12))
    ttk.Label(file_title,text='Source files',style='Section.TLabel').pack(side='left')
    selection_text=tk.StringVar()
    ttk.Label(file_title,textvariable=selection_text,style='Hint.TLabel').pack(side='right')
    file_list=ttk.Treeview(files,columns=('folder',),height=2,selectmode='extended',takefocus=True)
    file_list.heading('#0',text='File name',anchor='w');file_list.column('#0',width=185,minwidth=85)
    file_list.heading('folder',text='Folder',anchor='w');file_list.column('folder',width=115,minwidth=70)
    file_list.grid(row=1,column=0,sticky='nsew')
    file_scroll=ttk.Scrollbar(files,orient='vertical',command=file_list.yview)
    def scroll_files(first,last):
        file_scroll.set(first,last)
        if float(first) <= 0 and float(last) >= 1:
            file_scroll.grid_remove()
        elif file_list.winfo_manager():
            file_scroll.grid(row=1,column=1,sticky='ns')
    file_list.configure(yscrollcommand=scroll_files)
    empty=ttk.Frame(files,style='Drop.TFrame',cursor='hand2')
    empty.grid(row=1,column=0,columnspan=2,sticky='nsew')
    empty_center=ttk.Frame(empty,style='Drop.TFrame')
    empty_center.place(relx=.5,rely=.5,anchor='center')
    drop_color=ttk.Style(root).lookup('Drop.TFrame','background')
    upload=tk.Canvas(empty_center,width=44,height=38,highlightthickness=0,background=drop_color)
    upload.pack(pady=(0,6))
    upload.create_line(7,23,7,32,37,32,37,23,width=2,fill='#5078be',joinstyle='round')
    upload.create_line(22,25,22,5,width=2,fill='#215aca')
    upload.create_line(14,13,22,5,30,13,width=2,fill='#215aca',joinstyle='round')
    empty_hint=ttk.Label(empty_center,text='Choose PDFs or BOOX notes',style='Drop.TLabel')
    empty_hint.pack()
    file_actions=ttk.Frame(files)
    file_actions.grid(row=3,column=0,columnspan=2,sticky='ew',pady=(12,0))

    controls=ttk.Frame(body,padding=16,style='Card.TFrame')
    controls.grid(row=0,column=1,sticky='nsew')
    controls.columnconfigure(0,weight=1)
    controls.rowconfigure(5,weight=1)
    ttk.Label(controls,text='Copy settings',style='Section.TLabel').grid(row=0,column=0,sticky='w',pady=(0,12))
    resources=system_resources();worker_count=tk.IntVar(value=min(2,resources['logical_cpu_count']))
    parallel_candidates=tk.BooleanVar(value=False)
    skip_verification=tk.BooleanVar(value=True)
    profile_choice=tk.StringVar(value=PROFILE_LABELS['quick'])
    optimizer_choice=tk.StringVar(value=OPTIMIZER_LABELS['adaptive'])
    resource_text=tk.StringVar()

    details_button=ttk.Button(header,text='Show details')
    def open_notebook():
        from notebook_gui import show_notebook
        show_notebook(root)

    ttk.Button(header, text='LaTeX notebook…', command=open_notebook).grid(row=0, column=2, padx=8)
    details_button.grid(row=0,column=3,sticky='e')
    details=ttk.Frame(frame,padding=(12,9),style='Card.TFrame')
    details.columnconfigure(1,weight=1);details.rowconfigure(0,weight=1)
    detail_controls=ttk.Frame(details)
    detail_controls.grid(row=0,column=0,sticky='nw',padx=(0,16))
    tune=ttk.Frame(detail_controls)
    tune.grid(row=0,column=0,sticky='ew',pady=(0,8))
    worker_selector=ttk.Spinbox(tune,from_=1,to=resources['logical_cpu_count'],width=5,
                                textvariable=worker_count,wrap=False)
    detail_actions=ttk.Frame(detail_controls)
    detail_actions.grid(row=1,column=0,sticky='w')
    log_frame=ttk.Frame(details);log_frame.grid(row=0,column=1,sticky='nsew')
    log_frame.columnconfigure(0,weight=1);log_frame.rowconfigure(1,weight=1)
    ttk.Label(log_frame,text='Activity log',font=bold).grid(row=0,column=0,sticky='w',pady=(0,6))
    log=tk.Text(log_frame,wrap='word',height=3,width=32,state='disabled',takefocus=True,
                font='TkDefaultFont',padx=8,pady=6,spacing3=2,relief='flat',highlightthickness=1,
                highlightbackground='#d6deea')
    log.tag_configure('heading',font=bold)
    scroll=ttk.Scrollbar(log_frame,orient='vertical',command=log.yview)
    log.configure(yscrollcommand=scroll.set);log.grid(row=1,column=0,sticky='nsew');scroll.grid(row=1,column=1,sticky='ns')

    def fit_window():
        root.update_idletasks()
        root.minsize(max(780,root.winfo_reqwidth()),max(400,root.winfo_reqheight()))

    def show_details(visible):
        if visible:
            details.grid(row=2,column=0,sticky='nsew',pady=(12,0))
        else:
            if root.focus_get() in (log,review_inspected_button,setup_button,inspect_button,worker_selector,
                                    optimizer_selector,parallel_selector):
                details_button.focus_set()
            details.grid_remove()
        details_button.configure(text='Hide details' if visible else 'Show details')
        fit_window()

    details_button.configure(command=lambda:show_details(not details.winfo_manager()))

    footer=ttk.Frame(frame,padding=(16,11),style='Card.TFrame')
    footer.grid(row=4,column=0,sticky='ew',pady=(14,0));footer.columnconfigure(0,weight=1)
    current=tk.StringVar(value='Checking setup…')
    current_label=ttk.Label(footer,textvariable=current,wraplength=690,font=bold)
    current_label.grid(row=0,column=0,sticky='ew',pady=(0,4))
    save_hint=ttk.Label(footer,text='Copies are saved beside the originals. Review shows the exact paths.',style='Hint.TLabel')
    save_hint.grid(row=1,column=0,sticky='w')
    progress_row=ttk.Frame(footer);progress_row.grid(row=1,column=0,sticky='ew');progress_row.columnconfigure(0,weight=1)
    progress_row.bind('<Map>',lambda _event:save_hint.grid_remove())
    progress_row.bind('<Unmap>',lambda _event:save_hint.grid())
    progress_status=tk.StringVar(value=progress_text(0,0));ttk.Label(progress_row,textvariable=progress_status).grid(row=0,column=0,sticky='w',pady=(0,3))
    elapsed_status=tk.StringVar(value='Total elapsed: 0:00:00')
    elapsed_label=ttk.Label(progress_row,textvariable=elapsed_status)
    elapsed_label.grid(row=0,column=1,sticky='e',pady=(0,3),padx=(8,0))
    progress=ttk.Progressbar(progress_row,mode='determinate',maximum=1,value=0)
    progress.grid(row=1,column=0,columnspan=2,sticky='ew')
    actions=ttk.Frame(footer);actions.grid(row=0,column=1,rowspan=2,sticky='e',padx=(16,0))

    def update_resources(*_args):
        profile = profile_keys[profile_choice.get()]
        if profile == 'quick':
            resource_text.set('Keeps searchable text, vector detail and editable annotations.')
        elif profile == 'bitmap':
            resource_text.set('Image pages limit zoom and print detail. The copy can be larger.')
        elif skip_verification.get():
            resource_text.set('Runs the selected optimizer once.')
        else:
            resource_text.set('Compares viewing speed. Requires Firefox or Zen.')
        if profile == 'thorough' and not skip_verification.get():
            try:
                workers = worker_count.get()
            except tk.TclError:
                worker_hint.set('')
                return
            worker_hint.set(resource_summary(workers, resources, compact=True))
        else:
            worker_hint.set('')
    worker_hint=tk.StringVar()
    worker_count.trace_add('write',update_resources)

    def set_status(text):
        current.set(text);root.title(app_name+' — '+text[:80])
        current_label.configure(style='Ready.TLabel' if text in ('Ready','Complete') else 'TLabel')

    def update_progress():
        value=batch_done+file_progress/100
        progress.configure(value=value)
        label=progress_text(batch_done,batch_total)
        if batch_total:
            percent=int(100*value/batch_total)
            label+=f'  ·  {percent}%'+(' (approx.)' if batch_done<batch_total else '')
        progress_status.set(label)

    def start_checking(label):
        progress_row.grid()
        elapsed_label.grid_remove()
        progress.stop()
        progress.configure(mode='indeterminate', maximum=100, value=0)
        progress_status.set(label)
        progress.start(80)

    def finish_checking():
        progress.stop()
        progress.configure(mode='determinate', maximum=max(1, batch_total))
        update_progress()
        progress_row.grid_remove()

    def write(text, heading=False):
        append_activity(log,text,heading)

    def enable_inputs(enabled):
        if not enabled:
            dismiss_preview()
        choose_button.configure(state='normal' if enabled else 'disabled')
        clear_button.configure(state='normal' if enabled and selected_paths else 'disabled')
        inspect_button.configure(state='normal' if enabled else 'disabled')
        review_button.configure(state='normal' if enabled and selected_paths else 'disabled')
        review_inspected_button.configure(state='normal' if enabled and inspected_pdf else 'disabled')
        if inspected_pdf:review_inspected_button.grid()
        else:review_inspected_button.grid_remove()
        study_paper_selector.configure(state='readonly' if enabled else 'disabled')
        study_dpi_selector.configure(state='readonly' if enabled else 'disabled')
        study_text_selector.configure(state='normal' if enabled else 'disabled')
        preview_button.configure(state='normal' if enabled and preview_sources() else 'disabled')
        verification_toggle.configure(state='normal' if enabled else 'disabled')
        for widget in note_widgets:
            widget.configure(state='normal' if enabled else 'disabled')
        if enabled:update_note_controls()

    def check_setup(show_dialog=True):
        nonlocal setup_ready,task_token
        if closed or running or setup_button.instate(['disabled']):return
        task_token+=1;token=task_token
        setup_ready=False
        profile = profile_keys[profile_choice.get()]
        set_status('Checking setup…');setup_button.configure(state='disabled');enable_inputs(False)
        start_checking('Checking setup…')
        profile_selector.configure(state='disabled');optimizer_selector.configure(state='disabled')
        worker_selector.configure(state='disabled');parallel_selector.configure(state='disabled')
        def work():
            try:events.put(('setup complete',(token,show_dialog,dependency_diagnostics(profile))))
            except Exception as exc:events.put(('setup failed',(token,show_dialog,exc)))
        threading.Thread(target=work,daemon=True).start()

    def inspect_pdf():
        nonlocal task_token,inspection_started,inspection_process,inspected_pdf
        if not setup_ready:
            messagebox.showerror('Setup needs attention','Run Check setup and follow the listed fix before inspecting PDFs.',parent=root)
            return
        selected=filedialog.askopenfilename(parent=root,title="Choose PDF to inspect drawing opportunities",
                                            filetypes=(("PDF files","*.pdf"),))
        if not selected:return
        inspected_pdf=None
        task_token+=1;token=task_token
        set_status('Inspecting drawing opportunities…')
        inspection_started=time.monotonic()
        elapsed_status.set('Inspection elapsed: 00:00:00')
        progress_row.grid()
        elapsed_label.grid()
        progress_status.set('Overall inspection · Opening and checking PDF…')
        progress.configure(mode='indeterminate',maximum=100,value=0)
        progress.start(80)
        write(f"\nInspecting drawing opportunities: {selected}…")
        enable_inputs(False);setup_button.configure(state='disabled')
        profile_selector.configure(state='disabled')
        optimizer_selector.configure(state='disabled');worker_selector.configure(state='disabled')
        parallel_selector.configure(state='disabled')
        def work(process,messages):
            with messages:
                try:
                    while True:
                        kind,value=messages.recv()
                        if kind!='inspection progress':break
                        events.put((kind,(token,*value)))
                except (EOFError,OSError):
                    kind,value='inspection failed','The inspection worker exited before returning a report.'
            process.join()
            events.put((kind,(token,selected,value)))
        try:
            inspection_process,messages=start_inspection(selected)
        except OSError as exc:
            events.put(('inspection failed',(token,selected,exc)))
            return
        threading.Thread(target=work,args=(inspection_process,messages),daemon=True).start()

    def finish_inspection(success):
        nonlocal inspection_started,inspection_process
        elapsed=time.monotonic()-inspection_started
        elapsed_status.set(f'Inspection elapsed: {time.strftime("%H:%M:%S",time.gmtime(elapsed))}')
        inspection_started=None;inspection_process=None
        progress.stop()
        progress.configure(mode='determinate',value=100 if success else 0)
        progress_status.set('Overall inspection · 100% complete' if success else 'Inspection failed')
        setup_button.configure(state='normal');profile_selector.configure(state='readonly');update_optimizer_controls()
        enable_inputs(setup_ready)

    def update_file_list():
        file_list.delete(*file_list.get_children())
        for index, path in enumerate(map(Path, selected_paths)):
            folder=path.parent.name or str(path.parent)
            file_list.insert('','end',iid=str(index),text=path.name,values=(folder,))
        count=len(selected_paths)
        selection_text.set(f'{count} {"file" if count==1 else "files"} selected' if count else '')
        if count:
            empty.grid_remove()
            file_list.grid()
            clear_button.pack(side='right')
        else:
            file_list.grid_remove()
            file_scroll.grid_remove()
            clear_button.pack_forget()
            empty.grid()

    def copy_file_paths(_event):
        paths='\n'.join(selected_paths[int(item)] for item in file_list.selection())
        if paths:
            root.clipboard_clear()
            root.clipboard_append(paths)
        return 'break'

    file_list.bind('<Control-c>',copy_file_paths)
    def remove_files(_event):
        if clear_button.instate(['!disabled']) and file_list.selection():
            removed = set(map(int, file_list.selection()))
            select_paths(path for i,path in enumerate(selected_paths) if i not in removed)
            file_list.focus_set()
        return 'break'
    file_list.bind('<Delete>',remove_files)

    def select_paths(paths):
        nonlocal selected_paths
        dismiss_preview()
        selected_paths=tuple(dict.fromkeys(map(os.fspath,paths)))
        count=len(selected_paths)
        update_file_list()
        if count:
            write('\nSelected files',heading=True)
            write('\n'.join(selected_paths))
        update_note_controls()
        enable_inputs(setup_ready)
        fit_window()
        if setup_ready:(review_button if count else choose_button).focus_set()

    def choose():
        if not setup_ready:
            messagebox.showerror('Setup needs attention','Run Check setup and follow the listed fix before selecting PDFs.',parent=root)
            return
        selected=collect_pdf_paths(lambda:filedialog.askopenfilenames(
            parent=root,title="Choose PDFs or BOOX notes to add",
            filetypes=(("PDF and BOOX files","*.pdf *.note"),("PDF files","*.pdf"),("BOOX notes","*.note"))))
        if selected:select_paths((*selected_paths, *selected))

    def plan_selected(inspection=None):
        nonlocal task_token
        selected=selected_paths
        inspected_hash=inspection_summary=None
        if inspection:
            path,inspected_hash,inspection_summary=inspection
            selected=(path,)
        if not selected or not setup_ready:
            return
        profile=profile_keys[profile_choice.get()]
        optimizer='adaptive' if profile in ('quick','bitmap') else {label:key for key,label in OPTIMIZER_LABELS.items()}[optimizer_choice.get()]
        unchecked=skip_verification.get()
        workers=None
        if profile=='thorough' and not unchecked and any(Path(p).suffix.lower()!='.note' for p in selected):
            try:workers=worker_count.get()
            except tk.TclError:
                messagebox.showerror('Verification workers',f'Choose a whole number from 1 through {resources["logical_cpu_count"]}.',parent=root)
                return
            if not 1<=workers<=resources['logical_cpu_count']:
                messagebox.showerror('Verification workers',f'Choose a whole number from 1 through {resources["logical_cpu_count"]}.',parent=root)
                return
        parallel=profile=='thorough' and not unchecked and optimizer=='adaptive' and parallel_candidates.get()
        try:
            options = NoteOptions({label:key for key,label in NOTE_WIDTH_LABELS.items()}[note_mode.get()], note_width.get()+note_unit.get(), float(note_scale.get()) if {label:key for key,label in NOTE_WIDTH_LABELS.items()}[note_mode.get()]=='scale' else 1.0, note_bookmarks.get(), note_optimize.get()) if any(Path(p).suffix.lower()=='.note' for p in selected) else NoteOptions()
            options.validate()
        except (ValueError, tk.TclError) as exc:
            messagebox.showerror('BOOX settings',str(exc),parent=root)
            return
        paper, dpi, flatten_text = bitmap_options()
        flatten_text = profile=='bitmap' and flatten_text
        converter = note_renderer.get() or None
        task_token+=1;token=task_token
        set_status('Inspecting selected files…');enable_inputs(False);setup_button.configure(state='disabled')
        start_checking('Preparing file checks…')
        profile_selector.configure(state='disabled');optimizer_selector.configure(state='disabled')
        worker_selector.configure(state='disabled');parallel_selector.configure(state='disabled')
        def work():
            checked = 0

            def checking(path):
                nonlocal checked
                checked += 1
                events.put(('planning progress', (token, checked, len(selected), str(path))))

            def checked_pages(_path, done, total):
                events.put(('planning pages', (token, checked, len(selected), done, total)))

            try:
                jobs=plan_batch(selected,optimizer,profile,checking,
                                note_options=options,renderer=converter,study_paper=paper,study_dpi=dpi,
                                study_flatten_text=flatten_text,page_progress=checked_pages,skip_verification=unchecked)
                if inspection and jobs[0].source_sha256 and jobs[0].source_sha256!=inspected_hash:
                    raise ValueError('The PDF changed since inspection. Inspect it again to use an updated report.')
                if profile=='thorough' and not unchecked and any(j.input_kind=='pdf' for j in jobs):
                    blockers=[r for r in dependency_diagnostics(profile) if not r['ok'] and not r['optional']]
                    if blockers:
                        from dataclasses import replace
                        jobs=tuple(replace(j,status='rejected',error=dependency_report(blockers)) if j.input_kind=='pdf' else j for j in jobs)
                events.put(('planning complete',(token,jobs,workers,parallel,inspection_summary)))
            except Exception as exc:events.put(('planning failed',(token,exc)))
        threading.Thread(target=work,daemon=True).start()

    def show_results(jobs):
        labels = {"optimized": "Copies saved", "converted": "Notes converted", "unverified": "Unverified PDFs saved", "no improvement": "Reports only",
                  "failed": "Failed", "timeout": "Timed out", "budget exhausted": "Over budget",
                  "rejected": "Rejected", "skipped": "Skipped"}
        counts = [f"{label}: {count}" for status, label in labels.items()
                  if (count := sum(job.status == status for job in jobs))]
        summary = "\n".join(counts)
        write("\nBatch complete", heading=True)
        write(summary)
        batch_dialog(root, summary, jobs=jobs)

    def review_planned(jobs,workers,parallel,inspection_summary):
        nonlocal controller,running,active_source,active_stage,batch_total,batch_done,batch_started
        nonlocal selected_paths,file_progress
        ready = any(job.status == 'ready' for job in jobs)
        finished = not ready and any(job.status in {'optimized', 'converted', 'unverified', 'no improvement', 'failed'} for job in jobs)
        if finished:
            show_results(jobs)
            accepted = False
        else:
            text=confirmation_text(jobs,workers,resources,parallel)
            if inspection_summary and jobs[0].source_sha256:
                text=f'Drawing inspection\n{inspection_summary}\n\n{text}'
            accepted=review_jobs(root,text,can_start=ready)
        setup_button.configure(state='normal');profile_selector.configure(state='readonly');update_optimizer_controls()
        enable_inputs(setup_ready)
        if not accepted or not ready:
            write("Selection kept. Adjust settings and review again when ready.")
            set_status(setup_state)
            (review_inspected_button if inspection_summary else review_button).focus_set()
            return
        controller = BatchController(jobs, lambda *event: events.put(event),verification_workers=workers,
                                     parallel_candidates=parallel)
        if not inspection_summary:
            selected_paths=()
            update_file_list()
            notes_panel.grid_remove()
        running=True;active_source=None;active_stage=None;batch_done=0;batch_started=time.monotonic();elapsed_status.set('Total elapsed: 0:00:00')
        batch_total=sum(job.status=='ready' for job in jobs)
        file_progress=0
        progress.configure(maximum=batch_total);update_progress()
        progress_row.grid()
        elapsed_label.grid()
        enable_inputs(False);setup_button.configure(state='disabled');stop_button.configure(state='normal')
        review_button.grid_remove();stop_button.grid()
        stop_button.focus_set()
        worker_selector.configure(state='disabled')
        optimizer_selector.configure(state='disabled')
        profile_selector.configure(state='disabled')
        parallel_selector.configure(state='disabled')
        write(f"Reviewed {len(jobs)} unique file(s).")

        def work():
            results = controller.run()
            events.put(("complete", results))

        threading.Thread(target=work, daemon=True).start()

    def stop():
        if controller and running:
            controller.request_stop()
            stop_button.configure(state="disabled")
            write("Stop requested; the current file will finish and queued files will be skipped.")

    def poll():
        nonlocal running,active_source,active_stage,batch_done,batch_started,setup_ready,setup_state,poll_after
        nonlocal file_progress,stage_start,stage_end,inspected_pdf
        try:
            # Let Windows process input and repaint between bursts of worker output.
            deadline=time.monotonic()+.025
            while time.monotonic()<deadline:
                kind, value = events.get_nowait()
                try:
                    if kind == 'file drop':
                        token, paths = value
                        if token != task_token or closed or running or (setup_ready and choose_button.instate(['disabled'])):
                            continue
                        supported = tuple(path for path in paths if Path(path).suffix.lower() in ('.pdf', '.note'))
                        if supported:
                            select_paths((*selected_paths, *supported))
                        if len(supported) != len(paths):
                            write('Drop PDF or BOOX note files.')
                    elif kind == 'setup complete':
                        token,show_dialog,rows=value
                        if token!=task_token or closed:continue
                        finish_checking()
                        report=dependency_report(rows);write('\nSetup check',heading=True);write(report)
                        blockers=[row for row in rows if not row['ok'] and not row['optional']]
                        setup_ready = all(row.get('thorough_only') for row in blockers)
                        if not setup_ready:
                            setup_state = 'Setup needs attention'
                        elif blockers:
                            setup_state = 'Thorough needs setup. Switch to Direct or check setup for details.'
                        else:
                            setup_state = 'Ready'
                        setup_button.configure(state='normal')
                        profile_selector.configure(state='readonly');update_optimizer_controls()
                        enable_inputs(setup_ready and not running)
                        set_status(setup_state)
                        if blockers:show_details(True)
                        if show_dialog:(messagebox.showerror if blockers else messagebox.showinfo)('Setup check',report,parent=root)
                    elif kind == 'setup failed':
                        token,show_dialog,error=value
                        if token!=task_token or closed:continue
                        finish_checking()
                        setup_ready=False;setup_button.configure(state='normal');profile_selector.configure(state='readonly')
                        enable_inputs(False)
                        setup_state = 'Setup needs attention'
                        update_optimizer_controls();set_status(setup_state)
                        write('Setup check failed: '+str(error))
                        show_details(True)
                        if show_dialog:messagebox.showerror('Setup check',str(error),parent=root)
                    elif kind == 'planning progress':
                        token,index,total,path=value
                        if token==task_token and not closed:
                            progress_status.set(f'Checking file {index} of {total}')
                            set_status('Checking '+Path(path).name)
                    elif kind == 'planning pages':
                        token,index,total,done,pages=value
                        if token==task_token and not closed:
                            progress_status.set(f'Checking file {index} of {total} · {done}/{pages} drawing pages checked')
                    elif kind == 'planning complete':
                        token,jobs,workers,parallel,inspection_summary=value
                        if token!=task_token or closed:continue
                        finish_checking()
                        review_planned(jobs,workers,parallel,inspection_summary)
                    elif kind == 'planning failed':
                        token,error=value
                        if token!=task_token or closed:continue
                        finish_checking()
                        setup_button.configure(state='normal');profile_selector.configure(state='readonly');update_optimizer_controls()
                        enable_inputs(setup_ready)
                        set_status('Selection failed');write('Selection failed: '+str(error));messagebox.showerror('Selection failed',str(error),parent=root)
                    elif kind == 'inspection progress':
                        token,done,total=value
                        if token!=task_token or closed:continue
                        if str(progress['mode'])=='indeterminate':progress.stop()
                        # Leave room for the completed input checks and the pending report.
                        percent=10+85*done//total
                        progress.configure(mode='determinate',value=percent)
                        progress_status.set(f'Overall inspection · {percent}% (approx.)')
                        if done==total:set_status('Finishing drawing inspection…')
                        else:set_status(f'Inspecting page {done+1:,} of {total:,}…')
                    elif kind == 'inspection complete':
                        token,path,report=value
                        if token!=task_token or closed:continue
                        inv=report['inventory'];sub=report['first_supported_subset'];denom=report['denominator_tracking']
                        lines=[
                            f"\nDrawing Opportunity Inspection: {path}",
                            f"Status: {sub['status'].upper()}",
                            f"Explanation: {sub['explanation']}",
                            "Geometry inventory:",
                            f"  Multi-vertex stroked paths: {inv['multi_vertex_stroked_paths']:,}",
                            f"  Two-point stroke segments: {inv['two_point_segments']:,}",
                            f"  Cubic curves: {inv['curves']:,}",
                            f"  Variable-width transitions: {inv['variable_width_runs']:,}",
                            f"  Filled outlines: {inv['filled_outlines']:,}",
                            f"  Image stamps / annotations: {inv['image_stamps']:,} / {inv['annotations']:,}",
                            f"  Raster calls / images: {inv['raster_content']['image_calls']:,} / {inv['raster_content']['unique_images']:,}",
                            f"  Declared line widths: {inv['line_width_summary']}",
                            f"  Decoded path points / paints: {inv['point_counts']:,} points, {inv['paint_calls']:,} paints",
                        ]
                        skips=[f"  {k.replace('_', ' ').capitalize()}: {v}" for k,v in sub['skip_reasons'].items() if v>0]
                        if skips:
                            lines.append("Skip reasons & constraints:")
                            lines.extend(skips)
                        lines.append(f"Pages: {denom['total_pages']} total ({denom['pages_with_supported_opportunity']} supported, "
                                     f"{denom['pages_raster_only']} raster-only, {denom['pages_already_efficient']} already-efficient, "
                                     f"{denom['pages_unsupported_or_no_op']} unsupported/no-op).")
                        write("\n".join(lines))
                        total=denom['total_pages']
                        summary=(f"{total:,} {'page' if total==1 else 'pages'} inspected, "
                                 f"{denom['pages_with_supported_opportunity']:,} with drawing opportunities.")
                        inspected_pdf=(path,report['source_sha256'],summary)
                        finish_inspection(True)
                        set_status(setup_state)
                        show_details(True)
                        review_inspected_button.focus_set()
                    elif kind == 'inspection failed':
                        token,path,error=value
                        if token!=task_token or closed:continue
                        finish_inspection(False)
                        set_status('Inspection failed')
                        write(f"\nInspection failed for {path}: {error}")
                        messagebox.showerror('Inspection failed',str(error),parent=root)
                    elif kind == "current":
                        active_source = value.source
                        active_stage = None
                        file_progress=stage_start=stage_end=0
                        set_status(f"Starting {active_source.name}")
                        write("\n" + active_source.name,heading=True)
                        write(f"Source: {active_source}")
                    elif kind == "output":
                        write(value)
                        fraction=verified_page_fraction(value)
                        if active_stage and fraction is not None:
                            file_progress=max(file_progress,stage_start+(stage_end-stage_start)*fraction)
                            update_progress()
                    elif kind == "stage":
                        active_stage = value
                        stage_start,stage_end=stage_progress(value[0],file_progress,next((j.input_kind for j in controller.jobs if j.source==active_source),'pdf'))
                        file_progress=max(file_progress,stage_start)
                        update_progress()
                    elif kind == "result":
                        active_stage=None
                        file_progress=0
                        batch_done=min(batch_total,batch_done+1);update_progress()
                        if value.status == "optimized":
                            write(f"Saved copy: {value.output}")
                        elif value.status == 'unverified':
                            write(f'Saved unverified PDF: {value.output}')
                        elif value.status == "converted":
                            write(f"{value.error}: {value.output}")
                        elif value.status == "no improvement":
                            write(f"No viewing copy created. Report: {value.output.with_suffix('.md')}")
                        elif value.status in {"rejected", "failed", "timeout", "budget exhausted"}:
                            write(f"{value.status.title()}: {value.source} — {value.error}")
                        elif value.status == "skipped":
                            write(f"Skipped: {value.source} — {value.error}")
                    elif kind == "complete":
                        running = False
                        elapsed=time.monotonic()-batch_started if batch_started is not None else 0
                        elapsed_status.set(f'Total elapsed: {time.strftime("%H:%M:%S",time.gmtime(elapsed))}')
                        active_stage = None
                        batch_done=batch_total;update_progress()
                        enable_inputs(setup_ready)
                        setup_button.configure(state="normal")
                        stop_button.configure(state="disabled")
                        stop_button.grid_remove();review_button.grid()
                        worker_selector.configure(state='normal')
                        optimizer_selector.configure(state='readonly')
                        profile_selector.configure(state='readonly')
                        update_optimizer_controls()
                        set_status("Complete")
                        show_results(value)
                        progress_row.grid_remove()
                        choose_button.focus_set()
                except Exception as exc:
                    if kind == 'inspection complete' and inspection_started is not None:
                        finish_inspection(False)
                        set_status('Inspection failed')
                    write(f"UI event handling error ({kind}): {exc}")
        except queue.Empty:
            pass
        finally:
            if running:
                elapsed=time.monotonic()-batch_started if batch_started is not None else 0
                elapsed_status.set(f'Total elapsed: {time.strftime("%H:%M:%S",time.gmtime(elapsed))}')
                if active_stage and active_source:
                    stage,started=active_stage
                    set_status(f"{active_source.name} — {stage[:1].upper()+stage[1:]} ({time.monotonic()-started:.0f}s)")
            elif inspection_started is not None:
                elapsed=time.monotonic()-inspection_started
                elapsed_status.set(f'Inspection elapsed: {time.strftime("%H:%M:%S",time.gmtime(elapsed))}')
            if not closed:poll_after=root.after(1 if not events.empty() else 100, poll)

    def close():
        nonlocal closed,task_token,poll_after
        if controller and not controller.request_close():
            messagebox.showinfo("PDF Viewing Optimizer", "The current file must finish before this window can close.", parent=root)
            return
        if inspection_process is not None and inspection_process.is_alive():
            inspection_process.terminate()
        closed=True;task_token+=1
        if poll_after is not None:
            root.after_cancel(poll_after);poll_after=None
        progress.stop()
        root.destroy()

    mode_panel=ttk.Frame(controls)
    mode_panel.grid(row=1,column=0,sticky='ew')
    mode_panel.columnconfigure(1,weight=1)
    ttk.Label(mode_panel,text='PDF mode',underline=4).grid(row=0,column=0,sticky='w',padx=(0,8))
    profile_selector=ttk.Combobox(mode_panel,textvariable=profile_choice,state='readonly',width=max(map(len, PROFILE_LABELS.values()))+1,
                                values=tuple(PROFILE_LABELS.values()))
    profile_selector.grid(row=0,column=1,sticky='ew')
    resource_label=ttk.Label(mode_panel,textvariable=resource_text,style='Hint.TLabel',wraplength=400)
    resource_label.grid(row=1,column=0,columnspan=2,sticky='w',pady=(6,0))

    ttk.Label(tune,text='PDF optimizer',underline=4).grid(row=0,column=0,columnspan=2,sticky='w')
    optimizer_selector=ttk.Combobox(tune,textvariable=optimizer_choice,state='readonly',width=38,
                                    values=tuple(OPTIMIZER_LABELS.values()))
    optimizer_selector.grid(row=1,column=0,columnspan=2,sticky='ew',pady=(4,6))
    ttk.Label(tune,text='Verification workers').grid(row=2,column=0,sticky='w')
    tune.columnconfigure(0,weight=1)
    worker_selector.grid(row=2,column=1,sticky='w')
    parallel_selector=ttk.Checkbutton(tune,text='Parallel candidate generation (more RAM)',underline=19,
                                      variable=parallel_candidates)
    parallel_selector.grid(row=3,column=0,columnspan=2,sticky='w',pady=4)
    ttk.Label(tune,textvariable=worker_hint,wraplength=280).grid(row=4,column=0,columnspan=2,sticky='w')

    study_paper=tk.StringVar(value=PAPER_LABELS['letter']);study_dpi=tk.StringVar(value='300')
    study_flatten_text=tk.BooleanVar(value=False)
    def bitmap_options():
        return paper_keys[study_paper.get()], int(study_dpi.get()), study_flatten_text.get()

    def preview_sources():
        return tuple(path for path in selected_paths if Path(path).suffix.lower() == '.pdf')

    def dismiss_preview():
        nonlocal preview_window, refresh_preview
        if preview_window is not None and preview_window.winfo_exists():
            preview_window.destroy()
        preview_window = refresh_preview = None

    def open_preview():
        nonlocal preview_window, refresh_preview
        if preview_window is not None and preview_window.winfo_exists():
            preview_window.lift()
            return
        preview_window, refresh_preview = bitmap_preview_dialog(root, preview_sources(), bitmap_options)

    def preview_settings_changed(*_args):
        if preview_window is not None and preview_window.winfo_exists():
            refresh_preview()

    for setting in (study_paper, study_dpi, study_flatten_text):
        setting.trace_add('write', preview_settings_changed)
    study_panel=ttk.Frame(controls)
    study_panel.grid(row=2,column=0,sticky='ew',pady=(14,0))
    ttk.Label(study_panel,text='Paper size').grid(row=0,column=0,sticky='w')
    study_paper_selector=ttk.Combobox(study_panel,textvariable=study_paper,values=tuple(PAPER_LABELS.values()),state='readonly',width=14)
    study_paper_selector.grid(row=0,column=1,sticky='w',padx=(6,16))
    ttk.Label(study_panel,text='Resolution (DPI)').grid(row=0,column=2,sticky='w')
    study_dpi_selector=ttk.Combobox(study_panel,textvariable=study_dpi,values=('300','450','600'),state='readonly',width=6)
    study_dpi_selector.grid(row=0,column=3,sticky='w',padx=(6,0))
    study_text_selector=ttk.Checkbutton(study_panel,text='Flatten text in the copy (loses search, selection and OCR)',
                                       variable=study_flatten_text)
    study_text_selector.grid(row=1,column=0,columnspan=4,sticky='w',pady=(12,0))
    preview_button=ttk.Button(controls,text='Preview quality…',command=open_preview,state='disabled',style='Add.TButton')
    preview_button.grid(row=6,column=0,sticky='sw',pady=(8,0))
    verification_toggle=ttk.Checkbutton(controls,text='Skip verification (save an unverified PDF)',
                                        variable=skip_verification,state='disabled')
    verification_toggle.grid(row=4,column=0,sticky='w',pady=(6,0))
    verification_hint=ttk.Label(controls,style='Hint.TLabel',wraplength=365)
    verification_hint.grid(row=6,column=0,sticky='sw',pady=(8,0))
    note_mode=tk.StringVar(value=NOTE_WIDTH_LABELS['upstream']);note_width=tk.StringVar(value='0.10')
    note_unit=tk.StringVar(value='mm');note_scale=tk.StringVar(value='1.0')
    note_bookmarks=tk.BooleanVar(value=True);note_optimize=tk.BooleanVar(value=True)
    note_renderer=tk.StringVar()
    from note_to_pdf import find_renderer
    try:note_renderer.set(str(find_renderer()))
    except FileNotFoundError:pass
    notes_panel=ttk.LabelFrame(files,text='BOOX notes (experimental)',padding=6)
    notes_panel.grid(row=4,column=0,columnspan=2,sticky='ew',pady=(10,0));notes_panel.columnconfigure(1,weight=1)
    ttk.Label(notes_panel,text='Converter').grid(row=1,column=0,sticky='w',padx=(0,8))
    converter_entry=ttk.Entry(notes_panel,textvariable=note_renderer,width=25)
    converter_entry.grid(row=1,column=1,sticky='ew')
    def browse_converter():
        selected=filedialog.askopenfilename(parent=root,title='Choose patched BOOX converter',filetypes=(('Executable','*.exe'),))
        if selected:note_renderer.set(selected)
    browse=ttk.Button(notes_panel,text='Browse…',command=browse_converter);browse.grid(row=1,column=2,padx=(8,0))
    ttk.Label(notes_panel,text='Pen widths').grid(row=2,column=0,sticky='w',padx=(0,8),pady=4)
    modes=ttk.Combobox(notes_panel,textvariable=note_mode,values=tuple(NOTE_WIDTH_LABELS.values()),width=27,state='readonly')
    modes.grid(row=2,column=1,columnspan=2,sticky='w')
    fixed_fields=ttk.Frame(notes_panel)
    fixed_fields.grid(row=3,column=0,columnspan=3,sticky='w',pady=(0,4))
    ttk.Label(fixed_fields,text='Width').pack(side='left',padx=(0,8))
    width=ttk.Spinbox(fixed_fields,textvariable=note_width,from_=0.001,to=100,increment=0.01,width=8)
    width.pack(side='left')
    units=ttk.Combobox(fixed_fields,textvariable=note_unit,values=('mm','pt'),width=4,state='readonly')
    units.pack(side='left',padx=(6,0))
    scale_fields=ttk.Frame(notes_panel)
    scale_fields.grid(row=3,column=0,columnspan=3,sticky='w',pady=(0,4))
    ttk.Label(scale_fields,text='Scale factor').pack(side='left',padx=(0,8))
    scale=ttk.Spinbox(scale_fields,textvariable=note_scale,from_=0.001,to=100,increment=0.05,width=8)
    scale.pack(side='left')
    note_actions=ttk.Frame(notes_panel)
    note_actions.grid(row=4,column=0,columnspan=3,sticky='w')
    bookmarks=ttk.Checkbutton(note_actions,text='Keep bookmarks',variable=note_bookmarks)
    bookmarks.pack(side='left',padx=(0,12))
    optimize=ttk.Checkbutton(note_actions,text='Convert and Direct optimize',variable=note_optimize)
    optimize.pack(side='left')
    note_widgets=(converter_entry,browse,modes,width,units,scale,bookmarks,optimize)
    def update_note_controls(*_):
        mode={label:key for key,label in NOTE_WIDTH_LABELS.items()}[note_mode.get()]
        (notes_panel.grid if any(Path(p).suffix.lower()=='.note' for p in selected_paths) else notes_panel.grid_remove)()
        (fixed_fields.grid if mode=='fixed' else fixed_fields.grid_remove)()
        (scale_fields.grid if mode=='scale' else scale_fields.grid_remove)()
        modes.configure(state='readonly')
        width.configure(state='normal' if mode=='fixed' else 'disabled')
        width.configure(from_=0.001 if note_unit.get()=='pt' else 0.001*25.4/72,to=100 if note_unit.get()=='pt' else 100*25.4/72)
        units.configure(state='readonly' if mode=='fixed' else 'disabled')
        scale.configure(state='normal' if mode=='scale' else 'disabled')
    def note_settings_changed(*_args):
        update_note_controls()
        fit_window()
    note_mode.trace_add('write',note_settings_changed)
    note_unit.trace_add('write',note_settings_changed)
    update_note_controls()
    def update_optimizer_controls(*_args):
        thorough=profile_choice.get()==PROFILE_LABELS['thorough']
        unchecked=skip_verification.get()
        (study_panel.grid if profile_choice.get()==PROFILE_LABELS['bitmap'] else study_panel.grid_remove)()
        (preview_button.grid if profile_choice.get()==PROFILE_LABELS['bitmap'] else preview_button.grid_remove)()
        if profile_choice.get()==PROFILE_LABELS['bitmap']:
            verification_hint.grid_remove()
        else:
            verification_hint.configure(text=('Review the copy before using it. Saved files will be marked unverified.'
                                               if unchecked else 'Verification checks the saved copy against the original.'))
            verification_hint.grid()
        (tune.grid if thorough else tune.grid_remove)()
        adaptive=thorough and optimizer_choice.get()==OPTIMIZER_LABELS['adaptive']
        if not adaptive:parallel_candidates.set(False)
        parallel_selector.configure(state='normal' if adaptive and not running and not unchecked else 'disabled')
        worker_selector.configure(state='normal' if thorough and not running and not unchecked else 'disabled')
        optimizer_selector.configure(state='readonly' if thorough and not running else 'disabled')
        update_resources()
    optimizer_choice.trace_add('write',update_optimizer_controls)
    skip_verification.trace_add('write',update_optimizer_controls)
    choose_button=ttk.Button(file_actions,text='Choose files…',underline=7,command=choose,state='disabled',
                             style='Add.TButton')
    choose_button.pack(side='left',padx=(0,8))
    for widget in (empty,empty_center,upload,empty_hint):
        widget.bind('<Button-1>',lambda _event:choose_button.invoke())
    clear_button=ttk.Button(file_actions,text='Clear selection',command=lambda:select_paths(()),state='disabled')
    review_button=ttk.Button(actions,text='Review and run…',underline=0,command=plan_selected,state='disabled',
                            style='Primary.TButton')
    review_button.grid(row=0,column=0)
    stop_button=ttk.Button(actions,text='Stop after current',underline=1,command=stop,state='disabled')
    stop_button.grid(row=0,column=0)
    stop_button.grid_remove()
    setup_button=ttk.Button(detail_actions,text='Check setup',underline=6,command=check_setup)
    setup_button.pack(side='left',padx=(0,8))
    inspect_button=ttk.Button(detail_actions,text='Inspect PDF…',underline=0,command=inspect_pdf,state='disabled')
    inspect_button.pack(side='left')
    review_inspected_button=ttk.Button(detail_controls,text='Review inspected PDF…',state='disabled',
                                      command=lambda:plan_selected(inspected_pdf))
    review_inspected_button.grid(row=2,column=0,sticky='w',pady=(6,0))
    review_inspected_button.grid_remove()

    def change_profile(*_args):
        update_optimizer_controls()
        fit_window()
        check_setup(False)

    def focus_details(widget):
        if widget is log or widget.instate(['!disabled']):
            show_details(True)
            widget.focus_set()

    def toggle_parallel(_event):
        if parallel_selector.instate(['!disabled']):
            show_details(True)
            parallel_selector.invoke()

    profile_choice.trace_add('write',change_profile)
    update_optimizer_controls()
    root.bind('<Alt-s>',lambda _event:setup_button.invoke() if setup_button.instate(['!disabled']) else None)
    root.bind('<Alt-f>',lambda _event:choose_button.invoke())
    root.bind('<Alt-p>',lambda _event:choose_button.invoke())
    root.bind('<Alt-r>',lambda _event:review_button.invoke())
    root.bind('<Alt-i>',lambda _event:inspect_button.invoke())
    root.bind('<Alt-t>',lambda _event:stop())
    root.bind('<Alt-g>',toggle_parallel)
    root.bind('<Alt-o>',lambda _event:focus_details(optimizer_selector))
    root.bind('<Alt-m>',lambda _event:profile_selector.focus_set() if profile_selector.instate(['!disabled']) else None)
    root.bind('<Control-l>',lambda _event:focus_details(log))
    def wrap_labels(event):
        resource_label.configure(wraplength=max(360,event.width))
    mode_panel.bind('<Configure>',wrap_labels)
    footer.bind('<Configure>',lambda event:current_label.configure(
        wraplength=max(380,event.width-actions.winfo_reqwidth()-16)))
    def release_traces(event):
        nonlocal closed, poll_after
        if event.widget is root:
            closed=True
            if poll_after is not None:
                root.after_cancel(poll_after);poll_after=None
            for variable in (profile_choice, skip_verification, worker_count, optimizer_choice, note_mode, note_unit,
                             study_paper, study_dpi, study_flatten_text):
                for modes, callback in variable.trace_info():
                    variable.trace_remove(modes, callback)
    root.bind('<Destroy>',release_traces,add='+')
    root.protocol("WM_DELETE_WINDOW", close)
    # Keep the callback alive until Tk destroys the native window.
    drop_handler = register_file_drop(root, lambda paths: events.put(('file drop', (task_token, paths)))) if os.name == 'nt' else None
    if drop_handler:
        empty_hint.configure(text='Drop PDFs or BOOX notes here')
    if initial_paths:
        select_paths(initial_paths)
    fit_window()
    poll_after=root.after(100, poll)
    root.after_idle(lambda:check_setup(False))
    root.mainloop()


if __name__ == "__main__":
    main(sys.argv[1:])
