"""モードを決めて工程の定義を読み、1 つの Issue を最後まで進める。

始めにモードを決める工程（`mode`）でモードを記録の `mode` に残し、その名前の定義を読む。決めたモードは再実行でも決め直さない。
途中の切り替えの工程（`switch`）が記録の `switch` に先のモードと工程を残したら、その定義へ移って続ける（`_switch`。#5739）。
工程の並び・直す工程・回数（直す失敗と衝突で別々）はデータ（`contracts/workflow/run/<名前>.json`）が持ち、ここは読んで進めるだけにする。
工程の定義に `feature` があり、そのフィーチャートグルが Off なら、その工程を行わずに省いたと記録して次へ進む（`_act_if_on`。#6709）。
設定に書いた直す回数の上限と、工程ごとの時間の上限・モデル・考える深さは、定義へ重ねて使う（`step_settings`。#6247）。
流れは耐久ワークフロー、工程（直す工程も）は耐久ステップで、記録は DBOS に残す（`record`。#5858）。
次に行う工程は記録の `step` に残すので、もう一度実行すると、落ちた実行は済んだ工程を飛ばし、止まった実行は止まった工程から進む。
AI を起動したアカウントは工程と一緒に記録の `accounts` へ足す（#5857）。
会話のキーを持つ AI の呼び出し（実装・直し・文書合わせ）は、工程・会話のキー・形・会話の ID を記録の `talk_calls` へ足す（#6564）。
設定 `run.talk` が `ab` なら、最初の会話のキーの呼び出しで A/B テストの群を割り当てて記録の `arm`・`arm_mode` に残し、流し直しでも替えない（#6567）。
直す回数の上限で止まったら、記録の `repair_capped` を立てる（群を途中でやめる条件が読む）。
実行が終わったら（済んだ・止まった・承認を待つ）、この Issue のセクレタリーを止め、引継ぎ文書を片付ける（`secretary.close_talk`。#6566）。
失敗・止めた工程でも、そこまでに AI に掛かった使用量（`Failed.spent`）を記録へ足す（#6070）。使用量の項目は `charge` が書く。
工程を行うたびに、始まりと終わりの時刻（UTC の ISO 8601）・通ったかを記録の `times` へ足し、直した回数を `repairs` へ数える（`ndf run --report` が集計する）。
一時的な失敗（参照の更新のぶつかり・GitHub の一時的な誤り・merge queue からの外れ）は、上限の設定 `run.transient` の回数まで、同じ工程をその場でリトライする（`_step_retrying`。#6068）。
管理先か AI の API に接続できない失敗は、回数に数えず、止まりにもせず、戻るまで待って同じ工程を続ける（`keeping.wait_back`。#7640）。
一時的な失敗の見分けは版上げと同じ規則（`transient`。#6622）を使う。
止まった時刻は記録の `stopped_at` に、止まりから再開までは `resumes` に残す（`--report` が中央値を出す。承認待ちは数えない。#6068）。
失敗した工程の出力の末尾は記録の `outputs`（工程 → 末尾）に、次にその工程を行うまで残す（`ndf run --status <番号>` が読む。#5999）。
記録を変えるたびに時刻を `updated_at` に残す（`ndf run --status` の最後に変わった時刻）。
進めるプロセスの番号・開始時刻・ホスト名を記録の `pid`・`pid_start`・`host` に残し、`ndf run --status` が落ちたプロセスの記録を見分ける。
文書だけの失敗（`DocsFailed`）は、工程に `docs_repair` があれば文書を直す工程へ渡し、`docs_repairs` 回まで別に数える（#7032）。
工程の `after` は、続きから進むときに最後の実装とモードの切り替えの後で済んでいるはずの工程で、済んでいなければそこから進める（`_first_step`。#7032）。
モードを切り替えるか、実装からやり直すときは、文書と説明を書き直させ、文書のレビューも取り直させる（`restart_docs`。#7033）。
解いた衝突の回数は、再実行をまたいで `conflicts` へ数える（解き直しの多さを比べる材料）。
承認の工程は、回答が無ければ `Waiting` を上げ、記録を `waiting` にして止まる（何を承認するかと読む材料は記録の `approval`）。
回答（`answer`）は記録の `approvals` に残し、承認なら次の工程へ、却下なら工程の `reject` の工程（実装）へ理由（記録の `feedback`）を持って戻る。`reject` の無い工程なら止まる。
ただし Issue の承認の前にマージしない指定で求めた承認の却下は、`reject` が無くても実装の工程へ戻る（#6300）。
承認を待っていない止まった Issue も、理由を渡して実装の工程へ戻せる（`redo_build`。`--reject` と、本文が人の手で変わった続き。#6252）。
工程が `Settled` を上げたら、残りの工程を行わずに記録を終わり（`done`）にする（流し直した Issue がマージ済みの PR で済んでいた。#6457）。
工程が `Unapproved`（承認した先頭とマージする先頭が違う）を上げたら、工程の `approve` の承認の工程へ戻り、もう一度承認を求める（#5851）。
工程を始める前ごとに、今有効な NDF の導入のバージョンを読み（`upgrade`）、新しければ新しい工程を始めずに止まり、記録の `relaunch` と
`upgrades` に残す（#5856）。マージの順番を待つ間も同じく確かめる（`order.wait_turn`。#6812）。
呼んだ側（`cli`）は終了コードの表の `relaunch` で終わり、`--detach` の繰り返しが新しいバージョンで起動し直す。
この確かめは DBOS の patch（`PATCH`）の後ろに置き、確かめを入れる前の形で記録した実行の回復では行わない。
記録の形を読めない（工程の定義に無い工程・読めないモード・値の型の違い）なら、続けずに理由を記録して止まる。
工程の境目ごとに、マシン間のロック（`lock`）を掛けていれば期限を延ばして今の工程を書き、別のマシンに取り直されていれば止まる（#5926）。
工程の中でも、子の AI の会話の記録が伸びた・検査のコマンドの出力か CPU 時間が進んだ・CI と merge queue の状態が変わったら（`pulse`）、記録の `updated_at` を進めてロックを延ばす（#6211）。
工程の中で長く止まってロックの期限が過ぎていれば、外へ書く次のコマンドの前（`outward`）にロックを確かめ直す（#7019）。
工程の境目・直す工程の前・工程が失敗したときに、外から止める求め（`ndf run --stop`。`halt`）を読み、あれば記録を `stopped_by_user` にして止まる（#5874）。
緊急停止（`--stop --now`）で止めた Issue は、もう一度実行すると途中の工程の実行を捨て、止めた工程の頭からやり直す（`after_emergency`。#6425）。
続きから進むときに作業場所が消えていたら（片付け・人の削除・コンテナの作り直し）、作業場所を作る工程をもう一度行ってから続ける（#6256）。
消えたかは流れを始める前に見て、記録の `lost_tree` として流れの入力に載せる。流れの中で見ると、落ちた実行の回復で工程の呼び出しの順がずれるため。
"""

from __future__ import annotations

import os
import socket
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ndf import contracts, process_start
from ndf.adapters import outward
from ndf.adapters.git import MERGE_HEAD, Git
from ndf.contracts import limits
from ndf.core import durable_calls, settings, tracker
from ndf.domains.run import (
    ab_decide,
    children,
    design_ahead,
    found_outside,
    halt,
    issue_comments,
    keeping,
    leftover,
    lock,
    on_github,
    outage,
    pulse,
    queue_slot,
    record,
    secretary,
    skill_files,
    spend,
    step_settings,
    stops,
    transient,
    upgrade,
)
from ndf.domains.run.ai import Talked
from ndf.domains.run.outside import Conflict, Failed, Outside
from ndf.domains.run.spend import Spend
from ndf.domains.run.talk_form_decide import AB, run_key
from ndf.domains.run.talks import CALLS, calls_of

# 止まった結果の文で承認の打ち方を示すときに添える。会話の AI がうっかり承認を書かないため（#5851）
ANSWER_HINT = "利用者が回答した後にだけ --approve（却下なら --reject <理由>）を添える"
# 記録の状態と結果の items の result。PARTIAL は結果だけで使い、マージしたが満たしていない受け入れ条件が残り Issue を開いたまま残したもの
DONE, STOPPED, RUNNING, WAITING, PARTIAL = "done", "stopped", "running", "waiting", "partial"
# 工程を始める前に Issue が閉じていたので流さなかった（#5979）
CLOSED = "skipped_closed"
# 人が `ndf run --stop` で止めた（失敗・異常終了の `stopped`・`lost` と見分ける。#5874）
USER_STOP = halt.USER_STOP
# 一時的な失敗の工程を行う回数の上限と間隔の、上限の設定の名前（#6068）
TRANSIENT = transient.LIMIT
Action = Callable[["Job", Mapping[str, Any], Optional[str]], None]
# 工程の境目でバージョンを確かめる処理の DBOS の patch の名前（#5856）
PATCH = "run-relaunch"
# マージの順番の押さえ（`hold`）と `times` の工程のフラグ: 新しいバージョンで起動し直すために止まった（`order.claim_turn` が列の位置を保つ。#6772）
RELAUNCHED = "relaunched"
# `times` の工程のフラグ: 相手に接続できずに途中でやめた。戻ったら同じ工程を続ける（#7640）
CUT_OFF = "cut_off"
# コードを書く工程の実装の名前（定義の `run`）。実装の工程からやり直すときの戻り先（#6252）
BUILD = "ai"
# 文書のレビューの結果を持つ記録の項目（中身は `doc_review`）と、コードが変わっていなくても文書を書き直させる記録の項目（#7033）
DOCS_READ, DOCS_REDO = "docs_review", "docs_redo"
# 実物から書いた設計の要約と、書き直した文書を持つ記録の項目
DESIGN_NOTE = "design_note"
# CI の落ちたジョブを再実行する工程の名前と実装の名前（#6362）。定義の並びには無く、直す工程の AI の回答で入る
RERUN = "rerun_ci"
# 工程の定義で、衝突を渡す直す工程のキー（`repair` は失敗を渡す直す工程）
CONFLICT = "conflict"
# 文書だけの失敗（`DocsFailed`）を渡す直す工程のキー（#7032）
DOCS_REPAIR = "docs_repair"
# 直す工程を指すキーの全部。直した回数の記録と上限は、どれもキーに `s` を付けた名前で持つ
REPAIR_KINDS = ("repair", CONFLICT, DOCS_REPAIR)
# 直す工程の AI が、CI の再実行で直る失敗と見分けた理由を持つ記録の項目（再実行を頼むと空に戻る）
RERUN_REASON = "ci_rerun"
# 承認の後にマージを CI で断られ、承認を有効なまま直しているときの、承認した先頭を持つ記録の項目（#7024）
KEPT_APPROVAL = "approval_kept"
# やり直しの理由（本人の却下か、作り直す訳）を持つ、記録の項目
FEEDBACK = "feedback"
# 題と本文の確かめの覚え（`issue_admission.admit` の `kept`）を持つ記録の項目（#7595）
ISSUE_CHECKS = "issue_checks"
# 続きから進む前に作業場所が消えていたことを、流れの入力に載せる記録の項目（#6256）
LOST_TREE = "lost_tree"
# 記録の使用量の項目（`charge` が足し、もう一度流すときも引き継いで累計にする。#6351）
SPENT = spend.RECORDED
# 記録の `times` の工程に残す、その工程の AI の使用量の項目（`spend.charged` の形。AI を呼ばない工程には無い。#6642）
STEP_SPENT = "step_spent"
# 記録の `times` の工程に残す、その工程の AI の呼び出しの一覧（`spend.call_record` の形。AI を呼ばない工程には無い。#7196）
AI_CALLS = "ai_calls"
# 記録の値の型（読めない形の記録を見分ける）
_TYPES: dict[str, type | tuple[type, ...]] = {"usd": (int, float), "times": list, "repairs": int, "conflicts": int, "approvals": list}


class Waiting(Exception):
    """承認の工程で回答を待つ。`approval` は何を承認するか（`what`）と読む材料。"""

    def __init__(self, approval: dict[str, Any]):
        elsewhere = on_github.awaited_elsewhere(approval)
        super().__init__(f"{approval['what']}の承認を待っている" if elsewhere is None else elsewhere["how"])
        self.approval = approval

    def __reduce__(self) -> tuple[Any, ...]:
        return (Waiting, (self.approval,))  # 工程の失敗として記録へ書き、回復で読み戻す


class Rejected(Exception):
    """承認の工程で却下された。`reason` は却下の理由。`required` は Issue の承認の前にマージしない指定で求めた承認か（#6300）。"""

    def __init__(self, reason: str, required: bool = False):
        super().__init__(f"却下された: {reason}")
        self.reason = reason
        self.required = required

    def __reduce__(self) -> tuple[Any, ...]:
        return (Rejected, (self.reason, self.required))  # 工程の失敗として記録へ書き、回復で読み戻す


class Settled(Exception):
    """工程が、残りの工程を行わずに Issue を終えた（流し直した Issue の実装と受け入れ条件が、マージ済みの PR で揃っていた。#6457）。"""


class Edited(Exception):
    """PR を出す前かマージの前に、Issue の本文の人が書いた所が書き換えられた。`reason` を持って実装の工程へ戻る（#6544）。

    `docs_read` は、文書のレビューの結果を持ち続け、作り直した後に読み直させないか（#7033）。
    `back_to` は戻る先の工程の実装の名前（#7076）。"""

    docs_read = False
    back_to = BUILD

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason

    def __reduce__(self) -> tuple[Any, ...]:
        return (Edited, (self.reason,))  # 工程の失敗として記録へ書き、回復で読み戻す


class DocsFailed(Failed):
    """文書を直せば済む失敗。工程に `docs_repair` があれば、コードでなく文書を直す工程へ渡す（#7032）。"""


class Unapproved(Exception):
    """承認した先頭と、これからマージする先頭が違う。工程の `approve` の承認の工程へ戻り、もう一度承認を求める。"""


class NotWaiting(ValueError):
    """承認を待っていない Issue へ回答を渡した。"""


class Relaunch(Exception):
    """今有効な NDF の導入が動いているコードより新しい。新しい工程を始めずに（マージの順番を待つ間なら待つのをやめて）止まり、新しいバージョンで起動し直す。"""

    def __init__(self, newer: upgrade.Newer):
        super().__init__(
            f"NDF の新しいバージョン {newer.after} がある（動いているのは {newer.before}）。新しいバージョンで起動し直して続ける"
        )
        self.newer = newer

    def __reduce__(self) -> tuple[Any, ...]:
        return (Relaunch, (self.newer,))  # 工程の中で上がったときに、失敗として記録へ書いて読み戻す（#6812）


class Unreadable(Exception):
    """記録の形を読めない。続けずに止まる。"""


def record_problem(data: Mapping[str, Any], workflow: Mapping[str, Any]) -> Optional[str]:
    """記録 `data` を工程の定義 `workflow` で続けられないなら、その理由。続けられれば None。"""
    wrong = [k for k, kind in _TYPES.items() if not isinstance(data.get(k), kind) or isinstance(data.get(k), bool)]
    if wrong:
        return f"値の型が違う: {', '.join(wrong)}"
    step = data.get("step")
    if step is not None and step not in {s["id"] for s in workflow["steps"]}:
        return f"工程 {step} がモード {data.get('mode')} の工程の定義に無い"
    return None


def load(name: str) -> dict[str, Any]:
    return contracts.load_json(definition_file(f"{name}.json"))


def definition_file(name: str) -> str:
    """工程の定義と同じフォルダのファイル `name`（定義・指示・回答の形）。"""
    return f"workflow/run/{name}"


def diff_text(git: Git, *args: str) -> str:
    """AI の指示に載せる差分（`git diff` の引数は `args`）。読めなければ `GitError`。

    AI に渡すだけなので、UTF-8 でないファイル（Shift_JIS など）の行は置換文字にして止まらない。削除の本文は出さない（#6175）。"""
    return git.run_bytes("diff", "--irreversible-delete", *args).decode("utf-8", "replace")


@dataclass
class Job:
    """1 つの Issue の作業。`folder` は記録の DB の保存先、`data` は今の記録。"""

    number: int
    folder: Path
    main: Path
    outside: Outside
    data: dict[str, Any] = field(default_factory=dict)
    # マシン間のロック（`lock`）。掛けていなければ None。工程の境目で延ばす（#5926）
    held: Optional[lock.Held] = None
    # `--restart` で片付けたもの（作業場所・ブランチ・閉じた PR）。この回の結果の items にだけ出し、記録には残さない（#6481）
    restarted: Optional[dict[str, Any]] = None
    # この実行で、記録の宛て先を PR の今の宛て先に合わせたか（`destination.follow_moved`。#7022）
    base_followed: bool = False
    # この実行の間に、別のマシンがロックを取り直したか。取り直された後は、工程も外への書き込みも進めない（#7019）
    lock_lost: bool = False

    @classmethod
    def open(cls, number: int, folder: Path, main: Path, outside: Outside) -> "Job":
        found = record.read(folder, number)
        job = cls(number, folder, main, outside, first_record(number))
        if found is not None:
            job.restore(found)
        return job

    def restore(self, data: Mapping[str, Any]) -> None:
        """残した記録 `data` を今の記録にする。前のバージョンの記録に無い項目は、始めの記録（`first_record`）で補う（#7014）。"""
        self.data = {**first_record(self.number), **data}

    def save(self, **values: Any) -> None:
        """記録を変える。流れの中なら、今の記録を実行のイベントへ書く（読み出しはこれを読む）。"""
        self.data.update(values, updated_at=now())
        record.write_event(self.data)

    @property
    def name(self) -> str:
        """人が読む文に書く番号。Redmine のチケットは `#R<番号>`、GitHub の Issue と即時修正の PR は `#<番号>`（#7145）。"""
        return f"#{self.number}" if record.QUICK_FIX in self.data else tracker.shown_ref(self.main, self.number)

    def ticket(self) -> Optional[tracker.TicketLink]:
        """Redmine のチケットの作業なら、その名前と URL。GitHub の Issue と即時修正の PR は None。"""
        return None if record.QUICK_FIX in self.data else tracker.ticket_link(self.main, self.number, os.environ)

    def say(self, text: str) -> None:
        print(f"{self.name} {text}", file=sys.stderr, flush=True)

    @property
    def tree(self) -> Path:
        """作業場所（`prepare` の工程が記録に残す）。"""
        return Path(self.data["worktree"])

    def changed_since(self) -> str:
        """この Issue の変更の起点のコミット。マージ先から分かれた所で、マージの途中（衝突を直した後）なら、マージをコミットした後に分かれる所。

        途中のマージの作業場所には、相手（`MERGE_HEAD`）の変更も入っている。相手がマージ先に含まれれば、起点は相手になり、マージ先の変更を
        自分の変更に数えない（#6955）。相手が作業ブランチの続きなら、push 済みの自分の変更を差分に残す（#6922）。"""
        git = Git(self.tree)
        merging = git.commit_or_none(MERGE_HEAD)
        return git.merge_base(f"{self.data['remote']}/{self.data['base']}", "HEAD", *([merging] if merging else []))

    def worktree_diff(self, only: Sequence[str] = (), since: Optional[str] = None) -> str:
        """この Issue の変更の起点（`changed_since`）からの、作業場所の差分。コミットの前のファイルも、先にコミットしたテストも載せる。`only` があればそのパスだけにする。

        `since` があれば、そのコミットか tree を起点にする。"""
        git = Git(self.tree)
        git.run("add", "-A")
        paths = (f":(literal){p}" for p in only)
        return diff_text(git, self.changed_since() if since is None else since, "--", *paths)

    def skip(self) -> None:
        """今の工程を、することが無いので省いたと記録する（`ndf run --status <番号>` が済みと見分ける）。"""
        self.data["times"][-1]["skipped"] = True

    def feature(self, name: str) -> bool:
        """フィーチャートグル `features.<name>` が今の工程で On か。工程の中で初めて引いた値と決めたスコープを、記録の `times` の
        工程の `features` に残す（引かなければ無い）。同じ工程の中では、設定が変わっても残した値を返す（#6709）。"""
        used = self.data["times"][-1].setdefault(settings.FEATURES, {})
        if name not in used:
            got = step_settings.opened(self.main).resolve(f"{settings.FEATURES}.{name}")
            used[name] = {"value": got.value, "scope": got.scope}
        return bool(used[name]["value"])

    def charge(self, spent: Spend, account: Optional[str] = None, talk: Optional[Talked] = None, **values: Any) -> None:
        """AI の使用量 `spent` を記録へ足し、ほかの値と一緒に残す。続けて流しても累計になる（#6351）。

        記録の項目は `spend.charged` が決める（換算の額・見込みで数えた額・従量の接続で払った額・トークンの量）。
        `account` は AI を起動したアカウントで、あれば工程と一緒に記録の `accounts` へ足す（費用の集計と照らす。#5857）。
        `talk` は会話のキーを持つ呼び出しの会話の記録で、あれば工程・時刻・額と一緒に記録の `talk_calls` へ足す（#6564）。"""
        step = self.data.get("step")
        used = [*self.data["accounts"], {"step": step, "account": account}] if account else None
        if times := self.data["times"]:  # バージョンと工程ごとの集計のため、工程にも残す（#6642）
            times[-1][STEP_SPENT] = spend.charged(times[-1].get(STEP_SPENT), spent)
            times[-1].setdefault(AI_CALLS, []).append(spend.call_record(spent, now()))
        called = {"step": step, **talk._asdict(), "at": now(), "usd": round(spent.usd, 4)} if talk else None
        self.save(
            **spend.charged(self.data, spent),
            **values,
            **({"accounts": used} if used else {}),
            **({CALLS: [*calls_of(self.data), called]} if called else {}),
        )

    def talk_step(self, step: Mapping[str, Any]) -> dict[str, Any]:
        """工程の定義 `step` に、この Issue の会話のキー（`talk`）と、その前の呼び出しの記録（`talk_prior`。無ければ None）を足した写し。

        会話を続けられる工程（実装・直し・文書合わせ）の AI に渡す（#6564・#6565）。"""
        key = run_key(self.outside.repo, self.number)
        prior = next((c for c in reversed(calls_of(self.data)) if c["key"] == key), None)
        return {**step, "talk": key, "talk_prior": prior, "talk_arm": self.arm()}

    def arm(self) -> Optional[str]:
        """この Issue の A/B テストの群（#6567）。記録にあればそれを使い（流し直しでも替えない）、無ければ設定 `run.talk` が `ab` のときだけ
        ほかの Issue の記録から割り当てて残す。やめた群（`ab_decide.stops`）に当たれば `fresh` にする。設定が `ab` でなければ None。"""
        if self.data.get(ab_decide.ARM) is not None:
            return str(self.data[ab_decide.ARM])
        if settings.Settings(self.main, self.main, os.environ).resolve("run.talk").value != AB:
            return None
        others = [{**first_record(n), **d} for n, d in record.read_all(self.folder).items() if n != self.number]
        stopped = {s["arm"] for s in ab_decide.stops({**ab_decide.measures(d), "usd": d["usd"]} for d in others)}
        mode = self.data.get("mode")
        arm = ab_decide.run_arm(others, mode, stopped)
        self.save(**{ab_decide.ARM: arm, ab_decide.ARM_MODE: mode})
        return arm

    def prompt(self, step: Mapping[str, Any], **values: Any) -> str:
        """工程の指示（`step` の `prompt`）へ、Issue の番号・題・本文と `values` を差し込む。続きから流す Issue の本文には、マージ済みの PR と残り、設計だけを作るか直す指示を足す。
        本文を渡す指示には、渡せるコメントを本文と分けて添える（`_comments_note`）。題と本文は、承認の検証を通したものだけを載せる（`Outside.issue_for_ai`。#7595）。

        指示が指す Skill の文書は、あるものだけを残す（`skill_files`）。作業場所（作る前ならメインディレクトリ）に MVV があれば読ませる（#5775）。"""
        issue = self.outside.issue_for_ai(self.number)
        body = issue["body"] + leftover.before_text(self.data.get("before")) + leftover.redesign_text(issue["body"])
        body += design_ahead.drawing_note(self.data, issue["body"])
        tree = Path(self.data["worktree"]) if self.data.get("worktree") else self.main  # 作業場所を作る前の工程は、メインディレクトリで読む
        text = skill_files.load_prompt(definition_file(step["prompt"]), self.say, tree)
        if "{body}" in text:
            body += self._comments_note()
        return text.format(name=self.name, title=issue["title"], body=body, **values)

    def _comments_note(self) -> str:
        """本文の後ろに足す、渡せるコメントの章と、管理先へ読みに行かない決まり（#7644）。AI を呼ぶたびに読み直す。"""
        handed = self.outside.comments_for_ai(self.number)
        if changed := issue_comments.changed_left(self.data, handed.left):
            self.save(**changed)
        if handed.told:
            self.say(handed.told)
        return "".join(f"\n\n{part}" for part in (handed.section, issue_comments.ONLY_GIVEN) if part)


def issue_result(data: Mapping[str, Any]) -> Optional[str]:
    """記録の状態を結果の items の `result` で返す。マージしたが満たしていない受け入れ条件が残れば `PARTIAL`。"""
    state = data.get("status")
    return PARTIAL if state == DONE and data.get("unmet") else state


def take_answer(job: Job, step: Mapping[str, Any]) -> bool:
    """承認の工程 `step` への回答を記録から取り出す（使うのは 1 回だけ）。まだ無ければ偽、却下なら理由を持って `Rejected`。"""
    given = job.data.get("answer")
    if given is None or given["step"] != step["id"]:
        return False
    job.save(answer=None)
    if not given["approved"]:
        raise Rejected(given["reason"] or "理由なし")
    return True


def restart_review(data: Mapping[str, Any]) -> dict[str, Any]:
    """済んだレビューを、もう一度 1 回目から行わせる記録の値。それまでの回の指摘と回数は残す。"""
    return {"review_done": False, "review_start": data["reviews"]}


def restart_docs(read_again: bool = True) -> dict[str, Any]:
    """文書と、設計と仕様の変化の説明を書き直させる記録の値。`read_again` なら文書のレビューも取り直させる（#7033）。"""
    return {DOCS_REDO: True, DESIGN_NOTE: None, **({DOCS_READ: None} if read_again else {})}


def restart_build(data: Mapping[str, Any], reason: str, read_docs_again: bool = True) -> dict[str, Any]:
    """理由 `reason` を持って実装の工程からやり直すときの記録の値。レビュー・文書・検証ブランチでの確かめ・承認を、作り直した中身で取り直させる。"""
    return {FEEDBACK: reason, "verify": {}, KEPT_APPROVAL: None, **restart_review(data), **restart_docs(read_docs_again)}


def drop_kept(job: Job) -> None:
    """CI の失敗を直す間も残した承認（`KEPT_APPROVAL`）を捨てる。直す工程の AI のほかが中身を変え得るときに呼び、承認の工程で聞き直させる（#7024）。"""
    if job.data.get(KEPT_APPROVAL) is not None:
        job.save(**{KEPT_APPROVAL: None})


def approved(data: Mapping[str, Any]) -> bool:
    """最後の回答が承認か。却下の後の作り直しは承認の前に戻っているので偽（#6350）。"""
    given = data.get("approvals")
    return bool(given) and bool(given[-1]["approved"])


def takes_answer(job: Job) -> bool:
    """`--approve`・`--reject` の回答で進む承認を待っているか。GitHub の上の承認かマージ（#6011）か、遊んで確かめる回答（#6702）を待つ Issue は、これでは進まない。"""
    return job.data.get("status") == WAITING and on_github.awaited_elsewhere(job.data["approval"]) is None


def answer(job: Job, approved: bool, reason: Optional[str] = None, by: Optional[str] = None) -> None:
    """承認を待つ Issue へ回答を渡し、記録の `approvals` に残す。次の実行で承認の工程が読む（`answer`）。"""
    if not takes_answer(job):
        raise NotWaiting(f"{job.name} は回答で進む承認を待っていない（状態: {job.data.get('status') or '未着手'}）")
    given = {"step": job.data["step"], "approved": approved, "reason": reason, "by": by, "at": now()}
    job.save(answer=given, approvals=[*job.data["approvals"], given])
    keep(job)
    job.say(f"{job.data['approval']['what']}を{'承認した' if approved else '却下した'}")


def build_step(job: Job) -> Optional[str]:
    """止まった Issue を実装の工程からやり直せるなら、その工程（モードの定義でコードを書く `BUILD` の工程）。やり直せなければ None。

    やり直せるのは、止まった（承認・マージを待っていない）Issue で、実装の工程か、その後の工程にいるものだけ。
    流れている・落ちた実行の記録は書き換えない（回復で流し直す）。実装の前の工程なら、やり直さなくても実装へ進む。
    記録のモードの定義を読めなければ `NotWaiting`。"""
    if job.data.get("status") not in (STOPPED, USER_STOP) or "mode" not in job.data:
        return None
    try:
        defined = _load_mode("", job.data["mode"])["steps"]
    except Unreadable as exc:
        raise NotWaiting(f"{job.name} は実装の工程からやり直せない: {exc}") from exc
    ids = [s["id"] for s in defined]
    build = next((s["id"] for s in defined if s["run"] == BUILD), None)
    return build if build is not None and job.data.get("step") in ids and ids.index(job.data["step"]) >= ids.index(build) else None


def redo_build(job: Job, reason: str) -> None:
    """止まった Issue を、理由 `reason` を持って実装の工程へ戻して記録に残す。作業場所はそのまま残し、実装の AI が読んで直すか捨てるかを決める。

    やり直せない Issue なら `NotWaiting`。レビューと検証ブランチでの確かめは、直した後の実装でやり直す（#6252）。"""
    to = build_step(job)
    if to is None:
        raise NotWaiting(
            f"{job.name} は実装の工程からやり直せない（状態: {job.data.get('status') or '未着手'}・工程: {job.data.get('step')}）"
        )
    job.save(step=to, **restart_build(job.data, reason))
    keep(job)
    job.say(f"実装の工程からやり直す: {reason}")


def first_record(number: int) -> dict[str, Any]:
    """まだ実行の無い Issue の記録。"""
    return {
        "issue": number,
        **spend.charged(None, Spend()),
        "times": [],
        "repairs": 0,
        "conflicts": 0,
        "docs_repairs": 0,
        "reviews": 0,
        "review_fixes": 0,
        "review_findings": [],
        "review_start": 0,
        "approvals": [],
        "upgrades": [],
        "accounts": [],
        CALLS: [],
        "mode_switches": [],
        "split": {},  # 大きい変更を分けるかを決めた記録（`split`。#6981）
        "outputs": {},
        "stopped_at": None,
        "resumes": [],
    }


def keep(job: Job) -> None:
    """流れの外で変えた記録（承認の回答・リリースしたフラグ）を残す。"""
    record.run_turn(job, None)


def skip_closed(job: Job, reason: str = "Issue が閉じているので流さない") -> None:
    """閉じている Issue を流さずに終え、`reason` を記録に残す（`ndf supervisor` がキューへ戻さない。#5979）。"""
    _finish_unrun(job, status=CLOSED, reason=reason)
    job.say(reason)


def hand_over(job: Job, reason: str) -> None:
    """作業を別の Issue へ引き継いで、流さずに終え、記録に残す（即時修正から Issue への切り替え。#6393）。"""
    _finish_unrun(job, status=CLOSED, reason=reason)
    job.say(reason)


def skip_verifying(job: Job, left: Mapping[str, Any]) -> None:
    """マージ済みの PR の残りが確かめだけの Issue を流さずに終え、PR と残り `left` を記録に残す。

    記録は PR を出したマシンと同じ `partial` になるので、このマシンの `ndf supervisor` も確かめ待ちに置く（#6059）。"""
    reason = f"PR #{left['pr']} がマージ済みで、残りは確かめだけなので流さない"
    _finish_unrun(job, status=DONE, reason=reason, **left)
    job.say(reason)


def after_emergency(job: Job, note: Mapping[str, Any]) -> None:
    """緊急停止の止まりの記録 `note`（`stops.EMERGENCY`）のある Issue の記録を、止めた工程の頭からやり直せる形にして残す（#6425）。

    途中の工程の実行（DBOS）は流し直さずに取り消し、止めた工程の時刻を閉じ、記録を人の止まりにして新しい回で残す。
    作業場所の未コミットの変更は触らない。"""
    record.discard_unfinished(job.folder, job.number)
    times = job.data["times"]
    if times and times[-1]["end"] is None:  # 閉じないと、次の回が途中で落ちた工程と取り違えて、途中の記録を読む
        times[-1].update(end=note["at"], ok=False)
    step = note.get("step") or job.data.get("step")
    job.data.update(status=USER_STOP, reason=note["detail"], halted_by=note.get("by"), stopped_at=note["at"], step=step)
    keep(job)


def halt_unstarted(job: Job, step: str) -> None:
    """流し始める前（着手のロックを待つ間）に止める求めを受けた Issue を、人の止まりにして残す（#7640）。"""
    stop_unstarted(job, step, halt.Halted())


def stop_unstarted(job: Job, step: str, exc: Exception) -> None:
    """流し始める前に `exc` で止まった Issue を、止まりにして残す。続きの記録の止まった工程は変えない（#7595）。"""
    job.data = {**job.data, "step": job.data.get("step") or step}
    _record_stop(job, exc)
    _finish_unrun(job, **{k: job.data[k] for k in ("status", "reason", "halted_by", "stopped_at", "step") if k in job.data})


def reset_record(job: Job) -> None:
    """終わった Issue の記録を、使用量と、題と本文を確かめた覚え（`ISSUE_CHECKS`）だけを引き継いで始めからに戻す（開いている Issue をもう一度流す。#6059・#6099・#6351）。

    題と本文を読む口（`Outside.gates`）を置いた後なら、始めから守る実行として、守りの効き始めも入れる。口が記録から読むため（#8208）。"""
    kept = {k: job.data[k] for k in (*SPENT, "accounts", ISSUE_CHECKS) if k in job.data}
    guarded = {record.ISSUE_APPROVAL: {record.SINCE: None}} if job.number in job.outside.gates else {}
    job.data = {**first_record(job.number), **kept, **guarded}


def _finish_unrun(job: Job, **values: Any) -> None:
    """Issue を流さずに、記録を `values`（`status` を含む）にして残す。"""
    for _ in range(2):  # 落ちたままの前の回があれば、1 回目の保存はその回を前の記録で終えるだけなので、もう一度残す
        job.save(**values)
        keep(job)
        if job.data["status"] == values["status"]:
            break


now = record.now


def _step(job: Job, name: str, call: Callable[[], Any]) -> Any:
    """工程 `name` を耐久ステップで行い、記録を工程の後の記録にして値を返す。工程の失敗はここで上げ直す。

    回復で済んだ工程は流さず、記録した出力から記録と失敗を戻す（進めるプロセス `_owner` は今のまま）。流れ（`_walk`）の外の型の失敗は `Failed` にして記録する。"""

    def guarded() -> Any:
        outputs = job.data.setdefault("outputs", {})  # この項目を持たない前のバージョンの記録も続ける
        outputs.pop(name, None)
        try:
            # 工程が起動した子を、この Issue の子として記録する（#5882）。工程の中の動きを記録の時刻とロックへ映す（#6211）。
            # 長く止まって戻ったら、外へ書く前にロックを確かめ直す（#7019）
            with (
                children.owned_by_issue(job.folder, job.number),
                pulse.watch_step(lambda: keeping.record_progress(job)),
                outward.checked_by(lambda: keeping.recheck_lock(job)),
            ):
                return call()
        except (Waiting, Rejected, Unapproved):
            job.data["times"][-1]["held"] = True  # 工程の失敗でなく、人の承認のために進まなかった
            raise
        except Relaunch:
            job.data["times"][-1][RELAUNCHED] = True  # 工程の失敗でなく、起動し直して続きを行う（#6812）
            raise
        except (Settled, Edited):
            raise
        except Failed as failed:
            failed.outage = lost_by(failed)
            _note_cut(job, failed.outage)
            if (kept := failed.kept_output()) is not None:
                outputs[name] = kept
            if failed.spent != Spend():  # 失敗・止めた工程でも、そこまでに AI に掛かった使用量を残す（#6070）
                job.charge(failed.spent, failed.account)
            found_outside.keep_found(job, failed.out_of_scope)
            raise
        except Exception as exc:  # どの失敗でも、記録に残せる形にして流れへ返す
            failure = Failed(f"{type(exc).__name__}: {exc}", note=stops.fault_note(exc), transient=transient.is_transient(exc))
            failure.outage = outage.lost_place(exc)
            _note_cut(job, failure.outage)
            raise failure from exc

    out = record.act(job, name, guarded)
    # 回復で戻す出力は落ちたプロセスが書いたものなので、進めるプロセスは今のものを残す（残さないと `--status` が lost と返す。#6353）
    job.restore({**out["data"], **_owner()})
    if out["error"] is not None:
        raise out["error"]
    return out["value"]


def lost_by(exc: BaseException) -> Optional[str]:
    """失敗 `exc` が接続できない失敗なら、その相手（`outage.TRACKER`・`outage.AI`）。ほかは None。"""
    return (exc.outage if isinstance(exc, Failed) else None) or outage.lost_place(exc)


def _note_cut(job: Job, lost: Optional[str]) -> None:
    """相手 `lost` に接続できずに途中でやめた工程なら、工程の失敗でないフラグを `times` に付ける（#7640）。"""
    if lost is not None:
        job.data["times"][-1][CUT_OFF] = True


def set_aside(entry: Mapping[str, Any]) -> bool:
    """記録の `times` の 1 回が、失敗でなく、人の承認・新しいバージョンでの起動し直し・接続の切れのために途中でやめたものか。"""
    return bool(entry.get("held") or entry.get(RELAUNCHED) or entry.get(CUT_OFF))


def _owner() -> dict[str, Any]:
    """記録を進めるこのプロセスの番号・開始時刻・ホスト名（記録の `pid`・`pid_start`・`host`）。"""
    return dict(pid=os.getpid(), pid_start=process_start.recorded_start(os.getpid()), host=socket.gethostname())


def _step_retrying(job: Job, name: str, call: Callable[[], Any]) -> Any:
    """`_step` で工程を行い、一時的な失敗なら間を置いて同じ工程をリトライする。決まった回数を行っても残れば失敗を上げる。
    相手に接続できない失敗なら、回数に数えず、戻るまで待って同じ工程を続ける（`keeping.wait_back`。#7640）。"""
    left = int(limits.value(TRANSIENT, "attempts"))
    while True:
        try:
            return _step(job, name, call)
        except Failed as failed:
            if failed.outage is not None:
                keeping.check_halt(job)
                keeping.wait_back(job, failed.outage, failed.reason)
                keeping.keep_lock(job)
                continue
            left -= 1
            if not failed.transient or left <= 0:
                raise
            job.say(f"一時的な失敗なのでリトライする（残り {left} 回）: {failed.reason}")
        halt.wait_until(lambda: halt.requested(job.folder, job.number), time.monotonic() + limits.value(TRANSIENT, "interval"))
        keeping.check_halt(job)
        keeping.keep_lock(job)


def run(job: Job, choose: Callable[[Job, Mapping[str, Any]], str], actions: Mapping[str, Action]) -> None:
    """モードが記録に無ければ `choose` で決めて残し、そのモードの定義で最後まで進める。止まったら理由を記録して返る。流れは耐久ワークフローで流す。"""
    _mark_lost_tree(job)
    try:
        record.run_turn(job, lambda j: _run(j, choose, actions))
    finally:
        _end_secretary(job)


def _run(job: Job, choose: Callable[[Job, Mapping[str, Any]], str], actions: Mapping[str, Action]) -> None:
    if job.data.get("status") == DONE:
        job.say("は終わっている")
        return
    # 別のプロセスが、落ちて進んでいない記録を見分ける（`ndf run --status`）。開始時刻で pid の使い回しと区別する
    job.save(**_owner(), **_resume_fields(job))
    if "mode" not in job.data:
        step = load("mode")
        job.save(status=RUNNING, reason=None, step=step["id"])
        try:
            keeping.keep_lock(job)
            mode = _step_retrying(job, step["id"], lambda: choose(job, step))
        except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、止まるのはこの Issue だけにする
            _record_stop(job, exc)
            return
        job.save(mode=mode, step=None)
        if halt.requested(job.folder, job.number):  # もう一度実行すると、決めたモードの最初の工程から進む
            _record_stop(job, halt.Halted())
            return
    try:
        workflow = _load_mode("", job.data["mode"])
    except Unreadable as exc:
        _record_stop(job, exc)
        return
    _drive_from(job, workflow, actions)


def _mark_lost_tree(job: Job) -> None:
    """記録の作業場所が消えていれば、流れの入力（`job.data`）に `LOST_TREE` を載せる。流れの中の `_restore_tree` が読んで外す。"""
    where = job.data.get("worktree")
    job.data[LOST_TREE] = bool(where) and job.data.get("status") != DONE and not Path(where).exists()


def _restore_tree(job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action]) -> None:
    """流れの入力が作業場所の消えたことを示し、今の工程が作業場所を作る工程より後なら、その工程をもう一度行う（#6256）。

    作る工程は、リモートに残った作業ブランチを起点に選ぶ（`prior.start_point`）ので、push 済みの作業はそこから続く。"""
    if not job.data.pop(LOST_TREE, False):
        return
    order = [s["id"] for s in workflow["steps"]]
    making = next((s for s in workflow["steps"] if s["run"] == "prepare"), None)
    if making is None or order.index(job.data["step"]) <= order.index(making["id"]):
        return
    job.say(f"作業場所 {job.data['worktree']} が無いので作り直す")
    _step_retrying(job, making["id"], lambda: actions[making["run"]](job, making, None))


def _load_mode(which: str, mode: str) -> dict[str, Any]:
    """モード `mode` の工程の定義。このバージョンに無い・読めないなら `Unreadable`。`which` は理由の文でモードの前に添える語。"""
    try:
        return load(mode)
    except Exception as exc:  # ファイル: 定義が無い・読めない
        raise Unreadable(f"{which}モード {mode} の工程の定義を読めない（{type(exc).__name__}）") from exc


def drive(job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action]) -> None:
    """記録の工程から最後まで進める。止まったら理由を記録して返る（例外を上げない）。流れは耐久ワークフローで流す。"""
    _mark_lost_tree(job)
    try:
        record.run_turn(job, lambda j: _drive_from(j, workflow, actions))
    finally:
        _end_secretary(job)


def _end_secretary(job: Job) -> None:
    """Issue の実行が終わったら（済んだ・止まった・承認を待つ）、この Issue のセクレタリーを止め、引継ぎ文書を片付ける（#6566）。"""
    if secretary.close_talk(job.folder, job.main, run_key(job.outside.repo, job.number)):
        job.say("のセクレタリーを止めた")


def _drive_from(job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action]) -> None:
    if job.data.get("status") == DONE:
        job.say("は終わっている")
        return
    try:
        problem = record_problem(job.data, workflow)
        if problem is not None:
            raise Unreadable(problem)
        _walk(job, workflow, actions)
    except Relaunch as up:
        moved = {"from": up.newer.before, "to": up.newer.after, "step": job.data["step"], "at": now()}
        held = job.data.get("hold")  # 起動し直した実行は、マージの順番の列の位置を保つ（#6772）
        kept = {"hold": {**held, RELAUNCHED: True}} if held else {}
        job.save(
            status=STOPPED, reason=str(up), stopped_at=now(), relaunch=up.newer.fields(), upgrades=[*job.data["upgrades"], moved], **kept
        )
        job.say(f"止まった（{job.data['step']}）: {up}")
    except Waiting as waiting:
        job.save(status=WAITING, reason=str(waiting), approval=waiting.approval)
        hint = f"{ANSWER_HINT}と、" if takes_answer(job) else "済んだ後に、"
        job.say(f"止まった（{job.data['step']}）: {waiting}。{hint}同じコマンドで続きから進む")
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、止まるのはこの Issue だけにする
        _record_stop(job, exc)


def _resume_fields(job: Job) -> dict[str, Any]:
    """止まっていた Issue を再開するときに記録へ足す値（止まった工程・止まった時刻・再開した時刻）。止まっていなければ空。"""
    since = job.data.get("stopped_at")  # この項目を持たない前のバージョンの記録も続ける
    if since is None:
        return {}
    row = {"step": job.data.get("step"), "stopped_at": since, "resumed_at": now()}
    return {"stopped_at": None, "resumes": [*job.data["resumes"], row]}


def _record_stop(job: Job, exc: Exception) -> None:
    if isinstance(exc, halt.Halted) or halt.requested(
        job.folder, job.number
    ):  # 止める求めで子が止まって工程が失敗したのも、求めで止まったとする
        asked = halt.read(job.folder, job.number)
        if asked is None or not asked["now"]:  # 緊急停止の求めは halts に残す（もう一度実行したときに消す。#6425）
            halt.withdraw_request(job.folder, job.number)
        if asked is None:  # 書いた側が分からない止まりを、人が止めたと記録しない（#6397）
            job.save(status=STOPPED, reason=halt.UNKNOWN_REASON, halted_by=None, stopped_at=now())
            job.say(f"止まった（{job.data.get('step')}）: {halt.UNKNOWN_REASON}")
            return
        by = asked["by"]
        job.save(status=USER_STOP, reason=asked["reason"], halted_by=by, stopped_at=now())
        job.say(
            f"止まった（{job.data.get('step')}）: {asked['reason']}（求めを書いた側: {by.get('command')}・PID {by.get('pid')}・会話 {by.get('session')}）"
        )
        return
    if isinstance(exc, Unreadable):
        reason = (
            f"記録の形を読めないので続けない（NDF {upgrade.OWN_VERSION}）: {exc}。記録を書いたバージョンの NDF で続けるか、記録を確かめる"
        )
    else:
        reason = exc.reason if isinstance(exc, Failed) else f"{type(exc).__name__}: {exc}"
    note = exc.note if isinstance(exc, Failed) else stops.fault_note(exc)
    if note is None and (place := lost_by(exc)) is not None:  # 計画が失敗に数えず、接続が戻ったら続ける（#7642）
        note = stops.outage_note(place)
    if note is not None:  # 種類の値で読めるように、止まりの記録にも残す（#5875）
        stops.write(job.folder, [job.number], note, reason)
    job.save(status=STOPPED, reason=reason, stopped_at=now())
    job.say(f"止まった（{job.data.get('step')}）: {reason}")  # 読めない記録は工程を持たないことがある
    if (raised := stops.raised_at(exc)) is not None:  # `ndf supervisor` が起動した実行では queue-run-<番号>.err に残る（#7647）
        job.say(f"例外の出た所: {raised}")


def check_version(job: Job) -> None:
    """今有効な NDF の導入が動いているコードより新しいかを読み、新しければ `Relaunch` を上げる。"""
    found = upgrade.installed_newer(job.main)
    if found is not None:
        raise Relaunch(found)


def _switch(job: Job) -> dict[str, Any]:
    """記録の `switch`（切り替えの工程が決めた先のモード `mode`・進め直す工程 `step`・向き・理由）の定義を読み、記録のモードと次の工程を移して返す。

    モードと次の工程は 1 回の保存で移すので、もう一度実行すると切り替えた先のモードの定義で続きから進む。
    切り替えは、元のモード（`from`）と切り替えた工程（`after`）・時刻を添えて記録の `mode_switches` へ足す。"""
    to = job.data["switch"]
    workflow = _load_mode("切り替える先の", to["mode"])
    if to["step"] not in {s["id"] for s in workflow["steps"]}:
        raise Unreadable(f"工程 {to['step']} がモード {to['mode']} の工程の定義に無い")
    before = job.data.get("mode")
    moved = {**to, "from": before, "after": job.data["step"], "at": now()}
    job.save(
        mode=to["mode"],
        mode_reason=f"{before} から切り替えた: {to['reason']}",
        mode_switches=[*job.data["mode_switches"], moved],
        switch=None,
        step=to["step"],
        **restart_docs(),
    )
    job.say(f"モードを {before} から {to['mode']} へ切り替えた: {to['reason']}")
    return workflow


def _next_workflow(job: Job, workflow: Mapping[str, Any], done: str) -> Optional[Mapping[str, Any]]:
    """工程 `done` の後に進む工程を記録に残し、続きを進める工程の定義を返す。最後の工程を終えたら記録を終わりにして None。

    切り替えの工程が記録の `switch` を残していれば、切り替えた先のモードの定義を返す（`_switch`）。"""
    if job.data.get("switch"):
        return _switch(job)
    order = [s["id"] for s in workflow["steps"]]
    at = order.index(done) + 1
    if at == len(order):
        job.save(status=DONE)
        job.say(f"終わった: PR #{job.data['pr']} をマージした")
        return None
    job.save(step=order[at])
    return workflow


def _go_back(job: Job, steps: Mapping[str, Mapping[str, Any]], to: Optional[str], why: Exception, **saved: Any) -> None:
    """承認を得られなかった工程から、戻る先の工程 `to` へ移し、`saved` も同じ 1 回の保存で残す。戻る先の無い工程なら `why` を理由に止まる。"""
    if to is None:
        raise Failed(str(why)) from why
    job.say(f"{why} → {steps[to]['label']}")
    job.save(step=to, **saved)


def _rejected_to(workflow: Mapping[str, Any], step: Mapping[str, Any], rejected: Rejected) -> Optional[str]:
    """却下で戻る工程。工程の `reject` が無くても、Issue の指定で求めた承認の却下なら実装の工程へ戻す（#6300）。"""
    if "reject" in step or not rejected.required:
        return step.get("reject")
    return next((s["id"] for s in workflow["steps"] if s["run"] == BUILD), None)


def _move_slot(job: Job, run: str) -> None:
    """実装の名前が `run` の工程の前に、`ndf supervisor` のスロットを返すか取り直す。マージを待つ間は返し、AI かテストを動かす工程の前に
    取り直す（#6641）。"""
    if run == queue_slot.FREEING:
        queue_slot.give_back(job.folder, job.number)
    elif run not in queue_slot.WITHOUT and queue_slot.slot_returned(job.folder, job.number):
        job.say("ndf supervisor のスロットが空くのを待つ")
        queue_slot.wait_slot(job.folder, job.number)
        keeping.check_halt(job)
        keeping.keep_lock(job)  # 待つ間に別のマシンが取り直していれば進まない


def _act_if_on(job: Job, step: Mapping[str, Any], action: Action) -> None:
    """工程 `step` を行う。工程の `feature` のフラグが Off なら、行わずに省いたと記録する（#6709）。設計だけの回では、コードを前提にする工程（`coded`）も省く（#7278）。
    実装の工程の後に入った頼みが分かっていれば、行わずに実装の工程へ戻る（#7681）。"""
    job.outside.refuse_unbuilt(job.number)
    name = step.get("feature")
    if name is not None and not job.feature(name):
        job.say(f"フラグ {name} が Off なので飛ばす")
        job.skip()
        return
    if job.data.get(design_ahead.DRAWING) and "coded" in step:
        job.say("設計だけを作る回なので飛ばす")
        job.skip()
        return
    action(job, step, None)


def _first_step(job: Job, workflow: Mapping[str, Any]) -> str:
    """続きから進める工程。記録の工程が `after` を持ち、その工程が最後の実装とモードの切り替えの後にまだ通っていなければ、`after` の工程から進める。

    文書を検査の前に書き、切り替えの後に文書から進めていたバージョンの記録が、検査とレビューを通らずに PR へ進まないためである（#7032・#7033）。"""
    at = job.data.get("step") or workflow["steps"][0]["id"]
    needed = next((s["after"] for s in workflow["steps"] if s["id"] == at and "after" in s), None)
    if needed is None:
        return str(at)
    before = {s["id"] for s in workflow["steps"] if s["run"] == BUILD}
    before |= {m["after"] for m in job.data["mode_switches"][-1:]}  # 切り替えた工程の前の検査は、切り替える前のモードのもの
    last = next((t["step"] for t in reversed(job.data["times"]) if t["ok"] and t["step"] in {needed, *before}), None)
    return str(at if last == needed else needed)


def _walk(job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action]) -> None:
    # 落ちたプロセスが残したマージの待ち（`order` の `waiting`）は消す。残ると、固まっても止まりと見分けられない
    job.save(
        status=RUNNING,
        reason=None,
        relaunch=None,
        waiting=None,
        **_resume_fields(job),
        step=_first_step(job, workflow),
    )
    drop_kept(job)  # 止まっている間に、人が作業場所を変えたかもしれない
    queue_slot.forget_stale(job.folder, job.number)
    used = dict.fromkeys(REPAIR_KINDS, 0)
    watch = durable_calls.patched(PATCH)  # 確かめを入れる前の形で記録した実行の回復では偽
    _restore_tree(job, workflow, actions)
    while True:
        keeping.check_halt(job)
        keeping.keep_lock(job)
        if watch:
            check_version(job)
        steps = {s["id"]: s for s in workflow["steps"]}
        step = step_settings.with_step(job.data["step"], steps[job.data["step"]], step_settings.opened(job.main))
        _move_slot(job, step["run"])
        job.say(step["label"])
        try:
            _step_retrying(job, step["id"], lambda: _act_if_on(job, step, actions[step["run"]]))
        except Rejected as rejected:
            again = restart_build(job.data, f"承認で却下された: {rejected.reason}")
            _go_back(job, steps, _rejected_to(workflow, step, rejected), rejected, **again)
            continue
        except Unapproved as stale:
            _go_back(job, steps, step.get("approve"), stale)
            continue
        except Edited as edited:
            back = next((s["id"] for s in workflow["steps"] if s["run"] == edited.back_to), None)
            _go_back(job, steps, back, edited, **restart_build(job.data, edited.reason, not edited.docs_read))
            continue
        except Settled as settled:
            job.save(status=DONE, reason=str(settled))
            job.say(f"終わった: {settled}")
            return
        except Failed as failed:
            _repair(job, workflow, actions, step, failed, used)
            continue
        following = _next_workflow(job, workflow, step["id"])
        if following is None:
            return
        workflow = following


def _repair(
    job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action], step: Mapping[str, Any], failed: Failed, used: dict[str, int]
) -> None:
    """失敗した工程 `step` を直す工程で直し、記録の工程を直した後の工程にする。直せない・上限なら失敗を上げる。

    `used` は直す工程のキー（`REPAIR_KINDS`）ごとの回数で、ここで数える。
    直す工程の AI が CI の再実行で直る失敗と返したら（記録の `ci_rerun`）、落ちたジョブを再実行し、失敗した工程からやり直す（#6362）。"""
    kind = next((k for k, sort in ((CONFLICT, Conflict), (DOCS_REPAIR, DocsFailed)) if isinstance(failed, sort) and k in step), "repair")
    keeping.check_halt(job)  # 止める求めで子が止まった失敗を直しに回さない
    if failed.log is None or kind not in step:
        raise failed
    limit = workflow[f"{kind}s"]
    if used[kind] >= limit:
        if kind == "repair":
            job.save(**{ab_decide.CAPPED: True})  # 群を途中でやめる条件が数える（#6567）
        raise Failed(f"{used[kind]} 回直しても通らない: {failed.reason}") from failed
    _move_slot(job, workflow["repair"][step[kind]]["run"])  # 待つ間に止めた直しを、直した回数に数えない
    used[kind] += 1
    job.save(**{f"{kind}s": job.data[f"{kind}s"] + 1})  # 直した回数（repairs・docs_repairs）と解いた衝突の回数（conflicts）
    repair = step_settings.with_step(step[kind], workflow["repair"][step[kind]], step_settings.opened(job.main))
    job.say(f"{failed.reason} → {repair['label']}（{used[kind]}/{limit} 回目）")
    log = failed.log
    _step_retrying(job, step[kind], lambda: actions[repair["run"]](job, repair, log))
    if job.data.get(RERUN_REASON) is None:
        job.save(step=repair["then"])
        return
    used[kind] -= 1  # 直していないので、直した回数に数えない。再実行の回数の上限は `ci_rerun` が持つ
    job.save(**{f"{kind}s": job.data[f"{kind}s"] - 1})
    _step_retrying(job, RERUN, lambda: actions[RERUN](job, step, log))
