"""二开真实执行器契约：manifest、摘要、环境、运行目录与实际子进程。"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from runtime import runner
from runtime.execution import ExecutionGate

ENTRY = Path(__file__).resolve().parents[1] / "QDjob_editor" / "execution_service.py"
PLAN = "23 8 * * *"


def _make(tmp_path, body='print("ok")\n', env=None):
    artifact = tmp_path / "artifact"
    (artifact / "QDjob").mkdir(parents=True)
    script = artifact / "QDjob" / "runner_stub.py"
    script.write_text(body, encoding="utf-8")
    (artifact / "QDjob" / "main.py").write_text('print("main")\n', encoding="utf-8")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    manifest = tmp_path / "runner.json"
    args = [
        "manifest",
        "--artifact-root", str(artifact),
        "--cwd", str(runtime),
        "--version", "test-0.1",
        "--argv", json.dumps([sys.executable, "-I", "-B", "-X", "utf8", str(script)]),
        "--output", str(manifest),
    ]
    for item in env or []:
        args.extend(["--env", item])
    assert runner.main(args) == 0
    return runner.load_runner(manifest), artifact, runtime, manifest, script


def test_manifest_roundtrip_and_digest_tamper(tmp_path, capsys):
    spec, artifact, runtime, manifest, script = _make(tmp_path)
    assert spec.kind == "candidate" and spec.version == "test-0.1"
    assert spec.cwd == runtime.resolve() and spec.argv[0] == sys.executable
    assert spec.log == runtime.resolve() / "logs" / "manual_run.log"
    assert len(spec.artifact_sha256) == 64
    (artifact / "QDjob" / "implant.py").write_text("print(1)\n", encoding="utf-8")
    with pytest.raises(ValueError, match="摘要不匹配"):
        runner.load_runner(manifest)
    capsys.readouterr()


def test_manifest_refuses_simulation_argument(tmp_path, capsys):
    artifact = tmp_path / "artifact"
    artifact.mkdir()
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    manifest = tmp_path / "bad.json"
    code = runner.main([
        "manifest", "--artifact-root", str(artifact), "--cwd", str(runtime),
        "--version", "test", "--argv", json.dumps([sys.executable, "--simulate"]),
        "--output", str(manifest),
    ])
    assert code == 2 and not manifest.exists()
    assert "模拟参数" in capsys.readouterr().err


def test_runner_env_is_allowlisted_and_manifest_can_add_values(tmp_path, monkeypatch):
    spec, *_ = _make(tmp_path, env=["QDJOB_TEST_ALLOWED=yes"])
    monkeypatch.setenv("QDJOB_TEST_SECRET", "must-not-leak")
    monkeypatch.setenv("PATH", "C:/bin")
    child = runner.child_environment(spec)
    assert child["PATH"] == "C:/bin" and child["QDJOB_TEST_ALLOWED"] == "yes"
    assert "QDJOB_TEST_SECRET" not in child


def test_runner_layout_is_disjoint_from_control_state(tmp_path):
    spec, *_ = _make(tmp_path)
    with pytest.raises(ValueError, match="重叠"):
        runner.validate_layout(spec, spec.cwd)
    with pytest.raises(ValueError, match="快照目录"):
        runner.validate_layout(spec, tmp_path / "state", spec.cwd)
    state = tmp_path / "state"
    status = tmp_path / "status"
    runner.validate_layout(spec, state, status)


def test_real_gate_runs_in_runtime_dir_and_records_runner(tmp_path, monkeypatch):
    body = (
        "import json, os, sys\n"
        "data = {'cwd': os.getcwd(), 'allowed': os.environ.get('QDJOB_TEST_ALLOWED'), 'secret': os.environ.get('QDJOB_TEST_SECRET')}\n"
        "open('child.json', 'w', encoding='utf-8').write(json.dumps(data))\n"
        "print('测试 - 开始执行', flush=True)\n"
    )
    spec, artifact, runtime, manifest, script = _make(tmp_path, body=body, env=["QDJOB_TEST_ALLOWED=yes"])
    monkeypatch.setenv("QDJOB_TEST_SECRET", "host-secret")
    work = tmp_path / "state"
    gate = ExecutionGate(
        work, spec.argv, runtime_dir=spec.cwd, environment=runner.child_environment(spec),
        log=spec.log, runner=spec.public(),
    )
    receipt = gate.submit("manual")
    assert receipt["ok"], receipt
    ended = gate.wait(receipt["id"], timeout=15)
    assert ended["state"] == "closed" and ended["exit_code"] == 0, ended
    child = json.loads((runtime / "child.json").read_text(encoding="utf-8"))
    assert Path(child["cwd"]).resolve() == runtime.resolve()
    assert not (work / "child.json").exists()
    assert child["allowed"] == "yes" and child["secret"] is None  # 宿主秘密变量不继承
    assert gate.log == runtime.resolve() / "logs" / "manual_run.log"
    log = gate.log.read_text(encoding="utf-8")
    assert f"run={receipt['id']}" in log and "批次结束" in log
    assert "执行 模拟" not in log
    assert gate.status(receipt["id"])["runner"] == spec.public()


def _request(work, action, expected=0):
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(ENTRY), action, "--workdir", str(work)],
        check=False, capture_output=True, timeout=12,
    )
    assert result.returncode == expected, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def test_runner_manifest_service_starts_paused_and_reports_runner(tmp_path, monkeypatch):
    spec, artifact, runtime, manifest, script = _make(tmp_path)
    old = tmp_path / "legacy"
    old.mkdir()
    (old / "crontab.txt").write_text(PLAN, encoding="utf-8")
    work = tmp_path / "state"
    monkeypatch.delenv("QDJOB_STATUS_DIR", raising=False)
    proc = subprocess.Popen([
        sys.executable, "-B", "-X", "utf8", str(ENTRY), "serve",
        "--runner-manifest", str(manifest), "--workdir", str(work),
        "--legacy-dir", str(old), "--expected-cron", PLAN,
    ], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            if proc.poll() is not None:
                pytest.fail(f"服务意外退出 {proc.communicate()}")
            try:
                info = _request(work, "status")
                break
            except (AssertionError, json.JSONDecodeError):
                time.sleep(0.05)
        else:
            pytest.fail("服务未就绪")
        assert info["mode"] == "executable" and info["state"] == "paused"
        assert info["runner"] == spec.public()
        assert info["issues"] == ["legacy_enabled"]
        assert _request(work, "stop")["ok"]
        assert proc.wait(timeout=8) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_runner_manifest_is_required_to_be_absolute(tmp_path):
    with pytest.raises(ValueError, match="绝对路径"):
        runner.load_runner("relative/runner.json")


@pytest.mark.skipif(os.name == "nt", reason="Windows 创建符号链接需要额外权限")
def test_manifest_accepts_normal_python_symlink_entry(tmp_path):
    artifact = tmp_path / "artifact"
    artifact.mkdir()
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    link = tmp_path / "python"
    link.symlink_to(sys.executable)
    manifest = tmp_path / "runner.json"
    assert runner.main([
        "manifest", "--artifact-root", str(artifact), "--cwd", str(runtime),
        "--version", "test", "--argv", json.dumps([str(link), "-I", "-B", "-X", "utf8", "-c", "pass"]),
        "--output", str(manifest),
    ]) == 0
    spec = runner.load_runner(manifest)
    assert spec.argv[0] == str(link)
