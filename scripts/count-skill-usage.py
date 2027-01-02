#!/usr/bin/env python3
"""NDF の Skill の使われた回数を Claude Code の会話の記録から数え、使われない機能の数を `.ndf/tmp/unused-features.json` に書く（#8114）。

    python3 scripts/count-skill-usage.py

`.ndf/project.json` の `materials.needs.usage` から、`ndf discover --aspect vision` が材料を集めるたびに呼ぶ。数える日数は環境変数
`NDF_USAGE_DAYS`（無ければ 90）。自動起動（Tool `Skill`）と明示起動（`/ndf:<名前>`）を、子のエージェントの記録も含めて数える。
`ndf run` の AI が Skill の文書を直接読んだ呼び出しは、`ndf run` が残した記録（`ndf.domains.run.skill_reads`）から数える（#8193）。
起動も直接読んだ記録も無い Skill を、使われない機能とする。

**読むだけで送信先を持たない。** 出すのは Claude Code へ配る NDF の Skill の名前と数だけで、会話の本文・ファイルのパスは出さない。
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
sys.path.insert(0, str(ROOT / "plugins/ndf/src"))
from ndf import identity  # noqa: E402
from skill_manifests import runtime_skills  # noqa: E402

UNUSED_FILE = Path(".ndf/tmp/unused-features.json")
DEFAULT_DAYS = 90
AUTO, EXPLICIT = "auto", "explicit"
# 明示起動の発言は、この印で始まる。本文の途中に印を引用しただけの発言は数えない
_COMMAND = re.compile(r"\s*(?:<command-message>[^<]*</command-message>\s*)?<command-name>/ndf:([^<]+)</command-name>")


def record_calls(record: dict[str, Any]) -> Iterator[tuple[str, str, str]]:
    """記録の 1 行にある NDF の Skill の起動（起動の ID・起動の種類・Skill の名前）。"""
    content = (record.get("message") or {}).get("content") or []
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
    for block in blocks:
        if record["type"] == "assistant" and block["type"] == "tool_use" and block["name"] == "Skill":
            plugin, _, name = str(block["input"].get("skill")).partition(":")
            if plugin == "ndf":
                yield block["id"], AUTO, name
        elif record["type"] == "user" and block["type"] == "text" and (found := _COMMAND.match(block["text"])):
            yield record["uuid"], EXPLICIT, found[1]


def count_calls(files: list[Path], since: datetime) -> Counter[tuple[str, str]]:
    """`since` より後の起動の回数（起動の種類と Skill の名前ごと）。会話の再開で別のファイルへ写された同じ起動は 1 回と数える。"""
    first = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    calls: dict[str, tuple[str, str]] = {}
    for path in files:
        if path.stat().st_mtime < since.timestamp():
            continue
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if '"Skill"' not in line and "<command-name>/ndf:" not in line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:  # 動いている会話の、書きかけの行
                    continue
                if record.get("type") in ("assistant", "user") and record["timestamp"] >= first:
                    calls |= {key: (kind, name) for key, kind, name in record_calls(record)}
    return Counter(calls.values())


def count_reads(since: datetime) -> Counter[str]:
    """`since` より後に、`ndf run` の AI が Skill の文書を直接読んだ呼び出しの回数（Skill の名前ごと）。記録がまだ無ければ空。"""
    table = json.loads((ROOT / "plugins/ndf/contracts/domains/ndf-files.json").read_text(encoding="utf-8"))
    path = identity.load().state_dir / next(row["path"] for row in table["rows"] if row["id"] == "skill-reads")
    reads: Counter[str] = Counter()
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else ():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:  # 書きかけの行
            continue
        if datetime.fromisoformat(row["at"]) >= since:
            reads.update(row["skills"])
    return reads


def main() -> int:
    days = int(os.environ.get("NDF_USAGE_DAYS") or DEFAULT_DAYS)
    # 数えられなかった回に、前の回の数が材料に載らないようにする
    UNUSED_FILE.unlink(missing_ok=True)
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    files = sorted((config / "projects").resolve().rglob("*.jsonl"))
    if not files:
        print("会話の記録が無いので数えない", file=sys.stderr)
        return 1
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    counts, reads = count_calls(files, since), count_reads(since)
    skills = runtime_skills(ROOT / "plugins/ndf", ["claude"])["claude"]
    total = {name: counts[AUTO, name] + counts[EXPLICIT, name] + reads[name] for name in skills}
    unused = [name for name in skills if not total[name]]
    found = {"counted_at": now.isoformat(timespec="seconds"), "unused": len(unused), "total": len(skills), "days": days, "names": unused}
    UNUSED_FILE.parent.mkdir(parents=True, exist_ok=True)
    UNUSED_FILE.write_text(json.dumps(found, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"直近 {days} 日に Skill が使われた回数。文書は、ndf run の AI が Skill の文書を直接読んだ呼び出しの数")
    print("| Skill | 計 | 自動 | 明示 | 文書 |\n| --- | ---: | ---: | ---: | ---: |")
    for name in sorted(skills, key=lambda n: -total[n]):
        print(f"| {name} | {total[name]} | {counts[AUTO, name]} | {counts[EXPLICIT, name]} | {reads[name]} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
