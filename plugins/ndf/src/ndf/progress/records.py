"""進捗記録（受け入れ条件 6・3377-9）: 課題の工程表とスプリント PR の「通した工程」を、ステートマシンの終了のマーカーから書き直す。

スプリント PR の「通した工程」には、工程の行の前に対象の Issue・確認の表・実行・モードの行（`core.run_trailer_decide`）を置く
（#4735 の Task 13）。確認の表は、対象の Issue のうち要求仕様書のあるものを PR の書き先 1 件につき 1 回の読み出しで求める。

本文のセクション（見出しから終わりのマーカーまで）だけを書き直すので、何度打っても同じ本文になる。`ndf.progress.run` から
分けた（行数の安全網のため。振る舞いは変えない）。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any, Optional, Protocol

from filelock import Timeout

from ndf import identity
from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHub, GitHubError, client
from ndf.core import branch_strategy, issue_body, requirements_docs, run_trailer_decide
from ndf.core.requirements_decide import RequirementsError, needs_requirements
from ndf.progress import model, requirements_stage, stages
from ndf.progress.settings_roots import settings_root

# 行を終えた状態（`ndf.progress.run.FINISHED` と同じ、コントラクト `workflow/progress.json` のスプリントの行の種類）
FINISHED = model.rules()[("sprint", "finished")].kind

# 進捗記録のセクションの見出しと終わりのマーカー、時刻の表示の時間帯（JST）
ISSUE_SECTION = "## 進行"
PR_SECTION = run_trailer_decide.HEADING
SECTION_END = f"<!-- {identity.FINAL_NAME}:section-end -->"
JST = timezone(timedelta(hours=9))


class View(Protocol):
    """進捗記録が読むステートマシンの中身（`ndf.progress.run.View` が持つ）。"""

    @property
    def rows(self) -> dict[str, model.RowState]: ...

    @property
    def snap(self) -> stages.Snapshot: ...

    def context(self) -> dict[str, Any]: ...

    def input_context(self) -> dict[str, Any]: ...

    def last_pr(self) -> Optional[int]: ...


# 課題と PR の本文の読み書きと、その GitHub の実装（書き換えの関数と同じ場所に置く）
Records = issue_body.BodyStore
GitHubRecords = issue_body.GitHubBodies


def github_records(cwd: Path) -> Records:
    return GitHubRecords(GitHub(Git(cwd).remote_repo(), client()))


def _record_line(name: str, row: Optional[model.RowState]) -> str:
    if row is not None and row.state == FINISHED and row.at is not None:
        return f"- [x] {name} — {row.at.astimezone(JST):%Y-%m-%d %H:%M}"
    if row is not None and row.state in ("disabled", "cancelled"):
        why = f"（{row.reason}）" if row.reason else ""
        return f"- [ ] {name} — {model.label(row.state)}{why}"
    return f"- [ ] {name}"


def issue_section(v: View) -> str:
    """課題の工程表（セクション「進行」の中身）。全工程を並べ、終了のマーカーが付いた行だけにマーカーと時刻を付ける。"""
    rows = v.rows
    lines = [f"モード: {v.snap.mode}", ""] + [_record_line(s.name, rows.get(s.name)) for s in v.snap.stages]
    return "\n".join(lines)


def pr_section(v: View, tables: Sequence[tuple[int, str]]) -> str:
    """スプリント PR の「通した工程」。実行の行（`run_trailer_decide.run_lines`）の後に、終了のマーカーが付いた工程の行だけを並べる。

    実行を指す値は文脈の `run`（旧いステートマシンは ID から導いた値。`View.input_context`）、モードは工程の定義の写しのものである。
    """
    rows = v.rows
    done = [_record_line(s.name, rows[s.name]) for s in v.snap.stages if s.name in rows and rows[s.name].state == FINISHED]
    ctx = v.input_context()
    head = run_trailer_decide.run_lines([int(n) for n in ctx["issues"]], tables, str(ctx[requirements_stage.RUN]), v.snap.mode)
    return "\n\n".join([head, *(["\n".join(line.replace("- [x] ", "- ", 1) for line in done)] if done else [])])


def _place(cwd: Path) -> dict[str, Any]:
    """`requirements_docs.lookup` の読む場所（`git` を除く）。起点は設定のスプリントの PR のマージ先。"""
    root = settings_root(cwd)
    git = Git(root)
    remote = git.main_and_remote()[1]
    return {"root": root, "repo": git.remote_repo(remote), "base": branch_strategy.load(root).pr_target("sprint"), "remote": remote}


def pr_tables(v: View, cwd: Path) -> list[tuple[int, str]]:
    """「通した工程」の確認の表: 対象の Issue のうち要求仕様書のあるものと、そのパス（番号の順）。テストが差し替える。

    `legacy-refactor` は要求仕様書を持たないので、何も読まずに空。読めなければ `RequirementsError`・`GitError`・
    `branch_strategy.StrategyError` をそのまま上げる（呼び手が PR の書き先の誤りに載せる）。
    """
    if not needs_requirements(v.snap.mode):
        return []
    place = _place(cwd)
    found = requirements_docs.lookup(sorted(int(n) for n in v.context()["issues"]), git=Git(place["root"]), **place)
    return [(issue, doc.path) for issue, doc in sorted(found.docs.items())]


def replace_section(body: str, heading: str, content: str) -> str:
    """本文のセクション（見出しから終わりのマーカーまで）を書き直す。無ければ末尾へ足す。何度打っても同じ本文になる。"""
    block = f"{heading}\n\n{content}\n{SECTION_END}\n"
    pattern = re.compile(rf"^{re.escape(heading)}\n.*?^{re.escape(SECTION_END)}\n?", re.MULTILINE | re.DOTALL)
    if pattern.search(body):
        return pattern.sub(lambda _m: block, body, count=1)
    return f"{body.rstrip(chr(10))}\n\n{block}" if body.strip() else block


def _targets(v: View, cwd: Path) -> tuple[list[tuple[str, int, str, str]], list["SyncFailure"]]:
    """書き先ごとの（種類・番号・見出し・中身）と、中身を作れなかった書き先の誤り。"""
    ctx = v.context()
    out = [("issue", int(n), ISSUE_SECTION, issue_section(v)) for n in ctx["issues"]]
    # 開き直しで文脈から `pr` が外れても、前に記録した PR の欄を書き直す
    pr = ctx["pr"] if "pr" in ctx else v.last_pr()
    if pr is None:
        return out, []
    try:
        out.append(("pr", int(pr), PR_SECTION, pr_section(v, pr_tables(v, cwd))))
    except (RequirementsError, GitError, branch_strategy.StrategyError) as exc:
        why = (
            exc.detail if isinstance(exc, RequirementsError) else exc.reason if isinstance(exc, branch_strategy.StrategyError) else str(exc)
        )
        return out, [SyncFailure("pr", int(pr), "Git", 0, why)]
    return out, []


@dataclass(frozen=True)
class SyncFailure:
    """書けなかった進捗記録。`target`・`number` は保存先（保存先を作れなければ None）、`source` は失敗した接続先、
    `status` は HTTP の状態（無ければ 0）。`detail` は例外の文で、GitHub の応答本文を含むので保存しない（`stored`）。
    """

    target: Optional[str]
    number: Optional[int]
    source: str
    status: int
    detail: str

    def __str__(self) -> str:
        return f"{_where(self.target, self.number)}進捗記録を書けない: {self.detail}"

    def stored(self) -> dict[str, Any]:
        """進捗の DB に残してよい値（対象の種別・番号と失敗の分類）。"""
        return {"target": self.target, "number": self.number, "source": self.source, "status": self.status}


def _where(target: Optional[str], number: Optional[int]) -> str:
    return f"{target} #{number} の" if target is not None else ""


def failure_summary(stored: Mapping[str, Any]) -> str:
    """残した値（`SyncFailure.stored`）から組む、書けなかったことの文。"""
    http = f"。HTTP {stored['status']}" if stored["status"] else ""
    return f"{_where(stored['target'], stored['number'])}進捗記録を書けない（{stored['source']} の失敗{http}）"


def _sync_failure(exc: Exception, target: Optional[str] = None, number: Optional[int] = None) -> SyncFailure:
    source = "GitHub" if isinstance(exc, GitHubError) else "Git"
    return SyncFailure(target, number, source, getattr(exc, "status", 0), str(exc))


def sync_records(v: View, cwd: Path, make: Callable[[Path], Records]) -> tuple[list[dict[str, Any]], list[SyncFailure]]:
    """課題と PR の本文の進捗のセクションを、ステートマシンの終了のマーカーから書き直す。書けなかった保存先は誤りに載せる。

    `make` は保存先を作る（`run.Env.records`）。
    """
    try:
        records = make(cwd)
    except (GitError, GitHubError) as exc:
        return [], [_sync_failure(exc)]
    items: list[dict[str, Any]] = []
    targets, errors = _targets(v, cwd)
    locks = issue_body.BodyLocks(cwd)
    for kind, number, heading, content in targets:
        try:
            got = issue_body.rewrite(records, locks, number, partial(replace_section, heading=heading, content=content))
            items.append({"kind": kind, "number": number, "changed": got.wrote})
        except (GitError, GitHubError, Timeout, issue_body.LockError) as exc:
            errors.append(_sync_failure(exc, kind, number))
    return items, errors
