"""Renovate の CLI を NDF 専用のディレクトリへ入れ、更新の検索だけに使う（#7716。設計は `issues/7705/design.md` の決定 4・T3）。

外から取った道具なので、GitHub のトークンと、利用者の認証のファイルの場所を渡さない。環境変数は `PASSED` の名前だけを渡し、
ホーム・設定・npm の設定とキャッシュは一時ディレクトリへ向ける。導入では、パッケージの導入のスクリプトを動かさない。

実測（2026-12-30、45.49.7）: 接続できないときも終了コード 0 で、依存の一覧が空になり、誤りは JSON の `problems` にだけ出る。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Collection, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ndf import process_group
from ndf.adapters.git import Git
from ndf.adapters.git_isolated import git_with_env
from ndf.contracts import limits
from ndf.core.durable_locks import StoreStopped, exclusive_lock

LIMIT = "queue.dependency-cli"
# 子プロセスへ渡す環境変数の名前。認証を持つものと、設定のファイルの場所を指すものは入れない
PASSED = (
    "PATH LANG LC_ALL LC_CTYPE TZ SSL_CERT_FILE SSL_CERT_DIR NODE_EXTRA_CA_CERTS HTTP_PROXY HTTPS_PROXY NO_PROXY "
    "http_proxy https_proxy no_proxy"
).split()
# 入れた CLI のディレクトリの名前（取得した時刻の UTC）
_STAMP = "%Y%m%d-%H%M%S"
_LOCK = "cli.lock"
# 取得の失敗を表す `problems` の行の見分け。トークンが無いことと、任意の部品（re2）が無いことの警告は失敗ではない
_FAILED = re.compile(r"host error|rate.?limit|credentials|authentication|unauthorized|invalid config", re.IGNORECASE)
_ERROR_LEVEL = 50


class Unreadable(Exception):
    """依存の一覧を読めなかった。`str(e)` が理由。「更新なし」ではない。"""


def lookup(git: Git, commit: str, wait_days: int, root: Path, now: datetime, left_out: Collection[str] = ()) -> list[dict[str, Any]]:
    """コミット `commit` のファイルから、依存ごとの今のバージョンと新しいバージョンを返す。読めなければ `Unreadable`。

    行は CLI の `deps` の 1 件に、`manager`・`packageFile` と、ファイルの `registryUrls`（`fileRegistryUrls`）・`extractedConstraints` を
    足したもの。CLI は `root` に置く。公開から `wait_days` 日を過ぎた最も新しいバージョンを選ばせる。`left_out` のファイルは CLI に見せない。"""
    command = _ready_cli(root, now)
    with tempfile.TemporaryDirectory(prefix="ndf-dependency-") as made:
        room = Path(made)
        tree, report = room / "tree", room / "report.json"
        copy_files(git, commit, tree)
        for path in left_out:
            (tree / path).unlink(missing_ok=True)
        argv = [str(command), "--platform=local", "--dry-run=lookup", "--onboarding=false", "--require-config=optional"]
        env = {**cli_env(os.environ, room), "RENOVATE_FORCE": json.dumps(_forced(wait_days)), "RENOVATE_BASE_DIR": str(room / "base")}
        run_tool([*argv, "--report-type=file", f"--report-path={report}"], tree, env)
        try:
            return read_report(json.loads(report.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            raise Unreadable(f"Renovate の CLI の結果のファイルを読めない: {exc}") from exc


def _forced(wait_days: int) -> dict[str, Any]:
    """リポジトリの設定より優先する設定。依存の固定と除外（`packageRules`・`ignorePaths`）には触れない。"""
    return {
        # 空は「すべての種類」。どの種類を受け持つかは担当の判定が決める
        "enabledManagers": [],
        "minimumReleaseAge": f"{wait_days} days",
        # 公開日時の無いバージョンも返させる（初めて見つけた時刻から数えるのは呼ぶ側）
        "minimumReleaseAgeBehaviour": "timestamp-optional",
        "separateMajorMinor": False,
        "separateMultipleMajor": False,
        "hostRules": [{"matchHost": "api.github.com", "enabled": False}],
    }


def cli_env(base: Mapping[str, str], room: Path) -> dict[str, str]:
    """子プロセスの環境変数。ホーム・設定・キャッシュは、NDF 専用のディレクトリ `room` の下へ向ける。"""
    folders = {
        "HOME": "home", **{f"XDG_{name.upper()}_HOME": name for name in ("config", "cache", "data", "state")},
        "TMPDIR": "tmp", "npm_config_cache": "npm-cache",
    }  # fmt: skip
    for name in folders.values():
        (room / name).mkdir(parents=True, exist_ok=True)
    return {
        **{name: base[name] for name in PASSED if name in base},
        **{name: str(room / folder) for name, folder in folders.items()},
        "npm_config_userconfig": str(room / "npmrc"),
        "npm_config_globalconfig": str(room / "npmrc-global"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }


def copy_files(git: Git, commit: str, tree: Path) -> None:
    """コミットのファイルを `tree` へ写す。手元の作業中の変更は写さず、リンクはただのファイルにする（リポジトリの外を読ませない）。"""
    tree.mkdir()
    staged = git_with_env(git, {"GIT_INDEX_FILE": str(tree.with_name("index")), "GIT_LFS_SKIP_SMUDGE": "1"})
    staged.run_bytes("read-tree", commit)
    staged.run_bytes("-c", "core.symlinks=false", "checkout-index", "--all", "--quiet", f"--prefix={tree}/")


def read_report(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    """CLI の結果の JSON の依存の行。`problems` に取得の失敗があるか、依存が 1 件も無ければ `Unreadable`。"""
    try:
        repos = list(report["repositories"].values())
        problems = [*report["problems"], *(row for repo in repos for row in repo["problems"])]
        rows = [
            {
                **dep,
                "manager": manager,
                "packageFile": file["packageFile"],
                "fileRegistryUrls": file.get("registryUrls"),
                "extractedConstraints": file.get("extractedConstraints"),
            }
            for repo in repos
            for manager, files in repo["packageFiles"].items()
            for file in files
            for dep in file["deps"]
        ]
    except (KeyError, TypeError, AttributeError) as exc:
        raise Unreadable(f"Renovate の CLI の結果の形が違う: {exc!r}") from exc
    failed = [_problem_text(row) for row in problems if _is_failure(row)]
    if failed:
        raise Unreadable(f"Renovate の CLI が取得に失敗した: {'、'.join(dict.fromkeys(failed))}")
    if not rows:
        raise Unreadable("Renovate の CLI が返した依存の一覧が空")
    return rows


def _is_failure(problem: Mapping[str, Any]) -> bool:
    return "hostType" in problem or problem["level"] >= _ERROR_LEVEL or _FAILED.search(str(problem.get("msg"))) is not None


def _problem_text(problem: Mapping[str, Any]) -> str:
    return " ".join(str(problem[key]) for key in ("msg", "hostType", "packageName") if problem.get(key))


# --- CLI の導入 ---


def _ready_cli(root: Path, now: datetime) -> Path:
    """使う CLI のパス。前回の取得から上限の間隔を過ぎるまでは、置いてあるものを使う。

    過ぎたら取得し直し、入ったら古いものを消す。取得し直せなければ、置いてあるものを使い続け、次の回でまた取得する。"""
    root.mkdir(parents=True, exist_ok=True)
    try:
        with exclusive_lock(root / _LOCK):
            return _cli_command(_fresh_folder(root, now))
    except StoreStopped as exc:
        raise Unreadable(f"Renovate の CLI の取得のロックを取れない: {exc}") from exc


def _fresh_folder(root: Path, now: datetime) -> Path:
    times = {path: at for path in root.iterdir() if (at := _fetched_at(path))}
    held = max(times, key=lambda path: times[path], default=None)
    if held and now - times[held] < timedelta(seconds=limits.value(LIMIT, "interval")):
        return held
    try:
        made = _install_cli(root, now)
    except Unreadable as exc:
        if held is None:
            raise
        print(f"Renovate の CLI を取得し直せないので、前のものを使う: {exc}", file=sys.stderr)
        return held
    _remove_others(root, made)
    return made


def _cli_command(folder: Path) -> Path:
    return folder / "node_modules" / ".bin" / "renovate"


def _fetched_at(path: Path) -> datetime | None:
    """CLI のディレクトリの名前から読む、取得した時刻。ほかのファイルなら None。"""
    try:
        return datetime.strptime(path.name, _STAMP).replace(tzinfo=timezone.utc)
    except ValueError:  # noqa: NDF401 ファイル: 時刻の形でない名前は CLI のディレクトリではない
        return None


def _install_cli(root: Path, now: datetime) -> Path:
    """公開から待つ日数を過ぎた最も新しい CLI を入れ、そのディレクトリを返す。途中で落ちたら何も残さない。"""
    if not shutil.which("npm"):
        raise Unreadable("npm（Node.js）が PATH に無いので、Renovate の CLI を使えない")
    before = (now - timedelta(seconds=limits.seconds("queue.dependency-wait"))).isoformat()
    made = root / now.astimezone(timezone.utc).strftime(_STAMP)
    with tempfile.TemporaryDirectory(prefix="part-", dir=root) as part:
        room = Path(part)
        folder = room / "cli"
        folder.mkdir()
        flags = ["--ignore-scripts", "--no-audit", "--no-fund", f"--before={before}"]
        run_tool(["npm", "install", f"--prefix={folder}", *flags, "renovate"], room, cli_env(os.environ, room))
        if not _cli_command(folder).exists():
            raise Unreadable("npm install は終わったが、Renovate の CLI が無い")
        folder.rename(made)
    return made


def _remove_others(root: Path, kept: Path) -> None:
    """`kept` のほかの、古い CLI と、前に途中で止まった導入の残りを消す。"""
    for path in root.iterdir():
        if path.is_dir() and path != kept:
            shutil.rmtree(path)


def run_tool(argv: list[str], cwd: Path, env: Mapping[str, str]) -> None:
    """外から取った道具を 1 回動かす。起動できない・上限の秒を超えた・失敗で終わったら `Unreadable`。"""
    name = Path(argv[0]).name
    try:
        proc = subprocess.Popen(
            argv, cwd=cwd, env=dict(env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace", start_new_session=True,
        )  # fmt: skip
    except OSError as exc:
        raise Unreadable(f"{name} の起動に失敗した（{exc}）") from exc
    try:
        out, _ = proc.communicate(timeout=limits.seconds(LIMIT))
    except BaseException as exc:  # 期限切れと、Ctrl+C などの中断: 子の組を止めてから伝える
        process_group.stop_group(proc)
        if isinstance(exc, subprocess.TimeoutExpired):
            raise Unreadable(f"{name} が {exc.timeout:g} 秒で終わらない") from exc
        raise
    if proc.returncode != 0:
        raise Unreadable(f"{name} の終了コードが {proc.returncode} だった。出力の末尾: {out.strip()[-500:]}")
