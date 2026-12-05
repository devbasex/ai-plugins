"""`ndf self` の保存先とシェルの設定のファイル、保存先のオーナーと NDF が入れた Python の記録（#5214 の決定 4・10・11）。

devbase（`DEVBASE_SHELLRC_DIR` がディレクトリを指す）では、ツール・実行ファイル・Python を `<dir>/.ndf` の下へ、PATH と `claude`
関数を `<dir>/ndf.sh` へ置く。それ以外では uv の既定の保存先を使い、`<XDG_CONFIG_HOME か ~/.config>/ndf/ndf.sh` を置いて、bash・zsh の
起動ファイルにそれを読む 1 行を足す。既存のファイルの中身は判定のためにだけ読み、返りと例外の文に入れない。
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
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
KEEP_RC = "所有者か ACL を保ったまま置き換えられない。`" + RC_MARKER.removeprefix("# ").split("（")[0] + "` の 1 行を手で消す"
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


def _xdg(environ: Mapping[str, str], name: str, fallback: str) -> Path:
    return Path(environ[name]) if environ.get(name) else _home_dir(environ) / fallback


def self_place(environ: Mapping[str, str]) -> Place:
    """環境から保存先を決める。devbase でなければツールと実行ファイルの保存先は None（呼び手が uv に聞く）。"""
    shellrc = environ.get("DEVBASE_SHELLRC_DIR")
    if shellrc and Path(shellrc).is_dir():
        base = Path(shellrc)
        ndf = base / NDF_DIR
        return Place(ndf / "tools", ndf / "bin", ndf / "python", base / RC_NAME, (), base / ".ndf-self.lock", None)
    state = _xdg(environ, "XDG_STATE_HOME", ".local/state") / identity.FINAL_NAME
    shell = Path(environ["SHELL"]).name if environ.get("SHELL") else ""
    rcs = startup_files(shell, environ) if reads_ndf_sh(shell) else ()
    rc_file = _xdg(environ, "XDG_CONFIG_HOME", ".config") / identity.FINAL_NAME / RC_NAME
    return Place(None, None, None, rc_file, rcs, state / "self.lock", state / SELF_RECORD)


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


def _removal_rcs(place: Place, environ: Mapping[str, str]) -> list[Path]:
    """撤去で 1 行を探す起動ファイル（bash と zsh の両方の候補と記録にあるもの）の実体。重なりは除く。"""
    home = _home_dir(environ)
    found = [home / ".bashrc", *(home / name for name in BASH_LOGIN), *_zsh_files(home, environ)]
    found += [Path(edit["path"]) for edit in _rc_edits(place)]
    out: list[Path] = []
    for path in found:
        real = Path(os.path.realpath(path))
        if real not in out:
            out.append(real)
    return out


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


def _body_diff(lines: list[str], claude: bool) -> int:
    want = rc_body(Path("/"), claude).splitlines()
    diff = abs(len(want) - len(lines))
    for i, (a, b) in enumerate(zip(want, lines)):
        same = b.startswith("_ndf_bin=") if i == 1 else a == b
        diff += 0 if same else 1
    return diff


# `shipped` の種類のうち、実行ファイルの保存先のスクリプト（表 `entry-legacy` の `where` が `bin` の行。名前で行を決める）
BIN_SCRIPT = "bin-script"


def _legacy_row(path: Path, kind: str) -> str | None:
    """`shipped` の種類（表の行のファイルの名前か `bin-script`）に当たる表 `entry-legacy` の行の id。"""
    name = path.name if kind == BIN_SCRIPT else kind
    found = [r["id"] for r in facts.rows(legacy.TABLE) if r["name"] == name and (kind != BIN_SCRIPT or r["where"] == "bin")]
    return found[0] if found else None


def shipped_form(path: Path, kind: str) -> tuple[bool, int]:
    """中身が NDF の配った形と同じかと、違う行の数。読めないファイルは `(False, 0)`。中身は返りに入れない。"""
    text = read_text(path)
    if text is None:
        return False, 0
    if kind == RC_NAME:
        best = min(_body_diff(text.splitlines(), claude) for claude in (True, False))
        return best == 0, best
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
    return OWNED if OWNER_FILE in names and (top / OWNER_FILE).is_file() else "other"


def _owner_mark() -> str:
    return json.dumps({"by": "ndf self install"}, ensure_ascii=False)


def claim_dir(place: Place) -> bool:
    """錠の中で `.ndf` にオーナーのマーカーを置く。マーカーの無い中身のある `.ndf` には何も書かずに偽。"""
    state = dir_owner(place)
    top = ndf_dir(place)
    if state == "absent":
        tmp = top.with_name(f"{NDF_DIR}.tmp-{uuid.uuid4().hex}")
        tmp.mkdir(mode=0o755)
        (tmp / OWNER_FILE).write_text(_owner_mark(), encoding="utf-8")
        os.rename(tmp, top)
        return True
    if state == "empty":
        (top / OWNER_FILE).write_text(_owner_mark(), encoding="utf-8")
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


def _py_record(place: Place) -> dict[str, Any] | None:
    """`.ndf/python.json`。無ければ空の記録、読めない・形が違えば None。"""
    try:
        data = json.loads(_py_record_path(place).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"installed": []}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 読めない記録は消さない側（None）へ倒す
        return None
    ok = isinstance(data, dict) and isinstance(data.get("installed"), list)
    return data if ok else None


def _as_dir(row: Any) -> PyDir | None:
    if isinstance(row, dict) and isinstance(row.get("name"), str) and isinstance(row.get("dev"), int) and isinstance(row.get("ino"), int):
        return PyDir(row["name"], row["dev"], row["ino"])
    return None


def begin_pythons(place: Place) -> Path:
    """uv へ渡す Python の専用のディレクトリ。記録と同じ実体があれば使い回し、無ければ作って `pending` に書く。"""
    data = _py_record(place)
    data = {"installed": []} if data is None else data
    for row in reversed(data["installed"]):
        got = _as_dir(row)
        if got is not None and _dir_id(place.python_dir / got.name) == (got.dev, got.ino):
            return place.python_dir / got.name
    place.python_dir.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex
    os.mkdir(place.python_dir / name)
    dev, ino = _dir_id(place.python_dir / name)
    data["pending"] = {"name": name, "dev": dev, "ino": ino, "at": time.time()}
    signals.replace_json(_py_record_path(place), data)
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
    signals.replace_json(_py_record_path(place), data)
    return added


def drop_pythons(place: Place, apply: bool, tool_gone: bool) -> list[Leftover]:
    """記録にある NDF の Python を消す（`tool_gone` が真のときだけ）。記録に無いもの・実体の違うものは残す。"""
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
        signals.replace_json(_py_record_path(place), data)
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


def _rc_edits(place: Place) -> list[dict[str, Any]]:
    if place.record is None:
        return []
    try:
        data = json.loads(place.record.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return []
    edits = data.get("rc_edits") if isinstance(data, dict) else None
    return [e for e in edits if isinstance(e, dict) and isinstance(e.get("path"), str)] if isinstance(edits, list) else []


def _save_edits(place: Place, edits: list[dict[str, Any]]) -> None:
    place.record.parent.mkdir(parents=True, exist_ok=True)
    signals.replace_json(place.record, {"rc_edits": edits})


def ndf_sh_state(place: Place) -> tuple[str, int]:
    """今の `ndf.sh` の状態（`absent`・`unmarked`・`edited`・`ours`）と、配った形と違う行の数。"""
    if not os.path.lexists(place.rc_file):
        return "absent", 0
    text = read_text(place.rc_file)
    if text is None or MARKER not in text:
        return "unmarked", 0
    same, diff = shipped_form(place.rc_file, RC_NAME)
    return ("ours" if same else "edited"), diff


def _sh_kept(path: Path, state: str, diff: int) -> Leftover:
    if state == "unmarked":
        return Leftover(path, "kept", "NDF のマーカーが無い（利用者のファイル）ので書かない")
    return Leftover(path, "kept", f"配った形と違う行が {diff} 行ある。NDF の行を手で外す")


def _place_sh(place: Place, claude: bool, apply: bool) -> Leftover:
    state, diff = ndf_sh_state(place)
    if state in ("unmarked", "edited"):
        return _sh_kept(place.rc_file, state, diff)
    if apply:
        signals.replace_text(place.rc_file, rc_body(place.bin_dir, claude), mode=0o644)
    return Leftover(place.rc_file, "placed", "PATH" + (" と claude 関数" if claude else "（claude 関数なし）"))


def write_rc(place: Place, claude: bool, on_path: bool, apply: bool, acl_seen: dict[Path, AclSeen]) -> list[Leftover]:
    """`ndf.sh` を置くか消すかと、起動ファイルに 1 行を足すかを決め、`apply` ならそのとおりに変える。"""
    if place.devbase:
        return [_place_sh(place, claude, apply)]
    if not claude and on_path:
        return remove_rc(place, apply, acl_seen)
    if not place.shell_rcs:
        # 今のシェルは ndf.sh を読めない。前の導入が置いた NDF の ndf.sh だけを今回の指定で置き直す
        return [_place_sh(place, claude, apply)] if ndf_sh_state(place)[0] == "ours" else []
    sh = _place_sh(place, claude, apply)
    if sh.action != "placed":
        return [sh]
    return [sh, *_add_lines(place, apply)]


def _add_lines(place: Place, apply: bool) -> list[Leftover]:
    line = rc_line(place.rc_file)
    edits = _rc_edits(place)
    out = []
    for rc in place.shell_rcs:
        real = Path(os.path.realpath(rc))
        try:
            got = _append_rc_line(real, line, apply)
        except OSError as exc:
            out.append(Leftover(real, "kept", f"書けない（{type(exc).__name__}）。次の 1 行を手で足す: {line}"))
            continue
        if got is not None and all(e["path"] != str(real) for e in edits):
            edits.append({"path": str(real), "created": got})
        out.append(Leftover(real, "placed", f"足す 1 行: {line}"))
    if apply:
        _save_edits(place, edits)
    return out


def _append_rc_line(real: Path, line: str, apply: bool) -> bool | None:
    """実体の末尾へ 1 行を足す。足したら作ったか（新しいファイルか）を、既にあれば None を返す。"""
    created = not real.exists()
    text = "" if created else real.read_text(encoding="utf-8", errors="replace")
    if line in text.splitlines():
        return None
    if apply:
        real.parent.mkdir(parents=True, exist_ok=True)
        with open(real, "a", encoding="utf-8") as handle:
            handle.write(("\n" if text and not text.endswith("\n") else "") + line + "\n")
    return created


def remove_rc(place: Place, apply: bool, acl_seen: dict[Path, AclSeen]) -> list[Leftover]:
    """NDF の `ndf.sh` が配った形と同じなら消し、devbase でなければ起動ファイルから rc の 1 行を除く。"""
    out = []
    state, diff = ndf_sh_state(place)
    if state in ("unmarked", "edited"):
        out.append(_sh_kept(place.rc_file, state, diff))
    elif state == "ours":
        if apply:
            place.rc_file.unlink()
        out.append(Leftover(place.rc_file, "removed", "配った形と同じ"))
    if not place.devbase:
        out += _drop_lines(place, apply, acl_seen, dict(os.environ))
    return out


def _drop_lines(place: Place, apply: bool, acl_seen: dict[Path, AclSeen], environ: Mapping[str, str]) -> list[Leftover]:
    line = rc_line(place.rc_file)
    created = {e["path"] for e in _rc_edits(place) if e.get("created") is True}
    out = []
    for real in _removal_rcs(place, environ):
        text = read_text(real)
        if text is None or line not in text.splitlines(keepends=False):
            continue
        out.append(_drop_line(real, text, line, apply, acl_seen, str(real) in created))
    if apply:
        _save_edits(place, [e for e in _rc_edits(place) if not any(o.path == Path(e["path"]) and o.action == "removed" for o in out)])
    return out


def _rc_without(text: str, line: str) -> str:
    """行の全体が `line` と同じ行だけを、その行末の改行と一緒に除く。"""
    return "".join(row for row in text.splitlines(keepends=True) if row.rstrip("\n") != line)


def _drop_line(real: Path, text: str, line: str, apply: bool, acl_seen: dict[Path, AclSeen], created: bool) -> Leftover:
    st = os.stat(real)
    if st.st_uid != os.geteuid() or not _acl_free(real, acl_seen):
        return Leftover(real, "kept", KEEP_RC)
    if not apply:
        return Leftover(real, "removed", f"除く 1 行: {line}")
    rest = _rc_without(text, line)
    try:
        if created and not rest:
            real.unlink()
        else:
            signals.replace_text(real, rest, mode=stat.S_IMODE(st.st_mode), gid=st.st_gid, before_write=_inherited_acl_guard)
    except OSError:
        return Leftover(real, "kept", KEEP_RC)
    return Leftover(real, "removed", f"除く 1 行: {line}")


class InheritedAcl(PermissionError):
    """置き換えの一時ファイルが、親ディレクトリのデフォルト ACL を受け継いだ。"""


def _inherited_acl_guard(fd: int) -> None:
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


def mac_acl_free(real: Path) -> bool:
    """macOS の `/bin/ls -lde <rc> <親>` の 1 回の出力で、rc に ACL が無く、親に `file_inherit` の項目が無いかを判定する。"""
    try:
        out = subprocess.run([MAC_LS, "-lde", str(real), str(real.parent)], capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.SubprocessError):  # noqa: NDF401 外部コマンド: 確かめられなければ ACL があるものとして置き換えない
        return False
    blocks: dict[str, list[str]] = {}
    head = None
    for row in out.splitlines():
        if row.startswith(" ") and head is not None:
            blocks[head].append(row)
        else:
            head = row
            blocks[head] = []
    files = [h for h in blocks if h.endswith(f" {real}")]
    parents = [h for h in blocks if h.endswith(f" {real.parent}")]
    if len(files) != 1 or len(parents) != 1 or len(files[0].split()[0]) < 10:
        return False
    return files[0].split()[0][10:11] != "+" and not any("file_inherit" in row for row in blocks[parents[0]])
