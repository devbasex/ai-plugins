"""未公開環境の定義（`.ndf/environments.json`）を GitHub の照会で読む（#5037）。

読む先は GitHub 上の、既定ブランチの設定が指す開発のベースブランチだけである。作業場所の定義・手元の ref・`branches.base` の
手元の値は読まない（これらを書き換えても、人の承認を経ずに当たらない扱いにならない）。読めないときは既定の中身を作らず
`unreadable` にして、C1〜C4 はすべて当たる側に倒す。判断は `environments_decide`、照会の選択式は `release_config` が持つ。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.github import GitHub, GitHubError
from ndf.core import production_merge, release_config
from ndf.domains.records import environments_decide as ed


def _unread_def(base: str, commit: str, cause: ed.UnreadableCause, problem: str) -> ed.Definition:
    return ed.Definition(ed.UNREADABLE, (), base, commit, (problem,), cause)


def unread_github(exc: Exception) -> ed.Definition:
    """GitHub を読めない（クライアントを作れない・照会が失敗した）ときの定義。"""
    return _unread_def("", "", ed.UnreadableCause.query_failed, f"GitHub を読めない: {exc}")


def _defined_at(base: str, found: release_config.BranchEnv) -> ed.Definition:
    """ブランチ `base` の先頭のコミットの定義。ファイルがあるのに本文を読めなければ `unreadable`。"""
    if found.env_oid is not None and found.env_text is None:
        return _unread_def(base, found.tip, ed.UnreadableCause.query_failed, "定義のファイルの本文を読めない")
    raw = found.env_text.encode("utf-8") if found.env_text is not None else None
    return ed.definition_of(raw, base=base, commit=found.tip)


def _start_of(got: Mapping[str, Any]) -> tuple[Optional[release_config.StartFacts], Optional[str]]:
    facts = release_config.start_facts_of(got)
    return facts, (production_merge.start_of(facts.project, facts.default) if facts is not None else None)


def _no_base(base: str) -> ed.Definition:
    return _unread_def(base, "", ed.UnreadableCause.base_missing, f"ベースブランチ {base} が無い")


def _of_start(facts: release_config.StartFacts, base: str) -> ed.Definition:
    return _defined_at(base, release_config.BranchEnv(facts.tip, facts.env_oid, facts.env_text))


def _read_branch(hub: GitHub, base: str) -> ed.Definition:
    found = release_config.branch_env_of(hub.aliased({"base": release_config.branch_env_selection(base)})["base"])
    return _no_base(base) if found is None else _defined_at(base, found)


def current(hub: GitHub) -> ed.Definition:
    """既定ブランチの設定から起点を決め、起点の先頭のコミットの定義を読む。例外を投げない。

    照会は 1 回（起点が既定ブランチと違えば 2 回）。失敗は `unreadable`（`query_failed`）。手元の参照で代えない。
    """
    try:
        got = hub.aliased(release_config.start_selections())
    except GitHubError as exc:
        return unread_github(exc)
    return current_from(hub, got)


def current_from(hub: GitHub, got: Mapping[str, Any]) -> ed.Definition:
    """`release_config.start_selections` を載せた照会の応答 `got` から、起点の先頭のコミットの定義を読む。例外を投げない。

    起点が既定ブランチと違うときだけ、起点を読む照会が 1 回増える。
    """
    try:
        facts, base = _start_of(got)
        if facts is None:
            return _unread_def("", "", ed.UnreadableCause.query_failed, "既定ブランチの設定を読めない")
        if base is None:
            return _unread_def("", facts.tip, ed.UnreadableCause.settings_broken, "既定ブランチの設定から起点を決められない")
        return _of_start(facts, base) if base == facts.default else _read_branch(hub, base)
    except GitHubError as exc:
        return unread_github(exc)


def _recheck_selections(before: ed.Definition, commits: Sequence[str], until: Optional[str]) -> dict[str, str]:
    out = dict(release_config.start_selections())
    out["base"] = release_config.branch_env_selection(before.base)
    out.update({f"c{i}": release_config.commit_env_selection(sha) for i, sha in enumerate(commits)})
    if until is not None:
        out["until"] = release_config.until_env_selection(before.base, until)
    return out


def _of_commit(sha: str, found: Optional[release_config.BranchEnv], base: str) -> ed.Definition:
    if found is None:
        return _unread_def(base, sha, ed.UnreadableCause.query_failed, "コミットの定義を読めない")
    return _defined_at(base, found)


def recheck(
    hub: GitHub, before: ed.Definition, commits: Sequence[str] = (), until: Optional[str] = None
) -> tuple[Optional[ed.Definition], dict[str, ed.Definition]]:
    """今の起点の定義と、`commits` の各コミットの定義（`until` があれば、その時刻までの起点の最後のコミットの定義をキー `until` で）を読む。

    照会は 1 回で、決め直した起点が `before.base` と同じならその定義を使う。違うときだけ新しい起点を読む照会が 1 回増える。
    読めなければ 1 つ目が None（呼び出し元は受け入れた判定をすべて人へ戻す）。
    """
    try:
        got = hub.aliased(_recheck_selections(before, commits, until))
        facts, base = _start_of(got)
        if facts is None or base is None:
            return None, {}
        if base != before.base:
            now = _of_start(facts, base) if base == facts.default else _read_branch(hub, base)
        else:
            now = _no_base(base) if (found := release_config.branch_env_of(got["base"])) is None else _defined_at(base, found)
    except GitHubError:
        return None, {}
    past = {sha: _of_commit(sha, release_config.commit_env_of(got[f"c{i}"]), before.base) for i, sha in enumerate(commits)}
    if until is not None:
        past["until"] = _of_commit(until, release_config.until_env_of(got["until"]), before.base)
    return now, past


def check_file(path: Path) -> Optional[list[str]]:
    """手元のファイルの形を確かめる。ファイルが無ければ None、形に合えば空、合わないか読めなければその理由。"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:  # noqa: NDF401 ファイル: 定義を置かないのは正しい状態なので、欠落として None で返す
        return None
    except OSError as exc:
        return [f"ファイルを読めない: {exc.strerror}"]
    return ed.problems_of(raw)
