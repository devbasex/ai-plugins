"""`ndf run` の作業場所の `docker compose` のプロジェクト名（#5862）。

作業場所は `.worktrees/run/<番号>` なので、何もしなければプロジェクト名が番号だけになる。Docker のデーモンを共有する
ほかのリポジトリで同じ番号の Issue を流すと、コンテナ・ネットワーク・ボリュームが混ざる。そこで作業場所で打つコマンドと
AI へ、リポジトリごとに違う `COMPOSE_PROJECT_NAME`（`<リポジトリ名>-run-<番号>`）を環境変数で渡す。

優先の順は、リポジトリの決めた名前（作業場所の `.env` の `COMPOSE_PROJECT_NAME`、compose のファイルの最上位の `name:`）、
次にこの名前。リポジトリが決めていれば渡さない（環境変数は `.env` と `name:` より強いため、渡すと上書きしてしまう）。
`ndf run` を起動した環境の `COMPOSE_PROJECT_NAME` は、すべての Issue で同じ値になり混ざるので、この名前で上書きする。
"""

from __future__ import annotations

import re
from pathlib import Path

NAME = "COMPOSE_PROJECT_NAME"
# `docker compose` が既定で読む compose のファイル（作業場所の根）
DEFAULT_FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
_IN_DOTENV = re.compile(rf"^\s*{NAME}\s*=", re.MULTILINE)
_TOP_NAME = re.compile(r"^name\s*:", re.MULTILINE)
# プロジェクト名に使えない文字（小文字の英数字・`-`・`_` 以外）
_INVALID = re.compile(r"[^a-z0-9_-]+")


def project_name(repo: str, number: int) -> str:
    """`<所有者>/<リポジトリ>` の `repo` と Issue の番号から、プロジェクト名 `<リポジトリ名>-run-<番号>`。"""
    name = _INVALID.sub("-", repo.rsplit("/", 1)[-1].lower()).strip("-_")
    return f"{name}-run-{number}" if name else f"run-{number}"


def decided_by_repo(tree: Path) -> bool:
    """作業場所 `tree` のリポジトリが、`.env` か compose のファイルの最上位の `name:` でプロジェクト名を決めているか。"""
    found = [tree / ".env", *(tree / f for f in DEFAULT_FILES)]
    texts = {p.name: p.read_text(encoding="utf-8", errors="replace") for p in found if p.is_file()}
    if _IN_DOTENV.search(texts.pop(".env", "")):
        return True
    return any(_TOP_NAME.search(text) for text in texts.values())


def env(tree: Path, repo: str, number: int) -> dict[str, str]:
    """作業場所 `tree` で打つコマンドと AI へ重ねる環境。リポジトリが名前を決めていれば空。"""
    return {} if decided_by_repo(tree) else {NAME: project_name(repo, number)}
