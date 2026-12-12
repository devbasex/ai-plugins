"""レビューした HEAD と、実際に読んだ PR の確認と、差分の比較元と MVV を読むブランチの決め方（`drive.py` から分けた。#4369・#3702）。

`--reviewed-pr-out` を受けた呼び手は、ここが返した PR だけを「レビューが読んだ PR」として扱う。確かめられない回は None を返す。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git
from ndf.core.converge import workspace, worktree
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.crossreview import store, threads
from ndf.domains.crossreview.settings import DriveStopped, RunConfig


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


def why_unread(run: Run, pr: Optional[threads.ReadPr]) -> Optional[str]:
    """読んだ PR の確認が要る起動で、読んだ `pr` を使えない理由（確認が要らないか、使えれば None）。確認が要るのは、読んだ PR の
    記録を求める起動と、状態に対象のリポジトリがまだ無い起動である（対象の無いラウンドは公開も再開もできない。#3780）。呼び手は
    相手役を起動する前に止める（記録を出せないレビューに token と時間を使わない）。"""
    if run.read_pr is not None or (not run.cfg.check_pr and store.repo_of(run.data) is not None):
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
    if _only_to(run.g, run.remote, head_repo):
        return True
    run.warnings.append(
        f"リモート {run.remote} の push 先が PR の head のリポジトリ {head_repo or '（不明）'} と一致すると確かめられないので、"
        "読んだ PR を記録しない"
    )
    return False


def _only_to(g: git.Git, remote: str, head_repo: str) -> bool:
    """リモート `remote` への push の送り先が、すべて `head_repo` と確かめられるか。"""
    try:
        targets = g.push_repos(remote)
    except git.GitError:
        targets = []
    return bool(targets) and all(t is not None and t.lower() == head_repo.lower() for t in targets)


def unsendable(run: Run, pr: Optional[threads.ReadPr]) -> Optional[str]:
    """専用の作業場所の修正を `pr` の head へ送ってよいと確かめられない理由（確かめられれば None）。head のブランチと、push の
    送り先のリポジトリを照合する（利用者の作業場所と違い、push 先が対象の PR のものとは決まっていない。#4912）。"""
    if pr is None:
        return "PR の head を読めない"
    if pr.branch != run.cfg.branch:
        return f"PR {pr.ident} の head のブランチ {pr.branch} が、送るブランチ {run.cfg.branch} と違う"
    if not _only_to(run.g, run.remote, pr.head_repo):
        return f"リモート {run.remote} の push 先が、PR {pr.ident} の head のリポジトリ {pr.head_repo or '（不明）'} と一致すると確かめられない"
    return None


def fetch_repo(g: git.Git, remote: str) -> Optional[str]:
    """リモートの取得元の `<所有者>/<リポジトリ>`。GitHub の URL でないか読めなければ None。"""
    try:
        return g.remote_repo(remote)
    except git.GitError:  # noqa: NDF401 外部コマンド: 取得元を読めなければ、呼び手が一致を確かめられないとして止める
        return None


def check_base_source(cfg: RunConfig, reader_for: Optional[Callable[[int], threads.Reader]], g: git.Git, remote: str, branch: str) -> None:
    """PR の今のマージ先 `branch` を取得するリモートが、PR のベースリポジトリと一致すると確かめる。確かめられなければ、担当を
    起動する前に止める（`--follow-base` の起動。#3702）。

    マージ先の名前は GitHub の PR から読むが、ブランチは作業場所のリモートから取得する。`--repo` やフォークで両者が別の
    リポジトリだと、同名の別のブランチとの差分をレビューした結果を、承認へ渡す比較元として書いてしまう。
    """
    pr = store.state_pr(cfg.state_dir, cfg.pr).current_pr
    try:
        # 読む口が無い起動は、呼び手がマージ先を読む時点で止めている
        reader = reader_for(pr) if reader_for is not None else None
        target, known = (reader.repo(), reader.fetched()) if reader is not None else ("", None)
    except Exception as exc:
        raise DriveStopped("precondition", f"PR #{pr} のベースリポジトリを読めないので、比較元を決められない: {exc}") from exc
    # 対象を作業場所の同じリモートの URL から決めていれば、その値が取得元である（`git remote get-url` を打ち直さない）
    fetched = known if known is not None else fetch_repo(g, remote)
    if not target or fetched is None or fetched.lower() != target.lower():
        raise DriveStopped(
            "precondition",
            f"リモート {remote} の取得元（{fetched or '不明'}）が PR #{pr} のベースリポジトリ {target or '（不明）'} と"
            f"一致すると確かめられないので、マージ先 {branch} を比較元にできない",
        )


def _merge_target(cfg: RunConfig, reader_for: Optional[Callable[[int], threads.Reader]]) -> str:
    """PR のマージ先のブランチを GitHub から読む。読めなければ担当の起動前に止める。

    `--base` がコミット（SHA・タグなど）のとき（理由は `worktree.fetch_base`）と `follow_base` の起動（#3702）だけ使う。
    """
    pr = store.state_pr(cfg.state_dir, cfg.pr).current_pr
    if reader_for is None:
        raise DriveStopped("precondition", f"PR #{pr} のマージ先のブランチを読む口が無い")
    try:
        return reader_for(pr).base()
    except Exception as exc:
        # 認証・通信・応答のどの失敗でも、MVV と比較元を決められないので止める
        raise DriveStopped("precondition", f"PR #{pr} のマージ先のブランチを読めないので、MVV と比較元を決められない: {exc}") from exc


class Based(NamedTuple):
    """起動の始めの同期の結果と、MVV を読むブランチ・差分の比較元のコミット・使ったリモート名。"""

    synced: worktree.SyncResult
    branch: str
    commit: str
    remote: str


def unsent_fix(cfg: RunConfig) -> bool:
    """前の起動に、載せ直して送ってよい、送っていない修正の記録か、読み込んでいない修正の結果ファイルがあるか。範囲の外の
    コミットが混ざって送るのをやめた修正（`rd.REFUSED`）は含めない（載せ直すと、止めたコミットが次の範囲に入る）。"""
    ref = store.state_pr(cfg.state_dir, cfg.pr)
    fix = store.last_round(store.read_state(ref)).get("fix")
    return (isinstance(fix, dict) and "pushed" not in fix and rd.REFUSED not in fix) or store.pending_fix_result(
        cfg.state_dir, ref
    ) is not None


def synced_base(cfg: RunConfig, g: git.Git, reader_for: Optional[Callable[[int], threads.Reader]]) -> Based:
    """PR のブランチと MVV を読むブランチを 1 回で取得して同期する（ブランチの決め方は `worktree.fetch_base`）。

    `--base` がブランチなら、その先頭のコミットが MVV を読む先で、差分の比較元でもある。コミットなら、比較元はそのコミットの
    まま、MVV は PR のマージ先から読む（スプリントブランチへ単位の PR を集めた後のレビューは、集めた時点のコミットを渡す）。
    `follow_base` なら `--base` を使わず PR の今のマージ先を取得し、MVV を読む先と比較元にする（#3702）。
    専用の作業場所（`cfg.isolated`）は `workspace.sync_clean` で同期し、送れなかった修正の記録があるときだけ前の修正を載せ直す。
    """
    remote = g.remote()
    resumable = cfg.isolated and unsent_fix(cfg)

    def sync(branch: str) -> worktree.SyncResult:
        if cfg.isolated:
            keep = store.leftover_path(cfg.state_dir, cfg.pr)
            return workspace.sync_clean(g, cfg.branch, remote, keep, base_branch=branch, resumable=resumable)
        return worktree.sync_worktree(g, cfg.branch, remote, base_branch=branch)

    if cfg.follow_base:
        branch = _merge_target(cfg, reader_for)
        check_base_source(cfg, reader_for, g, remote, branch)
        synced = sync(branch)
        return Based(synced, branch, synced.base, remote)
    synced, base = worktree.fetch_base(g, cfg.base, remote, sync, lambda: _merge_target(cfg, reader_for))
    return Based(synced, base.branch, base.commit if base.commit is not None else synced.base, remote)


def output(head: Optional[str], base: Optional[str], pr: Optional[str]) -> Optional[dict[str, Any]]:
    """結果の `outputs.reviewed`（`--follow-base`。#3702）。相手役の全員が読んだ最後のラウンドの HEAD・その比較元のブランチ・
    読んだと確かめた PR（`<所有者>/<リポジトリ>#<番号>`）のどれかが決まらなければ None。"""
    if head is None or base is None or pr is None:
        return None
    slug, _, number = pr.partition("#")
    return {"repo": slug, "pr": int(number), "head": head, "base": base}
