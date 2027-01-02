"""棚卸しが、対応する Issue の無い開いている PR を拾い、決めた扱いを反映して、進める PR を計画へ渡す（#7121）。"""

from __future__ import annotations

import base64
import json
import threading
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import places, sub_repository
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import events, open_pulls, plan, planned_pulls, shape, stocktake, stocktake_run
from ndf.domains.queue import stocktake_pulls as sp
from ndf.domains.run import quickfix, spend
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.settings import write

from .test_queue_plan import MAIN, _close, _entry, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_planned_pulls import PullFake
from .test_queue_stocktake import DONE, Stocktaking
from .test_queue_take_ready import ME, OTHER, Assigning, git_main, issue  # noqa: F401 fixture も持ち込む


def pull(number: int, *held: int, login: str = "writer", role: str = "MEMBER", fork: bool = False, **more: Any) -> dict[str, Any]:
    """REST の開いている PR の行。担当者 `held`、作者 `login`。"""
    bot = login.endswith("[bot]")
    base = issue(number, *held, login=login, role=role, html_url=f"https://github.com/o/r/pull/{number}")
    head = {"ref": f"topic-{number}", "repo": {"full_name": "x/r" if fork else "o/r"}}
    user = {"login": login, "id": 5, "type": "Bot" if bot else "User"}
    return {**base, "user": user, "draft": False, "head": head, "base": {"ref": "main"}, "changes": [], **more}


class PullHub(Assigning):
    """PR の一覧・本文の書き足し・コメント・閉じる・起票を持つ GitHub。`closing` は閉じる Issue のある PR。"""

    def __init__(self, pulls: list[dict[str, Any]], issues: tuple[dict[str, Any], ...] = (), closing: tuple[int, ...] = ()) -> None:
        super().__init__([*issues, *pulls])
        self.opened, self.closing = pulls, closing
        self.written: list[tuple[str, str, Any]] = []
        self.texts: dict[str, str] = {}  # 今の main のファイル

    def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
        if path.endswith("/files"):
            return list(next(p for p in self.opened if p["number"] == int(path.split("/")[-2]))["changes"])
        return [p for p in self.opened if p.get("state") != "closed"] if path.endswith("/pulls") else self.rows

    def nodes(self, numbers: Any, node: str, fields: str, batch: str = "") -> dict[int, dict]:
        facts = {"mergeable": "MERGEABLE", "files": {"nodes": []}, "commits": {"nodes": []}}
        return {n: {**facts, "closingIssuesReferences": {"totalCount": int(n in self.closing)}} for n in numbers}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None, headers: Any = None) -> Any:
        if "/contents/" in path:
            text = self.texts[path.partition("/contents/")[2]]
            return {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}
        if method == "GET" or path.endswith("/assignees"):
            return super().rest(method, path, payload, params, headers)
        self.written.append((method, path.removeprefix("/repos/o/r/"), payload))
        if path == "/repos/o/r/issues":
            made = issue(900, ME, title=payload["title"], body=payload["body"])
            self.rows.append(made)
            return made
        found = next(r for r in self.rows if r["number"] == int(path.split("/")[5]))
        if method == "PATCH":
            found.update(payload)
        return {"id": 1, "html_url": "https://github.com/o/r/pull/1#issuecomment-1", **({} if method == "POST" else found)}


def decide(number: int, action: str, **more: Any) -> dict[str, Any]:
    return {"pr": number, "action": action, "reason": "依存の更新", "issue": None, "issue_title": None, "issue_body": None, "evidence": None, **more}  # fmt: skip


def desk(hub: PullHub, main: Path, everyone: bool = False, skip: tuple[int, ...] = ()) -> sp.Desk:
    return sp.Desk(hub, GitHubIssues.of(hub), main, {}, skip, everyone)


def settle(at: sp.Desk, decisions: list[dict[str, Any]]) -> sp.Settled:
    return sp.settle(at, {"decisions": decisions})


def _many() -> list[dict[str, Any]]:
    return [
        pull(70, login="dependabot[bot]", role="NONE"),
        pull(71, ME),
        pull(72, OTHER),  # ほかの人の担当
        pull(73, login="outsider", role="NONE", fork=True),  # 書き込み権限の無い人
        pull(74),  # closing keywords で閉じる Issue がある
        pull(81, body="Closes #5"),  # 既定のブランチ宛てでなければ、GitHub は閉じる Issue に数えない
        pull(75, head={"ref": "run/5", "repo": {"full_name": "o/r"}}),
        pull(76, body=f"{quickfix.MARK}\n"),
        pull(77, head={"ref": "release/v1.2.3", "repo": {"full_name": "o/r"}}),
        pull(78),  # 開いている Issue の本文が、対応する PR として指す
        pull(79),  # 計画がもう持つ
        pull(80, login="evil[bot]", role="NONE", fork=True),  # フォークから出した bot は、書き込み権限を確かめられない
    ]


POINTING = issue(8, body=f"## 対応する PR\n\n{sp.LINK}https://github.com/o/r/pull/78\n")


def test_本人の担当と担当者のいない_対応する_Issue_の無い_PR_だけを_bot_のものも含めて拾う(git_main: Path) -> None:  # noqa: F811
    hub = PullHub(_many(), (POINTING, issue(9, OTHER)), closing=(74,))
    board = sp.read_board(desk(hub, git_main, skip=(79,)))
    assert list(board.pulls) == [70, 71]
    found = sp.material(board, "o/r")
    assert [(p["pr"], p["bot"]) for p in found["pulls"]] == [(70, True), (71, False)]
    assert [i["issue"] for i in found["issues"]] == [8]  # ほかの人の担当の Issue には結び付けない


def test_指示すると_ほかの人の担当の_PR_と書き込み権限の無い人の_PR_も見る(git_main: Path) -> None:  # noqa: F811
    hub = PullHub(_many(), (POINTING,), closing=(74,))
    assert list(sp.read_board(desk(hub, git_main, everyone=True, skip=(79,))).pulls) == [70, 71, 72, 73, 80]
    got = settle(desk(hub, git_main, everyone=True), [decide(72, sp.PROCEED)])
    assert (sp.handed(got.rows)[0]["pr"], hub.held()[72]) == (72, [OTHER])  # 担当は付け替えない


def test_サブリポジトリでは_流してよい範囲の中の_PR_だけを拾う(git_main: Path) -> None:  # noqa: F811
    sub_repository.write_rule(places.resolve("ndf-run", git_main), False)
    write.set_value(git_main, "queue.scope", "label:now", "local")
    assert list(sp.read_board(desk(PullHub([pull(70), pull(71, labels=[{"name": "now"}])]), git_main)).pulls) == [71]


def test_進める_PR_は本人に付けて計画へ渡す行にし_マージせず何も書き換えない(git_main: Path) -> None:  # noqa: F811
    hub = PullHub([pull(70, login="dependabot[bot]", role="NONE"), pull(71, ME)])
    got = settle(desk(hub, git_main), [decide(70, sp.PROCEED), decide(71, sp.PROCEED)])
    assert [(r["pr"], r["assigned"], r["error"]) for r in got.rows] == [(70, True, None), (71, False, None)]
    assert [r["pr"] for r in sp.handed(got.rows)] == [70, 71]
    assert (hub.held(), hub.written) == ({70: [ME], 71: [ME]}, [])
    said = sp.rows_text(got.rows)
    assert "#70 そのまま進める（依存の更新）" in said and "本人に付けた PR: #70" in said


@pytest.mark.parametrize("action", list(sp.HANDLINGS))
def test_ほかの人の担当の_PR_と書き込み権限の無い人の_PR_は_扱いを渡されても変えない(git_main: Path, action: str) -> None:  # noqa: F811
    hub = PullHub([pull(72, OTHER), pull(73, login="outsider", role="NONE")], (issue(8),))
    more = {"issue": 8, "issue_title": "題", "issue_body": "本文", "evidence": "#1"}
    got = settle(desk(hub, git_main), [decide(n, action, **more) for n in (72, 73)])
    assert all(r["error"] for r in got.rows) and sp.handed(got.rows) == []
    assert (hub.held(), hub.posted, hub.written) == ({72: [OTHER]}, [], [])


def test_結び付ける_PR_は関わる_Issue_の本文に書き_次の棚卸しでは拾わない(git_main: Path) -> None:  # noqa: F811
    hub = PullHub([pull(70), pull(71)], (issue(8), issue(9, OTHER)))
    got = settle(desk(hub, git_main), [decide(70, sp.LINK_ISSUE, issue=8), decide(71, sp.LINK_ISSUE, issue=9)])
    assert [(r["issue"], bool(r["error"])) for r in got.rows] == [(8, False), (None, True)]  # ほかの人の担当の Issue へは書かない
    assert [path for _method, path, _payload in hub.written] == ["issues/8"]
    assert list(sp.read_board(desk(hub, git_main)).pulls) == [71]


def test_Issue_を作る_PR_は_PR_を指す_Issue_を本人の担当で作り_計画へ渡す(git_main: Path) -> None:  # noqa: F811
    hub = PullHub([pull(70)])
    got = settle(desk(hub, git_main), [decide(70, sp.FILE, issue_title="作り直す", issue_body="直すこと")])
    [(_method, _path, payload)] = hub.written
    assert f"{sp.LINK}https://github.com/o/r/pull/70" in payload["body"]
    entry = _entry()
    planned_pulls.plan_settled(entry, got.rows)
    assert (entry["just_filed"], entry["planned_pulls"]) == ([900], [])  # Issue は流してよい範囲へ入り、PR は流さない
    assert list(sp.read_board(desk(hub, git_main)).pulls) == []


def test_外部サービスの更新の_PR_には_Issue_を作らず_そのまま進めるのは選べる(git_main: Path) -> None:  # noqa: F811
    renovate = {"ref": "renovate/lodash", "repo": {"full_name": "o/r"}}
    hub = PullHub([pull(70, login="dependabot[bot]"), pull(71, login="our-app[bot]", head=renovate), pull(72, login="other[bot]")])
    board = sp.read_board(desk(hub, git_main))
    assert [p["update_service"] for p in sp.material(board, "o/r")["pulls"]] == ["Dependabot", "Renovate", None]
    filing = [decide(n, sp.FILE, issue_title="作り直す", issue_body="直すこと") for n in (70, 71)]
    assert all("Issue を作らない" in r["error"] for r in settle(desk(hub, git_main), filing).rows)
    assert hub.written == []
    assert settle(desk(hub, git_main), [decide(70, sp.PROCEED)]).rows[0]["error"] is None


def test_示すものがあるときだけ_理由を書いてから_PR_を閉じる(git_main: Path) -> None:  # noqa: F811
    hub = PullHub([pull(70), pull(71)])
    got = settle(desk(hub, git_main), [decide(70, sp.CLOSE), decide(71, sp.CLOSE, evidence="#90 が置き換えた")])
    assert [bool(r["error"]) for r in got.rows] == [True, False]
    comment, closed = hub.written
    assert comment[1] == "issues/71/comments" and "#90 が置き換えた" in comment[2]["body"]
    assert closed == ("PATCH", "pulls/71", {"state": "closed"})


def test_フォークと下書きの_PR_は進めず_扱いを決めていない_PR_を知らせる(git_main: Path) -> None:  # noqa: F811
    hub = PullHub([pull(70, fork=True), pull(71, draft=True), pull(72)])
    got = settle(desk(hub, git_main), [decide(70, sp.PROCEED), decide(71, sp.PROCEED)])
    assert all(r["error"] for r in got.rows) and hub.posted == []
    assert "#72" in str(got.note)


# --- 計画が流す棚卸し ------------------------------------------------------------------------


def _child(monkeypatch: pytest.MonkeyPatch, hub: PullHub, decisions: list[dict[str, Any]]) -> list[str]:
    """棚卸しの子プロセスの GitHub と AI を差し替え、AI に渡した指示を貯める並びを返す。"""
    asked: list[str] = []

    def call(prompt: str, *_args: Any) -> tuple[dict[str, Any], spend.Spend, Optional[str]]:
        asked.append(prompt)
        return {"decisions": decisions}, spend.Spend(0.2), None

    monkeypatch.setattr(stocktake_run, "hub_of", lambda main: hub)
    monkeypatch.setattr(stocktake_run, "call_ai", call)
    return asked


def _ended(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """PR の行 `rows` を持つ棚卸しが終わった後の、計画とリポジトリの項目。"""
    world, state = Stocktaking(), shape.initial()
    world.result = {**DONE, "pending": [], "triaged": rows}
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[shape.STOCKTAKE_RUN] = {"state": shape.RUNNING, "since": "v1.0.0", "why": "版上げ"}
    stocktake.observe(world, state, MAIN, entry)
    return state, entry


def test_棚卸しが_AI_の決めた扱いを反映し_扱いと理由が結果に出て_計画へ入る(git_main: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    asked = _child(monkeypatch, PullHub([pull(70), pull(71)]), [decide(70, sp.PROCEED), decide(71, sp.ASK)])
    got = stocktake_run.pulls_of(git_main, None, None)()
    assert (len(asked), got.spent.usd, got.note) == (1, 0.2, None)
    state, entry = _ended(got.rows)
    assert entry["planned_pulls"] == [{"pr": 70, "why": "依存の更新"}]
    [item] = stocktake.status_items(MAIN, entry)
    assert [(p["pr"], p["action"], p["reason"]) for p in item["triaged"]] == [(70, "proceed", "依存の更新"), (71, "ask", "依存の更新")]
    assert "本人に付けた PR: #70" in item["reason"]
    asked = [e for e in events.events_of(state) if e["kind"] == events.ASKING]
    assert [(e["name"], e[events.PULL]) for e in asked] == [("#71", True)]  # 計画に入らない PR も、待ちの要約で PR と見分ける


def test_人に聞いた_PR_は変わるまで聞き直さず_対象が無ければ_AI_を呼ばない(git_main: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    hub = PullHub([pull(71)])
    asked = _child(monkeypatch, hub, [decide(71, sp.ASK)])
    _state, entry = _ended(stocktake_run.pulls_of(git_main, None, None)().rows)
    again = stocktake_run.pulls_of(git_main, None, entry)()
    assert (len(asked), [r["pr"] for r in again.rows]) == (1, [71])
    assert not [e for e in events.events_of(_ended(again.rows)[0]) if e["kind"] == events.ASKING]
    hub.opened[0]["updated_at"] = "2026-12-20T00:00:00Z"
    stocktake_run.pulls_of(git_main, None, entry)()
    assert len(asked) == 2
    planned = {**entry, "planned_pulls": [{"pr": 71, "why": "x"}]}  # 計画がもう持つ PR は見ない
    assert (stocktake_run.pulls_of(git_main, None, planned)().rows, len(asked)) == ([], 2)


def test_PR_を読めなくても_棚卸しの結果を失わずに理由を残す(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(main: Path) -> Any:
        raise RuntimeError("GitHub に届かない")

    monkeypatch.setattr(stocktake_run, "hub_of", broken)
    got = stocktake_run.pulls_of(Path("/repo"), None, None)()
    assert got.rows == [] and "GitHub に届かない" in str(got.note)


# --- 人が流す棚卸し --------------------------------------------------------------------------


def _typed(monkeypatch: pytest.MonkeyPatch, main: Path, folder: Path, hub: PullHub) -> None:
    monkeypatch.setattr(places, "main_dir", lambda cwd: main)
    monkeypatch.setattr(places, "prepare", lambda name, cwd: folder)
    monkeypatch.setattr(queue_cli.stocktake_run, "hub_of", lambda main: hub)
    monkeypatch.setattr(queue_cli, "_tracker_at", lambda main: GitHubIssues.of(hub))


def test_コマンドで打つと_PR_の材料が出て_計画が回っていなければ進める扱いを何も変えずに断る(
    git_main: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    hub = PullHub([pull(70), pull(72, OTHER)])
    _typed(monkeypatch, git_main, tmp_path / "queue", hub)
    assert queue_cli.main(["--pulls"]) == 0
    got = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert [p["pr"] for p in got["metrics"]["pulls"]] == [70]
    assert queue_cli.main(["--pulls", "--all-assignees"]) == 0
    assert "#72" in json.loads(capsys.readouterr().out.splitlines()[-1])["summary"]
    path = tmp_path / "decisions.json"
    path.write_text(json.dumps({"decisions": [decide(70, sp.PROCEED)]}), encoding="utf-8")
    assert queue_cli.main(["--settle-pulls", str(path)]) != 0
    assert "1 件も変えていない" in capsys.readouterr().out and hub.posted == []
    path.write_text(json.dumps({"decisions": [{"pr": 70, "action": "merge"}]}), encoding="utf-8")
    assert queue_cli.main(["--settle-pulls", str(path)]) != 0


def test_コマンドで進めると決めた_PR_が回っている計画へ入り_計画の順に流れる(
    git_main: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder, main = tmp_path / "queue", str(git_main)
    folder.mkdir()
    world = PullFake([answer(), answer()], concurrency=1)
    monkeypatch.setattr(plan, "new_entry", lambda: _entry())
    plan.turn(folder, world, [main])
    hub = PullHub([pull(70)])
    _typed(monkeypatch, git_main, folder, hub)
    monkeypatch.setattr(queue_cli.runner, "live_runner", lambda folder: {"pid": 1})
    path = tmp_path / "decisions.json"
    path.write_text(json.dumps({"decisions": [decide(70, sp.PROCEED)]}), encoding="utf-8")
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()
    assert queue_cli._settle_pulls(folder, git_main, str(path), False) == 0
    resting.join(60)
    entry = done[0]["repos"][main]
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["metrics"]["pulls"][0]["assigned"] is True
    assert open_pulls.planned(entry) == {70: "依存の更新"}
    assert ("launch_pull", 70) in world.calls
