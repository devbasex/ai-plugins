"""用語集の文書の分割（#1616）と、意味の説明の廃止した語（fix:3190）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from ndf.contracts import limits
from ndf.domains.records import glossary
from ndf.domains.records import glossary_decide as gd

LAYOUT = gd.Layout("glossary.json", "docs/words.md", "docs/words", 50)


def _g(n_terms: int = 2) -> dict:
    return {
        "contexts": [{"id": "flow", "name": "工程", "meaning": "開発の工程"}, {"id": "empty", "name": "空"}],
        "terms": [{"context": "flow", "term": f"語{i}", "meaning": "意味"} for i in range(n_terms)],
    }


def test_render_files_writes_one_file_per_context_and_an_index() -> None:
    got = gd.render_files(_g(), LAYOUT)
    assert sorted(got) == ["docs/words.md", "docs/words/empty.md", "docs/words/flow.md"]
    assert "語1" in got["docs/words/flow.md"] and "語1" not in got["docs/words.md"]
    assert "docs/words/empty.md" in got["docs/words.md"]


def test_render_files_stops_without_files_when_a_context_is_over_the_limit() -> None:
    with pytest.raises(gd.RenderError) as err:
        gd.render_files(_g(60), LAYOUT)
    assert list(err.value.over) == ["flow"] and err.value.limit == 50


def test_stale_lists_only_differing_paths() -> None:
    assert gd.stale({"a": "x", "b": "y"}, {"a": "x", "b": None}) == ["b"]


def test_deprecated_in_meanings_skips_code_live_terms_and_kanji_neighbours() -> None:
    g = {
        "contexts": [{"id": "c", "name": "c"}],
        "terms": [
            {"context": "c", "term": "承認ゲート", "meaning": "旧語ではない。`旧語` はコード", "deprecated": ["旧語"]},
            {
                "context": "c",
                "term": "段階",
                "meaning": "段階の中のステップと、単独の ステップ がある",
                "deprecated_standalone": ["ステップ"],
            },
            {"context": "c", "term": "ゲート", "meaning": "承認ゲートの略"},
        ],
    }
    found = gd.deprecated_in_meanings(g)
    assert {"context": "c", "term": "承認ゲート", "word": "旧語"} in found
    assert {"context": "c", "term": "段階", "word": "ステップ"} in found
    assert all(f["term"] != "ゲート" for f in found)


def test_deprecated_in_meanings_skips_deprecated_except_words() -> None:
    g = {
        "contexts": [{"id": "c", "name": "c"}],
        "terms": [
            {
                "context": "c",
                "term": "スプリント実行計画",
                "meaning": "テスト実行計画とは別の計画",
                "deprecated": ["実行計画"],
                "deprecated_except": ["テスト実行計画"],
            },
            {"context": "c", "term": "並列開発計画", "meaning": "実行計画を並べる"},
        ],
    }
    found = gd.deprecated_in_meanings(g)
    assert found == [{"context": "c", "term": "並列開発計画", "word": "実行計画"}]


def _root(tmp_path: Path, g: dict, **decl: object) -> Path:
    (tmp_path / ".ndf").mkdir()
    base = {"source": "glossary.json", "document": "docs/words.md"}
    (tmp_path / ".ndf" / "glossary.json").write_text(json.dumps({**base, **decl}), encoding="utf-8")
    (tmp_path / "glossary.json").write_text(json.dumps(g, ensure_ascii=False), encoding="utf-8")
    return tmp_path


def test_render_writes_then_check_reports_nothing(tmp_path: Path) -> None:
    root = _root(tmp_path, _g())
    assert glossary.render(root, check=True) != []
    written = glossary.render(root, check=False)
    assert {r["path"] for r in written} == {"docs/words.md", "docs/words/flow.md", "docs/words/empty.md"}
    assert glossary.render(root, check=True) == []


def test_check_skips_documents_git_ignores_because_they_are_not_tracked(tmp_path: Path) -> None:
    root = _root(tmp_path, _g())
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".gitignore").write_text("/docs/words.md\n", encoding="utf-8")
    assert {r["path"] for r in glossary.render(root, check=True)} == {"docs/words/flow.md", "docs/words/empty.md"}


def test_layout_reads_document_dir_and_max_lines(tmp_path: Path) -> None:
    root = _root(tmp_path, _g(), document_dir="docs/terms", max_lines=10)
    assert glossary.layout(root) == gd.Layout("glossary.json", "docs/words.md", "docs/terms", 10)


def test_layout_without_ndf_settings_raises(tmp_path: Path) -> None:
    with pytest.raises(glossary.GlossaryError):
        glossary.layout(tmp_path)


# 現状固定（I-018 の前）: 用語集の設定と SSOT を読むときの誤りと既定
def _decl_only(tmp_path: Path, data: bytes) -> Path:
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "glossary.json").write_bytes(data)
    return tmp_path


def test_layout_reports_unreadable_json_and_a_ndf_settings_without_source_or_document(tmp_path: Path) -> None:
    root = _decl_only(tmp_path, b"{")
    with pytest.raises(glossary.GlossaryError, match=r"glossary\.json を読めない: "):
        glossary.layout(root)
    for data in (b"[]", json.dumps({"source": "glossary.json"}).encode("utf-8")):
        (root / ".ndf" / "glossary.json").write_bytes(data)
        with pytest.raises(glossary.GlossaryError) as exc:
            glossary.layout(root)
        assert str(exc.value) == "用語集の設定に source と document が無い"


def test_layout_falls_back_to_the_defaults_for_a_non_int_max_lines(tmp_path: Path) -> None:
    root = _decl_only(tmp_path, json.dumps({"source": "glossary.json", "document": "docs/g.md", "max_lines": "9"}).encode("utf-8"))
    assert glossary.layout(root) == gd.Layout("glossary.json", "docs/g.md", "docs/g", int(limits.value(glossary.MAX_LINES, "count")))


def test_load_reports_a_missing_or_malformed_source(tmp_path: Path) -> None:
    root = _decl_only(tmp_path, json.dumps({"source": "glossary.json", "document": "docs/g.md"}).encode("utf-8"))
    lay = glossary.layout(root)
    with pytest.raises(glossary.GlossaryError, match=r"glossary\.json を読めない: "):
        glossary.load(root, lay)
    (root / "glossary.json").write_text(json.dumps({"contexts": {}, "terms": []}), encoding="utf-8")
    with pytest.raises(glossary.GlossaryError) as exc:
        glossary.load(root, lay)
    assert str(exc.value) == "glossary.json に contexts と terms の配列が無い"
    (root / "glossary.json").write_text(json.dumps({"contexts": [], "terms": []}), encoding="utf-8")
    assert glossary.load(root, lay) == {"contexts": [], "terms": []}


# NOTE: 現状固定。UTF-8 でない設定・SSOT は GlossaryError にならず、UnicodeDecodeError がそのまま出る
def test_layout_and_load_raise_on_bytes_that_are_not_utf8(tmp_path: Path) -> None:
    root = _decl_only(tmp_path, b"\xff")
    with pytest.raises(UnicodeDecodeError):
        glossary.layout(root)
    (root / ".ndf" / "glossary.json").write_text(json.dumps({"source": "glossary.json", "document": "docs/g.md"}), encoding="utf-8")
    (root / "glossary.json").write_bytes(b"\xff")
    with pytest.raises(UnicodeDecodeError):
        glossary.load(root, glossary.layout(root))


def _part(root: Path, name: str, **term: object) -> Path:
    (root / "words").mkdir(exist_ok=True)
    path = root / "words" / f"{name}.json"
    path.write_text(json.dumps({"term": name, "context": "flow", "meaning": "断片の語", **term}, ensure_ascii=False), encoding="utf-8")
    return path


def test_term_parts_are_read_after_the_source_and_saved_back_to_their_own_files(tmp_path: Path) -> None:
    root = _root(tmp_path, _g(), terms_dir="words")
    part = _part(root, "足した語", pending_source="issues/1/design.md")
    lay = glossary.layout(root)
    g = glossary.load(root, lay)
    assert [t["term"] for t in g["terms"]] == [*(t["term"] for t in _g()["terms"]), "足した語"]
    glossary.render(root, check=False)
    assert "足した語" in (root / "docs/words/flow.md").read_text(encoding="utf-8")
    g["terms"][-1] = {"term": "足した語", "context": "flow", "meaning": "断片の語", "source": "docs/a.md"}
    assert glossary.save(root, lay, g) == ["words/足した語.json"]  # 変わらない SSOT は書かない
    assert json.loads(part.read_text(encoding="utf-8"))["source"] == "docs/a.md"
    assert glossary.load(root, lay) == g


def test_load_rejects_a_term_part_that_is_not_one_term(tmp_path: Path) -> None:
    root = _root(tmp_path, _g(), terms_dir="words")
    _part(root, "語").write_text("[]", encoding="utf-8")
    with pytest.raises(glossary.GlossaryError, match="1 つの語"):
        glossary.load(root, glossary.layout(root))


def test_load_rejects_a_term_whose_context_is_not_in_contexts(tmp_path: Path) -> None:
    root = _root(tmp_path, _g(), terms_dir="words")
    _part(root, "語", context="ndf-run")
    with pytest.raises(glossary.GlossaryError, match="ndf-run"):
        glossary.load(root, glossary.layout(root))


def test_two_branches_adding_terms_merge_without_conflict(tmp_path: Path) -> None:
    root = _root(tmp_path, _g(), terms_dir="words")
    (root / ".gitignore").write_text("/docs/\n", encoding="utf-8")

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=root, check=True, capture_output=True)

    def commit(message: str) -> None:
        glossary.render(root, check=False)
        git("add", "-A")
        git("commit", "-q", "-m", message)

    git("init", "-q", "-b", "main")
    commit("base")
    for name in ("語A", "語B"):
        git("checkout", "-q", "-b", name, "main")
        _part(root, name)
        commit(name)
    git("merge", "-q", "--no-edit", "語A")  # 衝突すれば失敗する
    assert {"語A", "語B"} <= {t["term"] for t in glossary.load(root, glossary.layout(root))["terms"]}


def test_check_sources_reports_only_terms_whose_source_file_is_gone(tmp_path: Path) -> None:
    """#5780: 確定仕様を消した後に、消したファイルを指す語だけが残る。組み立てる文書と固定の URL は指してよい。"""
    g = _g()
    g["terms"] = [
        {"context": "flow", "term": "ある", "meaning": "m", "source": "docs/kept.md#見出し"},
        {"context": "flow", "term": "組み立てる", "meaning": "m", "source": "docs/sample/detail/run.md"},
        {"context": "flow", "term": "固定", "meaning": "m", "source": "https://example.com/blob/0/docs/specifications/a.md"},
        {"context": "flow", "term": "出所なし", "meaning": "m"},
        {"context": "flow", "term": "消えた", "meaning": "m", "source": "docs/specifications/a.md"},
        {"context": "flow", "term": "空", "meaning": "m", "source": ""},
    ]
    root = _root(tmp_path, g)
    (root / "docs").mkdir()
    (root / "docs" / "kept.md").write_text("# kept\n", encoding="utf-8")
    (root / "docs" / "sample" / "fragments" / "detail" / "run").mkdir(parents=True)
    (root / "docs" / "sample" / "fragments" / "detail" / "run" / "00100.md").write_text("# 自動開発\n", encoding="utf-8")
    assert [(r["term"], r["path"]) for r in glossary.check_sources(root)] == [("消えた", "docs/specifications/a.md"), ("空", "")]
