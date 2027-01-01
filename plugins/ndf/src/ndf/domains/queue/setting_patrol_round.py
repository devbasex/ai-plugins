"""設定の見回りの 1 回の調べ（`ndf supervisor --setting-patrol`。#7953。設計は issues/7718/design.md の「処理の流れ」）。計画が子のプロセスで起動する。

1. 前に出した質問の回答と取り下げを、覚え書き（`setting_patrol_book`）へ写す。「行う」「行わない」は記録し、PC と個人の設定はここで書く
2. ベースブランチの先頭の設定・決定の記録・リポジトリの事実を読み、見つけたことと数を求める
3. この回に出す質問と Issue を選ぶ（`setting_patrol_pick`）
4. 質問を出す。AI を呼ぶのは、ここで下書きを書かせるときと、PC と個人の設定の値を決めさせるときだけである
5. 数と、作る Issue の題と本文を、結果 JSON で計画へ返す。Issue を作るのは計画の側（`setting_patrol`）である

`phase` の値は書かない。食い違いを #7714 と同じ質問で聞き、選ばれた結果を、値と決定を残すコマンドにして Issue に載せる。
"""

from __future__ import annotations

import json
import time
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli, identity
from ndf.adapters.git import Git, GitError
from ndf.contracts import limits, result
from ndf.core import json_files, places, setting_questions, settings
from ndf.core import setting_decisions as core
from ndf.core.approval_route import PHASE
from ndf.domains.ask import files, setting_choice, store
from ndf.domains.project import setting_questions as sq
from ndf.domains.project.measure_ci import Gh
from ndf.domains.project.phase_facts import Read
from ndf.domains.queue import debt_run, release_run
from ndf.domains.queue import setting_patrol_answers as answering
from ndf.domains.queue import setting_patrol_asks as asks
from ndf.domains.queue import setting_patrol_counts as counts
from ndf.domains.queue import setting_patrol_drafts as drafts
from ndf.domains.queue import setting_patrol_pick as pick
from ndf.domains.queue.setting_patrol_book import Answer, Asked, Gap, Rest, Resting, is_since, load_book, same_facts
from ndf.domains.queue.setting_patrol_issue import Load, issue_text
from ndf.domains.release.workspace import workspace
from ndf.domains.run.spend import Spend
from ndf.domains.settings import answers, decide, findings
from ndf.domains.settings import survey as sv
from ndf.domains.settings.decisions import Survey

# 結果 JSON の tool と、計画がこの子のプロセスを起動するオプション
TOOL = cli.tool_of(f"{__package__}.cli")
OPTION = "--setting-patrol"
LIMIT = "queue.setting-patrol"
# 結果の metrics のキーと、計画のリポジトリの項目
KEY = "setting_patrol"
# 計画が書く入力・起動したプロセスの記録・標準出力・標準エラーのファイル（`ndf run` の記録の保存先の中）
IN, STARTED, OUT, ERR = "settings-run.in.json", "settings-run.json", "settings-run.out", "settings-run.err"
# 「NDF の設定を行うか」への回答が、どちらでもなかったか取り下げられた（記録には残さない）
WITHDRAWN = str(Rest.WITHDRAWN)
_NO_QUESTION = "（人への質問は無い）"


def _asks_phase(question: str) -> bool:
    """質問の表の ID `question` が、段階の質問か。"""
    return question in setting_questions.owning_questions(PHASE, setting_questions.question_table().values())


class RoundError(Exception):
    """調べを続けられない。次の間隔でやり直す。"""


class Told(NamedTuple):
    """計画が渡すもの。`issue` は最後に作った設定の Issue（番号・載せたキー `keys`・対応の項目 `items`・開いているか `open`。無ければ None）、
    `others` は、ほかに開いている設定の Issue（ほかのマシンが作ったものと、置き換える前の題のもの）があるか、`rows` は数の並び、`sent` はまとまりごとの最後に人へ通知した知らせ、
    `sub` はサブリポジトリとして計画に入っているか。"""

    at: str
    periodic: bool
    issue: Optional[Mapping[str, Any]] = None
    others: bool = False
    rows: Sequence[counts.Row] = ()
    sent: Mapping[counts.Part, counts.Notice] = {}
    sub: bool = False


class _Round:
    """1 回の調べ。`top` はベースブランチの先頭を取り出した作業場所、`main` は clone したディレクトリ。"""

    def __init__(self, main: Path, top: Path, folder: Path, told: Told, read: Optional[Read], repo: Optional[str]) -> None:
        self.main, self.top, self.folder, self.told = main, top, folder, told
        self.deadline = time.monotonic() + limits.seconds(LIMIT)
        self.read = read if read is not None else Gh(main, "", self.deadline).get
        self.repo, self.ask_folder = repo, places.prepare("ndf-ask", main)
        self.book = load_book(folder)
        self.troubles: list[str] = []
        self.spent = Spend()
        survey = Survey(top)
        facts = findings.read_repo_facts(survey, self.deadline, self.read, repo)
        self.place = drafts.Place(survey, facts, survey.facts, self.deadline, self.read, repo)

    @property
    def survey(self) -> Survey:
        return self.place.survey

    def run(self) -> dict[str, Any]:
        for ident, asked in list(self.book.asks.items()):
            question = store.question_of(self.ask_folder, ident)
            if question is None or question["state"] != files.WAITING:
                self._settle(asked, question)
                del self.book.asks[ident]
                self.book.save(self.folder)  # 回答の選択は 1 回しか使えないので、写すたびに残す
        self.place = self.place._replace(survey=Survey(self.top, self.place.coarse))  # 回答で変わった PC の設定を読み直す
        states = [*self.survey.judged_in(True), *self.survey.judged_in(False)]
        every = findings.all_findings(self.survey, self.place.facts, self.deadline, self.read)
        names = {key for one in every for key in one.keys}
        self._settle_closed_issue({one.key: one for one in states}, names)
        self._forget_decided(names)
        found = self._fresh(every)
        self._keep_setup()
        given = self._given(found, states)
        if self.told.sub and self.book.setup != setting_choice.YES:
            self.book.save(self.folder)
            return self._silent_result(states, pick.faults_of(given))
        picked = pick.pick_round(given)
        self._ask(picked.asks)
        issue = self._issue(picked.issue, found)
        self.book.save(self.folder)
        return self._result(states, issue)

    # --- 回答を写す ---

    def _stopped(self) -> bool:
        return self.book.setup in (setting_choice.NO, WITHDRAWN)

    @property
    def _facts(self) -> dict[str, Any]:
        """前提と、NDF のバージョン。組めなかった質問は、NDF が新しくなったときにも組み直す。"""
        return {**self.place.coarse, "version": identity.version_of(identity.ROOT)}

    def _rest(
        self, keys: Collection[str], why: Rest, detail: str, at: Optional[str] = None, facts: Optional[Mapping[str, Any]] = None
    ) -> None:
        for key in keys:
            self.book.resting[key] = Resting(why, detail, at or self.told.at, self.place.coarse if facts is None else facts)

    def _settle(self, asked: Asked, question: Optional[Mapping[str, Any]]) -> None:
        """終わった質問 1 件。`question` が None なら、質問の記録が無くなっている。"""
        answered = question is not None and question["state"] == files.ANSWERED
        if asked.question == setting_choice.SETUP:
            self.book.setup = self._record_setup(question) if question is not None and answered else WITHDRAWN
            return
        if question is not None and answered:
            self._settle_answered(asked, question)
        else:
            for key in asked.keys:  # 聞き直した質問の、AI が決めるキーは、Issue に戻さない
                back = asked.gaps is None or core.decider_of(settings.definition(key)) == core.HUMAN
                self._rest([key], Rest.WITHDRAWN if back else Rest.UNSETTLED, "質問が、回答なしで取り下げられた")

    def _settle_answered(self, asked: Asked, question: Mapping[str, Any]) -> None:
        if _asks_phase(asked.question):
            self._settle_phase(question)
        elif asked.question == pick.REPAIR:
            self._settle_repair(asked, question)
        elif asked.gaps is not None:
            self._take(answering.settle_gaps(question, asked.gaps), question, {key: gap.now for key, gap in asked.gaps.items()}, True)
        elif asked.material is not None:
            self._take(answering.settle_answers([answering.Answered(question, asked.material)]), question, asked.material.now)
        self._keep_seen(asked.facts, question["id"])

    def _keep_seen(self, facts: Mapping[str, Any], ident: str) -> None:
        """質問 `ident` の回答から決まったことに、人が見た前提を添える。"""
        book = self.book
        book.outcomes = {key: one._replace(facts=facts) if one.ident == ident else one for key, one in book.outcomes.items()}
        if book.phase is not None and book.phase.ident == ident:
            book.phase = book.phase._replace(facts=facts)

    def _record_setup(self, question: Mapping[str, Any]) -> str:
        """「NDF の設定を行うか」への回答を記録する。どちらでもない文での回答は、断りとは記録しない。"""
        picked = answering.setup_choice(question)
        self.book.setup_reason = question["answer"]["note"]
        if picked is None:
            return WITHDRAWN
        kept = self.survey.record.setup
        if kept is None or kept["choice"] != picked:
            got = decide.record_setup(self.main, picked, None, question["id"])
            if got["status"] != result.OK:
                raise RoundError(f"「NDF の設定を行うか」への回答を記録できない: {got['summary']}")
        return picked

    def _settle_phase(self, question: Mapping[str, Any]) -> None:
        """段階の質問への回答。値は書かず、値と決定を残すコマンドを Issue に載せるために覚える。"""
        said = question["answer"]
        row = next((w for w in question[setting_choice.FIELD]["writes"] if w["option"] == said["option"]), None)
        if row is None:
            self._rest([PHASE], Rest.UNSETTLED, f"選択肢でない文で回答した: {files.said(said)}")
            return
        now = self.survey.now(settings.definition(PHASE)).value
        value = now if setting_choice.UNSET in row else core.Value(True, row[setting_choice.VALUE])
        if self._stopped() and value == now:
            self._rest([PHASE], Rest.KEPT, files.said(said), said["at"])
        else:
            self.book.phase = Answer(value, question["id"], files.said(said), said["at"], value == now)

    def _settle_repair(self, asked: Asked, question: Mapping[str, Any]) -> None:
        said = question["answer"]
        if said["option"] != drafts.FIX:
            self._rest(asked.keys, Rest.KEPT, files.said(said), said["at"])
            return
        self._rest(asked.by_hand, Rest.MIGRATE, f"人が消してよいと回答した。{drafts.BY_HAND}", said["at"])
        fixed = [key for key in asked.keys if key not in asked.by_hand]
        self.book.outcomes |= {key: Answer(None, question["id"], files.said(said), said["at"]) for key in fixed}

    def _take(self, settled: answering.Settled, question: Mapping[str, Any], now: Mapping[str, core.Now], again: bool = False) -> None:
        """回答から決まったことを、書くもの・聞き直すもの・聞かないものに分ける。`now` は質問を出したときの値、`again` は、聞き直した質問への回答か。"""
        said, at = files.said(question["answer"]), question["answer"]["at"]
        personal = [key for key in (*settled.decided, *settled.for_ai) if pick.is_personal(key)]
        if personal:
            self._record_personal(settled)
        digests = _picked_digests(question)
        for key, one in settled.decided.items():
            if key in personal:
                continue
            same = one.value == now[key].value
            if self._stopped() and same:  # 「行わない」の後は、直すと回答したものだけを Issue にする
                self._rest([key], Rest.KEPT, said, at)
            else:
                self.book.outcomes[key] = Answer(one.value, question["id"], said, at, same, digests.get(key))
        self.book.context |= {key: one for key, one in settled.for_ai.items() if key not in personal}
        if again:
            self._rest(settled.kept, Rest.UNSETTLED, f"聞き直しても、回答から値が決まらない: {said}", at)
        else:
            self.book.gaps |= {key: Gap(one, at) for key, one in settled.kept.items()}

    def _record_personal(self, settled: answering.Settled) -> None:
        """PC と個人の設定の値と決定を、この PC に残す。残せなかったキーは、前提が変わるまで聞かない。"""
        got = answering.record_personal(self.main, settled, drafts.ai_sources(self.place))
        self.spent += got.spent
        for key, why in got.refused.items():
            self._rest([key], Rest.UNSETTLED, f"この PC に残せない: {why}")

    # --- 前の Issue と、済んだこと ---

    def _settle_closed_issue(self, states: Mapping[str, core.Judged], names: Collection[str]) -> None:
        """記録なしで閉じた設定の Issue のキーを、1 回だけ人に聞き直す側へ移す。Issue には戻さない。`names` は、見つけたことのあるキーと名前。"""
        issue = self.told.issue
        if issue is None or issue["open"]:
            return
        why = f"載せた Issue #{issue['number']} が、決定を記録せずに閉じた"
        self.book.items = sorted({*self.book.items, *issue["items"]})
        for key in issue["keys"]:
            answer = self.book.phase if key == PHASE else self.book.outcomes.pop(key, None)
            if key == PHASE:
                self.book.phase = None
            if key not in states:
                undone = key in names
            elif answer is not None:
                undone = not self._decided_since(key, answer.at)
            else:
                undone = states[key].state == core.UNDECIDED
            if not undone:
                continue
            if key == PHASE or key not in states:
                self._rest([key], Rest.UNSETTLED, why)
            else:
                now = self.survey.now(settings.definition(key))
                self.book.gaps[key] = Gap(asks.Left(now, answers.UNRECORDED, why, ()), self.told.at)

    def _decided_since(self, key: str, at: str) -> bool:
        """`at` より後に、キーの決定が記録されたか。"""
        row = self.survey.row(settings.definition(key)) if key in settings.definitions() else None
        return row is not None and is_since(row["at"], at)

    def _forget_decided(self, names: Collection[str]) -> None:
        """決定が記録されたキーと、直って見つからなくなった名前と、前提の変わったキーを、覚え書きから外す。"""
        book, now = self.book, self._facts
        book.outcomes = {
            key: one
            for key, one in book.outcomes.items()
            if not self._decided_since(key, one.at) and (one.value is not None or key in names)
        }
        book.gaps = {key: one for key, one in book.gaps.items() if not self._decided_since(key, one.at)}
        book.resting = {
            key: one for key, one in book.resting.items() if not self._decided_since(key, one.at) and same_facts(one.facts, now)
        }
        known = settings.definitions()
        book.context = {key: one for key, one in book.context.items() if self.survey.row(known[key]) is None}
        if book.phase is not None and self._decided_since(PHASE, book.phase.at):
            book.phase = None

    def _fresh(self, found: Sequence[sv.Finding]) -> list[sv.Finding]:
        """見つけたことから、もう扱ったものを除く: 記録なしで閉じた Issue に載せた対応の項目・決めたときから前提の変わっていない食い違い・
        人が今のままにすると回答したか、聞き直しても決まらないもの（取り下げた質問のキーは、選ぶ側が分ける）。"""
        rows = {key: row for key, one in settings.definitions().items() if (row := self.survey.row(one)) is not None}
        self._see(rows)
        closed = {key for key, one in self.book.resting.items() if one.why != Rest.WITHDRAWN}
        out = []
        for one in found:
            if (item := _open_item(one)) is not None and item in self.book.items:
                continue
            done = self._done_keys(one, closed, rows)
            if not done or len(done) < len(one.keys):
                out.append(one._replace(keys=tuple(key for key in one.keys if key not in done)))
        return out

    def _done_keys(self, one: sv.Finding, closed: Collection[str], rows: Mapping[str, Any]) -> set[str]:
        """見つけたことのキーのうち、もう扱ったもの。`closed` は聞き直さないキー、`rows` はキー → 決定の記録。"""
        return {key for key in one.keys if key in closed or (one.kind == sv.MISMATCH and self._accepted(key, rows, one.facts))}

    def _see(self, rows: Mapping[str, Any]) -> None:
        """決定の記録ごとに、初めて見たときの前提を覚え書きに残す。記録が新しくなったら、今の前提で残し直す。"""
        known = self.book.seen
        self.book.seen = {
            key: known[key] if key in known and known[key][0] == row["at"] else (row["at"], self.place.coarse) for key, row in rows.items()
        }

    def _accepted(self, key: str, rows: Mapping[str, Any], facts: Mapping[str, Any]) -> bool:
        """今の値に決めてあり、決めたときから前提が変わっていないか。食い違いの事実 `facts` を記録の前提に残した決定は、調べが照らして
        変わったものだけを返すので、覚え書きでは見ない。"""
        if key not in rows or core.value_in(rows[key]) != self.survey.now(settings.definition(key)).value:
            return False
        if not facts.keys().isdisjoint(rows[key][core.PREMISES]):
            return False
        return same_facts(self.book.seen[key][1], self.place.coarse)

    # --- この回に出すもの ---

    def _keep_setup(self) -> None:
        """記録した「行う」「行わない」を、覚え書きより優先する（人が `ndf settings setup` で始めたか、ほかの PC で回答した）。"""
        if self.survey.record.setup is not None:
            self.book.setup = self.survey.record.setup["choice"]
            self.book.setup_reason = self.survey.record.setup.get("reason")
        if self.book.setup != setting_choice.YES:
            self.book.started = False

    def _setup(self) -> pick.Setup:
        if self.book.setup == setting_choice.YES:
            return pick.Setup.YES if self.book.started else pick.Setup.STARTED
        if self.book.setup is None:
            return pick.Setup.UNASKED
        return pick.Setup.NO if self.book.setup == setting_choice.NO else pick.Setup.WITHDRAWN

    def _open_asks(self) -> list[pick.OpenAsk]:
        """回答を待つ設定の質問。会話や #7714 の手順が出したものも数える。"""
        mine = [pick.OpenAsk(one.question, one.keys, one.bundled) for one in self.book.asks.values()]
        waiting = [q for q in store.questions(self.ask_folder, False) if setting_choice.is_choice(q) and q["repo"] == str(self.main)]
        return mine + [_open_ask(q) for q in waiting if q["id"] not in self.book.asks]

    def _issue_keys(self) -> Optional[Collection[str]]:
        """開いている設定の Issue に載ったキー。ほかが作った Issue のキーは分からないので空。開いていなければ None。"""
        issue = self.told.issue
        if issue is not None and issue["open"]:
            return list(issue["keys"])
        return [] if self.told.others else None

    def _given(self, found: Sequence[sv.Finding], states: Sequence[core.Judged]) -> pick.Given:
        return pick.Given(
            found,
            states,
            self._setup(),
            self._open_asks(),
            self._issue_keys(),
            [*self.book.outcomes, *([PHASE] if self.book.phase is not None else [])],
            self.book.gaps.keys(),
            self.book.resting.keys(),
        )

    def _ask(self, picked: Sequence[pick.Ask]) -> None:
        """質問を出す。方針と運用の質問は、まとめて 1 回の呼び出しで下書きを書かせる。"""
        bundled = self._setup() is pick.Setup.STARTED
        table = [one for one in picked if one.question in setting_questions.question_table() and not _asks_phase(one.question)]
        alone = [one for one in table if one.decider == core.AI]
        for one in alone:
            left = {key: self._own_choice(key, one) for key in one.keys}
            self._record_personal(answering.Settled({}, {}, left))
        drafted = self._draft([one for one in table if one not in alone])
        for one in picked:
            if one in alone:
                continue
            try:
                self._ask_one(one, drafted, bundled)
            except (drafts.Unaskable, ValueError) as exc:
                self._rest(one.keys, Rest.UNSETTLED, f"質問「{one.question}」を組めない: {exc}", facts=self._facts)
        if bundled and drafted.failed is None:
            self.book.started = True

    def _own_choice(self, key: str, one: pick.Ask) -> asks.Left:
        now = self.survey.now(settings.definition(key))
        return asks.Left(now, answers.NO_RULE, _NO_QUESTION, drafts.found_lines(self.place, one.findings))

    def _draft(self, picked: Sequence[pick.Ask]) -> asks.Drafted:
        if not picked:
            return asks.Drafted({}, {})
        got = asks.draft_asks(drafts.draft_subjects(self.place, picked), drafts.ai_sources(self.place))
        self.spent += got.spent
        if got.failed is not None:
            self.troubles.append(f"質問の下書きを AI に書かせられない: {got.failed}")
        return got

    def _ask_one(self, one: pick.Ask, drafted: asks.Drafted, bundled: bool) -> None:
        plain = {setting_choice.SETUP: self._ask_setup, pick.REPAIR: self._ask_repair, setting_choice.GAPS: self._ask_gaps}
        if one.question in plain:
            plain[one.question](one)
        elif _asks_phase(one.question):
            self._put(one, drafts.phase_ask(self.place), bundled=bundled)
        elif one.question in drafted.asks:
            made = drafted.asks[one.question]
            self._put(one, made.question, bundled=bundled, material=made.material)
        elif drafted.failed is None:
            raise drafts.Unaskable(drafted.unasked[one.question])

    def _ask_repair(self, one: pick.Ask) -> None:
        self._put(one, drafts.repair_ask(self.place, one), by_hand=drafts.names_by_hand(one))

    def _ask_setup(self, one: pick.Ask) -> None:
        left = [one.key for one in self.survey.judged_in(True) if one.state == core.UNDECIDED]
        people = [key for key in left if core.decider_of(settings.definition(key)) == core.HUMAN]
        table = setting_questions.question_table().values()
        questions = len({setting_questions.owning_questions(key, table)[0] for key in people})
        issues = -(-len(left) // int(limits.value(pick.ISSUE_LIMIT, "count")))
        why = "だれがなぜ決めたか分からない設定が多いので、始めにまとめて決めると、後から 1 つずつ聞かれずに済む"
        self._put(one, sq.setup_draft(len(left), questions, issues, why))

    def _ask_gaps(self, one: pick.Ask) -> None:
        left = {key: self.book.gaps[key].left for key in one.keys}
        got = asks.draft_gaps(left, drafts.ai_sources(self.place))
        self.spent += got.spent
        if got.failed is not None:
            self.troubles.append(f"聞き直す質問の下書きを AI に書かせられない: {got.failed}")
            return
        for key in one.keys:
            del self.book.gaps[key]
        if got.ask is None:
            self._rest(one.keys, Rest.UNSETTLED, "回答から値が決まらず、選んでもらう値の案も作れない")
        else:
            self._put(one, got.ask.question, gaps=got.ask.gaps)

    def _put(self, one: pick.Ask, question: Mapping[str, Any], **kept: Any) -> None:
        ident = drafts.put_ask(self.main, question, self.repo)["id"]
        self.book.asks[ident] = Asked(one.question, one.keys, facts=self.place.coarse, **kept)
        self.book.save(self.folder)

    def _issue(self, picked: Optional[pick.Issue], found: Sequence[sv.Finding]) -> Optional[dict[str, Any]]:
        """作る Issue の題・本文・載せたキーと対応の項目。段階の質問への回答があれば、値を選んだキーと一緒に載せる。"""
        phase = self.book.phase
        if self._issue_keys() is not None or (picked is None and phase is None):
            return None
        keys = [] if picked is None else list(picked.keys)
        known = settings.definitions()
        now = {key: self.survey.now(known[key]) for key in (*keys, PHASE) if key in known}
        used = [] if picked is None else list(picked.findings)
        items = [item for one in used if (item := _open_item(one)) is not None]
        said = list(dict.fromkeys(self.book.context[key].said for key in keys if key in self.book.context))
        mismatched: dict[str, dict[str, Any]] = {}
        for one in found:
            for key in one.keys:
                mismatched.setdefault(key, {}).update(one.facts)
        load = Load(keys, used, now, self.book.outcomes, phase, said, list(dict.fromkeys(items)), mismatched)
        title, body = issue_text(load, self.told.at)
        return {"title": title, "body": body, "keys": [*keys, *([PHASE] if phase is not None else [])], "items": list(load.items)}

    # --- 結果 ---

    def _result(self, states: Sequence[core.Judged], issue: Optional[Mapping[str, Any]]) -> dict[str, Any]:
        seen = counts.Survey(self.told.at, self.told.periodic, states)
        notices = counts.undecreased(self.told.rows, seen, self._held(issue))
        waiting = [store.present_question(self.ask_folder, ident) for ident in self.book.asks]
        needless = {one.key for one in states if one.state == core.NOT_NEEDED}
        return {
            "at": self.told.at,
            "setup": self.book.setup,
            "setup_reason": self.book.setup_reason,
            "rows": [row._asdict() for row in counts.added(self.told.rows, seen)],
            "notices": {part: one._asdict() for part, one in notices.items()} if self.told.periodic else None,
            "sent": {part: one._asdict() for part, one in {**self.told.sent, **counts.to_send(notices, self.told.sent)}.items()},
            "asks": [{"id": q["id"], "question": self.book.asks[q["id"]].question, "text": drafts.ask_text(q)} for q in waiting],
            "issue": issue,
            "left": [
                {"key": key, "why": one.why, "detail": one.detail} for key, one in sorted(self.book.resting.items()) if key not in needless
            ],
            "found": None,
            "troubles": self.troubles,
            "usage": self.spent.fields(),
        }

    def _silent_result(self, states: Sequence[core.Judged], faults: Sequence[sv.Finding]) -> dict[str, Any]:
        """質問も Issue も出さないサブリポジトリの結果。`found` は、オーガナイザーへ渡す見つけたことと場所。数が減らないことは人へ知らせない。"""
        found = [{"what": one.text, "where": "・".join(dict.fromkeys([*one.keys, *(t.where for t in one.evidence)]))} for one in faults]
        return {**self._result(states, None), "asks": [], "notices": {}, "sent": {}, "found": found}

    def _is_open(self, issue: Mapping[str, Any]) -> bool:
        """この回に作る Issue か、開いている前の Issue か。"""
        return issue is not self.told.issue or bool(issue["open"])

    def _asking(self, every: set[str]) -> set[str]:
        """回答を待つキー。設定を始めるかの質問を待つ間は、決めていないキーのすべて（`every`）。"""
        waits = self._open_asks()
        asked = {key for one in waits for key in one.keys}
        return asked | every if any(one.question == setting_choice.SETUP for one in waits) else asked

    def _held(self, issue: Optional[Mapping[str, Any]]) -> dict[counts.Reason, set[str]]:
        """決めていないキーが減らない理由 → 当たるキー。"""
        every = {found.key for found in settings.definitions().values() if core.record_home(found) == settings.REPO}
        resting = {why: {key for key, one in self.book.resting.items() if one.why == why} for why in Rest}
        return {
            counts.Reason.ANSWER: self._asking(every),
            counts.Reason.ISSUE: {key for one in (self.told.issue, issue) if one is not None and self._is_open(one) for key in one["keys"]},
            counts.Reason.WITHDRAWN: resting[Rest.WITHDRAWN] | (every if self.book.setup == WITHDRAWN else set()),
            counts.Reason.DECLINED: every if self.book.setup == setting_choice.NO else set(),
            counts.Reason.UNSETTLED: resting[Rest.UNSETTLED] | self.book.gaps.keys(),
        }


def _picked_digests(question: Mapping[str, Any]) -> dict[str, str]:
    """選ばれた選択肢の、キー → 差分のハッシュ。"""
    picked = question["answer"]["option"]
    rows = [w for c in question[setting_choice.FIELD][setting_choice.CHOICES] if c["option"] == picked for w in c[setting_choice.WRITES]]
    return {w[setting_choice.KEY]: w[setting_choice.DIGEST] for w in rows if setting_choice.DIGEST in w}


def _open_ask(question: Mapping[str, Any]) -> pick.OpenAsk:
    """この見回りが覚えていない、回答待ちの設定の質問。"""
    field = question[setting_choice.FIELD]
    if setting_choice.CHOICES not in field:
        key = field[setting_choice.KEY]
        return pick.OpenAsk(setting_questions.owning_questions(key, setting_questions.question_table().values())[0], [key])
    rows = [w for c in field[setting_choice.CHOICES] if setting_choice.WRITES in c for w in c[setting_choice.WRITES]]
    return pick.OpenAsk(field[setting_choice.NAME], sorted({w[setting_choice.KEY] for w in rows}))


def _open_item(finding: sv.Finding) -> Optional[str]:
    """見つけたことが残っている対応の項目なら、その ID。"""
    return next((str(trace.value) for trace in finding.evidence if trace.name == sv.OPEN_ITEM), None)


def run_round(main: Path, top: Path, folder: Path, told: Told, read: Optional[Read] = None, repo: Optional[str] = None) -> dict[str, Any]:
    """1 回の調べの結果（metrics の `setting_patrol`）。`folder` は覚え書きの保存先。`read` と `repo` は GitHub の読み方とリポジトリの名前。"""
    return _Round(main, top, folder, told, read, repo).run()


# --- 子のプロセス ---


def write_told(folder: Path, told: Mapping[str, Any]) -> None:
    """起動する調べに渡すもの（`Told` の項目）。"""
    json_files.write_json(folder / IN, dict(told))


def _read_told(folder: Path) -> Told:
    got = json_files.read_json(folder / IN)
    if got is None:
        raise RoundError("計画が渡す入力が無い")
    return Told(got["at"], got["periodic"], got["issue"], got["others"], count_rows(got["rows"]), notices_of(got["sent"]), got["sub"])


def count_rows(rows: Sequence[Mapping[str, Any]]) -> list[counts.Row]:
    return [counts.Row(row["at"], row["periodic"], {counts.Part(part): one for part, one in row["counts"].items()}) for row in rows]


def notices_of(found: Mapping[str, Mapping[str, Any]]) -> dict[counts.Part, counts.Notice]:
    return {counts.Part(part): counts.Notice(one["left"], tuple(map(counts.Reason, one["reasons"]))) for part, one in found.items()}


def main(main_dir: Path) -> dict[str, Any]:
    """`ndf supervisor --setting-patrol`: ベースブランチの先頭を一時の作業場所に取り出して調べる。"""
    try:
        folder = places.resolve("ndf-run", main_dir)
        told = _read_told(folder)
        repo_git = Git(main_dir)
        with workspace(repo_git, debt_run.patrol_base(main_dir).head) as work:
            found = run_round(main_dir, work.path, folder, told, repo=_github_name(repo_git))
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗も理由を計画へ返し、次の間隔で調べ直す
        return result.stopped(TOOL, "precondition", f"{type(exc).__name__}: {exc}")
    return result.result(TOOL, result.OK, f"NDF {identity.version_of(identity.ROOT)} で設定を調べた", metrics={KEY: found})


def _github_name(git: Git) -> Optional[str]:
    try:
        return str(git.remote_repo())
    except GitError:  # noqa: NDF401 外部コマンド: GitHub のリモートが無ければ、GitHub の事実は読めないものとして調べる
        return None


def round_result(folder: Path) -> dict[str, Any]:
    """計画が読む、終わった調べの結果。調べられていなければ `error` に理由。"""
    try:
        got = json.loads(release_run.written_last(folder / OUT))
        return {"error": got["summary"]} if got["status"] != result.OK else {"error": None, **got["metrics"][KEY]}
    except (ValueError, KeyError, TypeError):  # 落ちた調べは結果 JSON を出さない
        return {"error": f"設定の調べが結果を出さずに終わった: {release_run.written_last(folder / ERR) or '標準エラーも空'}"}
