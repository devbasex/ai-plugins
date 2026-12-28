"""キッズモードの工程 `game`: 段（設定 `kids.stage`）ごとの基盤と例題の順を、作る AI の決まりと検査にする（#7511）。

設計は docs/ndf/detail/beginner-mode.md の「基盤と例題の順」。段・例題・ライブラリの中身は `contracts/kids/game.json` が持つ。
できた例題は作品のリポジトリのファイル（`done_file`）に追記だけで残し、マージと一緒に進む。段が無ければ何もしない。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.git import Git
from ndf.domains.ask import kids
from ndf.domains.run import step_settings
from ndf.domains.run.flow import Job
from ndf.domains.run.outside import Failed

# 外から読み込む書き方を探すファイル
CODE = (".html", ".htm", ".js", ".mjs", ".css")
_OUT = r"""["'`]\s*(?:https?:)?//"""
# 外の URL を読み込む書き方。出典を書いたコメントや、開くだけのリンク（`<a href>`）は当てない
LOADS_OUTSIDE = re.compile(
    rf"""\bsrc\s*=\s*(?:{_OUT}|https?://)"""
    rf"""|<link\b[^>]*\bhref\s*=\s*(?:{_OUT}|https?://)"""
    rf"""|\b(?:from|import)\s*\(?\s*{_OUT}"""
    rf"""|"imports"\s*:\s*\{{[^}}]*:\s*{_OUT}"""
    rf"""|\b(?:fetch|importScripts|load\w*(?:\.\w+)?)\s*\([^)]*?{_OUT}"""
    r"""|\burl\(\s*["']?(?:https?:)?//""",
    re.IGNORECASE,
)


def stage(job: Job) -> Optional[str]:
    """キッズモードの段。無ければ None。受けられない値なら、大人向けの工程で進めずに止まる。"""
    opened = step_settings.opened(job.main)
    wrong = kids.stage_refusal(opened)
    if wrong is not None:
        raise Failed(f"キッズモードの設定が正しくない。{wrong}")
    return opened.resolve(kids.STAGE).value


def game_table() -> dict[str, Any]:
    return contracts.load_json("kids/game.json")


def build_rules(job: Job, rules: Optional[str]) -> Optional[str]:
    """作る工程の決まり `rules` に、段の基盤と例題の決まりを足す。段が無いか、決まりを持たない工程（直す工程）ならそのまま。"""
    if rules is None or (named := stage(job)) is None:
        return rules
    data = game_table()
    return "\n- ".join([rules, *_library_rules(data, named), data["rules"]["outside"], _example_rule(job, data, named)])


def _library_rules(data: Mapping[str, Any], named: str) -> list[str]:
    forms, usable = data["rules"], data["stages"][named]["libraries"]
    lines = []
    for name, library in data["libraries"].items():
        form = "refused" if name not in usable else "base" if name == usable[0] else "choice"
        lines.append(forms[form].format(label=library["label"], place=forms["place"].format(**library)))
    return lines


def _example_rule(job: Job, data: Mapping[str, Any], named: str) -> str:
    before = _done_before(job, data)
    following = _next_example(data, named, before)
    form = "finished" if following is None else "next" if before else "first"
    after = before if following is None else [*before, following["id"]]
    shown = {"before": json.dumps(before), "after": json.dumps(after), "done_file": data["done_file"]}
    return data["rules"][form].format(make=following and following["make"], **shown)


def _next_example(data: Mapping[str, Any], named: str, done: list[str]) -> Optional[dict[str, Any]]:
    """段の例題のうち、まだできていない最初のもの。"""
    return next((e for e in data["sample_games"][data["stages"][named]["games"]] if e["id"] not in done), None)


def _done_before(job: Job, data: Mapping[str, Any]) -> list[str]:
    """この Issue の変更の起点で、できていた例題。"""
    shown = Git(job.tree).attempt("show", f"{job.changed_since()}:{data['done_file']}")
    done = _ids_in(shown.stdout) if shown.returncode == 0 else []
    if done is None:
        raise Failed(f"マージ先の {data['done_file']} が、できた例題の id を並べた JSON の配列でない")
    return done


def _ids_in(text: str) -> Optional[list[str]]:
    """例題の id の配列。文字列の配列の JSON でなければ None。"""
    try:
        found = json.loads(text)
    except ValueError:
        found = None
    return found if isinstance(found, list) and all(isinstance(one, str) for one in found) else None


def refuse_broken_rules(job: Job) -> None:
    """作った物が段の決まり（例題の順・使ってよいライブラリ・外から読まない）に合わなければ、直しへ渡す。段が無ければ何もしない。"""
    named = stage(job)
    if named is None:
        return
    data = game_table()
    wrong = [*_wrong_order(job, data, named), *_wrong_code(job.tree, data, named)]
    if wrong:
        raise Failed("キッズモードのゲームの決まりに合わない", "\n".join(wrong))


def _wrong_order(job: Job, data: Mapping[str, Any], named: str) -> list[str]:
    path = job.tree / data["done_file"]
    before = _done_before(job, data)
    written = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else "[]"
    following = _next_example(data, named, before)
    allowed = [before] if before or following is None else []
    if following is not None:
        allowed.append([*before, following["id"]])
    if _ids_in(written) in allowed:
        return []
    shown = " か ".join(json.dumps(one) for one in allowed)
    return [f"{data['done_file']} の中身が {written.strip()[:200]} で、例題の順と違う。{shown} にし、作品もその例題までにする"]


def _wrong_code(tree: Path, data: Mapping[str, Any], named: str) -> list[str]:
    libraries = data["libraries"]
    refused = [one for name, one in libraries.items() if name not in data["stages"][named]["libraries"]]
    wrong = [f"{one['file']}: この段では {one['label']} を使えない" for one in refused if (tree / one["file"]).exists()]
    listed = Git(tree).run("ls-files", "-zco", "--exclude-standard").split("\0")
    vendored = {one["file"] for one in libraries.values()}
    for name in sorted({n for n in listed if n.lower().endswith(CODE)} - vendored):
        if not (tree / name).is_file():
            continue
        text = (tree / name).read_text(encoding="utf-8", errors="replace")
        wrong += [f"{name}: この段では {one['label']} を使えない" for one in refused if re.search(one["uses"], text)]
        found = LOADS_OUTSIDE.search(text)
        if found is not None:
            line = text.count("\n", 0, found.start()) + 1
            wrong.append(f"{name}:{line}: 外の URL から読んでいる（{found.group()[:80]}）。作品のリポジトリに置いたファイルを読む")
    return wrong
