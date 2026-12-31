"""設定の質問の下書きと、複数の設定を選ぶ質問の記録（#7910）: 出せる形・見せる値と書く値の一致・残る所・1 回だけの使用。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.core import setting_questions, settings
from ndf.core.setting_decisions import Now, Value
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import setting_choice
from ndf.domains.project import setting_questions as sq
from ndf.domains.project import strategy_write
from ndf.domains.settings import cli as settings_cli

TABLE = setting_questions.question_table()
ASKED = [q for q in TABLE if q != "phase"]
REPO_ASKED = [q for q in ASKED if TABLE[q]["kind"] != "personal"]
FACTS = {
    "pr_checks": {"required_checks": ["test", "lint"]},
    "required_checks": {"required_checks": ["test"]},
    "current_counts": {"tests": 120},
    "verify_branch": True,
}
DIGESTS = {"direct": "a" * 64, "release": "b" * 64}
STRATEGY = strategy_write.init_values("docs", {"production": "main"}, strategy_write.load_presets())[0]
PATHS = ["auth/**"]
WHY = "使われ方に合うため"


def _now(key: str, *value: Any) -> Now:
    """書いてある値 `value`。渡さなければ、書いていないキー。"""
    default = settings.default_of(settings.definition(key))
    return Now(Value(True, value[0]) if value else Value(False, default), "", False)


def _keys_of(question: str) -> list[str]:
    open_keys = [d.key for d in settings.definitions().values() if d.rules.no_decision is None]
    return [key for key in open_keys if setting_questions.owning_questions(key, TABLE.values()) == [question]]


def _asked(question: str, now: Optional[dict[str, Now]] = None, pick: str = "keep", **drafts: dict[str, Any]) -> dict[str, Any]:
    """質問の下書き。今の値を渡さなければ、属するキーが全部書いていないリポジトリで聞く。"""
    kept = {key: _now(key) for key in _keys_of(question)} if now is None else now
    digests = DIGESTS if question == "delivery" else {}
    if question == "delivery" and not drafts:
        drafts = {name: {"project.branch_strategy": STRATEGY} for name in ("direct", "staging")}
    return sq.question_draft(question, sq.Material(kept, FACTS, drafts, digests, ["使う人が増えた"], (pick, WHY)))


def _option(draft: dict[str, Any], label: str) -> str:
    return next(o["changes"] for o in draft["options"] if o["label"] == label)


def _writes(draft: dict[str, Any], label: str) -> dict[str, Any]:
    """選択肢 `label` が書く設定（キー → 値。消すなら `unset`）。"""
    rows = next(c["writes"] for c in draft["setting"]["choices"] if c["option"] == label)
    return {w["key"]: "unset" if "unset" in w else w.get("value", w.get("digest")) for w in rows}


SETUP = sq.setup_draft(188, 8, 5, WHY)
GAPS = {
    "pace.boundary_paths": sq.Gap(_now("pace.boundary_paths", ["billing/**"]), PATHS, "draft"),
    "project.ci": sq.Gap(_now("project.ci"), None, "fact"),
}
DRAFTS = {
    "gaps": sq.gaps_draft(GAPS, WHY),
    "setup": SETUP,
    "given": sq.given_draft("pace.boundary_paths", "repo", _now("pace.boundary_paths"), [Value(True, PATHS)], WHY),
    "given-many": sq.given_draft("queue.assignee", "local", _now("queue.assignee"), [Value(True, "all"), Value(True, "me")], WHY),
}


class Place:
    """git のリポジトリと、その中で打つ `ndf ask`・`ndf settings`。"""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
        self.root, self._base, self._patch, self._capsys = base / "repo", base, monkeypatch, capsys
        self.root.mkdir()
        git_sandbox.sh(self.root, "init", "-q", "-b", "main")
        monkeypatch.chdir(self.root)
        monkeypatch.setenv("NDF_STATE_HOME", str(base / "state"))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(base / "config"))
        monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
        for name in ("CLAUDECODE", "CODEX_THREAD_ID", "NDF_ASK_SCREEN", "NDF_IN_CONTAINER", "NDF_AI_CHILD", "NDF_FACTORY_RUN"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)

    def _run(self, main: Any, argv: tuple[str, ...], ai: bool) -> dict[str, Any]:
        with self._patch.context() as patched:
            if ai:
                patched.setenv("CLAUDECODE", "1")
            main(list(argv))
        return json.loads(self._capsys.readouterr().out.strip().splitlines()[-1])

    def open(self, draft: dict[str, Any]) -> dict[str, Any]:
        path = self._base / "q.json"
        path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        return self._run(ask_cli.main, ("open", "--language", "ja", "--file", str(path)), True)

    def answered(self, draft: dict[str, Any], *answer: str) -> str:
        """AI が質問を出し、人が自分の端末で回答した質問の ID。"""
        ident = str(self.open(draft)["items"][0]["id"])
        assert self._run(ask_cli.main, ("answer", ident, *answer), False)["status"] == "ok"
        return ident

    def settings(self, *argv: str, ai: bool = False) -> dict[str, Any]:
        return self._run(settings_cli.main, argv, ai)

    def record(self) -> Optional[dict[str, Any]]:
        path = self.root / ".ndf/upgrades.json"
        return json.loads(path.read_text(encoding="utf-8"))["setup"] if path.exists() else None


@pytest.fixture
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Place:
    return Place(tmp_path, monkeypatch, capsys)


# --- 質問の組み立て ---


@pytest.mark.parametrize("name", [*ASKED, *DRAFTS])
def test_組んだ質問はそのまま出せ_選択肢の説明が書く値を全部見せている(place: Place, name: str) -> None:
    draft = DRAFTS[name] if name in DRAFTS else _asked(name)
    got = place.open(draft)
    assert got["status"] == "ok", got
    assert not any("次のとおりに決まる" in row for row in got["items"][0]["findings"])


@pytest.mark.parametrize("question", REPO_ASKED)
def test_回答がリポジトリに残る質問の本文に_公開されることを書く(question: str) -> None:
    assert sq.IN_REPO in _asked(question)["happens_next"]


def test_足りない点と行うかと会話の値の質問の本文に_残る所を書き_PC_だけの質問には公開と書かない() -> None:
    assert all(sq.IN_REPO in DRAFTS[name]["happens_next"] for name in ("gaps", "setup", "given"))
    assert ".ndf/upgrades.json" in sq.IN_REPO and "公開" in sq.IN_REPO
    assert all(sq.ON_THIS_PC in d["happens_next"] for d in (_asked("user"), _asked("workload"), DRAFTS["given-many"]))


def test_緩い側の選択肢は_消える守りと緩む守りを今の値から新しい値の形で先頭に並べる() -> None:
    now = {
        "ask.mode": _now("ask.mode", "enforce"),
        "backlog.auto_threshold": _now("backlog.auto_threshold", 20),
        "features.design_first": _now("features.design_first", True),
    }
    changes = _option(_asked("autonomy", now), "任せる")
    first = changes.split("。")[0]
    assert first.startswith("緩む守り: ")
    assert "20 → 5（backlog.auto_threshold・リポジトリ）" in first and "true → false（features.design_first・リポジトリ）" in first
    gone = _option(_asked("protected", {"pace.boundary_paths": _now("pace.boundary_paths", PATHS)}), "決めない")
    assert gone.startswith('消える守り: ["auth/**"] → 既定') and "pace.boundary_paths" in gone


def test_関わるキーを_1_件に載せ_今のままにするは今の値だけを決める() -> None:
    now = {key: _now(key) for key in _keys_of("autonomy")} | {"backlog.auto_threshold": _now("backlog.auto_threshold", 12)}
    draft = _asked("autonomy", now, pick="careful")
    assert [o["label"] for o in draft["options"]] == ["慎重に", "標準", "任せる", sq.KEPT]
    assert draft["recommendation"] == {"option": "慎重に", "reason": WHY}
    assert _writes(draft, sq.KEPT) == dict.fromkeys(now, "unset") | {"backlog.auto_threshold": 12}
    assert _writes(draft, "慎重に")["backlog.auto_threshold"] == 20


def test_値の決まらないキーは書かず_理由を添えて今の値で残ると見せる() -> None:
    draft = _asked("checks", {key: _now(key) for key in ("project.toolchain", "features.safety_check")})
    assert _writes(draft, "標準") == {"features.safety_check": "unset"}
    assert "決まらずに今の値で残る設定: project.toolchain（リポジトリから読めない）" in _option(draft, "標準")


def test_AI_が決めるキーは_形の合う案があるときだけ選択肢の値になる() -> None:
    now = {"queue.debt_days": _now("queue.debt_days", 7), "worktree.follow_branch": _now("worktree.follow_branch", True)}
    draft = _asked("workshop", now, ci={"queue.debt_days": 30, "worktree.follow_branch": "はい"})
    assert _writes(draft, "今ある CI に合わせる") == {"queue.debt_days": 30}
    assert _option(draft, "今ある CI に合わせる").startswith("変わる設定: 7 → 30（queue.debt_days・リポジトリ）")


def test_届け方は差分のハッシュを載せ_差分を作れない選択肢を出さない() -> None:
    now = {"project.branch_strategy": _now("project.branch_strategy")}
    draft = _asked("delivery", now)
    assert [o["label"] for o in draft["options"]] == ["そのまま届ける", sq.KEPT]
    assert _writes(draft, "そのまま届ける") == {"project.branch_strategy": DIGESTS["direct"]}
    with pytest.raises(ValueError):
        _asked("delivery", now, staging={"project.branch_strategy": STRATEGY})


def test_足りない点は_案のあるキーだけを書き_案が_1_つも無ければ組まない() -> None:
    draft = DRAFTS["gaps"]
    assert _writes(draft, sq.AS_DRAFTED) == {"pace.boundary_paths": PATHS}
    assert "project.ci（値の案が無い）" in _option(draft, sq.AS_DRAFTED)
    assert _option(draft, sq.AS_DRAFTED).startswith("緩む守り: ")
    assert _writes(draft, sq.KEPT) == {"pace.boundary_paths": ["billing/**"], "project.ci": "unset"}
    with pytest.raises(ValueError):
        sq.gaps_draft({"project.ci": GAPS["project.ci"]}, WHY)


# --- 質問の形と、選択の照らし合わせ ---


def _given(*writes: dict[str, Any], name: str = "given") -> dict[str, Any]:
    """AI が選択肢の説明に値を書かずに作った質問。"""
    options = [{"label": label, "changes": "頼まれたとおりにする"} for label in (sq.THIS_VALUE, sq.KEPT)]
    choices = [{"option": sq.THIS_VALUE, "writes": list(writes)}]
    return {**DRAFTS["given"], "options": options, "setting": {"question": name, "choices": choices}}


PATHS_ROW = {"key": "pace.boundary_paths", "scope": "repo", "value": PATHS}
LIMIT_ROW = {"key": "backlog.auto_threshold", "scope": "repo", "value": 5}


@pytest.mark.parametrize(
    "bad",
    [
        _given({**LIMIT_ROW, "value": "多め"}),
        _given({**LIMIT_ROW, "scope": "pc"}),
        _given({**LIMIT_ROW, "key": "no.such"}),
        _given(LIMIT_ROW, LIMIT_ROW),
        _given({"key": "backlog.auto_threshold", "scope": "repo", "digest": "a" * 64}),
        _given({"key": "project.phase", "scope": "repo", "value": "early"}),
        _given(LIMIT_ROW, name="protected"),
        _given(LIMIT_ROW, name="weather"),
        _given(LIMIT_ROW, name="setup"),
    ],
    ids=["value", "scope", "unknown", "twice", "digest", "phase", "owner", "name", "setup"],
)
def test_書けない値を持つ質問は_人に出す前に断る(place: Place, bad: dict[str, Any]) -> None:
    got = place.open(bad)
    assert got["status"] == "stopped" and any(row["name"].startswith("setting/") for row in got["items"]), got


def test_選択肢の説明に無い書く値は_出すときに足して見せる(place: Place) -> None:
    got = place.open(_given(LIMIT_ROW))
    text = setting_choice.shown_write(LIMIT_ROW)
    assert any(text in row for row in got["items"][0]["findings"])
    assert text in json.dumps(got["metrics"]["ask_user_question"], ensure_ascii=False)


def _claim(place: Place, ident: str, row: dict[str, Any]) -> setting_choice.Picked:
    wanted = {k: v for k, v in row.items() if k not in ("key", "scope")}
    return setting_choice.claim_write(place.root, row["key"], row["scope"], wanted, ident)


def test_選んだ値はキーごとに_1_回ずつ使え_同じキーの_2_回目は断る(place: Place) -> None:
    ident = place.answered(_given(PATHS_ROW, LIMIT_ROW), "--option", sq.THIS_VALUE)
    for row in (PATHS_ROW, LIMIT_ROW):
        first, second = _claim(place, ident, row), _claim(place, ident, row)
        first.spend()
        with pytest.raises(setting_choice.Refused):
            second.spend()
        with pytest.raises(setting_choice.Refused):
            _claim(place, ident, row)


@pytest.mark.parametrize("changed", [{"value": 6}, {"value": True}, {"scope": "local"}, {"key": "ask.mode"}], ids=str)
def test_選んだ値かスコープかキーと違えば断る(place: Place, changed: dict[str, Any]) -> None:
    row = {**LIMIT_ROW, "value": 1}
    ident = place.answered(_given(row), "--option", sq.THIS_VALUE)
    with pytest.raises(setting_choice.Refused):
        _claim(place, ident, {**row, **changed})


@pytest.mark.parametrize("answer", [("--option", sq.KEPT), ("--note", "5 でよい")], ids=["kept", "text"])
def test_値を選んでいない回答と未回答では断る(place: Place, answer: tuple[str, str]) -> None:
    waiting = place.open(_given(LIMIT_ROW))["items"][0]["id"]
    for ident in (waiting, place.answered(_given(LIMIT_ROW), *answer)):
        with pytest.raises(setting_choice.Refused):
            _claim(place, ident, LIMIT_ROW)


# --- `ndf settings setup` ---


def test_人の端末から_行うかの回答と理由とまだ決めていない数を記録する(place: Place) -> None:
    count = place.settings("decisions")["metrics"]["undecided"]
    got = place.settings("setup", "no", "--reason", "試作なので決めない")
    row = place.record()
    assert got["status"] == "ok" and row is not None and count > 0
    assert (row["choice"], row["reason"], row["undecided"], row["by"]["kind"]) == ("no", "試作なので決めない", count, "human")


def test_AI_の中では_人の選択なしに断り_何も記録しない(place: Place) -> None:
    assert place.settings("setup", "yes", ai=True)["cause"]["kind"] == "refused"
    waiting = place.open(SETUP)["items"][0]["id"]
    other = place.answered(SETUP, "--option", "行わない")
    unrelated = place.answered(_given(LIMIT_ROW), "--option", sq.THIS_VALUE)
    for ident in (waiting, other, unrelated):
        assert place.settings("setup", "yes", "--choice", ident, ai=True)["cause"]["kind"] == "refused"
    assert place.record() is None


def test_AI_の中では_人が選んだ回答だけを_人の理由とともに_1_回記録する(place: Place) -> None:
    ident = place.answered(SETUP, "--option", "行う", "--note", "チームで使い始める", "--by", "owner")
    assert place.settings("setup", "yes", "--choice", ident, "--reason", "AI の書いた理由", ai=True)["status"] == "ok"
    row = place.record()
    assert row is not None and (row["choice"], row["reason"], row["by"]) == (
        "yes",
        "チームで使い始める",
        {"kind": "human", "name": "owner"},
    )
    assert place.settings("setup", "yes", "--choice", ident, ai=True)["cause"]["kind"] == "refused"


def test_入れられなければ_人の選択を使用済みにせず_同じ選択でやり直せる(place: Place) -> None:
    ident = place.answered(SETUP, "--option", "行う")
    git_sandbox.sh(place.root, "remote", "add", "origin", str(place.root / "no-such.git"))
    assert place.settings("setup", "yes", "--choice", ident, ai=True)["status"] == "stopped"
    git_sandbox.sh(place.root, "remote", "remove", "origin")
    assert place.settings("setup", "yes", "--choice", ident, ai=True)["status"] == "ok"
