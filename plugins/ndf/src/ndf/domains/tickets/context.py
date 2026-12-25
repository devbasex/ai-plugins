"""Redmine のチケットの読み書き（#5418）の文脈 `TicketsContext` と、それを作る `context_of`。

状態ディレクトリ・設定・メインディレクトリをまとめる。`read.py`・`write.py` と、パッケージの `__init__.py` が読む。ここでは git を起動しない。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ndf.adapters.redmine import Runner
from ndf.core import places, tracker
from ndf.domains.tickets import ticket_filter


@dataclass(frozen=True)
class TicketsContext:
    """チケットの読み書きに要る値。

    - `main`: メインディレクトリ
    - `cfg`: `issues.redmine` の設定と環境変数 `REDMINE_SERVER`
    - `state`: `tickets/<所有者>/<リポジトリ>/`（書き込みの記録・下書き・コピーを置く。リポジトリの外）
    - `runner`: テストが渡す redmine-cli の偽物（実際のサーバーへは接続しない）
    - `filter`: このリポジトリの対象にするチケットの抽出条件（#7178）。無ければ設定のプロジェクトのすべてが対象
    """

    main: Path
    cfg: tracker.RedmineConfig
    state: Path
    runner: Optional[Runner] = None
    filter: Optional[ticket_filter.TicketFilter] = None

    @property
    def endpoint_id(self) -> Optional[str]:
        """接続先の識別子（`REDMINE_SERVER` も設定の `url` も無ければ `None`）。コピーと書き込みの記録を接続先ごとに分ける。"""
        return None if self.cfg.endpoint is None else tracker.endpoint_of(tracker.endpoint_key(self.cfg.endpoint))


def tickets_state_dir(main: Path) -> Path:
    """`tickets/<所有者>/<リポジトリ>/`。GitHub のリモートが無ければ、リポジトリの識別のハッシュを 1 要素にする。"""
    base = places.file_path("tickets-root", main)
    repo, github = places.repo_ids(main)
    if github is not None:
        owner, _, name = github.partition("/")
        return base / owner / name
    return base / "_" / tracker.endpoint_of(repo)


def context_of(
    main: Path,
    env: Optional[Mapping[str, str]] = None,
    state: Optional[Path] = None,
    runner: Optional[Runner] = None,
) -> TicketsContext:
    """文脈を作る。設定の誤り（抽出条件の形も）は `ConfigError`。`env` を省けば `os.environ`、`state` を省けば保存先の表から求める。"""
    env = os.environ if env is None else env
    cfg = tracker.redmine_config(main, env)
    rule = next((ticket_filter.read_filter(raw, tracker.FILTER_KEY) for raw in tracker.written_filter(main)), None)
    return TicketsContext(main=main, cfg=cfg, state=tickets_state_dir(main) if state is None else state, runner=runner, filter=rule)
