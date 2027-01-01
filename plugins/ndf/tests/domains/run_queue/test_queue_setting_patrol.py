"""設定の質問の下書きを AI に書かせ、回答から値・追加の質問・記録する決定を決める処理（#7952）。AI は偽にする。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf import contracts
from ndf.core import settings
from ndf.core.setting_decisions import Now, Value
from ndf.core.worker import Source
from ndf.domains.ask import cli as ask_cli
from ndf.domains.project import setting_questions as sq
from ndf.domains.queue import setting_patrol_answers as patrol
from ndf.domains.queue import setting_patrol_asks as asks
from ndf.domains.run import ai
from ndf.domains.run.spend import Spend
from ndf.domains.settings.decisions import Survey

PATHS, DUTIES = "pace.boundary_paths", "project.accountability"
THRESHOLD, DEBT = "backlog.auto_threshold", "queue.debt_days"
STRATEGY = "project.branch_strategy"
ASSIGNEE, SCOPE, APPROVAL = "queue.assignee", "queue.scope", "features.issue_approval"
OPERATIONS, PRIORITY = "queue.max_operations", "queue.priority"
# 「文書と見張り」に属し、AI が決めるリポジトリのキー
DOCUMENT = next(d.key for d in settings.definitions().values() if d.key.startswith("design."))


def _now(key: str, *value: Any) -> Now:
    """書いてある値 `value`。渡さなければ、書いていないキー。"""
    default = settings.default_of(settings.definition(key))
    return Now(Value(True, value[0]) if value else Value(False, default), "", False)


def _subject(*keys: str, **now: Any) -> asks.Subject:
    return asks.Subject({key: _now(key) for key in keys} | now, {}, ["段階は initial"])


def _row(name: str, option: str, *drafts: tuple[str, str, Any], reason: str = "使われ方に合う") -> dict[str, Any]:
    """AI の下書き 1 件。案は（選択肢・キー・値）。"""
    rows = [{"option": o, "key": k, "value": json.dumps(v, ensure_ascii=False)} for o, k, v in drafts]
    return {"id": name, "option": option, "reason": reason, "drafts": rows}


class FakeAi:
    """決めた回答を順に返す AI。`prompts` に、渡された指示を残す。例外を渡せば、その呼び出しで送出する。"""

    def __init__(self) -> None:
        self.answers: list[Any] = []
        self.prompts: list[str] = []

    def __call__(self, system: str, prompt: str, seconds: float, schema: str) -> tuple[dict[str, Any], Spend, None]:
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        assert contracts.schema_errors(answer, schema) == []
        return answer, Spend(usd=1.0), None

    def drafts(self, *rows: dict[str, Any]) -> None:
        self.answers.append({"questions": list(rows)})

    def values(self, rows: dict[str, tuple[Optional[str], str]]) -> None:
        self.answers.append({"values": [{"key": key, "value": value, "reason": why} for key, (value, why) in rows.items()]})


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeAi:
    made = FakeAi()
    monkeypatch.setattr(ai, "call_without_tools", made)
    return made


def _said(ask: dict[str, Any], option: Optional[str], note: Optional[str] = None) -> dict[str, Any]:
    """人が回答した質問。"""
    return {**ask, "id": "a" * 32, "answer": {"option": option, "note": note, "by": "owner", "at": "2027-01-01T00:00:00+00:00"}}


def _asked(fake: FakeAi, name: str, subject: asks.Subject, row: dict[str, Any]) -> asks.Ask:
    fake.drafts(row)
    return asks.draft_asks({name: subject}, ()).asks[name]


def _changes(ask: dict[str, Any], label: str) -> str:
    return next(o["changes"] for o in ask["options"] if o["label"] == label)


# --- 下書き ---


def test_まとめて出す質問の下書きは_AI_の_1_回の呼び出しで書かせる(fake: FakeAi) -> None:
    fake.drafts(
        _row("autonomy", "standard", reason="作る人だけが使う"),
        _row("protected", "core", ("core", PATHS, ["auth/**"]), ("wide", PATHS, ["auth/**", "deploy/**"])),
    )
    readme = Source("README", "o/r", "", "認証は auth/ にある")
    got = asks.draft_asks({"autonomy": _subject(THRESHOLD), "protected": _subject(PATHS)}, [readme])
    assert len(fake.prompts) == 1 and "認証は auth/ にある" in fake.prompts[0]
    assert got.asks["autonomy"].question["recommendation"] == {"option": "標準", "reason": "作る人だけが使う"}
    assert '["auth/**"]' in _changes(got.asks["protected"].question, "要点だけ守る")
    assert (got.unasked, got.spent.usd) == ({}, 1.0)


def test_出す質問が無ければ_AI_を呼ばない(fake: FakeAi) -> None:
    assert asks.draft_asks({}, ()).asks == {}
    only_keep = asks.draft_asks({"delivery": _subject(STRATEGY)}, ())
    assert only_keep.asks == {} and list(only_keep.unasked) == ["delivery"]
    assert fake.prompts == []


def test_検査に合わない値は_その質問だけを_1_回だけ書き直させる(fake: FakeAi) -> None:
    fake.drafts(
        _row("autonomy", "standard"),
        _row("protected", "core", ("core", PATHS, "auth/**"), ("wide", PATHS, ["deploy/**"])),
    )
    fake.drafts(_row("protected", "core", ("core", PATHS, ["auth/**"])))
    got = asks.draft_asks({"autonomy": _subject(THRESHOLD), "protected": _subject(PATHS)}, ())
    assert len(fake.prompts) == 2 and "### autonomy" not in fake.prompts[1]
    protected = got.asks["protected"].question
    assert '["auth/**"]' in _changes(protected, "要点だけ守る") and '["deploy/**"]' in _changes(protected, "広く守る")
    assert "autonomy" in got.asks and got.spent.usd == 2.0


def test_書き直しても検査に合わない値は見せず_案の無いキーとして扱う(fake: FakeAi) -> None:
    for _ in range(2):
        fake.drafts(_row("protected", "core", ("core", PATHS, "auth/**")))
    got = asks.draft_asks({"protected": _subject(PATHS)}, ())
    text = _changes(got.asks["protected"].question, "要点だけ守る")
    assert len(fake.prompts) == 2
    assert "auth/**" not in text and f"{PATHS}（値の案が無い）" in text


def test_空の値の案は_守りを消す案として見せず_案の無いキーとして扱う(fake: FakeAi) -> None:
    left = {PATHS: asks.Left(_now(PATHS, ["billing/**"]), "draft", "認証だけ守りたい", ())}
    fake.drafts(_row("gaps", "drafted", ("drafted", PATHS, [])))
    assert asks.draft_gaps(left, ()).ask is None


def test_出せない選択肢を推し続けた質問は_理由を返して出さない(fake: FakeAi) -> None:
    for _ in range(2):
        fake.drafts(_row("autonomy", "unknown"))
    got = asks.draft_asks({"autonomy": _subject(THRESHOLD)}, ())
    assert got.asks == {} and list(got.unasked) == ["autonomy"]


def test_AI_を呼べなければ_出さずに理由を返す(fake: FakeAi) -> None:
    fake.answers.append(ai.Failed("利用上限に当たった"))
    got = asks.draft_asks({"autonomy": _subject(THRESHOLD)}, ())
    assert got.asks == {} and "利用上限に当たった" in got.unasked["autonomy"]


def test_人の選択が必要な_AI_のキーは_選択肢ごとの案を見せて聞く(fake: FakeAi) -> None:
    subject = _subject(**{DEBT: _now(DEBT, 3)})._replace(ai_keys=[DEBT])
    ask = _asked(fake, "workshop", subject, _row("workshop", "ci", ("ci", DEBT, 7)))
    got = patrol.settle_answers([patrol.Answered(_said(ask.question, "今ある CI に合わせる"), ask.material)], ())
    assert got.decided[DEBT].value == Value(True, 7)


# --- 回答から決める ---


def test_選んだ選択肢と対応表から決まる値と_人を決めた者とする決定を返す(fake: FakeAi) -> None:
    ask = _asked(fake, "autonomy", _subject(THRESHOLD), _row("autonomy", "standard"))
    got = patrol.settle_answers([patrol.Answered(_said(ask.question, "任せる", "急ぎたい"), ask.material)], ())
    decided = got.decided[THRESHOLD]
    assert decided.value == Value(True, 5)
    assert decided.grounds["by"] == {"kind": "human", "name": "owner"}
    assert decided.grounds["answer"] == {"question": "autonomy", "option": "任せる", "id": "a" * 32}
    assert "任せる" in decided.grounds["reason"] and "急ぎたい" in decided.grounds["reason"]
    assert (got.kept, got.for_ai, got.more) == ({}, {}, None)


def test_今のままにするを選ぶと_今の値に決め_推した回答と理由を根拠に残す(fake: FakeAi) -> None:
    ask = _asked(fake, "autonomy", _subject(**{THRESHOLD: _now(THRESHOLD, 12)}), _row("autonomy", "standard"))
    got = patrol.settle_answers([patrol.Answered(_said(ask.question, sq.KEPT, "様子を見たい"), ask.material)], ())
    decided = got.decided[THRESHOLD]
    assert decided.value == Value(True, 12)
    assert decided.grounds["rejected"] == "標準" and "様子を見たい" in decided.grounds["reason"]


def _without_drafts(fake: FakeAi) -> list[patrol.Answered]:
    """案の無い守りのキーと、AI が決めるキーが残る、2 つの質問への回答。"""
    fake.drafts(_row("protected", "core"), _row("docs", "delegate"))
    protected = _subject(DUTIES, **{PATHS: _now(PATHS, ["billing/**"])})
    got = asks.draft_asks({"protected": protected, "docs": _subject(DOCUMENT)}, ())
    labels = {"protected": None, "docs": "任せる"}
    return [patrol.Answered(_said(one.question, labels[n], "認証だけ守りたい"), one.material) for n, one in got.asks.items()]


def test_決まらない守りのキーは今の値で残し_1_件の追加の質問にまとめ_ほかは_AI_へ渡す(fake: FakeAi) -> None:
    answered = _without_drafts(fake)
    fake.drafts(_row("gaps", "drafted", ("drafted", PATHS, ["billing/**", "auth/**"])))
    got = patrol.settle_answers(answered, ())
    assert {key: one.now.value for key, one in got.kept.items()} == {DUTIES: _now(DUTIES).value, PATHS: Value(True, ["billing/**"])}
    assert got.decided == {} and list(got.for_ai) == [DOCUMENT]
    assert "認証だけ守りたい" in got.for_ai[DOCUMENT].said and got.for_ai[DOCUMENT].found == ["段階は initial"]
    assert got.more is not None and "認証だけ守りたい" in fake.prompts[-1]
    text = _changes(got.more.question, sq.AS_DRAFTED)
    assert '["billing/**", "auth/**"]' in text and f"{DUTIES}（値の案が無い）" in text


@pytest.mark.parametrize(
    "option, decided, kept",
    [(sq.AS_DRAFTED, {PATHS: ["auth/**"]}, {DUTIES: "draft"}), (None, {}, {PATHS: "free_text", DUTIES: "free_text"})],
)
def test_追加の質問でも決まらないキーは_今の値のまま理由を返し_もう聞かない(
    fake: FakeAi, option: Optional[str], decided: dict[str, Any], kept: dict[str, str]
) -> None:
    answered = _without_drafts(fake)
    fake.drafts(_row("gaps", "drafted", ("drafted", PATHS, ["auth/**"])))
    more = patrol.settle_answers(answered, ()).more
    assert more is not None
    calls = len(fake.prompts)
    got = patrol.settle_gaps(_said(more.question, option, "まだ決められない"), more.gaps)
    assert {key: one.value.value for key, one in got.decided.items()} == decided
    assert {key: one.why for key, one in got.kept.items()} == kept
    assert got.kept[DUTIES].now == _now(DUTIES)
    assert got.more is None and len(fake.prompts) == calls


def test_追加の質問の案を書かせられなければ_やり直せるように理由を返す(fake: FakeAi) -> None:
    answered = _without_drafts(fake)
    fake.answers.append(ai.Failed("接続できない"))
    got = patrol.settle_answers(answered, ())
    assert got.more is None and "接続できない" in str(got.failed) and PATHS in got.kept


def test_ブランチ戦略だけが決まらなければ_AI_に案を書かせない(fake: FakeAi) -> None:
    left = {STRATEGY: asks.Left(_now(STRATEGY), "free_text", "相談したい", ())}
    assert asks.draft_gaps(left, ()).ask is None and fake.prompts == []


def test_行わないの回答から_断った理由とまだ決めていない数を返す() -> None:
    ask = sq.setup_draft(188, 8, 5, "まとめて決めると早い")
    got = patrol.settle_setup(_said(ask, "行わない", "試作なので後にする"), 188)
    assert got == {"choice": "no", "by": {"kind": "human", "name": "owner"}, "undecided": 188, "reason": "試作なので後にする"}
    assert patrol.settle_setup(_said(ask, None, "相談したい"), 188) is None


# --- PC と個人の設定 ---


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """git のリポジトリと、空の PC の設定。AI の会話の外で動く。"""
    root = tmp_path / "repo"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    monkeypatch.chdir(root)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    for name in ("CLAUDECODE", "CODEX_THREAD_ID", "NDF_ASK_SCREEN", "NDF_IN_CONTAINER", "NDF_AI_CHILD", "NDF_FACTORY_RUN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    return root


def _answer(ask: asks.Ask, label: str, folder: Path, capsys: pytest.CaptureFixture[str]) -> patrol.Answered:
    """質問を `ndf ask` で出し、人が `label` を選んだ記録。"""
    path = folder / "q.json"
    path.write_text(json.dumps(ask.question, ensure_ascii=False), encoding="utf-8")
    got = {}
    for argv in (["open", "--language", "ja", "--file", str(path)], ["answer", "", "--option", label]):
        argv = [got["id"] if one == "" else one for one in argv]
        capsys.readouterr()
        ask_cli.main(argv)
        (got,) = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"]
    return patrol.Answered({**ask.question, **got}, ask.material)


def test_PC_と個人の設定は_人の回答と_AI_の_1_回の回答から決め_検査を通ったものだけを残す(
    fake: FakeAi, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ask = _asked(fake, "workload", _subject(ASSIGNEE, SCOPE, APPROVAL, OPERATIONS, PRIORITY), _row("workload", "mine"))
    settled = patrol.settle_answers([_answer(ask, "担当者で絞らない", repo.parent, capsys)], ())
    fake.values({OPERATIONS: ("3", "PC の余裕に合う"), PRIORITY: ('"形の違う値"', "急ぐ")})
    calls = len(fake.prompts)
    got = patrol.record_personal(repo, settled, ())
    assert len(fake.prompts) == calls + 1
    assert set(got.keys) == {ASSIGNEE, SCOPE, APPROVAL, OPERATIONS} and list(got.refused) == [PRIORITY]
    survey = Survey(repo)
    assert survey.now(settings.definition(ASSIGNEE)).value == Value(True, "all")
    assert survey.now(settings.definition(OPERATIONS)).value == Value(True, 3)
    by_person, by_ai = (survey.row(settings.definition(key)) for key in (ASSIGNEE, OPERATIONS))
    assert by_person is not None and (by_person["value"], by_person["by"]["kind"]) == ("all", "human")
    assert by_ai is not None and (by_ai["by"]["kind"], by_ai["reason"]) == ("ai", "PC の余裕に合う")
    assert survey.row(settings.definition(PRIORITY)) is None and not survey.now(settings.definition(PRIORITY)).value.set
    assert not (repo / ".ndf/upgrades.json").exists()


def test_AI_は_決めた者の分からない_PC_の値を変えない(fake: FakeAi, repo: Path) -> None:
    path = repo.parent / "config/ndf/settings/pc.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "queue": {"max_operations": 2}}), encoding="utf-8")
    fake.values({OPERATIONS: ("5", "速くする")})
    left = {OPERATIONS: asks.Left(_now(OPERATIONS, 2), "no_rule", "速くしたい", ())}
    got = patrol.record_personal(repo, patrol.Settled({}, {}, left), ())
    assert got.keys == [] and list(got.refused) == [OPERATIONS]
    assert Survey(repo).now(settings.definition(OPERATIONS)).value == Value(True, 2)


def test_PC_の_AI_が決めるキーが無ければ_AI_を呼ばない(fake: FakeAi, repo: Path) -> None:
    left = {DOCUMENT: asks.Left(_now(DOCUMENT), "no_rule", "任せる", ())}
    assert patrol.record_personal(repo, patrol.Settled({}, {}, left), ()).keys == [] and fake.prompts == []


def test_コンテナの中では_PC_の決定を残せないので_AI_も呼ばず理由を返す(fake: FakeAi, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_IN_CONTAINER", "1")
    left = {OPERATIONS: asks.Left(_now(OPERATIONS), "no_rule", "任せる", ())}
    got = patrol.record_personal(repo, patrol.Settled({}, {}, left), ())
    assert got.keys == [] and list(got.refused) == [OPERATIONS] and fake.prompts == []


def test_コンテナの中では_人が決めた_PC_の値も書かず_リポジトリのキーは挙げない(
    fake: FakeAi, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NDF_IN_CONTAINER", "1")
    decided = {key: patrol.Decided(Value(True, "all"), {}) for key in (ASSIGNEE, DOCUMENT)}
    left = {OPERATIONS: asks.Left(_now(OPERATIONS), "no_rule", "任せる", ())}
    got = patrol.record_personal(repo, patrol.Settled(decided, {}, left), ())
    assert got.keys == [] and list(got.refused) == [ASSIGNEE, OPERATIONS] and fake.prompts == []
    assert not Survey(repo).now(settings.definition(ASSIGNEE)).value.set
