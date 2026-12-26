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
起票せずにその Issue を最新の測定で書き直す（#6534）。書き直しても、起票した時の値は本文の表に引き継ぐ（#7269）。

版上げのほかに `ndf supervisor` の巡回も同じ物差しで測る（#6685）。どちらの契機も、測ったコミットと時刻を測りの記録（`RECORD`）に残し、
巡回は前に測ったコミットから続けて比べる。前からある負債は、リポジトリの全体の今の値を上限と比べる全体の測り（`debt_audit`。#6153）が起票する。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import git, github
from ndf.core import places
from ndf.core.json_files import write_json
from ndf.domains.release import gather, names_decide, ndf_settings
from ndf.domains.run import codemetrics, debt_places, lock, refactoring
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.report import causes
from ndf.testing.related import is_test_file

if TYPE_CHECKING:
    from ndf.domains.run.trackers import Tracker

# 前のバージョン（タグ・版上げの PR のマージ）が分からないときの結果。最初のコミットから測ると全体を 1 つのバージョンの増えと数える（#6682）
UNKNOWN_PREV = "前のバージョンが分からないので測らない"
TITLE = refactoring.TITLE_HEAD + " {unit} v{version} までに溜まった複雑さと重複を減らす"
# 巡回の測りの題（バージョンでなく、ベースブランチと測った先頭のコミットの 12 桁で書く。#6685）
PATROL_TITLE = refactoring.TITLE_HEAD + " {branch} {head} までに溜まった複雑さと重複を減らす"
# 全体の測りの題（#6153）
AUDIT_TITLE = refactoring.TITLE_HEAD + " {branch} {head} の全体で上限を超えた所を減らす"
# 測りの記録（`ndf run` の記録の保存先の中。リポジトリごとに 1 つ）と、契機
RECORD = "debt.json"
# 計画が書き、版上げの後の測定が読む、サブリポジトリの負債を測るかの決まりのファイル
RULE = "debt-rule.json"
RELEASED, PATROLLED = "release", "patrol"
# 触った範囲で悪くした指標を直す工程へ渡したことの、`ndf run` の記録のキー（値は渡した文）
WORSENED = "worsened"
# 本文に並べる場所の数の上限（指標ごと）
TOP = 10
# 起票の本文の「変更が集中したファイル」の 1 行
_HOT = re.compile(r"^- `(.+?)`: (\d+) 本の PR$", re.MULTILINE)


# 題の形の欄ごとの字（無い欄は空白を含まない字）
_FIELDS, _WORD = {"version": r".+?", "head": r"[0-9a-f]{7,40}"}, r"\S+"


def _fullmatch(form: str, title: str, **fields: str) -> Optional[re.Match[str]]:
    """題の形 `form` の `{名前}` を、`fields` の値か欄の字（`_FIELDS`）にして `title` に全体一致させる。"""
    parts = re.split(r"\{(\w+)\}", form)
    pattern = "".join(
        re.escape(p) if i % 2 == 0 else re.escape(fields[p]) if p in fields else f"(?P<{p}>{_FIELDS[p] if p in _FIELDS else _WORD})"
        for i, p in enumerate(parts)
    )
    return re.fullmatch(pattern, title)


def measured_label(title: str, unit: Optional[str] = None) -> Optional[str]:
    """`title` が負債のリファクタリングの Issue の題なら、測った所の名前（版上げの題は `v<バージョン>`、巡回と全体の測りの題は `<ブランチ> <コミット>`）。
    `unit` を渡せば版上げの題はそのユニットのものだけ。違えば None（#6685）。"""
    released = _fullmatch(TITLE, title, **({"unit": unit} if unit is not None else {}))
    if released is not None:
        return f"v{released['version']}"
    patrolled = _fullmatch(PATROL_TITLE, title) or _fullmatch(AUDIT_TITLE, title)
    return None if patrolled is None else f"{patrolled['branch']} {patrolled['head']}"


def only_issues(rows: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Issue と PR の一覧 `rows` のうち、Issue だけ。"""
    return [row for row in rows if "pull_request" not in row]


def latest_open(rows: Iterable[Mapping[str, Any]], unit: Optional[str] = None) -> Optional[Mapping[str, Any]]:
    """開いている Issue と PR の一覧 `rows` のうち、負債のリファクタリングの Issue（`measured_label`）で番号の最も大きいもの。無ければ None。"""
    found = [row for row in only_issues(rows) if measured_label(str(row["title"]), unit) is not None]
    return max(found, key=lambda row: int(row["number"]), default=None)


def read_measured(folder: Path) -> Optional[dict[str, Any]]:
    """測りの記録（測ったコミット `commit`・時刻 `at`・契機 `trigger`・起票か追記した Issue `issue`）。まだ測っていなければ None。"""
    path = folder / RECORD
    return dict(json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else None


def write_measured(folder: Path, commit: str, trigger: str, issue: str, at: Optional[str] = None) -> None:
    """測った `commit` を、時刻 `at`（無ければ今）と契機と Issue（無ければ空）とともに測りの記録に残す（次の測りの起点）。"""
    folder.mkdir(parents=True, exist_ok=True)
    row = {"commit": commit, "at": at or datetime.now(timezone.utc).isoformat(timespec="seconds"), "trigger": trigger, "issue": issue}
    (folder / RECORD).write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")


def touch_measured(folder: Path) -> None:
    """コードが変わらず測らなかったとき、記録の時刻だけを今にする（起点のコミットは進めない）。"""
    found = read_measured(folder)
    if found is not None:
        write_measured(folder, str(found["commit"]), str(found["trigger"]), str(found["issue"]))


def write_rule(folder: Path, measured: Optional[bool]) -> None:
    """メインリポジトリの設定（`queue.sub_patrols`）で決まる、このサブリポジトリの負債を測るかを残す。その設定で決めない（None）なら消す（#7270）。"""
    if measured is None:
        (folder / RULE).unlink(missing_ok=True)
        return
    write_json(folder / RULE, {"measured": measured})


def read_rule(folder: Path) -> Optional[bool]:
    """`write_rule` が残した、負債を測るか。メインリポジトリの設定で決めないなら None。"""
    path = folder / RULE
    return bool(json.loads(path.read_text(encoding="utf-8"))["measured"]) if path.is_file() else None


def running_by_lock(repo_git: git.Git, remote: str) -> Callable[[int], bool]:
    """Issue の番号を `ndf run` が流している最中か（期限の切れていないロックがある）を返す関数。ロックは初めて聞かれたときに 1 回読む。"""
    found: list[dict[int, lock.Lock]] = []

    def running(number: int) -> bool:
        if not found:
            found.append(lock.read_locks(repo_git, remote))
        held = found[0].get(number)
        return held is not None and not held.expired(datetime.now(timezone.utc))

    return running


class Rewrite(NamedTuple):
    """開いている負債の Issue を書き直す、今回の測りの題と本文と、書き直したことのコメントに添える文。"""

    title: str
    text: str
    detail: str = ""


def rewrite_open(filed: Tracker, row: Mapping[str, Any], new: Rewrite, running: Callable[[int], bool]) -> str:
    """開いている負債の Issue `row` を今回の測り `new` で書き直し、どの測りから書き直したかをコメントに残す（`new.detail` があれば添える）。
    `ndf run` が流している最中（`running`）か、受け持つ所を決めて起票した全体の測りの Issue（#6153）なら、本文は書き直さず、測りをコメントに足すだけにする（#6534）。
    どちらも、今回の本文の表には `row` の本文の起票した時の値を引き継ぐ（#7269）。同じ題なら何もしない。Issue の URL を返す。"""
    number, before, label = int(row["number"]), measured_label(str(row["title"])), measured_label(new.title)
    text = refactoring.carry_filed(row["body"], new.text)
    if row["title"] != new.title:
        if _fullmatch(AUDIT_TITLE, str(row["title"])) is not None:
            filed.comment(number, f"{label} の測定（全体の測りの Issue なので本文は変えない）\n\n{new.detail or text}")
        elif running(number):
            filed.comment(number, f"{label} の測定（流している最中なので本文は {before} のまま）\n\n{text}")
        else:
            filed.refile(number, new.title, text)
            filed.comment(number, f"{before} の測定を {label} の測定へ書き直した" + (f"\n\n{new.detail}" if new.detail else ""))
    return str(row["html_url"])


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
    return stat_rows(repo_git.run("diff", "--numstat", *args).splitlines())


def stat_rows(lines: Iterable[str]) -> list[tuple[int, int]]:
    """git の `--numstat` の行 `lines` の、追加した行数と削除した行数（バイナリは 0 と 0）。"""
    rows = [r.split("\t", 2) for r in lines]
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
    over = debt[refactoring.MAX_COMPLEXITY]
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


def bullets(rows: Iterable[str]) -> str:
    """箇条書き。空なら「無し」。"""
    return "\n".join(f"- {r}" for r in rows) or "- 無し"


def body(
    measured: Measured,
    reasons: Sequence[str],
    span: str,
    debt: Mapping,
    bugs: Sequence[tuple[int, int]] = (),
    stopped: Collection[str] = (),
) -> str:
    """Issue の本文。直す場所（複雑な関数・重複・使われないコード）を名指しし、優先する種類と観点を載せる。全体の測りが起票をやめた所 `stopped` は名指ししない。"""
    before, over = measured.before, debt[refactoring.MAX_COMPLEXITY]
    after = debt_places.without_places(measured.after, stopped)
    fresh = [f for f in measured.more_complex(over) if f in after.functions]
    functions = [*fresh, *(f for f in after.complex_functions(over) if f not in fresh)][:TOP]
    large = sorted(((n, p) for p, n in after.files.items() if n > debt["max_file_lines"]), reverse=True)
    return contracts.load_text(definition_file("refactoring_issue.md")).format(
        span=span,
        reasons=bullets(reasons),
        measured=refactoring.growth_table(before, measured.after, debt),
        net=f"+{measured.added} / −{measured.removed}（差し引き {measured.net:+}）",
        over=over,
        functions=bullets(
            f"`{f.path}:{f.line}` の `{f.name}`: 複雑度 {f.complexity}・{f.lines} 行{'（このバージョンで超えた）' if f in fresh else ''}"
            for f in functions
        ),
        blocks=bullets(debt_places.clone_text(c) for c in after.block_places[:TOP]),
        clones=bullets(debt_places.clone_text(c) for c in after.clones[:TOP]),
        copies=bullets(
            f"{c.text}: {'・'.join(f'`{p}`' for p in c.paths[: debt_places.SHOWN_PLACES])}{' ほか' * (len(c.paths) > debt_places.SHOWN_PLACES)}"
            for c in after.copies[:TOP]
        ),
        unused=bullets(u.text for u in after.unused[:TOP]),
        large_over=debt["max_file_lines"],
        large=bullets(f"`{p}`: {n} 行" for n, p in large[:TOP]),
        hot=bullets(f"`{f}`: {n} 本の PR" for f, n in measured.hot[:TOP]),
        bugs=bullets(f"#{fixed} が直した不具合（原因は #{cause}）" for fixed, cause in bugs),
        viewpoints="・".join(refactoring.viewpoints()),
        smells="・".join(refactoring.smells()),
        settings=places.file_relpath("release"),
    )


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


class _PullSpan(NamedTuple):
    """PR の前後の指標と、触ったファイル。"""

    since: str
    changed: list[str]
    before: codemetrics.Snapshot
    after: codemetrics.Snapshot


def _measure_pull(job: Job, repo_git: git.Git, until: str, debt: Mapping) -> _PullSpan:
    """マージ先と分かれた所から `until`（コミットか木）までの指標。"""
    since = repo_git.merge_base(f"{job.data['remote']}/{job.data['base']}", "HEAD")
    changed = git.nul_paths(repo_git.run("diff", "--name-only", "--no-renames", "-z", since, until))
    return _PullSpan(since, changed, snapshot(repo_git, since, debt), snapshot(repo_git, until, debt))


def worsened_logs(job: Job) -> list[str]:
    """リファクタリングの Issue で、触った範囲の指標を悪くしていれば、直す工程へ渡す文 1 つ（検査の工程が、変更をすべて index に入れてから呼ぶ。#6153）。

    直させるのは 1 回だけで、残った分は PR の本文に載せる。抽出で必ず増える行数のように、直しきれない値で止めないためである。"""
    if WORSENED in job.data or not refactoring.is_refactoring(job.outside.issue(job.number)["title"]):
        return []
    try:
        settings, repo_git = ndf_settings.load(job.tree).debt, git.Git(job.tree)
        span = _measure_pull(job, repo_git, repo_git.run("write-tree").strip(), settings)
        found = refactoring.worsened(span.before, span.after, settings, set(span.changed))
    except Exception as exc:  # noqa: BLE001 外部コマンド: 測れなくても検査は落とさない。PR の本文にも測れない理由が載る
        job.say(f"触った範囲の指標を測れない: {type(exc).__name__}: {exc}")
        return []
    if not found:
        return []
    job.save(**{WORSENED: found})
    return ["## 触った範囲で悪くした指標（リファクタリングの前より悪い。前の値まで戻す）\n" + bullets(found)]


def _pr_metrics(job: Job, issue_body: str) -> str:
    repo_git = git.Git(job.tree)
    settings = ndf_settings.load(job.tree).debt
    span = _measure_pull(job, repo_git, "HEAD", settings)
    added, removed = changed_lines(repo_git, span.since, "HEAD", settings)
    touched = set(span.changed)
    tests = [f for f in span.changed if is_test_file(f)]
    hot = [f"`{f}`（{n} 本）" for f, n in _HOT.findall(issue_body) if f in touched]
    return "\n".join(
        [
            refactoring.table(span.before, span.after, settings, touched),
            "",
            f"- 触った範囲で悪くした指標: {'・'.join(refactoring.worsened(span.before, span.after, settings, touched)) or '無し'}",
            f"- 差し引きの行数（テストを除く）: {added - removed:+}（+{added} / −{removed}）",
            f"- 触ったファイルのうち、起票の測定で変更が集中していたもの: {'・'.join(hot) or '無し'}",
            f"- 足したか変えたテストのファイル: {'・'.join(f'`{t}`' for t in tests) or '無し'}（全体テストの通過はこの PR の CI で見る）",
            "- 後の不具合: この PR を `Caused-by` に書いた直しを、次の測定が数えて起票の本文に載せる",
        ]
    )
