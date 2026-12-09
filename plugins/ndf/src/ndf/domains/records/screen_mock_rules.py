"""画面モックの判定（`ndf records design mock`。#5459 の詳細設計の「画面モックの判定」）。

設定・設計書の本文・触るファイル・`mock/` のファイル名から、画面を変えるか・載せる画像・不足を決める。
ファイル・git・GitHub を読まない（読み書きは `screen_mock` が持つ）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.github_rules import glob_match
from ndf.contracts import facts
from ndf.core.plan import inputs_decide, queue_decide
from ndf.domains.records import files

# 設定のファイル（保存先の表 ndf-files の行）と、形を決めるスキーマ（`contracts/schemas/ndf-settings/<行の id>.schema.json`）
SETTINGS_ID = "design-settings"
SETTINGS_SCHEMA = contracts.schema_path(f"ndf-settings/{SETTINGS_ID}")


# PR の本文の部品の表（見出し・行のマーカー・署名）と、このセクションの行
PR_BODY, SECTION_ID = "pr-body", "screen-mock"
# 設計書の「画面モック」のセクションの理由の行の頭
NOTE_HEADS = ("測定の外れ:", "画面を変えない:", "撮れない:")
UNCHANGED = "画面を変えない:"
# PR の本文の画像のリンク（レビューした HEAD のファイルを相対リンクで指す。決定 7）
BLOB = "../blob/{head}/{path}?raw=true"
_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
_MOCK_TARGET = re.compile(r"\./mock/([^/\\]+\.png)")


class MockError(Exception):
    """設定や中身を読めない（結果の `precondition`）。"""


class Image(NamedTuple):
    """設計書の画像の行。`path` はリポジトリの根からの相対パスで、`./mock/<名前>.png` の形でなければ None。"""

    alt: str
    target: str
    path: Optional[str]


class Section(NamedTuple):
    """設計書の「画面モック」のセクション。`unchanged` は `画面を変えない:` の行があるか。"""

    images: tuple[Image, ...]
    notes: tuple[str, ...]
    unchanged: bool


class Folder(NamedTuple):
    """Issue のディレクトリ 1 つの読んだ中身。`designs` は設計書のパス → 本文、`unit_files` はユニットのファイルの本文、
    `mock` は `mock/` の通常ファイルのパス。"""

    path: str
    designs: Mapping[str, str]
    unit_files: tuple[str, ...]
    mock: tuple[str, ...]


class Verdict(NamedTuple):
    """判定の結果。`items`（検査が有効）と `warnings`（無効）の要素は `{"rule", "name"}`。"""

    images: tuple[Image, ...]
    notes: tuple[str, ...]
    items: tuple[dict[str, str], ...]
    warnings: tuple[dict[str, str], ...]


def settings_of(text: Optional[str]) -> Optional[tuple[str, ...]]:
    """`.ndf/design.json` の本文から画面のパターンを書いた順で返す。ファイル（`text` が None）か `screen_mock` が無ければ None（検査は無効）。

    JSON として読めないか、スキーマに合わなければ `MockError`（読めない設定を無効とみなさない）。
    """
    if text is None:
        return None
    where = files.relpath(SETTINGS_ID)
    try:
        doc = contracts.parse_json(text)
    except (ValueError, contracts.ContractError) as e:
        raise MockError(f"{where} が JSON でない（{e}）") from e
    errs = contracts.schema_errors(doc, SETTINGS_SCHEMA)
    if errs:
        raise MockError(f"{where} がスキーマ {SETTINGS_SCHEMA} に合わない: {'; '.join(errs)}")
    found = doc.get("screen_mock")
    return None if found is None else tuple(found["paths"])


def heading() -> str:
    """セクションの見出し（`## 画面モック`）。PR の本文と設計書が同じ値を使う。"""
    return facts.value(PR_BODY, SECTION_ID, "text")


def mock_section(text: str, folder: str) -> Optional[Section]:
    """設計書の「画面モック」のセクションを、画像の行と理由の行に書いた順で分ける。セクションが無ければ None。

    コードブロックと HTML コメントの中の行は読まない。`./mock/` の外を指す画像は `path` を None にする。
    """
    lines = inputs_decide.section_lines(text, heading())
    if lines is None:
        return None
    images: list[Image] = []
    notes: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(NOTE_HEADS):
            notes.append(stripped)
            continue
        for alt, target in _IMAGE.findall(stripped):
            hit = _MOCK_TARGET.fullmatch(target)
            images.append(Image(alt, target, f"{folder.rstrip('/')}/mock/{hit.group(1)}" if hit else None))
    return Section(tuple(images), tuple(notes), any(n.startswith(UNCHANGED) for n in notes))


def touched_files(designs: Mapping[str, str], issues: Sequence[int], unit_files: Sequence[str]) -> frozenset[str]:
    """設計書の「設計の結果」の表の `issues` の行の触るファイルと、ユニットのファイルの各タスクの触るファイルの和（`::` の前だけ）。"""
    found: set[str] = set()
    for text in designs.values():
        for number, cells in inputs_decide.design_cells(text).items():
            if number in issues:
                found.update(queue_decide.file_of(value) for cell in cells for value in inputs_decide.files_cell(cell)[0])
    # ユニットのファイルは読む側（`screen_mock._read` の `units_files.load`）がスキーマで確かめた本文を渡す
    for text in unit_files:
        found.update(queue_decide.file_of(value) for task in json.loads(text)["tasks"] for value in task["files"])
    return frozenset(found)


def _folder_issues(folder: str) -> list[int]:
    """Issue のディレクトリの名前（`4336-4592`）の番号。"""
    return [int(part) for part in folder.rstrip("/").rsplit("/", 1)[-1].split("-") if part.isdigit()]


def _lack(rule: str, name: str) -> dict[str, str]:
    return {"rule": rule, "name": name}


def judge(folders: Sequence[Folder], patterns: Optional[tuple[str, ...]], outside: str) -> Verdict:
    """画面を変えるか・載せる画像・理由の行・不足を決める。`outside` は PR の本文のうち `## 画面モック` の外の文。

    検査が有効（`patterns` が None でない）なら不足を `items` に、無効なら同じ不足を `warnings` に入れる。
    画像は `mock/` に実在するものだけを載せる。
    """
    images: list[Image] = []
    notes: list[str] = []
    found: list[dict[str, str]] = []
    for folder in folders:
        folder_images, folder_notes, folder_found = _judge_folder(folder, patterns, outside)
        images += folder_images
        notes += folder_notes
        found += folder_found
    lacks = tuple(found)
    return Verdict(tuple(images), tuple(notes), lacks if patterns is not None else (), () if patterns is not None else lacks)


def _judge_folder(folder: Folder, patterns: Optional[tuple[str, ...]], outside: str) -> tuple[list[Image], list[str], list[dict[str, str]]]:
    """Issue のディレクトリ 1 つの載せる画像・理由の行・不足。`画面を変えない:` の行があれば理由の行だけを返す。"""
    sections = [s for s in (mock_section(text, folder.path) for text in folder.designs.values()) if s is not None]
    notes = [n for s in sections for n in s.notes]
    if any(s.unchanged for s in sections):
        return [], notes, []
    shown = [i for s in sections for i in s.images]
    found = _lacks(folder, sections, shown, _touches_screen(folder, patterns))
    images = [i for i in shown if i.path in folder.mock]
    pointed = {i.path for i in shown}
    found += (_lack("screen_mock_unreferenced", p) for p in folder.mock if p.endswith(".png") and p not in pointed and p not in outside)
    return images, notes, found


def _touches_screen(folder: Folder, patterns: Optional[tuple[str, ...]]) -> bool:
    """触るファイルのどれかが画面のパターンに合うか。検査が無効（`patterns` が None）なら False。"""
    return patterns is not None and any(
        glob_match(path, pattern)
        for path in sorted(touched_files(folder.designs, _folder_issues(folder.path), folder.unit_files))
        for pattern in patterns
    )


def _lacks(folder: Folder, sections: Sequence[Section], shown: Sequence[Image], hit: bool) -> list[dict[str, str]]:
    """分岐の表の 2・3 行目の不足（`screen_design_missing`・`screen_mock_missing`・`screen_mock_incomplete`・`screen_mock_broken`）。"""
    if hit and not folder.designs:
        return [_lack("screen_design_missing", folder.path)]
    if not (_shows_mock(sections) or hit):
        return []
    where = f"{folder.path.rstrip('/')}/mock/"
    out: list[dict[str, str]] = []
    if not folder.mock:
        out.append(_lack("screen_mock_missing", where))
    else:
        lacking = _missing_kinds(folder.mock)
        if lacking:
            out.append(_lack("screen_mock_incomplete", f"{where}（{'・'.join(lacking)} が無い）"))
    out += (_lack("screen_mock_broken", i.target) for i in shown if i.path is None or i.path not in folder.mock)
    return out


def _shows_mock(sections: Sequence[Section]) -> bool:
    """どれかのセクションが画像か理由の行（`画面を変えない:` 以外）を載せるか。"""
    return any(s.images or any(not n.startswith(UNCHANGED) for n in s.notes) for s in sections)


# `mock/` に揃えるファイルの種類と拡張子
_MOCK_KINDS = (("HTML", ".html"), ("PNG", ".png"))


def _missing_kinds(mock: Sequence[str]) -> list[str]:
    """`mock/` のファイルに無い種類（`HTML`・`PNG`）を表の順で返す。"""
    return [kind for kind, ext in _MOCK_KINDS if not any(p.endswith(ext) for p in mock)]


def block_of(verdict: Verdict, head: str) -> str:
    """PR の本文の `## 画面モック` の中身（画像ごとの見出しと画像の行、続けて理由の行）。載せるものが無ければ空文字。"""
    parts = [f"### {i.alt}\n\n![{i.alt}]({BLOB.format(head=head, path=i.path)})" for i in verdict.images]
    if verdict.notes:
        parts.append("\n".join(verdict.notes))
    return "\n\n".join(parts)


def mock_outputs(verdict: Verdict, enabled: bool, repo: str, head: str) -> dict[str, Any]:
    """結果の `outputs.screen_mock`。"""
    return {
        "enabled": enabled,
        "repo": repo,
        "head": head,
        "images": [{"alt": i.alt, "path": i.path} for i in verdict.images],
        "notes": list(verdict.notes),
    }


def _stop_heads(after: Optional[int] = None) -> tuple[str, ...]:
    """セクションを終える行の頭（`pr-body.json` で `kind` が `line`・`trailer` の部品）。`after` があれば `order` がそれより大きいものだけ。"""
    return tuple(r["text"] for r in facts.rows(PR_BODY) if r["kind"] in ("line", "trailer") and (after is None or r["order"] > after))


def _visible(lines: Sequence[str], stops: tuple[str, ...]) -> list[tuple[int, str]]:
    """コードブロックと HTML コメントの外の行。署名の行（`<!-- … -->` の 1 行）はコメントでも外の行に数える。

    署名の行を別の文に置き換えてから囲みを決める。1 行で閉じるコメントなので、囲みの範囲は変わらない。
    """
    marked = ["ndf-stop" if line.startswith(stops) else line for line in lines]
    return [(i, lines[i]) for i, _ in inputs_decide.outside_fences(marked)]


def _span(lines: Sequence[str]) -> Optional[tuple[int, int]]:
    """セクションの行の範囲（見出しの行から、次の `## ` の見出しか行のマーカー・署名の行の直前まで）。無ければ None。

    コードブロックと HTML コメントの中の行は見出しにも終わりにも数えない。
    """
    stops = _stop_heads()
    start: Optional[int] = None
    for i, line in _visible(lines, stops):
        if start is None:
            if line.rstrip() == heading():
                start = i
        elif line.startswith("## ") or line.startswith(stops):
            return start, i
    return None if start is None else (start, len(lines))


def _split(body: str) -> tuple[list[str], list[str]]:
    """本文を改行を含む行と、改行（LF・CRLF）を除いた行に分ける。"""
    raw = re.findall(r"[^\n]*\n|[^\n]+\Z", body)
    return raw, [line.removesuffix("\n").removesuffix("\r") for line in raw]


def body_with(body: str, block: str) -> str:
    """本文の `## 画面モック` を `block` で置き換える。`block` が空ならセクションを消す。セクションの外の行は変えない（I4）。

    セクションが無ければ、`order` が 60 より大きい最初の行のマーカー・署名の行の直前に差し込み、無ければ末尾に足す。
    同じ `block` で 2 回打っても同じ本文になる。
    """
    raw, lines = _split(body)
    nl = "\r\n" if "\r\n" in body else "\n"
    span = _span(lines)
    if span is None:
        if not block:
            return body
        before, after = _insertion(raw, lines, nl)
    else:
        before, after = "".join(raw[: span[0]]), "".join(raw[span[1] :])
    if not block:
        return before + after
    section = nl.join([heading(), "", *block.strip("\n").split("\n")]) + nl + (nl if after else "")
    return before + section + after


def _insertion(raw: Sequence[str], lines: Sequence[str], nl: str) -> tuple[str, str]:
    """セクションが無いときの差し込み位置の前後の文。

    `order` が 60 より大きい最初の行のマーカー・署名の行の直前で分け、無ければ末尾で分ける。前の文は改行で終え、空行で区切る。
    """
    stops = _stop_heads(facts.value(PR_BODY, SECTION_ID, "order"))
    at = next((i for i, line in _visible(lines, stops) if line.startswith(stops)), len(raw))
    before = "".join(raw[:at])
    if before and not before.endswith("\n"):
        before += nl
    if before and lines[at - 1].strip():
        before += nl
    return before, "".join(raw[at:])


def outside_of(body: str) -> str:
    """本文のうち `## 画面モック` のセクションの外の文。"""
    raw, lines = _split(body)
    span = _span(lines)
    return body if span is None else "".join(raw[: span[0]]) + "".join(raw[span[1] :])
