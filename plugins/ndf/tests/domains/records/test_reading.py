"""読み手役への指示（`ndf records reading prompt`）。#4285 の受け入れ条件 12。承認の前の確認の記録は #5775 で消した。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf import cli
from ndf.contracts import result, writing
from ndf.domains.records import reading

READER = {"position": "承認する人。\n進めてよいかを判断する", "words": "ふだんの言葉", "knowledge": "作業の経過は知らない"}


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    git_sandbox.sh(tmp_path, "init", "-q", str(root))
    return root


def _run(capsys, last_result, root: Path, action: str, entry: Any) -> tuple[int, dict]:
    path = root / "entry.json"
    path.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
    code = cli.main(["records", "--cwd", str(root), "reading", action, "--file", "entry.json"])
    got = last_result(capsys.readouterr().out)
    assert result.errors(got, code) == []
    return code, got


@pytest.mark.parametrize("kind", [*sorted(reading.RESTATE), "none"])
def test_the_prompt_has_the_reader_and_the_types(kind: str, repo: Path, capsys, last_result) -> None:
    entry = {"files": ["issues/a.md", "/tmp/b.md"], "reader": READER, "questions_kind": kind}
    code, got = _run(capsys, last_result, repo, "prompt", entry)
    text = got["metrics"]["prompt"]
    assert code == 0 and writing.types_section() in text
    assert all(f"- {f}\n" in text for f in entry["files"]) and all(v in text for v in READER.values())
    assert [name for name, question in reading.RESTATE.items() if question in text] == ([kind] if kind != "none" else [])


@pytest.mark.parametrize(
    "change",
    [
        {"files": []},
        {"reader": {**READER, "history": "経緯"}},
        {"reader": {k: v for k, v in READER.items() if k != "words"}},
        {"questions_kind": "report"},
        {"background": "経緯"},
    ],
)
def test_the_prompt_takes_no_background(change: dict) -> None:
    """受け入れ条件 12: 文書を作った経緯を渡す引数が無い。"""
    with pytest.raises(reading.ReadingInvalid):
        reading.prompt({"files": ["a.md"], "reader": READER, "questions_kind": "none", **change})


@pytest.mark.parametrize(
    ("change", "named"),
    [
        *(({"files": files}, "files") for files in ("a.md", ("a.md",), None, [""], [" \n"], ["a.md", ""], [1], [None])),
        *(({"reader": reader}, "reader") for reader in (None, "承認する人", list(READER), {})),
        *(({"reader": {**READER, key: value}}, "reader") for key in READER for value in ("", " \n", None, 1, ["語"])),
        *(({"questions_kind": kind}, "questions_kind") for kind in ("", "None", "design ", None, 1, [], ["design"], {})),
        ({"files": [], "reader": {}, "questions_kind": ""}, "files"),
        ({"reader": {}, "questions_kind": ""}, "reader"),
        ({"files": [], "reader": {}, "questions_kind": "", "background": ""}, "入力"),
    ],
)
def test_the_prompt_names_the_first_wrong_input(change: dict, named: str) -> None:
    """値の型と空白だけの文字列まで見て、キー・files・reader・questions_kind の順で最初の違いを知らせる。"""
    with pytest.raises(reading.ReadingInvalid) as caught:
        reading.prompt({"files": ["a.md"], "reader": READER, "questions_kind": "none", **change})
    assert str(caught.value).startswith((f"{named} は", f"{named}は"))


@pytest.mark.parametrize("kind", sorted(reading.RESTATE))
def test_the_prompt_differs_only_by_the_restate_question(kind: str) -> None:
    """文書の種類で変わるのは、足す質問だけ。none は質問の所に何も足さない。"""
    entry = {"files": ["a.md", "b.md"], "reader": READER}
    with_question = reading.prompt({**entry, "questions_kind": kind})
    assert with_question.count(reading.RESTATE[kind]) == 1
    assert with_question.replace(reading.RESTATE[kind], "") == reading.prompt({**entry, "questions_kind": "none"})


def test_the_prompt_keeps_the_given_text_and_order() -> None:
    """ファイルの順はそのまま、読み手の順は READER の順。前後の空白を削らず、入力を変えない。"""
    entry = {"files": [" b.md ", "a.md"], "reader": {key: f" {key} の説明 " for key in reversed(READER)}, "questions_kind": "none"}
    before = json.loads(json.dumps(entry))
    lines = reading.prompt(entry).splitlines()
    assert lines[lines.index("-  b.md ") + 1] == "- a.md"
    first = next(i for i, line in enumerate(lines) if line.endswith(" position の説明 "))
    assert lines[first : first + 3] == [f"- {label}:  {key} の説明 " for key, label in reading.READER.items()]
    assert entry == before


_PROMPT = {"files": ["a.md"], "reader": READER, "questions_kind": "none"}


def test_issue_4543_the_prompt_has_the_distinction_unless_it_is_false() -> None:
    section = writing.types_section()
    stripped = writing.without_distinction(section)
    assert section in reading.prompt(_PROMPT)
    assert reading.prompt({**_PROMPT, "distinction": True}) == reading.prompt(_PROMPT)
    without = reading.prompt({**_PROMPT, "distinction": False})
    assert stripped in without and section not in without
    assert without == reading.prompt(_PROMPT).replace(section, stripped)


@pytest.mark.parametrize("value", ["false", None, 0, 1])
def test_issue_4543_the_distinction_must_be_a_boolean(value: Any) -> None:
    with pytest.raises(reading.ReadingInvalid, match="^distinction は"):
        reading.prompt({**_PROMPT, "distinction": value})


def test_issue_4543_unpaired_markers_stop_the_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    broken = f"{writing.TYPES_HEADING}\n{writing.DISTINCTION_BEGIN}\n"
    monkeypatch.setattr(writing, "criteria", lambda: broken)
    with pytest.raises(writing.CriteriaBroken):
        reading.prompt({**_PROMPT, "distinction": False})


def test_the_cli_refuses_a_wrong_shape(repo: Path, capsys, last_result) -> None:
    code, got = _run(capsys, last_result, repo, "prompt", {"files": [], "reader": READER, "questions_kind": "none"})
    assert code != 0 and got["status"] == "stopped" and got["items"][0]["error"].startswith("files は")


@pytest.mark.parametrize("action", ["add", "check"])
def test_issue_5775_the_records_of_the_reading_check_are_gone(action: str, repo: Path, capsys) -> None:
    """承認の前の確認の記録を書く・確かめる口は無い。"""
    assert cli.main(["records", "--cwd", str(repo), "reading", action, "--file", "entry.json"]) != 0
    assert "invalid choice" in capsys.readouterr().err
