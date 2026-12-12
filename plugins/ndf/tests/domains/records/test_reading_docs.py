"""読ませたものの記録（reading-docs.jsonl）と、承認の質問の決まった形（#4446 の Task 2。受け入れ条件 2・4・6）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.domains.records import reading
from ndf.domains.records import reading_decide as rd
from ndf.domains.release import forms_decide

import strategy_fixture

HEAD = "a" * 40
COMMIT = "c" * 40


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NDF_MVV_STATE_DIR", str(tmp_path / "state"))
    return tmp_path / "state"


def _read(check: str, name: str, hash_: str, rnd: int = 1, verdict: str = "passed", **more) -> dict:
    gated = name in (reading.QUESTION, reading.MATERIAL)
    row = {
        "kind": "read",
        "repo": "o/r",
        "check": check,
        "branch": "design/x",
        "gate": "design" if gated else None,
        "pr": 7 if gated else None,
        "name": name,
        "hash": hash_,
        "reader": reading.reader_of(name),
        "round": rnd,
        "verdict": verdict,
        **more,
    }
    if verdict == "remained":
        row.setdefault("quotes", [{"quote": "通じない文", "why": "理由"}])
    return row


def _done(check: str, gate=None, pr=None, **more) -> dict:
    return reading.done_row({"repo": "o/r", "check": check, "branch": "design/x", "gate": gate, "pr": pr}, **more)


# --- 承認の質問の決まった形と、承認資料のハッシュ ------------------------------------------------------------

REMAINED = [_read("k1", reading.MATERIAL, "h", 2, "remained", quotes=[{"quote": "あの件", "why": "指す先が無い"}])]


def test_the_questions_and_the_material_hashes_are_fixed_by_their_inputs() -> None:
    """条件 2・4: 質問はゲート・PR・題・形から決まった形で作り、承認資料の読ませた本文は末尾の 1 組のマーカーの範囲だけを除く。"""
    (q,) = reading.gate_questions("design", 7, "設計の題", None)
    assert q["question"] == "設計 Pull Request #7（設計の題）をマージしてよいですか"
    assert [o["label"] for o in q["options"]] == ["承認する", "変更を求める"] and all(o["description"] for o in q["options"])
    assert "metadata" not in q
    (q,) = reading.gate_questions("release", 9, "11.0.34 のリリース", _facts(form="mobile", deliveries=[STORE]))
    assert q["question"] == (
        "リリースの Pull Request #9（11.0.34 のリリース）を承認し、main へマージし、マージの後に手動でリリース（届け先: App Store）してよいですか"
    )
    assert q["options"][0]["description"] == (
        "リリースの Pull Request を承認し、main へマージし、マージの後に手動でリリース（届け先: App Store）します"
    )
    key = rd.question_key(reading.gate_questions("release", 9, "題", _facts(form="service")))
    assert key == rd.question_key(reading.gate_questions("release", 9, "  題\n", _facts(form="service")))
    assert key != rd.question_key(reading.gate_questions("release", 9, "題", _facts(tag="v{version}", github_release=True)))
    with pytest.raises(reading.FormMissing):
        reading.gate_questions("release", 9, "題", None)


# --- #4795: 質問を設定の承認の事実から組む ------------------------------------------------------------------

AUTO = [
    {
        "target": "main ブランチ（install.sh が取得）",
        "kind": "auto",
        "trigger": "main へのマージ",
        "branch": "main",
        "channel": "production",
        "versioned": True,
    },
    {
        "target": "GitHub Pages のインストーラ",
        "kind": "auto",
        "trigger": "pages.yml",
        "branch": "main",
        "channel": "production",
        "versioned": False,
    },
]
STORE = {"target": "App Store", "kind": "manual", "trigger": "審査に出す", "channel": "production", "versioned": True}


def _section(form="package-plugin", tag=None, github_release=False, deliveries=()) -> dict:
    release = {
        "form": form,
        "version_store": {"kind": "none"},
        "tag": tag,
        "github_release": github_release,
        "cd": None,
        "deliveries": list(deliveries),
    }
    return {**strategy_fixture.section("web-trunk"), "release": release}


def _facts(base: str = "main", **kw) -> forms_decide.ApprovalFacts:
    return forms_decide.facts_of(_section(**kw), base)


def _texts(facts_: forms_decide.ApprovalFacts) -> tuple[str, str]:
    (q,) = reading.gate_questions("release", 9, "題", facts_)
    return q["question"], next(o["description"] for o in q["options"] if o["label"] == "承認する")


def test_4795_1_2_the_issue_settings_ask_the_merge_and_its_targets_without_tags() -> None:
    """受け入れ条件 1・2: 起票の設定（tag: null・github_release: false・自動の届け先 2 行）の質問と「承認する」の説明。"""
    question, yes = _texts(_facts(deliveries=AUTO))
    for text in (question, yes):
        assert "タグ" not in text and "GitHub Release" not in text
        assert "main へマージ" in text and all(d["target"] in text for d in AUTO)
    assert question == (
        "リリースの Pull Request #9（題）を承認し、main へマージ（届く先: main ブランチ（install.sh が取得）・GitHub Pages のインストーラ）してよいですか"
    )


def test_4795_3_ai_plugins_still_asks_to_make_and_publish_the_tag_and_release() -> None:
    """受け入れ条件 3: tag と github_release がそろう設定は、質問と説明が「タグと GitHub Release を作って公開」を含む。"""
    question, yes = _texts(_facts(tag="ndf--v{version}", github_release=True, deliveries=AUTO))
    for text in (question, yes):
        assert "タグと GitHub Release を作って公開" in text and "main へマージ" in text and all(d["target"] in text for d in AUTO)


def test_4795_the_question_asks_the_real_base_of_the_pull() -> None:
    """条件 1・2（マージ先）: 本番でないマージ先の PR は、そのマージ先だけを質問に入れ、本番のブランチ名と届け先を入れない。"""
    question, _ = _texts(_facts(base="develop", deliveries=AUTO))
    assert "develop へマージしてよいですか" in question and "main" not in question and "install.sh" not in question


@pytest.mark.parametrize("form", [None, "nosuch", "desktop"])
def test_4795_4_an_unusable_form_in_the_settings_stops_with_form_missing(form) -> None:
    """受け入れ条件 4: 設定の形が無い・表に無い・扱わない形なら、質問を作らずに FormMissing。設定が無い・読めないときも同じ。"""
    section = _section()
    if form is None:
        del section["release"]["form"]
    else:
        section["release"]["form"] = form
    text = json.dumps({"version": 1, "branch_strategy": section})
    with pytest.raises(reading.FormMissing):
        reading.release_facts(text, "main")
    for broken in (None, "{", json.dumps({"version": 1})):
        with pytest.raises(reading.FormMissing):
            reading.release_facts(broken, "main")


def test_4795_release_facts_read_the_given_settings_text() -> None:
    text = json.dumps({"version": 1, "branch_strategy": _section(deliveries=AUTO)})
    assert reading.release_facts(text, "main") == _facts(deliveries=AUTO)
    # 残った文のセクション: 同じ行から同じ文字列。行が無ければ空
    section = reading.remained_section(REMAINED)
    assert section == reading.remained_section(list(REMAINED)) and reading.remained_section([]) == ""
    assert section.count(reading.BEGIN) == section.count(reading.END) == 1 and "あの件" in section
    body = "# 承認資料\n\n本文\n"
    read, whole = reading.material_hashes(body + section, section)
    assert read == reading.sha256(body) and whole == reading.sha256(body + section) != read
    # 末尾の 1 組でない・内側が違う・基準に残った文が無い、のどれでも何も除かない
    for text, expected in [
        (body + section + "足した文\n", section),
        (body + section + "\n" + reading.BEGIN + "\n" + reading.END + "\n", section),
        (body + section.replace(reading.END, "- 足した指摘\n" + reading.END), section),
        (body + section, ""),
    ]:
        read, whole = reading.material_hashes(text, expected)
        assert read == whole == reading.sha256(text)
    assert reading.row_fingerprint({"a": 1, "b": [1, 2]}) == reading.row_fingerprint({"b": [1, 2], "a": 1})
    assert reading.row_fingerprint({"a": 1}) != reading.row_fingerprint({"a": 2})


# --- 記録の読み書きと reads の作り方 ----------------------------------------------------------------------------


def test_the_records_are_read_by_completed_checks(state: Path) -> None:
    """条件 1・6: 完了の行のある確認の行だけを使い、文書はブランチ、質問と承認資料はゲートと PR で引く。"""
    reading.append_doc(_read("k1", "issues/x.md", "b1"))
    for wrong in ({"kind": "read", "repo": "o/r"}, _read("k1", "issues/x.md", "b1", 1, "remained", quotes=[])):
        with pytest.raises(reading.ReadingInvalid):
            reading.append_doc(wrong)
    assert [r["name"] for r in reading.doc_rows()] == ["issues/x.md"] and reading.docs_path().parent == state
    assert reading.materials_path("o/r", "design", 7) == state / "reading-materials" / "o__r" / "design-7.md"
    assert reading.materials_path("o/other", "design", 7) != reading.materials_path("o/r", "design", 7)
    rows = [
        _read("k1", "issues/x.md", "b1"),
        _read("k1", reading.MATERIAL, "m1", 2, "remained"),
        _done("k1", "design", 7),
        _read("k2", "issues/x.md", "b2"),  # 完了の行が無い
        _read("k2", reading.MATERIAL, "m2", 2, "remained"),
        _read("k3", "issues/x.md", "b3", branch="other"),
        _read("k3", reading.MATERIAL, "m3"),
        _done("k3", "release", 7),
    ]
    assert reading.latest_read(rows, ("o/r", "design/x", "issues/x.md"))["hash"] == "b1"
    assert reading.latest_read(rows, ("o/r", "design", 8, reading.MATERIAL)) is None
    assert [r["hash"] for r in reading.remained_of(rows, "o/r", "design", 7)] == ["m1"]
    assert reading.remained_of(rows, "o/r", "release", 7) == [] and reading.last_done(rows, "o/r", "design", 7)["check"] == "k1"
    pending = {"kind": "review_pending", "repo": "o/r", "check": "k1", "branch": "design/x", "commit": COMMIT, "docs": ["issues/x.md"]}
    assert reading.pending_review([pending], "o/r", "design/x") == pending and reading.pending_review([pending], "o/r", "other") is None
    for kind in ("review_resolved", "review_cancelled"):
        assert (
            reading.pending_review([pending, {"kind": kind, "repo": "o/r", "branch": "design/x", "commit": COMMIT}], "o/r", "design/x")
            is None
        )
    back = {"kind": "sent_back", "repo": "o/r", "check": "k1", "gate": "design", "pr": 7, "targets": ["title"]}
    assert reading.sent_back([back], "o/r", "design", 7) and not reading.sent_back([back], "o/r", "release", 7)
    # reads: 新しい確認の最後の回（回の大小で選ばない）。途中で止まった確認と別の中身は使わない。今回の結果は完了の行が無くても使う
    past = [
        _read("k1", "issues/x.md", "b1", 1, "failed"),
        _read("k1", "issues/x.md", "b1", 2, "remained"),
        _read("k1", "issues/z.md", "old"),
        _done("k1"),
        _read("k2", "issues/x.md", "b1", 1, "passed"),
        _done("k2"),
        _read("k3", "issues/y.md", "y1"),
        # 同じ名前と中身でも、別のリポジトリ・別のブランチ（文書）・別の PR とゲート（承認資料と質問）の行は使わない
        _read("k4", "issues/z.md", "new", repo="o/other"),
        _read("k4", "issues/z.md", "new", branch="other"),
        _read("k4", reading.MATERIAL, "old-m", pr=8),
        _read("k4", reading.QUESTION, "old-q", gate="release"),
        _done("k4"),
    ]
    current = [_read("k9", reading.QUESTION, "q"), _read("k9", reading.MATERIAL, "m", 1, "failed"), _read("k9", reading.MATERIAL, "m", 2)]
    hashes = {"issues/x.md": "b1", "issues/y.md": "y1", "issues/z.md": "new", reading.QUESTION: "q", reading.MATERIAL: "m"}
    base = {"repo": "o/r", "branch": "design/x", "gate": "design", "pr": 7}
    got = reading.select_reads(current, past, hashes, {reading.MATERIAL}, base)
    assert got == [
        {"name": "issues/x.md", "reader": reading.ENGINEER, "round": 1, "result": "passed"},
        {"name": reading.QUESTION, "reader": reading.APPROVER, "round": 1, "result": "passed"},
        {"name": reading.MATERIAL, "reader": reading.APPROVER, "round": 2, "result": "remained"},
    ]
    elsewhere = {reading.QUESTION: "old-q", reading.MATERIAL: "old-m"}
    assert reading.select_reads([], past, elsewhere, set(), base) == []
