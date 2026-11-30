import json
import tempfile
from pathlib import Path

from core.asar import AsarArchive, repack, verify_repack, write_asar_from_dir


def make_fixture(root: Path):
    (root / "a").mkdir()
    (root / "a" / "b.txt").write_text("hello", encoding="utf-8")
    (root / "top.json").write_text(json.dumps({"x": 1}), encoding="utf-8")
    (root / "empty").mkdir()


def test_roundtrip_and_repack():
    with tempfile.TemporaryDirectory() as d:
        src_dir = Path(d) / "src"
        src_dir.mkdir()
        make_fixture(src_dir)
        asar = Path(d) / "test.asar"
        write_asar_from_dir(src_dir, asar)
        with AsarArchive(asar) as arc:
            assert "a/b.txt" in arc.list_paths()
            assert arc.read("a/b.txt") == b"hello"
            assert arc.read("top.json") == b'{"x": 1}'
        # repack with replacement
        new = Path(d) / "new.asar"
        repack(asar, new, {"a/b.txt": b"world"})
        with AsarArchive(new) as arc:
            assert arc.read("a/b.txt") == b"world"
            assert arc.read("top.json") == b'{"x": 1}'
        problems = verify_repack(asar, new, {"a/b.txt": b"world"})
        assert problems == [], problems


def test_missing_member_raises():
    with tempfile.TemporaryDirectory() as d:
        src_dir = Path(d) / "src"
        src_dir.mkdir()
        (src_dir / "x.txt").write_text("x", encoding="utf-8")
        asar = Path(d) / "t.asar"
        write_asar_from_dir(src_dir, asar)
        try:
            repack(asar, Path(d) / "n.asar", {"nope.txt": b"y"})
        except Exception as e:
            assert "不存在" in str(e)
        else:
            raise AssertionError("expected error")
