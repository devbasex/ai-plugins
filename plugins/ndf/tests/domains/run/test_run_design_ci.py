"""設計だけを作る回の CI の失敗（#7667）: 設計に関わらない検査は AI に直させずに再実行し、範囲外の直しを作業場所に残さない。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.contracts import limits
from ndf.domains.hooks import out_of_scope
from ndf.domains.run import ci_rerun, design_ahead, design_ci
from ndf.domains.run.outside import QUEUE_FALLEN, Answer, Failed

from .conftest import git
from .test_run_ci_rerun import Actions
from .test_run_design_ahead import FIRST, Run, World, _drive, _toggle, _with, drawing
from .test_run_design_ahead import _design_first_off as _design_first_off  # noqa: PLC0414 autouse の fixture
from .test_run_requirement_approval import _keep_labels as _keep_labels  # noqa: PLC0414 autouse の fixture
from .test_run_requirement_approval import _review

TIMEOUT = "## test: failure\nFAILED tests/test_slow.py::test_wait - Timeout"
DOC = "## test: failure\ndocs/list.md: 1 行が長すぎる"


class Hub(Actions):
    """PR の先頭の `test` が落ちた GitHub。`base` は、マージ先のコミットの `test` の結論（新しい順。None は終わっていない）。"""

    def __init__(self, main: Path, passes: Optional[int], log: str, base: tuple[Optional[str], ...] = ()) -> None:
        super().__init__(passes)
        self.log = log
        commits = git(main, "rev-list", "--first-parent", "origin/main").split()
        self.base = dict(zip(commits, base))

    def check_runs(self, sha: str) -> list[dict]:
        [row] = super().check_runs(sha)
        if sha not in self.base:
            return [row]
        ended = self.base[sha]
        return [{**row, "conclusion": ended, **({} if ended else {"status": "in_progress", "completed_at": None})}]


class Drawn(Run):
    """設計の PR の CI が落ちる `ndf run`。直す AI は `fixes` のファイルを書く。`fixed` は、その直しで CI が通るか。"""

    def __init__(self, main: Path, hub: Hub, fixes: tuple[str, ...] = (), fixed: bool = False) -> None:
        super().__init__(main, World(_with(FIRST)), "other", _review())
        self.hub, self.fixes, self.fixed = hub, fixes, fixed
        self.repairs = 0

    def pull_reader(self) -> Any:
        return self.hub

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if "then" not in step:
            return super().ask(prompt, worktree, step, env)
        self.repairs += 1
        for name in self.fixes:
            (worktree / name).parent.mkdir(parents=True, exist_ok=True)
            (worktree / name).write_text(f"直し {self.repairs}\n")
        return super(Run, self).ask(prompt, worktree, {**step, "prompt": "docs.md"}, env)._replace(summary="待ち時間を延ばした")

    def merge(self, *args: Any, **kwargs: Any) -> None:
        if not self.hub.green and not (self.fixed and self.repairs):
            self.merge_errors = [Failed("#70 の CI が落ちた", self.hub.log)]
        super().merge(*args, **kwargs)


@pytest.fixture
def main(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(ci_rerun, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda seconds: None))
    (repo / ".ndf/run").mkdir(exist_ok=True)
    _toggle(repo)
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "ci": {"required_checks": ["test"]}}))
    (repo / "slow.py").write_text("元\n")
    git(repo, "add", "slow.py")
    for note in ("必須のチェック", "次のコミット"):
        git(repo, "commit", "-qa", "--allow-empty", "-m", note)
    git(repo, "push", "-q")
    return repo


def test_設計に関わらない検査が落ちたら_AI_に直させずに再実行し_通ればマージする(main: Path) -> None:
    hub = Hub(main, 1, TIMEOUT)
    outside = Drawn(main, hub)
    data = _drive(main, outside)
    assert (outside.repairs, len(hub.posts), data["repairs"]) == (0, 1, 0), data["reason"]
    assert data["status"] == "done" and len(outside.heads) == 2 and outside.heads[0] == outside.heads[1]
    assert drawing(outside.prompts[0]) and data["ci_reruns"][0]["checks"] == ["test"]


@pytest.mark.parametrize(
    ("base", "said"),
    [
        (("failure",), "でも落ちている"),
        (("success", "failure"), "時々落ちる検査とみる"),
        ((None, "failure"), "でも落ちている"),  # 先頭の CI が終わっていなければ、前のコミットを読む
        ((None, None), "見分けられない"),
    ],
)
def test_再実行しても落ちたら_マージ先の結果と比べ_検査の名前を理由に書いて止まる(
    main: Path, base: tuple[Optional[str], ...], said: str
) -> None:
    hub = Hub(main, None, TIMEOUT, (*base, *(None,) * 10))
    outside = Drawn(main, hub)
    data = _drive(main, outside)
    assert (data["status"], data["step"], outside.repairs) == ("stopped", "merge", 0)
    assert len(hub.posts) == int(limits.value(ci_rerun.LIMIT, "attempts"))
    assert "検査 test: " in data["reason"] and said in data["reason"]


def test_設計のファイルに関わる検査が落ちたら_AI_が直してマージする(main: Path) -> None:
    hub = Hub(main, None, DOC)
    outside = Drawn(main, hub, ("docs/list.md",), fixed=True)
    data = _drive(main, outside)
    assert (outside.repairs, hub.posts, data["repairs"]) == (1, [], 1), data["reason"]
    assert data["status"] == "done" and out_of_scope.KEY not in data


def test_AI_の直しが設計の外に及んだら_元に戻して中身を本文に残し_再実行する(main: Path) -> None:
    hub = Hub(main, 1, DOC)
    outside = Drawn(main, hub, ("slow.py", "tests/new.py"))
    data = _drive(main, outside)
    assert (outside.repairs, len(hub.posts), data["repairs"]) == (1, 1, 0), data["reason"]
    assert outside.heads[0] == outside.heads[1]  # 範囲外の変更をコミットしない
    section = outside.github.body.partition(design_ci.HEADING)[2]
    assert all(word in section for word in ("待ち時間を延ばした", "`slow.py`", "`tests/new.py`"))
    [row] = data[out_of_scope.KEY]
    assert row["where"] == "slow.py, tests/new.py"


class _Job(SimpleNamespace):
    def say(self, text: str) -> None:
        pass

    def save(self, **fields: Any) -> None:
        self.data.update(fields)

    def changed_since(self) -> str:
        return "HEAD"


def _job(main: Path, drawing_only: bool = True) -> Any:
    notes: list[str] = []
    outside = SimpleNamespace(note_in_issue=lambda number, heading, text: notes.append(text))
    return _Job(tree=main, number=7, outside=outside, notes=notes, data={design_ahead.DRAWING: drawing_only})


def test_手元の検査の失敗に範囲外の直しが必要なら_元に戻して止まる(main: Path) -> None:
    job = _job(main)
    (main / "slow.py").write_text("直し\n")
    with pytest.raises(Failed, match="slow.py"):
        design_ci.put_back(job, frozenset(), "直した", "## make lint\nだめ")
    assert (main / "slow.py").read_text() == "元\n" and job.notes


def test_merge_queue_の_CI_の失敗でも_範囲外の直しを元に戻して再実行の理由を返す(main: Path) -> None:
    (main / "slow.py").write_text("直し\n")
    assert "slow.py" in str(design_ci.put_back(_job(main), frozenset(), "直した", f"{QUEUE_FALLEN} #70 が外れた"))


def test_直す前から変わっていた設計の外のファイルは戻さず_今までの守りに任せる(main: Path) -> None:
    job = _job(main)
    (main / "slow.py").write_text("実装\n")
    before = design_ci.outside_now(job)
    assert "slow.py" in before and design_ci.put_back(job, before, "直した", TIMEOUT) is None
    assert (main / "slow.py").read_text() == "実装\n"


def test_まだ_push_していない先頭では_再実行を頼まずに_push_へ進む(main: Path) -> None:
    job = _job(main)
    git(main, "commit", "-q", "--allow-empty", "-m", "マージ先のマージ")
    job.data.update(remote="origin", branch="main")
    assert design_ci.skip_repair(job, TIMEOUT) and job.data["ci_rerun"] is None


def test_設計だけの回でなければ_CI_の失敗を今までどおり_AI_に直させる(main: Path) -> None:
    job = _job(main, drawing_only=False)
    (main / "slow.py").write_text("直し\n")
    assert not design_ci.skip_repair(job, TIMEOUT) and design_ci.put_back(job, frozenset(), "直した", TIMEOUT) is None
    assert (main / "slow.py").read_text() == "直し\n"
