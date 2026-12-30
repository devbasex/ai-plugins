"""実装に合わせて整えた設計書の章と画面モックを、本番へ入れる前の承認の材料に Issue ごとに並べる（#7279）。

フィーチャートグル `features.design_first` が On のとき、`STEP` を持つ工程だけが行う（`light`・`hotfix` の工程は持たない）。

- 文書の工程が、AI に設計書の章と画面モックを整えさせ、回答の `design_docs` を記録の `KEY` に残す（`docs`）
- 文書の検査の工程が、設計の承認を取っていない Issue は整っているかを確かめ（`gaps`・`lost_files`。消した画面モックは `follow_mocks`）、取った Issue は承認した設計から変わった所を残す（`changed_from_approved`）
- 承認の材料は記録から組む（`design_rows`）。リリースのときは作業場所がもう無いため、差分は PR を出す前に取っておく
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git, GitError
from ndf.adapters.git_merge import merged_tree
from ndf.adapters.git_parse import FULL_SHA
from ndf.adapters.secret_lines import redact
from ndf.domains.run import approved_design, design_ahead, design_judge, flow
from ndf.domains.run.approved_design import ApprovedDesign

# 工程の定義の項目: 文書の工程では AI の指示に足すファイル、文書の検査の工程では真
STEP = "design_docs"
# 記録の項目: `title`（Issue の題）・`told`（AI の回答の `design_docs`）・`approved`（承認した設計の PR とコミット）・
# `changes`（そこから変わった所）・`failed`（変わった所を取れなかった理由）
KEY = "design_docs"
# 差分を人に見せる行数の上限
SHOWN_LINES = 80
# 停止理由に出す、足りないパスの数の上限
SHOWN_PATHS = 3
_FILE_HEAD = re.compile(r"^diff --git .*\n", re.MULTILINE)

Item = dict[str, Any]


def tidies(job: flow.Job, step: Mapping[str, Any]) -> bool:
    """工程 `step` が、設計書の章と画面モックを整える（確かめる）か。設計だけの回（`design_ahead`）は、合わせる実装がまだ無いので行わない。"""
    return bool(step.get(STEP)) and not job.data.get(design_ahead.DRAWING) and job.feature(design_judge.FEATURE)


def approved_in_issue(job: flow.Job) -> Optional[ApprovedDesign]:
    """Issue の本文に残した、承認した設計。設計の承認を取っていなければ None。"""
    return approved_design.approved_of(job.outside.issue(job.number)["body"])


def tidying_prompt(job: flow.Job, step: Mapping[str, Any]) -> str:
    """文書の AI の指示に足す、設計書の章と画面モックを整える章。"""
    design = approved_in_issue(job)
    files = "- 無い" if design is None else "\n".join(f"- {path}" for path in design.files)
    return job.prompt({"prompt": step[STEP]}, approved=files, number=job.number)


def note_answer(job: flow.Job, told: Optional[Mapping[str, Any]]) -> None:
    """文書の AI の回答を記録に残す。"""
    job.save(**{KEY: {"title": job.outside.issue(job.number)["title"], "told": told}})


def kept_files(job: flow.Job, told: Optional[Mapping[str, Any]]) -> set[str]:
    """下書きを消すときに残すファイル: 承認の材料が指す画面モックと、承認した設計。"""
    design = approved_in_issue(job)
    mocks = [] if told is None else [m["path"] for m in told["mocks"]]
    return {*mocks, *(() if design is None else design.files)}


def follow_mocks(job: flow.Job, told: Mapping[str, Any], changed: Collection[str]) -> Mapping[str, Any]:
    """回答 `told` の画面モックのうち、コミットした後に消したものを、同じ中身でこの変更 `changed` に入っている別のファイルへ
    付け替え、記録に残す。承認の材料のリンクも、付け替えた先を指す。同じ中身のファイルが無ければ変えない（#7684）。"""
    gone = [m["path"] for m in told["mocks"] if not (job.tree / m["path"]).is_file()]
    if not gone:
        return told
    git = Git(job.tree)
    here = [path for path in changed if (job.tree / path).is_file()]
    by_blob = {(blob, Path(path).suffix): path for blob, path in zip(git.hash_files(*here), here, strict=True)}
    since = job.changed_since()
    wanted = {path: (_last_blob(git, since, path), Path(path).suffix) for path in gone}
    moved = {path: by_blob[key] for path, key in wanted.items() if key in by_blob}
    if not moved:
        return told
    followed = {**told, "mocks": [{**m, "path": moved[m["path"]]} if m["path"] in moved else m for m in told["mocks"]]}
    job.save(**{KEY: {**job.data[KEY], "told": followed}})
    return followed


def _last_blob(git: Git, since: str, path: str) -> Optional[str]:
    """`since` より後のコミットが最後に書いた `path` の blob の id。書いたコミットが無ければ None。"""
    wrote = ("-1", "--no-merges", "--full-history", "--diff-filter=AM", "--raw", "--no-abbrev", "--pretty=tformat:")
    row = git.log_of(f"{since}..HEAD", *wrote, paths=(f":(literal){path}",)).split()
    return row[3] if row else None  # `:<前のモード> <モード> <前の blob> <blob> <状態> <パス>`


def lost_files(tree: Path, told: Optional[Mapping[str, Any]], changed: Collection[str]) -> list[str]:
    """回答 `told` が挙げた設計書と画面モックのうち、この Issue の変更 `changed` に入っていないか、作業場所に無いパス。"""
    paths = [] if told is None else [row["path"] for row in (*told["chapters"], *told["mocks"])]
    return [path for path in dict.fromkeys(paths) if path not in changed or not (tree / path).is_file()]


def shown_paths(lost: Sequence[str]) -> str:
    """停止理由に添える、足りないパス。`SHOWN_PATHS` を超えた分は件数だけを書く。無ければ空。"""
    if not lost:
        return ""
    more = f"、ほか {len(lost) - SHOWN_PATHS} 件" if len(lost) > SHOWN_PATHS else ""
    return f"（足りないパス: {'・'.join(f'`{path}`' for path in lost[:SHOWN_PATHS])}{more}）"


def gaps(told: Optional[Mapping[str, Any]], lost: Sequence[str]) -> list[str]:
    """設計書と画面モックの、整っていない所。`lost` は足りないパス（`lost_files`）。"""
    if told is None:
        return ["設計書の章と画面モックを整えた結果（回答の `design_docs`）が無い"]
    out = []
    if not told["chapters"] and not told["no_chapters"]:
        out.append("直した設計書の章も、直さなかった理由も無い")
    if told["screen_changed"] and not told["mocks"]:
        out.append("画面が変わるのに、画面モック（作った画面のスクリーンショットでもよい）が無い")
    return out + [f"`{path}` は、この Issue の変更に入っていない（書いていないか、消したか、Git の管理から外れている）" for path in lost]


def note_changes(job: flow.Job, design: ApprovedDesign) -> None:
    """承認した設計 `design` から変わった所を記録に残す。取れなくても止めず、取れなかった理由を残す。"""
    past = job.data[KEY] if KEY in job.data else {"title": job.outside.issue(job.number)["title"], "told": None}
    kept = {k: past[k] for k in ("title", "told")} | {"approved": {"pull": design.pull, "commit": design.commit}}
    try:
        found: Item = {"changes": changed_from_approved(job, design)}
    except GitError as exc:
        found = {"failed": f"承認した設計との差分を取れない: {exc}"}
    job.save(**{KEY: {**kept, **found}})


def changed_from_approved(job: flow.Job, design: ApprovedDesign) -> list[Item]:
    """承認した設計のファイルのうち、今の作業場所で中身が違うもの。承認の後にほかの Issue がマージ先で変えた所は数えない。"""
    git = Git(job.tree)
    if not FULL_SHA.match(design.commit):
        raise GitError(f"承認したコミットが完全な SHA でない: {design.commit}")
    if git.commit_or_none(design.commit) is None:
        git.fetch_commits(job.data["remote"], [design.commit])
    git.run("add", "-A")
    now = git.run("write-tree").strip()
    merged, conflicted = merged_tree(git, design.commit, job.changed_since())
    before = design.commit if conflicted else merged  # 衝突した所のマーカーを、変わった所に見せない
    between = ("--no-renames", before, now, "--", *(f":(literal){path}" for path in design.files))
    names = [n for n in git.run("diff", "--name-only", "-z", *between).split("\0") if n]
    diffs = _FILE_HEAD.split(git.run("diff", "--no-color", "--no-ext-diff", *between))[1:]
    return [{"path": n, "removed": not (job.tree / n).is_file(), "diff": _shown_diff(d)} for n, d in zip(names, diffs, strict=True)]


def _shown_diff(diff: str) -> str:
    """1 つのファイルの差分のうち、人に見せる行。秘密の形に当たる値は伏せる。"""
    return shown_lines(redact("\n".join(line for line in diff.splitlines() if not line.startswith("index "))).splitlines())


def shown_lines(lines: Sequence[str]) -> str:
    """人に見せる差分。`SHOWN_LINES` を超えた分は行数だけを書く。"""
    cut = f"\n…（ほか {len(lines) - SHOWN_LINES} 行）" if len(lines) > SHOWN_LINES else ""
    return "\n".join(lines[:SHOWN_LINES]) + cut
