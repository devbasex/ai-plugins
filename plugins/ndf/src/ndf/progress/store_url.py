"""ステートマシンの DB の URL を読む（SQLite の実ファイルへの解決・マシンの計画の索引に書く接続先。#4044）。

呼び手は `ndf.progress.store` で、名前は store から引く（`ndf.progress.store.sqlite_path` など）。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

import sqlalchemy as sa

from ndf.core import durable, durable_locks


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

# URL にも環境変数にもポートが無いときに libpq が使うポート。読む側の PGPORT で変わらないよう索引に書く（PR 5080 の r4-3）
PG_DEFAULT_PORT = "5432"

# サーバーの検証と接続先の選び方を決める、秘密でないクエリのキーと、URL に無ければ libpq が補う環境変数（PR 5080 の r4-2）。
# 索引に書き、読む側の接続も同じ値で開く。値は libpq の接続パラメータの一覧
# （https://www.postgresql.org/docs/current/libpq-connect.html#LIBPQ-PARAMKEYWORDS）による
PG_VERIFY = (
    ("hostaddr", "PGHOSTADDR"),
    ("service", "PGSERVICE"),
    ("sslmode", "PGSSLMODE"),
    ("requiressl", "PGREQUIRESSL"),
    ("sslnegotiation", "PGSSLNEGOTIATION"),
    ("sslrootcert", "PGSSLROOTCERT"),
    ("sslcrl", "PGSSLCRL"),
    ("sslcrldir", "PGSSLCRLDIR"),
    ("sslsni", "PGSSLSNI"),
    ("requirepeer", "PGREQUIREPEER"),
    ("require_auth", "PGREQUIREAUTH"),
    ("channel_binding", "PGCHANNELBINDING"),
    ("gssencmode", "PGGSSENCMODE"),
    ("krbsrvname", "PGKRBSRVNAME"),
    ("gsslib", "PGGSSLIB"),
    ("ssl_min_protocol_version", "PGSSLMINPROTOCOLVERSION"),
    ("ssl_max_protocol_version", "PGSSLMAXPROTOCOLVERSION"),
    ("target_session_attrs", "PGTARGETSESSIONATTRS"),
    ("load_balance_hosts", "PGLOADBALANCEHOSTS"),
)

# 索引に書いてよい PostgreSQL の URL のクエリのキー（接続先とサーバーの検証を決めるもの）
PG_QUERY_KEYS = frozenset(key for _, key, _, _ in PG_PINNED) | frozenset(key for key, _ in PG_VERIFY)

# 索引から除いても、接続先とサーバーの検証が変わらないクエリのキー（秘密・クライアント側の設定・接続の調整）。
# これと PG_QUERY_KEYS のどちらにも無いキーを持つ `NDF_PROGRESS_DB` は、検証を弱めないと確かめられないので開かない
# `options` は `search_path` などで読む先を変えうるので数えない（PR 5080 の r5-1）
PG_SAFE_DROP = frozenset(durable_locks.pg_connect_args("")) - {"options"} | frozenset(
    {
        "password",
        "passfile",
        "sslpassword",
        "sslcert",
        "sslkey",
        "sslcertmode",
        "sslkeylogfile",
        "sslcompression",
        "scram_client_key",
        "scram_server_key",
        "gssdelegation",
        "fallback_application_name",
        "client_encoding",
        "connect_timeout",
        "tcp_user_timeout",
        "replication",
    }
)


def _multihost(host: Optional[str], query_host: Any) -> bool:
    """ホストが複数か。SQLAlchemy はホストが複数なら `port` を必ず明示して渡すので、libpq は `PGPORT` を読まない。"""
    if isinstance(query_host, tuple):
        return True
    given = query_host if query_host else host
    return given is not None and "," in str(given)


def _pg_pinned(parsed: sa.engine.URL, environ: Mapping[str, str]) -> Optional[sa.engine.URL]:
    """URL に無い接続先とサーバーの検証の項目を、libpq と同じく `environ` の `PGHOST` などで補った URL（#4044）。

    接続を開くプロセスごとに環境変数は違いうるので、索引には補った値を書く。補った値は URL の項目でなくクエリ（`host` など）に
    入れる。ソケットのディレクトリ（`PGHOST=/run/postgresql`）を URL のホスト欄に入れると、読み直したときに DB 名へずれるため
    （PR 5080 の r4-4）。ホストが 1 つでポートがどこにも無ければ、libpq の既定の `5432` を書く（r4-3）。ホストか DB 名が決まらなければ None。"""
    query = dict(parsed.query)
    for part, key, env, required in PG_PINNED:
        if getattr(parsed, part) not in (None, "") or key in query:
            continue
        given = environ.get(env)
        if given:
            query[key] = given
        elif part == "port":
            if not _multihost(parsed.host, query.get("host")):
                query[key] = PG_DEFAULT_PORT
        elif required:
            return None
    for key, env in PG_VERIFY:
        if key not in query and environ.get(env):
            query[key] = environ[env]
    return parsed.set(query=query)


def _pg_index(pinned: sa.engine.URL) -> tuple[str, bool, bool]:
    """補った URL から、索引に書く URL・除いたものが無いか（`exact`）・除いたキーがどれも `PG_SAFE_DROP` にあるか、を作る。"""
    query = {k: pinned.query[k] for k in sorted(pinned.query) if k in PG_QUERY_KEYS}
    dropped = set(pinned.query) - set(query)
    # URL.set(password=None) はパスワードを除かないので、URL.create で組み直す
    rebuilt = sa.engine.URL.create(pinned.drivername, pinned.username, None, pinned.host, pinned.port, pinned.database, query)
    return rebuilt.render_as_string(hide_password=False), pinned.password is None and not dropped, dropped <= PG_SAFE_DROP


def index_url(url: str, environ: Mapping[str, str] = os.environ) -> dict[str, Any]:
    """マシンの計画の索引に書く接続先 `{"url", "exact"}` を、認証情報を除いて作る（#4044）。

    `environ` は索引を書くプロセス（起動の許可）の環境で、URL に無い値を補うのに使う。SQLite は実ファイルの絶対パスの URL で、
    `exact` は真。PostgreSQL は `_pg_pinned` で補い（決まらなければ補わずに書き、`indexed_url` が開かない）、パスワードと
    `PG_QUERY_KEYS` に無いクエリを除く。自由形式のクエリ（`options` など）は認証情報を持ちうるので書かない（PR 5080 の r3-1）。
    サーバーの検証のキー（`sslmode` など）は秘密でないので残す（r4-2）。残りのクエリはキーの順に並べて組み直す。
    除いたものが無ければ `exact` は真。読めない URL は `UnsupportedUrl`。

    URL の `options` か `environ` の `PGOPTIONS` があれば、`search_path` などで計画が読む先のスキーマが変わりうる。索引を読む側の
    接続（`bounded_engine`）は `options` をタイムアウトで上書きするので同じスキーマを読めない。`schema_pinned: false` を書き、
    `indexed_url` に開かせない（PR 5137 の r5-4）。
    """
    path = sqlite_path(url)  # 読めない URL は make_url より先にここで断る（本文に URL を出さない）
    if path is not None:
        return {"url": f"{durable.SQLITE_PREFIX}{path}", "exact": True}
    parsed = sa.engine.make_url(url)
    text, exact, _ = _pg_index(_pg_pinned(parsed, environ) or parsed)
    if "options" in parsed.query or environ.get("PGOPTIONS"):
        return {"url": text, "exact": False, "schema_pinned": False}
    return {"url": text, "exact": exact}


def indexed_url(db: Mapping[str, Any], environ: Mapping[str, str]) -> Optional[str]:
    """索引の接続先 `db` から、開いてよい URL を解く。解けなければ None（#4044）。

    `environ` は索引を読むプロセス（頼む側）の環境である。相対パスの SQLite は、呼んだ側の作業ディレクトリで解けてしまうので
    開かない。ホストか DB 名の無い PostgreSQL は、計画を起動した側で決まらなかった接続先なので開かない。`exact` が真なら
    `db["url"]` をそのまま返す。ただし PostgreSQL で、URL に無い項目（`PGHOSTADDR`・`PGSSLMODE` など）を `environ` が補うなら、
    libpq が索引と違う接続先・検証で開くので None。URL のクエリに `service` があるか、`environ` に `PGSERVICE`・`PGSERVICEFILE`
    がある PostgreSQL は、libpq が読む側のサービスファイルから補う値を確かめられないので、`exact` の真偽によらず None。偽なら、`environ` の `NDF_PROGRESS_DB` を `environ` で補い、除いた値が `db["url"]` と同じで、
    除いたキーがどれも `PG_SAFE_DROP` にある（サーバーの検証を弱めない）ときだけ、補った値（認証情報を含む）を返す。
    """
    url = db.get("url")
    # 書いた側の `options`・`PGOPTIONS` が読む先のスキーマを変えうる接続先は、同じスキーマを読めないので開かない（PR 5137 の r5-4）
    if not isinstance(url, str) or db.get("schema_pinned") is False:
        return None
    sqlite = sqlite_path(url) is not None  # 読めない URL は make_url より先にここで断る
    parsed = sa.engine.make_url(url)
    pinned_alone = None if sqlite else _pg_pinned(parsed, {})
    if sqlite:
        # sqlite_path が通れば、SQLite の URL はファイルのパスを持つ
        if not os.path.isabs(str(parsed.database)):
            return None
    elif pinned_alone is None:
        return None
    elif "service" in parsed.query or environ.get("PGSERVICE") or environ.get("PGSERVICEFILE"):
        # サービスファイルは読む側の定義が書いた側と同じかを確かめられないので開かない（PR 5137 の r5-3）
        return None
    if db.get("exact") is True:
        # URL に無い項目を読む側の環境変数が補うなら、索引を書いた側と違う接続先・検証で開きうるので開かない（PR 5137 の r2-1）
        if not sqlite and _pg_pinned(parsed, environ) != pinned_alone:
            return None
        return url
    given = environ.get("NDF_PROGRESS_DB")
    if not given or sqlite_path(given) is not None:
        return None
    pinned = _pg_pinned(sa.engine.make_url(given), environ)
    if pinned is None:
        return None
    text, _, safe = _pg_index(pinned)
    return pinned.render_as_string(hide_password=False) if safe and text == url else None
