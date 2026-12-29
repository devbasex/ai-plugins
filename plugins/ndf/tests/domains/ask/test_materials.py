"""対象と資料を実物で確かめる部品（#7575）。git は一時のリポジトリ、GitHub は `httpx.MockTransport` で回答する。"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from githubkit import GitHub as Client
from ndf.adapters import github, github_pulls
from ndf.domains.ask import materials

TOKEN = "ghp_" + "a1B2" * 9
KEY = "-----BEGIN PRIVATE KEY-----\nQUJDRA\n-----END PRIVATE KEY-----"
SHA = "c" * 40
API = "/repos/o/r"
Hub = Callable[[dict[str, Any]], None]


def _git(cwd: Path, *args: str) -> str:
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *ident, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _commit(cwd: Path, name: str, text: str) -> str:
    (cwd / name).write_text(text, encoding="utf-8")
    _git(cwd, "add", name)
    _git(cwd, "commit", "-qm", name)
    return _git(cwd, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "remote", "add", "origin", "https://github.com/o/r.git")
    monkeypatch.setattr(github_pulls, "default_repo", lambda cwd, error: "o/r")
    return tmp_path


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> Hub:
    """要求のパス（`ref` があれば `<パス>@<ref>`）→ 応答の本文か状態。無いパスは 404。"""

    def serve(answers: dict[str, Any]) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            ref = request.url.params.get("ref")
            answer = answers.get(request.url.path + (f"@{ref}" if ref else ""), 404)
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(answer, json={"message": "x"}) if isinstance(answer, int) else httpx.Response(200, json=answer)

        api = Client("t", transport=httpx.MockTransport(handler), http_cache=False, auto_retry=False)
        monkeypatch.setattr(github, "client", lambda: api)

    serve({})
    return serve


def _check(cwd: Path, kind: str, *places: str) -> materials.Checked:
    return materials.checked([(f"materials.{i}", {"kind": kind, "place": p, "title": "題"}) for i, p in enumerate(places)], cwd)


def _one(cwd: Path, kind: str, place: str) -> dict[str, Any]:
    got = _check(cwd, kind, place)
    assert got.problems == []
    return got.materials[0]


def _problem(cwd: Path, kind: str, place: str) -> dict[str, str]:
    got = _check(cwd, kind, place)
    assert got.materials == [] and got.problems[0]["found"] == place
    return got.problems[0]


# github のファイル


def test_未追跡_未コミット_未pushのファイルは_どれも誤りと出し方をまとめて返す(repo: Path, hub: Hub) -> None:
    _commit(repo, "changed.md", "one\n")
    (repo / "changed.md").write_text("two\n", encoding="utf-8")
    (repo / "untracked.md").write_text("one\n", encoding="utf-8")
    (repo / "staged.md").write_text("one\n", encoding="utf-8")
    _git(repo, "add", "staged.md")
    _commit(repo, "local.md", "one\n")
    got = _check(repo, "github", "untracked.md", "staged.md", "changed.md", "local.md")
    assert got.materials == []
    assert [row["name"] for row in got.problems] == [f"materials.{i}" for i in range(4)]
    assert all("push" in row["rewrite"] and "inline" in row["rewrite"] for row in got.problems)


def test_push済みのファイルは_別のファイルの未pushのコミットがあっても_最後に変えたコミットで固定する(repo: Path, hub: Hub) -> None:
    pushed = _commit(repo, "計画.md", "one\ntwo\nthree\n")
    blob = _git(repo, "rev-parse", "HEAD:計画.md")
    _commit(repo, "other.md", "x\n")
    hub({f"{API}/contents/計画.md@{pushed}": {"type": "file", "sha": blob}})
    got = _one(repo, "github", "計画.md:2-3")
    assert got["url"] == f"https://github.com/o/r/blob/{pushed}/%E8%A8%88%E7%94%BB.md#L2-L3"
    assert (got["opened"], got["version"]) == ("confirmed", pushed)


def test_ファイルは_GitHubを読めなければ止めて_再実行かinlineを案内する(repo: Path, hub: Hub) -> None:
    pushed = _commit(repo, "a.md", "one\n")
    hub({f"{API}/contents/a.md@{pushed}": httpx.ConnectError("切れた")})
    rewrite = _problem(repo, "github", "a.md")["rewrite"]
    assert "もう一度" in rewrite and "inline" in rewrite


@pytest.mark.parametrize("place", ["none.md", "a.md:2", "a.md:0"])
def test_無いファイルと無い行は誤りを返す(repo: Path, hub: Hub, place: str) -> None:
    _commit(repo, "a.md", "one\n")
    for kind in ("github", "inline"):
        assert _problem(repo, kind, place)["reason"]


def test_GitHubのURLのファイルは_ブランチの名前だけをコミットに替える(repo: Path, hub: Hub) -> None:
    hub({f"{API}/commits/main": {"sha": SHA}, f"{API}/contents/docs/a b.md@{SHA}": {"type": "file", "sha": "b" * 40}})
    got = _one(repo, "github", "https://github.com/o/r/blob/main/docs/a%20b.md?plain=1#L1-L2")
    assert (got["url"], got["version"]) == (f"https://github.com/o/r/blob/{SHA}/docs/a%20b.md?plain=1#L1-L2", SHA)


def test_ブランチの名前を決められないURLは_コミットのURLで書くよう返す(repo: Path, hub: Hub) -> None:
    assert "/blob/<コミット>/" in _problem(repo, "github", "https://github.com/o/r/blob/feature/x/a.md")["rewrite"]


# github の Issue・PR・コミット

PULL = {
    "number": 7, "state": "open", "merged": False, "head": {"sha": SHA, "ref": "x", "repo": None}, "base": {"ref": "main", "repo": None},
    "body": "", "title": "t", "mergeable_state": "clean", "user": {"login": "u"}, "author_association": "OWNER",
}  # fmt: skip


@pytest.mark.parametrize("place", ["#7", "o/r#7", "https://github.com/o/r/issues/7"])
def test_PRはどの書き方でも_pullのURLと先頭のコミットになる(repo: Path, hub: Hub, place: str) -> None:
    hub({f"{API}/issues/7": {"html_url": "https://github.com/o/r/pull/7", "updated_at": "2026-12-29T00:00:00Z"}, f"{API}/pulls/7": PULL})
    got = _one(repo, "github", place)
    assert (got["url"], got["opened"], got["version"]) == ("https://github.com/o/r/pull/7", "confirmed", SHA)


def test_Issueは最後に変わった時刻を_コミットは全部の桁をバージョンにする(repo: Path, hub: Hub) -> None:
    hub(
        {
            f"{API}/issues/8": {"html_url": "https://github.com/o/r/issues/8", "updated_at": "2026-12-29T00:00:00Z"},
            f"{API}/commits/ccccccc": {"sha": SHA},
        }
    )
    issue, commit = _check(repo, "github", "#8", "https://github.com/o/r/commit/ccccccc").materials
    assert (issue["url"], issue["version"]) == ("https://github.com/o/r/issues/8", "2026-12-29T00:00:00Z")
    assert (commit["url"], commit["version"]) == (f"https://github.com/o/r/commit/{SHA}", SHA)


@pytest.mark.parametrize("place", ["#7", "https://github.com/o/r/pull/7", f"https://github.com/o/r/commit/{SHA}"])
def test_無いIssueとPRとコミットは誤りを返す(repo: Path, hub: Hub, place: str) -> None:
    hub({f"{API}/commits/{SHA}": 422})  # 実物の API は、無い SHA に 422 を返す
    assert "無いか" in _problem(repo, "github", place)["reason"]


@pytest.mark.parametrize("failure", [httpx.ConnectError("切れた"), 500], ids=["通信の失敗", "5xx"])
def test_IssueとPRは_読めないだけなら確かめていないとして通す(repo: Path, hub: Hub, failure: Any) -> None:
    hub({f"{API}/issues/7": failure})
    got = _check(repo, "github", "#7", "https://github.com/o/r/pull/7").materials
    assert [(m["url"], m["opened"]) for m in got] == [
        ("https://github.com/o/r/issues/7", "unconfirmed"),
        ("https://github.com/o/r/pull/7", "unconfirmed"),
    ]


# inline


def test_inlineは手元のファイルの全文か_指した行を返す(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("one\ntwo\nthree\n", encoding="utf-8")
    whole, part = _check(tmp_path, "inline", "a.md", "a.md:2").materials
    assert (whole["body"], whole["url"], whole["opened"], whole["redacted"]) == ("one\ntwo\nthree\n", None, "inline", False)
    assert (part["body"], len(part["version"])) == ("two\n", 12)


@pytest.mark.parametrize(
    "raw", [b"\x89PNG\x00", "表".encode("cp932"), b"x\n" * 961, b"x" * 80001], ids=["バイナリ", "UTF-8でない", "1行超え", "1字超え"]
)
def test_文字でないか大きすぎるファイルは_出し方の3つを返す(tmp_path: Path, raw: bytes) -> None:
    (tmp_path / "a").write_bytes(raw)
    rewrite = _problem(tmp_path, "inline", "a")["rewrite"]
    assert all(way in rewrite for way in ("github", "url", "行の範囲"))


def test_上限ちょうどのファイルは_切らずに載る(tmp_path: Path) -> None:
    text = "x\n" * 960
    (tmp_path / "a").write_text(text, encoding="utf-8")
    assert _one(tmp_path, "inline", "a")["body"] == text


# url


@pytest.mark.parametrize(
    ("place", "here"),
    [
        ("https://docs.example.com/d/1?sig=abc&token=plain#h", False),
        ("https://github.com/o/r/blob/main/a.md", False),
        ("http://localhost:3000/x", True),
        ("http://127.0.0.1:8080/", True),
        ("http://[::1]/", True),
    ],
)
def test_urlは替えずに_確かめていないとして返し_この端末だけの場所にはそう添える(tmp_path: Path, place: str, here: bool) -> None:
    got = _one(tmp_path, "url", place)
    assert (got["url"], got["opened"], got.get("note")) == (place, "unconfirmed", materials.ONLY_HERE if here else None)


@pytest.mark.parametrize("place", ["file:///etc/hosts", "docs/a.md", "https://", "http://[::1"])
def test_httpとhttpsの形でないurlは誤りを返す(tmp_path: Path, place: str) -> None:
    assert _problem(tmp_path, "url", place)["rewrite"]


# 伏せるシークレット


def test_伏せるのは定義した値だけで_行と文とURLの残りは替えない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_PASSWORD", "hunter2hunter2")
    text = f"前 {TOKEN} 後\n値は hunter2hunter2 です\nhttps://me:pw@example.com/a?x=1\n始 {KEY} 終\n--token plain-value password=plain\n"
    (tmp_path / "a.md").write_text(text, encoding="utf-8")
    got = _one(tmp_path, "inline", "a.md")
    mask = "[REDACTED]"
    assert got["body"] == (
        f"前 {mask} 後\n値は {mask} です\nhttps://{mask}@example.com/a?x=1\n始 {mask} 終\n--token plain-value password=plain\n"
    )
    assert got["redacted"] is True
    assert _one(tmp_path, "url", f"https://example.com/a?t={TOKEN}&x=1")["url"] == f"https://example.com/a?t={mask}&x=1"


def test_行の範囲がシークレットの途中を指しても伏せる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_SECRET", "firsthalf\nsecondhalf")
    (tmp_path / "a.md").write_text(f"{KEY}\nfirsthalf\nsecondhalf 残り\n", encoding="utf-8")
    key, across = _check(tmp_path, "inline", "a.md:2", "a.md:5").materials
    assert "QUJDRA" not in key["body"] and across["body"] == "[REDACTED] 残り\n"


def test_誤りの文に写した場所のシークレットも伏せる(tmp_path: Path) -> None:
    got = _check(tmp_path, "url", f"ftp://example.com/{TOKEN}/a").problems[0]
    assert got["found"] == "ftp://example.com/[REDACTED]/a"
