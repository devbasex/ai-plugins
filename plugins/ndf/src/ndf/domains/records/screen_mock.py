"""画面モックのコマンド（`ndf records design mock`。#5459 の詳細設計の「画面モックのコマンド」）。

設定とレビューした HEAD の設計書・ユニットのファイル・`mock/` を読み、設計 PR の本文の `## 画面モック` のセクションを
書き換えて、結果を返す。判定は `screen_mock_rules` が持ち、ここは git と GitHub の読み書きだけを持つ。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Callable, Optional

from ndf import cli
from ndf.adapters import publish
from ndf.adapters.git import END_OF_OPTIONS, FULL_TREE, REGULAR_MODES, Git, GitError
from ndf.adapters.github import GitHub
from ndf.adapters.github_pulls import Pull
from ndf.contracts import result
from ndf.core.plan import issue_paths, runner, units_files
from ndf.progress import model, stages
from ndf.domains.records import files, mvv_gate
from ndf.domains.records import screen_mock_rules as rules

TOOL = cli.tool_of(f"{__package__}.cli")
# 結果の `outputs` のキー（`workflow/context.schema.json` の `$defs/screen_mock`）
OUTPUT_KEY = model.SCREEN_MOCK_KEY
# 画面モックを確かめるステップが属する工程（工程の入力の規約の引き先）
STAGE = mvv_gate.GATE_STAGES[mvv_gate.DESIGN][1]


def _stop_run(kind: str, detail: str) -> dict[str, Any]:
    return result.stopped(TOOL, kind, detail)


def _mock_paths(git: Git, head: str, folder: str) -> tuple[str, ...]:
    """コミット `head` の `<folder>/mock/` の通常ファイル（リンクを除く）のパスを、パスの順に返す。無ければ空。"""
    raw = git.run_bytes("ls-tree", "-r", "-z", FULL_TREE, END_OF_OPTIONS, head, "--", f"{folder}/mock/")
    found: list[str] = []
    for record in raw.decode("utf-8", "replace").split("\0"):
        if record:
            meta, _, path = record.partition("\t")
            if meta.split(" ", 1)[0] in REGULAR_MODES:
                found.append(path)
    return tuple(sorted(found))


def _read_commit(root: Path, head: str, issues: Sequence[int]) -> tuple[Optional[tuple[str, ...]], list[rules.Folder]]:
    """コミット `head` の設定と、名前の番号のどれかが `issues` に当たる Issue のディレクトリの中身を読む。

    設定・ユニットのファイルを読めなければ `rules.MockError`、コミットを読めなければ `GitError`。
    """
    tree = units_files.Tree(root, head)
    try:
        patterns = rules.settings_of(tree.read(files.relpath(rules.SETTINGS_ID)))
        listing = tree.names()
    except units_files.UnitsFileError as exc:
        raise rules.MockError(str(exc)) from exc
    wanted = set(issues)
    folders = sorted({path.rsplit("/", 1)[0] for path in listing if wanted & _dir_numbers(path)})
    designs = [p for p in listing if wanted & issue_paths.design_issues(p) and not p.endswith(issue_paths.DETAIL_FILE)]
    units = [p for p in listing if wanted & issue_paths.units_issues(p)]
    texts = tree.read_all([*designs, *units])
    git = Git(root)
    out: list[rules.Folder] = []
    for folder in folders:
        try:
            held = tuple(_checked_unit(p, texts[p]) for p in units if p.startswith(f"{folder}/"))
        except units_files.UnitsFileError as exc:
            raise rules.MockError(str(exc)) from exc
        mine = {p: str(texts[p]) for p in designs if p.startswith(f"{folder}/")}
        out.append(rules.Folder(folder, mine, held, _mock_paths(git, head, folder)))
    return patterns, out


def _dir_numbers(path: str) -> frozenset[int]:
    """`issues/<番号の並び>/<名前>` の番号の並び。Issue のディレクトリの直下の項目でなければ空。"""
    parts = path.split("/")
    hit = issue_paths.ISSUE_DIR.fullmatch(parts[-2]) if len(parts) == 3 else None
    return frozenset(int(n) for n in hit.group(1).split("-")) if hit else frozenset()


def _checked_unit(path: str, text: Optional[str]) -> str:
    """ユニットのファイルの本文を、スキーマとパスの検査を通してから返す。"""
    units_files.parse_text(path, text)
    return str(text)


def _post_block(hub: GitHub, pull: Pull, folders: Sequence[rules.Folder], patterns: Optional[tuple[str, ...]], head: str) -> dict[str, Any]:
    """判定し、本文が変わるときだけ書き換え、`ok` か `check_failed` の結果を返す。不足の結果は本文を書いた後に返す。"""
    verdict = rules.judge(folders, patterns, rules.outside_of(pull.body))
    block = rules.block_of(verdict, head)
    warnings: list[str] = []
    if block:
        # 秘密の検査は組んだ block だけにかける（本文の全体にかけると、人が書いたほかのセクションの文まで伏せ字に変わる）
        (block,), dropped = publish.Publisher(hub).guarded(block)
        if dropped:
            warnings.append(
                "画面モックのセクションの一部を伏せた: " + "・".join(f"{kind} {count} 件" for kind, count in sorted(dropped.items()))
            )
    body = rules.body_with(pull.body, block)
    if body != pull.body:
        hub.rest("PATCH", f"/repos/{hub.repo}/issues/{int(pull.number)}", {"body": body})
    shown = {OUTPUT_KEY: rules.mock_outputs(verdict, patterns is not None, hub.repo, head)}
    if verdict.items:
        return result.stopped(
            TOOL,
            "check_failed",
            f"画面モックが足りない（{len(verdict.items)} 件）: " + " / ".join(f"{i['rule']} {i['name']}" for i in verdict.items),
            items=list(verdict.items),
            outputs=shown,
        )
    warnings += [f"{w['rule']}: {w['name']}（検査が無効なので止めない）" for w in verdict.warnings]
    shows = f"画面モックの画像 {len(verdict.images)} 件を本文に載せた" if verdict.images else "載せる画面モックは無い"
    return result.result(TOOL, result.OK, shows, warnings=warnings, outputs=shown)


def by_review(inputs: Mapping[str, Any], hub_of: Callable[[str], GitHub]) -> dict[str, Any]:
    """工程の入力の `worktree`・`issues`・`reviewed` から、レビューした HEAD を読んで確かめ、結果 JSON を返す。

    検査が無効で、どのディレクトリにもセクションも `mock/` のファイルも無ければ、GitHub へつながずに `ok` を返す（I3）。
    PR の head がレビューした HEAD と違えば、本文を書かずに `approval_stale`。
    """
    reviewed = inputs.get(stages.REVIEWED_KEY)
    if not isinstance(reviewed, Mapping):
        return _stop_run("precondition", "入力にレビューした対象（reviewed）が無い")
    head, number = str(reviewed["head"]), int(reviewed["pr"])
    root = Path(str(inputs["worktree"]))
    try:
        patterns, folders = _read_commit(root, head, [int(n) for n in inputs["issues"]])
    except rules.MockError as exc:
        return _stop_run("precondition", str(exc))
    except GitError as exc:
        return _stop_run("precondition", f"レビューした HEAD（{head}）を読めない: {exc}")
    repo = str(reviewed["repo"])
    if patterns is None and not any(f.mock or any(rules.mock_section(t, f.path) is not None for t in f.designs.values()) for f in folders):
        return result.result(
            TOOL,
            result.OK,
            "画面モックの検査は無効で、載せるものも無い",
            outputs={OUTPUT_KEY: rules.mock_outputs(rules.Verdict((), (), (), ()), False, repo, head)},
        )
    hub = hub_of(repo)
    pull = hub.pull(number)
    if pull.head_sha != head:
        return _stop_run(runner.APPROVAL_STALE, f"PR がレビューの後に変わった（レビュー {head}、今 {pull.head_sha}）")
    return _post_block(hub, pull, folders, patterns, head)


def by_pr(root: Path, pr: int, issues: Sequence[int], hub: GitHub) -> dict[str, Any]:
    """PR の今の head を読んで確かめ、結果 JSON を返す。head のコミットを手元で読めなければ、本文を書かずに止まる。"""
    pull = hub.pull(pr)
    head = pull.head_sha
    try:
        patterns, folders = _read_commit(root, head, issues)
    except rules.MockError as exc:
        return _stop_run("precondition", str(exc))
    except GitError as exc:
        return _stop_run("precondition", f"PR の head（{head}）を読めない。`git fetch` で head を取ってから実行し直す: {exc}")
    return _post_block(hub, pull, folders, patterns, head)
