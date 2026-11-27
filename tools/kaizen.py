"""改善メモの記録・一覧・締めと、ルールの控え・復元を行う。/kaizen と /add-knowledge のスキルから使う。

使い方:
  python3 tools/kaizen.py note "<何が起きたか>"          メモを手で足す
  python3 tools/kaizen.py report                         未処理のメモと最近の変更を一覧する
  python3 tools/kaizen.py close --status adopted --ids K-... [K-...] [--memo "..."]
                                                         メモを処理済みにして archive.jsonl に移す
                                                         status: adopted（反映した）/ rejected（見送り）/ duplicate（重複）
  python3 tools/kaizen.py log --title "..." --files "CLAUDE.md" --reason "..." --ids K-... [K-...] [--snapshot <控えの名前>] [--local]
                                                         反映した変更を kaizen/CHANGELOG.md に記録する
                                                         --local: この環境だけの変更（ナレッジの登録など）を
                                                                  kaizen/CHANGELOG.local.md（git に入らない）に記録する
  python3 tools/kaizen.py snapshot                       ルールと登録の控えを kaizen/snapshots/<日時>/ に取る（反映の前に使う）
  python3 tools/kaizen.py restore <控えの名前> [--only rules|knowledge] [--dry-run]
                                                         控えの内容に戻す（戻す前の状態も控えに取る）
                                                         --only rules: ルールだけ / knowledge: ナレッジの登録だけ
                                                         --dry-run: 戻すと変わるファイルを示すだけで、何も変えない
"""
from __future__ import annotations

import argparse
import datetime as _dt
import filecmp
import shutil
import sys
from collections import Counter
from pathlib import Path

# 共通部品が壊れていても、控えの取得とルールの復元（restore --only rules）だけは動くようにする
try:
    import wb_common as wb
    WB_ERROR = None
except Exception as e:  # 文法の誤りなど
    wb = None
    WB_ERROR = e

ROOT = Path(__file__).resolve().parents[1]
KAIZEN = ROOT / "kaizen"
CHANGELOG = KAIZEN / "CHANGELOG.md"
CHANGELOG_LOCAL = KAIZEN / "CHANGELOG.local.md"
SNAPSHOTS = KAIZEN / "snapshots"
KNOWLEDGE_OUTPUTS = [".claude/settings.local.json", "REPOS.local.md"]  # 登録を戻すと作り直されるもの
STATUSES = ("adopted", "rejected", "duplicate")
# 控えを取る対象。rules は git で共有するルール、knowledge はこの環境だけの登録の正本
SNAP_GROUPS = {
    "rules": ["CLAUDE.md", ".claude/settings.json", ".claude/skills", ".claude/hooks", "tools"],
    "knowledge": ["knowledge.local.json"],
}
SNAP_TARGETS = SNAP_GROUPS["rules"] + SNAP_GROUPS["knowledge"]


def take_snapshot(label: str = "") -> str:
    base = _dt.datetime.now().strftime("%Y%m%d-%H%M%S") + (f"-{label}" if label else "")
    name, n = base, 2
    while (SNAPSHOTS / name).exists():  # 同じ秒に 2 回取っても重ならないようにする
        name, n = f"{base}-{n}", n + 1
    dest = SNAPSHOTS / name
    dest.mkdir(parents=True)
    for t in SNAP_TARGETS:
        src = ROOT / t
        if src.is_dir():
            shutil.copytree(src, dest / t)
        elif src.exists():
            (dest / t).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / t)
    return name


def cmd_snapshot(args) -> int:
    print(f"控えを取りました: {take_snapshot()}")
    return 0


def snapshot_dir(name: str) -> Path | None:
    """控えの名前を、控え置き場の直下のフォルダに限って解決する。"""
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    p = SNAPSHOTS / name
    return p if p.is_dir() and p.resolve().parent == SNAPSHOTS.resolve() else None


def changed_files(src_root: Path, targets: list[str]) -> list[str]:
    """控えに戻すと中身が変わるファイル（ROOT からの相対パス）。"""
    out = []
    for t in targets:
        src = src_root / t
        files = sorted(x for x in src.rglob("*") if x.is_file()) if src.is_dir() else ([src] if src.exists() else [])
        for f in files:
            rel = f.relative_to(src_root)
            dst = ROOT / rel
            if not dst.exists() or not filecmp.cmp(f, dst, shallow=False):
                out.append(str(rel))
        if t in SNAP_GROUPS["knowledge"]:
            if not src.exists() and (ROOT / t).exists():
                out.append(f"{t}（控えの時点ではなかった。登録が 0 件に戻る）")
            if t in out or any(o.startswith(t + "（") for o in out):
                out += [f"{o}（登録から作り直す）" for o in KNOWLEDGE_OUTPUTS]
    return out


def cmd_restore(args) -> int:
    src_root = snapshot_dir(args.name)
    if src_root is None:
        names = sorted(p.name for p in SNAPSHOTS.glob("*") if snapshot_dir(p.name)) if SNAPSHOTS.is_dir() else []
        print("NG: その控えはありません（控えの名前だけを書きます）。ある控え: "
              + (", ".join(names[-10:]) or "（なし）"), file=sys.stderr)
        return 1
    groups = [args.only] if args.only else list(SNAP_GROUPS)
    if wb is None and "knowledge" in groups:
        print(f"NG: 共通部品 tools/wb_common.py が読み込めないため（{type(WB_ERROR).__name__}）、"
              "ルールだけを戻せます。`--only rules` を付けて実行してください", file=sys.stderr)
        return 1
    targets = [t for g in groups for t in SNAP_GROUPS[g]]
    changes = changed_files(src_root, targets)
    if args.dry_run:
        print(f"{args.name} に戻すと変わるファイル（{'・'.join(groups)}）:")
        print("\n".join(f"- {c}" for c in changes) if changes else "- なし（今と同じ）")
        return 0

    if "knowledge" in groups:  # 書き換える前に、この環境の設定が読めるか確かめる（途中で止まって食い違わないように）
        try:
            wb.load_local_settings()
            if (src_root / "knowledge.local.json").exists():
                wb.load_registry(src_root / "knowledge.local.json")
        except ValueError as e:
            print(f"NG: 登録を戻せません（{e}）。先に `python3 tools/doctor.py` の案内で直してください。何も変えていません",
                  file=sys.stderr)
            return 1
    before = take_snapshot("before-restore")
    for t in SNAP_GROUPS["rules"] if "rules" in groups else []:
        src, dst = src_root / t, ROOT / t
        if src.is_dir():
            # スキルのフォルダは、控えにあるものだけを上書きで戻す（控えにないスキルは残す）
            shutil.copytree(src, dst, dirs_exist_ok=True)
        elif src.exists():
            shutil.copy2(src, dst)
    if "knowledge" in groups:
        # 登録の正本を戻し、この環境の設定と一覧を作り直す（Claude Code が足した設定は残す）
        src = src_root / "knowledge.local.json"
        try:
            now_paths = [r["path"] for r in wb.load_registry()]
        except ValueError:  # 今の登録が壊れていても、控えから戻せるようにする
            now_paths = []
        rows = wb.load_registry(src) if src.exists() else []
        old = [p for p in now_paths if p not in {r["path"] for r in rows}]
        wb.save_registry(rows)
        wb.write_json(wb.LOCAL_SETTINGS, wb.apply_to_settings(wb.load_local_settings(), rows, old))
        wb.write_text(wb.REPOS_MD, wb.render_repos(rows))
    print(f"{args.name} の内容に戻しました（{'・'.join(groups)}。戻す前の状態は {before} に控えてあります）")
    print("変わったファイル: " + (", ".join(changes) or "なし"))
    return 0


def cmd_note(args) -> int:
    text = " ".join(args.text).strip()
    if not text:
        print("NG: メモの本文が空です", file=sys.stderr)
        return 1
    item = {"id": wb.new_id(), "at": wb.now_iso(), "kind": "claude", "matched": [], "text": wb.excerpt(text)}
    wb.append_jsonl(wb.INBOX, item)
    print(f"記録しました: {item['id']}")
    return 0


def changelog_heads(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [l for l in path.read_text(encoding="utf-8").splitlines() if l.startswith("## ")]


def cmd_report(args) -> int:
    items, bad = wb.read_jsonl_split(wb.INBOX)
    print(f"# 未処理の改善メモ: {len(items)} 件")
    if bad:
        print(f"（kaizen/inbox.jsonl に読めない行が {len(bad)} 行あります。消さずに残しています）")
    kinds = Counter(i.get("kind", "?") for i in items)
    if items:
        print("種類: " + "、".join(f"{k} {v} 件" for k, v in kinds.items())
              + "（manual=ユーザーの改善メモ、auto=指摘らしい発言、claude=Claude が記録）")
        words = Counter(w for i in items for w in i.get("matched", []))
        if words:
            print("よく出る言い回し: " + "、".join(f"{w}×{n}" for w, n in words.most_common(8)))
        print()
        for i in items:
            print(f"- {i.get('id')} [{i.get('kind')}] {i.get('at', '')[:16]} {i.get('text', '')}")
    rejected = [a for a in wb.read_jsonl(wb.ARCHIVE) if a.get("status") == "rejected"]
    if rejected:
        print(f"\n# 過去に見送った提案（同じ提案を繰り返さないため）: {len(rejected)} 件")
        for a in rejected[-10:]:
            print(f"- {a.get('id')} {a.get('text', '')[:80]} → 理由: {a.get('memo', '')}")
    claude_md = ROOT / "CLAUDE.md"
    if claude_md.exists():
        n = len(claude_md.read_text(encoding="utf-8").splitlines())
        print(f"\n# CLAUDE.md の行数: {n}（目安 120 行以内）")
    for title, path in (("最近の変更（共有のルール）", CHANGELOG), ("最近の変更（この環境）", CHANGELOG_LOCAL)):
        heads = changelog_heads(path)
        if heads:
            print(f"\n# {title}")
            for h in heads[-5:]:
                print(h)
    sessions = wb.read_jsonl(wb.SESSIONS)
    if sessions:
        print("\n# 最近の会話の記録（深く見直すときに読む）")
        for s in sessions[-5:]:
            print(f"- {s.get('at', '')[:16]} {s.get('transcript_path', '')}")
    return 0


def cmd_close(args) -> int:
    ids = set(args.ids)
    items, bad = wb.read_jsonl_split(wb.INBOX)
    keep, moved = [], []
    for i in items:
        (moved if i.get("id") in ids else keep).append(i)
    missing = ids - {i.get("id") for i in moved}
    if missing:
        print("NG: 見つからない ID: " + ", ".join(sorted(missing)), file=sys.stderr)
        return 1
    for i in moved:
        i.update({"status": args.status, "closed_at": wb.now_iso(), "memo": args.memo or ""})
        wb.append_jsonl(wb.ARCHIVE, i)
    wb.write_jsonl(wb.INBOX, keep, bad)  # 読めない行は消さずに残す
    note = f"（読めない行 {len(bad)} 行は残しています）" if bad else ""
    print(f"{len(moved)} 件を {args.status} として締めました。残り {len(keep)} 件{note}")
    return 0


def cmd_log(args) -> int:
    path = CHANGELOG_LOCAL if args.local else CHANGELOG
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        kind = "この環境だけの変更（ナレッジの登録など。git に入らない）" if args.local else "/kaizen で反映した変更"
        path.write_text(f"# 改善の記録\n\n{kind}。新しいものが下。\n", encoding="utf-8")
    entry = (f"\n## {wb.now_iso()[:10]} {args.title}\n"
             f"- 変えたファイル: {args.files}\n"
             f"- 理由: {args.reason}\n"
             f"- もとになったメモ: {', '.join(args.ids) if args.ids else '（なし）'}\n"
             + (f"- 変更前の控え: {args.snapshot}（戻すとき: python3 tools/kaizen.py restore {args.snapshot}"
                f"{' --only knowledge' if args.local else ' --only rules'}）\n" if args.snapshot else ""))
    with open(path, "a", encoding="utf-8") as f:
        f.write(entry)
    print(f"{path.name} に記録しました")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="改善メモの記録と見直し")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("note"); s.add_argument("text", nargs="+"); s.set_defaults(fn=cmd_note)
    s = sub.add_parser("report"); s.set_defaults(fn=cmd_report)
    s = sub.add_parser("close"); s.add_argument("--ids", nargs="+", required=True)
    s.add_argument("--status", choices=STATUSES, required=True); s.add_argument("--memo", default="")
    s.set_defaults(fn=cmd_close)
    s = sub.add_parser("log"); s.add_argument("--title", required=True); s.add_argument("--files", required=True)
    s.add_argument("--reason", required=True); s.add_argument("--ids", nargs="*", default=[])
    s.add_argument("--snapshot", default=""); s.add_argument("--local", action="store_true")
    s.set_defaults(fn=cmd_log)
    s = sub.add_parser("snapshot"); s.set_defaults(fn=cmd_snapshot)
    s = sub.add_parser("restore"); s.add_argument("name")
    s.add_argument("--only", choices=list(SNAP_GROUPS)); s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_restore)
    args = p.parse_args(argv)
    if wb is None and args.cmd not in ("snapshot", "restore"):
        print(f"NG: 共通部品 tools/wb_common.py が読み込めません（{type(WB_ERROR).__name__}: {WB_ERROR}）。"
              "`python3 tools/doctor.py` で場所を確かめ、/kaizen の直後なら "
              "`python3 tools/kaizen.py restore <控えの名前> --only rules` で戻してください", file=sys.stderr)
        return 1
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
