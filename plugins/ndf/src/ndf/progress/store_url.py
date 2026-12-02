"""ステートマシンの DB の URL を読む（SQLite の実ファイルへの解決・マシンの計画の索引に書く接続先。#4044）。

呼び手は `ndf.progress.store` で、名前は store から引く（`ndf.progress.store.sqlite_path` など）。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

import sqlalchemy as sa

from ndf.core import durable


class UnsupportedUrl(durable.StoreStopped):
    """ステートマシンの DB の URL の形を受けない（SQLite の URL のクエリ・メモリの DB）。何も開いていない。"""

    kind = "invalid"


def sqlite_path(url: str) -> Optional[Path]:
    """SQLite の URL なら `os.path.realpath` で解いた実ファイルのパス、PostgreSQL の URL なら None。

    URL は SQLAlchemy の解析で読み、接続・検査・ロック・戻しが同じ実ファイルを指すようにする。接続は実ファイルの
    パスだけで開くため、SQLite の URL のクエリ（`?timeout=30` など）・メモリの DB・ファイルの無い URL は、何かを開く前に
    `UnsupportedUrl` で断る。
    """
    try:
        parsed = sa.engine.make_url(url)
    except sa.exc.ArgumentError as exc:
        # 本文は URL を含みうるので出さない
        raise UnsupportedUrl("ステートマシンの DB の URL を読めない") from exc
    if parsed.get_backend_name() != "sqlite":
        return None
    shown = parsed.render_as_string(hide_password=True)
    if parsed.query:
        raise UnsupportedUrl(f"ステートマシンの DB の SQLite の URL にクエリは書けない（ファイルのパスだけを書く）: {shown}")
    if not parsed.database or parsed.database == ":memory:":
        raise UnsupportedUrl(f"ステートマシンの DB の SQLite の URL にファイルのパスが無い: {shown}")
    return Path(os.path.realpath(parsed.database))


# URL に無ければ libpq が環境変数から補う PostgreSQL の接続先の項目（URL の項目・クエリのキー・環境変数・決まらなければ開かないか）
PG_PINNED = (
    ("host", "host", "PGHOST", True),
    ("port", "port", "PGPORT", False),
    ("username", "user", "PGUSER", False),
    ("database", "dbname", "PGDATABASE", True),
)


# 索引に書いてよい PostgreSQL の URL のクエリのキー（接続先を決めるものだけ）
PG_QUERY_KEYS = frozenset(key for _, key, _, _ in PG_PINNED)


def _pg_pinned(parsed: sa.engine.URL, environ: Mapping[str, str]) -> Optional[sa.engine.URL]:
    """URL にもクエリにも無い接続先の項目を、libpq と同じく `environ` の `PGHOST` などで補った URL（#4044）。

    接続を開くプロセスごとに環境変数は違いうるので、索引には補った値を書く。ホストか DB 名が決まらなければ None。"""
    filled: dict[str, Any] = {}
    for part, key, env, required in PG_PINNED:
        if getattr(parsed, part) not in (None, "") or key in parsed.query:
            continue
        given = environ.get(env)
        if given and (part != "port" or given.isdigit()):
            filled[part] = int(given) if part == "port" else given
        elif required:
            return None
    return parsed.set(**filled)


def index_url(url: str, environ: Mapping[str, str] = os.environ) -> dict[str, Any]:
    """マシンの計画の索引に書く接続先 `{"url", "exact"}` を、認証情報を除いて作る（#4044）。

    SQLite は実ファイルの絶対パスの URL で、`exact` は真。PostgreSQL は URL に無いホスト・ポート・ユーザー・DB 名を `environ` の
    `PGHOST` などで補い（`_pg_pinned`。決まらなければ補わずに書き、`indexed_url` が開かない）、パスワードと、接続先を決める
    キー（`PG_QUERY_KEYS`）でないクエリを除く。自由形式のクエリ（`options` など）は認証情報を持ちうるので書かない（PR 5080 の
    r3-1）。残りのクエリはキーの順に並べて組み直す。除いたものが無ければ `exact` は真。
    読めない URL は `UnsupportedUrl`。
    """
    path = sqlite_path(url)  # 読めない URL は make_url より先にここで断る（本文に URL を出さない）
    if path is not None:
        return {"url": f"{durable.SQLITE_PREFIX}{path}", "exact": True}
    parsed = sa.engine.make_url(url)
    pinned = _pg_pinned(parsed, environ) or parsed
    query = {k: pinned.query[k] for k in sorted(pinned.query) if k in PG_QUERY_KEYS}
    # URL.set(password=None) はパスワードを除かないので、URL.create で組み直す
    rebuilt = sa.engine.URL.create(pinned.drivername, pinned.username, None, pinned.host, pinned.port, pinned.database, query)
    exact = pinned.password is None and len(query) == len(pinned.query)
    return {"url": rebuilt.render_as_string(hide_password=False), "exact": exact}


def indexed_url(db: Mapping[str, Any], environ: Mapping[str, str]) -> Optional[str]:
    """索引の接続先 `db` から、開いてよい URL を解く。解けなければ None（#4044）。

    相対パスの SQLite は、呼んだ側の作業ディレクトリで解けてしまうので開かない。ホストか DB 名の無い PostgreSQL は、計画を
    起動した側で決まらなかった接続先なので開かない。`exact` が偽なら、`environ` の `NDF_PROGRESS_DB` を同じように補って除いた
    値が同じ接続先を指すときだけ、補った値（認証情報を含む）を返す。
    """
    url = db.get("url")
    if not isinstance(url, str):
        return None
    if sqlite_path(url) is not None:
        # sqlite_path が通れば、SQLite の URL はファイルのパスを持つ
        if not os.path.isabs(str(sa.engine.make_url(url).database)):
            return None
    elif _pg_pinned(sa.engine.make_url(url), {}) is None:
        return None
    if db.get("exact") is True:
        return url
    given = environ.get("NDF_PROGRESS_DB")
    if not given or index_url(given, environ)["url"] != url:
        return None
    pinned = _pg_pinned(sa.engine.make_url(given), environ)
    return None if pinned is None else pinned.render_as_string(hide_password=False)
