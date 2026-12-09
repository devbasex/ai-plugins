"""画面モックの判定（`ndf.domains.records.screen_mock_rules`。#5459 の詳細設計の「画面モックの判定」）。

判定は文字列だけを受け、git と GitHub を使わない。
"""

from __future__ import annotations

import json

import pytest

from ndf.domains.records import screen_mock_rules as sm

# 今の `.ndf/design.json` の形（代表のリポジトリの設定だけ。画面モックの検査は無効）
CURRENT = {
    "version": 1,
    "representative_repos": {
        "kinds": ["Web サービス", "モバイルアプリ", "業務文書だけ"],
        "paths": ["plugins/ndf/**", ".claude-plugin/marketplace.json"],
        "redline": "P2",
    },
}


# --- settings_of ---------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [None, json.dumps(CURRENT, ensure_ascii=False)])
def test_settings_of_is_none_without_the_file_or_the_screen_mock_key(text):
    assert sm.settings_of(text) is None


def test_settings_of_returns_the_patterns_in_the_written_order():
    doc = {**CURRENT, "screen_mock": {"paths": ["src/pages/**/*", "src/**/*.vue"]}}

    assert sm.settings_of(json.dumps(doc)) == ("src/pages/**/*", "src/**/*.vue")


@pytest.mark.parametrize(
    "text",
    [
        "{",
        '{"version": 1, "version": 1}',
        json.dumps({"version": 1, "screen_mock": {}}),
        json.dumps({"version": 1, "screen_mock": {"paths": []}}),
        json.dumps({"version": 1, "screen_mock": {"paths": ["src/**", 1]}}),
        json.dumps({"version": 1, "screen_mock": {"paths": [""]}}),
        json.dumps({"version": 1, "screen_mock": {"paths": ["src/**"], "other": True}}),
        json.dumps({"version": 1, "screen_mock": ["src/**"]}),
    ],
)
def test_settings_of_refuses_an_unreadable_or_misshaped_setting(text):
    with pytest.raises(sm.MockError, match=r"\.ndf/design\.json"):
        sm.settings_of(text)
