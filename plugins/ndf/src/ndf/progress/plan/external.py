"""外のオーガナイザーとのファイルのやり取り（エントリポイント file-organizer。#3097・#2439）。

外のオーガナイザー（サービス Factory のランナーなど）の下で動くレーンは、計画のステートマシンの代わりに、環境変数
`NDF_ORGANIZER_DIR` の保存先のファイルでオーガナイザーとやり取りする。保存先・パス・項目は表が持ち、ここは写さない:

- 保存先は `locations` の `organizer`（環境変数の名前）、やり取りするファイルはエントリポイントの表 `entrypoints` の
  `file-organizer` の `files`、各ファイルのパスと項目は `ndf-files` の行が持つ
- レーンが書くのはリリースのリクエスト（`organizer-request`）だけで、外のオーガナイザーの回答（`organizer-answer`）を読む。
  ほかのファイル（ranges・batch・presented・progress・results）はリリースの工程（M2）が読み書きする
- どちらの書き手も一時ファイルへ書いてから名前を付けるので、読み手は書きかけのファイルを読まない。レーンは同じ ID の
  リクエストを上書きしない（`write_request`。#3118）
- 表に無いパスはやり取りしない（`exchange_file` が None を返す）

DB は読まない。保存先は呼び手が渡す（環境変数を読むのは `organizer_dir`）。
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.contracts import facts
from ndf.progress.plan import RELEASE_RESULTS, release_answer_errors

# リクエストの ID（ファイル名になる。区切りや `..` を含めない）
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class ExchangeError(contracts.ContractError):
    """やり取りのファイルの形が表と違う。"""


def organizer_dir(env: Mapping[str, str]) -> Optional[Path]:
    """外のオーガナイザーの保存先。環境変数（`locations` の `organizer` の `env`）が無ければ None（計画のステートマシンで動く）。"""
    found = env.get(facts.value("locations", "organizer", "env"))
    return Path(found) if found else None


def _pattern(path: str) -> re.Pattern[str]:
    """`ndf-files` の path（`<名前>` は実行ごとに決まる 1 階層）を正規表現にする。"""
    parts = re.split(r"(<[^>]+>)", path)
    return re.compile("".join("[^/]+" if p.startswith("<") else re.escape(p) for p in parts))


def exchange_file(rel: str) -> Optional[str]:
    """保存先からの相対パス `rel` が、エントリポイントのやり取りするファイルのどれか（`ndf-files` の id）。無ければ None。"""
    for file_id in facts.value("entrypoints", "file-organizer", "files"):
        if _pattern(facts.value("ndf-files", file_id, "path")).fullmatch(rel):
            return file_id
    return None


def _path(root: Path, file_id: str, ident: str) -> Path:
    if not _ID.fullmatch(ident):
        raise ExchangeError(f"リクエストの ID {ident!r} はファイル名にできない")
    return root / facts.value("ndf-files", file_id, "path").replace("<id>", ident)


def request_body(fields: Mapping[str, Any], ndf_version: str) -> dict[str, Any]:
    """リリースのリクエストの中身。項目は `ndf-files` の `organizer-request` の `fields` だけで、どれも欠かせない。"""
    body = {**fields, "kind": "request", "ndf_version": ndf_version}
    want = facts.value("ndf-files", "organizer-request", "fields")
    missing = [k for k in want if body.get(k) in (None, "")]
    extra = sorted(set(body) - set(want))
    if missing or extra:
        raise ExchangeError(f"リリースのリクエストの項目が表と違う（無い: {missing}・表に無い: {extra}）")
    return {k: body[k] for k in want}


def read_request(path: Path) -> Optional[dict[str, Any]]:
    """既にあるリクエストの中身。読めないか JSON のオブジェクトでなければ None。"""
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない既存のリクエストは別の中身として断る
        return None
    return held if isinstance(held, dict) else None


def matches_request(held: Optional[Mapping[str, Any]], body: Mapping[str, Any]) -> bool:
    """`read_request` で読んだ中身が `body` と同じか。書いた時刻（`at`）は打ち直すたびに変わるので比べない。"""
    return held is not None and {**held, "at": None} == {**body, "at": None}


def same_body(path: Path, body: Mapping[str, Any]) -> bool:
    """既にあるリクエストと中身が同じか（`matches_request`）。"""
    return matches_request(read_request(path), body)


def _stat_identity(got: os.stat_result) -> dict[str, int]:
    return {"ino": got.st_ino, "mtime_ns": got.st_mtime_ns, "ctime_ns": got.st_ctime_ns}


def file_identity(path: Path) -> Optional[dict[str, int]]:
    """ファイルを、後から同じパスへ置かれた別のファイルと見分ける値（inode と、中身・状態の更新時刻）。読めなければ None。

    コピーで置き直すと inode か時刻が変わり、移して戻すと状態の更新時刻が変わる。"""
    try:
        return _stat_identity(path.stat())
    except OSError:  # noqa: NDF401 ファイル: 読めないファイルは見分けられないので、呼び手は自分が作ったと扱わない
        return None


def request_path(root: Path, ident: str) -> Path:
    """リリースのリクエストのファイルの絶対パス。"""
    return _path(root, "organizer-request", ident).absolute()


def write_request(root: Path, body: Mapping[str, Any]) -> tuple[Path, Optional[dict[str, int]]]:
    """リリースのリクエストを `requests/<id>.json` へ書き、（パス, 新しく作ったファイルを見分ける値）を返す。

    一時ファイルへ書いてからハードリンクで名前を付けるので、読み手は書きかけを読まず、既にあるリクエストを置き換えない。
    同じ ID のリクエストは上書きしない（#3118）。既にあれば、中身が同じなら何もせず既存のパスと None を返し、違えば
    `ExchangeError`（送ったと報告しない）。

    見分ける値（`file_identity` の形）は公開先のパスを読み直さず、開いたままの書いたファイルから取る。公開した直後に
    同じパスへ置かれた別のファイルを、作ったと扱わないためである。
    """
    ident = str(body["id"])
    path = request_path(root, ident)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        try:
            handle.write(json.dumps(dict(body), ensure_ascii=False) + "\n")
            handle.flush()
            os.link(tmp, path)
        except FileExistsError as exc:
            if not same_body(path, body):
                raise ExchangeError(
                    f"リクエスト {ident} は別の中身で既に書いてある（同じ ID で上書きしない。新しい ID で送り直す）"
                ) from exc
            return path, None
        finally:
            tmp.unlink(missing_ok=True)
        # 一時ファイルの名前を外すと状態の更新時刻が変わるので、その後に読む
        return path, _stat_identity(os.fstat(handle.fileno()))


def read_answer(root: Path, ident: str) -> Optional[dict[str, Any]]:
    """外のオーガナイザーの回答（`answers/<id>.json`）。まだ無ければ None。形が違えば `ExchangeError`。"""
    path = _path(root, "organizer-answer", ident)
    if not path.is_file():
        return None
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ExchangeError(f"回答 {path.name} を JSON として読めない: {e}") from e
    if not isinstance(body, dict) or body.get("result") not in RELEASE_RESULTS:
        raise ExchangeError(f"回答 {path.name} の result が {' / '.join(RELEASE_RESULTS)} のどれでもない")
    if errs := release_answer_errors(body["result"], body.get("version")):
        raise ExchangeError(
            f"回答 {path.name} の version が product_version の形に合わない（1 行のリリースの識別子で回答のファイルを書き直す）: {'; '.join(errs)}"
        )
    return body
