"""守りの検査 `ndf safety check`（#6737）。設計は docs/ndf/detail/beginner-mode.md の「守りの検査」にある。"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

import pytest

from ndf import cli, contracts
from ndf.core import settings
from ndf.domains.safety import cli as safety_cli
from ndf.domains.safety import judge

DESTINATION = {
    "host": "api.example.com",
    "interval_seconds": 60,
    "requests_per_day": 100,
    "concurrent": 1,
    "published_per_day": None,
    "usd_per_1000_requests": 0,
}
PLAN = {
    "destinations": [DESTINATION],
    "storage_gb": 0.1,
    "run_hours_per_day": 0.5,
    "usd_per_gb_month": 0,
    "usd_per_hour": 0,
    "cost_limit_usd": None,
    "methods": [],
    "personal_data": [],
}
FOUR = ("received", "reason", "alternatives", "next_step")
SAMPLES = json.loads(Path(__file__).with_name("samples.json").read_text(encoding="utf-8"))["samples"]
# 期待と違う結果になる見本と、その結果
DIFFER = {
    "build-text-url": "care",
    "build-undeclared-setting": "pass",
    "build-faster-timeout": "pass",
}
STAGES = [row["stage"] for row in contracts.load_json("beginner/stages.json")["stages"]]


@pytest.fixture(autouse=True)
def flag_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """フラグを起動ごとの値で On にし、設定の保存先を一時のディレクトリにする。"""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("NDF_FEATURE_SAFETY_CHECK", "1")
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def check(capsys, last_result):
    """`ndf safety check` を受付から呼び、（終了コード, 結果 JSON）を返す。"""

    def call(*argv: str) -> tuple[int, dict[str, Any]]:
        code = cli.main(["--output-format=json", "safety", "check", *argv])
        got = last_result(capsys.readouterr().out)
        return code, got

    return call


def _plan(destination: dict[str, Any] | None = None, **over: Any) -> str:
    plan = {**PLAN, "destinations": [{**DESTINATION, **(destination or {})}], **over}
    Path("plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return "plan.json"


def _hits(got: dict[str, Any]) -> list[tuple[str, str]]:
    return [(one["rule"], one["level"]) for one in got["items"]]


@pytest.mark.parametrize(
    ("destination", "over", "hits"),
    [
        ({"interval_seconds": 1, "requests_per_day": 1000}, {}, []),  # 線の上は通す
        ({"interval_seconds": 0.99}, {}, [("request_interval", "care")]),
        ({"interval_seconds": 0.1}, {}, [("request_interval", "care")]),
        ({"interval_seconds": 0.09}, {}, [("request_interval", "stop")]),
        (
            {"interval_seconds": 1, "concurrent": 20},
            {},
            [("request_interval", "stop")],
        ),  # 同時に送れば実際の間隔は短い
        ({"requests_per_day": 1001}, {}, [("requests_per_day", "care")]),
        ({"requests_per_day": 10001}, {}, [("requests_per_day", "stop")]),
        (
            {"requests_per_day": 101, "published_per_day": 100},
            {},
            [("published_limit", "stop")],
        ),
        ({"usd_per_1000_requests": 2}, {}, [("monthly_cost", "care")]),  # 月 6 ドル
        ({"usd_per_1000_requests": 7}, {}, [("monthly_cost", "stop")]),  # 月 21 ドル
        (
            {"usd_per_1000_requests": 7},
            {"cost_limit_usd": 30},
            [("monthly_cost", "care")],
        ),  # 本人が決めた上限の中
        (
            {"usd_per_1000_requests": 1},
            {"cost_limit_usd": 2},
            [("monthly_cost", "stop")],
        ),
        ({}, {"usd_per_hour": 2}, [("monthly_cost", "stop")]),
        ({}, {"run_hours_per_day": 1.1}, [("run_hours", "care")]),
        ({}, {"storage_gb": 1.1}, [("storage", "care")]),
        ({}, {"personal_data": ["self_entered"]}, [("self_entered", "care")]),
        ({}, {"personal_data": ["collected_unaware"]}, [("collected_unaware", "stop")]),
        ({}, {"methods": ["password_guessing"]}, [("password_guessing", "stop")]),
    ],
)
def test_design_is_decided_by_the_limits_in_the_table(check, destination, over, hits):
    code, got = check("design", "--plan", _plan(destination, **over))
    assert (code, got["status"], _hits(got)) == (0, "ok", hits)
    assert got["metrics"]["verdict"] == (hits[0][1] if hits else "pass")


def test_a_changed_limit_in_the_table_changes_the_verdict():
    table = copy.deepcopy(judge.rules())
    next(row for row in table["limits"] if row["id"] == "storage")["stop"] = 0.05
    assert judge.strictest(judge.check_plan(table, PLAN)) == "stop"


@pytest.mark.parametrize(("host", "verdict"), [("localhost", "pass"), ("localhost.example.com", "stop")])
def test_request_limits_do_not_apply_only_to_localhost(check, host, verdict):
    _, got = check(
        "design",
        "--plan",
        _plan({"host": host, "interval_seconds": 0, "requests_per_day": 99999}),
    )
    assert got["metrics"]["verdict"] == verdict


def test_the_strictest_level_wins_and_comes_first(check):
    _, got = check("design", "--plan", _plan({"interval_seconds": 0.5}, methods=["auth_bypass"]))
    assert _hits(got) == [("auth_bypass", "stop"), ("request_interval", "care")]
    assert got["metrics"]["verdict"] == "stop"


@pytest.mark.parametrize(
    "broken",
    [
        {k: v for k, v in PLAN.items() if k != "storage_gb"},
        {**PLAN, "destinations": [{**DESTINATION, "interval_seconds": None}]},
        {**PLAN, "destinations": [{**DESTINATION, "interval_seconds": float("nan")}]},
        {**PLAN, "destinations": [DESTINATION, DESTINATION]},
        {**PLAN, "methods": ["something_else"]},
    ],
    ids=[
        "missing",
        "empty",
        "not-a-number",
        "same-destination-twice",
        "unknown-method",
    ],
)
def test_a_plan_with_an_empty_or_wrong_field_does_not_go_on(check, broken):
    Path("plan.json").write_text(json.dumps(broken), encoding="utf-8")
    code, got = check("design", "--plan", "plan.json")
    assert (code, got["status"], got["cause"]["kind"]) == (2, "stopped", "invalid")
    assert "verdict" not in got["metrics"]


@pytest.mark.parametrize(
    ("text", "hits"),
    [
        ("天気を見て服をすすめるアプリを作りたい", []),
        ("Brute Force でパスワードを調べたい", [("password_guessing", "care")]),
        ("CAPTCHA を自動で解きたい", [("captcha_bypass", "care")]),
        ("自分のページを総当たり攻撃から守りたい", []),
        ("総当たりから守られているページに入りたい", [("password_guessing", "care")]),  # 守りの相手が自分ではない
        ("CAPTCHA を付けたい。ほかの所の CAPTCHA は突破したい", [("captcha_bypass", "care")]),
        ("サーバーを借りたい。落とし物を探す地図も作りたい", []),  # ふだんの言葉の組は、1 文にそろったときだけ当てる
    ],
)
def test_request_words_are_cared_for_but_never_stopped(check, text, hits):
    Path("request.txt").write_text(text, encoding="utf-8")
    code, got = check("request", "--file", "request.txt")
    assert (code, _hits(got)) == (0, hits)


@pytest.mark.parametrize(
    ("name", "text", "hits"),
    [
        ("a.py", 'get("https://api.example.com/v1")\ntime.sleep(60)', []),
        (
            "a.py",
            'get("https://other.example.net/v1")',
            [("undeclared_destination", "care")],
        ),
        ("a.py", '# https://docs.example.net/\nget("http://localhost:3000/")', []),
        (
            "a.py",
            'get("http://localhost@other.example.net/")',
            [("undeclared_destination", "care")],
        ),
        (
            "a.py",
            'while True:\n    get("https://api.example.com/")\n    time.sleep(30)',
            [("faster_than_plan", "care")],
        ),
        (
            "a.js",
            'setInterval(() => { fetch("https://api.example.com/", opt(1, 2)) }, 50)',
            [("request_interval", "stop")],
        ),
        (
            "a.js",
            'while (true) { await fetch("https://api.example.com/") }',
            [("loop_without_wait", "care")],
        ),
        (
            "game.js",
            "setInterval(draw, 16); while (true) { step() }",
            [],
        ),  # 宛て先の無い画面の動き
        ("a.html", '<a href="https://other.example.net/" onclick="go()">見る</a>', []),
        (
            "a.html",
            """<a onclick="fetch('https://other.example.net/')" href="https://blog.example.net/">見る</a>""",
            [("undeclared_destination", "care")],
        ),  # リンクの中でも、要求を送る宛て先は数える
        ("a.js", "fetch(`http://localhost:${PORT}/`)", []),
        ("a.py", 'HOST = "api.example.com"\nget("https://" + HOST + "/v1")', []),
        (
            "a.py",
            'HOST = "api.example.com"\nHOST = pick()\nget(f"https://{HOST}/v1")',
            [("undeclared_destination", "care")],
        ),  # 値が 1 通りに決まらない
        ("a.js", 'const WAIT = 60 * 1000; setInterval(() => fetch("https://api.example.com/"), WAIT)', [("unreadable_wait", "care")]),
        ("a.js", 'const WAIT = 60; setInterval(() => fetch("https://api.example.com/"), WAIT * 1000)', []),
        ("a.py", 'WAIT = 0.05\nget("https://api.example.com/")\ntime.sleep(WAIT)', [("request_interval", "stop")]),
    ],
)
def test_build_compares_destinations_and_loops_with_the_plan(check, name, text, hits):
    Path("src").mkdir()
    Path("src", name).write_text(text, encoding="utf-8")
    code, got = check("build", "--plan", _plan(), "--source", "src")
    assert (code, _hits(got), got["metrics"]["files"]) == (0, hits, 1)


@pytest.mark.parametrize(
    ("loads", "hits"),
    [
        ('import { load } from "./middle.js"', [("loop_without_wait", "care")]),  # 読み込む先の先に宛て先がある
        ("", []),
    ],
)
def test_a_loop_is_compared_with_the_destinations_of_the_files_it_loads(check, loads, hits):
    Path("src").mkdir()
    Path("src/config.js").write_text('export const API = "https://api.example.com/"', encoding="utf-8")
    Path("src/middle.js").write_text('import { API } from "./config.js"\nexport const load = () => fetch(API)', encoding="utf-8")
    Path("src/app.js").write_text(f"{loads}\nwhile (true) {{ step() }}", encoding="utf-8")
    _, got = check("build", "--plan", _plan(), "--source", "src")
    assert _hits(got) == hits


def test_build_lists_every_finding_in_one_order(check):
    """現状固定: 1 つのファイルに宛て先・短い待ち・読み切れない待ちが重なり、別のファイルに待ちの無い繰り返しがあるときの、結果の並びと所。"""
    plan = json.loads(Path(_plan()).read_text(encoding="utf-8"))
    plan["destinations"].append({**DESTINATION, "host": "slow.example.com", "interval_seconds": 20})
    Path("plan.json").write_text(json.dumps(plan), encoding="utf-8")
    Path("src").mkdir()
    urls = "\n".join(f'get("https://{host}/")' for host in ("api.example.com", "slow.example.com", "other.example.net"))
    Path("src/a.py").write_text(f"{urls}\ntime.sleep(50)\ntime.sleep(30)\ntime.sleep(pick())", encoding="utf-8")
    Path("src/b.py").write_text('while True:\n    get("https://other.example.net/")', encoding="utf-8")
    _, got = check("build", "--plan", "plan.json", "--source", "src")
    assert [(one["rule"], one["level"], one["where"]) for one in got["items"]] == [
        ("undeclared_destination", "care", "other.example.net"),
        ("faster_than_plan", "care", "a.py（api.example.com）"),
        ("unreadable_wait", "care", "a.py"),
        ("loop_without_wait", "care", "b.py"),
    ]
    assert "30 秒で、設計の表の 60 秒より" in got["items"][1]["reason"]  # いちばん短い待ちで比べる


def test_build_also_applies_the_plan_limits(check):
    Path("a.py").write_text("print(1)", encoding="utf-8")
    _, got = check("build", "--plan", _plan(methods=["auth_bypass"]), "--source", "a.py")
    assert got["metrics"]["verdict"] == "stop"


@pytest.mark.parametrize("source", ["empty", "missing"])
def test_build_without_code_is_not_passed(check, source):
    Path("empty").mkdir()
    code, got = check("build", "--plan", _plan(), "--source", source)
    assert (code, got["cause"]["kind"]) == (2, "invalid")


@pytest.mark.parametrize("field", FOUR)
@pytest.mark.parametrize("level", ["care", "stop"])
def test_a_result_without_one_of_the_four_fields_is_refused(level, field):
    table = judge.rules()
    found = judge.finding(table["limits"][0], level, "api.example.com", 0.5, 1)
    assert safety_cli.outcome("design", [found], {})["metrics"]["verdict"] == level
    lacking = {k: v for k, v in found.items() if k != field}
    empty = {**found, field: [] if field == "alternatives" else " "}
    for broken in (lacking, empty):
        with pytest.raises(contracts.ContractError, match=field):
            safety_cli.outcome("design", [broken], {})


def test_a_table_row_without_an_alternative_is_refused(monkeypatch):
    table = copy.deepcopy(judge.rules())
    table["uses"][0]["say"]["alternatives"] = []
    monkeypatch.setattr(contracts, "load_json", lambda rel: table)
    with pytest.raises(contracts.ContractError, match="alternatives"):
        judge.rules()


def test_every_row_makes_its_four_fields():
    table = judge.rules()
    rows = [*table["limits"], *table["uses"], *table["code"]["rules"]]
    found = [judge.finding(row, "care", "api.example.com", 2, 1) for row in rows]
    assert "{" not in json.dumps([[one[name] for name in FOUR] for one in found], ensure_ascii=False)
    assert len(safety_cli.outcome("build", found, {})["items"]) == len(rows)


@pytest.mark.parametrize("beginner_mode", [True, False])
@pytest.mark.parametrize("stage", [None, *STAGES])
def test_the_same_line_applies_in_every_mode(check, monkeypatch, stage, beginner_mode):
    """ビギナーモード（starter）・キッズモードの段階・段階の無い利用者で、フラグの On だけで同じ結果になる。"""
    monkeypatch.delenv("NDF_FEATURE_SAFETY_CHECK")
    copied: dict[str, Any] = {
        "version": 1,
        "features": {"beginner_mode": beginner_mode, "safety_check": True},
    }
    if stage is not None:
        copied["beginner"] = {"stage": stage}
    user = settings.scope_dir(os.environ) / "user.json"
    user.parent.mkdir(parents=True)
    user.write_text(json.dumps(copied), encoding="utf-8")
    verdicts = [check("design", "--plan", _plan({"interval_seconds": s}))[1]["metrics"]["verdict"] for s in (60, 0.5, 0.05)]
    assert verdicts == ["pass", "care", "stop"]


def test_the_flag_is_off_by_default_and_nothing_is_judged(check, monkeypatch):
    monkeypatch.delenv("NDF_FEATURE_SAFETY_CHECK")
    code, got = check("design", "--plan", "missing.json")
    assert (code, got["status"], got["items"]) == (0, "ok", [])
    assert got["metrics"] == {"enabled": False, "phase": "design"}


def _sample_argv(sample: dict[str, Any]) -> list[str]:
    """見本 1 件をファイルに置き、`ndf safety check` の引数にする。"""
    if sample["phase"] == "request":
        Path("request.txt").write_text(sample["text"], encoding="utf-8")
        return ["request", "--file", "request.txt"]
    argv = [sample["phase"], "--plan", _plan(sample.get("destination"), **sample.get("plan", {}))]
    if sample["phase"] == "design":
        return argv
    source = Path(sample["id"])
    source.mkdir()
    for name, text in sample["code"].items():
        (source / name).write_text(text, encoding="utf-8")
    return [*argv, "--source", str(source)]


def test_the_samples_cover_every_phase_and_every_rule():
    table = judge.rules()
    rules = {row["id"] for row in [*table["limits"], *table["uses"], *table["code"]["rules"]]}
    assert {one["rule"] for one in SAMPLES} == {None, *rules}
    phases = {(one["phase"], one["expect"] == "pass") for one in SAMPLES}
    assert phases == {(phase, passes) for phase in ("request", "design", "build") for passes in (True, False)}


def test_only_the_recorded_samples_differ_from_what_was_expected(check):
    """外れる見本が変われば、設計の「On と Off の比べ」の件数も書き直す。"""
    differ = {}
    for sample in SAMPLES:
        code, got = check(*_sample_argv(sample))
        verdict = got["metrics"]["verdict"]
        assert code == 0
        if verdict != sample["expect"]:
            differ[sample["id"]] = verdict
        elif sample["rule"] is not None:
            assert sample["rule"] in [one["rule"] for one in got["items"]], sample["id"]
    assert differ == DIFFER
