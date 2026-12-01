"""対話セッションを中継できるランタイムと、起動の前後に使うアダプター。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from ndf.contracts import limits
from ndf.domains.relay import codex_adapter, observe, session_env, switch_decide
from ndf.domains.relay.wrapper_launch import Ended

DEFAULT_RUNTIME = "claude"


def spin_of(environ: Mapping[str, str]) -> switch_decide.Spin:
    """Claude Code の再起動ループを検出する閾値。0 は検出を切る。"""
    count = int(limits.value("relay.spin", "count"))
    raw = environ.get("NDF_RELAY_SPIN")
    if not raw:
        return switch_decide.Spin(count, limits.seconds("relay.spin"))
    try:
        got = float(raw)
    except ValueError as exc:
        raise limits.EnvError(f"NDF_RELAY_SPIN の値が数でない: {raw}") from exc
    if got < 0 or got != got:  # 負と NaN は誤り
        raise limits.EnvError(f"NDF_RELAY_SPIN の値は 0 以上にする: {raw}")
    return switch_decide.Spin(count, got)


def _claude_preflight(env: Mapping[str, str], _cwd: Path) -> str | None:
    try:
        spin_of(env)
    except limits.EnvError as exc:
        return str(exc)
    return None


@dataclass(frozen=True)
class Interactive:
    """共通の端末の入口を使うランタイムの起動。"""

    argv: Callable[[Sequence[str], str | None], list[str]]
    run: Callable[[Path, str, str, Path, Mapping[str, str], list[str], int, BinaryIO], Ended]


@dataclass(frozen=True)
class Adapter:
    """ハブが使う事前確認と、対話コマンドの入口。Claude Code の入口は既存のセグメント経路が受け持つ。"""

    environment: Callable[[Mapping[str, str], Path], dict[str, str]]
    preflight: Callable[[Mapping[str, str], Path], str | None]
    interactive: Interactive | None = None
    stops_on_request: bool = False
    activity: Callable[[Mapping[str, Any], Path, observe.Look], dict[str, Any]] | None = None


ADAPTERS = {
    DEFAULT_RUNTIME: Adapter(session_env.child_env, _claude_preflight, activity=observe.conductor_activity),
    codex_adapter.RUNTIME: Adapter(
        codex_adapter.environment,
        codex_adapter.preflight,
        Interactive(codex_adapter.argv, codex_adapter.run),
        stops_on_request=True,
    ),
}
