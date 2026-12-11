"""NDF 11.x の実地の結果（#3692）を記録から読み、対応表の行・表に無い機能・不具合ごとの今の結果を一覧にする。

記録（`records/*.json`）と確かめる対象（`targets.json`）の形と書き方は `scripts/ndf-next-parity/README.md` にある。
今の結果は記録から毎回導き、ファイルに書かない。

    scripts/ndf-next-parity から: uv run --frozen --project ../.. --all-extras python -m parity.field.report [--final-version <X.Y.Z>]

終了コードは 0 が一覧を出した（`--final-version` では欠けが無い）、1 が `--final-version` で受け入れ条件 1〜3 に欠けがある
（欠けを標準エラーへ 1 行ずつ出す）、2 が記録か対象を読めない・形の誤り・`--final-version` の形の違い（誤りを標準エラーへ
出し、一覧は出さない）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

HERE = Path(__file__).resolve()
# `scripts/lib`（require と版数の比較）と `scripts/ndf-next-parity`（parity）を読めるようにする
for _path in (HERE.parents[3] / "lib", HERE.parents[2]):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from ndf_wrappers import require  # noqa: E402

require("jsonschema", "versions")

from versions import parse_version  # noqa: E402

from parity import table  # noqa: E402

FIELD = HERE.parent
PASSED, FAILED, NOT_RUN = "passed", "failed", "not_run"
TRIED = (PASSED, FAILED)
NONE = "—"
# 対象の種類 → (一覧のセクションの見出し, 結果 → 表示)。結果の None は記録なし
SECTIONS = {
    "row": ("対応表の行", {PASSED: "通った", FAILED: "落ちた", NOT_RUN: "未実行", None: "記録なし"}),
    "feature": ("表に無い機能", {PASSED: "通った", FAILED: "落ちた", NOT_RUN: "未実行", None: "記録なし"}),
    "defect": ("不具合", {PASSED: "再び起きない", FAILED: "まだ起きる", NOT_RUN: "未実行", None: "記録なし"}),
}
COLUMNS = ("対象", "今の結果", "バージョン", "ランタイム", "レーン", "Pull Request", "根拠", "落ちた記録（Issue と直し）", "理由")


class Entry(NamedTuple):
    """一覧の 1 件。今の結果は持たず、`latest` で記録から導く。"""

    target: str
    key: str | int
    label: str
    non_regression: bool
    not_built: str | None
    observations: tuple[Mapping[str, Any], ...]


def load(field: Path = FIELD) -> tuple[Any, dict[str, Any]]:
    """`targets.json` と、`records/*.json`（ファイル名 → 中身。ファイル名の順）を読む。"""
    targets = _read(field / "targets.json")
    return targets, {p.name: _read(p) for p in sorted((field / "records").glob("*.json"))}


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"{path.name}: 読めない: {e}") from e


def version_errors(targets: Mapping[str, Any], records: Mapping[str, Any]) -> list[str]:
    """開始バージョン（`from_version`）より古いか、バージョンとして読めない、通った・落ちたの記録を並べる（I5）。"""
    floor = parse_version(targets["from_version"])
    if floor is None:
        return [f"targets: from_version {targets['from_version']} をバージョンとして読めない"]
    errs = []
    for name, doc in records.items():
        for i, o in enumerate(doc["observations"]):
            if o["result"] not in TRIED:
                continue
            ver = parse_version(o["ndf"])
            if ver is None:
                errs.append(f"{name}: observations/{i}: ndf {o['ndf']} をバージョンとして読めない")
            elif ver < floor:
                errs.append(f"{name}: observations/{i}: ndf {o['ndf']} が開始バージョン {targets['from_version']} より古い")
    return errs


def entries(targets: Mapping[str, Any], records: Mapping[str, Any], features: Mapping[str, Any]) -> list[Entry]:
    """対応表の全行・表に無い機能・不具合を 1 件ずつにし、それぞれを指す記録を集める。"""
    found: dict[tuple[str, Any], list[Mapping[str, Any]]] = {}
    for doc in records.values():
        for o in doc["observations"]:
            target = next(t for t in SECTIONS if t in o)
            found.setdefault((target, o[target]), []).append(o)

    def observed(target: str, key: Any) -> tuple[Mapping[str, Any], ...]:
        return tuple(found.get((target, key), ()))

    rows = [
        Entry("row", r["id"], f"{r['id']} {r['feature']}", r["kind"] == "non-regression", r.get("not_built"), observed("row", r["id"]))
        for r in features["rows"]
    ]
    named = [Entry("feature", f, f, False, None, observed("feature", f)) for f in targets["features"]]
    defects = [
        Entry("defect", d["issue"], f"#{d['issue']} {d['viewpoint']}", False, None, observed("defect", d["issue"]))
        for d in targets["defects"]
    ]
    return rows + named + defects


def latest(observations: Sequence[Mapping[str, Any]], since: str | None = None) -> Mapping[str, Any] | None:
    """今の結果にする記録（I6）。通った・落ちたの中で最も新しいもの。日時が同じなら落ちたを採る。

    `since` を渡すと、そのバージョン以上の通った・落ちただけから選ぶ（無ければ None）。渡さなければ、通った・落ちたが
    無いときだけ未実行の中で最も新しいものを選ぶ。
    """
    tried = [o for o in observations if o["result"] in TRIED]
    if since is not None:
        floor = parse_version(since)
        tried = [o for o in tried if parse_version(o["ndf"]) >= floor]
    pool = tried or ([] if since is not None else [o for o in observations if o["result"] == NOT_RUN])
    return max(pool, key=lambda o: (o["at"], o["result"] == FAILED), default=None)


def _cell(value: Any) -> str:
    if value is None or value == "":
        return NONE
    return str(value).replace("\r\n", "\n").replace("\n", " ").replace("|", "\\|")


def _current(entry: Entry) -> tuple[str | None, Mapping[str, Any] | None, str | None]:
    """今の結果・それにした記録・理由。記録の無い `not_built` の行は、対応表の理由で未実行とする。"""
    picked = latest(entry.observations)
    if picked is not None:
        return picked["result"], picked, picked.get("reason")
    if entry.not_built:
        return NOT_RUN, None, entry.not_built
    return None, None, None


def _failures(entry: Entry) -> str | None:
    """今の結果に関わらず、落ちた記録の Issue と直しをすべて並べる。"""
    marks = [
        f"{kind} #{o[key]}"
        for o in entry.observations
        if o["result"] == FAILED
        for key, kind in (("issue", "Issue"), ("fix_pr", "直し"))
        if key in o
    ]
    return "、".join(dict.fromkeys(marks)) or None


def _row(entry: Entry, shown: Mapping[str | None, str]) -> list[str]:
    result, o, reason = _current(entry)
    o = o or {}
    pr = o.get("pr")
    values = [
        entry.label,
        shown[result],
        o.get("ndf"),
        o.get("runtime"),
        o.get("lane"),
        f"#{pr}" if pr else None,
        o.get("evidence"),
        _failures(entry),
        reason,
    ]
    return [_cell(v) for v in values]


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    return lines + ["| " + " | ".join(r) + " |" for r in rows]


def render(entries: Sequence[Entry]) -> str:
    """件数の表と、対応表の行・表に無い機能・不具合の 3 つの表の Markdown を組む。"""
    counts = []
    sections = []
    for target, (title, shown) in SECTIONS.items():
        mine = [e for e in entries if e.target == target]
        results = [_current(e)[0] for e in mine]
        counts.append([title, *(str(results.count(r)) for r in shown), str(len(mine))])
        sections += ["", f"## {title}", "", *_table(COLUMNS, [_row(e, shown) for e in mine])]
    head = _table(("対象", "通った（再び起きない）", "落ちた（まだ起きる）", "未実行", "記録なし", "計"), counts)
    return "\n".join(["# 実地の結果", "", *head, *sections])


def gaps(entries: Sequence[Entry], final_version: str) -> list[str]:
    """受け入れ条件 1〜3 に欠けている対象を、条件ごとに 1 行ずつ並べる。条件 4 は形の検証（I3）が守るので数えない。

    条件 1 は記録の無い行（`not_built` を除く）と機能、条件 2 は `final_version` 以上の最も新しい通った・落ちたが
    `passed` でない退行させないものの行、条件 3 は `final_version` 以上の通った・落ちたが無い不具合である。
    """
    found = []
    for e in entries:
        key = f"#{e.key}" if e.target == "defect" else e.key
        if e.target != "defect" and not e.observations and not e.not_built:
            found.append(f"条件1: {key}: 記録が無い")
        if e.non_regression:
            picked = latest(e.observations, final_version)
            if picked is None or picked["result"] != PASSED:
                now = SECTIONS[e.target][1][picked and picked["result"]]
                found.append(f"条件2: {key}: {final_version} 以上で通ったと確認できていない（{final_version} 以上の最も新しい結果: {now}）")
        if e.target == "defect" and latest(e.observations, final_version) is None:
            found.append(f"条件3: {key}: {final_version} 以上の通った・落ちたの記録が無い")
    return found


def _version(value: str) -> str:
    """`--final-version` の値。`X.Y.Z` の全体一致で、SemVer として読めるものだけを受ける。"""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value) or parse_version(value) is None:
        raise argparse.ArgumentTypeError(f"X.Y.Z の形で渡す（v や -rc.N を付けない）: {value}")
    return value


def main(argv: Sequence[str] | None = None, field: Path = FIELD) -> int:
    parser = argparse.ArgumentParser(description="実地の記録から、対応表の行・表に無い機能・不具合ごとの今の結果を一覧にする（#3692）")
    parser.add_argument("--final-version", type=_version, help="検証を終える版。受け入れ条件 1〜3 の欠けを数え、欠けがあれば 1 で終える")
    args = parser.parse_args(argv)
    try:
        targets, records = load(field)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    features = table.load("features")
    errs = table.field_errors(records, targets, features) or version_errors(targets, records)
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 2
    found = entries(targets, records, features)
    print(render(found))
    if args.final_version is None:
        return 0
    missing = gaps(found, args.final_version)
    if missing:
        print("\n".join(missing), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
