"""本人の Docker での立ち上げ・状態・停止・削除（`nd-app` が無い PC の道）。

環境はリポジトリ（メインディレクトリ）に 1 つで、どの作業場所から `up` を打っても同じ環境に入り、最後に打った作業場所の
コードが動く。動いているかの SSOT は Docker で、ファイルには Docker が覚えないもの（ポート・本人が止めたか・写したファイル）
だけを残す。
"""

from __future__ import annotations

import json
import os
import shlex
import socket
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.git import Completed, Git
from ndf.adapters.secret_lines import redact
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.local_env import LocalEnvError, compose, definition, source, state
from ndf.domains.worktree import atomic, container, repo

COMPOSE_ROW, STATE_ROW = "local-env-compose", "local-env-state"
# 空きを探すポートの範囲
PORTS = range(18080, 18180)
# 立ち上がるのを待つ上限の方針。初めの `npm install` も入る
READY = "local-env.ready"
# 失敗を伝えるときに出す出力の行数
TAIL = 20


@dataclass
class Saved:
    """Docker が覚えないもの。`files` はサービスごとの、前に写したファイルの一覧（消えたファイルを写し先からも消すため）。"""

    port: Optional[int] = None
    stopped: bool = False
    code_at: Optional[str] = None
    files: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Env:
    """対象の環境。`top` はコードを写す作業場所の根、`name` は環境の名前（URL の `<名前>.localhost`）。"""

    top: Path
    main_dir: Path
    name: str
    shell: container.Shell

    @property
    def project(self) -> str:
        return compose.compose_name(self.name)

    @property
    def compose_file(self) -> Path:
        return places.file_path(COMPOSE_ROW, self.top)


def find_env(cwd: Path, shell: container.Shell) -> Env:
    """`cwd` のリポジトリの環境。Docker が無い・同じ名前の環境をほかのフォルダが持つなら `LocalEnvError`。"""
    loc = repo.locate(Git(cwd))
    name = container.compose_project(loc.main_dir.name)
    name = name.replace("_", "-").strip("-") if name is not None else ""
    if not name:
        raise LocalEnvError("precondition", f"フォルダの名前（{loc.main_dir.name}）から環境の名前を作れない。英数字を含む名前にする")
    if not shell.has_docker():
        raise LocalEnvError("precondition", "docker が無い。Docker を入れて起動してから、もう一度打つ")
    env = Env(loc.top, loc.main_dir, name, shell)
    rows = shell.labelled_rows(f"{container.PROJECT_LABEL}={env.project}", container.label_column(container.WORKDIR_LABEL))
    if rows is None:
        raise LocalEnvError("precondition", "docker に届かない。Docker を起動してから、もう一度打つ")
    others = sorted({row[0] for row in rows} - {str(env.main_dir)})
    if others:
        raise LocalEnvError("precondition", f"同じ名前の環境（{name}）を別のフォルダが使っている: {', '.join(others)}")
    return env


def _read_state(env: Env) -> Saved:
    path = places.file_path(STATE_ROW, env.top)
    return Saved(**contracts.read_json(path)) if path.is_file() else Saved()


def _write_state(env: Env, saved: Saved) -> None:
    atomic.write_text(places.prepare_file(STATE_ROW, env.top), json.dumps(vars(saved), ensure_ascii=False))


def _checked(done: Completed, what: str) -> str:
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()[-TAIL:]
        raise LocalEnvError("check_failed", f"{what}に失敗した: " + "\n".join(redact(line) for line in lines))
    return done.stdout


def _compose_args(env: Env, *args: str) -> list[str]:
    """`docker compose` の引数。作業ディレクトリのラベルがどの作業場所から打っても同じになるよう、メインディレクトリを渡す。"""
    return ["compose", "--project-directory", str(env.main_dir), "-p", env.project, "-f", str(env.compose_file), *args]


def _feed(env: Env, given: Path, *args: str) -> Completed:
    """`given` の中身を標準入力で渡して docker を打つ。"""
    return env.shell.sh(f"{shlex.join([env.shell.docker, *args])} < {shlex.quote(str(given))}", env.main_dir)


def _container_rows(env: Env) -> list[state.Container]:
    columns = (container.label_column(container.SERVICE_LABEL), container.NAMES, "{{.State}}", "{{.Status}}")
    rows = env.shell.labelled_rows(f"{container.PROJECT_LABEL}={env.project}", *columns)
    return [state.Container(*row) for row in rows] if rows is not None else []


def _port_free(port: int) -> bool:
    with socket.socket() as probe:
        # 止めた直後の、閉じ終わっていない接続が残るポートも、Docker と同じく空いていると数える
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:  # noqa: NDF401 ネットワーク: ほかのプログラムが使っているポートは、空いていないとして次を探す
            return False
    return True


def _port(env: Env, saved: Saved) -> int:
    """前と同じポートを使い、開いたままのタブと URL を保つ。ほかのプログラムに取られていれば空きへ移る。"""
    in_use = any(row.state == "running" for row in _container_rows(env))
    if saved.port is not None and (in_use or _port_free(saved.port)):
        return saved.port
    found = next((port for port in PORTS if _port_free(port)), None)
    if found is None:
        raise LocalEnvError("precondition", f"空いているポートが無い（{PORTS.start}〜{PORTS.stop - 1}）")
    return found


def bring_up(env: Env) -> None:
    """環境定義とコードを今の作業場所のものにして立ち上げ、すべてのサービスが応えるまで待つ。"""
    found = definition.load(env.top)
    saved = _read_state(env)
    saved.port = _port(env, saved)
    names, before = source.files(env.top), saved.files
    for name, service in found.services.items():
        if service.dockerfile is not None:
            _build_image(env, name, service.dockerfile, names)
    rendered = compose.to_compose(env.name, found, saved.port)
    atomic.write_text(places.prepare_file(COMPOSE_ROW, env.top), json.dumps(rendered._asdict(), ensure_ascii=False))
    _checked(env.shell.docker_run(*_compose_args(env, "up", "--no-start", "--remove-orphans")), "コンテナの用意")
    for name, service in found.services.items():
        _put_code(env, name, service, names, before[name] if name in before else [])
    saved.files = {name: names for name, service in found.services.items() if service.code is not None}
    saved.stopped, saved.code_at = False, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_state(env, saved)
    wait = str(int(limits.value(READY, "seconds")))
    done = env.shell.docker_run(*_compose_args(env, "up", "--detach", "--wait", "--wait-timeout", wait))
    if done.returncode != 0:
        said = env.shell.docker_run(*_compose_args(env, "logs", "--tail", str(TAIL)))
        _checked(Completed(done.returncode, "", f"{done.stderr}\n{said.stdout}"), "立ち上げ")


def _build_image(env: Env, service: str, dockerfile: str, names: Sequence[str]) -> None:
    """イメージを組み立てる。フォルダを渡さず tar を渡すので、無視しているファイル（`.env` など）は `COPY . .` でも入らない。"""
    if dockerfile not in names:
        raise LocalEnvError("invalid", f"services.{service}.dockerfile: Git が追うファイルに {dockerfile} が無い")
    with tempfile.TemporaryDirectory(prefix="ndf-local-env-") as scratch:
        archive = Path(scratch) / "context.tar"
        source.pack(archive, env.top, names)
        done = _feed(env, archive, "build", "-t", compose.image_tag(env.name, service), "-f", dockerfile, "-")
    _checked(done, f"{service} のイメージの組み立て")


def _put_code(env: Env, name: str, service: definition.Service, names: Sequence[str], before: Sequence[str]) -> None:
    """コードを写し、前に写して今は無いファイルを写し先から消す。コードを使わないサービスには何もしない。"""
    if service.code is None:
        return
    gone = sorted(set(before) - set(names))
    with tempfile.TemporaryDirectory(prefix="ndf-local-env-") as scratch:
        if gone:
            listed = Path(scratch) / "gone"
            listed.write_bytes(b"".join(os.fsencode(f"{service.code}/{path}") + b"\0" for path in gone))
            run = _compose_args(env, "run", "--rm", "--no-deps", "-T", "--user", "0", "--entrypoint", "xargs", name, "-0", "rm", "-f", "--")
            _checked(_feed(env, listed, *run), f"{name} の消えたファイルの片付け")
        archive = Path(scratch) / "code.tar"
        user = _image_user(env, compose.image_of(env.name, name, service))
        source.pack(archive, env.top, names, service.code, user, list(service.caches.values()))
        found = _checked(env.shell.docker_run(*_compose_args(env, "ps", "--all", "--quiet", name)), f"{name} のコンテナの確かめ").split()
        _checked(_feed(env, archive, "cp", "-", f"{found[0]}:/"), f"{name} へのコードの写し")


def _image_user(env: Env, image: str) -> tuple[int, int]:
    """イメージの利用者の uid と gid。"""
    user = _checked(env.shell.docker_run("image", "inspect", "-f", "{{.Config.User}}", image), "イメージの確かめ").strip()
    if not user:
        return 0, 0
    asked = env.shell.docker_run("run", "--rm", "--entrypoint", "sh", image, "-c", "id -u && id -g")
    uid, gid = _checked(asked, f"{image} の利用者の確かめ").split()
    return int(uid), int(gid)


def stop_env(env: Env) -> None:
    """止める。データは残る。立てていなければ何もしない。"""
    if not _container_rows(env):
        return
    _checked(env.shell.docker_run(*_compose_args(env, "stop")), "停止")
    saved = _read_state(env)
    saved.stopped = True
    _write_state(env, saved)


def remove_env(env: Env) -> None:
    """データとコードの写しまで消す。元に戻せない。"""
    failed = env.shell.remove_project(env.project, volumes=True)
    prefix = compose.image_tag(env.name, "")
    built = [s["image"] for s in _rendered(env).services.values() if s["image"].startswith(prefix)]
    if built and env.shell.docker_run("rmi", *sorted(built)).returncode != 0:
        failed.append("イメージ")
    if failed:
        raise LocalEnvError("check_failed", f"消せなかった: {'・'.join(failed)}")
    for row in (COMPOSE_ROW, STATE_ROW):
        places.file_path(row, env.top).unlink(missing_ok=True)


def _rendered(env: Env) -> compose.Rendered:
    """最後に立ち上げたときの compose の定義。立てていなければ空。"""
    return (
        compose.Rendered(**contracts.read_json(env.compose_file)) if env.compose_file.is_file() else compose.Rendered(env.project, {}, {})
    )


def env_status(env: Env) -> dict[str, Any]:
    """`nd-app status --json` と同じ形。"""
    saved, rows, rendered = _read_state(env), _container_rows(env), _rendered(env)
    now, reason = state.decide(rows, saved.stopped)
    return {
        "name": env.name,
        "state": now,
        "reason": reason,
        "memory_mb": _memory(env, rows, rendered),
        "storage_mb": _storage(env, rendered),
        "urls": {"local": f"http://{env.name}.localhost:{saved.port}" if now == state.RUNNING else None, "tailnet": None},
        "code_at": saved.code_at,
    }


def _memory(env: Env, rows: Sequence[state.Container], rendered: compose.Rendered) -> dict[str, int]:
    """使っているメモリの合計と、残すデータを持つサービス（DB）の分。"""
    running = {row.name: row.service for row in rows if row.state == "running"}
    if not running:
        return {"total": 0, "db": 0}
    done = env.shell.docker_run("stats", "--no-stream", "--format={{.Name}}\t{{.MemUsage}}", *running)
    used = {
        running[name]: state.megabytes(usage.split("/")[0])
        for name, _, usage in (line.partition("\t") for line in _checked(done, "メモリの確かめ").splitlines())
        if name in running
    }
    kept = {key for key, volume in rendered.volumes.items() if volume["labels"][compose.KIND_LABEL] == compose.DATA}
    holders = {name for name, service in rendered.services.items() if any(v["source"] in kept for v in service["volumes"])}
    return {"total": round(sum(used.values())), "db": round(sum(mb for name, mb in used.items() if name in holders))}


def _storage(env: Env, rendered: compose.Rendered) -> dict[str, int]:
    """残すデータの大きさと、作り直せるもの（コードの写し・`caches`・イメージ）の大きさ。"""
    if not rendered.services:
        return {compose.DATA: 0, compose.REBUILDABLE: 0}
    done = env.shell.docker_run("system", "df", "-v", "--format={{range .Volumes}}{{.Name}}\t{{.Size}}\n{{end}}")
    sizes = dict(line.split("\t") for line in _checked(done, "ストレージの確かめ").splitlines() if "\t" in line)
    total = {compose.DATA: 0.0, compose.REBUILDABLE: 0.0}
    for key, volume in rendered.volumes.items():
        total[volume["labels"][compose.KIND_LABEL]] += (
            state.megabytes(sizes[f"{env.project}_{key}"]) if f"{env.project}_{key}" in sizes else 0
        )
    images = {service["image"] for service in rendered.services.values()}
    asked = env.shell.docker_run("image", "inspect", "-f", "{{.Size}}", *sorted(images))
    total[compose.REBUILDABLE] += sum(int(size) for size in asked.stdout.split()) / state.MB
    return {kind: round(mb) for kind, mb in total.items()}
