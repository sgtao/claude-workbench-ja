"""SessionStart フック：この環境のナレッジの場所が生きているかと、未処理の改善メモの数を Claude に伝える。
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

    if rows is not None:
        if not wb.REPOS_MD.exists():
            wb.write_text(wb.REPOS_MD, wb.render_repos(rows))
        if not rows:
            lines.append("- この環境に登録されたナレッジはない。`/add-knowledge` で追加できる")
        for r in rows:
            p = wb.expand(r["path"])
            if not p.is_dir():
                lines.append(f"- ナレッジ「{r['name']}」の場所 {r['path']} が見つからない。移動した可能性がある。"
                             "ユーザーに `/add-knowledge` での差し替えを勧める")
                continue
            has_rules = (p / "CLAUDE.md").exists()
            sk = p / ".claude" / "skills"
            skills = sorted(x.name for x in sk.glob("*") if x.is_dir()) if sk.is_dir() else []
            msg = f"- ナレッジ「{r['name']}」: {r['path']}（ルール CLAUDE.md {'あり' if has_rules else 'なし'}"
            if skills:
                msg += f"、スキル {len(skills)} 件: {', '.join(skills)}"
            msg += f"）用途: {r['purpose']}"
            lines.append(msg)

    pending = len(wb.read_jsonl(wb.INBOX))
    if pending:
        hint = "。5 件以上たまっているので、区切りのよいところで `/kaizen` を提案する" if pending >= 5 else ""
        lines.append(f"- 未処理の改善メモ: {pending} 件{hint}")

    print("\n".join(lines))
except Exception as e:
    print(f"[作業台の状態] 点検フックでエラー（{type(e).__name__}）。`python3 tools/doctor.py` で点検できる")

sys.exit(0)
