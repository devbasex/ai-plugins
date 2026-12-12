"""最後の HEAD で MVV の根拠の記述を確かめ、MVV の記録を残す群（`drive.py` から分けた。#4850）。

終わり方を決める前に、PR に届いた最後のコミットと手元だけに残ったコミットの根拠の記述を確かめ、MVV に反するとした指摘と
根拠の記述の誤りを MVV の記録に残す。状態ファイルの保存と、確かめの結果のジャーナルへのマージは `MvvRun` のメソッドを呼ぶ。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional, Protocol

from ndf import identity
from ndf.adapters import publish
from ndf.contracts import internal
from ndf.domains.crossreview import changes, criteria_decide, fix_check, masking, report_decide, store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.journal import FindingJournal
from ndf.domains.records import jsonl, mvv
from ndf.domains.records import mvv_decide as md

# PR に届いていないコミットの根拠の記述を確かめられなかった注意（PR へ載るので、原因は状態ファイルにだけ残す）
UNSENT_UNCHECKED = "PR に届いていない手元のコミットの根拠の記述を確かめられない（原因は状態ファイルの unsent_citations にある）"
# MVV の記録を書けなかった注意と、その原因を状態ファイルへ残せない（消せない）注意（PR へ載るので、保存先のパスを含む例外の文を入れない）
RECORDS_UNWRITTEN = f"MVV の記録を書けない（次の起動で書く。原因は状態ファイルの {store.MVV_RECORD_ERROR} にある）"
CAUSE_UNSAVED = f"状態ファイルの {store.MVV_RECORD_ERROR} を書き直せない（次の起動で書き直す）"
# 出た・消えたときに、指摘が同じでも PR の記録を書き直す注意
MVV_NOTICES = (RECORDS_UNWRITTEN, CAUSE_UNSAVED)


class MvvRun(changes.CitationRun, Protocol):
    """確かめと MVV の記録が読み書きする、1 回の起動の値（`MvvRun`）。"""

    data: dict[str, Any]
    journal: FindingJournal
    ref: store.StateRef
    sent: str
    clean: report_decide.Cleaner
    target_repo: Optional[str]

    def save(self) -> None: ...

    def ingest_citations(self, errors: Optional[list[dict[str, Any]]], round_no: int, recorded: bool = True) -> bool: ...


def _mvv_checked(run: MvvRun, head: str) -> bool:
    """`head` で根拠の記述を確かめ終えたか（承認済みの MVV が無ければ真）。PR に届いていない `head` は、確かめても偽にする
    （打ち直しが、手元だけのコミットの収束を使わない）。"""
    return criteria_decide.approved(run.snapshot) is None or run.checked_head == head == run.sent


def _final_head(run: MvvRun, final: str, rounds: int) -> str:
    """作業場所に残る最後のコミット。修正を送っていればそのコミット、送れなかったか修正担当が途中で終わったなら作業場所の HEAD。"""
    last = store.last_round(run.data)
    if rounds == 0 or final == fin.ERROR:
        return run.g.rev_parse("HEAD")
    signed = last.get(fin.SIGNED)
    if final == fin.SIGNED_OFF and isinstance(signed, dict):
        # テストの修正の入った責了は、指摘の修正の記録より後のコミットを責了としている
        return str(signed["commit"])
    fix = last.get("fix")
    return str(fix["pushed"] if isinstance(fix, dict) and "pushed" in fix else last["head"])


class _FinalCheck(NamedTuple):
    """終わり方を決める前の確かめの結果。確かめ終えたかと、PR に届いていないコミットで見つけた誤りの件数。"""

    checked: bool
    unsent: int = 0


def _check_final_head(run: MvvRun, final: str, rounds: int, local: Optional[str] = None, *, reused: bool = False) -> _FinalCheck:
    """終わり方を決める前に根拠の記述を確かめる。最後の修正で増えた・直った誤りを、判定の前に状態ファイルへ残す（変わらなければ
    書かない）。指摘にするのは PR に届いたコミットの誤りだけで、手元だけに残ったコミットの誤りは別に確かめて件数だけを判定に使う。
    `local` は手元の最後のコミット（None なら記録から選ぶ。上限で止まった結果を返すときは止まったときの head を渡す。#5108）。
    `reused` は前回の結果を返すだけの起動。前回の収束と責了は確かめ終えた head のものだけを返すので、止まったときの head
    （`local`）が無ければ確かめ直さない（`scope_decide.read_by_all_head`）。"""
    if (reused and local is None) or criteria_decide.approved(run.snapshot) is None:
        return _FinalCheck(True)
    local = local or _final_head(run, final, rounds)
    checked, wrote = _check_sent(run, rounds)
    held = run.data.pop(fin.UNSENT_CITATIONS, None)
    unsent = _check_unsent(run, local) if local != run.sent else 0
    if wrote or held != run.data.get(fin.UNSENT_CITATIONS):
        run.save()
    return _FinalCheck(False) if unsent is None else _FinalCheck(checked, unsent)


def _check_sent(run: MvvRun, rounds: int) -> tuple[bool, bool]:
    """PR に届いた最後のコミットを確かめ、結果を指摘にする。確かめ終えたかと、状態が変わったかを返す。"""
    last = store.last_round(run.data)
    n = len(store.list_of(run.data, store.ROUNDS))
    recorded = last.get("head") == run.sent
    # 記録の無いコミットで見つけた誤りは、次の起動の最初のラウンドの指摘にする
    wrote = run.ingest_citations(changes.final_citations(run, run.sent), n if recorded else n + 1, recorded)
    checked = _mvv_checked(run, run.sent)
    if checked and recorded and rounds > 0 and last.get(fin.MVV_CHECKED) is not True:
        # ラウンドの中の確かめに失敗していた。同じ head を確かめ終えたので、打ち直しが収束を使えるようにする
        last[fin.MVV_CHECKED] = wrote = True
    signed = last.get(fin.SIGNED)
    if checked and isinstance(signed, dict) and signed.get("commit") == run.sent and signed.get(fin.MVV_CHECKED) is not True:
        # 責了としたコミットを確かめ終えた（打ち直しが責了の結果を使える。#4850 の決定 3）
        signed[fin.MVV_CHECKED] = wrote = True
    return checked, wrote


def _check_unsent(run: MvvRun, head: str) -> Optional[int]:
    """PR に届いていないコミット `head` を確かめ、誤りの件数（確かめられなければ None）を返す。誤りと失敗の理由は未公開のファイルの
    名前や本文を含むので、PR へ載せる指摘と注意には入れず、手元の状態ファイルだけに残す。"""
    seen = len(run.warnings)
    errors = changes.final_citations(run, head)
    detail = run.warnings[seen:]
    run.data[fin.UNSENT_CITATIONS] = {"head": head, "errors": errors, "detail": detail}
    if errors is None:
        run.warnings[seen:] = [] if UNSENT_UNCHECKED in run.warnings[:seen] else [UNSENT_UNCHECKED]
        return None
    return len(errors)


def _record_mvv(
    run: MvvRun, snap: mvv.Snapshot, rows: Sequence[Mapping[str, Any]], clean: Optional[report_decide.Cleaner]
) -> mvv.ReviewWrite:
    """MVV の記録を書き、結果を返す。書けなければ固定の注意を足し、伏せた原因（保存先の絶対パスを含む）は手元の状態ファイルだけに残す。"""
    step = "メインディレクトリの解決"
    since, index = fix_check.read_fix_check(run.data, run.ref.current_pr)
    before = fix_check.fix_check_state(run.ref.current_pr, since, index)
    # 前の起動より後に直した通常の指摘があれば、照らし終えた時刻を進めて状態ファイルに残す（同じ秒の中でも前後を見分ける）
    fresh = any(f.plain and f.outcome == fin.FIXED for f in md.judged_findings(rows, snap.identity, holds=True, since=since))
    checked = jsonl.now_exact()
    try:
        # 起動の始めに解決した主 worktree を使う（`git worktree list` を打ち直さない）
        repo = mvv.repo_key(run.cfg.worktree) if run.cfg.main is None else str(run.cfg.main)
        step = "記録の書き込み"
        target = mvv.ReviewTarget(repo, run.ref.current_pr, run.sent, run.target_repo)
        got = mvv.record_review(target, snap, rows, clean, since, index)
        if got.cause is None:
            run.data[store.MVV_FIXES_CHECKED] = fix_check.fix_check_state(run.ref.current_pr, checked if fresh else since, index)
    except (mvv.MvvError, identity.IdentityError, internal.InternalError, OSError, UnicodeDecodeError) as exc:
        # 記録を書く前に止まった。どの行が記録にあるか分からないので、必須の行をすべて欠けとする
        got = mvv.unwritable(snap, rows, mvv.failure_cause(step, exc))
    if got.cause is not None:
        run.warnings.append(RECORDS_UNWRITTEN)
    held = run.data.pop(store.MVV_RECORD_ERROR, None)
    if got.cause is not None:
        run.data[store.MVV_RECORD_ERROR] = got.cause
    if got.cause != held or (store.MVV_FIXES_CHECKED in run.data and run.data[store.MVV_FIXES_CHECKED] != before):
        try:
            run.save()
        except OSError:
            # 空き容量の不足では状態ファイルも書けない。レビューの結果は返す
            run.warnings.append(CAUSE_UNSAVED)
    return got


def _mvv_results(run: MvvRun) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """MVV に反するとした指摘と根拠の記述の誤りを MVV の記録に残し、結果 JSON の `outputs.mvv` と、承認ゲートの判定に要る行を
    書けなかったときの `Outcome.mvv_record_failed` を返す（承認済みの MVV が無ければどちらも None）。

    対象のコミットは、PR に届いた最後のコミット（指摘にする誤りは、このコミットで確かめたものだけである）。自由記述を伏せられない
    ときも、通常の行（`fixed`・`unresolved`）を書けないときも、レビューの終わり方は変えず、注意に載せる。
    """
    snap = criteria_decide.approved(run.snapshot)
    if snap is None:
        return None, None
    rows, seen = list(run.journal.rows.values()), publish.Once(run.clean)
    out = report_decide.mvv_outputs(rows, snap, run.sent, seen)
    why = ""
    if seen.failure is not None:
        unread = isinstance(seen.error, masking.DefinitionUnread)
        why = "未公開環境の定義を読めない" if unread else f"参照先の公開範囲を照会できない: {seen.failure}"
        run.warnings.append(f"MVV の結果の自由記述を伏せた（{why}）")
    got = _record_mvv(run, snap, rows, seen if seen.failure is None else None)
    if got.cause is None and why:
        later = "次の起動で書き直す。それまで設計承認ゲートは省かない"
        run.warnings.append(f"MVV の記録（mvv-validation.jsonl）の自由記述を伏せて書いた（{later}）: {why}")
    if not got.missing:
        return out, None
    return out, {"rows": [{"key": r["key"], "outcome": r["outcome"]} for r in got.missing], "cause": RECORDS_UNWRITTEN}
