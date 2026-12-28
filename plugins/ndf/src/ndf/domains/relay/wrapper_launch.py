"""ラッパーの起動先を試す手順（#3604 #3864。`wrapper.py` から行数の上限のため分けた）。

`Wrapper` の基底クラス `LaunchSteps` が、起動の要求（`Choice`）の名前を順に用意して関所で起動し、飛ばした名前を 1 行で
知らせる。用意に落ちた名前と、関所の子が claude になれなかった名前は飛ばして次の候補へ進み、尽きたら起動の理由ごとの
`fallback` に従う。起動の直前に停止要求を読み直し、子の終わりを確かめてから書き戻す。状態（今のセグメント・短いセグメントの
続き・設定）と記録の手は `Wrapper` が持つ。
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import shutil
import signal
import termios
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, NamedTuple, Optional, Union

from ndf import identity
from ndf.adapters import cli_floor, login_files
from ndf.adapters.claude import CLAUDE
from ndf.contracts import limits
from ndf.domains.hooks import registration, tables
from ndf.domains.relay import (
    account_choice,
    account_decide,
    account_dir,
    account_fresh,
    accounts,
    auto_compact,
    default_auth,
    idle_compaction,
    key_helper,
    launch_inputs,
    launch_target,
    made_files,
    markers,
    observe,
    registry,
    session_env,
    session_owner,
    signals,
    stop_signal,
    switch_decide,
)
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay.launch_target import RUN_AGAIN, SETTLE_LINE, SKIP_LINE, UNAVAILABLE, Choice, Target, why_of

# `wrapper` の `Settings`・`Section`（import の輪を作らないよう型の名前だけで受ける）
Settings = Section = Any

STOP_REASON = "停止シグナルファイルがある"
# 子の claude を起動できないときの停止理由の文（#3842）。`_ended` が `ndf-relay:` を前に付けて端末へ出す
LAUNCH_FAILED = "子の claude を起動できない（{why}）"
CHILD_ALIVE = "子（pid {pid}）を強制終了しても {seconds:g} 秒のうちに終わらない。次の子を起動せずに止める"
AGAIN_RESTART = "、tmux の外で ndf relay restart {name} を打つ"
SPUN = "spun"  # `_launch_target` の返り: 試した起動先がどれも再起動ループの検出に当たった
# 打った時点の使用率を取れなかった名前と、どれも取れなかった起動の 1 行（#5215 の決定 4。名前と理由の符号だけを出す）
FRESH_PARTIAL_LINE = "ndf-relay: 使用率を取れなかった: {names}。取れたアカウントを先に選ぶ"
FRESH_NONE_LINE = "ndf-relay: どのアカウントの使用率も取れなかった。{target} で起動する"
# 既定のログインがシェルの環境から引き継ぐ認証・提供元・接続先の変数の名前（値は出さない。#5215 の決定 4・C3）
INHERIT_LINE = "ndf-relay: 既定のログインで起動する。シェルの環境の {names} を引き継ぐ"
# 登録済みの OAuth のアカウントで起動できずに既定のログインへ替えた起動の 1 行（送り先のアカウント・提供元を NDF は確かめていない。
# 起動時のプロンプトと、使用率の取得の間に端末へ打った入力を子へ送らない。#5215 の決定 4・C3）
DEFAULT_LINE = "ndf-relay: 既定のログインで起動する"
PROMPT_HELD = "。送り先を確かめていないので、起動時のプロンプトと使用率の取得の間に打った入力を送らなかった。起動した claude に打ち直す"
# 同じ会話を開く最初のセグメントで保留が立ち、登録済みのアカウントで起動できないときの停止理由（既定のログインへ落とさない。#5250 の決定 3）
RESUME_HELD = (
    "登録済みのアカウントで起動できない（{why}）。送り先を確かめていない既定のログインでは同じ会話を開かずに止めた。"
    "登録済みのアカウントを使えるようにしてから同じコマンドを打ち直す。既定のログインで開くと決めたら、"
    "打ったコマンドの前に NDF_RELAY=0 を足して打ち直し、ラッパーを挟まずに claude を起動する"
)
# 登録済みのアカウントがすべて上限で、従量の接続も既定のログインの認証も無いときの停止理由（認証の無い claude を始めない。#7468）
ALL_FULL = (
    "起動できる登録済みのアカウントがすべて利用上限に達している（{names}）。{reset}。認証の無い会話を始めずに止めた。"
    "ログインし直す必要は無い。リセットの後に同じコマンドをもう一度実行する"
)
RESET_AT = "いちばん早いリセットは {at}（{name}）"
RESET_UNKNOWN = "リセットの時刻は分からない（ndf relay account list で確かめる）"
# 利用者が `--resume` で渡した会話を最後に動かしたアカウントを使えないときの引継ぎ（#6360）。別のアカウントで `--resume` すると
# Claude Code が確認画面で止まるので、新しい会話を始めて前の会話の記録を読ませる
TAKEOVER = "takeover"  # 引継ぎの起動の理由（`Launch.reason`）
TAKEOVER_LINE = "ndf-relay: 会話 {session} を元のアカウント{name}で続けられない（{why}）。新しい会話へ引き継ぐ"
# 会話ログのオーナーと同じ登録がこの PC に無いときの理由（オーナーの ID は出さない。#7183）
OWNER_MISSING = "会話ログのオーナーのアカウントが、この PC に登録されていない"
TAKEOVER_PROMPT = (
    "前の会話 {session} を動かしていたアカウントを使えないので、新しい会話へ引き継いだ。前の会話の記録は {transcript} にある。"
    "記録は大きいことがあるので全体は読まず、末尾から必要な分だけを読んで、目的・利用者の指示・途中の作業をつかむ。{then}"
)
TAKEOVER_WAIT = "つかんだことを短く伝え、作業は始めずに利用者の入力を待つ"
TAKEOVER_SAID = "その続きとして、次の入力に応える:\n{prompt}"
# 送り先を確かめていない既定のログインの起動の前に、端末の先行入力を捨てられなかったときの停止理由（子へ渡さないため起動しない）
TYPEAHEAD_KEPT = "使用率の取得の間に端末へ打った入力を捨てられず、確かめていない送り先へ渡しうる"
# 使用率の取得の間に、停止（`ndf relay stop`・`restart` の tmux の終了の SIGHUP、SIGTERM）を中断として受ける信号（#5215）
FETCH_STOPS = (signal.SIGHUP, signal.SIGTERM)

# 打った時点の使用率を取る手（`account_fresh.fetch_fresh_all` の形: 登録簿・名前 → 世代・打った時刻・単調時計の締切）
FreshFetch = Callable[[Path, Mapping[str, str], float, float], Mapping[str, account_fresh.Fresh]]


@dataclass(frozen=True)
class Launch:
    """セグメントを始める要求。`resume` が真なら `--resume` で同じ会話を続け、偽なら `--session-id` で新しく始める。

    `choice` は試す起動先、`reason` は起動の理由。`kind` は前のセグメントを終えた手（`switch`・`account`・`restart`・
    `handover`。最初のセグメントは None）。`handover_to` はプロンプトを送ってよい起動先（ほかの起動先では送らない。#5250）。
    """

    number: int
    session_id: str
    choice: Choice
    prompt: str
    resume: bool
    kind: Optional[str] = None
    reason: str = "first"
    handover_to: Optional[str] = None


class Ended(NamedTuple):
    """ラッパーの終わり。`cause` は停止理由の種類（済んだときは空）、`code` は終了コード（None なら種類の終了コード）。"""

    cause: str
    reason: str
    code: Optional[int] = None


class Launched(NamedTuple):
    """起動した子と、その起動先。"""

    target: Target
    child: Any


class RewakePlan(NamedTuple):
    """起動ごとの起床の hook の登録の判定の前提（#4068 の詳細設計の「ラッパー」の 1）。

    `ready` は利用者の `--settings` が無く、起床の時点が届く起動か。`settings` は登録の JSON（`ready` のときだけ）、
    `versions` はキャッシュの起床も行うバージョンの一覧（ほかのバージョンの子には計画の見張りだけを付ける。#6506）、
    `floor_exe` は `_start` の下限の確かめが解いた実パス（同じ実行ファイルならバージョンを記録から読む）。
    """

    ready: bool = False
    versions: tuple[str, ...] = ()
    settings: Optional[str] = None
    floor_exe: Optional[str] = None


# 起床の hook の登録を渡した子にだけ渡す環境変数（一覧のバージョンは `1`、ほかは `signals.WATCH_ONLY`）
REWAKE_ENV = identity.env_name("relay-rewake")


def recorded_version(exe: Optional[str], env: Mapping[str, str], cwd: Path) -> Optional[str]:
    """`--version` の記録に在れば読んだバージョン。記録に無ければ None（打たない）。"""
    found = cli_floor.version_record_key(exe)
    return cli_floor.version_at("claude", exe, env, cwd) if found is not None and found[1] else None


def reset_text(at: float) -> str:
    """リセットの時刻（Unix 秒）を、利用者の時間帯の月日時分と時間帯の名前にする。"""
    return datetime.fromtimestamp(at).astimezone().strftime("%m-%d %H:%M %Z")


def _account_text(name: Optional[str]) -> str:
    """選んだ理由の文に入れる起動先の呼び名。"""
    return account_decide.DEFAULT_LOGIN if name is None else f"アカウント {name} "


@contextlib.contextmanager
def _stops_interrupt() -> Iterator[None]:
    """間だけ、停止の信号（`FETCH_STOPS`）を `KeyboardInterrupt` にする（主スレッドでだけ。抜けたら元の扱いへ戻す）。

    名前付きの中継の `stop`・`restart` は tmux のセッションを終えるので、ラッパーは SIGHUP を受ける。既定の扱いで終わると、
    使用率の取得が始めたトークンの更新を保存する前に終わり、再ログインが要る。中断にすれば `fetch_fresh_all` が保存を待ってから抜ける。
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def interrupt(signum: int, frame: Any) -> None:
        raise KeyboardInterrupt

    before = {sig: signal.signal(sig, interrupt) for sig in FETCH_STOPS}
    try:
        yield
    finally:
        for sig, handler in before.items():
            signal.signal(sig, handler)


class Gate(NamedTuple):
    """候補 1 つの起床の hook の登録の判定に使う値（実行ファイルとそのバージョン）。"""

    name: Optional[str]
    section: int
    env: Mapping[str, str]
    decl: Any
    exe: Optional[str]
    same: bool
    version: Optional[str]


class Halt(Exception):
    """候補を試す途中で、次の候補へ進まずに止まる（起動の直前の停止要求・起動先によらない起動の失敗）。"""

    def __init__(self, ended: Ended):
        super().__init__(ended.reason)
        self.ended = ended


class LaunchSteps:
    """`Wrapper` の起動先を試す手順。属性と記録の手（`_log`・`_say`・`_env_for`・`_inputs`・`_length`）は `Wrapper` が持つ。"""

    s: Settings
    dir: Path
    store: Path
    spawn: Callable[..., Any]
    clock: Callable[[], float]
    wall: Any
    section: Optional[Section]
    streak: switch_decide.Streak
    spin_held: bool
    last_skip: str
    _log: Callable[[Mapping[str, Any]], None]
    _say: Callable[[str], None]
    _env_for: Callable[[Optional[str], str, str], dict[str, str]]
    _inputs: Callable[[float, bool], launch_inputs.Inputs]
    _length: Callable[[Section, float], float]
    _start: Callable[..., Optional[Ended]]
    _spin_again: Callable[[Section, Optional[str]], str]
    rewake: RewakePlan = RewakePlan()
    rewake_used: dict[str, Any] = {}
    reader: launch_inputs.Reader
    raw_done: Optional[Callable[[], None]] = None  # 最初のセグメントの使用率の取得が返った後に 1 回だけ呼ぶ（端末の `ISIG` を外す。#5215）
    stdin_fd: Optional[int] = None  # 利用者の端末（無ければ None）。送り先を確かめずに起動するとき先行入力を捨てる

    def _rewake_plan(self, env: Mapping[str, str]) -> RewakePlan:
        """起動ごとに、起床の hook の登録を渡してよい前提をそろえる（`--version` は打たない）。"""
        user = account_choice.has_settings((*self.s.args, *self.s.first_args))
        why = registration.rewake_unreachable()
        if why is not None:
            self._log({"kind": "rewake_off", "reason": why})
        if user or why is not None:
            return RewakePlan()
        versions = limits.texts("cache.rewake", *limits.TEXT_KEYS)
        root = getattr(self, "launched_root", None) or tables.PLUGIN_ROOT
        try:
            settings = json.dumps(registration.rewake_settings(root))
        except (OSError, ValueError, KeyError) as e:  # 起動先の根の登録を作れなければ登録せずに起動する
            self._log({"kind": "rewake_off", "reason": f"起動先の根（{root}）から登録を作れない: {type(e).__name__}"})
            return RewakePlan()
        return RewakePlan(True, versions, settings, cli_floor.resolve(CLAUDE, env, self.s.cwd))

    def _idle_off(self, argv: list[str]) -> list[str]:
        """子の `--settings` に `idleCompaction: false` を足す（#6289）。利用者の値に従って足さないときは、その出所を記録に残す。"""
        why = idle_compaction.kept((*self.s.args, *self.s.first_args), self.s.environ, self.s.cwd)
        if why is not None:
            self._log({"kind": "idle_compaction", "reason": why})
            return argv
        return account_choice.with_settings(argv, idle_compaction.SETTINGS)

    def _auto_compact(self, argv: list[str], env: Mapping[str, str], decl: Any) -> list[str]:
        """子に自動圧縮の窓を渡す（#7023）。渡さないときは理由を記録に残す。従量の接続が別の claude を指しうるので、候補ごとに決める。"""
        why = auto_compact.unsent_reason((*self.s.args, *self.s.first_args), account_choice.version_env(env, decl), self.s.cwd)
        if why is not None:
            self._log({"kind": "auto_compact", "reason": why})
            return argv
        return auto_compact.with_window(argv)

    def _gate_before(self, name: Optional[str], req: Launch, env: Mapping[str, str], decl: Any) -> Gate:
        """候補の実行ファイルを解き、下限の確かめと同じ実行ファイルなら記録からバージョンを読む。前提が無ければ何も解かない。"""
        if not self.rewake.ready:
            return Gate(name, req.number, env, decl, None, False, None)
        venv = account_choice.version_env(env, decl)
        exe = cli_floor.resolve(CLAUDE, venv, self.s.cwd)
        same = exe is not None and exe == self.rewake.floor_exe
        return Gate(name, req.number, env, decl, exe, same, recorded_version(exe, venv, self.s.cwd) if same else None)

    def _gated(self, name: str, req: Launch, env: Mapping[str, str]) -> Union[tuple[Gate, Any], str]:
        """候補の判定の値と、キーの子なら払い出しの記録の helper。用意できなければ理由の符号。

        従量の接続の設定は候補ごとに 1 回だけ読み、キーの子の判定・バージョンの判定・起動先の用意（`Gate.decl`）に同じ値を渡す
        （途中で `ndf relay accounts` が設定を替えても、判定と起動で別の実行ファイルを使わない）。記録の無いキーの子は起動しない
        （払い出しを数えられない）。
        """
        decl = account_choice.metered_of(self.store, env) if name == reg.METERED else None
        if isinstance(decl, str):
            return decl
        helper = None
        if account_choice.key_child(env, name, self.store, decl):
            try:
                helper = key_helper.create(self.dir)
            except OSError:  # noqa: NDF401 ファイル: 払い出しの記録を作れないキーの子は起動しない
                return "key_record"
        return self._gate_before(name, req, env, decl), helper

    def _registered(self, g: Gate) -> bool:
        """下限の確かめと同じ実行ファイルで、その記録のバージョンが分かるか（一覧に無いバージョンにも計画の見張りを付ける。#6506）。"""
        return g.same and self.rewake.settings is not None and g.version is not None

    def _gate_after(self, g: Gate, key: bool) -> Optional[str]:
        """用意の後にバージョンを読む候補（別の実行ファイルを指す従量の接続）のバージョン。キーでない子は `version_probe` の行を書く。"""
        venv = account_choice.version_env(g.env, g.decl)
        found = cli_floor.version_record_key(g.exe)
        cached = found is not None and found[1]
        if not key and found is not None:
            row = {"kind": "version_probe", "pid": os.getpid(), "section": g.section, "account": g.name, "claude_path": g.exe}
            ran = bool(self.rewake.versions) and not cached
            self._log({**row, "mtime_ns": found[0][1], "size": found[0][2], "cached": cached, "ran": ran})
        if self.rewake.versions and not key:
            return cli_floor.version_at("claude", g.exe, venv, self.s.cwd)
        return recorded_version(g.exe, venv, self.s.cwd) if cached else None

    def _gate_built(self, g: Gate, built: list[str], key: bool) -> tuple[list[str], bool, Optional[str]]:
        """用意した起動の引数に、用意の後にバージョンを読む候補だけ登録を足す。（起動の引数, 登録したか, バージョン）。"""
        if not self.rewake.ready or g.exe is None or g.same or g.decl is None:
            return built, self._registered(g), g.version
        version = self._gate_after(g, key)
        if self.rewake.settings is None or version is None:
            return built, False, version
        return account_choice.with_settings(built, self.rewake.settings), True, version

    def _rewake_child(self, launch: str, env: Mapping[str, str], on: bool, version: Optional[str]) -> dict[str, str]:
        """子の環境の `NDF_RELAY_REWAKE` を登録の有無にそろえ、バージョンを起動の行のために残す。

        登録を渡した（`on`）子のうち、一覧のバージョンだけがキャッシュの起床も行う（`1`）。ほかは計画の見張りだけ（#6506）。

        今の起動の記録は `_start` が候補を試す前に登録なし（`rewake` 偽・バージョンなし）で書いてある。書き直すのは、登録を渡す候補と、
        同じ起動の前の候補に登録を渡した記録を戻す候補だけである（起床を無効にした既定の設定では書き直さない）。記録のバージョンを読むのは
        登録を渡した子の起床の記録だけなので、登録の無い起動のバージョンは起動の行（`rewake_used`）にだけ残す。
        """
        full = on and version in self.rewake.versions
        if full or self.rewake_used.get("rewake") is True:
            signals.set_launch(self.dir, launch, rewake=full, claude_version=version)
        self.rewake_used = {"rewake": full, "watch": on, "claude_version": version, "rewake_ready": self.rewake.ready}
        child = {k: v for k, v in env.items() if k != REWAKE_ENV}
        return {**child, REWAKE_ENV: "1" if full else signals.WATCH_ONLY} if on else child

    def _refuse_old_claude(self, env: Mapping[str, str]) -> Optional[Ended]:
        """`env` で起動する Claude Code が下限より古ければ停止理由（`cli_floor.require`。確かめたバージョンは記録に残る）。"""
        try:
            cli_floor.require("claude", CLAUDE, env, self.s.cwd)
        except cli_floor.TooOld as exc:
            return Ended("precondition", LAUNCH_FAILED.format(why=exc))
        return None

    def _metered(self) -> Optional[tuple[dict[str, str], bool]]:
        """従量の接続の設定（変数の組と、保存した設定か）。無い・読めない・検証に外れれば None（詳細設計書の「従量の接続の設定の検証」）。"""
        decl = account_choice.metered_decl(self.store, self.s.environ)
        return decl if isinstance(decl, tuple) else None

    def _fallbacks(self, now: float) -> list[str]:
        """起動できる従量の接続の名前（`metered` の順。`tried` を除く）。判定は `LaunchCache` に残し、スタンプが同じなら打ち直さない。"""
        return self._inputs(now, True).fallbacks()

    def _launch_target(self, req: Launch, argv: list[str], launch: str) -> Union[Launched, str, None]:
        """`req.choice.names` を順に試して子を起動する（子が止まっている前提）。`argv` は最初のプロンプトを除いた起動引数で、
        プロンプト（`req.prompt`）は起動先ごとに足す（キーの子は起動引数に載せず、最初の払い出しの後に子の端末へ送る）。

        候補に無い・上限・再起動ループに当たる名前は用意せず 1 行で飛ばす。用意に落ちた名前と、関所の子が claude になれなかった
        名前も 1 行で飛ばして次へ進む。`fixed` の要求は除外を当てずに用意を試す（落ちれば既定のログインへ落とさない）。
        起動の直前に停止要求を見たとき・起動先によらない起動の失敗は `Halt` で抜ける。
        """
        inputs = self._inputs(self.wall.now(), True)
        skipped: list[str] = []
        spun = False
        for name in dict.fromkeys(req.choice.names):
            code = None if req.choice.fixed else inputs.excluded(name, rows=req.choice.rows)
            spin = code is None and self._spins(req.kind, name)
            spun = spun or spin
            got = None if code is not None or spin else self._try(name, req, argv, launch)
            if got is not None:
                return Launched(dataclasses.replace(got.target, skipped=tuple(skipped)), got.child)
            if code is not None:
                self._log({"kind": "account_dir", "account": name, "reason": code})
                self.last_skip = why_of(code, name)
            self._say(SKIP_LINE.format(name=name, why=switch_decide.SPIN_REASON if spin else self.last_skip))
            skipped.append(name)
        if req.choice.fixed and req.choice.names:
            return SPUN if spun else None
        return self._fallback(req, argv, launch, tuple(skipped), spun)

    def _fallback(self, req: Launch, argv: list[str], launch: str, skipped: tuple[str, ...], spun: bool) -> Union[Launched, str, None]:
        """名前が尽きた後の起動先。`fallback` を試し、落ちれば `limit`・`guard`・`auth` は None（既定のログインへ落とさない）、ほかは既定のログイン。

        飛ばした名前のうち 1 つ以上が再起動ループの検出で飛び、ほかに起動できる起動先が無ければ `SPUN`。
        `Choice.last` の要求は何も起動しない（認証に失敗した今のアカウント・既定のログインへ落とさない）。"""
        if req.choice.last:
            return SPUN if spun else None
        fb = req.choice.fallback
        if fb is not None:
            if self._spins(req.kind, fb):
                return SPUN
            got = self._try(fb, req, argv, launch)
            if got is not None:
                return Launched(dataclasses.replace(got.target, skipped=skipped), got.child)
            if req.reason in ("limit", "guard", "auth"):  # 同じ会話を別の認証で続けない
                return SPUN if spun else None
        if req.choice.full is not None:
            raise Halt(Ended("account_unavailable", req.choice.full))
        # 送り先を確かめていない既定のログインで既存の会話を開かない（#5250 の決定 3）。引き継いだ会話の中身も渡さない
        if req.choice.hold and (req.resume or req.reason == TAKEOVER):
            raise Halt(Ended("account_unavailable", RESUME_HELD.format(why=self.last_skip)))
        if self._spins(req.kind, None):
            return SPUN
        return self._launch_default(req, argv, launch, skipped)

    def _launch_default(self, req: Launch, argv: list[str], launch: str, skipped: tuple[str, ...]) -> Launched:
        """既定のログインで子を起動する。端末へ打った入力を捨てられなければ起動せずに `Halt` で抜ける。"""
        env = self._env_for(None, launch, req.session_id)
        gate = self._gate_before(None, req, env, None)
        on = self._registered(gate)
        argv = self._auto_compact(argv, env, None)
        argv = account_choice.with_settings(argv, self.rewake.settings) if on else argv
        hold = req.choice.hold
        # 取得の間に端末へ打った入力も、確かめていない送り先へ送らない。子の起動と案内の前に捨て、捨てられなければ起動しない
        if hold and not self._discard_typed():
            raise Halt(Ended("precondition", LAUNCH_FAILED.format(why=TYPEAHEAD_KEPT)))
        self._tell_inherited(hold)
        dropped = self._drops(req, None, hold)
        self._unmark(req, dropped)  # 利用者が打ち直す入力は利用者の入力
        full = [*argv, req.prompt] if req.prompt and not dropped else argv
        child = self._rewake_child(launch, env, on, gate.version)
        target = Target(None, None, "", req.reason, skipped, None, child, full, None, dropped=dropped)
        return Launched(target, self._spawn_target(target))

    def _tell_inherited(self, hold: bool) -> None:
        """既定のログインが親の環境から引き継ぐ変数の名前を 1 行で出す（起動時のプロンプトの有無によらない。#5215 の決定 4）。

        `hold`（登録済みの OAuth のアカウントで起動できずに替えた起動）なら、引き継ぐ変数の有無によらず、送り先を確かめて
        いないので起動時のプロンプトと先行入力を送らないことを同じ 1 行で出す（既定の設定ディレクトリが別のアカウントでも送らない）。
        """
        names = session_env.inherited_auth(self.s.environ)
        if not names and not hold:
            return
        head = INHERIT_LINE.format(names="・".join(names)) if names else DEFAULT_LINE
        self._say(head + (PROMPT_HELD if hold else ""))

    def _discard_typed(self) -> bool:
        """利用者の端末の入力キューにたまった先行入力を捨てる。捨てたか、端末が無ければ真、端末が捨てさせなければ偽。"""
        if self.stdin_fd is None:
            return True
        try:
            termios.tcflush(self.stdin_fd, termios.TCIFLUSH)
        except (termios.error, OSError):
            self._log({"kind": "typeahead", "reason": "kept"})
            return False
        return True

    @staticmethod
    def _drops(req: Launch, name: Optional[str], hold: bool = False) -> bool:
        """起動先 `name` へ起動時のプロンプトを送らないか。保留（`hold`）か、送ってよい起動先（`handover_to`）と違えば送らない（#5250）。"""
        return bool(req.prompt) and (hold or (req.handover_to is not None and name != req.handover_to))

    def _unmark(self, req: Launch, dropped: bool, back: bool = False) -> None:
        """送らないプロンプトの中継のマーカーを子の起動の前に外す。`back` なら起動できなかった子の分を戻す。"""
        if dropped:
            (markers.mark if back else markers.take)(self.s.state_dir, req.session_id)

    def _skip(self, name: str, code: str) -> None:
        self._log({"kind": "account_dir", "account": name, "reason": code})
        self.last_skip = why_of(code, name)

    def _try(self, name: str, req: Launch, argv: list[str], launch: str) -> Optional[Launched]:
        """1 つの名前を `account_choice.target_env` で用意して起動する。用意できない・関所の子が claude になれなければ、
        理由の文を `last_skip` に置いて None（届けは解除済み）。キーの子は払い出しの記録を作り、記録先と ID を helper に渡す。"""
        env = self._env_for(name, launch, req.session_id)
        found = self._gated(name, req, env)
        if isinstance(found, str):
            self._skip(name, found)
            return None
        gate, helper = found
        argv = self._auto_compact(argv, env, gate.decl)
        use = account_choice.with_settings(argv, self.rewake.settings) if self._registered(gate) else argv
        if helper is not None:
            got = account_choice.key_target(
                env, self.store, self.s.state_dir, account_choice.LaunchArgs(self.s.cwd, use, gate.decl), (helper.path, helper.helper_id)
            )
        else:
            got = account_choice.target_env(env, name, self.store, self.s.state_dir, account_choice.LaunchArgs(self.s.cwd, use, gate.decl))
        if isinstance(got, str):
            self._skip(name, got)
            return None
        built, on, version = self._gate_built(gate, got.argv, helper is not None)
        child = self._rewake_child(launch, got.env, on, version)
        dropped = self._drops(req, name)
        self._unmark(req, dropped)  # 起動できなければ戻す
        reason, held = req.reason, req.prompt if helper is not None and req.prompt and not dropped else None
        final = built if held is not None or not req.prompt or dropped else [*built, req.prompt]
        p = got.prepared
        if p is None:
            floor = account_choice.claude_version(got.env, self.s.cwd) if helper is not None else None  # `cli_floor` の記録から読む
            files = (got.settings_file, got.pin_file)
            target = Target(name, None, "", reason, (), None, child, final, got.resolved, helper, *files, held, floor, got.owned, dropped)
        else:
            links = p.links
            row = {"kind": "account_dir", "account": name, "reason": p.sync, "local_only": links.local_only, "skipped": links.skipped}
            self._log({**row, "added": links.added})
            target = Target(name, p.config_dir, p.generation, reason, (), p.lease, child, final, got.resolved, dropped=dropped)
        try:
            return Launched(target, self._spawn_target(target))
        except launch_target.GateFailed as exc:
            target.drop_files()  # 起動しなかった子の一時ファイルと固定のファイルを残さない（起動した子は `_settle` が消す）
            self._unmark(req, dropped, back=True)
            self._skip(name, exc.code)
            return None
        except BaseException:
            target.drop_files()
            raise

    def _spawn_target(self, target: Target) -> Any:
        """起動の直前に停止要求を読み直し、子を起動する。関所の失敗は `GateFailed`（呼び手が次の候補へ進む）。

        停止要求があれば用意した届けを解除して `Halt`。関所の子の終わりを確かめられない・起動先によらない起動の失敗も `Halt`。
        """
        if stop_signal.has_stop(self.dir):
            if target.account is not None and target.lease is not None:
                account_dir.release(self.store, target.account, target.lease)
            stop_signal.drop_stop(self.dir)
            raise Halt(Ended("", STOP_REASON))
        if not made_files.in_place(target.settings_file, target.pin_file, target.owned):
            raise launch_target.GateFailed("key_record")  # 用意の後に保存先が差し替わった: 確かめていない設定で起動しない
        try:
            return launch_target.spawn(self.spawn, target, self.s.cwd, self.store)
        except launch_target.GateFailed:
            raise
        except launch_target.NotFound as exc:  # 起動先の環境の PATH に claude が無い: 名前のある起動先なら次の候補へ進む
            if target.account is None:
                raise Halt(Ended("precondition", LAUNCH_FAILED.format(why=exc))) from exc
            raise launch_target.GateFailed("exe_missing") from exc
        except launch_target.ChildLeft as exc:
            raise Halt(Ended("refused", CHILD_ALIVE.format(pid=exc.pid, seconds=limits.seconds("relay.child-exit")))) from exc
        except OSError as exc:
            raise Halt(Ended("precondition", LAUNCH_FAILED.format(why=exc))) from exc

    def _withdraw(self, req: Launch, got: Union[str, Ended, None], prev: Optional[Section]) -> Ended:
        """子を起動しなかったので、起動の記録と置いたマーカーを外し、停止理由を返す。"""
        # 起動しなかった子の hook は動かないので、外すのにロックは要らない
        signals.set_launch(self.dir, None)
        if req.prompt:
            markers.take(self.s.state_dir, req.session_id)
        ended = self._not_launched(got, prev)
        if got == SPUN and prev is not None:
            # 起動先を試した後で再起動ループに当たった終わりにも、止まった手に応じた打ち直しの文を添える（PR 5266 の r1-8）
            ended = ended._replace(reason=ended.reason + self._spin_again(prev, req.kind))
        return ended

    def _not_launched(self, got: Union[str, Ended, None], prev: Optional[Section]) -> Ended:
        """子を起動しなかった終わり。None は起動先が尽きた、`SPUN` は再起動ループの検出、`Ended` はそのまま。"""
        if isinstance(got, Ended):
            return got
        if got is None:
            again = AGAIN_RESTART.format(name=self.s.name) if self.s.environ.get("NDF_RELAY_SPAWNED") else RUN_AGAIN
            name = prev.account if prev is not None and prev.account is not None else "（既定のログイン）"
            return Ended("account_unavailable", UNAVAILABLE.format(name=name, why=self.last_skip, again=again))
        return Ended("spin", f"試した起動先がどれも再起動ループの検出に当たる。{switch_decide.SPIN_REASON}")

    def _spins(self, kind: Optional[str], name: Optional[str]) -> bool:
        """起動先 `name` で次のセグメントを起動すると再起動ループの検出に当たるか（最初のセグメントは当たらない）。"""
        prev = self.section
        if prev is None or kind is None:
            return False
        if self.spin_held:
            return True
        here, there = switch_decide.target_key(prev.account), switch_decide.target_key(name)
        length = self._length(prev, self.clock() if prev.ended_at is None else prev.ended_at)
        nxt = switch_decide.advance(self.streak, length, kind, here, there, self.s.spin)
        return switch_decide.hit(nxt, self.s.spin)

    def _initial(self, now: float) -> Choice:
        """最初のセグメントの要求（`account_decide.choose` の `start`。#4527 #5215）。

        候補の使用率を打った時点（`now`）で取り直し（`Settings.fresh`。明示によらず取る）、取れた行で選ぶ。取れなかった名前は
        取れた名前の後に回し、どれも取れなければ明示（環境変数 `NDF_CLAUDE_ACCOUNT` → 指定）だけを試す。環境変数の名前が使えるときは、
        壊れた指定で止めずに環境変数の名前だけを明示にする。環境変数で明示した従量の接続（`metered`）は並びに入れず、名前が
        尽きたときの替え先（`Choice.fallback`）にする。取得が返った後に `raw_done` を 1 回だけ呼ぶ。
        利用者が `--resume` で渡した会話は、最後に動かしたアカウントを並びと明示より優先する（`_resumed`。#6360）。
        """
        inputs = self._inputs(now, True)
        env, metered, explicit = self._start_explicit(inputs)
        candidates = inputs.candidates()
        # 使用率を取る最初のセグメントで、登録済みの OAuth の起動の候補があるか、利用者が登録済みの OAuth のアカウントを明示したなら、
        # 既定のログインへ替わったときに起動時のプロンプトと先行入力を送らない（送り先を確かめていない。#5215 の決定 4・C3）。
        # 取得を始める前の候補と登録で決め、取得の結果（どれも取れない・どれも上限・取得の間に登録が消えて対象が空）と、
        # 明示した名前が候補から外れた理由（再登録が要る・外した間）によらない
        hold = self.s.fresh is not None and (bool(candidates) or any(n in inputs.registered for n in explicit))
        # 取得の対象は起動の候補と分ける（外した間・起動の前の確かめに外れた名前も取る。受け入れ条件 7）
        got = self._fresh_usage(now, inputs.fetch)
        done, self.raw_done = self.raw_done, None
        if done is not None:
            done()
        rows, unknown = account_fresh.fresh_rows(got) if got is not None else (None, frozenset())
        recorded = inputs.usage.rows if inputs.usage is not None else []
        pool = account_decide.Pool(candidates, explicit=explicit, unknown=unknown, busy=account_choice.busy(self.store, candidates))
        pick = account_decide.choose("start", None, recorded if rows is None else rows, pool, self.s.need)
        fallback = env if metered else None
        full = self._all_full(inputs, candidates, now) if pick.kind == account_decide.WAIT_RESET else None
        choice = Choice(pick.order, fallback, rows=None if rows is None else tuple(rows), hold=hold, full=full)
        if self.s.first_resume and self.s.first_session is not None:
            pick, choice = self._resumed(self.s.first_session, inputs, pick, choice)
        self._tell_start(pick, choice.fallback, candidates, got, unknown)
        return choice

    def _all_full(self, inputs: launch_inputs.Inputs, names: list[str], now: float) -> Optional[str]:
        """登録済みのアカウント `names` がすべて上限の最初の起動の停止理由。従量の接続か既定のログインの認証があれば None（#7468）。"""
        env = session_env.child_env(self.s.environ, self.s.state_dir, None, decided=True)
        if inputs.fallbacks() or default_auth.default_auth_present(env, self.s.cwd, ["claude", *self.s.args, *self.s.first_args], now):
            return None
        ends = [(at, n) for n in names if (at := accounts.resets_at(self.store, n, inputs.fetch[n], now)) is not None]
        reset = RESET_AT.format(at=reset_text(min(ends)[0]), name=min(ends)[1]) if ends else RESET_UNKNOWN
        return ALL_FULL.format(names="、".join(names), reset=reset)

    def _resumed(
        self, session: str, inputs: launch_inputs.Inputs, pick: account_decide.Pick, others: Choice
    ) -> tuple[account_decide.Pick, Choice]:
        """`--resume` で渡された会話 `session` の起動の要求（#6360）。`pick`・`others` は空きの順の選択と要求。

        別のアカウントで開くと Claude Code が確認画面で止まるので、`_opener` が決めたアカウントだけで開く。使えなければ `others` を
        引継ぎの要求（`Choice.takeover`）にする。上限で、ほかに起動先が無ければ、同じアカウントで開いて上限の待ちに任せる。
        記録からも会話ログからも分からなければ `others` のまま。"""
        found = self._opener(session, inputs, pick.account, others)
        if found is None:
            reason = f"{pick.reason}。会話 {session} を最後に動かしたアカウントは記録から分からない（会話ログのオーナーからも決まらない）"
            return pick._replace(reason=reason), others
        name, head = found
        if head is None:
            self.last_skip = OWNER_MISSING
            reason = f"会話 {session} を再開しない（{OWNER_MISSING}）。新しい会話へ引き継ぐ。{pick.reason}"
            return pick._replace(reason=reason), Choice((), last=True, rows=others.rows, takeover=others)
        if name is None:
            return account_decide.Pick("keep", None, f"{head}で再開する"), Choice((), full=others.full)
        code = inputs.excluded(name, rows=others.rows)
        alone = code == "limited" and not others.names and others.fallback is None
        if code is not None and not alone:
            reason = f"{head}で再開しない（{why_of(code, name)}）。新しい会話へ引き継ぐ。{pick.reason}"
            return pick._replace(reason=reason), Choice((name,), last=True, rows=others.rows, takeover=others)
        note = f"（{why_of(code, name)}が、ほかに起動できるアカウントが無い）" if code is not None else ""
        pinned = Choice((name,), fixed=alone, last=True, rows=others.rows, takeover=others)
        return account_decide.Pick("switch", name, f"{head}で再開する{note}", (name,)), pinned

    def _opener(
        self, session: str, inputs: launch_inputs.Inputs, usual: Optional[str], others: Choice
    ) -> Optional[tuple[Optional[str], Optional[str]]]:
        """会話 `session` を開くアカウント（None は既定のログイン）と、選んだ理由の文の頭。決まらなければ None。オーナーと同じ登録が
        無いと分かれば、理由の文の頭を None にする（開かずに引き継ぐ）。

        確認画面を出すかは会話ログのオーナーだけで決まるので（`session_owner`）、ラッパーの記録と食い違えばオーナーを採る（#7183）。
        オーナーか、記録のアカウントの本人が読めなければ記録に従う。記録が無く、空きの順の起動先 `usual` の
        本人も読めなければ、オーナーと違うと言い切れないので決めない。"""
        last = registry.last_run(self.s.state_dir, session)
        owner = session_owner.last_owner(self._transcript_of(session), self.s.transcript_bytes)
        people = self._people(inputs) if owner is not None else {}
        same = session_owner.openers(owner, people) if owner is not None else []
        if last is not None and (last.account in same or people.get(last.account) is None):
            return last.account, f"会話 {session} を最後に動かした{_account_text(last.account)}"
        if same:
            name = next((n for n in same if n is not None and inputs.excluded(n, rows=others.rows) is None), same[0])
            differs = f"（記録の{_account_text(last.account)}と食い違う）" if last is not None else ""
            return name, f"会話 {session} の会話ログのオーナー{differs}の{_account_text(name)}"
        return None if last is None and people.get(usual) is None else (None, None)

    def _people(self, inputs: launch_inputs.Inputs) -> dict[Optional[str], Optional[session_owner.Person]]:
        """登録済みアカウントと既定のログイン（None。最後に置く）の本人。既定のログインが環境の認証を引き継ぐなら、本人は分からない。"""
        env = session_env.child_env(self.s.environ, self.s.state_dir, None, decided=True)
        config = env.get("CLAUDE_CONFIG_DIR")
        default = None if session_env.inherited_auth(env) else session_owner.logged_in(Path(config) if config else login_files.home_of(env))
        return {**{n: session_owner.logged_in(reg.account_dir(self.store, n)) for n in inputs.registered}, None: default}

    def _take_over(self, session: str, name: Optional[str], choice: Choice, prompt: str) -> Optional[Ended]:
        """会話 `session` を元のアカウント `name`（登録が無ければ None）で開けないとき、新しい会話へ引き継いで起動する（#6360）。"""
        new = str(uuid.uuid4())
        self._say(TAKEOVER_LINE.format(session=session, name=f" {name} " if name else "", why=self.last_skip))
        self._log({"kind": TAKEOVER, "from": session, "to": new, "account": name, "reason": self.last_skip})
        return self._start(Launch(1, new, choice, self._takeover_prompt(session, prompt), resume=False, reason=TAKEOVER))

    def _handover_prompt(self, limit: bool = False) -> str:
        """引継ぎを頼む 1 行。子へ渡す環境の PATH に `nd-doc` があれば、共有文書の URL と直し残しも頼む（#6332）。

        `limit` が真なら上限とみなす値に達したアカウントで書かせる文（#6653）。"""
        path = self.s.environ.get("PATH")
        docs = bool(path) and shutil.which(switch_decide.SHARED_DOC_COMMAND, path=path) is not None
        return switch_decide.handover_prompt(docs, limit)

    def _transcript_of(self, session: str) -> Path:
        """会話 `session` の会話の記録のパス。"""
        return self.s.cwd / observe.transcript_path(self.s.environ, self.s.cwd, session)

    def _takeover_prompt(self, session: str, prompt: str) -> str:
        """引継ぎの新しい会話へ送る最初の入力。前の会話の記録の場所と、利用者の起動時のプロンプト（無ければ入力を待つ指示）を渡す。"""
        transcript = self._transcript_of(session)
        then = TAKEOVER_SAID.format(prompt=prompt) if prompt else TAKEOVER_WAIT
        return TAKEOVER_PROMPT.format(session=session, transcript=transcript, then=then)

    def _start_explicit(self, inputs: launch_inputs.Inputs) -> tuple[Optional[str], bool, tuple[str, ...]]:
        """最初のセグメントの明示: 環境変数の名前（形の合わないものは None）・それが従量の接続か・明示の名前（環境変数 → 指定）。

        指定が壊れていれば `AccountError` で止める。ただし環境変数の名前が使えるときは止めず、環境変数の名前だけを明示にする。
        従量の接続は明示に入れない（呼び手が替え先にする）。"""
        env = self.s.environ.get("NDF_CLAUDE_ACCOUNT")
        env = env if env and accounts.NAME_RE.match(env) else None
        try:
            pin = accounts.pinned(self.s.state_dir)
        except accounts.AccountError:
            if env is None or inputs.excluded(env) is not None:
                raise
            pin = None
        metered = env is not None and account_decide.metered(env)
        return env, metered, tuple(n for n in (None if metered else env, pin) if n is not None)

    def _tell_start(
        self,
        pick: account_decide.Pick,
        fallback: Optional[str],
        candidates: list[str],
        got: Optional[Mapping[str, account_fresh.Fresh]],
        unknown: frozenset[str],
    ) -> None:
        """最初のセグメントの選択を記録し、使用率を取れなかった起動の候補があれば 1 行で知らせる（どれも取れなければ起動先を添える）。"""
        asked = [n for n in candidates if got and n in got]  # 使用率を取りにいった起動の候補
        missed = sorted(n for n in asked if n in unknown)
        unverified = bool(asked) and len(missed) == len(asked)
        row = {"kind": "account_choice", "scene": "start", "account": pick.account, "reason": pick.reason, "order": list(pick.order)}
        self._log({**row, "unknown": missed, "fallback": fallback})
        if unverified:
            self._say(FRESH_NONE_LINE.format(target=next(iter(pick.order), fallback or account_decide.DEFAULT_LOGIN)))
        elif missed and got is not None:
            self._say(FRESH_PARTIAL_LINE.format(names="、".join(f"{n}（{got[n].error}）" for n in missed)))

    def _fresh_usage(self, now: float, targets: Mapping[str, str]) -> Optional[Mapping[str, account_fresh.Fresh]]:
        """`targets`（名前 → 世代。候補を読んだ回の登録から作る）の打った時点の使用率（取る手が無ければ None、名前が無ければ
        取らずに空）。締切は単調時計から決める。"""
        if self.s.fresh is None:
            return None
        if not targets:
            return {}
        with _stops_interrupt():
            return self.s.fresh(self.store, dict(targets), now, account_fresh.fresh_deadline(self.clock()))

    def _settle(self, sec: Section) -> None:
        """終わった子のアカウントが登録済みなら 1 回だけ書き戻す（`account_dir.settle`）。書き戻せなければ 1 行を出して続ける。

        子の終わりを確かめられなければ書き戻さず、使用の届けも残す（子が同じ設定ディレクトリを使い続けうるので、
        再登録・削除を通さない。届けは子が終われば残骸として消される）。
        """
        t = sec.target
        if t is not None and (t.settings_file or t.pin_file) and not sec.child.isalive():
            t.drop_files()  # 子が終わるまでは残す（Claude Code は動いている間も --settings のファイルを読み直す）
        if sec.settled or t is None or t.account is None or t.lease is None:
            return
        if sec.child.isalive():
            self._log({"kind": "account_dir", "account": t.account, "reason": "child_alive"})
            return
        sec.settled = True
        why = account_dir.settle(self.store, t.account, self.s.environ, t.generation, t.lease)
        self._log({"kind": "account_dir", "account": t.account, "reason": why})
        if why is not None:
            self._say(SETTLE_LINE.format(name=t.account, why=why_of(why, t.account)))
