"""`ndf route lint` の合格の記録の識別子（HMAC）のキー（#5007）と、suite の出力から伏せる追加の環境変数の値（#5304）。

記録へ書く suite の名前とコマンドは認証情報を含みうるので、キーの無いハッシュではなく HMAC を書く。キーは `--log-dir` の、
この利用者だけが読み書きできるファイル（`HMAC_KEY_FILE`）にだけ置く。
"""

from __future__ import annotations

import hmac
import os
import secrets
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.run_log import redact_output
from ndf.adapters.secret_lines import NotHidden
from ndf.core.route import lint_pending
from ndf.safe_read import open_regular_stat
from ndf.testing import slots

# 合格の記録の識別子（HMAC）のキーのファイルと、キーのバイト数
HMAC_KEY_FILE = ".ndf-lint-key"
HMAC_KEY_BYTES = 32


def added_values(env: Optional[Mapping[str, str]]) -> list[str]:
    """suite へ渡す環境 `env` のうち、既定の一覧に無い変数（`test.env_allow` が足したもの）の値。suite の出力から伏せる。

    足す変数の名前はプロジェクトが決めるので、名前からも値からも秘密か分からない。短い値・`true` のような値・記号だけの行も除かない。
    診断の行番号などが一緒に伏せられることはあるが、秘密を残さないことを優先する。複数行の値は 1 行だけが出ても伏せる。空白だけの値と
    行は除く。
    """
    if env is None:
        return []
    usual = slots.allowed_env(env)
    values = {value for name, value in env.items() if name not in usual}
    lines = {line.strip() for value in values for line in value.splitlines()}
    return sorted(v for v in values | lines if v.strip())


def shown_output(found: Any, env: Optional[Mapping[str, str]], expired: Callable[[], bool]) -> str:
    """suite の結果か時間切れの標準出力と標準エラー。認証情報と、子へ足した環境変数の値を伏せる。

    期限までに伏せ終えられなければ、出力の代わりに理由を返す。
    """
    parts = [
        v.decode("utf-8", "replace") if isinstance(v, bytes) else v if isinstance(v, str) else "" for v in (found.stdout, found.stderr)
    ]
    try:
        return redact_output("".join(parts), added_values(env), expired)
    except NotHidden as exc:  # 伏せ終えていない出力は保存せず、理由だけをログに残す
        return f"（出力を保存しない: {exc}）\n"


def stamp_digest(secret: bytes, value: str) -> str:
    """記録へ書く suite の名前・コマンドの代わりの HMAC-SHA256。

    名前とコマンドは認証情報を含みうる。キーの無いハッシュは短い秘密なら総当たりで戻せるので、外へ出ないキー（`stamp_secret`）で作る。
    """
    return hmac.new(secret, value.encode("utf-8"), "sha256").hexdigest()


def _read_secret(path: Path) -> Optional[bytes]:
    """HMAC のキーのファイルの中身。リンクでない通常のファイルで、この回の利用者が持ち、グループとほかの利用者の権限が無く、
    `HMAC_KEY_BYTES` バイトのときだけ返す。ほかは None。"""
    try:
        fd, st = open_regular_stat(path)
    except OSError:  # noqa: NDF401 ファイル: 開けないキーは使わない（合格の記録を使わず suite を打つ）
        return None
    with os.fdopen(fd, "rb") as f:
        data = f.read(HMAC_KEY_BYTES + 1)
    private = st.st_uid == os.geteuid() and st.st_mode & 0o077 == 0
    return data if private and len(data) == HMAC_KEY_BYTES else None


def read_secret(log_dir: Path) -> Optional[bytes]:
    """`log_dir` に既にある HMAC のキー。無いか使えなければ None（`stamp_secret` と違い、キーを作らない）。"""
    path = log_dir / HMAC_KEY_FILE
    return _read_secret(path) if os.path.lexists(path) else None


def stamp_secret(log_dir: Path) -> Optional[bytes]:
    """合格の記録の識別子の HMAC のキー。`log_dir` の `HMAC_KEY_FILE` を読み、無ければこの利用者だけが読み書きできる形で作る。

    使えるキーと確かめられなければ（ほかの利用者も読める・リンク・長さが違う）None で、合格の記録を読みも書きもしない。

    作るときは、NDF 専用の保存先の仮のファイル（`lint_pending.temp_for`、権限 0600）へ書き終えてから、最終名へハードリンクで
    公開する。最終名に書きかけのキーは現れないので、途中で止まっても次の回は作り直せる。リンクは最終名が既にあれば失敗するので、
    並んで動く回が先に公開したキーは置き換えず、それを読む。仮のファイルはこの回が消し、止まって残ったものは次の回の始めに
    `lint_pending.reclaim_stale`（合格の記録と同じ保存先）が消す。
    """
    path = log_dir / HMAC_KEY_FILE
    log_dir.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(path):  # 既にあるキー（前の回か、並んで動く回が作った）を確かめて使う
        return _read_secret(path)
    try:
        pending = lint_pending.temp_for(path)
    except OSError:  # noqa: NDF401 ファイル: 保存先を用意できなければ、合格の記録を使わず suite を打つ
        return None
    try:
        pending.path.write_bytes(secrets.token_bytes(HMAC_KEY_BYTES))
        os.link(pending.path, path)
    except FileExistsError:  # 並んで動く回が先に公開した。そのキーを使う
        return _read_secret(path)
    except OSError:  # noqa: NDF401 ファイル: キーを公開できなければ、合格の記録を使わず suite を打つ
        return None
    finally:
        lint_pending.drop_pending(pending)
    return _read_secret(path)
