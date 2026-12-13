from __future__ import annotations

import fcntl
import json
from pathlib import Path

import pytest

from ndf import identity

PLUGIN_ROOT = Path(__file__).resolve().parents[2]


# make_plugin の manifest の既定（plugin.json を名前とバージョンから書く）
FROM_NAME = object()


def make_plugin(base: Path, dirname: str, name: str, manifest: object = FROM_NAME) -> Path:
    """プラグインの根を作る。`manifest` が文字ならその中身で plugin.json を書き、None なら plugin.json を書かない。"""
    root = base / "plugins" / dirname
    (root / ".claude-plugin").mkdir(parents=True)
    if manifest is FROM_NAME:
        manifest = json.dumps({"name": name, "version": "1.0.0"})
    if manifest is not None:
        (root / ".claude-plugin" / "plugin.json").write_text(str(manifest))
    return root


@pytest.fixture
def use_plugin(tmp_path, monkeypatch):
    """`plugin.json` の name が `name` のプラグインを作り、自分の根として指す関数。作った根を返す。"""

    def use(name: str) -> Path:
        root = make_plugin(tmp_path, "x", name)
        monkeypatch.setattr(identity, "ROOT", root)
        return root

    return use


def test_load_reads_name_from_plugin_json_regardless_of_dirname(tmp_path, use_plugin):
    root = use_plugin("renamed")

    ident = identity.load()

    assert ident == identity.PluginIdentity(root=root, name="renamed", prefix="renamed:", state_dir=tmp_path / "state" / "renamed")


def test_load_does_not_take_the_root_from_the_environment(tmp_path, monkeypatch):
    # 3367-4: 根は自分の位置の 1 通りで求め、ほかのプラグインの CLAUDE_PLUGIN_ROOT は違うと記すだけ
    other = make_plugin(tmp_path, "old", "ndf")
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(other))

    ident = identity.load()

    assert ident.root == PLUGIN_ROOT
    assert ident.foreign_root == other


def test_load_checks_the_callers_root_that_the_entrypoint_kept(monkeypatch, tmp_path):
    # bin/ndf は CLAUDE_PLUGIN_ROOT を自分の根で上書きする。写した呼び出し元の値（NDF_CALLER_PLUGIN_ROOT）で確かめる
    other = make_plugin(tmp_path, "old", "ndf")
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(PLUGIN_ROOT))
    monkeypatch.setenv("NDF_CALLER_PLUGIN_ROOT", str(other))

    assert identity.load().foreign_root == other

    monkeypatch.setenv("NDF_CALLER_PLUGIN_ROOT", "")
    assert identity.load().foreign_root is None


def test_load_accepts_the_environment_naming_its_own_root(monkeypatch):
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(PLUGIN_ROOT))

    assert identity.load().foreign_root is None


def test_load_without_env_uses_own_location():
    ident = identity.load()

    manifest = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())
    assert ident.root == PLUGIN_ROOT
    assert ident.name == manifest["name"]


def test_load_uses_home_when_xdg_state_home_is_unset(tmp_path, monkeypatch, use_plugin):
    use_plugin("p")
    monkeypatch.delenv("XDG_STATE_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    assert identity.load().state_dir == tmp_path / "home" / ".local" / "state" / "p"


def test_ndf_state_home_is_the_root_before_xdg(tmp_path, monkeypatch, use_plugin):
    use_plugin("p")
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "service"))

    # サービスが渡した根の下にプラグイン名の保存先を作り、根そのものに触れない
    old = tmp_path / "service" / "old.json"
    old.parent.mkdir()
    old.write_text("{}")
    ident = identity.load()
    assert ident.state_dir == tmp_path / "service" / "p"
    identity.prepare_state_dir(ident)
    assert old.exists()


@pytest.mark.parametrize("content", [None, "{", "[]", '{"version": "1"}', '{"name": ""}'])
def test_load_raises_when_plugin_json_is_unreadable(tmp_path, monkeypatch, content):
    monkeypatch.setattr(identity, "ROOT", make_plugin(tmp_path, "broken", "p", manifest=content))

    with pytest.raises(identity.IdentityError):
        identity.load()


@pytest.fixture
def ident(tmp_path, monkeypatch, use_plugin):
    use_plugin("p")
    return identity.load()


def test_prepare_creates_state_dir_with_format_file(ident):
    assert identity.prepare_state_dir(ident) == ident.state_dir
    assert json.loads((ident.state_dir / "format.json").read_text()) == {"format": 1}
    assert sorted(p.name for p in ident.state_dir.iterdir()) == ["format.json"]


def test_prepare_keeps_what_the_state_dir_already_holds(ident):
    ident.state_dir.mkdir(parents=True)
    (ident.state_dir / "runs.db").write_text("old")

    identity.prepare_state_dir(ident)
    identity.prepare_state_dir(ident)

    assert (ident.state_dir / "runs.db").read_text() == "old"
    assert sorted(p.name for p in ident.state_dir.parent.iterdir()) == ["p"]


def test_prepare_writes_the_format_file_next_to_an_interrupted_one(ident):
    ident.state_dir.mkdir(parents=True)
    (ident.state_dir / ".format.json.99999.tmp").write_text("{")

    identity.prepare_state_dir(ident)

    assert (ident.state_dir / "format.json").exists()


def test_state_dir_in_follows_the_given_environment(tmp_path, use_plugin):
    use_plugin("p")
    assert identity.state_dir_in({"NDF_STATE_HOME": str(tmp_path / "s"), "XDG_STATE_HOME": str(tmp_path / "x")}) == tmp_path / "s" / "p"
    assert identity.state_dir_in({"XDG_STATE_HOME": str(tmp_path / "x")}) == tmp_path / "x" / "p"


def _lock_file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    return path


def test_lock_held_is_false_for_a_free_or_missing_lock_and_true_while_held(tmp_path):
    lock = _lock_file(tmp_path / "relay.lock")
    assert identity.lock_held(lock) is False
    assert identity.lock_held(tmp_path / "missing.lock") is False
    assert not (tmp_path / "missing.lock").exists()
    with open(lock) as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert identity.lock_held(lock) is True
