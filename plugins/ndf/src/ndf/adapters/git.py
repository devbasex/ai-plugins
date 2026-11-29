"""git の操作（外部との接続の層）。

git を起動するのはこのモジュールの `Git` だけで、呼ぶ側は git の出力の形を知らない。起動の関数は差し替えられ、
テストは git を起動せずに出力を渡せる。失敗は `GitError`（終了コードと標準エラー）で返し、黙って空を返さない。
"""

from __future__ import annotations

import contextlib
import dataclasses
import enum
import functools
import io
import json
import os
import re
import select
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional
from urllib.parse import urlsplit

from ndf import identity

# 完全な SHA と、検証に使える短い SHA（git の既定の短縮の長さ以上）
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
SHORT_SHA = re.compile(r"^[0-9a-f]{7,40}$")
# `git diff --shortstat` の 1 行（`N files changed, A insertions(+), D deletions(-)`）
_SHORTSTAT = re.compile(r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?")
# scp の形のリモートの URL（`[<利用者>@]<ホスト>:<パス>`）
_SCP_URL = re.compile(r"^(?:[^@/:]+@)?(?P<host>[^/:]+):(?P<path>.+)$")
# GitHub のリモートの URL のスキームと、そのスキームで GitHub を指すホスト（`ssh.github.com` は SSH を 443 番で使う接続先）
_SSH_HOSTS = frozenset({"github.com", "ssh.github.com"})
_GITHUB_HOSTS = {"https": frozenset({"github.com"}), "http": frozenset({"github.com"}), "git": frozenset({"github.com"}), "ssh": _SSH_HOSTS}
# GitHub のリポジトリのパス。所有者と名前に使える文字だけを受け、クエリ・フラグメント・余分な階層を含むパスは受けない
_REPO_PATH = re.compile(r"^/?(?P<owner>[A-Za-z0-9-]+)/(?P<name>[A-Za-z0-9._-]+?)(?:\.git)?/?$")
# `git cat-file --batch` がオブジェクトごとに置く見出しの行（無い名前の行は `<名前> missing`）
_BATCH_HEAD = re.compile(rb"^[0-9a-f]{40,64} (\S+) ([0-9]+)$")
# git の誤りの文に出る URL の、伏せる部分（利用者の情報と、`?`・`#` から後ろ）。トークンを URL に埋めたリモートの誤りに出る
_URL_USERINFO = re.compile(r"(?<=://)[^\s/?#]*@")
_URL_QUERY = re.compile(r"(://[^\s?#]*[?#])\S+")
# `git log --format` で各コミットの行の先頭に置くマーカー（差分の統計の行と見分ける）
_COMMIT_MARK = "@"
# `name_status_log` の `-z` の出力で、コミットの見出しの項目の先頭に置くマーカー（`--raw` の項目は `:` で始まる）
_HEAD_MARK = "\x01"
# コミットの完全な SHA（SHA-1 の 40 桁か SHA-256 の 64 桁）
_OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
# `git log` が標準出力へ混ぜる、差分を省いた警告の行の先頭（`LC_ALL=C`）
_DIFF_WARNING = "diff: warning: "
# `git log` の 1 コミット（コミット・親・（状態・パス・変更前の blob・変更前のモード））
LogEntry = tuple[str, tuple[str, ...], list[tuple[str, str, str, str]]]
# ブランチの参照の接頭辞（`git worktree list --porcelain` の branch の行）
# Git のツリーで通常のファイルを表すモード（実行できるファイルを含む）
REGULAR_MODES = ("100644", "100755")
HEADS = "refs/heads/"
# タグの参照の接頭辞
TAGS = "refs/tags/"
# リモート名の既定を持つ唯一の保存先（スキーマの `default`）。値はここに書かない（#3617 の I7a）
REMOTE_SCHEMA = ("contracts/schemas/ndf-settings/worktree.schema.json", ("properties", "remote", "default"))
# リモート名を書く設定（メインディレクトリからの相対）
WORKTREE_NDF_SETTINGS = identity.FIXED_WORDS["ndf_settings_dir"] + "/worktree.json"
# git が認証の入力を端末へ求めないようにする環境変数（取得と送信が人の入力を待って止まらない）
NO_PROMPT = {"GIT_TERMINAL_PROMPT": "0"}
# 部分クローン（`--filter`）で手元に無いオブジェクトを、読み取りの途中でリモートから取得させない環境変数。
# `GIT_NO_LAZY_FETCH` を読まないバージョン（2.43.0・2.44.0 など）も、通信の手段を 1 つも許さなければ取得が通信の前に失敗する
NO_LAZY_FETCH = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}
# ref・リモートの名前を option として読ませない区切り（3364-7）。`--` が pathspec の区切りになるサブコマンド
# （diff・log・rev-parse）と、`--` を受けないもの（merge）は `END_OF_OPTIONS`（git 2.24 以降）を ref の
# 前に置き、checkout は SHA へ解決してから渡し、`--` の後を ref として読むもの（merge-base・show-ref・remote・fetch）は `--` の後に置く。`-` で始まる値は option にならず、ref として読めずに失敗する
END_OF_OPTIONS = "--end-of-options"
# `ls-tree` の pathspec を、作業場所の位置に依らずリポジトリの根から読む指定
FULL_TREE = "--full-tree"
# 差分の形を利用者とプロジェクトの Git の設定によらず同じにする `git diff` の引数（色・外部 diff・本文の変換を止め、前後の接頭辞を
# 固定する）。MVV 判定の手元の差分・cross-review の差分・設計の検査が同じ値を使う（#2912）
FIXED_DIFF = ("--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/")


def tracking_refspec(remote: str, name: str) -> str:
    """ブランチ `name` を追跡参照 `refs/remotes/<remote>/<name>` へ取る refspec（`remote.<remote>.fetch` の設定によらない）。"""
    return f"+refs/heads/{name}:refs/remotes/{remote}/{name}"


class GitError(Exception):
    """git が失敗した・出力が読めない・引数が誤り。"""


class RemoteError(GitError):
    """リモート名を決められない（設定の値の誤り・スキーマの既定が読めない）。"""


@functools.lru_cache(maxsize=1)
def default_remote() -> str:
    """リモート名の既定（`worktree.schema.json` の `/properties/remote/default`）。1 回だけ読む。"""
    rel, pointer = REMOTE_SCHEMA
    path = identity.ROOT / rel
    try:
        node = json.loads(path.read_text(encoding="utf-8"))
        for key in pointer:
            node = node[key]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RemoteError(f"{path} の /{'/'.join(pointer)} を読めない: {exc}") from None
    if not isinstance(node, str) or not node:
        raise RemoteError(f"{path} の /{'/'.join(pointer)} が空でない文字列でない: {node!r}")
    return node


def remote_of(main_dir: Path) -> str:
    """`<main_dir>/.ndf/worktree.json` の `remote`。設定かキーが無ければ `default_remote()`。誤りは `RemoteError`。"""
    path = Path(main_dir) / WORKTREE_NDF_SETTINGS
    if not path.is_file():
        return default_remote()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RemoteError(f"{path} を読めない: {exc}") from None
    if not isinstance(doc, dict) or "remote" not in doc:
        return default_remote()
    value = doc["remote"]
    if not isinstance(value, str) or not value or value.startswith("-"):
        raise RemoteError(f"{WORKTREE_NDF_SETTINGS} の remote を直す: {value!r}")
    return value


class Completed(NamedTuple):
    """git の 1 回の起動の結果。"""

    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[list[str], Optional[Path]], Completed]


def _start(
    args: list[str], cwd: Optional[Path], text: bool, stdin: Optional[bytes] = None, env: Optional[Mapping[str, str]] = None
) -> subprocess.CompletedProcess[Any]:
    """git を 1 回起動する。認証の入力を端末へ求めない（`NO_PROMPT`）。`stdin` があれば標準入力へ渡し、`env` があれば環境変数に足す。"""
    return _launch(subprocess.run, args, cwd, env, capture_output=True, text=text, check=False, input=stdin)


def _launch(spawn: Callable[..., Any], args: list[str], cwd: Optional[Path], env: Optional[Mapping[str, str]], **io_options: Any) -> Any:
    """git の起動の共通部分。環境変数は `os.environ`・`NO_PROMPT`・`env` の順に重ね、起動できなければ `GitError`。

    `spawn` は `subprocess.run` か `subprocess.Popen`。標準入出力の扱いは `io_options` で呼ぶ側が決める。
    """
    full = {**os.environ, **NO_PROMPT, **(env if env is not None else {})}
    try:
        return spawn(["git", *args], cwd=cwd, env=full, **io_options)
    except OSError as exc:
        raise GitError(f"git を起動できない: {exc}") from None


def run_git(args: list[str], cwd: Optional[Path], env: Optional[Mapping[str, str]] = None) -> Completed:
    """git を 1 回起動する（既定の起動の関数）。認証の入力を端末へ求めない（`NO_PROMPT`）。"""
    proc = _start(args, cwd, text=True, env=env)
    return Completed(proc.returncode, proc.stdout, proc.stderr)


def mask_urls(text: str) -> str:
    """git の誤りの文から、URL の認証情報とクエリを伏せる（結果 JSON・ログに出すため）。"""
    return _URL_QUERY.sub(r"\1***", _URL_USERINFO.sub("***@", text))


def _failed(args: tuple[str, ...], returncode: int, stderr: str) -> GitError:
    return GitError(mask_urls(f"git {' '.join(args)} が失敗（終了コード {returncode}）: {stderr.strip()}"))


# `_Worker` が使うスレッドの型（テストでは起動と開始の完了を差し替える）
_Thread = threading.Thread

# `_batch_entry` が、git の出力が途中で終わったときに返す番兵の値
_ENDED: Any = object()


def _batch_entry(stream: Any) -> Any:
    """`cat-file --batch` の出力から 1 件を読み、（種類・中身）か None（無い名前）を返す。出力が終わっていれば `_ENDED`。"""
    line = stream.readline()
    if not line.endswith(b"\n"):
        return _ENDED
    line = line[:-1]
    head = _BATCH_HEAD.match(line)
    if head is None:
        return None
    size = int(head.group(2))
    body = stream.read(size)
    stream.read(1)
    kind = head.group(1).decode("ascii")
    return kind, parse_tree(body, len(line.split()[0]) // 2) if kind == "tree" else body


class _Stage(enum.Enum):
    """`_Worker` の処理の段階。"""

    NEW = enum.auto()
    RUNNING = enum.auto()
    CANCELLED = enum.auto()


class _Worker:
    """別のスレッドで 1 回だけ動かす処理。開始の途中で中断されても、取り消すか終わりを待つかを決めて後始末できる。

    `threading.Thread.start` は、スレッドを起動した後にも開始の完了を待つ。その待ちで中断されると、スレッドがこれから動くか
    どうかも、`join` できるかどうかも呼び出し側から分からない（開始の完了の前の `join` は `RuntimeError`）。そこで、処理を
    始めるか取り消すかを同じロックで決め、処理の終わりは `join` でなく自前のイベントで待つ。

    処理を終えたときと取り消したときは `_target` への参照を外す（`_Batch._collect` などの束縛メソッドがオーナーを指したままの
    循環で、蓄えた出力が循環の回収まで残らないように）。
    """

    def __init__(self, target: Callable[[], None]) -> None:
        self._target: Optional[Callable[[], None]] = target
        self._lock = threading.Lock()
        self._state = _Stage.NEW
        self._done = threading.Event()
        self._thread = _Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        with self._lock:
            if self._state is _Stage.CANCELLED:
                return
            self._state = _Stage.RUNNING
            target = self._target
        try:
            assert target is not None
            target()
        finally:
            self._target = None
            self._done.set()

    def wait(self) -> None:
        """処理の終わりを待つ。`start` が戻った後だけに使う。"""
        self._done.wait()

    def stop(self) -> None:
        """処理をまだ始めていなければ取り消し、始めていれば終わりを待つ。`start` の前・途中・後のどこで中断されても使える。"""
        with self._lock:
            if self._state is _Stage.NEW:
                self._state = _Stage.CANCELLED
                self._target = None
                return
        self._done.wait()


def _close_quietly(stream: Any) -> None:
    """git とのパイプを閉じる。閉じるときの誤り（git が先に終わって書き残しを送れない `BrokenPipeError` など）は送らない。"""
    try:
        stream.close()
    except OSError:  # noqa: S110 外部コマンド: 終わった git とのパイプは書き残しを送れなくても閉じる試みで足りる
        pass


class _Batch:
    """起動したままの `cat-file --batch` 1 つ。標準エラーは別のスレッドで読み続け、終わったときの誤りの文に使う。

    標準エラーを読まずに標準出力を待つと、git が標準エラーのパイプを満たした時点で互いに待ち続ける（`GIT_TRACE_PACK_ACCESS`
    などの追跡の出力）。
    """

    def __init__(self, args: tuple[str, ...], cwd: Optional[Path], env: Optional[Mapping[str, str]]) -> None:
        self.args = args
        self.errors: list[bytes] = []
        self.ended: Optional[int] = None
        self.drain = _Worker(self._collect)
        pipe = subprocess.PIPE
        self.proc: subprocess.Popen[bytes] = _launch(subprocess.Popen, list(args), cwd, env, stdin=pipe, stdout=pipe, stderr=pipe)
        try:
            self.drain.start()
        except BaseException:
            # 標準エラーを読むスレッドの開始で中断されると、呼び出し側は `_Batch` を受け取れず後始末できないので、ここで
            # 起動した git を終わらせてパイプを閉じてから、元の中断を通す
            self.abort()
            raise

    def _collect(self) -> None:
        assert self.proc.stderr is not None
        while chunk := self.proc.stderr.read1(65536):
            self.errors.append(chunk)

    def ask(self, names: Sequence[str]) -> list[Any]:
        """`names` をまとめて送り、順に（種類・中身）か None を返す。git が途中で終わっていれば `GitError`。"""
        stdin, stdout = self.proc.stdin, self.proc.stdout
        assert stdin is not None and stdout is not None
        data = "".join(f"{n}\n" for n in names).encode("utf-8", "surrogateescape")
        failure: list[OSError] = []

        def send() -> None:
            try:
                stdin.write(data)
                stdin.flush()
            except OSError as exc:
                failure.append(exc)

        # 前の頼みの応答はすべて読み終えているので、パイプの容量の最小値（`PIPE_BUF`）以下の入力は書き込みで止まらない。
        # それより長い入力は、git が標準出力で止まっても詰まらないように、読むのと並行して別のスレッドで書く
        writer = None
        out = []
        try:
            if len(data) <= getattr(select, "PIPE_BUF", 512):
                send()
            else:
                writer = _Worker(send)
                writer.start()
            for _ in names:
                got = _batch_entry(stdout)
                if got is _ENDED:
                    break
                out.append(got)
        except BaseException:
            # 読み出しの途中の中断（KeyboardInterrupt など）。書き込みのスレッドが標準入力のロックを持ったまま、git の
            # 標準出力の読み出しを待って止まっていることがあるので、入力を閉じる前に git を終わらせてスレッドを回収する
            self.abort(writer)
            raise
        if writer is not None:
            writer.wait()
        if failure or len(out) < len(names):
            raise self._failure()
        return out

    def abort(self, writer: Optional[_Worker] = None) -> None:
        """git を終わらせ、書き込みと標準エラーのスレッドを止めてパイプを閉じる。例外は送らない。中断のときに使う。

        スレッドの開始の前・途中・後のどこで中断されても同じ後始末をする（`_Worker.stop`）。
        """
        if self.ended is not None:
            return
        self.proc.kill()
        # git が終わると書き込みは失敗（`BrokenPipeError`）で戻り、標準エラーは終わりまで読める
        if writer is not None:
            writer.stop()
        self.ended = self.proc.wait()
        self.drain.stop()
        self._close_pipes()

    def _close_pipes(self) -> None:
        """パイプをすべて閉じる（`Popen` の循環の回収を待たずに FD を返す）。閉じるときの誤りは送らない。"""
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if stream is not None:
                _close_quietly(stream)

    def _finish(self) -> int:
        """入力を閉じて、残りの出力を捨てて git の終わりを待ち、終了コードを返す。2 回目からは同じ値を返す。

        標準エラーは読み続けるだけで、復号は誤りを作るとき（`_stderr`）に行う。git と標準エラーの読み出しが終わったら、
        パイプをすべて閉じる。
        """
        if self.ended is not None:
            return self.ended
        assert self.proc.stdin is not None and self.proc.stdout is not None
        _close_quietly(self.proc.stdin)
        # 途中で止まった読み出しの残りを読み捨てる（git が標準出力への書き込みで止まらないように）
        self.proc.stdout.read()
        self.ended = self.proc.wait()
        self.drain.wait()
        self._close_pipes()
        return self.ended

    def _stderr(self) -> str:
        return b"".join(self.errors).decode("utf-8", "replace")

    def _failure(self) -> GitError:
        """git が途中で終わったときの誤り。"""
        return _failed(self.args, self._finish(), self._stderr())

    def close(self) -> None:
        """git を閉じる。終了コードが 0 でなければ `GitError`（途中で終わって誤りを送った後は、もう送らない）。"""
        if self.ended is not None:
            return
        returncode = self._finish()
        if returncode != 0:
            raise _failed(self.args, returncode, self._stderr())


def sha_matches(expected: str, actual: str) -> bool:
    """`expected`（完全か短い SHA）が完全な SHA `actual` を指すか（#2041）。

    短い SHA は先頭の一致で比べる。形が SHA でない値は `GitError`（黙って不一致にしない）。
    """
    want, got = expected.strip().lower(), actual.strip().lower()
    if not SHORT_SHA.match(want):
        raise GitError(f"SHA として読めない（7〜40 桁の 16 進）: {expected!r}")
    if not FULL_SHA.match(got):
        raise GitError(f"比べる相手が完全な SHA でない: {actual!r}")
    return got.startswith(want)


def parse_shortstat(text: str) -> int:
    """`--shortstat` の 1 行から、足した行と消した行の和を返す。行が無ければ 0。"""
    m = _SHORTSTAT.search(text)
    if m is None:
        return 0
    return sum(int(g) for g in m.groups()[1:] if g is not None)


def first_parent_lines(log_text: str) -> dict[str, int]:
    """`git log --first-parent --diff-merges=first-parent --shortstat --format=@%H` の出力を、コミットごとの変更行数にする。"""
    out: dict[str, int] = {}
    current: Optional[str] = None
    for line in log_text.splitlines():
        if line.startswith(_COMMIT_MARK):
            current = line[len(_COMMIT_MARK) :].strip()
            out[current] = 0
        elif current is not None and line.strip():
            out[current] += parse_shortstat(line)
    return out


def parse_name_status_log(text: str) -> list[LogEntry]:
    """`git log --raw --no-renames -z --format=%x01%H %P` の出力を、（コミット・親・（状態・パス・変更前の blob とモード））にする。

    項目は NUL 区切りで、見出しの次は変更ごとの `:<モード> <モード> <blob> <blob> <状態>` とパスの 2 項目。親が 3 つ以上の
    マージコミットは、見出しの後に再マージを省く警告の行（`_DIFF_WARNING`）が入るので読み飛ばす（親は残し、変更は空）。
    """
    out: list[LogEntry] = []
    fields = iter(text.split("\0"))
    for field in fields:
        while field.startswith(_DIFF_WARNING):
            field = field.partition("\n")[2]
        if field.startswith(_HEAD_MARK):
            commit, *parents = field[len(_HEAD_MARK) :].split()
            out.append((commit, tuple(parents), []))
        elif field.lstrip("\n"):
            # コミットの最初の変更の項目は、見出しとの間の改行が先頭に付く
            meta = field.lstrip("\n").split()
            path = next(fields, "")
            if not out or len(meta) != 5 or not meta[0].startswith(":") or not path:
                raise GitError(f"git log の出力を読めない: {field!r}")
            out[-1][2].append((meta[4], path, meta[2], meta[0][1:]))
    return out


def parse_tree(raw: bytes, id_bytes: int) -> dict[str, tuple[str, str]]:
    """ツリーのオブジェクトの中身（`<モード> <名前>\\0<id のバイト列>` の並び）を、名前ごとの（モード・id）にする。"""
    out: dict[str, tuple[str, str]] = {}
    at = 0
    while at < len(raw):
        end = raw.index(b"\0", at)
        mode, _, name = raw[at:end].partition(b" ")
        out[name.decode("utf-8", "surrogateescape")] = (mode.decode("ascii"), raw[end + 1 : end + 1 + id_bytes].hex())
        at = end + 1 + id_bytes
    return out


def _isolated_env(root: Path, objects: Path, id_length: int) -> dict[str, str]:
    """利用者とリポジトリの設定・属性を読まない git ディレクトリを `root` に作り、そこで git を動かす環境変数を返す。

    `objects` のオブジェクトは alternates で読むだけで、再マージが作るオブジェクトは `root` の下に書く。マージドライバーの
    定義が無いので外部のコマンドは起動せず、同じコミットは手元の設定によらず同じ結果になる。部分クローンの取得先の設定も無い。
    """
    for name in ("objects/info", "refs", "tree"):
        (root / name).mkdir(parents=True)
    (root / "HEAD").write_text("ref: refs/heads/none\n", encoding="utf-8")
    sha256 = "[extensions]\n\tobjectformat = sha256\n" if id_length == 64 else ""
    config = f"[core]\n\trepositoryformatversion = {1 if sha256 else 0}\n\tbare = false\n{sha256}"
    (root / "config").write_text(config, encoding="utf-8")
    (root / "objects" / "info" / "alternates").write_bytes(os.fsencode(objects) + b"\n")
    return {
        **NO_LAZY_FETCH,
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_DIR": str(root),
        "GIT_COMMON_DIR": str(root),
        "GIT_WORK_TREE": str(root / "tree"),
        "GIT_INDEX_FILE": str(root / "index"),
        "GIT_OBJECT_DIRECTORY": str(root / "objects"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "0",
        "GIT_CONFIG_PARAMETERS": "",
        "GIT_ATTR_NOSYSTEM": "1",
        # 警告と誤りの行を決まった文で読む
        "LC_ALL": "C",
    }


def repo_of_url(url: str) -> Optional[str]:
    """リモートの URL の `<所有者>/<リポジトリ>`。GitHub の URL でなければ None。

    ホストとパスを分けて読むので、パスの中に `github.com` を持つほかのホストの URL は GitHub とみなさない。認証情報・クエリ・
    フラグメントを除いたパスから所有者と名前だけを取る（URL に埋めたトークンを使用量ログなどへ写さない。#1959）。
    パスがリポジトリの形でなければ None。
    """
    url = url.strip()
    if "://" in url:
        try:
            parts = urlsplit(url)
        except ValueError:  # noqa: NDF401 利用者の入力: 形の壊れた URL は GitHub のリポジトリと確かめられない
            return None
        scheme, host, path = parts.scheme, parts.hostname, parts.path
    else:
        m = _SCP_URL.match(url)
        if m is None:
            return None
        scheme, host, path = "ssh", m.group("host").lower(), m.group("path")
    if scheme not in _GITHUB_HOSTS or host not in _GITHUB_HOSTS[scheme]:
        return None
    found = _REPO_PATH.match(path)
    return f"{found.group('owner')}/{found.group('name')}" if found else None


class WorktreeEntry(NamedTuple):
    """`git worktree list` の 1 件。`branch` は detached HEAD なら `None`。"""

    path: Path
    head: str
    branch: Optional[str]
    prunable: bool = False
    locked: bool = False


def _short_branch(ref: Optional[str]) -> Optional[str]:
    """branch の行の参照（`refs/heads/<名前>`）の名前。ブランチの参照でなければ `None`。"""
    return ref[len(HEADS) :] if ref is not None and ref.startswith(HEADS) else None


def _entry(record: str) -> Optional[WorktreeEntry]:
    """worktree 1 件の項目（NUL 区切り）を読む。`worktree` の行が無ければ `None`。"""
    fields = dict(f.partition(" ")[::2] for f in record.split("\0") if f)
    if "worktree" not in fields:
        return None
    head = fields["HEAD"] if "HEAD" in fields else ""
    return WorktreeEntry(Path(fields["worktree"]), head, _short_branch(fields.get("branch")), "prunable" in fields, "locked" in fields)


def parse_worktree_list(text: str) -> list[WorktreeEntry]:
    """`git worktree list --porcelain -z` の出力を読む（項目は NUL、worktree は空の項目で区切られる）。先頭はメインディレクトリ。"""
    return [e for e in (_entry(record) for record in text.split("\0\0")) if e is not None]


# --- `.git` の配置からメインディレクトリを求める（`configured_main` のほかは git を起動しない）------------------------------------------------
# `git worktree list` の先頭は共通管理ディレクトリから末尾の `/.git` を除いた値なので、`--separate-git-dir` やサブモジュールでは
# メインディレクトリを指さない（Git 2.53.0 の worktree.c の get_main_worktree）。ここでは `.git` が同じ共通管理ディレクトリを
# 指すと確かめた候補だけをメインディレクトリとみなす（文脈の量の guard と要求の工程が使う）。


# worktree の `.git` ファイルの前置き（`gitdir: <Git 管理領域>`）
_GITDIR_PREFIX = "gitdir:"


class GitLayout(NamedTuple):
    """worktree の Git 管理領域（`gitdir`）と、その共通管理ディレクトリ（`common`。メインディレクトリなら `gitdir` と同じ）。"""

    gitdir: Path
    common: Path


def gitdir_of(dot: Path) -> Optional[Path]:
    """`.git`（`dot`）が指す Git 管理領域の実パス。ディレクトリならそれ自身、`gitdir: <X>` のファイルなら `X`（`.git` を持つ
    ディレクトリから解く）。読めない・形が違えば None。"""
    if dot.is_dir():
        return Path(os.path.realpath(dot))
    try:
        line = dot.read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: .git を読めなければ Git 管理領域は求められない
        return None
    if not line.startswith(_GITDIR_PREFIX):
        return None
    return Path(os.path.realpath(dot.parent / line[len(_GITDIR_PREFIX) :].strip()))


def layout_of(root: Path) -> Optional[GitLayout]:
    """`.git` を持つ `root` の Git 管理領域と共通管理ディレクトリ。`commondir` の無い管理領域（メインディレクトリ。`--separate-git-dir`
    とサブモジュールを含む）は共通管理ディレクトリを自身とする。求められなければ None。"""
    gitdir = gitdir_of(root / ".git")
    if gitdir is None:
        return None
    marker = gitdir / "commondir"
    if not marker.exists():
        return GitLayout(gitdir, gitdir)
    try:
        text = marker.read_text(encoding="utf-8")
    except OSError:  # noqa: NDF401 ファイル: commondir を読めなければ共通管理ディレクトリは求められない
        return None
    return GitLayout(gitdir, Path(os.path.realpath(gitdir / text.strip())))


def owned(candidate: Path, common: Path) -> bool:
    """`candidate` の `.git` が、共通管理ディレクトリ `common` を Git 管理領域として指すか（`candidate` がそのメインディレクトリか）。"""
    return gitdir_of(candidate / ".git") == common


def main_of(root: Path, configured: Optional[Callable[[Path], Optional[Path]]] = None) -> Optional[Path]:
    """`.git` を持つ `root` のメインディレクトリ。求められなければ None。

    `.git` がディレクトリの通常のチェックアウトは、管理領域を読まずに `root` を返す。linked worktree なら、共通管理ディレクトリの
    親が同じ管理領域に属するときはその親を返す。属さないとき（サブモジュールや、管理領域を別の場所に置いたリポジトリ）は、
    `configured` があれば共通管理ディレクトリを渡して候補を得て（`configured_main` は `core.worktree` を読む）、同じ管理領域に
    属するときだけ返す。メインディレクトリかの判定と候補の選び方は、文脈の量の guard と要求の工程がここを共有する。"""
    if (root / ".git").is_dir():
        return root
    found = layout_of(root)
    if found is None:
        return None
    if found.gitdir == found.common:
        return root
    parent = found.common.parent
    if owned(parent, found.common):
        return parent
    candidate = configured(found.common) if configured is not None else None
    return candidate if candidate is not None and owned(candidate, found.common) else None


# `git config --show-scope` の出力のうち、Git がメインディレクトリの `core.worktree` として読む範囲（後の行が勝つ）
_REPO_SCOPES = frozenset({"local", "worktree"})


def configured_main(common: Path) -> Optional[Path]:
    """共通管理ディレクトリ `common` の設定の `core.worktree` が指す位置（git の起動 1 回）。値が無ければ None。

    Git の設定の適用順に従い、`common/config` と、`extensions.worktreeConfig` が有効なら `common/config.worktree`
    （メインディレクトリの worktree ごとの設定）を読み、後の値を使う。`--git-dir` で `common` を指すので、Git が両方を読む。
    システムと利用者の設定の `core.worktree` は、Git がリポジトリの位置に使わないので数えない。相対の値は `common` から解く。"""
    done = Git(common).attempt(f"--git-dir={common}", "config", "--show-scope", "--get-all", "core.worktree")
    if done.returncode != 0:
        return None
    found = [value for scope, _, value in (line.partition("\t") for line in done.stdout.splitlines()) if scope in _REPO_SCOPES and value]
    return Path(os.path.realpath(common / found[-1])) if found else None


def parse_status_z(text: str) -> list[str]:
    """`git status --porcelain -z` の出力のパス。改名と複製（状態の先頭が `R`・`C`）は続く項目の変更前のパスも並べる。"""
    fields = text.split("\0")
    out, i = [], 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        out.append(entry[3:])
        if entry[0] in "RC" and i < len(fields):
            out.append(fields[i])
            i += 1
    return out


@dataclass(frozen=True)
class Git:
    """1 つの作業場所での git の操作。"""

    cwd: Optional[Path] = None
    runner: Runner = run_git
    # git の環境変数に足す値（`run_bytes` の起動。`attempt` の起動は `runner` が足す）
    env: Optional[Mapping[str, str]] = None

    @classmethod
    def offline(cls, cwd: Optional[Path]) -> Git:
        """手元に無いオブジェクトをリモートから取得しない `Git`（`NO_LAZY_FETCH`）。欠けたオブジェクトは、git のバージョンと操作により、無いものとして読むか `GitError`。"""
        return cls(cwd, functools.partial(run_git, env=NO_LAZY_FETCH), NO_LAZY_FETCH)

    def attempt(self, *args: str) -> Completed:
        """git を起動して結果をそのまま返す（失敗でも例外にしない。成否を読むのは呼び手）。"""
        return self.runner(list(args), self.cwd)

    def run(self, *args: str) -> str:
        """git を起動して標準出力を返す。終了コードが 0 でなければ `GitError`。"""
        done = self.attempt(*args)
        if done.returncode != 0:
            raise _failed(args, done.returncode, done.stderr)
        return done.stdout

    def run_bytes(self, *args: str, stdin: Optional[bytes] = None, codes: Sequence[int] = (0,)) -> bytes:
        """git を起動して標準出力を元のバイト列のまま返す（改行を変えない）。終了コードが `codes` に無ければ `GitError`。"""
        done = _start(list(args), self.cwd, text=False, stdin=stdin, env=self.env)
        if done.returncode not in codes:
            raise _failed(args, done.returncode, done.stderr.decode("utf-8", "replace"))
        return done.stdout

    def toplevel(self) -> Path:
        """作業場所の worktree の根（`git rev-parse --show-toplevel`。サブモジュールならそのworktree）。失敗は `GitError`。

        設定を読むリポジトリの根の解き方はここだけに置く（`route.repo_root`・`progress.settings_roots.settings_root` が使う。#4513）。
        """
        return Path(self.run("rev-parse", "--show-toplevel").strip())

    def rev_parse(self, ref: str) -> str:
        """参照（短い SHA・ブランチ・タグ）をコミットの完全な SHA へ解決する（#2041）。"""
        sha = self.run("rev-parse", "--verify", "--quiet", END_OF_OPTIONS, f"{ref}^{{commit}}").strip()
        if not FULL_SHA.match(sha):
            raise GitError(f"{ref} をコミットへ解決できない: {sha!r}")
        return sha

    def commit_or_none(self, ref: str) -> Optional[str]:
        """参照のコミットの完全な SHA。参照を読めなければ None（`rev-parse` の終了コード 1）、git の失敗は `GitError`（#4337）。"""
        args = ("rev-parse", "--verify", "--quiet", END_OF_OPTIONS, f"{ref}^{{commit}}")
        done = self.attempt(*args)
        if done.returncode == 1:
            return None
        if done.returncode != 0:
            raise _failed(args, done.returncode, done.stderr)
        sha = done.stdout.strip()
        if not FULL_SHA.match(sha):
            raise GitError(f"{ref} をコミットへ解決できない: {sha!r}")
        return sha

    def objects(self, *names: str) -> list[Optional[tuple[str, Any]]]:
        """何件でも git を 1 回だけ起動して、`names`（`<コミット>:<パス>` か id）の順に（種類・中身）を返す。無いものは None。

        中身は元のバイト列で、ツリーだけは名前ごとの（モード・id）の表にする。
        """
        rest = io.BytesIO(self.run_bytes("cat-file", "--batch", stdin="".join(f"{n}\n" for n in names).encode("utf-8", "surrogateescape")))
        # 出力が途中で終わった名前は、無いものとして返す
        return [None if got is _ENDED else got for got in (_batch_entry(rest) for _ in names)]

    @contextlib.contextmanager
    def object_reader(self) -> Iterator[Callable[..., list[Optional[tuple[str, Any]]]]]:
        """`objects` と同じ形で読む関数を返す。何回呼んでも 1 つの `cat-file --batch` へ追加で頼み、起動は 1 回だけ。

        前に読んだ結果を見てから次に読むものを決めるときに使う。1 回の呼び出しの `names` はまとめて送り、応答を 1 件ずつ
        待たない。1 回も呼ばなければ起動しない。抜けるときに git を閉じ、終了コードが 0 でなければ `GitError`。例外で抜けるときは
        git を終わらせてから例外をそのまま通す。
        """
        batch: Optional[_Batch] = None

        def read(*names: str) -> list[Optional[tuple[str, Any]]]:
            nonlocal batch
            if not names:
                return []
            if batch is None:
                batch = _Batch(("cat-file", "--batch"), self.cwd, self.env)
            return batch.ask(names)

        try:
            yield read
        except BaseException:
            # 中断や呼び出し側の誤りで抜けるときは、終わりを待たずに git を終わらせる（外側の一時ディレクトリの後始末まで進めるため）
            if batch is not None:
                batch.abort()
            raise
        if batch is not None:
            batch.close()

    def blobs(self, *names: str) -> list[Optional[bytes]]:
        """blob の元のバイト列を、何件でも git を 1 回だけ起動して `names` の順に返す。無い・blob でないものは None。"""
        return [got[1] if got is not None and got[0] == "blob" else None for got in self.objects(*names)]

    def tree_entries(self, commit: str, *paths: str) -> list[tuple[str, str, str, str]]:
        """`commit` のツリーで `paths`（リポジトリの根からのパス）に当たるエントリの（モード・種類・id・パス）。git の起動は 1 回。

        下のディレクトリへは降りない。パスがディレクトリなら、そのエントリを種類 `tree` で返す（ファイルの名前のディレクトリを
        呼ぶ側が見分けるため）。パスは文字どおりに比べ、ワイルドカードとして読まない。作業場所がサブディレクトリでも変わらない。
        無いパスは返さない。`paths` が空なら起動せずに空の並び（パスを渡さない `ls-tree` は根の全体を並べる）。
        """
        if not paths:
            return []
        raw = self.run_bytes("ls-tree", "-z", FULL_TREE, END_OF_OPTIONS, commit, "--", *paths)
        wanted = set(paths)
        out = []
        for record in raw.decode("utf-8", "surrogateescape").split("\0"):
            if record:
                head, _, path = record.partition("\t")
                mode, kind, object_id = head.split(" ")
                if path in wanted:
                    out.append((mode, kind, object_id, path))
        return out

    def pinned(self) -> Git:
        """置換参照（`refs/replace/`）を読まず、手元に無いオブジェクトをリモートから取得しない `Git`。

        `run_bytes` の起動（`tree_entries`・`objects`・`blobs`）に効く。指定したコミットのツリーと本文を、手元の置換参照に
        よらず同じ内容で読み、部分クローンで欠けたオブジェクトは取得せずに無いと分かるようにする。
        """
        env = {**NO_LAZY_FETCH, "GIT_NO_REPLACE_OBJECTS": "1"}
        return dataclasses.replace(self, env=env if self.env is None else {**self.env, **env})

    def history_start(self) -> tuple[bool, Path, str]:
        """（履歴が浅いか・オブジェクトの保存先・HEAD の完全な SHA）を git 1 回で返す。"""
        args = ("rev-parse", "--is-shallow-repository", "--git-path", "objects", "--verify", "--quiet", END_OF_OPTIONS, "HEAD^{commit}")
        got = self.run(*args).splitlines()
        if len(got) != 3 or got[0] not in ("true", "false") or not FULL_SHA.match(got[2]):
            raise GitError(f"HEAD をコミットへ解決できない: {got!r}")
        # 相対のパスは作業場所からの相対
        return got[0] == "true", (Path(self.cwd or ".") / got[1]).resolve(), got[2]

    @contextlib.contextmanager
    def isolated(self, objects: Path, id_length: int) -> Iterator[Git]:
        """利用者とリポジトリの設定・属性・置換参照を読まず、取得先も持たない一時の git ディレクトリで動く `Git` を返す。

        `objects` はオブジェクトの保存先（`history_start`）、`id_length` はコミットの id の桁数。履歴（`name_status_log`）と
        本文（`objects`）は同じこの `Git` で読む。効くのは `run_bytes` と `name_status_log` と `objects` の起動で、抜けると
        ディレクトリは消える。
        """
        try:
            tmp = tempfile.TemporaryDirectory(prefix="ndf-history-")
            env = _isolated_env(Path(tmp.name), objects, id_length)
        except OSError as exc:
            raise GitError(f"履歴を読む一時ディレクトリを作れない: {exc}") from None
        with tmp:
            yield dataclasses.replace(self, env=env)

    def name_status_log(self, include: Sequence[str], exclude: Sequence[str]) -> list[LogEntry]:
        """`include` からたどれて `exclude` からたどれないすべてのコミットの（コミット・親・変更）を返す。

        `isolated` の `Git` で呼ぶ（ほかでは `ValueError`）。git の起動は 1 回。マージコミットの変更は、git が自動でやり直した
        マージとの差分（競合の解消で人が変えた分）だけになる（親が 3 つ以上なら差分は出ない）。この指定は git 2.36 からで、
        古い git は指定を受けないので `GitError` で止まる（打ち直さない。#4735 の決定 13）。
        `include`・`exclude` は完全な SHA だけを受け、違えば起動せずに `ValueError`。
        """
        if not include or not all(_OBJECT_ID.fullmatch(sha) for sha in (*include, *exclude)):
            raise ValueError(f"完全な SHA でない: include={list(include)!r} exclude={list(exclude)!r}")
        if self.env is None or "GIT_DIR" not in self.env:
            raise ValueError("name_status_log は isolated の Git で呼ぶ")
        revs = [END_OF_OPTIONS, *include, *(f"^{sha}" for sha in exclude)]
        done = self._raw_log(revs)
        stderr = done.stderr.decode("utf-8", "replace")
        # 再マージの失敗は、終了コード 0 のままマージの見出しを落とすことがある
        if done.returncode != 0 or any(line.startswith(("error:", "fatal:")) for line in stderr.splitlines()):
            raise _failed(("log",), done.returncode, stderr)
        return parse_name_status_log(done.stdout.decode("utf-8", "surrogateescape"))

    def _raw_log(self, revs: Sequence[str]) -> subprocess.CompletedProcess[Any]:
        args = [
            "-c",
            f"core.attributesFile={os.devnull}",
            "-c",
            "log.diffMerges=off",
            "log",
            "--raw",
            "--no-abbrev",
            "--no-renames",
            "--diff-merges=remerge",
            "--no-show-signature",
            "--no-relative",
            "--root",
            "-z",
            "--format=%x01%H %P",
            *revs,
        ]
        return _start(args, self.cwd, text=False, env=self.env)

    def commits_of(self, *refs: str) -> list[str]:
        """参照（`HEAD` か `refs/` から始まる全体の名前）のコミットの完全な SHA を、何件でも git を 1 回だけ起動して返す。

        `--verify` は参照を 1 つしか受けず、`--verify` の無い `rev-parse` は `--end-of-options` を出力に写すので、
        `-` で始まる参照は option として読ませないよう起動の前に断る。
        """
        if any(r.startswith("-") for r in refs):
            raise GitError(f"参照の名前が - で始まる: {refs!r}")
        got = self.run("rev-parse", *(f"{r}^{{commit}}" for r in refs)).split()
        if len(got) != len(refs) or not all(FULL_SHA.match(sha) for sha in got):
            raise GitError(f"{', '.join(refs)} をコミットへ解決できない: {got!r}")
        return got

    def commit_named(self, name: str) -> Optional[str]:
        """`name` がブランチでない手元のコミット（短縮した SHA・タグ・`HEAD~3` など）を指せば完全な SHA。ブランチか、解決できなければ None。"""
        try:
            ref = self.run("rev-parse", "--verify", "--quiet", "--symbolic-full-name", END_OF_OPTIONS, name).strip()
            return None if ref and not ref.startswith(TAGS) else self.rev_parse(name)
        except GitError:  # noqa: NDF401 外部コマンド: コミットを指さない名前は None で呼び手へ返す（呼び手は元の失敗を出す）
            return None

    def merge_base(self, a: str, b: str) -> str:
        return self.run("merge-base", "--", a, b).strip()

    def _probe(self, what: str, *args: str) -> bool:
        """真偽を終了コードで返す探り（0 は真・1 は偽）。それ以外は `GitError`（`what` を確かめられない）。"""
        done = self.attempt(*args)
        if done.returncode not in (0, 1):
            raise GitError(f"{what}を確かめられない（終了コード {done.returncode}）: {done.stderr.strip()}")
        return done.returncode == 0

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        """`ancestor` が `descendant` の祖先か。git の失敗（終了コード 1 以外）は `GitError`。"""
        return self._probe("祖先", "merge-base", "--is-ancestor", "--", ancestor, descendant)

    def has_ref(self, ref: str) -> bool:
        """完全な参照の名前（`refs/heads/<名前>` など）があるか。git の失敗（終了コード 1 以外）は `GitError`。"""
        return self._probe("参照", "show-ref", "--verify", "--quiet", "--", ref)

    def log_of(self, rev: str, *options: str) -> str:
        """`git log <options> <rev>` の標準出力。`rev` は ref か範囲（`a..b`）で、option として読ませない（3364-7）。"""
        return self.run("log", *options, END_OF_OPTIONS, rev)

    def diff_between(self, a: str, b: str, *options: str) -> str:
        """`git diff <options> <a> <b>` の標準出力。`a`・`b` を option として読ませない（3364-7）。"""
        return self.run("diff", *options, END_OF_OPTIONS, a, b)

    def checkout_detached(self, ref: str) -> Completed:
        """`ref` へ detached HEAD で移る。結果はそのまま返す。`ref` を option として読ませない（3364-7）。

        checkout はバージョンによって `END_OF_OPTIONS` を ref の側へ残して正しい ref でも失敗する（git 2.43 の
        parse-options）。先に `rev_parse` で完全な SHA へ解決し、16 進の SHA だけを渡す。SHA は `-` で始まらない。
        """
        try:
            sha = self.rev_parse(ref)
        except GitError as e:
            return Completed(128, "", str(e))
        return self.attempt("checkout", "-q", "--detach", sha)

    def merge_ff(self, ref: str, *options: str) -> Completed:
        """`ref` を fast-forward だけでマージする。結果はそのまま返す。`ref` を option として読ませない（3364-7）。

        `options` は `git merge` に足す引数（`ref` の前に置く）。
        """
        return self.attempt("merge", "--ff-only", "-q", *options, END_OF_OPTIONS, ref)

    def changed_files(self, base: str, head: str, *options: str) -> list[str]:
        """`base...head`（分岐点から head まで）で変わったファイルのパス。`options` は `git diff` に足す引数。

        `-z` で NUL 区切りに読む。改行区切りでは、既定の `core.quotePath` が日本語・タブ・引用符を含むパスを
        引用・エスケープした文字列のまま返し、呼び手が実際のファイルを開けない。
        """
        return [p for p in self.run("diff", "--name-only", "-z", *options, END_OF_OPTIONS, f"{base}...{head}").split("\0") if p]

    def changed_lines(self, base: str, head: str, exclude: Iterable[str] = ()) -> int:
        """`base..head` の first-parent の各コミットの変更行数の和。`exclude` のコミットの分は数えない（#3087）。

        範囲全体の差分から除くコミットの差分を引くと、同じファイルを順に書き換えるコミット（リリースの PR）の
        重なりを二重に引く。コミットごとに数えて足すので、除くコミットの分だけが抜ける。
        `exclude` は完全か短い SHA で、1 回の `git log` で数える。
        """
        log_text = self.run(
            "log",
            "--first-parent",
            "--diff-merges=first-parent",
            "--shortstat",
            f"--format={_COMMIT_MARK}%H",
            END_OF_OPTIONS,
            f"{base}..{head}",
        )
        drop = [e.strip().lower() for e in exclude]
        per_commit = first_parent_lines(log_text)
        return sum(n for sha, n in per_commit.items() if not any(sha_matches(d, sha) for d in drop))

    def common_dir(self) -> Path:
        """git の共通ディレクトリ（linked worktree からでもメインの `.git`）の実体の絶対パス。"""
        common = self.run("rev-parse", "--path-format=absolute", "--git-common-dir").strip()
        return Path(os.path.realpath(common))

    def remote(self) -> str:
        """この作業場所のリモート名（メインディレクトリの設定の `remote`、無ければ既定）。"""
        return self.main_and_remote()[1]

    def main_and_remote(self) -> tuple[Path, str]:
        """メインディレクトリ（worktree の一覧の先頭）と、その設定のリモート名。一覧が空なら `GitError`。

        メインディレクトリのパスも要る呼び手が、一覧を取り直さずに済むよう、1 回の `git worktree list` から両方を返す。
        """
        entries = self.worktrees()
        if not entries:
            raise GitError("メインディレクトリを求められない（git worktree list が空）")
        main = Path(entries[0].path)
        return main, remote_of(main)

    def remote_url(self, remote: Optional[str] = None) -> str:
        """リモートの URL。`remote` を省けばこの作業場所のリモート名。引けなければ `GitError`。"""
        remote = remote if remote is not None else self.remote()
        return self.run("remote", "get-url", "--", remote).strip()

    def remote_repo(self, remote: Optional[str] = None) -> str:
        """リモートの `<所有者>/<リポジトリ>`。`remote` を省けばこの作業場所のリモート名。GitHub の URL でなければ `GitError`。

        URL は認証情報を含み得るので、例外の文に入れない。
        """
        remote = remote if remote is not None else self.remote()
        repo = repo_of_url(self.remote_url(remote))
        if repo is None:
            raise GitError(f"リモート {remote} の URL は GitHub のリポジトリでない")
        return repo

    def push_repos(self, remote: str) -> list[Optional[str]]:
        """`git push <remote>` の送り先ごとの `<所有者>/<リポジトリ>`（`pushurl`・`pushInsteadOf` を反映する。GitHub の URL で
        なければ None）。"""
        return [repo_of_url(url) for url in self.run("remote", "get-url", "--push", "--all", "--", remote).splitlines()]

    def remote_default_branch(self, remote: Optional[str] = None) -> Optional[str]:
        """リモートの既定ブランチ（取得済みの `refs/remotes/<remote>/HEAD` の指す先から `<remote>/` を外した名前）。

        `remote` を省けばこの作業場所のリモート名。HEAD が無い・`<remote>/` で始まらなければ `None`。
        """
        remote = remote if remote is not None else self.remote()
        done = self.attempt("symbolic-ref", "--quiet", "--short", f"refs/remotes/{remote}/HEAD")
        name = done.stdout.strip() if done.returncode == 0 else ""
        prefix = remote + "/"
        if not name.startswith(prefix) or name == prefix:
            return None
        return name[len(prefix) :]

    def status_paths(self) -> list[str]:
        """未コミットの変更のパス（追跡していないファイルは中まで含める）。改名と複製は変更前のパスも含める。"""
        return parse_status_z(self.run("status", "--porcelain", "-z", "--untracked-files=all"))

    def worktrees(self) -> list[WorktreeEntry]:
        """このリポジトリの worktree の一覧（先頭はメインディレクトリ）。"""
        return parse_worktree_list(self.run("worktree", "list", "--porcelain", "-z"))

    def fetch(self, remote: str, *refspecs: str) -> Completed:
        """`git fetch -q --no-tags <remote> <refspec>...` を打ち、結果をそのまま返す（失敗を止めるかは呼び手が決める）。

        既定の起動の関数は認証の入力を端末へ求めない。`FETCH_HEAD` を読まずに済むよう、マージする側は
        `refs/remotes/<remote>/<ブランチ>` を読む（ほかのセッションの fetch と `FETCH_HEAD` を取り合わない。#3317）。
        """
        return self.attempt("fetch", "-q", "--no-tags", "--", remote, *refspecs)

    def fetch_branch(self, remote: str, name: str) -> Completed:
        """ブランチ 1 本を `refs/remotes/<remote>/<name>` へマージする（`FETCH_HEAD` を読まない。#3317）。結果はそのまま返す。"""
        return self.fetch(remote, tracking_refspec(remote, name))

    def fetch_branch_or_raise(self, remote: str, name: str) -> None:
        """`fetch_branch` を打ち、マージできなければ `GitError`（`<remote> の <name> をマージできない`）。"""
        done = self.fetch_branch(remote, name)
        if done.returncode != 0:
            raise GitError(f"{remote} の {name} をマージできない: {mask_urls(done.stderr.strip())}")
