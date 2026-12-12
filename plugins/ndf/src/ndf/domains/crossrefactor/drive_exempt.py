"""cross-refactoring の当たらない判定の実行側（#5037。`drive` から分けた）。

- 担当の回答は `_ingest` が受け取った時点で検証して伏せ、保存してよい形だけを残す
- 項目の実行点（担当の起動と、NDF がテストのコードを動かす所）の始めに、項目の当たらない判定を今の定義で確かめ直す（`_enter_point`）。
  合わなくなれば項目を起点まで戻して見送り、照会できなければ変更を戻さずに続きの位置（`resume`）を残して止める
- 全体テストの前には、採った項目の判定をまとめて確かめる（`_recheck_adopted`）
- 落ちたキーと足したテストは、担当が名前を決めたファイルを含む。状態には項目の差分の中の番号で残す（`_shelved`・`_unshelved`）

`drive` を import しない（`drive` がこのモジュールを読む）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from enum import StrEnum, auto
from pathlib import PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import git, github, run_log
from ndf.core import production_merge
from ndf.domains.crossrefactor import final_gate, items_decide, launch, prompt_decide, symbols_decide, verify_decide
from ndf.domains.crossrefactor.drive_types import DriveStopped, Snapshot, _Run
from ndf.domains.records import environments, mvv
from ndf.domains.records import environments_decide as ed
from ndf.progress.gate import checks

Status = items_decide.Status


class Recheck(StrEnum):
    """当たらない判定の確かめ直しの結果。"""

    OK = auto()
    REVOKED = auto()
    UNREACHABLE = auto()


class _Unreachable(DriveStopped):
    """受理した判定が今も有効かを照会できずに止まった（実行し直すと止まった所から続く）。"""

    def __init__(self) -> None:
        super().__init__("github", _UNREACHABLE)


class Resume(NamedTuple):
    """項目を始める実行点と、同じ項目で終わった工程から引き継ぐ値。"""

    point: str
    carry: Mapping[str, Any]


# 定義を読めないときに、利用者が直すもの（停止の種類, 文）
_UNREADABLE = {
    ed.UnreadableCause.query_failed: (
        "github",
        "GitHub へ照会できない。ネットワークの障害か利用の上限なら解消してから、認証の失敗なら gh auth status を確かめて直してから実行し直す",
    ),
    ed.UnreadableCause.settings_broken: ("invalid", f"既定ブランチの {production_merge.PROJECT_FILE} を直す PR をマージしてから実行し直す"),
    ed.UnreadableCause.base_missing: (
        "invalid",
        f"ベースブランチを作るか、{production_merge.PROJECT_FILE} の branches.base を直してから実行し直す",
    ),
    ed.UnreadableCause.definition_invalid: (
        "invalid",
        "ndf records environments check で理由を確かめ、定義を直す PR を起点へマージしてから実行し直す",
    ),
}
_UNREACHABLE = "受理した当たらない判定が今も有効かを GitHub に照会できない。解消してから同じコマンドを実行し直すと、止まった所から続く"
_ADOPTED_REVOKED = "採った項目の当たらない判定が今の定義に合わなくなったため、テストを打たない"
# 定義を読めずに出力するときの注意
UNREAD_NOTE = "定義を読めないため、保存した後に定義へ足された値は伏せていない"
# 人が判断するまで進めない停止の種類と、その理由
NEEDS_HUMAN = "needs_human"
NEEDS_USER_ITEM = "担当が、承認の必要な操作の前で止まったため見送った"
NEEDS_USER_RUN = "担当が、承認の必要な操作の前で止まった"


def current_of(work: git.Git, hub: Any) -> ed.Definition:
    """今の定義。`hub` は作業場所から GitHub のクライアントを作る関数。作れなければ読めない定義を返す。"""
    try:
        return environments.current(hub(work))
    except (git.GitError, github.GitHubError) as exc:
        return environments.unread_github(exc)


def _read_definition(run: _Run) -> None:
    """実行の始めに定義を読んで置く。読めなければ、伏せる値が分からないので担当を起動する前に止める。"""
    run.snapshot = Snapshot.of(current_of(run.work, run.ports.github))
    cause = run.snapshot.definition.cause
    if cause is not None:
        kind, remedy = _UNREADABLE[cause]
        raise DriveStopped(kind, f"未公開環境の定義を読めない（{'、'.join(run.snapshot.definition.problems)}）。{remedy}")


def _scope_block(run: _Run) -> str:
    """担当の指示文に載せる、当たる範囲と定義のブロック。"""
    return ed.block((contracts.contracts_dir() / mvv.PRINCIPLES).read_text(encoding="utf-8"), run.snapshot.definition)


def cleaner_of(held: Snapshot) -> items_decide.Cleaner:
    """既知の形の秘密と、定義 `held` の値を伏せる関数。"""
    return lambda texts: held.mask(run_log.redact(list(texts)))


def _masker(run: _Run) -> items_decide.Cleaner:
    """出力を組むときの伏せ方（今の定義の組）。照会も、伏せ字の関数の作り直しもしない。"""
    return cleaner_of(run.snapshot)


# ---------------------------------------------------------------- 担当の回答の受け取り


def _item_files(run: _Run, item: Mapping[str, Any], head: str = "HEAD") -> list[str]:
    """項目の起点から `head` までに足すか変えたファイル（番号はこの並びの位置）。"""
    return run.work.changed_files(item["start"], head, "--diff-filter=AMR")


def _matched_tests(run: _Run, item: Mapping[str, Any], raw: Sequence[object]) -> dict[str, Any]:
    """担当が足したと回答したテストのうち、項目の差分にあるファイルの番号。パスは実行の中だけで持ち、一致しない値は数だけ残す。"""
    files = _item_files(run, item)
    named = [PurePosixPath(v.split("::")[0]).as_posix() for v in raw if isinstance(v, str)]
    picked = list(dict.fromkeys(files.index(n) for n in named if n in files))
    run.added_tests[item["id"]] = [files[i] for i in picked]
    return {"files": picked, "head": run.work.rev_parse("HEAD"), "dropped": sum(1 for n in named if n not in files)}


def _ingest(run: _Run, item: Optional[Mapping[str, Any]] = None) -> launch.Sanitizer:
    """担当の回答を保存してよい形にする関数。定義は呼んだ時点（起動の前）の組に固定する。

    範囲の検査は伏せる前の値で行い、その後に、検証した当たらない判定と伏せた自由記述だけを残す。`item` は起動した項目。
    """
    held = run.snapshot
    clean = cleaner_of(held)

    def judge(raw: object) -> list[dict[str, Any]]:
        return checks.judge_exemptions(raw, held.basis)

    def answer(got: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key in ("proposals", "items"):
            if isinstance(got.get(key), list):
                touched = symbols_decide.Touched.from_json(run.state["touched"])
                rows = [r for r in got[key] if isinstance(r, dict)]
                out[key] = [items_decide.kept_row(r, touched, clean, judge, held.definition.commit) for r in rows]
        if item is not None and isinstance(got.get("tests"), list):
            out["tests"] = _matched_tests(run, item, got["tests"])
        if got.get(prompt_decide.NEEDS_USER):
            out[prompt_decide.NEEDS_USER] = True
        return out

    return launch.Sanitizer(answer, clean)


def _added_tests(run: _Run, item: Mapping[str, Any], tests: Mapping[str, Any]) -> list[str]:
    """足したテストのファイル。実行の中の値が無い再開では、保存した時のコミットまでの差分を取り直して番号から引く。"""
    if item["id"] not in run.added_tests:
        files = _item_files(run, item, tests["head"])
        run.added_tests[item["id"]] = [files[i] for i in tests["files"]]
    return run.added_tests[item["id"]]


def _shelved(run: _Run, item: Mapping[str, Any], keys: Iterable[str]) -> dict[str, Any]:
    """落ちたキーの保存の形。項目の差分にあるファイルは `[<suite>, <番号>]`、ほかは担当が名付けていないのでキーのまま置く。"""
    listed = sorted(keys)
    if not listed:
        return {"head": "", "keys": []}
    at = {f: i for i, f in enumerate(_item_files(run, item))}
    out: list[Any] = []
    for key in listed:
        suite, _, path = key.partition(":")
        out.append([suite, at[path]] if path in at else key)
    return {"head": run.work.rev_parse("HEAD"), "keys": out}


def _unshelved(run: _Run, item: Mapping[str, Any], held: Mapping[str, Any]) -> frozenset[str]:
    """`_shelved` の形から落ちたキーへ戻す。番号は、保存した時のコミットまでの差分から引く。"""
    numbered = any(isinstance(k, list) for k in held["keys"])
    files = _item_files(run, item, held["head"]) if numbered else []
    return frozenset(verify_decide.failure_key(k[0], files[k[1]]) if isinstance(k, list) else k for k in held["keys"])


# ---------------------------------------------------------------- 項目を閉じる


def _reset(run: _Run, sha: str) -> None:
    run.work.run("reset", "-q", "--hard", sha)
    run.work.run("clean", "-q", "-fd")


def _close_item(run: _Run, item: dict[str, Any], status: Status, reason: str) -> None:
    item.update(status=status.value, reason=str(_masker(run)([reason])[0]))
    run.save()


def _undo_item(run: _Run, item: dict[str, Any], status: Status, reason: str) -> None:
    """項目の起点まで取り消してから、状態と理由を書いて閉じる。"""
    _reset(run, item["start"])
    _close_item(run, item, status, reason)


def _revoke_item(run: _Run, item: dict[str, Any], otherwise: str = "") -> None:
    """承認なしでは続けられない項目を、起点まで戻して見送る。受理した判定があれば失効にし、無ければ理由 `otherwise` を書く。"""
    if items_decide.accepted(item):
        item["exempt_state"] = items_decide.ExemptState.REVOKED.value
        otherwise = items_decide.exempt_reason(item)
    _undo_item(run, item, Status.DEFERRED, otherwise)


# ---------------------------------------------------------------- 確かめ直し


def _stale_items(run: _Run, items: Sequence[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
    """受理した当たらない判定が今の定義に合わなくなった項目。1 回の `recheck` で読み、読めなければ None。

    すべて合えば、読んだ定義の組に入れ替える（以後の担当の回収と出力は、足された値も伏せる）。
    """
    before = run.snapshot.definition
    commits = sorted({commit for i in items for commit, _ in items_decide.judgements(i)} - {before.commit})
    try:
        now, past = environments.recheck(run.ports.github(run.work), before, commits)
    except (git.GitError, github.GitHubError):  # noqa: NDF401 外部コマンド: GitHub のクライアントを作れなければ照会できないとして扱う
        return None
    accepted_at = {before.commit: before, **past}
    if now is None or any(d.state == ed.UNREADABLE for d in (now, *accepted_at.values())):
        return None
    broken = [
        i
        for i in items
        if not all(ed.target_unchanged(accepted_at[commit], now, r["environment"], r["target"]) for commit, r in items_decide.judgements(i))
    ]
    if not broken:
        run.snapshot = Snapshot.of(now, run.snapshot)
    return broken


def _recheck_item(run: _Run, item: dict[str, Any]) -> Recheck:
    """項目の当たらない判定を今の定義で確かめ直す。受理した判定が無ければ照会しない。失効したら項目を戻して見送る。"""
    if not items_decide.accepted(item):
        return Recheck.OK
    broken = _stale_items(run, [item])
    if broken is None:
        return Recheck.UNREACHABLE
    if broken:
        _revoke_item(run, item)
        return Recheck.REVOKED
    return Recheck.OK


def _checkpoint(run: _Run, item: dict[str, Any], point: str, carry: Mapping[str, Any]) -> Recheck:
    """実行点 `point` の始めに 1 回だけ確かめる。照会できなければ、続きの位置と引き継ぐ値 `carry` を項目に残す。"""
    got = _recheck_item(run, item)
    item.pop("resume", None)
    if got == Recheck.UNREACHABLE:
        item["resume"] = {"point": point, "head": run.work.rev_parse("HEAD"), "carry": dict(carry)}
        run.save()
    return got


def _enter_point(run: _Run, item: dict[str, Any], point: str, carry: Mapping[str, Any]) -> bool:
    """実行点へ入ってよいか。偽なら項目はもう閉じている。照会できなければ実行を止める。"""
    got = _checkpoint(run, item, point, carry)
    if got == Recheck.UNREACHABLE:
        raise _Unreachable()
    return got == Recheck.OK


def _held_point(run: _Run, item: dict[str, Any]) -> Optional[Resume]:
    """前の起動が残した続きの位置。無いか、その後にコミットが動いていれば None（起点から項目をやり直す）。"""
    held = item["resume"] if "resume" in item else None
    if held is None or held["head"] != run.work.rev_parse("HEAD"):
        item.pop("resume", None)
        return None
    return Resume(held["point"], held["carry"])


def _adopted_exempt(run: _Run) -> list[dict[str, Any]]:
    """採った項目のうち、受理した当たらない判定を持つもの。"""
    return [i for i in run.state_get("items", []) if i["status"] == Status.ADOPTED.value and items_decide.accepted(i)]


def _recheck_adopted(run: _Run) -> None:
    """実行全体でテストを動かす前に、採った項目の当たらない判定をまとめて確かめる。合わない・照会できなければ止める。"""
    items = _adopted_exempt(run)
    if not items:
        return
    broken = _stale_items(run, items)
    if broken is None:
        raise _Unreachable()
    if broken:
        raise DriveStopped(NEEDS_HUMAN, f"{_ADOPTED_REVOKED}: {', '.join(i['id'] for i in broken)}")


def _before_gate_tests(run: _Run) -> final_gate.BeforeTests:
    """最終ゲートへ渡す `_recheck_adopted`。止まれば `GateStopped` にして、最終ゲートの記録に残させる。"""

    def check() -> None:
        try:
            _recheck_adopted(run)
        except _Unreachable as exc:
            raise final_gate.Unreachable(exc.detail) from None
        except DriveStopped as exc:
            raise final_gate.GateStopped(exc.kind, exc.detail) from None

    return check


def _promise(run: _Run) -> str:
    """最終ゲートの直しとフレーキーなテストの直しの担当へ渡す約束（採った項目すべての判定）。"""
    return prompt_decide.pledge(_adopted_exempt(run), _scope_block(run))
