"""二开真实执行器状态快照与只读网页标识。"""

import json
import time
from pathlib import Path

import pytest

from runtime.execution_status import FILENAME, MAX_SNAPSHOT, publish_status, read_status
from webapp.web_editor import create_app

SHA = "0123456789abcdef" * 4
RUNNER = {"kind": "candidate", "version": "0.2.0-candidate.20261215", "artifact_sha256": SHA}
BASE = {"mode": "executable", "state": "active", "batch": "running", "exit_code": None}

BAD_RUNNERS = {
    "null": None,
    "list": ["candidate"],
    "string": "candidate",
    "empty": {},
    "missing-kind": {"version": RUNNER["version"], "artifact_sha256": SHA},
    "missing-version": {"kind": "candidate", "artifact_sha256": SHA},
    "missing-digest": {"kind": "candidate", "version": RUNNER["version"]},
    "extra-argv": {**RUNNER, "argv": ["/usr/bin/python3", "-c", "pass"]},
    "extra-log": {**RUNNER, "log": "/tmp/private.log"},
    "wrong-kind": {**RUNNER, "kind": "upstream"},
    "kind-case": {**RUNNER, "kind": "Candidate"},
    "kind-bool": {**RUNNER, "kind": True},
    "empty-version": {**RUNNER, "version": ""},
    "long-version": {**RUNNER, "version": "v" * 81},
    "numeric-version": {**RUNNER, "version": 2},
    "control-version": {**RUNNER, "version": "1.0\nforged"},
    "del-version": {**RUNNER, "version": "1.0\x7f"},
    "short-digest": {**RUNNER, "artifact_sha256": "a" * 63},
    "long-digest": {**RUNNER, "artifact_sha256": "a" * 65},
    "non-hex-digest": {**RUNNER, "artifact_sha256": "g" * 64},
    "upper-digest": {**RUNNER, "artifact_sha256": "A" * 64},
    "numeric-digest": {**RUNNER, "artifact_sha256": 123},
}


def write_snapshot(directory, **fields):
    snapshot = {"observed": time.time(), **BASE, **fields}
    (Path(directory) / FILENAME).write_text(json.dumps(snapshot), encoding="utf8")


def login(client):
    response = client.post("/api/auth/login", json={"password": "test-only"})
    assert response.status_code == 200
    return response.json["data"]["csrf_token"]


def test_snapshot_without_runner_matches_legacy_shape(tmp_path):
    execution = {"state": "closed", "exit_code": 7, "running": False, "private": "不应进入快照"}
    publish_status(tmp_path, "simulation", "paused", execution)
    raw = (tmp_path / FILENAME).read_bytes()
    data = json.loads(raw)
    assert set(data) == {"observed", "mode", "state", "batch", "exit_code"}
    assert "runner" not in data and "private" not in raw.decode()
    expected = {"availability": "fresh", "mode": "simulation", "state": "paused", "batch": "closed", "exit_code": 7}
    assert read_status(tmp_path) == expected
    # 旧版写出的无 runner 快照（即使带历史私有字段）仍返回与旧实现完全相同的结构。
    write_snapshot(tmp_path, mode="simulation", state="paused", batch="closed", exit_code=7,
                   id="private", issues=["legacy_enabled"])
    assert read_status(tmp_path) == expected


def test_candidate_runner_round_trips_through_snapshot_and_web(tmp_path, monkeypatch):
    publish_status(tmp_path, "executable", "active", {"state": "closed", "exit_code": 0}, runner=RUNNER)
    raw = (tmp_path / FILENAME).read_bytes()
    assert len(raw) <= MAX_SNAPSHOT and json.loads(raw)["runner"] == RUNNER
    expected = {
        "availability": "fresh", "mode": "executable", "state": "active", "batch": "closed",
        "exit_code": 0, "runner": RUNNER,
    }
    assert read_status(tmp_path) == expected

    public = tmp_path / "public"
    public.mkdir()
    publish_status(public, "executable", "active", {"state": "closed", "exit_code": 0}, runner=RUNNER)
    monkeypatch.setenv("QDJOB_STATUS_DIR", str(public))
    web = create_app(workdir=tmp_path / "web", password="test-only").test_client()
    assert web.get("/api/execution-status").status_code == 401
    login(web)
    assert web.get("/api/execution-status").json["data"] == expected
    page = web.get("/run")
    assert page.status_code == 200 and 'id="execution"' in page.text
    # 顶层私有字段不会随 runner 一并中继。
    snapshot = json.loads((public / FILENAME).read_text("utf8"))
    snapshot |= {"id": "private", "issues": ["legacy_enabled"], "argv": ["secret"]}
    (public / FILENAME).write_text(json.dumps(snapshot), encoding="utf8")
    assert web.get("/api/execution-status").json["data"] == expected


@pytest.mark.parametrize("runner", list(BAD_RUNNERS.values()), ids=list(BAD_RUNNERS))
def test_invalid_runner_in_snapshot_is_unavailable(tmp_path, runner):
    write_snapshot(tmp_path, runner=runner)
    assert read_status(tmp_path) == {"availability": "unavailable"}


def test_publish_rejects_invalid_runner_without_replacing_snapshot(tmp_path):
    execution = {"state": "running", "exit_code": None}
    publish_status(tmp_path, "executable", "active", execution, runner=RUNNER)
    before = (tmp_path / FILENAME).read_bytes()
    for name, runner in BAD_RUNNERS.items():
        if runner is None:
            continue
        with pytest.raises(ValueError):
            publish_status(tmp_path, "executable", "paused", execution, runner=runner)
        assert (tmp_path / FILENAME).read_bytes() == before, name


def test_invalid_runner_is_strict_even_when_snapshot_is_stale(tmp_path):
    write_snapshot(tmp_path, observed=time.time() - 31, runner={**RUNNER, "kind": "upstream"})
    assert read_status(tmp_path) == {"availability": "unavailable"}
    write_snapshot(tmp_path, observed=time.time() - 31, runner=RUNNER)
    assert read_status(tmp_path) == {"availability": "stale"}


@pytest.mark.parametrize("version", ["v" * 80, "0.2.0-" + "x" * 74, "版" * 80])
def test_max_length_runner_version_stays_within_snapshot_limit(tmp_path, version):
    runner = {**RUNNER, "version": version}
    publish_status(tmp_path, "executable", "draining", {"state": "closed", "exit_code": 0}, runner=runner)
    raw = (tmp_path / FILENAME).read_bytes()
    assert len(raw) <= MAX_SNAPSHOT
    assert read_status(tmp_path)["runner"] == runner


def test_snapshot_size_boundary_is_enforced(tmp_path):
    snapshot = {
        "observed": time.time(), "mode": "executable", "state": "paused", "batch": "idle",
        "exit_code": None, "runner": {**RUNNER, "version": "版" * 80},
    }
    raw = json.dumps(snapshot).encode()
    assert len(raw) <= MAX_SNAPSHOT
    path = tmp_path / FILENAME
    path.write_bytes(raw + b" " * (MAX_SNAPSHOT - len(raw)))
    assert read_status(tmp_path)["availability"] == "fresh"
    path.write_bytes(raw + b" " * (MAX_SNAPSHOT - len(raw) + 1))
    assert read_status(tmp_path) == {"availability": "unavailable"}


def test_publish_rejects_snapshots_over_byte_limit(tmp_path):
    execution = {"state": "idle", "exit_code": None}
    with pytest.raises(ValueError):
        publish_status(tmp_path, "executable", "paused", execution, runner={**RUNNER, "version": "v" * 81})
    with pytest.raises(ValueError):
        publish_status(tmp_path, "x" * 2000, "paused", execution)
    assert not (tmp_path / FILENAME).exists()
    assert list(tmp_path.iterdir()) == []


def test_reports_js_marks_candidate_and_keeps_legacy_labels():
    script = (Path(__file__).resolve().parents[1] / "QDjob_editor" / "web_static" / "reports.js").read_text("utf8")
    assert "!simulation && data.runner?.kind === 'candidate'" in script
    assert "'二开真实执行'" in script and "data.runner.version" in script
    assert "退出码 0 仅表示进程退出，不等于业务完成或成功" in script
    assert "simulation ? '模拟模式' : '独立程序'" in script
    assert "simulation ? '模拟任务不会产生真实业务结果' : '仅显示候选端状态'" in script
