"""止まりの記録と標準エラーに残す、例外に最も近い NDF の関数と行（#7647）。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import pytest
from ndf.core.json_files import read_json
from ndf.domains.run import advance, ai, flow, stops
from ndf.domains.run.outside import Answer

from .test_run import Fake, drive

SECRET = "/home/someone/secret-value"


class _Broken(Fake):
    """AI を呼ぶ所で、NDF の関数の中から外の失敗（`OSError`）が出る。"""

    __test__ = False

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        read_json(worktree)  # ディレクトリなので IsADirectoryError
        (worktree / "none").read_text()
        raise AssertionError("ここへは来ない")


def test_外の失敗で止まっても_NDF_の関数と行が標準エラーに残る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = drive(repo, _Broken(repo))
    assert data["status"] == flow.STOPPED
    [line] = [x for x in capsys.readouterr().err.splitlines() if "例外の出た所" in x]
    assert re.search(r"(FileNotFound|IsADirectory)Error ndf\.[\w.]+:\d+$", line)


def _wrapped() -> Exception:
    try:
        try:
            ai_missing()
        except OSError as exc:
            raise ai.Failed("止まった") from exc
    except ai.Failed as failed:
        return failed
    raise AssertionError("例外が出ない")


def ai_missing() -> None:
    raise FileNotFoundError(2, "No such file or directory", SECRET)


def test_包み直した例外は元の例外の場所を返し_例外の文を入れない(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(globals(), "__name__", "ndf.fake")
    got = stops.raised_at(_wrapped())
    assert got is not None and re.fullmatch(r"FileNotFoundError ndf\.fake\.ai_missing:\d+", got)


def test_原因が輪になった例外でも終わる() -> None:
    first, second = ValueError(), ai.Failed("止まった")
    first.__cause__, second.__cause__ = second, first
    assert stops.raised_at(first) is None


def test_NDF_の関数を通らない例外は場所を返さない() -> None:
    assert stops.raised_at(ValueError(SECRET)) is None


def test_工程の外の例外で_ndf_run_が終わるときも_止まりの記録に場所が残る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Job:
        number, folder, data = 7, tmp_path, {"status": flow.RUNNING, "step": "build"}

        def say(self, text: str) -> None:
            pass

    monkeypatch.setattr(advance, "_claim_and_run", lambda job, main: stops.write(None, [1], {}, ""))
    with pytest.raises(TypeError):
        advance._claim_noted(Job(), tmp_path)  # type: ignore[arg-type]
    assert re.search(r"例外の出た所: TypeError ndf\.domains\.run\.stops\._path:\d+", stops.read(tmp_path)[7]["cause"])
