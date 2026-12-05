"""止まるラッパーが出す続け方の文と、打ち直しの環境変数の値の組み立て（#5250。`wrapper.py` から行数の上限のため分けた）。

`Wrapper` の基底クラス `AgainSteps` が持つ。続け方は、ラッパーの種類（名前つきか端末か）と止まった時点で出し分ける。
次の会話へ切り替える途中で止まった端末のラッパーは、`ndf-next` のブロックを `again_ticket` へ預け、預かりの ID を値に入れる。
預けられなければ `next.json` を消さずに残し、そのファイルから貼る続け方を出す（`next_kept`）。
"""

from __future__ import annotations

import contextlib
import time
from typing import Any, Callable, Optional

from ndf.domains.relay import accounts, again, again_ticket, plugin_update, signals
from ndf.domains.relay.wrapper_launch import Ended

# 大きな版上げで止まる 1 行（#5214 の決定 6）。後半 `{again}` は、ラッパーの種類と止まった時点で出し分ける（#5250）。
# 名前つきのラッパーは `MAJOR_AGAIN_NAMED`、端末のラッパーは打ち直しの文 `MAJOR_AGAIN_RUN`（`{again}` は打ち直しの環境変数の値）。
# 次の会話への切り替えで止まったときは `MAJOR_AGAIN_PASTE` を続ける。続け方は relay.md の「プラグインの更新とラッパーのバージョン」
MAJOR_CHANGED_LINE = "ndf-relay: メジャーバージョンが {own} から {launched} に変わった。次のセグメントを起動しない{again}"
MAJOR_AGAIN_NAMED = (
    "。計画のレーンは、計画の再開の手順で続ける（計画の実行中の作業すべてが再開の対象になる）。"
    "計画の外のラッパーは、名前 {name} の今の登録から起動し直さず、元の起動を頼んだ人に続け方を確かめる"
)
# 履歴に残らない設定ディレクトリ（`export` やシェルの設定で入れた CLAUDE_CONFIG_DIR）もそろえるよう、作業ディレクトリと並べて書く
_TYPE_AGAIN = (
    "元の作業ディレクトリに戻り、起動したときと同じ CLAUDE_CONFIG_DIR を使う（元が未設定か空なら、未設定のまま既定の設定を使う）。"
    "その上で、起動したときのコマンドをシェルの履歴から呼び出し、引数は変えずに、"
    f"先頭に {again.NAME}={{again}} を付けて打つ（前の打ち直しの {again.NAME}= が既に付いていれば、付け足さずにその値を置き換える）"
)
MAJOR_AGAIN_RUN = "。" + _TYPE_AGAIN
MAJOR_AGAIN_PASTE = (
    "。止まった会話の最後の ndf-next のブロックは NDF が預かっていて、打ち直したラッパーが止まる前と同じ送り先で起動できたときに、"
    "起動した claude へ送る。送れなかったときは、そのときに出る 1 行に従う"
)
# 再起動ループの検出に当たり、子が動いている間に一度だけ端末へ出す 1 行（#3864 の決定 13）
# `again` は端末のラッパーなら AGAIN_RUN、名前つきのラッパー（NDF_RELAY_SPAWNED）なら AGAIN_SPIN_NAMED と MAJOR_AGAIN_NAMED
# （起動引数の中身は出さない。#5250）
SPIN_LINE = (
    "ndf-relay: 起動から {seconds:g} 秒未満で次のセグメントへ移ったセグメントが {count} つ続いた（再起動ループ）。"
    "次のセグメントを起動しない。原因を直す{again}"
)
AGAIN_SPIN_NAMED = (
    "。子はまだ動いていて、ラッパーは中継を続ける。名前で止めるコマンド（ndf relay stop・restart）で打ち切らず、"
    "このラッパーが終わるのを待つ。続けるのは、このラッパーが終わったのを確かめてからにする"
)
AGAIN_RUN = (
    "。/exit した後の続け方は、ラッパーの動きで分かれる。ラッパーが止まって続け方を出したら、それに従う。"
    "ラッパーが claude を起動し直したら、その画面で続ける。何も出さずにシェルへ戻ったら、ラッパーはふだんどおり終わっていて、"
    "会話は claude の記録に残っている。続けるときは、" + _TYPE_AGAIN
)
# 預かった引継ぎ文を、打ち直したラッパーが起動した claude へ渡さなかったときの 1 行（`{path}` は預かりの本文のファイル）。
# 送り先の一致を確かめられなかったとき（DEPOSIT_HELD）と、API キーの子が最初の払い出しの前か、本文を書き切る前に止まったとき
# （DEPOSIT_UNSENT）に出す。貼り終えたら利用者がファイルを消す。消した預かりは、残りの記録を NDF が片付ける（Value 6）
_DEPOSIT_DONE = "貼り終えたら {path} を消す（残りの記録は NDF が片付ける）"
DEPOSIT_HELD = (
    "ndf-relay: 送り先が止まる前と同じだと確かめられないので、預かった ndf-next のブロックを送らなかった。"
    "起動した claude の送り先（アカウント）を確かめ、続けると決めたら、{path} の block の中身を claude に貼る。" + _DEPOSIT_DONE
)
# 止まった子には貼れず、同じ値の打ち直しも起動済みとして断られるので、貼れる会話をどこで開くかまで出す（PR 5269 の r4-8）
DEPOSIT_UNSENT = (
    "ndf-relay: 預かった ndf-next のブロックを渡し切る前に claude が止まったので、ブロックは届いていない。"
    "本文は {path} に残る。同じ値で打ち直しても起動済みとして断られる。"
    "このラッパーが別の claude を起動したら、その送り先（アカウント）を確かめてから block の中身を貼る。"
    "シェルに戻ったら、元の作業ディレクトリで、起動したときと同じ権限の設定を付けて新しい会話を開き、"
    "その送り先を確かめてから block の中身を貼る。" + _DEPOSIT_DONE
)
# 打ち直しの受け取りを「起動の途中」と書けないときの停止理由（書けないまま起動すると、途中で終わったときに同じ値で会話を 2 つ開きうる）
DEPOSIT_UNMARKED = (
    "打ち直しの受け取りの記録を書けない（{why}）。同じ値で会話を 2 つ開かないよう、claude を起動せずに止めた。"
    "状態の保存先に書けるようにしてから、同じ値で打ち直す"
)
# ブロックを預けられなかったときに、新しい会話の文の後ろに続ける文（`{path}` は残した `next.json`）
DEPOSIT_FAILED = (
    "。ndf-next のブロックを預けられなかった（{why}）。打ち直したラッパーはブロックを送らずに起動するので、"
    "起動した後に出る送り先の 1 行を確かめ、続けると決めたら、{path} の block の中身を起動した claude に貼る"
)
# 大きな版上げで止まった時点（`_before_start` の `at`）: 最初の子の前・次の会話への切り替え・同じ会話の起動し直し・引継ぎを頼む手
AT_START, AT_SWITCH, AT_SAME, AT_HANDOVER = "start", "switch", "same", "handover"


class AgainSteps:
    """続け方の文と打ち直しの値。設定・状態ディレクトリ・今のセグメント・画面の手は `Wrapper` が持つ。"""

    s: Any
    dir: Any
    _current: Callable[[], Any]
    _say: Callable[[str], None]
    section: Any
    next_kept: bool = False  # ブロックを預けられず、`next.json` を貼るために残した
    # 本文を最初の払い出しまで保留した預かりと、保留したセグメント（子へ渡せたら本文を消し、渡せずに終われば貼り方を出す）
    deposit_wait: Optional[tuple[Any, Any]] = None

    def _spin_line(self) -> str:
        """再起動ループで子が動いている間の 1 行。止まる場合の再開先は名指さない（#5250）。"""
        terminal = AGAIN_RUN.format(again=self._resume_value(self._current()))
        again_ = self._again(AGAIN_SPIN_NAMED + MAJOR_AGAIN_NAMED, terminal)
        return SPIN_LINE.format(seconds=self.s.spin.seconds, count=self.s.spin.count, again=again_)

    def _named(self) -> bool:
        """名前つきのラッパー（リレーハブが起動した。`NDF_RELAY_SPAWNED`）か。"""
        return bool(self.s.environ.get("NDF_RELAY_SPAWNED"))

    def _again(self, named: str, terminal: str) -> str:
        """名前つきのラッパーなら名前を入れた `named`、端末のラッパーなら `terminal`。"""
        return named.format(name=self.s.name) if self._named() else terminal

    def _resume_value(self, sec: Any, handover: Optional[str] = None) -> str:
        """`sec` の会話を開く打ち直しの値（2 つ目からと、元の最初の会話でない会話は `resume:<ID>`。利用者の会話の指定は `first`）。"""
        if sec.number >= 2 or self.s.again in ("new", "resume"):
            return again.format("resume", sec.session_id, handover)
        if self.s.again == "first:" or not self.s.first_session:
            return again.format("first:", sec.session_id, handover)
        return again.format("first", None, handover)

    def _resume_hint(self, sec: Any, new_conversation: bool, handover: bool = False, block: Optional[str] = None) -> str:
        """端末の打ち直しの文。`handover` で止まったセグメントが登録の名前のアカウントなら値に `+handover:<名前>` を付ける。

        次の会話を始める文（`new_conversation`）は、`block`（無ければ `next.json` のブロック）を預けて、預かりの ID を値に入れる。
        名前つきのラッパーは文を使わないので預けない。
        """
        name = sec.account if sec.account and accounts.NAME_RE.fullmatch(sec.account) else None
        if new_conversation:
            return "" if self._named() else self._deposit_hint(sec, block)
        return MAJOR_AGAIN_RUN.format(again=self._resume_value(sec, name if handover else None))

    def _deposit_hint(self, sec: Any, block: Optional[str]) -> str:
        """ブロックを預けて新しい会話の文を返す。送り先は止まったセグメントの登録の名前と世代（確かめられなければ None）。

        預けられなければ `next.json` を残し（`next_kept`）、そこから貼る文を続ける。値は同じ形で、打ち直しは本文を送らずに起動する。
        """
        ticket = again_ticket.new_ticket(time.time())
        value = MAJOR_AGAIN_RUN.format(again=again.format("new", ticket))
        t = sec.target
        target = (t.account, t.generation) if t is not None and t.account and t.generation else None
        text = block if block is not None else self._next_block()
        try:  # 打ち直しは同じ作業ディレクトリでだけ本文を受け取る（別の作業の会話へ渡さない）
            again_ticket.deposit(self.s.state_dir, ticket, text, target, str(self.s.cwd))
        except OSError as exc:
            self.next_kept = True
            return value + DEPOSIT_FAILED.format(why=exc.strerror or type(exc).__name__, path=self.dir / signals.NEXT_FILE)
        signals.drop(self.dir, signals.NEXT_FILE)  # 預けた本文と同じものを残さない
        return value + MAJOR_AGAIN_PASTE

    def _deposit_launching(self, dep: Any, launch: str) -> Optional[Ended]:
        """子を起動する直前に、受け取りを起動の途中にする。書けなければ起動せずに止まる（途中で終わったときに照らせない）。"""
        try:
            again_ticket.mark_launching(self.s.state_dir, dep.ticket, self.s.name, launch)
        except OSError as exc:
            return Ended("precondition", DEPOSIT_UNMARKED.format(why=exc.strerror or type(exc).__name__))
        return None

    def _deposit_launched(self, dep: Any, sec: Any, dropped: bool, launch: str) -> None:
        """打ち直した起動が子を起動した。受け取りを起動済みにし、本文は子へ渡せたと分かってから消す。

        起動の引数で渡した本文はすぐ消す。API キーの子は本文を最初の払い出しまで保留するので、`_deposit_settle` が見届ける。
        送らなかった本文は貼る場所を出す。
        """
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 起動の途中の記録が残り、次の打ち直しは子の起動の記録で起動済みと照らす
            again_ticket.mark_started(self.s.state_dir, dep.ticket, self.s.name, launch)
        if not dep.block:
            return
        if dropped:
            self._say(DEPOSIT_HELD.format(path=dep.path))
        elif sec.target is not None and sec.target.held is not None:
            self.deposit_wait = (dep, sec)
        else:
            self._deposit_delivered(dep)

    def _deposit_delivered(self, dep: Any) -> None:
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 消せない本文は残る。受け取りは起動済みなので、同じ値で送り直さない
            again_ticket.mark_delivered(self.s.state_dir, dep.ticket)

    def _deposit_settle(self, ending: bool = False) -> None:
        """保留した本文を子へ渡せたかを見届ける。書き切れたら本文を消し、書き切れない・保留を捨てた・終わったら貼り方を出す。"""
        if self.deposit_wait is None:
            return
        dep, sec = self.deposit_wait
        same = sec is self.section
        if same and sec.held is not None and not ending:
            return  # まだ最初の払い出しを待っている
        self.deposit_wait = None
        if same and sec.held is None and not sec.must_end and not sec.unsent:
            self._deposit_delivered(dep)
        else:
            self._say(DEPOSIT_UNSENT.format(path=dep.path))

    def _next_block(self) -> str:
        """状態ディレクトリに残った `next.json` のブロック（無い・読めなければ空）。"""
        try:
            got = signals.read_next(self.dir)
        except (signals.SignalError, OSError, UnicodeDecodeError):  # 読めないブロックは預けずに空で始める
            got = None
        return got["block"] if got else ""

    def _start_again(self) -> str:
        """最初の子の前で止まったときの打ち直しの文。打ち直した起動は、受けた値をそのまま出し直す（同じ会話・入力・引継ぎ先を保つ）。"""
        value = self.s.again_value or again.format("start")
        return MAJOR_AGAIN_RUN.format(again=value) + (MAJOR_AGAIN_PASTE if self.s.again == "new" else "")

    def _stop_for_major(self, target: plugin_update.Target, at: str, block: Optional[str] = None) -> Ended:
        """案内の 1 行を出し、次の子を起動せずに止まる（I7）。設定ディレクトリへは書かない（#5214）。

        1 行の後半は、ラッパーの種類と止まった時点 `at` で出し分ける（#5250）。起動の引数・パスは入れない。
        """
        launched, root = target.version, target.root
        if launched is None or root is None:
            raise ValueError("起動先が分からないまま止めない（I8）")
        if at == AT_START:
            terminal = self._start_again()
        else:
            sec = self._current()
            terminal = self._resume_hint(sec, new_conversation=at == AT_SWITCH, handover=at == AT_HANDOVER, block=block)
        line = MAJOR_CHANGED_LINE.format(own=self.s.version, launched=launched, again=self._again(MAJOR_AGAIN_NAMED, terminal))
        self._say(line)
        return Ended("precondition", line)
