"""サブコマンド `ndf ci` のエントリポイント。PR の CI の結果を読み（`watch`）、PR をマージし（`merge`）、停止理由の種類で結果 JSON を返す。

読み取り・分類・マージの前段の確かめは外部との接続の層（`ndf.adapters.ci`・`ndf.adapters.github`）が持ち、
このエントリポイントは引数と出力だけを持つ。

マージ先が自動反映の本番チャネルなら、PR に残ったマージの承認の証跡（`core.merge_approval` の `MERGE_MARK`）を
確かめたときだけマージする（#4409）。判定の規則は `core.production_merge` が持つ。証跡が無いときの終え方は
`--production-gate`（`stop`・`defer`・`stale`）で選ぶ。単発のプランの承認待ちは `ask` が質問し、回答の後に `answer` が
プランの実行の回答の記録から証跡を書く。工程（`ndf.progress`）は読まない。
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import ci_queue, cli
from ndf.adapters import git
from ndf.adapters import github as github_mod
from ndf.adapters import github_merge, github_queue
from ndf.adapters.ci import (
    Classifier,
    FailedTestSource,
    Reading,
    Watch,
    WatchResult,
    failed_tests_of,
    files_of,
    is_test_check,
    read,
    watch_head,
)
from ndf.adapters.github import GitHub, MergeExpect, MergeOutcome, Pull
from ndf.contracts import result
from ndf.adapters.github_rules import method_facts_of
from ndf.core import actors, approval_words, branch_strategy, merge_approval, merge_method, production_merge, release_config
from ndf.core.production_merge import Verdict
from ndf.domains.release import land, route_decide, trail

# 結果 JSON の tool の名前はサブコマンドの名前（SSOT は `cli.COMMANDS`）
TOOL = cli.tool_of(__name__)

# 承認の証跡が無いときの終え方（`--production-gate`）。stop は承認待ち、defer はマージせずに ok、stale は approval_stale
PRODUCTION_GATES = production_merge.GATES
# `metrics.gate` の値（`ndf ci merge` の承認待ち・先送りと `ndf ci ask` が共有する）
GATE_NAME = "production-merge"
# 判定に読むマージ先の設定のファイル（PR のベースリポジトリのマージ先のブランチ）
PROJECT_FILE = production_merge.PROJECT_FILE
# 直前の確かめで判定をやり直した結果が承認待ちになったことを `GitHub.merge` から受ける種類
_REJUDGED = "production_gate"
# 承認資料の、本番へ反映され得ることを示す行
PRODUCTION_LINE = merge_approval.PRODUCTION_MATERIAL_LINE


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ndf ci", description="CI の結果を読み、停止理由の種類で返す")
    sub = p.add_subparsers(dest="command", required=True)
    w = sub.add_parser("watch", help="PR の HEAD の必須のチェックの結論が出るまで待つ")
    w.add_argument("--pr", type=int, required=True)
    w.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    w.add_argument("--required", action="append", required=True, help="待つ必須のチェック（PR の HEAD の設定から渡す）")
    w.add_argument("--test", action="append", default=[], help="テストのチェックの名前（分割ジョブも数える）")
    w.add_argument("--budget", type=float, required=True, help="待ちの合計の秒（ランナーの割り当ての待ちは数えない）")
    w.add_argument("--after-merge", action="store_true", help="マージの段階が落ちた後の判定")
    w.add_argument("--merge-failed", action="append", default=[], help="マージの段階が落ちたと読んだチェックの名前")
    w.set_defaults(run=_watch)
    _add_merge(sub)
    a = sub.add_parser("ask", help="ブランチの PR の承認の対象を承認資料に載せ、承認の回答を待つ（終了コード 10）")
    a.add_argument("--branch", required=True, help="PR の head のブランチ")
    a.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    a.add_argument("--presented-out", required=True, help="承認の対象を書くファイル（ndf ci answer が読む）")
    a.set_defaults(run=_ask_approval)
    w2 = sub.add_parser("answer", help="プランの実行の回答の記録を、提示した承認の対象と照らしてマージの承認の証跡に書く")
    w2.add_argument("--branch", required=True, help="PR の head のブランチ")
    w2.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    w2.add_argument("--answer-record", required=True, help="ndf plan next --answer が書いた回答の記録")
    w2.add_argument("--presented", required=True, help="承認待ちのステップが書いた承認の対象のファイル")
    w2.set_defaults(run=_answer)
    ci_queue.add_queue_check(sub, _hub)
    return p


def _add_merge(sub: argparse._SubParsersAction) -> None:
    """サブコマンド `merge` の引数。"""
    m = sub.add_parser(
        "merge",
        help="PR を、前段の確かめ（決めていない残リスク・HEAD の食い違い・本番チャネルへの承認の証跡）を通してマージする",
    )
    m.add_argument("--branch", help="PR の head のブランチ（作業場所の HEAD を添える）。--branch か --pr は必須")
    m.add_argument(
        "--pr",
        type=int,
        help="PR の番号。--branch か --base を添えると、まず PR がその指定に合うかを確かめる。"
        "head のブランチ名かマージ先が指定と違う PR、フォークからの PR、マージされずに閉じた PR は refused で止まる。"
        "--branch と --base を両方省くと、この確かめを省く。確かめを通った後も、省いた後も、次に PR がマージ済みかを調べる。マージ済みなら、マージ操作をせずに ok を返す。"
        "作業場所が無いときは、--branch を省き、--pr と --repo を渡す",
    )
    m.add_argument("--base", help="期待するマージ先。対象の PR のマージ先が違えばマージしない")
    m.add_argument("--repo", help="<所有者>/<リポジトリ>。省けば作業場所の origin")
    m.add_argument("--method", help="マージの方式（squash・merge・rebase）。省けば基底のブランチで許された方式の先頭")
    m.add_argument("--reviewed", help="レビューを経た HEAD。作業場所の HEAD と違えばマージしない")
    m.add_argument(
        "--production-gate",
        choices=PRODUCTION_GATES,
        default=production_merge.STOP,
        help="自動反映の本番チャネルへ承認の証跡が無いとき: stop は承認待ち、defer はマージせずに ok、stale は approval_stale",
    )
    m.add_argument("--approved-head", help="工程の承認ゲートで承認した HEAD（--approved-base と組で渡す）")
    m.add_argument("--approved-base", help="工程の承認ゲートで承認したマージ先")
    m.add_argument("--presented-out", help="stop で止まるときに承認の対象を書くファイル（ndf ci answer が読む）")
    m.add_argument(
        "--required",
        action="append",
        default=[],
        help="マージの前に、マージする HEAD の結論を待つ必須のチェック。渡さなければ待たない",
    )
    m.add_argument("--test", action="append", default=[], help="--required で待つときのテストのチェックの名前")
    m.add_argument("--budget", type=float, help="--required で待つ合計の秒")
    m.add_argument(
        "--approved-config",
        help="提示が固定したマージ先の設定のバージョン（blob の oid）。今の設定と違えば、承認が要るかによらず approval_stale で止まる（#4795）",
    )
    m.add_argument("--presentation", type=int, help="提示のコメントの ID（--approval と組で渡す。release-steps present・answer が返す）")
    m.add_argument(
        "--approval",
        type=int,
        help="承認した回答の SSOT のコメントの ID。今の有効な最新の承認でなければ approval_stale で止まる（--approved-config も渡す）",
    )
    m.add_argument(
        "--requeue",
        action="store_true",
        help="キューの待ちの期限の後に入れ直す（再投入の回数の上限と稼働状況の回復は、付けなくても同じく確かめる）",
    )
    m.set_defaults(run=_merge)


def _progress(reading: Reading, elapsed: float) -> None:
    """待つ間の 1 行（何を何秒待っているか。#2317）。"""
    waiting = reading.running + reading.queued + (reading.missing if not reading.settled else [])
    if waiting:
        print(f"CI を待っている（{int(elapsed)} 秒）: {', '.join(waiting)}", file=sys.stderr)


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


class HeadReader:
    """PR の HEAD のコミットの必須のチェックを読む `Watch.reader`。

    `local`（作業場所の HEAD）を渡すと、PR の HEAD がそれに追いつくまでは PR を読み直し、結論の出ていない読み取り
    （待っているものは `BEHIND`）を返す。push の直後は GitHub の PR がまだ前のコミットを指し、そのまま読むと前の
    コミットの結果を返すため。待ちの間隔と予算は `Watch` が持つ。読んだ PR は `pull` に残る（結果 JSON が使う）。
    """

    def __init__(self, hub: GitHub, pull: github_mod.Pull, local: Optional[str], required: list[str], tests: list[str]) -> None:
        self.hub, self.pull, self.local, self.required, self.tests = hub, pull, local, required, tests

    def __call__(self) -> Reading:
        if self.local is not None and self.pull.head_sha != self.local:
            self.pull = self.hub.pull(self.pull.number)
            if self.pull.head_sha != self.local:
                return Reading([], [], [BEHIND.format(sha=self.local[:12])], [], [], [], False)
        return read(self.hub.check_runs(self.pull.head_sha), self.required, self.tests)


def _watch(args: argparse.Namespace) -> dict:
    # 上限の解除が待ちの残りを越えるなら githubkit の中で眠らず、`infra_wait` と `retry_after` で返す。
    # 残りは Watch と同じ数え方（ランナーの割り当ての待ちを予算に数えない）で読む
    # 読み手は PR の HEAD が分かってから差し込む（PR を読む API の呼び出しも同じ予算に入れる）
    # マージの段階がテストのチェックの落ちを読んでいれば、読み直しが pending でも理由は `test_failed` に決まるので待たない
    classifier = Classifier(args.test, args.merge_failed if args.after_merge else None)
    watch = Watch(_unread, args.budget, on_round=_progress, decided=lambda r: classifier.cause(r) == "test_failed")
    hub = GitHub(args.repo if args.repo else git.Git().remote_repo(), github_mod.client(remaining=watch.remaining))
    pull = hub.pull(args.pr)
    reader = HeadReader(hub, pull, local_head(pull.head_ref), args.required, args.test)
    watch.reader = reader
    watched = watch.run()
    return _report(args, reader.pull, hub, watched, watched.cause_by(classifier))


def _report(args: argparse.Namespace, pull: github_mod.Pull, hub: GitHub, watched: WatchResult, kind: Optional[str]) -> dict:
    """待ちの結果と停止理由の種類（通っていれば None）から結果 JSON を組む。"""
    metrics: dict[str, Any] = {"rounds": watched.rounds, "elapsed": round(watched.elapsed, 1), "queued_for": round(watched.queued_for, 1)}
    if kind == "test_failed":
        metrics.update(_failed_metrics(hub, watched.reading, Path.cwd()))
    items = _items(watched.reading, args.test)
    if kind is None:
        return result.result(TOOL, result.OK, f"#{pull.number} の必須のチェックが通った", items=items, metrics=metrics)
    detail = f"#{pull.number}（{pull.head_sha[:12]}）の CI: {watched.reading.verdict}"
    return result.stopped(TOOL, kind, detail, instance=pull.head_sha, items=items, metrics=metrics)


def _hub(args: argparse.Namespace) -> GitHub:
    return GitHub(args.repo if args.repo else git.Git().remote_repo(), github_mod.client())


def _open_pull(hub: GitHub, branch: str) -> Optional[Pull]:
    """ブランチの開いた PR（新しい順の先頭）。無ければ None。"""
    opened = [p for p in hub.pulls_by_head([branch])[branch] if p.state == "open"]
    return opened[0] if opened else None


def _no_open_pull(branch: str) -> dict:
    """ブランチの開いた PR が無いときの停止結果。"""
    return result.stopped(TOOL, "precondition", f"{branch} の開いた PR が無い")


def _pr_target(hub: GitHub, pull: Pull) -> merge_approval.MergeTarget:
    """読んだ PR の承認の対象（ベースリポジトリ・番号・マージ先・HEAD）。"""
    return merge_approval.MergeTarget(hub.repo, pull.number, pull.base_ref, pull.head_sha)


def _verdict_of(hub: GitHub, base: str, text: Optional[str], repo: str) -> Verdict:
    """マージ先の設定の本文の判定。読めない・別のリポジトリから読んだなら `UNKNOWN`。"""
    return production_merge.judge_project_text(text, base, source_repo=repo, repo=hub.repo)


def _judge_pr(hub: GitHub, pull: Pull) -> tuple[Verdict, Optional[str]]:
    """PR のベースリポジトリのマージ先から設定を読み（作業場所・リモートを読まない。#4409 の決定 3）、判定と設定の blob の oid を返す。"""
    found = hub.branch_file(pull.base_ref, PROJECT_FILE)
    return _verdict_of(hub, pull.base_ref, found.text, found.repo), found.oid


def _approval(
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


def _approval_material(target: merge_approval.MergeTarget, production: bool) -> str:
    """承認資料。本番へ反映され得るなら、その行を書く（承認する人が本番への反映を知らずに承認しない）。"""
    lines = [
        f"# PR {target.number} のマージの承認",
        "",
        f"- リポジトリ: {target.repo}",
        f"- マージ先: {target.base}",
        f"- {approval_words.HEAD_LINE} {target.head}",
    ]
    if production:
        lines.append(f"- {PRODUCTION_LINE}")
    return "\n".join(lines) + "\n"


def material_beside(path: Path) -> Path:
    """承認の対象のファイル `path` の隣の承認資料のパス。`path` が `.md` でも同じパスにならない（対象を資料で上書きしない）。"""
    return path.with_suffix(".md") if path.suffix != ".md" else path.with_name(f"{path.stem}.material.md")


def _swap_in(path: Path, text: str) -> None:
    """`path` を一時ファイルからの置き換えで書く（`path` がシンボリックリンクでも参照先を書き換えない）。"""
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.unlink(missing_ok=True)
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _presented(path: Path, target: merge_approval.MergeTarget, production: bool) -> tuple[str, Path]:
    """提示の識別子を新しく作り、承認の対象と合わせて `path` へ、承認資料を隣（`material_beside`）へ書いて、識別子と資料のパスを返す。"""
    presented_id = uuid.uuid4().hex
    body = {"presented_id": presented_id, **target._asdict(), "production": production}
    path.parent.mkdir(parents=True, exist_ok=True)
    material = material_beside(path)
    _swap_in(material, _approval_material(target, production))
    _swap_in(path, json.dumps(body, ensure_ascii=False))
    return presented_id, material


def _held_target(shown: dict) -> Optional[merge_approval.MergeTarget]:
    """承認の対象のファイルの中身（`_presented` が書く形）から読んだ承認の対象。形が違えば None。"""
    try:
        return merge_approval.MergeTarget(str(shown["repo"]), int(shown["number"]), str(shown["base"]), str(shown["head"]))
    except (KeyError, TypeError, ValueError):  # noqa: NDF401 ファイル: 形の違う中身は承認の対象が無いとして呼び手が扱う
        return None


def _pr_item_list(number: int, merge_sha: str = "") -> list[dict]:
    """PR の項目。マージした・マージ済みだった PR は、GitHub が返したマージコミットを持つ（単位を流す処理が、スプリントの作業場所を最後の単位のマージ結果まで進めるのに使う。#4369）。"""
    return [{"kind": "pr", "number": number, **({"merge_sha": merge_sha} if merge_sha else {})}]


def _asking(target: merge_approval.MergeTarget, verdict: Verdict, out: Optional[str], summary: str) -> dict:
    """承認の回答を待つ結果。`out` があれば承認の対象と承認資料を書く（書けなければ precondition）。"""
    production = production_merge.reaches_production(verdict)
    metrics: dict[str, Any] = {"gate": GATE_NAME, "verdict": verdict.value, "production": production}
    material: Optional[str] = None
    if out is not None:
        try:
            metrics["presented_id"], written = _presented(Path(out), target, production)
        except OSError as exc:
            return result.stopped(TOOL, "precondition", f"承認の対象を {out} へ書けない: {exc}", items=_pr_item_list(target.number))
        material = str(written)
    routes = {approval_words.APPROVED: None, approval_words.REJECTED: None}
    items = _pr_item_list(target.number)
    return result.result(TOOL, result.GATE, summary, items=items, metrics=metrics, routes=routes, presentation_path=material)


def _stale(target: merge_approval.MergeTarget, detail: str, verdict: Optional[Verdict] = None) -> dict:
    """承認の取り直しで止まる結果。再試行のコマンドは工程の実行側が組む（状態機械の ID と工程を知らないため）。"""
    metrics: dict[str, Any] = {"gate": GATE_NAME}
    if verdict is not None:
        metrics["verdict"] = verdict.value
    return result.stopped(
        TOOL, merge_approval.STALE_KIND, detail, instance=target.head, items=_pr_item_list(target.number), metrics=metrics
    )


def _unapproved(args: argparse.Namespace, target: merge_approval.MergeTarget, verdict: Verdict) -> dict:
    """承認が要って有効な証跡が無いときの結果（`--production-gate` の値で決まる。マージはしていない）。"""
    where = f"#{target.number}（{target.base} 宛て、HEAD {target.head[:12]}）"
    if args.production_gate == production_merge.DEFER:
        metrics = {"gate": GATE_NAME, "merge": "deferred", "verdict": verdict.value}
        summary = f"{where} は本番チャネルへの承認の証跡が無いので、マージをリリース承認ゲートの後へ先送りした"
        return result.result(TOOL, result.OK, summary, items=_pr_item_list(target.number), metrics=metrics)
    if args.production_gate == production_merge.STALE:
        return _stale(target, f"{where} に、今の HEAD とマージ先への本番チャネルの承認の証跡が無い（承認ゲートから質問し直す）", verdict)
    return _asking(target, verdict, args.presented_out, f"{where} は本番チャネルへのマージなので承認の回答を待つ")


def _read_json(path: str) -> Optional[dict]:
    try:
        got = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない記録は無いものとして呼び手が断る
        return None
    return got if isinstance(got, dict) else None


def _approved_mismatch(args: argparse.Namespace, pull: Pull) -> Optional[str]:
    """`--approved-head`・`--approved-base` が今の PR と違えば理由。渡されていなければ None。"""
    if args.approved_head is None and args.approved_base is None:
        return None
    head = args.approved_head if args.approved_head is not None else ""
    base = args.approved_base if args.approved_base is not None else ""
    if not base or base != pull.base_ref:
        return f"承認したマージ先 {base or '（無い）'} が今のマージ先 {pull.base_ref} と違う"
    if not head or not git.sha_matches(head, pull.head_sha):
        return f"承認した HEAD {head[:12] or '（無い）'} が今の HEAD {pull.head_sha[:12]} と違う"
    return None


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

    マージ先などの確かめは、マージ済みの確かめより先にする。
    """
    pull = hub.pulls([args.pr])[args.pr]
    if pull is None:
        return result.stopped(TOOL, "precondition", f"#{args.pr} は PR でない")
    foreign = _foreign(args, pull)
    if foreign is not None:
        detail = f"#{pull.number} の{foreign}"
        return result.stopped(TOOL, "refused", detail, instance=pull.head_sha, items=_pr_item_list(pull.number))
    if pull.merged:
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
    if args.base is None:
        pull = _open_pull(hub, args.branch)
        return pull if pull is not None else _no_open_pull(args.branch)
    # 同じリポジトリの head とマージ先が同じ開いた PR は 1 件だけなので、見つかった時点で読み終える
    opened = hub.open_pulls_of_head(args.branch, enough=1, base=args.base)
    return opened[0] if opened else result.stopped(TOOL, "precondition", f"{args.branch} の {args.base} 宛ての開いた PR が無い")


def _worktree_head(args: argparse.Namespace) -> tuple[Optional[str], Optional[dict]]:
    """`--branch` なら作業場所の HEAD。`--reviewed`（レビューを経た HEAD）と違えば、PR を読まずに止まる `refused` の結果。"""
    if args.branch is None:
        return None, None
    head = git.Git().rev_parse("HEAD")
    if args.reviewed is not None and args.reviewed != head:
        detail = f"作業場所の HEAD {head[:12]} がレビューを経た HEAD {args.reviewed[:12]} と違う"
        return head, result.stopped(TOOL, "refused", detail, instance=head)
    return head, None


def _held_mismatch(args: argparse.Namespace, pull: Pull, target: merge_approval.MergeTarget) -> Optional[dict]:
    """承認した対象（`--approved-head`・`--approved-base`）か、`--pr` のときのレビューを経た HEAD が今の PR と違えば止まる結果。"""
    mismatch = _approved_mismatch(args, pull)
    if mismatch is not None:
        return _stale(target, f"#{pull.number} の{mismatch}（承認ゲートから質問し直す）")
    if args.reviewed is not None and args.pr is not None and not git.sha_matches(args.reviewed, pull.head_sha):
        detail = f"#{pull.number} の HEAD がレビューを経た HEAD {args.reviewed[:12]} と違う"
        return result.stopped(TOOL, "refused", detail, instance=pull.head_sha)
    return None


def _dequeue_queued(hub: GitHub, pull: Pull) -> None:
    """読んだ PR がマージキューに入っていれば外す（止まると返した後に、GitHub のキューがマージしないようにする）。"""
    if pull.queued:
        hub.dequeue(pull.number)


def _approved_by(
    args: argparse.Namespace,
    hub: GitHub,
    pull: Pull,
    target: merge_approval.MergeTarget,
    verdict: Verdict,
    seen: Optional[list[github_mod.Authored]] = None,
) -> tuple[Optional[str], Optional[dict]]:
    """承認が要る判定なら、今の承認の対象への証跡の担い手。証跡が無ければ、マージキューから外して `--production-gate` の結果。
    token の利用者のアカウント ID を読めなければ、マージキューから外して `precondition`（`merge_approval.NO_LOGIN`）。"""
    if not production_merge.needs_approval(verdict):
        return None, None
    unreadable: Optional[dict] = None
    try:
        row = _approval(hub, target, seen)
    except merge_approval.TrailError as exc:
        # token の利用者を読めず証跡を数えられない。承認し直しても変わらないので approval_stale にせず precondition で止まる
        row = None
        unreadable = result.stopped(TOOL, "precondition", str(exc), instance=target.head, items=_pr_item_list(target.number))
    if row is not None:
        return row.by, None
    _dequeue_queued(hub, pull)
    return None, unreadable if unreadable is not None else _unapproved(args, target, verdict)


def _failed_checks(args: argparse.Namespace, hub: GitHub, pull: Pull) -> Optional[dict]:
    """`--required` を受けたら、マージする HEAD のチェックの結論を待つ。通らなければ止まる結果。

    読むのは、今の PR と同じだと確かめた HEAD のコミットそのもので、待つ間に PR の HEAD が動いて戻っても別のコミットの結果を読まない。
    """
    if not args.required:
        return None
    watch = Watch(watch_head(hub, pull.head_sha, list(args.required), list(args.test)), args.budget, on_round=_progress)
    watched = watch.run()
    kind = watched.cause_by(Classifier(args.test))
    return None if kind is None else _report(args, pull, hub, watched, kind)


def _merged(
    args: argparse.Namespace, target: merge_approval.MergeTarget, outcome: MergeOutcome, verdict: Verdict, approved_by: Optional[str]
) -> dict:
    """`GitHub.merge` の結果から結果 JSON を組む。"""
    items = _pr_item_list(target.number)
    if outcome.kind == _REJUDGED:
        return _unapproved(args, target, Verdict(outcome.detail))
    if outcome.kind == merge_approval.STALE_KIND:
        return _stale(target, outcome.detail)
    if outcome.kind == github_merge.TARGET_MOVED:
        return _moved(args, target, outcome.detail, outcome.head_sha)
    if outcome.merged:
        metrics: dict[str, Any] = {"merge": "merged", "verdict": verdict.value}
        if approved_by is not None:
            metrics["approved_by"] = approved_by
        return result.result(TOOL, result.OK, outcome.detail, items=_pr_item_list(target.number, outcome.merge_sha), metrics=metrics)
    kind = outcome.kind if outcome.kind is not None else "unknown"
    return result.stopped(TOOL, kind, outcome.detail, instance=outcome.head_sha, items=items)


def _moved(args: argparse.Namespace, target: merge_approval.MergeTarget, detail: str, head_sha: Optional[str]) -> dict:
    """読んだ後に PR の HEAD かマージ先が動いたときの結果（直前の確かめの `TARGET_MOVED` と `read_pair` の `PairMoved`）。
    承認の対象を持つ呼び手（承認ゲートの後のマージ・stale）は、初めの読み取りで見つけたときと同じく承認を取り直す。"""
    if args.approved_head is not None or args.production_gate == production_merge.STALE:
        return _stale(target, f"{detail}（承認ゲートから質問し直す）")
    return result.stopped(TOOL, "refused", detail, instance=head_sha, items=_pr_item_list(target.number))


class _Held(NamedTuple):
    """`_Rejudge` がマージの直前に照らす、初めの判定で読んだ値。`text` はマージ先の設定の本文、`approved_config` と
    `bound` は提示に結び付いたマージ（#4795）の `--approved-config` と照らす今の値。"""

    text: Optional[str] = None
    approved_config: Optional[str] = None
    bound: Optional[merge_approval.BoundNow] = None


class _Rejudge:
    """`GitHub.merge` の直前の確かめで、読み直したプロジェクトのファイルから本番チャネルを判定し直す関数（`MergeExpect.rejudge`）。

    判定し直してマージへ進むときは、判定し直した値を `verdict` に採り、成功の結果へ引き継ぐ（だれの承認でどの経路のマージを
    したかを結果に残す）。承認が要れば今の承認の対象への証跡の担い手を `approved_by` に採り、要らなければ空にする。
    判定し直さなかったとき（設定の oid が同じ）は初めの判定と担い手のまま。

    提示に結び付いたマージ（`held` の `approved_config` と `bound`。#4795）では、判定し直す前に照らす。設定の本文が初めの判定の本文 `held.text` と
    違えば（oid が `--approved-config` と違う）、承認が要らない判定に変わっていても `approval_stale` で止まる。`bound` があれば
    コメントの一覧を読み直し、`--approval` が今も有効な最新の承認かを確かめる（CI を待つ間に記録された却下で止まる）。
    """

    def __init__(
        self,
        hub: GitHub,
        pull: Pull,
        target: merge_approval.MergeTarget,
        verdict: Verdict,
        approved_by: Optional[str],
        held: _Held = _Held(),
    ) -> None:
        self._hub, self._pull, self._target = hub, pull, target
        self.verdict, self.approved_by = verdict, approved_by
        self.held = held

    def __call__(self, text: Optional[str]) -> Optional[MergeOutcome]:
        if self.held.approved_config is not None and text != self.held.text:
            detail = (
                f"#{self._pull.number} のマージ先の設定がマージの直前に承認したバージョン {self.held.approved_config[:12]} から変わった"
            )
            return MergeOutcome(False, merge_approval.STALE_KIND, f"{detail}（{_REMAKE}）", self._pull.head_sha)
        seen: Optional[list[github_mod.Authored]] = None
        if self.held.bound is not None:
            seen = self._hub.comments(self._pull.number)
            void = merge_approval.bound_void(seen, self._hub.viewer(), self._hub.trusts, self.held.bound)
            if void is not None:
                return MergeOutcome(False, merge_approval.STALE_KIND, _void_detail(self._pull, self.held.bound, void), self._pull.head_sha)
        again = _verdict_of(self._hub, self._pull.base_ref, text, self._hub.repo)
        if not production_merge.needs_approval(again):
            # 承認の要らない経路でマージするので、初めの判定で読んだ担い手を結果に残さない
            self.verdict, self.approved_by = again, None
            return None
        try:
            row = _approval(self._hub, self._target, seen)
        except merge_approval.TrailError as exc:
            # 初めの判定と同じく、token の利用者を読めなければ precondition（approval_stale にしない）。
            # キューにある PR は、`GitHub.merge` が確かめの応答の最新のキューの状態で外す
            return MergeOutcome(False, "precondition", str(exc), self._pull.head_sha)
        if row is not None:
            self.verdict, self.approved_by = again, row.by
            return None
        return MergeOutcome(False, _REJUDGED, again.value, self._pull.head_sha)


# 提示に結び付いたマージが止まったときに添える再開の手順（release の手順 4 の approval_stale の行）
_REMAKE = ci_queue.REMAKE


def _void_detail(pull: Pull, bound: merge_approval.BoundNow, why: str) -> str:
    return f"#{pull.number} の承認した回答 {bound.approval} が、今の有効な回答ではない（{why}。{_REMAKE}）"


def _bound_of(args: argparse.Namespace, pull: Pull, pair: release_config.ConfigPair) -> Optional[merge_approval.BoundNow]:
    """`--presentation`・`--approval` を受けたら、照らす今の値。受けなければ None。"""
    if args.approval is None:
        return None
    merger = route_decide.Merger.NDF_CI_MERGE.value
    return merge_approval.BoundNow(args.presentation, args.approval, pull.head_sha, pull.base_ref, pair.base.oid, merger)


def _bound_check(
    args: argparse.Namespace,
    hub: GitHub,
    pull: Pull,
    target: merge_approval.MergeTarget,
    pair: release_config.ConfigPair,
    seen: Optional[list[github_mod.Authored]],
) -> Optional[dict]:
    """提示に結び付いたマージ（#4795）の照らし合わせ。`--approved-config` が今のマージ先の設定のバージョンと違うか、`--approval` が今の有効な最新の
    承認でなければ、承認が要るかによらず `approval_stale` で止まる結果。止まる前に、PR がマージキューにあれば外す
    （止まると返した後に、失効した承認でキューがマージしない）。通れば None。"""
    detail: Optional[str] = None
    if args.approved_config is not None and pair.base.oid != args.approved_config:
        now = pair.base.oid[:12] if pair.base.oid else "（無い）"
        detail = f"#{pull.number} のマージ先の設定のバージョン {now} が、承認したバージョン {args.approved_config[:12]} と違う（{_REMAKE}）"
    bound = _bound_of(args, pull, pair)
    if detail is None and bound is not None:
        void = merge_approval.bound_void(seen if seen is not None else [], hub.viewer(), hub.trusts, bound)
        detail = _void_detail(pull, bound, void) if void is not None else None
    if detail is None:
        return None
    stale = _stale(target, detail)
    if pull.queued or pair.pull.in_queue:
        now, mine = ci_queue.Held(pair.pull.enqueued_at, pair.base.oid), args.approval if args.approval is not None else 0
        stale["outputs"] = {"dequeue": ci_queue.release_hold(hub, pull, mine, now, "古いマージのコマンド", seen)}
    return stale


class _Plan(NamedTuple):
    """`_method_check` が決めたマージの送り方。`tip` があれば規則の無い `strict` の早送りで、`branch` をそこから進める。"""

    tip: Optional[str] = None
    branch: str = ""
    commit: str = ""
    # 真なら提示に結び付いたマージを merge queue で入れ、キューを出るまで待つ（`ci_queue.merge_bound`。#4795）
    queue: bool = False


def _strategy_of(text: Optional[str]) -> Optional[branch_strategy.Strategy]:
    """マージ先の設定の本文から読んだブランチ戦略。読めない・検査を通らなければ None。"""
    try:
        return branch_strategy.of_project(json.loads(text)) if text is not None else None
    except (ValueError, TypeError, branch_strategy.StrategyError):  # noqa: NDF401 ファイル: 読めない設定は呼び手が扱う
        return None


# `--approved-config` を受けたマージで、確定の時点で承認した条件（マージ先・その HEAD・設定のバージョン）を強制できない進め方の直し方
_UNENFORCEABLE = {
    merge_method.DIRECT: "merge.method を merge-queue か規則の無い strict にするか、approval.via: review か merge.actor: human を使う",
    merge_method.STRICT: "merge.method を merge-queue にするか、approval.via: review か merge.actor: human を使う",
}


def _method_check(args: argparse.Namespace, hub: GitHub, pull: Pull, pair: release_config.ConfigPair) -> tuple[_Plan, Optional[dict]]:
    """本番のブランチ宛ての PR で、マージ先の設定の `merge.method` を GitHub の規則と照らす（#4795 の条件 5）。

    食い違えば、マージの要求を送らずに `refused` で止まる結果。`--approved-config` を受けたら、確定の時点で承認した条件を
    強制できない `direct` と規則がある `strict` を、確かめる前に止める。設定を読めないときは、`--approved-config` を受けたら
    止め、受けなければ確かめずにこれまでどおり進む。本番宛てでなければ確かめない。"""
    strategy = _strategy_of(pair.base.text)
    bound = args.approved_config is not None
    if strategy is None:
        if bound:
            return _Plan(), _refused(pull, f"マージ先 {pull.base_ref} の設定を読めず、merge.method を確かめられない")
        return _Plan(), None
    if pull.base_ref != strategy.production:
        return _Plan(), None
    method, commit = strategy.merge_method, strategy.merge_commit
    if bound and method == merge_method.DIRECT:
        return _Plan(), _refused(pull, f"merge.method が direct では承認した条件をマージの確定の時点で守れない。{_UNENFORCEABLE[method]}")
    if bound and method == merge_method.QUEUE:
        return _queue_plan(hub, pull, pair, commit)
    facts = hub.method_rules(pull.base_ref, pair.strict_protected, pair.protected)
    if facts is None:
        return _Plan(), _refused(pull, f"マージ先 {pull.base_ref} の規則を読めない（merge.method を確かめずにマージしない）")
    if bound and method == merge_method.STRICT and facts.present:
        detail = f"規則がある strict では承認したマージ先をマージの確定の時点で守れない。{_UNENFORCEABLE[method]}"
        return _Plan(), _refused(pull, detail)
    contains, tip = hub.compare_tip(pull.base_ref, pull.head_sha) if method == merge_method.STRICT else (None, "")
    why = merge_method.rule_refusal(method, commit, facts, contains)
    if why is not None:
        return _Plan(), _refused(pull, why)
    if method == merge_method.STRICT and not facts.present:
        return _Plan(tip, pull.base_ref, commit), None
    return _Plan(), None


def _queue_plan(hub: GitHub, pull: Pull, pair: release_config.ConfigPair, commit: str) -> tuple[_Plan, Optional[dict]]:
    """`--approved-config` を受けた `merge-queue` のマージ: 規則の一覧を 1 回読み、進め方とキューの検査を照らせる構成かを確かめる。"""
    try:
        rules = hub.branch_rules(pull.base_ref)
    except github_mod.GitHubError:  # 読めない規則ではキューへ入れずに止める
        return _Plan(), _refused(pull, f"マージ先 {pull.base_ref} の規則を読めない（merge.method を確かめずにマージしない）")
    facts = method_facts_of(rules, pair.strict_protected, pair.protected)
    flow = merge_method.queue_workflow(rules)
    text = github_queue.rule_workflow_text(hub, flow.repository_id, flow.path, flow.sha) if flow is not None else None
    why = merge_method.rule_refusal(merge_method.QUEUE, commit, facts, None) or merge_method.queue_refusal(
        rules, github_queue.actions_app_id(hub), text
    )
    return (_Plan(), _refused(pull, why)) if why is not None else (_Plan(queue=True), None)


def _refused(pull: Pull, detail: str) -> dict:
    return result.stopped(TOOL, "refused", f"#{pull.number}: {detail}", instance=pull.head_sha, items=_pr_item_list(pull.number))


def _fast_forward(
    hub: GitHub,
    pull: Pull,
    pair: release_config.ConfigPair,
    plan: _Plan,
    rejudge: _Rejudge,
    expect_head: Optional[str],
) -> MergeOutcome:
    """規則の無い `strict` の早送り。`GitHub.merge` を通らないので、先に同じ `github_merge.preflight` で、マージ済み・作業場所か
    承認の HEAD `expect_head` と PR の HEAD の食い違い・決めていない残リスクの行を断る。直前に設定と PR を読み直し（`read_pair`。
    PR が動いていれば `TARGET_MOVED`）、設定が変わったか提示に結び付いたマージなら `_Rejudge` で照らしてから、照らし合わせた HEAD
    `plan.tip` から本番のブランチが動いていないときだけ進める（`merge_method.fast_forward`）。"""
    tip = plan.tip
    assert tip is not None  # 呼び手は早送りの送り方（`tip` がある `_Plan`）だけを渡す
    early = github_merge.preflight(pull, pull.number, expect_head)
    if early is not None:
        return early
    try:
        again = release_config.read_pair(hub, pull.number, pull.base_ref, pull.head_sha)
    except release_config.PairMoved as exc:
        return MergeOutcome(False, github_merge.TARGET_MOVED, str(exc), pull.head_sha)
    if again.base.oid != pair.base.oid or rejudge.held.bound is not None:
        stop = rejudge(again.base.text)
        if stop is not None:
            return stop
    return merge_method.fast_forward(hub, plan.branch, tip, pull, plan.commit, land.fast_forward_message(pull, tip))


def _invalid_args(args: argparse.Namespace) -> Optional[dict]:
    """`_merge` の引数の組み合わせを確かめ、足りなければ `invalid` で止まる結果を返す。"""
    if args.branch is None and args.pr is None:
        return result.stopped(TOOL, "invalid", "--branch か --pr のどちらかを渡す")
    if (args.approved_head is None) != (args.approved_base is None):
        return result.stopped(TOOL, "invalid", "--approved-head と --approved-base は組で渡す")
    if args.required and args.budget is None:
        return result.stopped(TOOL, "invalid", "--required を渡すときは --budget も渡す")
    if (args.presentation is None) != (args.approval is None):
        return result.stopped(TOOL, "invalid", "--presentation と --approval は組で渡す")
    if args.approval is not None and args.approved_config is None:
        return result.stopped(TOOL, "invalid", "--approval を渡すときは --approved-config も渡す")
    return None


def _before_reading(args: argparse.Namespace, hub: GitHub, pull: Pull, target: merge_approval.MergeTarget) -> Optional[dict]:
    """設定を読む前の確かめ。承認した対象が今の PR と違えば（キューから外して）止まる結果、`--required` のチェックが
    落ちれば止まる結果。通れば None。"""
    stopped = _held_mismatch(args, pull, target)
    if stopped is not None:
        _dequeue_queued(hub, pull)
        return stopped
    return _failed_checks(args, hub, pull)


def _approval_of(
    args: argparse.Namespace,
    hub: GitHub,
    pull: Pull,
    target: merge_approval.MergeTarget,
    pair: release_config.ConfigPair,
    verdict: Verdict,
) -> tuple[Optional[str], Optional[merge_approval.BoundNow], Optional[dict]]:
    """提示に結び付いたマージの照らし合わせ（`_bound_check`）と、工程の `release-merge`（`--production-gate stale`）の CD の扱う PR の
    照らし合わせ（`trail.cd_mvv_stale`。#4795）と承認の証跡の判定（`_approved_by`）。証跡の担い手・照らす今の値と、止まるときの結果を返す。"""
    bound = _bound_of(args, pull, pair)
    cd = trail.cd_now(hub, pull, pair) if args.production_gate == production_merge.STALE else None
    # 照らし合わせと証跡の判定は同じ 1 回の一覧を使う（提示に結び付いたマージと CD の扱う PR では、承認が要らない判定でも読む）
    seen = hub.comments(pull.number) if cd is not None or (bound is not None and pair.base.oid == args.approved_config) else None
    stale = _bound_check(args, hub, pull, target, pair, seen)
    old = trail.cd_mvv_stale(hub, pull, cd, seen) if stale is None and cd is not None and seen is not None else None
    stale = _stale(target, f"#{pull.number} の{old.detail}") if old is not None else stale
    if stale is not None:
        return None, bound, stale
    approved_by, unapproved = _approved_by(args, hub, pull, target, verdict, seen)
    return approved_by, bound, unapproved


def _merge(args: argparse.Namespace) -> dict:
    """PR を、確かめ・本番チャネルの判定・承認の証跡の確かめを通してから `GitHub.merge` でマージする（#2602・#4409）。

    本文に決めていない「マージの前に決める」残リスクの行（`- [ ]`）が残れば、マージせずに `refused` で止まり、残った行を理由に出す。
    `--reviewed`（レビューを経た HEAD）が作業場所の HEAD と違えば、PR を読まずに `refused` で止まる（#3879 決定 2）。
    `--pr` に `--branch`・`--base` を添えた呼び出しは、head・マージ先・リポジトリの違う PR と、マージされず閉じた PR を
    要求を送らずに `refused` にする（#4369）。直前の確かめは、判定の前に読んだマージ先と照らすので、`--base` も守られる。
    `--approved-head`・`--approved-base` を受けたら、判定の前に今の PR と照らし、違えば判定によらず `approval_stale` で止まる。
    マージ先が自動反映の本番チャネル（判定の値が `automatic`・`unset`・`unknown`）なら、今の承認の対象への証跡があるときだけ
    マージし、無ければ `--production-gate` の形で終える。
    `--required` を受けたら、承認した対象を今の PR と照らした後に、マージする HEAD のチェックを待つ。マージ済みの PR は待たない。
    待つ間に HEAD かマージ先が変われば、`GitHub.merge` の直前の確かめが止める。

    マージ先の設定と PR の状態は `release_config.read_pair` の 1 回の照会で読む（#4795）。`--approved-config`・`--presentation`・
    `--approval`（提示に結び付いたマージ）を受けたら、承認の判定の前に `_bound_check` で照らし、マージの直前にも `_Rejudge` で
    必ず照らし直す。本番のブランチ宛ての PR は `_method_check` で `merge.method` を GitHub の規則と照らし、規則の無い `strict` は
    早送りで入れる。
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
    target = _pr_target(hub, pull)
    stopped = _before_reading(args, hub, pull, target)
    if stopped is not None:
        return stopped
    head = args.approved_head if args.approved_head is not None else head
    try:
        pair = release_config.read_pair(hub, pull.number, pull.base_ref, pull.head_sha)
    except release_config.PairMoved as exc:
        return _moved(args, target, str(exc), pull.head_sha)
    verdict = _verdict_of(hub, pull.base_ref, pair.base.text, pair.base.repo)
    approved_by, bound, unapproved = _approval_of(args, hub, pull, target, pair, verdict)
    if unapproved is not None:
        return unapproved
    plan, refused = _method_check(args, hub, pull, pair)
    if refused is not None:
        return refused
    rejudge = _Rejudge(hub, pull, target, verdict, approved_by, _Held(pair.base.text, args.approved_config, bound))
    return _send_merge(args, hub, _Reading(pull, target, pair), plan, rejudge, head)


def _send_merge(args: argparse.Namespace, hub: GitHub, got: "_Reading", plan: _Plan, rejudge: _Rejudge, head: Optional[str]) -> dict:
    """決めた送り方でマージを送る: 提示に結び付いた merge queue（キューを出るまで待つ）・規則の無い `strict` の早送り・`GitHub.merge`。"""
    pull, pair = got.pull, got.pair
    expect_head = head if head is not None else pull.head_sha
    if plan.queue:
        return _queue_merge(args, hub, got, rejudge, expect_head)
    if plan.tip is not None:
        outcome = _fast_forward(hub, pull, pair, plan, rejudge, head)
    else:
        expect = MergeExpect(
            pull, pull.base_ref, pull.head_sha, PROJECT_FILE, pair.base.oid, rejudge, always=rejudge.held.bound is not None
        )
        outcome = hub.merge(pull.number, expect_head=expect_head, method=args.method, expect=expect)
    return _merged(args, got.target, outcome, rejudge.verdict, rejudge.approved_by)


class _Reading(NamedTuple):
    """`_merge` が読んだ PR・承認の対象・設定の照会の応答。"""

    pull: Pull
    target: merge_approval.MergeTarget
    pair: release_config.ConfigPair


def _queue_merge(args: argparse.Namespace, hub: GitHub, got: _Reading, rejudge: _Rejudge, expect_head: str) -> dict:
    """提示に結び付いたマージを merge queue で入れ、キューを出るまで待つ（`ci_queue.merge_bound`。#4795）。"""
    pull, pair = got.pull, got.pair
    assert rejudge.held.bound is not None  # 呼び手は提示に結び付いたマージだけを渡す

    def send(before: Any) -> MergeOutcome:
        expect = MergeExpect(pull, pull.base_ref, pull.head_sha, PROJECT_FILE, pair.base.oid, rejudge, True, before, queue_only=True)
        return hub.merge(pull.number, expect_head=expect_head, method=args.method, expect=expect)

    def finish(outcome: MergeOutcome) -> dict:
        return _merged(args, got.target, outcome, rejudge.verdict, rejudge.approved_by)

    argv = [TOOL, *args.argv]
    waiting = ci_queue.Waiting(hub, pull, rejudge.held.bound, hub.viewer(), ci_queue.wait_seconds(args), send, finish, argv)
    return ci_queue.merge_bound(waiting, pair)


def _ask_approval(args: argparse.Namespace) -> dict:
    """`--branch` の PR の承認の対象を承認資料と提示のファイルに書き、承認の回答を待つ（プランの中の承認ゲート `{{gate}}`）。"""
    hub = _hub(args)
    pull = _open_pull(hub, args.branch)
    if pull is None:
        return _no_open_pull(args.branch)
    verdict, _ = _judge_pr(hub, pull)
    target = _pr_target(hub, pull)
    return _asking(target, verdict, args.presented_out, f"#{pull.number} のマージの承認の回答を待つ")


def _refused_answer(detail: str, number: Optional[int] = None) -> dict:
    return result.stopped(TOOL, "refused", detail, items=_pr_item_list(number) if number is not None else [])


def _answer_with_shown(args: argparse.Namespace) -> tuple[Optional[tuple[dict, dict]], Optional[dict]]:
    """回答の記録と、その回答先の提示（承認の対象のファイルの中身）。利用者の今の提示への回答でなければ、断る結果。"""
    record = _read_json(args.answer_record)
    if record is None:
        return None, _refused_answer(f"回答の記録 {args.answer_record} が無い（ndf plan next --answer <回答> --by human で回答する）")
    if record.get("by") != actors.HUMAN:
        detail = f"回答した者 {record.get('by')} は利用者（{actors.HUMAN}）でないので、マージの承認の証跡を書かない"
        return None, _refused_answer(detail)
    answer = record.get("answer")
    if answer not in approval_words.ANSWERS:
        return None, _refused_answer(f"回答 {answer} は {' / '.join(approval_words.ANSWERS)} のどれでもない")
    shown = _read_json(args.presented)
    presented_id = record.get("presented_id")
    if shown is None or not presented_id or shown.get("presented_id") != presented_id:
        return None, _refused_answer("回答の記録が今の提示（承認の対象のファイル）への回答でない（プランを流し直して回答し直す）")
    return (record, shown), None


def _unchanged_target(args: argparse.Namespace, hub: GitHub, shown: dict) -> tuple[Optional[merge_approval.MergeTarget], Optional[dict]]:
    """今の PR の承認の対象。提示した承認の対象か「本番へ反映されるか」が今の PR と違えば、止まる結果。"""
    pull = _open_pull(hub, args.branch)
    if pull is None:
        return None, _no_open_pull(args.branch)
    now = _pr_target(hub, pull)
    held = _held_target(shown)
    if held is None:
        return None, _refused_answer(f"承認の対象のファイル {args.presented} の形が違う", pull.number)
    if not held.same(now):
        detail = f"#{pull.number} の承認の対象が質問の後に変わった（今は {now.base} 宛て、HEAD {now.head[:12]}）"
        return None, _refused_answer(detail, pull.number)
    # 本番へ反映されるかも提示から変わっていないかを照らす（工程の承認ゲートと同じ。設定の読み取りは利用者も同じ要求で読む）
    verdict, _ = _judge_pr(hub, pull)
    production = production_merge.reaches_production(verdict)
    if shown.get("production") is not production:
        reach = "反映される" if production else "反映されない"
        return None, _refused_answer(
            f"#{pull.number} は質問の後にマージ先の設定が変わり、このマージは本番へ{reach}ようになった"
            "（プランを流し直し、出し直した資料で回答し直す）",
            pull.number,
        )
    return now, None


def _answer(args: argparse.Namespace) -> dict:
    """プランの実行が書いた回答の記録を、提示した承認の対象と今の PR に照らしてから、マージの承認の証跡に書く
    （本番へ反映されないマージの承認は、照らすだけで書かない）。

    書くのは、回答した者が利用者（`human`）で、記録の提示の識別子が提示のファイルの識別子と同じで、提示した承認の対象と
    「本番へ反映されるか」が今の PR と同じときだけで、担い手はいつも `user` である。端末から直に打っても、回答の記録が無ければ書かない（決定 7）。
    """
    answered, refused = _answer_with_shown(args)
    if answered is None:
        return refused
    record, shown = answered
    hub = _hub(args)
    target, stopped = _unchanged_target(args, hub, shown)
    if target is None:
        return stopped
    answer, production = str(record.get("answer")), shown.get("production") is True
    record_id = f"{record.get('run')}:{record.get('step')}:{record.get('presented_id')}"
    row = merge_approval.MergeRow(answer, merge_approval.USER_BY, target, production, record_id)
    # 書くかの規則（本番へ反映されない承認は書かない・却下は書く・同じ記録は重ねない）は write_answer_row が持つ（決定 3）
    written = merge_approval.write_answer_row(hub, row, hub.viewer(), production)
    summaries = {
        merge_approval.WRITTEN: f"#{target.number} へ回答 {answer} のマージの承認の証跡を書いた",
        merge_approval.ALREADY: f"#{target.number} へ回答 {answer} のマージの承認の証跡を既に書いてあった",
        merge_approval.NOT_REQUIRED: f"#{target.number} は本番へ反映されないので、回答 {answer} の証跡は書かない",
    }
    metrics = {"answer": answer, "written": written == merge_approval.WRITTEN}
    return result.result(TOOL, result.OK, summaries[written], items=_pr_item_list(target.number), metrics=metrics)


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    # 同じ照らし合わせで打ち直すコマンド（キューの待ちの期限の後の `--requeue`）は、受けた引数をそのまま使う
    args.argv = list(argv)
    try:
        out = args.run(args)
    except github_mod.GitHubError as exc:
        kind = "infra_wait" if exc.retry_after is not None else "unknown"
        out = result.stopped(TOOL, kind, str(exc), retry_after=exc.retry_after)
    except git.GitError as exc:
        out = result.stopped(TOOL, "precondition", str(exc))
    except merge_approval.TrailError as exc:
        out = result.stopped(TOOL, "refused", str(exc))
    return result.emit(out)
