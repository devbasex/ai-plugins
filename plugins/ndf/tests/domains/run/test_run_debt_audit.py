"""負債の全体の測り（#6153）: 前に測ってから変わっていない所も含めて測り、今の値が上限を超えた所を 1 回に直す量ずつ起票する。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.domains.queue import debt_run
from ndf.domains.queue.world import World
from ndf.domains.release import ndf_settings
from ndf.domains.run import codemetrics as cm
from ndf.domains.run import debt, debt_audit, debt_places
from ndf.domains.run.issues import GitHubIssues

from . import test_run_release
from .test_run_release import OLD_DEBT, _debt_over_the_limit, _write

made = test_run_release.made
BOUNDS = ndf_settings.DEBT_DEFAULTS


def _function(name: str, complexity: int = 5, lines: int = 20) -> cm.Function:
    return cm.Function("src/a.ts", name, 3, complexity, lines)


class Issues:
    """偽の Issue の管理先。番号ごとの行とコメントを持つ。"""

    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[str]] = {}

    def ref(self, number: int) -> str:
        return f"#{number}"

    def is_mine(self, _row: Any) -> bool:
        return True

    def open_rows(self) -> list[dict[str, Any]]:
        return [r for r in self.rows.values() if r["state"] == "open"]

    def rows_of(self, numbers: Sequence[int]) -> dict[int, dict[str, Any]]:
        return {n: self.rows[n] for n in numbers if n in self.rows}

    def create(self, title: str, text: str) -> dict[str, Any]:
        number = 100 + len(self.rows)
        self.rows[number] = {
            "number": number,
            "title": title,
            "body": text,
            "state": "open",
            "state_reason": None,
            "html_url": f"https://example.invalid/issues/{number}",
        }
        return self.rows[number]

    def comment(self, number: int, text: str) -> None:
        self.comments.setdefault(number, []).append(text)

    def close(self, number: int, reason: str = "completed") -> None:
        self.rows[number].update(state="closed", state_reason=reason)


class Repo:
    """測りの値を差し替えられる、偽のリポジトリ。"""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch, **bounds: int) -> None:
        self.issues, self.folder, self.bounds = Issues(), folder, {**BOUNDS, **bounds}
        self.found = cm.Snapshot()
        monkeypatch.setattr(debt, "snapshot", lambda *_: self.found)

    def audit(self) -> debt_audit.Outcome:
        scope = debt_audit.Scope(None, "0f9e8d7c6b5a4321", "main", self.bounds, self.folder)  # type: ignore[arg-type]
        return debt_audit.audit(self.issues, scope)  # type: ignore[arg-type]

    @property
    def ledger(self) -> debt_audit.Ledger:
        found = debt_audit.read(self.folder)
        assert found is not None
        return found


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repo:
    return Repo(tmp_path, monkeypatch, max_places=1)


# --- 上限と効果と 1 回に直す量 ----------------------------------


@pytest.mark.parametrize(
    ("found", "keys"),
    [
        (cm.Snapshot(functions=(_function("at", 15, 100), _function("complex", 16))), ["function:src/a.ts#complex"]),
        (cm.Snapshot(functions=(_function("long", 1, 101),)), ["function:src/a.ts#long"]),
        (cm.Snapshot(block_places=(cm.Clone(10, (("a", 1, 10), ("b", 1, 10))),)), []),
        (cm.Snapshot(block_places=(cm.Clone(6, (("a", 1, 6), ("b", 1, 6), ("c", 1, 6))),)), ["duplicate:a|b|c"]),
        (cm.Snapshot(clones=(cm.Clone(11, (("b", 1, 11), ("a", 1, 11))),)), ["duplicate:a|b"]),
        (cm.Snapshot(unused=tuple(cm.Named(("a.py",), f"f{i}") for i in range(2))), []),
        (cm.Snapshot(unused=tuple(cm.Named(("a.py",), f"f{i}") for i in range(3))), ["unused:a.py"]),
    ],
)
def test_複雑度_関数の長さ_重複_使われないコードの今の値が既定の上限を超えた所だけを数える(found: cm.Snapshot, keys: list[str]) -> None:
    assert [p.key for p in debt_places.exceeding(found, BOUNDS)] == keys


def test_自前の塊と_jscpd_が同じ行を見つけたら_1_か所と数える() -> None:
    same = cm.Snapshot(block_places=(cm.Clone(12, (("a", 1, 12), ("b", 1, 12))),), clones=(cm.Clone(14, (("a", 1, 14), ("b", 1, 14))),))
    (place,) = debt_places.exceeding(same, BOUNDS)
    assert place.effect == pytest.approx(1.4)


def test_上限の何倍かの大きい順に並べる() -> None:
    found = cm.Snapshot(
        functions=(_function("complex", 30), _function("long", 1, 800)),  # 2 倍と 8 倍
        unused=tuple(cm.Named(("a.py",), f"f{i}") for i in range(8)),  # 4 倍
    )
    assert [p.key for p in debt_places.exceeding(found, BOUNDS)] == ["function:src/a.ts#long", "unused:a.py", "function:src/a.ts#complex"]


@pytest.mark.parametrize(
    ("lines", "count"),
    [([20] * 12, 10), ([300, 300, 1], 2), ([1689, 20], 1)],  # か所の上限・行数の上限・1 か所で行数の上限を超える
)
def test_1_回に直す量は_10_か所か_600_行まで(lines: list[int], count: int) -> None:
    places = [debt_places.Place(str(i), 1.0, n, "") for i, n in enumerate(lines)]
    assert debt_places.pick(places, BOUNDS) == places[:count]


# --- 起票と続き ----------------------------------


def test_1_件が終わると残りから次の_1_件を起票し_上限を下回るまで続く(repo: Repo) -> None:
    big, small = _function("big", 45), _function("small", 30)
    repo.found = cm.Snapshot(functions=(small, big))
    repo.audit()
    assert repo.audit().filed == ""  # 開いている間は、次の 1 件も同じ所の 2 件目も作らない
    assert "`big`" in repo.issues.rows[100]["body"] and "`small`" not in repo.issues.rows[100]["body"]
    repo.issues.close(100)
    repo.found = cm.Snapshot(functions=(small,))
    repo.audit()
    assert "`small`" in repo.issues.rows[101]["body"]
    repo.issues.close(101)
    repo.found = cm.Snapshot()
    assert repo.audit().filed == "" and len(repo.issues.rows) == 2
    assert (repo.ledger.issue, repo.ledger.attempts) == (None, {})  # 下回った所の回数は忘れる


def test_2_回完了しても超えたままの所は起票をやめて理由を残し_ほかの所の起票は続ける(repo: Repo) -> None:
    repo.found = cm.Snapshot(functions=(_function("hard", 45), _function("easy", 30)))
    for number in (100, 101):
        repo.audit()
        assert "`hard`" in repo.issues.rows[number]["body"]
        repo.issues.close(number)
    got = repo.audit()
    assert (
        "`easy`" in repo.issues.rows[102]["body"].split("## 直し方")[0]
        and "`hard`" not in repo.issues.rows[102]["body"].split("## 直し方")[0]
    )
    (reason,) = got.stopped
    assert "2 回完了しても（#100・#101）上限を超えたまま" in reason and "`hard`" in reason
    assert repo.ledger.stopped == {"function:src/a.ts#hard": reason}
    assert reason in repo.issues.comments[101][0]
    repo.issues.close(102)
    repo.audit()
    assert len(repo.issues.comments[101]) == 1  # 同じ理由を繰り返し書かない


def test_回数の上限を増やすと_起票をやめた所を再び起票する(repo: Repo) -> None:
    repo.found = cm.Snapshot(functions=(_function("hard", 45),))
    for number in (100, 101):
        repo.audit()
        repo.issues.close(number)
    assert repo.audit().filed == ""
    repo.bounds["max_attempts"] = 3
    assert repo.audit().filed != "" and repo.ledger.stopped == {}


def test_見送って閉じた_Issue_は回数に数えず_すぐには起票し直さない(repo: Repo) -> None:
    repo.found = cm.Snapshot(functions=(_function("big", 45),))
    repo.audit()
    repo.issues.close(100, "not_planned")
    assert repo.audit().filed == "" and repo.ledger.attempts == {}
    assert repo.audit().filed != ""  # 次の間隔では起票する


def test_ほかの_PC_が起票した_Issue_が完了しても_受け持った所の回数に数える(repo: Repo) -> None:
    repo.found = cm.Snapshot(functions=(_function("big", 45),))
    repo.audit()
    (repo.folder / debt_audit.RECORD).unlink()  # この PC の記録は無い
    repo.audit()
    repo.issues.close(100)
    repo.audit()
    assert repo.ledger.attempts == {"function:src/a.ts#big": [100]}


def test_測れない指標があれば_下回ったと決めずに回数を残す(repo: Repo) -> None:
    repo.found = cm.Snapshot(functions=(_function("big", 45),))
    repo.audit()
    repo.issues.close(100)
    repo.found = cm.Snapshot(gaps=(cm.Gap("complexity", "typescript", cm.TOOL_FAILED),))
    repo.audit()
    assert repo.ledger.attempts == {"function:src/a.ts#big": [100]}


# --- 重複を断片の中身で見分ける（#7946） ----------------------------------

FRAGMENT = "".join(f"  value_{i} = {i}\n" for i in range(12))
OTHER = "".join(f"  other_{i} = {i}\n" for i in range(12))
FORMER = "duplicate:src/a.ts|src/b.ts"  # 前の形の `key`


def _measured(monkeypatch: pytest.MonkeyPatch, **texts: str) -> cm.Snapshot:
    """`src/<名前>.ts` の中身を、ツールを起動せずに測った値。前後の行はファイルごとに違う。"""
    monkeypatch.setattr(cm, "_launch", lambda *_: "")
    files = {f"src/{n}.ts": f"first_{n}()\n{text}last_{n}()".split("\n") for n, text in texts.items()}
    return cm.measure(files, BOUNDS["block_lines"])


def _give_up(repo: Repo) -> None:
    """今の値のまま 2 回完了させ、起票をやめさせる。"""
    for _ in range(2):
        filed = repo.audit().filed
        repo.issues.close(int(filed.rpartition("/")[2]))
    assert repo.audit().filed == "" and len(repo.ledger.stopped) == 1


@pytest.mark.parametrize("names", ["abcd", "ab", "bcd"])
def test_現れるファイルが増減しても_起票をやめた重複は起票しない(repo: Repo, monkeypatch: pytest.MonkeyPatch, names: str) -> None:
    repo.found = _measured(monkeypatch, **dict.fromkeys("abc", FRAGMENT))
    _give_up(repo)
    repo.found = _measured(monkeypatch, **dict.fromkeys(names, FRAGMENT))
    got = repo.audit()
    assert got.filed == "" and len(got.stopped) == 1


def test_現れるファイルが_2_つに減って_jscpd_の範囲が選ばれても_同じ所のまま(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    """jscpd の範囲は、途中まで一致した両端の行（`first_a()` と `first_b()`）も含むので、自前の塊より長い。"""
    repo.found = _measured(monkeypatch, **dict.fromkeys("abc", FRAGMENT))
    _give_up(repo)
    monkeypatch.setattr(cm, "read_jscpd", lambda *_: [cm.Clone(14, (("src/a.ts", 1, 14), ("src/b.ts", 1, 14)))])
    repo.found = _measured(monkeypatch, **dict.fromkeys("ab", FRAGMENT))
    assert repo.audit().filed == ""


def test_同じファイルの組にある中身の違う重複は_別の所と数える(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.found = _measured(monkeypatch, **dict.fromkeys("ab", FRAGMENT))
    _give_up(repo)
    repo.found = _measured(monkeypatch, a=f"{FRAGMENT}only_a()\n{OTHER}", b=f"{FRAGMENT}only_b()\n{OTHER}")
    assert len(debt_places.exceeding(repo.found, repo.bounds)) == 2
    got = repo.audit()
    assert got.filed != "" and len(got.stopped) == 1


def test_字下げや空白の数だけが違う断片は_同じ所と数える(monkeypatch: pytest.MonkeyPatch) -> None:
    wide = FRAGMENT.replace("  ", "\t\t").replace(" = ", "   =  ")
    found = _measured(monkeypatch, a=FRAGMENT, b=FRAGMENT, c=wide, d=wide)
    assert len(found.block_places) == 2
    assert len(debt_places.exceeding(found, BOUNDS)) == 1


def test_前の形の記録で起票をやめた重複は_続けて測っても起票せず_理由も書き直さない(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.found = _measured(monkeypatch, **dict.fromkeys("ab", FRAGMENT))
    former = debt_audit.Ledger(attempts={FORMER: [7, 9]}, stopped={FORMER: "前の理由"})
    (repo.folder / debt_audit.RECORD).write_text(json.dumps(asdict(former)), encoding="utf-8")
    assert [repo.audit().filed for _ in range(2)] == ["", ""]
    assert FORMER not in repo.ledger.stopped and len(repo.ledger.stopped) == 1
    repo.found = _measured(monkeypatch, **dict.fromkeys("abc", FRAGMENT))  # 移した後は、ファイルが増えてもやめたまま
    assert repo.audit().filed == "" and repo.issues.comments == {}


def test_前の形の所を受け持つ_Issue_が完了したら_今の所の回数に数える(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.found = _measured(monkeypatch, **dict.fromkeys("ab", FRAGMENT))
    repo.issues.create(OLD_DEBT, f'<!-- ndf-debt-places: ["{FORMER}"] -->')
    repo.audit()
    repo.issues.close(100)
    repo.audit()
    assert list(repo.ledger.attempts.values()) == [[100]] and FORMER not in repo.ledger.attempts


@pytest.mark.parametrize("former", [True, False])
def test_増えの測りの本文は_起票をやめた重複を_前の形の記録でも名指ししない(monkeypatch: pytest.MonkeyPatch, former: bool) -> None:
    found = _measured(monkeypatch, **dict.fromkeys("ab", FRAGMENT))
    (place,) = debt_places.exceeding(found, BOUNDS)
    assert debt_places.without_places(found, {FORMER if former else place.key}).block_places == ()


# --- 増えの測りとの重なり ----------------------------------


def test_増えの測りの_Issue_が開いていれば_全体の測りは起票しない(repo: Repo) -> None:
    repo.found = cm.Snapshot(functions=(_function("big", 45),))
    number = repo.issues.create(OLD_DEBT, "増えの測り")["number"]
    assert repo.audit().filed == "" and len(repo.issues.rows) == 1
    assert repo.ledger.issue == number  # 終わるのを待つ
    repo.issues.close(number)
    assert repo.audit().filed != ""


def test_全体の測りの_Issue_が開いていれば_増えの測りは起票せず_本文も変えずにコメントを足す(made: SimpleNamespace) -> None:
    _debt_over_the_limit(made)
    title = debt.AUDIT_TITLE.format(branch="main", head="0123456789ab")
    row = GitHubIssues.of(made.hub).create(title, "受け持つ所")
    git_sandbox.sh(made.work, "remote", "set-head", "origin", "main")
    got = debt_run.patrol(made.work, "マージ 10 本")
    (issue,) = made.hub.issues
    assert (issue["title"], issue["body"]) == (title, "受け持つ所")
    assert got["metrics"]["debt"]["filed"] == [row["html_url"]]
    assert "コードの行数が" in made.hub.comments[row["number"]][0]


def test_増えの測りの本文は_起票をやめた所を名指ししない() -> None:
    hard, other = _function("hard", 45), _function("other", 30)
    after = cm.Snapshot({"src/a.ts": 50}, (hard, other))
    measured = debt.Measured(1, 0, [], after, after)
    text = debt.body(measured, [], "v1 から v2", BOUNDS, stopped={"function:src/a.ts#hard"})
    assert "`other`" in text and "`hard`" not in text


# --- 本物の git で流す ----------------------------------


def test_前に測ってから差分が無くても_全体を測って起票し_AI_を呼ばない(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ndf.adapters.claude.call_claude", lambda *_, **__: pytest.fail("AI を呼んだ"))
    _write(made.work, ".ndf/release.json", {"version": 1, "debt": {"paths": ["src"]}})
    (made.work / "src").mkdir()
    code = "".join(f"value_{i} = {i}\n" for i in range(20))
    for name in ("a", "b"):
        (made.work / f"src/{name}.py").write_text(code, encoding="utf-8")
    git_sandbox.sh(made.work, "add", "-A")
    git_sandbox.sh(made.work, "commit", "-q", "-m", "古い負債")
    git_sandbox.sh(made.work, "push", "-q", "origin", "HEAD:main")
    git_sandbox.sh(made.work, "remote", "set-head", "origin", "main")
    head = git_sandbox.sh(made.origin, "rev-parse", "main", strip=True)
    folder = debt_run.patrol_folder(made.work)
    debt.write_measured(folder, head, debt.PATROLLED, "")
    assert debt_run.patrol(made.work, "前に測ってから 2 日")["metrics"]["debt"]["filed"] == []  # 増えの測りには見えない
    debt_run.write_trigger(folder, "全体をまだ測っていない", audit=True)
    got = debt_run.main(made.work)
    (issue,) = made.hub.issues
    assert got["status"] == "ok" and got["metrics"]["debt"]["filed"] == [issue["html_url"]]
    assert issue["title"] == f"リファクタリング: main {head[:12]} の全体で上限を超えた所を減らす"
    assert "`src/a.py:1-20`・`src/b.py:1-20`" in issue["body"]
    (key,) = debt_audit.places_in(issue["body"])
    ledger = json.loads((folder / debt_audit.RECORD).read_text())
    assert (ledger["issue"], ledger["places"]) == (issue["number"], [key])


@pytest.mark.parametrize(
    ("state", "reason", "want"),
    [("OPEN", "REOPENED", "open"), ("CLOSED", "COMPLETED", "completed"), ("CLOSED", None, "completed"), ("CLOSED", "NOT_PLANNED", "not_planned"),
     ("CLOSED", "DUPLICATE", "not_planned")],
)  # fmt: skip
def test_Issue_の閉じた理由を読む(state: str, reason: str | None, want: str) -> None:
    node = {"state": state, "stateReason": reason, "body": "", "labels": {"nodes": []}, "milestone": None}
    hub = SimpleNamespace(nodes=lambda *_: {5: node}, repo="o/r")
    assert debt_audit.issues_gh.closed_state(GitHubIssues(lambda: hub, "o/r").rows_of([5])[5]) == want  # type: ignore[arg-type, return-value]


def test_計画の外の口が全体の測りを起動し_待っている_Issue_が閉じたかを読む(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    world, main, started = World(1), str(made.work), []
    monkeypatch.setattr(world, "_start", lambda *args, **kwargs: started.append(kwargs["command"]))
    monkeypatch.setattr(world, "_hub", lambda _main: made.hub)
    number = GitHubIssues.of(made.hub).create("題", "本文")["number"]
    assert world.debt_issue_ended(main, number) is False
    made.hub.issues[0]["state"] = "closed"
    world.fresh_issues()
    monkeypatch.setattr(world, "_open_rows", lambda *_: [])
    assert world.debt_issue_ended(main, number) is True
    world.debt_audit(main, "全体をまだ測っていない")
    (command,) = started
    assert command[-1] == debt_run.OPTION
    asked = json.loads((debt_run.patrol_folder(made.work) / debt_run.IN).read_text())
    assert asked == {debt_run.TRIGGER: "全体をまだ測っていない", debt_run.AUDIT: True}
