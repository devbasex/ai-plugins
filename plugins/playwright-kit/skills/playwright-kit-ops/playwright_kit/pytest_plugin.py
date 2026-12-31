"""playwright_kit の pytest plugin (E2E シナリオテスト)。

CLI options:
- ``--pwk-config <path>``: scenario.config.yaml を指定
- ``--pwk-out-dir <path>``: 成果物 (HAR / trace / 動画 / report) の出力先
- ``--pwk-no-evidence``: evidence 収集を OFF
- ``--pwk-overlay``: overlay (赤丸カーソル + 字幕、旧名 HUD) を ON

markers:
- ``page_role(*roles)``: accessibility / web vitals autouse の判定材料
- ``role(role_id)``: login する role を明示 (`pwk_role_<id>` fixture と並用可)
- ``phase(num)``: report.md のフェーズ集計用
- ``priority(level)``: report.md のソート用
"""

from __future__ import annotations

import datetime as _dt
import re
import shutil
import subprocess
import warnings
from pathlib import Path
from typing import Any

import pytest

from playwright_kit.pytest_report import PwkTestEntry, write_report

# 配下の fixture モジュールを pytest_plugins として読み込む
# (こうすると entry-point 経由で plugin がロードされた瞬間に fixture が
#  全 test に対して discover される)。
# evidence だけは pytest_configure で読み込む (理由はそちらのコメント)。
pytest_plugins = [
    "playwright_kit.fixtures.auth",
    "playwright_kit.fixtures.accessibility",
    "playwright_kit.fixtures.web_vitals",
    "playwright_kit.fixtures.body_check",
]


# ---------------------------------------------------------------------------
# CLI options
# ---------------------------------------------------------------------------


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("pwk", "playwright E2E scenario test (playwright_kit)")
    group.addoption(
        "--pwk-config",
        action="store",
        default=None,
        help="scenario.config.yaml へのパス (env PWK_CONFIG, または ./scenario.config.yaml も可)",
    )
    group.addoption(
        "--pwk-out-dir",
        action="store",
        default=None,
        help="成果物出力先ディレクトリ (default: ./reports/<run-id>/)",
    )
    group.addoption(
        "--pwk-no-evidence",
        action="store_true",
        default=False,
        help="HAR / trace / video の収集を OFF にする",
    )
    group.addoption(
        "--pwk-har-mode",
        action="store",
        default=None,
        choices=["minimal", "full", "none"],
        help=(
            "HAR 録画モード (Issue #62)。"
            "minimal=メタデータのみ (default; Basic 認証 + redirect race を回避), "
            "full=Playwright 既定の full HAR, "
            "none=HAR を出力しない。"
            "config の playwright.har_mode より優先。"
        ),
    )
    group.addoption(
        "--pwk-no-video",
        action="store_true",
        default=False,
        help="動画収集を明示的に OFF にする (デフォルトは全テストで動画 ON)",
    )
    group.addoption(
        "--pwk-overlay",
        action="store_true",
        default=False,
        help="overlay (赤丸カーソル + 字幕、旧名 HUD) を全 page に inject する",
    )


# ---------------------------------------------------------------------------
# Markers / Config
# ---------------------------------------------------------------------------


_PWK_MARKERS: list[tuple[str, str]] = [
    ("page_role", "page_role(*roles): accessibility / web vitals autouse の判定 (例: form, list, dashboard)"),
    ("role", "role(role_id): test がどの login role を要求するか (`pwk_role_<id>` 経由でも可)"),
    ("phase", "phase(num): report.md のフェーズ集計用 (1〜N の整数)"),
    ("priority", "priority(level): report.md のソート用 (high/mid/low など任意文字列)"),
    ("no_body_check", "no_body_check: body_check autouse をこの test では skip する"),
]


def pytest_configure(config: pytest.Config) -> None:
    """marker 登録 + config の早期 load を試みる。

    config 読み込みは ``pwk_config`` fixture でも遅延ロードされるが、
    ``pwk_role_<id>`` fixture を *動的登録* するためには
    ``pytest_configure`` で 1 度 Config をロードしておく必要がある。
    failure は警告にとどめ、利用者が playwright_kit 機能を使わない場合に test 全体を
    潰さないようにする。
    """
    for name, doc in _PWK_MARKERS:
        config.addinivalue_line("markers", f"{name}: {doc}")

    # evidence は pytest-playwright の ``new_context`` を上書きする。同名の fixture は後に登録した
    # plugin のものが勝ち、entry-point の読み込み順は環境ごとに変わるので、全部が読み込まれた後に登録する (#7375)。
    config.pluginmanager.import_plugin("playwright_kit.fixtures.evidence")

    # 動的 fixture 登録のため、可能なら Config を early load する。
    cfg = _try_load_config_silently(config)
    if cfg is not None:
        from playwright_kit.fixtures import auth as auth_module

        registered = auth_module.register_role_fixtures(auth_module, cfg)
        if registered:
            # plugin 自体にも公開しておく (ユーザが import 元を調整しなくて良いように)。
            import playwright_kit.pytest_plugin as plugin_self

            for name in registered:
                fn = getattr(auth_module, name, None)
                if fn is not None:
                    setattr(plugin_self, name, fn)
        # session 中で再利用するためにキャッシュする。
        config._pwk_config = cfg  # type: ignore[attr-defined]

    # 動画デフォルト ON (大原則: エビデンス動画を常に取得)
    # ユーザーが --video を CLI で明示指定した場合はそちらを優先する。
    # --pwk-no-video 指定時は video='off' に設定する。
    # --pwk-no-evidence 指定時も video='off' に設定する (全エビデンス OFF)。
    # pytest-playwright の --video デフォルト値は 'off' であるため、
    # getoption() の返り値では明示指定の有無を判別できない。
    # invocation_params.args を走査して明示指定を検出する。
    try:
        cli_args = list(config.invocation_params.args)
        video_explicitly_set = any(a == "--video" or a.startswith("--video=") for a in cli_args)
        no_video = config.getoption("pwk_no_video", default=False)
        no_evidence = config.getoption("pwk_no_evidence", default=False)
        if not video_explicitly_set:
            if no_video or no_evidence:
                config.option.video = "off"
            else:
                config.option.video = "on"
    except (ValueError, AttributeError):
        pass


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node) -> None:
    """xdist の worker を起動する前に、親プロセスが決めた出力先を渡す (#7375)。

    worker ごとに決めると、証跡と report.md が別の ``reports/<run-id>/`` に分かれる。
    ここではパスを決めるだけで、ディレクトリは作らない (#5765)。
    """
    from playwright_kit.fixtures.evidence import WORKER_OUT_DIR_KEY, _resolve_out_dir

    node.workerinput[WORKER_OUT_DIR_KEY] = str(_resolve_out_dir(node.config))


# ---------------------------------------------------------------------------
# Reports / hooks
# ---------------------------------------------------------------------------

# playwright_kit を使った test の report に付ける印。印の無い session では reports/ を作らない (#5765)。
_PWK_TARGET_PROP = "pwk_target"
# ブラウザを使う fixture (pytest-playwright)。``pwk_`` で始まる fixture も対象。
_PWK_BROWSER_FIXTURES = frozenset({"page", "context"})
_PWK_MARKER_NAMES = frozenset(name for name, _ in _PWK_MARKERS)
# 実行の ID (``_resolve_out_dir`` の strftime と同じ形)
_RUN_ID_RE = re.compile(r"^\d{8}-\d{6}$")
_RUN_ID_FORMAT = "%Y%m%d-%H%M%S"
_REPORT_RETENTION = _dt.timedelta(days=7)


def _uses_pwk(item) -> bool:
    """test が playwright_kit の fixture (ページ・証跡) か marker を使っているか。

    autouse の ``_pwk_*`` fixture はすべての test に付くため判定に入れない。
    """
    names = getattr(item, "fixturenames", None) or ()
    if any(n in _PWK_BROWSER_FIXTURES or n.startswith("pwk_") for n in names):
        return True
    return any(m.name in _PWK_MARKER_NAMES for m in item.iter_markers())


def _session_uses_pwk(terminalreporter) -> bool:
    for reps in terminalreporter.stats.values():
        for rep in reps:
            if dict(getattr(rep, "user_properties", None) or []).get(_PWK_TARGET_PROP):
                return True
    return False


def _prune_old_runs(out_dir: Path, now: _dt.datetime) -> list[Path]:
    """``out_dir`` と同じ親にある 7 日より古い実行のディレクトリを消す。

    対象は名前が実行の ID の形で ``report.md`` を持つディレクトリだけ。
    """
    parent = out_dir.parent
    removed: list[Path] = []
    if not parent.is_dir():
        return removed
    for child in parent.iterdir():
        if child == out_dir or not child.is_dir() or not _RUN_ID_RE.match(child.name):
            continue
        if not (child / "report.md").is_file():
            continue
        try:
            started = _dt.datetime.strptime(child.name, _RUN_ID_FORMAT)
        except ValueError:
            continue
        if now - started > _REPORT_RETENTION:
            shutil.rmtree(child, ignore_errors=True)
            removed.append(child)
    return removed


# pytest-playwright が teardown の report に、残した動画のパスを入れる property の名前
_VIDEO_PROP = "playwright_video"


def _convert_videos(rep, base_dir: Path) -> None:
    """report にある動画を mp4 に変換し、property のパスも mp4 に直す。

    変換できなかった動画は webm のまま残し、警告で知らせる。
    """
    from playwright_kit.video import convert_webm_to_mp4

    for i, (name, value) in enumerate(rep.user_properties):
        if name != _VIDEO_PROP:
            continue
        try:
            convert_webm_to_mp4(base_dir / value)
        except (ImportError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            stderr = (getattr(exc, "stderr", None) or b"").decode(errors="replace").strip()
            warnings.warn(f"[pwk] mp4 に変換できず webm のまま残しました ({value}): {exc} {stderr[-300:]}", stacklevel=2)
            continue
        rep.user_properties[i] = (name, str(Path(value).with_suffix(".mp4")))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """test の各 phase 終了時に ``pwk_evidence`` の状態をレポートに紐付ける。

    FAIL 時には evidence の trace/HAR path を log に追記し、
    成果物 path / marker を rep.user_properties に保存して
    ``pytest_terminal_summary`` で report.md に集約する。

    HAR lifecycle 修正 (Codex Major-1 完遂 / 3回目):
    Playwright は HAR を ``context.close()`` 時に flush する。
    ``pwk_evidence`` の finalizer は ``context`` の finalizer より先に動くため、
    call phase の時点では ``har_relpath`` / ``trace_relpath`` がまだ未確定の場合がある。

    teardown phase の makereport は pytest-playwright の ``context`` finalizer が
    teardown 中に完了した後に走るため、ここで再度 ``confirm_har()`` を呼んで
    HAR の存在を確認し直し、確定した path を teardown report の user_properties に
    積む。``_collect_entries()`` が teardown report の pwk_har/pwk_trace を call
    entry に merge することで、report.md に artifact path が反映される。

    動画は pytest-playwright の同じ hook (trylast) が ``test-results/`` へ移すので、
    ``yield`` の後で設定の ``playwright.video_format`` の形式にする。
    """
    outcome = yield
    rep = outcome.get_result()

    if _uses_pwk(item):
        rep.user_properties.append((_PWK_TARGET_PROP, True))

    cfg = getattr(item.config, "_pwk_config", None)
    if rep.when == "teardown" and cfg is not None and cfg.playwright.video_format == "mp4":
        _convert_videos(rep, Path(item.config.invocation_params.dir))

    ev = getattr(item, "_pwk_evidence", None)

    # teardown phase: context.close() 後に HAR が flush されるため confirm_har() 再呼び出し。
    # 確定した har_relpath / trace_relpath を teardown report の user_properties に積む。
    # body_check_violations もこの phase で確定する (autouse fixture finalizer が
    # pytest.fail 直前まで populate してから走る)。
    # _collect_entries() がこれらの値を call entry に merge する。
    if rep.when == "teardown" and ev is not None:
        ev.confirm_har()
        if ev.har_relpath:
            rep.user_properties.append(("pwk_har", str(ev.case_dir / ev.har_relpath)))
        if ev.trace_relpath:
            rep.user_properties.append(("pwk_trace", str(ev.case_dir / ev.trace_relpath)))
        # teardown 中に届いた分も、判定と同じ件数にして call の値を置き換える
        rep.user_properties.append(("pwk_console_errors", len(ev.console_errors)))
        rep.user_properties.append(("pwk_page_errors", len(ev.page_errors)))
        rep.user_properties.append(("pwk_body_check_violations", len(ev.body_check_violations)))
        if ev.body_check_violations:
            rep.user_properties.append(("pwk_body_check_detail", list(ev.body_check_violations)))
        # 検査・計測と trace の停止は teardown で行うので、記録もここでそろう
        rep.user_properties.append(("pwk_log_lines", list(ev.log_lines)))
        return

    if rep.when != "call":
        return

    # pwk_evidence fixture が attach した状態を直接参照
    if ev is not None:
        if ev.har_relpath:
            rep.user_properties.append(("pwk_har", str(ev.case_dir / ev.har_relpath)))
        if ev.trace_relpath:
            rep.user_properties.append(("pwk_trace", str(ev.case_dir / ev.trace_relpath)))
        rep.user_properties.append(("pwk_console_errors", len(ev.console_errors)))
        rep.user_properties.append(("pwk_page_errors", len(ev.page_errors)))

    # markers を user_properties に転写
    page_roles: list[str] = []
    for marker in item.iter_markers(name="page_role"):
        for arg in marker.args:
            if isinstance(arg, str):
                page_roles.append(arg)
            elif isinstance(arg, (list, tuple)):
                page_roles.extend(str(a) for a in arg)
    if page_roles:
        rep.user_properties.append(("pwk_page_role", page_roles))

    role_marker = item.get_closest_marker("role")
    if role_marker is not None and role_marker.args:
        rep.user_properties.append(("pwk_role", str(role_marker.args[0])))

    phase_marker = item.get_closest_marker("phase")
    if phase_marker is not None and phase_marker.args:
        try:
            rep.user_properties.append(("pwk_phase", int(phase_marker.args[0])))
        except (TypeError, ValueError):
            pass

    priority_marker = item.get_closest_marker("priority")
    if priority_marker is not None and priority_marker.args:
        rep.user_properties.append(("pwk_priority", str(priority_marker.args[0])))


# ---------------------------------------------------------------------------
# Terminal summary / session finish
# ---------------------------------------------------------------------------


def _collect_entries(terminalreporter) -> list[PwkTestEntry]:
    """terminalreporter から ``PwkTestEntry`` のリストを構築する。

    xfailed / xpassed も集約する (Codex Major 3)。
    pytest 内部では xfailed の rep は stats["xfailed"] に直接入るため、
    "xfailed" / "xpassed" キーを明示的に走査する。

    artifact 伝搬 (Codex Major-1 / 3回目):
    HAR は context.close() 時に flush されるため、call phase 時点では
    har_relpath / trace_relpath が未確定の場合がある。
    teardown phase の makereport で確定した pwk_har / pwk_trace を
    call entry に merge することで、report.md に artifact path を反映する。
    """
    # Step 1: call/setup phase の entry を nodeid でインデックス化
    call_entries: dict[str, PwkTestEntry] = {}
    for outcome_key in ("passed", "failed", "skipped", "error", "xfailed", "xpassed"):
        for rep in terminalreporter.stats.get(outcome_key, []):
            if getattr(rep, "when", "call") not in ("call", "setup"):
                continue
            props = dict(rep.user_properties or [])
            nodeid = getattr(rep, "nodeid", "?")
            entry = PwkTestEntry(
                nodeid=nodeid,
                name=getattr(rep, "head_line", nodeid),
                outcome=outcome_key,
                duration_s=float(getattr(rep, "duration", 0.0) or 0.0),
                page_role=list(props.get("pwk_page_role") or []),
                role=props.get("pwk_role"),
                phase=int(props.get("pwk_phase") or 0),
                priority=props.get("pwk_priority"),
                har_path=props.get("pwk_har"),
                trace_path=props.get("pwk_trace"),
                console_errors=int(props.get("pwk_console_errors") or 0),
                page_errors=int(props.get("pwk_page_errors") or 0),
                # Amazon Q Critical-3: skipped 時の longrepr は tuple 形式のため
                # failed / error のときのみ str() 化する。他 outcome は None のまま。
                error_message=(str(rep.longrepr) if outcome_key in ("failed", "error") and rep.longrepr else None),
            )
            call_entries[nodeid] = entry

    # Step 2: teardown report の pwk_har / pwk_trace / body_check を call entry に merge する。
    # teardown 時点で context.close() 後の確定値や body_check の violation 集計が
    # 積まれているため、call phase で未確定だった値をここで埋める。
    # pytest は setup/teardown の rep を stats[""] (空文字キー) に格納するため、
    # "" キーも含めて全キーを走査する。
    for outcome_key in terminalreporter.stats:
        for rep in terminalreporter.stats[outcome_key]:
            if getattr(rep, "when", None) != "teardown":
                continue
            nodeid = getattr(rep, "nodeid", "?")
            if nodeid not in call_entries:
                continue
            entry = call_entries[nodeid]
            props = dict(rep.user_properties or [])
            if not entry.har_path and props.get("pwk_har"):
                entry.har_path = props["pwk_har"]
            if not entry.trace_path and props.get("pwk_trace"):
                entry.trace_path = props["pwk_trace"]
            entry.console_errors = int(props.get("pwk_console_errors", entry.console_errors))
            entry.page_errors = int(props.get("pwk_page_errors", entry.page_errors))
            if "pwk_body_check_violations" in props:
                entry.body_check_violations = int(props.get("pwk_body_check_violations") or 0)
            detail = props.get("pwk_body_check_detail")
            if detail:
                entry.body_check_detail = list(detail)
            entry.log_lines = list(props.get("pwk_log_lines") or [])
            # body_check や JS エラーの判定が teardown で pytest.fail を起こした場合、call phase
            # は passed / xfailed / xpassed / skipped のまま teardown report
            # のみ failed/error になる。call phase の本物の failure は上書き
            # しないが、それ以外の outcome は teardown 失敗を反映させる
            # (xfail テストでも teardown の fail は実バグ扱い)。
            teardown_outcome = getattr(rep, "outcome", None)
            if teardown_outcome in ("failed", "error") and entry.outcome not in ("failed", "error"):
                entry.outcome = "error" if teardown_outcome == "error" else "failed"
                if rep.longrepr and not entry.error_message:
                    entry.error_message = str(rep.longrepr)

    return list(call_entries.values())


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """``reports/<run-id>/report.md`` を生成する。

    ``--pwk-out-dir`` 指定があればそこに、なければ ``pwk_out_dir`` fixture と
    同一の ``pytestconfig._pwk_out_dir`` キャッシュを参照する。
    キャッシュが無い場合 (pwk_out_dir fixture が一度も呼ばれていない) は
    ``_resolve_out_dir`` 経由でセットする。これにより evidence と report.md の
    出力先が秒またぎでズレる問題を防ぐ (新規 Major 対応)。
    """
    # session 中で 1 件も test を回していない (collect-only など) は先に entries で判断。
    # xfailed / xpassed のみの session でも report を生成するため、
    # early return は _collect_entries() の結果で判断する (新規 Minor 対応)。
    # playwright_kit の fixture / marker を使った test が無い session (単体テストだけ等) は
    # reports/ を作らない (#5765)。
    if not _session_uses_pwk(terminalreporter):
        return
    entries = _collect_entries(terminalreporter)
    if not entries:
        return

    cached_cfg = getattr(config, "_pwk_config", None)
    base_url = cached_cfg.base_url if cached_cfg is not None else None
    title = cached_cfg.report.title if cached_cfg is not None else "シナリオ E2E テスト 実施報告書"

    # evidence.py の _resolve_out_dir と同一キャッシュ (_pwk_out_dir) を参照する。
    # これにより両者が独立に datetime.now() を呼んで別ディレクトリを作る問題を解消。
    from playwright_kit.fixtures.evidence import _resolve_out_dir

    out_dir = _resolve_out_dir(config)
    out_dir.mkdir(parents=True, exist_ok=True)
    _prune_old_runs(out_dir, _dt.datetime.now())

    # Amazon Q Critical-4: xdist 並列実行時の session 開始時刻計算が不正確な問題を修正。
    # terminalreporter._sessionstarttime (pytest 内部 float) を優先利用し、
    # 無ければ従来の逐次実行前提の計算にフォールバックする。
    session_start_ts = getattr(terminalreporter, "_sessionstarttime", None)
    if session_start_ts is not None:
        started = _dt.datetime.fromtimestamp(session_start_ts)
    else:
        started = _dt.datetime.now() - _dt.timedelta(seconds=sum(e.duration_s for e in entries))
    finished = _dt.datetime.now()
    path = write_report(
        entries,
        out_dir=out_dir,
        started_at=started,
        finished_at=finished,
        title=title,
        base_url=base_url,
    )
    terminalreporter.write_sep("-", "pwk report")
    terminalreporter.write_line(f"report.md generated: {path}")
    for entry in entries:
        for line in entry.unchecked:
            terminalreporter.write_line(f"{entry.nodeid} {line}")


def _try_load_config_silently(config: pytest.Config) -> Any | None:
    """``--pwk-config`` 等から Config を試行ロードする。失敗時は None。"""
    import os

    raw_path: str | None = config.getoption("pwk_config", default=None)
    if not raw_path:
        env = os.environ.get("PWK_CONFIG")
        if env:
            raw_path = env
    if not raw_path:
        candidate = Path.cwd() / "scenario.config.yaml"
        if candidate.exists():
            raw_path = str(candidate)
    if not raw_path:
        return None

    try:
        from playwright_kit.config import Config

        return Config.load(Path(raw_path).resolve())
    except Exception as exc:  # pragma: no cover - depends on user config
        warnings.warn(
            f"[pwk] config load 失敗 ({raw_path}): {exc}. pwk_role_<id> fixture は動的登録されません。",
            stacklevel=2,
        )
        return None
