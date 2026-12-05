"""ラッパーのプラグインの更新と起動先の確かめの記録（#3812 #3909。`wrapper.py` から行数の上限のため分けた）。

`Wrapper` の基底クラス `UpdateSteps` が持つ。更新の手（`Settings.update`）か確認の手（`Settings.confirm`）を呼び、
`plugin_update` の行を書いて、知っていた起動先のバージョンを進める。外で上がったかの判定（`_outside`）もここにある。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional

from ndf.domains.relay import plugin_update

NO_UPDATE_REASON = "同じ会話を続ける手では更新しない"


def _command_succeeded(got: plugin_update.Updated) -> bool:
    """更新のコマンドが成功した行か（`plugin_update.COMMAND_SUCCEEDED`）。確認の成否は問わない。"""
    return got.result in plugin_update.COMMAND_SUCCEEDED


class UpdateSteps:
    """更新・確認の手と記録。設定・時計・記録の手は `Wrapper` が持つ。"""

    s: Any
    clock: Callable[[], float]
    known_version: Optional[str]
    _log: Callable[[Mapping[str, Any]], None]

    def _update_plugin(self) -> Optional[plugin_update.Updated]:
        """更新の手を呼んで記録し、結果を返す。手が無ければ None。"""
        if self.s.update is None:
            return None
        began = self.clock()
        got = self.s.update()
        self._log_update(got, began)
        return got

    def _confirm_plugin(self) -> Optional[plugin_update.Updated]:
        """確認の手で起動先を確かめて記録し、更新しなかった結果として返す。手が無ければ None。"""
        if self.s.confirm is None:
            return None
        began = self.clock()
        got = plugin_update.Updated("skipped", None, None, NO_UPDATE_REASON, self.s.confirm())
        self._log_update(got, began)
        return got

    def _log_update(self, got: plugin_update.Updated, began: float) -> None:
        """`plugin_update` の行を書き、知っていたバージョンを起動先へ進める（#3909）。

        確認が失敗して起動先が null でも、更新のコマンドが成功した行（`plugin_update.COMMAND_SUCCEEDED`）なら `to` へ進める
        （自分で入れたバージョンを次の行で外の更新と取り違えない）。どちらも無ければ進めない。
        """
        launched = got.target.version
        self._log(
            {
                "kind": "plugin_update",
                "result": got.result,
                "from": got.before,
                "to": got.after,
                "launched": launched,
                "wrapper": self.s.version,
                "outside": self._outside(got),
                "reason": got.reason,
                "seconds": round(self.clock() - began, 1),
            }
        )
        if launched is not None:
            self.known_version = launched
        elif _command_succeeded(got) and got.after is not None:
            self.known_version = got.after

    def _outside(self, got: plugin_update.Updated) -> Optional[bool]:
        """ラッパーの外で上がっていたか。判定できなければ None（#3909）。

        前の比べは、知っていたバージョンとこの行の更新の前（`from`。null なら `launched`）。後の比べは、更新のコマンドが
        成功した行（`plugin_update.COMMAND_SUCCEEDED`）の `to` と確認で読んだ `launched`（コマンドと確認の間に上がった分）。
        どちらかが違えば真。後の比べができない行で `from` と `launched` が違えば、その差を更新の結果から説明できないので None。
        """
        launched = got.target.version
        before = got.before if got.before is not None else launched
        before_compared = self.known_version is not None and before is not None
        moved_before = before_compared and self.known_version != before
        after_compared = _command_succeeded(got) and None not in (got.before, got.after, launched)
        moved_after = after_compared and got.after != launched
        if moved_before or moved_after:
            return True
        unexplained = not after_compared and None not in (got.before, launched) and got.before != launched
        if unexplained:
            return None
        return False if before_compared or after_compared else None
