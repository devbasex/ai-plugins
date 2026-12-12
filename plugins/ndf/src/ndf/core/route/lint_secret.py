"""`ndf route lint` の合格の記録の識別子（HMAC）のキー（#5007）と、suite の出力から伏せる追加の環境変数の値（#5304）。

記録へ書く suite の名前とコマンドは認証情報を含みうるので、キーの無いハッシュではなく HMAC を書く。キーは `--log-dir` の、
この利用者だけが読み書きできるファイル（`HMAC_KEY_FILE`）にだけ置く。
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Optional

from ndf.adapters.run_log import SECRET_MIN
from ndf.contracts.provider_flag import provider_on
from ndf.core.route import lint_pending
from ndf.safe_read import open_regular_stat
from ndf.testing import slots

# 合格の記録の識別子（HMAC）のキーのファイルと、キーのバイト数
HMAC_KEY_FILE = ".ndf-lint-key"
HMAC_KEY_BYTES = 32
ALNUM = re.compile("[A-Za-z0-9]")
# 短い値の始まりとみなす所: 英数字の後ろでない所と、JSON のエスケープ・端末の色の指定（`ESC[31m`）の直後
WORD_START = (
    r"(?:(?<![A-Za-z0-9])|(?<=\\[nrtbf])|(?<=\\u[0-9A-Fa-f]{4})"
    r"|(?<=\[[0-9]m)|(?<=\[[0-9]{2}m)|(?<=\[[0-9];[0-9]{2}m))"
)


def _char_pattern(char: str) -> str:
    """1 字の原文と、JSON でエスケープした表現（入れ子の JSON で重なったバックスラッシュを含む）に当たる正規表現。"""
    if char.isascii() and char.isalnum():
        return char
    escaped = json.dumps(char)[1:-1]  # `\\n` のような 2 字、`\\u` の並び（BMP の外は 2 つ）、エスケープしない字のどれか
    code = escaped if escaped.startswith("\\u") else f"\\u{ord(char):04x}"
    forms = [rf"\\*{re.escape(char)}", "(?i:" + code.replace("\\", r"\\+") + ")"]
    if len(escaped) == 2 and escaped[1].isalpha():
        forms.append(rf"\\+{escaped[1]}")
    return f"(?:{'|'.join(forms)})"


def _value_pattern(value: str) -> re.Pattern[str]:
    """`value` の出現を群 1 で返す正規表現。先読みで当てるので、重なる出現もすべて見つかる。

    `SECRET_MIN` より短い値は、長い英数字の一部（`E1234` の `1234` など）を除き、区切られた所だけに当てる。
    """
    body = ""
    for part in re.split(r"(\\+)", value):  # 続くバックスラッシュは 1 つの繰り返しにまとめ、検索の後戻りを増やさない
        if part.startswith("\\"):
            body += rf"(?:\\{{{len(part)},}}|(?i:(?:\\+u005c){{{len(part)}}}))"
        else:
            body += "".join(_char_pattern(c) for c in part)
    short = len(value) < SECRET_MIN
    head = WORD_START if short and ALNUM.match(value[0]) else ""
    tail = f"(?!{ALNUM.pattern})" if short and ALNUM.match(value[-1]) else ""
    return re.compile(f"{head}(?=({body}){tail})")


def added_patterns(env: Optional[Mapping[str, str]]) -> list[re.Pattern[str]]:
    """suite へ渡す環境 `env` のうち、既定の一覧に無い変数（`test.env_allow` が足したもの）の値を、suite の出力から探す正規表現。

    足す変数の名前はプロジェクトが決めるので、名前からは秘密か分からない。値だけが出力に出ても残らないよう、短い値も含めて伏せる。
    除くのは、`1`・`true` のような真偽の値（`provider_on` が読める値）だけである。秘密になりえず、伏せると診断の行番号や真偽値が
    消える。複数行の値は 1 行だけが出ても伏せる。英数字の無い行（JSON の括弧だけの行など）は秘密を含まず、診断の記号まで消すので、
    単独では探さない。
    """
    if env is None:
        return []
    usual = slots.allowed_env(env)
    values = {value for name, value in env.items() if name not in usual and value.strip()}
    lines = {line.strip() for value in values for line in value.splitlines() if any(c.isalnum() for c in line)}
    return [_value_pattern(v) for v in sorted(values | lines) if provider_on(v) is None]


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
