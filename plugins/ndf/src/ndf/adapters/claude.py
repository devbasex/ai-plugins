"""`claude -p` の起動の引数と回答の読み取り（#1142 の AD3）。

起動の権限は `Permission` の 3 つだけで、権限ごとの引数は `permission_args` の 1 か所が持つ（#3364）。
判断の呼び出しは Tool を使わせず、Tool を許す起動も許可のモードは acceptEdits までで、許可を飛ばす
フラグ（`--dangerously-skip-permissions`・`bypassPermissions`）を使わない。

Skill を回す `full` の起動は、`--plugin-dir` でこのプラグインを読む（`plugin_args`）。起動のスクリプトはサブコマンド
`launch-args` で同じ値を読む。利用者の設定ファイルは書き換えない。

起動の前に、学習に使わない設定のスナップショット（`training.refusal`）を読み、重い起動のスロット（`launch_slot.held`）を取る（#3391・#3368。前置きは `launch_slot.gate` が持つ）。

中継の子から継いだ起動先（中継の子の会話の ID `NDF_RELAY_SESSION` のある環境の `NDF_CLAUDE_ACCOUNT`）があれば、起動の前に中継の確かめ（`begin`）を当て、上限に当たったら
替え先で 1 回だけ打ち直す（`retry`。#3604 #3864 の U12）。`agents.run_agent` で起動する claude にも同じ確かめを当てる（`plan_claude.agent_account`。#6653）。確かめの本体は `ndf.domains.relay.plan_claude` にあり、下の層の
このモジュールは読めないので、一番上のエントリポイントが `set_relay_checks` で差し込む。差し込まれていなければ確かめを当てない。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional, Protocol, Sequence, Union

from ndf import identity, process_group
from ndf.adapters import claude_gate, claude_precheck, cli_floor, launch_slot, transcript
from ndf.adapters.agents import ai_child_env, claude_body, claude_denials, credit_low, spend_limit, usage_limit
from ndf.adapters.http import connection_lost
from ndf.adapters.run_log import child_process_env
from ndf.contracts import facts, limits
from ndf.values import CLAUDE_COST_KEY

CLAUDE = facts.value("runtimes", "claude", "executable")
# 導入済みのプラグインの一覧を読む時間の上限の方針（contracts/limits/）
PLUGIN_LIST = "claude-plugins.list"
# full の起動で許す Tool
FULL_TOOLS = "Read,Edit,Write,Bash,Grep,Glob,Skill,Agent,Monitor,SendMessage,ToolSearch,WebFetch,WebSearch"
# full の起動で読み込む組み込みの Tool。許す 13 個に、工程の中で使う 3 個を足す（#1959 の決定 5）
LOAD_TOOLS = FULL_TOOLS + ",TaskStop,NotebookEdit,ListAgents"
# 環境の MCP を読まない引数（#1959 の決定 1）
STRICT_MCP = "--strict-mcp-config"
# 起動の頭（質問を 1 回渡し、回答を JSON で受ける）
PRINT_JSON = ["-p", "--output-format", "json"]
# 逐次の起動の頭（1 歩ごとに 1 行の JSON を出す。stream-json は --verbose が無いと起動できない。#3945）
PRINT_STREAM = ["-p", "--output-format", "stream-json", "--verbose"]
# Tool を許す起動の許可のモード
ACCEPT_EDITS = ["--permission-mode", "acceptEdits"]
# 読める場所を限った起動の許可のモード（事前に許していない操作を尋ねずに断る。#3955）と、作業ディレクトリへ閉じ込める引数
DONT_ASK = ["--permission-mode", "dontAsk"]
RESTRICTED = "--restricted"
# 続けようとした会話が無いときに claude が出す文言（2026-11-21 に claude 2.1.330 で確かめた。#4013）
NO_CONVERSATION = "No conversation found with session ID"
# 会話の文脈が上限を超えて、claude が要求を送れなかったときの文言（2026-12-21 に nd-factory#1597 の `ndf run` で確かめた。#6917）
PROMPT_TOO_LONG = "Prompt is too long"
# 結果の行の 1 回の呼び出しで文脈に入ったトークンの項目
CONTEXT_FIELDS = transcript.USAGE_KEYS
# 主モデルを選ぶときに足すトークンの項目（`modelUsage` のモデルごとの値）
MODEL_TOKEN_FIELDS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
# API キーの子（`key:<名前>` と API キーの設定の従量の接続）にキーを渡せる起動の形（`launch_form` の値）。別冊
# 中継の従量の接続と API キーの確定仕様の「最初の払い出しまで送らない」: 標準入力の終わりを待たずに NDF の helper を呼ぶ形だけを置く。
# U11a の実機の確かめ（PR #4086。Claude Code 2.1.330）で json・stream・min-json・min-stream の 4 形はどれも、標準入力を読み終えるか
# 3 秒待ち切るまで helper を呼ばなかったので、置く形は無い（キーの子の claude -p は `key_gate` で起動しない）
KEY_FORMS: frozenset[str] = frozenset()
# モデルを理由にした拒否の結果の JSON の値（#2944。2026-11-26・27 に Claude Code 2.1.332 を無いモデル名で起動して確かめた）
REFUSED_STATUS = 404
REFUSED_TOKENS = (*transcript.USAGE_KEYS, "output_tokens")


class Permission(StrEnum):
    """`claude -p` の起動の権限。

    - `judge`: 判断の呼び出し。最小構成で Tool を使わせない
    - `tools`: 最小構成で、渡した Tool だけを許して編集を受ける（acceptEdits）
    - `full`: Skill を回す起動。設定・プラグイン・hook をそのまま読み、`LOAD_TOOLS` の組み込みの Tool だけを読み込み、`FULL_TOOLS` を
      許して編集を受ける。環境の MCP は読まない（#1959）
    """

    JUDGE = "judge"
    TOOLS = "tools"
    FULL = "full"


# `claude -p` の 1 回が回答を返せなかった理由のうち、打ち直しても直らないもの（#3394）。語彙・意味・呼び手ごとの停止理由は表が持つ
# （members の名前は id の大文字）
FAILURES = "claude-failures"
Failure = StrEnum("Failure", [(i.upper(), i) for i in facts.ids(FAILURES)])


class Session(NamedTuple):
    """1 回の起動が使う会話の ID と、その会話を続けるか（偽なら新しく始める。#4013）。"""

    id: str
    resume: bool


@dataclass(frozen=True)
class ClaudeCall:
    """`claude -p` の 1 回の起動の中身。

    `permission` は起動の権限（`Permission`）。`tools` は `tools` の権限で読み込む Tool で、ほかの権限では渡さない。`allowed` はそのうち
    尋ねずに使ってよい指定（`Bash(ndf issues:*)` など）で、None なら `tools` のすべてを許す。許していない操作を断る起動でないと絞れないので、
    `readable` と共に渡す（#7674）。
    `session` は会話の指定（None なら最小構成は会話を残さない。#4013）。`json_schema` は回答を縛るスキーマ。`stream` は標準出力を 1 歩ごとの
    行にする（結果をファイルで受け、標準出力を読まない担当だけが使う。無進捗の監視が作業中の担当を止まりと誤らない。#3945）。
    `readable` は作業ディレクトリのほかに読める場所で、`tools` の権限でだけ渡す。渡すと読める場所を限った起動になる（#3955）。
    `model`・`effort` は選んだ値で、None なら引数を足さない（#2944）。
    `settings` は最小構成の起動に `--settings` で足す設定（`ndf run` の AI の Bash の前の hook。#6374）で、None なら足さない。
    """

    system: str
    permission: Permission = Permission.JUDGE
    tools: Optional[str] = None
    allowed: Optional[str] = None
    session: Optional[Session] = None
    json_schema: Optional[dict] = None
    model: Optional[str] = None
    effort: Optional[str] = None
    stream: bool = False
    readable: tuple[Path, ...] = ()
    settings: Optional[dict] = None

    def __post_init__(self) -> None:
        if (self.permission is Permission.TOOLS) != bool(self.tools):
            raise ValueError(f"tools は権限 {Permission.TOOLS} のときだけ、空でなく渡す（権限 {self.permission}）")
        if self.readable and self.permission is not Permission.TOOLS:
            raise ValueError(f"readable は権限 {Permission.TOOLS} のときだけ渡す（権限 {self.permission}）")
        if self.allowed is not None and not (self.allowed and self.readable):
            raise ValueError("allowed は、空でなく、readable と共に渡す")


class Ran(NamedTuple):
    """`claude plugin` を 1 回打った結果。起動できない・時間切れは `code` が None で、`error` が理由を持つ。"""

    code: Optional[int]
    stdout: str
    error: str


def run_plugin(
    args: Sequence[str],
    timeout: float,
    env: Mapping[str, str],
    cwd: Path,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> Ran:
    """`claude plugin <args>` を標準入力なしで `cwd`・`env` で 1 回打つ（project・local のスコープは作業ディレクトリで決まる）。

    起動できない・時間切れ・下限より古い claude は例外を上げずに `Ran(None, "", <理由>)` を返す。理由に導入先のパスを含めない（下限の理由は claude の実行ファイルのパスだけを持つ）。
    """
    argv = [CLAUDE, "plugin", *args]
    try:
        cli_floor.require("claude", CLAUDE, env, cwd)
    except cli_floor.TooOld as exc:
        return Ran(None, "", str(exc))
    try:
        done = run(argv, capture_output=True, text=True, timeout=timeout, check=False, cwd=cwd, env=dict(env), stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:  # 時間切れは呼び出し元が失敗として扱う
        return Ran(None, "", f"{timeout:g} 秒で終わらない")
    except (OSError, subprocess.SubprocessError) as exc:  # 起動できなければ呼び出し元が失敗として扱う
        return Ran(None, "", f"起動できない: {type(exc).__name__}")
    return Ran(done.returncode, done.stdout, "")


def list_plugins(
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    cwd: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[list[dict[str, Any]]]:
    """`cwd`（省けばこのプロセスの場所）での `claude plugin list --json` の要素の並び。起動できない・失敗・時間切れ・形の違いは `None`。

    一覧はプロジェクトの設定で変わるため、これから起動する `claude` と同じ `cwd` で読む。`env` を省けばこのプロセスの環境で打つ。
    """
    argv = [CLAUDE, "plugin", "list", "--json"]
    child_env = None if env is None else dict(env)
    try:
        cli_floor.require("claude", CLAUDE, child_env, cwd)
        done = run(argv, capture_output=True, text=True, timeout=limits.seconds(PLUGIN_LIST), check=False, cwd=cwd, env=child_env)
    except (OSError, subprocess.SubprocessError, cli_floor.TooOld):  # noqa: NDF401 外部コマンド: 読めなければ外さずに起動する（#3617 の決定 8。古い claude は起動の側の比べが止める）
        return None
    return _parse_listed(done.stdout) if done.returncode == 0 else None


def _parse_listed(stdout: str) -> Optional[list[dict[str, Any]]]:
    """`claude plugin list --json` の標準出力の要素の並び。JSON でない・`id` が文字列の辞書の並びでないものは `None`。"""
    try:
        listed = json.loads(stdout)
    except ValueError:  # noqa: NDF401 外部コマンド: JSON でなければ読めなかったとして扱う
        return None
    if not isinstance(listed, list) or not all(isinstance(e, dict) and isinstance(e.get("id"), str) for e in listed):
        return None
    return listed


def is_ndf(entry: Mapping[str, Any]) -> bool:
    """有効な `ndf@<マーケットプレイス>` の導入の行か（`scope` と `installPath` が文字列）。"""
    plugin_id = entry.get("id")
    return (
        entry.get("enabled") is True
        and isinstance(plugin_id, str)
        and plugin_id.startswith(f"{identity.FINAL_NAME}@")
        and isinstance(entry.get("scope"), str)
        and isinstance(entry.get("installPath"), str)
    )


def install_root(entry: Mapping[str, Any]) -> Path:
    """有効な NDF の導入の行（`is_ndf`）の導入先（プラグインの根）。"""
    return Path(entry["installPath"])


def marketplace_of(plugin_id: str) -> str:
    """登録の ID（`<名前>@<マーケットプレイス>`）のマーケットプレイス名（最初の `@` の後ろ）。"""
    return plugin_id.split("@", 1)[1]


def tag_pinned(entry: Mapping[str, Any]) -> bool:
    """有効な NDF の導入の行（`is_ndf`）が、取得元のマーケットプレイスに指定した Git のタグ `ndf--v<バージョン>` のバージョンか（#7450）。

    指定は、導入のキャッシュ（`<保存先>/cache/<マーケットプレイス>/ndf/<バージョン>`）と同じ保存先の `known_marketplaces.json` の
    `source.ref` から読む。読めない・指定が無い・指定がほかのタグかブランチなら偽。
    """
    known = install_root(entry).parents[3] / "known_marketplaces.json"
    try:
        ref = json.loads(known.read_text(encoding="utf-8"))[marketplace_of(entry["id"])]["source"]["ref"]
    except (OSError, ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 指定を読めなければ、指定の無い導入として扱う
        return False
    return ref == f"{identity.FINAL_NAME}--v{entry.get('version')}"


def same_cache_rows(
    listed: Sequence[Mapping[str, Any]], root: Path, version: Optional[str], environ: Mapping[str, str]
) -> list[Mapping[str, Any]]:
    """有効な NDF の行のうち、根 `root` と同じキャッシュ・同じマーケットプレイスのバージョンのディレクトリを指す行（一覧の順）。

    根が起動時のバージョン `version` の名前のディレクトリでなければ空（`--plugin-dir` の開発のチェックアウトを外す。#3909）。
    キャッシュの根は一覧を読んだ環境 `environ` の `CLAUDE_CONFIG_DIR`（無ければ `~/.claude`）の `plugins/cache`。
    ファイルを読まないので、根が消えた後も起動時の所属で選べる。
    """
    mine = root.resolve()
    if version is None or mine.name != version:
        return []
    cache = (identity.claude_config_root(environ) / "plugins" / "cache").resolve()
    hits = []
    for entry in listed:
        if not is_ndf(entry):
            continue
        install_parent = Path(entry["installPath"]).resolve().parent
        market = marketplace_of(entry["id"])
        if install_parent == mine.parent and install_parent.name == identity.FINAL_NAME and install_parent.parent == cache / market:
            hits.append(entry)
    return hits


def plugin_args(root: Path) -> list[str]:
    """`root` のプラグインを読む `claude` の引数。"""
    return ["--plugin-dir", str(root)]


def session_args(session: Optional[Session]) -> list[str]:
    """会話の指定の引数。None は空、続けるなら `--resume <ID>`、新しく始めるなら `--session-id <ID>`（#4013）。"""
    if session is None:
        return []
    return ["--resume" if session.resume else "--session-id", session.id]


def retry_session_id(session_id: str) -> str:
    """替え先で実行し直す起動に渡す新しい会話の ID。元の ID から決まるので、記録を消す呼び手も同じ ID を求められる（#6474）。"""
    return str(uuid.uuid5(uuid.NAMESPACE_OID, session_id))


def _retry_argv(argv: Sequence[str]) -> list[str]:
    """実行し直しの起動引数。新しく始める会話（`--session-id <ID>`）は `retry_session_id` へ付け替える。

    1 回目の起動が会話の記録を作った後なので、同じ ID の 2 回目は「Session ID … is already in use」で落ちる（#6474）。"""
    got = list(argv)
    for at in range(len(got) - 1):
        if got[at] == "--session-id":
            got[at + 1] = retry_session_id(got[at + 1])
    return got


def minimal_args(system: str, stream: bool = False, session: Optional[Session] = None) -> list[str]:
    """最小構成（設定・MCP・スラッシュコマンドを読まない）の `claude -p` の引数。`stream` なら逐次の出力。

    `session` が None なら会話を残さない（`--no-session-persistence`）。指定があれば付けずに会話の引数を足す（#4013）。
    """
    keep = [] if session is not None else ["--no-session-persistence"]
    head = [*(PRINT_STREAM if stream else PRINT_JSON), *keep, "--setting-sources", "", "--strict-mcp-config"]
    return head + ["--disable-slash-commands", "--system-prompt", system, *session_args(session)]


def permission_args(
    permission: Permission, tools: Optional[str] = None, readable: Sequence[Path] = (), allowed: Optional[str] = None
) -> list[str]:
    """権限ごとの、使える Tool と許可のモードの引数。権限の引数はここだけが持つ。

    `readable` が空でなければ、Tool をその場所と作業ディレクトリへ閉じ込め（`--restricted`・`--add-dir`）、許していない操作を
    断る（`dontAsk`）。このとき `allowed` があれば、`tools` を読み込んだうえで、`allowed` の指定だけを許す（#7674）。値を 1 つだけ取る `--permission-mode` を最後に置き、後ろのリクエストを `--add-dir` の値と読ませない（#3955）。
    `full` の引数は `_full_permission`。"""
    if permission is Permission.FULL:
        return _full_permission()
    if permission is Permission.TOOLS:
        if not tools:
            raise ValueError(f"権限 {Permission.TOOLS} は許す Tool を要る")
        if readable:
            places = [a for p in readable for a in ("--add-dir", str(p))]
            return ["--tools", tools, "--allowed-tools", tools if allowed is None else allowed, RESTRICTED, *places, *DONT_ASK]
        return ["--tools", tools, "--allowed-tools", tools, *ACCEPT_EDITS]
    return ["--tools", ""]


def _full_permission() -> list[str]:
    """full の起動の Tool と MCP の引数（#1959）。読み込む Tool（`--tools`）は `LOAD_TOOLS`、尋ねずに使ってよい指定
    （`--allowed-tools`）は `FULL_TOOLS`。`--strict-mcp-config` で環境の MCP を読まない。"""
    return [*ACCEPT_EDITS, "--tools", LOAD_TOOLS, "--allowed-tools", *FULL_TOOLS.split(","), STRICT_MCP]


def _print_head(stream: bool) -> list[str]:
    """`-p` の出力の形の引数。`stream` なら逐次（stream-json）、でなければ 1 回の JSON。"""
    return list(PRINT_STREAM if stream else PRINT_JSON)


def _full_args(call: ClaudeCall, root: Path) -> list[str]:
    args = [*_print_head(call.stream), *permission_args(Permission.FULL)]
    args += plugin_args(root) + ["--append-system-prompt", call.system]
    return args + session_args(call.session)


def claude_args(call: ClaudeCall, root: Optional[Path] = None, base: Sequence[str] = (CLAUDE,)) -> list[str]:
    """起動の引数。`root` は full で読むプラグインの根（省けば自分の根）。`base` は起動のコマンド。"""
    if call.permission is Permission.FULL:
        args = _full_args(call, root if root is not None else identity.load().root)
    else:
        args = minimal_args(call.system, call.stream, call.session) + permission_args(
            call.permission, call.tools, call.readable, call.allowed
        )
        if call.settings is not None:
            args += ["--settings", json.dumps(call.settings, ensure_ascii=False)]
    if call.json_schema is not None:
        # CLI（2.1.332 で実測）は最上位の `$schema` を解決できずに拒むので、渡すときだけ外す（#2912）
        sent = {k: v for k, v in call.json_schema.items() if k != "$schema"}
        args += ["--json-schema", json.dumps(sent, ensure_ascii=False)]
    if call.model:
        args += ["--model", call.model]
    if call.effort:
        args += ["--effort", call.effort]
    return [*base, *args]


def launch_form(argv: Sequence[str]) -> Optional[str]:
    """`call_claude` の起動の形（`json`・`stream`、最小構成なら `min-json`・`min-stream`）。どれでもなければ None。"""
    words = list(argv[1:])
    head = "stream" if words[: len(PRINT_STREAM)] == PRINT_STREAM else "json" if words[: len(PRINT_JSON)] == PRINT_JSON else None
    if head is None:
        return None
    minimal = any(w == "--setting-sources" and words[i + 1 : i + 2] == [""] for i, w in enumerate(words))
    return f"min-{head}" if minimal else head


def _nothing(_launched: bool) -> None:
    return None


class AccountRun(NamedTuple):
    """中継の確かめに通った起動（`ndf.domains.relay.plan_claude` が作る）。`env`・`argv` は最終の環境と起動引数。

    `gate` があれば関所（`gate(argv, 開ける読み口, 知らせの書き口)` の起動引数）で起動し、開ける前に `attach(子の pid)` を打つ
    （理由の符号が返れば子を止めて起動しない）。`end(起動したか)` は終わった後（失敗・例外・期限切れでも）に 1 回だけ打つ。
    `recheck` があればスロットを取った後の起動の直前に打ち、1 行が返れば起動せずに `Failure.REFUSED` で返す（認証の上書きと従量の実効値の確かめ直し）。
    """

    env: dict[str, str]
    argv: list[str]
    gate: Optional[Callable[[Sequence[str], int, int], list[str]]] = None
    attach: Optional[Callable[[int], Optional[str]]] = None
    end: Callable[[bool], None] = _nothing
    recheck: Optional[Callable[[], Optional[str]]] = None


class AccountRefused(NamedTuple):
    """中継の確かめで起動しない理由（`failure` と、値を含まない 1 行）。"""

    failure: Failure
    detail: str


class RelayChecks(Protocol):
    """中継の起動先を継いだ `claude -p` の確かめ（`ndf.domains.relay.plan_claude` が満たす）。`keys` は起動の形がキーを渡せるか。"""

    def begin(self, argv: list[str], env: Mapping[str, str], cwd: Path, keys: bool) -> Union[AccountRun, AccountRefused]: ...

    def retry(self, argv: list[str], env: Mapping[str, str], cwd: Path, keys: bool) -> Optional[AccountRun]: ...


# 差し込まれた中継の確かめ。None なら確かめを当てない（エントリポイントを通らない呼び出しとテスト）
relay_checks: Optional[RelayChecks] = None


def set_relay_checks(checks: Optional[RelayChecks]) -> None:
    """中継の確かめを差し込む（一番上のエントリポイントが起動時に 1 回呼ぶ）。"""
    global relay_checks
    relay_checks = checks


class LaunchRecorder(Protocol):
    """起動した子 1 つの使用量の行と、割り付け ID の効果指標（#2944）を書く処理（`ndf.domains.records.usage` が満たす。#1959 の決定 6）。"""

    def record_cli(self, usage: Any, meta: Mapping[str, Any]) -> Any: ...

    def record_outcome(self, assign_id: str, quality: Optional[float], detail: Mapping[str, Any]) -> Any: ...


# 差し込まれた使用量ログの書き込み処理。None なら書かない（エントリポイントを通らない呼び出しとテスト）
launch_recorder: Optional[LaunchRecorder] = None


def set_launch_recorder(recorder: Optional[LaunchRecorder]) -> None:
    """使用量ログの書き込み処理を差し込む（一番上のエントリポイントが起動時に 1 回呼ぶ）。"""
    global launch_recorder
    launch_recorder = recorder


class ClaudeReply(NamedTuple):
    """`claude -p --output-format json` の 1 回の回答。`answer` は縛った回答（`structured_output`）か本文の JSON。

    `failure` は打ち直しても直らない失敗の理由（`Failure`）。None の失敗（誤りで終えた・出力が JSON でない）は打ち直せば直りうる。
    使用量ログの行の元（#1959 の決定 6）: `session_id`・`usage`・`model_usage`（結果の `modelUsage`）・`session_cost_usd`
    （結果の `total_cost_usd`）は結果の JSON の値で、読めなければ None。`usage` は起動 1 回分、`model_usage` と
    `session_cost_usd` は会話の累計である（2026-11-27 に Claude Code 2.1.332 で同じ会話を 2 回再開して測った）。
    `launched` は子プロセスを起動できたか（スロット・下限で止まった起動と、起動に失敗した起動は偽）、
    `launched_at`・`seconds` は起動した時刻（UTC）とかかった秒。`denials` は結果の `permission_denials` の要素（辞書だけ）。
    `unreached` は AI の API に接続できずに失敗したか（API が返した誤り・認証の失敗・利用上限は偽。#7640）。
    `turns` は結果の `num_turns`（起動 1 回分の応答の回数。会話を続けても累計にならない。2026-12-25 に Claude Code 2.1.358 で確かめた）。
    `account` は中継の確かめを当てた起動の起動先の名前（替え先で実行し直したら替え先。確かめを当てない起動は None。#5857）。
    """

    ok: bool
    answer: Any
    raw: str
    cost: float
    error: Optional[str] = None
    failure: Optional[Failure] = None
    session_id: Optional[str] = None
    usage: Optional[Mapping[str, Any]] = None
    model_usage: Optional[Mapping[str, Any]] = None
    session_cost_usd: Optional[float] = None
    launched: bool = False
    launched_at: Optional[str] = None
    seconds: Optional[float] = None
    denials: tuple[dict[str, Any], ...] = ()
    account: Optional[str] = None
    turns: Optional[int] = None
    unreached: bool = False

    @classmethod
    def failed(cls, raw: str, error: str, cost: float = 0.0, failure: Optional[Failure] = None) -> "ClaudeReply":
        """`ok` が偽で回答を持たない回答。"""
        return cls(False, None, raw, cost, error, failure)


def result_line(text: str) -> Optional[dict[str, Any]]:
    """出力の最後の行が `type: result` の JSON のオブジェクトならそれ、ほかは None（#4013）。

    行は LF だけで割る（`splitlines()` は本文の U+2028・U+2029 でも割る）。末尾の空白を落としてから最後の行を読む。
    """
    last = text.rstrip().rsplit("\n", 1)[-1]
    try:
        found = json.loads(last)
    except json.JSONDecodeError:  # noqa: NDF401 外部コマンド: 途中で止まった修正担当の出力・空の出力は結果の行を持たない
        return None
    return found if isinstance(found, dict) and found.get("type") == "result" else None


def _int(value: Any) -> Optional[int]:  # 真偽値でない整数ならその値、ほかは None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def context_tokens(result: Optional[Mapping[str, Any]]) -> Optional[int]:
    """結果の行の `usage.iterations` の最後の要素の、文脈に入ったトークンの和。読めなければ None（#4013）。"""
    usage = result.get("usage") if isinstance(result, Mapping) else None
    steps = usage.get("iterations") if isinstance(usage, Mapping) else None
    if not isinstance(steps, list) or not steps or not isinstance(steps[-1], Mapping):
        return None
    found = [_int(steps[-1].get(k)) for k in CONTEXT_FIELDS]
    values = [v for v in found if v is not None]
    return sum(values) if len(values) == len(found) else None


def _count(value: Any) -> int:  # 整数ならその値、ほか（無い・整数でない）は 0 と数える
    found = _int(value)
    return 0 if found is None else found


def _model_tokens(row: Mapping[str, Any]) -> int:
    """`modelUsage` の 1 モデルのトークンの和（整数でない値は 0 と数える）。"""
    return sum(_count(row.get(k)) for k in MODEL_TOKEN_FIELDS)


def main_model(models: Mapping[str, Any]) -> Optional[tuple[str, Mapping[str, Any]]]:
    """`modelUsage` の主モデル（トークンの和が最も大きく、同じなら窓の小さい方）の名前と値。無いか空なら None（#1959・#4013）。"""
    rows = ((name, row) for name, row in models.items() if isinstance(row, Mapping))
    return max(rows, key=lambda nr: (_model_tokens(nr[1]), -_count(nr[1].get("contextWindow"))), default=None)


def conversation_missing(out_text: str, err_text: str) -> bool:
    """続けようとした会話が無いと claude が告げたか（結果の行の `errors` の文字列か標準エラーに `NO_CONVERSATION`。#4013）。"""
    result = result_line(out_text)
    errors = result.get("errors") if result is not None else None
    said = [e for e in errors if isinstance(e, str)] if isinstance(errors, list) else []
    return NO_CONVERSATION in err_text or any(NO_CONVERSATION in e for e in said)


def _limit_hit(payload: dict, text: str) -> bool:
    """claude の結果の JSON が利用上限（`api_error_status` 429 か、上限の行か、API キーの組織の支出の上限）を告げているか。"""
    return payload.get("api_error_status") == 429 or _limit_text(text)


def _limit_text(text: str) -> bool:
    return usage_limit(text) is not None or spend_limit(text)


def _total_cost(payload: Mapping[str, Any]) -> Optional[float]:  # 結果の `total_cost_usd` が真偽値でない数値ならその値、ほかは None
    spent = payload.get(CLAUDE_COST_KEY)
    return float(spent) if isinstance(spent, (int, float)) and not isinstance(spent, bool) else None


def parse_reply(stdout: str) -> ClaudeReply:
    payload = _payload(stdout)
    if isinstance(payload, ClaudeReply):
        return payload
    spent = _total_cost(payload)
    cost = 0.0 if spent is None else spent
    text = claude_body(payload, stdout)
    reply = _error_reply(payload, text, cost) if payload.get("is_error") else _answer_reply(payload, text, cost)
    return _with_usage(reply, payload)


def _with_usage(reply: ClaudeReply, payload: Mapping[str, Any]) -> ClaudeReply:
    """回答に、使用量ログの行の元になる結果の値を持たせる。形の違う値は None にする（#1959）。"""
    sid, usage, models = (payload.get(k) for k in ("session_id", "usage", "modelUsage"))
    return reply._replace(
        denials=claude_denials(payload),
        session_id=sid if isinstance(sid, str) and sid else None,
        usage=usage if isinstance(usage, Mapping) else None,
        model_usage=models if isinstance(models, Mapping) else None,
        session_cost_usd=_total_cost(payload),
        turns=_int(payload.get("num_turns")),
    )


def launch_meta(name: str, repo: Optional[str] = None) -> dict[str, Any]:
    """使用量ログの行の工程の欄。`name` は工程の名前（作業種別か Skill の名前）、`repo` は呼び出し元が解決済みのリポジトリの識別子（`repo_ident.repo_digest` の値）。

    `repo` を得るためだけに git を起動しない（起動 1 回ごとに git のプロセスが増えるため）。解決済みの値が無ければ欄を省く。
    プランの実行の子なら、プランの実行の id・ステップの id・何回目かを環境変数から足す（#1959 の「子へ渡す環境変数」）。
    無い値と、整数でない回数は欄を省く。
    """
    meta: dict[str, Any] = {"name": name}
    if repo:
        meta["repo"] = repo
    for field_name, env in (("run_id", identity.env_name("plan-run-id")), ("step", identity.env_name("step-id"))):
        value = os.environ.get(env)
        if value:
            meta[field_name] = value
    raw = os.environ.get(identity.env_name("step-attempt"), "")
    if raw.isdigit() and int(raw) > 0:
        meta["attempt"] = int(raw)
    return meta


class LaunchLog:
    """1 回の委譲か Skill の呼び出しが起動した子の行を、子が終わるたびに使用量ログの書き込み処理へ渡す（#1959 の決定 6）。

    起動の前置き（`_prefaced`）が、起動した子 1 つが終わるたびに `report` を打つ。アカウントを替えて打ち直す場合も、
    前の子の行は打ち直しより先に渡るので、打ち直しの途中で止められても残る。

    `meta` は工程の欄（`launch_meta` の値。worker は指定した会話の id も入れる）。行の会話の id は、結果の JSON の
    `session_id` を優先し、無ければ `meta` の値にする。`session_seq` は会話の id ごとに 0 から数える。アカウントを
    替えても、同じ id のまま打ち直した子（worker は起動引数で id を指定する）は番号を続け、結果の id が変わった子
    （id を指定しない Skill）だけがその id の 0 から始まる。会話の id がどちらからも分からない行は常に 0 にする。
    書き込み処理が差し込まれていなければ渡さない。行に質問と回答の本文を入れない。
    """

    def __init__(self, meta: Mapping[str, Any], after: Optional[Callable[[ClaudeReply], Mapping[str, Any]]] = None) -> None:
        self.meta = dict(meta)
        self._seqs: dict[str, int] = {}
        self.after = after  # 子が終わった後に決まる欄（#2944 の終わり方 `outcome`）を子の回答から作る処理

    def report(self, child: ClaudeReply) -> None:
        """起動した子 1 つの行を渡す。起動しなかった子（`launched` が偽）は渡さない。"""
        if not child.launched:
            return
        named = self.meta["session_id"] if "session_id" in self.meta else None
        session = child.session_id if child.session_id is not None else named
        if session is None:  # どの会話の続きか分からない行は常に 0 で、ほかの会話の番号を進めない
            seq = 0
        else:
            seq = self._seqs[session] if session in self._seqs else 0
            self._seqs[session] = seq + 1
        if launch_recorder is not None:
            row = _launch_row(child, self.meta, session, seq)
            launch_recorder.record_cli(child.usage, {**row, **(self.after(child) if self.after is not None else {})})


def _launch_row(child: ClaudeReply, meta: Mapping[str, Any], session: Optional[str], seq: int) -> dict[str, Any]:
    """子 1 つの行の欄（使用量を除く）。値の無い欄は None のまま渡し、書き込み処理が省く。"""
    models = child.model_usage if child.model_usage is not None else {}
    main = main_model(models)
    tokens = {n: {k: _count(r.get(k)) for k in MODEL_TOKEN_FIELDS} for n, r in models.items() if isinstance(r, Mapping)}
    row = {
        **meta,
        "launch_id": uuid.uuid4().hex,
        "session_id": session,
        "session_seq": seq,
        "session_cost_usd": child.session_cost_usd,
        "model": main[0] if main is not None else None,
        "launched_at": child.launched_at,
        "seconds": child.seconds,
    }
    row |= {"model_usage": tokens} if tokens else {}  # モデルの無い結果は欄を置かない
    if child.failure is Failure.MODEL_REFUSED:  # 実験の記録の掃除の後も、使用量ログだけで見分ける（#2944）
        row["model_refused"] = True
    return row


def _payload(stdout: str) -> dict | ClaudeReply:
    """claude の出力の JSON のオブジェクト。JSON のオブジェクトでなければ、その失敗の回答。"""
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return ClaudeReply.failed(stdout, f"claude の出力が JSON でない: {exc}")
    if not isinstance(payload, dict):
        return ClaudeReply.failed(stdout, "claude の出力が JSON のオブジェクトでない")
    return payload


def _error_reply(payload: dict, text: str, cost: float) -> ClaudeReply:
    """誤りで終えた回答。API キーの残高切れ（`CREDIT_LOW`）・利用上限（`USAGE_LIMIT`）・モデルを理由にした拒否（`MODEL_REFUSED`）は種類を付ける（実行し直しても直らない）。"""
    if credit_low(text):
        return ClaudeReply.failed(text, f"API キーの残高切れ: {text[:200]}", cost, Failure.CREDIT_LOW)
    if _limit_hit(payload, text):
        return ClaudeReply.failed(text, f"claude の利用上限: {text[:200]}", cost, Failure.USAGE_LIMIT)
    if model_refused(payload):
        names = f"{identity.env_name('launch-model')}・{identity.env_name('launch-effort')}"
        detail = f"claude がモデルか effort の指定を拒んだ: {text[:200]}。環境変数 {names} か、表 launch-experiments の選択肢を直す"
        return ClaudeReply.failed(text, detail, cost, Failure.MODEL_REFUSED)
    unreached = payload.get("api_error_status") is None and connection_lost(text)
    return ClaudeReply.failed(text, f"claude が誤りで終えた: {text[:200]}", cost)._replace(unreached=unreached)


def model_refused(payload: Mapping[str, Any]) -> bool:
    """誤りで終えた結果の JSON が、実行を始める前にモデルを理由に断ったと確かめられるか（#2944 の「起動できない組」）。

    `api_error_status` が 404、4 つのトークン数がどれも欄として在って 0、`modelUsage` が空の辞書のとき真。欄の欠けは 0 とみなさない。
    """
    usage, models = payload.get("usage"), payload.get("modelUsage")
    zero = isinstance(usage, Mapping) and all(k in usage and _int(usage[k]) == 0 for k in REFUSED_TOKENS)
    return payload.get("api_error_status") == REFUSED_STATUS and zero and isinstance(models, Mapping) and not models


def _answer_reply(payload: dict, text: str, cost: float) -> ClaudeReply:
    """誤りで終えなかった回答。縛った回答（`structured_output`）があればそれ、無ければ本文の JSON。"""
    if "structured_output" in payload:
        return ClaudeReply(True, payload["structured_output"], text, cost)
    try:
        return ClaudeReply(True, json.loads(text), text, cost)
    except json.JSONDecodeError:
        # 回答の本文が JSON でなければ、形に合わない回答として返す
        return ClaudeReply(True, None, text, cost)


def _close_streams(proc: subprocess.Popen) -> None:
    """止めたプロセスの標準入出力を閉じる。閉じるときの失敗は受け流す。"""
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is None:
            continue
        try:
            stream.close()
        except OSError:  # noqa: S110 外部コマンド: 止めた claude との管が既に壊れていても閉じる試みで足りる
            pass


@dataclass(frozen=True)
class LaunchOptions:
    """起動の前置きの選び方（#4000 の決定 3・決定 8）。省けば今までどおりの振る舞い。

    - `slot_wait`: 重い起動のスロットを待つ上限の秒。None なら設定の上限（`launch.wait.llm-cli`）、0 なら待たずに `Failure.NO_SLOT`
    - `new_group`: claude を専用のプロセスの組で起動するか。偽なら呼び手の組に入り、呼び手の 1 回の組への送信で claude も止まる
    - `cli_floor`: CLI の下限（`claude --version`）を確かめるか。偽なら確かめずに起動する（今動いている claude を打つ子など、下限を満たすと分かっている起動）
    - `ensure_training`: 学習に使わない設定の記録が無いか期限切れのとき、その場で確かめて記録するか（`training.ensure`）。
      偽なら確かめ直さずに `Failure.REFUSED`（アカウントの設定の API を呼ばず、設定も変えない）
    - `switch_account`: 中継の起動先を継いだ起動が利用上限に当たったとき、替え先のアカウントで 1 回だけ打ち直すか。
      偽なら打ち直さずに `Failure.USAGE_LIMIT` を返す（1 回の判定で 1 回だけ起動すると決めた呼び手）
    - `log`: 起動した子が終わるたびに使用量ログの行を渡す先（`LaunchLog`。#1959 の決定 6）。None なら渡さない
    - `left`: 起動の期限の残りの秒を返す。スロット待ちと子の期限を残りに収め、残りが無ければ起動せず `Failure.TIMEOUT`（#2944）
    - `env`: 子の環境へ重ねる値（`ndf run` の作業場所の `COMPOSE_PROJECT_NAME` など。#5862）。None なら重ねない
    - `chosen`: 呼び手が登録簿から選んだ起動先（`NDF_CLAUDE_ACCOUNT` など）を `env` で重ねたか。真なら中継のマーカーが無くても
      中継の確かめ（`begin`・`retry`）を当てる（`ndf run` が起動ごとに選び直す。#5857）
    - `started`: 子を起動した直後に、その pid（`new_group` が真なら組の番号と同じ）を渡す先。呼び手が子の組を記録し、
      自分が落ちた後に残った組を止められるようにする（`ndf run`。#5882）。省けば渡さない
    - `beat`: 子の回答を待つ間に、決まった秒（`Beat.every`）ごとに打つ処理（`Beat.call`）。呼び手が子の動き（会話の記録の伸び）を
      読み、自分の記録へ映す（`ndf run`。#6211）。None なら待つ間に何も打たない
    - `paused`: 子の回答を待つ間に、期限に数えない秒（子のテストがスロットを待った秒。#6374）の合計を返す。期限はその分だけ延びる。
      None なら延ばさない
    """

    slot_wait: Optional[float] = None
    new_group: bool = True
    cli_floor: bool = True
    ensure_training: bool = True
    switch_account: bool = True
    log: Optional[LaunchLog] = None
    left: Optional[Callable[[], float]] = None
    env: Optional[Mapping[str, Optional[str]]] = None
    chosen: bool = False
    started: Callable[[int], None] = lambda pid: None
    beat: Optional["Beat"] = None
    paused: Optional[Callable[[], float]] = None


class Beat(NamedTuple):
    """子の回答を待つ間に `every` 秒ごとに打つ処理 `call`（`LaunchOptions.beat`）。"""

    every: float
    call: Callable[[], None]


Left = Optional[Callable[[], float]]  # 起動の期限の残りの秒を返す関数（`LaunchOptions.left`）
# 選び方を省いた起動（今までどおり）
DEFAULT_LAUNCH = LaunchOptions()

# 起動の直前の確かめ（`claude_precheck.precheck_claude`）で止まった起動の失敗の理由。止めた確かめごとに決まる
PRECHECK_FAILURES = {
    claude_precheck.Check.RECHECK: Failure.REFUSED,
    claude_precheck.Check.FLOOR: Failure.REFUSED,
    claude_precheck.Check.DEADLINE: Failure.TIMEOUT,
}


def call_claude(
    argv: Sequence[str], prompt: str, timeout: float, cwd: Optional[Path] = None, options: LaunchOptions = DEFAULT_LAUNCH
) -> ClaudeReply:
    """`claude` を起動し、質問を標準入力で渡して回答を読む。起動の失敗・期限切れは `ok` が偽の回答にする。

    学習に使わない設定と確かめられていなければ起動せず `Failure.REFUSED`、重い起動のスロットが空かなければ
    `Failure.NO_SLOT` を返す。2 つを通った後、claude が下限より古ければ起動せず `Failure.REFUSED`（`cli_floor`）。期限を超えたら組ごと止めて回収する
    （claude が動かした Tool の子孫を残さない）。中継の起動先を継いだ起動は、確かめ（`begin`・`retry`）で確定した起動ごとの
    環境と起動引数でこの前置きを打つ。NDF が起動した AI のマーカー（`NDF_AI_CHILD`）は前置き（`_prefaced`）が子の最終の環境へ足す
    （#1959）。中継の確かめは `child: drop` の指定でマーカーを除くため、確かめより前には足さない。

    `options`（`LaunchOptions`）は前置きの選び方で、スロットを待つ上限・プロセスの組・下限の確かめの有無を決める。
    """
    env = child_process_env(options.env)
    base = AccountRun(env, list(argv))
    if relay_checks is None or not (inherited(env) or (options.chosen and env.get("NDF_CLAUDE_ACCOUNT"))):
        return _prefaced(base, prompt, timeout, cwd, options)
    return _accounted(relay_checks, base, prompt, timeout, cwd, options)


def inherited(env: Mapping[str, str]) -> bool:
    """中継が確定して子へ渡した起動先を継いだ環境か。中継の子の会話の ID（`NDF_RELAY_SESSION`）の無い `NDF_CLAUDE_ACCOUNT` は利用者の指定として扱う（#4136）。

    `NDF_RELAY_DIR` は計画と AI の子へ渡さないので、見分けに使わない（#7709）。
    """
    return bool(env.get("NDF_CLAUDE_ACCOUNT")) and bool(env.get(identity.env_name("relay-session")))


def _accounted(
    checks: RelayChecks, base: AccountRun, prompt: str, timeout: float, cwd: Optional[Path], options: LaunchOptions
) -> ClaudeReply:
    """起動先を継いだ起動。中継の確かめに通れば起動し、登録済みアカウントの上限なら替え先で 1 回だけ打ち直す（決定 9）。

    `base` は確かめへ渡す起動（このプロセスの環境と起動引数）。確かめ（キーを渡せない形の `key_gate` を含む）は前置きより
    先に打ち、前置きは確かめが確定した環境で打つ。
    """
    where = _workdir(cwd).absolute()  # 作業ディレクトリの基準を Popen(cwd=…) と同じにする
    keys = launch_form(base.argv) in KEY_FORMS
    # 呼び手が登録簿から選んだキー（`ndf run`。#5935）は渡す。起動の直前の確かめ直し（`recheck`）は登録済みアカウントの起動と同じで、
    # 残るのは確かめてから claude が設定を読むまでの短い間だけである。会話から継いだキーは今までどおり `KEY_FORMS` だけで決める
    got = checks.begin(base.argv, base.env, where, keys or options.chosen)
    if isinstance(got, AccountRefused):
        # 上限とみなす値に達したアカウントは起動せず、替え先があればそちらで起動する（#6653）
        retried = checks.retry(base.argv, base.env, where, keys) if got.failure is Failure.USAGE_LIMIT and options.switch_account else None
        if retried is None:
            return ClaudeReply.failed("", got.detail, failure=got.failure)
        return _prefaced(retried, prompt, timeout, cwd, options)._replace(account=retried.env.get("NDF_CLAUDE_ACCOUNT"))
    reply = _prefaced(got, prompt, timeout, cwd, options)._replace(account=got.env.get("NDF_CLAUDE_ACCOUNT"))
    if reply.failure is not Failure.USAGE_LIMIT or not options.switch_account:
        return reply
    again = checks.retry(_retry_argv(base.argv), base.env, where, keys)
    if again is None:
        return reply
    second = _prefaced(again, prompt, timeout, cwd, options)._replace(account=again.env.get("NDF_CLAUDE_ACCOUNT"))
    if second.ok:
        return second
    # 実行し直しも失敗したら、1 回目の失敗（使用量の上限）も理由に残す（#6474）
    return second._replace(error=f"{second.error}（替え先で実行し直す前: {reply.error}）")


def _prefaced(run: AccountRun, prompt: str, timeout: float, cwd: Optional[Path], options: LaunchOptions) -> ClaudeReply:
    """`_launch_once` を打ち、起動した子が終わったその場で使用量ログの行を `options.log` へ渡す（#1959 の決定 6）。"""
    reply = _launch_once(run, prompt, timeout, cwd, options)
    if options.log is not None:
        options.log.report(reply)
    return reply


def _launch_once(run: AccountRun, prompt: str, timeout: float, cwd: Optional[Path], options: LaunchOptions) -> ClaudeReply:
    """起動の前置き（学習の設定・スロット・下限）を `run` の環境と実行ファイルで打って起動し、どの終わり方でも `run.end` を 1 回だけ打つ。

    前置きの選び方は `options`（スロットを待つ上限・claude を置くプロセスの組・下限の確かめ）。関所の起動は今までどおり新しい組で起動する。
    子の最終の環境には NDF が起動した AI のマーカー（`NDF_AI_CHILD`）を足す。中継の確かめが確定した環境（初回と替え先の打ち直し）にも足すためである（#1959）。
    """
    launched = False
    try:
        with launch_slot.gate(
            "claude", cwd=cwd, env=_absolute_config(run.env, cwd), wait=claude_precheck.slot_wait(options), ensure=options.ensure_training
        ) as slot_env:
            run = run._replace(env={**run.env, **slot_env, **ai_child_env()})
            stopped = claude_precheck.precheck_claude(run, cwd, options)
            if stopped is not None:
                return ClaudeReply.failed("", stopped.detail, failure=PRECHECK_FAILURES[stopped.check])
            at, started = _now()
            if (late := claude_precheck.spent(options.left)) is not None:  # 起動の直前に残りを測り直す
                return ClaudeReply.failed("", late, failure=Failure.TIMEOUT)
            if run.gate is None:
                launched = True
                return _timed(_run_claude(run.argv, prompt, timeout, cwd, run.env, options), at, started)
            proc = _gated(run, cwd, options.left, options.started)
            if isinstance(proc, ClaudeReply):
                return proc
            launched = True
            return _timed(_talk(proc, prompt, claude_precheck.time_left(options.left, timeout), options.beat, options.paused), at, started)
    except launch_slot.NotLaunched as exc:
        return ClaudeReply.failed("", exc.detail, failure=Failure(claude_precheck.slot_failure(options.left, exc.kind)))
    finally:
        run.end(launched)


def _now() -> tuple[str, float]:  # 今の時刻（UTC の ISO 8601）と、かかった秒を測る単調な時計の値
    return datetime.now(UTC).isoformat(timespec="seconds"), time.monotonic()


def _timed(reply: ClaudeReply, at: str, started: float) -> ClaudeReply:  # 起動した子の回答に、起動した時刻とかかった秒を持たせる
    if not reply.launched:
        return reply
    return reply._replace(launched_at=at, seconds=round(_now()[1] - started, 3))


def _absolute_config(env: dict[str, str], cwd: Optional[Path]) -> dict[str, str]:
    """学習の設定の確かめへ渡す環境。相対の `CLAUDE_CONFIG_DIR` を子と同じ作業ディレクトリから解く（子へ渡す値は変えない）。"""
    conf = env.get("CLAUDE_CONFIG_DIR")
    if not conf or Path(conf).is_absolute():
        return env
    return {**env, "CLAUDE_CONFIG_DIR": str(_workdir(cwd) / conf)}


def _workdir(cwd: Optional[Path]) -> Path:  # 子の作業ディレクトリ。`cwd` を省けばこのプロセスの場所（`Popen(cwd=None)` と同じ）
    return cwd if cwd is not None else Path.cwd()


def _gated(
    run: AccountRun, cwd: Optional[Path], left: Left = None, started: Callable[[int], None] = DEFAULT_LAUNCH.started
) -> "subprocess.Popen | ClaudeReply":
    """関所で起動し、`attach` に通ったら開けて claude になったかを確かめる。なれなければ組を止めて `Failure.LAUNCH`。

    関所の子は常に新しいセッションで起動する。起動した直後に `started` へ pid（＝組の番号）を渡す。

    子を作った後の失敗（`attach` の例外・関所の口の `OSError`）も組を止めて回収してから返す（届けは呼び出し元が回収の後に消す）。
    """
    opened: list[int] = []
    try:
        for _ in range(2):
            opened.extend(os.pipe())
    except OSError as exc:
        claude_gate.close_fds(opened)
        return ClaudeReply.failed("", f"claude を起動できない: {exc}", failure=Failure.LAUNCH)
    r, w, sr, sw = opened
    proc: Optional[subprocess.Popen] = None
    try:
        try:
            proc = _popen(run.gate(run.argv, r, sw), cwd, run.env, (r, sw))  # type: ignore[misc]
        finally:
            os.close(r)
            os.close(sw)
        started(proc.pid)
        why = claude_gate.open_gate(run, proc, w, sr, left)
    except OSError as exc:
        if proc is None:
            return ClaudeReply.failed("", f"claude を起動できない: {exc}", failure=Failure.LAUNCH)
        why = f"gate_error {type(exc).__name__}"
    except BaseException:
        if proc is not None:
            _stop(proc)
        raise
    finally:
        claude_gate.close_fds((w, sr))
    if why is None:
        return proc
    _stop(proc)
    failure = Failure.TIMEOUT if why == claude_precheck.EXPIRED else Failure.LAUNCH
    return ClaudeReply.failed("", f"claude を関所で起動できない: {why}", failure=failure)


def _stop(proc: subprocess.Popen) -> None:
    process_group.stop_group(proc)
    _close_streams(proc)


def _popen(
    argv: Sequence[str], cwd: Optional[Path], env: dict[str, str], fds: tuple[int, ...] = (), new_group: bool = True
) -> subprocess.Popen:
    """子を起動する。`new_group` が偽なら新しいプロセスの組を作らず、呼び手の組のままにする（#4000 の決定 3）。"""
    pipe = subprocess.PIPE
    extra = {"pass_fds": fds} if fds else {}
    return subprocess.Popen(
        list(argv), stdin=pipe, stdout=pipe, stderr=pipe, text=True, cwd=cwd, env=env, start_new_session=new_group, **extra
    )


def _run_claude(
    argv: Sequence[str], prompt: str, timeout: float, cwd: Optional[Path], env: dict[str, str], options: LaunchOptions = DEFAULT_LAUNCH
) -> ClaudeReply:
    try:
        proc = _popen(argv, cwd, env, new_group=options.new_group)
    except OSError as exc:
        return _launch_failed(exc)
    options.started(proc.pid)
    return _talk(proc, prompt, claude_precheck.time_left(options.left, timeout), options.beat, options.paused)  # 起動の後に残りを測り直す


def _launch_failed(exc: OSError) -> ClaudeReply:  # 子を起動できなかったときの回答
    return ClaudeReply.failed("", f"claude を起動できない: {exc}", failure=Failure.LAUNCH)


def _talk(
    proc: subprocess.Popen, prompt: str, timeout: float, beat: Optional[Beat] = None, paused: Optional[Callable[[], float]] = None
) -> ClaudeReply:  # 起動した子の回答（`launched` が真）にする
    return _read_answer(proc, prompt, timeout, beat, paused)._replace(launched=True)


def _wait_answer(
    proc: subprocess.Popen, prompt: str, timeout: float, beat: Optional[Beat], paused: Optional[Callable[[], float]] = None
) -> Optional[tuple[str, str]]:
    """質問を渡して子の終わりを待ち、標準出力と標準エラーを返す。期限を超えたら None。`beat` があれば、待つ間にその秒ごとに打つ。

    `paused` があれば、期限をその秒（子のテストがスロットを待った秒）だけ延ばし、期限に当たるたびに読み直す（#6374）。
    2 回目からの読み直しは質問を送り直さない（`communicate` は読みかけの出力を失わない）。"""
    start = time.monotonic()
    extra = (lambda: 0.0) if paused is None else paused
    left = timeout
    sent: Optional[str] = prompt
    while True:
        try:
            return proc.communicate(sent, timeout=left if beat is None else min(left, beat.every))
        except subprocess.TimeoutExpired:
            deadline = start + timeout + extra()
            if (beat is None and paused is None) or time.monotonic() >= deadline:
                return None
        sent = None
        if beat is not None:  # 期限の前に待ちが切れるのは、打つ処理か期限に数えない秒があるときだけ
            beat.call()
        left = max(0.0, deadline - time.monotonic())


def _read_answer(
    proc: subprocess.Popen, prompt: str, timeout: float, beat: Optional[Beat] = None, paused: Optional[Callable[[], float]] = None
) -> ClaudeReply:
    """質問を標準入力で渡して回答を読む。期限を超えたら組ごと止めて回収する。`beat` があれば、待つ間にその秒ごとに打つ。
    `paused` があれば、その秒だけ期限を延ばす。"""
    try:
        got = _wait_answer(proc, prompt, timeout, beat, paused)
    except BaseException:  # 中断・入出力の例外でも組を止めて回収してから送り直す（届けは呼び出し元が回収の後に消す）
        _stop(proc)
        raise
    if got is None:
        _stop(proc)
        return ClaudeReply.failed("", f"claude が期限 {timeout:g} 秒を超えた", failure=Failure.TIMEOUT)
    stdout, stderr = got
    if proc.returncode != 0 and not stdout.strip():
        limit = Failure.CREDIT_LOW if credit_low(stderr) else Failure.USAGE_LIMIT if _limit_text(stderr) else None
        failed = ClaudeReply.failed(stderr, f"claude が終了コード {proc.returncode} で終えた: {stderr[:200]}", failure=limit)
        return failed._replace(unreached=limit is None and connection_lost(stderr))
    return parse_reply(stdout)
