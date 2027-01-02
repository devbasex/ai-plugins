"""棚卸しが、依存の更新の PR の扱いを AI を呼ばずに規則で決める（#8175）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import stocktake_pulls as sp
from ndf.domains.queue import stocktake_run
from ndf.domains.run.ai import Failed

from .test_queue_stocktake_pulls import PullHub, _child, decide, pull
from .test_queue_take_ready import OTHER, git_main  # noqa: F401 fixture も持ち込む

CI, DOCS = ".github/workflows/ci.yml", ".github/workflows/docs.yml"
NOW = "steps:\n  - uses: actions/setup-node@abc # v7.1.0\n  - run: npm ci\n"


def _patch(before: str, after: str) -> str:
    lines = (f"-  - uses: actions/setup-node@abc # v{before}", f"+  - uses: actions/setup-node@def # v{after}")
    return "\n".join(["@@ -1,3 +1,3 @@", " steps:", *lines, "   - run: npm ci"])


def bump(
    number: int, after: str = "7.2.0", *held: int, before: str = "7.1.0", files: tuple[str, ...] = (CI,), **more: Any
) -> dict[str, Any]:
    """Dependabot の PR。担当者 `held`。本文は実物の先頭の形。"""
    body = f"Bumps [actions/setup-node](https://github.com/actions/setup-node) from {before} to {after}.\n<details>\n<summary>Release notes</summary>"
    changes = [{"filename": f, "patch": _patch(before, after)} for f in files]
    return pull(number, *held, login="dependabot[bot]", role="NONE", **{"body": body, "changes": changes, **more})


def table(*rows: str) -> str:
    """Renovate の本文（実物の先頭の形）。"""
    head = "> [!IMPORTANT]\n> お知らせ\n\nThis PR contains the following updates:\n\n| Package | Update | Change |\n|---|---|---|\n"
    return head + "\n".join(rows) + "\n\n---\n\n### Release Notes\n"


def renovate(number: int, *rows: str) -> dict[str, Any]:
    patch = '@@ -1,3 +1,3 @@\n {\n-  "tag": "ndf--v14.0.0"\n+  "tag": "ndf--v14.0.1"\n }'
    return pull(number, login="renovate[bot]", role="NONE", body=table(*rows), changes=[{"filename": "help-page.json", "patch": patch}])


HELP = "| [ndf-help-docs](https://redirect.github.com/o/x) | patch | `ndf--v14.0.0` → `ndf--v14.0.1` |"
GROUPED = "Bumps the actions group with 2 updates:\n\nUpdates `actions/setup-node` from 7.1.0 to 7.2.0\n"


@pytest.fixture
def flow(git_main: Path, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    """PR の扱いを 1 回決めて反映し、AI へ渡った指示・結果・GitHub を返す。AI は `by_ai` の PR を `ask` と回答する。"""

    def run(*pulls: dict[str, Any], by_ai: tuple[int, ...] = (), is_broken: bool = False) -> tuple[list[str], sp.Settled, PullHub]:
        hub = PullHub(list(pulls))
        hub.texts = {CI: NOW, DOCS: NOW, "help-page.json": '{\n  "tag": "ndf--v14.0.0"\n}\n'}
        asked = _child(monkeypatch, hub, [decide(n, sp.ASK) for n in by_ai])

        def broken(*_args: Any) -> Any:
            raise Failed("時間切れ")

        if is_broken:
            monkeypatch.setattr(stocktake_run, "call_ai", broken)
        return asked, stocktake_run.pulls_of(git_main, None, None)(), hub

    return run


def _actions(got: sp.Settled) -> dict[int, str]:
    assert all(r["error"] is None for r in got.rows)
    return {r["pr"]: r["action"] for r in got.rows}


def test_依存の更新の_PR_は_AI_を呼ばずに_名前とバージョンとファイルを理由にして進める(flow: Any) -> None:
    asked, got, _hub = flow(bump(70), renovate(71, HELP))
    assert (asked, got.note, _actions(got)) == ([], None, {70: sp.PROCEED, 71: sp.PROCEED})
    assert all(word in got.rows[0]["reason"] for word in ("actions/setup-node", "7.1.0", "7.2.0", CI))
    assert all(word in got.rows[1]["reason"] for word in ("ndf-help-docs", "ndf--v14.0.0", "ndf--v14.0.1", "help-page.json"))


def test_規則で決まらない_PR_だけを_AI_に渡す(flow: Any) -> None:
    asked, got, _hub = flow(bump(70), pull(71), by_ai=(71,))
    assert _actions(got) == {70: sp.PROCEED, 71: sp.ASK}
    assert '"pr": 71' in asked[0] and '"pr": 70' not in asked[0]


def test_AI_が失敗しても_規則で決めた扱いは反映し_理由を知らせる(flow: Any) -> None:
    _asked, got, _hub = flow(bump(70), pull(71), is_broken=True)
    assert _actions(got) == {70: sp.PROCEED} and "時間切れ" in str(got.note)


@pytest.mark.parametrize(
    "one",
    [
        pytest.param(bump(70, body=GROUPED), id="まとめた更新は名前を 1 つに読めない"),
        pytest.param(renovate(70, HELP, "| [other](https://x) | major | `1` → `2` |"), id="表に依存が 2 つある"),
        pytest.param(renovate(70, "| [ndf-help-docs](https://x) | pinDigest | → `abc` |"), id="前のバージョンが無い"),
        pytest.param(bump(70, changes=[]), id="変えたファイルが無い"),
        pytest.param(bump(70, changes=[{"filename": CI}]), id="差分を GitHub が返さない"),
        pytest.param(bump(70, changes=[{"filename": CI, "patch": _patch("7.1.0", "8.0.0")}]), id="差分が本文と違う"),
        pytest.param(bump(70, before="7.0.0"), id="今の main は別のバージョン"),
        pytest.param(bump(70, draft=True), id="下書き"),
        pytest.param(bump(70, user={"login": "writer", "id": 5, "type": "User"}, author_association="MEMBER"), id="人の PR"),
    ],
)
def test_読み取れないか_規則に当たらない_PR_は_AI_に渡す(flow: Any, one: dict[str, Any]) -> None:
    asked, got, _hub = flow(one, by_ai=(70,))
    assert (len(asked), _actions(got)) == (1, {70: sp.ASK})


def test_前のバージョンを消さないファイルは見ずに_残りのファイルで決める(flow: Any) -> None:
    other = {"patch": "@@ -1 +1 @@\n-a\n+b"}
    found = bump(70, changes=[{"filename": "a.txt", **other}, {"filename": CI, "patch": _patch("7.1.0", "7.2.0")}])
    asked, got, _hub = flow(found, bump(71, changes=[{"filename": "b.txt", **other}]), by_ai=(71,))
    assert (len(asked), _actions(got)) == (1, {70: sp.PROCEED, 71: sp.ASK})


def test_重なった更新は新しいバージョンだけを進め_古い方を新しい方の番号を書いて閉じる(flow: Any) -> None:
    asked, got, hub = flow(bump(70, "7.9.0"), bump(71, "7.10.0"), bump(72, "7.2.0"))
    assert (asked, _actions(got)) == ([], {70: sp.CLOSE, 71: sp.PROCEED, 72: sp.CLOSE})
    comments = {path: payload["body"] for _method, path, payload in hub.written if path.endswith("/comments")}
    assert list(comments) == ["issues/70/comments", "issues/72/comments"] and all("#71" in c for c in comments.values())
    assert [path for method, path, _payload in hub.written if method == "PATCH"] == ["pulls/70", "pulls/72"]


def test_変えるファイルが違う更新は_重なりとせず閉じない(flow: Any) -> None:
    asked, got, _hub = flow(bump(70), bump(71, "7.3.0", files=(DOCS,)))
    assert (asked, _actions(got)) == ([], {70: sp.PROCEED, 71: sp.PROCEED})


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(bump(71, "7.3.0", files=(CI, DOCS)), id="ファイルの一部だけが重なる"),
        pytest.param(bump(71), id="同じバージョン"),
        pytest.param(bump(71, "8.0.0-rc.1"), id="新しさを比べられない"),
        pytest.param(bump(71, body=GROUPED), id="同じファイルを変える_読めない更新"),
    ],
)
def test_どちらを残すか決まらない重なりは_どちらも_AI_に渡す(flow: Any, other: dict[str, Any]) -> None:
    asked, got, hub = flow(bump(70), other, by_ai=(70, 71))
    assert (len(asked), _actions(got), hub.written) == (1, {70: sp.ASK, 71: sp.ASK}, [])


def test_棚卸しが扱わない_PR_が同じ更新をしていれば_規則で決めない(flow: Any) -> None:
    asked, got, _hub = flow(bump(70), bump(71, "7.3.0", OTHER), by_ai=(70,))  # #71 はほかの人の担当
    assert (len(asked), _actions(got)) == (1, {70: sp.ASK})
