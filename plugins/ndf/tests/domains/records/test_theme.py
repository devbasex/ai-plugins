"""`ndf records theme check`: テーマの文書（theme.md）を止めずに読み、欠け・知らない見出し・重なった ID を返す（#6296）。"""

from __future__ import annotations

from pathlib import Path

import git_sandbox
import pytest

from ndf import cli
from ndf.contracts import facts, result
from ndf.domains.records import theme
from ndf.domains.records import theme_decide as td

_FULL = """---
id: thm_a
status: active
---
# 問い合わせの対応を、人が考える仕事だけにする

## ねらい
担当者が、製品を良くする提案に時間を使えるようにする。

## 決めたことと理由
- 2026-12-15 返事の下書きは AI、送るのは担当者にする
  - 理由: 誤った返事を出したときの影響が大きい

### 補足
下の見出しはセクションの中身に入る。

## まだ決めていないこと
- 効果を何で見るか

## 次に考えること
どの種類の問い合わせから始めるかを、1 つに絞る。

## 渡したもの
- 2026-12-16 https://github.com/example/app/issues/1
"""


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    git_sandbox.sh(tmp_path, "init", "-q", str(root))
    return root


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _check(repo: Path, capsys, last_result, *paths: str) -> dict[str, dict]:
    code = cli.main(["records", "--cwd", str(repo), "theme", "check", *paths])
    got = last_result(capsys.readouterr().out)
    assert result.errors(got, code) == [] and code == 0
    return {item["path"]: item for item in got["items"]}


def test_a_complete_theme_is_read_into_its_sections(repo: Path, capsys, last_result) -> None:
    _write(repo, "work/theme.md", _FULL)
    item = _check(repo, capsys, last_result, "work/theme.md")["work/theme.md"]
    assert (item["theme_id"], item["status"], item["title"]) == ("thm_a", "active", "問い合わせの対応を、人が考える仕事だけにする")
    assert set(item["sections"]) == {"aim", "decisions", "undecided", "next", "handed_off"}
    assert item["sections"]["decisions"].splitlines()[0] == "- 2026-12-15 返事の下書きは AI、送るのは担当者にする"
    assert "下の見出しはセクションの中身に入る。" in item["sections"]["decisions"]
    assert (item["missing_parts"], item["unknown_sections"], item["invalid_fields"]) == ([], [], [])


def test_each_decision_tells_who_decided_and_whose_reason_it_is(repo: Path, capsys, last_result) -> None:
    marked = """## 決めたことと理由
- 2026-12-18 [本人] 請求から始める
  - 理由: [AI] 件数が一番多い
- 2026-12-17 [AI] 配送は後にする
  - 理由：[AI] 件数が少ない
- [本人] 担当者が送る
  - 補足: 送る前に読む
  - 理由: [本人] 影響が大きい
"""
    _write(repo, "work/theme.md", _FULL.replace("## 決めたことと理由\n", marked))
    item = _check(repo, capsys, last_result, "work")["work/theme.md"]
    assert item["theme_decisions"] == [
        {"text": "2026-12-18 請求から始める", "decided_by": "principal", "reasons": [{"text": "件数が一番多い", "by": "ai"}]},
        {"text": "2026-12-17 配送は後にする", "decided_by": "ai", "reasons": [{"text": "件数が少ない", "by": "ai"}]},
        {"text": "担当者が送る", "decided_by": "principal", "reasons": [{"text": "影響が大きい", "by": "principal"}]},
        {
            "text": "2026-12-15 返事の下書きは AI、送るのは担当者にする",
            "decided_by": "not_marked",
            "reasons": [{"text": "誤った返事を出したときの影響が大きい", "by": "not_marked"}],
        },
    ]


def test_a_theme_without_marks_is_not_reported_as_incomplete(repo: Path, capsys, last_result) -> None:
    _write(repo, "work/theme.md", _FULL)
    item = _check(repo, capsys, last_result, "work")["work/theme.md"]
    assert [d["decided_by"] for d in item["theme_decisions"]] == ["not_marked"]
    assert (item["missing_parts"], item["unknown_sections"], item["invalid_fields"]) == ([], [], [])


def test_missing_sections_and_head_are_reported_without_stopping(repo: Path, capsys, last_result) -> None:
    _write(repo, "work/theme.md", "## ねらい\n考える。\n")
    item = _check(repo, capsys, last_result, "work")["work/theme.md"]
    assert item["sections"] == {"aim": "考える。"}
    assert item["missing_parts"] == ["id", "status", "title", "decisions", "undecided", "next", "handed_off"]


def test_unknown_sections_and_values_are_returned_as_they_are(repo: Path, capsys, last_result) -> None:
    text = _FULL.replace("status: active", "status: later") + "\n## 気になること\n- 季節で変わる\n"
    _write(repo, "work/theme.md", text)
    item = _check(repo, capsys, last_result, "work")["work/theme.md"]
    assert item["unknown_sections"] == [{"heading": "気になること", "text": "- 季節で変わる"}]
    assert [(i["field"], i["value"]) for i in item["invalid_fields"]] == [("status", "later")]
    assert item["missing_parts"] == []


def test_a_repeated_id_keeps_the_first_path_and_marks_the_later_one(repo: Path, capsys, last_result) -> None:
    _write(repo, "b/theme.md", _FULL)
    _write(repo, "a/copy/theme.md", _FULL)
    _write(repo, "c/theme.md", _FULL.replace("thm_a", "thm_c"))
    _write(repo, ".hidden/theme.md", _FULL)
    items = _check(repo, capsys, last_result, ".")
    assert list(items) == ["a/copy/theme.md", "b/theme.md", "c/theme.md"]
    assert "duplicate_of" not in items["a/copy/theme.md"] and "duplicate_of" not in items["c/theme.md"]
    assert items["b/theme.md"]["duplicate_of"] == "a/copy/theme.md"


def test_a_language_added_to_the_headings_reads_the_same_sections() -> None:
    # 言語を足すときは、表の section の行の headings にその言語のキーを足すだけで読める
    english = {
        "aim": "Aim",
        "decisions": "Decisions and reasons",
        "undecided": "Open questions",
        "next": "Next",
        "handed_off": "Handed off",
    }
    rows = [r | {"headings": r["headings"] | {"en": english[r["id"]]}} if r["kind"] == "section" else r for r in facts.rows("theme")]
    text = "---\nid: thm_e\nstatus: paused\n---\n# Support\n\n## Aim\nfree time\n\n## 決めたことと理由\n- 2026-12-15 AI drafts\n"
    got = theme.read("theme.md", text, td.form(rows))
    assert got.sections == {"aim": "free time", "decisions": "- 2026-12-15 AI drafts"}
    assert got.missing == ["undecided", "next", "handed_off"] and got.unknown == []


def test_a_repeated_heading_keeps_the_first_body_and_an_empty_head_value_is_missing() -> None:
    # 現状固定: 同じセクションの見出しが 2 回出たら先の本文を使い、空の頭書きの値は欠けと数え、表の値と比べない
    text = "---\nid: thm_r\nstatus: ''\n---\n## ねらい\n先\n\n# 題\n\n## ねらい\n後\n\n## 気になること\n\n- 末尾まで\n"
    got = theme.read("theme.md", text, td.form(facts.rows("theme")))
    assert (got.id, got.status, got.title) == ("thm_r", None, "題")
    assert got.sections == {"aim": "先"}
    assert got.unknown == [{"heading": "気になること", "text": "- 末尾まで"}]
    assert got.missing == ["status", "decisions", "undecided", "next", "handed_off"] and got.invalid == []
