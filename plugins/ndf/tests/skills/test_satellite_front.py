"""フロントの操作の部品（`skills/satellite/assets/front.mjs`）の `look` の出力を、node で読んで確かめる。"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from ndf import identity

FRONT = identity.ROOT / "skills" / "satellite" / "assets" / "front.mjs"
AT = "https://front.example/me"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無い")

# 画面の量（文字の数, 操作できるものの数）
SIZES = {"at_limits": (4000, 80), "text_over": (9200, 80), "controls_over": (4000, 130), "both_over": (4001, 81)}

PROGRAM = """
import { readFileSync } from "node:fs";
const { lookOutput } = await import(process.argv[1]);
const [at, screens] = JSON.parse(readFileSync(0, "utf8"));
console.log(JSON.stringify(screens.map(([text, controls]) => lookOutput(at, text, controls))));
"""


def screen(text: int, controls: int) -> tuple[str, list[str]]:
    return "あ" * text, [f"button: {n}" for n in range(controls)]


@pytest.fixture(scope="module")
def outputs() -> dict[str, list[str]]:
    """画面ごとの `look` の出力の行。node の起動は 1 回にまとめる。"""
    screens = json.dumps([AT, [screen(*size) for size in SIZES.values()]])
    done = subprocess.run(
        [str(NODE), "--input-type=module", "-e", PROGRAM, FRONT.as_uri()],
        input=screens,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return {name: output.split("\n") for name, output in zip(SIZES, json.loads(done.stdout), strict=True)}


def body(text: int, controls: int) -> list[str]:
    shown, names = screen(text, controls)
    return [shown, "--- 操作できるもの", *names]


def test_look_at_the_limits_prints_no_notice(outputs: dict[str, list[str]]) -> None:
    assert outputs["at_limits"] == [f"===== {AT}", *body(4000, 80)]


@pytest.mark.parametrize(
    ("name", "amounts", "absent"),
    [
        ("text_over", ["文字 9,200 のうち 4,000 まで"], "操作できるもの"),
        ("controls_over", ["操作できるもの 130 のうち 80 まで"], "文字"),
        ("both_over", ["文字 4,001 のうち 4,000 まで", "操作できるもの 81 のうち 80 まで"], None),
    ],
)
def test_look_over_a_limit_tells_the_amounts_and_how_to_read_on_in_one_line(
    outputs: dict[str, list[str]], name: str, amounts: list[str], absent: str | None
) -> None:
    head, notice, *rest = outputs[name]
    assert head == f"===== {AT}"
    assert rest == body(4000, 80)
    for part in [*amounts, "text(範囲)", "controls(範囲)"]:
        assert part in notice
    assert absent is None or absent not in notice
