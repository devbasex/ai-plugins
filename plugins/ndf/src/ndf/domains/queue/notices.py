"""`ndf queue` が人へ知らせるもの（質問・承認待ち・同じ失敗の繰り返し・中断の完了）を計画から選び、1 回だけ知らせる（#5896）。

人に問うもの（判断の `asks`・バージョンを出すかの `release_ask`。待ち通知）・同じ失敗の繰り返し（`repeated`）・中断の完了は、状態に出すのに加えて
既存の知らせの口（`ndf notify` の Slack）で知らせる（#5896）。知らせたものは計画の `notified` にキーで残し、回答が来て消えるまで
同じ知らせを繰り返さない。知らせの口が設定されていなければ、状態に出すだけで計画は止めない。知らせるものは計画の事象にも足す（`events`）。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any

from ndf.domains.queue.events import note_notice
from ndf.domains.queue.port import World
from ndf.domains.queue.shape import APPROVALS, RELEASE_ASK, REPEATED, slots_used


def _notices(state: Mapping[str, Any], pause: Any) -> list[tuple[str, str, str, str, str]]:
    """今の計画で人へ知らせるもの（キー・リポジトリ・知らせの種類・Issue の番号などの名前・本文）。キーは回答が来て消えるまで変わらない。"""
    out: list[tuple[str, str, str, str, str]] = []
    for main, entry in state["repos"].items():
        out += [
            (
                f"{main}|ask|{a['issue']}",
                main,
                "question",
                f"#{a['issue']}",
                f"#{a['issue']}: {a['question']}（ndf queue --ask で回答する）",
            )
            for a in entry["asks"]
        ]
        out += [
            (f"{main}|approval|{a['issue']}", main, "approval", f"#{a['issue']}", f"#{a['issue']}: {a['question']}")
            for a in entry[APPROVALS]
        ]
        if (ask := entry.get(RELEASE_ASK)) is not None:
            out.append((f"{main}|release|{ask['level']}", main, "approval", ask["level"], ask["question"]))
        for r in entry[REPEATED]:
            numbers = " ".join(f"#{n}" for n in r["issues"])
            out.append(
                (
                    f"{main}|repeated|{r['kind']}",
                    main,
                    "failure",
                    f"#{r['cause']}",
                    f"同じ失敗（{r['kind']}）で {numbers} を流すのをやめた。原因の Issue #{r['cause']}",
                )
            )
    if pause is not None and state["repos"] and slots_used(state) == 0:
        first = next(iter(state["repos"]))
        out.append(("paused", first, "done", "queue", "中断が済んだ。流している ndf run はすべて止まった。ndf queue --resume で続ける"))
    return out


def notify_people(world: World, state: dict[str, Any], pause: Any) -> None:
    """まだ知らせていないものだけを知らせ、`notified` を今の知らせのキーに置き換える（消えたキーは次に出たらまた知らせる）。

    知らせの口が無い・送れないときも知らせ済みとして扱い、計画は止めない（状態には `ndf queue --status` で出ている）。"""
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
    state["notified"] = [key for key, *_rest in current]
