"""根の `scripts/` が外部パッケージを使うための 1 か所（docs/plugin-development-guide.md の「根の scripts/ の依存」）。

依存はリポジトリの根の `pyproject.toml`（`[project.optional-dependencies]`）と `uv.lock` で解決する（docs/plugin-development-guide.md の「根の scripts/ の依存」）。
エントリポイントは外部パッケージの import より前に呼ぶ。

    sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
    from ndf_wrappers import require
    require("md", "versions")   # 2 つ以上のグループは 1 回で渡す（docs/plugin-development-guide.md の「根の scripts/ の依存」）
    import md, versions

`python3 scripts/<名前>.py` で起動したときは、根の uv の環境（`<根>/.venv`）へ 1 回だけ起動し直す。
全体テスト（`uv run --frozen --project . --all-extras pytest`）の中では、そのまま戻る。

uv が無ければ、plugins/ndf/bin/ndf と同じに最新の uv を同じ置き場（`<キャッシュのホーム>/ndf/uv/latest`）へ入れてから続ける
（setup-uv を持たない CI のジョブもこれで動く）。最新を入れられなければ手元の uv で続け、手元にも無ければ終了コード 69 で止まる。

10 系はこの仕事をプラグインの `scripts/lib/deps.py` に任せていた。11.0.0 の入れ替え（#3304）でその置き場が
無くなったため、根の scripts が要る分（グループの表・uv の用意・起動し直し）だけをここへ移した。
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# 根の pyproject.toml の [project.optional-dependencies] と同じグループ。値はグループが入ったかを見る import の名前
GROUPS = {
    "github": ["githubkit"],
    "md": ["markdown_it", "mdit_py_plugins"],
    "mdtable": ["tabulate"],
    "schema": ["pydantic"],
    "jsonschema": ["jsonschema"],
    "procs": ["psutil"],
    "locks": ["filelock"],
    "shparse": ["tree_sitter", "tree_sitter_bash"],
    "versions": ["semver"],
    "bump": ["bumpversion"],
    "pathmatch": ["pathspec"],
    "textparse": ["unidiff", "pygments"],
    "yamlio": ["ruamel.yaml"],
    "waits": ["tenacity"],
    "notify": ["slack_sdk", "dotenv", "httpx"],
    "terminal": ["ptyprocess"],
    "durable": ["dbos", "filelock"],
}
# 起動し直した回の印（値は起動し直したスクリプトのパス）
REEXEC_ENV = "NDF_ROOT_DEPS_REEXEC"
# 依存が欠けて止まるときの終了コード（10 系の deps の EXIT_DEPS_MISSING と同じ値）
EXIT_DEPS_MISSING = 69
# 入れた uv を最新へ入れ直すまでの秒（plugins/ndf/bin/ndf と同じ 1 日。#6507）
UV_REFRESH_SECONDS = 24 * 60 * 60


def _stop(msg: str) -> None:
    print(f"❌ [root deps] {msg}", file=sys.stderr)
    sys.exit(EXIT_DEPS_MISSING)


def _uv_dir() -> Path:
    cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache) / "ndf" / "uv" / "latest"


def _install_latest_uv(target: Path) -> bool:
    """最新の uv を `target` へ入れる（バージョンを固定しない。#6507）。入れられなければ偽。

    配布元はインストーラの要約値も署名も出していないので、インストーラそのものは確かめない。インストーラは各アーカイブの
    sha256 を持ち、展開の前に検証する。
    """
    if not shutil.which("curl"):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    # 呼ぶごとの一時ディレクトリで取得と導入を行い、できた uv を名前の変更で置く（同時の起動で互いを壊さない）
    with tempfile.TemporaryDirectory(dir=target.parent.parent, prefix=".install.") as work:
        installer = Path(work) / "install.sh"
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "check": False}
        fetch = ["curl", "-LsSf", "--max-time", "60", "https://astral.sh/uv/install.sh", "-o", str(installer)]
        if subprocess.run(fetch, **quiet).returncode != 0 or not installer.is_file():
            return False
        bin_dir = Path(work) / "bin"
        env = dict(os.environ, UV_UNMANAGED_INSTALL=str(bin_dir))
        subprocess.run(["sh", str(installer)], env=env, **quiet)
        if not (bin_dir / "uv").is_file():
            return False
        os.replace(bin_dir / "uv", target)
    target.touch()
    return True


def ensure_uv() -> str | None:
    """PATH の uv か、置き場に入れた uv のパス。

    置き場の uv が無いか 1 日より古ければ最新を入れる。入れられなければ手元の uv で続け（次は 1 日後に試す）、
    手元にも無ければ None。
    """
    found = shutil.which("uv")
    if found:
        return found
    target = _uv_dir() / "uv"
    have = target.is_file() and os.access(target, os.X_OK)
    if have and time.time() - target.stat().st_mtime <= UV_REFRESH_SECONDS:
        return str(target)
    print(f"[root deps] 最新の uv を {target.parent} へ入れる", file=sys.stderr)
    if _install_latest_uv(target):
        return str(target)
    if not have:
        return None
    target.touch()
    print("[root deps] 最新の uv を入れられないので、手元の uv で続ける", file=sys.stderr)
    return str(target)


def importable(group: str) -> bool:
    """グループのパッケージがすべて import できるか（`ruamel.yaml` のような点の入った名前は親が無ければ偽）。"""
    try:
        return all(importlib.util.find_spec(m) is not None for m in GROUPS[group])
    except ModuleNotFoundError:
        return False


def require(group: str, *more: str) -> None:
    """渡したグループのパッケージが import できる環境で動いていることを保証する。できなければ、足りないグループを
    すべて `--extra` に並べた根の uv の環境で 1 回だけ起動し直す。"""
    groups = list(dict.fromkeys((group, *more)))
    unknown = [g for g in groups if g not in GROUPS]
    if unknown:
        raise ValueError(f"外部パッケージのグループに無い: {', '.join(unknown)}（{' / '.join(GROUPS)}）")
    missing = [g for g in groups if not importable(g)]
    script = str(Path(sys.argv[0]).resolve())
    if not missing:
        # 起動し直した印は子のプロセス（別のグループを要るエントリポイント）へ継がせない
        os.environ.pop(REEXEC_ENV, None)
        return
    if os.environ.get(REEXEC_ENV) == script:
        _stop(f"uv の環境へ起動し直したが {' / '.join(missing)} を import できない。{REPO / 'uv.lock'} に載っているかを見る")
    uv = ensure_uv()
    if not uv:
        _stop(
            f"uv が無く、最新の uv を {_uv_dir()} へ入れられない（curl とネットワークを確かめる）。https://docs.astral.sh/uv/ の手順で入れてから打ち直す"
        )
    extras = [x for g in groups for x in ("--extra", g)]
    env = dict(os.environ, **{REEXEC_ENV: script, "UV_PROJECT_ENVIRONMENT": str(REPO / ".venv")})
    argv = [uv, "run", "--quiet", "--frozen", "--project", str(REPO), *extras, "python", script, *sys.argv[1:]]
    os.execve(uv, argv, env)
