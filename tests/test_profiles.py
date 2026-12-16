"""使用独立目录和虚构数据验证本地版本表与档案。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core.profiles import ProfileStore


def test_builtin_versions_are_independent_of_entrypoint_and_workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "other" / "tool.py")])
    workdir = tmp_path / "state"
    versions = ProfileStore(workdir).versions()
    assert len(versions) == 6
    assert versions[0] == dict(version="7.9.420", versioncode="1656", sdkversion="401", source="builtin")
    assert versions[-1]["versioncode"] == "1716"
    assert not workdir.exists()


def test_update_is_persistent_and_preserves_other_profiles(tmp_path):
    store = ProfileStore(tmp_path)
    store.save_profile("样例甲", note="A", version=("7.9.420", "1656"))
    store.save_profile("样例乙", note="另一项")
    store.save_profile("  样例甲  ", note="B")
    reopened = ProfileStore(tmp_path)
    assert reopened.profiles() == [
        dict(name="样例甲", note="B", version=dict(version="7.9.420", versioncode="1656")),
        dict(name="样例乙", note="另一项", version=None),
    ]
    reopened.save_profile("样例甲", version=None)
    assert store.profiles()[0] == dict(name="样例甲", note="B", version=None)
    reopened.delete_profile("样例甲")
    assert store.profiles() == [dict(name="样例乙", note="另一项", version=None)]
    with pytest.raises(ValueError, match="不存在"):
        store.delete_profile("样例甲")


def test_version_pair_order_override_and_reference_integrity(tmp_path):
    store = ProfileStore(tmp_path)
    original = store.versions()
    store.save_version("7.9.420", 1656, "402")
    store.save_version("7.9.420", "9001", "403")
    store.save_version("7.9.420", "9001", "404")
    reopened = ProfileStore(tmp_path)
    assert reopened.versions() == [
        dict(original[0], sdkversion="402", source="override"),
        *original[1:],
        dict(version="7.9.420", versioncode="9001", sdkversion="404", source="local"),
    ]
    store.save_profile("内置", version=("7.9.420", 1656))
    store.save_profile("本地", version=("7.9.420", "9001"))
    reopened.delete_version("7.9.420", "1656")
    assert store.versions()[0] == original[0]
    with pytest.raises(ValueError, match="关联"):
        reopened.delete_version("7.9.420", 9001)
    store.save_profile("本地", version=None)
    store.delete_version("7.9.420", "9001")
    assert reopened.versions() == original
    with pytest.raises(ValueError, match="不存在"):
        store.delete_version("7.9.420", 1656)
    with pytest.raises(ValueError, match="不存在"):
        store.save_profile("缺失", version=("7.9.420", 9001))
    assert [row["name"] for row in store.profiles()] == ["内置", "本地"]


@pytest.mark.parametrize(
    "filename,raw",
    [
        ("versions.json", b"{"),
        ("versions.json", b'{"versions":[{"version":"7.9.420"}]}'),
        ("versions.json", b'{"versions":[{"version":"7","versioncode":true}]}'),
        ("versions.json", b'{"versions":[],"versions":[]}'),
        ("profiles.json", b""),
        ("profiles.json", b'{"profiles":{}}'),
        ("profiles.json", b'{"profiles":[{"name":"x"},{"name":" x "}]}'),
        ("profiles.json", b'{"profiles":[{"name":"x","version":false}]}'),
        ("profiles.json", b"\xff"),
    ],
)
def test_broken_file_blocks_reads_and_changes_without_replacement(tmp_path, filename, raw):
    target = tmp_path / filename
    target.write_bytes(raw)
    store = ProfileStore(tmp_path)
    if filename == "profiles.json":
        actions = [store.profiles, lambda: store.save_profile("x"), lambda: store.delete_profile("x")]
    else:
        actions = [
            store.versions,
            lambda: store.save_version("7", 1, 401),
            lambda: store.delete_version("7", 1),
        ]
    for action in actions:
        with pytest.raises(ValueError, match=filename):
            action()
        assert target.read_bytes() == raw


def test_unknown_fields_survive_edits_but_are_not_exposed(tmp_path):
    vp = tmp_path / "versions.json"
    pp = tmp_path / "profiles.json"
    version = dict(version="7.9.420", versioncode=1656, sdkversion=401, extra=123)
    profile = dict(
        name="测试",
        note="原备注",
        extra={"value": 7},
        version=dict(version="7.9.420", versioncode="1656", extra=4),
    )
    vp.write_text(json.dumps(dict(other=1, versions=[version])), encoding="utf8")
    pp.write_text(json.dumps(dict(other=2, profiles=[profile])), encoding="utf8")
    store = ProfileStore(tmp_path)
    store.save_version("7.9.420", "1656", 402)
    store.save_profile("测试", note="改备注")
    assert json.loads(vp.read_text("utf8")) == dict(other=1, versions=[dict(version, sdkversion="402")])
    assert json.loads(pp.read_text("utf8")) == dict(other=2, profiles=[dict(profile, note="改备注")])
    assert "extra" not in str(store.versions() + store.profiles())


def test_invalid_values_do_not_change_the_catalog_or_the_profile(tmp_path):
    store = ProfileStore(tmp_path)
    store.save_profile("甲", note="保留", version=("7.9.420", "1656"))
    before = store.profiles()
    for name in ["  ", "长度" * 21, 123, "换\n行"]:
        with pytest.raises(ValueError):
            store.save_profile(name)
    for note in [12, "x" * 501]:
        with pytest.raises(ValueError):
            store.save_profile("甲", note=note)
    for pair in ["ab", ("a",), ("7.9.420", False)]:
        with pytest.raises(ValueError):
            store.save_profile("甲", version=pair)
    for version in [("", "42", 401), ("7.9.420", " ", 401), ("7", True, 401), ("7", 2, None)]:
        with pytest.raises(ValueError):
            store.save_version(*version)
    assert store.profiles() == before
    assert not (tmp_path / "versions.json").exists()


def test_workdir_cannot_be_the_builtin_directory_or_the_original_application(tmp_path):
    root = Path(__file__).resolve().parents[1] / "QDjob_editor"
    with pytest.raises(ValueError, match="独立"):
        ProfileStore(root)
    (tmp_path / "config.json").write_text("{}", encoding="utf8")
    with pytest.raises(ValueError, match="独立"):
        ProfileStore(tmp_path).save_profile("示例")
    assert not (tmp_path / "profiles.json").exists()


def test_lock_covers_both_files_and_failed_replace_preserves_original(tmp_path, monkeypatch):
    from runtime.local_files import process_lock

    store = ProfileStore(tmp_path)
    store.save_profile("测试", note="保留")
    before = (tmp_path / "profiles.json").read_bytes()
    with process_lock(tmp_path / ".profiles.lock") as acquired:
        assert acquired
        assert store.profiles()[0]["note"] == "保留"
        for action in [
            lambda: store.save_profile("测试", note="新"),
            lambda: store.delete_profile("测试"),
            lambda: store.save_version("7", 9, 401),
            lambda: store.delete_version("7", 9),
        ]:
            with pytest.raises(ValueError, match="写入中"):
                action()

    def fail(*_):
        raise OSError("模拟替换失败")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        store.save_profile("测试", note="新")
    assert (tmp_path / "profiles.json").read_bytes() == before
    assert not list(tmp_path.glob(".tmp_*"))
    assert not (tmp_path / "versions.json").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux 容器的独立目录隔离")
def test_no_link_to_foreign_catalog(tmp_path):
    outside = tmp_path / "other"
    outside.write_text('{"versions":[]}', encoding="utf8")
    path = tmp_path / "versions.json"
    path.symlink_to(outside)
    with pytest.raises(ValueError, match="符号链接"):
        ProfileStore(tmp_path).save_version("7.9.420", 1656, 401)
    assert path.is_symlink() and outside.read_text("utf8") == '{"versions":[]}'


def test_command_line_roundtrip_without_application_files(tmp_path):
    script = Path(__file__).resolve().parents[1] / "QDjob_editor" / "manage_profiles.py"
    state = tmp_path / "isolated"

    def call(*args, ok=True):
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", script, "--workdir", state, *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            encoding="utf8",
            timeout=10,
        )
        if not ok:
            assert proc.returncode == 1 and not proc.stdout and "Traceback" not in proc.stderr
            return proc.stderr
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    assert len(call("versions")) == 6 and call("profiles") == []
    assert not state.exists()
    call("save-version", "7.9.999", "9001", "450")
    call("save-profile", "演练", "--note", "离线", "--version", "7.9.999", "9001")
    call("save-profile", "演练", "--note", "已复核")
    assert call("profiles")[0] == dict(
        name="演练", note="已复核", version=dict(version="7.9.999", versioncode="9001")
    )
    assert "关联" in call("delete-version", "7.9.999", "9001", ok=False)
    call("save-profile", "演练", "--clear-version")
    call("delete-version", "7.9.999", "9001")
    call("delete-profile", "演练")
    assert call("profiles") == [] and len(call("versions")) == 6
    assert {f.name for f in state.iterdir()} == {"versions.json", "profiles.json", ".profiles.lock"}
    (state / "profiles.json").write_text("私有原文", encoding="utf8")
    error = call("save-profile", "演练", ok=False)
    assert "profiles.json" in error and "私有原文" not in error


def test_nonstandard_json_and_invalid_utf8_text_cannot_destroy_unknown_values(tmp_path):
    path = tmp_path / "profiles.json"
    raw = b'{"profiles":[],"future":NaN}'
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="profiles.json"):
        ProfileStore(tmp_path).save_profile("演练")
    assert path.read_bytes() == raw
    path.write_bytes(b'{"profiles":[{"name":"x","note":"\\ud800"}]}')
    with pytest.raises(ValueError, match="profiles.json"):
        ProfileStore(tmp_path).profiles()


def test_builtin_upgrade_keeps_explicit_override_and_profile_key(tmp_path):
    # 用临时副本模拟换镜像；不接触项目内置表或导入路径。
    import shutil

    package = Path(__file__).resolve().parents[1] / "QDjob_editor"
    image = tmp_path / "image"
    for path in (
        "manage_profiles.py",
        "runtime/__init__.py",
        "runtime/local_files.py",
        "core/__init__.py",
        "core/profiles.py",
    ):
        (image / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(package / path, image / path)
    table = image / "versions.json"
    key = dict(version="7.9.420", versioncode="1656")
    newer = dict(version="7.9.999", versioncode="9999", sdkversion="450")

    def cli(*args):
        data = subprocess.check_output(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                image / "manage_profiles.py",
                "--workdir",
                tmp_path / "state",
                *args,
            ],
            cwd=tmp_path,
            timeout=10,
        )
        return json.loads(data)

    table.write_text(json.dumps({"versions": [dict(key, sdkversion="401")]}), encoding="utf8")
    cli("save-version", "7.9.420", "1656", "401")
    cli("save-profile", "演练", "--version", "7.9.420", "1656")
    table.write_text(json.dumps({"versions": [newer, dict(key, sdkversion="402")]}), encoding="utf8")
    assert cli("versions")[1] == dict(key, sdkversion="401", source="override")
    cli("delete-version", "7.9.420", "1656")
    assert cli("versions")[1] == dict(key, sdkversion="402", source="builtin")
    assert cli("profiles")[0]["version"] == key
    cli("save-version", "7.9.420", "1656", "403")
    table.write_text(json.dumps({"versions": [newer]}), encoding="utf8")
    assert cli("versions")[1] == dict(key, sdkversion="403", source="local")
    assert cli("profiles")[0]["version"] == key


def test_profile_task_switches_persist_with_profile_without_changing_cli_shape(tmp_path):
    store = ProfileStore(tmp_path)
    store.save_profile("演练", note="普通备注")
    before = store.profiles()
    assert store.tasks("演练")["签到任务"] is True
    store.save_tasks("演练", {"签到任务": False, "阅读时长上报": False})
    assert ProfileStore(tmp_path).tasks("演练")["签到任务"] is False
    assert ProfileStore(tmp_path).tasks("演练")["章节卡任务"] is True
    assert store.profiles() == before
    raw = json.loads((tmp_path / "profiles.json").read_text(encoding="utf8"))
    assert raw["profiles"][0]["tasks"]["签到任务"] is False
    store.delete_profile("演练")
    assert store.profiles() == []
    assert "演练" not in (tmp_path / "profiles.json").read_text(encoding="utf8")


def test_invalid_or_corrupt_profile_task_switches_are_rejected_without_data_loss(tmp_path):
    store = ProfileStore(tmp_path)
    store.save_profile("保留")
    before = (tmp_path / "profiles.json").read_bytes()
    for changes in [{}, {"签到任务": 1}, {"陌生任务": True}, None]:
        with pytest.raises(ValueError, match="任务"):
            store.save_tasks("保留", changes)
    assert (tmp_path / "profiles.json").read_bytes() == before
    invalid = '{"profiles":[{"name":"保留","tasks":{"签到任务":1}}]}'.encode("utf8")
    (tmp_path / "profiles.json").write_bytes(invalid)
    with pytest.raises(ValueError, match="损坏"):
        store.profiles()
    assert (tmp_path / "profiles.json").read_bytes() == invalid
