"""リレーハブ: 名前つきのラッパーの起動（spawn）・再起動（restart）・停止（stop）・一覧（ls）。

頼む側はリクエストを `relay/hub/requests-v2/<id>.json` へ書き、リレーハブの排他（`hub.lock`）を取れたら自分がリレーハブに
なって、溜まったリクエストを古い順に 1 本ずつ処理する（常駐のプロセスを持たない）。結果は `results/<id>.json` へ書き、
頼んだ側が読んで消す。登録簿 `registry.json` を書くのは排他を持つリレーハブだけである。

- 本数は、起動の種類によらず、動いているラッパーと要求の `held`（実行中の行を持つレーンの名前。ラッパーの生死を問わない）の和集合で
  数える（#4044 の決定 1）。`held` は、置き換えの起動では起動の許可が、通常の起動と再起動では頼む側が載せる。`held` の無い要求は
  動いているラッパーだけを数える。`held` にある名前の通常の起動は、席を消さないよう断り、再起動へ案内する。頼む側が名前を
  読めなかったか、読めない計画が残る要求（`held_unknown`）では、登録簿にある名前の通常の起動を同じく断る（PR 5137 の r1-1・r5-1）。
  頼む側は通常の起動を種別 `spawn-held` で頼み、旧版のハブに `held` を読まずに処理させない（r5-2）
- 再起動は、止める前に上限を判定し、通ったときだけ止めてから起動する（#2753。`_over_cap` が対象を除いた本数で判定する）。上限は名前つきの
  ラッパーの数だけで、1 日の起動の回数を持たない（#3864 の決定 13。暴走止めはラッパーの再起動ループの検出が持つ）
- 本数の上限は判定のたびにマシンの設定 → 頼む側が要求に載せた値（頼む側の環境変数 → 上限の設定）の順で読む（#3989 の決定 4）。
  上限で断った結果の `items` に `{"refusal": "max-named", "running", "cap"}` の項目を載せる
- 置き換えの起動（`spawn --replace --seat <席>`。要求の種別は `replace`）は、止める前に対象を除いた本数で判定する。続きの起動（`--seated`）は、行を始める起動が
  登録簿に書いた席と同じ席なら本数を判定しない。席を書く前のバージョンが書いた行（`seat` のキーが無い）は、役と計画が同じなら初回の
  続きの起動で席を書く（#3989 の決定 3・7）
- 置き換えの種別（と通常の起動の種別 `spawn-held`）を知らない旧版のハブが処理すると「知らないリクエスト」で返るので、頼む側は同じ中身を新しい要求 ID で書き直し（旧版は結果を
  書いてから要求を消すので、同じパスへの書き直しはその削除に消される）、対応版のハブが
  処理するまで待つ（旧版が通常の起動として席を書かずに起動しない）
- 一覧は登録簿の行に加え、登録簿に無く錠を持つラッパーも `registered: false` で載せる（ハブが数えるラッパーをすべて載せる）
- 起動が「起動した」を返すのは、ラッパーの錠が取られ、tmux のセッションが残っているときだけ（#2563）
- ラッパーの保存先（プラグインの `bin/ndf`）が無ければ、理由と打ち直しのコマンドを返す（#2583）
- バージョンの違うラッパーが動いていれば起動しない（3341-2。`hub_decide.mixed`）。バージョンが未記録の今のバージョンの保存先のラッパーは
  起動の途中のこともあるので、記録を短く待ってから判定する（`registry.for_mix`。#4575 の決定 7）
- 登録簿に行が無いか席が空の続きの起動は、`items` に `{"refusal": "no-seat", "name"}` を載せて断る。頼む側は起動の許可を通して
  `--seated` を外し、許可が数えた `--held` を渡して打ち直す（#4575 の決定 6）。席が空でも役か計画が要求と違う行は項目なしで断る
- 再起動の結果に、待ちを抱えた実行の一覧（`ndf plan pending`）を載せる（docs/specifications/ndf-rebuild.md の決定 86）
- リクエストには頼んだ側の導入（プラグインの根とバージョン）を載せ、起動・再起動はリレーハブ自身ではなくその導入の
  `bin/ndf` とバージョンで行う（#3909。更新前に起動したコマンドがリレーハブでも、新しい導入を選んだ頼みを旧版で起動しない）。
  受付箱は導入を読まない旧版の `requests/` と分け（`REQUESTS_DIR`）、旧版のリレーハブには新しいリクエストを見せない
"""

from __future__ import annotations

import dataclasses
import functools
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional, Union

from ndf import identity
from ndf.contracts import limits, named_cap
from ndf.core import places
from ndf.domains.relay import claude_args, hub_decide, observe, registry, session_env, signals, switch_decide
from ndf.domains.relay.tmux import Tmux

LOCK_FILE = "hub.lock"
STATE_FILE = "hub.json"
LOG_FILE = "hub-log.jsonl"
# 前のバージョンが登録簿の項目に書いた 1 日の起動の回数。読まず、書き戻す項目と一覧から外す（#3864 の決定 13）
RETIRED_KEYS = ("starts",)
# 受付箱。導入（plugin_root・version）を読まない旧版は `requests/` だけを読むので、別の名前にして旧版に処理させない（#3909）。
# 旧版の頼む側は自分の drain で `requests/` を処理する（排他は共通の hub.lock）
REQUESTS_DIR = "requests-v2"
# 置き換えの起動の要求の種別と、知らない種別への回答の頭（旧版のハブも同じ文で返す）
REPLACE = "replace"
# 頼む側が `held`・`held_unknown` を載せる通常の起動の要求の種別。旧版のハブはこれらを読まずに登録簿の席と起動引数を上書きするので、
# 旧版が知らない種別にして断らせ、頼む側が対応版のハブへ送り直す（PR 5137 の r5-2）。種別 `spawn` は旧版の頼む側の要求として受ける
HELD_SPAWN = "spawn-held"
# 登録時の権限の指定（すべてのセッションに付く引数）を保ち、最初の入力と会話の選び方だけを今回の起動で替える再起動（`restart --resume`・
# `--fresh`。要求の `resume` は会話 ID か None）。登録簿の起動引数は書き換えない。旧版のハブは要求の `resume` を読まずに登録時の最初の
# 入力を送り直すので、旧版が知らない種別にして断らせる（#5214 の r4-1・r4-5）
RESTART_AGAIN = "restart-again"
# `restart-again` で起動したことの記録（登録簿の行のキー）。値は要求の `after`（止まった起動のラッパーの pid）・`resume`と、
# 起動したラッパーの `pid`・会話の `session_id`・結果の `summary`。同じ停止から打ち直した要求（同じ `after`）に、起動し直さずに
# 最初の結果を返すのに使う（起動したラッパーが既に終わっていても新しい会話を作らない。#5214 の r5-2・r6-1）。ほかの再起動で外す
AGAIN_KEY = "again"
# `restart --resume <ID> --redo-next` が続けた会話へ送る決まった指示。会話が ndf-next のブロックをもう一度出すと、新しいバージョンの
# ラッパーが通常のカットポイントとして新しい会話へ移す（カットポイントでメジャーバージョンの違いで止まったときの続け方。r8-1）
REDO_NEXT_PROMPT = "NDF のバージョンが上がったため、ラッパーを起動し直した。直前の応答で出した ndf-next のブロックを、中身を変えずにもう一度出して応答を終える"
# `restart-again` の対象が終わる途中のときの断りの項目（`refusal`）。頼んだ側（`submit`）が錠の空きと tmux のセッションの消滅を
# 待って、項目の `wait`（待ちの登録のトークン）を付けて同じ要求を送り直す
EXITING = "exiting"
# 終わる途中の対象への復旧の待ちの登録（`<名前>.json`。中身はトークン `token`）。リレーハブが断りと一緒に書き、送り直しの要求が
# 同じトークンを持つときだけ起動へ進める。待つ間に同じ名前へ届いた `stop` が消すので、停止の後に復旧が起動しない（r10-3）
AGAIN_WAIT_DIR = "again-wait"
# `restart --resume` の会話 ID が満たす形（空白以外の文字を 1 つ以上含む）。引数の確かめ・規約の生成（JSON Schema の
# ECMAScript の正規表現）・リレーハブの確かめが同じ値を読む。`\S` は Python と ECMAScript で空白の範囲が違う（Python は U+0085・
# U+001C〜U+001F を空白とし、ECMAScript は U+FEFF を空白とする）ので、両方の空白の和を明示した文字の集合で書く（r10-6）
SESSION_ID_PATTERN = r"[^\t\n\v\f\r\x1c-\x1f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]"
# 旧版のハブが断ったら送り直す種別
RESENT_KINDS = (REPLACE, HELD_SPAWN, RESTART_AGAIN)
UNKNOWN_KIND = "知らないリクエスト"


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
    # 止めたラッパーが使用率の取得の途中なら、始めた認証の保存（POST の応答と登録の排他の待ち）を終えてから終わる。
    # `stop` はその最長（`account_files.refresh_hold`）を `stop_wait` に足して待つ（#5215）
    save_wait: float = 0.0
    pending: Callable[[], Mapping[str, Any]] = field(default=lambda: {"runs": [], "note": ""})
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    # 要求に載った頼む側の上限（マシンの設定が無いときに使う。`requester` が載せる）
    fallback_cap: Optional[Union[named_cap.Cap, named_cap.NamedCapError]] = None


def hub_dir(state_dir: Path) -> Path:
    return state_dir / places.relpath("relay-hub")


def submit(ctx: Context, request: Mapping[str, Any], seats: Optional[Callable[[], Mapping[str, Any]]] = None) -> Outcome:
    """リクエストを書き、結果が出るまで待つ（排他が空けば自分で処理する）。

    リクエストには頼んだ側の導入（`plugin_root`・`version`）を載せる。別のプロセスがリレーハブでも、その導入で処理させる（#3909）。
    `restart-again` の対象が終わる途中（`EXITING`）と返れば、リレーハブの排他の外で対象の錠が空き、tmux の同じ名前のセッションが
    消えるまで待ち、待ちの登録のトークンを付けて同じ要求を 1 回だけ送り直す（ほかの名前への要求を待たせず、利用者にも打ち直させない。
    r8-8・r9-5・r10-4）。待つ間に同じ名前が止められていれば、リレーハブが登録を消してあり、送り直しは起動しない（r10-3）。
    `seats` は実行中の行を持つレーンを読み直して要求の `held`・`held_unknown` を返す手で、待つ間に確保・解放されたレーンの
    スロットを送り直しの上限の判定に使う（r10-5）。
    """
    got = _submit_once(ctx, request)
    exiting = [i for i in got.items if i.get("refusal") == EXITING]
    if not exiting:
        return got
    name = str(exiting[0]["name"])
    lock = registry.wrapper_dir(ctx.state_dir, name) / registry.LOCK_FILE
    wait = _exit_wait(ctx)
    # tmux はラッパーが錠を放した後にセッションを片付けるので、錠が空いてからセッションの消滅も待つ（tmux は錠が空くまで聞かない）
    if not _wait_until(ctx, wait, lambda: not identity.lock_held(lock) and not ctx.tmux.has(name)):
        return Outcome(False, f"{got.summary}。{wait.seconds:g} 秒待っても終わらない。終わってから同じコマンドを打ち直す", "wait_timeout")
    again = {**request, **(seats() if seats is not None else {})}
    return _submit_once(ctx, {**again, "wait": exiting[0].get("wait")})


def _submit_once(ctx: Context, request: Mapping[str, Any]) -> Outcome:
    """リクエストを 1 回書き、結果が出るまで待つ。"""
    base = hub_dir(ctx.state_dir)
    payload = {**request, "plugin_root": str(ctx.plugin_root), "version": ctx.version}
    if _carries_cap(request):
        payload["cap"] = _requested_cap(ctx.environ)
    # 書いた要求のパスと、その結果のパス（再送のたびに新しい要求 ID へ切り替える）
    paths = [_write_request(base, payload)]

    got: list[dict[str, Any]] = []

    def answered() -> bool:
        drain(ctx)
        result = paths[0][1]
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
    """置き換えか通常の起動の要求を、その種別を知らない旧版のハブが断った回答か。"""
    kind = request.get("kind")
    return kind in RESENT_KINDS and data.get("cause") == "invalid" and data.get("summary") == f"{UNKNOWN_KIND}: {kind}"


def _carries_cap(request: Mapping[str, Any]) -> bool:
    """要求に頼む側の上限を載せるか（再起動と、席を指定しない起動）。"""
    return request.get("kind") in ("restart", RESTART_AGAIN, "spawn", HELD_SPAWN) or (
        request.get("kind") == REPLACE and not request.get("seated")
    )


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


def drain(ctx: Context) -> bool:
    """排他を取れたら溜まったリクエストを古い順に処理する。取れなければ偽。"""
    base = hub_dir(ctx.state_dir)
    base.mkdir(parents=True, exist_ok=True)
    with signals.held(base / LOCK_FILE, 0) as owned:
        if not owned:
            return False
        signals.replace_json(base / STATE_FILE, {"pid": os.getpid(), "version": ctx.version, "at": signals.now_iso()})
        requests = base / REQUESTS_DIR
        for path in sorted(requests.glob("*.json")) if requests.is_dir() else []:
            got = _handle_file(ctx, path)
            if got is None:
                continue
            _log(base, path.stem, got)
            if not path.is_file():
                continue  # 処理の間に頼む側が期限切れで消した。誰も読まない結果を書かない
            signals.replace_json(base / "results" / path.name, got._asdict())
            path.unlink(missing_ok=True)
        return True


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
        if kind in ("spawn", HELD_SPAWN, REPLACE):
            return spawn(requester(ctx, req), req)
        if kind in ("restart", RESTART_AGAIN):
            return restart(requester(ctx, req), req)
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
    """新しく起動する。`replace` なら同じ名前のラッパーを、止める前に上限を判定してから置き換える（#3989 の決定 7）。"""
    entries = registry.read_registry(hub_dir(ctx.state_dir))
    replacing, seat = req.get("kind") == REPLACE, req.get("seat")
    admitted = _spawn_admitted(ctx, req, entries, replacing)
    if isinstance(admitted, Outcome):
        return admitted
    name, target = admitted
    entry: dict[str, Any] = {k: req.get(k) for k in ("cwd", "args", "role", "plan")}
    # 席を持たない起動も `seat` のキーを書く（キーの無い行は席を書く前のバージョンの行として扱う。_seated_ok）
    entry["seat"] = seat if replacing else None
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
    skip = asked if replacing else None
    # 混在の判定・本数の上限・対象の稼働は、記録を待った後の同じ一覧で判定する（#4575 の決定 7）
    # 置き換えでは対象を除いてバージョンの混在を判定する（対象だけが旧版なら置き換えで直る）
    running, mix = registry.checked_mix(ctx.state_dir, ctx.environ, ctx.version, skip, ctx.monotonic, ctx.sleep)
    names = {r.name for r in running}
    name = asked if asked is not None else _next_name(names | set(entries))
    registry.wrapper_dir(ctx.state_dir, name)  # 名前の形を tmux を起動する前に確かめる（違えば RegistryError）
    target = name in names or ctx.tmux.has(name)
    refused = _refused(mix, "precondition")
    if refused is not None:
        return refused
    if target and not replacing:
        return Outcome(False, f"{name} は既に動いている", "refused")
    held = _held(req)
    # 実行中の行を持つレーンを通常の起動で起動すると、登録簿の席が消えて次の続きの起動が断られる（#4044 の決定 1）
    if not replacing and name in held:
        return Outcome(False, f"{name} は実行中の行を持つレーンのラッパー。`ndf relay restart {name}` で起動し直す", "refused")
    # 頼む側が名前を読めなければ、どの登録が実行中の行を持つか分からない。登録簿にある名前は席と起動引数を置き換えない（PR 5137 の r1-1）
    if not replacing and req.get("held_unknown") is True and name in entries:
        # 断った後に耐久ワークフローがレーンを起動し直しうるので、restart だけを案内しない（PR 5137 の r5-6）
        why = (
            f"{name} は登録簿にあり、実行中の行を持つレーンか確かめられない。作業を続けるなら計画の再開の手順（`ndf lanes`）を使う。"
            f"登録時の引数で起動し直すなら、対象を確かめて `ndf relay restart {name}`。動いている作業を打ち切るなら、先に利用者の承認を得る"
        )
        return Outcome(False, why, "refused")
    if req.get("seated"):
        refused = _seated_ok(entries, name, str(req.get("seat")), req)
    else:
        # 本数はどの起動の種類でも要求の held との和集合で数える（#4044 の決定 1）。通常の起動は対象が無いので held から除かない
        refused = _over_cap(ctx, running, name if replacing else None, held)
    return (name, target) if refused is None else refused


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


def _seated_ok(entries: Mapping[str, Mapping[str, Any]], name: str, seat: str, req: Mapping[str, Any]) -> Optional[Outcome]:
    """続きの起動の席を確かめる。登録簿の `name` の行の席が要求と同じなら None（本数を判定しない）。ラッパーの生死は見ない。

    席を書く前のバージョンが書いた行（`seat` のキーが無い）は、役と計画が要求と同じなら通し、起動の後に席を書く。更新の前から実行中の行の
    続き（回答の後の next・/goal の入れ直し・中止）を断らないためである。頼む側は実行中の行を読んでから続きの起動を打つ。

    行が無いか席が空で断るときは `items` に `no-seat` の項目を載せ、頼む側に起動の許可を通した打ち直しを促す。別の席を持つ行と、
    役か計画が違う `seat` のキーの無い行は、項目なしで断る（後者は今と同じ扱い。別の作業の行を打ち直しで置き換えさせない。#4575 の決定 6）。
    席が空の行でも、登録の役か計画が値を持ち要求と違えば、別の作業の行として項目なしで断る（席も役も計画も無い手で起動した行だけを
    `no-seat` にする）。項目なしの断りでは不一致の中身と確かめる先（`ndf relay ls`）を書く。`no-seat` の理由には、上限の判定を伴う打ち直しを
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
    check = f"`ndf relay ls` で {name} の登録（role・plan・seat）を確かめる。別の作業のレーンなら止めずに残す"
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
    items = [{"refusal": named_cap.NO_SEAT, "name": name}]
    why = f"{name} の登録に席 {seat} が無い（登録が無いか席が空）。上限の判定を伴う続きの起動は、計画の起動の経路（`ndf lanes run`）が打ち直す"
    return Outcome(False, why, "refused", items)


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


def restart(ctx: Context, req: Mapping[str, Any]) -> Outcome:
    """止める前に上限とバージョンを判定し、通ったときだけ止めてから起動する。本数は要求の `held` も数える（対象は除く）。

    `restart-again` は止まった対象だけを起動し、動いている対象は止めない（`_again_running`）。
    """
    name = str(req["name"])
    entries = registry.read_registry(hub_dir(ctx.state_dir))
    entry = entries.get(name)
    if entry is None:
        return Outcome(False, f"{name} は登録簿に無い。spawn で起動する", "invalid")
    # 混在の判定・本数の上限・対象の稼働は、記録を待った後の同じ一覧で判定する（#4575 の決定 7）
    running, mix = registry.checked_mix(ctx.state_dir, ctx.environ, ctx.version, name, ctx.monotonic, ctx.sleep)
    refused = _refused(mix, "precondition")
    if refused is not None:
        return refused
    target = any(r.name == name for r in running)
    again = req.get("kind") == RESTART_AGAIN
    args = _again_args(entry, req) if again else None
    if isinstance(args, Outcome):
        return args
    if again:
        # 止める対象があるかは錠でも見る（バージョンの記録の無いラッパーも止めない）。tmux のセッションだけが残る形は、
        # 同じ名前のセッションを作れずに起動が断る（`_launch`。tmux を 1 回余分に起動しない。r6-6）
        lock = registry.wrapper_dir(ctx.state_dir, name) / registry.LOCK_FILE
        seen = _again_seen(ctx, name, entry, req, target or identity.lock_held(lock))
        if seen is not None:
            return seen
    # 上限の集計（`_over_cap`）はバージョンの記録のあるラッパーだけを数え、差し引くのも集計に含めた対象のときだけにする。止める対象
    # かどうか（`target`）とは分ける（バージョンが未記録の対象を 2 回引いて上限を超えて起動しない）
    refused = _over_cap(ctx, running, name, _held(req))
    if refused is not None:
        return refused
    env = _checked_env(ctx, name, entry)
    if isinstance(env, Outcome):
        return env
    pending = ctx.pending()
    # 復旧（`restart-again`）は止まった対象だけを起動する。動いている対象は `_again_seen` が断るので、ここで止めない（r9-4）
    unstopped = _await_exit(ctx, name, target and not again)
    if unstopped is not None:
        return unstopped
    entry = {**_current(entry, AGAIN_KEY), "version": ctx.version}
    got = _launch(ctx, name, entry if args is None else {**entry, "args": args}, env)
    if again and got.ok:
        got = _again_record(ctx, name, entry, req, got)
    entries[name] = entry
    registry.save_registry(hub_dir(ctx.state_dir), entries)
    return _with_pending(got, pending)


def _again_seen(ctx: Context, name: str, entry: Mapping[str, Any], req: Mapping[str, Any], alive: bool) -> Optional[Outcome]:
    """`restart-again` を起動へ進める前の判定。進めるなら None。

    1. 要求の `after`（止まった起動のラッパーの pid。停止の 1 行が示す）が記録の `after` と同じなら、同じ停止からの打ち直しとして
       起動せずに最初の結果を返す（会話が違えば断る）
    2. `after` が今の状態の pid と違えば、古い停止の案内なので、今の対象を示して断る。止めることは案内しない
       （止めても同じ要求は通らず、動いている作業を打ち切るだけになる。r7-2）
    3. `after` の pid のラッパーが終わる途中なら、待ちを登録し、断りの項目 `EXITING` を付けて返す。頼んだ側が終わるのを待って
       送り直す（r8-8・r9-5・r10-3）。送り直しの要求（`wait` あり）は、登録が残りトークンが同じときだけ進める。
       `--redo-next` は、止まった起動がカットポイントでメジャーバージョンが違って止まったことと、`resume` がその会話であることも
       確かめる（r9-3・r10-1）
    4. `after` なしで対象が動いていれば止めずに断る（動いている会話の作業を利用者の承認なしに打ち切らない。r5-1）
    状態ファイルの pid は `after` があるときだけ読む（r8-15）。
    """
    after = req.get("after")
    cancelled = _again_wait_taken(ctx, name, req)
    if cancelled is not None:
        return cancelled
    done = entry.get(AGAIN_KEY)
    if after is not None and isinstance(done, Mapping) and done.get("after") == after:
        if any(done.get(k) != req.get(k) for k in ("resume", "redo_next")):
            return Outcome(
                False, f"{name} は同じ停止から別の会話で起動し直してある（{done.get('summary')}）。ndf relay ls で確かめる", "refused"
            )
        item = {"name": name, "pid": done.get("pid"), "session_id": done.get("session_id")}
        return Outcome(True, f"{name} は同じ要求で既に起動し直してある。起動し直さない（最初の結果: {done.get('summary')}）", "", [item])
    if after is not None:
        pid = registry.state_pid(registry.wrapper_dir(ctx.state_dir, name))
        if pid != after:
            now = "動いている" if alive else "止まっている"
            return Outcome(
                False,
                f"停止の案内の pid {after} は今の {name} の起動ではない（今の pid は {pid}、{now}）。古い案内なので打ち直さず、止めもしない。"
                f"今の {name} の状態は ndf relay ls で確かめる",
                "refused",
            )
        if alive:
            # 止まる途中。リレーハブの排他の中では待たず、頼んだ側が終わるのを待って送り直す（`submit`。r9-5）。止めはしない（r9-4）。
            # 待ちを登録し、待つ間に届いた同じ名前の `stop` が取り消せるようにする（r10-3）
            token = uuid.uuid4().hex
            signals.replace_json(_again_wait_path(ctx, name), {"token": token})
            return Outcome(False, f"{name}（pid {after}）は終わる途中", "refused", [{"refusal": EXITING, "name": name, "wait": token}])
        return _redo_mismatch(ctx, name, req)
    if alive:
        return Outcome(
            False,
            f"{name} は動いている。restart の --resume・--fresh は止まったラッパーだけを起動し直す。動いている会話の作業を打ち切るので、"
            f"続けるなら利用者の承認を得てから ndf relay stop {name} で止め、止まってから打ち直す",
            "refused",
        )
    return None


def _again_wait_path(ctx: Context, name: str) -> Path:
    """終わる途中の対象への復旧の待ちの登録のパス。"""
    return hub_dir(ctx.state_dir) / AGAIN_WAIT_DIR / f"{name}.json"


def _again_wait_taken(ctx: Context, name: str, req: Mapping[str, Any]) -> Optional[Outcome]:
    """送り直しの要求（`wait` あり）なら待ちの登録を消費する。登録が無いかトークンが違えば、待つ間に止められたとして断る（r10-3）。"""
    token = req.get("wait")
    if token is None:
        return None
    path = _again_wait_path(ctx, name)
    try:
        held = json.loads(path.read_text(encoding="utf-8")).get("token")
    except (OSError, ValueError, AttributeError):  # 登録が無い・読めないのは、待つ間に取り消されたのと同じ
        held = None
    if held != token:
        return Outcome(
            False,
            f"{name} の終わりを待つ間に停止か別の復旧を受けたので、この復旧は起動しない。{name} の状態は ndf relay ls で確かめる",
            "refused",
        )
    path.unlink(missing_ok=True)
    return None


def _redo_mismatch(ctx: Context, name: str, req: Mapping[str, Any]) -> Optional[Outcome]:
    """`--redo-next` の対象を確かめる。止まった起動がカットポイントでメジャーバージョンが違って止まり（`registry.MAJOR_CUT`）、
    `resume` がその会話のときだけ通す（手で終えた会話や別の会話にブロックを出し直させない。r9-3・r10-1）。

    断りの文に会話 ID を書かない。結果はリレーハブの記録（`hub-log.jsonl`）にも写るので、状態ファイルの値を写さない（r10-2）。
    """
    if not req.get("redo_next"):
        return None
    state = registry.read_state(registry.wrapper_dir(ctx.state_dir, name))
    if state is None or state.get(registry.MAJOR_CUT) is not True:
        return Outcome(
            False,
            f"{name} の止まった起動は、カットポイントでメジャーバージョンが違って止まったものではない。--redo-next は外し、"
            f"{name} の状態を ndf relay ls で確かめる",
            "refused",
        )
    if state.get("session_id") == req.get("resume"):
        return None
    return Outcome(False, f"--resume の会話 ID が、止まった {name} の会話と違う。停止の 1 行に出た会話 ID を渡す", "refused")


def _again_record(ctx: Context, name: str, entry: dict[str, Any], req: Mapping[str, Any], got: Outcome) -> Outcome:
    """`restart-again` で起動したラッパーの pid と会話を登録簿の行に記録し、結果の項目にも載せる（同じ停止からの打ち直しに返す）。"""
    directory = registry.wrapper_dir(ctx.state_dir, name)
    state = registry.read_state(directory)
    pid = registry.state_pid(directory)
    # --fresh の会話 ID は、起動したラッパーが状態に書いていればその値（まだ書いていなければ None）
    session = req.get("resume") if req.get("resume") is not None else None if state is None else state.get("session_id")
    entry[AGAIN_KEY] = {
        "after": req.get("after"),
        "resume": req.get("resume"),
        "redo_next": req.get("redo_next"),
        "pid": pid,
        "session_id": session,
        "summary": got.summary,
    }
    return got._replace(items=[{"name": name, "pid": pid, "session_id": session}])


def _again_args(entry: Mapping[str, Any], req: Mapping[str, Any]) -> "list[str] | Outcome":
    """`restart-again` の今回の起動引数。登録時の引数のうちすべてのセッションに付くもの（権限の指定など）に、要求の会話 ID を足す。

    登録時の引数を分けられない（ラッパーを挟まない起動の形）ときは、起動せずに precondition の結果を返す。
    """
    parsed = claude_args.parse([str(a) for a in entry.get("args") or []], {}, True)  # noqa: NDF501 利用者の入力: 引数が無ければ claude の既定
    if parsed.passthrough:
        return Outcome(
            False,
            f"登録時の起動引数を分けられない（{parsed.passthrough}）。登録時の入力のまま起動し直すなら restart を --resume・--fresh なしで打つ",
            "precondition",
        )
    resume = req.get("resume")
    if resume is not None and (not isinstance(resume, str) or not re.search(SESSION_ID_PATTERN, resume)):
        # 空の会話 ID を `--fresh` と同じに扱わない（再開のつもりの要求で新しい会話に置き換えない。r5-8）
        return Outcome(False, "会話 ID が空。続ける会話の ID を渡す。新しい会話を始めるなら --fresh を付ける", "invalid")
    if req.get("redo_next") and (resume is None or req.get("after") is None):
        # 止まった起動の pid が無いと、どの停止のブロックを出し直すかを確かめられない（r10-1）
        return Outcome(False, "--redo-next は --resume と --after と一緒に渡す（停止の 1 行の会話 ID と pid）", "invalid")
    # --redo-next は、続けた会話に決まった指示でブロックをもう一度出させる。ブロックの中身は引数に入れない（r8-1）
    redo = ["--", REDO_NEXT_PROMPT] if req.get("redo_next") else []
    return [*parsed.carried, *(["--resume", resume] if resume is not None else []), *redo]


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


def _current(entry: Mapping[str, Any], *dropped: str) -> dict[str, Any]:
    """登録簿の項目から前のバージョンの項目（`RETIRED_KEYS`）と `dropped` を外したもの。"""
    return {k: v for k, v in entry.items() if k not in RETIRED_KEYS and k not in dropped}


def _await_exit(ctx: Context, name: str, running: bool) -> Optional[Outcome]:
    """動いていれば止めて終わるまで待つ。止められなければその結果、止めた・動いていなければ None。"""
    if not running:
        return None
    stopped = stop(ctx, name)
    return None if stopped.ok else stopped


def _refused(d: hub_decide.Decision, cause: str) -> Optional[Outcome]:
    """断る判断なら、その理由と `cause` の結果。進めるなら None。"""
    return None if d.ok else Outcome(False, d.reason, cause)


def _with_pending(got: Outcome, pending: Mapping[str, Any]) -> Outcome:
    """再起動の結果へ、待ちを抱えた実行の件数（読めなければその理由）と一覧を足す。"""
    note = pending.get("note")
    if note:
        summary = f"{got.summary}。待ちの一覧を読めない: {note}"
    else:
        summary = f"{got.summary}。待ちを抱えた実行 {len(pending.get('runs') or [])} 件"  # noqa: NDF501 外部コマンド: 読めなかった一覧は空
    return Outcome(got.ok, summary, got.cause, [*got.items, {"pending": pending.get("runs")}])


def _exit_wait(ctx: Context) -> Wait:
    """ラッパーが終わるのを待つ上限（`stop_wait` と認証の保存の最長 `save_wait` の和）。"""
    return Wait(ctx.stop_wait.seconds + ctx.save_wait, ctx.stop_wait.interval)


def stop(ctx: Context, name: str) -> Outcome:
    """tmux のセッションを止め、ラッパーの錠が空くまで待つ（上限は `stop_wait` と認証の保存の最長 `save_wait` の和）。"""
    lock = registry.wrapper_dir(ctx.state_dir, name) / registry.LOCK_FILE  # 名前の形を確かめてから登録を消す
    # 終わる途中の対象への復旧の待ちを取り消す（停止の後に送り直しの復旧が起動しない。r10-3）
    _again_wait_path(ctx, name).unlink(missing_ok=True)
    if not identity.lock_held(lock) and not ctx.tmux.has(name):
        return Outcome(True, f"{name} は動いていない")
    killed = ctx.tmux.kill(name)
    wait = _exit_wait(ctx)
    if not _wait_until(ctx, wait, lambda: not identity.lock_held(lock)):
        return Outcome(False, f"{name} が {wait.seconds:g} 秒で終わらない（tmux: {killed.detail}）", "wait_timeout")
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
    moved = (directory / registry.STATE_FILE).exists()
    if moved:
        (directory / registry.STATE_FILE).replace(directory / registry.PREV_STATE_FILE)
    ndf = identity.entrypoint(ctx.plugin_root)
    cwd = _workdir(ctx, entry)
    args = [str(a) for a in entry.get("args") or []]  # noqa: NDF501 利用者の入力: 引数が無ければ claude の既定
    started = ctx.tmux.start(name, cwd, [str(ndf), "relay", "run", "--name", name, "--", *args], env)
    if not started.ok:
        # 同じ名前のセッションが残るなどで作れなければ、ラッパーは起動していないので移した状態を戻す（止まった起動の記録を残す。r6-6）
        if moved and not (directory / registry.STATE_FILE).exists():
            (directory / registry.PREV_STATE_FILE).replace(directory / registry.STATE_FILE)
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
    """登録簿の各行に、動いているか・ラッパーの状態（`stalled` など。#3243）と理由・止まりの原因（`stall`。質問の止まりは `ask`。
    #4304）を足す。止まっているラッパーの行の `stall` は None。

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
        row["stall"] = (state or {}).get("stall") if name in running else None  # noqa: NDF501 ファイル: 状態が無ければ止まりの原因も無い
        listed = {**row, **_current(entries[name], AGAIN_KEY), "registered": True} if name in entries else {**row, "registered": False}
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
