"""`ndf run` が呼んだ AI が直接読んだ Skill の文書を、会話の記録から拾って残す（#8193）。

`ndf run` の AI は Skill を起動せず、指示が指す文書（`skill_files`）をファイルとして読む。会話の記録は呼び出しが終わると消えるので、
消す前に、読んだ Skill の名前だけを状態の保存先の記録（表 ndf-files の `skill-reads`）へ 1 回 1 行で足す。会話の本文とパスは残さない。
使われない Skill を決める集計が読む。

読んだと数えるのは、Tool `Read` で開いたか、`Bash` の読むコマンドに渡した、このプラグインの Skill の `.md` だけである。指示に挙がっただけの文書と、
開発の対象として読んだ作業場所の中の同じ名前の Skill は数えない。
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ndf.adapters import private_rows, transcript
from ndf.core import places
from ndf.domains.records import jsonl
from ndf.domains.run import skill_files

RECORD = "skill-reads"
# 文書の中身を出す Bash のコマンド
_SHOWS = re.compile(r"\b(?:cat|head|tail|sed|awk|grep|rg|less|nl)\b")


def keep_reads(talks: Iterable[Path], since: datetime, cwd: Path) -> None:
    """会話の記録 `talks`（サブエージェントのものも）で `since` より後に読まれた Skill の名前を残す。残せなくても呼び出しは成功のままにする。"""
    try:
        files = [path for talk in talks for path in (talk, *talk.with_suffix("").rglob("*.jsonl")) if path.is_file()]
        found = sorted({name for path in files for name in _skills_read(path, since.timestamp())})
        if not found:
            return
        kept = places.file_path(RECORD, cwd)
        with jsonl.lock(kept):
            private_rows.write_row(kept, {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "skills": found})
    except Exception as exc:  # noqa: BLE001 ファイル: 利用の記録を残せなくても、AI の回答は返す
        print(f"読んだ Skill の記録を残せない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def _skills_read(path: Path, since: float) -> Iterator[str]:
    """会話の記録 `path` の、UNIX 秒 `since` より後の Tool の呼び出しが読んだ Skill の名前。"""
    root = skill_files.root()
    with path.open(encoding="utf-8", errors="replace") as lines:
        records = [transcript.json_line(line) for line in lines if str(root) in line]
    for record in records:
        # 利用者の行（指示）には Tool の呼び出しが無い。書きかけの行は辞書にならない
        at = transcript.timestamp_seconds(record.get(transcript.TIMESTAMP)) if isinstance(record, dict) else None
        if at is not None and at >= since:
            yield from (name for used in transcript.tool_uses(record) for name in _skills_in(used, root))


def _skills_in(used: Mapping[str, Any], root: Path) -> list[str]:
    """Tool の呼び出し `used` が読む文書の Skill の名前。Bash では、根を変数か `cd` で持つ書き方（`$S/<Skill>/a.md`）も拾う。"""
    shell = used["name"] == "Bash"
    text = str(used["input"].get("command") if shell else used["input"])
    if used["name"] not in ("Read", "Bash") or str(root) not in text or (shell and not _SHOWS.search(text)):
        return []
    before = rf"(?:{re.escape(str(root))}/|\$\{{?\w+\}}?/|(?<![^\s\"'=;(]))"
    names = re.findall(rf"{before}([\w-]+)/[^\s\"';|&)]*\.md\b", text)
    return [name for name in names if (root / name).is_dir()]
