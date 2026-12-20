"""負債を複雑さ・重複・量・集中で測り、決めた量を超えたらリファクタリングの Issue を 1 件起票する（`ndf run --release` の最後。#5800）。

開発指針の指針 8（リファクタリングはスプリントごとに行わず、行数の増え方と修正が集中する場所を見てまとめて行う）のきっかけ。
前のバージョンから今のバージョンまでについて、次の 4 つを測る。対象のパスと量は `.ndf/release.json` の `debt`（既定はスキーマの `default`。仮の値）。

- 複雑度が `max_complexity` を超える関数の増え（`codemetrics`。測れなければ理由を載せて進む。#6102）
- 重複の量（同じ `block_lines` 行の塊が 2 か所以上に現れる数。前のバージョンからの増え）
- コードの行数の増減（`git diff --numstat`。テスト・文書・生成物・lock のファイルは `exclude` で外す。重複の数も同じ範囲で数える）
- 変更が集中したファイル（マージした PR のうち、そのファイルを触った PR の数）

行数と集中は起票のきっかけにだけ使い、本文（`contracts/workflow/run/refactoring_issue.md`）は関数を簡単にすることと重複をまとめることを先に促す。
ファイルを分けただけでは、次のバージョンで変更がまた集まるためである。
起票した Issue は次の波で `ndf run` に通す。同じバージョンの Issue が既にあれば作らない。同じユニットの開いた Issue が前のバージョンのものなら、
起票せずにその Issue を最新の測定で書き直す（#6534）。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Optional

from ndf import contracts
from ndf.adapters import git, github
from ndf.core import places
from ndf.domains.release import gather, names_decide, ndf_settings
from ndf.domains.run import codemetrics, refactoring
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.report import causes
from ndf.testing.related import is_test_file

# 前のバージョン（タグ・版上げの PR のマージ）が分からないときの結果。最初のコミットから測ると全体を 1 つのバージョンの増えと数える（#6682）
UNKNOWN_PREV = "前のバージョンが分からないので測らない"
TITLE = refactoring.TITLE_HEAD + " {unit} v{version} までに溜まった複雑さと重複を減らす"
# 本文に並べる場所の数の上限（指標ごと）
TOP = 10
# 重複 1 件で並べる場所の数の上限
SHOWN_PLACES = 5
# 起票の本文の「変更が集中したファイル」の 1 行
_HOT = re.compile(r"^- `(.+?)`: (\d+) 本の PR$", re.MULTILINE)


def titled_version(title: str, unit: str) -> Optional[str]:
    """`title` がユニット `unit` の負債のリファクタリングの Issue の題なら、そのバージョン。違えば None。"""
    head, tail = TITLE.format(unit=unit, version="\n").split("\n")  # 題は改行を持たないので、バージョンの位置の目印にする
    found = re.fullmatch(re.escape(head) + "(.+)" + re.escape(tail), title)
    return None if found is None else found[1]


@dataclass(frozen=True)
class Measured:
    added: int
    removed: int
    hot: list[tuple[str, int]]  # 触った PR の数の多い順のファイルと数
    before: codemetrics.Snapshot  # 前のバージョン
    after: codemetrics.Snapshot  # 今のバージョン
    pulls: tuple[int, ...] = ()  # 範囲にマージした PR

    @property
    def net(self) -> int:
        return self.added - self.removed

    def more_complex(self, over: int) -> list[codemetrics.Function]:
        """今のバージョンで新しく複雑度が `over` を超えた関数。"""
        known = {(f.path, f.name) for f in self.before.complex_functions(over)}
        return [f for f in self.after.complex_functions(over) if (f.path, f.name) not in known]

    def complex_growth(self, over: int) -> int:
        """複雑度が `over` を超える関数の増え。片方のバージョンだけ測れなかったら比べられないので 0。"""
        if self.before.gaps_of("complexity") != self.after.gaps_of("complexity"):
            return 0
        return len(self.after.complex_functions(over)) - len(self.before.complex_functions(over))


def pathspecs(debt: Mapping) -> list[str]:
    return [*debt["paths"], *(f":(exclude,glob){p}" for p in debt["exclude"])]


def numstat(repo_git: git.Git, *args: str) -> list[tuple[int, int]]:
    """`git diff --numstat <args>` の、ファイルごとの追加した行数と削除した行数（バイナリは 0 と 0）。"""
    rows = [r.split("\t", 2) for r in repo_git.run("diff", "--numstat", *args).splitlines()]
    return [(0, 0) if plus == "-" else (int(plus), int(minus)) for plus, minus, _path in rows]


def changed_lines(repo_git: git.Git, since: str, until: str, debt: Mapping) -> tuple[int, int]:
    """`since` から `until` までに追加した行数と削除した行数（バイナリは数えない）。"""
    counted = numstat(repo_git, since, until, "--", *pathspecs(debt))
    return sum(plus for plus, _ in counted), sum(minus for _, minus in counted)


def measure_span(repo_git: git.Git, since: str, until: str, debt: Mapping, production: str, formats: names_decide.NameFormats) -> Measured:
    """`since` から `until` までを測る。"""
    specs = pathspecs(debt)
    added, removed = changed_lines(repo_git, since, until, debt)
    scope = set(git.nul_paths(repo_git.run("diff", "--name-only", "-z", since, until, "--", *specs)))
    commits = gather.included_commits(repo_git, since, until, production, formats)
    touches = Counter(f for files in gather.changed_by_pull(repo_git, commits).values() for f in files if f in scope)
    before, after = (snapshot(repo_git, commit, debt) for commit in (since, until))
    return Measured(added, removed, touches.most_common(), before, after, tuple(commits))


def snapshot(repo_git: git.Git, commit: str, debt: Mapping) -> codemetrics.Snapshot:
    """`commit` の、設定の範囲の指標。"""
    return codemetrics.measure(codemetrics.read_code(repo_git, commit, pathspecs(debt)), int(debt["block_lines"]))


def exceeded(measured: Measured, debt: Mapping) -> list[str]:
    """超えた量を書いた文。超えていなければ空。"""
    out = []
    over = debt["max_complexity"]
    if (more := measured.complex_growth(over)) > debt["max_new_complex"]:
        out.append(f"複雑度 {over} 超の関数が {more:+} 個（上限 {debt['max_new_complex']} 個）")
    grown = len(measured.after.blocks) - len(measured.before.blocks)
    if grown > debt["max_new_duplicates"]:
        out.append(f"重複の塊が {grown:+} 個（上限 {debt['max_new_duplicates']} 個）")
    if measured.net > debt["max_net_lines"]:
        out.append(f"コードの行数が {measured.net:+} 行（上限 {debt['max_net_lines']} 行）")
    hot = [(f, n) for f, n in measured.hot if n > debt["max_touches"]]
    if hot:
        out.append(f"{len(hot)} 個のファイルを {debt['max_touches']} 本より多い PR が触った")
    return out


def refactoring_bugs(hub: github.GitHub, pulls: Sequence[int]) -> list[tuple[int, int]]:
    """`pulls` のうち、リファクタリングの PR が原因だと本文の `Caused-by` に書いた不具合の直しと、その原因の PR。"""
    bodies = hub.nodes(pulls, "pullRequest", "body")
    fixes = [(n, cause) for n, found in bodies.items() for cause in causes(str(found.get("body")))]
    made = hub.nodes({cause for _, cause in fixes}, "pullRequest", "body") if fixes else {}
    return [(n, cause) for n, cause in fixes if refactoring.PR_HEAD in str(made[cause].get("body"))]


def _listed(rows: Iterable[str]) -> str:
    return "\n".join(f"- {r}" for r in rows) or "- 無し"


def body(measured: Measured, reasons: Sequence[str], span: str, debt: Mapping, bugs: Sequence[tuple[int, int]] = ()) -> str:
    """Issue の本文。直す場所（複雑な関数・重複・使われないコード）を名指しし、優先する種類と観点を載せる。"""
    before, after, over = measured.before, measured.after, debt["max_complexity"]
    fresh = measured.more_complex(over)
    functions = [*fresh, *(f for f in after.complex_functions(over) if f not in fresh)][:TOP]
    large = sorted(((n, p) for p, n in after.files.items() if n > debt["max_file_lines"]), reverse=True)
    return contracts.load_text(definition_file("refactoring_issue.md")).format(
        span=span,
        reasons=_listed(reasons),
        measured=refactoring.table(before, after, debt),
        net=f"+{measured.added} / −{measured.removed}（差し引き {measured.net:+}）",
        over=over,
        functions=_listed(
            f"`{f.path}:{f.line}` の `{f.name}`: 複雑度 {f.complexity}・{f.lines} 行{'（このバージョンで超えた）' if f in fresh else ''}"
            for f in functions
        ),
        blocks=_listed(_clone_places(c) for c in after.block_places[:TOP]),
        clones=_listed(_clone_places(c) for c in after.clones[:TOP]),
        copies=_listed(
            f"{c.text}: {'・'.join(f'`{p}`' for p in c.paths[:SHOWN_PLACES])}{' ほか' * (len(c.paths) > SHOWN_PLACES)}"
            for c in after.copies[:TOP]
        ),
        unused=_listed(u.text for u in after.unused[:TOP]),
        large_over=debt["max_file_lines"],
        large=_listed(f"`{p}`: {n} 行" for n, p in large[:TOP]),
        hot=_listed(f"`{f}`: {n} 本の PR" for f, n in measured.hot[:TOP]),
        bugs=_listed(f"#{fixed} が直した不具合（原因は #{cause}）" for fixed, cause in bugs),
        viewpoints="・".join(refactoring.viewpoints()),
        smells="・".join(refactoring.smells()),
        settings=places.file_relpath("release"),
    )


def _clone_places(found: codemetrics.Clone) -> str:
    shown = "・".join(f"`{p}:{start}-{end}`" for p, start, end in found.places[:SHOWN_PLACES])
    more = len(found.places) - SHOWN_PLACES
    return f"{found.lines} 行: {shown}{f' ほか {more} か所' if more > 0 else ''}"


def metrics_note(job: Job) -> str:
    """リファクタリングの PR の本文に載せる、触った範囲と全体の指標の前後。ほかの Issue なら空。測れなくても PR は出し、理由を書く。"""
    issue = job.outside.issue(job.number)
    if not refactoring.is_refactoring(issue["title"]):
        return ""
    try:
        note = _pr_metrics(job, issue["body"])
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、測れなかったと書いて PR を出す
        note = f"測れなかった: {type(exc).__name__}: {exc}"
    return f"{refactoring.PR_HEAD}\n\n{note}\n\n"


def _pr_metrics(job: Job, issue_body: str) -> str:
    repo_git = git.Git(job.tree)
    settings = ndf_settings.load(job.tree).debt
    since = repo_git.merge_base(f"{job.data['remote']}/{job.data['base']}", "HEAD")
    changed = git.nul_paths(repo_git.run("diff", "--name-only", "--no-renames", "-z", since, "HEAD"))
    added, removed = changed_lines(repo_git, since, "HEAD", settings)
    tests = [f for f in changed if is_test_file(f)]
    hot = [f"`{f}`（{n} 本）" for f, n in _HOT.findall(issue_body) if f in changed]
    return "\n".join(
        [
            refactoring.table(snapshot(repo_git, since, settings), snapshot(repo_git, "HEAD", settings), settings, set(changed)),
            "",
            f"- 差し引きの行数（テストを除く）: {added - removed:+}（+{added} / −{removed}）",
            f"- 触ったファイルのうち、起票の測定で変更が集中していたもの: {'・'.join(hot) or '無し'}",
            f"- 足したか変えたテストのファイル: {'・'.join(f'`{t}`' for t in tests) or '無し'}（全体テストの通過はこの PR の CI で見る）",
            "- 後の不具合: この PR を `Caused-by` に書いた直しを、次の測定が数えて起票の本文に載せる",
        ]
    )
