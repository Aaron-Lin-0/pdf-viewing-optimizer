"""Opt-in PDF to editable LaTeX study transcription."""

if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["--gui-worker"]:
        # A private directory belongs to one dialog operation. Avoid a
        # blocking reader on stdin while native tools initialize on Windows.
        import _thread
        from pathlib import Path
        import threading
        import time

        cancel = Path(sys.argv[2])
        del sys.argv[1:3]

        def watch():
            while cancel.parent.exists() and not cancel.exists():
                time.sleep(0.1)
            _thread.interrupt_main()

        threading.Thread(target=watch, daemon=True).start()
    try:
        from notebook_export.localvault_notebook import main
    except ImportError as exc:
        raise SystemExit(f"{exc}. Install requirements-notebook.txt in the optimizer environment.") from exc
    main()
