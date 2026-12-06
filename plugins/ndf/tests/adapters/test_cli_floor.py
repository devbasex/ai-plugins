"""外部 CLI の下限の表と、起動の箇所がすべて比べ（`cli_floor.require`）を持つこと（#3691 の受け入れ条件 3・I12）。"""

from __future__ import annotations

import ast
import re

import pytest

from ndf import identity
from ndf.adapters import cli_floor
from ndf.contracts import facts

SRC = identity.ROOT / "src" / "ndf"
BIN = identity.ROOT / "bin"
FLOOR = {name: facts.value("cli-floors", name, "min_version") for name in facts.ids("cli-floors")}
VERSION_LINE = {"gh": "gh version {v} (2026-01-01)", "claude": "{v} (Claude Code)", "codex": "codex-cli {v}"}


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    """比べの結果の再利用をテストごとに空から始める。"""
    monkeypatch.setattr(cli_floor, "_SEEN", {})
    monkeypatch.setattr(cli_floor, "_GATES", {})


# ---------------------------------------------------------------- 表


def test_table_has_the_three_clis_and_runtime_executables_match():
    assert set(FLOOR) == {"gh", "claude", "codex"}
    for name in ("claude", "codex"):
        assert facts.value("cli-floors", name, "executable") == facts.value("runtimes", name, "executable")
    for name, line in VERSION_LINE.items():
        m = re.search(facts.value("cli-floors", name, "version_pattern"), line.format(v="1.2.3-alpha.1"))
        assert m is not None and m.group(1) == "1.2.3-alpha.1"


# ---------------------------------------------------------------- require（I12）


def test_a_missing_executable_passes():
    cli_floor.require("claude", "claude", {"PATH": "/nonexistent"})


RESTRICTED = ("-p", "--restricted", "--add-dir", "/x", "--permission-mode", "dontAsk", "リクエスト")


def _claude_at(monkeypatch, found):
    """claude の実行ファイルを `/bin/claude` に見せ、`--version` の回答を `found`（None は読めない）にし、待たずに記録を再利用したことにする（子のプロセスを起動しない）。"""
    monkeypatch.setattr(cli_floor, "resolve", lambda argv0, env=None, cwd=None: "/bin/claude")
    monkeypatch.setattr(cli_floor, "_version_read", lambda name, path, row, env, cwd: (found, False))


# 見つからない実行ファイル（`_claude_at` を当てず、PATH に無い）
MISSING = "missing"


@pytest.mark.parametrize(
    ("found", "args", "refused"),
    [
        # #3955 の決定 2: `--restricted` を含む起動だけに 2.1.316 を当てる。含まない起動は共通の下限のまま
        ("2.1.315", RESTRICTED, cli_floor.TooOld),
        ("2.1.315", ("-p", "--permission-mode", "acceptEdits"), None),
        ("2.1.315", (), None),
        ("2.1.316", RESTRICTED, None),
        ("2.1.316", (), None),
        # 共通の下限は、どちらの起動も断る
        ("2.1.267", RESTRICTED, cli_floor.TooOld),
        ("2.1.267", (), cli_floor.TooOld),
        # バージョンを確かめられないとき、`--restricted` の起動は `Unverified`（`TooOld` の派生）で断り、ほかは今のとおり通す
        (None, RESTRICTED, cli_floor.Unverified),
        (None, ("-p",), None),
        (MISSING, RESTRICTED, cli_floor.Unverified),
    ],
)
def test_issue_3955_flag_floor(monkeypatch, found, args, refused):
    import semver

    assert issubclass(cli_floor.Unverified, cli_floor.TooOld)
    # 起動の引数ごとの下限は、行の下限より下にない
    for name in FLOOR:
        for floor in facts.row("cli-floors", name).get("flag_floors", {}).values():
            assert semver.Version.parse(floor) >= semver.Version.parse(FLOOR[name])
    env = {"PATH": "/nonexistent"} if found == MISSING else None
    if found != MISSING:
        _claude_at(monkeypatch, found)
    if refused is None:
        cli_floor.require("claude", "claude", env, args=args)
        return
    with pytest.raises(refused):
        cli_floor.require("claude", "claude", env, args=args)


# ---------------------------------------------------------------- 起動の箇所を探す（I12）

TABLE_EXECUTABLES = {facts.value("cli-floors", n, "executable") for n in FLOOR}
# 実行ファイルの名前を持つ変数・定数の名前（`CLAUDE = facts.value("runtimes", "claude", "executable")` と、解いたパスの `claude`）
EXECUTABLE_NAMES = {n.upper() for n in TABLE_EXECUTABLES} | TABLE_EXECUTABLES
# 起動を担う呼び出しの名前（`subprocess.*`・`os.exec*` のほか、差し替えられる起動の関数）
LAUNCHER_NAMES = {"run", "spawn", "Popen"}
# argv を引数で受けて起動する箇所（静的には実行ファイルの名前が見えない）。比べを持つ関数か、比べを通った後にだけ呼ばれる関数
DYNAMIC_SITES = {
    ("adapters/agents.py", "_guarded_run"),
    # call_claude の起動はどれも _prefaced から _launch_once を通り、確かめが確定した起動ごとの環境と実行ファイルで比べる
    ("adapters/claude.py", "_launch_once"),
    # 登録の解除は logout の中で claude を打つ。detach の前に比べ、古ければ登録も symlink も残す
    ("domains/relay/cli_account.py", "_acc_remove"),
    # bin/ndf-claude が exec claude の前に打つ launch-args
    ("adapters/cli.py", "main"),
}
# 比べを持つ呼び出し: `require` と、`require` を呼ぶ確かめの関数（名前で見るので、汎用の名前の関数は足さない）
GUARDS = {
    "require",
    "refuse_old",  # adapters/cli_floor.py: 古ければ起動の箇所の例外へ直す
    "require_claude",  # relay/account_login.py: 古い claude を LoginError("precondition") に直す
    "precheck_claude",  # adapters/claude_precheck.py: 起動の直前の確かめ（recheck の後に require_claude）
    "_refuse_old_claude",  # relay/wrapper_launch.py: 古い claude をラッパーの停止理由（precondition）に直す（#5215）
}
# 表の実行ファイルを起動するが比べを持たない関数と、その理由
EXEMPT = {
    # 試験の基盤: 実物の claude の振る舞いを確かめるテストが使う語の並び（起動はしない）
    ("testing/behavior.py", "claude_check_command"): "起動の語の並びを作るだけ",
}


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def _launches(fn: ast.AST) -> bool:
    """関数の中で起動を担う呼び出しがあるか。"""
    for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call)):
        names = _names(call.func)
        if "subprocess" in names or any(n.startswith("exec") for n in names if n != "executable") or names & LAUNCHER_NAMES:
            return True
    return False


def _executable_lists(fn: ast.AST) -> bool:
    """関数の中に、表の実行ファイルを頭に置く語の並び（リストの字面）があるか。"""
    for lst in (n for n in ast.walk(fn) if isinstance(n, ast.List) and n.elts):
        head = lst.elts[0]
        if isinstance(head, ast.Constant) and head.value in TABLE_EXECUTABLES:
            return True
        if isinstance(head, (ast.Name, ast.Attribute)) and (head.id if isinstance(head, ast.Name) else head.attr) in EXECUTABLE_NAMES:
            return True
    return False


def _functions(tree: ast.AST):
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _calls(fn: ast.AST) -> set[str]:
    return {name for call in ast.walk(fn) if isinstance(call, ast.Call) for name in [_call_name(call)] if name}


def _call_name(call: ast.Call) -> str:
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def unguarded_sites(files: dict[str, str]) -> list[tuple[str, str]]:
    """表の実行ファイルを起動するのに、比べ（`GUARDS`）を呼ばない関数の (ファイル, 関数名)。"""
    trees = {rel: ast.parse(text) for rel, text in files.items()}
    bad = []
    for rel, tree in trees.items():
        for fn in _functions(tree):
            if (rel, fn.name) in EXEMPT or not _executable_lists(fn):
                continue
            if (_launches(fn) or fn.name.startswith("_start")) and not _calls(fn) & GUARDS:
                bad.append((rel, fn.name))
    return bad


def _sources() -> dict[str, str]:
    return {str(p.relative_to(SRC)): p.read_text(encoding="utf-8") for p in sorted(SRC.rglob("*.py"))}


def test_i12_every_launch_site_in_src_compares_with_the_floor():
    """I12: `src/ndf` の中で表の実行ファイルを起動する関数は、すべて比べを持つ。"""
    assert unguarded_sites(_sources()) == []


def test_i12_dynamic_launch_sites_compare_with_the_floor():
    """I12: argv を受けて起動する箇所（実行ファイルの名前が字面に無い）も比べを持つ。"""
    sources = _sources()
    for rel, name in DYNAMIC_SITES:
        fn = next(f for f in _functions(ast.parse(sources[rel])) if f.name == name)
        assert _calls(fn) & GUARDS, (rel, name)


def test_i12_adding_a_launch_site_without_the_floor_fails():
    """I12: 比べを通らない起動の箇所を足すと、探すテストが落ちる。"""
    added = {
        **_sources(),
        "x/new_gh.py": 'import subprocess\n\ndef list_prs():\n    return subprocess.run(["gh", "pr", "list"])\n',
        "x/new_claude.py": "import os\nfrom ndf.adapters.claude import CLAUDE\n\ndef go():\n    os.execvp(CLAUDE, [CLAUDE])\n",
    }
    assert unguarded_sites(added) == [("x/new_gh.py", "list_prs"), ("x/new_claude.py", "go")]


def test_i12_bin_scripts_exec_a_table_cli_only_after_launch_args():
    """I12: `bin/` の中で表の実行ファイルを exec するシェルは、先に `ndf launch-args` を打つ。"""
    exec_line = re.compile(r"^\s*exec\s+(" + "|".join(sorted(TABLE_EXECUTABLES)) + r")\b", re.M)
    bad = []
    for p in sorted(BIN.iterdir()):
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        m = exec_line.search(text)
        if m and "launch-args" not in text[: m.start()]:
            bad.append(p.name)
    assert bad == []


def test_version_record_key_reports_the_key_and_whether_it_is_recorded(tmp_path, monkeypatch):
    # #4068: バージョンの記録のキー（実パス・更新時刻・大きさ）と、記録に在るかを `--version` を打たずに返す
    exe = tmp_path / "claude"
    exe.write_text("#!/bin/sh\necho '2.1.330 (Claude Code)'\n", encoding="utf-8")
    exe.chmod(0o755)
    ran = []
    real = cli_floor._read_version
    monkeypatch.setattr(cli_floor, "_read_version", lambda *a: ran.append(a) or real(*a))
    st = exe.stat()
    assert cli_floor.version_record_key(str(exe)) == ((str(exe), st.st_mtime_ns, st.st_size), False)
    assert ran == []
    assert cli_floor.version_at("claude", str(exe)) == "2.1.330"
    assert cli_floor.version_record_key(str(exe))[1] is True
    exe.write_text("#!/bin/sh\necho '2.1.331 (Claude Code)'  \n", encoding="utf-8")
    assert cli_floor.version_record_key(str(exe))[1] is False
    assert cli_floor.version_record_key(str(tmp_path / "none")) is None and cli_floor.version_record_key(None) is None
    assert len(ran) == 1


def test_issue_1959_require_reports_whether_it_waited_for_the_version(tmp_path, monkeypatch):
    # #1959: `require` は、記録に無く `--version` を読んだときだけ真を返す（呼び手は待った間の取り消しを確かめ直す）
    exe = tmp_path / "claude"
    exe.write_text("", encoding="utf-8")
    exe.chmod(0o755)
    monkeypatch.setattr(cli_floor, "_read_version", lambda *a: "9.0.0")
    assert cli_floor.require("claude", str(exe)) is True
    assert cli_floor.require("claude", str(exe)) is False


def test_issue_1959_require_waiting_for_another_threads_version_counts_as_waited(tmp_path, monkeypatch):
    # #1959: 同じ実行ファイルの `--version` を別のスレッドが打っている間に待った `require` は、待った後に記録に当たっても真を返す。
    # 錠の取得の結果を差し替え、待つ間に別のスレッドが記録を書き終えたことを同じスレッドで再現する（実スレッドも時間の待ちも使わない）
    exe = tmp_path / "claude"
    exe.write_text("", encoding="utf-8")
    exe.chmod(0o755)
    st = exe.stat()
    key = (str(exe), st.st_mtime_ns, st.st_size)

    class Busy:
        """待たずには取れず、待つと別のスレッドが記録を書き終えた後に取れる錠。"""

        def acquire(self, blocking: bool = True) -> bool:
            if blocking:
                cli_floor._SEEN[key] = "9.0.0"
            return blocking

        def release(self) -> None:
            pass

    monkeypatch.setattr(cli_floor, "_gate", Busy)
    monkeypatch.setattr(cli_floor, "_read_version", lambda *a: pytest.fail("待った後は記録を使い、--version を打たない"))
    assert cli_floor.require("claude", str(exe)) is True
    assert cli_floor.require("claude", str(exe)) is False  # 記録に当たるだけなら、キーごとの錠を取らず、待ったとしない


def test_an_interrupted_version_read_stops_its_group_before_raising(monkeypatch):
    """Ctrl+C などで `--version` の待ちが中断されたら、別のセッションの組を止めて回収してから伝える（#5215）。"""

    class Proc:
        stdout = None

        def communicate(self, timeout):
            raise KeyboardInterrupt

    proc, stopped = Proc(), []
    monkeypatch.setattr(cli_floor.subprocess, "Popen", lambda *a, **k: proc)
    monkeypatch.setattr(cli_floor.process_group, "stop_group", stopped.append)
    with pytest.raises(KeyboardInterrupt):
        cli_floor._read_version("/fake/claude", {"version_args": ["--version"], "version_pattern": r"(\S+)"}, None, None)
    assert stopped == [proc]
