"""選んだモデルと effort で `claude -p` を起動する部品（#2944）。

値を選ぶ処理（`ndf.adapters.model_choice`）は、この層より後の子の部品なので読まない。一番上のエントリポイントが
`set_launch_chooser` で差し込み（`claude.set_launch_recorder` と同じ形）、差し込まれていなければ値を選ばずに起動する
（エントリポイントを通らない呼び出しとテスト）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf import identity
from ndf.adapters import claude


class LaunchChooser(Protocol):
    """起動の値を選ぶ処理（`ndf.adapters.model_choice` が満たす）。値（Choice）は `model`・`effort`・
    `cli_args()`・`env_changes()`・`row_fields()` を持つ。"""

    def launch_choice(self, layer: str, name: str, runtime: str = "claude", *, cwd: Path, **request: Any) -> Any: ...


# 差し込まれた値を選ぶ処理。None なら値を選ばない
launch_chooser: Optional[LaunchChooser] = None


def set_launch_chooser(chooser: Optional[LaunchChooser]) -> None:
    """値を選ぶ処理を差し込む（一番上のエントリポイントが起動時に 1 回呼ぶ）。"""
    global launch_chooser
    launch_chooser = chooser


def pick_values(layer: str, name: str, *, cwd: Path, **request: Any) -> Optional[Any]:
    """差し込まれた処理で値を選ぶ。差し込みが無ければ None。値や設定の誤りは処理の `InternalError`（precondition）をそのまま送る。"""
    return None if launch_chooser is None else launch_chooser.launch_choice(layer, name, cwd=cwd, **request)


@dataclass
class ChoiceRun:
    """選んだ値で `claude -p` を起動するリクエスト 1 件。`choice` は選んだ値（差し込みが無ければ None で、値を付けない）。

    `request_id` はリクエストごとの一意な値、`request_try` はそのリクエストの中の何番目の起動か（最初が 1）。
    """

    choice: Optional[Any]
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    request_try: int = 1

    @property
    def model(self) -> Optional[str]:
        return None if self.choice is None else self.choice.model

    @property
    def effort(self) -> Optional[str]:
        return None if self.choice is None else self.choice.effort

    def cli_args(self) -> list[str]:
        """選んだ値の引数（`--model`・`--effort`）。値を選ばなかった起動は足さない。"""
        return [] if self.choice is None else list(self.choice.cli_args())

    def env_changes(self) -> dict[str, Optional[str]]:
        """子の環境の変更（None の名前は外す）。"""
        return {} if self.choice is None else self.choice.env_changes()

    def conversation_env(self) -> dict[str, Optional[str]]:
        """再開する会話の起動の子の環境。値を選んだ起動は effort の変数を最初の起動の扱いに固定する（引き継いだなら最初の値、ほかは外す）。"""
        return {} if self.choice is None else {identity.env_name("claude-effort-level"): None, **self.env_changes()}

    def meta(self, name: str) -> dict[str, Any]:
        """使用量ログの行の工程の欄（`claude.launch_meta`。`name` は工程の名前）と、選んだ値の欄（値の無い欄は省く）。"""
        values = {} if self.choice is None else self.choice.row_fields()
        return {**claude.launch_meta(name), **values, "request_id": self.request_id, "request_try": self.request_try}

    def next_try(self, log: claude.LaunchLog) -> None:
        """同じ会話を再開する前に、リクエストの中の番号（`request_try`）を 1 つ進め、行の書き手の欄にも反映する。"""
        self.request_try += 1
        log.meta["request_try"] = self.request_try
