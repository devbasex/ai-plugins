"""引継ぎ文書を書かせる頼みを区切りで子へ入力し、頼まれれば会話を切り替えて待たせる手順（#6609・#6850。`Wrapper` の基底クラス `HandoffSteps` が持つ）。

`ndf relay handoff` が書いた頼み（`handoff_ask.REQUEST_FILE`）を見回りごとに読み、期限の前で、子が応答を終えて入力を待つ区切りなら、
頼む 1 行を同じ会話へ（貼り付けの括りと改行で）入力して `handoff_ask.ASKED_FILE` に書く。子は止めず、セグメントも替えない。
応答の途中・質問が開いている間・保留した入力がある間・止める必要が立った子には入力しない（応答を壊さず、次の区切りを待つ）。
同じ試行は 1 回だけ入力する。

`--switch --hold` の頼みは、子が引継ぎ文書を書いて応答を終えた区切りで子を止め、最初の入力の無い新しい会話を始めて
`signals.HOLD_FILE` を書く（`_on_hold_switch`）。応答が無いので Stop が起きず、計画の見張りと起床の hook も動かない。待つ間は
切り替え・起動し直しの判断をせず、子が落ちて起動し直すときも入力を送らない（`_window_resumed`）。人の最初の文を受けた hook
（guard `relay-hold`）が引継ぎ文書を会話へ渡してファイルを消すと、ふつうの見回りに戻る。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from ndf.domains.relay import handoff_ask, signals, stop_signal, switch_decide
from ndf.domains.relay.wrapper_launch import Ended

Section = Any  # `wrapper.Section`（import の輪を作らないよう型の名前だけで受ける）
HOLDING = "引継ぎの後の新しい会話が、人の入力を待っている"
HOLD_CUT = "引継ぎ文書を直したので、新しい会話へ切り替えて人の入力を待つ"


class HandoffSteps:
    """`Wrapper` の引継ぎの頼みの入力。属性と手（`_current`・`_answered`・`_log`・`_on_switch` など）は `Wrapper` が持つ。"""

    dir: Path
    s: Any
    wall: Any
    section: Optional[Section]
    spin_held: bool
    clock: Callable[[], float]
    _current: Callable[[], Section]
    _answered: Callable[[Section], bool]
    _log: Callable[[Mapping[str, Any]], None]
    _recorded_transcript: Callable[[Section], str]
    _write_state: Callable[[str, str], None]
    _on_switch: Callable[[switch_decide.Step, Section], Optional[Ended]]
    typed: Callable[[str], bytes]  # 子の端末へ打つバイト列（`StopSteps.typed`）
    handoff_typed: Optional[str] = None  # 入力した頼みの試行の ID
    handoff_doc: Optional[str] = None  # その試行で会話が書いた引継ぎ文書（`--switch --hold` の頼みだけが読む）

    def _handoff_step(self) -> None:
        """期限の前の頼みがあり、区切りなら、頼む 1 行を子へ入力する。"""
        now = self.wall.now()
        request = handoff_ask.open_request(self.dir, now)
        attempt = request["attempt"] if request is not None else None
        sec = self._current() if attempt is not None and attempt != self.handoff_typed else None
        if sec is None or not self._handoff_ready(sec):
            return
        sec.child.write(self.typed(handoff_ask.PROMPT))
        sec.input_at = now
        sec.screen.clear()
        sec.last_output = self.clock()
        self.handoff_typed, self.handoff_doc = attempt, None
        try:
            handoff_ask.write_asked(self.dir, attempt, now)
        except OSError as exc:  # 書けなければ待つ側は頼めなかったと返す。会話は続ける
            self._log({"kind": "handoff", "attempt": attempt, "error": str(exc)})
            return
        self._log({"kind": "handoff", "attempt": attempt})

    def _hold_step(self) -> Optional[switch_decide.Step]:
        """人の入力を待つ会話なら `hold`、切り替える区切りなら `hold_switch`。どちらでもなければ None（ふつうの判断へ進む）。"""
        sec = self._current()
        if signals.held_doc(self.dir) is not None:
            if not sec.child.isalive() or sec.must_end:
                return None
            if not self._answered(sec):
                return switch_decide.Step("hold", HOLDING)
            signals.drop(self.dir, signals.HOLD_FILE)  # hook を止めた子が応答した: 待ちは終わっている
        request = handoff_ask.open_request(self.dir, self.wall.now())
        if request is None or request.get("hold") is not True or request["attempt"] != self.handoff_typed:
            return None
        self.handoff_doc = self.handoff_doc or self._handed_doc(sec, request["attempt"])
        if self.handoff_doc is None or self.spin_held or not self._handoff_ready(sec):
            return None
        return switch_decide.Step("hold_switch", HOLD_CUT, busy="zero")

    def _handed_doc(self, sec: Section, attempt: str) -> Optional[str]:
        """試行 `attempt` の頼みの後に、会話が書いた引継ぎ文書。まだ書いていなければ None。"""
        asked = handoff_ask.asked_at(self.dir, attempt)
        path, cwd = self._recorded_transcript(sec), str(self.s.cwd)
        doc = handoff_ask.written_doc(path, cwd, asked, self.s.transcript_bytes) if asked is not None else None
        return doc[0] if doc is not None else None

    def _on_hold_switch(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        """最初の入力の無い新しい会話へ切り替え、人の入力を待つ会話として残す。止められない見回りでは何も変えない。"""
        ended = self._on_switch(step._replace(kind="switch"), sec)
        if ended is None and self.section is not sec:
            signals.replace_json(self.dir / signals.HOLD_FILE, {"doc": self.handoff_doc})
            self._write_state("waiting", HOLDING)
            # 1 回の頼みで切り替えるのは 1 度だけ（待つ側が頼みを消さずに落ちても、人が話し始めた会話を替えない）
            self.handoff_doc = None
            signals.drop(self.dir, handoff_ask.ASKED_FILE)
        return ended

    def _handoff_ready(self, sec: Section) -> bool:
        """子が応答を終えて入力を待つ区切りか（質問・保留した入力・止める必要・停止の頼みが無い）。"""
        if not sec.child.isalive() or sec.must_end or sec.held is not None or sec.answering is not None:
            return False
        if signals.question_present(self.dir) or stop_signal.has_stop(self.dir):
            return False
        return self._answered(sec)
