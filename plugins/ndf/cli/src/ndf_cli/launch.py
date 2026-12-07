"""導入済みの NDF のプラグインを探して `bin/ndf` を呼ぶ（#5214）。端末の `ndf` のエントリポイント（`main`）。

候補は、Claude Code（`claude`）と Codex（`codex`）が、管理者の方針で許可を確かめられ、利用者が有効にしていて、
今の作業場所に当てはまると判定した導入だけである。そのうちバージョンの最も大きいものへ、引数のまま exec する。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import places, report, sources
from .claude import claude_survey
from .codex import CodexPaths, codex_survey
from .digest import package_digest

# 終了コードの表の precondition と同じ値（入れた先では本体の表を読めないので、ここに 1 つだけ持つ）
PRECONDITION = 3
DIGEST_ENV = "NDF_LAUNCHER_DIGEST"


def version_key(text: str) -> tuple[int, ...] | None:
    """`X.Y.Z`（`-` の後ろは外す）を数の組にする。読めなければ None。"""
    head = text.partition("-")[0]
    parts = head.split(".")
    if len(parts) != 3 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def _plugin_version(root: Path) -> tuple[int, ...] | None:
    data = sources.json_dict(root / ".claude-plugin" / "plugin.json")
    version = data.get("version") if data is not None else None
    return version_key(version) if isinstance(version, str) else None


def pick(roots: Iterable[Path], prefer: Callable[[], Path | None] | None = None) -> Path | None:
    """`bin/ndf` が実行でき、`plugin.json` のバージョンを読める候補のうち、バージョンの最も大きいもの。

    同じバージョンが並ぶときだけ `prefer`（このランチャーの入れ元のプラグインルートを返す。`origin`）を呼び、
    それが並んだ候補にあればそれを、無ければ先のものを選ぶ。`roots` は `candidates` の返す実体のパスで、解決し直さない。
    """
    best: tuple[int, ...] | None = None
    tied: list[Path] = []
    for root in roots:
        if not os.access(root / "bin" / "ndf", os.X_OK) or not (root / "bin" / "ndf").is_file():
            continue
        key = _plugin_version(root)
        if key is None or (best is not None and key < best):
            continue
        if best is None or key > best:
            best, tied = key, []
        tied.append(root)
    if not tied:
        return None
    if len(tied) > 1 and prefer is not None:
        own = prefer()
        if own in tied:
            return own
    return tied[0]


def origin(module: Path) -> Path | None:
    """このランチャーの入れ元のプラグインルート（実体のパス）。`module` はリンクをたどる前の自分のファイルの絶対パス。

    uv のリンク方式（`UV_LINK_MODE=symlink`）で入れると、`site-packages` の中のファイルは wheel のキャッシュへのリンクになる。
    入れ元の記録は `site-packages` に置かれるので、リンクをたどる前の保存先から探す。

    プラグインのディレクトリから直に打ったときは `<ルート>/cli/src/ndf_cli/<モジュール>.py` の `<ルート>`。
    `uv tool install` で入れたときは、uv が残す `ndf_cli-*.dist-info/direct_url.json` の `file://<ルート>/cli` の `<ルート>`。
    どちらのエントリポイントでも同じ導入を選ぶため、初めて入れたときに選んだルートが、入れた後も選ばれる。分からなければ None。
    """
    package = module.parent
    if package.parent.name == "src" and package.parent.parent.name == "cli":
        return package.parent.parent.parent.resolve()
    for info in sorted(package.parent.glob("ndf_cli-*.dist-info")):
        data = sources.json_dict(info / "direct_url.json")
        url = data.get("url") if data else None
        if isinstance(url, str) and url.startswith("file://"):
            return Path(unquote(urlparse(url).path)).resolve().parent
    return None


def survey(
    environ: Mapping[str, str],
    cwd: Path,
    managed: Path | None = None,
    mdm: Sequence[Path] | None = None,
    codex: CodexPaths | None = None,
) -> report.Survey:
    """有効と確かめられ、`cwd` に当てはまる導入のプラグインルートの候補（実体のパス。重なりは 1 つ）と、外した導入の案内。"""
    first = claude_survey(environ, cwd, managed, mdm)
    other = codex_survey(environ, cwd, codex)
    roots = list(dict.fromkeys(root.resolve() for root in (*first.roots, *other.roots)))
    return report.Survey(roots, [*first.notes, *other.notes])


def candidates(
    environ: Mapping[str, str],
    cwd: Path,
    managed: Path | None = None,
    mdm: Sequence[Path] | None = None,
    codex: CodexPaths | None = None,
) -> list[Path]:
    """`survey` の候補だけ。"""
    return survey(environ, cwd, managed, mdm, codex).roots


def cwd_label(environ: Mapping[str, str]) -> str:
    """消えた作業ディレクトリの表示。`PWD` が絶対パスならその値、無いか相対なら「（不明）」（`bin/start.py` の同名の関数と同じ規則）。"""
    pwd = environ.get("PWD", "")
    return pwd if pwd.startswith("/") else "（不明）"


def _report_not_found(found: report.Survey, environ: Mapping[str, str]) -> None:
    """導入が選べなかったときの案内を標準エラーへ出す。起動できる外した導入があればその案内だけ、無ければ探した場所を 1 行。"""
    # 外した導入のうち、このコンテナから起動できるパスを持つものだけを案内する（設定は読み直さない）
    notes = [note for paths, note in found.notes if pick(paths()) is not None]
    for note in notes:
        print(note, file=sys.stderr)
    if notes:
        return
    searched = f"{places.claude_dir(environ) / 'plugins' / 'installed_plugins.json'}・{places.codex_dir(environ) / 'plugins' / 'cache'}"
    print(
        f"ndf: 導入済みの NDF のプラグインが見つからない（{searched}）。"
        "Claude Code か Codex で NDF を入れ、/ndf:install-wrapper の手順で入れ直す",
        file=sys.stderr,
    )


def main(argv: list[str] | None = None, environ: Mapping[str, str] = os.environ) -> int:
    """候補から `bin/ndf` を選び、引数のまま `os.execve` する。見つからなければ 1 行を出して 3 を返す。"""
    args = sys.argv[1:] if argv is None else argv
    try:
        cwd = Path.cwd()
    except OSError:  # noqa: NDF401 ファイル: 作業ディレクトリが消えた・読めない。導入を探す範囲が決まらないので探さずに止まる（#5331 の決定 6）
        print(f"ndf: 作業ディレクトリ {cwd_label(environ)} が無い。在るディレクトリへ移ってから実行し直す", file=sys.stderr)
        return PRECONDITION
    # 同じバージョンが並ぶときは入れ元を選ぶ（試用のバージョンから入れたとき、入れる前も後も同じ導入へ渡すため）
    found = survey(environ, cwd)
    chosen = pick(found.roots, prefer=lambda: origin(Path(os.path.abspath(__file__))))
    if chosen is None:
        _report_not_found(found, environ)
        return PRECONDITION
    target = chosen / "bin" / "ndf"
    env = {**environ, DIGEST_ENV: package_digest(Path(os.path.abspath(__file__)).parent)}
    try:
        os.execve(str(target), [str(target), *args], env)
    except OSError as exc:
        print(f"ndf: {target} を起動できない（{exc}）", file=sys.stderr)
        return PRECONDITION
    return 0  # os.execve が戻るのは差し替えたテストだけ
