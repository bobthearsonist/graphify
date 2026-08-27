"""Name lookups prefer the top-level directory the caller is standing in.

A workspace graph built over several sibling checkouts (a repo and its git
worktrees) holds the same symbol under several top-level directories, and
`explain`, `path` and `query` refuse such a tie. Run from inside one of those
directories, the copy under it is the one meant, so the tie is broken there.
Anywhere else the usual refusal, its candidate list and its exit code stand.
"""
from __future__ import annotations

import json

import graphify.__main__ as mainmod
from graphify.cli import EXIT_AMBIGUOUS

CANONICAL = "matching"
WORKTREE = "matching-1234-feature"


def _write_workspace_graph(tmp_path, nodes, links=()):
    """Write the graph where a real build puts it, <root>/graphify-out/graph.json,
    and create each top-level directory its nodes live under."""
    out_dir = tmp_path / "graphify-out"
    out_dir.mkdir()
    for n in nodes:
        (tmp_path / n["source_file"].split("/", 1)[0]).mkdir(exist_ok=True)
    p = out_dir / "graph.json"
    p.write_text(json.dumps({
        "directed": False, "multigraph": False, "graph": {},
        "nodes": nodes,
        "links": [
            {"source": a, "target": b, "relation": "calls", "confidence": "EXTRACTED"}
            for a, b in links
        ],
    }))
    return p


def _node(nid, label, source_file, **extra):
    return {"id": nid, "label": label, "source_file": source_file,
            "source_location": "L1", **extra}


def _worktree_graph(tmp_path):
    """Both copies define both symbols; only the worktree's branch has added
    the call between them, so a route exists in one copy and not the other."""
    return _write_workspace_graph(
        tmp_path,
        [
            _node("canon_handler", "shared_handler()", f"{CANONICAL}/svc.py"),
            _node("canon_helper", "shared_helper()", f"{CANONICAL}/util.py"),
            _node("wt_handler", "shared_handler()", f"{WORKTREE}/svc.py"),
            _node("wt_helper", "shared_helper()", f"{WORKTREE}/util.py"),
        ],
        links=[("wt_handler", "wt_helper")],
    )


def _run(monkeypatch, capsys, *argv):
    monkeypatch.setattr(mainmod, "_check_skill_version", lambda _: None)
    monkeypatch.setattr(mainmod.sys, "argv", ["graphify", *argv])
    try:
        mainmod.main()
    except SystemExit as exc:
        captured = capsys.readouterr()
        return exc.code, captured.out + captured.err
    captured = capsys.readouterr()
    return None, captured.out + captured.err


# --- explain -----------------------------------------------------------------


def test_explain_from_a_worktree_answers_about_that_worktree(monkeypatch, tmp_path, capsys):
    p = _worktree_graph(tmp_path)
    monkeypatch.chdir(tmp_path / WORKTREE)
    code, out = _run(monkeypatch, capsys, "explain", "shared_handler()", "--graph", str(p))
    assert code is None
    assert "ID:        wt_handler" in out
    assert "Ambiguous" not in out


def test_explain_from_the_canonical_repo_answers_about_it(monkeypatch, tmp_path, capsys):
    """The tie-break follows cwd; it does not favour either directory by name."""
    p = _worktree_graph(tmp_path)
    monkeypatch.chdir(tmp_path / CANONICAL)
    code, out = _run(monkeypatch, capsys, "explain", "shared_handler()", "--graph", str(p))
    assert code is None
    assert "ID:        canon_handler" in out


def test_explain_from_a_subdirectory_uses_its_top_level_directory(monkeypatch, tmp_path, capsys):
    p = _worktree_graph(tmp_path)
    nested = tmp_path / WORKTREE / "src" / "deep"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)
    code, out = _run(monkeypatch, capsys, "explain", "shared_handler()", "--graph", str(p))
    assert code is None
    assert "ID:        wt_handler" in out


def test_explain_at_the_scan_root_still_refuses(monkeypatch, tmp_path, capsys):
    """cwd singles out nothing at the root, so the refusal and exit code stand."""
    p = _worktree_graph(tmp_path)
    monkeypatch.chdir(tmp_path)
    code, out = _run(monkeypatch, capsys, "explain", "shared_handler()", "--graph", str(p))
    assert code == EXIT_AMBIGUOUS
    assert f"{CANONICAL}/svc.py" in out
    assert f"{WORKTREE}/svc.py" in out


def test_explain_outside_the_scan_root_still_refuses(monkeypatch, tmp_path, capsys):
    root = tmp_path / "ws"
    root.mkdir()
    p = _worktree_graph(root)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    code, out = _run(monkeypatch, capsys, "explain", "shared_handler()", "--graph", str(p))
    assert code == EXIT_AMBIGUOUS


def test_explain_from_an_unrelated_top_level_directory_still_refuses(monkeypatch, tmp_path, capsys):
    """No candidate lives under cwd's directory: nothing to prefer, so refuse."""
    p = _worktree_graph(tmp_path)
    (tmp_path / "platform").mkdir()
    monkeypatch.chdir(tmp_path / "platform")
    code, out = _run(monkeypatch, capsys, "explain", "shared_handler()", "--graph", str(p))
    assert code == EXIT_AMBIGUOUS


def test_a_tie_inside_the_callers_own_directory_is_still_refused(monkeypatch, tmp_path, capsys):
    """Narrowing never invents a winner: two files under cwd's directory that
    both define the name are a real ambiguity, listed without the other copy."""
    p = _write_workspace_graph(tmp_path, [
        _node("a", "shared_handler()", f"{CANONICAL}/a.py"),
        _node("b", "shared_handler()", f"{CANONICAL}/b.py"),
        _node("wt", "shared_handler()", f"{WORKTREE}/a.py"),
    ])
    monkeypatch.chdir(tmp_path / CANONICAL)
    code, out = _run(monkeypatch, capsys, "explain", "shared_handler()", "--graph", str(p))
    assert code == EXIT_AMBIGUOUS
    assert f"{CANONICAL}/a.py" in out and f"{CANONICAL}/b.py" in out
    assert f"{WORKTREE}/a.py" not in out


def test_merged_graph_nodes_are_not_narrowed(monkeypatch, tmp_path, capsys):
    """In a `graphify merge` output source_file is relative to each repo, so its
    first segment says nothing about cwd and must not break the tie."""
    p = _write_workspace_graph(tmp_path, [
        _node("a::h", "shared_handler()", f"{CANONICAL}/svc.py", repo="a"),
        _node("b::h", "shared_handler()", "other/svc.py", repo="b"),
    ])
    monkeypatch.chdir(tmp_path / CANONICAL)
    code, _ = _run(monkeypatch, capsys, "explain", "shared_handler()", "--graph", str(p))
    assert code == EXIT_AMBIGUOUS


# --- query and path ------------------------------------------------------------


def test_query_for_an_exact_name_from_a_worktree_is_not_refused(monkeypatch, tmp_path, capsys):
    p = _worktree_graph(tmp_path)
    monkeypatch.chdir(tmp_path / WORKTREE)
    code, out = _run(monkeypatch, capsys, "query", "shared_handler()", "--graph", str(p))
    assert code != EXIT_AMBIGUOUS
    assert "Ambiguous" not in out
    assert "shared_handler()" in out


def test_query_for_an_exact_name_at_the_root_is_still_refused(monkeypatch, tmp_path, capsys):
    p = _worktree_graph(tmp_path)
    monkeypatch.chdir(tmp_path)
    code, out = _run(monkeypatch, capsys, "query", "shared_handler()", "--graph", str(p))
    assert code == EXIT_AMBIGUOUS
    assert "Ambiguous" in out


def test_path_from_a_worktree_routes_through_that_worktree(monkeypatch, tmp_path, capsys):
    p = _worktree_graph(tmp_path)
    monkeypatch.chdir(tmp_path / WORKTREE)
    code, out = _run(monkeypatch, capsys,
                     "path", "shared_handler()", "shared_helper()", "--graph", str(p))
    assert code is None
    assert "Shortest path (1 hops):" in out


def test_path_from_the_canonical_repo_routes_through_it(monkeypatch, tmp_path, capsys):
    """Same query, other checkout: the call exists only on the worktree's
    branch, so the canonical copy has no route."""
    p = _worktree_graph(tmp_path)
    monkeypatch.chdir(tmp_path / CANONICAL)
    code, out = _run(monkeypatch, capsys,
                     "path", "shared_handler()", "shared_helper()", "--graph", str(p))
    assert code == 0
    assert "No directed path found" in out


def test_path_at_the_root_is_still_refused(monkeypatch, tmp_path, capsys):
    p = _worktree_graph(tmp_path)
    monkeypatch.chdir(tmp_path)
    code, out = _run(monkeypatch, capsys,
                     "path", "shared_handler()", "shared_helper()", "--graph", str(p))
    assert code == EXIT_AMBIGUOUS
