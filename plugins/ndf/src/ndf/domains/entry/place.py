"""`ndf self` の保存先とシェルの設定のファイル、保存先のオーナーと NDF が入れた Python の記録（#5214 の決定 4・10・11）。

devbase（`DEVBASE_SHELLRC_DIR` がディレクトリを指す）では、ツール・実行ファイル・Python を `<dir>/.ndf` の下へ、PATH と `claude`
関数を `<dir>/ndf.sh` へ置く。それ以外では uv の既定の保存先を使い、`<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh` を置いて、bash・zsh の
起動ファイルにそれを読む 1 行を足す。既存のファイルの中身は判定のためにだけ読み、返りと例外の文に入れない。
devbase でなければ、錠 `self.lock` と導入の記録 `self.json` も `ndf.sh` と同じディレクトリに置き、状態の保存先へは書かない
（最初の起動の用意が、`format.json` の無い保存先の中身を 10.x の旧い状態と判定して退避するため。#5256）。
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, NamedTuple

from ndf import identity
from ndf.contracts import facts, worker_paths
from ndf.domains.entry import legacy
from ndf.domains.entry.legacy import Leftover
from ndf.domains.relay import signals

# `ndf.sh` の 1 行目。NDF が置いた `ndf.sh` かを確かめる
MARKER = "# ndf の PATH と claude 関数（ndf self install が置いた。ndf self uninstall で消える）"
# rc の 1 行の末尾のコメント
RC_MARKER = "# ndf self install が足した（ndf self uninstall で消える）"
RC_NAME = "ndf.sh"
NDF_DIR = identity.FIXED_WORDS["ndf_settings_dir"]
OWNER_FILE = "owner.json"
# `.ndf` に NDF のマーカーがあるときの `dir_owner` の値
OWNED = "owned"
PYTHON_RECORD = "python.json"
SELF_RECORD = "self.json"
# `ndf.sh` が PATH を足したときに保存先を入れる環境変数（次の導入が、PATH の保存先が前の `ndf.sh` の足した分かを見分ける）
SELF_PATH_ENV = identity.env_name("self-path")
# bash のログインシェルが読む起動ファイル（最初にあるもの。どれも無ければ先頭を作る）
BASH_LOGIN = (".bash_profile", ".bash_login", ".profile")
# Linux のアクセス ACL の拡張属性
ACL_XATTR = worker_paths._ACL_ACCESS
# macOS で ACL を確かめるコマンド（権限の欄の 11 文字目の `+` と、`-e` の ACL の項目の `file_inherit`）
MAC_LS = "/bin/ls"
# NDF が作る Python の専用のディレクトリの名前（`uuid4().hex`）。記録のほかの名前は `.ndf/python` の外を指しうるので使わない
PY_NAME = re.compile(r"[0-9a-f]{32}")
_DROP_BY_HAND = "`" + RC_MARKER.removeprefix("# ").split("（")[0] + "` の 1 行を手で消す"
KEEP_RC = "所有者か ACL を保ったまま置き換えられない。" + _DROP_BY_HAND
# 起動ファイルがハードリンクでほかの名前と実体を共有しているとき（置き換えると、その名前だけが別の実体になる）
KEEP_RC_LINKED = "ハードリンクでほかの名前と中身を共有していて、置き換えるとリンクが切れる。" + _DROP_BY_HAND
# 追記する起動ファイルが、起動ファイルの候補の外の名前ともハードリンクで実体を共有しているとき（表示に出ない名前の中身も変わる）
KEEP_RC_HIDDEN_LINK = "起動ファイルの候補の外の名前ともハードリンクで中身を共有しているので足さない。共有先を確かめ、次の 1 行を手で足す"
# 変える前の表示で足すと示さなかった起動ファイルか共有先が、表示の後に足す先になったとき（表示の範囲を超えて変えない）
KEEP_RC_UNSHOWN = "変える前の表示の後に、足す先か共有する名前が変わったので足さない。打ち直して表示を確かめるか、次の 1 行を手で足す"
KEEP_SH = "所有者か ACL を保ったまま置き換えられないので書かない"
# 既存の ndf.sh を、グループかほかの利用者が書き込めるとき（書き換えた内容が利用者の権限で動く）
KEEP_SH_WRITABLE = "グループかほかの利用者が書き込めるので、起動ファイルから読ませない。chmod go-w で書き込みを外してから打ち直す"
# 新しく置く ndf.sh の一時ファイルが、置く先の ACL を受け継いだとき（ACL で許された人が書き換えられる）
KEEP_NEW_SH = "置く ndf.sh が置く先のディレクトリの ACL を受け継いだので置かない。その ACL の用途を確かめ、外してよい場合だけ外して打ち直す"
# 受け継いだかを確かめられなかったとき（ACL があるとは限らないので、外す案内をしない）
KEEP_NEW_SH_UNKNOWN = "置く ndf.sh が ACL を受け継いだかを確かめられなかった（ls -lde を起動できない・出力の形が違う）ので置かない。ACL は変えずに原因を確かめてから打ち直す"
# 変える前の表示で、新しく置く ndf.sh に添える注記（一時ファイルを作るまで ACL を確かめられない）
NEW_SH_PENDING = "。置く時に一時ファイルが ACL を受け継いでいるか、受け継いだかを確かめられなければ置かず kept になる"
# 読んだ後に別のもの（エディタの保存など）に置き換わったファイルを残す理由
CHANGED = "読んだ後に書き換わったので残す。打ち直す"
# NDF が作った起動ファイルで、1 行を除くと空になるのでファイルごと消すとき（行だけを除くときと表示で分ける）
DROP_WHOLE = "NDF が作った起動ファイルで、1 行を除くと空になるのでファイルごと消す"
# 変える前の表示に無かった撤去の対象（表示の後に設定の同期などで現れた）を変えないとき
KEEP_UNSHOWN_DROP = "変える前の表示の後に見つかったので変えない。打ち直して表示を確かめるか、`ndf self install が足した` の 1 行を手で消す"
FUNCTION_LINES = (
    "function claude {",
    '  if [ -z "${NDF_RELAY_DIR:-}" ] && [ -z "${CLAUDECODE:-}" ] && command -v ndf >/dev/null 2>&1; then ndf relay run -- "$@"',
    '  else command claude "$@"; fi',
    "}",
)


class Place(NamedTuple):
    """保存先と錠。`tool_dir`・`bin_dir`・`python_dir` の None は uv の既定に任せる。`rc_file`・`record` の None は置かない。"""

    tool_dir: Path | None
    bin_dir: Path | None
    python_dir: Path | None
    rc_file: Path | None
    shell_rcs: tuple[Path, ...]
    lock: Path
    record: Path | None

    @property
    def devbase(self) -> bool:
        """devbase の保存先か（足した起動ファイルの記録を持たないのは devbase だけ）。"""
        return self.record is None


def _home_dir(environ: Mapping[str, str]) -> Path:
    return Path(environ["HOME"]) if environ.get("HOME") else Path.home()


def self_place(environ: Mapping[str, str]) -> Place:
    """環境から保存先を決める。devbase でなければツールと実行ファイルの保存先は None（呼び手が uv に聞く）。"""
    shellrc = environ.get("DEVBASE_SHELLRC_DIR")
    if shellrc and Path(shellrc).is_dir():
        base = Path(shellrc)
        ndf = base / NDF_DIR
        return Place(ndf / "tools", ndf / "bin", ndf / "python", base / RC_NAME, (), base / ".ndf-self.lock", None)
    shell = Path(environ["SHELL"]).name if environ.get("SHELL") else ""
    rcs = startup_files(shell, environ) if reads_ndf_sh(shell) else ()
    base = identity.self_config_dir(environ)
    return Place(None, None, None, base / RC_NAME, rcs, base / "self.lock", base / SELF_RECORD)


def overlaps_state(place: Place, locations: list[Path]) -> bool:
    """devbase でなければ、最初の起動が退避しうる保存先のどれかを退避すると、`ndf self` のファイルを置くディレクトリへ届かなくなるか。

    判定は退避する側と同じ `identity.cut_off`（置くディレクトリへの道筋がリンクの連鎖の途中も含めて通るエントリで比べる）。
    保存先が置くディレクトリの中にあるだけなら、退避しても `ndf.sh`・錠・記録は動かないので重なりとしない。
    """
    if place.devbase:
        return False
    return bool(identity.cut_off(locations, place.rc_file.parent))


def _zsh_files(home: Path, environ: Mapping[str, str]) -> tuple[Path, ...]:
    return ((Path(environ["ZDOTDIR"]) if environ.get("ZDOTDIR") else home) / ".zshrc",)


def reads_ndf_sh(shell: str) -> bool:
    """`ndf.sh`（bash と zsh の文法）を読めるシェルか。"""
    return shell == "bash" or shell == "zsh"


def startup_files(shell: str, environ: Mapping[str, str]) -> tuple[Path, ...]:
    """1 行を足す起動ファイル。bash は `~/.bashrc` とログインシェルの起動ファイル、zsh は `<ZDOTDIR か ~>/.zshrc`。"""
    home = _home_dir(environ)
    if shell == "zsh":
        return _zsh_files(home, environ)
    login = next((home / name for name in BASH_LOGIN if (home / name).exists()), home / BASH_LOGIN[0])
    return (home / ".bashrc", login)


def _removal_rcs(own: list[dict[str, Any]], environ: Mapping[str, str]) -> tuple[list[Path], list[Path]]:
    """撤去で 1 行を探す起動ファイル（bash と zsh の両方の候補と記録にあるもの）の実体。重なりは除く。

    記録のパスは、記録の `host` がこの端末を見分ける値（`_host`）と同じとき、つまりこの端末で 1 行を足したファイルのときだけ
    加える（設定の同期で届いたほかの端末の記録から、候補の外のファイルを変える対象に加えない）。`own` はこの端末の項目
    （`_own_edits`）。エディタの置き換えの保存で実体が替わっても探せるよう、実体の識別では絞らない（ファイルごと消すとき
    だけ `_made_id` で実体を確かめる）。記録したときは実体のパスだったので、パスのどこかがリンクに替わって解決した先が
    変わっていれば、今の候補から届く実体のときだけ変える（共有の設定を変えない）。届かず外した記録のパスも返す（確かめられなかった）。
    """
    home = _home_dir(environ)
    found = [home / ".bashrc", *(home / name for name in BASH_LOGIN), *_zsh_files(home, environ)]
    out: list[Path] = []
    for path in found:
        real = Path(os.path.realpath(path))
        if real not in out:
            out.append(real)
    moved: list[Path] = []
    for path in sorted({e["path"] for e in own}):
        real = Path(os.path.realpath(path))
        if real in out:
            continue
        if str(real) == os.path.abspath(path):
            out.append(real)
        else:
            moved.append(Path(path))
    return out, moved


def rc_body(bin_dir: Path, claude: bool) -> str:
    """`ndf.sh` の中身。パスはここでだけ `shlex.quote` で引用する。`claude` が偽なら関数を書かない。"""
    lines = [
        MARKER,
        f"_ndf_bin={shlex.quote(str(bin_dir))}",
        f'case ":$PATH:" in *":$_ndf_bin:"*) ;; *) PATH="$_ndf_bin:$PATH"; {SELF_PATH_ENV}="$_ndf_bin"; export {SELF_PATH_ENV} ;; esac',
        "unset _ndf_bin",
    ]
    return "\n".join([*lines, *(FUNCTION_LINES if claude else ())]) + "\n"


def rc_line(rc_file: Path) -> str:
    """起動ファイルに足す 1 行。bash か zsh が読んだときだけ `ndf.sh` を読む。"""
    q = shlex.quote(str(rc_file))
    return f'[ -n "${{BASH_VERSION:-}}${{ZSH_VERSION:-}}" ] && [ -f {q} ] && . {q}  {RC_MARKER}'


def read_text(path: Path) -> str | None:
    """リンクをたどらずに開いた通常のファイルの本文。読めない・リンク・特殊なファイルは None。"""
    got = legacy._read_nofollow(path)
    return None if got is None else got.data.decode("utf-8", errors="replace")


def write_keeping_owner(
    path: Path, data: str | bytes, before_write: Any = None, before_replace: Any = None, exclusive: bool = False
) -> None:
    """一時のファイルを乱数の名前で排他的に作ってから置き換える（`signals.replace_text` の `gid` の経路）。

    元が通常のファイルならその権限と所有グループを保ち、無い（か通常のファイルでない）なら 0600 と自分のグループにする。
    予測できる一時の名前のリンクをたどって、置き換える先でないファイルを切り詰めない。`before_replace` は一時のファイルへ
    書き終えた後、置き換える直前に呼ぶ（読んだときと同じ実体かを確かめ直すのに使う）。`exclusive` なら無いときだけ置く。
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        st = None
    regular = st is not None and stat.S_ISREG(st.st_mode)
    mode, gid = (stat.S_IMODE(st.st_mode), st.st_gid) if regular else (0o600, os.getegid())
    signals.replace_text(path, data, mode=mode, gid=gid, guards=signals.Guards(before_write, before_replace, exclusive))


def _quoted_path(line: str) -> bool:
    """`_ndf_bin=` の右辺が、`rc_body` の書く形（1 つの絶対パスを `shlex.quote` で引用したもの）だけか。"""
    if not line.startswith("_ndf_bin="):
        return False
    value = line.removeprefix("_ndf_bin=")
    try:
        words = shlex.split(value)
    except ValueError:  # noqa: NDF401 ファイル: ndf.sh の閉じない引用はシェルの読む形でないので配った形と違うとみなす
        return False
    return len(words) == 1 and os.path.isabs(words[0]) and shlex.quote(words[0]) == value


def _body_diff(lines: list[str], claude: bool) -> int:
    want = rc_body(Path("/"), claude).splitlines()
    diff = abs(len(want) - len(lines))
    for i, (a, b) in enumerate(zip(want, lines)):
        same = _quoted_path(b) if i == 1 else a == b
        diff += 0 if same else 1
    return diff


# `shipped` の種類のうち、実行ファイルの保存先のスクリプト（表 `entry-legacy` の `where` が `bin` の行。名前で行を決める）
BIN_SCRIPT = "bin-script"


def _legacy_row(path: Path, kind: str) -> str | None:
    """`shipped` の種類（表の行のファイルの名前か `bin-script`）に当たる表 `entry-legacy` の行の id。"""
    name = path.name if kind == BIN_SCRIPT else kind
    found = [r["id"] for r in facts.rows(legacy.TABLE) if r["name"] == name and (kind != BIN_SCRIPT or r["where"] == "bin")]
    return found[0] if found else None


def _sh_form(text: str) -> tuple[bool, int]:
    """読み込み済みの `ndf.sh` の本文が、配った 2 つの形（claude 関数あり・なし）のどちらかと同じかと、近いほうと違う行の数。"""
    best = min(_body_diff(text.splitlines(), claude) for claude in (True, False))
    return best == 0, best


def shipped_form(path: Path, kind: str) -> tuple[bool, int]:
    """中身が NDF の配った形と同じかと、違う行の数。読めないファイルは `(False, 0)`。中身は返りに入れない。"""
    text = read_text(path)
    if text is None:
        return False, 0
    if kind == RC_NAME:
        return _sh_form(text)
    rid = _legacy_row(path, kind)
    if rid is None:
        return False, 0
    environ = os.environ
    return legacy.shipped_lines(text, rid, legacy.known_paths(environ, legacy.config_dirs(environ)))


class Receipt(NamedTuple):
    """uv の `ndf-cli` の導入記録。`state` は `no-env`・`no-receipt`・`ok`。`entries` は読めたときだけ。"""

    state: str
    paths: tuple[Path, ...]
    entries: legacy.Entrypoints | None


def receipt_of(tool_dir: Path) -> Receipt:
    """`<tool_dir>/ndf-cli` の導入記録の `install-path` を読む（記録を開くのはこの 1 回だけ）。"""
    if not os.path.lexists(tool_dir / legacy.UV_TOOL):
        return Receipt("no-env", (), None)
    entries = legacy.uv_entrypoints(tool_dir)
    if entries is None:
        return Receipt("no-receipt", (), None)
    return Receipt("ok", tuple(Path(placed) for _, placed in entries.items), entries)


class Owner(NamedTuple):
    """実行ファイルのパスのオーナー（`absent`・`ndf-cli`・`legacy`・`other`）と `lstat` の識別情報（無ければ None）。"""

    kind: str
    ident: tuple[int, ...] | None


def bin_owner(path: Path, tool_dir: Path, receipt: Receipt) -> Owner:
    """`uv tool install --force` が上書きするパスのオーナー。NDF のもの（`ndf-cli`・`legacy`）でなければ `other`。"""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return Owner("absent", None)
    ident = legacy._inode_state(st)
    if legacy.is_uv_link(path, tool_dir, receipt.entries):
        return Owner("ndf-cli", ident)
    regular = stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    if regular and shipped_form(path, BIN_SCRIPT)[0]:
        return Owner("legacy", ident)
    return Owner("other", ident)


def ndf_dir(place: Place) -> Path:
    """devbase の `<dir>/.ndf`。"""
    return place.rc_file.parent / NDF_DIR


def dir_owner(place: Place) -> str:
    """`<dir>/.ndf` のオーナー（`absent`・`empty`・`owned`（NDF のマーカーがある）・`other`）。読むだけ。"""
    top = ndf_dir(place)
    if not os.path.lexists(top):
        return "absent"
    if top.is_symlink() or not top.is_dir():
        return "other"
    names = os.listdir(top)
    if not names:
        return "empty"
    return OWNED if OWNER_FILE in names and _ndf_marker(top / OWNER_FILE) else "other"


def _owner_mark() -> str:
    return json.dumps({"by": "ndf self install"}, ensure_ascii=False)


def _ndf_marker(path: Path) -> bool:
    """`owner.json` が、リンクでない通常のファイルで、NDF の書く中身か。"""
    got = legacy._read_nofollow(path)
    if got is None:
        return False
    try:
        return json.loads(got.data.decode("utf-8")) == json.loads(_owner_mark())
    except ValueError:  # noqa: NDF401 ファイル: 読めないマーカーは NDF の書いたものと確かめられないので、NDF のものとみなさない
        return False


def _put_mark(path: Path) -> None:
    """マーカーを新しいファイルとして作る（既にあるファイルやリンクを開かない）。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(_owner_mark())


def claim_dir(place: Place) -> bool:
    """錠の中で `.ndf` にオーナーのマーカーを置く。マーカーの無い中身のある `.ndf` には何も書かずに偽。"""
    state = dir_owner(place)
    top = ndf_dir(place)
    if state == "absent":
        tmp = top.with_name(f"{NDF_DIR}.tmp-{uuid.uuid4().hex}")
        tmp.mkdir(mode=0o755)
        _put_mark(tmp / OWNER_FILE)
        os.rename(tmp, top)
        return True
    if state == "empty":
        _put_mark(top / OWNER_FILE)
    return state in ("empty", OWNED)


class PyDir(NamedTuple):
    """`.ndf/python` の直下の専用のディレクトリの名前と実体の番号。"""

    name: str
    dev: int
    ino: int


def _dir_id(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いディレクトリは実体の番号を持たない
        return None
    return (st.st_dev, st.st_ino) if stat.S_ISDIR(st.st_mode) else None


class ForeignPythonDir(OSError):
    """`.ndf/python` がリンクか通常のディレクトリでない（NDF が作ったものと確かめられない）。"""


class BrokenPythonRecord(OSError):
    """`.ndf/python.json` があるが、リンク・読めない・形が違う（NDF の記録と確かめられない）。"""


def python_root_ok(place: Place) -> bool:
    """`.ndf/python` が無いか、リンクでない通常のディレクトリか（リンクの先の中身を使い回し・削除しない）。"""
    try:
        st = os.lstat(place.python_dir)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無ければ NDF が作るので、リンクの先を使う恐れが無い
        return True
    return stat.S_ISDIR(st.st_mode)


def python_dirs(place: Place) -> frozenset[PyDir]:
    """`.ndf/python` の直下のディレクトリ（リンクはたどらない）。"""
    try:
        names = os.listdir(place.python_dir)
    except FileNotFoundError:
        return frozenset()
    found = ((name, _dir_id(place.python_dir / name)) for name in names)
    return frozenset(PyDir(name, *got) for name, got in found if got is not None)


def _py_record_path(place: Place) -> Path:
    return ndf_dir(place) / PYTHON_RECORD


def _write_record(place: Place, data: dict[str, Any]) -> None:
    write_keeping_owner(_py_record_path(place), json.dumps(data, ensure_ascii=False))


def _py_record(place: Place) -> dict[str, Any] | None:
    """`.ndf/python.json`。無ければ空の記録、読めない・リンク・形が違う（`installed`・`pending` の項目を含む）なら None。"""
    path = _py_record_path(place)
    got = legacy._read_nofollow(path)
    if got is None:
        return None if os.path.lexists(path) else {"installed": []}
    try:
        data = json.loads(got.data.decode("utf-8"))
    except ValueError:  # noqa: NDF401 ファイル: 読めない記録は消さない側（None）へ倒す
        return None
    ok = isinstance(data, dict) and isinstance(data.get("installed"), list)
    # 項目が 1 つでも NDF の書く形でなければ、記録全体を確かめられないものとする（壊れた項目を黙って捨てない）
    ok = ok and all(_as_dir(row) is not None for row in data["installed"])
    ok = ok and ("pending" not in data or _as_dir(data["pending"]) is not None)
    return data if ok else None


def python_record_ok(place: Place) -> bool:
    """`.ndf/python.json` が無いか、リンクでない通常のファイルで NDF の記録の形か（偽なら上書きも Python の導入もしない）。"""
    return _py_record(place) is not None


def _as_dir(row: Any) -> PyDir | None:
    """記録の 1 項目。名前が NDF の作る直下の名前（`PY_NAME`）でなければ None（`.ndf/python` の外を指させない）。"""
    name = row.get("name") if isinstance(row, dict) else None
    if isinstance(name, str) and PY_NAME.fullmatch(name) and isinstance(row.get("dev"), int) and isinstance(row.get("ino"), int):
        return PyDir(row["name"], row["dev"], row["ino"])
    return None


def begin_pythons(place: Place) -> Path:
    """uv へ渡す Python の専用のディレクトリ。記録と同じ実体があれば使い回し、無ければ作って `pending` に書く。

    `.ndf/python` がリンクか通常のディレクトリでなければ `ForeignPythonDir`、`.ndf/python.json` があって NDF の記録と
    確かめられなければ `BrokenPythonRecord`（どちらも何も作らず書かない。呼び手は先に `python_root_ok`・`python_record_ok` で止まる）。
    """
    if not python_root_ok(place):
        raise ForeignPythonDir(f"{place.python_dir} がリンクか通常のディレクトリでない")
    data = _py_record(place)
    if data is None:
        raise BrokenPythonRecord(f"{_py_record_path(place)} が NDF の記録と確かめられない")
    for row in reversed(data["installed"]):
        got = _as_dir(row)
        if got is not None and _dir_id(place.python_dir / got.name) == (got.dev, got.ino):
            return place.python_dir / got.name
    place.python_dir.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex
    os.mkdir(place.python_dir / name)
    dev, ino = _dir_id(place.python_dir / name)
    data["pending"] = {"name": name, "dev": dev, "ino": ino, "at": time.time()}
    _write_record(place, data)
    return place.python_dir / name


def record_pythons(place: Place) -> list[PyDir]:
    """`pending` を締める。実体が同じなら `installed` に足し、どちらでも `pending` を消す。足したものを返す。"""
    data = _py_record(place)
    if data is None or "pending" not in data:
        return []
    pending = _as_dir(data.pop("pending"))
    added = []
    if pending is not None and _dir_id(place.python_dir / pending.name) == (pending.dev, pending.ino):
        data["installed"].append(pending._asdict())
        added.append(pending)
    _write_record(place, data)
    return added


def drop_pythons(place: Place, apply: bool, tool_gone: bool) -> list[Leftover]:
    """記録にある NDF の Python を消す（`tool_gone` が真のときだけ）。記録に無いもの・実体の違うものは残す。"""
    if not python_root_ok(place):
        return [Leftover(place.python_dir, "kept", "リンクか通常のディレクトリでないので中を消さない")]
    data = _py_record(place)
    if data is None:
        return [Leftover(_py_record_path(place), "kept", "Python の記録が読めないので消さない")]
    recorded = [d for d in (_as_dir(row) for row in data["installed"]) if d is not None]
    names = {d.name for d in recorded}
    out = [
        Leftover(place.python_dir / d.name, "kept", "NDF が作ったと記録していない")
        for d in sorted(python_dirs(place))
        if d.name not in names
    ]
    keep = []
    for d in recorded:
        path = place.python_dir / d.name
        line = _drop_one(path, d, apply, tool_gone)
        out.append(line)
        if line.action == "kept" and _dir_id(path) == (d.dev, d.ino):
            keep.append(d._asdict())
    if apply and recorded:
        data["installed"] = keep
        _write_record(place, data)
    return out


def _drop_one(path: Path, d: PyDir, apply: bool, tool_gone: bool) -> Leftover:
    if not tool_gone:
        return Leftover(path, "kept", "ツールの環境が残っているので消さない")
    if _dir_id(path) != (d.dev, d.ino):
        return Leftover(path, "kept", "記録と実体が違う（無いか置き換わった）ので消さない")
    if apply:
        try:
            shutil.rmtree(path)
        except OSError as exc:
            return Leftover(path, "kept", f"消せない（{type(exc).__name__}）")
    return Leftover(path, "removed", "NDF の uv が入れた Python")


# --- シェルの設定（ndf.sh と rc の 1 行）


class AclSeen(NamedTuple):
    """macOS の 1 回の `ls` の判定と、そのときの rc の実体と親ディレクトリの (dev, ino, ctime)。"""

    stamp: tuple[tuple[int, int, int], ...]
    ok: bool


class _Record(NamedTuple):
    """導入の記録の 1 回の読み取り。`got` は読んだ本文と実体（無ければ None）、`edits` は項目（無ければ空）。

    `edits` が None なのは、リンク・読めないファイル・解釈できない形のとき（使わず、書き換えもしない）。
    """

    got: Any
    edits: list[dict[str, Any]] | None


def _read_record(place: Place) -> _Record:
    """記録をリンクをたどらずに 1 回だけ読む（撤去の対象の選定も、更新の照合も同じ読み方にする）。"""
    if place.record is None:
        return _Record(None, [])
    got = legacy._read_nofollow(place.record)
    if got is None:
        return _Record(None, None if os.path.lexists(place.record) else [])
    return _Record(got, _parse_edits(got.data))


def _rc_edits(place: Place) -> list[dict[str, Any]]:
    """使える記録の項目。リンク・読めない・解釈できない記録は使わない（空）。"""
    return _read_record(place).edits or []


def _parse_edits(raw: bytes) -> list[dict[str, Any]] | None:
    """記録の本文の項目。JSON でない・形が違う・パスを持たない項目があれば None（記録が無いときと分ける）。"""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    edits = data.get("rc_edits") if isinstance(data, dict) else None
    if not isinstance(edits, list) or not all(isinstance(e, dict) and isinstance(e.get("path"), str) for e in edits):
        return None
    return edits


# 記録の更新を、読んだ後に記録が書き換わったために読み直す回数の上限
EDIT_RETRIES = 3
# 記録を更新できなかったときに残す理由（結果の items に出し、更新できたとは返さない）
KEEP_RECORD = "導入の記録を更新できなかった（リンク・読めない・形が違う・読むたびに書き換わった）。記録を確かめてから打ち直す"
# 記録を先に書けなかったので、起動ファイルに 1 行を足さないとき（撤去が見つけられない追記を作らない）
KEEP_RC_NO_RECORD = (
    "導入の記録を書けないので足さない（撤去が見つけられなくなる）。記録を確かめて打ち直す。"
    "手で足した 1 行は記録に載らず ndf self uninstall では消えないので、撤去のときもこのパスから手で消す。足す 1 行"
)
# 記録の起動ファイルのパスが、記録した後にリンクへ替わって今の候補から届かないとき（リンクの先は変えない）
KEEP_RECORD_MOVED = (
    "導入の記録にあるパスが、記録した後にリンクへ替わり、今の起動ファイルの候補から届かないので変えない。"
    "リンクの先は導入した時のファイルとは限らない。導入した時のファイル（移した先）を探し、記録した次の 1 行を手で消す"
)
# 起動ファイルへの追記が書く途中で失敗し、変わったかが分からないとき（記録は残し、撤去で探せるようにする）
KEEP_RC_PARTIAL = "書く途中で失敗し、1 行の一部が残ったかもしれない。記録は残したので、確かめて直してから打ち直す"
# 作ったと先に記録したが、作った実体を確かめられなかった起動ファイル（ファイルごとは消さない）
KEEP_UNCONFIRMED = "作ったときの実体を記録できていないので、ファイルは消さずに残す"
# 記録した 1 行が残っているが、今の ndf.sh と同じ実体を読む NDF の 1 行と確かめられないとき（変えず、記録も保つ）
KEEP_LINE_UNVERIFIED = (
    "導入が記録した 1 行が残っているが、今の ndf.sh と同じ実体を読むと確かめられないので変えず、記録も残す。"
    "導入した時の XDG_CONFIG_HOME で打ち直すか、次の 1 行を手で消す"
)
# 前の導入の追記が途中で止まり、起動ファイルの末尾に 1 行の一部が残っているとき（足さず・書き直さず、記録も残す）
KEEP_RC_FRAGMENT = (
    "前の導入の追記が途中で止まったかもしれず、末尾が次の 1 行の途中までと同じ形なので、足さず書き直さず記録も残す。"
    "末尾が前の導入の書きかけか、元からあった行かを確かめ、書きかけのときだけ直してから打ち直す（元からあった行は消さない）。1 行"
)
# この端末を見分ける値の元（OS が導入の間変えない machine-id。無ければ端末の名前）
MACHINE_ID_FILES = (Path("/etc/machine-id"), Path("/var/lib/dbus/machine-id"))


# 結果を欠け（incomplete）にする理由（確かめられなかった・記録を更新できなかった）
GAP_REASONS = (KEEP_RECORD, KEEP_RECORD_MOVED, KEEP_RC_PARTIAL, KEEP_LINE_UNVERIFIED, KEEP_RC_FRAGMENT, KEEP_UNSHOWN_DROP)
# 確定するときに引き継がない、前の版が書いた項目のキー（起動ファイルの長さとハッシュを同期される記録に残さない）
DROPPED_KEYS = frozenset({"before", "digest"})


def is_gap(item: Leftover) -> bool:
    """結果を欠け（incomplete）にする項目か（理由の先頭で見る。理由に 1 行やパスを続けるものがある）。"""
    return item.action == "kept" and item.reason.startswith(GAP_REASONS)


def _ours(edit: Mapping[str, Any], path: str) -> bool:
    """この端末が `path` に書いた項目か（同期で届いたほかの端末の同じパスの項目は外さない・置き換えない）。"""
    return edit["path"] == path and edit.get("host") == _host()


def _update_edits(
    place: Place, drop: frozenset[str] = frozenset(), put: Mapping[str, dict[str, Any]] | None = None, first: _Record | None = None
) -> bool:
    """記録を読み直し、この端末の `drop` のパスの項目を外し、`put` の項目でこの端末の同じパスの項目を置き換えて書く。

    本文と実体は 1 回の読み取り（リンクをたどらない）で得る。無ければ排他的に作り、リンク・読めないファイルは変えない。
    変わらなければ書かず、項目が無くなれば記録を消す。置き換える直前（消す直前）に読んだときと同じ実体かを確かめ、
    同期などで書き換わっていれば読み直して今回の変更だけを反映し直す。更新できたか（変更が要らなかったときも真）を返す。
    `first` は呼び手が直前に読んだ記録（1 回目はそれを使い、照合で変わっていたときだけ読み直す）。
    """
    put = put or {}
    for attempt in range(EDIT_RETRIES):
        got, current = first if attempt == 0 and first is not None else _read_record(place)
        if current is None:
            return False
        mine = set(drop) | set(put)
        kept_items = [e for e in current if not any(_ours(e, path) for path in mine)] + list(put.values())
        # 前の版が書いた起動ファイルの長さとハッシュは、どの項目からも外して書く（同期される記録に残さない）
        new = [{k: v for k, v in e.items() if k not in DROPPED_KEYS} for e in kept_items]
        if new == current:
            return True
        try:
            if got is None:
                write_keeping_owner(place.record, json.dumps({"rc_edits": new}, ensure_ascii=False), exclusive=True)
            elif new:
                write_keeping_owner(
                    place.record, json.dumps({"rc_edits": new}, ensure_ascii=False),
                    before_replace=lambda: _same_as_read(place.record, got.ident),
                )  # fmt: skip
            else:
                _same_as_read(place.record, got.ident)
                place.record.unlink()
            return True
        except (Changed, FileExistsError):  # noqa: NDF401 ファイル: 読んだ後に書き換わった記録は読み直して反映し直す
            continue
    return False


def _record_item(place: Place, updated: bool) -> list[Leftover]:
    """記録を更新できなかったときに結果へ出す項目（更新できたときは何も出さない）。"""
    return [] if updated else [Leftover(place.record, "kept", KEEP_RECORD)]


@functools.lru_cache(maxsize=1)
def _host() -> str:
    """この端末を見分ける値。machine-id（無ければ端末の名前）のハッシュの先頭 16 桁で、同期される記録に生の値を残さない。"""
    raw = ""
    for path in MACHINE_ID_FILES:
        try:
            raw = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 無い OS では次の元を使う
            continue
        if raw:
            break
    return hashlib.sha256(f"ndf-self:{raw or socket.gethostname()}".encode()).hexdigest()[:16]


def _sh_judge(place: Place) -> tuple[str, int, Any]:
    """`ndf.sh` を 1 回だけ読んで判定する。状態・配った形と違う行の数と、読んだ本文と実体（`legacy._read_nofollow` の返り。
    無ければ None）を返す。置き換える直前に、この実体と同じかを確かめ直す。"""
    if not os.path.lexists(place.rc_file):
        return "absent", 0, None
    got = legacy._read_nofollow(place.rc_file)
    text = None if got is None else got.data.decode("utf-8", errors="replace")
    if text is None or MARKER not in text:
        return "unmarked", 0, got
    same, diff = _sh_form(text)
    return ("ours" if same else "edited"), diff, got


def ndf_sh_state(place: Place) -> tuple[str, int]:
    """今の `ndf.sh` の状態（`absent`・`unmarked`・`edited`・`ours`）と、配った形と違う行の数。"""
    state, diff, _ = _sh_judge(place)
    return state, diff


def _sh_kept(path: Path, state: str, diff: int) -> Leftover:
    if state == "unmarked":
        return Leftover(path, "kept", "NDF のマーカーが無い（利用者のファイル）ので書かない")
    return Leftover(path, "kept", f"配った形と違う行が {diff} 行ある。NDF の行を手で外す")


def _file_acl_free(real: Path, acl_seen: dict[Any, AclSeen]) -> bool:
    """ファイル自体にアクセス ACL が無いか（親からの継承は見ない）。Linux は拡張属性、macOS は `mac_file_acl_free`。

    macOS の判定は、変える前の表示と変える時で使い回す（ファイルの (dev, ino, ctime) が同じなら `ls` を起動し直さない）。
    `_acl_free`（親も見る判定）と同じ表に、別のキー（パスと "file" の組）で入れる。
    """
    if hasattr(os, "listxattr"):
        return ACL_XATTR not in os.listxattr(real)
    st = os.stat(real)
    stamp = ((st.st_dev, st.st_ino, st.st_ctime_ns),)
    key = (real, "file")
    seen = acl_seen.get(key)
    if seen is None or seen.stamp != stamp:
        seen = AclSeen(stamp, mac_file_acl_free(str(real)) is True)
        acl_seen[key] = seen
    return seen.ok


def _sh_usable(
    place: Place, acl_seen: dict[Path, AclSeen], check_acl: bool, ident: tuple[int, ...] | None = None, reuse: bool = False
) -> str | None:
    """既存の `ndf.sh` を起動ファイルから読ませてよいか。だめなら `kept` の理由、よければ None。

    リンクでない通常のファイルで、オーナーが自分で、グループとほかの利用者に書き込みの権限が無く、`check_acl` なら ACL も
    無いこと。`reuse`（置き換えずにそのまま読ませる）なら ACL はファイル自体だけを見る（`_file_acl_free`）。置き換えるときは
    一時ファイルが親から受け継ぐ ACL も関係するので、親の継承の指定も見る `_acl_free` を使う。`ident`（判定のときに本文を読んだ実体）を渡すと、確かめる前と後で同じ実体かも確かめ、違えば読み直さずに残す
    （本文を確かめた実体と、権限を確かめた実体を同じにする）。確かめる途中の `OSError` は、確かめられないものとして残す。
    """
    try:
        st = os.lstat(place.rc_file)
        if ident is not None and legacy._inode_state(st) != ident:
            return CHANGED
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
            return KEEP_SH
        if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return KEEP_SH_WRITABLE
        if check_acl and not (_file_acl_free(place.rc_file, acl_seen) if reuse else _acl_free(place.rc_file, acl_seen)):
            return KEEP_SH
        if ident is not None and legacy._inode_state(os.lstat(place.rc_file)) != ident:
            return CHANGED
    except OSError:
        return KEEP_SH
    return None


def _put_sh(place: Place, claude: bool, apply: bool, acl_seen: dict[Path, AclSeen]) -> tuple[Leftover, tuple[int, ...] | None]:
    """`ndf.sh` を置き、その結果と、macOS で ACL を確かめずに残したとき（同じ中身）は本文を読んだ実体の識別情報を返す。

    既にあれば `_sh_usable` を満たすときだけ、元の権限と所有グループを保って置き換える（新しくは 0600）。今の中身が置く
    中身と同じなら書き換えない。このとき ACL は Linux ならプロセス内で見て、macOS では見ずに真を返し、起動ファイルへ
    新しく 1 行を足すと決めたときだけ呼び手が確かめる（`_add_lines`）。判定のときに読んだ実体は、置き換える直前に確かめ直す。
    無いと判定したときは既存の名前を上書きしない公開で置き、作った一時ファイルの ACL を公開の前に `_new_sh_guard` で確かめる。
    """
    state, diff, got = _sh_judge(place)
    if state in ("unmarked", "edited"):
        return _sh_kept(place.rc_file, state, diff), None
    body = rc_body(place.bin_dir, claude)
    done = Leftover(place.rc_file, "placed", "PATH" + (" と claude 関数" if claude else "（claude 関数なし）"))
    linux = hasattr(os, "listxattr")
    if got is not None:
        same = got.data == body.encode("utf-8")
        why = _sh_usable(place, acl_seen, check_acl=linux or not same)
        if why is not None:
            return Leftover(place.rc_file, "kept", why), None
        if same:
            return done, (None if linux else got.ident)
    if not apply:
        return (done if got is not None else done._replace(reason=done.reason + NEW_SH_PENDING)), None
    try:
        # 新しく置くときは既存の名前を上書きしない公開にし、判定の後に現れたファイルを残す
        write_keeping_owner(
            place.rc_file,
            body,
            before_write=_inherited_acl_guard if got is not None else _new_sh_guard,
            before_replace=None if got is None else (lambda: _same_as_read(place.rc_file, got.ident)),
            exclusive=got is None,
        )
    except (Changed, FileExistsError):
        return Leftover(place.rc_file, "kept", CHANGED), None
    except AclUnknown:
        return Leftover(place.rc_file, "kept", KEEP_NEW_SH_UNKNOWN), None
    except InheritedAcl:
        return Leftover(place.rc_file, "kept", KEEP_NEW_SH if got is None else KEEP_SH), None
    except OSError:
        return Leftover(place.rc_file, "kept", KEEP_SH), None
    return done, None


def _place_sh(place: Place, claude: bool, apply: bool, acl_seen: dict[Path, AclSeen]) -> Leftover:
    """`ndf.sh` を置く（起動ファイルに 1 行を足さない経路。devbase と、今のシェルが ndf.sh を読めないときの置き直し）。"""
    return _put_sh(place, claude, apply, acl_seen)[0]


def write_rc(
    place: Place,
    claude: bool,
    on_path: bool,
    apply: bool,
    acl_seen: dict[Path, AclSeen],
    shown: Mapping[Path, tuple[Leftover, ...]] | None = None,
) -> list[Leftover]:
    """`ndf.sh` を置くか消すかと、起動ファイルに 1 行を足すかを決め、`apply` ならそのとおりに変える。

    `shown` は変える前の表示（`shown_of`）。渡すと、足す先の実体と同じ実体を指す名前のどれかが表示で足すと示されて
    いないとき（表示では `kept` か候補の外だった）は足さず（`_add_lines`）、消す経路でも表示を超えて変えない（`remove_rc`）。
    """
    if place.devbase:
        return [_place_sh(place, claude, apply, acl_seen)]
    if not claude and on_path:
        return remove_rc(place, apply, acl_seen, shown)
    if not place.shell_rcs:
        # 今のシェルは ndf.sh を読めない。前の導入が置いた NDF の ndf.sh だけを今回の指定で置き直す
        return [_place_sh(place, claude, apply, acl_seen)] if ndf_sh_state(place)[0] == "ours" else []
    sh, pending = _put_sh(place, claude, apply, acl_seen)
    if sh.action != "placed":
        return [sh]
    verify = None if pending is None else (lambda: _sh_usable(place, acl_seen, check_acl=True, ident=pending, reuse=True))
    return _add_lines(place, apply, sh, verify, shown)


def _has_rc_line(data: bytes, line: str) -> bool:
    """起動ファイルの本文（バイト列）に、行の全体が `line` の行があるか（撤去の `_is_line` と同じ比べ方）。"""
    return any(_is_line(row, line) for row in data.splitlines(keepends=True))


def _rc_plan(place: Place, line: str) -> tuple[list[Leftover], list[tuple[Path, Any, list[Path]]]]:
    """各起動ファイルの実体を 1 回だけ読み、読めないもの（手で足す案内）と、足す先の (実体, 読んだ本文, 同じ実体のほかの名前) を返す。

    シンボリックリンクかハードリンクで同じ実体（デバイス番号と inode 番号）を指す起動ファイル（`.bash_profile` が `.bashrc`
    を指すなど）は、書き込みを 1 回にまとめ、ほかの名前は結果に出すために残す（無いファイルはパスで見分ける）。
    実体のリンクの数が、起動ファイルの候補のうちその実体を指す名前の数より多いときは、表示に出せない名前の中身も変わるので
    足さず、共有先を確かめて手で足す案内を、把握した名前すべてに `kept` で出す（既に 1 行があれば変えないので計画に残す）。
    """
    unreadable: list[Leftover] = []
    plan: list[tuple[Path, Any, list[Path]]] = []
    first: dict[Any, list[Path]] = {}
    for real in dict.fromkeys(Path(os.path.realpath(rc)) for rc in place.shell_rcs):
        got = legacy._read_nofollow(real) if os.path.lexists(real) else None
        if got is None and os.path.lexists(real):
            unreadable.append(Leftover(real, "kept", f"読めない。次の 1 行を手で足す: {line}"))
            continue
        key = real if got is None else got.ident[:2]
        if key in first:
            first[key].append(real)
            continue
        first[key] = []
        plan.append((real, got, first[key]))
    hidden = [p for p in plan if p[1] is not None and p[1].ident[-1] > 1 + len(p[2]) and not _has_rc_line(p[1].data, line)]
    for real, _, aliases in hidden:
        unreadable += [Leftover(name, "kept", f"{KEEP_RC_HIDDEN_LINK}: {line}") for name in (real, *aliases)]
    return unreadable, [p for p in plan if p not in hidden]


def _add_lines(
    place: Place, apply: bool, sh: Leftover, verify: Any = None, shown: Mapping[Path, tuple[Leftover, ...]] | None = None
) -> list[Leftover]:
    """起動ファイルに 1 行を足す。各起動ファイルの実体はこのステップで 1 回だけ読み、その本文で足すかを決めて追記する。

    同じ実体を指す起動ファイルは 1 回だけ追記し、ほかの名前も同じ `action` で結果に出す（`_rc_plan`）。`verify` があれば
    （macOS で ACL を確かめずに残した同じ中身の `ndf.sh`）、1 つでも足すと決めたか、読めずに手で足す案内を出すときだけ呼び、
    だめならどれにも足さず案内も出さずに `ndf.sh` を `kept` で返す（確かめていない `ndf.sh` を新しく読ませない）。
    `shown` があれば、足す先の実体を指す名前が 1 つでも表示で足すと示していないとき、その実体には足さず手で足す案内を出す。
    """
    line = rc_line(place.rc_file)
    unreadable, plan = _rc_plan(place, line)
    record = _read_record(place)
    own = {e["path"]: e for e in _own_edits(record.edits or [])}
    # 前の導入の追記が途中で止まり、末尾に断片が見える起動ファイルは、足さず書き直さず、記録も保って欠けにする（断片に重ねない）。
    # 表示との照合より先に見分け、表示でも適用でも同じ理由（欠け）で出す
    stuck = [p for p in plan if (p[1] is None or not _has_rc_line(p[1].data, line)) and _fragment_left(own.get(str(p[0])), p[1], line)]
    fragments = [Leftover(name, "kept", f"{KEEP_RC_FRAGMENT}: {line}") for real, _, aliases in stuck for name in (real, *aliases)]
    plan = [p for p in plan if p not in stuck]
    if shown is not None:
        unshown = [
            p
            for p in plan
            if (p[1] is None or not _has_rc_line(p[1].data, line))
            and not {p[0], *p[2]} <= {path for path, items in shown.items() if any(i.action == "placed" for i in items)}
        ]
        for real, _, aliases in unshown:
            unreadable += [Leftover(name, "kept", f"{KEEP_RC_UNSHOWN}: {line}") for name in (real, *aliases)]
        plan = [p for p in plan if p not in unshown]
    adding = [real for real, got, _ in plan if got is None or not _has_rc_line(got.data, line)]
    why = verify() if verify is not None and (adding or unreadable) else None
    if why is not None:
        return [Leftover(sh.path, "kept", why), *fragments]
    out = [*unreadable, *fragments]
    # 足す前に、足す先と作るかを記録へ書く（書けなければ足さない。撤去が見つけられない追記や、作った事実の欠けを残さない）
    ahead = {
        str(real): {"path": str(real), "created": got is None, "host": _host(), "line": line} for real, got, _ in plan if real in adding
    }
    # 記録が使えない（リンク・読めない・形が違う）と分かっていれば、変える前の表示から足さないと示す（uv の入れ直しの前に止められる）
    if ahead and (record.edits is None or (apply and not _update_edits(place, put=ahead, first=record))):
        out += _record_item(place, False)
        for real, _, aliases in [p for p in plan if p[0] in adding]:
            out += [Leftover(name, "kept", f"{KEEP_RC_NO_RECORD}: {line}") for name in (real, *aliases)]
        plan = [p for p in plan if p[0] not in adding]
        ahead = {}
    put: dict[str, dict[str, Any]] = {}
    failed: set[str] = set()
    for real, got, aliases in plan:
        try:
            created = _append_rc_line(real, line, apply, got)
        except (Changed, FileExistsError):
            item = Leftover(real, "kept", f"{CHANGED}。または次の 1 行を手で足す: {line}")
        except PartialWrite:
            # 変わったかが分からないので、先に書いた項目は外さない（撤去が探せる）
            item = Leftover(real, "kept", KEEP_RC_PARTIAL)
            out.append(item)
            continue
        except OSError as exc:
            item = Leftover(real, "kept", f"書けない（{type(exc).__name__}）。次の 1 行を手で足す: {line}")
        else:
            if created is not None:
                # 足した後の実体の識別（作ったときは更新時刻も）で、先に書いた項目を置き換える
                put[str(real)] = {**ahead.get(str(real), {"path": str(real)}), **created}
            elif apply and str(real) in own and _file_id(own[str(real)].get("file")) is None:
                # 前の導入が足した後、確定の前に止まった項目を、今の実体で確定する。作った時の実体は確かめられないので made は
                # 書かず、撤去は 1 行だけを除く（中断の後に利用者が作り直したファイルを消さない）
                kept_keys = {k: v for k, v in own[str(real)].items() if k not in DROPPED_KEYS}
                put[str(real)] = {**kept_keys, "host": _host(), "file": list(got.ident[:2])}
            item = Leftover(real, "placed", f"足す 1 行: {line}")
        if item.action == "kept" and str(real) in ahead:
            failed.add(str(real))
        out.append(item)
        out.extend(Leftover(alias, item.action, f"{real} と同じ実体。{item.reason}") for alias in aliases)
    if apply and (put or failed or _has_dropped_keys(record.edits)):
        out += _record_item(place, _update_edits(place, drop=frozenset(failed), put=put))
    return [sh, *out]


def _appended(head: bytes, line: str) -> bytes:
    """`head` の末尾へ 1 行を足すときに書くバイト列（末尾に改行が無ければ改行から）。"""
    return (b"\n" if head and not head.endswith(b"\n") else b"") + line.encode("utf-8") + b"\n"


def _fragment_left(entry: Mapping[str, Any] | None, got: Any, line: str) -> bool:
    """確定していないこの端末の項目の起動ファイルの末尾に、追記が途中で止まった 1 行の一部が見えるか。

    NDF は末尾にだけ追記するので、最後の改行より後ろが、記録した 1 行（無ければ今の 1 行）の途中までのときだけ真。
    断片を照らすための中身の写しやハッシュは記録へ書かない（同期される記録に起動ファイルの中身の手がかりを残さない）。
    """
    if entry is None or got is None or _file_id(entry.get("file")) is not None:
        return False
    tail = got.data.rsplit(b"\n", 1)[-1]
    full = (entry["line"] if isinstance(entry.get("line"), str) else line).encode("utf-8")
    return bool(tail) and tail != full and full.startswith(tail)


def _append_rc_line(real: Path, line: str, apply: bool, got: Any) -> dict[str, Any] | None:
    """実体の末尾へ 1 行を足す。足したら記録の項目を、既にあれば None を返す。

    項目は `created`（新しく作ったか）・書いた端末を見分ける値 `host`（`_host`）・書いた後の実体の識別 `file`（`[st_dev, st_ino]`）と、
    作ったときは書いた後の更新時刻 `made`（`st_mtime_ns`）。撤去は `host` でこの端末の記録かを、`file` と `made` で
    作ったファイルのまま（作り直されていない・書き換わっていない）かを見分け、ファイルごと消すかを決める。

    `got` はこのステップで読んだ本文と実体（`legacy._read_nofollow` の返り。無いファイルは None）。既にあるファイルは、
    リンクをたどらずに開いた実体が読んだときと同じかを確かめてから追記し、違えば `Changed`（読んだ後の保存で末尾の改行が
    変わっていても、既存の最終行に続けて書かない）。無いファイルは排他的に作り、既にあれば `FileExistsError`（作ったと記録しない）。
    """
    if got is not None and _has_rc_line(got.data, line):
        return None
    if not apply:
        return {"created": got is None}
    data = _appended(b"" if got is None else got.data, line)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if got is None:
        real.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(real, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o666)
    else:
        fd = os.open(real, os.O_WRONLY | os.O_APPEND | nofollow)
        if legacy._inode_state(os.fstat(fd)) != got.ident:
            os.close(fd)
            raise Changed(str(real))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            st = os.fstat(handle.fileno())
    except OSError as exc:
        raise PartialWrite(str(real)) from exc
    item: dict[str, Any] = {"created": got is None, "host": _host(), "file": [st.st_dev, st.st_ino]}
    # 撤去がファイルごと消すのは、作った実体のまま書き換わっていないときだけ（inode の再利用・同期された記録で利用者のファイルを消さない）
    return {**item, "made": st.st_mtime_ns} if got is None else item


class RcItem(Leftover):
    """起動ファイルの行を除くか残すかの項目。そのとき見えていた NDF の行 `lines` と、ファイルごと消すか `whole` を持つ。

    変える前の表示と適用は、表示の文でなくこの値で同じ行を照らす（表示の文を変えても、除く対象が変わらない）。
    `ndf.sh` そのものの削除の項目（ただの `Leftover`）とは型で分け、同じパスでも別の操作として扱う。
    """

    lines: tuple[str, ...]
    whole: bool


def _rc_item(path: Path, action: str, reason: str, lines: tuple[str, ...], whole: bool = False) -> RcItem:
    item = RcItem(path, action, reason)
    item.lines, item.whole = lines, whole
    return item


def _dropping(path: Path, lines: tuple[str, ...], whole: bool, note: str = "") -> RcItem:
    """除くと示す項目を組む。理由の文はここでだけ組み、照合には使わない。"""
    joined = "・".join(lines)
    reason = (f"{DROP_WHOLE}: {joined}" if whole else f"除く 1 行: {joined}") + (f"。{note}" if note else "")
    return _rc_item(path, "removed", reason, lines, whole)


def shown_of(items: list[Leftover]) -> dict[Path, tuple[Leftover, ...]]:
    """変える前の表示の、パスごとの項目の並び（同じパスの `ndf.sh` の削除と起動ファイルの行の項目を分けて持つ）。

    適用はこれを超えて変えない。表示に無いパス・行は、表示の後に現れたものとして扱う。
    """
    out: dict[Path, tuple[Leftover, ...]] = {}
    for item in items:
        out[item.path] = (*out.get(item.path, ()), item)
    return out


def _sh_shown(shown: Mapping[Path, tuple[Leftover, ...]], rc_file: Path) -> bool:
    """表示が `ndf.sh` そのものを消すと示したか（同じパスの起動ファイルの行の項目は根拠にしない）。"""
    return any(i.action == "removed" and not isinstance(i, RcItem) for i in shown.get(rc_file, ()))


def remove_rc(
    place: Place, apply: bool, acl_seen: dict[Path, AclSeen], shown: Mapping[Path, tuple[Leftover, ...]] | None = None
) -> list[Leftover]:
    """NDF の `ndf.sh` が配った形と同じなら消し、devbase でなければ起動ファイルから rc の 1 行を除く。

    `shown` は変える前の表示（`shown_of`）。渡すと、表示で消す・除くと示したものだけを変え、ファイルごと消すのは
    表示で `DROP_WHOLE` と示した起動ファイルだけにし、除くのは表示に出した行だけにする。表示に無かったものは変えずに `kept` で出す。
    """
    out = []
    state, diff = ndf_sh_state(place)
    if state in ("unmarked", "edited"):
        out.append(_sh_kept(place.rc_file, state, diff))
    elif state == "ours" and shown is not None and not _sh_shown(shown, place.rc_file):
        out.append(Leftover(place.rc_file, "kept", KEEP_UNSHOWN_DROP))
    elif state == "ours":
        if apply:
            place.rc_file.unlink()
        out.append(Leftover(place.rc_file, "removed", "配った形と同じ"))
    if not place.devbase:
        out += _drop_lines(place, apply, acl_seen, dict(os.environ), shown)
    return out


def _drop_lines(
    place: Place,
    apply: bool,
    acl_seen: dict[Path, AclSeen],
    environ: Mapping[str, str],
    shown: Mapping[Path, tuple[Leftover, ...]] | None = None,
) -> list[Leftover]:
    line = rc_line(place.rc_file)
    # 記録はこの段で 1 回だけ読む（対象の選定・ファイルごと消すかの判定に同じ読み取りを使う）
    edits = _read_record(place).edits
    # 使えない記録（リンク・読めない・形が違う）は対象に加えず、確かめられなかったことを欠けに出す（無い記録とは分ける）
    out = _record_item(place, edits is not None)
    own = _own_edits(edits or [])
    # この端末で作ったと記録し、実体の識別と更新時刻が作ったときのままのものだけを、空になったら消してよい
    created = {e["path"]: _made_id(e) for e in own if e.get("created") is True}
    unconfirmed = {e["path"] for e in own if e.get("created") is True and _made_id(e) is None}
    # 導入が記録した 1 行。今の ndf.sh と同じ実体を読む NDF の 1 行と確かめられたものだけを、今の 1 行と一緒に除く
    entries = {e["path"]: e for e in own}
    recorded = {e["path"]: _ndf_line(e.get("line"), place.rc_file) or line for e in own}
    # 記録した 1 行がもう無いこの端末の項目（前の撤去の記録の更新が失敗した）も、打ち直しで外す
    gone: set[str] = set()
    # 確かめられないので記録を保つ項目（記録した 1 行を確かめられない・追記が途中で止まった）
    keep: set[str] = set()
    found, moved = _removal_rcs(own, environ)
    out += [Leftover(path, "kept", f"{KEEP_RECORD_MOVED}: {entries[str(path)].get('line', line)}") for path in moved]
    for real in found:
        lines = tuple(dict.fromkeys((line, recorded.get(str(real), line))))
        got = legacy._read_nofollow(real)
        entry = entries.get(str(real))
        raw = entry.get("line") if entry is not None else None
        if got is not None and isinstance(raw, str) and raw not in lines and _has_rc_line(got.data, raw):
            out.append(Leftover(real, "kept", f"{KEEP_LINE_UNVERIFIED}: {raw}"))
            keep.add(str(real))
        if _fragment_left(entry, got, line):
            out.append(Leftover(real, "kept", f"{KEEP_RC_FRAGMENT}: {raw if isinstance(raw, str) else line}"))
            keep.add(str(real))
        if got is None or not any(_has_rc_line(got.data, one) for one in lines):
            if entry is not None and str(real) not in keep and (not os.path.lexists(real) or got is not None):
                gone.add(str(real))
            continue
        same = created.get(str(real)) == (got.ident[0], got.ident[1], got.ident[3])
        present = tuple(one for one in lines if _has_rc_line(got.data, one))
        note = KEEP_UNCONFIRMED if str(real) in unconfirmed else ""
        whole = same
        if shown is not None:
            planned = [i for i in shown.get(real, ()) if isinstance(i, RcItem)]
            seen = {one for i in planned for one in i.lines}
            # 表示の後に見つかった行は、ほかの行を除けるか・表示で残すとしたかによらず除かず、残したことを欠けで出す
            out += [Leftover(real, "kept", f"{KEEP_UNSHOWN_DROP}: {one}") for one in present if one not in seen]
            dropping = next((i for i in planned if i.action == "removed"), None)
            if dropping is None:
                if planned:
                    # 表示で残すと示した起動ファイルは変えない。表示どおり残す理由があればそれを、無ければ変わったことを出す
                    shown_lines = tuple(one for one in present if one in seen)
                    item = _drop_line(real, got, shown_lines or present, False, acl_seen, same, note)
                    out.append(item if item.action == "kept" else Leftover(real, "kept", f"{KEEP_UNSHOWN_DROP}: {'・'.join(shown_lines)}"))
                keep.add(str(real))
                continue
            # 適用は、表示で除くと示した行のうち、今も行の全体が同じでそこにある行だけを 1 行ずつ照らして除く
            # （表示の後に同期された記録で、除く行を増やさない）
            lines = tuple(one for one in dropping.lines if one in present)
            whole = same and dropping.whole
        else:
            lines = present
        if any(one not in lines for one in present):
            # 除かずに残る NDF の行がある間は、記録を外さない（打ち直しの撤去が見つけられる）
            keep.add(str(real))
        if lines:
            out.append(_drop_line(real, got, lines, apply, acl_seen, whole, note))
    dropped = frozenset((gone | {str(o.path) for o in out if o.action == "removed"}) - keep)
    if apply and (dropped or _has_dropped_keys(edits)):
        # 外す項目が無くても、前の版が残した長さとハッシュは書き直して外す
        out += _record_item(place, _update_edits(place, drop=dropped))
    return out


def _has_dropped_keys(edits: list[dict[str, Any]] | None) -> bool:
    """記録の項目に、前の版が残した起動ファイルの長さとハッシュ（`DROPPED_KEYS`）があるか。"""
    return any(DROPPED_KEYS & e.keys() for e in edits or [])


def _ndf_line(text: Any, rc_file: Path) -> str | None:
    """記録した 1 行が、`rc_file` と同じ実体の `ndf.sh` を読む NDF の 1 行（`rc_line` の形）ならその行。違えば None。"""
    if not isinstance(text, str) or not text.endswith(RC_MARKER):
        return None
    try:
        words = shlex.split(text, comments=True)
    except ValueError:  # noqa: NDF401 入力: 引用の閉じない行は NDF の 1 行でない
        return None
    if len(words) < 8 or rc_line(Path(words[7])) != text:
        return None
    return text if os.path.realpath(words[7]) == os.path.realpath(rc_file) else None


def _own_edits(edits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """この端末が書いた記録の項目。"""
    return [e for e in edits if e.get("host") == _host()]


def _file_id(value: Any) -> list[int] | None:
    """記録の `file`（`[st_dev, st_ino]`）。形が違えば None。"""
    ok = isinstance(value, list) and len(value) == 2 and all(_is_int(v) for v in value)
    return value if ok else None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _made_id(edit: Mapping[str, Any]) -> tuple[int, int, int] | None:
    """作った起動ファイルの記録の (st_dev, st_ino, 作ったときの st_mtime_ns)。どれかが無いか形が違えば None（消さない）。"""
    file, made = _file_id(edit.get("file")), edit.get("made")
    return None if file is None or not _is_int(made) else (file[0], file[1], made)


def _is_line(row: bytes, line: str) -> bool:
    """バイト列の 1 行（行末の LF・CRLF・CR を含みうる）が、行末を除いて `line` と同じか。"""
    return row.removesuffix(b"\n").removesuffix(b"\r") == line.encode("utf-8")


def _rc_without(data: bytes, *lines: str) -> bytes:
    """行の全体が `lines` のどれかと同じ行だけを、その行末の改行と一緒に除く。ほかの行のバイトは変えない。"""
    return b"".join(row for row in data.splitlines(keepends=True) if not any(_is_line(row, line) for line in lines))


class Changed(OSError):
    """読んだ後に、置き換える rc が別の実体に替わったか書き換わった。"""


class PartialWrite(OSError):
    """起動ファイルを開いた後、書く途中で失敗した（一部が書かれたかもしれない）。"""


def _same_as_read(real: Path, ident: tuple[int, ...]) -> None:
    try:
        now = legacy._inode_state(os.lstat(real))
    except FileNotFoundError as exc:
        raise Changed(str(real)) from exc
    if now != ident:
        raise Changed(str(real))


def _drop_line(
    real: Path, got: Any, lines: tuple[str, ...], apply: bool, acl_seen: dict[Path, AclSeen], created: bool, note: str = ""
) -> Leftover:
    """`got`（`legacy._read_nofollow` の読んだ本文と実体）から 1 行を除く。一時のファイルへ書き終えた後、置き換える直前（消すときは
    消す直前）に、読んだときと同じ実体かを確かめ直し、違えば残す。ハードリンクで共有する実体は、置き換えるとこの名前だけが
    別の実体になってリンクが切れるので、変えずに手で消す案内を出す（ACL の確認より先に見て、macOS で `ls` を起動しない）。"""
    lines = tuple(one for one in lines if _has_rc_line(got.data, one))
    st = os.stat(real)
    if st.st_uid == os.geteuid() and st.st_nlink > 1:
        return _rc_item(real, "kept", KEEP_RC_LINKED, lines)
    if st.st_uid != os.geteuid() or not _acl_free(real, acl_seen):
        return _rc_item(real, "kept", KEEP_RC, lines)
    rest = _rc_without(got.data, *lines)
    whole = created and not rest
    if not apply:
        return _dropping(real, lines, whole, note)
    try:
        if whole:
            _same_as_read(real, got.ident)
            real.unlink()
            return _dropping(real, lines, True, note)
        signals.replace_text(
            real,
            rest,
            mode=stat.S_IMODE(st.st_mode),
            gid=st.st_gid,
            guards=signals.Guards(_inherited_acl_guard, lambda: _same_as_read(real, got.ident)),
        )
    except Changed:
        return Leftover(real, "kept", CHANGED)
    except OSError:
        return Leftover(real, "kept", KEEP_RC)
    return _dropping(real, lines, False, note)


class InheritedAcl(PermissionError):
    """置き換えの一時ファイルが、親ディレクトリのデフォルト ACL を受け継いだ。"""


class AclUnknown(PermissionError):
    """置き換えの一時ファイルが ACL を受け継いだかを確かめられなかった（`ls` を起動できない・出力の形が違う）。"""


def _inherited_acl_guard(fd: int, tmp: str = "") -> None:
    """Linux: 一時ファイルがアクセス ACL を受け継いでいれば、本文を書く前に止める。"""
    if hasattr(os, "listxattr") and ACL_XATTR in os.listxattr(fd):
        raise InheritedAcl("置き換えの一時ファイルが ACL を受け継いだ")


def _acl_stamp(real: Path) -> tuple[tuple[int, int, int], ...]:
    return tuple((st.st_dev, st.st_ino, st.st_ctime_ns) for st in (os.stat(real), os.stat(real.parent)))


def _acl_free(real: Path, acl_seen: dict[Path, AclSeen]) -> bool:
    """元のファイルにアクセス ACL が無いか（macOS は親ディレクトリに継承の指定（file_inherit）の ACL も無いか）。"""
    if hasattr(os, "listxattr"):
        return ACL_XATTR not in os.listxattr(real)
    stamp = _acl_stamp(real)
    seen = acl_seen.get(real)
    if seen is None or seen.stamp != stamp:
        seen = AclSeen(stamp, mac_acl_free(real))
        acl_seen[real] = seen
    return seen.ok


def _mac_ls(paths: list[Path]) -> dict[str, list[str]] | None:
    """macOS の `/bin/ls -lde <paths>` の 1 回の出力を、見出しの行ごとの ACL の項目の行に分ける。起動できなければ None。"""
    try:
        out = subprocess.run([MAC_LS, "-lde", *map(str, paths)], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.SubprocessError):  # noqa: NDF401 外部コマンド: 確かめられなければ ACL があるものとして置き換えない
        return None
    blocks: dict[str, list[str]] = {}
    head = None
    for row in out.splitlines():
        if row.startswith(" ") and head is not None:
            blocks[head].append(row)
        else:
            head = row
            blocks[head] = []
    return blocks


def mac_acl_free(real: Path) -> bool:
    """macOS の `/bin/ls -lde <rc> <親>` の 1 回の出力で、rc に ACL が無く、親に `file_inherit` の項目が無いかを判定する。"""
    blocks = _mac_ls([real, real.parent])
    if blocks is None:
        return False
    files = [h for h in blocks if h.endswith(f" {real}")]
    parents = [h for h in blocks if h.endswith(f" {real.parent}")]
    if len(files) != 1 or len(parents) != 1 or len(files[0].split()[0]) < 10:
        return False
    return files[0].split()[0][10:11] != "+" and not any("file_inherit" in row for row in blocks[parents[0]])


def mac_file_acl_free(tmp: str) -> bool | None:
    """macOS の `/bin/ls -lde <path>` の 1 回の出力で、そのファイル自体に ACL が無いか（権限の欄の 11 文字目が `+` でない）。

    ACL があれば偽、確かめられない（起動できない・出力の形が違う）なら None。親ディレクトリの継承の指定は見ない。
    新しく置く一時ファイル（受け継いだ ACL）と、既存の `ndf.sh` をそのまま読ませるとき（置き換えないので継承は関係しない）に使う。
    """
    blocks = _mac_ls([Path(tmp)])
    heads = [] if blocks is None else [h for h in blocks if h.endswith(f" {tmp}")]
    if len(heads) != 1 or len(heads[0].split()[0]) < 10:
        return None
    return heads[0].split()[0][10:11] != "+"


def _new_sh_guard(fd: int, tmp: str) -> None:
    """新しく置く `ndf.sh` の一時ファイルが ACL を受け継いでいれば、本文を書く前に止める（公開しない）。

    Linux は記述子の拡張属性、macOS は作った一時ファイルそのものを `ls -lde` で見る。親や祖先の ACL から推測しないので、
    置く先がリンクの先のディレクトリでも、ディレクトリにだけ継承する ACL でも、確かめた後に ACL が変わっても、実際の結果で決まる。
    """
    _inherited_acl_guard(fd, tmp)
    if hasattr(os, "listxattr"):
        return
    free = mac_file_acl_free(tmp)
    if free is None:
        raise AclUnknown("置く ndf.sh の一時ファイルが ACL を受け継いだかを確かめられない")
    if not free:
        raise InheritedAcl("置く ndf.sh の一時ファイルが ACL を受け継いだ")
