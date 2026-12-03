"""`ndf ci merge` がマージの直前に判定し直す仕組み（`Rejudge`）と、承認の要否を決める判定（`verdict_of`・`judge_outside`・`approval`）。

承認の対象への証跡の判定、初めに工程の外と見分けて承認を省いた PR の判定し直し（#5133）、設定が変わったときの判定し直しをここが持つ。
`ndf.ci_cli` は引数と出力を持ち、この判定を `GitHub.merge` の直前の確かめ（`MergeExpect.rejudge`）へ渡す。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple, Optional

from ndf import ci_plan, ci_queue
from ndf.adapters import github as github_mod
from ndf.adapters import github_merge
from ndf.adapters.github import GitHub, MergeOutcome, Pull
from ndf.contracts import limits
from ndf.core import branch_strategy, merge_approval, production_merge, release_config
from ndf.core.production_merge import Verdict
from ndf.domains.release import process_pulls

# 判定に読むマージ先の設定のファイル（PR のベースリポジトリのマージ先のブランチ）
PROJECT_FILE = production_merge.PROJECT_FILE
# 直前の確かめで判定をやり直した結果が承認待ちになったことを `GitHub.merge` から受ける種類
REJUDGED = "production_gate"


def verdict_of(hub: GitHub, base: str, text: Optional[str], repo: str) -> Verdict:
    """マージ先の設定の本文の判定。読めない・別のリポジトリから読んだなら `UNKNOWN`。"""
    return production_merge.judge_project_text(text, base, source_repo=repo, repo=hub.repo)


def approval(
    hub: GitHub, target: merge_approval.MergeTarget, seen: Optional[list[github_mod.Authored]] = None
) -> Optional[merge_approval.MergeRow]:
    """今の承認の対象への有効な承認の証跡（決定 7 の「証跡の判定」）。無ければ None。`seen` があれば、読んだコメントの一覧を使う。

    `release-steps answer` が作った写しは、同じ一覧の SSOT と提示から元の回答を判定してから数える（#4795 の I1）。"""
    viewer = hub.viewer()
    if viewer.account_id <= 0:
        raise merge_approval.TrailError(merge_approval.NO_LOGIN)
    comments = seen if seen is not None else hub.comments(target.number)
    rows = merge_approval.counted_rows(comments, viewer)
    return merge_approval.merge_judgment(rows, target, merge_approval.origin_states(comments, viewer, target, hub.trusts))


class Held(NamedTuple):
    """`Rejudge` がマージの直前に照らす、初めの判定で読んだ値。`text` はマージ先の設定の本文、`approved_config` と
    `bound` は提示に結び付いたマージ（#4795）の `--approved-config` と照らす今の値。

    `outside` は初めの判定で承認を省いたか（`outside`。#5133）、`versions` はそのとき確かめた設定のバージョン（履歴を読めなければ None）、
    `confirmed` は初めの判定で承認の証跡を確かめたか。`outside` が偽の PR には、証跡を確かめた PR と、初めの判定が
    `unknown`・`manual`・`not_production` で証跡を探さなかった PR があるので、`confirmed` で分ける。"""

    text: Optional[str] = None
    approved_config: Optional[str] = None
    bound: Optional[merge_approval.BoundNow] = None
    outside: bool = False
    versions: Optional[release_config.Versions] = None
    confirmed: bool = False


def judge_outside(hub: GitHub, pull: Pull, now: github_merge.FileAt) -> tuple[bool, Optional[release_config.Versions]]:
    """PR が工程の PR と決まらないか（承認を省くか。第 1 要素）と、確かめた設定のバージョン（第 2 要素）。呼び手は展開し、承認の要否には第 1 要素だけを使う。

    今の設定だけで head が工程の名前に合えば、履歴を読まずに工程の PR とする。合わないときだけ PR を開いてからの履歴を読み、
    読めずに決められなければ承認を求めない（#5133 の決定 5）。"""
    found: list[Optional[release_config.Versions]] = []

    def history() -> Optional[list[Optional[str]]]:
        found.append(release_config.config_versions(hub, pull.base_ref, pull.created_at, now.tip))
        return found[0].texts if found[0] is not None else None

    kind = process_pulls.judge(pull.head_ref, now.text, history)
    return kind is not process_pulls.Kind.PROCESS, found[0] if found else None


class Rejudge:
    """`GitHub.merge` の直前の確かめで、読み直したプロジェクトのファイルから本番チャネルを判定し直す関数（`MergeExpect.rejudge`）。

    判定し直してマージへ進むときは、判定し直した値を `verdict` に採り、成功の結果へ引き継ぐ（だれの承認でどの経路のマージを
    したかを結果に残す）。承認が要れば今の承認の対象への証跡の担い手を `approved_by` に採り、要らなければ空にする。
    判定し直さなかったとき（設定の oid が同じ）は初めの判定と担い手のまま。

    提示に結び付いたマージ（`held` の `approved_config` と `bound`。#4795）では、判定し直す前に照らす。設定の本文が初めの判定の本文 `held.text` と
    違えば（oid が `--approved-config` と違う）、承認が要らない判定に変わっていても `approval_stale` で止まる。`bound` があれば
    コメントの一覧を読み直し、`--approval` が今も有効な最新の承認かを確かめる（CI を待つ間に記録された却下で止まる）。

    初めの判定で承認を省いた PR（`held.outside`。#5133）は、送信の直前に設定の blob が同じでも判定し直す。履歴は確かめの照会の前に
    `before_verify` が読み、本文は確かめの照会に並べて読む。工程の PR に変わっていれば、証跡は探さずに `TARGET_MOVED` で止まる。
    """

    def __init__(
        self,
        hub: GitHub,
        pull: Pull,
        target: merge_approval.MergeTarget,
        verdict: Verdict,
        approved_by: Optional[str],
        held: Held = Held(),
    ) -> None:
        self._hub, self._pull, self._target = hub, pull, target
        self.verdict, self.approved_by = verdict, approved_by
        self.held = held
        # `before_verify` が読んだ履歴の差分・確かめの照会に並べるコミット・並べきれずに先に読んだ古い側の本文（同じ送信では読み直さない）
        self._since: Optional[release_config.Since] = None
        self._read: Optional[tuple[str, ...]] = None
        self._older: list[Optional[str]] = []

    def before_verify(self) -> tuple[str, ...]:
        """承認を省いた送信でだけ、確かめの照会より前に履歴の差分（`versions_since`）を読み、確かめの照会に並べて本文を読むコミットを返す。

        並べるのは `github.graphql-batch` 件まで（新しい側）で、古い側の本文は先に `files_at` で読んで保持する。2 回目の呼び出しは保持した値を返す。"""
        if not self.held.outside:
            return ()
        if self._read is not None:
            return self._read
        versions = self.held.versions
        pull = self._pull
        self._since = release_config.versions_since(self._hub, pull.base_ref, pull.created_at, versions) if versions is not None else None
        commits = self._since.commits if self._since is not None else []
        size = int(limits.value("github.graphql-batch", "count"))
        older, recent = commits[: max(len(commits) - size, 0)], commits[max(len(commits) - size, 0) :]
        self._older = self._hub.files_at(older, PROJECT_FILE)[0] if older else []
        self._read = tuple(recent)
        return self._read

    def _moved(self, detail: str) -> MergeOutcome:
        return MergeOutcome(False, github_merge.TARGET_MOVED, f"#{self._pull.number} {detail}", self._pull.head_sha)

    def _now_outside(self, now: github_merge.FileAt, extra: Sequence[Optional[str]]) -> Optional[MergeOutcome]:
        """承認を省いた PR を、読み直した設定 `now` と履歴で見分け直す。工程の PR に変わっていれば（履歴を読めなくても、今の設定だけで
        工程の名前に合えば）止まる結果。履歴を読んだ後にマージ先が更新されていても止まる。承認を省いてよければ None。"""
        since = self._since
        if since is not None and since.tip != now.tip:
            return self._moved("のマージ先が履歴を読んだ後に更新された（判定からやり直す）")
        texts = [*since.texts, *self._older, *extra] if since is not None else None
        kind = process_pulls.judge(self._pull.head_ref, now.text, lambda: texts)
        if kind is process_pulls.Kind.PROCESS:
            return self._moved("は送信の直前の判定で承認が要ると分かった（判定からやり直す）")
        return None

    def __call__(self, now: github_merge.FileAt, extra: Sequence[Optional[str]] = ()) -> Optional[MergeOutcome]:
        text = now.text
        if self.held.approved_config is not None and text != self.held.text:
            detail = (
                f"#{self._pull.number} のマージ先の設定がマージの直前に承認したバージョン {self.held.approved_config[:12]} から変わった"
            )
            return MergeOutcome(False, merge_approval.STALE_KIND, f"{detail}（{ci_queue.REMAKE}）", self._pull.head_sha)
        seen: Optional[list[github_mod.Authored]] = None
        if self.held.bound is not None:
            seen = self._hub.comments(self._pull.number)
            void = ci_plan.bound_void_detail(self._hub, self._pull, self.held.bound, seen)
            if void is not None:
                return MergeOutcome(False, merge_approval.STALE_KIND, void, self._pull.head_sha)
        again = verdict_of(self._hub, self._pull.base_ref, text, self._hub.repo)
        if not production_merge.needs_approval(again):
            # 承認の要らない経路でマージするので、初めの判定で読んだ担い手を結果に残さない
            self.verdict, self.approved_by = again, None
            return None
        if self.held.outside:
            stop = self._now_outside(now, extra)
            if stop is None:
                self.verdict, self.approved_by = again, None
            return stop
        if not self.held.confirmed:
            # 初めの判定が `unknown`・`manual`・`not_production` で証跡を探さず、工程の PR かも見分けていない。判定からやり直す
            return self._moved("は送信の直前の判定で承認が要ると分かった（判定からやり直す）")
        try:
            row = approval(self._hub, self._target, seen)
        except merge_approval.TrailError as exc:
            # 初めの判定と同じく、token の利用者を読めなければ precondition（approval_stale にしない）。
            # キューにある PR は、`GitHub.merge` が確かめの応答の最新のキューの状態で外す
            return MergeOutcome(False, branch_strategy.PRECONDITION, str(exc), self._pull.head_sha)
        if row is not None:
            self.verdict, self.approved_by = again, row.by
            return None
        return MergeOutcome(False, REJUDGED, again.value, self._pull.head_sha)
