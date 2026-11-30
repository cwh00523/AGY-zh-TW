import tempfile
from pathlib import Path

from core.translator import Glossary


def test_validate_placeholders_and_commands():
    with tempfile.TemporaryDirectory() as d:
        g = Glossary(Path(d) / "g.json")
        # 正確：保留 {name} 與 /model
        res = g.validate("Run /model {name}", "執行 /model {name}")
        assert res.ok, res.errors
        # 缺少佔位符
        res = g.validate("Hello {name}", "你好")
        assert not res.ok
        # 缺少指令
        res = g.validate("Use /plan", "使用計畫")
        assert not res.ok


def test_upsert_and_compile():
    with tempfile.TemporaryDirectory() as d:
        g = Glossary(Path(d) / "g.json")
        g.upsert("Settings", "設定", "translated", "ui")
        g.upsert("Search", "搜尋", "translated", "ui")
        g.save()
        assert g.stats()["translated"] == 2
        runtime = Path(d) / "runtime.json"
        g.compile_runtime(runtime)
        import json

        data = json.loads(runtime.read_text(encoding="utf-8"))
        assert data["entries"]["Settings"] == "設定"
        assert data["locale"] == "zh-TW"


def test_import_export():
    with tempfile.TemporaryDirectory() as d:
        g = Glossary(Path(d) / "g.json")
        g.upsert("A", "甲", "translated")
        out = Path(d) / "out.json"
        g.export_json(out)
        g2 = Glossary(Path(d) / "g2.json")
        stats = g2.import_file(out, overwrite=True)
        assert stats["added"] == 1
        assert g2.entries["A"]["zh"] == "甲"
