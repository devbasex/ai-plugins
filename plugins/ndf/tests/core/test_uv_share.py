"""依存物の共有（`ndf.core.uv_share`）の単体テスト（#5008 の受け入れ条件 1〜4）。

`run`（子のプロセス）と装置番号（`disk_space.device`）を差し替え、打つコマンドと環境変数を確かめる。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.core import disk_space, places, uv_share


def _done(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


class FakeRun:
    """`run` の差し替え。`uv cache dir` には `cache`、`uv sync` には `sync` の結果を返し、呼び出しを覚える。"""

    def __init__(self, cache=None, sync=None):
        self.cache, self.sync, self.calls = cache, sync or _done(), []

    def __call__(self, cmd, **kwargs):
        self.calls.append(SimpleNamespace(cmd=list(cmd), **kwargs))
        if list(cmd)[:3] == ["uv", "cache", "dir"]:
            if isinstance(self.cache, Exception):
                raise self.cache
            return self.cache
        if isinstance(self.sync, Exception):
            raise self.sync
        return self.sync

    def syncs(self):
        return [c for c in self.calls if c.cmd[:2] == ["uv", "sync"]]


@pytest.fixture
def env(tmp_path, monkeypatch):
    """worktree（`uv.lock` あり）・uv のキャッシュ・NDF の保存先を一時ディレクトリへ置き、装置番号を表で差し替える。"""
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / "uv.lock").write_text("", encoding="utf-8")
    default_cache = tmp_path / "home" / ".cache" / "uv"
    ndf_cache = tmp_path / "main" / ".ndf" / "var" / "uv-cache"
    fake = SimpleNamespace(
        wt=wt, default_cache=default_cache, ndf_cache=ndf_cache, devices={}, args=None, prepared=[], uv=True, resolved=[]
    )
    # 既定は全部が同じファイルシステム
    fake.devices = {wt: 1, default_cache: 1, ndf_cache: 1}

    def device(path):
        path = Path(path)
        current = path
        while current not in fake.devices:
            if current.parent == current:
                raise FileNotFoundError(2, "No such file", str(path))
            current = current.parent
        return current, fake.devices[current]

    def resolve(name, cwd, environ=None, **kwargs):
        fake.resolved.append(kwargs)
        return ndf_cache

    def prepare(name, cwd, environ=None, **kwargs):
        assert name == "uv-cache"
        fake.resolved.append(kwargs)
        if isinstance(fake.prepared, Exception):
            raise fake.prepared
        return ndf_cache

    monkeypatch.setattr(uv_share.disk_space, "device", device)
    monkeypatch.setattr(uv_share.places, "resolve", resolve)
    monkeypatch.setattr(uv_share.places, "prepare", prepare)
    monkeypatch.setattr(uv_share.shutil, "which", lambda name: "/usr/bin/uv" if fake.uv else None)
    monkeypatch.setattr(uv_share, "sync_args", lambda cwd: fake.args if fake.args is not None else ())
    for name in ("UV_PROJECT_ENVIRONMENT", "UV_PYTHON", "UV_LINK_MODE"):
        monkeypatch.delenv(name, raising=False)
    return fake


def _cache(env, path=None):
    return _done(out=f"{path or env.default_cache}\n")


# --- share_deps: 正常 ---


def test_share_deps_runs_uv_sync_frozen_in_worktree_root(env):
    run = FakeRun(cache=_cache(env))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.PREPARED
    (sync,) = run.syncs()
    assert sync.cmd == ["uv", "sync", "--frozen", "--project", str(env.wt), "--no-build", "--no-install-local", "--no-python-downloads"]
    assert sync.cwd == env.wt
    assert got.warning() is None


def test_share_deps_appends_configured_args_after_frozen_in_order(env):
    env.args = ("--all-extras", "--group=lint")
    run = FakeRun(cache=_cache(env))
    uv_share.share_deps(env.wt, run)
    assert run.syncs()[0].cmd[-2:] == ["--all-extras", "--group=lint"]


def test_share_deps_pins_project_environment_and_passes_checked_default_cache(env, monkeypatch):
    # 上位のワークスペースの中でも、作った .venv の絶対パスへ固定して上位の .venv を書き換えない
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", "/elsewhere/venv")
    monkeypatch.setenv("UV_WORKING_DIR", "/elsewhere")
    monkeypatch.setenv("VIRTUAL_ENV", "/elsewhere/venv")
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    run = FakeRun(cache=_cache(env))
    uv_share.share_deps(env.wt, run)
    sync_env = run.syncs()[0].env
    assert sync_env["UV_PROJECT_ENVIRONMENT"] == str((env.wt / ".venv").absolute())
    assert "UV_WORKING_DIR" not in sync_env
    assert "VIRTUAL_ENV" not in sync_env
    # 照会で確かめた既定のキャッシュも明示し、worktree の設定の cache-dir を同期で使わせない
    assert sync_env["UV_CACHE_DIR"] == str(env.default_cache)


def test_share_deps_queries_cache_outside_worktree_with_same_env_as_sync(env, monkeypatch):
    # worktree の uv の設定（cache-dir）を照会で読まず、照会と同期で UV_WORKING_DIR などをそろえて外す
    monkeypatch.setenv("UV_WORKING_DIR", "/elsewhere")
    run = FakeRun(cache=_cache(env))
    uv_share.share_deps(env.wt, run)
    query, sync = run.calls
    assert query.cwd == Path(env.wt.anchor)
    assert "UV_WORKING_DIR" not in query.env
    assert "UV_WORKING_DIR" not in sync.env


def test_share_deps_passes_python_version_from_python_version_file(env):
    (env.wt / ".python-version").write_text("# comment\n3.12\n", encoding="utf-8")
    run = FakeRun(cache=_cache(env))
    uv_share.share_deps(env.wt, run)
    cmd = run.syncs()[0].cmd
    assert cmd[cmd.index("--python") + 1] == "3.12"


@pytest.mark.parametrize("body", ["./tools/python\n", "/usr/bin/python3\n", "python3\n"])
def test_share_deps_skips_when_python_version_is_not_a_version(env, body):
    (env.wt / ".python-version").write_text(body, encoding="utf-8")
    run = FakeRun(cache=_cache(env))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.SKIPPED
    assert got.warning()
    assert run.calls == []


def test_share_deps_leaves_python_choice_to_uv_python_set_by_user(env, monkeypatch):
    (env.wt / ".python-version").write_text("./tools/python\n", encoding="utf-8")
    monkeypatch.setenv("UV_PYTHON", "3.13")
    run = FakeRun(cache=_cache(env))
    assert uv_share.share_deps(env.wt, run).result == uv_share.PREPARED
    assert "--python" not in run.syncs()[0].cmd


def test_share_deps_pins_the_sync_target_to_the_worktree_on_the_command_line(env, monkeypatch):
    # uv は引数を環境変数（UV_PROJECT・UV_WORKING_DIR）より先に使うので、引き継いだ値は同期先を変えない
    monkeypatch.setenv("UV_PROJECT", "/elsewhere")
    run = FakeRun(cache=_cache(env))
    uv_share.share_deps(env.wt, run)
    cmd = run.syncs()[0].cmd
    assert cmd[cmd.index("--project") + 1] == str(env.wt)


def test_share_deps_passes_ndf_cache_when_default_cache_is_on_another_filesystem(env):
    env.devices[env.default_cache] = 2
    run = FakeRun(cache=_cache(env))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.PREPARED
    assert run.syncs()[0].env["UV_CACHE_DIR"] == str(env.ndf_cache)
    assert got.cache == env.ndf_cache


def test_share_deps_cache_query_and_sync_share_one_time_budget(env, monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(uv_share.time, "monotonic", lambda: clock.now)

    class Slow(FakeRun):
        def __call__(self, cmd, **kwargs):
            if list(cmd)[:3] == ["uv", "cache", "dir"]:
                clock.now += 30
            return super().__call__(cmd, **kwargs)

    run = Slow(cache=_cache(env))
    uv_share.share_deps(env.wt, run)
    seconds = uv_share.limits.value(uv_share.POLICY, "seconds")
    query, sync = run.calls
    assert query.timeout == seconds
    assert sync.timeout == seconds - 30


def test_share_deps_resolves_and_prepares_ndf_cache_without_migrating(env):
    env.devices[env.default_cache] = 2
    uv_share.share_deps(env.wt, FakeRun(cache=_cache(env)))
    assert env.resolved and all(kw == {"migrate": False} for kw in env.resolved)


class Copying(FakeRun):
    """`uv sync` でリンク数 1 のファイルを入れる。"""

    def __init__(self, site, **kwargs):
        super().__init__(**kwargs)
        self.site = site

    def __call__(self, cmd, **kwargs):
        if list(cmd)[:2] == ["uv", "sync"]:
            (self.site / "six-1.0.dist-info").mkdir(parents=True)
            (self.site / "six.py").write_text("x", encoding="utf-8")
        return super().__call__(cmd, **kwargs)


def test_share_deps_skips_and_warns_when_uv_link_mode_is_copy(env, monkeypatch):
    monkeypatch.setenv("UV_LINK_MODE", "copy")
    site = env.wt / ".venv" / "lib" / "python3.13" / "site-packages"
    got = uv_share.share_deps(env.wt, Copying(site, cache=_cache(env)))
    assert got.result == uv_share.SKIPPED
    assert "copy" in got.warning()
    assert (site / "six.py").exists()


@pytest.mark.parametrize("mode", [None, "clone"])
def test_share_deps_unverified_without_warning_when_link_count_is_one(env, monkeypatch, mode):
    # clone（コピーオンライトの複製）も複写もリンク数 1 で、設定ファイルの link-mode は読まないので共有を確かめられない
    if mode:
        monkeypatch.setenv("UV_LINK_MODE", mode)
    (env.wt / "uv.toml").write_text('link-mode = "hardlink"\n', encoding="utf-8")
    site = env.wt / ".venv" / "lib" / "python3.13" / "site-packages"
    got = uv_share.share_deps(env.wt, Copying(site, cache=_cache(env)))
    assert got.result == uv_share.UNVERIFIED
    assert got.warning() is None
    assert (site / "six.py").exists()


def test_share_deps_skips_when_hardlink_mode_fell_back_to_copy(env, monkeypatch):
    monkeypatch.setenv("UV_LINK_MODE", "hardlink")
    site = env.wt / ".venv" / "lib" / "python3.13" / "site-packages"
    assert uv_share.share_deps(env.wt, Copying(site, cache=_cache(env))).result == uv_share.SKIPPED


def test_share_deps_prepared_when_installed_files_are_hard_links(env, tmp_path):
    site = env.wt / ".venv" / "lib" / "python3.13" / "site-packages"
    source = tmp_path / "cache-file.py"
    source.write_text("x", encoding="utf-8")

    class Linking(FakeRun):
        def __call__(self, cmd, **kwargs):
            if list(cmd)[:2] == ["uv", "sync"]:
                (site / "pkg").mkdir(parents=True)
                (site / "pkg" / "__init__.py").hardlink_to(source)
            return super().__call__(cmd, **kwargs)

    assert uv_share.share_deps(env.wt, Linking(cache=_cache(env))).result == uv_share.PREPARED


# --- share_deps: 打たない・失敗 ---


def test_share_deps_skips_without_uv_lock_and_does_not_warn(env):
    (env.wt / "uv.lock").unlink()
    run = FakeRun(cache=_cache(env))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.SKIPPED
    assert got.warning() is None
    assert run.calls == []


def test_share_deps_skips_when_uv_is_missing_and_warns(env):
    env.uv = False
    run = FakeRun(cache=_cache(env))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.SKIPPED
    assert got.warning()
    assert run.calls == []


def test_share_deps_skips_when_venv_already_exists_and_keeps_it(env):
    (env.wt / ".venv").mkdir()
    (env.wt / ".venv" / "keep").write_text("x", encoding="utf-8")
    run = FakeRun(cache=_cache(env))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.SKIPPED
    assert (env.wt / ".venv" / "keep").exists()
    assert run.syncs() == []


def test_share_deps_skips_when_both_caches_are_on_another_filesystem(env):
    env.devices[env.default_cache] = 2
    env.devices[env.ndf_cache] = 3
    run = FakeRun(cache=_cache(env))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.SKIPPED
    assert got.warning()
    assert run.syncs() == []


def test_share_deps_skips_when_ndf_cache_cannot_be_prepared(env):
    env.devices[env.default_cache] = 2
    env.prepared = places.PlaceError("precondition", "作れない")
    got = uv_share.share_deps(env.wt, FakeRun(cache=_cache(env)))
    assert got.result == uv_share.SKIPPED
    assert "作れない" in got.warning()


def test_share_deps_fails_without_running_uv_when_setting_is_invalid(env, monkeypatch):
    def broken(cwd):
        raise disk_space.FloorInvalid("設定の deps.uv_sync_args が規則に合わない")

    monkeypatch.setattr(uv_share, "sync_args", broken)
    run = FakeRun(cache=_cache(env))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.FAILED
    assert "deps.uv_sync_args" in got.warning()
    assert run.syncs() == []


def test_share_deps_fails_removes_its_own_partial_venv_and_hides_stderr(env):
    class Partial(FakeRun):
        def __call__(self, cmd, **kwargs):
            if list(cmd)[:2] == ["uv", "sync"]:
                (env.wt / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
            return super().__call__(cmd, **kwargs)

    err = "error: invalid index URL https://user:s3cret@example.invalid/simple"
    run = Partial(cache=_cache(env), sync=_done(code=2, err=err))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.FAILED
    assert not (env.wt / ".venv").exists()
    assert "s3cret" not in got.warning()
    assert "s3cret" not in json.dumps(got.item())
    assert "終了コード 2" in got.warning()
    assert run.syncs()[0].stderr == subprocess.DEVNULL


def test_share_deps_failure_keeps_a_venv_replaced_by_someone_else(env, tmp_path):
    class Replaced(FakeRun):
        def __call__(self, cmd, **kwargs):
            if list(cmd)[:2] == ["uv", "sync"]:
                (env.wt / ".venv").rename(tmp_path / "ours")
                (env.wt / ".venv").mkdir()
                (env.wt / ".venv" / "keep").write_text("x", encoding="utf-8")
            return super().__call__(cmd, **kwargs)

    got = uv_share.share_deps(env.wt, Replaced(cache=_cache(env), sync=_done(code=2)))
    assert got.result == uv_share.FAILED
    assert (env.wt / ".venv" / "keep").exists()


def test_share_deps_failure_does_not_follow_a_venv_symlink(env, tmp_path):
    target = tmp_path / "users-venv"
    target.mkdir()
    (target / "keep").write_text("x", encoding="utf-8")

    class Linked(FakeRun):
        def __call__(self, cmd, **kwargs):
            if list(cmd)[:2] == ["uv", "sync"]:
                (env.wt / ".venv").rmdir()
                (env.wt / ".venv").symlink_to(target)
            return super().__call__(cmd, **kwargs)

    got = uv_share.share_deps(env.wt, Linked(cache=_cache(env), sync=_done(code=2)))
    assert got.result == uv_share.FAILED
    assert (target / "keep").exists()


def test_share_deps_fails_on_timeout_and_removes_partial_venv(env):
    class Partial(FakeRun):
        def __call__(self, cmd, **kwargs):
            if list(cmd)[:2] == ["uv", "sync"]:
                (env.wt / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
            return super().__call__(cmd, **kwargs)

    run = Partial(cache=_cache(env), sync=subprocess.TimeoutExpired(["uv"], 600))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.FAILED
    assert not (env.wt / ".venv").exists()
    assert got.warning()


def test_share_deps_fails_when_uv_cannot_start(env):
    run = FakeRun(cache=_cache(env), sync=FileNotFoundError(2, "No such file", "uv"))
    assert uv_share.share_deps(env.wt, run).result == uv_share.FAILED
    assert not (env.wt / ".venv").exists()


# --- choose_cache ---


def test_choose_cache_default_on_same_filesystem_passes_nothing(env):
    assert uv_share.choose_cache(env.wt, FakeRun(cache=_cache(env))) == (env.default_cache, False, "")


def test_choose_cache_uses_nearest_existing_parent_of_default_cache(env):
    del env.devices[env.default_cache]
    env.devices[env.default_cache.parent.parent.parent] = 1
    deep = env.default_cache / "wheels"
    assert uv_share.choose_cache(env.wt, FakeRun(cache=_cache(env, deep))) == (deep, False, "")


def test_choose_cache_other_default_and_same_ndf_cache_passes_env(env):
    env.devices[env.default_cache] = 2
    assert uv_share.choose_cache(env.wt, FakeRun(cache=_cache(env))) == (env.ndf_cache, True, "")


def test_choose_cache_tries_ndf_cache_when_uv_cache_dir_fails(env):
    assert uv_share.choose_cache(env.wt, FakeRun(cache=_done(code=2))) == (env.ndf_cache, True, "")


def test_share_deps_does_not_start_sync_when_cache_query_used_up_the_time(env):
    run = FakeRun(cache=subprocess.TimeoutExpired(["uv", "cache", "dir"], 600))
    got = uv_share.share_deps(env.wt, run)
    assert got.result == uv_share.SKIPPED
    assert got.warning()
    assert run.syncs() == []
    assert env.resolved == []
    assert not (env.wt / ".venv").exists()


def test_choose_cache_tries_ndf_cache_when_uv_cache_dir_cannot_start(env):
    run = FakeRun(cache=FileNotFoundError(2, "No such file", "uv"))
    assert uv_share.choose_cache(env.wt, run) == (env.ndf_cache, True, "")


def test_choose_cache_gives_reason_when_both_are_on_another_filesystem(env):
    env.devices[env.default_cache] = 2
    env.devices[env.ndf_cache] = 3
    cache, pass_env, reason = uv_share.choose_cache(env.wt, FakeRun(cache=_cache(env)))
    assert (cache, pass_env) == (None, False)
    assert reason


def test_choose_cache_gives_reason_when_ndf_cache_cannot_be_prepared(env):
    env.devices[env.default_cache] = 2
    env.prepared = places.PlaceError("precondition", "作れない")
    cache, pass_env, reason = uv_share.choose_cache(env.wt, FakeRun(cache=_cache(env)))
    assert (cache, pass_env) == (None, False)
    assert "作れない" in reason


# --- Shared ---


def test_shared_item_has_kind_name_result_and_detail(env):
    shared = uv_share.Shared(uv_share.PREPARED, "キャッシュ x", env.default_cache, worktree=env.wt)
    assert shared.item() == {"kind": "uv_share", "name": str(env.wt), "result": "prepared", "detail": "キャッシュ x"}


# --- sync_args（本物の設定ファイルを読む） ---


@pytest.fixture
def real_args(monkeypatch, tmp_path):
    path = tmp_path / ".ndf" / "worktree.json"
    monkeypatch.setattr(uv_share.disk_space.places, "settings_path", lambda row, cwd: path)

    def write(body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body), encoding="utf-8")

    return write


def test_sync_args_returns_tuple_of_strings(real_args, tmp_path):
    real_args({"version": 1, "deps": {"uv_sync_args": ["--all-extras", "--group=lint", "--no-dev"]}})
    assert uv_share.sync_args(tmp_path) == ("--all-extras", "--group=lint", "--no-dev")


def test_sync_args_empty_list_and_missing_setting_give_empty_tuple(real_args, tmp_path):
    assert uv_share.sync_args(tmp_path) == ()
    real_args({"version": 1, "deps": {"uv_sync_args": []}})
    assert uv_share.sync_args(tmp_path) == ()
    real_args({"version": 1})
    assert uv_share.sync_args(tmp_path) == ()


@pytest.mark.parametrize(
    "value",
    [
        "--all-extras",
        [1],
        ["--a", None],
        {"a": 1},
        ["--active"],
        ["--project=/elsewhere"],
        ["--dry-run"],
        ["--group", "lint"],
        ["--index-url=https://user:pw@example.invalid/simple"],
    ],
)
def test_sync_args_rejects_non_string_lists(real_args, tmp_path, value):
    real_args({"version": 1, "deps": {"uv_sync_args": value}})
    with pytest.raises(disk_space.FloorInvalid):
        uv_share.sync_args(tmp_path)
