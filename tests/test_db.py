from antigravity_gateway.db import TaskStore


def _mk(store: TaskStore, **kw):
    base = dict(requesting_agent="tester", project_id="demo", task_type="implement", prompt="do it")
    base.update(kw)
    return store.create_task(**base)


def test_create_and_get_roundtrip(tmp_path):
    store = TaskStore(str(tmp_path / "t.db"))
    task = _mk(store)
    assert task["task_id"].startswith("task_")
    assert task["execution_status"] == "queued"
    assert task["logs"] == []
    assert task["resource_usage"] == {}
    fetched = store.get_task(task["task_id"])
    assert fetched["prompt"] == "do it"


def test_update_and_json_fields(tmp_path):
    store = TaskStore(str(tmp_path / "t.db"))
    task = _mk(store)
    updated = store.update_task(task["task_id"], execution_status="running",
                                resource_usage={"total_tokens": 42})
    assert updated["execution_status"] == "running"
    assert updated["resource_usage"]["total_tokens"] == 42


def test_append_log_is_bounded_and_json(tmp_path):
    store = TaskStore(str(tmp_path / "t.db"))
    task = _mk(store)
    store.append_log(task["task_id"], {"event": "init"})
    store.append_log(task["task_id"], {"event": "result"})
    fetched = store.get_task(task["task_id"])
    assert [e["event"] for e in fetched["logs"]] == ["init", "result"]


def test_list_and_count_filters(tmp_path):
    store = TaskStore(str(tmp_path / "t.db"))
    _mk(store)
    _mk(store, task_type="plan")
    assert store.count_tasks(agent_id="tester") == 2
    assert store.count_tasks(agent_id="tester", statuses=["running"]) == 0
    assert len(store.list_tasks(agent_id="tester", status="queued")) == 2
    assert len(store.list_tasks(project_id="demo")) == 2


def test_audit_log(tmp_path):
    store = TaskStore(str(tmp_path / "t.db"))
    store.audit("tester", "submit", task_id="task_x", project_id="demo", detail={"a": 1})
    entries = store.list_audit()
    assert entries[0]["action"] == "submit"
    assert entries[0]["detail"] == {"a": 1}
