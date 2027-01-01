"""守りに関わる設定（`phase`・`branch_strategy`）は、人が選んだ記録が無ければ AI からの書き込みを断る（#7664）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import ASKED, OUTPUT

from ndf.core import settings as core
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import setting_choice
from ndf.domains.project import cli as project_cli
from ndf.domains.project import strategy_measure
from ndf.domains.project import strategy_write as bw
from ndf.domains.settings import cli as settings_cli

AI_MARKERS = {"claude": "CLAUDECODE", "codex": "CODEX_THREAD_ID"}
DOCS = bw.init_values("docs", {"production": "main"}, bw.load_presets())[0]
SET = ("set", "project.phase", "early", "--scope", "repo")
UNSET = ("unset", "project.phase", "--scope", "repo")


class Repo:
    """リンクした worktree（守りの設定はここで書く）と、AI の中か人の端末かの切り替え。"""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        main, self.top = base / "main", base / "tree"
        main.mkdir()
        self._patch, self._capsys = monkeypatch, capsys
        self._git(main, "init", "-q", "-b", "main")
        (main / ".ndf").mkdir()
        (main / ".ndf/project.json").write_text(json.dumps({"version": 1, "phase": "production"}), encoding="utf-8")
        (main / "a.py").write_text("one\n", encoding="utf-8")
        self._git(main, "add", ".")
        self._git(main, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "c")
        self._git(main, "worktree", "add", "-q", "-b", "w", str(self.top))
        self.file = self.top / ".ndf/project.json"
        monkeypatch.chdir(self.top)
        monkeypatch.setenv("NDF_STATE_HOME", str(base / "state"))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(base / "config"))
        monkeypatch.setattr(core, "CONTAINER_MARKERS", ())
        unset = ("SLACK_BOT_TOKEN", "NDF_ASK_SCREEN", "NDF_IN_CONTAINER", "NDF_AI_CHILD", "NDF_FACTORY_RUN", "CLAUDE_CODE_ENTRYPOINT")
        for name in unset:
            monkeypatch.delenv(name, raising=False)
        self.by_human()

    @staticmethod
    def _git(at: Path, *argv: str) -> None:
        subprocess.run(["git", *argv], cwd=at, check=True, capture_output=True)

    def by_human(self) -> None:
        for name in AI_MARKERS.values():
            self._patch.delenv(name, raising=False)

    def by_ai(self, runtime: str = "claude") -> None:
        self._patch.setenv(AI_MARKERS[runtime], "1")

    def project(self) -> dict[str, Any]:
        return json.loads(self.file.read_text(encoding="utf-8"))

    def declare(self) -> None:
        self.file.write_text(json.dumps({**self.project(), "branch_strategy": DOCS}), encoding="utf-8")

    def ask(self, *argv: str) -> dict[str, Any]:
        return self._run(ask_cli.main, *argv)

    def settings(self, *argv: str) -> dict[str, Any]:
        return self._run(settings_cli.main, *argv)

    def strategy(self, *argv: str) -> dict[str, Any]:
        return self._run(project_cli.main, "branch-strategy", *argv)

    def _run(self, main: Any, *argv: str) -> dict[str, Any]:
        main(list(argv))
        return json.loads(self._capsys.readouterr().out.strip().splitlines()[-1])

    def open(self, key: str, *writes: dict[str, Any], **changed: Any) -> dict[str, Any]:
        """AI が質問を出す。選択肢は「変える」「消す」「今のまま」。"""
        given = {
            "source": setting_choice.SOURCE,
            "question": "設定をどうするか",
            "findings": ["使う人が増えた"],
            "evidence": [OUTPUT],
            **ASKED,
            "options": [{"label": n, "changes": f"{n}と承認の動きが決まる"} for n in ("変える", "消す", "今のまま")],
            "recommendation": {"option": "変える", "reason": "使われ方に合うため"},
            "setting": {"key": key, "writes": list(writes)},
            **changed,
        }
        path = self.top.parent / "q.json"
        path.write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
        return self.ask("open", "--language", "ja", "--file", str(path))

    def chosen(self, key: str, *writes: dict[str, Any], option: str = "変える", **changed: Any) -> str:
        """AI が質問を出し、人が自分の端末で `option` と回答した質問の ID。AI の中へ戻す。"""
        self.by_ai()
        ident = self.open(key, *writes, **changed)["items"][0]["id"]
        self.by_human()
        assert self.ask("answer", ident, "--option", option)["status"] == "ok"
        self.by_ai()
        return ident


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Repo:
    monkeypatch.setattr(strategy_measure, "classify_repo", lambda *a, **k: ("new", []))
    monkeypatch.setattr(strategy_measure, "init_facts", lambda *a, **k: {"production": "main"})
    return Repo(tmp_path, monkeypatch, capsys)


PHASE_WRITES = ({"option": "変える", "value": "early"}, {"option": "消す", "unset": True})


@pytest.mark.parametrize("runtime", list(AI_MARKERS))
@pytest.mark.parametrize("argv", [SET, ("set", "project.phase", "initial", "--scope", "repo"), UNSET], ids=["early", "initial", "unset"])
def test_an_ai_cannot_write_the_phase_without_a_choice(repo: Repo, runtime: str, argv: tuple[str, ...]) -> None:
    before = repo.file.read_bytes()
    repo.by_ai(runtime)
    got = repo.settings(*argv)
    assert got["cause"]["kind"] == "refused" and repo.file.read_bytes() == before


@pytest.mark.parametrize("runtime", list(AI_MARKERS))
@pytest.mark.parametrize("verb", ["init", "write", "remove"])
def test_an_ai_cannot_write_the_strategy_without_a_choice(repo: Repo, runtime: str, verb: str) -> None:
    argv = {"init": ("init", "--kind", "docs"), "write": ("write",), "remove": ("remove",)}[verb]
    if verb != "init":
        repo.declare()
    if verb == "write":
        (repo.top.parent / "answers.json").write_text(json.dumps({"/merge/commit": "squash"}), encoding="utf-8")
        argv = ("write", "--answers", str(repo.top.parent / "answers.json"))
    before = repo.file.read_bytes()
    repo.by_ai(runtime)
    shown = repo.strategy(*argv, *(("--dry-run",) if verb == "init" else ()))
    assert shown["status"] == "ok" and shown["diff"] and shown["digest"]
    got = repo.strategy(*argv, *(() if verb == "init" else ("--digest", shown["digest"])))
    assert got["status"] == "stopped" and got["failed"][0]["rule"] == "choice"
    assert (got["diff"], got["digest"]) == (shown["diff"], shown["digest"])
    assert repo.file.read_bytes() == before


def test_a_human_choice_lets_an_ai_write_the_phase_once(repo: Repo) -> None:
    ident = repo.chosen("project.phase", *PHASE_WRITES)
    assert repo.settings(*SET, "--choice", ident)["status"] == "ok"
    assert repo.project()["phase"] == "early"
    repo.by_human()
    assert repo.settings("set", "project.phase", "production", "--scope", "repo")["status"] == "ok"
    repo.by_ai()
    assert repo.settings(*SET, "--choice", ident)["cause"]["kind"] == "refused"
    assert repo.project()["phase"] == "production"


def test_a_human_choice_lets_an_ai_unset_the_phase(repo: Repo) -> None:
    ident = repo.chosen("project.phase", *PHASE_WRITES, option="消す")
    assert repo.settings(*UNSET, "--choice", ident[:8])["status"] == "ok"
    assert "phase" not in repo.project()


def test_a_human_choice_lets_an_ai_write_the_shown_strategy_once(repo: Repo) -> None:
    repo.by_ai()
    digest = repo.strategy("init", "--kind", "docs")["digest"]
    ident = repo.chosen("project.branch_strategy", {"option": "変える", "digest": digest})
    assert repo.strategy("init", "--kind", "docs", "--choice", ident)["status"] == "ok"
    assert repo.project()["branch_strategy"] == DOCS
    repo.file.write_text(json.dumps({"version": 1, "phase": "production"}), encoding="utf-8")
    assert repo.strategy("init", "--kind", "docs", "--choice", ident)["status"] == "stopped"
    assert "branch_strategy" not in repo.project()


def test_a_choice_of_another_diff_does_not_write_the_strategy(repo: Repo) -> None:
    ident = repo.chosen("project.branch_strategy", {"option": "変える", "digest": "0" * 64})
    assert repo.strategy("init", "--kind", "docs", "--choice", ident)["failed"][0]["rule"] == "choice"
    repo.by_human()
    assert repo.strategy("init", "--kind", "docs", "--choice", ident)["failed"][0]["rule"] == "choice"
    assert "branch_strategy" not in repo.project()


def _delivery(digest: str) -> dict[str, Any]:
    """届け方の質問の `setting`: 選択肢ごとに、ブランチ戦略と、一緒に決まる設定を書く。"""
    strategy = {"key": "project.branch_strategy", "scope": "repo"}
    other = {"key": "release.undistributed", "scope": "repo", "unset": True}
    changing = {"option": "変える", "writes": [other, {**strategy, "digest": digest}]}
    return {"question": "delivery", "choices": [changing, {"option": "今のまま", "writes": [{**strategy, "unset": True}]}]}


def test_an_answer_about_delivery_lets_an_ai_write_the_chosen_strategy_once(repo: Repo) -> None:
    """届け方の質問の回答は、複数の設定を選ぶ形でも、選ばれたブランチ戦略の差分を 1 回だけ書ける（#7949）。"""
    result = repo.top.parent / "values.json"
    result.write_text(json.dumps({"status": "ok", "values": DOCS}), encoding="utf-8")
    write = ("write", "--result", str(result))
    digest = repo.strategy(*write)["digest"]
    ident = repo.chosen("", setting=_delivery(digest))
    assert repo.strategy(*write, "--digest", digest, "--choice", ident)["status"] == "ok"
    assert repo.project()["branch_strategy"] == DOCS
    assert repo.settings("decide", "project.branch_strategy", "--choice", ident)["status"] == "ok"
    # 一緒に選ばれた設定は、ブランチ戦略を書いた後も、同じ回答で書ける
    assert repo.settings("unset", "release.undistributed", "--scope", "repo", "--choice", ident)["status"] == "ok"
    repo.file.write_text(json.dumps({"version": 1, "phase": "production"}), encoding="utf-8")
    again = repo.strategy(*write, "--digest", digest, "--choice", ident)
    assert "もう使った" in again["failed"][0]["reason"] and "branch_strategy" not in repo.project()


@pytest.mark.parametrize("case", ["別の選択肢", "別の差分", "未回答", "別の質問", "別のリポジトリ"])
def test_an_answer_that_did_not_choose_the_strategy_is_refused(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    init = ("init", "--kind", "docs")
    digest = repo.strategy(*init, "--dry-run")["digest"]
    setting = _delivery("0" * 64 if case == "別の差分" else digest)
    if case == "別の質問":
        unset = {"key": "pace.boundary_paths", "scope": "repo", "unset": True}
        setting = {"question": "given", "choices": [{"option": "変える", "writes": [unset]}]}
    if case == "別のリポジトリ":
        subprocess.run(["git", "init", "-q", str(tmp_path / "other")], check=True)
        (tmp_path / "other/a.py").write_text("one\n", encoding="utf-8")
        monkeypatch.chdir(tmp_path / "other")
    if case == "未回答":
        repo.by_ai()
        ident = repo.open("", setting=setting)["items"][0]["id"]
        repo.ask("answer", ident, "--option", "変える")  # AI の中からの回答は、人の回答にならない
    else:
        ident = repo.chosen("", option="今のまま" if case == "別の選択肢" else "変える", setting=setting)
    monkeypatch.chdir(repo.top)
    got = repo.strategy(*init, "--choice", ident)
    why = {"未回答": "まだ回答していない", "別の質問": "1 つに決まらない", "別のリポジトリ": "1 つに決まらない"}
    assert got["failed"][0]["rule"] == "choice" and why.get(case, "と違う") in got["failed"][0]["reason"]
    assert "branch_strategy" not in repo.project()


@pytest.mark.parametrize("option", ["消す", "今のまま"])
def test_a_choice_of_another_value_writes_nothing_and_stays_usable(repo: Repo, option: str) -> None:
    ident = repo.chosen("project.phase", *PHASE_WRITES, option=option)
    before = repo.file.read_bytes()
    assert repo.settings(*SET, "--choice", ident)["cause"]["kind"] == "refused" and repo.file.read_bytes() == before
    if option == "消す":
        assert repo.settings(*UNSET, "--choice", ident)["status"] == "ok"


def test_only_a_human_can_record_the_choice(repo: Repo) -> None:
    repo.by_ai()
    asked = repo.open("project.phase", *PHASE_WRITES)
    ident = asked["items"][0]["id"]
    assert f"ndf ask answer {ident}" in asked["summary"]
    assert any("early" in row for row in asked["items"][0]["findings"])
    assert repo.ask("answer", ident, "--option", "変える")["cause"]["kind"] == "refused"
    assert repo.ask("show", ident)["items"][0]["state"] == "waiting"
    assert repo.settings(*SET, "--choice", ident)["cause"]["kind"] == "refused"
    repo.by_human()
    answered = repo.ask("answer", ident, "--option", "変える")["items"][0]
    assert (answered["state"], answered["answer"]["option"]) == ("answered", "変える")


def test_the_terminal_conversation_is_told_to_ask_with_ask_user_question(repo: Repo) -> None:
    repo.by_ai()
    asked = repo.open("project.phase", *PHASE_WRITES)
    assert "AskUserQuestion で聞く" in asked["summary"] and "next" not in asked
    given = asked["metrics"]["ask_user_question"]
    assert given["metadata"] == {"source": setting_choice.SOURCE}
    told = {o["label"]: o["description"] for o in given["questions"][0]["options"]}
    assert "project.phase に early を書く" in told["変える（推奨）"] and "project.phase を消す" in told["消す"]


@pytest.mark.parametrize(
    "env", [{"CODEX_THREAD_ID": "1"}, {"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, {"CLAUDECODE": "1", "NDF_ASK_SCREEN": "1"}]
)
def test_a_conversation_without_ask_user_question_waits_for_the_human_terminal(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    asked = repo.open("project.phase", *PHASE_WRITES)
    assert "ask_user_question" not in asked["metrics"] and "conversation" not in asked["items"][0]
    assert asked["next"]["argv"][-2:] == ["wait", asked["items"][0]["id"]]


def test_a_choice_made_in_another_repository_is_refused(repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = tmp_path / "other"
    other.mkdir()
    (other / "a.py").write_text("one\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=other, check=True)
    monkeypatch.chdir(other)
    ident = repo.chosen("project.phase", *PHASE_WRITES)
    monkeypatch.chdir(repo.top)
    assert repo.settings(*SET, "--choice", ident)["cause"]["kind"] == "refused"
    assert repo.project()["phase"] == "production"


def test_a_human_terminal_writes_without_a_choice(repo: Repo) -> None:
    assert repo.settings(*SET)["status"] == "ok" and repo.project()["phase"] == "early"
    assert repo.settings(*UNSET)["status"] == "ok" and "phase" not in repo.project()
    assert repo.strategy("init", "--kind", "docs")["status"] == "ok" and repo.project()["branch_strategy"] == DOCS
    digest = repo.strategy("remove")["digest"]
    assert repo.strategy("remove", "--digest", digest)["status"] == "ok" and "branch_strategy" not in repo.project()


def test_the_refusal_tells_how_to_ask_and_names_the_skill_for_every_reason(repo: Repo) -> None:
    """人が選んだ記録が無い・値が違う・使用済みのどれで断っても、質問の出し方と使う設定の Skill が届く（#7655）。"""
    wrong = repo.chosen("project.phase", *PHASE_WRITES, option="消す")
    spent = repo.chosen("project.phase", *PHASE_WRITES)
    assert repo.settings(*SET, "--choice", spent)["status"] == "ok"
    another = repo.chosen("project.branch_strategy", {"option": "変える", "digest": "0" * 64})
    phase = [repo.settings(*SET, *choice)["cause"]["detail"] for choice in ((), ("--choice", wrong), ("--choice", spent))]
    strategy = [repo.strategy("init", "--kind", "docs", *c)["failed"][0]["reason"] for c in ((), ("--choice", another))]
    skills = [*((text, "ndf-setup") for text in phase), *((text, "release-settings") for text in strategy)]
    for text, skill in skills:
        assert all(part in text for part in ("ndf ask open", setting_choice.SOURCE, "ndf ask answer", "--choice", f"Skill {skill}"))
    assert [("無い" in t, "違う" in t, "もう使った" in t) for t in phase] == [
        (True, False, False),
        (False, True, False),
        (False, False, True),
    ]


@pytest.mark.parametrize(
    ("changed", "name"),
    [
        ({"source": "ndf-ask:cost"}, "setting"),
        ({"setting": {"key": "project.phase", "writes": [{"option": "無い", "value": "early"}]}}, "setting/writes"),
        ({"setting": {"key": "project.phase", "writes": [{"option": "変える", "value": "beta"}]}}, "setting/writes"),
        ({"setting": {"key": "project.branch_strategy", "writes": [{"option": "変える", "value": "early"}]}}, "setting/writes"),
    ],
)
def test_a_question_whose_values_cannot_be_checked_is_not_asked(repo: Repo, changed: dict[str, Any], name: str) -> None:
    got = repo.open("project.phase", *PHASE_WRITES, **changed)
    assert got["status"] == "stopped" and name in [row["name"] for row in got["items"]]


def test_a_setting_question_cannot_be_revised(repo: Repo) -> None:
    ident = repo.open("project.phase", *PHASE_WRITES)["items"][0]["id"]
    path = repo.top.parent / "r.json"
    path.write_text(json.dumps({"problem": "別のこと"}, ensure_ascii=False), encoding="utf-8")
    assert repo.ask("revise", ident, "--reason", "直す", "--language", "ja", "--file", str(path))["cause"]["kind"] == "precondition"


def test_an_ai_cannot_migrate_old_keys_inside_the_strategy(repo: Repo) -> None:
    repo.file.write_text(json.dumps({"version": 1, "branch_strategy": {**DOCS, "reviews": {}}}), encoding="utf-8")
    before = repo.file.read_bytes()
    repo.by_ai()
    apply = ("migrate", "--root", str(repo.top), "--apply", repo.settings("migrate", "--root", str(repo.top))["metrics"]["digest"])
    assert repo.settings(*apply)["cause"]["kind"] == "refused" and repo.file.read_bytes() == before
    repo.by_human()
    assert repo.settings(*apply)["status"] == "ok" and "reviews" not in repo.project()["branch_strategy"]


def test_a_refused_claim_tells_the_first_reason_and_only_spending_uses_the_choice(repo: Repo) -> None:
    # 現状固定（#7811）: 構造を直す前の出力をそのまま期待値にした
    ai, early = {"CLAUDECODE": "1"}, {"value": "early"}

    def claim(ident: str | None, key: str = "project.phase", wanted: dict[str, Any] = early) -> setting_choice.Claim | None:
        return setting_choice.claim_choice(repo.top, key, wanted, ident, ai)

    def refused(why: str, *given: Any) -> None:
        with pytest.raises(setting_choice.Refused) as found:
            claim(*given)
        assert f"だけを書く。{why}。設定は変えていない" in str(found.value)

    assert claim(None, "project.name") is None and setting_choice.claim_choice(repo.top, "project.phase", early, None, {}) is None
    refused("人が選んだ記録（--choice <質問の ID>）が無い", None)
    unsettled = "を選ぶ質問か、書ける値を載せた設計の承認の質問が 1 つに決まらない"
    refused(f"このリポジトリの project.phase {unsettled}: 0000", "0000")
    repo.by_ai()
    waiting = repo.open("project.phase", *PHASE_WRITES)["items"][0]["id"]
    refused(f"このリポジトリの project.branch_strategy {unsettled}: {waiting}", waiting, "project.branch_strategy", {"digest": "0" * 64})
    refused(f"質問 {waiting} に、人がまだ回答していないか、取り下げた", waiting)
    repo.by_human()
    repo.ask("answer", waiting, "--option", "変える")
    refused(f"質問 {waiting} で人が選んだ値（変える）と違う", waiting, "project.phase", {"unset": True})
    first, second = claim(waiting), claim(waiting)
    assert first is not None and second is not None
    first.spend()
    with pytest.raises(setting_choice.Refused, match="の選択は、もう使った"):  # 照らした後に、ほかの書き込みが先に使った
        second.spend()
    refused(f"質問 {waiting} の選択は、もう使った", waiting)
