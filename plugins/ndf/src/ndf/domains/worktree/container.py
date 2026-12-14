"""コンテナの実行系（docker）と、設定のコマンド（`sh -c`）の起動。

起動するのはこのモジュールの `Shell` だけで、起動の関数は差し替えられる（テストは docker を起動せずに出力を渡す）。
コンテナの実行系のコマンドは環境変数 `NDF_DOCKER_COMMAND` で差し替えられる（既定は `docker`）。
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import socket
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ndf.adapters.git import Completed
from ndf.testing.testenv import within

# 実行系のコマンドを差し替える環境変数と、その既定
DOCKER_ENV = "NDF_DOCKER_COMMAND"
DOCKER = "docker"
# compose のプロジェクトのラベル
PROJECT_LABEL = "com.docker.compose.project"
SERVICE_LABEL = "com.docker.compose.service"
WORKDIR_LABEL = "com.docker.compose.project.working_dir"
_PROJECT_UNSAFE = re.compile(r"[^a-z0-9_-]")

Runner = Callable[[list[str], Optional[Path], Optional[Mapping[str, str]]], Completed]
Attached = Callable[[list[str], Optional[Path], Optional[Mapping[str, str]]], int]


def run_process(argv: list[str], cwd: Optional[Path], env: Optional[Mapping[str, str]]) -> Completed:
    """コマンドを 1 回起動する（既定の起動の関数）。`env` は今の環境へ重ねる値。"""
    try:
        proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
                              env={**os.environ, **env} if env else None)  # fmt: skip
    except OSError as exc:
        return Completed(127, "", f"{argv[0]} を起動できない: {exc}")
    return Completed(proc.returncode, proc.stdout, proc.stderr)


def run_attached(argv: list[str], cwd: Optional[Path], env: Optional[Mapping[str, str]]) -> int:
    """コマンドを標準入出力を引き継いで 1 回起動し、終了コードを返す（テストの出力をそのまま見せる）。"""
    try:
        return subprocess.run(argv, cwd=cwd, check=False, env={**os.environ, **env} if env else None).returncode
    except OSError as exc:
        raise ContainerError(f"{argv[0]} を起動できない: {exc}") from exc


class ContainerError(Exception):
    """コマンドを起動できない。"""


def compose_project(name: str) -> Optional[str]:
    """compose のプロジェクト名（実行系と同じく小文字へ揃え、`a-z0-9_-` 以外と先頭の `-`・`_` を落とす）。空なら `None`。"""
    got = _PROJECT_UNSAFE.sub("", name.lower()).lstrip("-_")
    return got if got else None  # noqa: NDF501 利用者の入力: 使える文字の無い名前は compose の名前を持たない


def translate(path: str, pairs: Mapping[str, str]) -> Optional[str]:
    """`path` を、`path` を含む最も深いキーの値（ホストのパス）へ置き換える。含むキーが無い・値が空（tmpfs など）なら `None`。"""
    key = max((k for k in pairs if within(path, k)), key=len, default=None)
    if key is None or not pairs[key]:
        return None
    rel = posixpath.relpath(path, key)
    return pairs[key] if rel == "." else posixpath.join(pairs[key], rel)


@dataclass(frozen=True)
class Shell:
    """設定のコマンドとコンテナの実行系の起動。"""

    runner: Runner = run_process
    attached: Attached = run_attached
    docker: str = DOCKER

    @classmethod
    def from_env(cls) -> "Shell":
        value = os.environ.get(DOCKER_ENV)
        return cls(docker=value) if value else cls()

    def has_docker(self) -> bool:
        return shutil.which(self.docker) is not None

    def sh(self, command: str, cwd: Path, env: Optional[Mapping[str, str]] = None) -> Completed:
        """設定のコマンドを `sh -c` で打つ。"""
        return self.runner(["sh", "-c", command], cwd, env)

    def docker_run(self, *args: str, env: Optional[Mapping[str, str]] = None, cwd: Optional[Path] = None) -> Completed:
        return self.runner([self.docker, *args], cwd, env)

    def own_mounts(self) -> Optional[dict[str, str]]:
        """自分（開発コンテナ）のマウントの、コンテナの中のパスからホストのパスへの対応。

        ホスト名（既定ではコンテナの ID）で引く。引けなければ `None`（ホストで直接動く・DinD・ホスト名を変えた開発コンテナ）。
        """
        done = self.docker_run("container", "inspect", "--format", "{{json .Mounts}}", socket.gethostname())
        if done.returncode != 0 or not done.stdout.strip():
            return None
        mounts = json.loads(done.stdout)
        if mounts is None:  # マウントが 1 つも無いコンテナ
            return {}
        return {m["Destination"]: m["Source"] if "Source" in m else "" for m in mounts}

    def containers(self, project: str, service: Optional[str] = None) -> list[str]:
        """プロジェクト（とサービス）の動いているコンテナの名前。読めなければ空。"""
        filters = ["--filter", f"label={PROJECT_LABEL}={project}"]
        if service:
            filters += ["--filter", f"label={SERVICE_LABEL}={service}"]
        done = self.docker_run("ps", *filters, "--format", "{{.Names}}")
        return [n for n in done.stdout.split() if n] if done.returncode == 0 else []

    def services(self, project: str) -> list[str]:
        """プロジェクトで動いているサービスの名前（1 回の `docker ps`）。読めなければ空。"""
        done = self.docker_run("ps", "--filter", f"label={PROJECT_LABEL}={project}", "--format", f'{{{{.Label "{SERVICE_LABEL}"}}}}')
        return [n for n in done.stdout.split() if n] if done.returncode == 0 else []

    def _ids(self, *args: str) -> list[str]:
        done = self.docker_run(*args)
        return sorted({n for n in done.stdout.split() if n}) if done.returncode == 0 else []

    def drop_compose(self, tree: Path) -> list[str]:
        """`tree`（とその下）を作業ディレクトリに持つ compose のプロジェクトを、コンテナ・ネットワーク・ボリューム・
        そのプロジェクトで作ったイメージ（compose の既定の名前 `<プロジェクト>-*` か、プロジェクトのラベルを持つもの）まで消す。

        `docker compose run --rm` は起動したサービスしか消さず、`depends_on` で立ったコンテナとネットワーク・ボリューム・
        イメージが残る（#5859）。compose の定義を読まずにラベルで探すので、作業場所の設定が壊れていても消せる。
        同じプロジェクト名のコンテナがほかの作業ディレクトリにもあれば、ほかの人の環境なので消さない。
        返すのは知らせる文（消したプロジェクト・残したプロジェクト）。実行系が無ければ空。"""
        if not self.has_docker():
            return []
        fmt = f'{{{{.Label "{PROJECT_LABEL}"}}}}\t{{{{.Label "{WORKDIR_LABEL}"}}}}'
        listed = self.docker_run("ps", "-a", "--filter", f"label={PROJECT_LABEL}", "--format", fmt)
        if listed.returncode != 0:
            return [f"compose の環境を調べられない（docker ps が失敗した）: {listed.stderr.strip()[-500:]}"]
        roots = {tree.absolute(), tree.resolve()}
        mine: set[str] = set()
        foreign: set[str] = set()
        for line in listed.stdout.splitlines():
            project, _, workdir = line.partition("\t")
            if not project.strip():
                continue
            inside = bool(workdir.strip()) and any(r == Path(workdir.strip()) or r in Path(workdir.strip()).parents for r in roots)
            (mine if inside else foreign).add(project.strip())
        said = [f"compose の環境 {p} はほかの作業ディレクトリのコンテナも持つので残した" for p in sorted(mine & foreign)]
        for project in sorted(mine - foreign):
            label = f"label={PROJECT_LABEL}={project}"
            images = sorted(
                {*self._ids("images", "-q", "--filter", f"reference={project}-*"), *self._ids("images", "-q", "--filter", label)}
            )
            failed = [
                kind
                for kind, ids, remove in (
                    ("コンテナ", self._ids("ps", "-aq", "--filter", label), ("rm", "-f")),
                    ("ネットワーク", self._ids("network", "ls", "-q", "--filter", label), ("network", "rm")),
                    ("ボリューム", self._ids("volume", "ls", "-q", "--filter", label), ("volume", "rm", "-f")),
                    ("イメージ", images, ("rmi", "-f")),
                )
                if ids and self.docker_run(*remove, *ids).returncode != 0
            ]
            said.append(f"compose の環境 {project} を消した" + (f"（{'・'.join(failed)}の削除に失敗した）" if failed else ""))
        return said
