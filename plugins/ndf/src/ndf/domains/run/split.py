"""`ndf run` の、大きい変更を単独でマージできる Issue へ分ける工程（#6981）。

大きい PR は長く開いたままになり、ほかの PR と衝突してマージをやり直す。そこで、変えるファイルの数を設定の目安（`LIMIT_KEY`）と比べる。
数えるのは、生成物（設定の `workflow.regenerate`）と文書（`.md`）を除いたファイルである。

- 着手の前（`estimate_size`）: 変える見込みのファイルを数える。モードを選ぶ AI が挙げたファイル（記録の `mode_files`）が目安に収まれば AI を呼ばない。
  ほかは読むだけの AI に見積もりと分け方を返させる
- 実装の後（`review_size`）: 作業場所の差分が目安の `OVER` 倍を超えたときだけ、検査の前に AI に分けられるかを見直させる。見直すのは 1 回だけ。
  着手の前の見積もりが目安に収まり、分けるかをまだ考えていない変更は、`UNASKED_OVER` 倍から見直す（#7199）

目安を超え、AI が分け方を返せば、この Issue は最初の範囲（`scope`）だけを作り、残り（`rest`）を起票する。先に作る Issue の結果を使うか、
同じファイルを変える Issue にだけ、先の Issue を待つ `after:` を付ける。実装の後なら、範囲を絞るために実装の工程へ戻る（`Narrowed`）。
決めたことは記録の `split` に残し、分けた理由は Issue の本文にも書く（`REASON_HEADING`）。
決めた分け方は起票の前に記録へ残し（`PLAN`）、途中で落ちたら AI に聞き直さずに続きから分ける（#7085）。
この Issue は最初の範囲だけで閉じるので、この Issue を待つ開いた Issue には残りの Issue を待つ条件を足し、残りは同じ親の子にする（#7095）。

次の変更は、目安を超えても分けずに、理由を記録に残す（#7050）。分けると、CI の待ちが件数の分だけ増えるためである。

- 振る舞いを変えない機械的な変更（言い換え・名前の変更・書式。AI が `mechanical` で返す）と、分けると意味を失う変更（`keep`）
- 分けても 1 列にしか流せず、それでも分ける理由（`why`）を AI が返さない変更

コードの変更と、マージの後に行う操作が混ざる Issue は、ファイルの数によらず、操作だけの残りを運用の Issue（`operation`）に分ける（#7176）。
運用の Issue はラベルを付けて起票し、コードを作る Issue のすべてを `after:` で待つ。見るのは着手の前だけで、混ざるかは AI が読まないと
分からないので、モードを選ぶ AI の挙げたファイルが目安に収まっても AI を呼ぶ。目安が 0 なら見ない。トグル `operation.HANDS_OVER` がオフの間は行わない。

この Issue が流してよい範囲（`queue.scope`）の中にあれば、残りの Issue も範囲へ入れ、必要な理由の行があれば本文に写す（#7296）。
サブリポジトリ（`core/sub_repository`）では、この Issue が範囲の外でも、理由の行が無くても、範囲へ入れて理由を書く。
どちらかが欠けた Issue は、`ndf supervisor` が流さないためである（`need_reason`。#7104）。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.adapters.github_limits import GitHubError
from ndf.core import issue_body
from ndf.core.sub_repository import is_sub_repository
from ndf.domains.backlog import sub_scope
from ndf.domains.run import need_reason, operation, outcome, record, regenerate, report, start_conditions, step_settings
from ndf.domains.run.docs import DOC_SUFFIX, changed_files
from ndf.domains.run.flow import Edited, Job, definition_file, now
from ndf.domains.run.inherited_approval import REASON_HEADING as REASON_HEADING
from ndf.domains.run.trackers import Tracker, put_in_scope, scope_covers

# 決めたことを残す記録の項目
KEY = "split"
# 起票を始めてから済むまでだけ `KEY` に残す、決めた分け方。聞き直すと題が変わり、起票が重なる
PLAN = "division"
# 運用の Issue に分ける操作の、AI の回答（題と本文）と決めた分け方の項目。起票した後は、その URL を残す記録の項目
OPERATION = operation.KEY
# 操作だけを分け、コードは分けないときに、この Issue で作る範囲
CODE_SCOPE = "コードの変更のすべて（マージの後に行う、外部のサービスや設定の操作は除く）"
# 1 つの PR で変えるファイルの数の目安の設定のキー（0 なら分けない）
LIMIT_KEY = "run.split_files"
# 実装の後に見直す倍率。見積もりの外れで毎回見直さないよう、目安を大きく超えたときだけにする
OVER = 2
# 着手の前の見積もりが目安に収まっていたときの倍率。分けない理由がまだ無いので、早めに見直す
UNASKED_OVER = 1.5
# 操作の分け方を AI に求める指示
OPERATION_RULES = "workflow/run/split_operation.md"
# 分けた Issue の本文に足す章
ORIGIN_HEADING = "## 分けた元"


class Narrowed(Edited):
    """実装の後に変更を分けた。この Issue の範囲を絞るため、理由を持って実装の工程へ戻る。"""

    def __reduce__(self) -> tuple[Any, ...]:
        return (Narrowed, (self.reason,))  # 工程の失敗として記録へ書き、回復で読み戻す


def counted_files(job: Job, files: Sequence[str]) -> list[str]:
    """`files` のうち目安に数えるもの（生成物と文書を除く）。"""
    return [f for f in regenerate.without_generated(job, files) if not f.endswith(DOC_SUFFIX)]


def limit(job: Job) -> int:
    """目安のファイルの数。0 なら分けない。"""
    return int(step_settings.opened(job.main).resolve(LIMIT_KEY).value)


def estimate_size(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """着手の前に変えるファイルの数を見積もり、目安を超えれば分ける。決めた後に流し直しても見積もり直さない。"""
    if _resume_divide(job, built=False):
        return
    most = limit(job)
    if "reason" in job.data[KEY] or most == 0:
        job.skip()
        return
    named = job.data.get("mode_files")
    size = None if named is None else len(counted_files(job, named))
    if size is not None and size <= most and not operation.HANDS_OVER:
        _keep_whole(job, size, most, "モードを選ぶ AI が挙げたファイルが目安に収まる")
        return
    how = (
        "1. リポジトリ（この作業場所）を読み、Issue を実装するときに変える見込みのファイルを挙げる\n2. 目安を超えるなら、下の決まりで分ける"
    )
    answer = _ask_split(job, step, job.main, how, most, built=False)
    _decide_split(job, answer, most, built=False)


def review_size(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """実装の後に差分が目安を大きく（`OVER`・`UNASKED_OVER` 倍）超えていれば、PR を出す前に分けられるかを AI に見直させる。見直すのは 1 回だけ。"""
    if _resume_divide(job, built=True):
        return
    most, before = limit(job), job.data[KEY]
    git = Git(job.tree)
    git.run("add", "-A")
    files = counted_files(job, changed_files(git, job.changed_since()))
    over = OVER if "files" in before and before["files"] > most else UNASKED_OVER
    if most == 0 or before.get("built") or len(files) <= most * over:
        job.skip()
        return
    how = f"実装の差分が目安を大きく超えた（{len(files)} 件）。PR を出す前に、分けられるかを見直す。変えたファイル:\n" + "\n".join(
        f"- {f}" for f in files
    )
    if OPERATION in before:
        how += f"\n\nマージの後に行う操作は {before[OPERATION]} が行うので、分け方に入れない。"
    answer = _ask_split(job, step, job.tree, how, most, built=True)
    _decide_split(job, {**answer, "files": files}, most, built=True)


def _ask_split(job: Job, step: Mapping[str, Any], cwd: Path, how: str, most: int, built: bool) -> dict[str, Any]:
    files_what = "変えたファイル" if built else "変える見込みのファイル"
    rules = "" if built else operation.prompt_rules(OPERATION_RULES)
    prompt = job.prompt(step, how=how, files_what=files_what, limit=most, wait=_wait_text(_wait_seconds(job)), operation=rules)
    answer, spent, account = job.outside.decide(prompt, cwd, step, definition_file(step["schema"]))
    job.charge(spent, account)
    return answer


def _wait_seconds(job: Job) -> Optional[float]:
    """1 件を流すたびに掛かる CI とマージとデプロイの待ちの見込み（秒。このリポジトリの記録の中央値）。記録が無ければ None。"""
    return report.delivery_wait_median(outcome.recorded_rows(job.folder))


def _wait_text(seconds: Optional[float], count: Optional[int] = None) -> str:
    """待ちの見込みの文。件数 `count` を渡せば、1 列に流したときの合計も書く。"""
    if seconds is None:
        return "まだ実測が無い"
    each = f"1 件あたり {report.minutes(seconds)}"
    return each if count is None else f"{each} × {count} 件 = {report.minutes(seconds * count)}"


def _decide_split(job: Job, answer: Mapping[str, Any], most: int, built: bool) -> None:
    """AI の回答から、分けるかを決めて記録に残す。実装の後に分けたら `Narrowed` で実装の工程へ戻る。"""
    size = len(counted_files(job, answer["files"]))
    waits = _part_waits(job, answer["scope_files"], answer["rest"])
    whole = _whole_reason(answer, size, most, waits)
    handed = answer.get(OPERATION) if operation.HANDS_OVER and not built else None
    if whole is not None and handed is None:
        _keep_whole(job, size, most, whole, built)
        return
    if whole is None:
        plan = {"scope": answer["scope"], "rest": answer["rest"], "why": answer["why"], "waits": waits}
    else:
        plan = {"scope": CODE_SCOPE, "rest": [], "why": None, "waits": []}
    if handed is not None:
        plan[OPERATION] = handed
    _save(job, files=size, limit=most, since=job.data[KEY].get("since") or now(), **{PLAN: plan})
    _divide(job, built)


def _whole_reason(answer: Mapping[str, Any], size: int, most: int, waits: Sequence[Sequence[int]]) -> Optional[str]:
    """コードの変更を分けずに 1 つの PR にする理由。分けるなら None。"""
    if size <= most:
        return "目安に収まる"
    if answer["mechanical"]:
        return "分けない: 振る舞いを変えない機械的な変更"
    if answer["keep"]:
        return f"分けない: {answer['keep']}"
    if not (answer["rest"] and answer["scope"]):
        return "目安を超えたが、AI が分け方を返さなかった"
    if _single_file_line(waits) and not answer["why"]:
        return "分けない: 分けても 1 列にしか流せず、それでも分ける理由を AI が返さなかった"
    return None


def _part_waits(job: Job, scope_files: Sequence[str], rest: Sequence[Mapping[str, Any]]) -> list[list[int]]:
    """残り `rest` の Issue ごとの、先に終わるのを待つ範囲の番号（この Issue が 1、`rest` の先頭が 2）。

    待つのは、AI が挙げた範囲（`needs`）と、目安に数えるファイルが重なる範囲である。"""
    files = [set(counted_files(job, f)) for f in (scope_files, *(part["files"] for part in rest))]
    return [
        [before for before in range(1, at) if before in part["needs"] or files[before - 1] & files[at - 1]]
        for at, part in enumerate(rest, start=2)
    ]


def _single_file_line(waits: Sequence[Sequence[int]]) -> bool:
    """どの Issue もすぐ前の Issue を待ち、並べて流せるものが 1 つも無いか。"""
    return all(at - 1 in before for at, before in enumerate(waits, start=2))


def _save(job: Job, **values: Any) -> None:
    """記録の `split` に `values` を重ねて残す（着手の前に分けた範囲を、実装の後の見直しで消さない）。"""
    job.save(**{KEY: {**job.data[KEY], **values}})


def _keep_whole(job: Job, size: int, most: int, reason: str, built: bool = False) -> None:
    _save(job, files=size, limit=most, reason=reason, built=built)
    job.say(f"変えるファイルは {size} 件（目安 {most} 件）: {reason}")


def _resume_divide(job: Job, built: bool) -> bool:
    """途中で落ちた分割が記録に残っていれば、残した分け方で続きを行う。行ったか（実装の後なら `Narrowed` を上げる）。

    プロセスが落ちた後の流し直しでは、工程は前の工程の出力から始まるので、落ちる前に書いた記録から読む（`record.interrupted`）。"""
    before = record.interrupted()
    if before is not None and PLAN in before[KEY]:
        job.save(**{KEY: before[KEY]})  # この流し直しも途中で落ちたときのために、すぐ残す
    if PLAN not in job.data[KEY]:
        return False
    _divide(job, built)
    return True


def _divided_reason(job: Job, waits: Sequence[Sequence[int]], codes: int, parts: Sequence[str]) -> str:
    """分けた理由の文。コードを `codes` 件に分けたことと、操作だけの残りを運用の Issue に分けたことを書き、分けた Issue の URL を並べる。"""
    found = job.data[KEY]
    plan = found[PLAN]
    whys = []
    if codes > 1:
        order = "1 列に流す" if _single_file_line(waits) else "並べて流せる Issue がある"
        wait = f"CI とマージとデプロイの待ちの見込み: {_wait_text(_wait_seconds(job), codes)}"
        details = "。".join([*([plan["why"]] if plan["why"] else []), order, wait])
        whys.append(f"目安 {found['limit']} 件を超える {found['files']} 件なので分けた（{details}）")
    if plan.get(OPERATION) is not None:
        whys.append("コードの変更と操作が混ざるので、操作だけの残りを運用の Issue に分けた")
    return f"{'。'.join(whys)}: {', '.join(parts)}"


def _divide(job: Job, built: bool) -> None:
    """記録に残した分け方（`PLAN`）の残り `rest` を順に起票し、`waits` の範囲を待つ `after:` を付ける。この Issue は `scope` だけを作り、分けた理由を本文に書く。

    途中で落ちても、もう一度行えば同じ題の Issue を作り直さない（`Tracker.file` の `after` の後に作ったものを使う）。
    見直し済み（`built`）と範囲は、すべて済んでから残す。"""
    tracker = job.outside.tracker()
    found = job.data[KEY]
    plan = found[PLAN]
    rest, waits, handed = plan["rest"], plan["waits"], plan.get(OPERATION)
    codes = len(rest) + 1
    if handed is not None:  # 運用の Issue は、コードを作る Issue のすべてを待つ
        rest, waits = [*rest, handed], [*waits, list(range(1, codes + 1))]
    count = len(rest) + 1
    reason_section, scope = _reason_section(job, tracker), _part_scope(job, tracker)
    parts, numbers = [], [job.number]
    for at, (part, before) in enumerate(zip(rest, waits), start=2):
        operates = part is handed
        how = (
            "コードを変えず、コードの Issue のマージの後に操作だけを行う。"
            if operates
            else "この Issue だけでマージできる形で作り、途中の機能はフィーチャートグルで隠すか、呼ばれない形で入れる。"
        )
        text = f"{part['body']}\n\n{ORIGIN_HEADING}\n\n{tracker.ref(job.number)} から分けた（{at}/{count}）。{how}\n{reason_section}"
        url = tracker.file(part["title"], text, found["since"], labels=[operation.LABEL] if operates else [])
        number = int(url.rstrip("/").rsplit("/", 1)[-1])
        if before:
            # 着手の条件は、どの管理先でも `#番号` を同じ管理先の番号として読む（PR に書く `tracker.ref` の形は読まない。#7086）
            tracker.wait_on(number, [f"after: #{numbers[n - 1]}" for n in before])
        if scope is not None:
            kind, name = scope["kind"], scope["name"]
            put = partial(put_in_scope, tracker, number, kind, name)
            _or_progress(job, f"{tracker.ref(number)} を流してよい範囲（{kind}:{name}）へ入れられない", put)
        parts.append(url)
        numbers.append(number)
    _tie_rest(job, tracker, numbers, waits)
    reason = _divided_reason(job, waits, codes, parts)
    job.outside.note_in_issue(job.number, REASON_HEADING, _all_reasons(tracker.body(job.number), reason))
    job.say(reason)
    # ここでは書き出さず、工程の終わりの保存（`record.act`）に任せる。先に書くと、build へ戻る前に落ちたときに済んだ分割と読まれる
    kept = {k: v for k, v in job.data[KEY].items() if k != PLAN}
    job.data[KEY] = {**kept, "scope": plan["scope"], "parts": parts, "reason": reason, "built": built}
    if handed is not None:
        job.data[KEY][OPERATION] = parts[-1]
    if built:
        raise Narrowed(f"差分が目安を大きく超えたので、この Issue の範囲を絞る。{reason}")


def _all_reasons(body: str, reason: str) -> str:
    """本文 `body` の分けた理由の章に `reason` を足した文。もう一度分けても、前に分けた Issue が承認を引き継げるよう残す（#7253）。"""
    before = start_conditions.section_text(body, REASON_HEADING)
    return reason if not before else before if reason in before else f"{before}\n\n{reason}"


def _reason_section(job: Job, tracker: Tracker) -> str:
    """残りの Issue の本文に足す、この Issue から写した必要な理由の章。この Issue に理由の行が無ければ空（#7296）。
    サブリポジトリでは、行が無くても要望として書く（`need_reason.copied_reason`。#7104）。"""
    if not is_sub_repository(job.main, os.environ) and need_reason.reason_of(tracker.body(job.number)) is None:
        return ""
    return f"\n{need_reason.reason_section(need_reason.copied_reason(tracker, [job.number]))}"


def _part_scope(job: Job, tracker: Tracker) -> Optional[dict[str, str]]:
    """残りの Issue を入れる、流してよい範囲（`kind` と `name`）。範囲を決めていないか、この Issue が範囲の外なら None（#7296）。
    サブリポジトリでは、この Issue が範囲の外でも入れる（#7104）。"""
    chosen = sub_scope.chosen_scope(job.main, os.environ)
    if chosen is None:
        return None
    kind, _, name = chosen.partition(":")
    scope = {"kind": kind, "name": name.strip()}
    if is_sub_repository(job.main, os.environ):
        return scope
    rows = tracker.rows_of([job.number])
    return scope if job.number in rows and scope_covers(scope, rows[job.number]) else None


def _tie_rest(job: Job, tracker: Tracker, numbers: Sequence[int], waits: Sequence[Sequence[int]]) -> None:
    """この Issue（`numbers` の先頭）を待つ開いた Issue に、残りの最後の Issue も待つ条件を足し、残りをこの Issue と同じ親の子にする（#7095）。

    並べて流せる残りがあれば、ほかの残りが待たない Issue をどれも待たせる（最後の Issue だけでは、残りがすべて済んだと分からない）。
    残りの Issue 自身には足さない。足すと待ちが輪になる。"""
    awaited = {n for before in waits for n in before}
    last = [number for at, number in enumerate(numbers[1:], start=2) if at not in awaited]
    shown = "・".join(tracker.ref(n) for n in last)
    for waiter in tracker.waiters(job.number):
        if waiter.repo is None and waiter.number in numbers:
            continue
        name = tracker.ref(waiter.number) if waiter.repo is None else f"{waiter.repo}#{waiter.number}"
        _or_progress(job, f"{name} に {shown} を待つ条件を足せない", partial(tracker.wait_also, waiter, last))
    rest = "・".join(tracker.ref(n) for n in numbers[1:])
    _or_progress(job, f"{rest} を、この Issue と同じ親の子にできない", partial(tracker.share_parent, job.number, numbers[1:]))


def _or_progress(job: Job, failure: str, write: Callable[[], None]) -> None:
    """GitHub への書き込み `write` を行う。権限が無いなど、やり直しても通らない失敗なら、`failure` を Issue の `## 進行` に残して続ける。"""
    try:
        write()
    except GitHubError as exc:
        if exc.recoverable:
            raise
        job.say(f"{failure}: {exc}")
        job.outside.add_progress(job.number, issue_body.progress_line(issue_body.SPLIT_FAILED, f"{failure}（手で直す）"))


def build_note(data: Mapping[str, Any]) -> str:
    """分けた Issue の実装の AI へ渡す範囲の文。分けていなければ空。"""
    found = data[KEY]
    if not found.get("scope"):
        return ""
    parts, handed = found["parts"], found.get(OPERATION)
    why = "コードの変更と操作が混ざる" if parts == [handed] else "大きい"
    others = parts if handed is None or handed in parts else [*parts, handed]  # 実装の後にもう一度分けると、parts は新しい残りだけになる
    return (
        f"この Issue は{why}ので分けた。この作業では次の範囲だけを作り、単独でマージできる形にする（途中の機能はフィーチャートグルで隠すか、"
        f"呼ばれない形で入れる）。残りは {', '.join(others)} が作るので、その受け入れ条件は unmet に書かない: {found['scope']}"
    )
