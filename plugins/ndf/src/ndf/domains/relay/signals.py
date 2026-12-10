"""hook と中継の間のシグナルファイル。標準ライブラリだけで書く（hook の経路から同じプロセスで呼ぶ。決定 111）。

中継のラッパーは子のセッションへセグメントのやり取りの保存先（環境変数 `NDF_RELAY_DIR`）を渡す。hook はそこへ
書いて返り、読むのも待つのも中継である（docs/specifications/ndf-rebuild.md の決定 93）。

| ファイル | 書き手 | 中身 |
| --- | --- | --- |
| `next.json` | Stop の hook（`relay-marker`） | 次のセグメントのブロック。中継が読んで次のセグメントを始める |
| `question.json` | PreToolUse の hook（`ask-forward`） | AskUserQuestion の質問。中継が人かオーガナイザーへ回す |
| `launch.json` | 中継のラッパー | 今の子の起動の ID（子へは `NDF_RELAY_LAUNCH` で渡す）。止めた子の hook に質問を書かせない（#3814） |
| `busy-<起動の ID>.json` | 子の会話の hook（SessionStart・PreToolUse の `relay-busy` と Stop の `relay-marker`） | その起動のバックグラウンドの作業の件数。ラッパーは書かず、ほかの起動のものを消すだけである（#4049） |
| `keep-<会話の ID>.json` | 起床の hook（Stop のバックグラウンド）と UserPromptSubmit の guard（`turn`） | 会話ごとのキャッシュの起床の状態（世代・待ち・起床のフラグ）。子を止める排他の中で書く（#4068） |
| `cache-log.jsonl` | 同上 | 起床の記録（待ちの始まりと終わり・起床・その結果・やめた理由）。`ndf relay cache report` が集計する（#4068） |
| `answer.json` | `ndf relay answer` | 開いている質問の ID と回答の 1 行。ラッパーが子を止め、同じ会話をその 1 行で続ける（#4304） |
| `answer-result.json` | 中継のラッパー | 回答の結果（`entered`・`failed`・`cache-expired`）。`ndf relay answer` が読んで成否を返す（#4304） |
| `answer-attempts/<試行の ID>.json` | `ndf relay answer --withdraw` と中継のラッパー | 試行ごとの SSOT。質問の ID と、試行の状態（`withdrawn`・`taken`・`entered`・`failed`・`cache-expired`）を 1 つのファイルに上書きする。取り下げとラッパーの確定は、どちらも要求を消す前にここへ書く。ラッパーの再起動の後も消さないので、同じ取り下げをもう一度実行しても同じ結果を返す。取り下げの記録だけは、次の試行の要求を書くときに消す（#5151） |
| `answer-taken-index/<質問の ID の SHA-256 の先頭 32 桁>.jsonl` | 中継のラッパー | 質問ごとに、ラッパーが要求を取った試行の ID を 1 行ずつ追記する索引。試行の SSOT へ `taken` を書く前に追記し、消さない（試行の SSOT と同じく、ラッパーの保存先がある間は残る）。待機を出る手が、試行の SSOT をすべて読まずに、その質問の試行の SSOT だけを読んで処理中の試行を見つけるために置く（採用の根拠の実測は issues/5151/design-detail.md。#5151） |
| `answer-withdrawals/<試行の ID>` | `ndf relay answer --withdraw` | 取り下げた試行の目印（中身は空）。取り下げを SSOT に書く前に置く。次の試行の要求を書くとき、試行の SSOT をすべて読まずに取り下げの記録だけを見つけて消すために置く（採用の根拠の実測は issues/5151/design-detail.md。#5151） |
| `denials-<起動の ID>.json` | PreToolUse の hook（`ask-forward`） | レーンで拒否した質問の、理由ごとの回数と区分の無い質問の通算。通した質問と `ndf relay denials-reset` が戻す（#4304） |
| `denied.json` | 同上 | 拒否が上限を越えた質問と理由。ラッパーが読んで子を止める（#4304） |

オーガナイザーのレーン（`NDF_ORGANIZER_DIR` と `NDF_ORGANIZER_LANE`）では、質問を `questions/<レーン>.json` へも書く
（#3035）。どれも一時の名前で書いて名前を変える。

`next.json` は Stop のたびに書き直されても、最初に書いた時刻 `first_written_at` を保つ。`/goal` の目標が未達で
Stop が続いても、中継は最初のマーカーから数えた静かな時間で切り替える（#2438）。

中継と `ndf relay stop` の間の停止シグナルファイルは `stop_signal` が持つ（hook は読まない。事実の表を引くため、
hook の経路へ入れない）。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
import time
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, NamedTuple, Optional, Union

from ndf import identity

NEXT_FILE = "next.json"
QUESTION_FILE = "question.json"
LAUNCH_FILE = "launch.json"
LAUNCH_ENV = "NDF_RELAY_LAUNCH"
ACTIVITY_FILE = "activity.json"
# 開いている質問への回答の 1 行（`ndf relay answer` が書き、ラッパーが読む）と、その結果（ラッパーが書く。#4304）
ANSWER_FILE = "answer.json"
ANSWER_RESULT_FILE = "answer-result.json"
ANSWER_RESULTS = ("entered", "failed", "cache-expired")
# 試行ごとの SSOT の保存先（`<試行の ID>.json`）と、試行の ID の形（ファイルの名前に使う）。状態は取り下げ・ラッパーが要求を取った・結果（#5151）
ANSWER_ATTEMPTS_DIR = "answer-attempts"
ATTEMPT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ATTEMPT_STATES = ("withdrawn", "taken", *ANSWER_RESULTS)
# 取り下げた試行の目印の保存先と、要求を取った試行の質問ごとの索引の保存先。SSOT をすべて読まずに見つけるために置く（#5151）
ANSWER_WITHDRAWALS_DIR, ANSWER_TAKEN_INDEX_DIR = "answer-withdrawals", "answer-taken-index"
# ラッパーが回答の要求について対応する項目（`wrapper.json` の `answer_features`。無い状態のファイルは対応しない旧いラッパー。#5151）
WITHDRAW = "withdraw"
ANSWER_FEATURES = ("attempt", "require_cache", WITHDRAW)
# レーンで拒否した質問の起動ごとの記録の名前の頭と、上限を越えた拒否のファイル。区分の無い質問の理由のキーの頭（#4304）
NO_SOURCE = "no_source:"
BUSY_PREFIX = "busy-"
BUSY_SOURCES = ("session", "start", "stop")
# 起動の ID の形（ラッパーが作る `uuid.uuid4().hex`）
LAUNCH_ID_RE = re.compile(r"^[0-9a-f]{32}$")
# 子を止める排他のファイル。質問の転送とバックグラウンドの作業の開始の記録が共有する
STOP_LOCK = f"{QUESTION_FILE}.lock"
# 会話ごとのキャッシュの起床の状態の名前の頭と、起床の記録（#4068）
KEEP_PREFIX = "keep-"
CACHE_LOG = "cache-log.jsonl"
# 会話の ID の形（状態のファイルの名前を作る前に突き合わせる）
SESSION_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# 世代の書き込み元のうち、起床の hook でないもの（guard・同じ応答の取り合い・到着による失効）
BY_TURN, BY_CONTESTED, BY_ARRIVAL = "turn", "contested", "arrival"
# 待ちの項目（待ちを終えるか取り消すときにまとめて消す）
WAIT_KEYS = ("wait_id", "k", "n_max", "spent", "wait_stop", "opened")
# レーン・ラッパー・アカウントの名前の形（中継の名前はどれもこの形）
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class SignalError(ValueError):
    """シグナルファイルが壊れている（形が違う・時刻が無い）。"""


class QuestionUnreadable(SignalError):
    """質問のファイルが在るが読めない（権限・ディレクトリ・I/O の誤り）。中身が壊れていることと見分ける（#3814）。"""


class Background(NamedTuple):
    """今の起動のバックグラウンドの作業の記録（`read_busy`）。`count` は作業、`monitors` は監視の件数。

    `source` は書いた事象（`start` なら `count` は「少なくとも 1 件」）、`at` は書いた時刻。
    """

    count: int
    source: str
    at: str
    monitors: int


def require_keys() -> None:
    """中継の変数の名前をすべてコントラクトから引けることを確かめる。引けなければ `identity.EnvNameError`（#4126 の決定 3）。"""
    identity.env_name("relay-dir")
    identity.env_name("relay-session")


def keys_known() -> bool:
    """`require_keys` が通るか。通らないコントラクトでは、hook は中継へもオーガナイザーへも書かない側へ倒す。"""
    try:
        require_keys()
    except identity.EnvNameError:  # noqa: NDF401 ファイル: コントラクトの誤りは hook の例外にせず、呼び手が対象外として扱う
        return False
    return True


def relay_dir(env: Mapping[str, str]) -> Optional[Path]:
    """中継の下ならセグメントのやり取りの保存先。外か保存先が無ければ None。"""
    value = env.get(identity.env_name("relay-dir"))
    path = Path(value) if value else None
    return path if path is not None and path.is_dir() else None


def under_relay(env: Mapping[str, str]) -> bool:
    """中継のラッパーの下か。保存先が在るかは見ない。"""
    return bool(env.get(identity.env_name("relay-dir")))


def launch_env(directory: Path, launch: str, session_id: str) -> dict[str, str]:
    """子のセッションへ渡す、セグメントのやり取りの保存先・起動の ID・子の会話の ID の環境変数。"""
    return {
        identity.env_name("relay-dir"): str(directory),
        LAUNCH_ENV: launch,
        identity.env_name("relay-session"): session_id,
    }


def rewake_registered(env: Mapping[str, str]) -> bool:
    """ラッパーが起床の hook の登録を渡した子の環境か（`NDF_RELAY_REWAKE` が `1`。#4068）。ファイルを読まない。"""
    return env.get(identity.env_name("relay-rewake")) == "1"


def relay_launch(env: Mapping[str, str]) -> Optional[str]:
    """hook の環境の起動の ID。無ければ None。"""
    return env.get(LAUNCH_ENV) or None  # noqa: NDF501 利用者の入力: 空の環境変数は起動の ID が無いとして扱う


def relay_session(env: Mapping[str, str]) -> Optional[str]:
    """hook の環境の子の会話の ID。無ければ None。"""
    return env.get(identity.env_name("relay-session")) or None  # noqa: NDF501 利用者の入力: 空の環境変数は会話の ID が無いとして扱う


def rewake_child(env: Mapping[str, str], session_id: Any) -> Optional[tuple[Path, str]]:
    """起床の状態を書いてよい中継の子なら（保存先, 起動の ID）。ほかは None（登録を渡していない子はファイルを見ずに None）。"""
    if not rewake_registered(env):
        return None
    directory, launch = relay_dir(env), relay_launch(env)
    if directory is None or launch is None or session_id != relay_session(env):
        return None
    return (directory, launch) if keep_path(directory, session_id) is not None else None


def set_launch(directory: Path, launch: Optional[str], rewake: bool = False, claude_version: Optional[str] = None) -> None:
    """今の起動の ID を記録する。None は「今の起動が無い」で、止めた子の hook が書く前に外す（`question.json.lock` を持って呼ぶ）。

    `rewake` はその起動に起床の hook の登録を渡したか、`claude_version` はその起動の claude のバージョン（#4068）。
    """
    replace_json(directory / LAUNCH_FILE, {"launch": launch, "rewake": rewake, "claude_version": claude_version})


def _launch_file(directory: Path) -> dict[str, Any]:
    """今の起動の記録。無い・読めないなら空（起床の登録を渡していない起動として扱う）。"""
    try:
        found = _read(directory / LAUNCH_FILE)
    except (SignalError, OSError, UnicodeDecodeError):  # 読めない記録は今の起動が無いとして書かない
        found = None
    return {} if found is None else found


def rewake_on(directory: Path, launch: str) -> bool:
    """今の起動が `launch` で、その起動に起床の hook の登録を渡したか（#4068）。"""
    found = _launch_file(directory)
    return found.get("launch") == launch and found.get("rewake") is True


def launch_version(directory: Path) -> Optional[str]:
    """今の起動の claude のバージョン（ラッパーが `set_launch` に渡した値）。無ければ None。"""
    got = _launch_file(directory).get("claude_version")
    return got if isinstance(got, str) else None


def current_launch(directory: Path) -> Optional[str]:
    """今の起動の ID。無い・壊れている・読めないなら None（書く側は書かない側へ倒れる）。"""
    try:
        data = _read(directory / LAUNCH_FILE)
    except (SignalError, OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 読めない記録は今の起動が無いとして書かない
        return None
    value = data.get("launch") if data else None
    return value if isinstance(value, str) else None


def organizer_question_path(env: Mapping[str, str]) -> Optional[Path]:
    """オーガナイザーのレーンなら、質問を書く保存先。"""
    root, lane = env.get("NDF_ORGANIZER_DIR"), env.get("NDF_ORGANIZER_LANE")
    if not root or not lane or not NAME_RE.match(lane):
        return None
    return Path(root) / "questions" / f"{lane}.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def lock(fd: int, wait: float) -> bool:
    """`flock` の排他を `wait` 秒まで取りにいく。取れたら真。"""
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)


@contextmanager
def held(path: Path, wait: float) -> Iterator[bool]:
    """錠のファイル `path`（無ければ 0o600 で作る）の排他を `wait` 秒まで取りにいく。取れたかを渡し、終わりに解いて閉じる。"""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    got = False
    try:
        got = lock(fd, wait)
        yield got
    finally:
        if got:
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


class Guards(NamedTuple):
    """`replace_text` の `gid` の経路の確かめと公開の仕方。

    `before_write` は一時のファイルを作った直後・本文を書く前に、その記述子とパスで呼ぶ（macOS の ACL はパスでしか見られない）。`before_replace` は本文を書き終えた後・
    名前を変える直前に呼ぶ。`exclusive` が真なら、名前を変える代わりにハードリンクで公開し、既存の名前を上書きしない。
    """

    before_write: Optional[Callable[[int, str], None]] = None
    before_replace: Optional[Callable[[], None]] = None
    exclusive: bool = False


def replace_text(
    path: Path,
    text: str | bytes,
    mode: Optional[int] = None,
    gid: Optional[int] = None,
    guards: Optional[Guards] = None,
) -> None:
    """親の保存先を作り、同じ保存先の一時の名前（`.<名前>.<pid>.tmp`）へ書いてから名前を変える。

    `mode` を渡すと、一時のファイルを 0600 で作って書く前にその権限にする（秘密を持つ中身が一時でも広い権限で置かれない）。
    `gid` を渡すと、一時のファイルを乱数の名前で排他的に作り（既存のファイルやリンクを開かない）、書く前にその所有グループと
    権限にしてから `guards`（渡したときだけ。`Guards`）の確かめを呼ぶ。`guards.exclusive` が真なら、`path` が無いときだけ一時の
    ファイルをハードリンクで公開する（既にあれば `FileExistsError`。確かめてから置くまでの間に現れたファイルも上書きしない）。
    どこかで失敗したら一時のファイルを消して送出し、元を変えない。
    `text` にバイト列を渡せるのは `gid` を渡す経路だけで、そのバイトをそのまま書く（UTF-8 で読めないバイトを変えない）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if gid is not None:
        _replace_owned(path, text, 0o600 if mode is None else mode, gid, guards or Guards())
        return
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    if mode is None:
        tmp.write_text(text, encoding="utf-8")
    else:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), mode)
            f.write(text)
    os.replace(tmp, path)


def _replace_owned(path: Path, text: str | bytes, mode: int, gid: int, guards: Guards) -> None:
    """`replace_text` の `gid` を渡した経路。一時のファイルは `mkstemp`（`O_CREAT | O_EXCL`・0600）で作る。"""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchown(fd, -1, gid)
        os.fchmod(fd, mode)
        if guards.before_write is not None:
            guards.before_write(fd, tmp)
        with os.fdopen(os.dup(fd), "wb") as f:
            f.write(text.encode("utf-8") if isinstance(text, str) else text)
        if guards.before_replace is not None:
            guards.before_replace()
        if guards.exclusive:
            os.link(tmp, path)  # 既存の名前を上書きしない公開（あれば FileExistsError）
            os.unlink(tmp)
        else:
            os.replace(tmp, path)
    except BaseException:
        with suppress(FileNotFoundError):  # noqa: NDF402 ファイル: 一時のファイルが既に無ければ消す物が無い
            os.unlink(tmp)
        raise
    finally:
        os.close(fd)


def replace_json(path: Path, data: Mapping[str, Any]) -> None:
    replace_text(path, json.dumps(dict(data), ensure_ascii=False))


def append_jsonl(path: Path, row: Mapping[str, Any]) -> None:
    """親の保存先を作り、先頭に時刻 `at` を付けた 1 行の JSON を追記する。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": now_iso(), **dict(row)}, ensure_ascii=False) + "\n")


def write_json(
    path: Path, data: Mapping[str, Any], wait: float, keep: tuple[str, ...] = (), allow: Optional[Callable[[], bool]] = None
) -> bool:
    """排他（`<path>.lock`）を `wait` 秒まで待って書く。`keep` の項目は前の中身の値を保つ。取れなければ偽。

    `allow` を渡すと、排他を取った後・書く前に呼び、偽なら書かずに偽を返す。
    書けない理由の `OSError` は呼び出し元へ送出する。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with held(Path(f"{path}.lock"), wait) as got:
        if not got or (allow is not None and not allow()):
            return False
        before = _read(path) if keep else None
        merged = dict(data)
        for key in keep:
            if before and key in before:
                merged[key] = before[key]
        replace_json(path, merged)
        return True


def _read(path: Path) -> Optional[dict[str, Any]]:
    """シグナルファイルの中身。無ければ None、壊れていれば `SignalError`。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:  # noqa: NDF401 ファイル: マーカーが無ければ切り替えない
        return None
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SignalError(f"シグナルファイルが壊れている（{path}）: {exc}") from exc
    if not isinstance(data, dict):
        raise SignalError(f"シグナルファイルの形が違う（{path}）")
    return data


def write_next(directory: Path, session_id: str, block: str, goal_active: bool, wait: float) -> bool:
    """次のセグメントのマーカー。`/goal` の続き（`stop_hook_active`）でも同じに書き、最初に書いた時刻を保つ（#2438）。"""
    at = now_iso()
    data = {"session_id": session_id, "block": block, "goal_active": goal_active, "first_written_at": at, "written_at": at}
    return write_json(directory / NEXT_FILE, data, wait, keep=("first_written_at",))


def read_next(directory: Path) -> Optional[dict[str, Any]]:
    """中継が読む次のセグメントのマーカー。無ければ None。時刻を持たないマーカーは `SignalError`（今の時刻へ倒さない）。"""
    data = _read(directory / NEXT_FILE)
    if data is None:
        return None
    if not isinstance(data.get("first_written_at"), str) or not isinstance(data.get("block"), str):
        raise SignalError(f"次のセグメントのマーカーに first_written_at か block が無い（{directory / NEXT_FILE}）")
    return data


class _Unchecked:
    """`write_question` の `launch` を渡さないこと（起動の ID を照らさない書き手。オーガナイザーの質問の保存先）。"""


UNCHECKED = _Unchecked()


def question_source(tool_input: Any) -> Optional[str]:
    """AskUserQuestion の入力が運ぶ質問の区分（`metadata.source`）。文字列で無ければ None。"""
    metadata = tool_input.get("metadata") if isinstance(tool_input, dict) else None
    source = metadata.get("source") if isinstance(metadata, dict) else None
    return source if isinstance(source, str) else None


def question_fields(payload: Mapping[str, Any]) -> tuple[Any, Any, Optional[str]]:
    """AskUserQuestion の入力から質問の ID・本文・区分を取り出す（`write_question` と `write_denied` が共有する）。"""
    tool_input = payload.get("tool_input")
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    return payload.get("tool_use_id"), questions, question_source(tool_input)


def write_question(
    path: Path,
    session_id: str,
    payload: Mapping[str, Any],
    wait: float,
    launch: Union[str, None, _Unchecked] = UNCHECKED,
) -> bool:
    """AskUserQuestion の質問。転送は中継が待つ。

    質問の区分（`metadata.source`）があれば `source` に書く。回答の記録（`ndf lanes answer`）が承認ゲートの質問を見分ける。
    `launch` を渡すと、排他の中で同じ保存先の今の起動の記録（`current_launch`）と照らし、同じ文字列のときだけ
    `launch` の項目を足して書く。違う・今の起動が無いなら書かずに偽（止めた子の hook が次の子の質問を上書きしない。#3814）。
    `launch` が None（hook の環境に起動の ID が無い）なら、`launch.json` が無いときだけ照らさずに書く。起動の ID を
    渡さない更新前のラッパーは `launch.json` を書かないので、そのラッパーの下で更新後の hook が動いても質問を出せる。
    今のラッパーは起動の前に `launch.json` を書く（起動に失敗しても None を書く）ので、その下では書かずに偽になる。
    """
    tool_use_id, questions, source = question_fields(payload)
    data = {
        "session_id": session_id,
        "tool_use_id": tool_use_id,
        "questions": questions,
        "cwd": payload.get("cwd"),
        "at": now_iso(),
    }
    if source is not None:
        data["source"] = source
    if isinstance(launch, _Unchecked):
        return write_json(path, data, wait)
    if launch is None:
        return write_json(path, data, wait, allow=lambda: not (path.parent / LAUNCH_FILE).exists())
    return write_json(path, {**data, "launch": launch}, wait, allow=lambda: current_launch(path.parent) == launch)


def has_question(directory: Path) -> bool:
    return (directory / QUESTION_FILE).is_file()


def read_question(directory: Path) -> Optional[dict[str, Any]]:
    """質問のファイルの中身。無ければ None。壊れていれば `SignalError`、在るが読めなければ `QuestionUnreadable`。"""
    path = directory / QUESTION_FILE
    try:
        return _read(path)
    except UnicodeDecodeError as exc:
        raise SignalError(f"質問のファイルが壊れている（{path}）: {exc}") from exc
    except OSError as exc:
        raise QuestionUnreadable(f"質問のファイルを読めない（{path}）: {exc}") from exc


def question_present(directory: Path) -> bool:
    """質問のファイルが在るか。確かめられない（権限・I/O の誤り）ときは在る側へ倒す（子を止める確かめに使う）。"""
    try:
        os.lstat(directory / QUESTION_FILE)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無ければ質問は無い
        return False
    except OSError:  # noqa: NDF401 ファイル: 確かめられなければ在るとみなして子を止めない
        return True
    return True


def question_id(question: Mapping[str, Any]) -> Optional[str]:
    """質問の ID。`tool_use_id` が文字列ならそれ、無ければ `at` が文字列ならそれ、どちらも無ければ None。"""
    for key in ("tool_use_id", "at"):
        value = question.get(key)
        if isinstance(value, str):
            return value
    return None


def drop_question(directory: Path, match: Optional[Mapping[str, Any]], wait: float, launch: Optional[str] = None) -> str:
    """ロックを `wait` 秒まで待って取り、ロックの中で読み直した質問を条件に合うときだけ消す（#3814 の I5）。

    `launch` を渡したら今の起動の記録と同じときだけ進む。`match` が None なら中身を問わず消し、あればキーごとに
    質問の値と等しいときだけ消す。壊れた質問は消し、読み直せない質問は消さない。結果は `"dropped"`（消した・既に無い）・
    `"kept"`（条件に合わない）・`"busy"`（ロックを取れない）・`"failed"`（読み直せない・消せない）。
    """
    path = directory / QUESTION_FILE
    with held(Path(f"{path}.lock"), wait) as got:
        if not got:
            return "busy"
        if launch is not None and current_launch(directory) != launch:
            return "kept"
        if match is not None:
            try:
                question = read_question(directory)
            except QuestionUnreadable:  # noqa: NDF401 ファイル: 読み直せない質問は消さずに残し、呼び出し元は止めない側へ倒れる
                return "failed"
            except SignalError:  # 壊れた質問は対象を問わず消す
                question = None
            if question is not None and any(question.get(key) != value for key, value in match.items()):
                return "kept"
        try:
            path.unlink(missing_ok=True)
        except OSError:  # noqa: NDF401 ファイル: 消せなければ残し、呼び出し元は止めない側へ倒れる
            return "failed"
        return "dropped"


def dashed_line(line: str) -> bool:
    """回答の 1 行が `-` で始まるか。

    1 行は `claude --resume <ID> ...` の起動の引数の最後に区切りの `--` を挟まずに付くので、`-` で始まる行は claude が
    オプションとして読む（`--dangerously-skip-permissions` なら権限の確かめを外して起動する）。`ndf relay answer` と
    ラッパーの読み手は、この行を受けない。
    """
    return line.startswith("-")


def write_answer(directory: Path, tool_use_id: str, line: str, wait: float, attempt: str, require_cache: bool = False) -> str:
    """同じ ID の質問が開いていれば `answer.json` を書き、`written` を返す。開いていなければ何も書かずに `no_question`。

    質問のファイルと同じ排他の中で、開いている質問の ID を確かめてから書く。要求には試行の ID（`attempt`）と、会話のキャッシュが
    生きているときだけ渡すか（`require_cache`）を載せる。排他を `wait` 秒までに取れなければ `busy`。`written` は渡せたことを表さない
    （渡せたかはラッパーが試行の SSOT と `answer-result.json` に書く。#4304・#5151）。

    ラッパーがまだ取っていない前の試行の要求は、1 回の rename で新しい要求に置き換わる。置き換えの前に前の試行へ何も記録しないので、
    新しい要求を保存できずに終わっても、前の要求はそのまま残ってラッパーが処理する。置き換わった前の試行は、SSOT が無く要求も
    残っていないので、取り下げが `withdrawn` と判定する（ラッパーは SSOT に `taken` を書いてから要求を消すので、SSOT の無い試行は入力されない）。

    前の試行の `entered` 以外の結果（`failed`・`cache-expired`）は、同じ排他の中で `answer-result.json` から消す。消す時点は、
    前の結果に試行の ID があるかで分ける。
    - 試行の ID が無い結果（試行の ID に対応しない旧いラッパーが書いた結果）: 旧いラッパーの今回の結果も試行の ID を持たず、
      `ndf relay answer` は両者を見分けられない。そこで要求を書く前に消し、消せなければ要求を書かずに `stale` を返す（もう一度実行できる）
    - 試行の ID がある結果: 今回の試行と ID が違うので取り違えない。要求を置き換えた後に消し、消せなくても `written` を返す
    """
    with held(directory / STOP_LOCK, wait) as got:
        if not got:
            return "busy"
        try:
            question = read_question(directory)
        except SignalError:  # 読めない質問は ID を確かめられないので、開いていないとして書かない
            question = None
        if question is None or question_id(question) != tool_use_id:
            return "no_question"
        before = read_answer_result(directory)
        if before is not None and before["result"] == "entered":
            before = None
        if before is not None and not isinstance(before.get("attempt"), str):
            try:
                drop(directory, ANSWER_RESULT_FILE)
            except OSError:  # noqa: NDF401 ファイル: 旧いラッパーの今回の結果と見分けられないので、要求を書かずにやり直しを求める
                return "stale"
            before = None
        request = {"tool_use_id": tool_use_id, "line": line, "attempt": attempt, "require_cache": require_cache, "at": now_iso()}
        replace_json(directory / ANSWER_FILE, request)
        _clear_withdrawals(directory, attempt)
        if before is not None:
            with suppress(OSError):  # noqa: NDF402 ファイル: 要求は確定した。試行の ID が違う前の結果は今の試行の結果と読まない
                drop(directory, ANSWER_RESULT_FILE)
        return "written"


def _clear_withdrawals(directory: Path, attempt: str) -> None:
    """次の試行の要求を書いた後に、ほかの試行の取り下げの記録を消す（排他の中で呼ぶ。#5151 の r5-1・r14-1）。

    呼び出し元は次の試行へ移ったので、前の試行の取り下げはもう実行されない。消した試行は SSOT も要求も無いので、取り下げを
    もう一度実行しても `withdrawn` を返す。取り下げ以外の記録（`taken`・結果）は `settled`・`taken` の判定に使うので残す。
    取り下げの目印（`ANSWER_WITHDRAWALS_DIR`）だけを列挙するので、取り下げが無ければ確定した試行の件数によらず読むのは目印の
    保存先の 1 回だけである。消せない記録と目印は残す（同じ判定を返すので、次の要求で消し直す）。
    """
    marks = directory / ANSWER_WITHDRAWALS_DIR
    try:
        names = os.listdir(marks)
    except OSError:  # noqa: NDF401 ファイル: 目印が無い（取り下げが無い）か読めなければ残し、次の要求で片付ける
        return
    for name in names:
        if name == attempt or not valid_attempt(name):
            continue
        record = _attempt_path(directory, name)
        try:
            if read_or_empty(record).get("state") == "withdrawn":
                record.unlink(missing_ok=True)
            (marks / name).unlink(missing_ok=True)
        except OSError:  # noqa: S112 ファイル: 残っても取り下げの判定は同じ。次の要求で消し直す
            continue


def _mark_withdrawn(directory: Path, attempt: str) -> None:
    """取り下げる試行の目印を置く（排他の中で、SSOT へ `withdrawn` を書く前に呼ぶ。#5151 の r15-1）。

    次の要求は目印だけを列挙して取り下げの記録を消すので、目印の無い `withdrawn` の記録は片付けの対象から漏れる。そこで目印を
    先に置き、置けなければ `OSError` を呼び出し元へ送出して取り下げを確定させない。目印だけが残っても、次の要求が記録を読んで
    `withdrawn` でなければ記録を残し、目印だけを消す。
    """
    marks = directory / ANSWER_WITHDRAWALS_DIR
    marks.mkdir(parents=True, exist_ok=True)
    (marks / attempt).touch()


def withdraw_answer(directory: Path, tool_use_id: str, attempt: str, wait: float) -> str:
    """同じ試行の要求を取り下げる。排他（ラッパーが子を止める排他と同じ）の中で、試行の SSOT を見て決める。

    排他を `wait` 秒までに取れなければ `busy` を返す。SSOT の状態ごとの返りは次のとおり。
    - `withdrawn` が記録済み: `withdrawn`（記録の後に要求を消せずに残っていれば、ここで消し直す）
    - ラッパーの結果（`entered`・`failed`・`cache-expired`）: `settled`
    - `taken`（ラッパーが要求を取って処理している）: `taken`（結果を待つ）
    - SSOT が無く、同じ質問と試行の要求が残っている: 取り下げの目印を置き、取り下げを SSOT に記録してから要求を消し、`withdrawn` を
      返す。目印か記録を書けなければ要求を残して `busy` を返す（もう一度実行すれば目印から置き直す）
    - SSOT が無く、要求も残っていない: 次の試行の要求に置き換わったか、書かれなかった試行である。ラッパーは SSOT に `taken` を
      書いてから要求を消すので、この試行は入力されない。`withdrawn` を返す
    - SSOT が読めない: 要求が残っていれば SSOT を書き直して取り下げる。残っていなければ確定したか分からないので `taken` を返す
    """
    with held(directory / STOP_LOCK, wait) as got:
        if not got:
            return "busy"
        asked = read_answer_signal(directory)
        mine = asked is not None and asked["tool_use_id"] == tool_use_id and asked.get("attempt") == attempt
        state = attempt_state(directory, tool_use_id, attempt)
        if state in ANSWER_RESULTS:
            return "settled"
        if state == "taken" or (state == UNREADABLE and not mine):
            return "taken"
        if state is None and not mine:
            return "withdrawn"
        if state != "withdrawn":
            try:
                _mark_withdrawn(directory, attempt)
                write_attempt(directory, tool_use_id, attempt, "withdrawn")
            except OSError:  # noqa: NDF401 ファイル: 目印か記録を書けなければ要求を残し、取り下げを確定しない
                return "busy"
        if mine:
            drop(directory, ANSWER_FILE)
        return "withdrawn"


# 試行の SSOT が壊れて読めないことを表す `attempt_state` の返り
UNREADABLE = "attempt-unreadable"


def valid_attempt(attempt: str) -> bool:
    """試行の ID が SSOT のファイルの名前に使える形か（`ndf relay answer` は `uuid.uuid4().hex` を作る）。"""
    return ATTEMPT_RE.match(attempt) is not None


def _attempt_path(directory: Path, attempt: str) -> Path:
    if not valid_attempt(attempt):
        raise ValueError(f"試行の ID の形が違う: {attempt!r}")
    return directory / ANSWER_ATTEMPTS_DIR / f"{attempt}.json"


def write_attempt(directory: Path, tool_use_id: str, attempt: str, state: str, detail: str = "", pid: Optional[int] = None) -> None:
    """試行の SSOT に状態を上書きする（排他の中で呼ぶ）。書けない理由の `OSError` は呼び出し元へ送出する。
    `pid` は `taken` を書いたラッパーのプロセス（前の実行が取ったまま終わった試行を、今の実行の処理中と読まないため。#5151）。"""
    record = {"tool_use_id": tool_use_id, "state": state, "detail": detail, "at": now_iso(), **({"pid": pid} if pid is not None else {})}
    replace_json(_attempt_path(directory, attempt), record)


# 索引の保存先と索引のファイルを開くフラグ。リンクをたどらず、追記だけをする（別の場所のファイルへ書かない。#5151）
_INDEX_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_INDEX_FLAGS = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC


def _taken_index_name(tool_use_id: str) -> str:
    """質問 `tool_use_id` の索引のファイルの名前（質問の ID の形によらずファイル名に使えるよう、SHA-256 の先頭 32 桁にする）。"""
    return hashlib.sha256(tool_use_id.encode("utf-8")).hexdigest()[:32] + ".jsonl"


def note_taken(directory: Path, tool_use_id: str, attempt: str) -> None:
    """質問 `tool_use_id` の索引へ、ラッパーが要求を取った試行の ID を 1 行追記する（排他の中で、SSOT へ `taken` を書く前に呼ぶ）。

    索引は追記だけで、消さない。索引の保存先・索引がリンクか、索引が通常のファイルでない・ほかの名前と共有されていれば書かずに
    `OSError` を送出する（呼び出し元は要求を取らない）。追記した後に SSOT を書けずに終わっても、索引の行は `taken` でない試行を
    指すだけなので処理中とは読まれない（#5151）。"""
    if not valid_attempt(attempt):
        raise ValueError(f"試行の ID の形が違う: {attempt!r}")
    index = directory / ANSWER_TAKEN_INDEX_DIR
    index.mkdir(exist_ok=True)
    folder = os.open(index, _INDEX_DIR_FLAGS)
    try:
        fd = os.open(_taken_index_name(tool_use_id), _INDEX_FLAGS, 0o600, dir_fd=folder)
        try:
            found = os.fstat(fd)
            if not stat.S_ISREG(found.st_mode) or found.st_nlink != 1:
                raise OSError(f"試行の索引が通常のファイルでない: {index / _taken_index_name(tool_use_id)}")
            os.write(fd, f"{attempt}\n".encode("ascii"))
        finally:
            os.close(fd)
    finally:
        os.close(folder)


def taken_attempts(directory: Path, tool_use_id: str) -> list[str]:
    """質問 `tool_use_id` の索引にある試行の ID（追記した順、重複なし）。索引が無い・読めなければ空。"""
    path = directory / ANSWER_TAKEN_INDEX_DIR / _taken_index_name(tool_use_id)
    try:
        text = path.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 索引が無ければ、ラッパーが取った試行は無い
        return []
    return list(dict.fromkeys(a for a in text.split() if valid_attempt(a)))


def taken_by(directory: Path, tool_use_id: str, pid: Optional[int]) -> bool:
    """質問 `tool_use_id` の試行のうち、プロセス `pid` のラッパーが要求を取って結果をまだ書いていない（SSOT が `taken`）ものがあるか。
    索引が指す試行の SSOT だけを読む。`pid` が None（ラッパーの状態を読めない）なら、どのプロセスの `taken` も数える（処理中の側に倒す）。"""
    for attempt in taken_attempts(directory, tool_use_id):
        try:
            data = read_attempt(directory, tool_use_id, attempt)
        except SignalError:  # noqa: S112 ファイル: 読めない SSOT は `taken` と確かめられない（これまでの判定と同じ）
            continue
        if data is not None and data["state"] == "taken" and (pid is None or data.get("pid") == pid):
            return True
    return False


def read_attempt(directory: Path, tool_use_id: str, attempt: str) -> Optional[dict[str, Any]]:
    """質問 `tool_use_id` の試行 `attempt` の SSOT。無いか別の質問の SSOT なら None、読めないか形が違えば `SignalError`。"""
    try:
        data = _read(_attempt_path(directory, attempt))
    except (OSError, UnicodeDecodeError) as exc:
        raise SignalError(f"試行の SSOT を読めない（{attempt}）: {exc}") from exc
    if data is None or data.get("tool_use_id") != tool_use_id:
        return None
    if data.get("state") not in ATTEMPT_STATES:
        raise SignalError(f"試行の SSOT の形が違う（{attempt}）")
    return data


def attempt_state(directory: Path, tool_use_id: str, attempt: str) -> Optional[str]:
    """試行の状態（`ATTEMPT_STATES` のどれか）。SSOT が無ければ None、読めなければ `UNREADABLE`。"""
    try:
        data = read_attempt(directory, tool_use_id, attempt)
    except SignalError:  # 読めない SSOT は、呼び出し元が確定したか分からないとして扱う
        return UNREADABLE
    return None if data is None else data["state"]


def attempt_result(directory: Path, tool_use_id: str, attempt: str) -> Optional[dict[str, Any]]:
    """試行の結果（`result`・`detail`・`attempt`）。結果がまだ無いか読めなければ None。"""
    try:
        data = read_attempt(directory, tool_use_id, attempt)
    except SignalError:  # noqa: NDF401 ファイル: 読めない SSOT は結果が無いとして待ち、待ち時間を過ぎたら未確定（pending）で返す
        return None
    if data is None or data["state"] not in ANSWER_RESULTS:
        return None
    detail = data.get("detail")
    return {"tool_use_id": tool_use_id, "result": data["state"], "detail": detail if isinstance(detail, str) else "", "attempt": attempt}


def answer_withdrawn(directory: Path, tool_use_id: str, attempt: Optional[str]) -> Optional[bool]:
    """質問 `tool_use_id` の試行 `attempt` を取り下げたか。

    SSOT を読めなければ None（取り下げ済みかもしれない）。試行の ID が無い要求（古い CLI が書いた要求）は取り下げられないので偽。
    """
    if attempt is None:
        return False
    state = attempt_state(directory, tool_use_id, attempt)
    if state == UNREADABLE:
        return None
    return state == "withdrawn"


def forget_withdrawn(directory: Path) -> None:
    """ラッパーの起動の始めに、前の実行が残した取り下げ済みの要求を消す（子を止める排他の中で呼ぶ）。

    取り下げが SSOT を書いた後に要求を消せずに終わった場合に残る要求である。試行の SSOT は消さない（再起動の後も、同じ取り下げを
    もう一度実行して同じ結果を返すため）。SSOT を読めない要求は残す（取り下げていない回答を失わない。ラッパーはその要求を入力せず、
    その試行の取り下げか次の回答の要求が片付ける）。
    """
    asked = read_answer_signal(directory)
    if asked is not None and answer_withdrawn(directory, asked["tool_use_id"], asked.get("attempt")) is True:
        drop(directory, ANSWER_FILE)


def strings(path: Path, keys: tuple[str, ...]) -> Optional[dict[str, Any]]:
    """`keys` がどれも文字列の JSON の中身。無い・読めない・形が違えば None。"""
    data = read_or_empty(path)
    return data if all(isinstance(data.get(key), str) for key in keys) else None


def read_answer_signal(directory: Path) -> Optional[dict[str, Any]]:
    """`answer.json`（`tool_use_id`・`line`・`at`）。無い・読めない・形が違えば None。"""
    return strings(directory / ANSWER_FILE, ("tool_use_id", "line"))


def write_answer_result(directory: Path, tool_use_id: str, result: str, detail: str = "", attempt: Optional[str] = None) -> bool:
    """回答の結果（`result` は `ANSWER_RESULTS` のどれか）を書く。書けなければ偽。

    `attempt` があれば、先に試行の SSOT へ書いて確定させる。`ndf relay answer` は自分の試行の結果を SSOT から読み、取り下げも
    SSOT で確定を確かめる。SSOT を書けなければ確定させず、`answer-result.json` も書かない。`answer-result.json` は質問ごとの
    最新の結果で、入力済みの質問へもう一度実行した回答を成功で返す確かめと、試行の ID に対応しない旧いラッパーとの受け渡しに使う。
    """
    try:
        if attempt is not None:
            write_attempt(directory, tool_use_id, attempt, result, detail)
        replace_json(
            directory / ANSWER_RESULT_FILE,
            {"tool_use_id": tool_use_id, "result": result, "detail": detail, "attempt": attempt, "at": now_iso()},
        )
    except OSError:  # noqa: NDF401 ファイル: 書けなければ ndf relay answer が結果の無い時間切れ（pending）で返す
        return False
    return True


def read_answer_result(directory: Path) -> Optional[dict[str, Any]]:
    """回答の結果。無い・読めない・形が違えば None。"""
    got = strings(directory / ANSWER_RESULT_FILE, ("tool_use_id", "result"))
    return got if got is not None and got["result"] in ANSWER_RESULTS else None


def read_or_empty(path: Path) -> dict[str, Any]:
    """シグナルファイルの中身。無い・読めない・壊れていれば空。"""
    try:
        got = _read(path)
    except (SignalError, OSError, UnicodeDecodeError):  # 壊れた記録は空から数え直す
        got = None
    return {} if got is None else got


def drop(directory: Path, name: str) -> None:
    """読み終えたシグナルファイルを消す。"""
    (directory / name).unlink(missing_ok=True)


def write_activity(directory: Path, tasks: Any, session_id: Optional[str], reply: Optional[str] = None) -> bool:
    """`activity.json` に時刻・セッション・応答・バックグラウンドの作業の一覧を書く。書けなければ偽（診断の記録なので conductor の応答を止めない）。

    `tasks` は Stop の hook の入力の生の値。リストでなければ、観測できなかったことを表す `null` を書く（空のリストと分ける）。
    `reply` はこの Stop が終えた応答（会話の記録の最後の `assistant` の `uuid`。`observe.reply_id`）。読む側はこの値で
    今の応答の記録かを確かめる（時刻で比べると、同じ秒に入った前の Stop の記録と区別できない）。読めなければ `null`。
    """
    rows = [_task(t) for t in tasks] if isinstance(tasks, list) else None
    try:
        replace_json(directory / ACTIVITY_FILE, {"at": now_iso(), "session_id": session_id, "reply": reply, "tasks": rows})
    except OSError:  # noqa: NDF401 ファイル: 活動の記録が書けなくても、次の Stop が書き直す
        return False
    return True


def _task(item: Any) -> dict[str, str]:
    """バックグラウンドの作業の要素の `id`・`type`。形が違う値は空の文字列にして要素の数を保つ（読む側で走っているとみなす）。"""
    data = item if isinstance(item, dict) else {}
    return {key: value if isinstance(value := data.get(key), str) else "" for key in ("id", "type")}


def read_activity(directory: Path) -> Optional[dict[str, Any]]:
    """`activity.json`。無い・壊れている・形が違えば None。`tasks` が `null` の記録はそのまま返す。"""
    try:
        data = json.loads((directory / ACTIVITY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない活動の記録は無いものとして判定を今までどおりにする
        return None
    if not isinstance(data, dict) or not isinstance(data.get("at"), str):
        return None
    if not all(isinstance(data.get(key), (str, type(None))) for key in ("session_id", "reply")):
        return None
    tasks = data.get("tasks")
    if tasks is not None and not (isinstance(tasks, list) and all(_is_task(t) for t in tasks)):
        return None
    return data


def _is_task(item: Any) -> bool:
    return isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("type"), str)


def _busy_path(directory: Path, launch: str) -> Optional[Path]:
    """起動の記録のファイル。起動の ID の形が違えば None（環境変数の値をファイルの名前に使わない）。"""
    return directory / f"{BUSY_PREFIX}{launch}.json" if LAUNCH_ID_RE.fullmatch(launch) else None


def write_busy(directory: Path, launch: str, session_id: str, count: int, source: str, monitors: int = 0) -> bool:
    """起動の記録に作業の件数 `count` と監視の件数 `monitors` を書く。起動の ID の形が違うか書けなければ偽で、前の中身のまま（#4049）。

    `source` は `BUSY_SOURCES` のどれか。排他は取らない（開始の記録は `record_start` と `record_monitor` が取って呼ぶ）。
    """
    path = _busy_path(directory, launch)
    if path is None:
        return False
    data = {"launch": launch, "session_id": session_id, "count": count, "monitors": monitors, "source": source, "at": now_iso()}
    try:
        replace_json(path, data)
    except OSError:  # noqa: NDF401 ファイル: 書けなければ偽を返し、呼び手が扱う
        return False
    return True


def record_start(directory: Path, launch: str, session_id: str, wait: float) -> bool:
    """子を止める排他を `wait` 秒まで待って取り、今の起動が `launch` のときだけ件数 1 を書く。書けなければ偽（#4049）。

    ラッパーも同じ排他の中で子を止め、今の起動を外すので、止めた子の開始は偽になる。
    """
    try:
        with held(directory / STOP_LOCK, wait) as got:
            return got and current_launch(directory) == launch and write_busy(directory, launch, session_id, 1, "start")
    except OSError:  # noqa: NDF401 ファイル: 排他を取れなければ偽を返し、呼び手が開始を拒否する
        return False


def record_monitor(directory: Path, launch: str, session_id: str, wait: float) -> bool:
    """`record_start` と同じ排他の中で、今の起動の記録の作業の件数を保ったまま監視を 1 件以上にする。書けなければ偽（#4049）。

    既に監視が記録されていれば、排他を取らずに真を返す（書くものが無い監視の開始を、排他の競合で遅らせない）。
    記録が無ければ書かない（作業の件数が分からないので、0 件と書くとラッパーが作業を抱えた子を止めうる）。
    """
    if _has_monitors(read_busy(directory, launch, session_id)):
        return True
    try:
        with held(directory / STOP_LOCK, wait) as got:
            found = read_busy(directory, launch, session_id) if got and current_launch(directory) == launch else None
            if found is None:
                return False
            return _has_monitors(found) or write_busy(directory, launch, session_id, found[0], found[1], 1)
    except OSError:  # noqa: NDF401 ファイル: 排他を取れなければ偽を返す（監視の開始は止めない）
        return False


def _has_monitors(found: Optional[tuple[int, str, str, int]]) -> bool:
    """`read_busy` の返りが監視を 1 件以上持つか。"""
    return found is not None and found[3] > 0


def read_busy(directory: Path, launch: str, session_id: str) -> Optional[Background]:
    """今の起動・今の会話の記録。無い・読めない・形が違えば None（不明）。"""
    path = _busy_path(directory, launch)
    try:
        data = _read(path) if path is not None else None
    except (SignalError, OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 読めない記録は件数が分からないとして扱う
        return None
    if data is None or data.get("launch") != launch or data.get("session_id") != session_id:
        return None
    count, source, at = data.get("count"), data.get("source"), data.get("at")
    monitors = data["monitors"] if "monitors" in data else 0
    if not (_is_count(count) and _is_count(monitors) and source in BUSY_SOURCES and _is_zoned(at)):
        return None
    if source == "start" and count == 0:  # 開始の記録は「少なくとも 1 件」なので、0 件は矛盾
        return None
    return Background(count, source, at, monitors)


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_zoned(value: Any) -> bool:
    """タイムゾーンを持つ時刻の文字列か（`now_iso` の形）。"""
    try:
        return isinstance(value, str) and datetime.fromisoformat(value).tzinfo is not None
    except ValueError:  # noqa: NDF401 ファイル: 時刻として読めない値は形が違うとして扱う
        return False


class Generation(NamedTuple):
    """起床の予約を会話ごとに 1 つに決める世代（#4068 の詳細設計の「内部の型」）。

    `by` は書き込み元の ID（起床の hook の `hook_id`・guard の `turn`・取り合いの `contested`・到着による失効の `arrival`）、
    `message_id` は起床の hook の Stop が取った応答（guard と起床は None）、`sleeps` はその世代を取った hook が眠ると決めたか。
    """

    at: float
    by: str
    message_id: Optional[str] = None
    sleeps: bool = False


def keep_path(directory: Path, session_id: Any) -> Optional[Path]:
    """会話の起床の状態のファイル。会話の ID が UUID の形でなければ None（名前を作らない）。"""
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
        return None
    return directory / f"{KEEP_PREFIX}{session_id}.json"


def read_keep(directory: Path, session_id: Any) -> Optional[dict[str, Any]]:
    """会話の起床の状態。無い・読めない・会話の ID の形が違うなら None。"""
    path = keep_path(directory, session_id)
    if path is None:
        return None
    try:
        return _read(path)
    except (SignalError, OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 読めない状態は無い状態として扱い、書き直す
        return None


def generation_of(keep: Optional[Mapping[str, Any]]) -> Optional[Generation]:
    """状態の世代。無い・形が違うなら None。"""
    raw = keep.get("generation") if keep else None
    if not isinstance(raw, dict) or not isinstance(raw.get("at"), (int, float)) or not isinstance(raw.get("by"), str):
        return None
    mid = raw.get("message_id")
    return Generation(float(raw["at"]), raw["by"], mid if isinstance(mid, str) else None, raw.get("sleeps") is True)


def with_generation(keep: Mapping[str, Any], gen: Generation) -> dict[str, Any]:
    """世代を書き換えた状態。"""
    return {**keep, "generation": gen._asdict()}


def update_keep(directory: Path, session_id: str, keep: Mapping[str, Any]) -> None:
    """会話の起床の状態を書く（子を止める排他の中で呼ぶ）。会話の ID の形が違えば `SignalError`。"""
    path = keep_path(directory, session_id)
    if path is None:
        raise SignalError(f"会話の ID の形が違う: {session_id!r}")
    replace_json(path, keep)


def append_cache_log(directory: Path, launch: str, session_id: str, kind: str, wait_id: Any, **fields: Any) -> None:
    """起床の記録へ 1 行を足す。どの行も `at`・`launch`・`session_id`・`claude_version`・`wait_id` を持つ。"""
    row = {"kind": kind, "launch": launch, "session_id": session_id, "claude_version": launch_version(directory), "wait_id": wait_id}
    append_jsonl(directory / CACHE_LOG, {**row, **fields})


def void_wait(keep: dict[str, Any], at: float) -> bool:
    """`at` で始まった、まだ起床させていない待ち（`k` 0・`pending` 無し）なら、待ちの項目を消して真。"""
    if keep.get("wait_id") != at or keep.get("k") != 0 or keep.get("pending"):
        return False
    drop_wait(keep)
    return True


def drop_wait(keep: dict[str, Any]) -> None:
    """待ちの項目（`WAIT_KEYS`）を状態から消す。"""
    for key in WAIT_KEYS:
        keep.pop(key, None)


def bump_generation(directory: Path, launch: str, session_id: str, gen: Generation, works: int = 0) -> tuple[str, dict[str, Any]]:
    """世代を新しい時刻でだけ書き換える（子を止める排他の中で呼ぶ）。返すのは結果と書いた後の状態。

    - `contested`: 同じ応答（`message_id`）を別の書き込み元が既に取っていた。最初の取り合いだけが世代の `by` を `contested` に替え、
      その応答で始まった起床させていない待ちを取り消す（`wait_void`）。`contest` の行は取り合った Stop ごとに 1 行書く（3 件目以降の
      Stop も、版別の集計で作業待ちの Stop と取り合いの失効に数えるため）
    - `older`: 世代が既に同じか新しい時刻。何も書かない
    - `taken`: 世代を書いた。作業が 1 件以上なら `work_stop` の行を書く。状態が無ければ世代だけの状態を作る
    """
    found = read_keep(directory, session_id)
    keep = {} if found is None else found
    now = generation_of(keep)
    if now is not None and gen.message_id is not None and now.message_id == gen.message_id and now.by != gen.by:
        if now.by != BY_CONTESTED:
            wait_id = keep.get("wait_id")
            voided = void_wait(keep, now.at)
            keep = with_generation(keep, now._replace(by=BY_CONTESTED, sleeps=False))
            update_keep(directory, session_id, keep)
            if voided:
                append_cache_log(directory, launch, session_id, "wait_void", wait_id, reason=BY_CONTESTED)
        append_cache_log(directory, launch, session_id, "contest", keep.get("wait_id"), message_id=gen.message_id, works=works)
        return "contested", keep
    if now is not None and now.at >= gen.at:
        return "older", keep
    keep = with_generation(keep, gen)
    update_keep(directory, session_id, keep)
    if works >= 1:
        append_cache_log(directory, launch, session_id, "work_stop", keep.get("wait_id"), message_id=gen.message_id)
    return "taken", keep


def revoke_generation(keep: dict[str, Any], started: float) -> bool:
    """生きた予約（`sleeps` 真で `by` が取り合い・失効でない世代）の `by` を `arrival` に替えたか。`at`・`message_id` は変えない。

    替えるのは、この hook が予約の応答より後に動いた（`started` が世代の `at` より後）ときだけ。書くのは呼び手。
    """
    now = generation_of(keep)
    if now is None or not now.sleeps or now.by in (BY_CONTESTED, BY_ARRIVAL) or started <= now.at:
        return False
    keep["generation"] = now._replace(by=BY_ARRIVAL)._asdict()
    return True


def drop_other_busy(directory: Path, launch: str) -> None:
    """ほかの起動の記録を消す。起動の ID の形でない名前のファイルには触れず、消せないものは残して続ける。"""
    for path in list(directory.glob(f"{BUSY_PREFIX}*.json")):
        other = path.stem.removeprefix(BUSY_PREFIX)
        if other != launch and LAUNCH_ID_RE.fullmatch(other):
            with suppress(OSError):  # noqa: NDF402 ファイル: 残っても起動ごとの名前なので読まれず、次の起動が消し直す
                drop(directory, path.name)
