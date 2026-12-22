"""ラッパーが子の画面と会話の記録から読む事実（#3243・#2595・#3337）。

- 画面の末尾: 利用上限の行（`ndf.adapters.agents.usage_limit`）と、認証の失敗の引き金の行
- 会話の記録（`<CLAUDE_CONFIG_DIR か ~/.claude>/projects/<作業ディレクトリのキー>/<セッション>.jsonl`）の末尾:
  最後の応答の文脈の量（入力・キャッシュの読み・キャッシュの作成の token の和）と、止めてよい時点の事実
  （道具の実行の途中か・応答が終わったか。#3864 の決定 11）。道具の実行中は会話の行の最後が `stop_reason: tool_use` の
  `assistant` の `tool_use` のままで、終わると `user` の `tool_result` が同じ `tool_use_id` で続く。ファイルの最後の行は
  会話の行でないことがある（`last-prompt` など。#4018 の確かめ 3）。認証の失敗は会話の行の最後の API の失敗の記録で確かめる
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, NamedTuple, Optional

from ndf import identity
from ndf.adapters import agents, claude
from ndf.adapters.transcript import SYNTHETIC_MODEL, TIMESTAMP, json_line
from ndf.domains.relay import procinfo, signals

# 認証の失敗の引き金（Claude Code 2.1.330 の端末の実測。#3864 の判断 13）。これだけでは替えず、会話の記録で確かめる。
# API キーの打ち直しの間の `401 invalid x-api-key · retrying …` は当てず、打ち直しが尽きた後の `Invalid API key` を待つ
AUTH_FAILED = re.compile(r"Failed to authenticate|Invalid API key|Login expired|Not logged in", re.IGNORECASE)
# 資格情報そのものの失敗を示す API の失敗の記録の欄（`error`・`apiErrorStatus`。403 の権限の制限は当てない。#3864 の決定 6）
CREDENTIAL_ERROR = "authentication_failed"
CREDENTIAL_STATUS = 401
# 行を替えるカーソルの移動と復帰（`CSI … A/B/E/F/H/d/f`・`\r`）。Claude Code は応答の行を改行でなくこれで描くので、
# 外す前に改行へ置き換える（置き換えないと上限の行が行頭に来ず、`^` で照らす文言に当たらない。#4227）
CURSOR_LINE = re.compile(r"\x1b\[[0-9;]*[ABEFHdf]|\r")
# 右へのカーソルの移動（`CSI … C`）。字の間を空けるのに使うので空白 1 つにする
CURSOR_FORWARD = re.compile(r"\x1b\[[0-9]*C")
# 画面の制御の列（色・カーソル）。文言を探す前に外す
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
# 行頭の字下げと罫線（画面のスロット・応答のマーカー ⎿ など）。利用上限の行は行頭で照らすので外す
LEAD = re.compile(r"^[^\w{]+", re.MULTILINE)
# バックグラウンドの作業の `id` がファイル名に使える形（記録の保存先の外を指すパスを組まない。#4036）
TASK_ID = re.compile(r"[A-Za-z0-9_-]+")
# Bash の Tool のシェルの `cmdline` が持つ目印（`claude` の直接の子の `bash -c source <設定ディレクトリ>/shell-snapshots/snapshot-…`。
# Claude Code 2.1.330 でバックグラウンドの呼び出しも同じ形と実測した。#4036）。設定ディレクトリは既定の `~/.claude` のほか、
# 登録済みアカウントの子では NDF が渡す `CLAUDE_CONFIG_DIR` なので、ディレクトリ名に依存しない
SHELL_SNAPSHOT = "/shell-snapshots/snapshot-"
ENDED = ("end_turn", "stop_sequence")  # 応答が終わった `stop_reason`
USAGE_KEYS = claude.CONTEXT_FIELDS


def plain(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    return ANSI.sub("", CURSOR_FORWARD.sub(" ", CURSOR_LINE.sub("\n", text)))


def limit_line(screen: str) -> Optional[str]:
    return agents.usage_limit(LEAD.sub("", screen))


def auth_failed(screen: str) -> bool:
    return AUTH_FAILED.search(screen) is not None


def _cwd_key(cwd: Path) -> str:
    """Claude Code が記録と出力の保存先に使う、作業ディレクトリのキー。"""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def transcripts_dir(environ: Mapping[str, str], cwd: Path) -> Path:
    """作業ディレクトリ `cwd` で動いた会話の記録を置くディレクトリ。"""
    return identity.claude_config_root(environ) / "projects" / _cwd_key(cwd)


def transcript_path(environ: Mapping[str, str], cwd: Path, session_id: str) -> Path:
    return transcripts_dir(environ, cwd) / f"{session_id}.jsonl"


def subagent_transcript_path(transcript: Path, agent_id: str) -> Optional[Path]:
    """セッションの会話の記録の隣の、バックグラウンドのサブエージェントの会話の記録。`agent_id` がファイル名に使えなければ None。"""
    if not TASK_ID.fullmatch(agent_id):
        return None
    return transcript.with_suffix("") / "subagents" / f"agent-{agent_id}.jsonl"


def live_shells(wrapper_pid: int, children: Optional[Mapping[int, list[int]]]) -> Optional[int]:
    """ラッパーの子の conductor（`_is_conductor`）の子のうち、Bash の Tool のシェルの数。

    `children` は `procinfo.children_map` の返り（None なら None）。conductor が見つからない・conductor の子の起動引数を 1 つでも
    読めなければ None（読む間に終わった子は空の起動引数で、シェルとして数えない）。ラッパーの子の起動引数を読めないことだけでは None にしない。
    """
    if children is None:
        return None
    conductor = next((c for c in _children_of(children, wrapper_pid) if _is_conductor(c)), None)
    if conductor is None:
        return None
    count = 0
    for c in _children_of(children, conductor):
        args = procinfo.args(c)
        if args is None:
            return None
        count += _is_shell(args)
    return count


def _is_conductor(pid: int) -> bool:
    """起動引数の先頭の basename が `claude` か、名前か実行ファイルで claude（`procinfo.is_claude`）なら真（#5138 の決定 1 の OR）。

    起動引数で決まれば名前と実行ファイルは読まない（Linux の読み取りを `cmdline` 1 回に保つ）。
    """
    args = procinfo.args(pid)
    if args is not None and _name(args) == "claude":
        return True
    return procinfo.is_claude(pid)


def _children_of(children: Mapping[int, list[int]], pid: int) -> list[int]:
    return children[pid] if pid in children else []


def _name(args: list[str]) -> str:
    return Path(args[0]).name if args else ""


def _is_shell(args: list[str]) -> bool:
    return _name(args) == "bash" and any(SHELL_SNAPSHOT in a for a in args[1:])


def context_tokens(path: Path, size: int) -> Optional[int]:
    """会話の記録の末尾 `size` バイトから、最後の応答の文脈の量。読めなければ None。

    合成応答（API の失敗の記録。使用量がどれも 0）は応答に数えない。数えると、失敗した呼び出しの文脈の量を 0 と読み違える（#6917）。"""
    if not path.is_file():
        return None
    for row in _rows_backward(path, size):
        total = _usage_total(row)
        if total is not None:
            return total
    return None


def prompt_too_long(path: Path, size: int) -> bool:
    """会話の記録の末尾 `size` バイトで、最後の応答より後に、文脈の上限を超えて失敗した合成応答（`claude.PROMPT_TOO_LONG`）があるか（#6917）。

    記録が無い・読めなければ偽。"""
    if not path.is_file():
        return False
    for row in _rows_backward(path, size):
        if _usage_total(row) is not None:
            return False
        if _synthetic(row) and claude.PROMPT_TOO_LONG in json.dumps(row["message"].get("content"), ensure_ascii=False):
            return True
    return False


def _rows_backward(path: Path, size: int) -> Iterator[dict[str, Any]]:
    """会話の記録の末尾 `size` バイトの JSON の object の行を、新しい順に。末尾で切れた行は飛ばす。"""
    for line in reversed(agents.tail(path, size).splitlines()):
        row = json_line(line)  # 末尾で切れた行は目印（object でない）になり、数えない
        if isinstance(row, dict):
            yield row


def _synthetic(row: Mapping[str, Any]) -> bool:
    message = row.get("message")
    return isinstance(message, dict) and message.get("model") == SYNTHETIC_MODEL


def _usage_total(row: Mapping[str, Any]) -> Optional[int]:
    """応答の行の文脈の量。使用量を持たない行と合成応答は None。"""
    message = row.get("message")
    usage = message.get("usage") if isinstance(message, dict) else None
    if not isinstance(usage, dict) or _synthetic(row):
        return None
    return sum(int(usage[k]) for k in USAGE_KEYS if isinstance(usage.get(k), int))


class _Unsure(ValueError):
    """止めてよい時点を確定できない（記録を読めない・完全な行が壊れている・会話の記録の形が違う）。"""


def _lines_backward(path: Path, size: int) -> Iterator[str]:
    """末尾 `size` バイトの完全な行を新しい順に。行の境は JSONL の改行で決め、範囲の端で切れた行だけを飛ばす。

    範囲の始まりがファイルの先頭でなければ最初の行は切れている。改行で終わらない最後の行は書きかけである。
    読めなければ `_Unsure`（無いファイルは呼ぶ側が先に調べる）。
    """
    try:
        with open(path, "rb") as fh:
            begin = max(0, os.fstat(fh.fileno()).st_size - size)
            fh.seek(begin)
            data = fh.read()
    except OSError as exc:
        raise _Unsure(str(exc)) from exc
    lo = 0
    if begin > 0:
        cut = data.find(b"\n")
        lo = len(data) if cut < 0 else cut + 1
    hi = data.rfind(b"\n")
    while hi >= lo:
        prev = max(data.rfind(b"\n", lo, hi), lo - 1)  # 範囲内に改行が無ければ最初の完全な行は lo から
        yield data[prev + 1 : hi].decode("utf-8", errors="replace")
        hi = prev


def _talk(path: Path, size: int) -> Optional[list[dict[str, Any]]]:
    """末尾から読み、最後の会話の記録（`user`・`assistant`）と、最後の `assistant` から後ろの会話の記録を古い順に。

    最後の `assistant` を読んだところで読むのを止める。ファイルが無ければ None。会話でない行は飛ばし、
    読めない・完全な行が JSON でない・形の違う会話の記録（`message` が object でない）は `_Unsure`。
    """
    if not path.is_file():
        return None
    rows: list[dict[str, Any]] = []
    for line in _lines_backward(path, size):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise _Unsure("壊れた行") from exc
        if not isinstance(row, dict) or row.get("type") not in ("user", "assistant"):  # 会話の記録だけ
            continue
        if not isinstance(row.get("message"), dict):
            raise _Unsure(str(row.get("type")))
        rows.append(row)
        if row["type"] == "assistant":
            break
    rows.reverse()
    return rows


def _blocks(row: Mapping[str, Any], kind: str) -> list[Mapping[str, Any]]:
    content = row["message"].get("content")
    return [b for b in content if isinstance(b, dict) and b.get("type") == kind] if isinstance(content, list) else []


def _pending(rows: list[dict[str, Any]]) -> Optional[bool]:
    last = next((i for i in range(len(rows) - 1, -1, -1) if rows[i]["type"] == "assistant"), None)
    if last is None:
        return None
    ids = {b.get("id") for b in _blocks(rows[last], "tool_use")}
    done = {b.get("tool_use_id") for r in rows[last + 1 :] if r["type"] == "user" for b in _blocks(r, "tool_result")}
    return bool(ids - done)


def credential_failure(path: Path, size: int, since: float) -> Optional[bool]:
    """会話の行の最後が資格情報の失敗の API の失敗の記録で、その時刻が `since` より後か（#3864 の決定 6）。

    最後の会話の行だけで決める（後ろに利用者の記録があれば当たらない。打ち直しの `system` の記録は読まない）。
    `error` が `authentication_failed` か、そうでなく `apiErrorStatus` が 401 なら当たる。無い・壊れた行・形が違えば偽。
    ファイルを開けない・読めなければ None（権限の直しなどスタンプの変わらない回復があるので、呼ぶ側は結果を残さず次に読み直す）。
    """
    try:
        rows = _talk(path, size)
    except _Unsure as exc:  # 確かめられない記録では替えない（偽か、読み直す None）
        return None if isinstance(exc.__cause__, OSError) else False
    if not rows:
        return False
    last = rows[-1]
    if last["type"] != "assistant" or last.get("isApiErrorMessage") is not True:
        return False
    if last.get("error") != CREDENTIAL_ERROR and last.get("apiErrorStatus") != CREDENTIAL_STATUS:
        return False
    at = _time(last.get(TIMESTAMP))
    return at is not None and at > since


def tool_pending(path: Path, size: int) -> Optional[bool]:
    """最後の `assistant` の記録の `tool_use` に対応する `tool_result` が後ろに無いか。読めない・壊れた・形が違えば None。"""
    try:
        rows = _talk(path, size)
    except _Unsure:  # noqa: NDF401 ファイル: 確定できない記録は止めてよい時点にしない（None）
        return None
    return None if rows is None else _pending(rows)


def turn_done(path: Path, size: int) -> Optional[tuple[bool, Optional[float]]]:
    """最後の会話の記録が終わった応答なら `(True, その時刻)`、途中なら `(False, None)`。読めない・壊れた・形が違えば None。"""
    got = _turn(path, size)
    return None if got is None else (got[0], got[1])


def reply_id(path: Path, size: int) -> Optional[str]:
    """最後の `assistant` の会話の記録の `uuid`（Stop の hook が `activity.json` に書き、読む側が今の応答かを突き合わせる値）。

    読めない・壊れた・`assistant` が無い・`uuid` が文字列でなければ None。
    """
    got = _turn(path, size)
    return None if got is None else got[2]


def _turn(path: Path, size: int) -> Optional[tuple[bool, Optional[float], Optional[str]]]:
    """`turn_done` の 2 つと、最後の `assistant` の記録の `uuid`。読めない・壊れた・形が違えば None。"""
    try:
        rows = _talk(path, size)
    except _Unsure:  # noqa: NDF401 ファイル: 確定できない記録は止めてよい時点にしない（None）
        return None
    if not rows:
        return None
    reply = next((r.get("uuid") for r in reversed(rows) if r["type"] == "assistant"), None)
    reply = reply if isinstance(reply, str) else None
    last = rows[-1]
    if last["type"] != "assistant" or last["message"].get("stop_reason") not in ENDED or _pending(rows):
        return (False, None, reply)
    return (True, _time(last.get(TIMESTAMP)), reply)


def _time(value: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:  # noqa: NDF401 ファイル: 時刻の読めない記録は時刻を持たない
        return None


# --- conductor の活動（#4036）。`ndf relay ls --activity` の行に載せ、計画の実行が「何もしていない conductor」を判定する ---

# Stop の hook の入力の `background_tasks` の要素の `type`
SUBAGENT_TASK, SHELL_TASK = "subagent", "shell"
# 活動を読めない行の値
NO_ACTIVITY = {"turn_done": None, "moved": None, "background": None}
# 終わったバックグラウンドのシェルを最初に確かめた時刻（ラッパーの保存先。`ndf relay ls --activity` が書く）
SHELLS_ENDED_FILE = "shells-ended.json"


@dataclass(frozen=True)
class Look:
    """1 回の `ndf relay ls --activity` で全行が共有する活動の材料。`now` は読む時刻、`size` は会話の記録の末尾を読む大きさ、
    `children` は `procinfo.children_map` の返り値を返す関数（シェルの生死を確かめる行まで進んだときだけ呼ぶ。呼ぶ側が 1 回の一覧で
    1 度だけ組むように包む）。"""

    now: float
    size: int
    children: Callable[[], Optional[Mapping[int, list[int]]]]


class _Turn(NamedTuple):
    """conductor の今の応答: 会話の記録のパス・セッション・Stop の記録の時刻・最後の応答の時刻。"""

    transcript: Path
    session_id: str
    stop_at: str
    at: float


def conductor_activity(row: Mapping[str, Any], directory: Path, look: Look) -> dict[str, Any]:
    """ラッパーの状態の値（`session_id`・`transcript`・`pid`）とラッパーの保存先 `directory` から、conductor の活動を読む。

    会話の記録はラッパーが子に渡した環境で組んで状態に書いた絶対パスを使う（一覧を呼ぶ側の `CLAUDE_CONFIG_DIR` に依らない）。
    返すのは `turn_done`（最後の応答が終わったか）・`moved`（最後の応答と、終わったバックグラウンドの作業の時刻のうち最も遅いもの。
    UNIX 時刻）・`background`（終わったバックグラウンドの作業を除いた数。確かめられなければ None）。conductor の会話の記録を
    読めなければ 3 つとも None。止まりと知らせる側へ倒さないよう、読めないバックグラウンドの作業は走っているとみなす。
    """
    session, transcript = row.get("session_id"), row.get("transcript")
    if not isinstance(session, str) or not isinstance(transcript, str):
        return dict(NO_ACTIVITY)
    got = _turn(Path(transcript), look.size)
    if got is None:
        return dict(NO_ACTIVITY)
    done, at, reply = got
    if not done or at is None:
        return {"turn_done": done, "moved": at, "background": None}
    record = signals.read_activity(directory)
    tasks = _tasks_of(record, session, reply)
    if record is None or tasks is None:
        return {"turn_done": True, "moved": at, "background": None}
    turn = _Turn(Path(transcript), session, record["at"], at)
    running, times = _others(turn, tasks, look.size)
    shells = _shells(turn, directory, row.get("pid"), [t for t in tasks if t["type"] == SHELL_TASK], look)
    moved = max([at, *times, *(shells[1] if shells is not None else [])])
    return {"turn_done": True, "moved": moved, "background": None if shells is None else running + shells[0]}


def _tasks_of(record: Optional[Mapping[str, Any]], session: str, reply: Optional[str]) -> Optional[list[dict[str, str]]]:
    """今の応答の Stop が書いたバックグラウンドの作業の一覧。別のセッション・前の Stop の記録・観測できなかった一覧なら None。

    今の応答かは、記録の `reply` と会話の記録の最後の `assistant` の `uuid`（`reply`）が同じかで確かめる。時刻で比べると、
    同じ秒に入った前の Stop の記録も通る。どちらかが無ければ確かめられないので使わない。
    """
    if record is None or record.get("session_id") != session or record.get("tasks") is None:
        return None
    return record["tasks"] if reply is not None and record.get("reply") == reply else None


def _others(turn: _Turn, tasks: list[dict[str, str]], size: int) -> tuple[int, list[float]]:
    """シェルでないバックグラウンドの作業の、走っているとみなす数と、終わったサブエージェントの最後の応答の時刻。"""
    running, times = 0, []
    for task in (t for t in tasks if t["type"] != SHELL_TASK):
        ended = _ended_subagent(turn.transcript, task["id"], size) if task["type"] == SUBAGENT_TASK else None
        if ended is None:
            running += 1
        else:
            times.append(ended)
    return running, times


def _ended_subagent(transcript: Path, agent_id: str, size: int) -> Optional[float]:
    """サブエージェントの最後の応答が終わっていればその時刻。記録を読めない・応答の途中なら None（走っているとみなす）。"""
    path = subagent_transcript_path(transcript, agent_id)
    got = turn_done(path, size) if path is not None else None
    return got[1] if got is not None and got[0] else None


def _shells(turn: _Turn, directory: Path, pid: Any, listed: list[dict[str, str]], look: Look) -> Optional[tuple[int, list[float]]]:
    """生きているバックグラウンドのシェルの数と、一覧のシェルが終わった時刻。生死を確かめられなければ None。

    プロセスの一覧はここまで進んだ行で初めて読む（`look.children`）。一覧より生きているシェルが少なければ、終わりを最初に確かめた
    時刻を終わった時刻とする（`_first_seen`）。出力のファイルの更新時刻は使わない。最後に出力した時刻であって、出力の後に
    黙って動く作業では終わった時刻より古く、終わった直後のレーンを止まりと読むためである。
    """
    live = live_shells(pid, look.children()) if isinstance(pid, int) and not isinstance(pid, bool) else None
    if live is None:
        return None
    if live >= len(listed):
        return live, []
    return live, [_first_seen(directory, turn, len(listed) - live, look.now)]


def _first_seen(directory: Path, turn: _Turn, ended: int, now: float) -> float:
    """同じセッション・Stop の記録・終わったシェルの数について、シェルの終わりを最初に確かめた時刻。初めてなら `now` を残して返す。

    一覧を読むたびに `now` にすると無活動の時間が毎回 0 に戻り、止まりにならない。終わったシェルの数もキーに入れるのは、
    1 つ目が終わった時刻を 2 つ目の終わりに使い、長いシェルが終わった直後に止まりと読まないためである。
    残せなければ `now`（その読み直しでは止まりにしない側へ倒す）。
    """
    path = directory / SHELLS_ENDED_FILE
    key = {"session_id": turn.session_id, "stop_at": turn.stop_at, "ended": ended}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 無い・壊れた記録は初めて確かめたものとして書き直す
        data = None
    seen = data.get("seen") if isinstance(data, dict) and all(data.get(k) == v for k, v in key.items()) else None
    if isinstance(seen, (int, float)) and not isinstance(seen, bool):
        return float(seen)
    try:
        signals.replace_json(path, {**key, "seen": now})
    except OSError:  # 残せなければ読む時刻にする（次の読み直しが書き直す）
        return now
    return now
