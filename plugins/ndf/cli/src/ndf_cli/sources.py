"""設定のファイルを読む（#5214）。読むだけで書かず、読めない・形が違うときは判定の側が扱える値で返す。"""

from __future__ import annotations

import base64
import binascii
import json
import plistlib
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any


class _Absent:
    """ファイルが無いこと（読めないこととは区別する）。"""


ABSENT = _Absent()


def json_dict(path: Path) -> dict[str, Any] | None:
    """JSON のオブジェクトを読む。読めない・形が違うときは None（無いファイルも None）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load(path: Path, parse: Callable[[bytes], Any]) -> dict[str, Any] | None | _Absent:
    """ファイルを開いて辞書に読む。無ければ `ABSENT`、あるのに開けない（権限が無いなど）・形が違えば None。

    `Path.exists()` は権限の誤りでも偽を返すので使わず、開いたときの例外で不在と読めないことを分ける。
    """
    try:
        data = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return ABSENT
    except OSError:
        return None
    try:
        loaded = parse(data)
    except (ValueError, UnicodeDecodeError, plistlib.InvalidFileException):
        return None
    return loaded if isinstance(loaded, dict) else None


def parse_json(data: bytes) -> Any:
    return json.loads(data.decode("utf-8"))


def parse_toml(data: bytes) -> Any:
    return tomllib.loads(data.decode("utf-8"))


def toml_dict(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (OSError, ValueError):
        return None


def toml_text(text: Any) -> dict[str, Any] | None:
    """MDM が base64 で渡す TOML を読む。読めない・形が違うときは None。"""
    if not isinstance(text, str):
        return None
    try:
        return tomllib.loads(base64.b64decode(text.strip(), validate=True).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
