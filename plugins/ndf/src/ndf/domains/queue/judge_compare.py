"""判断の AI の比べ方（設定 `queue.judge_talk` の `compare`）: 同じ判断の材料を、計画が使う `fresh` と並べてほかの形にも解かせ、記録する（#7567）。

計画が使うのは `fresh` の回答だけである。ほかの形は計画と別のプロセス（`ndf supervisor --judge-compare-run <判断の ID>`。人は打たない）が同時に解き、
計画は待たない。比べるための処理は、どこで失敗しても理由を標準エラーに出すだけで、`fresh` の判断に影響しない（`ask_beside`）。

- **数（`queue.judge_compare_count`）:** リポジトリごとに、比べた判断（`judge_compare_decide.compared`）がこの数になったら、ほかの形を呼ばない
- **飛ばす:** アカウントの使用率が上限に近い（`account_usage.throttle` が絞る）・前の判断の比べる呼び出しがまだ動いているなら、`fresh` だけを呼び、
  飛ばした理由を残す
- **採点:** 決めた中身が形の間で違う判断を、形の名前を A・B… の記号に替えて書き出し（`export_blind`）、記号ごとの点を受けて（`grade`）形ごとに集計する

保存先は計画の保存先の `judge-compare/`（所有者だけが読める）。

| ファイル | 中身 | 消す時 |
| --- | --- | --- |
| `rows.jsonl` | 判断ごと・形ごとの数と理由。回答も材料も入れない | 消さない（数え終えた比べ方を始め直さないため） |
| `labels.jsonl`・`grades.jsonl` | 判断ごとの記号と形の対応・形ごとの点 | 消さない |
| `texts/<判断の ID>.jsonl` | AI に渡した指示（材料を含む）と、形ごとの回答の全文・失敗の理由の全文 | 最後の記録から `queue.judge-compare` の日数（`prune_texts`） |
| `exports/<リポジトリ>.json` | 採点のための書き出し | 同上。比べるための会話の記録も一緒に消す |
"""

from __future__ import annotations

import json
import os
import random
import shutil
import string
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, TypeVar

from filelock import FileLock, Timeout

from ndf import child_command, cli, contracts, identity
from ndf.adapters import private_rows
from ndf.adapters.git import Git
from ndf.contracts import limits, result
from ndf.core import places, settings
from ndf.domains.hooks import out_of_scope
from ndf.domains.queue import account_usage, judge_compare_decide, judge_materials
from ndf.domains.queue.judge_compare_decide import FORMS, OTHERS, RULES
from ndf.domains.relay import queue_window
from ndf.domains.run import secretary, talk_form_decide, talks
from ndf.domains.run.ai import Called, Failed, Talked, Unreceived
from ndf.domains.run.outside import Outside
from ndf.domains.run.spend import USD, Spend, new_read
from ndf.domains.run.talk_form_decide import FRESH, RESUME, SECRETARY

TOOL = cli.tool_of(f"{__package__}.cli")
RUN_OPTION, EXPORT_OPTION, GRADE_OPTION = "--judge-compare-run", "--judge-export", "--judge-grade"
FOLDER, TEXTS, EXPORTS = "judge-compare", "texts", "exports"
ROWS, LABELS, GRADES = "rows.jsonl", "labels.jsonl", "grades.jsonl"
# 比べる判断の数の設定のキーと、回答と材料を残す日数・判断の AI の時間の上限の設定
COUNT = "queue.judge_compare_count"
KEEP = "queue.judge-compare"
LIMIT = "queue.judge"
GRADES_SCHEMA = "workflow/queue/judge-grades.schema.json"  # `grade` が受ける形
# 比べる呼び出しを飛ばした理由: 使用量の上限に近い・前の判断の比べる呼び出しが終わっていない
USAGE, BUSY = "usage", "busy"

T = TypeVar("T")


def _launch_child(main: Path, args: Sequence[str]) -> None:
    """比べる呼び出しの子を、計画と別のセッションで起動する。終わりは待たない。"""
    argv = child_command.ndf_command(TOOL, *args)
    subprocess.Popen(argv, cwd=main, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


# 子を起動する口（テストで差し替える）
LAUNCH: Callable[[Path, Sequence[str]], None] = _launch_child


# --- 保存先 ----------------------------------


def _store(folder: Path) -> Path:
    """計画の保存先 `folder` の下の、所有者だけが読める保存先。"""
    store = folder / FOLDER
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    return store


def _store_key(main: str) -> str:
    return private_rows.canonical_sha(main)[:12]


def _text_file(store: Path, judgment: str) -> Path:
    return store / TEXTS / f"{judgment}.jsonl"


def _keep_row(path: Path, row: Mapping[str, Any]) -> None:
    with private_rows.file_lock(path, limits.seconds(KEEP)):
        private_rows.write_row(path, row)


def _repo_rows(store: Path, main: str) -> list[dict[str, Any]]:
    return [r for r in private_rows.whole_rows(store / ROWS) if r["repo"] == main]


def _compare_lock(store: Path, main: str) -> FileLock:
    """リポジトリの比べる呼び出しが動いている間、その子が持つ錠。"""
    return FileLock(str(store / f"{_store_key(main)}.lock"), timeout=0)


# --- 計画の側 ----------------------------------


def _without_harm(what: str, act: Callable[[], T]) -> Optional[T]:
    """比べるための処理 `act` を行う。失敗しても理由を出すだけで、計画の判断を続ける。"""
    try:
        return act()
    except Exception as exc:  # noqa: BLE001 外部コマンド: 比べるための処理のどの失敗でも、計画の判断を変えない
        print(f"{what}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return None


def ask_beside(
    main: Path, prompt: str, account: Optional[str], usages: Callable[[], Sequence[Mapping[str, Any]]], ask: Callable[[], Called]
) -> Called:
    """計画の判断 `ask`（`fresh`）の結果をそのまま返す。設定が `compare` なら、同じ指示 `prompt` をほかの形に解かせる子を先に起動し、
    `fresh` の結果も記録する。`usages` はアカウントの使用率の行を読む処理。"""
    judgment = _without_harm("判断の比べる呼び出しを始められない", lambda: _start_others(main, prompt, account, usages))
    if judgment is None:
        return ask()
    began = time.monotonic()
    try:
        called = ask()
    except Exception as exc:
        failed = exc
        _without_harm("判断の比べる記録を残せない", lambda: _keep_call(main, judgment, FRESH, time.monotonic() - began, failed))
        raise
    _without_harm("判断の比べる記録を残せない", lambda: _keep_call(main, judgment, FRESH, time.monotonic() - began, called))
    return called


def _start_others(main: Path, prompt: str, account: Optional[str], usages: Callable[[], Sequence[Mapping[str, Any]]]) -> Optional[str]:
    """比べるなら、材料を書いて子を起動し、判断の ID を返す。比べないなら None。"""
    conf = settings.Settings(main, main, os.environ)
    if conf.resolve(talk_form_decide.SETTING_KEYS[talk_form_decide.JUDGE_PREFIX]).value != talk_form_decide.COMPARE:
        return None
    store = _store(queue_window.folder_of(identity.load().state_dir))
    if len(judge_compare_decide.compared(_repo_rows(store, str(main)))) >= conf.resolve(COUNT).value:
        return None
    now = datetime.now(timezone.utc)
    judgment = f"{now:%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
    skipped = _skip_reason(store, str(main), usages)
    if skipped is not None:
        _keep_row(store / ROWS, {"judgment": judgment, "repo": str(main), "at": now.isoformat(timespec="seconds"), "skipped": skipped})
        return None
    _keep_row(_text_file(store, judgment), {"prompt": prompt, "account": account})
    LAUNCH(main, [RUN_OPTION, judgment])
    return judgment


def _skip_reason(store: Path, main: str, usages: Callable[[], Sequence[Mapping[str, Any]]]) -> Optional[str]:
    if account_usage.throttle(usages(), 1) is not None:
        return USAGE
    try:
        with _compare_lock(store, main):
            return None
    except Timeout:
        return BUSY


def _keep_call(main: Path, judgment: str, arm: str, seconds: float, got: Called | Exception) -> None:
    """呼び出し 1 回の結果 `got` の、回答か失敗の理由の全文を `texts` に、数と理由を `rows` に残す。"""
    store = _store(queue_window.folder_of(identity.load().state_dir))
    failed = got if isinstance(got, Exception) else None
    spent = got.spent if isinstance(got, (Called, Failed)) else Spend()
    talk = got.talk if isinstance(got, Called) else None
    unread = spent.unread > 0 or (failed is not None and not any(spent.tokens))
    text = {"error": str(failed)} if isinstance(got, Exception) else {"answer": got.answer}
    _keep_row(_text_file(store, judgment), {"arm": arm, **text})
    row = {
        "judgment": judgment,
        "repo": str(main),
        "arm": arm,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seconds": round(seconds, 1),
        "new_tokens": None if unread else new_read(spent.fields()),
        "cache_read_tokens": None if unread else spent.tokens.cache_read_input_tokens,
        USD: round(spent.usd, 4),
        # 回答の一部が理由に入ることがあるので、消さない記録には理由の頭だけを残す
        "error": None if failed is None else f"{type(failed).__name__}: {str(failed).split(':')[0]}",
        judge_compare_decide.UNRECEIVED: isinstance(got, Unreceived),
        **_talk_fields(main, arm, talk),
    }
    _keep_row(store / ROWS, row)


def _talk_fields(main: Path, arm: str, talk: Optional[Talked]) -> dict[str, Any]:
    """数の記録の、会話の項目。会話の記録 `talk` が無ければ、呼んだ形のほかは None。"""
    if talk is None:
        return {"form": FORMS[arm], "back_to_fresh": None, "restarted": None, "talk": None, "folder": None}
    folder = str(secretary.talk_dir(main, talk.session)) if talk.session and talk.form == SECRETARY else None
    return {"form": talk.form, "back_to_fresh": talk.fallback, "restarted": talk.reset, "talk": talk._asdict(), "folder": folder}


# --- 比べる呼び出しの子 ----------------------------------


def solve_others(main: Path, judgment: str) -> dict[str, Any]:
    """`ndf supervisor --judge-compare-run <判断の ID>` の本体: 判断 1 つの材料を `fresh` のほかの形に同時に解かせて記録する。"""
    store = _store(queue_window.folder_of(identity.load().state_dir))
    try:
        with _compare_lock(store, str(main)):
            told = private_rows.whole_rows(_text_file(store, judgment))[0]
            prior = _last_talk(_repo_rows(store, str(main)))
            repo = Git(main).remote_repo()
            _solve_all(main, judgment, lambda arm: _solve(main, repo, told["account"], arm, told["prompt"], prior))
            rows = _repo_rows(store, str(main))
            # fresh の記録がまだでも、この判断を数える
            found = {*judge_compare_decide.compared(rows), judgment} - judge_compare_decide.unreceived(rows)
            if len(found) >= _compare_target(main):  # 次からは比べないので、常駐の会話を残さない
                secretary.close_talk(places.resolve("ndf-run", main), main, talk_form_decide.judge_key(repo))
    except Timeout:
        return result.stopped(TOOL, "precondition", "前の判断の比べる呼び出しがまだ動いている")
    return result.result(TOOL, result.OK, f"判断 {judgment} を {len(OTHERS)} つの形に解かせた")


def _solve_all(main: Path, judgment: str, solve: Callable[[str], Called]) -> None:
    """`fresh` のほかの形を同時に解かせ、終わったものから記録する。"""
    with ThreadPoolExecutor(max_workers=len(OTHERS)) as pool:
        calls = {pool.submit(_solved_in, solve, arm): arm for arm in OTHERS}
        for done in as_completed(calls):
            _keep_call(main, judgment, calls[done], *done.result())


def _compare_target(main: Path) -> int:
    return int(settings.Settings(main, main, os.environ).resolve(COUNT).value)


def _solved_in(solve: Callable[[str], Called], arm: str) -> tuple[float, Called | Exception]:
    """形 `arm` で解くのに掛かった秒と、結果か失敗。1 つの形の失敗で、ほかの形の記録を失わない。"""
    began = time.monotonic()
    try:
        got: Called | Exception = solve(arm)
    except Exception as exc:  # noqa: BLE001 外部コマンド: AI のどの失敗も、その形の結果として記録する
        got = exc
    return time.monotonic() - began, got


def _last_talk(rows: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """続ける会話の形の、会話を残した最後の呼び出しの記録。"""
    found = next((r for r in reversed(rows) if r.get("arm") == RESUME and r["talk"] is not None), None)
    return None if found is None else {**found["talk"], "at": found["at"]}


def _solve(main: Path, repo: str, account: Optional[str], arm: str, prompt: str, prior: Optional[Mapping[str, Any]]) -> Called:
    """形 `arm` で、計画の判断と同じ読むだけの Tool・時間の上限・回答の形で 1 回解かせる。回答は返すだけで、計画に渡さない。"""
    step: dict[str, Any] = {"seconds": limits.seconds(LIMIT)}
    if arm == RULES:
        prompt += out_of_scope.referee_section()  # 設定 `queue.judge_out_of_scope` が真のときのレフェリーと同じ文
    else:
        step |= talk_form_decide.judge_step(repo, prior if arm == RESUME else None, FORMS[arm])
    return Outside(main, repo, "", account).decide_talk(prompt, main, step, judge_materials.SCHEMA)


# --- 集計と採点 ----------------------------------


def compare_summary(folder: Path, main: Path) -> Optional[dict[str, Any]]:
    """リポジトリ `main` の比べた結果（`judge_compare_decide.compare_metrics`）。記録が無ければ None。"""
    store = folder / FOLDER
    rows = _repo_rows(store, str(main))
    if not rows:
        return None
    grades = {g["judgment"]: g["scores"] for g in private_rows.whole_rows(store / GRADES)}
    return judge_compare_decide.compare_metrics(rows, grades, _compare_target(main))


def count_more(main: str, kept: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """リポジトリ `main` の比べた数。前に数えた値 `kept` の読んだ位置 `offset` から後の記録だけを読んで足す（#7865）。"""
    path = queue_window.folder_of(identity.load().state_dir) / FOLDER / ROWS
    rows, offset = private_rows.rows_from(path, 0 if kept is None else kept["offset"])
    return {**judge_compare_decide.add_counts(kept, [r for r in rows if r["repo"] == main]), "offset": offset}


def export_blind(folder: Path, main: Path) -> dict[str, Any]:
    """決めた中身が形の間で違う判断の、材料と回答を、形の名前を記号に替えて書き出す。記号と形の対応は `labels.jsonl` だけに残す。

    同じ判断は、もう一度書き出しても同じ記号にする（前の書き出しの採点を戻せるように）。"""
    store = _store(folder)
    known = {r["judgment"]: r["labels"] for r in private_rows.whole_rows(store / LABELS)}
    items = []
    for judgment, arms in judge_compare_decide.compared(_repo_rows(store, str(main))).items():
        texts = private_rows.whole_rows(_text_file(store, judgment))  # 残す日数を過ぎていれば空
        answers = {t["arm"]: t["answer"] for t in texts if "answer" in t and judge_compare_decide.own_answer(arms[t["arm"]])}
        if not judge_compare_decide.differs(answers.values()):
            continue
        if judgment not in known:
            shuffled = random.sample(sorted(answers), len(answers))
            known[judgment] = dict(zip(string.ascii_uppercase, shuffled))
            _keep_row(store / LABELS, {"judgment": judgment, "labels": known[judgment]})
        items.append(
            {"judgment": judgment, "prompt": texts[0]["prompt"], "answers": {k: answers[arm] for k, arm in known[judgment].items()}}
        )
    path = store / EXPORTS / f"{_store_key(str(main))}.json"
    path.parent.mkdir(mode=0o700, exist_ok=True)
    path.unlink(missing_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        json.dump({"to_grade": items}, out, ensure_ascii=False, indent=2)
    text = f"回答が違う判断 {len(items)} 件を {path} に書き出した。記号ごとの点を付けて {GRADE_OPTION} で戻す"
    return result.result(TOOL, result.OK, text, metrics={"export": str(path), "judgments_to_grade": len(items)})


def grade(folder: Path, main: Path, path: Path) -> dict[str, Any]:
    """記号ごとの点のファイル `path`（`GRADES_SCHEMA` の形）を形ごとの点に戻して残し、集計を返す。誤りが 1 つでもあれば何も残さない。"""
    try:
        told = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return result.stopped(TOOL, "precondition", f"採点の結果 {path} を読めない: {exc}")
    wrong = contracts.schema_errors(told, GRADES_SCHEMA)
    store = _store(folder)
    labels = {r["judgment"]: r["labels"] for r in private_rows.whole_rows(store / LABELS)}
    grades = [] if wrong else told["grades"]
    for g in grades:
        unknown = sorted(set(g["scores"]) - set(labels[g["judgment"]] if g["judgment"] in labels else ()))
        if unknown:
            wrong.append(f"判断 {g['judgment']} の記号 {'・'.join(unknown)} は書き出していない")
    if wrong:
        return result.stopped(TOOL, "precondition", f"採点の結果 {path} を受け取れない: {' / '.join(wrong)}")
    for g in grades:
        scores = {labels[g["judgment"]][label]: score for label, score in g["scores"].items()}
        _keep_row(store / GRADES, {"judgment": g["judgment"], "scores": scores})
    return result.result(
        TOOL, result.OK, f"{len(grades)} 件の判断の採点を受け取った", metrics={"judge_compare": compare_summary(folder, main)}
    )


# --- 片付け ----------------------------------


def prune_texts(folder: Path, now: Optional[datetime] = None) -> None:
    """最後の記録から残す日数を過ぎたリポジトリの、回答・材料・書き出しと、比べるための会話の記録を消す。数の記録は残す。"""
    _without_harm("判断の比べる記録を片付けられない", lambda: _drop_aged_texts(folder / FOLDER, now or datetime.now(timezone.utc)))


def _drop_aged_texts(store: Path, now: datetime) -> None:
    texts = {p.stem: p for p in (store / TEXTS).glob("*.jsonl")}
    if not texts:
        return
    before = now - timedelta(days=int(limits.value(KEEP, "count")))
    rows = private_rows.whole_rows(store / ROWS)
    for main in {r["repo"] for r in rows}:
        own = [r for r in rows if r["repo"] == main]
        old = [texts[r["judgment"]] for r in own if r["judgment"] in texts]
        if old and max(datetime.fromisoformat(r["at"]) for r in own) <= before:
            _drop_repo(store / EXPORTS / f"{_store_key(main)}.json", own, old)
    for judgment in texts.keys() - {r["judgment"] for r in rows}:  # 記録を残せずに落ちた判断の材料
        if datetime.fromtimestamp(texts[judgment].stat().st_mtime, timezone.utc) < before:
            texts[judgment].unlink(missing_ok=True)


def _drop_repo(export: Path, rows: Sequence[Mapping[str, Any]], texts: Sequence[Path]) -> None:
    """リポジトリ 1 つの、記録 `rows` が指す会話の記録と、書き出し `export` と、回答と材料 `texts` を消す。"""
    for r in rows:
        transcript = talks.transcript_of(r.get("talk"))
        if transcript is not None:
            talks.drop_transcript(transcript)
        if r.get("folder"):
            shutil.rmtree(r["folder"], ignore_errors=True)
    export.unlink(missing_ok=True)
    for path in texts:
        path.unlink(missing_ok=True)
        Path(f"{path}.lock").unlink(missing_ok=True)
