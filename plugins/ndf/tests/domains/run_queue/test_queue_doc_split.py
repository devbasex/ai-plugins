"""`ndf supervisor` が、衝突しやすい文書を断片へ切り替える Issue を作る（#6837）。文書は一時のリポジトリの git の履歴と、`ndf run` の衝突の記録から
選ぶ。起票と PR の数は偽物の外の口（`World`）で見る。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.contracts import limits
from ndf.domains.queue import doc_split, doc_split_world, plan, shape
from ndf.domains.queue.scope import INSIDE
from ndf.domains.queue.world import World

from .test_queue_filed import _labeled
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

DESIGN = "docs/app/design.md"
TEXT = "# 設計\n\n始めの段落。\n\n終わりの段落。\n"
CLASHED = int(limits.value(doc_split_world.POLICY, "conflicts"))
PULLS = int(limits.value(doc_split_world.POLICY, "pulls"))
PENDING = int(limits.value(doc_split_world.POLICY, "pending"))
MOST = int(limits.value(doc_split_world.POLICY, "count"))


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def _records(*paths: str, runs: int = CLASHED, days: float = 1) -> dict[int, dict[str, Any]]:
    """`paths` が `runs` 件の Issue で衝突した `ndf run` の記録（衝突の無い前のバージョンの記録も 1 件混ぜる）。"""
    return {0: {"issue": 0}, **{n + 1: {"conflicted": [{"at": _ago(days), "files": list(paths)}]} for n in range(runs)}}


def _write(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "-qm", "変更", identity=True)


def _project(setting: Optional[dict[str, Any]] = None, **workflow: Any) -> dict[str, str]:
    body = {**({} if setting is None else {"split_docs": setting}), **workflow}
    return {".ndf/project.json": json.dumps({"version": 1, "workflow": body})}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """設定を持たず、文書 1 本のあるリポジトリ。"""
    place = tmp_path / "repo"
    place.mkdir()
    git_sandbox.sh(place, "init", "-q", "-b", "main")
    _write(place, {DESIGN: TEXT})
    return place


def _look(repo: Path, records: dict[int, dict[str, Any]]) -> doc_split_world.SplitLook:
    return doc_split_world.look_docs(repo, "main", git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True), records)


class Splitting(Fake):
    """一時のリポジトリの文書を見る外の口。起票した Issue の本文と、開いている PR の数を持つ。"""

    def __init__(self, repo: Path, records: dict[int, dict[str, Any]], answers: Optional[list[dict[str, Any]]] = None) -> None:
        super().__init__(answers or [answer()])
        self.repo, self.records, self.pulls, self.bodies = repo, records, 0, list[str]()

    def split_look(self, main: str) -> doc_split_world.SplitLook:
        return _look(self.repo, self.records)

    def titled_open(self, main: str, head: str) -> Optional[int]:
        number = 899 + len(self.bodies)
        return number if self.bodies and number not in self.closed else None

    def open_pull_count(self, main: str) -> int:
        return self.pulls

    def umbrella(self, main: str, title: str, body: str) -> int:
        self.bodies.append(body)
        return super().umbrella(main, title, body) + len(self.bodies) - 1


def _observe(world: Splitting, entry: dict[str, Any]) -> list[str]:
    """間隔がたった後の 1 回の見回り。"""
    if entry[doc_split.DOC_SPLIT] is not None:
        entry[doc_split.DOC_SPLIT]["at"] = _ago(1)
    return doc_split.observe_split(world, MAIN, entry)  # type: ignore[arg-type]


# --- Issue を作る・作らない ----------------------------------


def test_設定の無いリポジトリに対象の文書があれば_Issue_を_1_件だけ作り_もう一度見ても増えない(repo: Path) -> None:
    world, entry = Splitting(repo, _records(DESIGN)), shape.new_entry()
    assert len(_observe(world, entry)) == 1
    assert f"| `{DESIGN}` |" in world.bodies[0]
    assert _observe(world, entry) == []
    world.closed.add(900)  # 切り替えずに閉じた Issue の文書は、繰り返し起票しない
    assert _observe(world, entry) == []
    assert len(world.bodies) == 1


def test_間隔がたつまでは見直さない(repo: Path) -> None:
    world, entry = Splitting(repo, {}), shape.new_entry()
    _observe(world, entry)
    world.records = _records(DESIGN)
    assert doc_split.observe_split(world, MAIN, entry) == []  # type: ignore[arg-type]
    assert world.bodies == []


@pytest.mark.parametrize("setting", [{"enabled": False}, {"exclude": [DESIGN]}, {"exclude": ["docs/app/**"]}])
def test_切った設定と文書ごとに外した設定では_Issue_を作らず理由を残す(repo: Path, setting: dict[str, Any]) -> None:
    _write(repo, _project(setting))
    world, entry = Splitting(repo, _records(DESIGN)), shape.new_entry()
    assert _observe(world, entry) == []
    assert world.bodies == []
    assert "split_docs" in entry[doc_split.DOC_SPLIT]["said"]


def test_設定の形が違えば作らずに理由を残す(repo: Path) -> None:
    _write(repo, _project({"enabled": "no"}))
    world, entry = Splitting(repo, _records(DESIGN)), shape.new_entry()
    assert _observe(world, entry) == []
    assert world.bodies == [] and "enabled" in entry[doc_split.DOC_SPLIT]["said"]


def test_マージ待ちの_PR_が多い間は作らず_減れば作る(repo: Path) -> None:
    world, entry = Splitting(repo, _records(DESIGN)), shape.new_entry()
    world.pulls = PENDING + 1
    assert _observe(world, entry) == []
    assert world.bodies == []
    world.pulls = PENDING
    _observe(world, entry)
    assert len(world.bodies) == 1


def test_中断の間は見ない(repo: Path) -> None:
    world, entry = Splitting(repo, _records(DESIGN)), shape.new_entry()
    assert doc_split.observe_split(world, MAIN, entry, paused=True) == []  # type: ignore[arg-type]
    assert world.bodies == []


def test_1_つの_Issue_に載せる文書は上限までで_残りと後から衝突が増えた文書は次の_Issue_に載る(repo: Path) -> None:
    docs = [f"docs/app/d{n}.md" for n in range(MOST + 1)]
    _write(repo, {d: TEXT for d in docs})
    world, entry = Splitting(repo, _records(*docs)), shape.new_entry()
    _observe(world, entry)
    assert [d in world.bodies[0] for d in docs] == [True] * MOST + [False]
    world.closed.add(900)
    world.records = _records(*docs, DESIGN)
    _observe(world, entry)
    assert docs[-1] in world.bodies[1] and DESIGN in world.bodies[1] and docs[0] not in world.bodies[1]


def test_計画の周で作った_Issue_は流してよい範囲に入って流れ_計画に結果が出る(repo: Path, tmp_path: Path) -> None:
    world = Splitting(repo, _records(DESIGN), [answer(queue=[900]), answer()])
    labels = _labeled(world)
    entry = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]
    assert labels == {900: {"nd-factory-needs"}} and 900 in entry[INSIDE]
    assert 900 in entry["queue"] or 900 in entry["running"]  # 判断がほかの Issue と同じく待機へ入れる
    assert "#900" in entry[doc_split.DOC_SPLIT]["said"]


def test_対応の項目として行わないと記録してあれば作らない(repo: Path) -> None:
    row = {"state": "declined", "reason": "文書を 1 人だけが書く", "ndf_version": "12.4.49"}
    _write(repo, {".ndf/upgrades.json": json.dumps({"version": 1, "items": {doc_split_world.UPGRADE: row}})})
    world, entry = Splitting(repo, _records(DESIGN)), shape.new_entry()
    assert _observe(world, entry) == []
    assert world.bodies == [] and "split-docs" in entry[doc_split.DOC_SPLIT]["said"]


# --- 対象を選ぶ ----------------------------------


def test_多くの_PR_が変えた文書を選び_本数に届かない文書は選ばない(repo: Path) -> None:
    _write(repo, {"docs/app/日本語.md": TEXT, "docs/app/few.md": TEXT})
    for n in range(PULLS - 1):
        _write(repo, {"docs/app/日本語.md": f"{TEXT}\n{n}\n", **({} if n == 0 else {"docs/app/few.md": f"{TEXT}\n{n}\n"})})
    assert [(t.path, t.pulls) for t in _look(repo, {}).targets] == [("docs/app/日本語.md", PULLS)]


@pytest.mark.parametrize("records", [_records(DESIGN, runs=CLASHED - 1), _records(DESIGN, days=30)])
def test_衝突した_Issue_が少ないか古ければ選ばない(repo: Path, records: dict[int, dict[str, Any]]) -> None:
    assert _look(repo, records).targets == []


@pytest.mark.parametrize(
    ("path", "files"),
    [
        ("README.md", {"README.md": TEXT}),
        ("plugins/a/skills/b/SKILL.md", {"plugins/a/skills/b/SKILL.md": TEXT}),
        ("docs/app/CHANGELOG.md", {"docs/app/CHANGELOG.md": TEXT}),
        ("docs/guide.md", {"docs/guide.md": TEXT}),
        ("src/notes.md", {"src/notes.md": TEXT}),  # 断片の保存先が無い
        ("docs/app/gap.md", {"docs/app/gap.md": "# 題\n\n\n段落。\n"}),  # 組み立て直すと元と違う
        ("docs/app/done.md", {"docs/app/done.md": TEXT, "docs/app/fragments/done/00100.md": "# 設計\n"}),
        ("docs/app/made.md", {"docs/app/made.md": TEXT, **_project(regenerate=[{"paths": ["docs/app/made.md"], "command": "make"}])}),
    ],
)
def test_切り替えない文書は理由とともに残る(repo: Path, path: str, files: dict[str, str]) -> None:
    _write(repo, files)
    look = _look(repo, _records(path))
    assert look.targets == []
    assert [(p, bool(why)) for p, why in look.passed] == [(path, True)]


def test_追跡しない文書は済んでいるので数えない(repo: Path) -> None:
    git_sandbox.sh(repo, "rm", "-q", "--cached", DESIGN)
    _write(repo, {".gitignore": f"{DESIGN}\n"})
    look = _look(repo, _records(DESIGN))
    assert (look.targets, look.passed) == ([], [])


GLOSSARY = {"source": "docs/app/words.json", "document": "docs/app/words.md"}


@pytest.mark.parametrize(
    ("settings", "workflow", "hows"),
    [
        (GLOSSARY, {}, {doc_split_world.TERMS, doc_split_world.ASSEMBLE}),
        ({**GLOSSARY, "terms_dir": "docs/app/terms"}, {"assembled_docs": "release"}, set()),
    ],
)
def test_用語集は語の断片の保存先とまとめの文書の置き方で切り替える(
    repo: Path, settings: dict[str, Any], workflow: dict[str, Any], hows: set[str]
) -> None:
    _write(
        repo, {"docs/app/words.json": "{}\n", "docs/app/words.md": TEXT, ".ndf/glossary.json": json.dumps(settings), **_project(**workflow)}
    )
    look = _look(repo, _records("docs/app/words.json", "docs/app/words.md"))
    assert {t.how for t in look.targets} == hows


# NOTE: 現状固定。`look_docs` の構造を直す前に、載せる順と、変えないまとめの文書の置き方を固定する（#6870）。
def test_現状固定_衝突した_Issue_の多い順に_同じならパスの順に選ぶ(repo: Path) -> None:
    _write(repo, {f"docs/app/{n}.md": TEXT for n in "abc"})
    records = _records("docs/app/b.md", "docs/app/a.md", "docs/app/c.md")
    records[99] = {"conflicted": [{"at": _ago(1), "files": ["docs/app/c.md"]}]}
    look = _look(repo, records)
    assert [(t.path, t.conflicts) for t in look.targets] == [
        ("docs/app/c.md", CLASHED + 1),
        ("docs/app/a.md", CLASHED),
        ("docs/app/b.md", CLASHED),
    ]


@pytest.mark.parametrize(
    ("files", "keep"),
    [
        ({}, None),
        ({"docs/fragments/x/00100.md": TEXT, "src/app/fragments/00100.md": TEXT}, None),  # 断片の保存先でない
        ({"docs/app/fragments/x/00100.md": TEXT}, "untracked"),
        (_project(assembled_docs="release"), "release"),
        (_project({"enabled": False}, assembled_docs="release"), None),
    ],
)
def test_現状固定_置き方を選んであるか断片が既にあれば_その置き方を変えない(repo: Path, files: dict[str, str], keep: Optional[str]) -> None:
    if files:
        _write(repo, files)
    assert _look(repo, {}).keep == keep


# --- 外の口 ----------------------------------


def test_開いている切り替えの_Issue_と開いている_PR_の数を_GitHub_の一覧から読む(monkeypatch: pytest.MonkeyPatch) -> None:
    def row(number: int, kind: str, title: str) -> dict[str, Any]:
        return {"number": number, "title": title, "html_url": f"https://github.com/o/r/{kind}/{number}", "user": {"login": "a"}}

    rows = [row(1, "issues", "別の Issue"), row(2, "pull", f"{doc_split_world.TITLE_HEAD}{DESIGN}")]
    world = World(1)
    issues = SimpleNamespace(trust_source=lambda: None, open_rows=lambda: rows)
    monkeypatch.setattr(world, "_issues", lambda main: issues)
    monkeypatch.setattr(world, "_open_rows", lambda main, found: rows)
    monkeypatch.setattr(world, "_hub", lambda main: None)
    monkeypatch.setattr(world, "limits", lambda main: {})
    monkeypatch.setattr(doc_split_world.authors, "reusable", lambda hub, bounds: lambda found: True)
    monkeypatch.setattr(doc_split_world.GitHubIssues, "of", lambda hub: issues)
    assert (world.titled_open(MAIN, doc_split_world.TITLE_HEAD), world.open_pull_count(MAIN)) == (None, 1)
    rows.append(row(3, "issues", f"{doc_split_world.TITLE_HEAD}{DESIGN}"))
    assert (world.titled_open(MAIN, doc_split_world.TITLE_HEAD), world.open_pull_count(MAIN)) == (3, 1)
