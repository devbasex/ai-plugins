"""ラウンドテスト（#4850 の決定 5・6）と、その後の終わり方・責了の記録（決定 3）。`drive` から、修正の後（修正が要らなければ
レビューの後）に呼ぶ。

`drive.py` をファイルの上限（`rules.json` の `max_lines`）の内に収めるために分けた。状態ファイルへは `run.save()` で書き、
`drive` を import しない。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Optional

from ndf.adapters.github import GitHubError
from ndf.domains.crossreview import drive_mvv, fixer, fixgate_decide, reviewing, round_ci, round_tests, scope_decide, store, threads
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.crossreview.fixer import Launcher
from ndf.domains.crossreview.settings import DriveStopped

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
    """ラウンドテストを回し、終わり方か、次へ進むなら None を返す（`rounds_decide.ending`）。テストの修正を送れないか、テストを
    実行できなければ `errored`。テストの修正が入ったラウンドは収束にせず、次のラウンドの相手役にその差分を読ませる（不変条件 I3）。
    最後のラウンドで critical の無い修正が入れば責了（`_sign_off`）で、責了の条件がそろわなければ `errored`（不変条件 I4）。
    修正の前の判定は、レビューの判定（`changes_required` なら修正担当が直した）と、ラウンドの記録の種類と critical の有無から読む。
    修正のコミットが入ったか（責了の判定に使う）と、コミットは無いが相手役が確かめ直すものが残るか（次のラウンドへ進むだけ）を
    分けて（`_round_change`）、初回も止まったテストの再開も同じ条件で決める（#5120）。"""
    reviewed = record["verdict"]
    status = _round_tests(run, round_no, record, start, launch)
    if status == fin.ERROR:
        record["verdict"] = fin.ERROR
        return fin.ERROR
    pre = rd.PreFix.FIX if reviewed == CHANGES_REQUIRED else rd.PreFix.TEST
    critical = bool(record.get(rd.CRITICAL_KEY))
    ended = rd.ending(rd.resumed_slot(record), pre, critical, _round_change(run, record), status, _self_review(record) is not None)
    if ended == fin.SIGNED_OFF and not _sign_off(run, record):
        ended = fin.ERROR
    record["verdict"] = CHANGES_REQUIRED if ended is None else ended
    return ended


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
        run.suites, run.env_allow = approved.suites, approved.env_allow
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


def _round_tests(run: Any, round_no: int, record: dict[str, Any], start: str, launch: Launcher) -> str:
    """`start..HEAD` に関連するテストを `round_tests.run_round_tests` で通し、記録を `record["tests"]` に置いて `status` を返す。
    落ちたテストは修正担当に直させて送る（送れなければ `errored` を返す）。テストを実行できなければ記録を残して `DriveStopped` の
    代わりに `run.stop` を置き、`errored` を返す。前のラウンドで成功していないテストは引き継ぐ。"""
    digest = test_settings(run)
    earlier = _round_test_records(run)
    previous = [t for t in earlier if t is not record.get(fin.TESTS)]
    carried = round_tests.carried_of(previous[-1] if previous else None, digest)
    # CI で落ちたテストのファイルも関連するテストに足す（#4850 の決定 7）
    carried = list(dict.fromkeys([*carried, *round_ci.ci_input(record.get(CI_KEY)).files]))
    unsent: list[bool] = []

    def fix(failed: Sequence[round_tests.Executed]) -> bool:
        sent = _fix_tests(run, round_no, record, failed, launch)
        if sent is None:
            unsent.append(True)
        return bool(sent)

    noted = len(run.warnings)
    try:
        record[fin.TESTS] = round_tests.run_round_tests(run, start, carried, fix, earlier)
    except round_tests.NotRun as exc:
        record[fin.TESTS] = exc.record
        run.stop = (exc.cause, f"{exc.command}: {exc.detail}")
        run.note(
            round_no, "tests", f"実行できない（{exc.cause}）", f"round {round_no} の関連するテストを実行できない（{exc.cause}）: {exc}"
        )
        return fin.ERROR
    finally:
        # ラウンドテストの注意はどのラウンドのものかを頭に付ける（ラウンドごとに同じ形の文が並ぶ）
        run.warnings[noted:] = [w if w.startswith("round ") else f"round {round_no}: {w}" for w in run.warnings[noted:]]
    status = str(record[fin.TESTS]["status"])
    if status != fin.TEST_NONE:  # 関連するテストの無いラウンドは過程に書かない
        run.note(round_no, "tests", status)
    return fin.ERROR if unsent else status


def _fix_tests(run: Any, round_no: int, record: dict[str, Any], failed: Sequence[round_tests.Executed], launch: Launcher) -> Optional[bool]:
    """落ちたテストを修正担当に直させて送る。直した結果を書かない、または HEAD を進めなければ偽、送れなければ None（呼び手は
    `errored` で終える）。HEAD を進めない修正（worktree だけの変更・過去の SHA の報告）は PR に届かないので、worktree で
    テストを掛け直して PR の HEAD の成功と記録しない（`failed` で終える）。
    修正の記録には、修正担当の起動の前後で HEAD が進んだか（`rd.ADVANCED`）を残す。修正の記録は `record["test_fixes"]` に足し、指摘の修正の無いラウンドでは `record["fix"]` にも置く（次の起動が修正の記録の
    欠けで止まらず、送れなかったコミットを送り直せる）。修正担当の後の HEAD は 1 回だけ読み、送るかの判定にも使う。"""
    before = run.g.rev_parse("HEAD")
    run.save()
    extra = fixer.FixInput(tuple((e.command, e.output) for e in failed), tests_only=True, self_review=wants_self_review(record))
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
