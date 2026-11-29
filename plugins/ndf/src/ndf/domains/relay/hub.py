"""リレーハブ: 名前つきのラッパーの起動（spawn）・再起動（restart）・停止（stop）・一覧（ls）。

頼む側はリクエストを `relay/hub/requests-v3/<id>.json` へ書き、リレーハブの排他（`hub.lock`）を取れたら自分がリレーハブに
なって、溜まったリクエストを古い順に 1 本ずつ処理する（常駐のプロセスを持たない）。結果は `results/<id>.json` へ書き、
頼んだ側が読んで消す。登録簿 `registry.json` を書くのは排他を持つリレーハブだけである。

- 再起動は、止める前に上限を判定し、通ったときだけ止めてから起動する（#2753。`hub_decide.restart`）。上限は名前つきの
  ラッパーの数だけで、1 日の起動の回数を持たない（#3864 の決定 13。暴走止めはラッパーの再起動ループの検出が持つ）
- 本数の上限は判定のたびにマシンの設定 → 頼む側が要求に載せた値（頼む側の環境変数 → 上限の設定）の順で読む（#3989 の決定 4）。
  上限で断った結果の `items` に `{"refusal": "max-named", "running", "cap"}` の項目を載せる
- 置き換えの起動（`spawn --replace --seat <席>`。要求の種別は `replace`）は、止める前に対象を除いた本数で判定する。本数には、
  起動の許可が数えた実行中の行を持つレーン（要求の `held`。ラッパーの生死を問わない）との和集合で数える。続きの起動（`--seated`）は、行を始める起動が
  登録簿に書いた席と同じ席なら本数を判定しない。席を書く前のバージョンが書いた行（`seat` のキーが無い）は、役と計画が同じなら初回の
  続きの起動で席を書く（#3989 の決定 3・7）
- 続きの起動（`--seated`）の要求の種別は `replace-seated` で、`replace` と分ける（#4575 の決定 6）。11.0.54 までの頼む側が書く
  `replace` に `seated: true` を添えた要求も、続きの起動として席を照らし合わせる
- 置き換えの種別を知らないハブが処理すると「知らないリクエスト」で返るので、頼む側は同じ中身を新しい要求 ID で書き直し（そのハブは結果を
  書いてから要求を消すので、同じパスへの書き直しはその削除に消される）、対応版のハブが
  処理するまで待つ（旧版が通常の起動として席を書かずに起動しない）
- 一覧は登録簿の行に加え、登録簿に無く錠を持つラッパーも `registered: false` で載せる（ハブが数えるラッパーをすべて載せる）
- 起動が「起動した」を返すのは、ラッパーの錠が取られ、tmux のセッションが残っているときだけ（#2563）
- ラッパーの保存先（プラグインの `bin/ndf`）が無ければ、理由と打ち直しのコマンドを返す（#2583）
- バージョンの違うラッパーが動いていれば起動しない（3341-2。`hub_decide.mixed`）。バージョンが未記録の今のバージョンの保存先のラッパーは
  起動の途中のこともあるので、記録を短く待ってから判定する（`registry.for_mix`。#4575 の決定 7）
- 登録簿に行が無いか席が空の続きの起動は、`items` に `{"refusal": "no-seat", "name", "registration"}`（`registration` は登録の識別子）を
  載せて断る（`registration` は新版の種別の要求で、tmux のセッションの有無を確かめられたときだけ載せる）。頼む側は起動の許可を通して `--seated` を外し、許可が数えた `--held` と `--unseated <登録の識別子>` を渡して打ち直す
  （#4575 の決定 6）。席が空でも役か計画が要求と違う行は項目なしで断る。打ち直しの要求の種別は `replace-unseated` で、登録簿を
  確かめない旧版のハブは「知らないリクエスト」で断り、頼む側は対応版のハブが処理するまで書き直す。打ち直しは、バージョンの記録を
  待つ前にハブの排他の中で、今の登録の識別子が引き継いだ識別子と同じで今も `no-seat` に当たるかを確かめ、応答の後に同じ名前で別の登録が
  できていれば置き換えずに断る
- 再起動の結果に、待ちを抱えた実行の一覧（`ndf plan pending`）を載せる（docs/specifications/ndf-rebuild.md の決定 86）
- リクエストには頼んだ側の導入（プラグインの根とバージョン）を載せ、起動・再起動はリレーハブ自身ではなくその導入の
  `bin/ndf` とバージョンで行う（#3909。更新前に起動したコマンドがリレーハブでも、新しい導入を選んだ頼みを旧版で起動しない）。
  受付箱は旧版の `requests/`（導入を読まない）と `requests-v2/`（席なしの応答と登録の世代を知らない。11.0.54 まで）から分け
  （`REQUESTS_DIR`）、旧版のリレーハブには新しいリクエストを見せない。新版のリレーハブは `requests-v2/` も読み、2 つの受付箱を要求 ID
  （受け付けた時刻）の順にまとめて処理する。列挙を始めた時刻より後に受け付けた要求は次回へ回す。頼む側の待ちの期限を過ぎた旧版の要求と、
  誰も読まないまま期限を過ぎた結果は、処理せずに消す。頼む側の drain は自分の要求を処理した時点で止める（#4575 の決定 6）
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional, Union

from ndf import identity
from ndf.contracts import facts, limits, named_cap
from ndf.domains.relay import hub_decide, observe, registry, session_env, signals, switch_decide
from ndf.domains.relay.tmux import Tmux

LOCK_FILE = "hub.lock"
STATE_FILE = "hub.json"
LOG_FILE = "hub-log.jsonl"
# 前のバージョンが登録簿の項目に書いた 1 日の起動の回数。読まず、書き戻す項目と一覧から外す（#3864 の決定 13）
RETIRED_KEYS = ("starts",)
# 受付箱。導入（plugin_root・version）を読まない旧版は `requests/` だけを読むので、別の名前にして旧版に処理させない（#3909）。
# 席なしの応答（no-seat）と登録の世代（launch）を知らない 11.0.54 までのハブは `requests-v2/` を読むので、さらに分ける。旧版のハブが
# 新しい続きの起動を断って書き直させる往復と、再起動の後も登録の識別子を変えない処理を行わせない（#4575 の決定 6）。
# 旧版の頼む側も自分の drain で自分の受付箱を処理する（排他は共通の hub.lock）
REQUESTS_DIR = "requests-v3"
# 11.0.54 までの頼む側が書く受付箱。新版のハブも読み、同じ名前への操作を受け付けた順に処理する（#4575 の決定 6）
LEGACY_REQUESTS_DIR = "requests-v2"
# 置き換えの起動の要求の種別と、知らない種別への回答の頭（旧版のハブも同じ文で返す）
REPLACE = "replace"
# 席なし（no-seat）の応答の後の打ち直しの種別。`replace` と分け、登録簿を確かめない旧版のハブには「知らないリクエスト」で断らせる
# （旧版が通常の置き換えとして上限だけで通し、応答の後に同じ名前で登録した別の作業を止めない。#4575 の決定 6）
REPLACE_UNSEATED = "replace-unseated"
# 続きの起動（`--seated`）の種別。`replace` と分け、席を照らし合わせる要求を種別で見分ける（#4575 の決定 6）。11.0.54 までの頼む側が
# `requests-v2/` へ書く `replace` と `seated: true` の要求も同じに扱う（`_seated_request`）
REPLACE_SEATED = "replace-seated"
REPLACE_KINDS = (REPLACE, REPLACE_SEATED, REPLACE_UNSEATED)
UNKNOWN_KIND = "知らないリクエスト"
# 登録が無いときの登録の識別子（`registration_id`）
NO_REGISTRATION = "unregistered"


class Outcome(NamedTuple):
    """リクエスト 1 本の結果。`cause` は断った・失敗した理由の種類（`contracts/causes/`）。"""

    ok: bool
    summary: str
    cause: str = ""
    items: list = []


class Wait(NamedTuple):
    seconds: float
    interval: float


def spin_of(environ: Mapping[str, str]) -> switch_decide.Spin:
    """再起動ループの検出の閾値。回数は `relay.spin` の `count`、秒は `NDF_RELAY_SPIN`（無いか空なら `relay.spin` の秒）。

    `limits.from_env` は 0 以下を誤りにするので使わない（0 は検出を切る値）。数でない・負なら `limits.EnvError`。
    """
    count = int(limits.value("relay.spin", "count"))
    raw = environ.get("NDF_RELAY_SPIN")
    if not raw:
        return switch_decide.Spin(count, limits.seconds("relay.spin"))
    try:
        got = float(raw)
    except ValueError as exc:
        raise limits.EnvError(f"NDF_RELAY_SPIN の値が数でない: {raw}") from exc
    if got < 0 or got != got:  # 負と NaN は誤り
        raise limits.EnvError(f"NDF_RELAY_SPIN の値は 0 以上にする: {raw}")
    return switch_decide.Spin(count, got)


@dataclass
class Context:
    """リレーハブが読む事実と部品。時計と眠りはテストで差し替える。"""

    state_dir: Path
    plugin_root: Path
    version: str
    environ: Mapping[str, str]
    tmux: Tmux
    started: Wait
    stop_wait: Wait
    hub_wait: Wait
    pending: Callable[[], Mapping[str, Any]] = field(default=lambda: {"runs": [], "note": ""})
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    # 壁時計（要求 ID の時刻と結果のファイルの更新時刻を比べる）
    clock: Callable[[], float] = time.time
    # 要求に載った頼む側の上限（マシンの設定が無いときに使う。`requester` が載せる）
    fallback_cap: Optional[Union[named_cap.Cap, named_cap.NamedCapError]] = None


def hub_dir(state_dir: Path) -> Path:
    return state_dir / facts.value("locations", "relay-hub", "path")


def submit(ctx: Context, request: Mapping[str, Any]) -> Outcome:
    """リクエストを書き、結果が出るまで待つ（排他が空けば自分で処理する）。

    リクエストには頼んだ側の導入（`plugin_root`・`version`）を載せる。別のプロセスがリレーハブでも、その導入で処理させる（#3909）。
    """
    base = hub_dir(ctx.state_dir)
    payload = {**request, "plugin_root": str(ctx.plugin_root), "version": ctx.version}
    if _carries_cap(request):
        payload["cap"] = _requested_cap(ctx.environ)
    # 書いた要求のパスと、その結果のパス（再送のたびに新しい要求 ID へ切り替える）
    paths = [_write_request(base, payload)]

    got: list[dict[str, Any]] = []

    def answered() -> bool:
        request, result = paths[0]
        # 結果が既にあれば処理しない。無ければ自分の要求までを処理する（後ろの要求はそれぞれの頼む側が処理する）
        if not result.is_file():
            drain(ctx, own=request)
        if not result.is_file():
            return False
        data = json.loads(result.read_text(encoding="utf-8"))
        result.unlink()
        if _unknown_to_older_hub(request, data):
            # 旧版のハブが処理して断った。対応版のハブ（自分の drain を含む）が処理するまで要求を書き直す。旧版のハブは結果を
            # 書いてから要求のファイルを消すので、同じパスへ書き直すとその削除が再送分を消す。新しい要求 ID で書く
            paths[0] = _write_request(base, payload)
            return False
        got.append(data)
        return True

    if not _wait_until(ctx, ctx.hub_wait, answered):
        paths[0][0].unlink(missing_ok=True)
        return Outcome(False, f"リレーハブの回答を {ctx.hub_wait.seconds:g} 秒待っても出ない", "wait_timeout")
    data = got[0]
    return Outcome(data["ok"], data["summary"], data["cause"], data["items"])


def _write_request(base: Path, payload: Mapping[str, Any]) -> tuple[Path, Path]:
    """新しい要求 ID で要求を書き、（要求のパス, 結果のパス）を返す。"""
    rid = f"{time.time_ns():020d}-{uuid.uuid4().hex[:8]}"
    request_path = base / REQUESTS_DIR / f"{rid}.json"
    signals.replace_json(request_path, payload)
    return request_path, base / "results" / f"{rid}.json"


def _unknown_to_older_hub(request: Mapping[str, Any], data: Mapping[str, Any]) -> bool:
    """置き換えの要求を、その種別を知らない旧版のハブが断った回答か。"""
    kind = request.get("kind")
    return kind in REPLACE_KINDS and data.get("cause") == "invalid" and data.get("summary") == f"{UNKNOWN_KIND}: {kind}"


def _carries_cap(request: Mapping[str, Any]) -> bool:
    """要求に頼む側の上限を載せるか（再起動と、席を指定しない起動）。"""
    kind = request.get("kind")
    return kind in ("restart", "spawn", REPLACE, REPLACE_UNSEATED)


def _requested_cap(environ: Mapping[str, str]) -> dict[str, Any]:
    """要求に載せる頼む側の上限（マシンの設定を読まない。解けなければ誤りの文。ハブはマシンの設定が無いときだけ使う）。"""
    try:
        got = named_cap.fallback(environ)
    except named_cap.NamedCapError as exc:
        return {"error": str(exc)}
    return {"value": got.value, "source": got.source}


def _wait_until(ctx: Context, wait: Wait, done: Callable[[], bool]) -> bool:
    """`done` が真になれば真、`wait.seconds` 秒を過ぎれば偽。各回の判定の後に期限を見てから `wait.interval` 秒眠る。"""
    deadline = ctx.monotonic() + wait.seconds
    while not done():
        if ctx.monotonic() >= deadline:
            return False
        ctx.sleep(wait.interval)
    return True


def drain(ctx: Context, own: Optional[Path] = None) -> bool:
    """排他を取れたら溜まったリクエストを古い順に処理する。取れなければ偽。

    新版と 11.0.54 までの受付箱を要求 ID（受け付けた時刻）の順にまとめて処理する（`_pending`。#4575 の決定 6）。旧版の停止の後に新版が
    同じ名前を起動し直した場合も、先に受け付けた停止を先に処理する。誰も読まない結果は先に消す（`_sweep`）。

    `own`（頼む側の自分の要求のパス）があれば、その要求を処理し終えた時点で止める。後ろの要求は、それぞれの頼む側が自分の drain で
    処理する。自分の結果が出た後に、後ろの要求の停止や起動の確認を待たないためである。
    """
    base = hub_dir(ctx.state_dir)
    base.mkdir(parents=True, exist_ok=True)
    with signals.held(base / LOCK_FILE, 0) as owned:
        if not owned:
            return False
        signals.replace_json(base / STATE_FILE, {"pid": os.getpid(), "version": ctx.version, "at": signals.now_iso()})
        _sweep(ctx, base)
        for path in _pending(ctx, base):
            if own is not None and not own.is_file():
                break  # 自分の要求を処理し終えた（または別のハブが処理した）
            got = _handle_file(ctx, path)
            if got is None:
                continue
            _log(base, path.stem, got)
            if not path.is_file():
                continue  # 処理の間に頼む側が期限切れで消した。誰も読まない結果を書かない
            signals.replace_json(base / "results" / path.name, got._asdict())
            path.unlink(missing_ok=True)
        return True


def _pending(ctx: Context, base: Path) -> list[Path]:
    """今回処理する要求を、2 つの受付箱を 1 回ずつ列挙して要求 ID の順に並べて返す。

    - 要求 ID の時刻が列挙を始めた時刻より後の要求は、次回へ回す。頼む側は `hub.lock` を取らずに書くので、2 つの受付箱の列挙の間に
      書かれた要求を片方の受付箱の分だけ処理すると、後から受け付けた旧版の停止を先に受け付けた新版の置き換えより前に処理してしまうためである
    - 旧版の受付箱の要求で、要求 ID の時刻から `hub_wait` 秒を過ぎたものは、処理せずに消す。頼む側は期限で自分の要求を消すので、残るのは
      頼む側が待つ途中で中断されたときである。処理すると利用者が取りやめた起動を後から行う。新版の受付箱は読み手が新版だけなので変えない
    """
    now = ctx.clock()
    found = []
    for box in (REQUESTS_DIR, LEGACY_REQUESTS_DIR):
        directory = base / box
        for path in directory.glob("*.json") if directory.is_dir() else []:
            stamp = _stamp(path)
            if stamp is not None and stamp > now:
                continue
            if box == LEGACY_REQUESTS_DIR and stamp is not None and now - stamp > ctx.hub_wait.seconds:
                path.unlink(missing_ok=True)
                _log(base, path.stem, Outcome(False, "頼む側の待ちの期限を過ぎた旧版の要求を処理せずに消した", "wait_timeout"))
                continue
            found.append(path)
    return sorted(found, key=lambda p: p.name)


def _stamp(path: Path) -> Optional[float]:
    """要求 ID の時刻（秒）。要求 ID の頭が数でなければ None（時刻で順を確かめない）。"""
    head = path.name.split("-", 1)[0]
    return int(head) / 1e9 if head.isdigit() else None


def _sweep(ctx: Context, base: Path) -> None:
    """書かれてから `hub_wait` 秒を過ぎた結果を消す。頼む側は `hub_wait` 秒まで待ち、待つ間は `relay.hub-poll` の間隔で結果を読んで消すので、
    残るのは頼む側がいなくなったときである。"""
    now = ctx.clock()
    for path in sorted((base / "results").glob("*.json")) if (base / "results").is_dir() else []:
        written = _mtime(path)
        if written is not None and now - written > ctx.hub_wait.seconds:
            path.unlink(missing_ok=True)


def _mtime(path: Path) -> Optional[float]:
    """ファイルの更新時刻。既に無ければ None。"""
    try:
        return path.stat().st_mtime
    except FileNotFoundError:  # noqa: NDF401 ファイル: 頼む側が読んで消した結果は片付けない
        return None


def _handle_file(ctx: Context, path: Path) -> Optional[Outcome]:
    """リクエストのファイル 1 本を処理する。読めないリクエスト・処理が送出した例外も結果にして返す（後ろのリクエストを止めない）。

    リクエストのファイルが既に無い（頼む側が submit の期限切れで消した）ときは None を返す。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:  # noqa: NDF401 ファイル: 頼む側が期限切れで消したリクエストは処理しない
        return None
    try:
        req = json.loads(text)
        if not isinstance(req, dict):
            return Outcome(False, f"リクエストの形が違う（{path.name}）", "invalid")
        return handle(ctx, req)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return Outcome(False, f"リクエストを処理できない（{path.name}）: {type(exc).__name__}: {exc}", "invalid")


def handle(ctx: Context, req: Mapping[str, Any]) -> Outcome:
    """リクエスト 1 本を処理する。起動・再起動は頼んだ側の導入で行う（`requester`）。"""
    kind = req.get("kind")
    try:
        if kind in ("spawn", *REPLACE_KINDS):
            return spawn(requester(ctx, req), req)
        if kind == "restart":
            return restart(requester(ctx, req), str(req["name"]))
        if kind == "stop":
            return stop(ctx, str(req["name"]))
    except (registry.RegistryError, named_cap.NamedCapError) as exc:
        return Outcome(False, str(exc), "invalid")
    return Outcome(False, f"{UNKNOWN_KIND}: {kind}", "invalid")


def requester(ctx: Context, req: Mapping[str, Any]) -> Context:
    """頼んだ側の導入（`plugin_root`・`version`）と上限（`cap`）に差し替えた `ctx`。リクエストに無い・形が違えばリレーハブ自身の値。"""
    root, version = req.get("plugin_root"), req.get("version")
    if isinstance(root, str) and root and isinstance(version, str) and version:
        ctx = dataclasses.replace(ctx, plugin_root=Path(root), version=version)
    return dataclasses.replace(ctx, fallback_cap=_cap_of(req.get("cap")))


def _cap_of(raw: object) -> Optional[Union[named_cap.Cap, named_cap.NamedCapError]]:
    """要求の `cap`（`{"value", "source"}` か `{"error"}`）。無い・形が違えば None（ハブ自身の環境で読む）。"""
    if not isinstance(raw, dict):
        return None
    if isinstance(raw.get("error"), str):
        return named_cap.NamedCapError(raw["error"])
    value, source = raw.get("value"), raw.get("source")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1 and isinstance(source, str):
        return named_cap.Cap(value, source)
    return None


def _max_named(ctx: Context) -> int:
    """判定のたびに読む本数の上限（マシンの設定 → 要求に載った頼む側の値。要求に無ければハブ自身の環境 → 上限の設定）。"""
    return named_cap.read(ctx.environ, ctx.state_dir, ctx.fallback_cap).value


def _next_name(taken: set[str]) -> str:
    n = 1
    while f"t{n}" in taken:
        n += 1
    return f"t{n}"


def spawn(ctx: Context, req: Mapping[str, Any]) -> Outcome:
    """新しく起動する。置き換えの種別（`REPLACE_KINDS`）なら同じ名前のラッパーを、止める前に上限を判定してから置き換える（#3989 の決定 7）。"""
    entries = registry.read_registry(hub_dir(ctx.state_dir))
    replacing, seat = req.get("kind") in REPLACE_KINDS, req.get("seat")
    admitted = _spawn_admitted(ctx, req, entries, replacing)
    if isinstance(admitted, Outcome):
        return admitted
    name, target = admitted
    entry: dict[str, Any] = {k: req.get(k) for k in ("cwd", "args", "role", "plan")}
    # 席を持たない起動も `seat` のキーを書く（キーの無い行は席を書く前のバージョンの行として扱う。_seated_ok）
    entry["seat"] = seat if replacing else None
    # 起動ごとに違う値。同じ中身で登録し直した別の起動も、登録の識別子（`registration_id`）で見分ける（#4575 の決定 6）
    entry["launch"] = uuid.uuid4().hex[:12]
    env = _checked_env(ctx, name, entry)
    if isinstance(env, Outcome):
        return env
    if replacing:
        unready = _replace_ready(ctx, name, entry, target)
        if unready is not None:
            return unready
    got = _launch(ctx, name, entry, env)
    if got.ok:
        entries[name] = {**entry, "version": ctx.version}
        registry.save_registry(hub_dir(ctx.state_dir), entries)
    return got


def _asked_name(req: Mapping[str, Any]) -> Optional[str]:
    """要求が名前を指定していればその名前（文字列にする）。無いか空なら None（ハブが名前を付ける）。"""
    raw = req.get("name")
    return None if raw is None or raw == "" else str(raw)


def _spawn_admitted(
    ctx: Context, req: Mapping[str, Any], entries: Mapping[str, Mapping[str, Any]], replacing: bool
) -> Union[Outcome, tuple[str, bool]]:
    """起動の前の判定（名前の形・バージョンの混在・同じ名前の稼働・席か本数の上限）。通れば（名前, 対象が動いているか）、断るならその結果。"""
    asked = _asked_name(req)
    if asked is not None:
        registry.wrapper_dir(ctx.state_dir, asked)  # 名前の形を記録を待つ前に確かめる（違えば RegistryError）
    unseated = req.get("kind") == REPLACE_UNSEATED
    if unseated:
        if asked is None:
            return Outcome(False, f"{REPLACE_UNSEATED} は名前を要する", "invalid")
        # 席なしからの打ち直しの確かめは登録簿だけで決まるので、別のラッパーの記録を待つ前に断る（排他を長く持たない）
        refused = _unseated_ok(entries, asked, str(req.get("seat")), req, ctx.tmux)
        if refused is not None:
            return refused
    skip = asked if replacing else None
    # 混在の判定・本数の上限・対象の稼働は、記録を待った後の同じ一覧で判定する（#4575 の決定 7）
    running = registry.for_mix(ctx.state_dir, ctx.environ, ctx.version, skip, ctx.monotonic, ctx.sleep)
    names = {r.name for r in running}
    name = asked if asked is not None else _next_name(names | set(entries))
    registry.wrapper_dir(ctx.state_dir, name)  # 名前の形を tmux を起動する前に確かめる（違えば RegistryError）
    target = name in names or ctx.tmux.has(name)
    # 置き換えでは対象を除いてバージョンの混在を判定する（対象だけが旧版なら置き換えで直る）
    others = [r for r in running if r.name != skip]
    refused = _refused(hub_decide.mixed(ctx.version, others), "precondition")
    if refused is not None:
        return refused
    if target and not replacing:
        return Outcome(False, f"{name} は既に動いている", "refused")
    if _seated_request(req):
        refused = _seated_ok(entries, name, str(req.get("seat")), req, ctx.tmux)
    else:
        refused = _over_cap(ctx, running, name if replacing else None, _held(req) if replacing else ())
    return (name, target) if refused is None else refused


def _seated_request(req: Mapping[str, Any]) -> bool:
    """席を照らし合わせる続きの起動か。種別 `replace-seated` と、11.0.54 までの頼む側が `requests-v2/` へ書く `replace` に `seated: true` を添えた要求
    （新版のハブも `drain` で処理する。#4575 の決定 6）。"""
    kind = req.get("kind")
    return kind == REPLACE_SEATED or (kind == REPLACE and req.get("seated") is True)


def _replace_ready(ctx: Context, name: str, entry: Mapping[str, Any], target: bool) -> Optional[Outcome]:
    """置き換えの前に、止める前に確かめられる起動の条件を確かめてから対象を止める。通れば None、通らなければその結果。"""
    refused = _preflight(ctx, name, entry)
    if refused is not None:
        return refused
    return _await_exit(ctx, name, target)


def _held(req: Mapping[str, Any]) -> tuple[str, ...]:
    """要求の `held`（起動の許可が数えた、実行中の行を持つレーンの名前。ラッパーの生死を問わない）。無い・形が違えば空。"""
    raw = req.get("held")
    return tuple(h for h in raw if isinstance(h, str) and h) if isinstance(raw, list) else ()


def _over_cap(ctx: Context, running: list[hub_decide.Running], target: Optional[str], held: tuple[str, ...] = ()) -> Optional[Outcome]:
    """本数の上限の判定。`target` があれば置き換える対象を除いて数える。`held` の名前も 1 本ずつ数える（動いているラッパーと
    同じ名前は 1 回）。断るなら `items` に上限の断りの項目を載せた結果。"""
    limit = _max_named(ctx)
    own = {r.name for r in running if r.version is not None}
    counted = len(own | (set(held) - {target}))
    own_target = target is not None and any(r.name == target and r.version is not None for r in running)
    lanes = hub_decide.Lanes(counted, limit, own_target)
    got = hub_decide.replace(lanes) if target is not None else hub_decide.spawn(lanes)
    return None if got.ok else _cap_refusal(got.reason, hub_decide.others_running(lanes), limit)


def _cap_refusal(reason: str, running: int, limit: int) -> Outcome:
    return Outcome(False, reason, "refused", [{"refusal": named_cap.REFUSAL, "running": running, "cap": limit}])


def _seated_ok(entries: Mapping[str, Mapping[str, Any]], name: str, seat: str, req: Mapping[str, Any], tmux: Tmux) -> Optional[Outcome]:
    """続きの起動の席を確かめる。登録簿の `name` の行の席が要求と同じなら None（本数を判定しない）。ラッパーの生死は見ない。

    席を書く前のバージョンが書いた行（`seat` のキーが無い）は、役と計画が要求と同じなら通し、起動の後に席を書く。更新の前から実行中の行の
    続き（回答の後の next・/goal の入れ直し・中止）を断らないためである。頼む側は実行中の行を読んでから続きの起動を打つ。

    行が無いか席が空で断るときは `items` に `no-seat` の項目を載せ、頼む側に起動の許可を通した打ち直しを促す。別の席を持つ行と、
    役か計画が違う `seat` のキーの無い行は、項目なしで断る（後者は今と同じ扱い。別の作業の行を打ち直しで置き換えさせない。#4575 の決定 6）。
    席が空の行でも、登録の役か計画が値を持ち要求と違えば、別の作業の行として項目なしで断る。つまり `no-seat` を返すのは、行が無いか、席が空で役と計画が要求と違わない（値が無いか同じ）行だけである。
    項目なしの断りでは不一致の中身と確かめる先（`ndf relay ls`）を書く。`no-seat` の理由には、上限の判定を伴う打ち直しを
    計画の起動の経路に任せることだけを書き、`--seated` を外す指示は書かない（それは頼む側が守る取り決めで、外すときは起動の許可が数えた `--held`
    も渡す。利用者が直接外すと実行中の作業を持つレーンが数に入らず上限を超える）。
    """
    entry = entries.get(name)
    legacy = entry is not None and "seat" not in entry
    if legacy and all(entry.get(k) == req.get(k) for k in ("role", "plan")):
        return None
    if entry is not None and entry.get("seat") == seat:
        return None
    # 別の作業の行を持つ名前では、打ち直すと上限に空きがあればその作業のラッパーを止めて置き換えるので、不一致の中身と確かめる先だけを示す
    check = _check_hint(name)
    if legacy:
        got = {k: entry.get(k) for k in ("role", "plan")}
        asked = {k: req.get(k) for k in ("role", "plan")}
        return Outcome(False, f"{name} の登録は席を書く前のバージョンのもので、役割・計画 {got} が要求 {asked} と違う。{check}", "refused")
    held = None if entry is None else entry.get("seat")
    if held:
        return Outcome(False, f"{name} の登録の席は {held} で、要求の席 {seat} と違う。{check}", "refused")
    # 席が空でも、登録の役か計画が値を持ち要求と違えば別の作業の行である。`no-seat` を返すと頼む側の打ち直しが置き換えるので、項目なしで断る
    differs = (
        {} if entry is None else {k: entry.get(k) for k in ("role", "plan") if entry.get(k) is not None and entry.get(k) != req.get(k)}
    )
    if differs:
        asked = {k: req.get(k) for k in differs}
        return Outcome(False, f"{name} の登録は席が空で、役割・計画 {differs} が要求 {asked} と違う。{check}", "refused")
    why = f"{name} の登録に席 {seat} が無い（登録が無いか席が空）。上限の判定を伴う続きの起動は、計画の起動の経路（`ndf lanes run`）が打ち直す"
    item: dict[str, Any] = {"refusal": named_cap.NO_SEAT, "name": name}
    # 頼む側は登録の識別子を打ち直しへ引き継ぎ、ハブは打ち直しの時点の識別子と比べる（応答の後に作られた別の登録を置き換えない）。
    # 識別子を使うのは新版の頼む側（`replace-seated`）と打ち直し（`replace-unseated`）だけなので、tmux のセッションはそのときだけ読む
    # （席が一致する続きの起動と、識別子を読まない 11.0.54 までの頼む側の要求に tmux の呼び出しを足さない）
    if req.get("kind") in (REPLACE_SEATED, REPLACE_UNSEATED):
        seen = tmux.session(name)
        if seen.known:
            item["registration"] = registration_id(entry, seen.ident)
        else:
            # セッションの有無を確かめられなければ識別子を返さない（頼む側は打ち直さず、次の読み直しで続きの起動から確かめ直す）
            why += "。tmux のセッションを確かめられないので、登録の識別子を返さない"
    return Outcome(False, why, "refused", [item])


def _check_hint(name: str) -> str:
    """別の作業の行を持つ名前で断るときに添える、確かめる先の文。"""
    return f"`ndf relay ls` で {name} の登録（role・plan・seat）を確かめる。別の作業のレーンなら止めずに残す"


def _unseated_ok(entries: Mapping[str, Mapping[str, Any]], name: str, seat: str, req: Mapping[str, Any], tmux: Tmux) -> Optional[Outcome]:
    """席なしからの打ち直し（種別 `replace-unseated`。`no-seat` の応答の後に `--seated` を外した起動）の確かめ。通れば None（続けて上限を判定する）。

    頼む側が `no-seat` を受け取ってから打ち直すまでに、別の作業が同じ名前で登録されることがある。上限の判定だけで通すとその作業の
    ラッパーを止めて置き換えるので、ハブの排他の中で読んだ今の登録簿で次の 2 つを確かめ、どちらかが違えば置き換えずに項目なしで断る
    （#4575 の決定 6）。

    - 今の登録の識別子（`registration_id`）が、応答の `registration` から頼む側が引き継いだ要求の `seen` と同じ（応答の時に登録が無かった名前へ、
      後から役割も計画も付けずに手で起動した登録も、識別子が変わるので断る。11.0.54 までのハブが登録の行を変えずに再起動した会話も、
      tmux のセッションが作り直されて識別子が変わるので断る）
    - `_seated_ok` が今も `no-seat` を返す登録（行が無いか、席が空で役と計画が要求と違わない）

    tmux のセッションの有無を確かめられなければ（`Tmux.session` の `known` が偽）、今の識別子を作れないので置き換えずに断る。
    """
    entry = entries.get(name)
    got = _seated_ok(entries, name, seat, req, tmux)
    # 今の登録の識別子は `_seated_ok` が断りの項目に載せた値を使う（計算し直さない）
    items = [] if got is None else [i for i in got.items if isinstance(i, dict) and i.get("refusal") == named_cap.NO_SEAT]
    if items and "registration" not in items[0]:
        return Outcome(False, f"{name} の tmux のセッションを確かめられないので置き換えない。{_check_hint(name)}", "refused")
    if items and req.get("seen") == items[0]["registration"]:
        return None
    current = None if entry is None else {k: entry.get(k) for k in ("role", "plan", "seat")}
    return Outcome(False, f"{name} の登録が席なしの応答の後に変わった（今の登録 {current}）。{_check_hint(name)}", "refused")


def registration_id(entry: Optional[Mapping[str, Any]], session: Optional[str] = None) -> str:
    """登録の識別子（行もセッションも無ければ `unregistered`）。登録の行の中身と tmux のセッションの識別（`Tmux.session` の `ident`。
    セッションが無いと確かめたときだけ None を渡す）の要約である。

    新版のハブは起動・再起動のたびに行の `launch` を変える。11.0.54 までのハブは同じバージョンでの再起動で行を変えないが、tmux のセッションを
    作り直すので、セッションの識別で起動の入れ替わりを見分ける（#4575 の決定 6）。
    """
    if entry is None and session is None:
        return NO_REGISTRATION
    text = json.dumps({"entry": None if entry is None else dict(entry), "session": session}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _preflight(ctx: Context, name: str, entry: Mapping[str, Any]) -> Optional[Outcome]:
    """対象を止める前に確かめられる起動の条件（導入のエントリポイントと作業ディレクトリ）。通れば None。"""
    if not identity.entrypoint(ctx.plugin_root).is_file():
        return Outcome(False, hub_decide.started(hub_decide.Started(False, False, False), name).reason, "precondition")
    cwd = _workdir(ctx, entry)
    if not cwd.is_dir():
        return Outcome(False, f"作業ディレクトリ {cwd} が無い。正しい --cwd で打ち直す", "precondition")
    return None


def _workdir(ctx: Context, entry: Mapping[str, Any]) -> Path:
    """起動する作業ディレクトリ。登録簿の行の `cwd`、無ければ状態の保存先。"""
    return Path(str(entry.get("cwd") or ctx.state_dir))


def restart(ctx: Context, name: str) -> Outcome:
    """止める前に上限とバージョンを判定し、通ったときだけ止めてから起動する。"""
    entries = registry.read_registry(hub_dir(ctx.state_dir))
    entry = entries.get(name)
    if entry is None:
        return Outcome(False, f"{name} は登録簿に無い。spawn で起動する", "invalid")
    # 混在の判定・本数の上限・対象の稼働は、記録を待った後の同じ一覧で判定する（#4575 の決定 7）
    running = registry.for_mix(ctx.state_dir, ctx.environ, ctx.version, name, ctx.monotonic, ctx.sleep)
    others = [r for r in running if r.name != name]
    refused = _refused(hub_decide.mixed(ctx.version, others), "precondition")
    if refused is not None:
        return refused
    target = any(r.name == name for r in running)
    limit = _max_named(ctx)
    # 上限の集計（`_own_count`）はバージョンの記録のあるラッパーだけを数えるので、差し引くのも集計に含めた対象のときだけにする。止める対象
    # かどうか（`target`）とは分ける（バージョンが未記録の対象を 2 回引いて上限を超えて起動しない）
    counted = any(r.name == name and r.version is not None for r in running)
    lanes = hub_decide.Lanes(_own_count(running), limit, counted)
    decided = hub_decide.restart(lanes)
    if not decided.ok:
        return _cap_refusal(decided.reason, hub_decide.others_running(lanes), limit)
    env = _checked_env(ctx, name, entry)
    if isinstance(env, Outcome):
        return env
    pending = ctx.pending()
    unstopped = _await_exit(ctx, name, target)
    if unstopped is not None:
        return unstopped
    # 起動し直すたびに登録の世代（`launch`）を変える。再起動の前の席なしの応答の識別子で打ち直した置き換えが、再起動した会話を止めない（#4575 の決定 6）
    entry = {**_current(entry), "version": ctx.version, "launch": uuid.uuid4().hex[:12]}
    got = _launch(ctx, name, entry, env)
    entries[name] = entry
    registry.save_registry(hub_dir(ctx.state_dir), entries)
    return _with_pending(got, pending)


def _checked_env(ctx: Context, name: str, entry: Mapping[str, Any]) -> "dict[str, str] | Outcome":
    """後継へ渡す環境。`NDF_RELAY_SPIN` が不正なら precondition の結果（#3864 の決定 13）。

    ラッパーの設定（`wrapper_settings`）で落ちる値を、動いているレーンを止める前に断る。確かめた環境を
    そのまま `_launch` へ渡し、起動の時に作り直さない（アカウントの選び方を読み直さず、確かめた値と食い違わない）。
    """
    env = spawn_env(ctx.environ, ctx.state_dir, name, entry)
    try:
        spin_of(env)
    except limits.EnvError as exc:
        return Outcome(False, f"{name} を起動しない: {exc}", "precondition")
    return env


def _current(entry: Mapping[str, Any]) -> dict[str, Any]:
    """登録簿の項目から前のバージョンの項目（`RETIRED_KEYS`）を外したもの。"""
    return {k: v for k, v in entry.items() if k not in RETIRED_KEYS}


def _await_exit(ctx: Context, name: str, running: bool) -> Optional[Outcome]:
    """動いていれば止めて終わるまで待つ。止められなければその結果、止めた・動いていなければ None。"""
    if not running:
        return None
    stopped = stop(ctx, name)
    return None if stopped.ok else stopped


def _refused(d: hub_decide.Decision, cause: str) -> Optional[Outcome]:
    """断る判断なら、その理由と `cause` の結果。進めるなら None。"""
    return None if d.ok else Outcome(False, d.reason, cause)


def _own_count(running: list[hub_decide.Running]) -> int:
    """動いているラッパーのうち、この NDF のもの（バージョンを持つもの）の数。"""
    return len([r for r in running if r.version is not None])


def _with_pending(got: Outcome, pending: Mapping[str, Any]) -> Outcome:
    """再起動の結果へ、待ちを抱えた実行の件数（読めなければその理由）と一覧を足す。"""
    note = pending.get("note")
    if note:
        summary = f"{got.summary}。待ちの一覧を読めない: {note}"
    else:
        summary = f"{got.summary}。待ちを抱えた実行 {len(pending.get('runs') or [])} 件"  # noqa: NDF501 外部コマンド: 読めなかった一覧は空
    return Outcome(got.ok, summary, got.cause, [*got.items, {"pending": pending.get("runs")}])


def stop(ctx: Context, name: str) -> Outcome:
    """tmux のセッションを止め、ラッパーの錠が空くまで待つ。"""
    lock = registry.wrapper_dir(ctx.state_dir, name) / registry.LOCK_FILE
    if not identity.lock_held(lock) and not ctx.tmux.has(name):
        return Outcome(True, f"{name} は動いていない")
    killed = ctx.tmux.kill(name)
    if not _wait_until(ctx, ctx.stop_wait, lambda: not identity.lock_held(lock)):
        return Outcome(False, f"{name} が {ctx.stop_wait.seconds:g} 秒で終わらない（tmux: {killed.detail}）", "wait_timeout")
    return Outcome(True, f"{name} を止めた")


def spawn_env(environ: Mapping[str, str], state_dir: Path, name: str, entry: Mapping[str, Any]) -> dict[str, str]:
    """名前つきのラッパーへ渡す環境（子のセッションの環境に、名前・役割・計画の名前を足す）。

    計画の名前（`NDF_RELAY_PLAN`）があれば、ラッパーは子の質問を計画のリクエストとして載せる（`lane_question`。#3035）。
    `NDF_RELAY_SPIN` は無くても空文字で入れる。tmux の `new-session` は渡した名前だけを `-e` で上書きするので、
    落とすと既存の tmux サーバーのグローバル環境に残る値を後継が読み、事前の確かめと食い違う（#3864 の決定 13）。
    """
    env = session_env.child_env(environ, state_dir)
    extra = {"NDF_RELAY_NAME": name, "NDF_RELAY_SPAWNED": "1", "NDF_RELAY_ROLE": entry.get("role"), "NDF_RELAY_PLAN": entry.get("plan")}
    env.update({k: str(v) for k, v in extra.items() if v})
    spin = environ.get("NDF_RELAY_SPIN")
    env["NDF_RELAY_SPIN"] = spin if spin is not None else ""
    return env


def _launch(ctx: Context, name: str, entry: Mapping[str, Any], env: Mapping[str, str]) -> Outcome:
    """確かめ済みの環境 `env`（`_checked_env`）で tmux のセッションを作り、ラッパーが立つのを確かめる。"""
    refused = _preflight(ctx, name, entry)
    if refused is not None:
        return refused
    # 前の起動の状態ファイルを `wrapper.prev.json` へ移す（既にあれば上書き）。残すと、起動したばかりのラッパーが書くまで前回の
    # バージョンが読める。消さずに移すのは、前回のセッションや終わった理由を起動に失敗した後も残すため（#4575 の決定 7、利用者の決定）
    # 対象のロックは空いていて、ハブの排他の下なので、確かめてから移す間にほかの書き手は無い
    directory = registry.wrapper_dir(ctx.state_dir, name)
    if (directory / registry.STATE_FILE).exists():
        (directory / registry.STATE_FILE).replace(directory / registry.PREV_STATE_FILE)
    ndf = identity.entrypoint(ctx.plugin_root)
    cwd = _workdir(ctx, entry)
    args = [str(a) for a in entry.get("args") or []]  # noqa: NDF501 利用者の入力: 引数が無ければ claude の既定
    started = ctx.tmux.start(name, cwd, [str(ndf), "relay", "run", "--name", name, "--", *args], env)
    if not started.ok:
        return Outcome(False, f"{name} の tmux のセッションを作れない: {started.detail}", "precondition")
    return _confirm(ctx, name)


def _confirm(ctx: Context, name: str) -> Outcome:
    """ラッパーが起動を続けているか、起動せずに終わったと確定するまで待つ。

    ラッパーは錠を取っただけでは判定で断って終わることがある（記録を待つ間は錠を持ったまま。#4575 の決定 7）。判定と停止要求の処理を
    通った状態を起動の成功とし、今回のラッパーが書いた `stopped` か、状態を書いた後に錠を放したことを終わりとして、期限を待たずに
    記録された理由を返す。毎回の確かめは `registry.start_seen` の 1 回の観測（状態ファイルを読んでから錠を見る）で判定する。
    """
    directory = registry.wrapper_dir(ctx.state_dir, name)
    lock = directory / registry.LOCK_FILE
    seen = [registry.START_UNKNOWN]

    def settled() -> bool:
        seen[0] = registry.start_seen(directory, lock)
        return seen[0].up or seen[0].ended is not None

    _wait_until(ctx, ctx.started, settled)
    last = seen[0]
    if last.ended is not None:
        return Outcome(False, f"{name} のラッパーが起動せずに終わった: {last.ended}", "precondition", [{"name": name}])
    facts = hub_decide.Started(True, ctx.tmux.has(name), last.up)
    got = hub_decide.started(facts, name)
    return Outcome(got.ok, got.reason, "" if got.ok else "precondition", [{"name": name}])


def listing(ctx: Context, activity: bool = False) -> list[dict[str, Any]]:
    """登録簿の各行に、動いているか・ラッパーの状態（`stalled` など。#3243）と理由を足す。

    `activity` が真（`ndf relay ls --activity`）なら、動いている行に conductor の活動（`turn_done`・`moved`・`background`。
    #4036）も載せる。偽なら活動を読まず 3 つとも None。/proc の親の一覧はシェルの生死を確かめる行まで進んだときに 1 度だけ読み、
    全行で共有する。
    """
    running = set(registry.busy_names(ctx.state_dir))
    entries = registry.read_registry(hub_dir(ctx.state_dir))
    look = _look() if activity and running else None
    out = []
    # 登録簿の行と、登録簿に無く錠を持つラッパー（ハブが数えるラッパーをすべて載せる。#3989 の決定 3）
    for name in sorted(set(entries) | set(running)):
        state = registry.read_state(registry.wrapper_dir(ctx.state_dir, name))
        status = (state or {}).get("state") if name in running else "stopped"  # noqa: NDF501 ファイル: 状態が無ければ起動の途中
        row = {"name": name, "running": name in running, "state": status, "reason": (state or {}).get("reason")}  # noqa: NDF501 ファイル: 状態が無ければ理由も無い
        listed = {**row, **_current(entries[name]), "registered": True} if name in entries else {**row, "registered": False}
        session = _session(state, listed.get("cwd"))
        wrapper = registry.wrapper_dir(ctx.state_dir, name)
        paths = {"transcript": (state or {}).get("transcript")}  # noqa: NDF501 ファイル: 状態が無ければ活動を読まない
        seen = (
            observe.conductor_activity({**session, **paths}, wrapper, look)
            if look is not None and name in running
            else dict(observe.NO_ACTIVITY)
        )
        out.append({**listed, **session, **seen})
    return out


def _look() -> observe.Look:
    """活動を読む材料（#4036）。会話の記録は Stop の hook と同じ末尾の大きさ（`hook.transcript-tail`）だけ読む。
    会話の記録の場所はラッパーの状態の値を使うので、一覧を呼ぶ側の環境を渡さない。"""
    size = int(limits.value("hook.transcript-tail", "count"))
    return observe.Look(time.time(), size, functools.cache(observe.process_children))


def _session(state: Optional[Mapping[str, Any]], cwd: Any) -> dict[str, Any]:
    """会話の記録を組む材料とラッパーの pid（#4036）。`cwd` は `claude` を起動した場所（状態の値）を、状態に無ければ登録簿の値を使う。"""
    if state is None:
        return {"session_id": None, "cwd": cwd, "pid": None}
    return {"session_id": state.get("session_id"), "cwd": state.get("cwd") or cwd, "pid": state.get("pid")}


def _log(base: Path, rid: str, got: Outcome) -> None:
    signals.append_jsonl(base / LOG_FILE, {"request": rid, "ok": got.ok, "summary": got.summary, "cause": got.cause})
