"""環境へ渡すコード: Git が追うファイルと、無視の対象でない新しいファイルだけの一覧と、その tar。

作業場所のフォルダをそのままは渡さない。無視しているファイル（`.env` など）に、本物の秘密の値が入っていることがあるためである。
"""

from __future__ import annotations

import tarfile
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

from ndf.adapters import git_untracked
from ndf.adapters.git import Git


def files(top: Path) -> list[str]:
    """渡すファイルの、作業場所の根からの相対パス。消したがまだコミットしていないファイルは含めない。"""
    git = Git(top)
    paths = [top / rel for rel in sorted({*git_untracked.indexed_files(git), *git_untracked.untracked_files(git)})]
    return [path.relative_to(top).as_posix() for path in paths if path.is_symlink() or path.is_file()]


def _parent_folders(names: Iterable[str]) -> list[str]:
    parents = {parent.as_posix() for name in names for parent in PurePosixPath(name).parents}
    return sorted(parents - {"."})


def pack(out: Path, top: Path, names: Sequence[str], inside: str = "", owner: tuple[int, int] = (0, 0), extra: Sequence[str] = ()) -> None:
    """`names` を、コンテナの中のパス `inside` の下に置く tar にして `out` へ書く。`extra` はオーナーを替えるだけのフォルダ。

    オーナーはイメージの利用者（`owner`）にする。替えないと、root でないアプリが書けずに落ちる。`inside` より上のフォルダは
    イメージのものなので入れない。
    """
    root = inside.strip("/")

    def owned(info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.uid, info.gid, info.uname, info.gname = *owner, "", ""
        return info

    # 組み立ての文脈の初めは `.` にする。docker build は先頭の 512 バイトだけで tar かを見分け、名前の長いファイルが初めだと断る
    folders = [root, *(f"{root}/{folder}" for folder in _parent_folders(names)), *(path.strip("/") for path in extra)] if root else ["."]
    with tarfile.open(out, "w", format=tarfile.GNU_FORMAT) as tar:
        for folder in folders:
            info = tarfile.TarInfo(folder)
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(owned(info))
        for name in names:
            tar.add(top / name, arcname=f"{root}/{name}" if root else name, recursive=False, filter=owned)
