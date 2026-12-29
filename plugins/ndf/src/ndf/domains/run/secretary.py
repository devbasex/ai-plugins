"""セクレタリー（設定 `run.talk`・`queue.judge_talk` の `secretary`）: 会話のキーごとに tmux に常駐する対話の Claude に、
指示をファイルで 1 つずつ渡し、回答を指示 ID のファイルで受ける（#6566。設計は docs/ndf/detail/secretary.md の「セクレタリー」）。

- 中継の名前は `secretary-run-<リポジトリ>-<番号>`・`secretary-judge-<リポジトリ>`、役は `secretary` にする（`talk_form_decide.relay_name`）。
  オーガナイザーの名前（`session`）・引継ぎ文書・窓口の役は持たない
- 起動の引数は今の `claude -p` の起動から `-p` と出力の形と回答の形を外し、許す Tool に `Agent` だけを足す。許す一覧の外は尋ねずに断る
  （`dontAsk`）。`bypassPermissions` は使わない。番の終わりは Stop の hook が `turns.jsonl` へ 1 行足して知らせる
- 指示 ID は `<会話のキー>:<回>`。本文は `requests/<ID>.md` に置き、tmux には読む 1 行だけを打つ。回答は `answers/<ID>.json` だけを読む
  （ほかの ID の回答は読まない）。前の指示の番が終わるまで次を送らない
- 指示の途中で子が替わった（落ちた・切り替わった）ら、前の子のプロセスグループを止めてから同じ指示 ID で送り直す。回答のファイルが
  既にあれば送り直さない。落ちた回数は会話のキーごとに数え、上限（`talk_form_decide.CRASH_LIMIT`）で今の形に戻す
- 使用量は、指示を送ってから番が終わるまでの会話の記録の `usage` を足す。額は単価の表が無いので見込み（`account_budget.call_usd`）で数える
- Issue の実行が終わったら `close` が中継を止め、引継ぎ文書を `done/` へ移す

保存先はメインディレクトリの `.ndf/run/talks/<会話の ID>/`（指示・回答・番の終わり）と `.ndf/run/talks/secretary/<中継の名前>.json`（状態）。
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol, Union

from ndf import contracts, process_group
from ndf.adapters import claude
from ndf.adapters.training_cache import CLAUDE_STATE
from ndf.core import places
from ndf.core.converge.participants import READ_TOOLS
from ndf.core.json_files import read_json, write_json
from ndf.contracts import limits
from ndf.domains.records import jsonl, usage
from ndf.domains.records.usage_decide import Usage
from ndf.domains.relay import account_budget, account_sync, hub, registry
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import cli as relay_cli
from ndf.domains.run import account, talk_form_decide
from ndf.domains.run.spend import Spend

# 中継の役（`ndf relay spawn --role`）
ROLE = "secretary"
# 新しいセグメントの最初の番を待つ上限の秒と、番の終わりを見る間隔
LIMIT = talk_form_decide.SECRETARY_LIMIT
# `ndf-run` の下の、会話ごとの指示と回答の保存先と、中継の名前ごとの状態の保存先
TALKS, STATES = "talks", "secretary"
REQUESTS, ANSWERS, TURNS = "requests", "answers", "turns.jsonl"
# `.claude.json` の、フォルダごとの記録（信頼したか）の項目
PROJECTS = account_sync.SHARED_KEYS[0]
# 番の終わり: Stop の hook が行を足した・子が替わった（落ちた・切り替わった）・時間の上限を過ぎた
STOPPED, LOST, TIMEOUT = "stopped", "lost", "timeout"

ANSWER_NOTE = "\n\n---\n回答は `{answer}` に、回答の形 `{schema}` の JSON で書く。ほかのファイルへ回答を書かない。"
LINE = "指示 {id}: {request} を読んで従う。{note}"
RESUMED = "前の会話がこの指示の途中で切れた。作業場所の今の状態（git status と差分）を確かめてから続ける。"
FIX = "回答のファイルが無いか、回答の形に合わない。同じ指示の回答を、決まった形で書き直す。"


class Seat(Protocol):
    """中継と tmux の操作（テストで差し替える）。"""

    def spawn(self, name: str, cwd: Path, args: Sequence[str]) -> Optional[str]: ...  # 起動できなければ理由

    def stop(self, name: str) -> None: ...

    def state(self, name: str) -> Optional[Mapping[str, Any]]: ...  # 中継の状態（`wrapper.json`）。無ければ None

    def send(self, name: str, line: str) -> bool: ...

    def interrupt(self, name: str) -> None: ...


class RelaySeat:
    """中継のリレーハブと、中継の tmux のソケットで操作する。"""

    def __init__(self, environ: Mapping[str, str]):
        self.ctx = relay_cli.hub_context(environ)

    def spawn(self, name: str, cwd: Path, args: Sequence[str]) -> Optional[str]:
        got = hub.submit(self.ctx, {"kind": hub.HELD_SPAWN, "name": name, "cwd": str(cwd), "role": ROLE, "args": list(args)})
        return None if got.ok else got.summary

    def stop(self, name: str) -> None:
        hub.submit(self.ctx, {"kind": "stop", "name": name})

    def state(self, name: str) -> Optional[Mapping[str, Any]]:
        try:
            return registry.read_state(registry.wrapper_dir(self.ctx.state_dir, name))
        except registry.RegistryError:  # noqa: NDF401 ファイル: 書きかけの状態は、まだ無いのと同じに次の回で読み直す
            return None

    def send(self, name: str, line: str) -> bool:
        return self.ctx.tmux.send(name, line).ok

    def interrupt(self, name: str) -> None:
        self.ctx.tmux.press(name, "Escape")


# 中継を操作する口を作る（テストで差し替える）
SEAT: Callable[[Mapping[str, str]], Seat] = RelaySeat


@dataclass
class State:
    """セクレタリーの状態: 会話のキー・会話の ID・作業場所・送った指示の数・落ちた回数・動いているか・最後に見たセグメントの番号・
    最後に指示を送ったときの番の終わりの数。"""

    key: str = ""
    session: Optional[str] = None
    cwd: Optional[str] = None
    sent: int = 0
    crashes: int = 0
    running: bool = False
    section: Optional[int] = None
    turns: int = 0


class Asked(NamedTuple):
    """指示 1 つの結果: 回答（None なら今の形で呼び直す）・使用量・起動したアカウント・会話の ID・会話の記録・今の形に戻した理由。"""

    answer: Optional[dict[str, Any]]
    spent: Spend
    account: Optional[str]
    session: Optional[str]
    transcript: Optional[str] = None
    fallback: Optional[str] = None


class Unanswered(Exception):
    """セクレタリーから回答を受けられなかった。`transient` は時間の上限で打ち切った（一時的な失敗）か。"""

    def __init__(self, reason: str, transient: bool = False):
        super().__init__(reason)
        self.reason, self.transient = reason, transient


def request_id(key: str, n: int) -> str:
    """指示 ID（`<会話のキー>:<回>`）。"""
    return f"{key}:{n}"


def file_stem(rid: str) -> str:
    """指示 ID のファイル名（ファイル名に使えない文字は `_`）。"""
    return re.sub(r"[^A-Za-z0-9._-]", "_", rid)


def talk_dir(main: Path, session: str) -> Path:
    """会話 `session` の指示・回答・番の終わりの保存先。"""
    return places.resolve("ndf-run", main) / TALKS / session


def state_path(main: Path, name: str) -> Path:
    """中継 `name` のセクレタリーの状態の保存先。"""
    return _state_file(places.resolve("ndf-run", main), name)


def _state_file(run: Path, name: str) -> Path:
    return run / TALKS / STATES / f"{name}.json"


def load_state(main: Path, name: str) -> State:
    """中継 `name` のセクレタリーの状態。無い・読めなければ起動していない状態。"""
    return _state_at(state_path(main, name))


def _state_at(path: Path) -> State:
    found = read_json(path)
    known = {f.name for f in fields(State)}
    return State() if found is None else State(**{k: v for k, v in found.items() if k in known})


def launch_args(call: claude.ClaudeCall, session: str, turns: Path) -> list[str]:
    """セクレタリーの `claude` の引数（実行ファイルを除く）。今の `claude -p` の起動から `-p` と出力の形と回答の形を外し、
    許す Tool に `Agent` を足し、許す一覧の外を尋ねずに断る権限のモードにし、番の終わりを `turns` へ書く Stop の hook を足す。
    読むだけの Tool（`READ_TOOLS`）の呼び出しには、回答を受けるために `Write` を足し、書いてよい所を `turns` の隣の回答の保存先に限る。

    最小構成で Tool を許す起動（`Permission.TOOLS`）だけを引き継ぐ。ほかの権限では `ValueError`。"""
    if call.tools is None:
        raise ValueError(f"セクレタリーは Tool を許す起動だけを引き継ぐ（権限 {call.permission}）")
    tools = call.tools if "Agent" in call.tools.split(",") else f"{call.tools},Agent"
    made = replace(call, tools=tools, json_schema=None, session=claude.Session(session, False), settings=_with_stop(call.settings, turns))
    argv = claude.claude_args(made, base=())[len(claude.PRINT_JSON) :]
    argv[argv.index(claude.DONT_ASK[0]) + 1] = claude.DONT_ASK[1]
    if call.tools == READ_TOOLS:  # 読むだけの呼び出し（判断）は、回答のファイルの保存先にだけ書ける（#7567）
        argv[argv.index("--tools") + 1] += ",Write"
        argv[argv.index("--allowed-tools") + 1] += f",Edit(/{turns.parent / ANSWERS}/**)"
    return argv


def _with_stop(settings: Optional[Mapping[str, Any]], turns: Path) -> dict[str, Any]:
    """`--settings` の設定 `settings`（None なら無い）に、番の終わりを `turns` へ 1 行足す Stop の hook を重ねる。"""
    src = Path(__file__).resolve().parents[3]
    code = f"import sys; sys.path.insert(0, {str(src)!r}); from ndf.domains.run import secretary; secretary.stop_hook({str(turns)!r})"
    hook = {"hooks": [{"type": "command", "command": f"{shlex.quote(sys.executable)} -I -c {shlex.quote(code)}"}]}
    got = {} if settings is None else dict(settings)
    hooks = dict(got["hooks"]) if "hooks" in got else {}
    hooks["Stop"] = [*(hooks["Stop"] if "Stop" in hooks else []), hook]
    return {**got, "hooks": hooks}


def stop_hook(turns: str) -> None:
    """Stop の hook: 標準入力の hook の入力から、番の終わりの時刻と会話の ID を `turns` へ 1 行足す。"""
    try:
        payload = json.load(sys.stdin)
    except ValueError:  # 読めない入力でも番の終わりは知らせる
        payload = None
    session = payload.get("session_id") if isinstance(payload, dict) else None
    Path(turns).parent.mkdir(parents=True, exist_ok=True)
    with open(turns, "a", encoding="utf-8") as out:
        out.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "session": session}, ensure_ascii=False) + "\n")


def usable_facts(key: str, cwd: Path, call: claude.ClaudeCall, wanted: Optional[str], environ: Mapping[str, str]) -> talk_form_decide.Ready:
    """会話のキー `key` でセクレタリーを使えるかの事実（tmux と中継・信頼・アカウント・落ちた回数）。"""
    tmux = environ["NDF_RELAY_TMUX"] if environ.get("NDF_RELAY_TMUX") else "tmux"
    relay = not environ.get("CI") and shutil.which(tmux) is not None
    main = places.main_dir(cwd)
    picked = account.pick_account(environ, cwd, claude.claude_args(call), wanted)
    if isinstance(picked, account.Chosen):
        subscription, seen = picked.key is None, {**environ, **{k: v for k, v in picked.env.items() if v is not None}}
    else:
        subscription, seen = picked is None and reg.metered_kind(environ) is None, dict(environ)
    crashes = load_state(main, talk_form_decide.relay_name(key)).crashes
    return talk_form_decide.Ready(relay, trusted(seen, main), subscription, crashes)


def trusted(environ: Mapping[str, str], main: Path) -> bool:
    """対話の Claude がリポジトリ `main`（かその上のフォルダ）を信頼しているか（「Trust this repository?」で信頼すると決めたか）。
    読めなければ信頼していないと扱う。信頼は書き込まない。"""
    conf, home = environ.get("CLAUDE_CONFIG_DIR"), environ.get("HOME")
    path = Path(conf) / CLAUDE_STATE if conf else (Path(home) if home else Path.home()) / CLAUDE_STATE
    found = read_json(path)
    projects = found.get(PROJECTS) if found is not None else None
    if not isinstance(projects, dict):
        return False
    folders = [str(f) for f in (main, *main.parents)]
    return any(isinstance(projects.get(f), dict) and projects[f].get("hasTrustDialogAccepted") is True for f in folders)


class Secretary:
    """会話のキー `key` のセクレタリー 1 つ。`seat` は中継の操作、`clock`・`sleep` は時間の読み書き（テストで差し替える）。"""

    def __init__(
        self,
        seat: Seat,
        main: Path,
        key: str,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.seat, self.main, self.key = seat, main, key
        self.name = talk_form_decide.relay_name(key)
        self.clock, self.sleep = clock, sleep
        self.interval = limits.value(LIMIT, "interval")

    def ask(self, call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, schema: str) -> Asked:
        """指示 `prompt` を送り、回答の形 `schema` の回答を受ける。落ちた回数が上限に達したら回答を None にして返す。"""
        deadline = self.clock() + seconds
        state = self._started(call, cwd)
        if isinstance(state, Asked):
            return state
        session = str(state.session)
        state.sent += 1
        rid = request_id(self.key, state.sent)
        folder = talk_dir(self.main, session)
        request = folder / REQUESTS / f"{file_stem(rid)}.md"
        answer = folder / ANSWERS / f"{file_stem(rid)}.json"
        request.parent.mkdir(parents=True, exist_ok=True)
        answer.parent.mkdir(parents=True, exist_ok=True)
        request.write_text(prompt + ANSWER_NOTE.format(answer=answer, schema=schema), encoding="utf-8")
        self._save(state)
        began = datetime.now(timezone.utc)
        note, fixed = "", False
        while True:
            child = self._settled(state, folder / TURNS, deadline)
            mark = state.turns = _turn_count(folder / TURNS)
            self.seat.send(self.name, LINE.format(id=rid, request=request, note=note))
            end = self._turn(folder / TURNS, mark, child, deadline)
            got = _answer_in(answer, schema)
            if got is not None:
                return self._done(got, began, session)
            if end == TIMEOUT:
                self._interrupt(child)
                raise Unanswered(f"セクレタリー {self.name} が {seconds:g} 秒で指示 {rid} に回答しなかった", transient=True)
            if end == STOPPED and not fixed:
                note, fixed = FIX, True
                continue
            if end == STOPPED:
                raise Unanswered(f"セクレタリー {self.name} の指示 {rid} の回答が無いか、回答の形 {schema} に合わない")
            # 指示の途中で子が替わった: 前の子のプロセスグループを止めてから、同じ指示 ID で送り直す
            process_group.stop_detached_group(child)
            state.crashes += 1
            self._save(state)
            if state.crashes >= talk_form_decide.CRASH_LIMIT:
                return Asked(None, Spend(), None, session, None, talk_form_decide.CRASHED)
            note = RESUMED

    def _started(self, call: claude.ClaudeCall, cwd: Path) -> Union[State, Asked]:
        """動いているセクレタリーの状態。動いていなければ新しい会話で起動する。起動できなければ今の形に戻す結果。"""
        state = load_state(self.main, self.name)
        if state.running and self.seat.state(self.name) is not None:
            return state
        if state.running:  # 中継ごと消えた: 落ちた回に数えて、新しい会話で起動し直す
            state.crashes += 1
            state.running = False
            self._save(state)
            if state.crashes >= talk_form_decide.CRASH_LIMIT:
                return Asked(None, Spend(), None, state.session, None, talk_form_decide.CRASHED)
        session = str(uuid.uuid4())
        folder = talk_dir(self.main, session)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)  # 指示の材料と回答を、所有者だけに読ませる（#7567）
        why = self.seat.spawn(self.name, cwd, launch_args(call, session, folder / TURNS))
        if why is not None:
            return Asked(None, Spend(), None, None, None, talk_form_decide.UNAVAILABLE)
        state = State(self.key, session, str(cwd), crashes=state.crashes, running=True)
        self._save(state)
        return state

    def _settled(self, state: State, turns: Path, deadline: float) -> int:
        """次の指示を送ってよくなるまで待ち、動いている子のプロセスの番号を返す。子が動いていて、前に送った後に始まった
        セグメントなら、前に送った後の番（中継が新しいセグメントに渡した始まりの番）が終わっている（始まりの番が無い
        セグメントのために、待つのは上限の秒まで）。見たセグメントを状態 `state` に書く。"""
        limit = min(deadline, self.clock() + limits.seconds(LIMIT))
        while True:
            seen = self.seat.state(self.name)
            child = seen.get(registry.CHILD_PID) if seen is not None and seen.get("state") == "running" else None
            if seen is not None and isinstance(child, int):
                moved = state.section is not None and seen.get("section") != state.section
                if not moved or self.clock() >= limit or _turn_count(turns) > state.turns:
                    state.section = seen.get("section")
                    self._save(state)
                    return child
            if self.clock() >= deadline:
                raise Unanswered(f"セクレタリー {self.name} が時間の上限までに指示を受けられる状態にならない", transient=True)
            self.sleep(self.interval)

    def _turn(self, turns: Path, mark: int, child: int, deadline: float) -> str:
        """送った指示の番の終わり方: 子が替わった・Stop の行が足された・時間の上限を過ぎた。

        子が替わったのを先に見る。替わった子の始まりの番の Stop を、送った指示の番の終わりと取り違えない。"""
        while True:
            seen = self.seat.state(self.name)
            if seen is None or seen.get(registry.CHILD_PID) != child:
                return LOST
            if _turn_count(turns) > mark:
                return STOPPED
            if self.clock() >= deadline:
                return TIMEOUT
            self.sleep(self.interval)

    def _interrupt(self, child: int) -> None:
        """回答しないセクレタリーに中断（Esc）を送り、子のプロセスグループを止める。"""
        self.seat.interrupt(self.name)
        process_group.stop_detached_group(child)

    def _done(self, answer: dict[str, Any], began: datetime, session: str) -> Asked:
        """回答 `answer` に、指示を送ってから今までの使用量と、起動したアカウント・会話の記録を添える。"""
        seen = self.seat.state(self.name)
        transcript = seen.get("transcript") if seen is not None else None
        tokens = usage.transcript_usage(Path(transcript), began, datetime.now(timezone.utc)) if transcript else None
        guess = account_budget.call_usd()
        spent = Spend(guess, guess, 0.0, tokens) if isinstance(tokens, Usage) else Spend(guess, guess, 0.0, Usage(), 1)
        return Asked(answer, spent, seen.get("account") if seen is not None else None, session, transcript)

    def _save(self, state: State) -> None:
        write_json(state_path(self.main, self.name), asdict(state))


def _turn_count(path: Path) -> int:
    """Stop の hook が足した番の終わりの行の数（読めない行も数える）。"""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:  # noqa: NDF401 ファイル: まだ番が 1 つも終わっていない
        return 0
    rows, broken = jsonl.parse_lines(lines)
    return len(rows) + broken


def _answer_in(path: Path, schema: str) -> Optional[dict[str, Any]]:
    """指示 ID の回答のファイル `path` の回答。無い・JSON でない・回答の形に合わなければ None。"""
    found = read_json(path)
    return found if found is not None and not contracts.schema_errors(found, schema) else None


def close_talk(run: Path, main: Path, key: str, environ: Optional[Mapping[str, str]] = None) -> bool:
    """会話のキー `key` のセクレタリーが動いていれば止め、引継ぎ文書を `done/` へ移す。止めたか。

    `run` は `ndf run` の記録の保存先（`ndf-run`）。動いていなければ、ほかの保存先を求めない。"""
    name = talk_form_decide.relay_name(key)
    path = _state_file(run, name)
    state = _state_at(path)
    if not state.running:
        return False
    SEAT(os.environ if environ is None else environ).stop(name)
    handoff = places.resolve("ndf-handoff", main) / f"{name}.md"
    if handoff.is_file():
        (handoff.parent / "done").mkdir(parents=True, exist_ok=True)
        handoff.replace(handoff.parent / "done" / handoff.name)
    state.running = False
    write_json(path, asdict(state))
    return True
