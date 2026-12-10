"""cross-refactoring の 1 回の実行の設定・外との接続・終わり・実行中の状態の型（`drive` から分けた。#4634）。

`drive` を import しない（`drive` がこのモジュールを読み、同じ名前で外へ出す）。
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import agents, git, github, publish
from ndf.domains.crossrefactor import budget_decide, final_gate, launch, local_gate, store, workspace


class DriveStopped(Exception):
    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True)
class RunConfig:
    """1 回の実行の引数。`args` は結果を変える引数の並び（完了の記録と比べる）。"""

    repo: Path
    pr: int
    branch: str
    base: str
    scope: tuple[str, ...]
    required: tuple[str, ...]
    tests: tuple[str, ...] = ()
    symbols: tuple[str, ...] = ()
    participants: tuple[str, ...] = ()
    max_fix: int = 2
    budget_minutes: Optional[int] = None
    safety_net_minutes: Optional[float] = None
    candidates: str = ""
    # 手元の経路（#4566）と、合わせる先の SHA を書き出すファイル（結果を変えないので args に入れない）
    local_test: bool = False
    pushed_out: Optional[Path] = None

    def args(self) -> list[str]:
        """結果を変える引数の並び。安全網の上限は入れない（大きくして打ち直すと、止まった所から続ける）。

        候補はファイルのパスでなく中身の SHA-256 で載せる（パスはプランごとに変わる）。候補が無ければ並びは前のバージョンと同じ。
        """
        planned = ["--candidates-sha256", hashlib.sha256(self.candidates.encode("utf-8")).hexdigest()] if self.candidates else []
        gate = ["--local-test"] if self.local_test else ["--required", *self.required, "--ci-test", *self.tests]
        return [
            self.base, *self.scope, *gate, "--symbols", *self.symbols,
            "--participants", *self.participants, "--max-fix", str(self.max_fix), "--budget-minutes", str(self.budget),
            *planned,
        ]  # fmt: skip

    @property
    def budget(self) -> int:
        return self.budget_minutes if self.budget_minutes is not None else budget_decide.default_minutes()


@dataclass
class Ports:
    """外との接続（テストで差し替える）。"""

    launcher: launch.Launcher = agents.run_agent
    hub: Optional[Callable[[git.Git], github.GitHub]] = None
    sleep: Callable[[float], None] = time.sleep
    comment: Optional[Callable[[git.Git, int, str], str]] = None
    clock: Callable[[], float] = time.monotonic
    ci: final_gate.CiPort = field(default_factory=final_gate.CiPort)
    # 手元の最終ゲートのテストの起動と時計（#4566）
    tests: local_gate.Exec = field(default_factory=local_gate.Exec)

    def github(self, work: git.Git) -> github.GitHub:
        """作業場所の origin の GitHub。"""
        return self.hub(work) if self.hub is not None else github.GitHub(work.remote_repo(), github.client())

    def post(self, work: git.Git, pr: int, body: str) -> str:
        """PR へコメントを書き、その URL を返す（書く操作は `publish.Publisher` を通す）。"""
        if self.comment is not None:
            return self.comment(work, pr, body)
        return publish.Publisher(self.github(work)).comment(pr, body).url


@dataclass(frozen=True)
class Finish:
    """実行の終わり。`kind` は `ok` か停止理由の種類。"""

    kind: str
    detail: str
    items: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def as_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "detail": self.detail, "items": self.items, "metrics": self.metrics}

    @classmethod
    def from_json(cls, data: Mapping[str, Any], notes: Sequence[str] = ()) -> Finish:
        return cls(str(data["kind"]), str(data["detail"]), list(data["items"]), dict(data["metrics"]), tuple(notes))


@dataclass
class _Run:
    cfg: RunConfig
    ports: Ports
    ws: workspace.Workspace
    state: dict[str, Any]
    path: Path
    # 起動の始めに取得した、MVV を読むブランチとその先頭のコミット
    base_branch: str
    base_tip: str
    # 差分の起点のコミット（`--base` がブランチなら `base_tip`、コミットならそのコミット）
    diff_base: str
    # 提案と計画の担当へ渡す、プロジェクト MVV を読ませる文（承認済みの MVV が無ければ空）
    mvv: str = ""
    # 起動の始めに取得した PR の先頭のコミット
    pr_head: str = ""
    # 最終ゲートの記録がある状態から始めた（担当すべての確かめを飛ばし、修正担当だけを必要になった時点で確かめる。#5335）
    resumed_final: bool = False

    @property
    def work(self) -> git.Git:
        return git.Git(self.ws.work)

    def state_get(self, key: str, default: Any) -> Any:
        """状態の `key` の値。無ければ `default`。"""
        return self.state[key] if key in self.state else default

    def save(self) -> None:
        store.save(self.path, self.state)

    def dirs(self) -> launch.Dirs:
        return launch.Dirs(self.ws.read_root, self.ws.work, self.ws.logs)
