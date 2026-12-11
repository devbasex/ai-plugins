"""付け直し（Issue の親を替える）と戻し。

付け直す前に全件の今の親を読み、前の状態（before-<id>.json）を書いてから付け直す。親の無い課題は前の状態に
`null` で残り、戻すと親から外す（#2701）。前の状態を書けなければ 1 件も付け直さない。
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any, Optional

from ndf.domains.backlog import actions, issues_gh, state


class ReparentError(Exception):
    """plan の付け直しの形が違う・前の状態が無い。"""


def entries_of(plan: dict[str, Any]) -> list[tuple[int, Optional[int]]]:
    """plan の `reparent` を (番号, 新しい親か None) の列にする。"""
    got = plan["reparent"] if "reparent" in plan else []
    if not isinstance(got, list):
        raise ReparentError("reparent は [{number, parent}] の列で書く")
    out = []
    for e in got:
        if not isinstance(e, dict) or not isinstance(e.get("number"), int) or not isinstance(e.get("parent"), (int, type(None))):
            raise ReparentError(f"reparent の要素は number（整数）と parent（整数か null）を持つ: {e!r}")
        out.append((e["number"], e["parent"]))
    return out


def _move_all(
    gh: Any, issues: ModuleType, moves: list[dict[str, Any]], key_to: str, key_from: str
) -> tuple[list[int], list[dict[str, Any]]]:
    """`key_from` の親から `key_to` の親へ付け直す。失敗は貯めて返す（1 件の失敗で残りを止めない）。"""

    def move(m: dict[str, Any]) -> None:
        issues.set_parent(gh, m["number"], m[key_to], m[key_from])

    return actions.each_number(moves, move)


def _kept_before(repo: str, sd: Path, run_id: str) -> dict[int, Optional[int]]:
    """同じ実行の前の状態に残る変更前の親。打ち直しで今の親（付け直した後の親）に上書きしない。"""
    saved = state.read(sd, "backlog-before", None, id=run_id)
    if not isinstance(saved, dict) or saved.get("repo") != repo or not isinstance(saved.get("moves"), list):
        return {}
    return {m["number"]: m["before"] for m in saved["moves"] if isinstance(m, dict) and isinstance(m.get("number"), int) and "before" in m}


def apply(
    gh: Any, sd: Path, plan: dict[str, Any], run_id: str, issues: ModuleType = issues_gh, repo: Optional[str] = None
) -> dict[str, Any]:
    """plan の付け直しを反映する。前の状態のパスと、付け直した・失敗した Issue を返す。`repo` は記録の名前空間（省けば GitHub のリポジトリ）。"""
    entries = entries_of(plan)
    if not entries:
        return {"applied": [], "failed": [], "before": None}
    space = gh.repo if repo is None else repo
    kept = _kept_before(space, sd, run_id)
    moves = [{"number": n, "now": issues.parent_of(gh, n), "after": parent} for n, parent in entries]
    record = [{"number": m["number"], "before": kept[m["number"]] if m["number"] in kept else m["now"], "after": m["after"]} for m in moves]
    path = state.write(sd, "backlog-before", {"repo": space, "run": run_id, "moves": record}, id=run_id)
    done, failed = _move_all(gh, issues, moves, "after", "now")
    return {"applied": done, "failed": failed, "before": str(path)}


def revert(gh: Any, sd: Path, run_id: str, issues: ModuleType = issues_gh, repo: Optional[str] = None) -> dict[str, Any]:
    """前の状態へ戻す。今の親を読み直し、前の親（無ければ親なし）へ付け直す。"""
    saved = state.read(sd, "backlog-before", None, id=run_id)
    if not isinstance(saved, dict) or not isinstance(saved.get("moves"), list):
        raise ReparentError(f"付け直しの前の状態が無い: 実行 {run_id}")
    space = gh.repo if repo is None else repo
    if saved.get("repo") != space:
        raise ReparentError(f"前の状態は {saved.get('repo')} のもので、{space} へは戻さない")
    moves = [{"number": m["number"], "before": m["before"], "now": issues.parent_of(gh, m["number"])} for m in saved["moves"]]
    done, failed = _move_all(gh, issues, moves, "before", "now")
    return {"reverted": done, "failed": failed}
