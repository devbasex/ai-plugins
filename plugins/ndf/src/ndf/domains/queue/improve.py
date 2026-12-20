"""`ndf supervisor` の改善の候補（#6304）: MVV の数値のずれから判断の AI が掘った候補を、人が選ぶまで流さない Issue にする。

1. 測る（AI を使わない）: `ndf run --report` の週ごとの比べ（`report.per_week`）のうち、終わった最後の週で前の週より悪くなった数値
   （着手からマージまでの中央値・費用の中央値・手戻り率。どれも大きいほど悪い）を判断の材料 `improve` に載せる。同じ週は 1 回だけ載せる
   （計画の `dug_week`）ので、掘るのは週に 1 回で、ずれが無ければ AI に掘らせない
2. 掘る（判断の AI）: 回答の `improvements`。4 点（動かしたい数値・原因の file:line か記録の数値・見込み・開発方法論の U/I/A/S の判定）と
   変える見込みの所（`paths`）のそろった候補だけを起票し、そろわない候補・ずれていない数値の候補は起票しない
3. 選ぶ: 起票した Issue に本文の `## 着手の条件` と条件待ちのラベルを付け（Issue の管理先のアダプターの `wait_on`）、人がチェックを付けるまで流さない。
   運用中（初期開発でないフェーズ）で、変える見込みの所がリポジトリの設定の説明責任のある所（`accountability`）に当たる候補には、
   そのオーナーの部門が決めたことの条件も足すので、開発者が選んだだけでは流れない。初期開発は、作る人だけが害を負うので選ぶ条件だけにする

流した候補の本文には、リリースから `queue.remeasure` の日数の後に同じ数値で測り直す受け入れ条件を付ける。
"""

from __future__ import annotations

import fnmatch
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import discover_run
from ndf.domains.queue.scope import INSIDE, SCOPE
from ndf.domains.queue.settle_release import collect_failure
from ndf.domains.run import destination, report

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 計画のリポジトリの、改善の候補を掘った週の項目（同じ週を 2 度掘らない）
DUG = "dug_week"
# 判断の材料と回答の項目
MATERIAL, ANSWER = "improve", "improvements"
# 改善の候補の Issue の題の頭
TITLE = "改善の候補: "
# 測り直すまでの日数（秒で持つ）
REMEASURE = "queue.remeasure"
# 1 回の掘りで起票する候補の数の上限
COUNT = "queue.improvements"
# 開発方法論の軸（U 利用者・I 影響・A 説明責任・S 仕様の変化。課題発見と同じ）
AXES = discover_run.AXES
# 候補の文の項目
TEXTS = ("cause", "expected", "title", "body")


def worse_week(weeks: Sequence[Mapping[str, Any]], current: str) -> Optional[dict[str, Any]]:
    """終わった最後の週（`current` の週より前）で、前の週より悪くなった数値。比べる週が無いか、悪くなった数値が無ければ None。"""
    done = [w for w in weeks if w["week"] < current]
    if not done or "change" not in done[-1]:
        return None
    last = done[-1]
    worse = [
        {"metric": k, "value": last[k], "change": last["change"][k]}
        for k in report.WEEKLY_KEYS
        if last["change"][k] is not None and last["change"][k] > 0
    ]
    if not worse:
        return None
    return {"week": last["week"], "compared_with": last["compared_with"], "drifted": worse}


def material(weeks: Sequence[Mapping[str, Any]], current: str, entry: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """判断の材料 `improve`: まだ掘っていない週のずれ。掘った週なら None（AI は候補を出さない）。"""
    found = worse_week(weeks, current)
    if found is None or (DUG in entry and entry[DUG] == found["week"]):
        return None
    return found


def lacks(candidate: Mapping[str, Any], found: Optional[Mapping[str, Any]]) -> Optional[str]:
    """候補に足りないもの。そろっていれば None。動かす数値は材料のずれた数値に限る。"""
    metrics = {d["metric"] for d in found["drifted"]} if found is not None else set()
    if candidate["metric"] not in metrics:
        return f"数値 {candidate['metric']} は材料でずれていない"
    blank = [k for k in TEXTS if not candidate[k].strip()]
    blank += [f"開発方法論の軸 {a}" for a in AXES if not candidate["axes"][a].strip()]
    if not [p for p in candidate["paths"] if p.strip()]:
        blank.append("変える見込みの所")
    return f"{'・'.join(blank)} が無い" if blank else None


def owners(paths: Sequence[str], accountability: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """変える見込みの所 `paths` が当たる、設定の説明責任のある所（オーナーの部門・統制の名前・当たったパス）。"""
    hits = []
    for item in accountability:
        touched = sorted({p for p in paths for pattern in item["paths"] if fnmatch.fnmatch(p, pattern)})
        if touched:
            hits.append({"owner": item["owner"], "control": item["control"], "paths": touched})
    return hits


def conditions(phase: Optional[str], hits: Sequence[Mapping[str, Any]]) -> list[str]:
    """候補を流す前に揃う必要のある `## 着手の条件`。運用中は、説明責任のある所のオーナーの部門が決めることも条件にする。"""
    guarded = destination.guarded(phase)
    who = "開発者が選ぶ" if guarded else "人が週 1 回選ぶ"
    got = [f"human: 作るなら{who}（選ぶなら行頭にチェックを付ける）"]
    if guarded:
        got += [
            f"human: {h['owner']} がこの本文の材料を読み、作ると決めた（統制: {h['control']}。決めた人がチェックを付ける）" for h in hits
        ]
    return got


def issue_text(candidate: Mapping[str, Any], found: Mapping[str, Any], hits: Sequence[Mapping[str, Any]]) -> str:
    """候補の Issue の本文: AI の本文・4 点・説明責任のある所・測り直す受け入れ条件。"""
    worse = next(d for d in found["drifted"] if d["metric"] == candidate["metric"])
    name = report.WEEKLY_NAMES[candidate["metric"]]
    axes = candidate["axes"]
    owned = "\n".join(f"  - {h['owner']}（統制: {h['control']}）: {', '.join(h['paths'])}" for h in hits) or "  - 当たる所は無い"
    days = round(limits.seconds(REMEASURE) / 86400)
    return (
        f"{candidate['body']}\n\n"
        "## 改善の候補（ndf supervisor）\n\n"
        f"- 動かしたい数値: {name} = {worse['value']}（{found['week']}。前の週 {found['compared_with']} から {worse['change']:+g}）\n"
        f"- 原因: {candidate['cause']}\n"
        f"- 見込み: {candidate['expected']}\n"
        f"- 開発方法論の軸: U {axes['U']} / I {axes['I']} / A {axes['A']} / S {axes['S']}\n"
        f"- 変える見込みの所: {', '.join(candidate['paths'])}\n"
        f"- 説明責任のある所（リポジトリの設定の `accountability`）:\n{owned}\n\n"
        "## 受け入れ条件\n\n"
        f"- [ ] リリースから {days} 日の後に `ndf run --report` の週ごとの比べ（`by_week`）で {name} を測り直し、"
        f"{worse['value']} より良くなっている。効かなければ戻すか、次の候補の材料にする\n"
    )


def _accountability(judged: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """判断の材料の決まりにある説明責任のある所。前のバージョンの材料には無い。"""
    rules = judged["rules"] if "rules" in judged else {}
    return list(rules["accountability"]) if "accountability" in rules else []


def settle_improvements(world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], errors: list[str]) -> list[int]:
    """4 点のそろった改善の候補を、人が選ぶまで流さない Issue として起票し、番号を返す。そろわない候補は理由を `errors` に残して起票しない。
    材料にずれがあれば、その週を掘った週として計画に残す。"""
    found = judged[MATERIAL] if MATERIAL in judged else None
    candidates = judged["answer"][ANSWER] if ANSWER in judged["answer"] else []  # 前のバージョンの判断の回答は持たない
    if found is not None:
        entry[DUG] = found["week"]
    phase = judged["rules"]["phase"] if "rules" in judged else None
    filed: list[int] = []
    for candidate in candidates:
        reason = lacks(candidate, found)
        if reason is not None:
            errors.append(f"改善の候補「{candidate['title']}」は {reason} ので起票しない")
            continue
        if len(filed) >= limits.value(COUNT, "count"):
            errors.append(f"改善の候補「{candidate['title']}」は 1 週の上限を超えたので起票しない")
            continue
        assert found is not None  # `lacks` がずれの無い材料の候補を外す
        hits = owners(candidate["paths"], _accountability(judged))
        with collect_failure(errors, f"改善の候補「{candidate['title']}」を起票できない"):
            number = world.propose(main, f"{TITLE}{candidate['title']}", issue_text(candidate, found, hits), conditions(phase, hits))
            if entry.get(SCOPE) is not None:
                world.put_in_scope(main, number, entry[SCOPE])
            entry[INSIDE] = sorted({*entry[INSIDE], number})
            filed.append(number)
    return filed
