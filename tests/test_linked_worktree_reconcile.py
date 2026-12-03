"""Linked copies excluded by detection must not survive a full reconcile."""
import json
from pathlib import Path
import subprocess
import pytest

from graphify.detect import detect, ignored_predicate
from graphify.watch import _reconcile_existing_graph


def workspace(tmp_path):
    main = tmp_path / "app"
    main.mkdir()
    source = main / "a.py"
    source.write_text("def answer(): return 42\n", encoding="utf-8")
    def git(*args):
        subprocess.run(["git", "-C", str(main), *args], check=True, capture_output=True)
    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.com", "commit", "-qm", "fixture")
    linked = tmp_path / "app-feature"
    git("worktree", "add", "-q", "-b", "fixture-linked", str(linked))
    return source, linked / "a.py", linked


def test_predicate_matches_scan_for_linked_worktree(tmp_path):
    source, linked_source, linked = workspace(tmp_path)
    files = {Path(p).resolve() for group in detect(tmp_path)["files"].values() for p in group}
    assert source.resolve() in files
    assert linked_source.resolve() not in files
    assert ignored_predicate(tmp_path)(linked_source)
    # Scanning the linked copy itself is intentional, and a main checkout
    # outside the scan root must not suppress its only scanned copy.
    assert not ignored_predicate(linked)(linked_source)


@pytest.mark.parametrize("linked_node", [False, True])
def test_reconcile_prunes_node_edge_and_hyperedge_owned_by_linked_copy(tmp_path, linked_node):
    source, linked_source, _ = workspace(tmp_path)
    control = tmp_path / "unexplained.txt"
    control.write_text("still here", encoding="utf-8")
    nodes = [{"id": n, "label": n, "source_file": str(source), "_origin": "ast"} for n in ["a", "b"]]
    old = {"nodes": nodes + [{"id": "linked", "label": "linked", "source_file": str(linked_source), "_origin": "ast"},
                             {"id": "control", "label": "control", "source_file": str(control), "_origin": "semantic"}],
           "links": [{"source": "a", "target": "b", "relation": "references", "source_file": str(linked_source), "_origin": "semantic"},
                     {"source": "b", "target": "a", "relation": "references", "source_file": str(control), "_origin": "semantic"}],
           "hyperedges": [{"id": "linked-edge", "nodes": ["a", "b"], "source_file": str(linked_source)},
                          {"id": "control-edge", "nodes": ["a", "b"], "source_file": str(control)}]}
    if not linked_node:
        old["nodes"] = [n for n in old["nodes"] if n["id"] != "linked"]
    out = tmp_path / "graphify-out"
    out.mkdir()
    graph = out / "graph.json"
    graph.write_text(json.dumps(old), encoding="utf-8")
    result, _ = _reconcile_existing_graph(graph, {"nodes": nodes, "edges": [], "hyperedges": []},
        out=out, project_root=tmp_path, watch_root=tmp_path,
        code_files=[source], extract_targets=[source], full_rebuild=True,
        deleted_paths=set(), deleted_source_identities=set(),
        is_ignored_full=ignored_predicate(tmp_path))
    assert {n["id"] for n in result["nodes"]} == {"a", "b", "control"}
    assert [e["source_file"] for e in result["edges"]] == [control.relative_to(tmp_path).as_posix()]
    assert [h["id"] for h in result["hyperedges"]] == ["control-edge"]


def test_predicate_matches_scan_for_reincluded_linked_worktree(tmp_path):
    """An explicit `!` re-include keeps the linked copy in the scan, and the
    predicate watch uses for eviction must agree, or the next reconcile would
    drop what the build just added."""
    source, linked_source, _ = workspace(tmp_path)
    (tmp_path / ".graphifyignore").write_text("/*/\n!app/\n!app-feature/\n", encoding="utf-8")
    files = {Path(p).resolve() for group in detect(tmp_path)["files"].values() for p in group}
    assert source.resolve() in files
    assert linked_source.resolve() in files
    assert not ignored_predicate(tmp_path)(linked_source)


def test_predicate_sees_a_reinclude_in_a_nested_ignore_file(tmp_path):
    """The re-include may live in an ignore file between the scan root and the
    worktree; the predicate loads it before deciding, as the scan does."""
    group = tmp_path / "group"
    group.mkdir()
    source, linked_source, _ = workspace(group)
    (group / ".graphifyignore").write_text("!app-feature/\n", encoding="utf-8")
    files = {Path(p).resolve() for g in detect(tmp_path)["files"].values() for p in g}
    assert linked_source.resolve() in files
    assert not ignored_predicate(tmp_path)(linked_source)


def test_incremental_update_follows_a_change_to_the_reinclude_list(tmp_path):
    """Adding a worktree to the re-include list brings it in on the next
    incremental update, and dropping it evicts its nodes although its files
    are still on disk."""
    from graphify.watch import _rebuild_code

    workspace(tmp_path)
    ignore = tmp_path / ".graphifyignore"

    def sources():
        graph = json.loads((tmp_path / "graphify-out" / "graph.json").read_text(encoding="utf-8"))
        return {Path(n["source_file"]).parts[0] for n in graph["nodes"] if n.get("source_file")}

    ignore.write_text("/*/\n!app/\n", encoding="utf-8")
    assert _rebuild_code(tmp_path, acquire_lock=False) is True
    assert sources() == {"app"}

    ignore.write_text("/*/\n!app/\n!app-feature/\n", encoding="utf-8")
    assert _rebuild_code(tmp_path, incremental=True, acquire_lock=False) is True
    assert sources() == {"app", "app-feature"}

    ignore.write_text("/*/\n!app/\n", encoding="utf-8")
    assert _rebuild_code(tmp_path, incremental=True, acquire_lock=False) is True
    assert sources() == {"app"}


def test_reconcile_keeps_records_owned_by_reincluded_linked_copy(tmp_path):
    source, linked_source, _ = workspace(tmp_path)
    (tmp_path / ".graphifyignore").write_text("!app-feature/\n", encoding="utf-8")
    nodes = [{"id": n, "label": n, "source_file": str(source), "_origin": "ast"} for n in ["a", "b"]]
    old = {"nodes": list(nodes),
           "links": [{"source": "a", "target": "b", "relation": "references",
                      "source_file": str(linked_source), "_origin": "semantic"}],
           "hyperedges": [{"id": "linked-edge", "nodes": ["a", "b"], "source_file": str(linked_source)}]}
    out = tmp_path / "graphify-out"
    out.mkdir()
    graph = out / "graph.json"
    graph.write_text(json.dumps(old), encoding="utf-8")
    result, _ = _reconcile_existing_graph(graph, {"nodes": nodes, "edges": [], "hyperedges": []},
        out=out, project_root=tmp_path, watch_root=tmp_path,
        code_files=[source], extract_targets=[source], full_rebuild=True,
        deleted_paths=set(), deleted_source_identities=set(),
        is_ignored_full=ignored_predicate(tmp_path))
    linked_rel = linked_source.relative_to(tmp_path).as_posix()
    assert [e["source_file"] for e in result["edges"]] == [linked_rel]
    assert [h["id"] for h in result["hyperedges"]] == ["linked-edge"]
