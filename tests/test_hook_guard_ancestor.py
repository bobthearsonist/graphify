"""`graphify hook-guard` run below the directory that holds the graph.

Agents work inside a git worktree or a package subdirectory while the graph
sits at the scan root above them. The guard must find that graph the way the
read commands do, and every output-dir lookup it makes (needs_update, the
query stamp, the per-session nudge budget) must use that graph's output dir
rather than a graphify-out under cwd.
"""
import io
import json
import sys

from graphify import __main__ as m
from graphify import paths


def _layout(tmp_path):
    """<root>/graphify-out/graph.json and an empty checkout dir below root."""
    root = tmp_path / "ws"
    out = root / "graphify-out"
    out.mkdir(parents=True)
    (out / "graph.json").write_text("{}", encoding="utf-8")
    checkout = root / "matching-1234-feature"
    (checkout / "src").mkdir(parents=True)
    return root, out, checkout


def _invoke(kind, payload, cwd, monkeypatch):
    monkeypatch.setattr("graphify.paths.GRAPHIFY_OUT", "graphify-out")
    monkeypatch.setattr("graphify.paths.GRAPHIFY_OUT_NAME", "graphify-out")
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(cwd)
    data = b"" if payload is None else json.dumps(payload).encode("utf-8")

    class _Stdin:
        def __init__(self, b):
            self.buffer = io.BytesIO(b)

    monkeypatch.setattr(sys, "stdin", _Stdin(data))
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    m._run_hook_guard(kind)
    return buf.getvalue()


def _ctx(out):
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


def _read(sid="s1"):
    return {"session_id": sid, "tool_name": "Read", "tool_input": {"file_path": "src/app.py"}}


def _search(sid="s1"):
    return {"session_id": sid, "tool_name": "Bash", "tool_input": {"command": "grep -rn foo ."}}


def test_search_nudges_from_below_the_graph(tmp_path, monkeypatch):
    _, _, checkout = _layout(tmp_path)
    out = _invoke("search", _search(), checkout, monkeypatch)
    assert "graphify query" in out


def test_read_nudges_from_below_the_graph(tmp_path, monkeypatch):
    _, _, checkout = _layout(tmp_path)
    out = _invoke("read", _read(), checkout, monkeypatch)
    assert "graphify query" in out


def test_nudge_names_the_ancestor_graph(tmp_path, monkeypatch):
    _, out_dir, checkout = _layout(tmp_path)
    out = _invoke("read", _read(), checkout, monkeypatch)
    assert (out_dir / "graph.json").as_posix() in _ctx(out)


def test_gemini_adds_the_nudge_from_below_the_graph(tmp_path, monkeypatch):
    _, _, checkout = _layout(tmp_path)
    out = json.loads(_invoke("gemini", None, checkout, monkeypatch))
    assert out["decision"] == "allow"
    assert "additionalContext" in out


def test_session_budget_is_kept_beside_the_graph_not_under_cwd(tmp_path, monkeypatch):
    _, out_dir, checkout = _layout(tmp_path)
    _invoke("read", _read("budget"), checkout, monkeypatch)
    assert (out_dir / "cache" / "hook_sessions" / "budget.nudges").is_file()
    assert not (checkout / "graphify-out").exists()


def test_needs_update_beside_the_ancestor_graph_marks_the_nudge_stale(tmp_path, monkeypatch):
    _, out_dir, checkout = _layout(tmp_path)
    (out_dir / "needs_update").write_text("1", encoding="utf-8")
    out = _invoke("search", {"tool_name": "Grep", "tool_input": {"pattern": "x", "path": "."}},
                  checkout, monkeypatch)
    assert "STALE" in _ctx(out)


def test_query_stamp_beside_the_ancestor_graph_silences_repeat_nudges(tmp_path, monkeypatch):
    """A query run from the checkout stamps the graph it used (the ancestor's),
    so the guard has to read the stamp from there too."""
    _, out_dir, checkout = _layout(tmp_path)
    stamp = out_dir / "cache" / "last_query_stamp"
    stamp.parent.mkdir(parents=True)
    stamp.write_text("x", encoding="utf-8")
    assert "graphify query" in _invoke("read", _read("q"), checkout, monkeypatch)
    assert _invoke("read", _read("q"), checkout, monkeypatch) == ""


def test_a_graph_under_cwd_still_wins(tmp_path, monkeypatch):
    root, out_dir, checkout = _layout(tmp_path)
    local = checkout / "graphify-out"
    local.mkdir()
    (local / "graph.json").write_text("{}", encoding="utf-8")
    _invoke("read", _read("local"), checkout, monkeypatch)
    assert (local / "cache" / "hook_sessions" / "local.nudges").is_file()
    assert not (out_dir / "cache").exists()


def test_silent_when_no_graph_exists_anywhere_up_the_tree(tmp_path, monkeypatch):
    lonely = tmp_path / "lonely" / "src"
    lonely.mkdir(parents=True)
    assert _invoke("search", _search(), lonely.parent, monkeypatch) == ""


def test_output_dir_scope_ends_with_the_guard(tmp_path, monkeypatch):
    _, _, checkout = _layout(tmp_path)
    _invoke("read", _read(), checkout, monkeypatch)
    assert paths.out_path("graph.json") == paths.Path("graphify-out", "graph.json")


def test_compact_resets_the_budget_kept_beside_the_ancestor_graph(tmp_path, monkeypatch):
    _, out_dir, checkout = _layout(tmp_path)
    monkeypatch.setenv("GRAPHIFY_HOOK_NUDGE_CAP", "1")
    assert "graphify query" in _invoke("read", _read("c"), checkout, monkeypatch)
    assert _invoke("read", _read("c"), checkout, monkeypatch) == ""
    restated = _invoke("compact", {"session_id": "c", "hook_event_name": "SessionStart",
                                   "source": "compact"}, checkout, monkeypatch)
    assert restated != ""
    assert "graphify query" in _invoke("read", _read("c"), checkout, monkeypatch)
