"""`ndf supervisor` の計画の形: 計画とリポジトリごとの項目の初めの値、項目で使う語、項目だけから決まる読み方。

計画は耐久ワークフローの記録（JSON）にそのまま残るので、項目は辞書で持つ。外の操作と中断の求めは持たない。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from typing import Any, Optional

from ndf.core import tracker
from ndf.domains.queue import dependency_kinds, open_pulls, priority
from ndf.domains.queue.scope import (
    ALL,
    ASSIGNEE,
    ASSIGNEE_UNREAD,
    AUTHORS,
    FILTERED,
    INSIDE,
    NAMED,
    NEEDS_REASON,
    OUTSIDE_WHY,
    SCOPE,
    narrowed,
)
from ndf.domains.run import flow, halt, queue_slot, report, stops, talks
from ndf.domains.run.answered import ANSWERED_BY, BY_OPTION

# `ndf run` の状態の語（`ndf run --status` の items の result）: 終わった（閉じていて流さなかったものを含む）・判断へ渡す止まり
FINISHED = frozenset({flow.DONE, flow.PARTIAL, flow.CLOSED})
# 動いているが、記録が決まった時間（`queue.stall`）変わっていない `ndf run`。`ndf run --stop` の口で止めて判断へ渡す（#5892）
STALLED = "no_progress"
# 新しいバージョンの NDF で起動し直すために止まった `ndf run` の状態と、計画を終えるときに残す項目。止まりとして数えず、続きを起動する（#5966）
NEWER_VERSION = report.NEWER_VERSION
# CI の実行がすべて終わっても必須のチェックが現れずに止まった `ndf run` の状態。失敗に数えず、続きから流し直す（#6061）
CHECK_MISSING = stops.CHECK_MISSING
# 記録の変わらない `ndf run`（`STALLED`）を止めたら、工程の境目に来ずにプロセスごと終わった（固まっていた）状態。
# `CHECK_MISSING` と同じ回数まで、判断を待たずに止まった工程から流し直す（#6424）
FROZEN = "frozen"
# 計画が `ndf run` を起動できなかった止まり。`ndf run` の記録には残らない
LAUNCH = "launch"
# 管理先か AI の API に接続できずに止まった `ndf run` の状態。失敗に数えず、接続が戻ったら続きから流す（#7642）
CUT_OFF = stops.OUTAGE
# Issue の題と本文に承認が無いか、管理先を読めないので止まった `ndf run` の状態と、その Issue を承認まで待たせる計画のリポジトリの項目。
# 失敗に数えず、判断へも渡さず、承認の後に続きから流す（`unapproved`。#7680）
NOT_ADMITTED, UNAPPROVED = stops.ISSUE_APPROVAL, "unapproved"
# 計画のリポジトリの、題と本文の確かめか本人の承認を待つので流さない Issue（`admission`。#7597）の項目と、流すと選ばれた後に待っているかのフラグ
ADMISSION, CHOSEN = "admission", "chosen"
STUCK = frozenset({flow.STOPPED, flow.WAITING, halt.USER_STOP, STALLED, CHECK_MISSING, FROZEN, CUT_OFF, NOT_ADMITTED})
# 止まった `ndf run` の続きを起動する種類（計画のリポジトリの、続きを待つ Issue の項目も同じ語）と、新しく流す種類
AGAIN, START = "again", "start"
# 計画のリポジトリの、マージを待つ間スロットを返している流している Issue と、そのうち AI の工程へ戻るためにスロットを求めている Issue の項目（#6641）
CI_WAITING, SLOT_WANTED = "ci_waiting", "slot_wanted"
# 計画のリポジトリの、`CHECK_MISSING`・`FROZEN` で流し直した Issue の項目（流し直しごとに 1 つ並べ、回数を数える）
RETRIED = "retried"
# 計画のリポジトリの、プロセスが消えて（`report.LOST`）続きを起動した Issue と、最後に落ちた工程・その工程で続けて起動した回数の項目（#7330）
LOST_RUNS = "lost_runs"
# 計画のリポジトリの、見回りで流し直す続き（`AGAIN` のうち `CHECK_MISSING` で流し直すもの）の項目。スロットの空きを待たずに起動する（#6098）
PATROL = "patrol"
# 計画のリポジトリの承認待ち（材料を添えて人に質問する Issue）と、`ndf run` へ渡す前の人の回答の項目
APPROVALS, ANSWERS = "approvals", "answers"
# 計画のリポジトリの、承認の材料を作り直すために `ndf run` を流し直した Issue と、そのときの PR の先頭の項目（#6590）
REMADE = "remade"
# 承認・却下のオプション（`ndf supervisor` と、回答を渡す `ndf run` で同じ名前。#6399）
APPROVE_OPTION, REJECT_OPTION = "--approve", "--reject"
# 計画のリポジトリの、確かめ待ち・同じ失敗で流すのをやめた種類・失敗の種類ごとの止まった Issue・バージョンを出すかの質問の項目
VERIFYING, REPEATED, FAILURES, RELEASE_ASK = "verifying", "repeated", "failures", "release_ask"
# 計画のリポジトリの、残りにコードの作業がある partial で終わり、続きを判断が流すのを待つ Issue と残りの件数の項目（#6608）
CONTINUES = "continues"
# 自動の PATCH を前のバージョンから最短の間隔が過ぎるまで待たせている理由の項目。待たせていなければ None（#6076）
RELEASE_HELD = "release_held"
# 人が回答したバージョン種別（そのバージョンが出るまで残す）と、回答と違う種別で出たバージョンと知らせの本文の項目。無ければ None（#6089）
RELEASE_ANSWER, RELEASE_MISMATCH = "release_answer", "release_mismatch"
# 人が「まだ出さない」と回答したことと、添えた条件（閉じるのを待つ Issue の番号 `until`）の項目。人が「出す」と送るか条件が満ちるまで、
# バージョンを出すかをもう一度問わず、出さない。残していなければ None（#6110）
RELEASE_STOP = "release_stop"
# 止めのうち、リリースの承認で付いた変更要求の直しを待つものが持つ、変更要求の行（`issue`・`text`・直しの Issue の番号 `FILED`）の項目（#7280）
FIXES, FILED = "fixes", "filed"
# 判断の AI が MINOR・MAJOR を出すと決めたときの、バージョン種別 `level` と材料 `release_material`（利用者への影響・種別の理由・元に戻す方法）の
# 項目。版上げの承認の材料に載せる。決めていなければ None（#7138）
RELEASE_TOLD = "release_told"
# 新しいバージョンが出て取り下げた、バージョンを出すかの質問の項目（挙げたバージョン `next_versions`・出たバージョン `version`・もう一度質問した時刻
# `reasked_at`）。取り下げた質問への回答を見分ける。無ければ None（#6874）
RELEASE_WITHDRAWN = "release_withdrawn"
# 計画のリポジトリの、起動した版上げ（`ndf run --release`）の項目と、その状態: 動いている・版上げの PR の承認を待つ・承認を受けて続きの起動を待つ・
# 失敗した。完了は計画に残さない（#6010）。ほかのマシンか同じマシンの別のプロセスが版上げを進めていてロックを取れなかった（外れるのを待つ）
# ものは `BUSY`（#6648）
RELEASE_RUN = "release_run"
RUNNING, WAITING, APPROVED, FAILED, DONE, BUSY = "running", "waiting", "approved", "failed", "done", "busy"
# 承認した版上げの項目が持つ、人が承認した先頭のコミット。続きの起動の後も持ち、`BUSY` と一時的な失敗の後の起動が承認を引き継ぐ（#7740）
APPROVED_HEAD = "approved_head"
# 計画のリポジトリの、一時的な失敗（停止理由 `transient`）で終わった版上げを流し直した回数（`count`）・次に起動してよい時刻（`at`。UTC の
# ISO 8601）・失敗の理由（`reason`）の項目。流し直していなければ None（#6622）
RELEASE_RETRY = "release_retry"
# 失敗した版上げの理由が挙げる PR（`#番号` か PR の URL）。`ndf run --release` の理由の `#番号` は PR である
_REASON_PULL = re.compile(r"(?:#|/pull/)(\d+)(?!\d)")
# 判断の材料のリリースの形で、バージョンを持つか・版上げの PR を作るか（`judge_materials` が書き、`settle` が読む）
VERSIONED, RELEASE_PR = "versioned", "release_pr"
# 計画のリポジトリの、デフォルトブランチの CI が落ちている間の値（ブランチ・直す Issue など）の項目
BASE_RED = "base_red"
# `BASE_RED` の値の、直す Issue の `ndf run` が終わってもこのコミットの同じチェックが落ちたままか。真の間は続けて流し直さない（#6099）
FIX_ENDED = "fix_ended"
# `BASE_RED` の値の、ジョブの準備だけで落ちたこのコミットの落ちたジョブを流し直した回数。流し直していなければ項目が無い（#6660）
RERUNS = "reruns"
# 計画のリポジトリの、デフォルトブランチの先頭でマージを止めないチェック（必須でない・定期実行）が落ちている間の値（コミット・落ちたチェック・
# 起票した Issue）の項目。同じ失敗を起票し直さないために持つ（#6094）
BASE_LOOSE = "base_loose"
# デフォルトブランチの CI の読み取り（`world.World.base_ci`）の、マージを止めない落ちたチェックの名前のキー
LOOSE = "loose"
# 計画のリポジトリの、`--status` に出す Issue の題と開いた blocked by の相手（`world.World.issue_facts` の行）と、それを読んだ時刻の項目（#5998）
FACTS, FACTS_AT = "facts", "facts_at"
# 計画のリポジトリの、開いた blocked by が閉じたら判断を待たずに流し直す Issue の項目（#6068）
UNBLOCK = "unblock"
# 計画のリポジトリの、子の Issue を持つ開いている Issue の項目。作業は子の Issue にあり `ndf run` では終えられないので流さない（#6127）
PARENTS = "parents"
# 計画のリポジトリの、本文の `## 着手の条件` が揃うのを待つ Issue（ラベル `ndf: waiting`）の項目。読み取った条件・前回の評価の結果と時刻・
# 本文の更新時刻を持ち、本文が変わらない間は読み直さない（`start_waits`。#6154）
WAITS = "waits"
# 計画のリポジトリの、受け入れテストを一覧にするために周が読んだ値（作りが済んだ Issue・変更が届くのを待つ行。`acceptance`。#7246）の項目。まだ読んでいなければ None
ACCEPTANCE = "acceptance"
# 計画のリポジトリの、人の要望が人の作業を待つと回答して条件待ちにした Issue の項目。条件が揃っても流さず、判断し直す（#6330）
PEOPLE = "people"
# 計画のリポジトリの、人の要望で「ある Issue が始まる（か閉じる）まで流さない」と頼まれた Issue と、待つ相手・条件の項目（`holds`。#6628）
HOLDS = "holds"
# 計画のリポジトリの、作り直した後で途中だった Issue をまだ読んでいないかと、キューの先頭に保つ途中だった Issue の項目（`rebuilt_start`。#8065）
REBUILT, INTERRUPTED = "rebuilt", "resumed_first"
# 計画の全体の、人が決めたことのファイルを書けなかった理由の項目（`plan_decisions`。#8065）
DECISIONS_FAULT = "decisions_fault"
# 計画のリポジトリの、人が `ndf supervisor --hold` で保留した Issue・時刻・保留を外すとキューの先頭へ戻すか（`person_holds`。#6986）の項目
PERSON_HOLDS = "person_holds"
# 計画のリポジトリの、ほかの計画が受け持つ Issue・マシンの名前・人へ見せる 1 文・受け持ちが終わったらキューの先頭へ戻すか（`owned`。#7877）と、
# 受け持ちを読めなかったので新しく始めない周か（真の間は質問も出さない）の項目
OWNED, OWNERS_UNREAD = "owned_elsewhere", "owners_unread"
# 計画のリポジトリの、この計画が受け持つので人へ聞いて・頼んでよい Issue と、そのうち前のバージョンの計画が使っていると知らせた Issue・文・
# 今も使っているか（`using`）の項目（#7902）。`OWNED_HERE` は、受け持ちを初めて読む周（`owned.observe_owned`）に足す
OWNED_HERE, OLD_PLANS = "owned_here", "old_plans"
# 計画のリポジトリの、事象にして判断へ渡した `STALLED` の止まり（Issue・種類・工程）の項目と、同じ止まりをもう一度読んだ止まりの行のフラグ。
# 同じ止まりは事象にも判断の出来事にもしない。止まりでない状態を読んだら外す（#6157）
NOTICED, KNOWN = "noticed", "known"
# 計画のリポジトリの、判断の AI へ開いている Issue のすべてを渡した棚卸しの時刻の項目（#6155）
STOCKTAKE_AT = "stocktake_at"
# 計画のリポジトリの、判断の最短の間隔を待つ間に確かめのサイクルが見つけた出来事の項目。次の判断へまとめて渡し、判断したら空にする（#6185）
UNJUDGED = "unjudged"
# 人に問う質問（`asks`）の行の項目: 同じ承認の `ndf ask` の質問へ引き継ぐ途中か（#7639）
HANDING_OVER = "handing_over"
# 計画のリポジトリの、棚卸し（Skill `backlog-refinement` を無人で流す子プロセス。#6439）の項目: 待たせている・流している棚卸し
# （状態・差分の起点・理由。無ければ None）・最後に終わった棚卸しの結果・リリースを持たないリポジトリの間隔の基準（時刻とコミット）
STOCKTAKE_RUN, STOCKTAKE_LAST, STOCKTAKE_SINCE = "stocktake_run", "stocktake_last", "stocktake_since"
# 計画のリポジトリの、確かめのサイクル（`verify_cycle`。#6386）の項目: 設定の値・確かめの Issue・仕分け・切り出した Issue。無ければ None
VERIFY = "verify_cycle"
# 確かめの Issue の状態のうち、流すのを待つ（キューで待機する）もの（`verify_cycle.QUEUED`。#6624）
VERIFY_FILED = "filed"
# 計画のリポジトリの、人が `ndf supervisor --order` で決めた待機中の並び順の項目。判断の AI はこの Issue どうしの前後を変えない（`queue_order`。#6624）。
# そのうちキューの先頭に並んだものは、始まるまでほかの Issue に追い越させない（`theme_order`。#7323）
ORDER, ORDER_HEAD = "order", "order_head"
# 計画のリポジトリの、人が要望で急ぎと指定した Issue の項目。マージ待ちが満杯でも空きスロットがあれば始める（`wish_runs.urgent_numbers`。#6820）
URGENT = "urgent"
# 計画のリポジトリの、運用の Issue（ラベル `ndf: operation`。#7175）の項目: 開いている運用の Issue の題と次の手順・オーガナイザーへ渡している
# Issue と届いた回答・後回しにした Issue と渡し直してよい時刻・まだ事象にしていない検証リクエストの回答（`operations`）
OPERATIONS, HANDED, POSTPONED, OPERATION_ANSWERS = "operations", "handed", "postponed", "operation_answers"
# レフェリーがオーガナイザーへ上げたもの（決められなかった `decide:` の行・直らなかった止まり）と、止まりごとに捌いた回数（`referee`。#6488）
ESCALATED, REFEREE_TRIES = "escalated", "referee_tries"
# オーガナイザーへ上げたものの種類のうち、直らなかった止まり（ほかの種類は `referee`）
STUCK_KIND = "stuck"
# 棚卸しの人の判断待ちのうち、レフェリーが捌くのを待つもの（`referee.settle_stocktake`。#6505）
STOCKTAKE_PENDING = "stocktake_pending"
# 計画のリポジトリの、課題発見（`discover`。#6576）の項目: 流している課題発見（状態と起動の時刻。無ければ None）・最後に終わった回の結果・
# 次の棚卸しで順位を付けさせる、課題発見と負債の巡回の測り（#6685）が起票した Issue
DISCOVER_RUN, DISCOVER_LAST, DISCOVER_RANKS = "discover_run", "discover_last", "discover_ranks"
# 順位待ちの番号のうち、最も古いものが入った時刻（番号が無ければ None。`discover`。#8165）
DISCOVER_RANKS_AT = "discover_ranks_at"
# 計画のリポジトリの、間隔の中の版上げを 1 回の棚卸しへまとめるために待たせているもの（最初の起点・最初の時刻・最後のバージョン。無ければ None。#8175）
STOCKTAKE_HELD = "stocktake_held"
# 課題発見と同じスロットで Vision への提案の回を流しているときだけ、流しているものの記録（`DISCOVER_RUN`）が持つ観点（#7961）
ASPECT = "aspect"
# 計画が自分で流し直す子プロセス（課題発見・棚卸し）の最後の回の記録に足す、記録を書いた NDF のバージョンと続けて失敗した回数の項目（#6633）
LAST_VERSION, FAILED_TIMES = "version", "failed_times"
# 最後の回の失敗を `--status` に出す結果: 計画が次の時期に流し直す（止まりでない）。続けて `RETRY_LIMIT` 回失敗したときだけ止まり（stuck）にする
RETRYING, RETRY_LIMIT = "retrying", 3
# 判断の AI の会話の呼び出しの記録（`talks.judge_added`。片付けまで残す。#6565）
TALK_CALLS = talks.CALLS
# A/B テストで途中でやめた群と理由（`ab_decide.stops`。周ごとに `ndf run` の記録から読み直す。#6567）
AB_STOPS = "ab_stops"
# A/B テストの形ごとの数（`comparisons`。周ごとに数え、比べ方の記録は読んだ位置も残して増えた分だけを読む。#7865）
COMPARISONS = "comparisons"
# 計画のリポジトリの、Issue の管理先の種類（`tracker.kind_of` の値。周ごとに設定から読む）の項目。人が読む文の番号の書き方を決める（`issue_name`。#7145）
TRACKER = "tracker"
# 計画のリポジトリの、残りのある Issue のテーマの行（済みの数・残りの Issue・始めた日・最後に進んだ日・人の指示）と、閉じると読めなくなる
# blocked by の相手と判断の AI の回答で知ったつながりの項目（`themes`。#7231）
THEMES, THEME_LINKS = "themes", "theme_links"
# 計画のリポジトリの、テーマの並べ方に使う項目（#7241）: Issue ごとの最後の人の指示・人の指示のフラグの無い要望が先に流すと頼んだ Issue と時刻（`instructions`）、
# プロジェクトの指針の優先順位（判断の AI の回答と同じ項目）・前の方に混ぜて始まるのを待つ Issue と位置・混ぜ方の設定（`theme_order`）
INSTRUCTED, ASKED_FIRST = "instructed", "asked_first"
POLICY_ORDER, MIXED, THEME_MIX = "policy_order", "mixed", "theme_mix"
# 計画のリポジトリの、テーマの残りの Issue が変えそうなファイル・判断の AI が回答した同じファイルを変えそうな相手（`theme_files`）と、
# オーガナイザーへ知らせ済みの止まりのキー（`theme_stalls`）の項目（#7242）
THEME_FILES, THEME_CLASHES, THEME_TOLD = "theme_files", "theme_clashes", "theme_told"
# 計画のリポジトリの、リファクタリングの Issue を待機の先頭の組で流すための項目（`debt_first`。#7254）: 計画が起票した開いている Issue と起票・
# 始めた時刻・判断の AI が動作を止めている不具合として理由を添えた Issue・人が番号を挙げて先に流すか後に回すと決めた Issue
DEBTS, STOPPING_BUGS, PERSON_PLACED = "debts", "stopping_bugs", "person_placed"
# 計画のリポジトリの、始めた Issue ごとの、始めたときキューで前にいた Issue と開いている分けた先の項目（`split_places`。#7623）
SPLIT_PLACES = "split_places"
# 作業場所と記録の保存先の空きが下限を下回っている理由（足りていれば None）。下回る間は新しい Issue を始めない（#6751）
DISK = "disk"
# 手元の検査の待ちが、設定の長さを超えて続いている理由（超えていなければ None）。続く間は新しい Issue を始めない（#8212）
CHECKS_BUSY = "checks_busy"
# `facts` の行の、待つ相手の Issue の項目
BLOCKED_BY = "blocked_by"
# 計画の、主リポジトリとサブリポジトリの対になる Issue の組の項目と、組から作るリポジトリごとの項目: リポジトリの種類・口を作る側を待つので
# 今は始めない使う側・済んだ口を作る側のうち、変更を含むバージョンがまだ出ていないもの・相手が必要かを確かめた Issue（`pairs`。#7229）
PAIRS = "pairs"
PAIR_SIDE, PAIR_WAITS, PAIR_RELEASES, PAIR_CHECKED = "pair_side", "pair_waits", "pair_releases", "pair_checked"
# 対象のチケットの抽出条件（`issues.redmine.filter`）が誤っている・読めない・当たるものが無い理由（使えていれば None）。ある間は新しく始めない（#7178）
FILTER_FAULT = "filter_fault"
# 設定に、公開の設定から外したキーが残っている理由と直し方の文（無ければ None）。ある間は判断も起動もしない（#7719）
GONE_KEYS = "gone_keys"
# メインディレクトリの早送りを見送ったままベースブランチが進んでいるときの、理由・遅れているコミットの数・塞いでいるファイル（#7394）
MAIN_BEHIND = "main_behind"
# 計画の、接続できない相手（切れていなければ None）の項目と、計画のリポジトリの、接続の切れで待ったか止まった Issue の項目（`connections`。#7642）
OUTAGE, CUT = "outage", "cut"


def initial() -> dict[str, Any]:
    """計画の全体。`notified` は人へ知らせ済みの知らせのキー（`_notices`）、`usage` はアカウントの使用率で絞っている間の値（`account_usage.throttle`）、
    `events` は番号つきの事象、`idle` は事象に足した流すものが無い理由（流すものがあれば None。`events`）、
    `pairs` は主リポジトリとサブリポジトリの対になる Issue の組（`pair_scan.new_row`。#7229）、
    `newer_version` は新しいバージョンで起動し直すために計画を終えたときの値（`world.World.newer_version`。#5966）、
    `decisions_fault` は人が決めたことのファイルを書けなかった理由（書けていれば None。`plan_decisions.save_decisions`。#8065）。"""
    return {
        "cycle": 0, "repos": {}, "wishes": [], "judgments": [], "usd": 0.0, "notified": [], "usage": None,
        "events": [], "idle": None, NEWER_VERSION: None, PAIRS: [], OUTAGE: None, DECISIONS_FAULT: None,
    }  # fmt: skip


def new_entry() -> dict[str, Any]:
    """リポジトリ 1 つの計画。`last` は前に判断した時点、`queue` はキュー、`running` は流している Issue。

    `failures` は失敗の種類ごとの止まった Issue、`repeated` は回数に達して流すのをやめた種類と止まった Issue、
    `verifying` は partial で終わった確かめ待ちの Issue、`continues` は残りにコードの作業がある partial で終わり、続きを流すのを待つ Issue（#6608）、`approvals` は承認を待つ Issue と材料、`answers` は渡す前の人の回答、
    `remade` は PR の先頭が進んだので承認の材料を作り直させた Issue と、そのときの PR の先頭（同じ先頭では 1 回だけ。#6590）、
    `locked` は他のマシンが流している Issue とマシンの名前・今の工程・最後に進んだ時刻、`blocked` は開いた blocked by を待つ Issue（#5926。確かめ待ちの相手だけなら入らない。#6117）。
    `unblock` は、流すと決めた・止まった Issue のうち blocked by が閉じるのを待つもの（#6068）。`parents` は子の Issue を持つので流さない Issue（#6127）。
    `name` は GitHub のリポジトリ（owner/name）、`foreign` は起票元のラベルのある Issue（#5897）、
    `priority` はこのマシンでのリポジトリの優先（小さいほど先。無ければ None で最後。#5947）、`version` は直近に測ったバージョン。
    `scope` は流してよい範囲（無ければ None ですべて）、`in_scope` は範囲の中の開いている Issue（#5958）。
    `authors` は流してよい範囲を読めたかを表す値（読めたら `all`。まだ読めていなければ None で、何も流さない）、
    `outside_why` は範囲の外の Issue の番号を、外にある理由（`authors.WHYS`）ごとに分けたもの（#6134）。
    `assignee` は担当者で絞るか（`me` か `all`）、`assignee_unread` は照らす本人を管理先から読めないので絞っていないか（#7113）。`needs_reason` はサブリポジトリなので、本文に必要な理由の無い Issue を流さないか（#7104）。
    `named` は人が要望で名指しして流すと決めた Issue で、計画が持つ間は範囲の外でも流す（#6134）。
    `release_run` は起動した版上げ（`release_row`。無ければ None。#6010）。`release_retry` は一時的な失敗で流し直す版上げ（無ければ None。#6622）。
    `release_told` は判断の AI が MINOR・MAJOR を出すと決めたときの材料（無ければ None。#7138）。
    `release_withdrawn` は新しいバージョンが出て取り下げた、バージョンを出すかの質問（無ければ None。#6874）。
    `retried` は必須のチェックが現れずに止まって流し直した Issue（1 回ごとに 1 つ。#6061）、`lost_runs` はプロセスが消えて続きを起動した Issue と、落ちた工程・その工程で続けて起動した回数（#7330）。
    `patrol` は続きのうち、見回りで流し直すもの（スロットの空きを待たない。#6098）。
    `facts` は計画に出る Issue の題と開いた blocked by の相手、`facts_at` はそれを読んだ時刻（#5998）。
    `waits` は本文の `## 着手の条件` が揃うのを待つ Issue（#6154）。
    `people` は人の要望が人の作業を待つと回答して条件待ちにした Issue で、条件が揃ったら流さずに判断し直す（#6330）。
    `holds` は人の要望で、ある Issue が始まる（か閉じる）まで待たせている Issue と、待つ相手・条件（`holds`。#6628）。`person_holds` は人が保留した Issue（#6986）。`owned_elsewhere` はほかの計画が受け持つ Issue、`owned_here` はこの計画が受け持つ Issue、`old_plans` は前のバージョンの計画が使っていると知らせた Issue（#7902）、`owners_unread` は受け持ちを読めなかった周か（#7877）。
    `noticed` は事象にして判断へ渡した、記録が変わらない止まり（#6157）。
    `stocktake_at` は開いている Issue のすべてを判断へ渡した棚卸しの時刻（無ければ None で、次の判断が棚卸し。#6155）。
    `unjudged` は判断の最短の間隔を待つ間に見つけた、まだ判断へ渡していない出来事（#6185）。
    `stocktake_run` は待たせている・流している棚卸し、`stocktake_last` は最後に終わった棚卸しの結果、
    `stocktake_since` はリリースを持たないリポジトリで次の棚卸しまでの間隔を数える基準（`stocktake`。#6439）。
    `verify` は確かめのサイクルの値（`verify_cycle.new_verify`。無ければ None で、初めて読むときに作る。#6386）。
    `ci_time` は CI の時間の見張りの値（最後に読んだ実行と、ジョブごとに起票した Issue。無ければ None。`ci_time`。#6484）。
    `doc_split` は衝突しやすい文書を最後に見た時刻・結果の文と、載せた文書ごとの切り替えの Issue（無ければ None。`doc_split`。#6837）。
    `setting_patrol` は設定の見回りの、最後に調べた時刻・調べごとの数の並び・出した質問と Issue（無ければ None。`setting_patrol`。#7953）。
    `health` は健全さの見張りの、流している測りと、見るものごとの測った値の並びと起票した Issue（無ければ None。`watch_health`。#7198）。`doc_patrol_run` は流している文書の巡回、`doc_patrol` は最後の結果（#7224）。`sub_patrols` は `--status` に出す、メインリポジトリの設定で決まる巡回の種類・頻度・次の時期（その設定で決めなければ None。`patrol_times`。#7272）。`dependencies` は依存の種類ごとの更新の担当と理由（見ていなければ None。`dependency_patrol`。#7705）。
    `escalated` はレフェリーがオーガナイザーへ上げたもの、`referee_tries` は止まりのキー（`referee.stop_key`）ごとにレフェリーが捌いた回数（#6488）。
    `stocktake_pending` は棚卸しの人の判断待ちのうち、レフェリーが捌くのを待つもの（#6505）。
    `discover_run` は流している課題発見、`discover_last` は最後に終わった回の結果、`discover_ranks` は次の棚卸しで順位を付けさせる、
    計画が起票した Issue（`discover`。#6576）、`discover_ranks_at` はその最も古い番号が入った時刻（番号が無ければ None。#8165）。
    `talk_calls` は判断の AI の会話の呼び出しの記録（会話を残す形と、前の会話を終えた呼び出し。#6565）。`proposals` は Vision への提案の時期と結果（使わなければ None。#7961）。
    `ab_stops` は A/B テストで途中でやめた群と理由（#6567）。`comparisons` は A/B テストの形ごとの数（#7865）。
    `order` は人が決めた待機中の並び順（#6624）。`urgent` は人が急ぎと指定した、始まるまでの Issue（#6820）。
    `ci_waiting` はマージを待つ間スロットを返している Issue、`slot_wanted` はそのうちスロットを求めている Issue（#6641）。
    `disk` は空きが下限を下回っている理由（足りていれば None。#6751）、`checks_busy` は検査の待ちが長く続いている理由（#8212）。
    `filtered` は対象の抽出条件で絞っているか、`filter_fault` はその条件を使えない理由（使えていれば None。#7178）。`gone_keys` は公開の設定から外したキーが残っている理由（#7719）。`main_behind` は早送りを見送ったままのメインディレクトリの遅れ（遅れていなければ None。#7394）。
    `open_pulls` は `ndf run` が作った開いている PR とその上限（`open_pulls`。まだ読めていなければ None。#6979）。
    `planned_pulls` は流すと決めた、人か bot が出した開いている PR と理由（`planned_pulls`。#7119）。運用の Issue の項目は `OPERATIONS` の行に、対になる Issue の組の項目は `PAIRS` の行に書いた（#7175・#7229）。
    `tracker` は Issue の管理先の種類（`tracker.kind_of` の値。まだ読めていないか、設定に無ければ None。#7145）。`themes`・`theme_links` ・テーマの並べ方の項目・`theme_` で始まるほかの項目は行に書いた（#7231・#7241・#7242）。`debts`・`stopping_bugs`・`person_placed`・`split_places` も行に書いた（#7254・#7623）。"""
    return {
        "last": None, "queue": [], "running": [], AGAIN: [], "stuck": [], "asks": [], "release": None, RELEASE_ASK: None,
        RELEASE_HELD: None, RELEASE_STOP: None, RELEASE_RUN: None, RELEASE_ANSWER: None, RELEASE_MISMATCH: None, RELEASE_WITHDRAWN: None,
        RELEASE_RETRY: None, RELEASE_TOLD: None, PAIR_SIDE: None, PAIR_WAITS: [], PAIR_RELEASES: [], PAIR_CHECKED: [],
        FAILURES: {}, REPEATED: [], VERIFYING: [], CONTINUES: [], APPROVALS: [], ANSWERS: [], REMADE: [], BASE_RED: None, BASE_LOOSE: None, "leaving": False,
        "auth": {}, "locked": [], "blocked": [], UNBLOCK: [], "name": None, "foreign": [], priority.RANK: None, "version": None,
        SCOPE: None, AUTHORS: None, ASSIGNEE: ALL, ASSIGNEE_UNREAD: False, FILTERED: False, NEEDS_REASON: False, INSIDE: [], OUTSIDE_WHY: {}, FACTS: [], FACTS_AT: None, RETRIED: [], LOST_RUNS: [],
        PATROL: [], PARENTS: [], NAMED: [], WAITS: [], ACCEPTANCE: None, PEOPLE: [], HOLDS: [], PERSON_HOLDS: [], OWNED: [], OLD_PLANS: [], OWNERS_UNREAD: False, NOTICED: [], STOCKTAKE_AT: None, UNJUDGED: [],
        STOCKTAKE_RUN: None, STOCKTAKE_LAST: None, STOCKTAKE_SINCE: None, STOCKTAKE_HELD: None, VERIFY: None, "ci_time": None, "doc_split": None, "setting_patrol": None, "health": None, "doc_patrol_run": None, "doc_patrol": None, "sub_patrols": None, "proposals": None, dependency_kinds.KEY: None,
        ESCALATED: [], REFEREE_TRIES: {}, STOCKTAKE_PENDING: [], DISCOVER_RUN: None, DISCOVER_LAST: None, DISCOVER_RANKS: [], DISCOVER_RANKS_AT: None,
        TALK_CALLS: [], AB_STOPS: [], COMPARISONS: {}, ORDER: [], ORDER_HEAD: [], URGENT: [], CI_WAITING: [], SLOT_WANTED: [], DISK: None, CHECKS_BUSY: None, FILTER_FAULT: None, GONE_KEYS: None, MAIN_BEHIND: None, CUT: [], UNAPPROVED: [], ADMISSION: [],
        open_pulls.KEY: None, open_pulls.PLANNED: [], TRACKER: None, OPERATIONS: [], HANDED: [], POSTPONED: [], OPERATION_ANSWERS: [], THEMES: [], THEME_LINKS: [], INSTRUCTED: [], ASKED_FIRST: [], POLICY_ORDER: [], MIXED: [], THEME_MIX: None, THEME_FILES: [], THEME_CLASHES: [], THEME_TOLD: [], DEBTS: [], STOPPING_BUGS: [], PERSON_PLACED: [], SPLIT_PLACES: [], REBUILT: False, INTERRUPTED: [],
    }  # fmt: skip


def issue_name(entry: Mapping[str, Any], number: int) -> str:
    """計画が持つ番号を、人が読む文に書く形。管理先が Redmine ならチケットは `#R<番号>`、計画で流す PR は GitHub の番号なので `#<番号>`（#7145）。
    項目の `name` などの機械が読む値と、知らせのキーには使わない。"""
    kind = entry.get(TRACKER)  # 前の形の計画の途中の周には項目が無い
    return f"{tracker.mark_of(None if number in open_pulls.planned(entry) else kind)}{int(number)}"


def drop_row(entry: dict[str, Any], key: str, number: int) -> None:
    """項目 `key` の行のうち、Issue `number` のものを外す。"""
    entry[key] = [row for row in entry[key] if row["issue"] != number]


def drop_rows(entry: dict[str, Any], key: str, numbers: set[int]) -> None:
    """項目 `key` の行のうち、Issue が `numbers` に入るものを外す。"""
    entry[key] = [row for row in entry[key] if row["issue"] not in numbers]


def drop_number(entry: dict[str, Any], key: str, number: int) -> None:
    """項目 `key` の Issue の番号の並びから、`number` を外す。"""
    entry[key] = [n for n in entry[key] if n != number]


def drop_numbers(entry: dict[str, Any], key: str, numbers: set[int]) -> None:
    """項目 `key` の Issue の番号の並びから、`numbers` に入るものを外す。"""
    entry[key] = [n for n in entry[key] if n not in numbers]


def replace_row(entry: dict[str, Any], key: str, row: dict[str, Any]) -> None:
    """項目 `key` の最後に `row` を置く（同じ Issue の前の行は外す）。"""
    drop_row(entry, key, row["issue"])
    entry[key].append(row)


def release_row(level: str, state: str, reason: Optional[str] = None, **more: Any) -> dict[str, Any]:
    """起動した版上げの項目の値。`reason` は失敗の理由か人への質問。承認待ちなら `approval` に承認の材料を添える。"""
    return {"level": level, "state": state, "reason": reason, **more}


def release_state(entry: Mapping[str, Any]) -> Optional[str]:
    """起動した版上げの状態。無ければ None。"""
    run = entry.get(RELEASE_RUN)  # 前の形の計画の途中の周には項目が無い
    return None if run is None else str(run["state"])


def kept_approval(run: Mapping[str, Any]) -> dict[str, Any]:
    """起動した版上げの項目 `run` が持つ承認（`APPROVED_HEAD`）と、回答した人の名前（`ANSWERED_BY`）。承認していなければ空（#7740）。"""
    return {k: run[k] for k in (APPROVED_HEAD, ANSWERED_BY) if k in run} if APPROVED_HEAD in run else {}


def by_option(by: Optional[str]) -> list[str]:
    """`ndf run` へ渡す、回答した人の名前の引数。名前が無ければ空。"""
    return [f"{BY_OPTION}={by}"] if by else []


def without_names(plan: Mapping[str, Any]) -> dict[str, Any]:
    """計画の項目の写しから、承認・却下に回答した人の名前を除く。判断の AI が Issue に書く文へ、名前を入れさせない（#8248）。"""

    def unnamed(row: Mapping[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in row.items() if k != ANSWERED_BY}

    singles = {k: unnamed(plan[k]) for k in (RELEASE_RUN, RELEASE_STOP) if plan.get(k) is not None}
    given = plan.get(ANSWERS)  # 前の形の計画には無い
    return {**plan, **singles, ANSWERS: given and [unnamed(a) for a in given]}


def failed_pulls(reason: str) -> list[int]:
    """失敗した版上げの理由 `reason` が挙げた PR の番号（出た順・重なりなし。#6384）。"""
    return list(dict.fromkeys(int(n) for n in _REASON_PULL.findall(reason)))


def locked_issues(entry: Mapping[str, Any]) -> set[int]:
    """他のマシンが流している Issue。"""
    return {lk["issue"] for lk in entry["locked"]}


def owned_issues(entry: Mapping[str, Any]) -> set[int]:
    """ほかの計画が受け持つ Issue（#7877）。"""
    return {row["issue"] for row in entry[OWNED]} if OWNED in entry else set()  # 前の形の計画の途中の周には項目が無い


def taken_elsewhere(entry: Mapping[str, Any]) -> set[int]:
    """ほかの計画が受け持つか流しているので、この計画が進めない Issue。"""
    return locked_issues(entry) | owned_issues(entry)


def may_ask(entry: Mapping[str, Any], number: int) -> bool:
    """Issue `number` について人へ聞いて・頼んでよいか: この計画が受け持つもの（`owned.take_asked`。#7902）。"""
    return OWNED_HERE not in entry or number in entry[OWNED_HERE]  # 受け持ちをまだ読んでいない計画には項目が無い


def repeated_issues(entry: Mapping[str, Any]) -> set[int]:
    """流すのをやめた種類で止まった Issue。"""
    return {n for r in entry[REPEATED] for n in r["issues"]}


def waiting_issues(entry: Mapping[str, Any]) -> set[int]:
    """本文の `## 着手の条件` が揃うのを待つ Issue（#6154）。"""
    return {w["issue"] for w in entry[WAITS]}


def open_asks(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """人に問う質問（`asks`）のうち、本文の `## 着手の条件` が揃うのを待つ Issue を除いたもの。条件待ちの Issue は人の作業待ち・
    条件待ちとして出し、判断の AI が問うと返しても asking にしない（#6423）。この計画が受け持たない Issue も除く（#7877・#7902）。`ndf ask` の質問へ引き継ぐ途中のものは残す（#7639）。"""
    waiting = waiting_issues(entry)
    return [a for a in entry["asks"] if may_ask(entry, a["issue"]) and (a["issue"] not in waiting or a.get(HANDING_OVER))]


def handing_over(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`ndf ask` の質問へ引き継ぐ途中の、人に問う質問。引き継いだ質問が人へ出るまで、
    判断が挟まっても消さない（`referee.hand_over_asks`。#7639）。"""
    return [a for a in entry["asks"] if a.get(HANDING_OVER)]


def person_held(entry: Mapping[str, Any]) -> set[int]:
    """人が保留した Issue（#6986）。"""
    return {row["issue"] for row in entry[PERSON_HOLDS]} if PERSON_HOLDS in entry else set()  # 前の形の計画の途中の周には項目が無い


def verifying_issues(entry: Mapping[str, Any]) -> set[int]:
    """partial で終わった確かめ待ちの Issue。"""
    return {v["issue"] for v in entry[VERIFYING]}


def handed_issues(entry: Mapping[str, Any]) -> list[int]:
    """オーガナイザーへ渡している運用の Issue（#7175）。前の形の計画の途中の周には項目が無いので空。"""
    return [row["issue"] for row in entry[HANDED]] if HANDED in entry else []


def held_here(entry: Mapping[str, Any]) -> list[int]:
    """このマシンの計画が持つ Issue。"""
    asked = [*entry["asks"], *entry[APPROVALS], *entry[ANSWERS]]  # 承認を待つ・回答を渡す前の Issue も、このマシンが流し直す
    rows = [*entry["stuck"], *asked]
    others = [*handed_issues(entry), *sorted(unapproved_issues(entry))]
    return [*entry["running"], *entry[AGAIN], *(r["issue"] for r in rows), *others, *entry["queue"]]


def unapproved_issues(entry: Mapping[str, Any]) -> set[int]:
    """Issue の承認が無いために止まり、承認を待つ Issue（#7680）。前の形の計画の途中の周には項目が無いので空。"""
    return {row["issue"] for row in entry[UNAPPROVED]} if UNAPPROVED in entry else set()


def waiting_checks(entry: Mapping[str, Any]) -> set[int]:
    """題と本文の確かめか承認が済むまで流さない Issue（却下したものを含む。#7597）。前の形の計画の途中の周には項目が無いので空。"""
    return {row["issue"] for row in entry[ADMISSION]} if ADMISSION in entry else set()


def chosen_checks(entry: Mapping[str, Any]) -> set[int]:
    """`waiting_checks` のうち、流すと選ばれた後に待っているもの。"""
    return {row["issue"] for row in entry[ADMISSION] if row[CHOSEN]} if ADMISSION in entry else set()


def escalated_rows(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """レフェリーがオーガナイザーへ上げたもの（#6488）。前の形の計画には項目が無いので空。"""
    return list(entry[ESCALATED]) if ESCALATED in entry else []


def escalated_stops(entry: Mapping[str, Any]) -> set[int]:
    """直らずにオーガナイザーへ上げた止まりの Issue。"""
    return {e["issue"] for e in escalated_rows(entry) if e["kind"] == STUCK_KIND}


def shown_issues(entry: Mapping[str, Any]) -> list[int]:
    """`--status` に出る Issue（題を読むもの）。"""
    others = [*verifying_issues(entry), *sorted(taken_elsewhere(entry)), *repeated_issues(entry), *waiting_issues(entry)]
    others += [e["issue"] for e in escalated_rows(entry)]
    others += [h["issue"] for h in (entry[HOLDS] if HOLDS in entry else [])]  # 前の形の計画には項目が無い
    others += sorted(person_held(entry))
    return list(dict.fromkeys([*held_here(entry), *entry["blocked"], *others]))


def requeue_unblocked(entry: dict[str, Any]) -> None:
    """blocked by がすべて閉じた Issue を、判断を待たずにキューの先頭へ戻す（#6068）。"""
    waiting, blocked = entry.setdefault(UNBLOCK, []), set(entry["blocked"])  # 前の形の計画の途中の周には項目が無い
    freed = [n for n in waiting if n not in blocked]
    if not freed:
        return
    entry[UNBLOCK] = [n for n in waiting if n in blocked]
    entry["stuck"] = [s for s in entry["stuck"] if s["issue"] not in freed]
    held = {*held_here(entry), *repeated_issues(entry), *verifying_issues(entry), *waiting_issues(entry)}
    entry["queue"] = [*(n for n in freed if n not in held), *entry["queue"]]


def own_names(entries: Mapping[str, Any]) -> frozenset[str]:
    """このマシンの計画のリポジトリの名前。名前を読めていないリポジトリは含めない。"""
    return frozenset(e["name"] for e in entries.values() if e["name"])


def fix_of(entry: Mapping[str, Any]) -> Optional[int]:
    """デフォルトブランチを直す Issue の番号。CI が通っている・まだ起票できていなければ None。"""
    return None if entry[BASE_RED] is None else entry[BASE_RED]["issue"]


def debt_issues(entry: Mapping[str, Any]) -> set[int]:
    """計画が起票した、開いているリファクタリングの Issue（#7254）。"""
    return {row["issue"] for row in entry[DEBTS]} if DEBTS in entry else set()  # 前の形の計画の途中の周には項目が無い


def named_in_plan(entry: Mapping[str, Any]) -> set[int]:
    """人が要望で名指しして流すと決めた Issue のうち、計画に残るもの。"""
    return set(entry[NAMED]) if NAMED in entry else set()  # 前の形の計画の途中の周には項目が無い


def urgent_issues(entry: Mapping[str, Any]) -> set[int]:
    """人が急ぎと指定した Issue（#6820）と、リリースを止めている変更要求の直しの Issue（#7280）。"""
    urgent = set(entry[URGENT]) if URGENT in entry else set()  # 前の形の計画の途中の周には項目が無い
    return urgent | release_fixes(entry)


def release_changes(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """リリースの承認で付いた変更要求のうち、直しを待っているものの行。無ければ空。"""
    stop = entry.get(RELEASE_STOP)  # 前の形の計画の途中の周には項目が無い
    return stop[FIXES] if stop is not None and FIXES in stop else []


def release_fixes(entry: Mapping[str, Any]) -> set[int]:
    """リリースを止めている変更要求の、起票した直しの Issue。"""
    return {f[FILED] for f in release_changes(entry) if f[FILED] is not None}


def outside_scope(entry: Mapping[str, Any], numbers: Collection[int]) -> set[int]:
    """`numbers` のうち、流してよい範囲の外の Issue。人が範囲を決めておらず、担当者でも対象の抽出条件でもサブリポジトリの必要な理由でも絞っていなければ空。

    デフォルトブランチを直す Issue は、ほかの Issue のマージを止めているので、範囲に関わらず流す。
    人が要望で名指しした Issue は、人の明示の指示なので範囲に入れる（#6134）。計画で流すと決めた PR も入れる（#7119）。
    リリースを止めている変更要求の直しの Issue も、人の指示なので入れる（#7280）。
    題と本文の確かめか承認を待つ Issue（`waiting_checks`）は、絞りにも名指しにも関わらず外に置く（#7597）。"""
    gated = set(numbers) & waiting_checks(entry)
    if not narrowed(entry):
        return gated
    inside = {*entry[INSIDE], *named_in_plan(entry), fix_of(entry), *verify_filed(entry), *open_pulls.planned(entry)}
    return set(numbers) - inside - release_fixes(entry) | gated


def verify_filed(entry: Mapping[str, Any]) -> set[int]:
    """キューで待機する確かめの Issue（計画が起票したので、流してよい範囲に関わらず流す。#6624）。"""
    got = entry.get(VERIFY)  # 前の形の計画の途中の周には項目が無い
    return {run["issue"] for run in got["runs"] if run["state"] == VERIFY_FILED} if got else set()


def verify_issues(entry: Mapping[str, Any]) -> set[int]:
    """計画が持つ確かめの Issue（流すのを待つ・流している・待つステップで止めている。#7188）。"""
    got = entry.get(VERIFY)  # 前の形の計画の途中の周には項目が無い
    return {run["issue"] for run in got["runs"]} if got else set()


def put_fix_first(entry: dict[str, Any]) -> None:
    """直す Issue をキューの先頭に 1 件だけ置く（流しているなら置かない）。
    同じコミットの同じ失敗で流し終えた Issue は、流し直しても変わらないので置かない（判断がキューへ入れれば流す。#6099）。"""
    fix = fix_of(entry)
    if fix is None or entry[BASE_RED].get(FIX_ENDED):
        return
    rest = [n for n in entry["queue"] if n != fix]
    entry["queue"] = rest if fix in entry["running"] else [fix, *rest]


def stocktaking(entry: Mapping[str, Any]) -> bool:
    """棚卸しを流しているか（#6439）。"""
    run = entry.get(STOCKTAKE_RUN)  # 前の形の計画の途中の周には項目が無い
    return run is not None and run["state"] == RUNNING


def discovering(entry: Mapping[str, Any]) -> bool:
    """課題発見か、同じスロットを使う Vision への提案の回を流しているか（#6576・#7961）。"""
    run = entry.get(DISCOVER_RUN)  # 前の形の計画の途中の周には項目が無い
    return run is not None and run["state"] == RUNNING


def proposing(entry: Mapping[str, Any]) -> bool:
    """流しているのが、課題発見でなく Vision への提案の回か（#7961）。"""
    return discovering(entry) and ASPECT in entry[DISCOVER_RUN]


def verifying(entry: Mapping[str, Any]) -> int:
    """AI のステップを流している `ndf verify` の数（#6386）。待つステップで止めているものは数えない。"""
    got = entry.get(VERIFY)  # 前の形の計画の途中の周には項目が無い
    return 0 if not got else sum(1 for run in got["runs"] if run["state"] == RUNNING)


def ci_waiting(state: Mapping[str, Any]) -> int:
    """マージを待つ間スロットを返している `ndf run` の数（#6641）。"""
    return sum(len(e[CI_WAITING]) for e in state["repos"].values() if CI_WAITING in e)  # 前の形の計画の途中の周には項目が無い


def run_slot(entry: Mapping[str, Any], number: int) -> str:
    """流している `ndf run` の Issue `number` のスロットの状態（`queue_slot` の値。#6766）。流し直しを待つ続き（`AGAIN`）は持たず、
    スロットを返したものは求めているか（`SLOT_WANTED`）で分け、ほかは使っている。計画の前の形で項目の無い `entry` は渡さない（`new_entry` で補う）。"""
    if number in entry[AGAIN]:
        return queue_slot.NONE
    if number in entry[SLOT_WANTED]:
        return queue_slot.WANTED
    return queue_slot.FREED if number in entry[CI_WAITING] else queue_slot.HELD


def slots_used(state: Mapping[str, Any]) -> int:
    """スロットを使っている数。流しているもの（`in_flight`）から、スロットを返してマージを待つ `ndf run` を除く（#6641）。"""
    return in_flight(state) - ci_waiting(state)


def in_flight(state: Mapping[str, Any]) -> int:
    """流している `ndf run` の数（続きを待つものは数えない）。流している棚卸しも AI を呼ぶので 1 本に数える（#6439）。
    AI のステップを流している `ndf verify` も 1 本ずつ数える（#6386）。流している課題発見も 1 本に数える（#6576）。"""
    return sum(len(e["running"]) - len(e[AGAIN]) + stocktaking(e) + verifying(e) + discovering(e) for e in state["repos"].values())


def tried(prev: Optional[Mapping[str, Any]], error: Optional[str], version: Optional[str]) -> dict[str, Any]:
    """終わった回の記録に足す、バージョンと続けて失敗した回数。`prev` は前の回の記録。前のバージョンの失敗は数えない（#6633）。"""
    if error is None:
        return {LAST_VERSION: version, FAILED_TIMES: 0}
    kept = int(prev[FAILED_TIMES]) if prev is not None and prev["error"] is not None and _same_version(prev, version) else 0
    return {LAST_VERSION: version, FAILED_TIMES: kept + 1}


def _same_version(last: Mapping[str, Any], version: Optional[str]) -> bool:
    """記録が今のバージョンで書かれたか。#6633 の前の形（バージョンと回数を持たない）は前のバージョンと同じに扱う。"""
    return LAST_VERSION in last and last[LAST_VERSION] == version


def last_result(last: Mapping[str, Any], version: Optional[str]) -> Optional[str]:
    """最後に終わった回の `--status` の結果: 終わった（done）・流し直す（`RETRYING`）・続けて `RETRY_LIMIT` 回失敗した（stuck）。
    前のバージョンで起きた失敗（バージョンを持たない記録を含む）は出さない（None）。"""
    if last["error"] is None:
        return "done"
    if not _same_version(last, version):
        return None
    return "stuck" if int(last[FAILED_TIMES]) >= RETRY_LIMIT else RETRYING


def retry_text(last: Mapping[str, Any], when: str, said: str) -> str:
    """流し直す回の理由: いつ流し直すか・続けて失敗した回数・止まりにする回数・失敗の 1 文。"""
    return f"{when}流し直す（続けて {int(last[FAILED_TIMES])} 回失敗。{RETRY_LIMIT} 回続くと止まりにする）: {said}"
