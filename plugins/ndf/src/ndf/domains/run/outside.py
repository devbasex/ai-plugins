"""`ndf run` が呼ぶ外の口: AI（`claude -p`）・GitHub・Issue の管理先・検査のコマンド・検査で立った compose の環境の片付け。テストは `Outside` を差し替える。

Issue（チケット）の読み書きは、Issue の管理先のアダプター（`trackers.open_tracker`。GitHub Issues か Redmine）へ渡す（#6347）。

AI の起動（アカウントの選び直しと、新しい組での実行）は `ai` に分け、ここは工程ごとに Tool と回答の形を選んで呼ぶ。
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf import process_group
from ndf.adapters import ci, github, github_create, github_merge, github_queue
from ndf.adapters.git import Git
from ndf.contracts import limits
from ndf.core.converge.participants import READ_TOOLS
from ndf.domains.hooks import out_of_scope
from ndf.domains.backlog import issues_gh
from ndf.domains.project import measure_ci
from ndf.domains.run import (
    ai_samples,
    assignees as assignees_mod,
    check_waits,
    children,
    design_move,
    issue_authorship,
    issue_comments,
    issues,
    leftover,
    on_github,
    pulse,
    record,
    release_hold,
    skill_files,
    slot_waits,
    start_conditions,
    stops,
    trackers,
)
from ndf.domains.run.ai import Called, Failed, Launch, Talked, call_ai, call_talk
from ndf.domains.run.criteria_edits import Edit
from ndf.domains.run.issue_history import Histories
from ndf.domains.run.issues import Naming
from ndf.domains.run.spend import Spend
from ndf.domains.worktree import container, ndf_settings, testenv, testenv_sweep
from ndf.testing import limits as test_limits
from ndf.testing import slots, wait_marks

ANSWER_SCHEMA = ai_samples.WRITING
# 失敗の記録として AI へ渡す出力の末尾の文字数（失敗 1 件ごと）
TAIL = 12000
# 理由の文にならない文字列: 空・空白と記号だけ・値の無いことを表す語 1 つだけ（`{{null}}`・`<none>` のように記号で囲んだものを含む）
NO_REASON = re.compile(r"[\W_]*(?:(?:null|none|nil|undefined)[\W_]*)?", re.IGNORECASE)


def _await_check(proc: subprocess.Popen, seconds: float) -> Optional[str]:
    """検査のコマンドの終わりを待ち、出力を返す。`seconds` を超えたら、動いていても None。

    待つ間は `run.pulse` の `interval` の秒ごとに、出力の量とプロセスの CPU 時間を `pulse` へ渡す（どちらかが進めば動いている。#7594）。"""
    deadline = pulse.clock() + seconds
    every = limits.value(pulse.LIMIT, "interval") if pulse.watched() else seconds
    size = 0
    while (left := deadline - pulse.clock()) > 0:
        if pulse.watched():
            pulse.seen(("command", proc.pid, size, process_group.tree_cpu_seconds(proc.pid)))
        try:
            return proc.communicate(timeout=min(left, every))[0]
        except subprocess.TimeoutExpired as exc:  # 読みかけの出力は次の `communicate` が続きから読む
            size = len(exc.output or b"")
    return None


class Conflict(Failed):
    """マージ先を作業場所へマージすると衝突した。`log` はマーカーの残るファイルの一覧。"""


class NotAdmitted(Failed):
    """Issue の題と本文に承認の無い内容があるか、管理先を待っても直らない理由で読めない。AI へ渡さず、マージもせずに止まる（`issue_gate`。#7595）。"""


class TrackerUnread(Failed):
    """GitHub の上限か一時的な失敗が、待っても直らず、Issue の題と本文を読めない。内容の承認は不要である（`issue_gate`。#7855）。"""


class IssueGate(Protocol):
    """Issue の題と本文を、承認の検証（`issue_approval`）を通して読む口（`issue_gate.Gate`）。どちらも基準の内容（`title`・`body`）を返す。
    `comments` は、ほかの人のコメントを確かめて、渡せるものを返す（#7682）。`taken` は、最後に読んだ基準の内容に入れた証跡を返す。
    `keep_built` は、実装の工程の AI へ渡した証跡を記録に残し、`refuse_unbuilt` は、残していない証跡があれば実装の工程へ戻す（#7681）。
    `refuse_guarded` は、守りのファイルに触れる変更のマージを本人の承認まで止め、`pull_note` は PR の本文に載せる文を返す（#7683）。"""

    def admit(self) -> dict[str, Any]: ...

    def known(self) -> dict[str, Any]: ...

    def comments(self) -> issue_comments.Handed: ...

    def taken(self) -> tuple[issue_authorship.Taken, ...]: ...

    def keep_built(self) -> None: ...

    def refuse_unbuilt(self) -> None: ...

    def refuse_guarded(self, pr: int) -> None: ...

    def pull_note(self) -> str: ...


class Answer(NamedTuple):
    summary: str
    title: str
    spent: Spend
    unmet: tuple[str, ...] = ()  # 満たせなかった受け入れ条件。空でなければ Issue を閉じない
    account: Optional[str] = None  # 起動したアカウント（登録簿から選ばなければ None）
    material: Optional[dict[str, Any]] = None  # 承認の材料（`approval_material`）。書かない工程では None
    unmet_code: bool = False  # `unmet` に、コードを書けば満たせる条件があるか（#6059）
    ci_rerun: Optional[str] = None  # 直す工程が、コードでなく CI の再実行で直る失敗と見分けた理由（#6362）
    talk: Optional[Talked] = None  # 会話の記録。工程の定義に会話のキー（`talk`）が無ければ None（#6564）
    change_kind: Optional[str] = None  # PR のラベルを選ぶ変更の種類。書かない工程では None（#7045）
    operation_changed: Optional[bool] = None  # 画面か人の操作する手順を変えたか。コードを書く工程だけが返す（#7193）
    guides: Optional[dict[str, Any]] = None  # 書いたテスト手順書とマニュアル。文書の工程だけが返す（#7193）
    design_docs: Optional[dict[str, Any]] = None  # 整えた設計書の章と画面モック。文書の工程だけが返す（#7279）
    out_of_scope: tuple[dict[str, Any], ...] = ()  # 見つけた範囲外の Issue。コードを書く工程だけが返す（#7568）


class Mode(NamedTuple):
    mode: str
    files: list[str]
    reason: str
    spent: Spend
    account: Optional[str] = None


class Review(NamedTuple):
    findings: list[dict[str, Any]]
    spent: Spend
    account: Optional[str] = None
    out_of_scope: tuple[dict[str, Any], ...] = ()  # 見つけた範囲外の Issue（#7568）


class Behind(Exception):
    """PR がマージ先と衝突しているか、マージ先より遅れている。"""


class Ahead(Failed):
    """PR の先頭が、渡した作業場所の先頭を含んで先へ進んでいる（作業場所が古い）。待っても一致しないので待たない（#7011）。"""


def _conflict_watch(hub: github.GitHub, pr: int) -> Callable[[ci.Reading, float], None]:
    """CI を待つ `ci.Watch` が読むたびに呼ぶ関数: 動きを知らせ、PR `pr` を読み直してマージ先と衝突していれば `Behind`。
    衝突した PR では CI が始まらず、待っても進まない（#6947）。"""

    def on_round(reading: ci.Reading, elapsed: float) -> None:
        pulse.seen(("ci", *(tuple(names) for names in (reading.running, reading.queued, reading.stale, reading.missing))))
        if hub.pull(pr).mergeable is False:
            raise Behind(f"#{pr} がマージ先と衝突している")

    return on_round


def check_heading(check: ci.Check) -> str:
    """失敗の記録で、落ちたチェック 1 件のログの前に置く見出し。"""
    return f"## {check.name}: {check.conclusion}\n"


# merge queue の CI で落ちた失敗の記録の書き出し（落ちたチェックの見出しは無い）
QUEUE_FALLEN = "merge queue の CI の後に"


def fallen_names(log: str) -> set[str]:
    """失敗の記録 `log` に見出し（`check_heading`）のある、落ちたチェックの名前。"""
    return set(re.findall(r"^## (.+): [a-z_]+$", log, re.MULTILINE))


def _inner_texts(value: Any) -> Iterator[str]:
    """JSON の値の中の文字列（入れ物の中も。object のキーは含まない）。"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for inner in value.values() if isinstance(value, dict) else value:
            yield from _inner_texts(inner)


def _has_reason(blocked: str) -> bool:
    """回答の `blocked` に理由の文があるか。JSON として読めれば、中の文字列のどれかに理由の文があるかで見る。

    真偽値と数は文でないので、理由に数えない（`{"$null": true}` など。#7507）。"""
    try:
        value = json.loads(blocked)
    except ValueError:
        return NO_REASON.fullmatch(blocked) is None
    return any(map(_has_reason, _inner_texts(value)))


class Outside:
    """`main` はメインディレクトリ、`repo` は `<所有者>/<リポジトリ>`、`tools` は AI に許す Tool。

    `account` は AI を起動するアカウントの明示の名前（`ndf run --account`）。省けば登録簿から選ぶ。起動ごとに
    `account.pick_account` が選び直す。"""

    def __init__(self, main: Path, repo: str, tools: str, account: Optional[str] = None):
        self.main, self.repo, self.tools, self.account = main, repo, tools, account
        self._pulls_as_issues = self._keeps_body = False
        # Issue の番号 → 承認の検証を通して読む口。守りが Off の Issue と、即時修正の PR には無い（#7595）
        self.gates: dict[int, IssueGate] = {}
        self._histories: Histories = {}  # 読んだ編集の履歴の覚え（#7856）

    def pulls_as_issues(self, keeps_body: bool = False) -> "Outside":
        """Issue の代わりに PR を読み書きする写し。即時修正（`quickfix`）の記録の番号は PR の番号なので、
        Issue の管理先（Redmine など）でなく、コードのリポジトリの GitHub で読む（#6393）。`keeps_body` なら、作者が書いた PR の本文に書き足さない（#7119）。"""
        twin = copy.copy(self)
        twin._pulls_as_issues, twin._keeps_body = True, keeps_body
        twin.gates = {}
        return twin

    def _launch(
        self, step: Mapping[str, Any], tools: str, readable: tuple[Path, ...] = (), env: Optional[Mapping[str, str]] = None
    ) -> Launch:
        """工程の定義 `step` のモデルと考える深さ（設定から重ねたもの。無ければ claude の既定）と会話のキー（`talk`。#6564）、
        同じ会話のキーの前の呼び出しの記録（`talk_prior`。#6565）・A/B テストの群（`talk_arm`。#6567）で起動する選び方。"""
        talk = (step.get("talk"), step.get("talk_prior"))
        return Launch(self.account, tools, readable, env, step.get("model"), step.get("effort"), *talk, arm=step.get("talk_arm"))

    def ask(self, prompt: str, worktree: Path, step: Mapping[str, Any], env: Optional[Mapping[str, str]] = None) -> Answer:
        """工程の定義 `step` の時間の上限・モデル・考える深さで AI を 1 回呼ぶ。`env` は AI の環境へ重ねる値。進められないと返したら `Failed`。

        `blocked` に理由の文が無ければ（`_has_reason`。#6339・#6757・#7067・#7507）、進められたと扱う。
        直す工程（定義に `then` を持つ）が `ci_rerun` を返したら、`blocked` にも理由があっても止まらない（#6362）。"""
        answer, spent, used, talk = call_talk(prompt, worktree, step["seconds"], ANSWER_SCHEMA, self._launch(step, self.tools, env=env))
        blocked = answer["blocked"]  # 回答の形で文字列か null
        rerun = answer.get("ci_rerun") if "then" in step else None
        wants_rerun = rerun is not None and bool(rerun.strip())
        if blocked is not None and _has_reason(blocked) and not wants_rerun:
            stopped = Failed(f"AI が進められないと返した: {blocked.strip()}", spent=spent, account=used)
            stopped.out_of_scope = out_of_scope.found_in(answer)
            raise stopped
        unmet, material = tuple(answer["unmet"]), answer["approval_material"]
        code, kind = answer["unmet_code"], answer.get("change_kind")
        ci = rerun if wants_rerun else None
        told = (answer.get("operation_changed"), answer.get("guides"), answer.get("design_docs"))
        return Answer(
            answer["summary"], answer["pr_title"], spent, unmet, used, material, code, ci, talk, kind, *told, out_of_scope.found_in(answer)
        )

    def pick_mode(self, prompt: str, cwd: Path, step: Mapping[str, Any], schema: str) -> Mode:
        """モードを決める工程の定義 `step` の Tool と時間の上限、回答の形 `schema` で、AI にモードを 1 つ選ばせる。"""
        answer, spent, used = call_ai(prompt, cwd, step["seconds"], schema, self._launch(step, step["tools"]))
        return Mode(answer["mode"], answer["files"], answer["reason"], spent, used)

    def review(self, prompt: str, cwd: Path, step: Mapping[str, Any], schema: str) -> Review:
        """レビューの工程の定義 `step` の時間の上限と回答の形 `schema` で、AI に差分の指摘を返させる。

        Tool は読むだけのもの（`READ_TOOLS`）に限り、作業場所 `cwd` へ閉じ込めて許していない操作を断る（cross-review の相手役と同じ起動）。
        指示が指す文書（`skill_files`）のディレクトリも読める場所にする。
        差分は指示に載せて渡すので、Bash は許さない。"""
        readable = (cwd, *(p for p in skill_files.roots().values() if p.is_dir()))
        answer, spent, used = call_ai(prompt, cwd, step["seconds"], schema, self._launch(step, READ_TOOLS, readable))
        return Review(answer["findings"], spent, used, out_of_scope.found_in(answer))

    def decide(self, prompt: str, cwd: Path, step: Mapping[str, Any], schema: str) -> tuple[dict[str, Any], Spend, Optional[str]]:
        """読むだけの Tool で作業場所 `cwd` へ閉じ込めた AI に、工程の定義 `step` の時間の上限・モデル・考える深さで、
        回答の形 `schema` の判断を返させる（切り替えの工程と `ndf supervisor`。#5880）。

        回答・使用量・起動したアカウントを返す。"""
        called = self.decide_talk(prompt, cwd, step, schema)
        return called.answer, called.spent, called.account

    def decide_talk(self, prompt: str, cwd: Path, step: Mapping[str, Any], schema: str) -> Called:
        """`decide` と同じ判断を、会話の記録も添えて返す（工程の定義に会話のキー `talk` があれば。`ndf supervisor` の判断。#6564）。

        指示が指す文書（`skill_files`）のディレクトリだけを、読める場所に足す。"""
        pointed = (p for p in skill_files.roots().values() if str(p) in prompt)
        return call_talk(prompt, cwd, step["seconds"], schema, self._launch(step, READ_TOOLS, (cwd, *pointed)))

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[Mapping[str, str]] = None) -> Optional[str]:
        """検査のコマンドを流す。`env` は今の環境へ重ねる値。通れば None、落ちれば出力の末尾。

        テストは AI が打つテストと同じスロットで待つ（#6374）。軽いテストと静的解析も、
        同じ CPU の上限で数える（#8176）。待った時間は `seconds` に数えない。待ちを諦めた・メモリで止めたら、
        落ちた検査でなく一時的な失敗（`Failed` の `transient`）にする。スロットの設定が壊れていれば、スロットを取らずに流す。"""
        pulse.seen(("command", None))  # 比べる元。スロットを長く待った後、コマンドを始めたことを動きに数える（#7594）
        marks = {**os.environ, **slot_waits.marks_env()}
        try:
            with (
                wait_marks.marking(marks) as mark,
                slots.gate(command, worktree, options=slots.GateOptions(on_wait=mark.because)) as held,
            ):
                mark.done(held.waited_seconds)
                return self._command(held.command or command, worktree, seconds, {**({} if env is None else env), **held.env}, held)
        except test_limits.SlotConfigError:
            return self._command(command, worktree, seconds, env, slots.Held())
        except slots.Stopped as exc:
            raise Failed(f"検査を流せなかった: {exc.summary()}", transient=True) from exc

    def _command(self, command: str, worktree: Path, seconds: float, env: Optional[Mapping[str, str]], held: slots.Held) -> Optional[str]:
        """検査のコマンドを 1 本流す（スロットを持つなら、その下で）。"""
        with children.launches() as started:
            proc = process_group.MeasuredPopen(
                command, shell=True, cwd=worktree, text=True, errors="replace", start_new_session=True,
                env={**os.environ, **({} if env is None else env), **children.scratch_env()},
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, preexec_fn=held.preexec,
            )  # fmt: skip
            started(proc.pid)
            held.watch(proc)
            try:
                out = _await_check(proc, seconds)
            except BaseException:
                process_group.stop_group(proc)
                raise
            if out is None:
                process_group.stop_group(proc)
                return f"{seconds:g} 秒で終わらない"
        held.cpu_seconds = proc.cpu_seconds
        return None if proc.returncode == 0 else f"終了コード {proc.returncode}\n{out[-TAIL:]}"

    def open_preview(self, worktree: Path, kind: str) -> testenv.Entry:
        """作業場所のローカル検証環境を起動し、テストの種類 `kind` のエントリポイントを返す（#6702）。起動できなければ `Failed`。"""
        try:
            found = testenv.target(worktree)
            if found is None:
                raise Failed("設定 worktree.testenv が無いので、遊ぶ所を起動できない")
            return testenv.open_entry(found, kind)
        except (testenv.TestenvError, ndf_settings.NdfSettingsError) as exc:
            raise Failed(f"遊ぶ所を起動できない: {exc}") from exc

    def drop_compose(self, worktree: Path) -> list[str]:
        """作業場所を外す前にテスト環境を片付け、知らせる文を返す。

        割り当てたテスト環境を破棄し（共用のストアのその接頭辞のデータも消す。#5456）、検査が立てた compose の環境を消す
        （`container.Shell.drop_compose`）。破棄できなくても続ける。割り当ては残り、後の回収（`testenv.reclaim`）が消し直す。"""
        try:
            left = testenv_sweep.close_for_removal(worktree)
        except ndf_settings.NdfSettingsError as exc:
            left = f"テスト環境を閉じられない: {exc}"
        return [*([left] if left else []), *container.Shell.from_env().drop_compose(worktree)]

    def pull_reader(self) -> github.GitHub:
        """片付け（`ndf worktree sweep`）とデプロイの見届け（`deploys`）が GitHub を読む口。"""
        return self._hub()

    def _hub(self) -> github.GitHub:
        return github.GitHub(self.repo, github.client())

    def tracker(self) -> trackers.Tracker:
        """Issue の管理先のアダプター（`trackers.open_tracker`）。即時修正の写しなら、PR を読み書きする GitHub の口。"""
        if self._pulls_as_issues:
            return issues.GitHubIssues(self._hub, self.repo)
        return trackers.open_tracker(self.main, self._hub, self.repo, self._histories)

    def issue(self, number: int) -> dict[str, Any]:
        """Issue の `title`・`body`。口（`gates`）があれば、今の内容でなく基準の内容を返す。確かめの AI は起動しない。"""
        gate = self.gates.get(number)
        return self.tracker().issue(number) if gate is None else gate.known()

    def issue_for_ai(self, number: int) -> dict[str, Any]:
        """AI への指示に載せる Issue の `title`・`body`。口があれば、ほかの人の書き換えを確かめ、流せなければ `NotAdmitted`（#7595）。"""
        gate = self.gates.get(number)
        return self.issue(number) if gate is None else gate.admit()

    def confirm_issue(self, number: int) -> None:
        """工程を始める前と PR を出す前に、ほかの人の書き換えを確かめる。流せなければ `NotAdmitted`。口が無ければ何もしない（#7595）。
        取り入れたか承認した頼みを、まだ実装の工程へ渡していなければ `flow.Edited`（#7681）。"""
        gate = self.gates.get(number)
        if gate is not None:
            gate.admit()
            gate.refuse_unbuilt()

    def confirm_merge(self, number: int, pr: int) -> None:
        """PR `pr` のマージを送る直前と、人にマージを頼む前に、Issue を確かめる（`confirm_issue`）。取り入れた文のある Issue の変更が
        守りのファイルに触れていれば、本人が承認するまで `NotAdmitted`（#7683）。"""
        self.confirm_issue(number)
        gate = self.gates.get(number)
        if gate is not None:
            gate.refuse_guarded(pr)

    def refuse_unbuilt(self, number: int) -> None:
        """最後の確かめで、まだ実装の工程へ渡していない頼みが分かっていれば `flow.Edited`。管理先は読み直さない（#7681）。"""
        gate = self.gates.get(number)
        if gate is not None:
            gate.refuse_unbuilt()

    def _known_body(self, number: int) -> Optional[str]:
        """機械が読む行を読む基準の本文。口が無ければ None（管理先の今の本文を読む）。"""
        gate = self.gates.get(number)
        return None if gate is None else str(gate.known()["body"])

    def comments_for_ai(self, number: int) -> issue_comments.Handed:
        """AI に渡す Issue のコメントの章と、渡さなかったものの知らせ（#7644）。即時修正の PR のコメントは読まない。
        口があれば、ほかの人のコメントを確かめ、取り入れたか本人が承認したものも渡す（#7682）。"""
        if (gate := self.gates.get(number)) is not None:
            return gate.comments()
        return issue_comments.NOTHING if self._pulls_as_issues else issue_comments.read_handed(self.tracker(), number)

    def issue_closed(self, number: int) -> bool:
        """Issue が閉じているか。"""
        return self.tracker().is_closed(number)

    def reopened_since(self, number: int, since: str) -> bool:
        """時刻 `since` より後に、Issue が開き直されたか（#8046）。"""
        return self.tracker().reopened_since(number, since)

    def is_operation(self, number: int) -> bool:
        """運用の Issue か（#7174）。"""
        return self.tracker().is_operation(number)

    def take_charge(self, number: int) -> Optional[str]:
        """Issue に担当者がいなければ本人を付け、ほかの人の担当なら知らせる文を返す（#7115）。即時修正の PR の担当者は設定が決めるので触れない。"""
        return None if self._pulls_as_issues else assignees_mod.take_charge(self.tracker(), number)

    def pull_merged(self, pr: int) -> bool:
        """PR がマージされているか。"""
        return self._hub().pull(pr).merged

    def merged_pull(self, branch: str) -> Optional[github.Pull]:
        """このリポジトリのブランチ `branch` から最後に出たマージ済みの PR。無ければ None。"""
        pulls = self._hub().pulls_by_head([branch])[branch]
        return next((p for p in pulls if p.merged and not p.cross_repository), None)

    def close_issue(self, number: int, note: str = "") -> None:
        """Issue を閉じる。`note` は閉じる理由（PR とマージ）で、管理先が Redmine なら状態の遷移の注記に残す（#6347）。"""
        self.tracker().close(number, note)

    def mark_running(self, number: int, who: str, on: bool) -> None:
        """Issue のラベル `ndf: running (<マシン>)` を付ける・外す（ロックの補助。#5926）。"""
        self.tracker().mark_running(number, who, on)

    def wait_on(self, number: int, unmet: Sequence[str]) -> None:
        """満たせなかった受け入れ条件を本文の `## 着手の条件` に書き、条件待ちのラベルを付ける（#6154）。"""
        self.tracker().wait_on(number, unmet)

    def start_settled(self, number: int) -> bool:
        """本文の `## 着手の条件` が揃った後か（#6154）。"""
        return self.tracker().start_settled(number, self._known_body(number))

    def check_criteria(self, number: int, done: Mapping[str, str]) -> None:
        """本文の受け入れ条件のうち、確かめた条件 `done` の行にチェック（`- [x]`）を付ける（#6457）。"""
        self.tracker().check_criteria(number, done)

    def revise_criteria(self, number: int, edits: Sequence[Edit], questions: Sequence[str], material: str = "") -> None:
        """受け入れ条件の直し `edits` を本文へ書いて直した所を残し、人へ問う `questions` を着手の条件に足して条件待ちにする（#7034）。
        `material` は要求の承認の材料の章（#7075）。"""
        self.tracker().revise_criteria(number, edits, questions, material)

    def naming_issues(self, number: int) -> list[Naming]:
        """Issue に本文で触れている Issue（承認を引き継ぐ元の候補。#7253）。"""
        return self.tracker().naming_issues(number)

    def replace_design(self, number: int, unmet: Sequence[str]) -> bool:
        """決まっていない設計の承認を、要求の承認に置き換える（`design_move`。#7077）。`unmet` はマージ済みの PR の残り。"""
        return design_move.replace_design(self.tracker(), number, unmet)

    def withdraw_approvals(self, number: int, gone: design_move.Approvals) -> None:
        """設計書か画面モックを先に作るかの判定で必要でなくなった、作る前の承認の行を取り下げる（#7278）。"""
        design_move.withdraw_approvals(self.tracker(), number, gone)

    def design_text(self, design: str) -> Optional[str]:
        """設計の PR `design` の題・本文・文書の差分。PR が無ければ None（#7077）。"""
        return design_move.design_text(self.repo, design)

    def append_to_issue(self, number: int, section: str) -> None:
        """Issue の本文の末尾にセクションを足す。"""
        if not self._keeps_body:
            self.tracker().append(number, section)

    def create_pr(self, branch: str, base: str, title: str, body: str, assignees: github_create.Assignees) -> int:
        """PR の番号。ブランチの開いた PR があれば、作らずに（担当者も変えずに）その番号を返す。"""
        hub = self._hub()
        found = hub.open_pulls_of_head(branch, 1)
        return found[0].number if found else int(github_create.create_pull(hub, branch, base, title, body, assignees)["number"])

    def pull_open(self, pr: int) -> bool:
        """PR が開いているか（マージ済みか閉じていれば偽。#6291）。"""
        return self._hub().pull(pr).state == "open"

    def pull_base(self, pr: int) -> Optional[str]:
        """PR の今の宛て先のブランチ。マージせずに閉じた PR なら None（#7022）。"""
        pull = self._hub().pull(pr)
        return pull.base_ref if pull.merged or pull.state == "open" else None

    def ended_pull(self, pr: int) -> Optional[github.Pull]:
        """マージされたか、マージされずに閉じた PR。開いていれば None（#7180）。"""
        pull = self._hub().pull(pr)
        return pull if pull.merged or pull.state != "open" else None

    def close_pull(self, pr: int) -> None:
        """PR をマージせずに閉じる（`--restart`。#6481）。"""
        self._hub().close_pull(pr)

    def add_progress(self, number: int, line: str) -> None:
        """Issue の本文の `## 進行` の末尾に 1 行足す（`start_conditions.add_line`。#6481）。"""
        start_conditions.add_line(self.tracker(), number, leftover.PROGRESS_SECTION, line)

    def update_pr(self, pr: int, title: str, body: str) -> None:
        """出した PR の題と本文を、今の記録から作り直したものへ書き換える（#6236）。"""
        self._hub().edit_pull(pr, title, body)

    def approval_required(self, number: int) -> Optional[str]:
        """Issue に承認の前にマージしない指定（ラベル `ndf: approve-before-merge` か本文の文）があれば、その出どころ（#6300・#6359）。"""
        return self.tracker().approval_required(number, self._known_body(number))

    def note_in_issue(self, number: int, heading: str, text: str) -> None:
        """Issue の本文の見出し `heading` の章を `text` にする。もう同じなら書かない（#6587）。"""
        if self._keeps_body:
            return
        issues_of = self.tracker()
        if start_conditions.section_text(issues_of.body(number), heading) != text:
            issues_of.put_in_body(number, heading, f"{heading}\n\n{text}\n")

    def set_draft(self, pr: int, draft: bool) -> None:
        """PR を下書きにするか、下書きを外す（#6300）。"""
        self._hub().set_draft(pr, draft)

    def is_draft(self, pr: int) -> bool:
        """PR が下書きか（#6361）。"""
        return self._hub().is_draft(pr)

    def drafted_by_run(self, pr: int) -> bool:
        """PR に `ndf run` が下書きにしたマーカー（ラベル `ndf: drafted`）があるか（#6395）。"""
        return issues.DRAFTED_LABEL in issues_gh.issue(self._hub(), pr)["labels"]

    def mark_drafted(self, pr: int, on: bool) -> None:
        """PR に `ndf run` が下書きにしたマーカー（ラベル `ndf: drafted`）を付ける・外す（#6395）。"""
        if on:
            issues_gh.add_labels(self._hub(), pr, [issues.DRAFTED_LABEL])
        else:
            issues_gh.remove_label(self._hub(), pr, issues.DRAFTED_LABEL)

    def merge(
        self, pr: int, head: str, checks: Sequence[str], seconds: float, interval: float, method: Optional[str] = None
    ) -> Optional[str]:
        """必須のチェックを待ってマージし、merge queue ならマージされるまで待つ。先にマージ先を作業場所へマージする必要があれば `Behind`。

        `method` は設定の `merge.commit`（merge・squash・rebase）。None なら基底のブランチで許された方式から選ぶ。
        CI の待ちを終えてマージを頼み、マージされるのを待ち始めた時刻（UTC の ISO 8601）を返す（`--report` の merge queue の時間。#6070）。
        前の実行でもうマージされていれば None。

        `head` は作業場所から push した HEAD。push の直後は GitHub が古い HEAD を返すことがあり、その HEAD の CI を待って
        マージすると断られるので、PR の HEAD が `head` になるまで読み直す。レビューの承認が足りなければ `on_github.ReviewMissing`。
        必須のチェックが待機か実行中で断られたら、`seconds` まで待って送り直し、待つ間の理由を Issue の行へ残す（`check_waits`。#6822）。
        待つ前と、CI を待つ間・送り直しを待つ間に読み直すたびに、PR がマージ先と衝突していれば `Behind`（#6947）。
        マージを送る直前のたびに、今の工程の Issue と、承認済みの版上げのための止めを照らす（`_before_send`。#7595・#7754）。
        """
        hub = self._hub()
        pull = self._ready(hub, pr, head, seconds, interval)
        if pull is None:
            return None
        if not hub.in_merge_queue(pr):
            if pull.mergeable is False:
                raise Behind(f"#{pr} がマージ先と衝突している")
            self._await_checks(hub, pull, checks, seconds)
            place = children.issue_place()
            tell = check_waits.teller(*place) if place is not None else None
            before = partial(self._before_send, place, pull) if place is not None else lambda: None
            hooks = on_github.Hooks(tell, _conflict_watch(hub, pr), before)
            outcome = on_github.send_merge(hub, pull, method, seconds, hooks)
            if outcome.behind or outcome.kind == "base_conflict":
                raise Behind(outcome.detail)
            if not outcome.merged and outcome.kind != github_merge.MERGE_QUEUE_PENDING:
                raise Failed(f"#{pr} をマージできない: {outcome.detail}")
        queued = record.now()
        self._await_queue(hub, pr, seconds, interval)
        return queued

    def _before_send(self, place: tuple[Path, int], pull: github.Pull) -> None:
        """マージを送る直前に、Issue（`confirm_merge`）と、承認済みの版上げのための止め（`release_hold.Held`。#7754）を確かめる。"""
        self.confirm_merge(place[1], pull.number)
        release_hold.refuse_held(*place, Git(self.main), pull)

    def can_merge(self, pr: int, head: str, checks: Sequence[str], repaired: bool) -> bool:
        """PR の先頭 `head` がマージ先と衝突せず、必須のチェックが通っているか。待たずに今の状態だけを読む（#6820）。

        `repaired`（CI の失敗を直して戻った）なら、CI の結果は見ない。"""
        hub = self._hub()
        pull = hub.pull(pr)
        if pull.head_sha != head or pull.mergeable is not True:
            return False
        return repaired or not checks or ci.read(hub.check_runs(head), checks, []).verdict == ci.Verdict.PASSED

    def fallen_log(self, head: str, checks: Sequence[str]) -> Optional[str]:
        """コミット `head` の、落ちた必須のチェックのログ。落ちたものが無ければ None（#6820）。"""
        if not checks:
            return None
        hub = self._hub()
        reading = ci.read(hub.check_runs(head), checks, [])
        failed = [*reading.failed_tests, *reading.failed_other]
        return self._failure_log(hub, failed) if failed else None

    @staticmethod
    def _failure_log(hub: github.GitHub, failed: Sequence[ci.Check]) -> str:
        """落ちたチェックごとの見出しとログの末尾。"""
        return "\n\n".join(f"{check_heading(c)}{hub.job_log(c.job)[-TAIL:] if c.job else ''}" for c in failed)

    def merged_by_human(self, pr: int, head: str, checks: Sequence[str], seconds: float, interval: float) -> bool:
        """人がマージしたか。まだなら、人がマージできるように必須のチェックの通るのを待つ（落ちれば `Failed`、衝突していれば `Behind`）。"""
        hub = self._hub()
        found = hub.pull(pr)
        if found.merged:
            return self._landed(hub, found, head)
        if found.state != "open":
            raise Failed(f"#{pr} がマージされずに閉じられた")
        pull = self._ready(hub, pr, head, seconds, interval)
        if pull is not None:
            self._await_checks(hub, pull, checks, seconds)
        return hub.pull(pr).merged

    def reviewed(self, pr: int, head: str, since: Optional[str] = None, bots: Sequence[str] = ()) -> bool:
        """PR の先頭 `head` が GitHub のレビューで承認されているか。`since` があれば、その時刻より後の承認だけを数える。
        `bots` は、人のほかに承認を数える bot の login。"""
        return on_github.head_reviewed(self._hub(), pr, head, since, bots)

    def _ready(self, hub: github.GitHub, pr: int, head: str, seconds: float, interval: float) -> Optional[github.Pull]:
        """先頭が `head` になった PR。マージ済みなら None。

        PR の先頭が `head` を含んで先へ進んでいれば、待っても一致しないので `Ahead`（#7011）。待つ間は、手元の先頭と PR の先頭を
        `ndf run --status` の理由へ出す（`check_waits`）。"""
        place = children.issue_place()
        tell = check_waits.teller(*place) if place is not None else lambda _reason: None
        pull, deadline = hub.pull(pr), time.monotonic() + seconds
        try:
            while not pull.merged and pull.head_sha != head:
                if hub.compare_contains(head, pull.head_sha):
                    raise Ahead(f"#{pr} の先頭 {pull.head_sha[:12]} は、作業場所の先頭 {head[:12]} より先へ進んでいる")
                if time.monotonic() >= deadline:
                    raise Failed(f"#{pr} は {head} を push したが、PR はまだ {pull.head_sha} を指している")
                tell(f"PR #{pr} の先頭が、push した {head[:12]} になるのを待っている（PR の先頭は {pull.head_sha[:12]}）")
                time.sleep(interval)
                pull = hub.pull(pr)
        finally:
            tell(None)
        return None if pull.merged and self._landed(hub, pull, head) else pull

    @staticmethod
    def _landed(hub: github.GitHub, pull: github.Pull, head: str) -> bool:
        """マージ済みの PR `pull` が作業ブランチの先頭 `head` を含むか（人が上へ足したコミットごとのマージも含む）。

        `head` がもうマージ先に入っていても済んだと読む（作業ブランチがマージの後のマージ先の先頭へ進んだとき。#6468）。
        どちらでもなければ、`head` は入っていないので済んだと扱わずに `Failed`（前の PR がマージされた後の続きの作業。#6291）。"""
        if pull.head_sha == head or hub.compare_contains(head, pull.head_sha) or hub.compare_contains(head, pull.base_ref):
            return True
        raise Failed(
            f"#{pull.number} はマージ済みだが、作業ブランチの先頭 {head[:12]} を含まない（PR の先頭は {pull.head_sha[:12]}）。新しいコミットは入っていない"
        )

    def ci_checks(self, commit: str) -> list[ci.Check]:
        """コミット `commit` の CI のチェックごとの最新の実行。"""
        return ci.latest(self._hub().check_runs(commit))

    def required_checks(self, branch: str) -> list[str]:
        """ブランチ `branch` の保護の規則が求める必須のチェックの名前。"""
        return measure_ci.required_contexts(self._hub().branch_rules(branch))

    def await_deploy(self, workflow: str, branch: str, pr: int, seconds: float, interval: float) -> str:
        """PR `pr` を `branch` へマージしたコミットの push で起動した workflow `workflow` が終わるまで待ち、通った実行の URL を返す。

        落ちた・時間の上限までに終わらなければ `Failed`（同じコマンドを実行し直すと、待ちから続ける）。"""
        hub = self._hub()
        commit, deadline = hub.pull(pr).merge_sha, time.monotonic() + seconds
        while True:
            runs = hub.workflow_runs(workflow, branch, commit)
            if runs and runs[0]["status"] == "completed":
                if runs[0]["conclusion"] in ci.PASSING:
                    return str(runs[0]["html_url"])
                raise Failed(f"{branch} のデプロイ（{workflow}）が通らない（{runs[0]['conclusion']}）: {runs[0]['html_url']}")
            if time.monotonic() >= deadline:
                raise Failed(f"{branch} のデプロイ（{workflow}）が {seconds:g} 秒のうちに終わらない")
            time.sleep(interval)

    def _await_checks(self, hub: github.GitHub, pull: github.Pull, checks: Sequence[str], seconds: float) -> None:
        if not checks:
            return
        on_round = _conflict_watch(hub, pull.number)
        watch = ci.Watch(ci.watch_head(hub, pull.head_sha, list(checks), []), seconds, on_round=on_round)
        reading = watch.run().reading
        failed = [*reading.failed_tests, *reading.failed_other]
        if failed:
            raise Failed(f"#{pull.number} の CI が {len(failed)} 件落ちた", self._failure_log(hub, failed))
        dropped = on_github.dropped_checks(hub, pull, reading.missing) if reading.missing else set()
        if dropped:  # マージ先のブランチで必須でなくなったチェックを除き、残りだけを同じ上限の内で待つ（#7339）
            kept = [c for c, key in zip(checks, map(ci.required_key, checks)) if key not in dropped]
            return self._await_checks(hub, pull, kept, max(0.0, watch.remaining()))
        if reading.verdict == ci.Verdict.MISSING:
            raise Failed(
                f"#{pull.number} の必須のチェック {', '.join(reading.missing)} が現れない（CI の実行はすべて終わっている）",
                note=stops.missing_note(reading.missing),
            )
        if reading.verdict != ci.Verdict.PASSED:
            raise Failed(f"#{pull.number} の CI が終わらない: {', '.join([*reading.running, *reading.queued, *reading.missing])}")

    def _await_queue(self, hub: github.GitHub, pr: int, seconds: float, interval: float) -> None:
        """PR がマージされるまで待つ。merge queue から外されたら `Failed`。待つ間に、衝突する版上げが承認されたら、キューから外して
        `release_hold.Held`（#7754）。"""
        issue = children.issue_place()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            place = hub.merge_queue_place(pr)  # PR より先に読む（間にマージされても、外れたと読み違えない）
            now = hub.pull(pr)
            if now.merged:
                return
            if place is None:
                urls = self._queue_failures(hub, pr)  # 落ちた実行が無ければ、コードの失敗ではないので積み直す（#6068）
                log = "\n".join([f"{QUEUE_FALLEN} #{pr} が外れた。落ちた実行（gh run view <URL> --log-failed で読める）:", *urls])
                raise Failed(f"#{pr} が merge queue から外れた", log, transient=not urls)
            if issue is not None:
                held = release_hold.pull_wait(*issue, Git(self.main), now)
                if held is not None and github_queue.leave_queue(hub, pr):
                    raise release_hold.Held(held)
            pulse.seen(("queue", place))  # キューの中の位置と状態が変われば動いている（#6211）
            time.sleep(interval)
        raise Failed(f"#{pr} が merge queue で {seconds:g} 秒のうちにマージされない")

    def _queue_failures(self, hub: github.GitHub, pr: int) -> list[str]:
        """merge queue の CI のうち、この PR の落ちた実行の URL（新しい順に 3 件まで）。"""
        return [r["html_url"] for r in hub.failed_runs("merge_group") if f"/pr-{pr}-" in r["head_branch"]][:3]
