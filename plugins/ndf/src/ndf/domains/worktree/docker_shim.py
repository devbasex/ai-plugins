"""`ndf run` の工程の中で作るコンテナに、どの Issue のものかのラベルを付ける `docker` の差し込み（#6751）。

AI と検査のコマンドが `docker run` で直に作ったコンテナには compose のラベルが無く、片付け（`compose_sweep`）から見えない。そこで工程の
一時領域（`run.scratch`）の `bin/docker` にこの差し込みを置いて PATH の先頭へ足し、`docker run`・`docker create` にラベル `ndf.issue=<番号>` と `ndf.records=<記録の保存先>` を足してから本物の `docker` を打つ。ほかのコマンドはそのまま渡す。
Issue が閉じたらラベルで探して消す（`issue_containers`）。

差し込みは docker を打つたびに起動するので、このモジュールは標準ライブラリと、標準ライブラリだけを読む `testing.weight` だけを読む。
`docker container run` の形にはラベルを足さない。
"""

from __future__ import annotations

import os
import shlex
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Optional

from ndf.testing.weight import DOCKER

ISSUE_LABEL = "ndf.issue"
RECORDS_LABEL = "ndf.records"
SHIM_DIR = "bin"
# docker の全体のオプションのうち値を取るもの（`hooks.guards.env_dump` と同じ。差し込みを軽く保つため、重い guard を読まない）
GLOBAL_VALUES = frozenset("-c --context -H --host --config -l --log-level --tlscacert --tlscert --tlskey".split())
# ラベルを足すサブコマンド
CREATES = frozenset({"run", "create"})


def labels(folder: Path, number: int) -> dict[str, str]:
    """記録の保存先 `folder` の Issue `number` のコンテナに付けるラベル。"""
    return {ISSUE_LABEL: str(number), RECORDS_LABEL: os.path.realpath(folder)}


def labelled(args: Sequence[str], marks: Mapping[str, str]) -> list[str]:
    """docker の引数 `args` がコンテナを作るもの（`run`・`create`）なら、ラベルを足した引数。"""
    out, i = list(args), 0
    while i < len(out) and out[i].startswith("-"):
        i += 2 if out[i] in GLOBAL_VALUES else 1
    if out[i : i + 1] and out[i] in CREATES:
        extra = [x for key, value in marks.items() for x in ("--label", f"{key}={value}")]
        out[i + 1 : i + 1] = extra
    return out


def real_docker(own: Path, path: str) -> Optional[str]:
    """PATH `path` のうち差し込みのディレクトリ `own` を除いた所にある `docker`。無ければ None。"""
    for entry in path.split(os.pathsep):
        if not entry or os.path.realpath(entry) == os.path.realpath(own):
            continue
        found = os.path.join(entry, DOCKER)
        if os.path.isfile(found) and os.access(found, os.X_OK):
            return found
    return None


def write_shim(area: Path, folder: Path, number: int) -> Path:
    """一時領域 `area` の `bin/docker` に差し込みを書き、そのディレクトリを返す。"""
    own = area / SHIM_DIR
    own.mkdir(parents=True, exist_ok=True)
    src = Path(__file__).resolve().parents[3]
    code = (
        f"import sys; sys.path.insert(0, {str(src)!r}); from ndf.domains.worktree import docker_shim; "
        f"sys.exit(docker_shim.main({labels(folder, number)!r}, {str(own)!r}))"
    )
    shim = own / DOCKER
    shim.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -I -c {shlex.quote(code)} "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    return own


def shim_env(area: Path, folder: Path, number: int, environ: Mapping[str, str]) -> dict[str, str]:
    """工程の子の環境へ重ねる PATH（差し込みを先頭に足す）。書けなければ空にし、ラベルを付けずに docker を打たせる。"""
    try:
        own = write_shim(area, folder, number)
    except OSError as exc:  # 差し込みを書けなくても工程は止めない（コンテナが片付けから見えないだけ）
        print(f"docker の差し込みを書けない（{area}: {exc}）。コンテナに Issue のラベルを付けない", file=sys.stderr, flush=True)
        return {}
    rest = environ["PATH"] if "PATH" in environ else os.defpath
    return {"PATH": f"{own}{os.pathsep}{rest}"}


def main(marks: Mapping[str, str], own: str) -> int:
    """差し込みのエントリポイント: ラベルを足して本物の docker に置き換わる。`own` は差し込みのディレクトリ。"""
    real = real_docker(Path(own), os.environ["PATH"] if "PATH" in os.environ else os.defpath)
    if real is None:
        print("docker が PATH に無い", file=sys.stderr, flush=True)
        return 127
    args = labelled(sys.argv[1:], marks)
    os.execv(real, [real, *args])
    return 0  # execv は戻らない
