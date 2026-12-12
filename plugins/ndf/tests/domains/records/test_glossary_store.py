"""用語集のストアの名前とパスの規則（#2884）。語からファイル名を導き、同じ語・同じパスを見分け、パスの安全を確かめる。"""

from __future__ import annotations

import json
import os
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.domains.records import glossary_store as gs

ROUND_TRIP = [
    "ユビキタス言語",
    "step / alive / worker / attention",
    "100%",
    "%41",
    'a:b*c?d"e<f>g|h\\i',
    "NUL",
    "nul .txt",
    "COM¹",
    "com0",
    ".hidden",
    "..",
    "end.",
    "end ",
    "a\u200db",
    "tab\tin",
    "main..HEAD",
]


@pytest.mark.parametrize("term", ROUND_TRIP)
def test_term_filename_round_trips_through_name_to_term(term: str) -> None:
    name = gs.term_filename(term)
    assert name.endswith(".json")
    assert gs.name_to_term(name) == unicodedata.normalize("NFC", term)


def test_term_filename_keeps_japanese_and_replaces_only_reserved_characters() -> None:
    assert gs.term_filename("ユビキタス言語") == "ユビキタス言語.json"
    assert gs.term_filename("step / alive") == "step %2F alive.json"
    assert gs.term_filename("100%") == "100%25.json"
    assert gs.term_filename("main..HEAD") == "main..HEAD.json"
    assert gs.term_filename("a\tb") == "a%09b.json"
    assert gs.term_filename("a\u200db") == "a%E2%80%8Db.json"


def test_term_filename_is_nfc_and_the_same_for_nfd_input() -> None:
    nfd = unicodedata.normalize("NFD", "がぎ")
    assert gs.term_filename(nfd) == gs.term_filename("がぎ") == "がぎ.json"


def test_term_filename_escapes_leading_dot_and_trailing_dot_or_space() -> None:
    assert gs.term_filename(".a") == "%2Ea.json"
    assert gs.term_filename("a.") == "a%2E.json"
    assert gs.term_filename("a ") == "a%20.json"
    assert gs.term_filename(".") == "%2E.json"


@pytest.mark.parametrize(
    ("term", "name"),
    [
        ("NUL", "%4EUL.json"),
        ("nul", "%6Eul.json"),
        ("NUL .txt", "%4EUL .txt.json"),
        ("COM1", "%43OM1.json"),
        ("COM¹", "%43OM¹.json"),
        ("lpt0", "%6Cpt0.json"),
        ("CONIN$", "%43ONIN$.json"),
        ("con.txt", "%63on.txt.json"),
    ],
)
def test_term_filename_escapes_the_first_character_of_a_windows_device_name(term: str, name: str) -> None:
    assert gs.term_filename(term) == name


def test_term_filename_leaves_names_that_only_contain_a_device_name_alone() -> None:
    assert gs.term_filename("NULL") == "NULL.json"
    assert gs.term_filename("my NUL") == "my NUL.json"
    assert gs.term_filename("COM10") == "COM10.json"


def test_term_filename_allows_exactly_255_bytes_and_stops_at_256() -> None:
    ok = "a" * (255 - len(".json"))
    assert len(gs.term_filename(ok).encode()) == 255
    with pytest.raises(gs.StoreError) as err:
        gs.term_filename(ok + "a")
    assert err.value.reason == "name_too_long"
    assert err.value.items[0]["reason"] == "name_too_long"


def test_term_filename_counts_bytes_not_characters() -> None:
    # 「あ」は 3 バイト。85 文字で 255 バイトになり、.json を足すと超える
    assert len(gs.term_filename("あ" * 83).encode()) == 83 * 3 + 5 == 254
    with pytest.raises(gs.StoreError):
        gs.term_filename("あ" * 84)


def test_term_filename_rejects_an_empty_term() -> None:
    with pytest.raises(gs.StoreError):
        gs.term_filename("")


def test_name_to_term_requires_the_json_suffix() -> None:
    with pytest.raises(gs.StoreError):
        gs.name_to_term("a.txt")


def test_name_to_term_does_not_decode_a_name_that_was_not_derived() -> None:
    # `%41.json` は語 `A` として読めるが、導いた名前（`A.json`）とは違う。読み込みが名前の一致で止める
    assert gs.name_to_term("%41.json") == "A"
    assert gs.term_filename(gs.name_to_term("%41.json")) != "%41.json"


def test_term_key_ignores_case_and_normalization() -> None:
    assert gs.term_key("API") == gs.term_key("api")
    assert gs.term_key(unicodedata.normalize("NFD", "がぎ")) == gs.term_key("がぎ")
    assert gs.term_key("Straße") == gs.term_key("STRASSE")
    assert gs.term_key("api") != gs.term_key("apis")


def test_path_key_joins_names_that_hfs_plus_treats_as_one() -> None:
    a, b = "\u0390", "\u03aa\u0301"
    assert unicodedata.normalize("NFC", a) != unicodedata.normalize("NFC", b)
    assert gs.term_key(a) != gs.term_key(b)
    assert gs.path_key(gs.term_filename(a)) == gs.path_key(gs.term_filename(b))


def test_path_key_ignores_case_and_normalization_but_not_other_differences() -> None:
    assert gs.path_key("API.json") == gs.path_key("api.json")
    assert gs.path_key(unicodedata.normalize("NFD", "が.json")) == gs.path_key("が.json")
    assert gs.path_key("a.json") != gs.path_key("b.json")


@pytest.mark.parametrize("cid", ["flow", "project-glossary", "a1", "a" * 64, "index", "com10", "nulx"])
def test_check_context_id_accepts_valid_ids(cid: str) -> None:
    gs.check_context_id(cid)


@pytest.mark.parametrize(
    "cid",
    [
        "",
        "-a",
        "a-",
        "a--b",
        "A",
        "a_b",
        "a.b",
        "a/b",
        "..",
        "日本",
        "a" * 65,
        "a\n",
        "con",
        "prn",
        "aux",
        "nul",
        "com0",
        "com9",
        "lpt0",
        "lpt9",
    ],
)
def test_check_context_id_rejects_invalid_ids(cid: str) -> None:
    with pytest.raises(gs.StoreError) as err:
        gs.check_context_id(cid)
    assert err.value.reason == "invalid_context_id"
    assert err.value.items[0]["context"] == cid


def test_is_legacy_reads_the_format_of_the_config() -> None:
    assert gs.is_legacy({}) is True
    assert gs.is_legacy({"format": "json"}) is True
    assert gs.is_legacy({"format": "json-files"}) is False


def test_is_legacy_stops_on_an_unknown_format() -> None:
    with pytest.raises(gs.StoreError) as err:
        gs.is_legacy({"format": "yaml"})
    assert err.value.reason == "legacy_format"
    assert err.value.items == [{"reason": "legacy_format", "detail": "yaml"}]


def test_store_error_reason_is_the_common_item_reason_or_mixed() -> None:
    same = gs.StoreError.from_items([{"path": "a", "reason": "duplicate"}, {"path": "b", "reason": "duplicate"}])
    assert same.reason == "duplicate" and len(same.items) == 2
    mixed = gs.StoreError.from_items([{"path": "a", "reason": "outside_repo"}, {"path": "b", "reason": "duplicate"}])
    assert mixed.reason == "mixed"
    config = gs.StoreError("設定が無い")
    assert config.reason == "config" and config.items == [] and str(config) == "設定が無い"


def test_safe_path_returns_an_inner_path(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    assert gs.safe_path(tmp_path, "docs/glossary") == tmp_path / "docs" / "glossary"
    assert gs.safe_path(tmp_path, "main..HEAD") == tmp_path / "main..HEAD"


@pytest.mark.parametrize(
    "rel",
    ["..", "../x", "a/../../x", "a/../b", "/etc/passwd"],
)
def test_safe_path_rejects_paths_that_leave_the_root(tmp_path: Path, rel: str) -> None:
    with pytest.raises(gs.StoreError) as err:
        gs.safe_path(tmp_path, rel)
    assert err.value.reason == "outside_repo"
    assert err.value.items == [{"path": rel, "reason": "outside_repo"}]


@pytest.mark.skipif(os.name == "nt", reason="`:` と `\\` が普通の文字なのは POSIX だけ")
@pytest.mark.parametrize("rel", ["docs/api:v2.md", "a:b.md", "\\x.md"])
def test_safe_path_passes_an_ordinary_posix_file_with_windows_special_characters(tmp_path: Path, rel: str) -> None:
    file = tmp_path / rel
    file.parent.mkdir(exist_ok=True)
    file.write_text("x", encoding="utf-8")
    assert gs.safe_path(tmp_path, rel) == file


def test_safe_path_rejects_a_symlink_to_the_outside_and_one_inside(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "inner").mkdir()
    (root / "to-outside").symlink_to(outside)
    (root / "to-inner").symlink_to(root / "inner")
    for rel in ("to-outside", "to-outside/x", "to-inner", "to-inner/x"):
        with pytest.raises(gs.StoreError) as err:
            gs.safe_path(root, rel)
        assert err.value.reason == "outside_repo"


def test_safe_path_rejects_a_dangling_symlink(tmp_path: Path) -> None:
    (tmp_path / "dangling").symlink_to(tmp_path / "missing")
    with pytest.raises(gs.StoreError):
        gs.safe_path(tmp_path, "dangling")


def test_safe_path_works_when_the_root_is_reached_through_a_symlink(tmp_path: Path) -> None:
    real = tmp_path / "real"
    (real / "docs").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real)
    assert gs.safe_path(link, "docs") == link / "docs"


def test_check_separate_passes_when_the_two_directories_do_not_overlap(tmp_path: Path) -> None:
    gs.check_separate(tmp_path, "docs/glossary")
    gs.check_separate(tmp_path, ".ndf/glossary-docs")


@pytest.mark.parametrize("source", [".ndf/glossary-doc", ".ndf/glossary-doc/terms", ".ndf", "."])
def test_check_separate_rejects_a_source_that_contains_or_sits_in_the_doc_dir(tmp_path: Path, source: str) -> None:
    with pytest.raises(gs.StoreError) as err:
        gs.check_separate(tmp_path, source)
    assert err.value.reason == "outside_repo"


@pytest.mark.parametrize("source", ["C:\\x", "C:x", "\\x", "\\\\host\\share", "docs/C:glossary", "docs/a:stream"])
def test_check_separate_rejects_a_source_that_windows_reads_as_another_place(tmp_path: Path, source: str) -> None:
    with pytest.raises(gs.StoreError) as err:
        gs.check_separate(tmp_path, source)
    assert err.value.items == [{"path": source, "reason": "outside_repo"}]


def test_check_separate_rejects_a_symlinked_source_that_leads_into_the_doc_dir(tmp_path: Path) -> None:
    (tmp_path / gs.DOC_DIR).mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    os.symlink(tmp_path / gs.DOC_DIR, tmp_path / "docs" / "glossary")
    with pytest.raises(gs.StoreError):
        gs.check_separate(tmp_path, "docs/glossary")


@pytest.mark.parametrize("make_doc_dir", [False, True])
@pytest.mark.parametrize("source", [".ndf/GLOSSARY-DOC/terms", ".NDF/Glossary-Doc", ".NDF"])
def test_check_separate_rejects_a_source_that_differs_from_the_doc_dir_only_in_case(
    tmp_path: Path, source: str, make_doc_dir: bool
) -> None:
    if make_doc_dir:
        (tmp_path / gs.DOC_DIR).mkdir(parents=True)
    with pytest.raises(gs.StoreError) as err:
        gs.check_separate(tmp_path, source)
    assert err.value.reason == "outside_repo"


@pytest.mark.skipif(os.name != "nt", reason="`\\` が区切り、`:` がドライブ指定になるのは Windows だけ")
def test_safe_path_follows_the_windows_path_rules_on_windows(tmp_path: Path) -> None:
    (tmp_path / "inner").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "inner", target_is_directory=True)
    for rel in ("link\\terms", "a\\..\\b", "C:\\x", "\\\\host\\share", "docs/C:glossary", "docs/a:stream"):
        with pytest.raises(gs.StoreError):
            gs.safe_path(tmp_path, rel)


def test_name_to_term_stops_on_bytes_that_are_not_utf8() -> None:
    with pytest.raises(gs.StoreError) as err:
        gs.name_to_term("%FF.json")
    assert err.value.reason == "invalid_file"


# ---- 読み書き（Task 3） ----------------------------------------------------------------------------------------------


def make_store(root: Path, contexts: dict, terms: list[tuple[str, str, str]] = ()) -> Path:
    """`contexts` は id → name、`terms` は（コンテキスト、ファイル名、本文）。"""
    base = root / "docs" / "glossary"
    (base / "contexts").mkdir(parents=True)
    (base / "README.md").write_text(gs.readme_text(), encoding="utf-8")
    for cid, name in contexts.items():
        (base / "contexts" / f"{cid}.json").write_text(json.dumps({"name": name}), encoding="utf-8")
    for cid, fname, body in terms:
        (base / "terms" / cid).mkdir(parents=True, exist_ok=True)
        (base / "terms" / cid / fname).write_text(body, encoding="utf-8")
    return base


def body(term: str, meaning: str = "意味", **more: object) -> str:
    return json.dumps({"term": term, "meaning": meaning, **more}, ensure_ascii=False)


SRC = "docs/glossary"


def read_items(root: Path) -> list[dict]:
    with pytest.raises(gs.StoreError) as err:
        gs.read(root, SRC)
    return err.value.items


def test_read_returns_sorted_contexts_and_terms_with_unknown_keys_kept(tmp_path: Path) -> None:
    make_store(
        tmp_path,
        {"b-ctx": "B", "a-ctx": "A"},
        [("b-ctx", "z.json", body("z")), ("a-ctx", "b.json", body("b", extra=1)), ("a-ctx", "a.json", body("a"))],
    )
    g = gs.read(tmp_path, SRC)
    assert [c["id"] for c in g["contexts"]] == ["a-ctx", "b-ctx"]
    assert [(t["context"], t["term"]) for t in g["terms"]] == [("a-ctx", "a"), ("a-ctx", "b"), ("b-ctx", "z")]
    assert g["terms"][1]["extra"] == 1


def test_read_a_store_with_only_the_readme_is_empty(tmp_path: Path) -> None:
    make_store(tmp_path, {})
    (tmp_path / SRC / "contexts").rmdir()
    assert gs.read(tmp_path, SRC) == {"contexts": [], "terms": []}


def test_read_stops_without_the_readme(tmp_path: Path) -> None:
    make_store(tmp_path, {})
    (tmp_path / SRC / "README.md").unlink()
    assert read_items(tmp_path)[0]["reason"] == "no_store"


def test_read_rejects_a_file_name_that_the_term_does_not_lead_to(tmp_path: Path) -> None:
    make_store(tmp_path, {"c": "C"}, [("c", "A.json", body("A")), ("c", "%41.json", body("A"))])
    items = read_items(tmp_path)
    assert [(i["path"].rsplit("/", 1)[1], i["reason"]) for i in items] == [("%41.json", "invalid_file")]


def test_read_reports_duplicate_and_name_collision(tmp_path: Path) -> None:
    make_store(
        tmp_path,
        {"c": "C"},
        [("c", "API.json", body("API")), ("c", "api.json", body("api")), ("c", "ΐ.json", body("ΐ")), ("c", "Ϊ́.json", body("Ϊ́"))],
    )
    reasons = {(i["term"], i["reason"]) for i in read_items(tmp_path)}
    assert ("api", "duplicate") in reasons
    assert any(r == "name_collision" for _, r in reasons)


def test_read_rejects_a_term_that_is_not_nfc(tmp_path: Path) -> None:
    nfd = unicodedata.normalize("NFD", "がぎ")
    make_store(tmp_path, {"c": "C"}, [("c", gs.term_filename("がぎ"), body(nfd))])
    items = read_items(tmp_path)
    assert items[0]["reason"] == "invalid_file" and "NFC" in items[0]["detail"]


def test_read_rejects_terms_without_a_context_and_bad_files(tmp_path: Path) -> None:
    make_store(tmp_path, {"c": "C"}, [("ghost", "a.json", body("a")), ("c", "n.json", "[]"), ("c", "e.json", body("e", ""))])
    items = read_items(tmp_path)
    assert {i["reason"] for i in items} == {"invalid_file"}
    assert len(items) == 3
    assert any("対応するコンテキストが無い" in i["detail"] for i in items)


def test_read_collects_every_stop_condition_into_one_error(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "API.json", body("API")), ("c", "api.json", body("api"))])
    (base / "terms" / "link").symlink_to(tmp_path)
    with pytest.raises(gs.StoreError) as err:
        gs.read(tmp_path, SRC)
    assert err.value.reason == "mixed"
    assert {i["reason"] for i in err.value.items} == {"outside_repo", "duplicate"}


def test_read_skips_temporary_files(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "a.json", body("a"))])
    (base / "terms" / "c" / f".tmp-1-{'a' * 32}.tmp").write_text("{", encoding="utf-8")
    assert len(gs.read(tmp_path, SRC)["terms"]) == 1


@pytest.mark.skipif(os.name == "nt", reason="NFD の名前を別の名前として持てるのは POSIX だけ")
def test_read_accepts_a_file_stored_under_an_nfd_name(tmp_path: Path) -> None:
    name = gs.term_filename("がぎ")
    make_store(tmp_path, {"c": "C"}, [("c", unicodedata.normalize("NFD", name), body("がぎ"))])
    assert [t["term"] for t in gs.read(tmp_path, SRC)["terms"]] == ["がぎ"]


def test_format_term_is_fixed_in_shape() -> None:
    text = gs.format_term({"context": "c", "meaning": "m", "term": "t", "z_extra": 1, "code": ["a", "b"], "source": "s"})
    assert text == '{\n  "term": "t",\n  "meaning": "m",\n  "source": "s",\n  "code": ["a", "b"],\n  "z_extra": 1\n}\n'


def test_build_tree_matches_format_term_and_includes_the_readme() -> None:
    g = {"contexts": [{"id": "c", "name": "C", "meaning": "m"}], "terms": [{"context": "c", "term": "a/b", "meaning": "m"}]}
    tree = gs.build_tree(g)
    assert tree["README.md"] == gs.readme_text()
    assert tree["contexts/c.json"] == '{\n  "name": "C",\n  "meaning": "m"\n}\n'
    assert tree["terms/c/a%2Fb.json"] == gs.format_term(g["terms"][0])
    assert gs.readme_text().splitlines()[0] == gs.README_MARK


def test_build_tree_collects_every_violation() -> None:
    g = {
        "contexts": [{"id": "Bad", "name": "x"}, {"id": "c", "name": "C"}],
        "terms": [
            {"context": "c", "term": "API", "meaning": "m"},
            {"context": "c", "term": "api", "meaning": "m"},
            {"context": "c", "term": "x" * 300, "meaning": "m"},
            {"context": "none", "term": "t", "meaning": "m"},
        ],
    }
    with pytest.raises(gs.StoreError) as err:
        gs.build_tree(g)
    assert {i["reason"] for i in err.value.items} == {"invalid_context_id", "duplicate", "name_too_long"}


def term(t: str, meaning: str = "意味", ctx: str = "c", **more: object) -> dict:
    return {"context": ctx, "term": t, "meaning": meaning, **more}


def test_write_terms_adds_and_updates_a_term_without_counting_itself(tmp_path: Path) -> None:
    make_store(tmp_path, {"c": "C"}, [("c", "a.json", body("a"))])
    paths = gs.write_terms(tmp_path, SRC, [term("a", "直した", extra=1), term("b")])
    assert paths == ["docs/glossary/terms/c/a.json", "docs/glossary/terms/c/b.json"]
    g = gs.read(tmp_path, SRC)
    assert [(t["term"], t["meaning"]) for t in g["terms"]] == [("a", "直した"), ("b", "意味")]
    assert g["terms"][0]["extra"] == 1


def test_write_terms_handles_a_255_byte_name(tmp_path: Path) -> None:
    make_store(tmp_path, {"c": "C"})
    long_term = "あ" * 83 + "x"  # 83*3 + 1 + 5 = 255 バイト
    assert len(gs.term_filename(long_term).encode()) == 255
    gs.write_terms(tmp_path, SRC, [term(long_term)])
    gs.write_terms(tmp_path, SRC, [term(long_term, "直した")])
    assert [t["meaning"] for t in gs.read(tmp_path, SRC)["terms"]] == ["直した"]


@pytest.mark.skipif(os.name == "nt", reason="NFD の名前を別の名前として持てるのは POSIX だけ")
def test_write_terms_rewrites_an_nfd_named_file_in_place(tmp_path: Path) -> None:
    nfd_name = unicodedata.normalize("NFD", gs.term_filename("がぎ"))
    base = make_store(tmp_path, {"c": "C"}, [("c", nfd_name, body("がぎ"))])
    paths = gs.write_terms(tmp_path, SRC, [term("がぎ", "直した")])
    assert paths == [f"docs/glossary/terms/c/{nfd_name}"]
    assert len(list((base / "terms" / "c").iterdir())) == 1
    assert json.loads((base / "terms" / "c" / nfd_name).read_text(encoding="utf-8"))["meaning"] == "直した"


def test_write_terms_stops_on_a_case_only_difference_without_touching_the_file(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "api.json", body("api"))])
    before = (base / "terms" / "c" / "api.json").read_text(encoding="utf-8")
    with pytest.raises(gs.StoreError) as err:
        gs.write_terms(tmp_path, SRC, [term("API")])
    assert err.value.items[0]["reason"] == "duplicate"
    assert (base / "terms" / "c" / "api.json").read_text(encoding="utf-8") == before
    assert [p.name for p in (base / "terms" / "c").iterdir()] == ["api.json"]


def test_write_terms_stops_when_the_batch_overlaps_itself_or_the_context_is_missing(tmp_path: Path) -> None:
    make_store(tmp_path, {"c": "C"})
    with pytest.raises(gs.StoreError):
        gs.write_terms(tmp_path, SRC, [term("x"), term("X")])
    with pytest.raises(gs.StoreError) as err:
        gs.write_terms(tmp_path, SRC, [term("x", ctx="none")])
    assert err.value.items[0]["reason"] == "invalid_file"
    assert not (tmp_path / SRC / "terms").exists()


def test_write_terms_reads_each_directory_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_store(tmp_path, {"c": "C"}, [("c", "z.json", body("z"))])
    calls = []
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda p: (calls.append(p), real(p))[1])
    gs.write_terms(tmp_path, SRC, [term("a"), term("b"), term("c")])
    assert len([p for p in calls if Path(p).is_relative_to(tmp_path / SRC)]) == 1


def test_write_terms_leaves_nothing_when_a_later_file_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = make_store(tmp_path, {"c": "C"})
    real = os.fdopen
    count = []

    def flaky(fd, *a, **k):
        count.append(1)
        if len(count) == 2:
            os.close(fd)
            raise OSError("disk full")
        return real(fd, *a, **k)

    monkeypatch.setattr(os, "fdopen", flaky)
    with pytest.raises(OSError):
        gs.write_terms(tmp_path, SRC, [term("a"), term("b")])
    monkeypatch.undo()
    assert not list((base / "terms" / "c").iterdir())
    assert gs.read(tmp_path, SRC)["terms"] == []


def test_tree_digest_counts_only_the_store_files(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "a.json", body("a"))])
    first = gs.tree_digest(tmp_path, SRC)
    (base / "glossary.json").write_text("{}", encoding="utf-8")
    (base / "c.md").write_text("old", encoding="utf-8")
    assert gs.tree_digest(tmp_path, SRC) == first
    (base / "terms" / "c" / "a.json").write_text(body("a", "別"), encoding="utf-8")
    assert gs.tree_digest(tmp_path, SRC) != first


# ---- レビューで足した確かめ（リンク・壊れた構造） ------------------------------------------------


def test_tree_digest_never_reads_through_a_link(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "a.json", body("a"))])
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.json").write_text("secret", encoding="utf-8")
    (base / "README.md").unlink()
    (base / "README.md").symlink_to(outside / "x.json")
    (base / "contexts" / "x.json").symlink_to(outside / "x.json")
    (base / "terms" / "d").symlink_to(outside)
    (base / "terms" / "c" / "x.json").symlink_to(outside / "x.json")
    with pytest.raises(gs.StoreError) as err:
        gs.tree_digest(tmp_path, SRC)
    assert {i["path"].removeprefix(SRC + "/") for i in err.value.items} == {
        "README.md",
        "contexts/x.json",
        "terms/d",
        "terms/c/x.json",
    }
    assert err.value.reason == "outside_repo"


def test_read_reports_a_linked_readme_together_with_the_other_items(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "bad.json", "[]")])
    (base / "README.md").rename(tmp_path / "elsewhere.md")
    (base / "README.md").symlink_to(tmp_path / "elsewhere.md")
    assert [i["reason"] for i in read_items(tmp_path)] == ["outside_repo", "invalid_file"]


@pytest.mark.parametrize(("tag", "link"), [(0xA0000003, True), (0x9000001A, False), (0, False)])
def test_is_link_finds_a_windows_junction_but_not_a_cloud_file(monkeypatch: pytest.MonkeyPatch, tag: int, link: bool) -> None:
    monkeypatch.setattr(gs, "sys", SimpleNamespace(platform="win32"))
    entry = SimpleNamespace(is_symlink=lambda: False, stat=lambda follow_symlinks: SimpleNamespace(st_reparse_tag=tag))
    assert gs._is_link(entry) is link


@pytest.mark.parametrize("stale", ["other", ["x"], None])
def test_read_takes_the_context_id_only_from_the_file_name(tmp_path: Path, stale: object) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "a.json", body("a"))])
    (base / "contexts" / "c.json").write_text(json.dumps({"id": stale, "name": "C"}), encoding="utf-8")
    g = gs.read(tmp_path, SRC)
    assert g["contexts"] == [{"id": "c", "name": "C"}] and len(g["terms"]) == 1


def test_read_reports_a_file_in_place_of_a_directory_and_goes_on(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"Bad": "x"})
    (base / "terms").write_text("", encoding="utf-8")
    assert {i.get("path", i.get("context")): i["reason"] for i in read_items(tmp_path)} == {
        "Bad": "invalid_context_id",
        f"{SRC}/terms": "invalid_file",
    }


def test_read_reports_an_unreadable_directory_and_goes_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_store(tmp_path, {"c": "C", "d": "D"}, [("c", "a.json", body("a")), ("d", "bad.json", "[]")])
    real = os.scandir

    def scandir(path):
        if Path(path).parts[-2:] == ("terms", "c"):
            raise PermissionError(13, "denied")
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert [i["path"] for i in read_items(tmp_path)] == [f"{SRC}/terms/c", f"{SRC}/terms/d/bad.json"]


def test_read_reports_a_term_with_a_lone_surrogate_and_goes_on(tmp_path: Path) -> None:
    make_store(tmp_path, {"c": "C"}, [("c", "a.json", '{"term": "\\ud800", "meaning": "m"}'), ("c", "b.json", "[]")])
    items = read_items(tmp_path)
    assert [(i["path"].rsplit("/", 1)[1], i["reason"]) for i in items] == [("a.json", "invalid_file"), ("b.json", "invalid_file")]
    json.dumps(items, ensure_ascii=False).encode("utf-8")  # 出力できる


def test_write_terms_rejects_a_linked_term_file(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "b.json", body("b"))])
    outside = tmp_path / "outside.json"
    outside.write_text("secret", encoding="utf-8")
    link = base / "terms" / "c" / "a.json"
    link.symlink_to(outside)
    with pytest.raises(gs.StoreError) as err:
        gs.write_terms(tmp_path, SRC, [term("a")])
    assert err.value.reason == "outside_repo"
    assert link.is_symlink() and outside.read_text(encoding="utf-8") == "secret"


def test_write_terms_does_not_choose_between_nfc_and_nfd_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    nfc = gs.term_filename("がぎ")
    make_store(tmp_path, {"c": "C"}, [("c", nfc, body("がぎ"))])
    both = [SimpleNamespace(name=nfc), SimpleNamespace(name=unicodedata.normalize("NFD", nfc))]
    monkeypatch.setattr(gs, "_listdir", lambda d: both)
    with pytest.raises(gs.StoreError) as err:
        gs.write_terms(tmp_path, SRC, [term("がぎ", "直した")])
    assert err.value.items == [{"context": "c", "term": "がぎ", "reason": "duplicate"}]


def test_safe_path_rejects_a_junction_inside_the_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "terms" / "c").mkdir(parents=True)
    monkeypatch.setattr(gs, "_is_link", lambda path: path.name == "c")
    with pytest.raises(gs.StoreError) as err:
        gs.safe_path(tmp_path, "terms/c/a.json")
    assert err.value.reason == "outside_repo"


def test_tree_digest_ignores_links_that_are_not_part_of_the_glossary(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "a.json", body("a"))])
    before = gs.tree_digest(tmp_path, SRC)
    for rel in ("contexts/note.md", "terms/Notes.md", "terms/c/note.md"):
        (base / rel).symlink_to(tmp_path / "anywhere")
    assert gs.tree_digest(tmp_path, SRC) == before


@pytest.mark.parametrize("rel", ["terms/c/a.json", "terms/c"])
def test_tree_digest_stops_when_a_path_becomes_a_link_after_the_listing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rel: str) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "a.json", body("a"))])
    real = gs.read_dir_beneath

    def swap(root: Path, rel_dir: str, names: list[str]) -> list[bytes]:
        if not (base / rel).is_symlink():
            (base / rel).rename(tmp_path / "moved")
            (base / rel).symlink_to(tmp_path / "moved")
        return real(root, rel_dir, names)

    monkeypatch.setattr(gs, "read_dir_beneath", swap)
    with pytest.raises(gs.StoreError) as err:
        gs.tree_digest(tmp_path, SRC)
    assert err.value.reason == "outside_repo"


def test_scan_keeps_the_other_entries_when_one_cannot_be_examined(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_store(tmp_path, {"a": "A", "b": "B", "c": "C"})
    real = gs._is_link

    def is_link(entry) -> bool:
        if entry.name == "b.json":
            raise PermissionError(13, "denied")
        return real(entry)

    monkeypatch.setattr(gs, "_is_link", is_link)
    items: list[dict] = []
    assert [name for name, _ in gs._scan_entries(tmp_path, f"{SRC}/contexts", items)] == ["a.json", "c.json"]
    assert [i["path"] for i in items] == [f"{SRC}/contexts/b.json"]


def test_is_link_is_false_for_a_windows_entry_that_has_vanished(monkeypatch: pytest.MonkeyPatch) -> None:
    def gone(follow_symlinks: bool) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(gs, "sys", SimpleNamespace(platform="win32"))
    assert gs._is_link(SimpleNamespace(is_symlink=lambda: False, stat=gone)) is False
