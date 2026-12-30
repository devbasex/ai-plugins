"""`ndf settings move-sub-repository`: サブリポジトリの clone の個人設定 `queue.sub_repository` を、メインリポジトリの共有の設定
`queue.sub_patrols` へ移す（#7305）。

移す元は、今の定義に無い前のキーである（#7320）。`OLD` で、個人設定のファイルから直接読んで消す。読むのはこのコマンドだけである。
前の動きを保つため、棚卸しと文書の巡回だけを選んだ形で書く。メインに同じサブリポジトリの設定がもうあれば、その値を残す。メインへ書いてから
個人設定を消すので、途中で止まっても、もう一度実行すれば続きから移る。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git
from ndf.contracts import internal, result
from ndf.core import places
from ndf.core import settings as core
from ndf.core.sub_repository import KEPT_PATROLS, PATROLS_KEY
from ndf.domains.settings import scopes, write

NAME = "move-sub-repository"
KEY = "queue.sub_repository"
# 前のキーの位置。設定の定義（`core.definitions`）には無い
OLD = core.Definition(KEY, core.SHARED_FILE, tuple(KEY.split(".")), False, {"type": "boolean"}, core.Rules(scopes=(core.LOCAL,)))
# 書けないか、場所や設定を読めない理由になる例外（`OSError` は排他の時間切れを含む）
FAILURES = (write.Refused, core.SettingsError, internal.InternalError, git.GitError, places.PlaceError, OSError)


def _opened_main(main: Path) -> core.Settings:
    """メインリポジトリの設定。計画（`ndf supervisor`）が読むのと同じメインディレクトリのファイルを、worktree を渡されても使う。"""
    opened = scopes.opened_at(main)
    if opened.main is None:
        raise write.Refused("invalid", f"メインリポジトリが git のリポジトリでない: {main}")
    return core.Settings(opened.main, opened.main, opened.env)


def _add_to_main(opened: core.Settings, name: str, by: Optional[str]) -> Optional[write.Change]:
    """メインの `queue.sub_patrols` に、サブリポジトリ `name` を足す。もうあれば（大文字と小文字は区別しない）何も書かず None。"""
    got = opened.resolve(PATROLS_KEY)
    listed = {} if got.value is None else got.value
    if name.lower() in map(str.lower, listed):
        return None
    # 読んだ後にほかの書き手がファイルを変えていれば、その値を消さないよう断る
    file = f"{core.SETTINGS_DIR}/{core.definition(PATROLS_KEY).file}"
    revision = opened.revisions[core.REPO][file] if core.REPO in opened.revisions and file in opened.revisions[core.REPO] else None
    patrols = {**listed, name: {kind: {} for kind in KEPT_PATROLS}}
    return write.change_key(opened, PATROLS_KEY, core.REPO, patrols, write.Terms(revision, by))


def move_setting(root: Path, main: Path, by: Optional[str] = None) -> dict[str, Any]:
    """`root` のサブリポジトリの個人設定を、`main` のメインリポジトリの共有の設定へ移す。"""
    try:
        target = _opened_main(main)
        source = scopes.opened_at(root)
        if source.main is None:
            raise write.Refused("invalid", f"サブリポジトリが git のリポジトリでない: {root}")
        if source.main == target.main:
            raise write.Refused("invalid", f"--main と --root が同じリポジトリを指している: {target.main}")
        if not any(w.scope == core.LOCAL and w.value is True for w in source.written(OLD)):
            return result.result(scopes.TOOL, result.OK, f"{KEY} が真でないので、移すものは無い", metrics=scopes.stamp())
        name = git.Git(source.main).remote_repo()
        added = _add_to_main(target, name, by)
    except FAILURES as exc:
        return write.refused_result(exc)
    items = [] if added is None else [write.change_item(PATROLS_KEY, added)]
    done = f"メインの {PATROLS_KEY} に {name} を" + ("書いた" if added is not None else "書かず、もうある値を残した")
    try:
        place = write.write_target(source, OLD, core.LOCAL)
        items.append(write.change_item(KEY, write.commit_change(source, OLD, place, write.UNSET, write.Terms(by=by))))
    except FAILURES as exc:
        return result.stopped(
            scopes.TOOL, "invalid", f"{done}が、個人設定の {KEY} を消せない: {exc}。直して、もう一度実行する", items=items
        )
    return result.result(scopes.TOOL, result.OK, f"{done}。個人設定の {KEY} を消した", items, scopes.stamp())
