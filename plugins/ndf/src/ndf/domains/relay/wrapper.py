"""中継のラッパー: 擬似端末（ptyprocess）の下で claude を動かし、会話の切れ目で次のセグメントのセッションへ切り替える。

見回り 1 回ごとにセグメントの状態（シグナルファイル・子の生き死に・静かな秒・画面の上限と認証の失敗・文脈の量）を
集めて `switch_decide.decide` へ値で渡し、返った手を打つ。判断はすべて純粋な関数にあり、ここは端末と時計と
ファイルを読んで手を打つだけである（#2962）。

- セグメントは `claude --session-id <新しい ID> <ブロック>` で始め、上限で替えるとき・再起動するとき・引継ぎを頼むときは
  `claude --resume <ID> <1 行>` で同じ会話を続ける。子の端末へ書くのは利用者の入力を渡すときだけである（#3814）
- 子へ入力を送る前（起動の引数で渡す 1 行を含む）に中継のマーカーを立てる（`markers`。hook の数え手が数え直さない）
- 切り替えない理由は、前の見回りと変わったときだけ `log.jsonl` へ 1 行書く（同じ理由を見回りごとに書かない）
- 状態（`running`・`waiting`・`stalled`・`stopped`）と理由を `wrapper.json` に書き、一覧と耐久ワークフローが読む
  （認証の失敗で `/goal` が外れたレーンを running のまま扱わない。#3243）
- 起動の回数は数えない。起動から間もないセグメントが続いたら（再起動ループ）次のセグメントを起動せず、子が動いていれば
  中継を続ける（`relay.spin`。#3864 の決定 13）
- 質問のファイルは質問が閉じるまで残し（消すのは hook）、1 つの質問は 1 回だけ転送する。ラッパーが消すのは、子が終わった
  ときと、質問が今の子のものでないときだけである（#3814）
"""

from __future__ import annotations

import errno
import functools
import os
import select
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO, Callable, ClassVar, Mapping, Optional

from ptyprocess import PtyProcess

from ndf.adapters import cli_floor
from ndf.adapters.claude import CLAUDE
from ndf.domains.relay import (
    account_decide,
    account_registry,
    accounts,
    handoff_ask,
    launch_inputs,
    launch_target,
    markers,
    observe,
    plugin_update,
    queue_window,
    registry,
    session_env,
    signals,
    signals_attempts,
    stop_signal,
    switch_decide,
    wrapper_fetch,
    wrapper_winsize,
)
from ndf.domains.relay.launch_target import Choice, Target
from ndf.domains.relay.wrapper_again import AT_HANDOVER, AT_SAME, AT_START, AT_SWITCH, AgainSteps
from ndf.domains.relay.wrapper_answer import AnswerSteps
from ndf.domains.relay.wrapper_auth import AuthSteps
from ndf.domains.relay.wrapper_busy import _BUSY_ALLOW, BusySteps
from ndf.domains.relay.wrapper_fetch import FetchSteps
from ndf.domains.relay.wrapper_guard import GuardSteps
from ndf.domains.relay.wrapper_handoff import HandoffSteps
from ndf.domains.relay.wrapper_launch import (
    LAUNCH_FAILED,
    SPUN,
    STOP_REASON,
    TAKEOVER,
    Ended,
    FreshFetch,
    Halt,
    Launch,
    Launched,
    LaunchSteps,
)
from ndf.domains.relay.wrapper_stop import StopSteps
from ndf.domains.relay.wrapper_update import NO_UPDATE_REASON, UpdateSteps  # noqa: F401 NO_UPDATE_REASON は今の名前で引ける

# 画面の末尾として残すバイト数（上限と認証の失敗の行を探す範囲）
SCREEN_KEEP = 65536
READ_SIZE = 65536
DEFAULT_DIMS = (40, 120)
# 停止シグナルファイル（`ndf relay stop --all`）があるときに打たない手（セグメントを替える・再起動する・引継ぎを頼む）
STOP_HELD = frozenset({"switch", "account", "restart", "handover", "answer"})
# プラグインの更新（#3812）。端末の 1 行は子が居ない間に出す
STALE_NEXT_LINE = "ndf-relay: 次のセグメントのマーカーを捨てた（{reason}）。次のセグメントへは切り替えない"
UPDATE_FAILED_LINE = "ndf-relay: プラグインを更新できなかった（{reason}）。{launched} で次のセグメントを起動する"
UNKNOWN_VERSION = "不明なバージョン"
# 錠を取った直後に書く状態の理由（セグメントはまだ無い。#4575 の決定 7）
STARTING_REASON = "錠を取った。バージョンの混ざりを確かめる"
# バージョンの混ざりの判定を通った直後に書く状態の理由（ハブはこれを見て起動したと返す。#4575 の決定 7）
CHECKED_REASON = "バージョンの混ざりを確かめた。最初のセグメントを始める"
# 停止で次のセグメントを保留したときに一度だけ端末へ出す 1 行（カットポイントの案内「ndf-relay: の 1 行が出たら従う」が待つ行）
HALT_LINE = f"ndf-relay: 次のセグメントを起動しない（{STOP_REASON}）。このまま続けるか、/exit する"
NO_CWD = "作業ディレクトリ {cwd} が無い"
NOT_FOUND = "子の PATH に {exe} が無い"
NO_ENTER = "作業ディレクトリ {cwd} に入れない: {why}"
# 再起動ループで子が動いている間の状態の理由（子が入力を待ったまま終わらないことがあるので running にしない。PR 5266 の r1-9）
SPIN_STALLED = "{reason}。次のセグメントを起動せず、子が /exit で終わるのを待つ"
SPIN_RELEASED = "セグメント {number} が再起動ループの閾値の秒に達した。次のセグメントの起動を再び許す"
# 次のセグメントを起動する手（セグメントの終わりの時刻を書く）
LAUNCHES = frozenset({"switch", "hold_switch", "account", "restart", "handover", "answer"})


@dataclass(frozen=True)
class Settings:
    """ラッパー 1 本の設定。値は上限の設定と環境変数から `cli` が組む。

    `args` はすべてのセッションに付ける引数、`first_args` は最初のセグメントだけに付ける引数（`claude_args`）。
    `first_session` は最初のセグメントのセッション ID（`first_resume` が真なら `--resume` で続ける。無ければ新しい ID）。
    `update` は新しいセッションで始める前にプラグインを更新する手、`confirm` は同じ会話を続ける前に起動先を確かめる手
    （`plugin_update.Updater`。None なら呼ばない。#3812）。
    `cwd_lost` は設定を作るときに作業ディレクトリを読めなかったときの表示の文字列（None でなければ起動しない。#3842）。
    `spin` は再起動ループの検出の閾値（`relay.spin`。#3864 の決定 13）。
    `fetch` は使用率の API の取得の手（`accounts.fetch_usage`。None なら取らない。#3864 の決定 4）、`fresh` は最初の選択の前の手（#5215）。
    """

    state_dir: Path
    version: str
    name: str
    cwd: Path
    environ: Mapping[str, str]
    args: tuple[str, ...]
    tick: float
    quiet: float
    stall: float
    spin: switch_decide.Spin
    context_limit: int
    need: account_decide.Need  # 直接対話の会話 1 本の見込みの量（`relay.launch-need` の talk。#5933）
    transcript_bytes: int
    first_args: tuple[str, ...] = ()
    first_session: Optional[str] = None
    first_resume: bool = False
    update: Optional[Callable[[], plugin_update.Updated]] = None
    confirm: Optional[Callable[[], plugin_update.Target]] = None
    cwd_lost: Optional[str] = None
    fetch: Optional[wrapper_fetch.Fetch] = None
    fresh: Optional[FreshFetch] = None
    # 打ち直しの環境変数の値の種類と、`+handover:` の後のアカウントの名前（`again`。#5250）
    again: Optional[str] = None
    handover: Optional[str] = None
    # 引継ぎと見回りの替えでバックグラウンドの作業を待つ上限の秒（`relay.background-wait`。0 は待ち続ける。#6436）
    background_wait: float = 0.0


@dataclass
class Section:
    """今のセグメント。`screen` は子の画面の末尾、`limit_at` は上限として判断を始めた時刻（壁時計）。

    `eof` は擬似端末が終わりを返したマーカー（子が終わった後は読める状態が続くため、見回りの待ちから外す）。
    `launch` はこの子の起動の ID（`NDF_RELAY_LAUNCH`。#3814）。`pending` はこの見回りで読んだ回答待ちの質問、
    `forwarded_question` は転送した質問の ID、`broken` は壊れた質問のファイルの行（`question_broken`）を書いたか。
    `started_at`・`ended_at` は子を起動した時刻と、次のセグメントを起動する手を初めて決めた時刻（どちらも `clock`）。
    `input_at` はラッパーが子へ最後に入力（利用者の入力の転送・起動の引数の 1 行）を送った時刻（壁時計）。
    `choice`・`choice_reason` は子を止める前に確定した次の起動順とその起動の理由（`guard`・`limit`・`auth`）。
    `wall_started` は起動を始めた時刻（壁時計）、`auth_at`・`auth_told` は認証の失敗を確かめた時刻・直し方の 1 行を出したか。
    """

    number: int
    session_id: str
    account: Optional[str]
    child: Any
    launch: str
    screen: bytearray = field(default_factory=bytearray)
    last_output: float = 0.0
    handover_asked: bool = False
    limit_at: Optional[float] = None
    # 画面の上限の行を見て使用率の取り直しを頼んだ時刻（壁時計）と、取り直した API の結果がその行を上限でないと確かめたか（#4404）
    limit_asked: Optional[float] = None
    limit_refuted: bool = False
    # 子が実際の上限に当たったか（画面の上限の行か、使用率を取らない起動先。上限とみなす値に達しただけなら偽。#6653）
    limit_hard: bool = False
    eof: bool = False
    pending: Optional[dict[str, Any]] = None
    broken: bool = False
    forwarded_question: Optional[str] = None
    started_at: float = 0.0
    ended_at: Optional[float] = None
    target: Optional[Target] = None
    settled: bool = False
    input_at: Optional[float] = None
    choice: Optional[Choice] = None
    choice_reason: str = "limit"
    wall_started: float = 0.0
    auth_at: Optional[float] = None
    auth_told: bool = False
    # キーの子の停止（#3864 の決定 12）: 止める必要・立てた側（drift か auth）・設定の当たりの出所
    must_end: bool = False
    end_cause: Optional[str] = None
    end_source: Optional[str] = None
    stop_by: Optional[float] = (
        None  # `must_end` を立てた見回りで当たりを確かめた時刻 + `relay.child-exit`（その見回りの拒否のマークと旧子の停止が分け合う期限。`clock`）
    )
    # キーの子の最初の払い出しを見届けるまで子の端末へ送らずに保留する入力（None は保留しない）と、見届けたか（別冊の「最初の払い出しまで送らない」）
    held: Optional[list[bytes]] = None
    paid: bool = False
    replied: bool = False  # この子が応答を 1 つ返したか（返したら `Wrapper.tried` を空にする。決定 6）
    # キーの子の起動の後の設定の変更の検出（`_drift`）で次に比べるスタンプ（None は未確かめ）
    drift_stamps: Optional[dict[str, Optional[tuple]]] = None
    # この見回りで読んだ、開いている質問と同じ ID の回答（`answer.json`）と、回答の 1 行で続けた子の結果を待つ回答の ID（#4304）
    answer: Optional[dict[str, Any]] = None
    answering: Optional[str] = None
    answering_attempt: Optional[str] = None  # その回答の試行の ID（結果に同じ ID を書く。#5151）
    background_since: Optional[float] = None  # 引継ぎか見回りの替えでバックグラウンドの作業を待ち始めた時刻（`clock`。#6436）


@dataclass(frozen=True)
class WallClock:
    """ラッパーが読む壁時計（使用率のキャッシュの時刻と比べる）。"""

    now: Callable[[], float] = time.time


def _enter(cwd: Path, keep: tuple[int, ...] = ()) -> None:
    """fork した子で作業ディレクトリへ入る（`preexec_fn`）。入れなければ同じ型の例外を `NO_ENTER` の文で上げ直す。

    `keep` の口を継承可能にする（`os.pipe()` の口は継承不可で、ptyprocess の `pass_fds` は子で閉じないだけなので、
    そのままでは exec で閉じる）。ptyprocess は `preexec_fn` の例外を型と文のまま親の `spawn` で上げるので、
    親は `OSError` として受けられる。
    """
    for fd in keep:
        os.set_inheritable(fd, True)
    try:
        os.chdir(cwd)
    except OSError as exc:
        raise type(exc)(NO_ENTER.format(cwd=cwd, why=exc.strerror)) from exc


def spawn_pty(argv: list[str], env: Mapping[str, str], cwd: Path, pass_fds: tuple[int, ...] = ()) -> PtyProcess:
    """擬似端末で子を起動する。作業ディレクトリへは子の `preexec_fn` で入る（ptyprocess の `cwd` は入れないと子で例外のまま終わる）。

    `pass_fds` は関所（`account_dir.gated`）の開ける 1 バイトの読み口と起動の知らせの書き口。
    実行ファイルは子の `PATH` と作業ディレクトリで解決した絶対パスで渡す（ptyprocess は親の `PATH` で解決するため、確かめたバージョンと
    別の `claude` を起動しない）。子の `PATH` で見つからなければ、親の `PATH` で探し直させずに `FileNotFoundError`（起動の失敗）。
    """
    found = cli_floor.locate(argv[0], env, cwd)
    if found is None:
        raise launch_target.NotFound(errno.ENOENT, NOT_FOUND.format(exe=argv[0]))
    argv = [found, *argv[1:]]
    dims = wrapper_winsize.dims() or DEFAULT_DIMS  # 端末でなければ既定の大きさで起動する
    enter = functools.partial(_enter, cwd, tuple(pass_fds))
    return PtyProcess.spawn(argv, env=dict(env), dimensions=dims, preexec_fn=enter, pass_fds=pass_fds)


def exit_code(child: PtyProcess) -> Optional[int]:
    """終わった子の終了コード。シグナルで終わった子（`exitstatus` が None）は `128 + signalstatus`（シェルと同じ）。"""
    if child.exitstatus is not None:
        return child.exitstatus
    if child.signalstatus is not None:
        return 128 + child.signalstatus
    return None


class Wrapper(AgainSteps, GuardSteps, AuthSteps, StopSteps, LaunchSteps, FetchSteps, BusySteps, AnswerSteps, UpdateSteps, HandoffSteps):
    """`spawn`・`clock`・`out`・`stdin_fd`・`wall`（壁時計）はテストで差し替える。"""

    def __init__(
        self,
        settings: Settings,
        spawn: Callable[..., Any] = spawn_pty,
        clock: Callable[[], float] = time.monotonic,
        out: Optional[BinaryIO] = None,
        stdin_fd: Optional[int] = None,
        wall: Optional[WallClock] = None,
    ):
        self.s = settings
        self.dir = registry.wrapper_dir(settings.state_dir, settings.name)
        self.spawn = spawn
        self.clock = clock
        self.out = out
        self.stdin_fd = stdin_fd
        self.wall = wall or WallClock()
        self.section: Optional[Section] = None
        # 短いセグメントの続き（メモリだけ）・検出に当たった後の保持・SPIN_LINE を出したか（#3864 の決定 13）
        self.streak = switch_decide.Streak(0, frozenset())
        self.spin_held = False
        self.spin_told = False
        self.spin_from: Optional[str] = None  # 保持に入ったときの手（`Step.spun`）。子が終わった後の打ち直しの文を選ぶ（#5250）
        self.last_reason: Optional[str] = None
        self.last_state: Optional[tuple[Any, ...]] = None
        # この実行で要求を取った回答の質問と試行の ID（状態の `taking`。待機を出る手が処理中の回答を見分ける。#5151）
        self.taking: Optional[dict[str, str]] = None
        # 更新・確認の手が確かめた起動先の根。子の PATH をそのバージョンにそろえる（#3909）
        self.launched_root: Optional[Path] = None
        # 前の `plugin_update` の行までに知っていた起動先のバージョン。外で上がったかを比べる（#3909）
        self.known_version: Optional[str] = settings.version
        self.store = account_registry.store_dir(settings.environ)
        self.reader = launch_inputs.Reader(self.store, settings.state_dir, settings.environ, settings.cwd, [CLAUDE, *settings.args])
        self.last_skip = ""
        self.memo = None  # 替え先の判断のキャッシュ（`GuardSteps._confirm`）
        self.fetcher = None if settings.fetch is None else wrapper_fetch.Fetcher(settings.fetch)
        # 取得の判定の結果の再利用（名前 → (世代・取得の記録のスタンプ・tried, 取り直してよい最初の時刻)）
        self.due_memo: dict[str, tuple[tuple, float]] = {}
        # この続きで認証に失敗した従量の接続（ラッパーの終わりで消える）と、キーの子の記録の読みの結果（決定 12）
        self.tried: set[str] = set()
        self.reader.tried = self.tried
        self.key_memo: Optional[tuple] = None

    def run(self, prompt: str) -> Ended:
        """錠を取り、バージョンの混ざりを確かめてからセグメントを回す。"""
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:  # 錠と状態を書く前に、旧版の保存先も含めて自分の 0700 にそろえる（どの起動経路でも）
            os.chmod(self.dir, 0o700)
        except OSError as exc:
            return Ended("precondition", f"中継の保存先（{self.dir}）を自分だけが読める 0700 のディレクトリにできない（{exc}）")
        with signals.held(self.dir / registry.LOCK_FILE, 0) as got:
            if not got:
                return Ended("refused", f"{self.s.name} のラッパーは既に動いている")
            # 前の実行が残したシグナルファイルは、混在の判定で待つ前に消す。待つ間に届いた停止は、最初の子を起動する前に処理する
            stop_signal.drop_stop(self.dir)
            signals.drop(self.dir, signals.HOLD_FILE)
            self._forget_withdrawn()  # 前の実行が取り下げたのに消せずに残った要求を片付ける。試行の SSOT は残す（#5151）
            # ほかのラッパーを確かめる前に自分のバージョンを書き、同時に起動したラッパーにバージョン不明と読ませない。判定を通るまでは
            # `starting` と書き、ハブに起動したと返させない（#4575 の決定 7）
            self._write_state(registry.STARTING, STARTING_REASON)
            _, mix = registry.checked_mix(self.s.state_dir, self.s.version, self.s.name, self.clock, time.sleep)
            if not mix.ok:
                self._write_state("stopped", mix.reason)
                return Ended("precondition", mix.reason)
            # 待つ間に届いた停止は `running` を書く前に処理する。先に書くと、ハブが起動しないラッパーを起動したと返す
            if stop_signal.has_stop(self.dir):
                stop_signal.drop_stop(self.dir)
                return self._end(Ended("", STOP_REASON))
            self._write_state("running", CHECKED_REASON)
            try:
                with wrapper_winsize.following(lambda: None if self.section is None else self.section.child):
                    return self._loop(prompt)
            finally:
                # 例外で抜けても取得のスレッドを残さない（始めた OAuth の更新が資格情報を書き終えるまで待つ）
                if self.fetcher is not None:
                    self.fetcher.close()

    def _loop(self, prompt: str) -> Ended:
        halt_shown = False
        ended = self._first_start(prompt)
        if ended is not None:
            return self._end(ended)
        while True:
            self._pump(self.s.tick)
            self._handoff_step()  # 引継ぎの頼みは区切りで同じ会話へ入力し、セグメントは替えない（#6609）
            try:
                # (2)〜(3) キーの子は替え先を読む前に止める（#3864 の決定 12）
                ended = self._key_step()
                if ended is not None:
                    return self._end(ended)
                step = self._hold_step() or switch_decide.decide(self._state())  # (4)
            except (signals.SignalError, accounts.AccountError) as exc:
                return self._end(self._halt_broken(exc))
            self._note(step)
            if step.kind in STOP_HELD and stop_signal.has_stop(self.dir):
                if self._current().child.isalive():
                    # 停止シグナルファイルの後は、今のセッションへ入力を送らず・替えず、利用者が終えるのを待つ
                    halt_shown = halt_shown or self._show_halt()
                    continue
                stop_signal.drop_stop(self.dir)
                return self._end(Ended("", STOP_REASON))
            ended = self._act(step)
            if ended is not None:
                return self._end(ended)

    def _first_start(self, prompt: str) -> Optional[Ended]:
        """最初のセグメントを起動する。利用者が --resume で続けた会話の途中では更新しない（I3）。"""
        first, launch = self.s.first_session or str(uuid.uuid4()), uuid.uuid4().hex
        self._tell_at_start()
        ended = self._before_start(update=not self.s.first_resume, at=AT_START)
        if ended is not None:
            return ended
        # 基準の時刻は確かめの前に決め、`_start` も同じ起動の ID と環境を使う。確かめに落ちたら使用率を取らない（#5215。r2-1・r2-4）
        at, env = self.wall.now(), self._env_for(None, launch, first)
        ended = self._refuse_old_claude(env) or self._stop_requested()
        if ended is not None:
            return ended
        # 引継ぎを頼む直前に止まった打ち直しは、止まる前と同じアカウントで起動できたときだけ引継ぎを頼む（#5250 の決定 6）
        handover = self.s.handover
        text = self._handover_prompt() if handover else prompt
        choice = self._initial(at)
        ended = self._start(Launch(1, first, choice, text, self.s.first_resume, handover_to=handover), (launch, env))
        if ended is not None and ended.cause == "account_unavailable" and choice.takeover is not None:
            return self._take_over(first, choice.names[0], choice.takeover, prompt)
        if ended is None and handover:
            sec = self._current()
            sec.handover_asked = sec.target is not None and not sec.target.dropped
        return ended

    def _state(self) -> switch_decide.SectionState:
        """見回り 1 回の状態。止める必要の立った子では上限・認証・見回りの替え先を読まず、止めた見回りでだけ替え先を取り直す。"""
        sec = self._current()
        sec.choice = None
        self._drain_fetch()
        self._queue_fetch(self.wall.now())
        self._tell_logins(self.wall.now())
        self._follow_activity(sec)
        nxt = self._next_mark(sec)
        alive = sec.child.isalive()
        self._note_answer(sec, alive)
        question, forwarded, qid = self._question(sec, alive)
        answer_line = self._answer_line(sec, qid if question else None)
        screen = observe.plain(bytes(sec.screen))
        now = self.clock()
        spin = self._spin(sec, now)
        key = sec.target is not None and sec.target.helper is not None  # キーの子の認証の失敗は `_key_auth` が止める
        self._forget_tried(sec)
        # 上限の見回りでも先に確かめる（上限の手も `auth_at` で今のアカウントを除く）
        seen = not sec.must_end and not key and self._auth_seen(sec, screen)
        limit = None if sec.must_end else self._limit_pick(sec, screen)
        # 上限とみなす値に達した会話は、止めてよい時点で引継ぎを書かせてから替える（#6653。読むのは上限の見回りだけ）
        answered = limit is not None and alive and self._answered(sec)
        auth = self._auth_pick(sec) if seen and limit is None else None  # 上限が先（替え先の確定を上書きしない）
        # 見回りは上限も認証の失敗も無く子が動いている見回りだけ（子が終わった後に会話を別のアカウントで再開しない）
        guard = self._guard_pick(sec, self.wall.now()) if not sec.must_end and limit is None and auth is None and alive else None
        safe = guard is not None and guard.kind == "switch" and self._safe_point(sec, now - sec.last_output)
        state = switch_decide.SectionState(
            question=question,
            question_forwarded=forwarded,
            question_id=qid,
            next_block=nxt["block"] if nxt else None,
            child_alive=alive,
            child_exit=None if alive else exit_code(sec.child),
            idle_seconds=now - sec.last_output,
            # 止まりの見回りでだけ会話の記録を読む（#6506）。最初の入力を待つだけの子も入力を待つ子とする（#6654）
            awaiting_input=0 < self.s.stall <= now - sec.last_output and (self._answered(sec) or self._unstarted(sec)),
            next_age_seconds=self._age(nxt["first_written_at"]) if nxt else 0.0,
            quiet_seconds=self.s.quiet,
            stall_seconds=self.s.stall,
            context_tokens=observe.context_tokens(self._transcript(sec), self.s.transcript_bytes),
            context_limit=self.s.context_limit,
            handover_asked=sec.handover_asked,
            limit_pick=limit,
            limit_hard=limit is not None and sec.limit_hard,
            limit_answered=answered,
            limit_same=limit is not None and limit.kind == "switch" and limit.account == sec.account,
            auth_pick=auth,
            spin=spin,
            spin_seen=self.streak.seen,
            spin_held=self.spin_held,
            guard_pick=guard,
            safe=safe,
            must_end=sec.must_end,
            drift_pick=self._revoked_pick(sec, self.wall.now()) if sec.must_end else None,
            metered=account_decide.metered(sec.account),
            answer_line=answer_line,
        )
        return self._with_background(sec, state)

    @staticmethod
    def _length(sec: Section, now: float) -> float:
        """セグメントの長さ。終わりを決めていればその時刻まで、決めていなければ `now` まで。"""
        return (now if sec.ended_at is None else sec.ended_at) - sec.started_at

    def _spin(self, sec: Section, now: float) -> bool:
        """今のセグメントを数える手で終えると検出に当たるか。セグメントが閾値の秒に達していれば保持を下ろす（決定 13）。"""
        length = self._length(sec, now)
        if self.spin_held and length >= self.s.spin.seconds:
            if self.spin_told:  # `_on_spin` が書いた止まりを戻す（r1-9）
                self._write_state("running", SPIN_RELEASED.format(number=sec.number))
            self.spin_held = self.spin_told = False
            self.spin_from = None
        here = switch_decide.target_key(sec.account)
        return switch_decide.hit(switch_decide.advance(self.streak, length, "restart", here, here, self.s.spin), self.s.spin)

    def _question(self, sec: Section, alive: bool) -> tuple[bool, bool, Optional[str]]:
        """質問のファイルを読み、（回答待ちか, 転送したか, 質問の ID）を返す。今の子のものでない質問は消す（I3）。

        壊れた・読めないファイルは回答待ちとして扱い、転送しない（決定 5）。消せなかった質問はこの見回りでは無いとして返し、
        子を止める側の確かめ（質問のファイルが在れば止めない）に任せる。
        """
        no_question: tuple[bool, bool, Optional[str]] = (False, False, None)

        def drop_for_dead_child() -> tuple[bool, bool, Optional[str]]:
            """子が終わっていれば質問のファイルは不要なので消し、質問なしとして返す。"""
            signals.drop_question(self.dir, None, 0)
            return no_question

        sec.pending = None
        try:
            question = signals.read_question(self.dir)
        except signals.SignalError as exc:
            if not alive:
                return drop_for_dead_child()
            if not sec.broken:
                self._log({"kind": "question_broken", "reason": str(exc)})
                sec.broken = True
            return True, True, None
        if question is None:
            sec.forwarded_question, sec.broken = None, False
            return no_question
        if not alive:
            return drop_for_dead_child()
        stale = self._stale(sec, question)
        if stale is not None:
            match = {key: question.get(key) for key in ("tool_use_id", "at", "launch")}
            if signals.drop_question(self.dir, match, 0) == "dropped":
                self._log({"kind": "stale_question", "reason": stale})
            return no_question
        sec.pending = question
        qid = signals.question_id(question)
        return True, sec.forwarded_question == self._forward_key(question), qid

    @staticmethod
    def _forward_key(question: Mapping[str, Any]) -> str:
        """転送した質問として残す値。ID の無い質問も 1 回だけ転送するよう、ID が無ければ空の文字列にする（I2）。"""
        qid = signals.question_id(question)
        return "" if qid is None else qid

    @staticmethod
    def _stale(sec: Section, signal: Mapping[str, Any], what: str = "質問") -> Optional[str]:
        """質問かマーカーが今の子のものでなければ理由、今の子のものなら None。起動の ID が無ければセッションで比べる。"""
        launch = signal.get("launch")
        if isinstance(launch, str):
            return None if launch == sec.launch else f"起動 {launch} の{what}は今の子のものでない"
        session = signal.get("session_id")
        return None if session == sec.session_id else f"セッション {session} の{what}は今の子のものでない"

    def _next_mark(self, sec: Section) -> Optional[dict[str, Any]]:
        """今の子が書いた次のセグメントのマーカー。前の起動のマーカーは消して読まず、理由と照らした ID を残す（#6212）。

        起動の ID で照らすので、自動要約で会話の ID が変わった子のマーカーも通し、その会話の ID を追う。
        """
        nxt = signals.read_next(self.dir)
        if nxt is None:
            return None
        stale = self._stale(sec, nxt, "マーカー")
        if stale is not None:
            signals.drop(self.dir, signals.NEXT_FILE)
            self._log(
                {
                    "kind": "stale_next",
                    "reason": stale,
                    "mark_launch": nxt.get("launch"),
                    "mark_session_id": nxt.get("session_id"),
                    "launch": sec.launch,
                    "session_id": sec.session_id,
                }
            )
            self._say(STALE_NEXT_LINE.format(reason=stale))
            return None
        self._follow_session(sec, nxt.get("session_id"))
        return nxt

    def _follow_activity(self, sec: Section) -> None:
        """今の起動の Stop が書いた活動の記録から、自動要約の後の会話の ID を追う（#6212）。"""
        record = signals.read_activity(self.dir)
        if record is not None and record.get("launch") == sec.launch:
            self._follow_session(sec, record.get("session_id"))

    def _follow_session(self, sec: Section, session: Any) -> None:
        """今の子の会話の ID が変わっていれば追う。会話の記録・再開（`--resume`）・`wrapper.json` はこの ID を使う。"""
        if isinstance(session, str) and session != sec.session_id and signals.SESSION_ID_RE.fullmatch(session):
            self._log({"kind": "session_moved", "from": sec.session_id, "to": session})
            sec.session_id = session

    def _age(self, written_at: str) -> float:
        """ISO の時刻から今（壁時計）までの秒。読めない時刻は `SignalError`（今の時刻へ倒さない）。"""
        try:
            return max(0.0, self.wall.now() - datetime.fromisoformat(written_at).timestamp())
        except ValueError as exc:
            raise signals.SignalError(f"次のセグメントのマーカーの first_written_at を読めない: {written_at}") from exc

    def _act(self, step: switch_decide.Step) -> Optional[Ended]:
        """手の種類に応じた動きを打つ。表に無い種類（`wait`）は何もしない。終わるときは `Ended` を返す。

        次のセグメントを起動する手なら、子を止める前にセグメントの終わりの時刻を書く（子を止める待ちをセグメントに入れない）。
        """
        sec = self._current()
        if step.kind in LAUNCHES and sec.ended_at is None:
            sec.ended_at = self.clock()
        action = self._ACTIONS.get(step.kind)
        return action(self, step, sec) if action is not None else None

    def _on_wait_like(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        if step.kind == "forward" and sec.pending is not None:
            # 質問のファイルは消さない（質問が閉じたら hook が消す）。転送した質問は転送し直さないよう ID を残す（I2）
            sec.forwarded_question = self._forward_key(sec.pending)
        self._write_state("stalled" if step.kind == "stalled" else "waiting", step.reason)
        return None

    def _on_switch(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        # 起動先は止める前に選び、マーカーの削除は止めた後にする（止めなければ何も変えない。#3814）
        if step.account is not None and sec.choice is not None:
            # 上限とみなす値に達した会話の区切り（#6653）は、上限の判断が確定した起動順を使い、止める直前に先頭を確かめ直す
            if self._rechecked(sec) is not None:
                return None
            choice: Optional[Choice] = sec.choice
        else:
            try:
                choice = self._cut_choice(sec)
            except accounts.AccountError as exc:  # 壊れた指定は今と同じく止める
                return self._halt_broken(exc)
        if choice is None:
            # 上限とみなす値に達したアカウントの替え先が無い。新しい会話を同じアカウントで始めず、子を残して待つ（#6653）
            sec.ended_at = None
            return self._on_wait_like(switch_decide.Step("wait_reset", f"{sec.account} は上限に達し、{switch_decide.LIMIT_HELD}"), sec)
        stopped = self._stop_if_clear(sec, allow=_BUSY_ALLOW.get(step.busy))
        if stopped != "stopped":
            return self._not_stopped(stopped, sec)
        signals.drop(self.dir, signals.NEXT_FILE)
        ended = self._before_start(update=True, at=AT_SWITCH)  # 次の子は更新の後に起動する（I1）
        if ended is None:
            req = Launch(sec.number + 1, str(uuid.uuid4()), choice, step.prompt, resume=False, kind=step.kind, reason="cut")
            ended = self._start(req)
        return ended

    def _cut_choice(self, sec: Section) -> Optional[Choice]:
        """カットポイントの起動の要求（`account_decide.choose` の `running`）。替えなければ今のアカウント → 並びの残り。

        今が既定のログイン（None）なら既定のログイン。今のアカウントが上限で替え先が無ければ None（新しい会話を始めない。#6653）。
        """
        now = self.wall.now()
        inputs = self._inputs(now, True)
        rows = inputs.usage.rows if inputs.usage is not None else []
        pick = account_decide.choose(
            "running", sec.account, rows, account_decide.Pool(inputs.candidates(), explicit=self._explicit()), self.s.need
        )
        if pick.kind == "keep" and any(u.name == sec.account and u.limited for u in rows):
            return None
        return Choice(pick.order)

    def _rechecked(self, sec: Section) -> Optional[str]:
        """替え先の最後の確かめ（子を止める直前に打つ）。外れたら子を残して理由を返し、次の見回りで候補を選び直す。"""
        why = self._recheck_choice(sec)
        if why is not None:
            sec.ended_at = None
            self._log({"kind": "account_recheck", "account": sec.choice.names[0] if sec.choice else None, "reason": why})
        return why

    def _on_resume(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        if step.kind == "account" and not sec.must_end and self._rechecked(sec) is not None:
            return None
        # キーの子は `_stop_revoked` が止め、`_revoked_pick` が止める直前の確かめも済ませてある
        stopped = "stopped" if sec.must_end else self._stop_if_clear(sec, allow=_BUSY_ALLOW.get(step.busy))
        if stopped != "stopped":
            return self._not_stopped(stopped, sec)
        # 替える手は子を止める前に確定した起動順をそのまま使う（尽きたら今のアカウント。既定のログインへ落とさない）。
        # 起動し直しは今の起動先に固定する
        if step.kind == "account":
            confirmed = sec.choice
            choice, reason = confirmed or Choice(launch_target.named(step.account), sec.account), sec.choice_reason
            # 上限・認証の失敗の判断が確定した起動順の先頭が今の起動先と違えば、新しい会話へ引き継ぐ（#6653）
            if confirmed is not None and reason in account_decide.AFTER_SCENES and choice.names[:1] != (sec.account,):
                return self._take_over_running(step, sec, choice, reason)
        else:
            choice, reason = Choice(launch_target.named(sec.account), fixed=True), "cut"
        # 同じセグメントを続けるので、引継ぎを頼んだかどうかも引き継ぐ（同じセグメントで 2 回頼まない）
        return self._relaunch(step, sec, choice, reason, handover_asked=sec.handover_asked)

    def _take_over_running(self, step: switch_decide.Step, sec: Section, choice: Choice, reason: str) -> Optional[Ended]:
        """子を止めた会話を、別の起動先の新しい会話へ引き継ぐ（#6653）。別のアカウントで `--resume` すると Claude Code が
        確認画面で止まるので、前の会話の記録の場所と替えた理由の 1 行を渡す（#6360 の引継ぎと同じ文）。"""
        new = str(uuid.uuid4())
        self._log({"kind": TAKEOVER, "from": sec.session_id, "to": new, "account": sec.account, "reason": step.reason})
        ended = self._before_start(update=False, at=AT_SAME)
        if ended is None:
            prompt = self._takeover_prompt(sec.session_id, step.prompt)
            ended = self._start(Launch(sec.number + 1, new, choice, prompt, resume=False, kind=step.kind, reason=reason))
        return ended

    def _on_handover(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        # 子の端末へは書かず、子を止めて同じ会話を引継ぎを頼む文（HANDOVER_PROMPT）で起動し直す。起動し直しの回数には数えない（I6）
        stopped = self._stop_if_clear(sec, allow=_BUSY_ALLOW.get(step.busy))
        if stopped != "stopped":
            return self._not_stopped(stopped, sec)
        # 同じ会話を別の認証で続けない。上限とみなす値に達したアカウントでも、引継ぎを書く 1 回だけは同じアカウントで開く（#6653）
        choice = Choice(launch_target.named(sec.account), fixed=True)
        # 判断が引継ぎの文の前に置いた 1 行（止めた監視・作業の知らせ。#6436）は残し、引継ぎの文だけを会話の環境に合わせる
        limit = step.prompt.endswith(switch_decide.LIMIT_HANDOVER_PROMPT)
        note = step.prompt.removesuffix(switch_decide.LIMIT_HANDOVER_PROMPT if limit else switch_decide.HANDOVER_PROMPT)
        return self._relaunch(step._replace(prompt=note + self._handover_prompt(limit)), sec, choice, "cut", handover_asked=True)

    def _relaunch(self, step: switch_decide.Step, sec: Section, choice: Choice, reason: str, handover_asked: bool) -> Optional[Ended]:
        """子を止めた後に同じ会話を起動し直す。起動できたら、続きのセグメントに引継ぎを頼んだかを書く。"""
        # 同じ会話を続ける手は更新しない（I3）。引継ぎを頼む手かで打ち直しの値を変える（#5250 の決定 6）
        ended = self._before_start(update=False, at=AT_HANDOVER if step.kind == "handover" else AT_SAME)
        if ended is None:
            # 会話の記録が無ければ `--resume` で開けないので、同じ ID の新しい会話で起動し、続けさせる 1 行も送らない（#6654）
            recorded = self._recorded(sec)
            prompt = step.prompt if recorded else ""
            req = Launch(sec.number, sec.session_id, choice, prompt, resume=recorded, kind=step.kind, reason=reason)
            ended = self._start(req)
        if ended is None:
            self._current().handover_asked = handover_asked
        return ended

    def _on_finish(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        return Ended("", step.reason)

    def _on_spin(self, step: switch_decide.Step, sec: Section) -> Optional[Ended]:
        """再起動ループの検出に当たった手。次のセグメントを起動しない（#3864 の決定 13）。

        子が動いていれば止めずに中継を続け、保持を立てる。画面の 1 行と `stop` の行は保持の間に 1 回だけ出す。
        子が終わっていれば子の終了コードで終わる（`_end` が `end` の行に `spin` を書く）。
        """
        if not sec.child.isalive():
            # 端末のラッパーは今の停止理由に打ち直しの文を添える。文は検出に当たった手で選ぶ（`next.json` の有無で選ばない。#5250）
            hand = step.spun if step.spun is not None else self.spin_from
            return Ended("spin", step.reason + self._spin_again(sec, hand), code=exit_code(sec.child))
        if not self.spin_held:
            self.spin_from = step.spun  # 1 回の保持の間だけ覚える（`_spin` が保持を下ろすと None に戻す）
        self.spin_held = True
        if not self.spin_told:
            self.spin_told = True
            self._say(self._spin_line())
            self._log({"kind": "stop", "cause": "spin", "reason": step.reason})
            # 一覧が再開待ちと読めるよう、止まりとして書く（r1-9）
            self._write_state("stalled", SPIN_STALLED.format(reason=step.reason))
        return None

    # 手の種類 → 動き（`switch_decide.Step` の kind。`wait` は載せない）
    _ACTIONS: ClassVar[dict[str, Callable[[Wrapper, switch_decide.Step, Section], Optional[Ended]]]] = {
        "forward": _on_wait_like,
        "wait_reset": _on_wait_like,
        "wait_background": _on_wait_like,
        "active": BusySteps._on_active,
        "stalled": _on_wait_like,
        "hold": _on_wait_like,
        "hold_switch": HandoffSteps._on_hold_switch,
        "switch": _on_switch,
        "account": _on_resume,
        "restart": _on_resume,
        "handover": _on_handover,
        "finish": _on_finish,
        "spin": _on_spin,
        "revoked": StopSteps._on_revoked,
        "answer": AnswerSteps._on_answer,
    }

    def _start(self, req: Launch, made: Optional[tuple[str, dict[str, str]]] = None) -> Optional[Ended]:
        """子を起動して None を返す。起動できなければ置いたマーカーを消し、停止理由を返す（記録は `_loop` の `_end` が書く）。

        前のセグメントがあれば先に書き戻す。起動先は `_launch_target` が確定し、その `Target` の環境と起動引数をそのまま使う。
        起動ごとに起動の ID を作り、候補を試す前に今の起動として記録して子へ渡す。起動できなければ記録を外す（#3814）。
        起動先の根が分かれば、子の `PATH` を `session_env.with_launched_ndf` で起動先のバージョンにそろえる（#3909）。
        `made` は最初のセグメントが確かめに使った起動の ID と子の環境（同じものを使い、組み立て直さない）。
        """
        prev = self.section
        if prev is not None:
            self._settle(prev)
        launch = made[0] if made is not None else uuid.uuid4().hex
        env = made[1] if made is not None else self._env_for(None, launch, req.session_id)
        missing = self._cwd_missing()  # `_before_start` の後に消えたときのために、マーカーを置く前にも確かめる
        missing = missing or self._refuse_old_claude(env)
        if missing is not None:
            return missing
        req = self._window_resumed(req)
        begun = self.wall.now()  # 子が記録を書くより前（認証の失敗の確かめは、この時刻より後の記録だけを読む）
        head = ["--resume", req.session_id] if req.resume else ["--session-id", req.session_id]
        once = self.s.first_args if req.number == 1 else ()
        if req.prompt:
            markers.mark(self.s.state_dir, req.session_id)
        signals.set_launch(self.dir, launch)
        self.rewake_used = {}  # 今の起動の記録は登録なし。登録を渡す候補だけが `_rewake_child` で書き直す
        signals.drop_other_busy(self.dir, launch)  # 今の起動の記録は子の SessionStart の hook が書く（#4049）
        self.rewake = self._rewake_plan(env)  # 起床の hook の登録の前提（#4068）
        try:
            got = self._launch_target(req, self._idle_off([CLAUDE, *head, *self.s.args, *once]), launch)
        except Halt as halt:
            got = halt.ended
        if not isinstance(got, Launched):
            # 起動しなかった子の hook は動かないので、外すのにロックは要らない
            signals.set_launch(self.dir, None)
            if req.prompt:
                markers.take(self.s.state_dir, req.session_id)
            ended = self._not_launched(got, prev)
            if got == SPUN and prev is not None:
                # 起動先を試した後で再起動ループに当たった終わりにも、止まった手に応じた打ち直しの文を添える（PR 5266 の r1-8）
                ended = ended._replace(reason=ended.reason + self._spin_again(prev, req.kind))
            return ended
        target, child = got
        started = self.clock()
        self.section = Section(
            req.number, req.session_id, target.account, child, launch, last_output=started, started_at=started, target=target
        )
        self.section.input_at = self.wall.now() if req.prompt and target.held is None and not target.dropped else None
        # キーの子は初回のプロンプトの有無によらず、最初の払い出しを見届けるまで入力を保留する（未確認の接続先へ会話を送らない）
        if target.helper is not None:
            self.section.held = [] if target.held is None else [StopSteps.typed(target.held)]
        self.section.wall_started = begun
        wrapper_winsize.fit(child)  # 起動の途中で端末の大きさが変わった分を取りこぼさない
        self._advance(prev, req.kind, target.account, started)
        self._write_state("running", f"セグメント {req.number} を始めた")
        self._section_started(req, target.account)
        prev_account = prev.account if prev is not None else None
        row = {"kind": "account", "from": prev_account, "account": target.account, "reason": target.reason, "skipped": list(target.skipped)}
        self._log({**row, **self.rewake_used})
        return None

    def _section_started(self, req: Launch, account: Optional[str]) -> None:
        """起動したセグメントを記録し、窓口の会話を同じ中継で引き継いだ会話なら窓口を移す（ndf supervisor を実行し直さなくても見張りが付く。#6203）。"""
        self._log({"kind": "section", "section": req.number, "session_id": req.session_id, "account": account, "resume": req.resume})
        state = self.s.state_dir
        before, watched = (lambda: registry.sessions_before(state, req.session_id)), self.rewake_used.get("watch") is True
        folder = queue_window.folder_of(state)
        if not queue_window.take_over(folder, req.session_id, before, watched):
            queue_window.set_watched(folder, req.session_id, watched)  # 窓口の会話そのものを開き直した（#6528）

    def _window_resumed(self, req: Launch) -> Launch:
        """窓口の会話を最初の入力なしで開き直すなら、最初の入力に `RESUME_PROMPT` を載せる（人が打たなくても見張りが付く。#6528）。人の入力を待つ会話へは何も送らない（#6850）。"""
        if signals.held_doc(self.dir) is not None:
            return replace(req, prompt="")
        if not req.resume or req.prompt:
            return req
        said = queue_window.resume_prompt(queue_window.folder_of(self.s.state_dir), req.session_id)
        return req if said is None else replace(req, prompt=said)

    def _env_for(self, account: Optional[str], launch: str, session_id: str) -> dict[str, str]:
        """起動先を確定した子の環境の基になる環境（`child_env(decided=True)`・起動先の NDF の `PATH`・起動の ID・会話の ID）。"""
        env = session_env.child_env(self.s.environ, self.s.state_dir, account, decided=True)
        if self.launched_root is not None:
            env = session_env.with_launched_ndf(env, self.launched_root)
        return {**env, **signals.launch_env(self.dir, launch, session_id)}

    def _inputs(self, now: float, need_candidates: bool) -> launch_inputs.Inputs:
        return self.reader.read(now, need_candidates)

    def _candidates(self, now: float) -> list[str]:
        """再登録が要らず、外した間でなく、`ready` に通る登録済みアカウント（キャッシュのスタンプが変わった名前だけ確かめ直す）。"""
        return self._inputs(now, True).candidates()

    def _explicit(self) -> tuple[str, ...]:
        """明示の名前（指定）。並びで同じ側の先に置く。壊れた指定は `AccountError`。"""
        pin = accounts.pinned(self.s.state_dir)
        return (pin,) if pin else ()

    def _tell_at_start(self) -> None:
        """再登録が要るアカウントを 1 つにつき 1 行、従量の接続の設定が壊れているか環境変数の設定を使えなければ 1 行出す（画面だけ）。"""
        now = self.wall.now()
        for line in launch_target.start_notes(self.store, self.s.environ, now, self.reader.registered(now)):
            self._say(line)
        self._tell_logins(now)

    def _advance(self, prev: Optional[Section], kind: Optional[str], account: Optional[str], now: float) -> None:
        """起動した子で短いセグメントの続きを進める。最初のセグメントも数える（#3864 の決定 13）。"""
        target = switch_decide.target_key(account)
        if prev is None or kind is None:
            self.streak = switch_decide.Streak(0, frozenset({target}))
            return
        current = switch_decide.target_key(prev.account)
        self.streak = switch_decide.advance(self.streak, self._length(prev, now), kind, current, target, self.s.spin)

    def _before_start(self, update: bool, at: str) -> Optional[Ended]:
        """子を起動する直前の準備。止めるなら `Ended`、起動してよければ None を返す。

        `update` が真なら更新の手、偽なら確認の手を呼んで記録する（I1・I3）。起動先のメジャーバージョンが違えば止め（I7）、
        更新や確認を待つ間に停止シグナルファイルが置かれていれば止める。更新の失敗の 1 行は、次の子を実際に起動するときだけ出す（I2）。
        作業ディレクトリが無ければ、更新（作業ディレクトリでコマンドを打つ）も確認もせずに止める（#3842）。
        確かめた起動先の根を `launched_root` に覚え、`_start` が子の `PATH` をそのバージョンにそろえる（#3909）。
        `at` は止まった時点（`AT_START`・`AT_SWITCH`・`AT_SAME`・`AT_HANDOVER`）で、大きな版上げの 1 行を選ぶ（#5250）。
        """
        missing = self._cwd_missing()
        if missing is not None:
            return missing
        got = self._update_plugin() if update else self._confirm_plugin()
        if got is None:
            self.launched_root = self.reader.launched_root = None
            return self._stop_requested()
        self.launched_root = self.reader.launched_root = got.target.root
        ended = self._stop_if_major_changed(got.target, at) or self._stop_requested()
        if ended is None and got.result == "failed":
            self._say(UPDATE_FAILED_LINE.format(reason=got.reason, launched=got.target.version or UNKNOWN_VERSION))
        return ended

    def _cwd_missing(self) -> Optional[Ended]:
        """作業ディレクトリが絶対パスのディレクトリとして在れば None、無ければ停止理由を返す。

        設定を作るときに読めなかった（`cwd_lost`）なら、同じパスのディレクトリが在っても止める。
        """
        if self.s.cwd_lost is None and self.s.cwd.is_absolute() and self.s.cwd.is_dir():
            return None
        cwd = self.s.cwd if self.s.cwd_lost is None else self.s.cwd_lost
        return Ended("precondition", LAUNCH_FAILED.format(why=NO_CWD.format(cwd=cwd)))

    def _stop_requested(self) -> Optional[Ended]:
        """停止シグナルファイルを読み直し、あれば消して止まる（子を止めた後の待ちの間に `ndf relay stop --all` が置いた分）。"""
        if not stop_signal.has_stop(self.dir):
            return None
        stop_signal.drop_stop(self.dir)
        return Ended("", STOP_REASON)

    def _say(self, line: str) -> None:
        if self.out is not None:
            self.out.write(f"\r\n{line}\r\n".encode())
            self.out.flush()

    def _pump(self, timeout: float) -> None:
        """子の画面を端末へ写し、端末の入力を子へ渡す。どちらも無ければ `timeout` 秒で返る。"""
        sec = self._current()
        child_fds = [] if sec.eof else [sec.child.fd]
        fds = child_fds + ([self.stdin_fd] if self.stdin_fd is not None else [])
        ready, _, _ = select.select(fds, [], [], timeout)
        if sec.child.fd in ready:
            self._from_child(sec)
        if self.stdin_fd is not None and self.stdin_fd in ready:
            data = os.read(self.stdin_fd, READ_SIZE)
            if data and sec.held is not None and not sec.must_end:
                sec.held.append(data)  # 最初の払い出しを見届けるまで保留する
            elif data and not sec.must_end:  # 止める必要の立った子へは入力を送らずに捨てる（後継にも渡さない。決定 12）
                sec.child.write(data)
                sec.input_at = self.wall.now()
                sec.screen.clear()
                sec.last_output = self.clock()

    def _from_child(self, sec: Section) -> None:
        try:
            data = os.read(sec.child.fd, READ_SIZE)
        except OSError:  # 子が終わると擬似端末は EIO を返す。生き死には isalive で読む
            data = b""
        if not data:
            sec.eof = True  # 読める状態が続くので、次の見回りからは `tick` 秒を眠って待つ
            return
        if self.out is not None:
            self.out.write(data)
            self.out.flush()
        sec.screen += data
        del sec.screen[:-SCREEN_KEEP]
        sec.last_output = self.clock()

    def _show_halt(self) -> bool:
        """次のセグメントを保留したことを端末へ 1 行で知らせる（利用者が /exit するかを決められるように）。出したら真。"""
        self._log({"kind": "halt", "reason": STOP_REASON})
        self._say(HALT_LINE)
        return True

    def _note(self, step: switch_decide.Step) -> None:
        if step.kind == "spin" and self.spin_held:
            return  # 保持の間の spin は理由が見回りごとに変わっても書かない（`_on_spin` が stop の行を 1 回書く）
        if step.reason != self.last_reason:
            self._log({"kind": step.kind, "reason": step.reason})
            self.last_reason = step.reason

    def _current(self) -> Section:
        if self.section is None:
            raise RuntimeError("セグメントがまだ始まっていない")
        return self.section

    def _write_state(self, state: str, reason: str) -> None:
        """`wrapper.json` に状態と理由を書く。"""
        sec = self.section
        # 回答を入力すると同じセグメントのまま子を起動し直すので、子の pid も書き直しの判定に含める（#5151）
        grand = getattr(sec.child, "pid", None) if sec else None
        child_pid = grand if isinstance(grand, int) else None
        taking = tuple(sorted(self.taking.items())) if self.taking else None
        key = (state, reason, sec.number if sec else 0, child_pid, taking, sec.session_id if sec else None)
        if key == self.last_state:
            return
        self.last_state = key
        registry.write_state(
            self.dir,
            {
                "name": self.s.name,
                "version": self.s.version,
                "pid": os.getpid(),
                "cwd": str(self.s.cwd),
                "state": state,
                "reason": reason,
                "answer_features": list(
                    signals_attempts.ANSWER_FEATURES
                ),  # 回答の要求の項目への対応（`ndf relay answer --require-cache` が書く前に読む。#5151）
                handoff_ask.FEATURES_KEY: list(handoff_ask.FEATURES),  # 引継ぎの頼みへの対応（`ndf relay handoff` が書く前に読む。#6674）
                "section": sec.number if sec else None,
                registry.CHILD_PID: child_pid,  # 今の子のプロセス（待機を出る手が、予約の後に起動した子かを見分ける。#5151）
                registry.TAKING: self.taking,  # この実行で要求を取った回答（待機を出る手が、処理中の回答を見分ける。#5151）
                "session_id": sec.session_id if sec else None,
                "account": sec.account if sec else None,
                # 会話の記録の場所は、子に渡した環境で組んだもの（一覧を呼ぶ側の環境に依らない。#4036）
                "transcript": self._recorded_transcript(sec) if sec else None,
            },
        )

    def _note_taking(self, tool_use_id: str, attempt: str) -> None:
        """要求を取った回答の質問と試行の ID を、今の状態と理由のまま `wrapper.json` の `taking` に書く（排他の中で呼ぶ。#5151）。
        書けなければ `taking` を戻して `OSError` を送出する（呼び出し元は要求を取らない）。"""
        before, last = self.taking, self.last_state
        self.taking = {"tool_use_id": tool_use_id, "attempt": attempt}
        state, reason = (last[0], last[1]) if last else ("running", "")
        try:
            self._write_state(state, reason)
        except OSError:
            self.taking, self.last_state = before, None
            raise

    def _recorded_transcript(self, sec: Section) -> str:
        """子の会話の記録の場所（`wrapper.json` の `transcript`）。

        子に渡した環境（`sec.target.env`。従量接続・登録済みキーでは共有の `CLAUDE_CONFIG_DIR` に切り替わる）で組み、
        相対のパスは子の作業ディレクトリを基準に絶対化する（一覧のコマンドは別の作業ディレクトリから読む）。
        ラッパー自身の環境で組む `wrapper_auth` の `_transcript`（`Path`）とは別の値なので、名前を分ける。
        """
        env = sec.target.env if sec.target is not None else self.s.environ
        return str(self.s.cwd / observe.transcript_path(env, self.s.cwd, sec.session_id))

    def _log(self, row: Mapping[str, Any]) -> None:
        registry.append_log(self.dir, {"section": self.section.number if self.section else None, **dict(row)})

    def _end(self, ended: Ended) -> Ended:
        if self.fetcher is not None:
            self.fetcher.close()
        if self.section is not None:
            self._settle(self.section)
        self._write_state("stopped", ended.reason)
        self._log({"kind": "end", "cause": ended.cause, "reason": ended.reason})
        return ended
