"""中継のラッパーが今の子の会話の ID を追う（#6212・#7709。`wrapper.py` から分けた）。

自動要約の後、子の会話は新しい ID へ移る。起動の ID と `NDF_RELAY_DIR` は子のシェルから起動した `claude` も継ぐので、それだけでは
別の会話と見分けられない。活動の記録からは、書いた claude の pid がラッパーの子の pid と同じときだけ追う。
"""

from __future__ import annotations

import os
from typing import Any

from ndf.domains.relay import context_extension, observe, signals

Section = Any  # `wrapper.Section`（import の輪を作らないよう型の名前だけで受ける）


class SessionSteps:
    """`Wrapper` の、会話の ID を追う手。"""

    def _follow_activity(self, sec: Section) -> None:
        """今の子の Stop が書いた活動の記録から、自動要約の後の会話の ID を追う（#6212）。"""
        record = signals.read_activity(self.dir)
        if record is None or record.get("launch") != sec.launch:
            return
        session = record.get("session_id")
        if session in sec.left or (record.get("claude_pid") is not None and record["claude_pid"] == sec.child.pid):
            self._follow_session(sec, session)

    def _follow_session(self, sec: Section, session: Any) -> None:
        """今の子の会話の ID が変わっていれば追う。会話の記録・再開（`--resume`）・`wrapper.json` はこの ID を使う。"""
        if isinstance(session, str) and session != sec.session_id and signals.SESSION_ID_RE.fullmatch(session):
            self._log({"kind": "session_moved", "from": sec.session_id, "to": session})
            context_extension.follow_conversation(self.dir, sec.session_id, session)
            sec.left.append(sec.session_id)
            sec.session_id = session

    def _back_to_recorded(self, sec: Section) -> None:
        """追った会話に会話の記録が無ければ、同じ起動の前の会話のうち記録の在る最も新しいものへ戻す（起動し直しの直前。#7709）。

        どれにも記録が無ければ変えない（呼び手が同じ ID の新しい会話として起動する。#6654）。
        """
        found = next((s for s in (sec.session_id, *reversed(sec.left)) if self._has_record(s)), sec.session_id)
        self._follow_session(sec, found)

    def _recorded(self, sec: Section) -> bool:
        """会話の記録のファイルがあるか（`--resume` で開ける会話か。読めなければ claude も開けないので無いとする。#6654）。"""
        return self._has_record(sec.session_id)

    def _has_record(self, session: str) -> bool:
        return os.path.exists(observe.transcript_path(self.s.environ, self.s.cwd, session))
