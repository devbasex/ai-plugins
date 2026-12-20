"""会話を切り替えずに引継ぎ文書を書かせる頼みを、区切りで子へ入力する手順（#6609。`Wrapper` の基底クラス `HandoffSteps` が持つ）。

`ndf relay handoff` が書いた頼み（`handoff_ask.REQUEST_FILE`）を見回りごとに読み、期限の前で、子が応答を終えて入力を待つ区切りなら、
頼む 1 行を同じ会話へ（貼り付けの括りと改行で）入力して `handoff_ask.ASKED_FILE` に書く。子は止めず、セグメントも替えない。
応答の途中・質問が開いている間・保留した入力がある間・止める必要が立った子には入力しない（応答を壊さず、次の区切りを待つ）。
同じ試行は 1 回だけ入力する。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from ndf.domains.relay import handoff_ask, signals, stop_signal

Section = Any  # `wrapper.Section`（import の輪を作らないよう型の名前だけで受ける）


class HandoffSteps:
    """`Wrapper` の引継ぎの頼みの入力。属性と手（`_current`・`_answered`・`_log`）は `Wrapper` が持つ。"""

    dir: Path
    wall: Any
    clock: Callable[[], float]
    _current: Callable[[], Section]
    _answered: Callable[[Section], bool]
    _log: Callable[[Mapping[str, Any]], None]
    typed: Callable[[str], bytes]  # 子の端末へ打つバイト列（`StopSteps.typed`）
    handoff_typed: Optional[str] = None  # 入力した頼みの試行の ID

    def _handoff_step(self) -> None:
        """期限の前の頼みがあり、区切りなら、頼む 1 行を子へ入力する。"""
        now = self.wall.now()
        attempt = handoff_ask.open_request(self.dir, now)
        sec = self._current() if attempt is not None and attempt != self.handoff_typed else None
        if sec is None or not self._handoff_ready(sec):
            return
        sec.child.write(self.typed(handoff_ask.PROMPT))
        sec.input_at = now
        sec.screen.clear()
        sec.last_output = self.clock()
        self.handoff_typed = attempt
        try:
            handoff_ask.write_asked(self.dir, attempt, now)
        except OSError as exc:  # 書けなければ待つ側は頼めなかったと返す。会話は続ける
            self._log({"kind": "handoff", "attempt": attempt, "error": str(exc)})
            return
        self._log({"kind": "handoff", "attempt": attempt})

    def _handoff_ready(self, sec: Section) -> bool:
        """子が応答を終えて入力を待つ区切りか（質問・保留した入力・止める必要・停止の頼みが無い）。"""
        if not sec.child.isalive() or sec.must_end or sec.held is not None or sec.answering is not None:
            return False
        if signals.question_present(self.dir) or stop_signal.has_stop(self.dir):
            return False
        return self._answered(sec)
