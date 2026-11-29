"""承認の対象（PR とマージ先の設定）を読む（`ndf.progress.gate` の部品。#4520）。

1 回の呼び出しの中では、対象の PR とマージ先の設定を 1 回だけ読む。工程のステップを流した後は、ステップが PR へ
push しうるので `forget` で捨てて読み直す。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import GitError
from ndf.adapters.github import GitHub, GitHubError
from ndf.core import production_merge
from ndf.progress import model
from ndf.progress.gate.asking import DESIGN_GATE, Question, Target, text_sha256


class Reading(NamedTuple):
    """読んだ対象と、PR がマージ済みか。承認資料のハッシュは持たない（呼び手が保存したファイルから足す）。

    `head_ref` と `cross_repository` は head のブランチと、それがフォークにあるか（`ndf progress question --pr` の確かめ）。"""

    target: Target
    merged: bool
    head_ref: Optional[str] = None
    cross_repository: bool = False


class TargetReader:
    """`hub` は GitHub を返す口（`answering.shared_hub`。`<所有者>/<リポジトリ>` を渡せばそのリポジトリの GitHub）。読んだ PR と
    マージ先の設定は `forget` まで使い回す。"""

    def __init__(self, hub: Callable[..., GitHub]) -> None:
        self._hub = hub
        self._pulls: dict[tuple[Optional[str], int], Any] = {}
        self._configs: dict[str, Any] = {}

    def forget(self) -> None:
        self._pulls.clear()
        self._configs.clear()

    def _hub_of(self, repo: Optional[str]) -> GitHub:
        """リポジトリ `repo` の GitHub（None は作業場所のリポジトリ）。"""
        return self._hub() if repo is None else self._hub(repo)

    def pull(self, number: int, repo: Optional[str] = None) -> Any:
        """リポジトリ `repo`（None は作業場所）の PR（読んであれば同じ応答を使う）。読めなければ GitHub の例外をそのまま上げる。"""
        if (repo, number) not in self._pulls:
            self._pulls[(repo, number)] = self._hub_of(repo).pull(number)
        return self._pulls[(repo, number)]

    def config(self, branch: str) -> Any:
        """ブランチ `branch` の `.ndf/project.json`（読んであれば同じ応答を使う）。読めなければ GitHub の例外をそのまま上げる。"""
        if branch not in self._configs:
            self._configs[branch] = self._hub().branch_file(branch, production_merge.PROJECT_FILE)
        return self._configs[branch]

    def read(self, q: Question, *, config: bool = True) -> Reading:
        """質問の対象。`config` が偽ならマージ先の設定を読まず、head・本文・題だけを返す（設計承認ゲートはマージ先も返す）。
        読めなければ `model.Refused`。PR は質問の `pr_repo`（無ければ作業場所）のリポジトリから読む。"""
        if q.pr is None:
            return Reading(Target(), False)
        found = None
        try:
            hub = self._hub_of(q.pr_repo)
            pull = self.pull(q.pr, q.pr_repo)
            if config:
                found = self._branch_config(hub, q.pr_repo, pull.base_ref)
        except (GitHubError, GitError) as exc:
            raise model.Refused(f"PR #{q.pr} の head を読めない（マージ先も読めない）ので、回答と対象を照らせない: {exc}") from None
        seen = Target(pull.head_sha, body=text_sha256(pull.body), title=text_sha256(pull.title))
        if found is None:
            if q.gate == DESIGN_GATE:
                # マージ先は同じ 1 回の取得で分かる（承認の記録と比べるのに使う。#3702）。リポジトリ名の表記はレビューの記録に
                # そろえる（承認の記録とは文字で照らす）
                seen = replace(seen, repo=q.pr_repo or hub.repo, pr=pull.number, base=pull.base_ref)
            return Reading(seen, pull.merged, pull.head_ref, pull.cross_repository)
        verdict = production_merge.judge_project_text(found.text, pull.base_ref, source_repo=found.repo, repo=hub.repo)
        production = production_merge.reaches_production(verdict)
        bound = Target(seen.head, None, q.pr_repo or hub.repo, pull.number, pull.base_ref, production, body=seen.body, title=seen.title)
        return Reading(bound, pull.merged, pull.head_ref, pull.cross_repository)

    def _branch_config(self, hub: GitHub, repo: Optional[str], branch: str) -> Any:
        """PR のリポジトリ `repo` のブランチ `branch` の設定。作業場所のリポジトリなら `config` と同じく使い回す。"""
        return self.config(branch) if repo is None else hub.branch_file(branch, production_merge.PROJECT_FILE)
