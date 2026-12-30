"""人が承認した設計書の「移す先の設定」を、設定の選択の記録として受ける（#7711）。git は一時のリポジトリ、GitHub は偽物。"""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest
from ask_forms import serve_github
from ndf.core import design_settings, places
from ndf.core import settings as core
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import files, forwarding, store
from ndf.domains.project import cli as project_cli
from ndf.domains.project import strategy_write as bw
from ndf.domains.queue import decisions
from ndf.domains.settings import cli as settings_cli
from ndf.domains.settings import write

SOURCE, TOOL, OTHER = "example/source", "example/tool", "example/other"
PATH = "issues/12/design.md"
HEAD = "a" * 40
ISSUE = f"https://github.com/{SOURCE}/issues/12"
STRATEGY = bw.init_values("docs", {"production": "main"}, bw.load_presets())[0]
AI = "CLAUDECODE"
PHASE_ROW = f'| `{TOOL}` | `project.phase` | — | `"early"` |'


def leaves(value: Any, at: str = "") -> list[tuple[str, Any]]:
    """ブランチ戦略の値を、表の行（位置・値）に開く。"""
    if isinstance(value, dict) and value:
        return [row for k, v in value.items() for row in leaves(v, f"{at}/{k}")]
    return [(at, value)]


def strategy_rows(repository: str = TOOL) -> list[str]:
    return [f"| `{repository}` | `project.branch_strategy` | `{at}` | `{json.dumps(v)}` |" for at, v in leaves(STRATEGY)]


def document(*rows: str) -> str:
    return "\n".join(
        ["# 設計", "", "## 移す先の設定", "", "| リポジトリ | キー | 項目 | 値 |", "| --- | --- | --- | --- |", *rows, "", "## 次", ""]
    )


DOCUMENT = document(PHASE_ROW, *strategy_rows(), f'| `{OTHER}` | `project.phase` | — | `"initial"` |')


def pull(number: int, **changed: Any) -> dict[str, Any]:
    return {
        "number": number, "state": "closed", "merged": True, "title": "範囲の設計", "body": "", "mergeable": None, "mergeable_state": "clean",
        "head": {"sha": HEAD, "ref": "design", "repo": {"full_name": SOURCE}}, "base": {"ref": "main", "repo": {"full_name": SOURCE}},
        "user": {"login": "dev"}, "author_association": "OWNER", "merge_commit_sha": "b" * 40, **changed,
    }  # fmt: skip


class Desk:
    """移す元で設計の承認を受け、移す先の worktree で設定を書く。"""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self._base, self._patch, self._capsys = base, monkeypatch, capsys
        monkeypatch.setenv("NDF_STATE_HOME", str(base / "state"))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(base / "config"))
        monkeypatch.setenv(AI, "1")
        monkeypatch.setattr(core, "CONTAINER_MARKERS", ())
        self.source = self.repository(SOURCE)
        self.tool = self.repository(TOOL)
        self.serve()

    def repository(self, name: Optional[str]) -> Path:
        """`origin` が `name` のリポジトリの worktree（守りの設定はここで書く）。None なら `origin` が無い。"""
        main = self._base / (name or "no/origin").replace("/", "-")
        (main / ".ndf").mkdir(parents=True)
        (main / ".ndf/project.json").write_text(json.dumps({"version": 1}), encoding="utf-8")
        ident = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        steps = [("init", "-q", "-b", "main"), ("add", "."), (*ident, "commit", "-qm", "c")]
        steps += [] if name is None else [("remote", "add", "origin", f"https://github.com/{name}.git")]
        top = main.with_name(f"{main.name}-tree")
        for step in (*steps, ("worktree", "add", "-q", "-b", "w", str(top))):
            subprocess.run(["git", *step], cwd=main, check=True, capture_output=True)
        return top

    def serve(self, text: Optional[str] = DOCUMENT, ref: str = "main", **changed: Any) -> None:
        """GitHub の今の設計の PR と設計書。`text` が None なら設計書が無い。"""
        answers: dict[str, Any] = {f"/repos/{SOURCE}/pulls/{n}": pull(n, **changed) for n in (5, 6)}
        if text is not None:
            body = {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}
            answers[f"/repos/{SOURCE}/contents/{PATH}@{ref}"] = body
        serve_github(self._patch, answers)

    def asked(self, text: str = DOCUMENT, number: int = 5) -> str:
        """設計の PR `number` の承認の質問を出した ID。"""
        found = design_settings.read_settings({PATH: text}, SOURCE)
        kept = {} if found is None else {design_settings.SETTINGS: found}
        design = decisions.Design(f"https://github.com/{SOURCE}/pull/{number}", "範囲の設計", "", HEAD, (PATH,), kept)
        main = str(places.main_dir(self.source))
        row = f"decide: 設計の承認: {design.url}"
        return decisions.keep_decision(
            main, decisions.decision_question(main, 12, ISSUE, row, decisions.Facts("移す", "", None, design)), ""
        )

    def answer(self, ident: str, option: str = decisions.APPROVE, by_ai: bool = False) -> dict[str, Any]:
        self._patch.setenv(AI, "1") if by_ai else self._patch.delenv(AI, raising=False)
        got = self._run(self.source, ask_cli.main, "answer", ident, "--option", option, "--by", "大浜")
        self._patch.setenv(AI, "1")
        return got

    def approved(self, **asked: Any) -> str:
        ident = self.asked(**asked)
        assert self.answer(ident)["status"] == "ok"
        return ident

    def phase(self, ident: str, value: str = "early", at: Optional[Path] = None) -> dict[str, Any]:
        return self._run(at or self.tool, settings_cli.main, "set", "project.phase", value, "--scope", "repo", "--choice", ident)

    def unset(self, ident: str) -> dict[str, Any]:
        return self._run(self.tool, settings_cli.main, "unset", "project.phase", "--scope", "repo", "--choice", ident)

    def strategy(self, ident: str, section: dict[str, Any] = STRATEGY) -> dict[str, Any]:
        path = self._base / "values.json"
        path.write_text(json.dumps({"values": section}), encoding="utf-8")
        argv = ("branch-strategy", "write", "--result", str(path))
        digest = self._run(self.tool, project_cli.main, *argv)["digest"]
        return self._run(self.tool, project_cli.main, *argv, "--digest", digest, "--choice", ident)

    def _run(self, at: Path, main: Any, *argv: str) -> dict[str, Any]:
        self._patch.chdir(at)
        main(list(argv))
        return dict(json.loads(self._capsys.readouterr().out.strip().splitlines()[-1]))

    def project(self, at: Optional[Path] = None) -> dict[str, Any]:
        return dict(json.loads(((at or self.tool) / ".ndf/project.json").read_text(encoding="utf-8")))

    def changes(self) -> list[dict[str, Any]]:
        path = places.file_path("settings-changes", self.tool)
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def folder(self) -> Path:
        return places.resolve("ndf-ask", self.source)

    def refuses(self, got: dict[str, Any], before: Optional[dict[str, Any]] = None) -> bool:
        """断り、設定を変えず、質問の出し方を案内したか。"""
        why = got["cause"]["detail"] if "cause" in got else got["failed"][0]["reason"]
        return got["status"] == "stopped" and self.project() == (before or {"version": 1}) and "ndf ask open" in why


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Desk:
    return Desk(tmp_path, monkeypatch, capsys)


def test_an_approved_design_lets_an_ai_write_both_settings_without_a_question(desk: Desk) -> None:
    ident = desk.approved()
    assert desk.phase(ident)["status"] == "ok"
    assert desk.strategy(ident)["status"] == "ok"
    assert desk.project() == {"version": 1, "phase": "early", "branch_strategy": STRATEGY}


def test_the_change_record_tells_which_approval_was_used(desk: Desk) -> None:
    ident = desk.approved()
    desk.phase(ident)
    desk.strategy(ident)
    at = store.present_question(desk.folder(), ident)["answer"]["at"]
    used = {
        "question": ident, "issue": 12, "pull": f"https://github.com/{SOURCE}/pull/5", "commit": HEAD, "path": PATH, "by": "大浜", "at": at,
    }  # fmt: skip
    assert [(c["key"], c["after"], c["approval"]) for c in desk.changes()] == [
        ("project.phase", "early", used),
        ("project.branch_strategy", STRATEGY, used),
    ]


def test_a_human_terminal_leaves_no_approval_in_the_change_record(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(AI, raising=False)
    monkeypatch.chdir(desk.tool)
    settings_cli.main(["set", "project.phase", "early", "--scope", "repo"])
    assert ["approval" in c for c in desk.changes()] == [False]


def test_other_values_are_refused_and_leave_the_approval_usable(desk: Desk) -> None:
    ident = desk.approved()
    assert desk.refuses(desk.phase(ident, "production"))
    assert desk.refuses(desk.unset(ident))
    assert desk.refuses(desk.strategy(ident, {**STRATEGY, "merge": {**STRATEGY["merge"], "actor": "human"}}))
    assert desk.phase(ident)["status"] == "ok"


def test_a_setting_missing_from_the_design_is_refused(desk: Desk) -> None:
    assert desk.refuses(desk.strategy(desk.approved(text=document(PHASE_ROW))))


@pytest.mark.parametrize("record", ["unanswered", "changed", "by_ai", "before_by_ai", "no_chapter"])
def test_a_design_without_a_human_approval_is_refused(desk: Desk, record: str) -> None:
    """設計の PR はどれもマージ済み。マージだけでは承認にならない。"""
    ident = desk.asked("# 設計\n" if record == "no_chapter" else DOCUMENT)
    if record != "unanswered":
        desk.answer(ident, decisions.CHANGE if record == "changed" else decisions.APPROVE, by_ai=record == "by_ai")
    if record == "before_by_ai":  # この欄ができる前の回答
        path = files.question_file(desk.folder(), files.SETTLED, ident)
        kept = json.loads(path.read_text(encoding="utf-8"))
        del kept["answered"][files.BY_AI]
        path.write_text(json.dumps(kept), encoding="utf-8")
    assert desk.refuses(desk.phase(ident))


def test_each_target_repository_is_written_on_its_own(desk: Desk) -> None:
    ident = desk.approved()
    other = desk.repository(OTHER)
    assert desk.phase(ident)["status"] == "ok"
    assert desk.phase(ident, "initial", at=other)["status"] == "ok"
    assert desk.project(other)["phase"] == "initial"


@pytest.mark.parametrize("name", ["example/unlisted", SOURCE, None])
def test_a_repository_the_design_does_not_name_is_refused(desk: Desk, name: Optional[str]) -> None:
    at = desk.source if name == SOURCE else desk.repository(name)
    assert desk.phase(desk.approved(), at=at)["status"] == "stopped" and desk.project(at) == {"version": 1}


@pytest.mark.parametrize(
    "now",
    [
        {"text": DOCUMENT.replace('"early"', '"production"')},
        {"text": DOCUMENT.replace(PHASE_ROW + "\n", "")},
        {"text": "# 設計\n"},
        {"text": None},
        {"merged": False},
        {"ref": HEAD, "merged": False, "state": "open", "text": DOCUMENT.replace('"early"', '"production"')},
    ],
    ids=["value", "row", "chapter", "file", "closed", "open"],
)
def test_a_design_changed_after_the_approval_is_refused(desk: Desk, now: dict[str, Any]) -> None:
    ident = desk.approved()
    desk.serve(**now)
    assert desk.refuses(desk.phase(ident))


def test_an_unreadable_github_is_refused(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    ident = desk.approved()
    serve_github(monkeypatch, {f"/repos/{SOURCE}/pulls/5": 500})
    assert desk.refuses(desk.phase(ident))


@pytest.mark.parametrize("now", [{}, {"ref": HEAD, "merged": False, "state": "open"}], ids=["merged", "open"])
def test_rewording_the_design_keeps_the_approval(desk: Desk, now: dict[str, Any]) -> None:
    ident = desk.approved()
    desk.serve(DOCUMENT.replace("# 設計", "# 範囲の設計"), **now)
    assert desk.phase(ident)["status"] == "ok"


@pytest.mark.parametrize("option", [decisions.CHANGE, decisions.DROP])
def test_a_later_change_request_overturns_the_approval_until_approved_again(desk: Desk, option: str) -> None:
    """直した設計は別の PR で出るので、別の PR の質問への回答でも前の承認を覆す。"""
    first = desk.approved()
    desk.answer(desk.asked(number=6), option)
    assert desk.refuses(desk.phase(first))
    again = desk.approved(text=DOCUMENT + "\n直した\n", number=5)
    assert desk.refuses(desk.phase(first))
    assert desk.phase(again)["status"] == "ok"


def test_a_change_request_sent_to_the_approved_question_overturns_it(desk: Desk) -> None:
    ident = desk.approved()
    assert desk.answer(ident, decisions.CHANGE)["status"] == "stopped"  # 回答は変わらないが、送られたことは残る
    assert desk.refuses(desk.phase(ident))


def test_one_approval_writes_each_setting_once(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    ident = desk.approved()
    assert (desk.phase(ident)["status"], desk.strategy(ident)["status"]) == ("ok", "ok")
    back = {"version": 1, "phase": "production"}
    (desk.tool / ".ndf/project.json").write_text(json.dumps(back), encoding="utf-8")  # 人が後で変えた
    assert desk.refuses(desk.phase(ident), back) and desk.refuses(desk.strategy(ident), back)


def test_writing_the_same_value_does_not_use_up_the_approval(desk: Desk) -> None:
    ident = desk.approved()
    same = {"version": 1, "phase": "early", "branch_strategy": STRATEGY}
    path = desk.tool / ".ndf/project.json"
    path.write_text(json.dumps(same), encoding="utf-8")
    assert (desk.phase(ident)["status"], desk.strategy(ident)["status"], desk.changes()) == ("ok", "ok", [])
    path.write_text(json.dumps({"version": 1}), encoding="utf-8")
    assert (desk.phase(ident)["status"], desk.strategy(ident)["status"]) == ("ok", "ok")


def test_a_strategy_written_without_its_record_is_reported(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    ident = desk.approved()

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("書けない")

    monkeypatch.setattr(write.jsonl, "append_locked", fail)
    got = desk.strategy(ident)
    assert (got["status"], got["failed"][0]["rule"]) == ("stopped", "record")
    assert desk.project()["branch_strategy"] == STRATEGY


def test_the_person_reads_the_values_even_if_the_ai_left_them_out(desk: Desk) -> None:
    ident = desk.asked()
    question = store.present_question(desk.folder(), ident)
    lines = design_settings.told_lines(question["decide"])
    assert len(lines) == 3 and any(TOOL in line and "early" in line for line in lines)
    assert set(lines) <= set(question["findings"])
    held = {**question, "intake": {"state": files.HELD, "issue": 12, "gate": True}}
    path = files.question_file(desk.folder(), files.QUESTION, ident)
    path.write_text(json.dumps(held), encoding="utf-8")
    assert forwarding.send_forward(desk.folder(), held, {**held, "findings": ["AI が書き直した要点"]}, "ja", desk.source)
    assert store.present_question(desk.folder(), ident)["findings"] == ["AI が書き直した要点", *lines]
