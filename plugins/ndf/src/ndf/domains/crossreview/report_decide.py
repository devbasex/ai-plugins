"""cross-review の記録を PR へ残すコメントの本文（#3939）。

状態ファイル（`store`）のラウンド・修正の記録・指摘のジャーナルだけから組む。`run` の終わりと、状態ファイルから書き足す
`ndf cross-review report` が同じ本文を作る。状態ファイルはセッションの作業場所にあって消えるため、PR に残すのはこの本文である。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf import identity
from ndf.domains.crossreview import criteria_decide, leftover_decide, scope_decide, store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.records import mvv_decide
from ndf.values import str_of

if TYPE_CHECKING:
    from ndf.domains.records.mvv import Snapshot

# コメントの先頭のマーカー（ほかのコメントと見分ける）
MARKER = f"<!-- {identity.FIXED_WORDS['entrypoint']}:cross-review-report -->"
# 指摘の行の欄: 設計の不足の根拠（当たる設計の決定と、その決定のどこが足りないか。#5304 の決定 6）と、根拠のうち公開してよいと
# 確かめた参照（`public_decision` の値。照らして一致しなければ None、まだ照らしていなければ欄を持たない）
DESIGN_DECISION, DESIGN_MISSING, DESIGN_PUBLIC = "design_decision", "design_missing", "design_public"
# 指摘の行の欄: 相手役が挙げてから、修正担当の分類をまだ受け取っていないか。設計の不足かは分類で初めて分かり、設計の不足の本文には
# 非公開の事情がありうるので、分類を受け取るまで本文を PR へ書かない（#5304 の決定 6）
UNCLASSIFIED = "awaits_fixer"
# 指摘の行の欄: 修正担当の結果を読み込んだ後に conductor かオーガナイザーが承認ゲートへ渡した保留の、渡した者
HELD_BY = "held_by"
# 公開する欄で本文の代わりに書く固定の文
GAP_TEXT = "設計の不足として見送った（本文は手元の結果だけにある）"
REFUSED_GAP_TEXT = "設計の不足の見送りを、根拠を確かめられないので認めなかった（本文は手元の結果だけにある）"
UNCLASSIFIED_TEXT = "修正担当の分類を受け取っていない（本文は分類の後に載る）"
# 分類を受け取っていない指摘の、承認資料に載る欠けの文
UNCLASSIFIED_GAP_TEXT = "修正担当の分類を受け取っていない（本文は手元の結果の outputs.withheld だけにある）"
# 参照のパスと見出しの間で読み飛ばす文字
_REFERENCE_EDGE = " \t\u3000:：#`「」"
# 記録のコメントに埋める未解決の指摘の一覧（次の実行が機械で読んで引き継ぐ。#3941）の前後
OPEN_MARK = f"<!-- {identity.FIXED_WORDS['entrypoint']}:cross-review-open "
# 本文の最後の行だけに当てる（表の自由記述に同じ形があっても読まない。PR 3944 の r2-4）
_OPEN = re.compile(re.escape(OPEN_MARK) + r"(?P<json>[^\n]*) -->")
# 指摘がプロジェクト MVV に反するときの欄（#4076。ジャーナルの指摘と、記録のコメントに埋める一覧の両方が持つ）。下の識別子は、
# どの MVV かを表す文字列（`records.mvv.Snapshot.identity`）
# 反する項目（`Value 5`・`P1` など）
MVV = mvv_decide.REVIEW_ITEM
# 重さを、修正担当へ渡す重さに固定したか（`Value`・`Vision`・`Mission` に反する指摘）と、固定する前の重さ
PINNED = "mvv_pinned"
UNPINNED = "unpinned_severity"
# 上の 3 つを決めたときの MVV の識別子
JUDGED = mvv_decide.REVIEW_JUDGED
# 上の 4 つの欄
MARKS = (MVV, PINNED, JUDGED, UNPINNED)
# NDF が機械で確かめて作った指摘の `by`
BY_NDF = mvv_decide.BY_NDF
# 状態ファイルのキー（書いた記録のコメントの URL。次からは同じコメントを書き換える）
COMMENT_KEY = "report_comment"
# 状態ファイルのキー（記録のコメントへ公開できた状態の要約 `published_state`。同じなら書き直さない。PR 3944 の r3-2）
PUBLISHED_KEY = "report_published"
# 状態ファイルのキー（指摘の番号 → スレッドの書き込み状態。`threads.sync` が書く）
THREADS = "threads"
# 状態ファイルのキー（記録のコメント・スレッド・公開の要約が属する PR の番号。巻き直しの後の PR へ旧 PR の記録を書かない。
# PR 3944 の r4-5）
REPORT_PR = "report_pr"
# 状態ファイルのキー（巻き直しの前の PR の記録。PR の番号 → 記録のコメント・スレッド・公開の要約）
EARLIER_KEY = "report_earlier"
# `EARLIER_KEY` の中で、どの PR のものか確かめられない旧形式の記録（`REPORT_PR` の無いまま巻き直した状態ファイル）の名前
UNKNOWN_OWNER = "unknown-pr"
# 状態ファイルのキー（今の PR へ移る前に直した・見送った指摘の番号。新しい PR にスレッドを作らない。PR 3944 の r5-3）
SETTLED_KEY = "report_settled"
# PR ごとに分ける記録のキー
_PER_PR = (COMMENT_KEY, PUBLISHED_KEY, THREADS, SETTLED_KEY)
# コメントの URL の末尾の id
_COMMENT_ID = re.compile(r"#issuecomment-(\d+)$")
# 終わり方の表示
FINAL_LABEL = {
    fin.CONVERGED: "収束した",
    fin.SIGNED_OFF: "責了（直した側の責任でレビュー済みとした）",
    fin.MAX_ROUNDS: "ラウンドの上限で止まった",
    fin.OSCILLATING: "振動で止まった",
    fin.ERROR: "誤りで止まった",
    fin.INCOMPLETE_REVIEWERS: "相手役が差分を読めずに止まった",
    fin.TEST_FAILED: "関連するテストを直せずに止まった",
}


def test_items(tests: Optional[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """結果 JSON の `items` に載せる、最後のラウンドテストで落ちたか止まったコマンド（`kind: test`。成功と再利用は載せない。#4850 の決定 6）。"""
    if not tests or tests.get("status") not in (fin.TEST_FAILURE, fin.TEST_NOT_RUN):
        return []
    cause, runs = tests.get("cause"), tests.get("runs")
    rows = [r for r in runs if isinstance(r, Mapping) and r.get("passed") is not True] if isinstance(runs, list) else []
    return [
        {"kind": "test", "suite": str(r.get("suite")), "command": str(r.get("command")), "head": r.get("head"), "passed": False}
        | ({"reason": str(cause)} if isinstance(cause, str) else {})
        for r in rows
    ]


def _test_runs(tests: Optional[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """テストの記録にあるコマンドと成否の並び（テストの出力は持たない）。記録が無ければ空。"""
    if tests is None:
        return []
    runs = (r for r in store.list_of(tests, "runs") if isinstance(r, Mapping))
    return [{"suite": str(r.get("suite")), "command": str(r.get("command")), "passed": r.get("passed") is True} for r in runs]


def is_design_gap(f: Mapping[str, Any]) -> bool:
    """設計の不足から来た見送りの行か（区分 `design_gap` と、人に問う区分へ置き換えた出所 `design_gap` の行）。"""
    gap = mvv_decide.DEFER_DESIGN_GAP
    return gap in (f.get(mvv_decide.REVIEW_DEFER), f.get(mvv_decide.REVIEW_DEFER_ORIGIN))


def is_withheld(f: Mapping[str, Any]) -> bool:
    """修正担当の分類を受け取るまで本文を PR へ書かない行か。修正担当へ渡さない指摘（軽い・直さずに残した）と、直した指摘は
    設計の不足にならないので当たらない。未解決の足すべき内容は、修正担当が分類し直すので欄によらず当たる（欄を持たない前の
    バージョンの状態ファイルから記録を書き直しても、本文を公開しない）。"""
    handed = f.get("by") == mvv_decide.BY_HANDED and f.get("outcome") == fin.UNRESOLVED
    return (handed or bool(f.get(UNCLASSIFIED))) and f.get("outcome") != fin.FIXED and not _light(f) and not f.get(leftover_decide.PARKED)


# パスと見出しの区切り（指示の `<パス>: <見出し>` のコロンか、見出しの `#`。パスを囲む記号と空白は前に置ける）。区切りの無い参照は
# 別の文書の名前（`doc.md.bak`・`doc.md補足`・`doc.md 補足.md`）のことがあるので、渡した文書の参照と読まない（PR 5722 の r2-5・PR 5723 の r4-6）
_AFTER_PATH = re.compile(r"[`」]?\s*[:：#]")


def _bare(text: str) -> str:
    return " ".join(text.split()).strip(_REFERENCE_EDGE)


def _cited(decision: str, docs: Sequence[str]) -> list[tuple[str, str]]:
    """設計の決定の参照 `decision` が挙げた、修正担当へ渡した文書 `docs` のパスと見出しの文（見出しの文が無ければ空）。"""
    given = decision.strip(_REFERENCE_EDGE + "\r\n")
    named = [(path, _bare(given[len(path) :])) for path in docs if given.startswith(path) and _AFTER_PATH.match(given, len(path))]
    return [(path, wanted) for path, wanted in named if wanted]


def cites_design(decision: str, docs: Sequence[str]) -> bool:
    """設計の決定の参照 `decision` が、承認済みの設計として渡した文書 `docs` のどれかの決定を挙げているか。見出しが文書にあるかは、
    公開の判断（`public_decision`）だけが確かめる。"""
    return bool(_cited(decision, docs))


def public_decision(decision: str, docs: Sequence[str], headings: Mapping[str, Sequence[str]]) -> Optional[str]:
    """設計の決定の参照 `decision` のうち、公開してよい値（`<パス>: <見出し>`）。修正担当へ渡した文書 `docs` のパスと、その文書に
    ある見出し `headings` の組に一致するときだけ返す。自由な文には非公開の事情がありうるので、一致しなければ None。"""
    return next(
        (
            f"{path}: {_bare(h)}"
            for path, wanted in _cited(decision, docs)
            for h in (headings[path] if path in headings else ())
            if _bare(h) == wanted
        ),
        None,
    )


def _gap_cells(f: Mapping[str, Any]) -> tuple[str, str]:
    """設計の不足の行の公開する「指摘」と「見送った理由」。本文・足りない点・修正担当の理由は出さない（#5304 の決定 6）。"""
    known = f.get(DESIGN_PUBLIC)
    return GAP_TEXT, f"当たる設計の決定 {known}" if isinstance(known, str) and known else "当たる設計の決定は手元の結果だけにある"


def public_text(f: Mapping[str, Any]) -> Any:
    """PR へ書いてよい指摘の本文（記録の表と差分の行のスレッドが同じ値を使う）。"""
    if is_design_gap(f):
        return _gap_cells(f)[0]
    return UNCLASSIFIED_TEXT if is_withheld(f) else f.get("text")


def public_reason(f: Mapping[str, Any]) -> Any:
    """PR へ書いてよい見送りの理由（記録の表と差分の行のスレッドが同じ値を使う）。本文を伏せる間は理由も書かない。"""
    if is_design_gap(f):
        return _gap_cells(f)[1]
    return None if is_withheld(f) else f.get("reason")


def gap_notice(f: Mapping[str, Any]) -> Optional[str]:
    """PR に本文を書かない指摘（設計の不足と、修正担当の分類を待つ指摘）を、承認資料に載る欠けと判断に書くときの文（固定の文と
    公開してよい参照だけ）。本文を書いてよい指摘は None。PR の記録の表（`public_text`）と同じ判定を使う。"""
    if is_design_gap(f):
        return "。".join(_gap_cells(f))
    if not is_withheld(f):
        return None
    return REFUSED_GAP_TEXT if f.get("outcome") == fin.SKIPPED else UNCLASSIFIED_GAP_TEXT


def design_gap_key(repo: str, origin_pr: int, fid: str) -> str:
    """設計の不足の指摘を見分ける値。元の PR の番号で作るので、巻き直しても再び実行しても変わらない。"""
    return f"{repo}#{origin_pr}:{fid}"


def design_gaps_of(findings: Sequence[Mapping[str, Any]], repo: str, origin_pr: int, current_pr: int, head: str) -> list[dict[str, Any]]:
    """結果 JSON の `outputs.design_gaps`（区分 `design_gap` で見送った指摘）。本文を持つので手元の結果にだけ載せる。"""
    return [
        {"key": design_gap_key(repo, origin_pr, str(f["id"])), "id": str(f["id"])}
        | {k: str_of(f, k) for k in ("text", DESIGN_DECISION, DESIGN_MISSING)}
        | {"pr": current_pr, "head": head}
        for f in findings
        if f.get("outcome") == fin.SKIPPED and f.get(mvv_decide.REVIEW_DEFER) == mvv_decide.DEFER_DESIGN_GAP
    ]


def exception_holds_of(
    findings: Sequence[Mapping[str, Any]], repo: str, origin_pr: int, current_pr: int, head: str
) -> list[dict[str, Any]]:
    """結果 JSON の `outputs.exception_holds`（設計の不足のうち、修正担当の結果を読み込むときに人に問う区分の保留にした指摘）。設計を
    やり直す PR へ保留を引き継ぐのに使う `hold_uid` を返す。引き継ぎの記述は公開されうるので、本文と根拠は載せない。後から渡した保留
    （`HELD_BY`）は、渡した操作の結果が `hold_uid` を返すので載せない。"""
    uid, origin = mvv_decide.HOLD_UID, mvv_decide.REVIEW_DEFER_ORIGIN
    return [
        {"key": design_gap_key(repo, origin_pr, str(f["id"])), "id": str(f["id"])}
        | {"pr": current_pr, "origin_pr": origin_pr, "head": head, uid: f[uid]}
        for f in findings
        if f.get("outcome") == fin.SKIPPED and f.get(origin) == mvv_decide.DEFER_DESIGN_GAP and f.get(uid) and not f.get(HELD_BY)
    ]


def withheld_of(findings: Sequence[Mapping[str, Any]], undecided: Sequence[fin.Handed] = ()) -> list[dict[str, Any]]:
    """結果 JSON の `outputs.withheld`（修正担当の分類を受け取らず、PR に本文を書かなかった指摘と、まだ決めていない足すべき内容
    `undecided`）。"""
    return fin.withheld_rows(((str(f["id"]), f.get("severity"), str_of(f, "text")) for f in findings if is_withheld(f)), undecided)


class LocalFindings(NamedTuple):
    """PR へ本文を書かず、結果 JSON の `outputs` にだけ載せる指摘（欄の名前がそのまま `outputs` の欄になる）。"""

    design_gaps: Sequence[Mapping[str, Any]] = ()
    exception_holds: Sequence[Mapping[str, Any]] = ()
    withheld: Sequence[Mapping[str, Any]] = ()

    def outputs(self) -> dict[str, Any]:
        return {name: list(rows) for name, rows in self._asdict().items()}


def local_findings(
    findings: Sequence[Mapping[str, Any]],
    repo: Optional[str],
    origin_pr: int,
    current_pr: int,
    head: str,
    undecided: Sequence[fin.Handed] = (),
) -> LocalFindings:
    """指摘の行から、手元の結果にだけ載せる一覧をまとめて作る。対象のリポジトリを確かめていない状態（`repo` が None）では、
    キーのリポジトリの部分を空にする。"""
    at = ("" if repo is None else repo, origin_pr, current_pr, head)
    return LocalFindings(design_gaps_of(findings, *at), exception_holds_of(findings, *at), withheld_of(findings, undecided))


def result_outputs(signed_off: Optional[Mapping[str, Any]], tests: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """結果 JSON の `outputs.signed_off`（責了としたコミットと、そのコミットで実行したテストのコマンドと成否）と `outputs.tests`
    （最後のラウンドテストの記録）。無いものはキーを置かない。修正担当の自己レビューの本文は状態ファイルにだけ置く（#4850）。"""
    out: dict[str, Any] = {}
    if signed_off is not None:
        out["signed_off"] = {"commit": signed_off.get("commit"), "tests": _test_runs(tests)}
    if tests is not None:
        out["tests"] = {
            "status": tests.get("status"),
            "head": tests.get("head"),
            "runs": _test_runs(tests),
            "unrunnable": [str(p) for p in store.list_of(tests, "unrunnable")],
        }
    return out


def _signed_off_lines(rounds: Sequence[Mapping[str, Any]]) -> list[str]:
    """記録のコメントの、最後のラウンドの責了とテストのセクション。自己レビューは定型の文だけを載せる（本文は AI の自由記述。#4850 の決定 3）。
    責了でもなく、手元で実行しなかったテストのファイルも無ければ空。"""
    last = rounds[-1] if rounds else {}
    signed = last.get(fin.SIGNED) if last.get("verdict") == fin.SIGNED_OFF else None
    tests = last.get(fin.TESTS) if isinstance(last.get(fin.TESTS), Mapping) else None
    lines: list[str] = []
    if isinstance(signed, Mapping):
        lines += ["", "### 責了", "", f"責了としたコミット {_short(signed.get('commit'))}。修正担当が直した差分の自己レビューを残した。"]
        lines += ["", f"関連するテスト: {_cell(None if tests is None else tests.get('status'))}"]
        lines += [f"- `{_cell(r['command'])}`: {'成功' if r['passed'] else '失敗'}" for r in _test_runs(tests)]
    if tests is not None and (unrunnable := store.list_of(tests, "unrunnable")):
        lines += ["", "### 手元で実行しなかったテスト", "", *(f"- `{_cell(p)}`" for p in unrunnable)]
    return lines


# 指摘の終わり方の表示
OUTCOME_LABEL = {fin.FIXED: "直した", fin.SKIPPED: "見送った", fin.UNRESOLVED: "未解決"}
# 収束の妨げにならない重さで残した指摘の表示（修正担当へ渡さない。#3941）
LIGHT_LABEL = "軽い（直さずに残した）"
# 判定役の確認で下げた指摘の理由の欄（判定役が書いた文は公開せず、状態ファイルの `check` で読む。#4363）
LOWERED_REASON = "判定役の確認で成り立たないと分かった"


# 一覧の文字列の中で JSON の文字の escape にする文字。公開の検査（`publish.scrub`）の形（URL の資格情報・認証ヘッダー・
# トークンの接頭辞・メール・ホーム・リポジトリへの参照）の手掛かりになる文字を消し、検査が 1 行の一覧の構造（閉じ括弧・
# `-->`）まで巻き込んで伏せないようにする（PR 3944 の r6-4）。秘密は呼び手の `clean` が値ごとに先に伏せる
_OPEN_ESCAPES = {":": "\\u003a", "=": "\\u003d", "@": "\\u0040", "/": "\\u002f"}
# 一覧の自由記述（`clean` を通す値）
_OPEN_TEXTS = ("id", "text", "by", "severity", "path", "section")
Cleaner = Callable[[Sequence[str]], Sequence[str]]


def _same(texts: Sequence[str]) -> Sequence[str]:
    return texts


def mvv_outputs(rows: Sequence[Mapping[str, Any]], snapshot: Snapshot, head: str, clean: Cleaner = _same) -> dict[str, Any]:
    """結果 JSON の `outputs.mvv`: MVV `snapshot` で判定した指摘の一覧。`head` はレビューしたコミット。

    見送りの理由・根拠の記述の誤りのパスと引いた項目は、`clean` に 1 回で通して出す。
    同じ 1 回に、記録だけに書く通常の指摘の見送りの理由も通す（`clean` が `publish.Once` なら、記録の側は照会し直さない）。
    """
    # 記録（`mvv.record_review`）だけに書く通常の指摘の自由記述も同じ 1 回で伏せ、公開範囲の照会を 1 回にまとめる
    everything = mvv_decide.judged_findings(rows, snapshot.identity, holds=True)
    found = [f for f in everything if not f.plain]
    cited = [f.row for f in found if f.item is None]
    texts = [t for f in everything for t in f.free_texts]
    texts += [t for row in cited for t in (row.get("path"), *store.list_of(row, "unknown")) if isinstance(t, str)]
    shown: dict[Any, str] = dict(zip(texts, clean(texts), strict=True)) if texts else {}
    out: dict[str, Any] = {"version": snapshot.version, "sha256": snapshot.sha256, "head": head}
    out |= {"findings": [], "citations": [], "disputed": []}
    for f in found:
        ident = {"id": f.row["id"], "item": f.item}
        if f.item is None:
            place = {"path": shown.get(f.row.get("path")), "line": f.row.get("line"), "cited": shown.get(f.row.get("cited"))}
            unknown = [shown[t] for t in store.list_of(f.row, "unknown")]
            out["citations"].append({"id": f.row["id"], **place, "unknown": unknown, "outcome": f.outcome})
        elif f.outcome == fin.SKIPPED:
            out["disputed"].append({**ident, "reason": shown.get(f.row.get("reason"))})
        else:
            out["findings"].append({**ident, "by": f.row.get("by"), "outcome": f.outcome})
    return out


def comment_id(url: Optional[str]) -> Optional[int]:
    """記録のコメントの URL から id（読めなければ None）。"""
    found = _COMMENT_ID.search(url) if url else None
    return int(found.group(1)) if found else None


def bind_pr(data: dict[str, Any], pr: int, origin: int) -> bool:
    """記録のコメント・スレッド・公開の要約を PR `pr` のものにする。別の PR（巻き直しの前）の記録なら `EARLIER_KEY` へ
    退避し、`pr` の記録を空から始める（旧 PR のコメントを書き換えず、旧スレッドの id を使わない。PR 3944 の r4-5）。
    `origin` は状態ファイルの元の番号。オーナー（`REPORT_PR`）の無い旧形式の記録は、巻き直していない（`pr` が `origin`）ときだけ
    `pr` のものとし、巻き直した後ならオーナーの分からない記録として退避して id を使わない（PR 3944 の r5-2）。別の PR へ移したときは、
    それまでに直した・見送った指摘を `SETTLED_KEY` に残し、新しい PR にスレッドを作らせない（PR 3944 の r5-3）。
    状態を変えたら True（呼び手が状態ファイルへ書く）。"""
    owner = data.get(REPORT_PR)
    data[REPORT_PR] = pr
    if owner == pr:
        return False
    held = [k for k in _PER_PR if k in data]
    if owner is None and pr == origin:
        return bool(held)
    if held:
        data.setdefault(EARLIER_KEY, {})[UNKNOWN_OWNER if owner is None else str(owner)] = {k: data.pop(k) for k in held}
    settled = [
        f.get("id") for f in store.list_of(data, store.FINDINGS) if isinstance(f, Mapping) and f.get("outcome") in (fin.FIXED, fin.SKIPPED)
    ]
    data[SETTLED_KEY] = [i for i in settled if isinstance(i, str)]
    return True


def published_state(pr: int, data: Mapping[str, Any], final: Optional[str], notices: Sequence[str] = ()) -> str:
    """記録のコメントに載る状態（PR の番号・終わり方・ラウンド・指摘・スレッドと、MVV の記録の失敗の注意 `notices`）の要約。公開できたときに `PUBLISHED_KEY` へ
    書き、前回の収束を返す打ち直しは、これが今の状態と同じときだけ公開を省く（古いラウンドの記録を残さない。PR 3944 の r3-2）。"""
    shown = {
        "pr": pr,
        "final": final,
        "rounds": store.list_of(data, store.ROUNDS),
        "findings": store.list_of(data, store.FINDINGS),
        "threads": data.get(THREADS),
    }
    # 引き継いだ URL だけの項目が増えても本文は変わる（#3780）。無ければキーを足さない
    if loose := _loose_urls(data):
        shown["carried"] = loose
    # 注意が無ければキーを足さず、注意を比べないバージョンの要約と同じ値にする
    if notices:
        shown["notices"] = list(notices)
    return hashlib.sha256(json.dumps(shown, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _cell(value: Any) -> str:
    """表のセル。改行と縦棒で表が崩れないようにする。無ければ「—」。"""
    if value is None or value == "":
        return "—"
    return str(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def _short(sha: Any) -> str:
    return f"`{sha[:9]}`" if isinstance(sha, str) and sha else "—"


def final_of(data: Mapping[str, Any]) -> Optional[str]:
    """状態ファイルの最後のラウンドの判定から読む終わり方（修正の途中で終わった起動は None）。"""
    verdict = store.last_round(data).get("verdict")
    return verdict if verdict in fin.FINALS else None


def _seats_cell(r: Mapping[str, Any]) -> str:
    """ラウンドの「相手役」のセル。席を ・ で並べ、欠けた相手役の席を埋めた席は `（<相手役> の席）` を添える（#3955）。"""
    absent = {f.seat: f.absent for f in scope_decide.filled_of(r) if f.absent is not None}
    seats = [f"{s}（{absent[s]} の席）" if s in absent else str(s) for s in store.list_of(r, scope_decide.REVIEWERS)]
    return _cell("・".join(seats))


def _kind_cell(r: Mapping[str, Any]) -> str:
    """ラウンドの「種類」のセル（通常か延長。延長は足した理由を添える。#4850 の決定 2）。"""
    kind = r.get(rd.KIND)
    if kind != rd.EXTENSION:
        return "通常" if kind == rd.NORMAL else "—"
    return _cell(f"延長（{r.get(rd.EXTENDED)}）")


def _origins_cell(r: Mapping[str, Any]) -> str:
    """ラウンドの「新しい指摘の出所」のセル（出所ごとの数。数の無いラウンドは「—」。#4850 の決定 10）。"""
    counts = r.get(fin.ORIGINS)
    if not isinstance(counts, Mapping):
        return "—"
    return _cell("・".join(f"{kind} {_cell(counts.get(kind))}" for kind in fin.ORIGIN_KINDS))


def _round_rows(rounds: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        "| ラウンド | 種類 | 相手役 | レビューした head | 範囲 | 判定 | テスト | 修正のコミット | 送った | 直した指摘 | 新しい指摘の出所 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in rounds:
        fix = r.get("fix") if isinstance(r.get("fix"), Mapping) else {}
        fixed = fix.get("fixed") if isinstance(fix.get("fixed"), list) else []
        pushed = "—" if not fix else ("送った" if fix.get("pushed") else "送れていない")
        tests = r.get(fin.TESTS) if isinstance(r.get(fin.TESTS), Mapping) else {}
        rows.append(
            f"| {_cell(r.get('round'))} | {_kind_cell(r)} | {_seats_cell(r)} | {_short(r.get('head'))} | {_cell(r.get('scope'))} "
            f"| {_cell(r.get('verdict'))} | {_cell(tests.get('status'))} | {_short(fix.get('commit'))} | {pushed} "
            f"| {_cell('・'.join(map(str, fixed)))} | {_origins_cell(r)} |"
        )
    return rows


def _place(f: Mapping[str, Any]) -> Any:
    """表の「場所」（相手役が返した `path`・`line`、無ければ `section`）。どれも相手役の自由記述でありうるので、本文を伏せる行には
    出さない。"""
    if is_design_gap(f) or is_withheld(f):
        return None
    path, line = f.get("path"), f.get("line")
    if isinstance(path, str) and path:
        return f"{path}:{line}" if type(line) is int else path
    return f.get("section")


def _light(f: Mapping[str, Any]) -> bool:
    """収束の妨げにならない重さの指摘か。"""
    return not criteria_decide.blocking(criteria_decide.severity_of(f.get("severity")))


def _own_issue(value: object, repo: Optional[str]) -> Optional[str]:
    """記録のコメントに載せてよい起票の URL（対象のリポジトリ `repo` の Issue だと確かめられる値だけ。`repo` が無ければ載せない）。"""
    return leftover_decide.issue_url(value, repo) if repo else None


def _left_label(f: Mapping[str, Any], repo: Optional[str]) -> str:
    """直さずに残した指摘の終わり方（起票の URL か、記録のみ）。プロジェクト MVV に反する指摘は、その項目を添える。"""
    url = _own_issue(f.get(leftover_decide.Filed.URL), repo)
    # `#番号` で出す。完全な URL は、所有者名が手元のアカウント名と同じだと伏せ字で開けなくなる
    ref = url if url and "#" in url else f"#{url.rsplit('/', 1)[-1]}" if url else None  # Redmine の参照は `redmine#<番号>` のまま
    label = f"直さずに残した（起票: {ref}）" if ref else "直さずに残した（記録のみ）"
    item = f.get(MVV)
    return f"{label}・MVV の {item} に反する" if item else label


def _finding_rows(findings: Sequence[Mapping[str, Any]], repo: Optional[str] = None) -> list[str]:
    """指摘の表。判定役の確認で下げた指摘は、元の重要度と定型の理由を出す（`check` の自由記述は写さない。#4363）。設計の不足と、
    修正担当の分類を待つ指摘の本文と理由は、公開してよい値に置き換える（`public_text`・`public_reason`）。"""
    rows = ["| 番号 | 担当 | 重要度 | 場所 | 指摘 | 終わり方 | 見送った理由 |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for f in findings:
        outcome = f.get("outcome")
        shown = OUTCOME_LABEL[outcome] if outcome in OUTCOME_LABEL else outcome
        if outcome == fin.UNRESOLVED and _light(f):
            shown = LIGHT_LABEL
        elif outcome == fin.UNRESOLVED and f.get(leftover_decide.PARKED):
            shown = _left_label(f, repo)
        severity, reason = _cell(criteria_decide.severity_of(f.get("severity"))), public_reason(f)
        if criteria_decide.is_lowered(f):
            severity = f"{severity}（確認の前は {_cell(criteria_decide.severity_of(f.get('raised_severity')))}）"
            reason = LOWERED_REASON
        rows.append(
            f"| {_cell(f.get('id'))} | {_cell(f.get('by'))} | {severity} | {_cell(_place(f))} "
            f"| {_cell(public_text(f))} | {_cell(shown)} | {_cell(reason)} |"
        )
    return rows


def _count_summary(findings: Sequence[Mapping[str, Any]]) -> str:
    """記録のコメントの件数の要約（指摘の総数と終わり方ごとの内訳）。"""
    counts = {
        key: sum(
            1 for f in findings if f.get("outcome") == key and (key != fin.UNRESOLVED or not (_light(f) or f.get(leftover_decide.PARKED)))
        )
        for key in OUTCOME_LABEL
    }
    parked = sum(1 for f in findings if f.get("outcome") == fin.UNRESOLVED and f.get(leftover_decide.PARKED) and not _light(f))
    light = sum(1 for f in findings if f.get("outcome") == fin.UNRESOLVED and _light(f))
    return (
        f"指摘 {len(findings)}"
        f"（直した {counts[fin.FIXED]}・見送った {counts[fin.SKIPPED]}・未解決 {counts[fin.UNRESOLVED]}"
        + (f"・直さずに残した {parked}" if parked else "")
        + (f"・軽い {light}" if light else "")
        + "）"
    )


def comment(pr: int, data: Mapping[str, Any], final: Optional[str], warnings: Sequence[str] = (), clean: Cleaner = _same) -> str:
    """PR へ残すコメントの本文。`final` は終わり方（`finish_decide.FINALS`。分からなければ None）。`clean` は末尾の一覧の
    自由記述を JSON にする前に通す伏せ字（`open_block`）。"""
    rounds = [r for r in store.list_of(data, store.ROUNDS) if isinstance(r, Mapping)]
    findings = [f for f in store.list_of(data, store.FINDINGS) if isinstance(f, Mapping)]
    label = FINAL_LABEL[final] if final in FINAL_LABEL else "途中（終わり方の記録が無い）"
    lines = [
        MARKER,
        f"## cross-review の記録（PR #{pr}）",
        "",
        f"終わり方: {label}。ラウンド {len(rounds)}・{_count_summary(findings)}",
        "",
        "### ラウンドと修正",
        "",
        *(_round_rows(rounds) if rounds else ["ラウンドの記録は無い。"]),
        *_signed_off_lines(rounds),
        "",
        "### 指摘",
        "",
        *(_finding_rows(findings, store.repo_of(data)) if findings else ["指摘は無い。"]),
    ]
    if warnings:
        lines += ["", "### 注意", "", *(f"- {_cell(w)}" for w in warnings)]
    lines += ["", open_block(data, clean)]
    return "\n".join(lines) + "\n"


def _open_value(value: Any) -> str:
    """一覧の 1 つの値の JSON。文字列は `_OPEN_ESCAPES` と `--`（コメントを閉じない）を escape にする。"""
    encoded = json.dumps(value, ensure_ascii=False)
    if not isinstance(value, str):
        return encoded
    for ch, escaped in _OPEN_ESCAPES.items():
        encoded = encoded.replace(ch, escaped)
    return encoded.replace("--", "-\\u002d")


def _open_item(f: Mapping[str, Any], mark: Any, repo: Optional[str]) -> dict[str, Any]:
    """`open_block` の一覧の、指摘 1 件の項目。`mark` はその指摘のスレッドの記録、`repo` は対象のリポジトリ。"""
    thread = mark.get("comment") if isinstance(mark, Mapping) else None
    keep = {k: f.get(k) for k in ("id", "text", "by", "severity", "path", "line", "section", *MARKS)}
    # 保護の種類は許可した値だけを書く（持たない指摘は欄を足さない。#4363）
    if kinds := criteria_decide.protect_of(f.get(criteria_decide.PROTECT)):
        keep[criteria_decide.PROTECT] = list(kinds)
    # 直さずに残した指摘と起票の URL（次の実行は残した指摘を引き継がず、URL だけを戻す。#3780）
    if f.get(leftover_decide.PARKED):
        keep[leftover_decide.PARKED] = True
    # 確かめる前の URL は別の欄で残し、別の保存先でも確かめられるようにする。対象のリポジトリの Issue の URL だけを書く
    for key in (leftover_decide.Filed.URL, leftover_decide.Filed.PRIOR):
        if url := _own_issue(f.get(key), repo):
            keep[key] = url
    return {**keep, "thread": thread if type(thread) is int else None}


def _listed_findings(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """記録のコメントの末尾の一覧に載せる指摘の行。一覧は本文を持つので、分類を待つ指摘は載せない（別の保存先で始めた実行は全差分を
    読み直すので、そこで挙げ直される。#5304）。"""
    return [
        f
        for f in store.list_of(data, store.FINDINGS)
        if isinstance(f, Mapping)
        and f.get("outcome") == fin.UNRESOLVED
        and not (_light(f) and f.get("by") != BY_NDF)
        and not is_withheld(f)
    ]


def _loose_urls(data: Mapping[str, Any]) -> list[str]:
    """引き継いだ起票の URL のうち、末尾の一覧の指摘の項目に無く、URL だけの項目で載せるもの。"""
    repo = store.repo_of(data)
    keys = (leftover_decide.Filed.URL, leftover_decide.Filed.PRIOR)
    held = {_own_issue(f.get(k), repo) for f in _listed_findings(data) for k in keys}
    carried = (_own_issue(u, repo) for u in store.list_of(data, leftover_decide.CARRIED_URLS))
    return [url for url in carried if url and url not in held]


def open_block(data: Mapping[str, Any], clean: Cleaner = _same) -> str:
    """未解決の重い指摘と、重さによらず載せる指摘（NDF が機械で確かめて作ったもの）の一覧を
    HTML のコメントに埋めた行（次の実行が `open_items` で読む）。`thread` はスレッドの最初のコメントの id（スレッドが無ければ null）。自由記述の値は JSON にする前に `clean`（書き先に応じた伏せ字。値の並びを
    1 回で受けて同じ順に返す）へ値ごとに通し（保護の種類は許可した値だけなので通さない）、JSON にした後の本文全体の伏せ字が一覧の構造を壊さない形に escape する
    （PR 3944 の r6-4）。引き継いだ起票の URL のうち指摘の項目に無いものは、URL だけの項目で足す（その指摘が出ない実行を
    挟んでも、次の保存先へ渡す。#3780）。"""
    done = data.get(THREADS) if isinstance(data.get(THREADS), Mapping) else {}
    repo = store.repo_of(data)
    items = [_open_item(f, done.get(f.get("id")), repo) for f in _listed_findings(data)]
    slots = [(item, k) for item in items for k in _OPEN_TEXTS if isinstance(item[k], str)]
    for (item, k), cleaned in zip(slots, clean([item[k] for item, k in slots]) if slots else ()):
        item[k] = cleaned
    items += [{leftover_decide.PARKED: True, leftover_decide.Filed.URL: url} for url in _loose_urls(data)]
    payload = "[" + ", ".join("{" + ", ".join(f"{_open_value(k)}: {_open_value(v)}" for k, v in item.items()) + "}" for item in items) + "]"
    return f"{OPEN_MARK}{payload} -->"


def open_items(body: str) -> list[dict[str, Any]]:
    """記録のコメントに埋めた未解決の指摘の一覧（無い・読めなければ空）。`comment` が末尾に書いた行だけを読み、ほかの
    行（指摘の本文や見送った理由を埋めた表・注意）に同じ形があっても解釈しない（PR 3944 の r2-4）。"""
    # 書き出しの区切り（LF）だけで末尾の行を切る。`splitlines` は JSON にそのまま残る U+2028 などでも分け、末尾の行を
    # 読み損なう（PR 3944 の r3-3）。GitHub が CRLF へ変えた本文は行末の CR を外す
    last = body.rstrip().rsplit("\n", 1)[-1].rstrip("\r")
    found = _OPEN.fullmatch(last) if last else None
    if found is None:
        return []
    try:
        raw = json.loads(found.group("json"))
    except ValueError:
        return []
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
