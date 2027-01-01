"""`ndf settings set`・`unset`・`decide` の `--choice` と `--reason`（#7937）: AI の会話の中では、人が決めるキーと変えるには人に聞く値を、
質問で人が選んだ値だけ書いて記録する。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from given_question import THIS_VALUE, given_question
from ndf import contracts
from ndf.contracts import result
from ndf.core import setting_decisions, settings
from ndf.core.setting_decisions import Now, Value
from ndf.domains.ask import cli as ask_cli
from ndf.domains.project import check as project_check
from ndf.domains.project import setting_questions as sq
from ndf.domains.settings import cli, write
from strategy_fixture import section

LIMIT, PATHS, PLAIN, WRITTEN = "backlog.auto_threshold", "pace.boundary_paths", "backlog.quality.min", "backlog.capacity"
WHY = "使われ方に合うため"


class Place:
    """ベースブランチに設定のあるリポジトリの worktree で打つ `ndf ask`・`ndf settings`。"""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self.main, self.root, self.host = base / "main", base / "tree", base / "config/ndf/settings"
        self._base, self._patch, self._capsys = base, monkeypatch, capsys
        self.main.mkdir()
        self.host.mkdir(parents=True)
        monkeypatch.setenv("NDF_STATE_HOME", str(base / "state"))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(base / "config"))
        monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
        for name in ("NDF_IN_CONTAINER", "NDF_ASK_SCREEN", "NDF_AI_CHILD", "NDF_FACTORY_RUN", "CLAUDE_CODE_ENTRYPOINT"):
            monkeypatch.delenv(name, raising=False)
        git_sandbox.sh(self.main, "init", "-q", "-b", "main")
        (self.main / ".ndf").mkdir()
        (self.main / ".ndf/backlog.json").write_text(json.dumps({"version": 1, "capacity": 20}), encoding="utf-8")
        git_sandbox.sh(self.main, "add", ".")
        git_sandbox.sh(self.main, "commit", "-q", "-m", "設定", identity=True)
        git_sandbox.sh(self.main, "worktree", "add", "-q", "-b", "work", str(self.root))
        self.base_here()
        monkeypatch.chdir(self.root)

    def base_here(self) -> None:
        """今の作業場所の設定を、ベースブランチの先頭にする。"""
        git_sandbox.sh(self.root, "add", ".ndf")
        git_sandbox.sh(self.root, "commit", "-q", "--allow-empty", "-m", "入れる", identity=True)
        git_sandbox.sh(self.root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git_sandbox.sh(self.root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    def _run(self, main: Any, argv: tuple[str, ...], ai: bool) -> dict[str, Any]:
        with self._patch.context() as patched:
            if ai:
                patched.setenv("CLAUDECODE", "1")
            code = main(list(argv))
        got = json.loads(self._capsys.readouterr().out.strip().splitlines()[-1])
        assert result.errors(got, code) == []
        return got

    def ai(self, *argv: str) -> dict[str, Any]:
        return self._run(cli.main, argv, True)

    def human(self, *argv: str) -> dict[str, Any]:
        return self._run(cli.main, argv, False)

    def ask(self, draft: dict[str, Any], *answer: str) -> str:
        """AI が質問を出し、`answer` があれば人が自分の端末で回答した、質問の ID。"""
        path = self._base / "q.json"
        path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        opened = self._run(ask_cli.main, ("open", "--language", "ja", "--file", str(path)), True)
        assert opened["status"] == "ok", opened
        ident = str(opened["items"][0]["id"])
        if answer:
            assert self._run(ask_cli.main, ("answer", ident, *answer), False)["status"] == "ok"
        return ident

    def given(self, key: str, value: Value, *answer: str) -> str:
        """会話で人が指定した値の質問に、人が回答したもの。省けば「この値にする」。"""
        return self.ask(self.draft(key, value), *(answer or ("--option", THIS_VALUE)))

    def draft(self, key: str, value: Value) -> dict[str, Any]:
        return given_question(key, "repo", self.now(key).value, value)

    def now(self, key: str) -> Now:
        """リポジトリの今の値。"""
        found = settings.definition(key)
        rows = [one.value for one in settings.Settings(self.root, self.main, {}).written(found)]
        return Now(Value(True, rows[-1]) if rows else Value(False, settings.default_of(found)), "", False)

    def put(self, name: str, data: dict[str, Any]) -> None:
        (self.root / ".ndf" / name).write_text(json.dumps({"version": 1, **data}), encoding="utf-8")

    def row(self, key: str) -> dict[str, Any]:
        """記録した決定。無ければ空。"""
        path = self.root / ".ndf/upgrades.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        assert data is None or contracts.schema_errors(data, contracts.schema_path("settings-upgrades")) == []
        found: Optional[dict[str, Any]] = data and data["decisions"].get(key)
        return found or {}


@pytest.fixture
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Place:
    return Place(tmp_path, monkeypatch, capsys)


def _refused(got: dict[str, Any]) -> str:
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "refused"), got
    return str(got["cause"]["detail"])


# --- 人の選択なし ---

VALUES = {
    LIMIT: "5",
    PATHS: '["auth/**"]',
    "features.design_first": "false",
    "verify.environments": '{"ci": {"about": "a", "reach": "b", "parallel": 1}}',
}


@pytest.mark.parametrize("key", VALUES)
def test_AI_は人が決めるキーを_未設定からでも_人の選択なしに書けず記録もできない(place: Place, key: str) -> None:
    for argv in (("set", key, VALUES[key], "--scope", "repo"), ("unset", key, "--scope", "repo")):
        for reason in ((), ("--reason", "AI の考え")):
            _refused(place.ai(*argv, *reason))
    _refused(place.ai("decide", key, "--reason", "AI の考え"))
    assert place.now(key).value.set is False and place.row(key) == {}


@pytest.mark.parametrize("key", ["worktree.testenv.expose", "worktree.testenv"])
def test_AI_はテスト環境を外へ公開する設定を_未設定からでも_人の選択なしに書けず記録もできない(place: Place, key: str) -> None:
    value = {"base": "example.test"} if key.endswith("expose") else {"expose": {"base": "example.test"}}
    _refused(place.ai("set", key, json.dumps(value), "--scope", "repo"))
    _refused(place.ai("decide", key, "--reason", "便利"))
    assert place.row(key) == {} and not (place.root / ".ndf/worktree.json").exists()


def test_断る文に_質問の出し方と_回答の後に打つコマンドが載る(place: Place) -> None:
    text = _refused(place.ai("set", PATHS, '["auth/**"]', "--scope", "repo"))
    assert all(part in text for part in ("ndf ask open", "ndf-ask:setting", '"question": "given"', "project-analysis.md"))
    assert f"`ndf settings set {PATHS} '[\"auth/**\"]' --scope repo --choice <質問の ID>`" in text
    assert f"`ndf settings unset {PATHS} --scope repo --choice <質問の ID>`" in _refused(place.ai("unset", PATHS, "--scope", "repo"))


# --- 人の選択 ---


def test_会話で人が選んだ値を書くと_人が決めた決定が一度に残る(place: Place) -> None:
    ident = place.given(LIMIT, Value(True, 5), "--option", THIS_VALUE, "--note", "急ぎだけ先に", "--by", "owner")
    got = place.ai("set", LIMIT, "5", "--scope", "repo", "--choice", ident)
    row = place.row(LIMIT)
    assert got["status"] == "ok" and place.now(LIMIT).value == (True, 5)
    assert (row["set"], row["value"], row["by"]) == (True, 5, {"kind": "human", "name": "owner"})
    assert row["answer"] == {"question": "given", "option": THIS_VALUE, "id": ident} and "急ぎだけ先に" in row["reason"]
    assert [i["state"] for i in got["items"] if i["kind"] == "setting-decision"] == ["decided"]


def test_未回答_値かスコープの違い_同じキーへの_2_回目は断り_何も書かない(place: Place) -> None:
    key = "features.safety_check"
    right = ("set", key, "true", "--scope", "repo", "--choice")
    waiting, ident = place.ask(place.draft(key, Value(True, True))), place.given(key, Value(True, True))
    texts = [
        _refused(place.ai(*right, waiting)),
        _refused(place.ai("set", key, "true", "--scope", "local", "--choice", ident)),
        _refused(place.ai("set", key, "false", "--scope", "repo", "--choice", ident)),
    ]
    assert all("ndf ask open" in text for text in texts)
    assert place.now(key).value.set is False and place.row(key) == {}
    assert place.ai(*right, ident)["status"] == "ok"
    place.human("set", key, "false", "--scope", "repo")
    assert "もう使った" in _refused(place.ai(*right, ident))
    assert place.now(key).value == (True, False)


@pytest.mark.parametrize("key", [LIMIT, WRITTEN], ids=["人が決めるキー", "決めた者の分からない値"])
def test_人が消すほうを選んだキーは消せて決定が残り_選択なしには消せない(place: Place, key: str) -> None:
    place.put("backlog.json", {"auto_threshold": 5, "capacity": 20})
    place.base_here()
    _refused(place.ai("unset", key, "--scope", "repo"))
    assert place.now(key).value.set is True
    ident = place.given(key, Value(False, settings.default_of(settings.definition(key))))
    assert place.ai("unset", key, "--scope", "repo", "--choice", ident)["status"] == "ok"
    row = place.row(key)
    assert place.now(key).value.set is False and (row["set"], row["by"]["kind"]) == (False, "human")


def test_関わるキーを_1_件で選び_今のままにするは断りとして残り_後で変えた値を書き戻せない(place: Place) -> None:
    place.put("backlog.json", {"auto_threshold": 12})
    now = {key: place.now(key) for key in (LIMIT, "ask.mode")}
    draft = sq.question_draft("autonomy", sq.Material(now, {}, {}, {}, ["使う人が増えた"], ("careful", WHY)))
    ident = place.ask(draft, "--option", sq.KEPT, "--note", "今で困っていない")
    keep = ("set", LIMIT, "12", "--scope", "repo", "--choice", ident)
    assert place.ai(*keep)["status"] == "ok"
    assert place.ai("decide", "ask.mode", "--choice", ident)["status"] == "ok"
    for key, one in now.items():
        row = place.row(key)
        assert (row["value"], row["by"]["kind"], row["rejected"]) == (one.value.value, "human", "慎重に")
        assert row["answer"]["question"] == "autonomy" and "今で困っていない" in row["reason"]
    place.human("set", LIMIT, "20", "--scope", "repo")
    _refused(place.ai(*keep))
    assert place.now(LIMIT).value == (True, 20)


def test_値の決まらないキーは決めていないに残り_足りない点の質問で選んだ案の値だけを書ける(place: Place) -> None:
    asked = {key: place.now(key) for key in (PATHS, "run.review_paths")}
    material = sq.Material(asked, {}, {"core": {"run.review_paths": ["auth/**"]}}, {}, ["認証のファイルがある"], ("core", WHY))
    policy = sq.question_draft("protected", material)
    argv = ("set", PATHS, '["billing/**"]', "--scope", "repo", "--choice")
    for ident in (place.ask(policy, "--option", "要点だけ守る"), place.ask(policy, "--note", "課金の所だけ")):
        assert "決まら" in _refused(place.ai(*argv, ident))
        _refused(place.ai("decide", PATHS, "--choice", ident))
    shown = next(i for i in place.ai("decisions")["items"] if i["key"] == PATHS)
    assert (shown["state"], shown["set"]) == ("undecided", False)
    gap = place.ask(sq.gaps_draft({PATHS: sq.Gap(asked[PATHS], ["billing/**"], "free_text")}, WHY), "--option", sq.AS_DRAFTED)
    _refused(place.ai("set", PATHS, '["auth/**"]', "--scope", "repo", "--choice", gap))
    assert place.ai(*argv, gap)["status"] == "ok"
    assert (place.row(PATHS)["value"], place.row(PATHS)["answer"]["question"]) == (["billing/**"], "gaps")


# --- 決めた者ごとの値 ---


def test_AI_が根拠を残して決めた値は_AI_が決め直せる(place: Place) -> None:
    for value in (3, 4):
        assert place.ai("set", PLAIN, str(value), "--scope", "repo", "--reason", f"{value} で足りる")["status"] == "ok"
        row = place.row(PLAIN)
        assert (row["value"], row["by"]["kind"], row["reason"]) == (value, "ai", f"{value} で足りる")
        assert setting_decisions.EXISTING not in row
        place.base_here()
    assert place.ai("unset", PLAIN, "--scope", "repo", "--reason", "既定でよい")["status"] == "ok"


def test_根拠を残さずに書いた値は_決めた者が分からないので_AI_は変えられない(place: Place) -> None:
    assert place.ai("set", PLAIN, "5", "--scope", "repo")["status"] == "ok"
    _refused(place.ai("set", PLAIN, "6", "--scope", "repo", "--reason", "増やす"))
    _refused(place.ai("set", WRITTEN, "9", "--scope", "repo", "--reason", "増やす"))
    assert (place.now(PLAIN).value.value, place.now(WRITTEN).value.value) == (5, 20)


def test_人が決めた値と_人の回答から決めた値は_AI_が決めるキーでも選択なしに変えられない(place: Place) -> None:
    place.human("set", PLAIN, "3", "--scope", "repo", "--reason", "人の理由")
    ident = place.given(WRITTEN, Value(True, 9))
    assert place.ai("set", WRITTEN, "9", "--scope", "repo", "--choice", ident)["status"] == "ok"
    for key in (PLAIN, WRITTEN):
        before = place.now(key)
        _refused(place.ai("set", key, "7", "--scope", "repo", "--reason", "AI の考え"))
        assert place.now(key) == before and place.row(key)["by"]["kind"] == "human"


def test_所有PC_の値も_AI_が決めた値だけを決め直せる(place: Place) -> None:
    key, pc = "queue.concurrency", ("--scope", "pc")
    assert place.ai("set", key, "2", *pc, "--reason", "CPU が 2 つ")["status"] == "ok"
    assert place.ai("set", key, "3", *pc, "--reason", "空きがある")["status"] == "ok"
    row = json.loads((place.host / "decisions.json").read_text(encoding="utf-8"))["pc"][key]
    assert (row["value"], row["by"]["kind"], setting_decisions.EXISTING in row) == (3, "ai", False)
    place.human("set", key, "4", *pc)  # 記録せずに人が変えた
    _refused(place.ai("set", key, "5", *pc, "--reason", "もっと"))


def test_個人の上書きには決定を残せず_reason_は断り_人の選択なら値だけを書いて知らせる(place: Place) -> None:
    key, local = "features.safety_check", ("--scope", "local")
    _refused(place.human("set", key, "true", *local, "--reason", "自分だけ"))
    ident = place.ask(given_question(key, "local", place.now(key).value, Value(True, True)), "--option", THIS_VALUE)
    got = place.ai("set", key, "true", *local, "--choice", ident)
    assert got["status"] == "ok" and "決定を残せない" in got["summary"] and place.row(key) == {}
    assert place.now(key).value == (True, True)


def test_書いてあるコマンドは_人が今の値を選んだときだけ_AI_が記録できる(place: Place) -> None:
    def steps(command: str) -> list[dict[str, Any]]:
        return [{"name": "組み立て", "stage": "production", "command": [command]}]

    key = "release.steps"
    place.put("release.json", {"steps": steps("make")})
    assert place.ai("decide", key, "--reason", "手順")["status"] == "ok"
    place.base_here()
    _refused(place.ai("set", key, json.dumps(steps("other")), "--scope", "repo"))
    ident = place.given(key, Value(True, steps("other")))
    place.put("release.json", {"steps": steps("other")})
    _refused(place.ai("decide", key, "--reason", "AI の考え"))
    assert place.ai("decide", key, "--choice", ident)["status"] == "ok"


# --- `--reason` と人の端末 ---


@pytest.mark.parametrize("key,value", [("doc_prs", "sprint"), ("integrate", "check")])
def test_消した_sprint_のキーが残る設定でも_ほかのキーを書けて_残った値は変えない(place: Place, key: str, value: str) -> None:
    """前のバージョンが必須にしていたキーなので、残る間も設定の書き込みと解析の検査を止めない（#8026・#8058）。"""
    kept = {"branch_strategy": section("plugin")}
    kept["branch_strategy"]["sprint"][key] = value
    place.put("project.json", kept)
    assert place.human("set", "project.phase", "early", "--scope", "repo")["status"] == "ok"
    assert project_check.load(place.root) == {"version": 1, **kept, "phase": "early"}


def test_reason_を付けると_値の変更と決定が一度に残り_複数のキーと消すときも残る(place: Place) -> None:
    got = place.human("set", LIMIT, "5", PLAIN, "2", "--scope", "repo", "--reason", "チームで決めた", "--by", "alice")
    assert got["status"] == "ok" and place.now(LIMIT).value == (True, 5)
    for key, value in ((LIMIT, 5), (PLAIN, 2)):
        row = place.row(key)
        assert (row["value"], row["by"], row["reason"]) == (value, {"kind": "human", "name": "alice"}, "チームで決めた")
    place.human("unset", LIMIT, "--scope", "repo", "--reason", "既定でよい")
    row = place.row(LIMIT)
    assert (row["set"], row["value"], row["reason"]) == (False, 8, "既定でよい")


@pytest.mark.parametrize("reason", [" ", "ghp_" + "a1B2" * 9], ids=["空", "秘密の形"])
def test_根拠が空か秘密の形なら_値も書かない(place: Place, reason: str) -> None:
    assert place.human("set", LIMIT, "5", "--scope", "repo", "--reason", reason)["status"] == "stopped"
    assert place.now(LIMIT).value.set is False and place.row(LIMIT) == {}


def test_人の端末からは_人が決めるキーでも選択なしに書いて消せる(place: Place) -> None:
    assert place.human("set", LIMIT, "5", "--scope", "repo")["status"] == "ok" and place.now(LIMIT).value == (True, 5)
    assert place.human("unset", LIMIT, "--scope", "repo")["status"] == "ok" and place.now(LIMIT).value.set is False
    assert place.row(LIMIT) == {}


def test_NDF_が前のバージョンの値を移す書き込みは_AI_の中でも選択なしに通る(place: Place) -> None:
    env = {"XDG_CONFIG_HOME": str(place.host.parents[1]), "CLAUDECODE": "1"}
    assert write.adopt(settings.Settings(place.main, place.main, env), "queue.scope", "local", "label:now")


# --- `decide --choice` ---


def test_AI_は人が選んだ値と今の値が同じときだけ_値を変えずに人が決めた決定を残す(place: Place) -> None:
    place.put("backlog.json", {"auto_threshold": 5})
    before = (place.root / ".ndf/backlog.json").read_bytes()
    waiting, other = place.ask(place.draft(LIMIT, Value(True, 6))), place.given(LIMIT, Value(True, 6))
    for argv in (("--reason", "AI の考え"), ("--choice", waiting), ("--choice", other)):
        assert _refused(place.ai("decide", LIMIT, *argv))
    assert place.row(LIMIT) == {}
    same = place.given(LIMIT, Value(True, 5))
    for _ in range(2):  # 値を書かないので、選択を使わない
        assert place.ai("decide", LIMIT, "--choice", same)["status"] == "ok"
    row = place.row(LIMIT)
    assert (row["value"], row["by"]["kind"], row["answer"]["id"]) == (5, "human", same)
    assert (place.root / ".ndf/backlog.json").read_bytes() == before


PHASE = "project.phase"


def _phase_draft(place: Place) -> dict[str, Any]:
    """段階を `early` にするかを選ぶ質問。"""
    return {**place.draft(LIMIT, Value(True, 5)), "setting": {"key": PHASE, "writes": [{"option": THIS_VALUE, "value": "early"}]}}


def test_段階も_質問で選んだ値を書くと決定が残り_使った選択で記録し直せる(place: Place) -> None:
    key = PHASE
    ident = place.ask(_phase_draft(place), "--option", THIS_VALUE)
    assert place.ai("set", key, "early", "--scope", "repo", "--choice", ident)["status"] == "ok"
    row = place.row(key)
    assert (row["value"], row["by"]["kind"], row["answer"]["question"]) == ("early", "human", "phase")
    assert place.ai("decide", key, "--choice", ident)["status"] == "ok"
    place.human("set", key, "production", "--scope", "repo")
    _refused(place.ai("decide", key, "--choice", ident))


def test_人の端末でも_質問を渡して段階を書くと_質問の_ID_を持つ決定が残り_2_回目は断る(place: Place) -> None:
    ident = place.ask(_phase_draft(place), "--option", THIS_VALUE)
    argv = ("set", PHASE, "early", "--scope", "repo", "--choice", ident)
    assert place.human(*argv)["status"] == "ok"
    row = place.row(PHASE)
    assert (row["value"], row["by"]["kind"], row["answer"]["id"]) == ("early", "human", ident)
    assert "もう使った" in _refused(place.human(*argv))


@pytest.mark.parametrize("ai", [True, False], ids=["AI の会話", "人の端末"])
def test_無い質問か_未回答か_選んだ値と違う質問を渡すと_段階を書かずに理由が出る(place: Place, ai: bool) -> None:
    run = place.ai if ai else place.human
    waiting, chosen = place.ask(_phase_draft(place)), place.ask(_phase_draft(place), "--option", THIS_VALUE)
    for value, ident, why in (
        ("early", "0" * 32, "1 つに決まらない"),
        ("early", waiting, "まだ回答していない"),
        ("production", chosen, "と違う"),
    ):
        assert why in _refused(run("set", PHASE, value, "--scope", "repo", "--choice", ident))
    assert place.now(PHASE).value.set is False and place.row(PHASE) == {}


def test_段階は_質問を渡さなければ_人の端末からは書けて_AI_からは断る(place: Place) -> None:
    argv = ("set", PHASE, "early", "--scope", "repo")
    assert "無い" in _refused(place.ai(*argv)) and place.now(PHASE).value.set is False
    assert place.human(*argv)["status"] == "ok" and place.now(PHASE).value == (True, "early")
    assert place.row(PHASE) == {}
