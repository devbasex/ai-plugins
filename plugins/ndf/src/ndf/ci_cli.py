"""サブコマンド `ndf ci` のエントリポイント。PR の CI の結果を読み（`watch`）、PR をマージし（`merge`）、停止理由の種類で結果 JSON を返す。

読み取り・分類・マージの前段の確かめは外部との接続の層（`ndf.adapters.ci`・`ndf.adapters.github`）が持ち、
このエントリポイントは引数と出力だけを持つ。マージは承認の記録を求めない（承認は `ndf run` の承認の工程が持つ。#5775）。
"""

from __future__ import annotations

import argparse
import dataclasses
import re
import sys
from pathlib import Path
from typing import Any, Optional

from ndf import ci_plan, cli
from ndf.adapters import git
from ndf.adapters import github as github_mod
from ndf.adapters import github_merge
from ndf.adapters.ci import (
    Classifier,
    FailedTestSource,
    Reading,
    Watch,
    WatchResult,
    failed_tests_of,
    files_of,
    is_test_check,
    read_head_checks,
    watch_head,
)
from ndf.adapters.github import GitHub, MergeExpect, MergeOutcome, Pull
from ndf.contracts import result
from ndf.core import production_merge, release_config
from ndf.values import REQUIRE_METHOD_FLAG

# 結果 JSON の tool の名前はサブコマンドの名前（SSOT は `cli.COMMANDS`）
TOOL = cli.tool_of(__name__)

# `--match-head-commit` の形（7〜40 桁の 16 進）
_SHA_FORM = re.compile(r"[0-9a-fA-F]{7,40}")
# `--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す案内（`--pr` は番号だけを受け、URL は受けない）
_RETRY_BY_NUMBER = (
    "`--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す（URL しか分からないときは、URL の所有者・リポジトリ・末尾の番号を使う。"
    "例: https://github.com/<所有者>/<リポジトリ>/pull/<番号> なら `--repo <所有者>/<リポジトリ> --pr <番号>`）"
)


def _watch_parser(sub: Any) -> None:
    w = sub.add_parser("watch", help="PR の HEAD の必須のチェックの結論が出るまで待つ")
    w.add_argument("--pr", type=int, required=True)
    w.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    w.add_argument("--required", action="append", default=[], help=ci_plan.REQUIRED_HELP)
    w.add_argument("--test", action="append", default=[], help="テストのチェックの名前（分割ジョブも数える）")
    w.add_argument("--budget", type=float, required=True, help="待ちの合計の秒（ランナーの割り当ての待ちは数えない）")
    ci_plan.add_no_checks_argument(w)
    w.add_argument("--after-merge", action="store_true", help="マージの段階が落ちた後の判定")
    w.add_argument("--merge-failed", action="append", default=[], help="マージの段階が落ちたと読んだチェックの名前")
    w.add_argument(
        "--head",
        help="待つ PR の HEAD の SHA。チェック結果はこの SHA のものだけを読み、作業場所の HEAD は追わない。"
        "待ちの開始時と、必須チェックが通った時点に PR の HEAD を読み、この SHA と違えば approval_stale を返す。"
        "必須チェックが通った起動は、approval_stale を返す場合も含めて PR の取得が 1 回増える"
        "（REST の上限に当たって GraphQL で読み替えるときは、API の要求がさらに 1 回増える）",
    )
    base = w.add_argument(
        "--base",
        help="PR の期待するマージ先。--head と組で渡す（無ければ invalid）。--head と同じ PR の取得で確かめ、マージ先が違えば "
        "approval_stale、このマージ先と衝突していれば（REST の mergeable が false。GraphQL では CONFLICTING）base_conflict を返す。"
        "HEAD とマージ先の違いは衝突より先に返す。マージされずに閉じた PR は precondition を返し、マージ済みの PR は衝突の有無を読まず待たない。必須チェックが通った時点で GitHub が衝突の有無を計算中（REST の mergeable が null。"
        "GraphQL では UNKNOWN）なら、決まるまで --budget の残りで PR を読み直し（読み直すたびに取得が 1 回増える。読み直す前に、"
        "待っている対象と残りの秒を標準エラーへ出す）、決まらなければ infra_wait を返す",
    )
    # --base は --head と組でだけ受ける。引数のスキーマの dependentRequired へ写る（`checks.spec_args`）
    base.ndf_requires = ("--head",)
    w.set_defaults(run=_watch)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ndf ci", description="CI の結果を読み、停止理由の種類で返す")
    sub = p.add_subparsers(dest="command", required=True)
    _watch_parser(sub)
    _add_merge(sub)
    return p


def _add_merge(sub: argparse._SubParsersAction) -> None:
    """サブコマンド `merge` の引数。"""
    m = sub.add_parser(
        "merge",
        help="PR を、前段の確かめ（決めていない残リスク・HEAD の食い違い・merge.method と GitHub の規則）を通してマージする",
    )
    m.add_argument(
        "--branch",
        help="PR の head のブランチ（作業場所の HEAD を添える）。PR は --branch・--pr・--pr-head のどれかで指定する。"
        "--branch は --pr と組で渡せる（番号の PR がこのブランチのものかを確かめる）。--pr-head とは同時に使えない",
    )
    m.add_argument(
        "--pr",
        type=int,
        help="PR の番号。--branch か --base を添えると、まず PR がその指定に合うかを確かめる。"
        "head のブランチ名かマージ先が指定と違う PR、フォークからの PR、マージされずに閉じた PR は refused で止まる。"
        "--branch と --base を両方省くと、この確かめを省く。確かめを通った後も、省いた後も、次に PR がマージ済みかを調べる。マージ済みの場合はマージ操作を省いて ok を返す。"
        "作業場所が無いときは、--branch を省き、--pr と --repo を渡す",
    )
    m.add_argument(
        "--pr-head",
        help="PR の head のブランチ名（作業場所の HEAD は添えない）。フォークの同名ブランチの PR も候補に数え、同じリポジトリの開いた PR が"
        "ちょうど 1 件のときだけ選ぶ。決められなければ `--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す。--branch・--pr と同時に使えない",
    )
    m.add_argument(
        "--match-head-commit", help="PR の head がこの SHA（7〜40 桁の 16 進）で始まるときだけマージする。--pr か --pr-head と組で渡す"
    )
    _add_merge_options(m)
    m.set_defaults(run=_merge)


def _add_merge_options(m: argparse.ArgumentParser) -> None:
    """サブコマンド `merge` の、対象の指定より後の引数（マージ先・方式・承認と待ちの値）。"""
    m.add_argument("--base", help="期待するマージ先。対象の PR のマージ先が違えばマージしない")
    m.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    m.add_argument(
        "--method",
        help="マージの方式（squash・merge・rebase）。ほかの値は invalid で止まる。指定した方式は、マージ先で許可されている必要がある。"
        f"merge queue では、キューに設定済みの方式でマージする。{REQUIRE_METHOD_FLAG} を併用すると、その方式が --method と一致する場合に限って"
        "キューへ入れる。省けば基底のブランチで許された方式の先頭",
    )
    m.add_argument(
        REQUIRE_METHOD_FLAG,
        action="store_true",
        help="merge queue に入れる場合も --method の方式でのマージを求める。キューに設定された方式が違う（読めない）ときは、"
        "キューへ入れずに止める。規則の無い strict の早送りでは、--method が設定の merge.commit と同じことも求める。--method と組で渡す",
    )
    m.add_argument(
        "--reviewed",
        help="レビューを経たコミットの SHA。違えばマージしない。--branch を指定したときは作業場所の HEAD と比べる。開いている PR を --pr か --pr-head で"
        "選んだときは PR の HEAD と比べる。マージ済みの PR はこの確かめをせずに ok を返す",
    )
    m.add_argument(
        "--required",
        action="append",
        default=[],
        help="マージの前に、マージする HEAD の結論を待つ必須のチェック。渡さなければ待たない",
    )
    m.add_argument("--test", action="append", default=[], help="--required で待つときのテストのチェックの名前")
    m.add_argument("--budget", type=float, help="--required で待つ合計の秒")
    ci_plan.add_no_checks_argument(m)


def _progress(reading: Reading, elapsed: float) -> None:
    """待つ間の 1 行（何を何秒待っているか。#2317）。"""
    waiting = reading.running + reading.queued + (reading.missing if not reading.settled else [])
    if waiting:
        print(f"CI を待っている（{int(elapsed)} 秒）: {', '.join(waiting)}", file=sys.stderr)


def _mergeability_progress(pull: github_mod.Pull, left: float) -> None:
    """衝突の有無の読み直しを待つ間の 1 行。"""
    print(f"CI は通った。#{pull.number} の衝突の判定を待っている（予算の残り {int(left)} 秒）", file=sys.stderr)


def _item(name: str, outcome: str, test: bool, job: Optional[int] = None) -> dict:
    """結果の項目 1 件（`outcome` はキー `result` の値）。`job` が無ければキーを置かない。"""
    row: dict[str, Any] = {"kind": "check", "name": name, "result": outcome}
    if job is not None:
        row["job"] = job
    row["test"] = test
    return row


def _items(reading: Reading, tests: list[str]) -> list[dict]:
    rows = [_item(c.name, c.conclusion, True, c.job) for c in reading.failed_tests]
    rows += [_item(c.name, c.conclusion, False, c.job) for c in reading.failed_other]
    rows += [_item(n, "missing", is_test_check(n, tests)) for n in reading.missing]
    rows += [_item(n, "stale", is_test_check(n, tests)) for n in reading.stale]
    return rows


def _failed_metrics(hub: GitHub, reading: Reading, cwd: Path) -> dict:
    """落ちたテストの node id・ファイルと、チェックごとの読み取りの記録（結果 JSON の `metrics` のキー）。

    作業場所の設定ファイルの `test.ci.junit_artifacts` と suite を読み、JUnit の成果物を先に、ログを後に読む。
    ジョブを特定できないチェックがあっても分類は保ち、理由を `log_error` に残す。
    """
    source = FailedTestSource.from_work(cwd)
    found = failed_tests_of(hub, reading.failed_tests, source)
    out: dict[str, Any] = {
        "failed_tests": found.nodes,
        "test_files": files_of(found.nodes),
        "failed_test_reads": [r.as_metric() for r in found.reads],
    }
    if source.junit_artifacts is not None:
        out["junit_artifacts"] = source.junit_artifacts
    if found.job_errors:
        out["log_error"] = "; ".join(found.job_errors)
    return out


def _unread() -> Reading:
    raise AssertionError("Watch の読み手が差し込まれていない")


# PR の HEAD が作業場所の HEAD に追いつくのを待つ間、待っているものとして出す名前
BEHIND = "PR の HEAD の更新（{sha}）"


def local_head(head_ref: str, repo: Optional[git.Git] = None) -> Optional[str]:
    """作業場所が PR の head のブランチ `head_ref` を checkout していれば、その HEAD の SHA。違えば・読めなければ None。"""
    g = repo if repo is not None else git.Git()
    try:
        branch = g.attempt("symbolic-ref", "--short", "-q", "HEAD")
        if branch.returncode != 0 or branch.stdout.strip() != head_ref:
            return None
        return g.rev_parse("HEAD")
    except (git.GitError, OSError):  # noqa: NDF401 外部コマンド: 作業場所の HEAD が読めなければ PR の HEAD をそのまま読む（直す前と同じ）
        return None


@dataclasses.dataclass(eq=False)
class HeadReader:
    """PR の HEAD のコミットの必須のチェックを読む `Watch.reader`。

    `local`（作業場所の HEAD）を渡すと、PR の HEAD が追いつくまで PR を読み直し、結論の出ていない読み取り（`BEHIND`）を返す
    （push の直後は PR がまだ前のコミットを指す）。追いついた後は `pull` の HEAD を読む。読んだ PR は `pull` に残る。

    `pinned`（`--head` と一致を確かめた完全な SHA）を渡すと、`local` を使わず、そのコミットのチェックだけを読む（#3702）。
    """

    hub: GitHub
    pull: github_mod.Pull
    local: Optional[str]
    required: list[str]
    tests: list[str]
    pinned: Optional[str] = None

    def __call__(self) -> Reading:
        if self.pinned is not None:
            return read_head_checks(self.hub, self.pinned, self.required, self.tests)
        if self.local is not None:
            if self.pull.head_sha != self.local:
                self.pull = self.hub.pull(self.pull.number)
                if self.pull.head_sha != self.local:
                    return Reading([], [], [BEHIND.format(sha=self.local[:12])], [], [], [], False)
            self.local = None  # 追いついた後は、PR の HEAD（見張りが移した新しい HEAD を含む）のチェックを読む
        return read_head_checks(self.hub, self.pull.head_sha, self.required, self.tests)


def _watch(args: argparse.Namespace) -> dict:
    if args.base is not None and args.head is None:
        return result.stopped(TOOL, "invalid", "--base は --head と組で渡す")
    unresolved = ci_plan.resolve_required(TOOL, args)
    if unresolved is not None:
        return unresolved
    # 上限の解除が待ちの残りを越えるなら githubkit の中で眠らず、`infra_wait` と `retry_after` で返す。
    # 残りは Watch と同じ数え方（ランナーの割り当ての待ちを予算に数えない）で読む
    # 読み手は PR の HEAD が分かってから差し込む（PR を読む API の呼び出しも同じ予算に入れる）
    classifier = Classifier(args.test, args.merge_failed if args.after_merge else None)
    watch = Watch(_unread, args.budget, on_round=_progress)
    hub = GitHub(_target_repo(args), github_mod.client(remaining=watch.remaining))
    pull = hub.pull(args.pr)
    changed = _target_changed(args, pull)
    if changed is not None:
        return changed
    if args.head is not None:
        # 一致を確かめた PR の HEAD の完全な SHA にチェックの読み取りを固定する（作業場所の HEAD を追わない。#3702）
        reader = HeadReader(hub, pull, None, args.required, args.test, pinned=pull.head_sha)
    else:
        reader = HeadReader(hub, pull, local_head(pull.head_ref), args.required, args.test)
    watch.reader = reader
    # 一覧が空の PR は予算の終わりまで待たない。衝突は読み手がチェックを読んだ PR で判定する（#5230）
    stall = ci_plan.attach_no_checks(watch, hub, pull, args, decided=lambda r: ci_plan.known_cause(classifier, r))
    ci_plan.follow_reader(stall, reader, lambda p: _target_changed(args, p), pinned=args.head is not None)
    watched = watch.run()
    if stall.kind is not None and classifier.from_merge() is None:
        return ci_plan.no_checks_watch_result(stall, watched.elapsed, watched.metrics(), lambda p: _target_changed(args, p))
    kind = watched.cause_by(classifier)
    if kind is None and args.head is not None:
        watched, unconfirmed = _confirmed(args, hub, watch, watched)
        if unconfirmed is not None:
            return {**unconfirmed, "metrics": watched.metrics()}
    return _report(args, reader.pull, hub, watched, kind)


def _confirmed(args: argparse.Namespace, hub: GitHub, watch: Watch, watched: WatchResult) -> tuple[WatchResult, Optional[dict]]:
    """必須チェックが通った後に PR を読み直し、経過の秒を付け直した待ちの結果と、成功を返せなければその停止結果（返せれば None）。"""
    # 必須チェックが通ったら PR を読み直す（チェックは承認した SHA に固定して読むので、PR の HEAD が動いても通る。#3702）
    try:
        unconfirmed = _confirm_target(args, hub, watch)
    except github_mod.GitHubError as exc:
        # 読み直しが API の上限などで失敗した停止にも、呼び手で経過の秒を載せる
        unconfirmed = _github_stopped(exc)
    # 経過の秒は、成功でも停止でも、衝突の判定の読み直しを待った分を含める
    return dataclasses.replace(watched, elapsed=watch.clock() - watch.started), unconfirmed


def _target_changed(args: argparse.Namespace, pull: github_mod.Pull) -> Optional[dict]:
    """読んだ PR を `--head`・`--base` と照らす。HEAD かマージ先が違えば `approval_stale`、`--base` を受けて衝突していれば
    `base_conflict` の結果。当たらなければ None。`--base` を受けた起動は先に PR の状態を確かめ、マージされずに閉じた PR は
    `precondition` の結果を返す。マージ済みの PR は衝突を読まない。

    `base_conflict` を受けた呼び手はマージ先を作業ブランチへマージするので、対象の違いを先に返す（#3702）。
    """
    if args.base is not None and pull.state != "open" and not pull.merged:
        kind, detail = "precondition", f"#{pull.number} はマージされないまま閉じている"
    elif (mismatch := _target_mismatch(args, pull)) is not None:
        kind, detail = "approval_stale", f"{mismatch}（待つ対象を確かめ直す）"
    elif _base_conflicts(args, pull):
        kind, detail = "base_conflict", f"#{pull.number} がマージ先 {args.base} と衝突している"
    else:
        return None
    return ci_plan.pr_stopped(pull, kind, detail)


def _target_mismatch(args: argparse.Namespace, pull: github_mod.Pull) -> Optional[str]:
    """読んだ PR の HEAD かマージ先が `--head`・`--base` と違えば、その説明。HEAD の違いを先に見る。どちらも合えば None。"""
    if args.head is not None and not git.sha_matches(args.head, pull.head_sha):
        return f"#{pull.number} の HEAD {pull.head_sha[:12]} が待つ HEAD {args.head[:12]} と違う"
    if args.base is not None and pull.base_ref != args.base:
        return f"#{pull.number} のマージ先 {pull.base_ref} が期待するマージ先 {args.base} と違う"
    return None


def _base_conflicts(args: argparse.Namespace, pull: github_mod.Pull) -> bool:
    """`--base` を受けた起動で、マージされていない PR がマージ先と衝突している（計算中の None は衝突としない）。"""
    return args.base is not None and not pull.merged and pull.mergeable is False


def _undecided(args: argparse.Namespace, pull: github_mod.Pull) -> bool:
    """`--base` を受けた起動で、読んだ PR が開いていて対象のまま、衝突の有無を GitHub がまだ決めていない（裏で計算中）。"""
    return args.base is not None and pull.state == "open" and _target_changed(args, pull) is None and pull.mergeable is None


def _confirm_target(args: argparse.Namespace, hub: GitHub, watch: Watch) -> Optional[dict]:
    """成功を返す前に PR を読み直して `_target_changed` で確かめる。成功を返せるなら None、返せなければその結果。

    衝突の有無が決まらない間は成功にせず、待ちの予算の残りで読み直す。予算内に決まらなければ、打ち直せる `infra_wait` を
    返す（#3702）。
    """
    pull = watch.until(lambda: hub.pull(args.pr), lambda p: not _undecided(args, p), on_wait=_mergeability_progress)
    if not _undecided(args, pull):
        return _target_changed(args, pull)
    detail = f"#{pull.number} がマージ先 {args.base} と衝突しているかを、GitHub が待ちの予算内に決めなかった"
    return ci_plan.pr_stopped(pull, "infra_wait", detail)


def _report(args: argparse.Namespace, pull: github_mod.Pull, hub: GitHub, watched: WatchResult, kind: Optional[str]) -> dict:
    """待ちの結果と停止理由の種類（通っていれば None）から結果 JSON を組む。"""
    metrics = watched.metrics()
    if kind == "test_failed":
        metrics.update(_failed_metrics(hub, watched.reading, Path.cwd()))
    items = _items(watched.reading, args.test)
    if kind is None:
        return result.result(TOOL, result.OK, f"#{pull.number} の必須のチェックが通った", items=items, metrics=metrics)
    detail = f"#{pull.number}（{pull.head_sha[:12]}）の CI: {watched.reading.verdict}"
    return result.stopped(TOOL, kind, detail, instance=pull.head_sha, items=items, metrics=metrics)


def _target_repo(args: argparse.Namespace) -> str:
    """対象のリポジトリ名。`--repo` があればそれ、無ければ作業場所の remote から決める。"""
    return args.repo if args.repo else git.Git().remote_repo()


def _hub(args: argparse.Namespace) -> GitHub:
    return GitHub(_target_repo(args), github_mod.client())


def _open_pull(hub: GitHub, branch: str) -> Optional[Pull]:
    """ブランチの開いた PR（新しい順の先頭）。無ければ None。"""
    opened = [p for p in hub.pulls_by_head([branch])[branch] if p.state == "open"]
    return opened[0] if opened else None


def _no_open_pull(branch: str) -> dict:
    """ブランチの開いた PR が無いときの停止結果。"""
    return result.stopped(TOOL, "precondition", f"{branch} の開いた PR が無い")


# PR の項目の組み立ては ci_plan.pr_items が SSOT
_pr_item_list = ci_plan.pr_items


def _foreign(args: argparse.Namespace, pull: Pull) -> Optional[str]:
    """番号の PR が `--branch`・`--base` の指すものと違えば理由。どちらも無ければ照らさない（番号だけの呼び出し）。"""
    if args.branch is None and args.base is None:
        return None
    if args.branch is not None and pull.head_ref != args.branch:
        return f"head が {pull.head_ref} で、{args.branch} でない"
    if args.base is not None and pull.base_ref != args.base:
        return f"マージ先が {pull.base_ref} で、{args.base} でない"
    if pull.cross_repository:
        return "head がフォークのブランチ"
    if pull.state != "open" and not pull.merged:
        return "PR がマージされないまま閉じている"
    return None


def _numbered_target(hub: GitHub, args: argparse.Namespace) -> Pull | dict:
    """`--pr` の PR。マージ済みなら何もせずに ok を返す（方式の問い合わせ・設定の読み取りをしない。決定 5）。

    マージ先などの確かめは、マージ済みの確かめより先にする。`--match-head-commit` は、マージ済みの成功を返す前にも照らす。
    """
    pull = hub.pulls([args.pr])[args.pr]
    if pull is None:
        return result.stopped(TOOL, "precondition", f"#{args.pr} は PR でない")
    foreign = _foreign(args, pull)
    if foreign is not None:
        detail = f"#{pull.number} の{foreign}"
        return result.stopped(TOOL, "refused", detail, instance=pull.head_sha, items=_pr_item_list(pull.number))
    if pull.merged:
        unmatched = _match_mismatch(args, pull, pull.merge_sha)
        if unmatched is not None:
            return unmatched
        summary = f"#{pull.number} は既にマージ済み"
        return result.result(TOOL, result.OK, summary, items=_pr_item_list(pull.number, pull.merge_sha), metrics={"merge": "already"})
    if pull.state != "open":
        return result.stopped(TOOL, "precondition", f"#{pull.number} は閉じている")
    return pull


def _target(hub: GitHub, args: argparse.Namespace) -> Pull | dict:
    """マージする PR。決められなければ（マージ済みも含めて）返す結果。

    `--pr` が無く `--base` があれば、ブランチの開いた PR のうちマージ先が `--base` のものを選ぶ（フォークの PR は除く）。
    """
    if args.pr is not None:
        return _numbered_target(hub, args)
    if args.pr_head is not None:
        return _head_target(hub, args)
    if args.base is None:
        pull = _open_pull(hub, args.branch)
        return pull if pull is not None else _no_open_pull(args.branch)
    # 同じリポジトリの head とマージ先が同じ開いた PR は 1 件だけなので、見つかった時点で読み終える
    opened = hub.open_pulls_of_head(args.branch, enough=1, base=args.base)
    return opened[0] if opened else result.stopped(TOOL, "precondition", f"{args.branch} の {args.base} 宛ての開いた PR が無い")


def _head_target(hub: GitHub, args: argparse.Namespace) -> Pull | dict:
    """`--pr-head` のブランチの開いた PR。フォークの PR も候補に数え、同じリポジトリの PR がちょうど 1 件のときだけ返す。
    決められなければ、`--repo <所有者>/<リポジトリ> --pr <番号>` で打ち直す案内で止まる結果。"""
    found = hub.open_pulls_of_head(args.pr_head, enough=2, base=args.base, forks=True)
    if not found:
        return result.stopped(TOOL, "precondition", f"{args.pr_head} の開いた PR が無い。{_RETRY_BY_NUMBER}")
    if len(found) == 1 and not found[0].cross_repository:
        return found[0]
    reason = "フォークの PR は" if len(found) == 1 else f"{args.pr_head} の開いた PR を 1 つに決められない（フォークの PR を含む）。"
    return result.stopped(TOOL, "precondition", f"{reason}{_RETRY_BY_NUMBER}")


def _worktree_head(args: argparse.Namespace) -> tuple[Optional[str], Optional[dict]]:
    """`--branch` なら作業場所の HEAD。`--reviewed`（レビューを経た HEAD）と違えば、PR を読まずに止まる `refused` の結果。"""
    if args.branch is None:
        return None, None
    head = git.Git().rev_parse("HEAD")
    if args.reviewed is not None and args.reviewed != head:
        detail = f"作業場所の HEAD {head[:12]} がレビューを経た HEAD {args.reviewed[:12]} と違う"
        return head, result.stopped(TOOL, "refused", detail, instance=head)
    return head, None


def _by_pull(args: argparse.Namespace) -> bool:
    """`--pr` か `--pr-head` で PR を指したか。"""
    return args.pr is not None or args.pr_head is not None


def _reviewed_mismatch(args: argparse.Namespace, pull: Pull) -> Optional[dict]:
    """`--pr`・`--pr-head` のときのレビューを経た HEAD が今の PR と違えば止まる結果。"""
    if args.reviewed is not None and _by_pull(args) and not git.sha_matches(args.reviewed, pull.head_sha):
        detail = f"#{pull.number} の HEAD がレビューを経た HEAD {args.reviewed[:12]} と違う"
        return result.stopped(TOOL, "refused", detail, instance=pull.head_sha)
    return None


def _match_mismatch(args: argparse.Namespace, pull: Pull, merge_sha: str = "") -> Optional[dict]:
    """`--match-head-commit` が PR の head を指さなければ止まる `refused` の結果。マージ済みの PR は `merge_sha` を項目に添える。"""
    if args.match_head_commit is None or git.sha_matches(args.match_head_commit, pull.head_sha):
        return None
    detail = f"#{pull.number} の HEAD が --match-head-commit {args.match_head_commit[:12]} と違う"
    return result.stopped(TOOL, "refused", detail, instance=pull.head_sha, items=_pr_item_list(pull.number, merge_sha))


def _failed_checks(args: argparse.Namespace, hub: GitHub, pull: Pull) -> Optional[dict]:
    """`--required` を受けたら、マージする HEAD のチェックの結論を待つ。通らなければ止まる結果。

    読むのは、今の PR と同じだと確かめた HEAD のコミットそのもので、待つ間に PR の HEAD が動いて戻っても別のコミットの結果を読まない。
    チェックの一覧が空の PR は、`ndf ci watch` と同じ見張り（`ci_plan.attach_no_checks`）で予算の終わりまで待たない（#5230）。
    """
    if not args.required:
        return None
    watch = Watch(watch_head(hub, pull.head_sha, list(args.required), list(args.test)), args.budget, on_round=_progress)
    stall = ci_plan.attach_no_checks(watch, hub, pull, args)
    watched = watch.run()
    if stall.kind is not None:
        return ci_plan.no_checks_merge_result(stall, watched.elapsed, watched.metrics(), pull, lambda d, h: _moved(pull, d, h))
    kind = watched.cause_by(Classifier(args.test))
    return None if kind is None else _report(args, pull, hub, watched, kind)


def _merged(pull: Pull, outcome: MergeOutcome) -> dict:
    """`GitHub.merge`（と早送り）の結果から結果 JSON を組む。"""
    if outcome.kind == github_merge.TARGET_MOVED:
        return _moved(pull, outcome.detail, outcome.head_sha)
    if outcome.merged:
        metrics = {"merge": "merged"}
        return result.result(TOOL, result.OK, outcome.detail, items=_pr_item_list(pull.number, outcome.merge_sha), metrics=metrics)
    kind = outcome.kind if outcome.kind is not None else "unknown"
    extra = {"behind": True} if outcome.behind else {}
    return result.stopped(TOOL, kind, outcome.detail, instance=outcome.head_sha, items=_pr_item_list(pull.number), metrics=extra)


def _moved(pull: Pull, detail: str, head_sha: Optional[str]) -> dict:
    """読んだ後に PR の HEAD かマージ先が動いたときの結果（直前の確かめの `TARGET_MOVED` と `read_pair` の `PairMoved`）。"""
    return result.stopped(TOOL, "refused", detail, instance=head_sha, items=_pr_item_list(pull.number))


def _invalid_target(args: argparse.Namespace) -> Optional[dict]:
    """`_merge` の対象の指定（`--branch`・`--pr`・`--pr-head`・`--match-head-commit`）の組み合わせを確かめ、足りなければ `invalid` の結果を返す。"""
    if args.pr_head is not None and (args.branch is not None or args.pr is not None):
        return result.stopped(TOOL, "invalid", "--pr-head は --branch・--pr と同時に使えない")
    if args.pr_head is not None and ":" in args.pr_head:
        return result.stopped(TOOL, "invalid", f"フォークの PR は {_RETRY_BY_NUMBER}")
    if args.match_head_commit is not None and not _by_pull(args):
        return result.stopped(TOOL, "invalid", "--match-head-commit は --pr か --pr-head と組で渡す")
    if args.match_head_commit is not None and _SHA_FORM.fullmatch(args.match_head_commit) is None:
        return result.stopped(TOOL, "invalid", "--match-head-commit は 7〜40 桁の 16 進で渡す")
    if args.branch is None and not _by_pull(args):
        return result.stopped(TOOL, "invalid", "--branch か --pr か --pr-head のどれかを渡す")
    return None


def _invalid_args(args: argparse.Namespace) -> Optional[dict]:
    """`_merge` の引数の組み合わせを確かめ、足りなければ `invalid` で止まる結果を返す。"""
    invalid = _invalid_target(args)
    if invalid is not None:
        return invalid
    if args.method is not None and args.method not in github_merge.MERGE_METHODS:  # 打ち間違いを、マージの処理に入る前に止める
        return result.stopped(TOOL, "invalid", f"--method は {'・'.join(github_merge.MERGE_METHODS)} のどれかで渡す（{args.method}）")
    if args.require_method and args.method is None:
        return result.stopped(TOOL, "invalid", f"{REQUIRE_METHOD_FLAG} は --method と組で渡す")
    if args.required and args.budget is None:
        return result.stopped(TOOL, "invalid", "--required を渡すときは --budget も渡す")
    return None


def _before_reading(args: argparse.Namespace, hub: GitHub, pull: Pull) -> Optional[dict]:
    """設定を読む前の確かめ。期待する HEAD・レビューを経た HEAD が今の PR と違えば止まる結果、`--required` のチェックが
    落ちれば止まる結果。通れば None。"""
    unmatched = _match_mismatch(args, pull)
    if unmatched is not None:
        return unmatched
    stopped = _reviewed_mismatch(args, pull)
    if stopped is not None:
        return stopped
    return _failed_checks(args, hub, pull)


def _merge(args: argparse.Namespace) -> dict:
    """PR を、確かめを通してから `GitHub.merge` でマージする（#2602）。承認の記録は求めない（#5775）。

    本文に決めていない「マージの前に決める」残リスクの行（`- [ ]`）が残れば、マージせずに `refused` で止まり、残った行を理由に出す。
    `--reviewed`（レビューを経た HEAD）が作業場所の HEAD と違えば、PR を読まずに `refused` で止まる（#3879 決定 2）。
    `--pr` に `--branch`・`--base` を添えた呼び出しは、head・マージ先・リポジトリの違う PR と、マージされず閉じた PR を
    要求を送らずに `refused` にする（#4369）。
    `--required` を受けたら、マージする HEAD のチェックを待つ。マージ済みの PR は待たない。待つ間に HEAD かマージ先が
    変われば、`GitHub.merge` の直前の確かめが止める。
    本番のブランチ宛ての PR は `ci_plan.method_check` で `merge.method` を GitHub の規則と照らし、規則の無い `strict` は早送りで入れる。
    """
    invalid = _invalid_args(args)
    if invalid is not None:
        return invalid
    head, refused = _worktree_head(args)
    if refused is not None:
        return refused
    hub = _hub(args)
    pull = _target(hub, args)
    if isinstance(pull, dict):
        return pull
    stopped = _before_reading(args, hub, pull)
    if stopped is not None:
        return stopped
    try:
        pair = release_config.read_pair_of(hub, pull)
    except release_config.PairMoved as exc:
        return _moved(pull, str(exc), pull.head_sha)
    plan, refused = ci_plan.method_check(args, hub, pull, pair)
    if refused is not None:
        return refused
    if plan.tip is not None:
        outcome = ci_plan.strict_fast_forward(hub, pull, plan, head)
    else:
        expect_head = head if head is not None else pull.head_sha
        # 送る直前に、読んだ PR のマージ先・HEAD と同じかを照らす（判定し直すことは無い）
        expect = MergeExpect(pull, pull.base_ref, pull.head_sha, production_merge.PROJECT_FILE, pair.base.oid, rejudge=_no_rejudge)
        # `--require-method` の方式は、REST のマージが merge queue への追加へ切り替わっても、キューの方式と照らす（違えば入れずに止める）
        outcome = hub.merge(pull.number, expect_head=expect_head, method=args.method, require_method=args.require_method, expect=expect)
    return _merged(pull, outcome)


def _no_rejudge(*_: object, **__: object) -> Optional[MergeOutcome]:
    """マージ先の設定が読んだ後に変わっても止めない（承認の判定をしないので、判定し直すものが無い。#5775）。"""
    return None


def _github_stopped(exc: github_mod.GitHubError) -> dict:
    """GitHub の要求の失敗で止まる結果。`retry_after` があれば打ち直せる `infra_wait`。"""
    kind = "infra_wait" if exc.retry_after is not None else "unknown"
    return result.stopped(TOOL, kind, str(exc), retry_after=exc.retry_after)


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        out = args.run(args)
    except github_mod.GitHubError as exc:
        out = _github_stopped(exc)
    except git.GitError as exc:
        out = result.stopped(TOOL, "precondition", str(exc))
    return result.emit(out)
