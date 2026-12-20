"""`ndf run`・`ndf supervisor` が AI（`claude -p`）を 1 回呼ぶ: 起動先のアカウントの選び直しと、新しい組での実行。

AI は起動するたびに中継のアカウントの登録簿から起動先を選び直し（`account`）、利用上限に当たれば替え先で 1 回だけ実行し直す（#5857）。
替え先のアカウントが無ければ登録簿の API キーで、それも無ければ、上限が戻る時刻を添えた `Failed` で止まる（#5935）。使ったアカウントは回答の `account` で返し、工程ごとに記録へ残す。

呼ぶ形（新しい会話・続ける会話・セクレタリー）は、会話のキー（`Launch.talk`）と設定から `talk_form_decide` が決め、形ごとの
`TalkCaller` が呼ぶ。回答の形の確かめは、どの形でも `call_talk` の 1 か所で行う（#6564）。今作ってある形は `fresh` だけである。
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol, Union

from ndf import contracts, identity
from ndf.core import places, settings
from ndf.adapters import claude
from ndf.adapters.git import Git
from ndf.adapters.git_parse import GitError
from ndf.adapters.run_log import child_process_env, redact_output
from ndf.contracts import limits, result
from ndf.domains.relay import account_budget, account_decide, observe
from ndf.domains.relay import account_registry as reg
from ndf.domains.run import account, children, pulse, talk_form_decide, test_waits
from ndf.domains.run.spend import Spend, of_reply
from ndf.testing import bash_gate

SYSTEM = "あなたは、渡された作業場所の中だけでコードを書く開発者です。頼まれたことだけを行い、決められた JSON で返します。"
# 記録に残し `ndf run --status <番号>` で返す、失敗した工程の出力の末尾の文字数（工程 1 つごと。#5999）
KEPT_TAIL = 4000


class Failed(Exception):
    """工程の失敗。`log` があれば AI に渡して直させる。無ければ、その Issue はここで止まる。

    `note` は止まりの記録の種類と値（`stops`。利用上限・ログインが無いなど。#5875）。
    `spent` は失敗するまでに AI に掛かった使用量（額を読めなければ見込み `account_budget.call_usd` で数える）、
    `account` は AI を起動したアカウント（流れが記録の使用量へ足す。止めた実行の使用量を 0 にしない。#6070・#6351）。
    `transient` は一時的な失敗か（同じ工程を決まった回数までリトライする。`flow`。#6068）。"""

    def __init__(
        self,
        reason: str,
        log: Optional[str] = None,
        note: Optional[dict[str, Any]] = None,
        spent: Spend = Spend(),
        transient: bool = False,
        account: Optional[str] = None,
    ):
        super().__init__(reason)
        self.reason, self.log, self.note, self.transient = reason, log, note, transient
        self.spent, self.account = spent, account

    def kept_output(self) -> Optional[dict[str, Any]]:
        """記録に残す出力の末尾（`text`）と、上限で切ったか（`truncated`）。出力が無ければ None。切れ目で秘密の形が崩れないよう、伏せてから切る。"""
        if self.log is None:
            return None
        text = redact_output(self.log)
        return {"text": text[-KEPT_TAIL:], "truncated": len(text) > KEPT_TAIL}


class Launch(NamedTuple):
    """AI の起動の選び方。`account` は明示したアカウントの名前（None なら登録簿から選ぶ）、`tools` は許す Tool、`readable` は閉じ込める作業場所、`env` は AI の環境へ重ねる値。

    `model`・`effort` は工程の定義に重ねた設定（`run.steps.<工程>.model`・`effort`。#6247）で、None なら `claude` の既定。
    `talk` は会話のキー（`talk_form_decide.run_key`・`judge_key`）。None なら会話を続けない呼び出しで、設定を読まずに今の形で呼ぶ（#6564）。"""

    account: Optional[str]
    tools: str
    readable: tuple[Path, ...] = ()
    env: Optional[Mapping[str, str]] = None
    model: Optional[str] = None
    effort: Optional[str] = None
    talk: Optional[str] = None


class Talked(NamedTuple):
    """会話のキーを持つ呼び出し 1 回の記録: 会話のキー・呼んだ形・会話の ID（会話を残さない形では None）・今の形から替えた理由。"""

    key: str
    form: str
    session: Optional[str]
    fallback: Optional[str] = None


class Called(NamedTuple):
    """呼び出し 1 回の結果: 回答・使用量・起動したアカウント（登録簿から選ばなければ None）・会話の記録（会話のキーが無ければ None）。"""

    answer: dict[str, Any]
    spent: Spend
    account: Optional[str]
    talk: Optional[Talked]


class Reached(NamedTuple):
    """形ごとの呼び出しの結果: AI の回答・すべての起動の使用量・起動したアカウント・会話の ID（会話を残さない形では None）。"""

    reply: claude.ClaudeReply
    spent: Spend
    account: Optional[str]
    session: Optional[str]


class TalkCaller(Protocol):
    """呼ぶ形ごとの口。起動の中身 `call` と指示・作業場所・時間の上限・起動の選び方を受けて AI を呼ぶ。回答の形は確かめない。"""

    def __call__(self, call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: Launch) -> Reached: ...


def call_fresh(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: Launch) -> Reached:
    """今の形（`fresh`）: 呼び出しのたびに新しい `claude -p` を起動する。会話の記録は残さないので、会話の ID は返さない。"""
    reply, spent, used = _call_usable(call, prompt, cwd, seconds, launch)
    return Reached(reply, spent, used, None)


# 形 → その形の口（`talk_form_decide.FORMS` と同じ形を持つ）
CALLERS: Mapping[str, TalkCaller] = {talk_form_decide.FRESH: call_fresh}


def call_ai(prompt: str, cwd: Path, seconds: float, schema_name: str, launch: Launch) -> tuple[dict[str, Any], Spend, Optional[str]]:
    """AI を 1 回呼び、回答・使用量・起動したアカウント（登録簿から選ばなければ None）を返す。"""
    called = call_talk(prompt, cwd, seconds, schema_name, launch)
    return called.answer, called.spent, called.account


def call_talk(prompt: str, cwd: Path, seconds: float, schema_name: str, launch: Launch) -> Called:
    """AI を 1 回、会話のキーと設定で決めた形で呼び、回答・使用量・起動したアカウント・会話の記録を返す。

    回答が無い・決まった形でなければ、どの形でも `Failed`。"""
    schema = dict(contracts.load_schema(schema_name))
    call = claude.ClaudeCall(
        system=SYSTEM,
        permission=claude.Permission.TOOLS,
        tools=launch.tools,
        json_schema=schema,
        readable=launch.readable,
        model=launch.model,
        effort=launch.effort,
        settings=_test_gate(launch.tools),
    )
    form = _talk_form(launch.talk, cwd)
    reply, spent, used, session = CALLERS[form.form](call, prompt, cwd, seconds, launch)
    if not reply.ok:
        raise Failed(f"AI の呼び出しに失敗した: {reply.error}", spent=spent, account=used)
    if contracts.schema_errors(reply.answer, schema_name):
        raise Failed(f"AI の回答が決まった形でない: {reply.raw[-500:]}", spent=spent, account=used)
    talked = None if launch.talk is None else Talked(launch.talk, form.form, session, form.fallback)
    return Called(reply.answer, spent, used, talked)


def _talk_form(key: Optional[str], cwd: Path) -> talk_form_decide.Form:
    """会話のキー `key` の呼び出しを呼ぶ形。キーが無ければ設定を読まない。設定の形が違えば `settings.SettingsError`。"""
    if key is None:
        return talk_form_decide.decide(talk_form_decide.FRESH, None)
    main = places.main_dir(cwd)
    setting = settings.Settings(main, main, os.environ).resolve(talk_form_decide.setting_key(key)).value
    return talk_form_decide.decide(setting, key)


def _test_gate(tools: str) -> Optional[dict[str, Any]]:
    """Bash を許す起動に渡す、テストをスロットに入れる Bash の前の hook の設定（#6374）。Bash を許さなければ None。"""
    if bash_gate.TOOL not in tools.split(","):
        return None
    return bash_gate.settings(identity.ROOT / "bin" / result.ENTRY)


def _call_usable(
    call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: Launch
) -> tuple[claude.ClaudeReply, Spend, Optional[str]]:
    """使える起動先に当たるまで、起動先を選び直して AI を呼ぶ。回答・すべての起動の使用量・起動したアカウントを返す。"""
    argv = claude.claude_args(call)
    environ = child_process_env(launch.env)
    skip: set[str] = set()  # この呼び出しで使えなかった起動先
    stop: Optional[account.Unusable] = None  # アカウントの上限の停止理由（API キーで続けられなければこれで止まる）
    lost = Spend()  # 使えなかった API キーの呼び出しの使用量
    while True:
        picked = account.pick_account(environ, cwd, argv, launch.account, skip)
        if stop is not None and not (isinstance(picked, account.Chosen) and picked.key):
            raise Failed(stop.line, note=stop.note, spent=lost)
        if isinstance(picked, account.Unusable):
            raise Failed(picked.line, note=picked.note, spent=lost)
        reply = _launch(call, prompt, seconds, cwd, launch, picked)
        used = reply.account if picked else None
        metered = _metered(environ, picked, used)
        spent = of_reply(reply, metered)
        if picked and picked.key:
            if not account.settle_key(environ, picked.key, reply):
                return reply, lost + spent + _guess(reply, metered), used
            lost += spent
        elif picked and reply.failure is claude.Failure.USAGE_LIMIT:
            stop = account.limited(environ, used or picked.name)
            skip.add(used or picked.name)
        else:
            return reply, lost + spent + _guess(reply, metered), used
        skip.add(picked.name)


def _metered(environ: Mapping[str, str], picked: Optional[account.Chosen], used: Optional[str]) -> bool:
    """従量の接続（API キー・Bedrock）で起動したか。登録簿から選ばなければ、起動した環境の設定で決める（#6351）。"""
    if picked is None:
        return reg.metered_kind(environ) is not None
    return account_decide.metered(used or picked.name)


def _guess(reply: claude.ClaudeReply, metered: bool) -> Spend:
    """起動したが結果を読めずに終わった（止めた・期限切れ）呼び出しの、見込みの額。成功した・額を読めた・起動しなかった呼び出しは 0。"""
    if reply.ok or not reply.launched or reply.session_cost_usd is not None or reply.cost:
        return Spend()
    guess = account_budget.call_usd()
    return Spend(guess, guess, guess if metered else 0.0)


def _launch(
    call: claude.ClaudeCall, prompt: str, seconds: float, cwd: Path, launch: Launch, picked: Optional[account.Chosen]
) -> claude.ClaudeReply:
    """選んだ起動先で AI を 1 回起動する。API キーなら、動いている間は使用の届けを置く。"""
    env: dict[str, Optional[str]] = {**({} if launch.env is None else launch.env), **children.scratch_env()}
    if picked is not None:
        env.update(picked.env)
    store = reg.store_dir(reg.with_shared(os.environ))
    # 新しい組で起動して組を Issue ごとに記録し、ndf run が止まる・落ちた後に残った AI を止められるようにする（#5882）
    # 子のテストがスロットを待った秒は、時間の上限に数えない（#6374）
    with account_budget.holding_key(store, picked.key) if picked and picked.key else nullcontext(), children.launches() as started:
        with test_waits.call_marks() as (wait_env, paused), _talk_kept(call, env, cwd, paused) as (kept, beat):
            env.update(wait_env)
            options = claude.LaunchOptions(env=env, chosen=picked is not None, started=started, beat=beat, paused=paused)
            return claude.call_claude(claude.claude_args(kept), prompt, seconds, cwd, options)


@contextmanager
def _talk_kept(
    call: claude.ClaudeCall, env: Mapping[str, Optional[str]], cwd: Path, paused: Optional[Callable[[], float]] = None
) -> Iterator[tuple[claude.ClaudeCall, Optional[claude.Beat]]]:
    """工程の動きを見張る間だけ、子に新しい会話の ID を渡して会話の記録を残させ、その伸びを読む処理（`_talk_beat`）を返す。

    会話を残さない起動（`--no-session-persistence`）では記録が書かれず、動いている子を止まりと誤った（#6262）。
    残した記録は、子が終わったら消す（替え先で実行し直した起動の記録も）。見張りの外（`ndf supervisor` の判断など）は起動を変えず、読む処理は None。"""
    if not pulse.watched():
        yield call, _talk_beat(env, cwd, paused)
        return
    session = claude.Session(str(uuid.uuid4()), False)
    talks = [observe.transcript_path(child_process_env(env), cwd.resolve(), i) for i in (session.id, claude.retry_session_id(session.id))]
    try:
        yield replace(call, session=session), _talk_beat(env, cwd, paused)
    finally:
        for talk in talks:  # 替え先で実行し直した起動の記録も消す（#6474）
            _drop_talk(talk)


def _drop_talk(talk: Path) -> None:
    """子に残させた会話の記録と、その隣のサブエージェントの記録を消す。無ければ何もしない。"""
    talk.unlink(missing_ok=True)
    shutil.rmtree(talk.with_suffix(""), ignore_errors=True)


def _talk_beat(env: Mapping[str, Optional[str]], cwd: Path, paused: Optional[Callable[[], float]] = None) -> Optional[claude.Beat]:
    """子の回答を待つ間に、子の会話の記録の大きさと、子のテストがスロットを待った秒を読んで `pulse` へ渡す処理
    （伸びていれば動いている。#6211。テストのスロットの待機の間も止まりと誤らない。#6374）。

    `ndf run` の工程の外（`ndf supervisor` の判断など）では None。"""
    if not pulse.watched():
        return None
    folder = observe.transcripts_dir(child_process_env(env), cwd.resolve())
    waited = (lambda: 0) if paused is None else (lambda: int(paused()))
    return claude.Beat(limits.value(pulse.LIMIT, "interval"), lambda: pulse.seen(("ai", *_activity(folder, cwd), waited())))


def _activity(folder: Path, cwd: Path) -> tuple[int, Optional[tuple[int, int]]]:
    """子の動きのしるし: 会話の記録の大きさと、記録がまだ無ければ作業場所で変えたファイルの数と更新の時刻（`_work_stamp`）。

    設定ディレクトリの `projects` が壊れていると、子は記録を書けないまま動き続ける。記録だけを見ると動いている子を止まりと誤った（#6383）。"""
    size = _talk_size(folder)
    return (size, None) if size else (0, _work_stamp(cwd))


def _talk_size(folder: Path) -> int:
    """`folder` の下の会話の記録（サブエージェントのものも）の大きさの合計。"""
    return sum(_stat_or_gone(path).st_size for path in folder.rglob("*.jsonl"))


def _work_stamp(cwd: Path) -> Optional[tuple[int, int]]:
    """作業場所の未コミットの変更のファイル（git が無視するものを除く）の数と、最も新しい更新の時刻（ナノ秒）。git で読めなければ None。"""
    try:
        paths = Git(cwd).status_paths()
    except GitError:  # noqa: NDF401 ファイル: git の作業場所でなければ、このしるしを使わないだけでよい（会話の記録で見る）
        return None
    return len(paths), max((_stat_or_gone(cwd / p).st_mtime_ns for p in paths), default=0)


def _stat_or_gone(path: Path) -> Union[os.stat_result, _Gone]:
    """ファイルの `stat`。読む間に消えていれば大きさも時刻も 0（動きに数えないだけでよい）。"""
    try:
        return path.stat()
    except FileNotFoundError:
        return _Gone()


class _Gone(NamedTuple):
    """読む間に消えたファイルの `stat` の代わり。"""

    st_size: int = 0
    st_mtime_ns: int = 0
