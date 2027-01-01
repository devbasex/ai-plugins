"""人との窓口の出口で、質問と知らせの文を利用者の段階に合わせ、直した数を記録する（#6700。設計は docs/ndf/detail/beginner-mode.md の「文の検査と直し」）。

質問の記録は元の文のまま残し、直した項目を `PLAIN` に添える。`ndf supervisor` は元の文を読んで Issue へ写し、人へ見せる所だけが
`shown_question` で直した文に差し替える。段階の無い利用者では何も変えず、何も記録しない。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ndf.core import places
from ndf.core import settings as core_settings
from ndf.domains.ask import beginner_stage, choose, files, window_kind
from ndf.domains.ask.beginner_text import Fixer, ruby_in_brackets
from ndf.domains.ask.proposal_ask import ITEMS

# 残した質問の、直した項目（`ask.schema.json` の外の、保存先の中だけの項目）
PLAIN = files.PLAIN
RECORD = "beginner-fixed"
LOCK_LIMIT = "ask.fixed-lock"
# 人が読む文の項目。この下の文字列をすべて直す。根拠の抜粋（excerpt）と見本（sample）は実物の写しなので変えず、
# 選択肢の名前（label）は回答を受ける名前なので変えずに、見せる名前（shown）を足す
_TEXTS = frozenset(
    "question headline premise problem to_decide background happens_next blocked findings details note changes compare reason changes_if reversible title purpose why_you cost preparation open do expect rollback".split()
)


class Exit:
    """出口 1 回分。`port` は出した口（ask・forward・notify）、`ruby` はふりがなを `<ruby>` にできる相手か。"""

    def __init__(self, port: str, cwd: Path, env: Mapping[str, str], *, ruby: bool) -> None:
        self._row = beginner_stage.stage_row(core_settings.opened_from(cwd, env))
        self._fixer = None if self._row is None else Fixer(self._row)
        self._port, self._cwd, self._ruby = port, cwd, ruby
        # 直す前の文の字数。直した数と比べて、書き方の指示が守られた度合いを測る（#6701）
        self._length = 0

    def text(self, text: str) -> str:
        """直した文 1 つ。"""
        if self._fixer is None:
            return text
        self._length += len(text)
        fixed = self._fixer.fix(text)
        return fixed if self._ruby else ruby_in_brackets(fixed)

    def question(self, question: Mapping[str, Any]) -> dict[str, Any]:
        """直した項目（`PLAIN`）を添えた質問。元の項目は変えない。"""
        if self._fixer is None:
            return dict(question)
        shaped = {**question, "options": choose.shaped_options(question)} if beginner_stage.is_choose_one(self._row) else question
        fixed = {k: self._walk(v, k in _TEXTS) for k, v in shaped.items()}
        fixed["options"] = self._with_shown(fixed["options"])
        if ITEMS in fixed:
            fixed[ITEMS] = [{**item, "options": self._with_shown(item["options"])} for item in fixed[ITEMS]]
        return {**question, PLAIN: {k: v for k, v in fixed.items() if v != question[k]}}

    def _with_shown(self, options: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**o, "shown": self.text(o["label"])} for o in options]

    def _walk(self, value: Any, readable: bool) -> Any:
        if isinstance(value, str):
            return self.text(value) if readable else value
        if isinstance(value, list):
            return [self._walk(one, readable) for one in value]
        if isinstance(value, dict):
            return {self.text(k) if readable else k: self._walk(v, readable or k in _TEXTS) for k, v in value.items()}
        return value

    def record(self) -> None:
        """直す前の文の字数と、直した数を 1 行残す。"""
        if self._row is None or self._fixer is None:
            return
        from ndf.adapters import private_rows
        from ndf.contracts import limits

        path = places.prepare_file(RECORD, self._cwd)
        row = {
            "at": datetime.now(UTC).isoformat(),
            "stage": self._row["stage"],
            "port": self._port,
            "length": self._length,
            **self._fixer.counts,
        }
        with private_rows.file_lock(path, limits.seconds(LOCK_LIMIT)):
            private_rows.write_row(path, row)


def fixed_question(question: Mapping[str, Any], port: str, cwd: Path, env: Mapping[str, str]) -> dict[str, Any]:
    """口 `port` から出す質問に直した項目を添え、直した数を記録する。"""
    out = Exit(port, cwd, env, ruby=window_kind.kind_of(env) == window_kind.SCREEN)
    fixed = out.question(question)
    out.record()
    return fixed


def shown_question(question: Mapping[str, Any]) -> dict[str, Any]:
    """人へ見せる質問: 直した項目があれば差し替える。"""
    fixed = question.get(PLAIN)
    return original_question(question if fixed is None else {**question, **fixed})


def original_question(question: Mapping[str, Any]) -> dict[str, Any]:
    """元の文の質問（オーガナイザーが形を直す材料）。"""
    return {k: v for k, v in question.items() if k != PLAIN}
