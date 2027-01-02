"""マージの衝突を解いた後に、自分の変更の中身が変わったときだけ文書を書き直す（#8129）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import flow
from ndf.domains.run.outside import Answer, Behind, Failed

from .conftest import git
from .test_run import drive
from .test_run_docs_after_review import Writes, docs_repo  # noqa: F401

BASE = "from x import a, b\n\ndef one():\n    return 1\n"
MINE = "from x import a, b, mine\n\ndef one():\n    return 1\n\ndef two():\n    return mine\n"
THEIRS = "from x import a, b, other\n\ndef one():\n    return 1\n\ndef three():\n    return other\n"
BOTH = "from x import a, b, other, mine\n\ndef one():\n    return 1\n\ndef three():\n    return other\n\ndef two():\n    return mine\n"


class Collides(Writes):
    """実装は `mine` を書く。PR を出すときに `theirs` がマージ先へ入り、マージの衝突を直す AI が `resolved` に解く。"""

    def __init__(self, main: Path, mine: bytes, theirs: bytes, resolved: bytes) -> None:
        super().__init__(main)
        self.mine, self.theirs, self.resolved = mine, theirs, resolved
        self.merge_errors = [Behind("マージ先より古い")]

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        if self.calls[-1] == "build":
            (worktree / "a.txt").write_bytes(self.mine)
        elif self.calls[-1] == "fix":
            (worktree / "a.txt").write_bytes(self.resolved)
        return answer

    def create_pr(self, *args: Any, **kwargs: Any) -> int:
        if "pr" not in self.calls:
            push_base(self.main, self.theirs)
        return super().create_pr(*args, **kwargs)


def push_base(main: Path, text: bytes) -> None:
    (main / "a.txt").write_bytes(text)
    git(main, "commit", "-qam", "マージ先の変更")
    git(main, "push", "-q")


def docs_written(main: Path, base: bytes, mine: bytes, theirs: bytes, resolved: bytes) -> int:
    push_base(main, base)
    outside = Collides(main, mine, theirs, resolved)
    data = drive(main, outside)
    assert (data["status"], data["conflicts"]) == ("done", 1), data["reason"]
    return outside.calls.count("docs")


@pytest.mark.parametrize(
    ("base", "mine", "theirs", "resolved"),
    [
        pytest.param(BASE, MINE, THEIRS, BOTH, id="同じ行と同じ所へ両方が足した"),
        pytest.param(BASE, MINE, THEIRS, BOTH.replace("other, mine", "mine, other"), id="並べる順だけが違う"),
        pytest.param("a = f(1, 2)\n", "a = f(1, 3)\n", "a = g(1, 2)\n", "a = g(1, 3)\n", id="同じ行の別の所を変えた"),
    ],
)
def test_衝突を解いても自分の変更の中身が同じなら_文書の_AI_を呼ばない(
    docs_repo: Path,  # noqa: F811
    base: str,
    mine: str,
    theirs: str,
    resolved: str,
) -> None:
    assert docs_written(docs_repo, base.encode(), mine.encode(), theirs.encode(), resolved.encode()) == 1


@pytest.mark.parametrize(
    "resolved",
    [
        pytest.param(BOTH.replace("return mine", "return mine + 1"), id="自分の足した行を書き換えた"),
        pytest.param(THEIRS.replace("other\n\ndef one", "other, mine\n\ndef one"), id="自分の変更の一部を捨てた"),
        pytest.param(BOTH.replace("other, mine", "mine"), id="相手の変更を捨てた"),
        pytest.param(BOTH.replace("    return mine", "  return mine"), id="字下げを変えた"),
    ],
)
def test_衝突の解き方で自分の変更の中身が変わったら_文書の_AI_を呼ぶ(docs_repo: Path, resolved: str) -> None:  # noqa: F811
    assert docs_written(docs_repo, BASE.encode(), MINE.encode(), THEIRS.encode(), resolved.encode()) == 2


@pytest.mark.parametrize(
    ("base", "mine", "theirs", "resolved"),
    [
        pytest.param(b"t = 1\n", b"t = 2\n", b"t = 3\n", b"t = 2\n", id="同じ値を両方が書き換えた"),
        pytest.param(b"a, b\n", b"a\n", b"a, c\n", b"a\n", id="自分が消した語を相手が書き換えた"),
    ],
)
def test_自分の変更の中身が同じか見分けられなければ_文書の_AI_を呼ぶ(
    docs_repo: Path,  # noqa: F811
    base: bytes,
    mine: bytes,
    theirs: bytes,
    resolved: bytes,
) -> None:
    assert docs_written(docs_repo, base, mine, theirs, resolved) == 2


def test_比べるものの無い前のバージョンの記録からは_文書の_AI_を呼ぶ(docs_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    save = flow.Job.save

    def old_save(self: flow.Job, **values: Any) -> None:
        state = values.get("docs_state")
        if state is not None:
            values["docs_state"] = {k: v for k, v in state.items() if k not in ("base", "tree")}
        save(self, **values)

    monkeypatch.setattr(flow.Job, "save", old_save)
    assert docs_written(docs_repo, BASE.encode(), MINE.encode(), THEIRS.encode(), BOTH.encode()) == 2


def test_マージ先が進まずに同じ語の変更を別の行へ移したら_文書の_AI_を呼ぶ(docs_repo: Path) -> None:  # noqa: F811
    """語の増減だけを比べると同じに見える、CI の失敗の直し。"""
    push_base(docs_repo, b"a = 1\nb = 1\n")
    outside = Writes(docs_repo)
    outside.merge_errors = [Failed("CI が落ちた", "## code: failure\nログ")]
    ask = outside.ask

    def moved(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        answer = ask(prompt, worktree, step, env)
        texts = {"build": "a = 2\nb = 1\n", "fix": "a = 1\nb = 2\n"}
        if outside.calls[-1] in texts:
            (worktree / "a.txt").write_text(texts[outside.calls[-1]])
        return answer

    outside.ask = moved  # type: ignore[method-assign]
    assert (drive(docs_repo, outside)["status"], outside.calls.count("docs")) == ("done", 2)
