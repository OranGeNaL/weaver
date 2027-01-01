"""The type gate is only meaningful while `app/**` has zero suppressions.

A new `# type: ignore` / `# pyright: ignore` / file-level `# pyright: <rule>=false|none` silently hides a real
error, exactly the debt this change removes. Any allowlist entry must carry a written justification.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
TYPE_IGNORE = re.compile(r"#\s*type:\s*ignore(?![\w-])", re.IGNORECASE)
PYRIGHT_DIRECTIVE = re.compile(r"#\s*pyright:\s*(.*)$", re.IGNORECASE)
PYRIGHT_SUPPRESSION = re.compile(r"(?:^|[\s,])(?:ignore(?![\w-])|[\w-]+\s*=\s*(?:false|none)\b)", re.IGNORECASE)

# path relative to the repo root (hub) -> why the suppression cannot be removed yet. Empty on purpose.
ALLOWLIST: dict[str, str] = {}


def _is_suppression(line: str) -> bool:
    if TYPE_IGNORE.search(line):
        return True
    if m := PYRIGHT_DIRECTIVE.search(line):
        return bool(PYRIGHT_SUPPRESSION.search(m.group(1).strip()))
    return False


def _suppressions() -> list[str]:
    found: list[str] = []
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP.parent).as_posix()
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if _is_suppression(line):
                found.append(f"{rel}:{no}: {line.strip()}")
    return found


@pytest.mark.parametrize(
    "line",
    [
        "# type: ignore",
        "x = 1  # type: ignore[arg-type]",
        "x = 1  # type: ignore[attr-defined]  # legacy",
        "# pyright: ignore",
        "x = 1  # pyright: ignore[reportGeneralTypeIssues]",
        "# pyright: reportGeneralTypeIssues=false",
        "# pyright: reportGeneralTypeIssues = none",
        "# pyright: basic, reportMissingImports=false",
    ],
)
def test_detector_catches_suppressions(line: str) -> None:
    assert _is_suppression(line), line


@pytest.mark.parametrize(
    "line",
    [
        "x = 1  # plain comment",
        "x = 1  # noqa: F401",
        "# pyright: strict",
        "# pyright: reportMissingTypeStubs=true",
    ],
)
def test_detector_ignores_normal_comments(line: str) -> None:
    assert not _is_suppression(line), line


def test_app_has_no_type_suppressions() -> None:
    unexpected = [entry for entry in _suppressions() if entry.split(":", 1)[0] not in ALLOWLIST]
    assert not unexpected, "type suppressions in app/** (fix the type error instead):\n" + "\n".join(unexpected)


def test_allowlist_entries_are_justified() -> None:
    unjustified = [path for path, reason in ALLOWLIST.items() if not reason.strip()]
    assert not unjustified, f"allowlist entries without a justification: {unjustified}"
