"""Opt-in PDF to editable LaTeX study transcription."""

if __name__ == "__main__":
    try:
        from notebook_export.localvault_notebook import main
    except ImportError as exc:
        raise SystemExit(f"{exc}. Install requirements-notebook.txt in the optimizer environment.") from exc
    main()
