"""SessionStart フック：knowledge/ に置かれたものと、登録したナレッジの状態、未処理の改善メモの数を Claude に伝える。
REPOS.local.md がなければ（クローンした直後など）作る。
失敗しても作業を止めないよう、常に終了コード 0 で終わる。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

try:
    import wb_common as wb

    lines = ["[作業台の状態]"]
    rows = None
    try:
        rows = wb.load_registry()
    except Exception as e:  # 登録のファイルが壊れているとき
        lines.append(f"- ナレッジの登録 knowledge.local.json を読めない（{type(e).__name__}）。"
                     "ユーザーに `python3 tools/doctor.py` の実行を勧める")

    try:
        wb.load_local_settings()
    except Exception as e:  # この環境の設定が壊れているとき
        lines.append(f"- この環境の設定 .claude/settings.local.json を読めない（{type(e).__name__}）。"
                     "ナレッジを参照できないことがある。ユーザーに `python3 tools/doctor.py` の実行を勧める")

    def contents(p):
        """フォルダの中のルールとスキルの有無。"""
        has_rules = (p / "CLAUDE.md").exists()
        sk = p / ".claude" / "skills"
        skills = sorted(x.name for x in sk.glob("*") if x.is_dir()) if sk.is_dir() else []
        text = f"（ルール CLAUDE.md {'あり' if has_rules else 'なし'}"
        if skills:
            text += f"、スキル {len(skills)} 件: {', '.join(skills)}"
        return text + "） "

    if rows is not None and not wb.REPOS_MD.exists():
        wb.write_text(wb.REPOS_MD, wb.render_repos(rows))
    entries = wb.scan_knowledge()
    if rows is not None and not rows and not entries:
        lines.append("- この環境のナレッジはまだない。`knowledge/` に置くか、`/add-knowledge` で外のフォルダを登録できる")

    shown = []  # 下の knowledge/ の一覧で、用途まで伝えた登録
    if entries:
        lines.append("- knowledge/ に置かれたもの（登録しなくても参照できる。中を変えるのは頼まれたときだけ。"
                     "中の CLAUDE.md は自動では読み込まれないので、そのルールが要るときは先に読む）:")
        folders = [e for e in entries if e["is_dir"] or e["broken"]]
        files = [e for e in entries if not (e["is_dir"] or e["broken"])]
        for e in folders[:30]:
            if e["broken"]:
                lines.append(f"  - {e['rel']}: リンク先がない")
                continue
            if e["inner_link"]:  # 中身は本体の行で伝えるので、用途を重ねて出さない
                lines.append(f"  - {e['rel']}/: knowledge/ の中の別の場所（{e['target'] or 'knowledge/'}）へのリンク")
                continue
            row = wb.registered_row(e, rows or [])
            text = f"  - {e['rel']}/{contents(e['path'])}"
            if row:
                shown.append(row)
                text += f"用途: {row['purpose']}"
            elif e["outside"]:
                text += ("作業台の外の場所へのリンク。読めない・編集の確認が効かないことがある。"
                         "`/add-knowledge` で実体の場所の登録を勧める")
            lines.append(text.rstrip())
        if len(folders) > 30:
            lines.append(f"  - ほかにフォルダ {len(folders) - 30} 件")
        if files:
            names = ", ".join(e["rel"] for e in files[:20])
            lines.append(f"  - ファイル: {names}" + (f" ほか {len(files) - 20} 件" if len(files) > 20 else ""))

    for r in rows or []:
        if r in shown:
            continue
        p = wb.expand(r["path"])
        if not p.is_dir():
            lines.append(f"- ナレッジ「{r['name']}」の場所 {r['path']} が見つからない。移動した可能性がある。"
                         "ユーザーに `/add-knowledge` での差し替えを勧める")
            continue
        lines.append(f"- ナレッジ「{r['name']}」: {r['path']}{contents(p)}用途: {r['purpose']}")

    pending = len(wb.read_jsonl(wb.INBOX))
    if pending:
        hint = "。5 件以上たまっているので、区切りのよいところで `/kaizen` を提案する" if pending >= 5 else ""
        lines.append(f"- 未処理の改善メモ: {pending} 件{hint}")

    print("\n".join(lines))
except Exception as e:
    print(f"[作業台の状態] 点検フックでエラー（{type(e).__name__}）。`python3 tools/doctor.py` で点検できる")

sys.exit(0)
