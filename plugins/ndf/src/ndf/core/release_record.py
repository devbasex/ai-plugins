"""リリース記録のコメントの本文を読む（純粋な関数。#3487）。

記録を組むのは `ndf.domains.release.record_decide` で、読むのはリリースのドメインと、手で終えるデプロイの工程の
確かめ（`ndf.progress`。#4520）の両方なので、読む側はここに置く。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

from ndf import contracts, identity
from ndf.values import filled

# リリース記録のマーカー
RECORD_MARK = f"<!-- {identity.FIXED_WORDS['workflow_namespace']}:release-record -->"
# 実環境の確認で反映を確かめた届け先の `confirmation` の値（この届け先だけが `evidence` を持つ）
OBSERVED = "observed"
# 公開した環境の名前の欄。`ndf records environments` のサブコマンド名と結果の `outputs` のキーにも使う
ENVIRONMENTS = "environments"
# 対応の記録の形を持つスキーマ（#4735。型と選び方は `ndf.domains.release.acceptance_record_decide`）と、リリース記録の JSON の対応の記録のキー
ACCEPTANCE_SCHEMA_FILE = contracts.schema_path("release-verification")
(ACCEPTANCE_KEY,) = contracts.schema_enum(ACCEPTANCE_SCHEMA_FILE, "/$defs/acceptance_key")
# 本文の JSON のコードブロック（マーカーの後の最初のもの）
_JSON_BLOCK = re.compile(r"^```json\n(?P<body>.*?)\n```$", re.MULTILINE | re.DOTALL)


class UnreadableRecord(ValueError):
    """マーカーを持つコメントの JSON のコードブロックが JSON として読めない（書き手が本文を手で壊した）。"""


class Push(NamedTuple):
    """反映したコミットを本番ブランチへ入れた 1 回の push（更新の前と後のコミット）。"""

    before: str
    after: str


class Evidence(NamedTuple):
    """実環境の確認の証跡 1 つ。`url` は読んだ URL、`value` はそこで読んだ値。"""

    url: str
    value: str


class Record(NamedTuple):
    """リリース記録 1 件。`included` は含めた PR の番号（小さい順）。`unit` は単位が 2 つ以上のリリースの単位の名前（1 つなら None）。

    `commit` から `evidence` まではバージョン番号を持たないリポジトリの記録だけが持つ（#4580。モジュールの説明の表の後）。
    `acceptance` は記録の PR の記録だけが持つ対応の記録の JSON（#4735。`acceptance_record_decide`）。"""

    version: str
    release: int
    included: tuple[int, ...]
    unit: str | None = None
    environments: tuple[str, ...] = ()
    targets: tuple[str, ...] | None = None
    commit: str | None = None
    push: Push | None = None
    confirmation: Mapping[str, str] | None = None
    evidence: Mapping[str, Evidence] | None = None
    acceptance: Mapping[str, Any] | None = None

    def as_json(self) -> dict[str, Any]:
        got: dict[str, Any] = {"version": self.version, "release": self.release, "included": list(self.included)}
        if self.unit is not None:
            got["unit"] = self.unit
        if self.commit is not None:
            got.update(environments=list(self.environments), commit=self.commit)
            if self.targets is not None:
                got["targets"] = list(self.targets)
            if self.confirmation is not None:
                got["confirmation"] = dict(self.confirmation)
            if self.push is not None:
                got["push"] = self.push._asdict()
            if self.evidence is not None:
                got["evidence"] = {name: e._asdict() for name, e in self.evidence.items()}
        if self.acceptance is not None:
            got[ACCEPTANCE_KEY] = dict(self.acceptance)
        return got


def payload_of(body: str, mark: str) -> dict[str, Any] | None:
    """マーカー `mark` を持つコメントの JSON のコードブロック。マーカーかコードブロックが無い・オブジェクトでなければ None。

    マーカーとコードブロックを持つのに JSON として読めなければ `UnreadableRecord`（記録を壊れたまま読み飛ばさない）。
    """
    if mark not in body:
        return None
    m = _JSON_BLOCK.search(body, body.index(mark))
    if m is None:
        return None
    try:
        got = json.loads(m.group("body"))
    except json.JSONDecodeError as exc:
        raise UnreadableRecord(f"{mark} の記録の JSON が読めない: {exc}") from exc
    return got if isinstance(got, dict) else None


def _is_int(value: Any) -> bool:
    """bool でない int か。"""
    return isinstance(value, int) and not isinstance(value, bool)


def _numbers(value: Any) -> tuple[int, ...] | None:
    if not isinstance(value, list) or not all(_is_int(n) and n > 0 for n in value):
        return None
    return tuple(value)


def name_list(value: Any) -> tuple[str, ...] | None:
    """空でない文字列の空でない配列。違えば None。"""
    if not isinstance(value, list) or not value or not all(filled(v) for v in value):
        return None
    return tuple(value)


def _push_of(value: Any) -> Push | None:
    if not isinstance(value, dict) or not filled(value.get("before")) or not filled(value.get("after")):
        return None
    return Push(value["before"], value["after"])


def _evidence_of(value: Any, confirmation: Mapping[str, str]) -> dict[str, Evidence] | None:
    """`observed` の届け先にちょうど 1 つずつある証跡。形が違えば None。"""
    observed = {name for name, kind in confirmation.items() if kind == OBSERVED}
    if value is None:
        return {} if not observed else None
    if not isinstance(value, dict) or set(value) != observed:
        return None
    out = {}
    for name, item in value.items():
        if not isinstance(item, dict) or not isinstance(item.get("url"), str) or not isinstance(item.get("value"), str):
            return None
        out[name] = Evidence(item["url"], item["value"])
    return out


def _unversioned_of(got: Mapping[str, Any], base: Record) -> Record | None:
    """バージョン番号を持たないリポジトリの記録の項目を `base` に足す。形が違えば None。"""
    environments, targets, commit = name_list(got.get(ENVIRONMENTS)), name_list(got.get("targets")), got.get("commit")
    confirmation = got.get("confirmation")
    if environments is None or targets is None or not filled(commit) or not isinstance(confirmation, dict):
        return None
    if not all(filled(k) and filled(v) for k, v in confirmation.items()):
        return None
    push = None
    if "push" in got:
        push = _push_of(got["push"])
        if push is None:
            return None
    evidence = _evidence_of(got.get("evidence"), confirmation)
    if evidence is None:
        return None
    return base._replace(
        environments=environments,
        targets=targets,
        commit=commit,
        push=push,
        confirmation=dict(confirmation),
        evidence=evidence if "evidence" in got else None,
    )


def parse_record(body: str) -> Record | None:
    """コメント 1 件をリリース記録として読む。リリース記録でない・形が違えば None。"""
    got = payload_of(body, RECORD_MARK)
    return None if got is None else parse_record_json(got)


def parse_record_json(got: Mapping[str, Any]) -> Record | None:
    """リリース記録の JSON（コメントの本文か `Record.as_json` の出力）を読む。形が違えば None。"""
    version, release, included = got.get("version"), got.get("release"), _numbers(got.get("included"))
    unit = got["unit"] if "unit" in got else None
    if not isinstance(version, str) or not version or not _is_int(release) or included is None:
        return None
    if unit is not None and (not isinstance(unit, str) or not unit):
        return None
    acceptance = got[ACCEPTANCE_KEY] if ACCEPTANCE_KEY in got else None
    if acceptance is not None and not isinstance(acceptance, dict):
        return None
    made = Record(version, release, included, unit, acceptance=acceptance)
    if "commit" in got or "targets" in got:
        return _unversioned_of(got, made)
    return made


def records(bodies: Iterable[str]) -> list[Record]:
    """本文の並び（古い順）から読めたリリース記録（古い順）。"""
    return [r for r in (parse_record(b) for b in bodies) if r is not None]
