"""対になる Issue の組（`pairs`）を周ごとに読み直し、判断の AI の回答を当てはめ、互いの番号を Issue の本文に書く（#7229）。

判断の AI に見せるのは、主リポジトリの判断にまだ決まっていない候補の組と、それぞれのリポジトリの判断に相手の無い Issue の番号だけである。
どちらも 1 回の判断に `SHOWN` 件までで、決めたものは二度と見せない。候補が無ければ材料に何も足さない。

相手の無い Issue は、判断の AI が口を作るか使うと見たものだけ、相手を起票するか、必要ない理由を本文に残す。待ちが輪になる組は待たせず、
オーガナイザーへ上げる（人へは直に知らせない）。判断の AI が書いた文は、書き先のリポジトリの公開範囲に合わせて伏せてから書く（`World.publishable`）。
相手の参照と `必要な理由:` の行は、流す条件の判定に使うのでスクリプトが組み立て、伏せない。決めた日数を超えて片方だけ済んだ組は、残りをキューの先頭へ出し、理由を計画の履歴に残す。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import events, filed, history, open_pulls, pairs, referee
from ndf.domains.queue.pair_scan import ALONE_HEADING, HEADING, collect_pairs, mark_sides, new_row, plan_name, written_ref
from ndf.domains.queue.settle_release import collect_failure
from ndf.domains.queue.shape import (
    BLOCKED_BY,
    ESCALATED,
    FACTS,
    PAIR_CHECKED,
    PAIR_RELEASES,
    PAIR_SIDE,
    PAIR_WAITS,
    PAIRS,
    WAITS,
    escalated_rows,
    held_here,
    outside_scope,
    repeated_issues,
    requeue_unblocked,
    taken_elsewhere,
    verify_issues,
    waiting_issues,
)
from ndf.domains.queue.start_waits import unmet_of
from ndf.domains.run.start_conditions import AFTER

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 判断の材料の項目（`PAIRS`）の中の候補の組・相手の無い Issue・相手にできるリポジトリ
CANDIDATES, UNPAIRED, REPOS = "candidates", "unpaired", "repos"
# 1 回の判断に見せる件数
SHOWN = 20
# 計画の履歴の処理の種類
HISTORY = "pair"
# 相手を待つ `after:` の行に、待たないことにしたチェックと一緒に足す文
LOOP_NOTE = "待ちが輪になるので、ndf supervisor が待たないことにした"
EARLY_NOTE = "口が無くても今のとおり動く形で先に作れるので、ndf supervisor が待たないことにした"


# --- 周ごとの読み直し ---------------------------------------------------------------------


def observe_pairs(world: World, state: dict[str, Any], folder: Path) -> dict[str, list[str]]:
    """組を読み直して順番と待ちを直し、リポジトリごとの判断へ渡す出来事を返す。読めなければ前の組のまま並べ直す。"""
    if not mark_sides(world, state):
        for entry in state["repos"].values():
            entry[PAIR_WAITS], entry[PAIR_RELEASES] = [], []
        return {}
    try:
        collect_pairs(world, state)
        _read_versions(world, state)
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに前の組で続ける
        print(f"対になる Issue を読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    happened: dict[str, list[str]] = {}
    _free_waits(world, state, happened)
    _note_done(state, happened)
    _note_overdue(state, folder)
    settle_pairs(world, state)
    return happened


def settle_pairs(world: World, state: dict[str, Any]) -> None:
    """組から待ちと並びを作り直し、まだ書いていない互いの番号を本文に書く。"""
    pairs.derive(state)
    pairs.arrange(state)
    _write_notes(world, state)


def _read_versions(world: World, state: Mapping[str, Any]) -> None:
    """済んだ口を作る側の変更を含むバージョンが出たかを読む。リポジトリごとに 1 回だけ読む。"""
    versions: dict[str, Optional[str]] = {}
    for r in pairs.roles(state):
        done = pairs.done_at(r.row, r.provider)
        if done is None:
            r.row[pairs.DELIVERED] = False
        elif not r.row[pairs.DELIVERED]:
            if r.made.main not in versions:
                versions[r.made.main] = world.version_time(r.made.main)
            r.row[pairs.DELIVERED] = pairs.covers(versions[r.made.main], done)


def _free_waits(world: World, state: dict[str, Any], happened: dict[str, list[str]]) -> None:
    """先に作ってよい使う側と、待ちが輪になる組は、相手の待ち（blocked by・`after:`）を外して流せるようにする。輪はオーガナイザーへ上げる。"""
    for r in pairs.roles(state):
        if r.row["early"]:
            _pass_through(world, r.used, r.provider, EARLY_NOTE)
    before = {main: escalated_rows(entry) for main, entry in state["repos"].items()}
    loops = pairs.mark_loops(state)
    for entry in state["repos"].values():
        entry[ESCALATED] = [e for e in entry[ESCALATED] if e["kind"] != referee.LOOP_KIND]
    for row in loops:
        for ref in (row["main_issue"], row["sub_issue"]):
            if (place := pairs.place_of(state, ref)) is not None:
                _pass_through(world, place, pairs.other_of(row, ref), LOOP_NOTE)
        if (place := pairs.place_of(state, row["main_issue"])) is not None:
            what = f"{row['main_issue']} と {row['sub_issue']}"
            reason = "待ちが輪になるので、互いを待たせずに流す。どちらを先にするかを決めるなら、Issue の blocked by と着手の条件を直す"
            referee.escalate(place.entry, referee.LOOP_KIND, place.number, what, reason)
            if (place.number, what) not in [(e["issue"], e["what"]) for e in before[place.main]]:
                happened.setdefault(place.main, []).append(f"{what} の待ちが輪になる")
    for main, rows in before.items():
        requeue_unblocked(state["repos"][main])
        events.note_escalated(state, main, rows)


def _is_ref(repo: str, number: int, ref: str) -> bool:
    """`repo` の Issue `number` が、参照 `ref` の指す Issue か。"""
    return pairs.ref_of(repo, number).lower() == ref.lower()


def _after_texts(entry: Mapping[str, Any], number: int, other: str) -> list[str]:
    """Issue `number` の着手の条件のうち、`other` を待つまだ済んでいない `after:` の行。"""
    unmet = [c for w in entry[WAITS] if w["issue"] == number for c in unmet_of(w)]
    return [c["text"] for c in unmet if c["kind"] == AFTER and _is_ref(c["repo"] or entry["name"], c["number"], other)]


def _pass_through(world: World, place: pairs.Place, other: str, note: str) -> None:
    """Issue `place` が組の相手 `other` を待たないようにする（理由は `note`）。GitHub の blocked by は変えず、この計画だけが待たない。ほかに待つ相手が残れば、待ったままにする。"""
    entry, number = place.entry, place.number
    fact = next((f for f in entry[FACTS] if f["issue"] == number), None)
    if fact is not None and all(_is_ref(b["repo"], b["number"], other) for b in fact[BLOCKED_BY]):
        entry["blocked"] = [n for n in entry["blocked"] if n != number]
    texts = _after_texts(entry, number, other)
    if not texts:
        return
    try:
        world.tick_after(place.main, number, texts, note)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 本文を直せなければ、次の周でやり直す
        print(f"#{number} の、組の相手を待つ着手の条件を外せない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def _note_done(state: Mapping[str, Any], happened: dict[str, list[str]]) -> None:
    """口を作る側が済み、その変更を含むバージョンがまだ出ていなければ、バージョンを出す理由として 1 回だけ判断へ渡す。"""
    for half in pairs.half_done(state):
        row, place = half.role.row, half.role.made
        if row["told"] or row[pairs.DELIVERED] or not half.made:
            continue
        row["told"] = True
        text = f"#{place.number} が済み、{half.left} がその変更を含むバージョンを待つので、バージョンを出す理由になる"
        happened.setdefault(place.main, []).append(text)


def _note_overdue(state: Mapping[str, Any], folder: Path) -> None:
    """片方だけ済んで決めた日数を超えた組の、残りをキューへ入れ、理由を計画の履歴に 1 回だけ残す。"""
    for half in pairs.half_done(state):
        if half.role.row["overdue"] or half.days <= limits.value(pairs.DAYS, "count"):
            continue
        half.role.row["overdue"] = True
        entry, number = half.place.entry, half.place.number
        held = {*held_here(entry), *entry["blocked"], *waiting_issues(entry), *repeated_issues(entry), *taken_elsewhere(entry)}
        if number not in held | outside_scope(entry, [number]):
            entry["queue"] = [number, *entry["queue"]]
        history.write(folder, half.place.main, history.Row(HISTORY, history.END, f"#{number}", reason=pairs.half_text(half)))


# --- 本文に書く互いの番号 -------------------------------------------------------------------


def _note_lines(row: Mapping[str, Any], ref: str) -> list[str]:
    """Issue `ref` の本文に書く、組 `row` の行。組の Issue でないか、もう相手を挙げていて足すことも無ければ空。"""
    if ref not in (row["main_issue"], row["sub_issue"]):
        return []
    other, early = pairs.other_of(row, ref), row["early"] and pairs.provider_of(row) != ref
    reason = [f"必要な理由: {other}"] if ref == row["sub_issue"] and row["reasonless"] else []
    if ref in row["mentions"] and not early and not reason:
        return []
    if pairs.provider_of(row) == ref:
        text = f"- {other} が、この Issue の作る口を使う（{row['why']}）"
    else:
        text = f"- この Issue が、{other} の作る口を使う（{row['why']}）"
    rule = (
        f"。{other} のバージョンが届く前にも入るので、口が無ければ今のとおり動く形（フィーチャートグルかバージョンの見分け）で作る"
        if early
        else ""
    )
    return [text + rule, *([""] if reason else []), *reason]


def _write_note(world: World, state: Mapping[str, Any], ref: str, rows: Sequence[Mapping[str, Any]]) -> None:
    """Issue `ref` の本文に、組 `rows` の相手の行を書く。計画に無いリポジトリの Issue には書かない。"""
    if (place := pairs.place_of(state, ref)) is not None:
        ours = [r for r in rows if _note_lines(r, ref)]
        whys = world.publishable(place.main, state["repos"], *(r["why"] for r in ours))
        lines = [line for r, why in zip(ours, whys, strict=True) for line in _note_lines({**r, "why": why}, ref)]
        world.rewrite(place.main, place.number, HEADING, f"{HEADING}\n\n" + "\n".join(lines) + "\n")


def _write_notes(world: World, state: Mapping[str, Any]) -> None:
    """判断の済んだ組の互いの番号を、開いている Issue の本文に書く。書けなければ次の周でやり直す。"""
    ready = [r for r in pairs.rows_of(state) if r["judged"] and r["paired"]]
    for row in (r for r in ready if not r["noted"]):
        refs = [ref for ref in (row["main_issue"], row["sub_issue"]) if not row["closed"].get(ref) and _note_lines(row, ref)]
        try:
            for ref in refs:
                _write_note(world, state, ref, ready)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 本文に書けなくても計画は続け、次の周で書き直す
            print(
                f"{row['main_issue']} と {row['sub_issue']} の番号を本文に書けない: {type(exc).__name__}: {exc}",
                file=sys.stderr,
                flush=True,
            )
            continue
        row["noted"] = True


# --- 判断の材料と回答 -----------------------------------------------------------------------


def _shown_pair(row: Mapping[str, Any]) -> dict[str, Any]:
    """判断の AI に見せる候補の組。済んだ時刻は済んだものだけに付ける。"""
    out = {
        "issues": [f"{ref} {row['titles'][ref]}" for ref in (row["main_issue"], row["sub_issue"])],
        "kinds": row["kinds"],
        "lines": row["lines"],
    }
    return {**out, **({"waits": row["waits"]} if row["waits"] else {}), **({"closed": closed} if (closed := _closed_times(row)) else {})}


def _closed_times(row: Mapping[str, Any]) -> dict[str, str]:
    return {ref: at for ref, at in row["closed"].items() if at}


def _unjudged_rows(state: Mapping[str, Any], main: str) -> list[dict[str, Any]]:
    """主リポジトリ `main` の判断に見せる、まだ決まっていない候補の組。"""
    found = [r for r in pairs.rows_of(state) if not r["judged"] and pairs.place_of(state, r["sub_issue"]) is not None]
    return [r for r in found if (place := pairs.place_of(state, r["main_issue"])) is not None and place.main == main][:SHOWN]


def _unpaired(state: Mapping[str, Any], main: str) -> list[int]:
    """計画が流す・流している Issue のうち、組も候補も無く、まだ確かめていないもの。"""
    entry = state["repos"][main]
    known = {r[side] for r in pairs.rows_of(state) for side in ("main_issue", "sub_issue") if pairs.provider_of(r) or not r["judged"]}
    skip = {*entry[PAIR_CHECKED], *verify_issues(entry), *open_pulls.planned(entry)}
    planned = dict.fromkeys([*entry["running"], *entry["queue"]])
    return [n for n in planned if n not in skip and pairs.ref_of(entry["name"], n) not in known][:SHOWN]


def to_judge(state: Mapping[str, Any], main: str) -> dict[str, Any]:
    """リポジトリ `main` の判断の材料に足す組の項目。見せるものが無ければ空。"""
    side = state["repos"][main].get(PAIR_SIDE)  # 前の形の計画の途中の周には項目が無い
    sides = {e["name"]: s for e in state["repos"].values() if (s := e.get(PAIR_SIDE)) is not None}
    if side is None or len(set(sides.values())) < 2:
        return {}
    out = {CANDIDATES: [_shown_pair(r) for r in _unjudged_rows(state, main)], UNPAIRED: _unpaired(state, main)}
    if not any(out.values()):
        return {}
    return {PAIRS: {**out, REPOS: [name for name, s in sides.items() if s != side]}}


def _pair_answers(answer: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    """判断の回答の組の項目。前のバージョンの判断の回答は持たないので空。"""
    return list(answer[key]) if key in answer else []


def take_pairs(state: dict[str, Any], main: str, answer: Mapping[str, Any], errors: list[str]) -> None:
    """候補の組への回答を計画へ写す。受け取るのは、材料に載せた候補だけ。"""
    pending = {frozenset((r["main_issue"], r["sub_issue"])): r for r in _unjudged_rows(state, main)}
    for item in _pair_answers(answer, "pairs"):
        provider, consumer = (written_ref(state, item[k]) for k in (pairs.PROVIDER, "consumer"))
        row = pending.get(frozenset(r for r in (provider, consumer) if r is not None))
        if row is None or provider is None or consumer is None:
            errors.append(f"{item[pairs.PROVIDER]} と {item['consumer']} は材料の候補の組に無いので、組として記録しない")
            continue
        early = bool(item["paired"] and item["early"])
        row.update(judged=True, paired=item["paired"], early=early, why=item["why"])
        row[pairs.PROVIDER] = provider if item["paired"] else None


def _filed_body(body: str, why: str, source: str, to_sub: bool) -> str:
    """相手の Issue の本文。サブリポジトリへ起票するなら、流す必要な理由の行を付ける。"""
    return f"{body}\n\n## 対になる Issue\n\n{source}（{why}）\n" + (f"\n必要な理由: {source}\n" if to_sub else "")


def _file_counterpart(world: World, state: dict[str, Any], main: str, item: Mapping[str, Any]) -> None:
    """相手の無い Issue の相手を起票して組にし、相手のリポジトリのキューの最後へ入れる（並びは組の決まりで直す）。"""
    entry = state["repos"][main]
    target = None if item["repo"] is None else plan_name(state, item["repo"])
    there = next((m for m, e in state["repos"].items() if e["name"] == target and e[PAIR_SIDE] != entry[PAIR_SIDE]), None)
    if target is None or there is None:
        raise ValueError(f"起票する先のリポジトリ {item['repo']} が、計画のもう一方の種類のリポジトリに無い")
    source, other = pairs.ref_of(entry["name"], item["issue"]), state["repos"][there]
    to_sub = other[PAIR_SIDE] == pairs.SUB_SIDE
    title, body, why = world.publishable(there, state["repos"], item["title"], item["body"], item["why"])
    number = world.umbrella(there, title, _filed_body(body, why, source, to_sub))
    filed.put_number(world, there, other, number)
    made = pairs.ref_of(target, number)
    row = new_row(source, made) if to_sub else new_row(made, source)
    provider = source if item["role"] == pairs.PROVIDER else made
    titles = {source: next((f["title"] for f in entry[FACTS] if f["issue"] == item["issue"]), ""), made: title}
    row.update(judged=True, paired=True, provider=provider, why=item["why"], mentions=[made], titles=titles)
    state[PAIRS] = [*pairs.rows_of(state), row]
    if number not in held_here(other):
        other["queue"] = [*other["queue"], number]


def settle_alone(
    world: World, state: dict[str, Any], main: str, asked: Sequence[int], answer: Mapping[str, Any], errors: list[str]
) -> None:
    """相手の無い Issue `asked` への回答を行う: 相手を起票するか、必要ない理由を本文に残す。回答に無いものは口に関わらないとみなし、
    どれも確かめたとして二度と見せない。失敗したものは次の判断でもう一度見せる。"""
    entry = state["repos"][main]
    failed: set[int] = set()
    for item in _pair_answers(answer, "counterparts"):
        number = item["issue"]
        if number not in asked:
            errors.append(f"#{number} は材料の相手の無い Issue に無いので、相手を起票しない")
            continue
        failed.add(number)
        with collect_failure(errors, f"#{number} の相手の Issue を起票できないか、必要ない理由を本文に残せない"):
            if item["title"] is None:
                (why,) = world.publishable(main, state["repos"], item["why"])
                world.rewrite(main, number, ALONE_HEADING, f"{ALONE_HEADING}\n\n{why}\n")
            else:
                _file_counterpart(world, state, main, item)
            failed.discard(number)
    entry[PAIR_CHECKED] = sorted({*entry[PAIR_CHECKED], *asked} - failed)


def settle_judged(world: World, state: dict[str, Any], main: str, answer: Mapping[str, Any], settle: Callable[[], list[str]]) -> list[str]:
    """判断の回答のうち組の分を計画へ写し、残りを `settle`（`settle.settle_answer`）に行わせ、並びを直す。失敗の理由を返す。"""
    errors: list[str] = []
    asked = _unpaired(state, main) if to_judge(state, main) else []
    take_pairs(state, main, answer, errors)
    errors += settle()
    if asked:
        settle_alone(world, state, main, asked, answer, errors)
    if pairs.rows_of(state):
        settle_pairs(world, state)
    return errors
