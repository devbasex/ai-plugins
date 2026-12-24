"""文脈の上限の延長の待ちを、見回りの判断へ反映する手順（#7141。`Wrapper` の基底クラス `ExtensionSteps` が持つ）。

延長を出す中継の会話が切り替えに入る（判断開始の値以上で次のセグメントのブロックを書いたか、運用上限に達した）と、回答の待ちを始める。
待つ間は、ブロックと文脈の量を判断へ渡さない（子を止めず、引継ぎも頼まない）。利用上限・認証・質問の判断は変えない。

- 「延長する」: 次のブロックを 1 回だけ捨て、延ばしたことと続きを子へ 1 行で伝える（会話は延ばす前の知らせに従ってブロックを書くため）
- 「延長しない」・時間切れ: 待っていたブロックで切り替える。ブロックが無いか、待つ間に会話が先へ進んでいれば、引継ぎを頼む

待ちの間に文脈の量が延ばした後の運用上限（自動要約の手前）に達したら、期限を待たずに時間切れとする。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from ndf.adapters import transcript
from ndf.domains.hooks.transcript_tail import last_assistant_text
from ndf.domains.relay import context_extension as ext
from ndf.domains.relay import context_records, signals, switch_decide

Section = Any  # `wrapper.Section`（import の輪を作らないよう型の名前だけで受ける）
EVENTS = {ext.EXTENDED: "上限の延長", ext.DECLINED: "延長を断った", ext.EXPIRED: "延長の時間切れ"}  # 判定の記録の行の種類
CONTINUE = (
    "利用者がこの会話の上限を延ばした（判断開始の値 {decide_from} token・運用上限 {limit} token）。今の応答の次のセグメントのブロック"
    "（ndf-next）は使わず、会話は切り替えていない。新しい値に達するまで、この会話で中断したところから作業を続ける。"
    "利用者が会話の切り替えを頼んでいたときだけ、ブロックをもう一度書いて終える"
)


class ExtensionSteps:
    """`Wrapper` の延長の待ち。属性と手（`_answered`・`_handoff_ready`・`_log` など）は `Wrapper` が持つ。"""

    dir: Path
    s: Any
    wall: Any
    clock: Callable[[], float]
    _answered: Callable[[Section], bool]
    _handoff_ready: Callable[[Section], bool]
    _log: Callable[[Mapping[str, Any]], None]
    _transcript: Callable[[Section], Path]
    typed: Callable[[str], bytes]
    extension_waited: bool = False  # 前の見回りで回答を待っていたか（決まったことを 1 回だけ記録する）

    def _with_extension(self, sec: Section, state: switch_decide.SectionState) -> switch_decide.SectionState:
        """見回りの状態 `state` に延長の待ちと結果を反映する。延長を出さない中継・別の会話の状態ならそのまま返す。"""
        row = ext.read_extension(self.dir) if self.s.extension is not None else {}
        if row.get("session_id") != sec.session_id or not state.child_alive or state.limit_pick is not None:
            return state
        tokens = state.context_tokens
        if row["status"] == ext.READY and self._entering(row, state):
            now = self.wall.now()
            fields = {"since": now, "until": now + self.s.extension.wait, "tokens": tokens}
            if ext.change(self.dir, ext.READY, 0, status=ext.WAITING, **fields):
                self._log({"kind": "extension", "status": ext.WAITING, "context": tokens})
            row = ext.read_extension(self.dir)
        if row["status"] == ext.WAITING:
            self.extension_waited = True
            near = tokens is not None and tokens >= ext.raised_limit(row)
            if self.wall.now() < row["until"] and not near:
                return replace(state, next_block=None, context_limit=None)
            ext.change(self.dir, ext.WAITING, 0, status=ext.EXPIRED)
            row = ext.read_extension(self.dir)
            if row["status"] == ext.WAITING:  # 回答を書いている途中。次の見回りで読み直す
                return replace(state, next_block=None, context_limit=None)
        return self._settled(sec, row, state)

    @staticmethod
    def _entering(row: Mapping[str, Any], state: switch_decide.SectionState) -> bool:
        """会話が切り替えに入ったか（既に引継ぎを頼んだ会話は、回答を待たずに切り替える）。"""
        tokens = state.context_tokens
        if tokens is None or state.handover_asked:
            return False
        base = ext.in_effect(row)
        return tokens >= base.limit or (state.next_block is not None and tokens >= base.decide_from)

    def _settled(self, sec: Section, row: Mapping[str, Any], state: switch_decide.SectionState) -> switch_decide.SectionState:
        """回答が決まった会話の状態。決まった最初の見回りで記録する。"""
        first, self.extension_waited = self.extension_waited, False
        status = row["status"]
        if first and status in EVENTS:
            self._record_extension(sec, status, row, state.context_tokens)
        if status == ext.EXTENDED:
            return self._continued(sec, row, state)
        if status not in (ext.DECLINED, ext.EXPIRED):
            return state
        if first and state.next_block is not None and self._moved_on(sec, state.next_block):
            signals.drop(self.dir, signals.NEXT_FILE)  # 引継ぎ文書は待つ間の会話を含まないので、書き直させる
            state = replace(state, next_block=None)
        return replace(state, context_limit=ext.in_effect(row).decide_from)

    def _continued(self, sec: Section, row: Mapping[str, Any], state: switch_decide.SectionState) -> switch_decide.SectionState:
        """延ばした会話の状態。延ばす前の知らせに従って書いたブロックは捨て、区切りなら続けさせる 1 行を 1 回だけ入力する。"""
        got = ext.in_effect(row)
        state = replace(state, context_limit=got.limit)
        below = state.context_tokens is not None and state.context_tokens < got.decide_from
        if state.next_block is None or row.get("told") is True or not below:
            return state
        signals.drop(self.dir, signals.NEXT_FILE)
        if self._handoff_ready(sec) and ext.change(self.dir, ext.EXTENDED, 0, told=True):
            sec.child.write(self.typed(CONTINUE.format(**got.as_dict())))
            sec.input_at = self.wall.now()
            sec.screen.clear()
            sec.last_output = self.clock()
        return replace(state, next_block=None)

    def _moved_on(self, sec: Section, block: str) -> bool:
        """待つ間に会話が先へ進んだか（応答の途中か、最後の応答がブロック `block` を持たない）。"""
        if not self._answered(sec):
            return True
        return block not in last_assistant_text(transcript.read_tail(str(self._transcript(sec)), self.s.transcript_bytes))

    def _record_extension(self, sec: Section, status: str, row: Mapping[str, Any], tokens: Optional[int]) -> None:
        """延ばした・断った・時間切れと、その時の文脈の量を、判定の記録とラッパーの記録へ残す。書けなくても中継は続ける。"""
        self._log({"kind": "extension", "status": status, "context": tokens})
        line = context_records.extension_row(sec.session_id, ext.in_effect(row), EVENTS[status], tokens)
        try:
            context_records.append(context_records.repo_key(context_records.toplevel(self.s.cwd)), line, self.s.environ)
        except OSError as exc:
            self._log({"kind": "extension", "status": status, "error": str(exc)})
