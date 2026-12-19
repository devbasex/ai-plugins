"""規則 tool-pins: NDF が一時実行するツールのバージョンの固定を違反にする（#6507 の受け入れ条件 3）。"""

from __future__ import annotations

import pytest

from ndf.checks import run, tool_pins


def _check(plugin, rules):
    return tool_pins.check(plugin.scope(), rules)


def test_registered_as_a_rule_over_the_collected_files():
    assert run.SELECTED_RULES[tool_pins.RULE] is tool_pins.check


@pytest.mark.parametrize(
    "line",
    [
        "npx -y jscpd@4.3.0 src --min-lines 8",
        "npx --yes @scope/tool@1.2.0 run",
        'npx --yes --package "renovate@44.239.1" -- renovate-config-validator',
        "uvx --from lizard==1.24.0 lizard --csv src",
        "uvx vulture==2.14 --min-confidence 60 .",
        "uv tool run ruff@0.16.9 check",
    ],
)
def test_a_pinned_tool_run_is_a_finding(plugin, rules, where, line):
    plugin.write("skills/x/SKILL.md", f"# x\n\n```bash\n{line}\n```\n")
    assert where(_check(plugin, rules)) == [("SKILL.md", 4)]


@pytest.mark.parametrize(
    "line",
    [
        "npx -y jscpd src --min-lines 8",
        "uvx lizard --csv src",
        "uvx --offline lizard --csv src",
        "uvx --from pylint symilar -d 8 src/*.py",
        "uvx ruff check --select C901,PLR0911 src/",
        "uv tool install ruff",
    ],
)
def test_a_tool_run_on_the_latest_is_not_a_finding(plugin, rules, line):
    plugin.write("skills/x/SKILL.md", f"# x\n\n```bash\n{line}\n```\n")
    assert _check(plugin, rules) == []


def test_pins_in_code_are_findings_and_exempt_files_are_not(plugin, rules, where):
    plugin.write("src/ndf/m.py", '"""m"""\n\nHEAD = ["npx", "-y", "x"]\nLINE = "npx -y jscpd@4.3.0 ."\n')
    plugin.write("tests/checks/test_tool_pins.py", '"""t"""\n\nLINE = "npx -y jscpd@4.3.0 ."\n')
    assert where(_check(plugin, rules)) == [("m.py", 4)]
