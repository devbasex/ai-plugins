"""`ndf supervisor` が人へ知らせるもの（質問・承認待ち・版上げの失敗・同じ失敗の繰り返し・中断の完了）を計画から選び、1 回だけ知らせる（#5896）。

A/B テストで途中でやめた群（`ab_stops`。#6567）も、同じ失敗の種類（`failure`）で知らせる。
人に問うもの（判断の `asks`・バージョンを出すかの `release_ask`・版上げの PR の承認 `release_run`・回答と違うバージョン種別で出たバージョン `release_mismatch`。待ち通知）・版上げの失敗・同じ失敗の繰り返し（`repeated`）・中断の完了・本文の着手の条件に残る人の作業（#6154。人に問うものと分けた種類 `human_work` で知らせる。#6423）は、状態に出すのに加えて
既存の知らせの口（`ndf notify` の Slack）で知らせる（#5896）。知らせたものは計画の `notified` にキーで残し、回答が来て消えるまで
同じ知らせを繰り返さない。知らせの口が設定されていなければ、状態に出すだけで計画は止めない。知らせるものは計画の事象にも足す（`events`）。
確かめの環境の手段に要る環境変数が足りないこと（`verify.missing_env`。#6665）も、人の作業として環境ごとに 1 回だけ知らせる（名前だけで値は出さない）。
確かめのサイクルの AI 呼び出しを、同じ材料での失敗が続いてやめたこと（`verify_retry`。#7491）も、同じ失敗の種類で 1 回だけ知らせる。
抽出条件の無い Redmine のリポジトリへの走査の案内（#7179）と、人が外部サービスの対象から外した依存の種類（`dependency_patrol`。#7705）も、人の作業として 1 回だけ知らせる。
受け持つ Issue を前のバージョンの計画が使っていること（`old_plans`。#7902）も、更新を促す人の作業として 1 回だけ知らせる。
決めること（`decide:`）はレフェリーが決め、決められないものはオーガナイザーへ上げるので、人へ直に知らせない（`referee`。#6488）。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ndf.core import tracker
from ndf.domains.queue import (
    ask_target,
    dependency_patrol,
    earlier_asks,
    owned,
    proposals,
    setting_patrol,
    start_waits,
    ticket_target,
    verify_cycle,
    verify_plan,
    verify_retry,
)
from ndf.domains.queue.answers import HELD
from ndf.domains.queue.events import HUMAN_WORK, note_notice
from ndf.domains.queue.shape import (
    AB_STOPS,
    APPROVALS,
    FAILED,
    OLD_PLANS,
    RELEASE_ASK,
    RELEASE_MISMATCH,
    RELEASE_RUN,
    RELEASE_STOP,
    REPEATED,
    WAITING,
    WAITS,
    issue_name,
    may_ask,
    open_asks,
    release_state,
    in_flight,
)

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def _approval_prefix(main: str) -> str:
    """リポジトリ `main` の版上げの承認待ちの、知らせのキーの前に付く語。"""
    return f"{main}|release_approval|"


def _release_notices(main: str, entry: Mapping[str, Any]) -> list[tuple[str, str, str, str, str]]:
    """バージョンを出すかの質問・バージョン種別の食い違い・版上げの承認待ちか失敗の知らせ（形は `_notices` と同じ）。"""
    out: list[tuple[str, str, str, str, str]] = []
    if (ask := entry.get(RELEASE_ASK)) is not None:  # 取り下げた後のもう一度の質問も知らせるよう、キーに前のバージョンを入れる（#6874）
        out.append((f"{main}|release|{ask['level']}|{ask.get('since')}", main, "approval", ask["level"], ask["question"]))
    if (gap := entry.get(RELEASE_MISMATCH)) is not None:
        out.append((f"{main}|release-mismatch|{gap['version']}", main, "question", gap["version"], gap["text"]))
    if release_state(entry) == WAITING and not entry[RELEASE_RUN].get(HELD):
        run = entry[RELEASE_RUN]  # 承認の後に先頭が変わってもう一度質問するときも知らせるよう、キーに先頭を入れる
        key = f"{_approval_prefix(main)}{run['approval']['pr']}|{run['approval']['head']}"
        out.append((key, main, "approval", run["level"], run["reason"]))
    if release_state(entry) == FAILED:
        run = entry[RELEASE_RUN]
        text = f"{run['level']} の版上げ（ndf run --release）が失敗した: {run['reason']}"
        out.append((f"{main}|release_failed|{run['reason']}", main, "release_failed", run["level"], text))
    return out


def _verify_notices(main: str, got: Mapping[str, Any]) -> list[tuple[str, str, str, str, str]]:
    """確かめのサイクル `got` の、足りない環境変数と、やめた AI 呼び出しの知らせ（形は `_notices` と同じ）。"""
    out: list[tuple[str, str, str, str, str]] = []
    for env, names in got["missing_env"].items():  # 足りない変数が変われば、もう一度知らせる
        text = f"確かめの環境 {env} の行を待たせている: {verify_plan.missing_env_reason(names)}。変数を渡せば次の確かめで流す"
        out.append((f"{main}|needs_env|{env}|{','.join(names)}", main, HUMAN_WORK, env, text))
    for kind, material, text in verify_retry.stopped_texts(got):  # 変わった材料でまたやめれば、もう一度知らせる
        out.append((f"{main}|verify-ai|{kind}|{material}", main, "failure", kind, text))
    return out


def _question_notices(main: str, entry: Mapping[str, Any]) -> list[tuple[str, str, str, str, str]]:
    """Issue ごとの質問と承認待ちの知らせ（形は `_notices` と同じ）。"""
    out: list[tuple[str, str, str, str, str]] = []
    for key, kind, rows, target, how in (  # 対象が替われば、もう一度知らせる（#8059）
        ("ask", "question", open_asks(entry), ask_target.ask_key, earlier_asks.how_to_answer),
        # まだ問わない承認は知らせない（#6399）
        (
            "approval",
            "approval",
            [a for a in entry[APPROVALS] if not a.get(HELD) and may_ask(entry, a["issue"])],
            ask_target.approval_key,
            lambda _ask, _name: "",
        ),
    ):
        out += [
            (f"{main}|{key}|{target(a)}", main, kind, f"#{a['issue']}", f"{name}: {a['question']}{how(a, name)}")
            for a in rows
            for name in [issue_name(entry, a["issue"])]
        ]
    return out


def _stopped_notices(main: str, entry: Mapping[str, Any]) -> list[tuple[str, str, str, str, str]]:
    """同じ失敗の繰り返しで流すのをやめた Issue と、途中でやめた A/B テストの群の知らせ（形は `_notices` と同じ）。"""
    out: list[tuple[str, str, str, str, str]] = []
    for r in entry[REPEATED]:  # 後から Issue が加われば、もう一度知らせる（#6292）
        numbers = " ".join(f"#{n}" for n in r["issues"])  # 知らせのキー。管理先によらず `#番号` にする
        text = f"同じ失敗（{r['kind']}）で {' '.join(issue_name(entry, n) for n in r['issues'])} を流すのをやめた"
        out.append((f"{main}|repeated|{r['kind']}|{numbers}", main, "failure", f"#{r['issues'][0]}", text))
    for s in entry[AB_STOPS] if AB_STOPS in entry else []:  # 前の形の計画には項目が無い
        text = f"A/B テストの群 {s['arm']} をやめ、残りを fresh に割り当てる: {s['reason']}"
        out.append((f"{main}|ab|{s['arm']}", main, "failure", s["arm"], text))
    return out


def _repo_notices(main: str, entry: Mapping[str, Any]) -> list[tuple[str, str, str, str, str]]:
    """リポジトリ `main` の計画 `entry` で人へ知らせるもの（形は `_notices` と同じ）。"""
    out = _question_notices(main, entry) + _release_notices(main, entry)
    for w in (
        w for w in entry[WAITS] if start_waits.human_work_of(w) and may_ask(entry, w["issue"])
    ):  # 人の作業が変われば、もう一度知らせる
        what = start_waits.human_work_text(w)
        text = f"{issue_name(entry, w['issue'])} の人の作業待ち: {what}"
        out.append((f"{main}|human|{w['issue']}|{what}", main, HUMAN_WORK, f"#{w['issue']}", text))
    for old in entry[OLD_PLANS] if OLD_PLANS in entry else ():  # 受け持つ間は行が残るので、Issue ごとに 1 回だけ知らせる（#7902）
        out.append((f"{main}|old-plan|{old['issue']}", main, HUMAN_WORK, f"#{old['issue']}", old["text"]))
    out += _verify_notices(main, verify_cycle.verify_of(entry))
    if (hint := ticket_target.scan_hint(main)) is not None:  # 条件が書かれるまでキーが残るので、1 回だけ知らせる（#7179）
        out.append((f"{main}|ticket-scan", main, HUMAN_WORK, tracker.FILTER_KEY, hint))
    out += [(key, main, HUMAN_WORK, kind, text) for key, kind, text in dependency_patrol.left_out_notices(main, entry)]
    out += [(key, main, "question", name, text) for key, name, text in setting_patrol.settings_notices(main, entry)]
    out += [(key, main, "question", name, text) for key, name, text in proposals.proposal_notices(main, entry)]
    return out + _stopped_notices(main, entry)


def _notices(state: Mapping[str, Any], pause: Any) -> list[tuple[str, str, str, str, str]]:
    """今の計画で人へ知らせるもの（キー・リポジトリ・知らせの種類・Issue の番号などの名前・本文）。キーは回答が来て消えるまで変わらない。"""
    out: list[tuple[str, str, str, str, str]] = []
    for main, entry in state["repos"].items():
        out += _repo_notices(main, entry)
    if pause is not None and state["repos"] and in_flight(state) == 0:
        first = next(iter(state["repos"]))
        out.append(
            ("paused", first, "done", "queue", "中断が済んだ。流している ndf run はすべて止まった。ndf supervisor --resume で続ける")
        )
    return out


def notify_people(world: World, state: dict[str, Any], pause: Any) -> None:
    """まだ知らせていないものだけを知らせ、`notified` を今の知らせのキーに置き換える（消えたキーは次に出たらまた知らせる）。版上げの承認は
    消えても残し、同じ PR の同じ先頭を 2 回知らせない（`_kept_approvals`。#7772）。

    知らせの口が無い・送れないときも知らせ済みとして扱い、計画は止めない（状態には `ndf supervisor --status` で出ている）。"""
    for main, entry in state["repos"].items():  # 質問・承認の依頼・人の作業は、出す直前に受け持てた Issue の分だけ知らせる（#7902）
        owned.take_asked(world, main, entry, owned.keep_previous)
    done = set(state["notified"])
    current = _notices(state, pause)
    for key, main, kind, name, text in current:
        if key in done:
            continue
        note_notice(state, main, kind, name, text)
        try:
            world.notify(main, kind, text)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 知らせの失敗で計画を止めない
            print(f"知らせを送れない（{kind}）: {exc}", file=sys.stderr, flush=True)
    keys = [key for key, *_rest in current]
    state["notified"] = [*keys, *_kept_approvals(state, keys)]


def _kept_approvals(state: Mapping[str, Any], keys: Sequence[str]) -> list[str]:
    """計画から消えた版上げの承認待ちのうち、知らせ済みとして残すキー。リポジトリごとに最後の 1 件で、別の承認待ちを知らせたら捨てる。
    人が「まだ出さない」と回答したら捨てる（出すと決め直した後の質問は、同じ先頭でも新しい質問である。#6110）。"""
    out: list[str] = []
    for main, entry in state["repos"].items():
        mark = _approval_prefix(main)
        if entry[RELEASE_STOP] is None and not any(key.startswith(mark) for key in keys):
            out += [key for key in state["notified"] if key.startswith(mark)]
    return out
