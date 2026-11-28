"""作業ディレクトリを根から 1 要素ずつリンクをたどらずに解いて開くところ（`worker_paths` の下の層）。

解く・開く・突き合わせるの 3 つだけを持ち、名前の形と中の名前の読み書きは `worker_paths` が持つ。
公開の名前（`open_workdir`・`open_resolved`・`resolve_existing`・`dir_id`・`check_dir_id` と `WorkDir`・`Origin`・
`EntryUnsafe`）は `worker_paths` が引き直すので、使う側は `worker_paths` だけを読み込めばよい。
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import os
import re
import stat
import struct
import sys
from collections.abc import Iterable, Iterator
from contextvars import ContextVar
from pathlib import Path
from typing import NamedTuple, Optional

from ndf import identity


class EntryError(ValueError):
    """作業ディレクトリの中の名前を安全に読み書きできない（`EntryUnsafe`・`EntryUnreadable` の親）。"""


class EntryUnsafe(EntryError):
    """名前がリンクか、リンク数が 1 の通常のファイルでない。`kind` は symlink・hardlink・directory・other・replaced・owner・acl・foreign。

    `foreign` は `read_file(owned=True)` が読むファイルを呼んだ利用者が持たないか、グループかほかの利用者が書き込めること。

    `owner` は `write_file` が置き換える既存のファイルの所有者・所有グループを新しい inode で保てないこと（`_inherit_access`）。
    `acl` は `write_file` が置き換える既存のファイルの拡張 ACL を保てないので置き換えないこと（`_refuse_acl`。ACL の値はコピーしない）。

    `shared` は名前か、その名前から根までのどこかのディレクトリの項目を、呼んだ利用者と root のほかが差し替えられること
    （`check_unshared`。後でパスから開き直す手順へ渡す名前に使う）。

    `replaced` は `open_workdir(create=True)` が最初に無かった名前を開いたとき、呼んだ利用者の持ち物でないディレクトリが現れたこと、
    または最初に無かった要素を経て開いた作業ディレクトリに、新しく作ったディレクトリには無いはずの名前があったこと（`check_entries`）。
    """

    def __init__(self, name: str, kind: str) -> None:
        super().__init__(f"{name} はリンク数が 1 の通常のファイルでない（{kind}）")
        self.name = name
        self.kind = kind


class WorkDir(NamedTuple):
    """開いた作業ディレクトリ。`path` は表示とパスを組むためだけに使い、操作は `fd` に対する相対で行う。

    `created` は、根からたどる途中で最初の `open` に無かった要素（作った・間に現れた）を経て開いたこと。
    """

    path: Path
    fd: int
    created: bool = False


class Origin(NamedTuple):
    """`prepare_paths` が解いた時点の観測。`open_workdir(origin=...)` へ渡し、開くときに突き合わせる。

    `fresh` は解いた時点で無かった末尾の要素の数（0 なら保存先があった）。`anchor` はその手前の、解いた時点で
    あった最も深いディレクトリ（`fresh` が 0 なら保存先そのもの）の `(st_dev, st_ino)` である。
    """

    fresh: int
    anchor: tuple[int, int]


@contextlib.contextmanager
def open_resolved(directory: Path) -> Iterator[WorkDir]:
    """祖先のリンクを解きながら作業ディレクトリを 1 回だけ開き、抜けるときに閉じる。`WorkDir.path` は解いた場所である。

    利用者が渡した保存先（`ndf worker run --result-file` の親）を、リンクを経た作業ディレクトリ（macOS の `/var`→`/private/var`
    など）でも開くため。解くときに開いた記述子をそのまま返すので、解いてから開き直すまでに名前を別の実ディレクトリへ
    差し替えられても差し替え先には当たらない。worker へは `WorkDir.path` を渡すので、worker の `ndf contracts emit --out`
    もリンクを経ずに開け、`check_dir_id` で同じディレクトリかを突き合わせられる。
    リンクとリンクの先の `..` は `resolve_existing` と同じく確かめた親の記述子から 1 要素ずつ厳密に解き、`..` は記述子から
    カーネルに引かせる（検索権限の無いディレクトリを `..` で通れない）。`..` があれば、最初の `..` が打ち消す要素の手前までを
    そのように解き、打ち消す要素から先は `_open_dir_through_dotdot` と同じくリンクをたどらずに開く（打ち消す要素がリンクなら
    `EntryUnsafe`（`symlink`）、無い・ディレクトリでなければ `EntryUnsafe`（`other`））。作らない。無い要素は `FileNotFoundError`。
    参照先の無いリンク・リンクの循環は `EntryUnsafe`（`symlink`）、ディレクトリでない要素は `EntryUnsafe`（`other`）。
    たどるのは信頼できる祖先のリンクだけで（`_trusted_link`）、ほかの利用者が書き込める共有の領域に置かれたリンクは
    `EntryUnsafe`（`symlink`）で拒む（共有の領域の保存先の名前を差し替えたリンクの先を、呼んだ利用者の権限で開かない）。
    """
    probe = Path(directory).absolute()
    parts = probe.parts
    cut = max(parts.index("..") - 1, 1) if ".." in parts else len(parts)
    walk = _Walk(probe.anchor)
    try:
        _enter_existing(walk, parts[1:cut], probe)
        path = Path(os.path.abspath(walk.path.joinpath(*parts[cut:])))
        _walk_cancelling(walk.fds, [p for p in parts[cut:] if p not in ("", ".")], probe, create=False)
        fd = walk.fds.pop()
    finally:
        walk.close()
    try:
        yield WorkDir(path, fd)
    finally:
        os.close(fd)


def _enter_existing(walk: "_Walk", parts: Iterable[str], probe: Path) -> None:
    """`parts` を `walk` の位置から順に厳密に解く。無い要素は `FileNotFoundError`（`open_resolved` は作らない）。"""
    for part in parts:
        if part not in ("", ".") and not walk.enter(part, probe, strict=False):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(walk.path / part))


def _walk_cancelling(fds: list[int], parts: list[str], probe: Path, *, create: bool) -> bool:
    """`parts` を `fds[-1]` から 1 要素ずつリンクをたどらずに開き、`..` は開いた記述子から引いて 1 つ手前へ戻る。

    開いた記述子は `fds` へ積む（最後の 1 つを取り出し、残りを閉じるのは呼ぶ側である）。`..` が打ち消す要素は
    `create` でも作らず、無い・ディレクトリでなければ `EntryUnsafe`（`other`）。最初に無かった要素を経たかを返す。
    """
    cancelled = _cancelled(parts)
    created = False
    for i, part in enumerate(parts):
        if part == "..":
            if len(fds) > 1:  # 根の親は根
                _leave_dir(fds, probe)
            continue
        child, made = _open_cancelling(fds[-1], part, probe, create=create and i not in cancelled, cancels=i in cancelled)
        created = created or made
        fds.append(child)
    return created


def _open_cancelling(fd: int, part: str, probe: Path, *, create: bool, cancels: bool) -> tuple[int, bool]:
    """`fd` の直下の `part` を `_open_child` で開く。`cancels`（後の `..` が打ち消す要素）が無ければ `EntryUnsafe`（`other`）。"""
    flags = _SEARCH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        return _open_child(fd, part, flags, probe, create=create)
    except FileNotFoundError:
        if cancels:
            raise EntryUnsafe(str(probe), "other") from None
        raise


def _cancelled(parts: list[str]) -> set[int]:
    """`parts` のうち、後の `..` が打ち消す要素の位置。"""
    cancelled: set[int] = set()
    stack: list[int] = []
    for i, part in enumerate(parts):
        if part != "..":
            stack.append(i)
        elif stack:  # 根の親は根
            cancelled.add(stack.pop())
    return cancelled


def resolve_existing(directory: Path) -> tuple[Path, int, tuple[int, int]]:
    """根の側から 1 要素ずつ、確かめた親の記述子に対して次の要素だけを開いて解き、無い要素からは解かずに足す。

    残った無い要素の数と、その手前の解いた最も深いディレクトリの `(st_dev, st_ino)` を組で返す。
    `Path.resolve()`（`strict=False`）は参照先の無いリンクも先のパスへ解くので、`create=True` の `open_workdir` が
    リンクの先にディレクトリを作ってしまう。ある要素（リンク自体を含む）を厳密に解き、解けなければ
    （参照先の無いリンク・リンクの循環）作る前に `EntryUnsafe`（`symlink`）で拒む。無い残りの要素は `open_workdir` が
    リンクを拒みながら作る。

    根の側から確かめるのは、末尾の側から確かめると `parent/child` が無いと観測した後に別の利用者の `parent` が
    現れたとき、`parent` を既存とみなして無い要素から外してしまうためである。根の側からなら、ある要素は
    その子を確かめる前にあったと観測しており、無いと観測した要素はその後に現れても無い要素に残る。
    各要素は確かめた親の記述子に対する `openat` で開き、絶対パスから解き直さない（`_Walk`）。解いている間に親を
    差し替えられても、子の観測は確かめた親のものになり、差し替え先で得た識別子を `anchor` に記録しない。
    返す `anchor` は最も深い記述子の `fstat` で、`open_workdir` が開いた記述子と突き合わせる。
    1 要素につき親の記述子に対する呼び出しだけで済むので、深さ d の保存先で調べる要素は d 個である。

    無い要素の後の `..` は無い要素を打ち消すだけにし、打ち消した後にまた要素が来れば、そこから確かめ直す。
    ただし一度無いと観測した場所（解いた親の下の名前）は、`..` の後に同じ場所へ戻っても無い要素として残す
    （`new/../new` で、観測の後に既存のディレクトリが `new` へ移されても既存とみなさない）。リンクの先として同じ場所へ
    戻ったとき（`new/../alias` の `alias` が `new` を指す）は厳密にたどれないので `EntryUnsafe`（`replaced`）で拒む。
    絶対パスのリンクなどで一度開いた場所を開き直したときは、前に開いたディレクトリと突き合わせ、違えば同じく拒む（`_Walk`）。
    `open_workdir` は `os.path.abspath` で `..` を正規化するので、返すパスに `..` を残すと開く場所と食い違う。
    解いた要素はディレクトリであることを確かめ、通常のファイルなど（リンクの先を含む）なら次の `..` で
    その親へ進む前に `EntryUnsafe`（`other`）で拒む。
    リンクは `open_resolved` と同じく信頼できる祖先のものだけをたどり、共有の領域のリンクは `EntryUnsafe`（`symlink`）で拒む。
    """
    probe = directory.absolute()
    walk = _Walk(probe.anchor)
    try:
        missing = _walk_parts(walk, probe.parts[1:])
        st = os.fstat(walk.fds[-1])
        return walk.path.joinpath(*missing), len(missing), (st.st_dev, st.st_ino)
    finally:
        walk.close()


def _walk_parts(walk: "_Walk", parts: Iterable[str]) -> list[str]:
    """`parts` を `walk` の位置から順に解き、無いと観測した後の要素（`..` で打ち消した残り）を返す。"""
    missing: list[str] = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if missing:
                missing.pop()
            else:  # 解いた位置はリンクを含まないので、記述子から引いた `..` が持っている親と同じかを確かめて戻る
                walk.up()
            continue
        if not missing and walk.enter(part, walk.path / part, strict=False):
            continue
        missing.append(part)
    return missing


# リンクをたどる回数の上限（Linux の MAXSYMLINKS と同じ）。超えたらリンクの循環とみなす
_MAX_LINKS = 40


class _Walk:
    """`resolve_existing` が解いている位置。`fds[i]` は根から `names[:i]` を開いた記述子で、抜けるまで開いたまま持つ。

    次の要素は `fds[-1]`（確かめた親）に対してだけ開き、`..` は 1 つ手前の記述子へ戻る。
    `seen` は開いた場所ごとの `(st_dev, st_ino)`、`absent` は無いと観測した場所で、リンクの先を解くときも共有する。
    絶対パスのリンクや `..` の後に同じ場所を開き直したとき、前に開いたディレクトリでなければ（間に親を差し替えられた）
    `EntryUnsafe`（`replaced`）で拒み、無いと観測した場所をリンクの先として厳密にたどるときも同じく拒む。
    """

    def __init__(self, root: str) -> None:
        self.root = root
        self.fds = [os.open(root, _SEARCH | os.O_DIRECTORY | os.O_CLOEXEC)]
        self.names: list[str] = []
        self.links = _MAX_LINKS
        st = os.fstat(self.fds[0])
        self.seen: dict[Path, tuple[int, int]] = {Path(root): (st.st_dev, st.st_ino)}
        self.absent: set[Path] = set()

    @property
    def path(self) -> Path:
        return Path(self.root).joinpath(*self.names)

    def up(self) -> None:
        """`..` で 1 つ手前へ戻る。`..` は今の記述子からカーネルに引かせ（検索権限が無ければ `PermissionError`）、
        手前の記述子と同じディレクトリでなければ `EntryUnsafe`（`replaced`）（`_leave_dir`）。"""
        if self.names:  # 根の親は根
            _leave_dir(self.fds, self.path)
            self.names.pop()

    def to_root(self) -> None:
        """絶対パスのリンクの先を解く前に根へ戻る（カーネルも `..` を通らずに根から引き直す）。"""
        while self.names:
            os.close(self.fds.pop())
            self.names.pop()

    def close(self) -> None:
        for fd in self.fds:
            os.close(fd)
        self.fds.clear()

    def enter(self, part: str, probe: Path, *, strict: bool) -> bool:
        """確かめた親の直下の `part` へ進む。リンクなら確かめた親から先を厳密に解く。

        無ければ、`strict` なら `EntryUnsafe`（`symlink`。リンクの先が無い）、そうでなければ偽を返し、無いと観測した場所に記録する。
        記録した場所は後に現れても開かず、`strict` なら `EntryUnsafe`（`replaced`）、そうでなければ偽にする。
        前に開いた場所を別のディレクトリとして開いたら `EntryUnsafe`（`replaced`）。
        ディレクトリでなければ（リンクの先を含む）`EntryUnsafe`（`other`）。
        """
        key = self.path / part
        if key in self.absent:
            if strict:
                raise EntryUnsafe(str(probe), "replaced")
            return False
        parent = self.fds[-1]
        try:
            child = _lookup(parent, part)
        except OSError as e:
            if e.errno not in (errno.ELOOP, errno.ENOTDIR):
                raise
            if _refused_kind(parent, part) != "symlink":
                raise EntryUnsafe(str(probe), "other") from None
            if not _trusted_link(parent, part):
                raise EntryUnsafe(str(probe), "symlink") from None
            self._follow(os.readlink(part, dir_fd=parent), probe)
            return True
        if child is None:
            if strict:
                raise EntryUnsafe(str(probe), "symlink")
            self.absent.add(key)
            return False
        self.fds.append(child)
        self.names.append(part)
        st = os.fstat(child)
        if self.seen.setdefault(key, (st.st_dev, st.st_ino)) != (st.st_dev, st.st_ino):
            raise EntryUnsafe(str(probe), "replaced")
        return True

    def _follow(self, target: str, probe: Path) -> None:
        """リンクの中身 `target` を、リンクのある親（絶対なら根）から 1 要素ずつ厳密に解く。"""
        self.links -= 1
        if self.links < 0:
            raise EntryUnsafe(str(probe), "symlink")
        if target.startswith("/"):
            self.to_root()
        for part in target.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                self.up()
                continue
            self.enter(part, probe, strict=True)


def _trusted_link(parent: int, part: str) -> bool:
    """親 `parent` の直下のリンク `part` をたどってよいか。ほかの利用者が差し替えられないリンクだけをたどる（`_entry_fixed`）。

    macOS の `/`→`/tmp`・`/var` などはたどる。共有の領域に置かれた保存先の名前はたどらない。たどると、名前を差し替えた
    利用者が選んだ場所を呼んだ利用者の権限で開く。
    """
    return _entry_fixed(parent, os.stat(part, dir_fd=parent, follow_symlinks=False))


def _entry_fixed(parent: int, child: Optional[os.stat_result]) -> bool:
    """親 `parent` の直下の項目（stat が `child`）を、呼んだ利用者と root のほかが消す・差し替えることができないなら真。

    親が root か呼んだ利用者の持ち物で、グループとほかの利用者が書き込めないなら真。グループの書き込みは、グループが呼んだ
    利用者だけの個人グループ（`_private_group`。Ubuntu の既定の umask 002 で作ったディレクトリ）なら数えない。書き込めても sticky bit があり
    （`/tmp` など）、項目が root か呼んだ利用者の持ち物なら真（ほかの利用者は消せない）。macOS の拡張 ACL はモードと別に
    項目の作成・削除と ACL・所有者の変更を許せるので、それを許す項目が親にあるか、確かめられなければ偽にする
    （`acl_lets_change_darwin`）。Linux の POSIX ACL は名前付きの項目の書き込みをマスク（モードのグループのビット）で
    抑える。マスクに書き込みがある（グループのビットが立つ）のに個人グループとして許すときは、マスクが名前付きの項目の
    書き込みを抑えないので、開いた記述子の ACL を見て、ほかの利用者かグループへ書き込みを許す項目があれば偽にする
    （`acl_lets_write_linux`）。`child` が None なら、まだ無い名前を含むどの項目もとみなし、sticky bit では真にしない。
    """
    me = os.geteuid()
    up = os.fstat(parent)
    if up.st_uid not in (0, me):
        return False
    if sys.platform == "darwin" and acl_lets_change_darwin(parent):
        return False
    if not others_write(up):
        return not (up.st_mode & 0o020 and hasattr(os, "getxattr") and acl_lets_write_linux(parent))
    return child is not None and bool(up.st_mode & stat.S_ISVTX) and child.st_uid in (0, me)


def others_write(st: os.stat_result) -> bool:
    """モードが、呼んだ利用者だけの個人グループ（`_private_group`）を除くグループかほかの利用者に書き込みを許すか。"""
    return bool(st.st_mode & 0o002 or (st.st_mode & 0o020 and not _known_private_group(st.st_gid)))


# `reuse_group_checks` の中だけで持つ、gid ごとの `_private_group` の結果
_GROUP_CHECKS: ContextVar[Optional[dict[int, bool]]] = ContextVar("ndf_group_checks", default=None)


@contextlib.contextmanager
def reuse_group_checks() -> Iterator[None]:
    """この中では、個人グループかの判定（アカウントとグループの全件の列挙）を gid ごとに 1 回にする。

    1 回の読み出しを囲む。抜けると結果を捨てるので、後の呼び出しは所属の変化を読み直す。所有者とモードは毎回見る。
    """
    token = _GROUP_CHECKS.set({})
    try:
        yield
    finally:
        _GROUP_CHECKS.reset(token)


def _known_private_group(gid: int) -> bool:
    known = _GROUP_CHECKS.get()
    if known is None:
        return _private_group(gid)
    if gid not in known:
        known[gid] = _private_group(gid)
    return known[gid]


def _private_group(gid: int) -> bool:
    """`gid` が呼んだ利用者だけの個人グループなら真。

    個人グループは、呼んだプロセスの実効 gid と、実効 uid のアカウントの `/etc/passwd` 上の主 gid の両方に一致し、
    利用者と同じ名前で、ほかの利用者を明示のメンバーに持たず、ほかの利用者の主グループでもないグループである
    （主グループの利用者はメンバーの一覧に載らずにグループの権限を持つ）。メンバーは同じ gid のすべてのレコードから集める（同じ gid のレコードが複数あると、後のレコードにだけメンバーが載ることがある）。
    引けない（名前の無い gid・利用者）なら偽（共有のグループとみなす）。macOS の `staff` のような共有の主グループは名前が違うので偽。
    名前サービスが `files` だけだと確かめられない環境（`_accounts_listed` が偽）と、`files` の参照元が読むファイル
    （`/etc/passwd`・`/etc/group`）を最後まで読めない・形が読めない場合も偽にする。
    """
    if gid != os.getegid() or not _accounts_listed():
        return False
    # `pwd.getpwall()`・`grp.getgrall()` は読み取りのエラーでも読めた分を返し、終わりと区別できないので、ファイルを自分で読む
    users = _read_entries(_PASSWD, 7, skip_comments=True)
    groups = _read_entries(_GROUP, 4, skip_comments=False)
    if users is None or groups is None:
        return False
    me = os.geteuid()
    mine_users = [u for u in users if u[2] == me]
    names = [u[0] for u in mine_users]
    # 実効 gid だけでなく、アカウントの主 gid も `gid` であることを求める（実効グループを切り替えたプロセスを含めない）
    if not names or any(u[3] != gid for u in mine_users) or any(u[3] == gid and u[2] != me for u in users):
        return False
    mine = [g for g in groups if g[2] == gid]
    members = {m for g in mine for m in str(g[3]).split(",") if m}
    return bool(mine) and all(g[0] == names[0] for g in mine) and members <= {names[0]}


# `files` の参照元が読むファイル（glibc の nss_files）。行は `:` で区切り、`passwd` は 7 項目（3・4 番目が uid・gid）、
# `group` は 4 項目（3 番目が gid、4 番目が `,` で区切ったメンバー）
_PASSWD = Path("/etc/passwd")
_GROUP = Path("/etc/group")
# glibc が `isspace` で空白とみなす文字（C ロケール）。Python の `str.strip()`・`str.split()`・`\s` は Unicode の空白も含む
_C_SPACE = " \t\n\v\f\r"
# uid・gid に使える値（ASCII の十進数字で、`(uid_t) -1` より小さい。glibc の files-parse.c が受け付ける範囲に収める）
_ID = re.compile(r"[0-9]+")
_ID_LIMIT = 2**32 - 1


def _read_entries(path: Path, fields: int, *, skip_comments: bool) -> Optional[list[list[object]]]:
    """`files` の参照元が読むファイル `path` を最後まで読み、`:` で区切った行を返す（3 番目の項目と、`passwd` の 4 番目は数）。

    読み取りのエラー・項目の数が違う行・id でない値（ASCII の十進数字でない、範囲の外）があれば None（共有のグループと
    みなす側へ倒す）。空白だけの行は飛ばす。`skip_comments` が真なら、glibc の行の読み込み（nss_readline）と同じく
    先頭の空白の後が `#` の行も飛ばす（`/etc/passwd` に使う。アカウントを引く処理はどれもこの読み込みを通る）。
    `/etc/group` は、補助グループの所属を引く処理（`initgroups`）が `#` で始まる行を所属として読むことがあるので偽で
    呼び、ほかの行と同じく項目に分けて、形が読めなければ None にする。
    """
    try:
        text = path.read_bytes().decode("utf-8", errors="surrogateescape")
    except OSError:  # noqa: NDF401 ファイル: 最後まで読めなければ一覧を全件とみなさない（共有のグループとみなす側へ倒す）
        return None
    entries: list[list[object]] = []
    for line in text.split("\n"):
        content = line.lstrip(_C_SPACE)
        if not content or (skip_comments and content.startswith("#")):
            continue
        parts: list[object] = list(line.split(":"))
        if len(parts) != fields:
            return None
        ids = (2, 3) if fields == 7 else (2,)
        for at in ids:
            value = str(parts[at])
            if _ID.fullmatch(value) is None or int(value) >= _ID_LIMIT:
                return None
            parts[at] = int(value)
        entries.append(parts)
    return entries


# 一覧が最後まで読めたことと、補助グループの所属をすべて含むことを確かめられる参照元。`systemd` は列挙が途中で失敗しても
# 読めた分だけを返し、`initgroups` で返す所属がグループの一覧に現れないことがあるので含めない
_LISTED_SOURCE = "files"
_NSSWITCH = Path("/etc/nsswitch.conf")
# 補助グループの所属（`initgroups`）は、行が無ければ `group` の参照元を使う
_ACCOUNT_DATABASES = ("passwd", "group")
_NSS_DATABASES = (*_ACCOUNT_DATABASES, "initgroups")
# glibc 2.39 が名前を認識するデータベース（nss/databases.def）。名前を認識する行の参照元の並びに構文の誤りがあると、
# glibc は設定の全体を読み込まない。`sudoers` など名前を認識しない行は、中身を問わず読み飛ばす
_GLIBC_DATABASES = frozenset(
    (
        *_NSS_DATABASES,
        "aliases",
        "ethers",
        "group_compat",
        "gshadow",
        "hosts",
        "netgroup",
        "networks",
        "passwd_compat",
        "protocols",
        "publickey",
        "rpc",
        "services",
        "shadow",
        "shadow_compat",
    )
)
# 参照元の条件 `[状態=動作]` に書ける状態と動作（nss_action_parse.c。glibc はロケールに従って大文字と小文字を区別しない）
_NSS_STATUSES = frozenset(("SUCCESS", "NOTFOUND", "UNAVAIL", "TRYAGAIN"))
_NSS_ACTIONS = frozenset(("RETURN", "CONTINUE", "MERGE"))


def _accounts_listed() -> bool:
    """名前サービスの設定で、アカウントとグループと補助グループの所属を `files` の参照元だけから引くと分かるか。

    SSSD・LDAP・NIS などは、個別には引けても一覧に出さないことがある（SSSD の既定は一覧の取得を無効にする）。一覧に
    出ないアカウントが同じ gid を主グループや補助グループに持つと、個人グループと見誤って書き込みを許す。そのため
    `/etc/nsswitch.conf` の `passwd`・`group`・`initgroups`（無ければ `group` と同じ）の参照元が `files` だけで、
    条件（角括弧）が無いときに限って真にする。条件は列挙の成功時の動作（`[SUCCESS=continue]` など）でその参照元の
    列挙を途中で打ち切ることがあるので、どの条件も認めない。同じ名前の行が複数あればすべてを確かめる（glibc が
    どれを使っても共有のグループとみなす側へ倒す）。
    行は glibc 2.39 の読み方（nss_database.c の nss_database_reload_1 と process_line）をそのまま移して読む。改行を
    変換せずに読み、改行（`\n`）だけで区切る。データベースの名前は空白か `:` までで、名前を認識しない行（`#` で
    始まるコメントの行、`sudoers`、大文字を含む `Passwd` など）は読み飛ばす。名前を認識する行は、`hosts` なども
    含めて参照元の並びを glibc と同じ規則で解析し（`_nss_sources`）、構文が誤っていれば glibc が設定の全体を読み
    込まないので偽にする。改行で終わらない最後の行（glibc は読まない）も、空白だけか `#` で始まる行でなければ偽にする。
    設定ファイルが無い・読めない・`passwd` か `group` の行が無いときと macOS（Directory Services から引く）は偽にする。
    glibc の既定の参照元はビルドによって違い（`compat` もある）、設定が無いと実際の参照元を確かめられないためである。
    """
    if sys.platform == "darwin":
        return False
    try:
        # read_text は単独の CR を改行に変えるので、バイト列から読んで改行を変換しない
        text = _NSSWITCH.read_bytes().decode("utf-8", errors="surrogateescape")
    except OSError:  # noqa: NDF401 ファイル: 参照元が分からなければ一覧を全件とみなさない（共有のグループとみなす側へ倒す）
        return False
    *complete, last = text.split("\n")
    stripped_last = last.strip(_C_SPACE)
    if stripped_last and not stripped_last.startswith("#"):
        return False
    lines: dict[str, list[list[tuple[str, bool]]]] = {}
    for line in complete:
        # glibc は改行を含めた 1 行を C の文字列として読むので、NUL より後ろは見ない
        rest = (line + "\n").split("\0", 1)[0].lstrip(_C_SPACE)
        end = 0
        while end < len(rest) and rest[end] not in _C_SPACE and rest[end] != ":":
            end += 1
        name = rest[:end]
        if end == len(rest) or name not in _GLIBC_DATABASES:
            continue
        sources = _nss_sources(rest[end:].lstrip(_C_SPACE + ":"))
        if sources is None:
            return False
        if name in _NSS_DATABASES:
            lines.setdefault(name, []).append(sources)
    if not all(db in lines for db in _ACCOUNT_DATABASES):
        return False
    return all(
        bool(sources) and all(source == (_LISTED_SOURCE, False) for source in sources)
        for db in _NSS_DATABASES
        for sources in lines.get(db, ())
    )


def _nss_sources(spec: str) -> Optional[list[tuple[str, bool]]]:
    """nsswitch の 1 行の参照元の並びを glibc 2.39 の nss_action_parse と同じ規則で読み、（名前, 条件の有無）を返す。

    glibc が構文の誤りとして設定の全体を捨てる並びなら None。参照元の名前は空白か `[` までで（`#` も名前の一部）、
    その後に `[状態=動作 ...]` の条件を置ける（`!` は状態の名前の直前にだけ書ける）。状態と動作の名前は、空白・`=`・`]`
    までを 1 語として、ASCII の大文字と小文字を区別せずに照合する（小文字の `i` を含む語は誤りとみなす。`_nss_word`）。参照元の名前を読む位置に `[` があれば、glibc は
    そこで読むのをやめて残りを捨てる。空の並びも glibc は受け付ける。左から 1 回だけ走査するので、長さに比例して終わる。
    """
    sources: list[tuple[str, bool]] = []
    at = 0
    while True:
        at = _skip_space(spec, at)
        start = at
        while at < len(spec) and spec[at] not in _C_SPACE and spec[at] != "[":
            at += 1
        if at == start:
            return sources
        name = spec[start:at]
        at = _skip_space(spec, at)
        if at == len(spec) or spec[at] != "[":
            sources.append((name, False))
            continue
        at = _skip_space(spec, at + 1)
        while True:
            if at < len(spec) and spec[at] == "!":
                at += 1
            at, status = _nss_word(spec, at)
            at = _skip_space(spec, at)
            if status not in _NSS_STATUSES or at == len(spec) or spec[at] != "=":
                return None
            at, action = _nss_word(spec, _skip_space(spec, at + 1))
            if action not in _NSS_ACTIONS:
                return None
            at = _skip_space(spec, at)
            if at < len(spec) and spec[at] == "]":
                break
        sources.append((name, True))
        at += 1


def _skip_space(spec: str, at: int) -> int:
    while at < len(spec) and spec[at] in _C_SPACE:
        at += 1
    return at


def _nss_word(spec: str, at: int) -> tuple[int, str]:
    """`spec` の `at` から、空白・`=`・`]` の手前までの語を読み、（次の位置, ASCII の大文字にした語）を返す。

    glibc 2.39 は大文字の綴り（`CONTINUE` など）と、それを使うプログラムのロケールで大文字と小文字を区別せずに比べる
    （`__strncasecmp`）。トルコ語などのロケールでは小文字の `i` が `I` と一致しないので、小文字の `i` を含む語は glibc が
    受け付けると確かめられない。そのような語は空文字列を返し、構文の誤りと同じく共有のグループとみなす側へ倒す。
    """
    start = at
    while at < len(spec) and spec[at] not in _C_SPACE and spec[at] not in "=]":
        at += 1
    word = spec[start:at]
    return at, word.upper() if word.isascii() and "i" not in word else ""


# Linux の POSIX ACL の拡張属性（`system.posix_acl_access`）の項目の種類と、書き込みの権限（<linux/posix_acl.h>）
POSIX_ACL_ACCESS = "system.posix_acl_access"
_ACL_USER = 0x02
_ACL_GROUP = 0x08
_ACL_MASK = 0x10
_ACL_WRITE = 0x02
# 拡張属性の形（先頭のバージョン 4 バイトと、種類 2 バイト・権限 2 バイト・id 4 バイトの項目。リトルエンディアン）
_ACL_HEAD = struct.Struct("<I")
_ACL_ENTRY = struct.Struct("<HHI")


def acl_lets_write_linux(fd: int) -> bool:
    """Linux で開いたディレクトリ `fd` の POSIX ACL に、呼んだ利用者のほかへ書き込みを許す名前付きの項目があるか。

    マスクが書き込みを抑える項目は数えない。名前付きのグループは相手を問わず数える。ACL の無いファイル（`ENODATA`）と
    ACL に対応しないファイルシステムは偽、確かめられない・形が読めなければ真（たどらない・使わない側へ倒す）。
    `O_PATH` の記述子も読めるよう `/proc/self/fd` を経て引く。
    """
    try:
        raw = os.getxattr(f"/proc/self/fd/{fd}", POSIX_ACL_ACCESS)
    except OSError as e:
        return e.errno not in (errno.ENODATA, errno.ENOTSUP, errno.EOPNOTSUPP)
    if len(raw) < _ACL_HEAD.size or (len(raw) - _ACL_HEAD.size) % _ACL_ENTRY.size:
        return True
    entries = [_ACL_ENTRY.unpack_from(raw, at) for at in range(_ACL_HEAD.size, len(raw), _ACL_ENTRY.size)]
    if any(tag == _ACL_MASK and not perm & _ACL_WRITE for tag, perm, _ in entries):
        return False
    me = os.geteuid()
    return any(perm & _ACL_WRITE and (tag == _ACL_GROUP or (tag == _ACL_USER and ident != me)) for tag, perm, ident in entries)


def check_unshared(wd: WorkDir, name: Optional[str] = None) -> None:
    """`wd` の直下の `name` と、`wd` から根までの各ディレクトリの項目を、ほかの利用者が差し替えられないことを確かめる。

    `name` が None なら、`wd` の中のどの名前も（まだ無い名前を含む）ほかの利用者が作る・差し替えることができないことを確かめる。
    差し替えられれば `EntryUnsafe`（`shared`）。後でパスから開き直す手順（`gh pr create --body-file` など）へ渡す名前に使う。
    記述子で確かめた中身でも、名前かその祖先を差し替えられると、開き直した手は別のファイルを読むためである。祖先は開いた
    記述子から `..` をカーネルに引かせてたどる（名前を解き直さない）。`..` がたどるのは今ある場所なので、最後に `wd.path` を
    根から開き直して `wd` と同じディレクトリかを突き合わせ、開いた後に移されていれば `EntryUnsafe`（`replaced`）にする
    （確かめた連鎖と、渡すパスの連鎖を同じにする。連鎖を差し替えられないと確かめた後なので、この後に移されることも無い）。
    """
    child = os.stat(name, dir_fd=wd.fd, follow_symlinks=False) if name is not None else None
    cur = os.dup(wd.fd)
    try:
        while True:
            if not _entry_fixed(cur, child):
                raise EntryUnsafe(str(wd.path / name if name is not None else wd.path), "shared")
            up = os.open("..", _SEARCH | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=cur)
            here, above = os.fstat(cur), os.fstat(up)
            os.close(cur)
            cur = up
            if (here.st_dev, here.st_ino) == (above.st_dev, above.st_ino):
                break
            child = here
    finally:
        os.close(cur)
    try:
        with open_workdir(wd.path) as again:
            check_dir_id(again, dir_id(wd))
    except FileNotFoundError:
        raise EntryUnsafe(str(wd.path), "replaced") from None


def check_owned(wd: WorkDir, names: Iterable[str]) -> None:
    """`wd` の直下の `names` のうちあるものが、呼んだ利用者（か root）の持ち物で、ほかの利用者が書き込めず、リンクでないことを確かめる。

    違えば `EntryUnsafe`（`foreign`・`symlink`）。パスで読む状態のファイルとディレクトリに使う（前に書き込めた利用者が置いた
    ものを使わない）。無い名前は通す（後で作られないことは `check_unshared(wd)` が確かめる）。
    """
    for name in names:
        st = _lstat(wd, name)
        if st is not None and stat.S_ISLNK(st.st_mode):
            raise EntryUnsafe(name, "symlink")
        if st is not None and (st.st_uid not in (0, os.geteuid()) or others_write(st)):
            raise EntryUnsafe(name, "foreign")


def _lstat(wd: WorkDir, name: str) -> Optional[os.stat_result]:
    try:
        return os.stat(name, dir_fd=wd.fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は確かめるものが無い
        return None


ACL_TYPE_EXTENDED = 0x00000100  # macOS の <sys/acl.h>
ACL_FIRST_ENTRY = 0
_ACL_NEXT_ENTRY = -1
_ACL_EXTENDED_ALLOW = 1
# 項目を足す・消す（ACL_ADD_FILE・ACL_ADD_SUBDIRECTORY・ACL_DELETE_CHILD）と、ACL・所有者を変える（ACL_WRITE_SECURITY・
# ACL_CHANGE_OWNER）の権限（macOS の <sys/acl.h>）
_ACL_CHANGE_PERMS = (1 << 2, 1 << 5, 1 << 6, 1 << 12, 1 << 13)


def darwin_acl_lib():  # noqa: ANN201 ctypes の CDLL
    """macOS の libc の ACL 関数（`acl_get_fd_np`・`acl_get_entry`・`acl_get_tag_type`・`acl_get_permset`・`acl_get_perm_np`・
    `acl_init`・`acl_set_fd_np`・`acl_free`）。引けなければ None。"""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        get_fd, get_entry, get_tag, get_permset, get_perm, init, set_fd, free = (
            libc.acl_get_fd_np,
            libc.acl_get_entry,
            libc.acl_get_tag_type,
            libc.acl_get_permset,
            libc.acl_get_perm_np,
            libc.acl_init,
            libc.acl_set_fd_np,
            libc.acl_free,
        )
    except (OSError, AttributeError):  # noqa: NDF401 外部コマンド: libc の ACL の関数を引けない macOS では持つかを確かめられない扱いにする（置き換えない）
        return None
    get_fd.restype = init.restype = ctypes.c_void_p
    get_fd.argtypes = [ctypes.c_int, ctypes.c_int]
    get_entry.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
    get_tag.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    get_permset.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    get_perm.argtypes = [ctypes.c_void_p, ctypes.c_int]
    init.argtypes = [ctypes.c_int]
    set_fd.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    free.argtypes = [ctypes.c_void_p]
    return libc


def acl_lets_change_darwin(fd: int) -> bool:
    """macOS で開いたディレクトリ `fd` の拡張 ACL に、項目の作成・削除か ACL・所有者の変更を許す項目があるか。

    確かめられなければ真（たどらない・使わない側へ倒す）。許す相手が呼んだ利用者自身でも真にする（相手が誰かは見ない）。
    拒む項目（`ACL_EXTENDED_DENY`。macOS のホームの `group:everyone deny delete` など）は数えない。ACL の無いファイルは
    `ENOENT`、ACL に対応しないファイルシステムは `ENOTSUP`・`EOPNOTSUPP` で NULL を返す。
    """
    libc = darwin_acl_lib()
    if libc is None:
        return True
    acl = libc.acl_get_fd_np(fd, ACL_TYPE_EXTENDED)
    if not acl:
        return ctypes.get_errno() not in (errno.ENOENT, errno.ENOTSUP, errno.EOPNOTSUPP)
    try:
        entry, which = ctypes.c_void_p(), ACL_FIRST_ENTRY
        while libc.acl_get_entry(acl, which, ctypes.byref(entry)) == 0:
            which = _ACL_NEXT_ENTRY
            tag, perms = ctypes.c_int(), ctypes.c_void_p()
            if libc.acl_get_tag_type(entry, ctypes.byref(tag)) != 0 or libc.acl_get_permset(entry, ctypes.byref(perms)) != 0:
                return True
            if tag.value == _ACL_EXTENDED_ALLOW and any(libc.acl_get_perm_np(perms, p) != 0 for p in _ACL_CHANGE_PERMS):
                return True
        return False
    finally:
        libc.acl_free(acl)


def _lookup(parent: int, part: str) -> Optional[int]:
    """確かめた親 `parent` の直下の `part` を、リンクをたどらずにディレクトリとして開く。無ければ None。

    リンクか、ディレクトリでなければ `OSError`（`ELOOP`・`ENOTDIR`）を上げる。
    """
    try:
        return os.open(part, _SEARCH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い要素は無い要素として残す
        return None


@contextlib.contextmanager
def open_workdir(directory: Path, *, create: bool = False, origin: Optional[Origin] = None) -> Iterator[WorkDir]:
    """作業ディレクトリを 1 回だけ開き、抜けるときに閉じる。`WorkDir.path` は開いた場所そのものである。

    リンクは解かない。`directory` は `prepare` が利用者の入力を `report_paths` で解いた後のパスを渡す。根から 1 要素ずつリンクをたどらずに開くので、
    パスを組んだ後に途中の要素をリンクへ差し替えられると、別の場所を開かずに `EntryUnsafe`（`symlink`）で止まる。
    `create` が真なら、無い要素は開いた親の記述子に対する `mkdir` で作ってから開く（リンクの先に作らない）。
    最初に無かった要素が開くまでに呼んだ利用者の持ち物でないディレクトリになっていれば `EntryUnsafe`（`replaced`）で止める。
    最初に無かった要素を経て開いたときは `WorkDir.created` を真にする。オーナーは同じ利用者の既存のディレクトリへの
    差し替え（sticky bit の無い共有の親では、別の利用者も同じ親の中で改名できる）を見分けないので、初期化する側は
    書き換える前に `check_entries` で、新しく作ったディレクトリには無いはずの名前が無いことを確かめる。
    `origin` は呼ぶ側がパスを解いた時点の観測（`prepare_paths`）である。末尾の `origin.fresh` 個の要素は最初の `open` で
    開けても、開いた記述子を `_check_created` で確かめ、`WorkDir.created` を真にする（解いてから開くまでに現れた
    実ディレクトリを既存とみなさず、ほかの利用者の持ち物なら `EntryUnsafe`（`replaced`）で止める）。
    その手前の要素は作らずに開き、開いた記述子を `origin.anchor` と突き合わせし、無くなっているか解いた時点のディレクトリで
    なければ `EntryUnsafe`（`replaced`）で止める。
    組んだパスと開いた場所が食い違ったまま操作することは無い。
    `directory` に `..` があれば、文字列の上で正規化せずに `_open_dir_through_dotdot` で一度の走査で開く（利用者の `--out` などを受けるとき）。
    `origin` は `..` を含まないパス（`prepare_paths` が返したもの）にだけ渡す。
    """
    probe = Path(directory).absolute()
    path = Path(os.path.abspath(probe))
    if ".." in probe.parts:
        if origin is not None:
            raise ValueError(f"origin は `..` を含まないパスにだけ渡す: {str(directory)!r}")
        fd, created = _open_dir_through_dotdot(probe, create=create)
    else:
        fd, created = _open_dir_nofollow(path, create=create, origin=origin)
    try:
        yield WorkDir(path, fd, created)
    finally:
        os.close(fd)


@contextlib.contextmanager
def open_or_create(directory: Path) -> Iterator[WorkDir]:
    """祖先のリンクを解いた保存先を、無い要素は作りながら 1 回だけ開く（`resolve_existing` の観測を `open_workdir` で突き合わせる）。"""
    base, fresh, anchor = resolve_existing(directory)
    with open_workdir(base, create=True, origin=Origin(fresh, anchor)) as wd:
        yield wd


def _open_dir_through_dotdot(probe: Path, *, create: bool) -> tuple[int, bool]:
    """`..` を含む絶対パスを、根から 1 要素ずつ確かめた親の記述子に対して開き、`..` もその記述子から引いて一度で開く。

    `os.path.abspath` は `alias/..` を文字列の上で正規化するが、カーネルは `alias` の指す先の親へ進み、検索権限の無い `private/..` では
    止まる。文字列の上で正規化した場所を開くと利用者のパスが指す先とは別の既存のファイルを書き換えるので、打ち消す要素も
    リンクをたどらずに開き（リンクなら `symlink`、無い・ディレクトリでなければ `other` の `EntryUnsafe`）、`..` は開いた
    記述子に対する `openat` で引く。カーネルがその要素の検索権限を確かめ、無ければ `PermissionError` で止まる。
    引いた親が手前で開いた記述子と同じディレクトリでなければ（間に要素を移された）`EntryUnsafe`（`replaced`）。
    確かめた記述子から先だけを開くので、確かめてから開くまでの差し替えは起きない。
    打ち消す要素は `create` でも作らない。打ち消さない要素は `_open_dir_nofollow` と同じく `_open_child` で開く（作る）。
    最後の位置も途中と同じ検索権限だけの記述子のまま返す（一覧の読み取り権限を求めない）。開いた記述子と、無かった要素を作ったかを返す。
    """
    parts = [p for p in probe.parts[1:] if p not in ("", ".")]
    fds = [os.open(probe.anchor, _SEARCH | os.O_DIRECTORY | os.O_CLOEXEC)]
    try:
        created = _walk_cancelling(fds, parts, probe, create=create)
        return fds.pop(), created
    finally:
        for fd in fds:
            os.close(fd)


def _leave_dir(fds: list[int], probe: Path) -> None:
    """`fds[-1]` から `..` を引き、`fds[-2]` と同じディレクトリなら `fds[-1]` を閉じて外す。違えば `EntryUnsafe`（`replaced`）。"""
    up = os.open("..", _SEARCH | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=fds[-1])
    try:
        now, before = os.fstat(up), os.fstat(fds[-2])
    finally:
        os.close(up)
    if (now.st_dev, now.st_ino) != (before.st_dev, before.st_ino):
        raise EntryUnsafe(str(probe), "replaced")
    os.close(fds.pop())


def dir_id(wd: WorkDir) -> tuple[int, int]:
    """開いた作業ディレクトリの `(st_dev, st_ino)`。書き込む別のプロセスへ渡し、開き直した場所と突き合わせる。"""
    st = os.fstat(wd.fd)
    return st.st_dev, st.st_ino


def check_dir_id(wd: WorkDir, expected: tuple[int, int]) -> None:
    """開いた作業ディレクトリが `expected` のディレクトリでなければ `EntryUnsafe`（`replaced`）。

    渡した側が保持している保存先を、名前が同じ別の実ディレクトリへ差し替えられたことを書き込む前に知るため。
    """
    if dir_id(wd) != expected:
        raise EntryUnsafe(str(wd.path), "replaced")


def held_dir_id(directory: Path) -> Optional[tuple[int, int]]:
    """`ndf worker run` が渡した結果の保存先（`identity.WORKER_RESULT_DIR_ENV`）が `directory` なら、その `(st_dev, st_ino)`。

    worker の中で保存先を開き直して書く手（`ndf contracts emit --out`・`ndf worker append`・`ndf worker draft`）が、開いた
    場所を `check_dir_id` で突き合わせるのに使う。worker の外か、別の場所へ書くとき・値の形が違うときは None（突き合わせない）。
    """
    held = held_dir()
    if held is None or held[0] != directory:
        return None
    return held[1]


def held_dir() -> Optional[tuple[Path, tuple[int, int]]]:
    """`ndf worker run` が渡した結果の保存先（`identity.WORKER_RESULT_DIR_ENV`）のパスと `(st_dev, st_ino)`。

    worker の外か、値の形が違えば None。保存先の配下だけを書く手（`ndf worker write`）は、None なら書かずに止める。
    この値は呼び出し元が変えられるので、開いた場所との一致を確かめるのに使い、`ndf worker run` が起動したプロセスだという証明には使わない。
    """
    raw = os.environ.get(identity.WORKER_RESULT_DIR_ENV, "")
    dev, _, rest = raw.partition(":")
    ino, _, path = rest.partition(":")
    if not (dev.isdigit() and ino.isdigit() and path and Path(path).is_absolute()):
        return None
    return Path(path), (int(dev), int(ino))


@contextlib.contextmanager
def open_subdir(wd: WorkDir, name: str, *, create: bool = False) -> Iterator[WorkDir]:
    """開いた作業ディレクトリ `wd` の直下の `name` を、名前を根から解き直さずに `wd.fd` から開き、抜けるときに閉じる。

    リンクはたどらない（`EntryUnsafe`（`symlink`））。`create` なら無ければ作る。開いたディレクトリが呼んだ利用者の持ち物で
    なければ `EntryUnsafe`（`replaced`）。突き合わせた `wd` の中だけを書き、ほかの利用者が用意したディレクトリへ書かない。
    """
    path = wd.path / name
    fd, made = _open_child(wd.fd, name, _SEARCH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, path, create=create)
    try:
        _check_created(fd, path)
        yield WorkDir(path, fd, made)
    finally:
        os.close(fd)


@contextlib.contextmanager
def open_existing_subdir(wd: WorkDir, name: str) -> Iterator[WorkDir]:
    """`wd` の直下の既存のディレクトリ `name` を、作らず、リンクをたどらずに `wd.fd` から開き、抜けるときに閉じる。

    読むだけの手が使う。`open_subdir` と違って所有者を問わない（root の持ち物の読み取り専用のチェックアウトも開く）ので、
    ほかの利用者が差し替えられないことは呼ぶ側が `check_unshared` で確かめる。無ければ `FileNotFoundError`、リンクか
    ディレクトリでなければ `EntryUnsafe`（`symlink`・`other`）。
    """
    path = wd.path / name
    try:
        fd = _lookup(wd.fd, name)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR):
            raise EntryUnsafe(str(path), _refused_kind(wd.fd, name)) from None
        raise
    if fd is None:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
    try:
        yield WorkDir(path, fd)
    finally:
        os.close(fd)


# 要素は検索権限だけで開ける記述子にする（読み取り権限の無い共有ディレクトリの配下でも、一覧を読めない書き込み用の保存先でも開ける）。
# `O_PATH` の記述子は `*at` の `dir_fd` に使える。`O_PATH` の無い OS は `O_SEARCH`、それも無ければ `O_RDONLY` に落とす
_SEARCH = getattr(os, "O_PATH", getattr(os, "O_SEARCH", os.O_RDONLY))


def _open_dir_nofollow(path: Path, *, create: bool = False, origin: Optional[Origin] = None) -> tuple[int, bool]:
    """絶対パスのディレクトリを根から 1 要素ずつ `O_NOFOLLOW` で開く。リンクか、ディレクトリでない要素は `EntryUnsafe`。

    どの要素も `_SEARCH` で開く（最後の要素も、名前を指定した作成・削除に要らない一覧の読み取り権限を求めない）。`create` が真なら、無い要素を親の記述子に対する `mkdir` で作る。
    `origin` があれば、末尾の `origin.fresh` 個の要素は呼ぶ側が解いた時点で無かったので、最初の `open` で開けても最初に
    無かった要素として扱い、その手前の要素（無ければ根）の記述子を `origin.anchor` と突き合わせる。
    `create` で作るのは末尾の `origin.fresh` 個だけで、その手前の解いた時点であった要素は作らずに開く。無くなっていれば
    `EntryUnsafe`（`replaced`）で止める（移された親の元の名前に空のディレクトリを作らない）。
    開いた記述子と、最初の `open` に無かった要素を経たか（`WorkDir.created`）を返す。
    """
    parts = path.parts[1:]
    fd = os.open(path.anchor, _SEARCH | os.O_DIRECTORY | os.O_CLOEXEC)
    created = False
    at = len(parts) - (origin.fresh if origin is not None else 0)
    try:
        _check_anchor(fd, origin, path, at=at, opened=0)
        for i, part in enumerate(parts):
            flags = _SEARCH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            observed = None if origin is None else i < at  # 解いた時点であった要素は、アンカーと突き合わせる前に作らない
            child, made = _open_part(fd, part, flags, path, create=create, observed=observed)
            created = created or made
            os.close(fd)
            fd = child
            _check_anchor(fd, origin, path, at=at, opened=i + 1)
    except BaseException:
        os.close(fd)
        raise
    return fd, created


def _open_part(fd: int, part: str, flags: int, path: Path, *, create: bool, observed: Optional[bool]) -> tuple[int, bool]:
    """`_open_child` で開く。`observed` は解いた時点であった（真）・無かった（偽、`fresh`）・観測が無い（None）である。

    あった要素は作らず、無ければ `EntryUnsafe`（`replaced`）にする。
    """
    try:
        return _open_child(fd, part, flags, path, create=create and not observed, fresh=observed is False)
    except FileNotFoundError:
        if observed:  # 解いた時点であった要素が無い: 移された・差し替えられた
            raise EntryUnsafe(str(path), "replaced") from None
        raise


def _check_anchor(fd: int, origin: Optional[Origin], path: Path, *, at: int, opened: int) -> None:
    """根から `opened` 個の要素を開いた記述子が `origin.anchor` の位置（`at`）なら、解いた時点のディレクトリと突き合わせる。

    違えば `EntryUnsafe`（`replaced`）。解いてから開くまでに、あった親を別のディレクトリへ差し替えられると、
    無いと観測した子は差し替え先では既にあるかもしれず、そこへ報告の保存先を作らないため。
    """
    if origin is None or opened != at:
        return
    st = os.fstat(fd)
    if (st.st_dev, st.st_ino) != origin.anchor:
        raise EntryUnsafe(str(path), "replaced")


def _open_child(fd: int, part: str, flags: int, path: Path, *, create: bool, fresh: bool = False) -> tuple[int, bool]:
    """`fd` の直下の `part` をリンクをたどらずに開く。`create` が真で無ければ `fd` に対する `mkdir` で作ってから開く。

    作ってから開き直すまでに、共有の親を書き換えられる手が名前を別の実ディレクトリへ差し替えられる（`O_NOFOLLOW` は
    実ディレクトリを拒まない）。最初に開けなかった名前は既存と確かめられていないので、`mkdir` で作れたときも、間に
    現れた（`FileExistsError`）ときも、開いた記述子を `_check_created` で確かめ、落ちれば初期化せずに
    `EntryUnsafe`（`replaced`）で止める。`fresh`（呼ぶ側が解いた時点で無かった）なら最初に開けたときも同じく確かめる。
    最初に開けた既存の要素なら偽、作った・間に現れた・`fresh` なら真を記述子と組で返す。
    """
    try:
        child = os.open(part, flags, dir_fd=fd)
    except FileNotFoundError:
        if not create:
            raise
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR):
            raise EntryUnsafe(str(path), _refused_kind(fd, part)) from None
        raise
    else:
        if not fresh:
            return child, False
        return _checked(child, path), True
    with contextlib.suppress(FileExistsError):  # noqa: NDF402 ファイル: 間に現れた名前も下の確かめを通す
        os.mkdir(part, dir_fd=fd)
    child, _ = _open_child(fd, part, flags, path, create=False)
    return _checked(child, path), True


def _checked(child: int, path: Path) -> int:
    """`_check_created` を通った記述子を返す。落ちれば閉じてから上げる。"""
    try:
        _check_created(child, path)
    except BaseException:
        os.close(child)
        raise
    return child


def _check_created(fd: int, path: Path) -> None:
    """最初に無かった名前で開いたディレクトリが、呼んだ利用者の持ち物であることを確かめる。違えば `EntryUnsafe`（`replaced`）。

    ここで止まるのは、ほかの利用者が持ち込んだディレクトリである（ほかの利用者は呼んだ利用者がオーナーのディレクトリを作れない）。
    オーナーが一致しても同一とは言えない。sticky bit の無い共有の親では、別の利用者が呼んだ利用者の既存のディレクトリを
    同じ親の中でこの名前へ改名でき、オーナーは変わらない。中身の有無も根拠にしない（同じ保存先を同じ利用者が別々の
    worker の名前で並行して準備すると、先に終えた呼び出しの報告が置かれた正規のディレクトリを開く）。そのため経たことを
    `WorkDir.created` で返し、初期化する側が `check_entries` で自分の名前が無いことを確かめる。
    以後の操作はこの記述子に対する相対なので、確かめた後に名前を差し替えられても差し替え先には当たらない。
    """
    st = os.fstat(fd)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
        raise EntryUnsafe(str(path), "replaced")


def _refused_kind(fd: int, part: str) -> str:
    """開けなかった要素の種類。Linux は `O_DIRECTORY | O_NOFOLLOW` でリンクを開くと `ENOTDIR` を返すので、`lstat` で見分ける。"""
    try:
        st = os.stat(part, dir_fd=fd, follow_symlinks=False)
    except OSError:  # noqa: NDF401 ファイル: 見分けられなければリンクでもディレクトリでもない要素として拒む
        return "other"
    return "symlink" if stat.S_ISLNK(st.st_mode) else "other"
