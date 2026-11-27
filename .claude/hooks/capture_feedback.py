"""UserPromptSubmit フック：指摘や言い直しらしい発言を kaizen/inbox.jsonl に記録する。
文の頭が「改善メモ：」なら manual、ほかは決まった言い回しを含むときに auto として記録する。
発言そのものは止めない。常に終了コード 0 で終わる。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

try:
    import wb_common as wb

    data = json.loads(sys.stdin.read() or "{}")
    prompt = data.get("prompt") or data.get("user_prompt") or ""
    if prompt and not prompt.lstrip().startswith("/"):
        hits = wb.match_feedback(prompt)
        if hits:
            wb.append_jsonl(wb.INBOX, {
                "id": wb.new_id(),
                "at": wb.now_iso(),
                "kind": "manual" if wb.is_manual(prompt) else "auto",
                "matched": hits,
                "text": wb.excerpt(prompt),
                "session_id": data.get("session_id", ""),
            })
except Exception:
    pass

sys.exit(0)
