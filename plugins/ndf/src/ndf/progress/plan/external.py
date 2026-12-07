"""外のオーガナイザーとのファイルのやり取り（エントリポイント file-organizer。#3097・#2439）。

外のオーガナイザー（サービス Factory のランナーなど）の下で動くレーンは、計画のステートマシンの代わりに、環境変数
`NDF_ORGANIZER_DIR` の保存先のファイルでオーガナイザーとやり取りする。保存先・パス・項目は表が持ち、ここは写さない:

- 保存先は `locations` の `organizer`（環境変数の名前）、やり取りするファイルはエントリポイントの表 `entrypoints` の
  `file-organizer` の `files`、各ファイルのパスと項目は `ndf-files` の行が持つ
- レーンが書くのはリリースのリクエスト（`organizer-request`）・知らせ（`organizer-notice`）・レーンの今の値（`organizer-lane`）で、
  外のオーガナイザーの回答（`organizer-answer`）を読む。
  ほかのファイル（ranges・batch・presented・progress・results）はリリースの工程（M2）が読み書きする
- どちらの書き手も一時ファイルへ書いてから名前を付けるので、読み手は書きかけのファイルを読まない。レーンは同じ ID の
  リクエストを上書きしない（`write_request`。#3118）
- 表に無いパスはやり取りしない（`exchange_file` が None を返す）

DB は読まない。保存先は呼び手が渡す（環境変数を読むのは `organizer_dir`）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.contracts import facts
from ndf.progress.lane import rules
from ndf.progress.plan import RELEASE_RESULTS, release_answer_errors

# 外のオーガナイザーのリリースの回答の形（released の回答の bundle）
ANSWER_SCHEMA = contracts.schema_path("internal/organizer-answer")

# リクエストの ID（ファイル名になる。区切りや `..` を含めない）
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class ExchangeError(contracts.ContractError):
    """やり取りのファイルの形が表と違う。"""


def organizer_dir(env: Mapping[str, str]) -> Optional[Path]:
    """外のオーガナイザーの保存先。環境変数（`locations` の `organizer` の `env`）が無ければ None（計画のステートマシンで動く）。"""
    found = env.get(facts.value("locations", "organizer", "env"))
    return Path(found) if found else None


def organizer_lane(env: Mapping[str, str]) -> Optional[str]:
    """外のオーガナイザーの下でのレーンの名前（環境変数 `NDF_ORGANIZER_LANE`）。無ければ None。"""
    return env.get("NDF_ORGANIZER_LANE")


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


def same_body(path: Path, body: Mapping[str, Any]) -> bool:
    """既にあるリクエストと中身が同じか。書いた時刻（`at`）は打ち直すたびに変わるので比べない。"""
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(held, dict) and {**held, "at": None} == {**body, "at": None}
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない既存のリクエストは別の中身として断る
        return False


def request_path(root: Path, ident: str) -> Path:
    """リリースのリクエストのファイルの絶対パス。"""
    return _path(root, "organizer-request", ident).absolute()


def write_request(root: Path, body: Mapping[str, Any]) -> tuple[Path, bool]:
    """リリースのリクエストを `requests/<id>.json` へ書き、（パス, 新しく作ったか）を返す。同じ ID のリクエストは上書きしない（#3118）。

    既にあれば、中身が同じなら何もせず既存のパスと偽を返し、違えば `ExchangeError`（送ったと報告しない）。
    """
    path = request_path(root, str(body["id"]))
    path, created = _link_once(path, body)
    if not created and not same_body(path, body):
        raise ExchangeError(f"リクエスト {path.stem} は別の中身で既に書いてある（同じ ID で上書きしない。新しい ID で送り直す）")
    return path, created


def _link_once(path: Path, body: Mapping[str, Any]) -> tuple[Path, bool]:
    """一時ファイルへ書いてからハードリンクで名前を付け、（パス, 新しく作ったか）を返す。

    読み手は書きかけを読まず、既にあるファイルを置き換えない（既にあれば何もせず偽）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(dict(body), ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        os.link(tmp, path)
        return path, True
    except FileExistsError:
        return path, False
    finally:
        tmp.unlink(missing_ok=True)


def _fields_body(file_id: str, body: Mapping[str, Any], what: str) -> dict[str, Any]:
    """`ndf-files` の行 `file_id` の `fields` だけで中身を作る。項目の過不足は `ExchangeError`（空の並びは値として通す）。"""
    want = facts.value("ndf-files", file_id, "fields")
    missing = [k for k in want if body.get(k) in (None, "")]
    extra = sorted(set(body) - set(want))
    if missing or extra:
        raise ExchangeError(f"{what}の項目が表と違う（無い: {missing}・表に無い: {extra}）")
    return {k: body[k] for k in want}


def notice_body(fields: Mapping[str, Any], ndf_version: str) -> dict[str, Any]:
    """知らせの中身。項目は `ndf-files` の `organizer-notice` の `fields` だけ。`id` は中身から決める（打ち直しで同じ値になる）。

    `lane_stalled` の `id` は止まりになった時刻（`at`）も含める。同じレーンがもう一度止まれば別の知らせになる。
    """
    given = {**fields, "ndf_version": ndf_version}
    seed = {k: given.get(k) for k in ("kind", "lane", "with", "files")}
    if given.get("kind") == "lane_stalled":
        seed["at"] = given.get("at")
    digest = hashlib.sha256(json.dumps(seed, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    return _fields_body("organizer-notice", {**given, "id": f"{given.get('kind')}-{digest}"}, "知らせ")


def write_notice(root: Path, body: Mapping[str, Any]) -> tuple[Path, bool]:
    """知らせを `notices/<id>.json` へ書き、（パス, 新しく作ったか）を返す。同じ `id` は上書きしない（既にあれば既存のパスと偽）。"""
    ident = str(body["id"])
    if not _ID.fullmatch(ident):
        raise ExchangeError(f"知らせの ID {ident!r} はファイル名にできない")
    return _link_once(root / facts.value("ndf-files", "organizer-notice", "path").replace("<id>", ident), body)


def lane_values(lane_name: str, machine_id: str, touches: list[str], after_proposed: list[str], at: str) -> dict[str, Any]:
    """レーンの今の値の項目（`ndf_version` を除く）。項目の名前は表（`organizer-lane` の `fields`）の並びで付ける。"""
    return dict(zip(facts.value("ndf-files", "organizer-lane", "fields"), (lane_name, machine_id, touches, after_proposed, at)))


def lane_body(fields: Mapping[str, Any], ndf_version: str) -> dict[str, Any]:
    """レーンの今の値の中身。項目は `ndf-files` の `organizer-lane` の `fields` だけ。"""
    given = {**fields, "ndf_version": ndf_version}
    return _fields_body("organizer-lane", given, "レーンの今の値")


def _lane_path(root: Path, lane_name: str) -> Path:
    if not _ID.fullmatch(lane_name):
        raise ExchangeError(f"レーンの名前 {lane_name!r} はファイル名にできない")
    return root / facts.value("ndf-files", "organizer-lane", "path").replace("<レーン>", lane_name)


def write_lane(root: Path, body: Mapping[str, Any]) -> Path:
    """レーンの今の値を `lanes/<レーン>.json` へ、一時ファイルからの置き換えで書く。"""
    path = _lane_path(root, str(body["lane"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(dict(body), ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def _read_lane(path: Path) -> Optional[dict[str, Any]]:
    """レーンの今の値のファイル。読めない（書きかけ）・形が違えば None。"""
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない相手は比べない（次に書く時点で重なりを見直す）
        return None
    return held if isinstance(held, dict) and isinstance(held.get("touches"), list) else None


def read_other_lanes(root: Path, but: str) -> dict[str, dict[str, Any]]:
    """`but` のほかのレーンの今の値（レーンの名前 → 中身）。読めないファイルは飛ばす。"""
    folder = root / Path(facts.value("ndf-files", "organizer-lane", "path")).parent
    held = {path.stem: _read_lane(path) for path in sorted(folder.glob("*.json")) if path.stem != but}
    return {name: body for name, body in held.items() if body is not None}


def lane_overlaps(own: Mapping[str, Any], others: Mapping[str, Mapping[str, Any]]) -> list[tuple[str, list[str]]]:
    """自分の触る場所と重なるレーンと、重なった自分の側のファイルを返す。相手の触る場所が空なら重ならない。"""
    found = []
    for name, held in sorted(others.items()):
        hit = [mine for mine in own["touches"] if any(rules.touch_hit(mine, theirs) for theirs in held["touches"])]
        if hit:
            found.append((name, hit))
    return found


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
    # 文脈へ写す項目（released の回答の bundle）の形はスキーマが持つ。誤りの文は値を写さず、項目と形だけを示す（PR 5212 の r10-1）
    if contracts.schema_errors(body, ANSWER_SCHEMA):
        raise ExchangeError(
            f"回答 {path.name} の bundle がまとめの PR の番号（正の整数か、その 10 進の文字列）でない（番号で回答のファイルを書き直す）"
        )
    return body
