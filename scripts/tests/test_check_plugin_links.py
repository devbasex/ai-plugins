"""check-plugin-links.py（#4883）のテスト。配る Skill の文書がプラグインの外を指す相対リンクだけを落とす。

一時ディレクトリへ作った木に対して `main` を呼ぶ。スクリプト名が `-` を含むため、import はパスから行う。
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("check_plugin_links", REPO / "scripts/check-plugin-links.py")
chk = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(chk)


def write(root: Path, rel: str, body: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def plugin(root: Path, rel: str = "plugins/p") -> None:
    write(root, f"{rel}/.claude-plugin/plugin.json", "{}\n")


def run(root: Path, capsys) -> tuple[int, str, list[str]]:
    code = chk.main(["--root", str(root)])
    captured = capsys.readouterr()
    return code, captured.out, captured.err.splitlines()


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_plugin_files_without_git_walks_plugins_only(tmp_path: Path) -> None:
    write(tmp_path, "plugins/p/skills/a/SKILL.md", "# a\n")
    write(tmp_path, "docs/x.md", "# x\n")
    assert chk.plugin_files(tmp_path) == [tmp_path / "plugins/p/skills/a/SKILL.md"]


def test_ignored_documents_are_not_read_and_new_ones_are(tmp_path: Path, capsys) -> None:
    git(tmp_path, "init", "-q")
    plugin(tmp_path)
    write(tmp_path, ".gitignore", ".venv/\n")
    write(tmp_path, "plugins/p/skills/a/.venv/x.md", "[外](../../../../../out.md)\n")
    write(tmp_path, "plugins/p/skills/a/SKILL.md", "[外](../../../../out.md)\n")
    code, _, err = run(tmp_path, capsys)
    assert code == 1
    assert err[1:] == ["- plugins/p/skills/a/SKILL.md: link escapes plugin: ../../../../out.md"]


def test_skill_documents_cover_every_plugin_with_plugin_json(tmp_path: Path) -> None:
    """`manifests/` の無いプラグインと `plugins/mcp/<名前>/` の形も対象。`skills/` の直下と plugin.json の無い所は外す。"""
    plugin(tmp_path, "plugins/p")
    plugin(tmp_path, "plugins/mcp/m")
    write(tmp_path, "plugins/p/skills/a/SKILL.md", "")
    write(tmp_path, "plugins/p/skills/a/references/r.md", "")
    write(tmp_path, "plugins/p/skills/AUTHORING.md", "")
    write(tmp_path, "plugins/p/skills/a/run.py", "")
    write(tmp_path, "plugins/p/README.md", "")
    write(tmp_path, "plugins/mcp/m/skills/b/SKILL.md", "")
    write(tmp_path, "plugins/none/skills/c/SKILL.md", "")
    assert chk.skill_documents(tmp_path) == [
        (tmp_path / "plugins/mcp/m/skills/b/SKILL.md", tmp_path / "plugins/mcp/m"),
        (tmp_path / "plugins/p/skills/a/SKILL.md", tmp_path / "plugins/p"),
        (tmp_path / "plugins/p/skills/a/references/r.md", tmp_path / "plugins/p"),
    ]


def test_link_targets_reads_markdown_links_then_html() -> None:
    text = "<a href=\"first.md\">h</a> と [m1](m1.md)\n\n<div>\n<A HREF='two.md'>2</A>\n</div>\n"
    assert chk.link_targets(text) == ["m1.md", "first.md", "two.md"]


def test_link_targets_leaves_out_images_code_and_quotes() -> None:
    text = (
        "![i](img.png) `[s](span.md)` `<a href=\"s.md\">x</a>`\n\n"
        "```\n[f](fence.md)\n```\n\n"
        '> [q](quote.md) <a href="q.md">x</a>\n\n'
        '<a name="x">x</a> <a href="">e</a> [k](kept.md)\n'
    )  # fmt: skip
    assert chk.link_targets(text) == ["kept.md"]


@pytest.mark.parametrize(
    "href",
    [
        "",
        "#見出し",
        "https://example.com/x.md",
        "mailto:a@example.com",
        "//example.com/x",
        "/abs/x.md",
        "../../../{name}.md",
        "../../missing.md",
        "../../docs/y.md",
    ],
)
def test_escapes_plugin_false(tmp_path: Path, href: str) -> None:
    plugin_root = (tmp_path / "plugins/p").resolve()
    assert not chk.escapes_plugin(plugin_root / "skills/a/SKILL.md", href, plugin_root)


@pytest.mark.parametrize("href", ["../../../q/x.md", " ../../../../docs/x.md#見出し ", "..%2F..%2F..%2Fx.md", "../../..#top"])
def test_escapes_plugin_true(tmp_path: Path, href: str) -> None:
    plugin_root = (tmp_path / "plugins/p").resolve()
    assert chk.escapes_plugin(plugin_root / "skills/a/SKILL.md", href, plugin_root)


def test_main_passes_links_inside_plugin_even_when_missing(tmp_path: Path, capsys) -> None:
    """受け入れ条件 1・3: 中を指すリンクは先が無くても通り、`skills/` の直下の文書は見ない。"""
    plugin(tmp_path)
    write(tmp_path, "plugins/p/skills/a/SKILL.md", "[無い](../../docs/none.md#x) [self](#無い)\n")
    write(tmp_path, "plugins/p/skills/AUTHORING.md", "[外](../../../docs/x.md)\n")
    code, out, err = run(tmp_path, capsys)
    assert code == 0 and err == [] and len(out.splitlines()) == 1


def test_main_without_plugins_passes(tmp_path: Path, capsys) -> None:
    assert run(tmp_path, capsys)[0] == 0


def test_main_reports_every_escaping_link(tmp_path: Path, capsys) -> None:
    """受け入れ条件 3: 文書名と、書かれたままの宛先を出す。"""
    plugin(tmp_path)
    write(tmp_path, "docs/specifications/x.md", "# x\n")
    write(tmp_path, "plugins/p/skills/a/references/r.md", "[表](../../../../../docs/specifications/x.md)\n")
    write(tmp_path, "plugins/p/skills/b/SKILL.md", '<a href="../../../q.md">q</a>\n')
    code, out, err = run(tmp_path, capsys)
    assert code == 1 and out == ""
    assert err == [
        "Plugin link check failed:",
        "- plugins/p/skills/a/references/r.md: link escapes plugin: ../../../../../docs/specifications/x.md",
        "- plugins/p/skills/b/SKILL.md: link escapes plugin: ../../../q.md",
    ]


def test_git_listing_returns_tracked_and_untracked_under_plugins(tmp_path: Path) -> None:
    """追跡中と未追跡の `plugins/` の下を相対パスで返す。無視と `plugins/` の外は含めず、消した追跡中のパスは残る。"""
    git(tmp_path, "init", "-q")
    write(tmp_path, ".gitignore", "ignored.md\n")
    write(tmp_path, "plugins/p/tracked.md", "")
    gone = write(tmp_path, "plugins/p/gone.md", "")
    git(tmp_path, "add", ".")
    gone.unlink()
    write(tmp_path, "plugins/p/新しい 文書.md", "")
    write(tmp_path, "plugins/p/ignored.md", "")
    write(tmp_path, "docs/x.md", "")
    assert sorted(chk._git_listing(tmp_path)) == ["plugins/p/gone.md", "plugins/p/tracked.md", "plugins/p/新しい 文書.md"]
    assert chk.plugin_files(tmp_path) == [tmp_path / "plugins/p/tracked.md", tmp_path / "plugins/p/新しい 文書.md"]


def test_git_listing_of_repository_without_plugins_is_empty_list(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    assert chk._git_listing(tmp_path) == []


def test_git_listing_accepts_symlink_to_top_level(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    write(repo, "plugins/p/a.md", "")
    git(repo, "init", "-q")
    (tmp_path / "link").symlink_to(repo, target_is_directory=True)
    assert chk._git_listing(tmp_path / "link") == ["plugins/p/a.md"]


def test_git_listing_is_none_outside_top_level(tmp_path: Path) -> None:
    """git の外と、作業ツリーの下のディレクトリは None（呼び出し側がディレクトリを辿る）。"""
    assert chk._git_listing(tmp_path) is None
    git(tmp_path, "init", "-q")
    write(tmp_path, "sub/plugins/p/a.md", "")
    assert chk._git_listing(tmp_path / "sub") is None


@pytest.mark.parametrize("command", ["rev-parse", "ls-files"])
@pytest.mark.parametrize("failure", ["nonzero", "oserror"])
def test_git_listing_is_none_when_git_fails(tmp_path: Path, monkeypatch, command: str, failure: str) -> None:
    git(tmp_path, "init", "-q")
    write(tmp_path, "plugins/p/a.md", "")
    real_run = subprocess.run

    def fake_run(args, **kwargs):
        if command not in args:
            return real_run(args, **kwargs)
        if failure == "oserror":
            raise OSError("git を起動できない")
        return subprocess.CompletedProcess(args, 128, stdout="plugins/p/a.md\0", stderr="fatal")

    monkeypatch.setattr(chk.subprocess, "run", fake_run)
    assert chk._git_listing(tmp_path) is None
    assert chk.plugin_files(tmp_path) == [tmp_path / "plugins/p/a.md"]
