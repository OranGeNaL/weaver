"""The type gate is only meaningful while `app/**` has zero pyright suppressions.

A new `# pyright: ignore` (or a file-level `# pyright: <rule>=false`) silently hides a real error, exactly the debt
this change removes. Any allowlist entry must carry a written justification.
"""

from __future__ import annotations

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
SUPPRESSION = re.compile(r"#\s*pyright:\s*(?:ignore|[\w-]+\s*=\s*false)\b")

# path relative to the repo root (hub) -> why the suppression cannot be removed yet. Empty on purpose.
ALLOWLIST: dict[str, str] = {}


def _suppressions() -> list[str]:
    found: list[str] = []
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP.parent).as_posix()
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if SUPPRESSION.search(line):
                found.append(f"{rel}:{no}: {line.strip()}")
    return found


def test_app_has_no_pyright_suppressions() -> None:
    unexpected = [entry for entry in _suppressions() if entry.split(":", 1)[0] not in ALLOWLIST]
    assert not unexpected, "pyright suppressions in app/** (fix the type error instead):\n" + "\n".join(unexpected)


def test_allowlist_entries_are_justified() -> None:
    unjustified = [path for path, reason in ALLOWLIST.items() if not reason.strip()]
    assert not unjustified, f"allowlist entries without a justification: {unjustified}"
