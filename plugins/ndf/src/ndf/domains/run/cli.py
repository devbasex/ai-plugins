"""サブコマンド `ndf run`: Issue の番号を渡すと、実装からマージ・Issue のクローズまでを進める。

    ndf run <Issue の番号>... [--concurrency <数>] [--account <名前>] [--release <patch|minor|major> [--commit <コミット> | --hotfix <PR の番号>...]] [--approve | --reject <理由>]
    ndf run --report [<Issue の番号>...]
    ndf run --status [<Issue の番号>...]
    ndf run <Issue の番号>... --detach   # 会話と分離した tmux のセッションの中で動かし、すぐに戻る（#5855）
    ndf run --stop <Issue の番号>...      # 流している Issue を止める（#5874）
    ndf run --stop --now <Issue の番号>...  # 工程の境目を待たずに止める（緊急停止。#6425）
    ndf run --fix <ブランチ> --body-file <経緯のファイル> [--title <題>]   # 起票せずに即時修正の PR を出して流す（#6393）
    ndf run <PR の番号>... --pull   # 人か bot が出した開いている PR を、即時修正と同じ工程で流す（#7119）
    ndf run <PR の番号> --to-issue <理由>  # 即時修正の条件を外れた PR を Issue へ切り替える（#6393）
    ndf run --rebuild   # 壊れて退避した実行の記録を、次の ndf run が GitHub の今の状態から作り直せるようにする（#8064）
    ndf run <Issue の番号>... --restart   # 止まった実行の作業場所・ブランチ・PR を片付けて最初の工程から流す（#6481）

AI は起動するたびに中継のアカウントの登録簿から起動先を選び直し、利用上限に当たれば替え先で実行し直す（`--account` で明示の名前を先に置く。#5857）。
始めに Issue ごとにモードを決め、その工程の定義で進める（初期開発のフェーズなら prototype、ほかは AI が hotfix・light・standard・strict から選ぶ）。
途中で止まっても落ちても、同じコマンドをもう一度実行すれば続きから進む（記録は耐久ワークフロー。`record`）。
AI が満たせなかった受け入れ条件を返すと、PR はマージしても Issue は閉じず、結果の `items` は `partial` で残りを `unmet` に出す（#5834）。
承認の工程（承認が必要なリポジトリの本番へのマージの承認）では止まり、結果の `items` の `approval` に
何を承認するかと読む材料を返す。利用者が回答した後にだけ `--approve`（却下なら `--reject <理由>`）を添えて実行し直すと、回答を記録に残して続きから進む。
承認を版上げの PR で取る設定（`approval.target: release_pr`）では、Issue の PR でなく版上げの PR のマージの前に承認で止まり、材料を結果の `metrics.release.approval` に返す。
利用者が承認した後にだけ、Issue の番号を省いた `--release <幅> --approve` で続きから進む（#5851）。
版上げの PR を作らないリポジトリでは、`--commit` で出すコミットを渡せる。省けば必須のチェックがすべて通った最も新しいコミットを選ぶ（#7020）。
stable と dev のチャンネルを持つリポジトリ（`release.version_form: channels`）では、日数がたって重い不具合の無いコミットを stable の候補に選び、必ず承認で止まる。`--release patch --hotfix <PR の番号>...` は、本番ブランチに入った直しだけを前の stable に足して、日数を待たずに出す（#7451）。
途中の進みは標準エラーに 1 行ずつ、結果は最後に結果 JSON で出す。
ブランチ戦略の設定が `merge.actor: human` なら人のマージを、`approval.via: review` なら GitHub のレビューの承認を待って止まり（材料の `on_github`）、済んだ後の実行が続きから進む（#6011）。
始めに、段階（`phase`）の無い作り始めのリポジトリには `initial` を書く（`project.phase_start`。書いたか見送ったかは `warnings`。#7756）。
始めに毎回、マージ・クローズの後に残ったブランチ・worktree・退避先を片付ける（`ndf worktree sweep` と同じ。残して知らせるものは `warnings`）。
続けて、期間を過ぎて終わった Issue の記録を退避して消し、終わった実行の途中の状態の写しを消す（`retention`。`--report` の値は変わらない。#5889・#7851）。
`--report` は何も進めず、書き込みの排他を取らずに記録から Issue ごとの着手からマージまでの時間・工程ごとの時間・時間の内訳（AI の作業・検査・CI の待ち・merge queue・人の回答の待ち・止まり）・費用・直した回数・止まりから再開までの時間と、バージョンごとの集計・止めた実行の費用と、手戻り率（マージした PR のうち原因の PR を書いたものの割合）と、PR を出してからマージまでの時間・取り消した PR の数と割合（既定ブランチの履歴の revert。#6824）を集計して出す（端末なら表）。
週ごとに、着手からマージまでの中央値・費用・手戻り率を前の週と比べた差も出す（`by_week`。AI を使わない。#6304）。
フィーチャートグルの On と Off ごとの集計も出す（`by_feature`。#6709）。
`--status` は何も進めず、AI も呼ばず、書き込みの排他も取らずに、記録から Issue ごとの進み具合（状態・今の工程・停止理由・PR・費用・時刻）を出す。流している途中に別のプロセスから打てる（#5864）。
Issue を 1 件だけ指すと、工程ごとの経過（状態・始まり・秒・やり直した回数）と失敗した工程の出力の末尾も `step_progress` に添える（#5999）。
`--detach` で動かしている Issue には、tmux のサーバー・セッションの名前と、つなぐコマンドを `tmux` に添える。
止まりの記録（`stops`。ログインが無い・利用上限・端末の入力待ち・起動し直しの上限）のある Issue には、種類の値つきで `stop` に添える。
Issue の記録が無い（始める前に止まった）Issue も、止まりの記録があれば `stopped` の行で出す（#5875）。
同時に流す数のスロットが空かずにまだ始めていない Issue は、待機の記録（`queued`）から `queued` の行で並び順（`position`）付きで出す（#6343）。
Issue の番号を省けば、版上げ（`--release`）の行も、ステップ・PR・始めた時刻を付けて出す（`release_progress`。#7043）。
`--detach` は、打つごとに専用の tmux のサーバーを起動し、その中のシェルの繰り返しで同じ引数の `ndf run` を動かして、すぐに戻る（`detach`）。
承認の回答（`--approve`・`--reject`）は最初の 1 回だけに付け、起動し直しには付けない（次の承認を人が読まずに通さない。#5876）。
別のプロセスが進めている Issue（記録が進行中で、進めていたプロセスが動いている）は進めず、止まりとして返す。
工程を始める Issue にはマシン間のロック（`lock`。git ref `refs/ndf/lock/<番号>`）を掛け、他のマシンが流している Issue は進めず、
その理由で止まりとして返す。期限の切れたロックは取り直し、push 済みのブランチがあればそこから続ける。done・partial で外し、止まった
Issue は掛けたままにする（#5926）。ロックを取った後に Issue が閉じていれば、流さずにロックを外して `skipped_closed` で返す（#5979）。
運用の Issue（ラベル `ndf: operation`）は、コードを書かず、オーガナイザーが進めることを理由に書いて止まりとして返す（`operation`。#7174）。
担当者に関わらず流す。ロックを取った後、担当者がいなければ本人を付け、ほかの人の担当なら担当者を変えずにそのことを標準エラーへ出す
（`assignees`。`--detach` では結果の `warnings` にも出す）。付けられなくても理由を知らせて流す（#7115）。
記録が done でも Issue が開いていれば、記録を始めからに戻し、新しい実行として最初の工程から流す（#6099）。
工程の境目で NDF の導入に新しいバージョンがあれば、新しい工程を始めずに止まり、終了コードの表の `relaunch` で終わる（#5856）。
結果は `stopped`（`cause.kind` が `relaunch`）で、バージョンと新しい `bin/ndf` を `metrics.relaunch` に返す。`--detach` の繰り返しは
その `bin/ndf` で同じ引数で起動し直し、外から直接打った `ndf run` では、起動し直すかを呼んだ側が決める。
`--stop` は、別のプロセスが流している Issue に止める求めを書いてその子の組を止め、流している側が止まりを記録するのを待って返す（`stop`・`halt`）。
止めた Issue の記録は `stopped_by_user` で、同じプロセスのほかの Issue は続く。`--detach` のセッションからは番号を外し、Issue が残らなければ閉じる。
動いていない番号には何もせず、items の `result` の `not_running` で知らせる。同じ番号でもう一度実行すると、止まった工程から続く。
待ちの上限までに工程の境目に来ない（固まった）プロセスは、流す Issue がすべて止める番号なら終わらせ、items の `result` の `lost` で知らせる（#6424）。
`--now` を添えると、工程の境目を待たずに、流している `ndf run` のプロセスと子（AI・検査・gh）を SIGTERM から決まった秒の後の SIGKILL まで
止める（緊急停止。`stop.stop_now`）。同じ番号でもう一度実行すると、途中の工程の記録を捨てて止めた工程の頭からやり直す。作業場所の変更は残す。
`--status` は緊急停止で止めた Issue を `stopped_by_user` で出し、`stop`（`kind` が `emergency_stop`）に止めた工程を添える。
`--fix` は、会話が直してコミットしたブランチを push して PR を出し、PR の番号で記録を作って検査・CI・マージ・片付けまで流す（`quickfix`）。
PR の本文（`--body-file`）に経緯の見出しが揃わない・再発を防ぐテストも再現手順も無ければ、PR を出さずに `precondition` で止まる。
`--pull` は、人か bot が出した開いている PR の番号で記録を作り、同じ工程で流す（`quickfix.take_pull`。#7119）。
続き・承認の回答・`--status`・`--stop` は、PR の番号を Issue の番号の代わりに渡す。`--to-issue` は PR の経緯を写して起票し、直しのコミットを
Issue の作業ブランチへ引き継いで PR を閉じる。
止まった Issue に `--reject <理由>` を添えると、承認を待っていなくても、理由を渡して実装の工程からやり直す。続きから始める Issue の本文が、
前の実装の工程の後に人の手で変わっていれば、止まった工程でなく実装の工程から流す（`ndf supervisor` と `ndf run` が足す章は数えない。#6252）。
流している間も、PR を出す直前とマージの直前に本文を読み直し、人の手で変わっていれば実装の工程へ戻る。流し始めた後に `## 着手の条件` へ
満たされていない `human:`・`decide:` の行が足されていれば、PR を出さず（マージせず）に止まる（`claims.recheck_body`。#6544）。
`--restart` は、止まった実行の開いた PR を閉じ、作業場所とブランチ（手元とリモート）を消し、記録を使用量だけ引き継いで始めからに戻して、
最初の工程から流す（`restart`）。動いている実行・PR がマージ済みの実行には断り、理由を止まりで返す。片付けたものは items の `restarted` に並べ、
Issue の `## 進行` に 1 行残す。`--detach` の起動し直しには付けない（承認の回答と同じく最初の 1 回だけ。#6481）。
"""

from __future__ import annotations

import argparse
import functools
import os
from pathlib import Path
from typing import Optional

from ndf import cli, identity
from ndf.adapters import git, github
from ndf.contracts import result
from ndf.core import durable_locks, places, tracker
from ndf.domains.ask import reflect
from ndf.domains.project import phase_start
from ndf.domains.run import (
    answered,
    advance,
    assignees,
    detach,
    discovered,
    flow,
    halt,
    issue_admission,
    login,
    outcome,
    quickfix,
    rebuild,
    record,
    release_progress,
    report,
    retention,
    reverts,
    run_signal,
    spend,
    status_signal,
    stop,
    stops,
    trackers,
)
from ndf.domains.run.outside import Failed
from ndf.domains.worktree import sweep

TOOL = cli.tool_of(__name__)


def _add_pull_options(p: argparse.ArgumentParser) -> None:
    """Issue の無い PR（即時修正と、人か bot が出した PR）の引数を足す。"""
    p.add_argument(
        "--fix", metavar="ブランチ",
        help="起票せずに即時修正する。直しをコミットしたブランチを push して PR を出し、PR の番号で検査・CI・マージ・片付けまで進める",
    )  # fmt: skip
    p.add_argument("--body-file", metavar="ファイル", help="--fix の PR の本文（経緯: 何が起きたか・原因・確かめたこと）")
    p.add_argument("--title", metavar="題", help="--fix の PR の題。省けばブランチの最後のコミットの題")
    p.add_argument(
        "--pull", action="store_true",
        help="人か bot が出した開いている PR（番号を Issue の代わりに渡す）を、即時修正と同じ検査・CI・承認・マージ・片付けで流す。題と本文は変えない",
    )  # fmt: skip
    p.add_argument(
        "--to-issue", metavar="理由",
        help="即時修正の条件を外れた PR（番号を 1 つ渡す）を、経緯と直しのコミットを引き継いで Issue へ切り替える",
    )  # fmt: skip


def _add_unlisted_options(p: argparse.ArgumentParser) -> None:
    """NDF が子プロセスで打つオプション。人は打たない。"""
    # --detach の tmux の中の繰り返しが、繰り返しのマーカーのファイルを添えて打つ
    p.add_argument("--detached", metavar="マーカー", help=argparse.SUPPRESS)
    # `ndf ask answer` が、Issue の承認の質問への回答から証跡を書くために、子プロセスで打つ（#7643）
    p.add_argument(reflect.RECORD_OPTION, metavar="質問の ID", help=argparse.SUPPRESS)


def _add_record_options(p: argparse.ArgumentParser) -> None:
    """記録を新しく始める引数。Issue 1 件の `--restart` と、壊れた実行の記録の全体の `--rebuild`。"""
    p.add_argument(
        "--restart", action="store_true",
        help="止まった実行の開いた PR を閉じ、作業場所とブランチを消し、記録を新しく始めて最初の工程から流す。動いている実行と PR がマージ済みの実行には断る",
    )  # fmt: skip
    p.add_argument(
        "--rebuild", action="store_true",
        help="壊れて退避した実行の記録を、次の ndf run が GitHub の今の状態から作り直せるようにする。ndf run と ndf supervisor をすべて止めてから打つ",
    )  # fmt: skip


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"ndf {TOOL}", description="Issue の番号を渡すと、実装からマージまでを進める。もう一度実行すると続きから進む"
    )
    p.add_argument(
        "issues", type=tracker.issue_number, nargs="*", help="Issue の番号。Redmine のチケットは #R番号・redmine#番号・R#番号 でもよい"
    )
    p.add_argument("--concurrency", type=int, help="同時に進める Issue の数。省けば工程の定義の concurrency")
    p.add_argument("--account", metavar="名前", help="AI を起動する中継の登録済みアカウント。省けば起動ごとに登録簿から選ぶ")
    p.add_argument(
        "--release",
        choices=["patch", "minor", "major"],
        help="すべての Issue が終わったら、この幅でバージョンを上げて出す。Issue を省けばリリースだけを行う",
    )
    p.add_argument(
        "--commit",
        metavar="コミット",
        help="--release で出すコミット（版上げの PR を作らない形だけ）。省けば、必須のチェックがすべて通った最も新しいコミットを選ぶ",
    )
    p.add_argument(
        "--hotfix", type=int, nargs="+", metavar="PR", default=[],
        help="--release patch で急ぎの直しとして stable へ出す、本番ブランチに入った PR の番号（stable と dev のチャンネルを持つ形だけ）。前の stable に、この PR の変更だけを写して出す",
    )  # fmt: skip
    answer = p.add_mutually_exclusive_group()
    answer.add_argument(
        "--approve", action="store_true",
        help="承認を待つ Issue（Issue を省いて --release と添えれば版上げの PR）を承認して続きから進む。利用者が回答した後にだけ打つ",
    )  # fmt: skip
    answer.add_argument(
        "--reject",
        metavar="理由",
        help="承認を待つ Issue を却下し、理由を渡して実装からやり直す（hotfix・light は止まる）。止まった Issue なら承認を待っていなくても実装からやり直す",
    )
    p.add_argument(answered.BY_OPTION, metavar="名前", help="--approve・--reject に回答した人の名前。実行の記録と結果に出す")
    p.add_argument("--report", action="store_true", help="何も進めず、記録から Issue ごとの時間と費用を集計して出す。Issue を省けば全件")
    p.add_argument(
        "--status", action="store_true",
        help="何も進めず、記録から Issue ごとの進み具合を出す。流している途中に別のプロセスから打てる。Issue を省けば全件。1 件だけ渡すと工程ごとの経過と失敗した出力の末尾も出す",
    )  # fmt: skip
    p.add_argument(
        "--stop", action="store_true",
        help="別のプロセスが流している Issue の AI・検査・起動し直しを止める。同じ番号でもう一度実行すると止まった工程から続く",
    )  # fmt: skip
    p.add_argument(
        "--now", action="store_true",
        help="--stop を工程の境目を待たずに行う（緊急停止）。ndf run のプロセスと子を止め、同じ番号でもう一度実行すると止めた工程の頭からやり直す",
    )  # fmt: skip
    p.add_argument(
        "--reason", metavar="理由",
        help="--stop で止める理由。止まりの記録に残す。待っている Issue を #番号 で挙げると、すべて閉じたときに ndf supervisor が流し直しをオーガナイザーに頼む",
    )  # fmt: skip
    _add_pull_options(p)
    _add_record_options(p)
    p.add_argument("--detach", action="store_true", help="会話と分離した tmux のセッションの中で動かし、すぐに戻る。tmux が必要")
    _add_unlisted_options(p)
    return p


def _sweep(main: Path) -> list[str]:
    """マージ・クローズの後に残ったものを片付け、消さずに残したものを知らせる文を返す。片付けに失敗しても Issue は進める。"""
    try:
        in_use = functools.partial(report.branch_in_use, places.resolve("ndf-run", main), main=main)
        hub = github.GitHub(git.Git(main).remote_repo(), github.client())
        rec = sweep.sweep(main, hub, in_use, Path.cwd(), closed=trackers.closed_tickets(main, lambda: hub))
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、Issue の作業は止めずに知らせる
        return [advance.say(f"片付けに失敗した: {exc}")]
    advance.say(f"片付け: {len(rec.items)} 件（消さずに知らせるものは結果の warnings）")
    return sweep.kept_notes(rec)


def _prune(main: Path) -> list[str]:
    """期間を過ぎた続ける会話の会話の記録を消し、期間を過ぎた Issue の記録を退避して消し、終わった実行の途中の写しを消す（`retention`）。失敗しても Issue は進め、知らせる文を返す。"""
    try:
        folder = places.prepare("ndf-run", main)
        dropped = retention.drop_talks(folder)  # 退避すると会話の記録を指す記録が読めなくなるので、先に消す（#6565）
        gone = retention.prune(folder, keep=dropped.failed)  # 会話の記録を消せなかった Issue は退避しない（#6623）
        copies = retention.drop_copies(folder)
    except Exception as exc:  # noqa: BLE001 ファイル: 記録の DB のどの失敗でも、Issue の作業は止めずに知らせる
        return [advance.say(f"記録の片付けに失敗した: {exc}")]
    notes = []
    if dropped.failed:
        sample = "、".join(f"{record.shown_number(folder, n)}: {why}" for n, why in sorted(dropped.failed.items())[:5])
        notes.append(advance.say(f"{len(dropped.failed)} 件の Issue の会話の記録を消せず、退避を見送った（{sample}）"))
    if dropped.paths:
        advance.say(f"期間を過ぎた {len(dropped.paths)} 件の会話の記録を消した")
    if gone:
        advance.say(f"期間を過ぎた {len(gone)} 件の Issue の記録を退避した")
    if copies:
        advance.say(f"終わった {copies} 件の実行の途中の状態の写しを消した")
    return notes


def _report(numbers: list[int], main: Path) -> int:
    items, warnings = reverts.marked(outcome.recorded_rows(places.prepare("ndf-run", main), numbers), main)
    metrics = {
        "repo": _report_repo(main),
        **report.medians(items),
        **report.resume_medians(items),
        **report.time_and_stop_sums(items),
        "issues": len(items),
        **spend.total(items),
        "by_version": report.per_version(items),
        "by_step": report.per_step(items, ("step",)),
        "by_version_step": report.per_step(items, ("version", "step")),
        "by_week": report.per_week(items),
        "by_arm": report.per_arm(items),
        "by_feature": report.per_feature(items),
    }
    counts, unread = _discovered(main)
    warnings += unread
    if counts is not None:
        metrics["discovered"] = counts
    summary = f"{len(items)} 件の Issue の時間の内訳と使用量と手戻り率と取り消しを集計した"
    got = result.result(TOOL, result.OK, summary, items=items, metrics=metrics, warnings=warnings)
    return result.emit(got, columns=report.COLUMNS)


def _report_repo(main: Path) -> Optional[str]:
    """集計したリポジトリ（`owner/repo`。記録はリポジトリごとに持つので、集計の全体がそのリポジトリの値）。読めなければ None。"""
    try:
        return git.Git(main).remote_repo()
    except git.GitError:  # noqa: NDF401 外部コマンド: リモートの名前を読めなくても集計は出す（名前を空にするだけ）
        return None


def _issues_at(main: Path) -> trackers.Tracker:
    """`main` の Issue の管理先のアダプター。"""
    return trackers.open_tracker(main, lambda: github.GitHub(git.Git(main).remote_repo(), github.client()))


def _discovered(main: Path) -> tuple[Optional[list[dict]], list[str]]:
    """課題発見が起票した Issue（ラベル `ndf: discovered`）の、観点ごとの完了・「やらない」・開いている数と割合（#6602）。
    読めなければ None と知らせる文（ほかの集計は止めない）。"""
    try:
        counts = discovered.read_counts(_issues_at(main))
    except Exception as exc:  # noqa: BLE001 ネットワーク: Issue の管理先のどの失敗でも、記録の集計は出して知らせる
        return None, [f"課題発見が起票した Issue を読めず、観点ごとの数を出さなかった: {exc}"]
    return counts, []  # ラベルは課題発見が Issue にだけ付ける


def _progress(numbers: list[int], main: Path) -> int:
    folder = places.resolve("ndf-run", main)
    one = len(set(numbers)) == 1  # 工程ごとの経過と出力の末尾は、1 件を指したときだけ返す（一覧を重くしない。#5999）
    items = report.progress_rows(folder, numbers, stops.read(folder, numbers), with_steps=one)
    closed, warnings = _closed_issues(main, report.stopped_issues(items))
    items = report.close_settled(items, closed)
    items = detach.with_tmux(folder, os.environ, items)
    metrics = {"status_version": report.STATUS_VERSION, "issues": len(items)}
    summary = f"{len(items)} 件の Issue の進み具合を出した"
    if not numbers and (releases := release_progress.progress_items(folder)):  # 版上げは Issue を持たない（#7043）
        items += releases
        summary += "。版上げの進み具合もある"
    columns = (*report.STATUS_COLUMNS, report.STEP_COLUMN) if one else report.STATUS_COLUMNS
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics, warnings=warnings), columns=columns)


def _closed_issues(main: Path, numbers: list[int]) -> tuple[set[int], list[str]]:
    """Issue `numbers` のうち閉じたものと、読めなかったときの知らせ。読めなければ止まりのまま出す（#6392）。"""
    if not numbers:
        return set(), []
    try:
        return {f["issue"] for f in _issues_at(main).issue_facts(numbers) if f["closed"]}, []
    except Exception as exc:  # noqa: BLE001 ネットワーク: Issue の管理先のどの失敗でも、進み具合は止まりのまま出して知らせる
        return set(), [f"Issue が閉じたかを読めず、止まりのまま出した: {exc}"]


def _stop_issues(numbers: list[int], main: Path, now: bool = False, why: Optional[str] = None) -> int:
    """別のプロセスが流している Issue を止める（`stop`）。`now` なら工程の境目を待たない。動いていない番号には何もせず、結果の items で知らせる。"""
    reason = halt.with_why(halt.NOW_REASON if now else halt.REASON, why)
    items, notes = (stop.stop_now if now else stop.stop_issues)(places.resolve("ndf-run", main), numbers, os.environ, reason)
    done = sum(1 for i in items if i["result"] == halt.USER_STOP)
    summary = f"{len(items)} 件のうち {done} 件を止めた"
    metrics = {"issues": len(items), halt.USER_STOP: done}
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics, warnings=notes))


def _to_issue(number: int, reason: str, main: Path, account: Optional[str]) -> int:
    """即時修正の PR `number` を Issue へ切り替える（`quickfix.to_issue`）。"""
    outside = advance.make_outside(main, account)
    job = flow.Job.open(number, places.prepare("ndf-run", main), main, outside.pulls_as_issues())
    issues = outside.tracker()
    try:
        issue = quickfix.to_issue(job, issues, reason)
    except quickfix.Refused as exc:
        return result.emit(result.stopped(TOOL, "precondition", str(exc)))
    item = {"name": f"#{number}", "result": flow.CLOSED, "issue": issue, "reason": job.data.get("reason")}
    summary = f"即時修正の PR #{number} を Issue {issues.ref(issue)} へ切り替えた。ndf run {issue} で続ける"
    return result.emit(result.result(TOOL, result.OK, summary, items=[item], metrics={"issues": 1}))


def _detach(argv: list[str], numbers: list[int], main: Path, pulls: bool) -> int:
    """会話と分離した専用の tmux のサーバーの中の繰り返しで `ndf run <argv>`（`--detach` を除く）を動かし、すぐに戻る。"""
    missing = detach.tmux_missing(os.environ)
    if missing is not None:
        return result.emit(result.deps_missing(TOOL, missing))
    folder = places.prepare("ndf-run", main)
    # 標準エラーは tmux の中に出るので、ほかの人の担当は、流し始める前にここで知らせる（#7115）。即時修正の番号は PR なので除く
    fixes = {n for n in numbers if pulls or (found := record.read(folder, n)) is not None and quickfix.is_fix(found)}
    notes = assignees.notes_before_run(lambda: _issues_at(main), [n for n in numbers if n not in fixes])
    rest = [a for a in argv if a != "--detach"]
    got = detach.start_detached(rest, numbers, main, folder, os.environ)
    return result.emit(detach.launched_result(TOOL, got, metrics={"issues": len(numbers)}, warnings=notes))


def _inside_detached(args: argparse.Namespace) -> Optional[int]:
    """`--detach` の繰り返しが起動した回: `--stop` でマーカーから外した Issue を進めず、ログインを確かめる。進めてよければ None。"""
    listed = detach.still_listed(Path(args.detached), args.issues)
    if args.issues and not listed:
        return result.emit(result.stopped(TOOL, "incomplete", "--stop で止めた Issue だけが残り、進める Issue が無い"))
    args.issues = listed
    return _login_stop(args.issues, args.account)


def _login_stop(numbers: list[int], wanted: Optional[str]) -> Optional[int]:
    """tmux の中の claude が、AI の起動で使うつもりのアカウント（`--account` の `wanted` か登録簿から選んだもの。登録簿が無ければ
    起動したときの環境）でログインしていなければ、どの Issue も始めずに止まる。していれば None。

    Issue の記録はまだ無く tmux のサーバーも閉じるので、理由は Issue ごとの止まりの記録に残し、`--status` で読めるようにする（#5875）。"""
    problem = login.account_login_problem(os.environ, Path.cwd(), wanted)
    if problem is None:
        return None
    detail = f"どの Issue も始めずに止まった: {problem}"
    folder = places.prepare("ndf-run", places.main_dir(Path.cwd()))
    stops.write(folder, numbers, stops.login_note(identity.claude_config_root(os.environ)), detail)
    return result.emit(result.stopped(TOOL, "precondition", detail))


def main(argv: list[str]) -> int:
    status_signal.register_reader(status_signal.RUN, run_signal.read_run_signal)
    try:
        return _main_body(argv)
    except durable_locks.StoreStopped as exc:
        return result.emit(result.stopped(TOOL, exc.kind, str(exc)))
    finally:
        record.stop_dbos()  # 記録の DB を閉じる（走っている実行が記録を終えるのを待つ）


def _check_target(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """流す対象（Issue の番号・`--release`・`--fix`）と、対象に付ける引数の組み合わせを確かめる。"""
    if args.fix is not None and args.body_file is None:
        parser.error("--fix には PR の本文（経緯）のファイルを --body-file で渡す")
    if not args.issues and args.release is None and args.fix is None:
        parser.error("Issue の番号か --release か --fix を渡す")
    if args.commit is not None and args.release is None:
        parser.error("--commit は --release と一緒に渡す")
    if args.hotfix and (args.release != "patch" or args.issues or args.commit is not None):
        parser.error("--hotfix は --release patch と一緒に渡し、Issue の番号と --commit は渡さない")
    if args.pull and (not args.issues or args.fix is not None):
        parser.error("--pull には PR の番号を渡し、--fix と一緒に渡さない")


def _answer_of(parser: argparse.ArgumentParser, args: argparse.Namespace) -> Optional[answered.Reply]:
    """回答の引数の組み合わせを確かめ、承認の回答（`answered.Reply`）を返す。回答が無ければ None。"""
    answer = answered.Reply(args.approve, args.reject, args.by) if args.approve or args.reject is not None else None
    if args.by is not None and answer is None and args.detached is None:  # --detach の起動し直しは、回答だけを外して渡す
        parser.error("--by は --approve か --reject と一緒に渡す")
    if answer is not None and not args.issues and not (args.approve and args.release is not None):
        parser.error("--reject には Issue の番号を、--approve には Issue の番号か --release を渡す")
    if args.restart and (not args.issues or answer is not None or args.fix is not None):
        parser.error("--restart には Issue の番号を渡し、--approve・--reject・--fix と一緒に渡さない")
    return answer


def _record_approval(main: Path, ident: str) -> int:
    """Issue の承認の質問 `ident` への回答から、証跡を Issue に書く。"""
    try:
        outcome = issue_admission.record_from_cli(_issues_at(main), main, ident)
    except (*trackers.FAILURES, ValueError) as exc:
        return result.emit(result.stopped(TOOL, "precondition", f"質問 {ident} の回答の証跡を書けない: {exc}"))
    return result.emit(result.result(TOOL, result.OK, f"質問 {ident} の回答を扱った（{outcome}）"))


def _check_stop(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """`--stop` と、`--stop` に付ける引数の組み合わせを確かめる。"""
    if args.now and not args.stop:
        parser.error("--now は --stop と一緒に渡す")
    if args.reason is not None and not args.stop:
        parser.error("--reason は --stop と一緒に渡す")
    if args.stop and not args.issues:
        parser.error("--stop には止める Issue の番号を渡す")


def _aside(parser: argparse.ArgumentParser, args: argparse.Namespace) -> Optional[int]:
    """Issue を進めない口（`--status`・`--report`・`--stop` など）なら行って終了コードを返す。どれでもなければ None。"""
    if args.rebuild:
        if args.issues:
            parser.error("--rebuild には Issue の番号を渡さない")
        return result.emit(rebuild.allow_rebuild(TOOL, places.main_dir(Path.cwd())))
    if args.record_approval is not None:
        return _record_approval(places.main_dir(Path.cwd()), args.record_approval)
    if args.status or args.report:
        return (_progress if args.status else _report)(args.issues, places.main_dir(Path.cwd()))
    if args.to_issue is not None:
        if len(args.issues) != 1:
            parser.error("--to-issue には即時修正の PR の番号を 1 つ渡す")
        return _to_issue(args.issues[0], args.to_issue, places.main_dir(Path.cwd()), args.account)
    _check_stop(parser, args)
    if not args.stop:
        return None
    return _stop_issues(args.issues, places.main_dir(Path.cwd()), args.now, args.reason)


def _open_pulls(args: argparse.Namespace, main_dir: Path) -> None:
    """即時修正の PR を出す（`--fix`）か、人か bot が出した PR（`--pull`）の記録を作り、流す番号に揃える。"""
    outside = advance.make_outside(main_dir, args.account).pulls_as_issues()
    if args.pull:
        for number in args.issues:
            quickfix.take_pull(main_dir, outside, number)
        return
    story = Path(args.body_file).read_text(encoding="utf-8")
    args.issues = [*args.issues, quickfix.open_pull(main_dir, outside, args.fix, story, args.title)]


def _main_body(argv: list[str]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    aside = _aside(parser, args)
    if aside is not None:
        return aside
    _check_target(parser, args)
    answer = _answer_of(parser, args)
    main_dir = places.main_dir(Path.cwd())
    # 記録を読む前から終わるまで、作り直させない。壊れていれば、何も始めずに止まる（#8064）
    folder = places.prepare("ndf-run", main_dir)
    record.hold_store(folder, detach.attach_of(args.detached))
    record.check_store(folder)
    # 分離して動かす（--detach）か、その tmux の中で止めた Issue を外してログインを確かめる（--detached）
    early = _detach(argv, args.issues, main_dir, args.pull) if args.detach else _inside_detached(args) if args.detached else None
    if early is not None:
        return early
    # 宛て先の設定を読む前に、作り始めのリポジトリの段階を決める（#7756）
    notes = [*map(advance.say, phase_start.settle_for_plan(main_dir)), *_sweep(main_dir), *_prune(main_dir)]
    if args.fix is not None or args.pull:
        try:
            _open_pulls(args, main_dir)
        except (quickfix.Refused, Failed, github.GitHubError, OSError) as exc:
            refused = advance.say(f"{'PR を流せない' if args.pull else '即時修正を始められない'}: {exc}")
            return result.emit(result.stopped(TOOL, "precondition", refused))
    try:
        jobs = advance.run_all(args.issues, args.concurrency, main_dir, answer, args.account, args.restart) if args.issues else []
    except flow.NotWaiting as exc:
        parser.error(str(exc))
    except advance.Unproven as exc:
        return result.emit(result.stopped(TOOL, "refused", str(exc)))
    ask = None if args.release is None else outcome.ReleaseAsk(args.release, args.approve, args.commit, tuple(args.hotfix), args.by)
    return outcome.conclude(jobs, notes, main_dir, ask, args.detached)
