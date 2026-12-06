"""共有の替え先: 起動できる候補と、確定した替え先の子の環境と起動引数（#3604 #3864 の決定 3・8）。

ラッパーと `ndf plan` の `claude -p` は、どちらもこのモジュールの `target_env` だけで替え先の環境と起動引数を作り、
返った `env`・`argv` と同じ作業ディレクトリで起動する（確かめした組と起動する組を同じにする）。

- 登録済みアカウントは `account_dir.prepare` の後に `session_env.account_env` を当てる（`prepare` が認証の上書きを確かめる）
- 従量の接続（`metered`）は `build` で `session_env.metered_env` を当て、`verify` で実効値を 1 回だけ確かめる
- API キーの設定の従量の接続（キーの子）は、`build` が `--settings` に `api-key-helper metered <指紋>` の `apiKeyHelper` と
  `config-gate` の `ConfigChange` の hook を足し、`target_env` が確かめた設定への固定のファイル（`--pin`）を書く
  （中継の従量の接続と API キーの確定仕様の「環境変数の設定の API キー」「確かめた設定への固定」「反映の前に拒む」）
- 返す理由は値を含まない符号だけである。トークン・キー・接続先の値を返りと理由に入れない（I5）

- 登録簿の API キーの子（`key:<名前>`）は、`key_env` の環境と `api-key-helper <名前> --generation <世代>` の helper で起動し、
  `verify` で既定の接続先だけを許す（詳細設計書の「起動の前の実効値の確かめ」）。`drift` は動いている間の設定の変更を確かめ直す
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shlex
import sys
from pathlib import Path
from typing import Callable, Mapping, NamedTuple, Optional, Sequence, Union

import semver

from ndf import identity
from ndf.adapters import cli_floor
from ndf.adapters.claude import CLAUDE
from ndf.contracts import limits
from ndf.domains.relay import account_decide, account_dir, accounts, claude_args, key_helper, procinfo, session_env
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay.account_decide import KEY_PREFIX

# 従量の接続の確かめで、提供元の選択（PROVIDER_ENV）の外にある変数（実効値が期待値と同じであること）
_CHECKED_VALUES = tuple(k for k in reg.METERED_CHECKED if k not in reg.PROVIDER_ENV)
# helper と config-gate を起動する ndf の実行ファイルの絶対パス（このプラグインの根の `bin/ndf`）
NDF_EXE = str(identity.entrypoint(session_env.NDF_SRC.parent))
# `ConfigChange` の hook の `onFailure` が効く Claude Code のバージョンの下限（別冊の「起動できるバージョン」）
GATE_FLOOR = "2.1.295"
# 合成の一時ファイルと固定のファイルの名前の末尾（保存先は `settings_path`）
PIN_SUFFIX = ".pin.json"
PIN_OK_SUFFIX = ".pin.ok"
_STEM_RE = re.compile(r"(\d+)-(\d+\.\d{2})-[0-9a-f]{16}")
# 登録簿のキーの子で、提供元の選択・認証の値・接続先・ヘッダーのほかに、実効値が期待値と同じであるべき変数
_KEY_SAME = tuple(k for k in _CHECKED_VALUES if k not in (*reg.AUTH_ENV, "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS"))
# 動いているキーの子の設定の当たりのうち、止めてよい時点を待つもの（キーが変更前の接続先にしか送られない。別冊の「設定の変更でキーの子を止める範囲」）
WAIT_DRIFTS = ("key_removed", "key_rekeyed", "key_off")
# 関所の働かない起動引数と、実効の値で真なら関所の働かない変数
_GATE_OFF_FLAGS = ("--bare", "--safe-mode")
_GATE_OFF_ENV = ("CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_SAFE_MODE")


FileId = tuple[int, int]  # ファイルの識別子（`st_dev`・`st_ino`）


class Owned(NamedTuple):
    """`key_target` が書いたディレクトリと、その中に作ったファイル（名前 → 識別子）。起動の直前の確かめと後始末に使う。"""

    dir: FileId
    files: dict[str, FileId]


class Built(NamedTuple):
    """確定した替え先の、子に渡す最終の環境・最終の起動引数・用意の結果（登録済みのとき）・その組の実効値。

    `settings_file` は `--settings <ファイル>` を合成して書いた一時ファイル、`pin_file` は確かめた設定への固定のファイル
    （キーの子のとき。どちらも子が終わるまで残し、起動した側が消す）。`generation` は登録簿のキーの子の
    起動のときの世代（helper の `--generation`。ほかは空）。`pin` は親の接続の識別（`metered`・`key:<名前>` のとき。ほかは
    None）で、`env` の `NDF_RELAY_PIN` にも入れてある（詳細設計書の「親の接続の識別」）。`owned` は `settings_file`・`pin_file` を
    作ったディレクトリとファイルの識別子で、起動の直前の確かめ（`in_place`）と後始末（`drop_made`）がパスの差し替えに触れないよう使う。
    """

    env: dict[str, str]
    argv: list[str]
    prepared: Optional[account_dir.Prepared]
    resolved: Optional[account_dir.Resolved]
    settings_file: Optional[Path] = None
    pin_file: Optional[Path] = None
    generation: str = ""
    pin: Optional[str] = None
    owned: Optional[Owned] = None


ExeOf = Callable[[], Optional[str]]  # `claude` の実パスを返す手（呼び手が 1 回だけ解決して使い回す）


class Helper(NamedTuple):
    """キーの子で合成した helper の文字列と、関所のバージョンを読む `claude` の実パスの手（None なら子の環境の `PATH` で解決する）。"""

    command: str
    exe_of: Optional[ExeOf] = None
    version: Optional[str] = None  # 起動のときに確かめたバージョン（動いている子の見回り。あれば `claude` を解き直さない）


def _helper(command: Optional[str], exe_of: Optional[ExeOf] = None) -> Optional[Helper]:
    return Helper(command, exe_of) if command is not None else None


def claude_version(env: Mapping[str, str], cwd: Path, exe_of: Optional[ExeOf] = None) -> Optional[str]:
    """起動する Claude Code のバージョン（`cli_floor.require` と同じ `--version` の記録。無ければ 1 回打って記録する）。読めなければ None。

    `exe_of` があれば実パスはその返りを使い、`PATH` を探し直さない。
    """
    if exe_of is None:
        return cli_floor.version("claude", CLAUDE, env, cwd)
    return cli_floor.version_at("claude", exe_of(), env, cwd)


def _load(store: Path, name: str) -> Optional[reg.Account]:
    try:
        return reg.load(store, name)
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた登録は候補にしない（`ready` の not_registered と同じ扱い）
        return None


def registered(store: Path) -> dict[str, reg.Account]:
    """読める登録済みアカウント（名前の順）。壊れた登録は登録が無いとして飛ばす（起動の前の確かめと同じ）。"""
    return {n: a for n in reg.names(store) if (a := _load(store, n)) is not None}


def usable(store: Path, state_dir: Path, now: float) -> dict[str, reg.Account]:
    """再登録が要らず、外した間でない登録済みアカウント（起動できるかを確かめる前の候補）。"""
    accs = registered(store)
    held = accounts.held(state_dir, now, {n: a.generation for n, a in accs.items()})
    return {n: a for n, a in accs.items() if not a.needs_relogin and n not in held}


def launch_of(
    env: Mapping[str, str], store: Path, state_dir: Path, account: reg.Account, cwd: Path, argv: Sequence[str]
) -> account_dir.Launch:
    """登録済みアカウントの子が受け取る環境・作業ディレクトリ・起動引数。`env` は `child_env` の出力。"""
    config = Path(reg.account_dir(store, account.name)).absolute()
    return account_dir.Launch(session_env.account_env(env, config, account.generation), cwd, list(argv))


def candidates(env: Mapping[str, str], store: Path, state_dir: Path, now: float, cwd: Path, argv: list[str]) -> list[str]:
    """登録済みアカウントのうち、再登録が要らず、外した間でなく、`account_dir.ready` に通るものの名前。

    `env` は親の環境（`child_env` の出力でもよい。`CLAUDE_CONFIG_DIR`・`NDF_SHARED_CONFIG_DIR` は同じ）。
    """
    child = session_env.child_env(env, state_dir, None, decided=True)
    return [
        n
        for n, a in usable(store, state_dir, now).items()
        if account_dir.ready(store, n, env, launch_of(child, store, state_dir, a, cwd, argv)).reason is None
    ]


Decl = tuple[dict[str, str], bool]  # 従量の接続の設定（変数の組、保存した設定か）


class LaunchArgs(NamedTuple):
    """替え先を用意する起動の作業ディレクトリと起動引数。`decl` は呼び手が読んだ従量の接続の設定（`metered_of` の値）で、
    在れば読み直さない（ラッパーがバージョンの判定と起動に同じ設定を使う。#4068）。
    """

    cwd: Path
    argv: list[str]
    decl: Union[Decl, str, None] = None


def metered_decl(store: Path, environ: Mapping[str, str]) -> Union[Decl, str, None]:
    """従量の接続の設定。無ければ None、使えなければ値を含まない理由の符号（詳細設計書の「従量の接続の設定の検証」）。

    環境変数の設定は `account_registry.parse_declared` の検証（符号は `DeclError.code`）、保存した設定は `load_metered` の検証で、
    壊れていれば `broken`。
    """
    raw = reg.declared_env(environ)
    if raw is None:
        decl, broken = reg.load_metered(store)
        if broken is not None:
            return "broken"
        return (dict(decl.env), True) if decl is not None else None
    try:
        return reg.parse_declared(raw), False
    except reg.DeclError as exc:
        return exc.code


def _is_key(decl: Decl) -> bool:
    return not decl[1] and reg.metered_kind(decl[0]) == reg.API_KEY_KIND


def key_child(env: Mapping[str, str], target: str, store: Path, decl: Optional[Decl] = None) -> bool:
    """キーの子か（登録簿の API キーの子と、環境変数の設定が API キーの設定の従量の接続。別冊の「キーの子」）。

    `decl` は呼び手が候補ごとに 1 回だけ読んだ従量の接続の設定（在れば読み直さない。#4068）。
    """
    if target.startswith(KEY_PREFIX):
        return True
    if decl is None:
        decl = metered_decl(store, env) if target == reg.METERED else None
    return isinstance(decl, tuple) and _is_key(decl)


def _tail(pin: Optional[Path], record: Optional[tuple[Path, str]]) -> list[str]:
    """helper と config-gate の末尾の引数（別冊の「起動引数の 2 つの形」）。確かめ用は空、起動は `--pin` と記録先・ID。"""
    out = ["--pin", str(pin)] if pin is not None else []
    return out + (["--record", str(record[0]), "--id", record[1]] if record is not None else [])


def _read_settings(raw: Optional[str], cwd: Path) -> Union[tuple[dict, bool], str]:
    """`--settings` の値の object と、ファイルから読んだか。読めない・object でなければ `key_unresolved`。"""
    if not raw:
        return "key_unresolved"
    from_file = not raw.lstrip().startswith("{")
    try:
        text = Path(raw if os.path.isabs(raw) else cwd / raw).read_text(encoding="utf-8") if from_file else raw
        data = json.loads(text)
    except (OSError, ValueError):  # noqa: NDF401 利用者の入力: 読めない --settings ではキーの子を起動しない
        return "key_unresolved"
    return (data, from_file) if isinstance(data, dict) else "key_unresolved"


Source = Union[tuple[dict, bool], str]  # 元の `--settings` の object とファイルから読んだか（無ければ空の object）か、理由の符号


def _source(argv: Sequence[str], cwd: Path) -> Source:
    """起動引数の元の `--settings` を読む（候補ごとに読み直さないよう、替え先の確かめでは 1 回だけ読んで `_compose` へ渡す）。"""
    found = [v for o, v in claude_args.options(argv[1:]) if o == "--settings"]
    if len(found) > 1:
        return "key_unresolved"
    return _read_settings(found[0], cwd) if found else ({}, False)


def _compose(argv: Sequence[str], helper: str, gate: str, src: Source) -> Union[tuple[list[str], bool], str]:
    """`--settings` の合成（詳細設計書の「`--settings` の合成と引用」）。返りは（合成した JSON を `argv[1:3]` に置いた起動引数、
    元がファイルか）。合成できなければ理由の符号。元の `--settings` は外し、1 つの `--settings` にまとめる。`src` は `_source` で
    読んだ元の `--settings`。
    """
    if isinstance(src, str):
        return src
    data, from_file = src
    if "apiKeyHelper" in data:
        return "key_overridden"
    hooks = data["hooks"] if "hooks" in data else {}
    groups = (hooks["ConfigChange"] if "ConfigChange" in hooks else []) if isinstance(hooks, dict) else None
    if not isinstance(groups, list):
        return "key_unresolved"
    hook = {"type": "command", "command": gate, "timeout": limits.value(key_helper.POLICY, "gate"), "onFailure": "block"}
    merged = {**data, "apiKeyHelper": helper, "hooks": {**hooks, "ConfigChange": [*groups, {"hooks": [hook]}]}}
    rest = claude_args.without(argv[1:], "--settings")
    return [*argv[:1], "--settings", json.dumps(merged), *rest], from_file


class Made(NamedTuple):
    """子の環境・起動引数・合成した helper の文字列（キーの子でなければ None）・元の `--settings` がファイルか・登録簿のキーの世代・
    親の接続の識別。"""

    child: dict[str, str]
    argv: list[str]
    helper: Optional[str]
    from_file: bool
    generation: str = ""
    pin: Optional[str] = None


def _pinned(child: dict[str, str], pin: str) -> dict[str, str]:
    """子の環境に親の接続の識別を入れる（入れ子の `ndf plan` が読み直した設定と比べる）。"""
    return {**child, "NDF_RELAY_PIN": pin}


def _metered_pin(child: Mapping[str, str], decl: Decl) -> str:
    """従量の接続の識別。提供元の種類・設定の出所・確かめる変数の期待値の SHA-256 で、秘密の値そのものは入れない。"""
    extra, saved = decl
    merged = {**child, **extra}
    body = {
        "kind": reg.metered_kind(extra),
        "source": "saved" if saved else "env",
        "env": {k: merged[k] for k in reg.METERED_CHECKED if k in merged},
    }
    return f"{reg.METERED}:{hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()}"


def _with_helper(child: dict[str, str], argv: Sequence[str], words: list[str], tail: list[str], src: Source) -> Union[Made, str]:
    """`--settings` に helper（`api-key-helper <words> <tail>`）と `config-gate` の hook を合成する。"""
    helper = shlex.join([NDF_EXE, "relay", "account", "api-key-helper", *words, *tail])
    got = _compose(argv, helper, shlex.join([NDF_EXE, "relay", "account", "config-gate", *tail]), src)
    return got if isinstance(got, str) else Made(child, got[0], helper, got[1], pin=child.get("NDF_RELAY_PIN"))


def _with_model(argv: Sequence[str], model: Optional[str]) -> list[str]:
    """従量の接続の設定のモデル（推論プロファイル）を起動引数の `--model` にする（#4116）。

    `--model <値>`・`--model=<値>` を外し、オプションの最後（`--` があればその前）に置く。先頭の `--resume <ID>` などの位置は変えない。
    Claude Code は `--model` を環境変数 `ANTHROPIC_MODEL` より先に読むので、残すと設定のモデルが使われない。設定にモデルが無ければ
    起動引数を変えない。
    """
    if not model:
        return list(argv)
    rest = claude_args.without(argv[1:], "--model")
    cut = rest.index("--") if "--" in rest else len(rest)
    return [*argv[:1], *rest[:cut], "--model", model, *rest[cut:]]


def _build(
    env: Mapping[str, str], decl: Decl, cwd: Path, argv: Sequence[str], tail: list[str], src: Optional[Source] = None
) -> Union[Made, str]:
    """従量の接続の子の `Made`。API キーの設定では `api-key-helper metered <指紋> <tail>` の helper を合成する（`src` が None なら
    元の `--settings` を `cwd` から読む）。"""
    extra, saved = decl
    child = session_env.metered_env(env, extra, saved)
    ident = _metered_pin(child, decl)
    child = _pinned(child, ident)
    argv = _with_model(argv, extra.get("ANTHROPIC_MODEL"))
    if not _is_key(decl):
        return Made(child, list(argv), None, False, pin=ident)
    words = [reg.METERED, key_helper.fingerprint(extra["ANTHROPIC_API_KEY"])]
    return _with_helper(child, argv, words, tail, _source(argv, cwd) if src is None else src)


def _book(store: Path) -> Optional[dict]:
    """登録簿の中身。壊れていれば None（キーを復帰先にしない）。"""
    try:
        return reg.read_book(store)
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた登録簿のキーは復帰先にしない
        return None


def _key_generation(book: Optional[dict], name: str) -> tuple[Optional[str], str]:
    """読んだ登録簿でのその名前の（外す理由、世代）。登録簿に無い・世代かキーの値が無い（`reg.row_key` が払い出しと同じ検証）・
    壊れていれば `key_missing`、使い方が `off` なら `key_off`。"""
    rows = book["keys"] if book is not None else {}
    if name not in rows:
        return "key_missing", ""
    if not reg.use_on(book):
        return "key_off", ""
    gen = reg.row_generation(rows[name])
    return (None, gen) if gen is not None and reg.row_key(rows[name]) is not None else ("key_missing", "")


def _key_build(
    env: Mapping[str, str], name: str, book: Optional[dict], argv: Sequence[str], tail: list[str], src: Source
) -> Union[Made, str]:
    """登録簿の API キーの子の `Made`（`key_env` と `api-key-helper <名前> --generation <世代>`）。`book` は読んだ登録簿（`_book`）、
    `src` は読んだ元の `--settings`（`_source`）。登録簿に無い・世代が無い・壊れていれば `key_missing`、使い方が `off` なら `key_off`。
    """
    why, gen = _key_generation(book, name)
    if why is not None:
        return why
    child = _pinned(session_env.key_env(env, name), f"{KEY_PREFIX}{name}:{gen}")
    got = _with_helper(child, argv, [name, "--generation", gen], tail, src)
    return got if isinstance(got, str) else got._replace(generation=gen)


def metered_of(store: Path, env: Mapping[str, str]) -> Union[Decl, str]:
    """従量の接続の設定。無い・読めない・検証に外れれば理由の符号。ラッパーは候補ごとに 1 回だけ読んで用意とバージョンの判定へ渡す（#4068）。"""
    decl = metered_decl(store, env)
    if decl is None:
        return "metered_unavailable"
    if isinstance(decl, str):
        return "metered_unclassified" if decl in ("unclassified", "headers") else "metered_unavailable"
    return decl


_decl_of = metered_of


def _decl_or_read(store: Path, env: Mapping[str, str], decl: Union[Decl, str, None]) -> Union[Decl, str]:
    """呼び手が読んだ従量の接続の設定（`LaunchArgs.decl`）。無ければ `metered_of` で読み直す。"""
    return metered_of(store, env) if decl is None else decl


def with_settings(argv: list[str], settings: str) -> list[str]:
    """起動の引数の頭（`claude` と `--session-id`・`--resume` の 2 語）の直後に `--settings <JSON>` を差し込む。"""
    return [*argv[:3], "--settings", settings, *argv[3:]]


def merged_settings(argv: list[str], settings: str) -> list[str]:
    """キーの子の 1 つの `--settings` の JSON の `hooks.Stop` に、起床の hook の登録を足す（`--settings` を 2 つにしない）。"""
    at = argv.index("--settings") + 1
    got = json.loads(argv[at])
    hooks = got.setdefault("hooks", {})
    hooks["Stop"] = [*hooks.get("Stop", []), *json.loads(settings)["hooks"]["Stop"]]  # noqa: NDF502 利用者の入力: Stop の無い設定は空の並び
    return [*argv[:at], json.dumps(got), *argv[at + 1 :]]


def has_settings(args: Sequence[str]) -> bool:
    """受け継ぐ引数に利用者の `--settings`（`--settings <値>` と `--settings=<値>`）があるか。"""
    return any(a == "--settings" or a.startswith("--settings=") for a in args)


def version_env(env: Mapping[str, str], decl: Optional[Decl]) -> dict[str, str]:
    """起動する claude のバージョンを読む環境（#4068）。従量の接続なら親の認証の変数と比べる変数を外し、設定の `PATH` だけを重ねる。

    設定の資格情報と接続先は重ねない（`--version` は認証も接続も要らない）。従量の接続でなければ `env` のまま。
    """
    if decl is None:
        return dict(env)
    extra, _ = decl
    return session_env.metered_env(env, {k: v for k, v in extra.items() if k == "PATH"}, saved=True)


def build(
    env: Mapping[str, str], target: str, store: Path, state_dir: Path, cwd: Path, argv: list[str]
) -> Union[tuple[dict[str, str], list[str]], str]:
    """従量の接続の子の最終の環境と確かめ用の起動引数を作る（書かない）。作れなければ理由の符号。

    設定が無い・検証に外れれば `metered_unavailable`、提供元を 1 つに分類できなければ `metered_unclassified`。API キーの設定では
    `--settings` に helper と `config-gate` の hook を足す（合成できなければ `key_unresolved`・`key_overridden`）。末尾に
    `--pin`・`--record`・`--id` を付けない（起動の起動引数は `key_target` が付ける。別冊の「起動引数の 2 つの形」の (a)）。
    `env` は `child_env` の出力、`cwd` は子が実際に起動する作業ディレクトリ（`--settings` の相対パスはここから解く）。
    """
    if target.startswith(KEY_PREFIX):
        got = _key_build(env, target[len(KEY_PREFIX) :], _book(store), argv, [], _source(argv, cwd))
    else:
        decl = _decl_of(store, env)
        if isinstance(decl, str):
            return decl
        got = _build(env, decl, cwd, argv, [])
    return got if isinstance(got, str) else (got.child, got.argv)


def _provider(env: Mapping[str, str]) -> Optional[list[str]]:
    """`provider_on` が真の提供元の選択の変数。解けない値があれば None。"""
    on = [(k, reg.provider_on(env.get(k))) for k in reg.PROVIDER_ENV]
    return None if any(v is None for _, v in on) else [k for k, v in on if v]


def _gate_off(r: account_dir.Resolved, env: Mapping[str, str], argv: Sequence[str], cwd: Path, key: Helper) -> bool:
    """キーの子の関所（`config-gate`）が働かないか（別冊の「起動できるバージョン」「起動の前の確かめ」）。"""
    found = key.version if key.version is not None else claude_version(env, cwd, key.exe_of)
    if found is None or not semver.Version.is_valid(found) or semver.Version.parse(found) < semver.Version.parse(GATE_FLOOR):
        return True
    if {o for o, _ in claude_args.options(argv[1:])} & set(_GATE_OFF_FLAGS) or r.hooks_off or r.managed_only:
        return True
    return any(reg.provider_on(r.env.get(k)) is not False for k in _GATE_OFF_ENV)


def verify(
    env: Mapping[str, str],
    argv: list[str],
    cwd: Path,
    config_dir: Path,
    expected: Mapping[str, str],
    key: Optional[Helper] = None,
) -> tuple[Optional[str], account_dir.Resolved]:
    """最終の環境・起動引数・作業ディレクトリで `effective_env` を 1 回だけ打ち、従量の実効値の確かめを当てる。

    返りは（理由の符号か None、打った `Resolved`）。理由は `metered_overridden`・`key_gate` で、値を含まない。`key` はキーの子で
    合成した helper（`Helper`）で、実効の helper がその文字列で出所が `--settings` であり、helper が読む従量の接続の設定が期待値と
    同じことも確かめる。登録簿のキーの子（`expected` の `NDF_CLAUDE_ACCOUNT` が `key:<名前>`）は `_key_ok` を当て、外れれば
    `key_overridden`。相対の `config_dir` は子と同じく `cwd` から解く（固定のファイルにもその絶対パスが入る。#4136）。
    """
    helper = key.command if key is not None else None
    r = account_dir.effective_env(env, (cwd / config_dir).absolute(), cwd, argv, extra=account_dir.Extra(pin=helper is not None))
    if (expected.get("NDF_CLAUDE_ACCOUNT") or "").startswith(KEY_PREFIX):  # noqa: NDF501 利用者の入力: 無い名前は登録簿のキーでない
        if not (helper is not None and r.helper == helper and r.helper_origin == "--settings" and _key_ok(r, expected)):
            return "key_overridden", r
        if None in r.pins.values():
            return "key_pin", r
        return ("key_gate" if _gate_off(r, env, argv, cwd, key) else None), r
    want = _provider(expected)
    same = all((r.env.get(k) or "") == (expected.get(k) or "") for k in _CHECKED_VALUES)  # noqa: NDF501 利用者の入力: 無いと空文字を同じに読む
    if helper is None:
        mine = r.helper is None
    else:
        mine = r.helper == helper and r.helper_origin == "--settings" and reg.declared_env(r.env) == reg.declared_env(expected)
    if not (want is not None and _provider(r.env) == want and same and mine and not r.unresolved):
        return "metered_overridden", r
    if helper is not None and None in r.pins.values():
        return "key_pin", r  # 照らせない設定ファイルでは最初の払い出しが拒まれる。旧子を止める前に候補から外す
    return ("key_gate" if key is not None and _gate_off(r, env, argv, cwd, key) else None), r


def _key_ok(r: account_dir.Resolved, expected: Mapping[str, str]) -> bool:
    """登録簿のキーの子の実効値（詳細設計書の「起動の前の実効値の確かめ」）。提供元の選択がどれも偽、認証の値とヘッダーが空、
    接続先が既定（`DEFAULT_API_URL`）か空、ほかの確かめの変数が期待値と同じ、解けない源が無い。"""
    raw = r.env.get("ANTHROPIC_BASE_URL") or ""  # noqa: NDF501 利用者の入力: 無い接続先は既定の接続先
    return (
        not r.unresolved
        and all(reg.provider_on(r.env.get(k)) is False for k in reg.PROVIDER_ENV)
        and not any(r.env.get(k) for k in (*reg.AUTH_ENV, "ANTHROPIC_CUSTOM_HEADERS"))
        and (raw == "" or raw.rstrip("/") == account_dir.DEFAULT_API_URL)  # 空かは元の値で見る（`/` だけの値を空と読まない）
        and all((r.env.get(k) or "") == (expected.get(k) or "") for k in _KEY_SAME)  # noqa: NDF501 利用者の入力: 無いと空文字を同じに読む
    )


def _settings_source(argv: Sequence[str], cwd: Path) -> Optional[Path]:
    """起動引数の `--settings` がファイルを指せばそのパス（相対パスは `cwd` から解く）。無い・JSON の文字列・2 つ以上なら None。"""
    found = [v for o, v in claude_args.options(argv[1:]) if o == "--settings"]
    if len(found) != 1 or not found[0] or found[0].lstrip().startswith("{"):
        return None
    return Path(found[0]) if os.path.isabs(found[0]) else cwd / found[0]


class Read(NamedTuple):
    """替え先の確かめの前に取ったスタンプ（パス → スタンプ）と、登録の保存先（登録簿の API キーを読む）。"""

    store: Path
    stamps: Mapping[str, Optional[tuple]]
    # 子の環境の `PATH` で関所のバージョンを読む `claude` の実パスを返す手（None なら `cli_floor.resolve` をそのまま打つ）
    exe_for: Optional[Callable[[Mapping[str, str]], Optional[str]]] = None
    # 偽なら替え先の確かめでキーの子（API キーの設定の従量の接続と登録簿の API キー）を合成も確かめもしない（`ndf plan` のキーを渡せない形）
    keys: bool = True


def read_before(store: Path) -> Read:
    """`metered.json` と `api-keys.json` のスタンプを、設定と登録簿を読む前に取る。"""
    return Read(store, {str(p): account_dir.stat_stamp(p) for p in (reg.metered_path(store), reg.book_path(store))})


def fallbacks(
    read: Read, environ: Mapping[str, str], metered: Optional[Decl], cwd: Path, argv: list[str], tried: frozenset[str]
) -> list[account_dir.Probe]:
    """従量の接続と API キーの替え先の確かめ。`metered` があれば `metered`、続けて `recovery_keys` の `key:<名前>` を並べ、`tried` を
    除き、確かめ用の起動引数で `build` と `verify` を当てる。

    返りは当てた名前の `Probe`（通れば `reason` が None）。`stamps` は `read.stamps`（`metered` は全部、`key:<名前>` は
    `api-keys.json` の分）と、合成で置き換わる元の `--settings` のファイルのスタンプと、`verify` の `Resolved.stamps`（`build` で
    落ちれば前の 2 つだけ）。ファイルを書かない（`--settings` のファイルの合成は確かめ用の起動引数に JSON の文字列で置く）。
    `read` は呼び手が設定と登録簿を読む前に取ったスタンプ（`read_before`）。`stat` し直さない（読んだ後に更新されたスタンプで
    読む前のスタンプを上書きすると、古い設定の判定が残る）。
    `claude` の実パスは関所のバージョンに依る候補（キーの子）があるときだけ、候補の最終の環境の `PATH` で `read.exe_for` が解決する
    （登録簿のキーの子は `environ` の `PATH` で 1 回。従量の接続の API キーの設定が `PATH` を持てば、その `PATH` でも 1 回）。
    `read.keys` が偽（起動の形がキーを渡せない）なら、キーの子を合成と確かめの前に候補から外す（#4136）。
    """
    if not read.keys and metered is not None and _is_key(metered):
        metered = None
    source = _settings_source(argv, cwd)
    extra = {str(source): account_dir.stat_stamp(source)} if source is not None else {}  # 通ったか外れたかによらず依存先に入れる
    path = str(reg.book_path(read.store))
    # 元の `--settings` と登録簿は 1 回だけ読み、名前ごとに違う helper の合成と確かめだけを当てる
    book = _book(read.store)
    names = sorted(book["keys"]) if read.keys and book is not None and reg.use_on(book) else []
    gated = bool(names) or (metered is not None and _is_key(metered))
    src = _source(argv, cwd) if gated else ({}, False)

    def exe_in(env: Mapping[str, str]) -> Callable[[], Optional[str]]:
        exe = read.exe_for(env) if read.exe_for is not None else cli_floor.resolve(CLAUDE, env, cwd)
        if exe is not None:  # 関所の働くバージョンかは実行ファイルで決まるので、置き換わったら判定し直す
            extra[exe] = account_dir.stat_stamp(Path(exe))
        return lambda: exe

    exe_of = exe_in(environ) if gated else None
    out: list[account_dir.Probe] = []
    if metered is not None and reg.METERED not in tried:
        env = session_env.child_env(environ, Path(), reg.METERED, decided=True)  # 起動先を確定した子の環境（状態の保存先を読まない）
        got = _build(env, metered, cwd, argv, [], src)
        # 設定が `PATH` を重ねれば、実際の子と同じくその `PATH` で `claude` を解く
        own = (
            exe_in(got.child)
            if not isinstance(got, str) and got.helper is not None and got.child.get("PATH") != environ.get("PATH")
            else None
        )
        out.append(_probe(reg.METERED, got, {**read.stamps, **extra}, cwd, environ, own or exe_of))
    for name in names:
        target = f"{KEY_PREFIX}{name}"
        if target not in tried:
            env = session_env.child_env(environ, Path(), target, decided=True)
            got = _key_build(env, name, book, argv, [], src)
            out.append(_probe(target, got, {path: read.stamps.get(path), **extra}, cwd, environ, exe_of))
    return out


def _probe(
    name: str,
    got: Union[Made, str],
    stamps: dict[str, Optional[tuple]],
    cwd: Path,
    environ: Mapping[str, str],
    exe_of: Optional[ExeOf] = None,
) -> account_dir.Probe:
    if isinstance(got, str):
        return account_dir.Probe(name, got, stamps)
    reason, r = verify(got.child, got.argv, cwd, reg.shared_config_dir(environ), got.child, _helper(got.helper, exe_of))
    return account_dir.Probe(name, reason, {**stamps, **r.stamps})


class Started(NamedTuple):
    """起動したキーの子の、登録簿のキーの世代（ほかは空）と、起動の前の確かめで通った helper の文字列（`Resolved.helper`）と、
    起動のときに確かめた Claude Code のバージョン（見回りで `claude` を解き直さない。None なら解く）。"""

    generation: str
    helper: Optional[str]
    version: Optional[str] = None


def drift(
    target: str, env: Mapping[str, str], argv: list[str], cwd: Path, store: Path, started: Started
) -> tuple[Optional[str], Optional[str], dict[str, Optional[tuple]]]:
    """動いているキーの子の設定を確かめ直す（詳細設計書の「起動の後の設定の変更」）。`env`・`argv` は起動した子の最終の値。

    返りは（止めてよい時点を待つ当たり `WAIT_DRIFTS`、待たない当たり（`verify` の符号）、次に比べるスタンプ）。
    登録簿のキーの子は、登録簿にキーが無い（`key_removed`）・世代が起動のときと違う（`key_rekeyed`）・使い方が `off`
    （`key_off`）を確かめ、どの子も同じ起動引数で `verify` を打ち直す。helper の期待値は起動のときの `started.helper` で、
    `--settings` のファイルを読み直した値にしない（ファイルの helper の置き換えを当てる）。
    """
    stamps = {str(reg.book_path(store)): account_dir.stat_stamp(reg.book_path(store))}
    wait = None
    if target.startswith(KEY_PREFIX):
        book = _book(store)  # 無いか読めない登録簿のキーは消されたとして扱う。世代と使い方は同じ読み取りから照らす
        row = book["keys"].get(target[len(KEY_PREFIX) :]) if book is not None else None
        gen = (
            reg.row_generation(row) if reg.row_key(row) is not None else None
        )  # 値だけが消えた行も消されたとして扱う（払い出しと同じ検証）
        wait = "key_removed" if gen is None else "key_rekeyed" if gen != started.generation else None
        wait = wait or ("key_off" if not reg.use_on(book) else None)
    if started.helper is None:
        return wait, "key_unresolved", stamps
    reason, r = verify(env, argv, cwd, reg.shared_config_dir(env), env, Helper(started.helper, version=started.version))
    return wait, reason, {**stamps, **r.stamps}


def _owner_ended(stem: str) -> bool:
    """名前の `owner` の pid と開始時刻のプロセスが生きていないと確かめられたら真（形の違う名前は消さない）。"""
    m = _STEM_RE.fullmatch(stem)
    return m is not None and reg.proc_start(int(m.group(1))) != float(m.group(2))


def _blocked(stem: str, since: Optional[float]) -> bool:
    """名前の作り手の開始時刻が `since`（外した別の UID のプロセスの最も遅い開始時刻）以前なら真（その候補を残す）。

    外したプロセスが作り手の後に始まっていれば、そのプロセスが候補のパスを持ちうる（設計書 #5138 の「macOS の掃除の候補ごとの判定」）。
    比べるのは名前の開始時刻で、ファイルの作成時刻・更新時刻は使わない。`stem` は `_STEM_RE` に合う名前（`_owner_ended` が絞った後）。
    """
    if since is None:
        return False
    m = _STEM_RE.fullmatch(stem)
    return m is None or float(m.group(2)) <= since


def _sweep(d: Path) -> None:
    """合成の一時ファイルと固定のファイルの残骸を消す（詳細設計書の「残骸」と別冊の「固定のファイルの残骸」）。一時ファイルが先。

    先にディレクトリの中でオーナーの終わった名前だけを絞り、消す候補があるときだけ動いているプロセスの起動引数で参照を確かめる。
    macOS で起動引数を読めない別の UID のプロセスを外したときは、`d` を別の UID が辿れないと確かめられた場合だけ消し、
    外したプロセスより前に始まった作り手の候補だけを消す（設計書 #5138 の決定 3）。
    `d` は書き込みと同じくリンクをたどって 1 回だけ開き、列挙・有無の確認・削除はすべてその記述子で行う。途中で `d` が別のディレクトリへ
    差し替わっても、列挙したディレクトリの外のファイルは消さない（設計書 #5138 の決定 3）。
    """
    try:
        fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:  # noqa: NDF401 ファイル: 開けない保存先の残骸は次の起動で消す
        return
    try:
        _sweep_in(fd)
    finally:
        os.close(fd)


def _sweep_in(fd: int) -> None:
    """`fd` で開いたディレクトリの中の残骸を消す。

    参照の突き合わせはパスの文字列でなく、起動引数に載った候補のファイル名で行う（`_named`）。
    """
    try:
        names = os.listdir(fd)
    except OSError:  # noqa: NDF401 ファイル: 列挙できない保存先の残骸は次の起動で消す
        return
    temps = [n for n in names if n.endswith(".json") and not n.endswith(PIN_SUFFIX) and _owner_ended(n[: -len(".json")])]
    stems = {
        s
        for n in names
        if (s := n[: -len(PIN_SUFFIX)] if n.endswith(PIN_SUFFIX) else n[: -len(PIN_OK_SUFFIX)] if n.endswith(PIN_OK_SUFFIX) else None)
        is not None
        and _owner_ended(s)
    }
    if not temps and not stems:
        return
    sweep = procinfo.sweep_cmdlines()
    if sweep is None:
        return
    cmdlines, since = sweep
    if since is not None and not procinfo.shuts_out_others(fd):
        return
    for n in temps:
        if not _blocked(n[: -len(".json")], since) and not _named(n, cmdlines):
            _unlink_at(fd, n)
    for stem in sorted(stems):
        pin = f"{stem}{PIN_SUFFIX}"
        if _blocked(stem, since) or _exists_at(fd, f"{stem}.json"):
            continue
        if not _named(pin, cmdlines):
            _unlink_at(fd, pin)
            _unlink_at(fd, f"{stem}{PIN_OK_SUFFIX}")


def _named(name: str, cmdlines: list[list[str]]) -> bool:
    """起動引数のどれかの語が `name`（候補のファイル名）を含めば真（候補を残す）。

    `--settings` の値も、インラインの設定に埋めた `--pin` の値も拾う。名前は作り手の pid・開始時刻・乱数 16 桁を持ち、ほかのファイルと
    重ならない。パスの表記（実パス・シンボリックリンク）や、子と掃除の側で見えるファイルシステムの違い（マウントの名前空間）によらず、
    名前が載っていれば参照とみなす。ファイルシステムへは問い合わせない。名前の前後がファイル名の文字に続く出現（`<名前>.bak` など）は、
    別の名前なので参照としない。
    """
    return any(_whole_name_in(word, name) for words in cmdlines for word in words)


def _whole_name_in(word: str, name: str) -> bool:
    """`word` に、前後がファイル名の文字（英数字・`.`・`_`・`-`・`~`）に続かない `name` の出現があれば真。"""
    at = word.find(name)
    while at >= 0:
        end = at + len(name)
        if (at == 0 or not _name_char(word[at - 1])) and (end == len(word) or not _name_char(word[end])):
            return True
        at = word.find(name, at + 1)
    return False


def _name_char(c: str) -> bool:
    return c.isalnum() or c in "._-~"


def _exists_at(fd: int, name: str) -> bool:
    """`fd` のディレクトリに `name` があるか（リンクをたどらない。読めなければ在るとして消さない側へ倒す）。"""
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いと分かったので消してよい側を返す
        return False
    except OSError:  # noqa: NDF401 ファイル: 有無を確かめられなければ固定のファイルを消さない
        return True
    return True


def _unlink_at(fd: int, name: str) -> None:
    """`fd` のディレクトリの `name` を消す。無ければ何もしない。消せなければ残して先へ進む。

    macOS では、旧版が作ったファイルに `settings` から継承した削除拒否の ACL が残りうる。消せない 1 件で、ほかの候補の掃除と子の起動を止めない。
    """
    try:
        os.unlink(name, dir_fd=fd)
    except OSError:  # noqa: NDF401 ファイル: 先に消えた残骸は消し終わったもの、消せない残骸（削除拒否の ACL など）は次の起動でまた試す
        return


def settings_path(state_dir: Path) -> Path:
    """合成の一時ファイルと固定のファイルの保存先（`<状態の保存先>/settings`）。"""
    return state_dir / "settings"


def _settings_dir(state_dir: Path) -> Path:
    d = settings_path(state_dir)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def _write_new(dir_fd: int, name: str, text: str) -> FileId:
    """`dir_fd` のディレクトリに `name` を新しく作って書き、作ったファイルの識別子を返す（確かめたディレクトリの外へ書かない）。

    作れなければ何も消さない（`EEXIST` の既存のファイルに触れない）。作った後は、書き込み・クローズのどちらで失敗しても、
    作ったファイルだけを消して（`_drop_at`）`OSError` を送る。識別子を読めなければ、まだ空のファイルを消さずに残す（次の起動の掃除が消す）。
    """
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dir_fd)
    try:
        made = _ident(os.fstat(fd))
    except OSError:
        os.close(fd)
        raise
    try:
        try:
            if os.write(fd, text.encode()) != len(text.encode()):
                raise OSError("一時ファイルの一部だけが書けた")
        finally:
            os.close(fd)
    except OSError:
        _drop_at(dir_fd, name, made)
        raise
    return made


def _ident(st: os.stat_result) -> FileId:
    return st.st_dev, st.st_ino


def _fd_ident(fd: int) -> Optional[FileId]:
    """開いた `fd` の識別子（読めなければ None）。"""
    try:
        return _ident(os.fstat(fd))
    except OSError:  # noqa: NDF401 ファイル: 保存先の識別子を読めなければ起動しない
        return None


def _is(path: Path, want: Optional[FileId], follow: bool = True) -> bool:
    """`path` の今の識別子が `want` と同じだと確かめられたら真。"""
    try:
        return want is not None and _ident(os.stat(path, follow_symlinks=follow)) == want
    except OSError:  # noqa: NDF401 ファイル: 確かめられなければ作ったものと扱わない
        return False


def in_place(settings_file: Optional[Path], pin_file: Optional[Path], owned: Optional[Owned]) -> bool:
    """子へ渡す一時ファイルと固定のファイルのパスが、今も `key_target` の作ったファイルを指すか（作っていなければ真）。

    起動の直前に、入れ子の `ndf plan`（`reverify`）とラッパー（`_spawn_target`）が確かめる。
    """
    paths = [p for p in (settings_file, pin_file) if p is not None]
    if not paths:
        return True
    return owned is not None and all(_is(p.parent, owned.dir) and _is(p, owned.files.get(p.name), False) for p in paths)


def drop_made(settings_file: Optional[Path], pin_file: Optional[Path], owned: Optional[Owned]) -> None:
    """`key_target` が作った一時ファイルと固定のファイル（とその払い出しのマーク）を消す（子の終わり・起動の失敗）。

    パスの親を開き、作ったディレクトリだと確かめられたときだけ、その記述子で、作ったときと同じ識別子のファイルだけを消す（`_drop_at`）。
    払い出しのマークは、本文が自分の固定のファイルの識別子（`key_helper.mark_text`）のもの、つまり helper が作ったものだけを消す。
    ディレクトリを移した・差し替えたあとの同名のファイルには触れない（移した先の残骸は、そこを `settings` にした次の起動の掃除が消す）。
    """
    paths = [p for p in (settings_file, pin_file) if p is not None]
    if owned is None or not paths or any(p.parent != paths[0].parent for p in paths):
        return
    try:
        fd = os.open(paths[0].parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:  # noqa: NDF401 ファイル: 開けない保存先の残骸は次の起動の掃除に任せる
        return
    try:
        if _fd_ident(fd) != owned.dir:
            return
        for p in paths:
            _drop_at(fd, p.name, owned.files.get(p.name))
        if pin_file is not None and pin_file.name in owned.files:
            _drop_mark(fd, pin_file.name.removesuffix(PIN_SUFFIX) + PIN_OK_SUFFIX, owned.files[pin_file.name])
    finally:
        os.close(fd)


def _drop_mark(fd: int, name: str, pin: FileId) -> None:
    """`fd` の払い出しのマーク `name` を、本文が固定のファイルの識別子 `pin` のときだけ消す。"""
    try:
        mark = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
    except OSError:  # noqa: NDF401 ファイル: 無い・開けないマークは消さない
        return
    try:
        mine = os.read(mark, 64).decode(errors="replace") == key_helper.mark_text(pin)
        made = _ident(os.fstat(mark))
    except OSError:  # noqa: NDF401 ファイル: 読めないマークは helper が作ったと確かめられないので消さない
        return
    finally:
        os.close(mark)
    if mine:
        _drop_at(fd, name, made)


def _drop_at(fd: int, name: str, want: Optional[FileId]) -> None:
    """`fd` のディレクトリの `name` が識別子 `want` のファイルなら消す。違う・確かめられないなら残す。

    名前で確かめてから名前で消すと、その間に置き換わったファイルを消しうる。そこで、先に乱数の名前へ移し（同じディレクトリの中の
    rename は不可分）、移したものの識別子を確かめて、合えば消し、違えば元の名前へ戻す。戻すのは既にあるファイルを上書きしない
    `link` で行い、元の名前が埋まっていれば乱数の名前のまま残す（どちらの場合も、作っていないファイルは消さない）。
    """
    if want is None:
        return
    aside = f".{name}.{secrets.token_hex(8)}.drop"
    try:
        os.rename(name, aside, src_dir_fd=fd, dst_dir_fd=fd)
    except OSError:  # noqa: NDF401 ファイル: 無い・移せないファイルは消さない（先に消えたものは消し終わったもの）
        return
    try:
        mine = _ident(os.stat(aside, dir_fd=fd, follow_symlinks=False)) == want
    except OSError:  # noqa: NDF401 ファイル: 確かめられなければ作ったものと扱わない
        mine = False
    if not mine:
        try:
            os.link(aside, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        except OSError:  # noqa: NDF401 ファイル: 戻せなければ乱数の名前のまま残す（消さない）
            return
    _unlink_at(fd, aside)


def _launch_made(env: Mapping[str, str], store: Path, args: LaunchArgs, tail: list[str]) -> Union[Made, str]:
    """起動するキーの子の `Made`（(b) の形の起動引数）。登録簿のキーか従量の接続かは `env` の `NDF_CLAUDE_ACCOUNT` で決める。
    `tail` は `_tail` の末尾の引数。"""
    target = env.get("NDF_CLAUDE_ACCOUNT") or ""  # noqa: NDF501 利用者の入力: 名前の無い環境は従量の接続として扱う
    if target.startswith(KEY_PREFIX):
        return _key_build(env, target[len(KEY_PREFIX) :], _book(store), args.argv, tail, _source(args.argv, args.cwd))
    decl = _decl_or_read(store, env, args.decl)
    return decl if isinstance(decl, str) else _build(env, decl, args.cwd, args.argv, tail)


def key_target(
    env: Mapping[str, str], store: Path, state_dir: Path, args: LaunchArgs, record: Optional[tuple[Path, str]]
) -> Union[Built, str]:
    """キーの子（API キーの設定の従量の接続）の替え先。固定のファイルのパスを決めて (b) の形の起動引数で確かめ、通れば
    `Resolved.pins` を固定のファイルへ書く（別冊の「確かめた設定への固定」）。`record` はラッパーの払い出しの記録先と helper の ID
    （`ndf plan` は None）。キーの子でなければ `target_env` と同じ。登録簿のキーの子かは `env` の `NDF_CLAUDE_ACCOUNT` で決める
    （引数の上限のため。`child_env(…, account=target, decided=True)` の出力が持つ）。`args.decl` は `LaunchArgs` のとおり。
    """
    registry = (env.get("NDF_CLAUDE_ACCOUNT") or "").startswith(KEY_PREFIX)  # noqa: NDF501 利用者の入力: 名前の無い環境は従量の接続
    decl = _decl_of(store, env) if args.decl is None else args.decl
    cwd, argv = args.cwd, args.argv
    if not registry and (isinstance(decl, str) or not _is_key(decl)):
        return target_env(env, reg.METERED, store, state_dir, LaunchArgs(cwd, argv, decl))
    start = reg.proc_start(os.getpid())
    try:
        d = _settings_dir(state_dir)
        fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:  # noqa: NDF401 ファイル: 保存先を作れなければ固定できないので起動しない
        return "key_record"
    try:
        # 別の UID が読みうる保存先へは、元の --settings の秘密を写した一時ファイルを書かない。確かめた記述子を閉じずに、
        # 掃除・書き込み・失敗時の削除をすべてその記述子で行う（確かめた後に settings のリンク先が替わっても、確かめていない場所へ書かない）
        if start is None or not procinfo.shuts_out_others(fd):
            return "key_record"
        _sweep_in(fd)
        # 子へ渡すパスと後始末のパスは、差し替えうる settings を通らない実パスにする（リンクを切り替えても作ったディレクトリを指す）
        real, here = Path(os.path.realpath(d)), _fd_ident(fd)
        if here is None or not _is(real, here):
            return "key_record"
        return _key_write(
            env,
            store,
            LaunchArgs(cwd, argv, None if registry else decl),
            record,
            (real, fd, here),
            f"{os.getpid()}-{start:.2f}-{secrets.token_hex(8)}",
        )
    finally:
        os.close(fd)


def _key_write(
    env: Mapping[str, str], store: Path, args: LaunchArgs, record: Optional[tuple[Path, str]], at: tuple[Path, int, FileId], stem: str
) -> Union[Built, str]:
    """`key_target` の続き。確かめた保存先 `at`（実パス・開いた記述子・その識別子）に、合成の一時ファイルと固定のファイルを記述子で書く。

    書いた後に実パスが開いたディレクトリを指すと確かめられなければ、子へ渡すパスが書いたファイルを指さないので、作ったファイルを消して
    `key_record` を返す。失敗のときに消すのは、この呼び出しが作ったファイルだけである。
    """
    d, fd, here = at
    pin_file = d / f"{stem}{PIN_SUFFIX}"
    got = _launch_made(env, store, args, _tail(pin_file, record))
    if isinstance(got, str):
        return got
    child, final, helper, from_file, gen, pin = got
    temp = f"{stem}.json" if from_file else None
    made: dict[str, FileId] = {}
    try:
        if temp is not None:  # 元のファイルの秘密を argv へ移さない（合成した JSON はファイルで渡す）
            made[temp] = _write_new(fd, temp, final[2])
            final = [final[0], "--settings", str(d / temp), *final[3:]]
        reason, resolved = verify(child, final, args.cwd, reg.shared_config_dir(env), child, _helper(helper))
        if reason is None:
            made[pin_file.name] = _write_new(fd, pin_file.name, key_helper.pin_text(resolved.pins, resolved.dirs))
            if _is(d, here):
                owned = Owned(here, made)
                return Built(child, final, None, resolved, d / temp if temp is not None else None, pin_file, gen, pin, owned)
            reason = "key_record"
    except OSError:  # ファイル: 一時ファイルか固定のファイルを書けなければ起動しない
        reason = "key_record"
    for name, want in made.items():
        _drop_at(fd, name, want)
    return reason


def target_env(env: Mapping[str, str], target: str, store: Path, state_dir: Path, args: LaunchArgs) -> Union[Built, str]:
    """確定した替え先の子の環境と最終の起動引数。使えなければ値を含まない理由の符号を返す。

    登録済みアカウントは `prepare` の後に `account_env`（`Built.resolved` は `Prepared.resolved`。理由は `prepare` の
    `Prepared.reason`）。`metered` は `build` の後に `verify` を当て、外れれば `metered_overridden`・`key_gate` を返す。キーの子は
    確かめた設定への固定のファイル（`Built.pin_file`）と、元の `--settings` がファイルなら合成の一時ファイル（`Built.settings_file`）を
    書く（払い出しの記録先を helper へ渡す起動は `key_target`）。
    `env` は `child_env(…, account=target, decided=True)` の出力。`args.decl` は `LaunchArgs` のとおり。
    """
    cwd, argv = args.cwd, args.argv
    if target.startswith(KEY_PREFIX):
        return key_target({**env, "NDF_CLAUDE_ACCOUNT": target}, store, state_dir, LaunchArgs(cwd, argv), None)
    if target == reg.METERED:
        decl = _decl_of(store, env) if args.decl is None else args.decl
        if isinstance(decl, str):
            return decl
        if _is_key(decl):
            return key_target(env, store, state_dir, LaunchArgs(cwd, argv, decl), None)
        got = _build(env, decl, cwd, argv, [])
        if isinstance(got, str):
            return got
        child, final = got.child, got.argv
        reason, resolved = verify(child, final, cwd, reg.shared_config_dir(env), child)
        return reason if reason is not None else Built(child, final, None, resolved, pin=got.pin)
    acc = registered(store).get(target)
    if acc is None:
        return "not_registered"
    prepared = account_dir.prepare(store, target, env, launch_of(env, store, state_dir, acc, cwd, argv))
    if not prepared.ok:
        return str(prepared.reason)
    return Built(session_env.account_env(env, prepared.config_dir, prepared.generation), list(argv), prepared, prepared.resolved)


def reverify(built: Built, cwd: Path) -> Optional[str]:
    """従量の接続と API キーの子の `Built` を、起動の直前に同じ環境・起動引数・作業ディレクトリで確かめ直す（#4136 #4133）。

    スロットを待つ間に利用者・プロジェクトの設定が接続先や認証を替えていれば、`verify` の理由の符号を返す。通れば None。
    キーの子の helper は、最初の確かめで通った `Built.resolved.helper` と同じであることを求める。子へ渡す一時ファイルと固定のファイルの
    パスが、作ったファイルを指さなくなっていれば（保存先を移した・差し替えた）`key_record` を返す（`in_place`）。
    """
    if not in_place(built.settings_file, built.pin_file, built.owned):
        return "key_record"
    helper = built.resolved.helper if built.resolved is not None else None
    return verify(built.env, built.argv, cwd, reg.shared_config_dir(built.env), built.env, _helper(helper))[0]


def guards() -> account_decide.Guards:
    """閾値 A・C（`relay.five-hour-guard`・`relay.weekly-guard`）。"""
    return account_decide.Guards(limits.value("relay.five-hour-guard", "count"), limits.value("relay.weekly-guard", "count"))


def _limited_rows(store: Path, now: float, name: str) -> list[account_decide.Usage]:
    """今のアカウントを上限とした使用率の行（上限を見た直後で、取得の記録はまだ上限を写していないことがある）。"""
    rows, _ = accounts.usage_rows(store, now, {n: a.generation for n, a in registered(store).items()})
    mine = account_decide.Usage(name, None, None, None, None, True)
    return [r._replace(limited=True) if r.name == name else r for r in rows] + ([] if any(r.name == name for r in rows) else [mine])


def inherited_generation(env: Mapping[str, str]) -> Optional[str]:
    """親が渡した `NDF_ACCOUNT_GENERATION`（起動を確かめた登録の世代。空文字は世代の無い登録）。無い・形が違えば None。"""
    gen = env.get("NDF_ACCOUNT_GENERATION")
    return gen if gen is not None and (gen == "" or reg.GEN_RE.fullmatch(gen)) else None


def retry_env(
    env: Mapping[str, str], state_dir: Path, now: float, cwd: Path, argv: list[str], keys: bool = False
) -> Optional[tuple[Built, str]]:
    """`ndf plan` の上限での打ち直しの替え先（決定 9）。返りは（`target_env` の `Built`、替え先の名前）か None。

    `env` の `NDF_CLAUDE_ACCOUNT` を上限（`claude -p` が受けた API の上限の応答）として `choose` の `limit` を呼び、`switch` なら `target_env` を打つ。`keys` が偽なら
    キーの子（API キーの設定の従量の接続と登録簿の API キー）を替え先にしない（`call_claude` の起動の形がキーを渡せないとき）。
    登録済みアカウントの名前でない・`wait_reset`・`target_env` が理由の符号を返したら None（符号は標準エラーの 1 行）。
    """
    store = reg.store_dir(env)
    account = registered(store).get(env.get("NDF_CLAUDE_ACCOUNT") or "")  # noqa: NDF501 利用者の入力: 名前の無い環境は打ち直さない
    gen = inherited_generation(env) if account is not None else None
    if account is None or gen is None:
        return None
    rows = _limited_rows(store, now, account.name)
    read = read_before(store)._replace(keys=keys)
    decl = metered_decl(store, env)
    probes = fallbacks(read, env, decl if isinstance(decl, tuple) else None, cwd, argv, frozenset())
    usable = [p.name for p in probes if p.reason is None]
    pick = account_decide.choose(
        "limit", account.name, rows, account_decide.Pool(candidates(env, store, state_dir, now, cwd, argv), usable), guards()
    )
    if pick.kind != "switch" or pick.account is None:
        return None
    child = session_env.child_env(env, state_dir, pick.account, decided=True)
    got = target_env(child, pick.account, store, state_dir, LaunchArgs(cwd, argv))
    if isinstance(got, str):
        print(f"ndf plan: 替え先 {pick.account} を用意できない（{got}）。打ち直さない", file=sys.stderr)
        return None
    return got, pick.account
