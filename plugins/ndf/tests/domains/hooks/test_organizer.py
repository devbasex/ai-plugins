"""オーガナイザーの目録と時機の知らせ（#6510）: セッションの始めに目録を入れ、`ndf supervisor` の結果の出来事に使うコマンドを 1 行で添える。"""

from __future__ import annotations

import json
import subprocess

import pytest

from ndf import contracts
from ndf.domains.hooks import organizer, out_of_scope

from ._hooks import advise_text, call_entry, deny_reason, records, sample

NDF_DOC = {"when": "設計書をフロントで開く", "command": "nd-doc open <パス>", "events": ["approval"]}
THEME_EVENTS = ("theme_held", "rerun_wanted")
# 4 つの出来事をすべて持つ `ndf supervisor` の結果
ALL_EVENTS = {
    "tool": "queue",
    "result": "ok",
    "items": [
        {"kind": "issue", "name": "#1", "result": "asking", "approval": {"pr": "https://github.com/o/r/pull/2"}},
        {"kind": "issue", "name": "#3", "result": "escalated", "reason": "決めること"},
        {"kind": "issue", "name": "#4", "result": "human_work", "reason": "human: API キーを発行する"},
        {"kind": "issue", "name": "#5", "result": "handed", "reason": "次の手順 1（人）"},
        {"kind": "issue", "name": "#6", "result": "operation_answered", "reason": "期待どおり"},
    ],
    "metrics": {"newer_version": {"from": "12.4.17", "to": "12.4.18", "entrypoint": "/x/bin/ndf"}},
}


def _repo(root, commands=None):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".ndf").mkdir()
    if commands is not None:
        body = {"version": 1, "organizer": {"commands": commands}}
        (root / ".ndf" / "settings.json").write_text(json.dumps(body), encoding="utf-8")
    return root


def _start(cwd, source="startup"):
    return advise_text(call_entry("claude", "SessionStart", sample("claude", "SessionStart", cwd, source=source)))


def _supervisor(cwd, result, command="ndf supervisor --status"):
    payload = sample(
        "claude",
        "PostToolUse",
        cwd,
        tool_name="Bash",
        tool_input={"command": command},
        tool_response={"stdout": result if isinstance(result, str) else json.dumps(result), "stderr": ""},
    )
    return advise_text(call_entry("claude", "PostToolUse", payload))


def _lines(text):
    return [line for line in (text or "").splitlines() if line.startswith(organizer.HEAD)]


def test_session_start_puts_the_catalog_with_the_declared_commands(tmp_path):
    """セッションの始めに NDF の目録と、プロジェクトの `.ndf/settings.json` で設定した手段が入る。"""
    text = _start(_repo(tmp_path, {"nd-doc": NDF_DOC}))
    assert organizer.SESSION_HEAD in text
    for row in organizer.catalog()["commands"].values():
        # フロント（screen）だけの行は、フロントの無い会話に出ない
        assert (f"`{row['command']}`" in text) == (row["window"] != "screen")
    assert "- 設計書をフロントで開く: `nd-doc open <パス>`" in text


@pytest.mark.parametrize(("primary", "told"), [("redmine", True), ("github", False)])
def test_session_start_tells_how_to_write_ticket_numbers_only_on_redmine(tmp_path, primary, told):
    """管理先が Redmine の会話にだけ、チケットを `#R番号` と書く決まりが入る（#7151）。"""
    root = _repo(tmp_path)
    (root / ".ndf" / "project.json").write_text(json.dumps({"issues": {"primary": primary}}), encoding="utf-8")
    text = _start(root)
    assert organizer.SESSION_HEAD in text and ("`#R番号`" in text) is told


@pytest.mark.parametrize("role", [None, "butler"])
def test_issue_7568_organizer_and_butler_sessions_start_with_the_out_of_scope_rule(tmp_path, monkeypatch, role):
    """オーガナイザーとバトラーの会話は、範囲外の Issue の決まりを 1 回だけ、切れずに受け取って始まる。"""
    if role is None:
        monkeypatch.delenv("NDF_RELAY_ROLE", raising=False)
    else:
        monkeypatch.setenv("NDF_RELAY_ROLE", role)
    root = _repo(tmp_path)
    assert _start(root).count(out_of_scope.rule_text()) == 1
    assert out_of_scope.rule_text() not in (_start(root, source="resume") or "")


@pytest.mark.parametrize("role", ["secretary", "worker", "referee"])
def test_issue_7568_sessions_that_run_steps_and_judgments_do_not_get_the_rule_from_the_hook(tmp_path, monkeypatch, role):
    """会話の中継で動くワーカーとレフェリーには、指示の側（レフェリーは設定）が渡すので、hook は入れない。"""
    monkeypatch.setenv("NDF_RELAY_ROLE", role)
    assert out_of_scope.rule_text() not in _start(_repo(tmp_path))


def test_resumed_session_does_not_put_the_catalog_again(tmp_path):
    assert organizer.SESSION_HEAD not in (_start(_repo(tmp_path), source="resume") or "")


def test_repository_without_ndf_settings_gets_no_catalog(tmp_path):
    """NDF の設定（`.ndf/`）を持たないリポジトリの会話へは目録を入れない。"""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert organizer.SESSION_HEAD not in (_start(tmp_path) or "")


def test_broken_settings_give_the_catalog_and_leave_the_reason_in_the_hook_record(tmp_path):
    """設定が JSON として読めなくても目録は出し、読めなかったファイルと理由を計測の記録に 1 件残す（#6915）。"""
    root = _repo(tmp_path)
    (root / ".ndf" / "settings.json").write_text("{", encoding="utf-8")
    assert organizer.SESSION_HEAD in _start(root)
    (row,) = [r for r in records() if r.get("event") == "SessionStart"]
    assert "settings.json" in row["notes"]["settings_unread"]


def test_declared_row_replaces_the_catalog_row_of_the_same_name(tmp_path):
    found = organizer.catalog_rows(_repo(tmp_path, {"status": {"when": "フロントで状態を見る", "command": "nd status"}}), {})
    status = [r for r in found if r["name"] == "status"]
    assert [(r["when"], r["command"]) for r in status] == [("フロントで状態を見る", "nd status")]


@pytest.mark.parametrize(
    ("env", "shown", "hidden"), [({}, "cli-only", "screen-only"), ({"NDF_ASK_SCREEN": "1"}, "screen-only", "cli-only")]
)
def test_rows_are_chosen_by_the_window(tmp_path, env, shown, hidden):
    """窓口（`cli`・`screen`）を指定した行は、その窓口の会話にだけ出る。"""
    commands = {
        "cli-only": {"when": "端末で", "command": "a", "window": "cli"},
        "screen-only": {"when": "フロントで", "command": "b", "window": "screen"},
    }
    names = [r["name"] for r in organizer.catalog_rows(_repo(tmp_path, commands), env)]
    assert shown in names and hidden not in names


def test_supervisor_result_adds_one_line_per_event(tmp_path):
    """出来事に、目録で時機を指定したコマンドを 1 行ずつ添える。設定した手段も出来事の行に入る。
    受け付け（intake）のコマンドはフロントだけの行なので、フロントの無い会話には添えない。"""
    lines = _lines(_supervisor(_repo(tmp_path, {"nd-doc": NDF_DOC}), ALL_EVENTS))
    heads = organizer.catalog()["events"]
    assert [line.split(": `", 1)[0] for line in lines] == [
        f"{organizer.HEAD}{heads[e]['head']}" for e in heads if e not in ("intake", "human_answered", *THEME_EVENTS)
    ]
    approval, escalated, human, newer, handed, answered = lines
    assert "`ndf supervisor --approve <対象> --head <先頭>`" in approval and "`nd-doc open <パス>`" in approval
    wish = '`ndf supervisor --ask "<要望>" --source <person|organizer>`'
    assert wish in escalated and wish in human
    assert "`ndf supervisor --detach`" in newer
    assert "`ndf ask open --file <JSON> --language <言語>`" in handed and "`ndf supervisor --done <番号>`" in answered


def test_human_answer_comes_first_and_is_not_cut_among_other_events(tmp_path):
    """人の回答が届いたら、ほかの出来事が多くても、利用者へ報告する案内を切らずに先頭へ添える（#7633）。"""
    answered = {"kind": "issue", "name": "#7", "result": "human_answered", "reason": "変更要求"}
    lines = _lines(_supervisor(_repo(tmp_path), {**ALL_EVENTS, "items": [*ALL_EVENTS["items"], answered]}, "ndf supervisor --wait"))
    assert organizer.catalog()["events"]["human_answered"]["head"] in lines[0]


@pytest.mark.parametrize("event", THEME_EVENTS)
def test_theme_event_suggests_asking_the_plan(tmp_path, event):
    """テーマの残りを待たせている止まりと流し直しの頼みに、計画へ頼むコマンドを添える（#7242）。"""
    result = {"tool": "queue", "items": [{"kind": "issue", "name": "#7", "result": event}], "metrics": {}}
    (line,) = _lines(_supervisor(_repo(tmp_path), result, "ndf supervisor --wait"))
    assert '`ndf supervisor --ask "<要望>" --source <person|organizer>`' in line


@pytest.mark.parametrize(
    ("command", "result"),
    [
        ("ndf supervisor --status", {"tool": "queue", "items": [{"kind": "issue", "name": "#1", "result": "running"}], "metrics": {}}),
        ("ndf supervisor --help", "usage: ndf supervisor"),
        ("ndf run --status", ALL_EVENTS),
    ],
)
def test_no_line_without_an_event_from_the_supervisor(tmp_path, command, result):
    """出来事の無い結果・JSON でない出力・`ndf supervisor` でないコマンドには添えない。"""
    assert _lines(_supervisor(_repo(tmp_path), result, command)) == []


def test_approval_without_material_is_not_an_approval_gate(tmp_path):
    """人に問うている行でも、承認の材料が無ければ承認ゲートとしない（質問の回答待ち）。"""
    result = {"items": [{"kind": "issue", "name": "#1", "result": "asking"}], "metrics": {}}
    assert organizer.found_events(result) == []


def test_screen_conversation_is_told_to_triage_when_the_intake_has_questions(tmp_path):
    """受け付けに捌くのを待つ質問があれば、フロントの会話に受け付けを読むコマンドを添える（#6518）。無ければ添えない。"""
    rows = organizer.catalog_rows(_repo(tmp_path), {"NDF_ASK_SCREEN": "1"})
    head = organizer.catalog()["events"]["intake"]["head"]
    assert organizer.hint_lines({"items": [], "metrics": {"intake": 2}}, rows) == f"{organizer.HEAD}{head}: `ndf ask list --intake --short`"
    assert organizer.hint_lines({"items": [], "metrics": {"intake": 0}}, rows) == ""


STAGES = {row["stage"]: row for row in contracts.load_json("beginner/stages.json")["stages"]}
WRITING_HEAD = "人へ出す文の書き方（利用者の段階: "


def _staged(monkeypatch, tmp_path, stage, flag=True):
    """利用者の段階を決めたリポジトリ。"""
    folder = tmp_path / "config" / "ndf" / "settings"
    folder.mkdir(parents=True)
    body = {"version": 1, "features": {"beginner_mode": flag}, "beginner": {"stage": stage}}
    (folder / "user.json").write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    root = tmp_path / "repo"
    root.mkdir()
    return _repo(root)


@pytest.mark.parametrize(
    ("terms", "written"),
    [
        ("replace", "プルリクエスト → へんこうの ていあん"),
        ("alongside", "変更の提案（プルリクエスト）"),
        ("explain_once", "プルリクエスト（変更の提案）"),
    ],
)
def test_writing_rule_follows_the_terms_of_the_stage(tmp_path, monkeypatch, terms, written):
    """書き方の指示の専門の語は、段階の行の `terms` の書き方で入る（#6701）。`starter` は言い換えと語を並べる。"""
    row = next(r for r in STAGES.values() if r["terms"] == terms)
    text = _start(_staged(monkeypatch, tmp_path, row["stage"]))
    assert f"{WRITING_HEAD}{row['stage']}）" in text and written in text
    assert ("選ぶだけで回答できる形" in text) is (row["question"] == "choose_one")
    assert ("字までにする" in text) is (row["sentence_max"] is not None)


def test_starter_is_told_to_write_the_plain_word_beside_the_term():
    assert STAGES["starter"]["terms"] == "alongside"


def test_writing_rule_is_not_cut_in_a_butler_conversation(tmp_path, monkeypatch):
    """一番長い段階の指示とバトラーの Skill が一緒に入っても、注入の上限で切れない。"""
    monkeypatch.setenv("NDF_RELAY_ROLE", "butler")
    text = _start(_staged(monkeypatch, tmp_path, "starter"))
    assert WRITING_HEAD in text and "全文: " not in text


def test_conversation_started_by_ndf_gets_neither_the_catalog_nor_the_writing_rule(tmp_path, monkeypatch):
    """`ndf run`・`ndf supervisor` が起動した AI の会話には、段階を決めた利用者でも目録と書き方の指示を入れない（#7532）。"""
    root = _staged(monkeypatch, tmp_path, "starter")
    talk = _start(root)
    assert organizer.SESSION_HEAD in talk and WRITING_HEAD in talk
    monkeypatch.setenv("NDF_AI_CHILD", "1")
    child = _start(root) or ""
    assert organizer.SESSION_HEAD not in child and WRITING_HEAD not in child


@pytest.mark.parametrize(("stage", "flag"), [(None, True), ("starter", False)])
def test_no_writing_rule_without_a_stage_or_with_the_flag_off(tmp_path, monkeypatch, stage, flag):
    text = _start(_staged(monkeypatch, tmp_path, stage, flag))
    assert organizer.SESSION_HEAD in text and WRITING_HEAD not in text


@pytest.mark.parametrize(("stage", "stopped"), [("starter", True), ("grade3", True), ("familiar", False), (None, False)])
def test_question_in_the_conversation_must_be_choosable_only_on_choose_one_stages(tmp_path, monkeypatch, stage, stopped):
    """フロントの無い会話で、AI が AskUserQuestion を直に使っても、選ぶだけの段階の利用者へ形の合わない質問を出さない（#6701）。"""
    root = _staged(monkeypatch, tmp_path, stage)

    def ask(options, count=1, multi=False):
        labels = [{"label": str(i), "description": "x"} for i in range(options)]
        questions = [{"question": f"どれ{i}", "header": "判断", "options": labels, "multiSelect": multi} for i in range(count)]
        given = {"questions": questions, "metadata": {"source": "other"}}
        payload = sample("claude", "PreToolUse", root, tool_name="AskUserQuestion", tool_input=given)
        return "選択肢は 2〜3 個" in (deny_reason(call_entry("claude", "PreToolUse", payload)) or "")

    assert [ask(3), ask(4), ask(2, count=2), ask(2, multi=True)] == [False, stopped, stopped, stopped]
