"""設定のコントラクトのページの「スコープを持つキー」の表（#6627）: 設定のスキーマの注釈 `x-ndf` から作り、スキーマと食い違えば落とす。

ページを読むだけのテストは、1 回だけ組んだ実物の規約のモデル（`real_model`）を共有する。スキーマを変えるテストは、
プラグインの規約の入力と生成物を一時の保存先へ写して使う（`copy`）。どちらも実物を書き換えない。
"""

from __future__ import annotations

from ndf import contracts
from ndf.checks import spec_docs, spec_model, spec_render
from ndf.core import settings

PAGE = "docs/contracts/ndf-settings.md"
SCHEMA = "contracts/schemas/ndf-settings/scoped-settings.schema.json"


def _section(page: str, path: str) -> str:
    """ページの `.ndf/<path>` のセクション。"""
    start = page.index(f"## `.ndf/{path}`")
    end = page.find("\n## ", start + 1)
    return page[start : end if end >= 0 else len(page)]


def _row(section: str, key: str) -> list[str]:
    line = next(line for line in section.splitlines() if line.startswith(f"| `{key}`"))
    return [cell.strip() for cell in line.strip("|").split(" | ")]


def _page(model) -> str:
    return spec_render.render(model)[f"{spec_model.PAGES_DIR}/ndf-settings.md"]


def test_each_scoped_key_row_shows_the_default_scopes_merge_applies_and_description_of_the_schema(real_model):
    shared = _section(_page(real_model), "settings.json")
    assert _row(shared, "queue.discover_interval_seconds") == [
        "`queue.discover_interval_seconds`（秒）",
        "`604800`",
        "所有PC・リポジトリ",
        "上書き",
        "すぐ",
        "前回の課題発見からこの秒がたったら、ndf supervisor が課題発見を呼ぶ（起票の無かった回の後に延ばす最短の間隔の上限も兼ねる）",
    ]
    assert _row(shared, "relay.context_limit")[1:5] == ["`450000`", "ユーザー・所有PC・リポジトリ・個人設定・起動ごと", "小さい方", "すぐ"]
    assert _row(shared, "verify.environments")[3] == "下のキーごとに重ねる（`deep`）"
    assert _row(shared, "queue.priority")[1:3] == ["—", "個人設定"]
    worktree = _section(_page(real_model), "worktree.json")
    assert _row(worktree, "worktree.disk.free_floor_gib")[2:5] == ["所有PC・リポジトリ", "大きい方", "すぐ"]


def test_siblings_of_the_same_definition_are_one_row_and_the_names_are_listed_below(real_model):
    shared = _section(_page(real_model), "settings.json")
    assert _row(shared, "run.steps.<ai_step>.model")[2] == "ユーザー・所有PC・リポジトリ・個人設定"
    assert _row(shared, "run.steps.<plain_step>.seconds")[1] == "`workflow/run#steps.<plain_step>.seconds` の値"
    assert "| `run.steps.build." not in shared
    assert "- `<plain_step>` は `run.steps` の `check`・`check_docs`・`preview`・`pr`・`verify`・`approve_merge`・`merge`" in shared


def test_files_without_scoped_keys_and_untracked_files_have_no_table(real_model):
    page = _page(real_model)
    for path in ("ask.json", "settings.local.json", "worktree.local.json"):
        assert "スコープを持つキー" not in _section(page, path)


def test_changing_the_scopes_in_the_schema_is_caught_on_the_page_and_write_spec_follows(copy):
    """スキーマのスコープを変えて表を直さなければ `ndf check` が落とし、`--write-spec` で表がスキーマに合う。"""
    copy.edit_json(SCHEMA, lambda d: d["properties"]["queue"]["properties"]["discover_below"]["x-ndf"].update(scopes=["pc"]))
    assert [f.path.rsplit("/", 1)[-1] for f in copy.findings() if f.rule == spec_docs.DOCS] == ["ndf-settings.md"]
    assert copy.findings(write_spec=True) == []
    written = copy.path(PAGE).read_text(encoding="utf-8")
    assert _row(_section(written, "settings.json"), "queue.discover_below")[2] == "所有PC"


def test_the_unwritten_merge_and_applies_on_the_page_are_the_ones_that_ndf_settings_uses():
    """表が注釈に書かないキーへ出す重ね方と効く時点（`ndf settings schema` の結果の形の既定）は、値を解く側の既定と同じ。"""
    shape = contracts.load_schema(spec_render.SETTINGS_RESULT)["$defs"]["definition"]["properties"]
    assert (shape["merge"]["default"], shape["applies"]["default"]) == (settings.Rules().merge, settings.Rules().applies)
