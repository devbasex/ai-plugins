"""設計承認ゲートの承認資料の「画面モック」の欄（`asking.mock_lines`・`_mock_section`・`material`。#5459 の受け入れ条件 12）。

ステップ `design-mock` の出力 `screen_mock` の画像を、確かめた head のコミットのファイルを指す絶対 URL で載せる。
出力が無い・形が違うと欄を出さない。確かめた head と承認する head が違えば、古い画像を載せない。
"""

from __future__ import annotations

import importlib.util
import json
from dataclasses import replace
from pathlib import Path

import pytest

from ndf.progress import command, gate, run
from ndf.progress.gate import asking

# 承認の記録を持たない並び（設計承認ゲートが工程「設計」にある）で流し、ユニットの欄を交ぜずに確かめる
pytestmark = pytest.mark.usefixtures("design_gate_in_the_design_stage")

HEAD = "a" * 40
OTHER = "b" * 40
STEP = "design-mock"


def _lanes():
    spec = importlib.util.spec_from_file_location("lanes", Path(__file__).parent / "lanes.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lanes = _lanes()


def mock(**over) -> dict:
    """head HEAD で確かめた、画像 2 枚・理由の行 1 件の出力 `screen_mock`。"""
    base = {
        "enabled": True,
        "repo": "o/r",
        "head": HEAD,
        "images": [
            {"alt": "一覧（スマートフォン）", "path": "issues/5459/mock/list-sp.png"},
            {"alt": "一覧（PC）", "path": "issues/5459/mock/list-pc.png"},
        ],
        "notes": ["測定の外れ: 戻るボタンが 40px"],
    }
    return {**base, **over}


def url(path: str, head: str = HEAD) -> str:
    return f"https://github.com/o/r/blob/{head}/{path}?raw=true"


# --- mock_lines -----------------------------------------------------------------------------------


def test_each_image_has_its_heading_and_an_absolute_url():
    lines = asking.mock_lines(mock(), HEAD)
    sp, pc = (url("issues/5459/mock/list-sp.png"), url("issues/5459/mock/list-pc.png"))
    assert f"![一覧（スマートフォン）]({sp})" in lines and f"![一覧（PC）]({pc})" in lines
    assert lines.index("### 一覧（スマートフォン）") < lines.index(f"![一覧（スマートフォン）]({sp})") < lines.index("### 一覧（PC）")
    assert "- 測定の外れ: 戻るボタンが 40px" in lines


def test_nothing_to_show_gives_no_lines():
    assert asking.mock_lines(mock(images=[], notes=[]), HEAD) == []


def test_a_shared_store_shows_the_count_of_notes_instead_of_the_text():
    lines = asking.mock_lines(mock(), HEAD, private=False)
    assert "- 理由の行 1 件（PR で見る）" in lines
    assert not any("40px" in x for x in lines)
    assert f"![一覧（PC）]({url('issues/5459/mock/list-pc.png')})" in lines


def test_image_blocks_are_separated_by_one_blank_line_and_notes_follow_them():
    sp, pc = (url("issues/5459/mock/list-sp.png"), url("issues/5459/mock/list-pc.png"))
    assert asking.mock_lines(mock(), HEAD) == [
        "### 一覧（スマートフォン）",
        "",
        f"![一覧（スマートフォン）]({sp})",
        "",
        "### 一覧（PC）",
        "",
        f"![一覧（PC）]({pc})",
        "",
        "- 測定の外れ: 戻るボタンが 40px",
    ]


def test_images_without_notes_end_with_the_last_image_and_no_trailing_blank():
    sp, pc = (url("issues/5459/mock/list-sp.png"), url("issues/5459/mock/list-pc.png"))
    assert asking.mock_lines(mock(notes=[]), HEAD) == [
        "### 一覧（スマートフォン）",
        "",
        f"![一覧（スマートフォン）]({sp})",
        "",
        "### 一覧（PC）",
        "",
        f"![一覧（PC）]({pc})",
    ]


def test_a_single_image_without_notes_has_no_trailing_blank():
    one = [{"alt": "詳細", "path": "issues/5459/mock/detail.png"}]
    assert asking.mock_lines(mock(images=one, notes=[]), HEAD) == [
        "### 詳細",
        "",
        f"![詳細]({url('issues/5459/mock/detail.png')})",
    ]


def test_notes_without_images_are_only_the_bullets():
    assert asking.mock_lines(mock(images=[]), HEAD) == ["- 測定の外れ: 戻るボタンが 40px"]
    assert asking.mock_lines(mock(images=[]), HEAD, private=False) == ["- 理由の行 1 件（PR で見る）"]


def test_a_shared_store_puts_the_count_after_the_blank_line_of_the_last_image():
    lines = asking.mock_lines(mock(), HEAD, private=False)
    assert lines[-3:] == [f"![一覧（PC）]({url('issues/5459/mock/list-pc.png')})", "", "- 理由の行 1 件（PR で見る）"]


@pytest.mark.parametrize("head", [OTHER, None])
def test_images_checked_on_another_head_are_not_shown(head):
    lines = asking.mock_lines(mock(), head)
    assert len(lines) == 1 and "PR で見る" in lines[0]
    assert not any("raw=true" in x for x in lines)


# --- _mock_section・material ------------------------------------------------------------------------


@pytest.fixture
def env(repo):
    values = lanes.values(repo, "sprint/s1")
    return run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: None,
        invoker=lambda r, cwd, work_dir, answer: lanes.ok_result(r, values),
        prepare=lambda r, work_dir, cwd: None,
        records=lambda cwd: lanes._NoRecords(),
        sleep=lambda _s: None,
    )


def _design_gate(st, repo, env, capsys) -> tuple[run.View, gate.Question]:
    """standard の設計承認ゲートまで流した記録と、設計 PR 7・head HEAD の質問。"""
    assert command.main(["new", "s1", "--mode", "standard", "--issues", "5459"]) == 0
    tid = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["metrics"]["machine_id"]
    lanes.turn(st, tid, repo, env)
    v = run.read(st, tid)
    q = gate.question(v, run.decide(v))
    assert q.gate == asking.DESIGN_GATE
    return v, replace(q, target=gate.Target(HEAD, None, "o/r", 7, "main", True))


def _with_mock(monkeypatch, report) -> None:
    """待っている工程の済んだステップに `design-mock` の記録 `report` を重ねる（ステップの定義は Task 5 が足す）。"""
    original = run.step_progress

    def progress(v, stage):
        found = original(v, stage)
        found.done[STEP] = report
        return found

    monkeypatch.setattr(run, "step_progress", progress)


def test_the_design_gate_material_shows_the_screen_mock_section(repo, st, env, capsys, monkeypatch):
    v, q = _design_gate(st, repo, env, capsys)
    _with_mock(monkeypatch, {"status": "ok", "outputs": {"screen_mock": mock()}})
    text = asking.material(v, q)
    assert "\n## 画面モック\n" in text
    assert f"![一覧（PC）]({url('issues/5459/mock/list-pc.png')})" in text
    assert text.index("## 画面モック") < text.index("## 回答")


@pytest.mark.parametrize("report", [None, {"status": "ok", "outputs": {}}, {"status": "ok", "outputs": {"screen_mock": "壊れた"}}])
def test_without_the_output_the_section_is_absent(repo, st, env, capsys, monkeypatch, report):
    v, q = _design_gate(st, repo, env, capsys)
    if report is not None:
        _with_mock(monkeypatch, report)
    assert "## 画面モック" not in asking.material(v, q)


def test_a_release_gate_question_has_no_section(repo, st, env, capsys, monkeypatch):
    v, q = _design_gate(st, repo, env, capsys)
    _with_mock(monkeypatch, {"status": "ok", "outputs": {"screen_mock": mock()}})
    assert asking._mock_section(v, replace(q, gate=asking.RELEASE_GATE), True) == []
