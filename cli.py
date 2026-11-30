"""命令列工具（測試／自動化用）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.detector import find_installation, fingerprint, is_running
from core.paths import ensure_layout, install_runtime_files
from core.state import AppState, Settings
from core.translator import Glossary
from core.utils import now_iso


def cmd_detect(args):
    ensure_layout()
    inst = find_installation(args.path or None)
    print(json.dumps(inst.to_dict(), ensure_ascii=False, indent=2))
    print("running:", is_running())


def cmd_status(args):
    ensure_layout()
    settings = Settings.load()
    state = AppState.load()
    inst = find_installation(settings.agy_path or args.path or None)
    from core.patcher import patch_status

    print("install:", inst.root)
    print("version:", inst.version)
    print("patch_state:", patch_status(inst, {"last_patch": state.last_patch, "previously_patched": state.previously_patched}))
    print("running:", is_running())
    print("glossary:", settings and "ok")


def cmd_apply(args):
    ensure_layout()
    install_runtime_files(force=True)
    settings = Settings.load()
    state = AppState.load()
    glossary = Glossary()
    inst = find_installation(settings.agy_path or args.path or None)
    from core.patcher import apply_patch

    token = ""
    try:
        token = (Path(__import__("core.paths", fromlist=["runtime_dir"]).runtime_dir()) / "collector.token").read_text().strip()
    except Exception:
        pass
    from core.paths import runtime_dir
    from core.utils import atomic_write_text
    from secrets import token_urlsafe

    if not token:
        token = token_urlsafe(24)
        atomic_write_text(runtime_dir() / "collector.token", token)
    collector_url = (
        f"http://127.0.0.1:{settings.collector_port}/api/missing"
        if settings.collector_autostart
        else ""
    )
    result = apply_patch(
        inst,
        glossary,
        launch_after=False,
        state={"last_patch": state.last_patch, "previously_patched": state.previously_patched},
        collector_url=collector_url,
        collector_token=token,
        report_missing=settings.report_missing,
        max_report_length=settings.max_report_length,
        dry_run=args.dry_run,
        auto_close=getattr(args, "close", False),
    )
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    if result.status in ("applied", "already_patched"):
        state.previously_patched = True
        state.last_patch = result.to_dict()
        state.last_patch.setdefault("original_asar_sha256", result.original_hash)
        state.last_patch.setdefault("patched_asar_sha256", result.patched_hash)
        state.last_patch.setdefault("agy_version", result.version)
        state.last_backup = result.backup_dir
        state.last_apply = now_iso()
        state.save()


def cmd_restore(args):
    ensure_layout()
    settings = Settings.load()
    state = AppState.load()
    inst = find_installation(settings.agy_path or args.path or None)
    from core.patcher import restore_patch
    from core.utils import sha256_file

    status = restore_patch(inst, current_hash=sha256_file(inst.app_asar), auto_close=getattr(args, "close", False))
    print("restore:", status)
    if status in ("restored", "already_original"):
        state.previously_patched = False
        state.last_patch = {}
        state.save()


def cmd_fingerprint(args):
    ensure_layout()
    settings = Settings.load()
    inst = find_installation(settings.agy_path or args.path or None)
    print(json.dumps(fingerprint(inst, deep_hash=args.deep), ensure_ascii=False, indent=2))


def cmd_scan(args):
    ensure_layout()
    from core.extractor import scan_install, diff_corpus
    from core.translator import Glossary

    settings = Settings.load()
    inst = find_installation(settings.agy_path or args.path or None)
    corpus = scan_install(inst.app_asar, max_bundles=args.bundles)
    g = Glossary()
    diff = diff_corpus(corpus, g)
    print("corpus:", len(corpus.items))
    print("new:", len(diff.new))
    print("untranslated:", len(diff.untranslated))
    print("translated:", diff.translated)
    if args.out:
        corpus.save(args.out)
        print("saved:", args.out)


def main():
    parser = argparse.ArgumentParser(prog="agy-zh-tw")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("detect")
    p.add_argument("--path")
    p.set_defaults(func=cmd_detect)
    p = sub.add_parser("status")
    p.add_argument("--path")
    p.set_defaults(func=cmd_status)
    p = sub.add_parser("apply")
    p.add_argument("--path")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--close", action="store_true", help="自動關閉正在執行的 Antigravity")
    p.set_defaults(func=cmd_apply)
    p = sub.add_parser("restore")
    p.add_argument("--path")
    p.add_argument("--close", action="store_true", help="自動關閉正在執行的 Antigravity")
    p.set_defaults(func=cmd_restore)
    p = sub.add_parser("fingerprint")
    p.add_argument("--path")
    p.add_argument("--deep", action="store_true")
    p.set_defaults(func=cmd_fingerprint)
    p = sub.add_parser("scan")
    p.add_argument("--path")
    p.add_argument("--bundles", type=int, default=4)
    p.add_argument("--out")
    p.set_defaults(func=cmd_scan)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
