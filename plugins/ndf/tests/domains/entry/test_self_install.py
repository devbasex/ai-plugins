"""ndf --version と、入れたランチャーとプラグインのランチャーの食い違いの確かめ（#5214）。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path


from ndf import cli, identity
from ndf.domains.entry import cli as entry_cli

PLUGIN_ROOT = Path(__file__).resolve().parents[3]


def plugin_with_launcher(base: Path, version: str, launcher_text: str) -> Path:
    (base / ".claude-plugin").mkdir(parents=True)
    (base / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "ndf", "version": version}))
    (base / "cli" / "src" / "ndf_cli").mkdir(parents=True)
    (base / "cli" / "src" / "ndf_cli" / "__init__.py").write_text(launcher_text)
    return base


def single_module_digest(text: bytes) -> str:
    """`__init__.py` だけのランチャーのパッケージのダイジェスト（相対パス・NUL・中身を SHA-256 へ通す）。"""
    return hashlib.sha256(b"__init__.py\0" + text).hexdigest()


def test_launcher_hint_is_silent_when_digest_matches_or_absent(tmp_path):
    root = plugin_with_launcher(tmp_path / "p", "11.3.0", "print(1)\n")
    same = single_module_digest(b"print(1)\n")
    assert entry_cli.launcher_hint(root, same, "ndf", "11.3.0") is None
    assert entry_cli.launcher_hint(root, None, "ndf", "11.3.0") is None


def test_launcher_hint_names_version_and_command_when_digest_differs(tmp_path):
    root = plugin_with_launcher(tmp_path / "p", "11.3.0", "print(2)\n")
    hint = entry_cli.launcher_hint(root, single_module_digest(b"print(1)\n"), "ndf", "11.3.0")
    assert hint == "ndf: 入れたランチャーがプラグイン 11.3.0 のランチャーと違う。ndf self install で入れ直す"


def test_launcher_hint_sees_a_change_in_a_sibling_module(tmp_path):
    """`__init__.py` が同じでも、パッケージの兄弟のモジュールが変われば入れ直しを案内する。"""
    root = plugin_with_launcher(tmp_path / "p", "11.3.0", "print(1)\n")
    (root / "cli" / "src" / "ndf_cli" / "launch.py").write_text("print(3)\n")
    hint = entry_cli.launcher_hint(root, single_module_digest(b"print(1)\n"), "ndf", "11.3.0")
    assert hint is not None and "self install" in hint


def test_launcher_hint_ignores_missing_launcher_file(tmp_path):
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "ndf", "version": "1.0.0"}))
    assert entry_cli.launcher_hint(tmp_path, "abc", "ndf", "1.0.0") is None


def test_reading_the_digest_module_writes_no_bytecode(tmp_path, monkeypatch):
    """本体がランチャーの `digest.py` をパスで読んでも、プラグインのディレクトリへ `__pycache__` を書かない。"""
    module = tmp_path / "digest.py"
    shutil.copy(entry_cli.DIGEST_MODULE, module)
    monkeypatch.setattr(entry_cli, "DIGEST_MODULE", module)
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    entry_cli._package_digest.cache_clear()
    try:
        entry_cli._package_digest()
    finally:
        entry_cli._package_digest.cache_clear()
    assert not (tmp_path / "__pycache__").exists() and sys.dont_write_bytecode is False


def test_version_prints_plugin_version(capsys, monkeypatch):
    monkeypatch.delenv("NDF_LAUNCHER_DIGEST", raising=False)
    assert cli.main(["--version"]) == 0
    out = capsys.readouterr().out
    assert out == f"ndf {identity.version_of(identity.ROOT)}\n"


def test_run_drops_digest_from_own_environment_and_hints_on_stderr(capsys, monkeypatch, tmp_path):
    root = plugin_with_launcher(tmp_path / "p", "11.3.0", "print(2)\n")
    monkeypatch.setattr(identity, "ROOT", root)
    monkeypatch.setenv("NDF_LAUNCHER_DIGEST", "0" * 64)
    assert cli.main(["--version"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "ndf 11.3.0\n"
    assert "入れ直す" in captured.err and captured.err.count("\n") == 1
    assert "NDF_LAUNCHER_DIGEST" not in os.environ  # 子へ引き継がない


def test_digest_is_dropped_even_for_other_commands(monkeypatch, tmp_path):
    root = plugin_with_launcher(tmp_path / "p", "11.3.0", "print(2)\n")
    monkeypatch.setattr(identity, "ROOT", root)
    monkeypatch.setenv("NDF_LAUNCHER_DIGEST", single_module_digest(b"print(2)\n"))
    cli.main(["--help"])
    assert "NDF_LAUNCHER_DIGEST" not in os.environ


def test_bin_ndf_passes_the_uv_it_used_as_ndf_uv_bin():
    text = (PLUGIN_ROOT / "bin" / "ndf").read_text()
    assert re.search(r'^export NDF_UV_BIN="\$uv_bin"$', text, re.MULTILINE)  # 構文は CI の script-structure が確かめる


# --- ndf self install・uninstall・status（Task 4）

import fcntl
import shlex
import subprocess
from pathlib import Path

import pytest

from ndf.contracts import facts, limits
from ndf.domains.entry import legacy, place as places
from self_support import FakeUv, files_under, last_result, put


def test_place_of_devbase_and_others(tmp_path):
    rc = tmp_path / "rc"
    rc.mkdir()
    got = places.self_place({"DEVBASE_SHELLRC_DIR": str(rc), "HOME": str(tmp_path)})
    assert got.tool_dir == rc / ".ndf" / "tools" and got.bin_dir == rc / ".ndf" / "bin" and got.python_dir == rc / ".ndf" / "python"
    assert got.rc_file == rc / "ndf.sh" and got.lock == rc / ".ndf-self.lock" and got.shell_rcs == () and got.devbase
    plain = places.self_place({"DEVBASE_SHELLRC_DIR": str(tmp_path / "missing"), "HOME": str(tmp_path), "SHELL": "/bin/zsh"})
    assert plain.tool_dir is None and plain.rc_file == tmp_path / ".config" / "ndf" / "ndf.sh"
    assert plain.shell_rcs == (tmp_path / ".zshrc",) and plain.lock == tmp_path / ".config" / "ndf" / "self.lock"
    assert plain.record == tmp_path / ".config" / "ndf" / "self.json"
    fish = places.self_place({"DEVBASE_SHELLRC_DIR": "", "HOME": str(tmp_path), "SHELL": "/usr/bin/fish"})
    assert fish.shell_rcs == () and fish.rc_file == tmp_path / ".config" / "ndf" / "ndf.sh" and not fish.devbase


def test_startup_files_pick_login_file_of_bash(tmp_path):
    env = {"HOME": str(tmp_path)}
    assert places.startup_files("bash", env) == (tmp_path / ".bashrc", tmp_path / ".bash_profile")
    (tmp_path / ".profile").write_text("")
    assert places.startup_files("bash", env) == (tmp_path / ".bashrc", tmp_path / ".profile")
    assert places.startup_files("zsh", {**env, "ZDOTDIR": str(tmp_path / "z")}) == (tmp_path / "z" / ".zshrc",)


def test_rc_line_and_body_quote_paths_as_one_literal():
    odd = Path("/tmp/a b/$x`y\"z'w")
    line = places.rc_line(odd / "ndf.sh")
    assert shlex.split(line.split("&&")[1]) == ["[", "-f", str(odd / "ndf.sh"), "]"]
    assert line.startswith('[ -n "${BASH_VERSION:-}${ZSH_VERSION:-}" ]') and line.endswith(places.RC_MARKER)
    body = places.rc_body(odd, True)
    assigned = body.splitlines()[1].removeprefix("_ndf_bin=")
    assert shlex.split(assigned) == [str(odd)]
    assert "function claude {" in body and 'ndf relay run -- "$@"' in body and "NDF_SELF_PATH" in body
    assert "function claude" not in places.rc_body(odd, False)


def test_shipped_ndf_sh_allows_path_and_function_but_counts_added_lines(tmp_path):
    sh = put(tmp_path / "ndf.sh", places.rc_body(tmp_path / "x", True))
    assert places.shipped_form(sh, "ndf.sh") == (True, 0)
    put(sh, places.rc_body(tmp_path / "y", False))
    assert places.shipped_form(sh, "ndf.sh") == (True, 0)
    put(sh, places.rc_body(tmp_path / "y", False) + "export SECRET_TOKEN=abc\n")
    got = places.shipped_form(sh, "ndf.sh")
    assert got == (False, 1) and "SECRET" not in repr(got)


def test_receipt_of_states(tmp_path):
    assert places.receipt_of(tmp_path).state == "no-env"
    (tmp_path / "ndf-cli").mkdir()
    assert places.receipt_of(tmp_path).state == "no-receipt"
    put(tmp_path / "ndf-cli" / "uv-receipt.toml", "[tool]\nentrypoints = []\n")
    got = places.receipt_of(tmp_path)
    assert got.state == "ok" and got.paths == () and got.entries is not None
    put(tmp_path / "ndf-cli" / "uv-receipt.toml", "not toml [")
    assert places.receipt_of(tmp_path).state == "no-receipt"


def test_bin_owner_kinds(box):
    tools, bins = box / "tools", box / "bin"
    link = bins / "ndf"
    assert places.bin_owner(link, tools, places.receipt_of(tools)).kind == "absent"
    put(link, "#!/bin/sh\necho mine\n", 0o755)
    assert places.bin_owner(link, tools, places.receipt_of(tools)).kind == "other"
    relay = box / "claude" / "ndf" / "relay.py"
    put(link, facts.row("entry-legacy", "bin-ndf")["shipped"][-1].replace("{copy}", str(relay)), 0o755)
    assert places.bin_owner(link, tools, places.receipt_of(tools)).kind == "legacy"
    put(link, link.read_text() + "echo more\n", 0o755)
    assert places.bin_owner(link, tools, places.receipt_of(tools)).kind == "other"
    link.unlink()
    FakeUv()(["tool", "install"], places.Place(tools, bins, None, box / "ndf.sh", (), box / "l", None), {})
    assert places.bin_owner(link, tools, places.receipt_of(tools)).kind == "ndf-cli"


def test_install_in_devbase_passes_dirs_to_uv_and_writes_nothing_under_claude(devbase, box, capsys):
    rc, uv = devbase
    assert entry_cli.main(["install"]) == 0
    got = last_result(capsys)
    ((args, kw),) = uv.named("tool install")
    assert args[:4] == ["tool", "install", "--force", "--managed-python"] and args[4] == str(identity.ROOT / "cli")
    place = kw["place"]
    assert place.tool_dir == rc / ".ndf" / "tools" and place.bin_dir == rc / ".ndf" / "bin"
    home = kw["python_home"]
    assert home.parent == rc / ".ndf" / "python"
    record = json.loads((rc / ".ndf" / "python.json").read_text())
    assert [r["name"] for r in record["installed"]] == [home.name] and "pending" not in record
    assert places.shipped_form(rc / "ndf.sh", "ndf.sh") == (True, 0) and "function claude" in (rc / "ndf.sh").read_text()
    assert got["out"]["status"] == "ok" and got["out"]["metrics"] == {
        "ndf_path": str(rc / ".ndf" / "bin" / "ndf"),
        "dry_run": False,
        "claude_function": True,
    }
    assert "--- 置く ndf.sh の中身 ---" in got["err"] and places.MARKER in got["err"]
    assert (rc / ".ndf-self.lock").exists() and (rc / ".ndf" / "owner.json").exists()
    assert not (box / "claude").exists()  # 共有の ~/.claude へコンテナごとのパスを書かない（受け入れ条件 9）
    assert not any(p.name in ("relay.py", "relay.root", "relay.version") for p in box.rglob("*"))  # 受け入れ条件 5
    entry_cli.main(["install"])
    assert uv.named("tool install")[1][1]["python_home"] == home  # 2 回目は同じ専用のディレクトリを使い回す


def test_python_put_outside_the_own_dir_is_not_recorded(devbase, capsys):
    rc, uv = devbase
    uv.during = lambda place, home: (place.python_dir / "stray").mkdir(parents=True)
    entry_cli.main(["install"])
    names = [r["name"] for r in json.loads((rc / ".ndf" / "python.json").read_text())["installed"]]
    assert "stray" not in names and len(names) == 1


def test_no_claude_function_in_devbase_still_places_ndf_sh(devbase, capsys):
    rc, _ = devbase
    assert entry_cli.main(["install", "--no-claude-function"]) == 0
    text = (rc / "ndf.sh").read_text()
    assert "function claude" not in text and "_ndf_bin=" in text
    assert last_result(capsys)["out"]["metrics"]["claude_function"] is False


def test_dry_run_changes_nothing(devbase, box, capsys):
    rc, uv = devbase
    before = files_under(box)
    assert entry_cli.main(["install", "--dry-run"]) == 0
    got = last_result(capsys)
    assert files_under(box) == before and uv.named("tool install") == []
    assert got["out"]["metrics"]["dry_run"] is True and "何も変えていない" in got["out"]["summary"]
    assert any(i["action"] == "placed" and i["path"] == str(rc / "ndf.sh") for i in got["out"]["items"])


@pytest.mark.parametrize("case", ["user-bin", "no-receipt", "foreign-ndf-dir", "not-enabled"])
def test_precondition_writes_nothing_under_ndf(devbase, monkeypatch, capsys, case):
    rc, uv = devbase
    if case == "user-bin":
        put(rc / ".ndf" / "bin" / "ndf", "#!/bin/sh\necho mine\n", 0o755)
    elif case == "no-receipt":
        (rc / ".ndf" / "tools" / "ndf-cli").mkdir(parents=True)
    elif case == "foreign-ndf-dir":
        put(rc / ".ndf" / "notes.txt", "mine\n")
    else:
        monkeypatch.setattr(entry_cli, "own_root_ok", lambda root, environ, cwd: False)
    before = files_under(rc / ".ndf")
    assert entry_cli.main(["install"]) != 0
    out = last_result(capsys)["out"]
    assert out["status"] == "stopped" and out["cause"]["kind"] == "precondition"
    assert uv.named("tool install") == [] and files_under(rc / ".ndf") == before and not (rc / "ndf.sh").exists()


def test_uv_failure_stops_without_sweeping_and_closes_pending(devbase, box, capsys):
    rc, uv = devbase
    uv.fail = "tool install"
    relay = put(box / "claude" / "ndf" / "relay.py", facts.row("entry-legacy", "relay-py")["shipped"][-1].replace("{code}", "2"), 0o755)
    assert entry_cli.main(["install"]) != 0
    out = last_result(capsys)["out"]
    # uv の診断（失敗の模擬）は転記せず（資格情報を写さない）、終了コードと ndf self の打ち直しを出す
    assert out["cause"]["kind"] == "deps_missing" and "失敗の模擬" not in out["summary"]
    assert "終了コード 1" in out["summary"] and "self install を打ち直す" in out["summary"]
    assert relay.exists() and not (rc / "ndf.sh").exists()
    assert "pending" not in json.loads((rc / ".ndf" / "python.json").read_text())


def test_missing_uv_stops(devbase, monkeypatch, capsys):
    monkeypatch.setattr(entry_cli, "uv_bin", lambda environ: None)
    assert entry_cli.main(["install"]) != 0
    assert last_result(capsys)["out"]["cause"]["kind"] == "deps_missing"


def test_lock_held_elsewhere_stops_without_waiting(devbase, monkeypatch, capsys):
    rc, uv = devbase
    monkeypatch.setattr(limits, "seconds", lambda name: 0.0)
    fd = os.open(rc / ".ndf-self.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        assert entry_cli.main(["install"]) != 0
    finally:
        os.close(fd)
    assert last_result(capsys)["out"]["cause"]["kind"] == "wait_timeout" and uv.calls == []


def test_recheck_passes_on_first_install_and_stops_on_change(box):
    place = places.Place(box / "tools", box / "bin", None, box / "ndf.sh", (), box / "l", None)
    first = entry_cli.uv_snapshot(place, places.receipt_of(place.tool_dir))
    entry_cli.recheck_uv(place, first)  # どちらも no-env（entries が None）で一致する
    put(place.bin_dir / "ndf", "#!/bin/sh\n", 0o755)
    with pytest.raises(entry_cli.Stop) as stop:
        entry_cli.recheck_uv(place, first)
    assert stop.value.out["cause"]["kind"] == "precondition" and str(place.bin_dir / "ndf") in str(stop.value)


def test_recheck_stops_when_tool_env_is_swapped(box):
    place = places.Place(box / "tools", box / "bin", None, box / "ndf.sh", (), box / "l", None)
    FakeUv()(["tool", "install"], place, {})
    before = entry_cli.uv_snapshot(place, places.receipt_of(place.tool_dir))
    env = place.tool_dir / "ndf-cli"
    shutil.copytree(env, box / "copy", symlinks=True)
    shutil.rmtree(env)
    (box / "copy").rename(env)
    with pytest.raises(entry_cli.Stop):
        entry_cli.recheck_uv(place, before)


def test_uninstall_in_devbase_removes_tool_ndf_sh_and_python(devbase, box, capsys):
    rc, uv = devbase
    entry_cli.main(["install"])
    home = uv.named("tool install")[0][1]["python_home"]
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) == 0
    got = last_result(capsys)
    assert uv.named("tool uninstall")[0][0] == ["tool", "uninstall", "ndf-cli"] and not any(c[0][:1] == ["python"] for c in uv.calls)
    assert not (rc / "ndf.sh").exists() and not home.exists()
    assert (rc / ".ndf-self.lock").exists() and entry_cli.SHARED in got["out"]["warnings"]
    assert str(rc / "ndf.sh") in got["err"]


def test_uninstall_keeps_everything_of_uv_when_install_path_is_users(devbase, capsys):
    rc, uv = devbase
    entry_cli.main(["install"])
    home = uv.named("tool install")[0][1]["python_home"]
    link = rc / ".ndf" / "bin" / "ndf"
    link.unlink()
    put(link, "#!/bin/sh\necho mine\n", 0o755)
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) != 0
    out = last_result(capsys)["out"]
    items = out["items"]
    assert uv.named("tool uninstall") == [] and home.exists() and link.exists() and not (rc / "ndf.sh").exists()
    assert {"path": str(link), "action": "kept", "reason": "NDF が置いたものではないので uv の撤去を打たない"} in items
    assert f"{link} は NDF が置いたものではない。別の場所へ動かす" in out["summary"]


def test_uninstall_drops_blocker_that_legacy_sweep_removed(devbase, monkeypatch, capsys):
    rc, uv = devbase
    entry_cli.main(["install"])
    link = rc / ".ndf" / "bin" / "ndf"
    link.unlink()
    put(link, "#!/bin/sh\necho old\n", 0o755)
    real_owner, real_sweep = places.bin_owner, legacy.sweep
    monkeypatch.setattr(
        places,
        "bin_owner",
        lambda path, tool_dir, receipt: places.Owner("legacy", None) if path == link else real_owner(path, tool_dir, receipt),
    )

    def sweep(environ, mode, replaced=frozenset(), tool_dir=None):
        out = real_sweep(environ, mode, replaced, tool_dir)
        if mode == "apply":  # 古いエントリポイントの片付けが、撤去を妨げた前のバージョンの ndf を消した
            link.unlink()
            out.append(legacy.Leftover(link, "removed", "片付けの模擬"))
        return out

    monkeypatch.setattr(legacy, "sweep", sweep)
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) != 0
    out = last_result(capsys)["out"]
    # 予告の kept は外れ、片付けの removed だけが残る。案内は移動を求めず、そのまま打ち直させる
    assert {i["action"] for i in out["items"] if i["path"] == str(link)} == {"removed"}
    assert "片付けで消えたので" in out["summary"] and "動かす" not in out["summary"]


def test_uninstall_failure_of_uv_keeps_python(devbase, capsys):
    rc, uv = devbase
    entry_cli.main(["install"])
    home = uv.named("tool install")[0][1]["python_home"]
    uv.fail = "tool uninstall"
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) != 0
    out = last_result(capsys)["out"]
    assert home.exists() and any("uv tool uninstall" in w for w in out["warnings"])
    # 予告で消すとした環境と実行ファイルは、残ったので kept に直り、欠けとして返る
    env, link = rc / ".ndf" / "tools" / "ndf-cli", rc / ".ndf" / "bin" / "ndf"
    rows = {(i["path"], i["action"]) for i in out["items"]}
    assert {(str(env), "kept"), (str(link), "kept")} <= rows and not {(str(env), "removed"), (str(link), "removed")} & rows
    assert out["status"] == "stopped" and out["cause"]["kind"] == "incomplete"
    assert {g["name"] for g in out["gaps"]} == {str(env), str(link)}
    assert "kept のものが残った" in out["summary"] and entry_cli._rerun_command() in out["summary"]


def test_uninstall_failure_of_uv_that_removed_everything_does_not_claim_leftovers(devbase, monkeypatch, capsys):
    rc, uv = devbase
    entry_cli.main(["install"])

    def removes_then_fails(args, place, environ, python_home=None):
        done = uv(args, place, environ, python_home)
        return subprocess.CompletedProcess(args, 1, "", "error: 失敗の模擬\n") if args[:2] == ["tool", "uninstall"] else done

    monkeypatch.setattr(entry_cli, "run_uv", removes_then_fails)
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) != 0
    out = last_result(capsys)["out"]
    assert "残っていないことを確かめた" in out["summary"] and "kept のものが残った" not in out["summary"]


def test_uninstall_leaves_legacy_script_at_install_path_to_legacy_sweep(devbase, monkeypatch, capsys):
    rc, uv = devbase
    entry_cli.main(["install"])
    link = rc / ".ndf" / "bin" / "ndf"
    link.unlink()
    put(link, "#!/bin/sh\necho old\n", 0o755)
    real = places.bin_owner
    monkeypatch.setattr(
        places, "bin_owner", lambda path, tool_dir, receipt: places.Owner("legacy", None) if path == link else real(path, tool_dir, receipt)
    )
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) != 0
    out = last_result(capsys)["out"]
    env = rc / ".ndf" / "tools" / "ndf-cli"
    assert uv.named("tool uninstall") == [] and link.exists() and env.exists()
    assert {"path": str(link), "action": "kept", "reason": entry_cli.UV_KEEP["legacy"]} in out["items"]
    # uv の環境を残したので、完了ではなく部分完了（incomplete）で返り、環境が kept に載る
    assert (str(env), "kept") in {(i["path"], i["action"]) for i in out["items"]}
    assert out["cause"]["kind"] == "incomplete" and [g["name"] for g in out["gaps"]] == [str(env)]
    # 打ち直しは、撤去を打ったプラグインの bin/ndf の絶対パスで案内する（残した環境の中のファイルは案内しない）
    assert f"{entry_cli._rerun_command()} self uninstall" in out["summary"] and str(env) + "/bin" not in out["summary"]
    # 片付けの対象外の場所にある前のバージョンの ndf は、一律に動かさせず、使っていないことを確かめさせる
    assert f"{link}（前のバージョンの ndf）" in out["summary"] and "使っていないことを確かめてから動かす" in out["summary"]
    rows = [i for i in out["items"] if i["path"] != str(env) and i["path"] != str(link) and i["path"] != str(rc / ".ndf-self.lock")]
    removed = sum(1 for i in rows if i["action"] == "removed")
    kept = sum(1 for i in rows if i["action"] == "kept")
    assert f"{removed} 件を消し、{kept} 件を残した" in out["summary"]


def test_uninstall_without_receipt_tells_not_to_move_env(devbase, capsys):
    rc, uv = devbase
    entry_cli.main(["install"])
    env = rc / ".ndf" / "tools" / "ndf-cli"
    (env / "uv-receipt.toml").unlink()
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) != 0
    out = last_result(capsys)["out"]
    assert uv.named("tool uninstall") == [] and env.exists()
    assert "導入記録" in out["summary"] and "環境は動かさず" in out["summary"] and "動かしてから" not in out["summary"]
    assert f"{entry_cli._rerun_command()} self uninstall" in out["summary"] and str(env) + "/bin" not in out["summary"]


def test_rerun_command_is_plugin_launcher():
    assert entry_cli._rerun_command() == shlex.quote(str(identity.ROOT / "bin" / "ndf"))


def test_rerun_after_interrupted_uninstall_drops_python(devbase, monkeypatch, capsys):
    rc, uv = devbase
    entry_cli.main(["install"])
    home = uv.named("tool install")[0][1]["python_home"]

    real = places.drop_pythons

    def boom(place, apply, tool_gone):
        if apply:
            raise RuntimeError("中断の模擬")
        return real(place, apply, tool_gone)

    monkeypatch.setattr(places, "drop_pythons", boom)
    with pytest.raises(RuntimeError):
        entry_cli.main(["uninstall"])
    monkeypatch.undo()
    monkeypatch.setenv("DEVBASE_SHELLRC_DIR", str(rc))
    monkeypatch.setattr(entry_cli, "run_uv", uv)
    monkeypatch.setattr(entry_cli, "own_root_ok", lambda root, environ, cwd: True)
    count = len(uv.named("tool uninstall"))
    assert entry_cli.main(["uninstall"]) == 0
    assert len(uv.named("tool uninstall")) == count and not home.exists()


def test_uninstall_does_not_touch_foreign_ndf_dir(devbase, capsys):
    rc, uv = devbase
    put(rc / ".ndf" / "notes.txt", "mine\n")
    assert entry_cli.main(["uninstall"]) == 0
    assert uv.named("tool uninstall") == [] and (rc / ".ndf" / "notes.txt").exists()


def test_install_outside_devbase_writes_ndf_sh_and_both_bash_files(plain, box, capsys):
    home, uv = plain
    put(home / ".bashrc", "alias ll='ls -l'")  # 改行で終わらない
    assert entry_cli.main(["install"]) == 0
    ((args, _),) = uv.named("tool install")
    assert "--managed-python" not in args
    sh = home / ".config" / "ndf" / "ndf.sh"
    line = places.rc_line(sh)
    assert (home / ".bashrc").read_text() == f"alias ll='ls -l'\n{line}\n"
    assert (home / ".bash_profile").read_text() == f"{line}\n"
    record = json.loads((home / ".config" / "ndf" / "self.json").read_text())
    assert {r["path"]: r["created"] for r in record["rc_edits"]} == {str(home / ".bashrc"): False, str(home / ".bash_profile"): True}
    entry_cli.main(["install"])
    assert (home / ".bashrc").read_text().count(line) == 1  # 2 回打っても 1 行
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) == 0
    assert (home / ".bashrc").read_text() == "alias ll='ls -l'\n" and not (home / ".bash_profile").exists() and not sh.exists()


@pytest.mark.parametrize("dry", [[], ["--dry-run"]])
def test_uninstall_outside_devbase_asks_only_tool_dir_and_follows_receipt(plain, box, capsys, dry):
    home, uv = plain
    entry_cli.main(["install"])
    stray = put(box / "uvbin" / "ndf-extra", "#!/bin/sh\n", 0o755)  # 実行ファイルの保存先にあるが導入記録に無い
    uv.calls.clear()
    capsys.readouterr()
    assert entry_cli.main(["uninstall", *dry]) == 0
    out = last_result(capsys)["out"]
    assert [c[0] for c in uv.named("tool dir")] == [["tool", "dir"]]
    assert str(stray) not in {i["path"] for i in out["items"]} and stray.exists()
    assert out["metrics"]["ndf_path"] == str(box / "uvbin" / "ndf")


def test_install_under_fish_writes_no_shell_files_and_warns(plain, monkeypatch, capsys):
    home, _ = plain
    monkeypatch.setenv("SHELL", "/usr/bin/fish")
    assert entry_cli.main(["install"]) == 0
    out = last_result(capsys)["out"]
    assert not (home / ".config" / "ndf" / "ndf.sh").exists() and not (home / ".bashrc").exists()
    assert any("ndf relay run" in w for w in out["warnings"]) and not any(places.RC_MARKER in w for w in out["warnings"])


def test_fish_reinstall_without_function_rewrites_previous_ndf_sh(plain, monkeypatch, capsys):
    home, _ = plain
    entry_cli.main(["install"])
    monkeypatch.setenv("SHELL", "/usr/bin/fish")
    entry_cli.main(["install", "--no-claude-function"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    assert "function claude" not in sh.read_text() and places.rc_line(sh) in (home / ".bashrc").read_text()


def test_no_function_and_on_path_removes_previous_settings(plain, box, monkeypatch, capsys):
    home, _ = plain
    put(home / ".bashrc", "export A=1\n")
    entry_cli.main(["install"])
    monkeypatch.setenv("PATH", f"{box / 'uvbin'}:/usr/bin")
    assert entry_cli.main(["install", "--no-claude-function", "--dry-run"]) == 0
    sh = home / ".config" / "ndf" / "ndf.sh"
    assert sh.exists() and {"removed"} <= {i["action"] for i in last_result(capsys)["out"]["items"]}
    entry_cli.main(["install", "--no-claude-function"])
    assert not sh.exists() and places.RC_MARKER not in (home / ".bashrc").read_text()


def test_path_added_by_previous_ndf_sh_does_not_count(plain, box, monkeypatch, capsys):
    home, _ = plain
    monkeypatch.setenv("PATH", f"{box / 'uvbin'}:/usr/bin")
    monkeypatch.setenv("NDF_SELF_PATH", str(box / "uvbin"))
    entry_cli.main(["install", "--no-claude-function"])
    sh = home / ".config" / "ndf" / "ndf.sh"
    assert sh.exists() and "function claude" not in sh.read_text()


def test_remove_rc_keeps_mode_and_group_of_rc(plain, monkeypatch, capsys):
    home, _ = plain
    put(home / ".bashrc", "export A=1\n")
    entry_cli.main(["install"])
    (home / ".bashrc").chmod(0o600)
    seen = {}
    real = places.signals.replace_text

    def spy(path, text, mode=None, gid=None, **hooks):
        if path.name == ".bashrc":
            seen.update(mode=mode, gid=gid)
        return real(path, text, mode=mode, gid=gid, **hooks)

    monkeypatch.setattr(places.signals, "replace_text", spy)
    entry_cli.main(["uninstall"])
    assert seen == {"mode": 0o600, "gid": os.stat(home / ".bashrc").st_gid} and (home / ".bashrc").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("case", ["acl", "inherited", "other-owner"])
def test_remove_rc_keeps_rc_it_cannot_replace_faithfully(plain, monkeypatch, capsys, case):
    home, _ = plain
    put(home / ".bashrc", "export A=1\n")
    entry_cli.main(["install"])
    before = (home / ".bashrc").read_text()
    if case == "acl":
        monkeypatch.setattr(os, "listxattr", lambda target: [places.ACL_XATTR], raising=False)
    elif case == "inherited":
        monkeypatch.setattr(os, "listxattr", lambda target: [places.ACL_XATTR] if isinstance(target, int) else [], raising=False)
    else:
        monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    capsys.readouterr()
    entry_cli.main(["uninstall"])
    out = last_result(capsys)["out"]
    items = out["items"]
    assert (home / ".bashrc").read_text() == before
    assert {"path": str(home / ".bashrc"), "action": "kept", "reason": places.KEEP_RC} in items
    assert " 0 件を残した" not in out["summary"]  # 残した起動ファイルを、要約で片付けたことにしない
    assert not [p for p in home.iterdir() if p.name.endswith(".tmp")]


def test_mac_ls_runs_once_per_rc_unless_changed(tmp_path, monkeypatch):
    rc = put(tmp_path / ".bashrc", "x\n")
    calls = []
    monkeypatch.delattr(os, "listxattr", raising=False)
    monkeypatch.setattr(places, "mac_acl_free", lambda real: calls.append(real) or True)
    seen: dict = {}
    assert places._acl_free(rc, seen) and places._acl_free(rc, seen) and len(calls) == 1
    os.chmod(rc, 0o640)  # ctime が変わる
    places._acl_free(rc, seen)
    assert len(calls) == 2


def test_mac_ls_output_is_parsed_for_plus_and_file_inherit(tmp_path, monkeypatch):
    rc = tmp_path / ".bashrc"
    out = {
        "plain": f"drwxr-xr-x  5 u  staff  160 Dec  1 10:00 {tmp_path}\n 0: group:everyone deny delete\n-rw-r--r--  1 u  staff  10 Dec  1 10:00 {rc}\n",
        "plus": f"drwxr-xr-x  5 u  staff  160 Dec  1 10:00 {tmp_path}\n-rw-r--r--+ 1 u  staff  10 Dec  1 10:00 {rc}\n 0: user:x allow read\n",
        "inherit": f"drwxr-xr-x+ 5 u  staff  160 Dec  1 10:00 {tmp_path}\n 0: user:x allow read,file_inherit\n-rw-r--r--  1 u  staff  10 Dec  1 10:00 {rc}\n",
        "odd": "something else\n",
    }
    for name, want in (("plain", True), ("plus", False), ("inherit", False), ("odd", False)):
        monkeypatch.setattr(places.subprocess, "run", lambda argv, body=out[name], **k: subprocess.CompletedProcess(argv, 0, body, ""))
        assert places.mac_acl_free(rc) is want, name


def test_status_reports_ndf_ndf_sh_and_rc(devbase, capsys):
    rc, uv = devbase
    entry_cli.main(["install"])
    tool = rc / ".ndf" / "tools" / "ndf-cli"
    link = rc / ".ndf" / "bin" / "ndf"

    def listing(args, place, environ, python_home=None):
        return subprocess.CompletedProcess(args, 0, f"ndf-cli v1.0.0 ({tool})\n- ndf ({link})\n", "")

    capsys.readouterr()
    entry_cli.run_uv = listing  # monkeypatch が元へ戻す（devbase の fixture が差し替えた属性）
    assert entry_cli.main(["status"]) == 0
    items = {i["path"]: i for i in last_result(capsys)["out"]["items"]}
    assert items[str(link)]["action"] == "present" and items[str(rc / "ndf.sh")]["action"] == "present"
    assert "claude 関数あり" in items[str(rc / "ndf.sh")]["reason"]


def test_own_root_ok_uses_the_launchers_candidates(tmp_path, monkeypatch):
    from launcher_support import claude_world, settings

    config = tmp_path / "claude"
    project = tmp_path / "proj"
    project.mkdir()
    env = {"CLAUDE_CONFIG_DIR": str(config), "CODEX_HOME": str(tmp_path / "codex"), "HOME": str(tmp_path)}

    class Stub:
        pass

    root = claude_world(Stub(), tmp_path, config)
    assert entry_cli.own_root_ok(root, env, project) is False  # cli/src が無い
    shutil.copytree(PLUGIN_ROOT / "cli" / "src", root / "cli" / "src", ignore=shutil.ignore_patterns("__pycache__"))
    assert entry_cli.own_root_ok(root, env, project) is True
    assert not list((root / "cli").rglob("__pycache__"))
    settings(config / "settings.json", False)
    assert entry_cli.own_root_ok(root, env, project) is False


def test_self_is_registered_and_dispatched(devbase, capsys):
    assert cli.COMMANDS["self"] == "ndf.domains.entry.cli"
    assert cli.main(["self", "install", "--dry-run"]) == 0
    assert last_result(capsys)["out"]["tool"] == "self"


# --- 導入の記録の保存先（#5256）

import types

from ndf.contracts import causes

RETIRED_HEAD = identity.RETIRED_LINE.split("{", 1)[0]


def _first_start(monkeypatch) -> None:
    """エントリポイントで状態の保存先を用意してから呼ばれる、何もしないサブコマンド `first-start` を足す（最初の起動の代わり）。"""
    fake = types.ModuleType("fake_first_start")
    fake.main = lambda argv: 0
    monkeypatch.setitem(sys.modules, "fake_first_start", fake)
    monkeypatch.setitem(cli.COMMANDS, "first-start", "fake_first_start")


def _retired_dirs(state: Path) -> list[Path]:
    return [p for p in state.parent.iterdir() if p.name.startswith(state.name + identity.RETIRED_SUFFIX)] if state.parent.exists() else []


@pytest.mark.usefixtures("no_mac_ls")
def test_first_start_after_install_retires_nothing(plain, monkeypatch, capsys):
    # 受け入れ条件 1: 状態の保存先が無い環境で入れた後の最初の起動も、同じ日の撤去・入れ直し・起動も、何も退避しない
    home, _ = plain
    state = home / ".local" / "state" / "ndf"
    _first_start(monkeypatch)
    assert cli.main(["self", "install"]) == 0
    assert not state.exists()  # 導入は状態の保存先に触れない
    for step in (["first-start"], ["self", "uninstall"], ["self", "install"], ["first-start"]):
        assert cli.main(step) == 0, step
    assert RETIRED_HEAD not in capsys.readouterr().err
    assert _retired_dirs(state) == [] and sorted(p.name for p in state.iterdir()) == [identity.FORMAT_FILE]


@pytest.mark.usefixtures("no_mac_ls")
def test_uninstall_does_not_create_the_state_dir(plain):
    home, _ = plain
    assert cli.main(["self", "uninstall"]) == 0
    # 何も入れていない環境の撤去は、編集の無い導入の記録も作らない
    assert not (home / ".local" / "state" / "ndf").exists() and not (home / ".config" / "ndf" / "self.json").exists()


@pytest.mark.usefixtures("no_mac_ls")
def test_first_start_does_not_retire_a_state_dir_on_the_way_to_the_config_dir(plain, box, monkeypatch):
    # 導入の後に NDF_STATE_HOME を変え、退避する保存先が設定のディレクトリへの道筋に重なった起動は、退避せずに止まる
    _first_start(monkeypatch)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(box / "shared"))
    assert cli.main(["self", "install"]) == 0
    config = box / "shared" / "ndf"
    monkeypatch.setenv("NDF_STATE_HOME", str(box / "shared"))
    assert cli.main(["first-start"]) == causes.exit_code("precondition")
    assert (config / "ndf.sh").exists() and (config / "self.json").exists() and _retired_dirs(config) == []


@pytest.mark.usefixtures("no_mac_ls")
def test_first_start_after_install_still_retires_v10_state(plain, monkeypatch, capsys):
    # 受け入れ条件 2: 10.x の状態がある環境では、今までどおり最初の起動が退避し、中身は退避先に残る
    home, _ = plain
    state = put(home / ".local" / "state" / "ndf" / "journal.jsonl", "old").parent
    _first_start(monkeypatch)
    assert cli.main(["self", "install"]) == 0
    assert cli.main(["first-start"]) == 0
    [moved] = _retired_dirs(state)
    assert (moved / "journal.jsonl").read_text() == "old"


@pytest.mark.usefixtures("no_mac_ls")
def test_record_survives_retiring_v10_state(plain, box, monkeypatch, capsys):
    # 受け入れ条件 3: 最初の起動が 10.x の状態を退避しても、導入の記録が残り、ZDOTDIR を外した撤去が起動ファイルを見つける
    home, _ = plain
    put(home / ".local" / "state" / "ndf" / "journal.jsonl", "old")
    zshrc = put(box / "zdot" / ".zshrc", "export A=1\n")
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setenv("ZDOTDIR", str(zshrc.parent))
    _first_start(monkeypatch)
    sh = home / ".config" / "ndf" / "ndf.sh"
    assert cli.main(["self", "install"]) == 0
    assert zshrc.read_text() == f"export A=1\n{places.rc_line(sh)}\n"
    assert cli.main(["first-start"]) == 0
    monkeypatch.delenv("ZDOTDIR")
    capsys.readouterr()
    assert cli.main(["self", "status"]) == 0
    items = {i["path"]: i for i in last_result(capsys)["out"]["items"]}
    assert items[str(sh)]["action"] == "present"
    assert cli.main(["self", "uninstall"]) == 0
    assert zshrc.read_text() == "export A=1\n"


@pytest.mark.usefixtures("no_mac_ls")
@pytest.mark.parametrize("dry", [[], ["--dry-run"]])
@pytest.mark.parametrize("case", ["xdg-state", "ndf-state", "link"])
def test_install_stops_when_config_dir_overlaps_state_dir(plain, box, monkeypatch, capsys, case, dry):
    # 受け入れ条件 5: 設定のディレクトリが状態の保存先と重なれば、何も作らずに止まる
    home, uv = plain
    shared = box / "shared"
    shared.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(shared))
    watched = shared / "ndf"
    if case == "xdg-state":
        monkeypatch.setenv("XDG_STATE_HOME", str(shared))
    elif case == "ndf-state":
        monkeypatch.setenv("NDF_STATE_HOME", str(shared))
    else:
        watched = home / ".local" / "state" / "ndf"
        watched.mkdir(parents=True)
        (shared / "ndf").symlink_to(watched)
    before = files_under(box)
    assert entry_cli.main(["install", *dry]) == causes.exit_code("precondition")
    out = last_result(capsys)["out"]
    assert out["cause"]["kind"] == "precondition" and "XDG_CONFIG_HOME" in out["summary"]
    assert not any((watched / name).exists() for name in ("self.lock", "self.json", "ndf.sh"))
    assert files_under(box) == before and uv.named("tool install") == []


@pytest.mark.usefixtures("no_mac_ls")
def test_install_stops_when_a_link_in_the_state_dir_leads_to_the_config_dir(plain, box, monkeypatch, capsys):
    # 状態の保存先の中にあって外を指すリンクを通る設定のディレクトリも、退避でリンクが動いて届かなくなるので止まる
    _, uv = plain
    monkeypatch.setenv("XDG_STATE_HOME", str(box / "state"))
    (box / "state" / "ndf").mkdir(parents=True)
    (box / "real").mkdir()
    (box / "state" / "ndf" / "cfg").symlink_to(box / "real")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(box / "state" / "ndf" / "cfg"))
    before = files_under(box)
    assert entry_cli.main(["install"]) == causes.exit_code("precondition")
    assert files_under(box) == before and uv.named("tool install") == []


@pytest.mark.usefixtures("no_mac_ls")
def test_install_goes_through_when_the_state_dir_is_inside_the_config_dir(plain, box, monkeypatch):
    # 状態の保存先が設定のディレクトリの中にあるだけなら、退避しても ndf.sh・錠・記録は動かないので止まらない
    monkeypatch.setenv("XDG_CONFIG_HOME", str(box / "config"))
    monkeypatch.setenv("NDF_STATE_HOME", str(box / "config" / "ndf"))
    assert entry_cli.main(["install"]) == 0
    assert (box / "config" / "ndf" / "ndf.sh").exists()


@pytest.mark.usefixtures("no_mac_ls")
def test_install_with_separate_config_and_state_dirs_goes_through(plain, box, monkeypatch):
    home, _ = plain
    monkeypatch.setenv("XDG_CONFIG_HOME", str(box / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(box / "state"))
    assert entry_cli.main(["install"]) == 0
    assert (box / "config" / "ndf" / "self.json").exists() and not (box / "state").exists()


@pytest.mark.usefixtures("no_mac_ls")
@pytest.mark.parametrize("case", ["same", "synced", "recreated"])
def test_uninstall_deletes_a_created_rc_only_when_it_is_the_same_file(plain, capsys, case):
    # 別のマシンから同期された記録（実体の識別が違う）や、作り直されて inode が再利用されたファイル（更新時刻が違う）では、
    # NDF が作ったと書かれた起動ファイルも消さず、1 行だけを除く
    home, _ = plain
    assert entry_cli.main(["install"]) == 0
    profile = home / ".bash_profile"
    record = home / ".config" / "ndf" / "self.json"
    data = json.loads(record.read_text())
    [edit] = [e for e in data["rc_edits"] if e["path"] == str(profile)]
    st = os.lstat(profile)
    assert edit["created"] is True and edit["file"] == [st.st_dev, st.st_ino] and edit["made"] == st.st_mtime_ns
    if case == "synced":
        edit["file"] = [st.st_dev, st.st_ino + 1]
    elif case == "recreated":
        edit["made"] = st.st_mtime_ns - 1
    record.write_text(json.dumps(data))
    assert entry_cli.main(["uninstall"]) == 0
    assert profile.exists() is (case != "same")
    if case != "same":
        assert profile.read_text() == ""


@pytest.mark.usefixtures("no_mac_ls")
def test_reinstall_records_the_rc_it_created_again(plain):
    # 同じパスに古い記録が残っていても、作り直した起動ファイルの識別で記録を更新し、撤去でファイルと記録が片付く
    home, _ = plain
    profile = home / ".bash_profile"
    record = home / ".config" / "ndf" / "self.json"
    assert entry_cli.main(["install"]) == 0
    data = json.loads(record.read_text())
    for edit in data["rc_edits"]:
        if edit["path"] == str(profile):
            edit.update(file=[0, 0], made=0)
    record.write_text(json.dumps(data))
    profile.unlink()
    assert entry_cli.main(["install"]) == 0
    assert entry_cli.main(["uninstall"]) == 0
    assert not profile.exists() and not record.exists()


@pytest.mark.usefixtures("no_mac_ls")
def test_uninstall_skips_a_recorded_rc_of_another_machine(plain, box):
    # 同期で届いたほかの端末の記録（書いた端末の名前が違う）のパスは、候補の外なら撤去で変えない
    home, _ = plain
    other = put(box / "zdot" / ".zshrc", "")
    assert entry_cli.main(["install"]) == 0
    other.write_text(places.rc_line(home / ".config" / "ndf" / "ndf.sh") + "\n")
    record = home / ".config" / "ndf" / "self.json"
    data = json.loads(record.read_text())
    data["rc_edits"].append({"path": str(other), "created": False, "host": "another-machine", "file": [0, 0]})
    record.write_text(json.dumps(data))
    assert entry_cli.main(["uninstall"]) == 0
    assert other.read_text() == places.rc_line(home / ".config" / "ndf" / "ndf.sh") + "\n"


@pytest.mark.usefixtures("no_mac_ls")
def test_uninstall_preview_tells_deleting_a_file_from_dropping_a_line(plain, capsys):
    # 変える前の表示は、NDF が作った起動ファイルをファイルごと消すことと、1 行だけを除くことを分けて出す
    home, _ = plain
    bashrc = put(home / ".bashrc", "export A=1\n")
    assert entry_cli.main(["install"]) == 0
    capsys.readouterr()
    assert entry_cli.main(["uninstall", "--dry-run"]) == 0
    reasons = {i["path"]: i["reason"] for i in last_result(capsys)["out"]["items"]}
    assert reasons[str(home / ".bash_profile")].startswith(places.DROP_WHOLE) and not reasons[str(bashrc)].startswith(places.DROP_WHOLE)


@pytest.mark.usefixtures("no_mac_ls")
def test_uninstall_finds_a_recorded_rc_replaced_by_an_editor(plain, box, monkeypatch):
    # 独自の ZDOTDIR の .zshrc をエディタが置き換えの保存で別の実体にしても、ZDOTDIR を外した撤去が 1 行を除く
    zshrc = put(box / "zdot" / ".zshrc", "export A=1\n")
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setenv("ZDOTDIR", str(zshrc.parent))
    assert entry_cli.main(["install"]) == 0
    saved = zshrc.with_name(".zshrc.swp")
    saved.write_text(zshrc.read_text())
    os.replace(saved, zshrc)
    monkeypatch.delenv("ZDOTDIR")
    assert entry_cli.main(["uninstall"]) == 0
    assert zshrc.read_text() == "export A=1\n"


def test_cut_off_follows_a_chain_of_links(tmp_path):
    # 設定への道筋がリンクの連鎖の途中で通る保存先も、退避すると届かなくなるものとして見つける
    state = tmp_path / "state" / "ndf"
    state.mkdir(parents=True)
    (tmp_path / "dotfiles").mkdir()
    (state / "cfg").symlink_to(tmp_path / "dotfiles")
    (tmp_path / "config").symlink_to(state / "cfg")
    assert identity.cut_off([state], tmp_path / "config" / "ndf") == [state]
    assert identity.cut_off([tmp_path / "config" / "ndf" / "ndf"], tmp_path / "config" / "ndf") == []


@pytest.mark.usefixtures("no_mac_ls")
def test_uninstall_keeps_another_machines_item_of_the_same_path(plain, box, monkeypatch):
    # 同じパスのほかの端末の項目は、この端末の撤去で外さない。この端末の項目は ZDOTDIR を外した撤去でも見つかる
    zshrc = put(box / "zdot" / ".zshrc", "export A=1\n")
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setenv("ZDOTDIR", str(zshrc.parent))
    record = plain[0] / ".config" / "ndf" / "self.json"
    assert entry_cli.main(["install"]) == 0
    other = {"path": str(zshrc), "created": False, "host": "another-machine", "file": [0, 0]}
    data = json.loads(record.read_text())
    record.write_text(json.dumps({"rc_edits": [*data["rc_edits"], other]}))
    monkeypatch.delenv("ZDOTDIR")
    assert entry_cli.main(["uninstall"]) == 0
    assert zshrc.read_text() == "export A=1\n"
    assert json.loads(record.read_text())["rc_edits"] == [other]


@pytest.mark.usefixtures("no_mac_ls")
@pytest.mark.parametrize("record", ["link", "broken"])
def test_install_stops_before_uv_when_the_record_is_unusable(plain, box, capsys, record):
    # 記録がリンクか解釈できない形なら、変える前の表示で足さないと示し、uv の入れ直しを打たずに止まる。--dry-run は欠けで返す
    home, uv = plain
    path = home / ".config" / "ndf" / "self.json"
    path.parent.mkdir(parents=True)
    if record == "link":
        target = put(box / "elsewhere.json", "{}")
        path.symlink_to(target)
    else:
        target = put(path, '{"rc_edits": [1]}')
    before = target.read_text()
    capsys.readouterr()
    assert entry_cli.main(["install", "--dry-run"]) == causes.exit_code("incomplete")
    out = last_result(capsys)["out"]
    assert {"path": str(path), "action": "kept", "reason": places.KEEP_RECORD} in out["items"]
    assert [g["kind"] for g in out["gaps"]] == ["record"]
    assert entry_cli.main(["install"]) == causes.exit_code("precondition")
    assert uv.named("tool install") == [] and target.read_text() == before
    assert not (home / ".bashrc").exists() and not (home / ".bash_profile").exists()


@pytest.mark.usefixtures("no_mac_ls")
def test_uninstall_reports_an_unusable_record(plain, capsys):
    # 使えない記録は撤去の対象に使わず、確かめられなかったことを欠けで返す
    home, _ = plain
    path = put(home / ".config" / "ndf" / "self.json", "not json")
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) == causes.exit_code("incomplete")
    out = last_result(capsys)["out"]
    assert {"path": str(path), "action": "kept", "reason": places.KEEP_RECORD} in out["items"]
    assert path.read_text() == "not json"


@pytest.mark.usefixtures("no_mac_ls")
def test_uninstall_drops_the_recorded_line_read_through_another_name(plain, box, monkeypatch):
    # 設定のディレクトリを同じ実体への別名（リンク）で指しても、導入が記録した 1 行を除き、記録も片付く
    real_config = box / "config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(real_config))
    assert entry_cli.main(["install"]) == 0
    bashrc = plain[0] / ".bashrc"
    put(bashrc, "export A=1\n" + bashrc.read_text())
    (box / "alias").symlink_to(real_config)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(box / "alias"))
    assert entry_cli.main(["uninstall"]) == 0
    assert bashrc.read_text() == "export A=1\n" and not (real_config / "ndf" / "self.json").exists()


def test_cut_off_treats_a_double_slash_root_as_the_root(tmp_path):
    state = tmp_path / "state" / "ndf"
    state.mkdir(parents=True)
    assert identity.cut_off([state], Path("/" + str(state))) == [state]


@pytest.mark.usefixtures("no_mac_ls")
def test_reinstall_stops_at_an_append_that_stopped_midway(plain, capsys):
    # 前の導入の追記が引用符の途中で止まり末尾に断片が見えれば、足さず書き直さず、記録も残して欠けで返す（断片に重ねない）
    home, _ = plain
    line = places.rc_line(home / ".config" / "ndf" / "ndf.sh")
    text = "export A=1\n" + line[: len(line) // 2]
    bashrc = put(home / ".bashrc", text)
    item = {"path": str(bashrc), "created": False, "host": places._host(), "line": line}
    record = put(home / ".config" / "ndf" / "self.json", json.dumps({"rc_edits": [item]}))
    capsys.readouterr()
    assert entry_cli.main(["install"]) == causes.exit_code("incomplete")
    assert bashrc.read_text() == text and item in json.loads(record.read_text())["rc_edits"]
    reasons = [i["reason"] for i in last_result(capsys)["out"]["items"] if i["path"] == str(bashrc)]
    assert reasons == [f"{places.KEEP_RC_FRAGMENT}: {line}"]
    assert "digest" not in record.read_text()


@pytest.mark.usefixtures("no_mac_ls")
def test_no_claude_function_on_path_updates_even_with_an_unusable_record(plain, box, monkeypatch):
    # 足さない経路（旧い設定の撤去）では、記録が使えなくても uv の入れ直しを止めず、確かめられなかったことを欠けで返す
    home, uv = plain
    put(home / ".config" / "ndf" / "self.json", "not json")
    monkeypatch.setenv("PATH", f"{box / 'uvbin'}:/usr/bin")
    assert entry_cli.main(["install", "--no-claude-function"]) == causes.exit_code("incomplete")
    assert uv.named("tool install") != []


@pytest.mark.usefixtures("no_mac_ls")
def test_uninstall_drops_the_line_of_an_unconfirmed_created_rc(plain, capsys):
    # 作った時の実体を確かめられない記録（made が無い）でも、表示で除くと示した 1 行は適用でも除き、ファイルは残す
    home, _ = plain
    assert entry_cli.main(["install"]) == 0
    profile = home / ".bash_profile"
    record = home / ".config" / "ndf" / "self.json"
    data = json.loads(record.read_text())
    for edit in data["rc_edits"]:
        edit.pop("made", None)
    record.write_text(json.dumps(data))
    capsys.readouterr()
    assert entry_cli.main(["uninstall"]) == 0
    reasons = [i["reason"] for i in last_result(capsys)["out"]["items"] if i["path"] == str(profile)]
    assert len(reasons) == 1 and reasons[0].endswith(places.KEEP_UNCONFIRMED)
    assert profile.read_text() == ""


@pytest.mark.usefixtures("no_mac_ls")
def test_record_update_drops_hashes_left_by_an_older_version(plain):
    # 前の版が確定済みの項目に残した起動ファイルの長さとハッシュは、記録を書き直すときにどの項目からも外す
    home, _ = plain
    assert entry_cli.main(["install"]) == 0
    record = home / ".config" / "ndf" / "self.json"
    data = json.loads(record.read_text())
    for edit in data["rc_edits"]:
        edit.update(before=0, digest="0" * 64)
    data["rc_edits"].append({"path": str(home / "other"), "created": False, "host": "another-machine", "before": 1, "digest": "1" * 64})
    record.write_text(json.dumps(data))
    (home / ".bashrc").write_text("")
    assert entry_cli.main(["install"]) == 0
    assert "digest" not in record.read_text() and "before" not in record.read_text()
