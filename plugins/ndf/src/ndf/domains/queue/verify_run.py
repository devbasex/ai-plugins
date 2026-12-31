"""`ndf verify <確かめの Issue>`: 環境ごとにまとめた確かめを、手順のステップごとに流して結果を元の Issue に書く（#6386。設計は
docs/ndf/detail/queue-verify.md の「流れ」の 4〜7 と「続きから進む」）。

`ndf supervisor` が待機中のキューの順でスロットの空いたときに新しいセッションの子で起動する。人が打ってもよい。工程はここが進め、AI は次の 2 か所だけで呼ぶ。

| AI を呼ぶ所 | 返すもの（決まった形の JSON） |
| --- | --- |
| 手順（初めて流すときに 1 回） | ステップの並び。待つステップ（`seconds` か `until` と上限 `cap`）か、AI のステップ（すること `do` と確かめる行 `rows`） |
| AI のステップ（ステップごとに 1 回。実装した会話を使い回さない） | 行ごとの結果・証拠・理由（`verify_results.judged` が直す） |

記録は `ndf run` の記録の保存先の `verify/` の DBOS に、確かめの Issue ごとの回（`verify-<番号>-<回>`）で残す。手順・AI のステップ・
結果の書き込みは耐久ステップなので、途中で落ちた回を流し直しても、済んだステップの AI を呼び直さない。待つステップに来たら回を終え（`waiting`。
次に起動してよい時刻 `retry_at` を添える）、次の回が前の回の記録（`job`）から続ける。済んだ確かめの Issue でもう一度実行しても、確かめ直さない。

AI のステップの回答は、そのステップを終えたその時に元の Issue へ書く（`verify_results.write_answers`）。全部のステップが済んだら、回答の無い行を
確かめられなかったとして書き、確かめの Issue を閉じる。

AI のステップが期限（`verify.ai`）を超えても、済んだ行の結果は残す（#7188）。AI は 1 行済むごとに結果を途中の記録のファイルへ足し、失敗したら
ここがそのファイルを読む。結果の無い行だけを時間切れとし、次の回では、その行をほかの行と組ませない（`settle_plan` の `alone`）。単独のステップで
時間切れになった行は、次の回で場面ごとの AI のステップに分け、全部の場面が済んでから 1 つの結果にして書く（#7348）。

確かめの中で起動した AI とコマンドには、確かめの Issue の専用の一時領域（`run.scratch`）を渡す。確かめが終われば（通らなかった・時間切れ・
止めたときも）、それを使うプロセスを、別のセッションで動くものも止めて消す（`run_owned`。#7359）。待つステップで回を終えるときは、
後のステップが前のステップの準備を使えるように残し、次の回が引き継ぐ。

AI の回答は行の文で照らし、AI が前置き（`check: ` など）を落として写しても当てる。それでも無い行は、その行だけをその場でもう一度問う（#7348）。
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import subprocess
import tempfile
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf import cli, contracts
from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.contracts import limits, result
from ndf.core import durable, durable_calls, issue_body, places, settings, tracker
from ndf.domains.queue import verify_plan, verify_results, verify_steps
from ndf.domains.run import children, lock, owners, plan_identity, record, scratch, start_conditions, step_settings, trackers, upgrade
from ndf.domains.run.ai import Failed, Launch, TimedOut, call_ai
from ndf.domains.run.spend import Spend

TOOL = cli.tool_of(__name__)
PLAN_PROMPT, PLAN_SCHEMA = "workflow/verify/plan.md", "workflow/verify/plan.schema.json"
STEP_PROMPT, STEP_SCHEMA = "workflow/verify/step.md", "workflow/verify/step.schema.json"
# AI の 1 回の呼び出しの上限の秒
AI_LIMIT = "verify.ai"
# 読み取りのコマンドを待つステップを読み直す間隔の秒
POLL = "verify.poll"
# 読み取りのコマンドを 1 回打つ上限の秒
PROBE = "verify.probe"
# AI のステップに許す Tool（環境の操作は届く手段のコマンドを Bash で打つ）
TOOLS = "Bash,Read,Grep,Glob"
# 手順の AI へ渡す行の番号（`R1` から）と、AI が返した行の文から番号を読む形
ROW_ID = "R{}"
_ROW_ID = re.compile(r"^\s*R(\d+)\b")
# 手順の AI へ渡す、ほかの行と組ませない行に添える文（#7188）
ALONE_NOTE = "（前の回で時間切れになった。この行だけの AI のステップにする）"
SPLIT_NOTE = "（前の回で、この行だけの AI のステップでも時間切れになった。場面ごとに 2 つ以上の AI のステップに分ける）"
FORM_NOTES = {verify_plan.ALONE: ALONE_NOTE, verify_plan.SPLIT: SPLIT_NOTE}
NOT_SPLIT = "手順の AI が、時間切れになったこの行を場面ごとの AI のステップに分けなかったので流さなかった"
# AI のステップですること（`do`）に添える文: 1 行を場面ごとに確かめるとき・前のステップが失敗したとき・回答に無い行をもう一度問うとき（#7348）
SCENE_NOTE = (
    "\n\n次の行は、場面ごとの複数のステップに分けて確かめる。このステップに書いた場面だけを確かめ、その場面の結果を行の結果として返す。"
    "ほかの場面を見ていないことは `unverified` の理由にしない。\n{}"
)
FAILURES_NOTE = (
    "\n\n前のステップが失敗した（{}）。そのステップが残すはずの準備が無ければ自分で準備し、できなければ、進めなかった理由にこの失敗を書く。"
)
AGAIN_NOTE = "\n\n前の呼び出しの回答に、下の確かめる行の結果が無かった。下の行だけを確かめ、必ず結果を返す。"
NO_ANSWER = "AI の回答にこの行が無い（この行だけをもう一度問うても無かった）"
# AI のステップの AI が、済んだ行の結果を 1 行ずつ足す途中の記録のファイル（#7188）
KEPT = "rows.jsonl"
# 1 行を場面ごとに確かめる AI のステップのマーカー
SCENES = "scenes"
# 記録の保存先（`ndf run` の記録の保存先の下）・回の ID の頭・結果の metrics のキー
FOLDER, PREFIX, KEY = "verify", "verify-", "verify"
_ID = re.compile(rf"^{PREFIX}(\d+)-(\d+)$")
_ctx: dict[str, Any] = {}


class StepFailed(Failed):
    """AI のステップの失敗。`answers` は失敗するまでに済んだ行の回答、`late` は期限を超えたか（#7188）。使用量は足し終えているので持たない。"""

    def __init__(self, failed: Failed, answers: Sequence[Mapping[str, Any]]) -> None:
        super().__init__(failed.reason)
        self.answers, self.late = answers, isinstance(failed, TimedOut)


class Outside(Protocol):
    """`ndf verify` の外の口。テストは差し替える。"""

    issues: verify_results.Issues
    version: str

    def environment(self, name: str) -> Optional[Mapping[str, Any]]: ...

    def plan(self, environment: str, about: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]: ...

    def step(self, environment: str, about: Mapping[str, Any], step: Mapping[str, Any]) -> list[dict[str, Any]]: ...

    def probe(self, command: str) -> bool: ...

    def exists(self, path: str) -> bool: ...


def ai_seconds() -> float:
    """AI の 1 回の呼び出しの上限の秒（`ndf supervisor` の仕分けも同じ秒）。"""
    return limits.seconds(AI_LIMIT)


def verify_folder(main: Path) -> Path:
    """記録の保存先。"""
    return places.resolve("ndf-run", main) / FOLDER


def _turns(folder: Path, number: int) -> list[tuple[int, Any]]:
    """確かめの Issue `number` の回（回の数と行）を古い順に。"""
    if not durable.schema_of(folder / record.FILE):
        return []
    head = f"{PREFIX}{number}-"
    with durable.records_reader(record.database_url(folder)) as client:
        rows = client.list_workflows(workflow_id_prefix=[head], load_input=False, load_output=True)
    return sorted(((int(r.workflow_id[len(head) :]), r) for r in rows if r.workflow_id[len(head) :].isdigit()), key=lambda t: t[0])


def _saved_job(folder: Path, workflow_id: str) -> Optional[dict[str, Any]]:
    """結果を出さずに終わった（落ちた）回が最後に残した記録。続きはそのステップから進める。"""
    with durable.records_reader(record.database_url(folder)) as client:
        found = client.get_event(workflow_id, record.EVENT, timeout_seconds=0)
    return dict(found) if found else None


def keep_last_turns(folder: Path) -> None:
    """記録の DB の**写し**を、確かめの Issue ごとの最後の回だけにする（`carry`。#7123）。次の回も、済んだかの見分けも、最後の回だけを読む。"""
    with durable.records_reader(record.database_url(folder)) as client:
        rows = client.list_workflows(workflow_id_prefix=[PREFIX], load_input=False, load_output=False)
        turns = sorted((int(got[1]), int(got[2]), r.workflow_id) for r in rows if (got := _ID.match(r.workflow_id)))
        kept = {number: workflow_id for number, _turn, workflow_id in turns}
        client.delete_workflows([workflow_id for number, _turn, workflow_id in turns if workflow_id != kept[number]], delete_children=False)


def run_verify(folder: Path, number: int, outside: Outside) -> dict[str, Any]:
    """確かめの Issue `number` を 1 回流し、結果 JSON を返す。前の回が待つステップで終わっていれば、その記録から続ける。"""
    record.launch_for(folder)
    _ctx.update(outside=outside)
    turns = _turns(folder, number)
    last = turns[-1][1] if turns else None
    if last is not None and last.status in durable.WAITING:
        got = durable_calls.resume_unfinished(last.workflow_id)
    elif last is not None and last.output is not None and last.output["state"] == verify_steps.FINISHED:
        got = last.output  # 済んだ確かめは確かめ直さない
    else:
        job = None if last is None else last.output["job"] if last.output is not None else _saved_job(folder, last.workflow_id)
        turn = turns[-1][0] + 1 if turns else 1  # 別の PC から読み戻した記録には、最後の回だけがある（`keep_last_turns`）
        got = durable.start(verify_workflow, f"{PREFIX}{number}-{turn}", number, job)
    return _verify_result(number, outside.issues.ref(number), got)


def _verify_result(number: int, name: str, got: Mapping[str, Any]) -> dict[str, Any]:
    """回の結果 JSON。`name` は人が読む文に書く確かめの Issue の番号。"""
    counts = Counter(str(row["result"]) for row in got["results"])
    shown = "・".join(f"{verify_results.RESULT_WORDS[k]} {v} 行" for k, v in sorted(counts.items())) or "書いた結果なし"
    said = (
        f"確かめの Issue {name}: {shown}"
        if got["state"] == verify_steps.FINISHED
        else f"確かめの Issue {name}: 待つステップで止めた（次は {got['retry_at']}）"
    )
    metrics = {KEY: {"issue": number, "state": got["state"], "retry_at": got["retry_at"], "results": list(got["results"])}}
    return result.result(TOOL, result.OK, said, metrics=metrics)


@durable.workflow
def verify_workflow(number: int, job: Optional[dict[str, Any]]) -> dict[str, Any]:
    """確かめの Issue の 1 回。入力は前の回の記録（初めてなら None）、出力は状態・記録・この回に書いた結果・次に起動してよい時刻。"""
    environment, rows = verify_plan.verify_issue_rows(verify_read(number))
    if job is None:
        made = verify_make_plan(environment, rows)
        # 前のバージョンが記録した手順（リスト）を回復するときも読めるようにする（呼び出しの順は変わらない）
        made = {"steps": made, "reason": None} if isinstance(made, list) else made
        job = verify_steps.new_job(made["steps"])
        for row in rows if made["reason"] is not None else []:
            job["answers"][str(row["text"])] = verify_results.unverified_answer(str(row["text"]), made["reason"])
        for text in made["unsplit"] if "unsplit" in made else []:
            job["answers"][text] = {**verify_results.unverified_answer(text, NOT_SPLIT), verify_results.NEXT_FORM: verify_plan.STOPPED}
    texts = [str(r["text"]) for r in rows]
    written: list[dict[str, Any]] = []

    def ask(index: int, step: Mapping[str, Any]) -> list[dict[str, Any]]:
        answers = verify_steps.add_parts(job, verify_ask(environment, index, step, verify_steps.failures(job)))
        ended = set(step["rows"]) - verify_steps.later_rows(job, index + 1)  # 後のステップに場面が残る行は、まだ書かない
        written.extend(verify_write(number, environment, [r for r in rows if r["text"] in ended], answers))
        return answers

    now = datetime.fromisoformat(verify_now())
    state = verify_steps.proceed(job, texts, ask, verify_probe, now, lambda saved: durable_calls.set_event(record.EVENT, dict(saved)))
    retry_at = None
    if state == verify_steps.WAITING:
        retry_at = verify_steps.resume_at(job, now, limits.seconds(POLL))
    else:
        answered = {str(r["text"]) for r in written} | set(job["written"])
        rest = [r for r in rows if r["text"] not in answered]
        written.extend(verify_write(number, environment, rest, [job["answers"][r["text"]] for r in rest if r["text"] in job["answers"]]))
        verify_close(number, written)
    job["written"] = sorted({*job["written"], *(str(r["text"]) for r in written)})
    return {"state": state, "job": job, "results": written, "retry_at": retry_at}


@durable.step
def verify_read(number: int) -> str:
    """確かめの Issue の本文。"""
    return _ctx["outside"].issues.body(number)


@durable.step
def verify_now() -> str:
    """この回の時刻（流し直しても同じ時刻を使う）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _environment_about(environment: str) -> Mapping[str, Any]:
    found = _ctx["outside"].environment(environment)
    return {} if found is None else found


@durable.step
def verify_make_plan(environment: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """手順を AI に作らせ、スクリプトの決まりで直す。手順（`steps`）と、手順を作れなかった理由（`reason`。作れたら None）、
    場面ごとに分けるはずが分かれず流さない行（`unsplit`。#7348）を返す。
    設定に無い環境・手段に要る環境変数（`needs_env`）が渡っていない環境・AI が失敗したときは、手順を空にし、行は全部その理由で確かめられなかったになる。"""
    if not rows:
        return {"steps": [], "reason": None}
    about = _ctx["outside"].environment(environment)
    if about is None:
        return {"steps": [], "reason": f"手順に入らなかった（環境 {environment} が設定の verify.environments に無い）"}
    lacking = verify_plan.missing_env({environment: about}, os.environ).get(environment)
    if lacking:  # AI を起動しない（#6665）
        return {"steps": [], "reason": f"手順に入らなかった（{verify_plan.missing_env_reason(lacking)}）"}
    try:
        steps = _ctx["outside"].plan(environment, about, rows)
    except Failed as exc:
        return {"steps": [], "reason": f"手順に入らなかった（手順の AI が失敗した: {exc.reason}）"}
    alone, split = ({str(r["text"]) for r in rows if r.get(form)} for form in (verify_plan.ALONE, verify_plan.SPLIT))
    settled = settle_plan(steps, [str(r["text"]) for r in rows], alone | split)
    unsplit = {t for s in settled if not s.get(SCENES) for t in verify_steps.rows_to_check(s)} & split
    return {
        "steps": [s for s in settled if not unsplit.intersection(verify_steps.rows_to_check(s))],
        "reason": None,
        "unsplit": sorted(unsplit),
    }


def _bare(text: str) -> str:
    """行の文から `check: <環境>:` の前置きと前後の空白を除いた、確かめること。"""
    found = start_conditions.condition_of(f"- {text.strip()}")
    return str(found["what"]).strip() if found is not None and found["kind"] == start_conditions.CHECK else text.strip()


def _same_row(said: str, text: str) -> bool:
    """AI が写した文 `said` が行 `text` か。`check: ` も `<環境>: ` も、前置きの片方か両方を落としていても当てる。"""
    said = said.strip().removeprefix("- ")  # 一覧の行の頭ごと写す回答もある（#7348）
    found = start_conditions.condition_of(f"- {text.strip()}")
    if found is None or found["kind"] != start_conditions.CHECK:
        return said.strip() == text.strip()
    rest = said.strip().removeprefix(f"{start_conditions.CHECK}:").strip()
    rest = rest.removeprefix(f"{found['environment']}:").strip()
    return rest == str(found["what"]).strip()


def match_row(said: str, texts: Sequence[str]) -> Optional[str]:
    """手順の AI が `rows` に書いた 1 件 `said` を確かめの Issue の行の文へ当てる。番号（`R1` など）で指していれば番号で、
    指していなければ `check: <環境>:` の前置きと前後の空白を除いた文で照らす。当たらなければ None。"""
    found = _ROW_ID.match(said)
    if found is not None and 1 <= int(found[1]) <= len(texts):
        return texts[int(found[1]) - 1]
    return next((t for t in texts if _same_row(said, t)), None)


def _settled_step(step: Mapping[str, Any], texts: Sequence[str], alone: Collection[str]) -> Optional[dict[str, Any]]:
    """AI の手順の 1 ステップを直したもの（`settle_plan`）。外すステップは None。"""
    if step["kind"] == verify_steps.WAIT and ("seconds" in step or "until" in step):
        return {k: step[k] for k in ("kind", "seconds", "until", "cap") if k in step}
    if step["kind"] != verify_steps.AI:
        return None
    kept = list(dict.fromkeys(t for t in (match_row(str(r), texts) for r in step["rows"]) if t is not None))
    if len(kept) > 1:
        kept = [t for t in kept if t not in alone]
    return {"kind": verify_steps.AI, "do": str(step["do"]), "rows": kept} if kept else None


def settle_plan(steps: Sequence[Mapping[str, Any]], texts: Sequence[str], alone: Collection[str] = ()) -> list[dict[str, Any]]:
    """AI の手順を直す: 知らない種類のステップ・待つものの無い待つステップを外し、AI のステップの行を確かめの Issue の行（`match_row`）
    だけにする。前の回で時間切れになった行 `alone` は、ほかの行と一緒のステップから外す（#7188）。どの AI のステップにも入らなかった行は捨てず、
    行ごとに 1 つの AI のステップを末尾に足す。2 つ以上の AI のステップに入った行は場面ごとに確かめる行とし、そのステップにマーカー（`SCENES`）と
    決まり（`SCENE_NOTE`）を添える（#7348）。"""
    out = [settled for step in steps if (settled := _settled_step(step, texts, alone)) is not None]
    planned = {t for step in out if step["kind"] == verify_steps.AI for t in step["rows"]}
    out.extend({"kind": verify_steps.AI, "do": _bare(t), "rows": [t]} for t in texts if t not in planned)
    times = Counter(t for step in out for t in verify_steps.rows_to_check(step))
    return [_with_scenes(step, [t for t in verify_steps.rows_to_check(step) if times[t] > 1]) for step in out]


def _with_scenes(step: dict[str, Any], shared: Sequence[str]) -> dict[str, Any]:
    """ほかの AI のステップと場面を分け合う行 `shared` があれば、ステップにマーカーと、この場面だけを確かめる決まりを添える（#7348）。"""
    if not shared:
        return step
    return {**step, "do": f"{step['do']}{SCENE_NOTE.format(chr(10).join(f'- {t}' for t in shared))}", SCENES: True}


@durable.step
def verify_ask(environment: str, index: int, step: Mapping[str, Any], failures: Sequence[str] = ()) -> list[dict[str, Any]]:
    """AI のステップを 1 つ流し、行ごとの回答を返す。回答に無い行は、その行だけをもう 1 回問う（#7348）。それでも無い行は確かめられなかったとし、
    前のステップの失敗 `failures` があればそれを理由にする。証拠の無い場面がほかの場面の証拠で通らないよう、ここで回答を検査する。"""
    told = {**step, "do": f"{step['do']}{FAILURES_NOTE.format('・'.join(failures))}"} if failures else dict(step)
    answers = _step_answers(environment, index, told)
    missing = [t for t in step["rows"] if t not in answers]
    if missing:
        answers.update(_step_answers(environment, index, {**told, "do": f"{told['do']}{AGAIN_NOTE}", "rows": missing}))
    reason = f"前のステップが失敗し、この行の確かめに進めなかった（{'・'.join(failures)}）" if failures else NO_ANSWER
    got = [answers[t] if t in answers else verify_results.unverified_answer(t, reason) for t in step["rows"]]
    return [verify_results.judged(a, _ctx["outside"].exists) for a in got]


def _step_answers(environment: str, index: int, step: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """AI を 1 回呼び、ステップの行の文 → 回答を返す。AI が失敗したら、済んだ行の回答は残し（#7188）、ほかの行を確かめられなかったとする。"""
    try:
        return by_row(_ctx["outside"].step(environment, _environment_about(environment), step), step["rows"])
    except Failed as exc:
        reason = f"AI のステップ {index + 1} が失敗した: {exc.reason}"
        marks: dict[str, Any] = {verify_results.STEP_FAILED: reason}
        if isinstance(exc, StepFailed) and exc.late:
            marks |= {verify_results.TIMED_OUT: True, verify_results.NEXT_FORM: _form_after_timeout(step)}
        done = by_row(exc.answers, step["rows"]) if isinstance(exc, StepFailed) else {}
        return {t: done[t] if t in done else {**verify_results.unverified_answer(t, reason), **marks} for t in step["rows"]}


def _form_after_timeout(step: Mapping[str, Any]) -> str:
    """時間切れになったステップの行を次に流す形。同じ形では流さない: まとめたステップ → 単独 → 場面ごと → 流さない（#7348）。"""
    if len(step["rows"]) > 1:
        return verify_plan.ALONE
    return verify_plan.STOPPED if step.get(SCENES) else verify_plan.SPLIT


def by_row(answers: Sequence[Mapping[str, Any]], texts: Sequence[str]) -> dict[str, dict[str, Any]]:
    """AI の回答 `answers` を、ステップの行の文 `texts` へ当てる（`match_row`）。知らない行の回答は読まない。同じ行が 2 度あれば後のものを採る。"""
    return {text: {**a, "row": text} for a in answers if (text := match_row(str(a["row"]), texts)) is not None}


@durable.step
def verify_probe(command: str) -> bool:
    """待つステップの読み取りのコマンドが成功したか。"""
    return bool(_ctx["outside"].probe(command))


@durable.step
def verify_write(
    number: int, environment: str, rows: Sequence[Mapping[str, Any]], answers: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """行の結果を元の Issue に書き、書いた結果（行の文を添える）を返す。"""
    if not rows:
        return []
    outside = _ctx["outside"]
    at = datetime.now(timezone.utc)
    context = {
        "at": at.isoformat(timespec="minutes"),
        "version": outside.version,
        "environment": environment,
        "verify_issue": number,
        "since": (at - timedelta(days=7)).isoformat(timespec="seconds"),
    }
    got = verify_results.write_answers(outside.issues, rows, answers, context, outside.exists)
    return [{"issue": r["issue"], "text": r["text"], **g} for r, g in zip(rows, got)]


@durable.step
def verify_close(number: int, written: Sequence[Mapping[str, Any]]) -> None:
    """行が全部終わった確かめの Issue に結果の数を書いて閉じる。"""
    issues = _ctx["outside"].issues
    if issues.is_closed(number):
        return
    texts = [f"{verify_results.RESULT_WORDS[r['result']]}: {issues.ref(r['issue'])} {r['text']}" for r in written] or ["確かめる行が無い"]
    shown = "\n".join(issue_body.progress_line(issue_body.VERIFY_RESULT, text) for text in texts)
    issues.put_in_body(number, "## 進行", f"## 進行\n\n{shown}\n")
    issues.close(number, "確かめる行が全部終わった（ndf verify）")


def _kept_answer(line: str) -> Optional[dict[str, Any]]:
    """途中の記録の 1 行の回答。決まった形でなければ None。"""
    try:
        answer = json.loads(line)
    except ValueError:  # noqa: NDF401 外部コマンド: AI が書きかけで止まった行。残りの行の回答は使う
        return None
    return None if contracts.schema_errors({"rows": [answer]}, STEP_SCHEMA) else answer


def kept_answers(path: Path, texts: Sequence[str]) -> list[dict[str, Any]]:
    """途中の記録 `path` から、ステップの行 `texts` の済んだ回答。決まった形でない行（書きかけで止まった最後の行など）と、知らない行は読まない。
    同じ行が 2 度あれば後のものを採る。"""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    return list(by_row([a for a in map(_kept_answer, lines) if a is not None], texts).values())


def _environment_words(environment: str, about: Mapping[str, Any]) -> dict[str, Any]:
    """手順の AI と確かめの AI への指示に入れる、環境の名前・説明・検証用のリポジトリ（#7429）。名前で指しても環境変数で指しても同じになるよう、
    説明からは `writable_repos` を除き、引いた後の名前だけを渡す。"""
    repos, unusable = verify_plan.writable_repos(about, os.environ)
    lacking = f"（値が無いか形が違い、許しにならなかった環境変数: {', '.join(unusable)}）" if unusable else ""
    return {
        "environment": environment,
        "about": {k: v for k, v in about.items() if k != verify_plan.WRITABLE_REPOS},
        "writable": f"{', '.join(repos) or '無し'}{lacking}",
    }


class RealOutside:
    """`ndf verify` の本物の外の口。"""

    # この確かめの専用の一時領域（`run_owned` が決める）と、シグナルか Ctrl+C で止めている途中か
    area: Optional[scratch.Scratch] = None
    ending = False

    def __init__(self, main: Path) -> None:
        self.main = main
        self.issues = trackers.open_tracker(main, lambda: github.GitHub(record_repo(main), github.client()))
        self.version = upgrade.OWN_VERSION or "不明"
        self.spent = Spend()  # この回の AI の使用量（計画の履歴が読む。#6642）
        self._environments = verify_plan.configured(step_settings.opened(main))[1]

    def environment(self, name: str) -> Optional[Mapping[str, Any]]:
        return self._environments.get(name)

    def plan(self, environment: str, about: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        shown = "\n".join(
            f"- {ROW_ID.format(i)}: {r['text']}{''.join(note for form, note in FORM_NOTES.items() if r.get(form))}"
            for i, r in enumerate(rows, 1)
        )
        words = _environment_words(environment, about)
        prompt = contracts.load_text(PLAN_PROMPT).format(**words, rows=shown, seconds=f"{ai_seconds():g}")
        answer = self._ask(prompt, PLAN_SCHEMA, "Read,Grep,Glob")
        return list(answer["steps"])

    def step(self, environment: str, about: Mapping[str, Any], step: Mapping[str, Any]) -> list[dict[str, Any]]:
        shown = "\n".join(f"- {t}" for t in step["rows"])
        folder = verify_folder(self.main)
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="step-", dir=folder) as made:  # AI が書ける、作業場所の中に置く
            kept = Path(made) / KEPT
            given = {**_environment_words(environment, about), "do": step["do"], "rows": shown, "kept": kept}
            try:
                answer = self._ask(contracts.load_text(STEP_PROMPT).format(**given), STEP_SCHEMA, TOOLS)
            except Failed as failed:
                raise StepFailed(failed, kept_answers(kept, step["rows"])) from failed
            return [*kept_answers(kept, step["rows"]), *answer["rows"]]  # 最後の回答から落ちた行も、途中の記録にあれば使う

    def _ask(self, prompt: str, schema: str, tools: str) -> dict[str, Any]:
        """AI を 1 回呼び、使用量を足して回答を返す。失敗した呼び出しの使用量も足す。"""
        try:
            with self._owned():
                answer, spent, _account = call_ai(prompt, self.main, ai_seconds(), schema, Launch(None, tools, (self.main,)))
        except Failed as failed:
            if self.ending:  # 止めたために AI が落ちただけなので、確かめられなかったと書かず、次の回がこのステップから続ける
                raise KeyboardInterrupt from failed
            self.spent += failed.spent
            raise
        self.spent += spent
        return answer

    def _owned(self) -> AbstractContextManager[None]:
        """この中で起動した子に、この確かめの一時領域を渡す。落ちた回の続きは DBOS の別のスレッドが流すので、起動のたびに決める。"""
        return nullcontext() if self.area is None else children.owned_by_scratch(self.area)

    def end(self, _signum: int = 0) -> None:
        """止めている途中にする。"""
        self.ending = True

    def probe(self, command: str) -> bool:
        with self._owned():
            env = {**os.environ, **children.scratch_env()}
        limit = limits.seconds(PROBE)
        try:
            done = subprocess.run(["bash", "-c", command], cwd=self.main, env=env, capture_output=True, timeout=limit, check=False)
        except subprocess.TimeoutExpired:  # noqa: NDF401 外部コマンド: 読み取りが終わらなければ、まだ済んでいないとして待ち続ける
            return False
        return done.returncode == 0

    def exists(self, path: str) -> bool:
        return Path(path).is_file()


def run_owned(main_dir: Path, number: int, outside: RealOutside) -> dict[str, Any]:
    """確かめの Issue `number` を、専用の一時領域を渡して 1 回流し、結果 JSON を返す（#7359）。

    抜けるときに、確かめの中から起動したプロセスを止めて一時領域を消す。待つステップで終えた回だけは、次の回のために残す。
    一時領域の記録は `ndf run` と同じ保存先に置き、落ちた回と続かなかった回の分は `ndf supervisor` の周が片付ける。"""
    folder = places.resolve("ndf-run", main_dir)
    until: Optional[float] = None  # 一時領域を残す期限
    with children.handling_signals(outside.end):
        area = outside.area = scratch.reopen_scratch(folder, number) or scratch.create_scratch(folder, number)
        try:
            got = run_verify(verify_folder(main_dir), number, outside)
            retry_at = got["metrics"][KEY]["retry_at"]
            until = None if retry_at is None else verify_steps.kept_until(retry_at)
            return got
        except KeyboardInterrupt:  # 新しい組で動く AI には Ctrl+C が届かない
            outside.end()
            children.stop_live()
            raise
        finally:
            if until is None:
                children.end_scratch(area)
            else:
                scratch.hold_scratch(area, until)


def not_owned_reason(main_dir: Path, number: int) -> Optional[str]:
    """確かめの Issue `number` をこの計画が受け持てず、流さない理由。受け持てたら None（#7877）。"""
    g = Git(main_dir)
    try:
        claimed = owners.claim_issue(g, g.remote(), number, plan_identity.current(main_dir))
    except (GitError, lock.LockError) as exc:
        return f"どの計画が受け持つかを確かめられない: {exc}"
    if claimed.mine:
        return None
    holder = claimed.holder or claimed.running
    return owners.held_text(holder.machine if holder is not None else "ほかのマシン")


def record_repo(main: Path) -> str:
    """メインディレクトリの GitHub のリポジトリ（owner/name）。"""
    return Git(main).remote_repo()


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"ndf {TOOL}", description="環境ごとにまとめたマージ後の確かめ（確かめの Issue）を流し、結果を元の Issue に書く"
    )
    p.add_argument(
        "issue",
        type=tracker.issue_number,
        nargs="?",
        help="確かめの Issue の番号（ndf supervisor が環境ごとに起票する。Redmine のチケットは #R番号・redmine#番号・R#番号 でもよい）",
    )
    p.add_argument(
        "--usage", action="store_true", help="確かめに行く前に、このマシンの利用の記録で済んだマージ後の確認の行を 1 回拾う（#6675）"
    )
    return p


def _match_usage(main_dir: Path) -> int:
    """`ndf verify --usage`: 利用の記録で済んだ行を 1 回拾い、書いた結果の数を返す（中身は `ndf supervisor` の巡回と同じ関数）。"""
    world = importlib.import_module("ndf.domains.queue.world").World(1)
    written = importlib.import_module("ndf.domains.queue.verify_cycle").usage_once(world, str(main_dir))
    counts = Counter(str(row["result"]) for row in written)
    shown = "・".join(f"{verify_results.RESULT_WORDS[k]} {v} 行" for k, v in sorted(counts.items())) or "利用の記録で済んだ行なし"
    return result.emit(result.result(TOOL, result.OK, f"利用の記録: {shown}", metrics={KEY: {"usage": written}}))


def main(argv: list[str]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    main_dir = places.main_dir(Path.cwd())
    if args.usage:
        return _match_usage(main_dir)
    if args.issue is None:
        parser.error("確かめの Issue の番号か --usage を渡す")
    try:
        outside = RealOutside(main_dir)
        if (why := not_owned_reason(main_dir, args.issue)) is not None:
            return result.emit(result.stopped(TOOL, "precondition", f"確かめを流さない: {why}"))
        got = run_owned(main_dir, args.issue, outside)
        got["metrics"][KEY].update(outside.spent.fields())
        return result.emit(got)
    except settings.SettingsError as exc:
        return result.emit(result.stopped(TOOL, "invalid", f"設定を読めない: {exc}"))
    finally:
        record.stop_dbos()
