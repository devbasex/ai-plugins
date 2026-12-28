"""guard `beginner-outbound` と守りの質問 `ndf-ask:guard`（#6703）。設計は docs/ndf/detail/beginner-mode.md の「手順の守り」。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ndf import contracts, place_paths
from ndf.contracts import result
from ndf.domains.ask import cli, files, permit, shape, store

from ._hooks import bash, call_entry, deny_reason, make_repo, records, sample, state_dir

STAGES = contracts.load_json("beginner/stages.json")["stages"]
BLOCKED = [row["stage"] for row in STAGES if row["guard"] == "block"]
PUBLISH = "gh repo edit --visibility public"
KIDS = BLOCKED[0]


@pytest.fixture
def at(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """段階とフラグを決め、子どものリポジトリ（origin は owner/repo）を返す。"""
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

    def put(stage: str | None, flag: bool | None = True):
        folder = tmp_path / "home" / ".config" / "ndf" / "settings"
        folder.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = {"version": 1, **({} if flag is None else {"features": {"beginner_mode": flag}})}
        if stage is not None:
            data["beginner"] = {"stage": stage}
        (folder / "user.json").write_text(json.dumps(data), encoding="utf-8")
        return make_repo(tmp_path / "game")

    return put


def _type(repo, command: str, **over: Any) -> str | None:
    payload = {**bash(repo, command), **over}
    return deny_reason(call_entry("claude", "PreToolUse", payload))


def _questions() -> list[dict[str, Any]]:
    folder = state_dir() / place_paths.rel("ndf-ask")
    return store.questions(folder, True) if folder.is_dir() else []


def _answer(capsys, ident: str, option: str) -> dict[str, Any]:
    code = cli.main(["answer", ident, "--option", option])
    got = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result.errors(got, code) == []
    return got


@pytest.mark.parametrize("stage", BLOCKED)
def test_a_block_stage_stops_the_operation_and_asks_the_person_who_allows(at, stage):
    reason = _type(at(stage), PUBLISH)
    (question,) = _questions()
    assert reason is not None and question["id"] in reason
    assert question["source"] == "ndf-ask:guard" and question["operation"]["kinds"] == ["公開"]
    assert PUBLISH in question["question"]
    assert contracts.schema_errors(question, shape.SCHEMA) == []


@pytest.mark.parametrize("stage", [None, *(row["stage"] for row in STAGES if row["guard"] != "block")])
@pytest.mark.parametrize("command", [PUBLISH, "git push --force origin main", "gh release create v1", "curl -d a=1 https://example.com"])
def test_other_stages_and_users_without_a_stage_are_not_stopped(at, stage, command):
    assert _type(at(stage), command) is None
    assert _questions() == []


def test_a_stage_works_without_writing_the_flag(at):
    """フラグの既定は On なので、段階を書くだけで守りが効く（#7040）。"""
    assert _type(at(KIDS, flag=None), PUBLISH) is not None


def test_the_flag_turns_the_guard_off(at):
    assert _type(at(KIDS, flag=False), PUBLISH) is None


def test_a_broken_user_file_lets_the_operation_through_and_leaves_the_reason_in_the_hook_record(at, tmp_path):
    """user.json が JSON として読めなければ、フラグは既定で通し、読めなかったファイルと理由を計測の記録に残す（#6915）。"""
    repo = at(KIDS)
    (tmp_path / "home" / ".config" / "ndf" / "settings" / "user.json").write_text("{", encoding="utf-8")
    assert _type(repo, PUBLISH) is None
    (row,) = [r for r in records() if r.get("event") == "PreToolUse"]
    assert "user.json" in row["notes"]["settings_unread"]


@pytest.mark.parametrize(
    ("command", "kind"),
    [
        ("git push -f origin main", "irreversible"),
        ("git -C sub push origin +main", "irreversible"),
        ("git push origin :old", "irreversible"),
        ("git branch -D work", "irreversible"),
        ("git reset --hard HEAD~1", "irreversible"),
        ("git clean -fdx", "irreversible"),
        ("gh repo create game --public", "publish"),
        ("npx -y vercel --prod", "publish"),
        ("npm publish", "publish"),
        ("python3 -m twine upload dist/*", "publish"),
        ("git push origin main:gh-pages", "publish"),
        ("bash -c 'cd out && gh release create v1'", "publish"),
        ("git push https://github.com/other/repo main", "external"),
        ("gh issue create -R other/repo --title a --body b", "external"),
        ("gh api repos/other/repo/issues -f title=a", "external"),
        ("curl -sXPOST https://hooks.slack.com/services/x", "external"),
        ("curl --json '{}' https://example.com", "external"),
        ("aws s3 mb s3://game", "payment_secret"),
        ("gh auth token", "payment_secret"),
        ("cat ./.env", "payment_secret"),
    ],
)
def test_each_kind_in_the_table_is_stopped(at, command, kind):
    assert _type(at(KIDS), command) is not None
    assert contracts.load_json("beginner/outbound.json")["kinds"][kind] in _questions()[0]["operation"]["kinds"]


@pytest.mark.parametrize(
    "command",
    [
        "git push -u origin work",
        "git -C sub push origin main",
        "git push",
        "git branch -d merged",
        "gh pr create --title a --body b",
        "gh issue comment 1 -R owner/repo --body b",
        "gh api repos/owner/repo/issues",
        "gh api graphql -f query='query { viewer { login } }'",
        "curl https://example.com/data.json",
        "curl -d a=1 http://localhost:3000/score",
        "npm run build",
        "npx vercel dev",
        "cat .env.example",
        "echo gh repo edit --visibility public",
    ],
)
def test_ordinary_work_is_not_stopped(at, command):
    assert _type(at(KIDS), command) is None


@pytest.mark.parametrize(
    ("tool", "stopped"),
    [
        ("mcp__slack__send_message", True),
        ("mcp__plugin_mcp-notion_notion__API-post-page", True),
        ("mcp__slack__list_channels", False),
        ("mcp__nd-factory__create_card", False),
        ("mcp__plugin_mcp-serena_serena__write_memory", False),
        ("Write", False),
    ],
)
def test_tools_that_write_outside_are_stopped(at, tool, stopped):
    payload = sample("claude", "PreToolUse", at(KIDS), tool_name=tool, tool_input={"text": "a"})
    assert (deny_reason(call_entry("claude", "PreToolUse", payload)) is not None) is stopped


def test_an_allowed_operation_passes_once_and_is_asked_again(at, capsys):
    repo = at(KIDS)
    _type(repo, PUBLISH)
    assert _type(repo, PUBLISH) is not None and len(_questions()) == 1  # 回答を待つ間は、質問を増やさない
    _answer(capsys, _questions()[0]["id"], permit.ALLOW)
    assert _type(repo, "gh release create v1") is not None  # 許しは、ほかの操作には効かない
    assert _type(repo, PUBLISH) is None
    assert _type(repo, PUBLISH) is not None
    assert [q["state"] for q in _questions() if PUBLISH in q["question"]] == [files.ANSWERED, files.WAITING]


def test_a_refused_operation_stays_stopped_and_is_asked_again_only_in_another_session(at, capsys):
    repo = at(KIDS)
    _type(repo, PUBLISH)
    _answer(capsys, _questions()[0]["id"], permit.REFUSE)
    assert permit.REFUSE in (_type(repo, PUBLISH) or "")
    assert len(_questions()) == 1
    assert _type(repo, PUBLISH, session_id="another") is not None and len(_questions()) == 2


def test_the_ai_cannot_answer_the_question(at, capsys, monkeypatch):
    repo = at(KIDS)
    _type(repo, PUBLISH)
    monkeypatch.setenv("CLAUDECODE", "1")
    assert _answer(capsys, _questions()[0]["id"], permit.ALLOW)["cause"]["kind"] == "refused"
    assert _type(repo, PUBLISH) is not None


def test_a_secret_value_is_not_kept_in_the_question(at):
    assert _type(at(KIDS), "gh secret set KEY --body my-hidden-value") is not None
    (question,) = _questions()
    assert "my-hidden-value" not in json.dumps(question) and "gh secret set" in question["question"]


def test_an_operation_stopped_by_another_guard_is_not_asked(at):
    assert _type(at(KIDS), f"sleep 600; {PUBLISH}") is not None
    assert _questions() == []


def test_a_push_to_the_remote_in_the_setting_is_not_stopped(at):
    repo = at(KIDS)
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "remote": "mine"}), encoding="utf-8")
    assert _type(repo, "git push mine main") is None
    assert _type(repo, "git push elsewhere main") is not None


@pytest.mark.parametrize("mission", ["", "1"], ids=["開発", "ミッションのセッション"])
def test_a_child_session_asks_the_guardian_and_waits_for_the_permit(at, monkeypatch, capsys, mission):
    """段（kids.stage）だけで止まり、見守る人が許すまで進まず、見守る人のものでない回答は受けない（#7510）。"""
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    monkeypatch.setenv("NDF_MISSION_SESSION", mission)
    repo = at(None, flag=False)
    monkeypatch.chdir(repo)
    assert _type(repo, PUBLISH) is not None
    (question,) = _questions()
    assert question["audience"] == "guardian"
    assert contracts.schema_errors(question, shape.SCHEMA) == []
    assert _answer(capsys, question["id"], "許す")["cause"]["kind"] == "refused"
    assert _type(repo, PUBLISH) is not None  # 回答が無い間は、もう一度実行しても進まない
    assert cli.main(["answer", question["id"], "--option", "許す", "--guardian"]) == 0
    assert _type(repo, PUBLISH) is None


def test_a_mission_session_of_an_adult_is_not_stopped(at, monkeypatch):
    monkeypatch.setenv("NDF_MISSION_SESSION", "1")
    assert _type(at(KIDS), PUBLISH) is None


def test_a_child_session_asks_before_making_a_new_work_and_lets_undoable_work_through(at, monkeypatch):
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    repo = at(None)
    assert _type(repo, "gh repo create game2 --private") is not None
    assert _questions()[0]["operation"]["kinds"] == ["新しい作品を作る"]
    for command in ("git revert HEAD", "git merge work", "gh pr merge 1 --merge", "git push origin main"):
        assert _type(repo, command) is None
