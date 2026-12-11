"""`ndf ci merge` がマージの直前に判定し直す仕組み（`Rejudge`）と、承認の要否を決める判定（`verdict_of`・`judge_outside`・`approval`）。

承認の対象への証跡の判定、初めに工程の外と見分けて承認を省いた PR の判定し直し（#5133）、設定が変わったときの判定し直しをここが持つ。
`ndf.ci_cli` は引数と出力を持ち、この判定を `GitHub.merge` の直前の確かめ（`MergeExpect.rejudge`）へ渡す。
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import NamedTuple, Optional

from ndf import ci_queue_check
from ndf.adapters import github as github_mod
from ndf.adapters import github_merge
from ndf.adapters.github import GitHub, GitHubError, MergeOutcome, Pull
from ndf.core import branch_strategy, merge_approval, production_merge, release_config
from ndf.core.production_merge import Verdict
from ndf.domains.release import process_pulls

# 判定に読むマージ先の設定のファイル（PR のベースリポジトリのマージ先のブランチ）
PROJECT_FILE = production_merge.PROJECT_FILE
# 直前の確かめで判定をやり直した結果が承認待ちになったことを `GitHub.merge` から受ける種類
REJUDGED = "production_gate"
# 送信の直前の判定で承認が要ると分かったときの `TARGET_MOVED` の文面（PR 番号の後ろに続ける）
NEEDS_APPROVAL_NOW = "は送信の直前の判定で承認が要ると分かった（判定からやり直す）"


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


def bound_void_detail(hub: GitHub, pull: Pull, bound: merge_approval.BoundNow, seen: list[github_mod.Authored]) -> Optional[str]:
    """`bound` の承認した回答が今の有効な回答でなければ、停止理由の文面（再開の手順を添える）。有効なら None。"""
    void = merge_approval.bound_void(seen, hub.viewer(), hub.trusts, bound)
    return merge_approval.void_detail(pull.number, bound.approval, void) if void is not None else None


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

    @property
    def always_rejudge(self) -> bool:
        """マージ先の設定が初めの判定と同じでも、送信の直前に照らし直すか。提示に結び付いたマージ（`bound`）は承認が今も有効かを、
        承認を省いた PR（`outside`）は工程の PR に変わっていないかを確かめる。"""
        return self.bound is not None or self.outside


def judge_outside(hub: GitHub, pull: Pull, now: github_merge.FileAt) -> tuple[bool, Optional[release_config.Versions]]:
    """PR が工程の PR と決まらないか（承認を省くか。第 1 要素）と、確かめた設定のバージョン（第 2 要素）。呼び手は展開し、承認の要否には第 1 要素だけを使う。

    今の設定だけで head が工程の名前に合えば、履歴を読まずに工程の PR とする。合わないときだけ PR を開いてからの履歴を読み、
    読めずに決められなければ承認を求めない（#5133 の決定 5）。"""
    found: Optional[release_config.Versions] = None

    def history() -> Optional[list[Optional[str]]]:
        nonlocal found
        # マージ先の HEAD のコミットの本文は `now` で読み済みなので、履歴の照会では選び直さない
        known = {now.tip: now.text} if now.tip is not None else release_config.NOTHING_KNOWN
        found = release_config.config_versions(hub, pull.base_ref, pull.created_at, now.tip, known)
        return found.texts if found is not None else None

    kind = process_pulls.judge(pull.head_ref, now.text, history)
    return kind is not process_pulls.Kind.PROCESS, found


@dataclass
class _Judged:
    """`Rejudge` の判定の値。`Rejudge.reading` の写しと元が同じ 1 つを共有する。"""

    verdict: Verdict
    approved_by: Optional[str]


class Rejudge:
    """`GitHub.merge` の直前の確かめで、読み直したプロジェクトのファイルから本番チャネルを判定し直す関数（`MergeExpect.rejudge`）。

    判定し直してマージへ進むときは、判定し直した値を `verdict` に採り、成功の結果へ引き継ぐ（だれの承認でどの経路のマージを
    したかを結果に残す）。承認が要れば今の承認の対象への証跡の担い手を `approved_by` に採る。要らなくなったときは、初めに確かめた
    証跡の担い手を残す（だれの承認で進めたかを結果から追える。承認を省いた PR は担い手が無い）。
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
        self._judged = _Judged(verdict, approved_by)
        self.held = held
        # `before_verify` が読んだ履歴の差分・確かめの照会に並べるコミット・並べきれずに先に読んだ古い側の本文（同じ送信では読み直さない）
        self._since: Optional[release_config.Since] = None
        self._read: Optional[tuple[str, ...]] = None
        self._older: list[Optional[str]] = []
        # 提示に結び付いたマージで `__call__` が読んだコメントの一覧（キューの項目を残すかの確かめで読み直さない）
        self._seen: Optional[list[github_mod.Authored]] = None

    @property
    def verdict(self) -> Verdict:
        return self._judged.verdict

    @property
    def approved_by(self) -> Optional[str]:
        return self._judged.approved_by

    def reading(self, reader: GitHub) -> "Rejudge":
        """読み取りに使う接続だけを `reader` に差し替えた写し。書き込みの順番の中の承認の再検査を、送り直さない接続で読む（#4990）。
        判定し直した値（`verdict`・`approved_by`）は元と共有する。並べたバージョンの引き継ぎは写しに閉じ、送り直しの試行は
        元の状態から確かめ直す。"""
        other = copy.copy(self)
        other._hub = reader
        return other

    def before_verify(self, room: Optional[int] = None) -> tuple[str, ...]:
        """承認を省いた送信でだけ、確かめの照会より前に履歴の差分（`versions_since`）を読み、確かめの照会に並べて本文を読むコミットを返す。

        並べるのは `room` 件まで（新しい側。省けば `github.graphql-batch` 件）で、古い側の本文は先に `files_at` で読んで保持する。
        早送りは、読み直しの照会が設定と既存の選択も同じ要求に載せるので、`release_config.pair_room()` を渡す。
        2 回目の呼び出しは保持した値を返す。確かめの照会の後は（`__call__` が引き継ぐ）、その照会で読めなかったバージョンのコミットだけを返し、
        読めた本文は読み直さない。"""
        if not self.held.outside:
            return ()
        if self._read is not None:
            return self._read
        versions = self.held.versions
        pull = self._pull
        self._since = release_config.versions_since(self._hub, pull.base_ref, pull.created_at, versions) if versions is not None else None
        commits = self._since.commits if self._since is not None else []
        size = github_mod.graphql_batch_size() if room is None else room
        cut = max(len(commits) - size, 0)
        older, recent = commits[:cut], commits[cut:]
        self._older = self._hub.files_at(older, PROJECT_FILE)[0] if older else []
        self._read = tuple(recent)
        return self._read

    def _moved(self, detail: str, keep_queue: Optional[Callable[[Optional[str]], bool]] = None) -> MergeOutcome:
        number, head = self._pull.number, self._pull.head_sha
        return MergeOutcome(False, github_merge.TARGET_MOVED, f"#{number} {detail}", head, keep_queue=keep_queue)

    def _approved_entry(self, now: github_merge.FileAt) -> Callable[[Optional[str]], bool]:
        """キューにある項目（追加時刻を受ける）を残してよいかを確かめる関数。項目に結び付いた承認が、今の HEAD・マージ先と、最終確認で読んだ
        設定のバージョン `now.oid` で有効なら真（`ci_queue_check.entry_approved`。キューの検査と同じ確かめ方）。

        この送信は止めるが、別の実行が承認を得て入れた項目まで取り消すと、順番を失って入れ直すことになるためである。
        `GitHub.merge` が、PR がキューにあるときだけ呼ぶ（キューに無ければ照会しない）。コメントの一覧は、`__call__` が読んでいればそれを使う。
        結び付けが無い・証跡を読めなければ偽で、これまでどおり外す。"""

        def keep(entry_at: Optional[str]) -> bool:
            try:
                seen = self._seen if self._seen is not None else self._hub.comments(self._pull.number)
                return ci_queue_check.entry_approved(self._hub, seen, self._pull, now.oid, entry_at)
            except GitHubError:  # noqa: NDF401 ネットワーク: 証跡を読めなければ項目を残さず、外す側へ倒す
                return False

        return keep

    def _take(self, extra: Sequence[Optional[str]], unread: Collection[int]) -> None:
        """確かめの照会に並べて読んだ本文 `extra` のうち読めた分を、古い側の本文の後ろへ引き継ぐ。読めなかったバージョン（`unread` の位置）の
        コミットだけを残し、直接のマージを断られてキューへ切り替えたときの 2 回目の確かめの照会に並べ直す（一時的に読めなかったバージョンを確かめ直す）。
        読めた本文はコミットで決まり変わらないので並べ直さない。"""
        if self._read:
            self._older = [*self._older, *(t for i, t in enumerate(extra) if i not in unread)]
            self._read = tuple(c for i, c in enumerate(self._read) if i in unread)

    def _now_outside(self, now: github_merge.FileAt) -> Optional[MergeOutcome]:
        """承認を省いた PR を、読み直した設定 `now` と履歴で見分け直す。工程の PR に変われば（履歴を読めなくても、今の設定だけで
        工程の名前に合えば）止まる結果。履歴を読んだ後にマージ先が更新されていても止まる。承認を省いてよければ None。

        どちらの停止でも、マージキューにある PR は `GitHub.merge` が外す。マージ先が進んだときは、その間のバージョンで工程の PR に変わったかを
        確かめられないので、承認なしの項目をキューに残さない。ただし、項目に結び付いた承認が今の対象と設定で有効なら残す（`_approved_entry`）。
        今の設定だけで工程の PR と分かれば、マージ先の HEAD を比べる前にそう返す。"""
        head = self._pull.head_ref
        keep = self._approved_entry(now)
        current = process_pulls.strategy_section(now.text)
        if process_pulls.classify_now(head, now.text) is process_pulls.Kind.PROCESS:
            return self._moved(NEEDS_APPROVAL_NOW, keep)
        since = self._since
        if since is None:
            return None
        if since.tip != now.tip:
            return self._moved("のマージ先が履歴を読んだ後に更新された（判定からやり直す）", keep)
        assert self._read is not None  # `before_verify` が `_since` と一緒に決める
        # 確かめの照会で読めなかったバージョン（`_read` に残したもの）は、読めないバージョンとして数える
        texts = [*since.texts, *self._older, *([None] * len(self._read))]
        if process_pulls.classify_with_history(head, current, texts) is process_pulls.Kind.PROCESS:
            return self._moved(NEEDS_APPROVAL_NOW, keep)
        return None

    def _stale_stop(self, text: str) -> tuple[Optional[MergeOutcome], Optional[list[github_mod.Authored]]]:
        """提示に結び付いたマージの確かめ。設定の本文 `text` が承認したバージョンから変わった、または結び付けた承認が失効していれば
        `approval_stale` の結果を返す。2 つ目の値は結び付けがあるときに読んだコメントの一覧（無ければ None）。"""
        if self.held.approved_config is not None and text != self.held.text:
            detail = (
                f"#{self._pull.number} のマージ先の設定がマージの直前に承認したバージョン {self.held.approved_config[:12]} から変わった"
            )
            return MergeOutcome(False, merge_approval.STALE_KIND, f"{detail}（{merge_approval.REMAKE}）", self._pull.head_sha), None
        seen: Optional[list[github_mod.Authored]] = None
        if self.held.bound is not None:
            seen = self._seen = self._hub.comments(self._pull.number)
            void = bound_void_detail(self._hub, self._pull, self.held.bound, seen)
            if void is not None:
                return MergeOutcome(False, merge_approval.STALE_KIND, void, self._pull.head_sha), seen
        return None, seen

    def __call__(
        self, now: github_merge.FileAt, extra: Sequence[Optional[str]] = (), unread: Collection[int] = ()
    ) -> Optional[MergeOutcome]:
        """`extra` は確かめの照会に並べて読んだバージョンの本文、`unread` はそのうち誤りで読めなかった位置（ファイルが無いバージョンと分ける）。"""
        self._take(extra, set(unread))
        text = now.text
        stale, seen = self._stale_stop(text)
        if stale is not None:
            return stale
        again = verdict_of(self._hub, self._pull.base_ref, text, self._hub.repo)
        if not production_merge.needs_approval(again):
            # 承認の要らない経路でマージする。初めに確かめた証跡の担い手は残す（承認を省いた PR は初めから担い手が無い）
            self._judged.verdict = again
            return None
        if self.held.outside:
            stop = self._now_outside(now)
            if stop is None:
                self._judged.verdict, self._judged.approved_by = again, None
            return stop
        if not self.held.confirmed:
            # 初めの判定が `unknown`・`manual`・`not_production` で証跡を探さず、工程の PR かも見分けていない。判定からやり直す
            return self._moved(NEEDS_APPROVAL_NOW)
        try:
            row = approval(self._hub, self._target, seen)
        except merge_approval.TrailError as exc:
            # 初めの判定と同じく、token の利用者を読めなければ precondition（approval_stale にしない）。
            # キューにある PR は、`GitHub.merge` が確かめの応答の最新のキューの状態で外す
            return MergeOutcome(False, branch_strategy.PRECONDITION, str(exc), self._pull.head_sha)
        if row is not None:
            self._judged.verdict, self._judged.approved_by = again, row.by
            return None
        return MergeOutcome(False, REJUDGED, again.value, self._pull.head_sha)
