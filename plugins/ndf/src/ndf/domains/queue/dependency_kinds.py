"""依存の種類（npm・Python・GitHub Actions・イメージ・サブリポジトリ）と、それを書くファイルの表（#7705）。

外部サービスは種類を自分の名前（Renovate のマネージャー・Dependabot のエコシステム）で書くので、ここで 1 つの名前にそろえる。
表に無い名前（terraform など）は、そのままを種類の名前にする。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple, Optional

# 依存の巡回をするかの設定と、計画のリポジトリの項目（`--status` の metrics の repos の項目も同じ名前）
SETTING = "queue.dependencies"
KEY = SETTING.removeprefix("queue.")
NPM, PYTHON, ACTIONS, DOCKER, SUBMODULE = "npm", "python", "github-actions", "docker", "submodule"
# 種類の、人が読む名前
LABELS = {NPM: "npm", PYTHON: "Python", ACTIONS: "GitHub Actions", DOCKER: "イメージ", SUBMODULE: "サブリポジトリ"}


class Format(NamedTuple):
    """依存を書くファイルの形 1 つ。`names` は外部サービスでの名前、`files` は根からのパスに照らす正規表現。"""

    kind: str
    names: frozenset[str]
    files: re.Pattern[str]


FORMATS = (
    Format(
        NPM,
        frozenset({"npm", "npm_and_yarn", "bun"}),
        re.compile(r"(?:^|/)(?:package(?:-lock)?\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?)$"),
    ),
    Format(PYTHON, frozenset({"pep621", "poetry", "uv", "pip", "pypi"}), re.compile(r"(?:^|/)(?:pyproject\.toml|poetry\.lock|uv\.lock)$")),
    Format(PYTHON, frozenset({"pip_requirements", "pip-compile", "pip"}), re.compile(r"(?:^|/)requirements[^/]*\.(?:txt|in)$")),
    Format(PYTHON, frozenset({"pip_setup", "setup-cfg", "pip"}), re.compile(r"(?:^|/)setup\.(?:py|cfg)$")),
    Format(PYTHON, frozenset({"pipenv", "pip"}), re.compile(r"(?:^|/)Pipfile(?:\.lock)?$")),
    Format(
        ACTIONS,
        frozenset({"github-actions", "github_actions"}),
        re.compile(r"^\.github/workflows/[^/]+\.ya?ml$|(?:^|/)action\.ya?ml$"),
    ),
    Format(DOCKER, frozenset({"dockerfile", "docker"}), re.compile(r"(?:^|/)[^/]*[Dd]ockerfile[^/]*$")),
    Format(
        DOCKER,
        frozenset({"docker-compose", "docker_compose", "docker"}),
        re.compile(r"(?:^|/)(?:docker-)?compose[^/]*\.ya?ml$"),
    ),
    # 名前の違いが無い種類。設定を足さないプロジェクトでも、ファイルがあれば受け持つ
    Format("gomod", frozenset({"gomod"}), re.compile(r"(?:^|/)go\.mod$")),
    Format("cargo", frozenset({"cargo"}), re.compile(r"(?:^|/)Cargo\.toml$")),
    Format("bundler", frozenset({"bundler"}), re.compile(r"(?:^|/)Gemfile$")),
    Format("composer", frozenset({"composer"}), re.compile(r"(?:^|/)composer\.json$")),
    Format("maven", frozenset({"maven"}), re.compile(r"(?:^|/)pom\.xml$")),
    Format("gradle", frozenset({"gradle"}), re.compile(r"(?:^|/)(?:build\.gradle(?:\.kts)?|libs\.versions\.toml)$")),
    Format("nuget", frozenset({"nuget"}), re.compile(r"\.csproj$")),
    Format(SUBMODULE, frozenset({"git-submodules", "submodules", "gitsubmodule"}), re.compile(r"^\.gitmodules$")),
)
_KIND_OF = {name: row.kind for row in FORMATS for name in row.names} | {"go_modules": "gomod"}
# 新しいバージョンの検索（`dependency_look`）だけが使う種類と、その担当を決める種類。ファイルのパスでは見分けられないときに使う
SUB_REPOSITORY, IMAGE = "sub-repository", "container-image"
_OWNED_AS = {SUB_REPOSITORY: SUBMODULE, IMAGE: DOCKER}
# npm がインストールした依存の中のファイル
_VENDORED = re.compile(r"(?:^|/)node_modules/")


class File(NamedTuple):
    """依存を書いたファイル。`directory` は Dependabot と同じ書き方（根は `/`）で、GitHub Actions はどのファイルも根とする。"""

    path: str
    kind: str
    names: frozenset[str]

    @property
    def directory(self) -> str:
        folder = "" if self.kind == ACTIONS else self.path.rpartition("/")[0]
        return f"/{folder}"


def dependency_kind(name: str) -> str:
    """外部サービスでの名前 `name` の種類。"""
    plain = name.removeprefix("custom.")
    return _KIND_OF[plain] if plain in _KIND_OF else plain


def branch_kind(ref: str, kinds: Iterable[str]) -> Optional[str]:
    """Dependabot の PR のブランチの名前に入る種類。`kinds` は、表に無い名前の種類（cargo など）も含む、担当を決めた種類。読めなければ None。
    区切りは設定（`pull-request-branch-name.separator`）で `/`・`-`・`_` のどれにもなり、エコシステムの名前も `_` を含むので、名前の表に照らす。"""
    names = sorted({*_KIND_OF, *kinds}, key=len, reverse=True)  # `docker_compose` を `docker` と読まないよう、長い名前から照らす
    found = re.match(rf"dependabot([/_-])({'|'.join(map(re.escape, names))})\1", ref)
    return None if found is None else dependency_kind(found[2])


def dependency_files(paths: Iterable[str]) -> tuple[File, ...]:
    """パスのうち、依存を書いたファイル。"""
    kept = [p for p in paths if not _VENDORED.search(p)]
    return tuple(File(p, row.kind, row.names) for p in kept for row in FORMATS if row.files.search(p))


def owned_kind(kind: str, files: Iterable[str]) -> str:
    """検索で見つけた種類 `kind` の依存の、担当を決める種類。依存を書いたファイル `files` の種類で、サブリポジトリの依存も書いたファイルで決まる。"""
    written = dependency_files(files)
    if written:
        return written[0].kind
    return _OWNED_AS[kind] if kind in _OWNED_AS else kind


def kind_label(kind: str) -> str:
    return LABELS[kind] if kind in LABELS else kind
