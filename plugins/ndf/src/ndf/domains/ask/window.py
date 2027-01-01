"""人との窓口のアダプター（#6487。設計は docs/ndf/detail/roles.md の「人との窓口のアダプター」）。

人との窓口は、対話の Claude Code（`cli`）と nd-factory のフロント（`screen`）の 2 つで、どちらも同じ名前の 4 つの口を持つ。
呼ぶ側（`ndf ask`・`ndf run`・`ndf supervisor`・hook）は窓口の種類で分岐せず、`of` が選んだ窓口の口だけを呼ぶ。
判断の決まり（何を誰が決めるか）は窓口によらず 1 つで、ここは出し方と見せ方だけを持つ。

| 口 | `cli` | `screen` |
| --- | --- | --- |
| 問う（`ask`） | 質問は残さず `AskUserQuestion` の入力を返す（設定の選択と提案を選ぶ質問だけは残す）。承認ゲートも `AskUserQuestion` で問う入力を返す | 質問を状態の保存先に置き、待ちの `next` を返す。承認ゲートは `AskUserQuestion` を使わず、承認待ちの行を 1 行だけ返す（#6475） |
| 回答を受ける（`receive`） | `AskUserQuestion` の回答は会話がそのまま受ける。設定の選択と提案の選択は hook が記録し、置いた質問（検証リクエスト）は `ndf ask wait` が受ける | `ndf ask wait` が回答か取り下げを受ける |
| 知らせる（`notify`） | 設定があれば `ndf notify` と同じ Slack の口へ 1 回だけ | 同じ。フロントの一覧には、置いた質問と承認の行が並ぶ |
| リンクを示す（`link`） | 本文に書く 1 行ずつの文 | 質問と承認の行の `links` の欄（`{kind, url, title}` の並び） |

子どものセッションでは、質問と承認に宛て先（`kids`）を付ける。見守る人宛てのものは、どちらの窓口でも `AskUserQuestion` で問わずに残す（#7510）。

窓口の判定は `window_kind` だけが持つ。重い部品は口の中で読む。
"""

from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Union

from ndf import contracts
from ndf.core import settings as core_settings
from ndf.core import tracker
from ndf.domains.ask import kids, proposal_ask, shape, window_kind
from ndf.domains.ask.window_kind import CLI, SCREEN

if TYPE_CHECKING:
    from ndf.domains.ask import beginner_exit

# リンクの種類（`ask.schema.json` の link の kind）
LINK_KINDS = tuple(contracts.load_schema(shape.SCHEMA)["$defs"]["link"]["properties"]["kind"]["enum"])
# ndf run と ndf supervisor が問う承認ゲートの区分（本番系へ届く操作の承認）と、版上げの PR を指す承認の対象の名前
# （ndf supervisor --approve release）
GATE_SOURCE, RELEASE = "ndf-gate:2", "release"
# 承認ゲートの選択肢
APPROVE, REJECT = "承認する", "却下する"
# PR の URL（https://github.com/<所有者>/<リポジトリ>/pull/<番号>）
_PULL = re.compile(r"(?P<repo>https://[^/\s]+/[^/\s]+/[^/\s]+)/pull/(?P<number>[1-9][0-9]*)")
_TOOL = "ask"

Target = Union[int, str]


def asking_session(env: Mapping[str, str]) -> Optional[str]:
    """打った会話のセッションの ID。会話の外なら None。"""
    return env.get("CLAUDE_CODE_SESSION_ID")


def target_name(target: Target, ticket: Optional[tracker.TicketLink] = None) -> str:
    """承認の対象（Issue の番号か `release`）の、人が読む名前。`ticket` は Redmine のチケットなら、その名前と URL（#7145）。"""
    if target == RELEASE:
        return "版上げの PR"
    return f"#{target}" if ticket is None else ticket.name


def pinned_commit(approval: Mapping[str, Any]) -> Optional[str]:
    """版上げの PR を作らないリリースの承認の材料なら、タグを作るコミットの URL。ほかの承認では None（#7133）。"""
    return str(approval["commit"]) if approval.get("pr") == "" else None


def _gate_name(gate: Gate) -> str:
    """問う承認ゲートの対象の、人が読む名前。PR を作らないリリースは、バージョンとコミットで呼ぶ。"""
    commit = pinned_commit(gate.approval)
    return target_name(gate.target, gate.ticket) if commit is None else f"バージョン {gate.approval['version']}（{commit}）"


def supervisor_answer(target: Target, head: Any, guardian: bool = False) -> str:
    """フロントが承認の行に回答するコマンドの文（`ndf supervisor --approve`・`--reject`）。リリースには、一部の Issue だけ直すときの書き方を添える（#7280）。
    `guardian` は見守る人宛ての承認か（#7510）。"""
    part = "。一部の Issue だけ直すなら、理由に「#<Issue の番号>: <直す所>」を 1 件ずつ改行で並べる" if target == RELEASE else ""
    return (
        f"ndf supervisor --approve {target} --head {head}{' --guardian' if guardian else ''} で承認し、"
        f"却下は ndf supervisor --reject {target} --head {head} --reason <理由> で回答する{part}"
    )


def gate_audience(target: Target, cwd: Path, env: Mapping[str, str] = os.environ) -> Optional[str]:
    """承認ゲートの宛て先。子どものセッションでなければ None（#7510）。作品へのマージは戻せるので子ども、リリースは見守る人。"""
    return kids.audience_of(core_settings.opened_from(cwd, env), None if target == RELEASE else kids.OWN_WORK)


def make_link(kind: str, url: str, title: str) -> dict[str, str]:
    """リンク 1 つ。種類が `LINK_KINDS` に無ければ `ValueError`。"""
    if kind not in LINK_KINDS:
        raise ValueError(f"リンクの種類に無い: {kind}（{'・'.join(LINK_KINDS)}）")
    return {"kind": kind, "url": url, "title": title}


def preview_link(url: str) -> dict[str, str]:
    """遊ぶ所のリンク（#6702）。"""
    return make_link("preview", url, "あそぶ")


def _approval_pull(approval: Mapping[str, Any]) -> Optional[re.Match[str]]:
    """承認の材料の PR の URL（版上げは `pr`、Issue は `pulls` の先頭）。PR の URL が無ければ None。"""
    pulls = approval.get("pulls")
    found = [approval.get("pr"), *(pulls if isinstance(pulls, list) else [])]
    return next((m for u in found if isinstance(u, str) and (m := _PULL.fullmatch(u))), None)


def approval_links(
    approval: Mapping[str, Any], issue: Optional[int] = None, ticket: Optional[tracker.TicketLink] = None
) -> list[dict[str, str]]:
    """承認の行のリンク: PR・Issue・差分・CI の結果。PR は必ず 1 つ持ち、PR が無ければ空。
    PR を作らないリリースは、出すコミットの差分と CI の結果だけを持つ（材料の `pulls` は含む PR で、承認の対象ではない。#7133）。

    Issue は PR と同じリポジトリで指す。主リポジトリでなくサブリポジトリの PR なら、そのサブリポジトリの Issue になる
    （nd-factory の #1327 と同じ筋）。`ndf run` は Issue と PR を同じリポジトリ（Issue の管理先）で扱うためである。
    Redmine のチケット（`ticket`）は、Redmine の URL で指す。URL が分からなければ、GitHub の同じ番号の Issue を指さないよう省く（#7145）。"""
    if "playtest" in approval:  # 遊んで確かめる回答を待つ（まだ PR が無い）
        return [preview_link(approval["playtest"]["url"])]
    commit = pinned_commit(approval)
    if commit is not None:
        return [make_link("diff", commit, f"コミット {str(approval['head'])[:12]}"), make_link("ci", f"{commit}/checks", "CI の結果")]
    pull = _approval_pull(approval)
    if pull is None:
        return []
    url, repo = pull.group(0), pull.group("repo")
    out = [make_link("pr", url, f"PR #{pull.group('number')}")]
    if ticket is not None:
        out += [make_link("issue", ticket.url, f"チケット {ticket.name}")] if ticket.url is not None else []
    elif issue is not None:
        out.append(make_link("issue", f"{repo}/issues/{issue}", f"Issue #{issue}"))
    diff = approval.get("diff")
    out.append(make_link("diff", diff if isinstance(diff, str) and diff else f"{url}/files", "差分"))
    out.append(make_link("ci", f"{url}/checks", "CI の結果"))
    return out


@dataclass(frozen=True)
class Gate:
    """問う承認ゲート。`target` は Issue の番号か `release`、`approval` は承認の材料（`what`・`head`・PR）、
    `rerun` は会話が人の回答を受けてから打つ `ndf run` のコマンド（`--approve` の前まで）。"""

    target: Target
    approval: Mapping[str, Any]
    rerun: str
    source: str = GATE_SOURCE
    # Redmine のチケットの承認なら、チケットの名前と URL（#7145）
    ticket: Optional[tracker.TicketLink] = None


@dataclass(frozen=True)
class Asked:
    """問うた結果。`item` は残した（か問う）質問、`summary` は会話がすること、`metrics` は窓口が添える値、`next` は待ちのコマンド。"""

    window: str
    summary: str
    item: Optional[dict[str, Any]] = None
    metrics: dict[str, Any] = field(default_factory=dict)
    next: Optional[dict[str, Any]] = None


class Window:
    """窓口の 4 つの口。`env` は会話の環境変数、`cwd` は打った所。"""

    name = ""
    # 会話が AskUserQuestion で人に問うか
    asks_in_conversation = True

    def __init__(self, env: Mapping[str, str], cwd: Optional[Path] = None) -> None:
        self.env = env
        self.cwd = Path.cwd() if cwd is None else cwd

    # --- 問う ---

    def ask(self, subject: Union[Mapping[str, Any], Gate]) -> Asked:
        """問う。`subject` は判断の材料（`ask.schema.json` の input）か検証リクエストか学ぶ問いか承認ゲート。"""
        from ndf.domains.ask import files, verify

        if isinstance(subject, Gate):
            return self._ask_gate_of(subject)
        if files.is_learn(subject):
            return self._keep_learn(subject)
        if verify.is_request(subject):
            return self._keep_request(subject)
        audience = kids.audience_of(core_settings.opened_from(self.cwd, self.env), str(subject["source"]))
        return self._leave_question(subject) if audience == kids.GUARDIAN else self._ask_question(subject)

    def _ask_gate_of(self, gate: Gate) -> Asked:
        """承認ゲートを宛て先に合わせて問う。会話の相手は子どもなので、見守る人宛てなら会話では問わない。"""
        audience = gate_audience(gate.target, self.cwd, self.env)
        if audience is None:
            return self._ask_gate(gate)
        asked = self._show_gate(gate) if audience == kids.GUARDIAN else self._ask_gate(replace(gate, source=kids.OWN_WORK))
        return replace(asked, metrics={**asked.metrics, kids.AUDIENCE: audience})

    def _ask_question(self, question: Mapping[str, Any]) -> Asked:
        raise NotImplementedError

    def _ask_gate(self, gate: Gate) -> Asked:
        raise NotImplementedError

    def _leave_question(self, question: Mapping[str, Any]) -> Asked:
        """質問を残し、会話は続けて回答を待つ。"""
        kept = self._keep(question)
        why = f"質問 {kept['id']} を出した。next を Bash の run_in_background（timeout は 7200000）で打ち、回答が来たら続きを始める"
        return Asked(self.name, why, kept, {"receiver": SCREEN}, _wait_command(kept["id"]))

    def _show_gate(self, gate: Gate) -> Asked:
        """承認ゲートは AskUserQuestion を使わず、フロントの承認待ちの行を 1 行だけ返す（回答は ndf supervisor --approve・--reject）。"""
        from ndf.domains.ask import beginner_exit

        out = beginner_exit.Exit("ask", self.cwd, self.env, ruby=True)
        head = gate.approval.get("head")
        guardian = gate_audience(gate.target, self.cwd, self.env) == kids.GUARDIAN
        what = str(gate.approval["what"]).replace("\n", " ")
        line = f"{_gate_name(gate)} の{what}の承認を待つ（先頭 {str(head)[:12]}）。{supervisor_answer(gate.target, head, guardian)}"
        links = self.link(_fixed_links(out, gate))
        metrics = {"approval_line": out.text(line), "links": links}
        out.record()
        why = "AskUserQuestion で問わずに応答を終え、フロントの回答が ndf supervisor --approve・--reject で届くのを待つ"
        return Asked(self.name, why, metrics=metrics)

    def _put(self, question: Mapping[str, Any]) -> dict[str, Any]:
        """この会話の質問として置く。"""
        from ndf.core import places

        return put_question(question, self.cwd, places.main_dir(self.cwd), asking_session(self.env), env=self.env)

    def _keep_learn(self, question: Mapping[str, Any]) -> Asked:
        """学ぶ問いは、どちらの窓口でも残すだけにする。知らせず、待ちのコマンドも返さない（#6736）。"""
        kept = self._put(question)
        why = f"学ぶ問い {kept['id']} を残した。回答は任意なので、待たずに作業を続ける"
        return Asked(self.name, why, kept, {"receiver": SCREEN})

    def _keep(self, question: Mapping[str, Any]) -> dict[str, Any]:
        kept = self._put(question)
        if not self._is_shown(kept):  # 前の質問の回答を待つ間は知らせない。回答すると一覧に出る（#6701）
            return kept
        try:
            self.notify("question", kept["question"])
        except Exception as exc:  # noqa: BLE001 外部コマンド: 知らせを送れなくても、出した質問は取り消さない（フロントの一覧に並んでいる）
            print(f"質問 {kept['id']} の知らせを送れない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return kept

    def _is_shown(self, kept: Mapping[str, Any]) -> bool:
        """置いた質問がフロントの一覧に出ているか。1 回に 1 つの利用者では、前の質問の回答を待つ間は出ない。
        見守る人宛ての質問は、子どもへの質問を待たせず、待ちもしない。"""
        from ndf.core import places
        from ndf.domains.ask import choose, intake, store

        if kids.is_for_guardian(kept) or not choose.only_choices(self.cwd, self.env):
            return True
        waiting = [
            q for q in store.questions(places.resolve("ndf-ask", self.cwd), False) if intake.shown(q) and not kids.is_for_guardian(q)
        ]
        return any(q["id"] == kept["id"] for q in choose.one_at_a_time(waiting)[0])

    def _keep_request(self, request: Mapping[str, Any]) -> Asked:
        """検証リクエストは、どちらの窓口でも残し、回答の仕方を会話が人へ伝える（回答は人だけが記録する）。"""
        from ndf.domains.ask import choose, verify

        kept = self._keep(verify.stored(request))
        guide = verify.answer_guide(kept["id"], choose.only_choices(self.cwd, self.env), kids.is_for_guardian(kept))
        why = (
            f"検証リクエスト {kept['id']} を出した。人へ検証リクエストを出したことと回答の仕方を伝える: {guide}。"
            "next を Bash の run_in_background（timeout は 7200000）で打ち、回答が来たら続きを始める"
        )
        return Asked(self.name, why, kept, {"receiver": SCREEN}, _wait_command(kept["id"]))

    def asking(self, question: Mapping[str, Any]) -> dict[str, Any]:
        """残してある質問を、会話が `AskUserQuestion` で聞くときに添える値。会話で聞かない窓口と質問では空。"""
        return {}

    # --- 回答を受ける ---

    def receive(self, ident: str) -> Any:
        """置いた質問の回答か取り下げを待つ（`store.Woke`）。`AskUserQuestion` の回答は会話がそのまま受け、ここを通らない。"""
        from ndf.core import places
        from ndf.domains.ask import store

        return store.wait_answer(places.prepare("ndf-ask", self.cwd), ident)

    # --- 知らせる ---

    def notify(self, kind: str, text: str) -> bool:
        """設定があれば `ndf notify` と同じ Slack の口へ 1 回だけ知らせる。口が無ければ送らずに偽。送れなければ `PostError`。"""
        from ndf.adapters import notify as slack
        from ndf.contracts import limits
        from ndf.core import settings as core_settings
        from ndf.domains.ask import beginner_exit

        env = core_settings.notify_env(self.cwd, {**slack.env_file_values(self.cwd, None), **self.env})
        settings = slack.slack_settings(self.cwd, None, env)
        if settings is None:
            return False
        notice = slack.Notice(kind=kind, key=kind, text=f"{text}\n{self.cwd}", cwd=self.cwd, created_at=time.time())
        out = beginner_exit.Exit("notify", self.cwd, self.env, ruby=False)
        payload = {"channel": settings.channel, "text": out.text(notice.message(settings.mention))}
        slack.slack_call("chat.postMessage", payload, settings, limits.seconds("notify.slack"))
        out.record()
        return True

    # --- リンクを示す ---

    def link(self, links: Sequence[Mapping[str, str]]) -> Any:
        raise NotImplementedError


class Cli(Window):
    """対話の Claude Code。会話を止めて `AskUserQuestion` で問う。材料は本文の文字で見せる。"""

    name = CLI

    def _ask_setting(self, question: Mapping[str, Any]) -> Asked:
        """設定の値を選ぶ質問は残し、会話で聞く。人の回答は hook（guard `setting-answer`）が記録する。
        AskUserQuestion の無い会話（Codex・人のいない実行）では、人が自分の端末で回答する。"""
        from ndf.domains.ask import conversation, setting_choice, shape

        if not window_kind.has_ask_tool(self.env):
            return self._keep_setting(question)
        shown, metrics, how = self._conversation(setting_choice.with_writes_in_options(question))
        labels = {shape.shown_label(o, shape.recommended_option(shown)): o["label"] for o in shown["options"]}
        kept = self._put({**question, **conversation.asked_fields(metrics["ask_user_question"], labels)})
        why = (
            f"質問 {kept['id']} を残した。{how}。入力は変えない（変えた質問の回答は記録しない）。人が選ぶと、hook が回答を記録したことを伝える。"
            f"記録したと伝わらなければ、人へ回答の仕方を伝える: {setting_choice.how_to_choose(kept)}"
        )
        return Asked(self.name, why, kept, metrics)

    def _keep_setting(self, question: Mapping[str, Any]) -> Asked:
        from ndf.domains.ask import setting_choice

        kept = self._keep(question)
        why = (
            f"質問 {kept['id']} を出した。人へ質問の中身と回答の仕方を伝える: {setting_choice.how_to_choose(kept)}。"
            "next を Bash の run_in_background（timeout は 7200000）で打ち、回答が来たら続きを始める"
        )
        return Asked(self.name, why, kept, {"receiver": SCREEN}, _wait_command(kept["id"]))

    def _ask_proposal(self, question: Mapping[str, Any]) -> Asked:
        """提案を選ぶ質問は残し、会話で聞く。人の回答は hook（guard `setting-answer`）が記録する。
        AskUserQuestion の無い会話では、人が自分の端末で回答する。"""
        in_conversation = window_kind.has_ask_tool(self.env)
        kept = self._put(question) if in_conversation else self._keep(question)
        how = proposal_ask.where_to_answer(kept, self._proposal_step(kept))
        if not in_conversation:
            why = f"質問 {kept['id']} を出した。人へ質問の中身と回答の仕方を伝える: {how}"
            following = "next を Bash の run_in_background（timeout は 7200000）で打ち、回答が来たら続きを始める"
            return Asked(self.name, f"{why}。{following}", kept, {"receiver": SCREEN}, _wait_command(kept["id"]))
        why = (
            f"質問 {kept['id']} を残した。metrics.ask_user_question を、変えずに入力にして AskUserQuestion で聞く（変えた質問の回答は記録しない）。"
            f"hook が回答を記録したことを伝える。伝わらなければ、人へ回答の仕方を伝える: {how}"
        )
        return Asked(self.name, why, kept, {"receiver": "none", **self.asking(kept)})

    def _proposal_step(self, kept: Mapping[str, Any]) -> Optional[int]:
        """提案を 1 件ずつ聞く利用者なら、次に聞く番号。"""
        from ndf.core import places
        from ndf.domains.ask import choose

        return proposal_ask.next_number(places.resolve("ndf-ask", self.cwd), kept) if choose.only_choices(self.cwd, self.env) else None

    def asking(self, question: Mapping[str, Any]) -> dict[str, Any]:
        from ndf.domains.ask import beginner_exit, files

        is_open = proposal_ask.is_proposal(question) and question["state"] == files.WAITING
        if not is_open or kids.is_for_guardian(question) or not window_kind.has_ask_tool(self.env):
            return {}
        return {"ask_user_question": proposal_ask.asking_input(beginner_exit.shown_question(question), self._proposal_step(question))}

    def _ask_question(self, question: Mapping[str, Any]) -> Asked:
        from ndf.domains.ask import setting_choice

        if setting_choice.is_choice(question):
            return self._ask_setting(question)
        if proposal_ask.is_proposal(question):
            return self._ask_proposal(question)
        shown, metrics, how = self._conversation(question)
        return Asked(self.name, f"質問の受け手（フロント）が無いので、質問を残していない。{how}", shown, metrics)

    def _conversation(self, question: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
        """会話で聞くときの、人へ見せる質問・窓口が添える値・聞き方の文。"""
        from ndf.domains.ask import beginner_exit, brief, shape

        question = beginner_exit.shown_question(beginner_exit.fixed_question(question, "ask", self.cwd, self.env))
        shown_links = brief.projected(question)
        lines = self.link(shown_links["links"] if "links" in shown_links else [])
        shown = f"本文に次のリンクを 1 行ずつ書く: {' / '.join(lines)}。" if lines else ""
        how = f"材料（metrics.material_text）を応答の本文に書いてから、{shown}metrics.ask_user_question を入力にして AskUserQuestion で聞く"
        words = beginner_exit.Exit("ask", self.cwd, self.env, ruby=False)
        asking = shape.standard_question({**question, "question": brief.question_with_brief(question, words.text)})
        metrics = {"receiver": "none", "ask_user_question": asking, "material_text": brief.full_text(question), "link_lines": lines}
        return question, metrics, how

    def _ask_gate(self, gate: Gate) -> Asked:
        from ndf.domains.ask import beginner_exit, brief

        out = beginner_exit.Exit("ask", self.cwd, self.env, ruby=False)
        what = f"{_gate_name(gate)} の{gate.approval['what']}"
        options = [
            {"label": out.text(APPROVE), "description": out.text(f"{gate.rerun} --approve で続ける")},
            {"label": out.text(REJECT), "description": out.text(f"{gate.rerun} --reject <理由> で続ける")},
        ]
        # 前の形の記録の材料は見出しと中身の並び（`brief`）を持たない
        lead = gate.approval["brief"] if "brief" in gate.approval else []
        asking = out.text(brief.led(f"{what}を承認するか（材料は approval）", lead))
        row = {"question": asking, "header": out.text("承認"), "multiSelect": False, "options": options}
        asked = {"questions": [row], "metadata": {"source": gate.source}}
        lines = self.link(_fixed_links(out, gate))
        out.record()
        why = f"{what}を、材料とリンクを本文に書いてから ask_user_question を入力にして AskUserQuestion で問う"
        return Asked(self.name, why, metrics={"ask_user_question": asked, "link_lines": lines})

    def link(self, links: Sequence[Mapping[str, str]]) -> list[str]:
        return [f"{row['title']}: {row['url']}" for row in links]


class Screen(Window):
    """nd-factory のフロント。質問を置いて会話は続け、人は一覧から好きなときに回答する。材料はリンクで渡す。"""

    name = SCREEN
    asks_in_conversation = False

    def _ask_question(self, question: Mapping[str, Any]) -> Asked:
        return self._leave_question(question)

    def _ask_gate(self, gate: Gate) -> Asked:
        return self._show_gate(gate)

    def link(self, links: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
        return [dict(row) for row in links]


def _gate_issue(target: Target) -> Optional[int]:
    return target if isinstance(target, int) else None


def _fixed_links(out: beginner_exit.Exit, gate: Gate) -> list[dict[str, str]]:
    """承認ゲートのリンク。見出しだけを利用者の段階に合わせる。"""
    return [{**row, "title": out.text(row["title"])} for row in approval_links(gate.approval, _gate_issue(gate.target), gate.ticket)]


def _wait_command(ident: str) -> dict[str, Any]:
    from ndf.contracts import result

    return result.command(_TOOL, "wait", ident)


def put_question(
    question: Mapping[str, Any],
    cwd: Path,
    repo: Path,
    session: Optional[str] = None,
    intake: Optional[Mapping[str, Any]] = None,
    env: Mapping[str, str] = os.environ,
) -> dict[str, Any]:
    """問う口の、質問を一覧（`cwd` から見た状態の保存先）に置く部分。`repo` は質問に残すリポジトリ。置いた質問を返す。

    会話の外で動く `ndf supervisor` は会話を止めて問えないので、窓口によらずここで置く。オーガナイザーとフロントは
    `ndf supervisor --status` の `asks` で読み、知らせは計画の知らせ（`notify`）が送る。
    `intake`（`intake.entry`）があれば、オーガナイザーの受け付けに置き、捌かれるまでフロントに出さない（#6518）。
    段階のある利用者には、直した文を元の文に添えて残す（#6700。人へ見せる所が `beginner_exit.shown_question` で差し替える）。
    子どものセッションの質問には宛て先を付ける。見守る人宛ての文は、子どもの段階に合わせて直さない（#7510）。"""
    from ndf.core import places
    from ndf.domains.ask import beginner_exit, store

    if kids.AUDIENCE not in question:  # 理由を選ぶ質問は、元の検証リクエストの宛て先を持って来る
        audience = kids.audience_of(core_settings.opened_from(cwd, env), str(question["source"]))
        question = question if audience is None else {**question, kids.AUDIENCE: audience}
    fixed = dict(question) if kids.is_for_guardian(question) else beginner_exit.fixed_question(question, "ask", cwd, env)
    kept = fixed if intake is None else {**fixed, "intake": dict(intake)}
    return store.keep_question(places.prepare("ndf-ask", cwd), kept, repo, session)


def of(env: Mapping[str, str], cwd: Optional[Path] = None) -> Window:
    """会話の窓口。会話を起動したフロントがあれば `screen`、無ければ `cli`（`window_kind`）。"""
    return (Screen if window_kind.kind_of(env) == SCREEN else Cli)(env, cwd)
