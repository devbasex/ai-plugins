"""自分のディレクトリ・プラグイン名・Skill の前置き・状態の保存先を求める（docs/specifications/ndf-rebuild.md の決定 75・79）。

プラグイン名は `plugin.json` の `name` だけから求め、コードは自分の名前を文文字列で持たない。
入れ替えで書き換えるのは `plugin.json` 2 本の `name` と `version` だけになる。

プラグインの根は、このファイルの位置（`ROOT`）の 1 通りで求める。コントラクトの表（`ndf.contracts`）も同じ `ROOT` を読む。
環境変数 `CLAUDE_PLUGIN_ROOT` は根を決めず、自分の根と同じかを確かめるだけに使う。違えば（ほかのプラグインの
hook の子として動いたなど）`PluginIdentity.foreign_root` に残す（#3367）。
`bin/ndf` は子へ自分の根を渡す前に、呼び出し元の値を `NDF_CALLER_PLUGIN_ROOT` へ写す。それがあれば（空でも）
そちらを呼び出し元の値として確かめる。

状態の保存先の用意（`prepare_state_dir`）は、保存先を作り、形のバージョンのファイル `format.json` が無ければ置く。
`format.json` は一時の名前で書いてから置き換える（`os.replace`）ので、途中で落ちても中身の半端な `format.json` は残らない。
"""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

# プラグインの根（このファイルから 3 つ上）。根を求めるのはここだけ
ROOT = Path(__file__).resolve().parents[2]
# 入れ替え（S2）の後のプラグイン名（docs/specifications/ndf-rebuild.md の決定 101）。検査の I1 は今の名前とこの名前の両方を検証する
FINAL_NAME = "ndf"
# worker（`ndf worker run`）が起動する子へ作業種別を渡す環境変数。hook の guard はこれで worker の中かを見分ける（#3112）
WORKER_KIND_ENV = "NDF_WORKER_KIND"
# worker（`ndf worker run`）が開いた結果の保存先を、子の `ndf contracts emit --out` へ渡す環境変数（`<st_dev>:<st_ino>:<絶対パス>`）。
# 子は同じパスを開き直したとき、開いたディレクトリが親の保持しているものかを突き合わせる（#3877）
WORKER_RESULT_DIR_ENV = "NDF_WORKER_RESULT_DIR"
# プラグイン名から求めない固定の語の表（docs/specifications/ndf-rebuild.md の決定 101）。
# I1 はこの表の定義の行だけを通し、コードはここから引く
FIXED_WORDS = {
    # 利用先のリポジトリの設定の保存先（`.ndf/project.json` など）
    "ndf_settings_dir": ".ndf",
    # エントリポイントのファイル名（`bin/ndf`）と、結果 JSON の next・routes のコマンドの先頭
    "entrypoint": "ndf",
    # 工程の定義の文書の名前空間（`metadata.ndf`・`document.namespace`）
    "workflow_namespace": "ndf",
}
# 利用先のリポジトリの設定（`.ndf/project.json`）のブランチ戦略のセクションの名前（最上位のキー）。コントラクトの改名表の振り分け
# （`contracts.settings_renames`）などが、ここから引く
BRANCH_STRATEGY_SECTION = "branch_strategy"
# マージの承認の証跡のマーカーの語。証跡の行を組む `core.merge_approval` が、ここから引く
MERGE_MARK_WORD = f"{FIXED_WORDS['workflow_namespace']}:merge-approval"
# プラグインの根からの自分の定義（`plugin.json`）の保存先
MANIFEST_REL = Path(".claude-plugin") / "plugin.json"
# 状態の保存先の先頭に置く形のバージョンのファイル
FORMAT_FILE = "format.json"
FORMAT_VERSION = 1


class IdentityError(Exception):
    """`plugin.json` が読めず自分の名前を求められない。`kind` は停止理由の表の語、`paths` はその理由に関わったパス。"""

    def __init__(self, message: str, kind: str = "config_broken", paths: tuple[Path, ...] = ()):
        super().__init__(message)
        self.kind = kind
        self.paths = paths


@dataclass(frozen=True)
class PluginIdentity:
    root: Path
    name: str
    prefix: str
    state_dir: Path
    # `CLAUDE_PLUGIN_ROOT` が自分の根と違うときの、その値。同じか無ければ None
    foreign_root: Optional[Path] = None
    # `name` と同じ 1 回の読み取りで得た自分の定義の中身。バージョンなどを読み直さずに使う（#3909）
    manifest: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)


def entrypoint(root: Path) -> Path:
    """プラグインの根 `root` の下のエントリポイント（`bin/ndf`）。"""
    return root / "bin" / FIXED_WORDS["entrypoint"]


class EnvNameError(LookupError):
    """環境変数のコントラクトが読めないか、キーの行が 1 行でない。"""


def env_name(key: str) -> str:
    """環境変数のコントラクト（`contracts/domains/env.json`）で `key` を持つただ 1 つの行の名前。既定の名前へ戻さない。

    hook の経路から呼ぶので、`ndf.contracts`（jsonschema を読む）を通さずに標準ライブラリで読む。
    """
    names = _env_keys().get(key)
    if names is None or len(names) != 1:
        count = 0 if names is None else len(names)
        raise EnvNameError(f"環境変数のコントラクトのキー {key} の行が {count} 行ある（1 行だけ要る）")
    return names[0]


@lru_cache(maxsize=1)
def _env_keys() -> dict[str, tuple[str, ...]]:
    """キー → そのキーを持つ行の名前（表の順）。1 プロセスに 1 回だけ読む。表の形が違えば `EnvNameError`。"""
    path = ROOT / "contracts/domains/env.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EnvNameError(f"環境変数のコントラクトを読めない（{path}）: {exc}") from exc
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise EnvNameError(f"環境変数のコントラクトの形が違う（{path}）")
    found: dict[str, tuple[str, ...]] = {}
    for row in rows:
        if "key" not in row:
            continue
        key, name = row["key"], row.get("id")
        if not (isinstance(key, str) and key and isinstance(name, str) and name):
            raise EnvNameError(f"環境変数のコントラクトの行の key か id が空でない文字列でない（{path}）")
        found[key] = (*found[key], name) if key in found else (name,)
    return found


def _env_dir(var: str, *default: str) -> Path:
    """環境変数 `var` が空でなければそのパス、空か無ければ HOME の下の `default`。"""
    value = os.environ.get(var, "")
    return Path(value) if value else Path.home().joinpath(*default)


def _state_home(environ: Mapping[str, str]) -> Path:
    """状態の保存先の根（保存先は `<根>/<プラグイン名>`）。環境 `environ` の `NDF_STATE_HOME`・`XDG_STATE_HOME`・`~/.local/state` の順に引く。"""
    for name in ("NDF_STATE_HOME", "XDG_STATE_HOME"):  # 先に引くほうが先
        value = environ.get(name)
        if value:
            return Path(value).expanduser()
    return Path.home() / ".local" / "state"


def state_dir_in(environ: Mapping[str, str]) -> Path:
    """環境 `environ` での状態の保存先（`<_state_home>/<プラグイン名>`。`load` の `state_dir` と同じ規則）。"""
    return _state_home(environ) / load().name


def claude_config_root(environ: Mapping[str, str]) -> Path:
    """Claude Code の設定の保存先。環境 `environ` の `CLAUDE_CONFIG_DIR` が空でなければそれ、空か無ければ `~/.claude`。"""
    value = environ.get("CLAUDE_CONFIG_DIR")
    return Path(value) if value else Path.home() / ".claude"


def _foreign_root(root: Path) -> Optional[Path]:
    # `bin/ndf` が子へ自分の根を渡す前に写した呼び出し元の値（空でも）が、`CLAUDE_PLUGIN_ROOT` より先に効く
    env = os.environ
    names = [name for name in ("NDF_CALLER_PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT") if name in env]
    if not names:
        return None
    env_root = env[names[0]]
    if not env_root or Path(env_root).resolve() == root.resolve():
        return None
    return Path(env_root)


def manifest_path(root: Path) -> Path:
    """プラグインの根 `root` の自分の定義（`MANIFEST_REL`）のパス。"""
    return root / MANIFEST_REL


def read_manifest(root: Path) -> Any:
    """プラグインの根 `root` の自分の定義（`MANIFEST_REL`）を JSON として読む。読めなければ OSError・ValueError をそのまま上げる。"""
    return json.loads(manifest_path(root).read_text(encoding="utf-8"))


def load() -> PluginIdentity:
    """自分の根（`ROOT`）の `plugin.json` を 1 回だけ読んで自分を求め、読んだ中身も持たせる（#3909）。"""
    root = ROOT
    manifest = manifest_path(root)
    try:
        data = read_manifest(root)
        name = data["name"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise IdentityError(f"plugin.json を読めない: {manifest}: {exc}") from exc
    if not isinstance(name, str) or not name:
        raise IdentityError(f"plugin.json の name が文字列でない: {manifest}")
    return PluginIdentity(
        root=root,
        name=name,
        prefix=name + ":",
        state_dir=_state_home(os.environ) / name,
        foreign_root=_foreign_root(root),
        manifest=data,
    )


def name_of(root: Path) -> Optional[str]:
    """任意のプラグインの根 `root` の `plugin.json` の名前。読めなければ None。"""
    return _manifest_value(root, "name")


def version_of(root: Path) -> Optional[str]:
    """任意のプラグインの根 `root` の `plugin.json` のバージョン。読めなければ None。"""
    return _manifest_value(root, "version")


def _manifest_value(root: Path, key: str) -> Optional[str]:
    try:
        data = read_manifest(root)
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めないプラグインの根は None で呼ぶ側へ返す
        return None
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def try_exclusive(fd: int) -> bool:
    """`fd` の排他を待たずに取りにいく。ほかが持っていて取れなければ偽。"""
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:  # noqa: NDF401 ファイル: 排他が取れなければほかが持っている
        return False
    return True


def lock_held(path: Path) -> bool:
    """`path` の排他を誰かが持っていれば真。ファイルが無ければ偽で、ファイルを作らない。取れた排他はすぐ放す。"""
    try:
        fd = _open_existing(path)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 錠が無ければ動いていない
        return False
    try:
        return not try_exclusive(fd)
    finally:
        os.close(fd)


def _open_existing(path: Path) -> int:
    """在る錠のファイルを、作らず切り詰めずに書ける形で開く。書けないファイルだけ読むだけで開く。

    Linux の NFS は `flock` を範囲の錠で真似るため、読むだけで開いたファイルに排他を取れない（EBADF）。"""
    try:
        return os.open(path, os.O_RDWR)
    except PermissionError:  # 書けない錠は読むだけで開く（ローカルの flock はこれで排他を取れる）
        return os.open(path, os.O_RDONLY)


def prepare_state_dir(ident: PluginIdentity) -> Path:
    """状態の保存先を作り、`format.json` が無ければ置いて、保存先のパスを返す。"""
    ident.state_dir.mkdir(parents=True, exist_ok=True)
    _write_format(ident.state_dir)
    return ident.state_dir


def format_tmp(state_dir: Path) -> Path:
    """`format.json` を書く途中の一時ファイル（`.format.json.<pid>.tmp`）。書き込みが中断されると残りうる。"""
    return state_dir / f".{FORMAT_FILE}.{os.getpid()}.tmp"


def holds_data(location: Path) -> bool:
    """保存先に `format.json` を書く途中の一時ファイル（`format_tmp`）のほかのものがあれば真。"""
    return any(not _is_format_tmp(p.name) for p in location.iterdir())


def _is_format_tmp(name: str) -> bool:
    return name.startswith(f".{FORMAT_FILE}.") and name.endswith(".tmp")


def _write_format(state_dir: Path) -> None:
    """`format.json` が無ければ一時の名前で書いてから置き換える（途中で落ちても半端な中身を残さない）。"""
    fmt = state_dir / FORMAT_FILE
    if not fmt.exists():
        tmp = format_tmp(state_dir)
        tmp.write_text(json.dumps({"format": FORMAT_VERSION}) + "\n", encoding="utf-8")
        os.replace(tmp, fmt)
