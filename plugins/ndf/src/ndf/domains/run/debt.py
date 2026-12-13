"""負債を量と集中で測り、決めた量を超えたらリファクタリングの Issue を 1 件起票する（`ndf run --release` の最後。#5800）。

開発指針の指針 8（リファクタリングはスプリントごとに行わず、行数の増え方と修正が集中する場所を見てまとめて行う）のきっかけ。
前のバージョンから今のバージョンまでについて、次の 3 つを測る。対象のパスと量は `.ndf/release.json` の `debt`（既定はスキーマの `default`。仮の値）。

- コードの行数の増減（`git diff --numstat`。テストと文書は `exclude` で外す）
- 変更が集中したファイル（マージした PR のうち、そのファイルを触った PR の数）
- 重複の量（同じ `block_lines` 行の塊が 2 か所以上に現れる数。前のバージョンからの増え）

起票した Issue は次の波で `ndf run` に通す。同じバージョンの Issue が既にあれば作らない。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ndf.adapters import git, github
from ndf.core import places
from ndf.domains.release import gather, names_decide

TITLE = "リファクタリング: {unit} v{version} までに溜まった量と集中を返す"


@dataclass(frozen=True)
class Measured:
    added: int
    removed: int
    hot: list[tuple[str, int]]  # 触った PR の数の多い順のファイルと数
    duplicates: int  # 今のバージョンの重複の塊の数
    duplicates_before: int  # 前のバージョンの重複の塊の数

    @property
    def net(self) -> int:
        return self.added - self.removed


def pathspecs(debt: Mapping) -> list[str]:
    return [*debt["paths"], *(f":(exclude,glob){p}" for p in debt["exclude"])]


def measure_span(repo_git: git.Git, since: str, until: str, debt: Mapping, production: str, formats: names_decide.NameFormats) -> Measured:
    """`since` から `until` までを測る。"""
    specs = pathspecs(debt)
    added = removed = 0
    for row in repo_git.run("diff", "--numstat", since, until, "--", *specs).splitlines():
        plus, minus, _path = row.split("\t", 2)
        if plus != "-":  # バイナリは数えない
            added, removed = added + int(plus), removed + int(minus)
    scope = set(git.nul_paths(repo_git.run("diff", "--name-only", "-z", since, until, "--", *specs)))
    commits = gather.included_commits(repo_git, since, until, production, formats)
    touches = Counter(f for files in gather.changed_by_pull(repo_git, commits).values() for f in files if f in scope)
    blocks = int(debt["block_lines"])
    return Measured(
        added,
        removed,
        touches.most_common(),
        repeated_blocks(repo_git, until, specs, blocks),
        repeated_blocks(repo_git, since, specs, blocks),
    )


def repeated_blocks(repo_git: git.Git, commit: str, specs: Sequence[str], size: int) -> int:
    """`commit` の対象のファイルで、空行を除いて続く `size` 行の塊のうち、2 か所以上に現れるものの数。"""
    done = repo_git.attempt("grep", "-I", "--null", "-e", "", commit, "--", *specs)  # 1 回の起動で全ファイルの行を読む
    files: dict[str, list[str]] = {}
    for row in done.stdout.splitlines():
        path, _sep, text = row.partition("\0")
        if text.strip():
            files.setdefault(path, []).append(text.strip())
    seen = Counter(tuple(lines[i : i + size]) for lines in files.values() for i in range(len(lines) - size + 1))
    return sum(1 for n in seen.values() if n > 1)


def exceeded(measured: Measured, debt: Mapping) -> list[str]:
    """超えた量を書いた文。超えていなければ空。"""
    out = []
    if measured.net > debt["max_net_lines"]:
        out.append(f"コードの行数が {measured.net:+} 行（上限 {debt['max_net_lines']} 行）")
    hot = [(f, n) for f, n in measured.hot if n > debt["max_touches"]]
    if hot:
        out.append(f"{len(hot)} 個のファイルを {debt['max_touches']} 本より多い PR が触った")
    grown = measured.duplicates - measured.duplicates_before
    if grown > debt["max_new_duplicates"]:
        out.append(f"重複の塊が {grown:+} 個（上限 {debt['max_new_duplicates']} 個）")
    return out


def body(measured: Measured, reasons: Sequence[str], span: str) -> str:
    hot = [f"- `{f}`: {n} 本の PR" for f, n in measured.hot[:10]] or ["- 無し"]
    return "\n".join(
        [
            f"`ndf run --release` が {span} を測り、決めた量を超えた。まとめてリファクタリングする（開発指針の指針 8）。",
            "",
            "## 超えた量",
            *(f"- {r}" for r in reasons),
            "",
            "## 測った値",
            f"- コードの行数: +{measured.added} / −{measured.removed}（差し引き {measured.net:+}）",
            f"- 重複の塊: {measured.duplicates_before} → {measured.duplicates} 個",
            "",
            "## 変更が集中したファイル",
            *hot,
            "",
            "振る舞いを変えずに構造だけを直す。構造を変える前に、触る所の今の振る舞いをそのまま確かめる現状固定テストを先に足す。",
            f"測る範囲と量は `{places.file_relpath('release')}` の `debt` で変えられる。",
        ]
    )


def file_issue(hub: github.GitHub, title: str, text: str, after: str) -> str:
    """`title` の Issue を作り、URL を返す。`after`（ISO 8601）より後に更新された Issue に同じ題があれば作らずにその URL。"""
    for found in hub.pages(f"/repos/{hub.repo}/issues", {"state": "all", "since": after}):
        if found.get("title") == title:
            return str(found["html_url"])
    return str(hub.rest("POST", f"/repos/{hub.repo}/issues", {"title": title, "body": text})["html_url"])
