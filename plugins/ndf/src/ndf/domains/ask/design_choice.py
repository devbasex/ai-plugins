"""人が承認した設計を、設定の選択の記録として受けてよいかを照らす（#7711。設計は issues/7711/design.md）。

設計の承認の質問は、設計書の章「移す先の設定」から読んだ書ける値（`decide.settings`）を持つ。人がその質問に「承認する」と回答していれば、
同じリポジトリの同じキーへ同じ値を、承認 1 件につき 1 回だけ書ける。確かめられないことが 1 つでもあれば断り、質問で選んでもらう道へ戻す。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from ndf.adapters import github, github_queue
from ndf.adapters.git import Git, GitError
from ndf.core import design_settings, issue_body
from ndf.domains.ask import approval_proof, files, store

_DESIGN = approval_proof.GATE_WORDS[0]
_PULL = re.compile(r"https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/pull/(?P<number>\d+)")


class Unusable(Exception):
    """この承認では書けない。文は理由。"""


class Approved(NamedTuple):
    """根拠にする承認。`spend` は承認をこの設定に使い、先に使われていれば偽を返す。`record` は設定の変更の記録に残す `approval`。"""

    spend: Callable[[], bool]
    record: dict[str, Any]


def holds_settings(question: Mapping[str, Any]) -> bool:
    """書ける値を載せた設計の承認の質問か。"""
    return "decide" in question and design_settings.SETTINGS in question["decide"]


def usable_approval(folder: Path, question: Mapping[str, Any], root: Path, key: str, value: Any, again: bool = False) -> Approved:
    """質問 `question` の承認で、`root` のリポジトリの `key` へ `value` を書いてよいか。だめなら `Unusable`。
    `again` は、値を書かずに根拠として読み直すときに渡し、使用済みの承認も受ける。"""
    ident, decided = question["id"], question["decide"]
    settings = decided[design_settings.SETTINGS]
    answer = _human_approval(question)
    if _is_overturned(folder, question):
        raise Unusable(f"質問 {ident} の承認の後に、同じ Issue の設計へ「{issue_body.APPROVE}」以外の回答がある")
    repository = _repository_of(root)
    row = design_settings.settings_row(settings, repository, key)
    if row is None:
        raise Unusable(f"質問 {ident} で承認した設計書の「{design_settings.CHAPTER}」に、{repository} の {key} が無い")
    if not design_settings.same_value(row.value, value):
        raise Unusable(f"質問 {ident} で承認した設計書の値と違う")
    pull = files.kept_row(folder, ident)["target"]["place"]
    _check_unchanged(pull, settings["path"], row)
    mark = hashlib.sha256(f"{repository.lower()}\0{key}".encode()).hexdigest()[:12]
    spent = files.numbered_file(folder, files.SPENT_SETTING, ident, mark)
    if spent.exists() and not again:
        raise Unusable(f"質問 {ident} の承認は、{repository} の {key} にもう使った")
    record = {
        "question": ident,
        "issue": decided["issue"],
        "pull": pull,
        "commit": decided["basis"]["head"],
        "path": settings["path"],
        "by": answer["by"],
        "at": answer["at"],
    }
    return Approved(lambda: files.publish_record(spent, {"at": files.now(), "repo": repository, "key": key}), record)


def _human_approval(question: Mapping[str, Any]) -> Mapping[str, Any]:
    """人が「承認する」と回答した記録。"""
    answer: Mapping[str, Any] | None = question["answer"]
    if answer is None or answer["option"] != issue_body.APPROVE:
        raise Unusable(f"質問 {question['id']} に、人が「{issue_body.APPROVE}」と回答していない")
    if answer.get(files.BY_AI) is not False:  # 欄の無い古い回答も、人のものと確かめられない
        raise Unusable(f"質問 {question['id']} の承認を、人が記録したと確かめられない（AI の中から記録したか、記録した所が残っていない）")
    return answer


def _is_overturned(folder: Path, question: Mapping[str, Any]) -> bool:
    """承認の後に、同じ Issue の設計の承認へ「承認する」以外の回答があるか。直した設計は別の PR で出るので、Issue でそろえる。
    回答済みの質問へ後から送られ、受けなかった回答も数える（承認した人が考えを変えたことが分かるため）。"""
    same = [
        q
        for q in store.questions(folder, True)
        if (d := q.get("decide")) is not None
        and (q["repo"], d["issue"]) == (question["repo"], question["decide"]["issue"])
        and _DESIGN in d[approval_proof.CONDITION]
    ]
    answers = [a for q in same for a in (q["answer"], *files.refused_answers(folder, q["id"])) if a is not None]
    approved_at = datetime.fromisoformat(question["answer"]["at"])
    return any(a["option"] != issue_body.APPROVE and datetime.fromisoformat(a["at"]) > approved_at for a in answers)


def _repository_of(root: Path) -> str:
    """書くリポジトリ（設定したリモートの `owner/name`。既定は `origin`）。"""
    try:
        return Git(root).remote_repo()
    except GitError as exc:
        raise Unusable(f"書くリポジトリをリモートから確かめられない: {exc}") from exc


def _check_unchanged(pull: str, path: str, row: design_settings.SettingRow) -> None:
    """GitHub の今の設計書に、承認した行 `row` が同じ値であるか。文だけの変更では断らない。"""
    found = _PULL.match(pull)
    if found is None:
        raise Unusable(f"設計の PR を確かめられない: {pull}")
    repo = found["repo"]
    try:
        hub = github.GitHub(repo, github.client())
        now = hub.pull(int(found["number"]))
        if not now.merged and now.state != "open":
            raise Unusable(f"設計の PR {pull} が、マージされずに閉じている")
        text = github_queue.contents_text(hub, repo, path, now.base_ref if now.merged else now.head_sha)
        current = None if text is None else design_settings.read_settings({path: text}, repo)
    except (github.GitHubError, design_settings.Unusable) as exc:
        raise Unusable(f"今の設計書 {path} を確かめられない: {exc}") from exc
    same = None if current is None else design_settings.settings_row(current, row.repository, row.key)
    if same is None or not design_settings.same_value(same.value, row.value):
        raise Unusable(f"今の設計書 {path} の {row.repository} の {row.key} が、承認した値と違うか、無い")
