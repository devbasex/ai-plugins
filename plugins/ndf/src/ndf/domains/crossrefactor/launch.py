"""殻: 工程の担当の 1 回の起動と、結果の回収（#750）。

- 読み取りの工程（表 `loop-phases` の coding が偽）の担当は、読み取り用ディレクトリで読むだけの起動をする。ファイルを
  書けないため、結果は標準出力の最後の JSON（`{<キー>: [...]}`）で返し、起動の側がそれを回収先へ書く。claude は
  読む Tool だけを許した起動で、`--output-format json` の外側の JSON の `result` の本文から結果を探す。ほかは
  ランタイムの表の `review_args` の起動である
- コードを書く工程の担当（claude）は書き込み用の作業ディレクトリで動き、結果ファイルを作業ディレクトリの
  `.cross_refactoring/` へ書く。起動の側が終わった後に回収先へ移す。担当は作業ディレクトリの外を書かない。
  `--output-format json` は完了まで標準出力を出さないため、担当は同じ `.cross_refactoring/` の進捗ファイルへ
  作業の途中で追記し、無進捗の監視はそのファイルの増え方も測る
- 起動の直前に、担当が動くディレクトリの `.cross_refactoring/` を作り直す（`workspace.reset_results`。#4244）。作り直せ
  なければ担当を起動しない
- 担当が結果を出さずに終わったら None を返す（続け方は `phase_decide.on_no_result` が決める）
- 起動から回収までの生の出力は、一時の保存先（`Dirs.raw`）と作業ディレクトリの `.cross_refactoring/` の中だけに置き、回収の後に
  成否によらず消す（#5037）。回収先には `Sanitizer` を通した回答だけを、永続のログ（`logs/<起動>.out`）には NDF が数えた値と
  決まった値だけのイベント（JSON Lines）を書く。担当が写した秘密は形を問わず残りうるので、本文はログに残さない
- 起動の費用は回収のときに担当の標準出力の報告から読み（`cost_decide`）、イベント `cost` に残す。claude 以外のランタイムは費用を
  報告しないので不明（None）
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import agents, claude, git
from ndf.contracts import limits
from ndf.core.converge import participants
from ndf.domains.crossrefactor import cost_decide, items_decide, launch_decide, workspace


class Sanitizer(NamedTuple):
    """保存境界の外へ出す値の作り方。`answer` は回答を保存してよい形にし、`text` は文の並びを伏せる。"""

    answer: Callable[[dict[str, Any]], dict[str, Any]] = dict
    text: items_decide.Cleaner = list


Launcher = Callable[[agents.Launch], agents.AgentStatus]
# コードを書く工程の claude に許す Tool（リファクタリングは 1 つのファイルの複数箇所を書き換える）
CODE_TOOLS = "Read,Edit,MultiEdit,Write,Bash,Grep,Glob"


@dataclass(frozen=True)
class Request:
    """1 回の起動の頼み。`key` は読み取りの工程の結果 JSON の並びのキー（コードを書く工程では使わない）。"""

    phase: str
    runtime: str
    prompt: str
    stem: str
    key: str = ""
    timeout: Optional[float] = None


@dataclass(frozen=True)
class Dirs:
    """`raw` は担当の生の出力の一時の保存先（0700）。"""

    read_root: Path
    work: Path
    logs: Path
    raw: Path


def location_of(req: Request, dirs: Dirs) -> launch_decide.ResultPlace:
    return launch_decide.result_location(req.phase, req.runtime, req.stem, (dirs.read_root, dirs.work, dirs.logs))


def phase_limit(phase: str) -> float:
    """工程の監視の上限の秒（設定 `monitor.phase.<工程>`）。"""
    return limits.seconds(f"monitor.phase.{phase}")


def _limit(req: Request) -> float:
    return req.timeout if req.timeout is not None else phase_limit(req.phase)


def _read_only(req: Request, workdir: Path, paths_stem: Path) -> agents.Launch:
    reader = participants.ClaudeReader(f"{launch_decide.SKILL} の {req.phase} の担当")
    return participants.reading_launch(req.runtime, reader, workdir, req.prompt, paths_stem, _limit(req))


def _coding(req: Request, workdir: Path, paths_stem: Path, location: launch_decide.ResultPlace) -> agents.Launch:
    call = claude.ClaudeCall(system=f"{launch_decide.SKILL} の {req.phase} の担当", permission=claude.Permission.TOOLS, tools=CODE_TOOLS)
    submit, progress = Path(location.submit), Path(location.progress)
    submit.parent.mkdir(parents=True, exist_ok=True)
    prompt = (
        f"{req.prompt}\n\n作業の途中は、ファイルを編集するたび・テストを打つたびに、何をしたかを 1 行で "
        f"{progress.relative_to(workdir)} へ追記する（追記が止まると無進捗として止められる）。\n"
        f"終えたら結果の JSON を {submit.relative_to(workdir)} へ書く（作業ディレクトリの外は書かない）。"
    )
    paths = replace(agents.AgentPaths.at(paths_stem), progress=progress)
    return agents.Launch(req.runtime, (*claude.claude_args(call), prompt), workdir, paths, _limit(req))


def _answer_in(req: Request, paths: agents.AgentPaths, submit: Optional[Path]) -> Optional[dict[str, Any]]:
    """境界の中の出力から取り出した回答。`submit` はコードを書く工程の結果ファイルで、読み取りの工程は標準出力から取る。"""
    if submit is None:
        found = participants.listed_of(participants.answer_text(req.runtime, paths.out), req.key) if paths.out.is_file() else None
        return {req.key: found} if found is not None else None
    if not submit.is_file():
        return None
    try:
        data = json.loads(submit.read_text(encoding="utf-8"))
    except ValueError:  # noqa: NDF401 ファイル: 担当が書いた結果が JSON でなければ結果が無いとして扱う
        return None
    return data if isinstance(data, dict) else None


def _warning_kinds(status: agents.AgentStatus, paths: agents.AgentPaths) -> list[str]:
    """監視が見つけた警告の種類。見つけた行は含めない。"""
    kinds = {*status.warnings, *agents.early_warnings(paths)}
    if agents.sandbox_failed(paths) is not None:
        kinds.add("sandbox")
    if status.state == agents.AgentState.USAGE_LIMIT:
        kinds.add(agents.AgentState.USAGE_LIMIT.value)
    return sorted(kinds)


def _without_output(status: agents.AgentStatus, text: items_decide.Cleaner) -> agents.AgentStatus:
    """`detail` から担当の出力の行を除いた監視の結果。利用の上限は見つけた行の代わりに種類の名前だけを残す。"""
    detail = agents.AgentState.USAGE_LIMIT.value if status.state == agents.AgentState.USAGE_LIMIT else status.shown
    return status._replace(detail=str(text([detail])[0]), public=None)


def _streams(paths: agents.AgentPaths) -> list[dict[str, Any]]:
    named = {"out": paths.out, "err": paths.err, "progress": paths.progress}
    found = {name: path.read_bytes() for name, path in named.items() if path is not None and path.is_file()}
    return [{"event": "stream", "name": name, "bytes": len(data), "lines": data.count(b"\n")} for name, data in found.items()]


def _answer_size(req: Request, answer: Optional[dict[str, Any]]) -> int:
    """取り出した回答の要素の数（読み取りの工程は並びの長さ、コードを書く工程は欄の数）。"""
    if answer is None:
        return 0
    return len(answer[req.key]) if req.key in answer else len(answer)


def _log_events(
    req: Request, paths: agents.AgentPaths, status: agents.AgentStatus, answer: Optional[dict[str, Any]]
) -> list[dict[str, Any]]:
    """永続のログに残すイベント。どの値も NDF が数えた値か、決まった値の集合から選んだ値だけにする。"""
    out: list[dict[str, Any]] = [{"event": "answer", "found": answer is not None, "count": _answer_size(req, answer)}]
    spent = cost_decide.reported(agents.whole_output(paths.out)) if req.runtime == participants.FIXER else None
    if spent is not None:
        out.append({"event": "cost", "usd": spent})
    out.append({"event": "exit", "state": str(status.state), "code": status.exit_code})
    out += [{"event": "warning", "kind": kind} for kind in _warning_kinds(status, paths)]
    return out + _streams(paths)


def _log_stem(req: Request, parent: Path) -> Path:
    return parent / f"{req.runtime}-{req.phase}-{req.stem}"


def cost(req: Request, dirs: Dirs) -> Optional[float]:
    """終わった起動の費用（USD）。永続のログのイベント `cost` を読む。ログが無い・報告が無いときは None（不明）。"""
    log = agents.AgentPaths.at(_log_stem(req, dirs.logs)).out
    for line in agents.whole_output(log).splitlines():
        event = json.loads(line)
        if event["event"] == "cost":
            return float(event["usd"])
    return None


def run(
    req: Request, dirs: Dirs, launcher: Launcher = agents.run_agent, sanitize: Optional[Sanitizer] = None
) -> tuple[Optional[dict[str, Any]], agents.AgentStatus]:
    """担当を起動して結果を回収する。返すのは (`sanitize` を通した結果。出さなければ None, 出力の行を含まない監視の結果)。"""
    where = location_of(req, dirs)
    workdir, submit = Path(where.workdir), Path(where.submit)
    keep = sanitize if sanitize is not None else Sanitizer()
    coding = req.phase not in launch_decide.read_only_phases()
    workspace.reset_results(git.Git(workdir), coding=coding)
    workspace.private_dir(dirs.raw)
    raw = _log_stem(req, dirs.raw)
    spec = _coding(req, workdir, raw, where) if coding else _read_only(req, workdir, raw)
    try:
        # 監視の早期の警告は種類だけを知らせる（行には担当の標準エラーの本文が入る）
        status = launcher(replace(spec, private=True))
        answer = _answer_in(req, spec.paths, submit if coding else None)
        dirs.logs.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(e, ensure_ascii=False) + "\n" for e in _log_events(req, spec.paths, status, answer)]
        agents.AgentPaths.at(_log_stem(req, dirs.logs)).out.write_text("".join(lines), encoding="utf-8")
        got = keep.answer(answer) if answer is not None else None
        if got is not None:
            Path(where.collect).write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
        return got, _without_output(status, keep.text)
    finally:
        workspace.clear_raw(dirs.raw, (workdir,))
