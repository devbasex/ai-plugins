"""ラッパーの打ち直しの案内と、止まった時点ごとの 1 行の組み立て（#5250。`wrapper.py` から行数の上限のため分けた）。

`Wrapper` の基底クラス `AgainSteps` が持つ。大きな版上げで止まったとき（`_stop_for_major`）と再起動ループで止まったとき
（`_spin_again`・`_spin_line`）の 1 行を、ラッパーの種類（名前つきか端末か）と止まった時点で出し分ける。打ち直しの環境変数の
値の形は `again` が持つ。
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from ndf import identity
from ndf.domains.relay import accounts, again, plugin_update
from ndf.domains.relay.wrapper_launch import Ended

Section = Any  # `wrapper.Section`（import の輪を作らないよう型の名前だけで受ける）
# 大きな版上げで止まる 1 行（#5214 の決定 6）。後半 `{again}` は、ラッパーの種類と止まった時点で出し分ける（#5250）。
# 名前つきのラッパーは `MAJOR_AGAIN_NAMED`、端末のラッパーは打ち直しの文 `MAJOR_AGAIN_RUN`（`{again}` は打ち直しの環境変数の値）。
# 次の会話への切り替えで止まったときは `MAJOR_AGAIN_PASTE` を続ける。続け方は relay.md の「プラグインの更新とラッパーのバージョン」
MAJOR_CHANGED_LINE = "ndf-relay: メジャーバージョンが {own} から {launched} に変わった。次のセグメントを起動しない{again}"
MAJOR_AGAIN_NAMED = "。名前 {name} の今の登録から起動し直さず、元の起動を頼んだ人に続け方を確かめる"
_TYPE_AGAIN = (
    "同じ作業ディレクトリで、起動したときのコマンドをシェルの履歴から呼び出し、引数は変えずに、"
    f"先頭に {again.NAME}={{again}} を付けて打つ（前の打ち直しの {again.NAME}= が既に付いていれば、付け足さずにその値を置き換える）"
)
MAJOR_AGAIN_RUN = "。" + _TYPE_AGAIN
# 送り先が止まる前と同じかは起動のときの表示で決まらないので、表示によらず貼る前に利用者が決める（#5282。確かめ方の詳細は #5670）
MAJOR_AGAIN_PASTE = (
    "。ndf-next のブロックの中身は、まだ貼らない。"
    "起動のときの ndf-relay の表示の有無によらず、送り先は止まる前と違うことがある。"
    "起動した claude が実際に使うアカウントと API の接続先の両方を確かめ、そこへ引継ぎの本文を送ってよいと決めた場合だけ、入力欄へ貼る"
)
# `new` の値で起動したラッパーが、最初の子を起動する前に端末へ出す 1 行。止まった側が修正前のバージョンで古い案内を出していても、
# 貼る前に新しい案内を読めるようにする（#5282）
NEW_PASTE_LINE = f"ndf-relay: {again.NAME}=new で新しい会話を開く" + MAJOR_AGAIN_PASTE
# 同じ会話を開く値（`first`・`first:`・`resume`）で実行し直した中継が、最初の子へ最初の入力として送る続きの 1 文（#6203）。元の最初の入力は
# 外すので、送らなければ開き直した会話は 1 回も応答せず、Stop も起床の hook も動かない。引継ぎ文書の場所は HANDOVER_PROMPT と同じ
CONTINUE_PROMPT = (
    "中継を実行し直して、この会話を開き直した。前の中継が動かしていたバックグラウンドの監視（ndf supervisor --wait・ndf ci watch・Monitor）は"
    "終わっている。この会話の引継ぎ文書（メインディレクトリの "
    f"{identity.FIXED_WORDS['ndf_settings_dir']}/handoff の下）があれば、その「次に実行するコマンド」（ndf-next の中身）を読み、"
    "会話の記録で中断したところを確かめてから続ける。計画の窓口の会話なら、ndf supervisor --status で今の状態を読み、"
    "処理していない変化を利用者へ報告してから続ける"
)
# 再起動ループの検出に当たり、子が動いている間に一度だけ端末へ出す 1 行（#3864 の決定 13）
# `again` は端末のラッパーなら AGAIN_RUN、名前つきのラッパー（NDF_RELAY_SPAWNED）なら AGAIN_SPIN_NAMED と MAJOR_AGAIN_NAMED
# （起動引数の中身は出さない。#5250）
SPIN_LINE = (
    "ndf-relay: 起動から {seconds:g} 秒未満で次のセグメントへ移ったセグメントが {count} つ続いた（再起動ループ）。"
    "次のセグメントを起動しない。原因を直す{again}"
)
AGAIN_SPIN_NAMED = (
    "。子はまだ動いていて、ラッパーは中継を続ける。状態を stalled にした。"
    "名前で止めるコマンド（ndf relay stop・restart）で打ち切らない。子は入力を待ったまま終わらないことがあるので、"
    "tmux のセッション {name} の画面で /exit してこのラッパーを終わらせる。続けるのは、このラッパーが終わったのを確かめてからにする"
)
AGAIN_RUN = (
    "。/exit した後の続け方は、ラッパーの動きで分かれる。ラッパーが止まって続け方を出したら、それに従う。"
    "ラッパーが claude を起動し直したら、その画面で続ける。何も出さずにシェルへ戻ったら、ラッパーはふだんどおり終わっていて、"
    "会話は claude の記録に残っている。続けるときは、" + _TYPE_AGAIN
)
# 大きな版上げで止まった時点（`_before_start` の `at`）: 最初の子の前・次の会話への切り替え・同じ会話の起動し直し・引継ぎを頼む手
AT_START, AT_SWITCH, AT_SAME, AT_HANDOVER = "start", "switch", "same", "handover"


class AgainSteps:
    """打ち直しの案内の組み立てと、大きな版上げで止まる手。設定・画面の 1 行・今のセグメントは `Wrapper` が持つ。"""

    s: Any
    _say: Callable[[str], None]
    _current: Callable[[], Section]

    def _spin_again(self, sec: Section, hand: Optional[str]) -> str:
        """再起動ループで止まった端末のラッパーの打ち直しの文（名前つきのラッパーは空）。文は止まった手 `hand` で選ぶ（#5250）。"""
        return self._again("", self._resume_hint(sec, new_conversation=hand == "switch"))

    def _spin_line(self) -> str:
        """再起動ループで子が動いている間の 1 行。止まる場合の再開先は名指さない（#5250）。"""
        terminal = AGAIN_RUN.format(again=self._resume_value(self._current()))
        again_ = self._again(AGAIN_SPIN_NAMED + MAJOR_AGAIN_NAMED, terminal)
        return SPIN_LINE.format(seconds=self.s.spin.seconds, count=self.s.spin.count, again=again_)

    def _again(self, named: str, terminal: str) -> str:
        """名前つきのラッパー（`NDF_RELAY_SPAWNED`）なら名前を入れた `named`、端末のラッパーなら `terminal`。"""
        return named.format(name=self.s.name) if self.s.environ.get("NDF_RELAY_SPAWNED") else terminal

    def _resume_value(self, sec: Section, handover: Optional[str] = None) -> str:
        """`sec` の会話を開く打ち直しの値（2 つ目からと、元の最初の会話でない会話は `resume:<ID>`。利用者の会話の指定は `first`）。"""
        if sec.number >= 2 or self.s.again in ("new", "resume"):
            return again.format("resume", sec.session_id, handover)
        if self.s.again == "first:" or not self.s.first_session:
            return again.format("first:", sec.session_id, handover)
        return again.format("first", None, handover)

    def _start_value(self) -> str:
        """最初の子の前に止まったときの打ち直しの値。打ち直しで起動したラッパーは、受け取った値（再開先と保留中の引継ぎ）を
        そのまま出し直す（`start` に戻すと、再開する会話を開かず元の会話の指定か最初の入力で起動し直す。PR 5266 の r1-1）。"""
        kind, handover = self.s.again, self.s.handover
        if kind in ("resume", "first:") and self.s.first_session:
            return again.format(kind, self.s.first_session, handover)
        if kind == "first":
            return again.format("first", None, handover)
        return again.format("new" if kind == "new" else "start")

    def _resume_hint(self, sec: Section, new_conversation: bool, handover: bool = False) -> str:
        """端末の打ち直しの文。`handover` で止まったセグメントが登録の名前のアカウントなら値に `+handover:<名前>` を付ける。"""
        if new_conversation:
            return MAJOR_AGAIN_RUN.format(again=again.format("new")) + MAJOR_AGAIN_PASTE
        name = sec.account if handover and sec.account and accounts.NAME_RE.fullmatch(sec.account) else None
        return MAJOR_AGAIN_RUN.format(again=self._resume_value(sec, name))

    def _stop_if_major_changed(self, target: plugin_update.Target, at: str) -> Optional[Ended]:
        """起動先のメジャーバージョンが自身と違えば止め、同じなら None を返す（I7）。"""
        return self._stop_for_major(target, at) if plugin_update.major_changed(self.s.version, target) else None

    def _stop_for_major(self, target: plugin_update.Target, at: str) -> Ended:
        """案内の 1 行を出し、次の子を起動せずに止まる（I7）。設定ディレクトリへは書かない（#5214）。

        1 行の後半は、ラッパーの種類と止まった時点 `at` で出し分ける（#5250）。起動の引数・パスは入れない。
        """
        launched, root = target.version, target.root
        if launched is None or root is None:
            raise ValueError("起動先が分からないまま止めない（I8）")
        if at == AT_START:
            # `new` の打ち直しは、起動した後に ndf-next のブロックを貼る手順も出し直す
            terminal = MAJOR_AGAIN_RUN.format(again=self._start_value()) + (MAJOR_AGAIN_PASTE if self.s.again == "new" else "")
        else:
            terminal = self._resume_hint(self._current(), new_conversation=at == AT_SWITCH, handover=at == AT_HANDOVER)
        line = MAJOR_CHANGED_LINE.format(own=self.s.version, launched=launched, again=self._again(MAJOR_AGAIN_NAMED, terminal))
        self._say(line)
        return Ended("precondition", line)
