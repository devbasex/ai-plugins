"""完了報告とリファクタリング計画のコメントの本文。純粋な関数だけを置く。

- 計画のコメントは PR へ載せる項目の表（番号・対象・状態・理由）と予算の行で、結果の出口（完了・止まった）で書く。
  前に書いた本文と同じなら書かない（`unchanged`）
- 完了報告は手元の作業場所の logs へ置く文書で、項目の表に加えて見送りの理由別の件数・工程別の所要・予算と安全網・
  成立の判定・フレーキーの直し・最終ゲートの記録を持つ
- どちらも初めに `masked_view` を通し、状態の写しと停止理由を今の定義で伏せてから組む（#5037）
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from ndf import identity
from ndf.domains.crossrefactor.items_decide import CARRIED, Cleaner, Status, accepted, exempt_reason, judgements
from ndf.progress import model

MARKER = f"<!-- {identity.FIXED_WORDS['entrypoint']}:cross-refactoring-plan -->"
STATUS_TEXT = {Status.OPEN: "未着手", Status.ADOPTED: "採った", Status.REVERTED: "戻した", Status.DEFERRED: "見送った"}


# 写しの中で伏せない欄（NDF が決めた値だけを持ち、表示の組み立てが値を読む）
_OWN_VALUES = frozenset({"id", "status", "exempt_state", "from", "start", "head", *CARRIED[:2]})


def cleaned(value: Any, clean: Cleaner) -> Any:
    """入れ子の値の中の文字列を `clean` に通した写し。"""
    if isinstance(value, str):
        return str(clean([value])[0])
    if isinstance(value, Mapping):
        return {k: v if k in _OWN_VALUES else cleaned(v, clean) for k, v in value.items()}
    return [cleaned(v, clean) for v in value] if isinstance(value, (list, tuple)) else value


def _shown_keys(held: Any) -> list[str]:
    """落ちたキーの表示の形。項目の差分にあるファイルは、名前の代わりに差分の中の番号で出す。前のバージョンの並びはそのまま出す。"""
    keys = held["keys"] if isinstance(held, Mapping) else held
    return [k if isinstance(k, str) else f"{k[0]}:#{k[1]}" for k in keys]


def _masked_row(row: Mapping[str, Any], clean: Cleaner) -> dict[str, Any]:
    """項目か見送りの行の写し。`path`・`symbol` は、保存した時点で伏せた表示用の値があればそれを元にする。"""
    shown: dict[str, Any] = {k: row[f"shown_{k}"] for k in ("path", "symbol") if f"shown_{k}" in row}
    if "history" in row:
        shown["history"] = [_shown_keys(h) for h in row["history"]]
    if "inherited" in row:
        shown["inherited"] = _shown_keys(row["inherited"])
    return dict(cleaned({k: v for k, v in {**row, **shown}.items() if not k.startswith("shown_") and k != "resume"}, clean))


def masked_view(state: Mapping[str, Any], outcome: str, clean: Cleaner) -> tuple[dict[str, Any], str]:
    """出力に使う状態の写しと停止理由。担当の書いた文と名前を `clean` で伏せる。元の状態は書き換えない。"""
    view = dict(state)
    for key in ("items", "skipped"):
        if key in view:
            view[key] = [_masked_row(r, clean) for r in _rows(state, key)]
    for key in ("final", "flaky_fixes"):
        if key in view:
            view[key] = cleaned(view[key], clean)
    return view, str(clean([outcome])[0])


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _field(row: Mapping[str, Any], key: str) -> Any:
    """状態の行のキーの値。無ければ空の文字列（表に空欄として出す）。"""
    return row[key] if key in row and row[key] is not None else ""


def _rows(state: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    value = state[key] if key in state else None
    return list(value) if isinstance(value, list) else []


def _row_reason(item: Mapping[str, Any]) -> str:
    """表の理由の欄。当たらない判定を持つ項目は、受理したものは残す形の文だけ、見送ったものは固定の理由だけを載せる。"""
    if accepted(item):
        return "、".join(model.exempt_text(r) for _, r in judgements(item))
    return exempt_reason(item) if "exempt_state" in item else str(_field(item, "reason"))


def _exempt_section(items: Sequence[Mapping[str, Any]], repo: str) -> list[str]:
    """受理した当たらない判定の一覧。受理したときの定義のコミットごとにまとめる。無ければ空。"""
    lines = model.exempt_lines(model.ExemptView.of(pair for i in items if accepted(i) for pair in judgements(i)), repo)
    return ["", *lines] if lines else []


def _item_rows(items: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = ["| 番号 | 対象 | 要約 | 状態 | 理由 |", "| --- | --- | --- | --- | --- |"]
    for i in items:
        status = str(i["status"])
        shown = STATUS_TEXT[status] if status in STATUS_TEXT else status
        rows.append(
            f"| {i['id']} | `{_cell(i['path'])}` の `{_cell(i['symbol'])}` | {_cell(i['title'])} | {shown} | {_cell(_row_reason(i))} |"
        )
    return rows


def _budget_line(state: Mapping[str, Any]) -> str:
    budget = state["budget"] if "budget" in state else None
    net = state["safety_net"] if "safety_net" in state else None
    if not isinstance(budget, Mapping):
        return "予算: 計画の担当が見積りを返さなかったため、予算で選んでいない"
    line = f"予算: {budget['minutes']} 分"
    if budget["extended_to"] is not None:
        line += f"（{budget['extended_to']} 分へ延ばした。{budget['reason']}）"
    if isinstance(net, Mapping):
        line += f"・安全網 {float(net['limit_minutes']):.0f} 分のうちコーディングの CLI の累計 {float(net['used_seconds']) / 60:.1f} 分"
    return line


def plan_comment(pr: int, state: Mapping[str, Any], outcome: str, clean: Cleaner = list, repo: str = "") -> str:
    """PR へ載せるリファクタリング計画のコメントの本文。`repo` は定義へのリンクに使う `<所有者>/<リポジトリ>`。"""
    state, outcome = masked_view(state, outcome, clean)
    items = _rows(state, "items")
    lines = [MARKER, f"## リファクタリング計画（PR #{pr}）", "", f"結果: {outcome}", "", _budget_line(state), ""]
    lines += _item_rows(items) if items else ["採る項目は無い。"]
    lines += _exempt_section(items, repo)
    return "\n".join(lines) + "\n"


def plan_comment_digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _skipped_lines(state: Mapping[str, Any]) -> list[str]:
    reasons = Counter(str(_field(s, "reason")) for s in _rows(state, "skipped"))
    reasons.update(str(_field(i, "reason")) for i in _rows(state, "items") if i["status"] == Status.DEFERRED)
    return [f"- {why or '理由なし'}: {n} 件" for why, n in sorted(reasons.items())] or ["- 無し"]


def _phase_lines(state: Mapping[str, Any]) -> list[str]:
    seconds = state["phase_seconds"] if "phase_seconds" in state else {}
    return [f"- {phase}: {float(s):.0f} 秒" for phase, s in sorted(seconds.items())] or ["- 無し"]


def _judge_lines(items: Sequence[Mapping[str, Any]]) -> list[str]:
    out = []
    for i in items:
        for j in _rows(i, "feasibility"):
            verdict = {True: "成立する", False: "成立しない", None: "判定できない"}[j["feasible"]]
            out.append(f"- {i['id']}: {verdict}（{j['by']}。{_field(j, 'reason')}）")
    return out or ["- 無し"]


def _flaky_lines(state: Mapping[str, Any]) -> list[str]:
    return [
        f"- {f['key']}: {f['result']}" + (f"（{f['commit']}）" if _field(f, "commit") else "") for f in _rows(state, "flaky_fixes")
    ] or ["- 無し"]


def report(pr: int, state: Mapping[str, Any], outcome: str, clean: Cleaner = list, repo: str = "") -> str:
    """完了報告の本文（Markdown）。引数は `plan_comment` と同じ。"""
    state, outcome = masked_view(state, outcome, clean)
    items = _rows(state, "items")
    final = state["final"] if "final" in state else None
    lines = [f"# cross-refactoring の完了報告（PR #{pr}）", "", f"結果: {outcome}", "", _budget_line(state), "", "## 項目", ""]
    lines += _item_rows(items) if items else ["採る項目は無い。"]
    lines += _exempt_section(items, repo)
    lines += ["", "## 見送り（理由別）", "", *_skipped_lines(state), "", "## 工程別の所要", "", *_phase_lines(state)]
    lines += ["", "## 成立の判定", "", *_judge_lines(items), "", "## フレーキーなテストの直し", "", *_flaky_lines(state)]
    lines += ["", "## 最終ゲート", "", f"- {final}" if final else "- 未実施"]
    return "\n".join(lines) + "\n"
