"""MVV の数値のずれから掘った改善の候補を、4 点がそろうものだけ起票し、人（運用中で説明責任のある所はそのオーナーの部門）が選ぶまで流さない（#6304）。"""

from __future__ import annotations

from typing import Any

import pytest
from ndf import contracts
from ndf.domains.project import check as project_check
from ndf.domains.queue import improve, judge_materials, plan, settle, start_waits
from ndf.domains.queue.scope import INSIDE
from ndf.domains.queue.shape import initial, new_entry
from ndf.domains.run import start_conditions

from .test_queue_plan import MAIN, Fake, answer

# 着手からマージまでの中央値と費用は前の週より悪くなり、手戻り率は良くなった週
WEEKS = [
    {"week": "2026-W49", "lead_seconds_median": 3000, "usd_median": 1.0, "rework_rate": 0.2},
    {
        "week": "2026-W50",
        "lead_seconds_median": 3600,
        "usd_median": 1.5,
        "rework_rate": 0.1,
        "compared_with": "2026-W49",
        "change": {"lead_seconds_median": 600, "usd_median": 0.5, "rework_rate": -0.1},
    },
]
BILLING = {"paths": ["src/billing/**"], "control": "IT 業務処理統制「請求額の計算」", "owner": "経理"}


def candidate(**over: Any) -> dict[str, Any]:
    return {
        "metric": "usd_median",
        "cause": "src/ndf/review.py:120 が同じ差分を 2 回読む",
        "expected": "費用の中央値が 1 件あたり 0.3 USD 下がる",
        "axes": {"U": "開発者だけ", "I": "軽い", "A": "ない", "S": "無い"},
        "paths": ["src/ndf/review.py"],
        "title": "レビューで差分を 1 回だけ読む",
        "body": "差分を読み直さない",
        **over,
    }


class Proposing(Fake):
    def __init__(self) -> None:
        super().__init__([])
        self.proposed: list[dict[str, Any]] = []

    def propose(self, main: str, title: str, body: str, conditions: Any) -> int:
        self.proposed.append({"title": title, "body": body, "conditions": list(conditions)})
        return 700 + len(self.proposed)


def _settle(world: Proposing, phase: str, *candidates: dict[str, Any], accountability: Any = ()) -> tuple[dict[str, Any], list[str]]:
    project = {"version": 1, "phase": phase, **({"accountability": list(accountability)} if accountability else {})}
    assert contracts.schema_errors(project, project_check.SCHEMA) == []  # リポジトリの `.ndf/project.json` に置ける形
    entry = {**new_entry(), "authors": "all"}
    found = improve.material(WEEKS, "2026-W51", entry)
    judged = {
        "answer": answer(improvements=list(candidates)),
        "rules": judge_materials.repo_rules(project, "main"),
        improve.MATERIAL: found,
    }
    errors = settle.settle_answer(world, MAIN, entry, judged, [])  # type: ignore[arg-type]
    return entry, errors


def _unmet_after_checking(conditions: list[str], checked: set[int]) -> list[str]:
    """候補の Issue の本文で、`checked` の番目の条件に人がチェックを付けた後に揃っていない条件。"""
    lines = start_conditions.conditions_section(conditions).splitlines()
    marked = [line.replace("- human:", "- [x] human:", 1) if i - 2 in checked else line for i, line in enumerate(lines)]
    row = {"number": 701, "updated_at": "t", "body": "本文\n\n" + "\n".join(marked) + "\n"}
    return [c["text"] for c in start_waits.unmet_of(start_waits.refreshed_waits([row], [])[0])]


def test_終わった最後の週で前の週より悪くなった数値だけを材料にし_掘った週と比べる週の無いときは載せない() -> None:
    found = improve.material(WEEKS, "2026-W51", new_entry())
    assert found == {
        "week": "2026-W50",
        "compared_with": "2026-W49",
        "drifted": [
            {"metric": "lead_seconds_median", "value": 3600, "change": 600},
            {"metric": "usd_median", "value": 1.5, "change": 0.5},
        ],
    }
    assert improve.material(WEEKS, "2026-W50", new_entry()) is None  # W50 はまだ終わっていない
    assert improve.material(WEEKS, "2026-W51", {**new_entry(), improve.DUG: "2026-W50"}) is None
    assert improve.material(WEEKS[:1], "2026-W51", new_entry()) is None


def test_4_点のそろった候補だけを起票し_そろわない候補とずれていない数値の候補は起票しない() -> None:
    world = Proposing()
    no_axis = candidate(title="軸が無い", axes={"U": "開発者だけ", "I": "軽い", "A": "", "S": "無い"})
    not_drifted = candidate(title="ずれていない", metric="rework_rate")
    no_cause = candidate(title="原因が無い", cause=" ")
    entry, errors = _settle(world, "initial", candidate(), no_axis, not_drifted, no_cause)
    assert [p["title"] for p in world.proposed] == ["改善の候補: レビューで差分を 1 回だけ読む"]
    assert len([e for e in errors if "起票しない" in e]) == 3
    assert entry[improve.DUG] == "2026-W50"
    assert 701 in entry[INSIDE] and 701 not in entry["queue"]  # 選ばれるまで待ち行列に入れない
    text = world.proposed[0]["body"]
    assert "費用の中央値（USD） = 1.5（2026-W50。前の週 2026-W49 から +0.5）" in text
    assert "src/ndf/review.py:120" in text and "U 開発者だけ / I 軽い / A ない / S 無い" in text


def test_流した候補には_決まった日数の後に同じ数値で測り直す受け入れ条件が付く() -> None:
    world = Proposing()
    _settle(world, "initial", candidate())
    assert (
        "- [ ] リリースから 14 日の後に `ndf run --report` の週ごとの比べ（`by_week`）で 費用の中央値（USD） を測り直し、1.5 より良くなっている"
        in world.proposed[0]["body"]
    )


def test_初期開発では人が選んだ候補だけが流れ_選ばない候補は流れない() -> None:
    world = Proposing()
    _settle(world, "initial", candidate(paths=["src/billing/total.py"]), accountability=[BILLING])
    conditions = world.proposed[0]["conditions"]
    assert len(conditions) == 1  # 初期開発は説明責任のある所に当たっても、選ぶだけ
    assert _unmet_after_checking(conditions, set()) == [conditions[0]]
    assert _unmet_after_checking(conditions, {0}) == []


def test_運用中で説明責任のある所に触れる候補は_開発者が選んだだけでは流れず_部門が決めると流れる() -> None:
    world = Proposing()
    _settle(
        world, "production", candidate(paths=["src/billing/total.py"]), candidate(title="説明責任のある所の外"), accountability=[BILLING]
    )
    billing, plain = world.proposed
    assert len(billing["conditions"]) == 2 and "経理" in billing["conditions"][1]
    assert "経理（統制: IT 業務処理統制「請求額の計算」）: src/billing/total.py" in billing["body"]
    assert _unmet_after_checking(billing["conditions"], {0}) == [billing["conditions"][1]]
    assert _unmet_after_checking(billing["conditions"], {0, 1}) == []
    assert len(plain["conditions"]) == 1 and "開発者が選ぶ" in plain["conditions"][0]


def test_材料にずれが無ければ候補を起票しない() -> None:
    world = Proposing()
    entry = {**new_entry(), "authors": "all"}
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(improvements=[candidate()])}, [])  # type: ignore[arg-type]
    assert world.proposed == [] and any("ずれていない" in e for e in errors)
    assert improve.DUG not in entry


def test_判断の工程は_まだ掘っていない週のずれを材料に載せて_判断の後に計画へ写す(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Proposing()
    world.weeks = lambda main: WEEKS
    world.answers = [answer()]
    monkeypatch.setitem(plan._ctx, "world", world)
    state = {**initial(), "repos": {MAIN: new_entry()}}
    got = plan.queue_judge.__wrapped__(MAIN, state, {"reasons": [], "metrics": {}})  # type: ignore[attr-defined]
    assert got[improve.MATERIAL]["week"] == "2026-W50"
    dug = {**initial(), "repos": {MAIN: {**new_entry(), improve.DUG: "2026-W50"}}}
    world.answers = [answer()]
    assert plan.queue_judge.__wrapped__(MAIN, dug, {"reasons": [], "metrics": {}})[improve.MATERIAL] is None  # type: ignore[attr-defined]
