"""開いている質問へ回答の 1 行を渡す手順（#4304。`Wrapper` の基底クラス `AnswerSteps` が持つ）。

`ndf relay answer` が書いた `answer.json` の ID が開いている質問と同じなら、質問の hook と同じ排他の中で起動の記録と
質問のファイルを外してから子を止め、同じ会話をその 1 行で続ける（`claude --resume <ID> <1 行>`）。開いていた質問は、
Claude Code が中断として閉じ、1 行を次の入力として受ける（2026-11-30 に Claude Code 2.1.332 の実の子で確かめた）。
渡せたか（`entered`）は、続けた子の起動の記録（子の SessionStart の hook が書く）を確かめ、API キーの子では保留した 1 行を
端末へ送った後に書く。1 行は `claude` の起動の引数の最後に付くので、`-` で始まる行（`signals.dashed_line`）は受けない。
"""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional

from ndf.adapters import transcript
from ndf.contracts import limits
from ndf.domains.relay import keep_cache, launch_target, signals, switch_decide
from ndf.domains.relay.launch_target import Choice
from ndf.domains.relay.wrapper_launch import Ended

Section = Any  # `wrapper.Section`（import の輪を作らないよう型の名前だけで受ける）
# 回答の結果の詳細（`answer-result.json` の `detail`）
CLOSED = "質問が閉じたか替わった"
NOT_STOPPED = "子が終わらない"
ENDED_EARLY = "続けた子が会話を始める前に終わった"
NOT_TYPED = "続けた子を、回答の 1 行を入力する前に止めることになった"
DASHED = "回答の 1 行が - で始まり、claude がオプションとして読む"
ENTERED = "回答の 1 行で会話を続けた"
EXPIRED = "会話のキャッシュが失効したか、生きていると確かめられない"


class AnswerSteps:
    """`Wrapper` の回答の受け渡し。属性と手（`_log`・`_relaunch`・`_stop_child`・`_clear_launch` など）は `Wrapper` が持つ。"""

    dir: Path
    _log: Callable[[Mapping[str, Any]], None]
    _current: Callable[[], Section]
    _stale: Callable[[Section, Mapping[str, Any]], Optional[str]]
    _stop_child: Callable[..., bool]
    _clear_launch: Callable[[], bool]
    _child_alive: Callable[[Section], Ended]
    _relaunch: Callable[..., Optional[Ended]]
    _transcript: Callable[[Section], Path]
    wall: Any
    s: Any

    def _answer_line(self, sec: Section, qid: Optional[str]) -> Optional[str]:
        """開いている質問（ID `qid`。開いていなければ None）と同じ ID の回答の 1 行。違う ID の回答は消して `failed` を書く。"""
        sec.answer = None
        got = signals.read_answer_signal(self.dir)
        if got is None:
            return None
        if signals.dashed_line(got["line"]):  # `ndf relay answer` を通らずに書かれた行も起動の引数に載せない
            self._answer_failed(got["tool_use_id"], DASHED, got.get("attempt"))
            return None
        if qid is not None and got["tool_use_id"] == qid:
            sec.answer = got
            return got["line"]
        self._answer_failed(got["tool_use_id"], CLOSED, got.get("attempt"))
        return None

    def _answer_failed(self, tool_use_id: str, detail: str, attempt: Optional[str] = None) -> None:
        """子を止める排他の中で、同じ試行の要求が残っていればそれを消して `failed` を書く。

        排他を取れなければ何もせず、要求を残して次の見回りで読み直す。要求が別の試行へ替わったか取り下げられていれば、
        新しい要求を消さず、取り下げた側が知っている結果も書かない。
        """
        with signals.held(self.dir / signals.STOP_LOCK, 0) as got:
            if got:
                self._settle_locked(tool_use_id, "failed", detail, attempt)

    def _settle_locked(self, tool_use_id: str, result: str, detail: str, attempt: Optional[str]) -> None:
        """排他の中で呼ぶ。`answer.json` が同じ質問・同じ試行の要求なら消して結果を書く。別の要求なら何も変えない。

        取り下げを記録した試行の要求（記録の後に消せずに残ったもの）は、消すだけで結果を書かない。試行の SSOT を読めない間は、
        要求も結果も変えない（再起動の後は前の質問が閉じたと読むので、ここで消すと取り下げていないかもしれない回答の本文を失う。
        要求は、その試行の取り下げか次の回答の要求が片付ける）。結果は要求を消す前に SSOT へ書き、書けなければ要求を残して
        次の見回りで書き直す（SSOT の無い試行を、取り下げが「入力されない」と判定するため）。
        """
        now = signals.read_answer_signal(self.dir)
        if now is None or now["tool_use_id"] != tool_use_id or now.get("attempt") != attempt:
            return
        drawn = signals.answer_withdrawn(self.dir, tool_use_id, attempt)
        if drawn is None:
            return
        if not drawn and not self._answer_result(tool_use_id, result, detail, attempt):
            return
        signals.drop(self.dir, signals.ANSWER_FILE)

    def _answer_result(self, tool_use_id: str, result: str, detail: str, attempt: Optional[str] = None) -> bool:
        """回答の結果を要求と同じ試行の ID で試行の SSOT・`answer-result.json`・`log.jsonl` に書く。SSOT を書けなければ偽。"""
        wrote = signals.write_answer_result(self.dir, tool_use_id, result, detail, attempt)
        if wrote and attempt is not None:
            self._drop_taken(attempt)
        self._log({"kind": "answer_result", "tool_use_id": tool_use_id, "result": result, "reason": detail, "attempt": attempt})
        return wrote

    def _drop_taken(self, attempt: str) -> None:
        """結果を書いた試行の、取って結果をまだ書いていない目印（`answer-taken/<試行の ID>`）を消す（#5151）。消せなければ残す
        （待機を出る手は目印の指す試行の SSOT の状態で決めるので、残った目印は処理中と読まれない。次の起動の始めに消す）。"""
        if signals.valid_attempt(attempt):
            drop_mark(self.dir, attempt)

    def _cache_alive(self, sec: Section) -> bool:
        """子の会話のキャッシュが、今の時刻まで生きていると会話の記録から言えるか。記録の場所が無ければ偽。"""
        path = self._transcript(sec)
        if sec.session_id is None:
            return False
        tail = transcript.read_tail(str(path), self.s.transcript_bytes)
        return keep_cache.reusable_cache(tail, self.wall.now(), float(limits.value("cache.wake", "seconds"))).alive

    def _on_answer(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        """子を止め、同じ会話を回答の 1 行（`step.prompt`）で続ける。続けた子に、結果を待つ回答の ID を残す。"""
        tool_use_id, attempt = sec.answer["tool_use_id"], sec.answer.get("attempt")
        stopped = self._stop_for_answer(sec, tool_use_id)
        if stopped == "held":  # answer.json を残し、次の見回りでもう一度止める
            sec.ended_at = None
            return None
        # 閉じた質問（mismatch）・取り下げ（withdrawn）・失効（expired）は子を止めない。要求の削除と結果の記録は排他の中で済んでいる
        if stopped in ("mismatch", "withdrawn", "expired"):
            sec.ended_at = None
            return None
        if stopped == "alive":  # 要求は子を止める前に排他の中で消した。消した後に書かれた次の試行の要求は消さない
            self._answer_result(tool_use_id, "failed", NOT_STOPPED, attempt)
            return self._child_alive(sec)
        choice = Choice(launch_target.named(sec.account), fixed=True)  # 同じ会話を別の認証で続けない
        ended = self._relaunch(step, sec, choice, "cut", handover_asked=sec.handover_asked)
        if ended is not None:
            self._answer_result(tool_use_id, "failed", ended.reason, attempt)
            return ended
        self._current().answering = tool_use_id
        self._current().answering_attempt = attempt
        return None

    def _stop_for_answer(self, sec: Section, tool_use_id: str) -> str:
        """質問の hook と同じ排他の中で、開いている質問の ID が `tool_use_id` と同じことを確かめ、起動の記録と質問を外してから子を止める。

        返りは `stopped`・`held`（排他を取れない・外せない）・`mismatch`（質問が閉じたか替わった）・`alive`（子が終わらない）・
        `withdrawn`（読んだ後に要求が取り下げられた。試行の SSOT を読めない間は `held`）・`expired`（要求が `require_cache` で、会話のキャッシュが失効したか確かめられない。子は止めない）。
        質問のファイルが在っても止める（`_stop_if_clear` は質問が在ると止めないので使わない）。子を止めると決めたら、同じ排他の中で
        `answer.json` を消してから止める（排他を放した後に来た取り下げは、消した要求を対象にしない）。`mismatch` と `expired` も、
        同じ排他の中で試行の ID が一致する要求だけを消し、結果を書く（排他を放した後に書かれた次の試行の要求を消さない）。
        """
        asked = sec.answer
        attempt = asked.get("attempt") if asked is not None else None
        with signals.held(self.dir / signals.STOP_LOCK, 0) as got:
            if not got:
                return "held"
            kept = self._request_kept(asked) if asked is not None else "kept"
            if kept != "kept":  # 試行の SSOT を読めない間は、要求を残して子を止めない
                return "held" if kept == "unknown" else "withdrawn"
            try:
                question = signals.read_question(self.dir)
            except signals.SignalError:  # 読めない質問は ID を確かめられないので、閉じたとして扱う
                question = None
            if question is None or signals.question_id(question) != tool_use_id or self._stale(sec, question) is not None:
                self._settle_locked(tool_use_id, "failed", CLOSED, attempt)
                return "mismatch"
            if asked is not None and asked.get("require_cache") is True and not self._cache_alive(sec):
                self._settle_locked(tool_use_id, "cache-expired", EXPIRED, attempt)
                return "expired"
            if not self._taken(tool_use_id, attempt) or not self._clear_launch():
                return "held"
            signals.drop(self.dir, signals.ANSWER_FILE)
            return "stopped" if self._stop_child(sec) else "alive"

    def _taken(self, tool_use_id: str, attempt: Optional[str]) -> bool:
        """要求を消す前に、試行の SSOT へ `taken` を書く（排他の中で呼ぶ）。書けなければ偽で、要求を残して子を止めない。

        取り下げは、SSOT が無く要求も残っていない試行を「次の要求に置き換わった・入力されない」と判定する。この判定が成り立つよう、
        ラッパーが要求を取った試行には必ず SSOT を残す。試行の ID が無い要求（古い CLI が書いた要求）は取り下げられないので書かない。
        """
        if attempt is None:
            return True
        try:
            # 待機を出る手が、試行の SSOT をすべて読まずに処理中の試行を見つける目印（中身は空。#5151）
            created = place_mark(self.dir, attempt)
        except OSError:  # noqa: NDF401 ファイル: 目印を置けなければ（保存先がリンク・同名の別の項目など）要求を残し、次の見回りで取り直す
            return False
        try:
            signals.write_attempt(self.dir, tool_use_id, attempt, "taken")
        except OSError:  # noqa: NDF401 ファイル: 書けなければ要求を残し、次の見回りで取り直す
            if created:  # 今置いた目印だけを外す（SSOT の無い目印は、起動の始めの片付けが NDF のものと確かめられず残る）
                drop_mark(self.dir, attempt)
            return False
        return True

    def _request_kept(self, asked: Mapping[str, Any]) -> str:
        """読んだ要求（`asked`）と同じ試行の要求が、取り下げられずに `answer.json` に今も残っているか（排他の中で呼ぶ）。

        返りは `kept`（残っている）・`withdrawn`（消えたか、取り下げの記録がある）・`unknown`（試行の SSOT を読めない）。
        取り下げの記録がある試行は、要求が残っていても入力しない。取り下げが記録の後に要求を消せずに終わった場合で、残った要求はここで消す。
        """
        now = signals.read_answer_signal(self.dir)
        if now is None or now["tool_use_id"] != asked["tool_use_id"] or now.get("attempt") != asked.get("attempt"):
            return "withdrawn"
        drawn = signals.answer_withdrawn(self.dir, asked["tool_use_id"], asked.get("attempt"))
        if drawn is None:
            return "unknown"
        if drawn:
            signals.drop(self.dir, signals.ANSWER_FILE)
            return "withdrawn"
        return "kept"

    def _forget_withdrawn(self) -> None:
        """起動の始めに、前の実行が残した取り下げ済みの要求を子を止める排他の中で消す。排他を取れなければ残す（次の起動で片付ける）。
        前の実行が要求を取ったまま結果を書かずに終わった試行の目印（`answer-taken/`）も消す。今の実行はその試行を処理しないので、
        待機を出る手に処理中と読ませ続けない（#5151）。"""
        with signals.held(self.dir / signals.STOP_LOCK, float(limits.value("hook.ask-forward", "seconds"))) as got:
            if got:
                signals.forget_withdrawn(self.dir)
                clear_taken(self.dir)

    def _note_answer(self, sec: Section, alive: bool) -> None:
        """回答の 1 行で続けた子が 1 行を受けたら `entered` を、受ける前に止まるか終われば `failed` を書く。

        受けたと見なすのは、子の起動の記録（子の SessionStart の hook が書く）があり、1 行を保留していない場合だけである。
        API キーの子は、1 行を起動の引数に載せず `sec.held` に保留し、最初の払い出しを見届けてから端末へ送る（`_first_payout`）。
        SessionStart は払い出しより前に動くので、起動の記録だけで `entered` にすると、送る前に払い出しで止まった回答を失う。
        止める必要が立った子（`sec.must_end`）は保留した 1 行を送らずに捨てるので `failed` にする。
        見回りのたびに、子の終わりを扱う前に呼ぶ（`alive` はその見回りで読んだ子の生き死に）。
        """
        tool_use_id, attempt = sec.answering, sec.answering_attempt
        if tool_use_id is None:
            return
        if sec.must_end:
            sec.answering = None
            self._answer_result(tool_use_id, "failed", NOT_TYPED, attempt)
        elif sec.held is None and signals.read_busy(self.dir, sec.launch, sec.session_id) is not None:
            sec.answering = None
            self._answer_result(tool_use_id, "entered", ENTERED, attempt)
        elif not alive:
            sec.answering = None
            self._answer_result(tool_use_id, "failed", ENDED_EARLY, attempt)


# 目印の保存先を開くフラグ。最後の要素がリンクなら開かず、以後の列挙・作成・削除はこの開いたディレクトリに対して行う
# （確かめてから操作するまでに保存先をリンクへ差し替えられても、リンク先を操作しない。#5151）
_MARKS_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_MARK_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


@contextmanager
def _opened_marks(directory: Path) -> Iterator[Optional[int]]:
    """処理中の試行の目印の保存先（`<ラッパーの保存先>/answer-taken`）を、リンクをたどらずに開いた記述子。無い・リンク・
    ディレクトリでなければ None（別の場所のファイルを操作しない）。"""
    try:
        fd = os.open(directory / signals.ANSWER_TAKEN_DIR, _MARKS_DIR_FLAGS)
    except OSError:  # noqa: NDF401 ファイル: 無い・読めない・リンクの保存先には目印が無いとして扱う
        yield None
        return
    try:
        yield fd
    finally:
        os.close(fd)


def _is_mark(marks: int, name: str) -> bool:
    """開いた保存先の項目 `name` が、NDF の置く形の目印（リンクでない空の通常ファイル）か。読めなければ偽（触らない側に倒す）。"""
    try:
        found = os.stat(name, dir_fd=marks, follow_symlinks=False)
    except OSError:  # noqa: NDF401 ファイル: 読めない項目は目印と確かめられない
        return False
    return stat.S_ISREG(found.st_mode) and found.st_size == 0


def place_mark(directory: Path, attempt: str) -> bool:
    """試行 `attempt` の目印を、リンクをたどらずに新しく作る。作れば真、NDF の形の目印が既にあれば偽（中身も時刻も変えない）。
    保存先がリンク・ディレクトリでない、同名の項目が目印の形でない（リンクなど）ときは `OSError` を送出する。"""
    (directory / signals.ANSWER_TAKEN_DIR).mkdir(exist_ok=True)
    with _opened_marks(directory) as marks:
        if marks is None:
            raise OSError(f"目印の保存先がラッパーの保存先の中のディレクトリでない: {directory / signals.ANSWER_TAKEN_DIR}")
        try:
            os.close(os.open(attempt, _MARK_FLAGS, 0o600, dir_fd=marks))
        except FileExistsError:
            if _is_mark(marks, attempt):
                return False
            raise
        return True


def drop_mark(directory: Path, attempt: str) -> None:
    """試行 `attempt` の目印を、開いた保存先に対して消す。目印の形でない項目・リンクの保存先は触らない。消せなければ残す
    （目印の指す試行の SSOT の状態で決めるので、残っても処理中と読まれない。次の起動の始めに消す）。"""
    with _opened_marks(directory) as marks:
        if marks is not None and _is_mark(marks, attempt):
            _unlink_mark(marks, attempt)


def clear_taken(directory: Path) -> None:
    """ラッパーの保存先の、前の実行が残した処理中の試行の目印を消す（起動の始めに、子を止める排他の中で呼ぶ）。

    消すのは、NDF が置いたと確かめられた項目だけである。名前が試行の ID の形で、リンクでない空の通常ファイルで、同じ ID の試行の
    SSOT が NDF の書いた形で残っているもの（NDF は SSOT へ `taken` を書く直前に目印を置き、SSOT を書けなければ置いた目印を外す）。
    保存先がリンクなら何も消さず、列挙と削除は開いた保存先に対して行う。"""
    with _opened_marks(directory) as marks:
        if marks is None:
            return
        try:
            names = sorted(os.listdir(marks))
        except OSError:  # noqa: NDF401 ファイル: 列挙できなければ残す（次の起動で片付ける）
            return
        for name in names:
            if signals.valid_attempt(name) and _is_mark(marks, name) and signals.attempt_recorded(directory, name):
                _unlink_mark(marks, name)


def _unlink_mark(marks: int, name: str) -> None:
    """開いた保存先から目印 `name` を消す。消せなければ残す（残っても処理中と読まれない。次の起動の始めに消す）。"""
    try:
        os.unlink(name, dir_fd=marks)
    except OSError:  # noqa: NDF401 ファイル: 消せない目印は次の起動の始めに消す
        return
