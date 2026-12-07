"""片付けの一覧の行の、中身を移した先（確定仕様のパスか Issue・PR の URL）とそのバージョン（#5300 の決定 5）。

移した先の書式を読み、GitHub の GraphQL で今の状態を読む選択を作り、照会の値が確かめたときのバージョンと同じか・中身を今も
取り出せるかを照らす。`issues_ask`（一覧の保存）と `issues_conditions`（片付けの条件）が使う。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, Optional

from ndf.domains.records.issues_files import relative_inside

_SHA = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
_SPEC_VERSION = re.compile(rf"commit:({_SHA}),blob:({_SHA})")
_BODY_VERSION = re.compile(r"body-sha256:([0-9a-f]{64})")
_GITHUB_URL = re.compile(r"https://github\.com/([^/\s]+)/([^/\s]+)/(issues|pull)/([1-9][0-9]*)")
# URL の種類 → GitHub の応答の `__typename`
_URL_TYPES = {"issues": "Issue", "pull": "PullRequest"}
# 中身を移した先のバージョンを読む GraphQL の選択。1 行に 1 つのエイリアスで読む（照会の件数を行の数に抑える）。
# 確定仕様は、既定のブランチの最新のコミットでの blob・渡したコミットとの比べた結果・渡したコミットでの blob
_SPEC = (
    "defaultBranchRef {{ target {{ ... on Commit {{ file(path: {path}) {{ oid }} }} }} compare(headRef: {commit}) {{ status }} "
    "at: repository {{ object(expression: {expr}) {{ ... on Blob {{ oid }} }} }} }}"
)
# Issue・PR は種類（別名 kind）と本文
_BODY = "issueOrPullRequest(number: {}) {{ kind: __typename ... on Issue {{ body }} ... on PullRequest {{ body }} }}"
# 既定のブランチの履歴に、渡したコミットが含まれるときの比べた結果（GraphQL の `Ref.compare` の `status`）
_IN_HISTORY = ("BEHIND", "IDENTICAL")


class AskError(Exception):
    """一覧を保存しない・回答を書かない理由。`kind` は停止理由の表の語。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


def destination_kind(dest: str, repo: str) -> tuple[str, Any]:
    """中身を移した先を（種類, 値）にする。Issue・PR は一覧のリポジトリの中のものに限る。確定仕様はリポジトリの根からのパス。"""
    m = _GITHUB_URL.fullmatch(dest)
    if m:
        if f"{m.group(1)}/{m.group(2)}".casefold() != repo.casefold():
            raise AskError("invalid", f"中身を移した先 {dest} が一覧のリポジトリ {repo} の外にある")
        return "url", (int(m.group(4)), _URL_TYPES[m.group(3)])
    if "://" in dest or not relative_inside(dest):
        raise AskError("invalid", f"中身を移した先 {dest!r} が確定仕様のパスでも GitHub の Issue・PR の URL でもない")
    return "spec", dest


def version_given(rel: str, kind: str, given: Optional[str]) -> dict[str, str]:
    """`--destination-version` の値を、中身を移した先の種類に合う書式で読む。"""
    if given is None:
        raise AskError("invalid", f"{rel} の中身を移した先のバージョン（--destination-version）が無い")
    pattern, form = (_SPEC_VERSION, "commit:<SHA>,blob:<SHA>") if kind == "spec" else (_BODY_VERSION, "body-sha256:<SHA-256>")
    m = pattern.fullmatch(given)
    if m is None:
        raise AskError("invalid", f"{rel} の中身を移した先のバージョンの書式が違う（{form}）: {given}")
    return {"commit": m.group(1), "blob": m.group(2)} if kind == "spec" else {"body_sha256": m.group(1)}


def destination_selection(destination: str, version: Mapping[str, str], repo: str) -> str:
    """中身を移した先の今の状態を読む選択。確定仕様は渡されたコミットでの blob・既定のブランチの最新のコミットでの blob・履歴、
    Issue・PR は種類と本文。中身を移した先が一覧のリポジトリの形でなければ `AskError`。"""
    kind, value = destination_kind(destination, repo)
    if kind == "spec":
        commit = version["commit"]
        return _SPEC.format(path=json.dumps(value), commit=json.dumps(commit), expr=json.dumps(commit + ":" + value))
    return _BODY.format(value[0])


def _dig(node: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def destination_current(node: Any, destination: str, version: Mapping[str, str], repo: str) -> bool:
    """渡された移した先のバージョンが今のもの（照会の値 `node`）と同じか。

    確定仕様は、渡したコミットが既定のブランチの履歴にあり、そこでの blob と最新のコミットでの blob が渡した blob と同じこと
    （最新のコミットが進んでいても、そのパスの中身が同じなら受け付ける。ファイルが消えていれば違う）。Issue・PR は、URL の種類
    （`issues`・`pull`）が GitHub の応答の種類と同じで、今の本文の SHA-256 が渡した値と同じこと。"""
    kind, value = destination_kind(destination, repo)
    if kind == "spec":
        blob = version["blob"]
        return (
            _dig(node, "at", "object", "oid") == blob
            and _dig(node, "target", "file", "oid") == blob
            and _dig(node, "compare", "status") in _IN_HISTORY
        )
    return _same_body(node, value[1], version["body_sha256"])


def destination_kept(node: Any, destination: str, version: Mapping[str, str], repo: str) -> bool:
    """承認のときに確かめた中身を、今も中身を移した先から取り出せるか（`node` は `destination_selection` の照会の値）。

    確定仕様は、既定のブランチの最新のコミットでの blob が同じか、記録したコミットが履歴に含まれること。Issue・PR は、本文の
    SHA-256 が同じこと。"""
    kind, value = destination_kind(destination, repo)
    if kind == "spec":
        return _dig(node, "target", "file", "oid") == version["blob"] or _dig(node, "compare", "status") in _IN_HISTORY
    return _same_body(node, value[1], version["body_sha256"])


def _same_body(node: Any, type_name: str, digest: str) -> bool:
    body = _dig(node, "body")
    return _dig(node, "kind") == type_name and isinstance(body, str) and hashlib.sha256(body.encode("utf-8")).hexdigest() == digest
