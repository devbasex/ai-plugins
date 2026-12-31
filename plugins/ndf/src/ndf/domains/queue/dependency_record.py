"""依存の巡回の記録（#7705 のデータ構造・決定 11）。リモートの隠れた git ref `refs/ndf/dependencies` に JSON を 1 つだけ持つ。

ほかの PC の計画と共有するので、読んだときから変わっていないときだけ書ける。

判断（`decisions`）の理由・根拠・引用は、書き先が公開か公開範囲を読めず、かつ変更の説明を読んだ所（`sources`）が公開と確かめられない
ときは、ref に書く直前に落として、この PC の計画の実行フォルダ（`LOCAL`）に残す。公開した ref はだれでも読め、取り消せないためである。
落とすのは、残してよい項目（`_OPEN`）の外のすべてとする。書き先と取得元の公開範囲は、書くたびに読み直す。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git
from ndf.adapters.github import GitHub
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.publish import Publisher, is_public
from ndf.core.json_files import read_json, write_json
from ndf.domains.queue import dependency_osv
from ndf.domains.run import ref_notes

REF = f"refs/{ref_notes.NAMESPACE}/dependencies"
# 手元に残す理由のファイル（計画の実行フォルダの中。依存 → 判断の行）
LOCAL = "dependency-reasons.json"
# `sources` に書く、認証なしでだれでも読める所（パッケージのレジストリと OSV）。ほかの値は GitHub のリポジトリの owner/repo
OPEN_REGISTRY = "registry"
_OPEN_SOURCES = frozenset({OPEN_REGISTRY, dependency_osv.SOURCE})
# 公開の ref に残してよい、判断の項目
_OPEN = frozenset({"version", "choice", "at", "issue"})


@dataclass(frozen=True)
class Record:
    """記録の全体。`sha` は ref が指すコミット（まだ無ければ空）。

    `owners` は種類 → 担当の行（`dependency_owner`）、`modules` は依存 → 見たバージョンと時刻、`decisions` は依存 → 判断の行（新しい順）、
    `waiting` は次の回へ回した更新、`told` は人へ知らせた、担当の無い種類と依存。`waiting` と `modules` には、バージョン・時刻・書き先のファイルのパス
    だけを書く。`searched` は最後の検索で見た種類、`vulnerabilities_at` は脆弱性を最後に読めた時刻。"""

    sha: str = ""
    owners: dict[str, dict[str, Any]] = field(default_factory=dict)
    modules: dict[str, dict[str, Any]] = field(default_factory=dict)
    decisions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    waiting: list[dict[str, Any]] = field(default_factory=list)
    told: list[str] = field(default_factory=list)
    searched: list[str] = field(default_factory=list)
    vulnerabilities_at: Optional[str] = None


def read_dependencies(main: Path) -> Record:
    """リモートの記録。まだ無ければ空の記録、読めなければ `NoteError`。"""
    top, remote = git.Git(main).main_and_remote()
    note = ref_notes.fetch_notes(git.Git(top), remote, REF).get("")
    if note is None:
        return Record()
    try:
        return Record(note.sha, **json.loads(note.text.partition("\n")[2]))
    except (ValueError, TypeError) as exc:
        raise ref_notes.NoteError(f"依存の巡回の記録 {note.sha} を読み取れない: {exc}") from exc


def with_reasons(folder: Path, record: Record) -> Record:
    """`record` の判断のうち、ref に理由を書かなかったものへ、この PC の手元に残した理由を戻した記録。ほかの PC の判断には理由が無い。"""
    kept = read_json(folder / LOCAL)
    if kept is None:
        return record
    mine = {(name, r["version"], r["at"]): r for name, rows in kept.items() for r in rows}

    def whole(name: str, row: dict[str, Any]) -> dict[str, Any]:
        key = (name, row["version"], row["at"])
        return {**mine[key], **row} if key in mine else row

    return replace(record, decisions={n: [whole(n, r) for r in rows] for n, rows in record.decisions.items()})


def _read_from(row: Mapping[str, Any]) -> Sequence[str]:
    """変更の説明を読んだ所。前に理由を落とした行には無い。"""
    return row["sources"] if "sources" in row else ()


def read_visibilities(hub: GitHub, sources: Collection[str]) -> Optional[dict[str, str]]:
    """変更の説明を読んだ所 `sources` の公開範囲。書き先が公開でなければ、落とすものが無いので None。読めないときは空（すべて公開でないとみなす）。"""
    try:
        return hub.visibilities({s for s in sources if s not in _OPEN_SOURCES}) if Publisher(hub).exposed() else None
    except GitHubError:  # 公開範囲を読めないときは、落とす側へ倒す
        return {}


def is_withheld(sources: Collection[str], seen: Optional[Mapping[str, str]]) -> bool:
    """変更の説明・理由・引用を書き先に書けないか（決定 11）。`seen` は `read_visibilities` の値。読んだ所が分からないときも書かない。"""
    return seen is not None and not (sources and all(s in _OPEN_SOURCES or is_public(seen, s) for s in sources))


def _keep_reasons(folder: Path, record: Record, closed: Mapping[str, list[dict[str, Any]]]) -> None:
    """ref から落とす行 `closed` の全体を手元に残す。前に落とした行は理由を持たないので、手元の行を残す。記録から消えた判断は手元からも消す。"""
    kept = read_json(folder / LOCAL)
    found = {}
    for name, rows in record.decisions.items():
        full = {(r["version"], r["at"]): r for r in (kept[name] if kept is not None and name in kept else [])}
        full |= {(r["version"], r["at"]): r for r in closed[name] if not _OPEN.issuperset(r)}
        if mine := [full[key] for r in rows if (key := (r["version"], r["at"])) in full]:
            found[name] = mine
    if found or kept:
        write_json(folder / LOCAL, found)


def _publishable_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """判断の行から、公開の書き先にも書ける欄だけを残した写し。"""
    return {k: v for k, v in row.items() if k in _OPEN}


def write_dependencies(main: Path, hub: GitHub, folder: Path, record: Record) -> Optional[Record]:
    """`record` を、読んだときのまま（`sha`）の ref にだけ書き、書いた記録を返す。ほかの計画が先に書いていれば None、書けなければ `NoteError`。
    `hub` は書き先のリポジトリ、`folder` はこの PC の計画の実行フォルダ。"""
    sources = {s for rows in record.decisions.values() for row in rows for s in _read_from(row)}
    seen = read_visibilities(hub, sources) if record.decisions else None
    closed = {n: [r for r in rows if is_withheld(_read_from(r), seen)] for n, rows in record.decisions.items()}
    _keep_reasons(folder, record, closed)
    opened = {n: [_publishable_row(r) if r in closed[n] else dict(r) for r in rows] for n, rows in record.decisions.items()}
    written = replace(record, decisions=opened)
    body = {k: v for k, v in asdict(written).items() if k != "sha"}
    top, remote = git.Git(main).main_and_remote()
    # 同じ中身を続けて書いてもコミットが別になるよう、題に違う値を添える（`patrol_record` と同じ）
    message = f"{ref_notes.NAMESPACE} dependency-patrol {uuid.uuid4().hex}\n{json.dumps(body, ensure_ascii=False)}"
    sha = ref_notes.write_unless_moved(git.Git(top), remote, REF, message, record.sha)
    return None if sha is None else replace(written, sha=sha)
