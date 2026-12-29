"""`light`・`standard`・`strict` のレビューに critical が残れば、フェーズによらずマージせずに止まる。major だけなら止まり方はフェーズで決まる（#7539）。"""

from __future__ import annotations

from pathlib import Path

import pytest
from ndf.domains.run import flow, steps

from .test_run import Fake, _with_phase

MODES = ["light", "standard", "strict"]
PHASES = ["initial", "early"]


def _finding(severity: str) -> dict:
    return {"severity": severity, "aspect": "secrets_permissions_approval", "path": "a.txt", "line": 1, "body": f"{severity} の抜け"}


CRITICAL, MAJOR = _finding("critical"), _finding("major")


def _run(repo: Path, outside: Fake, mode: str) -> dict:
    """モード `mode` の工程を、記録の続きから流す。"""
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, flow.load(mode), steps.ACTIONS)
    return job.data


def _start(repo: Path, phase: str, mode: str, *findings: list[dict]) -> tuple[Fake, dict]:
    _with_phase(repo, phase)
    outside = Fake(repo)
    outside.findings = list(findings)
    return outside, _run(repo, outside, mode)


def _passed(data: dict) -> bool:
    """レビューを通り、PR を出したか（初期開発でなければ、その後のマージの承認を待つ）。"""
    return data["status"] in ("done", "waiting") and data["pr"] == 70


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("mode", MODES)
def test_critical_は直した後に読み直し_残ればマージせずに止まり_再実行でも消えるまで進まない(repo: Path, mode: str, phase: str) -> None:
    outside, data = _start(repo, phase, mode, [CRITICAL, MAJOR], [CRITICAL], [CRITICAL])
    assert (data["status"], data["step"], data["reviews"], data["review_fixes"]) == ("stopped", "review", 2, 1)
    assert "[critical] a.txt:1" in data["reason"] and "マージせずに止まる" in data["reason"]
    handed = next(p for p in outside.prompts if "レビューの指摘（直した後の検査から進め直す）" in p)
    assert "critical の抜け" in handed and "major の抜け" in handed
    data = _run(repo, outside, mode)
    assert (data["status"], data["reviews"]) == ("stopped", 3) and "critical の抜け" in data["reason"]
    assert "pr" not in outside.calls
    data = _run(repo, outside, mode)  # 人が直した後
    assert _passed(data) and data["reviews"] == 4


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("mode", MODES)
def test_critical_が直した後の読み直しで消えていれば進む(repo: Path, mode: str, phase: str) -> None:
    _outside, data = _start(repo, phase, mode, [CRITICAL], [])
    assert _passed(data) and (data["reviews"], data["review_fixes"]) == (2, 1)


@pytest.mark.parametrize("mode, reviews, fixes", [("light", 1, 0), ("standard", 2, 1), ("strict", 2, 1)])
def test_major_だけが残れば_初期開発では_PR_に残して進む(repo: Path, mode: str, reviews: int, fixes: int) -> None:
    outside, data = _start(repo, "initial", mode, [MAJOR], [MAJOR])
    assert _passed(data) and (data["reviews"], data["review_fixes"]) == (reviews, fixes)
    assert f"major の抜け（{reviews} 回目）" in outside.bodies[0]


@pytest.mark.parametrize("mode, reviews, fixes", [("light", 1, 0), ("standard", 2, 1), ("strict", 2, 1)])
def test_major_だけが残れば_初期開発の外では止まり_再実行では読み直さずに進む(repo: Path, mode: str, reviews: int, fixes: int) -> None:
    outside, data = _start(repo, "early", mode, [MAJOR], [MAJOR])
    assert (data["status"], data["step"], data["reviews"], data["review_fixes"]) == ("stopped", "review", reviews, fixes)
    data = _run(repo, outside, mode)
    assert _passed(data) and data["reviews"] == reviews
    assert f"major の抜け（{reviews} 回目）" in outside.bodies[0]


def test_light_の直す_AI_が落ちた後の再実行は_critical_を渡し直してから読み直す(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.findings = [[CRITICAL], []]
    ask = outside.ask

    def fall(prompt: str, *args, **kwargs):
        if "critical の抜け" in prompt and "fell" not in outside.calls:
            outside.calls.append("fell")
            raise flow.Failed("AI が落ちた")
        return ask(prompt, *args, **kwargs)

    outside.ask = fall  # type: ignore[method-assign]
    assert _run(repo, outside, "light")["status"] == "stopped"
    assert _passed(_run(repo, outside, "light"))
    assert outside.calls[:7] == ["ask", "check", "review", "fell", "ask", "check", "review"]
