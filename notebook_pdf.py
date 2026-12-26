"""Opt-in PDF to editable LaTeX study transcription."""

if __name__ == "__main__":
    import sys

    if sys.argv[1:2] == ["--gui-worker"]:
        from pathlib import Path
        from notebook_export import config

        config.cancel_request = Path(sys.argv[2])
        del sys.argv[1:3]
    try:
        from notebook_export.localvault_notebook import main
    except ImportError as exc:
        raise SystemExit(f"{exc}. Install requirements-notebook.txt in the optimizer environment.") from exc
    main()
