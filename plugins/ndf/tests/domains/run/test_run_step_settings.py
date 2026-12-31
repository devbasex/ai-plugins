"""`ndf run` が設定から読む値（#6247）: 工程ごとの時間の上限・モデル・考える深さ。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters import claude
from ndf.core import settings
from ndf.domains.run import ai, flow, step_settings
from ndf.domains.run.outside import Answer, Outside

from .test_run import Fake, drive


def _put(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, **data}), encoding="utf-8")


def _pc(data: dict[str, Any]) -> None:
    """所有PC の設定（テストの `XDG_CONFIG_HOME` の下）。"""
    _put(Path(os.environ["XDG_CONFIG_HOME"]) / "ndf" / "settings" / "pc.json", data)


class Seen(Fake):
    """AI へ渡した工程の定義を覚える。"""

    def __init__(self, main: Path):
        super().__init__(main)
        self.steps: list[dict[str, Any]] = []

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        assert isinstance(step, dict)
        self.steps.append(step)
        return super().ask(prompt, worktree, step, env)


@pytest.fixture(autouse=True)
def _outside_container(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    monkeypatch.delenv(settings.CONTAINER_ENV, raising=False)


def test_書かなければ直す回数の上限と工程の定義は今と同じ(repo: Path) -> None:
    outside = Seen(repo)
    outside.failing = 99
    data = drive(repo, outside)
    assert outside.calls == ["ask", "check"] * 4  # 工程の定義の 3 回まで直す
    build = outside.steps[0]
    assert build["seconds"] == 5400 and "model" not in build and "effort" not in build
    assert data["reason"].startswith("3 回直しても通らない")


def test_直す回数の上限を設定に書いても_工程の定義の値のまま変わらない(repo: Path) -> None:
    _pc({"run": {"repairs": 1}})
    _put(repo / ".ndf/settings.json", {"run": {"repairs": 9, "conflicts": 0}})
    outside = Seen(repo)
    outside.failing = 99
    data = drive(repo, outside)
    assert outside.calls == ["ask", "check"] * 4
    assert data["reason"].startswith("3 回直しても通らない")
    flows = [flow.load(n) for n in ("standard", "light", "strict", "prototype", "hotfix", "quickfix", "game")]
    assert {(w["repairs"], w["conflicts"]) for w in flows} == {(3, 5)}  # 外す前の既定と同じ


def test_工程の時間切れの秒は_24_個とも一覧に残り_リポジトリの指定が効く(tmp_path: Path) -> None:
    keys = [k for k in settings.definitions() if k.startswith("run.steps.") and k.endswith(".seconds")]
    names = [k.split(".")[2] for k in keys]
    assert len(names) == 24
    _put(tmp_path / ".ndf/settings.json", {"run": {"steps": {name: {"seconds": 7200 + i} for i, name in enumerate(names)}}})
    found = step_settings.opened(tmp_path)
    assert [step_settings.with_step(n, {"seconds": 1}, found)["seconds"] for n in names] == [7200 + i for i in range(24)]
    assert not found.gone()  # 外したキーとして止められない


def test_工程ごとの時間の上限_モデル_考える深さが工程に重なる(repo: Path) -> None:
    _pc({"run": {"steps": {"build": {"model": "pc-model", "seconds": 60}}}})
    _put(repo / ".ndf/settings.json", {"run": {"steps": {"build": {"model": "repo-model", "effort": "high"}, "fix": {"seconds": 30}}}})
    outside = Seen(repo)
    outside.failing = 1
    drive(repo, outside)
    build, fix = outside.steps
    assert (build["seconds"], build["model"], build["effort"]) == (60, "repo-model", "high")  # リポジトリが所有PC に勝つ
    assert fix["seconds"] == 30 and "model" not in fix


def test_形の違う設定は既定へ倒さずに止まる(repo: Path) -> None:
    _put(repo / ".ndf/settings.json", {"run": {"steps": {"build": {"seconds": "many"}}}})
    outside = Seen(repo)
    data = drive(repo, outside)
    assert data["status"] == "stopped" and "run.steps.build.seconds" in data["reason"]
    assert outside.calls == []


@pytest.mark.parametrize(
    ("step", "expected"),
    [({"seconds": 5, "model": "opus", "effort": "high"}, ["--model", "opus", "--effort", "high"]), ({"seconds": 5}, [])],
)
def test_工程のモデルと考える深さが_claude_の引数に出る(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, step: dict[str, Any], expected: list[str]
) -> None:
    seen: dict[str, Any] = {}

    def launch(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, how: ai.Launch) -> Any:
        seen["argv"], seen["seconds"] = claude.claude_args(call), seconds
        raise RuntimeError("起動しない")

    monkeypatch.setattr(ai, "_call_usable", launch)
    with pytest.raises(RuntimeError):
        Outside(tmp_path, "o/r", "Read").ask("p", tmp_path, step)
    argv = seen["argv"]
    picked = [w for i, w in enumerate(argv) if w in ("--model", "--effort") or argv[i - 1] in ("--model", "--effort")]
    assert picked == expected and seen["seconds"] == 5
