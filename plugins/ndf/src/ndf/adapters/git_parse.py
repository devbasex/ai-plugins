"""git の出力と URL の読み取り（純粋な関数。git を起動しない）。

`ndf.adapters.git` が起動した git の出力の形と、リモートの URL の形をここで読む。呼ぶ側は `ndf.adapters.git` から同じ名前で引く。
読めない出力は `GitError` で返し、黙って空を返さない。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple, Optional
from urllib.parse import urlsplit, urlunsplit

from ndf.values import URL_USERINFO

# git の出力のうち UTF-8 でないバイト（パスの名前など）を、引数に渡すと元のバイトへ戻る形で持つ符号化の誤りの扱い
SURROGATE = "surrogateescape"
# 完全な SHA と、検証に使える短い SHA（git の既定の短縮の長さ以上）
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
SHORT_SHA = re.compile(r"^[0-9a-f]{7,40}$")
# `git diff --shortstat` の 1 行（`N files changed, A insertions(+), D deletions(-)`）
_SHORTSTAT = re.compile(r"(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?")
# scp の形のリモートの URL（`[<利用者>@]<ホスト>:<パス>`）
_SCP_URL = re.compile(r"^(?:[^@/:]+@)?(?P<host>[^/:]+):(?P<path>.+)$")
# scp の形のリモートの URL のホストだけを読む形（`host_of_url` が使う）。`_SCP_URL` と違い、先頭からの部分一致で
# コロンの後のパスは空でよく、空白の後ろは見ない。利用者とホストには空白を含めず、ホストには `@` を含めてよい
_SCP_HOST = re.compile(r"(?:[^@/\s]+@)?([^:/\s]+):")
# GitHub のリモートの URL のスキームと、そのスキームで GitHub を指すホスト（`ssh.github.com` は SSH を 443 番で使う接続先）
GITHUB_HOST = "github.com"
_SSH_HOSTS = frozenset({GITHUB_HOST, f"ssh.{GITHUB_HOST}"})
_GITHUB_HOSTS = {"https": frozenset({GITHUB_HOST}), "http": frozenset({GITHUB_HOST}), "git": frozenset({GITHUB_HOST}), "ssh": _SSH_HOSTS}
# git の引数に渡してよい GitHub の URL の 3 つの形（全体一致で使う）。方式は小文字だけを受け（git は `HTTPS://` を `remote-HTTPS` という
# 別の helper で読もうとして失敗する）、ホスト名だけ大文字小文字を区別しない。`re.ASCII` は `ı` などの別の文字が大文字小文字の同一視で一致するのを防ぐ。クエリ・`#`・空白・`%`・余分なパスの要素はどの形にも合わない
_TARGET_REPO_PATH = r"(?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+)/?"
_TARGET_URLS = tuple(
    re.compile(head + _TARGET_REPO_PATH, re.ASCII)
    for head in (
        r"https://(?:(?P<secret>[^\s/?#@%\\]*)@)?(?i:github\.com)(?::443)?/",
        r"ssh://git(?P<secret>:[^\s/?#@%\\]*)?@(?i:github\.com)(?::22)?/",
        r"git@(?i:github\.com):",
    )
)

# GitHub のリポジトリのパス。所有者と名前に使える文字だけを受け、クエリ・フラグメント・余分な階層を含むパスは受けない
_REPO_PATH = re.compile(r"^/?(?P<owner>[A-Za-z0-9-]+)/(?P<name>[A-Za-z0-9._-]+?)(?:\.git)?/?$")

# git の誤りの文に出る URL の、伏せる部分（利用者の情報と、`?`・`#` から後ろ）。トークンを URL に埋めたリモートの誤りに出る
_URL_QUERY = re.compile(r"(://[^\s?#]*[?#])\S+")
# `?`・`#` を含んだまま `@` に当たる範囲は、パスワードかクエリかを見分けられないので、空白までを全部伏せる。userinfo だけを
# 置き換えると `?` が消え、`_URL_QUERY` が後ろのトークンを伏せられない
_URL_UNSPLIT = re.compile(r"(?<=://)[^\s/@]*[?#][^\s/@]*@\S*")
# `git log --format` で各コミットの行の先頭に置くマーカー（差分の統計の行と見分ける）
_COMMIT_MARK = "@"
# `name_status_log` の `-z` の出力で、コミットの見出しの項目の先頭に置くマーカー（`--raw` の項目は `:` で始まる）
_HEAD_MARK = "\x01"

# `git log` が標準出力へ混ぜる、差分を省いた警告の行の先頭（`LC_ALL=C`）
_DIFF_WARNING = "diff: warning: "
# `git log` の 1 コミット（コミット・親・（状態・パス・変更前の blob・変更前のモード））
LogEntry = tuple[str, tuple[str, ...], list[tuple[str, str, str, str]]]

# ブランチの参照の接頭辞（`git worktree list --porcelain` の branch の行）
HEADS = "refs/heads/"
# 別の git が同じ参照を先に更新したときの `git fetch` の誤り（1 つ目の形は新しい git、2 つ目は参照を 1 つずつ更新する古い git と、ロックのファイルの取り合い）
_REF_RACE = re.compile(
    r"fetching ref .* failed: (?:incorrect old value provided|reference already exists)"
    r"|cannot lock ref .*(?:but expected|reference already exists|File exists)"
)
# 間を置いてもう一度打てば通りうる `git` の誤り: GitHub の 5xx・通信の切れ・別の git とのロックのファイルの取り合い（#6068）
_PASSING = re.compile(
    r"returned error: 5\d\d|RPC failed|early EOF|hung up unexpectedly|unexpected disconnect|Could not resolve host"
    r"|Connection (?:timed out|reset|refused|closed)|Failed to connect|Operation timed out|Internal Server Error"
    r"|(?:Unable to create|could not lock config file) .*File exists"
)


class GitError(Exception):
    """git が失敗した・出力が読めない・引数が誤り。"""


def is_ref_race(stderr: str) -> bool:
    """`git fetch` の標準エラーが、別の git との参照の更新のぶつかりを表すか（もう一度打てば通る。#5956）。"""
    return _REF_RACE.search(stderr) is not None


def is_passing(stderr: str) -> bool:
    """git の誤りの文が、間を置いてもう一度打てば通りうる失敗（参照の更新のぶつかりを含む）を表すか（#6068）。"""
    return is_ref_race(stderr) or _PASSING.search(stderr) is not None


def mask_urls(text: str) -> str:
    """git の誤りの文から、URL の認証情報とクエリを伏せる（結果 JSON・ログに出すため）。"""
    return _URL_QUERY.sub(r"\1***", URL_USERINFO.sub("***@", _URL_UNSPLIT.sub("***", text)))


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


def decode_output(raw: bytes) -> str:
    """git の出力のバイト列を文字列にする。UTF-8 でないバイト（パスの名前など）は、引数に渡すと元のバイトへ戻る形で持つ。"""
    return raw.decode("utf-8", SURROGATE)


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
        out[name.decode("utf-8", SURROGATE)] = (mode.decode("ascii"), raw[end + 1 : end + 1 + id_bytes].hex())
        at = end + 1 + id_bytes
    return out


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


def host_of_url(url: str) -> Optional[str]:
    """git の URL（https・ssh・scp の形）のホスト（小文字）。読めなければ None。"""
    tail = url.strip()
    if "://" in tail:
        try:
            return urlsplit(tail).hostname
        except ValueError:  # noqa: NDF401 利用者の入力: 形の違う URL はホストを読めない
            return None
    found = _SCP_HOST.match(tail)
    return found.group(1).lower() if found else None


class GitHubTarget(NamedTuple):
    """引数に渡す GitHub の URL の中身。URL そのものは認証情報を含み得るので持たない。"""

    repo: str
    secret: bool


def github_target(url: str) -> Optional[GitHubTarget]:
    """URL の全体が 3 つの形（https・ssh・scp）に合えばリポジトリと認証情報の有無。合わなければ None。

    送り先を確かめる側が使う。`repo_of_url` と違い、前後の空白も、GitHub の別の接続先（`ssh.github.com`）も受けない。
    """
    m = next((m for m in (pattern.fullmatch(url) for pattern in _TARGET_URLS) if m), None)
    if m is None:
        return None
    owner, name = m["owner"], m["name"].removesuffix(".git")
    if owner in (".", "..") or name in ("", ".", ".."):
        return None
    return GitHubTarget(f"{owner}/{name}", m.groupdict().get("secret") is not None)


# 取得元の確かめ（`source_of_url`）が受ける GitHub の SSH の接続先（ホストと URL のポート。None は URL にポートが無い）
_SSH_ENDPOINTS = frozenset({(GITHUB_HOST, None), (GITHUB_HOST, 22), (f"ssh.{GITHUB_HOST}", 443)})
# スキームの無い SSH の URL（`<ユーザー>@<ホスト>:<パス>`）
_SCP_USER = re.compile(r"^(?P<user>[^@/:]+)@(?P<host>[^/:]+):")
# HTTPS の転送（リダイレクト）に従わない git の設定。確かめた URL と別のリポジトリから取得しない（#5233）
NO_REDIRECTS = ("-c", "http.followRedirects=false")
# 確かめのための取得（`fetch_ref` の `probe`・`ensure_blob`）の git の設定。転送に従わず、設定済みの bundle を取得しない（#5233）
PROBE_CONFIG = (*NO_REDIRECTS, "-c", "fetch.bundleURI=")
# 確かめのための取得の引数。`FETCH_HEAD`・追跡参照を書かず、自動メンテナンス・コミットグラフ・サブモジュールの取得を走らせない
PROBE_FETCH = ("--no-write-fetch-head", "--no-auto-maintenance", "--no-write-commit-graph", "--recurse-submodules=no", "--refmap=")


class RemoteSource(NamedTuple):
    """リモートの取得元の形（`source_of_url`）。取得の URL も認証情報も持たない。

    `repo` は `<所有者>/<リポジトリ>`（`repo_of_url` と同じ値）、`secure` は相手を検証できる GitHub の HTTPS か SSH の形か、`kind` は
    `https`・`ssh`・`other`。`match_url` は HTTPS だけで、取得の URL からユーザー情報を除いた値（通信の設定の照会にだけ使い、
    結果・注意・状態に書かない）。`host`・`port` は SSH だけで、URL のホスト（小文字）と、URL にあるときだけのポート。"""

    repo: Optional[str]
    secure: bool
    kind: str
    match_url: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None


def source_of_url(url: str) -> RemoteSource:
    """取得の URL の形を判定する（#5233 の「取得元と通信の確かめ方」）。HTTPS は `github.com` のポート 443（省略可）、SSH は
    ユーザーが `git` で GitHub の SSH の接続先のものだけを `secure` にする。クエリ・フラグメントのある URL、`http`・`git`・`file`
    などのスキームと、ほかのホストは `secure` が偽。"""
    url = url.strip()
    other = RemoteSource(repo_of_url(url), False, "other")
    if other.repo is None or "?" in url or "#" in url:
        return other
    if "://" not in url:
        m = _SCP_USER.match(url)
        # 接続先のポートは SSH の設定で決まるので、`ssh -G` の確かめ（`transport_verified`）に任せる
        if m is None or m["user"] != "git" or m["host"].lower() not in _SSH_HOSTS:
            return other
        return RemoteSource(other.repo, True, "ssh", host=m["host"].lower())
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return other
    scheme = url.partition("://")[0]
    if scheme == "https" and parts.hostname == GITHUB_HOST and port in (None, 443):
        plain = urlunsplit(("https", parts.netloc.rpartition("@")[2], parts.path, "", ""))
        return RemoteSource(other.repo, True, "https", match_url=plain)
    if scheme == "ssh" and parts.username == "git" and parts.password is None and (parts.hostname, port) in _SSH_ENDPOINTS:
        return RemoteSource(other.repo, True, "ssh", host=parts.hostname, port=port)
    return other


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


def nul_paths(text: str) -> list[str]:
    """`-z` の出力（NUL 区切りのパス一覧）を空の項目を除いて読む。"""
    return [p for p in text.split("\0") if p]
