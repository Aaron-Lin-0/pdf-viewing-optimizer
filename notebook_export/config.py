"""Notebook-only settings. No vault or dotenv discovery."""
import os
from pathlib import Path

def _env_int(name, default):
    return int(os.getenv(name, str(default)))

NOTEBOOK_OUTPUT = Path(os.getenv("NOTEBOOK_OUTPUT", Path.home() / "Notebooks")).expanduser().resolve()
OCRIA_MODEL_DIR = Path(os.getenv("OCRIA_MODEL_DIR", Path.home() / "models")).expanduser()
OCRIA_SERVER = Path(os.getenv("OCRIA_SERVER", OCRIA_MODEL_DIR / "llama-server.exe")).expanduser()
OCRIA_PROMPT = Path(os.getenv("OCRIA_PROMPT", OCRIA_MODEL_DIR / "ocria-prompt.txt")).expanduser()
NOTEBOOK_PORT = _env_int("NOTEBOOK_PORT", 18087)
NOTEBOOK_MODEL = os.getenv("NOTEBOOK_MODEL", "qwen4-35b-a3b-ista-iq3-xxs")
CHAPTER_QWEN_PROFILES = {
    "ista": "strata-qwen4-ista-vision-256k.json",
    "iq4": "strata-qwen4-vision-64k.json",
}
OCRIA_MIN_FREE_VRAM_MIB = max(0, _env_int("OCRIA_MIN_FREE_VRAM_MIB", 6400))
POLYSTRATA_HOME = Path(os.environ["POLYSTRATA_HOME"]).expanduser().resolve() if os.getenv("POLYSTRATA_HOME") else None
NOTEBOOK_SAMPLING = dict(temperature=1.0, top_p=0.95, top_k=20, min_p=0.0,
                         presence_penalty=0.0, repetition_penalty=1.0,
                         reasoning_effort="low", reasoning_budget_tokens=16384, max_tokens=147456)
NOTEBOOK_VIEWS = {"tiled": 4096, "single-8k": 8192, "single-16k": 16384}
NOTEBOOK_TEMPERATURES = (0.05, 0.1, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2)
NOTEBOOK_EFFORTS = ("off", "low", "high")
NOTEBOOK_PRESETS = {
    "current": NOTEBOOK_SAMPLING,
    "seeded": dict(NOTEBOOK_SAMPLING, seed=42),
    "cool": dict(NOTEBOOK_SAMPLING, temperature=0.1, seed=42),
    "focused": dict(NOTEBOOK_SAMPLING, temperature=0.1, top_p=0.90, top_k=5, seed=42),
    **{f"temp-{t}": dict(NOTEBOOK_SAMPLING, temperature=t, seed=42) for t in NOTEBOOK_TEMPERATURES},
    **{f"vision-{effort}": dict(NOTEBOOK_SAMPLING, temperature=0.6, seed=42,
                                reasoning_effort=effort) for effort in NOTEBOOK_EFFORTS},
}
NOTEBOOK_OUTLINE_SAMPLING = dict(NOTEBOOK_SAMPLING, temperature=0.4, seed=42)
NOTEBOOK_REVIEW_SAMPLING = dict(NOTEBOOK_SAMPLING, temperature=0.2, top_k=10, seed=43,
                                reasoning_effort="high", reasoning_budget_tokens=8192, max_tokens=24576)


# Set only in the dialog's private worker. Raise between operations so
# native image writes, TeX subprocesses and checkpoint publication finish.
cancel_request: Path | None = None


def check_cancelled():
    if cancel_request is not None and (cancel_request.exists() or not cancel_request.parent.exists()):
        raise KeyboardInterrupt
