#!/usr/bin/env python3
"""子を止めて続けた会話がプロンプトのキャッシュに当たったかを、会話の記録から読む（#4982 の実装の測定）。

製品のコードではない。Pull Request の本文に書いた値へ辿り直すために置く。

    python3 issues/4982/measure-resume.py <会話の記録.jsonl> --since 2026-12-12T03:00:00Z --line '続けて渡した 1 行'

`--since`（続けた時刻）より後の最初の応答の `usage` と、直前の応答の文脈の大きさ（入力・書き込み・読み出しの合計）を
JSON で出す。当たりは、読み出しが直前の文脈の 0.9 倍以上（設計書の実測 M2 と同じ）。`--line` を付けると、その 1 行の
利用者の発言が、`--since` の後で最初の応答より前にあるか（`line_before_response`）も出す。
サブエージェントの記録と、API を呼ばずに作られた応答（`<synthetic>`）は読まない。

`--relay-logs` は、中継の記録（`<中継の置き場>/wrappers/*/log.jsonl`）から、ラッパーが子を止めて回答の 1 行で会話を
続けた実行（`answer_result` が `entered`）をすべて拾い、同じ値を 1 行 1 件の JSON で出す。`--since` は続けた子の起動の
時刻、1 行は起動の後で最初の応答より前の利用者の発言である。前後の応答が無い実行は `error` を持つ行になる。

    python3 issues/4982/measure-resume.py --relay-logs ~/.local/state/ndf/relay/wrappers --transcripts ~/.claude/projects
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

HIT_RATIO = 0.9
KEYS = ("cache_read_input_tokens", "cache_creation_input_tokens", "input_tokens")


def at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def text_of(content: object) -> str:
    """利用者の発言の本文。Tool の結果は含めない。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text")


def records(path: Path):
    """記録のうち、時刻を持ちサブエージェントでないものを、(時刻, 記録, message) で順に返す。"""
    with path.open(encoding="utf-8") as stream:
        for raw in stream:
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if record.get("isSidechain") or not record.get("timestamp"):
                continue
            yield at(record["timestamp"]), record, record.get("message") or {}


def answered(record: dict, message: dict) -> bool:
    """API の応答か。"""
    return record.get("type") == "assistant" and message.get("model") != "<synthetic>" and bool(message.get("usage"))


def measure(path: Path, since: datetime, line: str | None = None) -> dict:
    before: dict | None = None
    first: dict | None = None
    line_seen = False
    for stamp, record, message in records(path):
        if record.get("type") == "user" and line is not None and stamp >= since:
            line_seen = line_seen or line in text_of(message.get("content"))
        if not answered(record, message):
            continue
        usage = {key: int(message["usage"].get(key) or 0) for key in KEYS}
        if stamp < since:
            before = {"at": record["timestamp"], **usage}
        else:
            first = {"at": record["timestamp"], **usage}
            break
    if before is None or first is None:
        raise SystemExit("時刻の前と後の応答がそろっていない")
    context = sum(before[key] for key in KEYS)
    ratio = first["cache_read_input_tokens"] / context if context else 0.0
    out = {
        "previous_context": context,
        "previous_at": before["at"],
        "first": first,
        "interval_seconds": round((at(first["at"]) - at(before["at"])).total_seconds()),
        "read_ratio": round(ratio, 3),
        "hit": ratio >= HIT_RATIO,
    }
    if line is not None:
        out["line_before_response"] = line_seen
    return out


def passed_line(path: Path, since: datetime) -> str | None:
    """`since` の後で最初の応答より前の、利用者の発言の本文（中断の印は除く）。"""
    for stamp, record, message in records(path):
        if stamp < since or record.get("isMeta"):
            continue
        if answered(record, message):
            return None
        text = text_of(message.get("content")) if record.get("type") == "user" else ""
        if text and not text.startswith("[Request interrupted"):
            return text
    return None


def handoffs(log: Path):
    """中継の記録 1 件から、回答の 1 行が入った実行を (続けた起動, 同じ会話の前の起動) で順に返す。"""
    sections: list[dict] = []
    for raw in log.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if record.get("kind") == "section":
            sections.append(record)
        elif record.get("kind") == "answer_result" and record.get("result") == "entered" and sections:
            resumed = sections[-1]
            prior = [item for item in sections[:-1] if item.get("session_id") == resumed.get("session_id")]
            yield resumed, prior[-1] if prior else None


def from_relay(logs: Path, transcripts: Path):
    """中継の記録のすべての受け渡しを、続けた時刻の順に測る。"""
    found = sorted((pair for log in logs.glob("*/log.jsonl") for pair in handoffs(log)), key=lambda pair: pair[0]["at"])
    for resumed, prior in found:
        session, since = resumed["session_id"], at(resumed["at"])
        out = {
            "session": session[:8],
            "resumed": resumed["at"],
            "same_account": bool(prior) and prior.get("account") == resumed.get("account"),
        }
        path = next(iter(sorted(transcripts.glob(f"*/{session}.jsonl"))), None)
        if path is None:
            yield {**out, "error": "会話の記録が無い"}
            continue
        line = passed_line(path, since)
        try:
            got = measure(path, since, line or "")
        except SystemExit as exc:
            yield {**out, "error": str(exc)}
            continue
        yield {**out, **got, "line_before_response": line is not None}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("transcript", nargs="?", type=Path)
    parser.add_argument("--since", type=at, help="続けた時刻（ISO 8601）")
    parser.add_argument("--line", help="続けるときに渡した 1 行")
    parser.add_argument("--relay-logs", type=Path, help="中継のラッパーの置き場（`wrappers`）")
    parser.add_argument("--transcripts", type=Path, help="会話の記録の置き場（`projects`）。--relay-logs と使う")
    args = parser.parse_args()
    if args.relay_logs and args.transcripts:
        rows = from_relay(args.relay_logs, args.transcripts)
    elif args.transcript and args.since:
        rows = [measure(args.transcript, args.since, args.line)]
    else:
        parser.error("会話の記録と --since か、--relay-logs と --transcripts を渡す")
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
