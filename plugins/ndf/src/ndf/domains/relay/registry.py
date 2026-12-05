"""ラッパーの保存先と、動いているラッパーの見分け（#2563・#3341 の 3341-2）。

ラッパーは `<状態の保存先>/relay/wrappers/<名前>/` に次を持つ。

| ファイル | 中身 |
| --- | --- |
| `relay.lock` | 動いている間ラッパーが排他で持つ。排他が取れなければ動いている（pid の生死では見ない） |
| `wrapper.json` | 名前・バージョン・状態（`starting`・`running`・`stalled`・`waiting`・`stopped`）・理由・セグメント・アカウント |
| `wrapper.prev.json` | ハブが起動の前に移した、前の起動の `wrapper.json`（#4575 の決定 7） |
| `log.jsonl` | セグメントの切り替えと、切り替えない理由が変わったときの 1 行 |
| `next.json`・`question.json` | hook が書くシグナルファイル（`signals`） |
| `activity.json` | Stop の hook が書く、最後の応答の時刻・セッション・終えた応答の `uuid`（`reply`）・バックグラウンドの作業の一覧（`id`・`type`。観測できなければ `null`。`signals`） |
| `shells-ended.json` | `ndf relay ls --activity` が書く、出力のファイルを読めないバックグラウンドのシェルの終わりを最初に確かめた時刻（`observe`） |

旧い NDF（10.x）のラッパーは `<旧い状態の根>/relay/<作業ディレクトリ>/relay.lock` を持つ。旧い状態の根は
`NDF_STATE_HOME` → `$XDG_STATE_HOME/ndf` → `~/.local/state/ndf` の順で決まる（旧い NDF と同じ規則）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional

from ndf import identity
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.relay import hub_decide, signals

NAME_RE = signals.NAME_RE
LOCK_FILE = "relay.lock"
STATE_FILE = "wrapper.json"
# ハブが起動の前に前の起動の `wrapper.json` を移す先（#4575 の決定 7。読み手は持たない）
PREV_STATE_FILE = "wrapper.prev.json"
# 名前つきのラッパーがカットポイントでメジャーバージョンの違いで止まったときに残す、次の会話へ渡すはずだった入力と止まった起動の pid。
# `restart --fresh --after <pid>` がこれを最初の入力にし、起動に使った後に消す（利用者に貼らせない。#5214 の r7-1）
CUT_INPUT_FILE = "cut-input.json"
LOG_FILE = "log.jsonl"
# リレーハブの保存先（`hub.hub_dir`）の下の登録簿
REGISTRY_FILE = "registry.json"
# バージョンを記録していないラッパーの記録を読み直して待つ上限と間隔の設定（#4575 の決定 7）
VERSION_WAIT = "relay.version-wait"
# ラッパーが錠を取ってから、バージョンの混在の判定を通るまでの状態。ハブはこの状態の間は起動したと返さない（#4575 の決定 7）
STARTING = "starting"


class RegistryError(ValueError):
    """ラッパーの名前の形が違う・状態のファイルが壊れている。"""


def wrappers_dir(state_dir: Path) -> Path:
    return state_dir / places.relpath("relay-wrappers")


def wrapper_dir(state_dir: Path, name: str) -> Path:
    if not NAME_RE.match(name):
        raise RegistryError(f"ラッパーの名前の形が違う: {name}")
    return wrappers_dir(state_dir) / name


def read_state(directory: Path) -> Optional[dict[str, Any]]:
    """`wrapper.json`。無ければ None、壊れていれば `RegistryError`。"""
    path = directory / STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:  # noqa: NDF401 ファイル: 起動の途中は状態がまだ無い
        return None
    except ValueError as exc:
        raise RegistryError(f"ラッパーの状態が壊れている（{path}）: {exc}") from exc
    if not isinstance(data, dict):
        raise RegistryError(f"ラッパーの状態の形が違う（{path}）")
    return data


def _state_or_none(directory: Path) -> Optional[dict[str, Any]]:
    """`wrapper.json`。無いか壊れていれば None（書きかけの状態は、まだ何も書いていないのと同じに扱う）。"""
    try:
        return read_state(directory)
    except RegistryError:  # noqa: NDF401 ファイル: 書きかけの状態は、判定を通ったとも終わったともまだ言えない
        return None


def state_pid(directory: Path) -> Optional[int]:
    """`wrapper.json` に書かれたラッパーのプロセス ID。無いか壊れていれば None（動いていないとみなす）。"""
    try:
        state = read_state(directory)
    except RegistryError:  # noqa: NDF401 ファイル: 壊れた状態は動いていないとみなす
        return None
    pid = state["pid"] if state is not None and "pid" in state else None
    return pid if isinstance(pid, int) else None


class StartSeen(NamedTuple):
    """起動したラッパーの 1 回の観測。`up` は判定と停止要求の処理を通って起動を続けているか、`ended` は起動せずに終わったと
    確定したときの理由（まだ分からなければ None）。"""

    up: bool
    ended: Optional[str]


# まだ何も観測していない（状態が無い）ときの観測
START_UNKNOWN = StartSeen(False, None)


def start_seen(directory: Path, lock: Path) -> StartSeen:
    """今回の起動のラッパーの状態を 1 回だけ観測する。呼び手は起動の前に前回の状態ファイルを `wrapper.prev.json` へ移しておく。

    状態ファイルを読んでから錠を見る。ラッパーは錠を取った後に状態を書くので、読めた状態は今回のラッパーが錠を取った後のものであり、
    その後に錠が空いていれば終わったと確定できる（錠を先に見ると、見た後に錠を取って `starting` を書いた起動中のラッパーを
    終わったと読む）。
    - 状態が無いか壊れている: まだ分からない
    - `stopped`（混在の拒否・最初の子の前の停止。錠を持ったまま書く）か、状態を書いた後に錠が空いた: 終わった
    - 錠を持ち、`STARTING` のまま: まだ分からない（期限まで待つ）
    - 錠を持ち、それ以外の状態: 起動を続けている
    """
    state = _state_or_none(directory)
    if state is None:
        return START_UNKNOWN
    held = identity.lock_held(lock)
    status = state.get("state")
    if status == "stopped" or not held:
        reason = state.get("reason")
        return StartSeen(False, reason if isinstance(reason, str) and reason else f"ラッパーが状態 {status} のまま終わった")
    return StartSeen(status != STARTING, None)


def write_state(directory: Path, data: Mapping[str, Any]) -> None:
    signals.replace_json(directory / STATE_FILE, {**dict(data), "at": signals.now_iso()})


def append_log(directory: Path, row: Mapping[str, Any]) -> bool:
    """`log.jsonl` に 1 行足す。書けなければ偽（診断の記録なので、容量不足などで書けなくても呼び手の切り替えを止めない）。"""
    try:
        signals.append_jsonl(directory / LOG_FILE, row)
    except OSError:  # noqa: NDF401 ファイル: 診断の記録が書けなくても、替え先の起動や判断を続ける
        return False
    return True


def read_registry(hub: Path) -> dict[str, dict[str, Any]]:
    """リレーハブの保存先 `hub` の登録簿の行。無ければ空、読めない・形が違えば `RegistryError`。"""
    path = hub / REGISTRY_FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise RegistryError(f"登録簿を読めない（{path}）: {exc}") from exc
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        raise RegistryError(f"登録簿の形が違う（{path}）")
    return entries


def save_registry(hub: Path, entries: Mapping[str, Any]) -> None:
    signals.replace_json(hub / REGISTRY_FILE, {"version": 1, "entries": dict(entries)})


def _busy_dirs(root: Path) -> list[Path]:
    """`root` の直下のディレクトリのうち、錠が持たれているもの（名前順）。`root` が無ければ空。"""
    dirs = sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
    return [d for d in dirs if identity.lock_held(d / LOCK_FILE)]


def busy_names(state_dir: Path) -> list[str]:
    """この NDF のラッパーのうち錠を持つものの名前（状態のファイルを読まない。一覧が行ごとに状態を 1 回だけ読む）。"""
    return [d.name for d in _busy_dirs(wrappers_dir(state_dir))]


def running(state_dir: Path) -> list[hub_decide.Running]:
    """この NDF のラッパーのうち動いているもの。"""
    return [hub_decide.Running(d.name, _version(d)) for d in _busy_dirs(wrappers_dir(state_dir))]


def _version(directory: Path) -> Optional[str]:
    """ラッパーの状態に書かれたバージョン。状態が無いかバージョンが文字でなければ None。"""
    state = read_state(directory)
    version = state.get("version") if state else None
    return version if isinstance(version, str) else None


def legacy_root(environ: Mapping[str, str]) -> Path:
    return identity.legacy_state_root(environ) / "relay"


def legacy_running(environ: Mapping[str, str]) -> list[hub_decide.Running]:
    """旧い NDF（10.x）のラッパーのうち動いているもの。バージョンは分からないので None。"""
    return [hub_decide.Running(d.name, None) for d in _busy_dirs(legacy_root(environ))]


def all_running(state_dir: Path, environ: Mapping[str, str]) -> list[hub_decide.Running]:
    return running(state_dir) + legacy_running(environ)


def settled(
    read: Callable[[], list[hub_decide.Running]],
    deadline: float,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    waits: Callable[[list[hub_decide.Running]], bool],
) -> list[hub_decide.Running]:
    """今のバージョンの保存先のラッパーの一覧（`read`）を、`waits` が偽になるか `deadline`（`clock` の時刻）になるまで読み直し、
    最後の結果を返す。最初の結果で `waits` が偽なら読み直さない。起動したばかりのラッパーは錠を取った直後にバージョンを書くので、
    短く待てば記録が現れる（#4575 の決定 7）。

    旧い NDF 10.x のラッパーはいつもバージョンが無いので、渡さない（`for_mix` が分けて読む）。"""
    interval = limits.value(VERSION_WAIT, "interval")
    got = read()
    while waits(got) and clock() < deadline:
        sleep(interval)
        got = read()
    return got


def for_mix(
    state_dir: Path,
    environ: Mapping[str, str],
    version: str,
    skip: Optional[str],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> list[hub_decide.Running]:
    """バージョンの混在の判定（`hub_decide.mixed`）が読める稼働の一覧。置き換え対象 `skip` も含めて返し、混在の判定では呼び手が除く。
    本数の上限の判定と置き換え対象の稼働の確認も、この一覧を使う（読み直した最新の一覧で判定する。#4575 の決定 7）。

    各保存先をまず 1 回ずつ読み、次の両方に当たるときだけ今のバージョンの保存先を `settled` で読み直す。
    - 今のバージョンの保存先に、`skip` 以外でバージョンが未記録のラッパーがある
    - 旧い NDF 10.x の保存先の `skip` 以外のラッパーと、記録済みの `skip` 以外のラッパーだけでは、混在で断ることが決まらない
    読み直した（実際に待った）ときは、待つ間に動き出した 10.x のラッパーも判定に入るよう、旧い保存先も読み直す。
    混在で断ることが決まったときは、今のバージョンの保存先の未記録のラッパー（`skip` を除く）を一覧から外し、確定した不一致だけを
    停止の対象として案内させる（記録の途中の同じバージョンのラッパーを旧い NDF と案内しない）。
    ハブ（起動・再起動）とラッパー自身が同じ順で判定する。"""
    legacy = legacy_running(environ)
    reads = [0]

    def read() -> list[hub_decide.Running]:
        reads[0] += 1
        return running(state_dir)

    def decided(got: list[hub_decide.Running]) -> bool:
        known = [r for r in got if r.name != skip and r.version is not None] + [r for r in legacy if r.name != skip]
        return not hub_decide.mixed(version, known).ok

    def waits(got: list[hub_decide.Running]) -> bool:
        return any(r.name != skip and r.version is None for r in got) and not decided(got)

    current = settled(read, clock() + limits.seconds(VERSION_WAIT), clock, sleep, waits)
    if reads[0] > 1:
        legacy = legacy_running(environ)
    if decided(current):
        current = [r for r in current if r.version is not None or r.name == skip]
    return current + legacy


def checked_mix(
    state_dir: Path,
    environ: Mapping[str, str],
    version: str,
    skip: Optional[str],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> tuple[list[hub_decide.Running], hub_decide.Decision]:
    """稼働の一覧（`for_mix`）と、`skip` を除いた一覧でのバージョンの混在の判定（`hub_decide.mixed`）。一覧は `skip` も含めて返す
    （本数の上限の判定と対象の稼働の確認に使う）。"""
    running = for_mix(state_dir, environ, version, skip, clock, sleep)
    others = [r for r in running if r.name != skip]
    return running, hub_decide.mixed(version, others)
