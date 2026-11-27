"""作業台の自己検査。作業台を一時フォルダに写し、正常な場合と、わざと壊した場合の両方を確かめる。

使い方:  python3 tools/test_workbench.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
# 写すときに除くもの：記録、控え、環境ごとの登録と設定、git の管理情報
_SKIP = shutil.ignore_patterns("*.jsonl", "snapshots", "*.local.json", "*.local.md", ".git", "__pycache__", "*.tmp")
EXCLUDES = ["**/knowledge/**/CLAUDE.md", "**/knowledge/**/CLAUDE.local.md", "**/knowledge/**/.claude/**"]


def IGNORE(directory: str, names: list) -> set:
    skip = set(_SKIP(directory, names))
    if Path(directory).resolve() == SRC / "knowledge":  # 利用者が knowledge/ に置いたものは写さない
        skip |= {n for n in names if n != "README.md"}
    return skip
results: list[tuple[bool, str]] = []
skipped: list[str] = []  # この環境では確かめられなかったこと


def check(cond: bool, name: str) -> None:
    results.append((bool(cond), name))


def run(root: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], cwd=root, input=stdin, capture_output=True, text=True)


def jload(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def make_knowledge(path: Path) -> Path:
    (path / ".claude" / "skills" / "demo").mkdir(parents=True)
    (path / "CLAUDE.md").write_text("# demo\n", encoding="utf-8")
    (path / "README.md").write_text("# demo\n", encoding="utf-8")
    return path


def clone(tmp: Path, name: str) -> Path:
    """クローンした直後と同じ状態（環境ごとのファイルがない）の作業台の写しを作る。"""
    root = tmp / name / "workbench"
    shutil.copytree(SRC, root, ignore=IGNORE)
    return root


def fresh(tmp: Path, name: str) -> tuple[Path, Path]:
    """作業台の写しに、偽のナレッジを 1 件登録する。"""
    root = clone(tmp, name)
    kn = make_knowledge(tmp / name / "knowledge-a")
    r = run(root, "tools/knowledge.py", "add", "--name", "a", "--path", str(kn), "--purpose", "テスト用")
    check(r.returncode == 0, "knowledge add が成功する" + (f"（{r.stderr.strip()}）" if r.returncode else ""))
    return root, kn


def capture(root: Path, prompt: str) -> None:
    run(root, ".claude/hooks/capture_feedback.py", stdin=json.dumps({"prompt": prompt}))


def inbox(root: Path) -> list[dict]:
    p = root / "kaizen/inbox.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def main() -> int:
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t).resolve()

        # --- クローンした直後 ---
        root = clone(tmp, "clone")
        shared = jload(root / ".claude/settings.json")
        check("additionalDirectories" not in shared["permissions"]
              and not any(x.startswith(("Edit(//", "Edit(~")) for x in shared["permissions"]["ask"]),
              "共有の設定に、環境ごとのナレッジの場所が入っていない")
        out = run(root, ".claude/hooks/session_start.py").stdout
        check("ナレッジはまだない" in out and (root / "REPOS.local.md").exists(),
              "クローン直後の起動フックが 0 件を伝え、REPOS.local.md を作る")
        r = run(root, "tools/doctor.py")
        check(r.returncode == 0 and "結果: NG 0 件、注意 1 件" in r.stdout and "ナレッジがまだない" in r.stdout,
              f"クローン直後の doctor は、README の説明どおり「ナレッジがまだない」の注意 1 件だけ（{r.stdout.strip().splitlines()[-1]}）")
        if shutil.which("git"):
            subprocess.run(["git", "init", "-q", str(root)], capture_output=True)
            names = ["kaizen/inbox.jsonl", "kaizen/archive.jsonl", "kaizen/sessions.jsonl", "kaizen/snapshots/x/CLAUDE.md",
                     "kaizen/CHANGELOG.local.md", "knowledge.local.json", "REPOS.local.md", ".claude/settings.local.json"]
            p = subprocess.run(["git", "-C", str(root), "check-ignore", *names], capture_output=True, text=True)
            check(sorted(p.stdout.split()) == sorted(names), "記録・控え・環境ごとのファイルは git に入らない")
            p = subprocess.run(["git", "-C", str(root), "check-ignore", "kaizen/CHANGELOG.md", "CLAUDE.md"],
                               capture_output=True, text=True)
            check(p.stdout.strip() == "", "共有のルールと CHANGELOG.md は git に入る")
            (root / "knowledge/repo-x").mkdir()
            subprocess.run(["git", "init", "-q", str(root / "knowledge/repo-x")], capture_output=True)
            (root / "knowledge/repo-x/doc.md").write_text("x\n", encoding="utf-8")
            (root / "knowledge/memo.pdf").write_text("x\n", encoding="utf-8")
            p = subprocess.run(["git", "-C", str(root), "add", "-A", "-n"], capture_output=True, text=True)
            check("knowledge/README.md" in p.stdout and "repo-x" not in p.stdout and "memo.pdf" not in p.stdout,
                  "knowledge/ の中身（クローンしたリポジトリやファイル）は git に入らず、説明の README だけが入る")
            subprocess.run(["git", "-C", str(root), "add", "-f", "knowledge/memo.pdf"], capture_output=True)
            d = run(root, "tools/doctor.py")
            check("knowledge/memo.pdf" in d.stdout and "git に入っている" in d.stdout, "knowledge/ の中身が git に入ると、doctor が注意する")

        # --- knowledge/ に置くだけのナレッジ ---
        root = clone(tmp, "kn")
        hook = ".claude/hooks/session_start.py"
        check((root / "knowledge/README.md").is_file(), "knowledge/ の説明が、クローンしても届く形で用意されている")
        s = jload(root / ".claude/settings.json")
        check("Edit(/knowledge/**)" in s["permissions"]["ask"], "knowledge/ の中の編集前の確認が、共有の設定にある")
        check(all(x in s.get("claudeMdExcludes", []) for x in EXCLUDES), "knowledge/ の中の CLAUDE.md を自動で読み込まない設定がある")
        repo = make_knowledge(root / "knowledge" / "repo-a")
        (root / "knowledge/memo.md").write_text("メモ\n", encoding="utf-8")
        (root / "knowledge/.DS_Store").write_text("x", encoding="utf-8")
        out = run(root, hook).stdout
        check("knowledge/repo-a/" in out and "knowledge/memo.md" in out and "demo" in out and "ナレッジはまだない" not in out,
              "登録しなくても、起動フックが knowledge/ のフォルダ・ファイル・スキルを伝える")
        check(".DS_Store" not in out and "knowledge/README.md" not in out, "隠しファイルと説明の README は一覧に出さない")
        check("!knowledge/*" in (root / ".ignore").read_text(encoding="utf-8").splitlines(), "knowledge/ の中身を検索の対象にする .ignore がある")
        if not (shutil.which("rg") and shutil.which("git")):
            skipped.append("ripgrep（rg）がないため、検索で実際に見つかるかの確認は省略した（.ignore の行だけを確認）")
        else:
            subprocess.run(["git", "init", "-q", str(root)], capture_output=True)
            p = subprocess.run(["rg", "-l", "--no-messages", "demo|メモ", "."], cwd=root, capture_output=True, text=True)
            check("knowledge/memo.md" in p.stdout and "knowledge/repo-a/" in p.stdout, "ripgrep の検索で、knowledge/ の中身が見つかる")
        d = run(root, "tools/doctor.py")
        check(d.returncode == 0 and "注意" not in d.stdout.split("結果:")[0], "knowledge/ に置いただけで、doctor は NG・注意なし")

        r = run(root, "tools/knowledge.py", "add", "--name", "repo-a", "--path", "knowledge/repo-a", "--purpose", "中のリポジトリ")
        reg = jload(root / "knowledge.local.json")["knowledge"] if r.returncode == 0 else [{}]
        local = jload(root / ".claude/settings.local.json") if r.returncode == 0 else {"permissions": {}}
        check(r.returncode == 0 and reg[0].get("path") == "knowledge/repo-a"
              and local["permissions"].get("additionalDirectories") == [] and local["permissions"].get("ask") == [],
              "knowledge/ の中の登録は相対の場所で保存し、環境の設定には何も足さない")
        out = run(root, hook).stdout
        check(out.count("knowledge/repo-a") == 1 and "中のリポジトリ" in out, "登録した用途が、一覧に 1 回だけ出る")
        repo_b = make_knowledge(root / "knowledge" / "repo-b")
        r = run(root, "tools/knowledge.py", "add", "--name", "repo-b", "--path", str(repo_b), "--purpose", "絶対パスで指定")
        paths = [x["path"] for x in jload(root / "knowledge.local.json")["knowledge"]]
        check(r.returncode == 0 and paths == ["knowledge/repo-a", "knowledge/repo-b"], "絶対パスで指定しても、knowledge/ の中なら相対で保存する")
        r = run(root, "tools/knowledge.py", "add", "--name", "dup", "--path", "./knowledge/repo-a")
        check(r.returncode != 0 and "登録されています" in r.stderr, "knowledge/ の中の同じ場所は、2 回登録できない")
        for label, path in [("knowledge フォルダ全体", "knowledge"), ("knowledge フォルダ全体（絶対パス）", str(root / "knowledge")),
                            ("knowledge の外へ抜ける書き方", "knowledge/../notes"), ("knowledge の中のファイル", "knowledge/memo.md")]:
            r = run(root, "tools/knowledge.py", "add", "--name", "x", "--path", path)
            check(r.returncode != 0 and r.stderr.startswith("NG:"), f"{label}は登録できない")
        d = run(root, "tools/doctor.py")
        check(d.returncode == 0 and "注意" not in d.stdout.split("結果:")[0], "中の登録の後も、doctor は NG・注意なし")
        moved = tmp / "kn-moved" / "wb2"
        shutil.copytree(root, moved, symlinks=True)
        d = run(moved, "tools/doctor.py")
        listed = run(moved, "tools/knowledge.py", "list").stdout
        check(d.returncode == 0 and "knowledge/repo-a（OK）" in listed, "作業台のフォルダを移しても、knowledge/ の登録はそのまま使える")
        r = run(root, "tools/knowledge.py", "remove", "--name", "repo-a")
        out = run(root, hook).stdout
        check(r.returncode == 0 and repo.is_dir() and "knowledge/repo-a/" in out and "引き続き参照" in r.stdout,
              "中の登録を外しても、knowledge/ に残っている間は一覧に出る（そう知らせる）")
        listed = run(root, "tools/knowledge.py", "list").stdout
        check("knowledge/repo-a" in listed and "knowledge/memo.md" in listed, "list は、knowledge/ の未登録のものも示す")
        shutil.rmtree(repo_b)
        out = run(root, hook).stdout
        d = run(root, "tools/doctor.py")
        check("knowledge/repo-b が見つからない" in out and d.returncode == 1, "登録した中のフォルダが消えると、起動フックと doctor が知らせる")
        run(root, "tools/knowledge.py", "remove", "--name", "repo-b")

        ext = make_knowledge(tmp / "kn" / "ext")
        reg = {"knowledge": [{"name": "hand", "path": str(repo), "purpose": "手で書いた", "first": ""}]}
        (root / "knowledge.local.json").write_text(json.dumps(reg), encoding="utf-8")
        r = run(root, "tools/knowledge.py", "sync")
        r2 = run(root, "tools/knowledge.py", "add", "--name", "ext", "--path", str(ext), "--purpose", "外")
        local = jload(root / ".claude/settings.local.json")
        check(r.returncode == 0 and r2.returncode == 0 and jload(root / "knowledge.local.json")["knowledge"][0]["path"] == "knowledge/repo-a"
              and local["permissions"]["additionalDirectories"] == [str(ext)] and local["permissions"]["ask"] == [f"Edit(/{ext}/**)"],
              "中と外を混ぜて登録でき、環境の設定には外の場所だけが入る")
        run(root, "tools/knowledge.py", "remove", "--name", "ext")

        (root / "knowledge/link-out").symlink_to(ext)
        (root / "knowledge/dead").symlink_to(tmp / "kn" / "nothing")
        out = run(root, hook).stdout
        d = run(root, "tools/doctor.py")
        check("link-out" in out and "外の場所へのリンク" in out and "リンク先がない" in out, "起動フックが、外へのリンクと切れたリンクを知らせる")
        check(d.returncode == 0 and "knowledge/link-out" in d.stdout and "knowledge/dead" in d.stdout
              and "注意" in d.stdout, "doctor が、外へのリンクと切れたリンクに注意する")
        (root / "knowledge/dead").unlink()
        run(root, "tools/knowledge.py", "add", "--name", "ext", "--path", "knowledge/link-out", "--purpose", "リンク先")
        d = run(root, "tools/doctor.py")
        out = run(root, hook).stdout
        check(jload(root / "knowledge.local.json")["knowledge"][-1]["path"] == str(ext) and "knowledge/link-out" not in
              "".join(l for l in d.stdout.splitlines() if l.startswith("注意")) and "外の場所へのリンク" not in out,
              "外へのリンクは、実体の場所で登録でき、登録後は注意が消える")

        (root / "knowledge/same").symlink_to(repo)
        r = run(root, "tools/knowledge.py", "update", "--name", "hand", "--purpose", "一度だけの用途")
        out = run(root, hook).stdout
        check(r.returncode == 0 and out.count("一度だけの用途") == 1 and "knowledge/same/: knowledge/ の中の別の場所（knowledge/repo-a）へのリンク" in out,
              "中へのリンクがあっても、登録した用途は 1 回だけ出る")
        (root / "knowledge/same").unlink()

        original_settings = (root / ".claude/settings.json").read_text(encoding="utf-8")
        for label, edit, expect in [
                ("編集前の確認", lambda s: s["permissions"]["ask"].remove("Edit(/knowledge/**)"), "knowledge/ の中の編集前の確認がない"),
                ("自動読み込みの停止", lambda s: s.__setitem__("claudeMdExcludes", s["claudeMdExcludes"][1:]), "CLAUDE.md を自動で読み込まない設定")]:
            s = json.loads(original_settings)
            edit(s)
            (root / ".claude/settings.json").write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
            d = run(root, "tools/doctor.py")
            check(d.returncode == 1 and expect in d.stdout, f"knowledge/ の保護（{label}）が消えると、doctor が NG を出す")
        (root / ".claude/settings.json").write_text(original_settings, encoding="utf-8")
        (root / ".ignore").write_text("# empty\n", encoding="utf-8")
        d = run(root, "tools/doctor.py")
        check(d.returncode == 1 and ".ignore の設定がない" in d.stdout, "検索の対象にする設定が消えると、doctor が NG を出す")

        nested = tmp / "knowledge" / "wb"
        shutil.copytree(SRC, nested, ignore=IGNORE)
        d = run(nested, "tools/doctor.py")
        check(d.returncode == 1 and "knowledge という名前のフォルダの中" in d.stdout,
              "作業台が knowledge という名前のフォルダの中にあると、doctor が NG を出す")
        upper_dir = tmp / "kn-case" / "Knowledge" / "wb"
        shutil.copytree(SRC, upper_dir, ignore=IGNORE)
        d = run(upper_dir, "tools/doctor.py")
        check(d.returncode == 0 and "大文字小文字だけ違う" in d.stdout, "大文字の Knowledge の中にあると、doctor が注意する")

        # --- 正常な場合 ---
        root, kn = fresh(tmp, "ok")
        r = run(root, "tools/doctor.py")
        check(r.returncode == 0 and "注意" not in r.stdout.split("結果:")[0], "正常な作業台で doctor が NG・注意なし")
        repos = (root / "REPOS.local.md").read_text(encoding="utf-8")
        check("CLAUDE.md, README.md" in repos, "add で「最初に読むファイル」が自動で入る")
        local = jload(root / ".claude/settings.local.json")
        check(f"Edit(/{kn}/**)" in local["permissions"]["ask"] and local["permissions"]["additionalDirectories"] == [str(kn)],
              "add で、この環境の設定に場所と編集前の確認（ask）が入る")
        check((root / ".claude/settings.json").read_text(encoding="utf-8") == (SRC / ".claude/settings.json").read_text(encoding="utf-8"),
              "add は共有の設定を変えない")
        p = subprocess.run([sys.executable, "-c",
                            "import sys; sys.path.insert(0,'tools'); import wb_common, doctor; "
                            "print(all(wb_common.edit_guard(x)==doctor.edit_guard(x) for x in ['/a/b','~/c']))"],
                           cwd=root, capture_output=True, text=True)
        check(p.stdout.strip() == "True", "編集前の確認の式が、登録と点検で一致する")

        out = run(root, ".claude/hooks/session_start.py").stdout
        check("ナレッジ「a」" in out and "スキル 1 件: demo" in out and "用途: テスト用" in out,
              "起動フックがナレッジ名・スキル・用途を伝える")

        r = run(root, ".claude/hooks/capture_feedback.py", stdin=json.dumps({"prompt": "そうじゃなくて、表で出して", "session_id": "s1"}))
        r2 = run(root, ".claude/hooks/capture_feedback.py", stdin=json.dumps({"prompt": "改善メモ：参照元を必ず書いて"}))
        for prompt in ["今日の学習の続きを教えて", "/kaizen 違うものも見て", "改善メモは何件ありますか",
                       "AとBの違うところを教えて", "誤り訂正符号を説明して", "毎回の起動手順を教えて"]:
            capture(root, prompt)
        r3 = run(root, ".claude/hooks/capture_feedback.py", stdin="これはJSONではない")
        items = inbox(root)
        check(len(items) == 2, f"指摘 2 件だけが記録される（普通の発言・コマンド・よくある誤検出は記録しない）: {len(items)} 件")
        check([i["kind"] for i in items] == ["auto", "manual"], "文の頭の「改善メモ：」だけが manual になる")
        check(r.returncode == r2.returncode == r3.returncode == 0, "記録フックは壊れた入力でも終了コード 0")
        capture(root, "That is wrong. Redo it.")
        capture(root, "前の回答はおかしいです")
        check(len(inbox(root)) == 4, "英語の指摘と「おかしい」も記録される")
        for prompt in ["redox 反応を説明して", "次から次へと質問が来ます"]:
            capture(root, prompt)
        check(len(inbox(root)) == 4, "語の一部（redox）や「次から次」は記録しない")
        capture(root, "以下を貼ります\n改善メモ：これは資料の中の文")
        capture(root, "それはwrongです")
        items = inbox(root)
        check(len(items) == 6 and items[4]["kind"] == "auto" and items[5]["kind"] == "auto",
              "2 行目以降の「改善メモ：」は auto（貼った資料のことがある）、日本語に続く英語の指摘も記録される")
        ids = [i["id"] for i in items]
        run(root, "tools/kaizen.py", "close", "--status", "duplicate", "--ids", *ids[2:])

        r = run(root, "tools/kaizen.py", "note", "参照元の書き忘れ")
        check(r.returncode == 0, "kaizen note が成功する")
        out = run(root, ".claude/hooks/session_start.py").stdout
        check("未処理の改善メモ: 3 件" in out, "起動フックが未処理の件数を伝える")
        rep = run(root, "tools/kaizen.py", "report").stdout
        check("未処理の改善メモ: 3 件" in rep, "kaizen report が件数を出す")
        r = run(root, "tools/kaizen.py", "close", "--status", "rejected", "--ids", ids[0], "--memo", "その場限り")
        check(r.returncode == 0, "kaizen close が成功する")
        r = run(root, "tools/kaizen.py", "close", "--status", "adopted", "--ids", "K-存在しない")
        check(r.returncode == 1, "存在しない ID の close は失敗する")
        rep = run(root, "tools/kaizen.py", "report").stdout
        check("未処理の改善メモ: 2 件" in rep and "その場限り" in rep, "締めたメモが残りから消え、見送りの理由が出る")
        with open(root / "kaizen/inbox.jsonl", "a", encoding="utf-8") as f:
            f.write("{壊れた行\n")
        with open(root / "kaizen/inbox.jsonl", "a", encoding="utf-8") as f:
            f.write("123\n")
        rep = run(root, "tools/kaizen.py", "report")
        check(rep.returncode == 0 and "読めない行が 2 行" in rep.stdout, "辞書でない行も、読めない行として扱い、report が落ちない")
        r = run(root, "tools/kaizen.py", "close", "--status", "adopted", "--ids", ids[1])
        check(r.returncode == 0 and "123" in (root / "kaizen/inbox.jsonl").read_text(encoding="utf-8") and "{壊れた行" in (root / "kaizen/inbox.jsonl").read_text(encoding="utf-8"),
              "close は読めない行を消さずに残す")
        run(root, "tools/kaizen.py", "log", "--title", "テスト", "--files", "CLAUDE.md", "--reason", "検査", "--ids", ids[1])
        check("## " in (root / "kaizen/CHANGELOG.md").read_text(encoding="utf-8").split("新しいものが下。")[1], "kaizen log が CHANGELOG に追記する")
        run(root, "tools/kaizen.py", "log", "--local", "--title", "ナレッジを追加: a", "--files", "knowledge.local.json", "--reason", "検査")
        check("ナレッジを追加: a" in (root / "kaizen/CHANGELOG.local.md").read_text(encoding="utf-8")
              and "ナレッジを追加" not in (root / "kaizen/CHANGELOG.md").read_text(encoding="utf-8"),
              "log --local は、この環境だけの記録に書く")

        run(root, ".claude/hooks/session_end.py", stdin=json.dumps({"session_id": "s1", "transcript_path": "/x/s1.jsonl", "reason": "exit"}))
        check("/x/s1.jsonl" in (root / "kaizen/sessions.jsonl").read_text(encoding="utf-8"), "終了フックが会話の記録の場所を残す")

        # 控えと復元
        r = run(root, "tools/kaizen.py", "snapshot")
        snap = r.stdout.strip().split(": ")[-1]
        r2 = run(root, "tools/kaizen.py", "snapshot")
        check(r2.returncode == 0 and r2.stdout.strip().split(": ")[-1] != snap, "続けて控えを取っても名前が重ならない")
        p = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0,'tools'); import kaizen; "
                            "n=[kaizen.take_snapshot('t') for _ in range(3)]; print(len(set(n)))"],
                           cwd=root, capture_output=True, text=True)
        check(p.stdout.strip() == "3", "同じ秒に 3 回控えを取っても、名前が重ならず失敗しない")
        original = (root / "CLAUDE.md").read_text(encoding="utf-8")
        (root / "CLAUDE.md").write_text(original + "\n- テストで足したルール\n", encoding="utf-8")
        kb = make_knowledge(tmp / "ok" / "knowledge-b")
        run(root, "tools/knowledge.py", "add", "--name", "b", "--path", str(kb), "--purpose", "あとから足した")
        r = run(root, "tools/kaizen.py", "restore", snap, "--dry-run")
        check(r.returncode == 0 and "CLAUDE.md" in r.stdout and "knowledge.local.json" in r.stdout
              and "テストで足したルール" in (root / "CLAUDE.md").read_text(encoding="utf-8"),
              "restore --dry-run は変わるファイルを示し、何も変えない")
        r = run(root, "tools/kaizen.py", "restore", snap, "--only", "knowledge", "--dry-run")
        check(all(f in r.stdout for f in ["knowledge.local.json", "settings.local.json", "REPOS.local.md"]),
              "restore --only knowledge --dry-run は、作り直される 3 ファイルをすべて示す")
        r = run(root, "tools/kaizen.py", "restore", snap, "--only", "rules")
        reg = jload(root / "knowledge.local.json")
        check(r.returncode == 0 and (root / "CLAUDE.md").read_text(encoding="utf-8") == original
              and [x["name"] for x in reg["knowledge"]] == ["a", "b"],
              "restore --only rules はルールだけを戻し、ナレッジの登録は残す")
        check(any("before-restore" in p.name for p in (root / "kaizen/snapshots").iterdir()),
              "restore の前の状態も控えに残る")
        local = jload(root / ".claude/settings.local.json")
        local["permissions"].setdefault("allow", []).append("Bash(ls *)")
        (root / ".claude/settings.local.json").write_text(json.dumps(local), encoding="utf-8")
        r = run(root, "tools/kaizen.py", "restore", snap, "--only", "knowledge")
        local = jload(root / ".claude/settings.local.json")
        check(r.returncode == 0 and [x["name"] for x in jload(root / "knowledge.local.json")["knowledge"]] == ["a"]
              and str(kb) not in local["permissions"]["additionalDirectories"] and "Bash(ls *)" in local["permissions"]["allow"],
              "restore --only knowledge は登録を戻し、設定を作り直す（ほかの設定は残す）")
        check(run(root, "tools/kaizen.py", "restore", "存在しない控え").returncode == 1, "存在しない控えは restore できない")
        outside = tmp / "outside"
        (outside / "snap").mkdir(parents=True)
        check(run(root, "tools/kaizen.py", "restore", str(outside / "snap")).returncode == 1
              and run(root, "tools/kaizen.py", "restore", "../snapshots").returncode == 1,
              "控え置き場の外は restore できない")
        s = jload(root / ".claude/settings.json")
        check("Bash(python3 tools/kaizen.py restore *)" in s["permissions"]["ask"], "restore は実行前に確認が出る設定になっている")
        check(run(root, "tools/doctor.py").returncode == 0, "復元の後も doctor が通る")
        (root / ".claude/hooks/capture_feedback.py").unlink()
        r = run(root, "tools/kaizen.py", "restore", snap, "--only", "rules")
        check(r.returncode == 0 and (root / ".claude/hooks/capture_feedback.py").exists(),
              "restore --only rules で、消えたフックも戻る（doctor の案内どおりに直る）")
        run(root, "tools/knowledge.py", "add", "--name", "b2", "--path", str(kb), "--purpose", "x")
        before = (root / "REPOS.local.md").read_text(encoding="utf-8"), (root / "knowledge.local.json").read_text(encoding="utf-8")
        good = (root / ".claude/settings.local.json").read_text(encoding="utf-8")
        (root / ".claude/settings.local.json").write_text("{", encoding="utf-8")
        r = run(root, "tools/kaizen.py", "restore", snap, "--only", "knowledge")
        after = (root / "REPOS.local.md").read_text(encoding="utf-8"), (root / "knowledge.local.json").read_text(encoding="utf-8")
        check(r.returncode == 1 and r.stderr.startswith("NG:") and before == after,
              "設定が壊れているとき、restore --only knowledge は何も変えずに NG を返す")
        (root / ".claude/settings.local.json").write_text(good, encoding="utf-8")
        run(root, "tools/knowledge.py", "remove", "--name", "b2")

        # 差し替え・説明の修正・削除
        run(root, "tools/knowledge.py", "add", "--name", "b", "--path", str(kb), "--purpose", "二つ目")
        r = run(root, "tools/knowledge.py", "replace", "--name", "a", "--path", str(kb))
        check(r.returncode != 0, "replace で、ほかの登録と同じ場所にはできない")
        kn2 = tmp / "ok" / "knowledge-moved"
        shutil.copytree(kn, kn2)
        r = run(root, "tools/knowledge.py", "replace", "--name", "a", "--path", str(kn2))
        local = jload(root / ".claude/settings.local.json")
        check(r.returncode == 0 and sorted(local["permissions"]["additionalDirectories"]) == sorted([str(kn2), str(kb)])
              and f"Edit(/{kn2}/**)" in local["permissions"]["ask"] and f"Edit(/{kn}/**)" not in local["permissions"]["ask"],
              "replace で場所と編集前の確認がそろって変わる")
        r = run(root, "tools/knowledge.py", "update", "--name", "b", "--purpose", "A|B の比較 と\n改行")
        repos = (root / "REPOS.local.md").read_text(encoding="utf-8")
        row = [l for l in repos.splitlines() if l.startswith("| b ")][0]
        check(r.returncode == 0 and "A\\|B の比較 と 改行" in row and len(row.replace("\\|", "").split("|")) == 6,
              "update で用途を直せ、| や改行があっても表が崩れない")
        check(run(root, "tools/doctor.py").returncode == 0, "差し替えと修正の後も doctor が通る")
        for label, path in [("存在しないフォルダ", str(tmp / "ない")), ("相対パス", "相対/パス"),
                            ("ホームのフォルダ", str(Path.home())), ("ホームより上", str(Path.home().parent)),
                            ("作業台そのもの", str(root)), ("作業台の中", str(root / "notes"))]:
            r = run(root, "tools/knowledge.py", "add", "--name", "x", "--path", path)
            check(r.returncode != 0, f"{label}は add できない")
        (tmp / "ok" / "alias").symlink_to(kb)
        for label, path in [("./ を挟んだ書き方", f"{tmp}/ok/./knowledge-b"), ("../ を挟んだ書き方", f"{tmp}/ok/x/../knowledge-b/"),
                            ("別名（シンボリックリンク）", str(tmp / "ok" / "alias"))]:
            (tmp / "ok" / "x").mkdir(exist_ok=True)
            r = run(root, "tools/knowledge.py", "add", "--name", "dup", "--path", path)
            check(r.returncode != 0 and "登録されています" in r.stderr, f"同じ場所は、{label}でも add できない")
        upper = f"{tmp}/ok/KNOWLEDGE-B"
        if Path(upper).exists():  # 大文字小文字を区別しない場所（macOS の標準など）だけで確かめる
            r = run(root, "tools/knowledge.py", "add", "--name", "dup", "--path", upper)
            check(r.returncode != 0, "大文字小文字だけが違う書き方でも、同じ場所は add できない")
            kc = make_knowledge(tmp / "ok" / "knowledge-c")
            run(root, "tools/knowledge.py", "add", "--name", "c", "--path", f"{tmp}/ok/KNOWLEDGE-C")
            reg = jload(root / "knowledge.local.json")
            check([x["path"] for x in reg["knowledge"] if x["name"] == "c"] == [str(kc)],
                  "登録には、実際のフォルダ名の大文字小文字で保存する")
            run(root, "tools/knowledge.py", "remove", "--name", "c")
        ks = make_knowledge(tmp / "ok" / "k  space")
        run(root, "tools/knowledge.py", "add", "--name", "sp", "--path", str(ks))
        check(f"| {ks} |" in (root / "REPOS.local.md").read_text(encoding="utf-8") and run(root, "tools/doctor.py").returncode == 0
              and "REPOS.local.md に" not in run(root, "tools/doctor.py").stdout,
              "場所に連続した空白があっても、一覧の場所は正本と同じ")
        run(root, "tools/knowledge.py", "remove", "--name", "sp")
        r = run(root, "tools/knowledge.py", "add", "--name", "x", "--path", "~")
        check(r.returncode != 0 and "広すぎる" in r.stderr, "~ だけを渡すと「広すぎる」と伝える")
        r = run(root, "tools/knowledge.py", "add", "--name", "x", "--path", str(tmp / "ok"))
        check(r.returncode != 0, "作業台を含む場所は add できない")
        r = run(root, "tools/knowledge.py", "remove", "--name", "a")
        local = jload(root / ".claude/settings.local.json")
        check(r.returncode == 0 and local["permissions"]["additionalDirectories"] == [str(kb)]
              and f"Edit(/{kb}/**)" in local["permissions"]["ask"] and kn2.is_dir(),
              "remove で 1 件だけ登録が外れ、ほかの登録とフォルダ自体は残る")
        reg = jload(root / "knowledge.local.json")
        reg["knowledge"].append({"name": "hand", "path": f"{tmp}/ok/./knowledge-b", "purpose": "", "first": ""})
        (root / "knowledge.local.json").write_text(json.dumps(reg), encoding="utf-8")
        r = run(root, "tools/knowledge.py", "sync")
        check(r.returncode != 0 and "同じです" in r.stderr, "手で足した重複の場所は、sync が断る")
        reg["knowledge"].pop()
        (root / "knowledge.local.json").write_text(json.dumps(reg), encoding="utf-8")
        local = jload(root / ".claude/settings.local.json")
        local["permissions"]["additionalDirectories"].append(str(tmp))
        (root / ".claude/settings.local.json").write_text(json.dumps(local), encoding="utf-8")
        d = run(root, "tools/doctor.py")
        check(d.returncode == 0 and f"OK   自分で足した参照フォルダ（ナレッジとしては登録していない）: {tmp}" in d.stdout,
              "自分で足した参照フォルダには、注意を出さない")
        (root / "knowledge.local.json").write_text('{"knowledge": []}', encoding="utf-8")
        r = run(root, "tools/knowledge.py", "sync")
        local = jload(root / ".claude/settings.local.json")
        check(r.returncode == 0 and local["permissions"]["additionalDirectories"] == [str(tmp)]
              and not any(x.startswith("Edit(") for x in local["permissions"]["ask"]) and "Bash(ls *)" in local["permissions"]["allow"],
              "正本を手で直して sync すると、外した場所が設定から消える（自分で足した参照フォルダやほかの設定は残る）")
        check(run(root, "tools/doctor.py").returncode == 0, "手で直して sync した後も doctor が通る")
        (root / ".claude/settings.local.json").write_text('{"permissions": []}', encoding="utf-8")
        r = run(root, "tools/knowledge.py", "list")
        d = run(root, "tools/doctor.py")
        check(r.returncode != 0 and r.stderr.startswith("NG:") and "Traceback" not in r.stderr + d.stdout + d.stderr
              and d.returncode == 1, "形の違う設定は、Python のエラーではなく NG として伝える")

        # --- わざと壊した場合：doctor が NG を出すこと ---
        def broken(name, breaker, label):
            root_b, kn_b = fresh(tmp, name)
            breaker(root_b, kn_b)
            r = run(root_b, "tools/doctor.py")
            check(r.returncode == 1, f"壊した場合に doctor が NG: {label}")
            out = run(root_b, ".claude/hooks/session_start.py")
            check(out.returncode == 0, f"壊した場合も起動フックは止まらない: {label}")
            return out.stdout

        def edit_common(root_b: Path, old: str, new: str) -> None:
            p = root_b / "tools/wb_common.py"
            p.write_text(p.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")

        broken("b1", lambda r, k: (r / ".claude/settings.json").write_text("{ \"permissions\": [ }", encoding="utf-8"), "settings.json が壊れている")
        out = broken("b2", lambda r, k: shutil.rmtree(k), "ナレッジのフォルダが消えた")
        check("見つからない" in out, "起動フックがナレッジの消失を伝える")
        broken("b3", lambda r, k: (r / "CLAUDE.md").write_text("# no import\n", encoding="utf-8"), "CLAUDE.md が一覧を読み込まない")
        broken("b4", lambda r, k: (r / ".claude/hooks/capture_feedback.py").unlink(), "フックのファイルがない")
        broken("b5", lambda r, k: (r / ".claude/skills/kaizen/SKILL.md").write_text("名前なし\n", encoding="utf-8"), "スキルの先頭が壊れている")
        broken("b6", lambda r, k: edit_common(r, '"勝手に",', '"勝手に,'), "語句の一覧に文法の誤り（記録が止まる）")
        root_r, _ = fresh(tmp, "b6r")
        snap_r = run(root_r, "tools/kaizen.py", "snapshot").stdout.strip().split(": ")[-1]
        edit_common(root_r, '"勝手に",', '"勝手に,')
        r = run(root_r, "tools/kaizen.py", "restore", snap_r, "--only", "rules")
        check(r.returncode == 0 and run(root_r, "tools/doctor.py").returncode == 0,
              "共通部品が壊れても、doctor の案内どおり restore --only rules で戻せる")
        r = run(root_r, "tools/kaizen.py", "report")
        check(r.returncode == 0, "戻した後は kaizen.py のほかの操作も動く")
        broken("b7", lambda r, k: edit_common(r, "FEEDBACK_EXCLUDES = [", "FEEDBACK_EXCLUDES = 未定義 + ["), "共通部品が読み込み時に失敗する")
        broken("b8", lambda r, k: (r / ".claude/settings.local.json").unlink(), "この環境の設定がない")
        out = broken("b9", lambda r, k: (r / "knowledge.local.json").write_text("{", encoding="utf-8"), "登録のファイルが壊れている")
        check("読めない" in out and "ナレッジはまだない" not in out, "登録が壊れたとき、起動フックは食い違う 2 つの知らせを出さない")
        out = broken("b11", lambda r, k: (r / "knowledge.local.json").write_text('{"knowledge": [{"name": "a", "path": 5}]}', encoding="utf-8"),
                     "登録の場所が文字でない")
        check("読めない" in out, "登録の形が崩れたとき、起動フックは「読めない」と伝える")
        for name, text in [("b12", '{"permissions": {"ask": [1]}, "hooks": {}}')]:
            root_b, _ = fresh(tmp, name)
            (root_b / ".claude/settings.json").write_text(text, encoding="utf-8")
            d = run(root_b, "tools/doctor.py")
            check(d.returncode == 1 and "Traceback" not in d.stdout + d.stderr, "共有の設定の ask に文字でないものがあっても、NG として伝える")
        out = broken("b10", lambda r, k: (r / ".claude/settings.local.json").write_text("{", encoding="utf-8"), "この環境の設定が壊れている")
        check("settings.local.json を読めない" in out, "この環境の設定が壊れたとき、起動フックが伝える")

    ok = sum(1 for c, _ in results if c)
    for c, name in results:
        print(("PASS " if c else "FAIL ") + name)
    for s in skipped:
        print("SKIP " + s)
    print(f"\n{ok}/{len(results)} 合格" + (f"（省略 {len(skipped)} 件）" if skipped else ""))
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
