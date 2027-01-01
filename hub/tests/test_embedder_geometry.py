"""Pure Hub geometry checks (centered residuals, facets, reference similarity, PCA projection)."""

from __future__ import annotations

import numpy as np
import pytest

from app.mixes import geometry


def test_build_space_centers_normalizes_and_tracks_zero_and_invalid_rows():
    rows = [
        ("dz:a", [1.0, 0.0]),
        ("dz:b", [0.0, 1.0]),
        ("dz:zero", [0.0, 0.0]),
        ("dz:short", [1.0]),
    ]
    space = geometry.build_space("fake", "sid", rows)
    assert space.model == "fake" and space.space_id == "sid" and space.dim == 2
    # dimensions are selected by majority: two rows of dim 2, one of dim 1
    assert set(space.raw) == {"dz:a", "dz:b", "dz:zero"}
    assert "dz:short" in space.invalid and space.invalid == frozenset({"dz:short"})
    assert space.mean == pytest.approx([1 / 3, 1 / 3], abs=1e-9)
    for key in ("dz:a", "dz:b"):
        assert np.linalg.norm(space.vectors[key]) == pytest.approx(1.0, abs=1e-9)
    assert space.vectors["dz:a"] @ space.vectors["dz:b"] == pytest.approx(-0.8, abs=1e-9)
    # equality with the mean (here the zero vector is not mean, so use an explicit case below)
    centered = geometry.build_space("fake", "sid", [("dz:1", [1.0, 0.0]), ("dz:2", [1.0, 0.0])])
    assert centered.zero == frozenset({"dz:1", "dz:2"}) and not centered.vectors


def test_facets_are_deterministic_bounded_and_weighted():
    vectors = {
        "a": np.asarray([1.0, 0.0]),
        "b": np.asarray([0.98, 0.2]),
        "c": np.asarray([0.0, 1.0]),
        "d": np.asarray([0.2, 0.98]),
    }
    weights = {"a": 3.0, "b": 2.0, "c": 1.0, "d": 1.5}
    first = geometry.facets(vectors, weights)
    second = geometry.facets(dict(reversed(list(vectors.items()))), weights)
    assert [(f.id, f.weight, f.members) for f in first] == [(f.id, f.weight, f.members) for f in second]
    assert sum(f.weight for f in first) == pytest.approx(1.0)
    assert all(0 < f.weight <= 1 for f in first)
    assert {k for f in first for k in f.members} == {"a", "b", "c", "d"}
    # ignored weights below 1 and keys without vectors
    assert geometry.facets(vectors, {"a": 0.5, "missing": 10}) == []
    assert geometry.facets(vectors, {"a": 1.0})[0].members == ["a"]


def test_reference_similarity_matches_manual_cosines():
    vectors = {
        "dz:1": np.asarray([1.0, 0.0]),
        "dz:2": np.asarray([0.0, 1.0]),
        "dz:3": np.asarray([-1.0, 0.0]),
    }
    centers = [[1.0, 0.0], [0.0, 1.0]]
    negatives = {"dz:3": vectors["dz:3"]}
    rows = geometry.similarity(vectors, centers, negatives)
    by_key = {str(r["key"]): r for r in rows}
    assert by_key["dz:1"]["pos"] == pytest.approx(1.0)
    assert by_key["dz:2"]["pos"] == pytest.approx(1.0)
    assert by_key["dz:3"]["pos"] == pytest.approx(0.0)
    assert by_key["dz:3"]["neg"] == pytest.approx(1.0)
    assert by_key["dz:3"]["score"] == pytest.approx(-0.5)
    assert geometry.similarity({"dz:1": vectors["dz:1"]}, [], {})[0]["score"] == 0.0


def test_fit_axes_project_and_facet_cosines():
    vectors = {
        "a": np.asarray([1.0, 0.0]),
        "b": np.asarray([0.0, 1.0]),
        "c": np.asarray([-1.0, 0.0]),
        "d": np.asarray([0.0, -1.0]),
    }
    axes = geometry.fit_axes(vectors)
    assert axes.mean == pytest.approx([0.0, 0.0])
    assert sum(axes.explained) == pytest.approx(1.0, abs=1e-9)
    projected = geometry.project(axes, vectors)
    assert set(projected) == set(vectors)
    assert all(len(xy) == 2 and all(np.isfinite(xy)) for xy in projected.values())
    # the two opposite points stay opposite on the projected line
    assert projected["a"][0] == pytest.approx(-projected["c"][0], abs=1e-9)
    assert projected["b"][1] == pytest.approx(-projected["d"][1], abs=1e-9)

    cos = geometry.facet_cosines({"a": vectors["a"], "b": vectors["b"]}, [[1.0, 0.0], [0.0, 1.0]])
    assert cos["a"] == pytest.approx([1.0, 0.0], abs=1e-9)
    assert cos["b"] == pytest.approx([0.0, 1.0], abs=1e-9)
    assert geometry.facet_cosines({}, [[1.0, 0.0]]) == {}
    assert geometry.facet_cosines({"a": vectors["a"]}, []) == {"a": []}
    # degenerate zero/empty input stays finite
    empty = geometry.fit_axes({})
    assert empty.explained == (0.0, 0.0) and geometry.project(empty, {}) == {}
