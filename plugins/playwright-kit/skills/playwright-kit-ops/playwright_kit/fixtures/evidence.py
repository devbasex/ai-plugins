"""evidence fixture: HAR / trace / console / pageerror の収集。

pytest-playwright が提供する ``new_context`` / ``context`` / ``page``
fixture と組み合わせて、test 関数ごとに以下を自動収集する:

- HAR: ``new_context`` の引数に ``record_har_path`` を inject
  (設定の ``verify_tls``・Basic 認証・``viewport``・``video_size`` も同じ fixture で渡す)
- trace: ``context.tracing.start`` / ``stop`` (``--pwk-no-evidence`` か設定の
  ``playwright.enable_trace: false`` で無効化)
- console.error / pageerror: page listener として attach
  (``tolerated_console_errors`` / ``tolerated_page_errors`` でフィルタ)。
  フィルタに当たらないものが 1 件でも残れば teardown で test を FAIL にする

artifact の出力先は ``--pwk-out-dir`` (default: ``./reports/<run-id>/``)。
test 関数 ID から sub-dir を作って 1 test = 1 dir で隔離する。
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import os
import re
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

import pytest

from playwright_kit.config import Config, PlaywrightConfig
from playwright_kit.fixtures.auth import _target_context_args
from playwright_kit.pytest_report import FAILURE_PREFIX, UNCHECKED_PREFIX


# ---------------------------------------------------------------------------
# Output directory resolver (session scope)
# ---------------------------------------------------------------------------


# 親プロセスが決めた出力先を xdist の worker へ渡す ``workerinput`` のキー
WORKER_OUT_DIR_KEY = "pwk_out_dir"


def _resolve_out_dir(pytestconfig) -> Path:
    """``--pwk-out-dir`` が指定されればそれを、なければ ``reports/<run-id>/``。

    run_id は session 開始時に 1 度だけ決定し、``pytestconfig._pwk_out_dir`` に
    キャッシュする。これにより ``pwk_out_dir`` fixture と
    ``pytest_terminal_summary`` が別々に ``datetime.now()`` を呼んで
    秒またぎでディレクトリがズレる問題を防ぐ (新規 Major 対応)。

    xdist の worker では自分で run_id を決めず、親プロセスが ``workerinput`` で
    渡した出力先を使う (#7375)。

    ``--pwk-out-dir`` が明示指定されている場合はキャッシュ不要のため
    常にその値を返す（複数回呼ばれても同じ値）。
    """
    raw: str | None = pytestconfig.getoption("pwk_out_dir", default=None)
    if raw:
        return Path(raw).resolve()

    # --pwk-out-dir 未指定時のみキャッシュで run_id の秒またぎを防ぐ。
    # hasattr で厳密にチェックし、MagicMock 等が偽の属性を返さないようにする。
    if "_pwk_out_dir" in vars(pytestconfig):
        return pytestconfig._pwk_out_dir  # type: ignore[attr-defined]

    from_parent = vars(pytestconfig).get("workerinput", {}).get(WORKER_OUT_DIR_KEY)
    if from_parent:
        out = Path(from_parent)
    else:
        run_id = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        out = (Path.cwd() / "reports" / run_id).resolve()
    # session-scoped キャッシュとして保存
    pytestconfig._pwk_out_dir = out  # type: ignore[attr-defined]
    return out


@pytest.fixture(scope="session")
def pwk_out_dir(pytestconfig) -> Path:
    """session 全体で共有する成果物ルート。session 開始時に作成する。

    ``_resolve_out_dir`` を通じて ``pytestconfig._pwk_out_dir`` にキャッシュし、
    ``pytest_terminal_summary`` と同じ out_dir を参照する。
    """
    out = _resolve_out_dir(pytestconfig)
    out.mkdir(parents=True, exist_ok=True)
    return out


# ---------------------------------------------------------------------------
# Per-test evidence (function scope)
# ---------------------------------------------------------------------------


_FILENAME_SAFE_RE = re.compile(r"[^\w\-]+")
_REASON_MAX_CHARS = 500


def _safe_slug(name: str, fallback: str = "test") -> str:
    """文字列から安全なファイル名スラグを生成する (後方互換維持)。"""
    s = _FILENAME_SAFE_RE.sub("-", name).strip("-").lower()
    return s[:80] or fallback


def _safe_case_slug(node: Any) -> str:
    """nodeid + xdist worker + sha1[:6] suffix で衝突しない slug を生成する (Codex Major 2)。

    - parametrize / 同名関数 / xdist 並列で trace.zip / request.har の上書きを防止。
    - 既存の _safe_slug(name, fallback) 仕様は変えず、evidence fixture 内のみ本関数を使う。
    """
    nodeid = getattr(node, "nodeid", getattr(node, "name", "test"))
    worker = os.environ.get("PYTEST_XDIST_WORKER", "")
    raw = f"{nodeid}@{worker}" if worker else nodeid
    slug = _FILENAME_SAFE_RE.sub("-", raw).strip("-").lower()
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6]
    # 60 文字 + "-" + sha1[:6] = 最大 67 文字程度に圧縮
    return f"{slug[:60]}-{digest}".strip("-") or "test"


@dataclass
class PwkEvidence:
    """1 test 関数分の証跡コレクタ。"""

    case_dir: Path
    config: Config | None
    enabled: bool

    har_path: Path | None = None
    trace_path: Path | None = None
    har_relpath: str | None = None
    trace_relpath: str | None = None

    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    axe_violations: list[dict[str, Any]] = field(default_factory=list)
    web_vitals_metrics: dict[str, float | None] = field(default_factory=dict)
    web_vitals_passed: bool = True
    # PHP / SSR ページ本文エラー (body_check) 違反 (v0.4.0)。1 件 = 1 dict
    # ({url, category, pattern, snippet})。
    body_check_violations: list[dict[str, Any]] = field(default_factory=list)

    log_lines: list[str] = field(default_factory=list)

    _trace_started: bool = field(default=False, init=False, repr=False)
    _tolerated_console_re: list[re.Pattern[str]] = field(default_factory=list, init=False, repr=False)
    _tolerated_page_re: list[re.Pattern[str]] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.config is not None:
            self._tolerated_console_re = [re.compile(p) for p in self.config.tolerated_console_errors]
            self._tolerated_page_re = [re.compile(p) for p in self.config.tolerated_page_errors]

    # --- 合否に数えない記録 ----------------------------------------------

    def add_unchecked(self, check: str, reason: str, exc: Exception | None = None) -> None:
        """検査・計測 ``check`` ができなかったことを、理由付きで report.md と端末の要約に出す。"""
        self._add_log_line(f"{UNCHECKED_PREFIX}{check} — {reason}", exc)

    def page_is_checkable(self, page: Any, check: str) -> bool:
        """``page`` が開いていれば True。閉じていれば ``check`` を未検査として残し、False を返す。"""
        try:
            if not page.is_closed():
                return True
            self.add_unchecked(check, "テストの終わりにページが既に閉じていた")
        except Exception as exc:
            self.add_unchecked(check, "ページが閉じているかを確かめられなかった", exc)
        return False

    def add_failure(self, target: str, exc: Exception) -> None:
        """検査ではない処理 (trace / overlay など) の失敗を、理由付きで report.md に出す。"""
        self._add_log_line(f"{FAILURE_PREFIX}{target}", exc)

    def _add_log_line(self, line: str, exc: Exception | None) -> None:
        if exc is not None:
            line = f"{line}: {str(exc) or repr(exc)}"
        # 例外の本文は複数行になりうる。レスポンスごとに同じ失敗が続くこともあるので、同じ行は 1 回だけ残す
        line = " ".join(line.split())[:_REASON_MAX_CHARS]
        if line not in self.log_lines:
            self.log_lines.append(line)

    # --- listener ------------------------------------------------------

    def attach_listeners(self, page) -> None:
        page.on("console", self._on_console)
        page.on("pageerror", self._on_pageerror)

    def _on_console(self, msg) -> None:
        try:
            if msg.type != "error":
                return
            loc = getattr(msg, "location", None) or {}
            text = msg.text[:500]
            for rx in self._tolerated_console_re:
                if rx.search(text):
                    return
            self.console_errors.append(f"{loc.get('url', '?')}: {text}")
        except Exception as exc:  # pragma: no cover
            self.add_failure("console listener", exc)

    def _on_pageerror(self, exc) -> None:
        try:
            text = str(exc)[:1000]
            for rx in self._tolerated_page_re:
                if rx.search(text):
                    return
            self.page_errors.append(text)
        except Exception as listener_exc:  # pragma: no cover
            self.add_failure("pageerror listener", listener_exc)

    # --- trace lifecycle (context scope) -------------------------------

    def start_tracing(self, context) -> None:
        if not self.enabled or self.trace_path is None:
            return
        try:
            context.tracing.start(
                name=self.case_dir.name,
                title=self.case_dir.name,
                snapshots=True,
                screenshots=True,
                sources=False,
            )
            self._trace_started = True
        except Exception as exc:
            self.add_failure("trace の開始", exc)

    def stop_tracing(self, context) -> None:
        if not self._trace_started or self.trace_path is None:
            return
        try:
            context.tracing.stop(path=str(self.trace_path))
            self.trace_relpath = self.trace_path.name
        except Exception as exc:
            self.add_failure("trace の停止", exc)

    def confirm_har(self) -> None:
        if self.har_path and self.har_path.exists():
            self.har_relpath = self.har_path.name

    # --- summary -------------------------------------------------------

    @property
    def has_runtime_errors(self) -> bool:
        return bool(self.console_errors or self.page_errors)

    def runtime_error_summary(self) -> str:
        """種類ごとの件数と本文。同じ本文の繰り返しは 1 行にまとめて回数を付ける。"""
        counts: list[str] = []
        lines: list[str] = []
        for kind, errors in (("pageerror", self.page_errors), ("console.error", self.console_errors)):
            if not errors:
                continue
            counts.append(f"{kind} {len(errors)} 件")
            for text, n in Counter(errors).items():
                lines.append(f"- {kind}: {text}" + (f" (x{n})" if n > 1 else ""))
        return "\n".join(["Runtime errors detected: " + ", ".join(counts), *lines]) if counts else ""


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def _pwk_config_optional(pytestconfig) -> Config | None:
    """``pwk_config`` を session に 1 度だけ load する (失敗時は None)。

    evidence fixture は pwk_config が無くても動くように optional にしてある。
    """
    cached = getattr(pytestconfig, "_pwk_config", None)
    if cached is not None:
        return cached  # type: ignore[no-any-return]
    return None


def _resolve_har_mode(pytestconfig, pwk_config) -> str:
    """``--pwk-har-mode`` CLI > ``playwright.har_mode`` config > ``PlaywrightConfig`` default。

    Issue #62 対策で default は ``minimal``。``--pwk-no-evidence`` が True の場合
    呼び出し側で HAR を一切 inject しない (本関数の戻り値は使われない)。

    default 値は ``PlaywrightConfig().har_mode`` から引くことで dataclass 側との
    二重管理を防ぐ。
    """
    cli = pytestconfig.getoption("pwk_har_mode", default=None)
    if cli:
        # ``pytest_plugin.py`` の argparse ``choices`` で値は担保済だが、
        # API 経由 (``--config`` 等) で大文字が来た場合に備える defensive normalize。
        return str(cli).lower()
    if pwk_config is not None:
        return str(pwk_config.playwright.har_mode).lower()
    return PlaywrightConfig().har_mode


def _context_args_from_config(config: Config, fixturenames: Iterable[str]) -> dict[str, Any]:
    """設定の ``verify_tls`` と、test が使うロールの Basic 認証を context の引数にする。"""
    names = set(fixturenames)
    return _target_context_args(
        base_url=config.base_url,
        basic_auth_user=config.basic_auth.user,
        basic_auth_password=config.basic_auth.password,
        verify_tls=config.verify_tls,
        requires_basic_auth=any(
            role.login.requires_basic_auth and f"pwk_role_{role_id}" in names for role_id, role in config.roles.items()
        ),
    )


def _size_context_args(playwright: PlaywrightConfig) -> dict[str, Any]:
    """設定の ``viewport`` と ``video_size`` を context の引数にする。"""
    return {
        "viewport": {"width": playwright.viewport_width, "height": playwright.viewport_height},
        "record_video_size": {"width": playwright.video_width, "height": playwright.video_height},
    }


def _har_context_args(har_mode: str, case_dir: Path) -> dict[str, Any]:
    """HAR を ``case_dir/request.har`` に残す context の引数。``none`` なら空。"""
    if har_mode == "none":
        return {}
    case_dir.mkdir(parents=True, exist_ok=True)
    har_args = {"record_har_path": str(case_dir / "request.har")}
    if har_mode == "minimal":
        # Playwright の record_har_mode="minimal" (Playwright >= 1.30) は
        # request/response の主要メタデータのみ。content は記録されないので
        # omit 指定は不要。
        har_args["record_har_mode"] = "minimal"
    else:  # "full"
        # 既存挙動 (body 含む) を維持しつつ content だけは省略する。
        har_args["record_har_content"] = "omit"
    return har_args


@pytest.fixture()
def new_context(new_context, browser_context_args, request, pytestconfig, pwk_out_dir, _pwk_config_optional) -> Callable[..., Any]:
    """pytest-playwright の ``new_context`` を override し、1 test = 1 HAR を実現する (Codex Major 1)。

    - 設定の ``viewport`` と ``video_size`` を渡す。
    - 設定の ``verify_tls`` を渡す。``requires_basic_auth`` のロールを使う test には
      Basic 認証も渡す (HAR の設定に関わらず効く)。ロールは test の引数か、その
      fixture の引数で見分ける。context を作った後に ``request.getfixturevalue`` で
      呼んだロールは見分けられない。
    - ``request.node`` ごとの ``case_dir/request.har`` を ``record_har_path`` に足して本家へ渡す。
    - ``browser_context_args`` は override しない。function scope の override を挟むと、利用者が
      session scope で上書きした ``browser_context_args`` が ScopeMismatch になる (#7373)。
    - 利用者が ``browser_context_args`` (fixture / marker) か引数で決めた値は上書きしない。
    - ``--pwk-no-evidence`` が True なら HAR 収集を OFF。
    - HAR mode (Issue #62):
      - ``--pwk-har-mode none`` (または config ``playwright.har_mode: none``):
        ``record_har_path`` を inject しない。
      - ``minimal`` (default): ``record_har_mode="minimal"`` でメタデータのみ
        記録。Basic 認証 + redirect 連続時の ``ERR_ABORTED`` race を回避する。
      - ``full``: Playwright 既定の full HAR (body + content) を記録。
    """
    args: dict[str, Any] = {}
    if _pwk_config_optional is not None:
        args.update(_context_args_from_config(_pwk_config_optional, request.fixturenames))
        args.update(_size_context_args(_pwk_config_optional.playwright))
    if not pytestconfig.getoption("pwk_no_evidence", default=False):
        args.update(_har_context_args(_resolve_har_mode(pytestconfig, _pwk_config_optional), pwk_out_dir / _safe_case_slug(request.node)))

    # 本家は browser_context_args・marker・引数を展開して渡すので、同じ名前を足すと TypeError になる。
    marker = request.node.get_closest_marker("browser_context_args")
    user_args = {**(browser_context_args or {}), **(marker.kwargs if marker else {})}

    def _new_context(**kwargs: Any) -> Any:
        decided = {**user_args, **kwargs}
        defaults = {k: v for k, v in args.items() if k not in decided}
        if decided.get("no_viewport"):
            # 画面の大きさを固定しないという利用者の指定なので、設定の viewport を足さない
            defaults.pop("viewport", None)
        return new_context(**defaults, **kwargs)

    return _new_context


@contextmanager
def _wait_after_navigation(context, delay_ms: int) -> Iterator[None]:
    """``context`` のどのページでも、移動が終わる (load) たびに ``delay_ms`` ミリ秒待つ。

    ``page.goto`` だけでなくリンクや送信ボタンでの移動でも待つように、``load`` を受けて止める。
    受け手の中の ``page.wait_for_timeout`` は test 本体を止めないので ``time.sleep`` を使う。
    cdp-remote では context を次の test でも使うので、終わりに受け手を外す。
    """
    if delay_ms <= 0:
        yield
        return

    pages: list[Any] = []

    def wait() -> None:
        time.sleep(delay_ms / 1000)

    def attach(page) -> None:
        page.on("load", wait)
        pages.append(page)

    for page in context.pages:
        attach(page)
    context.on("page", attach)
    try:
        yield
    finally:
        context.remove_listener("page", attach)
        for page in pages:
            page.remove_listener("load", wait)


@pytest.fixture()
def pwk_evidence(
    request,
    pytestconfig,
    pwk_out_dir: Path,
    _pwk_config_optional,
    context,
    page,
) -> Iterator[PwkEvidence]:
    """1 test 関数分の evidence collector を返す。

    - ``--pwk-no-evidence`` が True なら trace/HAR を OFF にし、listener のみ動かす
    - ``page`` fixture から console / pageerror listener を attach
    - ``context.tracing.start/stop`` を裏で実行 (有効時)。設定の ``enable_trace: false`` なら動かさない
    - ``--pwk-overlay`` か設定の ``enable_overlay: true`` なら ``overlay.OVERLAY_INIT_SCRIPT`` を
      ``context.add_init_script`` で全 page に inject する
    - 設定の ``step_delay_ms`` だけ、ページの移動が終わるたびに待つ
    - 設定ファイルが無ければ、trace は採り、overlay と待ちは入れない
    - trace と HAR の確認の後、許容パターンに当たらない console.error / pageerror が
      1 件でもあれば ``pytest.fail`` で test を失敗させる
    - ``pytest_runtest_makereport`` から FAIL 時に ``pwk_evidence`` の状態を確認可能
    """
    enabled = not bool(pytestconfig.getoption("pwk_no_evidence", default=False))
    playwright_cfg = _pwk_config_optional.playwright if _pwk_config_optional is not None else None
    trace_enabled = enabled and (playwright_cfg is None or playwright_cfg.enable_trace)
    overlay_enabled = bool(pytestconfig.getoption("pwk_overlay", default=False)) or (
        playwright_cfg is not None and playwright_cfg.enable_overlay
    )
    step_delay_ms = playwright_cfg.step_delay_ms if playwright_cfg is not None else 0
    # _safe_case_slug で nodeid + xdist worker + sha1[:6] の衝突しない slug を使用 (Codex Major 2)
    case_dir = pwk_out_dir / _safe_case_slug(request.node)
    case_dir.mkdir(parents=True, exist_ok=True)

    # HAR mode が "none" のときは ``request.har`` を期待しないようにする
    # (new_context で record_har_path 自体を inject していない: Issue #62)。
    har_mode = _resolve_har_mode(pytestconfig, _pwk_config_optional)
    har_enabled = enabled and har_mode != "none"

    ev = PwkEvidence(
        case_dir=case_dir,
        config=_pwk_config_optional,
        enabled=enabled,
        har_path=(case_dir / "request.har") if har_enabled else None,
        trace_path=(case_dir / "trace.zip") if trace_enabled else None,
    )
    ev.attach_listeners(page)
    ev.start_tracing(context)

    # overlay (赤丸カーソル + 字幕、旧名 HUD) を init_script で inject。
    if overlay_enabled:
        try:
            from playwright_kit.overlay import OVERLAY_INIT_SCRIPT

            context.add_init_script(OVERLAY_INIT_SCRIPT)
        except Exception as exc:
            ev.add_failure("overlay の埋め込み", exc)

    # request.node に ev を保持して makereport hook から参照可能にする
    request.node._pwk_evidence = ev  # type: ignore[attr-defined]

    try:
        with _wait_after_navigation(context, step_delay_ms):
            yield ev
    finally:
        try:
            ev.stop_tracing(context)
        finally:
            ev.confirm_har()

    if ev.has_runtime_errors:
        # pytrace=False: fixture のソースが report.md の失敗の欄 (先頭 2000 文字) を埋めないようにする
        pytest.fail(ev.runtime_error_summary(), pytrace=False)


@pytest.fixture(autouse=True)
def _pwk_runtime_errors_autouse(request) -> None:
    """``page`` を要求する test に ``pwk_evidence`` を必ず付け、JS エラーの判定を効かせる。

    body_check などの設定・marker で無効にできる機能には頼らない。設定ファイルを
    読んでいない session では、ほかの autouse と同じく何もしない。
    """
    if "page" in request.fixturenames and request.getfixturevalue("_pwk_config_optional") is not None:
        request.getfixturevalue("pwk_evidence")
