"""The enumeration CHECK constraints of the text columns (`td-enum-check-constraints`, persistence spec).

Every test fails when the migration is reverted: a value outside the set is written silently again and
`pg_constraint` holds no `ck_<table>_<column>`.

`ImportItem.kind` has no column of its own: `item_out` derives it from the kind of the item's collection
(`ITEM_KIND` in `app.imports.core`), so `import_collections.kind` is the column that constrains it. Status columns
(`imports.status`, `import_items.status`, ...) are state machines and stay out of scope.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, get_args
from uuid import uuid4

import pytest
from sqlalchemy import CheckConstraint, func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import db, models
from app.api.schemas import CollectionKind, ImportMethod, ImportMode, ImportSource, MixMode
from app.favorites import TargetType
from app.imports.sources.base import CollectionKind as SourcesCollectionKind
from app.library.tagger import ReleaseType
from app.models import (
    Album,
    FavoriteSubject,
    Import,
    ImportCollection,
    Mix,
    MixSettings,
    User,
    WaveSession,
)

# a value of no set below: the tests that write it expect Postgres to refuse the row
_FOREIGN = "other"


@dataclass(frozen=True)
class _Parents:
    """The rows a constrained table points at, created once per test."""

    user_id: int
    import_id: int
    collection_id: int


@dataclass(frozen=True)
class EnumColumn:
    """A constrained column: the Literal it mirrors and how a row holding a value is built."""

    model: Any
    table: str
    column: str
    literal: Any
    make: Callable[[_Parents, str | None], Any]
    nullable: bool = False
    # other Literals over the same set: the write side must not drift from the constraint either
    also: tuple[Any, ...] = ()

    @property
    def name(self) -> str:
        return f"{self.table}.{self.column}"

    @property
    def constraint(self) -> str:
        return f"ck_{self.table}_{self.column}"

    @property
    def values(self) -> tuple[str, ...]:
        return get_args(self.literal)


_CASES: tuple[EnumColumn, ...] = (
    EnumColumn(
        Import,
        "imports",
        "source",
        ImportSource,
        lambda p, v: Import(user_id=p.user_id, source=v, method="device"),
    ),
    EnumColumn(
        Import,
        "imports",
        "method",
        ImportMethod,
        lambda p, v: Import(user_id=p.user_id, source="yandex", method=v),
    ),
    EnumColumn(
        Import,
        "imports",
        "mode",
        ImportMode,
        lambda p, v: Import(user_id=p.user_id, source="yandex", method="device", mode=v),
    ),
    EnumColumn(
        ImportCollection,
        "import_collections",
        "kind",
        CollectionKind,
        lambda p, v: ImportCollection(import_id=p.import_id, kind=v, external_id="likes", title="Мне нравится"),
        also=(SourcesCollectionKind,),
    ),
    EnumColumn(
        Album,
        "albums",
        "release_type",
        ReleaseType,
        lambda p, v: Album(uid=str(uuid4()), title="Альбом", album_artist="Артист", release_type=v),
        nullable=True,
    ),
    EnumColumn(MixSettings, "mix_settings", "mode", MixMode, lambda p, v: MixSettings(user_id=p.user_id, mode=v)),
    EnumColumn(Mix, "mixes", "mode", MixMode, lambda p, v: Mix(user_id=p.user_id, title="Микс дня", mode=v)),
    EnumColumn(
        WaveSession,
        "wave_sessions",
        "mode",
        MixMode,
        lambda p, v: WaveSession(id=uuid4().hex, user_id=p.user_id, mode=v),
    ),
    EnumColumn(
        FavoriteSubject,
        "favorite_subjects",
        "target_type",
        TargetType,
        lambda p, v: FavoriteSubject(target_type=v, canonical_key=f"key-{uuid4().hex}", aliases=[], data={}),
    ),
)

_IDS = [case.name for case in _CASES]

_CHECK_PREFIX = re.compile(r"^\s*check\s*", re.IGNORECASE)
_TYPE_CAST = re.compile(r"::\s*[a-z]+(?:\s+[a-z]+)*(?:\[\])?", re.IGNORECASE)
_PAREN_IDENT = re.compile(r"\(\s*([a-z_][a-z0-9_]*)\s*\)", re.IGNORECASE)
_MEMBERSHIP_IN = re.compile(r"^([a-z_][a-z0-9_]*)\s+in\s*\((.*)\)$", re.IGNORECASE | re.DOTALL)
_MEMBERSHIP_ANY = re.compile(
    r"^([a-z_][a-z0-9_]*)\s*=\s*any\s*\(\s*\(*\s*array\s*\[(.*?)\]\s*\)*\s*\)$",
    re.IGNORECASE | re.DOTALL,
)
_STRING_LITERAL = re.compile(r"'([^']*)'")


def _strip_outer_parens(expression: str) -> str:
    """Drop the parens that wrap the whole expression; Postgres and SQLAlchemy parenthesise differently."""
    expression = expression.strip()
    while expression.startswith("(") and expression.endswith(")"):
        depth = 0
        closes_at_end = False
        for index, char in enumerate(expression):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    closes_at_end = index == len(expression) - 1
                    break
        if not closes_at_end:
            break
        expression = expression[1:-1].strip()
    return expression


def _normalize_check_expression(sqltext: str) -> str:
    """A canonical form both sides agree on: names stay exact, the expression text does not.

    `str(CheckConstraint.sqltext)` is `col IN ('a','b')`; `pg_get_constraintdef` holds
    `(((col)::text = ANY (ARRAY['a'::character varying, ...])))`. Set membership is normalised to a sorted
    `col in (...)`; everything else to `_strip_outer_parens` + lower case + collapsed spaces with casts removed.
    """
    expression = _TYPE_CAST.sub("", _CHECK_PREFIX.sub("", sqltext.strip()))
    expression = _strip_outer_parens(expression)
    expression = _PAREN_IDENT.sub(r"\1", expression)
    expression = " ".join(expression.lower().split())
    for pattern in (_MEMBERSHIP_IN, _MEMBERSHIP_ANY):
        match = pattern.match(expression)
        if match:
            column = match.group(1).lower()
            values = ",".join(repr(value) for value in sorted(_STRING_LITERAL.findall(match.group(2))))
            return f"{column} in ({values})"
    return expression


def _model_checks() -> dict[str, tuple[str, str]]:
    """`ck_*` CheckConstraints of `models.metadata`: name -> (table, expression)."""
    checks: dict[str, tuple[str, str]] = {}
    for table in models.Base.metadata.sorted_tables:
        for constraint in table.constraints:
            if isinstance(constraint, CheckConstraint) and isinstance(constraint.name, str):
                if constraint.name.startswith("ck_"):
                    checks[constraint.name] = (table.name, str(constraint.sqltext))
    return checks


async def test_model_check_constraints_match_the_migrations(db_url):
    """Every `ck_*` of `models.__table_args__` exists in the migrated schema with the same expression, and back.

    `alembic check` does not compare CHECK constraints (and is red for unrelated index drift), so this test is the
    guard against a model gaining a constraint that no migration creates — or a migration dropping one the model keeps.
    """
    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            rows = (
                await s.execute(
                    select(text("conname"), text("pg_get_constraintdef(oid)"))
                    .select_from(text("pg_constraint"))
                    .where(text("contype = 'c'"))
                )
            ).all()
    finally:
        await db.dispose()

    in_db = {name: definition for name, definition in rows if name.startswith("ck_")}
    in_models = _model_checks()
    assert set(in_models) == set(in_db), (
        f"CHECK constraints differ between models and the migrated schema: "
        f"only in models={sorted(set(in_models) - set(in_db))}, only in DB={sorted(set(in_db) - set(in_models))}"
    )
    mismatched = [
        f"{table}.{name}: model {expression!r} != DB {in_db[name]!r}"
        for name, (table, expression) in sorted(in_models.items())
        if _normalize_check_expression(expression) != _normalize_check_expression(in_db[name])
    ]
    assert not mismatched, "CHECK expressions differ between models and the migrated schema:\n" + "\n".join(mismatched)


async def _parents(s: AsyncSession) -> _Parents:
    """A user, an import and one of its collections: the rows the constrained tables point at."""
    user = User(username=f"enum-{uuid4().hex[:12]}")
    s.add(user)
    await s.flush()
    imp = Import(user_id=user.id, source="yandex", method="device")
    s.add(imp)
    await s.flush()
    coll = ImportCollection(import_id=imp.id, kind="likes", external_id="likes", title="Мне нравится")
    s.add(coll)
    await s.flush()
    return _Parents(user_id=user.id, import_id=imp.id, collection_id=coll.id)


async def _committed_parents() -> _Parents:
    async with db.session_scope() as s:
        return await _parents(s)


async def _count(s: AsyncSession, model: Any) -> int:
    return (await s.execute(select(func.count()).select_from(model))).scalar_one()


@pytest.mark.parametrize("case", _CASES, ids=_IDS)
async def test_every_literal_value_is_written(db_url, case):
    """Every value of the Literal is accepted on INSERT and on UPDATE; a nullable column takes NULL."""
    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            parents = await _parents(s)
            row = case.make(parents, case.values[0])  # the INSERT path
            s.add(row)
            await s.flush()
            for value in case.values[1:]:  # the UPDATE path
                setattr(row, case.column, value)
                await s.flush()
            if case.nullable:
                setattr(row, case.column, None)
                await s.flush()
    finally:
        await db.dispose()


@pytest.mark.parametrize("case", _CASES, ids=_IDS)
async def test_a_foreign_value_is_refused_on_insert(db_url, case):
    """A value outside the set fails the CHECK and the row is not stored."""
    assert _FOREIGN not in case.values
    db.init_engine(db_url)
    try:
        parents = await _committed_parents()
        async with db.session_scope() as s:
            before = await _count(s, case.model)
            s.add(case.make(parents, _FOREIGN))
            with pytest.raises(IntegrityError):
                await s.flush()
            await s.rollback()
        async with db.session_scope() as s:
            assert await _count(s, case.model) == before
    finally:
        await db.dispose()


@pytest.mark.parametrize("case", _CASES, ids=_IDS)
async def test_a_foreign_value_is_refused_on_update(db_url, case):
    """A row that is already stored keeps its value when an UPDATE leaves the set."""
    assert _FOREIGN not in case.values
    db.init_engine(db_url)
    try:
        parents = await _committed_parents()
        async with db.session_scope() as s:
            row = case.make(parents, case.values[0])
            s.add(row)
            await s.flush()
            key = inspect(row).identity
        async with db.session_scope() as s:
            stored = await s.get(case.model, key)
            assert stored is not None
            setattr(stored, case.column, _FOREIGN)
            with pytest.raises(IntegrityError):
                await s.flush()
            await s.rollback()
        async with db.session_scope() as s:
            kept = await s.get(case.model, key)
            assert kept is not None
            assert getattr(kept, case.column) == case.values[0]
    finally:
        await db.dispose()


@pytest.mark.parametrize("case", _CASES, ids=_IDS)
async def test_the_db_set_matches_the_literal(db_url, case):
    """The constraint of the column holds exactly the values of its Literal: a new one needs a migration."""
    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            rows = (
                await s.execute(
                    select(text("conname"), text("pg_get_constraintdef(oid)"))
                    .select_from(text("pg_constraint"))
                    .where(text("contype = 'c'"))
                )
            ).all()
        definitions = {name: definition for name, definition in rows}
        assert case.constraint in definitions, f"{case.constraint} is missing: no such enumeration constraint"
        in_db = frozenset(re.findall(r"'([^']*)'::", definitions[case.constraint]))
        assert in_db == set(case.values)
        for literal in (case.literal, *case.also):
            assert set(get_args(literal)) == in_db
    finally:
        await db.dispose()
