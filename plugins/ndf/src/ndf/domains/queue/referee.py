"""レフェリー（`ndf supervisor` のスクリプトと判断の AI）が、ワーカーの上げたものを捌き、人へ直に流さない（#6488）。

設計は「3 つの役と判断のはしご」（`docs/ndf/fragments/detail/roles/`）にある。判断の AI は、プロジェクトの指針（`.ndf/policy.md`）と
MVV を基準に決まった選択肢から選んで返し、このモジュールが回答を Issue と計画へ写す。基準と手順の文書は Skill `backlog-refinement` の
`references/referee.md` が持つ。

| 回答の項目 | 捌き方 |
| --- | --- |
| `decide`（条件待ちの `decide:` の行） | 人だけが回答する行（設計の承認など）は判断を待たずに上げ、回答を写さない（#6640）。決めたら行にチェックを付け、決めたことと理由を本文の `## 進行` に 1 行で残す。決まらなければオーガナイザーへ 1 件上げる。当たる行が 1 つに決まらない回答は反映せず、その Issue に残る行をオーガナイザーへ上げる（#6560） |
| `to_check`（条件待ちの `human:` の行） | 設定の `verify.environments` にある環境で確かめられるなら、行を `check: <環境>:` に書き換える |
| `stuck`（止まった Issue） | 種類ごとに 流し直す・分ける・起票する・閉じる。同じ止まりを `TRIES` 回捌いても直らなければ、回答によらず、捌かずにオーガナイザーへ上げる（#7331） |
| `stocktake`（棚卸しの人の判断待ち。#6505） | 前倒し・後ろ倒し・反映しないと決めたら、決めたことと理由を本文の `## 進行` に 1 行で残し、反映するなら番号を次の棚卸しへ渡す。やらない（閉じる）と決めたら人に問う。決まらなければ、前倒し・後ろ倒しは人へ質問にし、反映の種類が決まらない「そのほか」はオーガナイザーへ 1 件上げる（人の承認にしない） |

回答の `condition` は、行の頭の種類（`decide: `・`human: `）の有無と空白の揺れを問わずに条件待ちの行と比べる（#6560）。
オーガナイザーへ上げたもの（計画の `escalated`）は、`ndf supervisor --status` の項目 `escalated` と `--wait` の事象で会話へ届く。
決まらなかった `decide:` の行は、オーガナイザーが回答できるよう `ndf ask` の質問にもする（`observe.ask_decisions`）。
上げた止まりは、人の要望が `#番号` で挙げて流し直すと頼むまで流さない。頼まれたら上げた記録と数えた回数を消して数え直す。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ndf.domains.queue import events, filed, release_fixes, start_waits
from ndf.domains.queue.decisions import CONDITION, Key, decided_line, is_gate, reaches_person
from ndf.domains.queue.failures import forget_issue, same_failure_key
from ndf.domains.queue.settle_release import collect_failure, named_issues
from ndf.domains.queue.shape import (
    CUT_OFF,
    ESCALATED,
    HANDING_OVER,
    REFEREE_TRIES,
    STOCKTAKE_PENDING,
    STUCK_KIND,
    WAITS,
    escalated_rows,
    escalated_stops,
    held_here,
    issue_name,
    repeated_issues,
)
from ndf.domains.queue.stocktake_asks import EARLIER, LATER, OTHER, PENDING, WONT_DO
from ndf.domains.run.start_conditions import DECIDE, HUMAN

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 同じ止まり（同じ Issue・同じ工程・同じ理由）をレフェリーが捌いてよい回数。超えたらオーガナイザーへ上げる
TRIES = 2
# 止まりの捌き方: 流し直す・分ける・起票する・閉じる
RETRY, SPLIT, FILE, CLOSE = "retry", "split", "file", "close"
# オーガナイザーへ上げたものの種類: 決められなかった `decide:` の行・直らなかった止まり・反映の種類が決まらない棚卸しの判断待ち
DECIDE_KIND, STOCKTAKE_KIND = "decide", events.STOCKTAKE
# オーガナイザーへ上げたものの種類: 閉じた Issue の作業場所を、未保存の変更があるので消せない（確かめて消すリクエスト。#6751）
WORKTREE_KIND = "closed_worktree"
# オーガナイザーへ上げたものの種類: 対になる Issue の待ちが輪になるので、互いを待たせずに流す（#7229）
LOOP_KIND = "pair_loop"
# 棚卸しの判断待ちに、レフェリーが反映しないと決めたときの回答
SKIP = "反映しない"
# 接続できない止まりを、捌かずにオーガナイザーへ上げる理由（#7642）
CUT_REASON = "接続できない失敗が、接続が戻った後に続きを起動しても続いた"
# 人だけが回答する `decide:` の行（設計の承認など）を、判断の AI を待たずにオーガナイザーへ上げるときの理由（#6640）
GATE_REASON = "人だけが回答する承認なので、レフェリーは決めずに人へ聞く"
# 先に人へ出した承認の質問を引き継ぐ質問の、上げた理由に足す文。捌く側が 2 つを重なりとみて、どちらかを取り下げないためである（#7639）
HANDOVER = "先に出した質問「{question}」は、この質問に置き換えた。回答はこの質問で受け、先の質問はこの質問が人へ出ると消える"


# 判断の回答のうち、レフェリーとして捌いたものの項目（モジュールの docstring の表）
SETTLED = ("decide", "to_check", STUCK_KIND, events.STOCKTAKE)


def settles(answer: Mapping[str, Any]) -> bool:
    """判断の回答に、レフェリーとして捌いたものがあるか（計画の履歴の種類を分ける。#7275）。"""
    return any(answer_rows(answer, key) for key in SETTLED)


def answer_rows(answer: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    """回答の項目 `key` の並び。前のバージョンの判断の回答は持たないので空。"""
    return list(answer[key]) if key in answer else []


def escalate(entry: dict[str, Any], kind: str, number: int, what: str, reason: str) -> None:
    """オーガナイザーへ 1 件上げる。同じ Issue・種類・中身のものは重ねない（理由だけ今のものにする）。"""
    kept = [e for e in entry[ESCALATED] if (e["issue"], e["kind"], e["what"]) != (number, kind, what)]
    entry[ESCALATED] = [*kept, {"issue": number, "kind": kind, "what": what, "reason": reason}]


def escalated_decisions(entry: Mapping[str, Any]) -> set[tuple[int, str]]:
    """オーガナイザーへ上げた `decide:` の行（Issue の番号・行の文）。"""
    return {(e["issue"], e["what"]) for e in escalated_rows(entry) if e["kind"] == DECIDE_KIND}


def decision_reasons(entry: Mapping[str, Any]) -> dict[tuple[int, str], str]:
    """オーガナイザーへ上げた `decide:` の行（Issue の番号・行の文）→ 上げた理由（#6563）。"""
    return {(e["issue"], e["what"]): e["reason"] for e in escalated_rows(entry) if e["kind"] == DECIDE_KIND}


def prune_decisions(entry: dict[str, Any]) -> None:
    """上げた `decide:` の行のうち、もう条件待ちに無い（決まった・Issue が流れた）ものの記録を消す。"""
    lines = _open_lines(entry, start_waits.decisions_of)
    entry[ESCALATED] = [e for e in escalated_rows(entry) if e["kind"] != DECIDE_KIND or (e["issue"], e["what"]) in lines]


def escalate_gates(entry: dict[str, Any], covered: Collection[Key]) -> None:
    """条件待ちの `decide:` の行のうち人だけが回答するもの（`decisions.is_gate`）を、判断の AI を待たずにオーガナイザーへ上げる（#6640）。
    上げた行は同じ周で質問になる。既に上げた行は重ねない。先の質問への回答で決まる行 `covered`（`earlier_asks`）は上げない（#7730）。"""
    up = escalated_decisions(entry)
    for number, text in sorted(open_gates(entry) - up - set(covered)):
        earlier = [f"。{HANDOVER.format(question=a['question'])}" for a in entry["asks"] if asks_approval(a, number)]
        escalate(entry, DECIDE_KIND, number, text, "".join([GATE_REASON, *earlier]))


def hand_over_asks(entry: dict[str, Any], done: Mapping[Key, Mapping[str, Any]]) -> None:
    """判断の AI が人へ出した承認の質問（計画の `asks`）を、同じ Issue の人だけが回答する `decide:` の行の質問（`done`）へ引き継ぐ（#7639）。
    先の質問は、行の質問が人へ出るまで残し、出たか行が決まったら消す。先の質問への回答で
    行が決まるもの（`earlier_asks`）は、行の質問が出ないので、行が決まるまで残る。"""
    gates = open_gates(entry)
    kept = []
    for ask in entry["asks"]:
        keys = [key for key in gates if asks_approval(ask, key[0])]
        if any(not reaches_person(done, key) for key in keys):
            kept.append({**ask, HANDING_OVER: True})
        elif not keys and not ask.get(HANDING_OVER):
            kept.append(ask)
    entry["asks"] = kept


def asks_approval(ask: Mapping[str, Any], number: int) -> bool:
    """人に問う質問 `ask` が、Issue `number` の承認を問うものか。"""
    return bool(ask["issue"] == number and ask["why"] == "approval")


def open_gates(entry: Mapping[str, Any]) -> set[tuple[int, str]]:
    """人だけが回答する、決まっていない `decide:` の行（Issue の番号・行の文）。"""
    return {(number, text) for number, text in _open_lines(entry, start_waits.decisions_of) if is_gate(text)}


def _open_lines(entry: Mapping[str, Any], read: Callable[[Mapping[str, Any]], list[dict[str, Any]]]) -> set[tuple[int, str]]:
    return {(w["issue"], c["text"]) for w in entry[WAITS] for c in read(w)}


def _without_kind(text: str) -> str:
    """行の文から、頭の種類（`decide: `・`human: `）と空白の揺れを除いたもの。行と回答の `condition` を同じ 1 つの読み方で比べる（#6560）。"""
    text = " ".join(text.split())
    head = next((h for h in (f"{DECIDE}:", f"{HUMAN}:") if text.startswith(h)), "")
    return text[len(head) :].strip()


def _lines_hit(lines: set[tuple[int, str]], number: int, condition: str) -> list[str]:
    """回答の `condition` が当たる、Issue `number` の条件待ちの行の文。頭の種類の有無と空白の揺れは問わない（#6560）。"""
    return sorted(text for n, text in lines if n == number and _without_kind(text) == _without_kind(condition))


def _unmatched(name: str, condition: str, found: Sequence[str], what: str) -> str:
    """当たる行が 1 つに決まらない回答の理由。`name` は Issue の番号（`shape.issue_name` の形）。"""
    if found:
        return f"{name} の「{condition}」は条件待ちの {what} の行の {len(found)} つに当たり 1 つに決まらないので"
    return f"{name} の「{condition}」は条件待ちの決まっていない {what} の行に無いので"


def _escalate_unsettled(
    entry: dict[str, Any], lines: set[tuple[int, str]], missed: Mapping[int, str], settled: set[tuple[int, str]]
) -> None:
    """反映できなかった `decide` の回答の Issue に残る行を、オーガナイザーへ上げる（#6560）。上げた行は次の周で質問になり、
    同じ回答の揺れで判断を回し直し続けない。この回答で決めた・上げた行と、既に上げた行は重ねない。"""
    up = escalated_decisions(entry)
    for number, text in sorted(lines - settled - up):
        if number in missed:
            escalate(entry, DECIDE_KIND, number, text, f"レフェリーの回答（「{missed[number]}」）が行に 1 つに当たらず、決められなかった")


def settle_decisions(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], errors: list[str]) -> None:
    """回答の `decide` を写す。人だけが回答する行（`escalate_gates` が上げる）への回答は写さない。決めた行は Issue に残し、決まらない行はオーガナイザーへ上げる。当たる行が 1 つに決まらない回答は
    反映せずに理由を `errors` へ足し、その Issue に残る `decide:` の行をオーガナイザーへ上げる（#6560）。"""
    wanted = [item for item in answer_rows(answer, "decide") if not is_gate(item[CONDITION])]  # 人だけが回答する行は決めない（#6640）
    lines = _open_lines(entry, start_waits.decisions_of) if wanted else set()
    missed: dict[int, str] = {}
    settled: set[tuple[int, str]] = set()
    for item in wanted:
        number, condition = item["issue"], item[CONDITION]
        found = _lines_hit(lines, number, condition)
        if len(found) != 1:
            errors.append(f"{_unmatched(issue_name(entry, number), condition, found, 'decide:')}、決めない")
            missed.setdefault(number, condition)
            continue
        line = found[0]
        settled.add((number, line))
        if item["choice"] is None:
            escalate(entry, DECIDE_KIND, number, line, item["reason"])
            continue
        with collect_failure(errors, f"{issue_name(entry, number)} の「{condition}」に決めたことを残せない"):
            world.referee_decide(main, number, line, item["choice"], item["reason"])
            entry[ESCALATED] = [e for e in entry[ESCALATED] if (e["issue"], e["kind"], e["what"]) != (number, DECIDE_KIND, line)]
    _escalate_unsettled(entry, lines, missed, settled)


def settle_checks(world: World, main: str, entry: Mapping[str, Any], answer: Mapping[str, Any], errors: list[str]) -> None:
    """回答の `to_check` を写す。設定の `verify.environments` に無い環境と、当たる `human:` の行が条件待ちに 1 つに決まらない回答は書き換えない。"""
    wanted = answer_rows(answer, "to_check")
    if not wanted:
        return
    lines = _open_lines(entry, start_waits.human_work_of)
    names: set[str] = set()
    with collect_failure(errors, "設定の verify.environments を読めないので、human: の行を check: に直さない"):
        names = set(world.verify_settings(main)[1])
    for item in wanted:
        number, condition, environment = item["issue"], item[CONDITION], item["environment"]
        found = _lines_hit(lines, number, condition)
        if environment not in names:
            errors.append(
                f"{issue_name(entry, number)} の「{condition}」は、環境 {environment} が設定の verify.environments に無いので check: に直さない"
            )
        elif len(found) != 1:
            errors.append(f"{_unmatched(issue_name(entry, number), condition, found, 'human:')}、check: に直さない")
        else:
            with collect_failure(errors, f"{issue_name(entry, number)} の「{condition}」を check: に直せない"):
                world.referee_check(main, number, found[0], environment)


def stop_key(row: Mapping[str, Any]) -> str:
    """止まりを見分けるキー（同じ Issue・同じ工程・実行ごとに変わる値を除いて同じ理由）。"""
    return f"{row['issue']}|{same_failure_key(row.get('step'), row.get('reason'))}"


def _retry_stuck(world: World, main: str, entry: dict[str, Any], item: Mapping[str, Any], answer: dict[str, Any]) -> None:
    if item["issue"] not in answer["queue"]:  # 判断がキューに入れていれば、その順のまま流す
        answer["queue"] = [item["issue"], *answer["queue"]]
    if item.get("note"):
        answer["append"] = [*answer["append"], {"issue": item["issue"], "text": item["note"]}]


def _split_stuck(world: World, main: str, entry: dict[str, Any], item: Mapping[str, Any], answer: dict[str, Any]) -> None:
    if not item.get("issues"):
        raise ValueError("分けた Issue が回答に無い")
    made = [world.umbrella(main, part["title"], part["body"]) for part in item["issues"]]
    filed.put_derived(world, main, entry, made, item["issue"])
    release_fixes.move_fixes(entry, [item["issue"]], made)
    parts = " ".join(issue_name(entry, n) for n in made)
    answer["close"] = [
        *answer["close"],
        {"issue": item["issue"], "why": "wont_do", "evidence": f"範囲が大きいので {parts} に分けた: {item['reason']}"},
    ]


def _file_stuck(world: World, main: str, entry: dict[str, Any], item: Mapping[str, Any], answer: dict[str, Any]) -> None:
    if not item.get("issues"):
        raise ValueError("起票する Issue が回答に無い")
    made = world.umbrella(main, item["issues"][0]["title"], item["issues"][0]["body"])
    filed.put_derived(world, main, entry, [made], item["issue"])
    world.block(main, item["issue"], made)  # 起票した直しが閉じたら、判断を待たずに流し直す（`unblock`）
    entry["blocked"] = sorted({*entry["blocked"], item["issue"]})


def _close_stuck(world: World, main: str, entry: dict[str, Any], item: Mapping[str, Any], answer: dict[str, Any]) -> None:
    answer["close"] = [*answer["close"], {"issue": item["issue"], "why": item.get("why") or "wont_do", "evidence": item["reason"]}]


# 止まりの捌き方 → 処理（起票・分けた Issue の作成・依存はここで行い、流す・閉じる・追記は回答の項目にして判断と同じ口で行う）
_ACTIONS: dict[str, Callable[[World, str, dict[str, Any], Mapping[str, Any], dict[str, Any]], None]] = {
    RETRY: _retry_stuck,
    SPLIT: _split_stuck,
    FILE: _file_stuck,
    CLOSE: _close_stuck,
}


def _release_named(entry: dict[str, Any], named: set[int]) -> None:
    """人の要望が `#番号` で挙げた Issue の、上げた止まりと数えた回数を消す（数え直す）。"""
    entry[ESCALATED] = [e for e in entry[ESCALATED] if not (e["kind"] == STUCK_KIND and e["issue"] in named)]
    entry[REFEREE_TRIES] = {k: v for k, v in entry[REFEREE_TRIES].items() if int(k.split("|", 1)[0]) not in named}


def _stuck_items(answer: Mapping[str, Any], stuck: Mapping[int, Any]) -> dict[int, Mapping[str, Any]]:
    """回答の `stuck` の捌き。キューへ入れただけの止まった Issue も流し直しとして足す。"""
    items = {i["issue"]: i for i in answer_rows(answer, "stuck")}
    items.update({n: {"issue": n, "action": RETRY, "reason": "キューに入れた"} for n in answer["queue"] if n in stuck and n not in items})
    return items


def _tries_of(entry: Mapping[str, Any], row: Mapping[str, Any]) -> int:
    """止まり `row` をレフェリーが捌いた回数。"""
    key = stop_key(row)
    return entry[REFEREE_TRIES][key] if key in entry[REFEREE_TRIES] else 0


def _escalate_tried(entry: dict[str, Any]) -> None:
    """`TRIES` 回捌いても直らない止まりを、回答に捌きがあるかによらずオーガナイザーへ上げ、失敗の数から外す（#7331）。
    接続できずに止まり、続きを起動しても直らなかったものは、捌いて直る失敗でないので、捌かず回数にも数えずに上げる（#7642）。
    複数の Issue にまたがる同じ失敗として流すのをやめた Issue は、人へ知らせてあるので重ねて上げない。"""
    shared = repeated_issues(entry)
    for row in entry["stuck"]:
        number, tries = row["issue"], _tries_of(entry, row)
        cut = row["state"] == CUT_OFF if "state" in row else False
        if (tries < TRIES and not cut) or number in shared:
            continue
        reason = CUT_REASON if cut else f"レフェリーが {tries} 回捌いても同じ止まりが直らなかった"
        escalate(entry, STUCK_KIND, number, f"{row.get('step')}: {row.get('reason')}", reason)
        forget_issue(entry, number)


def settle_stuck(
    world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]
) -> dict[str, Any]:
    """回答の `stuck` で止まった Issue を捌き、流す・閉じる・追記を足した回答を返す。起票した直しは、止まった Issue の blocked by に足す。

    キューへ入れただけの止まった Issue も流し直しとして数える。同じ止まりを `TRIES` 回捌いた後にまた止まれば、回答に無くても、捌かずにオーガナイザーへ上げ、
    止まりから外して流さない。止まった Issue を人に問う回答（`ask`）は問わない。"""
    out = {**answer, **{k: list(answer[k]) for k in ("queue", "close", "append", "ask")}}
    entry.setdefault(ESCALATED, [])  # 前の形の計画の途中の周には項目が無い
    entry.setdefault(REFEREE_TRIES, {})
    named = named_issues(wishes)
    _release_named(entry, named)
    held = {*held_here(entry)}
    entry[REFEREE_TRIES] = {k: v for k, v in entry[REFEREE_TRIES].items() if int(k.split("|", 1)[0]) in held}
    stuck = {s["issue"]: s for s in entry["stuck"]}
    asked = [a["issue"] for a in out["ask"] if a["issue"] in stuck]
    errors += [f"{issue_name(entry, n)} は止まった Issue なので人に問わず、レフェリーが捌く" for n in dict.fromkeys(asked)]
    out["ask"] = [a for a in out["ask"] if a["issue"] not in stuck]
    _escalate_tried(entry)
    up = escalated_stops(entry)
    for number, item in _stuck_items(answer, stuck).items():
        row = stuck.get(number)
        if row is None:
            errors.append(f"{issue_name(entry, number)} は止まった Issue に無いので、止まりとして捌かない")
            continue
        if number in up:
            continue
        with collect_failure(errors, f"{issue_name(entry, number)} の止まりを捌けない（{item['action']}）"):
            _ACTIONS[item["action"]](world, main, entry, item, out)
            entry[REFEREE_TRIES][stop_key(row)] = _tries_of(entry, row) + 1
    _hold_escalated(entry, out, errors)
    return out


def _hold_escalated(entry: dict[str, Any], out: dict[str, Any], errors: list[str]) -> None:
    """オーガナイザーへ上げた止まりの Issue を、止まりから外し、回答の流す Issue からも外す。"""
    up = escalated_stops(entry)
    entry["stuck"] = [s for s in entry["stuck"] if s["issue"] not in up]
    late = [n for n in out["queue"] if n in up]
    errors += [
        f"{issue_name(entry, n)} は同じ止まりが直らずオーガナイザーへ上げたので、人の要望が番号を挙げて流し直すと頼むまで流さない"
        for n in late
    ]
    out["queue"] = [n for n in out["queue"] if n not in up]


def hand_stocktake(entry: dict[str, Any], row: Mapping[str, Any]) -> None:
    """棚卸しの人の判断待ち 1 件を、レフェリーが捌くのを待たせる。同じ Issue の前の判断待ちは今のものにする。"""
    kept = [r for r in entry.setdefault(STOCKTAKE_PENDING, []) if r["issue"] != row["issue"]]  # 前の形の計画には項目が無い
    entry[STOCKTAKE_PENDING] = [*kept, dict(row)]


def _stocktake_line(row: Mapping[str, Any], choice: str, reason: str) -> str:
    """レフェリーが棚卸しの判断待ちに決めたことと理由の 1 行。"""
    decided = SKIP if choice == SKIP else f"{choice}を反映する"
    return decided_line(f"{PENDING}（{row['action']}: {row['reason']}）", decided, reason)


def settle_stocktake(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], errors: list[str]) -> None:
    """回答の `stocktake` で棚卸しの人の判断待ちを捌く（#6505）。回答に無い判断待ちは、次の判断まで待たせる。

    前倒し・後ろ倒し・反映しないと決めたら Issue に 1 行残し、反映するなら番号を次の棚卸しへ渡す。やらない（閉じる）は取り返しが
    つきにくいので、レフェリーが決めても人に問う。決まらなければ、前倒し・後ろ倒しは人へ質問にし、そのほかはオーガナイザーへ上げる。"""
    pending = {r["issue"]: r for r in entry.setdefault(STOCKTAKE_PENDING, [])}
    for item in answer_rows(answer, STOCKTAKE_KIND):
        number, choice = item["issue"], item["choice"]
        row = pending.get(number)
        if row is None:
            errors.append(f"{issue_name(entry, number)} は棚卸しの判断待ちに無いので、捌かない")
            continue
        with collect_failure(errors, f"{issue_name(entry, number)} の棚卸しの判断待ちを捌けない"):
            if choice in (EARLIER, LATER, SKIP):
                world.referee_stocktake(main, number, _stocktake_line(row, choice, item["reason"]), choice != SKIP)
            elif choice == WONT_DO:
                world.ask_stocktake(main, {**row, "action": WONT_DO, "reason": item["reason"]})
            elif row["action"] == OTHER:
                escalate(entry, STOCKTAKE_KIND, number, f"棚卸し: {row['reason']}", item["reason"])
            else:
                world.ask_stocktake(main, row)
            del pending[number]
    entry[STOCKTAKE_PENDING] = list(pending.values())


def settle_lines(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], errors: list[str]) -> None:
    """回答の `decide`・`to_check`・`stocktake` を写す（止まりは `settle_stuck` が回答を組み直すので、先に別に呼ぶ）。"""
    settle_decisions(world, main, entry, answer, errors)
    settle_checks(world, main, entry, answer, errors)
    settle_stocktake(world, main, entry, answer, errors)
