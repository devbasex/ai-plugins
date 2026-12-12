"""ラウンドテスト（#4850 の決定 5・6）と静的解析（#5304 の決定 9）と、その後の終わり方・責了の記録（決定 3）。`drive` から、
修正の後（修正が要らなければレビューの後）に呼ぶ。

静的解析は、修正の入ったラウンドではテストが通った後に実行する。修正の無いラウンドは、収束・責了と決まりかけたときに、今の HEAD と
設定の合格が前のラウンドの記録に無ければ実行する（`ensure_lint`）。どちらも `lint_step` の呼び出し（`round_lint.check`）を通る。

`drive.py` をファイルの上限（`rules.json` の `max_lines`）の内に収めるために分けた。状態ファイルへは `run.save()` で書き、
`drive` を import しない。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.github import GitHubError
from ndf.core.route import lint
from ndf.domains.crossreview import (
    drive_mvv,
    fixer,
    fixgate_decide,
    reviewing,
    round_ci,
    round_lint,
    round_tests,
    scope_decide,
    store,
    threads,
)
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.crossreview.fixer import Launcher
from ndf.domains.crossreview.settings import DriveStopped
from ndf.testing import slots

CHANGES_REQUIRED = fixgate_decide.CHANGES_REQUIRED
# ラウンドの記録のテストの修正の並びのキー（#4850 の決定 6）
TEST_FIXES = rd.TEST_FIXES
# ラウンドの記録の CI の読み取りのキー（#4850 の決定 7）
CI_KEY = "ci"
# CI の結果を読めないときの注意（待たずに進む。#4850 の決定 7）
CI_UNREAD = "CI の結果を読めない（待たずに進み、次のラウンドで読み直す）: {error}"
# (b) の停止でラウンドテストの設定を読めないときの注意（#5108）
STOPPED_UNREAD = "止まる時点のラウンドテストの設定を読めないので、開き直したときに回し直す: {reason}"
# 設定を最初に読んだ時点の作業場所の HEAD と、設定を読んだコミットで `test.suites` の値が違うとき・比べられないときの注意。
# 設定を読んだコミットは `--base` がブランチならそのブランチの先頭で、PR のマージ先とは限らないので、マージ先とは書かない。
# 確かめた事実（実際に読んだ参照先とその時点・値の差か比べられなかったこと・ラウンドテストが使う設定）だけを伝える。設定は
# 起動の中で 1 回だけ読むので、後で修正担当が HEAD を進めても注意は読み直さない。作業場所の HEAD は未送信のコミットがあれば
# GitHub の PR の先頭と違うので、PR とは書かない。どちらの側が変えたかも、実行したかも言わない（実行の有無と件数はテストの
# 記録が伝える。Value 13）
_USES = "ラウンドテストはコミット {base} の設定を使う"
_READ_HEAD = "設定を最初に読んだ時点の作業場所の HEAD"
SUITES_DIFFER = f"{_READ_HEAD}と設定を読んだコミット {{base}} で `{round_tests.PROJECT_FILE}` の `test.suites` が違う。{_USES}"
SUITES_UNCOMPARED = (
    f"{_READ_HEAD}の `{round_tests.PROJECT_FILE}` が JSON でなく、`test.suites` が設定を読んだコミット {{base}} と同じかを"
    f"確かめられない。{_USES}"
)


@dataclass
class LintState:
    """1 回の起動の静的解析の状態（`drive._Run.lint`）。設定は最初に要った時に 1 回だけ読む（`read`）。`env_allow` は子へ渡して
    よい追加の変数の名前、`last` はこのラウンドで最後に実行した静的解析の記録。"""

    read: bool = False
    approved: Optional[round_lint.Approved] = None
    digest: Optional[str] = None
    env_allow: Sequence[str] = ()
    last: Optional[dict[str, Any]] = None


class _LintRun(NamedTuple):
    """`round_lint.LintRun`。"""

    cfg: Any
    log_dir: Path
    record_pass: bool
    runner: lint.Runner
    clock: Callable[[], float]
    lint_env_allow: Sequence[str]


def _lint_log(cfg: Any) -> tuple[Path, bool]:
    """静的解析の出力の保存先と、合格の記録を書くか。`--lint-log-dir` の無い起動は状態の保存先の下で、合格の記録を書かない。"""
    # `lint_log_dir` は `run` の引数を足すユニットが `RunConfig` に持たせる（それまでは欄が無い）
    given = getattr(cfg, "lint_log_dir", "")
    return (Path(given) if given else cfg.state_dir / "lint"), bool(given)


def lint_settings(run: Any) -> Optional[str]:
    """静的解析の設定を 1 回だけ読み、指紋（`round_lint.settings_digest`）を返す。キーを用意できなければ None。
    suite と上限はマージ先から、子へ足す環境変数の名前はリモートの既定ブランチから読む。手元で実行しない PR は suite を起動しない
    ので、名前を読まない。"""
    state: LintState = run.lint
    if not state.read:
        test_settings(run)
        state.approved = round_lint.approved_suites(run.test_section)
        if state.approved.suites and run.local_ok:
            state.env_allow = lint.default_branch_env_allow(run.cfg.worktree)
        try:
            secret = lint.stamp_secret(_lint_log(run.cfg)[0])
        except OSError as exc:
            run.warnings.append(f"静的解析の記録の保存先を使えない: {exc}")
            secret = None
        state.digest = round_lint.settings_digest(state.approved, secret, state.env_allow)
        state.read = True
    return state.digest


def lint_step(run: Any) -> round_tests.LintStep:
    """`round_lint.check` を、手元で実行してよいかの今の値と 1 ラウンドの時間（`round_lint.Budget`）で包んだ呼び出し。実行した結果
    は `run.lint.last` に記録の形で置き、違反の並び（通れば空）を返す。"""
    digest = lint_settings(run)
    state: LintState = run.lint
    log_dir, record_pass = _lint_log(run.cfg)
    given = _LintRun(run.cfg, log_dir, record_pass, slots.run_command, time.monotonic, state.env_allow)
    budget = round_lint.Budget()

    def step(head: str) -> list[round_tests.Executed]:
        if state.approved is None:
            raise RuntimeError("静的解析の設定を読む前に静的解析を実行した")
        checked = round_lint.check(given, state.approved, budget, run.local_ok)
        state.last = round_lint.lint_record(checked.status, head, digest, checked.ran, 0)
        return round_lint.as_executed(checked.ran, head) if checked.status == round_lint.FAILED else []

    return step


def lint_recorded(rounds: Sequence[Mapping[str, Any]], head: str, digest: Optional[str], local_ok: bool) -> bool:
    """今の HEAD と設定の静的解析が、合格としてラウンドの記録に残っているか。`untrusted` は今回も手元で実行しないときだけ合格に
    数え、指紋を作れない回（`digest` が None）は一致としない。"""
    if digest is None:
        return False
    passing = (round_lint.PASSED, round_lint.NONE) if local_ok else (round_lint.PASSED, round_lint.NONE, round_lint.UNTRUSTED)
    for row in rounds:
        found = row.get(rd.LINT)
        if isinstance(found, Mapping) and found.get("head") == head and found.get("settings") == digest and found.get("status") in passing:
            return True
    return False


def ensure_lint(run: Any, round_no: int, record: dict[str, Any], start: str, launch: Launcher) -> Optional[str]:
    """静的解析の記録の無いラウンドで収束・責了する前に、今の HEAD と設定の合格が無ければ静的解析を実行する。違反があれば修正担当に
    直させ、テストから実行し直す。実行したらテストの `status`（実行できなければ `errored`）を返し、実行しなければ None。"""
    if rd.LINT in record:
        return None
    digest, head = lint_settings(run), run.g.rev_parse("HEAD")
    if lint_recorded(store.list_of(run.data, store.ROUNDS), head, digest, run.local_ok):
        return None
    tests = record[fin.TESTS]
    resume = round_tests.LintResume(int(tests["fix_attempts"]), tests, head)
    return _round_tests(run, round_no, record, start, launch, resume)


def read_ci(run: Any, round_no: int, head: str) -> Optional[dict[str, Any]]:
    """ラウンドの始めに PR の HEAD の CI を 1 回だけ読む（待たない）。口が無い・必須のチェックが無ければ None。読めなければ
    注意に 1 行残して None（次のラウンドで読み直す）。"""
    port = run.ci_for() if run.ci_for is not None else None
    if port is None:
        return None
    previous = store.last_round(run.data).get(CI_KEY)
    try:
        names = round_ci.ci_names(run.cfg.worktree)
        return round_ci.read_round_ci(port, head, names, run.ci_seen, previous if isinstance(previous, dict) else None)
    except GitHubError as exc:
        run.warnings.append(f"round {round_no}: " + CI_UNREAD.format(error=exc))
        return None


def local_ok(prs: Optional[threads.Reader], warnings: list[str]) -> bool:
    """PR のコードを手元で実行してよいか（フォークでなく、作者が書き込みの権限を持つ）。PR を読めなければ実行しない側へ倒す。"""
    if prs is None:
        return False
    try:
        cross, permission = prs.author_access()
    except Exception as exc:  # noqa: BLE001 ネットワーク: 読めなければ手元で実行しない（テストは CI に任せる）
        warnings.append(f"PR の作者の権限を読めない（関連するテストを手元で実行しない）: {exc}")
        return False
    return round_tests.may_run_locally(cross, permission)


def wants_self_review(record: dict[str, Any]) -> bool:
    """このラウンドの修正が責了にできるか（最後のラウンドで critical と同じに扱う項目が無い。修正担当へ `self_review` を求める。
    #4850 の決定 3）。"""
    return bool(record.get(rd.LAST)) and not record.get(rd.CRITICAL_KEY)


def _round_fixes(record: dict[str, Any]) -> list[Any]:
    """このラウンドの修正の並び（指摘の修正、テストの修正の順）。指摘の修正の記録が無ければ先頭は None。"""
    return [record.get("fix"), *store.list_of(record, TEST_FIXES)]


def _self_review(record: dict[str, Any]) -> Optional[str]:
    """このラウンドの自己レビュー（最後の修正のもの）。修正のどれか 1 つに無ければ None。指摘の修正の自己レビューでは後のテストの
    修正の差分を、テストの修正の自己レビューでは前の指摘の修正の差分を読んだことにならない（不変条件 I4）。"""
    found = [f.get(fixer.SELF_REVIEW) if isinstance(f, dict) else None for f in _round_fixes(record) if f is not None]
    return found[-1] if found and all(isinstance(text, str) for text in found) else None


def _rebased(record: dict[str, Any]) -> bool:
    """このラウンドの修正（指摘・テスト）の送信のどれかが origin の先頭へ載せ直したか。下に入った origin のコミットは相手役も
    修正担当の自己レビューも読んでいない。"""
    return any(isinstance(f, dict) and bool(f.get(fixer.REBASED)) for f in _round_fixes(record))


def _sign_off(run: Any, record: dict[str, Any]) -> bool:
    """責了の記録 `record["signed_off"]`（責了としたコミット・自己レビュー・MVV の根拠の確かめ）を書く（不変条件 I4）。テストした
    コミットが PR に届いた最後のコミットでないか、修正の送信が origin の先頭へ載せ直していれば偽（次のラウンドで
    読ませる）。MVV の根拠の確かめは、終わりの確かめ（`drive_mvv`）が済んだら真にする。"""
    review = _self_review(record)
    if review is None or _rebased(record) or record[fin.TESTS].get("head") != run.sent:
        return False
    record[fin.SIGNED] = {"commit": run.sent, fixer.SELF_REVIEW: review, fin.MVV_CHECKED: drive_mvv._mvv_checked(run, run.sent)}
    return True


def unsigned_stop(final: str, record: dict[str, Any]) -> Optional[tuple[str, str]]:
    """最後のラウンドが `errored` なら、欠けが 0 件でも成功にしない停止（`Review.stop`）。最後の修正を相手役も修正担当も読み直して
    いないまま次の工程へ進めない（不変条件 I4）。ほかは None。"""
    if final != fin.ERROR or not record.get(rd.LAST):
        return None
    return (
        fin.WORK_STOPPED,
        "最後のラウンドが責了の条件（自己レビュー・載せ直しの無い修正の送信・テストの成功）をそろえずに誤りで終わった（打ち直すと再開する）",
    )


def after_tests(run: Any, round_no: int, record: dict[str, Any], start: str, launch: Launcher) -> Optional[str]:
    """ラウンドテストと静的解析を回し、終わり方か、次へ進むなら None を返す（`rounds_decide.ending`）。直しを送れないか、テストか
    静的解析を実行できなければ `errored`。テストか違反の修正が入ったラウンドは収束にせず、次のラウンドの相手役にその差分を読ませる
    （不変条件 I3）。最後のラウンドで critical の無い修正が入れば責了（`_sign_off`）で、責了の条件がそろわなければ `errored`
    （不変条件 I4）。静的解析の違反が残れば `lint_failed`。
    修正の前の判定は、レビューの判定（`changes_required` なら修正担当が直した）と、ラウンドの記録の種類と critical の有無から読む。
    修正のコミットが入ったか（責了の判定に使う）と、コミットは無いが相手役が確かめ直すものが残るか（次のラウンドへ進むだけ）を
    分けて（`_round_change`）、初回も止まったテストの再開も同じ条件で決める（#5120）。"""
    reviewed = record["verdict"]
    ended = _ending(run, record, reviewed, _round_tests(run, round_no, record, start, launch))
    if ended in fin.REVIEWED and (again := ensure_lint(run, round_no, record, start, launch)) is not None:
        ended = _ending(run, record, reviewed, again)
    if ended == fin.SIGNED_OFF and not _sign_off(run, record):
        ended = fin.ERROR
    record["verdict"] = CHANGES_REQUIRED if ended is None else ended
    return ended


def _ending(run: Any, record: dict[str, Any], reviewed: str, status: str) -> Optional[str]:
    """テストの `status` と記録の静的解析から決めた終わり方。"""
    if status == fin.ERROR:
        return fin.ERROR
    pre = rd.PreFix.FIX if reviewed == CHANGES_REQUIRED else rd.PreFix.TEST
    critical = bool(record.get(rd.CRITICAL_KEY))
    found = record.get(rd.LINT)
    linted = str(found.get("status")) if isinstance(found, Mapping) else ""
    ended = rd.ending(rd.resumed_slot(record), pre, critical, _round_change(run, record), status, _self_review(record) is not None)
    return rd.lint_ending(ended, linted)


def _round_change(run: Any, record: dict[str, Any]) -> rd.Change:
    """ラウンドに入った変更。相手役がまだ読んでいない修正のコミット（`rounds_decide.unreviewed_fix`）があれば `FIX`、無くても
    確かめ直すもの（`_left_to_recheck`）が残れば `RECHECK`、どちらも無ければ `NONE`。"""
    if rd.unreviewed_fix(record):
        return rd.Change.FIX
    return rd.Change.RECHECK if _left_to_recheck(run, record) else rd.Change.NONE


def _left_to_recheck(run: Any, record: dict[str, Any]) -> bool:
    """修正担当を起動したラウンドに、相手役が確かめ直すものが残るか。修正担当がまだ決めていない指摘か足すべき内容、コミットの無い
    「直した」の報告（相手役が同じ HEAD で解消を確かめるまで済んだとしない）、ラウンドの始めに読んだ CI の失敗（解消した根拠が
    無い）のどれか。修正担当を起動していないラウンドは偽（全件を見送って何も残らなければ、テストが通れば収束する）。"""
    fix = record.get("fix")
    if not fix:
        return False
    if store.list_of(fix, "fixed") or round_ci.ci_input(record.get(CI_KEY)).failed:
        return True
    return any(run.journal.pending(run.cfg.handed))


def resume_tests(run: Any, launch: Launcher, record: dict[str, Any]) -> Optional[str]:
    """`record`（止まったラウンド）のラウンドテストから続ける。レビューの判定は、指摘の修正の記録があれば修正が要った、無ければ収束だった。"""
    record["verdict"] = CHANGES_REQUIRED if "fix" in record else fin.CONVERGED
    round_no = int(record.get("round") or len(store.list_of(run.data, store.ROUNDS)))
    return after_tests(run, round_no, record, str(record[fin.TESTS].get("from") or record.get(scope_decide.BASE)), launch)


def settings_commit(cfg: Any) -> str:
    """ラウンドテストの設定（実行するコマンドと子へ渡す環境変数の名前）を読むコミット。起動の始めに取得したマージ先の先頭
    （`cfg.target_commit`）で、差分の起点（`cfg.base_commit`）とは分ける。`--base` に完全な SHA を渡すと差分の起点は PR の
    ブランチの途中のコミットのことがあり、そこから読むと PR の作成者が `env_allow` を広げてレビューの実行者の認証情報を
    子へ渡せる。マージ先の先頭を取得しない呼び手（`target_commit` が無い）だけ差分の起点から読む。"""
    return str(reviewing._target_tip(cfg))


def test_settings(run: Any) -> str:
    """ラウンドテストの設定をマージ先の先頭（`settings_commit`）から 1 回の Git の起動で 1 回だけ読み、設定のハッシュを返す。
    その時点の作業場所の `HEAD` とそのコミットで `test.suites` が違えば `SUITES_DIFFER`、`HEAD` の設定が JSON でなく比べられ
    なければ `SUITES_UNCOMPARED` を、読んだときに 1 回だけ注意に載せる（後で HEAD が進んでも読み直さない）。"""
    if run.test_digest is None:
        base = settings_commit(run.cfg)
        approved = round_tests.approved_tests(run.g, base)
        run.suites, run.env_allow, run.test_section = approved.suites, approved.env_allow, approved.test
        run.test_digest = round_tests.settings_hash(run.suites, run.env_allow)
        if approved.differs is not False:
            run.warnings.append((SUITES_UNCOMPARED if approved.differs is None else SUITES_DIFFER).format(base=base))
    return run.test_digest


def stopped_settings(run: Any) -> Optional[str]:
    """上限で止まる（#5108 の決定 1 の (b)）ときに記録へ書くラウンドテストの設定のハッシュ。読み込み済みなら Git を起動しない。
    読めなければ注意に載せて None を返す（相手役の結果を記録に入れた後なので止めない。開き直しは比べられない欠けとして回し直す）。"""
    try:
        return test_settings(run)
    except DriveStopped as exc:
        run.warnings.append(STOPPED_UNREAD.format(reason=exc))
        return None


def _round_test_records(run: Any) -> list[dict[str, Any]]:
    """状態ファイルのラウンドテストの記録の並び（古い順）。"""
    rows = (r.get(fin.TESTS) for r in store.list_of(run.data, store.ROUNDS) if isinstance(r, dict))
    return [t for t in rows if isinstance(t, dict)]


def _round_tests(
    run: Any,
    round_no: int,
    record: dict[str, Any],
    start: str,
    launch: Launcher,
    resume: Optional[round_tests.LintResume] = None,
) -> str:
    """`start..HEAD` に関連するテストと静的解析を `round_tests.run_round_tests` で通し、記録を `record["tests"]`・`record["lint"]`
    に置いてテストの `status` を返す。落ちたテストと違反は修正担当に直させて送る（送れなければ `errored` を返す）。テストか静的
    解析を実行できなければ記録を残して `DriveStopped` の代わりに `run.stop` を置き、`errored` を返す。前のラウンドで成功して
    いないテストは引き継ぐ。静的解析は修正の入ったラウンドで実行する（`resume` があれば、テストを飛ばして静的解析から実行する）。"""
    earlier = _round_test_records(run)
    carried = _carried(record, earlier, test_settings(run))
    unsent: list[bool] = []
    record.pop(rd.LINT, None)
    run.lint.last = None
    steps: list[round_tests.LintStep] = []

    def fix(failed: Sequence[round_tests.Executed]) -> bool:
        sent = _fix_tests(run, round_no, record, failed, launch)
        if sent is None:
            unsent.append(True)
        return bool(sent)

    def step(head: str) -> Sequence[round_tests.Executed]:
        if resume is None and "fix" not in record:  # 修正の無いラウンドは、収束の前に `ensure_lint` が実行する
            return ()
        if not steps:
            steps.append(lint_step(run))  # 1 ラウンドの静的解析の時間は、実行し直しを通して 1 つ
        return steps[0](head)

    noted = len(run.warnings)
    try:
        result = round_tests.run_round_tests(run, start, carried, fix, earlier, round_tests.Linting(step, resume))
    except round_tests.NotRun as exc:
        record[fin.TESTS] = exc.record
        run.stop = (exc.cause, f"ラウンドテストを実行できずに止まった: {exc.command}: {exc.detail}")
        run.note(
            round_no, "tests", f"実行できない（{exc.cause}）", f"round {round_no} の関連するテストを実行できない（{exc.cause}）: {exc}"
        )
        return fin.ERROR
    finally:
        # ラウンドテストの注意はどのラウンドのものかを頭に付ける（ラウンドごとに同じ形の文が並ぶ）
        run.warnings[noted:] = [w if w.startswith("round ") else f"round {round_no}: {w}" for w in run.warnings[noted:]]
    unrun = result.pop(round_tests.LINT_NOT_RUN, None)
    record[fin.TESTS] = result
    status = str(result["status"])
    if status != fin.TEST_NONE and resume is None:  # 関連するテストの無いラウンドは過程に書かない
        run.note(round_no, "tests", status)
    if unrun is not None:
        _lint_stopped(run, round_no, record, unrun)
        return fin.ERROR
    _lint_ran(run, round_no, record, result["fix_attempts"])
    return fin.ERROR if unsent else status


def _carried(record: Mapping[str, Any], earlier: Sequence[dict[str, Any]], digest: str) -> list[str]:
    """このラウンドへ引き継ぐテストのファイル。前のラウンドで成功していないものに、CI で落ちたもの（#4850 の決定 7）を足す。"""
    previous = [t for t in earlier if t is not record.get(fin.TESTS)]
    carried = round_tests.carried_of(previous[-1] if previous else None, digest)
    return list(dict.fromkeys([*carried, *round_ci.ci_input(record.get(CI_KEY)).files]))


def _lint_ran(run: Any, round_no: int, record: dict[str, Any], attempts: int) -> None:
    """ラウンドテストの記録と同じ HEAD で静的解析を実行していれば、記録（使った回数を含む）を置いて過程に書く（suite が無ければ過程に
    書かない）。違反を直した後のテストが落ちたラウンドに残る、直す前の HEAD の結果は載せない。"""
    if run.lint.last is None or run.lint.last["head"] != record[fin.TESTS]["head"]:
        return
    record[rd.LINT] = {**run.lint.last, "attempts": attempts}
    if run.lint.last["status"] != round_lint.NONE:
        run.note(round_no, rd.LINT, str(run.lint.last["status"]))


def _lint_stopped(run: Any, round_no: int, record: dict[str, Any], unrun: Mapping[str, Any]) -> None:
    """静的解析を実行できなかったラウンドに `not_run` の記録（使った回数を含む）と停止理由を置く。"""
    head, cause, detail = str(record[fin.TESTS].get("head")), str(unrun["cause"]), str(unrun["detail"])
    record[rd.LINT] = round_lint.lint_record(round_lint.NOT_RUN, head, run.lint.digest, unrun["ran"], int(unrun["attempts"]))
    run.stop = (cause, f"静的解析を実行できずに止まった: {detail}")
    run.note(round_no, rd.LINT, f"実行できない（{cause}）", f"round {round_no} の静的解析を実行できない（{cause}）: {detail}")


def _fix_tests(run: Any, round_no: int, record: dict[str, Any], failed: Sequence[round_tests.Executed], launch: Launcher) -> Optional[bool]:
    """落ちたテストか静的解析の違反を修正担当に直させて送る。直した結果を書かない、または HEAD を進めなければ偽、送れなければ None（呼び手は
    `errored` で終える）。HEAD を進めない修正（worktree だけの変更・過去の SHA の報告）は PR に届かないので、worktree で
    テストを掛け直して PR の HEAD の成功と記録しない（`failed` で終える）。
    修正の記録には、修正担当の起動の前後で HEAD が進んだか（`rd.ADVANCED`）を残す。修正の記録は `record["test_fixes"]` に足し、指摘の修正の無いラウンドでは `record["fix"]` にも置く（次の起動が修正の記録の
    欠けで止まらず、送れなかったコミットを送り直せる）。修正担当の後の HEAD は 1 回だけ読み、送るかの判定にも使う。"""
    before = run.g.rev_parse("HEAD")
    run.save()
    tests = tuple((e.command, e.output) for e in failed if not e.lint)
    violations = tuple((e.command, e.output) for e in failed if e.lint)
    extra = fixer.FixInput(tests, tests_only=True, self_review=wants_self_review(record), lint_failures=violations)
    fix = fixer.run_fixer(run, round_no, (), (), launch, extra)
    if fix is None:
        return False
    # 修正担当の起動の前後で HEAD が進んだか。進んでいなければ、報告したコミット（過去の SHA のことがある）を未読の修正の根拠に
    # しない（`rd.unreviewed_fix`。指摘の修正の `fixer.check_advanced` と同じコントラクト。#5120）
    after = run.g.rev_parse("HEAD")
    fix[rd.ADVANCED] = after != before
    record.setdefault(TEST_FIXES, []).append(fix)
    record.setdefault("fix", fix)
    run.save()
    fixer.consume(store.fix_result_path(run.cfg.state_dir, run.ref), round_no, f"tests{len(record[TEST_FIXES])}-round")
    if not fix[rd.ADVANCED]:
        # 送るコミットが無い。worktree で掛け直して通っても PR の HEAD の成功ではない（Value 13）
        return False
    if not fixer.send_fix(run, round_no, before, fix, head=after):
        return None
    if "pushed" in fix:
        run.pushed.add(run.sent)
    return True
