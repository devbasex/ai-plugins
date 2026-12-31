"""環境の python の hook のエントリポイントの本体（docs/ndf/detail/hooks.md の「決めたことと理由」）。

登録の command が用意済みの環境の python で `hooks/entry.py` を起動し、`hooks/entry.py` が `run_entry(sys.argv)` を
呼ぶ。`argv[1]` がランタイム、`argv[2]` が事象、標準入力が payload である。

1. 入力を `HookContext` で 1 回だけ解析し、guard の表を順に呼ぶ（`dispatch.run`）
2. 判定をコントラクト表の形で出す。注入は事象ごとの上限の字数で切る
3. 計測の 1 行を書く（書けなくても判定は変えない）。公開の設定から外したキーが残っていれば、その名前も足す

例外・締め切り超え・知らない事象・入力の形の違いは、出力なし・終了コード 0 で通す。ただし締め切り超え（guard を呼ぶ前に
残りが無い・途中で割り込みが来た）では、事象に当たる `fail_closed` の guard の `on_deadline` を呼び、拒否の理由を返したら
拒否を出す（中継の下の AskUserQuestion。#3814 の I7）。SessionStart のときだけ、
古い計測の記録と状態のファイルを消し（`metrics.prune`・`metrics.prune_state`）、根の目印と環境の最後に使った時刻を書く。
Claude Code では `settings.json` の
`cleanupPeriodDays` の下限と statusline も整える（`statusline.settings.keep_retention`・`ensure`）。
"""

from __future__ import annotations

import importlib
import os
import signal
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, List, Optional, TextIO

from ndf.domains.hooks import tables


# 計測の記録の notes で、設定を読めずに既定で動いた理由を持つキー（guard の context-limit と同じ）
SETTINGS_UNREAD = "settings_unread"
# 計測の記録の notes で、公開の設定から外したキーが書いてある所と、それを調べられなかった理由を持つキー（#7719）
SETTINGS_GONE, SETTINGS_GONE_FAILED = "settings_gone", "settings_gone_failed"


class _Deadline(BaseException):
    """締め切りの割り込み。guard の `except Exception` に捕まらないよう BaseException から作る。"""


def _on_alarm(signum: int, frame: Any) -> None:
    raise _Deadline()


@dataclass
class _Run:
    """1 回の事象の実行の状態。`record` は計測の 1 行、`state_dir` は状態の保存先（無ければ None）、`started` は起動の時刻。"""

    record: dict
    state_dir: Optional[Path]
    started: float
    runtime: str = ""
    event: str = ""
    payload: Optional[dict] = None
    off: frozenset = frozenset()


def run_entry(argv: List[str], stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> int:
    """環境の python のエントリポイント。いつも 0。"""
    from ndf.domains.hooks import metrics

    started = time.monotonic()
    record = metrics.new_record("entry")
    out = ""
    run = _Run(record, _state_dir(), started)
    try:
        out = _entry(argv, (stdin or sys.stdin).read(), run)
    except _Deadline:
        signal.setitimer(signal.ITIMER_REAL, 0)
        record["error"], out = "deadline", _deadline_out(run)
    except Exception as exc:  # noqa: BLE001 利用者の入力: エントリポイントのどの失敗も出力なし・0 で通す（IH4）
        record["error"], out = type(exc).__name__, ""
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    if out:
        (stdout or sys.stdout).write(out)
    _note_gone(record, run.payload)
    record["total_ms"] = round((time.monotonic() - started) * 1000, 3)
    if run.state_dir is not None:
        metrics.write_line(run.state_dir, record)
    return 0


def _note_gone(record: dict, payload: Optional[dict]) -> None:
    """公開の設定から外したキーがあることを、計測の記録に足す（#7719）。guard の判定を書き終えた後に調べ、失敗しても判定を変えない。
    キーの名前とファイルだけを残し、値は残さない。"""
    from ndf.core import settings as core_settings

    if payload is None:
        return
    try:
        cwd = payload.get("cwd")
        found = core_settings.gone_from(Path(cwd) if cwd else None, os.environ)
        note = {SETTINGS_GONE: "\n".join(f"{g.gone.definition.key}: {g.written.path}" for g in found)} if found else {}
    except Exception as exc:  # noqa: BLE001 利用者の入力: 記録のための検出の失敗で、hook の結果を変えない
        note = {SETTINGS_GONE_FAILED: type(exc).__name__}
    if note:
        record["notes"] = {**(record["notes"] if "notes" in record else {}), **note}


def _state_dir() -> Optional[Path]:
    from ndf.domains.hooks import metrics

    return metrics.state_dir_or_none()


def _entry(argv: List[str], text: str, run: _Run) -> str:
    record = run.record
    runtime, event = argv[1], argv[2]
    record.update(runtime=runtime, event=event)
    spec = tables.event_spec(runtime, event)
    if spec is None:
        record["error"] = "unknown_event"
        return ""
    from ndf.domains.hooks.context import parse_payload

    payload = parse_payload(text)
    if payload is None:
        record["error"] = "input_shape"
        return ""
    record["tool"] = payload.get("tool_name")
    off = tables.off_names(os.environ)
    run.runtime, run.event, run.payload, run.off = runtime, event, payload, off
    return _guards(runtime, event, payload, off, run)


def _guards(runtime: str, event: str, payload: dict, off: frozenset, run: _Run) -> str:
    from ndf.domains.hooks import budget, dispatch
    from ndf.domains.hooks.context import HookContext
    from ndf.domains.hooks.counter import Counter

    record, state_dir = run.record, run.state_dir
    found = budget.budget_for(runtime, event)
    if found is None or state_dir is None:
        record["error"] = "no_budget" if found is None else "no_state"
        return ""
    deadline = run.started + found.deadline  # SIGALRM と guard で同じ起点の絶対時刻を使う
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        record["error"] = "deadline"
        return _deadline_out(run)
    signal.signal(signal.SIGALRM, _on_alarm)
    signal.setitimer(signal.ITIMER_REAL, remaining)
    ctx = HookContext(runtime, event, payload, tail_bytes=int(tables.policy_value("hook.transcript-tail", "count")))
    missing = ctx.missing(tables.event_spec(runtime, event)["reads"])
    if missing:
        record["error"] = "input_shape"
        record["missing"] = missing
        return ""
    if event == tables.SESSION_START:
        _session_start(runtime, state_dir)
    notes = tables.hooks_dir(state_dir) / "notes"
    with Counter.open(ctx.session_id, state_dir) as counter:
        svc = dispatch.GuardServices(state_dir, counter, deadline)
        outcome = dispatch.run(ctx, dispatch.select(dispatch.load_specs(), ctx, off), found, svc)
        record["pushbacks"] = counter.data["pushbacks"] if counter.usable else None
    _, out = dispatch.render(outcome, runtime, event, found, notes)  # 排他を解いてから組み立てる
    if outcome.limited:
        _notify_wait(state_dir, ctx, outcome.notes.get("limited_reason"))
    _record_outcome(record, outcome)
    return out


def _deadline_out(run: _Run) -> str:
    """締め切りを過ぎたときの出力。事象に当たる `fail_closed` の guard が拒否の理由を返せば拒否、ほかは空。

    guard のモジュールの `on_deadline(env, payload)` が理由（拒否しないなら None）を返す。`on_deadline` の無い guard は
    通し、例外は dispatch と同じく拒否にする（`fail_closed`）。選ぶ行は `dispatch.select` と同じ条件である。
    """
    if run.payload is None:
        return ""
    from ndf.domains.hooks import dispatch

    tool = run.payload.get("tool_name")
    rt = tables.runtimes().get(run.runtime)
    skipped = rt["skipped"] if rt else {}
    reasons = []
    for spec in dispatch.load_specs():
        if not spec.fail_closed or spec.strict or not spec.applies(run.event, tool) or spec.name in skipped:
            continue
        if tables.is_off(spec.name, run.off):
            continue
        try:
            hook = getattr(importlib.import_module(spec.module), "on_deadline", None)
            reason = hook(os.environ, run.payload) if hook is not None else None
        except Exception as exc:  # noqa: BLE001 利用者の入力: fail_closed の guard の失敗は止める側へ倒す（#3814 の I7）
            reason = dispatch.GUARD_FAILED.format(name=spec.name, error=type(exc).__name__)
        if reason:
            reasons.append(reason)
    if not reasons:
        return ""
    run.record["verdict"] = "deny"
    return tables.output_for(run.runtime, run.event, "deny", "\n\n".join(reasons))


def _record_outcome(record: dict, outcome: Any) -> None:
    """dispatch の結果を計測の 1 行へ写す（strict の guard の記録の後ろに足す）。"""
    from ndf.core import settings as core_settings

    record["guards"] += [asdict(r) for r in outcome.runs]
    unread = core_settings.take_unread()
    if unread:  # 設定を読めずに既定で動いた経路の理由（docs/ndf/detail/settings.md の異常系の表）
        kept = outcome.notes.get(SETTINGS_UNREAD)
        outcome.notes[SETTINGS_UNREAD] = "\n".join(dict.fromkeys([*([kept] if kept else []), *unread]))
    record.update(
        verdict="limited" if outcome.limited else outcome.verdict.kind,
        inject_chars=outcome.notes.pop("inject_chars", 0),
        notes=outcome.notes,
        error=record["error"] or outcome.stopped,
    )


def _session_start(runtime: str, state_dir: Path) -> None:
    """SessionStart の entry だけが行う片付けとマーカー。"""
    from ndf.domains.hooks import env, metrics

    metrics.prune(state_dir, metrics.keep_days())
    metrics.prune_state(state_dir, metrics.keep_days())
    ident = env.Ident.of(tables.PLUGIN_ROOT)
    env.mark_root(ident)
    env.touch_used(ident)
    if runtime == "claude":
        _ensure_claude_settings()


def _ensure_claude_settings() -> None:
    """Claude Code の `settings.json` を整える。`cleanupPeriodDays` を下限まで引き上げ（#4515）、statusLine が無ければ
    NDF の表示を設定し、NDF の表示なら本体を今のバージョンに置き直す（`ndf statusline ensure`）。

    SessionStart の締め切りに収めるため排他は待たない。取れなければ次のセッションの開始に任せる。
    """
    from ndf.domains.statusline import settings

    days = int(tables.policy_value("hook.transcript-retention", "count"))

    def run(p: settings.Paths) -> settings.Switched:
        settings.keep_retention(p, days)
        return settings.ensure(p)

    try:
        settings.run_locked(settings.paths(os.environ), run, 0)
    except (settings.StatuslineError, OSError):  # noqa: NDF401 ファイル: 書けなくてもセッションの開始は止めない
        return


def _notify_wait(state_dir: Path, ctx: Any, reason: Optional[str]) -> None:
    """変更要求の上限で通した Stop の待ちの知らせを送信待ちへ書く（docs/ndf/detail/hooks.md の「決めたことと理由」）。"""
    from ndf.domains.hooks import outbox

    shown = reason or ""  # noqa: NDF501 ファイル: 理由の無い変更要求は空
    text = f"変更要求の上限で止めずに通した: {shown}"
    outbox.notify(state_dir, "wait", {"text": text, "cwd": ctx.cwd, "session_id": ctx.session_id}, os.environ)
