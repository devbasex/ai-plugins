"""健全さの見張りの `token-use`（#7275）: AI を使った先ごとの消費を AI を呼ばずに集め、本筋の外の先が超えたときだけ AI を 1 回呼んで起票する。

記録は、計画の履歴・`ndf run` の記録・会話の記録を作り物で書き、起票と AI の子の起動は偽物の外の口で見る。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf import contracts
from ndf.adapters import private_rows
from ndf.core import json_files, places
from ndf.domains.hooks import queue_watch
from ndf.domains.hooks.guards import butler
from ndf.domains.queue import (
    cost_text,
    health,
    health_advice,
    history,
    history_report,
    judge_materials,
    plan,
    shape,
    status,
    theme_order,
    token_use,
    watch_health,
)
from ndf.domains.queue import cli as queue_cli
from ndf.domains.run import ai_samples, flow, record, spend
from ndf.domains.run.spend import Spend
from ndf.domains.records.usage_decide import Usage

from .test_queue_health import MAIN, Watching, _clone, _set  # noqa: F401 fixture も持ち込む
from .test_queue_plan import Fake, answer

ITEM = token_use.ITEM
NOW = datetime.now(timezone.utc)
SPENT = Spend(0.1, tokens=Usage(1000, 200)).fields()


def _spent(tokens: int) -> dict[str, Any]:
    return Spend(0.1, tokens=Usage(tokens - 1, 1, 0, 9_000_000)).fields()  # キャッシュの読み取りは量に数えない


class Records:
    """リポジトリ `main` の、AI を使った記録。"""

    def __init__(self, main: Path) -> None:
        self.main, self.steps, self.talks = main, list[dict[str, Any]](), 0

    def plan(self, kind: str, tokens: int, days: float = 1, repo: Optional[str] = None) -> None:
        """計画の履歴の 1 行（`days` 日前）。"""
        at = NOW - timedelta(days=days)
        row = {"at": at.isoformat(), "version": "1.0.0", "repo": repo or str(self.main), "kind": kind, "event": history.END, "name": None}
        row |= {"seconds": 1.0, "ok": True, "reason": None, "error": None, "usage": _spent(tokens)}
        private_rows.write_row(places.resolve("ndf-queue", self.main) / history.FOLDER / f"{at:%Y-%m-%d}.jsonl", row)

    def step(self, name: str, tokens: int, days: float = 1) -> None:
        """`ndf run` の工程 1 回。"""
        end = NOW - timedelta(days=days)
        used = spend.charged(None, Spend(0.1, tokens=Usage(tokens)))
        self.steps.append(
            {"step": name, "start": (end - timedelta(minutes=len(self.steps) + 1)).isoformat(), "end": end.isoformat(), "ok": True}
            | {"version": "1.0.0", flow.STEP_SPENT: used}
        )
        whole = spend.charged(None, Spend(0.1, tokens=Usage(sum(t[flow.STEP_SPENT][spend.TOKENS]["input_tokens"] for t in self.steps))))
        data = {**flow.first_record(1), **whole, "times": self.steps}
        self.runs = [data]

    def talk(self, *turns: tuple[str, int], role: Optional[str] = None) -> None:
        """会話の記録 1 つ。`turns` は利用者の入力と、応答のトークンの量。"""
        folder, self.talks = token_use.talk_folder(self.main), self.talks + 1
        folder.mkdir(parents=True, exist_ok=True)
        rows: list[dict[str, Any]] = []
        if role is not None:
            rows.append({"type": "attachment", "attachment": {"type": "hook_additional_context", "content": [f"目録\n\n{role}"]}})
        for n, (asked, tokens) in enumerate(turns):
            rows.append({"type": "user", "message": {"role": "user", "content": asked}})
            message = {"id": f"m{self.talks}-{n}", "model": "claude", "content": [{"type": "text", "text": f"返事 {n}"}]}
            message["usage"] = {"input_tokens": tokens, "output_tokens": 0, "cache_read_input_tokens": 5_000_000}
            reply = {"type": "assistant", "timestamp": (NOW - timedelta(hours=1)).isoformat(), "message": message}
            rows += [reply, {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x"}]}}, reply]  # 同じ応答の 2 行目
        (folder / f"{self.talks}.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")


@pytest.fixture(name="kept")
def _kept(clone: Path, monkeypatch: pytest.MonkeyPatch) -> Records:
    others = {name: {"enabled": False} for name in health.health_items() if name != ITEM}
    _set(clone, others)
    kept = Records(clone)
    kept.runs = []  # type: ignore[attr-defined]
    monkeypatch.setattr(record, "issue_turns", lambda _folder: {1: kept.runs} if kept.runs else {})
    monkeypatch.setattr("ndf.domains.run.ai.call_talk", lambda *_a, **_k: pytest.fail("測りが AI を呼んだ"))
    return kept


def _configure(kept: Records, **chosen: Any) -> None:
    others = {name: {"enabled": False} for name in health.health_items() if name != ITEM}
    _set(kept.main, {**others, ITEM: chosen})


def _measured(kept: Records, entry: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    return dict(health.measure_all(kept.main, entry)["metrics"][health.KEY])


def _over(got: Mapping[str, Any]) -> list[str]:
    assert [r["error"] for r in got["rows"]] == [None] * len(got["rows"])
    return [r["id"] for r in got["rows"] if r["over"]]


# --- 集計 ---------------------------------------------------------------------------


def test_使った先ごとの量と割合と前の値を_AI_を呼ばずに集め_見張り自身も本筋の工程も同じ表に出す(kept: Records) -> None:
    kept.plan(history.JUDGE, 100)
    kept.plan(history.JUDGE, 60, days=8)
    kept.plan(history.REFEREE, 50)
    kept.plan("verify", 30)
    kept.plan(history.USAGE, 20)
    kept.plan(history.HEALTH, 40)
    kept.plan(history.HEALTH, 40, days=8)
    kept.plan(history.JUDGE, 999, repo="/other")
    kept.step("build", 400)
    kept.step("review", 60)
    kept.talk((f"<task-notification>{queue_watch.WAKE_TEXT.format(result='{}')}", 70), ("人の入力", 5000))
    kept.talk(("受け付けの質問を捌く", 230), role=butler.HEAD)
    table = {r["id"]: r for r in _measured(kept)[health.TABLES][ITEM]}
    assert {name: (r["tokens"], r["share"]) for name, r in table.items() if r["tokens"]} == {
        "run.build": (400, 40.0), "butler": (230, 23.0), "judge": (100, 10.0), "wake": (70, 7.0), "run.review": (60, 6.0),
        "referee": (50, 5.0), "verify": (50, 5.0), "health": (40, 4.0),
    }  # fmt: skip
    assert (table["judge"]["last_tokens"], table["judge"]["last_share"]) == (60, 60.0)
    assert (table["health"]["last_tokens"], table["health"]["last_share"]) == (40, 40.0)
    assert {name for name, r in table.items() if r["main"]} == {"run.build"}


def test_状態のリポジトリの項目に_測った時刻と表を出す() -> None:
    entry = shape.new_entry()
    assert status._repo_metrics(MAIN, entry, {**shape.initial(), "repos": {MAIN: entry}})[token_use.KEY] is None
    row = {"id": "judge", "tokens": 5}
    entry[health.KEY] = {**watch_health.EMPTY, health.LOOKED: {ITEM: "t"}, health.TABLES: {ITEM: [row]}}
    assert status._repo_metrics(MAIN, entry, {**shape.initial(), "repos": {MAIN: entry}})[token_use.KEY] == {
        "at": "t",
        "days": 7,
        "rows": [row],
    }


@pytest.mark.parametrize(
    ("uses", "chosen", "want"),
    [
        ([("judge", 11, 1), ("build", 89, 1)], {}, ["token-use/judge"]),
        ([("judge", 10, 1), ("build", 90, 1)], {}, []),
        ([("judge", 8, 1), ("judge", 5, 13), ("build", 92, 1)], {}, ["token-use/judge"]),  # 割合は中でも 60% 増えた
        ([("judge", 7, 1), ("judge", 5, 13), ("build", 93, 1)], {}, []),
        ([("judge", 8, 1), ("judge", 5, 9), ("build", 92, 1)], {}, []),  # 前の期間の途中から数え始めた
        ([("build", 100, 1), ("build", 1, 13)], {}, []),  # 本筋は、割合でも増え方でも超えない
        ([("docs", 60, 1), ("fix", 40, 1), ("docs", 1, 13)], {}, []),
        ([("read_guides", 60, 1), ("build", 40, 1), ("read_guides", 1, 13)], {}, []),
        ([("review", 11, 1), ("build", 89, 1)], {}, ["token-use/run.review"]),
        ([("judge", 11, 1), ("build", 89, 1)], {"threshold": 20}, []),
    ],
)
def test_本筋の外の先だけが_割合か増え方で超える(
    kept: Records, uses: list[tuple[str, int, float]], chosen: dict[str, Any], want: list[str]
) -> None:
    _configure(kept, **chosen)
    for name, tokens, days in uses:
        (kept.plan if name == "judge" else kept.step)(name, tokens * 100, days)
    assert _over(_measured(kept)) == want


def test_本筋の工程の_ID_は_どれも工程の定義にある() -> None:
    modes = [json_files.read_json(path) for path in (contracts.contracts_dir() / "workflow/run").glob("*.json")]
    flows = [mode for mode in modes if mode is not None and "steps" in mode]
    known = {step["id"] for mode in flows for step in mode["steps"]} | {name for mode in flows for name in mode["repair"]}
    assert token_use.MAIN_STEPS - {history_report.UNSPLIT} <= known


def test_AI_を使った記録が無ければ_行も表も出さずに終わる(kept: Records) -> None:
    got = _measured(kept)
    assert (got["rows"], got[health.TABLES], got["error"]) == ([], {}, None)


@pytest.mark.parametrize(("settled", "kind"), [([], history.JUDGE), ([{"issue": 1}], history.REFEREE)])
def test_判断の_1_回は_捌いたものがあればレフェリーの捌きとして履歴に残る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settled: list[Any], kind: str
) -> None:
    monkeypatch.setitem(plan._ctx, "world", Fake([{**answer(), "stuck": settled}]))
    monkeypatch.setitem(plan._ctx, "folder", tmp_path)
    state = {**shape.initial(), "repos": {MAIN: shape.new_entry()}}
    plan.queue_judge.__wrapped__(MAIN, state, {"reasons": ["経過"], "metrics": {}})  # type: ignore[attr-defined]
    assert [r["kind"] for r in history.read(tmp_path, NOW - timedelta(days=1))] == [kind]


# --- 頻度 ---------------------------------------------------------------------------


def _entry(hours: float) -> dict[str, Any]:
    return {health.KEY: {**watch_health.EMPTY, health.LOOKED: {ITEM: (NOW - timedelta(hours=hours)).isoformat()}}}


@pytest.mark.parametrize(
    ("chosen", "hours", "due"),
    [({}, 23, False), ({}, 25, True), ({"every_hours": 6}, 5, False), ({"every_hours": 6}, 7, True), ({"every_hours": 72}, 25, False)],
)
def test_設定が無ければ_1_日_1_回_設定で頻度を変えるとその間隔で測る(
    kept: Records, monkeypatch: pytest.MonkeyPatch, chosen: dict[str, Any], hours: float, due: bool
) -> None:
    _configure(kept, **chosen)
    kept.plan(history.JUDGE, 100)
    monkeypatch.setattr(health.git.Git, "remote", lambda _git: ".")
    monkeypatch.setattr(health.destination, "main_base", lambda *_a: "main")
    monkeypatch.setattr(health.destination, "project_at", lambda main, _ref: json.loads((main / ".ndf/project.json").read_text()))
    world, entry = Watching({}), {**shape.new_entry(), **_entry(hours)}
    world.health_intervals = lambda main: health.base_intervals(kept.main)  # type: ignore[method-assign]
    watch_health.observe_health(world, shape.initial(), MAIN, entry)  # type: ignore[arg-type]
    assert world.measured == int(due)
    assert bool(_measured(kept, entry)[health.LOOKED]) == due


def test_間隔の違う見るものは_それぞれの間隔で測る() -> None:
    looked = {"a": (NOW - timedelta(hours=5)).isoformat(), "b": (NOW - timedelta(hours=5)).isoformat()}
    kept = {**watch_health.EMPTY, health.LOOKED: looked}
    assert health.due_items(kept, {"a": 4 * 3600, "b": 6 * 3600, "new": 6 * 3600}) == ["a", "new"]


# --- 起票 ---------------------------------------------------------------------------


def _row(source: str, value: float, **more: Any) -> dict[str, Any]:
    base = {"id": f"{ITEM}/{source}", "item": ITEM, "label": token_use.source_name(source), "bounds": [5, 10], "parts": {}, "broken": None}
    return {**base, "value": value, "over": value > 10, "evidence": [f"割合は {value}%"], "fixed": None, "error": None, **more}


LINES = ["## スクリプトで決まる所（機械化する）", "", "- 順番", "", "## AI の判断が要る所（AI に残す）", "", "- 優先"]


class Advising(Watching):
    """減らし方を AI に聞いた行 `asked` を覚え、`lines` を回答する外の口。"""

    def __init__(self, *rows: dict[str, Any]) -> None:
        super().__init__(rows[0])
        self.rows, self.asked, self.lines, self.failed = list(rows), list[str](), LINES, None

    def health_result(self, main: str) -> dict[str, Any]:
        return {**super().health_result(main), "rows": self.rows}

    def health_advise(self, main: str, row: Mapping[str, Any]) -> None:
        self.asked.append(row["id"])

    def health_advised(self, main: str) -> dict[str, Any]:
        return {"lines": self.lines, "error": self.failed, **SPENT}

    def private_names(self) -> list[str]:
        return ["acct-one"]


def _cycle(
    world: Advising, entry: dict[str, Any], *rows: dict[str, Any], days: float = 2, repos: Optional[Mapping[str, Any]] = None
) -> list[str]:
    """間隔がたった後に測り、AI に聞いていれば回答を反映するまで。"""
    world.rows = list(rows) or world.rows
    if entry[health.KEY] is not None:
        entry[health.KEY][health.LOOKED] = {ITEM: (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()}
    state = {**shape.initial(), "repos": {**(repos or {}), MAIN: entry}}
    out: list[str] = []
    for _ in range(3 if world.rows else 2):
        out += watch_health.observe_health(world, state, MAIN, entry)  # type: ignore[arg-type]
        if entry[health.KEY]["run"] is None:
            break
    return out


def test_超えたら_AI_を_1_回だけ呼び_機械化できる所と_AI_に残す所を分けた_Issue_を_1_件作る() -> None:
    world, entry = Advising(_row("judge", 12), _row("wake", 15), _row("run.review", 3)), shape.new_entry()
    assert len(_cycle(world, entry)) == 1
    assert world.asked == [f"{ITEM}/wake"]  # 2 つが超えても、大きい方の 1 件だけ
    [(title, body, _labels)] = world.filed
    assert "オーガナイザー" in title and all(line in body for line in LINES if line) and "15.0 %" in body
    assert 901 in entry[shape.DISCOVER_RANKS]
    [row] = entry[history.ENDED]  # 見張り自身の消費も履歴に残り、次の表に出る
    assert (row.kind, row.usage) == (history.HEALTH, SPENT)


def test_しきい値の中なら_AI_を呼ばず起票しない() -> None:
    world, entry = Advising(_row("judge", 9)), shape.new_entry()
    assert _cycle(world, entry) == [] and world.asked == [] and world.filed == []


def test_AI_に聞けなければ起票せず_次の間隔で聞き直す() -> None:
    world, entry = Advising(_row("judge", 12)), shape.new_entry()
    world.failed = "上限に当たった"
    assert _cycle(world, entry) == [] and world.filed == [] and "上限に当たった" in entry[health.KEY]["said"]
    watch_health.observe_health(world, shape.initial(), MAIN, entry)  # type: ignore[arg-type]
    assert len(world.asked) == 1  # 間隔がたつまで聞き直さない
    world.failed = None
    assert len(_cycle(world, entry)) == 1 and len(world.filed) == 1


def test_同じ先の_Issue_が開いていれば_AI_を呼ばずに数値を足す() -> None:
    world, entry = Advising(_row("judge", 12)), shape.new_entry()
    _cycle(world, entry)
    assert _cycle(world, entry, _row("judge", 14)) == []
    assert len(world.asked) == len(world.filed) == 1
    assert [n for n, _ in world.comments] == [901] and "14.0 %（前の値 12.0 %" in world.comments[0][1]


def test_起票した_Issue_が閉じたら_期間が入れ替わってから測り直し_前の値と並べて残す() -> None:
    world, entry = Advising(_row("judge", 12)), shape.new_entry()
    _cycle(world, entry)
    world.closed.add(901)
    _cycle(world, entry, _row("judge", 4))
    _cycle(world, entry)
    assert world.comments == []  # 閉じる前の分が期間に残る間は決めない
    entry[health.KEY]["items"][f"{ITEM}/judge"]["closed"] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    _cycle(world, entry)
    [(number, text)] = world.comments
    assert number == 901 and "良くなった" in text and "12.0 %" in text and "4.0 %" in text


SECRETS = ["$1,234.50", "9,800 円", "123456789012", "user@example.test", "arn:aws:rds:ap-northeast-1:123456789012:db:old", "acct-one"]


def test_起票と数値を足す文に_額とアカウントと資源の識別子が入らず_割合は残る() -> None:
    dirty = [f"値 {secret} を使う" for secret in SECRETS]
    world, entry = Advising(_row("judge", 12, evidence=["割合は 12%", *dirty])), shape.new_entry()
    world.lines = [*LINES, *dirty]
    _cycle(world, entry)
    _cycle(world, entry)
    for text in (world.filed[0][1], world.comments[0][1]):
        assert not [secret for secret in SECRETS if secret in text] and "割合は 12%" in text


def test_起票先でない計画のリポジトリの名前は_題と本文とコメントで伏せ_起票先の名前は残す() -> None:
    entry = {**shape.new_entry(), "name": "acme/tool"}
    repos = {
        "/work/x": {**shape.new_entry(), "name": "acme/secret-app"},
        "/work/hidden-api": shape.new_entry(),  # まだ名前を読んでおらず、リモートも読めない
        "/work/fork": {**shape.new_entry(), "name": "other/Tool"},  # 起票先と同じ名前
    }
    said = "acme/secret-app#5 と Secret-App の `/work/hidden-api/a.py` と other/tool を、acme/tool の secret-app-2 で読む"
    world = Advising(_row("wake", 12, label=f"応答 {said}", evidence=[said]))
    world.lines = [*LINES, said]
    _cycle(world, entry, repos=repos)
    _cycle(world, entry, repos=repos)
    for text in (*world.filed[0][:2], world.comments[0][1]):
        assert not [name for name in ("acme/secret-app", "Secret-App", "hidden-api", "other/tool") if name in text]
        assert "acme/tool の secret-app-2" in text  # 起票先と、名前の一部が同じだけの語


def test_伏せる検査は_Issue_の番号とファイルの場所と件数を残す() -> None:
    kept = "#7275 の `src/ndf/a-b.py` を 1,200 件・12.5% 減らす。https://github.com/o/r/issues/1 を見る"
    assert cost_text.without_identifiers(kept) == kept
    hidden = cost_text.without_identifiers("DBはi-0abc12345def67890で月 USD 12、10.0.0.1 と https://db.example.test/x、projects/my-app/db")
    assert not [part for part in ("i-0abc", "USD 12", "10.0.0.1", "db.example", "my-app") if part in hidden]


# --- AI に聞く 1 回（子プロセスの中身）-------------------------------------------------


def test_AI_に聞く子は_呼び出しの実例を載せて_1_回だけ呼び_回答を本文の行で返す(
    clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for n in range(5):
        ai_samples.keep_sample(clone, judge_materials.SCHEMA, f"材料 {n}", {"queue": [n]})
    told: list[str] = []
    said = {
        "cause": "毎回同じ材料を読む",
        "by_script": [{"what": "順番", "how": "番号の順"}],
        "by_ai": [{"what": "優先", "why": "文の意味"}],
    }

    def call(prompt: str, *_more: Any) -> Any:
        told.append(prompt)
        return said, Spend(0.1, tokens=Usage(1000, 200)), None

    monkeypatch.setattr(health_advice, "call_ai", call)
    folder = places.resolve("ndf-run", clone)
    health_advice.write_over_row(folder, _row("judge", 12))
    monkeypatch.chdir(clone)
    assert queue_cli.main([health_advice.OPTION]) == 0
    assert len(told) == 1 and "材料 4" in told[0] and "材料 2" in told[0] and "材料 1" not in told[0]  # 直近の 3 件だけ
    (tmp_path / health_advice.OUT).write_text(capsys.readouterr().out)
    got = health_advice.advice_result(tmp_path)
    body = "\n".join(got["lines"])
    assert body.index("機械化する") < body.index("番号の順") < body.index("AI に残す") < body.index("文の意味")
    assert got["tokens"]["input_tokens"] == 1000


def test_AI_に聞く子が落ちたら_理由と使用量を返す(clone: Path, tmp_path: Path) -> None:
    assert json_files.read_json(places.resolve("ndf-run", clone) / health_advice.IN) is None
    assert "聞けない" in health_advice.main(clone)["metrics"][health_advice.KEY]["error"]
    (tmp_path / health_advice.ERR).write_text("ImportError: x\n")
    assert "ImportError: x" in health_advice.advice_result(tmp_path)["error"]


# --- 順番 ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("more", "want"),
    [
        ({}, [5, 7, 6, 901]),
        ({shape.ORDER: [7]}, [5, 7, 6, 901]),
        ({shape.URGENT: [901]}, [901, 5, 7, 6]),
        ({shape.ORDER: [901, 5]}, [901, 5, 7, 6]),  # 人が並べたものは、その順のまま
    ],
)
def test_起票した_Issue_は_本筋の開発の_Issue_より後に並ぶ(more: dict[str, Any], want: list[int]) -> None:
    entry = {**shape.new_entry(), "queue": [901, 5, 7, 6], **more}
    mark = {**watch_health.FRESH, "issue": 901}
    entry[health.KEY] = {**watch_health.EMPTY, "items": {f"{ITEM}/judge": mark, "git-cleanup": {**watch_health.FRESH, "issue": 7}}}
    behind = watch_health.behind_issues(entry)
    assert behind == {901}  # 費用を減らすものだけ
    theme_order.arrange_themes(entry, NOW, {}, behind)
    assert entry["queue"] == want
    plan._arrange_queues({**shape.initial(), "repos": {MAIN: entry}})
    assert entry["queue"] == want
