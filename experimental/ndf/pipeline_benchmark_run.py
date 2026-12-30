#!/usr/bin/env python3
"""工程の効き目の評価の、外を呼ぶ段を進める（#6826。設計は docs/ndf/detail/pipeline-benchmark.md）。

問題の一覧を取る・3 つの比べる形で解かせる・公式の採点に掛ける、の 3 つを行う。選ぶ・見積もる・表にする段は `pipeline_benchmark.py` にある。

    python3 experimental/ndf/pipeline_benchmark_run.py fetch --out <問題の一覧.jsonl>
    python3 experimental/ndf/pipeline_benchmark_run.py solve --instances <問題の一覧.jsonl> --ids <選んだ問題> --work <作業場所> --model <モデル> --owner <GitHub の持ち主> --cap-usd <承認された額>
    python3 experimental/ndf/pipeline_benchmark_run.py grade --work <作業場所>
    python3 experimental/ndf/pipeline_benchmark_run.py send --work <作業場所>
    python3 experimental/ndf/pipeline_benchmark_run.py receive --work <作業場所>

- `send` と `receive` は、`grade` を GitHub Actions（amd64）で流す。`send` が採点していない差分を渡してワークフローを起動し、
  実行が終わった後に `receive` が結果を `<作業場所>/results.jsonl` へ足す。`grade` と同じく、結果の無い組が残れば終了コード 1 で終わる
- `solve` は AI の費用が掛かり、問題 × `light`・`standard` ごとに非公開のリポジトリを `--owner` の下に作る。流す前に `ndf-ask:cost` で承認を受け、その額を `--cap-usd` に渡す
- `solve` の `light`・`standard` は、作るリポジトリの `phase` を `initial` と書くので、人が自分の端末で打つ。AI の中からは断る（#7664）
- `solve --forms single` は GitHub に何も作らない。残りの形は、同じ `--work` でもう一度流せば続きから解かせる
- `solve` は AI を呼ぶ 1 回ごとの費用を `<作業場所>/spent.jsonl` へ足し、次の 1 回で `--cap-usd` を超える見込みなら、新しい組を始めずに終了コード 3 で終わる
- `solve` は `<作業場所>/solved.jsonl`、`grade` は `<作業場所>/results.jsonl`（`estimate`・`report` の入力）へ、1 問 × 1 つの比べる形ごとに 1 行を足す。
  もう一度流すと、行のある組を飛ばす。失敗した組は行を書かず、残りを進めてから終了コード 1 で終わる
- `grade` は、環境変数 `TMPDIR` に Docker のデーモンから見える場所を渡して流す（公式の採点が、一時ディレクトリをコンテナへマウントする）
- 評価の答えは、一覧にも作業場所にも書かない。`grade` が一時ディレクトリへ取り、終われば消す
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, NamedTuple, Optional

from pipeline_benchmark import FORMS, LEAK, NEEDS_APPROVAL, read_jsonl

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "ndf"
WORKFLOWS = Path("contracts/workflow/run")

DATASET = "SWE-bench-Live/MultiLang"
SPLITS = ("c", "cpp", "go", "js", "rust", "java", "ts", "cs")
ROWS_URL = "https://datasets-server.huggingface.co/rows"
PAGE = 100
# 解く側に渡してよい項目。答え（`patch`・`test_patch`・テストの名前）とヒントは、取った時点で捨てる
PUBLIC = ("instance_id", "repo", "base_commit", "created_at", "problem_statement")

HARNESS = "https://github.com/microsoft/SWE-bench-Live"
HARNESS_COMMIT = "f04ca5c17493fea076b3ae0eee7d21916c074bda"
PATCH_REJECTED = "PATCH FAILED TO APPLY CLEANLY"  # 公式の採点が、当たらない差分で出す文

# `grade` を GitHub Actions で流すリポジトリとワークフロー（#6885）
GRADE_REPO = "devbasex/ai-plugins"
GRADE_WORKFLOW = "pipeline-benchmark-grade.yml"

# 1 回の費用の、試す前の見込み（USD）。その形の実費が 1 回でも分かれば、実費の最大に置き換わる
FORECAST_USD = {"single": 1.0, "light": 15.0, "standard": 15.0}

SINGLE_SECONDS = 5400  # `ndf run` のコードを書く工程の時間の上限と同じ
SINGLE_PROMPT = "この作業場所のリポジトリで、次の Issue を直してください。ファイルを書き換えて終わりにし、質問はしないでください。\n\n"


class Problem(NamedTuple):
    instance_id: str
    repo: str
    base_commit: str
    problem_statement: str


class Solved(NamedTuple):
    """1 問を 1 つの比べる形で解かせた結果。`finished` は工程が最後まで進んだか。"""

    patch: bytes
    usd: float
    finished: bool


class CapReached(Exception):
    """次の 1 回で、費用の上限を超える見込みである。"""


class Spending:
    """AI を呼ぶ 1 回ごとの費用の記録（追記だけ。同じ `call` は後の行が今の値）と、その合計の上限。

    始める前に見込みの額を書き、実費が分かれば書き足す。途中で落ちて実費を読めない回は、見込みの額のまま合計に残る。"""

    def __init__(self, path: Path, cap: float) -> None:
        self.path, self.cap = path, cap
        self._lock = threading.Lock()
        self._reached = False
        self.calls: dict[int, dict[str, Any]] = {r["call"]: r for r in read_jsonl(path)} if path.is_file() else {}

    def total(self) -> float:
        return sum(r["usd"] for r in self.calls.values())

    def _write(self, row: dict[str, Any]) -> None:
        self.calls[row["call"]] = row
        write_rows(self.path, [row], "a")

    def start(self, instance_id: str, form: str) -> int:
        """始めてよければ見込みの額を記録して番号を返す。上限を超える見込みなら `CapReached`（1 度上げたら、安い別の形も始めない）。"""
        with self._lock:
            known = [r["usd"] for r in self.calls.values() if r["form"] == form and r["actual"] and r["usd"] > 0]
            usd = max(known, default=FORECAST_USD[form])
            self._reached = self._reached or self.total() + usd > self.cap
            if self._reached:
                raise CapReached(
                    f"使った額 {self.total():.2f} USD に次の 1 回の見込み {usd:.2f} USD を足すと、上限 {self.cap:.2f} USD を超える"
                )
            call = len(self.calls) + 1
            self._write({"call": call, "instance_id": instance_id, "form": form, "usd": usd, "actual": False})
            return call

    def settle(self, call: int, usd: float) -> None:
        """`call` の実費を記録する。"""
        with self._lock:
            self._write({**self.calls[call], "usd": round(usd, 4), "actual": True})


def run(*args: str, cwd: Optional[Path] = None, stdin: Optional[bytes] = None) -> bytes:
    """コマンドを流して標準出力を返す。落ちたら標準エラーを添えて `RuntimeError`。"""
    done = subprocess.run(args, cwd=cwd, input=stdin, capture_output=True)
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])} が落ちた（終了コード {done.returncode}）: {done.stderr.decode(errors='replace')[-2000:]}")
    return done.stdout


def git(cwd: Path, *args: str, stdin: Optional[bytes] = None) -> str:
    return run("git", *args, cwd=cwd, stdin=stdin).decode().strip()


# --- 問題の一覧 ---


def public_row(row: dict[str, Any]) -> dict[str, Any]:
    return {k: row[k] for k in PUBLIC}


def dataset_rows() -> Iterator[dict[str, Any]]:
    """評価の全部の問題。答えも含むので、そのままファイルに書かない。"""
    for split in SPLITS:
        offset, total = 0, 1
        while offset < total:
            query = urllib.parse.urlencode({"dataset": DATASET, "config": "default", "split": split, "offset": offset, "length": PAGE})
            with urllib.request.urlopen(f"{ROWS_URL}?{query}", timeout=120) as got:
                page = json.load(got)
            yield from (r["row"] for r in page["rows"])
            offset, total = offset + PAGE, page["num_rows_total"]


# --- 解かせる ---


def fixed_plugin(form: str, to: Path) -> Path:
    """モードを `form` に固定した NDF の写しを `to` に作り、エントリポイントを返す。

    `ndf run` は初期開発のフェーズで `mode.json` の `initial` のモードを使うので、写しのその値を替える。
    途中で別のモードへ移ると比べる形が混ざるので、モードを切り替える工程は外す。"""
    shutil.copytree(PLUGIN, to, ignore=shutil.ignore_patterns("__pycache__", ".venv", "tests"))
    mode, workflow = to / WORKFLOWS / "mode.json", to / WORKFLOWS / f"{form}.json"
    mode.write_text(json.dumps({**json.loads(mode.read_text(encoding="utf-8")), "initial": form}, ensure_ascii=False), encoding="utf-8")
    steps = json.loads(workflow.read_text(encoding="utf-8"))
    steps["steps"] = [s for s in steps["steps"] if s["run"] != "switch"]
    workflow.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")
    return to / "bin" / "ndf"


def ai_steps() -> list[str]:
    """`light`・`standard` のモードで AI を呼ぶ工程の名前（切り替えの工程を除く）。"""
    found: set[str] = set()
    for form in ("light", "standard"):
        workflow = json.loads((PLUGIN / WORKFLOWS / f"{form}.json").read_text(encoding="utf-8"))
        steps = {s["id"]: s for s in workflow["steps"]} | workflow["repair"]
        found |= {name for name, s in steps.items() if "prompt" in s and s["run"] != "switch"}
    return sorted(found)


def settings_files(model: str) -> dict[str, str]:
    """解かせるリポジトリに置く NDF の設定。フェーズを初期開発にし、どの工程も `model` の新しい会話で呼ばせる。"""
    run_settings = {"talk": "fresh", "steps": {name: {"model": model} for name in ai_steps()}}
    return {
        ".ndf/project.json": json.dumps({"version": 1, "phase": "initial"}),
        ".ndf/settings.json": json.dumps({"version": 1, "run": run_settings}),
    }


def seed(problem: Problem, source: str, files: dict[str, str], to: Path) -> None:
    """`source` の元の版の中身と `files` だけを 1 つのコミットにした `main` を、`to` に作る。元の履歴は `main` からたどれない。"""
    to.mkdir(parents=True)
    git(to, "init", "-q", "-b", "main")
    git(to, "fetch", "-q", "--depth", "1", "--no-tags", source, problem.base_commit)
    git(to, "read-tree", "FETCH_HEAD")
    for path, text in files.items():
        blob = git(to, "hash-object", "-w", "--stdin", stdin=text.encode())
        git(to, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
    who = ("-c", "user.name=ndf-bench", "-c", "user.email=ndf-bench@example.com")
    commit = git(to, *who, "commit-tree", git(to, "write-tree"), "-m", "問題の元の版")
    git(to, "update-ref", "refs/heads/main", commit)


def diff(tree: Path, *revs: str) -> bytes:
    """NDF の設定を除いた差分。改行と文字コードを変えないよう、バイト列で返す。"""
    return run(
        "git",
        "diff",
        "--binary",
        "--no-ext-diff",
        "--no-color",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        *revs,
        "--",
        ".",
        ":(exclude).ndf",
        cwd=tree,
    )


def solve_single(problem: Problem, tree: Path, model: str, paid: Callable[[float], None]) -> Solved:
    """工程なし。1 回の `claude -p` に、作業場所の読み書きだけを許して書かせる（コマンドも Web も使えない）。実費は分かり次第 `paid` へ渡す。"""
    done = subprocess.run(
        ["claude", "-p", "--restricted", "--strict-mcp-config", "--tools", "Read,Edit,Write,Grep,Glob", "--permission-mode", "acceptEdits",
         "--permission-prompts", "none", "--model", model, "--output-format", "json"],
        cwd=tree, input=(SINGLE_PROMPT + problem.problem_statement).encode(), capture_output=True, timeout=SINGLE_SECONDS,
    )  # fmt: skip
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        raise RuntimeError(
            f"claude が JSON を返さない（終了コード {done.returncode}）: {done.stderr.decode(errors='replace')[-2000:]}"
        ) from None
    paid(answer["total_cost_usd"])
    if answer["is_error"]:
        raise RuntimeError(f"claude が落ちた: {str(answer.get('result'))[-2000:]}")
    git(tree, "add", "-A")
    return Solved(diff(tree, "--cached", "HEAD"), answer["total_cost_usd"], True)


def publish(problem: Problem, source: Path, tree: Path, name: str) -> str:
    """非公開のリポジトリ `name` に問題を置いて `tree` へ clone し、立てた Issue の番号を返す。"""
    run("gh", "repo", "create", name, "--private")
    run("gh", "api", "-X", "PUT", f"repos/{name}/actions/permissions", "-F", "enabled=false")  # 元のリポジトリの CI を流さない
    git(source, "push", "-q", f"https://github.com/{name}.git", "main:main")
    title, _, _ = problem.problem_statement.strip().partition("\n")
    made = run("gh", "issue", "create", "-R", name, "--title", title[:200], "--body-file", "-", stdin=problem.problem_statement.encode())
    run("git", "clone", "-q", f"https://github.com/{name}.git", str(tree))
    return made.decode().strip().rsplit("/", 1)[-1]


def solve_ndf(tree: Path, ndf: Path, number: str, paid: Callable[[float], None]) -> Solved:
    """モードを固定した `ndf` で Issue `number` を最後まで進めさせ、マージされた差分を返す。実費は分かり次第 `paid` へ渡す。"""
    base = git(tree, "rev-parse", "HEAD")
    subprocess.run([str(ndf), "run", number], cwd=tree, stdout=sys.stderr)  # 止まっても記録と差分から結果を読む
    item = json.loads(run(str(ndf), "run", "--report", number, cwd=tree))["items"][0]
    paid(item["usd"])
    git(tree, "fetch", "-q", "origin", "main")
    return Solved(diff(tree, base, "origin/main"), item["usd"], item["result"] in ("done", "partial"))


# --- 答えを読んだ跡 ---


def _signs(repo: str) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """元のリポジトリ `repo` か評価の一覧を読んだ跡の形（Web の Tool 用, コマンド用）。

    コマンドには自分のパッケージの名前として `github.com/<repo>/...` が出る（Go など）ので、GitHub を読みに行く形だけに絞る。"""
    name = re.escape(repo)
    listing = r"swe-?bench"
    fetches = (
        rf"github\.com[/:]{name}(\.git\b|/(pull|pulls|commit|commits|compare|issues|releases|archive|tree|blob|raw)\b)",
        rf"(raw\.githubusercontent|codeload\.github)\.com/{name}\b",
        rf"\brepos/{name}\b",
        rf"(-R|--repo)[ =]['\"]?{name}\b",
        rf"\brepo:{name}\b",
        rf"\bgit\b[^\n]*\b(clone|fetch|pull|ls-remote|remote)\b[^\n]*{name}\b",
    )
    return re.compile(f"{name}|{listing}", re.I), re.compile("|".join((*fetches, listing)), re.I)


def _tool_uses(records: Iterable[Path]) -> Iterator[tuple[str, str]]:
    """会話の記録から、AI が呼んだ Tool の名前と入力（文字列）を順に返す。"""
    for path in records:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                message = json.loads(line).get("message")
            except ValueError:  # 書きかけの行
                continue
            content = message.get("content") if isinstance(message, dict) else None
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    yield (
                        block["name"],
                        "\n".join(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in block["input"].values()),
                    )


def leak_evidence(repo: str, records: list[Path]) -> Optional[str]:
    """答えを見た疑いの根拠（AI が打った Tool の入力）。跡が無ければ None。記録が無ければ、見ていないと言えないので疑いにする。"""
    if not records:
        return "解く AI の会話の記録が見つからない"
    web, command = _signs(repo)
    for name, text in _tool_uses(records):
        sign = web if name in ("WebFetch", "WebSearch") else command if name == "Bash" else None
        if sign is not None and sign.search(text):
            return f"{name}: {text[:500]}"
    return None


def session_records(tree: Path, environ: dict[str, str]) -> list[Path]:
    """作業場所 `tree`（とその下の worktree）で動いた Claude Code の会話の記録。"""
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(tree))
    homes = {Path(environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").resolve(), (Path.home() / ".claude").resolve()}
    folders = {
        f.resolve()
        for h in homes
        if (h / "projects").is_dir()
        for f in (h / "projects").iterdir()
        if f.name == slug or f.name.startswith(f"{slug}-")
    }
    return sorted(p for f in folders for p in f.rglob("*.jsonl"))


def solved_row(problem: Problem, form: str, got: Solved, seconds: float, evidence: Optional[str]) -> dict[str, Any]:
    if evidence is not None:
        failure: Optional[str] = LEAK
    elif got.patch.strip():
        failure = None
    else:
        failure = "no_patch" if got.finished else "stopped"
    return {
        "instance_id": problem.instance_id, "form": form, "usd": round(got.usd, 4), "seconds": round(seconds),
        "failure": failure, "evidence": evidence,
    }  # fmt: skip


def patch_file(work: Path, instance_id: str, form: str) -> Path:
    return work / "patches" / f"{instance_id}.{form}.diff"


def solve_one(
    problem: Problem, form: str, work: Path, source: Path, plugins: dict[str, Path], model: str, owner: str, spending: Spending
) -> dict[str, Any]:
    call = spending.start(problem.instance_id, form)

    def paid(usd: float) -> None:
        spending.settle(call, usd)

    tree = work / "solve" / problem.instance_id / form
    tree.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    number = ""
    try:
        if form == "single":
            run("git", "clone", "-q", source.as_uri(), str(tree))
        else:
            number = publish(problem, source, tree, f"{owner}/{work.name}-{problem.instance_id}-{form}")
    except Exception:
        paid(0.0)  # AI を呼ぶ前に落ちた
        raise
    got = solve_single(problem, tree, model, paid) if form == "single" else solve_ndf(tree, plugins[form], number, paid)
    seconds = time.monotonic() - start
    out = patch_file(work, problem.instance_id, form)
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(got.patch)
    return solved_row(problem, form, got, seconds, leak_evidence(problem.repo, session_records(tree, dict(os.environ))))


# --- 採点 ---


class Harness(NamedTuple):
    """公式の採点。`folder`（採点の道具・評価の一覧・採点の出力）は採点の間だけある一時ディレクトリ。"""

    folder: Path

    @classmethod
    def install(cls, folder: Path) -> Harness:
        code = folder / "harness"
        run("git", "clone", "-q", "--recurse-submodules", HARNESS, str(code))
        git(code, "checkout", "-q", "--recurse-submodules", HARNESS_COMMIT)
        run("uv", "venv", "-q", "--python", "3.12", str(folder / "venv"))
        run("uv", "pip", "install", "-q", "--python", str(folder / "venv"), "-e", str(code), "-e", str(code / "launch"))
        return cls(folder)

    def grade(self, instance_id: str, patch: Optional[bytes], label: str, last: bool) -> str:
        """1 つの差分（None なら評価の正解の差分）を採点し、`resolved` か `FAILURES` の名前を返す。`last` なら終わりにイメージを消す。"""
        out = self.folder / "out" / f"{instance_id}.{label}"
        out.mkdir(parents=True)
        given = "gold"
        if patch is not None:
            given = str(out / "patch.json")
            Path(given).write_text(json.dumps({instance_id: {"model_patch": patch.decode(errors="surrogateescape")}}), encoding="utf-8")
        command = [str(self.folder / "venv" / "bin" / "python"), "-m", "evaluation.evaluation", "--dataset", DATASET, "--platform", "linux",
                   "--patch_dir", given, "--output_dir", str(out), "--workers", "1", "--overwrite", "1", "--instance_ids", instance_id]  # fmt: skip
        start = time.monotonic()
        done = subprocess.run(
            [*command, *(["--remove-image"] if last else [])],
            cwd=self.folder / "harness", env={**os.environ, "HF_HOME": str(self.folder / "hf")}, capture_output=True, text=True, errors="replace",
        )  # fmt: skip
        got = verdict(instance_id, official_results(out / "results.json"), done.stdout)
        print(f"{instance_id} {label}: 採点に {time.monotonic() - start:.0f} 秒", file=sys.stderr, flush=True)
        # イメージを消す前に出す。どの段で落ちたかを、ディスクの空きと出力の末尾で見る
        if got == "harness_error" or (patch is None and got == "patch_failed"):
            free = shutil.disk_usage(self.folder).free / 2**30
            print(
                f"{instance_id} {label}: 採点の環境の誤り（ディスクの空き {free:.1f} GB）\n{done.stdout[-1500:]}\n{done.stderr[-1500:]}",
                file=sys.stderr, flush=True,
            )  # fmt: skip
        if patch is None and got != "resolved":
            self.remove_image(instance_id)  # この問題の採点は続かない。ディスクを空けて、結果の行を書けるようにする
        if patch is None and got == "tests_failed":
            report = json.loads((out / instance_id / "report.json").read_text(encoding="utf-8"))
            print(f"{instance_id}: 正解の差分がこのマシンで通らない（{tally(report)}）", file=sys.stderr)
        if patch is None and got == "patch_failed":
            print(
                f"{instance_id}: 正解の差分が当たらない。全問で当たらないなら、TMPDIR が Docker のデーモンから見える場所かを確かめる"
                "（公式の採点は差分をマウントで渡す）",
                file=sys.stderr,
            )
        return got

    def remove_image(self, instance_id: str) -> None:
        """公式の採点の評価のイメージを消す（`--remove-image` と同じ）。

        ディスクが尽きると Python は一時ディレクトリを作れず起動の途中で落ちるので、一時ファイルの要らない docker のコマンドで消す。
        消せなくても、結果の行を書くために先へ進む（公式の採点の消し方も、失敗を出して進む）。"""
        done = subprocess.run(["docker", "image", "rm", "-f", image_name(instance_id)], capture_output=True, text=True, errors="replace")
        if done.returncode != 0:
            print(f"{instance_id}: 評価のイメージを消せなかった（終了コード {done.returncode}）: {done.stderr[-1500:]}", file=sys.stderr)


def image_name(instance_id: str) -> str:
    """公式の採点の評価のイメージの名前（`HARNESS_COMMIT` の `evaluation.evaluation.get_default_image_name` の linux と同じ）。"""
    return "starryzhang/sweb.eval.x86_64." + instance_id.replace("__", "_1776_").lower()


def official_results(path: Path) -> dict[str, Any]:
    """公式の採点の `results.json`。無いか読めない（ディスクが尽きて書けなかったなど）なら空にし、採点の環境の誤りにする。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def verdict(instance_id: str, results: dict[str, Any], log: str) -> str:
    """公式の採点の `results.json` と標準出力から、`resolved` か `FAILURES` の名前を決める。"""
    if instance_id in results.get("success_ids", []):
        return "resolved"
    if instance_id not in results.get("failure_ids", []):
        return "harness_error"
    return "patch_failed" if PATCH_REJECTED in log else "tests_failed"


def tally(report: dict[str, Any]) -> str:
    """公式の採点の `report.json` の、通った・落ちたテストの件数。答えの手がかりになるテストの名前は出さない。"""
    counts = {s: sum(len(report[kind][s]) for kind in ("PASS_TO_PASS", "FAIL_TO_PASS")) for s in ("success", "failure")}
    return f"通った {counts['success']} 件・落ちた {counts['failure']} 件"


def file_diffs(patch: bytes) -> list[tuple[bytes, bytes]]:
    """差分をファイルごとに分け、見出しの行（`diff --git a/… b/…`）と中身を返す。"""
    parts = re.split(rb"^(?=diff --git )", patch, flags=re.M)
    return [(part.partition(b"\n")[0], part) for part in parts if part.startswith(b"diff --git ")]


def without_graded_tests(patch: bytes, test_patch: bytes) -> bytes:
    """採点のテスト `test_patch` が変えるファイルを、解いた差分から外す。

    公式の採点は `test_patch` を先に当てるので、解く AI が同じテストのファイルを変えると、直しが正しくても衝突する。"""
    graded = {head for head, _ in file_diffs(test_patch)}
    return b"".join(part for head, part in file_diffs(patch) if head not in graded)


Grade = Callable[[str, Optional[bytes], str, bool], str]


def grade_rows(rows: list[dict[str, Any]], patches: Callable[[str, str], bytes], grade: Grade) -> list[dict[str, Any]]:
    """同じ問題の行をまとめて採点する。正解の差分がこのマシンで通らないか当たらない問題は、解けたかを決められないので採点の環境の誤りにする。"""
    given = {r["form"]: patches(r["instance_id"], r["form"]) for r in rows if r["failure"] is None}
    verdicts = {form: "no_patch" for form, patch in given.items() if not patch.strip()}
    pending = [r for r in rows if r["form"] in given.keys() - verdicts.keys()]
    if pending:
        instance_id = pending[0]["instance_id"]
        valid = grade(instance_id, None, "gold", False) == "resolved"
        for at, r in enumerate(pending, 1):
            verdicts[r["form"]] = grade(instance_id, given[r["form"]], r["form"], at == len(pending)) if valid else "harness_error"
    out = []
    for r in rows:
        failure = r["failure"] or verdicts[r["form"]]
        resolved = failure == "resolved"
        kept = {k: r[k] for k in ("instance_id", "form", "usd", "seconds")}
        out.append({**kept, "resolved": resolved, "failure": None if resolved else failure})
    return out


# --- 流し方 ---


def write_rows(path: Path, rows: Iterable[dict[str, Any]], how: str) -> None:
    """1 行 1 JSON で書く。`how` は `w`（作り直す）か `a`（足す）。"""
    with path.open(how, encoding="utf-8") as out:
        out.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def recorded(path: Path) -> set[tuple[str, str]]:
    return {(r["instance_id"], r["form"]) for r in read_jsonl(path)} if path.is_file() else set()


def run_all(tasks: dict[str, Callable[[], list[dict[str, Any]]]], workers: int, out: Path) -> int:
    """`tasks` を並べて流し、返った行を `out` へ足す。落ちたものは理由を出して残りを進め、落ちた数を返す。

    費用の上限に当たったものがあれば、始まっているものの終わりを待って `CapReached` を上げる（残りは `Spending.start` が始めさせない）。"""
    failed = 0
    reached: Optional[CapReached] = None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        started = {pool.submit(task): name for name, task in tasks.items()}
        for done in as_completed(started):
            try:
                rows = done.result()
            except CapReached as exc:
                reached = exc
                continue
            except Exception as exc:  # noqa: BLE001 外部コマンド: 1 組の失敗で、残りの組を止めない
                failed += 1
                print(f"{started[done]}: 落ちた: {exc}", file=sys.stderr, flush=True)
                continue
            write_rows(out, rows, "a")
            print(f"{started[done]}: 終わった", file=sys.stderr, flush=True)
    if reached:
        raise reached
    return failed


def solve_all(instances: Path, ids: Path, work: Path, model: str, owner: str, cap: float, workers: int, chosen: Sequence[str]) -> int:
    if any((p / ".git").exists() for p in (work, *work.parents)):
        raise SystemExit(f"--work {work} は Git のリポジトリの外に置く（解く AI が、親のディレクトリの指示書を読む）")
    out = work / "solved.jsonl"
    rows = {r["instance_id"]: r for r in read_jsonl(instances)}
    problems = [Problem(**{k: rows[i][k] for k in Problem._fields}) for i in ids.read_text(encoding="utf-8").split()]
    done = recorded(out)
    spending = Spending(work / "spent.jsonl", cap)
    with tempfile.TemporaryDirectory() as made:  # 種と NDF の写しは作り直せるので、作業場所に残さない
        temp = Path(made)
        plugins = {form: fixed_plugin(form, temp / "ndf" / form) for form in chosen if form != "single"}
        tasks = {}
        for p in problems:
            forms = [f for f in chosen if (p.instance_id, f) not in done]
            if forms:
                source = temp / "seed" / p.instance_id
                seed(p, f"https://github.com/{p.repo}.git", settings_files(model), source)
            for f in forms:
                tasks[f"{p.instance_id} {f}"] = lambda p=p, f=f, s=source: [solve_one(p, f, work, s, plugins, model, owner, spending)]
        try:
            return run_all(tasks, workers, out)
        finally:
            print(f"使った額の合計: {spending.total():.2f} USD（上限 {cap:.2f} USD）", file=sys.stderr)


def ungraded(work: Path) -> list[dict[str, Any]]:
    done = recorded(work / "results.jsonl")
    return [r for r in read_jsonl(work / "solved.jsonl") if (r["instance_id"], r["form"]) not in done]


def grade_all(work: Path, workers: int) -> int:
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in ungraded(work):
        groups.setdefault(r["instance_id"], []).append(r)
    test_patches = {r["instance_id"]: r["test_patch"].encode() for r in dataset_rows() if r["instance_id"] in groups}

    def solution(instance_id: str, form: str) -> bytes:
        return without_graded_tests(patch_file(work, instance_id, form).read_bytes(), test_patches[instance_id])

    with tempfile.TemporaryDirectory() as made:
        harness = Harness.install(Path(made))
        tasks = {i: lambda rows=rows: grade_rows(rows, solution, harness.grade) for i, rows in groups.items()}
        return run_all(tasks, workers, work / "results.jsonl")


# --- 採点を GitHub Actions で流す ---


def sent_file(work: Path) -> Path:
    """採点に渡して、まだ結果を受け取っていないブランチの名前を置くファイル。"""
    return work / "sent"


def delete_branch(branch: str) -> None:
    run("gh", "api", "-X", "DELETE", f"repos/{GRADE_REPO}/git/refs/heads/{branch}")


def send(work: Path) -> int:
    """採点していない差分だけを一時のブランチに置き、採点のワークフローを起動する。"""
    sent = sent_file(work)
    if sent.exists():
        raise SystemExit(f"前に送った採点（{sent.read_text(encoding='utf-8')}）を receive で受け取ってから送る")
    rows = ungraded(work)
    if not rows:
        raise SystemExit("採点していない差分が無い")
    with tempfile.TemporaryDirectory() as made:
        tree = Path(made)
        write_rows(tree / "solved.jsonl", rows, "w")
        (tree / "patches").mkdir()
        for r in rows:
            if r["failure"] is None:
                shutil.copy(patch_file(work, r["instance_id"], r["form"]), tree / "patches")
        git(tree, "init", "-q")
        git(tree, "add", "-A", "-f")
        git(tree, "-c", "user.name=ndf-bench", "-c", "user.email=ndf-bench@example.com", "commit", "-q", "-m", "採点に渡す差分")
        branch = f"benchmark-grade/{work.name}-{git(tree, 'rev-parse', '--short=12', 'HEAD')}"
        git(tree, "push", "-q", f"https://github.com/{GRADE_REPO}.git", f"HEAD:refs/heads/{branch}")
    ids = json.dumps(sorted({r["instance_id"] for r in rows}))
    try:
        run("gh", "workflow", "run", GRADE_WORKFLOW, "-R", GRADE_REPO, "-f", f"ids={ids}", "-f", f"solved={branch}")
    except RuntimeError:
        delete_branch(branch)
        raise
    sent.write_text(branch, encoding="utf-8")
    print(branch)
    return 0


def receive(work: Path) -> int:
    """終わった採点の結果を `results.jsonl` へ足し、一時のブランチを消す。結果の無い組の数を返す（もう一度 `send` すれば、その組だけを送る）。"""
    sent = sent_file(work)
    if not sent.exists():
        raise SystemExit("受け取る採点が無い（先に send を流す）")
    branch = sent.read_text(encoding="utf-8")
    listed = run("gh", "run", "list", "-R", GRADE_REPO, "--workflow", GRADE_WORKFLOW, "--limit", "100",
                 "--json", "databaseId,displayTitle,status")  # fmt: skip
    found = next((r for r in json.loads(listed) if r["displayTitle"] == branch), None)
    if found is None or found["status"] != "completed":
        raise SystemExit(f"{branch} の採点はまだ終わっていない")
    number = str(found["databaseId"])
    artifacts = json.loads(run("gh", "api", f"repos/{GRADE_REPO}/actions/runs/{number}/artifacts"))["total_count"]
    if artifacts:  # 1 つも無いと `gh run download` が落ちる
        with tempfile.TemporaryDirectory() as made:
            run("gh", "run", "download", number, "-R", GRADE_REPO, "--dir", made)
            done = recorded(work / "results.jsonl")
            rows = [r for p in sorted(Path(made).rglob("results.jsonl")) for r in read_jsonl(p)]
        write_rows(work / "results.jsonl", [r for r in rows if (r["instance_id"], r["form"]) not in done], "a")
    delete_branch(branch)
    sent.unlink()
    left = ungraded(work)
    for r in left:
        print(f"{r['instance_id']} {r['form']}: 採点の結果が無い（gh run view {number} -R {GRADE_REPO} で理由を見る）", file=sys.stderr)
    return len(left)


def inside_ai() -> bool:
    """AI のランタイム（Claude Code か Codex）の中で動いているか。"""
    return bool(os.environ.get("CLAUDECODE") or os.environ.get("CODEX_THREAD_ID"))


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="問題の一覧を、答えを除いて取る")
    f.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("solve", help="選んだ問題を 3 つの比べる形で解かせる（AI の費用が掛かる）")
    s.add_argument("--instances", type=Path, required=True)
    s.add_argument("--ids", type=Path, required=True, help="pipeline_benchmark.py select の出力")
    s.add_argument("--work", type=Path, required=True, help="Git のリポジトリの外の作業場所。名前は、作るリポジトリの名前の頭になる")
    s.add_argument("--model", required=True, help="3 つの形で使うモデルの名前")
    s.add_argument("--owner", required=True, help="検証用のリポジトリを作る GitHub の持ち主")
    s.add_argument(
        "--forms",
        nargs="+",
        choices=FORMS,
        default=list(FORMS),
        help="解かせる比べる形（既定は全部）。single だけなら GitHub に何も作らない",
    )
    s.add_argument("--cap-usd", type=float, required=True, help="承認された額。この作業場所で使った合計が超える見込みなら止まる")
    s.add_argument("--workers", type=int, default=1)
    g = sub.add_parser("grade", help="解かせた差分を公式の採点に掛ける（Docker が要る）")
    g.add_argument("--work", type=Path, required=True)
    g.add_argument("--workers", type=int, default=1)
    for name, about in (
        ("send", "解かせた差分を渡し、採点を GitHub Actions で始める"),
        ("receive", "GitHub Actions で終わった採点の結果を受け取る"),
    ):
        sub.add_parser(name, help=about).add_argument("--work", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "fetch":
        write_rows(a.out, map(public_row, dataset_rows()), "w")
        return 0
    if a.cmd == "solve" and set(a.forms) != {"single"} and inside_ai():
        ap.error(
            "light・standard は、作るリポジトリの phase を initial と書くので、人が自分の端末で打つ（AI の中からは --forms single だけ）"
        )
    work = a.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if a.cmd in ("send", "receive"):
        return 1 if (send if a.cmd == "send" else receive)(work) else 0
    try:
        failed = (
            solve_all(a.instances, a.ids, work, a.model, a.owner, a.cap_usd, a.workers, a.forms)
            if a.cmd == "solve"
            else grade_all(work, a.workers)
        )
    except CapReached as exc:
        print(f"費用の上限で止めた: {exc}", file=sys.stderr)
        return NEEDS_APPROVAL
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
