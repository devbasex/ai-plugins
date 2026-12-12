"""用語集のストアの名前とパスの規則（#2884）。語からファイル名を導き、同じ語・同じパスを見分け、パスの安全を確かめる。"""

from __future__ import annotations

import os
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
