"""バージョンを上げて出す（`ndf run --release <幅>`。#5741）。

バージョンアップの PR を作り、CI を待ってマージし、CD がタグと GitHub Release を作り、
設定のデプロイが通るまで待つ（`deploys`。#6014）。AI も承認ゲートも通さない。

版上げは 1 つのリポジトリに同時に 1 つだけ走る。始めにマシン間のロック（`lock.hold_release`）を取り、取れなければ何もせずに止まる（#6015）。

途中の一時的な失敗（GitHub の 5xx・通信の切れ・git の参照の更新のぶつかり。見分けは Issue の工程と同じ `transient`）は、上限の設定
`run.transient` の回数と間隔で、ロックを持ったまま GitHub を読み直して続きからやり直す（`_on_transient`。#6622）。続きの位置は GitHub から
読むので、書き込みの応答だけが失われても、同じバージョンを 2 度出さず、PR を 2 本作らず、承認を飛ばさない。回数を使い切れば最後の失敗を上げる。

続きの位置は記録を持たずに GitHub から読む。同じコマンドを実行し直すと、次の順で決まる。

1. 今のバージョンのバージョンアップの PR がマージ済みで Release がまだ無い → CD の待ちから
2. 次のバージョンの PR が開いている → CI の待ちから
3. 今のバージョンの Release の後に入った PR が無い → 何も作らず、今のバージョンのデプロイを確かめて結果を返す
4. ほか → 作業場所を作り、バージョンを書くところから

本番ブランチと開発のブランチが別のリリース方式（`merge_base_branch` など。`route_of` の `sync`）では、出した後に本番ブランチを
開発のブランチへ戻す PR をマージする（`_sync_back`。#6008）。戻さないと次も同じバージョンを作ろうとするためである。戻す前に
止まった実行の続きは、次の実行が始めに戻す。バージョンを持たない設定は、本番ブランチに入った版上げのコミットの題から数える。

版上げの PR を作ったら、含む PR の Issue に残った確認を、同じ機会に済ませられる小さな Issue（「v<バージョン> の確認: <機会>」）に分けて起票し、マージの後に
元の Issue を閉じる（`release_checks`。#6453・#7065）。承認の材料には、分けた Issue の残りの数の合計（`confirmations`）を載せる。

出した後に、前のバージョンから今のバージョンまでの負債を測り、決めた量を超えたらリファクタリングの Issue を 1 件起票する（`debt`。#5800）。
外す時機を過ぎたフィーチャートグルも数え、フラグごとに起票する（`flag_debt`。#6710）。サブリポジトリでは、メインリポジトリの設定が負債の測定を選んでいなければ、どちらも測らず起票しない（#7103）。

承認を版上げの PR で取る設定では、CI の後・マージの前に人の承認を待つ（`ApprovalWaiting`。#5851・#6065・#6011）。版上げの PR が開発の
ブランチから本番ブランチへ入る設定（`merge_base_branch`・`release_branch`）ではフェーズによらず、`trunk` では承認が必要なリポジトリだけで待つ。承認を求めた PR と先頭を記録（`release-approval.json`）に残し、`approve` が渡されても
先頭が変わっていれば承認にせず、もう一度承認を求める。マージは承認した先頭を `expect_head` にして送る。
人が要望で版上げの承認を求めていれば（`ask_approval`）、承認を求めない設定でも同じ所で待つ（#7037）。
承認を GitHub のレビューで取る設定（`approval.via: review`）はレビューを、人がマージする設定（`merge.actor: human`）は人のマージを待ち、
どちらも次の実行が GitHub を読み直して続ける（`on_github`。#6011）。

版番号のファイルを持たず（`version_store.kind` が `none`）バージョンが日付と時刻の `trunk` のリポジトリ（`tags_commit`）は、版上げの PR を
作らない。出すコミットを選んで固定し、承認の後にそのコミットへタグと GitHub Release を作る（`_release_commit`。#6982）。
コミットは `--commit` で渡す。渡さなければ、必須のチェックがすべて通った最も新しいコミットを選ぶ（`_pick_commit`。#7020）。
どちらも、動いているチェックは終わるのを待ってから決める（`_check_reader`）。選ぶとき、最も新しいコミットのチェックの結果が足りないだけなら、
設定 `release.ci.workflow` の CI を起動して待つ（`_pass_ci`。#7372）。

ロックを取ってから終わるまで、今のステップ・PR・始めた時刻を `--status` が読む記録に残す（`release_progress`。#7043）。
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import Any, Optional, TypeVar

import tenacity

from ndf.adapters import ci, git, github, github_create, github_merge
from ndf.adapters.github_pulls import pull_url
from ndf.adapters.publish import Publisher
from ndf.contracts import limits
from ndf.core import branch_strategy, places, pull_setting
from ndf.core.sub_repository import read_rule
from ndf.domains.ask import approval_proof
from ndf.domains.project import measure_ci
from ndf.domains.release import assemble, forms_decide, gather, included_decide, materials_decide, names_decide, ndf_settings, notes_decide
from ndf.domains.release import record_decide, trusted_steps, version_decide, version_store
from ndf.domains.release.workspace import AssembleError
from ndf.domains.run import (
    check_waits,
    debt,
    debt_audit,
    deploys,
    design_judge,
    design_rows,
    destination,
    flag_debt,
    gate,
    lock,
    on_github,
    pull_marks,
    release_checks,
    release_ci,
    release_progress,
    report,
    step_settings,
    trackers,
    transient,
)
from ndf.domains.worktree import repo as worktrees

T = TypeVar("T")
# 版上げの PR の承認の記録（`ndf run` の記録の保存先に置く）
APPROVAL_FILE = "release-approval.json"
# 人が要望で、次の版上げの承認を求めたことを示すファイル（同じ保存先に置く。#7037）
ASKED_FILE = "release-approval-asked"
# 負債を測らなかった理由（`skipped`）
UNCHOSEN = "メインリポジトリの設定（queue.sub_patrols）が、このサブリポジトリの負債の測定を選んでいないので、測らず起票しない"


def ask_approval(folder: Path) -> None:
    """次の版上げに、設定によらず人の承認を求めるファイルを残す（`folder` は `ndf run` の記録の保存先）。動いている版上げも、マージの直前に読む。"""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ASKED_FILE).touch()


def withdraw(hub: github.GitHub, folder: Path, pull: str) -> None:
    """承認を待つ版上げを取り下げる（#7280）。版上げの PR `pull`（URL。作らない形なら空）を閉じ、承認を待つ記録（固定したコミットも）を消す。
    次の版上げは、その時の先頭から PR かコミットを選び直し、もう一度承認を求める。`folder` は `ndf run` の記録の保存先。2 度呼んでもよい。"""
    if pull:
        hub.close_pull(int(pull.rsplit("/", 1)[1]))
    (folder / APPROVAL_FILE).unlink(missing_ok=True)


class ReleaseError(Exception):
    """バージョンを出せなかった。原因を直して同じコマンドを実行し直すと、続きから進む。"""


class ApprovalWaiting(ReleaseError):
    """版上げの PR の本番へのマージの承認を待つ。`approval` は何を承認するかと読む材料、`refused` は渡された承認を受けなかった理由。"""

    def __init__(self, approval: dict[str, Any], refused: Optional[str] = None):
        github_note = approval.get(on_github.KEY)
        where = approval["pr"] or approval.get("commit")  # PR を作らない形は、タグを作るコミットを挙げる
        waits = f"{approval['what']}の承認を待っている: {where}" if github_note is None else github_note["how"]
        super().__init__(waits if refused is None else f"{refused}。{waits}")
        self.approval = approval


@dataclass(frozen=True)
class _Run:
    """1 回のリリースで使うもの。`tip` は版上げの PR の元になるブランチの先頭、`source` はその元になるブランチ、`target` は PR の宛て先、`unit` はバージョンを上げるユニット、`held` は版上げのロック（読むだけなら None）。

    元と宛て先はリリース方式（`release_strategy`）が決める（`branch_strategy.route_of`。`merge_base_branch` と `release_branch` は
    base → production、ほかは production → production）。`release_branch` の経路の元は、選んだスプリントを集める本番ブランチだが、
    `ndf run` は Issue の PR を base へ入れるので、base の先頭を元にする（#6009）。"""

    git: git.Git
    hub: github.GitHub
    remote: str
    tip: str
    source: str
    target: str
    strategy: branch_strategy.Strategy
    unit: version_store.Unit
    held: Optional[lock.Held]

    def keep_lock(self) -> None:
        """版上げのロックの期限を延ばす（`_extend_lock`）。"""
        _extend_lock(self.held)

    @property
    def formats(self) -> names_decide.NameFormats:
        return names_decide.formats_of(self.strategy.section["release"])

    def store(self, root: Path) -> version_store.VersionStore:
        return version_store.load(root, self.strategy, self.hub.repo)


def release(level: str, repo: Path, runs: Sequence[Mapping[str, Any]] = (), approve: bool = False, commit: Optional[str] = None) -> dict:
    """版上げの PR の元になるブランチの先頭から `level`（patch・minor・major）の幅でバージョンを出し、バージョン・PR の URL・Release の URL を返す。

    `runs` は `ndf run` の記録の集計（`report.rows`）。入った Issue の時間と費用の中央値を PR の本文に載せる。
    `approve` は利用者の承認の回答。承認を待つ設定で、待っていた PR と先頭が今と同じときだけ承認として記録する。
    `commit` は出すコミット。版上げの PR を作らない形（`tags_commit`）だけが受け取る（#7020）。"""
    with lock.hold_release(repo) as held, release_progress.recording(places.prepare("ndf-run", repo), level):
        return _on_transient(held, lambda: _release_locked(level, held, repo, runs, approve, commit))


def _at_step(run: _Run, step: str, **facts: Any) -> None:
    """版上げのステップが `step` へ進んだことを、`--status` が読む記録に残す。`facts` は分かった `pr`・`version`（`release_progress`）。"""
    release_progress.note_moved(places.resolve("ndf-run", run.git.workdir()), step=step, **facts)


def _on_transient(held: lock.Held, call: Callable[[], T]) -> T:
    """`call` を行い、一時的な失敗（`transient.is_transient`）なら上限の設定の間隔を置いてやり直す。承認の待ちとほかの失敗は、やり直さずに上げる。
    待つたびに版上げのロックを延ばす。回数を使い切れば最後の失敗を上げる。"""

    def nap(seconds: float) -> None:
        time.sleep(seconds)
        _extend_lock(held)

    def told(state: tenacity.RetryCallState) -> None:
        failed = state.outcome.exception() if state.outcome is not None else None
        print(f"版上げの一時的な失敗なので、続きからやり直す（{state.attempt_number} 回目の失敗）: {failed!r}", file=sys.stderr, flush=True)

    return tenacity.Retrying(
        retry=tenacity.retry_if_exception(transient.is_transient),
        stop=tenacity.stop_after_attempt(int(limits.value(transient.LIMIT, "attempts"))),
        wait=tenacity.wait_fixed(limits.value(transient.LIMIT, "interval")),
        sleep=nap,
        before_sleep=told,
        reraise=True,
    )(call)


def _extend_lock(held: Optional[lock.Held]) -> None:
    """版上げのロック `held` の期限を延ばす（読むだけで None なら何もしない）。一時の失敗なら期限が切れるまでやり直して待つ（`Held.keep`。#7457）。
    別のマシンに取り直されていれば、延ばせなければ、続けずに止まる。"""
    if held is None:
        return
    try:
        kept = held.keep()
    except (lock.LockError, git.GitError) as exc:
        raise ReleaseError(f"版上げのロックを延ばせないので進めない: {exc}") from exc
    if not kept:
        raise ReleaseError("版上げのロックを別のマシンが取り直した（期限が切れていた）。そのマシンが続きを進める")


def _release_locked(
    level: str, held: lock.Held, repo: Path, runs: Sequence[Mapping[str, Any]], approve: bool, commit: Optional[str]
) -> dict:
    """版上げのロックを持って、GitHub から読んだ続きの位置から出す。待ちの前後ごとにロックを延ばす。"""
    run = _start_run(repo, held)
    if tags_commit(run.strategy):
        return _release_commit(run, level, approve, commit)
    if commit is not None:
        raise ReleaseError(
            "出すコミット（--commit）を渡せるのは、版上げの PR を作らない形（版番号のファイルを持たない日付と時刻の trunk）だけである"
        )
    if _sync_back(run):
        run = _start_run(repo, held)  # 前の実行が戻さずに止まった版上げを、起点の先頭に含める
    _at_step(run, release_progress.OPEN_PR)
    store = run.store(run.git.workdir())
    current = _current_version(run, store)
    version, pull = current, _pull(run, current)
    released = _release_url(run, current)
    if pull is None or not pull.merged or released is not None:
        version, pull = _next_pull(run, current, level)
        if pull is None:
            numbers = _pulls_since(run, store)
            if not numbers and released is not None:
                last = _pull(run, current)
                release_checks.move_on_release(_tracker(run), current)  # 確認を移さずに止まった実行の続き
                _at_step(run, release_progress.WAIT_DEPLOY, version=current, pr=None if last is None else last.number)
                _await_deploys(run, last)  # デプロイが落ちて止まった実行の続きを、出し終えたことにしない
                return _released_row(run, current, last, released)
            pull = _open_bump_pull(run, version, numbers, report.release_note(runs, numbers))
    if not pull.merged:
        _at_step(run, release_progress.WAIT_CI, version=version, pr=pull.number)
        _gather_checks(run, version)
        run.keep_lock()
        _await_ci(run, pull)
        run.keep_lock()
        asked = _asked_file(run).is_file()  # 承認の確認より後に届いた求めは、消さずに次の版上げへ残す
        _hold_for_approval(run, level, version, pull, approve)
        _at_step(run, release_progress.MERGE)
        pull = _land_pull(run, pull, version, run.strategy.merge_commit)
        if asked:
            _asked_file(run).unlink(missing_ok=True)
    _at_step(run, release_progress.PUBLISH, version=version, pr=pull.number)
    release_checks.move_on_release(_tracker(run), version)
    run.keep_lock()
    released = _await_release(run, version, pull)
    run.keep_lock()
    _at_step(run, release_progress.WAIT_DEPLOY)
    _await_deploys(run, pull)
    run.keep_lock()
    row = {**_released_row(run, version, pull, released), "debt": _debt_row(run, version, pull)}
    _sync_back(run)
    return row


def tags_commit(strategy: branch_strategy.Strategy) -> bool:
    """版上げの PR を作らず、確かめたコミットへタグと GitHub Release を作る形か（#6982）。版番号のファイルを持たず
    （`version_store.kind` が `none`）、バージョンが日付と時刻で、`trunk` のリポジトリである。書くバージョンが無いので、版上げの PR を作らない。"""
    return strategy.release_strategy == "trunk" and not strategy.has_version_number and strategy.version_form == version_decide.DATETIME


def _release_commit(run: _Run, level: str, approve: bool, commit: Optional[str]) -> dict:
    """出すコミットを固定して承認を取り、承認の後にそのコミットへタグと GitHub Release を作る（`tags_commit` の形。#6982）。

    出すコミットは、渡された `commit`、承認を待つ記録のコミット、`_pick_commit` が選んだものの順に決める（#7020）。固定したコミットは
    記録に残し、待つ間に元の先頭が進んでも、次の実行はそのコミットを続ける（聞き直さない）。違う `commit` を渡されたら、承認を取り直す。
    必須のチェックが通っていなければ承認を求めない。同じバージョンのタグが別のコミットにあれば、上書きせずに止まる。
    タグは強制せずに送るので、間に別の実行が同じ名前のタグを作っても上書きしない。
    承認が必要かは、選んだコミットでなく元の先頭の設定で決める（承認を求める前の古いコミットを選んで、承認を抜けられないようにする）。

    この形には人のマージも GitHub のレビューも無いので、`merge.actor: human` と `approval.via: review` は設定の規則（R13）が禁じ、
    ここでも見つけたら何も作らずに止まる（人の承認の経路を経ずに本番へ出さない）。"""
    _refuse_human_route(run)
    path = places.prepare("ndf-run", run.git.workdir()) / APPROVAL_FILE
    held = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    tags = gather.RemoteTags(run.git, run.remote).names()
    last = names_decide.highest_tag(run.formats, run.unit.name, tags)
    last_tag = None if last is None else last[0]
    wanted = commit if commit is not None else held.get("commit")
    _at_step(run, release_progress.WAIT_CI)  # 版上げの PR を作らないので、出すコミットの CI の待ちから始まる
    head, chosen = _pick_commit(run, last_tag) if wanted is None else (run, _checked_commit(run, str(wanted), last_tag))
    run = replace(head, tip=chosen)
    run.keep_lock()
    version = _next_version(run, "", level)
    _at_step(run, release_progress.WAIT_CI, version=version)
    tag, tagged = _commit_tag(run, version, tags)
    released = _release_url(run, version)
    if released is not None:  # 作った後に止まった実行の続き
        path.unlink(missing_ok=True)
        return {"version": version, "pr": "", "release": released, "commit": chosen}
    asked = _asked_file(run).is_file()
    accepted, refused = _accepted(run, held, held.get("commit") == chosen, approve)
    if _guarded(head) and not accepted:
        raise ApprovalWaiting(_hold_commit(run, path, level, version, tag, head.tip), refused)
    _at_step(run, release_progress.PUBLISH, version=version)
    # 作っている途中で止まっても、次の実行が同じコミットの続きから進む
    path.write_text(json.dumps({"commit": chosen, "approved": True}) + "\n", encoding="utf-8")
    if tagged is None:
        run.git.run("push", "--quiet", run.remote, f"{run.tip}:{git.TAGS}{tag}")
    body = "\n\n".join(n.block for n in _change_notes(run, version, _pulls_since(run, run.store(run.git.workdir()))))
    made = run.hub.rest("POST", f"/repos/{run.hub.repo}/releases", {"tag_name": tag, "name": f"{run.unit.name} v{version}", "body": body})
    path.unlink(missing_ok=True)
    if asked:
        _asked_file(run).unlink(missing_ok=True)
    return {"version": version, "pr": "", "release": str(made["html_url"]), "commit": chosen}


def left_out(repo: Path, commit: str, pulls: Mapping[int, int]) -> list[int]:
    """Issue の番号 → PR の番号 `pulls` のうち、PR のマージが出したコミット `commit` の履歴に含まれない Issue の番号（#7020）。

    コミットの題でなく、GitHub が返すマージのコミットで見る（題から PR を読めないマージを、含まれたと取り違えない）。"""
    main_dir, remote = git.Git(repo).main_and_remote()
    repo_git = git.Git(main_dir)
    hub = github.GitHub(repo_git.remote_repo(remote), github.client())
    merges = {number: repo_git.commit_or_none(hub.pull(pr).merge_sha) for number, pr in pulls.items()}
    return [number for number, sha in merges.items() if sha is None or not repo_git.is_ancestor(sha, commit)]


def _pick_commit(run: _Run, last_tag: Optional[str]) -> tuple[_Run, str]:
    """元の先頭と、前の Release（タグ `last_tag`）より新しいコミットのうち、必須のチェックがすべて通った最も新しいもの（#7020）。
    無ければ、設定の CI を起動して通す（`_pass_ci`）か、無い理由を添えて `ReleaseError`。見るのは本番ブランチの first-parent の履歴だけで、PR の側のコミットは選ばない。
    チェックが動いているコミットは、終わるのを待ってから決める。待たずに古い方へ進むと、マージした直後の変更を落として出すためである。"""
    span = run.tip if last_tag is None else f"{git.TAGS}{last_tag}..{run.tip}"
    count = int(limits.value("run.release-pick", "count"))
    newer = run.git.run("rev-list", "--first-parent", f"--max-count={count}", git.END_OF_OPTIONS, span).split()
    since = "" if last_tag is None else f"前の Release（{last_tag}）より新しい "
    if not newer:
        raise ReleaseError(f"{since}{run.target} のコミットが無いので、出すものが無い")
    read, found = _check_reader(run), []
    for sha in newer:
        found.append(read(sha))
        if found[-1].passed:
            return run, sha
    stopped = (
        f"{since}{run.target} のコミットを新しい順に {len(newer)} 件見たが、必須のチェックがすべて通ったものが無い"
        f"（最も新しい {newer[0][:12]} は {found[0].note}）。CI を通してから実行し直すか、出すコミットを --commit で渡す"
    )
    if run.strategy.ci_workflow is None or not found[0].only_missing:
        raise ReleaseError(stopped)
    run = _pass_ci(run, run.strategy.ci_workflow, stopped)
    return run, run.tip


def _pass_ci(run: _Run, workflow: str, stopped: str) -> _Run:
    """元の先頭で CI のワークフロー `workflow` を 1 回だけ起動し（起動済みならその実行を）待って、チェックの通ったコミットを先頭にした `run` を
    返す（#7372）。起動を断られたら、起動しないときの停止理由 `stopped` に GitHub の回答を足して止まる。

    待つ上限（`test-run.ci-wait`）は、起動の前の待ちと分けて起動の時点から数え、後のチェックの読み直しと分け合う。"""
    run.keep_lock()
    try:
        waited = release_ci.wait_run(run.hub, workflow, run.target, run.tip, limits.seconds("test-run.ci-wait"))
    except release_ci.Refused as exc:
        raise ReleaseError(f"{stopped}。ワークフロー {workflow} を起動できなかった: {exc}") from exc
    run.keep_lock()
    if waited.unfinished is not None:
        raise ReleaseError(waited.unfinished)
    run = _at_tip(run, waited.commit)
    if not (checks := _check_reader(run, waited.started)(run.tip)).passed:
        raise ReleaseError(
            f"CI は終わったが、コミット {run.tip[:12]} の必須のチェックが通っていない: {checks.note}。CI の実行: {waited.url}"
        )
    return run


def _at_tip(run: _Run, commit: str) -> _Run:
    """元の先頭を `commit` にし、そのコミットの設定を読み直した `run`。起動の直前に本番ブランチが進んでいれば、CI が確かめたのは
    選んだときの先頭でなく `commit` である（#7372）。"""
    if commit == run.tip:
        return run
    gather.fetch(run.git, run.remote, run.target)
    if _in_history(run, commit, f"{run.remote}/{run.target}") is None:
        raise ReleaseError(f"CI が確かめたコミット {commit[:12]} は本番ブランチ {run.target} に含まれない")
    moved = replace(run, tip=commit, strategy=branch_strategy.load_at_commit(run.git, commit))
    _refuse_human_route(moved)
    return moved


def _in_history(run: _Run, wanted: str, tip: str) -> Optional[str]:
    """`tip` の first-parent の履歴にあるコミット `wanted` の完全な SHA。無ければ None。"""
    sha = run.git.commit_or_none(wanted)
    return sha if sha in run.git.run("rev-list", "--first-parent", git.END_OF_OPTIONS, tip).split() else None


def _checked_commit(run: _Run, wanted: str, last_tag: Optional[str]) -> str:
    """渡されたか記録に残したコミット `wanted` の完全な SHA。本番ブランチに含まれない・前の Release（タグ `last_tag`）より古い・必須のチェックが
    通っていないなら、理由を添えて `ReleaseError`（#7020）。

    含まれるかは first-parent の履歴で見る。PR の側のコミットは PR のチェックが通っているが、本番ブランチのほかの変更を欠くためである。"""
    sha = _in_history(run, wanted, run.tip)
    if sha is None:
        raise ReleaseError(f"コミット {wanted} は本番ブランチ {run.target} に含まれない（PR の側のコミットでなく、マージのコミットを渡す）")
    if last_tag is not None:
        shipped = run.git.rev_parse(f"{git.TAGS}{last_tag}")
        if sha != shipped and run.git.is_ancestor(sha, shipped):
            raise ReleaseError(f"コミット {sha[:12]} は前の Release（{last_tag}）より古いので出さない。出すコミットを --commit で渡し直す")
    if not (checks := _check_reader(run)(sha)).passed:
        raise ReleaseError(f"コミット {sha[:12]} の必須のチェックが通っていない: {checks.note}")
    return sha


def _check_reader(run: _Run, started: Optional[float] = None) -> Callable[[str], release_ci.Checks]:
    """コミットの必須のチェックと、設定 `release.ci.checks` のチェック（#7372）を、動いていれば終わるのを待って読む関数（`release_ci.check_reader`）。"""
    required = measure_ci.required_contexts(run.hub.branch_rules(run.target)) + run.strategy.ci_checks
    return release_ci.check_reader(run.hub, required, limits.seconds("test-run.ci-wait"), started)


def _refuse_human_route(run: _Run) -> None:
    """人のマージ（`merge.actor: human`）かレビューでの承認（`approval.via: review`）の設定なら、何も作らずに止まる（`_release_commit`）。"""
    if run.strategy.merge_actor == "human" or run.strategy.approval_via == "review":
        raise ReleaseError(
            "版上げの PR を作らない形は、人のマージ（merge.actor: human）とレビューでの承認（approval.via: review）に対応しない。"
            "承認の経路を守るため、タグも GitHub Release も作らずに止める"
        )


def _commit_tag(run: _Run, version: str, tags: frozenset[str]) -> tuple[str, Optional[str]]:
    """`_release_commit` が作るタグの名前と、そのタグが既に指すコミット（リモートのタグ `tags` に無ければ None）。
    タグの書式か GitHub Release の設定が無いか、同じタグが別のコミットにあれば、何も作らずに止まる。"""
    tag = run.formats.tag_of(run.unit.name, version)
    if tag is None or not forms_decide.facts_of(run.strategy.section, run.strategy.production).github_release:
        raise ReleaseError("版上げの PR を作らない形は、タグの書式（release.tag）と GitHub Release（release.github_release）の設定が必要")
    tagged = run.git.rev_parse(f"{git.TAGS}{tag}") if tag in tags else None
    if tagged is not None and tagged != run.tip:
        raise ReleaseError(f"v{version} のタグ {tag} が別のコミット {tagged[:12]} に既にある。上書きせずに止める")
    return tag, tagged


def _accepted(run: _Run, held: Mapping[str, Any], same: bool, approve: bool) -> tuple[bool, Optional[str]]:
    """承認を待つ記録 `held` を承認済みとするかと、渡された承認 `approve` を受けない理由（本人の回答の証拠が無い。#7162）。
    `same` は、記録の対象が今の対象と同じか。"""
    if not same or held.get("approved") or not approve:
        return same and bool(held.get("approved")), None
    refused = approval_proof.approval_refusal(run.hub.repo, None, held.get("head") or held.get("commit"), approval_proof.RELEASE_NAME)
    return refused is None, refused


def _hold_commit(run: _Run, path: Path, level: str, version: str, tag: str, head: str) -> dict[str, Any]:
    """`head` は元の先頭で、材料に、まだ出さない変更の件数を載せるのに使う（#7020）。固定したコミットと承認の材料を承認を待つ記録（`path`）に残し、材料を返す（`_release_commit`）。"""
    material = _release_material(run, version, gate.Landing("", run.tip, run.target), report.issue_records(path.parent))
    commit = f"https://github.com/{run.hub.repo}/commit/{run.tip}"
    material |= {"commit": commit, "into": f"承認すると {run.tip[:12]} に {tag} のタグと GitHub Release を作り、本番へ反映され得る"}
    material["unreleased"] = _unreleased_note(run, head)
    waiting = {"commit": run.tip, "approved": False, "level": level, "approval": material}
    path.write_text(json.dumps(waiting, ensure_ascii=False) + "\n", encoding="utf-8")
    return material


def _unreleased_note(run: _Run, head: str) -> str:
    """選んだコミット（`run.tip`）と元の先頭 `head` の差（まだ出さない変更の件数）の 1 行。"""
    commits = len(run.git.run("rev-list", "--first-parent", f"{run.tip}..{head}").split())
    if not commits:
        return f"選んだ {run.tip[:12]} は {run.target} の先頭で、まだ出さない変更は 0 件"
    pulls = len(gather.included(run.git, run.tip, head, run.strategy.production, run.formats))
    return (
        f"{run.target} の先頭 {head[:12]} は選んだ {run.tip[:12]} より進んでいて、まだ出さない変更は PR {pulls} 件（コミット {commits} 件）"
    )


def next_versions(repo: Path) -> dict[str, str]:
    """バージョン種別ごとの、次に出るバージョン。何も書かず、版上げのロックも取らない。"""
    run = _start_run(repo, None)
    current = _current_version(run, run.store(run.git.workdir()))
    return {level: _next_version(run, current, level) for level in version_decide.LEVELS}


def _next_version(run: _Run, current: str, level: str) -> str:
    """次のバージョン。日付と時刻の形の設定では、幅によらず版上げの元になるブランチの先頭のコミットの時刻（日本時間）にする（#6422）。"""
    committed = gather.bump_time(run.git, run.strategy.version_form, run.tip)
    return version_decide.next_version(current, level, version_decide.PRODUCTION, committed)


def _next_pull(run: _Run, current: str, level: str) -> tuple[str, Optional[github.Pull]]:
    """次のバージョンとその版上げの PR（無ければ None）。日付と時刻の形の設定では、元の先頭が進んでもバージョンが変わるので、
    開いた版上げの PR があればそのバージョンを続ける（2 つ目の版上げの PR を作らない）。"""
    if run.strategy.version_form == version_decide.DATETIME:
        rows = run.hub.pages(f"/repos/{run.hub.repo}/pulls", {"state": "open", "base": run.target})
        opened = [run.hub.pull(int(r["number"])) for r in rows if run.formats.is_release_branch(str(r["head"]["ref"]))]
        own = [p for p in opened if not p.cross_repository]
        if own:
            return run.formats.version_of_branch(own[0].head_ref), own[0]
    version = _next_version(run, current, level)
    return version, _pull(run, version)


def remaining(repo: Path) -> list[str]:
    """出した版上げの残りの工程（本番ブランチを戻す・GitHub Release・デプロイ）。済んでいれば空。何も書かず、版上げのロックも取らず、待たない。

    `ndf supervisor` が、失敗した版上げの理由の PR が後からマージされたときに、失敗を消してよいかを確かめるのに使う（#6384）。"""
    run = _start_run(repo, None)
    left = [f"{run.target} を {run.strategy.base} へ戻す PR のマージ"] if _sync_due(run) else []
    current = _current_version(run, run.store(run.git.workdir()))
    pull = _pull(run, current)
    if pull is None or not pull.merged:
        return left
    if _release_url(run, current) is None:
        left.append(f"v{current} の GitHub Release")
    rows = deploys.awaited(run.strategy, bumped=True)
    return left + (deploys.undelivered(run.hub, run.git, run.remote, pull, rows, wait=False) if rows else [])


def pending(repo: Path) -> bool:
    """出していない変更（前のリリースの後に入った PR か、出した版上げの残りの工程）があるか。何も書かず、版上げのロックも取らない。

    `ndf supervisor` が、ほかのマシンが進めていた版上げのロックが外れた後に、続けて版上げを起動するかを決めるのに使う（#6648）。"""
    run = _start_run(repo, None)
    return bool(_pulls_since(run, run.store(run.git.workdir()))) or bool(remaining(repo))


def _start_run(repo: Path, held: Optional[lock.Held]) -> _Run:
    """版上げの PR の元と宛て先のブランチとタグを取得し、元の先頭の設定からバージョンを上げるユニット（`release.plugin`。無ければ先頭のユニット）を決める。"""
    main_dir, remote = git.Git(repo).main_and_remote()
    repo_git = git.Git(main_dir)
    declared = branch_strategy.load(repo)
    route = branch_strategy.route_of(declared)
    source = declared.base if route.collects_units else route.source
    if not route.release_pr or source is None:
        raise ReleaseError("この設定（approval.target が production_pr）は版上げの PR を作らない。スプリントの PR が本番の PR を兼ねる")
    for name in dict.fromkeys((source, route.target)):
        gather.fetch(repo_git, remote, name)
    gather.fetch_tags(repo_git, remote)
    tip = repo_git.rev_parse(f"{remote}/{source}")
    strategy = branch_strategy.load_at_commit(repo_git, tip)
    hub = github.GitHub(repo_git.remote_repo(remote), github.client())
    unit = release_unit(version_store.load(main_dir, strategy, hub.repo), strategy, repo_git, tip)
    return _Run(repo_git, hub, remote, tip, source, route.target, strategy, unit, held)


def release_unit(store: version_store.VersionStore, strategy: branch_strategy.Strategy, repo_git: git.Git, tip: str) -> version_store.Unit:
    """コミット `tip` の、バージョンを上げるユニット（`release.plugin`。無ければ先頭のユニット）。"""
    units = store.units_at(repo_git, tip)
    return next((u for u in units if u.name == strategy.release_plugin), units[0])


def _current_version(run: _Run, store: version_store.VersionStore) -> str:
    """今のバージョン。バージョンを持たない設定では、本番ブランチに入った版上げのコミットの題のうち最も大きいもの。"""
    if run.strategy.has_version_number:
        return store.read(run.git, run.tip, run.unit) or version_store.INITIAL
    subjects = gather.subjects(run.git, f"{run.remote}/{run.target}")
    return version_decide.highest(v for v in map(included_decide.released_version, subjects) if v is not None) or version_store.INITIAL


def _released_row(run: _Run, version: str, pull: Optional[github.Pull], released: str) -> dict:
    return {"version": version, "pr": pull_url(run.hub.repo, pull.number) if pull else "", "release": released}


def _pull(run: _Run, version: str) -> Optional[github.Pull]:
    """`version` のバージョンアップの PR（マージ済みか開いているもの）。"""
    branch = run.formats.branch_of(version)
    found = run.hub.pulls_by_head([branch])[branch]
    return next((p for p in found if not p.cross_repository and (p.merged or p.state == "open")), None)


def _release_url(run: _Run, version: str) -> Optional[str]:
    """`version` の GitHub Release の URL。まだ無ければ None、タグか Release を作らない設定なら待つものが無いので空。"""
    tag = run.formats.tag_of(run.unit.name, version)
    if tag is None or not forms_decide.facts_of(run.strategy.section, run.strategy.production).github_release:
        return ""
    try:
        return str(run.hub.rest("GET", f"/repos/{run.hub.repo}/releases/tags/{tag}")["html_url"])
    except github.GitHubError as exc:
        if exc.status != HTTPStatus.NOT_FOUND:
            raise
        return None


def _pulls_since(run: _Run, store: version_store.VersionStore) -> list[int]:
    """元になるブランチに入り、まだ出していない PR の番号。

    元が宛て先と同じ（`trunk` など）なら前のバージョンのタグから後、違えば（`merge_base_branch`・`release_branch`）前のリリースが
    含めた元のブランチのコミットから後（`_released_point`）。"""
    if run.source != run.target:
        since = _released_point(run, store)
    else:
        published = gather.RemoteTags(run.git, run.remote)
        since = gather.prev_releases(run.git, store, run.formats, [run.unit], run.tip, published)[run.unit.name]
    return gather.included(run.git, since, run.tip, run.strategy.production, run.formats)


def _released_point(run: _Run, store: version_store.VersionStore) -> str:
    """元のブランチのうち、前のリリース（本番ブランチの先頭のバージョンの版上げの PR）が含めた所。

    版上げの PR の先頭と元の先頭の merge-base である。版上げの PR を squash でマージした履歴や、本番ブランチを `-s ours` で
    戻した履歴では、本番ブランチの先頭から数えると、前のリリースより前に入った PR まで含めるためである（#6422）。
    前の版上げの PR が無い・先頭を取得できなければ、本番ブランチの先頭から数える。"""
    production = f"{run.remote}/{run.target}"
    head = run.git.rev_parse(production)
    shipped = store.read(run.git, production, run.unit) if run.strategy.has_version_number else _current_version(run, store)
    last = _pull(run, shipped) if shipped else None
    if last is None or not last.merged:
        return head
    try:
        return run.git.merge_base(gather.reachable_end(run.git, run.remote, last.number, last.head_sha), run.tip)
    except git.GitError:  # 前の版上げの PR の先頭が読めなければ、本番ブランチの先頭から数える
        return head


def _open_bump_pull(run: _Run, version: str, numbers: list[int], measured: str) -> github.Pull:
    """作業場所でバージョンを書き、設定の段階 `prepare` の手順が書いたファイルも入れてブランチを送り、変更点と設定の段階 `report` の
    手順の出力と実測を本文に載せた PR を作る。

    CD は本文の変更点を GitHub Release の本文にし、コミットの `Ndf-Notes` の値と違えば止まるので、同じブロックから両方を書く。
    `report` の手順は送った後の作業場所で流す（手順が書いたファイルをコミットに入れない）。"""
    branch, title = run.formats.branch_of(version), included_decide.RELEASE_TITLE.format(unit=run.unit.name, version=version)
    notes = _change_notes(run, version, numbers)
    path = worktrees.worktree_path(run.git.workdir(), f"run/release-v{version}")
    _remove_place(run, path)
    run.git.run("worktree", "add", "--quiet", "-B", branch, str(path), run.tip)
    try:
        _write_version(run, path, version)
        work = git.Git(path)
        work.run("add", "--all")
        _prepare(path, work, version)
        trailers = f"{record_decide.included_trailer(numbers)}\n{assemble.notes_trailers(notes)}"
        work.run("commit", "--quiet", "--allow-empty", "-m", f"{title}\n\n{trailers}")
        run.keep_lock()  # 設定の手順が長くかかっても、取り直したマシンの版上げの PR を上書きしない
        work.run("push", "--quiet", "--force", run.remote, f"HEAD:refs/heads/{branch}")
        reports = [ndf_settings.report_text(path, s, version) for s in ndf_settings.load(path).reports()]
    finally:
        _remove_place(run, path)
        run.git.attempt("branch", "-D", branch)
    body = f"{title}\n\n" + "\n\n".join([*(n.block for n in notes), *(r for r in reports if r), *([measured] if measured else [])])
    settings = partial(destination.project_at, run.git.workdir(), f"{run.remote}/{run.target}")
    number = int(github_create.create_pull(run.hub, branch, run.target, title, body, pull_setting.assignees(settings))["number"])
    pull_marks.put_on(lambda: run.hub, number, settings, pull_marks.OTHER, lambda text: print(text, file=sys.stderr, flush=True))
    return run.hub.pull(number)


def _change_notes(run: _Run, version: str, numbers: list[int]) -> Sequence[notes_decide.UnitNotes]:
    """含む PR `numbers` の本文から組んだ、`version` の変更点のブロック。"""
    bodies = tuple(notes_decide.PullBody(p.number, p.title, p.body) for p in gather.pull_facts(run.hub, numbers))
    return assemble.compose_notes([notes_decide.UnitInput(run.unit.name, version, bodies)], Publisher(run.hub)).notes


def _gather_checks(run: _Run, version: str) -> None:
    """`version` に含む PR の Issue に残った確認を、機会ごとの Issue に分けて起票する（#6453・#7065）。起票し終えていれば何もしない。
    分けた Issue は、版上げの PR のマージを検索の件数で待ってから確かめ始める。"""
    numbers = _pulls_since(run, run.store(run.git.workdir()))
    gate = f"is:pr is:merged head:{run.formats.branch_of(version)}"
    release_checks.gather_into(_tracker(run), version, gate, {f.number: f.body for f in gather.pull_facts(run.hub, numbers)})


def _write_version(run: _Run, path: Path, version: str) -> None:
    """`path` の保存先へバージョンを書き、リリースの設定（`.ndf/release.json`）の手順を流す。"""
    run.store(path).write(run.unit, version)
    for step in ndf_settings.load(path).for_stage(version_decide.PRODUCTION):
        ndf_settings.run_step(path, step, version)


def _prepare(path: Path, work: git.Git, version: str) -> None:
    """`path` で設定の段階 `prepare` の手順を流し、書いたファイルをインデックスへ載せる（#6834）。手順が落ちたか、手順の `writes` の外を
    変えたら、送らずに `ReleaseError`（`report` と違い、本文に載せて先へは進まない）。呼ぶ前に、バージョンの書き込みをインデックスへ載せておく。"""
    steps = ndf_settings.load(path).for_stage(ndf_settings.PREPARE)
    if not steps:
        return
    base = work.run("write-tree").strip()
    try:
        for step in steps:
            ndf_settings.run_step(path, step, version)
        work.run("add", "--all")
        changed = [c for c in work.run("diff", "--cached", "--name-only", "-z", "--no-renames", base).split("\0") if c]
        trusted_steps.require_declared(changed, [w for s in steps for w in s.writes])
    except (ndf_settings.StepFailed, AssembleError) as exc:
        raise ReleaseError(f"段階 prepare の手順で止めた（版上げの PR は作っていない）: {exc}") from exc


def _remove_place(run: _Run, path: Path) -> None:
    """バージョンアップの作業場所を外す（前の実行が途中で落ちて残したものも）。"""
    if path.exists():
        run.git.run("worktree", "remove", "--force", str(path))


def _approval_bots(run: _Run, pull: github.Pull) -> tuple[str, ...]:
    """PR `pull` のレビューの承認を数える bot の login（`approval.bots`）。

    版上げの元（`run.strategy`）でなく、PR の宛て先のブランチの設定から読む。開発のブランチで足した bot の承認で、本番へ出さないためである（#7047）。"""
    try:
        return branch_strategy.load_at_ref(run.git.workdir(), f"{run.remote}/{pull.base_ref}", run.git).approval_bots
    except branch_strategy.StrategyError:  # 宛て先に使える設定がまだ無ければ、bot を数えず人の承認を待つ
        return ()


def _held_on_github(run: _Run, pull: github.Pull, wait: str, version: Optional[str]) -> ApprovalWaiting:
    """PR `pull` の、GitHub の上の承認かマージ（`wait`）を待つ。`version` の版上げの PR なら承認の材料も見せる。None なら本番ブランチを戻す PR。"""
    bots = _approval_bots(run, pull) if wait == on_github.REVIEW else ()
    note = on_github.wait_note(wait, run.hub.repo, pull.number, pull.head_sha, bots=bots)
    if version is None:
        what = f"{run.target} を {pull.base_ref} へ戻す PR のマージ"
        return ApprovalWaiting({"what": what, "pr": note["url"], "head": pull.head_sha, on_github.KEY: note})
    records = report.issue_records(places.resolve("ndf-run", run.git.workdir()))
    return ApprovalWaiting({**_release_material(run, version, _landing(run, pull), records), on_github.KEY: note})


def _landing(run: _Run, pull: github.Pull) -> gate.Landing:
    return gate.Landing(pull_url(run.hub.repo, pull.number), pull.head_sha, run.target)


def _release_material(run: _Run, version: str, landing: gate.Landing, records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """`version` を本番へ出す承認の材料。含む PR は `run.tip` までに入ったもの。`ndf supervisor` は、人の回答が挙げたバージョンを `version` と照らす。"""
    numbers = _pulls_since(run, run.store(run.git.workdir()))
    unrecorded = _pull_checks(run, numbers, records)
    material = gate.release_material("本番へのリリース", landing, run.hub.repo, numbers, records, unrecorded)
    opened = step_settings.opened(run.git.workdir())
    if opened.feature(design_judge.FEATURE):
        material |= design_rows.release_rows(run.hub.repo, landing.head, numbers, records)
    if step_settings.settled_on_staging(opened):
        material = gate.with_staging(material, _staged_issues(run, numbers), _tracker(run).ref)
    return {"version": version, **material, "confirmations": release_checks.confirmations_note(_tracker(run), version)}


def _issues_closed_by(run: _Run, facts: Sequence[materials_decide.PullFact]) -> dict[int, list[dict[str, Any]]]:
    """PR ごとの、本文が閉じる Issue の番号・状態・本文（読めない Issue は落とす）。"""
    tracker = _tracker(run)
    linked = {f.number: tracker.closing_numbers(f.body) for f in facts}
    issues = tracker.rows_of(sorted({n for found in linked.values() for n in found}))
    return {pr: [issues[n] for n in found if n in issues] for pr, found in linked.items()}


def _pull_checks(run: _Run, numbers: Sequence[int], records: Sequence[Mapping[str, Any]]) -> dict[int, gate.Unrecorded]:
    """`ndf run` の記録の無い含む PR の、CI・本文と、本文が閉じる Issue の状態と本文（#6422）。"""
    recorded = {r["pr"] for r in records if r.get("pr") is not None}
    facts = gather.pull_facts(run.hub, [n for n in numbers if n not in recorded])
    closed = _issues_closed_by(run, facts)
    return {f.number: gate.Unrecorded(f.tally, f.body, closed[f.number]) for f in facts}


def _staged_issues(run: _Run, numbers: Sequence[int]) -> list[dict[str, Any]]:
    """含む PR が閉じる Issue（番号の順。重ねない）。検証環境での確認の証跡を読む（#6454）。"""
    found = {i["number"]: i for issues in _issues_closed_by(run, gather.pull_facts(run.hub, numbers)).values() for i in issues}
    return [found[n] for n in sorted(found)]


def _hold_for_approval(run: _Run, level: str, version: str, pull: github.Pull, approve: bool) -> None:
    """承認が必要なリポジトリの版上げの PR は、承認した先頭でなければ `ApprovalWaiting` で止まる。

    承認を待つ記録には、幅 `level` と承認の材料も残す。手で打った版上げの承認待ちも、`ndf supervisor` が承認の行に載せる（#6475）。

    ブランチが別の設定は承認の設定（`approval`）を必ず持つので、フェーズを見ない（`Strategy.production_approval`。#6065）。
    人がマージする設定では、マージが承認を兼ねるので、ここでは止めない（`_land_pull` が待つ）。"""
    if run.strategy.merge_actor == "human" or not _guarded(run):
        return
    if run.strategy.approval_via == "review":
        if not on_github.head_reviewed(run.hub, pull.number, pull.head_sha, bots=_approval_bots(run, pull)):
            raise _held_on_github(run, pull, on_github.REVIEW, version)
        return
    folder = places.prepare("ndf-run", run.git.workdir())
    path = folder / APPROVAL_FILE
    held = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    same = (held.get("pr"), held.get("head")) == (pull.number, pull.head_sha)
    accepted, refused = _accepted(run, held, same, approve)
    if accepted:
        path.write_text(json.dumps({**held, "approved": True}) + "\n", encoding="utf-8")
        return
    material = _release_material(run, version, _landing(run, pull), report.issue_records(folder))
    if held.get("pr") == pull.number and not same:
        material["reask"] = f"承認を求めた {str(held['head'])[:12]} の後に版上げの PR の先頭が {pull.head_sha[:12]} に変わった"
    waiting = {"pr": pull.number, "head": pull.head_sha, "approved": False, "level": level, "approval": material}
    path.write_text(json.dumps(waiting, ensure_ascii=False) + "\n", encoding="utf-8")
    raise ApprovalWaiting(material, refused)


def _asked_file(run: _Run) -> Path:
    return places.resolve("ndf-run", run.git.workdir()) / ASKED_FILE


def _guarded(run: _Run) -> bool:
    """本番へ出す前に承認が必要か。人が要望で求めた（`ask_approval`）か、元の先頭の設定が求める（`destination.production_guarded`）。"""
    if _asked_file(run).is_file():
        return True
    try:
        project = destination.project_at(run.git.workdir(), run.tip)
    except destination.Failed as exc:  # 読めない設定を「承認なし」と取り違えない
        raise ReleaseError(str(exc)) from exc
    return destination.production_guarded(project)


def _await_ci(run: _Run, pull: github.Pull) -> None:
    """PR の先頭のコミットの必須のチェックが通るまで待つ。通らなければ `ReleaseError`。"""
    required = measure_ci.required_contexts(run.hub.branch_rules(pull.base_ref))
    if not required:
        return
    watch = ci.Watch(ci.watch_head(run.hub, pull.head_sha, required, []), limits.seconds("test-run.ci-wait"))
    reading = watch.run().reading
    if reading.verdict != ci.Verdict.PASSED:
        raise ReleaseError(f"#{pull.number} の CI が通らない: {release_ci.note_of(reading)}")


def _land_pull(run: _Run, pull: github.Pull, version: Optional[str], method: str) -> github.Pull:
    """マージを送り、マージキューがあれば入るまで待って、マージ済みの PR を返す。`version` は版上げの PR のバージョン（本番ブランチを
    戻す PR なら None）。`method` はマージの方式（版上げの PR は設定の `merge.commit`。省いて許された方式の先頭の squash を選ぶと、
    本番ブランチと開発のブランチの履歴が切れ、戻す PR が衝突する。#6400）。

    人がマージする設定と、レビューの承認が足りない PR では、マージせずに `ApprovalWaiting`。必須のチェックが待機か実行中で断られたら、
    CI を待つ時間まで待って送り直し、待つ間の理由を `ndf supervisor --status` へ残す（`check_waits`。#6822）。"""
    if run.strategy.merge_actor == "human":
        raise _held_on_github(run, pull, on_github.MERGE, version)
    try:
        tell = check_waits.teller(places.prepare("ndf-run", run.git.workdir()), check_waits.RELEASE)
        outcome = on_github.send_merge(run.hub, pull, method, limits.seconds("test-run.ci-wait"), tell)
    except on_github.ReviewMissing as short:
        raise _held_on_github(run, pull, on_github.REVIEW, version) from short
    if not outcome.merged and outcome.kind != github_merge.MERGE_QUEUE_PENDING:
        raise ReleaseError(f"#{pull.number} をマージできない: {outcome.detail}")

    def landed() -> Optional[github.Pull]:
        queued = run.hub.in_merge_queue(pull.number)  # PR より先に読む（間にマージされても、外れたと読み違えない）
        now = run.hub.pull(pull.number)
        if not now.merged and not queued:
            raise ReleaseError(f"#{pull.number} がマージされずにマージキューから外れた")
        return now if now.merged else None

    return _wait_until_made(landed, limits.seconds("test-run.ci-wait"), f"#{pull.number} のマージ")


def _sync_back(run: _Run) -> bool:
    """本番ブランチを開発のブランチへ戻す PR をマージする。戻したら真、戻す必要が無ければ偽。

    方式は merge commit にする（squash・rebase では祖先の関係が切れ、次の版上げの PR が衝突する）。マージキューがあればその方式に従う。"""
    if not _sync_due(run):
        return False
    base = run.strategy.base
    _at_step(run, release_progress.SYNC_BACK)
    run.keep_lock()
    pull = _sync_pull(run, base)
    try:
        try:
            _merge_sync(run, pull)
        except ApprovalWaiting:
            raise
        except ReleaseError:
            # 並んだ別の実行が先にマージしたか、本番ブランチが進んで PR の先頭が動いたときだけ、1 度だけ続ける
            now = run.hub.pull(pull.number)
            if now.base_ref != base or (not now.merged and now.head_sha == pull.head_sha):
                raise
            if not now.merged:
                _merge_sync(run, now)
    except ApprovalWaiting:
        raise
    except ReleaseError as exc:
        where = pull_url(run.hub.repo, pull.number)
        raise ReleaseError(f"{run.target} を {base} へ戻せない（{where}。直して同じコマンドを実行し直すと続きから進む）: {exc}") from exc
    return True


def _sync_due(run: _Run) -> bool:
    """本番ブランチを開発のブランチへ戻す必要があるか（戻すリリース方式で、本番ブランチの先頭が開発のブランチに入っていない）。"""
    base = run.strategy.base
    if not branch_strategy.route_of(run.strategy).sync or base == run.target:
        return False
    for name in (run.target, base):
        gather.fetch(run.git, run.remote, name)
    return not run.git.is_ancestor(f"{run.remote}/{run.target}", f"{run.remote}/{base}")


def _merge_sync(run: _Run, pull: github.Pull) -> None:
    """戻す PR の CI を待ち、ロックを延ばしてから merge commit でマージする。"""
    _await_ci(run, pull)
    run.keep_lock()
    _land_pull(run, pull, None, github.MERGE_COMMIT)


def _sync_pull(run: _Run, base: str) -> github.Pull:
    """本番ブランチを `base` へ戻す開いた PR。無ければ作り、並んだ別の実行が先に作っていればそれを使う。"""
    found = run.hub.open_pulls_of_head(run.target, 1, base)
    if found:
        return found[0]
    title = included_decide.SYNC_TITLE.format(production=run.target, base=base)
    settings = partial(destination.project_at, run.git.workdir(), f"{run.remote}/{base}")
    try:
        made = github_create.create_pull(run.hub, run.target, base, title, "", pull_setting.assignees(settings))
        return run.hub.pull(int(made["number"]))
    except github.GitHubError as exc:
        found = run.hub.open_pulls_of_head(run.target, 1, base) if exc.status == HTTPStatus.UNPROCESSABLE_ENTITY else []
        if not found:
            raise
        return found[0]


def _await_release(run: _Run, version: str, pull: github.Pull) -> str:
    """CD が `version` の GitHub Release を作るまで待ち、その URL を返す。CD の実行が失敗していれば待たずに止まる。"""
    cd = run.strategy.section["release"]["cd"]

    def made() -> Optional[str]:
        found = _release_url(run, version)
        if found is None and cd is not None:
            runs = run.hub.workflow_runs(cd["workflow"], pull.base_ref, pull.merge_sha)
            if runs and runs[0]["conclusion"] in ci.FAILING:
                raise ReleaseError(f"CD が失敗した。原因を直して実行し直す: {runs[0]['html_url']}")
        return found

    return _wait_until_made(made, limits.seconds("release-record.cd-wait"), f"{run.unit.name} v{version} の GitHub Release")


def _await_deploys(run: _Run, pull: Optional[github.Pull]) -> None:
    """版上げの PR のマージで動く、設定のデプロイの結果を待つ。通らなければ止まる。マージ済みの PR が無ければ何もしない。"""
    rows = deploys.awaited(run.strategy, bumped=True)
    if pull is None or not pull.merged or not rows:
        return
    left = deploys.undelivered(run.hub, run.git, run.remote, pull, rows)
    if left:
        raise ReleaseError(f"#{pull.number} は {pull.base_ref} へマージしたが、デプロイを確かめられない: {' / '.join(left)}")


def _debt_row(run: _Run, version: str, pull: github.Pull) -> dict[str, Any]:
    """出した後の負債の測定（`_check_debt`・`_check_flags`）の結果。サブリポジトリでは、計画が残した
    決まり（`read_rule`。メインリポジトリの設定）が負債の測定を選んでいなければ、測らず起票もしない（#7103・#7270）。

    バージョンは出し済みなので、決まりを読めなくても止めずに理由を返す。"""
    try:
        if read_rule(places.resolve("ndf-run", run.git.workdir())) is False:
            return {"skipped": UNCHOSEN}
    except (OSError, ValueError) as exc:
        return {"error": f"サブリポジトリかを読めないので測らない: {exc}"}
    return {**_check_debt(run, version, pull), **_check_flags(run, version, pull)}


def _check_debt(run: _Run, version: str, pull: github.Pull) -> dict[str, Any]:
    """前のバージョンから `version`（版上げの PR のマージ）までの負債を測り、超えたらリファクタリングの Issue を起票する。測ったマージを測りの記録に残す。

    バージョンは出し済みなので、測れなくても止めずに理由を返す。前のバージョンが分からなければ測らず、起票もしない（#6682）。"""
    try:
        gather.fetch(run.git, run.remote, run.target)
        until, published = pull.merge_sha, gather.RemoteTags(run.git, run.remote)
        store = run.store(run.git.workdir())
        since = gather.measured_prev(run.git, store, run.formats, run.unit, f"{until}^1", published)
        if since is None:
            return {"skipped": debt.UNKNOWN_PREV}
        settings = ndf_settings.load_at(run.git, until).debt
        measured = debt.measure_span(run.git, since, until, settings, run.strategy.production, run.formats)
        reasons = debt.exceeded(measured, settings)
        out = {
            "net_lines": measured.net,
            "complex": len(measured.after.complex_functions(settings["max_complexity"])),
            "duplicates": len(measured.after.blocks),
            "hot": measured.hot[:5],
            "unmeasured": [g._asdict() for g in measured.after.gaps],
            "exceeded": reasons,
            "issue": "",
        }
        if reasons:
            commits = run.git.run("rev-list", "--count", f"{since}..{until}").strip()
            span = f"{run.unit.name} の前のバージョン（{since[:12]}）から v{version}（{until[:12]}）までの {commits} コミット"
            stopped = debt_audit.stopped_places(places.resolve("ndf-run", run.git.workdir()))
            text = debt.body(measured, reasons, span, settings, debt.refactoring_bugs(run.hub, measured.pulls), stopped)
            out["issue"] = _file_debt(run, _tracker(run), version, text, until)
        # 巡回の測りがこの版上げのマージから続けて比べる（#6685）
        debt.write_measured(places.resolve("ndf-run", run.git.workdir()), until, debt.RELEASED, out["issue"])
        return out
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、出したバージョンの結果は返す
        return {"error": f"{type(exc).__name__}: {exc}"}


def _check_flags(run: _Run, version: str, pull: github.Pull) -> dict[str, Any]:
    """`version` までに外す時機を過ぎたフィーチャートグルを数えて起票し、負債の結果に足す `flags` を返す。無ければ空（#6710）。

    `_check_debt` が版上げのマージを取得した後に呼ぶ。負債を測れなくても数え、数えられなくても止めずに理由を `flags_error` に返す。"""
    try:
        flags = flag_debt.read_flags(run.git, pull.merge_sha, run.unit.dir)
        if not flags:
            return {}
        named = ((run.formats.version_of_tag(run.unit.name, t), t) for t in gather.RemoteTags(run.git, run.remote).names())
        commits = {v: f"{t}^{{commit}}" for v, t in named if v is not None} | {version: pull.merge_sha}
        found = flag_debt.due_flags(flags, version, commits, lambda v: gather.committed_at(run.git, commits[v]))
        rows = flag_debt.file_due(_tracker(run), found, version, gather.committed_at(run.git, pull.merge_sha))
        return {"flags": rows} if rows else {}
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、出したバージョンの結果は返す
        return {"flags_error": f"{type(exc).__name__}: {exc}"}


def _tracker(run: _Run) -> trackers.Tracker:
    """Issue の管理先のアダプター（負債の起票・バージョンの確認の Issue・閉じる Issue の読み取り）。"""
    return trackers.open_tracker(Path(run.git.workdir()), lambda: run.hub, run.hub.repo)


def _file_debt(run: _Run, filed: trackers.Tracker, version: str, text: str, until: str) -> str:
    """負債のリファクタリングの Issue の URL。同じユニットの版上げの題か巡回の題の開いた Issue があれば起票せず、題と本文を最新の測定で
    書き直し、測りの差をコメントに残す。`ndf run` が流している最中の Issue なら、書き直さずにコメントだけ足す。無ければ起票する（#6534・#6685）。"""
    title = debt.TITLE.format(unit=run.unit.name, version=version)
    row = debt.latest_open(filed.open_rows(), run.unit.name)
    if row is None:
        return filed.file(title, text, gather.committed_at(run.git, until))
    return debt.rewrite_open(filed, row, debt.Rewrite(title, text), debt.running_by_lock(run.git, run.remote))


def _wait_until_made(read: Callable[[], Optional[T]], seconds: float, what: str) -> T:
    """`read` が None 以外を返すまで読み直す。"""
    until = time.monotonic() + seconds
    while (got := read()) is None:
        if time.monotonic() > until:
            raise ReleaseError(f"{what}を {seconds:.0f} 秒待っても終わらない（同じコマンドで続きから待てる）")
        time.sleep(limits.value("release-record.cd-wait", "interval"))
    return got
