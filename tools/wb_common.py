"""作業台の共通処理。フック・点検・改善のスクリプトから使う。標準ライブラリだけで動く。

ナレッジの置き場所は 2 つ。
  knowledge/ の下  … 置くだけで参照できる（git には入らない）。用途を書きたいときだけ登録する
  外のフォルダ     … 登録すると参照できる

登録は、環境（パソコン）ごとに持つ。git には入れない。
  knowledge.local.json         … 登録の正本（名前・場所・用途・最初に読むファイル）
  .claude/settings.local.json  … 正本から作る。外のフォルダの追加と、編集前の確認
                                 （knowledge/ の中の編集前の確認は、共有の settings.json にある）
  REPOS.local.md               … 正本から作る。CLAUDE.md が読み込む一覧
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / ".claude" / "settings.json"              # 共有の設定（git に入る）
LOCAL_SETTINGS = ROOT / ".claude" / "settings.local.json"  # この環境だけの設定
REGISTRY = ROOT / "knowledge.local.json"
REPOS_MD = ROOT / "REPOS.local.md"
KNOWLEDGE_DIR = ROOT / "knowledge"   # 置くだけで参照できるナレッジの置き場
KNOWLEDGE_PREFIX = "knowledge/"      # 中の登録は、作業台からの相対の場所で持つ
KAIZEN = ROOT / "kaizen"
INBOX = KAIZEN / "inbox.jsonl"
ARCHIVE = KAIZEN / "archive.jsonl"
SESSIONS = KAIZEN / "sessions.jsonl"

# 指摘・言い直しと見なす言い回し（/kaizen で見直して増減する）。英字は大文字・小文字を区別しない
FEEDBACK_PATTERNS = [
    "違う", "ちがう", "そうじゃな", "そうではな", "間違", "まちが", "やり直", "ではなく", "じゃなくて",
    "前にも", "また同じ", "何度も", "毎回", "覚えて", "次から", "今後は", "誤り", "不正確", "おかしい",
    "分かりにく", "わかりにく", "長すぎ", "冗長", "そこまで求めて", "勝手に",
    "wrong", "redo", "not what i",
]
# 上の言い回しを含んでも、指摘ではないことが多い言い方（誤検出を減らす）
FEEDBACK_EXCLUDES = ["違うところ", "違う点", "誤り訂正", "毎回の", "次から次"]
# 発言の頭がこの形なら、ユーザーの改善メモ（manual）として扱う。2 行目以降の行頭なら auto（貼った資料の中の文のことがある）
MANUAL_PREFIX = re.compile(r"^\s*改善メモ\s*[:：]")
MANUAL_LINE = re.compile(r"改善メモ\s*[:：]")  # 文の途中や 2 行目以降でも、改善メモの書き方なら auto として拾う


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def new_id() -> str:
    return "K-" + _dt.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


def load_json(path: Path, default=None):
    """JSON を読む。ファイルがなければ default を返す。壊れていれば例外を出す。"""
    if not path.exists():
        return {} if default is None else default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, data) -> None:
    """一時ファイルに書いてから置き換える（途中で止まっても壊れたファイルを残さない）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def expand(p: str) -> Path:
    """登録の場所を、実際のパスにする。相対の場所（knowledge/…）は、作業台からの相対。"""
    path = Path(os.path.expanduser(p))
    return path if path.is_absolute() else ROOT / path


def is_internal(path: str) -> bool:
    """knowledge/ の中の登録か（作業台の中なので、参照フォルダの追加も個別の確認も要らない）。"""
    return path.startswith(KNOWLEDGE_PREFIX)


def edit_guard(path: str) -> str:
    """ナレッジの編集前に確認を出す規則。// で始まる形はファイルシステムの絶対パスを表す。"""
    p = os.path.expanduser(path)
    return f"Edit(/{p}/**)" if p.startswith("/") else f"Edit({p}/**)"


# --- ナレッジの登録（正本） ---

def load_local_settings(path: Path = LOCAL_SETTINGS) -> dict:
    """この環境の設定を読む。ファイルがなければ空。形が違えば分かる言葉で例外を出す。"""
    data = load_json(path)
    perms = data.get("permissions", {}) if isinstance(data, dict) else None
    if not isinstance(perms, dict):
        raise ValueError(".claude/settings.local.json の形が違う（{\"permissions\": {…}} の形にする）")
    for key in ("additionalDirectories", "ask"):
        v = perms.get(key, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ValueError(f".claude/settings.local.json の {key} が、文字の一覧（[ ]）になっていない")
    return data


def true_path(p: str) -> Path:
    """実在するフォルダの、書き方をそろえた絶対パス（./ ../ ~ と別名を解き、大文字小文字も実体に合わせる）。"""
    real = expand(p).resolve()
    out = Path(real.anchor)
    for part in real.parts[1:]:
        cand = out / part
        if not cand.exists():
            break
        try:
            names = os.listdir(out)
        except OSError:
            names = []
        if part not in names:  # 大文字小文字を区別しない場所では、実際の名前に置き換える
            hit = [n for n in names if n.casefold() == part.casefold() and os.path.samefile(out / n, cand)]
            if hit:
                part = hit[0]
        out = out / part
    return out if out.exists() and os.path.samefile(out, real) else real


def same_place(a: str, b: str) -> bool:
    """2 つの場所が同じフォルダか。書き方（./ ../ ~ 大文字小文字など）が違っても同じなら真。"""
    pa, pb = expand(a), expand(b)
    try:
        return os.path.samefile(pa, pb)
    except OSError:  # どちらかがない
        return os.path.realpath(pa) == os.path.realpath(pb)


def load_registry(path: Path = REGISTRY) -> list[dict]:
    """登録の一覧を返す。ファイルがなければ空。壊れていれば例外を出す。"""
    data = load_json(path, {"knowledge": []})
    items = data.get("knowledge", []) if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("knowledge.local.json の knowledge が一覧になっていない")
    out = []
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("name"), str) or not isinstance(it.get("path"), str) \
                or not it["name"] or not it["path"]:
            raise ValueError("knowledge.local.json に、name か path がない（文字でない）項目がある")
        out.append({"name": str(it["name"]), "path": str(it["path"]),
                    "purpose": str(it.get("purpose", "")), "first": str(it.get("first", ""))})
    return out


def save_registry(rows: list[dict], path: Path = REGISTRY) -> None:
    write_json(path, {"knowledge": rows})


def scan_knowledge(folder: Path = KNOWLEDGE_DIR) -> list[dict]:
    """knowledge/ の直下に置かれたもの。隠しファイルと、説明の README.md は除く。"""
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.iterdir(), key=lambda x: x.name.casefold()):
        if p.name.startswith(".") or (p.name == "README.md" and p.is_file()):
            continue
        link = p.is_symlink()
        real, base = p.resolve(), folder.resolve()
        outside = link and p.exists() and base != real and base not in real.parents
        out.append({"rel": KNOWLEDGE_PREFIX + p.name, "path": p, "is_dir": p.is_dir(),
                    "broken": link and not p.exists(), "outside": outside,
                    "inner_link": link and p.exists() and not outside,
                    "target": KNOWLEDGE_PREFIX + real.relative_to(base).as_posix()
                    if link and base in real.parents else ""})
    return out


def registered_row(entry: dict, rows: list[dict]) -> dict | None:
    """knowledge/ に置かれたものに対応する登録（なければ None）。リンクは、リンク先の登録でもよい。"""
    for r in rows:
        if r["path"] == entry["rel"] or (not entry["broken"] and same_place(str(entry["path"]), r["path"])):
            return r
    return None


def md_cell(s: str) -> str:
    """表のマスに入れる文。| と改行で表が崩れないようにする（ほかの空白は変えない）。"""
    return re.sub(r"[\r\n]+", " ", s).replace("|", "\\|").strip()


def render_repos(rows: list[dict]) -> str:
    head = ("# ナレッジの一覧（この環境）\n\n"
            "このファイルは `knowledge.local.json` から自動で作られる。手で直さない（次の更新で消える）。\n"
            "追加・差し替え・削除・用途の修正は `/add-knowledge` で行う。git には入らない。\n"
            "`knowledge/` に置いたものは、登録しなくても参照できる（一覧は会話の開始時の知らせに出る）。\n\n")
    if not rows:
        return head + "登録されたナレッジはない。`knowledge/` に置くか、`/add-knowledge` で外のフォルダを登録できる。\n"
    body = "| 名前 | 場所 | 用途 | 最初に読むファイル |\n|---|---|---|---|\n"
    body += "".join(f"| {md_cell(r['name'])} | {md_cell(r['path'])} | {md_cell(r['purpose'])} | {md_cell(r['first'])} |\n"
                    for r in rows)
    return head + body


def apply_to_settings(local: dict, rows: list[dict], old_paths: list[str] = ()) -> dict:
    """この環境の設定に、登録を反映する。ほかの設定（Claude Code が足す allow など）は残す。
    old_paths は、外した・差し替えた前の場所。その場所の項目を取り除く。"""
    perms = local.setdefault("permissions", {})
    dirs0, asks0 = perms.get("additionalDirectories", []), perms.get("ask", [])
    rows = [r for r in rows if not is_internal(r["path"])]  # knowledge/ の中は、設定に足さない
    keep = {r["path"] for r in rows}
    # 場所と編集前の確認の両方がある項目は、このツールが足したもの。正本から消えていれば外す
    stale = [d for d in dirs0 if d not in keep and edit_guard(d) in asks0]
    drop = set(old_paths) | set(stale)
    dirs = [d for d in dirs0 if d not in drop]
    asks = [x for x in asks0 if x not in {edit_guard(p) for p in drop}]
    for r in rows:
        if r["path"] not in dirs:
            dirs.append(r["path"])
        if edit_guard(r["path"]) not in asks:
            asks.insert(0, edit_guard(r["path"]))
    perms["additionalDirectories"] = dirs
    perms["ask"] = asks
    return local


def match_feedback(text: str) -> list[str]:
    low = text.lower()
    for ex in FEEDBACK_EXCLUDES:
        low = low.replace(ex, " ")
    hits = [p for p in FEEDBACK_PATTERNS
            if (re.search(r"(?<![a-z])" + re.escape(p) + r"(?![a-z])", low) if p.isascii() else p in low)]
    if MANUAL_LINE.search(text):
        hits.insert(0, "改善メモ")
    return hits


def is_manual(text: str) -> bool:
    return bool(MANUAL_PREFIX.match(text))


# --- 記録（JSONL） ---

def read_jsonl_split(path: Path) -> tuple[list[dict], list[str]]:
    """読めた行と、読めなかった行（原文）を分けて返す。"""
    items, bad = [], []
    if not path.exists():
        return items, bad
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            item = json.loads(s)
        except json.JSONDecodeError:
            item = None
        (items.append(item) if isinstance(item, dict) else bad.append(line))  # 辞書でない行も、読めない行として扱う
    return items, bad


def read_jsonl(path: Path) -> list[dict]:
    return read_jsonl_split(path)[0]


def append_jsonl(path: Path, item: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


def write_jsonl(path: Path, items: list[dict], raw_lines: list[str] = ()) -> None:
    """items を書く。raw_lines（読めなかった行）は消さずに、そのまま末尾に残す。"""
    text = "".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items)
    text += "".join(l + "\n" for l in raw_lines)
    write_text(path, text)


def excerpt(text: str, limit: int = 400) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit] + "…"
