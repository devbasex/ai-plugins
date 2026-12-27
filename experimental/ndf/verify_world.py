#!/usr/bin/env python3
"""確かめの環境 `nd-factory` で、導入済みの NDF を 1 つの使い捨てのディレクトリの中だけで流す（#7402）。

本物の NDF を変えずに動かし、外側だけを偽物にする。本物の GitHub・AI・登録済みアカウント・動いている計画には触れない。

- 偽の GitHub: 手元の HTTPS のプロキシ。`api.github.com` と `api.anthropic.com` の要求に作り物の値で答え、ほかの宛先は断る。
  要求は `<ディレクトリ>/hub.log` に残る。origin への push は、同じディレクトリの bare リポジトリへ届く
- 偽の claude: 回答のスキーマを満たす最小の回答を返す。コードを書く工程の最初の 1 回だけ `--ai-seconds` の秒を掛け、その間は会話の記録を伸ばす。
  本物と同じく、記録を書けなくても動き続ける。呼ばれたアカウントと工程は `<ディレクトリ>/claude.log` に残る
- 偽の登録済みアカウント `work1`: 設定ディレクトリの `projects` は、無い場所への symlink で始まる

使い方（`<ディレクトリ>` は `mktemp -d` で作り、終わりに消す）:

    python3 verify_world.py serve <ディレクトリ> --ai-seconds 1500   # 偽の GitHub を動かし続ける（背景で打つ）
    python3 verify_world.py run <ディレクトリ> ndf run 1             # 偽の世界の中のリポジトリでコマンドを打つ
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

REPO = "ndf-verify/sandbox"
API = f"/repos/{REPO}"
WHO = {"login": "tester", "id": 1, "node_id": "U_1", "type": "User"}
STAMP = "2026-12-01T00:00:00Z"
HOSTS = ("api.github.com", "api.anthropic.com")
FOLDERS = ("home", "bin", "state", "tmp", "claude", "sandbox")
# 応答の中身を NDF が使わない一覧（空で答える）
EMPTY_LISTS = re.compile(r"/(timeline|comments|labels(/.+)?|events|sub_issues|dependencies/\w+|reviews|files|rules/branches/.+)$")
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\.\.\.|\$?\w+|[{}():,\[\]!]')
BODY = "greeting.txt に 1 行書く。\n\n## 受け入れ条件\n\n- [ ] greeting.txt がある\n"


class Hub:
    """Issue 1 件と、その PR 1 件を持つ偽の GitHub。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.pull: dict[str, Any] | None = None
        self.issue: dict[str, Any] = {
            "id": 1001, "node_id": "I_1", "number": 1, "title": "greeting.txt を足す", "body": BODY, "state": "open", "labels": [],
            "assignees": [WHO], "user": WHO, "author_association": "OWNER", "created_at": STAMP, "updated_at": STAMP, "closed_at": None,
            "comments": 0, "locked": False, "milestone": None, "html_url": f"https://github.com/{REPO}/issues/1",
            "url": f"https://api.github.com{API}/issues/1", "repository_url": f"https://api.github.com{API}",
        }  # fmt: skip

    def log(self, line: str) -> None:
        with (self.root / "hub.log").open("a", encoding="utf-8") as out:
            out.write(line + "\n")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root / "origin.git", check=True, capture_output=True, text=True).stdout.strip()

    def answer(self, method: str, url: str, body: Any) -> tuple[int, Any]:
        """要求 1 件の状態の番号と応答。知らない要求は 404 で断る（偽の世界に足りない所が hub.log に出る）。"""
        path, asked = urlsplit(url).path, parse_qs(urlsplit(url).query)
        if path == "/api/oauth/account/settings":  # 偽のアカウントの、学習に使う設定
            return 200, {"grove_enabled": False}
        if path == "/user":
            return 200, WHO
        if path == "/graphql":
            return 200, {"data": self.graphql(body["query"])}
        if path == API:
            owner = {"login": REPO.split("/")[0], "id": 2, "type": "Organization"}
            return 200, {"id": 1, "full_name": REPO, "private": True, "visibility": "private", "default_branch": "main", "owner": owner}
        if path == f"{API}/issues" and method == "GET":
            shown = self.issue["state"] == "open" and "labels" not in asked  # この Issue にラベルは無い
            return 200, [self.issue] if shown else []
        if path == f"{API}/issues/1":
            self.issue.update(body)
            return 200, self.issue
        if path == f"{API}/pulls":
            return (201, self._made_pull(body)) if method == "POST" else (200, [self.pull] if self.pull else [])
        if path in (f"{API}/pulls/2", f"{API}/issues/2", f"{API}/issues/2/assignees", f"{API}/pulls/2/merge"):
            return self._pull(method, path, body)
        if path.endswith("/check-runs"):
            return 200, {"total_count": 0, "check_runs": []}
        if path == f"{API}/actions/runs":
            return 200, {"total_count": 0, "workflow_runs": []}
        if EMPTY_LISTS.search(path):
            return 200, []
        return 404, {"message": "Not Found"}

    def _made_pull(self, body: Any) -> dict[str, Any]:
        self.pull = {
            "id": 2001, "node_id": "P_2", "number": 2, "state": "open", "merged": False, "merged_at": None, "merge_commit_sha": None,
            "draft": False, "mergeable": True, "mergeable_state": "clean", "title": body["title"], "body": body["body"], "user": WHO,
            "author_association": "OWNER", "created_at": STAMP, "closed_at": None, "html_url": f"https://github.com/{REPO}/pull/2",
            "head": {"ref": body["head"], "repo": {"full_name": REPO}}, "base": {"ref": body["base"], "repo": {"full_name": REPO}},
            "commits": 1, "labels": [], "assignees": [WHO],
        }  # fmt: skip
        return self.pull

    def _pull(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        pull = self.pull
        if pull is None:
            return 404, {"message": "Not Found"}
        if not pull["merged"]:
            pull["head"]["sha"] = self.git("rev-parse", f"refs/heads/{pull['head']['ref']}")
        if method == "PUT" and path.endswith("/merge"):
            base, head = pull["base"]["ref"], pull["head"]["sha"]
            who = ("-c", "user.name=tester", "-c", "user.email=tester@example.com")
            tree = self.git("merge-tree", "--write-tree", base, head)
            sha = self.git(*who, "commit-tree", tree, "-p", base, "-p", head, "-m", f"{pull['title']} (#2)")
            self.git("update-ref", f"refs/heads/{base}", sha)
            pull.update(merged=True, state="closed", merged_at=STAMP, closed_at=STAMP, merge_commit_sha=sha)
            self.issue.update(state="closed", closed_at=STAMP)  # PR の本文の `Closes #1`
            return 200, {"merged": True, "sha": sha, "message": "merged"}
        if method == "PATCH":
            pull.update(body)
        return 200, pull

    def graphql(self, query: str) -> dict[str, Any]:
        """問い合わせの選択の形のままの応答。PR の一覧はこの世界の PR、ほかの一覧は空、値は `_leaf` で埋める。"""
        tokens = TOKEN.findall(query)
        return self._select(tokens, tokens.index("{") + 1, "")[0]

    def _select(self, tokens: list[str], i: int, owner: str) -> tuple[dict[str, Any], int]:
        """`i` から閉じ括弧までの選択の応答と、その次の位置。`owner` は選択を持つ項目の名前。"""
        out: dict[str, Any] = {}
        while tokens[i] != "}":
            if tokens[i] == "...":
                i += 3 if tokens[i + 1] == "on" else 1
                more, i = self._select(tokens, i + 1, owner)
                out.update(more)
                continue
            key = name = tokens[i]
            i += 1
            if tokens[i] == ":":
                name, i = tokens[i + 1], i + 2
            if tokens[i] == "(":
                i = tokens.index(")", i) + 1
            if tokens[i] != "{":
                out[key] = self._leaf(name, owner)
                continue
            inner, i = self._select(tokens, i + 1, "pullRequest" if name == "nodes" and owner == "pullRequests" else name)
            out[key] = ([inner] if owner == "pullRequests" and self.pull else []) if name == "nodes" else inner
            if name in ("mergeQueue", "mergeQueueEntry", "branchProtectionRule", "object"):
                out[key] = None
        return out, i + 1

    def _leaf(self, name: str, owner: str) -> Any:
        fixed = {"login": "tester", "databaseId": 1, "visibility": "PRIVATE", "totalCount": 0, "hasNextPage": False}
        pull = self.pull
        if pull is None or owner not in ("pullRequest", "mergeCommit"):
            return fixed.get(name)
        if "sha" not in pull["head"]:
            self._pull("GET", "", {})
        return {
            "id": pull["node_id"], "number": 2, "title": pull["title"], "body": pull["body"], "merged": pull["merged"], "mergedAt": pull["merged_at"],
            "state": "MERGED" if pull["merged"] else pull["state"].upper(), "oid": pull["merge_commit_sha"], "createdAt": STAMP,
            "headRefName": pull["head"]["ref"], "headRefOid": pull["head"]["sha"], "baseRefName": pull["base"]["ref"], "closedAt": pull["closed_at"],
            "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "authorAssociation": "OWNER", "isInMergeQueue": False,
            "isMergeQueueEnabled": False, "isCrossRepository": False, "isDraft": False,
        }.get(name, fixed.get(name))  # fmt: skip


def handler(hub: Hub, tls: ssl.SSLContext) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: object) -> None:
            pass

        def do_CONNECT(self) -> None:
            if self.path.rsplit(":", 1)[0] not in HOSTS:
                hub.log(f"refused {self.path}")
                self.send_error(403)
                return
            self.send_response(200)
            self.end_headers()
            self.connection = tls.wrap_socket(self.connection, server_side=True)
            self.rfile, self.wfile = self.connection.makefile("rb"), self.connection.makefile("wb", buffering=0)

        def _reply(self) -> None:
            raw = self.rfile.read(int(self.headers.get("content-length") or 0))
            status, found = hub.answer(self.command, self.path, json.loads(raw) if raw else {})
            hub.log(f"{status} {self.command} {self.path} {raw.decode('utf-8', 'replace')}")
            data = json.dumps(found).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json; charset=utf-8")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _reply

    return Handler


def _script(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)


def installed_ndf() -> Path:
    """この会話が使う、導入済みの `ndf`。"""
    book = json.loads((Path.home() / ".claude/plugins/installed_plugins.json").read_text(encoding="utf-8"))
    return Path(next(r["installPath"] for r in book["plugins"]["ndf@ai-plugins"] if r["scope"] == "user")) / "bin"


def build_env(root: Path, port: int) -> dict[str, str]:
    """偽の世界の環境変数。今の環境から引き継ぐのは PATH・言語・端末の種類と、NDF の仮想環境のキャッシュの場所だけ。"""
    kept = {k: os.environ[k] for k in ("LANG", "TERM") if k in os.environ}
    made = {
        "HOME": root / "home",
        "XDG_CACHE_HOME": os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache",
        "XDG_STATE_HOME": root / "state",
        "TMPDIR": root / "tmp",
        "TMUX_TMPDIR": root / "tmp",
        "CLAUDE_CONFIG_DIR": root / "claude",
        "PATH": f"{root / 'bin'}:{installed_ndf()}:{os.environ['PATH']}",
        "GH_TOKEN": "dummy",
        "HTTPS_PROXY": f"http://127.0.0.1:{port}",
        "SSL_CERT_FILE": root / "cert.pem",
    }
    return {**kept, **{k: str(v) for k, v in made.items()}}


def build_world(root: Path, env: dict[str, str], seconds: float) -> None:
    """偽の claude・ssh・リポジトリ・登録済みアカウントを `root` の中に作る。"""
    me = f"exec {sys.executable} {Path(__file__).resolve()}"
    _script(root / "bin/claude", f'#!/bin/sh\n{me} claude --ai-seconds {seconds} {root} "$@"\n')
    # git の push・fetch を、手元の bare リポジトリへ向ける（最後の引数は `git-receive-pack '<パス>'` の形）
    _script(root / "bin/ssh", f"#!/bin/sh\nfor last; do :; done\nexec ${{last%% *}} {root}/origin.git\n")
    (root / "home/.gitconfig").write_text(
        f"[user]\n\tname = tester\n\temail = tester@example.com\n[init]\n\tdefaultBranch = main\n[core]\n\tsshCommand = {root}/bin/ssh\n"
    )
    repo = root / "sandbox"
    _json(repo / ".ndf/project.json", {"version": 1, "phase": "initial"})
    for args in (
        ("init", "--bare", str(root / "origin.git")),
        ("init",),
        ("add", "."),
        ("commit", "-m", "init"),
        ("remote", "add", "origin", f"git@github.com:{REPO}.git"),
        ("push", "-u", "origin", "main"),
        ("remote", "set-head", "origin", "main"),
    ):
        subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)
    account = root / "claude/ndf/accounts/work1"
    _json(root / "claude/.claude.json", {"projects": {}, "mcpServers": {}})
    _json(account / "account.json", {"name": "work1", "email": "work1@example.com", "needs_relogin": False, "generation": "g1"})
    _json(account / ".credentials.json", {"claudeAiOauth": {"accessToken": "fake", "refreshToken": "fake"}})
    _json(account / ".claude.json", {"oauthAccount": {"emailAddress": "work1@example.com"}})
    (account / "projects").symlink_to(root / "gone/projects")


def serve(root: Path, seconds: float) -> None:
    for name in FOLDERS:
        (root / name).mkdir()
    cert, key = root / "cert.pem", root / "key.pem"
    names = ",".join(f"DNS:{h}" for h in HOSTS)
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=ndf-verify"]
        + ["-addext", f"subjectAltName={names}", "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True,
    )  # fmt: skip
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler(Hub(root), tls)) as server:
        env = build_env(root, server.server_address[1])
        build_world(root, env, seconds)
        (root / "serve.pid").write_text(str(os.getpid()), encoding="utf-8")  # 片付けで止める
        _json(root / "env.json", env)  # これができたら `run` を打てる
        server.serve_forever()


def run(root: Path, command: list[str]) -> int:
    ready, end = root / "env.json", time.monotonic() + 30
    while not ready.exists():
        if time.monotonic() > end:
            sys.exit("偽の GitHub が動いていない。先に serve を背景で打つ")
        time.sleep(0.2)
    env = json.loads(ready.read_text(encoding="utf-8"))
    return subprocess.run(
        [shutil.which(command[0], path=env["PATH"]) or command[0], *command[1:]], cwd=root / "sandbox", env=env
    ).returncode


def least(schema: dict[str, Any]) -> Any:
    """スキーマを満たす最小の値（null を取れる項目は null、真偽は偽、一覧は最小の件数）。"""
    kinds = schema.get("type", [])
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if "null" in kinds:
        return None
    if "enum" in schema:
        return schema["enum"][0]
    if "object" in kinds:
        return {k: least(schema["properties"][k]) for k in schema.get("required", [])}
    if "array" in kinds:
        return [least(schema["items"]) for _ in range(schema.get("minItems", 0))]
    return {"string": "確かめ", "boolean": False}.get(kinds[0], schema.get("minimum", 0))


def _keep_working(talk: Path, seconds: float) -> None:
    """`seconds` の秒、会話の記録を伸ばし続ける。本物の claude と同じく、書けなくても止まらない。"""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            talk.parent.mkdir(parents=True, exist_ok=True)
            with talk.open("a", encoding="utf-8") as out:
                out.write('{"type": "assistant"}\n')
        except OSError as exc:
            print(f"会話の記録を書けない: {exc}", file=sys.stderr)
        time.sleep(min(10.0, seconds))


def fake_claude(root: Path, seconds: float, args: list[str]) -> int:
    if args == ["--version"]:
        print("2.1.400 (Claude Code)")
        return 0
    if args[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "configDirectory": os.environ.get("CLAUDE_CONFIG_DIR")}))
        return 0
    given = dict(zip(args, args[1:]))
    sys.stdin.read()
    schema = json.loads(given["--json-schema"])
    config = Path(os.environ["CLAUDE_CONFIG_DIR"])
    call = {
        "at": time.strftime("%H:%M:%S"),
        "schema": schema["$id"],
        "account": os.environ.get("NDF_CLAUDE_ACCOUNT"),
        "tools": given.get("--tools"),
    }
    with (root / "claude.log").open("a", encoding="utf-8") as out:
        out.write(json.dumps(call, ensure_ascii=False) + "\n")
    if "Write" in given.get("--tools", ""):
        session = given.get("--session-id") or given["--resume"]
        if not (root / "worked").exists():  # 長く掛けるのは、最初のコードを書く工程だけ
            (root / "worked").touch()
            _keep_working(config / "projects" / re.sub("[^A-Za-z0-9]", "-", os.getcwd()) / f"{session}.jsonl", seconds)
        Path("greeting.txt").write_text("hello\n", encoding="utf-8")
    reply = least(schema)
    if "design_docs" in schema["properties"]:  # 文書の工程が、整える設計書の章は無いと読む回答
        reply["design_docs"] = {"chapters": [], "no_chapters": "確かめ", "screen_changed": False, "mocks": []}
    print(json.dumps({"result": json.dumps(reply, ensure_ascii=False), "structured_output": reply, "total_cost_usd": 0}))
    return 0


def main() -> int:
    top = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = top.add_subparsers(dest="action", required=True)
    for name, about in (
        ("serve", "偽の世界を作り、偽の GitHub を動かし続ける"),
        ("run", "偽の世界の中で打つ"),
        ("claude", "偽の claude（NDF が呼ぶ）"),
    ):
        action = actions.add_parser(name, help=about)
        action.add_argument("root", type=lambda given: Path(given).resolve(), metavar="ディレクトリ")
        if name != "run":
            action.add_argument("--ai-seconds", type=float, default=5.0, metavar="秒", help="コードを書く工程の AI の呼び出し 1 回の秒")
        if name != "serve":
            action.add_argument("command", nargs=argparse.REMAINDER, metavar="コマンド")
    args = top.parse_args()
    if args.action == "serve":
        serve(args.root, args.ai_seconds)
        return 0
    return run(args.root, args.command) if args.action == "run" else fake_claude(args.root, args.ai_seconds, args.command)


if __name__ == "__main__":
    sys.exit(main())
