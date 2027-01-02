"""先に作ると判定した Issue（`design_first`）の、設計書と画面モックだけを作る回（#7278）。本文と記録を読んで返すだけの純粋な関数。

先に作る Issue は、2 つの PR で進む。

1. 設計だけの回: 受け入れ条件を見直して承認の材料（`HEADING`）を残し、設計書か画面モックだけを作り、AI がレビューしてからマージする。
   残りに設計の承認の行（`design_gate`）を書いて終わり、`ndf supervisor` が材料と一緒に質問を 1 件だけ出す
2. 承認の後の続きの回: 「決めること」を決まったとおりに受け入れ条件へ直してから、実装する

どちらの回かは、本文の設計の承認の行と、マージ済みの PR の残りで決める（`design_stage`）。「変更要求」の回答の後は、設計だけの回をもう一度行う。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from enum import Enum
from pathlib import PurePosixPath
from typing import Any, Optional

from ndf.core import issue_paths
from ndf.domains.run import approved_design, criteria_marks, design_first, design_gate, design_move, requirement_gate

# 設計の承認の材料を書く章
HEADING = design_gate.MATERIAL_HEADING
# 記録の項目: この回で作るのが設計だけか
DRAWING = "drawing_design"
# 記録の項目: 「変更要求」に沿って設計を直している回の、直す設計の PR。見直しの工程の無いモード（`light`・`hotfix`）では、始めから直す回だけが持つ
REDESIGNING = "redesigning"
# 記録の項目: 作る前の要求の承認を求めないと決めたか
UNASKED = "requirement_unasked"
# 設計の PR に入れてよいファイル: 設計の文書を置くディレクトリの下か、文書と画像
_FOLDERS = re.compile(r"(?:docs|issues)/")
_IMAGES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"})
_TEXTS = frozenset({".md", ".mdx", ".rst", ".adoc"})
# 設計と一緒に足すデータ（用語集など）: `docs/` の下の JSON と表で、名前から道具の設定と分かるものを除く。YAML は設定に多いので数えない
_DATA = re.compile(r"docs/(?:[^./][^/]*/)*[^./][^/]*\.(?:json|csv|tsv)", re.IGNORECASE)
_TOOL_CONFIG = re.compile(
    r"(?:.*[._-])?(?:package(?:-lock)?|composer|tsconfig|jsconfig|config|settings|deno|vercel|firebase)(?:\..+)?\.json", re.IGNORECASE
)


class Stage(Enum):
    """先に作る Issue が、今どこにいるか。"""

    DRAW = "設計書か画面モックを作る"
    WAIT = "設計の承認を待つ"
    BUILD = "承認した設計で実装する"


def design_stage(body: str, left: Sequence[str], continuing: bool) -> Stage:
    """先に作る Issue の本文 `body` と、マージ済みの PR の残り `left` から決める段階。`continuing` はマージ済みの PR の続きの回か。"""
    if criteria_marks.redesign_of(body) is not None:
        return Stage.DRAW
    if design_move.is_waiting(body, left):  # 設計の PR をまだ出していなければ、行に PR のリンクが無い
        return Stage.DRAW if criteria_marks.waiting_design(body, left) is None else Stage.WAIT
    return Stage.BUILD if _design_done(body, continuing) else Stage.DRAW


def _design_done(body: str, continuing: bool) -> bool:
    """待つ設計の承認の無い本文 `body` で、設計の承認が済んでいるか。

    要求の承認に置き換えた設計は、その要求の承認が済むまで承認していない。取り下げた設計の承認も、承認と数えない。
    設計の承認の行が 1 つも無い続きの回は、設計を先に作らずに実装を始めているので、済んだとする。"""
    if approved_design.approved_of(body) is not None or design_move.design_approved(body):
        return True
    return requirement_gate.is_approved(body) if criteria_marks.has_design(body) else continuing


def is_drawing(data: Mapping[str, Any]) -> bool:
    """記録 `data` の回が、設計だけを作るか直す回か。"""
    return bool(data.get(DRAWING) or data.get(REDESIGNING))


def outside_design(files: Sequence[str]) -> list[str]:
    """設計だけの回で変えたファイル `files` のうち、設計の文書でも画面モックでもないもの。"""
    return [f for f in files if not _FOLDERS.match(f) and _suffix(f) not in _IMAGES | _TEXTS]


def concerns_design(log: str, changed: Sequence[str], tracked: Sequence[str]) -> bool:
    """落ちた検査の記録 `log` に、この回で変えたファイル `changed` か、`tracked` のうち設計の文書のディレクトリの下のファイルの名前が出るか（#7667）。

    変えていない文書も見るのは、作り直していない一覧のように、変えた文書のほかの名前で落ちる検査があるためである。"""
    return any(f in log for f in [*changed, *filter(_FOLDERS.match, tracked)])


def is_mock(path: str) -> bool:
    """画面モックのファイル（静的な HTML と、それを撮った画像）か。"""
    return _suffix(path) in _IMAGES | {".html"}


def _suffix(path: str) -> str:
    return PurePosixPath(path).suffix.lower()


def _is_data(path: str) -> bool:
    """`docs/` の下の用語集などのデータか。道具の設定（`package.json` など）は数えない。"""
    return bool(_DATA.fullmatch(path)) and not _TOOL_CONFIG.fullmatch(PurePosixPath(path).name)


def only_design(files: Optional[Sequence[str]], drawn: bool = False) -> bool:
    """PR の変えたファイル `files` が、設計書と画面モック（と、同じ Issue のディレクトリの文書）だけか。読めなければ（None）偽（#7803）。

    `docs/` の下と README・Skill の文書は、設計のほかの文書と見分けられないので数えない（`outside_design` より狭い）。
    設計だけの回が作った PR（`drawn`。`drawn_pulls`）は、設計書の保存先によらず、変えたのが文書と画面モックと、
    `docs/` の下の用語集などのデータだけなら真（#7867・#8110）。"""
    if not files or not all(is_mock(f) or _suffix(f) in _TEXTS or (drawn and _is_data(f)) for f in files):
        return False
    if drawn:
        return not outside_design(files)
    return all(map(issue_paths.in_issue_folder, files)) and any(is_mock(f) or issue_paths.design_issues(f) for f in files)


def drawn_pulls(turns: Iterable[Mapping[str, Any]]) -> set[int]:
    """回ごとの記録 `turns`（Issue ごとに回の順）から読む、設計だけの回が作った PR の番号（#7867）。同じ PR を後の回が実装に使えば除く。"""
    drawn = {r["pr"]: r.get(DRAWING) for r in turns if r.get("pr") is not None}
    return {pr for pr, only in drawn.items() if only}


def drawing_note(data: Mapping[str, Any], body: str) -> str:
    """設計だけの回の AI の指示で本文の後ろに足す、作るものと作らないもの。ほかの回と、設計を直す回（`leftover.redesign_text`）では空。"""
    if not data.get(DRAWING) or criteria_marks.redesign_of(body) is not None:
        return ""
    makes = "・".join(data[design_first.KEY]["makes"] or design_first.MAKES.values())
    return (
        f"\n\n## 先に作る設計（ndf run）\n\nこの Issue は、実装の前に {makes} を作り、人の承認を取る。この PR では {makes} だけを作り、コード・テスト・設定は変えない。\n\n"
        "- 保存先はリポジトリの決まりに従う。決まりが無ければ、設計書は `issues/<Issue の番号>/design.md`、画面モックは `issues/<Issue の番号>/mock/` の静的な HTML と、それを撮った PNG にする\n"
        f"- 本文の `{HEADING}` の「決めること」は、推す案で書く。新しく人が決めることが出たら、`decide: <決めること> → 推す案: <案>（理由: <理由>）` の形で unmet に書く。設計の承認の質問に一緒に載る\n"
        f"{design_gate.ANSWERS}"
        "- summary には、設計で決めたことと理由・捨てた案・危険を、承認する人が 1 画面で読める量で書く"
    )
