"""CI and the image install requirements.lock, so it must follow requirements.txt."""
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent


def _pins(name: str) -> set[str]:
    lines = (BACKEND / name).read_text().splitlines()
    return {line.split("#")[0].split(";")[0].rstrip(" \\").replace("[standard]", "").replace("[pil]", "")
            for line in lines if "==" in line and line[0].isalnum()}


def test_lock_has_every_pinned_requirement():
    assert _pins("requirements.txt") - _pins("requirements.lock") == set()
