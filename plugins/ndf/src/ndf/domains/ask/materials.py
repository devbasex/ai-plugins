"""対象と資料を実物で確かめ、開く URL・バージョン・本文を決める（#7575）。

- `github`: GitHub に在るかを読む。ファイルは push 済みに限り、コミットで固定した URL にする
- `inline`: 手元のファイルの全文を、質問の中で読めるように載せる
- `url`: 形だけを見る。応答が 200 でも読む人が開けるかは分からないので、要求を送らず「確かめていない」とする

質問の全体で載せられるか（ほかの根拠や準備の文と合わせた量）は見ない。組んだ側が確かめる。
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import re
from collections.abc import Iterable, Mapping
from functools import cached_property
from pathlib import Path
from typing import Any, NamedTuple, NoReturn, Optional
from urllib.parse import quote, unquote, urlsplit

from ndf.adapters import github, github_pulls, run_log
from ndf.adapters.git import Git, GitError
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import limits
from ndf.domains.ask import evidence
from ndf.safe_read import read_regular

LIMIT = "ask.material"
KIND = "unopenable"  # 誤りの種類
# 開けるかを確かめた結果（`opened`）: 在ると確かめた・質問の中で読める・確かめていない
CONFIRMED, INLINE, UNCONFIRMED = "confirmed", "inline", "unconfirmed"
ONLY_HERE = "開けるのはこの端末だけ"
_NOT_FOUND = 404
_NO_COMMIT = 422  # コミットの API は、無い SHA に 404 でなく 422 を返す
_VERSION_CHARS = 12
_COMMIT = re.compile(r"https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/commit/(?P<sha>[0-9a-f]{7,40})")
_BLOB = re.compile(r"https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/blob/(?P<ref>[^/?#]+)/(?P<path>[^?#]+)(?P<rest>(?:[?#].*)?)")
_LINES = re.compile(r"#L(?P<start>\d+)(?:-L(?P<end>\d+))?$")
_FULL_SHA = re.compile(r"[0-9a-f]{40}")

_PUSH_OR_INLINE = "push するか、kind を inline にして全文を質問に載せる"
_RETRY_OR_INLINE = "もう一度出すか、kind を inline にして全文を質問に載せる"
_FIX_PLACE = "番号か URL を直すか、読める認証で出し直す"
_THREE_WAYS = (
    "push して kind を github にする、共有文書に置いて kind を url にする、行の範囲（<パス>:<始め>-<終わり>）で絞る、のどれかにする"
)


class _Refused(Exception):
    """資料を載せられない。`rewrite` は出し方。"""

    def __init__(self, reason: str, rewrite: str) -> None:
        super().__init__(reason)
        self.rewrite = rewrite


class Checked(NamedTuple):
    """確かめた資料（渡した順。誤りのあるものは入らない）と、誤り（種類・項目の名前・書かれた場所・理由・出し方）の並び。"""

    materials: list[dict[str, Any]]
    problems: list[dict[str, str]]


def checked(given: Iterable[tuple[str, Mapping[str, Any]]], cwd: Path) -> Checked:
    """項目の名前（`target`・`materials/0` など）と資料の組を、すべて確かめる。誤りは例外にせず、まとめて返す。

    資料には `url`・`opened` と、決まれば `version` を足す。`inline` には `body`・`redacted`、この端末だけの URL には `note`、
    `github` には読めれば抜粋（`evidence.excerpt_of`）も足す。
    どの文も、定義したシークレットの値だけを伏せる。
    """
    there, materials, problems = _There(cwd), [], []
    for name, material in given:
        try:
            found = _look_up(material["kind"], material["place"], there)
        except _Refused as exc:
            row = {"kind": KIND, "name": name, "found": material["place"], "reason": str(exc), "rewrite": exc.rewrite}
            problems.append(redacted(row))
        else:
            materials.append(redacted({**material, **found}))
    return Checked(materials, problems)


def _look_up(kind: str, place: str, there: _There) -> dict[str, Any]:
    if kind == "github":
        return _github(place, there)
    if kind == INLINE:
        return _inline(place, there.cwd)
    return _url(place)


def redacted(value: Any) -> Any:
    """値の中のどの文も、定義したシークレットの値だけを伏せる。"""
    if isinstance(value, str):
        return run_log.redact_values(value)
    if isinstance(value, Mapping):
        return {redacted(key): redacted(inner) for key, inner in value.items()}
    return [redacted(inner) for inner in value] if isinstance(value, list) else value


class _There:
    """資料を読む場所。GitHub の接続とリポジトリの名前は、必要なときに 1 回だけ求める。"""

    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd

    @cached_property
    def hub(self) -> github.GitHub:
        """リポジトリの名前は要求のパスに書くので、接続には持たせない。"""
        return github.GitHub("", github.client())

    @cached_property
    def repo(self) -> str:
        """`#<番号>` の指すリポジトリ。gh も通信で調べるので、読めなければリモートの URL から決める。"""
        try:
            return github_pulls.default_repo(self.cwd, GitHubError)
        except GitHubError:
            return _remote_repo(Git(self.cwd))


def _remote_repo(git: Git) -> str:
    try:
        return git.remote_repo()
    except GitError as exc:
        raise _Refused(f"GitHub のリポジトリを決められない: {exc}", "kind を inline か url にする") from None


# github


def _github(place: str, there: _There) -> dict[str, Any]:
    if (issue := evidence.ISSUE.fullmatch(place)) is not None:
        repo = issue["url"] or issue["repo"] or there.repo
        return _issue_or_pull(repo, int(issue["number"]), "/pull/" in place, there)
    if (commit := _COMMIT.fullmatch(place)) is not None:
        return _pinned_commit(commit["repo"], commit["sha"], there)
    if (blob := _BLOB.fullmatch(place)) is not None:
        return _pinned_blob(blob, there)
    if "://" in place:
        raise _Refused(
            "GitHub のファイル（/blob/）・Issue・PR・コミットの URL でない（コメントは指せない）",
            "指す先の URL に直すか、kind を url にして version を書く",
        )
    return _pushed_file(place, there)


def _issue_or_pull(repo: str, number: int, is_pull: bool, there: _There) -> dict[str, Any]:
    """Issue か PR。通信の失敗・5xx・回数の上限なら、確かめていない資料として通す。"""
    try:
        raw = there.hub.rest("GET", f"/repos/{repo}/issues/{number}")
        is_pull = evidence.is_pull(raw)
        version = there.hub.of_repo(repo).pull(number).head_sha if is_pull else raw["updated_at"]
    except GitHubError as exc:
        if not exc.recoverable:
            _refuse_unread(exc, _FIX_PLACE)
        # Issue か PR か分からないまま読めなければ、書かれた形のままにする（GitHub は /issues/ から PR へ送る）
        return {"url": evidence.numbered_url(repo, number, is_pull), "opened": UNCONFIRMED}
    url = evidence.numbered_url(repo, number, is_pull)
    return {"url": url, "opened": CONFIRMED, "version": version, **evidence.excerpt_of(evidence.issue_words(raw))}


def _pinned_commit(repo: str, sha: str, there: _There) -> dict[str, Any]:
    try:
        raw = there.hub.rest("GET", f"/repos/{repo}/commits/{sha}")
    except GitHubError as exc:
        _refuse_unread(exc, _FIX_PLACE)
    url = f"{github_pulls.GITHUB_URL}{repo}/commit/{raw['sha']}"
    return {"url": url, "opened": CONFIRMED, "version": raw["sha"], **evidence.excerpt_of(raw["commit"]["message"])}


def is_missing(exc: GitHubError) -> bool:
    """GitHub に無いか、この認証では読めない失敗か（どちらも同じ応答になる）。"""
    return exc.status == _NOT_FOUND


def _refuse_unread(exc: GitHubError, rewrite: str) -> NoReturn:
    if exc.status in (_NOT_FOUND, _NO_COMMIT):
        raise _Refused("GitHub に無いか、この認証では読めない", rewrite) from None
    raise _Refused(f"GitHub で確かめられない: {exc}", f"もう一度出す。続くなら、{rewrite}") from None


def _pinned_blob(blob: re.Match[str], there: _There) -> dict[str, Any]:
    """URL で指したファイル。ブランチの名前はコミットに替える。URL の残り（行の範囲など）は替えない。"""
    repo, ref, path = blob["repo"], blob["ref"], blob["path"]
    if _FULL_SHA.fullmatch(ref) is None:
        try:
            ref = there.hub.rest("GET", f"/repos/{repo}/commits/{ref}")["sha"]
        except GitHubError as exc:
            if exc.recoverable:
                _refuse_unread(exc, _RETRY_OR_INLINE)
            raise _Refused(
                "URL の中のブランチの名前を決められない（無いか、名前に / がある）",
                "ブランチの名前の代わりにコミットを書いた URL（/blob/<コミット>/<パス>）にする",
            ) from None
    try:
        found = _file_at(there.hub, repo, unquote(path), ref)
    except GitHubError as exc:
        _refuse_unread(exc, _PUSH_OR_INLINE)
    if found is None:
        raise _Refused("ファイルでない", "フォルダでなくファイルを指す")
    url = f"{github_pulls.GITHUB_URL}{repo}/blob/{ref}/{path}{blob['rest']}"
    return {"url": url, "opened": CONFIRMED, "version": ref, **_blob_excerpt(found, blob["rest"], place=blob[0])}


def _blob_excerpt(raw: Mapping[str, Any], rest: str, place: str) -> dict[str, Any]:
    """GitHub が返したファイルの、URL の行の範囲（無ければ始め）の抜粋。1 MB を超えるファイルは中身が返らないので、付けない。"""
    if not raw["content"]:
        return {}
    text = base64.b64decode(raw["content"]).decode("utf-8", errors="replace")
    found = _LINES.search(rest)
    rows = None if found is None else (int(found["start"]), int(found["end"] or found["start"]))
    if rows is not None:
        try:
            evidence.check_rows(text, rows, place)
        except evidence.EvidenceError as exc:
            raise _Refused(str(exc), "在る行の範囲に直す") from None
    return evidence.excerpt_of(text, rows)


def _file_at(hub: github.GitHub, repo: str, path: str, commit: str) -> Optional[dict[str, Any]]:
    """GitHub の、`commit` のファイルの応答。ファイルでなければ None。"""
    raw = hub.rest("GET", f"/repos/{repo}/contents/{quote(path)}", params={"ref": commit})
    return raw if isinstance(raw, dict) and raw["type"] == "file" else None


def _pushed_file(place: str, there: _There) -> dict[str, Any]:
    """リポジトリのファイル。中身が `HEAD` と同じで、最後に変えたコミットが GitHub に在ることを確かめる。"""
    path, content, rows = _read_local(place, there.cwd, _PUSH_OR_INLINE)
    git = Git(path.parent)
    try:
        git = Git(git.toplevel())
        name = path.relative_to(git.workdir()).as_posix()
        entry = next(iter(git.tree_entries("HEAD", name)), None)
        if entry is None:
            raise _Refused("Git で追跡していないか、まだコミットしていない", _PUSH_OR_INLINE)
        blob = entry[2]
        if git.hash_files(name) != [blob]:
            raise _Refused("コミットしていない変更がある", _PUSH_OR_INLINE)
        commit = git.run("--literal-pathspecs", "rev-list", "-1", "HEAD", "--", name).strip()
    except GitError as exc:
        raise _Refused(f"Git で確かめられない: {exc}", _PUSH_OR_INLINE) from None
    repo = _remote_repo(git)
    try:
        found = _file_at(there.hub, repo, name, commit)
        pushed = found is not None and found["sha"] == blob
    except GitHubError as exc:
        if not is_missing(exc):
            _refuse_unread(exc, _RETRY_OR_INLINE)
        pushed = False
    if not pushed:
        raise _Refused(f"最後に変えたコミットが GitHub の {repo} に無い（push していないか、この認証では読めない）", _PUSH_OR_INLINE)
    lines = "" if rows is None else f"#L{rows[0]}" if rows[0] == rows[1] else f"#L{rows[0]}-L{rows[1]}"
    url = f"{github_pulls.GITHUB_URL}{repo}/blob/{commit}/{quote(name)}{lines}"
    excerpt = evidence.excerpt_of(content.decode("utf-8", errors="replace"), rows)
    return {"url": url, "opened": CONFIRMED, "version": commit, **excerpt}


# inline・url


def _read_local(place: str, cwd: Path, rewrite: str) -> tuple[Path, bytes, Optional[tuple[int, int]]]:
    """手元のファイルのリンクをたどったパス・中身・行の範囲。"""
    try:
        name, rows = evidence.split_place(place)
        path = (cwd / name).resolve()
        read = read_regular(path)
        if read is None:
            raise _Refused(f"ファイルが無いか読めない: {name}", "在るファイルのパスに直す")
        if rows is not None:
            evidence.check_rows(read[0].decode("utf-8", errors="replace"), rows, place)
    except evidence.EvidenceError as exc:
        raise _Refused(str(exc), rewrite) from None
    return path, read[0], rows


def _inline(place: str, cwd: Path) -> dict[str, Any]:
    """手元のファイルの全文（行の範囲があれば、その行）。伏せる値は、切り出す前の全文で決める。"""
    _, raw, rows = _read_local(place, cwd, "在る行の範囲に直す")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:
        raise _Refused("文字（UTF-8）のファイルでない", _THREE_WAYS)
    start, end = 0, len(text)
    if rows is not None:
        lines = text.splitlines(keepends=True)
        start, end = (len("".join(lines[:row])) for row in (rows[0] - 1, rows[1]))
    body = run_log.redact_values(text, start, end)
    rows_top, chars_top = int(limits.value(LIMIT, "count")), int(limits.value(LIMIT, evidence.MAX_CHARS))
    if (count := len(body.splitlines())) > rows_top or len(body) > chars_top:
        size = f"{count} 行・{len(body)} 字。上限は {rows_top} 行・{chars_top} 字"
        raise _Refused(f"大きすぎて、質問の中に全文を載せられない（{size}）", _THREE_WAYS)
    version = hashlib.sha256(raw).hexdigest()[:_VERSION_CHARS]
    return {"url": None, "opened": INLINE, "version": version, "body": body, evidence.REDACTED: body != text[start:end]}


def _url(place: str) -> dict[str, Any]:
    try:
        parts = urlsplit(place)
        host = parts.hostname
    except ValueError:
        host = None
    if host is None or parts.scheme not in ("http", "https"):
        raise _Refused("http か https の URL でない", "https:// から始まる URL を書く。手元のファイルなら kind を inline にする")
    return {"url": place, "opened": UNCONFIRMED, **({"note": ONLY_HERE} if _is_this_machine(host) else {})}


def _is_this_machine(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host == "localhost" or host.endswith(".localhost")
    return address.is_loopback or address.is_unspecified
