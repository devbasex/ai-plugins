"""工程から作業を呼ぶ層（ndf.progress.invoke）のうち、Skill の呼び出し（`call_skill`）の現状固定（`test_invoke.py` から分けた）。"""

from __future__ import annotations


import pytest

from ndf.contracts import result
from ndf.progress import invoke
from ndf.progress import skill_invoke as skills


# --- 現状固定: call_skill（I-025。`invoke` の call_claude で差し替えた `claude -p` の呼び出しと、回答から結果への写し） ---------------------


def _skill_run() -> invoke.StageRun:
    return invoke.StageRun("skill", "design", {"issues": [5]}, ("pr",), "none", "s", {"skill": "design"})


def _reply(**kw):
    from ndf.adapters import claude

    return claude.ClaudeReply(**{"ok": True, "answer": None, "raw": "", "cost": 0.0, **kw})


@pytest.fixture
def calls():
    """`claude.call_claude` を差し替え、受けた引数を残す。回答は `calls.reply` に置く。"""
    # 差し替えは `invoke` の `call_claude` へ偽物を渡して行う。回答は `box["reply"]` に置く
    seen: list[dict] = []
    box = {"reply": _reply()}

    def fake(argv, prompt, timeout, cwd=None, options=None):
        seen.append({"argv": list(argv), "prompt": prompt, "timeout": timeout, "cwd": cwd})
        return box["reply"]

    return box, seen, fake


def test_skill_calls_claude_call_claude_by_default():
    import inspect

    from ndf.adapters import claude

    assert inspect.signature(invoke.invoke).parameters["call_claude"].default is claude.call_claude


def test_skill_is_called_with_full_permission_the_result_schema_and_the_implement_limit(tmp_path, calls, monkeypatch):
    from ndf import contracts
    from ndf.adapters import claude
    from ndf.contracts import limits

    # 導入済みの一覧を読めた（外す登録が無い）起動に固定する。読めないときの知らせは次のテストが見る
    monkeypatch.setattr(claude, "list_plugins", lambda **k: [])
    box, seen, fake = calls
    run = _skill_run()
    box["reply"] = _reply(answer=result.result("skill", "ok", "済んだ", outputs={"pr": 3}))
    got = invoke.invoke(run, tmp_path, tmp_path / "w", call_claude=fake)
    schema = contracts.load_json(contracts.schema_path("result"))
    want = claude.claude_args(claude.ClaudeCall(system=skills.SKILL_SYSTEM, permission=claude.Permission.FULL, json_schema=schema))
    assert seen == [{"argv": want, "prompt": skills.skill_prompt(run), "timeout": limits.seconds(skills.SKILL_LIMIT), "cwd": tmp_path}]
    assert got.status == "ok" and got.outputs == {"pr": 3} and got.warnings == () and not {"--model", "--effort"} & set(want)  # #2944
    # Skill の作業はプランの保存先を作らない
    assert not (tmp_path / "w").exists()


def test_skill_carries_the_notice_of_an_unreadable_plugin_list_into_its_warnings(tmp_path, calls, monkeypatch):
    """導入済みの一覧を読めずに旧い NDF を外さずに起動したことを、工程の結果の warnings に残す（I10a）。"""
    from ndf.adapters import claude

    unreadable = claude.PluginArgs(["--plugin-dir", "p"], claude.LIST_UNREADABLE)
    monkeypatch.setattr(claude, "plugin_args", lambda root, cwd=None: unreadable)
    box, _, fake = calls
    box["reply"] = _reply(answer=result.result("skill", "ok", "済んだ", outputs={"pr": 3}))
    assert invoke.invoke(_skill_run(), tmp_path, tmp_path, call_claude=fake).warnings == (claude.LIST_UNREADABLE,)
    box["reply"] = _reply(ok=False, error="落ちた")
    assert invoke.invoke(_skill_run(), tmp_path, tmp_path, call_claude=fake).warnings == (claude.LIST_UNREADABLE,)


@pytest.mark.parametrize(
    ("failure", "kind"),
    [(None, "transient"), ("usage_limit", "usage_limit"), ("timeout", "interrupted"), ("no_slot", "precondition")],
)
def test_skill_that_cannot_answer_stops_with_the_cause_of_the_failure(tmp_path, calls, failure, kind):
    from ndf.adapters import claude

    box, _, fake = calls
    box["reply"] = _reply(ok=False, error="落ちた", failure=claude.Failure(failure) if failure else None)
    got = invoke.invoke(_skill_run(), tmp_path, tmp_path, call_claude=fake)
    assert got.status == "stopped" and got.outputs == {}
    assert got.report["tool"] == "skill"
    assert got.cause == {"kind": kind, "detail": "Skill design を回せない: 落ちた"}


@pytest.mark.parametrize("answer", [None, "文字列", [1], {"status": "ok"}])
def test_skill_answer_that_is_not_a_result_is_bad_report(tmp_path, calls, answer):
    box, _, fake = calls
    box["reply"] = _reply(answer=answer)
    got = invoke.invoke(_skill_run(), tmp_path, tmp_path, call_claude=fake)
    assert got.status == "stopped" and got.cause["kind"] == "bad_report" and got.outputs == {}
    assert got.cause["detail"] == "作業 skill design が結果 JSON を返さない: 回答が結果 JSON の形に合わない"


def test_skill_answer_keeps_only_declared_outputs(tmp_path, calls):
    box, _, fake = calls
    box["reply"] = _reply(answer=result.result("skill", "ok", "済んだ", outputs={"pr": 3, "branch": "b"}))
    got = invoke.invoke(_skill_run(), tmp_path, tmp_path, call_claude=fake)
    # outputs のキーは文脈の閉じた語彙なので、設定に無いキーは語彙の中の別のキーで確かめる
    assert got.outputs == {"pr": 3} and got.warnings and "branch" in got.warnings[0]
