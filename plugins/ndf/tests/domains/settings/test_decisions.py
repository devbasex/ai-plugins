"""`ndf settings decisions`・`decide`: 設定のキーごとに、だれがなぜ決めたかを残し、3 つの状態に分けて数える（#7718）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from ndf import contracts
from ndf.contracts import result
from ndf.core import setting_decisions, settings, upgrades
from ndf.domains.settings import cli

RECORD = "upgrades.json"
ITEMS = {
    "future": {"state": "done", "ndf_version": "99.0.0"},
    "mvv": {"state": "declined", "reason": "試作なので決めない", "ndf_version": "12.10.0"},
}
# AI が決めるキー（既定のまま・書いてある・無い所から書く・コマンド）と、人が決めるキー
PLAIN, WRITTEN, FRESH, COMMAND, HUMAN_KEY = (
    "queue.debt_days", "backlog.capacity", "backlog.quality.min", "release.steps", "backlog.auto_threshold",
)  # fmt: skip


class Place:
    """ベースブランチに設定のあるリポジトリと、PC の設定の保存先。"""

    def __init__(self, base: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
        self.root, self.host, self.capsys, self.monkeypatch = base / "repo", base / "config/ndf/settings", capsys, monkeypatch
        self.host.mkdir(parents=True)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(base / "config"))
        monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
        monkeypatch.delenv("NDF_IN_CONTAINER", raising=False)
        self.init(self.root)

    def init(self, root: Path) -> None:
        self.root = root
        root.mkdir()
        git_sandbox.sh(root, "init", "-q", "-b", "main")
        self.put("backlog.json", {"version": 1, "capacity": 20})
        self.commit_base("設定を入れる")

    def put(self, name: str, data: dict[str, Any]) -> None:
        (self.root / ".ndf").mkdir(exist_ok=True)
        (self.root / ".ndf" / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def commit(self, message: str) -> None:
        git_sandbox.sh(self.root, "add", ".ndf/*.json")
        git_sandbox.sh(self.root, "commit", "-q", "-m", message, identity=True)

    def commit_base(self, message: str) -> None:
        """今の作業場所をコミットし、リモートのベースブランチの先頭にする。"""
        self.commit(message)
        git_sandbox.sh(self.root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git_sandbox.sh(self.root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    def run(self, *argv: str, ai: bool = False) -> dict[str, Any]:
        with self.monkeypatch.context() as patched:
            if ai:
                patched.setenv("CLAUDECODE", "1")
            code = cli.main([*argv, "--root", str(self.root)])
        got = json.loads(self.capsys.readouterr().out.splitlines()[-1])
        assert result.errors(got, code) == []
        return got

    def decide(self, key: str, *, ai: bool = False, by: str = "決めた人", reason: str = "根拠") -> dict[str, Any]:
        return self.run("decide", key, "--reason", reason, "--by", by, ai=ai)

    def ask(self, *rows: dict[str, Any], ai: bool = False) -> dict[str, Any]:
        path = self.host.parent / "asked.json"
        path.write_text(json.dumps({"decisions": rows}), encoding="utf-8")
        return self.run("decide", "--file", str(path), ai=ai)

    def shown(self, key: str, scope: str = "repo") -> dict[str, Any]:
        return next(i for i in self.run("decisions", "--scope", scope)["items"] if i["key"] == key)

    def record(self) -> dict[str, Any]:
        data = json.loads((self.root / ".ndf" / RECORD).read_text(encoding="utf-8"))
        assert contracts.schema_errors(data, contracts.schema_path("settings-upgrades")) == []
        return data


@pytest.fixture
def place(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> Place:
    return Place(tmp_path, capsys, monkeypatch)


def _kind(got: dict[str, Any]) -> str:
    return got["cause"]["kind"]


# --- 3 つの状態と数 ---


@pytest.mark.parametrize("scope", ["repo", "pc"])
def test_どのキーも_1_つの状態に分かれ_数の合計がキーの数になる(place: Place, scope: str) -> None:
    got = place.run("decisions", "--scope", scope)
    keys = [key for key, d in settings.definitions().items() if ("repo" in d.rules.scopes) == (scope == "repo")]
    metrics = got["metrics"]
    assert [i["key"] for i in got["items"]] == keys
    assert metrics["total"] == len(keys) == sum(metrics[state] for state in setting_decisions.STATES)


def test_決めなくてよいキーを除くどのキーにも_属する質問の名前が_1_つ載る(place: Place) -> None:
    items = [item for scope in ("repo", "pc") for item in place.run("decisions", "--scope", scope)["items"]]
    assert {i["key"] for i in items if "question" not in i} == {i["key"] for i in items if i["state"] == "not_needed"}
    named = {i["key"]: i["question"] for i in items if "question" in i}
    assert (named["backlog.auto_threshold"], named["project.phase"], named["queue.assignee"]) == ("autonomy", "phase", "workload")


def test_決めなくてよいキーは理由を返し_状態で絞っても数は変わらない(place: Place) -> None:
    got = place.run("decisions", "--state", "not_needed")
    assert [i["key"] for i in got["items"]] == ["project.analysis"] and got["items"][0]["reason"]
    assert got["metrics"] == place.run("decisions")["metrics"]
    assert _kind(place.decide("project.analysis")) == "refused"


def _rows(got: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in got["items"] if item["kind"] == "setting-decision"]


@pytest.mark.parametrize(("name", "scope"), [(WRITTEN, "repo"), ("backlog", "repo"), ("queue.concurrency", "pc"), ("queue", "pc")])
def test_キーか区分を渡すと_当たるキーの行だけになり_数は変わらない(place: Place, name: str, scope: str) -> None:
    every, got = place.run("decisions", "--scope", scope), place.run("decisions", name, "--scope", scope)
    wanted = [row for row in _rows(every) if name in (row["key"], row["key"].partition(".")[0])]
    assert _rows(got) == wanted and 0 < len(wanted) < len(_rows(every))
    assert got["metrics"] == every["metrics"]


def test_区分を渡すと_知らないキーの行もその区分のものだけになる(place: Place) -> None:
    place.put("backlog.json", {"version": 1, "capacity": 20, "capasity": 5})
    shown = {name: [i["key"] for i in place.run("decisions", name)["items"]] for name in ("backlog", WRITTEN, "queue")}
    assert {name for name, keys in shown.items() if "backlog.capasity" in keys} == {"backlog"}


def test_区分の知らないキーの行は_名前の順に最後へ並び_当たる行の数に入る(place: Place) -> None:
    place.put("backlog.json", {"version": 1, "no_such": 1, "capasity": 5})
    got = place.run("decisions", "backlog")
    assert [(i["kind"], i["key"]) for i in got["items"][-2:]] == [
        ("setting-finding", "backlog.capasity"),
        ("setting-finding", "backlog.no_such"),
    ]
    assert got["summary"].endswith(f"。backlog に当たる行は {len(got['items'])} 個")


def test_知らない名前を渡すと_schema_と同じ誤りで止まる(place: Place) -> None:
    got = place.run("decisions", "backlog.capasity")
    assert _kind(got) == "invalid" and WRITTEN in got["summary"]
    assert cli.main(["schema", "backlog.capasity"]) != 0
    assert json.loads(place.capsys.readouterr().out.splitlines()[-1])["summary"] == got["summary"]


def test_人が決めるキーは守りの区分と_注釈を付けた_16_個である() -> None:
    definitions = settings.definitions()
    marked = {key for key, d in definitions.items() if d.rules.decider is not None}
    assert marked == {
        "backlog.auto_threshold", "features.design_first", "features.safety_check", "review.profile.waive_kinds", "run.review_paths",
        "verify.environments", "verify.settled_at", "worktree.testenv", "worktree.testenv.expose",
        "beginner.stage", "features.beginner_mode", "features.issue_approval", "features.vision_proposals", "kids.stage", "queue.assignee", "queue.scope",
    }  # fmt: skip
    human = {key for key, d in definitions.items() if setting_decisions.decider_of(d) == setting_decisions.HUMAN}
    assert human == marked | {key for key, d in definitions.items() if d.rules.class_ == settings.GUARD}


def test_行わないと記録した対応の項目のキーは_その理由とコミットで決めたになり_AI_は変えられない(place: Place) -> None:
    place.put(RECORD, {"version": 1, "items": {"split-docs": {**ITEMS["mvv"]}, "worktree-deps": {**ITEMS["mvv"]}}})
    place.commit_base("対応しないと決める")
    item = next(i for i in upgrades.all_items() if i.id == "worktree-deps")
    for key in item.keys:
        shown = place.shown(key)
        assert (shown["state"], shown["by"]["kind"], shown["reason"]) == ("decided", "human", "試作なので決めない")
        assert shown["at"] and shown["ndf_version"] == "12.10.0"
        assert _kind(place.decide(key, ai=True)) == "refused"


@pytest.mark.parametrize(("trailer", "state"), [("\n\nNDF-Phase-Setup: auto", "decided"), ("", "undecided")])
def test_段階の自動設定が書いた段階だけは_決定の記録が無くても決めたになる(place: Place, trailer: str, state: str) -> None:
    place.put("project.json", {"version": 1, "phase": "initial"})
    place.commit_base(f"段階を書く\n\n新しいリポジトリと判定した{trailer}")
    shown = place.shown("project.phase")
    assert shown["state"] == state
    assert ("by" in shown) == (state == "decided")


# --- 決定の記録 ---


@pytest.mark.parametrize(("key", "is_set", "value"), [(WRITTEN, True, 20), (HUMAN_KEY, False, 8)])
def test_書いた値も既定のままも_値と決めた者と根拠と日付とバージョンが残る(place: Place, key: str, is_set: bool, value: int) -> None:
    before = place.run("decisions")["metrics"]
    assert place.decide(key, by="alice", reason="今の量で足りる")["items"][0]["state"] == "decided"
    row = place.record()["decisions"][key]
    assert (row["set"], row["value"], row["by"], row["reason"]) == (is_set, value, {"kind": "human", "name": "alice"}, "今の量で足りる")
    assert row["at"] and row["ndf_version"] and row["definition"]
    after = place.run("decisions")["metrics"]
    assert (after["decided"], after["undecided"]) == (before["decided"] + 1, before["undecided"] - 1)


def test_既定と同じ値を書いて決めたことも残る(place: Place) -> None:
    place.put("backlog.json", {"version": 1, "auto_threshold": 8})
    place.decide(HUMAN_KEY)
    assert (place.record()["decisions"][HUMAN_KEY]["set"], place.shown(HUMAN_KEY)["state"]) == (True, "decided")


def test_バージョン_1_の記録の項目を変えずに_2_へ移し_対応の記録も決定を消さない(place: Place) -> None:
    place.put(RECORD, {"version": 1, "items": ITEMS})
    place.decide(PLAIN)
    assert (place.record()["version"], place.record()["items"]) == (2, ITEMS)
    kept = place.record()["decisions"]
    place.run("upgrades", "--decline", "glossary", "--reason", "用語が少ない")
    assert place.record()["decisions"] == kept
    assert place.record()["items"].keys() == {*ITEMS, "glossary"}


def test_設定を行うかの回答を_決定を足しても残す(place: Place) -> None:
    setup = {
        "choice": "yes",
        "by": {"kind": "human", "name": "owner"},
        "undecided": 188,
        "at": "2027-01-10T02:00:00+00:00",
        "ndf_version": None,
    }
    place.put(RECORD, {"version": 2, "items": {}, "decisions": {}, "setup": setup})
    place.decide(PLAIN)
    assert place.record()["setup"] == setup and place.run("decisions")["metrics"]["setup"] == "yes"


@pytest.mark.parametrize(
    "bad",
    [
        {"key": "no.such", "reason": "よい"},
        {"key": WRITTEN, "reason": " "},
        {"key": PLAIN, "reason": "よい"},
        {"key": WRITTEN, "reason": "よい", "premises": ["天気"]},
        {"key": WRITTEN, "reason": "よい", "premises": ["setting:queue.scope"]},
        {"key": FRESH, "reason": "よい"},
    ],
    ids=["知らないキー", "空の根拠", "同じキー", "知らない前提", "個人の設定の前提", "スキーマに合わない値"],
)
def test_1_つでも断る理由があれば何も書かない(place: Place, bad: dict[str, Any]) -> None:
    place.put("backlog.json", {"version": 1, "capacity": 20, "quality": {"min": "多い"}})
    assert place.ask({"key": PLAIN, "reason": "よい"}, bad)["status"] == "stopped"
    assert not (place.root / ".ndf" / RECORD).exists()


@pytest.mark.parametrize("argv", [(), (PLAIN,), ("--reason", "よい"), (PLAIN, "--reason", "よい", "--file", "x.json")])
def test_キーと根拠の組か_file_のどちらかだけを受ける(place: Place, argv: tuple[str, ...]) -> None:
    assert _kind(place.run("decide", *argv)) == "invalid"


# --- 見直す条件 ---


def test_前提の設定が変わると_それを持つキーだけがまだ決めていないに戻る(place: Place) -> None:
    place.put("project.json", {"version": 1, "phase": "initial"})
    place.ask({"key": PLAIN, "reason": "段階が初期", "premises": ["setting:project.phase"]}, {"key": WRITTEN, "reason": "量"})
    assert (place.shown(PLAIN)["state"], place.shown(WRITTEN)["state"]) == ("decided", "decided")
    place.put("project.json", {"version": 1, "phase": "production"})
    assert (place.shown(PLAIN)["state"], place.shown(PLAIN)["review"]) == ("undecided", ["premise:setting:project.phase"])
    assert place.shown(WRITTEN)["state"] == "decided"


PATHS = "run.review_paths"


def _with_paths(place: Place, *names: str) -> None:
    """`login.py` だけがあるリポジトリに、パスの設定を書く。"""
    place.put("settings.json", {"version": 1, "run": {"review_paths": list(names)}})
    (place.root / "login.py").write_text("x\n", encoding="utf-8")


@pytest.mark.parametrize("name", ["login.py", "**/login.py"])
def test_決めたときに当たったパスに_1_つも当たらなくなると見直しになる(place: Place, name: str) -> None:
    _with_paths(place, name)
    assert place.decide(PATHS)["items"][0]["state"] == "decided"
    (place.root / "login.py").rename(place.root / "signin.py")
    shown = place.shown(PATHS)
    assert (shown["state"], shown["review"]) == ("undecided", [f"premise:files:{name}"])
    (review,) = [one for one in shown["findings"] if one["kind"] == "changed_premise"]
    assert f"{name} に当たるファイル" in review["text"]
    assert place.decide(PATHS)["items"][0]["state"] == "decided"  # 当たらないと知って決め直せば、繰り返さない


def test_決めたときから当たらないパスと除外のパスは見直しにならない(place: Place) -> None:
    _with_paths(place, "gone/**", "login.py", "!login_test.py")
    place.decide(PATHS)
    assert place.record()["decisions"][PATHS]["premises"] == {"files:login.py": "some"}
    assert place.shown(PATHS)["state"] == "decided"


def test_パスの前提を持たない前の形の記録は_そのまま読め_見直しにならない(place: Place) -> None:
    _with_paths(place, "login.py")
    place.decide(PATHS)
    record = place.record()
    record["decisions"][PATHS]["premises"] = {}
    place.put(RECORD, record)
    (place.root / "login.py").unlink()
    assert place.shown(PATHS)["state"] == "decided" and "review" not in place.shown(PATHS)


# --- 見つけたこと（#7911） ---


def _kinds(item: dict[str, Any]) -> list[str]:
    return [one["kind"] for one in item.get("findings", [])]


def test_見つけたことのあるキーにだけ_種類と説明の文と根拠が載る(place: Place) -> None:
    place.put("backlog.json", {"version": 1, "capacity": "多い"})
    for name in ("test_a.py", "uv.lock"):
        (place.root / name).write_text("x\n", encoding="utf-8")
    git_sandbox.sh(place.root, "add", ".")
    place.commit("テストと lock を足す")
    got = {i["key"]: i for i in place.run("decisions")["items"]}
    assert {key: _kinds(item) for key, item in got.items() if "findings" in item and "state_mismatch" in _kinds(item)}.keys() == {
        "project.test", "project.workflow.regenerate",
        "worktree.deps.run", "worktree.deps.copy_from_main", "worktree.deps.copy_as_real", "worktree.deps.uv_sync_args",
    }  # fmt: skip
    mismatch = next(one for one in got["project.test"]["findings"] if one["kind"] == "state_mismatch")
    assert mismatch["text"] and mismatch["evidence"] == [{"name": "テスト", "value": "python", "where": "test_a.py"}]
    (broken,) = got[WRITTEN]["findings"]
    assert (broken["kind"], broken["evidence"][0]["value"]) == ("invalid", "多い")
    assert got[PLAIN]["state"] == "undecided" and "findings" not in got[PLAIN]


def test_知らないキーは_状態で絞らないときだけ_別の種類の行で載り_数に入らない(place: Place) -> None:
    before = place.run("decisions")["metrics"]
    place.put("backlog.json", {"version": 1, "capacity": 20, "no_such": 1})
    got = place.run("decisions")
    (row,) = [i for i in got["items"] if i["kind"] == "setting-finding"]
    assert (row["key"], _kinds(row), row["findings"][0]["evidence"][0]["where"]) == (
        "backlog.no_such",
        ["unknown_key"],
        ".ndf/backlog.json",
    )
    assert got["metrics"] == before
    assert {i["kind"] for i in place.run("decisions", "--state", "undecided")["items"]} == {"setting-decision"}


def test_PC_の設定に残る知らないキーは_PC_の一覧にだけ載る(place: Place) -> None:
    (place.host / "user.json").write_text(json.dumps({"version": 1, "no_such": {"key": 1}}), encoding="utf-8")
    rows = {
        scope: [i["key"] for i in place.run("decisions", "--scope", scope)["items"] if i["kind"] == "setting-finding"]
        for scope in ("repo", "pc")
    }
    assert rows["repo"] == [] and len(rows["pc"]) == 1 and rows["pc"][0].startswith("no_such")


@pytest.mark.parametrize(("value", "review"), [(30, ["value"]), (-1, ["invalid", "value"])])
def test_記録せずに変えた値と_スキーマに合わない値は見直しになる(place: Place, value: int, review: list[str]) -> None:
    place.decide(WRITTEN)
    place.put("backlog.json", {"version": 1, "capacity": value})
    assert (place.shown(WRITTEN)["state"], place.shown(WRITTEN)["review"]) == ("undecided", review)


def test_キーの定義が変わると_既定のままと決めたキーだけが見直しになる(place: Place) -> None:
    place.ask({"key": PLAIN, "reason": "既定でよい"}, {"key": WRITTEN, "reason": "量"})
    record = place.record()
    for row in record["decisions"].values():
        row["definition"] = "0" * 12
    place.put(RECORD, record)
    assert place.shown(PLAIN)["review"] == ["definition"] and place.shown(WRITTEN)["state"] == "decided"


# --- AI の会話の中 ---


def test_AI_は自分が決めるキーを決め_後から決め直せる(place: Place) -> None:
    assert place.decide(PLAIN, ai=True)["items"][0]["by"]["kind"] == "ai"
    for value in (2, 3):
        place.put("backlog.json", {"version": 1, "capacity": 20, "quality": {"min": value}})
        got = place.decide(FRESH, ai=True)["items"][0]
        assert (got["state"], got["value"]) == ("decided", value) and "existing" not in got
        place.commit_base("AI が決めた値を入れる")


@pytest.mark.parametrize("key", [HUMAN_KEY, "worktree.testenv", "worktree.testenv.expose", "project.phase", "queue.scope"])
def test_AI_は人が決めるキーを_未設定のままでも記録できず_人の端末からは記録できる(place: Place, key: str) -> None:
    assert _kind(place.decide(key, ai=True)) == "refused"
    assert place.decide(key)["status"] == "ok"


def test_AI_は人が決めた値を_同じ値でも記録し直せない(place: Place) -> None:
    place.decide(PLAIN)
    before = place.record()
    assert _kind(place.decide(PLAIN, ai=True)) == "refused" and place.record() == before


def test_AI_は決めた者の分からない値を_残すとは決められるが_変えられない(place: Place) -> None:
    assert place.decide(WRITTEN, ai=True)["items"][0]["existing"] is True
    place.commit_base("残すと決める")
    place.put("backlog.json", {"version": 1, "capacity": 30})
    place.commit("作業のブランチで変える")
    assert _kind(place.decide(WRITTEN, ai=True)) == "refused"
    place.put("backlog.json", {"version": 1})
    assert _kind(place.decide(WRITTEN, ai=True)) == "refused"  # 消すのも変えることに入る
    assert place.decide(WRITTEN)["status"] == "ok"


def test_AI_は_記録の無いまま人が変えた値を_自分の値とみなさない(place: Place) -> None:
    place.put("backlog.json", {"version": 1, "quality": {"min": 2}})
    place.decide(FRESH, ai=True)
    place.put("backlog.json", {"version": 1, "quality": {"min": 7}})
    place.commit_base("人が記録せずに変える")
    place.put("backlog.json", {"version": 1, "quality": {"min": 3}})
    assert _kind(place.decide(FRESH, ai=True)) == "refused"


def test_AI_は無い所にコマンドを書けるが_書いてあるコマンドは自分が決めた後でも変えられない(place: Place) -> None:
    def steps(command: str) -> dict[str, Any]:
        return {"version": 1, "steps": [{"name": "組み立て", "stage": "production", "command": [command]}]}

    place.put("release.json", steps("make"))
    assert place.decide(COMMAND, ai=True)["status"] == "ok"
    place.commit_base("リリースの手順を入れる")
    place.put("release.json", steps("other"))
    assert _kind(place.decide(COMMAND, ai=True)) == "refused"


# --- PC と個人の設定 ---


def test_PC_と個人の設定の決定は_その_PC_だけに残り_リポジトリの数に入らない(place: Place) -> None:
    before = place.run("decisions")["metrics"]
    place.ask({"key": "queue.concurrency", "reason": "この PC の CPU"}, {"key": "queue.scope", "reason": "自分の範囲"})
    assert not (place.root / ".ndf" / RECORD).exists()
    assert place.run("decisions")["metrics"] == before
    assert place.run("decisions", "--scope", "pc")["metrics"]["decided"] == 2


def test_個人の設定の決定は_ほかの_clone_では決めたことにならない(place: Place) -> None:
    place.ask({"key": "queue.concurrency", "reason": "CPU"}, {"key": "queue.scope", "reason": "範囲"})
    place.init(place.root.parent / "other")
    assert (place.shown("queue.concurrency", "pc")["state"], place.shown("queue.scope", "pc")["state"]) == ("decided", "undecided")


def test_リポジトリの記録に_PC_の上書きの値を入れない(place: Place) -> None:
    (place.host / "pc.json").write_text(json.dumps({"version": 1, "queue": {"dependencies": False}}), encoding="utf-8")
    place.decide("queue.dependencies")
    row = place.record()["decisions"]["queue.dependencies"]
    assert (row["set"], row["value"]) == (False, True)


def test_AI_は_PC_に書いてある値を残すと決められるが_変えられない(place: Place) -> None:
    pc = place.host / "pc.json"
    pc.write_text(json.dumps({"version": 1, "queue": {"concurrency": 2}}), encoding="utf-8")
    assert place.decide("queue.concurrency", ai=True)["items"][0]["existing"] is True
    pc.write_text(json.dumps({"version": 1, "queue": {"concurrency": 4}}), encoding="utf-8")
    assert _kind(place.decide("queue.concurrency", ai=True)) == "refused"


def test_コンテナの中では_作り直すと消える_PC_の決定を記録しない(place: Place) -> None:
    place.monkeypatch.setenv("NDF_IN_CONTAINER", "1")
    assert _kind(place.decide("queue.concurrency")) == "refused"
    assert place.decide(PLAIN)["status"] == "ok"


@pytest.mark.parametrize("data", [{"version": 9}, {"version": 1, "pc": {"queue.scope": {}}, "local": {}}])
def test_PC_の決定のファイルが読めなければ_数えずに止まる(place: Place, data: dict[str, Any]) -> None:
    (place.host / "decisions.json").write_text(json.dumps(data), encoding="utf-8")
    assert _kind(place.run("decisions")) == "invalid"
