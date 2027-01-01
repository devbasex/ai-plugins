"""依存の更新の判断が、決まらなかったときのやり直しと、やめる回数（#8044）を、周を通して確かめる。"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from ndf.adapters.github_limits import GitHubError
from ndf.domains.queue import dependency_judge, dependency_run
from ndf.domains.run import ai, outage, stops

from .test_queue_dependency_cycle import NOTES, UPGRADE, Rig, _quick_rest, npm, rig  # noqa: F401 fixture も持ち込む


def test_AI_の回答が決まらなければ次の回でやり直し_3_回続けば理由を出して止める(rig: Rig) -> None:  # noqa: F811
    rig.answer = ai.Failed("回答の形が違う")
    turns = rig.plan()
    for _ in range(5):
        turns.cycle(6)
    assert rig.calls.count("ai") == 3 and rig.issues() == []
    assert "続けて決められない" in (turns.error() or "") and "回答の形が違う" in (turns.error() or "")
    rig.rows, rig.answer = [npm(new="3.0.0")], UPGRADE
    turns.cycle(24 * 7)
    assert rig.issues() == [(1, "leaf を 3.0.0 に上げる")] and turns.error() is None


def test_数えない失敗が間に挟まっても_形に合わない回答が_3_回になれば止める(rig: Rig) -> None:  # noqa: F811
    turns = rig.plan()
    misfit, limited = ai.Failed("回答の形が違う"), ai.Failed("上限", note=stops.limit_note(None))
    for failure in (misfit, limited, misfit, limited, misfit):
        rig.answer = failure
        turns.cycle(6)
    rig.answer = UPGRADE
    turns.cycle(6)
    assert rig.calls.count("ai") == 5 and rig.issues() == []
    assert "続けて決められない" in (turns.error() or "")


def _ai_outage() -> ai.Failed:
    failed = ai.Failed("AI に接続できない")
    failed.outage = outage.AI
    return failed


@pytest.mark.parametrize("is_urgent", [False, True], ids=["新しいバージョン", "脆弱性の直し"])
@pytest.mark.parametrize(
    ("failure", "why"),
    [
        (ai.Failed("上限が戻るまで待つ", note=stops.limit_note(None)), "上限が戻るまで待つ"),
        (_ai_outage(), "AI に接続できない"),
        (GitHubError("上限に当たった", status=403), "変更の説明を読めない"),
    ],
    ids=["利用上限", "接続の切れ", "GitHub"],
)
def test_待てば直る失敗は_3_回に数えず_6_時間ごとにやり直し_解ければ起票する(
    rig: Rig,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    why: str,
    is_urgent: bool,
) -> None:
    def unreadable(_hub: Any) -> Any:
        raise failure

    version = "1.0.1" if is_urgent else "2.0.0"
    if is_urgent:
        rig.rows, rig.risks = [npm(new=None)], {"leaf": version}
        rig.hub.notes.append({"tag_name": f"v{version}", "body": NOTES, "draft": False, "prerelease": False})
    turns = rig.plan()
    with monkeypatch.context() as patch:
        if isinstance(failure, GitHubError):
            patch.setattr(dependency_judge, "read_notes", unreadable)
        else:
            rig.answer = failure
        for hours in (0, 6, 6):
            turns.cycle(hours)
            assert turns.shown()["npm"]["next_at"] == (rig.clock.at + timedelta(hours=6)).isoformat()
            assert why in (turns.error() or "") and rig.issues() == []
    rig.answer = UPGRADE
    turns.cycle(6)
    assert rig.issues() == [(1, f"leaf を {version} に上げる")] and turns.error() is None


def test_待てば直る失敗が続いても_起票した_Issue_の記録を押し出さない(rig: Rig) -> None:  # noqa: F811
    turns = rig.plan()
    turns.cycle()
    rig.rows, rig.answer = [npm(new="3.0.0")], ai.Failed("上限", note=stops.limit_note(None))
    turns.cycle(24 * 7)
    for _ in range(dependency_run.KEPT_DECISIONS):
        turns.cycle(6)
    assert [(r["version"], r["choice"], r["issue"]) for r in turns.decisions("npm/leaf")] == [
        ("3.0.0", "wait", None),
        ("2.0.0", "upgrade", 1),
    ]
    rig.answer = UPGRADE
    turns.cycle(6)
    assert rig.issues() == [(1, "leaf を 3.0.0 に上げる")]
