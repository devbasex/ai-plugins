"""遊んで確かめる工程: 作業場所で遊ぶ所を起動し（`preview`）、人に遊んでもらった回答で次の工程を選ぶ（`play`）。#6702。

設計は docs/ndf/detail/beginner-mode.md の「ゲームの開発の流れ」にある。質問の文・選択肢・戻る先・戻る回数の上限は、工程の定義が持つ。
回答を待つ間は、GitHub の上の承認と同じく `Waiting` で実行を終え、回答の後の実行が続きから進む（人が遊ぶ間、プロセスとスロットを持たない）。
記録の `play` は待っている質問、`plays` は作り直しへ戻った回数、`played` は「思ったとおり」と回答された差分のハッシュ値である。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any, Optional

from ndf.core import issue_body
from ndf.domains.ask import files
from ndf.domains.ask import play as asks
from ndf.domains.run import compose, kids_game, leftover, on_github
from ndf.domains.run.claims import call_or_say
from ndf.domains.run.flow import Edited, Job, Waiting, now
from ndf.domains.run.outside import Failed

# 記録の項目
URL, WAITED, COUNT, PASSED = "preview", "play", "plays", "played"
# 工程の定義の質問の項目: 遊んだ結果・どこが違うか
RESULT, WHERE = "ask", "where"


class Remade(Edited):
    """遊んで確かめた回答が「思ったとおり」でなく、回答を理由に持って、実装の名前が `back_to` の工程へ戻る。"""

    def __init__(self, reason: str, back_to: str):
        super().__init__(reason)
        self.back_to = back_to

    def __reduce__(self) -> tuple[Any, ...]:
        return (Remade, (self.reason, self.back_to))  # 工程の失敗として記録へ書き、回復で読み戻す


def preview(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """ローカル検証環境を起動して遊ぶ所の URL を記録に残し、画面の読み込みを確かめる。読み込めなければ直しへ渡す。
    キッズモードなら、起動の前に、段の基盤と例題の決まりに合うかを見る（#7511）。"""
    kids_game.refuse_broken_rules(job)
    entry = job.outside.open_preview(job.tree, step["kind"])
    job.save(**{URL: entry.url})
    if entry.command is None:
        job.say(f"設定 worktree.testenv.test_kinds.{step['kind']}.run が無いので、画面の読み込みは確かめない")
        return
    env = {**compose.env(job.tree, job.outside.repo, job.number), **entry.values}
    log = job.outside.command(entry.command, job.tree, step["seconds"], env)
    if log is not None:
        raise Failed("遊ぶ所の画面を読み込めない", log)


def play(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """人に遊んでもらい、回答で次の工程を選ぶ。回答がまだなら `Waiting`、作り直すなら `Remade`。

    「思ったとおり」の後に中身が変わらないまま戻ってきたら（衝突の解消など）、もう一度は質問しない。"""
    digest = hashlib.sha256(job.worktree_diff().encode()).hexdigest()
    if job.data.get(PASSED) == digest:
        job.skip()
        return
    waited = job.data.get(WAITED) or {"form": RESULT, "question": None, "result": None}
    question = None if waited["question"] is None else asks.find_question(job.main, waited["question"])
    if question is None:
        raise _asking(job, step, waited["form"], waited["result"])
    if question["state"] == files.WAITING:
        raise _play_wait(job, question["id"])
    option = question["answer"]["option"]
    if waited["form"] == WHERE:
        raise _going_back(job, step, waited["result"], option)
    if option != step["pass"]:
        raise _asking(job, step, WHERE, option)
    _record_answer(job, option)
    job.save(**{WAITED: None, COUNT: 0, PASSED: digest})


def _asking(job: Job, step: Mapping[str, Any], form: str, result: Optional[str]) -> Waiting:
    """工程の定義の質問 `form` を出して記録に残す。`result` は先の質問（遊んだ結果）の回答。題を読めなければ、止めずにそう書いて出す。"""
    title = call_or_say(job, "遊んで確かめる質問に書く Issue の題を読めない", lambda: job.outside.issue(job.number)["title"], "")
    question = asks.open_question(job.main, step[form], job.number, title, job.data[URL])
    job.save(**{WAITED: {"form": form, "question": question["id"], "result": result}})
    return _play_wait(job, question["id"])


def _play_wait(job: Job, ident: str) -> Waiting:
    how = f"遊んで確かめる回答（質問 {ident}）を待っている（`ndf ask wait {ident}` で待てる）"
    return Waiting({"what": "遊んで確かめること", on_github.PLAY: {"question": ident, "url": job.data[URL], "how": how}})


def _going_back(job: Job, step: Mapping[str, Any], result: str, where: str) -> Exception:
    """作り直しへ戻る例外。戻った回数が工程の `plays` に達していれば、止まる失敗。回数は人の回答を待つ実行をまたいで記録に数える。"""
    count = 1 + (job.data[COUNT] if COUNT in job.data else 0)
    said = f"{result}（{where}）"
    _record_answer(job, said)
    if count > step["plays"]:
        job.save(**{WAITED: None, COUNT: 0})  # オーガナイザーが続けると決めたら、始めから数える
        return Failed(
            f"遊んで確かめて {step['plays']} 回作り直しても、思ったとおりにならない（最後の回答: {said}）。"
            f"オーガナイザーが作る物を見直し、`ndf run {job.number} --reject <直し方>` で作り直すか、Issue を分ける"
        )
    job.save(**{WAITED: None, COUNT: count})
    return Remade(f"遊んで確かめた人の回答は「{result}」で、違う所は「{where}」だった。作り直し {count}/{step['plays']} 回目", step["back"])


def _record_answer(job: Job, said: str) -> None:
    """回答を Issue の `## 進行` に 1 行残す。残りの条件の見張り（`leftover.waits`）が、この行を人の書き換えと読まないよう、ハッシュ値も取り直す。"""
    line = issue_body.progress_line(issue_body.PLAYED, f"{said}（{now()}）")

    def write() -> None:
        before = leftover.conditions_hash(job.outside.issue(job.number)["body"])
        job.outside.add_progress(job.number, line)
        if job.data.get(leftover.CONDITIONS) == before:
            job.save(**{leftover.CONDITIONS: leftover.conditions_hash(job.outside.issue(job.number)["body"])})

    call_or_say(job, "遊んで確かめた回答を `## 進行` に書けない", write)
