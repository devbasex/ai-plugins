"""中継のテストで claude の代わりに動かす偽の実行ファイルの本体（#6329）。

`relay_tmux_world` が PATH の先頭に置く `claude` から、テストを流す python で呼ばれる。振る舞いは決まっていて、本物の
claude の次の所だけを真似る。

- `--version` はバージョンの 1 行、`plugin ...` は空の一覧を返して終わる（ラッパーの下限の確かめとプラグインの更新が打つ）
- 会話の起動（`--session-id <ID>` か `--resume <ID>`）では、受けた入力（最後の引数）と応答を会話の記録へ書く。応答は、入力に
  次のセグメントのブロック（```` ```ndf-next ```` の囲み）があればその囲み、無ければ `ok` である
- 応答が囲みを持てば、本物と同じ Stop の hook（`hooks/entry.py claude Stop`）を呼ぶ（hook が次のセグメントのマーカーを書く）
- その後は入力を待ち、`/exit` か入力の終わりで終わる（kill されるまで動き続ける）
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "src"))

from ndf.domains.relay import observe  # noqa: E402 src をパスへ足した後に読む

VERSION_LINE = "2.1.400 (Claude Code)"
NEXT_BLOCK = re.compile(r"```ndf-next\n.*?\n```", re.S)
# 値を取る引数（値を入力と取り違えない）
VALUED = frozenset({"--session-id", "--resume", "--settings", "--model", "--permission-mode", "--plugin-dir", "--append-system-prompt"})


def _parse(args: list[str]) -> tuple[str | None, str | None]:
    """（会話の ID, 入力）。入力は値を取る引数の値でない、`-` で始まらない最後の引数。"""
    session, prompt, skip = None, None, False
    for i, arg in enumerate(args):
        if skip:
            skip = False
            continue
        if arg in VALUED:
            skip = True
            if arg in ("--session-id", "--resume") and i + 1 < len(args):
                session = args[i + 1]
        elif not arg.startswith("-"):
            prompt = arg
    return session, prompt


def _record(path: Path, session: str, kind: str, content: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"type": kind, "sessionId": session, "uuid": str(uuid.uuid4()), "message": {"role": kind, "content": content}}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _stop_hook(session: str, transcript: Path, reply: str) -> None:
    payload = {
        "hook_event_name": "Stop",
        "session_id": session,
        "transcript_path": str(transcript),
        "cwd": os.getcwd(),
        "stop_hook_active": False,
        "last_assistant_message": reply,
    }
    entry = PLUGIN_ROOT / "hooks" / "entry.py"
    env = {**os.environ, "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)}
    subprocess.run([sys.executable, str(entry), "claude", "Stop"], input=json.dumps(payload), text=True, env=env, timeout=30, check=False)


def main(args: list[str]) -> int:
    if args[:1] == ["--version"]:
        print(VERSION_LINE)
        return 0
    if args[:1] == ["plugin"]:
        print("[]")
        return 0
    session, prompt = _parse(args)
    if session is not None:
        transcript = observe.transcript_path(os.environ, Path.cwd(), session)
        if prompt is not None:
            _record(transcript, session, "user", prompt)
            found = NEXT_BLOCK.search(prompt)
            reply = found.group(0) if found else "ok"
            _record(transcript, session, "assistant", [{"type": "text", "text": reply}])
            print(reply, flush=True)
            if found:
                _stop_hook(session, transcript, reply)
    for line in sys.stdin:
        if line.strip() == "/exit":
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
