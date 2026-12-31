"""サブコマンド `ndf project`: プロジェクトの設定（`.ndf/project.json`）の判定・測定・書き出し・ブランチ戦略・スキーマ（#3569）。

    ndf project check   [--force] [--root <ディレクトリ>]                              # 設定が新しいか
    ndf project measure --out <ファイル> [--budget <秒>] [--root <ディレクトリ>]          # リポジトリと CI を測る
    ndf project write   --measure <ファイル> [--answers <ファイル>] [--dry-run] [--root <ディレクトリ>]  # 設定を書き出す
    ndf project branch-strategy <init|measure|write|remove> [--kind <種類>] [--answers <ファイル>] [--result <ファイル>]
                        [--digest <ハッシュ>] [--choice <質問の ID>] [--dry-run] [--root <ディレクトリ>]  # ブランチ戦略の設定を作る・測る・書く・消す
    ndf project schema  [--out <ファイル>]                                                # 設定の JSON Schema を出す
    ndf project approval [--root <ディレクトリ>]                                    # 承認の道筋と、設定を替えたときの違いを出す
    ndf project phase [--setup] [--root <ディレクトリ>]                             # 段階（phase）を決める材料と、推す値と、質問の下書きを出す
    ndf project protect [--digest <ハッシュ>] [--root <ディレクトリ>]                   # 設定から GitHub の ruleset を作る・直す

`check` の終了コード: 0 = 新しい / 3 = 無い・古い（`--force` なら新しくても 3。種類 `not_applicable`）/ 2 = 壊れている
（種類 `invalid`）/ 1 = 判定できない（git の外・解析の記録が無く、Git の履歴と設定の中身からも決められない。種類 `unknown`）。LLM も GitHub も呼ばず、ファイルを書かない。
`measure` は `--out` だけを書き、`gh` へは読む要求だけを渡す。0 = 書けた（項目が不明でも 0）/ 1 = `--out` を書けない。
`write` は 0 = 書けた・書くものが無い / 1 = 書けない / 2 = 既存の設定が壊れている。
結果は 1 行の結果 JSON（形は contracts/schemas/io/project.result.schema.json）。その前に人が読む行を出す。

`branch-strategy` だけはセクション `branch_strategy` の作成の結果（形は contracts/schemas/io/branch-strategy.result.schema.json）
を 1 行の JSON で出す。終了コードは ok 0・ask 3・stopped 1・読めない 2。
書く動詞（init・write・remove）は `--digest` を渡すと示した差分のハッシュが合うときだけ書き、渡さなければ差分と
ハッシュを示すだけにする（init は `--dry-run` が無ければ書く）。

`approval` はメインディレクトリの設定から、Issue の PR と版上げの PR ごとに、待つもの・マージする主体・理由の設定・値を 1 つ替えたときの
違い・使う Skill を返す（`core.approval_route.current_routes`）。設定を書かず、GitHub も呼ばない。0 = 返せた / 2 = 設定が壊れている / 1 = git の外。

`phase` は git と GitHub から集めた事実・判定（新しいかほとんど空・中身がある・調べきれない・対象外）・推す値・`ndf ask open` に渡せる質問の下書きを返す
（`phase_facts`・`phase_judge`・`phase_question`）。`--setup` を付けたときだけ、判定が `new` なら既定のブランチへ `initial` を書く（`phase_setup`）。0 = 返せた（調べきれなくても 0）/ 2 = 設定が壊れている / 1 = git の外。

`protect` は設定から NDF が前提にする GitHub の ruleset（本番ブランチ・リリースのタグ）を組み、`--digest` が無ければ
差分とハッシュを示すだけ、合えば変える（`protect_cli`）。
"""

from __future__ import annotations

import argparse
import os
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from filelock import FileLock, Timeout

from ndf import cli, contracts
from ndf.adapters import git
from ndf.contracts import limits, result
from ndf.core import approval_route
from ndf.core import branch_strategy as bs
from ndf.core import places, upgrades
from ndf.core.production_merge import DELIVERIES
from ndf.domains.project import (
    analysis_record,
    check,
    compose,
    measure_ci,
    measure_repo,
    phase_facts,
    phase_judge,
    phase_question,
    phase_setup,
    protect_cli,
    release_targets,
    secret,
    strategy_cli,
    unrecorded,
    write,
)
from ndf.domains.ask.shape import recommended_text
from ndf.domains.project import strategy_write as bw
from ndf.domains.project.items import STATUSES, unknown
from ndf.domains.records import files, jsonfile
from ndf.domains.relay import signals

TOOL = cli.tool_of(__name__)
PHASE_LIMIT = "project.phase-facts"


def _check(args: argparse.Namespace) -> int:
    try:
        got = unrecorded.judge_unrecorded(Path(args.root).resolve(), args.force)
    except check.CheckError as exc:
        return result.emit(result.stopped(TOOL, "unknown", f"判定できない: {exc}"))
    items = [{"kind": got.kind, "reason": r} for r in got.reasons]
    if got.kind == check.FRESH:
        return result.emit(result.result(TOOL, result.OK, "設定は新しい", items=items, metrics={"inputs": got.inputs}))
    if got.kind == check.BROKEN:
        return result.emit(result.stopped(TOOL, "invalid", "；".join(got.reasons), items=items))
    if got.kind == check.UNKNOWN:
        return result.emit(result.stopped(TOOL, "unknown", f"判定できない: {'；'.join(got.reasons)}", items=items))
    label = "無い" if got.kind == check.MISSING else "古い"
    return result.emit(result.stopped(TOOL, "not_applicable", "；".join(got.reasons), summary=f"設定が{label}", items=items))


def _approval(args: argparse.Namespace) -> int:
    try:
        decl = check.load(check.repo_dirs(Path(args.root).resolve()).main)
        rows = approval_route.current_routes(decl if decl is not None else {})
    except check.CheckError as exc:
        return result.emit(result.stopped(TOOL, "unknown", f"設定を読む場所が分からない: {exc}"))
    except (jsonfile.JsonFileError, bs.StrategyError) as exc:
        return result.emit(result.stopped(TOOL, "invalid", f"設定が壊れているので、承認の道筋を決められない: {exc}"))
    summary = approval_route.said_of(decl if decl is not None else {})
    return result.emit(result.result(TOOL, result.OK, summary, items=[{"kind": "approval", **row} for row in rows]))


def _phase(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    try:
        decl = check.load(check.repo_dirs(root).main)
        deadline = time.monotonic() + limits.seconds(PHASE_LIMIT)
        facts = phase_facts.collect_facts(root, deadline)
        judged = phase_judge.judge_phase(facts, phase_facts.phase_rules(), datetime.now(timezone.utc))
        question = phase_question.phase_draft(decl if decl is not None else {}, facts, judged)
        got = phase_setup.set_up(check.repo_dirs(root).main, facts, judged, deadline) if args.setup else phase_setup.Attempt()
    except check.CheckError as exc:
        return result.emit(result.stopped(TOOL, "unknown", f"リポジトリを調べられない: {exc}"))
    except (jsonfile.JsonFileError, upgrades.UpgradeError, bs.StrategyError) as exc:
        return result.emit(result.stopped(TOOL, "invalid", f"設定が壊れているので、段階を判定できない: {exc}"))
    item = {
        "kind": "phase",
        "verdict": judged.verdict,
        "reason": judged.reason,
        "facts": [fact.row(name) for name, fact in facts.items()],
        "recommended": {"value": judged.recommended, "why": judged.why},
        "question": question,
        **{k: v for k, v in {"written": got.written, "waiting": got.waiting, "unwritten": got.why}.items() if v is not None},
    }
    summary = f"判定 {judged.verdict}: {judged.reason}。推す値: {recommended_text(question)}。{_wrote_text(got)}"
    return result.emit(result.result(TOOL, result.OK, summary, items=[item], warnings=[got.notice] if got.notice else []))


def _wrote_text(got: phase_setup.Attempt) -> str:
    """`--setup` で書いたか、書かなかった理由の句。"""
    if got.written is not None:
        return f"段階を自動で書いた: {got.written}"
    if got.waiting is not None:
        return f"利用者の push を待つので書いていない: {got.waiting}"
    return "設定は変えていない" + (f"（{got.why}）" if got.why is not None else "")


def _gh_repo(repo: git.Git, remote: str) -> Optional[str]:
    try:
        return git.repo_of_url(repo.remote_url(remote))
    except git.GitError:  # noqa: NDF401 外部コマンド: リモート名か URL を決められなければリポジトリは不明
        return None


class _Steps:
    """項目ごとの測定。締め切りを越えた・失敗した項目を不明にし、1 項目の失敗で測定を止めない。"""

    def __init__(self, deadline: float) -> None:
        self.deadline = deadline
        self.items: dict[str, Any] = {}

    def __call__(self, key: str, fn: Any) -> Any:
        if time.monotonic() >= self.deadline:
            self.items[key] = unknown("時間切れ")
            return None
        try:
            return fn()
        except measure_repo.TimeUp:  # 途中で締め切りを越えた項目は、読めた分だけで測ったことにしない
            self.items[key] = unknown("時間切れ")
        except Exception as exc:  # noqa: BLE001 ファイル: 1 項目の失敗で測定を止めず、その項目を不明にする
            self.items[key] = unknown(f"測れない: {type(exc).__name__}: {str(exc)[:200]}")
        return None


def _ci_items(tree: measure_repo.Tree, step: _Steps, gh_repo: Optional[str], head: Optional[str]) -> list[str]:
    """CI の項目を入れ、CI の注記を返す。"""
    ci_part = step("ci", lambda: measure_ci.measure(tree, gh_repo, head, step.deadline))
    if not ci_part:
        return []
    step.items["ci"] = ci_part["ci"]
    return list(ci_part["notes"])


def _release_candidates(tree: measure_repo.Tree, state: dict[str, Any], decl: Optional[dict[str, Any]]) -> dict[str, Any]:
    """環境と配る対象の候補（#5465）。ワークフローと compose のファイルは HEAD の木から読む（秘密の名前のファイルは読まない）。"""
    section = decl.get(bs.SECTION) if isinstance(decl, dict) else None
    workflows = {p: tree.text(p) for p in tree.files if p.startswith(release_targets.WORKFLOWS) and p.endswith((".yml", ".yaml"))}
    got = release_targets.candidates(state, section, workflows)
    got[DELIVERIES] += compose.deliveries(measure_repo.compose_texts(tree))
    return got


def measure_project(root: Path, budget: float) -> dict[str, Any]:
    """設定の項目を測る。git の木から測る項目を先に、残りの時間で `gh` の項目を測る。"""
    start = time.monotonic()
    dirs = check.repo_dirs(root)
    repo, main = dirs.top, dirs.main
    tree = measure_repo.Tree(repo.cwd, start + budget)
    step = _Steps(start + budget)
    notes = measure_repo.measure(tree, step, step.items)
    decl = check.load(main)
    state = check.branch_state(repo, check.declared_branches(decl), tree.remote)
    notes += _ci_items(tree, step, _gh_repo(repo, tree.remote), state["head"])
    targets = step("release_candidates", lambda: _release_candidates(tree, state, decl))
    if tree.skipped:
        notes.append(f"秘密の名前のファイルを開かなかった: {'・'.join(tree.skipped[:10])}")
    return {
        "analyzer": check.ANALYZER,
        "elapsed_seconds": round(time.monotonic() - start, 1),
        "items": {k: step.items[k] for k in write.ITEM_KEYS if k in step.items},
        "inputs": check.inputs(repo, tree.files),
        "branch_state": state,
        "release_candidates": targets if targets is not None else release_targets.candidates({}, None, {}),
        "skipped_files": tree.skipped,
        "notes": notes,
    }


def _measure(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    out = Path(args.out).resolve()
    if out.is_relative_to(root):
        return result.emit(result.stopped(TOOL, "check_failed", f"--out はリポジトリの外（一時ディレクトリ）に置く: {out}"))
    budget = args.budget if args.budget is not None else limits.seconds("project.measure")
    try:
        data = secret.mask(measure_project(root, budget))  # 素材の README の冒頭・テストの scripts の値も伏せてから書く
    except (check.CheckError, jsonfile.JsonFileError) as exc:
        return result.emit(result.stopped(TOOL, "unknown", f"測れない: {exc}"))
    try:
        signals.replace_text(out, write.dumps(data))
    except OSError as exc:
        return result.emit(result.stopped(TOOL, "check_failed", f"--out を書けない: {exc}"))
    counts = {s: sum(1 for m in data["items"].values() if m["status"] == s) for s in STATUSES}
    print(f"測定の結果: {out}（{data['elapsed_seconds']} 秒）")
    items = []
    for key, m in data["items"].items():
        print(f"  {write.p_number(key, '')} {key}: {m['status']}{'（' + m['reason'] + '）' if m.get('reason') else ''}")
        items.append({"kind": m["status"], "name": key, **({"reason": m["reason"]} if m.get("reason") else {})})
    metrics = {**counts, "elapsed_seconds": data["elapsed_seconds"], "out": str(out)}
    return result.emit(result.result(TOOL, result.OK, f"測った（{data['elapsed_seconds']} 秒）", items=items, metrics=metrics))


def _read_input(path: Optional[str]) -> dict[str, Any]:
    return jsonfile.read_object(Path(path)) if path else {}


def _inputs(args: argparse.Namespace, dirs: check.RepoDirs) -> write.Inputs:
    """書き出しの入力（解決済みの作業場所のメインディレクトリから読む）。設定が壊れていれば `JsonFileError`、測定の結果か回答が
    読めなければ `WriteError`。前の解析の記録は、無い・読めなければ None（書き出しが作り直す）。"""
    existing = check.load(dirs.main)
    try:
        measured, answers = _read_input(args.measure), _read_input(args.answers)
    except jsonfile.JsonFileError as exc:
        raise write.WriteError(f"測定の結果か回答を読めない: {exc}") from None
    return write.Inputs(dirs.top.cwd, dirs.main, existing, measured, answers, analysis_record.load(dirs.main)[0])


def _unsure(folder: str, reason: str) -> write.WriteError:
    return write.WriteError(f"git が {folder}/ の追跡と無視を確かめられない: {reason}")


def _untracked(repo: git.Git, folder: str) -> None:
    """記録のディレクトリの下に git が追跡するファイルが無いことを確かめる（`.gitignore` を作る前）。あれば・分からなければ `WriteError`。"""
    done = repo.attempt("ls-files", "--", folder)
    if done.returncode != 0:  # 索引を読めなければ、出力が空でも追跡の有無は分からない
        raise _unsure(folder, done.stderr.strip())
    if done.stdout.strip():
        raise write.WriteError(f"{folder}/ の下のファイルが git に追跡されている: {'・'.join(done.stdout.split())}")


def _ignored(ignored: write.Ignored, folder: str, record: str) -> None:
    """計画の `git check-ignore` の結果で、記録のパスが無視されることを確かめる。無視の出所（どの除外の設定か）は問わない。
    無視されない（追跡済みを含む）・分からなければ `WriteError`。"""
    if ignored.error is not None:
        raise _unsure(folder, ignored.error)
    if record not in ignored.rules:
        raise write.WriteError(f"{record} が git に無視されない。{folder}/.gitignore の中身か、記録が追跡されていないかを確かめる")


def _put(f: write.File) -> None:
    try:
        signals.replace_text(f.path, f.new)
    except OSError as exc:
        raise write.WriteError(f"設定を書けない: {exc}") from None


def _guard_record(main: Path, planned: write.Plan, creates_ignore: bool) -> None:
    """記録のディレクトリの下へ書くか、中の `.gitignore` を作るなら、記録が git に無視されることを確かめる（確かめられなければ
    `WriteError`）。`.gitignore` を作るときは、記録のディレクトリの下に追跡されたファイルが
    無いことを確かめる。同じディレクトリの `.gitignore` の `*` はどの除外の設定より優先されるので、追跡されていなければ記録は無視される。
    `.gitignore` が既にあるときは、計画の `git check-ignore` の結果を使う。どちらの回も、計画の `git check-ignore` が判定できなかったら止める。"""
    record = files.relpath("project-analysis")
    folder = str(Path(record).parent)
    if not creates_ignore and not any(f.path.parent == main / folder for f in planned.files):
        return
    if planned.ignored.error is not None:  # 記録のパスを git が扱えない（保存先が別の場所へのリンクなど）。作る回も書かない
        raise _unsure(folder, planned.ignored.error)
    if creates_ignore:
        _untracked(git.Git(main), folder)
    else:
        _ignored(planned.ignored, folder, record)


def _commit(main: Path, planned: write.Plan) -> None:
    """記録のディレクトリを用意して（中の `.gitignore` が無ければ作る）から、計画のファイルを順に書く。どのファイルを書くよりも前に、
    記録が git に無視されることを確かめる（止めるときは何も作らず書かずに `WriteError`）。"""
    ignore = files.path(main, "project-analysis").parent / ".gitignore"
    _guard_record(main, planned, not os.path.lexists(ignore))
    places.prepare("analysis", main)
    for f in planned.files:
        _put(f)


def _write(args: argparse.Namespace) -> int:
    """書き出す。`--dry-run` でなければ、設定と記録を読む前から最後のファイルを書くまで、ブランチ戦略の書き込みと同じロックを持つ。"""
    try:
        dirs = check.repo_dirs(Path(args.root).resolve())
        lock = nullcontext() if args.dry_run else FileLock(str(bw.lock_at(dirs.main)), timeout=limits.seconds(bw.LOCK_LIMIT))
        with lock:
            planned = write.plan(_inputs(args, dirs))
            if not args.dry_run:
                _commit(dirs.main, planned)
    except Timeout:  # OSError の子なので、ロックのファイルを作れないときより先に見る
        return result.emit(result.stopped(TOOL, "check_failed", "別の実行が設定を書いています。終わってから打ち直してください"))
    except OSError as exc:  # ロックのファイルを作れない（`.ndf/var/locks/` に書けない）など
        return result.emit(result.stopped(TOOL, "check_failed", f"設定を書けない: {exc}"))
    except jsonfile.JsonFileError as exc:
        return result.emit(result.stopped(TOOL, "invalid", f"既存の設定が壊れている（作り直さない）: {exc}。直してから打ち直す"))
    except (check.CheckError, places.PlaceError, write.WriteError) as exc:
        return result.emit(result.stopped(TOOL, "check_failed", str(exc)))
    return result.emit(_report_write(planned, args.dry_run))


def _print_write(planned: write.Plan, rows: list[dict[str, Any]], dry_run: bool) -> None:
    verb = "書く（--dry-run）" if dry_run else "書いた"
    for f in planned.files:
        if f.summary:  # 解析の記録の側のファイルは差分でなく要約の 1 行だけを出す
            print(f"{verb}: {f.path}（{f.summary}）")
            continue
        print(f"{verb}: {f.path}")
        print(write.unified(f.name, f.old, f.new))
    if not planned.files:
        print("書くものが無い（設定は解析と同じ）")
    print("項目ごとの出所:")
    for row in rows:
        if row["kind"] not in ("note", "ignored"):
            print(write.row_line(row))
    for row in rows:
        if row["kind"] == "note":
            print(f"案内: {row['text']}")
        elif row["kind"] == "ignored":
            print(f"無視した回答: {row['key']}（質問でない）")
    if planned.files and not dry_run:
        print("差分を見て、要らなければコミットしない（承認は求めない）")


def _report_write(planned: write.Plan, dry_run: bool) -> dict[str, Any]:
    rows = secret.mask(planned.rows)  # 表に無い形の秘密も、出力の直前でもう一度伏せる
    _print_write(planned, rows, dry_run)
    unknown = sorted({write.p_number(r["key"], "P?") for r in rows if r["kind"] in ("unknown", "secret")})
    names = "・".join(f.name for f in planned.files)
    verb = "作成した" if any(f.old is None for f in planned.files) else "更新した"
    summary = f"{verb}（{names}。不明 {'・'.join(unknown) if unknown else '無し'}）" if planned.files else "書くものが無い"
    metrics = {"written": len(planned.files), "files": [str(f.path) for f in planned.files], "unknown_items": unknown, "dry_run": dry_run}
    return result.result(TOOL, result.OK, summary + write.summary_note(rows), items=rows, metrics=metrics)


def _schema(args: argparse.Namespace) -> int:
    text = write.dumps(contracts.load_json(check.SCHEMA))
    if not args.out:
        print(text, end="")
        return result.emit(result.result(TOOL, result.OK, "設定の JSON Schema を出した"))
    try:
        signals.replace_text(Path(args.out), text)
    except OSError as exc:
        return result.emit(result.stopped(TOOL, "unknown", f"--out を書けない: {exc}"))
    return result.emit(
        result.result(TOOL, result.OK, f"設定の JSON Schema を書いた: {args.out}", items=[{"kind": "schema", "reason": args.out}])
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description=__doc__.splitlines()[0] if __doc__ else None)
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="設定が新しいかを判定する（0 = 新しい / 3 = 無い・古い / 2 = 壊れている / 1 = 判定できない）")
    c.add_argument("--force", action="store_true", help="新しくても古いと判定する（手動の再解析）")
    c.add_argument("--root", default=".", help="リポジトリの作業場所")
    c.set_defaults(handler=_check)
    m = sub.add_parser("measure", help="リポジトリと CI を測り、測定の結果を --out へ書く")
    m.add_argument("--out", required=True, help="測定の結果の保存先（リポジトリの外の一時ディレクトリ）")
    m.add_argument("--budget", type=float, help="締め切りの秒（省けば上限の設定の project.measure）")
    m.add_argument("--root", default=".", help="リポジトリの作業場所")
    m.set_defaults(handler=_measure)
    w = sub.add_parser("write", help="測定の結果と回答から設定を書き出す")
    w.add_argument("--measure", required=True, help="ndf project measure の測定の結果")
    w.add_argument("--answers", help="質問の項目への回答（キー → {value} か {unknown}）")
    w.add_argument("--dry-run", action="store_true", help="書かずに差分だけを出す")
    w.add_argument("--root", default=".", help="リポジトリの作業場所")
    w.set_defaults(handler=_write)
    b = sub.add_parser("branch-strategy", help="ブランチ戦略の設定（branch_strategy）を作る・測る・書く・移す・消す")
    b.add_argument("verb", choices=tuple(strategy_cli.verbs()), help="init・measure・write・remove")
    b.add_argument("--kind", choices=bw.kinds(), help="代表のリポジトリの種類（init は必須。measure・write は候補の先頭にする）")
    b.add_argument("--answers", help="質問への回答（セクションの JSON Pointer → 値）")
    b.add_argument("--result", help="write の基盤にする measure の結果（省けば今のセクション、無ければ測り直す）")
    b.add_argument("--digest", help="示した差分のハッシュ。合うときだけ書く")
    b.add_argument(
        "--choice",
        metavar="質問の ID",
        help="人が差分を選んだ質問（区分 ndf-ask:setting）か、書く値を載せた設計の承認の質問の ID。AI の中から書くときに必要",
    )
    b.add_argument("--dry-run", action="store_true", help="init で書かずに差分とハッシュだけを示す")
    b.add_argument("--root", default=".", help="リポジトリの作業場所")
    b.set_defaults(handler=strategy_cli.handle)
    a = sub.add_parser("approval", help="今の設定で承認が必要か・受ける所・マージする主体と、値を替えたときの違いを返す（書かない）")
    a.add_argument("--root", default=".", help="リポジトリの作業場所")
    a.set_defaults(handler=_approval)
    h = sub.add_parser("phase", help="段階（phase）を決める材料になる事実・判定・推す値・質問の下書きを返す（--setup が無ければ書かない）")
    h.add_argument("--setup", action="store_true", help="判定が new（新しいかほとんど空）のときだけ、既定のブランチへ段階の initial を書く")
    h.add_argument("--root", default=".", help="リポジトリの作業場所")
    h.set_defaults(handler=_phase)
    g = sub.add_parser("protect", help="設定から GitHub の ruleset を作り、ずれていれば直す（--digest が無ければ差分だけ）")
    g.add_argument("--digest", help="示した差分のハッシュ。合うときだけ GitHub の設定を変える")
    g.add_argument("--root", default=".", help="リポジトリの作業場所")
    g.set_defaults(handler=protect_cli.run_protect)
    s = sub.add_parser("schema", help="設定の JSON Schema を出す")
    s.add_argument("--out", help="書く先。省けば標準出力")
    s.set_defaults(handler=_schema)
    return p


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    return args.handler(args)
