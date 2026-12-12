"""落ちを直す担当（作業 `ci-fix`・`fix`）の手順と確かめ（`core/worker.py` の部品。#4879 の決定 21）。

- 手順（`fix_rules`）: `ci-fix` には、変えた定義を期待値に直書きしたテストを探す手順（#3188）と、PR の変更によらない落ちの
  手順を、`fix` には後の手順だけを渡す
- 入力（`state_reads`）: 作業の定義の `reads` が挙げる保存先の結果のファイルのうち、在って読めるものを起動指示に載せる。
  落ちたチェックと開始時の先頭はステップの実行の時点で決まり、プランの差し込みの値（`inputs`）では渡せないためである。
  リンクと、ほかの利用者が書き換えか差し替えのできるファイルは載せない
- 記録（`record_missing`）: 済んだ結果ファイルに、探した語（`ci-fix`）と落ちの出所が無ければ、同じ会話で再起動させる
- 弱めた直し（`weakened`）: 起動の前の HEAD との差分で、テストのファイルを消したか skip の抑制コメントを足していれば、済んだ結果を
  判断が必要（`gate`）に変える（`hold_weakened`）。担当の自己申告では、テストを消した直しも済んだと返りうるためである。
  期待値を緩めたかは差分から決められないので、手順の文とレビューに任せる
- 比べる起点（`review_base`）: 起点を保存先の `BASE_FILE` に残し、弱めた直しが差分から消えるまで次の起動でも同じ起点と比べる。
  起点を起動のたびに今の HEAD へ進めると、もう一度起動するだけで前の起動の弱めた直しが差分から外れるためである

弱めた直しのファイルは結果の `items`（種類 `weakened_test`）に載せる。結果のコントラクトは `gaps` を `incomplete` の停止にだけ許す。
"""

from __future__ import annotations

import fnmatch
import json
import logging
import re
import shlex
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import git, git_parse
from ndf.contracts import facts, worker_paths
from ndf.contracts.exit_codes import GATE, OK, STOPPED
from ndf.contracts.worker_kinds import work_kinds
from ndf.core.worker_guard import WorkerError
from ndf.testing import declared, related, scoped

log = logging.getLogger(__name__)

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
# 弱めた直しを比べる起点の記録（保存先から）
BASE_FILE = "fix-base.json"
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
    "{compare}",
    "{find}",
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
# 手順 2・3 の文（`{compare}`・`{find}`）。手元でテストを打つプロジェクトと、CI に寄せる（`test.ci.only`）プロジェクトで分ける
_SAME_FAILURE = (
    "前からの落ちとするのは、落ちたテストがそのコミットに在り、今と同じ検査が同じ原因（同じアサーションか同じ例外）で落ちたと"
    "確かめたときだけである。テストのファイルが無い・依存が足りない・テストを集められない失敗は、同じ落ちではない"
)
LOCAL_STEPS = {
    "{compare}": (
        "2. 落ちたテストのファイルだけ（suite なら落ちた suite のコマンドだけ）を、読み取り用の作業場所"
        "（`git worktree add --detach {worktree} <コミット>`。そのパスが既に在れば、この実行で作ったものではないので触らずに、末尾に"
        "番号を足した別の名前で作る）を開始時の先頭とマージした側のコミットへ切り替えて打つ。`handoff` が"
        "無ければ、PR のマージ先との分岐点で打つ。手元で打てない（suite が無い・打つ Tool が無い）ときは、それらのコミットのチェックの"
        "結果を `gh` で読む。全体テストは打たない。終えたら、この実行で作った作業場所だけを `git worktree remove <パス>` で外す。"
        "拒まれたら強制の指定で消さずに残し、そのパスと `git status --short` が示す残った変更を summary に書く"
        "（強制の削除には人の承認が必要）"
    ),
    "{find}": (
        f"3. {_SAME_FAILURE}。手元で再現できなければ、そのコミットの CI の結果で確かめ、それでも確かめられなければ `preexisting` を"
        "偽にする。前からの落ちなら、読み取り用の作業場所で、落ちたテストのファイルだけで `git bisect run` を回す（テストが無いか打てない"
        "コミットは終了コード 125 で飛ばす）か、テストのファイルと、それが確かめるコードの `git log` を読み、落ちを持ち込んだコミットを"
        "特定する"
    ),
}
CI_STEPS = {
    "{compare}": (
        "2. このプロジェクトはテストを CI に寄せている（設定の `test.ci.only`）ので、過去のコミットのテストを手元で打たない。開始時の先頭と"
        "マージした側のコミット（`handoff` が無ければ、PR のマージ先との分岐点）のチェックの結果とログを `gh` で読む"
    ),
    "{find}": (
        f"3. {_SAME_FAILURE}。CI の結果が無いか、ログから確かめられなければ `preexisting` を偽にする。前からの落ちなら、テストのファイルと、"
        "それが確かめるコードの `git log` と、その間のコミットの CI の結果を読み、落ちを持ち込んだコミットを特定する"
    ),
}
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


def tests_left_to_ci(kind: str, cwd: Path) -> bool:
    """落ちを直す作業で、作業場所 `cwd` のプロジェクトの設定がテストを CI に寄せる（`test.ci.only`）なら真。"""
    return kind in FIX_KINDS and scoped.ci_only(declared.test_section(cwd))


def fix_rules(kind: str, state_dir: Path, ci_only: bool = False) -> tuple[str, ...]:
    """落ちを直す作業へ足す手順の文。ほかの作業種別は空。`ci_only` なら過去のコミットのテストを手元で打たせない。"""
    if kind not in FIX_KINDS:
        return ()
    steps = CI_STEPS if ci_only else LOCAL_STEPS
    worktree = shlex.quote(str(state_dir / ORIGIN_WORKTREE))
    origin = tuple((steps[line] if line in steps else line).replace("{worktree}", worktree) for line in ORIGIN_RULES)
    return (*SEARCH_RULES, "", *origin) if is_ci_fix(kind) else origin


def _hands_failure_over(name: str, raw: bytes) -> bool:
    """結果のファイルの本文が JSON で、`refactor.json` なら落ちを渡した停止か。"""
    try:
        body = json.loads(raw)
    except ValueError:  # noqa: NDF401 ファイル: 前のステップの失敗や書きかけは、担当が PR の CI から調べるので外すだけ
        return False
    if name != REFACTOR_FILE:
        return True
    cause = body.get("cause") if isinstance(body, dict) and body.get("status") == STOPPED else None
    return isinstance(cause, dict) and cause.get("kind") in HANDOFF_CAUSES


def _is_readable(wd: worker_paths.WorkDir, name: str) -> bool:
    """開いた保存先の `name` が在り、リンクでなく、ほかの利用者が書き換えられず、渡せる中身か。"""
    try:
        raw = worker_paths.read_bytes(wd, name, trusted=True)
    except worker_paths.EntryError as exc:
        log.warning("結果のファイルを起動指示に載せない", extra={"path": str(wd.path / name), "reason": str(exc)})
        return False
    return raw is not None and _hands_failure_over(name, raw)


def state_reads(kind: str, state_dir: Path) -> list[Path]:
    """作業の定義の `reads` が挙げる保存先のファイルのうち、在って読めるもの。定義に無い種類と、欄の無い作業は空。

    保存先とその祖先の項目をほかの利用者が差し替えられないと確かめてから（`check_unshared`）中身を検査する。検査の後に差し替え
    られないので、worker がパスで開く中身は検査した中身と同じである。中身そのものを起動指示に載せないのは、起動の引数 1 つの
    長さの上限を CI の結果が超えうるためである。確かめられない保存先のファイルは 1 つも載せない。"""
    spec = work_kinds()[kind] if kind in work_kinds() else {}
    names = spec["reads"] if "reads" in spec else ()
    if not names:
        return []
    try:
        with worker_paths.open_workdir(state_dir) as wd:
            worker_paths.check_unshared(wd)
            return [wd.path / name for name in names if _is_readable(wd, name)]
    except FileNotFoundError:  # 保存先がまだ無ければ読む結果も無い
        return []
    except (worker_paths.EntryError, OSError) as exc:
        log.warning("保存先の結果のファイルを起動指示に載せない", extra={"path": str(state_dir), "reason": str(exc)})
        return []


def rules_section(kind: str, state_dir: Path, ci_only: bool = False) -> str:
    """規則文へ足すセクション（手順と「読む結果のファイル」）。落ちを直さない作業種別は空。"""
    lines = list(fix_rules(kind, state_dir, ci_only))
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
    """弱めた直し。消したテストのファイル、テストとして集められない名前へ移したファイル（元と先）、skip の抑制コメントを足した
    テストのファイルと抑制コメントの組。どれも空なら偽。

    `unreadable` は差分を読めなかった理由（担当が履歴を書き換えたなど）で、確かめられないので当たったとみなす。"""

    deleted: tuple[str, ...] = ()
    moved: tuple[tuple[str, str], ...] = ()
    skipped: tuple[tuple[str, str], ...] = ()
    unreadable: str = ""

    def __bool__(self) -> bool:
        return bool(self.deleted or self.moved or self.skipped or self.unreadable)


class _Forms(NamedTuple):
    """`WEAKENING_FILE` の値。`names` は領域の表 `test-files` に無い名前の形、ほかは正規表現。"""

    names: tuple[str, ...]
    collected: tuple[re.Pattern[str], ...]
    markers: tuple[re.Pattern[str], ...]
    reasons: tuple[re.Pattern[str], ...]


@contracts.cached_reader
def _forms() -> _Forms:
    """`WEAKENING_FILE` を読む。欠けか形の誤りは `ContractError`。"""
    raw = contracts.load_json(WEAKENING_FILE)
    keys = ("test_paths", "collected_paths", "skip_markers", "reason_texts")
    values = [raw.get(k) if isinstance(raw, dict) else None for k in keys]
    if not all(_string_list(v) and v for v in values):
        raise contracts.ContractError(f"{WEAKENING_FILE} の {'・'.join(keys)} が空でない文字列の並びでない")
    names, *patterns = values
    try:
        return _Forms(tuple(names), *(tuple(re.compile(p) for p in group) for group in patterns))
    except re.error as exc:
        raise contracts.ContractError(f"{WEAKENING_FILE} の値を正規表現として読めない: {exc}") from None


def _is_test(path: str) -> bool:
    """テストのファイルか（関連するテストを選ぶ側と同じ `related.is_test_file` に、その表に無い名前の形を足す）。"""
    name = PurePosixPath(path).name
    return related.is_test_file(path) or any(fnmatch.fnmatchcase(name, n) for n in _forms().names)


def _is_collected(path: str) -> bool:
    """名前か保存先の形から、実行器がテストとして集めるファイルか。`tests/` の下の補助のファイルなどは偽。"""
    name = PurePosixPath(path).name
    shared = (r["pattern"] for r in facts.rows(related.TABLE, where="name") if "role" not in r or r["role"] != related.SUPPORT_ROLE)
    return any(fnmatch.fnmatchcase(name, n) for n in (*shared, *_forms().names)) or any(c.search(path) for c in _forms().collected)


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


def _saved_base(wd: worker_paths.WorkDir, cwd: Path) -> Optional[str]:
    """前の起動が残した、作業場所 `cwd` の起点。無いか別の作業場所のものなら None。壊れていれば `ValueError`。"""
    text = worker_paths.read_file(wd, BASE_FILE, owned=True)
    record = json.loads(text) if text is not None else {"cwd": None}
    if not isinstance(record, dict) or "cwd" not in record:
        raise ValueError("起点の記録の形が違う")
    if record["cwd"] != str(cwd):
        return None
    before = record.get("before")
    if not isinstance(before, str) or not git.FULL_SHA.fullmatch(before):
        raise ValueError("起点の記録のコミットが完全な SHA でない")
    return before


def review_base(kind: str, cwd: Path, state_dir: Path) -> Optional[str]:
    """弱めた直しを比べる起点。前の起動の直しがまだ審査中ならその起点、無ければ今の HEAD を残して返す。落ちを直さない作業種別は None。

    起動の前に残すので、途中で止まった起動のコミットも次の起動で比べる。読み書きできなければ、次の起動で弱めた直しを見落とす
    ので `WorkerError`（precondition。worker を起動しない）。"""
    head = head_before(kind, cwd)
    if head is None:
        return None
    try:
        with worker_paths.open_workdir(state_dir, create=True) as wd:
            if (held := _saved_base(wd, cwd)) is not None:
                return held
            worker_paths.write_file(wd, BASE_FILE, json.dumps({"cwd": str(cwd), "before": head}), owner_only=True)
    except (OSError, ValueError) as exc:  # `EntryError` は `ValueError`
        raise WorkerError("precondition", f"弱めた直しを比べる起点 {state_dir / BASE_FILE} を使えない: {exc}") from None
    return head


def _clear_base(state_dir: Path) -> None:
    """弱めた直しが無いと確かめた起点を消す。消せなければ次の起動が古い起点と比べるだけなので、知らせて続ける。"""
    try:
        with worker_paths.open_workdir(state_dir) as wd:
            worker_paths.remove_file(wd, BASE_FILE)
    except (worker_paths.EntryError, OSError) as exc:
        log.warning("弱めた直しを比べる起点を消せない", extra={"path": str(state_dir / BASE_FILE), "reason": str(exc)})


def _changed_files(repo: git.Git, before: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    """`before` から HEAD までに変わったファイルの、状態の 1 文字とパス（名前の変更と移動は元と先の 2 つ）。"""
    fields = iter(
        repo.run_bytes("diff", "-M", "--name-status", "-z", before, "HEAD", "--").decode("utf-8", git_parse.SURROGATE).split("\0")
    )
    for status in fields:
        if status:
            yield status[0], tuple(next(fields) for _ in range(2 if status[0] in "RC" else 1))


def _patches(repo: git.Git, before: str, changed: Sequence[tuple[str, tuple[str, ...]]]) -> list[list[str]]:
    """`changed`（`_changed_files` の並び）と同じ並びの、ファイルごとの差分の行。git の起動はファイルの数によらず 1 回。

    同じ範囲を同じ `-M` で読むと並びも同じなので、パスの引用を解かずに並びで対応させる。種類の変更（`T`。ファイルからリンクなど）
    だけは、消した差分と足した差分の 2 つに分かれる。"""
    raw = repo.run_bytes("diff", "-M", "-U0", "--submodule=short", *git.FIXED_DIFF, before, "HEAD", "--")
    sections: list[list[str]] = []
    for line in raw.decode("utf-8", "replace").split("\n"):
        if line.startswith("diff --git "):  # 本文の行は `+`・`-`・`\\` で始まる
            sections.append([])
        elif sections:
            sections[-1].append(line)
    counts = [2 if status == "T" else 1 for status, _ in changed]
    if sum(counts) != len(sections):
        raise git.GitError(f"差分のファイルの数が一覧と合わない（{len(sections)} 件と {sum(counts)} 件）")
    rest = iter(sections)
    return [[line for _ in range(n) for line in next(rest)] for n in counts]


def _marker_in(line: str) -> Optional[str]:
    """行に最初に見つけた skip の抑制コメント。"""
    return next((found.group(0) for marker in _forms().markers if (found := marker.search(line))), None)


def _suppression(line: str) -> str:
    """理由の文を除いた抑制の行。字下げと条件は残す（外した `if` や変えた条件は、外す範囲を変えるため）。"""
    for reason in _forms().reasons:
        line = reason.sub(lambda m: m["keep"], line)
    return line.rstrip(" \t\r(),;")


def _added_marker(patch: Sequence[str]) -> Optional[str]:
    """ファイル 1 つの差分（`-U0`）で新しく足した、最初の skip の抑制コメント。無ければ None。

    同じ変更箇所で消した行に、理由の文だけが違う抑制があれば、既存の抑制を保った変更なので数えない。"""
    kept: Counter[str] = Counter()
    in_hunk = False
    for line in patch:
        if line.startswith("@@"):
            kept, in_hunk = Counter(), True
            continue
        found = _marker_in(line[1:]) if in_hunk and line[:1] in ("+", "-") else None
        if found is None:
            continue
        key = _suppression(line[1:])
        if line[0] == "-":
            kept[key] += 1
        elif kept[key]:
            kept[key] -= 1
        else:
            return found
    return None


def weakened(cwd: Path, before: str) -> Weakening:
    """`before` から HEAD までの差分の弱めた直し。テストとして集められる名前への変更と移動は、弱めたとみなさない。"""
    try:
        repo = git.Git(git.Git(cwd).toplevel())
        if not repo.is_ancestor(before, "HEAD"):
            return Weakening(unreadable=f"起動の前の HEAD {before[:12]} が今の履歴に無い（履歴を書き換えた）")
        changed = list(_changed_files(repo, before))
        deleted = tuple(paths[0] for status, paths in changed if status == "D" and _is_test(paths[0]))
        moved = tuple((p[0], p[1]) for status, p in changed if status == "R" and _is_collected(p[0]) and not _is_collected(p[1]))
        if not any(status != "D" and _is_test(paths[-1]) for status, paths in changed):
            return Weakening(deleted, moved)
        marked = [
            (paths[-1], _added_marker(patch))
            for (status, paths), patch in zip(changed, _patches(repo, before, changed), strict=True)
            if status != "D" and _is_test(paths[-1])
        ]
        return Weakening(deleted, moved, tuple((path, marker) for path, marker in marked if marker is not None))
    except git.GitError as exc:
        return Weakening(unreadable=f"起動の前の HEAD {before[:12]} との差分を読めない: {exc}")


def weakened_items(cwd: Path, before: Optional[str]) -> list[dict[str, str]]:
    """弱めた直しの項目（結果の `items`）。落ちを直さない作業（`before` が None）は空。"""
    if before is None:
        return []
    found = weakened(cwd, before)
    rows = [(path, "テストのファイルを消した") for path in found.deleted]
    rows += [(path, f"テストとして集められない {to} へ移した") for path, to in found.moved]
    rows += [(path, f"skip の抑制コメント {marker} を足した") for path, marker in found.skipped]
    items = [{"kind": WEAKENED_ITEM, "path": path, "reason": reason} for path, reason in rows]
    return items + ([{"kind": WEAKENED_ITEM, "reason": found.unreadable}] if found.unreadable else [])


def hold_weakened(cwd: Path, before: Optional[str], state_dir: Path, report: Any) -> tuple[Any, list[dict[str, str]]]:
    """済んだ結果ファイル `report` の直しがテストを弱めていれば、判断が必要（gate）に変えたコピーと、当たったファイルの項目を返す。

    弱めていないか、済んでいないか、落ちを直さない作業（`before` が None）なら `report` のまま。弱めた直しが無いときだけ
    比べる起点を消し、残っていれば（済んでいない結果でも）次の起動へ持ち越す。"""
    if before is None:
        return report, []
    items = weakened_items(cwd, before)
    if not items:
        _clear_base(state_dir)
    if not items or not _succeeded(report):
        return report, []
    shown = "、".join(": ".join(i[k] for k in ("path", "reason") if k in i) for i in items[:SHOWN])
    more = f"ほか {len(items) - SHOWN} 件" if len(items) > SHOWN else ""
    accept = f"この直しを認めるなら {state_dir / BASE_FILE} を消す（残っている間は次の起動も同じ直しを調べる）"
    summary = f"テストを弱めた直しかを確かめる（{shown}{more}）。{accept}。worker の要約: {_said(report)}"
    return {**report, "status": GATE, "summary": summary}, items


def _said(report: Mapping[str, Any]) -> str:
    said = report.get("summary")
    return said if isinstance(said, str) and said else "（要約なし）"
