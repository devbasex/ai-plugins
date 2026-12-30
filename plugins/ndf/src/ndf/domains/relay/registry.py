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
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional

from ndf import identity
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.hooks.tables import json_object
from ndf.domains.relay import hub_decide, signals

NAME_RE = signals.NAME_RE
LOCK_FILE = "relay.lock"
STATE_FILE = signals.STATE_FILE
# 状態の項目のうち、今の子のプロセスの ID（回答で子を起動し直すと変わる。待機を出る手が読む。#5151）
CHILD_PID = "child_pid"
# 状態の項目のうち、ラッパーがこの実行で要求を取った回答の質問と試行の ID（`{"tool_use_id", "attempt"}`。待機を出る手が読む。#5151）
TAKING = "taking"
# ハブが起動の前に前の起動の `wrapper.json` を移す先（#4575 の決定 7。読み手は持たない）
PREV_STATE_FILE = "wrapper.prev.json"
LOG_FILE = "log.jsonl"
# リレーハブの保存先（`hub.hub_dir`）の下の登録簿
REGISTRY_FILE = "registry.json"
# バージョンを記録していないラッパーの記録を読み直して待つ上限と間隔の設定（#4575 の決定 7）
VERSION_WAIT = "relay.wrapper-version-wait"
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


def state_or_none(directory: Path) -> Optional[dict[str, Any]]:
    """`wrapper.json`。無いか壊れていれば None（書きかけの状態は、まだ何も書いていないのと同じに扱う）。"""
    try:
        return read_state(directory)
    except RegistryError:  # noqa: NDF401 ファイル: 書きかけの状態は、判定を通ったとも終わったともまだ言えない
        return None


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
    state = state_or_none(directory)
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


def sessions_before(state_dir: Path, session: str) -> set[str]:
    """`session` を起動したラッパーの記録（`log.jsonl` の `section` の行）で、それより前に起動した会話の ID（#6203）。

    同じ中継で `session` へ引き継がれた会話（同じラッパーの前の会話と、実行し直す前のラッパーの会話）を、すべてのラッパーの記録から
    集める。読めない記録と壊れた行は飛ばす（診断の記録なので、窓口を移さないだけにする）。"""
    found: set[str] = set()
    for log in wrappers_dir(state_dir).glob(f"*/{LOG_FILE}"):
        order = _sections(log)
        if session in order:
            found.update(order[: len(order) - order[::-1].index(session) - 1])
    found.discard(session)
    return found


def _sections(log: Path) -> list[str]:
    """記録 `log` の `section` の行の会話の ID を、起動の順に並べる。消えた・読めない記録は空。"""
    sessions = (row.get("session_id") for row in _rows(log) if row.get("kind") == "section")
    return [got for got in sessions if isinstance(got, str)]


def _rows(log: Path) -> list[dict[str, Any]]:
    """記録 `log` の行。消えた・読めない記録は空で、書きかけの行は飛ばす。"""
    try:
        lines = log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [row for row in map(json_object, lines) if row is not None]


class LastRun(NamedTuple):
    """会話を最後に動かした起動。`at` は記録の時刻、`account` はアカウント（既定のログインは None）。"""

    at: str
    account: Optional[str]


def last_run(state_dir: Path, session: str) -> Optional[LastRun]:
    """会話 `session` を最後に動かした起動を、すべてのラッパーの `log.jsonl` から探す（#6360）。記録から分からなければ None。"""
    runs = [run for log in wrappers_dir(state_dir).glob(f"*/{LOG_FILE}") for run in _runs_of(log, session)]
    return sorted(runs, key=lambda run: run.at)[-1] if runs else None  # 時刻は秒までなので、同じ秒は記録の後の行を採る


def _runs_of(log: Path, session: str) -> list[LastRun]:
    """記録 `log` で `session` を動かした起動。自動要約で会話の ID が変わった行（`session_moved`）は、直前のセグメントのアカウントで読む。

    時刻かアカウントを書いていない行は飛ばす（分からないとして扱う）。"""
    runs: list[LastRun] = []
    current: Optional[LastRun] = None
    for row in _rows(log):
        at, kind = row.get("at"), row.get("kind")
        if not isinstance(at, str) or kind not in ("section", "session_moved"):
            continue
        if kind == "section":
            current = LastRun(at, row["account"]) if "account" in row else None
        opened = row.get("session_id" if kind == "section" else "to")
        if opened == session and current is not None:
            runs.append(current._replace(at=at))
    return runs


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


def conversation_versions(state_dir: Path) -> dict[str, Optional[str]]:
    """この NDF のラッパーで動いている会話の、ラッパーの名前 → 会話が使う NDF のバージョン（分からなければ None。#7245）。

    会話は始めたときのバージョンの Skill と hook を使い続けるので、ラッパーのバージョン（`running`）とも、入っている NDF とも違いうる。"""
    launches = {d: signals.current_launch(d) for d in _busy_dirs(wrappers_dir(state_dir))}
    return {d.name: signals.conversation_version(d, launch) for d, launch in launches.items() if launch is not None}


def _version(directory: Path) -> Optional[str]:
    """ラッパーの状態に書かれたバージョン。状態が無いかバージョンが文字でなければ None。"""
    state = read_state(directory)
    version = state.get("version") if state else None
    return version if isinstance(version, str) else None


def settled(
    read: Callable[[], list[hub_decide.Running]],
    deadline: float,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    waits: Callable[[list[hub_decide.Running]], bool],
) -> list[hub_decide.Running]:
    """今のバージョンの保存先のラッパーの一覧（`read`）を、`waits` が偽になるか `deadline`（`clock` の時刻）になるまで読み直し、
    最後の結果を返す。最初の結果で `waits` が偽なら読み直さない。起動したばかりのラッパーは錠を取った直後にバージョンを書くので、
    短く待てば記録が現れる（#4575 の決定 7）。"""
    interval = limits.value(VERSION_WAIT, "interval")
    got = read()
    while waits(got) and clock() < deadline:
        sleep(interval)
        got = read()
    return got


def for_mix(
    state_dir: Path,
    version: str,
    skip: Optional[str],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> list[hub_decide.Running]:
    """バージョンの混在の判定（`hub_decide.mixed`）が読める稼働の一覧。置き換え対象 `skip` も含めて返し、混在の判定では呼び手が除く。
    本数の上限の判定と置き換え対象の稼働の確認も、この一覧を使う（読み直した最新の一覧で判定する。#4575 の決定 7）。

    保存先をまず 1 回読み、次の両方に当たるときだけ `settled` で読み直す。
    - `skip` 以外でバージョンが未記録のラッパーがある
    - 記録済みの `skip` 以外のラッパーだけでは、混在で断ることが決まらない
    混在で断ることが決まったときは、未記録のラッパー（`skip` を除く）を一覧から外し、確定した不一致だけを停止の対象として案内させる
    （記録の途中の同じバージョンのラッパーを違うバージョンと案内しない）。
    ハブ（起動・再起動）とラッパー自身が同じ順で判定する。"""

    def decided(got: list[hub_decide.Running]) -> bool:
        known = [r for r in got if r.name != skip and r.version is not None]
        return not hub_decide.mixed(version, known).ok

    def waits(got: list[hub_decide.Running]) -> bool:
        return any(r.name != skip and r.version is None for r in got) and not decided(got)

    current = settled(lambda: running(state_dir), clock() + limits.seconds(VERSION_WAIT), clock, sleep, waits)
    if decided(current):
        current = [r for r in current if r.version is not None or r.name == skip]
    return current


def checked_mix(
    state_dir: Path,
    version: str,
    skip: Optional[str],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> tuple[list[hub_decide.Running], hub_decide.Decision]:
    """稼働の一覧（`for_mix`）と、`skip` を除いた一覧でのバージョンの混在の判定（`hub_decide.mixed`）。一覧は `skip` も含めて返す
    （本数の上限の判定と対象の稼働の確認に使う）。"""
    running = for_mix(state_dir, version, skip, clock, sleep)
    others = [r for r in running if r.name != skip]
    return running, hub_decide.mixed(version, others)
