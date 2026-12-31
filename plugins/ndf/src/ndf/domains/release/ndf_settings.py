"""リリースの設定（`.ndf/release.json`）を読み、設定の手順を流す。

読むのはコマンドを打った作業場所のファイルで、位置は保存先の表の行（`ndf-files` の `release`）から `core.places` が返す。設定が無ければ
既定の値（手順なし・テストをリリース対象に数えない）で進める。無くした項目が残る設定では止まり、位置と
`ndf settings migrate` を理由に出す（#4882）。

| キー | 意味 | 既定 |
| --- | --- | --- |
| `steps` | リリースの段階で流すコマンド（`name`・`stage`・`command`・`writes`・`timeout_seconds`・`github_auth`）。`command` の `{version}` は出すバージョンに置き換える。段階 `prepare` は書いたファイルを版上げのコミットに入れ（#6834）、段階 `report` は標準出力を版上げの PR の本文に載せる | 無し |
| `undistributed` | リリース対象に関わらないファイルの形（バージョンの単位の根からの gitignore の形）。テストのファイルの表から作る既定（`changes_decide.default_undistributed`）へ足す | 無し（既定だけ） |
| `bump_undistributed` | リリース対象に関わらない変化だけのプラグインもバージョンを上げるか（#2217） | 偽 |
| `debt` | `ndf run --release` の最後に負債を測る範囲と、関数・ファイルの大きさの上限（#5800。`domains.run.debt`）。`exclude` は既定へ足す（#5822）。ほかの上限は内部の値（`contracts/domains/release-bounds.json`）を合わせて返す | スキーマの `default` |
| `queue` | 自動のリリースの間隔と、開いたまま持つ PR の数。判断を回す起点（#5880。`domains.queue.trigger`）と同じ失敗の回数は内部の値を合わせて返す | スキーマの `default` |

トークン消費の記録のような、リポジトリ固有のリリースの作業は設定の手順に書く（NDF は中身を知らない）。
版数の保存先と版上げで書き換える追加のファイルは、ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy` の
`release.version_store`）が持つ（`core.branch_strategy`）。
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ndf import contracts
from ndf.adapters import git as git_mod
from ndf.adapters import github as github_mod
from ndf.contracts import facts
from ndf.core import places, settings
from ndf.domains.release import plugins as plugins_mod
from ndf.domains.settings import renames

# 環境変数で渡す git の設定の名前の頭（`GIT_CONFIG_COUNT`・`GIT_CONFIG_KEY_<n>`・`GIT_CONFIG_VALUE_<n>`・`GIT_CONFIG_PARAMETERS`）
_GIT_CONFIG_ENV = "GIT_CONFIG_"
# 設定のスキーマ（設定のバージョン・段階・既定の値の SSOT）
_SCHEMA = contracts.load_json("schemas/ndf-settings/release.schema.json")["properties"]
_STEP_SCHEMA = _SCHEMA["steps"]["items"]["properties"]
# 読める設定のバージョン
(READABLE_VERSION,) = _SCHEMA["version"]["enum"]
# 設定の手順の段階（本番の組み立て・開発版の組み立て・リリース後テスト）
STAGES = tuple(_STEP_SCHEMA["stage"]["enum"])
# 版上げのブランチを送る前に流し、書いたファイルを版上げのコミットに入れる段階（#6834）
PREPARE = "prepare"
# 手順の時間の既定（秒）
DEFAULT_TIMEOUT = _STEP_SCHEMA["timeout_seconds"]["default"]


def _public_defaults(section: str) -> dict:
    """設定に書けるキーと既定の値。"""
    return {k: v["default"] for k, v in _SCHEMA[section]["properties"].items()}


def _bounds(section: str) -> dict:
    """NDF が内部で決める値（設定では変えられない。#7719）。"""
    return {row["id"]: row["value"] for row in facts.rows("release-bounds", section=section)}


# 設定に書ける、負債を測る範囲と上限（#5800）と、計画の値（#5880）の既定
_PUBLIC_DEBT, _PUBLIC_QUEUE = _public_defaults("debt"), _public_defaults("queue")
# 内部の値も合わせた、設定を書かないときの値
DEBT_DEFAULTS = {**_PUBLIC_DEBT, **_bounds("debt")}
QUEUE_DEFAULTS = {**_PUBLIC_QUEUE, **_bounds("queue")}
# 無くした `queue` のキー（#7752）。残っていても止めずに外し、`unused` で名前を知らせる
_UNUSED_QUEUE_KEYS = ("authors", "go_label")
# 手順のコマンドで出すバージョンに置き換える語
VERSION_PLACEHOLDER = "{version}"


class NdfSettingsError(Exception):
    """設定が読めない・バージョンが違う・値の形が違う。"""


class StepFailed(Exception):
    """設定の手順が失敗した（終了コードが 0 でない・時間切れ・起動できない）。"""


@dataclass(frozen=True)
class Step:
    name: str
    stage: str
    command: tuple[str, ...]
    writes: tuple[str, ...] = ()
    timeout: float = DEFAULT_TIMEOUT
    github_auth: bool = False


@dataclass(frozen=True)
class NdfSettings:
    steps: tuple[Step, ...] = ()
    # 既定（テストのファイルの表）へ足す形。既定はここに写さない（#3615 の決定 5）
    undistributed: tuple[str, ...] = ()
    bump_undistributed: bool = False
    debt: dict = field(default_factory=lambda: dict(DEBT_DEFAULTS))
    queue: dict = field(default_factory=lambda: dict(QUEUE_DEFAULTS))
    # 書いてあるが、無くしたので使わない設定の名前（`queue.authors` など）
    unused: tuple[str, ...] = ()
    raw: dict = field(default_factory=dict, compare=False, repr=False)

    def for_stage(self, stage: str) -> list[Step]:
        return [s for s in self.steps if s.stage == stage]

    def reports(self) -> list[Step]:
        """標準出力を版上げの PR の本文に載せる手順（段階 `report`。#5782）。"""
        return self.for_stage("report")


def path_of(root: Path) -> Path:
    """`root` の作業場所の設定の位置。git の外などで求められなければ `NdfSettingsError`。"""
    try:
        return places.file_path("release", root)
    except places.PlaceError as exc:
        raise NdfSettingsError(str(exc)) from None


def _value(raw: dict, key: str, default: object) -> object:
    """キーがあれば値、無ければ `default`。"""
    return raw[key] if key in raw else default


def _strings(raw: dict, key: str, default: Sequence[str]) -> tuple[str, ...]:
    value = _value(raw, key, list(default))
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise NdfSettingsError(f"{key} は文字列の配列")
    return tuple(value)


def _step(raw: object) -> Step:
    if not isinstance(raw, dict):
        raise NdfSettingsError(f"steps の行がオブジェクトでない: {raw!r}")
    name, stage, command = raw.get("name"), raw.get("stage"), raw.get("command")
    if not isinstance(name, str) or stage not in STAGES:
        raise NdfSettingsError(f"steps の行の name か stage（{', '.join(STAGES)}）が違う: {raw!r}")
    if not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command):
        raise NdfSettingsError(f"steps の {name} の command は空でない文字列の配列")
    timeout = _value(raw, "timeout_seconds", DEFAULT_TIMEOUT)
    if not isinstance(timeout, (int, float)) or timeout <= 0:
        raise NdfSettingsError(f"steps の {name} の timeout_seconds は正の数")
    github_auth = _value(raw, "github_auth", False)
    if not isinstance(github_auth, bool) or (github_auth and stage != "report"):
        raise NdfSettingsError(f"steps の {name} の github_auth は真偽で、真にできるのは段階 report だけ")
    writes = tuple(plugins_mod.repo_path(w) for w in _strings(raw, "writes", ()))  # git の表記で照らす
    return Step(name, stage, tuple(command), writes, float(timeout), github_auth)


def _queue_section(raw: dict) -> dict:
    """設定に書いてある `queue`。"""
    queue = _value(raw, "queue", {})
    if not isinstance(queue, dict):
        raise NdfSettingsError(f"queue は {', '.join(_PUBLIC_QUEUE)} を持つオブジェクト")
    return queue


def _queue_settings(raw: dict) -> dict:
    """`queue` の値（書かないキーは既定。無くしたキーは除く）。"""
    queue = {k: v for k, v in _queue_section(raw).items() if k not in _UNUSED_QUEUE_KEYS}
    if unknown := sorted(set(queue) - set(_PUBLIC_QUEUE)):
        raise NdfSettingsError(f"queue に知らないキーがある（{settings.UNKNOWN}）: {', '.join(unknown)}")
    for key, value in queue.items():
        if (wrong := settings.shape_error(value, _SCHEMA["queue"]["properties"][key])) is not None:
            raise NdfSettingsError(f"queue.{key} の値が使えない（{wrong}）: {value!r}")
    return {**QUEUE_DEFAULTS, **queue}


def unused_text(names: Sequence[str]) -> str:
    """書いてあるが使わない設定 `names` を知らせる文。"""
    return f"{places.file_relpath('release')} の {'・'.join(names)} は、無くしたので使わない設定である（書いてあっても動きは変わらない。消してよい）"


def _parse(raw: dict, root: Path) -> NdfSettings:
    if raw.get("version") != READABLE_VERSION:
        raise NdfSettingsError(f"設定の version が {READABLE_VERSION} でない: {raw.get('version')!r}")
    removed = renames.old_keys_detail("release", raw, root)
    if removed:
        raise NdfSettingsError(removed)
    steps = _value(raw, "steps", [])
    if not isinstance(steps, list):
        raise NdfSettingsError("steps は配列")
    flag = _value(raw, "bump_undistributed", False)
    if not isinstance(flag, bool):
        raise NdfSettingsError("bump_undistributed は真偽")
    debt = _value(raw, "debt", {})
    if not isinstance(debt, dict) or set(debt) - set(_PUBLIC_DEBT):
        raise NdfSettingsError(f"debt は {', '.join(_PUBLIC_DEBT)} を持つオブジェクト")
    exclude = [*DEBT_DEFAULTS["exclude"], *_strings(debt, "exclude", ())]  # 既定（テストと文書）へ足す。上書きで外さない（#5822）
    return NdfSettings(
        tuple(_step(s) for s in steps),
        _strings(raw, "undistributed", ()),
        flag,
        {**DEBT_DEFAULTS, **debt, "exclude": exclude},
        _queue_settings(raw),
        tuple(f"queue.{k}" for k in _UNUSED_QUEUE_KEYS if k in _queue_section(raw)),
        raw,
    )


def load(root: Path) -> NdfSettings:
    """設定を読む。無ければ既定の設定。"""
    path = path_of(root)
    if not path.is_file():
        return NdfSettings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise NdfSettingsError(f"{path} を読めない: {exc}") from None
    if not isinstance(raw, dict):
        raise NdfSettingsError(f"{path} が JSON のオブジェクトでない")
    return _parse(raw, root)


def load_at(repo_git: git_mod.Git, commit: str, *, skip_dropped: bool = False) -> NdfSettings:
    """コミット `commit` の設定を、作業場所へ取り出さずに読む（git の起動は 1 回）。無ければ既定の設定。

    `--prs` で PR を入れて組むときに、固定した本番ブランチの先頭の設定を読むのに使う（PR 5177 の r7-7）。

    `skip_dropped` は、外したキーを除いて読む。外したキーに当たる値（`debt`・`queue`）を使わない組み立てが、キーを消す変更そのものを
    出すときに、まだキーの残る本番ブランチの設定で止まらないようにする（#7759）。"""
    rel = places.file_relpath("release")
    (blob,) = repo_git.blobs(f"{commit}:{rel}")
    if blob is None:
        return NdfSettings()
    try:
        raw = json.loads(blob.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NdfSettingsError(f"{commit[:12]} の {rel} を読めない: {exc}") from None
    if not isinstance(raw, dict):
        raise NdfSettingsError(f"{commit[:12]} の {rel} が JSON のオブジェクトでない")
    return _parse(renames.without_dropped("release", raw) if skip_dropped else raw, repo_git.workdir())


def step_env(environ: Mapping[str, str], github_auth: bool = False) -> dict[str, str]:
    """設定の手順へ渡す環境変数。GitHub の認証の値（`github.TOKEN_ENV`）と、環境変数で渡す git の設定（`GIT_CONFIG_*`。
    workflow が送り先の認証のヘッダーを入れる）を消す。手順は承認の前のブランチの設定のコマンドなので、リリースの書き込みの
    トークンを渡さない。`github_auth` が真の報告の手順にだけ、GitHub の認証の値を残す（非公開のリポジトリを読む。#6125）。"""
    dropped = () if github_auth else github_mod.TOKEN_ENV
    return {k: v for k, v in environ.items() if k not in dropped and not k.startswith(_GIT_CONFIG_ENV)}


def _launch(root: Path, step: Step, version: str) -> subprocess.CompletedProcess[str]:
    """設定の手順を 1 つ流す（`step_env` の環境で）。起動できない・時間切れは `StepFailed`。"""
    argv = [part.replace(VERSION_PLACEHOLDER, version) for part in step.command]
    env = step_env(os.environ, step.github_auth)
    try:
        return subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=step.timeout, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise StepFailed(f"手順 {step.name} を流せない: {exc}") from None


def run_step(root: Path, step: Step, version: str) -> None:
    """設定の手順を 1 つ流す。失敗は `StepFailed`（標準エラーの末尾を添える）。"""
    done = _launch(root, step, version)
    if done.returncode != 0:
        raise StepFailed(f"手順 {step.name} が終了コード {done.returncode} で失敗: {done.stderr.strip()[-500:]}")


def report_text(root: Path, step: Step, version: str) -> str:
    """段階 `report` の手順を流し、標準出力を返す。失敗しても止めず、失敗したことを書いた文を返す（#5782）。"""
    try:
        done = _launch(root, step, version)
    except StepFailed as exc:
        return str(exc)
    if done.returncode != 0:
        return f"手順 {step.name} が終了コード {done.returncode} で失敗した: {done.stderr.strip()[-500:]}"
    return done.stdout.strip()
