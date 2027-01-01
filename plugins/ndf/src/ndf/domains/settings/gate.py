"""`ndf settings set`・`unset` の、書く前の確かめと決定（#7937。設計は issues/7718/design-detail.md）: 値を書いてよいかを決め、値と一緒に決定を残す。

AI の会話の中では、人が決めるキーと、変えるには人に聞く値（人が決めた値・決めた者の分からない値）を、質問で人が選んだ値（`--choice`）だけ書く。
人の端末からの `--choice` の無い書き込みと、NDF が自分で書く値（`write.change_key`・`write.adopt`）は断らない。決定は、`--choice` か `--reason` があるときに残す。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import result
from ndf.core import setting_decisions as decisions
from ndf.core import settings
from ndf.domains.ask import setting_choice as chosen
from ndf.domains.ask import window_kind
from ndf.domains.settings import decide, scopes, write
from ndf.domains.settings.decisions import NAME, Survey


class Asked(NamedTuple):
    """書き込みと一緒に渡されたもの: 比べるハッシュ・書いた人・決めた理由・人が値を選んだ質問の ID・AI の会話の外でも AI が決めた値として扱うか。"""

    if_revision: Optional[str] = None
    by: Optional[str] = None
    reason: Optional[str] = None
    choice: Optional[str] = None
    by_ai: bool = False


class _Gate:
    """1 回の書き込みの確かめ。`rows` は、書いた後に残す決定、`unkept` は、決定を残す所の無いスコープへ書くキー、`picks` は、質問で選んだ値を照らした記録。"""

    def __init__(self, root: Path, asked: Asked) -> None:
        self.root, self.asked = root, asked
        self.rows: dict[str, dict[str, Any]] = {}
        self.unkept: list[str] = []
        self.picks: list[chosen.Picked] = []

    def __call__(self, opened: settings.Settings, edits: Sequence[write.Edit]) -> dict[str, chosen.Picked]:
        ai = self.asked.by_ai or window_kind.ai_session(opened.env)
        if not ai and self.asked.reason is None and self.asked.choice is None:
            return {}
        try:
            recorder = decide.Recorder(Survey(self.root), self.asked.by, ai)
            picks = {e.found.key: self._checked(recorder, opened, e, edits) for e in edits}
        except decide.STOPS as exc:
            raise write.Refused("invalid", str(exc)) from exc
        return {key: picked for key, picked in picks.items() if picked is not None}

    def _checked(
        self, recorder: decide.Recorder, opened: settings.Settings, edit: write.Edit, edits: Sequence[write.Edit]
    ) -> Optional[chosen.Picked]:
        """`edit` を書いてよいかを確かめ、残す決定を `rows` に置く。人が選んだ記録があれば返す。"""
        found = edit.found
        picked = self._picked(recorder.survey, edit, edits)
        unset = edit.value is write.UNSET
        new = decisions.Value(False, settings.default_of(found)) if unset else decisions.Value(True, edit.value)
        at_home = edit.place.scope in decisions.SCOPES_OF[decisions.record_home(found)]
        priors = []
        if recorder.ai and picked is None:
            priors = [] if decisions.decider_of(found) == decisions.HUMAN else _priors(recorder, opened, edit, at_home)
            why = recorder.refusal(found, new, priors)
            if why is not None:
                raise write.Refused("refused", chosen.ask_first(found.key, why, [_write_of(e) for e in edits]))
        if picked is None and self.asked.reason is None:
            return None
        if not at_home or not decide.keeps_record(found, opened.env):
            if picked is None:
                raise write.Refused("refused", f"{found.key} の {edit.place.scope} の値は、ここから決定を残せない。--reason を付けずに書く")
            self.unkept.append(found.key)
            return picked
        existing = any(decisions.is_existing(new, one) for one in priors)
        now = recorder.survey.now(found)._replace(value=new)
        asked = decide.Asked(found.key, self.asked.reason)
        self.rows[found.key] = recorder.made(found, now, asked, None if picked is None else picked.question, existing)
        return picked

    def _picked(self, survey: Survey, edit: write.Edit, edits: Sequence[write.Edit]) -> Optional[chosen.Picked]:
        """人が `edit` の値を選んだ記録。質問を渡していなければ None、渡した質問の選択と違えば `Refused`。"""
        key, choice = edit.found.key, self.asked.choice
        wanted = {chosen.UNSET: True} if edit.value is write.UNSET else {chosen.VALUE: edit.value}
        if key in chosen.GUARDED:  # 1 つの設定を選ぶ形の質問か、設計の承認で受ける
            return chosen.claim_choice(survey.main, key, wanted, choice, survey.env)
        if choice is None:
            return None
        try:
            picked = chosen.claim_write(survey.main, key, edit.place.scope, wanted, choice)
        except chosen.Refused as exc:
            text = chosen.ask_first(key, str(exc), [_write_of(e) for e in edits])
            raise write.Refused("refused", text) from exc
        self.picks.append(picked)
        return picked

    def finish(self, got: dict[str, Any]) -> dict[str, Any]:
        """値を書いた結果 `got` に続けて、決定を残す。"""
        if got["status"] != result.OK:
            return got
        if not any(item["changed"] for item in got["items"] if "changed" in item):
            try:  # 今の値のままと決めた選択も使ったことにし、後で変わった値を、同じ選択で書き戻させない
                for picked in self.picks:
                    picked.spend()
            except chosen.Refused as exc:
                return write.refused_result(write.Refused("refused", str(exc)))
        if self.unkept:
            got = {**got, "summary": f"{got['summary']}。{'・'.join(self.unkept)} は、ここに決定を残せないので値だけを書いた"}
        if not self.rows:
            return got
        try:
            after = Survey(self.root)
            values = {key: after.now(settings.definition(key)).value for key in self.rows}
            decide.put_rows(after, {key: {**row, "set": values[key].set, "value": values[key].value} for key, row in self.rows.items()})
            items = decide.shown_decisions(self.root, self.rows)
        except (*decide.STOPS, OSError) as exc:
            keys = "・".join(self.rows)
            why = f"{keys} の値は書き終えたが、決定を残せなかった: {exc}。直してから `ndf settings decide <キー>` で、同じ理由か質問を渡して残す"
            gap = {"kind": "record", "name": NAME, "reason": why}
            return result.stopped(scopes.TOOL, "incomplete", why, items=got["items"], gaps=[gap])
        return {**got, "summary": f"{got['summary']}。決定も残した", "items": [*got["items"], *items]}


def _priors(recorder: decide.Recorder, opened: settings.Settings, edit: write.Edit, at_home: bool) -> list[decisions.Prior]:
    """書く前の値と決定: 作業の前の値と、今の値。決定を残さないスコープ（個人の上書きなど）では、そのスコープの値も見る。"""
    found = edit.found
    home = [
        recorder.prior(found)._replace(committed=True),
        decisions.Prior(recorder.survey.now(found).value, recorder.survey.row(found), committed=True),
    ]
    if at_home:
        return home
    here = next((one for one in opened.written(found) if one.scope == edit.place.scope), None)
    own = decisions.Prior(decisions.Value(here is not None, None if here is None else here.value), None, committed=True)
    return [own] if edit.value is write.UNSET else [own, *home]  # 上書きを消すと、決定のある値に戻る


def _write_of(edit: write.Edit) -> dict[str, Any]:
    """質問の `writes` の 1 件。"""
    value = {chosen.UNSET: True} if edit.value is write.UNSET else {chosen.VALUE: edit.value}
    return {chosen.KEY: edit.found.key, chosen.SCOPE: edit.place.scope, **value}


def _through(root: Path, asked: Asked, run: Callable[[write.Terms], dict[str, Any]]) -> dict[str, Any]:
    gate = _Gate(root, asked)
    return gate.finish(run(write.Terms(asked.if_revision, asked.by, gate)))


def set_checked(root: Path, key: str, raw: str, scope: str, asked: Asked, more: Sequence[str] = ()) -> dict[str, Any]:
    """確かめてから `write.set_value` で書き、決定を残す。"""
    return _through(root, asked, lambda terms: write.set_value(root, key, raw, scope, terms, more))


def unset_checked(root: Path, key: str, scope: str, asked: Asked) -> dict[str, Any]:
    """確かめてから `write.unset_value` で消し、決定を残す。公開の設定から外したキーは、だれも読まない値なので確かめない。"""
    if key in settings.gone_keys():
        if asked.reason is not None or asked.choice is not None:
            why = f"{key} は公開の設定から外したキーなので、決定を残さない。--reason と {chosen.CHOICE_OPTION} を付けずに消す"
            return write.refused_result(write.Refused("invalid", why))
        return write.unset_value(root, key, scope, write.Terms(asked.if_revision, asked.by))
    return _through(root, asked, lambda terms: write.unset_value(root, key, scope, terms))
