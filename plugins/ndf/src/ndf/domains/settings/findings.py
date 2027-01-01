"""設定の調べ（`survey`）へ、設定・決定の記録・リポジトリの事実を読んで渡し、見つけたことをキーごとに返す（#7911）。

`ndf settings decisions` と、設定の見回り（`ndf.domains.queue.setting_patrol_round`）が使う。読むだけで、質問も Issue も出さず、AI も呼ばない。見つけたことの判定は `survey`、事実の集め方は
`ndf.domains.project.phase_facts` が持つ。
"""

from __future__ import annotations

from collections import defaultdict
from functools import partial
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git, GitError
from ndf.adapters.git_untracked import indexed_files, untracked_files
from ndf.contracts import settings_renames
from ndf.core import setting_decisions as core
from ndf.core import setting_questions, settings, upgrades
from ndf.domains.project import phase_facts
from ndf.domains.project.measure_ci import Gh, GhUnavailable
from ndf.domains.settings import scopes
from ndf.domains.settings.decisions import Survey
from ndf.domains.settings.survey import Finding, Given, survey_settings

# リポジトリが無いか、この認証では見えないときの、`gh` の標準エラーの文
_NOT_FOUND = "(HTTP 404)"


def found_by_key(
    survey: Survey, of_repo: bool, deadline: float, read: Optional[phase_facts.Read] = None, repo: Optional[str] = None
) -> dict[str, list[Finding]]:
    """リポジトリの設定（`of_repo` が偽なら PC と個人の設定）の、キー → 見つけたこと。見つけたことの無いキーは入れない。

    旧いキー・外したキー・知らないキーは、書いてある名前で返す。`deadline`・`read`・`repo` は `phase_facts.collect_facts` と同じで、
    GitHub を読むのはリポジトリの設定のときだけである。"""
    given = _given_of(survey, **(_repo_materials(survey, deadline, read, None, repo) if of_repo else _own_materials(survey)))
    known = settings.definitions()
    found: defaultdict[str, list[Finding]] = defaultdict(list)
    for one in survey_settings(given):
        for key in one.keys:
            if key not in known or (core.record_home(known[key]) == settings.REPO) == of_repo:
                found[key].append(one)
    return dict(found)


def read_repo_facts(
    survey: Survey, deadline: float, read: Optional[phase_facts.Read] = None, repo: Optional[str] = None
) -> phase_facts.Facts:
    """設定の調べと質問が使う、リポジトリの事実。引数は `found_by_key` と同じ。"""
    return _facts_at(survey, deadline, _github_of(survey, deadline, read), repo)


def all_findings(survey: Survey, facts: phase_facts.Facts, deadline: float, read: Optional[phase_facts.Read] = None) -> list[Finding]:
    """リポジトリと PC と個人の設定をまとめて見た、見つけたことの全部。キーの無いもの（残っている対応の項目）も入れる。"""
    return survey_settings(_given_of(survey, **_repo_materials(survey, deadline, read, facts), **_own_materials(survey)))


def _given_of(survey: Survey, **materials: Any) -> Given:
    """調べる材料の全部。ほかの所のキーも前提と質問に使うので、値と記録はどちらの設定でも全部のキーを渡す。"""
    known = settings.definitions()
    rows = {key: row for key, found in known.items() if (row := survey.row(found)) is not None}
    elsewhere = {key: row for key, found in known.items() if key not in rows and (row := survey.elsewhere(found)) is not None}
    now = {key: survey.now(found) for key, found in known.items()}
    return Given(now=now, rows=rows, elsewhere=elsewhere, questions=_keys_of_questions(), **materials)


def _keys_of_questions() -> dict[str, list[str]]:
    """質問の ID → 属するキー。決めなくてよいキーは入れない。"""
    table = setting_questions.question_table()
    keys: dict[str, list[str]] = {name: [] for name in table}
    for key, found in settings.definitions().items():
        if found.rules.no_decision is None:
            (owner,) = setting_questions.owning_questions(key, table.values())
            keys[owner].append(key)
    return keys


# --- リポジトリの設定の材料 ---


def _github_of(survey: Survey, deadline: float, read: Optional[phase_facts.Read]) -> phase_facts.Read:
    return read if read is not None else Gh(survey.main, "", deadline).get


def _repo_materials(
    survey: Survey, deadline: float, read: Optional[phase_facts.Read], facts: Optional[phase_facts.Facts], repo: Optional[str] = None
) -> dict[str, Any]:
    """`facts` は、もう読んである事実（無ければ読む）。"""
    place = upgrades.folder_repo(survey.top)
    names = {found.file for found in settings.definitions().values()}
    names |= {Path(settings_renames.relpath(row.file)).name for row in settings_renames.load()}
    github = _github_of(survey, deadline, read)
    return {
        "files": {name: data for name in sorted(names) if (data := place.read(name)) is not None},
        "facts": facts if facts is not None else _facts_at(survey, deadline, github, repo),
        "open_items": upgrades.open_items(place),
        "tracked": _files_in(survey.top, deadline),
        "repo_exists": partial(_repo_exists, github),
    }


def _facts_at(survey: Survey, deadline: float, read: phase_facts.Read, repo: Optional[str]) -> phase_facts.Facts:
    """作業場所の先頭のコミットの事実。コミットがまだ無ければ、ファイルの事実は読めないので GitHub の事実だけ。"""
    commit = Git(survey.top, deadline=deadline).commit_or_none("HEAD")
    if commit is None:
        return phase_facts.published_facts(survey.main, deadline, read, repo)
    return phase_facts.collect_setting_facts(survey.main, commit, deadline, read, repo)


def _files_in(top: Path, deadline: float) -> Optional[list[str]]:
    """作業場所のファイル（無視の対象を除き、まだコミットしていないものも含む）。読めなければ None。"""
    git = Git(top, deadline=deadline)
    try:
        return [*indexed_files(git), *untracked_files(git)]
    except GitError:  # noqa: NDF401 外部コマンド: 読めなければ、当たるファイルが無いとは言わない（調べが None を「分からない」と扱う）
        return None


def _repo_exists(read: phase_facts.Read, name: str) -> Optional[bool]:
    """GitHub にリポジトリ `name` があるか。見つからない応答のほかの失敗では分からない（None）。"""
    try:
        read(f"repos/{name}")
    except GhUnavailable as exc:
        return False if _NOT_FOUND in exc.said else None
    return True


# --- PC と個人の設定の材料 ---


def _own_materials(survey: Survey) -> dict[str, Any]:
    gone = [one for one in survey.opened[settings.PC].gone() if one.written.scope != settings.REPO]
    return {"gone": gone, "unknown": scopes.still_unknown(survey.opened[settings.PC].unknown(), gone)}
