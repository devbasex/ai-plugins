"""承認の証跡の後に、リリースの PR をブランチ戦略の設定の主体と方式で入れる（GitHub Actions の workflow が打つ）。

設定は `.ndf/project.json` の `branch_strategy`（`core.branch_strategy` が読む）の 1 か所で、手順は 10 系の
`release_lib/land.py` の `land_approved` と同じ（#3672 の I5・I7・I10・I12）。

1. マージ済みの PR は、本番ブランチ宛てなら記録を補い（人のマージの記録・迂回の記録）、ベースブランチへ戻す PR へ再開する
2. `merge.actor: human` なら NDF はマージしない（人のマージを待つ）
3. 本番ブランチ宛ての PR は、書く token の書き手が記録の読み手に信用されることを確かめる（#3487）
4. 本番ブランチの ruleset とセクションの値を比べ（`ruleset_mismatch`）、食い違えば止まる。読めなければ比べずに止まる
5. マージの方式ごとの確かめ（`check_production_pr`）: `strict` は head が本番の HEAD を含むか、`merge-queue` は版上げの PR の
   版数が衝突しないか（切った時点の版数と本番の版数が同じで、キューに別の版上げの PR が無いか）
6. 証跡を読み直し、今の head が承認されていることを確かめる（承認の後に head が動けば止まる。#3661）。必須のチェックが
   通るまで待ち（落ちたら打ち直さずに止まる。#1983）、待ちの後にもう一度証跡を読み直す
7. 方式で入れる: `direct` は承認済みのコミットを添えてマージ（`merge.admin` で本番ブランチが承認を求めれば管理者の迂回）、
   `strict` は ruleset があれば同じマージ（ruleset が最新でない head を断る）、無ければ確かめた HEAD からの早送り、
   `merge-queue` は承認済みのコミットを添えて版上げの PR をキューの先頭へ入れ、マージされるまで待つ
8. 本番ブランチへ入れた後、同期の PR が要るリリース方式（`route_decide.route_of` の `sync`）なら、本番ブランチから
   ベースブランチ宛ての PR を作り（開いたものがあれば使い直す）、必須のチェックの後に merge commit でマージする

CD の workflow が打つ `release-steps merge` は、判定で読んだマージ先の設定（`approval_state` の `Gauged`）で `Lander` を作る
（`config_oid` を持つ）。証跡の読み直しのたびにマージ先の設定を読み直し、提示か SSOT が固定した 4 行と照らす（#4795 の I2）。マージ先の
設定が判定の後に変わった・提示の後にマージ先を本番以外へ変えた PR は、マージせずに承認待ちで止まる。戻す PR は、ベースブランチの
merge queue があればその方式でキューへの追加だけを送り、無ければ merge commit でマージする。`--approval`（承認の SSOT のコメントの ID）を
受けた実行は、その承認だけで進み、本番の PR を確かめた直後にリリース記録を書き、戻す PR も終えたら後処理の完了の記録を 1 件書く。

`approval.via: review` の設定では、承認は GitHub のレビュー（ruleset の承認の規則）が持ち、NDF は証跡の代わりに write 以上の人の
最新の承認のレビューのコミットを今の head と比べる（書き手は `github`。`trail.trail_writer`）。迂回でマージするときの証跡の検証は、担い手が MVV 判定の証跡を数えない（#3506 の I9）。
どちらの方式でも、本文の変更点のブロックが版上げのコミットの値と違えば承認と数えない（`trail.notes_gap`。#4882 の不変条件 I3）。
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import NamedTuple, Optional
from urllib.parse import quote

from ndf.adapters import ci, github_merge, merge_queue
from ndf.adapters.github import MERGE_COMMIT, MERGE_QUEUE_PENDING, GitHub, GitHubError, MergeOutcome, Pull, text_of
from ndf.adapters.github_rules import BYPASS_ORDER, REQUIRED_RULE, RuleFacts
from ndf.adapters.publish import Publisher
from ndf.core import branch_strategy, json_pointer, merge_method, release_config
from ndf.core.branch_strategy import TRAILER_HEAD, TRAILER_PR, TRAILER_TIP, Strategy
from ndf.core.production_merge import PROJECT_FILE
from ndf.domains.release import approval_decide, done_read, included_decide, names_decide, plugins, record, route_decide, trail
from ndf.domains.release import required_checks
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.land_outcome import How as How
from ndf.domains.release.land_outcome import Landed as Landed
from ndf.domains.release.land_outcome import KEPT_BY_CURRENT as KEPT_BY_CURRENT
from ndf.domains.release.land_outcome import REAPPROVE, Leave, leave_queue, queue_landed, stalled, sync_stop
from ndf.domains.release.plugins import CLAUDE_MANIFEST, MARKETPLACE, PLUGINS_DIR

# 戻す PR のマージの方式。本番ブランチとベースブランチの祖先の関係を保つため merge commit に限る
# （squash・rebase では次のリリースの範囲に出した変更が再び入る）。許されていなければ GitHub へ送らずに止まる。
# 本番の PR は設定の `merge.commit` で入れる
SYNC_METHOD = MERGE_COMMIT
# GitHub が PR の作成を断る状態と、そのうち差分が無いことを表す文言（ベースブランチへ戻す差分が無い）
UNPROCESSABLE = HTTPStatus.UNPROCESSABLE_ENTITY
NOTHING_TO_SYNC_TEXT = "No commits between"
# 従来の保護（branch protection）が無いときの状態
NOT_FOUND = HTTPStatus.NOT_FOUND
# 迂回して本番の PR を越えられる迂回の可否（ruleset の `current_user_can_bypass`。強さの並びの `pull_requests_only` 以上）
BYPASS_OK = BYPASS_ORDER[BYPASS_ORDER.index("pull_requests_only") :]
# 人のマージを待つときの停止理由の種類（NDF はマージしない。正常な否定の結果）
HUMAN_KIND = "not_applicable"
# マージキューへ入れた PR がマージされたかを読み直す間隔（秒）
QUEUE_POLL_SECONDS = 30.0
# merge queue を読むページの上限（オーナーは merge_queue。本番の PR の確かめが読み切れる範囲として land の名前でも引ける）
QUEUE_PAGES = merge_queue.QUEUE_PAGES


class Required(NamedTuple):
    """マージ先の必須のチェック。`names` は名前（重複なく整列）、`apps` は発行元のアプリ（ruleset の `integration_id`・
    従来の保護の `app_id`）を指定された名前ごとのアプリの ID（#3506）。"""

    names: list[str]
    apps: dict[str, frozenset[int]]


def ruleset_mismatch(strategy: Strategy, facts: RuleFacts) -> list[dict]:
    """セクションの値と本番ブランチの ruleset の食い違いを I10 の比べ方で並べる（10 系と同じ）。空なら一致。

    ruleset が無いときは `merge-queue` の設定だけを食い違いにする。`merge.admin: true` では承認の数を比べず、
    迂回の可否が `always`・`pull_requests_only` 以外なら食い違い。"""
    sec = strategy.section
    method = sec["merge"]["method"]
    out: list[dict] = []
    if not facts.present:
        if method == merge_method.QUEUE:
            out.append({"key": "merge.method", "declared": method, "ruleset": "ruleset が無い（merge queue が無い）"})
        return out
    if (method == merge_method.QUEUE) != facts.queue:
        out.append({"key": "merge.method", "declared": method, "ruleset": "merge queue あり" if facts.queue else "merge queue なし"})
    queue_commit = facts.queue_merge_method.lower() if facts.queue_merge_method else None
    if method == merge_method.QUEUE and facts.queue and queue_commit is not None and queue_commit != sec["merge"]["commit"]:
        # キューは自分の merge_method でマージする。設定の履歴の作り方（merge.commit）と違えば投入前に止める
        out.append({"key": "merge.commit", "declared": sec["merge"]["commit"], "ruleset": f"merge queue のマージ方式 {queue_commit}"})
    if method == "strict" and not facts.up_to_date:
        out.append({"key": "merge.method", "declared": method, "ruleset": "最新のマージを求めない"})
    return out + _approval_mismatch(strategy, facts)


def _approval_mismatch(strategy: Strategy, facts: RuleFacts) -> list[dict]:
    """管理者の迂回と承認の数の食い違い。`merge.admin: true` なら迂回の可否だけを比べ、承認の数は比べない。"""
    sec = strategy.section
    via, admin = sec["approval"]["via"], sec["merge"]["admin"]
    if admin:
        return [] if facts.bypass in BYPASS_OK else [{"key": "merge.admin", "declared": True, "ruleset": f"迂回の可否 {facts.bypass}"}]
    if via == "gate" and facts.approvals > 0:
        return [{"key": "approval.via", "declared": via, "ruleset": f"承認の数 {facts.approvals}"}]
    if via == "review" and facts.approvals < 1:
        return [{"key": "approval.via", "declared": via, "ruleset": "承認の数 0"}]
    return []


def bump_of(cut: Optional[str], head: Optional[str], prod: Optional[str], *, optional: bool) -> Optional[bool]:
    """版上げの PR か。切った時点 `cut` と `head` の版数が違えば真・同じなら偽。

    `optional` は版数が任意の保存先か（`version_store.kind` が `plugin` か `none`。プラグインの定義の `version` は任意で、`none` は版数を持たない）。任意の保存先で
    切った時点・head・本番 `prod` のどれにも版数が無ければ偽（バージョンを上げようがない）。明示の保存先（`json` の path・pointer）で
    読めないのは設定の誤りで、片側を読めないときと同じく None（版上げとして衝突を確かめ、版数を読めずに止まる）。"""
    if cut and head:
        return cut != head
    if optional and cut is None and head is None and prod is None:
        return False
    return None


def may_bump(row: dict) -> bool:
    """版上げの PR でありうるか。`bump` が None（版数を比べられない）は版上げとみなす（衝突の検査から外さない）。"""
    return "bump" in row and row["bump"] is not False


def check_production_pr(strategy: Strategy, pr: dict, prod: dict, queue: list[dict]) -> Optional[str]:
    """本番の PR がマージの方式ごとの確かめを通るか（10 系と同じ）。通れば None、落ちれば理由の文。

    `pr` は `number`・`bump`（版上げの PR か。比べられなければ None）・`cut_version`（切った時点の本番の版数）・
    `contains_tip`（head が本番の HEAD を含むか）、`prod` は `tip`・`version`、`queue` はキューの PR（各 `number`・`bump`）と、
    承認したがまだキューへ入れていない版上げの PR（`approved_release` が真の行）。"""
    method = strategy.merge_method
    if method == "direct":
        return None
    if method == "strict":
        if not pr.get("contains_tip"):
            return f"head が本番ブランチの HEAD {str(prod['tip'])[:12]} を含まない。本番の PR を作り直し、{REAPPROVE}"
        return None
    if method == merge_method.QUEUE:
        held = _held_release(pr, queue)
        if held is not None:
            return held
    return _bump_conflict(pr, prod, queue)


def _held_release(pr: dict, queue: list[dict]) -> Optional[str]:
    """merge-queue で、承認したがまだキューへ入れていない版上げの PR があれば、スプリントの PR を止める理由の文。"""
    held = [q for q in queue if q.get("approved_release") and q.get("number") != pr.get("number")]
    if pr.get("bump") is not True and held:
        return f"版上げの PR #{held[0]['number']} を承認してからキューへ入れるまで、スプリントの PR はキューへ入れない。入った後に打ち直してください"
    return None


def _bump_conflict(pr: dict, prod: dict, queue: list[dict]) -> Optional[str]:
    """版上げの PR の版数の衝突（読めない・切った時点と違う・キューに別の版上げ）。無ければ None。"""
    if not may_bump(pr):
        return None
    if pr.get("cut_version") is None or prod.get("version") is None:
        return (
            f"版数を読めない（版上げの PR を切った時点 {pr.get('cut_version')}・本番ブランチ {prod.get('version')}）。版数の衝突を確かめられないため"
            f"キューへ入れない。設定の版数の保存先（release.version_store）とそのファイルを直してから打ち直してください"
        )
    if pr.get("cut_version") != prod.get("version"):
        return (
            f"本番ブランチの版数 {prod.get('version')} が、版上げの PR を切った時点の {pr.get('cut_version')} と違う。作り直し、{REAPPROVE}"
        )
    others = [q for q in queue if may_bump(q) and not q.get("approved_release") and q.get("number") != pr.get("number")]
    if others:
        return f"キューに別の版上げの PR（#{others[0]['number']}）がある。作り直し、{REAPPROVE}"
    return None


def manifest_paths(strategy: Strategy, show: Callable[[str], Optional[str]]) -> list[str]:
    """版数の保存先が `plugin` のとき、版数を持つプラグインの定義の候補。

    保存先は `plugins.load` と同じく、`show` で読んだマーケットプレイスの登録の `source` から求める（`./tools/kit` などの
    配置も読む）。登録を読めない・名前の行が無いときは、10 系の `land_read.manifest_paths` と同じ `plugins/<名前>` と根の候補。"""
    name = strategy.release_plugin
    manifest = CLAUDE_MANIFEST.as_posix()
    if not name:
        return [manifest]
    text = show(MARKETPLACE.as_posix())
    try:
        data = json.loads(text) if text is not None else None
        found = plugins.by_name(plugins.entries(data)) if isinstance(data, dict) else {}
    except (ValueError, plugins.PluginsError):
        found = {}
    if name in found:
        # 根に置いたプラグイン（source が `./`）は dir が空で、定義は根の `manifest` そのもの
        return ["/".join(filter(None, [found[name].dir, manifest]))]
    return [f"{PLUGINS_DIR}/{name}/{manifest}", manifest]


# JSON の位置で版数を持つ保存先の種類（ほかの種類は版数の衝突を確かめない）
JSON_STORES = (store_mod.PluginStore.kind, store_mod.JsonStore.kind)


def version_rows(strategy: Strategy, show: Callable[[str], Optional[str]]) -> list[tuple[str, str]]:
    """版数を引く候補（ファイルのパスと JSON Pointer）。JSON の位置を持たない保存先（`pubspec`・`tag`・`none`）なら空
    （#3615 の決定 11。保存先のアダプターへ移すのは #3572）。`plugin` の保存先の解決は `show` でマーケットプレイスの登録を読むため、
    `land` 1 回につき本番の HEAD で 1 度だけ求めて使い回す。"""
    store = strategy.version_store
    if store["kind"] not in JSON_STORES:
        return []
    if store["kind"] == "plugin":
        return [(p, "/version") for p in manifest_paths(strategy, show)]
    return [(store["path"], store["pointer"])]


def read_version(rows: list[tuple[str, str]], show: Callable[[str], Optional[str]]) -> Optional[str]:
    """候補 `rows`（`version_rows`）のうち `show` で読める最初のファイルの版数（10 系の `land_read.store_version` と同じ）。
    候補が無い（保存先が `none`）・読めないときは None。"""
    for path, pointer in rows:
        text = show(path)
        if text is None:
            continue
        try:
            doc = json.loads(text)
        except ValueError:  # noqa: NDF401 ファイル: JSON として読めない版数のファイルは版数を比べられない（None。版上げとして確かめる）
            return None
        _, value = json_pointer.resolve(doc, pointer)
        return value if isinstance(value, str) and value else None
    return None


def fast_forward_message(pull: Pull, tip: str) -> str:
    """早送りで作るマージのコミットのメッセージ（題と trailer。`release-steps merge` と `ndf ci merge` が同じ形で書く）。"""
    subject = included_decide.LAND_SUBJECT.format(number=pull.number, branch=pull.head_ref)
    return f"{subject}\n\n{trailers(pull.number, pull.head_sha, tip)}\n"


def trailers(pr: int, head: str, tip: str) -> str:
    """早送りのマージのコミットの trailer（PR・承認済みのコミット・確かめた本番の HEAD）。"""
    return f"{TRAILER_PR}: {pr}\n{TRAILER_HEAD}: {head}\n{TRAILER_TIP}: {tip}"


class ProductionSnapshot(NamedTuple):
    """本番ブランチの HEAD `tip`・その時点の版数・同じ HEAD で求めた版数の候補 `rows`（空なら版数のファイルを読まない）。"""

    tip: str
    version: Optional[str]
    rows: list[tuple[str, str]]

    def facts(self) -> dict:
        """`check_production_pr` の `prod` の形（本番の HEAD と版数）。"""
        return {"tip": self.tip, "version": self.version}


class Gate(NamedTuple):
    """本番の PR の確かめの結果。`stop` が None なら進める。`bypass` は管理者の迂回で入れるか、`pr` は読んだ PR の事実。"""

    stop: Optional[Landed]
    bypass: bool = False
    rules: Optional[RuleFacts] = None
    pr: Optional[dict] = None


def _bypasses(landing: route_decide.Landing, approvals: int) -> bool:
    """管理者の迂回で入れるか（迂回の設定で、本番ブランチが承認を求める）。迂回なら利用者の証跡だけを数える（#3506 の I9）。"""
    return landing.admin and approvals >= 1


class Gauged(NamedTuple):
    """CD の判定の結果（`read`）と、判定に使ったマージ先の設定（`strategy`）と設定の照会の応答（`pair`）。"""

    read: trail.Read
    strategy: Strategy
    pair: release_config.ConfigPair


def config_of(hub: GitHub, pull: Pull) -> tuple[release_config.ConfigPair, Strategy]:
    """PR のマージ先の設定（照会 1 回）と、その本文の `branch_strategy`（手元の設定を読まない）。読めなければ `StrategyError`。"""
    pair, project = read_release_settings(hub, pull)
    return pair, branch_strategy.of_project(project)


def read_release_settings(hub: GitHub, pull: Pull) -> tuple[release_config.ConfigPair, dict]:
    """PR のマージ先の設定（照会 1 回）と、その本文を 1 回だけ解析した JSON（`config_of` と、ほかのキーも読む呼び手が共有する）。"""
    pair = release_config.read_pair_of(hub, pull)
    try:
        project = json.loads(pair.base.text) if pair.base.text is not None else None
    except ValueError as exc:
        raise branch_strategy.StrategyError(f"マージ先 {pull.base_ref} の設定を JSON として読めない: {exc}") from None
    if not isinstance(project, dict):
        raise branch_strategy.StrategyError(f"マージ先 {pull.base_ref} に設定（{PROJECT_FILE}）が無い")
    return pair, project


def gauge(
    hub: GitHub,
    pull: Pull,
    config: tuple[release_config.ConfigPair, Strategy],
    approval: Optional[int] = None,
    human_only: Optional[bool] = None,
    notes_checked: bool = True,
) -> Gauged:
    """読んだ設定 `config` で CD の判定をする（何も書かない）。`human_only` を省けば、迂回の設定だけ ruleset を読んで決める
    （読めなければ利用者の証跡だけを数える厳しい側）。`approval` を受けたら、数えた SSOT がその ID のときだけ承認とする。
    `notes_checked` が偽なら本文の変更点のブロックの不一致を見ない（`approval_state`）。"""
    pair, strategy = config
    if strategy.approval_via == "review":
        return Gauged(_review_state(hub, pull.number, notes_checked), strategy, pair)
    if human_only is None:
        landing = route_decide.landing_of(strategy)
        rules = hub.rule_facts(strategy.production) if landing.admin else None
        human_only = landing.admin and (rules is None or _bypasses(landing, rules.approvals))
    got = trail.cd_judged(hub, pull, trail.now_of(hub, pull, pair, strategy), human_only, notes_checked=notes_checked)
    return Gauged(got._replace(judgment=approval_decide.pin_approval(got.judgment, approval)), strategy, pair)


def approval_state(
    hub: GitHub, number: int, approval: Optional[int] = None, human_only: Optional[bool] = None, notes_checked: bool = True
) -> Gauged:
    """`merge` と同じ承認の条件で、マージ先の設定を読んで判定する（何も書かない。承認を得たリリースの再開の判断にも使う）。
    `approval.via: review` では証跡でなく GitHub のレビューの承認（`trail.review_commit`）を読む。
    `notes_checked` が偽なら本文の変更点のブロックの不一致を見ず、承認が今の HEAD を指すかだけを返す（組み直しの知らせの要否。
    マージの判断には使わない）。"""
    pull = hub.pull(number)
    return gauge(hub, pull, config_of(hub, pull), approval, human_only, notes_checked)


def _review_state(hub: GitHub, number: int, notes_checked: bool = True) -> trail.Read:
    """`approval.via: review` の判定。承認のレビューのコミットが今の HEAD と同じなら承認。"""
    pull = hub.pull(number)
    gap = trail.notes_gap(hub, pull) if notes_checked else []
    if gap:
        return trail.Read(pull, approval_decide.notes_stale(gap, pull.head_sha))
    commit, head = trail.review_commit(hub, number), pull.head_sha
    if commit == head.lower():
        judgment = approval_decide.Judgment(approval_decide.APPROVED, f"GitHub のレビューが {head[:12]} を承認した")
    elif commit is not None:
        judgment = approval_decide.Judgment(approval_decide.STALE, f"承認のレビューは {commit[:12]} へのもので、今の HEAD は {head[:12]}")
    else:
        judgment = approval_decide.Judgment(approval_decide.MISSING, f"{head[:12]} を承認した GitHub のレビューが無い")
    return trail.Read(pull, judgment)


def _trail_refusal(got: trail.Read, pull: Pull) -> Landed | None:
    """設定を固定しない従来の判定: 読み直した証跡の判定 `got` で、HEAD が動いたか承認されていなければ止まった結果。"""
    if got.pull.head_sha != pull.head_sha:
        return Landed(
            False, "refused", f"#{pull.number} の HEAD が {pull.head_sha[:12]} から {got.pull.head_sha[:12]} へ動いた。{REAPPROVE}"
        )
    if not got.judgment.approved:
        return Landed(False, "refused", f"#{pull.number} は承認されていない: {got.judgment.detail}。{REAPPROVE}")
    return None


@dataclass(frozen=True)
class Lander:
    """1 つのリポジトリのリリースの PR を、ブランチ戦略の設定 `strategy` の主体と方式で入れる。
    `wait` は必須のチェックの待ちを組む関数（テストが差し替える）。"""

    hub: GitHub
    strategy: Strategy
    budget: float
    wait: Callable[[Callable[[], ci.Reading], float], ci.WatchResult] | None = None
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    # 判定で読んだマージ先の設定の blob の oid（CD の判定。None なら固定した値を照らさない従来の判定）
    config_oid: Optional[str] = None
    # `--approval`（承認の SSOT のコメントの ID）・`done_comment` を書く `GITHUB_OUTPUT`・記録を書く実行の (ID, URL)
    approval: Optional[int] = None
    output: Optional[Path] = None
    run: Optional[tuple[int, str]] = None
    # リリース記録を書く関数（テストが差し替える。書けなければ理由の文）
    record: Optional[Callable[[Pull, Optional[str]], Optional[str]]] = None
    # 判定で読んだリポジトリの既定のブランチ（`--approval` の最初の確かめが、完了の記録を書いた実行の ref と照らす）
    default_branch: str = ""
    # マージ先のブランチ → チェックの一覧が空のまま待つ上限の秒（そのブランチの設定から解く。None なら見張らない。#5230）
    no_checks: Optional[Callable[[str], float]] = None
    # キューの待ちのループの今の 1 回で、この実行の承認に絞らずに読んだ今の承認（読んでいなければ None。`_current_approval_holds` が使う）
    _queue_seen: dict[str, Optional[bool]] = field(default_factory=dict, compare=False, repr=False)

    @property
    def base(self) -> str:
        return self.strategy.base

    @property
    def production(self) -> str:
        return self.strategy.production

    @property
    def landing(self) -> route_decide.Landing:
        return route_decide.landing_of(self.strategy)

    def _by_review(self) -> bool:
        """承認を GitHub のレビューで受ける設定か（NDF は証跡を読まない。書き手 `github`）。"""
        return self.strategy.approval_via == "review"

    def required(self, branch: str) -> Required:
        """マージ先のブランチの規則（ruleset。全ページ）と従来の保護の必須のチェック（承認の commit status を除く）。"""
        pairs: list[tuple[str, int | None]] = [
            (text_of(check["context"]), required_checks.app_of_id(check.get("integration_id")))
            for rule in self.hub.branch_rules(branch)
            if rule.get("type") == REQUIRED_RULE
            for check in rule["parameters"][REQUIRED_RULE]
        ]
        try:
            got = self.hub.rest("GET", f"/repos/{self.hub.repo}/branches/{branch}")
        except GitHubError as exc:
            if exc.status != NOT_FOUND:
                raise
            got = {}
        pairs += required_checks.protection_checks(got if isinstance(got, dict) else {})
        pairs = [(n, app) for n, app in pairs if n != approval_decide.STATUS_CONTEXT]
        apps: dict[str, set[int]] = {}
        for name, app in pairs:
            if app is not None:
                apps.setdefault(name, set()).add(app)
        return Required(sorted({n for n, _ in pairs}), {k: frozenset(v) for k, v in apps.items()})

    def _runs(self, sha: str, apps: dict[str, frozenset[int]], bots: dict[str, int | None]) -> list[dict]:
        """コミットの check run と commit status（check run の形にしたもの）の一覧。

        発行元を指定された必須のチェックがあれば、commit status を全件（書き手つき）で読み、それに当たる status には
        書き手の bot のアプリを付ける（指定のアプリが付けた status を満たしたと数える。#3506）。`bots` は bot ごとのアプリのバックアップ。"""
        if not apps:
            combined = self.hub.rest("GET", f"/repos/{self.hub.repo}/commits/{sha}/status", params={"per_page": 100})
            statuses = required_checks.array_of(combined, "statuses") if isinstance(combined, dict) else []
            return self.hub.check_runs(sha) + [required_checks.status_run(s) for s in statuses if isinstance(s, dict)]
        return self.hub.check_runs(sha) + [required_checks.status_run(s, self._status_app(s, apps, bots)) for s in self.hub.statuses(sha)]

    def _status_app(self, status: dict, apps: dict[str, frozenset[int]], bots: dict[str, int | None]) -> int | None:
        """発行元を指定された必須のチェックに当たる commit status の書き手のアプリ（当たらない・bot でなければ None）。"""
        if not required_checks.restricted(text_of(status.get("context")), apps):
            return None
        creator = status.get("creator")
        login = text_of(creator.get("login")) if isinstance(creator, dict) else ""
        if login not in bots:
            bots[login] = self.hub.bot_app(login)
        return bots[login]

    def _watch(self, pull: Pull, deadline: float, sync: bool = False) -> str | Landed | None:
        """必須のチェック（check run と commit status）を時刻 `deadline` まで待ち、停止理由の種類（通れば None）。チェックの一覧が
        空の間に読み直した PR が動いていれば、その止まった結果（`land_outcome.stalled`）。"""
        required = self.required(pull.base_ref)
        bots: dict[str, int | None] = {}

        def reader() -> ci.Reading:
            return ci.read(required_checks.from_sources(self._runs(pull.head_sha, required.apps, bots), required.apps), required.names, [])

        left = max(0.0, deadline - self.clock())
        if self.wait is not None:
            return self.wait(reader, left).cause([])
        watch = ci.Watch(reader, left, clock=self.clock, sleep=self.sleep)
        stall: Optional[ci.NoChecks] = None
        if self.no_checks is not None:
            # チェックが 1 つも登録されない PR を予算の終わりまで待たない（`ndf ci watch` と同じ見張り。上限は PR のマージ先の設定。#5230）
            limit_of = self.no_checks
            stall = ci.NoChecks(self.hub, pull, 0.0, watch.clock, limit_of=lambda: limit_of(pull.base_ref))
            ci.stop_when_unlisted(watch, stall)
        watched = watch.run()
        if stall is not None and stall.kind is not None:
            return stalled(pull, stall, self.base if sync else None, self.production)
        return watched.cause([])

    def _refusal(self, pull: Pull, human_only: bool = False) -> Landed | None:
        """本番ブランチ宛ての PR の証跡を読み直し、`pull` の HEAD が承認されていなければ止まった結果（承認されていれば None）。
        `human_only` なら担い手が MVV 判定の証跡を数えない（迂回の前提。#3506 の I9）。承認の後に HEAD が動けば、証跡は
        古い HEAD へのものになり止まる（#3661）。`approval.via: review` では証跡の代わりに GitHub のレビューの承認を読む
        （迂回・ruleset の無い早送りでも、今の head を承認したレビューの無い PR を入れない）。"""
        if pull.base_ref != self.production:
            return None
        if self._by_review():
            return self._review_refusal(pull, self.hub.pull(pull.number))
        if self.config_oid is not None:
            return self._gauged_refusal(pull, human_only)
        return _trail_refusal(trail.check(self.hub, pull.number, human_only), pull)

    def _gauged_refusal(self, pull: Pull, human_only: bool) -> Landed | None:
        """CD の判定: マージ先の設定を読み直して判定し、判定を commit status へ付ける。HEAD が動いた・設定が `Lander` を作った
        ときの設定と違う・承認されていなければ止まった結果（承認されていれば None）。

        commit status には `--approval` で絞る前の判定を付ける。同じ HEAD で後から別の承認が記録されたとき、古い承認で
        起動した実行が、PR の今の承認の状態を pending へ戻さないため。止まるかどうかは指定の承認に絞った判定で決める。"""
        got = approval_state(self.hub, pull.number, None, human_only)
        trail.post_status(self.hub, got.read.pull.head_sha, got.read.judgment)
        judgment = approval_decide.pin_approval(got.read.judgment, self.approval)
        now = got.read.pull
        if now.head_sha != pull.head_sha or now.base_ref != pull.base_ref:
            return Landed(
                False, "refused", f"#{pull.number} の HEAD かマージ先が判定の間に動いた（{now.base_ref}・{now.head_sha[:12]}）。{REAPPROVE}"
            )
        if got.pair.base.oid != self.config_oid:
            detail = f"#{pull.number} のマージ先 {pull.base_ref} の設定が判定の後に変わった。資料を作り直して{REAPPROVE}"
            return Landed(False, "refused", detail, stale=judgment.stale or approval_decide.STALE_USER)
        if not judgment.approved:
            return Landed(False, "refused", f"#{pull.number} は承認されていない: {judgment.detail}。{REAPPROVE}", stale=judgment.stale)
        return None

    def _moved_away(self, pull: Pull) -> Landed | None:
        """CD の判定で、本番ブランチ宛てでない PR に提示か回答があれば止まった結果（提示の後にマージ先を本番以外へ変えた PR を、
        照らし合わせを通さない非本番の経路でマージしない）。無ければ None。"""
        got = approval_state(self.hub, pull.number, self.approval).read
        if not got.presented and got.judgment.state == approval_decide.MISSING:
            return None
        return Landed(
            False, "refused", f"#{pull.number} は承認の提示か回答があるが、今は本番ブランチ {self.production} 宛てでない（{pull.base_ref}）。{REAPPROVE}",
            stale=got.judgment.stale,
        )  # fmt: skip

    def _review_refusal(self, pull: Pull, now: Pull) -> Landed | None:
        """`approval.via: review`: 読み直した PR `now` の HEAD が `pull` から動いたか、write 以上の人の最新の承認のレビューが
        今の HEAD へのものでなければ止まった結果（承認されていれば None。10 系の `approval_of` と同じ読み方）。"""
        if now.head_sha != pull.head_sha:
            return Landed(
                False, "refused", f"#{pull.number} の HEAD が {pull.head_sha[:12]} から {now.head_sha[:12]} へ動いた。{REAPPROVE}"
            )
        gap = trail.notes_gap(self.hub, now)
        if gap:
            return Landed(
                False, "refused", f"#{pull.number} は承認されていない: {approval_decide.notes_stale(gap, now.head_sha).detail}。{REAPPROVE}"
            )
        if trail.review_commit(self.hub, pull.number) != pull.head_sha.lower():
            return Landed(
                False,
                "refused",
                f"#{pull.number} の HEAD {pull.head_sha[:12]} を承認した GitHub のレビューが無い（approval.via: review）。{REAPPROVE}",
            )
        return None

    def _approved_at(self, number: int, head: str) -> bool:
        """PR `number` の今の HEAD `head` が、設定の承認の受け方（`approval.via`）で承認されているか。"""
        if self._by_review():
            now = self.hub.pull(number)
            return now.head_sha == head and not trail.notes_gap(self.hub, now) and trail.review_commit(self.hub, number) == head.lower()
        got = trail.read(self.hub, number)
        return got.pull.head_sha == head and got.judgment.approved

    def _blocker(self, pull: Pull, deadline: float, bypass: bool = False, sync: bool = False) -> Landed | None:
        """マージの前の停止条件を順に確かめ、止まった結果（進めてよければ None）。

        証跡の読み直し → 必須のチェックの待ち（時刻 `deadline` まで）→ 待ちの後の証跡の読み直し（本番ブランチ宛てでなければ
        読み直しは素通り）。"""
        refused = self._refusal(pull, bypass)
        if refused is not None:
            return refused
        kind = self._watch(pull, deadline, sync)
        if isinstance(kind, Landed):
            return kind
        if kind is not None:
            return Landed(False, kind, f"#{pull.number} の必須のチェックが通らない（{kind}。打ち直さずに人へ戻す）")
        return self._refusal(pull, bypass)

    def _file_at(self, ref: str, path: str) -> Optional[str]:
        """`ref` の時点のファイルの中身（無ければ None）。"""
        try:
            got = self.hub.rest("GET", f"/repos/{self.hub.repo}/contents/{quote(path)}", params={"ref": ref})
        except GitHubError as exc:
            if exc.status == NOT_FOUND:
                return None
            raise
        if not isinstance(got, dict) or got.get("encoding") != "base64":
            return None
        return base64.b64decode(text_of(got["content"])).decode("utf-8", errors="replace")

    def _version_rows(self, ref: str) -> list[tuple[str, str]]:
        """`ref` の時点の登録から求めた版数の候補（`version_rows`）。"""
        return version_rows(self.strategy, lambda path: self._file_at(ref, path))

    def _version_at(self, ref: str, rows: list[tuple[str, str]]) -> Optional[str]:
        return read_version(rows, lambda path: self._file_at(ref, path))

    def _production_facts(self, versioned: bool) -> ProductionSnapshot:
        """本番ブランチの HEAD と、その時点の版数（`check_production_pr` の `prod`）と、HEAD で求めた版数の候補。
        `versioned` が偽（版数を比べない方式・設定）なら、版数の保存先も版数のファイルも読まない（候補は空）。"""
        got = self.hub.rest("GET", f"/repos/{self.hub.repo}/branches/{quote(self.production, safe='')}")
        tip = text_of(got["commit"]["sha"]) if isinstance(got, dict) else ""
        rows = self._version_rows(tip) if tip and versioned else []
        return ProductionSnapshot(tip, self._version_at(tip, rows) if tip else None, rows)

    def _bump_facts(self, number: int, head: str, prod: ProductionSnapshot) -> dict:
        """PR の head と本番の HEAD `prod.tip` の比べ（10 系の `GhPort._bump_facts` と同じ値）。

        `bump` は版上げの PR か（`bump_of`）、`cut_version` は切った時点（head と本番の分岐点）の版数、`contains_tip` は
        head が本番の HEAD を含むか。`prod` は `_production_facts` の本番の HEAD・版数と、同じ HEAD で求めた版数の候補
        （空なら版数のファイルを読まない）。"""
        tip, rows = prod.tip, prod.rows
        got = self.hub.rest("GET", f"/repos/{self.hub.repo}/compare/{tip}...{head}")
        cmp = got if isinstance(got, dict) else {}
        fork = cmp.get("merge_base_commit")
        fork_sha = text_of(fork.get("sha")) if isinstance(fork, dict) else ""
        cut = self._version_at(fork_sha, rows) if fork_sha else None
        optional = self.strategy.version_store["kind"] != "json"
        bump = bump_of(cut, self._version_at(head, rows), prod.version, optional=optional)
        return {"number": number, "bump": bump, "cut_version": cut, "contains_tip": cmp.get("behind_by") == 0, "tip": tip}

    def _queue_rows(self, number: int, prod: ProductionSnapshot) -> list[dict]:
        """本番ブランチの merge queue の PR（自分を除く）と、版上げの PR か。全ページを読む（後ろの版上げを衝突の検査から外さない）。

        キューの外の、本番ブランチ宛てで開いており今の head が承認された版上げの PR（版上げでないと分かるものを除く）は
        `approved_release` の行で足す（10 系の `GhPort.queue` と同じ。`check_production_pr` の保留の検査。決定 18）。"""
        heads = merge_queue.heads(self.hub, self.production)
        out = [self._bump_facts(n, h, prod) for n, h in heads if n != number]
        queued = {n for n, _ in heads}
        for n, head in self.hub.open_heads(self.production):
            if n == number or n in queued or self._bump_facts(n, head, prod)["bump"] is False:
                continue
            if self._approved_at(n, head):
                out.append({"number": n, "bump": True, "approved_release": True})
        return out

    def _gate(self, pull: Pull) -> Gate:
        """本番の PR を入れる前の確かめ（ruleset とセクションの一致・マージの方式ごとの確かめ）。"""
        rules = self.hub.rule_facts(self.production)
        if rules is None:
            return Gate(Landed(False, "refused", f"本番ブランチ {self.production} の ruleset を読めない（比べずに入れない）"))
        mismatch = ruleset_mismatch(self.strategy, rules)
        if mismatch:
            return Gate(Landed(False, "refused", "セクションと ruleset が食い違う: " + json.dumps(mismatch, ensure_ascii=False)))
        landing = self.landing
        pr: Optional[dict] = None
        if landing.method != "direct":
            # 版数を比べるのは merge-queue で版数を持つ設定だけ。strict は HEAD を含むかだけを見て版数の保存先とファイルを読まず、
            # 版数を持たない設定（version_store が none）は版上げの PR が無く、キューと開いた PR も読まない
            bumps = landing.method == merge_method.QUEUE and self.strategy.version_store["kind"] != "none"
            prod = self._production_facts(bumps)
            pr = self._bump_facts(pull.number, pull.head_sha, prod)
            queue = self._queue_rows(pull.number, prod) if bumps else []
            why = check_production_pr(self.strategy, pr, prod.facts(), queue)
            if why is not None:
                return Gate(Landed(False, "refused", f"#{pull.number}: {why}"), rules=rules, pr=pr)
        # 本番ブランチが承認を求めるときだけ迂回する（承認数 0 なら普通のマージで入る。#3506 の I2b）
        return Gate(None, _bypasses(landing, rules.approvals), rules, pr)

    def _merge(self, pull: Pull, deadline: float, method: str, how: How = How()) -> Landed:
        """停止条件（`_blocker`）を確かめた後に、承認済みのコミットを添えて方式 `method` でマージする。待ちは時刻 `deadline`
        （`land` が 1 度だけ決める）まで。送り方は `how`（`How`）。マージキューへ入れたら、マージされるまで待つ。送る直前に、
        マージ先が読んだ PR のマージ先（リリース後の戻す PR なら、設定した戻し先 `base`）のままかを照らす。"""
        bypass, jump, queue_only, sync = how
        expect_base = self.base if sync else pull.base_ref
        if pull.base_ref != expect_base:
            # 戻す PR のマージ先が設定した戻し先から動いていれば、別のブランチの規則・チェックを読んで待つ前に止める
            return Landed(
                False, "refused", f"#{pull.number} のマージ先が戻し先 {expect_base} でない（今は {pull.base_ref}）。マージせずに止める"
            )
        blocked = self._blocker(pull, deadline, bypass, sync)
        if blocked is not None:
            return blocked
        if bypass:
            outcome: MergeOutcome = self.hub.merge_as_admin(pull.number, expect_head=pull.head_sha, method=method)
            return Landed(outcome.merged, outcome.kind, outcome.detail)  # 迂回のマーカーは _record が立てる
        onto = github_merge.Onto(
            expect_base, pull.head_sha, method, jump, queue_only, pull, lambda hub: self._resend_refusal(hub, pull, bypass)
        )
        outcome = self.hub.merge_onto(pull.number, onto)
        if outcome.kind == MERGE_QUEUE_PENDING:
            return self._await_queue(pull, deadline, outcome)
        return Landed(outcome.merged, outcome.kind, outcome.detail)

    def _resend_refusal(self, hub: GitHub, pull: Pull, bypass: bool) -> MergeOutcome | None:
        """結果の分からない書き込みを送り直す前に、本番ブランチ宛ての PR の設定と承認を読み直す。止めるなら送らずに返す結果。
        書き込みの順番を取った後・送る直前に、送り直さない接続 `hub` で読む（`github_queue.send_guard`。読み取りの失敗は順番を
        放してから取り直す）。何も書かない（commit status は付け直さない）。"""
        if pull.base_ref != self.production:
            return None
        if self._by_review() or self.config_oid is not None:
            refused = self._resend_config_refusal(hub, pull, bypass)
        else:
            refused = _trail_refusal(trail.read(hub, pull.number, bypass), pull)  # 設定を固定しない従来の判定（commit status を付けない）
        return None if refused is None else MergeOutcome(False, refused.kind, refused.detail, pull.head_sha)

    def _resend_config_refusal(self, hub: GitHub, pull: Pull, human_only: bool) -> Landed | None:
        """送り直す前の判定: 今のマージ先の設定を読み、その設定の承認の受け方（`approval.via`）で判定する（何も書かない）。承認の
        受け方が `Lander` を作ったときと違う・設定が判定のときと違う（`config_oid`）・HEAD かマージ先が動いた・承認されていなければ
        止まった結果。最初の送信の後に変わった設定の、古い受け方の承認で送り直さない。"""
        try:
            got = approval_state(hub, pull.number, None, human_only)
        except branch_strategy.StrategyError as exc:
            return Landed(False, "refused", f"#{pull.number} のマージ先 {pull.base_ref} の設定を送り直す前に読めない: {exc}。{REAPPROVE}")
        now = got.read.pull
        if now.head_sha != pull.head_sha or now.base_ref != pull.base_ref:
            return Landed(
                False,
                "refused",
                f"#{pull.number} の HEAD かマージ先が送り直す前に動いた（{now.base_ref}・{now.head_sha[:12]}）。{REAPPROVE}",
            )
        changed = got.strategy.approval_via != self.strategy.approval_via
        if changed or (self.config_oid is not None and got.pair.base.oid != self.config_oid):
            detail = f"#{pull.number} のマージ先 {pull.base_ref} の設定が最初の送信の後に変わった。資料を作り直して{REAPPROVE}"
            return Landed(False, "refused", detail, stale=approval_decide.STALE_USER)
        judgment = approval_decide.pin_approval(got.read.judgment, None if self._by_review() else self.approval)
        if not judgment.approved:
            return Landed(False, "refused", f"#{pull.number} は承認されていない: {judgment.detail}。{REAPPROVE}", stale=judgment.stale)
        return None

    def _fast_forward(self, pull: Pull, deadline: float, tip: str) -> Landed:
        """ruleset の無い `strict`: 確かめた HEAD `tip` から本番ブランチが進んでいないときだけ、承認済みのコミットを早送りで入れる
        （本体は `ndf ci merge` と共有する `merge_method.fast_forward`）。"""
        blocked = self._blocker(pull, deadline)
        if blocked is not None:
            return blocked
        done = merge_method.fast_forward(self.hub, self.production, tip, pull, self.landing.commit, fast_forward_message(pull, tip))
        if not done.merged:
            return Landed(False, "refused", f"{done.detail}。本番の PR を作り直し、{REAPPROVE}")
        return Landed(True, None, done.detail, production_sha=done.merge_sha)

    def _record(self, pull: Pull, done: Landed) -> Landed:
        """迂回でマージした結果に、迂回の記録の URL か、書けなかった理由を足す（#3506 の I7・決定 7）。"""
        try:
            _wrote, url = trail.write_admin_record(self.hub, pull.number, pull.head_sha)
        except trail.TrailError as exc:
            return done._replace(admin=True, record_error=str(exc))
        return done._replace(admin=True, admin_record=url)

    def _queued_refusal(self, pull: Pull, now: Pull) -> Landed | None:
        """キューで待つ本番ブランチ宛ての PR の証跡を読み直し、承認が失効していれば止まった結果（承認のままなら None）。

        `now` はこのループの 1 回で読んだ PR で、読み直さずに判定へ渡す（ループの 1 回ごとの照会を 1 回に保つ）。
        待ちの間は commit status を付け直さない（読み直しのたびに書かない）。"""
        if pull.base_ref != self.production:
            return None
        if self._by_review():
            return self._review_refusal(pull, now)
        if self.config_oid is not None:
            return self._queued_gauged_refusal(pull, now)
        got = trail.judged(self.hub, now)
        if got.pull.head_sha != pull.head_sha:
            return Landed(False, "refused", f"#{pull.number} の HEAD がキューの待ちの間に {got.pull.head_sha[:12]} へ動いた")
        if not got.judgment.approved:
            return Landed(False, "refused", f"#{pull.number} の承認がキューの待ちの間に失効した: {got.judgment.detail}")
        return None

    def _queued_gauged_refusal(self, pull: Pull, now: Pull) -> Landed | None:
        """CD の判定のキューの待ち: ループで読んだ PR `now` で、マージ先の設定（照会 1 回）とコメントだけを読み直して判定する。
        PR を読み直さず、commit status も付け直さない（`_gauged_refusal` と同じ止まる条件）。"""
        if now.head_sha != pull.head_sha or now.base_ref != pull.base_ref:
            return Landed(
                False, "refused", f"#{pull.number} の HEAD かマージ先がキューの待ちの間に動いた（{now.base_ref}・{now.head_sha[:12]}）"
            )
        got = gauge(self.hub, now, config_of(self.hub, now), None, False)
        # 同じ読み取りで、この実行の承認に絞らない今の承認も残す（外すかを決める `_leave_queue` が PR・設定・コメントを取り直さない）
        self._queue_seen["approved"] = got.read.judgment.approved
        judgment = approval_decide.pin_approval(got.read.judgment, self.approval)
        if got.pair.base.oid != self.config_oid:
            detail = f"#{pull.number} のマージ先 {pull.base_ref} の設定がキューの待ちの間に変わった。資料を作り直して{REAPPROVE}"
            return Landed(False, "refused", detail, stale=judgment.stale or approval_decide.STALE_USER)
        if not judgment.approved:
            return Landed(False, "refused", f"#{pull.number} の承認がキューの待ちの間に失効した: {judgment.detail}", stale=judgment.stale)
        return None

    def _await_queue(self, pull: Pull, deadline: float, queued: MergeOutcome) -> Landed:
        """マージキューへ入れた PR `pull` がマージされるまで、時刻 `deadline`（`clock` の値）まで読み直す。`queued` はキューへの追加の
        結果（項目の追加時刻と、この実行の前からあった項目か）。

        読み直すたびに、キューに残っているかと（本番ブランチ宛てなら）承認を確かめる。キューが外したら `not_ci` で
        すぐに止まり、承認が失効したらキューから外して `refused` で止まる（前の承認のままキューがマージしない）。
        マージ済みと読んだ PR も、マージ先か HEAD が `pull` のものでなければ `refused` で止まる（`queue_landed`）。外し方は `_leave_queue`。
        予算の内にマージされなければ `ci_pending` で止まり、キューがマージした後の打ち直しを促す（`land` はマージ済みの
        本番ブランチ宛ての PR から、戻す PR へ再開する）。"""
        number = pull.number
        while True:
            self._queue_seen.clear()
            now = self.hub.pull(number)
            if now.merged:
                return queue_landed(pull, now)
            # 入れた後にマージ先が変わった PR を、決めたマージ先の外のキューでマージさせない（読み直した PR で照らし、要求を足さない）
            moved = (
                None
                if now.base_ref == pull.base_ref
                else Landed(False, "refused", f"#{number} のマージ先がキューの待ちの間に {now.base_ref} へ変わった")
            )
            refused = moved if moved is not None else self._queued_refusal(pull, now)
            if refused is not None:
                return self._leave_queue(pull, refused, now if moved is not None else None, queued)
            if not self.hub.in_merge_queue(number):
                # 読み直しの間にキューがマージしていれば、外されたのではない
                again = self.hub.pull(number)
                if again.merged:
                    return queue_landed(pull, again)
                return Landed(
                    False,
                    "not_ci",
                    f"#{number} はマージされずにマージキューから外された。merge_group の必須のチェック（または衝突）を"
                    "確かめて人へ戻す（打ち直してもキューへ入れ直すだけになる）",
                )
            left = deadline - self.clock()
            if left <= 0:
                return Landed(
                    False,
                    MERGE_QUEUE_PENDING,
                    f"#{number} はマージキューに入れたが、待ちの内にマージされない。"
                    "キューがマージした後に `ndf release-steps merge` を打ち直す（戻す PR・リリース記録・タグへ進む）",
                )
            self.sleep(min(QUEUE_POLL_SECONDS, left))

    def _leave_queue(self, pull: Pull, refused: Landed, moved: Pull | None, queued: MergeOutcome) -> Landed:
        """キューの待ちで止めた PR `pull` の項目を外す（`land_outcome.leave_queue`）。`moved` はマージ先が動いたと読んだ PR（動いて
        いなければ None）。"""
        if moved is not None:
            how = Leave(True, self.approval, lambda: self._moved_approval_holds(moved))
        else:
            how = Leave(False, self.approval, lambda: self._current_approval_holds(pull))
        return leave_queue(self.hub, pull, refused, queued, how)

    def _moved_approval_holds(self, now: Pull) -> bool:
        """マージ先が動いた PR の今（`now`）のマージ先が本番ブランチで、今の承認（この実行の承認に絞らない）が今の HEAD を承認して
        いるか。真なら、投入元の分からない項目は、マージ先を変えた後に別の実行が今の承認で入れたものでありうるので外さない。"""
        if now.base_ref != self.production:
            return False
        try:
            return gauge(self.hub, now, config_of(self.hub, now), None, False).read.judgment.approved
        except branch_strategy.StrategyError:  # 今のマージ先の設定を読めなければ、承認を確かめられない
            return False

    def _current_approval_holds(self, pull: Pull) -> bool:
        """本番ブランチ宛ての PR `pull` の今の承認（この実行の承認 `approval` に絞らない CD の判定）が、同じ HEAD とマージ先を
        承認しているか。CD の判定でない構成では、キューの待ちの判定がすでに今の承認を読むので偽。キューの待ちのループの同じ 1 回の判定が
        読んだ今の承認（`_queue_seen`）があれば、それを使い、PR・設定・コメントを取り直さない。"""
        if pull.base_ref != self.production or self._by_review() or self.config_oid is None:
            return False
        seen = self._queue_seen.get("approved")
        if seen is not None:
            return seen
        now = self.hub.pull(pull.number)
        if now.head_sha != pull.head_sha or now.base_ref != pull.base_ref:
            return False
        return gauge(self.hub, now, config_of(self.hub, now), None, False).read.judgment.approved

    def _found_sync(self) -> int | None:
        """開いている、本番ブランチからベースブランチへ戻す PR の番号（無ければ None）。"""
        owner = self.hub.repo.partition("/")[0]
        found = self.hub.rest(
            "GET",
            f"/repos/{self.hub.repo}/pulls",
            params={"state": "open", "head": f"{owner}:{self.production}", "base": self.base},
        )
        return int(found[0]["number"]) if isinstance(found, list) and found else None

    def _open_sync(self) -> int | None:
        """本番ブランチからベースブランチへ戻す PR の番号（開いたものがあれば使い直し、無ければ作る。差分が無ければ None）。

        head は本番ブランチにする（リリースのブランチはマージの後に自動で消えることがある）。別の PR の merge の実行と並んで
        動き（共通の workflow の `concurrency` は PR ごと・承認ごとに分ける。#4795）、読んでから作るまでの間に相手が同じ PR を
        作ると、作る要求は 422 で断られる。差分が無い 422 のほかは開いた PR を読み直し、あればそれを使う。
        """
        number = self._found_sync()
        if number is not None:
            return number
        try:
            made = self.hub.rest(
                "POST",
                f"/repos/{self.hub.repo}/pulls",
                {
                    "title": included_decide.SYNC_TITLE.format(production=self.production, base=self.base),
                    "head": self.production,
                    "base": self.base,
                    "body": "",
                },
            )
        except GitHubError as exc:
            if exc.status != UNPROCESSABLE:
                raise
            if NOTHING_TO_SYNC_TEXT in str(exc):
                return None
            number = self._found_sync()
            if number is None:
                raise
            return number
        return int(made["number"])

    def _sync(self, pull: Pull, deadline: float, landed: Optional[str] = None) -> Landed:
        """本番ブランチへ入れた版上げを、ベースブランチへ戻す PR でマージする（マージ済みからの再開でも打つ）。
        同期の PR が要らないリリース方式（`route_decide.route_of` の `sync` が偽）では戻さない。経路と方式はベースブランチの規則で
        決める: merge queue があればそのマージの方式でキューへの追加だけを送り、無ければ（読めなければ）merge commit でマージする。"""
        merged_sha = landed or self.hub.pull(pull.number).merge_sha
        landed = merged_sha if merged_sha else None  # noqa: NDF501 ネットワーク: マージの sha を返さない応答は未着として扱う
        if not route_decide.route_of(self.strategy).sync:
            return Landed(True, None, f"#{pull.number} を本番ブランチへ入れた", production_sha=landed)
        number = self._open_sync()
        if number is None:
            return Landed(True, None, f"#{pull.number} をマージした（{self.base} へ戻す差分は無い）", production_sha=landed)
        rules = self.hub.rule_facts(self.base)
        queued = rules is not None and rules.queue
        method = rules.queue_merge_method.lower() if queued and rules is not None and rules.queue_merge_method else SYNC_METHOD
        try:
            sent = self.hub.pull(number)
            synced = self._merge(sent, deadline, method, How(queue_only=queued, sync=True))
            if not synced.merged and synced.kind != MERGE_QUEUE_PENDING:
                synced = self._sync_again(sent, synced, deadline, method, queued)
        except GitHubError as exc:
            # 本番へのマージの結果を残したまま、打ち直せば通る失敗と、権限を直すまで通らない失敗を分けて止める
            synced = sync_stop(number, exc)
        detail = f"#{pull.number} をマージした。戻す PR: {synced.detail}"
        return synced._replace(sync_pr=number, detail=detail, production_sha=landed)

    def _sync_again(self, sent: Pull, refused: Landed, deadline: float, method: str, queued: bool) -> Landed:
        """戻す PR `sent` のマージが断られたときだけ PR を 1 回読み直す（ふだんのリリースでは要求の回数を増やさない）。

        並んだ別の PR の merge の実行（`_open_sync`）との重なりを吸収する。相手が先にマージしていれば成功と扱う。相手の本番の
        マージで本番ブランチが進み、戻す PR の head が動いたために断られたのなら、新しい head でチェックを待ち直して 1 度だけ
        マージし直す（相手も同じ head でマージへ進むので、後になった方の要求は断られ、読み直すとマージ済みになる）。"""
        now = self.hub.pull(sent.number)
        if now.merged:
            return Landed(True, None, f"#{sent.number} は既にマージ済み")
        if now.head_sha == sent.head_sha or now.base_ref != self.base:
            # マージ先が設定した戻し先から動いた PR は、戻し先のための方式でマージし直さない
            return refused
        again = self._merge(now, deadline, method, How(queue_only=queued, sync=True))
        if not again.merged and again.kind != MERGE_QUEUE_PENDING and self.hub.pull(sent.number).merged:
            return Landed(True, None, f"#{sent.number} は既にマージ済み")
        return again

    def _resume_merged(self, number: int, pull: Pull, deadline: float) -> Landed:
        """マージ済みの PR からの再開。本番ブランチ宛てならベースブランチへ戻し、記録が無ければ補う。

        `merge.actor: human` の設定では人のマージの記録を書く（書き手 `land`。#3672 の I12）。迂回の設定で、利用者の証跡が
        マージした HEAD への承認なら、迂回でマージしたとして迂回の記録を補う（I7）。"""
        if pull.base_ref != self.production:
            return Landed(True, None, f"#{number} は既にマージされている")
        if trail.trail_writer(self.strategy, merged_by_human=False) == trail.WRITER_LAND:
            trail.write_human_record(self.hub, number, pull.head_sha)
        sha = pull.merge_sha or None  # noqa: NDF501 ネットワーク: マージの sha を返さない応答は未着として扱う（`_sync` が読み直す）
        unrecorded = self._record_release(pull, sha)
        synced = self._sync(pull, deadline, sha)
        if self.landing.admin and (judged := trail.user_judgment_at(self.hub, number, pull.head_sha)) is not None and judged.approved:
            synced = self._record(pull, synced)
        return self._finish(pull, synced, unrecorded)

    def _record_release(self, pull: Pull, sha: Optional[str]) -> Optional[str]:
        """`--approval` を受けた実行で、本番の PR のマージを確かめた直後（戻す PR より先）に、リリース記録を書く（これまで共通の
        workflow が `release-steps record` で書いたもの）。書けたか要らなければ None、書けなければ理由の文。版上げの PR を作らない
        設定（`route_of` の `release_pr`・`bump` が偽）では書かない。記録は既にある記録を重ねずに書く（`record.write`）。"""
        if self.approval is None:
            return None
        if self.record is not None:
            return self.record(pull, sha)
        route = route_decide.route_of(self.strategy)
        if not (route.release_pr and route.bump):
            return None
        formats = names_decide.formats_of(self.strategy.section["release"])
        try:
            record.write(self.hub, pull.number, self.production, formats, sha)
        except (record.RecordError, GitHubError) as exc:
            return str(exc)
        return None

    def _finish(self, pull: Pull, done: Landed, unrecorded: Optional[str]) -> Landed:
        """`--approval` を受けた実行で、本番の PR・戻す PR・リリース記録をすべて終えたときだけ、後処理の完了の記録を 1 件書き、
        `GITHUB_OUTPUT`（`output`）へ `done_comment` を書く。どれかが残れば書かない（リリース記録が欠けたまま完了と扱わない）。"""
        if self.approval is None:
            return done
        if unrecorded is not None:
            return done._replace(
                kind=done.kind or "unknown", detail=f"{done.detail}。リリース記録を書けない（本番は出ている）: {unrecorded}"
            )
        if not done.merged or done.kind is not None or done.record_error is not None:
            return done
        run_id, url = self.run if self.run is not None else (0, "")
        body = approval_decide.render_merge_done(pull.number, pull.head_sha, self.approval, run_id, url)
        try:
            posted = Publisher(self.hub).comment(pull.number, body)
        except GitHubError as exc:
            return done._replace(kind="unknown", detail=f"{done.detail}。後処理の完了の記録を書けない（本番は出ている）: {exc}")
        if self.output is not None:
            with self.output.open("a", encoding="utf-8") as out:
                out.write(f"done_comment={posted.comment_id}\n")
        return done._replace(done_comment=posted.comment_id)

    def _already_done(self, pull: Pull) -> Optional[Landed]:
        """`--approval` を受けた実行で、同じ承認の後処理の完了の記録（先の実行が書いたもの）があれば、マージの判定へ進まずに終える
        結果（設計の「`release-steps merge` の最初の確かめ」）。成功で終わった先の実行があるだけでは終えない。読めなければ None。

        完了の記録は本番へ入った後にしか書かれず、意図の記録は `merge_on: dispatch` のときだけ書かれる。そのため、`pull` が本番へ
        入った PR（`land` がマージ済みか squash で閉じて入れたと確かめたもの）で `merge_on` が `dispatch` のときだけコメントを読む（ほかの実行では読み取りを増やさない）。意図の記録を書くのは会話のセッションの
        `dispatch-merge` で、workflow の token のアカウント（ボットなど）とは限らない。そこで、書き手は承認の SSOT を書いたアカウントで照らす。"""
        workflow = route_decide.dispatch_workflow_of(self.strategy)
        if self.approval is None or workflow is None:
            return None
        try:
            comments = tuple(self.hub.comments(pull.number))
            writer = next((c.author_id for c in comments if c.comment_id == self.approval), 0)
            slots = approval_decide.dispatch_slots(comments, writer, self.approval)
            state = release_config.PullState(pull.number, pull.base_ref, pull.head_ref, pull.head_sha, True, pull.queued, None, None)
            intents = frozenset(i.comment_id for i in slots.intents)
            found = done_read.read_done(self.hub, comments, state, self.approval, (workflow, self.default_branch, intents))
        except GitHubError:  # noqa: NDF401 ネットワーク: 読めなければ記録が無いものとしてマージの判定へ進む（重複は再開が吸収する）
            return None
        if found is None:
            return None
        return Landed(True, None, f"#{pull.number} は承認 {self.approval} の後処理を先の実行が終えた（{found.run_url}）")

    def land(self, number: int) -> Landed:
        """リリースの PR を入れる。本番ブランチへ入れた後（マージ済みからの再開を含む）は、要ればベースブランチへ戻す。

        待ちの予算（`budget`）はエントリポイントで 1 つの締め切りにし、本番の PR と戻す PR のチェックの待ち・マージキューの待ちで
        分け合う（PR ごとに取り直すと合計が予算の倍になり、workflow の時間の上限を超えて取り消される）。
        """
        deadline = self.clock() + self.budget
        pull = self.hub.pull(number)
        # `strict` の squash（`ndf ci merge` の早送りを含む）は PR をマージ済みにせず閉じる。本番に入っていればマージ済みと同じに扱う
        landed = pull if pull.merged else record.closed_squash(self.hub, self.production, pull)
        if landed is not None:
            return self._already_done(landed) or self._resume_merged(number, landed, deadline)
        route = route_decide.route_of(self.strategy)
        if route.release_pr and route.bump:
            # 版上げの PR はリリースのブランチから出す。`production_pr` ではスプリントの PR が本番の PR を兼ね、
            # 版数を持たない `merge_base_branch`（bump が偽）ではベースブランチから本番への PR そのものを入れる
            names_decide.formats_of(self.strategy.section["release"]).version_of_branch(pull.head_ref)
        if pull.base_ref != self.production:
            moved = self._moved_away(pull) if self.config_oid is not None else None
            return moved if moved is not None else self._merge(pull, deadline, SYNC_METHOD)
        return self._land_production(pull, deadline)

    def _land_production(self, pull: Pull, deadline: float) -> Landed:
        """本番ブランチ宛ての PR を、主体・token・ruleset・方式の確かめの後に入れ、要ればベースブランチへ戻す。"""
        number = pull.number
        landing = self.landing
        if landing.actor == "human":
            return Landed(False, HUMAN_KIND, f"#{number} は人がマージする（設定の merge.actor が human）。人のマージを待つ")
        if not self.hub.token_trusted():
            return Landed(
                False,
                "refused",
                f"#{number} を {self.production} へ入れる token の書き手が write 以上の権限を持つ利用者でなく、マージの後の"
                "リリース記録が読まれない。利用者の token（workflow では secrets.NDF_RELEASE_TOKEN）でマージする",
            )
        gate = self._gate(pull)
        if gate.stop is not None:
            return gate.stop
        if landing.method == "strict" and gate.rules is not None and not gate.rules.present and gate.pr is not None:
            done = self._fast_forward(pull, deadline, gate.pr["tip"])
        else:
            queue = landing.method == merge_method.QUEUE
            jump = queue and gate.pr is not None and may_bump(gate.pr)
            done = self._merge(pull, deadline, landing.commit, How(gate.bypass, jump, queue))
        if not done.merged:
            return done
        sha = done.production_sha
        if self.approval is not None and sha is None:
            sha = self.hub.pull(number).merge_sha or None  # noqa: NDF501 ネットワーク: マージの sha を返さない応答は未着として扱う
        unrecorded = self._record_release(pull, sha)
        synced = self._sync(pull, deadline, sha)
        return self._finish(pull, self._record(pull, synced) if gate.bypass else synced, unrecorded)
