"""作り直しの NDF のテストに共通する前提。

テストはプラグインの根の依存の環境（`pyproject.toml` と `uv.lock`）で流す（docs/ndf/detail/install.md の「決めたことと理由」）。
リポジトリの根から `pytest .` で流したときは、根の環境にこのディレクトリの依存が無いため収集しない。

テストの間にサブコマンドが出す結果 JSON は、すべて結果のコントラクト（形と、状態・停止理由と終了コードの対応）とサブコマンドの結果の
スキーマ（`contracts/schemas/io/<サブコマンド>.result.schema.json`）で確かめる（fixture `_checked_emit`。#3518 の決定 9）。
形の誤った結果をわざと作るテストはマーカー `ndf_bad_result` を付ける。全体の実行の終わりに、ok の出力を 1 度も確かめなかった
サブコマンド（結果 JSON を出すもの。`cli.RESULT_COMMANDS`）があれば、その名前を出して落とす（`pytest_sessionfinish`）。CI はテストをファイル単位で 6 つのジョブへ分けるため、
環境変数 `NDF_OK_TOOLS_OUT` を渡された実行は記録を書くだけで、自分では確かめない。合わせて確かめるのは後のジョブ
`pytest` である。

使い捨ての PostgreSQL は `initdb` と `pg_ctl` で起動する（fixture `start_postgres`。実体は `support/postgres_server.py`）。GitHub Actions の ubuntu の Runner は
PostgreSQL を入れてある（サービスは止まっている）。手元に無ければ飛ばし、CI（環境変数 `CI`）では落とす。
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import postgres_server
import pytest
import result_json
from pytest_workers import pytest_xdist_auto_num_workers  # noqa: F401  `-n auto` のワーカーの数を決めるフック

# githubkit は httpx2 があるとそちらで送るため、`httpx` の偽の応答を返すテストが落ちる（#4702）。httpx2 は根の開発用の
# 依存（`--all-extras`）で入り、NDF の依存には無いので、NDF と CI の環境にそろえる。githubkit を読み込む前に置く。
os.environ.setdefault("GITHUBKIT_HTTPX2_DISABLE_FLAG", "1")

from ndf import cli
from ndf.checks import spec_model
from ndf.contracts import result as result_contract
from ndf.core import store_relocate
from ndf.domains.hooks import phase_watch, training_watch
from ndf.domains.hooks.guards import login
from ndf.domains.project import phase_start
from ndf.domains.queue import first_read_call
from ndf.testing import machine

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
# 形の誤った結果 JSON をわざと作るテストのマーカー
BAD_RESULT_MARK = "ndf_bad_result"
# 並列の実行で worker から controller へ ok を確かめたサブコマンドを渡すキー
OK_TOOLS_KEY = "ndf_ok_tools"
# 全体の実行を狭める引数（どれかがあれば ok の出力の確かめを行わない）。収集だけの実行もテストを打たないので含める
NARROWING_OPTIONS = ("keyword", "markexpr", "deselect", "lf", "last_failed", "failedfirst", "collectonly")
# ok を確かめたサブコマンドの名前を書き出すファイル（CI の分けたジョブが使う）
OK_TOOLS_OUT_ENV = "NDF_OK_TOOLS_OUT"
_ok_tools: set[str] = set()


@pytest.fixture(autouse=True)
def _real_records_stay(monkeypatch):
    """移し替え（#4244）はテストの一時ディレクトリの中の旧位置だけを対象にする。作業ディレクトリがこのリポジトリのままの
    テストが、開発の機械の本物の記録 `.git/ndf/` を移さないためである。"""
    pending = store_relocate.pending
    inside = Path(tempfile.gettempdir()).resolve()
    monkeypatch.setattr(store_relocate, "pending", lambda legacy: legacy.resolve().is_relative_to(inside) and pending(legacy))


@pytest.fixture(autouse=True)
def _run_by_a_person(monkeypatch):
    """AI の会話の中からテストを流しても、人の端末から打ったのと同じ結果にする（AI の中の振る舞いは、マーカーを置くテストが確かめる）。"""
    for marker in ("CLAUDECODE", "CODEX_THREAD_ID"):
        monkeypatch.delenv(marker, raising=False)


@pytest.fixture(autouse=True)
def first_read_answers(monkeypatch) -> None:
    """初見の確かめ（#7827）は、AI を起動せずに通じたことにする（リクエストを出すテストから本物の AI を呼ばない）。
    確かめそのものを見るテストのファイルは、同じ名前の fixture で置き換える。"""
    monkeypatch.setattr(first_read_call, "check_first_read", lambda request: first_read_call.Outcome(first_read_call.UNDERSTOOD, 0))


@pytest.fixture(autouse=True)
def training_checks(monkeypatch) -> list[str]:
    """hook が起動する学習の設定の確かめ（#6584）を、起動せずに担当の名前だけ残す（テストから本物のアカウントへ通信しない）。"""
    started: list[str] = []
    monkeypatch.setattr(training_watch, "start_check", lambda runtime, env: started.append(runtime))
    return started


@pytest.fixture(autouse=True)
def phase_checks(monkeypatch) -> list[Path]:
    """段階の自動設定（#7756）を、hook からは起動せずにメインディレクトリだけを残し、計画の始めでは行わない（使い捨てのリポジトリに書かない）。"""
    started: list[Path] = []
    monkeypatch.setattr(phase_watch, "start_judging", lambda main, env: started.append(main))
    monkeypatch.setattr(phase_start, "settle_for_plan", lambda main: [])
    return started


@pytest.fixture(autouse=True)
def _no_outside_load(monkeypatch) -> None:
    """検査の待機（#8210）に、テストを流すマシンの負荷を見せない。負荷で合否と時間が変わり、測る間だけ本当に待つためである。"""
    monkeypatch.setattr(machine, "cpu_use", lambda: None)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", f"{BAD_RESULT_MARK}: 形の誤った結果 JSON をわざと作るテスト（結果のコントラクトの確かめで落とさない）"
    )


@pytest.fixture(autouse=True)
def login_checks(monkeypatch) -> list[dict[str, str]]:
    """hook が起動するログインの期限の確かめ（#7049）を、起動せずに渡した環境だけ残す（テストから本物の登録簿を読まない）。"""
    started: list[dict[str, str]] = []
    monkeypatch.setattr(login, "start_login_check", lambda state_dir, env: started.append(dict(env)))
    return started


def record_output(obj: dict, code: int | None, allow_bad: bool) -> None:
    """サブコマンドが出した結果 JSON と終了コードの組を結果のコントラクトで、結果 JSON をサブコマンドの結果のスキーマで確かめる。

    確かめるのは `tool` がサブコマンドの表（とエントリポイント `cli`）にある結果だけで、ほかの名前の結果（結果のコントラクトそのものの
    テストが作る見本）は見ない。合えば ok のサブコマンドの名前を記録する。
    """
    tool = obj.get("tool") if isinstance(obj, dict) else None
    if tool not in cli.COMMANDS and tool != cli.TOOL:
        return
    errs = result_contract.errors(obj, code if code is not None else result_contract.code_for(obj))
    if errs and not allow_bad:
        pytest.fail(f"サブコマンド {tool} の結果 JSON が結果のコントラクトに合わない: {errs[:5]}")
    validator = spec_model.result_validator(tool) if tool in cli.COMMANDS else None
    shape = (
        sorted(f"/{'/'.join(str(p) for p in e.absolute_path)}: {e.message}" for e in validator.iter_errors(obj))
        if validator is not None
        else []
    )
    if shape and not allow_bad:
        pytest.fail(f"サブコマンド {tool} の結果 JSON が結果のスキーマに合わない: {shape[:5]}")
    if not errs and not shape and obj.get("status") == result_contract.OK:
        _ok_tools.add(tool)


@pytest.fixture(autouse=True)
def _checked_emit(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """テストの間だけ結果 JSON を出す 1 か所（`ndf.contracts.result.emit`）を、確かめてから元の `emit` を呼ぶ関数にする。"""
    original = result_contract.emit
    allow_bad = request.node.get_closest_marker(BAD_RESULT_MARK) is not None

    def checked(obj, code=None, stream=None, **kwargs):
        record_output(obj, code, allow_bad)
        return original(obj, code, stream, **kwargs)

    monkeypatch.setattr(result_contract, "emit", checked)


def is_full_run(config: pytest.Config) -> bool:
    """全体の実行（引数のパスがプラグインの根か `testpaths` のディレクトリだけで、絞り込みが無い）か。

    引数を書かずに流すと、pytest は `testpaths`（`pyproject.toml` の `["tests"]`）を引数にする。
    """
    whole = {PLUGIN_ROOT} | {(config.rootpath / t).resolve() for t in config.getini("testpaths")}
    base = config.invocation_params.dir
    paths = [(base / a.split("::")[0]).resolve() for a in config.args]
    if any(p not in whole for p in paths):
        return False
    return not any(getattr(config.option, name, None) for name in NARROWING_OPTIONS)


def pytest_testnodedown(node, error) -> None:
    """並列の実行で、終わった worker の記録を集める（pytest-xdist の controller で呼ばれる）。"""
    _ok_tools.update(getattr(node, "workeroutput", {}).get(OK_TOOLS_KEY, []))


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """worker は記録を controller へ渡す。controller（か並列でない実行）は、`NDF_OK_TOOLS_OUT` があれば記録を書いて終わり、
    無ければ全体の実行のときだけ ok の無いサブコマンドで落とす。"""
    config = session.config
    if hasattr(config, "workeroutput"):
        config.workeroutput[OK_TOOLS_KEY] = sorted(_ok_tools)
        return
    out = os.environ.get(OK_TOOLS_OUT_ENV)
    if out:
        # 分けたジョブの記録は、後のジョブ pytest が 6 つを合わせて確かめる
        Path(out).write_text("".join(f"{t}\n" for t in sorted(_ok_tools)), encoding="utf-8")
        return
    if not is_full_run(config) or exitstatus != 0:
        return
    missing = sorted(cli.RESULT_COMMANDS - _ok_tools)
    if missing:
        print(f"ok の出力が確かめられないサブコマンド: {', '.join(missing)}", file=sys.stderr)
        session.exitstatus = 1


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    if config.rootpath.resolve() != PLUGIN_ROOT:
        return True
    return None


@pytest.fixture(autouse=True)
def _namespaces_made(monkeypatch: pytest.MonkeyPatch) -> None:
    """ユーザー名前空間を作れる環境とみなす（`unshare` の子プロセスを打たず、結果がテストを流すマシンで変わらない）。
    作れない環境の振る舞いを見るテストは `agents.user_namespaces` を差し替え直す（#1959）。"""
    from ndf.adapters import agents

    monkeypatch.setattr(agents, "user_namespaces", lambda: True)


@pytest.fixture(autouse=True)
def _disk_has_room(monkeypatch: pytest.MonkeyPatch) -> None:
    """ディスクの空きの確認（#5008）は、空きが十分にあるとみなす（結果がテストを流すマシンの空きで変わらない）。
    空きの振る舞いを見るテストは `disk_space.disk_usage` を差し替え直す。"""
    from collections import namedtuple

    from ndf.core import disk_space

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(disk_space, "disk_usage", lambda path: usage(1000 * 2**30, 0, 1000 * 2**30))
    monkeypatch.delenv("NDF_HOST_DISK_FILE", raising=False)  # nd ランタイムが渡す PC 本体の空きも、テストを流すマシンの値を読まない


@pytest.fixture(autouse=True)
def _no_status_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    """テストを流すマシンの保存先へ、テストの実行と計画の状態の合図を置かない（#7710）。"""
    monkeypatch.delenv("NDF_STATUS_SIGNAL_DIR", raising=False)


@pytest.fixture(autouse=True)
def _no_launch_chooser(monkeypatch: pytest.MonkeyPatch) -> None:
    """起動の値を選ぶ処理を差し込まない（エントリポイントを打ったテストの差し込みを後のテストへ残さない。#2944）。"""
    from ndf.adapters import claude_choice

    monkeypatch.setattr(claude_choice, "launch_chooser", None)


@pytest.fixture
def launch_chooser(monkeypatch: pytest.MonkeyPatch):
    """起動の値を選ぶ処理（`model_choice`）をエントリポイントと同じく差し込む。"""
    from ndf.adapters import claude_choice, model_choice

    monkeypatch.setattr(claude_choice, "launch_chooser", model_choice)
    return model_choice


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """実行した人の状態の保存先とほかのプラグインの根を読まない。"""
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    monkeypatch.delenv("NDF_CALLER_PLUGIN_ROOT", raising=False)
    monkeypatch.delenv("NDF_STATE_HOME", raising=False)
    # 中継の子の会話から打っても、その会話の共有の設定の保存先を読まない
    monkeypatch.delenv("NDF_SHARED_CONFIG_DIR", raising=False)
    # 中継の会話に渡された運用上限（relay.context_limit の起動時の指定）も読まず、既定の値で確かめる
    monkeypatch.delenv("NDF_CONTEXT_LIMIT", raising=False)
    monkeypatch.delenv("NDF_RELAY_NAME", raising=False)  # 中継の会話から流しても、その会話の名前を引き継がない
    # テストを流す人の使用量ログの保存先を読み書きしない
    monkeypatch.delenv("NDF_USAGE_DIR", raising=False)
    monkeypatch.delenv(OK_TOOLS_OUT_ENV, raising=False)
    # フロントの会話から流しても、人との窓口をフロント（screen）と読まない（窓口はテストが決める。#6518）
    monkeypatch.delenv("NDF_ASK_SCREEN", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)  # Codex の会話からテストを流しても、人の端末から打った動きを見る
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    # ユーザー・所有PC・コンテナの設定（`<XDG_CONFIG_HOME>/ndf/settings`）は、テストを流す人のものを読まない（#6247）
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    # エントリポイント（`ndf.cli`）がサブコマンドの前に旧い保存先（`<CLAUDE_CONFIG_DIR>/<名前>/state` など）を退避しうるため
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-config"))


@pytest.fixture(scope="session")
def start_postgres() -> Callable[[pytest.TempPathFactory], AbstractContextManager[tuple[Path, str]]]:
    """PostgreSQL を起動する contextmanager。fixture の scope は使う側が決める。"""
    return postgres_server.start_postgres


@pytest.fixture
def last_result():
    """標準出力の最後の 1 行を結果 JSON として読む関数（`last_result(stdout)`）。"""
    return result_json.last_result
