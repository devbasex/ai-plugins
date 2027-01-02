"""`ndf run`・`ndf supervisor` が AI（`claude -p`）を 1 回呼ぶ: 起動先のアカウントの選び直しと、新しい組での実行。

AI は起動するたびに中継のアカウントの登録簿から起動先を選び直し（`account`）、利用上限に当たれば替え先で 1 回だけ実行し直す（#5857）。
替え先のアカウントが無ければ登録簿の API キーで、それも無ければ、上限が戻る時刻を添えた `Failed` で止まる（#5935）。使ったアカウントは回答の `account` で返し、工程ごとに記録へ残す。

呼ぶ形（新しい会話・続ける会話・セクレタリー）は、会話のキー（`Launch.talk`）と設定から `talk_form_decide` が決め、形ごとの
`TalkCaller` が呼ぶ。回答の形の確かめは、どの形でも `call_talk` の 1 か所で行う（#6564）。今作ってある形は `fresh`・`resume`・`secretary` である。
続ける会話（`resume`）は、同じ会話のキーの前の呼び出し（`Launch.prior`）の会話を `claude -p --resume` で続け、会話の記録を残す。
新しく始める区切り（時間・文脈の量・記録を読めない・アカウントで読めない）は `talk_form_decide.carry` と `call_resume` が決める（#6565）。
セクレタリー（`secretary`）は、tmux に常駐する対話の Claude に指示を渡す（`secretary`）。使えなければ今の形で呼び、理由を記録に残す（#6566）。
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol, Union

from ndf import contracts, identity
from ndf.core import places, settings, tracker
from ndf.adapters import claude
from ndf.adapters.git import Git
from ndf.adapters.git_parse import GitError
from ndf.adapters.run_log import child_process_env, redact_output
from ndf.contracts import facts, limits, result
from ndf.domains.records.usage_decide import parse_time
from ndf.domains.relay import account_budget, account_decide, observe
from ndf.domains.relay import account_registry as reg
from ndf.domains.run import account, ai_samples, children, outage, pulse, secretary, skill_reads, slot_waits, talk_form_decide, talks
from ndf.domains.run.spend import Spend, of_reply, session_total, since
from ndf.testing import bash_gate

SYSTEM = "あなたは、渡された作業場所の中だけでコードを書く開発者です。頼まれたことだけを行い、決められた JSON で返します。"
# AI に新しく読ませる量の大半はファイルの丸ごとの表示だったので、必要な範囲だけを読ませる（#7196）
READING = (
    "ファイルを読むときは、先に Grep で場所を見つけ、必要な関数か章の範囲だけを読みます。大きいファイルや、何本ものファイルを一度に丸ごと表示しません。"
    "差分は、変えたファイルの一覧を先に見て、必要なファイルの分だけを読みます。指示が読むように挙げた文書は、章の名前が添えてあればその章だけを、無ければ全体を読みます。"
)
# Bash の 1 回の出力の上限（文字数）と、それを Claude Code に渡す環境変数。2026-12-25 に 2.1.358 で、超えた出力の全文がファイルに残り、
# 会話には先頭の 2KB だけが入ることを確かめた（#7196）
OUTPUT_LIMIT = "run.bash-output"
OUTPUT_ENV = "BASH_MAX_OUTPUT_LENGTH"
# 記録に残し `ndf run --status <番号>` で返す、失敗した工程の出力の末尾の文字数（工程 1 つごと。#5999）
KEPT_TAIL = 4000
# 道具なしの呼び出し（`call_without_tools`）へ渡す環境変数のうち、起動に必要な OS のもの。AI の認証と中継のものは事実の表 `env` から引く
_OS_ENV = frozenset(
    "PATH HOME USER LOGNAME SHELL LANG LC_ALL LC_CTYPE TZ TERM TMPDIR XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME "
    "SSL_CERT_FILE SSL_CERT_DIR NODE_EXTRA_CA_CERTS HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy".split()
)
# 事実の表 `env` の `keeper` のうち、クラウドの提供元を選んだときだけ AI の認証に使うもの
_CLOUD_KEEPERS = ("aws", "aws-key", "google", "foundry")
# 同じく、秘密でなければ渡す名前の先頭（NDF と Claude Code の設定）
_SETTING_PREFIXES = ("NDF_", "CLAUDE_", "ANTHROPIC_")
# 続ける会話を新しく始める区切り（秒と文脈の量。#6565）
RESUME_LIMIT = "run.talk-resume"


class Failed(Exception):
    """工程の失敗。`log` があれば AI に渡して直させる。無ければ、その Issue はここで止まる。

    `note` は止まりの記録の種類と値（`stops`。利用上限・ログインが無いなど。#5875）。
    `spent` は失敗するまでに AI に掛かった使用量（額を読めなければ見込み `account_budget.call_usd` で数える）、
    `account` は AI を起動したアカウント（流れが記録の使用量へ足す。止めた実行の使用量を 0 にしない。#6070・#6351）。
    `transient` は一時的な失敗か（同じ工程を決まった回数までリトライする。`flow`。#6068）。
    `outage` は、接続できなかった相手（`outage.TRACKER`・`outage.AI`。送出する側が入れる。`flow` は止めずに、戻るのを待って同じ工程を続ける。#7640）。
    `out_of_scope` は、進められないと返した AI の回答にある、見つけた範囲外の Issue（送出する側が入れる。#7568）。"""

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
        self.outage: Optional[str] = None
        self.out_of_scope: tuple[dict[str, Any], ...] = ()

    def kept_output(self) -> Optional[dict[str, Any]]:
        """記録に残す出力の末尾（`text`）と、上限で切ったか（`truncated`）。出力が無ければ None。切れ目で秘密の形が崩れないよう、伏せてから切る。"""
        if self.log is None:
            return None
        text = redact_output(self.log)
        return {"text": text[-KEPT_TAIL:], "truncated": len(text) > KEPT_TAIL}


class TimedOut(Failed):
    """AI の 1 回の呼び出しが、上限の秒を超えた（`ndf verify` が次の回の組み方を決める。#7188）。"""


class UsageLimited(Failed):
    """AI の 1 回の呼び出しが利用上限で終わり、替え先も無い。登録済みアカウントの無い起動では `note` が付かないので、この型で見分ける。"""


class Unreceived(Failed):
    """セクレタリーに指示を渡せないまま失敗した（判断の比べ方は、比べた判断に数えない。#7810）。"""


class Launch(NamedTuple):
    """AI の起動の選び方。`account` は明示したアカウントの名前（None なら登録簿から選ぶ）、`tools` は読み込む Tool、`readable` は閉じ込める作業場所、`env` は AI の環境へ重ねる値。

    `model`・`effort` は工程の定義に重ねた設定（`run.steps.<工程>.model`・`effort`。#6247）で、None なら `claude` の既定。
    `talk` は会話のキー（`talk_form_decide.run_key`・`judge_key`）。None なら会話を続けない呼び出しで、設定を読まずに今の形で呼ぶ（#6564）。
    `prior` は同じ会話のキーの前の呼び出しの記録（`Talked` に時刻 `at` を足したもの。無ければ None）。
    `session` は続ける会話が起動に渡す会話（None なら起動ごとに決める）。続ける会話の口だけが入れる（#6565）。
    `schema` は回答の形の名前。`call_talk` が入れ、回答の形を縛れないセクレタリーが確かめに使う（#6566）。
    `allowed` は読み込む Tool のうち許す指定で、None なら `tools` のすべてを許す（`claude.ClaudeCall`。#7674）。
    `is_bare` は、AI の認証と起動に必要な名前のほかの環境変数を渡さない（`call_without_tools`。#7643）。
    `arm` は A/B テストの群（`ab_decide`）か、並べて解かせる形（`queue.judge_compare`）。設定が `ab`・`compare` のときだけ、この形で呼ぶ（#6567・#7567）。"""

    account: Optional[str]
    tools: str
    readable: tuple[Path, ...] = ()
    env: Optional[Mapping[str, str]] = None
    model: Optional[str] = None
    effort: Optional[str] = None
    talk: Optional[str] = None
    prior: Optional[Mapping[str, Any]] = None
    session: Optional[claude.Session] = None
    schema: Optional[str] = None
    arm: Optional[str] = None
    is_bare: bool = False
    allowed: Optional[str] = None


class Talked(NamedTuple):
    """会話のキーを持つ呼び出し 1 回の記録: 会話のキー・呼んだ形・会話の ID（会話を残さない形では None）・今の形から替えた理由。

    `reset` は前の会話を続けずに新しく始めた理由（`talk_form_decide` の `SETTING` など）、`transcript` は会話の記録のファイルの絶対パス、
    `total` は会話の始まりからの使用量の累計（`spend.session_total`）。会話を残さない形では None（#6565）。
    `arm` は A/B テストの群。設定が `ab` でなければ None（#6567）。"""

    key: str
    form: str
    session: Optional[str]
    fallback: Optional[str] = None
    reset: Optional[str] = None
    transcript: Optional[str] = None
    total: Optional[dict[str, Any]] = None
    arm: Optional[str] = None


class Called(NamedTuple):
    """呼び出し 1 回の結果: 回答・使用量・起動したアカウント（登録簿から選ばなければ None）・会話の記録（会話のキーが無ければ None）。"""

    answer: dict[str, Any]
    spent: Spend
    account: Optional[str]
    talk: Optional[Talked]


class Reached(NamedTuple):
    """形ごとの呼び出しの結果: AI の回答・すべての起動の使用量・起動したアカウント・会話の ID（会話を残さない形では None）。

    `reset`・`transcript`・`total` は `Talked` の同じ名前の値（#6565）。`form`・`fallback` は、呼ぶ途中で今の形に戻したときの
    形と理由（戻さなければ None。#6566）。"""

    reply: claude.ClaudeReply
    spent: Spend
    account: Optional[str]
    session: Optional[str]
    reset: Optional[str] = None
    transcript: Optional[str] = None
    total: Optional[dict[str, Any]] = None
    form: Optional[str] = None
    fallback: Optional[str] = None


class _Usable(NamedTuple):
    """使える起動先で呼んだ結果: 回答・すべての起動の使用量・起動したアカウント・最後の起動の環境へ重ねた値（起動先の選び）。"""

    reply: claude.ClaudeReply
    spent: Spend
    account: Optional[str]
    overlay: Mapping[str, Optional[str]]


class TalkCaller(Protocol):
    """呼ぶ形ごとの口。起動の中身 `call` と指示・作業場所・時間の上限・起動の選び方を受けて AI を呼ぶ。回答の形は確かめない。"""

    def __call__(self, call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: Launch) -> Reached: ...


def call_fresh(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: Launch) -> Reached:
    """今の形（`fresh`）: 呼び出しのたびに新しい `claude -p` を起動する。会話の記録は残さないので、会話の ID は返さない。

    前の呼び出しが続ける会話なら、設定を戻したので、その会話はここで終わる（`reset` が `setting`。#6565）。"""
    reply, spent, used, _ = _call_usable(call, prompt, cwd, seconds, launch)
    return Reached(reply, spent, used, None, talk_form_decide.carry(talk_form_decide.FRESH, launch.prior).reset)


def call_resume(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: Launch) -> Reached:
    """続ける会話（`resume`）: 前の呼び出しの会話を `claude -p --resume` で続ける。区切り（`talk_form_decide.carry`）に当たれば新しく始める。

    続けようとした会話を、起動したアカウントで読めなければ（替え先のアカウントが別の保存先を見ているなど）、新しい会話でもう一度呼び、
    理由を `account` にする（#6565）。続けた会話が文脈の上限を超えて失敗したら（`claude.PROMPT_TOO_LONG`）、新しい会話でもう一度呼び、
    理由を `context` にする（#6917）。使用量は、続けた会話の累計から前の呼び出しまでの累計を引いた、この呼び出しの分にする。"""
    prior = launch.prior
    bounds = (limits.seconds(RESUME_LIMIT), int(limits.value(RESUME_LIMIT, "count")))
    path, tail = talks.transcript_of(prior), int(limits.value(secretary.TAIL_LIMIT, "count"))
    context = None if path is None else observe.context_tokens(path, tail)
    overflowed = path is not None and observe.prompt_too_long(path, tail)
    carried = talk_form_decide.carry(talk_form_decide.RESUME, prior, _idle(prior), context, bounds, overflowed)
    reached = _call_kept(call, prompt, cwd, seconds, launch, carried)
    reason = None if carried.session is None else _restart(reached.reply)
    if reason is None:
        return reached
    again = _call_kept(call, prompt, cwd, seconds, launch, talk_form_decide.Carry(None, reason))
    return again._replace(spent=reached.spent + again.spent)


def _call_kept(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: Launch, carried: talk_form_decide.Carry) -> Reached:
    """続ける会話の 1 回: `carried` の会話を続けるか新しく始めて AI を呼び、会話の記録のファイルと使用量の累計を添えて返す。"""
    session = claude.Session(carried.session or str(uuid.uuid4()), carried.session is not None)
    reply, spent, used, overlay = _call_usable(call, prompt, cwd, seconds, launch._replace(session=session))
    sid = reply.session_id or session.id  # 替え先で実行し直した新しい会話は ID が替わる（`claude.retry_session_id`）
    transcript = observe.transcript_path(child_process_env({**({} if launch.env is None else launch.env), **overlay}), cwd.resolve(), sid)
    before = launch.prior.get("total") if carried.session and launch.prior else None
    return Reached(reply, since(spent, before), used, sid, carried.reset, str(transcript), session_total(reply))


def _restart(reply: claude.ClaudeReply) -> Optional[str]:
    """続けた会話の回答 `reply` から、新しい会話でもう一度呼ぶ理由。会話を読めない `account`・文脈の上限を超えた `context`。どちらでもなければ None。"""
    if claude.conversation_missing(reply.raw, reply.raw):
        return talk_form_decide.ACCOUNT
    if not reply.ok and claude.PROMPT_TOO_LONG in reply.raw:
        return talk_form_decide.CONTEXT
    return None


def _idle(prior: Optional[Mapping[str, Any]]) -> float:
    """前の呼び出し `prior` の終わり（記録の時刻）から今までの秒。時刻を読めなければ無限（新しく始める）。"""
    at = parse_time(prior.get("at")) if prior else None
    return float("inf") if at is None else (datetime.now(timezone.utc) - at).total_seconds()


def call_secretary(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: Launch) -> Reached:
    """セクレタリー（`secretary`）: 会話のキーの tmux に常駐する対話の Claude に指示を渡し、指示 ID の回答を受ける（#6566）。

    同じ会話のキーで落ちた回数が上限に達した・中継を起動できなければ、この呼び出しを今の形で呼び、理由を `fallback` に残す。
    時間の上限までに回答しなければ一時的な失敗（`Failed` の `transient`）にする。"""
    if launch.talk is None or launch.schema is None:
        raise ValueError("セクレタリーは会話のキーと回答の形を持つ呼び出しだけを受ける")
    seat, began = secretary.SEAT(child_process_env(launch.env)), datetime.now(timezone.utc)
    try:
        asked = secretary.Secretary(seat, places.main_dir(cwd), launch.talk).ask(call, prompt, cwd, seconds, launch.schema)
    except secretary.Unanswered as exc:
        kind = Failed if exc.received else Unreceived
        raise kind(exc.reason, transient=exc.transient) from exc
    if asked.answer is None:
        fresh = call_fresh(call, prompt, cwd, seconds, launch)
        return fresh._replace(form=talk_form_decide.FRESH, fallback=asked.fallback)
    if asked.transcript is not None:
        skill_reads.keep_reads([Path(asked.transcript)], began, cwd)
    reply = claude.ClaudeReply(True, asked.answer, json.dumps(asked.answer, ensure_ascii=False), asked.spent.usd, launched=True)
    return Reached(reply, asked.spent, asked.account, asked.session, asked.reset, asked.transcript)


# 形 → その形の口（`talk_form_decide.FORMS` と同じ形を持つ）
CALLERS: Mapping[str, TalkCaller] = {
    talk_form_decide.FRESH: call_fresh,
    talk_form_decide.RESUME: call_resume,
    talk_form_decide.SECRETARY: call_secretary,
}


def call_ai(prompt: str, cwd: Path, seconds: float, schema_name: str, launch: Launch) -> tuple[dict[str, Any], Spend, Optional[str]]:
    """AI を 1 回呼び、回答・使用量・起動したアカウント（登録簿から選ばなければ None）を返す。"""
    called = call_talk(prompt, cwd, seconds, schema_name, launch)
    return called.answer, called.spent, called.account


def call_talk(prompt: str, cwd: Path, seconds: float, schema_name: str, launch: Launch) -> Called:
    """AI を 1 回、会話のキーと設定で決めた形で呼び、回答・使用量・起動したアカウント・会話の記録を返す。

    管理先が Redmine なら、指示の末尾にチケットの番号の書き方の決まりを足す（#7150）。回答が無い・決まった形でなければ、どの形でも `Failed`。"""
    schema = dict(contracts.load_schema(schema_name))
    call = claude.ClaudeCall(
        system=_system(launch.tools),
        permission=claude.Permission.TOOLS,
        tools=launch.tools,
        allowed=launch.allowed,
        json_schema=schema,
        readable=launch.readable,
        model=launch.model,
        effort=launch.effort,
        settings=_test_gate(launch.tools) if launch.allowed is None else None,  # この hook は包んだコマンドを許すので、絞りを抜ける
    )
    form = _talk_form(launch, cwd, call)
    got = CALLERS[form.form](call, prompt + tracker.writing_rule(cwd), cwd, seconds, launch._replace(schema=schema_name))
    reply, spent, used = got.reply, got.spent, got.account
    _require_answer(reply, schema_name, spent, used)
    ai_samples.keep_sample(cwd, schema_name, prompt, reply.answer)
    talked = None
    if launch.talk is not None:
        talked = Talked(
            launch.talk, got.form or form.form, got.session, got.fallback or form.fallback, got.reset, got.transcript, got.total, form.arm
        )
    return Called(reply.answer, spent, used, talked)


def _require_answer(reply: claude.ClaudeReply, schema_name: str, spent: Spend, used: Optional[str]) -> None:
    """回答が無いか、形 `schema_name` に合わなければ `Failed`。"""
    if not reply.ok:
        kinds = {claude.Failure.TIMEOUT: TimedOut, claude.Failure.USAGE_LIMIT: UsageLimited}
        kind = kinds[reply.failure] if reply.failure in kinds else Failed
        failed = kind(f"AI の呼び出しに失敗した: {reply.error}", spent=spent, account=used)
        failed.outage = outage.AI if reply.unreached else None
        raise failed
    if contracts.schema_errors(reply.answer, schema_name):
        raise Failed(f"AI の回答が決まった形でない: {reply.raw[-500:]}", spent=spent, account=used)


def call_without_tools(
    system: str, prompt: str, seconds: float, schema_name: str, account: Optional[str] = None, model: Optional[str] = None
) -> tuple[dict[str, Any], Spend, Optional[str]]:
    """信用できない文を読ませる AI を 1 回呼び、回答・使用量・起動したアカウントを返す（#7643）。

    Tool・設定・MCP・Skill・プロジェクトの指示を渡さず、空の一時ディレクトリで起動し、会話を残さない。環境変数は AI の認証と起動に
    必要な名前だけを渡す。文に騙されても、できるのは決まった形の回答を返すことだけである。`model` を省けば `claude` の既定のモデルで呼ぶ。"""
    schema = dict(contracts.load_schema(schema_name))
    call = claude.ClaudeCall(system=system, permission=claude.Permission.JUDGE, json_schema=schema, model=model)
    with tempfile.TemporaryDirectory(prefix="ndf-check-") as empty:
        got = _call_usable(call, prompt, Path(empty), seconds, Launch(account, "", is_bare=True))
    _require_answer(got.reply, schema_name, got.spent, got.account)
    return got.reply.answer, got.spent, got.account


def _hidden_env(environ: Mapping[str, str]) -> dict[str, Optional[str]]:
    """`environ` のうち、AI の認証と起動に必要でない名前を外す重ね方（値はすべて None）。"""
    login = frozenset(reg.metered_checked())
    in_cloud = any(reg.provider_on(environ.get(name)) for name in facts.ids("env", provider=True))
    kept = {row["id"] for row in facts.rows("env") if _is_ai_env(row, login, in_cloud)} | _OS_ENV
    return {name: None for name in environ if name not in kept}


def _is_ai_env(row: Mapping[str, Any], login: frozenset[str], in_cloud: bool) -> bool:
    """事実の表 `env` の行が、AI の認証（`login`）か起動に使う名前か。秘密は AI の認証のものだけを残す。"""
    if row.get("keeper") in _CLOUD_KEEPERS:
        return in_cloud
    return row["id"] in login or (not row["secret"] and row["id"].startswith(_SETTING_PREFIXES))


def _talk_form(launch: Launch, cwd: Path, call: claude.ClaudeCall) -> talk_form_decide.Form:
    """会話のキー（`launch.talk`）の呼び出しを呼ぶ形。キーが無ければ設定を読まない。設定の形が違えば `settings.SettingsError`。

    呼ぶ形がセクレタリーなら、使えるか（tmux と中継・信頼・アカウント・落ちた回数）を確かめて渡す（#6566）。
    設定が `ab`・`compare` なら、渡された形（`launch.arm`）で呼ぶ（#6567・#7567）。"""
    key = launch.talk
    if key is None:
        return talk_form_decide.decide(talk_form_decide.FRESH, None)
    main = places.main_dir(cwd)
    setting = settings.Settings(main, main, os.environ).resolve(talk_form_decide.setting_key(key)).value
    if talk_form_decide.chosen_form(setting, launch.arm) != talk_form_decide.SECRETARY:
        return talk_form_decide.decide(setting, key, arm=launch.arm)
    ready = secretary.usable_facts(key, cwd, call, launch.account, child_process_env(launch.env))
    return talk_form_decide.decide(setting, key, ready, launch.arm)


def _uses_bash(tools: str) -> bool:
    return bash_gate.TOOL in tools.split(",")


def _output_limit() -> int:
    return int(limits.value(OUTPUT_LIMIT, "count"))


def _system(tools: str) -> str:
    """AI の役割とファイルの読み方の指示。Bash を許す起動には、1 回の出力の上限も書く（#7196）。"""
    capped = f"Bash の 1 回の出力が {_output_limit()} 文字を超えると、会話には先頭だけが入るので、超えないように分けて読みます。"
    return SYSTEM + READING + (capped if _uses_bash(tools) else "")


def _output_env(tools: str) -> dict[str, str]:
    """Bash を許す起動の環境へ重ねる、1 回の出力の上限（#7196）。Bash を許さなければ空。"""
    return {OUTPUT_ENV: str(_output_limit())} if _uses_bash(tools) else {}


def _test_gate(tools: str) -> Optional[dict[str, Any]]:
    """Bash を許す起動に渡す、テストをスロットに入れる Bash の前の hook の設定（#6374）。Bash を許さなければ None。"""
    if not _uses_bash(tools):
        return None
    return bash_gate.settings(identity.ROOT / "bin" / result.ENTRY)


def _call_usable(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: Launch) -> _Usable:
    """使える起動先に当たるまで、起動先を選び直して AI を呼ぶ。回答・すべての起動の使用量・起動したアカウント・最後の起動の選びを返す。"""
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
        if picked is None or not _tries_next(environ, picked, reply):
            return _Usable(reply, lost + spent + _guess(reply, metered), used, picked.env if picked else {})
        if picked.key:
            lost += spent
        else:
            stop = account.limited(environ, used or picked.name)
            skip.add(used or picked.name)
        skip.add(picked.name)


def _tries_next(environ: Mapping[str, str], picked: account.Chosen, reply: claude.ClaudeReply) -> bool:
    """起動先 `picked` が使えなかったので、別の起動先を試すか。API キーなら、呼び出しの後始末（費用の記録）もする。"""
    if not picked.key:
        return reply.failure is claude.Failure.USAGE_LIMIT
    # 接続できないのはキーのせいでないので、別の起動先を試さない（#7640）
    return account.settle_key(environ, picked.key, reply) and not reply.unreached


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
    given = _hidden_env(os.environ) if launch.is_bare else {} if launch.env is None else launch.env
    env: dict[str, Optional[str]] = {**given, **children.scratch_env(), **_output_env(launch.tools)}
    if picked is not None:
        env.update(picked.env)
    store = reg.store_dir(reg.with_shared(os.environ))
    # 新しい組で起動して組を Issue ごとに記録し、ndf run が止まる・落ちた後に残った AI を止められるようにする（#5882）
    # 子のテストがスロットを待った秒は、時間の上限に数えない（#6374）
    with account_budget.holding_key(store, picked.key) if picked and picked.key else nullcontext(), children.launches() as started:
        with slot_waits.call_marks() as (wait_env, paused), _talk_kept(call, env, cwd, paused, launch.session) as (kept, beat):
            env.update(wait_env)
            options = claude.LaunchOptions(env=env, chosen=picked is not None, started=started, beat=beat, paused=paused)
            return claude.call_claude(claude.claude_args(kept), prompt, seconds, cwd, options)


@contextmanager
def _talk_kept(
    call: claude.ClaudeCall,
    env: Mapping[str, Optional[str]],
    cwd: Path,
    paused: Optional[Callable[[], float]] = None,
    own: Optional[claude.Session] = None,
) -> Iterator[tuple[claude.ClaudeCall, Optional[claude.Beat]]]:
    """工程の動きを見張る間だけ、子に新しい会話の ID を渡して会話の記録を残させ、その伸びを読む処理（`_talk_beat`）を返す。

    会話を残さない起動（`--no-session-persistence`）では記録が書かれず、動いている子を止まりと誤った（#6262）。
    残した記録は、子が終わったら消す（替え先で実行し直した起動の記録も）。見張りの外（`ndf supervisor` の判断など）は起動を変えず、読む処理は None。
    どちらの記録からも、読まれた Skill の名前だけを残す（`skill_reads`。#8193）。
    続ける会話の会話 `own` は、その会話で起動し、記録を消さない（片付けが消す）。同じ呼び出しの前の起動が会話を作っていれば、続けて起動する（#6565）。"""
    if own is None and not pulse.watched():
        yield call, _talk_beat(env, cwd, paused)
        return
    began, session = datetime.now(timezone.utc), own or claude.Session(str(uuid.uuid4()), False)
    kept = [observe.transcript_path(child_process_env(env), cwd.resolve(), i) for i in (session.id, claude.retry_session_id(session.id))]
    if own is not None:
        session = own._replace(resume=own.resume or kept[0].is_file())
    try:
        yield replace(call, session=session), _talk_beat(env, cwd, paused)
    finally:
        skill_reads.keep_reads(kept, began, cwd)
        for talk in kept if own is None else ():  # 替え先で実行し直した起動の記録も消す（#6474）
            talks.drop_transcript(talk)


def _talk_beat(env: Mapping[str, Optional[str]], cwd: Path, paused: Optional[Callable[[], float]] = None) -> Optional[claude.Beat]:
    """子の回答を待つ間に、子の会話の記録の大きさと、子のテストがスロットを待った秒を読んで `pulse` へ渡す処理
    （伸びていれば動いている。#6211。テストのスロットの待機の間も止まりと誤らない。#6374）。
    子のテストがスロットの下で流れている間は、会話の記録も CPU 時間も伸びないことがあるので、流れていると最後に見た時刻も渡す（#8087）。

    `ndf run` の工程の外（`ndf supervisor` の判断など）では None。"""
    if not pulse.watched():
        return None
    folder = observe.transcripts_dir(child_process_env(env), cwd.resolve())
    waited = (lambda: 0) if paused is None else (lambda: int(paused()))
    tested = 0.0  # 流れているテストを最後に見た時刻。テストが終わるか落ちた後は変わらず、動きに数えない

    def look() -> None:
        nonlocal tested
        if slot_waits.is_testing():
            tested = pulse.clock()
        pulse.seen(("ai", *_activity(folder, cwd), waited(), tested))

    return claude.Beat(limits.value(pulse.LIMIT, "interval"), look)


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
