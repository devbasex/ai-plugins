"""claude の起動の引数（full・最小構成・json-schema・権限ごとの Tool）と、権限の外の引数を拒む ClaudeCall。"""

from __future__ import annotations

import json

import pytest

from ndf import identity
from ndf.adapters import claude


MINIMAL_HEAD = ["-p", "--output-format", "json", "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config"]


LISTED = [
    {"id": "ndf@other-market", "enabled": True},
    {"id": "ndf@disabled-market", "enabled": False},
    {"id": "mcp-serena@other-market", "enabled": True},
]


def test_full_args_load_this_plugin_without_settings(tmp_path):
    argv = claude.claude_args(claude.ClaudeCall(system="sys", permission=claude.Permission.FULL), root=tmp_path)

    assert "--settings" not in argv
    assert argv[argv.index("--plugin-dir") + 1] == str(tmp_path)
    assert argv[0] == claude.CLAUDE and "--append-system-prompt" in argv


def test_full_args_default_to_own_root():
    argv = claude.claude_args(claude.ClaudeCall(system="sys", permission=claude.Permission.FULL, session=claude.Session("abc", True)))

    assert argv[argv.index("--plugin-dir") + 1] == str(identity.load().root)
    assert argv[-2:] == ["--resume", "abc"]


def test_minimal_args_stay_minimal_without_plugin_settings():
    no_tools = claude.claude_args(claude.ClaudeCall(system="sys"))
    with_tools = claude.claude_args(
        claude.ClaudeCall(system="sys", permission=claude.Permission.TOOLS, tools="Read,Grep", model="m"), base=("x", "y")
    )

    assert no_tools == ["claude", *MINIMAL_HEAD, "--disable-slash-commands", "--system-prompt", "sys", "--tools", ""]
    assert with_tools[:2] == ["x", "y"] and with_tools[-2:] == ["--model", "m"]
    for argv in (no_tools, with_tools):
        assert "--settings" not in argv and "--plugin-dir" not in argv


@pytest.mark.parametrize("permission", [claude.Permission.TOOLS])
def test_stream_prints_one_line_per_step_with_verbose(permission, tmp_path):
    # #3945: 結果をファイルで受ける担当は逐次の出力で起動し、作業中に標準出力が増える（--verbose が無いと起動できない）
    tools = "Read" if permission is claude.Permission.TOOLS else None
    argv = claude.claude_args(claude.ClaudeCall(system="sys", permission=permission, tools=tools, stream=True), root=tmp_path)
    plain = claude.claude_args(claude.ClaudeCall(system="sys", permission=permission, tools=tools), root=tmp_path)
    at = argv.index("--output-format")
    assert argv[at + 1 : at + 3] == ["stream-json", "--verbose"]
    assert plain[plain.index("--output-format") + 1] == "json" and "--verbose" not in plain


def test_issue_4013_session_args_start_or_continue_a_conversation():
    """#4013: 続ける指定は `--resume <ID>`、新しい会話は `--session-id <ID>`、指定が無ければ空。"""
    assert claude.session_args(claude.Session("abc", True)) == ["--resume", "abc"]
    assert claude.session_args(claude.Session("abc", False)) == ["--session-id", "abc"]
    assert claude.session_args(None) == []


@pytest.mark.parametrize("permission", [claude.Permission.TOOLS, claude.Permission.JUDGE])
@pytest.mark.parametrize("resume", [True, False])
def test_issue_4013_minimal_launch_with_a_session_keeps_the_conversation(permission, resume):
    """#4013: 最小構成に会話の指定を渡すと `--no-session-persistence` を付けず、`--system-prompt` の後ろに会話の引数を置く。"""
    tools = "Read" if permission is claude.Permission.TOOLS else None
    session = claude.Session("abc", resume)
    argv = claude.claude_args(claude.ClaudeCall(system="sys", permission=permission, tools=tools, session=session))
    assert "--no-session-persistence" not in argv
    at = argv.index("--system-prompt")
    assert argv[at : at + 4] == ["--system-prompt", "sys", *claude.session_args(session)]


def test_issue_4013_minimal_args_without_a_session_are_unchanged():
    """#4013: 会話の指定を渡さない最小構成の引数は今のまま（`--no-session-persistence` つき・会話の引数なし）。"""
    assert claude.minimal_args("sys") == [*MINIMAL_HEAD, "--disable-slash-commands", "--system-prompt", "sys"]
    assert claude.minimal_args("sys", session=None) == claude.minimal_args("sys")


def test_json_schema_is_passed_as_json():
    argv = claude.claude_args(claude.ClaudeCall(system="sys", json_schema={"type": "object"}))

    assert json.loads(argv[argv.index("--json-schema") + 1]) == {"type": "object"}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"permission": claude.Permission.TOOLS},
        {"permission": claude.Permission.JUDGE, "tools": "Read"},
        {"permission": claude.Permission.FULL, "tools": "Read"},
    ],
)
def test_call_refuses_tools_outside_their_permission(kwargs):
    with pytest.raises(ValueError):
        claude.ClaudeCall(system="sys", **kwargs)


def test_plugin_args_load_only_the_given_root(tmp_path):
    assert claude.plugin_args(tmp_path) == ["--plugin-dir", str(tmp_path)]


class _Done:
    def __init__(self, code: int, out: str) -> None:
        self.returncode, self.stdout = code, out


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        (lambda *a, **k: _Done(0, json.dumps(LISTED)), LISTED),
        (lambda *a, **k: _Done(0, "[]"), []),
        (lambda *a, **k: _Done(1, ""), None),
        (lambda *a, **k: _Done(0, "not json"), None),
        (lambda *a, **k: _Done(0, json.dumps([{"name": "x"}])), None),
    ],
)
def test_list_plugins_reads_the_cli_json(run, expected):
    assert claude.list_plugins(run) == expected


def test_list_plugins_gives_up_on_launch_failure_and_timeout():
    def missing(*a, **k):
        raise FileNotFoundError("claude")

    def slow(*a, **k):
        raise claude.subprocess.TimeoutExpired("claude", 1)

    assert claude.list_plugins(missing) is None
    assert claude.list_plugins(slow) is None


def test_list_plugins_runs_in_the_given_cwd(tmp_path):
    got = []

    def run(*a, **k):
        got.append(k.get("cwd"))
        return _Done(0, "[]")

    assert claude.list_plugins(run, cwd=tmp_path) == []
    assert got == [tmp_path]


# ---------------------------------------------------------------- #3955: 読める場所を限った読むだけの起動


def test_issue_3955_readable_places_restrict_the_launch(tmp_path):
    """読める場所を渡すと `--restricted`・`--add-dir`・`dontAsk` を組み、`acceptEdits` を使わない。Tool の値は名前だけ。渡さなければ
    今の引数のまま。`ClaudeCall` を通しても同じで、読める場所は Tool を限った起動（`Permission.TOOLS`）にしか渡せない。"""
    place = tmp_path / "review-input-x"
    got = claude.permission_args(claude.Permission.TOOLS, "Read,Grep,Glob", (place,))
    assert got == [
        "--tools", "Read,Grep,Glob", "--allowed-tools", "Read,Grep,Glob",
        "--restricted", "--add-dir", str(place), "--permission-mode", "dontAsk",
    ]  # fmt: skip
    assert "acceptEdits" not in got
    assert claude.permission_args(claude.Permission.TOOLS, "Read") == [
        "--tools", "Read", "--allowed-tools", "Read", "--permission-mode", "acceptEdits",
    ]  # fmt: skip
    argv = claude.claude_args(claude.ClaudeCall(system="s", permission=claude.Permission.TOOLS, tools="Read", readable=(tmp_path,)))
    assert argv[argv.index("--add-dir") + 1] == str(tmp_path) and argv[-2:] == ["--permission-mode", "dontAsk"]
    with pytest.raises(ValueError):
        claude.ClaudeCall(system="s", readable=(tmp_path,))


def test_issue_7674_allowed_is_passed_apart_from_the_loaded_tools(tmp_path):
    """読み込む Tool の名前と、許す指定を分けて渡せる。許していない操作を断る起動（読める場所を限った起動）でなければ渡せない。"""
    tools, allowed = "Bash,Read", "Bash(ndf issues:*),Read"
    call = claude.ClaudeCall("s", claude.Permission.TOOLS, tools, allowed, readable=(tmp_path,))
    argv = claude.claude_args(call)
    assert (argv[argv.index("--tools") + 1], argv[argv.index("--allowed-tools") + 1]) == (tools, allowed)
    assert argv[-2:] == ["--permission-mode", "dontAsk"]
    for given in ({"allowed": allowed}, {"allowed": "", "readable": (tmp_path,)}):
        with pytest.raises(ValueError):
            claude.ClaudeCall("s", claude.Permission.TOOLS, tools, **given)


# ---------------------------------------------------------------- #1959: full の起動を承認した Tool と MCP に絞る


@pytest.mark.parametrize("resume", [True, False])
def test_issue_1959_full_launch_keeps_the_user_settings_and_loads_only_the_listed_tools(tmp_path, monkeypatch, resume):
    """#1959: full の起動は利用者の設定を読み（`--setting-sources` を付けない）、読み込む Tool を 16 個に絞り、同梱の 13 個を 1 件 1 引数で
    尋ねずに許し、環境の MCP を読まない（`--strict-mcp-config`）。会話の指定は最後に置く。Skill・サブエージェント・編集の Tool は残る。"""
    session = claude.Session("abc", resume)
    argv = claude.claude_args(claude.ClaudeCall(system="sys", permission=claude.Permission.FULL, session=session), root=tmp_path)

    assert "--setting-sources" not in argv and "--mcp-config" not in argv
    allowed = claude.FULL_TOOLS.split(",")
    loaded = claude.LOAD_TOOLS.split(",")
    assert len(allowed) == 13 and len(loaded) == 16 and {"Skill", "Agent", "Edit", "Write"} <= set(allowed) <= set(loaded)
    assert argv[1:6] == [*claude.PRINT_JSON, "--permission-mode", "acceptEdits"]
    assert argv[6:8] == ["--tools", claude.LOAD_TOOLS]
    assert argv[8 : 9 + len(allowed)] == ["--allowed-tools", *allowed]
    assert argv[9 + len(allowed)] == "--strict-mcp-config"
    assert argv[-4:] == ["--append-system-prompt", "sys", *claude.session_args(session)]


# ---------------------------------------------------------------- #2912: CLI が拒む最上位の `$schema`


def test_issue_2912_json_schema_drops_the_top_level_dialect_for_the_cli():
    """CLI 2.1.332 は最上位の `$schema`（draft 2020-12）を持つスキーマを拒む。渡すときだけ外し、`$id` と中身は残す。
    元の dict は変えない（`llm` の jsonschema の確かめは同じ dict を使う）。"""
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "x.schema.json", "type": "object"}
    args = claude.claude_args(claude.ClaudeCall(system="sys", json_schema=schema))
    sent = json.loads(args[args.index("--json-schema") + 1])
    assert sent == {"$id": "x.schema.json", "type": "object"}
    assert "$schema" in schema
