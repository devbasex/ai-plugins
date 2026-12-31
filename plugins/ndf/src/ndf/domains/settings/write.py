"""`ndf settings set`・`unset`・`receive`: 1 つのスコープのファイルへ値を書き、書いた記録を残す（#6247。設計は docs/ndf/detail/settings.md）。

書く前に、キー・スコープ・値の形・秘密の形・ファイルの中身のハッシュを確かめ、1 つでも外れれば何も書かない。書くときは、ファイルごとの排他の中で
読み直し、渡したキーだけを替えて、一時ファイルから置き換える（違うキーを同時に書いても互いを消さない）。`set` に渡した
同じファイルの複数のキーは、1 回の置き換えで書く（必須のキーが複数あるファイルを、無い状態から作れる。#7847）。値を解くのは `ndf.core.settings`。
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from filelock import FileLock
from jsonschema import Draft202012Validator

from ndf import contracts, identity
from ndf.adapters import secret_lines
from ndf.contracts import internal, limits, result
from ndf.core import places
from ndf.core import settings as core
from ndf.domains.ask import setting_choice
from ndf.domains.records import jsonl
from ndf.domains.settings import scopes

# 書くときのインデント（人が書いた .ndf/ の実物と同じ）
INDENT = 2
# 排他の待ちの上限（短い書き込み）
LOCK_LIMIT = "locks.append"
# 新しく作るファイルの中身。形のバージョンを受けないリポジトリのファイル（estimate.json・runtimes.json）では空にする（`_new_file`）
NEW_FILE = {"version": 1}
# 消すことを表す値（`Edit` の値）
UNSET: Any = object()
# 前のバージョンが状態の保存先に覚えた値を移したときの、書いた記録の書いた人
ADOPTED_BY = "ndf（前のバージョンの値を移した）"


class Refused(Exception):
    """書かずに断る。`kind` は停止理由の種類（`refused` は決まりで断った、`invalid` は入力の誤り）。`revision` は断ったときのファイルの中身のハッシュ。"""

    def __init__(self, kind: str, detail: str, revision: Optional[str] = None) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.revision = revision


class Unrecorded(Exception):
    """設定のファイルは書き終えたが、書いた記録へ 1 行を足せなかった。`items` は、記録の無い書いた結果 JSON の項目。"""

    def __init__(self, path: Path, items: list[dict[str, Any]], cause: Exception) -> None:
        what = f"{'・'.join(i['key'] for i in items)} の変更" if "key" in items[0] else "設定のコピー"
        super().__init__(f"{what}は {path} へ書き終えたが、変更の記録（settings-changes）は残っていない: {cause}")
        self.items = items


@dataclass(frozen=True)
class Target:
    """書く先: スコープ・ファイル・ファイルの中の位置・ファイルの全体を確かめるスキーマ（リポジトリのファイルだけ）。"""

    scope: str
    path: Path
    at: tuple[str, ...]
    whole: Optional[dict[str, Any]]


@dataclass(frozen=True)
class Edit:
    """書くこと 1 つ: キー `found` の値を、書く先 `place` へ置く（`value` が `UNSET` なら除く）。"""

    found: core.Definition
    place: Target
    value: Any


@dataclass(frozen=True)
class Change:
    """書いた結果。`existed` は前に値があったか。`changed` が偽なら、この値を書き換えていない（同じ値・消す値が無い）。"""

    target: Target
    previous: Any
    existed: bool
    value: Any
    changed: bool
    revision: Optional[str]


@dataclass(frozen=True)
class Terms:
    """書くときの条件。`if_revision` は、書く前のファイルの中身のハッシュ（違えば断る。None なら比べない）。`by` は記録に残す書いた人（`writer_name`）。
    `choice` は、人が値を選んだ質問の ID（AI の中から守りに関わる設定を書くときに必要。`setting_choice`）。"""

    if_revision: Optional[str] = None
    by: Optional[str] = None
    choice: Optional[str] = None


# 条件を付けずに書く（ハッシュを比べず、書いた人は OS の利用者）
NO_TERMS = Terms()


def settings_text(data: Any) -> str:
    return json.dumps(data, indent=INDENT, ensure_ascii=False) + "\n"


def replace_file(path: Path, text: str) -> None:
    """同じディレクトリの一時ファイルへ書いてから付け替える（書きかけのファイルを読ませない）。"""
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# --- 書く先 ---


def write_target(opened: core.Settings, found: core.Definition, scope: str, own: bool = False) -> Target:
    """キー `found` をスコープ `scope` に書くときの書く先。書けなければ `Refused`。`own` は NDF のコマンドが自分で覚える値（`_scope_writable`）。"""
    _scope_writable(opened, found, scope, own)
    key, rules = found.key, found.rules
    if scope not in rules.scopes:
        raise Refused("refused", f"{key} は {scope} に置けない（置けるスコープ: {'・'.join(rules.scopes)}）")
    if rules.class_ == core.COMMAND:
        where = f"{core.SETTINGS_DIR}/{found.file}"
        raise Refused("refused", f"{key} はコマンドになるキーなので ndf settings から書けない。人が {where} を直し、Pull Request で入れる")
    if rules.writer is not None:
        raise Refused("refused", f"{key} は {rules.writer} で書く")
    if rules.pending:
        raise Refused("refused", f"{key} を使う側は、まだこの設定を読まない。読み手を移したバージョンから書ける")
    if rules.class_ == core.GUARD and scope == core.REPO and opened.top == opened.main:
        detail = f"{key} は守りのキーなので、メインディレクトリでは書かない（Pull Request を通らずに効くため）。worktree で書き、マージする"
        raise Refused("refused", detail)
    if scope in core.HOST_SCOPES:
        return Target(scope, core.scope_dir(opened.env) / f"{scope}.json", tuple(key.split(".")), None)
    assert opened.top is not None and opened.main is not None
    if scope == core.LOCAL:
        return Target(scope, _local_file(opened.main, found.file), found.pointer, None)
    return Target(scope, opened.top / core.SETTINGS_DIR / found.file, found.pointer, core.file_schema(found.file))


def _scope_writable(opened: core.Settings, found: core.Definition, scope: str, own: bool) -> None:
    """スコープ `scope` のファイルを、この場所から `set`・`unset` で書けるか。書けなければ `Refused`。

    `own`（`ndf supervisor --concurrency`・`ndf relay cap` が覚える値）は、コンテナの中でも所有PC のコピーへ書く。次の `receive` で PC の値に戻る。
    公開の設定から外したキーは、コンテナの外ならユーザーのファイルからも消せる（#7719）。"""
    reasons = {
        core.DEFAULT: "既定の値は NDF のリリース対象が持ち、書き換えない",
        core.LAUNCH: "起動ごとの値はファイルに書かず、環境変数か引数で渡す",
        core.USER: "ユーザーの設定は外の管理の場が SSOT で、ndf settings receive --scope user だけが置き換える",
        core.CONTAINER: scopes.RETIRED_GUIDE,
    }
    if core.in_container(opened.env) and not own:
        reasons[core.PC] = "コンテナの中の所有PC の設定はコピーで、PC で書いて ndf settings receive --scope pc で渡す"
    if scope in (core.REPO, core.LOCAL) and opened.top is None:
        reasons[scope] = "リポジトリの外なので、リポジトリと個人設定のスコープが無い"
    if found.key in core.gone_keys() and not core.in_container(opened.env):
        del reasons[core.USER]
    if scope in reasons:
        raise Refused("refused", f"{scope} には書けない: {reasons[scope]}")


def _local_file(main: Path, file: str) -> Path:
    """個人設定のファイル（`.ndf/<名前>.local.json`）。git から外す行を `.git/info/exclude` に用意する。表に無いファイルは書かない。"""
    name = f"{file.removesuffix('.json')}.local.json"
    row = next((r for r in _ndf_files() if r["location"] == "ndf-main" and r["path"] == name and not r["tracked"]), None)
    if row is None:
        raise Refused("refused", f"個人設定のファイル {name} を git から外す決まりが無いので書かない")
    try:
        return places.prepare_file(row["id"], main)
    except places.PlaceError as exc:
        raise Refused("invalid", f"{name} を git から外せない: {exc}") from exc


def _ndf_files() -> list[dict[str, Any]]:
    return contracts.load_json("domains/ndf-files.json")["rows"]


# --- 値 ---


def parse_value(raw: str, found: core.Definition) -> Any:
    """引数の値。文字列のキーならそのまま、ほかは JSON として読む。読めなければ `Refused`（invalid）。"""
    if found.schema.get("type") == "string":
        return raw
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise Refused("invalid", f"{found.key} の値を JSON として読めない（{exc.msg}）") from exc


def check_value(value: Any, found: core.Definition) -> None:
    """値が秘密の形でなく、キーのスキーマの全体に合うか。外れれば `Refused`。値は文に出さない。"""
    if secret_lines.contains_secret(value):
        raise Refused("refused", f"{found.key} の値が秘密（token・API キー）の形に当たるので書かない。秘密は今の保存先のまま使う")
    errors = value_errors(value, found)
    if errors:
        raise Refused("invalid", f"{found.key} の値がスキーマに合わない: {'; '.join(errors)}")


def value_errors(value: Any, found: core.Definition) -> list[str]:
    """値がキーのスキーマの全体に合わない所（`<場所>: <理由>`）。空なら合う。"""
    schema = core.file_schema(found.file)
    node = {**found.schema, "$defs": schema["$defs"]} if "$defs" in schema else found.schema
    errors = contracts.validator_errors(Draft202012Validator(node), value)
    wrong = core.shape_error(value, found.schema)
    return errors if wrong is None or errors else [wrong]


# --- ファイル ---


def settings_lock(path: Path, main: Optional[Path]) -> FileLock:
    """ファイル `path` の排他。リポジトリのファイル（`main` を渡す）の錠は `.ndf/var/locks` に置き、追跡する `.ndf/` に残さない。"""
    if main is not None:
        folder = places.prepare_locks(main)
        name = f"settings-{hashlib.sha256(str(path).encode()).hexdigest()[:16]}.lock"
    else:
        folder = path.parent
        folder.mkdir(parents=True, exist_ok=True)
        name = f".{path.name}.lock"
    return FileLock(str(folder / name), timeout=limits.seconds(LOCK_LIMIT))


def _new_file(whole: Optional[dict[str, Any]]) -> dict[str, Any]:
    """新しく作るファイルの中身。ファイルの全体のスキーマ `whole` があれば、スキーマが受けるキーだけにする。"""
    return {k: v for k, v in NEW_FILE.items() if whole is None or k in whole["properties"]}


def _load_for_write(path: Path, whole: Optional[dict[str, Any]] = None) -> tuple[Optional[bytes], dict[str, Any]]:
    """ファイルの中身（無ければ None と新しいファイルの中身 `_new_file`）。JSON のオブジェクトでなければ `Refused`。"""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, _new_file(whole)
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise Refused("invalid", f"{path} の JSON が壊れている: {exc}") from exc
    if not isinstance(data, dict):
        raise Refused("invalid", f"{path} の最上位がオブジェクトでない")
    return raw, data


def _with_value(data: dict[str, Any], at: tuple[str, ...], value: Any) -> dict[str, Any]:
    """`data` の位置 `at` に `value` を置いた写し。途中のオブジェクトは作る。"""
    if len(at) == 1:
        return {**data, at[0]: value}
    below = data[at[0]] if at[0] in data else {}
    if not isinstance(below, dict):
        raise Refused("invalid", f"{at[0]} がオブジェクトでない")
    return {**data, at[0]: _with_value(below, at[1:], value)}


def _removed_at(data: dict[str, Any], at: tuple[str, ...]) -> dict[str, Any]:
    """`data` から位置 `at` を除いた写し。空になった途中のオブジェクトも除く。"""
    if len(at) == 1:
        return {k: v for k, v in data.items() if k != at[0]}
    below = _removed_at(data[at[0]], at[1:])
    return {k: v for k, v in data.items() if k != at[0]} if not below else {**data, at[0]: below}


def write_values(
    opened: core.Settings,
    edits: Sequence[Edit],
    if_revision: Optional[str],
    before_write: Callable[[], None],
) -> list[Change]:
    """同じファイルへ書く `edits` を、1 回の置き換えで書く。ファイルの中身のハッシュが `if_revision` と違えば `Refused`。
    `before_write` は、確かめが全部通り、ファイルを替える直前に呼ぶ。"""
    place = edits[0].place
    with settings_lock(place.path, opened.main if place.scope in (core.REPO, core.LOCAL) else None):
        raw, data = _load_for_write(place.path, place.whole)
        revision = None if raw is None else core.revision_of(raw)
        if if_revision is not None and if_revision != revision:
            shown = "無い" if revision is None else revision
            raise Refused("refused", f"{place.path} は読んだ後に変わった（今のハッシュ: {shown}）。読み直してから書く", revision)
        before = [core.value_at(data, e.place.at) for e in edits]
        after = data
        for edit in edits:
            after = _edited(after, edit)
        if after == data and raw is not None:
            return [Change(e.place, old, existed, e.value, False, revision) for e, (existed, old) in zip(edits, before)]
        if place.whole is not None:
            _check_whole(place.path, place.whole, after, edits)
        before_write()
        text = settings_text(after)
        place.path.parent.mkdir(parents=True, exist_ok=True)
        replace_file(place.path, text)
        written = core.revision_of(text.encode("utf-8"))
        return [Change(e.place, old, existed, e.value, not existed or old != e.value, written) for e, (existed, old) in zip(edits, before)]


def _edited(data: dict[str, Any], edit: Edit) -> dict[str, Any]:
    """`data` に `edit` を行った写し。消す値が無ければ `data` のまま。"""
    if edit.value is not UNSET:
        return _with_value(data, edit.place.at, edit.value)
    existed, _ = core.value_at(data, edit.place.at)
    return _removed_at(data, edit.place.at) if existed else data


def _check_whole(path: Path, whole: dict[str, Any], after: dict[str, Any], edits: Sequence[Edit]) -> None:
    """書いた後の中身 `after` がファイルの全体のスキーマに合わなければ `Refused`。必須のキーが足りなければ、その名前と打ち方を添える。"""
    validator = Draft202012Validator(whole)
    errors = contracts.validator_errors(validator, after)
    if not errors:
        return
    detail = f"書いた後の {path} がスキーマに合わないので、何も書いていない: {'; '.join(errors)}"
    lacking = _lacking_keys(validator, after, edits[0].found.file)
    if lacking and all(e.value is not UNSET for e in edits):
        pairs = " ".join(f"{key} <値>" for key in [*(e.found.key for e in edits), *lacking])
        detail += f"。足りないキー: {'・'.join(lacking)}。まとめて渡す: ndf settings set {pairs} --scope {edits[0].place.scope}"
    raise Refused("invalid", detail)


def _lacking_keys(validator: Draft202012Validator, data: dict[str, Any], file: str) -> list[str]:
    """ファイル `file` の中身 `data` に足りない、必須のキーの名前。"""
    missing = {
        (*error.absolute_path, name)
        for error in validator.iter_errors(data)
        if error.validator == "required"
        for name in error.validator_value
        if name not in error.instance
    }
    return [key for key, d in core.definitions().items() if d.file == file and d.pointer in missing]


# --- 受け取る ---


def check_copy(data: Any) -> list[str]:
    """`receive` が受け取る中身を確かめ、この NDF が知らないキーの名前を返す。外れれば `Refused`（何も書かない）。"""
    if not isinstance(data, dict):
        raise Refused("invalid", "受け取った中身の最上位がオブジェクトでない")
    allowed = core.file_schema(core.SHARED_FILE)["properties"]["version"]["enum"]
    if data.get("version") not in allowed:
        raise Refused("invalid", f"受け取った中身の version {data.get('version')!r} を知らない（読めるのは {allowed}）")
    if core.COPIED in data and not isinstance(data[core.COPIED], dict):
        raise Refused("invalid", f"受け取った中身の {core.COPIED} がオブジェクトでない")
    if secret_lines.contains_secret(data):
        raise Refused("refused", "受け取った中身に秘密（token・API キー）の形に当たる値があるので書かない。秘密は今の保存先のまま使う")
    _refuse_gone(data)
    for key, found in core.definitions().items():
        try:
            present, value = core.value_at(data, key.split("."))
        except core.SettingsError as exc:
            raise Refused("invalid", f"受け取った中身の {exc}") from exc
        if not present:
            continue
        if found.rules.class_ != core.NORMAL:
            raise Refused("refused", f"{key} は守りかコマンドのキーなので、ユーザー・所有PC に置けない")
        errors = value_errors(value, found)
        if errors:
            raise Refused("invalid", f"受け取った中身の {key} がスキーマに合わない: {'; '.join(errors)}")
    return core.unknown_names(data)


def _refuse_gone(data: dict[str, Any]) -> None:
    """受け取った中身に、公開の設定から外したキーがあれば `Refused`（#7719）。"""
    lines = []
    for key, row in core.gone_keys().items():
        try:
            present, value = core.value_at(data, key.split("."))
        except core.SettingsError as exc:
            raise Refused("invalid", f"受け取った中身の {exc}") from exc
        if present:
            lines.append(scopes.gone_line(row, value))
    if lines:
        head = "受け取った中身に、公開の設定から外したキーがあるので受け取らない。前のコピーは変えていない"
        raise Refused("refused", "\n".join([head, *lines, "次にすること: 元の設定からこのキーを消して、渡し直す", scopes.ISSUE_GUIDE]))


def receive_scope(scope: str, env: Mapping[str, str]) -> Path:
    """`receive` でコピーを置き換えるファイル。所有PC のコピーはコンテナの中だけに置く（外では pc.json が SSOT）。"""
    if scope == core.PC and not core.in_container(env):
        raise Refused("refused", "コンテナの外では pc.json が所有PC の設定の SSOT なので、受け取らない。ndf settings set --scope pc で書く")
    return core.scope_dir(env) / f"{scope}.json"


def replace_copy(path: Path, data: dict[str, Any], raw: bytes, at: str) -> tuple[Optional[str], str]:
    """コピーの全体を置き換え、（前のハッシュ, 後のハッシュ）を返す。`copied` に、SSOT のハッシュ（受け取った中身のハッシュ）と受け取った時刻を足す。"""
    copied = {**(data[core.COPIED] if core.COPIED in data else {}), "revision": core.revision_of(raw), "received_at": at}
    text = settings_text({**data, core.COPIED: copied})
    with settings_lock(path, None):
        before = path.read_bytes() if path.exists() else None
        replace_file(path, text)
    return (None if before is None else core.revision_of(before)), core.revision_of(text.encode("utf-8"))


# --- 記録 ---


def writer_name(by: Optional[str]) -> str:
    """記録に残す書いた人。`by` が無ければ OS の利用者の名前、名前を引けない環境では `uid:<UID>`。設定のファイルを書き換える前に決める。"""
    if by:
        return by
    try:
        return getpass.getuser()
    except (KeyError, OSError):  # 環境変数が無く、UID がパスワードのデータベースに無い（3.13 からは OSError）
        return f"uid:{os.getuid()}"


def record_change(row: Mapping[str, Any], written: Path, item: dict[str, Any]) -> None:
    """ファイル `written` を書いた記録へ 1 行足す。足せなければ、書いた結果の項目 `item` を持つ `Unrecorded`。"""
    record_changes([(row, item)], written)


def record_changes(rows: Sequence[tuple[Mapping[str, Any], dict[str, Any]]], written: Path) -> None:
    """ファイル `written` を書いた記録へ、`rows`（記録の行と、書いた結果の項目）を順に足す。足せなければ、残りの項目を持つ `Unrecorded`。"""
    for done, (row, _) in enumerate(rows):
        full = {**row, "path": str(written), "ndf_version": identity.version_of(identity.ROOT)}
        try:
            jsonl.append_locked(places.file_path("settings-changes", Path.cwd()), full, kind="settings-changes")
        except (OSError, internal.InternalError, places.PlaceError) as exc:  # OSError は錠の時間切れを含む
            raise Unrecorded(written, [item for _, item in rows[done:]], exc) from exc


# --- 結果 ---


def refused_result(exc: Exception) -> dict[str, Any]:
    """書かずに断った理由の結果 JSON。"""
    if isinstance(exc, Refused):
        metrics = {} if exc.revision is None else {"metrics": {**scopes.stamp(), "revision": exc.revision}}
        return result.stopped(scopes.TOOL, exc.kind, exc.detail, **metrics)
    return result.stopped(scopes.TOOL, "invalid", str(exc))


def unrecorded_result(tool: str, exc: Unrecorded, items: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """書き終えたが記録が残っていないことを出す、サブコマンド `tool` の結果 JSON。"""
    gap = {"kind": "record", "name": "settings-changes", "reason": str(exc)}
    return result.stopped(tool, "incomplete", str(exc), items=items, gaps=[gap])


def change_item(key: str, change: Change) -> dict[str, Any]:
    """書いた結果 1 つの、結果 JSON の項目。"""
    item: dict[str, Any] = {"kind": "setting-change", "key": key, "scope": change.target.scope, "path": str(change.target.path)}
    if change.existed:
        item["previous"] = secret_lines.masked_value(change.previous)
    if change.value is not UNSET:
        item["value"] = change.value
    return {**item, "changed": change.changed, "revision": change.revision}


def change_key(opened: core.Settings, key: str, scope: str, value: Any, terms: Terms = NO_TERMS) -> Change:
    """確かめてから、キー `key` の値 `value`（`UNSET` なら消す）をスコープ `scope` のファイルへ書き、変わったら記録を残す。

    書けなければ `Refused`、今のファイルが読めないか形が違えば `core.SettingsError`、書いた後に記録を残せなければ `Unrecorded`。"""
    return change_keys(opened, {key: value}, scope, terms)[0]


def change_keys(opened: core.Settings, values: Mapping[str, Any], scope: str, terms: Terms = NO_TERMS) -> list[Change]:
    """`change_key` を、同じファイルに置く複数のキー `values`（キー → 値）へまとめて行う。1 つでも書けなければ、どれも書かない。"""
    edits = []
    for key, value in values.items():
        found = core.definition(key)
        opened.resolve(key)  # 今のファイルが読めて形が合うことを、書く前に確かめる
        edits.append(Edit(found, write_target(opened, found, scope), value))
    files = sorted({str(e.place.path) for e in edits})
    if len(files) > 1:
        raise Refused("invalid", f"まとめて書けるのは、同じファイルのキーだけなので、何も書いていない（書く先: {'・'.join(files)}）")
    return commit_changes(opened, edits, terms)


def remember(env: Mapping[str, str], key: str, value: Any) -> Change:
    """NDF のコマンド（`ndf supervisor --concurrency`・`ndf relay cap`）が覚える値を、所有PC へ書く（`UNSET` なら消す）。

    コンテナの中では所有PC のコピーへ書き、次の `ndf settings receive --scope pc` で PC の値に戻る（#6435）。書けなければ `Refused`。"""
    opened = core.Settings(None, None, env)
    found = core.definition(key)
    opened.resolve(key)
    return commit_change(opened, found, write_target(opened, found, core.PC, own=True), value)


def commit_change(opened: core.Settings, found: core.Definition, place: Target, value: Any, terms: Terms = NO_TERMS) -> Change:
    """確かめた書く先 `place` へ値を書き、変わったら記録を残す。記録を残せなければ `Unrecorded`。"""
    return commit_changes(opened, [Edit(found, place, value)], terms)[0]


def commit_changes(opened: core.Settings, edits: Sequence[Edit], terms: Terms) -> list[Change]:
    """同じファイルへ書く `edits` を 1 回で書き、変わったキーごとに記録を残す。記録を残せなければ `Unrecorded`。"""
    for edit in edits:
        if edit.value is not UNSET:
            check_value(edit.value, edit.found)
    who = writer_name(terms.by)
    try:
        claims = [_choice_claim(opened, edit, terms.choice) for edit in edits]

        def spend() -> None:
            for claim in claims:
                if claim is not None:
                    claim.spend()

        changes = write_values(opened, edits, terms.if_revision, spend)
    except setting_choice.Refused as exc:
        raise Refused("refused", str(exc)) from exc
    done = zip(edits, claims, changes)
    rows = [(_change_row(e, claim, c, who), change_item(e.found.key, c)) for e, claim, c in done if c.changed]
    record_changes(rows, edits[0].place.path)
    return changes


def _choice_claim(opened: core.Settings, edit: Edit, choice: Optional[str]) -> Optional[setting_choice.Claim]:
    """`edit` を書いてよいと人が選んだ記録。必要の無い設定なら None。"""
    wanted = {setting_choice.UNSET: True} if edit.value is UNSET else {setting_choice.VALUE: edit.value}
    return setting_choice.claim_choice(opened.main or edit.place.path.parent, edit.found.key, wanted, choice, opened.env)


def _change_row(edit: Edit, claim: Optional[setting_choice.Claim], change: Change, who: str) -> dict[str, Any]:
    """書いた記録の 1 行。"""
    row = {"action": "set" if edit.value is not UNSET else "unset", "scope": edit.place.scope, "key": edit.found.key, "by": who}
    row |= {"before": secret_lines.masked_value(change.previous)} if change.existed else {}
    row |= {"after": edit.value} if edit.value is not UNSET else {}
    row |= {"approval": claim.approval} if claim is not None and claim.approval is not None else {}
    return row


def adopt(opened: core.Settings, key: str, scope: str, value: Any) -> bool:
    """NDF の前のバージョンが状態の保存先に覚えた値を、設定へ移す。移す先に既に値があれば移す先の値を残す。移したら真。

    NDF が自分で書いた値なので、利用者に確かめない（コンテナの中でも所有PC のコピーへ移す）。移せない値（形が違う）は `Refused`。"""
    found = core.definition(key)
    if any(w.scope == scope for w in opened.written(found)):
        return False
    opened.resolve(key)
    return commit_change(opened, found, write_target(opened, found, scope, own=True), value, Terms(by=ADOPTED_BY)).changed


def adopt_retired(env: Mapping[str, str], key: str) -> bool:
    """廃止したコンテナのスコープのファイルに NDF のコマンドが覚えたキー `key` の値があれば、所有PC へ移し、コンテナのファイルから消す（#6435）。

    所有PC に既に値があれば所有PC の値を残す。移したら真。移せない値（形が違う・ファイルが壊れている）は `Refused`。"""
    path = core.retired_path(env)
    raw, data = _load_for_write(path)
    at = tuple(key.split("."))
    present, value = core.value_at(data, at)
    if raw is None or not present:
        return False
    opened = core.Settings(None, None, env)
    moved = adopt(opened, key, core.PC, value)
    commit_change(opened, core.definition(key), Target(core.CONTAINER, path, at, None), UNSET, Terms(by=ADOPTED_BY))
    return moved


def _write_keys(root: Path, values: Mapping[str, Any], scope: str, terms: Terms) -> dict[str, Any]:
    """`set` と `unset` の共通: 確かめて書き、記録を残し、前の値と次に効く値を返す。"""
    try:
        changes = change_keys(scopes.opened_at(root), values, scope, terms)
        now = scopes.opened_at(root)
        effective = [now.resolve(key) for key in values]
    except (Refused, core.SettingsError, internal.InternalError) as exc:
        return refused_result(exc)
    verb = "書いた" if any(c.changed for c in changes) else "書き換えるものが無かった"
    deciding = "・".join(dict.fromkeys(e.scope for e in effective))
    summary = f"{'・'.join(values)} を {scope} に{verb}。次に効くのは {deciding} の値"
    items = [*(change_item(key, c) for key, c in zip(values, changes)), *(scopes.value_item(e) for e in effective)]
    return result.result(scopes.TOOL, result.OK, summary, items, {**scopes.stamp(), "revisions": now.revisions})


def set_value(root: Path, key: str, raw: str, scope: str, terms: Terms = NO_TERMS, more: Sequence[str] = ()) -> dict[str, Any]:
    """キー `key` の値 `raw`（文字列のキーならそのまま、ほかは JSON）を、スコープ `scope` のファイルへ書く。
    `more` は、同じファイルへ 1 回で書くほかのキーと値を、交互に並べたもの。"""
    keys, raws = [key, *more[::2]], [raw, *more[1::2]]
    try:
        if len(keys) != len(raws):
            raise Refused("invalid", f"キーと値の組で渡す。{keys[-1]} の値が無いので、何も書いていない")
        if len(set(keys)) < len(keys):
            raise Refused("invalid", "同じキーを 2 回渡しているので、何も書いていない")
        values = {k: parse_value(v, core.definition(k)) for k, v in zip(keys, raws)}
    except (Refused, core.SettingsError) as exc:
        return refused_result(exc)
    return _write_keys(root, values, scope, terms)


def unset_value(root: Path, key: str, scope: str, terms: Terms = NO_TERMS) -> dict[str, Any]:
    """キー `key` の値を、スコープ `scope` のファイルから消す。値が無ければ何も書かない。
    公開の設定から外したキーも消せる（#7719）。"""
    if key in core.gone_keys():
        return _unset_gone(root, core.gone_keys()[key].definition, scope, terms)
    return _write_keys(root, {key: UNSET}, scope, terms)


def _unset_gone(root: Path, found: core.Definition, scope: str, terms: Terms) -> dict[str, Any]:
    """外したキーを消す。定義が無いので、次に効く値は返さない。"""
    try:
        opened = scopes.opened_at(root)
        # 消すだけなので、同じファイルに残るほかの外したキーを理由に断らないよう、ファイルの全体は確かめない
        place = replace(write_target(opened, found, scope), whole=None)
        change = commit_change(opened, found, place, UNSET, terms)
    except (Refused, core.SettingsError, internal.InternalError) as exc:
        return refused_result(exc)
    verb = "消した" if change.changed else "書いていないので、何も変えていない"
    summary = f"公開の設定から外したキー {found.key}（{scope}）: {verb}"
    return result.result(scopes.TOOL, result.OK, summary, [change_item(found.key, change)], scopes.stamp())


def receive_copy(scope: str, raw: bytes, by: Optional[str] = None) -> dict[str, Any]:
    """ユーザーか所有PC の設定のコピーの全体 `raw` を確かめて置き換える。知っているキーの形が違えば、全体を断り前のコピーを残す。"""
    env = os.environ
    try:
        path = receive_scope(scope, env)
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise Refused("invalid", f"受け取った中身の JSON が壊れている: {exc}") from exc
        unknown = check_copy(data)
        who = writer_name(by)
        before, after = replace_copy(path, data, raw, jsonl.now())
        item = {"kind": "settings-copy", "scope": scope, "path": str(path), "revision": after}
        record_change({"action": "receive", "scope": scope, "by": who, "revision_before": before, "revision_after": after}, path, item)
        opened = core.Settings(None, None, env)
        listed = [scopes.unknown_item(u) for u in opened.unknown() if u.written.scope == scope]
        copied = opened.copied()
    except (Refused, core.SettingsError, internal.InternalError) as exc:
        return refused_result(exc)
    note = f"。この NDF が知らないキーが {len(unknown)} 個あり、使わない" if unknown else ""
    metrics = {**scopes.stamp(), "revisions": opened.revisions, "copied": copied}
    return result.result(scopes.TOOL, result.OK, f"{scope} の設定のコピーを置き換えた{note}", [item, *listed], metrics)
