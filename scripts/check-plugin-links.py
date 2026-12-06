#!/usr/bin/env python3
"""配る Skill の文書に、そのプラグインの外を指す相対リンクがあれば失敗にする（#4883、#3910）。

    python3 scripts/check-plugin-links.py [--root DIR]

利用者の環境へ入るのはプラグインのディレクトリだけなので、外を指す相対リンクは開けない。
対象は `plugins/` の下の `.claude-plugin/plugin.json` を持つディレクトリの `skills/<名前>/` の下の `.md`。
Markdown のリンクと `<a href>` を読み、画像・コード・引用の中は読まない。リンク先の実在と見出しは見ない。

終了コード: 0 = 指摘なし / 1 = 指摘あり。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from ndf_wrappers import require  # noqa: E402  根の lock で依存を解決する（docs/specifications/ndf-rebuild-libraries.md の決定 19）

require("md")
import md  # noqa: E402  Markdown の構造は lib/md.py（markdown-it-py）で読む

INLINE_HTML_RE = re.compile(r"<a\s+[^>]*href=[\"']([^\"']+)[\"']", re.IGNORECASE)


def _git_output(root: Path, *args: str) -> str | None:
    """`root` で git を実行した標準出力。終了コードが 0 でなければ None。"""
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


def _git_listing(root: Path) -> list[str] | None:
    """`root` が git の作業ツリーの最上位なら、`plugins/` の下の追跡中と未追跡（無視を除く）のパス。ほかは None。

    無視されたファイル（`.venv` の中の依存の文書など）を読まないために git で一覧を取る。
    """
    try:
        top = _git_output(root, "rev-parse", "--show-toplevel")
        if top is None or Path(top.strip()).resolve() != root.resolve():
            return None
        listed = _git_output(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "plugins")
    except OSError:
        return None
    if listed is None:
        return None
    return [rel for rel in listed.split("\0") if rel]


def plugin_files(root: Path) -> list[Path]:
    """`plugins/` の下の、検査の対象になりうるファイル。"""
    listed = _git_listing(root)
    paths = (root / "plugins").rglob("*") if listed is None else (root / rel for rel in listed)
    return sorted({path for path in paths if path.is_file()})


def _is_skill_document(document: Path, plugin: Path) -> bool:
    """`plugin` の `skills/<名前>/` の下の `.md` か。"""
    skills = plugin / "skills"
    return document.suffix == ".md" and document.is_relative_to(skills) and document.parent != skills


def skill_documents(root: Path) -> list[tuple[Path, Path]]:
    """（配る Skill の文書, そのプラグインのルート）の組。`skills/` の直下の文書は含めない。"""
    files = plugin_files(root)
    plugins = [f.parent.parent for f in files if f.name == "plugin.json" and f.parent.name == ".claude-plugin"]
    return sorted((document, plugin) for plugin in plugins for document in files if _is_skill_document(document, plugin))


def link_targets(text: str) -> list[str]:
    """引用の外の Markdown のリンクの宛先、続けて `<a href>` の宛先。画像とコードの中は含めない。"""
    quoted = md.blockquote_lines(text)
    targets = [link.href for link in md.links(text) if link.line not in quoted]
    for fragment in md.html_fragments(text):
        if fragment.line not in quoted:
            targets.extend(INLINE_HTML_RE.findall(fragment.html))
    return targets


def escapes_plugin(document: Path, href: str, plugin: Path) -> bool:
    """相対リンクの宛先が `plugin`（解決済み）の外を指すか。宛先の実在は見ない。"""
    target = href.strip()
    if not target or target.startswith(("#", "/")) or urlparse(target).scheme or "{" in target or "}" in target:
        return False
    path = unquote(target.partition("#")[0])
    return not (document.parent / path).resolve().is_relative_to(plugin)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".", help="repository root")
    root = Path(parser.parse_args(argv).root).resolve()

    failures = [
        f"- {document.relative_to(root)}: link escapes plugin: {href}"
        for document, plugin in skill_documents(root)
        for href in link_targets(document.read_text(encoding="utf-8"))
        if escapes_plugin(document, href, plugin.resolve())
    ]
    if failures:
        print("\n".join(["Plugin link check failed:", *failures]), file=sys.stderr)
        return 1
    print("Plugin links stay inside their plugins")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
