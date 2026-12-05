"""止まるラッパーが出す続け方の文と、打ち直しの環境変数の値の組み立て（#5250。`wrapper.py` から行数の上限のため分けた）。

`Wrapper` の基底クラス `AgainSteps` が持つ。続け方は、ラッパーの種類（名前つきか端末か）と止まった時点で出し分ける。
次の会話へ切り替える途中で止まった端末のラッパーは、`ndf-next` のブロックを `again_ticket` へ預け、預かりの ID を値に入れる。
預けられなければ `next.json` を消さずに残し、そのファイルから貼る続け方を出す（`next_kept`）。
"""

from __future__ import annotations

import uuid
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
# 預かった引継ぎ文を、打ち直したラッパーが送り先の一致を確かめられずに送らなかったときの 1 行（`{path}` は預かりの本文のファイル）
DEPOSIT_HELD = (
    "ndf-relay: 送り先が止まる前と同じだと確かめられないので、預かった ndf-next のブロックを送らなかった。"
    "起動した claude の送り先（アカウント）を確かめ、続けると決めたら、{path} の block の中身を起動した claude に貼る"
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
    next_kept: bool = False  # ブロックを預けられず、`next.json` を貼るために残した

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
        ticket = str(uuid.uuid4())
        value = MAJOR_AGAIN_RUN.format(again=again.format("new", ticket))
        t = sec.target
        target = (t.account, t.generation) if t is not None and t.account and t.generation else None
        try:
            again_ticket.deposit(self.s.state_dir, ticket, block if block is not None else self._next_block(), target)
        except OSError as exc:
            self.next_kept = True
            return value + DEPOSIT_FAILED.format(why=exc.strerror or type(exc).__name__, path=self.dir / signals.NEXT_FILE)
        signals.drop(self.dir, signals.NEXT_FILE)  # 預けた本文と同じものを残さない
        return value + MAJOR_AGAIN_PASTE

    def _deposit_launched(self, dep: Any, sent: bool) -> None:
        """打ち直した起動が子を起動した。受け取りを起動済みにし、送らなかった本文は貼る場所を出す。"""
        again_ticket.mark_started(self.s.state_dir, dep.ticket, sent)
        if not sent and dep.block:
            self._say(DEPOSIT_HELD.format(path=dep.path))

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
