"""Issue の文書の移行と片付けを、progress から呼ぶための口の型（`ndf.progress.command` の行数の上限のため分けた。#5300）。

progress は上の層の domains を読めないので、一番上のエントリポイントが `command.set_issue_docs` で実装を差し込む。
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.adapters.git import Git
from ndf.progress import store


class MigrationDrive(Protocol):
    """移行の計画を見る 1 回の駆動（`run.Drive` が満たす）。`st` と `machine_id` は計画の承認の読み出しと返すコマンドの `--machine` に、
    `scans` は作業場所ごとに読んだ計画（1 回の駆動で 1 回だけ読む）に、`warnings` は結果に載せる警告に使う。"""

    st: store.Store
    machine_id: str
    cwd: Path
    scans: dict[Path, Any]
    warnings: list[str]


class IssueDocs(Protocol):
    """Issue の文書の移行と片付け（`ndf.domains.records.issues_entry` が満たす。#5300 の決定 3・5）。progress は上の層の domains を
    読めないので、一番上のエントリポイントが `set_issue_docs` で差し込む。差し込まれていなければ移行も片付けもしない。"""

    def drive_entry(self, st: store.Store, cwd: Path, warnings: list[str]) -> bool: ...
    def migration_move(self, tool: str, context: Mapping[str, Any], action: str, drive: MigrationDrive) -> Optional[dict[str, Any]]: ...
    def with_purge(
        self, out: dict[str, Any], st: store.Store, cwd: Path, machine_id: str, warnings: list[str], *, launched: bool = False
    ) -> dict[str, Any]: ...
    def unsent_migration(self, git: Git, root: Path, tip: str) -> bool: ...
    def collecting(self) -> contextlib.AbstractContextManager[Callable[[], None]]: ...
    def migration_pairs(self, root: Path) -> tuple[tuple[str, str], ...]: ...
    def relink(
        self, docs: Mapping[str, str], pairs: Sequence[tuple[str, str]], existing: Iterable[str], pointed: Optional[dict[str, set[str]]]
    ) -> dict[str, str]: ...
    def migration_commits(self, git: Git, root: Path, tip: str, head: str) -> tuple[list[str], list[str]]: ...
    def raw_blobs(self, git: Git, bodies: Sequence[bytes]) -> list[str]: ...
    def link_targets(self, base: str, text: str) -> set[str]: ...
