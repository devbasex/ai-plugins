"""新しい識別子の検査（`identifiers.new_identifiers`。#5392 の決定 1 の手順 2）が、本文から取り出す値と既知の値の比べ方。"""

from __future__ import annotations

import pytest

from ndf.domains.docrebuild import held_fix


@pytest.mark.parametrize(
    "identifier",
    [
        "https://wiki.example.org/a?b=1",
        "db.internal.example.net",
        "10.1.2.3",
        "fd00::1:2",
        "::1234",
        "someone@corp.example.jp",
        "/srv/app/config",
        "C:\\Users\\someone",
        "/社内/設定",
        "acme/secret-repo",
        "acme/next.js",
        "abcdefgh.onion",
        "db.corp.network",
        "DB.INTERNAL.EXAMPLE.NET",
        "db-1.prod",
        "db.prod",
        "::ffff:192.0.2.1",
        "https://docs.example.com/guide/社内?q=設定",
        "shop.example.co.in",
    ],
)
def test_new_identifiers_returns_only_what_is_not_known(identifier: str) -> None:
    line = f"参照先は {identifier}#1 と `{identifier}` 。"
    assert identifier in held_fix.new_identifiers([line], ["無関係の本文"])
    assert identifier not in held_fix.new_identifiers([line], [f"既知: {identifier} を使う。"])


@pytest.mark.parametrize(
    ("identifier", "known"),
    [
        ("10.1.2.3", "10.1.2.34"),
        ("https://docs.example.com/guide", "https://docs.example.com/guide/public"),
        ("https://docs.example.com/guide", "https://docs.example.com/guide?a=1"),
        ("https://docs.example.com/guide/社内", "https://docs.example.com/guide/ と https://docs.example.com/guide/公開"),
        ("https://docs.example.com/a・社内", "https://docs.example.com/a"),
        ("https://docs.example.com/a！社内", "https://docs.example.com/a！"),
        ("https://docs.example.com/guideの管理画面", "https://docs.example.com/guide"),
        ("https://docs.example.com/guide（管理画面）", "https://docs.example.com/guide"),
        ("https://docs.example.com/guide", "https://docs.example.com/guide管理画面"),
        ("/srv/app", "/srv/app/config"),
        ("::ffff:192.0.2.2", "::ffff:192.0.2.1 と 192.0.2.2"),
        ("acme/secret", "acme/secret-repo"),
    ],
)
def test_new_identifiers_does_not_take_a_prefix_of_a_known_value_as_known(identifier: str, known: str) -> None:
    assert held_fix.new_identifiers([identifier], [known]) == [identifier]


@pytest.mark.parametrize(
    ("line", "identifier"),
    [
        ("接続先は [fd00::1234]:443 である。", "fd00::1234"),
        ("接続先はfd00::1234を使う。", "fd00::1234"),
        ("fd00::1: 社内の接続先", "fd00::1"),
        ("gateway.info:8443 へつなぐ。", "gateway.info"),
        ("logger.info:8443 へつなぐ。", "logger.info"),
        ("logger.info:8 へつなぐ。", "logger.info"),
        ("`os.prod` へつなぐ。", "os.prod"),
        ("os.build-cache.prod へつなぐ。", "os.build-cache.prod"),
        ("Db01.test へつなぐ。", "Db01.test"),
        ("db.example.Net へつなぐ。", "db.example.Net"),
        ("https://docs.example.com/guideの管理画面を読む。", "https://docs.example.com/guideの管理画面を読む"),
        ("`https://docs.example.com/guide！` を読む。", "https://docs.example.com/guide！"),
        ("`/srv/app/config！` に置く。", "/srv/app/config！"),
        ("pathlib.Build.zone へつなぐ。", "pathlib.Build.zone"),
        ("接続先は *.corp.example.net である。", "corp.example.net"),
        ("[手順](https://docs.example.com/guide/a_(社内（案）))を読む。", "https://docs.example.com/guide/a_(社内（案）)"),
        ("（https://docs.example.com/guide/社内）を読む。", "https://docs.example.com/guide/社内"),
        ("[https://docs.example.com/guide](https://docs.example.com/guide) を読む。", "https://docs.example.com/guide"),
        ("一覧は **https://docs.example.com/guide** にある。", "https://docs.example.com/guide"),
    ],
)
def test_new_identifiers_separates_a_value_from_the_text_around_it(line: str, identifier: str) -> None:
    assert identifier in held_fix.new_identifiers([line], [])


@pytest.mark.parametrize(
    ("line", "known"),
    [
        ("https://docs.example.com/guide を読む。", "https://docs.example.com/guideにある。"),
        ("https://docs.example.com/guide！", "https://docs.example.com/guide にある。"),
        ("`/Program Files/社内設定` に置く。", "`/Program Files/社内設定` にある。"),
        ("`/ndf:pr /srv/internal/config --draft` を打つ。", "`/srv/internal/config` にある。"),
        ("`/ndf:cross-review --pr 123 --state-dir /srv/app/config` を実行する。", "`/srv/app/config` にある。"),
        ("`/ndf:pr /Program Files/社内設定 /srv/internal/config` を打つ。", "`/Program Files/社内設定` と `/srv/internal/config` にある。"),
        ("`https://docs.example.com/guide`を読む。", "https://docs.example.com/guide にある。"),
        ("https://docs.example.com/guide を読む。", "https://docs.example.com/guide（手順）にある。"),
        ("/srv/app/config！", "`/srv/app/config` にある。"),
        ("https://docs.example.com/guide/社内 を読む。", "<https://docs.example.com/guide/社内>"),
        ("https://docs.example.com/guideで手順を確認する。", "https://docs.example.com/guideで手順を確認する。"),
        ("https://docs.example.com/取り扱い を読む。", "https://docs.example.com/取り扱いで手順を確認する。"),
    ],
)
def test_new_identifiers_takes_a_known_value_followed_by_prose_as_known(line: str, known: str) -> None:
    assert held_fix.new_identifiers([line], [known]) == []


@pytest.mark.parametrize(
    ("line", "known"),
    [
        ("https://docs.example.com/guideを読む。", "https://docs.example.com/guide"),
        ("https://docs.example.com/guideで手順を確認する。", "https://docs.example.com/guide"),
        ("/srv/app/configに置く。", "/srv/app/config"),
        ("`/Program Files/社内設定` に置く。", "/Program Files"),
        ("`/app:prod data/config` に置く。", "data/config"),
        ("`/ndf:unknown-skill data/config` を打つ。", "data/config"),
        ("`/ndf:pr archive/internal/config` に置く。", "/srv/internal/config"),
        ("`/ndf:pr internal/infra/config` を打ち合わせ資料に記載する。", "/srv/internal/config"),
        ("`/ndf:pr internal/infra/config` を実行環境に置く。", "/srv/internal/config"),
        ("`/ndf:pr internal/infra/config` と呼ぶ。", "/srv/internal/config"),
        ("`/ndf:pr /srv/internal/config` を打つ。", "/srv/internal/public"),
        ("`/ndf:pr data/config /Program Files/社内設定` を打つ。", "data/config"),
        ('[手順](https://docs.example.com/guide! "手順") を読む。', "https://docs.example.com/guide"),
        ("`/srv/app/config（社内）！` に置く。", "/srv/app/config"),
        ("[設定](/srv/app/config（社内）) を読む。", "/srv/app/config"),
        ("`/srv/app/config` に置く。", "`/srv/app/config（社内）`"),
    ],
)
def test_new_identifiers_keeps_a_value_whose_end_is_ambiguous_or_enclosed(line: str, known: str) -> None:
    assert held_fix.new_identifiers([line], [known]) != []


def test_new_identifiers_compares_hosts_and_repositories_without_case() -> None:
    known = ["https://github.com/Acme/Widgets/issues/3 と db.example.net"]
    assert held_fix.new_identifiers(["acme/widgets#5 と DB.Example.Net"], known) == []


@pytest.mark.parametrize(
    "line",
    [
        "`plugins/ndf/src/gate.py:356` と `design.md`・`settings.local.json` を直す。",
        "`held_fix.public_check` の `run.publish()` と `logger.info` と `values[::2]`・`rows[1::2]`・`grid[:, ::2]`・`subprocess.run` を使う。",
        "`os.getcwd`・`os.path.join`・`git.Git`・`drive.Precondition`・`json.JSONDecodeError`・`os.chown`・`pathlib.Path.cwd`・`datetime.datetime.now`・`Path.home`・`Path.read_text`・ASP.NET を使う。",
        "`cross-review.toml` と `README.MD` と `docs/design.md` と `plugins/ndf/` を直す。CI/CD は 1/2 だけ。",
        "保存/読み出し/削除の 3 つ。バージョンは 10.17.51、時刻は 12:34:56。</details>",
        "`/ndf:pr docs/design.md` を実行する。`/ndf:pr docs/design.md` と入力する。`/ndf:pr docs/design.md` を呼ぶ。",
        "`/ndf:pr` と `/ndf:pr docs/design.md` を打つ。`.ndf/project.json` と `../a/b` は相対パス。",
    ],
)
def test_new_identifiers_ignores_file_names_and_code_names(line: str) -> None:
    assert held_fix.new_identifiers([line], []) == []
