"""実装のプランの、push の前の静的解析のステップの組と、組むか・どこから流し直すかの判定（#5007）。

`ndf.core.route` が読み込んで公開する（呼び手は `route.LINT_STEPS`・`route.declares_lint` などで使う）。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import identity
from ndf.adapters import git_layout
from ndf.testing import declared, scoped

# 静的解析の修正（`lint-fix`）のコミットを手元のテストで確かめ直すステップ（PR 5191 の指摘 r1-5）と、レビューの後・CI の修正の後に
# そのテストが落ちたときに数えて直し、同じテストへ戻るステップ（元の push へ戻るため。PR 5191 の指摘 r2-1。最初の push の前は
# 共有の `test-repeat` → `fix` → `test` が最初の push へ戻る）。手元のテストのステップと静的解析のステップの両方に入れ、どちらを外す設定でも外す
LINT_TEST_STEPS = (
    *(f"lint-test{suffix}" for suffix in ("", "-reviewed", "-fixed")),
    *(f"lint-test-{base}{suffix}" for suffix in ("-reviewed", "-fixed") for base in ("repeat", "fix")),
)
# push の前に静的解析を打つステップと、落ちたときに数えて直すステップの組。設定に静的解析の suite が無いリポジトリのプランからは外す（#5007）
LINT_STEPS = (
    *(f"{base}{suffix}" for suffix in ("", "-reviewed", "-fixed") for base in ("lint", "lint-repeat", "lint-fix")),
    *LINT_TEST_STEPS,
)
# 単位の再開で流し直す始まりの候補（この順。組んだプランにある最初のステップを選ぶ。#5007 の決定 5）
RESTART_STEPS = ("test", *LINT_STEPS[:1], "push")


def restart_step(plan: Mapping[str, Any], start: str) -> str:
    """単位を流し直す始まり `start` を、組んだプランにあるステップへ合わせる（#5007 の決定 5）。`RESTART_STEPS` の `start` 以降でプランにある最初のステップを返す。"""
    ids = {str(s["id"]) for s in plan["steps"]}
    if start in ids or start not in RESTART_STEPS:
        return start
    return next((x for x in RESTART_STEPS[RESTART_STEPS.index(start) :] if x in ids), start)


def has_lint_steps(plan: Mapping[str, Any]) -> bool:
    """テンプレートのプラン（`use` を開く前）が静的解析のステップを持つか。持たないプランは設定を読まずに組む（PR 5191 の指摘 r2-7）。"""
    return any((s["id"] if "id" in s else s["use"]) in LINT_STEPS for s in plan["steps"])


def plan_switches(
    plan: Mapping[str, Any],
    settings: Any,
    location: Path,
    *,
    root: Optional[Mapping[str, Any]] = None,
    known: Optional[tuple[Path, Any]] = None,
) -> tuple[bool, bool]:
    """プランに（手元のテストのステップ, 静的解析のステップ）を含めるか。

    単発のプラン（`ndf route render・run`）と工程のプラン（`ndf.progress.invoke.prepare_plan`）が同じ判定で組むため、
    ここで 1 回に求める。手元のテストは、読んだ設定 `settings` がテストを CI に寄せる（`test.ci.only` が真。#3473・PR 3590 の指摘）
    なら外す。静的解析は、テンプレートのプラン `plan` が静的解析のステップを持ち、ステップを打つ場所 `location` で
    `ndf route lint` が静的解析の suite を見つけるときだけ含める（`declares_lint`。`root`・`known` はそのまま渡す）。
    """
    test = settings.get("test") if isinstance(settings, dict) else None
    local = not scoped.ci_only(test if isinstance(test, dict) else {})
    return local, has_lint_steps(plan) and declares_lint(location, root=root, known=known)


def plan_workdir(values: Mapping[str, Any]) -> Path:
    """プランのステップを打つ場所（`ndf.core.plan.assemble_decide.workdir_for` と同じ順: 作業場所 → `repo` → 打った場所）。"""
    for name in ("worktree", "repo"):
        held = values[name] if name in values else None
        if isinstance(held, str) and held and Path(held).is_dir():
            return Path(held)
    return Path.cwd()


def locate_settings(cwd: Path) -> tuple[Optional[Path], bool]:
    """`ndf route lint` が読む設定（`.ndf/project.json`）のパスと、それが `cwd` を含むリポジトリの根にあるか。無ければ `(None, False)`。

    `cwd` から根へ向かって探すが、`cwd` を含むリポジトリの外は探さない。`.git` を持つ所（リポジトリか linked worktree の根）で
    止め、linked worktree ならメインディレクトリ（`git_layout.main_of`）の設定だけを見る。共通管理領域を別の場所に置いた
    リポジトリでは、共通管理領域の `core.worktree` が同じ管理領域のメインディレクトリを指すときだけ使う（git の起動 1 回。PR 5191 の
    指摘 r3-7）。別のプロジェクトの
    配下に置いた独立したリポジトリが、外側のプロジェクトの設定を引き継がないため（PR 5191 の指摘 r2-3）。リポジトリの外では
    `declared.find_setting` と同じく根まで探す。
    """
    settings_dir = identity.FIXED_WORDS["ndf_settings_dir"]
    for base in (cwd.resolve(), *cwd.resolve().parents):
        candidate = base / settings_dir / declared.PROJECT_FILE
        dot_git = base / ".git"
        if candidate.is_file():
            return candidate, dot_git.exists()
        if dot_git.exists():
            main = git_layout.main_of(base, git_layout.configured_main)
            found = main / settings_dir / declared.PROJECT_FILE if main is not None and main != base else None
            return (found, False) if found is not None and found.is_file() else (None, False)
    return None, False


def read_lint_settings(cwd: Path) -> Optional[tuple[Path, object]]:
    """`locate_settings` が見つけた設定の（パス, JSON の値）。無ければ None、読めなければ `declared.NdfSettingsError`。"""
    path = locate_settings(cwd)[0]
    if path is None:
        return None
    return path, _load_settings(path)


def _load_settings(path: Path) -> Any:
    """`path` の設定を JSON として読んだ値。読めなければ `declared.NdfSettingsError`。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise declared.NdfSettingsError(path, exc) from exc


def declares_lint(location: Path, *, root: Optional[Mapping[str, Any]] = None, known: Optional[tuple[Path, Any]] = None) -> bool:
    """`location` で打つ `ndf route lint` が静的解析の suite を見つけるか。

    `ndf route lint` と同じく、`location` を含むリポジトリの中で根へ向かって最初に見つかる `.ndf/project.json` を読む
    （`locate_settings`。PR 5191 の指摘 r2-3）。単発のプラン（`ndf route render・run`）と工程のプラン
    （`ndf.progress.invoke.prepare_plan`）の両方が、静的解析のステップを組むかをステップを打つ場所を渡してこれで決める
    （PR 5191 の指摘 r1-2）。

    呼び手がすでに読んだ設定は読み直さない（PR 5191 の指摘 r2-7）。`root` は `location` を含むリポジトリの根の設定
    （工程の `_project` が読んだもの）で、見つけた設定がその根にあれば使う。`known` は読んだ設定の（パス, 値）で、
    見つけた設定が同じパスなら使う。
    """
    path, at_root = locate_settings(location)
    if path is None:
        return False
    if root is not None and at_root:
        data: Any = root
    elif known is not None and known[0].resolve() == path.resolve():  # どちらもリンクを解いて比べる（PR 5191 の指摘 r3-8）
        data = known[1]
    else:
        try:
            data = _load_settings(path)
        except declared.NdfSettingsError:  # noqa: NDF401 ファイル: 読めない設定は ndf route lint が止めるので、ステップを残して検査を飛ばさない
            return True
    test = data.get("test") if isinstance(data, dict) else None
    return bool(scoped.lint_suites(test if isinstance(test, dict) else {}))
