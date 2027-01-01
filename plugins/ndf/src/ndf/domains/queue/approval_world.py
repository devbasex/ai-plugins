"""`ndf supervisor` の外の口（`world.World`）のうち、承認の材料の PR の今の状態と、Issue の承認の回答を読む口（#6399・#6590・#7680）。`World` が継ぐ。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import ci, github
from ndf.domains.ask import issue_ask, window
from ndf.domains.project import measure_ci
from ndf.domains.run import issue_admission, stops


class ApprovalOps:
    """承認を問えるかと、PR の先頭が進んだかの読み取り。"""

    def approval_unready(self: Any, main: str, material: Mapping[str, Any]) -> Optional[str]:
        """承認をまだ問わない理由: PR の今の先頭が材料の先頭（`head`）と違う・マージ先と衝突している・必須のチェックが通っていない。
        揃っていれば None。PR は材料の `pr`（版上げ）か `pulls` の先頭（Issue）の URL（#6399）。
        PR を作らないリリースは、版上げが必須のチェックの通ったコミットを固定してから承認を求め、承認の後にも確かめ直すので、いつも問える（#7133）。"""
        if window.pinned_commit(material) is not None:
            return None
        shown, hub = material.get("head"), self._hub(main)
        pull = self._approval_pull(hub, material)
        if pull is None or shown is None:
            return "承認の材料に PR か先頭が無い"
        if pull.head_sha != shown:
            return f"PR の今の先頭 {pull.head_sha[:12]} は材料の先頭 {str(shown)[:12]} と違う"
        if pull.mergeable is False:
            return "PR がマージ先と衝突している"
        required = measure_ci.required_contexts(hub.branch_rules(pull.base_ref))
        verdict = ci.read(hub.check_runs(pull.head_sha), required, []).verdict
        return None if verdict == ci.Verdict.PASSED else f"PR の必須のチェックが通っていない（{verdict}）"

    def release_conflicted(self: Any, main: str, material: Mapping[str, Any]) -> bool:
        """承認を待つ版上げの PR が、開いたままマージ先と衝突しているか（#7754）。"""
        pull = self._approval_pull(self._hub(main), material)
        return pull is not None and pull.state == "open" and not pull.merged and pull.mergeable is False

    def issue_approved(self: Any, main: str, number: int) -> bool:
        """Issue の承認が無いために止まった `ndf run` の後に、その Issue を承認する回答が届いたか（#7680）。
        証跡を書けなかった回答があれば、先に同じ回答から書き直す（#7597）。"""
        note = stops.read(self._run_folder(main), [number]).get(number)
        if note is None or note["kind"] != stops.ISSUE_APPROVAL:
            return False
        for key in (issue_ask.KEY, issue_ask.COMMENTS, issue_ask.GUARD):
            for question in issue_admission.unwritten_answers(Path(main), number, key):
                issue_admission.write_answer_trail(self._issues(main), Path(main), question)
        return issue_admission.is_approved_since(Path(main), number, datetime.fromisoformat(note["at"]))

    @staticmethod
    def _approval_pull(hub: github.GitHub, material: Mapping[str, Any]) -> Optional[github.Pull]:
        """承認の材料の PR（版上げは `pr`、Issue は `pulls` の先頭）の今の状態。材料に PR が無ければ None。"""
        urls = [material[k] for k in ("pr",) if k in material] or [*(material["pulls"] if "pulls" in material else [])]
        return hub.pull(int(str(urls[0]).rsplit("/", 1)[1])) if urls else None

    @staticmethod
    def pull_head(repo: str, number: int) -> str:
        """リポジトリ `repo`（owner/repo）の PR の今の先頭のコミット（#8059）。"""
        return github.GitHub(repo, github.client()).pull(number).head_sha

    def moved_head(self: Any, main: str, material: Mapping[str, Any]) -> Optional[str]:
        """開いている PR の先頭が承認の材料の先頭と違えば、PR の今の先頭。同じ・材料に PR か先頭が無い・PR が開いていなければ None（#6590）。"""
        shown, pull = material.get("head"), self._approval_pull(self._hub(main), material)
        if pull is None or shown is None or pull.state != "open" or pull.head_sha == shown:
            return None
        return pull.head_sha
