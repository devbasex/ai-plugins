"""`ndf supervisor` の外の口（`world.World`）のうち、Vision への提案（`proposals`。#7961）の口。`World` が継ぐ。"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.core import places
from ndf.domains.ask import files, window
from ndf.domains.queue import discover_run, proposal_asks, proposal_effects, proposal_ledger, proposal_run, verify_results
from ndf.domains.queue.sub_patrols import PROPOSALS
from ndf.domains.run import release_checks, remeasure, step_settings


class ProposalOps:
    """Vision への提案の外の口。"""

    def proposals_on(self, main: str) -> bool:
        """リポジトリが自動の提案を使うと設定しているか（トグル）。"""
        return step_settings.opened(Path(main)).feature(proposal_run.FEATURE)

    def proposal_lack(self, main: str) -> Optional[str]:
        """提案を作れない理由（MVV か Vision の章が無い）。作れるなら None。"""
        return proposal_run.read_vision(proposal_run.RealOutside(Path(main)).mvv_text())[1]

    def proposal_interval(self, main: str) -> float:
        """前の回から次の回までの秒。0 なら止めている。"""
        return proposal_run.proposal_interval(Path(main), os.environ)

    def proposal_ledger(self, main: str) -> proposal_ledger.Ledger:
        return proposal_ledger.read_ledger(Path(main))

    def write_proposals(
        self, main: str, seen: proposal_ledger.Ledger, rows: Sequence[proposal_ledger.Proposal]
    ) -> Optional[proposal_ledger.Ledger]:
        return proposal_ledger.write_ledger(Path(main), seen, rows)

    def propose(self: Any, main: str) -> None:
        """提案の回を、課題発見と同じ 1 本のスロットで起動する。"""
        self.discover(main, "--aspect", proposal_run.VISION)

    def propose_result(self: Any, main: str) -> dict[str, Any]:
        """終わった提案の回の結果。"""
        return discover_run.discover_ended(self._run_folder(main), proposal_run.KEY, "提案の回")

    def is_public(self, main: str) -> bool:
        """公開リポジトリか。読めなければ公開として扱う。"""
        return discover_run.seen_by_anyone(discover_run.RealOutside(Path(main)))

    def put_proposal_question(self, main: str, question: Mapping[str, Any]) -> None:
        """人だけが選ぶので、オーガナイザーの受け付けを通さずに出す。"""
        window.put_question(question, Path(main), Path(main))

    def proposal_questions(self, main: str) -> list[dict[str, Any]]:
        return proposal_asks.asked_proposals(Path(main))

    def take_proposal_answer(self, main: str, ident: str) -> None:
        """質問 `ident` を反映し終えたと記録する（次からは `proposal_questions` が返さない）。"""
        applied = files.question_file(places.resolve("ndf-ask", Path(main)), files.APPLIED, ident)
        files.publish_record(applied, {"used_by": PROPOSALS, "at": files.now()})

    def file_proposal(self: Any, main: str, row: Mapping[str, str], after: str) -> int:
        """「作る」と選ばれた提案を Issue にし、番号を返す。同じ提案の目印を持つ Issue があれば、作らずにその番号を返す。"""
        issues, mark = self._issues(main), proposal_asks.MARK.format(ident=row["id"])

        def marked(found: Mapping[str, Any]) -> bool:
            return found["body"] is not None and mark in found["body"]

        for found in filter(marked, issues.labeled_rows(proposal_asks.LABEL)):
            return int(found["number"])
        return int(issues.file(row["title"], row["body"], after, marked, [proposal_asks.LABEL]).rsplit("/", 1)[1])

    def measure_effect(self: Any, main: str, row: Mapping[str, Any]) -> dict[str, Any]:
        """`ndf-records` の行 `row`（`issue`・`text`）を、AI を呼ばずに提案の時と同じ集め方で測り、Issue と提案の台帳へ書く（#7962）。"""
        origin = release_checks.split_origin(row["text"])[1] or row["issue"]
        proposal = next((p for p in self.proposal_ledger(main).proposals if p.issue == origin), None)
        answer = proposal_effects.measured_answer(proposal, *proposal_run.RealOutside(Path(main)).measured_now())
        context = {**self._verify_context(main), "environment": remeasure.RECORDS, "by": proposal_effects.BY}
        return verify_results.apply_result(self._issues(main), row, answer, context)
