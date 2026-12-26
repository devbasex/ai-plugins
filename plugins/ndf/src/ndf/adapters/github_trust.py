"""書き手の信用の区分と権限の照会の失敗（#3364・#4580）。`ndf.adapters.github` が読み、呼び手へ再公開する。"""

from __future__ import annotations

from ndf.adapters.github_limits import GitHubError

# 書き手の区分の、REST の項目の名前
ASSOCIATION_FIELD = "author_association"
# 信用の区分（#3364）。OWNER はリポジトリのオーナーでそのまま信用する。MEMBER・COLLABORATOR は所属を表すだけで
# write を保証しない（read・triage もある）ため、対象リポジトリでの権限を読んで write 以上のときだけ信用する。
# ほかの値（CONTRIBUTOR・FIRST_TIME_CONTRIBUTOR・FIRST_TIMER・MANNEQUIN・NONE と知らない値）の本文は信用しない入力
OWNER_ASSOCIATION = "OWNER"
PERMISSION_CHECKED_ASSOCIATIONS = frozenset({"MEMBER", "COLLABORATOR"})
# `permission` の値のうち、リポジトリの admin と、REST の `owner.type` のうち組織（#6134）
ADMIN, ORGANIZATION = "admin", "Organization"
# 権限の読み取り（REST の collaborators/{login}/permission の `permission`）で write 以上を表す値。maintain は write に写る
WRITE_PERMISSIONS = frozenset({ADMIN, "write"})
# 照会できない状態（#4580）。上限でない 403 と 404 は、権限や利用者が無いのか見えないだけかを区別できない
UNREADABLE_STATUSES = (403, 404)


def unreadable(exc: GitHubError) -> bool:
    """照会できない失敗（上限でない `UNREADABLE_STATUSES`）か。上限と他の失敗は偽で、呼び手はそのまま投げる。"""
    return exc.quota is None and exc.status in UNREADABLE_STATUSES


class PermissionUnknown(GitHubError):
    """書き手の権限を照会できない（レート制限によるものでない `UNREADABLE_STATUSES`。#4580）。`login` は照会できなかった書き手。"""

    def __init__(self, login: str, status: int = 0) -> None:
        shown = status or "・".join(str(s) for s in UNREADABLE_STATUSES)
        super().__init__(f"{login} の対象のリポジトリでの権限を照会できない（{shown}）。権限が無いとは扱わずに止める", status)
        self.login = login
