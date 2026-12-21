#!/usr/bin/env python3
"""ベンチマークのリポジトリが参照する NDF の Skill・コマンド・設定が、この木の NDF にあるかを確かめる（#5782）。

ベンチマークの一覧は `scripts/benchmark-repos.json` の 1 か所が持つ。各リポジトリの既定ブランチから `.ndf/`・`.claude/`・
`CLAUDE.md`・`AGENTS.md` だけを浅く取り、次を照らす。

- `.ndf/` の直下の JSON: NDF の保存先の表（`contracts/domains/ndf-files.json`）にある設定で、そのスキーマに通るか
- `CLAUDE.md`・`AGENTS.md`・`.claude/` の下: `ndf:<名前>`（Skill かエージェント）・`plugins/ndf/skills/<名前>`・`ndf <サブコマンド>` が NDF にあるか

結果は版上げの PR の本文に載せる Markdown で標準出力へ書く。`ndf run --release` がリリースの設定（`.ndf/release.json`）の
段階 `report` の手順として打つ。食い違いは載せるだけにする。読めなかったリポジトリが 1 つでもあれば、照らせていないことを
表の前の警告に書く。どちらも終了コードは 0 で、リリースは止めない（#6125）。

非公開のリポジトリは `gh` の認証で読む。手順は `.ndf/release.json` の `github_auth` で認証の環境変数を受け取る。載せる先は公開の
PR なので、設定の値は載せない。

    python3 scripts/check-benchmark-repos.py [--root <リポジトリ>] [--config <一覧>]
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from ndf_wrappers import require  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
CONFIG = "scripts/benchmark-repos.json"
NDF = "plugins/ndf"
# 浅く取るファイル（sparse-checkout の形）
SPARSE = ["/.ndf/", "/.claude/", "/CLAUDE.md", "/AGENTS.md"]
# 参照を探すファイル（.claude/ は下のすべて）
DOCS = ("CLAUDE.md", "AGENTS.md")
# 設定の保存先の表で、リポジトリの .ndf/ を指す保存先
SETTINGS_LOCATIONS = ("ndf", "ndf-main")
SKILL_REF = re.compile(r"(?<![\w-])ndf:([a-z0-9][a-z0-9-]*)")
SKILL_PATH = re.compile(r"plugins/ndf/skills/([a-z0-9][a-z0-9-]*)")
COMMAND_REF = re.compile(r"(?:^|(?<=[\s`(\"'/]))ndf ([a-z][a-z0-9-]*)")
# 誤りの文が、設定の値を含まずキーの名前だけを書くスキーマの語
KEY_ONLY_RULES = ("additionalProperties", "required")
# 読めなかった理由に載せる標準エラーの長さと、スキーマの誤りの文の長さ
ERROR_TAIL = 300
MESSAGE_LIMIT = 200


class Known:
    """この木の NDF にある Skill・エージェント・サブコマンド・設定のスキーマ。"""

    def __init__(self, root: Path) -> None:
        ndf = root / NDF
        self.skills = {p.parent.name for p in (ndf / "skills").glob("*/SKILL.md")}
        self.agents = {p.stem for p in (ndf / "agents").glob("*.md")}
        self.commands = _commands(ndf / "src/ndf/cli.py")
        rows = json.loads((ndf / "contracts/domains/ndf-files.json").read_text(encoding="utf-8"))["rows"]
        self.schemas: dict[str, Path | None] = {}
        for row in rows:
            if row["kind"] == "ndf_settings" and row["location"] in SETTINGS_LOCATIONS:
                schema = ndf / f"contracts/schemas/ndf-settings/{row['id']}.schema.json"
                self.schemas[row["path"]] = schema if schema.is_file() else None


def _commands(cli: Path) -> set[str]:
    """`cli.COMMANDS` の名前（読み込まずに構文木から取る）。"""
    for node in ast.parse(cli.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "COMMANDS":
            return {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    raise SystemExit(f"{cli} に COMMANDS が無い")


def fetch(repo: str, dest: Path) -> str | None:
    """`repo` の既定ブランチから対象のファイルだけを `dest` へ取る。取れなければ理由を返す。"""
    helper = ["-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential"]
    url = f"https://github.com/{repo}.git"
    steps = [
        ["git", *helper, "clone", "--quiet", "--depth", "1", "--filter=blob:none", "--sparse", url, str(dest)],
        ["git", "-C", str(dest), *helper, "sparse-checkout", "set", "--no-cone", *SPARSE],
    ]
    for argv in steps:
        done = subprocess.run(argv, capture_output=True, text=True, check=False, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if done.returncode != 0:
            return done.stderr.strip()[-ERROR_TAIL:] or f"終了コード {done.returncode}"
    return None


def _settings(top: Path, known: Known) -> list[str]:
    """`.ndf/` の直下の JSON の食い違い。"""
    require("jsonschema")
    from jsonschema import Draft202012Validator

    found = []
    for path in sorted((top / ".ndf").glob("*.json")):
        rel = f".ndf/{path.name}"
        if path.name not in known.schemas:
            found.append(f"`{rel}`: 新しい NDF が読まない設定ファイル")
            continue
        schema = known.schemas[path.name]
        if schema is None:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            found.append(f"`{rel}`: JSON として読めない（{exc}）")
            continue
        validator = Draft202012Validator(json.loads(schema.read_text(encoding="utf-8")))
        for err in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
            where = "/".join(str(p) for p in err.absolute_path) or "(最上位)"
            why = _short(err.message) if err.validator in KEY_ONLY_RULES else f"スキーマの {err.validator}"
            found.append(f"`{rel}` の `{where}`: 新しい NDF の設定のスキーマに合わない（{why}）")
    return found


def _short(text: str) -> str:
    return text if len(text) <= MESSAGE_LIMIT else text[:MESSAGE_LIMIT] + "…"


def _docs(top: Path) -> list[Path]:
    files = [top / name for name in DOCS if (top / name).is_file()]
    return files + sorted(p for p in (top / ".claude").rglob("*") if p.is_file())


def _refs(top: Path, known: Known) -> list[str]:
    """`CLAUDE.md`・`AGENTS.md`・`.claude/` が指す、新しい NDF に無い Skill とコマンド。"""
    found = []
    for path in _docs(top):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = path.relative_to(top).as_posix()
        seen: set[str] = set()
        for number, line in enumerate(text.splitlines(), 1):
            missing = [f"Skill `ndf:{n}`" for n in SKILL_REF.findall(line) if n not in known.skills | known.agents]
            missing += [f"Skill `plugins/ndf/skills/{n}`" for n in SKILL_PATH.findall(line) if n not in known.skills]
            missing += [f"コマンド `ndf {n}`" for n in COMMAND_REF.findall(line) if n not in known.commands]
            for what in missing:
                if what not in seen:
                    seen.add(what)
                    found.append(f"`{rel}` の {number} 行目: {what} が新しい NDF に無い")
    return found


def check(top: Path, known: Known) -> list[str]:
    """取ったリポジトリ `top` の食い違い。"""
    return _settings(top, known) + _refs(top, known)


def report(rows: list[tuple[dict, str | None, list[str]]]) -> str:
    """版上げの PR の本文に載せる Markdown。`rows` はリポジトリ・読めなかった理由・食い違い。"""
    lines = [
        "## ベンチマークのリポジトリ",
        "",
        "各リポジトリの既定ブランチが参照する NDF の Skill・コマンド・設定を、この版の NDF と照らす（#5782）。",
        "",
    ]
    unread = [bench["repo"] for bench, error, _ in rows if error is not None]
    if unread:
        lines += [
            "> [!WARNING]",
            f"> {len(rows)} 件のうち {len(unread)} 件は読めず、照らせていない（{'・'.join(unread)}）。"
            "この版がこれらのリポジトリを壊さないかは確かめていない。",
            "",
        ]
    lines += ["| リポジトリ | フェーズ | 結果 |", "| --- | --- | --- |"]
    details = []
    for bench, error, found in rows:
        name = bench["repo"]
        if error is not None:
            lines.append(f"| {name} | {bench['phase']} | **照らせていない** |")
            details.append(f"- {name}: 読めなかった（{' '.join(error.split())}）")
        else:
            lines.append(f"| {name} | {bench['phase']} | {f'食い違い {len(found)} 件' if found else '食い違いなし'} |")
            details += [f"- {name} の {f}" for f in found]
    return "\n".join(lines + ([""] + details if details else []))


def _exit_on_signal(signum: int, _frame: object) -> None:
    """SIGTERM・SIGHUP で止められても、一時のディレクトリ（`ndf-benchmark-*`）を消してから終わるよう、例外で抜ける（#6754）。"""
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _exit_on_signal)
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--root", type=Path, default=REPO, help="照らす NDF のあるリポジトリ")
    p.add_argument("--config", type=Path, default=None, help=f"ベンチマークの一覧（既定は {CONFIG}）")
    args = p.parse_args(argv)
    known = Known(args.root)
    benches = json.loads((args.config or args.root / CONFIG).read_text(encoding="utf-8"))["repos"]
    rows = []
    with tempfile.TemporaryDirectory(prefix="ndf-benchmark-") as tmp:
        for i, bench in enumerate(benches):
            top = Path(tmp) / str(i)
            error = fetch(bench["repo"], top)
            rows.append((bench, error, [] if error else check(top, known)))
    print(report(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
