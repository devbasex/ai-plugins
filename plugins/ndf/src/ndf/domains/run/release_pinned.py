"""版上げの PR を作らない形（`release.tags_commit`・`release._release_stable`）で、出すコミットを決めて確かめる（#7020・#7451）。

- 必須のチェックの読み方（`required_reader`）と、まだ出さない変更の 1 行（`unreleased_note`）は、2 つの形が使う
- ほかは、stable と dev のチャンネルを持つ形の、候補の選び方・急ぎの直しのブランチの用意・承認の材料。出せなければ
  `ReleaseError` で止まる
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git
from ndf.contracts import limits
from ndf.domains.project import measure_ci
from ndf.domains.release import gather, names_decide
from ndf.domains.run import release_channel, release_ci
from ndf.domains.run.release_base import ReleaseError, Run, tracker_of


def required_reader(run: Run, started: Optional[float] = None) -> Callable[[str], release_ci.Checks]:
    """コミットの必須のチェックと、設定 `release.ci.checks` のチェック（#7372）を、動いていれば終わるのを待って読む関数（`release_ci.check_reader`）。"""
    required = measure_ci.required_contexts(run.hub.branch_rules(run.target)) + run.strategy.ci_checks
    return release_ci.check_reader(run.hub, required, limits.seconds("test-run.ci-wait"), started)


def _stable_checks(run: Run, started: Optional[float] = None) -> Callable[[str], release_ci.Checks]:
    """`required_reader` と同じ。待つチェックが 1 つも無ければ、確かめずに stable を出さないよう止まる。"""
    if not measure_ci.required_contexts(run.hub.branch_rules(run.target)) + run.strategy.ci_checks:
        raise ReleaseError(f"{run.target} に必須のチェックが無いので、stable を出さない（ルールセットか設定 release.ci.checks に置く）")
    return required_reader(run, started)


def candidate_ready(
    run: Run,
    settings: Mapping[str, Any],
    tags: frozenset[str],
    commit: Optional[str],
    held: Mapping[str, Any],
) -> Run:
    """stable の候補を先頭にし、含む PR を決めた `run`。stable がまだ無ければ、前の形のタグ（日付と時刻など）の後からを範囲にする。"""
    since = _stable_since(run, tags)
    fixes = [] if since is None else release_channel.shipped_fixes(run.git, since, run.tip, run.strategy.production, run.formats)
    chosen = _stable_commit(run, settings, since, fixes, commit, held.get("commit"))
    start = since if since is not None else run.git.run("rev-list", "--max-parents=0", run.tip).split()[-1]
    shipped = {p.pull for p in fixes}
    numbers = gather.included(run.git, start, chosen, run.strategy.production, run.formats)
    return replace(run, tip=chosen, pulls=tuple(n for n in numbers if n not in shipped))


def _stable_commit(
    run: Run,
    settings: Mapping[str, Any],
    since: Optional[str],
    fixes: Sequence[release_channel.Pick],
    commit: Optional[str],
    held: Optional[str],
) -> str:
    """`since` の後のコミットのうち、stable の候補にする最も新しいもの。`commit` を渡せばそれだけを確かめ、承認を待つ `held` が
    まだ候補なら、より新しい候補があってもそれを続ける。候補が無ければ、理由を添えて止まる。"""
    rows = {r.sha: r for r in release_channel.entered(run.git, since, run.tip)}
    if not rows:
        raise ReleaseError(f"前の stable より新しい {run.target} のコミットが無いので、出すものが無い")
    severe = release_channel.severe_of(tracker_of(run).labeled_rows(settings["severe_label"]))
    now, days = datetime.now(timezone.utc), _days(settings)
    read = _stable_checks(run)

    def refused(sha: str) -> Optional[str]:
        why = release_channel.candidate_refusal(rows[sha], now, days, severe) or release_channel.missing_fixes(run.git, sha, fixes)
        return why if why is not None or (checks := read(sha)).passed else f"必須のチェックが通っていない: {checks.note}"

    if commit is not None:
        wanted = run.git.commit_or_none(commit)
        why = refused(wanted) if wanted in rows else f"前の stable より新しい {run.target} のコミットでない"
        if wanted is None or why is not None:
            raise ReleaseError(f"コミット {commit} は stable の候補にならない: {why}")
        return wanted
    if held in rows and refused(str(held)) is None:
        return str(held)
    aged = [sha for sha, row in rows.items() if release_channel.candidate_refusal(row, now, days, severe) is None]
    found = next((sha for sha in aged[: int(limits.value("run.release-pick", "count"))] if refused(sha) is None), None)
    if found is None:
        nearest = aged[0] if aged else next(reversed(rows))
        raise ReleaseError(f"stable の候補が無い。最も近い {nearest[:12]} は、{refused(nearest)}")
    return found


def hotfix_ready(
    run: Run, path: Path, held: Mapping[str, Any], last: Optional[tuple[str, str]], version: str, fixes: tuple[int, ...]
) -> tuple[Run, dict[str, Any]]:
    """急ぎの直し `fixes` だけを stable のタグに足したブランチを作り（あれば中身を確かめ）、必須のチェックの通った先頭にした `run`。"""
    if last is None:
        raise ReleaseError("stable のタグがまだ無いので、急ぎの直しを出せない")
    stable, branch = run.git.rev_parse(f"{git.TAGS}{last[0]}"), run.formats.branch_of(version)
    pulls = {n: run.hub.pull(n) for n in fixes}
    picks = release_channel.picks_of(run.git, pulls, run.strategy.production, run.tip, stable, run.formats)
    before = run.git.remote_head(run.remote, branch)
    made = before is not None and before == held.get("commit")  # NDF が作ったまま、人が何も足していない
    if before is None or (made and set(held["hotfix"]) != set(fixes)):
        head = release_channel.build_branch(run.git, stable, picks)
        release_channel.push_branch(run.git, run.remote, branch, head, before)
    else:
        gather.fetch(run.git, run.remote, branch)
        head = before
        try:
            release_channel.verify_branch(run.git, stable, head, picks)
        except ReleaseError as exc:
            raise ReleaseError(
                f"{exc}。タグも GitHub Release も作らない。作り直すなら、リモートのブランチ {branch} を消して実行し直す"
            ) from exc
    extra = {"hotfix": list(fixes), "branch": branch}
    if held.get("commit") != head:  # チェックの前に止まっても、次の実行が同じブランチの続きから進む
        note = {"commit": head, "base": last[0], **extra}
        path.write_text(json.dumps(note, ensure_ascii=False) + "\n", encoding="utf-8")
    _pass_hotfix_checks(run, branch, head)
    return replace(run, tip=head, pulls=tuple(p.pull for p in picks)), extra


def _pass_hotfix_checks(run: Run, branch: str, head: str) -> None:
    """急ぎの直しのブランチ `branch` の先頭 `head` の、必須のチェックを確かめる。結果が足りないだけなら、設定の CI をそのブランチで起動して待つ。
    通らなければ止まる（急ぎでもチェックは飛ばさない）。"""
    checks = _stable_checks(run)(head)
    if checks.only_missing and run.strategy.ci_workflow is not None:
        run.keep_lock()
        try:
            waited = release_ci.wait_run(run.hub, run.strategy.ci_workflow, branch, head, limits.seconds("test-run.ci-wait"))
        except release_ci.Refused as exc:
            raise ReleaseError(f"急ぎの直しのブランチ {branch} で CI を起動できなかった: {exc}") from exc
        run.keep_lock()
        if waited.unfinished is not None:
            raise ReleaseError(waited.unfinished)
        checks = _stable_checks(run, waited.started)(head)
    if not checks.passed:
        raise ReleaseError(
            f"急ぎの直しのブランチ {branch}（{head[:12]}）の必須のチェックが通っていない: {checks.note}。通った後に同じコマンドを実行し直す"
        )


def stable_items(
    run: Run, settings: Mapping[str, Any], last: Optional[tuple[str, str]], version: str, level: str, fixes: Sequence[int]
) -> dict[str, Any]:
    """stable の承認の材料に足す項目: 変更の一覧・見つかった重い不具合・上げる幅の案。"""
    since = None if last is None else datetime.fromisoformat(gather.committed_at(run.git, f"{git.TAGS}{last[0]}"))
    label = str(settings["severe_label"])
    items: dict[str, Any] = {
        "changes": [f"#{f.number} {f.title}" for f in gather.pull_facts(run.hub, list(run.pulls) if run.pulls is not None else [])],
        "severe_bugs": release_channel.severe_notes(release_channel.severe_of(tracker_of(run).labeled_rows(label)), since, label),
        "bump": release_channel.bump_note(None if last is None else last[1], version, level),
    }
    if fixes:
        items["unreleased"] = "急ぎの直しだけを前の stable に足して出す。日数は待たず、本番ブランチのほかの変更は次の stable で出す"
    return items


def unreleased_note(run: Run, head: str) -> str:
    """選んだコミット（`run.tip`）と元の先頭 `head` の差（まだ出さない変更の件数）の 1 行。"""
    commits = len(run.git.run("rev-list", "--first-parent", f"{run.tip}..{head}").split())
    if not commits:
        return f"選んだ {run.tip[:12]} は {run.target} の先頭で、まだ出さない変更は 0 件"
    pulls = len(gather.included(run.git, run.tip, head, run.strategy.production, run.formats))
    return (
        f"{run.target} の先頭 {head[:12]} は選んだ {run.tip[:12]} より進んでいて、まだ出さない変更は PR {pulls} 件（コミット {commits} 件）"
    )


def has_aged(run: Run, settings: Mapping[str, Any]) -> bool:
    """前の stable の後に、決めた日数のたった変更があるか（重い不具合とチェックは見ない）。"""
    rows = release_channel.entered(run.git, _stable_since(run, gather.RemoteTags(run.git, run.remote).names()), run.tip)
    return bool(rows) and release_channel.candidate_refusal(rows[-1], datetime.now(timezone.utc), _days(settings), ()) is None


def _days(settings: Mapping[str, Any]) -> int:
    return int(settings["days"] if "days" in settings else release_channel.DAYS)


def _stable_since(run: Run, tags: frozenset[str]) -> Optional[str]:
    """前の stable のコミット。stable がまだ無ければ、前の形のタグ（日付と時刻など）のコミット。どちらも無ければ None。"""
    unit = run.unit.name
    before = release_channel.last_stable(run.formats, unit, tags) or names_decide.highest_tag(run.formats, unit, tags)
    return None if before is None else run.git.rev_parse(f"{git.TAGS}{before[0]}")
