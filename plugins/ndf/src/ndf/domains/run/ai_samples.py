"""AI の呼び出しの実例: 回答の形ごとに、直近の数回の入力と回答を残す（#7275）。

会話の記録は、続けない会話では残さないか、終わるとすぐ消す（`ai`）ので、後から呼び出しの中身を見られない。健全さの見張りの `token-use` が、
消費の大きい先の呼び出しをスクリプトへ置き換えられるかを AI に見立てさせるときに読む。

`ndf run` の記録の保存先の `ai-samples/<回答の形>/` に 1 回 1 ファイルで置き、新しい `count` 件だけを残す。秘密を伏せ、長いものは途中を省き、
所有者だけが読めるファイルにする。コードと文書を書く工程の回答の形は、見立ての対象にならないので残さない。
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

from ndf.adapters import private_rows
from ndf.adapters.run_log import redact_output
from ndf.contracts import limits
from ndf.core import places

FOLDER = "ai-samples"
POLICY = "run.ai-samples"
# 残す入力と回答の、それぞれの文字数の上限
CHARS = 6000
# コードと文書を書く工程の回答の形
WRITING = "workflow/run/answer.schema.json"


class Sample(NamedTuple):
    """呼び出し 1 回の入力と回答。"""

    asked: str
    answered: str


def clipped(text: str) -> str:
    """秘密を伏せ、長ければ途中を省いた文。"""
    text, most = redact_output(text), CHARS
    half = most // 2
    return text if len(text) <= most else f"{text[:half]}\n…（途中の {len(text) - 2 * half} 文字を省いた）…\n{text[-half:]}"


def _sample_folder(cwd: Path, schema: str) -> Path:
    return places.resolve("ndf-run", cwd) / FOLDER / schema.replace("/", "-")


def keep_sample(cwd: Path, schema: str, prompt: str, answer: Mapping[str, Any]) -> None:
    """回答の形 `schema` の呼び出し 1 回を残し、古いものを消す。残せなくても呼び出しは成功のままにする。"""
    if schema == WRITING:
        return
    try:
        folder = _sample_folder(cwd, schema)
        row = {"asked": clipped(prompt), "answered": clipped(json.dumps(answer, ensure_ascii=False))}
        private_rows.write_row(folder / f"{time.time_ns()}.jsonl", row)
        for old in sorted(folder.glob("*.jsonl"))[: -int(limits.value(POLICY, "count"))]:
            old.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001 ファイル: git の外の作業場所・書けない保存先でも、AI の回答は返す
        print(f"AI の呼び出しの実例を残せない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def kept_samples(main: Path, schema: str) -> list[Sample]:
    """回答の形 `schema` の、残した呼び出し（新しい順）。"""
    files = sorted(_sample_folder(main, schema).glob("*.jsonl"), reverse=True)
    return [Sample(row["asked"], row["answered"]) for path in files for row in private_rows.whole_rows(path)]
