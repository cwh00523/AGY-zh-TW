import json
import os
import tempfile
from pathlib import Path

from core.asar import AsarArchive, write_asar_from_dir
from core.detector import AgyInstall
from core.patcher import apply_patch, restore_patch
from core.translator import Glossary
from core.utils import sha256_file


def _fixture_install(tmp: Path) -> AgyInstall:
    src = tmp / "src"
    dist = src / "dist"
    dist.mkdir(parents=True)
    (dist / "preload.js").write_text("console.log('preload');\n", encoding="utf-8")
    (dist / "main.js").write_text("console.log('main');\n", encoding="utf-8")
    (dist / "utils.js").write_bytes(
        b"const webPreferences = {\n"
        b"            nodeIntegration: false,\n"
        b"            contextIsolation: true,\n"
        b"            preload: 'x.js',\n"
        b"        };\n"
    )
    (src / "package.json").write_text(json.dumps({"name": "fake", "version": "9.9.9"}), encoding="utf-8")
    resources = tmp / "resources"
    resources.mkdir(exist_ok=True)
    asar = resources / "app.asar"
    write_asar_from_dir(src, asar)
    exe = tmp / "Antigravity.exe"
    exe.write_bytes(b"fake exe without fuse sentinel" * 100)
    return AgyInstall(root=tmp, exe=exe, resources=resources, app_asar=asar, version="9.9.9", electron_version="99.0.0")


def _prepare(monkeypatch, tmp: Path):
    import core.patcher

    monkeypatch.setattr(core.patcher, "is_running", lambda: False)
    monkeypatch.setenv("AGYZH_DATA_DIR", str(tmp / "data"))
    (tmp / "data").mkdir(exist_ok=True)


def test_apply_and_restore_roundtrip(monkeypatch):
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        _prepare(monkeypatch, tmp)
        install = _fixture_install(tmp)
        glossary = Glossary(tmp / "g.json")
        glossary.upsert("Settings", "\u8a2d\u5b9a", "translated")
        result = apply_patch(
            install,
            glossary,
            runtime=tmp / "runtime",
            launch_after=False,
            state={},
            collector_url="",
            collector_token="token",
            report_missing=False,
            max_report_length=100,
            dry_run=False,
        )
        assert result.status == "applied", result.warnings
        assert (tmp / "runtime" / "translator.js").exists()
        with AsarArchive(install.app_asar) as arc:
            assert b"AGY_ZH_TW_PATCH:v2" in arc.read("dist/preload.js")
            assert b"sandbox: false" in arc.read("dist/utils.js")
        status = restore_patch(install, current_hash=sha256_file(install.app_asar))
        assert status == "restored"
        with AsarArchive(install.app_asar) as arc:
            assert b"AGY_ZH_TW_PATCH:v2" not in arc.read("dist/preload.js")
            assert b"sandbox: false" not in arc.read("dist/utils.js")


def test_dry_run_does_not_write(monkeypatch):
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        _prepare(monkeypatch, tmp)
        install = _fixture_install(tmp)
        glossary = Glossary(tmp / "g.json")
        before = sha256_file(install.app_asar)
        result = apply_patch(
            install,
            glossary,
            runtime=tmp / "runtime",
            state={},
            dry_run=True,
        )
        assert result.status == "dry_run"
        assert sha256_file(install.app_asar) == before
