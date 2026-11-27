"""SessionEnd フック：会話の記録ファイルの場所を kaizen/sessions.jsonl に残す（/kaizen で読み返すため）。
常に終了コード 0 で終わる。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

try:
    import wb_common as wb

    data = json.loads(sys.stdin.read() or "{}")
    wb.append_jsonl(wb.SESSIONS, {
        "at": wb.now_iso(),
        "session_id": data.get("session_id", ""),
        "reason": data.get("reason", ""),
        "transcript_path": data.get("transcript_path", ""),
    })
except Exception:
    pass

sys.exit(0)
