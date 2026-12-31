"""所有者だけが読める追記だけの記録（`private_rows`）の読み書き。"""

from __future__ import annotations

from pathlib import Path

from ndf.adapters import private_rows


def test_a_torn_end_is_closed_and_broken_lines_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "rows.jsonl"
    private_rows.write_row(path, {"n": 1})
    with path.open("ab") as f:
        f.write(b'broken\n{"n": 2}')  # 最後の行は、JSON を書き終えたが改行の前で中断した追記
    assert private_rows.whole_rows(path) == [{"n": 1}]
    private_rows.write_row(path, {"n": 3})
    assert private_rows.whole_rows(path) == [{"n": 1}, {"n": 3}]


def test_rows_are_read_on_from_the_returned_position(tmp_path: Path) -> None:
    path = tmp_path / "rows.jsonl"
    private_rows.write_row(path, {"n": 1})
    _, offset = private_rows.rows_from(path, 0)
    private_rows.write_row(path, {"n": 2})
    assert private_rows.rows_from(path, offset) == ([{"n": 2}], path.stat().st_size)


def test_a_missing_or_shared_or_unreadable_file_reads_as_empty(tmp_path: Path) -> None:
    shared = tmp_path / "shared.jsonl"
    private_rows.write_row(shared, {"n": 1})
    shared.chmod(0o644)
    for path in (tmp_path / "missing.jsonl", shared, tmp_path):  # ディレクトリは開けない
        assert private_rows.rows_from(path, 7) == ([], 7)
