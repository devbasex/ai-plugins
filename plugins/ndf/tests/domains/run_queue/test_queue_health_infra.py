"""健全さの見張りの `infra-cost`（#7288）: 設定した測り方の結果から、AI を呼ばずに費用を減らせる所を見つけ、超えた所だけ AI を 1 回呼んで起票する。

測り方は、作り物の値を出す Python のコマンドで置く。起票と AI の子の起動は、偽物の外の口で見る。"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.queue import health, health_advice, health_infra_cost, history, plan, shape, theme_order, token_use, watch_health
from ndf.domains.queue import cli as queue_cli
from ndf.domains.run.spend import Spend
from ndf.domains.records.usage_decide import Usage

from .test_queue_health import MAIN, Watching, _clone, _set  # noqa: F401 fixture も持ち込む
from .test_queue_health_tokens import Records, _kept  # noqa: F401 fixture も持ち込む

ITEM = "infra-cost"
LONG_AGO = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
SPENT = Spend(0.1, tokens=Usage(1000, 200)).fields()
DB = {"label": "検証用のデータベース", "name": "orders-old", "unused_days": 90}
STAGE = {"label": "予行の環境", "name": "stage-two", "unused_days": 30}
LOG = {"label": "アプリケーションのログ", "name": "app-log", "now": 130, "last": 100, "expires": False}
TABLE = {"label": "テーブルの読み取り", "name": "orders-table", "now": 900, "last": 300}
FOUND = {
    "idle/検証用のデータベース": 90,
    "idle/予行の環境": 30,
    "unbounded/アプリケーションのログ": 30.0,
    "growth/テーブルの読み取り": 200.0,
}


def _configure(place: Path, **chosen: Any) -> None:
    others = {name: {"enabled": False} for name in health.health_items() if name != ITEM}
    _set(place, {**others, ITEM: chosen})


def _printing(place: Path, *resources: Mapping[str, Any]) -> list[str]:
    """`resources` を測りの結果として出すコマンド。"""
    path = place / "measured.json"
    path.write_text(json.dumps({"days": 7, "resources": list(resources)}, ensure_ascii=False))
    return [sys.executable, "-c", f"print(open({str(path)!r}).read())"]


def _measured(place: Path, entry: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    got = dict(health.measure_all(place, entry)["metrics"][health.KEY])
    assert got["error"] is None and [r["error"] for r in got["rows"]] == [None] * len(got["rows"])
    return got


def _over(got: Mapping[str, Any]) -> dict[str, float]:
    return {r["id"].partition("/")[2]: r["value"] for r in got["rows"] if r["over"]}


# --- 測り ---------------------------------------------------------------------------


def test_使う側の無い_DB_と_1_か月触っていない環境と_期限の無いログと_読みすぎのテーブルが_4_つとも見つかる(clone: Path) -> None:
    _configure(clone, command=_printing(clone, DB, STAGE, LOG, TABLE))
    assert _over(_measured(clone)) == FOUND


@pytest.mark.parametrize(
    ("resource", "chosen", "want"),
    [
        ({**DB, "unused_days": 21}, {}, {}),
        ({**DB, "unused_days": 21}, {"threshold": 20}, {"idle/検証用のデータベース": 21}),
        ({**LOG, "expires": True, "now": 110}, {}, {}),
        ({**LOG, "now": 100}, {}, {}),  # 期限は無いが増えていない
        ({**TABLE, "now": 360}, {}, {}),
        ({**TABLE, "now": 360}, {"ratio": 0.1}, {"growth/テーブルの読み取り": 20.0}),
        ({**TABLE, "last": 900}, {"expected": {TABLE["label"]: 300}}, {"growth/テーブルの読み取り": 200.0}),  # 前と同じでも見込みより多い
        (TABLE, {"expected": {TABLE["label"]: 900}}, {}),  # 前より増えても見込みどおり
        ({"label": "新しいもの", "now": 5}, {}, {}),  # 比べる値がまだ無い
    ],
)
def test_しきい値を超えたものだけが_設定した境と見込みで見つかる(
    clone: Path, resource: dict[str, Any], chosen: dict[str, Any], want: dict[str, float]
) -> None:
    _configure(clone, command=_printing(clone, resource), **chosen)
    assert _over(_measured(clone)) == want


def test_同じ種類と呼び名のものは_1_行にまとめて数で書く(clone: Path) -> None:
    _configure(clone, command=_printing(clone, DB, {**DB, "name": "orders-older", "unused_days": 100}))
    [row] = _measured(clone)["rows"]
    assert row["value"] == 100 and any("2 件" in line for line in row["evidence"])


@pytest.mark.parametrize(
    ("command", "want"),
    [
        (None, "設定"),
        ([sys.executable, "-c", "import sys; sys.exit('ExpiredToken: 123456789012')"], "ExpiredToken"),
        (["no-such-command-7288"], "no-such-command-7288"),
        ([sys.executable, "-c", "print('{}')"], "days"),
        ([sys.executable, "-c", "print('not json')"], "読めない"),
    ],
)
def test_設定か認証が無いか結果が読めなければ_失敗せずに理由を状態に出す(clone: Path, command: Optional[list[str]], want: str) -> None:
    _configure(clone, **({} if command is None else {"command": command}))
    got, world, entry = _measured(clone), Infra(), shape.new_entry()
    world.rows = got["rows"]
    _cycle(world, entry)
    assert want in entry[health.KEY]["said"] and "123456789012" not in entry[health.KEY]["said"]
    assert (entry[health.KEY]["error"], world.asked, world.filed) == (None, [], [])


@pytest.mark.parametrize(
    "words", [["delete-db-instance"], ["--delete"], ["service", "Update"], ["rm", "-r"], ["-c", "terraform apply"], ["-e", "DROP TABLE x"]]
)
def test_資源を消すか設定を変える語のあるコマンドは打たない(clone: Path, words: list[str]) -> None:
    mark = clone / "ran"
    _configure(clone, command=[sys.executable, "-c", f"open({str(mark)!r}, 'w')", *words])
    [row] = _measured(clone)["rows"]
    assert not mark.exists() and row["value"] is None and "打たない" in row["evidence"][0]


def test_巡回が打つのは設定したコマンドだけで_1_回の測りに_1_回だけ打つ(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command, ran = _printing(clone, DB, STAGE, LOG, TABLE), list[Any]()
    _configure(clone, command=command)
    real = health_infra_cost.subprocess.run

    def run(args: Any, **more: Any) -> Any:
        if args[0] != "git":
            ran.append((args, more.get("shell", False)))
        return real(args, **more)

    monkeypatch.setattr(health_infra_cost.subprocess, "run", run)
    _measured(clone)
    assert ran == [(command, False)]


# --- 頻度 ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("chosen", "hours", "due"), [({}, 23, False), ({}, 25, True), ({"every_hours": 6}, 7, True), ({"every_hours": 72}, 25, False)]
)
def test_設定が無ければ_1_日_1_回_頻度を変えるとその間隔で測る(clone: Path, chosen: dict[str, Any], hours: float, due: bool) -> None:
    _configure(clone, command=_printing(clone, DB), **chosen)
    looked = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    entry = {**shape.new_entry(), health.KEY: {**watch_health.EMPTY, health.LOOKED: {ITEM: looked}}}
    assert bool(_measured(clone, entry)["rows"]) == due


# --- 起票 ---------------------------------------------------------------------------

ANSWER = {
    "cause": "使う側が無い",
    "plans": [{"what": "データベース", "how": "止めて 7 日待ってから消す"}],
    "irreversible": ["バックアップの無いデータ"],
}


class Infra(Watching):
    """測りの行 `rows` を返し、減らし方を AI に聞いた行を覚える外の口。"""

    def __init__(self) -> None:
        super().__init__({"item": ITEM})
        self.rows, self.asked, self.answer = list[Any](), list[str](), ANSWER

    def health_result(self, main: str) -> dict[str, Any]:
        return {**super().health_result(main), "rows": self.rows}

    def health_advise(self, main: str, row: Mapping[str, Any]) -> None:
        self.asked.append(row["id"].partition("/")[2])

    def health_advised(self, main: str) -> dict[str, Any]:
        return {"lines": health_infra_cost.advice_lines(self.answer), "error": None, **SPENT}

    def private_names(self) -> list[str]:
        return ["acct-one"]


def _cycle(world: Infra, entry: dict[str, Any]) -> list[str]:
    """間隔がたった後の測りから、AI に聞いた回答を反映するまで。"""
    if entry[health.KEY] is not None:
        entry[health.KEY][health.LOOKED] = {ITEM: LONG_AGO}
    out: list[str] = []
    for _ in range(3):
        out += watch_health.observe_health(world, shape.initial(), MAIN, entry)  # type: ignore[arg-type]
        if entry[health.KEY]["run"] is None:
            break
    return out


def _patrol(clone: Path, world: Infra, entry: dict[str, Any], *resources: Mapping[str, Any]) -> list[str]:
    """`resources` を本物の測りに通してから、計画の側へ渡す。"""
    _printing(clone, *resources)
    if entry[health.KEY] is not None:
        entry[health.KEY][health.LOOKED] = {ITEM: LONG_AGO}
    world.rows = _measured(clone, entry)["rows"]
    return _cycle(world, entry)


@pytest.fixture(name="world")
def _world(clone: Path) -> Infra:
    _configure(clone, command=_printing(clone))
    world = Infra()
    world.most = 9
    return world


@pytest.mark.parametrize(("resource", "shown"), [(DB, "90.0 日"), (LOG, "30.0 %"), (TABLE, "200.0 %")])
def test_増えた費用と_使われていない資源と_期限の無い保存から_原因と案と戻せないものを書いた_Issue_を作る(
    clone: Path, world: Infra, resource: dict[str, Any], shown: str
) -> None:
    entry = shape.new_entry()
    assert len(_patrol(clone, world, entry, resource)) == 1
    [(title, body, _labels)] = world.filed
    assert resource["label"] in title and shown in body
    assert body.index("原因の見立て") < body.index("使う側が無い") < body.index("減らす案") < body.index("止めて 7 日")
    assert body.index("消すと戻せないもの") < body.index("バックアップの無いデータ") < body.index("## 受け入れ条件")


def test_4_つが超えても_1_回の測りで聞くのは_1_件で_同じ原因では増えずに数値を足す(clone: Path, world: Infra) -> None:
    entry = shape.new_entry()
    for count in (1, 2, 3, 4, 4):
        _patrol(clone, world, entry, DB, STAGE, LOG, TABLE)
        assert len(world.asked) == len(world.filed) == count
    assert set(world.asked) == set(FOUND)
    last = [text for _number, text in world.comments[-4:]]
    assert len({number for number, _text in world.comments[-4:]}) == 4 and any("90.0 日（前の値 90.0 日" in text for text in last)


SECRETS = ["$1,234.50", "9,800 円", "123456789012", "arn:aws:rds:ap-northeast-1:123456789012:db:old", "acct-one", DB["name"]]


def test_起票と数値を足す文と題に_額とアカウントと資源の識別子が入らず_日数と数は残る(clone: Path, world: Infra) -> None:
    dirty = " ".join(f"値 {secret} を使う" for secret in SECRETS)
    world.answer = {"cause": dirty, "plans": [{"what": dirty, "how": dirty}], "irreversible": [dirty]}
    resource, entry = {**DB, "label": f"データベース {DB['name']} 123456789012"}, shape.new_entry()
    _patrol(clone, world, entry, resource)
    entry[health.KEY]["items"] = {}  # ほかのマシンが、開いている Issue を題で見つける
    _patrol(clone, world, entry, resource)
    assert len(world.filed) == 1
    for text in (*world.filed[0][:2], world.comments[0][1]):
        assert not [secret for secret in SECRETS if secret in text]
    for text in (world.filed[0][1], world.comments[0][1]):
        assert "90 日" in text and "1 件" in text


@pytest.mark.parametrize(
    ("after", "said", "now"),
    [([], "良くなった", "0.0 日"), ([{**DB, "unused_days": 0}], "良くなった", "0.0 日"), ([DB], "良くなっていない", "90.0 日")],
)
def test_起票した_Issue_が閉じると測り直し_前の値と並べて残す(
    clone: Path, world: Infra, after: list[dict[str, Any]], said: str, now: str
) -> None:
    entry = shape.new_entry()
    _patrol(clone, world, entry, DB)
    world.closed.add(901)
    _patrol(clone, world, entry, *after)
    assert world.comments == []
    entry[health.KEY]["items"][f"{ITEM}/idle/{DB['label']}"]["closed"] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    _patrol(clone, world, entry, *after)
    [(number, text)] = world.comments
    assert number == 901 and said in text and "起票したときは 90.0 日" in text and f"今は {now}" in text


def _close(clone: Path, world: Infra, entry: dict[str, Any], *after: Mapping[str, Any]) -> str:
    """起票した Issue を閉じ、待つ日数がたった後の測り直しのコメントを返す。"""
    [kept] = [one for one in entry[health.KEY]["items"].values() if one["issue"] is not None]
    world.closed.add(kept["issue"])
    _patrol(clone, world, entry, *after)
    kept = next(one for one in entry[health.KEY]["items"].values() if one["issue"] is not None)
    kept["closed"] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    _patrol(clone, world, entry, *after)
    return str(world.comments[-1][1])


def test_残すと決めて閉じた使われていない資源は_日数が増えても起票し直さず_一度使われた後は起票する(clone: Path, world: Infra) -> None:
    entry = shape.new_entry()
    _patrol(clone, world, entry, DB)
    assert "良くなっていない" in _close(clone, world, entry, {**DB, "unused_days": 97})
    for days in (108, 200, 900):
        _patrol(clone, world, entry, {**DB, "unused_days": days})
    assert (len(world.asked), len(world.filed)) == (1, 1)
    _patrol(clone, world, entry, {**DB, "unused_days": 0})
    _patrol(clone, world, entry, {**DB, "unused_days": 30})
    assert (len(world.asked), len(world.filed)) == (2, 2)


def test_残すと決めた資源が無くなれば_同じ呼び名の次の資源は起票する(clone: Path, world: Infra) -> None:
    entry = shape.new_entry()
    _patrol(clone, world, entry, DB)
    _close(clone, world, entry, DB)
    _patrol(clone, world, entry)
    _patrol(clone, world, entry, {**DB, "name": "orders-next", "unused_days": 30})
    assert len(world.filed) == 2


@pytest.mark.parametrize(
    ("now", "said", "shown"), [(900, "良くなっていない", "200.0 %"), (330, "良くなった", "10.0 %"), (600, "良くなった", "100.0 %")]
)
def test_増えた使用量は_高止まりしても_起票したときに比べた値から測り直す(
    clone: Path, world: Infra, now: int, said: str, shown: str
) -> None:
    entry = shape.new_entry()
    _patrol(clone, world, entry, TABLE)
    _patrol(clone, world, entry, {**TABLE, "last": 900})
    assert "しきい値の中に戻った" not in world.comments[-1][1]
    text = _close(clone, world, entry, {**TABLE, "now": now, "last": now})
    assert f"{said}。" in text and "起票したときは 200.0 %" in text and f"今は {shown}" in text


def test_増えたまま残した使用量は_起票し直さず_そこからまた増えたら起票する(clone: Path, world: Infra) -> None:
    entry, high = shape.new_entry(), {**TABLE, "last": 900}
    _patrol(clone, world, entry, TABLE)
    _close(clone, world, entry, high)
    _patrol(clone, world, entry, high)
    assert len(world.filed) == 1
    _patrol(clone, world, entry, {**TABLE, "now": 1800, "last": 900})
    assert len(world.filed) == 2


@pytest.mark.parametrize(("now", "last", "shown"), [(190, 160, "30.0 %"), (165, 160, "5.0 %")])
def test_期限の無い保存は_増え続ける限り_良くなったとせず_起票し直さない(
    clone: Path, world: Infra, now: int, last: int, shown: str
) -> None:
    entry = shape.new_entry()
    _patrol(clone, world, entry, LOG)
    text = _close(clone, world, entry, {**LOG, "now": now, "last": last})
    assert "良くなっていない" in text and f"今は {shown}" in text
    assert (len(world.asked), len(world.filed)) == (1, 1)


def test_期限を付けた保存は_良くなったと残す(clone: Path, world: Infra) -> None:
    entry = shape.new_entry()
    _patrol(clone, world, entry, LOG)
    assert "良くなった。" in _close(clone, world, entry, {**LOG, "now": 130, "last": 130, "expires": True})


def test_ほかのマシンが起票した_Issue_は_高止まりの後に見つけても_良くなったと書かない(clone: Path, world: Infra) -> None:
    entry = shape.new_entry()
    _patrol(clone, world, entry, TABLE)
    entry[health.KEY]["items"] = {}
    _patrol(clone, world, entry, {**TABLE, "last": 900})
    world.closed.add(901)
    for _ in range(2):
        _patrol(clone, world, entry, {**TABLE, "last": 900})
        for one in entry[health.KEY]["items"].values():
            one["closed"] = one["closed"] and "2020-01-01T00:00:00+00:00"
    assert not [text for _number, text in world.comments if "良くなった" in text or "中に戻った" in text]


def test_起票した_Issue_は_流せる本筋の開発の_Issue_より後に並ぶ(clone: Path, world: Infra) -> None:
    entry = shape.new_entry()
    _patrol(clone, world, entry, DB)
    entry["queue"] = [901, 5, 7]
    behind = watch_health.behind_issues(entry)
    theme_order.arrange_themes(entry, datetime.now(timezone.utc), {}, behind)
    plan._arrange_queues({**shape.initial(), "repos": {MAIN: entry}})
    assert entry["queue"] == [5, 7, 901]


# --- AI に聞く 1 回と、その消費 ---------------------------------------------------------


def test_AI_に聞く子は_測った値と資源の名前を渡して_1_回だけ呼び_本文の行を返す(
    clone: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    told: list[str] = []

    def call(prompt: str, *_more: Any) -> Any:
        told.append(prompt)
        return ANSWER, Spend(0.1, tokens=Usage(1000, 200)), None

    monkeypatch.setattr(health_advice, "call_ai", call)
    _configure(clone, command=_printing(clone, DB))
    health_advice.write_over_row(places.resolve("ndf-run", clone), _measured(clone)["rows"][0])
    monkeypatch.chdir(clone)
    assert queue_cli.main([health_advice.OPTION]) == 0
    assert len(told) == 1 and "90 日" in told[0] and DB["name"] in told[0]
    got = json.loads(capsys.readouterr().out.splitlines()[-1])["metrics"][health_advice.KEY]
    assert "- バックアップの無いデータ" in got["lines"]


def test_調べに見張り自身が使った量と割合と前の値が_ほかの使った先と同じ表に出る(kept: Records, world: Infra) -> None:
    entry = shape.new_entry()
    _patrol(kept.main, world, entry, DB)
    [row] = entry[history.ENDED]
    assert row.usage == SPENT
    used = SPENT["tokens"]["input_tokens"] + SPENT["tokens"]["output_tokens"]
    kept.plan(row.kind, used)
    kept.plan(row.kind, 300, days=8)
    kept.plan(history.JUDGE, used)
    table = {r["id"]: r for r in _measured_table(kept.main)}
    mine = table[history.HEALTH]
    assert (mine["tokens"], mine["share"], mine["last_tokens"], mine["last_share"]) == (used, 50.0, 300, 100.0)
    assert history.JUDGE in table


def _measured_table(place: Path) -> list[dict[str, Any]]:
    _set(place, {name: {"enabled": False} for name in health.health_items() if name != token_use.ITEM})
    return list(_measured(place)[health.TABLES][token_use.ITEM])
