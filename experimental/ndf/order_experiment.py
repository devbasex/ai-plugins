#!/usr/bin/env python3
"""設計書を先に書く順序と、テストとコードを先に書く順序の比較（実験版。#6042）。

マージ済みの Issue を、マージ前の中身から `claude -p` に 2 つの順序で解かせ、速さ・費用・コードと設計書の正確さを記録して表にする。

    uv run --frozen --project . python experimental/ndf/order_experiment.py estimate
    uv run --frozen --project . python experimental/ndf/order_experiment.py reference
    uv run --frozen --project . python experimental/ndf/order_experiment.py run --model <ID> --effort high
    uv run --frozen --project . python experimental/ndf/order_experiment.py table

- `estimate`: 費用の見込みを出す。AI を起動しない。`run` の前に Issue の本文へ書く
- `reference`: 題材ごとに、マージされた PR のテストをマージの前と後のコードで流し、数えるテストを決める。AI を起動しない
- `run`: 題材 × 条件 × 回を 1 つずつ流す。終わった実験の試行は飛ばすので、止まったら同じコマンドで続ける
- `table`: 記録を影響の大きさと条件ごとの表にする

条件 A は 設計書 → テスト → 実装、条件 B は テスト → 実装 → 設計書 の順。どちらも、AI が自分で使う数行の計画は許す。
作業場所はマージ前のコミットの中身だけを持つ新しいリポジトリで、後のコミット（答え）を読めない。`gh` の認証も渡さない。

読むときの注意:
- マージされた PR のテストは、Issue に無い内部の名前を使うことがあり、正しい実装でも落ちうる。条件の間の差として読み、
  レビューの AI が受け入れ条件ごとに判定した値と並べて見る
- 編集の回数は Edit と Write の呼び出しだけを数える（Bash での書き換えは数えない）
- 題材の `usd` は、その Issue を `ndf run` で流したときの費用、`lines` はマージされた PR の増減の行数、`impact` は人か AI が決めた値
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "plugins" / "ndf" / "src"))

from ndf import process_group  # noqa: E402
from ndf.adapters import claude  # noqa: E402
from ndf.core.converge.participants import READ_TOOLS  # noqa: E402

CASES = Path(__file__).with_name("order_experiment_cases") / "cases.json"
GITHUB = "devbasex/ai-plugins"
DESIGN = "order-experiment-design.md"
TESTS = "plugins/ndf/tests/"
TOOLS = "Read,Grep,Glob,Edit,Write,Bash"
SECONDS = 3 * 3600
REVIEW_SECONDS = 1800
TEST_SECONDS = 1800
# テスト 1 件の時間の上限（秒）。別の実装に当てたテストは待ち続けることがある
CASE_SECONDS = 60
# 設計書を書く分とレビューの分として、`ndf run` の費用に掛ける倍率（測る前の仮の値）
EXTRA = 1.5
SYSTEM = "あなたは、渡された作業場所の中だけでコードを書く開発者です。"
DESIGN_STEP = f"設計書・詳細設計を自然言語で `{DESIGN}` に書く（変わる振る舞い・構成・決めたことと理由・捨てた案）"
TEST_STEP = "受け入れ条件をテストに写す"
CODE_STEP = "実装し、テストを通す"
STEPS = {
    "A": (DESIGN_STEP, TEST_STEP, CODE_STEP + "。設計書と食い違ったら設計書も直す"),
    "B": (TEST_STEP, CODE_STEP, "実装とテストを読み直し、" + DESIGN_STEP),
}
KIND_ORDER = {"A": ("design", "test", "code"), "B": ("test", "code", "design")}
PROMPT = """次の Issue をこの作業場所で実装してください。

必ず次の順に進め、前の段階を終えてから次へ進む。
{steps}

- 自分のための数行の計画は、いつ作ってもよい
- テストは {tests} の下に置き、`uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf <パス> -q` で触った所だけ流す
- 作業場所の外・GitHub・Web を読まない。コミットしない

# {title}

{body}
"""
REVIEW_PROMPT = """別の AI が Issue を実装し、設計書 `{design}` を書いた。作業場所の実物を読み、次の 2 つを返してください。

- mismatches: 設計書の記述のうち、コードやテストの実物と食い違うもの。1 件ずつ、設計書の記述・実物（パスと行）を書く。書き漏れと文体は数えない
- criteria: Issue の受け入れ条件（無ければ期待する結果）を 1 件ずつ、コードが満たすか

# {title}

{body}

# 変更の差分

{diff}
"""
REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["mismatches", "criteria"],
    "properties": {
        "mismatches": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["claim", "actual"],
                "properties": {"claim": {"type": "string"}, "actual": {"type": "string"}},
            },
        },
        "criteria": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["text", "met"],
                "properties": {"text": {"type": "string"}, "met": {"type": "boolean"}},
            },
        },
    },
}


def _out(*args: str, cwd: Path = REPO) -> str:
    return subprocess.run(args, cwd=cwd, check=True, stdout=subprocess.PIPE, text=True).stdout


def _gh(kind: str, number: int, fields: str) -> dict[str, Any]:
    return json.loads(_out("gh", kind, "view", str(number), "--repo", GITHUB, "--json", fields))


def checkout(commit: str, place: Path) -> None:
    """`commit` の中身だけを持ち、ほかの履歴を持たないリポジトリを `place` に作る。"""
    place.mkdir(parents=True)
    tar = subprocess.run(["git", "archive", commit], cwd=REPO, check=True, stdout=subprocess.PIPE).stdout
    subprocess.run(["tar", "-x"], cwd=place, input=tar, check=True)
    _out("git", "init", "--quiet", "-b", "main", cwd=place)
    _out("git", "add", "-A", "-f", cwd=place)
    name = ("-c", "user.name=experiment", "-c", "user.email=experiment@example.invalid", "-c", "core.hooksPath=/dev/null")
    _out("git", *name, "commit", "--quiet", "-m", "start", cwd=place)


def merged_tests(merge: str) -> list[str]:
    """マージで足したか変えた、テストのディレクトリの下のファイル。"""
    return _out("git", "diff", "--name-only", "--diff-filter=d", f"{merge}^1", merge, "--", TESTS).splitlines()


def passed_tests(place: Path, merge: str) -> set[str]:
    """`place` にマージされた PR のテストを重ねて流し、通ったテストの名前を返す。集める途中で落ちたファイルのテストは通らない扱い。"""
    files = merged_tests(merge)
    for name in files:
        target = place / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_out("git", "show", f"{merge}:{name}"), encoding="utf-8")
    report = place / "junit.xml"
    report.unlink(missing_ok=True)
    command = ["uv", "run", "--frozen", "--project", "plugins/ndf", "--with", "pytest-timeout", "pytest"]
    command += ["-c", "plugins/ndf/pyproject.toml", "--rootdir", "plugins/ndf", f"--timeout={CASE_SECONDS}"]
    command += [f for f in files if Path(f).name.startswith("test_") and f.endswith(".py")]
    command += ["-q", "-n", "4", "--continue-on-collection-errors", f"--junitxml={report}"]
    proc = subprocess.Popen(command, cwd=place, stdout=subprocess.DEVNULL, start_new_session=True)
    try:
        proc.wait(TEST_SECONDS)
    except subprocess.TimeoutExpired:
        process_group.stop_group(proc)
        return set()
    if not report.exists():
        raise SystemExit(f"テストの結果が無い: {' '.join(command)}")
    ran = [c for c in ET.parse(report).iter("testcase") if not any(e.tag in ("failure", "error", "skipped") for e in c)]
    return {f"{c.get('classname')}::{c.get('name')}" for c in ran}


def reference(case: Mapping[str, Any], out: Path, work: Path) -> dict[str, Any]:
    """数えるテスト。`wanted` はマージの後だけで通るもの、`kept` は前から通るもの。一度決めたら記録を使う。"""
    path = out / f"reference-{case['issue']}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    merge = _gh("pr", case["pr"], "mergeCommit")["mergeCommit"]["oid"]
    got = []
    for commit in (f"{merge}^1", merge):
        with tempfile.TemporaryDirectory(dir=work, prefix="order-") as tmp:
            checkout(commit, Path(tmp) / "repo")
            got.append(passed_tests(Path(tmp) / "repo", merge))
    before, after = got
    issue = _gh("issue", case["issue"], "title,body")
    # マージの後に本文へ足された、答えの PR を指す行を除く
    issue["body"] = "\n".join(line for line in issue["body"].splitlines() if f"#{case['pr']}" not in line)
    found = {"merge": merge, **issue, "wanted": sorted(after - before), "kept": sorted(after & before)}
    if not found["wanted"]:
        raise SystemExit(f"#{case['issue']}: マージの後だけで通るテストが無いので題材にできない")
    _save(path, found)
    return found


def _save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _tool_uses(stream: str) -> Iterator[tuple[str, Mapping[str, Any]]]:
    for line in stream.splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("type") == "assistant":
            for part in row["message"]["content"]:
                if part.get("type") == "tool_use":
                    yield part["name"], part["input"]


def _kind(path: str) -> Optional[str]:
    """編集したファイルの種類。ほかの文書と設定は None。"""
    if Path(path).name == DESIGN:
        return "design"
    if "/tests/" in path:
        return "test"
    return "code" if path.endswith((".py", ".sh", ".json")) else None


def count_edits(stream: str, condition: str) -> dict[str, Any]:
    """stream-json から、順序を守ったか・作り直しの回数・実装を始めた後に設計書を書き直した回数を数える。"""
    first: dict[str, int] = {}
    reworks = rewrites = 0
    tested = False  # 実装を始めた後にテストを流したか
    for at, (tool, given) in enumerate(_tool_uses(stream)):
        if tool == "Bash" and "pytest" in given.get("command", "") and "code" in first:
            tested = True
        kind = _kind(given.get("file_path", "")) if tool in ("Edit", "Write") else None
        if kind is None:
            continue
        first.setdefault(kind, at)
        reworks += kind == "code" and tested
        rewrites += kind == "design" and "code" in first
    order = [first.get(k) for k in KIND_ORDER[condition]]
    kept = None not in order and order == sorted(order, key=lambda n: -1 if n is None else n)
    return {"order_kept": kept, "reworks": reworks, "design_rewrites": rewrites if condition == "A" else None}


def _call(prompt: str, cwd: Path, seconds: float, call: claude.ClaudeCall, budget: float) -> tuple[claude.ClaudeReply, str]:
    """`claude` を 1 回起動し、回答と出力の全文を返す。stream-json の結果の行は `parse_reply` で読み直す。"""
    with tempfile.TemporaryDirectory(prefix="order-gh-") as empty:
        env = {"GH_TOKEN": None, "GITHUB_TOKEN": None, "GH_CONFIG_DIR": empty}
        argv = [*claude.claude_args(call), "--max-budget-usd", str(budget)]
        reply = claude.call_claude(argv, prompt, seconds, cwd, claude.LaunchOptions(env=env))
    result = claude.result_line(reply.raw)
    if result is None:
        return reply, reply.raw
    read = claude.parse_reply(json.dumps(result))
    return read._replace(launched=reply.launched, seconds=reply.seconds), reply.raw


def _finished(reply: claude.ClaudeReply, stream: str) -> bool:
    """最後まで進んだか。費用の上限と時間切れは、測った結果として偽を返す。ほかの失敗（利用上限など）は記録せずに止まる。"""
    if reply.ok:
        return True
    result = claude.result_line(stream)
    if reply.failure is claude.Failure.TIMEOUT and reply.launched or result and result.get("subtype") == "error_max_budget_usd":
        return False
    raise SystemExit(f"AI の起動に失敗した。直してから同じコマンドで続ける: {reply.error}")


def trial(case: Mapping[str, Any], ref: Mapping[str, Any], condition: str, args: argparse.Namespace, saved: Path) -> dict[str, Any]:
    """1 つの実験の試行を流し、測った値を返す。設計書・差分・レビューの結果は、人が確かめられるように `saved` へ残す。"""
    steps = "\n".join(f"{n}. {s}" for n, s in enumerate(STEPS[condition], 1))
    with tempfile.TemporaryDirectory(dir=args.work, prefix="order-") as tmp:
        place = Path(tmp) / "repo"
        checkout(f"{ref['merge']}^1", place)
        call = claude.ClaudeCall(SYSTEM, claude.Permission.TOOLS, TOOLS, model=args.model, effort=args.effort, stream=True)
        prompt = PROMPT.format(steps=steps, tests=TESTS, title=ref["title"], body=ref["body"])
        reply, stream = _call(prompt, place, SECONDS, call, args.budget)
        done = _finished(reply, stream)
        saved.mkdir(parents=True, exist_ok=True)
        (saved / "stream.jsonl").write_text(stream, encoding="utf-8")
        _out("git", "add", "-A", cwd=place)
        diff = _out("git", "diff", "--cached", "HEAD", cwd=place)
        (saved / "diff.patch").write_text(diff, encoding="utf-8")
        row = {
            "issue": case["issue"], "impact": case["impact"], "lines": case["lines"], "condition": condition,
            "model": args.model, "effort": args.effort, "finished": done, "seconds": reply.seconds, "usd": reply.session_cost_usd,
            "tokens": sum(m.get(k, 0) for m in (reply.model_usage or {}).values() for k in claude.MODEL_TOKEN_FIELDS),
            **count_edits(stream, condition),
        }  # fmt: skip
        if done and (place / DESIGN).exists():
            shutil.copy(place / DESIGN, saved / DESIGN)
            row.update(_review(ref, diff, place, args, saved))
        passed = passed_tests(place, ref["merge"])  # テストを重ねるので、差分とレビューの後に流す
        row.update(wanted=len(ref["wanted"]), wanted_passed=len(passed & set(ref["wanted"])), broken=len(set(ref["kept"]) - passed))
        return row


def _review(ref: Mapping[str, Any], diff: str, place: Path, args: argparse.Namespace, saved: Path) -> dict[str, Any]:
    """別の AI に、設計書と実物の食い違いと、受け入れ条件を満たすかを数えさせる。条件 A か B かは伝えない。"""
    call = claude.ClaudeCall(
        "あなたは、実物だけを根拠に判定するレビュー担当です。", claude.Permission.TOOLS, READ_TOOLS, json_schema=REVIEW_SCHEMA,
        model=args.model, effort=args.effort, readable=(place,),
    )  # fmt: skip
    prompt = REVIEW_PROMPT.format(design=DESIGN, title=ref["title"], body=ref["body"], diff=diff)
    reply, _ = _call(prompt, place, REVIEW_SECONDS, call, args.review_budget)
    if not reply.ok or not isinstance(reply.answer, dict):
        raise SystemExit(f"レビューに失敗した。同じコマンドで続ける（この実験の試行はやり直す）: {reply.error or reply.raw[:200]}")
    _save(saved / "review.json", reply.answer)
    met = [c["met"] for c in reply.answer["criteria"]]
    return {
        "mismatches": len(reply.answer["mismatches"]),
        "criteria": len(met),
        "criteria_met": sum(met),
        "review_usd": reply.session_cost_usd,
    }


def estimate(cases: Sequence[Mapping[str, Any]], times: int, budget: float, review_budget: float) -> str:
    count = len(cases) * len(STEPS) * times
    usd = sum(c["usd"] for c in cases) * len(STEPS) * times * EXTRA
    return (
        f"費用の見込み: 1 回の目安 {usd / count:.1f} ドル × 題材 {len(cases)} 件 × 条件 {len(STEPS)} × {times} 回 = 約 {usd:.0f} ドル\n"
        f"（1 回の目安は、題材を ndf run で流した費用の平均に、設計書とレビューの分として {EXTRA} を掛けた仮の値。"
        f"上限は実装 {budget:g} ドル + レビュー {review_budget:g} ドルを {count} 回で {(budget + review_budget) * count:.0f} ドル）"
    )


def _median(rows: Sequence[Mapping[str, Any]], key: str, scale: float = 1) -> str:
    """中央値と範囲。値が無ければ `-`。"""
    values = [r[key] / scale for r in rows if r.get(key) is not None]
    return f"{statistics.median(values):.1f}（{min(values):.1f}〜{max(values):.1f}）" if values else "-"


def _rate(rows: Sequence[Mapping[str, Any]], part: str, whole: str) -> str:
    """試行ごとの割合（%）の中央値と範囲。件数の多い題材に引かれないよう、件数を足し合わせない。"""
    return _median([{"rate": 100 * r[part] / r[whole]} for r in rows if r.get(whole)], "rate")


def table(rows: Sequence[Mapping[str, Any]]) -> str:
    heads = ["影響", "条件", "最後まで進んだ", "順序を守った", "時間（分）", "費用（ドル）", "トークン（百万）", "マージされたテスト（%）", "壊した既存のテスト",
             "受け入れ条件（%）", "作り直し", "設計書の食い違い", "実装中の設計書の書き直し"]  # fmt: skip
    lines = ["| " + " | ".join(heads) + " |", "| " + " | ".join("---" for _ in heads) + " |"]
    for impact in ("通常", "重大", "すべて"):
        for condition in STEPS:
            mine = [r for r in rows if r["condition"] == condition and impact in (r["impact"], "すべて")]
            if not mine:
                continue
            cells = [
                impact, condition, f"{sum(r['finished'] for r in mine)} / {len(mine)}", f"{sum(r['order_kept'] for r in mine)} / {len(mine)}",
                _median(mine, "seconds", 60), _median(mine, "usd"), _median(mine, "tokens", 1e6),
                _rate(mine, "wanted_passed", "wanted"), str(sum(r["broken"] for r in mine)), _rate(mine, "criteria_met", "criteria"),
                _median(mine, "reworks"), _median(mine, "mismatches"), _median(mine, "design_rewrites"),
            ]  # fmt: skip
            lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n\n値は中央値（最小〜最大）。"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="設計書を先に書く順序と、テストとコードを先に書く順序を比べる")
    parser.add_argument("action", choices=("estimate", "reference", "run", "table"))
    parser.add_argument("--cases", type=Path, default=CASES, help="題材の一覧")
    parser.add_argument("--out", type=Path, default=REPO / ".ndf" / "tmp" / "order-experiment", help="記録の置き場")
    parser.add_argument("--work", type=Path, default=Path(tempfile.gettempdir()), help="作業場所を作るディレクトリ（終わると消す）")
    parser.add_argument("--only", type=int, nargs="+", help="流す題材の Issue の番号")
    parser.add_argument("--times", type=int, default=2, help="組み合わせごとの回数")
    parser.add_argument("--model", help="両方の条件で使うモデルの ID（run で必須）")
    parser.add_argument("--effort", help="両方の条件で使う effort（run で必須）")
    parser.add_argument("--budget", type=float, default=15, help="実装 1 回の費用の上限（ドル）")
    parser.add_argument("--review-budget", type=float, default=2, help="レビュー 1 回の費用の上限（ドル）")
    return parser


def main(argv: Sequence[str]) -> int:
    parser = _parser()
    args = parser.parse_args(list(argv))
    cases = [c for c in json.loads(args.cases.read_text(encoding="utf-8")) if not args.only or c["issue"] in args.only]
    if args.action == "estimate":
        print(estimate(cases, args.times, args.budget, args.review_budget))
        return 0
    if args.action == "table":
        print(table([json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.out.glob("trials/*/result.json"))]))
        return 0
    if args.action == "run" and not (args.model and args.effort):
        parser.error("run には --model と --effort が必要")
    refs = {c["issue"]: reference(c, args.out, args.work) for c in cases}
    for number, ref in refs.items():
        print(f"#{number}: マージの後だけで通るテスト {len(ref['wanted'])} 件・前から通るテスト {len(ref['kept'])} 件")
    if args.action == "run":
        for turn in range(1, args.times + 1):
            for case in cases:
                for condition in STEPS if turn % 2 else reversed(STEPS):  # 時刻による偏りを避けるため、回ごとに先に流す条件を替える
                    saved = args.out / "trials" / f"{case['issue']}-{condition}-{turn}"
                    if not (saved / "result.json").exists():
                        _save(saved / "result.json", trial(case, refs[case["issue"]], condition, args, saved))
                        print(f"{saved.name}: 終わった", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
