"""レビューした HEAD と、実際に読んだ PR の確認と、差分の比較元と MVV を読むブランチの決め方（`drive.py` から分けた。#4369・#3702）。

`--reviewed-pr-out` を受けた呼び手は、ここが返した PR だけを「レビューが読んだ PR」として扱う。確かめられない回は None を返す。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git, git_remote
from ndf.core.converge import workspace, worktree
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.crossreview import push, store, threads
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
    記録を求める起動と、専用の作業場所の起動（確かめた head にだけ修正を送る。#4912）と、状態に対象のリポジトリがまだ無い起動である（対象の無いラウンドは公開も再開もできない。#3780）。呼び手は
    相手役を起動する前に止める（記録を出せないレビューに token と時間を使わない）。"""
    if run.read_pr is not None or (not run.cfg.check_pr and not run.cfg.isolated and store.repo_of(run.data) is not None):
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
    送るので、ブランチ名と SHA が同じでも別のリポジトリのことがある。違うか確かめられなければ注意に載せる。
    専用の作業場所の起動は、送る前に同じ確かめを済ませたもの（`destination`）だけを送っている。"""
    if run.cfg.isolated or push.sends_only_to(run.g, run.remote, head_repo):
        return True
    run.warnings.append(
        f"リモート {run.remote} の push 先が PR の head のリポジトリ {head_repo or '（不明）'} と一致すると確かめられないので、"
        "読んだ PR を記録しない"
    )
    return False


def destination(run: Run, pr: Optional[threads.ReadPr]) -> tuple[Optional[str], str]:
    """専用の作業場所の修正の送り先の URL。`pr` の head へ送ると確かめられなければ、None と理由（#4912）。

    確かめるのは、head のブランチ・始めの同期で取得した先頭（取得元が別のリポジトリなら違う）・push の送り先のリポジトリ。
    """
    if pr is None:
        return None, "PR の head を読めない"
    if pr.branch != run.cfg.branch or pr.head != run.synced_head:
        return None, (
            f"PR {pr.ident} の head（{pr.branch} の {pr.head[:9]}）が、送るブランチ {run.cfg.branch} の"
            f"取得した先頭 {run.synced_head[:9]} と違う"
        )
    try:
        url, errors = git_remote.push_url(run.g, pr.head_repo, remote=run.remote)
    except git.GitError as exc:
        url, errors = None, [str(exc)]
    if url is not None:
        return url, ""
    return (
        None,
        f"リモート {run.remote} の push 先が、PR {pr.ident} の head のリポジトリ {pr.head_repo or '（不明）'} だけと確かめられない: "
        f"{'、'.join(errors)}",
    )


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


def _recorded_range(record: Mapping[str, Any]) -> Optional[push.FixedRange]:
    """記録に NDF が書いた範囲。どちらかのコミットが無ければ None。"""
    base, sha = record.get(rd.START_COMMIT), record.get(rd.LAST_COMMIT)
    if not (isinstance(base, str) and base and isinstance(sha, str) and sha):
        return None
    return push.FixedRange(base, sha)


def _unsent_report(cfg: RunConfig) -> Optional[tuple[push.FixedRange, Any]]:
    """前の起動が送っていない修正の範囲と、範囲と照らす報告のコミット（照らし終えていれば None）の組。無ければ None。
    範囲は、NDF が修正担当の起動の前後に読んで状態ファイルへ記録したものだけを返し、結果ファイルの報告からは決めない
    （報告されたコミットまでの間に、修正担当以外のコミットが無いと確かめられない）。

    修正担当が終わってから結果を読み込む前に止まっていれば、ラウンドの記録の範囲（`rd.FIX_RANGE`。結果ファイルを
    読めるときだけ）を返す。範囲の外のコミットが混ざって送るのをやめた修正（`rd.WITHHELD`）は、載せ直すと次の範囲に入るので
    返さない。"""
    ref = store.state_pr(cfg.state_dir, cfg.pr)
    last = store.last_round(store.read_state(ref))
    fix, pending = rd.latest_fix(last), store.pending_fix_result(cfg.state_dir, ref)
    if isinstance(last.get(rd.FIX_RANGE), dict) and pending is not None:
        try:
            fix = {**last[rd.FIX_RANGE], "commit": store.read_fix_result(pending, ref).get("commit")}
        except (store.StateBroken, store.FixResultMismatch):  # noqa: NDF401 ファイル: 読めない結果の修正は送らず、`ingest_pending` が扱う
            return None
    if not isinstance(fix, dict) or "pushed" in fix or rd.WITHHELD in fix or fix.get(rd.ADVANCED) is False:
        return None
    fixed = _recorded_range(fix)
    return None if fixed is None else (fixed, None if fix.get(rd.COMMIT_CHECKED) else fix.get("commit"))


def unsent_fix(cfg: RunConfig) -> Optional[push.FixedRange]:
    """前の起動が送っていない修正の範囲（無ければ None）。"""
    found = _unsent_report(cfg)
    return found[0] if found is not None else None


def _resendable(cfg: RunConfig, g: git.Git) -> Optional[push.FixedRange]:
    """載せ直して送ってよい修正の範囲。報告されたコミットが範囲に無ければ、初めの送信と同じく送らない（`push.within`）。
    載せ直すと SHA が変わって照らせないので、載せ直す前に確かめる。"""
    found = _unsent_report(cfg)
    if found is None:
        return None
    fixed, commit = found
    try:
        known = push.within(g, commit, fixed.sha)
    except git.GitError:  # 報告されたコミットが手元に無ければ、確かめられないので送らない
        known = False
    return fixed if known else None


def synced_base(cfg: RunConfig, g: git.Git, reader_for: Optional[Callable[[int], threads.Reader]]) -> Based:
    """PR のブランチと MVV を読むブランチを 1 回で取得して同期する（ブランチの決め方は `worktree.fetch_base`）。

    `--base` がブランチなら、その先頭のコミットが MVV を読む先で、差分の比較元でもある。コミットなら、比較元はそのコミットの
    まま、MVV は PR のマージ先から読む（スプリントブランチへ単位の PR を集めた後のレビューは、集めた時点のコミットを渡す）。
    `follow_base` なら `--base` を使わず PR の今のマージ先を取得し、MVV を読む先と比較元にする（#3702）。
    専用の作業場所（`cfg.isolated`）は `workspace.sync_clean` で同期し、送れなかった修正の記録があるときだけ前の修正を載せ直す。
    """
    remote = g.remote()
    fixed = _resendable(cfg, g) if cfg.isolated else None

    def sync(branch: str) -> worktree.SyncResult:
        if cfg.isolated:
            keep = store.leftover_path(cfg.state_dir, cfg.pr)
            return workspace.sync_clean(g, cfg.branch, remote, keep, base_branch=branch, fixed=fixed)
        return worktree.sync_worktree(g, cfg.branch, remote, base_branch=branch)

    if cfg.follow_base:
        branch = _merge_target(cfg, reader_for)
        check_base_source(cfg, reader_for, g, remote, branch)
        synced = sync(branch)
        return Based(synced, branch, synced.base, remote)
    synced, base = worktree.fetch_base(g, cfg.base, remote, sync, lambda: _merge_target(cfg, reader_for))
    return Based(synced, base.branch, base.commit if base.commit is not None else synced.base, remote)


# 駆動の結果を得ずに止まった起動の、レビューした対象が無い理由（#4987）
STOPPED_BEFORE = "レビューした対象を決める前に cross-review が止まった（停止の理由は同じ結果の cause にある）"
# `why_unreviewed` が理由を返さないのに対象が決まらないとき（実装の誤り）の予備の文。理由の無い null を出さない
UNDECIDED = "レビューした対象を決められなかった"


def why_unreviewed(run: Run, read: Optional[str], pr: Optional[str], base: Optional[str]) -> Optional[str]:
    """`output` が None になる理由（決まれば None。#4987）。`read` はレビューした HEAD、`pr` は確かめた PR、`base` は比較元のブランチ。
    停止の理由として人に見せるので、固定の文に PR の番号と SHA だけを差し込み、外部コマンドの出力と例外の文を入れない。"""
    if read is None:
        return "今回の起動で、相手役の全員が読んだラウンドが無い"
    held = run.read_pr
    if held is None:
        return f"PR の head が、レビューするブランチの取得した先頭 {run.synced_head[:9]} と違うか、PR を読めなかった"
    number = held.ident.partition("#")[2]
    if pr is None and read in run.pushed:  # `confirmed` が、送った修正の送り先を確かめられなかった
        return f"レビューした head {read[:9]} はこの起動が送ったコミットだが、push の送り先が PR #{number} の head のリポジトリだと確かめられなかった"
    if pr is None:
        return f"レビューした head {read[:9]} が、PR #{number} の head {held.head[:9]} でも、この起動が送ったコミットでもない"
    if base is None:
        return f"PR #{number} の比較元のブランチを決められなかった"
    return None


def output(head: Optional[str], base: Optional[str], pr: Optional[str]) -> Optional[dict[str, Any]]:
    """結果の `outputs.reviewed`（`--follow-base`。#3702）。相手役の全員が読んだ最後のラウンドの HEAD・その比較元のブランチ・
    読んだと確かめた PR（`<所有者>/<リポジトリ>#<番号>`）のどれかが決まらなければ None。"""
    if head is None or base is None or pr is None:
        return None
    slug, _, number = pr.partition("#")
    return {"repo": slug, "pr": int(number), "head": head, "base": base}
