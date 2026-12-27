"""手順 0 の解析（`ndf project measure`）が compose のファイルから推すもの（#5469）。

サービスの種類・テストを走らせる compose のファイルの候補と根拠・配る対象の候補を出す。git は呼ばず、渡された中身だけを読む。
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple, Optional

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from ndf.domains.project.items import obj
from ndf.domains.project.release_targets import TYPE_WORDS, type_of

# 補助のサービスの種類と、イメージの名前で当てる語・イメージで決まらないときにサービスの名前で当てる語
SUPPORT_WORDS = tuple(
    (kind, re.compile(rf"(?<![a-z])(?:{images})"), re.compile(rf"(?<![a-z])(?:{images}|(?:{names})(?![a-z]))"))
    for kind, images, names in (
        ("db", "mysql|mariadb|postgres|postgis|pgvector|mongo|mssql", "db|database"),
        ("cache", "valkey|redis|memcached|keydb|dragonfly", "cache"),
        ("broker", "rabbitmq|elasticmq|kafka|nats", "broker"),
        ("search", "elasticsearch|opensearch|meilisearch|typesense|solr", "search"),
        ("mail", "mailpit|mailhog|mailcatcher|maildev|smtp4dev", "mail|smtp"),
        ("storage", "minio|localstack|azurite|fake-gcs|s3mock|s3ninja", "s3|storage"),
    )
)
WEB = "web"
# 配る対象の種類のうち、Web のほかに compose のサービスになるもの
BACKGROUND = {kind for kind, _ in TYPE_WORDS} - {WEB, "iac"}
WEB_SERVER = re.compile(r"fpm|nginx|apache|gunicorn|uvicorn|puma")
DEV_NAME = re.compile(r"(?<![a-z])(?:dev|develop|development|local|test|testing)(?![a-z])")
PRODUCTION_NAME = re.compile(r"(?<![a-z])(?:prod|production|release|build|deploy|stg|staging)(?![a-z])")
# `docker compose` が既定で読む compose のファイル（先に見つかったもの）
DEFAULT_FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
FILE_TOKEN = re.compile(r"[\w./-]*compose[\w.-]*\.ya?ml")
DEFAULT_RUN = re.compile(r"docker[ -]compose (?:exec|run)\b")


class Line(NamedTuple):
    """テストのコマンドを書いた行。"""

    path: str
    text: str


def services(text: str) -> dict[str, dict[str, Any]]:
    """compose のファイルの `services`（名前 → 定義）。アンカーと `<<` は解いて読む。YAML として読めなければ空。"""
    yaml = YAML()
    yaml.allow_duplicate_keys = True
    try:
        loaded = yaml.load(text)
    except YAMLError:  # YAML でないファイル（テンプレートなど）は、サービスの無いファイルとして扱う
        return {}
    return {str(name): obj(body) for name, body in obj(obj(loaded).get("services")).items()}


def _started_command(body: Mapping[str, Any]) -> str:
    """起動のコマンド。前処理（`migrate && php-fpm` の左側）を除いた、動き続ける側だけを返す。"""
    parts = [body.get("entrypoint"), body.get("command")]
    words = [" ".join(map(str, p)) if isinstance(p, list) else str(p) for p in parts if p]
    return " ".join(words).split("&&")[-1]


def _builds_own_code(body: Mapping[str, Any]) -> bool:
    return "build" in body or "extends" in body


def service_kind(name: str, body: Mapping[str, Any]) -> Optional[str]:
    """サービスの種類（補助は db・cache・broker・search・mail・storage、自分のコードは web と `BACKGROUND`）。推せなければ None。

    実体を表すイメージを先に見る（`queue` という名前の Valkey はキャッシュ）。"""
    image = str(body.get("image")).lower()
    by_image = next((kind for kind, images, _ in SUPPORT_WORDS if images.search(image)), None)
    if by_image is not None:
        return by_image
    by_type = type_of(name, "")
    if by_type in BACKGROUND:
        return by_type
    by_name = next((kind for kind, _, names in SUPPORT_WORDS if names.search(name.lower())), None)
    if by_name is not None:
        return by_name
    command = _started_command(body)
    by_command = None if WEB_SERVER.search(command) else type_of(command, "")
    if by_command in BACKGROUND:
        return by_command
    return WEB if _builds_own_code(body) and (by_type == WEB or body.get("ports")) else None


def service_names(files: Mapping[str, str]) -> list[str]:
    """全部の compose のファイルのサービス名（重複なく整列）。"""
    return sorted({name for text in files.values() for name in services(text)})


def _default_group(files: Mapping[str, str], path: str) -> tuple[str, ...]:
    """`path` と、それに自動で重なる override のファイル。"""
    stem, ext = posixpath.splitext(path)
    if posixpath.basename(path) not in DEFAULT_FILES:
        return (path,)
    return (path, *(p for p in (f"{stem}.override{e}" for e in dict.fromkeys((ext, ".yml", ".yaml"))) if p in files))


def _files_used_by(files: Mapping[str, str], line: Line) -> tuple[str, ...]:
    """テストのコマンドの行が使う compose のファイル（書かれた順）。指定なしの `docker compose` は根の既定のファイル。"""
    found: list[str] = []
    for token in FILE_TOKEN.findall(line.text):
        near = posixpath.normpath(posixpath.join(posixpath.dirname(line.path), token))
        found += [p for p in (near, posixpath.normpath(token)) if p in files][:1]
    if found:
        return tuple(dict.fromkeys(found))
    default = next((n for n in DEFAULT_FILES if n in files), None)
    if default is None or FILE_TOKEN.search(line.text) or not DEFAULT_RUN.search(line.text):
        return ()
    return _default_group(files, default)


def _score(path: str, rows: list[dict[str, Any]], bodies: Iterable[Mapping[str, Any]], used: list[Line]) -> tuple[int, list[str]]:
    """テストを走らせる側（開発用）らしさの点数と、その理由。"""
    name = posixpath.basename(path).lower()
    bodies = list(bodies)
    ports = any(b.get("ports") for b in bodies)
    support = any(r.get("kind") in {kind for kind, _, _ in SUPPORT_WORDS} for r in rows)
    signs = (
        (bool(used), 5, f"テストのコマンドが使う（{'・'.join(dict.fromkeys(u.path for u in used))}）"),
        (bool(DEV_NAME.search(name)), 2, "ファイル名が開発・テスト用"),
        (bool(PRODUCTION_NAME.search(name)), -2, "ファイル名が本番・ビルド用"),
        (ports, 1, "ポートを公開するサービスがある"),
        (support, 1, "DB・キャッシュなどの補助のサービスがある"),
        (
            bool(bodies) and not ports and all("build" in b for b in bodies),
            -2,
            "build だけのサービスでポートの公開が無い（本番のビルド用）",
        ),
    )
    hits = [(points, reason) for hit, points, reason in signs if hit]
    return sum(p for p, _ in hits), [f"{reason}: {points:+d}" for points, reason in hits]


def _uses_and_groups(files: Mapping[str, str], lines: Iterable[Line]) -> tuple[dict[str, list[Line]], dict[str, tuple[str, ...]]]:
    """ファイルごとの、使うテストのコマンドの行と、一緒に重ねる 1 組。"""
    used: dict[str, list[Line]] = {p: [] for p in files}
    groups = {p: _default_group(files, p) for p in files}
    for base in list(groups.values()):  # override は重ねる先と同じ 1 組として扱う
        groups.update({p: base for p in base[1:]})
    seen: set[str] = set()
    for line in lines:
        group = _files_used_by(files, line)
        for path in group:
            used[path].append(line)
            if len(group) > 1 and path not in seen:
                groups[path] = group
        seen.update(group)
    return used, groups


def test_files(files: Mapping[str, str], lines: Iterable[Line]) -> dict[str, Any]:
    """テストの `compose_files` の候補（`compose_files`）と、ファイルごとの点数・理由・サービス（`compose`）。

    点数が最も高い 1 組を選ぶ。同点か、最も高い点数が負なら決めずに空にし、回答で決める。"""
    used, groups = _uses_and_groups(files, lines)
    rows = []
    for path in sorted(files):
        found = services(files[path])
        listed = [{"name": n, **({"kind": k} if (k := service_kind(n, b)) else {})} for n, b in found.items()]
        score, reasons = _score(path, listed, found.values(), used[path])
        rows.append({"path": path, "score": score, "reasons": reasons, "services": listed})
    top = max((r["score"] for r in rows), default=-1)
    best = {groups[r["path"]] for r in rows if r["score"] == top}
    return {"compose_files": list(best.pop()) if top >= 0 and len(best) == 1 else [], "compose": rows}


def deliveries(files: Mapping[str, str]) -> list[dict[str, Any]]:
    """配る対象の候補。自分のコードを動かすサービスを名前で束ね、根拠に出てくるファイルを並べる。何で配るかは分からないので書かない。"""
    out: dict[str, dict[str, Any]] = {}
    for path in sorted(files):
        for name, body in services(files[path]).items():
            kind = service_kind(name, body)
            if kind != WEB and kind not in BACKGROUND:
                continue
            if name in out:
                out[name]["evidence"] += f"・{path}"
            else:
                out[name] = {"target": name, "type": kind, "evidence": path}
    return list(out.values())
