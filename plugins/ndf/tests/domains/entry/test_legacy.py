"""古いエントリポイントの片付け（`entry.legacy`）を、一時の HOME に置いたファイルで確かめる（#5214 の受け入れ条件 7）。"""

from __future__ import annotations

from pathlib import Path

import os
import shlex

import pytest
from ndf.contracts import facts
from ndf.domains.entry import legacy
from ndf.domains.relay import account_registry

TABLE = "entry-legacy"
RELAY_MARK = "# 中継の複製（ndf relay install が置いた）"
SHELLRC_BODY = (
    "# ndf のラッパー。/ndf:install-wrapper が書き、/ndf:install-wrapper uninstall が消す\n"
    "function claude {\n"
    '  if [ -f "$HOME/.claude/ndf/relay.py" ]; then python3 "$HOME/.claude/ndf/relay.py" run "$@"\n'
    '  else command claude "$@"; fi\n'
    "}\n"
)
LOADER_BODY = (
    '# ndf のラッパー（/ndf:install-wrapper uninstall で外れる）\n[ -f "$HOME/.claude/ndf/shellrc" ] && . "$HOME/.claude/ndf/shellrc"\n'
)


def shipped_text(row_id: str, **fill: str) -> str:
    """表の最後の型（今のバージョンが置く形）の、パスと数の部分を `fill` で埋めた全文。"""
    text = facts.row(TABLE, row_id)["shipped"][-1]
    for key, value in fill.items():
        text = text.replace("{" + key + "}", value)
    return text


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


@pytest.fixture
def env(home):
    return {"HOME": str(home)}


def put(path: Path, text: str, mode: int = 0o644) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def records(directory: Path) -> None:
    """旧い NDF が `relay.py` の隣に書く `relay.root`・`relay.version` を置く。"""
    put(directory / "relay.root", "/home/u/.claude/plugins/cache/ai-plugins/ndf/11.2.2\n")
    put(directory / "relay.version", "11.2.2\n")


def entries(home: Path):
    """11.x の `ndf relay install` が置いた形（`relay.root`・`relay.version` と 2 つのスクリプトを含む）を置く。"""
    ndf = home / ".claude" / "ndf"
    relay = put(ndf / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    records(ndf)
    quoted = str(relay)
    put(home / ".local" / "bin" / "ndf-relay", shipped_text("bin-ndf-relay", copy=quoted), 0o755)
    put(home / ".local" / "bin" / "ndf", shipped_text("bin-ndf", copy=quoted), 0o755)
    return relay


def any_path(key: str, path: str, era: int) -> bool:
    """呼び先を問わず、引用の形だけを比べるときの判定。"""
    return True


def by_path(items):
    return {i.path: i for i in items}


def tools(home: Path) -> Path:
    """`uv_link` が使う uv のツールの保存先（呼び出し元が確かめた保存先として `sweep` に渡す）。"""
    return home / "tools"


def uv_link(home: Path, link: Path, receipt: bool = True) -> Path:
    """uv が `ndf-cli` のツールの環境から置く形のリンク（`receipt` が真なら導入記録にそのパスを書く）。"""
    env = tools(home) / "ndf-cli"
    target = put(env / "bin" / "ndf", "#!/bin/sh\n", 0o755)
    if receipt:
        put(
            env / "uv-receipt.toml",
            f'[tool]\nrequirements = [{{ name = "ndf-cli" }}]\nentrypoints = [\n    {{ name = "ndf", install-path = "{link}" }},\n]\n',
        )
    link.symlink_to(target)
    return target


def test_table_has_seven_files_and_the_graph_is_closed():
    rows = facts.rows(TABLE)
    assert len(rows) == 7
    ids = {r["id"] for r in rows}
    assert all(set(r.get("with", [])) <= ids for r in rows)


def test_marked_shipped_files_are_removed_and_records_are_kept(home, env):
    relay = entries(home)
    items = by_path(legacy.sweep(env, "apply"))
    assert {i.action for i in items.values()} == {"removed", "kept"}
    assert not relay.exists()
    for name in ("relay.root", "relay.version"):
        record = relay.parent / name
        assert record.exists() and items[record].action == "kept" and "記録が無く" in items[record].reason
    assert not (home / ".local" / "bin" / "ndf").exists()
    assert not (home / ".local" / "bin" / "ndf-relay").exists()


def test_apply_shellrc_and_loader_of_10x(home, env):
    entries(home)
    shellrc = put(home / ".claude" / "ndf" / "shellrc", SHELLRC_BODY)
    loader = put(home / ".shellrc.d" / "ndf-relay.sh", LOADER_BODY)
    items = by_path(legacy.sweep(env, "apply"))
    assert items[shellrc].action == "removed" and items[loader].action == "removed"
    assert not shellrc.exists() and not loader.exists()


def test_devbase_shellrc_dir_is_read_from_environ(home, env):
    custom = home / "persist"
    loader = put(custom / "ndf-relay.sh", LOADER_BODY)
    legacy.sweep({**env, "DEVBASE_SHELLRC_DIR": str(custom)}, "apply")
    assert not loader.exists()


def test_no_marker_is_kept_with_reason_and_downstream_goes_on(home, env):
    relay = entries(home)
    mine = put(home / ".local" / "bin" / "ndf", "#!/bin/sh\necho mine\n", 0o755)
    items = by_path(legacy.sweep(env, "apply"))
    assert mine.read_text() == "#!/bin/sh\necho mine\n"
    assert items[mine].action == "kept" and "マーカー" in items[mine].reason
    # 本文に relay.py のパスが無いので、安全側で relay.py と relay.* を残す
    assert relay.exists() and (relay.parent / "relay.root").exists()
    assert items[relay].action == "kept"


def test_kept_script_keeps_only_the_relay_it_calls(home, env):
    relay = entries(home)
    other = home / "other"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    put(other / "ndf" / "relay.root", "/x\n")
    put(home / ".local" / "bin" / "ndf", f'#!/bin/sh\nexec python3 {other_relay} "$@"\n', 0o755)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert other_relay.exists() and (other / "ndf" / "relay.root").exists()
    assert not relay.exists()


def test_edited_file_with_marker_is_kept_with_line_count_not_content(home, env):
    relay = entries(home)
    edited = shipped_text("bin-ndf", copy=str(relay)) + "SECRET-TOKEN-LINE\n"
    ndf = put(home / ".local" / "bin" / "ndf", edited, 0o755)
    items = by_path(legacy.sweep(env, "apply"))
    assert ndf.read_text() == edited
    assert items[ndf].action == "kept" and "1 行" in items[ndf].reason
    assert "SECRET" not in repr(items)
    assert relay.exists()


def test_edited_loader_keeps_shellrc_and_relay(home, env):
    relay = entries(home)
    shellrc = put(home / ".claude" / "ndf" / "shellrc", SHELLRC_BODY)
    loader = put(home / ".shellrc.d" / "ndf-relay.sh", LOADER_BODY + "export SECRET=1\n")
    items = by_path(legacy.sweep(env, "apply"))
    assert loader.exists() and shellrc.exists() and relay.exists()
    assert items[shellrc].action == "kept" and items[relay].action == "kept"
    assert "SECRET" not in repr(items)


def test_edited_shellrc_keeps_relay_of_same_dir_only(home, env):
    relay = entries(home)
    shellrc = put(home / ".claude" / "ndf" / "shellrc", SHELLRC_BODY + "alias x=y\n")
    legacy.sweep(env, "apply")
    assert shellrc.exists() and relay.exists()


def test_relay_root_without_neighbour_is_kept(home, env):
    root = put(home / ".claude" / "ndf" / "relay.root", "/x\n")
    items = by_path(legacy.sweep(env, "apply"))
    assert root.exists() and items[root].action == "kept"


def test_unlink_failure_keeps_downstream(home, env, monkeypatch):
    relay = entries(home)
    script = home / ".local" / "bin" / "ndf-relay"
    real = Path.unlink

    def fail(self, *a, **k):
        if self == script:
            raise PermissionError(13, "denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", fail)
    items = by_path(legacy.sweep(env, "apply"))
    assert script.exists() and relay.exists() and (relay.parent / "relay.root").exists()
    assert items[script].action == "kept"
    assert not (home / ".local" / "bin" / "ndf").exists()


def test_plan_decides_like_apply_without_changing_files(home, env):
    relay = entries(home)
    put(home / ".local" / "bin" / "ndf", "#!/bin/sh\necho mine\n", 0o755)
    before = sorted(p for p in home.rglob("*") if p.is_file())
    planned = legacy.sweep(env, "plan")
    assert sorted(p for p in home.rglob("*") if p.is_file()) == before
    applied = legacy.sweep(env, "apply")
    assert [(i.path, i.action) for i in planned] == [(i.path, i.action) for i in applied]
    assert relay.exists()


def test_status_lists_leftovers_and_second_apply_keeps_only_kept(home, env):
    entries(home)
    mine = put(home / ".local" / "bin" / "ndf", "#!/bin/sh\necho mine\n", 0o755)
    status = legacy.sweep(env, "status")
    assert {i.action for i in status} == {"leftover"} and mine in {i.path for i in status}
    legacy.sweep(env, "apply")
    again = legacy.sweep(env, "apply")
    assert "removed" not in {i.action for i in again}
    assert all(i.action == "kept" for i in again)


def test_status_is_empty_when_nothing_is_left(home, env):
    assert legacy.sweep(env, "status") == []


def test_uv_link_is_not_a_leftover_and_replaced_path_is_reported(home, env):
    relay = entries(home)
    ndf = home / ".local" / "bin" / "ndf"
    plan = by_path(legacy.sweep(env, "plan", replaced=frozenset({ndf}), tool_dir=tools(home)))
    assert plan[ndf].action == "removed" and "置き換える" in plan[ndf].reason
    assert plan[relay].action == "removed"
    # uv が置き換えた後の状態
    ndf.unlink()
    uv_link(home, ndf)
    after = by_path(legacy.sweep(env, "apply", replaced=frozenset({ndf}), tool_dir=tools(home)))
    assert after[ndf].action == "removed" and "置き換えた" in after[ndf].reason
    assert ndf.is_symlink() and not relay.exists()
    assert ndf not in {i.path for i in legacy.sweep(env, "status", tool_dir=tools(home))}


def test_config_dirs_dedupe_by_real_path_and_include_accounts(home, tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir()
    (tmp_path / "alias").symlink_to(shared)
    store = tmp_path / "store"
    put(store / "acc1" / "account.json", "{}")
    monkeypatch.setattr(account_registry, "store_dir", lambda environ: store)
    dirs = legacy.config_dirs({"HOME": str(tmp_path), "CLAUDE_CONFIG_DIR": str(shared), "NDF_SHARED_CONFIG_DIR": str(tmp_path / "alias")})
    assert dirs == [tmp_path / ".claude", shared.resolve(), store / "acc1"]


def test_unreadable_registry_is_reported_and_other_dirs_are_swept(home, env, monkeypatch):
    relay = entries(home)

    def boom(store):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(account_registry, "names", boom)
    items = legacy.sweep(env, "apply")
    assert not relay.exists()
    assert any(i.action == "kept" and "登録簿" in i.reason for i in items)


@pytest.mark.parametrize(
    "row_id",
    ["shellrc", "ndf-relay-sh", "relay-py", "bin-ndf"],
)
def test_shipped_lines_counts_differing_lines(row_id):
    quote = '"{}"' if facts.row(TABLE, row_id)["era"] == 10 else "{}"
    fill = {"copy": quote.format("/a/relay.py"), "shellrc": quote.format("/a/shellrc"), "code": "2"}
    text = shipped_text(row_id, **fill)
    assert legacy.shipped_lines(text, row_id, any_path) == (True, 0)
    lines = text.splitlines()
    lines[1] = lines[1] + " # extra"
    assert legacy.shipped_lines("\n".join(lines) + "\n", row_id, any_path) == (False, 1)
    assert legacy.shipped_lines(text + "one\ntwo\n", row_id, any_path) == (False, 2)


def test_every_shipped_type_of_earlier_versions_matches():
    # 10.x の `sh_quote` は `"$HOME/…"`、11.x の `shlex.quote` は引用の要らないパスをそのまま書いた
    fills = {
        10: {"copy": '"$HOME/.claude/ndf/relay.py"', "shellrc": '"$HOME/.claude/ndf/shellrc"', "code": "3"},
        11: {"copy": "/home/u/.claude/ndf/relay.py", "code": "3"},
    }
    for row in facts.rows(TABLE):
        for template in row.get("shipped", []):
            text = template
            for key, value in fills[row["era"]].items():
                text = text.replace("{" + key + "}", value)
            assert legacy.shipped_lines(text, row["id"], any_path) == (True, 0)


def test_link_to_shipped_form_is_kept_and_its_target_too(home, env):
    relay = entries(home)
    ndf = relay.parent
    real = put(home / "dotfiles" / "relay.py", relay.read_text(), 0o755)
    relay.unlink()
    relay.symlink_to(real)
    root = put(home / "dotfiles" / "relay.version", "11.2.2\n")
    (ndf / "relay.version").unlink()
    (ndf / "relay.version").symlink_to(root)
    items = by_path(legacy.sweep(env, "apply"))
    assert relay.is_symlink() and real.exists() and items[relay].action == "kept"
    assert (ndf / "relay.version").is_symlink() and (ndf / "relay.root").exists()


def test_link_beside_relay_is_kept_and_relay_is_removed(home, env):
    relay = entries(home)
    real = put(home / "dotfiles" / "relay.version", "11.2.2\n")
    version = relay.parent / "relay.version"
    version.unlink()
    version.symlink_to(real)
    items = by_path(legacy.sweep(env, "apply"))
    assert version.is_symlink() and real.exists() and items[version].action == "kept"
    assert not relay.exists() and (relay.parent / "relay.root").exists()


def test_relay_root_pointed_to_users_plugin_is_kept(home, env):
    relay = entries(home)
    root = put(relay.parent / "relay.root", "/work/my-plugin\n")
    items = by_path(legacy.sweep(env, "apply"))
    assert root.read_text() == "/work/my-plugin\n" and items[root].action == "kept"
    assert (relay.parent / "relay.version").exists()
    assert "/work/my-plugin" not in repr(items)


def test_comment_path_does_not_decide_what_the_exec_line_calls(home, env):
    relay = entries(home)
    other = home / "other"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    body = f'#!/bin/sh\n# 以前は {relay} を呼んだ\nexec python3 "$HOME/other/ndf/relay.py" "$@"\n'
    put(home / ".local" / "bin" / "ndf", body, 0o755)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert relay.exists() and other_relay.exists()


def test_scripts_made_by_11x_for_a_path_with_apostrophe_are_removed(home, env):
    config = home / "it's"
    relay = put(config / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    records(config / "ndf")
    quoted = shlex.quote(str(relay))
    entry = put(home / ".local" / "bin" / "ndf-relay", shipped_text("bin-ndf-relay", copy=quoted), 0o755)
    ndf = put(home / ".local" / "bin" / "ndf", shipped_text("bin-ndf", copy=quoted), 0o755)
    items = by_path(legacy.sweep({**env, "CLAUDE_CONFIG_DIR": str(config)}, "apply"))
    assert items[entry].action == "removed" and items[ndf].action == "removed"
    assert not relay.exists() and (config / "ndf" / "relay.root").exists()


def test_link_into_a_users_ndf_cli_dir_is_an_upstream(home, env):
    relay = entries(home)
    ndf = home / ".local" / "bin" / "ndf"
    ndf.unlink()
    uv_link(home, ndf, receipt=False)
    assert ndf in {i.path for i in legacy.sweep(env, "status", tool_dir=tools(home))}
    items = by_path(legacy.sweep(env, "apply", tool_dir=tools(home)))
    assert ndf.is_symlink() and items[ndf].action == "kept"
    assert relay.exists() and (relay.parent / "relay.root").exists()


def test_registry_is_read_once_per_sweep(home, env, monkeypatch):
    entries(home)
    calls = []
    real = account_registry.names
    monkeypatch.setattr(account_registry, "names", lambda store: calls.append(store) or real(store))
    for mode in ("status", "plan", "apply"):
        calls.clear()
        legacy.sweep(env, mode)
        assert len(calls) == 1


def test_kept_range_follows_the_with_column(home, env, monkeypatch):
    relay = entries(home)
    put(home / ".local" / "bin" / "ndf", "#!/bin/sh\necho mine\n", 0o755)
    real = facts.rows

    def rows(name, **where):
        got = real(name, **where)
        if name != TABLE:
            return got
        return tuple({**r, "with": []} if r["id"] == "bin-ndf" else r for r in got)

    monkeypatch.setattr(facts, "rows", rows)
    legacy.sweep(env, "apply")
    assert not relay.exists()


def test_uv_link_repointed_to_another_executable_is_an_upstream(home, env):
    relay = entries(home)
    ndf = home / ".local" / "bin" / "ndf"
    ndf.unlink()
    target = uv_link(home, ndf)
    mine = put(target.parent / "mine", f'#!/bin/sh\nexec python3 {relay} "$@"\n', 0o755)
    ndf.unlink()
    ndf.symlink_to(mine)
    assert ndf in {i.path for i in legacy.sweep(env, "status", tool_dir=tools(home))}
    legacy.sweep(env, "apply", tool_dir=tools(home))
    assert ndf.is_symlink() and relay.exists()


def test_continued_line_keeps_every_relay_the_script_may_call(home, env):
    relay = entries(home)
    other = home / "other"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    body = f'#!/bin/sh\nif [ -f {relay} ]; then exec python3 {relay} "$@"\nelse exec python3 {other}/ndf/\\\nrelay.py "$@"; fi\n'
    put(home / ".local" / "bin" / "ndf", body, 0o755)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert relay.exists() and other_relay.exists()


def test_relative_relay_path_keeps_every_relay(home, env):
    relay = entries(home)
    put(home / ".local" / "bin" / "ndf", f'#!/bin/sh\n# {relay}\nexec python3 ndf/relay.py "$@"\n', 0o755)
    legacy.sweep(env, "apply")
    assert relay.exists()


def test_link_to_another_accounts_relay_keeps_its_target(home, env, monkeypatch):
    store = home / "store"
    accounts = []
    for name in ("acc1", "acc2"):
        put(store / name / "account.json", "{}")
        accounts.append(store / name)
    monkeypatch.setattr(account_registry, "store_dir", lambda environ: store)
    shared = put(accounts[1] / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    records(accounts[1] / "ndf")
    link = accounts[0] / "ndf" / "relay.py"
    link.parent.mkdir()
    link.symlink_to(shared)
    items = by_path(legacy.sweep(env, "apply"))
    assert link.is_symlink() and shared.exists() and (accounts[1] / "ndf" / "relay.root").exists()
    assert items[shared].action == "kept" and "リンク" in items[shared].reason


def test_comment_ending_with_backslash_does_not_hide_the_next_call(home, env):
    relay = entries(home)
    other = home / "other"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    body = f'#!/bin/sh\nif [ -f {relay} ]; then exec python3 {relay} "$@"; fi\n# B へ \\\nexec python3 {other_relay} "$@"\n'
    put(home / ".local" / "bin" / "ndf", body, 0o755)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert relay.exists() and other_relay.exists()


def test_lone_version_is_kept(home, env):
    version = put(home / ".claude" / "ndf" / "relay.version", "11.2.2\n")
    items = by_path(legacy.sweep(env, "apply"))
    assert version.exists() and items[version].action == "kept"


def test_hash_inside_a_word_keeps_every_relay(home, env):
    relay = entries(home)
    other = home / "b#alt"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    body = f'#!/bin/sh\nif [ -f {relay} ]; then exec python3 {relay} "$@"; fi\nexec python3 {other_relay} "$@"\n'
    put(home / ".local" / "bin" / "ndf", body, 0o755)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert relay.exists() and other_relay.exists()


def test_same_slot_pointing_to_different_paths_is_not_the_shipped_form():
    loader = '# ndf のラッパー（/ndf:install-wrapper uninstall で外れる）\n[ -f "$HOME/.claude/ndf/shellrc" ] && . "/etc/mine"\n'
    assert legacy.shipped_lines(loader, "ndf-relay-sh", any_path) == (False, 1)
    assert legacy.shipped_lines(SHELLRC_BODY.replace('python3 "$HOME', 'python3 "/opt', 1), "shellrc", any_path)[0] is False


@pytest.mark.parametrize(
    "path",
    ["/a/relay.py;true", "'/a b/relay.py';rm -f x", "/a/relay.py&&true", '"$HOME/.claude/ndf/relay.py"'],
)
def test_path_followed_by_a_command_or_not_in_the_11x_quoting_is_kept(path):
    assert legacy.shipped_lines(shipped_text("bin-ndf-relay", copy=path), "bin-ndf-relay", any_path) == (False, 1)


def test_10x_path_with_a_command_after_the_quote_is_kept():
    loader = LOADER_BODY.replace('. "$HOME/.claude/ndf/shellrc"', '. "$HOME/.claude/ndf/shellrc"; echo hi')
    assert legacy.shipped_lines(loader, "ndf-relay-sh", any_path)[0] is False


def test_linked_script_is_not_read_and_keeps_every_relay(home, env):
    relay = entries(home)
    other = home / "other"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    real = put(home / "dotfiles" / "ndf", f'#!/bin/sh\nexec python3 {relay} "$@"\n', 0o755)
    ndf = home / ".local" / "bin" / "ndf"
    ndf.unlink()
    ndf.symlink_to(real)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert relay.exists() and other_relay.exists()


def test_file_replaced_after_judging_is_kept_with_what_it_reads(home, env, monkeypatch):
    relay = entries(home)
    script = home / ".local" / "bin" / "ndf-relay"
    real = legacy.shipped_lines

    def edit_after_judging(text, row_id, known):
        got = real(text, row_id, known)
        if row_id == "bin-ndf-relay":
            fresh = script.with_name("ndf-relay.new")
            fresh.write_text(text + "echo mine\n", encoding="utf-8")
            os.replace(fresh, script)
        return got

    monkeypatch.setattr(legacy, "shipped_lines", edit_after_judging)
    items = by_path(legacy.sweep(env, "apply"))
    assert script.read_text().endswith("echo mine\n") and items[script].action == "kept"
    assert relay.exists()


def test_uv_link_outside_the_checked_tool_dir_is_an_upstream(home, env):
    relay = entries(home)
    ndf = home / ".local" / "bin" / "ndf"
    ndf.unlink()
    uv_link(home, ndf)
    assert ndf in {i.path for i in legacy.sweep(env, "status")}
    assert ndf in {i.path for i in legacy.sweep(env, "status", tool_dir=home / "elsewhere")}
    legacy.sweep(env, "apply", tool_dir=home / "elsewhere")
    assert ndf.is_symlink() and relay.exists()


def test_linked_receipt_is_not_read(home, env):
    entries(home)
    ndf = home / ".local" / "bin" / "ndf"
    ndf.unlink()
    uv_link(home, ndf)
    receipt = tools(home) / "ndf-cli" / "uv-receipt.toml"
    moved = put(home / "dotfiles" / "receipt.toml", receipt.read_text())
    receipt.unlink()
    receipt.symlink_to(moved)
    assert ndf in {i.path for i in legacy.sweep(env, "status", tool_dir=tools(home))}


def test_escaped_blank_before_hash_is_part_of_the_called_path(home, env):
    relay = entries(home)
    other = home / "b #alt"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    escaped = str(other_relay).replace(" ", "\\ ")
    body = f'#!/bin/sh\nif [ -f {relay} ]; then exec python3 {relay} "$@"; fi\nexec python3 {escaped} "$@"\n'
    put(home / ".local" / "bin" / "ndf", body, 0o755)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert relay.exists() and other_relay.exists()


def test_hash_in_a_comment_does_not_keep_relays_the_script_does_not_call(home, env):
    relay = entries(home)
    other = home / "other"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    body = f'#!/bin/sh\n# 手順: https://example.com/guide#section\nexec python3 {relay} "$@"\n'
    put(home / ".local" / "bin" / "ndf", body, 0o755)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert relay.exists() and not other_relay.exists()


def test_records_beside_a_kept_relay_say_it_is_still_used(home, env):
    relay = entries(home)
    put(home / ".local" / "bin" / "ndf", "#!/bin/sh\necho mine\n", 0o755)
    items = by_path(legacy.sweep(env, "apply"))
    root = relay.parent / "relay.root"
    assert items[relay].action == "kept" and items[root].action == "kept"
    # 残した上流（ここでは利用者の ndf）を理由に示し、手で消してよいとは案内しない
    assert "ndf を残す" in items[root].reason and "手でも削除しない" in items[root].reason


def test_script_calling_a_path_old_ndf_could_not_write_is_kept(home, env):
    relay = entries(home)
    script = put(home / ".local" / "bin" / "ndf-relay", shipped_text("bin-ndf-relay", copy="/opt/my-launcher.py"), 0o755)
    items = by_path(legacy.sweep(env, "apply"))
    assert script.exists() and items[script].action == "kept" and "1 行" in items[script].reason
    assert relay.exists()


def test_script_written_for_a_relative_claude_config_dir_is_removed(home, env, monkeypatch):
    monkeypatch.chdir(home)
    relay = put(home / "rel" / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    script = put(home / ".local" / "bin" / "ndf-relay", shipped_text("bin-ndf-relay", copy="rel/ndf/relay.py"), 0o755)
    items = by_path(legacy.sweep({**env, "CLAUDE_CONFIG_DIR": "rel"}, "apply"))
    assert items[script].action == "removed" and not script.exists()
    assert not relay.exists()


def test_receipt_behind_a_linked_tool_env_is_not_read(home, env):
    entries(home)
    ndf = home / ".local" / "bin" / "ndf"
    ndf.unlink()
    real_env = home / "elsewhere" / "ndf-cli"
    put(real_env / "bin" / "ndf", "#!/bin/sh\n", 0o755)
    put(real_env / "uv-receipt.toml", f'[tool]\nentrypoints = [{{ name = "ndf", install-path = "{ndf}" }}]\n')
    tools(home).mkdir()
    (tools(home) / "ndf-cli").symlink_to(real_env)
    ndf.symlink_to(tools(home) / "ndf-cli" / "bin" / "ndf")
    assert ndf in {i.path for i in legacy.sweep(env, "status", tool_dir=tools(home))}


def test_launcher_saved_again_right_after_removal_keeps_what_it_calls(home, env, monkeypatch):
    relay = entries(home)
    script = home / ".local" / "bin" / "ndf-relay"
    saved = f'#!/bin/sh\nexec python3 {relay} "$@"\n'
    real = Path.unlink

    def save_right_after(self, *a, **k):
        got = real(self, *a, **k)
        if self == script:
            script.write_text(saved, encoding="utf-8")
        return got

    monkeypatch.setattr(Path, "unlink", save_right_after)
    items = legacy.sweep(env, "apply")
    assert script.read_text() == saved and relay.exists()
    assert ("kept", script) in {(i.action, i.path) for i in items}


def test_file_with_another_hard_link_is_kept(home, env):
    relay = entries(home)
    script = home / ".local" / "bin" / "ndf-relay"
    os.link(script, home / "ndf-relay.backup")
    items = by_path(legacy.sweep(env, "apply"))
    assert script.exists() and items[script].action == "kept" and "ハードリンク" in items[script].reason
    assert relay.exists()


def test_script_pointing_to_an_alias_of_the_relay_is_kept(home, env):
    relay = entries(home)
    alias = home / "alias"
    alias.symlink_to(home / ".claude")
    script = put(home / ".local" / "bin" / "ndf-relay", shipped_text("bin-ndf-relay", copy=str(alias / "ndf" / "relay.py")), 0o755)
    items = by_path(legacy.sweep(env, "apply"))
    assert script.exists() and items[script].action == "kept"
    assert relay.exists()


def test_records_pointed_to_by_a_link_say_not_to_delete_while_it_remains(home, env, monkeypatch):
    store = home / "store"
    for name in ("acc1", "acc2"):
        put(store / name / "account.json", "{}")
    monkeypatch.setattr(account_registry, "store_dir", lambda environ: store)
    root = put(store / "acc2" / "ndf" / "relay.root", "/x\n")
    link = store / "acc1" / "ndf" / "relay.root"
    link.parent.mkdir()
    link.symlink_to(root)
    items = by_path(legacy.sweep(env, "apply"))
    assert "参照元が残る間" in items[root].reason and "ほかのコンテナ" in items[root].reason


def test_bracket_pattern_keeps_every_relay(home, env):
    relay = entries(home)
    other = home / "b#account"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    pattern = str(other_relay).replace("account", "accoun[t]")
    body = f'#!/bin/sh\nif [ -f {relay} ]; then exec python3 {relay} "$@"; fi\nexec python3 {pattern} "$@"\n'
    put(home / ".local" / "bin" / "ndf", body, 0o755)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert relay.exists() and other_relay.exists()


def test_records_without_a_relay_say_to_check_other_containers(home, env):
    version = put(home / ".claude" / "ndf" / "relay.version", "11.2.2\n")
    items = by_path(legacy.sweep(env, "apply"))
    assert "ほかのコンテナ" in items[version].reason and "relay.py の本文" not in items[version].reason


def test_script_pointing_through_dot_dot_is_kept(home, env):
    relay = entries(home)
    (home / "alias").mkdir()
    spelled = f"{home}/alias/../.claude/ndf/relay.py"
    script = put(home / ".local" / "bin" / "ndf-relay", shipped_text("bin-ndf-relay", copy=spelled), 0o755)
    items = by_path(legacy.sweep(env, "apply"))
    assert script.exists() and items[script].action == "kept"
    assert relay.exists()


def test_script_written_with_the_real_path_of_a_linked_claude_dir_is_removed(home, env):
    real = home / "real-claude"
    relay = put(real / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    (home / ".claude").symlink_to(real)
    script = put(home / ".local" / "bin" / "ndf-relay", shipped_text("bin-ndf-relay", copy=str(relay)), 0o755)
    items = by_path(legacy.sweep(env, "apply"))
    assert items[script].action == "removed" and not script.exists()
    assert not relay.exists()


def test_launcher_saved_again_before_the_relay_is_judged_keeps_the_relay(home, env, monkeypatch):
    relay = entries(home)
    script = home / ".local" / "bin" / "ndf-relay"
    later = home / ".local" / "bin" / "ndf"
    saved = f'#!/bin/sh\nexec python3 {relay} "$@"\n'
    real = Path.unlink

    def save_while_removing_the_next(self, *a, **k):
        got = real(self, *a, **k)
        if self == later:
            script.write_text(saved, encoding="utf-8")
        return got

    monkeypatch.setattr(Path, "unlink", save_while_removing_the_next)
    items = legacy.sweep(env, "apply")
    assert script.read_text() == saved and relay.exists()
    assert ("kept", script) in {(i.action, i.path) for i in items}


def test_11x_script_respelled_like_10x_is_kept(home, env, monkeypatch):
    monkeypatch.chdir(home)
    put(home / "cfg" / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    text = shipped_text("bin-ndf-relay", copy="./cfg/ndf/relay.py")
    known = legacy.known_paths({**env, "CLAUDE_CONFIG_DIR": "./cfg"}, legacy.config_dirs({**env, "CLAUDE_CONFIG_DIR": "./cfg"}))
    assert legacy.shipped_lines(text, "bin-ndf-relay", known)[0] is False
    assert legacy.shipped_lines(shipped_text("bin-ndf-relay", copy="cfg/ndf/relay.py"), "bin-ndf-relay", known) == (True, 0)


def test_launcher_saved_again_while_the_relay_is_read_keeps_the_relay(home, env, monkeypatch):
    relay = entries(home)
    script = home / ".local" / "bin" / "ndf-relay"
    saved = f'#!/bin/sh\nexec python3 {relay} "$@"\n'
    real = legacy.shipped_lines

    def save_while_reading_the_relay(text, row_id, known):
        if row_id == "relay-py":
            script.write_text(saved, encoding="utf-8")
        return real(text, row_id, known)

    monkeypatch.setattr(legacy, "shipped_lines", save_while_reading_the_relay)
    legacy.sweep(env, "apply")
    assert script.read_text() == saved and relay.exists()


def test_shellrc_saved_again_for_another_account_keeps_that_relay(home, env, monkeypatch):
    other = home / "other"
    other_relay = put(other / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    shellrc = put(home / ".claude" / "ndf" / "shellrc", SHELLRC_BODY)
    saved = f'function claude {{ python3 {other_relay} run "$@"; }}\n'
    real = Path.unlink

    def save_right_after(self, *a, **k):
        got = real(self, *a, **k)
        if self == shellrc:
            shellrc.write_text(saved, encoding="utf-8")
        return got

    monkeypatch.setattr(Path, "unlink", save_right_after)
    legacy.sweep({**env, "NDF_SHARED_CONFIG_DIR": str(home / ".claude"), "CLAUDE_CONFIG_DIR": str(other)}, "apply")
    assert shellrc.read_text() == saved and other_relay.exists()


def test_restored_shellrc_pointed_to_another_account_later_keeps_that_relay(home, env, monkeypatch):
    b, c = home / "b", home / "c"
    relay_b = put(b / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    relay_c = put(c / "ndf" / "relay.py", shipped_text("relay-py", code="2"), 0o755)
    shellrc = put(home / ".claude" / "ndf" / "shellrc", SHELLRC_BODY)
    real_unlink = Path.unlink
    real_lines = legacy.shipped_lines
    judged = []

    def restore_for_b(self, *a, **k):
        got = real_unlink(self, *a, **k)
        if self == shellrc:
            shellrc.write_text(f'function claude {{ python3 {relay_b} run "$@"; }}\n', encoding="utf-8")
        return got

    def repoint_to_c(text, row_id, known):
        if row_id == "relay-py":
            judged.append(row_id)
            if len(judged) == 2:
                shellrc.write_text(f'function claude {{ python3 {relay_c} run "$@"; }}\n', encoding="utf-8")
        return real_lines(text, row_id, known)

    monkeypatch.setattr(Path, "unlink", restore_for_b)
    monkeypatch.setattr(legacy, "shipped_lines", repoint_to_c)
    legacy.sweep({**env, "CLAUDE_CONFIG_DIR": str(b), "NDF_SHARED_CONFIG_DIR": str(c)}, "apply")
    assert relay_b.exists() and relay_c.exists()


def test_brace_expansion_makes_the_called_relay_unknown():
    assert legacy._script_words('python3 /accounts/{c,d}/ndf/relay.py run "$@"') is None
    assert legacy._script_words('function claude { python3 /a/ndf/relay.py run "$@"; }') is not None


@pytest.mark.parametrize(
    ("text", "words"),
    [
        pytest.param("", set(), id="empty"),
        pytest.param("a  b;c|d\n", {"a", "b", "c", "d"}, id="blanks-and-operators"),
        pytest.param("'' x", {"", "x"}, id="an-empty-quote-is-a-word"),
        pytest.param("a'b c'\"d e\"\\ f", {"ab cd e f"}, id="quotes-join-one-word"),
        pytest.param("a # [x] {y} 'z \\\nb", {"a", "b"}, id="comment-to-the-line-end"),
        pytest.param("a #b", {"a"}, id="comment-to-the-text-end"),
        pytest.param("/b#alt \\ #alt ''#c", {"/b#alt", " #alt", "#c"}, id="hash-inside-a-word"),
        pytest.param("{ a; } [ b ]", {"{", "a", "}", "[", "b", "]"}, id="lone-brackets"),
        pytest.param("]a[ }b{", {"]a[", "}b{"}, id="closed-before-opened"),
        pytest.param("a[b}", {"a[b}"}, id="unmatched-kinds"),
        pytest.param("'['x] '{'y}", {"[x]", "{y}"}, id="quoted-openers"),
        pytest.param("accoun[t]", None, id="bracket-expansion"),
        pytest.param("{1..3}", None, id="brace-expansion"),
        pytest.param("a 'b", None, id="unclosed-single"),
        pytest.param('a "b', None, id="unclosed-double"),
        pytest.param("a \\\nb", None, id="line-continuation"),
    ],
)
def test_script_words_splits_like_the_shell_or_gives_up(text, words):
    """現状固定: 今の実装の出力を期待値にした（#7309）。"""
    assert legacy._script_words(text) == words


def test_receipt_is_read_once_per_sweep(home, env, monkeypatch):
    entries(home)
    for name in ("ndf", "ndf-relay"):
        (home / ".local" / "bin" / name).unlink()
    uv_link(home, home / ".local" / "bin" / "ndf")
    calls = []
    real = legacy._read_receipt
    monkeypatch.setattr(legacy, "_read_receipt", lambda tool_dir: calls.append(tool_dir) or real(tool_dir))
    legacy.sweep(env, "status", tool_dir=tools(home))
    assert len(calls) == 1


def test_receipt_with_a_broken_entry_is_not_used_and_an_empty_one_is(home):
    env_dir = tools(home) / "ndf-cli"
    put(env_dir / "uv-receipt.toml", '[tool]\nentrypoints = [{ install-path = "/x/ndf" }]\n')
    assert legacy.uv_entrypoints(tools(home)) is None
    put(env_dir / "uv-receipt.toml", "[tool]\nentrypoints = []\n")
    assert legacy.uv_entrypoints(tools(home)).items == ()


def test_receipt_read_before_the_tool_env_was_replaced_is_not_used(home):
    ndf = home / ".local" / "bin" / "ndf"
    ndf.parent.mkdir(parents=True)
    uv_link(home, ndf)
    entries = legacy.uv_entrypoints(tools(home))
    assert legacy.is_uv_link(ndf, tools(home), entries)
    (tools(home) / "ndf-cli").rename(tools(home) / "old")
    (tools(home) / "ndf-cli").symlink_to(tools(home) / "old")
    assert not legacy.is_uv_link(ndf, tools(home), entries)


def test_receipt_is_not_read_when_no_link_is_at_the_entry_points(home, env, monkeypatch):
    entries(home)
    calls = []
    real = legacy._read_receipt
    monkeypatch.setattr(legacy, "_read_receipt", lambda tool_dir: calls.append(tool_dir) or real(tool_dir))
    legacy.sweep(env, "status", tool_dir=tools(home))
    legacy.sweep(env, "plan", tool_dir=tools(home))
    assert calls == []


def test_link_replaced_by_a_launcher_while_reading_the_receipt_is_not_a_uv_link(home, env, monkeypatch):
    ndf = home / ".local" / "bin" / "ndf"
    ndf.parent.mkdir(parents=True)
    uv_link(home, ndf)
    real = legacy._read_receipt

    def replace_while_reading(tool_dir):
        got = real(tool_dir)
        ndf.unlink()
        ndf.write_text('#!/bin/sh\nexec python3 "$HOME/.claude/ndf/relay.py" run "$@"\n', encoding="utf-8")
        return got

    monkeypatch.setattr(legacy, "_read_receipt", replace_while_reading)
    assert not legacy._Sweep(env, "status", frozenset(), tools(home)).uv_link(ndf)


def test_uv_link_in_sweep_inspects_the_link_once(home, env, monkeypatch):
    ndf = home / ".local" / "bin" / "ndf"
    ndf.parent.mkdir(parents=True)
    uv_link(home, ndf)
    swept = legacy._Sweep(env, "status", frozenset(), tools(home))
    assert swept.uv_link(ndf)
    checks = []
    real_readlink, real_is_symlink = os.readlink, Path.is_symlink
    monkeypatch.setattr(legacy.os, "readlink", lambda p, *a, **k: checks.append(p) or real_readlink(p, *a, **k))
    monkeypatch.setattr(Path, "is_symlink", lambda self: checks.append(self) or real_is_symlink(self))
    assert swept.uv_link(ndf)
    assert [Path(c) for c in checks if Path(c) == ndf] == [ndf]


def test_uv_link_replaced_by_a_launcher_before_the_relay_is_removed_keeps_the_relay(home, env, monkeypatch):
    relay = entries(home)
    ndf = home / ".local" / "bin" / "ndf"
    ndf.unlink()
    uv_link(home, ndf)
    assert legacy._Sweep(env, "status", frozenset(), tools(home)).uv_link(ndf)
    launcher = f'#!/bin/sh\nexec python3 {relay} "$@"\n'
    real = legacy._old_removable

    def replace_while_judging_the_relay(path, row, known):
        if row["id"] == "relay-py" and ndf.is_symlink():
            ndf.unlink()
            ndf.write_text(launcher, encoding="utf-8")
        return real(path, row, known)

    monkeypatch.setattr(legacy, "_old_removable", replace_while_judging_the_relay)
    items = by_path(legacy.sweep(env, "apply", tool_dir=tools(home)))
    assert not legacy._Sweep(env, "status", frozenset(), tools(home)).uv_link(ndf)
    assert ndf.read_text() == launcher and relay.exists()
    assert items[ndf].action == "kept" and items[relay].action == "kept"
