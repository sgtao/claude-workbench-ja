"""作業台の点検。NG があれば終了コード 1。

使い方:  python3 tools/doctor.py            （作業台のフォルダで実行）
         python3 tools/doctor.py --root <作業台のフォルダ>

共通部品（wb_common.py）が壊れていても点検できるよう、このファイルは wb_common を import しない。
共通部品が動くかは、別のプロセスで読み込んで確かめる。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HOOK_FILES = ["session_start.py", "capture_feedback.py", "session_end.py"]
MAX_CLAUDE_MD_LINES = 120
IMPORT_LINE = "@REPOS.local.md"
GITIGNORE_NEEDED = ["kaizen/*.jsonl", "kaizen/snapshots/", "*.local.json", "*.local.md",
                    "knowledge/*", "!knowledge/README.md"]
# knowledge/ の中の保護（共有の settings.json に置く）
KNOWLEDGE_EDIT_RULE = "Edit(/knowledge/**)"
KNOWLEDGE_EXCLUDES = ["**/knowledge/**/CLAUDE.md", "**/knowledge/**/CLAUDE.local.md", "**/knowledge/**/.claude/**"]
SEARCH_LINE = "!knowledge/*"  # .ignore の行。ないと knowledge/ の中身が検索から外れる
RESTORE_HINT = ("/kaizen の直後なら `python3 tools/kaizen.py restore <控えの名前> --only rules` で戻す。"
                "それ以外は Claude に「git で、このファイルだけを最後のコミットの状態に戻して」と頼む"
                "（コミットしていない変更は消えるので、戻す前に何が消えるかを示してもらう）")

# wb_common を別プロセスで読み込み、記録フックが使う関数を見本の入力で動かす
COMMON_PROBE = r"""
import sys
sys.path.insert(0, sys.argv[1])
import wb_common as wb
assert wb.match_feedback("そうじゃなくて、表で出して"), "指摘らしい発言が一致しない"
assert wb.is_manual("改善メモ：結論を先に"), "改善メモの判定が動かない"
assert not wb.is_manual("改善メモは何件ありますか"), "改善メモの判定が広すぎる"
wb.excerpt("x"); wb.new_id(); wb.now_iso(); wb.render_repos([])
print("ok")
"""


class Report:
    def __init__(self):
        self.ng = 0
        self.warn = 0

    def ok(self, msg):
        print(f"OK   {msg}")

    def bad(self, msg, fix):
        self.ng += 1
        print(f"NG   {msg}\n     → 直し方: {fix}")

    def warning(self, msg, fix):
        self.warn += 1
        print(f"注意 {msg}\n     → 直し方: {fix}")


def edit_guard(path: str) -> str:
    # wb_common.edit_guard と同じ式（自己検査で一致を確かめている）
    p = os.path.expanduser(path)
    return f"Edit(/{p}/**)" if p.startswith("/") else f"Edit({p}/**)"


def perms_of(r: Report, data, label: str) -> dict:
    """設定の permissions を取り出す。形が違えば NG にして空を返す。"""
    perms = data.get("permissions", {}) if isinstance(data, dict) else None
    if not isinstance(perms, dict):
        r.bad(f"{label} の形が違う（{{\"permissions\": {{…}}}} になっていない）", f"Claude に「{label} を直して」と頼む")
        return {}
    for key in ("additionalDirectories", "ask"):
        v = perms.get(key, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            r.bad(f"{label} の {key} が、文字の一覧（[ ]）になっていない", f"Claude に「{label} を直して」と頼む")
            perms = {k: v for k, v in perms.items() if k != key}
    return perms


def location(root: Path, p: str) -> str:
    """登録の場所を実際のパスにする。相対の場所（knowledge/…）は作業台からの相対。"""
    q = Path(os.path.expanduser(p))
    return str(q if q.is_absolute() else root / q)


def same_place(root: Path, a: str, b: str) -> bool:
    pa, pb = location(root, a), location(root, b)
    try:
        return os.path.samefile(pa, pb)
    except OSError:
        return os.path.realpath(pa) == os.path.realpath(pb)


def read_json(r: Report, path: Path, label: str, required: bool):
    if not path.exists():
        if required:
            r.bad(f"{label} がない", RESTORE_HINT)
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        r.ok(f"{label} は正しい JSON")
        return data
    except json.JSONDecodeError as e:
        r.bad(f"{label} が JSON として読めない（{e.lineno} 行目付近）",
              "カンマの付けすぎ・付け忘れ、\" の閉じ忘れを確かめる。分からなければ Claude に「" + label + " を直して」と頼む")
        return None


def check_code(r: Report, root: Path) -> None:
    files = sorted((root / "tools").glob("*.py")) + [root / ".claude" / "hooks" / h for h in HOOK_FILES]
    for f in files:
        if not f.exists():
            continue
        try:
            compile(f.read_text(encoding="utf-8"), str(f), "exec")
        except SyntaxError as e:
            r.bad(f"{f.relative_to(root)} に文法の誤り（{e.lineno} 行目付近）",
                  "直前の変更を見直す。/kaizen の直後なら `python3 tools/kaizen.py restore <控えの名前> --only rules` で戻す")
    try:
        p = subprocess.run([sys.executable, "-c", COMMON_PROBE, str(root / "tools")],
                           capture_output=True, text=True, timeout=20)
        if p.returncode == 0 and p.stdout.strip() == "ok":
            r.ok("共通部品 wb_common.py が読み込めて、記録の判定が動く")
        else:
            last = (p.stderr.strip().splitlines() or ["不明"])[-1]
            r.bad(f"共通部品 wb_common.py が動かない（{last}）。このままでは改善メモが記録されない",
                  "直前の変更を見直す。/kaizen の直後なら `python3 tools/kaizen.py restore <控えの名前> --only rules` で戻す")
    except (OSError, subprocess.TimeoutExpired) as e:
        r.bad(f"共通部品の確かめに失敗した（{type(e).__name__}）", "Python が動くかを確かめる")


def check_knowledge(r: Report, root: Path, paths: list[str]) -> None:
    """knowledge/ の中身（置くだけで参照できる）の点検。"""
    folder = root / "knowledge"
    if not folder.is_dir():
        r.warning("knowledge/ フォルダがない", "作業台の直下に knowledge という名前のフォルダを作る")
        return
    ig = root / ".ignore"
    if SEARCH_LINE not in (ig.read_text(encoding="utf-8").splitlines() if ig.exists() else []):
        r.bad("knowledge/ の中身が Claude の検索から外れる（.ignore の設定がない）", f"作業台の直下の .ignore に {SEARCH_LINE} の行を足す")
    entries = [p for p in sorted(folder.iterdir())
               if not p.name.startswith(".") and not (p.name == "README.md" and p.is_file())]
    if entries:
        r.ok(f"knowledge/ に {len(entries)} 件（置くだけで参照できる）")
    elif not paths:
        r.warning("この環境にナレッジがまだない", "knowledge/ に置くか、/add-knowledge で外のフォルダを登録する")
    base = folder.resolve()
    for p in entries:
        if not p.is_symlink():
            continue
        if not p.exists():
            r.warning(f"knowledge/{p.name} のリンク先がない", "リンクを作り直すか、消す")
            continue
        real = p.resolve()
        if base != real and base not in real.parents and not any(same_place(root, str(p), d) for d in paths):
            r.warning(f"knowledge/{p.name} は作業台の外の場所へのリンク（読めない・編集の確認が効かないことがある）",
                      f"/add-knowledge で実体の場所を登録する: {real}")


def check(root: Path) -> Report:
    r = Report()
    root = root.resolve()

    # 0. 置き場所（knowledge という名前のフォルダの中では、作業台のルールも読み込まれない）
    move = "作業台のフォルダを、knowledge という名前のフォルダの外へ移すか、名前を変える"
    if "knowledge" in root.parts:
        r.bad("作業台が knowledge という名前のフォルダの中にある（作業台の CLAUDE.md が読み込まれない）", move)
    elif any(p.casefold() == "knowledge" for p in root.parts):
        r.warning("作業台が、大文字小文字だけ違う knowledge という名前のフォルダの中にある（作業台のルールが読み込まれないおそれ）", move)

    # 1. Python
    if sys.version_info >= (3, 8):
        r.ok(f"Python {sys.version.split()[0]}")
    else:
        r.bad(f"Python が古い（{sys.version.split()[0]}）", "Python 3.8 以上を入れる")

    # 2. 共有の設定（git に入る）
    settings = read_json(r, root / ".claude" / "settings.json", ".claude/settings.json", required=True)
    if settings is not None:
        perms = perms_of(r, settings, ".claude/settings.json")
        shared_dirs = perms.get("additionalDirectories", [])
        shared_guards = [x for x in perms.get("ask", []) if x.startswith(("Edit(//", "Edit(~"))]
        if shared_dirs or shared_guards:
            r.warning("共有の設定 .claude/settings.json に、環境ごとのナレッジの場所がある（クローン先では使えない）",
                      "`python3 tools/knowledge.py add` でこの環境に登録し直し、settings.json の additionalDirectories と "
                      "ask の Edit(//…) を消す")
        if KNOWLEDGE_EDIT_RULE not in perms.get("ask", []):
            r.bad("knowledge/ の中の編集前の確認がない", f'.claude/settings.json の ask に "{KNOWLEDGE_EDIT_RULE}" を足す')
        excludes = settings.get("claudeMdExcludes", []) if isinstance(settings, dict) else []
        if not isinstance(excludes, list) or [x for x in KNOWLEDGE_EXCLUDES if x not in excludes]:
            r.bad("knowledge/ の中の CLAUDE.md を自動で読み込まない設定が足りない",
                      ".claude/settings.json の claudeMdExcludes に次を足す: " + ", ".join(KNOWLEDGE_EXCLUDES))
        hooks = json.dumps(settings.get("hooks", {}) if isinstance(settings, dict) else {})
        for h in HOOK_FILES:
            if h not in hooks:
                r.bad(f"フック {h} が settings.json に登録されていない", RESTORE_HINT + "（settings.json の hooks の部分）")

    # 3. フックのファイルとコード
    for h in HOOK_FILES:
        if (root / ".claude" / "hooks" / h).exists():
            r.ok(f"フックのファイルがある: {h}")
        else:
            r.bad(f"フックのファイルがない: .claude/hooks/{h}", RESTORE_HINT)
    check_code(r, root)

    # 4. この環境のナレッジ（正本と、そこから作る 2 つのファイル）
    reg = read_json(r, root / "knowledge.local.json", "knowledge.local.json", required=False)
    rows: list[dict] = []
    if reg is None:
        pass  # ファイルがない（まだ登録していない）か、読めない（上で NG を出した）
    elif isinstance(reg, dict) and isinstance(reg.get("knowledge"), list):
        rows = [x for x in reg["knowledge"] if isinstance(x, dict) and isinstance(x.get("name"), str)
                and isinstance(x.get("path"), str) and x["name"] and x["path"]]
        if len(rows) != len(reg["knowledge"]):
            r.bad("knowledge.local.json に、name か path がない（文字でない）項目がある", "/add-knowledge で登録し直す")
    else:
        r.bad("knowledge.local.json の形が違う（knowledge の一覧がない）", "/add-knowledge で登録し直す")

    paths = [x["path"] for x in rows]
    for d in paths:
        if Path(location(root, d)).is_dir():
            r.ok(f"ナレッジの場所がある: {d}")
        else:
            r.bad(f"ナレッジの場所が見つからない: {d}", "フォルダを移したなら /add-knowledge で新しい場所に差し替える")
    for i, d in enumerate(paths):
        for e in paths[:i]:
            if same_place(root, d, e):
                r.warning(f"同じ場所が 2 回以上登録されている: {e} と {d}", "/add-knowledge で片方を外す")
                break

    check_knowledge(r, root, paths)

    external = [d for d in paths if not d.startswith("knowledge/")]  # 設定に足す必要があるのは、外の場所だけ
    local = read_json(r, root / ".claude" / "settings.local.json", ".claude/settings.local.json", required=False)
    if external and local is None and not (root / ".claude" / "settings.local.json").exists():
        r.bad(".claude/settings.local.json がない（ナレッジを参照できない）", "`python3 tools/knowledge.py sync` を実行する")
    if local is not None:
        lp = perms_of(r, local, ".claude/settings.local.json")
        ldirs = lp.get("additionalDirectories", [])
        asks = lp.get("ask", [])
        for d in external:
            if d not in ldirs:
                r.bad(f"ナレッジ {d} が settings.local.json に入っていない（参照できない）", "`python3 tools/knowledge.py sync` を実行する")
            if edit_guard(d) not in asks:
                r.warning(f"ナレッジ {d} の編集前の確認が設定されていない", "`python3 tools/knowledge.py sync` を実行する")
        for d in ldirs:
            if d in external:
                continue
            if edit_guard(d) in asks:  # このツールが足した形のまま、正本から消えている
                r.warning(f"登録から外れたナレッジの場所が settings.local.json に残っている: {d}",
                          "`python3 tools/knowledge.py sync` を実行する（自動で外れる）")
            else:
                r.ok(f"自分で足した参照フォルダ（ナレッジとしては登録していない）: {d}")

    rp = root / "REPOS.local.md"
    if rows and not rp.exists():
        r.warning("REPOS.local.md がない（Claude がナレッジの用途を読めない）", "`python3 tools/knowledge.py sync` を実行する")
    elif rp.exists():
        text = rp.read_text(encoding="utf-8")
        for d in paths:
            if d.replace("|", "\\|") not in text:
                r.warning(f"REPOS.local.md に {d} がない（古いか、手で直された）", "`python3 tools/knowledge.py sync` で作り直す")

    # 5. CLAUDE.md
    cp = root / "CLAUDE.md"
    if not cp.exists():
        r.bad("CLAUDE.md がない", RESTORE_HINT)
    else:
        text = cp.read_text(encoding="utf-8")
        n = len(text.splitlines())
        if IMPORT_LINE not in text:
            r.bad(f"CLAUDE.md がナレッジの一覧を読み込んでいない（{IMPORT_LINE} の行がない）", f"CLAUDE.md に {IMPORT_LINE} の行を戻す")
        if n > MAX_CLAUDE_MD_LINES:
            r.warning(f"CLAUDE.md が長い（{n} 行）", "/kaizen で、使われていないルールの削除を検討する")
        else:
            r.ok(f"CLAUDE.md は {n} 行")

    # 6. スキル
    skills = root / ".claude" / "skills"
    for sd in sorted(skills.glob("*")) if skills.is_dir() else []:
        f = sd / "SKILL.md"
        if not f.exists():
            r.bad(f"スキル {sd.name} に SKILL.md がない", "フォルダを消すか SKILL.md を戻す")
            continue
        head = f.read_text(encoding="utf-8").split("---")
        fm = head[1] if len(head) >= 3 else ""
        if re.search(r"^name:\s*\S", fm, re.M) and re.search(r"^description:\s*\S", fm, re.M):
            r.ok(f"スキル /{sd.name}")
        else:
            r.bad(f"スキル {sd.name} の先頭に name と description がない", "SKILL.md の先頭の --- の間を見本どおりにする")

    # 7. 改善メモ
    for name in ("inbox.jsonl", "archive.jsonl", "sessions.jsonl"):
        f = root / "kaizen" / name
        if not f.exists():
            continue
        bad = 0
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    ok_line = isinstance(json.loads(line), dict)
                except json.JSONDecodeError:
                    ok_line = False
                bad += 0 if ok_line else 1
        if bad:
            r.warning(f"kaizen/{name} に読めない行が {bad} 行ある", "その行を消すか、Claude に直してもらう")

    # 8. git に入れないもの（発言の抜粋と、環境ごとの設定）
    gi = root / ".gitignore"
    have = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    missing = [x for x in GITIGNORE_NEEDED if x not in have]
    if missing:
        r.warning(".gitignore に次の行がない: " + ", ".join(missing), ".gitignore に足す（記録や環境ごとの設定が git に入るのを防ぐ）")
    else:
        r.ok(".gitignore で記録と環境ごとの設定を除外している")
    if (root / ".git").exists():
        try:
            p = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=off", "ls-files",
                                "kaizen", "knowledge", "*.local.*", ".claude/*.local.*"],
                               capture_output=True, text=True, timeout=20)
            tracked = [x for x in p.stdout.splitlines()
                       if x.endswith(".jsonl") or ".local." in x or "/snapshots/" in x
                       or (x.startswith("knowledge/") and x != "knowledge/README.md")]
            if tracked:
                r.warning("git に入っている記録・環境ごとのファイル: " + ", ".join(tracked),
                          "`git rm --cached <ファイル>` で git の管理から外す（ファイルは残る）")
        except (OSError, subprocess.TimeoutExpired):
            pass
    return r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    args = ap.parse_args(argv)
    r = check(Path(args.root))
    print(f"\n結果: NG {r.ng} 件、注意 {r.warn} 件")
    return 1 if r.ng else 0


if __name__ == "__main__":
    sys.exit(main())
