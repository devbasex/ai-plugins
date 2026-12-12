"""用語集のストアの名前とパスの規則（#2884）。語からファイル名を導き、同じ語・同じパスを見分け、パスの安全を確かめる。"""

from __future__ import annotations

import json
import os
import sys
import unicodedata
from pathlib import Path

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
    (base / "terms" / "c" / ".tmp-1-abcdef01.tmp").write_text("{", encoding="utf-8")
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
    assert len(calls) == 1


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


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_replace_files_keeps_the_mode_of_an_existing_file_and_follows_umask_for_a_new_one(tmp_path: Path) -> None:
    old = tmp_path / "old.json"
    old.write_text("x", encoding="utf-8")
    old.chmod(0o640)
    new = tmp_path / "new.json"
    previous = os.umask(0o027)
    try:
        gs.replace_files([(old, "a"), (new, "b")])
    finally:
        os.umask(previous)
    assert stat_mode(old) == 0o640
    assert stat_mode(new) == 0o640  # 0o666 & ~0o027
    assert old.read_text(encoding="utf-8") == "a"
    assert [p.name for p in tmp_path.iterdir() if gs.is_temp(p.name)] == []


def stat_mode(path: Path) -> int:
    return os.stat(path).st_mode & 0o7777


@pytest.mark.skipif(os.name == "nt", reason="POSIX のモードビット")
def test_replace_files_private_writes_only_for_the_owner(tmp_path: Path) -> None:
    target = tmp_path / "log.json"
    target.write_text("x", encoding="utf-8")
    target.chmod(0o644)
    gs.replace_files([(target, "a")], private=True)
    assert stat_mode(target) == 0o600


@pytest.mark.skipif(os.name == "nt" or len(os.getgroups()) < 2, reason="別のグループへ属している利用者だけ")
def test_replace_files_keeps_the_group_of_an_existing_file(tmp_path: Path) -> None:
    target = tmp_path / "f.json"
    target.write_text("x", encoding="utf-8")
    other = next(g for g in os.getgroups() if g != os.stat(target).st_gid)
    os.chown(target, -1, other)
    gs.replace_files([(target, "a")])
    assert os.stat(target).st_gid == other


def test_replace_files_copies_access_before_the_body_is_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "f.json"
    target.write_text("x", encoding="utf-8")
    seen = []

    def fake(src: Path, dst: Path) -> None:
        seen.append((src, dst.stat().st_size))

    monkeypatch.setattr(gs, "_copy_access", fake)
    gs.replace_files([(target, "body")])
    assert seen == [(target, 0)]


def test_replace_files_does_not_copy_access_for_a_new_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gs, "_copy_access", lambda s, d: pytest.fail("呼ばない"))
    gs.replace_files([(tmp_path / "new.json", "a")])


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="Linux の ACL")
def test_copy_access_linux_copies_the_acl_bytes_or_removes_the_inherited_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.write_text("", encoding="utf-8")
    dst.write_text("", encoding="utf-8")
    acls: dict[str, bytes] = {}
    removed = []

    def getx(p, name):
        if str(p) not in acls:
            raise OSError(61, "no data")
        return acls[str(p)]

    monkeypatch.setattr(os, "getxattr", getx, raising=False)
    monkeypatch.setattr(os, "setxattr", lambda p, n, v: acls.__setitem__(str(p), v), raising=False)
    monkeypatch.setattr(os, "removexattr", lambda p, n: (removed.append(str(p)), acls.pop(str(p)))[0], raising=False)
    acls[str(src)] = b"ACL-BYTES"
    gs._copy_access(src, dst)
    assert acls[str(dst)] == b"ACL-BYTES" and not removed
    del acls[str(src)]  # 元に ACL が無く、一時ファイルには引き継いだ ACL がある
    gs._copy_access(src, dst)
    assert removed == [str(dst)] and str(dst) not in acls


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="Linux の ACL")
def test_copy_access_linux_stops_when_the_acl_cannot_be_matched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.write_text("", encoding="utf-8")
    dst.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        os, "getxattr", lambda p, n: b"A" if str(p) == str(src) else (_ for _ in ()).throw(OSError(61, "no data")), raising=False
    )
    monkeypatch.setattr(os, "setxattr", lambda p, n, v: None, raising=False)  # 写したつもりで写っていない
    with pytest.raises(OSError):
        gs._copy_access(src, dst)


def two_files(tmp_path: Path) -> tuple[Path, Path]:
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text("a0", encoding="utf-8")
    b.write_text("b0", encoding="utf-8")
    return a, b


def no_temps(tmp_path: Path) -> bool:
    return not [p for p in tmp_path.iterdir() if gs.is_temp(p.name)]


@pytest.mark.parametrize("failing", ["copy_access", "chown"])
def test_replace_files_changes_nothing_when_the_access_cannot_be_matched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    a, b = two_files(tmp_path)
    calls = []

    def fail_second(*args):
        calls.append(1)
        if len(calls) == 2:
            raise OSError(1, "cannot")

    if failing == "copy_access":
        monkeypatch.setattr(gs, "_copy_access", fail_second)
    else:
        monkeypatch.setattr(os, "chown", fail_second, raising=False)
        monkeypatch.setattr(gs, "_copy_access", lambda s, d: None)
        real_stat = os.stat
        monkeypatch.setattr(
            os,
            "stat",
            lambda p, *a, **k: (
                os.stat_result((*real_stat(p, *a, **k)[:4], 99999, 99999, *real_stat(p, *a, **k)[6:]))
                if str(p).endswith(".tmp")
                else real_stat(p, *a, **k)
            ),
        )
    with pytest.raises(OSError):
        gs.replace_files([(a, "a1"), (b, "b1")])
    assert (a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8")) == ("a0", "b0")
    assert no_temps(tmp_path)


def test_replace_files_reports_the_failed_rename_and_keeps_the_renamed_ones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = two_files(tmp_path)
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda s, d: real(s, d) if Path(d) == a else (_ for _ in ()).throw(PermissionError("busy")))
    with pytest.raises(gs.ReplaceError) as err:
        gs.replace_files([(a, "a1"), (b, "b1")])
    assert (err.value.replaced, err.value.failed) == ([a], b)
    assert (a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8")) == ("a1", "b0")
    assert no_temps(tmp_path)


def test_replace_files_stops_when_the_target_changed_after_the_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib

    a, b = two_files(tmp_path)
    digest = lambda t: hashlib.sha256(t.encode()).hexdigest()  # noqa: E731
    real = os.replace

    def replace(s, d):
        real(s, d)
        if Path(d) == a:
            b.write_text("edited", encoding="utf-8")

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(gs.ReplaceError) as err:
        gs.replace_files([(a, "a1"), (b, "b1")], expected={a: digest("a0"), b: digest("b0")})
    assert err.value.changed and err.value.failed == b and err.value.replaced == [a]
    assert b.read_text(encoding="utf-8") == "edited"
    assert no_temps(tmp_path)


def test_make_private_on_windows_is_called_before_the_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(gs, "_make_private_windows", lambda p: seen.append(p.stat().st_size))
    gs.replace_files([(tmp_path / "log.json", "body")], private=True)
    assert seen == [0]


def test_make_private_stops_when_it_cannot_be_done(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(path: Path) -> None:
        raise OSError(5, "denied")

    monkeypatch.setattr(gs, "_make_private", fail)
    with pytest.raises(OSError):
        gs.replace_files([(tmp_path / "log.json", "body")], private=True)
    assert list(tmp_path.iterdir()) == []


def test_is_temp_matches_only_the_name_replace_files_makes() -> None:
    assert gs.is_temp(".tmp-1234567-0123abcd.tmp")
    assert not gs.is_temp("a.tmp") and not gs.is_temp(".tmp-1-XYZ.tmp") and not gs.is_temp("x.json")
    assert len(".tmp-1234567-0123abcd.tmp") == 25


def test_sweep_temps_removes_only_the_files_of_dead_processes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    states = {111: "dead", 222: "alive", 333: "unknown", os.getpid(): "dead"}
    monkeypatch.setattr(gs, "_pid_state", lambda pid: states[pid])
    names = [f".tmp-{pid}-0123abcd.tmp" for pid in states] + ["keep.json", ".tmp-111-zz.tmp"]
    for n in names:
        (tmp_path / n).write_text("", encoding="utf-8")
    gs.sweep_temps(names, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(n for n in names if not n.startswith(".tmp-111-0"))


class FakeKernel32:
    def __init__(self, handle: int, exit_code: int = 259) -> None:
        self.handle, self.exit_code, self.closed = handle, exit_code, False

    def OpenProcess(self, access: int, inherit: bool, pid: int) -> int:  # noqa: N802
        return self.handle

    def GetExitCodeProcess(self, handle: int, ref: object) -> int:  # noqa: N802
        ref._obj.value = self.exit_code  # type: ignore[attr-defined]
        return 1

    def CloseHandle(self, handle: int) -> None:  # noqa: N802
        self.closed = True


@pytest.mark.parametrize(
    ("handle", "error", "code", "state"),
    [(0, 87, 0, "dead"), (0, 5, 0, "unknown"), (7, 0, 259, "alive"), (7, 0, 0, "dead")],
)
def test_pid_state_on_windows_reads_the_exit_code_and_never_uses_os_kill(
    monkeypatch: pytest.MonkeyPatch, handle: int, error: int, code: int, state: str
) -> None:
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("os.kill を使わない"))
    k32 = FakeKernel32(handle, code)
    assert gs._pid_state_windows(4321, k32, lambda: error) == state
    assert k32.closed == bool(handle)


def test_pid_state_takes_the_windows_route_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(gs, "_pid_state_windows", lambda pid: "dead")
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("os.kill を使わない"))
    assert gs._pid_state(1) == "dead"


def test_pid_state_on_posix_distinguishes_dead_and_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    assert gs._pid_state(os.getpid()) == "alive"

    def kill(pid: int, sig: int) -> None:
        raise {1: ProcessLookupError, 2: PermissionError}[pid]()

    monkeypatch.setattr(os, "kill", kill)
    assert (gs._pid_state(1), gs._pid_state(2)) == ("dead", "alive")


def test_tree_digest_counts_only_the_store_files(tmp_path: Path) -> None:
    base = make_store(tmp_path, {"c": "C"}, [("c", "a.json", body("a"))])
    first = gs.tree_digest(tmp_path, SRC)
    (base / "glossary.json").write_text("{}", encoding="utf-8")
    (base / "c.md").write_text("old", encoding="utf-8")
    assert gs.tree_digest(tmp_path, SRC) == first
    (base / "terms" / "c" / "a.json").write_text(body("a", "別"), encoding="utf-8")
    assert gs.tree_digest(tmp_path, SRC) != first
