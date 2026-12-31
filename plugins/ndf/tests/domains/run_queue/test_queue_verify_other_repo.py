"""別のリポジトリの Issue を対象にした検証リクエストの後処理（#7579）: 結果の行・条件のチェック・起票の書く先と、公開範囲で書いてよい中身。
GitHub は、Issue の本文と公開範囲を持つ偽物に、HTTP の要求の所で差し替える。"""

from __future__ import annotations

import itertools
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Optional

import httpx
import pytest
from githubkit import GitHub as Client
from ndf import contracts
from ndf.adapters import github
from ndf.core import places
from ndf.domains.ask import files, shape, store, verify
from ndf.domains.queue import acceptance_rows, verifications
from ndf.domains.queue.world import World
from ndf.domains.run.issues import GitHubIssues

OWN, OTHER = "o/r", "x/front"
CONDITION = "human: 一覧の画面が開くことを確かめる"
BODY = f"本文\n\n## 着手の条件\n\n- {CONDITION}\n"
# 中身の目印。書けない側には 1 つも出てはならない
SECRETS = (
    "題の目印",
    "対象の目印",
    "番号の目印",
    "目的の目印",
    "準備の目印",
    "手順の目印",
    "資料の目印",
    "全文の目印",
    "起きた目印",
    "環境の目印",
)
AUTHOR = {"user": {"login": "u", "id": 1}, "author_association": "MEMBER"}
PUBLIC, PRIVATE, UNREADABLE = "PUBLIC", "PRIVATE", None


class Hub:
    """2 つのリポジトリの Issue の本文と公開範囲（読めなければ None）を持つ GitHub。"""

    def __init__(self) -> None:
        self.bodies = {(OWN, 7): BODY, (OTHER, 12): BODY, (OWN, 12): "無関係な Issue"}
        self.seen: dict[str, Optional[str]] = {OWN: PUBLIC, OTHER: PUBLIC}
        self.filed: list[tuple[str, dict[str, Any]]] = []
        self.closed: list[tuple[str, int]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        sent = json.loads(request.content) if request.content else {}
        if request.url.path == "/graphql":
            return httpx.Response(200, json=self._graphql(sent["query"]))
        found = re.fullmatch(r"/repos/([^/]+/[^/]+)/issues(?:/(\d+))?", request.url.path)
        if found is None:
            return httpx.Response(404, json={"message": "x"})
        repo = found[1]
        if request.method == "POST":
            self.filed.append((repo, sent))
            return httpx.Response(201, json=self._row(repo, 900, sent["title"], sent["body"]))
        if found[2] is None:
            return httpx.Response(200, json=[self._row(r, 900, i["title"], i["body"]) for r, i in self.filed if r == repo])
        key = (repo, int(found[2]))
        self.bodies[key] = sent.get("body", self.bodies[key])
        if sent.get("state") == "closed":
            self.closed.append(key)
        return httpx.Response(200, json=self._row(*key, "題", self.bodies[key]))

    def _row(self, repo: str, number: int, title: str, body: str) -> dict[str, Any]:
        state = "closed" if (repo, number) in self.closed else "open"
        url = f"https://github.com/{repo}/issues/{number}"
        return {"number": number, "title": title, "body": body, "html_url": url, "state": state} | AUTHOR

    def _graphql(self, query: str) -> dict[str, Any]:
        if "viewer" in query:
            return {"data": {"viewer": {"login": "u", "databaseId": 1}}}
        rows = re.findall(r'(a\d+): repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ visibility \}', query)
        return {"data": {a: None if (v := self.seen[f"{o}/{n}"]) is None else {"visibility": v} for a, o, n in rows}}


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> Hub:
    found = Hub()
    api = Client("t", transport=httpx.MockTransport(found.handle), http_cache=False, auto_retry=False)
    monkeypatch.setattr(github, "client", lambda: api)
    return found


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", f"https://github.com/{OWN}.git"], cwd=repo, check=True)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    return repo


def _answered(main: Path, option: str, **changed: Any) -> dict[str, Any]:
    """別のリポジトリの Issue を対象にした検証リクエスト（残した形）と、その回答。"""
    other = {"ref": f"{OTHER}#12", "title": "対象の目印", "url": f"https://github.com/{OTHER}/issues/12"}
    material = {"kind": "inline", "place": "memo.md", "title": "資料の目印", "version": "v1", "url": None, "opened": "inline"}
    given = {
        "kind": "verification",
        "title": "題の目印",
        "target": {"ref": "#7", "title": "番号の目印", "version": "0.14.0", "other": other},
        "background": "画面の話",
        "purpose": "目的の目印",
        "why_you": "本人のログインが必要",
        "cost": "無し",
        "preparation": "準備の目印",
        "steps": [{"open": "画面", "do": "手順の目印", "expect": "開く"}],
        "rollback": "不要",
        "materials": [{**material, "body": "全文の目印\n", "redacted": False}],
        "condition": CONDITION,
        **changed,
    }
    folder = places.prepare("ndf-ask", main)
    kept = store.keep_question(folder, verify.stored(given), main, None)
    step = 1 if option == verify.DIFFERENT else None
    value = {"option": option, "note": "起きた目印", "by": "オーナー", "step": step, verify.SUBSTITUTION: "環境の目印"}
    question: dict[str, Any] = store.settle(folder, kept["id"], store.ANSWERED, value).question
    return question


def _results(body: str) -> list[str]:
    """本文の結果の章の行。"""
    return body.split(verifications.RESULTS)[1].strip().splitlines() if verifications.RESULTS in body else []


def test_期待どおりは_対象に結果の行を書き_出した側の条件にだけチェックを付けて閉じる(main: Path, hub: Hub) -> None:
    question = _answered(main, verify.AS_EXPECTED)
    got = World(1).apply_verification(str(main), question)
    assert "- 期待どおり: 題の目印（オーナー・" in hub.bodies[OTHER, 12]
    assert f"- {CONDITION}\n" in hub.bodies[OTHER, 12]  # 対象の条件の行は変わらない
    assert f"- [x] {CONDITION}" in hub.bodies[OWN, 7] and _results(hub.bodies[OWN, 7]) == []
    assert hub.bodies[OWN, 12] == "無関係な Issue"  # 対象と同じ番号の、リクエストを出した側の Issue には触らない
    assert (got["issue"], got["checked"], got["closed"], hub.closed) == (f"https://github.com/{OTHER}/issues/12", True, True, [(OWN, 7)])
    verifications.keep_result(str(main), question["id"], got)
    kept = files.question_at(places.resolve("ndf-ask", main), question["id"])
    assert contracts.schema_errors(kept, shape.SCHEMA) == []


def test_期待と違うは_リクエストを出した側に起票し_対象の結果の行からたどれ_やり直しても重ねない(main: Path, hub: Hub) -> None:
    question = _answered(main, verify.DIFFERENT)
    for _ in range(2):
        World(1).apply_verification(str(main), question)
    ((repo, bug),) = hub.filed
    assert repo == OWN and bug["title"].endswith("題の目印") and f"{OTHER}#12「対象の目印」" in bug["body"]
    assert "資料の目印" in bug["body"] and "全文の目印" not in bug["body"]  # 両方が公開でも、手元だけの資料の全文は出さない
    line = hub.bodies[OTHER, 12]
    assert line.count("- 期待と違う:") == 1 and f"不具合: https://github.com/{OWN}/issues/900" in line
    # 不具合が閉じるまで同じ確かめを出し直さないよう、条件の行のある出した側だけに、つなぐマーカーを置く
    assert [row["number"] for row in acceptance_rows.bugs_in(hub.bodies[OWN, 7])] == [900]
    assert acceptance_rows.bugs_in(line) == [] and f"- {CONDITION}\n" in hub.bodies[OWN, 7]


@pytest.mark.parametrize(("own", "other"), list(itertools.product((PUBLIC, PRIVATE, UNREADABLE), repeat=2)))
@pytest.mark.parametrize("asked", [PUBLIC, PRIVATE])
def test_中身を書くかは_反映する直前の公開範囲の表のとおり(
    main: Path, hub: Hub, monkeypatch: pytest.MonkeyPatch, own: Optional[str], other: Optional[str], asked: str
) -> None:
    """公開か読めない書き先には、もう一方が公開のときだけ中身を書く。出したときの公開範囲 `asked` では決めない。"""
    hub.seen = {OWN: asked, OTHER: asked}
    closing: list[str] = []
    monkeypatch.setattr(GitHubIssues, "close", lambda _self, _number, note: closing.append(note))
    different, expected = _answered(main, verify.DIFFERENT), _answered(main, verify.AS_EXPECTED)
    hub.seen = {OWN: own, OTHER: other}
    for question in (different, expected):
        World(1).apply_verification(str(main), question)
    ((_, bug),) = hub.filed
    written = {"target": hub.bodies[OTHER, 12], "bug": f"{bug['title']}\n{bug['body']}", "close": closing[0]}
    may_target, may_own = other == PRIVATE or own == PUBLIC, own == PRIVATE or other == PUBLIC
    for place, may in (("target", may_target), ("bug", may_own), ("close", may_own)):
        assert ("題の目印" in written[place]) == may, place
        if not may:
            assert not [word for word in SECRETS if word in written[place]], place
            assert files.short_id(different["id"]) in written[place] or files.short_id(expected["id"]) in written[place]
    if not may_target:
        lines = [f"- {q['answer']['option']}: 依頼の ID {files.short_id(q['id'])}" for q in (different, expected)]
        assert _results(written["target"]) == lines
    if not may_own:
        assert OTHER not in written["bug"] and f"ndf ask show {files.short_id(different['id'])}" in written["bug"]
        assert OTHER not in hub.bodies[OWN, 7]


def test_公開の対象に書く行では_公開でないリポジトリへの参照を伏せる(main: Path, hub: Hub) -> None:
    hub.seen["x/hidden"] = PRIVATE
    World(1).apply_verification(str(main), _answered(main, verify.AS_EXPECTED, title="x/hidden#3 の画面"))
    assert "x/hidden" not in hub.bodies[OTHER, 12] and "の画面" in hub.bodies[OTHER, 12]
