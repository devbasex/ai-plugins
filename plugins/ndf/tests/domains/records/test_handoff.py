"""引継ぎ文書の大きさ（#1785）と、書いたパスの実在（#1835）と、見出しの頭・必須・順（#3843）と、頭書き・状態の写し・一覧（#6136）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.domains.records import handoff
from ndf.domains.records import handoff_decide as hd

LIMITS = hd.Limits(max_lines=40, max_bytes=2000)
FRONT = (
    "---\npurpose: ai-plugins の queue を見守るオーガナイザー\nwrapper: ndf relay organizer\n"
    "written_at: 2026-12-15T10:00+09:00\nstatus: active\nissues: [6136]\n---\n"
)
BODY = (
    "# 引継ぎ\n\n## 利用者の指示と決定の経緯\n\n- pace: auto\n\n"
    "## 次にやること\n\n`docs/a.md` を作成済み。続ける\n\n## 次に実行するコマンド\n\n- 続きから\n"
)
FULL = (
    "## 利用者の指示と決定の経緯\n\n- a\n\n## 次にやること\n\n- d\n\n## 会話の中の約束\n\n- b\n\n"
    "## 運用の知見\n\n- f\n\n## 状態の読み方\n\n- ndf supervisor --status を読む\n\n## 次に実行するコマンド\n\n- g\n"
)


def _without(text: str, name: str) -> str:
    """`## <name>` のセクションを除いた本文。"""
    return "\n".join("\n".join(body) for n, body in hd.sections(text) if n != name) + "\n"


def _swap(text: str, a: str, b: str) -> str:
    return text.replace(f"## {a}\n", "## @@\n").replace(f"## {b}\n", f"## {a}\n").replace("## @@\n", f"## {b}\n")


def _dated(text: str) -> str:
    """`## 利用者の指示と決定の経緯` と `## 次にやること` の見出しへ日付を付けた本文。"""
    return text.replace("## 利用者の指示と決定の経緯\n", "## 利用者の指示と決定の経緯（2026-11-19）\n").replace(
        "## 次にやること\n", "## 次にやること 2026-11-19\n"
    )


def test_check_body_passes_template_sections_with_existing_paths() -> None:
    got = hd.check_body(FRONT + BODY, lambda p: True, LIMITS)
    assert got.passed and got.lines == len((FRONT + BODY).splitlines())


def test_check_body_reports_missing_paths_and_unknown_sections() -> None:
    text = BODY + "\n## セッション 95 の記録\n\n- 古い\n"
    got = hd.check_body(FRONT + text, lambda p: False, LIMITS)
    assert not got.passed
    assert got.missing_paths == ["docs/a.md"]
    assert got.violations == ["テンプレートに無いセクション: セッション 95 の記録"]


def test_check_body_reports_lines_and_bytes_over_the_limits() -> None:
    text = BODY + "\n".join("x" * 200 for _ in range(40)) + "\n"
    got = hd.check_body(FRONT + text, lambda p: True, LIMITS)
    assert any("行数" in v for v in got.violations) and any("バイト数" in v for v in got.violations)


def test_path_candidates_skip_urls_commands_and_placeholders() -> None:
    text = "`https://x/y.md` `--resume` `<id>.json` `plugins/ndf/src` `README.md` `a b` を作成済み"
    assert hd.path_candidates(text) == ["plugins/ndf/src", "README.md"]


def test_path_candidates_come_only_from_lines_that_say_created() -> None:
    text = "バージョンは `12.0.x`（`ndf--v12.0.0`）。`origin/develop` の `facts.value` と `result.OK` を読む\n`docs/b.md` を作成した\n"
    assert hd.path_candidates(text) == ["docs/b.md"]


def test_absolute_paths_are_candidates_and_missing_ones_fail(tmp_path: Path) -> None:
    gone = tmp_path / "none.md"
    assert hd.path_candidates(f"`{gone}` `/` を作成済み") == [str(gone)]
    report = handoff.check_file(_write(tmp_path / "h.md", f"## 次にやること\n\n`{gone}` を作成済み。\n"), tmp_path, LIMITS)
    assert "必須のセクションが無い: 利用者の指示と決定の経緯" in report.violations
    assert report.missing_paths == [str(gone)]


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_trim_keeps_only_template_sections_and_ignores_fenced_headings() -> None:
    text = BODY + "\n## 前の会話の進み\n\n- 済み\n\n## 運用の知見\n\n```\n## コードの中\n```\n"
    kept, moved = hd.trim(text)
    assert [n for n, _ in hd.sections(kept) if n] == [*hd.REQUIRED_SECTIONS, "運用の知見"]
    assert len(moved) == 1 and moved[0].startswith("## 前の会話の進み")


@pytest.mark.parametrize(
    ("heading", "name"),
    [
        ("次にやること", "次にやること"),
        ("次にやること（2026-11-19）", "次にやること"),
        ("次にやること 2026-11-19", "次にやること"),
        ("利用者の指示と決定の経緯（11-19）", "利用者の指示と決定の経緯"),
        ("次にやること\u3000（全角の空白）", "次にやること"),
        ("次にやること(x)", "次にやること"),
        ("次にやることメモ", None),
        ("前の会話の進み", None),
        ("セッション 95 の記録", None),
    ],
)
def test_section_of_matches_the_head_followed_by_a_space_or_an_open_paren(heading: str, name: str | None) -> None:
    assert hd.section_of(heading) == name


@pytest.mark.parametrize("name", hd.TEMPLATE_SECTIONS)
def test_section_of_maps_every_template_name_to_itself(name: str) -> None:
    assert hd.section_of(name) == name


@pytest.mark.parametrize(
    ("heading", "name"),
    [
        ("", None),
        ("次にやる", None),
        ("次に", None),
        ("利用者の指示", None),
        ("次にやること ", "次にやること"),
        ("次にやること\t", "次にやること"),
        ("次にやること（", "次にやること"),
        ("次にやること(", "次にやること"),
        ("次にやること）", None),
        ("次にやること-x", None),
        ("次にやること:", None),
        ("次に実行するコマンド（続き）", "次に実行するコマンド"),
        (" 次にやること", None),
    ],
)
def test_section_of_boundaries_of_the_exact_and_head_match(heading: str, name: str | None) -> None:
    assert hd.section_of(heading) == name


def test_required_sections_are_a_template_subsequence() -> None:
    assert [n for n in hd.TEMPLATE_SECTIONS if n in hd.REQUIRED_SECTIONS] == list(hd.REQUIRED_SECTIONS)


def test_check_body_passes_the_full_template_and_dated_headings_without_the_optional_ones() -> None:
    assert hd.check_body(FRONT + FULL, lambda p: True, LIMITS).passed
    lean = _without(_without(_without(FULL, "会話の中の約束"), "運用の知見"), "状態の読み方")
    dated = _dated(lean)
    got = hd.check_body(FRONT + dated, lambda p: True, LIMITS)
    assert got.passed, got.violations


@pytest.mark.parametrize("name", hd.REQUIRED_SECTIONS)
def test_check_body_reports_each_missing_required_section(name: str) -> None:
    got = hd.check_body(FRONT + _without(FULL, name), lambda p: True, LIMITS)
    assert got.violations == [f"必須のセクションが無い: {name}"]


def test_check_body_reports_reversed_order_and_overlap_by_the_head() -> None:
    got = hd.check_body(FRONT + _swap(FULL, "利用者の指示と決定の経緯", "次にやること"), lambda p: True, LIMITS)
    assert got.violations == ["セクションの順が逆: 利用者の指示と決定の経緯 が 次にやること より前にある"]
    twice = FULL.replace("## 会話の中の約束\n", "## 次にやること（2026-11-19）\n\n- 2 つ目\n\n## 会話の中の約束\n")
    assert hd.check_body(FRONT + twice, lambda p: True, LIMITS).violations == ["セクションが重なる: 次にやること"]


def test_trim_keeps_dated_headings_and_moves_lookalikes() -> None:
    text = _dated(FULL)
    assert hd.trim(text) == (text, [])
    kept, moved = hd.trim(text + "\n## 次にやることメモ\n\n- x\n\n## 前の会話の進み\n\n- y\n\n## 現在地\n\n- z\n")
    assert [m.splitlines()[0] for m in moved] == ["## 次にやることメモ", "## 前の会話の進み", "## 現在地"]
    assert hd.check_body(FRONT + kept, lambda p: True, LIMITS).passed


def test_trim_file_writes_history_first_and_check_file_resolves_from_root(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("x", encoding="utf-8")
    doc = tmp_path / "handoff.md"
    doc.write_text(FRONT + BODY + "\n## 前の会話の進み\n\n- 退避する行\n", encoding="utf-8")
    history = tmp_path / "hist" / "handoff-history.md"
    assert handoff.trim_file(doc, history) == ["## 前の会話の進み"]
    assert "退避する行" in history.read_text(encoding="utf-8") and "退避する行" not in doc.read_text(encoding="utf-8")
    assert handoff.trim_file(doc, history) == []
    assert handoff.check_file(doc, tmp_path, handoff.body_limits()).passed


def test_trim_file_refuses_a_history_that_is_the_body_itself(tmp_path: Path) -> None:
    doc = tmp_path / "handoff.md"
    text = BODY + "\n## 前の会話の進み\n\n- 済み\n"
    doc.write_text(text, encoding="utf-8")
    (tmp_path / "link.md").symlink_to(doc)
    for same in (doc, tmp_path / "." / "handoff.md", tmp_path / "link.md"):
        with pytest.raises(OSError):
            handoff.trim_file(doc, same)
    assert doc.read_text(encoding="utf-8") == text


def test_trim_file_keeps_the_body_when_history_cannot_be_written(tmp_path: Path) -> None:
    doc = tmp_path / "handoff.md"
    text = BODY + "\n## 前の会話の進み\n\n- 済み\n"
    doc.write_text(text, encoding="utf-8")
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    with pytest.raises(OSError):
        handoff.trim_file(doc, blocker / "history.md")
    assert doc.read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    "heading", ["現在地", "課題の順", "流している Issue", "確かめ待ちの Issue", "バージョンの予定", "費用（12-15）", "キュー"]
)
def test_check_body_reports_a_section_that_copies_the_run_and_queue_state(heading: str) -> None:
    # #6136: run・supervisor の状態は DBOS の記録と Issue の本文が持つ。写しのセクションは読むコマンドを添えて指摘する
    got = hd.check_body(FRONT + FULL + f"\n## {heading}\n\n- #6088 実装中\n", lambda p: True, LIMITS)
    assert len(got.violations) == 1
    assert got.violations[0].startswith(f"run・supervisor の状態の写し: {heading}") and "ndf supervisor --status" in got.violations[0]


def test_check_body_lists_the_violations_from_head_to_size() -> None:
    # 現状固定（#7324）: 頭書き → 見出し → 重なり → 欠け → 順 → 行数 → バイト数
    text = "## 会話の中の約束\n\n## 現在地\n\n## 次にやること\n\n## メモ\n\n## 次にやること\n"
    got = hd.check_body(text, lambda p: True, hd.Limits(max_lines=8, max_bytes=20))
    assert got.violations[0].startswith("頭書きが無いか読めない")
    assert got.violations[1:] == [
        f"run・supervisor の状態の写し: 現在地（{hd.STATE_READ}）",
        "テンプレートに無いセクション: メモ",
        "セクションが重なる: 次にやること",
        "必須のセクションが無い: 利用者の指示と決定の経緯",
        "必須のセクションが無い: 次に実行するコマンド",
        "セクションの順が逆: 次にやること が 会話の中の約束 より前にある",
        "行数が上限を超える: 9 > 8",
        f"バイト数が上限を超える: {len(text.encode())} > 20",
    ]


def test_check_body_reports_a_missing_or_incomplete_head() -> None:
    # #6136: 頭書きは目的・中継の wrapper・最後に書いた時刻・状態・関係する Issue を持つ
    assert hd.check_body(FULL, lambda p: True, LIMITS).violations[0].startswith("頭書きが無いか読めない")
    partial = "---\npurpose: ''\nwritten_at: 2026-12-15\nstatus: running\nissues: []\n---\n"
    got = hd.check_body(partial + FULL, lambda p: True, LIMITS).violations
    assert got == ["頭書きの項目が無い: purpose", "頭書きの項目が無い: wrapper", "頭書きの status が running: active か done にする"]


def test_check_file_reads_the_head_from_the_front_matter(tmp_path: Path) -> None:
    assert handoff.check_file(_write(tmp_path / "h.md", FRONT + FULL), tmp_path, LIMITS).passed
    broken = handoff.check_file(_write(tmp_path / "b.md", "---\npurpose: [\n---\n" + FULL), tmp_path, LIMITS)
    assert broken.violations[0].startswith("頭書きが無いか読めない")


def test_list_memos_shows_live_memos_with_the_purpose_and_the_last_update(tmp_path: Path) -> None:
    # #6136: 生きている文書だけを、目的・最後の更新とともに並べる。終わった文書・done/ の下・退避先は出さない
    _write(tmp_path / "organizer-ai-plugins.md", FRONT + FULL)
    _write(tmp_path / "organizer-ai-plugins-history.md", "## 前の会話の進み\n")
    _write(tmp_path / "investigate-6088.md", FRONT.replace("status: active", "status: done") + FULL)
    (tmp_path / "done").mkdir()
    _write(tmp_path / "done" / "old.md", FRONT + FULL)
    _write(tmp_path / "bare.md", FULL)
    got = handoff.list_memos(tmp_path)
    assert [m["name"] for m in got] == ["bare.md", "organizer-ai-plugins.md"]
    assert got[0]["purpose"] is None and got[0]["written_at"] is None
    live = got[1]
    assert live["purpose"] == "ai-plugins の queue を見守るオーガナイザー" and live["status"] == "active"
    assert live["written_at"].startswith("2026-12-15") and live["issues"] == [6136]


def test_list_memos_without_the_folder_is_empty(tmp_path: Path) -> None:
    assert handoff.list_memos(tmp_path / "none") == []


def test_6332_the_shared_documents_section_passes_the_check_and_stays_in_the_body() -> None:
    # #6332: nd-doc で出した文書の URL と直し残しを書く「共有文書」は、運用の知見と状態の読み方の間に置く任意のセクション
    shared = "## 共有文書\n\n- https://example.com/d/1 : 2 章の図がまだ\n\n"
    text = FULL.replace("## 状態の読み方\n", shared + "## 状態の読み方\n")
    assert hd.check_body(FRONT + text, lambda p: True, LIMITS).passed
    assert hd.trim(text) == (text, [])
    swapped = FULL.replace("## 運用の知見\n", shared + "## 運用の知見\n")
    assert "セクションの順が逆: 運用の知見 が 共有文書 より前にある" in hd.check_body(FRONT + swapped, lambda p: True, LIMITS).violations
