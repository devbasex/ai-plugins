#!/usr/bin/env python3
"""CI のテストをファイルごとにシャードへ分け、走らせた件数を突き合わせる。利用先の .github/ci-test-shard.py へ写して使う。

    python3 .github/ci-test-shard.py assign --collected collected.txt --total 4 --index 0 --seconds .github/ci-test-seconds.json
    python3 .github/ci-test-shard.py check --collected collected.txt --junit junit
    python3 .github/ci-test-shard.py seconds --junit junit --out .github/ci-test-seconds.json

collected.txt は `<テストのファイル>::<テストの名前>` を 1 行に 1 件持つ（`pytest --collect-only -q` の出力）。
JUnit XML は testcase の file 属性にテストのファイルを持つ（pytest は `-o junit_family=xunit1`）。
標準ライブラリだけで動く。終了コードは 0 が成功、1 が件数の不一致、2 が引数か入力の誤り。
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

ITEM = re.compile(r"(\S[^:]*)::")


def read_collected(path: Path) -> Counter[str]:
    """収集した件数をファイルごとに数える。"""
    found = (ITEM.match(line) for line in path.read_text(encoding="utf-8").splitlines())
    files = Counter(m[1] for m in found if m)
    if not files:
        raise ValueError(f"{path}: `<ファイル>::<名前>` の行が 1 つも無い")
    return files


def read_seconds(path: Path | None) -> dict[str, float]:
    """実測秒の表を読む。ファイルがまだ無ければ空を返す。"""
    if path is None or not path.exists():
        return {}
    return {name: float(sec) for name, sec in json.loads(path.read_text(encoding="utf-8")).items()}


def read_junit(directory: Path) -> list[tuple[str, float]]:
    """ディレクトリの下のすべての JUnit XML から、テスト 1 件ごとの（ファイル, 秒）を読む。"""
    if not directory.is_dir():
        raise ValueError(f"{directory}: ディレクトリが無い")
    cases = [case for xml in sorted(directory.rglob("*.xml")) for case in ET.parse(xml).iter("testcase")]
    if any("file" not in case.attrib for case in cases):
        raise ValueError("testcase に file 属性が無い（pytest なら -o junit_family=xunit1 を付ける）")
    return [(case.attrib["file"], float(case.get("time") or 0)) for case in cases]


def assign_files(files: list[str], total: int, seconds: dict[str, float]) -> dict[str, int]:
    """重いファイルから順に、いちばん空いているシャード（同じなら番号の小さい方）へ割り当てる。表に無いファイルは中央値で数える。"""
    known = [seconds[f] for f in files if f in seconds]
    default = statistics.median(known) if known else 1.0
    weight = {f: seconds.get(f, default) for f in files}
    load = [0.0] * total
    owner = {}
    for f in sorted(weight, key=lambda f: (-weight[f], f)):
        owner[f] = min(range(total), key=lambda i: (load[i], i))
        load[owner[f]] += weight[f]
    return owner


def cmd_assign(args: argparse.Namespace) -> int:
    if not 0 <= args.index < args.total:
        raise ValueError("0 <= --index < --total の整数を指定する")
    owner = assign_files(list(read_collected(args.collected)), args.total, read_seconds(args.seconds))
    for f in sorted(f for f, i in owner.items() if i == args.index):
        print(f)
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    collected = read_collected(args.collected)
    ran = Counter(f for f, _ in read_junit(args.junit))
    diff = collected.total() - ran.total()
    print(f"collected={collected.total()} ran={ran.total()} diff={diff}")
    if diff == 0:
        return 0
    for f in sorted(collected | ran):
        if collected[f] != ran[f]:
            print(f"{f}: collected={collected[f]} ran={ran[f]}", file=sys.stderr)
    return 1


def cmd_seconds(args: argparse.Namespace) -> int:
    table: defaultdict[str, float] = defaultdict(float)
    for f, sec in read_junit(args.junit):
        table[f] += sec
    if not table:
        raise ValueError(f"{args.junit}: testcase が 1 つも無い")
    # 0 秒に丸めると重さが無くなり、そのファイルがすべて同じシャードへ寄る
    rounded = {f: max(round(sec, 3), 0.001) for f, sec in sorted(table.items())}
    args.out.write_text(json.dumps(rounded, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"files={len(table)} seconds={sum(table.values()):.1f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(required=True)
    assign = sub.add_parser("assign", help="シャードの持ち分のファイルを 1 行ずつ出す")
    assign.add_argument("--collected", type=Path, required=True)
    assign.add_argument("--total", type=int, required=True)
    assign.add_argument("--index", type=int, required=True)
    assign.add_argument("--seconds", type=Path)
    assign.set_defaults(run=cmd_assign)
    check = sub.add_parser("check", help="収集した件数と走らせた件数を突き合わせる")
    check.add_argument("--collected", type=Path, required=True)
    check.add_argument("--junit", type=Path, required=True)
    check.set_defaults(run=cmd_check)
    seconds = sub.add_parser("seconds", help="JUnit XML から実測秒の表を作り直す")
    seconds.add_argument("--junit", type=Path, required=True)
    seconds.add_argument("--out", type=Path, required=True)
    seconds.set_defaults(run=cmd_seconds)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (OSError, ValueError, AttributeError, TypeError, ET.ParseError) as e:
        print(f"ci-test-shard: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
