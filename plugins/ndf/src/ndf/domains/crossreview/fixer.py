"""修正担当の起動と、その結果の読み込みと送り（`drive.py` から分けた。#4076）。

指摘ごとの「直した」「見送った（理由）」を結果ファイルからジャーナルへ読み込み、修正のコミットを PR のブランチへ送る。
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import agents, claude, claude_choice, git
from ndf.contracts import limits, writing
from ndf.core.converge import participants, worktree
from ndf.domains.crossreview import criteria_decide, experiment, push, resume_decide, store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.crossreview.journal import FindingJournal
from ndf.domains.crossreview.settings import RunConfig
from ndf.domains.records import mvv as mvv_records

# 修正担当に許す Tool
FIXER_TOOLS = "Read,Edit,Write,Bash,Grep,Glob"
# 修正担当の出力の名前の後ろ（`round<n>-fix`）
FIX_SUFFIX = "-fix"
# 会話が見つからず新しい会話で起動し直した修正担当の出力の名前の後ろ（`round<n>-fix-new`。#4013）
FRESH_SUFFIX = FIX_SUFFIX + "-new"
# 修正担当の会話を続けない理由のうち、駆動が決めるもの（#4013）
MISSING = "前の会話が見つからない"
UNSAVED = "会話を保存しない設定"
# 修正担当の結果ファイルと修正の記録の、責了のラウンドの自己レビューのキー（#4850 の決定 3）
SELF_REVIEW = "self_review"
# 修正の記録の、origin の先頭へ載せ直して送ったかのキー（載せ直したラウンドは責了にしない。#4850）
REBASED = "rebased"
# 修正担当が会話を続けるときの文脈の窓の手前の余白（#4013）
RESUME_MARGIN = "cross-review.fixer.resume-margin"

# 担当の起動（テストは偽物に差し替える）
Launcher = Callable[[agents.Launch], agents.AgentStatus]


class FixInput(NamedTuple):
    """指摘のほかに修正担当へ渡すもの。`test_failures` は `run` が実行して落ちたテスト（コマンドと出力の末尾の組）、`tests_only` は
    テストの修正だけを頼む起動か（指摘と足すべき内容を渡さない。#4850 の決定 6）、`ci_failed`・`ci_tests` はラウンドを始める
    時点で分かっていた CI の失敗したチェックの名前とテストの id（#4850 の決定 7）、`self_review` は責了のラウンドで直した差分の
    自己レビューを結果ファイルの `self_review` に求めるか（#4850 の決定 3）、`start` は起動の前の HEAD（#4912）。"""

    test_failures: tuple[tuple[str, str], ...] = ()
    tests_only: bool = False
    ci_failed: tuple[str, ...] = ()
    ci_tests: tuple[str, ...] = ()
    self_review: bool = False
    start: Optional[str] = None


class FixRun(Protocol):
    """修正担当の起動が読み書きする、1 回の起動の値（`drive._Run`）。"""

    cfg: RunConfig
    g: git.Git
    ref: store.StateRef
    journal: FindingJournal
    warnings: list[str]
    data: dict[str, Any]
    snapshot: Optional[mvv_records.Snapshot]
    mvv: Optional[str]
    sent: str
    fixer_last: Optional[resume_decide.Previous]
    fixer_growth: int
    documents: bool
    distinction: bool
    requirements_copy: bool

    def round_stem(self, round_no: int, suffix: str) -> Path: ...

    def destination(self) -> tuple[Optional[str], str]: ...

    def save(self) -> None: ...

    def note(self, round_no: int, who: str, result: str, warning: Optional[str] = None) -> None: ...


def _where(f: dict[str, Any]) -> str:
    """修正担当へ渡す指摘の場所と重要度の括弧（無ければ空）。"""
    place = f"{f['path']}:{f['line']}" if f.get("path") and f.get("line") else f.get("path") or f.get("section")
    parts = [p for p in (criteria_decide.severity_of(f.get("severity")), place) if p]
    return f"（{'・'.join(parts)}）" if parts else ""


def _fix_prompt(
    run: FixRun, open_: Sequence[dict[str, Any]], handed: Sequence[fin.Handed], result_path: Path, extra: FixInput = FixInput()
) -> str:
    where = f"PR #{run.ref.current_pr} の worktree {run.cfg.worktree} で、"
    if extra.tests_only:
        lines = [f"{where}下の「失敗したテスト」を直す。直したらコミットする（push しない）。"]
    else:
        lines = [f"{where}次を 1 件ずつ直すか、理由を添えて見送る。直したらコミットする（push しない）。"]
    lines += [f"- {f['id']}: {f['text']}" + _where(f) + criteria_decide.fixer_impact(f) for f in open_]
    lines += [f"- {h.id}: 足すべき内容 {h.text}" for h in handed]
    # 責了のラウンドは、コミットの無い修正でも `self_review` が要る（無ければ責了にならない）ので、形にもキーを載せる
    review_key = f', "{SELF_REVIEW}": "<読んで確かめたこと>"' if extra.self_review else ""
    shape = (
        '{"pr": '
        + str(run.ref.origin_pr)
        + ', "commit": "<最後のコミット>", "findings": [{"id": "<上の id>", "outcome": "fixed|deferred", "reason": "<見送った理由>", '
        + '"defer": "<deferred のときだけ needs_user|filed|not_applicable>"}]'
        + review_key
        + "}"
    )
    lines += criteria_decide.fixer_block(run.cfg.settings.focus, run.snapshot)
    lines += criteria_decide.unit_block(criteria_decide.FIXER, run.cfg.unit)
    if run.requirements_copy:
        lines.append(criteria_decide.fixer_requirements_copy())
    block = criteria_decide.document_block(criteria_decide.FIXER, run.documents)
    lines += block if run.distinction else map(writing.without_distinction, block)
    # テストは run が選んで実行する（修正担当は hook の無い起動なので、指示で伝える。#4030・#4850 の決定 5）
    lines.append(criteria_decide.fixer_tests_by_run())
    lines += criteria_decide.fixer_failure_lines(extra.test_failures, extra.ci_failed, extra.ci_tests)
    if extra.self_review:
        lines.append(criteria_decide.fixer_self_review())
    lines.append(f"終えたら {result_path} へ JSON {shape} を書く。すべての id を載せる。")
    return "\n".join(lines)


class _Held(NamedTuple):
    """修正担当の 1 つの会話で変えないもの: 最初に選んだ値と、使用量ログの行の書き手（`session_seq` を数える。#2944）。"""

    chosen: claude_choice.ChoiceRun
    log: claude.LaunchLog


def _held(run: FixRun, session: Optional[claude.Session]) -> _Held:
    """新しい会話の値を選ぶ。工程が無いので実験せず、起動の引数と環境変数の指定だけが効く。費用は `NDF_CHARGE_TO` の割り付けが負う。"""
    charged = experiment.charge_to()
    picked = claude_choice.pick_values("seat", "fix", cwd=run.cfg.worktree, runtime=run.cfg.fixer, charge_to=charged)
    chosen = claude_choice.ChoiceRun(picked, charge_to=charged)
    meta = experiment.meta_of("fix", chosen)
    return _Held(chosen, claude.LaunchLog(meta if session is None else {**meta, "session_id": session.id}))


def _resumed(held: _Held) -> _Held:
    """続ける会話は値を選び直さず、リクエストの中の番号だけを進める。"""
    held.chosen.next_try(held.log)
    return held


def _fixer_launch(
    run: FixRun, round_no: int, prompt: str, session: Optional[claude.Session], suffix: str = FIX_SUFFIX, held: Optional[_Held] = None
) -> agents.Launch:
    """修正担当の 1 回の起動。`session` は会話の指定（None なら会話を残さない。#4013）、出力の名前は `round<n><suffix>`、値は会話の
    最初に選んだもの（`held`）。"""
    # 結果はファイルで受けるので標準出力を逐次にし、作業中の修正担当を無進捗と誤って止めない（#3945）
    call = claude.ClaudeCall(
        system="cross-review の修正担当", permission=claude.Permission.TOOLS, tools=FIXER_TOOLS, stream=True, session=session
    )
    paths = agents.AgentPaths.at(run.round_stem(round_no, suffix))
    spec = agents.Launch(
        run.cfg.fixer, (*claude.claude_args(call), prompt), run.cfg.worktree, paths, limits.seconds(participants.REVIEW_TIMEOUT)
    )
    if held is None or held.chosen.choice is None:
        return spec
    return replace(participants.with_choice(spec, held.chosen.choice), env=held.chosen.conversation_env())


def _run_fixer_child(spec: agents.Launch, held: _Held, launch: Launcher) -> agents.AgentStatus:
    """修正担当を起動し、値を選んだ起動なら使用量ログの行を書く（出力は逐次なので、結果の行を回答として読む）。"""
    status = launch(spec)
    if held.chosen.choice is not None:
        experiment.claude_row(held.log, json.dumps(claude.result_line(agents.tail(spec.paths.out))), status)
    return status


def _fix_record(
    journal: FindingJournal, ref: store.StateRef, path: Path, handed: Sequence[fin.Handed], round_no: int, mvv: Optional[str] = None
) -> dict[str, Any]:
    """修正の結果ファイルを読んでジャーナルへ読み込み、ラウンドの修正の記録（commit・reported・fixed と、空でなければ修正担当の
    自己レビュー `self_review`。#4850 の決定 3）を返す。`mvv` は
    修正担当を起動したときの MVV の識別子（前の起動が残した結果では、どの MVV での結果か決められないので None）。番号が合わなければ `store.FixResultMismatch`。"""
    found = store.read_fix_result(path, ref)
    reported = journal.apply_fix(store.list_of(found, store.FINDINGS), handed, round_no, mvv=mvv)
    fixed = [str(f.get("id")) for f in reported if f["outcome"] == fin.FIXED]
    review = found.get(SELF_REVIEW)
    kept = {SELF_REVIEW: review.strip()} if isinstance(review, str) and review.strip() else {}
    return {"commit": found.get("commit"), "reported": len(reported), "fixed": fixed, **kept}


def take_fix(run: FixRun, path: Path, round_no: int, mvv: Optional[str] = None) -> dict[str, Any]:
    """修正の結果をジャーナルへ読み込む。結果ファイルは呼び手が状態ファイルへ書いてから `consume` で移す。"""
    return _fix_record(run.journal, run.ref, path, run.cfg.handed, round_no, mvv)


def consume(path: Path, round_no: int, label: str = "round") -> None:
    """マージした（またはマージできなかった）結果ファイルを `<label><ラウンド>` の名前へ移す（次の起動が残りと読み違えない）。
    状態ファイルへ書いた後に呼ぶ。"""
    os.replace(path, path.with_name(f"{path.stem}-{label}{round_no}.json"))


def merge_fix(state_dir: Path, pr: int, path: Path, handed: Sequence[fin.Handed] = ()) -> int:
    """駆動の外で残った修正の結果ファイルを、最後のラウンドへ `run` と同じ形でマージする（`merge-fix`。#2770）。
    ジャーナルへ反映して状態ファイルへ書いてから結果ファイルを移し、マージしたラウンドの番号を返す。`handed` は `run` へ
    渡した足すべき内容（`--findings`）で、その id の決定もジャーナルの行にする。
    番号が合わなければ `store.FixResultMismatch`（何も書かない）。"""
    ref = store.state_pr(state_dir, pr)
    data = store.read_state(ref)
    rounds = data.setdefault(store.ROUNDS, [])
    if not rounds:
        rounds.append({"round": 1})
    round_no = rounds[-1].get("round") or len(rounds)
    journal = FindingJournal(store.list_of(data, store.FINDINGS))
    rounds[-1]["fix"] = _fix_record(journal, ref, path, handed, round_no)
    data[store.FINDINGS] = list(journal.rows.values())
    store.write_object(ref.path, data)
    consume(path, round_no)
    return round_no


def run_fixer(
    run: FixRun,
    round_no: int,
    open_: Sequence[dict[str, Any]],
    handed: Sequence[fin.Handed],
    launch: Launcher,
    extra: FixInput = FixInput(),
) -> Optional[dict[str, Any]]:
    """修正担当を起動して結果を読み込む。結果ファイルが無ければ注意に載せて None。`extra` は指摘のほかに渡すもの
    （`tests_only` なら `open_` と `handed` を渡さない）。
    起動の前に残っている結果ファイルは退避する（前の起動の結果を今のラウンドの結果と読み違えない）。修正担当が
    DONE で終わらなくても（タイムアウトなど）結果ファイルを書き終えていればマージする（直した・見送ったを失わない）。
    専用の作業場所では、修正担当が終わった直後に `extra.start` から HEAD までの範囲を保存する（結果を読み込む前に止まっても、次の起動が送り直せる。#4912）。"""
    result_path = store.fix_result_path(run.cfg.state_dir, run.ref)
    if result_path.is_file():
        consume(result_path, round_no, "stale-round")
    record = store.last_round(run.data)
    if record.pop(rd.FIX_RANGE, None) is not None:
        run.save()  # 前の起動の範囲を、この起動の結果と組にしない
    if extra.tests_only:
        open_, handed = (), ()
    prompt = _fix_prompt(run, open_, handed, result_path, extra)
    status, how = _launch_fixer(run, round_no, prompt, result_path, launch)
    if extra.start is not None and run.cfg.isolated:
        _save_range(run, record, extra.start, extra.tests_only)
    if not result_path.is_file():
        warning = f"round {round_no} の修正担当が結果を書かなかった（{status.state}: {status.shown}）"
        run.note(round_no, run.cfg.fixer, f"結果無し（{status.state}）{how}", warning)
        return None
    try:
        fix = take_fix(run, result_path, round_no, run.mvv)
    except (store.FixResultMismatch, store.StateBroken) as exc:
        # 合わない・書きかけ（DONE でない修正担当）のファイルを残すと、次の起動が同じファイルを読み込もうとして
        # 止まり続けるので、退避する
        consume(result_path, round_no, "mismatch-round")
        run.warnings.append(f"round {round_no} の修正の結果を読み込めない: {exc}")
        return None
    if run.fixer_last is not None:
        run.fixer_last = run.fixer_last._replace(taken=True)
    _move_range(record, fix)
    run.note(round_no, run.cfg.fixer, f"指摘 {fix['reported']} 件を扱った{how}")
    return fix


def _save_range(run: FixRun, record: dict[str, Any], start: str, for_tests: bool) -> None:
    """終わった修正担当の範囲 `start..HEAD` をラウンドの記録に置いて保存する（`rd.FIX_RANGE`）。"""
    record[rd.FIX_RANGE] = {rd.START_COMMIT: start, rd.LAST_COMMIT: run.g.rev_parse("HEAD"), rd.FOR_TESTS: for_tests}
    run.save()


def _move_range(record: dict[str, Any], fix: dict[str, Any]) -> None:
    """ラウンドの記録に置いた範囲を、読み込んだ修正の記録へ移す（無ければ何もしない）。"""
    ran = record.pop(rd.FIX_RANGE, None)
    if isinstance(ran, dict):
        fix |= {key: ran.get(key) for key in (rd.START_COMMIT, rd.LAST_COMMIT)}


def take_interrupted(run: FixRun, synced: worktree.SyncResult, path: Path, round_no: int) -> None:
    """専用の作業場所で、読み込む前に止まった修正の結果を最後のラウンドへ読み込む。保存は呼び手がする（#4912）。

    範囲は修正担当の直後に保存したもの（`rd.FIX_RANGE`）だけを使う。今の HEAD は同期が PR の先頭へ合わせた後なので、範囲に
    しない。範囲が無いか、同期で載せ直せなければ、修正は PR に無いので「直した」を未解決へ戻す。"""
    record = store.last_round(run.data)
    ran = record.get(rd.FIX_RANGE)
    for_tests = isinstance(ran, dict) and bool(ran.get(rd.FOR_TESTS))
    fix = take_fix(run, path, round_no)
    _move_range(record, fix)
    start, last = fix.get(rd.START_COMMIT), fix.get(rd.LAST_COMMIT)
    fix[rd.ADVANCED] = bool(start and last) and start != last
    if for_tests:
        record.setdefault(rd.TEST_FIXES, []).append(fix)
        record.setdefault("fix", fix)
    else:
        record["fix"] = fix
    if not fix[rd.ADVANCED]:
        run.journal.reopen(store.list_of(fix, "fixed"))
    elif synced.replayed == 0:
        reopen_lost(run, synced, fix)


def _how(reason: Optional[str]) -> str:
    """過程の行の後ろに付ける会話の扱い（続けたか、新しい会話の理由）。"""
    return "（会話を続けた）" if reason is None else f"（新しい会話: {reason}）"


def _launch_fixer(run: FixRun, round_no: int, prompt: str, result_path: Path, launch: Launcher) -> tuple[agents.AgentStatus, str]:
    """会話の指定を決めて修正担当を起動し、続けた会話が見つからなければ 1 度だけ新しい会話で起動し直す（#4013）。
    最後に起動した方の記録を `run.fixer_last`・`run.fixer_growth` に置き、状態と過程の行の後ろを返す。"""
    if not run.cfg.settings.fixer_sessions:
        held = _held(run, None)
        return _run_fixer_child(_fixer_launch(run, round_no, prompt, None, held=held), held, launch), _how(UNSAVED)
    choice = resume_decide.choose(run.fixer_last, run.fixer_growth, int(limits.value(RESUME_MARGIN, "count")))
    last = run.fixer_last if choice.resume else None
    session = _new_session() if last is None else claude.Session(last.session_id, True)
    held = _held(run, session) if last is None or last.carry is None else _resumed(last.carry)
    spec = _fixer_launch(run, round_no, prompt, session, held=held)
    status, reason = _run_fixer_child(spec, held, launch), choice.reason
    if (
        session.resume
        and not result_path.is_file()
        and claude.conversation_missing(agents.tail(spec.paths.out), agents.tail(spec.paths.err))
    ):
        session, reason = _new_session(), MISSING
        held = _held(run, session)
        spec = _fixer_launch(run, round_no, prompt, session, FRESH_SUFFIX, held)
        status = _run_fixer_child(spec, held, launch)
    carried = last.context if last is not None and session.resume else None
    _keep_fixer(run, session, status, spec.paths.out, carried)
    if held.chosen.choice is not None:
        run.fixer_last = run.fixer_last._replace(carry=held)
    return status, _how(reason)


def _new_session() -> claude.Session:
    return claude.Session(str(uuid.uuid4()), False)


def _keep_fixer(run: FixRun, session: claude.Session, status: agents.AgentStatus, out: Path, carried: Optional[int]) -> None:
    """最後に起動した修正担当の記録（結果をマージできたかは呼び手が後で真にする）と、1 ラウンドの増分の最大を置く。"""
    result = claude.result_line(agents.tail(out))
    squeezed = claude.compacted(out)
    context, window = claude.context_tokens(result), claude.context_window(result)
    finished = status.state == agents.AgentState.DONE
    run.fixer_last = resume_decide.Previous(session.id, finished, False, squeezed, context, window)
    run.fixer_growth = max(run.fixer_growth, resume_decide.grown(context, carried, squeezed, window))


def _record_fixes(run: FixRun, before: str, head: str) -> None:
    """送ったコミット `before..head` を、最後のラウンドの記録の `fixes` に足す（新しい指摘の出所を決める。#4850 の決定 10）。
    第一親だけをたどる（修正担当がマージした別のブランチのコミットは、修正のコミットに数えない）。"""
    record = store.last_round(run.data)
    commits = run.g.run("rev-list", "--first-parent", f"{before}..{head}").split()
    record[fin.FIXES] = list(dict.fromkeys([*store.list_of(record, fin.FIXES), *commits]))


def check_advanced(run: FixRun, record: dict[str, Any]) -> None:
    """修正担当の後に HEAD がラウンドの読んだ head から進んだかを確かめ、修正の記録へ残す（`rd.ADVANCED`）。進んでいなければ、報告の
    コミット（過去の SHA のことがある）を修正の根拠にせず、「直した」の報告を未解決に戻す。PR に届いた根拠が無いので、相手役が同じ HEAD
    で解消を確かめ直すまで済んだとしない。修正の記録と同じ保存で書くので、中断して再開しても戻した状態から続く（#5120）。"""
    fix = record.get("fix")
    if not isinstance(fix, dict):
        return
    # 専用の作業場所では、修正担当の直後に読んだ HEAD が範囲にある
    head = fix.get(rd.LAST_COMMIT) or run.g.rev_parse("HEAD")
    start = record.get("head")
    fix[rd.ADVANCED], fix[rd.START_COMMIT], fix[rd.LAST_COMMIT] = head != start, start, head
    if not fix[rd.ADVANCED]:
        run.journal.reopen(store.list_of(fix, "fixed"))


def reopen_lost(run: FixRun, synced: worktree.SyncResult, fix: Any) -> None:
    """専用の作業場所で載せ直さなかった、送っていない修正の「直した」を未解決へ戻す（修正は PR に無い。#4912）。"""
    if not run.cfg.isolated or not isinstance(fix, dict) or "pushed" in fix or fix.get(rd.ADVANCED) is False:
        return
    commit = fix.get(rd.LAST_COMMIT) or fix.get("commit")  # 報告は過去の SHA のことがあるので、記録した範囲の最後を先に見る
    if isinstance(commit, str) and commit and run.g.commit_named(commit) and run.g.is_ancestor(commit, synced.remote):
        return  # 送った後、記録する前に止まった
    fix[rd.ADVANCED] = False
    run.journal.reopen(store.list_of(fix, "fixed"))


def _set_range(fix: dict[str, Any], start: str, last: str, checked: bool) -> None:
    """修正の記録の範囲を `start..last` にする。報告のコミットは書き換えず、載せ直して範囲が変わったときは、載せ直す前に
    照らし終えている（`checked`）ことを残す（次の起動が、変わる前の SHA を範囲の外と読まない）。"""
    if checked and fix.get(rd.LAST_COMMIT) != last:
        fix[rd.COMMIT_CHECKED] = True
    fix[rd.START_COMMIT], fix[rd.LAST_COMMIT] = start, last


def _send_target(run: FixRun, start: str) -> tuple[Optional[str], str]:
    """専用の作業場所の修正の送り先か、送れない理由。範囲の始まり `start` が PR に届いた最後のコミットでなければ、その間の
    コミットも一緒に公開されるので送らない（次の起動は、範囲だけを PR の先頭へ載せ直して送る）。"""
    if start != run.sent:
        return None, f"修正の始まり {start[:9]} が、PR に届いた最後のコミット {run.sent[:9]} と違う"
    return run.destination()


def send_fix(
    run: FixRun, round_no: int, reviewed_head: str, fix: dict[str, Any], check_commit: bool = True, head: Optional[str] = None
) -> bool:
    """修正のコミットを送る。コミットが無ければ送らない。拒まれて origin の先頭へ載せ直して送ったら、`fix[REBASED]` を真にして
    注意に載せる（下に入った origin のコミットは誰も読んでいない）。送れなければ、このラウンドで直したとした指摘を未解決へ戻し
    （PR に届いていない）、注意に載せて False。`head` は呼び手が修正担当の後に読んだ HEAD（渡せば Git を起動し直さない）。
    専用の作業場所の初めの送信は、修正担当の直後に記録した範囲の最後を送る（後から積まれたコミットを送らない）。
    `check_commit` を偽にするのは送り直しだけで、専用の作業場所では同期の前に照らし終えている（`reviewed_pr.synced_base`）。"""
    if head is None and run.cfg.isolated and check_commit:
        head = fix.get(rd.LAST_COMMIT)
    head = head if head is not None else run.g.rev_parse("HEAD")
    if head == reviewed_head:
        return True
    commit = fix.get("commit") if check_commit and isinstance(fix.get("commit"), str) else None
    if run.cfg.isolated and not check_commit:
        # 載せ直した修正は、送る前に止まっても次の起動が同じ範囲を読めるように、載せ直した後の範囲を先に残す
        _set_range(fix, reviewed_head, head, True)
        run.save()
    to, refused = _send_target(run, reviewed_head) if run.cfg.isolated else (None, "")
    if refused:
        # 修正の記録は残るので、原因を直して再実行すれば次の起動が送り直す
        run.journal.reopen(store.list_of(fix, "fixed"))
        run.note(round_no, "push", "送れない（送り先か範囲を確かめられない）", f"round {round_no} の修正を送らなかった: {refused}")
        return False
    # 専用の作業場所からは、この修正の範囲のコミットだけを送る（#4912）
    fixed = push.FixedRange(reviewed_head, head) if run.cfg.isolated else None
    sent = push.push_fix(run.g, run.cfg.branch, commit, fixed=fixed, to=to)
    if sent.ok:
        fix["pushed"] = sent.head
        run.sent = str(sent.head)
        # 載せ直したときに下に入った origin のコミットは、このラウンドで作ったものでない
        _record_fixes(run, str(sent.origin_head) if sent.rebased else reviewed_head, run.sent)
        if sent.rebased:
            fix[REBASED] = True
            warning = f"round {round_no} の修正の送信で、レビューしていない origin のコミットが入った"
            run.note(round_no, "push", "origin の先頭へ載せ直して送った", warning)
        return True
    run.journal.reopen(store.list_of(fix, "fixed"))
    if sent.reason == push.OUTSIDE_BOUNDARY:
        fix[rd.WITHHELD] = sent.reason
    elif sent.head is not None:
        # 載せ直した後に送れなければ、載せ直した方
        checked = check_commit or run.cfg.isolated  # 専用の作業場所の送り直しは、同期の前に照らしている
        _set_range(fix, str(sent.origin_head) if sent.rebased else reviewed_head, sent.head, checked)
    label = "範囲の外のコミット" if sent.reason == push.OUTSIDE_BOUNDARY else "衝突"
    tail = f"（{label}: {', '.join(sent.conflicts)}）" if sent.conflicts else ""
    run.note(round_no, "push", f"送れない（{sent.reason}）", f"round {round_no} の修正を送れなかった: {sent.reason}{tail}")
    return False
