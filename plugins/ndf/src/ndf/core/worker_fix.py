"""落ちを直す担当（作業 `ci-fix`・`fix`）の手順と確かめ（`core/worker.py` の部品。#4879 の決定 21）。

- 手順（`fix_rules`）: `ci-fix` には、変えた定義を期待値に直書きしたテストを探す手順（#3188）と、PR の変更によらない落ちの
  手順を、`fix` には後の手順だけを渡す
- 入力（`state_reads`）: 作業の定義の `reads` が挙げる保存先の結果のファイルのうち、在って読めるものを起動指示に載せる。
  落ちたチェックと開始時の先頭はステップの実行の時点で決まり、プランの差し込みの値（`inputs`）では渡せないためである
- 記録（`record_missing`）: 済んだ結果ファイルに、探した語（`ci-fix`）と落ちの出所が無ければ、同じ会話で再起動させる
- 弱めた直し（`weakened`）: 起動の前の HEAD との差分で、テストのファイルを消したか skip の抑制コメントを足していれば、済んだ結果を
  判断が必要（`gate`）に変える（`hold_weakened`）。担当の自己申告では、テストを消した直しも済んだと返りうるためである。
  期待値を緩めたかは差分から決められないので、手順の文とレビューに任せる

弱めた直しのファイルは結果の `items`（種類 `weakened_test`）に載せる。結果のコントラクトは `gaps` を `incomplete` の停止にだけ許す。
"""

from __future__ import annotations

import fnmatch
import json
import re
import shlex
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import git, git_parse
from ndf.contracts import facts
from ndf.contracts.exit_codes import GATE, OK, STOPPED
from ndf.contracts.worker_kinds import work_kinds
from ndf.core.worker_guard import WorkerError
from ndf.testing import related

# CI の落ちを直す作業と、落ちを直す作業のすべて
FIX_KINDS = tuple(kind for kind, kind_def in work_kinds().items() if "reads" in kind_def)
# 期待値の直書きを探した記録のキー（結果ファイルの metrics の下。#3188）
SEARCH_RECORD = "expectation_search"
# 落ちの出所の記録のキー（同上。#4879）
ORIGIN_RECORD = "failure_origin"
# `ndf refactor run` の結果の写し。落ちを渡した停止の種類のときだけ読む（古い写しや別の理由の停止を読ませない）
REFACTOR_FILE = "refactor.json"
HANDOFF_CAUSES = ("pr_ci_failed", "pr_local_failed")
# テストのファイルの形と skip の抑制コメントの保存先
WEAKENING_FILE = "worker/test-weakening.json"
# 前からの落ちかを確かめる読み取り用の作業場所（保存先から）
ORIGIN_WORKTREE = Path("work") / "before"
# 弱めた直しの項目の種類と、`gate` の要約に名前を載せる件数
WEAKENED_ITEM = "weakened_test"
SHOWN = 5

SEARCH_RULES = (
    "## CI の修正の手順",
    "- 落ちたテストが期待値に持つ定義（工程の並び・定数・語の一覧など）のうち、この変更で変えたものを、作業の前のコミットとの差分から特定する",
    "- 変えた定義の値（足した・外した・並べ替えた語や要素）を `git grep -n` でテストの保存先から探し、期待値に直書きしているテストを"
    "落ちたテストと一緒に直す。CI で落ちていないテストでも、同じ値を直書きしていれば直す",
    f"- 結果ファイルの metrics.{SEARCH_RECORD} に、探した語（terms。文字列の並び。変えた定義が無ければ空の並び）と"
    "見つけたテストのファイル（files。無ければ空の並び）を書く",
)
ORIGIN_RULES = (
    "## 前からの落ちの手順",
    "落ちは、この PR の変更によらないこと（PR の開始時の先頭かベースブランチから入った落ち）もある。どちらの落ちも直す。",
    "1. 「読む結果のファイル」があれば読み、落ちたチェックか suite の名前を得る。`refactor.json` があれば `metrics.handoff` から、"
    "開始時の先頭（`start_head`）・マージの記録（`merges`。マージした側のコミットは `theirs`）・自分のコミットの組（`own`）・"
    "落ちた suite（`suites`）を得る",
    "2. 落ちたテストのファイルだけ（suite なら落ちた suite のコマンドだけ）を、読み取り用の作業場所"
    "（`git worktree add --detach {worktree} <コミット>`）を開始時の先頭とマージした側のコミットへ切り替えて打つ。`handoff` が"
    "無ければ、PR のマージ先との分岐点で打つ。手元で打てない（suite が無い・打つ Tool が無い）ときは、それらのコミットのチェックの"
    "結果を `gh` で読む。全体テストは打たない。終えたら `git worktree remove --force {worktree}` で外す",
    "3. どこかで落ちていれば前からの落ちとする。読み取り用の作業場所で、落ちたテストのファイルだけで `git bisect run` を回すか、テストの"
    "ファイルと、それが確かめるコードの `git log` を読み、落ちを持ち込んだコミットを特定する",
    "4. 原因を直すコミットを作業場所に足す。期待値を変えてよいのは、原因のコミットが意図して変えた仕様に合わせて、同じ強さの別の値へ"
    "書き直すときだけである",
    "5. してはいけないこと: 自分のコミットの組（`own`）に無いコミットを `git revert`・`git reset` で打ち消す。期待値を緩める（完全一致を"
    "部分一致にする・比べる値を減らす・許す幅を広げる）。テストを消す。skip・xfail で外す。コミットの履歴を書き換える。テストを消すか "
    "skip の抑制コメントを足した直しは、`ndf worker run` が差分から見つけて判断が必要（gate）に変える",
    "6. 直せない（認証・外部のサービスの障害・人の判断が必要な仕様の食い違い）なら、直さずに status を `gate` にし、理由と、落ちを"
    "持ち込んだコミットを summary に書いて返す",
    f"7. 結果ファイルの metrics.{ORIGIN_RECORD} に、`preexisting`（前からの落ちか。真偽）・`checks`（直した落ちの名前の並び）・"
    "`introduced_by`（落ちを持ち込んだコミットの並び。この PR の変更による落ちなら空でよい）・`fixed_by`（足したコミットの並び）を書く",
)
# 済んだ結果ファイルに記録が無いときに再起動する文（記録のキー → 文）
RECORD_PROMPTS = {
    SEARCH_RECORD: f"結果ファイルの metrics.{SEARCH_RECORD} に、期待値の直書きを探した語（terms）と見つけたテストのファイル（files）が必要。",
    ORIGIN_RECORD: f"結果ファイルの metrics.{ORIGIN_RECORD} に、落ちの出所（preexisting・checks・introduced_by・fixed_by）が必要"
    "（preexisting が真なら introduced_by を空にしない）。",
}


# --- 手順と入力 -------------------------------------------------------------------------------


def is_ci_fix(kind: str) -> bool:
    """CI の落ちを直す作業なら真（期待値の直書きを探す記録が加わる）。"""
    return kind == "ci-fix"


def fix_rules(kind: str, state_dir: Path) -> tuple[str, ...]:
    """落ちを直す作業へ足す手順の文。ほかの作業種別は空。"""
    if kind not in FIX_KINDS:
        return ()
    worktree = shlex.quote(str(state_dir / ORIGIN_WORKTREE))
    origin = tuple(line.replace("{worktree}", worktree) for line in ORIGIN_RULES)
    return (*SEARCH_RULES, "", *origin) if is_ci_fix(kind) else origin


def _readable(path: Path) -> bool:
    """結果のファイルが読めて、`refactor.json` なら落ちを渡した停止か。"""
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 前のステップの失敗や書きかけは、担当が PR の CI から調べるので外すだけ
        return False
    if path.name != REFACTOR_FILE:
        return True
    cause = body.get("cause") if isinstance(body, dict) and body.get("status") == STOPPED else None
    return isinstance(cause, dict) and cause.get("kind") in HANDOFF_CAUSES


def state_reads(kind: str, state_dir: Path) -> list[Path]:
    """作業の定義の `reads` が挙げる保存先のファイルのうち、在って読めるもの。定義に無い種類と、欄の無い作業は空。"""
    spec = work_kinds()[kind] if kind in work_kinds() else {}
    names = spec["reads"] if "reads" in spec else ()
    return [path for name in names if _readable(path := state_dir / name)]


def rules_section(kind: str, state_dir: Path) -> str:
    """規則文へ足すセクション（手順と「読む結果のファイル」）。落ちを直さない作業種別は空。"""
    lines = list(fix_rules(kind, state_dir))
    if reads := state_reads(kind, state_dir):
        lines += ["", "## 読む結果のファイル", *(f"- {shlex.quote(str(path))}" for path in reads)]
    return "\n".join(lines)


# --- 済んだ結果の記録 -------------------------------------------------------------------------


def _string_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _result_record(report: Any, name: str, keys: tuple[str, ...]) -> Optional[dict[str, Any]]:
    """結果ファイルの `metrics` の記録 `name`。`keys` のどれかが文字列の並びでなければ None。"""
    metrics = report.get("metrics") if isinstance(report, dict) else None
    record = metrics.get(name) if isinstance(metrics, dict) else None
    return record if isinstance(record, dict) and all(_string_list(record.get(k)) for k in keys) else None


def search_record(report: Any) -> Optional[dict[str, list[str]]]:
    """解いた結果ファイル `report` の、期待値の直書きを探した記録（探した語 `terms` と見つけたテストのファイル `files`）。

    形が違えば None（探していないとみなす）。変えた定義が無い修正は語を空の並びで書く。"""
    record = _result_record(report, SEARCH_RECORD, ("terms", "files"))
    return {"terms": record["terms"], "files": record["files"]} if record is not None else None


def _succeeded(report: Any) -> bool:
    return isinstance(report, dict) and report.get("status") == OK


def origin_missing(report: Any) -> bool:
    """済んだ（status が ok の）結果に、形の合う落ちの出所の記録が無ければ真。前からの落ちなら持ち込んだコミットが必要。"""
    if not _succeeded(report):
        return False
    record = _result_record(report, ORIGIN_RECORD, ("checks", "introduced_by", "fixed_by"))
    if record is None or not isinstance(record.get("preexisting"), bool):
        return True
    return record["preexisting"] and not record["introduced_by"]


def records_of(kind: str) -> tuple[str, ...]:
    """済んだ結果ファイルに必要な記録のキー。落ちを直さない作業種別は空。"""
    if kind not in FIX_KINDS:
        return ()
    return (SEARCH_RECORD, ORIGIN_RECORD) if is_ci_fix(kind) else (ORIGIN_RECORD,)


def record_missing(kind: str, report: Any) -> bool:
    """済んだ結果ファイルに、作業種別 `kind` に必要な記録のどれかが無ければ真。判断が必要・できなかった結果は偽。"""
    if kind not in FIX_KINDS or not _succeeded(report):
        return False
    return origin_missing(report) or (is_ci_fix(kind) and search_record(report) is None)


def record_prompt(kind: str) -> str:
    """記録の無い結果ファイルを書き直させる、再起動の文。"""
    return "".join(RECORD_PROMPTS[name] for name in records_of(kind)) + "調べて結果ファイルを書き直してから応答を終える"


# --- 弱めた直し -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Weakening:
    """弱めた直し。消したテストのファイルと、skip の抑制コメントを足したテストのファイルと抑制コメントの組。どれも空なら偽。

    `unreadable` は差分を読めなかった理由（担当が履歴を書き換えたなど）で、確かめられないので当たったとみなす。"""

    deleted: tuple[str, ...] = ()
    skipped: tuple[tuple[str, str], ...] = ()
    unreadable: str = ""

    def __bool__(self) -> bool:
        return bool(self.deleted or self.skipped or self.unreadable)


class _Forms(NamedTuple):
    """テストのファイルの形（ディレクトリの名前とファイル名の形）と、skip の抑制コメント。"""

    dirs: frozenset[str]
    names: tuple[str, ...]
    markers: tuple[re.Pattern[str], ...]


@contracts.cached_reader
def _forms() -> _Forms:
    """`WEAKENING_FILE` と領域の表 `test-files` から読む。欠けか形の誤りは `ContractError`。"""
    raw = contracts.load_json(WEAKENING_FILE)
    paths, markers = (raw.get(k) if isinstance(raw, dict) else None for k in ("test_paths", "skip_markers"))
    if not (_string_list(paths) and _string_list(markers) and paths and markers):
        raise contracts.ContractError(f"{WEAKENING_FILE} の test_paths・skip_markers が空でない文字列の並びでない")
    try:
        compiled = tuple(re.compile(m) for m in markers)
    except re.error as exc:
        raise contracts.ContractError(f"{WEAKENING_FILE} の skip_markers を正規表現として読めない: {exc}") from None
    shared = [r["pattern"] for r in facts.rows(related.TABLE, where="name") if "role" not in r or r["role"] == "test"]
    names = (*(p for p in paths if not p.endswith("/")), *shared)
    return _Forms(frozenset(p.rstrip("/") for p in paths if p.endswith("/")), names, compiled)


def _is_test(path: str) -> bool:
    forms, p = _forms(), PurePosixPath(path)
    return not forms.dirs.isdisjoint(p.parts[:-1]) or any(fnmatch.fnmatchcase(p.name, n) for n in forms.names)


def head_before(kind: str, cwd: Path) -> Optional[str]:
    """起動の前の作業場所の HEAD。落ちを直さない作業種別は None。

    HEAD か弱めた直しの形を読めなければ、直しを後で確かめられないので `WorkerError`（precondition。worker を起動しない）。"""
    if kind not in FIX_KINDS:
        return None
    try:
        _forms()
        return git.Git(cwd).rev_parse("HEAD")
    except contracts.ContractError as exc:
        raise WorkerError("precondition", f"弱めた直しの形を読めない: {exc}") from None
    except git.GitError as exc:
        raise WorkerError("precondition", f"作業 {kind} の作業場所 {cwd} の HEAD を読めない: {exc}") from None


def _changed_files(repo: git.Git, before: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    """`before` から HEAD までに変わったファイルの、状態の 1 文字とパス（名前の変更と移動は元と先の 2 つ）。"""
    fields = iter(
        repo.run_bytes("diff", "-M", "--name-status", "-z", before, "HEAD", "--").decode("utf-8", git_parse.SURROGATE).split("\0")
    )
    for status in fields:
        if status:
            yield status[0], tuple(next(fields) for _ in range(2 if status[0] in "RC" else 1))


def _added_marker(repo: git.Git, before: str, paths: tuple[str, ...]) -> Optional[str]:
    """ファイル 1 つの差分で足した行に、最初に見つけた skip の抑制コメント。無ければ None。"""
    # パスは字のまま読ませる（`[id].test.ts` を pathspec の形と読ませない）
    raw = repo.run_bytes("diff", "-M", "-U0", *git.FIXED_DIFF, before, "HEAD", "--", *(f":(literal){p}" for p in paths))
    in_hunk = False
    for line in raw.decode("utf-8", "replace").split("\n"):
        in_hunk = in_hunk or line.startswith("@@")
        if not (in_hunk and line.startswith("+")):
            continue
        for marker in _forms().markers:
            if found := marker.search(line[1:]):
                return found.group(0)
    return None


def weakened(cwd: Path, before: str) -> Weakening:
    """`before` から HEAD までの差分の弱めた直し。名前の変更と移動は、消したとも抑制コメントを足したともみなさない。"""
    try:
        repo = git.Git(git.Git(cwd).toplevel())
        if not repo.is_ancestor(before, "HEAD"):
            return Weakening(unreadable=f"起動の前の HEAD {before[:12]} が今の履歴に無い（履歴を書き換えた）")
        changed = [(status, paths) for status, paths in _changed_files(repo, before) if _is_test(paths[-1])]
        deleted = tuple(paths[0] for status, paths in changed if status == "D")
        marked = ((paths[-1], _added_marker(repo, before, paths)) for status, paths in changed if status != "D")
        return Weakening(deleted, tuple((path, marker) for path, marker in marked if marker is not None))
    except git.GitError as exc:
        return Weakening(unreadable=f"起動の前の HEAD {before[:12]} との差分を読めない: {exc}")


def _weakened_items(found: Weakening) -> list[dict[str, str]]:
    """弱めた直しの項目（結果の `items`）。"""
    rows = [(path, "テストのファイルを消した") for path in found.deleted]
    rows += [(path, f"skip の抑制コメント {marker} を足した") for path, marker in found.skipped]
    items = [{"kind": WEAKENED_ITEM, "path": path, "reason": reason} for path, reason in rows]
    return items + ([{"kind": WEAKENED_ITEM, "reason": found.unreadable}] if found.unreadable else [])


def hold_weakened(cwd: Path, before: Optional[str], report: Any) -> tuple[Any, list[dict[str, str]]]:
    """済んだ結果ファイル `report` の直しがテストを弱めていれば、判断が必要（gate）に変えたコピーと、当たったファイルの項目を返す。

    弱めていないか、済んでいないか、落ちを直さない作業（`before` が None）なら `report` のまま。"""
    if before is None or not _succeeded(report):
        return report, []
    items = _weakened_items(weakened(cwd, before))
    if not items:
        return report, []
    shown = "、".join(": ".join(i[k] for k in ("path", "reason") if k in i) for i in items[:SHOWN])
    more = f"ほか {len(items) - SHOWN} 件" if len(items) > SHOWN else ""
    summary = f"テストを弱めた直しかを確かめる（{shown}{more}）。worker の要約: {_said(report)}"
    return {**report, "status": GATE, "summary": summary}, items


def _said(report: Mapping[str, Any]) -> str:
    said = report.get("summary")
    return said if isinstance(said, str) and said else "（要約なし）"
