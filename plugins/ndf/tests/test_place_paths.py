"""保存先の表から相対パスを引く下の層のモジュール（`ndf.place_paths`）。hook から読めることは `domains/hooks/test_imports.py` が縛る。"""

from __future__ import annotations

import pytest

from ndf import contracts, place_paths
from ndf.contracts import facts
from ndf.core import places


def test_rel_is_the_path_column_of_every_location():
    for name in facts.ids("locations"):
        assert place_paths.rel(name) == facts.value("locations", name, "path")
        assert places.relpath(name) == place_paths.rel(name)


def test_file_rel_joins_the_location_and_the_file_for_every_file():
    for row in facts.ids("ndf-files"):
        found = facts.row("ndf-files", row)
        expected = f"{facts.value('locations', found['location'], 'path')}/{found['path']}"
        assert place_paths.file_rel(row) == expected
        assert places.file_relpath(row) == expected


@pytest.mark.parametrize("call", [place_paths.rel, place_paths.file_rel])
def test_unknown_row_is_refused(call):
    with pytest.raises(place_paths.UnknownPlace):
        call("no-such-row")


def test_contracts_dir_is_the_default_of_the_contract_reader():
    assert contracts.DEFAULT_DIR == place_paths.CONTRACTS_DIR

