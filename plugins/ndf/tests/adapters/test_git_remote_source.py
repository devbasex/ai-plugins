"""取得元の形・通信の確かめ・確かめのための取得・1 ファイルの本文をそろえる取得（#5233 の受け入れ条件 9）。

どれも git と ssh の起動を差し替え、渡した引数と回数で確かめる（子のプロセスを起動しない）。
"""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from ndf.adapters import git, git_remote

C = "c" * 40
BLOB = "b" * 40
SHA = "a" * 40
PROBE_ARGS = (
    "--no-write-fetch-head",
    "--no-auto-maintenance",
    "--no-write-commit-graph",
    "--recurse-submodules=no",
    "--refmap=",
)


# ---- source_of_url


@pytest.mark.parametrize(
    ("url", "kind", "host", "port"),
    [
        ("https://github.com/o/r.git", "https", None, None),
        ("https://x-access-token:tok@github.com/o/r", "https", None, None),
        ("ssh://git@github.com/o/r", "ssh", "github.com", None),
        ("git@github.com:o/r.git", "ssh", "github.com", None),
        ("ssh://git@ssh.github.com:443/o/r.git", "ssh", "ssh.github.com", 443),
    ],
)
def test_source_of_url_accepts_github_https_and_ssh(url: str, kind: str, host: Any, port: Any) -> None:
    got = git.source_of_url(url)
    assert (got.repo, got.secure, got.kind, got.host, got.port) == ("o/r", True, kind, host, port)


def test_source_of_url_keeps_no_user_info() -> None:
    got = git.source_of_url("https://x-access-token:tok@github.com/o/r")
    assert got.match_url == "https://github.com/o/r"
    assert "tok" not in repr(got) and "x-access-token" not in repr(got)


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/o/r",
        "git://github.com/o/r",
        "https://github.com.example.com/o/r",
        "https://example.com@github.com.evil/o/r",
        "https://github.com:8443/o/r",
        "https://github.com/o/r?x=1",
        "ssh://me@github.com/o/r",
        "me@github.com:o/r",
        "ssh://git@github.com:443/o/r",
        "ssh://git@ssh.github.com:22/o/r",
        "HTTPS://github.com/o/r",
    ],
)
def test_source_of_url_refuses_other_shapes(url: str) -> None:
    assert git.source_of_url(url).secure is False


# ---- fetch_ref の probe


def _runner(results: dict[str, git.Completed]):
    calls: list[list[str]] = []

    def runner(args: list[str], cwd: Any) -> git.Completed:
        calls.append(args)
        verb = next(a for a in args if a in ("ls-remote", "fetch", "config"))
        return results[verb]

    runner.calls = calls  # type: ignore[attr-defined]
    return runner


def test_fetch_ref_probe_reads_ls_remote_and_fetches_the_sha_without_porcelain() -> None:
    runner = _runner({"ls-remote": git.Completed(0, f"{SHA}\trefs/heads/main\n", ""), "fetch": git.Completed(0, "", "")})
    assert git_remote.fetch_ref(git.Git(runner=runner), "origin", "refs/heads/main", probe=True) == SHA
    listing, fetching = runner.calls
    assert listing[:2] == ["-c", "http.followRedirects=false"] and "ls-remote" in listing
    assert "--porcelain" not in fetching
    for arg in (*PROBE_ARGS, "http.followRedirects=false", "fetch.bundleURI="):
        assert arg in fetching
    assert fetching[-2:] == ["origin", SHA]


@pytest.mark.parametrize("missing", [frozenset(), frozenset({SHA})], ids=["held", "absent"])
def test_fetch_ref_with_reuse_fetches_only_an_absent_commit(monkeypatch: pytest.MonkeyPatch, missing: frozenset[str]) -> None:
    calls: list[list[str]] = []

    def runner(args: list[str], cwd: Any) -> git.Completed:
        calls.append(args)
        return git.Completed(0, f"{SHA}\trefs/heads/main\n" if "ls-remote" in args else "", "")

    monkeypatch.setattr(git.Git, "missing_objects", lambda self, specs: missing)
    assert git_remote.fetch_ref(git.Git(runner=runner), "origin", "refs/heads/main", probe=True, reuse=True) == SHA
    assert calls[0][:3] == ["-c", "http.followRedirects=false", "ls-remote"]
    assert ["fetch" in c for c in calls] == ([False, True] if missing else [False])


def test_fetch_ref_without_probe_keeps_the_porcelain_fetch() -> None:
    runner = _runner({"fetch": git.Completed(0, f"* {'0' * 40} {SHA} FETCH_HEAD\n", "")})
    assert git_remote.fetch_ref(git.Git(runner=runner), "origin", "refs/heads/main") == SHA
    [fetching] = runner.calls
    assert "--porcelain" in fetching and "--no-write-fetch-head" not in fetching and "fetch.bundleURI=" not in fetching


@pytest.mark.parametrize(
    "results",
    [
        {"ls-remote": git.Completed(128, "", "fatal")},
        {"ls-remote": git.Completed(0, f"{SHA}\trefs/heads/other\n", "")},
        {"ls-remote": git.Completed(0, f"{SHA}\trefs/heads/main\n", ""), "fetch": git.Completed(128, "", "denied")},
    ],
)
def test_fetch_ref_probe_raises_git_error_not_fetch_unsupported(results: dict[str, git.Completed]) -> None:
    with pytest.raises(git.GitError) as err:
        git_remote.fetch_ref(git.Git(runner=_runner(results)), "origin", "refs/heads/main", probe=True)
    assert not isinstance(err.value, git_remote.FetchUnsupported)


# ---- transport_verified


def _config(answers: dict[str, git.Completed]):
    """`git config` の照会ごとの回答（引数の中のキーになる語で選ぶ）。"""
    calls: list[list[str]] = []

    def runner(args: list[str], cwd: Any) -> git.Completed:
        calls.append(args)
        key = next(k for k in answers if k in args)
        return answers[key]

    runner.calls = calls  # type: ignore[attr-defined]
    return runner


UNSET = git.Completed(1, "", "")
HTTPS = git.source_of_url("https://github.com/o/r.git")
SSH = git.source_of_url("git@github.com:o/r.git")


def _https_answers(**over: git.Completed) -> dict[str, git.Completed]:
    base = {
        "remote.origin.vcs": UNSET,
        "http.sslVerify": UNSET,
        "http.followRedirects": git.Completed(0, "false\n", ""),
        git_remote._USER_URL_KEYS: UNSET,
    }
    return {**base, **over}


def test_https_with_default_settings_is_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GIT_SSL_NO_VERIFY", raising=False)
    runner = _config(_https_answers())
    assert git_remote.transport_verified(git.Git(runner=runner), "origin", HTTPS) == (True, "")
    assert len(runner.calls) == 4
    follow = next(c for c in runner.calls if "http.followRedirects" in c)
    assert follow[:2] == ["-c", "http.followRedirects=false"] and follow[-1] == "https://github.com/o/r.git"


@pytest.mark.parametrize(
    "over",
    [
        {"remote.origin.vcs": git.Completed(0, "custom\n", "")},
        {"remote.origin.vcs": git.Completed(2, "", "")},
        {"http.sslVerify": git.Completed(0, "false\n", "")},
        {"http.sslVerify": git.Completed(128, "", "bad")},
        {"http.followRedirects": git.Completed(0, "true\n", "")},
        {git_remote._USER_URL_KEYS: git.Completed(0, "http.https://me@github.com/.sslverify\n", "")},
    ],
)
def test_https_with_an_unverifiable_setting_is_not_verified(monkeypatch: pytest.MonkeyPatch, over: dict[str, git.Completed]) -> None:
    monkeypatch.delenv("GIT_SSL_NO_VERIFY", raising=False)
    ok, reason = git_remote.transport_verified(git.Git(runner=_config(_https_answers(**over))), "origin", HTTPS)
    assert ok is False and "github.com" not in reason and "me@" not in reason


def test_a_helper_setting_stops_before_other_queries() -> None:
    runner = _config(_https_answers(**{"remote.origin.vcs": git.Completed(0, "x\n", "")}))
    assert git_remote.transport_verified(git.Git(runner=runner), "origin", HTTPS)[0] is False
    assert len(runner.calls) == 1


def test_ssl_no_verify_env_is_not_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_SSL_NO_VERIFY", "1")
    assert git_remote.transport_verified(git.Git(runner=_config(_https_answers())), "origin", HTTPS)[0] is False


def test_an_insecure_source_runs_no_git() -> None:
    def runner(args: list[str], cwd: Any) -> git.Completed:
        raise AssertionError(args)

    assert git_remote.transport_verified(git.Git(runner=runner), "origin", git.source_of_url("http://github.com/o/r"))[0] is False


SSH_OUT = "hostname github.com\nport 22\nstricthostkeychecking true\nuserknownhostsfile ~/.ssh/known_hosts\n"


def _ssh(monkeypatch: pytest.MonkeyPatch, out: Any) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake(args: list[str]) -> Any:
        calls.append(args)
        return out

    monkeypatch.setattr(git_remote, "_ssh_settings", fake)
    for name in git_remote._SSH_OVERRIDES:
        monkeypatch.delenv(name, raising=False)
    return calls


def _ssh_git() -> git.Git:
    return git.Git(runner=_config({"remote.origin.vcs": UNSET, git_remote._SSH_KEYS: UNSET}))


def test_ssh_with_strict_host_key_checking_is_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _ssh(monkeypatch, SSH_OUT + "hostkeyalias github.com\n")
    assert git_remote.transport_verified(_ssh_git(), "origin", SSH) == (True, "")
    assert calls == [["-o", "SendEnv=GIT_PROTOCOL", "-l", "git", "github.com"]]


def test_ssh_passes_the_port_only_when_the_url_has_it(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _ssh(monkeypatch, "hostname ssh.github.com\nport 443\nstricthostkeychecking true\nuserknownhostsfile a\n")
    source = git.source_of_url("ssh://git@ssh.github.com:443/o/r.git")
    assert git_remote.transport_verified(_ssh_git(), "origin", source) == (True, "")
    assert calls == [["-o", "SendEnv=GIT_PROTOCOL", "-l", "git", "-p", "443", "ssh.github.com"]]


@pytest.mark.parametrize(
    "out",
    [
        None,
        SSH_OUT.replace("true", "ask"),
        SSH_OUT.replace("true", "accept-new"),
        SSH_OUT.replace("true", "false"),
        SSH_OUT.replace("~/.ssh/known_hosts", "/dev/null"),
        SSH_OUT.replace("hostname github.com", "hostname evil.example.com"),
        SSH_OUT.replace("port 22", "port 443"),
        SSH_OUT.replace("hostname github.com\n", ""),
        SSH_OUT + "hostkeyalias foo\n",
        # 既存の接続を使い回す設定は、ホストキーを検証した証拠にならない（PR 5622 の r1-3）
        SSH_OUT + "controlpath ~/.ssh/cm-%r@%h:%p\n",
    ],
)
def test_ssh_without_a_checked_github_endpoint_is_not_verified(monkeypatch: pytest.MonkeyPatch, out: Any) -> None:
    _ssh(monkeypatch, out)
    assert git_remote.transport_verified(_ssh_git(), "origin", SSH)[0] is False


def test_ssh_command_overrides_are_not_verified(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _ssh(monkeypatch, SSH_OUT)
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -o StrictHostKeyChecking=no")
    assert git_remote.transport_verified(_ssh_git(), "origin", SSH)[0] is False
    monkeypatch.delenv("GIT_SSH_COMMAND")
    configured = git.Git(runner=_config({"remote.origin.vcs": UNSET, git_remote._SSH_KEYS: git.Completed(0, "core.sshcommand x\n", "")}))
    assert git_remote.transport_verified(configured, "origin", SSH)[0] is False
    assert calls == []


# ---- ensure_blob


class _Git:
    """`run_bytes`（`rev-list`・`ls-tree`）と `attempt`（取得）の起動を差し替える。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, lists: list[Any], tree: bytes = b"", fetch_rc: int = 0) -> None:
        self.started: list[tuple[list[str], Any]] = []
        self.fetched: list[list[str]] = []
        lists = list(lists)

        def start(args: list[str], cwd: Any, text: bool, stdin: Any = None, env: Any = None, deadline: Any = None) -> Any:
            self.started.append((args, env))
            if args[0] == "rev-list":
                got = lists.pop(0)
                return subprocess.CompletedProcess(args, 128 if got is None else 0, got or b"", b"bad revision")
            return subprocess.CompletedProcess(args, 0, tree, b"")

        def runner(args: list[str], cwd: Any) -> git.Completed:
            self.fetched.append(args)
            return git.Completed(fetch_rc, "", "")

        monkeypatch.setattr(git, "_start", start)
        self.g = git.Git(runner=runner)

    def verbs(self) -> list[str]:
        return [args[0] for args, _ in self.started] + ["fetch"] * len(self.fetched)


ROOT, DIR = "1" * 40, "2" * 40


def _tree(mode: str = "100644", kind: str = "blob", object_id: str = BLOB, path: str = "d/README.md") -> bytes:
    return f"{mode} {kind} {object_id}\t{path}\0".encode()


def test_a_present_blob_needs_two_pinned_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Git(monkeypatch, [f"{ROOT} \n{DIR} d\n{BLOB} d/README.md\n".encode()], _tree())
    assert git_remote.ensure_blob_id(fake.g, "origin", C, "d/README.md") == ("present", BLOB)
    assert fake.verbs() == ["rev-list", "ls-tree"]
    rev_list, env = fake.started[0]
    assert rev_list[-3:] == [f"{C}^{{tree}}", "--", ":(top,literal)d/README.md"]
    assert {"--objects", "--missing=print", "--filter=tree:2"} <= set(rev_list) and BLOB not in rev_list
    assert all(e["GIT_NO_LAZY_FETCH"] == "1" and e["GIT_NO_REPLACE_OBJECTS"] == "1" for _, e in fake.started)


def test_a_missing_body_is_fetched_by_its_id_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    lists = [f"{ROOT} \n{DIR} d\n?{BLOB}\n".encode(), f"{ROOT} \n{DIR} d\n{BLOB} d/README.md\n".encode()]
    fake = _Git(monkeypatch, lists, _tree())
    assert git_remote.ensure_blob_id(fake.g, "upstream", C, "d/README.md") == ("present", BLOB)
    [fetching] = fake.fetched
    assert fetching[-2:] == ["upstream", BLOB]
    for arg in (*PROBE_ARGS, "--no-tags", "http.followRedirects=false", "fetch.bundleURI="):
        assert arg in fetching
    assert not any(a.startswith("--filter") or a.startswith("refs/") for a in fetching)
    assert fake.verbs() == ["rev-list", "ls-tree", "rev-list", "fetch"]


def test_a_failed_fetch_is_unfetched_and_a_fetched_but_absent_body_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    first = f"{ROOT} \n{DIR} d\n?{BLOB}\n".encode()
    failed = _Git(monkeypatch, [first], _tree(), fetch_rc=1)
    assert git_remote.ensure_blob(failed.g, "origin", C, "d/README.md") == "unfetched"
    assert failed.verbs() == ["rev-list", "ls-tree", "fetch"]
    empty = _Git(monkeypatch, [first, first], _tree())
    assert git_remote.ensure_blob_id(empty.g, "origin", C, "d/README.md") == ("missing", None)


def test_a_fetch_is_not_started_for_an_unchecked_source_or_a_git_that_cannot_start(monkeypatch: pytest.MonkeyPatch) -> None:
    first = f"{ROOT} \n{DIR} d\n?{BLOB}\n".encode()
    unchecked = _Git(monkeypatch, [first], _tree())
    assert git_remote.ensure_blob(unchecked.g, "origin", C, "d/README.md", may_fetch=lambda: False) == git_remote.UNVERIFIED
    assert unchecked.verbs() == ["rev-list", "ls-tree"]
    present = _Git(monkeypatch, [f"{ROOT} \n{DIR} d\n{BLOB} d/README.md\n".encode()], _tree())
    asked: list[bool] = []
    assert git_remote.ensure_blob(present.g, "origin", C, "d/README.md", may_fetch=lambda: asked.append(True) or False) == "present"
    assert asked == []
    broken = _Git(monkeypatch, [first], _tree())

    def cannot_start(*args: Any, **kwargs: Any) -> Any:
        raise git.GitError("git を起動できない")

    monkeypatch.setattr(git.Git, "fetch_commits", cannot_start)
    assert git_remote.ensure_blob(broken.g, "origin", C, "d/README.md") == "unfetched"


@pytest.mark.parametrize(
    ("listed", "expected"),
    [
        (None, "treeless"),
        (f"{ROOT} \n?{DIR}\n".encode(), "treeless"),
        (f"{ROOT} \n".encode(), "absent"),
    ],
)
def test_a_missing_tree_or_path_reads_nothing_more(monkeypatch: pytest.MonkeyPatch, listed: Any, expected: str) -> None:
    fake = _Git(monkeypatch, [listed])
    assert git_remote.ensure_blob(fake.g, "origin", C, "d/README.md") == expected
    assert fake.verbs() == ["rev-list"]


@pytest.mark.parametrize(("tree", "expected"), [(_tree("120000"), "irregular"), (_tree("040000", "tree"), "irregular"), (b"", "absent")])
def test_links_directories_and_absent_entries_are_not_fetched(monkeypatch: pytest.MonkeyPatch, tree: bytes, expected: str) -> None:
    fake = _Git(monkeypatch, [f"{ROOT} \n{DIR} d\n?{BLOB}\n".encode()], tree)
    assert git_remote.ensure_blob(fake.g, "origin", C, "d/README.md") == expected
    assert fake.verbs() == ["rev-list", "ls-tree"]
