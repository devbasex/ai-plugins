"""レビューした HEAD と、実際に読んだ PR の確認と、差分の比較元と MVV を読むブランチの決め方（`drive.py` から分けた。#4369・#3702）。

`--reviewed-pr-out` を受けた呼び手は、ここが返した PR だけを「レビューが読んだ PR」として扱う。確かめられない回は None を返す。

push の直後は GitHub が PR の head をまだ更新していないことがある。読んだ head が手元の先頭の祖先なら、`catch_up` が
方針 `cross-review.pr-head-catch-up` の回数・間隔・期限の内で読み直す（#4754）。
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional, Protocol

import tenacity

from ndf.adapters import git, git_remote, run_log
from ndf.contracts import limits
from ndf.core.converge import worktree
from ndf.domains.crossreview import carry, store, threads
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.settings import DriveStopped, RunConfig

# PR の head の反映を待つ読み直しの方針の名前
CATCH_UP = "cross-review.pr-head-catch-up"
# 読み直しを終えた理由の注意
EXHAUSTED = "PR の head が手元の先頭の祖先のまま、{attempts} 回読み直しても（{waited:g} 秒待っても）GitHub に反映されなかった"
NO_TIME_LEFT = "PR の head の読み直しの次の待ち（{interval:g} 秒）が期限（{budget:g} 秒）に収まらないので、待たずに止めた"
EXPIRED = "PR の head の読み直しが期限（{budget:g} 秒）を過ぎた"


class Run(Protocol):
    """確認に使う、駆動の 1 回の起動の値。`remote` は取得と送信に使うリモート名、`synced_head` は始めの同期で取得した先頭、
    `sent` は PR に届いた最後のコミット、`pushed` はこの起動で送った（送り直した分を含む）コミット。"""

    cfg: RunConfig
    g: git.Git
    data: dict[str, Any]
    warnings: list[str]
    read_pr: Optional[threads.ReadPr]
    remote: str
    synced_head: str
    sent: str
    pushed: set[str]
    # 同期の前に PR を読んだ起動が決めた読み直しの期限（読んでいなければ None）
    catch_up_until: Optional[float]


def read_by_all_this_run(this_run: Sequence[Any]) -> Optional[str]:
    """今回の起動で再開・実行したラウンドの記録 `this_run` のうち、相手役の全員が読めた最後のラウンドの head（無ければ None）。
    状態ファイルの末尾から数えて選ばない（再開したラウンドの後ろに別の区分のラウンドがあると、末尾は今回の記録でない。#5120）。そのラウンドが責了
    なら、責了としたコミット（`signed_off.commit`。直した側の責任でレビュー済みとする。#4850 の決定 3）。
    今回の起動で回答を得たラウンドが無ければ（全員が無回答など）、前の起動のラウンドの head を出さない（PR 3888 の r2-1）。
    一部の相手役が読めなかったラウンドの head は、次の差分レビューの起点にすると読んでいない差分を飛ばすので出さない（PR 3944 の r2-3）。"""
    for r in reversed(this_run):
        if isinstance(r, dict) and r.get("verdict") != fin.INCOMPLETE_REVIEWERS:
            signed = r.get(fin.SIGNED) if r.get("verdict") == fin.SIGNED_OFF else None
            head = signed.get("commit") if isinstance(signed, Mapping) else r.get("head")
            return head if isinstance(head, str) and head else None
    return None


def seen(run: Run, pr: Optional[threads.ReadPr]) -> Optional[threads.ReadPr]:
    """読んだ PR の head ブランチがレビューするブランチで、head が同期で取得した先頭か送り直した後の先頭なら、その PR。
    `--base` がコミットの起動は同期の前に PR を読むので、送り直す前の head も受ける。"""
    if pr is None or pr.branch != run.cfg.branch or pr.head not in (run.synced_head, run.sent):
        return None
    return pr


def must_check(cfg: RunConfig, data: Mapping[str, Any]) -> bool:
    """読んだ PR の確認が必要な起動か（読んだ PR の記録を求める起動と、状態 `data` に対象のリポジトリがまだ無い起動）。"""
    return cfg.check_pr or store.repo_of(data) is None


def deadline(clock: Callable[[], float]) -> float:
    """今 PR を読み始めるときの、読み直しの期限。"""
    return clock() + limits.value(CATCH_UP, "budget")


def behind(run: Run, pr: Optional[threads.ReadPr], until: Optional[float] = None) -> bool:
    """読んだ PR の head がレビューするブランチの手元の先頭の祖先（GitHub がまだ反映していない）か。手元に無いコミットのように
    確かめられなければ偽。部分クローンでも手元に無いオブジェクトをリモートから取得しない（`git.Git.offline`。取得を待たず、
    取得したコミットを祖先として読み直さない）。`until`（`time.monotonic()` の値）があれば、git はそれまでに打ち切る。"""
    if pr is None or pr.branch != run.cfg.branch or pr.head in (run.synced_head, run.sent):
        return False
    g = git.Git.offline(run.g.cwd)
    g = g if until is None else dataclasses.replace(g, deadline=until)
    try:
        return any(g.is_ancestor(pr.head, tip) for tip in dict.fromkeys((run.synced_head, run.sent)))
    except git.GitError:  # noqa: NDF401 外部コマンド: 祖先と確かめられない head は読み直さず、呼び手が今の理由で止める
        return False


class _Try(NamedTuple):
    """読み直しの 1 回の結果。`again` は読み直すか、`moved` は読み込みの途中で head が変わった回（`prior` は None）。"""

    prior: Optional[carry.Prior]
    moved: Optional[threads.HeadMoved]
    again: bool


class Timer(NamedTuple):
    """読み直しの待ちと時計（テストが差し替える）。"""

    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


# `catch_up` の読み込みの関数。注意の並びと読み込みの条件を受ける
Read = Callable[[list[str], Optional[threads.Window]], carry.Prior]


class _Reading:
    """読んだ PR の確認が必要な起動の、読み直しの間の値と 1 回ずつの読み込み。"""

    def __init__(self, run: Run, read: Read, clock: Callable[[], float], bounded: Callable[..., Any], prefetched: bool = False):
        self.run, self.read, self.clock, self.bounded = run, read, clock, bounded
        # 同期の前に読んだ一覧を、最初の回が要求を送らずに受け取るか
        self.prefetched = prefetched
        self.attempts = int(limits.value(CATCH_UP, "attempts"))
        self.interval, self.budget = limits.value(CATCH_UP, "interval"), limits.value(CATCH_UP, "budget")
        self.until = run.catch_up_until if run.catch_up_until is not None else deadline(clock)
        self.window = threads.Window(self.until, clock, lambda pr: seen(run, pr) is not None)
        self.tried = 0
        # 読み直しの間に確かめた (head ブランチ, head) ごとの祖先の判定（比較先の手元の先頭は読み直しの間に変わらない）
        self.ancestry: dict[tuple[str, str], bool] = {}
        # 最後の回の注意（回ごとに空にする）
        self.warnings: list[str] = []

    def in_time(self) -> bool:
        """次の待ちが期限に収まるか。"""
        return self.clock() + self.interval <= self.until

    def no_time(self) -> str:
        return NO_TIME_LEFT.format(interval=self.interval, budget=self.budget)

    def exhausted(self) -> str:
        """回数か期限の上限で読み直しを終えたときの注意。"""
        if self.tried <= self.attempts:
            return self.no_time()
        return EXHAUSTED.format(attempts=self.attempts, waited=self.attempts * self.interval)

    def attempt(self) -> _Try:
        """1 回読む。期限を過ぎた回は、読んだ PR を使わない。"""
        self.tried += 1
        self.warnings.clear()
        try:
            return self._once()
        except threads.Expired:
            self.warnings.append(EXPIRED.format(budget=self.budget))
            return _Try(carry.Prior(), None, False)

    def _once(self) -> _Try:
        """1 回読む。読み直しの回で一覧を最後まで読めなかったら（注意がある）、その回の PR を使わない。一覧の欠けた回で
        レビューを始めると、スレッドに残った前の実行の未解決の指摘を引き継げない。読み直しの回とは、2 回目からの回と、同期の前の
        一覧を head の変化で捨てて取り直す 1 回目である。起動で初めて PR を読む 1 回目だけは、最初の応答の PR を使う（#3780）。"""
        try:
            prior = self._read()
        except threads.HeadMoved as moved:
            return self._moved(moved)
        if self.warnings and (self.tried > 1 or self.run.catch_up_until is not None):
            return _Try(prior._replace(pr=None), None, False)
        return _Try(prior, None, seen(self.run, prior.pr) is None and prior.pr is not None and self._behind(prior.pr))

    def _read(self) -> carry.Prior:
        """読み込みを期限の内で待つ。同期の前に読んだ一覧を持つ最初の回は、GitHub へ要求を送らないので、時刻によらず
        `bounded` を通さずに受け取り、ほかの回と同じ head の判定へ渡す（期限の前後で結果を変えない）。"""
        if self.tried == 1 and self.prefetched:
            return self.read(self.warnings, self.window)
        return self.bounded(self.until, self.clock, lambda: self.read(self.warnings, self.window))

    def _moved(self, moved: threads.HeadMoved) -> _Try:
        """読み込みの途中で head が変わった回。読み直せる回で、変わった先が一致するか祖先なら読み直す。"""
        if self.tried > self.attempts or not self.in_time():
            if self.tried <= self.attempts:
                self.warnings.append(self.no_time())
            return _Try(None, moved, False)
        return _Try(None, moved, seen(self.run, moved.last) is not None or self._behind(moved.last))

    def _behind(self, pr: threads.ReadPr) -> bool:
        """`behind` の判定。同じ head ブランチと head の組は、読み直しの間に 1 回だけ git で確かめる。"""
        key = (pr.branch, pr.head)
        if key not in self.ancestry:
            found = bool(self.bounded(self.until, self.clock, lambda: behind(self.run, pr, self.until)))
            if self.clock() >= self.until:  # 確かめの間に期限に達したら、結果によらず期限切れ
                raise threads.Expired
            self.ancestry[key] = found
        return self.ancestry[key]


def catch_up(
    run: Run,
    read: Read,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    bounded: Callable[..., Any] = threads.bounded,
    prefetched: bool = False,
) -> carry.Prior:
    """スレッドと PR を読み、head が手元の先頭の祖先の間は間隔を空けて読み直して、最後に読んだ結果を返す。

    読んだ PR の確認が不要な起動は 1 回だけ読む。注意は最後の回の分だけを残す。期限を過ぎた回は PR を返さない。
    読み込みの途中で head が変わり、読み直せなければ `threads.HeadMoved`。`prefetched` は、最初の `read` が同期の前に読んだ一覧を
    要求を送らずに返すか（`threads.Reader.prefetched`）。
    """
    if not must_check(run.cfg, run.data):
        return read(run.warnings, None)
    reading = _Reading(run, read, clock, bounded, prefetched)
    retrying = tenacity.Retrying(
        retry=tenacity.retry_if_result(lambda got: got.again),
        stop=tenacity.stop_any(tenacity.stop_after_attempt(reading.attempts + 1), lambda state: not reading.in_time()),
        wait=tenacity.wait_fixed(reading.interval),
        sleep=sleep,
        retry_error_callback=lambda state: state.outcome.result(),
    )
    got: _Try = retrying(reading.attempt)
    run.warnings += reading.warnings
    if got.again:  # 回数か期限の上限で、読み直しを終えた
        run.warnings.append(reading.exhausted())
    if got.moved is not None:
        raise got.moved
    assert got.prior is not None
    return got.prior


def unread_stop(run: Run, reason: str) -> DriveStopped:
    """読んだ PR を確かめられずに、相手役を起動せずに止める。読めなかった原因は注意にある。結果へ載る文なので秘密を伏せる。"""
    detail = [f"レビューを始める前に止めた。読んだ PR を確かめられない: {reason}。直したら同じコマンドを実行する", *run.warnings]
    return DriveStopped("precondition", "\n".join(str(line) for line in run_log.redact(detail)))


def read_checked(run: Run, prs: Optional[threads.Reader], timer: Timer) -> carry.Prior:
    """起動の始めのスレッドと PR の読み込み（`catch_up`）。途中で head が変わって読み直せなければ、止める。"""

    def read(warnings: list[str], window: Optional[threads.Window]) -> carry.Prior:
        return carry.read_threads(prs, warnings, window)

    try:
        return catch_up(run, read, timer.sleep, timer.clock, prefetched=prs is not None and prs.prefetched())
    except threads.HeadMoved as moved:
        raise unread_stop(run, moved_stop_reason(run, moved)) from moved


def moved_stop_reason(run: Run, moved: threads.HeadMoved) -> str:
    """読み込みの途中で head が変わって読み直せなかったときの停止理由。"""
    reason = (
        f"PR の head が読み込みの途中で {moved.first.head[:9]} から {moved.last.head[:9]} に変わり、"
        "スレッドの一覧を 1 つの時点で読めなかった"
    )
    unread = why_unread(run, moved.last) if seen(run, moved.last) is None else None
    return reason if unread is None else f"{reason}。{unread}"


def why_unread(run: Run, pr: Optional[threads.ReadPr]) -> Optional[str]:
    """読んだ PR の確認が必要な起動（`must_check`）で、読んだ `pr` を使えない理由（確認が不要か、使えれば None）。
    対象のリポジトリの無いラウンドは公開も再開もできない（#3780）。呼び手は相手役を起動する前に止める（記録を出せない
    レビューに token と時間を使わない）。"""
    if run.read_pr is not None or not must_check(run.cfg, run.data):
        return None
    if pr is None:
        return "PR のスレッドと head を読めない"
    return (
        f"PR {pr.ident} の head（{pr.branch} の {pr.head[:9]}）が、レビューするブランチ {run.cfg.branch} の"
        f"取得した先頭 {run.synced_head[:9]} と違う"
    )


def confirmed(run: Run, head: Optional[str]) -> Optional[str]:
    """レビューした `head` が、始めに読んだ PR の head か、この起動がその PR のブランチへ送った修正のコミットなら、その PR。
    読めなかった PR と、PR に無い手元のコミットを読んだ回は None（読んだ PR の記録を出さない）。読んだ PR の確認を求めない
    起動も None（push の送り先を調べる git を起動しない）。"""
    pr = run.read_pr
    if not run.cfg.check_pr or pr is None or head is None:
        return None
    if head == pr.head:
        return pr.ident
    return pr.ident if head in run.pushed and _pushes_to(run, pr.head_repo) else None


def _pushes_to(run: Run, head_repo: str) -> bool:
    """push の送り先がすべて PR の head のリポジトリか。`--repo` は GitHub の参照先を変えるだけで、push は作業場所のリモートへ
    送るので、ブランチ名と SHA が同じでも別のリポジトリのことがある。違うか確かめられなければ注意に載せる。"""
    try:
        targets = run.g.push_repos(run.remote)
    except git.GitError:
        targets = []
    if targets and all(t is not None and t.lower() == head_repo.lower() for t in targets):
        return True
    run.warnings.append(
        f"リモート {run.remote} の push 先が PR の head のリポジトリ {head_repo or '（不明）'} と一致すると確かめられないので、"
        "読んだ PR を記録しない"
    )
    return False


def fetch_repo(g: git.Git, remote: str) -> Optional[str]:
    """リモートの取得元の `<所有者>/<リポジトリ>`。GitHub の URL でないか読めなければ None。"""
    try:
        return g.remote_repo(remote)
    except git.GitError:  # noqa: NDF401 外部コマンド: 取得元を読めなければ、呼び手が一致を確かめられないとして止める
        return None


def check_base_source(
    cfg: RunConfig,
    reader_for: Optional[Callable[[int], threads.Reader]],
    g: git.Git,
    remote: str,
    branch: str,
    role: str = "比較元",
) -> None:
    """ブランチ `branch` を取得するリモートが、PR のベースリポジトリと一致すると確かめる。確かめられなければ、担当を起動する
    前に止める（`--follow-base` の起動（#3702）と、`--base` を渡した起動（#5108））。`role` はそのブランチを何に使うか
    （停止理由に書く）。

    マージ先の名前は GitHub の PR から読むが、ブランチは作業場所のリモートから取得する。`--repo` やフォークで両者が別の
    リポジトリだと、同名の別のブランチとの差分をレビューした結果を、承認へ渡す比較元として書いてしまう。`--base` を渡した
    起動では、取得したブランチ（ブランチ名ならそのブランチ、コミットなら PR のマージ先）の先頭から MVV とラウンドテストの
    設定（実行するコマンドと子へ渡す環境変数の名前）を読むので、別のリポジトリにだけ書ける人が、承認されていない設定で
    レビューの実行者の認証情報を子へ渡せてしまう。
    """
    check_source(reader_for, store.state_pr(cfg.state_dir, cfg.pr).current_pr, g, remote, branch, role)


def check_source(
    reader_for: Optional[Callable[[int], threads.Reader]], pr: int, g: git.Git, remote: str, branch: str, role: str = "比較元"
) -> None:
    """`check_base_source` の本体。状態を持たない `brief` も、PR の番号 `pr` を渡して同じように確かめる（#5304）。"""
    try:
        # 読む口が無い起動は、ベースリポジトリが分からないので下で止める（マージ先を読む起動はその時点で止めている）
        reader = reader_for(pr) if reader_for is not None else None
        target = reader.repo() if reader is not None else ""
    except Exception as exc:
        raise DriveStopped("precondition", f"PR #{pr} のベースリポジトリを読めないので、比較元を決められない: {exc}") from exc
    # 取得元は、この後の取得（`sync`）が使うのと同じリモート名で、取得の直前にここで読む。準備の段階で読んだ値は使わない。
    # 準備から同期までの間に `.ndf/worktree.json` の `remote` や取得の URL が変わると、確かめた先と取得する先が食い違うため
    # である（PR 5594 の r4-1）。
    # 費用: Git の起動が 1 回要る。取得元を確かめずに取得したブランチから設定を読むと、取得元だけに書ける人がレビューの
    # 実行者の認証情報を子へ渡せる（#5108）ので省けない。ネットワーク・API・token は使わない。代案と採らない理由:
    # (1) 準備で読んだ値を使い回す — 上の食い違いが起きる。(2) 確かめた URL を `git fetch` へ直接渡す — URL に含まれ得る
    # 認証情報がプロセスの引数に出て、部分クローンのフィルターなどリモートの設定も通らない。(3) `.git/config` を自分で読む —
    # `url.<base>.insteadOf` やインクルードを解かず、取得の実際の先と食い違う。(4) 確かめを省く — 上の理由で採れない。
    # 読んでから取得するまでの間（続く Git の起動の間）に取得元を書き換えられるのは、作業場所の Git の設定を書ける人だけで、
    # その人はフックなどで実行者の権限をすでに得られる。脅威の範囲の外なので、この間の食い違いは防がない。
    # ベースリポジトリが分からなければ一致しないので、取得元を読まない
    fetched = fetch_repo(g, remote) if target else None
    if not target or fetched is None or fetched.lower() != target.lower():
        raise DriveStopped(
            "precondition",
            f"リモート {remote} の取得元（{fetched or '不明'}）が PR #{pr} のベースリポジトリ {target or '（不明）'} と"
            f"一致すると確かめられないので、ブランチ {branch} を{role}にできない",
        )


def readme_source_checked(g: git.Git, remote: str, target_repo: str) -> tuple[bool, str]:
    """リモート `remote` の取得元が PR のベースリポジトリ `target_repo` で、URL の形と通信の検証が有効か（#5233 の F3・F4）と、
    偽の理由。取得はしない。部分クローンで手元に無い本文を取得する前の確かめにも使う（PR 5622 の r1-2）。GitHub は呼ばず、
    例外は送出しない。理由の文に URL を入れない。"""
    try:
        source = g.remote_source(remote)
    except git.GitError:
        return False, "取得元を読めない"
    if source.repo is None or source.repo.lower() != target_repo.lower():
        return False, "取得元が PR のベースリポジトリと違う"
    if not source.secure:
        return False, "取得元の URL の形が安全でない"
    return git_remote.transport_verified(g, remote, source)


def readme_source_ok(
    g: git.Git, remote: str, target_repo: str, branch: str, *, checked: Optional[tuple[bool, str]] = None
) -> tuple[Optional[str], str, bool]:
    """修正担当に README を手順として渡すための、取得元と通信の確かめと、マージ先の取得（#5233 の F3〜F5）。

    リモート `remote` の取得元が PR のベースリポジトリ `target_repo` で（F3）、URL の形と通信の検証が有効なら（F4）、そのリモートから
    ブランチ `branch` の先頭を確かめのための取得で取得し（F5）、（コミット, "", False）を返す。偽なら（None, 理由, やり直してよいか）。
    やり直してよいのは F5 の照会か取得の失敗だけ（通信の一時的な失敗のことがある）。前の確かめが偽なら後ろの Git を打たない。
    GitHub は呼ばず、例外は送出しない。理由の文に URL も例外の文も入れない。
    `checked` は、同じ起動の中で同じリモートとリポジトリについて `readme_source_checked` が返した結果で、渡せば照会し直さない（PR 5622 の r2-3）。"""
    ok, why = checked if checked is not None else readme_source_checked(g, remote, target_repo)
    if not ok:
        return None, why, False
    try:
        return git_remote.fetch_ref(g, remote, f"refs/heads/{branch}", probe=True), "", False
    except git.GitError:
        return None, "マージ先を取得できない", True


# 同期の前の読み込みの条件を、読む直前に作る関数（読んだ PR の確認が不要な起動は None を返す）
OpenWindow = Callable[[], Optional[threads.Window]]


class BeforeSync:
    """同期の前に PR を読む起動の読み込みの条件（`OpenWindow`）。確認が必要な起動は、読み直しの期限をこの読み込みから数え、
    `until` に残す。手元の先頭がまだ無いので全ページを読む。"""

    def __init__(self, cfg: RunConfig, clock: Callable[[], float]):
        self.cfg, self.clock = cfg, clock
        self.until: Optional[float] = None

    def __call__(self) -> Optional[threads.Window]:
        if not must_check(self.cfg, store.read_state(store.state_pr(self.cfg.state_dir, self.cfg.pr))):
            return None
        self.until = deadline(self.clock)
        return threads.Window(self.until, self.clock, lambda pr: True)


def _merge_target(cfg: RunConfig, reader_for: Optional[Callable[[int], threads.Reader]], open_window: Optional[OpenWindow] = None) -> str:
    """PR のマージ先のブランチを GitHub から読む。読めなければ担当の起動前に止める。

    `--base` がコミット（SHA・タグなど）のとき（理由は `worktree.fetch_base`）と `follow_base` の起動（#3702）だけ使う。
    """
    pr = store.state_pr(cfg.state_dir, cfg.pr).current_pr
    if reader_for is None:
        raise DriveStopped("precondition", f"PR #{pr} のマージ先のブランチを読む口が無い")
    try:
        reader = reader_for(pr)
        window = open_window() if open_window is not None else None
        if window is None:
            return reader.base()
        try:
            return threads.bounded(window.until, window.clock, lambda: reader.base(window))
        except threads.Expired as exc:
            raise threads.Expired(EXPIRED.format(budget=limits.value(CATCH_UP, "budget"))) from exc
    except Exception as exc:
        # 認証・通信・応答のどの失敗でも、MVV と比較元を決められないので止める
        raise DriveStopped("precondition", f"PR #{pr} のマージ先のブランチを読めないので、MVV と比較元を決められない: {exc}") from exc


class Based(NamedTuple):
    """起動の始めの同期の結果と、MVV を読むブランチ・差分の比較元のコミット・使ったリモート名。"""

    synced: worktree.SyncResult
    branch: str
    commit: str
    remote: str


def synced_base(
    cfg: RunConfig,
    g: git.Git,
    reader_for: Optional[Callable[[int], threads.Reader]],
    open_window: Optional[OpenWindow] = None,
) -> Based:
    """PR のブランチと MVV を読むブランチを 1 回で取得して同期する（ブランチの決め方は `worktree.fetch_base`）。

    `--base` がブランチなら、その先頭のコミットが MVV を読む先で、差分の比較元でもある。コミットなら、比較元はそのコミットの
    まま、MVV は PR のマージ先から読む（スプリントブランチへ単位の PR を集めた後のレビューは、集めた時点のコミットを渡す）。
    `follow_base` なら `--base` を使わず PR の今のマージ先を取得し、MVV を読む先と比較元にする（#3702）。
    """
    remote = g.remote()

    def sync(branch: str) -> worktree.SyncResult:
        return worktree.sync_worktree(g, cfg.branch, remote, base_branch=branch)

    if cfg.follow_base:
        # PR の今のマージ先を、取得するリモートが PR のベースリポジトリと一致すると確かめてから使う（#3702）
        branch = _merge_target(cfg, reader_for, open_window)
        check_base_source(cfg, reader_for, g, remote, branch)
        synced = sync(branch)
        return Based(synced, branch, synced.base, remote)

    def checked_sync(branch: str) -> worktree.SyncResult:
        # `--base` がブランチでもコミットでも、取得したブランチの先頭から MVV とラウンドテストの設定を読むので、取得のたびに
        # 直前で取得元を確かめる（#5108）。ブランチとして取得できずコミットへ戻ったときも、間に PR のマージ先を GitHub から
        # 読むので、前の確かめを使い回さない（PR 5594 の r5-1。Git の起動が 1 回増えるのは、この戻る経路だけである）
        check_base_source(cfg, reader_for, g, remote, branch, "MVV とラウンドテストの設定を読む先")
        return sync(branch)

    synced, base = worktree.fetch_base(g, cfg.base, remote, checked_sync, lambda: _merge_target(cfg, reader_for, open_window))
    return Based(synced, base.branch, base.commit if base.commit is not None else synced.base, remote)


def output(head: Optional[str], base: Optional[str], pr: Optional[str]) -> Optional[dict[str, Any]]:
    """結果の `outputs.reviewed`（`--follow-base`。#3702）。相手役の全員が読んだ最後のラウンドの HEAD・その比較元のブランチ・
    読んだと確かめた PR（`<所有者>/<リポジトリ>#<番号>`）のどれかが決まらなければ None。"""
    if head is None or base is None or pr is None:
        return None
    slug, _, number = pr.partition("#")
    return {"repo": slug, "pr": int(number), "head": head, "base": base}
