"""ラッパーの子を止める手順と、キーの子の停止の共通の経路（#3604 #3864 の決定 12・I9。`wrapper.py` から行数の上限のため分けた）。

`Wrapper` の基底クラス `StopSteps` が持つ。

- 子を止める手順（`_stop_if_clear`・`_stop_child`・`_halt_broken` など）は、質問の hook と同じロックの中で子を止める（I4）
- キーの子（`Target.helper` のある子。API キーの設定の従量の接続）は、見回りの `_loop` の (2) で `_drift` が起動の後の設定の変更
  （接続先・資格情報・helper）を確かめ、`_key_auth` が helper の拒み・記録の異常・失敗のマーク・401・設定の当たりを確かめると
  `Section.must_end` を立て、(3) で `_stop_revoked` が替え先の候補を読む前に旧子を止める。止めた見回りの `_state` で `_revoked_pick` だけが替え先を読む（別冊の「止める時点」）
- 替え先が無ければ `_on_revoked` が直し方の 1 行（認証の失敗）か設定の当たりの 1 行を出し、`account_unavailable` で終える。
  子を残したまま待つ経路は無い（`stalled` にしない）
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from ndf.contracts import limits
from ndf.domains.relay import (
    account_choice,
    account_decide,
    accounts,
    child_reap,
    key_helper,
    launch_inputs,
    observe,
    signals,
    switch_decide,
)
from ndf.domains.relay.account_decide import Pick
from ndf.domains.relay.account_registry import METERED
from ndf.domains.relay.launch_target import Target
from ndf.domains.relay.wrapper_auth import auth_fix
from ndf.domains.relay.wrapper_busy import Busy
from ndf.domains.relay.wrapper_launch import CHILD_ALIVE, Ended

Section = Any  # `wrapper.Section`（import の輪を作らないよう型の名前だけで受ける）
HALT_BROKEN = "質問が閉じるか子の終わりを待ってから止める"
# 止めた子の起動の記録か質問を外せないとき（後継を起動しない）
LAUNCH_STUCK = "止めた子の起動の記録（{dir}/launch.json）か質問（{dir}/question.json）を外せない。次の子を起動せずに止める"
# 止める必要が立った見回りで 1 回出す（以後の入力は子へ送らず捨てる）
DROP_LINE = "ndf-relay: API キーの設定が変わったので入力を子へ送らない。子が止まるのを待つ（入力は替えた後に打ち直す）"
DRIFT_LINE = "ndf-relay: API キーの子の送信先・認証の設定（{source}）が起動のときと変わったので止めた。設定を戻すか、ndf relay で起動し直す"
REVOKED_END = "{reason}。会話を送らずに止めた。直してから ndf relay で続ける"
# 最初の払い出しを見届けた後、保留した入力を送る前に子の画面が静かであるべき秒。Claude Code 2.1.330 は入力欄を描く前（起動から
# 約 0.2 秒）に helper を呼び、入力欄を描く前に打った入力は捨てる（2026-11-22 に実の子で確かめた。描いた後の約 0.5 秒なら届く）
TYPE_QUIET = 1.0


class StopSteps:
    """`Wrapper` の子を止める手順。属性と手（`_say`・`_log`・`_pump`・`_write_state`・`_confirm` など）は `Wrapper` が持つ。"""

    s: Any
    dir: Path
    store: Path
    clock: Callable[[], float]
    wall: Any
    tried: set[str]
    key_memo: Optional[tuple]
    _say: Callable[[str], None]
    _log: Callable[[Mapping[str, Any]], None]
    _pump: Callable[[float], None]
    _write_state: Callable[[str, str], None]
    _current: Callable[[], Section]
    _auth_seen: Callable[[Section, str], bool]
    _recheck_choice: Callable[[Section], Optional[str]]
    _confirm: Callable[[Section, str, float, Callable[[launch_inputs.Inputs], Pick]], Pick]

    # ---------------------------------------------------------------- 子を止める

    def _stop_if_clear(self, sec: Section, allow: Optional[Callable[[Busy], bool]] = None) -> str:
        """質問の hook と同じロックを待たずに取り、質問のファイルが無ければロックを持ったまま子を止める（I4）。

        `allow` を渡すと、同じロックの中でバックグラウンドの作業の記録を読み直し、偽なら止めない（#4049。開始の記録も同じロックの
        中で書かれるので、読み直しの後に作業は始まらない）。
        `"stopped"` は子の終わりを確かめた、`"held"` はロックを取れない・質問のファイルが在る・`allow` が偽（子にも何もしない）、
        `"alive"` は強制終了しても子が終わらない。止めたら止めた子の起動を今の起動から外し、残った hook が書けないようにする。
        """
        with signals.held(self.dir / signals.STOP_LOCK, 0) as got:
            if not got or signals.question_present(self.dir):
                return "held"
            if allow is not None and not allow(signals.read_busy(self.dir, sec.launch, sec.session_id)):
                return "held"
            stopped = self._stop_child(sec)
            signals.set_launch(self.dir, None)
            return "stopped" if stopped else "alive"

    def _not_stopped(self, stopped: str, sec: Section) -> Optional[Ended]:
        """子を止められなかったときの終わり。確かめが外れた（`held`）なら何もせず次の見回りで決め直し、終わらない子なら止まる。

        `held` ならセグメントは続くので、終わりの時刻を取り消す（回答待ちの間もセグメントの長さに数え、次の判断で求め直す）。
        """
        if stopped == "held":
            sec.ended_at = None
            return None
        return self._child_alive(sec)

    @staticmethod
    def _child_alive(sec: Section) -> Ended:
        return Ended("refused", CHILD_ALIVE.format(pid=sec.child.pid, seconds=limits.seconds("relay.child-exit")))

    def _halt_broken(self, exc: Exception) -> Ended:
        """設定が壊れたときの終わり。回答待ちの質問を残したまま子を止めず、ロックの中の確かめが通るか子が終わるまで待つ（決定 5）。

        待つ間は判断をせず（切り替え・起動し直し・引継ぎ・転送をしない）、子の出力と利用者の入力だけをそのまま渡す。
        """
        sec = self._current()
        self._write_state("waiting", f"{exc}。{HALT_BROKEN}")
        while sec.child.isalive():
            stopped = self._stop_if_clear(sec)
            if stopped == "alive":
                return self._child_alive(sec)
            if stopped == "stopped":
                break
            self._pump(self.s.tick)
        return Ended("config_broken", str(exc))

    def _stop_child(self, sec: Section, deadline: Optional[float] = None) -> bool:
        """子を強制終了し、`deadline`（`clock`。既定は今から `relay.child-exit` の秒）までに子の終わりを確かめたら真。

        待つ間はマスター側を読み捨てる（`child_reap.reap_child`。macOS で出力の排出を待って残る子を終わらせる。#5329）。
        """
        deadline = self.clock() + limits.seconds("relay.child-exit") if deadline is None else deadline
        return child_reap.reap_child(sec.child, deadline, self.clock, self.s.tick)

    # ---------------------------------------------------------------- キーの子の停止（決定 12）

    def _must_end(self, sec: Section, cause: str, at: Optional[float] = None) -> None:
        """止める必要を立てる（同じ見回りの `_key_step` が子を止める）。`end_cause` は最初に書いた側のまま。初めて立てたときに 1 行出す。

        旧子の終わりの期限 `stop_by` を `at`（当たりを確かめた時刻。既定は今）+ `relay.child-exit` に決める（同じ見回りの拒否の
        マークの待ちはこの期限の中に入る）。
        """
        if sec.must_end:
            return
        sec.must_end, sec.end_cause = True, cause
        sec.stop_by = (self.clock() if at is None else at) + limits.seconds("relay.child-exit")
        sec.held = None  # 保留した入力も送らずに捨てる（後継にも渡さない）
        self._say(DROP_LINE)

    def _drift(self, sec: Section) -> None:
        """キーの子の起動の後の設定の変更を確かめる（詳細設計書の「起動の後の設定の変更」）。源のスタンプが変わった見回りだけ確かめ直す。

        接続先・資格情報・helper の変更（`verify` の外れ）で `must_end` を立てる。候補・`choose` を読まず、`tried` に入れない
        （別冊の「設定の変更でキーの子を止める範囲」）。
        """
        t = sec.target
        if sec.drift_stamps is not None and launch_inputs.unchanged(sec.drift_stamps):
            return
        started = account_choice.Started(t.resolved.helper if t.resolved is not None else None, t.version)
        code, sec.drift_stamps = account_choice.drift(t.env, t.argv, self.s.cwd, started)
        if code is None:
            return
        self._log({"kind": "auth_drift", "account": t.account, "items": [code]})
        sec.end_source = key_helper.SETTINGS_FILE
        self._must_end(sec, "drift")

    def _key_auth(self, sec: Section, screen: str) -> None:
        """キーの子の helper の拒み・記録の異常・失敗のマークと 401 を認証の失敗、`gate` の行などを設定の当たりとして確かめ、フラグだけを立てる。

        候補・`choose` を読まず、`hold` もしない。設定の当たりと同時なら、認証の失敗として扱わない。401 では止める前に拒否のマークを
        記録へ足す（別冊の「同時の当たり」）。
        """
        rec = sec.target.helper
        stamp = (sec.launch, key_helper.stamp(self.dir, rec))
        seen = key_helper.Seen(False, None)
        if self.key_memo != stamp:  # スタンプが変わったときだけ読む（当たれば同じ見回りで止めるので、外れた読みだけを残す）
            seen = key_helper.watch(self.dir, rec)
            self.key_memo = stamp
        if seen.paid:
            sec.paid = True
        refused = self._auth_seen(sec, screen)
        at = self.clock()  # 確かめた時刻（この見回りで止めへ移るなら、旧子の終わりの期限の起点）
        if refused:  # 錠を待つのも旧子の終わりの期限の中（待った分だけ終わりを待つ時間が減る）。書けなくても同じ見回りで子を止める
            key_helper.deny(rec, min(limits.value(key_helper.POLICY, "lock"), limits.seconds("relay.child-exit")))
        if seen.source is not None:
            sec.end_source = sec.end_source or seen.source
            self._must_end(sec, "drift", at=at)
        if (seen.auth or refused) and not sec.must_end:
            self.tried.add(switch_decide.target_key(sec.account))
            self._must_end(sec, "auth", at=at)

    def _key_step(self) -> Optional[Ended]:
        """`_loop` の (2)〜(3)。キーの子なら `_key_auth` などを打ち、止める必要が立てば旧子を止める。止められなければ終わりを返す。"""
        sec = self._current()
        if sec.target is not None and sec.target.helper is not None:
            self._drift(sec)
            self._key_auth(sec, observe.plain(bytes(sec.screen)))
            self._first_payout(sec)
        return self._stop_revoked(sec) if sec.must_end else None

    @staticmethod
    def typed(prompt: str) -> bytes:
        """最初のプロンプトを子の端末へ打つバイト列（貼り付けの括りで 1 つの入力にし、改行で送る）。"""
        return b"\x1b[200~" + prompt.encode() + b"\x1b[201~\r"

    def _note_first_input(self, sec: Section, prompt: str, target: Target) -> None:
        """起動の引数で最初のプロンプト `prompt` を送った時刻を残す。キーの子は初回のプロンプトの有無によらず、最初の払い出しを
        見届けるまで入力を保留する（未確認の接続先へ会話を送らない）。"""
        sec.input_at = self.wall.now() if prompt and target.held is None and not target.dropped else None
        if target.helper is not None:
            sec.held = [] if target.held is None else [self.typed(target.held)]

    def _first_payout(self, sec: Section) -> None:
        """最初の払い出しを見届けたら保留した入力を順に送る。`relay.key-helper` の `first` を過ぎても見届けなければ、設定の当たり
        （出所は設定ファイル）として止める（別冊の「最初の払い出しまで送らない」）。"""
        if sec.held is None or sec.must_end:
            return
        if sec.paid:
            if self.clock() - sec.last_output < TYPE_QUIET:
                return  # 入力欄を描き終えるまで待つ
            held, sec.held = sec.held, None
            for data in held:
                sec.child.write(data)
            if held:
                sec.input_at = self.wall.now()
                sec.screen.clear()
        elif self.clock() - sec.started_at >= limits.value(key_helper.POLICY, "first"):
            sec.end_source = sec.end_source or key_helper.SETTINGS_FILE
            self._must_end(sec, "drift")

    def _forget_tried(self, sec: Section) -> None:
        """替えた子が応答を 1 つ返したら、この続きで認証に失敗した接続先の記録（`tried`）を空にする（決定 6）。"""
        if not self.tried or sec.replied or sec.must_end or sec.auth_at is not None:
            return  # 認証に失敗した子の応答では空にしない（その子の接続先を残したまま替え先を選ぶ）
        got = observe.turn_done(observe.transcript_path(self.s.environ, self.s.cwd, sec.session_id), self.s.transcript_bytes)
        if got is not None and got[0] and got[1] is not None and got[1] > sec.wall_started:
            sec.replied = True
            self.tried.clear()

    def _clear_launch(self) -> bool:
        """（ロックの中で）今の起動を外して質問を消し、どちらも確かめたら真。書けない・消せない・確かめが外れれば偽。"""
        try:
            signals.set_launch(self.dir, None)
            (self.dir / signals.QUESTION_FILE).unlink(missing_ok=True)
        except (OSError, signals.SignalError):  # noqa: NDF401 ファイル: 外せなければ呼び手がロックを待って打ち直す
            return False
        return signals.current_launch(self.dir) is None and not signals.question_present(self.dir)

    def _stop_revoked(self, sec: Section) -> Optional[Ended]:
        """キーの子の旧子を止める。質問が在っても見送らず、ロックを取れなくても止めるのを先にし、止めた後に外し直す。

        子が終わらなければ `CHILD_ALIVE`、起動の記録か質問を外せなければ `LAUNCH_STUCK` で終え、替え先を選ばない。
        """
        if sec.ended_at is None:
            sec.ended_at = self.clock()
        cleared = False
        try:
            with signals.held(self.dir / signals.STOP_LOCK, 0) as got:
                cleared = got and self._clear_launch()
                stopped = self._stop_child(sec, sec.stop_by)
        except OSError:  # ファイル: ロックの操作が落ちても止めるのを先送りしない
            stopped = self._stop_child(sec, sec.stop_by)
        if not stopped:
            return self._child_alive(sec)
        if not cleared:
            try:
                with signals.held(self.dir / signals.STOP_LOCK, limits.seconds("relay.child-exit")) as got:
                    cleared = got and self._clear_launch()
            except OSError:  # ファイル: 外せなければ後継を起動しない
                cleared = False
        return None if cleared else Ended("refused", LAUNCH_STUCK.format(dir=self.dir))

    def _revoked_pick(self, sec: Section, now: float) -> Optional[Pick]:
        """止めた旧子の替え先（起動の理由 `revoked`）。止める直前の確かめで外れたら作り直し、尽きた・読めなければ None。"""

        def judge(inputs: launch_inputs.Inputs) -> Pick:
            rows = inputs.usage.rows if inputs.usage is not None else []
            pool = account_decide.Pool(inputs.candidates(), inputs.fallbacks(), explicit=self._explicit())
            return account_decide.choose("auth", sec.account, rows, pool, self.s.need)

        try:
            while True:
                pick = self._confirm(sec, "revoked", now, judge)
                if pick.kind != "switch":
                    return None
                if self._recheck_choice(sec) is None:
                    return pick
        except (accounts.AccountError, OSError):  # noqa: NDF401 ファイル: 旧子は止めてあり、替え先無しとして revoked で終える
            return None

    def _on_revoked(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        """替え先の無いキーの子の停止。旧子は `_stop_revoked` が止めてある。直し方か設定の当たりの 1 行を出して終える。"""
        if sec.end_cause == "auth":
            self._say(auth_fix(METERED))
        else:
            self._say(DRIFT_LINE.format(source=sec.end_source or key_helper.SETTINGS_FILE))
        return Ended("account_unavailable", REVOKED_END.format(reason=step.reason))
