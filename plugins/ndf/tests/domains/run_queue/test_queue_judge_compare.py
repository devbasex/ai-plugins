"""判断の AI の比べ方（設定 `queue.judge_talk` の `compare`。#7567）: 計画は `fresh` の回答だけを使い、同じ材料をほかの形にも解かせて
件数で区切って記録し、形の名前を伏せた採点と、対の差の集計を出す。"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.adapters import private_rows
from ndf.contracts import limits, result
from ndf.core import settings
from ndf.core.converge.participants import READ_TOOLS
from ndf.domains.hooks import out_of_scope
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import judge_compare, judge_compare_decide
from ndf.domains.queue import world as world_mod
from ndf.domains.records.usage_decide import Usage
from ndf.domains.run import outside as outside_mod
from ndf.domains.run import talk_form_decide
from ndf.domains.run.ai import Called, Failed, Launch, Talked, Unreceived
from ndf.domains.run.spend import Spend

FRESH, RESUME, SECRETARY, RULES = judge_compare_decide.FORMS
NEAR = {"limited": False, "near": True, "reset_at": None}


class Desk:
    """判断を打つ計画の側と、起動された子の代わり。AI の口（`call_talk`）だけを偽物にし、形ごとの回答か失敗 `acts` を返す。"""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, talk: str = "compare", count: int = 120):
        self.main = tmp_path / "main"
        (self.main / ".ndf").mkdir(parents=True)
        told = {"version": 1, "queue": {"judge_talk": talk, "judge_compare_count": count}}
        (self.main / ".ndf/settings.json").write_text(json.dumps(told), encoding="utf-8")
        self.folder = tmp_path / "queue"
        self.launches: list[tuple[str, str, Launch]] = []
        self.started: list[str] = []
        self.closed: list[str] = []
        self.usage: list[dict[str, Any]] = []
        self.acts: dict[str, Callable[[], dict[str, Any]]] = {}
        monkeypatch.setattr(judge_compare.queue_window, "folder_of", lambda _state_dir: self.folder)
        monkeypatch.setattr(judge_compare.places, "resolve", lambda name, _cwd: tmp_path / name)
        monkeypatch.setattr(outside_mod, "call_talk", self._call)
        monkeypatch.setattr(judge_compare, "Git", lambda main: SimpleNamespace(remote_repo=lambda: "o/r"))
        monkeypatch.setattr(judge_compare.secretary, "close_talk", lambda run, main, key: self.closed.append(key))
        monkeypatch.setattr(judge_compare, "LAUNCH", lambda main, args: self.started.append(args[-1]))
        self.world = world_mod.World(1)
        monkeypatch.setattr(self.world, "_git", lambda main: SimpleNamespace(remote_repo=lambda: "o/r"))
        monkeypatch.setattr(self.world, "usage", lambda: self.usage)

    def _call(self, prompt: str, cwd: Path, seconds: float, schema: str, launch: Launch) -> Called:
        arm = RULES if out_of_scope.rule_text() in prompt else launch.arm or FRESH
        self.launches.append((arm, prompt, launch))
        answer = self.acts[arm]() if arm in self.acts else {"queue": [1]}
        form = judge_compare_decide.FORMS[arm]
        talk = None if launch.talk is None else Talked(launch.talk, form, None if form == FRESH else f"s-{len(self.launches)}")
        return Called(answer, Spend(0.1, tokens=Usage(10, 5, 20, 300)), None, talk)

    def judge(self) -> dict[str, Any]:
        return self.world.judge(str(self.main), {"repo": "o/r"})[0]

    def judge_with_others(self) -> dict[str, Any]:
        """判断 1 回と、起動された子の本体。"""
        before = len(self.started)
        got = self.judge()
        for judgment in self.started[before:]:
            judge_compare.solve_others(self.main, judgment)
        return got

    @property
    def store(self) -> Path:
        return self.folder / judge_compare.FOLDER

    def rows(self) -> list[dict[str, Any]]:
        return private_rows.whole_rows(self.store / judge_compare.ROWS)

    def summary(self) -> dict[str, Any]:
        got = judge_compare.compare_summary(self.folder, self.main)
        assert got is not None
        return got


def _failing(exc: Exception) -> Callable[[], dict[str, Any]]:
    def act() -> dict[str, Any]:
        raise exc

    return act


# --- 設定と件数 ----------------------------------


def test_設定で比べ方を選べ_数の既定は_120_で_日ごとに替える_ab_は選べない() -> None:
    form = settings.definition("queue.judge_talk").schema
    assert form["enum"] == [*talk_form_decide.ARMS, talk_form_decide.COMPARE] and form["default"] == FRESH
    assert settings.definition("queue.judge_compare_count").schema["default"] == 120


def test_比べた判断が数に達したら自分で止まり_fresh_だけで判断する(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, count=2)
    desk.judge_with_others()
    assert desk.closed == []
    desk.judge_with_others()
    assert desk.closed == ["supervisor:o/r:judge"]  # 数がそろったら常駐の会話を止める
    desk.launches.clear()
    assert desk.judge_with_others() == {"queue": [1]}
    assert [arm for arm, _, _ in desk.launches] == [FRESH]
    assert (desk.summary()["compared"], len(desk.started)) == (2, 2)


def test_比べ方を選ばなければ_ほかの形を呼ばず何も残さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, talk=FRESH)
    desk.judge_with_others()
    assert desk.started == [] and not desk.store.exists()


# --- 計画に使うのは fresh だけ ----------------------------------


def test_同じ材料を_4_つの形に解かせ_計画には_fresh_の回答だけを返す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.acts = {arm: (lambda n=n: {"queue": [n]}) for n, arm in enumerate((FRESH, RESUME, SECRETARY, RULES), 1)}  # type: ignore[misc]
    assert desk.judge() == {"queue": [1]}  # 子がまだ 1 つも解いていなくても、計画は待たずに進む
    judge_compare.solve_others(desk.main, desk.started[0])
    prompts = {arm: prompt for arm, prompt, _ in desk.launches}
    assert set(prompts) == {FRESH, RESUME, SECRETARY, RULES}
    assert prompts[RESUME] == prompts[SECRETARY] == prompts[FRESH]


def test_issue_7626_fresh_rules_の指示は_設定が真のときのレフェリーの指示と同じになる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.judge_with_others()
    prompts = {arm: prompt for arm, prompt, _ in desk.launches}
    assert out_of_scope.rule_text() not in prompts[FRESH]  # 設定 `queue.judge_out_of_scope` の既定は偽
    assert prompts[RULES] == prompts[FRESH] + out_of_scope.referee_section()
    # 本番の側: 設定を真にして、比べずに 1 回判断する
    told = {"version": 1, "queue": {"judge_talk": FRESH, "judge_out_of_scope": True}}
    (desk.main / ".ndf/settings.json").write_text(json.dumps(told), encoding="utf-8")
    desk.launches.clear()
    desk.judge()
    assert [prompt for _, prompt, _ in desk.launches] == [prompts[RULES]]


def test_ほかの形が失敗しても_ほかの形の記録を残し_計画の判断は変わらない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.acts = {RESUME: _failing(Failed("AI の呼び出しに失敗した: 時間切れ")), SECRETARY: _failing(RuntimeError("tmux"))}
    assert desk.judge_with_others() == {"queue": [1]}
    errors = {r["arm"]: r["error"] for r in desk.rows()}
    assert errors == {FRESH: None, RESUME: "Failed: AI の呼び出しに失敗した", SECRETARY: "RuntimeError: tmux", RULES: None}
    assert desk.summary()["compared"] == 1  # 失敗も比べる結果なので数える


def test_issue_7810_常駐の会話が指示を受けられなかった判断は_数えずに外した数を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(tmp_path, monkeypatch, count=1)
    desk.acts = {
        SECRETARY: _failing(Unreceived("セクレタリー s が起動の画面で止まり、指示を受けられなかった: Yes, add it", transient=True))
    }
    desk.judge_with_others()
    assert (desk.summary()["compared"], desk.summary()["unreceived"]) == (0, 1)
    assert desk.closed == []  # 数がそろっていないので、まだ比べる
    row = next(r for r in desk.rows() if r["arm"] == SECRETARY)
    assert row["error"] == "Unreceived: セクレタリー s が起動の画面で止まり、指示を受けられなかった"
    desk.acts = {}
    desk.judge_with_others()
    assert (desk.summary()["compared"], desk.summary()["unreceived"]) == (1, 1)


def test_issue_7810_外した判断の数を_report_の結果で読める(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.acts = {SECRETARY: _failing(Unreceived("止まった"))}
    desk.judge_with_others()
    monkeypatch.setattr(queue_cli.places, "main_dir", lambda _cwd: desk.main)
    monkeypatch.setattr(queue_cli.places, "prepare", lambda _name, _cwd: desk.folder)
    capsys.readouterr()
    assert queue_cli.main(["--report"]) == 0
    shown = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["metrics"]["judge_compare"]
    assert (shown["compared"], shown["unreceived"]) == (0, 1)


# `secretary.Unanswered` の理由と同じ形。指示 ID の `:` で切れて残る
TIMED_OUT = "セクレタリー secretary-judge-o-r が 300 秒で指示 supervisor:o/r:judge:1 に回答しなかった"


def test_issue_7810_常駐の会話が指示を受けた後の時間の上限の失敗は_比べた結果に数える(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.acts = {SECRETARY: _failing(Failed(TIMED_OUT, transient=True))}
    desk.judge_with_others()
    assert (desk.summary()["compared"], desk.summary()["unreceived"]) == (1, 0)


@pytest.mark.parametrize(
    ("arm", "reason", "counts"),
    [(SECRETARY, TIMED_OUT, (0, 1)), (SECRETARY, "回答の形に合わない", (1, 0)), (RESUME, TIMED_OUT, (1, 0))],
)
def test_issue_7810_直る前の記録は_常駐の会話の時間の上限の失敗だけを_比べた数から外す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arm: str, reason: str, counts: tuple[int, int]
) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.acts = {arm: _failing(Failed(reason))}
    desk.judge_with_others()
    path = desk.store / judge_compare.ROWS
    old = [{k: v for k, v in r.items() if k != judge_compare_decide.UNRECEIVED} for r in desk.rows()]  # 前のバージョンの記録には項目が無い
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in old), encoding="utf-8")
    assert (desk.summary()["compared"], desk.summary()["unreceived"]) == counts


@pytest.mark.parametrize("broken", ["LAUNCH", "usage"])
def test_比べる呼び出しを始められなくても_計画の判断は変わらない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str) -> None:
    desk = Desk(tmp_path, monkeypatch)

    def fails(*_a: Any, **_kw: Any) -> Any:
        raise OSError("起動できない")

    monkeypatch.setattr(*((judge_compare, "LAUNCH") if broken == "LAUNCH" else (desk.world, "usage")), fails)
    assert desk.judge() == {"queue": [1]}


def test_fresh_が失敗したら今と同じに失敗を返し_比べた判断に数えない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.acts = {FRESH: _failing(Failed("落ちた"))}
    with pytest.raises(Failed, match="落ちた"):
        desk.judge()
    judge_compare.solve_others(desk.main, desk.started[0])
    assert desk.summary()["compared"] == 0


def test_比べる呼び出しは計画の判断と同じ読むだけの_Tool_で_作業場所に閉じ込める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.judge_with_others()
    assert len(desk.launches) == 4
    assert {launch.tools for _, _, launch in desk.launches} == {READ_TOOLS}
    assert all(desk.main in launch.readable for _, _, launch in desk.launches)


def test_続ける会話には前の判断の会話を渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.judge_with_others()
    desk.judge_with_others()
    first, second = (launch.prior for arm, _, launch in desk.launches if arm == RESUME)
    session = next(r["talk"]["session"] for r in desk.rows() if r["arm"] == RESUME)
    assert first is None and second is not None and second["session"] == session


# --- 飛ばす ----------------------------------


def test_使用量の上限に近いと比べる呼び出しを飛ばし_fresh_は続け_数に入れない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.usage = [NEAR]
    assert desk.judge() == {"queue": [1]}
    assert desk.started == []
    assert (desk.summary()["compared"], desk.summary()["skipped"]) == (0, {judge_compare.USAGE: 1})


def test_前の判断の比べる呼び出しが動いていれば飛ばす(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.judge()
    with judge_compare._compare_lock(desk.store, str(desk.main)):
        assert desk.judge() == {"queue": [1]}
    assert len(desk.started) == 1 and desk.summary()["skipped"] == {judge_compare.BUSY: 1}


# --- 記録と片付け ----------------------------------


def test_判断ごと形ごとの数と理由を残し_回答と材料は所有者だけが読める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.judge_with_others()
    row = next(r for r in desk.rows() if r["arm"] == RESUME)
    assert (row["new_tokens"], row["cache_read_tokens"]) == (30, 300)
    assert {"seconds", "error", "back_to_fresh", "restarted"} <= set(row)
    (path,) = (desk.store / judge_compare.TEXTS).glob("*.jsonl")
    texts = private_rows.whole_rows(path)
    assert "o/r" in texts[0]["prompt"] and {t["arm"]: t["answer"] for t in texts[1:]} == dict.fromkeys(
        judge_compare_decide.FORMS, {"queue": [1]}
    )
    assert stat.S_IMODE(desk.store.stat().st_mode) == 0o700 and stat.S_IMODE(path.stat().st_mode) == 0o600


def test_残す日数を過ぎたら回答_材料_書き出しを消し_数は残して比べ直さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, count=1)
    desk.acts = {RESUME: lambda: {"queue": [2]}}
    desk.judge_with_others()
    exported = Path(judge_compare.export_blind(desk.folder, desk.main)["metrics"]["export"])
    now, days = datetime.now(timezone.utc), int(limits.value(judge_compare.KEEP, "count"))
    judge_compare.prune_texts(desk.folder, now + timedelta(days=days - 1))
    assert list((desk.store / judge_compare.TEXTS).glob("*.jsonl")) and exported.exists()
    judge_compare.prune_texts(desk.folder, now + timedelta(days=days + 1))
    assert not list((desk.store / judge_compare.TEXTS).iterdir()) and not exported.exists()
    desk.judge()
    assert len(desk.started) == 1  # 数の記録が残るので、もう一度始めない


def test_会話の項目は形ごとに残し_失敗は会話もトークンの量も持たない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.acts = {RESUME: _failing(Failed("落ちた: 理由", spent=Spend(0.2, tokens=Usage(1, 2, 3, 4), unread=1)))}
    desk.judge_with_others()
    rows = {r["arm"]: r for r in desk.rows()}
    kept = str(judge_compare.secretary.talk_dir(desk.main, rows[SECRETARY]["talk"]["session"]))
    assert {arm: r["folder"] for arm, r in rows.items()} == {FRESH: None, RESUME: None, SECRETARY: kept, RULES: None}
    assert {arm: r["form"] for arm, r in rows.items()} == judge_compare_decide.FORMS
    names = ("new_tokens", "cache_read_tokens", "usd", "error", "back_to_fresh", "restarted", "talk")
    assert [rows[RESUME][n] for n in names] == [None, None, 0.2, "Failed: 落ちた", None, None, None]
    assert list(rows[SECRETARY]) == [
        "judgment", "repo", "arm", "at", "seconds", *names[:4], "unreceived", "form", "back_to_fresh", "restarted", "talk", "folder",
    ]  # fmt: skip


def test_片付けは日数を過ぎたリポジトリの会話の記録と_記録の無い古い材料だけを消す(tmp_path: Path) -> None:
    store, now = tmp_path / judge_compare.FOLDER, datetime.now(timezone.utc)
    aged = now - timedelta(days=int(limits.value(judge_compare.KEEP, "count")) + 1)
    texts = store / judge_compare.TEXTS
    exports = store / judge_compare.EXPORTS
    for made in (texts, exports, tmp_path / "old", tmp_path / "new"):
        made.mkdir(parents=True)
    ages = {"old": aged, "new": now}
    for repo, at in ages.items():
        transcript = tmp_path / f"{repo}.jsonl"
        for path in (texts / f"{repo}.jsonl", texts / f"{repo}.jsonl.lock", texts / f"stray-{repo}.jsonl", transcript):
            path.touch()
        os.utime(texts / f"stray-{repo}.jsonl", (at.timestamp(), at.timestamp()))
        (exports / f"{judge_compare._store_key(repo)}.json").touch()
        row = {
            "judgment": repo,
            "repo": repo,
            "at": at.isoformat(),
            "talk": {"transcript": str(transcript)},
            "folder": str(tmp_path / repo),
        }
        private_rows.write_row(store / judge_compare.ROWS, row)
        # 会話を残さなかった呼び出しと、全文がもう無い判断
        private_rows.write_row(store / judge_compare.ROWS, {**row, "judgment": f"gone-{repo}", "talk": None, "folder": None})
    judge_compare.prune_texts(tmp_path, now)
    assert sorted(p.name for p in texts.iterdir()) == ["new.jsonl", "new.jsonl.lock", "stray-new.jsonl"]
    assert [p.name for p in exports.iterdir()] == [f"{judge_compare._store_key('new')}.json"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [judge_compare.FOLDER, "new", "new.jsonl"]
    assert len(private_rows.whole_rows(store / judge_compare.ROWS)) == 4


# --- 採点 ----------------------------------


def _exported(desk: Desk) -> list[dict[str, Any]]:
    path = Path(judge_compare.export_blind(desk.folder, desk.main)["metrics"]["export"])
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    return json.loads(path.read_text(encoding="utf-8"))["to_grade"]


def test_回答が違う判断だけを_形の名前を伏せ_並びを入れ替えて書き出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.acts = {RULES: lambda: {"queue": [1], "evidence": "書き方だけが違う"}}
    desk.judge_with_others()
    desk.acts = {arm: (lambda n=n: {"queue": [n]}) for n, arm in enumerate((FRESH, RESUME, SECRETARY, RULES), 1)}  # type: ignore[misc]
    monkeypatch.setattr(judge_compare.random, "sample", lambda found, size: list(reversed(found)))
    desk.judge_with_others()
    (item,) = _exported(desk)
    assert item["judgment"] == desk.started[1]
    order = sorted((FRESH, RESUME, SECRETARY, RULES), reverse=True)
    numbers = {FRESH: 1, RESUME: 2, SECRETARY: 3, RULES: 4}
    assert item["answers"] == {label: {"queue": [numbers[arm]]} for label, arm in zip("ABCD", order)}
    assert set(item) == {"judgment", "prompt", "answers"}
    monkeypatch.setattr(judge_compare.random, "sample", lambda found, size: list(found))
    assert _exported(desk) == [item]  # もう一度書き出しても同じ記号にする


def test_採点の結果を戻すと形ごとの集計が出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    desk.acts = {RESUME: lambda: {"queue": [2]}}
    desk.judge_with_others()
    (item,) = _exported(desk)
    points = {label: 5 if answer == {"queue": [2]} else 3 for label, answer in item["answers"].items()}
    path = tmp_path / "grades.json"
    path.write_text(json.dumps({"grades": [{"judgment": item["judgment"], "scores": points}]}), encoding="utf-8")
    got = judge_compare.grade(desk.folder, desk.main, path)
    arms = {a["arm"]: a for a in got["metrics"]["judge_compare"]["arms"]}
    assert {arm: a["means"]["score"] for arm, a in arms.items()} == {FRESH: 3, RESUME: 5, SECRETARY: 3, RULES: 3}
    assert (arms[RESUME]["diffs"]["score"]["count"], arms[RESUME]["diffs"]["score"]["mean"]) == (1, 2)


@pytest.mark.parametrize("grade", [{"judgment": "無い", "scores": {"A": 1}}, {"judgment": "無い", "scores": {"A": "良い"}}])
def test_書き出していない判断や点でない採点は_何も残さず断る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, grade: dict[str, Any]
) -> None:
    desk = Desk(tmp_path, monkeypatch)
    path = tmp_path / "grades.json"
    path.write_text(json.dumps({"grades": [grade]}), encoding="utf-8")
    assert judge_compare.grade(desk.folder, desk.main, path)["status"] == "stopped"
    assert not (desk.store / judge_compare.GRADES).exists()


@pytest.mark.parametrize(
    ("argv", "called"),
    [
        (["--judge-compare-run", "j-1"], ("solve_others", "j-1")),
        (["--judge-export"], ("export_blind", None)),
        (["--judge-grade", "g.json"], ("grade", Path("g.json"))),
    ],
)
def test_ndf_supervisor_の引数から_比べる呼び出しと書き出しと採点の受け取りを行う(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], called: tuple[str, Any]
) -> None:
    seen: list[tuple[str, Any]] = []
    done = result.result(judge_compare.TOOL, result.OK, "済み")
    monkeypatch.setattr(queue_cli.places, "main_dir", lambda _cwd: tmp_path)
    monkeypatch.setattr(queue_cli.places, "prepare", lambda _name, _cwd: tmp_path)
    monkeypatch.setattr(judge_compare, "solve_others", lambda _main, judgment: seen.append(("solve_others", judgment)) or done)
    monkeypatch.setattr(judge_compare, "export_blind", lambda _folder, _main: seen.append(("export_blind", None)) or done)
    monkeypatch.setattr(judge_compare, "grade", lambda _folder, _main, path: seen.append(("grade", path)) or done)
    assert queue_cli.main(argv) == 0
    assert seen == [called]


# --- 集計 ----------------------------------


def _row(judgment: int, arm: str, seconds: float, error: Optional[str] = None, form: Optional[str] = None) -> dict[str, Any]:
    fallback = None if form is None else talk_form_decide.UNAVAILABLE
    return {
        "judgment": str(judgment), "arm": arm, "seconds": seconds, "new_tokens": 10, "cache_read_tokens": 100, "error": error,
        "form": form or judge_compare_decide.FORMS[arm], "back_to_fresh": fallback, "restarted": None,
    }  # fmt: skip


def test_集計は同じ判断どうしの差の平均と信頼限界と使った件数を出す() -> None:
    # 判断ごとの長さは大きく違っても、同じ判断どうしの差（1〜11 秒）だけで比べる
    rows = [_row(n, arm, 1000.0 * n + (n if arm == RESUME else 0)) for n in range(1, 12) for arm in judge_compare_decide.FORMS]
    arms = {a["arm"]: a for a in judge_compare_decide.compare_metrics(rows, {}, 120)["arms"]}
    got = arms[RESUME]["diffs"]["seconds"]
    half = 2.8701 * 11**0.5 / 11**0.5  # 自由度 10・3 つの比較のボンフェローニの t の表の値 × 標準偏差 √11 ÷ √件数
    assert (got["count"], got["mean"]) == (11, 6.0)
    assert (got["low"], got["high"]) == (pytest.approx(6 - half, abs=0.01), pytest.approx(6 + half, abs=0.01))
    assert arms[FRESH]["diffs"] is None


def test_失敗と_fresh_に戻した呼び出しは差に入れず件数を出す() -> None:
    rows = [_row(n, arm, 10.0) for n in range(3) for arm in judge_compare_decide.FORMS if arm != SECRETARY]
    rows += [_row(0, SECRETARY, 15.0), _row(1, SECRETARY, 99.0, error="Failed"), _row(2, SECRETARY, 99.0, form=FRESH)]
    got = next(a for a in judge_compare_decide.compare_metrics(rows, {}, 120)["arms"] if a["arm"] == SECRETARY)
    assert (got["calls"], got["failed"], got["back_to_fresh"]) == (3, 1, {talk_form_decide.UNAVAILABLE: 1})
    assert got["diffs"]["seconds"] == {"count": 1, "mean": 5.0, "low": None, "high": None}


def test_必要な数の既定は_差の標準偏差の_0_3_倍の差を_80_パーセントの検定力で見つける数である() -> None:
    from statistics import NormalDist

    z = NormalDist().inv_cdf
    needed = ((z(1 - (1 - judge_compare_decide.CONFIDENCE) / 2) + z(0.8)) / 0.3) ** 2
    assert 110 < needed <= 120
