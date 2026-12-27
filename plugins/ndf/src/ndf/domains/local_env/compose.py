"""環境定義から compose の定義を作る（純粋な関数）。

ホスト側に関わる値（ポートの出し方・権限・上限）はここで決め、環境定義からは変えられない。compose は JSON も読む。
"""

from __future__ import annotations

from typing import Any, NamedTuple

from ndf.domains.local_env.definition import Definition, Service

PREFIX = "local-env-"
# ボリュームが残すデータか作り直せるものかを書くラベル
KIND_LABEL = "ndf.local-env.kind"
DATA, REBUILDABLE = "data", "rebuildable"
# コードの写しのボリュームの名前。環境定義の名前には使えない `_` で始め、volumes・caches の名前と重ねない
CODE = "_code"
# `cap_drop: ALL` の後に戻す権限。初めに root でオーナーを替えて利用者を切り替えるイメージ（DB など）に必要なものだけにする。
# KILL が無いと、`init` が利用者の違うプロセスへ終了のシグナルを送れず、DB が強制終了になる
CAPABILITIES = ("CHOWN", "DAC_OVERRIDE", "FOWNER", "KILL", "SETGID", "SETUID")


class Rendered(NamedTuple):
    """compose の定義。"""

    name: str
    services: dict[str, Any]
    volumes: dict[str, Any]


def compose_name(name: str) -> str:
    return f"{PREFIX}{name}"


def image_tag(name: str, service: str) -> str:
    """`dockerfile` のサービスを組み立てたイメージの名前。"""
    return f"{compose_name(name)}-{service}"


def listening(port: int) -> str:
    """ポートが外から届く形で待ち受けているかを見るコマンド。

    道具（curl・nc など）の無いイメージでも動くよう、カーネルの一覧を読む。`127.0.0.1` と `::1` だけの待ち受けは、
    ほかのコンテナとブラウザーから届かないので数えない。`0A` は LISTEN。
    """
    loopback = "(0100007F|0{24}01000000)"
    return f"cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | grep -vE ': {loopback}:' | grep -qE ': [0-9A-F]+:{port:04X} [0-9A-F]+:0000 0A '"


def _mounts(name: str, service: Service) -> list[tuple[str, str, str]]:
    """サービスのボリュームの `(名前, コンテナの中のパス, 種類)`。"""
    rows = [(CODE, service.code, REBUILDABLE)] if service.code is not None else []
    rows += [(key, path, DATA) for key, path in service.volumes.items()]
    rows += [(key, path, REBUILDABLE) for key, path in service.caches.items()]
    return [(f"{name}.{key}", path, kind) for key, path, kind in rows]


def image_of(env_name: str, name: str, service: Service) -> str:
    """サービスが使うイメージ。`dockerfile` なら、組み立てたものの名前。"""
    return service.image if service.image is not None else image_tag(env_name, name)


def _service(env_name: str, name: str, service: Service) -> dict[str, Any]:
    out: dict[str, Any] = {
        "image": image_of(env_name, name, service),
        "init": True,
        "restart": "on-failure:5",
        "cap_drop": ["ALL"],
        "cap_add": list(CAPABILITIES),
        "security_opt": ["no-new-privileges:true"],
        "pids_limit": 1024,
        "mem_limit": f"{service.memory_mb}m",
        "logging": {"driver": "json-file", "options": {"max-size": "10m", "max-file": "2"}},
        "volumes": [{"type": "volume", "source": source, "target": path} for source, path, _ in _mounts(name, service)],
        "environment": service.env,
        "depends_on": {need: dict(condition="service_healthy") for need in service.needs},
    }
    if service.command:
        out["command"] = service.command
    if service.code is not None:
        out["working_dir"] = service.code
    if service.port is not None:
        # start_interval は、起動の間（start_period）に確かめる間隔。既定の 5 秒では、数秒で戻る立ち上げが延びる
        out["healthcheck"] = {
            "test": ["CMD-SHELL", listening(service.port)],
            "interval": "2s",
            "start_interval": "1s",
            "retries": 5,
            "start_period": "15m",
        }
    return out


def _dollar_escaped(value: Any) -> Any:
    """compose は `$` を変数として読むので、環境定義に書いたとおりの値が渡るよう重ねる。"""
    if isinstance(value, str):
        return value.replace("$", "$$")
    if isinstance(value, dict):
        return {key: _dollar_escaped(item) for key, item in value.items()}
    return [_dollar_escaped(item) for item in value] if isinstance(value, list) else value


def to_compose(name: str, definition: Definition, port: int) -> Rendered:
    """compose の定義。ポートを出すのは `open` のサービスだけで、`127.0.0.1` にだけ出す。"""
    services = {key: _service(name, key, service) for key, service in definition.services.items()}
    services[definition.open]["ports"] = [f"127.0.0.1:{port}:{definition.services[definition.open].port}"]
    volumes = {
        source: {"labels": {KIND_LABEL: kind}} for key, service in definition.services.items() for source, _, kind in _mounts(key, service)
    }
    return Rendered(compose_name(name), _dollar_escaped(services), volumes)
