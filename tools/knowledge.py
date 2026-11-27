"""ナレッジ（参照するフォルダ）の登録を直す。登録は環境（パソコン）ごとに持ち、git には入れない。

knowledge/ の下に置いたものは、登録しなくても参照できる。登録は、用途を書きたいとき（knowledge/ の中）と、
作業台の外のフォルダを参照したいときに使う。

正本は knowledge.local.json。直すたびに、次の 2 つを正本から作り直す。
  .claude/settings.local.json  … 外のフォルダの additionalDirectories と、編集前の確認（ask の Edit 規則）。ほかの設定は残す
  REPOS.local.md               … CLAUDE.md が読み込む一覧

使い方:
  python3 tools/knowledge.py list
  python3 tools/knowledge.py add     --name <名前> --path <フォルダの場所> --purpose "<用途>" [--first "CLAUDE.md, README.md"]
  python3 tools/knowledge.py replace --name <名前> --path <新しい場所>
  python3 tools/knowledge.py update  --name <名前> [--purpose "<用途>"] [--first "<最初に読むファイル>"]
  python3 tools/knowledge.py remove  --name <名前>
  python3 tools/knowledge.py sync    （正本から 2 つのファイルを作り直す。クローンした直後にも使う）
フォルダの場所は / か ~/ か knowledge/ で始まる形で書く。登録には、書き方をそろえた実際の場所が入る
（外のフォルダは絶対パス、knowledge/ の中は作業台からの相対）。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import wb_common as wb

FIRST_CANDIDATES = ["CLAUDE.md", "README.md", "SPEC.md", "BRIEF.md", "PLAYBOOK.md", "PROGRESS.md", "DECISIONS.md"]
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def fail(msg: str) -> None:
    raise SystemExit(f"NG: {msg}")


def normalize(path: str) -> str:
    """入力の場所を確かめ、書き方をそろえて返す（./ や ../ や ~ を解いた形）。
    knowledge/ の中は作業台からの相対（knowledge/…）、外のフォルダは絶対パス。"""
    path = path.strip().strip('"').strip("'")
    given = path[2:] if path.startswith("./") else path
    if not (os.path.isabs(os.path.expanduser(given)) or given.rstrip("/") == "knowledge"
            or given.startswith(wb.KNOWLEDGE_PREFIX)):
        fail(f"場所は / か ~/ か knowledge/ で始まる形で書いてください: {path}")
    p = wb.expand(given)
    if p.is_file():
        fail(f"登録できるのはフォルダです（knowledge/ に置いたファイルは、登録しなくても参照できます）: {path}")
    if not p.is_dir():
        fail(f"フォルダが見つかりません: {path}")
    real = wb.true_path(str(p))
    home = Path.home().resolve()
    root = wb.true_path(str(wb.ROOT))
    inside = root / "knowledge"
    if real == home or real in home.parents:
        fail(f"広すぎる場所です（ホームのフォルダか、その上）。資料のフォルダそのものを指定してください: {path}")
    if real == inside:
        fail("knowledge/ 全体は登録できません。中のフォルダを指定してください（中に置いたものは、登録しなくても参照できます）")
    if inside in real.parents:
        return real.relative_to(root).as_posix()
    if real == root or root in real.parents or real in root.parents:
        fail(f"作業台そのもの・その中（knowledge/ の中を除く）・それを含む場所は登録できません: {path}")
    return str(real)


def registered_as(path: str, rows: list[dict]) -> str | None:
    """同じフォルダがすでに登録されていれば、その名前を返す。"""
    for r in rows:
        if wb.same_place(path, r["path"]):
            return r["name"]
    return None


def sync(rows: list[dict], old_paths: list[str] = ()) -> None:
    """正本を保存し、設定と一覧を作り直す。"""
    local = wb.load_local_settings()
    wb.save_registry(rows)
    wb.write_json(wb.LOCAL_SETTINGS, wb.apply_to_settings(local, rows, list(old_paths)))
    wb.write_text(wb.REPOS_MD, wb.render_repos(rows))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["list", "add", "replace", "update", "remove", "sync"])
    ap.add_argument("--name"); ap.add_argument("--path"); ap.add_argument("--purpose")
    ap.add_argument("--first")
    a = ap.parse_args(argv)

    try:
        rows = wb.load_registry()
        wb.load_local_settings()
    except (ValueError, OSError) as e:  # json.JSONDecodeError も ValueError
        fail(f"登録か設定のファイルが読めません（{e}）。`python3 tools/doctor.py` で場所を確かめてください")
    by_name = {r["name"]: r for r in rows}

    if a.action == "list":
        if not rows:
            print("登録されたナレッジはありません（この環境）。`/add-knowledge` で追加できます")
        for r in rows:
            mark = "OK" if wb.expand(r["path"]).is_dir() else "見つからない"
            print(f"- {r['name']}: {r['path']}（{mark}）… {r['purpose']}")
        extra = [e for e in wb.scan_knowledge() if wb.registered_row(e, rows) is None]
        if extra:
            print("knowledge/ に置かれていて、用途を登録していないもの（登録しなくても参照できます）:")
            for e in extra:
                print(f"- {e['rel']}{'/' if e['is_dir'] else ''}{'（リンク先がない）' if e['broken'] else ''}")
        return 0

    if a.action == "sync":
        # 手で直した正本も、書き方をそろえ、重複を確かめてから作り直す
        for i, r in enumerate(rows):
            if wb.expand(r["path"]).is_dir():
                r["path"] = normalize(r["path"])
            other = registered_as(r["path"], rows[:i])
            if other:
                fail(f"「{r['name']}」の場所は「{other}」と同じです。knowledge.local.json の片方を消してください")
        sync(rows)
        print(f"作り直しました: {wb.REPOS_MD.name} と .claude/{wb.LOCAL_SETTINGS.name}（{len(rows)} 件）")
        return 0

    if not a.name:
        fail("--name を指定してください")
    old_paths: list[str] = []

    if a.action == "add":
        if not NAME_RE.match(a.name):
            fail(f"名前は英数字・ハイフン・下線で書いてください: {a.name}")
        if a.name in by_name:
            fail(f"「{a.name}」はもう登録されています。場所を変えるなら replace を使ってください")
        path = normalize(a.path or "")
        other = registered_as(path, rows)
        if other:
            fail(f"この場所は「{other}」として登録されています: {path}")
        first = a.first or ", ".join(f for f in FIRST_CANDIDATES if (wb.expand(path) / f).exists()) or "（なし）"
        rows.append({"name": a.name, "path": path, "purpose": a.purpose or "（用途を書く）", "first": first})
        msg = f"追加しました: {a.name} → {path}"

    elif a.action == "replace":
        if a.name not in by_name:
            fail(f"「{a.name}」は登録されていません")
        path = normalize(a.path or "")
        old = by_name[a.name]["path"]
        other = registered_as(path, [r for r in rows if r["name"] != a.name])
        if other:
            fail(f"この場所は「{other}」として登録されています: {path}")
        if path != old:
            old_paths.append(old)
        by_name[a.name]["path"] = path
        msg = f"差し替えました: {a.name}  {old} → {path}"

    elif a.action == "update":
        if a.name not in by_name:
            fail(f"「{a.name}」は登録されていません")
        if a.purpose is None and a.first is None:
            fail("--purpose か --first を指定してください")
        if a.purpose is not None:
            by_name[a.name]["purpose"] = a.purpose
        if a.first is not None:
            by_name[a.name]["first"] = a.first
        msg = f"説明を直しました: {a.name}"

    else:  # remove
        if a.name not in by_name:
            fail(f"「{a.name}」は登録されていません")
        old = by_name[a.name]["path"]
        old_paths.append(old)
        rows = [r for r in rows if r["name"] != a.name]
        msg = f"登録を外しました: {a.name}（フォルダ自体は消していません）"
        if wb.is_internal(old) and wb.expand(old).is_dir():
            msg += f"\n{old} は knowledge/ に残っている間、引き続き参照されます"

    sync(rows, old_paths)
    print(msg)
    print("新しい会話（セッション）から確実に反映されます")
    return 0


if __name__ == "__main__":
    sys.exit(main())
