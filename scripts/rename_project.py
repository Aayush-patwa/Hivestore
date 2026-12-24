"""Rename the project everywhere (code, imports, Docker, CI, docs, UI text, package folder).

    python scripts/rename_project.py cairn

Run it ONCE, from anywhere, BEFORE your first git commit. Use a single lowercase word (letters/digits).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

OLD = "nimbus"
ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "dist",
    ".devdata",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
}
TEXT_SUFFIXES = {
    ".py",
    ".js",
    ".jsx",
    ".json",
    ".md",
    ".yml",
    ".yaml",
    ".sh",
    ".css",
    ".html",
    ".txt",
    ".conf",
    ".toml",
    "",
}


def is_text(p: Path) -> bool:
    return p.suffix in TEXT_SUFFIXES or p.name.startswith("Dockerfile")  # Dockerfile.backend has a ".backend" suffix


def walk(root: Path):
    for p in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        yield p


def main() -> int:
    if len(sys.argv) != 2 or not re.fullmatch(r"[a-z][a-z0-9]{1,20}", sys.argv[1]):
        print("usage: python scripts/rename_project.py <newname>   (one lowercase word, e.g. cairn)")
        return 1
    new = sys.argv[1]
    if new == OLD:
        print("that is already the name")
        return 1
    forms = {OLD: new, OLD.capitalize(): new.capitalize(), OLD.upper(): new.upper()}

    changed = 0
    for p in walk(ROOT):
        if p.is_file() and is_text(p) and p.name != Path(__file__).name:
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            out = text
            for a, b in forms.items():
                out = out.replace(a, b)
            if out != text:
                p.write_text(out, encoding="utf-8", newline="")
                changed += 1

    # rename files/folders whose names contain the old name (deepest first)
    renamed = 0
    for p in sorted(walk(ROOT), key=lambda x: len(x.parts), reverse=True):
        for a, b in forms.items():
            if a in p.name and p.name != Path(__file__).name:
                p.rename(p.with_name(p.name.replace(a, b)))
                renamed += 1
                break
    print(f"renamed '{OLD}' -> '{new}': {changed} files edited, {renamed} files/folders renamed")
    print("next: python -m pytest   (should still say 35 passed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())