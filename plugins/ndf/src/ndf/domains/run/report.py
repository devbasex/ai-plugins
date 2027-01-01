"""`ndf run` の記録（`record`）から、Issue ごとの時間と費用を集計する（`ndf run --report`。#5768）。

着手からマージまでの時間は、最初の工程の始まりから、工程の定義の `lead_until` の工程（マージ）が通った時まで。まだ通っていなければ None。
工程ごとの時間は、同じ工程（直す工程も）を行った時間の合計。時間はすべて秒。
時間の内訳（`breakdown`。#6070）は、最初の工程の始まりから最後の工程の終わりまでを、AI の作業・検査・CI の待ち・merge queue・
人の回答の待ち・止まり・その他に分ける。工程の間の空きは、前の工程が承認の回答を待って止まった（`held`）なら人の回答の待ち、ほかは止まり。
マージの工程は、マージを頼んでマージされるのを待ち始めた時刻（`queued`）の前を CI の待ち、後を merge queue にする。
バージョンごとの集計は、Issue の最後の工程を行った NDF のバージョン（記録の `times` の `version`。無い前の記録は None）で Issue を分けて足す。
JSON のファイルに記録していた前の形の記録（`<保存先>/<番号>.json`）も、耐久ワークフローの記録の無い Issue なら読む。
止まりから再開までの時間（#6068）は、記録の `resumes` から 1 回ごとに出す。再開していない止まりと承認待ちは数えない。
週ごとの集計（#6304）は、Issue をマージした週（マージまで通っていなければ最後に終わった工程の週。ISO 8601 の週、UTC）で分けて足し、
着手からマージまでの中央値・費用の中央値・手戻り率を、記録のある前の週と比べた差を添える。AI を使わない。
手戻り率は、マージした Issue のうち、PR の本文（記録の `summary`）に原因の PR を `Caused-by: #<番号>` の行で書いたものの割合（#5801）。書かれていなければ数えないだけで止めない。
群ごとの集計（#6567）は、A/B テストの群（記録の `arm`）で Issue を分け、見当違いの数（レビューの `critical`・`major` の指摘と直した回数）・
直す回数の上限で止まった割合・費用の中央値・着手からマージまでの中央値・`fresh` に戻した呼び出しの割合を出す（`ab_decide.arm_summary`）。
群を割り当てていない Issue は数えない。
工程ごとの使用量（#7196）は、工程の記録（`times`）の `step_spent` と `ai_calls` から、工程別（`by_step`）と、工程を行った NDF のバージョン別（`by_version_step`）に出す。
呼び出しと応答の回数は、記録した工程の分だけを数え、どの回も記録していなければ None（0 と見せない）。
フィーチャートグルごとの集計（#6709）は、工程の記録（`times` の `features`）に残したフラグの値で Issue を On と Off に分け、
時間・費用の中央値と手戻り率・見当違いの数を出す。フラグを引く工程まで進んでいない Issue と、途中で値の変わった Issue は数えない。
PR を出してからマージまでの時間（#6824）は、最初に通った PR の工程（`pr`）の終わりから、着手からマージまでと同じ終わりまで。PR の工程の無い定義なら None。
ドラフトの期間と人の承認を待つ時間は含める（記録にドラフトにした時刻が無い。人の回答の待ちは時間の内訳の `human` で別に見られる）。
取り消し（#6824）は、既定ブランチの履歴でマージした PR を revert した PR かコミット（`reverts`）。行の `reverted_by` は、履歴を読めなければ None。
週ごとの差は、比べる 2 つの週のどちらかでマージまで通った Issue が `COMPARABLE` 件より少なければ空にする。時間が縮んでも、どれかの数値（取り消しの割合を含む）が
悪くなった週は改善（`improved`）にしない。
進み具合（`ndf run --status`。#5864）は、流している途中に別のプロセスから記録を読むだけで返す。形のバージョンは `STATUS_VERSION`。
流している行は、スロットの状態（`slot`）を持ち、マージの工程にいれば、その中で何をしているか（`merge_phase`）を持つ（#6766）。
"""

from __future__ import annotations

import json
import os
import re
import socket
import statistics
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Optional

from ndf import process_start
from ndf.core import settings, tracker
from ndf.domains.run import (
    ab_decide, after_merge, check_waits, claims, condition_route, detach, flow, leftover, order, outage, queue_slot, queued, record, retention, reviews, spend,
    step_progress, stops, talks, test_waits,
)  # fmt: skip


# `ndf run` が Issue ごとに作るブランチ（作業ブランチと、検証ブランチへの PR の短命ブランチ `run/<番号>-for-<検証ブランチ>`）
_BRANCH = re.compile(r"^run/(\d+)(?:-for-.+)?$")
# 不具合の直しの PR の本文で、原因になった PR を示す 1 行（`build.md` が書かせる）
CAUSE = re.compile(r"^Caused-by: #(\d+)\s*$", re.MULTILINE)


def causes(summary: str) -> list[int]:
    """PR の本文から、原因として書かれた PR の番号を出てきた順に返す。"""
    return [int(n) for n in CAUSE.findall(summary)]


def _seconds(start: str, end: str) -> int:
    return int((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())


# 時間の内訳の分け方: 工程 → 分類。無い工程はその他
AI, CHECK, CI, QUEUE, HUMAN, STOP, OTHER = "ai", "check", "ci", "queue", "human", "stopped", "other"
KINDS = (AI, CHECK, CI, QUEUE, HUMAN, STOP, OTHER)
_KIND = {
    **dict.fromkeys(("mode", "build", "docs", "write_tests", "write_design", "switch_build", "switch_deploy"), AI),
    **dict.fromkeys(("need_review", "review", "read_guides", "review_docs", "review_criteria", "split", "split_built"), AI),
    **dict.fromkeys(("fix", "fix_docs", "resolve"), AI),
    **dict.fromkeys(("check", "check_docs"), CHECK),
    **dict.fromkeys(("merge", "rerun_ci", "verify", "deploy"), CI),
}


def breakdown(times: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """工程の記録 `times` の時間の内訳（分類 → 秒）。終わっていない工程は数えない。"""
    out = dict.fromkeys(KINDS, 0)
    last: Optional[Mapping[str, Any]] = None
    for t in times:
        if last is not None and last["end"]:
            out[HUMAN if "held" in last else STOP] += max(0, _seconds(last["end"], t["start"]))
        if not t["end"]:
            last = None
            continue
        kind = HUMAN if "held" in t else _KIND[t["step"]] if t["step"] in _KIND else OTHER
        if "queued" in t:
            out[QUEUE] += max(0, _seconds(t["queued"], t["end"]))
            out[kind] += max(0, _seconds(t["start"], t["queued"]))
        else:
            out[kind] += _seconds(t["start"], t["end"])
        last = t
    return out


def last_version(times: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """Issue の最後の工程を行った NDF のバージョン。記録していなければ None。"""
    found = [t["version"] for t in times if "version" in t and t["version"]]
    return found[-1] if found else None


def features_used(times: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """工程の記録 `times` に残るフィーチャートグルの、名前 → 値 `value` と決めたスコープ `scope`（最後に引いたもの）。
    工程によって値が違ったフラグの値は None（On と Off のどちらの側にも数えない）。"""
    out: dict[str, dict[str, Any]] = {}
    for t in times:
        for name, got in (t[settings.FEATURES] if settings.FEATURES in t else {}).items():
            changed = name in out and out[name]["value"] != got["value"]
            out[name] = {**got, "value": None} if changed else dict(got)
    return out


def _usage_sum(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """AI を呼んだ工程の記録（`times` の要素）の、行った回数・呼び出しと応答の回数・換算の額・トークンの量の合計。"""
    calls = [c for t in runs for c in (t[flow.AI_CALLS] if flow.AI_CALLS in t else [])]
    turns = [c[spend.TURNS] for c in calls if c[spend.TURNS] is not None]
    spent = [t[flow.STEP_SPENT] for t in runs]
    return {
        "runs": len(runs),
        "calls": len(calls) if calls else None,
        "turns": sum(turns) if turns else None,
        "usd": round(sum(s[spend.USD] for s in spent), 4),
        "tokens": spend.summed(s[spend.TOKENS] for s in spent),
    }


def step_usage(times: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """工程の記録 `times` の、AI を呼んだ工程の使用量（#7196）。工程を行ったバージョンと工程の組ごとに、初めて行った順で並べる。"""
    groups: dict[tuple[Optional[str], str], list[Mapping[str, Any]]] = {}
    for t in times:
        if flow.STEP_SPENT in t:
            groups.setdefault((t.get("version"), t["step"]), []).append(t)
    return [{"version": version, "step": step, **_usage_sum(g)} for (version, step), g in groups.items()]


def _added(values: Sequence[Optional[int]]) -> Optional[int]:
    """読めた値の和。どれも読めなければ None。"""
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def per_step(items: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> list[dict[str, Any]]:
    """集計した行の工程の使用量（`step_usage`）を `keys`（`step` か、`version` と `step`）で分けた合計と、1 つの Issue に新しく読ませた量の
    中央値（`new_read_median`）。`keys` の最後（工程）の中は、新しく読ませた量の多い順に並べる（#7196）。"""
    groups: dict[tuple[Any, ...], dict[str, list[Mapping[str, Any]]]] = {}
    for i in items:
        for used in i["step_usage"]:
            groups.setdefault(tuple(used[k] for k in keys), {}).setdefault(i["name"], []).append(used)
    out = []
    for key, by_issue in groups.items():
        rows = [u for g in by_issue.values() for u in g]
        out.append(
            {
                **dict(zip(keys, key, strict=True)),
                "issues": len(by_issue),
                "runs": sum(u["runs"] for u in rows),
                **{k: _added([u[k] for u in rows]) for k in ("calls", "turns")},
                "usd": round(sum(u["usd"] for u in rows), 4),
                "tokens": spend.summed(u["tokens"] for u in rows),
                "new_read_median": _rounded(statistics.median, [sum(map(spend.new_read, g)) for g in by_issue.values()]),
            }
        )
    return sorted(out, key=lambda r: (*(str(r[k]) for k in keys[:-1]), -spend.new_read(r)))


def _read_cell(row: Mapping[str, Any]) -> str:
    """表の、工程ごとに新しく読ませた量の列（例: `build=213k docs=93k`）。"""
    total: Counter[str] = Counter()
    for used in row["step_usage"]:
        total[used["step"]] += spend.new_read(used)
    return " ".join(f"{step}={spend.short_count(n)}" for step, n in total.items()) or "-"


# PR を出す工程（PR を出してからマージまでの始まり）
PR_STEP = "pr"


def _milestones(times: Sequence[Mapping[str, Any]], until: str) -> dict[str, Any]:
    """工程の記録 `times` の、着手と最初に通った PR の工程から、最後に通った工程 `until`（マージ）までの秒と、それが入る週。
    `until` が通っていなければ秒は None で、週は最後に終わった工程の週。"""
    ended = [t for t in times if t["end"]]
    merged = [t["end"] for t in ended if t["step"] == until and t["ok"]]
    if not merged:
        return {"lead_seconds": None, "pr_to_merge_seconds": None, "week": week_of(ended[-1]["end"]) if ended else None}
    opened = [t["end"] for t in ended if t["step"] == PR_STEP and t["ok"]]
    return {
        "lead_seconds": _seconds(times[0]["start"], merged[-1]),
        "pr_to_merge_seconds": _seconds(opened[0], merged[-1]) if opened else None,
        "week": week_of(merged[-1]),
    }


def row(data: Mapping[str, Any], until: str) -> dict[str, Any]:
    """1 つの Issue の記録を集計した 1 行。`until` は着手からマージまでの終わりにする工程。"""
    steps: Counter[str] = Counter()
    for t in data["times"]:
        if t["end"]:
            steps[t["step"]] += _seconds(t["start"], t["end"])
    reached = _milestones(data["times"], until)
    return {
        "kind": "issue",
        "name": f"#{data['issue']}",
        "result": data.get("status"),
        "pr": data.get("pr"),
        "lead_seconds": reached["lead_seconds"],
        "pr_to_merge_seconds": reached["pr_to_merge_seconds"],
        "reverted_by": None,  # 既定ブランチの履歴を読んで足す（`reverts.with_reverts`）
        "steps": dict(steps),
        "breakdown": breakdown(data["times"]),
        "version": last_version(data["times"]),
        "step_usage": step_usage(data["times"]),
        "week": reached["week"],
        **{k: data[k] for k in flow.SPENT},
        "repairs": data["repairs"],
        "docs_repairs": data["docs_repairs"],
        "mode": data.get("mode"),
        "resume_seconds": [_seconds(r["stopped_at"], r["resumed_at"]) for r in data["resumes"]],
        "causes": causes(data["summary"]) if "summary" in data else [],  # AI が書く前に止まった記録には本文が無い
        **ab_decide.measures(data),  # A/B テストの群と比べる数（#6567）
        "features": features_used(data["times"]),
        "wrong": reviews.wrong_findings(data) + data["repairs"],
    }


def issue_records(folder: Path, numbers: Sequence[int] = ()) -> list[dict[str, Any]]:
    """`folder` の記録（DBOS）を Issue の番号の順に読む。`numbers` を渡せばその Issue だけ。書き込みの排他を取らない。"""
    wanted = set(numbers)
    found = record.read_all(folder, wanted) if wanted else record.read_all(folder)
    marks = outage.waiting_marks(folder)
    return [
        {**flow.first_record(n), **(found[n] if n in found else {"step": claims.STEP}), **_waiting_back(marks.get(n))}
        for n in sorted({*found, *marks})
        if not wanted or n in wanted
    ]


def _waiting_back(mark: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """接続が戻るのを待つマーカー（`outage.waiting_marks`）を、記録に重ねる値にする。着手のロックを待つ間は、記録がまだ無いか前の回のままなので、
    マーカーを置いたプロセスが流しているものとして読む（#7640）。マーカーが無ければ空。"""
    return {} if mark is None else {**mark, "status": flow.RUNNING}


def legacy_records(folder: Path, numbers: Sequence[int] = ()) -> dict[int, dict[str, Any]]:
    """JSON のファイルに記録していた前の形の記録（`<保存先>/<番号>.json`。番号 → 記録）。`numbers` を渡せばその Issue だけ。読めないファイルは飛ばす。"""
    wanted = set(numbers)
    found: dict[int, dict[str, Any]] = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        if not path.stem.isdigit() or (wanted and int(path.stem) not in wanted):
            continue
        data = _legacy_file(path)
        if isinstance(data, dict):
            found[int(path.stem)] = {**flow.first_record(int(path.stem)), **data, "issue": int(path.stem)}
    return found


def _legacy_file(path: Path) -> Any:
    """前の形の記録のファイルの中身。読めなければ None（壊れた前の記録は集計に入れないだけにする）。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 壊れた前の記録は集計に入れないだけにする
        return None


def rows(folder: Path, until: str, numbers: Sequence[int] = ()) -> list[dict[str, Any]]:
    """`folder` の記録を Issue の番号の順に集計する。`numbers` を渡せばその Issue だけ。耐久ワークフローの記録の無い Issue は前の形の記録を読む。"""
    found = {**legacy_records(folder, numbers), **{d["issue"]: d for d in issue_records(folder, numbers)}}
    return [row(found[n], until) for n in sorted(found)]


def time_and_stop_sums(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """集計した行の、時間の内訳の合計と、止めた実行（`stopped`・`stopped_by_user`）の費用の合計。"""
    stopped = [i for i in items if i["result"] in (flow.STOPPED, flow.USER_STOP)]
    return {
        "breakdown_seconds": {k: sum(i["breakdown"][k] for i in items) for k in KINDS},
        "stopped": len(stopped),
        "stopped_usd": round(sum(i["usd"] for i in stopped), 4),
        "usd_estimated": round(sum(i["usd_estimated"] for i in items), 4),
    }


def per_version(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """バージョンごとの Issue の数・時間の内訳の合計・費用の合計と、マージまで終わった Issue の中央値（`medians`）。"""
    groups: dict[Optional[str], list[Mapping[str, Any]]] = {}
    for i in items:
        groups.setdefault(i["version"], []).append(i)
    return [
        {"version": v, "issues": len(g), **medians(g), **time_and_stop_sums(g), "usd": round(sum(i["usd"] for i in g), 4)}
        for v, g in sorted(groups.items(), key=lambda kv: str(kv[0]))
    ]


def per_arm(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """A/B テストの群ごとの、Issue の数・直す回数の上限で止まった割合・費用の中央値・戻した割合（`ab_decide.arm_summary`）と、
    見当違いの数の合計・着手からマージまでの中央値（#6567）。群を割り当てた Issue が無ければ空。"""
    return [
        {
            "arm": arm,
            **ab_decide.arm_summary(g),
            "wrong": sum(i["wrong"] for i in g),
            "lead_seconds_median": medians(g)["lead_seconds_median"],
        }
        for arm, g in ab_decide.by_arm(items).items()
    ]


def per_feature(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """フィーチャートグルの On と Off ごとの、Issue の数・費用の合計・見当違いの数の合計と、マージまで終わった Issue の中央値と
    手戻り率（`medians`）。フラグの名前の順で、On を先に並べる。フラグを引いた Issue が無ければ空（#6709）。"""
    groups: dict[tuple[str, bool], list[Mapping[str, Any]]] = {}
    for i in items:
        for name, used in i["features"].items():
            if used["value"] is not None:
                groups.setdefault((name, used["value"]), []).append(i)
    return [
        {
            "feature": name,
            "value": value,
            "issues": len(g),
            "usd": round(sum(i["usd"] for i in g), 4),
            "wrong": sum(i["wrong"] for i in g),
            **medians(g),
        }
        for (name, value), g in sorted(groups.items(), key=lambda kv: (kv[0][0], not kv[0][1]))
    ]


def week_of(moment: str) -> str:
    """UTC の ISO 8601 の時刻が入る ISO 8601 の週（`2026-W51`）。"""
    year, week, _ = datetime.fromisoformat(moment).astimezone(timezone.utc).isocalendar()
    return f"{year}-W{week:02d}"


# 週ごとに前の週と比べる MVV の数値（どれも大きいほど悪い）と、人が読む名前
WEEKLY_NAMES = {
    "lead_seconds_median": "着手からマージまでの中央値（秒）",
    "pr_to_merge_seconds_median": "PR を出してからマージまでの中央値（秒）",
    "usd_median": "費用の中央値（USD）",
    "rework_rate": "手戻り率",
    "reverted_rate": "取り消した PR の割合",
}
WEEKLY_KEYS = tuple(WEEKLY_NAMES)
# 前の週と比べるのに必要な、両方の週のマージまで通った Issue の数（少ない週の中央値と割合は 1 件で大きく振れる）
COMPARABLE = 3


def is_few(*merged: int) -> bool:
    """マージまで通った Issue の数のどれかが、中央値と割合を比べるには少ないか。"""
    return min(merged) < COMPARABLE


def per_week(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """週ごとの Issue の数・費用の合計と中央値・手戻り率・取り消し（`medians`）に、記録のある前の週との差（`change`）と改善したか（`improved`）を添える。
    週の分からない Issue（終わった工程が無い）は数えない。どちらかの週に値が無いか、マージまで通った Issue が `COMPARABLE` 件より少なければ差は None。"""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for i in items:
        if i["week"]:
            groups.setdefault(i["week"], []).append(i)
    out: list[dict[str, Any]] = []
    for w, g in sorted(groups.items()):
        got = {"week": w, "issues": len(g), "usd": round(sum(i["usd"] for i in g), 4), **medians(g)}
        if out:
            prev = out[-1]
            got["compared_with"] = prev["week"]
            few = is_few(got["merged"], prev["merged"])
            got["change"] = {k: None if few or got[k] is None or prev[k] is None else round(got[k] - prev[k], 4) for k in WEEKLY_KEYS}
            got["improved"] = improved(got["change"])
        out.append(got)
    return out


def improved(change: Mapping[str, Optional[float]]) -> bool:
    """前の週との差が、どれかの数値で良くなり、どの数値も悪くなっていないか。時間が縮んでも取り消しの割合が増えれば改善にしない。"""
    known = [v for v in change.values() if v is not None]
    return any(v < 0 for v in known) and not any(v > 0 for v in known)


# 進み具合の形のバージョン。項目を消すか意味を変えるときに上げ、足すだけなら上げない（nd-factory が読む公開の形）
STATUS_VERSION = 1
# 使用量の無い進み具合の行の、使用量の項目の値（#6351）
NOTHING_USED: dict[str, Any] = {k: flow.first_record(0)[k] for k in flow.SPENT}
# 表の使用量の列（キャッシュの読み取りと、従量の接続で払った額を分ける。1 つのセルに収めると表の幅で注記が切れる）
USED_COLUMNS: tuple[Any, ...] = (
    ("トークン", spend.tokens_cell),
    ("キャッシュの読み取り", spend.cache_cell),
    ("従量の費用", spend.paid_cell),
)
# 記録は進行中のままで、進めていたプロセスが無い（落ちた・Ctrl+C）
LOST = "lost"
# NDF の新しいバージョンのために止まった `ndf run` の、進み具合に添える値（動いていた・新しいバージョンと `bin/ndf`）のキー（#5966）
NEWER_VERSION = "newer_version"


def owner_alive(data: Mapping[str, Any]) -> bool:
    """記録を進めていたプロセスが動いているか。開始時刻も同じかで、pid の使い回しと区別する。生存を確かめられない記録は動いているとみなす。
    番号の無い記録は前のバージョンのもので、落ちたとみなす。記録はリポジトリの中にあり、別のホストの記録は作り直す前のコンテナのもの
    なので落ちたとみなす（そのホストの pid をこのホストで確かめない。#6151）。"""
    if "pid" not in data or data.get("host") != socket.gethostname():
        return False
    return process_start.still_running(data["pid"], data.get("pid_start")) is not False


def owner_confirmed(data: Mapping[str, Any]) -> bool:
    """記録を進めていたプロセスが、このホストで動いていると確かめられるか。確かめられない記録は偽（`owner_alive` と違い、動いているとみなさない）。"""
    here = "pid" in data and data.get("host") == socket.gethostname()
    return here and process_start.still_running(data["pid"], data.get("pid_start")) is True


def busy_elsewhere(data: Mapping[str, Any]) -> bool:
    """記録が進行中で、進めているのがこのプロセスでない動いているプロセスか（同じ Issue を 2 つのプロセスで進めない。#5855）。"""
    mine = data.get("pid") == os.getpid() and data.get("host") == socket.gethostname()
    return data.get("status") == flow.RUNNING and not mine and owner_alive(data)


def branch_in_use(folder: Path, branch: str, main: Path) -> bool:
    """`branch` が、実行中の `ndf run`（このプロセスも含む）の Issue のものか。片付け（`worktree.sweep`）が消さずに残す（#5981）。

    新しいバージョンで起動し直すために止まった Issue（記録の `relaunch`）も、すぐに続きを流すので実行中とみなす。
    `main` の設定が `redmine` なら、`<branch_prefix><番号>-` で始まる名前もその Issue のものとみなす（#7045）。"""
    found = _BRANCH.match(branch)
    number = int(found[1]) if found else tracker.run_issue(branch, main)
    data = record.read(folder, number) if number is not None else None
    if data is None:
        return False
    return detach.relaunching(data) is not None or (data.get("status") == flow.RUNNING and owner_alive(data))


def status_row(data: Mapping[str, Any], shown: Callable[[int], str] = tracker.issue_ref) -> dict[str, Any]:
    """1 つの Issue の進み具合。状態の語は `ndf run` の結果の items の `result` と同じで、落ちたプロセスの記録は `lost`。
    最後に変わった時刻は記録の `updated_at`（記録を変えるたびに書く）。`shown` は、待つ理由に出す相手の番号を人が読む文に書く形にする関数。"""
    state = flow.issue_result(data)
    if state == flow.RUNNING and not owner_alive(data):
        state = LOST
    out = {
        "kind": "issue",
        "name": f"#{data['issue']}",
        "result": state,
        "mode": data.get("mode"),
        "step": data.get("step"),
        "reason": data.get("reason"),
        "pr": data.get("pr"),
        **{k: data[k] for k in flow.SPENT},
        "started_at": data["times"][0]["start"] if data["times"] else None,
        "updated_at": data.get("updated_at"),
    }
    if state == flow.RUNNING and data.get("waiting"):  # マージの前で先の PR などを待っている（#6271）
        out["waiting"] = data["waiting"]
        out["reason"] = order.waiting_text(data["waiting"], datetime.now(timezone.utc), shown)
    out |= condition_route.route_item(data)
    if unwritten := data.get(after_merge.UNWRITTEN):  # マージの後の書き込みのうち、書けなかったもの（#7801）
        out[after_merge.UNWRITTEN] = unwritten
    if state == flow.WAITING:
        out["approval"] = data["approval"]
    if state == flow.STOPPED:  # 閉じた後に片付けが残るかを見分ける（#6671）
        out["merged"] = pr_merged(data)
    if state == flow.USER_STOP:  # 止める求めを書いた側（#6397）
        out["halted_by"] = data.get("halted_by")
    if state == flow.PARTIAL:
        out["unmet"] = data["unmet"]
        out[leftover.CODE] = leftover.code_left(data)
        out[leftover.CONDITIONS] = data.get(leftover.CONDITIONS)
    if (moved := detach.relaunching(data)) is not None:
        out[NEWER_VERSION] = moved
    return out


# マージの工程の中で何をしているか（`merge_phase`。#6766）: AI が衝突を解く・AI が CI の失敗を直す・AI の前にスロットを取り直すのを待つ・
# ほかの Issue のマージかデフォルトブランチの直しを待つ・CI とマージを待つ
RESOLVING, FIXING, WAITING_SLOT, WAITING_OTHERS, WAITING_CI = "resolving_conflict", "fixing", "waiting_slot", "waiting_others", "waiting_ci"
# 記録の `waiting` の種類 → マージの工程の中の待ち
_WAIT_PHASE = {queue_slot.KIND: WAITING_SLOT, order.TURN: WAITING_OTHERS, order.RESOLVE: WAITING_OTHERS, order.BASE: WAITING_OTHERS}


def merge_phase(data: Mapping[str, Any], waiting: Optional[Mapping[str, Any]]) -> str:
    """マージの工程にいる記録 `data` が、その中で何をしているか。`waiting` は行の待ち。始めて終わっていない工程の記録が
    マージの工程の衝突を解く工程か直す工程なら AI が動いており、ほかは待ちの種類で分け、待ちが無ければ CI とマージを待つ。"""
    times = data["times"]
    doing = times[-1]["step"] if times and not times[-1]["end"] else None
    merge = _merge_step(data.get("mode"))
    if doing is not None and doing == merge.get(flow.CONFLICT):
        return RESOLVING
    if doing is not None and doing == merge.get("repair"):
        return FIXING
    return _WAIT_PHASE[waiting["kind"]] if waiting and waiting["kind"] in _WAIT_PHASE else WAITING_CI


def _merge_step(mode: Optional[str]) -> Mapping[str, Any]:
    """モード `mode` の工程の定義のマージの工程。モードが無いか、このバージョンの定義に無い・読めなければ空（AI の工程を見分けない）。"""
    try:
        return next((s for s in flow.load(mode)["steps"] if s["id"] == queue_slot.FREEING), {}) if mode else {}
    except Exception:  # noqa: BLE001 ファイル: 記録のモードがこのバージョンの定義に無い・読めない（`step_progress._path` と同じ）
        return {}


def _slot_wait(folder: Path, number: int) -> Optional[dict[str, Any]]:
    """記録に書かない待ち: `ndf supervisor` のスロット（#6641）か、工程の子のテストのスロット（#6374）か、マージを断った必須のチェック（#6822）。"""
    return queue_slot.slot_waiting(folder, number) or test_waits.waiting(folder, number) or check_waits.checks_waiting(folder, number)


def progress_rows(
    folder: Path,
    numbers: Sequence[int] = (),
    notes: Mapping[int, Mapping[str, Any]] = MappingProxyType({}),
    with_steps: bool = False,
) -> list[dict[str, Any]]:
    """`folder` の記録の進み具合を Issue の番号の順に読む。`numbers` を渡せばその Issue だけ。記録が無ければ空。書き込みの排他を取らない。

    `notes` は Issue ごとの止まりの記録（`stops.read`）で、ある Issue には `stop` に添える。Issue の記録が無い Issue は、
    止まりの記録だけから止まりの行を作る（`--detach` で始める前に止まった。#5875）。
    流している行には、スロットの状態（`slot`）と、マージの工程にいればその中で何をしているか（`merge_phase`）を添える（#6766）。
    `with_steps` なら、記録のある Issue に工程ごとの経過を `step_progress` で、会話の一覧を `talks` で添える（#5999・#6564）。
    待たせているプロセスが動いている待機の記録（`queued`）のある Issue は、前の回の記録があっても待機の行にする（#6343）。"""
    rows = {}
    for data in issue_records(folder, numbers):
        got = rows[data["issue"]] = status_row(data, lambda n: record.shown_number(folder, n))
        if got["result"] == flow.RUNNING and "waiting" not in got and (held := _slot_wait(folder, data["issue"])) is not None:
            got["waiting"], got["reason"] = held, order.waiting_text(held, datetime.now(timezone.utc))
        if got["result"] == flow.RUNNING:  # スロットの状態と、マージの工程の中で何をしているか（#6766）
            got["slot"] = queue_slot.shown_state(folder, data["issue"])
            if got["step"] == queue_slot.FREEING:
                got["merge_phase"] = merge_phase(data, got.get("waiting"))
        if with_steps:
            got["step_progress"] = step_progress.step_rows(data, got["result"])
            got["talks"] = talks.rows(talks.calls_of(data), retention.closed_at(data))  # 会話の対応（#6564・#6565）
    waiting = {n: note for n, note in queued.read(folder, numbers).items() if owner_alive(note)}
    for number, place in queued.positions(waiting).items():
        rows[number] = _queued_row(rows.get(number), number, place, waiting[number])
    for number, note in notes.items():
        rows[number] = with_stop(rows[number], note) if number in rows else _stop_only_row(number, note)
    return [rows[n] for n in sorted(rows)]


def with_stop(row: Mapping[str, Any], note: Mapping[str, Any]) -> dict[str, Any]:
    """進み具合の行に止まりの記録を添える。ほかのマシンの子の記録で始めなかった Issue は、記録が落ちた（`lost`）ままなので、
    止まりと理由に替える（`ndf supervisor` が続きを起動し直し続けない。#6184）。
    緊急停止で止めた Issue も記録は進行中のまま残るので、人の止まり（`stopped_by_user`）と緊急停止の理由・止めた工程に替える（#6425）。
    例外かシグナルで終わったプロセスの Issue は、落ちた（`lost`）まま、終わった理由を出す（#6983）。"""
    out = {**row, "stop": dict(note)}
    if row["result"] == LOST and note.get("kind") == stops.FOREIGN_CHILD:
        out.update(result=flow.STOPPED, reason=note.get("detail"))
    if row["result"] == LOST and note.get("kind") == stops.EMERGENCY:
        out.update(result=flow.USER_STOP, reason=note.get("detail"), step=note.get("step"), halted_by=note.get("by"))
    if row["result"] == LOST and note.get("kind") in (stops.ENDED, stops.OUTAGE):  # 落ちたままで、終わった理由を出す（#6983）
        out["reason"] = note.get("detail")
    return out


# 止まった後に Issue が閉じた（`ndf supervisor` か人が、作るものが残っていないと判断した）。止まりの理由によらない。
# 済みで、人の対処は必要ない（#6392・#6671）
CLOSED_AFTER_STOP = "closed_after_stop"


def pr_merged(data: Mapping[str, Any]) -> bool:
    """記録 `data` の Issue の PR を、マージの工程が通してマージしたか。どの工程の定義も、マージの工程の id は実装の名前
    （`queue_slot.FREEING`）と同じで、`lead_until` に置く。"""
    return any(t["step"] == queue_slot.FREEING and t["ok"] for t in data["times"] if t["end"])


def stopped_issues(items: Sequence[Mapping[str, Any]]) -> list[int]:
    """止まった（`flow.STOPPED`）ままの Issue の番号。止まりの理由によらない。閉じたかを読む相手（#6671）。"""
    return [int(i["name"][1:]) for i in items if i["result"] == flow.STOPPED]


def close_settled(items: Sequence[Mapping[str, Any]], closed: Collection[int]) -> list[dict[str, Any]]:
    """止まった Issue のうち閉じた `closed` の行を、止まりでなく済み（`CLOSED_AFTER_STOP`）にする。理由に前の停止理由を残す。
    PR をマージした後に止まった行は、`ndf run` の片付け（作業場所・ブランチ・ロックのラベル）が残ることも理由に書く（#6671）。"""
    settled = set(closed) & set(stopped_issues(items))
    return [_closed_after_stop(i) if int(i["name"][1:]) in settled else dict(i) for i in items]


def _closed_after_stop(item: Mapping[str, Any]) -> dict[str, Any]:
    reason = f"止まった後に Issue が閉じた（前の停止理由: {item['reason']}）"
    if item.get("merged"):
        reason += f"。PR はマージ済みで、作業場所・ブランチ・ロックのラベルの片付けが残る（ndf run {item['name'][1:]} で片付ける）"
    return {**item, "result": CLOSED_AFTER_STOP, "reason": reason}


def _queued_row(row: Optional[Mapping[str, Any]], number: int, place: int, note: Mapping[str, Any]) -> dict[str, Any]:
    """まだ始めていない Issue の進み具合の 1 行。`place` は待っている中の並び順（次に始まるものが 1）。前の回の記録の行 `row` が
    あれば、モード・PR・使用量・始まりだけを引き継ぎ、前の回の状態に付く項目（承認の材料など）は持ち込まない。"""
    kept = (
        {k: row[k] for k in ("mode", "pr", *flow.SPENT, "started_at")}
        if row
        else {"mode": None, "pr": None, **NOTHING_USED, "started_at": None}
    )
    # 状態の語は ndf supervisor --status の待機と同じ queued
    return {
        "kind": "issue", "name": f"#{number}", "result": "queued", "step": None,
        "reason": f"同時に流す数のスロットが空くのを待っている（{place} 番目）", **kept,
        "position": place, "updated_at": note.get("at"),
    }  # fmt: skip


def _stop_only_row(number: int, note: Mapping[str, Any]) -> dict[str, Any]:
    """Issue の記録が無く、止まりの記録だけがある Issue の進み具合の 1 行。"""
    return {
        "kind": "issue", "name": f"#{number}", "result": flow.STOPPED, "mode": None, "step": None, "reason": note.get("detail"),
        "pr": None, **NOTHING_USED, "started_at": None, "updated_at": note.get("at"), "stop": dict(note),
    }  # fmt: skip


STATUS_COLUMNS = (
    ("Issue", "name"),
    ("状態", "result"),
    ("工程", "step"),
    ("理由", "reason"),
    ("PR", "pr"),
    *USED_COLUMNS,
    ("最後に変わった時刻", "updated_at"),
)

# 1 件を指したときの表に足す列
STEP_COLUMN = ("工程ごと", lambda r: " ".join(f"{s['id']}={s['state']}" for s in r["step_progress"]) if "step_progress" in r else None)


def _rounded(measure: Callable[[Sequence[float]], float], values: Sequence[float]) -> Optional[float]:
    """`values` の中央値や割合（真偽値の平均）を `measure` で求め、小数 4 桁に丸める。値が無ければ None。"""
    return round(measure(values), 4) if values else None


def medians(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """マージまで終わった Issue の、着手からマージまでと PR を出してからマージまでの時間と費用の中央値と、手戻り率（ほかの PR を原因として書いた割合）と、
    取り消した PR の数と割合（取り消しを調べた Issue のうち。調べた Issue が無ければ None）。"""
    done = [i for i in items if i["lead_seconds"] is not None]
    rework = [bool(i.get("causes")) for i in done]
    opened = [i["pr_to_merge_seconds"] for i in done if i.get("pr_to_merge_seconds") is not None]
    reverted = [bool(i["reverted_by"]) for i in done if i.get("reverted_by") is not None]
    return {
        "merged": len(done),
        "lead_seconds_median": _rounded(statistics.median, [i["lead_seconds"] for i in done]),
        "pr_to_merge_seconds_median": _rounded(statistics.median, opened),
        "usd_median": _rounded(statistics.median, [i["usd"] for i in done]),
        "rework": sum(rework),
        "rework_rate": _rounded(statistics.fmean, rework),
        "reverted": sum(reverted) if reverted else None,
        "reverted_rate": _rounded(statistics.fmean, reverted),
    }


def delivery_wait_median(items: Sequence[Mapping[str, Any]]) -> Optional[float]:
    """マージまで終わった Issue の、CI とデプロイの待ちと merge queue を合わせた時間の中央値。無ければ None。"""
    return _rounded(statistics.median, [i["breakdown"][CI] + i["breakdown"][QUEUE] for i in items if i["lead_seconds"] is not None])


def resume_medians(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """止まりから再開までの回数と時間の中央値。マージまで通っていない Issue の分も数える。"""
    waits = [s for i in items for s in i["resume_seconds"]]
    return {"resumes": len(waits), "resume_seconds_median": _rounded(statistics.median, waits)}


def minutes(seconds: Optional[float]) -> str:
    return "-" if seconds is None else f"{seconds / 60:.1f} 分"


def release_note(items: Sequence[Mapping[str, Any]], pulls: Sequence[int]) -> str:
    """リリースの PR の本文に載せる、そのリリースに入った Issue（PR の番号で選ぶ）の時間とトークンの量の中央値。入った Issue が無ければ空。

    ドルは API の単価の換算でサブスクリプションの実態と合わないので、従量の接続で払った額があるときだけ合計を添える（#6351）。"""
    chosen = [i for i in items if i["pr"] in set(pulls)]
    got = medians(chosen)
    if not got["merged"]:
        return ""
    done = [i for i in chosen if i["lead_seconds"] is not None]
    used = spend.short_count(round(statistics.median(spend.main_tokens(i) for i in done)))
    paid = spend.total(done)[spend.PAID]
    return (
        f"## ndf run の実測\n\n{got['merged']} 件の Issue: 着手からマージまでの中央値 {minutes(got['lead_seconds_median'])}、"
        f"トークンの量の中央値 {used}（キャッシュの読み取りを除く）" + (f"、従量の費用の合計 ${paid:.2f}" if paid else "")
    )


# フィーチャートグルの値の、表での書き方（途中で変わったものは None）
FEATURE_WORDS = {True: "on", False: "off", None: "changed"}

COLUMNS = (
    ("Issue", "name"),
    ("結果", "result"),
    ("PR", "pr"),
    ("着手からマージ", lambda r: minutes(r["lead_seconds"])),
    ("PR からマージ", lambda r: minutes(r["pr_to_merge_seconds"])),
    ("取り消し", lambda r: "-" if r["reverted_by"] is None else " ".join(r["reverted_by"]) or "無い"),
    *USED_COLUMNS,
    ("直した回数", "repairs"),
    ("止まりから再開", lambda r: " ".join(minutes(s) for s in r["resume_seconds"]) or "-"),
    ("原因の PR", lambda r: " ".join(f"#{n}" for n in r["causes"]) or "-"),
    ("工程ごと（分）", lambda r: " ".join(f"{k}={v / 60:.1f}" for k, v in r["steps"].items())),
    ("工程ごとに読ませた量", _read_cell),
    ("時間の内訳（分）", lambda r: " ".join(f"{k}={v / 60:.1f}" for k, v in r["breakdown"].items() if v)),
    ("バージョン", "version"),
    ("週", "week"),
    ("群", "arm"),
    ("見当違い", "wrong"),
    ("戻した呼び出し", lambda r: f"{r['fallbacks']}/{r['calls']}"),
    ("フラグ", lambda r: " ".join(f"{k}={FEATURE_WORDS[v['value']]}" for k, v in r["features"].items()) or "-"),
)
