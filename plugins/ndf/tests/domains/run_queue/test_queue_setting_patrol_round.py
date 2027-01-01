"""設定の見回りの 1 回の調べ（`setting_patrol_round`。#7953）: 質問と Issue を選んで出し、回答を写し、まだ決めていない数を返す。

AI と GitHub は偽にし、質問・回答・設定の書き込みは本物の部品で流す。
"""

from __future__ import annotations

import json
import re
import shlex
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from git_sandbox import isolate_git, sh
from ndf.contracts import limits
from ndf.core import setting_questions, settings, upgrades
from ndf.core.setting_decisions import UNDECIDED, record_home
from ndf.domains.ask import cli as ask_cli
from ndf.domains.project import cli as project_cli
from ndf.domains.project import strategy_measure
from ndf.domains.queue import setting_patrol_round as rounds
from ndf.domains.queue import setting_patrol_world
from ndf.domains.records import jsonl
from ndf.domains.run import ai
from ndf.domains.run.spend import Spend
from ndf.domains.settings import cli as settings_cli
from ndf.domains.settings import findings
from ndf.domains.settings.decisions import Survey
from phase_world import World

PHASE, TEST, STRATEGY, ACCOUNT = "project.phase", "project.test", "project.branch_strategy", "project.accountability"
ISSUE_KEYS = limits.value("queue.setting-issue", "count")
RECORD = ".ndf/upgrades.json"
# 偽の AI が書く値の案
DRAFTS: dict[str, Any] = {
    "pace.boundary_paths": ["auth/**"],
    "run.review_paths": ["auth/**"],
    ACCOUNT: [{"paths": ["auth/**"], "control": "見本の統制", "owner": "見本の部門"}],
}


class Patrol:
    """見本のリポジトリと、調べを 1 日ずつ進める手。`calls` は AI を呼んだ回数、`got` は最後の調べの結果。"""

    def __init__(self, base: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
        self.world, self.capsys, self.env = World(base), capsys, monkeypatch
        self.calls, self.failing = 0, False
        self.day = datetime.now(timezone.utc)
        self.got: dict[str, Any] = {"rows": [], "sent": {}}
        self.issue: Optional[dict[str, Any]] = None

    def ai(self, _system: str, prompt: str, _seconds: float, schema: str) -> tuple[dict[str, Any], Spend, None]:
        self.calls += 1
        if self.failing:
            raise ai.Failed("接続できない")
        if schema.endswith("setting_values.schema.json"):
            keys = re.findall(r"^#### ([\w.-]+)$", prompt, re.M)
            return {"values": [{"key": key, "value": None, "reason": "既定で足りる"} for key in keys]}, Spend(), None
        rows = []
        for part in re.split(r"^### ", prompt, flags=re.M)[1:]:
            if "選択肢の ID" in part:
                option = re.findall(r"^  - (\w+): ", part, re.M)[0]
                wanted = re.findall(r"^  - (\w+) の ([\w.-]+):", part, re.M)
                # 説明責任のある所の案は、始めの質問では作れず、聞き直す質問で作る
                drafts = [
                    {"option": one, "key": key, "value": json.dumps(DRAFTS[key], ensure_ascii=False)}
                    for one, key in wanted
                    if key in DRAFTS and (key != ACCOUNT or one == "drafted")
                ]
                rows.append({"id": part.partition(":")[0], "option": option, "reason": "見本に合う", "drafts": drafts})
        return {"questions": rows}, Spend(), None

    def round(self, others: bool = False, sub: bool = False) -> dict[str, Any]:
        """次の日の調べ。`sub` なら、サブリポジトリとして計画に入っている。"""
        self.day += timedelta(days=1)
        at, rows, sent = self.day.isoformat(timespec="seconds"), self.got["rows"], self.got["sent"]
        told = rounds.Told(at, True, self.issue, others, rounds.count_rows(rows), rounds.notices_of(sent), sub)
        made = rounds.run_round(self.world.top, self.world.top, self.world.base / "record", told, self.world.hub, "o/r")
        self.got = json.loads(json.dumps(made))
        if self.got["issue"] is not None:
            self.issue = {**self.got["issue"], "number": 7, "open": True}
        return self.got

    def asked(self) -> list[str]:
        return [one["question"] for one in self.got["asks"]]

    def undecided(self) -> tuple[int, int]:
        """まだ決めていない数（リポジトリ・PC と個人）。"""
        counts = self.got["rows"][-1]["counts"]
        return counts["repo"][UNDECIDED], counts["personal"][UNDECIDED]

    def run(self, main: Any, *argv: str) -> dict[str, Any]:
        """NDF のコマンドを打ち、うまくいった結果を返す。"""
        self.capsys.readouterr()
        main(list(argv))
        got = json.loads(self.capsys.readouterr().out.strip().splitlines()[-1])
        assert got["status"] in ("ok", "gate"), (argv, got["summary"])
        return got

    def question(self, name: str) -> dict[str, Any]:
        """回答を待つ質問 `name`。"""
        ident = next(one["id"] for one in self.got["asks"] if one["question"] == name)
        (found,) = self.run(ask_cli.main, "show", ident)["items"]
        return found

    def answer(self, name: str, label: Optional[str] = None, note: Optional[str] = None) -> None:
        """人が質問 `name` に回答する。選択肢を渡さなければ、始めのもの。"""
        question = self.question(name)
        more = [] if note is None else ["--note", note]
        self.run(ask_cli.main, "answer", question["id"], "--option", label or question["options"][0]["label"], *more)

    def decide(self, *keys: str, facts: Optional[dict[str, Any]] = None) -> None:
        """`keys` を、見た事実 `facts` を前提に、今の値のままと決めて記録する。"""
        path = self.world.base / "decisions.json"
        path.write_text(
            json.dumps({"decisions": [{"key": key, "reason": "既定で足りる", "premises": [], "facts": facts or {}} for key in keys]}),
            encoding="utf-8",
        )
        self.run(settings_cli.main, "decide", "--file", str(path))

    def decide_all_but(self, *left: str) -> None:
        """`left` のほかの、すべての設定と対応の項目を、前の日に決めてある状態にする。

        決定の記録は秒までなので、今の時刻で決めると、同じ秒に届いた回答より後の決定とみなされる。"""
        survey = Survey(self.world.top)
        states = [*survey.judged_in(True), *survey.judged_in(False)]
        before = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
        with self.env.context() as env:
            env.setattr(jsonl, "now", lambda: before)
            self.decide(*(one.key for one in states if one.state == UNDECIDED and one.key not in left))
            for item in upgrades.open_items(upgrades.folder_repo(self.world.top)):
                if item.id not in left:
                    self.run(settings_cli.main, "upgrades", "--decline", item.id, "--reason", "使わない")
        self.world.commit(message="決める")
        self.world.push()

    def release(self) -> None:
        """リリースの跡を付け、初期開発の段階と食い違わせる。"""
        self.world.hub.answers["repos/o/r/releases"] = [{"published_at": "2026-12-20T00:00:00Z"}]

    def work_issue(self) -> None:
        """設定の Issue の作業: AI の会話の中で、worktree に値と決定を書いてマージし、Issue を閉じる。"""
        assert self.issue is not None
        place, branch, top = self.world.base / f"wt-{self.day:%d%m}", f"b-{self.day:%d%m}", self.world.top
        sh(top, "worktree", "add", "-q", "-b", branch, str(place))
        self.env.chdir(place)
        self.env.setenv("CLAUDECODE", "1")
        human, rest = self.issue["body"].split("## AI が決める設定")
        strategy = re.search(r"write --result <.*?> (--digest \w+ --choice \w+)`.*?```json\n(.*?)\n  ```", human, re.S)
        if strategy is not None:
            path = self.world.base / "strategy.json"
            path.write_text(strategy[2], encoding="utf-8")
            assert project_cli.main(["branch-strategy", "write", "--result", str(path), *strategy[1].split()]) == 0
        for command in re.findall(r"`ndf settings ((?:decide|set|unset) [\w.-]+ [^`<]*--choice \w+)`", human):
            self.run(settings_cli.main, *shlex.split(command))
        if keys := re.findall(r"^- `([\w.-]+)`: 今の値", rest, re.M):
            self.decide(*keys)
        for item in self.issue["items"]:
            self.run(settings_cli.main, "upgrades", "--decline", item, "--reason", "使わない")
        self.env.delenv("CLAUDECODE")
        sh(place, "add", "-A")
        sh(place, "commit", "-q", "--allow-empty", "-m", "設定を決める")
        self.env.chdir(top)
        sh(top, "merge", "-q", "--ff-only", branch)
        self.world.push()
        self.issue["open"] = False


def _without_history(path: str) -> tuple[Any, str]:
    """PR・タグ・リリースの履歴が無いリポジトリの、ブランチ戦略を測る GitHub の応答。"""
    if path == "repos/{owner}/{repo}":
        return {"default_branch": "main"}, ""
    return ([], "") if re.search(r"/(pulls|tags|releases)\?|/rulesets$", path) else (None, "missing")


@pytest.fixture
def patrol(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Patrol:
    isolate_git(tmp_path, monkeypatch)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    for name in ("CLAUDECODE", "CODEX_THREAD_ID", "NDF_ASK_SCREEN", "NDF_IN_CONTAINER", "NDF_AI_CHILD", "NDF_FACTORY_RUN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    made = Patrol(tmp_path, capsys, monkeypatch)
    monkeypatch.setattr(ai, "call_without_tools", made.ai)
    read = findings.read_repo_facts
    monkeypatch.setattr(findings, "read_repo_facts", lambda seen, deadline, *_: read(seen, deadline, made.world.hub, "o/r"))
    monkeypatch.setattr(strategy_measure, "default_api", lambda *_args: _without_history)
    made.world.commit("README.md", "auth/login.py", text="作り物の見本\n")
    made.world.push()
    monkeypatch.chdir(made.world.top)
    return made


# --- サブリポジトリ（#8019） ---


class Ops(setting_patrol_world.SettingPatrolOps):
    """計画の外の口のうち、覚え書きの保存先だけを見本に向けたもの。"""

    def __init__(self, patrol: Patrol) -> None:
        self.folder = patrol.world.base / "record"

    def _run_folder(self, _main: str) -> Path:
        return self.folder


def _withdraw(patrol: Patrol) -> list[str]:
    return Ops(patrol).settings_withdraw(str(patrol.world.top), [one["id"] for one in patrol.got["asks"]], "サブリポジトリ")


def test_サブリポジトリでは_決めていないキーが多くても_質問も_Issue_も_減らない知らせも出さない(patrol: Patrol) -> None:
    for _ in range(3):
        got = patrol.round(sub=True)
        assert (got["asks"], got["issue"], got["notices"], got["sent"], got["found"]) == ([], None, {}, {}, [])
    assert patrol.calls == 0 and patrol.undecided()[0] > ISSUE_KEYS


def test_サブリポジトリで取り下げた後も_メインリポジトリとする計画では質問が出る(patrol: Patrol) -> None:
    first = patrol.round()["asks"]
    assert _withdraw(patrol) == [first[0]["id"]]
    assert patrol.round(sub=True)["asks"] == []
    assert patrol.round()["asks"] != first and patrol.asked() == ["setup"]


def test_回答済みの質問は取り下げず_行うの回答があればサブリポジトリでも見回りを行う(patrol: Patrol) -> None:
    patrol.round()
    patrol.answer("setup", "行う")
    assert _withdraw(patrol) == []
    got = patrol.round(sub=True)
    assert got["setup"] == "yes" and got["found"] is None and got["issue"] is not None
    assert {"phase", "delivery", "protected"} <= set(patrol.asked())


def test_サブリポジトリで見つけた食い違いと値の誤りと古いキーは_質問にせず計画へ返す(patrol: Patrol) -> None:
    patrol.world.commit(".ndf/project.json", text=json.dumps({"version": 1, "phase": "initial", "nobody_knows": 1}))
    patrol.world.commit(".ndf/settings.json", text=json.dumps({"version": 1, "queue": {"debt_days": "三日"}}))
    patrol.world.push()
    patrol.release()
    got = patrol.round(sub=True)
    told = "\n".join(f"{one['what']} {one['where']}" for one in got["found"])
    assert all(name in told for name in (PHASE, "project.nobody_knows", "queue.debt_days")) and "まだ決めていない" not in told
    assert (got["asks"], got["issue"]) == ([], None)


# --- 題 ---


def test_どの質問の題にも_リポジトリの名前が入る(patrol: Patrol) -> None:
    def titles() -> list[str]:
        return [patrol.question(name)["question"] for name in patrol.asked()]

    patrol.round()
    seen = titles()
    patrol.answer("setup", "行う")
    patrol.round()
    seen += titles()
    assert len(seen) > 3 and all(one.startswith("o/r: ") for one in seen)


# --- 「NDF の設定を行うか」 ---


def test_決めていないキーが_40_個を超えると_行うかだけを_1_回聞く(patrol: Patrol) -> None:
    first = patrol.round()
    assert patrol.asked() == ["setup"] and first["issue"] is None
    assert patrol.round()["asks"] == first["asks"] and patrol.got["issue"] is None
    assert patrol.calls == 0 and patrol.undecided()[0] > ISSUE_KEYS


def test_行うと回答すると_質問をまとめて出し_Issue_は上限までの_1_件だけ作る(patrol: Patrol) -> None:
    patrol.round()
    patrol.answer("setup", "行う")
    before = patrol.round()["asks"]
    assert {"phase", "delivery", "protected"} <= set(patrol.asked()) and len(before) <= limits.value("queue.setting-bundle", "count")
    assert patrol.issue is not None and 0 < len(patrol.issue["keys"]) <= ISSUE_KEYS
    assert patrol.calls == 1 and patrol.got["left"] == []
    assert patrol.round()["asks"] == before and patrol.got["issue"] is None and patrol.calls == 1  # 開いている間は重ねない
    assert json.loads(sh(patrol.world.top, "show", f"origin/main:{RECORD}"))["setup"]["choice"] == "yes"


def test_行わないと回答すると_残る対応の項目があっても質問も_Issue_も出さず_理由と数を残す(patrol: Patrol) -> None:
    assert upgrades.open_items(upgrades.folder_repo(patrol.world.top))
    patrol.round()
    patrol.answer("setup", "行わない", "試作なので後にする")
    for _ in range(2):
        got = patrol.round()
        assert (got["asks"], got["issue"], patrol.calls) == ([], None, 0)
    assert (got["setup"], got["setup_reason"]) == ("no", "試作なので後にする") and patrol.undecided()[0] > ISSUE_KEYS
    assert got["notices"]["repo"]["left"] == patrol.undecided()[0]


def test_行わないの後は_食い違いだけを質問で知らせ_行うと言えば始める(patrol: Patrol) -> None:
    patrol.round()
    patrol.answer("setup", "行わない")
    patrol.round()
    patrol.world.commit(".ndf/project.json", text=json.dumps({"version": 1, "phase": "initial"}))
    patrol.world.push()
    patrol.release()
    patrol.round()
    assert patrol.asked() == ["phase"] and patrol.got["issue"] is None
    patrol.answer("phase", "今のままにする")
    assert patrol.round()["asks"] == [] and patrol.got["issue"] is None
    patrol.run(settings_cli.main, "setup", "yes")
    patrol.round()
    assert len(patrol.asked()) > 3 and "setup" not in patrol.asked()


def test_使われていない古い設定は_行わないの後も_直してよいかを質問で_1_回だけ知らせる(patrol: Patrol) -> None:
    patrol.round()
    patrol.answer("setup", "行わない")
    gone = next(one.definition.key for one in settings.gone_keys().values() if settings.PC in one.definition.rules.scopes)
    data: Any = 1
    for name in reversed(gone.split(".")):
        data = {name: data}
    path = settings.scope_dir({"XDG_CONFIG_HOME": str(patrol.world.base / "config")}) / "pc.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, **data}), encoding="utf-8")
    first = patrol.round()["asks"]
    assert patrol.asked() == ["repair"] and gone in first[0]["text"]
    assert patrol.round()["asks"] == first
    patrol.answer("repair")
    got = patrol.round()
    assert (got["asks"], got["issue"]) == ([], None)  # 外したキーが残る間は ndf run を始められないので、Issue にしない
    assert [one["key"] for one in got["left"]] == [gone] and "ndf settings migrate" in got["left"][0]["detail"]


# --- 段階（#7714）との分担 ---


def test_段階の食い違いは_7714_の質問で_1_回だけ聞き_値は書かずに_Issue_へ載せる(patrol: Patrol) -> None:
    patrol.world.commit(".ndf/project.json", text=json.dumps({"version": 1, "phase": "initial"}))
    patrol.decide_all_but()
    assert patrol.round()["asks"] == []
    patrol.release()
    first = patrol.round()["asks"]
    assert patrol.asked() == ["phase"] and patrol.round()["asks"] == first
    patrol.answer("phase", next(one["label"] for one in patrol.question("phase")["options"] if "early" in one["label"]))
    patrol.round()
    written = json.loads((patrol.world.top / ".ndf/project.json").read_text(encoding="utf-8"))
    assert written["phase"] == "initial" and patrol.issue is not None and patrol.issue["keys"] == [PHASE]
    patrol.work_issue()
    got = patrol.round()
    assert (got["asks"], got["issue"], got["left"]) == ([], None, [])
    row = json.loads((patrol.world.top / RECORD).read_text(encoding="utf-8"))["decisions"][PHASE]
    assert row["value"] == "early" and row["by"]["kind"] == "human"


def test_段階を今のままにすると回答すると_見た事実が前提に残り_変わったときだけまた聞く(patrol: Patrol) -> None:
    patrol.world.commit(".ndf/project.json", text=json.dumps({"version": 1, "phase": "initial"}))
    patrol.decide_all_but()
    patrol.round()
    patrol.release()
    patrol.round()
    patrol.answer("phase", next(one["label"] for one in patrol.question("phase")["options"] if "initial" in one["label"]))
    patrol.round()
    patrol.work_issue()
    row = json.loads((patrol.world.top / RECORD).read_text(encoding="utf-8"))["decisions"][PHASE]
    assert (row["value"], row["premises"]) == ("initial", {"release": "some"})
    assert (patrol.round()["asks"], patrol.got["issue"]) == ([], None)
    patrol.world.commit("docs/guide.md")  # 前提に残していない事実が変わっても、段階は聞かない
    patrol.world.push()
    assert patrol.round()["asks"] == []
    patrol.world.hub.answers["repos/o/r/deployments"] = [{"created_at": "2026-12-20T00:00:00Z"}]
    patrol.round()
    assert patrol.asked() == ["phase"]


def test_決めた後_見回りが始めて見る前に事実が変わっても_記録の前提と比べて聞く(patrol: Patrol) -> None:
    patrol.world.commit("test_a.py")
    patrol.decide_all_but(TEST)
    patrol.decide(TEST, facts={"tests": ["python"]})
    patrol.world.commit("a_test.go")
    patrol.world.push()
    patrol.round()
    (asked,) = patrol.asked()
    assert asked in setting_questions.owning_questions(TEST, setting_questions.question_table().values())


# --- 量と重なり、失敗 ---


def test_ふだんの回は質問を_1_件だけ出し_残りは次の回に回す(patrol: Patrol) -> None:
    patrol.decide_all_but("ask.mode", "features.safety_check", "runtimes.allowed")
    counts = []
    for _ in range(4):
        patrol.round()
        counts.append(len(patrol.asked()))
    assert counts == [1, 2, 3, 3] and len(set(patrol.asked())) == 3


def test_ほかの設定の_Issue_が開いている間は_新しい_Issue_を作らない(patrol: Patrol) -> None:
    patrol.decide_all_but("queue.debt_days")
    assert patrol.round(others=True)["issue"] is None
    assert patrol.round()["issue"]["keys"] == ["queue.debt_days"]


def test_残る対応の項目は_設定の_Issue_に載せ_記録せずに閉じたら作り直さない(patrol: Patrol) -> None:
    patrol.decide_all_but("mvv")
    assert patrol.round()["issue"]["items"] == ["mvv"]
    assert patrol.issue is not None and "- `mvv`" in patrol.issue["body"]
    patrol.issue["open"] = False
    assert patrol.round()["issue"] is None


def test_下書きの_AI_を呼べなければ理由を返し_次の回に聞き直す(patrol: Patrol) -> None:
    patrol.decide_all_but("ask.mode")
    patrol.failing = True
    got = patrol.round()
    assert got["asks"] == [] and "接続できない" in got["troubles"][0]
    patrol.failing = False
    assert len(patrol.round()["asks"]) == 1 and patrol.got["troubles"] == []


def test_変わりの無い回は_AI_を呼ばない(patrol: Patrol) -> None:
    patrol.decide_all_but()
    for _ in range(2):
        got = patrol.round()
        assert (got["asks"], got["issue"], got["notices"], patrol.undecided()) == ([], None, {}, (0, 0))
    assert patrol.calls == 0


def test_調べられなければ_理由を結果で返す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    got = rounds.main(tmp_path)
    assert got["status"] == "stopped" and got["summary"]


# --- 最後まで ---


def test_何も決めていないリポジトリで_回答と_Issue_の作業を続けると_決めていないキーが_0_になる(patrol: Patrol) -> None:
    personal = {key for key, one in settings.definitions().items() if record_home(one) != settings.REPO}
    answered: list[str] = []
    patrol.round()
    for _ in range(10):
        for name in patrol.asked():
            answered.append(name)
            patrol.answer(name)
        if patrol.issue is not None and patrol.issue["open"]:
            assert personal.isdisjoint(patrol.issue["keys"])
            patrol.work_issue()
        patrol.round()
        if patrol.undecided() == (0, 0):
            break
    assert patrol.undecided() == (0, 0) and len(answered) == len(set(answered))
    # 足りない点は 1 回だけ聞き直し、PC と個人の質問は、リポジトリの質問の回答がそろってから出す
    assert answered[0] == "setup" and answered[-3:] == ["gaps", "user", "workload"]
    record = json.loads((patrol.world.top / RECORD).read_text(encoding="utf-8"))["decisions"]
    assert personal.isdisjoint(record) and (record[ACCOUNT]["by"]["kind"], record[ACCOUNT]["value"]) == ("human", DRAFTS[ACCOUNT])
    assert record[STRATEGY]["by"]["kind"] == "human" and record["queue.debt_days"]["reason"] == "既定で足りる"
