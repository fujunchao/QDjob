"""发行工具使用微型替代物料测边界，真实安装包由 Linux 离线构建验收。"""

import hashlib
import json
import os
import stat
from pathlib import Path
from zipfile import ZipFile

import pytest

from deploy import release


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "src"
    for name in release.SOURCES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(release.text(release.ROOT, name))
    for directory, lock in release.LOCKS.items():
        folder = root / directory
        folder.mkdir()
        wheel = folder / "demo-1.0-py3-none-any.whl"
        wheel.write_bytes(b"offline")
        (root / lock).write_text(f"demo==1.0 --hash=sha256:{release.sha(b'offline')}  # {wheel.name}\n")
    base = json.loads((root / release.BASE).read_bytes())
    (root / base["archive"]).write_bytes(b"fake-image")
    base["sha256"] = release.sha(b"fake-image")
    (root / release.BASE).write_text(json.dumps(base))
    return root


def test_package_repeatable_and_private_files_excluded(source, tmp_path):
    one, two = tmp_path / "one.zip", tmp_path / "two.zip"
    release.pack(source, source, one)
    private_data = os.urandom(32)
    for extra in ("config.json", "cookies/username.json", ".tmp_login/data", ".env", "QDjob/QDjob.py",
                  "QDjob_editor/core/Login.py", "QDjob_editor/core/enctrypt_qidian.py", "QDjob_editor/login_data.json",
                  "manager/profiles.json", "state/.webui_secret_key", "tests/test_private.py"):
        file = source / extra
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(private_data)
    os.utime(source / "LICENSE", (42, 42))
    release.pack(source, source, two)
    assert one.read_bytes() == two.read_bytes()
    assert private_data not in two.read_bytes()
    with ZipFile(one) as archive:
        manifest = json.loads(archive.read(release.MANIFEST))
        assert set(manifest["files"]) | {release.MANIFEST} == set(archive.namelist())
        assert "LICENSE" in manifest["files"] and manifest["version"] == release.VERSION
        assert manifest["files"]["LICENSE"]["sha256"] == hashlib.sha256(archive.read("LICENSE")).hexdigest()
    output = tmp_path / "clean"
    with pytest.raises(ValueError):
        release.verify(one, policy=source, expected="0" * 64, output=output)
    assert not output.exists()
    release.verify(one, policy=source, expected=release.sha(one.read_bytes()), output=output)
    assert release.check_directory(output) == json.loads((source / release.BASE).read_bytes())["id"]
    with pytest.raises(FileExistsError):
        release.verify(one, policy=source, output=output)
    (output / "other").touch()
    with pytest.raises(ValueError):
        release.check_directory(output)
    (output / "other").unlink()
    (output / "LICENSE").write_bytes(b"damaged")
    with pytest.raises(ValueError):
        release.check_directory(output)


@pytest.mark.parametrize("change", ["link", "hardlink", "directory", "wheel", "base", "extra", "ignore", "lock"])
def test_pack_fails_closed(source, tmp_path, change):
    output = tmp_path / "invalid.zip"
    if change in ("link", "hardlink"):
        file = source / "LICENSE"
        file.unlink()
        if change == "link":
            file.symlink_to(source / "pytest.ini")
        else:
            file.hardlink_to(source / "pytest.ini")
    elif change == "directory":
        (source / "QDjob").rename(tmp_path / "outside")
        (source / "QDjob").symlink_to(tmp_path / "outside", target_is_directory=True)
    elif change == "wheel":
        next((source / "wheels").iterdir()).write_bytes(b"wrong")
    elif change == "base":
        (source / "python-slim.tar").write_bytes(b"wrong")
    elif change == "extra":
        (source / "wheels/private.whl").touch()
    elif change == "ignore":
        (source / "Dockerfile.manage.dockerignore").write_text("**\n!config.json\n")
    elif change == "lock":
        (source / "requirements-linux.lock").write_text("-r ../other.txt\n")
    with pytest.raises(ValueError):
        release.pack(source, source, output)
    assert not output.exists()


@pytest.mark.parametrize("change", ["traversal", "extra", "link", "duplicate", "tamper", "missing"])
def test_bad_bundle_never_extracts_partial_files(source, tmp_path, change):
    clean, bad, out = tmp_path / "clean.zip", tmp_path / "bad.zip", tmp_path / "out"
    release.pack(source, source, clean)
    with ZipFile(clean) as original, ZipFile(bad, "x") as archive:
        for info in original.infolist():
            data = original.read(info)
            if info.filename == "LICENSE":
                if change == "traversal":
                    info.filename = "../escaped"
                elif change == "missing":
                    continue
                elif change == "link":
                    info.external_attr = (stat.S_IFLNK | 0o600) << 16
                elif change == "tamper":
                    data += b"wrong"
            archive.writestr(info, data)
        if change == "extra":
            archive.writestr("config.json", b"{}")
        if change == "duplicate":
            with pytest.warns(UserWarning):
                archive.writestr("LICENSE", b"duplicate")
    with pytest.raises(ValueError):
        release.verify(bad, output=out, policy=source)
    assert not out.exists() and not (tmp_path / "escaped").exists()


def test_verified_bundle_write_failure_removes_staging_directory(source, tmp_path, monkeypatch):
    archive, out = tmp_path / "clean.zip", tmp_path / "out"
    release.pack(source, source, archive)
    original_open = Path.open
    written = []

    def fail_during_extract(path, mode="r", *args, **kwargs):
        staged_or_published = path.parent == out or any(
            part.startswith(".out.tmp-") for part in path.parts
        )
        if "x" in mode and staged_or_published:
            if path.name == "LICENSE":
                raise OSError("simulated disk write failure")
            written.append(path.name)
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_during_extract)
    with pytest.raises(OSError, match="simulated disk write failure"):
        release.verify(archive, output=out, policy=source)

    assert written, "the failure should occur after at least one file was written"
    assert not out.exists()
    assert list(tmp_path.glob(".out.tmp-*")) == []


def test_release_inputs_cover_all_dockerfiles_and_runtime_pins():
    root = release.ROOT
    data = {name: release.text(root, name) for name in release.SOURCES}
    release.audit_contexts(data)
    base, hashes = release.materials(root)
    assert base["platform"] == "linux/amd64" and base["manifest"] != base["id"]
    assert len([n for n in hashes if n.startswith("wheels/")]) == 8
    assert len([n for n in hashes if n.startswith("test-wheels/")]) == 4
    runtime = {line.split()[0] for line in data["requirements-linux.lock"].decode().splitlines() if "==" in line}
    for name in ("requirements-manage.txt", "requirements-reports.txt"):
        assert set(data[name].decode().lower().splitlines()) <= runtime
    assert data["compose.orchestration.yml"].count(f":{release.VERSION}".encode()) == 4
    assert all(f"Dockerfile.{name}.dockerignore" in data for name in ("manage", "reports", "execution", "source", "profiles"))


def test_compare_checks_only_release_sources(source, tmp_path, monkeypatch, capsys):
    archive = tmp_path / "release.zip"
    release.pack(source, source, archive)
    digest = release.sha(archive.read_bytes())
    monkeypatch.setattr(release, "ROOT", source)
    monkeypatch.setattr("sys.argv", ["release.py", "compare", str(archive), "--sha256", digest])
    (source / "config.json").write_text("private-test-data")
    report = source / "QDjob_editor/runtime/run_reports.py"
    report.write_bytes(release.text(source, "QDjob_editor/runtime/run_reports.py").replace(b"\n", b"\r\n"))
    assert release.main() == 0
    same = json.loads(capsys.readouterr().out)
    assert same["changed"] == [] and same["checked"] == len(release.SOURCES) and same["sha256"] == digest
    report.write_text("private-test-data")
    (source / "tests/test_run_reports.py").write_text("changed")
    assert release.main() == 3
    result = capsys.readouterr().out
    assert json.loads(result)["changed"] == ["QDjob_editor/runtime/run_reports.py", "tests/test_run_reports.py"]
    assert "private-test-data" not in result and "config.json" not in result
    assert release.sha(archive.read_bytes()) == digest


def test_compare_rejects_bad_digest_before_reading_sources(source, tmp_path):
    archive = tmp_path / "release.zip"
    release.pack(source, source, archive)
    (source / "LICENSE").unlink()
    with pytest.raises(ValueError, match="整体指纹"):
        release.compare(archive, "0" * 64, source)
    with pytest.raises(ValueError, match="LICENSE"):
        release.compare(archive, release.sha(archive.read_bytes()), source)


def test_manage_locked_stage_rejects_phone_requirements_instead_of_missing_deps():
    root = release.ROOT
    dockerfile = release.text(root, "Dockerfile.manage").decode("utf-8")
    assert "FROM base AS locked" in dockerfile
    locked = dockerfile.split("FROM base AS locked", 1)[1].split("FROM ", 1)[0]
    assert "ARG MANAGE_REQUIREMENTS=requirements-manage.txt" in locked
    assert 'if [ "$MANAGE_REQUIREMENTS" != "requirements-manage.txt" ]' in locked
    assert "MANAGE_PACKAGES=online or offline" in locked
    assert "requirements-linux.lock" in locked

    def names(path):
        result = set()
        for line in release.text(root, path).decode("utf-8").splitlines():
            if "==" in line and not line.lstrip().startswith("#"):
                result.add(line.split("==", 1)[0].strip().lower())
        return result

    runtime = names("requirements-linux.lock")
    phone = names("requirements-manage-phone.txt")
    assert {"requests", "pycryptodome"} <= phone
    assert not ({"requests", "pycryptodome"} & runtime)
