"""Read commands find graph.json in an ancestor when cwd has none.

A graph built at a scan root covers every directory below it, so running a
read command from a package subdirectory or a git worktree under that root
must use the root's graph instead of failing with "graph file not found".
"""
from __future__ import annotations

import json
import os

import pytest

import graphify.__main__ as mainmod
from graphify import paths

NOTE = "graphify: using graph from ancestor:"


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """<root>/graphify-out/graph.json plus an empty subdirectory to run from."""
    monkeypatch.setattr(paths, "GRAPHIFY_OUT", "graphify-out")
    monkeypatch.setattr("graphify.cli._GRAPHIFY_OUT", "graphify-out")
    root = tmp_path / "root"
    out = root / "graphify-out"
    out.mkdir(parents=True)
    (out / "graph.json").write_text(json.dumps({
        "directed": True, "multigraph": False, "graph": {},
        "nodes": [
            {"id": "a", "label": "alpha()", "source_file": "pkg/a.py", "source_location": "L1"},
            {"id": "b", "label": "beta()", "source_file": "pkg/b.py", "source_location": "L1"},
            {"id": "c", "label": "gamma()", "source_file": "pkg/c.py", "source_location": "L1"},
        ],
        "links": [
            {"source": "a", "target": "b", "relation": "calls", "confidence": "EXTRACTED"},
            {"source": "b", "target": "c", "relation": "calls", "confidence": "EXTRACTED"},
        ],
    }), encoding="utf-8")
    sub = root / "pkg" / "deep"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    return root


def _run(monkeypatch, capsys, *argv):
    monkeypatch.setattr(mainmod, "_check_skill_version", lambda _: None)
    monkeypatch.setattr(mainmod.sys, "argv", ["graphify", *argv])
    code = None
    try:
        mainmod.main()
    except SystemExit as exc:
        code = exc.code
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# --- paths helpers -------------------------------------------------------------


def test_find_graph_json_upward_returns_the_nearest_graph(ws):
    assert paths.find_graph_json_upward() == (ws / "graphify-out" / "graph.json").resolve()


def test_find_graph_json_upward_skips_an_unusable_nearer_candidate(ws):
    nearer = ws / "pkg" / "graphify-out"
    nearer.mkdir()
    (nearer / "graph.json").write_text("", encoding="utf-8")  # interrupted write
    assert paths.find_graph_json_upward() == (ws / "graphify-out" / "graph.json").resolve()


def test_find_graph_json_upward_is_off_for_an_absolute_output_dir(ws, monkeypatch):
    monkeypatch.setattr(paths, "GRAPHIFY_OUT", str(ws / "graphify-out"))
    assert paths.find_graph_json_upward() is None


def test_default_graph_json_falls_back_to_the_ancestor(ws):
    assert paths.default_graph_json() == str((ws / "graphify-out" / "graph.json").resolve())


def test_default_graph_json_keeps_the_cwd_path_when_nothing_is_found(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "GRAPHIFY_OUT", "graphify-out")
    monkeypatch.chdir(tmp_path)
    assert paths.default_graph_json() == str(paths.Path("graphify-out", "graph.json"))


# --- CLI read commands ---------------------------------------------------------


@pytest.mark.parametrize("argv", [
    ("query", "alpha"),
    ("explain", "alpha()"),
    ("path", "alpha()", "gamma()"),
    ("affected", "gamma()"),
    ("god-nodes",),
    ("cycles",),
])
def test_read_command_uses_the_ancestor_graph(ws, monkeypatch, capsys, argv):
    code, out, err = _run(monkeypatch, capsys, *argv)
    assert NOTE in err
    assert "graph file not found" not in err
    assert code in (None, 0), err
    assert NOTE not in out  # stdout stays parseable


def test_section_uses_the_ancestor_graph(ws, monkeypatch, capsys):
    """section then reads source text relative to the graph's root; only the
    graph lookup is asserted here."""
    _, _, err = _run(monkeypatch, capsys, "section", "alpha()")
    assert NOTE in err
    assert "graph file not found" not in err


def test_explicit_graph_is_never_substituted(ws, monkeypatch, capsys):
    missing = ws / "elsewhere" / "graph.json"
    code, _, err = _run(monkeypatch, capsys, "explain", "alpha()", "--graph", str(missing))
    assert NOTE not in err
    assert code not in (None, 0)


def test_graph_in_cwd_is_used_without_a_note(ws, monkeypatch, capsys):
    os.chdir(ws)
    code, out, err = _run(monkeypatch, capsys, "explain", "alpha()")
    assert NOTE not in err
    assert code is None
    assert "ID:        a" in out
