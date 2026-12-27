"""環境定義 `.ndf/local-env.json` を読み、受けてよい形かを確かめる。

形はスキーマ（`contracts/schemas/ndf-settings/local-env.schema.json`）が持ち、ここではスキーマに書けない決まり
（サービスどうしの参照・秘密の形の値）だけを足す。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.secret_lines import SECRET_VALUE
from ndf.core import places
from ndf.domains.local_env import LocalEnvError

SCHEMA = contracts.schema_path("ndf-settings/local-env")
# 資格情報を埋めた URL の、利用者・パスワード・ホストの並び（`db:5432`。MongoDB などは `,` で並べる）
_URL_LOGIN = re.compile(r"://([^/\s:@]+):([^/\s@]+)@([^/\s?#]*)")


@dataclass(frozen=True)
class Service:
    """環境定義のサービス 1 つ。項目の意味はスキーマの説明にある。"""

    image: Optional[str] = None
    dockerfile: Optional[str] = None
    command: list[str] = field(default_factory=list)
    port: Optional[int] = None
    env: dict[str, str] = field(default_factory=dict)
    volumes: dict[str, str] = field(default_factory=dict)
    caches: dict[str, str] = field(default_factory=dict)
    code: Optional[str] = None
    memory_mb: int = 512
    needs: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Definition:
    """受けてよいと確かめた環境定義。`services` の値は `Service`（`parse` が読んだ JSON から替える）。"""

    version: int
    open: str
    services: dict[str, Any]


def load(top: Path) -> Definition:
    """作業場所の根 `top` の環境定義。無い・読めない・受けられない形なら `LocalEnvError`。"""
    path = places.file_path("local-env", top)
    if not path.is_file():
        raise LocalEnvError("precondition", f"{path.relative_to(top)} が無い。Skill local-env の手順で環境定義を作る")
    try:
        return parse(contracts.read_json(path))
    except contracts.ContractError as exc:
        raise LocalEnvError("invalid", str(exc)) from exc


def parse(found: Any) -> Definition:
    """読んだ JSON を環境定義にする。受けられない形なら、理由を並べた `LocalEnvError`。"""
    wrong = contracts.schema_errors(found, SCHEMA)
    if not wrong:
        read = Definition(**found)
        made = replace(read, services={name: Service(**raw) for name, raw in read.services.items()})
        wrong = [*_open_errors(made), *_reference_errors(made.services), *_path_errors(made.services), *_secret_errors(made.services)]
    if wrong:
        raise LocalEnvError("invalid", "環境定義を受けられない: " + " / ".join(wrong))
    return made


def _open_errors(made: Definition) -> list[str]:
    if made.open not in made.services or made.services[made.open].port is None:
        return [f"open: {made.open} は、port を持つサービスの名前にする"]
    return []


def _reference_errors(services: Mapping[str, Service]) -> list[str]:
    wrong = [
        f"services.{name}.needs: {need} は、port を持つサービスの名前にする"
        for name, service in services.items()
        for need in service.needs
        if need not in services or services[need].port is None
    ]
    try:
        TopologicalSorter({name: service.needs for name, service in services.items()}).prepare()
    except CycleError as exc:
        wrong.append("needs が輪になっている: " + " → ".join(exc.args[1]))
    return wrong


def _path_errors(services: Mapping[str, Service]) -> list[str]:
    """`volumes` と `caches` で名前かパスが重なると、残すデータと作り直せるものを分けられない。"""
    wrong = []
    for name, service in services.items():
        inside = [*service.volumes.values(), *service.caches.values(), service.code]
        if set(service.volumes) & set(service.caches) or len(inside) != len(set(inside)):
            wrong.append(f"services.{name}: volumes・caches・code の名前かパスが重なっている")
    return wrong


def _secret_errors(services: Mapping[str, Service]) -> list[str]:
    """秘密の形に当たる `env` のキー。値は出さない。"""

    def without_inner_login(url: re.Match[str]) -> str:
        """ホストがすべて環境定義のサービスなら、資格情報の形だけを外す。パスワードの文字は残し、本物のキーの形は見つける。"""
        user, password, hosts = url.groups()
        inner = all(re.sub(r":\d+$", "", host) in services for host in hosts.split(","))
        return f"://{user} {password} {hosts}" if inner else url[0]

    return [
        f"services.{name}.env.{key}: 秘密の値の形をしている。作り物の値だけを書く"
        for name, service in services.items()
        for key, value in service.env.items()
        if SECRET_VALUE.search(_URL_LOGIN.sub(without_inner_login, value))
    ]
