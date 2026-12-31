"""サブコマンド `ndf models`: 起動のモデルと effort を選び、起動ごとの費用と成功率を集計する（#2944）。

    ndf models pick --layer <層> --name <作業の名前> [--runtime claude] [--unit <単位>] [--retry <理由>] [--args]
    ndf models report --since <日付> --until <日付> [--stage <工程>]

`pick` は `adapters.model_choice.launch_choice` の値を返す。既定は、値・出所・割り付け ID と CLI に渡す引数を結果 JSON の
items に載せる。`--args` を付けると、CLI に渡す引数を 1 行に 1 つずつ標準出力へ出す（引用符もエスケープも付けない）。`--args` の
失敗は標準出力に何も出さず、理由を標準エラーに書いて停止理由の終了コード（`precondition` など）で終える。

`report` は使用量ログを、呼ばれた時点で集計し直す。期間は JST の日付で、両端の日を含む（最後の日の翌日 0 時を含まない
上限にする）。集計の区分は確定仕様 ndf-launch-model-experiment.md の「入出力のコントラクト」にある。
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Optional

from ndf import cli
from ndf.adapters import model_choice, repo_ident
from ndf.contracts import causes, internal, result
from ndf.domains.records import jsonl, usage
from ndf.domains.records import usage_decide as ud

TOOL = cli.tool_of(__name__)
# 1 行 1 引数で出すフラグ
ARGS_FLAG = "--args"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="起動のモデルと effort を選ぶ")
    sub = p.add_subparsers(dest="command", required=True)
    pick = sub.add_parser("pick", help="層と作業の名前から、起動のモデルと effort を選ぶ")
    pick.add_argument("--layer", required=True, help="起動の層（worker・skill・judge・seat）")
    pick.add_argument("--name", required=True, help="作業の名前（worker の作業の名前・Skill の名前など）")
    pick.add_argument("--runtime", default="claude", help="ランタイム（claude か codex）")
    pick.add_argument("--unit", help="単位の ID（省けば割り付けない）")
    pick.add_argument("--retry", help="同じ失敗への 2 回目以降の起動の理由（省けば引き上げない）")
    pick.add_argument(ARGS_FLAG, action="store_true", help="CLI に渡す引数を 1 行に 1 つずつ出す（省けば結果 JSON）")
    report = sub.add_parser("report", help="使用量ログから、起動ごとの費用と成功率を集計する")
    report.add_argument("--since", type=date.fromisoformat, required=True, help="期間の最初の日（JST。YYYY-MM-DD）")
    report.add_argument("--until", type=date.fromisoformat, required=True, help="期間の最後の日（JST。YYYY-MM-DD）")
    report.add_argument("--stage", help="工程（impl など。省けばすべて）")
    return p


def _pick_command(a: argparse.Namespace) -> int:
    try:
        got = model_choice.launch_choice(a.layer, a.name, a.runtime, cwd=Path.cwd(), unit=a.unit, retry=a.retry)
    except internal.InternalError as exc:
        if not a.args:
            raise
        print(f"ndf {TOOL} pick: {exc}", file=sys.stderr)
        return causes.exit_code(exc.kind)
    args = got.cli_args()
    if a.args:
        sys.stdout.write("".join(f"{word}\n" for word in args))
        return 0
    item = {**got.row_fields(), "args": args}
    if a.unit is not None:  # 使用量ログの欄は割り付けた起動だけ unit を持つ。pick の結果には渡された単位を載せる
        item["unit"] = a.unit
    if got.stage is not None:
        item["stage"] = got.stage
    return result.emit(result.result(TOOL, result.OK, f"{a.layer} {a.name} の起動の値", items=[item]))


# --- report ------------------------------------------------------------------------------------------

# 起動の値の区分: 工程に続けて、その行の指定値とキー
SEGMENT = ("repo", "runtime", "mode", "requested_model", "effort")
# 期間の起動が無いときの表示
NO_RECORDS = "記録なし"


@dataclass
class _Tally:
    """区分 1 つの起動の値（行の期間）・リクエスト・ステップ・判定の数。"""

    launches: int = 0
    seconds: float = 0.0
    tokens: ud.Usage = field(default_factory=ud.Usage)
    cost: float = 0.0
    unpriced: int = 0
    mismatched: int = 0
    requests: int = 0
    succeeded: int = 0
    steps: int = 0
    retried: int = 0
    judged: int = 0
    rejudged: int = 0
    returned: int = 0


@dataclass(frozen=True)
class Span:
    """集計の期間。`since` を含み、`end`（最後の日の翌日の 0 時）を含まない。行の日時はマイクロ秒まで持つので、上限を含まない形にする。"""

    since: datetime
    end: datetime

    def has(self, row: Mapping[str, Any]) -> bool:
        return self.since <= datetime.fromisoformat(row["at"]) < self.end


def jst_span(since: date, until: date) -> tuple[datetime, datetime]:
    """日付の期間の JST の両端（`<since>T00:00:00+09:00` と、含まない上限の `<until の翌日>T00:00:00+09:00`）。"""
    return datetime.combine(since, time(0), ud.JST), datetime.combine(until + timedelta(days=1), time(0), ud.JST)


def _row_stage(row: Mapping[str, Any]) -> Optional[str]:
    """行の工程（層と作業の名前から引く）。層か名前の無い行と、表に無い組は None（区分に入れない）。"""
    if "layer" not in row or "name" not in row:
        return None
    try:
        return model_choice.stage_of(row["layer"], row["name"])
    except internal.InternalError:  # noqa: NDF401 ファイル: 知らない層の行は工程の無い行として集計に入れない
        return None


def _segment(row: Mapping[str, Any]) -> tuple:
    return (_row_stage(row), *(row[k] if k in row else None for k in SEGMENT))


def _rate(part: int, whole: int) -> Optional[float]:
    return part / whole if whole else None


def _same_model(requested: str, actual: str) -> bool:
    """指定どおりのモデルか。2 つが同じか、指定が `-` を含まない別名（`sonnet` など）で、実際の ID を `-` で区切った部分にある。"""
    return requested == actual or ("-" not in requested and requested in actual.split("-"))


def _add_launch(t: _Tally, row: Mapping[str, Any], cost: Optional[float]) -> None:
    t.launches += 1
    t.seconds += row["seconds"] if "seconds" in row else 0.0
    used = ud.usage_of(row["usage"])
    t.tokens = t.tokens.plus(used) if used is not None else t.tokens
    if cost is None:
        t.unpriced += 1
    else:
        t.cost += cost
    t.mismatched += "requested_model" in row and "model" in row and not _same_model(row["requested_model"], row["model"])


def _launch_end(row: Mapping[str, Any]) -> Optional[str]:
    return row["outcome"] if "outcome" in row else None


def _add_request(tally: Mapping[tuple, _Tally], group: Sequence[Mapping[str, Any]], rule: Mapping[str, Any]) -> None:
    """リクエスト 1 件。区分は拒否された行を除いた最初の行（すべて拒否なら最後の行）、結果は最後の行の `outcome`。

    拒否された行は、モデルを理由に拒否された起動の行（使用量ログの `model_refused` の欄を持つ行）。すべて拒否なら
    失敗に数え、判定のやり直し率では分母だけに数える。
    """
    success = rule["success_outcomes"]
    rows = sorted(group, key=lambda r: r["request_try"] if "request_try" in r else 1)
    valid = [r for r in rows if "model_refused" not in r]
    first = valid[0] if valid else rows[-1]
    t, last = tally[_segment(first)], _launch_end(rows[-1]) if valid else None
    if not valid or (last is not None and last not in rule["uncounted_outcomes"]):
        t.requests += 1
        t.succeeded += last in success
    if first["layer"] == "judge":
        t.judged += 1
        t.rejudged += bool(valid) and _launch_end(first) == "invalid" and len(valid) > 1
        t.returned += sum(_launch_end(r) == "invalid" for r in valid) >= 2


def _add_step(tally: Mapping[tuple, _Tally], group: Sequence[Mapping[str, Any]]) -> None:
    """ステップ 1 つ。区分は `attempt` が最も小さい行、やり直しは `attempt` が 2 以上の行があるか。"""
    t = tally[_segment(min(group, key=lambda r: r["attempt"] if "attempt" in r else 1))]
    t.steps += 1
    t.retried += any("attempt" in r and r["attempt"] >= 2 for r in group)


def _grouped(rows: Sequence[Mapping[str, Any]], key) -> list[list[Mapping[str, Any]]]:
    groups: dict[Any, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return list(groups.values())


def _last_in(group: Sequence[Mapping[str, Any]], span: Span) -> bool:
    return span.has(max(group, key=lambda r: r["at"]))


def _add_steps(tally: Mapping[tuple, _Tally], rows: Sequence[Mapping[str, Any]], span: Span, rule: Mapping[str, Any]) -> None:
    """最後の行が期間 `span` に入るステップを数える。ステップを持つ層は `rule` の `step_layers`。"""
    stepped = [r for r in rows if r["layer"] in rule["step_layers"] and "run_id" in r and "step" in r]
    for group in _grouped(stepped, lambda r: (r["run_id"], r["step"])):
        if _last_in(group, span):
            _add_step(tally, group)


def report_rows(usage_rows: Sequence[Mapping[str, Any]], span: Span, stage: Optional[str]) -> list[dict]:
    """起動の値・成功率・やり直し率の区分ごとの値（設計書の「期間と区分」の表）。`stage` が None ならすべての工程。"""
    rule = model_choice.records_rule()
    pairs = [(r, cost) for r, cost in ud.launch_rows(usage_rows) if "layer" in r and _row_stage(r) is not None]
    rows = [r for r, _ in pairs]
    tally: dict[tuple, _Tally] = defaultdict(_Tally)
    for row, cost in pairs:
        if span.has(row):
            _add_launch(tally[_segment(row)], row, cost)
    for group in _grouped(rows, lambda r: r["request_id"] if "request_id" in r else id(r)):
        if _last_in(group, span):
            _add_request(tally, group, rule)
    _add_steps(tally, rows, span, rule)
    return [_launch_item(k, t) for k, t in sorted(tally.items(), key=lambda kv: str(kv[0])) if stage in (None, k[0])]


def _launch_item(key: tuple, t: _Tally) -> dict:
    item = {"kind": "launch_group", "stage": key[0]} | {k: v for k, v in zip(SEGMENT, key[1:]) if v is not None}
    item |= {"launch_count": t.launches, "seconds": t.seconds, "tokens": t.tokens.as_dict(), "cost_usd": t.cost}
    item |= {"unpriced_launches": t.unpriced, "mismatched": t.mismatched, "requests": t.requests, "steps": t.steps}
    item |= {"success_rate": _rate(t.succeeded, t.requests), "retry_rate": _rate(t.retried, t.steps)}
    return item | {"judge_requests": t.judged, "judge_retry_rate": _rate(t.rejudged, t.judged), "judge_returned": t.returned}


def _report(a: argparse.Namespace) -> int:
    """使用量ログを読み、集計した結果を出す。期間の起動が無ければ「記録なし」。"""
    if a.since > a.until:
        raise internal.InternalError("invalid", f"--since（{a.since}）が --until（{a.until}）より後。開始日を終了日以前にして指定し直す")
    try:
        usage_rows, broken = jsonl.read_rows(usage.usage_log_path(), kind="usage")
    except model_choice.STORE_ERRORS as exc:
        raise internal.InternalError("precondition", f"使用量ログを読めない: {exc}") from exc
    items = report_rows(usage_rows, Span(*jst_span(a.since, a.until)), a.stage)
    period = f"{a.since}..{a.until}"
    summary = f"{period} の集計 {len(items)} 件" if items else f"{period}: {NO_RECORDS}"
    repo = repo_ident.repo_digest(repo_ident.repo_key(Path.cwd()))  # どの区分が今のリポジトリかを引く
    metrics = {"usage_rows": len(usage_rows), "broken_rows": len(broken), "repo": repo}
    return result.emit(result.result(TOOL, result.OK, summary, items=items, metrics=metrics))


def main(argv: list[str]) -> int:
    try:
        a = _parser().parse_args(argv)
    except SystemExit as exc:
        if exc.code in (0, None) or ARGS_FLAG not in argv:
            raise
        return causes.exit_code("invalid")  # --args の形は結果 JSON を出さない。使い方は argparse が標準エラーへ書いた
    return _report(a) if a.command == "report" else _pick_command(a)
