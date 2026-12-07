from pathlib import Path

from antigravity_gateway.worktree import WorktreeManager


def test_worktree_lifecycle(tmp_path, demo_repo):
    mgr = WorktreeManager(str(tmp_path / "wt"))
    wt_path, branch = mgr.create("demo", str(demo_repo), "task_abc123")
    assert branch == "agw/task_abc123"
    assert Path(wt_path, "app.py").exists()

    Path(wt_path, "new_file.txt").write_text("hello", encoding="utf-8")
    Path(wt_path, "app.py").write_text("def add(a, b):\n    return a + b + 0\n", encoding="utf-8")
    diff = mgr.diff("demo", wt_path)
    assert "new_file.txt" in diff["untracked_files"]
    assert "app.py" in diff["status"]

    mgr.remove("demo", str(demo_repo), wt_path)
    assert not Path(wt_path).exists()


def test_worktree_create_is_idempotent(tmp_path, demo_repo):
    mgr = WorktreeManager(str(tmp_path / "wt"))
    first = mgr.create("demo", str(demo_repo), "task_same")
    second = mgr.create("demo", str(demo_repo), "task_same")
    assert first == second
