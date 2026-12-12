"""レーンのステートマシンの型（#3097）: 計画のステートマシンとレーンのステートマシンの畳み込みの結果と、行の状態の語。DB を読まない。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf import contracts
from ndf.contracts import named_cap
from ndf.progress.lane.merge_files import MergeFiles

if TYPE_CHECKING:
    from ndf.progress.lane.machine_rows import MachineRow

# 計画のステートマシンの中の、計画そのものの行のキー（規則・形の番号を持つ）。レーン名の形に当たらない語にする
PLAN_ROW = "@plan"
# 行の状態の語（コントラクト progress.json の row_states.lane。計画の状態 table_states.plan も同じ語）
PENDING, RUNNING, COMPLETED, CANCELLED = "pending", "running", "completed", "cancelled"
# 計画だけが持つ状態: 区切りで止めた（実行中の行は終わりまで流し、次の行を起動しない。同じ名前で再開できる）
PAUSED = "paused"
DONE_STATES = (COMPLETED, CANCELLED)
# レーンの状態の語のうち、行の状態に無いもの（after 待ち）
WAITING_AFTER = "waiting_after"
# まとめたリリースが止まったことを知らせるリクエストの種類。閉じると `ready` が指すリクエストの起動の記録は、打った回数を 0 に戻し、
# 再開の項目（`RESUMED`）を付けて残る（結び付けた実行と後処理の結果を捨てずに、止まった所から実行し直す。#5119）
RELEASE_STUCK = "release_stuck"
RESUMED = "resumed"
# 止まりを閉じるときに再開を指定した、取り消された実行の id（`ndf lanes request close --resume-run`）。この項目の実行の取り消しでは止めない。
# 知らせを閉じるだけでは立たず、人が取り消した CD を再開の指示なしに起動し直さない（#5119 の r3-5）
RESUMED_RUN = "resumed_run"
# 起動の記録（`release_dispatched`）の `step` のうち、組み立ての起動の語。この記録は組み立ての開始の記録へ畳み、リクエストへは畳まない
DISPATCH_ASSEMBLE = "assemble"
# フェーズへの出入りの事象（#4050）。行がフェーズに入った・候補の全部が待った（レーン）と、待ちの知らせ（計画）
ROW_ENTERED, ROW_HELD, LANE_HELD = "row_entered", "row_held", "lane_held"
# 行の終わりの知らせ（計画。`row_ended` と同じトランザクションで書く。#4050）
LANE_ROW_ENDED = "lane_row_ended"
# 待つ間に変わったファイルを conductor が読んで続けると判断した事象（#4050 の E7a）
ROW_DRIFT_REVIEWED = "row_drift_reviewed"
# 行の触る場所の観測の事象（計画。#4295）。設計で確定した触るファイルと、単位の PR が変えたファイル
TOUCHES_FOUND = "touches_found"
# 観測の取得の失敗の回数（計画）と、重なりを比べ終えた記録（計画）
TOUCHES_RETRY, TOUCHES_COMPARED = "touches_retry", "touches_compared"
# 重なりの知らせ（計画のリクエストの中身の kind）。開いていても計画は完了する
TOUCHES_OVERLAP = "touches_overlap"
# 取得の失敗の回数のキー（`touches_retry` と読み損ねた計画）と、比べられないまま完了した相手のキー（`plan_completed`）
FAILURES, UNVERIFIED = "failures", "unverified"
# レーンの質問（AskUserQuestion）のリクエストの種類（中継のラッパーが書く。#3035）と、レーンのリリース承認のリクエストの種類（`ndf.progress.gate` が書く。
# リクエストの ID の頭にも使う）。待機の判定（`waits.standby_of`）が読むので、計画のパッケージを読まない向きでここに置く（#5151）
QUESTION_KIND, RELEASE_KIND = "lane_question", "lane-release"
# 待機の待ちの理由: フェーズの待ちと、承認の回答待ち（中継の読み手と同じ値を `named_cap` の 1 か所から引く）
PHASE_WAIT, APPROVAL_WAIT = named_cap.STANDBY_PHASE, named_cap.STANDBY_APPROVAL
# 行の入力の args に --mode が無いときのモード
DEFAULT_MODE = "standard"
# 空いた時間にやることの一覧の事象（計画。#4050 の決定 7）と、一覧を作り直す時点になる行の終わりの知らせ（計画）
IDLE_LISTED, IDLE_ADJUSTED, LANE_ROW_ENDED = "idle_listed", "idle_adjusted", "lane_row_ended"
# 重なってもマージで解くファイルの一覧の記録の事象（計画。#5298）。設定ファイルの一覧を同期した最後の値を持つ
MERGE_FILES_SET = "merge_files_set"
# `lane_changed` の中身の `rule` の値（#5298）: 既定の順序が `after` を足した変更と、足した `after` を外した変更。
# `rule` の無い変更はオーガナイザーのもの
ORDER_RULE, LIFT_RULE = "default_order", "default_order_lifted"
# 足した `after` を外さなかった理由（組ごと）と、断った組と判定の入力の番号を残す事象（計画。#5298）
ORDER_KEPT, ORDER_CHECKED = "default_order_kept", "default_order_checked"
# レーンの設定の変更の事象（計画）と、順番表の行を足す・動かす事象（レーン）
LANE_CHANGED, ROW_ADDED, ROW_MOVED = "lane_changed", "row_added", "row_moved"
# 足した `after` を外せるかの判定の入力を変える事象の種類（#5298）。計画の事象と、レーンのステートマシンの事象。
# `touches_found` は設計の記録だけを数える（`fold._note_input`）。外す判断は差分を読まない
PLAN_INPUT_KINDS = frozenset(
    {"created", "lane_added", LANE_CHANGED, TOUCHES_FOUND, "touches_released", "touches_restored", MERGE_FILES_SET}
)
LANE_INPUT_KINDS = frozenset({ROW_ADDED, ROW_MOVED, "row_cancelled", "row_started", "row_ended"})
# `lane_changed` の中身の、`lane add --replace` が移した元の行 `<レーン>/<行>`（#5298）。この変更は `after` を付け替えるだけで、
# オーガナイザーが `after` を書いた変更と違い、既定の順序が足した組を手放さない
MOVED = "moved_from"


@dataclass(frozen=True)
class IdleFold:
    """計画の一覧の事象の畳み込み（`fold.fold_idle`）。

    `listed` は最後の `idle_listed` の中身（無ければ None）と `listed_seq` はその番号、`adjusted` は課題 → 最後の調整
    （`pin`・`exclude` と書いた番号。`clear` で消える）、`ended_seq` は最後の `lane_row_ended` の番号（無ければ 0）。
    `touched` は課題 → 最後の `idle_adjusted` の番号（`clear` も含む。項目の世代に使う）、`idle_seq` は最後の `idle_listed`・
    `idle_adjusted` の番号、`ended_at` は最後の `lane_row_ended` の時刻（#4050 の Task 12）。
    """

    listed: Optional[dict[str, Any]] = None
    listed_seq: int = 0
    adjusted: dict[int, tuple[str, int]] = field(default_factory=dict)
    ended_seq: int = 0
    touched: dict[int, int] = field(default_factory=dict)
    idle_seq: int = 0
    ended_at: Optional[datetime] = None


@dataclass(frozen=True)
class DefaultAfter:
    """既定の順序が足した `after` の組 1 つ（#5298）。`row` は後にした側の行のキー、`ref` は足した `after` の値、
    `kept` は最後に記録した、外さなかった理由（記録が無ければ None）。
    """

    row: str
    ref: str
    kept: Optional[str] = None


@dataclass(frozen=True)
class Checked:
    """最後の `default_order_checked`（#5298）。`basis` はステートマシンの ID → 判定の入力を変えた最後の事象の番号、
    `refused` はそのとき断った組（レーン, 行のキー, ref）。
    """

    basis: Mapping[str, int]
    refused: tuple[tuple[str, str, str], ...]


@dataclass(frozen=True)
class LaneSpec:
    """計画のステートマシンのレーンの行。`after` の要素は `<レーン>`（レーンの全行）か `<レーン>/<行のキー>`。

    `sprint_plan` と `goal` は、最初の順番表を作業から作ったレーンが指したスプリント実行計画の名前と目標（#4550）。
    """

    name: str
    machine_id: str
    kind: str
    touches: tuple[str, ...]
    after: tuple[str, ...] = ()
    repo: Optional[str] = None
    # 一覧から割り当てたレーンの課題（`lane_added` の `idle`。人が足したレーンは None。#4050 の Task 12）
    idle: Optional[int] = None
    sprint_plan: Optional[str] = None
    goal: Optional[str] = None
    # 設計で触る場所を決めるレーン。設計の記録の無い設計中の行を I13 の触る場所の比較から外す（#4295）
    touches_from_design: bool = False
    # 既定の順序が足し、自動で外してよい `after` の組。どの組の `ref` も `after` にある（#5298 の不変条件 I38）
    default_after: tuple[DefaultAfter, ...] = ()


@dataclass(frozen=True)
class RowTouches:
    """行の `touches_found` の畳み込み（#4295）。

    `design_seq`（0 は記録なし）・`design_pr` は直近の設計の記録の事象の番号と読んだ設計 PR、`design` はその一覧
    （読めなかった記録は None）。`changed` は変えたファイルの和、`read` は読んだ（リポジトリ, PR, マージ先, head）、
    `pulls` は行へ振り分けた（リポジトリ, PR）、`final_seq` は最後の観測の事象の番号。
    """

    design_seq: int = 0
    design_pr: Optional[int] = None
    design: Optional[tuple[str, ...]] = None
    changed: frozenset[str] = frozenset()
    read: frozenset[tuple[str, int, str, str]] = frozenset()
    pulls: frozenset[tuple[str, int]] = frozenset()
    final_seq: Optional[int] = None
    # 行の最後の `touches_found` の事象の番号
    seq: int = 0


@dataclass(frozen=True)
class ScopeChange:
    """触る場所か `after` を変えた事象 1 件。`row` が None ならレーンの設定の変更。変えていない項目は None。

    `batch` は、複数のレーンを 1 回で変えた操作（`plan.change_lanes`）の事象どうしが同じ値を持つ識別子（#5299）。
    """

    seq: int
    lane: str
    row: Optional[str] = None
    files: Optional[tuple[str, ...]] = None
    after: Optional[tuple[str, ...]] = None
    batch: Optional[str] = None


@dataclass(frozen=True)
class Request:
    """レーンの側からオーガナイザーへのリクエスト（`request_opened`）。閉じたら `closed` に理由を持つ。

    `answer` は回答の記録（`request_answered`。`result`・`reason`・`by`・`row`・`sprint_id`）、`delivered` は回答を渡した記録の
    `via`（`answer_delivered`）、`delivered_seq` はその事象の番号（予約より後に渡したかを比べる。#5151）、`level` は閉じるときに
    指定した上げる桁、`dispatched` はマージの起動の記録（`release_dispatched`）。
    `closed_rule` は既定の順序が閉じたときの結果の語（閉じるイベントの `rule`。#5298）で、それ以外の閉じ方は None。
    """

    key: str
    lane: Optional[str]
    body: dict[str, Any]
    reason: Optional[str]
    closed: Optional[str] = None
    # まとめたリリースの結果（result・version・release・batch。released では store・delivery も）。`release_recorded` か、
    # 回答で閉じた `request_closed` が置く。結果の無いリクエストは None
    release: Optional[dict[str, Any]] = None
    answer: Optional[dict[str, Any]] = None
    delivered: Optional[str] = None
    delivered_seq: int = 0
    level: Optional[str] = None
    dispatched: Optional[dict[str, Any]] = None
    closed_rule: Optional[str] = None


@contracts.cached_reader
def gate_source_prefix() -> str:
    """承認ゲートの質問の区分の頭（`Request.body` の `source`）。guard `ask-forward` の `params`（`contracts/hooks/guards.json`）が持つ。"""
    guards = contracts.load_json("hooks/guards.json")["guards"]
    return next(g["params"]["gate_prefix"] for g in guards if "gate_prefix" in g["params"])


def gate_source(body: Mapping[str, Any]) -> bool:
    """リクエストの中身が承認ゲートの質問の区分を持つか。回答の記録（`plan.gate_question`）と待機の判定（`waits.standby_of`）が使う。"""
    source = body.get("source")
    return isinstance(source, str) and source.startswith(gate_source_prefix())


@dataclass(frozen=True)
class Wait:
    """待機レーンの待ち 1 つ。`reason` は `phase`（キーは `row_held` の番号）か `approval`（キーはリクエストのキー）。"""

    reason: str
    key: str


MARK_LEFT = "left"


@dataclass(frozen=True)
class StandbyMark:
    """計画の事象 `standby_left`（`kind` は `left`）か `standby_returned`（`returned`。事由があれば `returned-partial`・`returned-spent`・`returned-vanished`）1 件（#5151）。

    `act` は待機を出る手のキー、`row` は行のキー、`seq` は事象の番号、`covers` は事象が載せた待ち全体。`child` は `standby_left` が残した
    （ラッパーの pid, 子の child_pid）で、予約より前から生きている子と見分けるために使う。
    """

    kind: str
    act: str
    row: str
    seq: int
    at: datetime
    covers: tuple[Wait, ...]
    child: Optional[tuple[int, Optional[int]]] = None


@dataclass(frozen=True)
class Standby:
    """`waits.standby_of` の返り。`waits` は覆われていない待ち、`released` はそのうち解けた待ち、`reserved` は未完了の予約（待ちとは独立）。
    `unresumed` は、承認を予約の後に渡した（受領した）が予約の `act` を持つ `row_resumed` がまだ無い予約（ラッパーが消えたら戻す。#5151）。"""

    waits: tuple[Wait, ...] = ()
    released: tuple[Wait, ...] = ()
    reserved: Optional[StandbyMark] = None
    unresumed: Optional[StandbyMark] = None


@dataclass(frozen=True)
class PlanView:
    """計画のステートマシンの畳み込み。"""

    machine_id: str
    name: str
    state: str
    rules: tuple[str, ...]
    formats: dict[str, Any]
    ndf_version: Optional[str]
    lanes: dict[str, LaneSpec] = field(default_factory=dict)
    requests: dict[str, Request] = field(default_factory=dict)
    repo: Optional[str] = None
    idle: IdleFold = field(default_factory=IdleFold)
    # 作成に渡した計画のファイルの種類と要約（created の source。#4550 の前に作った計画は None）
    source: Optional[dict[str, Any]] = None
    # （レーン, 行）→ 行の観測の記録と、触る場所か after を変えた事象の並び（事象の順。#4295）
    touches: dict[tuple[str, str], RowTouches] = field(default_factory=dict)
    scope_log: tuple[ScopeChange, ...] = ()
    # 工程 document-review を持つモードの名前（`read_plan` が埋める。#4295）
    design_modes: frozenset[str] = frozenset()
    # （レーン, 行, 取得の種類）→（失敗の回数, 数えている設計 PR の番号）
    retries: dict[tuple[str, str, str], tuple[int, Optional[int]]] = field(default_factory=dict)
    # 最後の比較の seen と、最後の fresh な比較の seen（ステートマシンの ID → 比べ終えた事象の番号）
    seen: dict[str, int] = field(default_factory=dict)
    fresh_seen: dict[str, int] = field(default_factory=dict)
    # 最後の比較の、触る場所どうしの重なり・ほかの計画の所在・読めなかったほかの計画（計画の ID → 境界など）
    design_overlaps: tuple[dict[str, Any], ...] = ()
    places: tuple[dict[str, str], ...] = ()
    owed: dict[str, dict[str, Any]] = field(default_factory=dict)
    # （レーン, 行）→ スプリントの文脈の今の design_pr（`lane.read_view` が埋める。記録を持つ実行中の行のうち、実装前の行と既定の順序が足した組の行だけ）
    current_design_prs: dict[tuple[str, str], Optional[int]] = field(default_factory=dict)
    # 比べられないまま完了した相手（`plan_completed` の unverified）
    unverified: tuple[dict[str, Any], ...] = ()
    # 完了に最後の観測を求めるか（触る場所を観測する耐久ワークフローが読み直すときに立てる。I6）
    require_final: bool = False
    # 触る場所を外したレーンの作業（レーン, 行のキー）
    released: frozenset[tuple[str, str]] = frozenset()
    # （レーン, 行）→ 直近に比較から外すか戻した事象の番号。観測がその行を比べ直すのに読む（#4295）
    release_seqs: dict[tuple[str, str], int] = field(default_factory=dict)
    # レーンが自分で決めた質問の記録（`lane_decided` の中身にレーンの名前を足した値）。書いた順
    decided: tuple[dict[str, Any], ...] = ()
    # まとめたリリースの組み立ての開始の記録（`release_assembly_started` の中身）。書いた順
    assemblies: tuple[dict[str, Any], ...] = ()
    # 重なってもマージで解くファイルの一覧と、同期の失敗の診断・最後の `merge_files_set` の事象の番号（無ければ空・None・0。#5298）
    merge_files: MergeFiles = field(default_factory=MergeFiles)
    merge_files_invalid: Optional[str] = None
    merge_files_seq: int = 0
    # 足した `after` を外さなかった最後の判定と、ステートマシンの ID → 判定の入力を変えた最後の事象の番号（#5298。
    # レーンのステートマシンの番号は `lane.read_view` が足す）
    checked: Optional[Checked] = None
    input_seqs: dict[str, int] = field(default_factory=dict)
    # （レーン, 待ちの理由, 待ちのキー）→ そのキーの最後の `standby_left`・`standby_returned`（#5151）
    standby_marks: dict[tuple[str, str, str], StandbyMark] = field(default_factory=dict)
    # （レーン, 予約の手のキー）→ 最後の `standby_tried`（事象の番号, `outcome`, `attempt`）。引き継いだ予約の確認が「予約の後に打った試行」を事象の番号で見分ける（#5151）
    standby_tries: dict[tuple[str, str], tuple[int, str, Optional[str]]] = field(default_factory=dict)

    def open_requests(self) -> list[Request]:
        return [r for r in self.requests.values() if r.closed is None]

    def lane_repo(self, name: str) -> Optional[str]:
        """レーンが動くリポジトリ。`repo` を定義しないレーンは計画のリポジトリ（`repo`）で動く。

        同じリポジトリかの判定（計画の決まりの検査と起動）はこの値どうしを比べる唯一の規則である。
        """
        declared = self.lanes[name].repo
        return declared if declared is not None else self.repo

    def with_after(self, name: str, after: tuple[str, ...]) -> PlanView:
        """レーン `name` の `after` を `after` に置き換えた計画。元の計画は変えない。"""
        return replace(self, lanes={**self.lanes, name: replace(self.lanes[name], after=after)})


@dataclass(frozen=True)
class LaneRow:
    """レーンのステートマシンの行（スプリント 1 つ）。`answered_seq`・`resumed_seq` は回答と next のマーカーの事象の番号、
    `recovery_seq` は最後の再開の指示（`row_recovery_requested`。#4575）の事象の番号で、指示が無ければ 0。

    `work` と `touches` は、スプリント実行計画の作業から作った行の作業の名前と触る場所（#4550。それ以外の行は None）。
    """

    key: str
    input: dict[str, Any]
    state: str
    sprint_id: Optional[str] = None
    reason: Optional[str] = None
    answered_seq: int = 0
    answered_at: Optional[datetime] = None
    resumed_seq: int = 0
    # 最後の row_entered のフェーズと番号、フェーズごとの最後の row_entered の番号（#4050）
    phase: Optional[str] = None
    entered_seq: int = 0
    entered: dict[str, int] = field(default_factory=dict)
    # 確定仕様化に入ったときの登録（書く確定仕様のパス。空は重なりを見ない登録 none）
    spec_paths: tuple[str, ...] = ()
    # 最後の row_held の番号・時刻・中身と、待ったフェーズの並び・確定仕様化の登録
    held_seq: int = 0
    held_at: Optional[datetime] = None
    held: Optional[dict[str, Any]] = None
    held_phase: tuple[str, ...] = ()
    held_paths: Optional[tuple[str, ...]] = None
    # row_started の gated（フェーズの待ちを持つバージョンで始めた行。無い実行中の行は更新の前に始めた行）
    gated: bool = False
    # 実装のフェーズの最後の row_entered の番号（実装の開始。0 は未記録）
    implementing_seq: int = 0
    # 最初の実装の待ちの（ref, base_sha）。変わったファイルの基準で、後の row_held で上書きしない
    hold_base: Optional[tuple[str, str]] = None
    # 実装の row_entered の drift（待った行だけ。読めなければ None）・review と、row_drift_reviewed の有無
    drift: Optional[tuple[str, ...]] = None
    review: bool = False
    drift_reviewed: bool = False
    recovery_seq: int = 0
    work: Optional[str] = None
    touches: Optional[tuple[str, ...]] = None
    # row_added と row_started の事象の番号、開始と終わりの時刻（#4295。重なりを比べる期間）
    added_seq: int = 0
    started_seq: int = 0
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    # `act` を持つ `row_resumed` の（手のキー, 受け取った承認のキー）の並び（#5151）
    resumed_acts: tuple[tuple[str, tuple[str, ...]], ...] = ()
    # 行全体の再開（`act` を持たない `row_resumed`）の最後の番号。`resumed_seq` は予約を指定した再開でも進むので、予約に覆われない
    # 回答の受領はこちらで比べる（#5151。予約の外の回答を、予約を指定した受領で受け取ったことにしない）
    resumed_whole_seq: int = 0
    # 載った回答（`row_answered`）のうち、まだ受け取っていない回答のリクエストのキー（キーの無い回答は None）を載った順に持つ。
    # 行全体の再開ですべて外れ、予約を指定した再開では `answered` のキーだけが外れる（#5151。予約の外の回答を受け取ったことにしない）
    unreceived: tuple[Optional[str], ...] = ()

    @property
    def implementing(self) -> bool:
        """実装の開始（`row_entered`（`implement`））を記録した行か。"""
        return self.implementing_seq > 0

    @property
    def design_phase(self) -> bool:
        """設計中の行か: 未着手か、`gated` を持ちまだ実装を始めていない実行中の行（I13 のグラフで起点の末尾から辺を引く行。決定 14）。"""
        return self.state == PENDING or (self.state == RUNNING and self.gated and not self.implementing)

    @property
    def awaiting_review(self) -> bool:
        """実装の開始を記録し、変わったファイルの確認（`--drift-reviewed`）を待つ行か。"""
        return self.implementing and self.review and not self.drift_reviewed

    @property
    def holding(self) -> bool:
        """待ちが解けていない行か。最後の row_held の後に、待ったフェーズのどれにも入っていない実行中の行（#4050）。"""
        if self.state != RUNNING or self.held_seq == 0:
            return False
        return all(p not in self.entered or self.entered[p] < self.held_seq for p in self.held_phase)

    def holding_for(self, phase: str) -> bool:
        """待ちが解けていない行で、最後の待ちが `phase` を含むか。"""
        return self.holding and phase in self.held_phase

    @property
    def live(self) -> bool:
        return self.state in (PENDING, RUNNING)

    @property
    def active(self) -> bool:
        """スプリントの ID が付いた実行中の行か（動いているスプリントとみなす行）。"""
        return self.state == RUNNING and bool(self.sprint_id)

    @property
    def awaiting_next(self) -> bool:
        """回答が載った後に conductor がまだ `ndf progress next` を打っていない実行中の行か。予約を指定した再開は、その `answered` に
        載せた回答だけを受け取った記録なので、ほかの回答が残れば真のまま（`unreceived`。#5151）。"""
        return self.state == RUNNING and bool(self.unreceived)

    def stalled(self, now: datetime, grace_seconds: float) -> bool:
        """回答の後の next 待ちのまま、回答が載ってから猶予の秒以上たったか（載った時刻が無ければ 0 秒とみなす）。"""
        if not self.awaiting_next:
            return False
        waited = (now - self.answered_at).total_seconds() if self.answered_at else 0.0
        return waited >= grace_seconds

    @property
    def args(self) -> list[Any]:
        """行の入力の args（無ければ空）。"""
        return list(self.input["args"]) if "args" in self.input else []

    def issues(self) -> set[int]:
        return set(self.input["issues"]) if self.input.get("kind") == "sprint" else set()


@dataclass(frozen=True)
class RowSeed:
    """作成するレーンの最初の行の種。`work` と `touches` は作業から作る行だけが持つ（#4550）。"""

    input: dict[str, Any]
    work: Optional[str] = None
    touches: Optional[tuple[str, ...]] = None


# `parts_digest` の桁数
DIGEST_LENGTH = 12


def parts_digest(*parts: str) -> str:
    """区切りが曖昧にならないよう、値の並びを JSON にしてから要約する。"""
    return hashlib.sha256(json.dumps(list(parts)).encode()).hexdigest()[:DIGEST_LENGTH]


def sprint_name(plan: str, lane: str, row: str) -> str:
    """行のスプリント名。読める部分（`<計画>-<レーン>-<行>`）に計画・レーン・行の要約を付け、区切りが曖昧な組でも重ならない。"""
    return f"{plan}-{lane}-{row}-{parts_digest(plan, lane, row)}"


class OwnSprint(NamedTuple):
    """行のスプリント（その行のために決まった名前と親で作ったスプリント）の判定の結果。

    `found` は 1 つに決まったときのステートマシン、`candidates` は同じ親と名前が 2 つ以上あるときの全部。"""

    name: str
    found: Optional[MachineRow]
    candidates: tuple[MachineRow, ...]


def row_mode(row: LaneRow) -> str:
    """行の入力の args の `--mode`（`--mode=` の形を含む）。無ければ `DEFAULT_MODE`。"""
    args = [str(a) for a in row.args]
    for at, arg in enumerate(args):
        if arg == "--mode" and at + 1 < len(args):
            return args[at + 1]
        if arg.startswith("--mode="):
            return arg.removeprefix("--mode=")
    return DEFAULT_MODE


# 起動できる行の種類（行の入力の `kind`）: スプリントの行と開発ループの行
SPRINT_KIND, LOOP_KIND = "sprint", "loop"


def foreign_repo(view: PlanView, lane: str) -> Optional[str]:
    """レーンが計画と別のリポジトリを定義していれば、その断りの文（保存先と作業場所を解決する経路がまだ無い）。同じなら None。

    定義の `repo` は認証情報を含む URL のことがあるので、文にはレーン名だけを載せる。"""
    if view.lane_repo(lane) == view.repo:
        return None
    return f"レーン {lane} は計画と別のリポジトリを定義しているが、保存先を解決できない"


def _without_issues(args: Sequence[str]) -> list[str]:
    """`--issues`（argparse が受ける省略形と `=` の形を含む）とその値を外す。行の Issue を後ろに付けるので、行の追加の引数の
    指定はいつも上書きされて使われない。"""
    out: list[str] = []
    dropping = False
    for arg in args:
        if arg.startswith("-"):
            name, joined, _ = arg.partition("=")
            found = len(name) > len("--") and "--issues".startswith(name)
            dropping = found and not joined
            if found:
                continue
        if not dropping:
            out.append(arg)
    return out


def _without_empty(args: Sequence[str]) -> list[str]:
    """1 つの値を取るオプションの空の値を `--x ''` から同じ意味の `--x=` にする。結果 JSON のコマンドは空の引数を持てない。"""
    out: list[str] = []
    for arg in args:
        if not arg and out and out[-1].startswith("--") and "=" not in out[-1]:
            out[-1] += "="
        else:
            out.append(arg)
    return out


def new_sprint_args(plan: str, lane: str, lane_table: str, row: LaneRow) -> Optional[list[str]]:
    """行のスプリントのステートマシンを作る `ndf progress new` の引数（`progress` から）。作れない種類の行なら None。

    `lane_table` は親にするレーンのステートマシンの ID。行を始めるコマンドの並び（`lane.launch`）と、行のスプリントが無いときの
    断り（`start_row`）が同じコマンドを示す。同じオプションは後ろの値が使われるので、行の追加の引数を前に置き、親を上書き
    させない。Issue の指定は追加の引数から外し、行の Issue だけを載せる。"""
    head = ["progress", "new", sprint_name(plan, lane, row.key)]
    kind = row.input.get("kind")
    if kind == LOOP_KIND:
        return [*head, "--loop", lane, "--parent", lane_table]
    if kind != SPRINT_KIND:
        return None
    args = _without_issues([str(a) for a in row.args])
    mode = [] if "--mode" in args else ["--mode", DEFAULT_MODE]
    return [*head, *_without_empty(args), *mode, "--issues", *(str(i) for i in row.input["issues"]), "--parent", lane_table]


Lanes = Mapping[str, list[LaneRow]]


@dataclass(frozen=True)
class HoldItem:
    """フェーズに入れなかった候補の 1 つ（書く前の待ち）。`waiting` は待つ先、`paths` は確定仕様化の登録。"""

    stage: str
    phase: str
    waiting: tuple[str, ...]
    paths: Optional[tuple[str, ...]] = None
    # 実装の待ちだけが持つ基のブランチ・読んだ追跡参照・そのコミット（排他の外で取得して読んだ値）
    base: Optional[str] = None
    ref: Optional[str] = None
    base_sha: Optional[str] = None


@dataclass(frozen=True)
class HoldResult:
    """フェーズの境の結果（どれか 1 つを持つ）。

    `enter` は入った（`row_entered` を書いたか、既に入っていた）、`held` は待つ先がある候補（書いていない）、
    `register` は確定仕様化に入る登録（書く確定仕様のパス）が無い（書いていない）、
    `record` は候補の全部が待つときの `row_held` の中身（`seq` を足す）、`ended` は終わった行の状態、
    `retry` は確かめ直すと待つ先が空いた候補の工程、`review` は変わったファイルの確認待ち（`drift` を持つ）、
    `failed` は基のブランチを取得できず待ちも開始も書かなかった理由である。`enter` の `drift` は待った行の変わったファイル
    （待たなかった行は None）。
    """

    enter: bool = False
    review: bool = False
    drift: Optional[list[str]] = None
    failed: Optional[str] = None
    held: Optional[HoldItem] = None
    register: bool = False
    record: Optional[dict[str, Any]] = None
    ended: Optional[str] = None
    retry: Optional[str] = None


@dataclass(frozen=True)
class BaseRef:
    """基のブランチの参照: リモート名・ブランチ・追跡参照（`<remote>/<branch>`）。`origin` を決め打ちしない。"""

    remote: str
    branch: str
    ref: str
