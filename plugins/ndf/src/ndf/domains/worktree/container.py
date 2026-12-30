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
from ndf.testing.weight import DOCKER as _DEFAULT_DOCKER

# 実行系のコマンドを差し替える環境変数と、その既定
DOCKER_ENV = "NDF_DOCKER_COMMAND"
DOCKER = _DEFAULT_DOCKER
# compose のプロジェクトのラベル
PROJECT_LABEL = "com.docker.compose.project"
SERVICE_LABEL = "com.docker.compose.service"
WORKDIR_LABEL = "com.docker.compose.project.working_dir"
# 実行系の一覧の書式の、コンテナの名前の列
NAMES = "{{.Names}}"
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


def label_column(label: str) -> str:
    """実行系の一覧の書式の、ラベル `label` の値の列。"""
    return f'{{{{.Label "{label}"}}}}'


def in_project(project: str) -> tuple[str, str]:
    """compose のプロジェクトのものだけに絞る、実行系の一覧のコマンドの引数。"""
    return "--filter", f"label={PROJECT_LABEL}={project}"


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
        of_service = ["--filter", f"label={SERVICE_LABEL}={service}"] if service else []
        return self._words("ps", *in_project(project), *of_service, "--format", NAMES)

    def services(self, project: str) -> list[str]:
        """プロジェクトで動いているサービスの名前（1 回の `docker ps`）。読めなければ空。"""
        return self._words("ps", *in_project(project), "--format", label_column(SERVICE_LABEL))

    def _words(self, *args: str) -> list[str]:
        """実行系の一覧のコマンドが返した語。失敗したら空。"""
        done = self.docker_run(*args)
        return done.stdout.split() if done.returncode == 0 else []

    def compose_rows(self, *columns: str) -> Optional[list[list[str]]]:
        """compose のコンテナ（停止済みを含む）ごとの、`docker ps` の書式の列の値。読めなければ `None`。"""
        return self.labelled_rows(PROJECT_LABEL, *columns)

    def labelled_rows(self, label: str, *columns: str) -> Optional[list[list[str]]]:
        """ラベル `label`（`キー` か `キー=値`）を持つコンテナ（停止済みを含む）ごとの、`docker ps` の書式の列の値。読めなければ `None`。"""
        return self._rows(("ps", "-a"), label, columns)

    def network_rows(self, *columns: str) -> Optional[list[list[str]]]:
        """compose のネットワークごとの、`docker network ls` の書式の列の値。読めなければ `None`。"""
        return self._rows(("network", "ls"), PROJECT_LABEL, columns)

    def _rows(self, listing: tuple[str, ...], label: str, columns: tuple[str, ...]) -> Optional[list[list[str]]]:
        """実行系の一覧のコマンド `listing` をラベル `label` で絞った、行ごとの列の値。読めなければ `None`。"""
        done = self.docker_run(*listing, "--filter", f"label={label}", "--format", "\t".join(columns))
        return [line.split("\t") for line in done.stdout.splitlines() if line.strip()] if done.returncode == 0 else None

    def remove_project(self, project: str, *, volumes: bool, images: bool = False) -> list[str]:
        """compose のプロジェクトのコンテナとネットワーク（求められればボリュームとイメージも）をラベルで探して消し、消せなかった種類を返す。"""
        mine = in_project(project)
        targets = [
            ("コンテナ", self._words("ps", "-aq", *mine), ("rm", "-f")),
            ("ネットワーク", self._words("network", "ls", "-q", *mine), ("network", "rm")),
        ]
        if volumes:
            targets.append(("ボリューム", self._words("volume", "ls", "-q", *mine), ("volume", "rm", "-f")))
        if images:
            named = self._words("images", "-q", "--filter", f"reference={project}-*")
            targets.append(("イメージ", [*named, *self._words("images", "-q", *mine)], ("rmi", "-f")))
        return [kind for kind, ids, remove in targets if ids and self.docker_run(*remove, *sorted(set(ids))).returncode != 0]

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
            failed = self.remove_project(project, volumes=True, images=True)
            said.append(f"compose の環境 {project} を消した" + (f"（{'・'.join(failed)}の削除に失敗した）" if failed else ""))
        return said
