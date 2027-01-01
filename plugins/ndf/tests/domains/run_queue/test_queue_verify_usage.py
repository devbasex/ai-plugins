"""`ndf verify --usage`（#6675）: 確かめに行く前に、すでに起きた利用の記録でマージ後の確認の行を拾い、今の `ndf verify` と同じ口
（`verify_results.apply_result`）でチェック・証拠・起票・閉じ方を書く。外の口と AI は偽物に差し替え、記録は作り物の値で書く。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import history, plan, shape, verify_cycle, verify_plan, verify_results, verify_retry, verify_usage
from ndf.domains.relay import queue_window, registry
from ndf.domains.run import release_checks
from ndf.domains.run.spend import Spend
from ndf.domains.run import start_conditions as sc

from .test_queue_plan import MAIN, _close, _quick_rest, _turn_with_wish  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify import CONTEXT, RESTART, Issues, _body, _waits
from .test_queue_verify_cycle import RECORDS, Verifying

# 2026-12-21 の停止と再開で確かめられた 2 行の形（作り物の Issue の番号で書く）
NO_PROMPT = "human: 停止と再開で確認画面が出ない"
CONTINUES = "check: trial-session: 停止と再開で会話とキューが続く"
QUEUE_PAUSED = "check: trial-session: 停止と再開でキューが中断になり、再開で続く"
FEELING = "human: 止まった感じが無いか"
DECIDE = "decide: 作り物の方針を決める"
SECRET_CWD = "/home/someone/secret-project"
# 突き合わせの AI の 1 回の使用量（作り物）
SPENT = Spend(usd=0.25)


def _summary(*rows: str) -> str:
    """バージョンの確認のまとめ（`check:` の行を持たない確認の Issue）。"""
    return f"{release_checks.MARK}\nv0.0.1 の確認\n\n## 着手の条件\n\n" + "".join(f"- {r}\n" for r in rows)


def _log(state_dir: Path, name: str, rows: Sequence[Mapping[str, Any]], version: str = "12.4.36") -> None:
    """中継のラッパー `name` の記録（`log.jsonl`）と、バージョンを持つ状態（`wrapper.json`）を書く。"""
    folder = registry.wrappers_dir(state_dir) / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / registry.STATE_FILE).write_text(json.dumps({"name": name, "version": version, "cwd": SECRET_CWD}), encoding="utf-8")
    with (folder / registry.LOG_FILE).open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


# 2026-12-21 の停止と再開の記録の形（`account_choice`・`takeover`。値は作り物）
STOP_AND_RESUME = [
    {
        "at": "2026-12-21T03:00:00+00:00",
        "section": 4,
        "kind": "account_choice",
        "scene": "start",
        "account": "acc-a",
        "reason": "使用率が低い",
    },
    {
        "at": "2026-12-21T03:00:05+00:00",
        "section": 4,
        "kind": "takeover",
        "from": "s-1",
        "to": "s-2",
        "account": "acc-a",
        "reason": "上限に達した",
    },
    {
        "at": "2026-12-21T03:00:06+00:00",
        "section": 5,
        "kind": "section",
        "session_id": "s-2",
        "account": "acc-b",
        "resume": False,
        "cwd": SECRET_CWD,
    },
    {"at": "2026-12-21T03:00:07+00:00", "section": 5, "kind": "version_probe", "claude_path": SECRET_CWD},
]


class UsageWorld(Verifying):
    """利用の記録を持ち、突き合わせの AI の回答を決まった形で返す外の口。書き込みは今の `ndf verify` と同じ `verify_results.apply_result` で行う。"""

    def __init__(self, state_dir: Path, issues: Issues, answers: Optional[Mapping[str, Mapping[str, Any]]] = None) -> None:
        super().__init__()
        self.state_dir, self.issues = state_dir, issues
        self.usage_answers = dict(answers or {})  # 行の文 → AI の回答
        self.matched: list[tuple[list[str], list[str]]] = []  # AI に渡した行の文と抜き書き
        self.fail_ai = False

    def usage_records(self, main: str, positions: Optional[Mapping[str, int]]) -> tuple[list[verify_usage.Record], dict[str, int]]:
        return verify_usage.read_usage_records(self.state_dir, main, positions, verify_usage.count_limit())

    def match_usage(
        self, main: str, rows: Sequence[Mapping[str, Any]], records: Sequence[verify_usage.Record]
    ) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        self.matched.append(([str(r["text"]) for r in rows], [r.text for r in records]))
        if self.fail_ai:
            raise RuntimeError("AI が失敗した")
        answers = {
            rid: dict(self.usage_answers[r["text"]]) for rid, r in verify_usage.row_ids(rows).items() if r["text"] in self.usage_answers
        }
        return answers, SPENT.fields()

    def apply_usage(self, main: str, row: Mapping[str, Any], settled: Mapping[str, Any]) -> dict[str, Any]:
        return verify_results.apply_result(self.issues, row, settled, verify_usage.usage_context(CONTEXT, str(settled["by"])))


def _said(answer: str, *parts: Sequence[str], reason: str = "記録で見た") -> dict[str, Any]:
    """AI の 1 行の回答。`parts` は部分ごとの E 番号。"""
    return {"answer": answer, "parts": [{"part": f"部分 {i}", "evidence": list(p)} for i, p in enumerate(parts, 1)], "reason": reason}


def _entry(bodies: Mapping[int, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    entry = {**shape.new_entry(), shape.WAITS: _waits(bodies)}
    return entry, verify_cycle.new_verify()


def _cycle(world: UsageWorld, entry: dict[str, Any], got: dict[str, Any]) -> list[dict[str, Any]]:
    return verify_cycle.observe_usage(world, MAIN, entry, got)  # type: ignore[arg-type]


def _pass_wait(monkeypatch: pytest.MonkeyPatch, got: Mapping[str, Any]) -> None:
    """失敗した突き合わせを次に呼んでよい時刻（#7491）まで、時計を進める。"""
    next_at = datetime.fromisoformat(got["ai_failures"][verify_retry.MATCHING]["next_at"])
    monkeypatch.setattr(verify_cycle, "_cycle_time", lambda: next_at)


# --- チェックを付ける ---


def test_条件をすべて満たす記録がある行に_日時とバージョンと利用の記録と_E_番号を添えてチェックが付き_確かめの結果に抜き書きが書かれる(
    tmp_path: Path,
) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME)
    issues = Issues({101: _body(CONTINUES, RESTART)})
    world = UsageWorld(tmp_path, issues, {CONTINUES: _said(verify_usage.MET, ["E1"], ["E2", "E3"])})
    entry, got = _entry(issues.bodies)
    written = _cycle(world, entry, got)
    body = issues.bodies[101]
    assert [w["checked"] for w in written] == [True]
    assert f"- [x] {CONTINUES}（確かめた: 2026-12-18T09:00Z・NDF 12.4.11・環境 利用の記録・E1 E2 E3）" in body
    results = sc.section_text(body, sc.RESULTS_HEADING) or ""
    assert "E2 2026-12-21T03:00:05+00:00 別のアカウントへの引継ぎ（引き継いだ理由 上限に達した）" in results
    assert f"- [ ] {RESTART}" not in body and f"- {RESTART}" in body  # 回答の無い行は残る
    assert 101 not in issues.closed


def test_一部しか満たさない回答_抜き書きに無い番号_対象外_人の判断の行にはチェックが付かず_decide_の行は_AI_に渡さない(
    tmp_path: Path,
) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME)
    bodies = {101: _body(QUEUE_PAUSED, CONTINUES, FEELING, DECIDE)}
    answers = {
        QUEUE_PAUSED: _said(verify_usage.MET, ["E2"], []),  # 「キューが中断になる」の部分に記録が無い
        CONTINUES: _said(verify_usage.MET, ["E9"]),  # 抜き書きに無い番号
        FEELING: _said(verify_usage.OUT),
    }
    issues = Issues(bodies)
    world = UsageWorld(tmp_path, issues, answers)
    entry, got = _entry(issues.bodies)
    assert _cycle(world, entry, got) == []
    assert issues.bodies[101] == bodies[101]  # 本文が変わらない
    assert world.matched[0][0] == [QUEUE_PAUSED, CONTINUES, FEELING]
    shown = "\n".join(world.matched[0][1])
    assert (
        SECRET_CWD not in shown and "acc-a" not in shown and "version_probe" not in shown
    )  # 作業ディレクトリ・アカウントの名前・表に無い種類を入れない
    assert len(world.matched[0][1]) == 3


def test_着手の前の人の作業だけを待つ_Issue_の行は拾わない(tmp_path: Path) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME)
    issues = Issues({101: _body("human: 作り物のキーを設定する")})
    world = UsageWorld(tmp_path, issues)
    entry, got = _entry(issues.bodies)
    assert _cycle(world, entry, got) == [] and world.matched == []


def test_通らなかったことが記録に出た行は_チェックを付けずに不具合を起票して指す(tmp_path: Path) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME)
    issues = Issues({101: _body(CONTINUES)})
    world = UsageWorld(tmp_path, issues, {CONTINUES: _said(verify_usage.FAILED, ["E2"], reason="引継ぎの後に会話が続かなかった")})
    entry, got = _entry(issues.bodies)
    written = _cycle(world, entry, got)
    assert written[0]["filed"] == "https://github.com/o/r/issues/900" and written[0]["checked"] is False
    assert f"- [x] {CONTINUES}" not in issues.bodies[101]
    assert issues.filed[0][0] == f"確かめで通らなかった: {CONTINUES}"


# --- 閉じる ---


def test_最後の行にチェックが付いた_Issue_は今の_ndf_verify_と同じ閉じ方で閉じ_一部の_Issue_は閉じない(tmp_path: Path) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME)
    issues = Issues({101: _body(CONTINUES), 102: _body(CONTINUES, RESTART)})
    world = UsageWorld(tmp_path, issues, {CONTINUES: _said(verify_usage.MET, ["E1"], ["E2"])})
    entry, got = _entry(issues.bodies)
    _cycle(world, entry, got)
    assert issues.closed == {101}
    assert issues.notes[101] == f"マージ後の確かめ（{CONTINUES}）が済み、着手の条件がすべて済んだ"


# --- AI を呼ぶ頻度 ---


def test_記録が増えない周は_AI_を呼ばず_AI_が失敗した周の後は同じ記録を渡し直す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME[:1])
    issues = Issues({101: _body(CONTINUES)})
    world = UsageWorld(tmp_path, issues)
    entry, got = _entry(issues.bodies)
    _cycle(world, entry, got)
    _cycle(world, entry, got)
    assert len(world.matched) == 1  # 増えていない 2 周目は呼ばない
    _log(tmp_path, "w1", STOP_AND_RESUME[1:2])
    _log(tmp_path, "w1", STOP_AND_RESUME[3:])  # 表に無い種類は増えても数えない
    world.fail_ai = True
    _cycle(world, entry, got)
    world.fail_ai = False
    _pass_wait(monkeypatch, got)
    _cycle(world, entry, got)
    assert len(world.matched) == 3 and world.matched[1][1] == world.matched[2][1]  # 失敗した周の記録を渡し直す
    assert [len(m[1]) for m in world.matched] == [1, 1, 1]
    _cycle(world, entry, got)
    assert len(world.matched) == 3


def test_件数の上限を超えた記録は次の周に読む(tmp_path: Path) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME[:1])
    first, at = verify_usage.read_usage_records(tmp_path, MAIN, None, 2)
    _log(tmp_path, "w1", STOP_AND_RESUME[1:])
    _log(tmp_path, "w2", [{**STOP_AND_RESUME[0], "at": "2026-12-21T02:00:00+00:00"}])
    got, after = verify_usage.read_usage_records(tmp_path, MAIN, at, 2)
    rest, _ = verify_usage.read_usage_records(tmp_path, MAIN, after, 2)
    assert len(first) == 1
    assert [r.at for r in got] == ["2026-12-21T02:00:00+00:00", "2026-12-21T03:00:05+00:00"]
    assert [r.at for r in rest] == ["2026-12-21T03:00:06+00:00"]


class _Counted:
    """読んだバイト数を `sizes` の `name` に足すファイル。"""

    def __init__(self, file: Any, sizes: dict[str, int], name: str) -> None:
        self.file, self.sizes, self.name = file, sizes, name

    def __enter__(self) -> "_Counted":
        return self

    def __exit__(self, *_: object) -> None:
        self.file.close()

    def seek(self, offset: int) -> int:
        return int(self.file.seek(offset))

    def read(self) -> Any:
        data = self.file.read()
        self.sizes[self.name] = self.sizes.get(self.name, 0) + len(data)
        return data


def _history(state_dir: Path, day: str, text: str) -> None:
    """計画の履歴の `day` のファイルに `text` を書き足す。"""
    folder = queue_window.folder_of(state_dir) / "history"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{day}.jsonl").open("a", encoding="utf-8") as f:
        f.write(text)


def _ended(at: str) -> str:
    """計画の履歴の、数える 1 行（改行で終わる）。"""
    return json.dumps({"at": at, "repo": MAIN, "kind": "run", "event": "end", "name": "#7・日本語", "ok": True}, ensure_ascii=False) + "\n"


def test_覚えた位置から後ろのバイトだけを読む(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME[:2])
    for day in ("2026-12-20", "2026-12-21"):
        _history(tmp_path, day, _ended(f"{day}T04:00:00+00:00"))
    _, at = verify_usage.read_usage_records(tmp_path, MAIN, None, 10)
    sizes: dict[str, int] = {}
    opened = Path.open

    def counted(path: Path, *args: Any, **kwargs: Any) -> Any:
        file = opened(path, *args, **kwargs)
        return _Counted(file, sizes, path.name) if path.suffix == ".jsonl" else file

    with monkeypatch.context() as patched:
        patched.setattr(Path, "open", counted)
        same = verify_usage.read_usage_records(tmp_path, MAIN, at, 10)
    assert same == ([], at)
    assert sum(sizes.values()) == 0

    added = _ended("2026-12-21T05:00:00+00:00")
    _history(tmp_path, "2026-12-21", added)
    _log(tmp_path, "w1", STOP_AND_RESUME[2:3])
    log = registry.wrappers_dir(tmp_path) / "w1" / registry.LOG_FILE
    with monkeypatch.context() as patched:
        patched.setattr(Path, "open", counted)
        verify_usage.read_usage_records(tmp_path, MAIN, at, 10)
    grown = {registry.LOG_FILE: log.stat().st_size - at["relay:w1"], "2026-12-21.jsonl": len(added.encode())}
    assert {name: size for name, size in sizes.items() if size} == grown


def test_書きかけの行は返さず_書き終えた周にその行の初めから読む(tmp_path: Path) -> None:
    first, second, third = (_ended(f"2026-12-21T0{hour}:00:00+00:00") for hour in (4, 5, 6))
    key, start = "history:2026-12-21.jsonl", len(first.encode())
    _history(tmp_path, "2026-12-21", first + second[:-9])
    got, at = verify_usage.read_usage_records(tmp_path, MAIN, None, 10)
    assert ([r.start for r in got], at) == ([0], {key: start})
    assert verify_usage.read_usage_records(tmp_path, MAIN, at, 10) == ([], at)
    _history(tmp_path, "2026-12-21", second[-9:] + third)
    got, after = verify_usage.read_usage_records(tmp_path, MAIN, at, 10)
    assert [(r.at, r.start) for r in got] == [
        ("2026-12-21T05:00:00+00:00", start),
        ("2026-12-21T06:00:00+00:00", start + len(second.encode())),
    ]
    assert after == {key: len((first + second + third).encode())}


def test_計画の履歴は自分のリポジトリの行だけを読み_周ごとの判断と突き合わせ自身の行は数えない(tmp_path: Path) -> None:
    folder = queue_window.folder_of(tmp_path) / "history"
    folder.mkdir(parents=True)
    rows = [
        {"at": "2026-12-21T04:00:00+00:00", "version": "12.4.36", "repo": MAIN, "kind": "run", "event": "end", "name": "#7", "ok": True},
        {
            "at": "2026-12-21T04:00:01+00:00",
            "version": "12.4.36",
            "repo": "/other",
            "kind": "run",
            "event": "end",
            "name": "#8",
            "ok": True,
        },
        {"at": "2026-12-21T04:00:02+00:00", "version": "12.4.36", "repo": MAIN, "kind": "judge", "event": "end", "name": None, "ok": True},
        {
            "at": "2026-12-21T04:00:03+00:00",
            "version": "12.4.36",
            "repo": MAIN,
            "kind": history.USAGE,
            "event": "end",
            "name": None,
            "ok": True,
        },
    ]
    (folder / "2026-12-21.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    got, _ = verify_usage.read_usage_records(tmp_path, MAIN, None, 10)
    assert [r.text for r in got] == [
        "2026-12-21T04:00:00+00:00 計画の終わり（処理 run、Issue #7、成否 True） NDF 12.4.36・" + verify_usage.platform.system()
    ]


# --- 2026-12-21 の停止と再開 ---


def test_2026_12_21_の停止と再開の記録で_2_行が確かめられる(tmp_path: Path) -> None:
    _log(tmp_path, "linux", STOP_AND_RESUME[:2])
    _log(tmp_path, "macos", STOP_AND_RESUME[2:])
    issues = Issues({6471: _summary(NO_PROMPT, FEELING), 1248: _body(CONTINUES)})
    answers = {NO_PROMPT: _said(verify_usage.MET, ["E1", "E2"]), CONTINUES: _said(verify_usage.MET, ["E2"], ["E3"])}
    world = UsageWorld(tmp_path, issues, answers)
    entry, got = _entry(issues.bodies)
    written = _cycle(world, entry, got)
    assert [(w["issue"], w["checked"]) for w in written] == [(6471, True), (1248, True)]
    assert f"- [x] {NO_PROMPT}（確かめた: 2026-12-18T09:00Z・NDF 12.4.11・環境 利用の記録・E1 E2）" in issues.bodies[6471]
    assert issues.closed == {1248}  # まとめの Issue は人の感じ方の行が残るので閉じない
    assert entry[shape.WAITS][1]["awaiting"][0]["met"] is True


# --- 確かめの Issue に並べない ---


class TurnWorld(Verifying):
    """`plan.turn` の周で、利用の記録の行を拾う外の口。"""

    def __init__(self, checked: str) -> None:
        super().__init__()
        self.checked = checked

    def usage_records(self, main: str, positions: Optional[Mapping[str, int]]) -> tuple[list[verify_usage.Record], dict[str, int]]:
        return [verify_usage.Record("2026-12-21T03:00:05+00:00", "引継ぎ", "relay:w1", 0)], {"relay:w1": 10}

    def match_usage(self, main: str, rows: Sequence[Mapping[str, Any]], records: Any) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        answers = {rid: _said(verify_usage.MET, ["E1"]) for rid, r in verify_usage.row_ids(rows).items() if r["text"] == self.checked}
        return answers, SPENT.fields()

    def apply_usage(self, main: str, row: Mapping[str, Any], settled: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(("apply_usage", row["issue"], row["text"]))
        return {"result": verify_results.PASSED, "checked": True, "closed": False, "filed": None}


def test_利用の記録で済んだ行は_同じ周の確かめの_Issue_に並ばない(tmp_path: Path) -> None:
    world = TurnWorld(CONTINUES)
    world.waiting = {101: {"updated_at": "t1", "body": _body(CONTINUES)}, 102: {"updated_at": "t1", "body": _body(RESTART)}}
    plan.turn(tmp_path, world, [MAIN])
    assert world.of("apply_usage") == [("apply_usage", 101, CONTINUES)]
    assert [c[2] for c in world.of("file_verify")] == [(102,)]  # 101 の行は確かめに行かない


def _usage_history(folder: Path) -> list[dict[str, Any]]:
    """計画の履歴のうち、利用の記録の突き合わせの行。"""
    lines = [json.loads(line) for path in sorted((folder / history.FOLDER).glob("*.jsonl")) for line in path.read_text().splitlines()]
    return [r for r in lines if r["kind"] == history.USAGE]


def test_周で_AI_に突き合わせさせた_1_回は_回答の内訳と使用量を添えて計画の履歴に残る(tmp_path: Path) -> None:
    world = TurnWorld(CONTINUES)
    world.waiting = {101: {"updated_at": "t1", "body": _body(CONTINUES)}, 102: {"updated_at": "t1", "body": _body(RESTART)}}
    plan.turn(tmp_path, world, [MAIN])
    [row] = _usage_history(tmp_path)
    assert (row["repo"], row["event"], row["ok"], row["usage"]["usd"]) == (MAIN, history.END, True, SPENT.usd)
    assert row["reason"] == "行 2・記録 1・満たす 1・通らなかった 0・足りない 0・対象外 0・書いた 1"


def test_突き合わせの_AI_が失敗した周も_失敗として計画の履歴に残り_AI_を呼ばない周は残らない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME[:1])
    issues = Issues({101: _body(CONTINUES)})
    world = UsageWorld(tmp_path, issues)
    world.fail_ai = True
    entry, got = _entry(issues.bodies)
    _cycle(world, entry, got)
    world.fail_ai = False
    _pass_wait(monkeypatch, got)
    _cycle(world, entry, got)
    _cycle(world, entry, got)  # 記録が増えていないので AI を呼ばない
    history.write_ended(tmp_path, MAIN, entry)
    rows = _usage_history(tmp_path)
    assert [(r["ok"], r["reason"]) for r in rows] == [
        (False, "行 1・記録 1・満たす 0・通らなかった 0・足りない 0・対象外 0・書いた 0"),
        (True, "行 1・記録 1・満たす 0・通らなかった 0・足りない 0・対象外 0・書いた 0"),
    ]
    assert "AI が失敗した" in rows[0]["error"]


def test_人が_ndf_verify_usage_を打つと_巡回と同じ関数で条件待ちの_Issue_を読んで拾う(tmp_path: Path) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME)
    issues = Issues({101: _body(CONTINUES)})
    world = UsageWorld(tmp_path, issues, {CONTINUES: _said(verify_usage.MET, ["E1"], ["E2"])})
    world.waiting = {101: {"updated_at": "t1", "body": issues.bodies[101]}}
    written = verify_cycle.usage_once(world, MAIN)  # type: ignore[arg-type]
    assert [(w["issue"], w["checked"], w["closed"]) for w in written] == [(101, True, True)]


def test_記録を読めない周と_元の_Issue_に書けない周は_読んだ位置を進めず_書けた分だけを返す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME)
    issues = Issues({101: _body(CONTINUES), 102: _body(RESTART)})
    said = _said(verify_usage.MET, ["E1"], ["E2", "E3"])
    world = UsageWorld(tmp_path, issues, {CONTINUES: said, RESTART: said})
    entry, got = _entry(issues.bodies)
    before, write = got["usage_at"], world.apply_usage

    def broken(main: str, row: Mapping[str, Any], settled: Mapping[str, Any]) -> dict[str, Any]:
        if row["issue"] == 102:
            raise RuntimeError("切れた")
        return write(main, row, settled)

    monkeypatch.setattr(world, "apply_usage", broken)
    assert [w["issue"] for w in _cycle(world, entry, got)] == [101]
    assert got["usage_at"] == before
    history.write_ended(tmp_path, MAIN, entry)
    [noted] = _usage_history(tmp_path)
    assert noted["ok"] is False and noted["reason"].endswith("書いた 1") and noted["error"] == "#102 に書けない: RuntimeError: 切れた"

    def unread(*_: Any) -> Any:
        raise RuntimeError("読めない")

    monkeypatch.setattr(world, "usage_records", unread)
    assert _cycle(world, entry, got) == [] and got["usage_at"] == before


def test_現状固定_変更が届いていない行と_開発の記録で測る行は_AI_に渡さない(tmp_path: Path) -> None:
    _log(tmp_path, "w1", STOP_AND_RESUME)
    issues = Issues({101: _body(CONTINUES, RESTART, RECORDS)})
    world = UsageWorld(tmp_path, issues)
    entry, got = _entry(issues.bodies)
    got["unarrived"] = {verify_plan.line_key({"issue": 101, "text": RESTART}): {}}
    assert _cycle(world, entry, got) == []
    assert [rows for rows, _ in world.matched] == [[CONTINUES]]
