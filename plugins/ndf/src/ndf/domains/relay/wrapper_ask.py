"""載せられない質問の打ち直しと、質問の止まり（#4304 の I4。`Wrapper` の基底クラス `AskSteps` が持つ）。

計画のレーンの質問を計画のリクエストへ載せられなければ、転送したとせず、`relay.lanes-ask` の `retry_seconds` から
失敗のたびに 2 倍（`retry_max_seconds` で頭打ち）の間隔で打ち直す（値は `cli` が `AskRetry` に組んで設定に渡す）。失敗が `attempts` 回に達するか、guard の拒否が上限を
越えた（`denied.json`）ら、質問を `stalled-question.json` に残して子を止め、状態を質問の止まり（`stalled`・`stall: "ask"`）に
する。ラッパーは終わらずに保持し、子を起動し直さない。載せられなかった質問は保持の間も同じ間隔で載せ直し、載れば待ちに戻す。
拒否で止めた質問は載せ直さない。保持はラッパーが止められる（停止シグナルファイル）まで続く。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional

from ndf.domains.relay import signals, signals_denial, switch_decide
from ndf.domains.relay.wrapper_launch import Ended

Section = Any  # `wrapper.Section`（import の輪を作らないよう型の名前だけで受ける）
# 止めた質問を残すファイル（ラッパーの保存先の下）と、状態の `stall` の値
KEPT_FILE = "stalled-question.json"
STALL_ASK = "ask"
KEPT = "保存した質問: {path}"
NOT_KEPT = "質問を保存できなかった"
NOT_REPOSTED = "載せ直せない: {note}"
REPOSTED = "保存した質問を計画のリクエストへ載せ直した。回答を待つ"
STALE_DENIED = "起動 {launch} の拒否は今の子のものでない"


@dataclass
class Asking:
    """質問の打ち直しの状態（ラッパー 1 本に 1 つ）。`key` は載せられなかった質問の転送の値、`failures` はその回数、
    `due` は次の打ち直しの時刻（`clock`）。`held` は保持（`unsent`・`done`・None）、`kept` は載せ直す質問、
    `reason` は止まりの理由（載せ直せない理由を足す元）。"""

    key: Optional[str] = None
    failures: int = 0
    due: float = 0.0
    held: Optional[str] = None
    kept: Mapping[str, Any] = field(default_factory=dict)
    reason: str = ""


class AskRetry(NamedTuple):
    """打ち直しの値（`relay.lanes-ask` の `attempts`・`retry_seconds`・`retry_max_seconds`）。`attempts` が 0 なら数えない。"""

    attempts: int = 0
    first: float = 0.0
    cap: float = 0.0

    def delay(self, failures: int) -> float:
        """`failures` 回目の失敗の後に次を打つまでの秒（`first` から倍々で `cap` まで）。"""
        return min(self.first * 2 ** max(failures - 1, 0), self.cap)


class AskSteps:
    """`Wrapper` の質問の打ち直しと止まり。属性と手（`_log`・`_write_state`・`_stop_child` など）は `Wrapper` が持つ。"""

    dir: Path
    s: Any
    asking: Asking
    clock: Callable[[], float]
    _log: Callable[[Mapping[str, Any]], None]
    _write_state: Callable[..., None]
    _stop_child: Callable[..., bool]
    _clear_launch: Callable[[], bool]
    _child_alive: Callable[[Section], Ended]
    _ask_plan: Callable[[Mapping[str, Any]], str]
    _forward_key: Callable[[Mapping[str, Any]], str]

    def _ask_state(self, sec: Section, question: bool) -> dict[str, Any]:
        """`SectionState` の質問の打ち直しと止まりの項目。開いている質問が載せられなかった質問と違えば回数を数えない。"""
        a = self.asking
        same = question and sec.pending is not None and self._forward_key(sec.pending) == a.key
        return {
            "ask_failures": a.failures if same else 0,
            "ask_limit": self.s.ask_retry.attempts if self.s.ask_plan is not None else 0,
            "ask_retry_due": (not same and a.held is None) or self.clock() >= a.due,
            "ask_held": a.held,
            "denied": self._denied(sec),
        }

    def _denied(self, sec: Section) -> Optional[str]:
        """今の子の `denied.json` の理由。前の起動の拒否は消して None。読んだ拒否は `sec.refused` に残す。"""
        sec.refused = None
        got = signals_denial.read_denied(self.dir)
        if got is None:
            return None
        if got.get("launch") != sec.launch:
            signals.drop(self.dir, signals_denial.DENIED_FILE)
            self._log({"kind": "stale_denied", "reason": STALE_DENIED.format(launch=got.get("launch"))})
            return None
        sec.refused = got
        return got["reason"]

    def _ask_failed(self, question: Mapping[str, Any]) -> None:
        """質問を載せられなかった回数を数え、次の打ち直しの時刻を決める。別の質問なら 1 から数え直す。"""
        a, key = self.asking, self._forward_key(question)
        failures = a.failures + 1 if a.key == key else 1
        a.key = key
        self._count_failure(failures)

    def _count_failure(self, failures: int) -> None:
        """失敗の回数を `failures` にして、次の打ち直しの時刻を置く。"""
        a = self.asking
        a.failures = failures
        a.due = self.clock() + self.s.ask_retry.delay(failures)

    def _on_ask_stalled(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        """質問を残して子を止め、状態を質問の止まりにして保持を始める。終わり（`Ended`）は子が終わらないときだけ返す。

        子は質問の hook と同じ排他の中で、起動の記録と質問のファイルを外してから止める。排他を取れなければ次の見回りで打ち直す。
        """
        # 載せられない質問の止まりでは、開いている質問（`sec.pending`）が必ずある（回数は同じ質問の間だけ数える）
        refused = sec.refused
        question: Mapping[str, Any] = refused if refused is not None else sec.pending
        with signals.held(self.dir / signals.STOP_LOCK, 0) as got:
            if not got or not self._clear_launch():
                return None
            if not self._stop_child(sec):
                return self._child_alive(sec)
        try:
            kept = KEPT.format(path=self._keep_question(sec, question))
        except OSError as exc:  # 保存できなくても子は止め、止まりは知らせる
            self._log({"kind": "ask_keep_failed", "reason": str(exc)})
            kept = NOT_KEPT
        signals.drop(self.dir, signals_denial.DENIED_FILE)
        a = self.asking
        a.held, a.kept, a.reason = ("done" if refused is not None else "unsent"), question, f"{step.reason}。{kept}"
        self._log({"kind": "stop", "cause": "ask", "reason": a.reason})
        self._write_state("stalled", a.reason, stall=STALL_ASK)
        return None

    def _keep_question(self, sec: Section, question: Mapping[str, Any]) -> Path:
        """質問と会話の ID をラッパーの保存先の `stalled-question.json` に残し、そのパスを返す。書けなければ `OSError`。"""
        path = self.dir / KEPT_FILE
        signals.replace_json(path, {**dict(question), "session_id": sec.session_id, "launch": sec.launch, "kept_at": signals.now_iso()})
        return path

    def _on_ask_repost(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        """保存した質問を計画のリクエストへ載せ直す。載ったら保持を `done` にして待ちへ、載らなければ次の打ち直しの時刻を決める。"""
        a = self.asking
        note = self._ask_plan(a.kept)
        if note:
            self._count_failure(a.failures + 1)
            self._write_state("stalled", f"{a.reason}。{NOT_REPOSTED.format(note=note)}", stall=STALL_ASK)
            return None
        a.held = "done"
        self._write_state("waiting", REPOSTED)
        return None
