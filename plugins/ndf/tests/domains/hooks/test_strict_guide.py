"""直の `gh pr merge` を止めたときの打ち直しの案内（`strict_guide`）と、マージ先の照らし方を確かめる（#5133 の詳細設計「hook の案内」）。"""

from __future__ import annotations

import pytest

from ndf.adapters import git_parse
from ndf.domains.hooks import strict

from ._hooks import AUTO, MANUAL, bash, make_repo
from ._hooks import merge_denial_reason as _auto
from ._hooks import merge_verdict as _check


SHA = "0123456789abcdef0123456789abcdef01234567"
COMMAND = "ndf ci merge --repo owner/repo"


@pytest.mark.parametrize(
    "command, shown",
    [
        ("gh pr merge -R owner/repo --squash 5085", f"{COMMAND} --pr 5085 --require-method --method squash"),
        ("gh pr merge https://github.com/owner/repo/pull/5085 --squash", f"{COMMAND} --pr 5085 --require-method --method squash"),
        ("GH_REPO=owner/repo gh pr merge 5085 --rebase", f"{COMMAND} --pr 5085 --require-method --method rebase"),
        ("gh pr merge --repo=owner/repo -m 5085", f"{COMMAND} --pr 5085 --require-method --method merge"),
        ("gh pr merge -R owner/repo --merge fix/typo", f"{COMMAND} --pr-head fix/typo --require-method --method merge"),
        ("gh pr merge -R owner/repo --squash fix/typo-2.x_y", f"{COMMAND} --pr-head fix/typo-2.x_y --require-method --method squash"),
        (
            f"gh pr merge -R owner/repo --squash 5085 --match-head-commit {SHA}",
            f"{COMMAND} --pr 5085 --match-head-commit {SHA} --require-method --method squash",
        ),
        ("gh pr merge -sR owner/repo 5085", f"{COMMAND} --pr 5085 --require-method --method squash"),
        ("gh pr merge -R owner/repo --squash=true 5085", f"{COMMAND} --pr 5085 --require-method --method squash"),
        ("gh pr merge -R owner/repo -s=true 5085", f"{COMMAND} --pr 5085 --require-method --method squash"),
        ("gh pr merge -R owner/repo --squash fix/pull/5085", f"{COMMAND} --pr-head fix/pull/5085 --require-method --method squash"),
        ("gh pr merge -R owner/repo --squash 2>/dev/null 5085", f"{COMMAND} --pr 5085 --require-method --method squash"),
        ("gh pr merge -R owner/repo 5085 --squash >out 2>&1  # 記録を残す", f"{COMMAND} --pr 5085 --require-method --method squash"),
        ("gh pr merge -R owner/repo --squash 5085 >/dev/null", f"{COMMAND} --pr 5085 --require-method --method squash"),
        ("gh pr merge -R owner/repo --squash 5085 2>&1>/dev/null", f"{COMMAND} --pr 5085 --require-method --method squash"),
    ],
)
def test_stop_shows_ndf_ci_merge_with_the_target_and_the_method(tmp_path, command, shown):
    """受け入れ条件 1: 止めるときは、マージ先・対象・方式を引き継いだ `ndf ci merge` を案内する。"""
    reason = _auto(tmp_path, command)
    assert f"`{shown}`" in reason and "自動で本番へ届く" in reason


@pytest.mark.parametrize(
    "command, shown",
    [
        ("gh pr merge -R owner/repo 5085", f"{COMMAND} --pr 5085 --require-method --method"),
        ("gh pr merge -R owner/repo fix/typo", f"{COMMAND} --pr-head fix/typo --require-method --method"),
        (
            f"gh pr merge -R owner/repo 5085 --match-head-commit={SHA}",
            f"{COMMAND} --pr 5085 --match-head-commit {SHA} --require-method --method",
        ),
    ],
)
def test_without_a_method_the_format_ends_at_the_method_flag(tmp_path, command, shown):
    """方式を書いていない呼び出しは、方式が選ばれていないことを伝え、`--method` の値だけを空けた書式を示す。"""
    reason = _auto(tmp_path, command)
    assert f"`{shown}`" in reason and "方式" in reason
    assert not any(f"--method {m}" in reason for m in ("merge", "squash", "rebase"))


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge -R owner/repo --squash --match-head-commit abc1234 5085",
        "gh pr merge -R owner/repo --squash --match-head-commit $SHA 5085",
        f"gh pr merge -R owner/repo --squash --match-head-commit {SHA}0 5085",
    ],
)
def test_a_match_head_commit_that_is_not_a_full_sha_shows_no_command(tmp_path, command):
    reason = _auto(tmp_path, command)
    assert "ndf ci merge --repo" not in reason and "40 桁" in reason


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge -R owner/repo --squash",
        "gh pr merge --squash",
        "gh pr merge -R owner/repo",
    ],
)
def test_a_call_without_a_target_shows_no_command_even_with_a_working_branch(tmp_path, command):
    """対象を省いた呼び出しは作業中のブランチを対象にするが、名前から PR を決められないので、PR の番号か URL を求める。"""
    reason = _auto(tmp_path, command)
    assert "ndf ci merge --repo" not in reason and "番号か URL" in reason


@pytest.mark.parametrize("command", ["gh pr merge 5085 --squash", "gh pr merge --squash fix/typo"])
def test_a_call_without_the_target_repository_shows_no_command(tmp_path, command):
    """マージ先を書いていない呼び出しは、GitHub CLI の既定のリポジトリが origin と同じだと確かめられないのでコマンドを示さない。"""
    reason = _auto(tmp_path, command)
    assert "ndf ci merge --repo" not in reason and "-R" in reason


@pytest.mark.parametrize(
    "command",
    [
        'gh pr merge -R owner/repo --squash "$PR"',
        "gh pr merge -R owner/repo --squash `cat pr`",
        "gh pr merge -R owner/repo --squash fix/{a,b}",
        "gh pr merge -R owner/repo --squash 'fix/*'",
        "gh pr merge -R owner/repo --squash fix/?",
        "gh pr merge -R owner/repo --squash a'b;c",
        'gh pr merge -R "$REPO" --squash 5085',
        "gh pr merge -R owner/{a,b} --squash 5085",
        "gh pr merge -R owner/repo --squash fix/typo:x",
        "gh pr merge -R owner/repo --squash https://github.com/owner/repo/pull/5085/files",
        "gh pr merge -R owner/repo --squash fix/tag#42",
        "gh pr merge -R owner/repo --squash 5085 $EXTRA",
        "gh pr merge -R owner/repo --squash 5085 6000",
        "gh pr merge -R owner/repo --squash 5085 6000 >/dev/null",
        "gh pr merge -R owner/repo --squash 5085 '>' 6000",
        "gh pr merge -R owner/repo --squash 5085 ';' 6000",
        "gh pr merge -R owner/repo --squash ５０８５",
        "gh pr merge -R owner/repo/ --squash 5085",
        "gh pr merge -R github.com/owner/repo/ --squash 5085",
    ],
)
def test_a_target_or_repository_that_the_shell_may_expand_shows_no_command(tmp_path, command):
    """シェルの展開で別の値や複数の対象になりうる値は、1 つに決まると確かめられないので、コマンドを示さない。"""
    reason = _auto(tmp_path, command)
    assert "ndf ci merge --repo" not in reason


def test_an_owner_branch_target_shows_no_command_and_asks_for_the_number(tmp_path):
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --squash fork:fix/typo")
    assert "ndf ci merge --repo" not in reason and "<所有者>:<ブランチ>" in reason


@pytest.mark.parametrize(
    "command, kwargs",
    [
        ("gh pr merge -R owner/repo --squash 5085", {"gh_host": "ghe.example.com"}),
        ("GH_HOST=ghe.example.com gh pr merge -R owner/repo --squash 5085", {}),
        ("export GH_HOST=ghe.example.com; gh pr merge -R owner/repo --squash 5085", {}),
        ("gh pr merge -R ghe.example.com/owner/repo --squash 5085", {}),
        ("gh pr merge https://ghe.example.com/owner/repo/pull/5085 --squash", {}),
        ("GH_REPO=ghe.example.com/owner/repo gh pr merge --squash 5085", {}),
    ],
)
def test_another_host_shows_no_command(tmp_path, command, kwargs):
    """`ndf ci merge` は github.com の PR だけを扱う。別のホストにはコマンドを示さず、そのホストでマージするよう案内する。"""
    reason = _auto(tmp_path, command, **kwargs)
    assert "ndf ci merge --repo" not in reason and "github.com" in reason


def test_unset_gh_host_leaves_the_host_undecided(tmp_path):
    """`GH_HOST` を外すと、ホストを書かない `-R` のマージ先のホストは GitHub CLI の設定しだいで決められず、コマンドを示さない（r7-1）。"""
    reason = _auto(tmp_path, "export GH_HOST=ghe.example.com; unset GH_HOST; gh pr merge -R owner/repo --squash 5085")
    assert "ndf ci merge --repo" not in reason and "ホストを含む Pull Request の URL" in reason
    assert f"`{COMMAND} --pr 5085 --require-method --method squash`" in _auto(
        tmp_path, "GH_HOST=github.com gh pr merge -R owner/repo --squash 5085", None
    )


def test_gh_host_on_another_host_shows_no_command_even_with_a_github_url(tmp_path):
    """`GH_HOST` が github.com 以外なら、github.com の PR の URL でもマージ先のホストが github.com だと確かめられず、コマンドを示さない
    （#5133 の設計の決定 2 の表）。"""
    reason = _auto(tmp_path, "gh pr merge https://github.com/owner/repo/pull/5085 --squash", gh_host="ghe.example.com")
    assert "ndf ci merge --repo" not in reason and "ghe.example.com" in reason
    # github.com の PR は工程の PR でありうるので、画面のマージを勧めず NDF の手順へ戻す（r8-1）。GH_HOST の解除や移動は求めず、
    # マージ先・対象・方式を引き継ぐ（r11-1・r11-3）
    assert "の Pull Request の画面" not in reason and "GH_HOST を外す" not in reason and "`ndf ci merge`" in reason
    assert "--repo owner/repo、--pr 5085、--require-method --method squash" in reason
    sha = "a" * 40
    unchosen = _auto(tmp_path, f"gh pr merge https://github.com/owner/repo/pull/5085 --match-head-commit {sha}", gh_host="ghe.example.com")
    assert f"--match-head-commit {sha}" in unchosen and "選んでから実行する" in unchosen


def test_gh_host_is_not_the_place_to_disable_auto_merge_of_a_github_url(tmp_path):
    """自動マージの解除の画面も、URL のホストで示し、抑止の根拠の `GH_HOST` へ誘導しない。"""
    command = "gh pr merge https://github.com/owner/repo/pull/5085 --disable-auto"
    reason = _auto(tmp_path, command, gh_host="ghe.example.com")
    assert "マージ先 github.com の Pull Request の画面で自動マージを解除" in reason and "ghe.example.com" not in reason


def test_another_host_only_from_gh_host_asks_for_the_url(tmp_path):
    """`-R` にホストが無く、別のホストが `GH_HOST` だけにあるときは、操作先を示さずホストを含む URL を求める。"""
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --squash 5085", gh_host="ghe.example.com")
    assert "ホストを含む Pull Request の URL" in reason and "の Pull Request の画面" not in reason


@pytest.mark.parametrize(
    "flag, label", [("--squash", "Squash and merge"), ("--rebase", "Rebase and merge"), ("--merge", "Create a merge commit")]
)
def test_another_host_screen_merge_keeps_the_method(tmp_path, flag, label):
    """別のホストの画面のマージは、元の方式を選ぶよう案内し、選べなければほかの方式でマージさせない。"""
    reason = _auto(tmp_path, f"gh pr merge https://ghe.example.com/owner/repo/pull/5085 {flag}")
    assert "マージ先 ghe.example.com の Pull Request の画面" in reason and label in reason and "ほかの方式ではマージしない" in reason


def test_another_host_screen_merge_without_a_method_asks_to_choose_one(tmp_path):
    reason = _auto(tmp_path, "gh pr merge https://ghe.example.com/owner/repo/pull/5085")
    assert "方式（merge・squash・rebase）を選んでいない" in reason and "方式を決めてから" in reason


@pytest.mark.parametrize(
    "command",
    ["gh pr merge -R owner/repo --squash 5085", "GH_REPO=owner/repo gh pr merge --squash 5085", "gh pr merge 5085 --squash"],
)
def test_the_host_is_not_guessed_without_reading_the_gh_cli_settings(tmp_path, monkeypatch, command):
    """hook は GitHub CLI の設定（資格情報も入る `hosts.yml`）を読まない。GitHub CLI は登録したホストが 1 件ならそのホストを既定にする
    ので、`GH_HOST` が無いだけでは github.com と決めず、github.com 向けのコマンドを示さずにホストを含む URL を求める（r7-1）。"""
    config = tmp_path / "gh"
    config.mkdir()
    (config / "hosts.yml").write_text("ghe.example.com:\n    oauth_token: secret\n", encoding="utf-8")
    monkeypatch.setenv("GH_CONFIG_DIR", str(config))
    monkeypatch.delenv("GH_HOST", raising=False)
    monkeypatch.delenv("GH_REPO", raising=False)
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=AUTO)
    got, _ = strict.judge(bash(repo, command), frozenset())
    assert got is not None and "ndf ci merge --repo" not in got.reason and "ghe.example.com" not in got.reason
    assert ("ホストを含む Pull Request の URL" if "owner/repo" in command else "URL") in got.reason


@pytest.mark.parametrize("deliveries", [MANUAL, AUTO])
def test_the_working_tree_setting_is_not_applied_to_an_undecided_host(tmp_path, deliveries):
    """所有者名とリポジトリ名が同じでも、マージ先のホストを決められなければ作業中のリポジトリと同じだと確かめられない。手動の設定を
    別のホストかもしれない PR に当てて通さず、ホストを含む URL を求める（r7-3）。ホストが決まれば作業中のリポジトリとして照らす。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=deliveries)
    for command in ("gh pr merge -R owner/repo --squash 5085", "GH_REPO=owner/repo gh pr merge --squash 5085"):
        got = _check(repo, command, gh_host=None)
        assert got is not None and "同じだと確かめられず" in got.reason and "ホストを含む Pull Request の URL" in got.reason
        assert "のリポジトリ（owner/repo）" in got.reason and "ndf ci merge --repo" not in got.reason
    assert (_check(repo, "gh pr merge -R github.com/owner/repo --squash 5085", gh_host=None) is None) is (deliveries is MANUAL)


@pytest.mark.parametrize(
    "command, kwargs",
    [
        ("gh pr merge -R owner/repo --squash 5085", {"gh_host": "ghe.example.com"}),
        ("GH_HOST=ghe.example.com gh pr merge -R owner/repo --squash 5085", {}),
        ("gh pr merge -R ghe.example.com/owner/repo --squash 5085", {}),
    ],
)
def test_the_same_slug_on_another_host_is_not_the_working_repository(tmp_path, command, kwargs):
    """マージ先を明示した呼び出しは、所有者名・リポジトリ名に加えてホストも作業中のリポジトリと照らす。手動の設定でも通さない（r1-6）。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    got = strict.check(bash(repo, command), str(repo), **kwargs)
    assert got is not None and "同じだと確かめられず" in got.reason and "ndf ci merge --repo" not in got.reason


@pytest.mark.parametrize(
    "command, secret",
    [
        ("gh pr merge -R owner/repo --squash --boddy=HIDDEN-BODY 5085", "HIDDEN-BODY"),
        ("gh pr merge -R owner/repo --squash=HIDDEN-ON 5085", "HIDDEN-ON"),
        ("gh pr merge -R owner/repo --squash=$HIDDEN 5085", "$HIDDEN"),
        ("gh pr merge -R owner/repo --squash 5085 HIDDEN-EXTRA", "HIDDEN-EXTRA"),
        ("gh pr merge -R owner/repo --squash --match-head-commit HIDDEN-SHA 5085", "HIDDEN-SHA"),
        ("gh pr merge https://user:HIDDEN-TOKEN@ghe.example.com/owner/repo/pull/5085 --squash", "HIDDEN-TOKEN"),
        ("gh pr merge -R 'HIDDEN-REPO@x/owner/repo/z' --squash 5085", "HIDDEN-REPO"),
        ("GH_REPO='https://HIDDEN-ENV@x/y' gh pr merge --squash 5085", "HIDDEN-ENV"),
        ("GH_HOST='HIDDEN-HOST@x' gh pr merge -R owner/repo --squash 5085", "HIDDEN-HOST"),
        ("gh pr merge -R ghe.example.com/owner/repo --squash --match-head-commit HIDDEN-SHA 5085", "HIDDEN-SHA"),
        ("gh pr merge -R ghe.example.com/owner/repo --squash --boddy=HIDDEN-BODY 5085", "HIDDEN-BODY"),
    ],
)
def test_the_reason_does_not_copy_values_the_user_wrote(tmp_path, command, secret):
    """拒否理由には、形を確かめたホスト名・所有者名・リポジトリ名・番号と指定の名前だけを出し、利用者の書いた値を写さない（C1）。"""
    reason = _auto(tmp_path, command)
    assert secret not in reason
    assert "HIDDEN" not in reason


def test_the_reason_counts_an_unknown_flag_without_its_name_or_value(tmp_path):
    """未知の指定は名前も値も写さず数だけを出す（名前の字にも資格情報が収まる。r6-4）。"""
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --squash --boddy=HIDDEN-BODY 5085")
    assert "--boddy" not in reason and "HIDDEN" not in reason and "1 個" in reason


@pytest.mark.parametrize("kwargs", [{}, {"gh_host": "ghe.example.com"}])
def test_disabling_auto_merge_is_not_guided_to_a_merge(tmp_path, kwargs):
    """自動マージの解除（`--disable-auto`）は、接続先によらずマージを勧めず、PR の画面での解除を案内する。"""
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --disable-auto 5085", **kwargs)
    assert "自動マージの解除" in reason and "マージはせず" in reason and "承認を得た手順で" not in reason


def test_disable_auto_set_to_false_is_not_read_as_disabling(tmp_path):
    """`--disable-auto=false` は解除ではない。解除を案内せず、表せない指定としてその値を示す。"""
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --squash --disable-auto=false 5085")
    assert "自動マージの解除" not in reason and "--disable-auto=false" in reason and "ndf ci merge --repo" not in reason
    assert "マージはせず" in _auto(tmp_path, "gh pr merge -R owner/repo --disable-auto=true 5085")
    # GitHub CLI と同じく、同じ指定は後の値が有効になる
    assert "マージはせず" not in _auto(tmp_path, "gh pr merge -R owner/repo --squash --disable-auto --disable-auto=false 5085")


@pytest.mark.parametrize(
    "command", ["gh pr merge -R owner/repo --squash=on --squash 5085", "gh pr merge -R owner/repo --disable-auto=yes 5085"]
)
def test_a_flag_value_that_github_cli_cannot_read_is_guided_to_neither_operation(tmp_path, command):
    """GitHub CLI（pflag）が真偽値として読めない値は引数の誤りで、後の指定で上書きされない。マージも解除も勧めない。"""
    reason = _auto(tmp_path, command)
    assert "真偽値" in reason and "ndf ci merge --repo" not in reason and "マージはせず" not in reason


def test_flags_that_github_cli_rejects_together_are_guided_to_neither_operation(tmp_path):
    """`--auto`・`--disable-auto`・`--admin` を同時に書いた呼び出しは GitHub CLI が拒むので、解除もマージも勧めない。"""
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --disable-auto --auto 5085")
    assert "引数の誤り" in reason and "マージはせず" not in reason and "ndf ci merge --repo" not in reason


def test_another_host_with_a_match_head_commit_keeps_the_head_condition(tmp_path):
    """別のホストでも、元の `--match-head-commit` の条件を確かめない画面のマージは勧めない。"""
    command = f"gh pr merge https://ghe.example.com/owner/repo/pull/5085 --squash --match-head-commit {SHA}"
    reason = _auto(tmp_path, command)
    assert SHA in reason and "マージボタン" in reason and "の Pull Request の画面で" not in reason
    assert "merge_method に squash" in reason


@pytest.mark.parametrize(
    "command, refused",
    [
        ("gh pr merge https://ghe.example.com/owner/repo/pull/5085 --squash --match-head-commit abc1234", "40 桁"),
        (f"gh pr merge https://ghe.example.com/owner/repo/pull/5085 --squash --auto --match-head-commit {SHA}", "--auto"),
    ],
)
def test_another_host_shows_the_rest_api_only_when_the_condition_is_kept(tmp_path, command, refused):
    """別のホストでも、完全な SHA を先に求め、直接のマージと同じ操作だと確かめられないときは REST API のマージを勧めない。"""
    reason = _auto(tmp_path, command)
    assert refused in reason and "REST API" not in reason


@pytest.mark.parametrize(
    "command, refused",
    [
        ("gh pr merge https://ghe.example.com/owner/repo/pull/5085 --auto", "--auto"),
        ("gh pr merge -R ghe.example.com/owner/repo --squash", "対象を省いた"),
        (f'gh pr merge -R ghe.example.com/owner/repo --squash "$PR" --match-head-commit {SHA}', "展開しうる"),
        ("gh pr merge -R ghe.example.com/owner/repo --squash 5085 6000", "1 つだけ"),
    ],
)
def test_another_host_shows_no_way_until_the_target_and_the_operation_are_fixed(tmp_path, command, refused):
    """別のホストでも、自動マージの予約・対象の省略・展開する対象・余分な引数では、画面のマージも REST API も勧めない。"""
    reason = _auto(tmp_path, command)
    assert refused in reason and "REST API の Pull Request のマージに" not in reason and "の Pull Request の画面で" not in reason


def test_another_host_shows_the_rest_api_only_for_a_branch_without_a_required_merge_queue(tmp_path):
    """GitHub CLI は merge queue が必須のマージ先ではキューに入れるので、REST API の直接のマージはキューが必須でないときだけ示す。"""
    reason = _auto(tmp_path, f"gh pr merge https://ghe.example.com/owner/repo/pull/5085 --squash --match-head-commit {SHA}")
    assert "merge queue が必須でないと確かめたときだけ" in reason and "キューへ入れる" in reason


def test_two_targets_are_an_argument_error_before_disabling_auto_merge(tmp_path):
    """GitHub CLI は位置引数の数を先に検査するので、対象が 2 つの `--disable-auto` に自動マージの解除を案内しない。"""
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --disable-auto 5085 6000")
    assert "1 つだけ" in reason and "マージはせず" not in reason


@pytest.mark.parametrize("value", ["$X", '"$X"', "${X}"])
def test_a_flag_value_from_a_shell_variable_asks_for_a_literal(tmp_path, value):
    """シェル変数で渡した真偽値は、読めない値と断定せず、リテラルの形で書き直すよう求める。"""
    reason = _auto(tmp_path, f"gh pr merge -R owner/repo --disable-auto={value} 5085")
    assert "展開" in reason and "値を付けない形" in reason and "真偽値として読めない" not in reason and "マージはせず" not in reason


@pytest.mark.parametrize(
    "command, name",
    [
        ("gh pr merge -R owner/repo --disable-auto 5085", "--disable-auto"),
        ("gh pr merge -R owner/repo --squash --auto 5085", "--auto"),
        ("gh pr merge -R owner/repo --squash --admin 5085", "--admin"),
        ("gh pr merge -R owner/repo --squash --delete-branch 5085", "--delete-branch"),
        ("gh pr merge -R owner/repo -sd 5085", "-d"),
        ("gh pr merge -R owner/repo --squash --rebase 5085", "--rebase"),
        ("gh pr merge -R owner/repo --squash=false 5085", "--squash=false"),
        ("gh pr merge -R owner/repo -s=false 5085", "--squash=false"),
        ("gh pr merge -R owner/repo --squash --subject fix/typo 5085", "--subject"),
        ("gh pr merge -R owner/repo --squash -b 'x' 5085", "-b"),
        ("gh pr merge -R owner/repo --squash --body-file=msg.md 5085", "--body-file"),
        ("gh pr merge -R owner/repo --squash -A a@example.com 5085", "-A"),
    ],
)
def test_a_flag_that_ndf_ci_merge_cannot_express_shows_no_command_and_its_name(tmp_path, command, name):
    """`ndf ci merge` で表せない指定は、同じ操作として案内せず（`--disable-auto` をマージに置き換えない）、指定の名前を示す。"""
    reason = _auto(tmp_path, command)
    assert "ndf ci merge --repo" not in reason and name in reason


@pytest.mark.parametrize("head", ["fix/typo", "sprint/5133-x", "release/v11.2.2"])
def test_the_hook_stops_by_the_working_tree_setting_whatever_the_head_is(tmp_path, head):
    """受け入れ条件 2: hook は PR の head を見ず、worktreeの設定が `automatic` なら止める。"""
    assert f"`{COMMAND} --pr-head {head} --require-method --method squash`" in _auto(tmp_path, f"gh pr merge -R owner/repo --squash {head}")


@pytest.mark.parametrize("deliveries", [MANUAL, []])
def test_the_hook_does_not_stop_when_the_working_tree_does_not_deliver_automatically(tmp_path, deliveries):
    """受け入れ条件 6: 届け先が手動だけ（か無い）の設定では止めない。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=deliveries)
    assert _check(repo, "gh pr merge -R owner/repo --squash 5085") is None
    assert _check(repo, "gh pr merge 5085 --squash") is None


@pytest.mark.parametrize("where", ["manual-repo", "outside-repo", "unknown-cd", "no-settings"])
def test_naming_a_repository_that_is_not_the_working_one_stops_with_that_repository(tmp_path, where):
    """マージ先を明示し、作業中のリポジトリと同じだと確かめられない呼び出しは、利用者が決めるまで止め、そのリポジトリを `--repo` に入れる（決定 5）。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=None if where == "no-settings" else MANUAL)
    cwd, prefix = (tmp_path, "") if where == "outside-repo" else (repo, 'cd "$WT" && ' if where == "unknown-cd" else "")
    for flag in ("-R other/repo", "--repo=other/repo"):
        got = _check(cwd, f"{prefix}gh pr merge {flag} --squash 5085")
        assert got is not None and "`ndf ci merge --repo other/repo --pr 5085 --require-method --method squash`" in got.reason


def test_naming_the_working_repository_reads_the_working_tree_setting(tmp_path):
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    assert _check(repo, "gh pr merge -R owner/repo --squash 5085") is None
    assert _check(repo, "gh pr merge https://github.com/OWNER/repo/pull/5085 --squash") is None


def test_a_remote_fetched_over_ssh_on_port_443_is_the_github_repository(tmp_path):
    """`ssh.github.com`（SSH を 443 番で使う GitHub の接続先）のリモートは、github.com の同じリポジトリとして照らす。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    config = '[remote "origin"]\n\turl = ssh://git@ssh.github.com:443/owner/repo.git\n'
    (repo / ".git" / "config").write_text(config, encoding="utf-8")
    assert _check(repo, "gh pr merge https://github.com/owner/repo/pull/5085 --squash") is None


def test_naming_the_same_slug_on_another_host_is_not_the_working_repository(tmp_path):
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    got = _check(repo, "gh pr merge -R ghe.example.com/owner/repo --squash 5085")
    assert got is not None and "ndf ci merge --repo" not in got.reason


@pytest.mark.parametrize(
    "url, host",
    [
        ("https://github.com/owner/repo.git", "github.com"),
        ("https://user:token@GHE.example.com/owner/repo", "ghe.example.com"),
        ("git@github.com:owner/repo.git", "github.com"),
        ("ssh://git@ghe.example.com:2222/owner/repo.git", "ghe.example.com"),
        ("not a url", None),
        ("", None),
    ],
)
def test_host_of_url_reads_https_ssh_and_scp_forms(url, host):
    assert git_parse.host_of_url(url) == host


def test_an_unknown_flag_name_is_counted_not_shown(tmp_path):
    """未知の指定は名前の字にも資格情報が収まるので、名前を写さず数だけを出す（r6-4）。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=AUTO)
    got = strict.check(bash(repo, "gh pr merge -R owner/repo --squash --ghp-HIDDENTOKEN 5085"), str(repo))
    assert got is not None and "HIDDENTOKEN" not in got.reason and "1 個" in got.reason


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge -R owner/repo --disable-auto --unknown 5085",
        "gh pr merge -R owner/repo --squash -x 5085",
        "gh pr merge -R owner/repo --squash --boddy=true 5085",
        "gh pr merge -R owner/repo --squash --auto --admin --bogus 5085",
    ],
)
def test_an_unknown_flag_is_an_argument_error_before_any_operation(tmp_path, command):
    """GitHub CLI は無い指定を見つけた時点で引数の誤りで終えるので、自動マージの解除もマージも勧めず、引数の見直しだけを求める（r7-4）。"""
    reason = _auto(tmp_path, command)
    assert "無い指定が" in reason and "引数を見直して" in reason
    assert "マージはせず" not in reason and "ndf ci merge --repo" not in reason and "--unknown" not in reason and "--bogus" not in reason


def test_an_empty_repo_flag_falls_back_to_gh_repo(tmp_path):
    """GitHub CLI は空の `--repo` を指定なしとして `GH_REPO` へ戻す。別のリポジトリの `GH_REPO` なら止める（r6-3）。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    got = strict.check(bash(repo, "GH_REPO=other/repo gh pr merge --repo= --squash 5085"), str(repo))
    assert got is not None and "同じだと確かめられず" in got.reason


def test_a_hostless_repo_is_not_completed_with_the_remote_host(tmp_path):
    """ホストを書かない `-R` のホストを Enterprise のリモートで補わない（r6-1）。`GH_HOST` が無くても github.com でも、通さない。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    config = repo / ".git" / "config"
    config.write_text(config.read_text(encoding="utf-8").replace("git@github.com:", "git@ghe.example.com:"), encoding="utf-8")
    for gh_host in (None, "github.com"):
        got = _check(repo, "gh pr merge -R owner/repo --squash 5085", gh_host=gh_host)
        assert got is not None and "同じだと確かめられず" in got.reason


@pytest.mark.parametrize(
    "command, name",
    [
        ("gh pr merge https://github.com/owner/repo/pull/5085 --squash -R", "-R"),
        ("gh pr merge https://github.com/owner/repo/pull/5085 --squash --repo", "--repo"),
        ("gh pr merge https://github.com/owner/repo/pull/5085 --squash --match-head-commit", "--match-head-commit"),
    ],
)
def test_a_flag_without_its_value_is_an_argument_error(tmp_path, command, name):
    """末尾の値の無い指定は、明示した空の値（`--repo=`）と分け、GitHub CLI と同じく引数の誤りとして案内する（r8-2）。"""
    reason = _auto(tmp_path, command)
    assert "値が無い" in reason and name in reason and "ndf ci merge --repo" not in reason


@pytest.mark.parametrize(
    "command, said",
    [
        ("gh pr merge --repo owner/repo --disable-auto", "対象を省いた"),
        ("gh pr merge -R owner/repo --squash --rebase --disable-auto 5085", "方式を 1 つに"),
        ("gh pr merge -R owner/repo --disable-auto --body x --body-file msg.md 5085", "本文の指定"),
        ("gh pr merge -R owner/repo --disable-auto -b x -F msg.md 5085", "本文の指定"),
        ("gh pr merge -R owner/repo --disable-auto --body-file msg.md 5085", "ファイルを読み"),
        ("gh pr merge -R owner/repo --disable-auto -F - 5085", "ファイルを読み"),
    ],
)
def test_a_call_that_does_not_disable_auto_merge_is_not_guided_to_the_screen(tmp_path, command, said):
    """引数の誤りで終わる呼び出しと、解除の前に読むファイルを確かめられない呼び出しには、`--disable-auto` があっても画面での解除を
    案内しない（r8-3・r9-3）。"""
    reason = _auto(tmp_path, command)
    assert said in reason and "マージはせず" not in reason and "ndf ci merge --repo" not in reason


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge --bogus-HIDDEN --help 5085",
        "gh pr merge --help --bogus-HIDDEN 5085",
        "gh pr merge --squash=HIDDEN -h 5085",
        "gh pr merge --bogus-HIDDEN -h 5085",
        "gh pr merge --help --squash=HIDDEN 5085",
    ],
)
def test_an_argument_error_before_the_help_is_guided_without_names(tmp_path, command):
    """GitHub CLI はヘルプより先に指定の読み取りの誤りを返し、その出力に名前や値を出す。ヘルプとして通さず、名前を伏せた案内にする（r10-4）。"""
    reason = _auto(tmp_path, command)
    assert "HIDDEN" not in reason and "引数の誤り" in reason


@pytest.mark.parametrize(
    "command",
    [
        "echo 5085 | xargs gh pr merge --squash --help",
        "xargs -a list gh pr merge --help",
        "gh pr merge $FLAGS --help 5085",
        'gh pr merge "$PR" -h',
    ],
)
def test_a_help_that_cannot_be_confirmed_is_judged_as_a_merge(tmp_path, command):
    """包む語が引数を足しうる呼び出しと、シェルの展開で引数が変わりうる呼び出しは、ヘルプだと確定できないので、通常のマージとして
    判定し、自動で本番へ届く worktreeでは止める（r10-2・r10-3）。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=AUTO)
    got = _check(repo, command)
    assert got is not None and got.kind == "deny"


@pytest.mark.parametrize("value", ['"$F"', "$(cat name)", "${F}"])
def test_a_body_file_that_may_expand_to_empty_is_not_called_a_conflict(tmp_path, value):
    """展開後に空かを確かめられない `--body-file` は、`--body` との併記を誤りと断定せず、値を確かめるよう求める（r10-6）。"""
    reason = _auto(tmp_path, f"gh pr merge -R owner/repo --squash -b x --body-file {value} 5085")
    assert "展開後に空か" in reason and "1 つしか受けず" not in reason
    # 空と確定した値はファイルの指定なしなので、併記の誤りにしない
    assert "本文の指定（-b・--body と -F・--body-file）を 1 つしか" not in _auto(
        tmp_path, 'gh pr merge -R owner/repo -b x --body-file "" 5085'
    )


def test_help_set_to_false_is_not_the_help(tmp_path):
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --disable-auto --help=false 5085")
    assert "マージはせず" in reason and "ヘルプ" not in reason
    # 空の --body-file はファイルを読まないので、解除の案内を変えない
    assert "マージはせず" in _auto(tmp_path, "gh pr merge -R owner/repo --disable-auto --body-file= 5085")


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge -R owner/repo --disable-auto --help 5085",
        "gh pr merge -R owner/repo --disable-auto -h 5085",
        "gh pr merge -R owner/repo --disable-auto -h --help=false 5085",
        "gh pr merge -R owner/repo --disable-auto -h=false 5085",
        "gh pr merge -R owner/repo --disable-auto -sh 5085",
        "gh pr merge --squash 5085 -h --bogus",
        "gh pr merge --help",
        "gh pr merge -R other/repo --squash 5085 --help",
    ],
)
def test_a_call_that_only_shows_help_passes(tmp_path, command):
    """ヘルプを表示するだけで終わる呼び出しは、マージも解除もしないので止めない（r9-5）。`-h` は GitHub CLI に定義が無く、pflag が
    達した時点でヘルプを表示して読み取りを終えるので、後の `--help=false` や `-h=false` でも取り消されない（r9-1）。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=AUTO)
    assert _check(repo, command) is None


@pytest.mark.parametrize("gh_repo", [None, "owner/repo"])
def test_a_short_repo_flag_followed_by_an_equal_sign_is_not_an_empty_value(tmp_path, gh_repo):
    """pflag は `-R=` の値を `=` と読む（空の値として `GH_REPO` へ戻さない）。GitHub CLI がリポジトリの指定の誤りで拒む呼び出しに、
    `GH_REPO` の PR をマージするコマンドを示さない（r9-2）。"""
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=AUTO)
    got = strict.check(bash(repo, "gh pr merge -R= 5085 --squash"), str(repo), gh_repo, "github.com")
    assert got is not None and "ndf ci merge --repo" not in got.reason


def test_disabling_auto_merge_asks_for_the_host_first(tmp_path):
    """ホストを決められない `-R` の解除は、どのホストの画面かを示せないので、画面での解除より先にホストを求める（r8-4）。"""
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --disable-auto 5085", None)
    assert "ホストを含む Pull Request の URL" in reason and "マージはせず" not in reason


def test_the_help_guided_for_an_unknown_flag_passes_the_hook(tmp_path):
    """無い指定に案内するヘルプは、同じ hook に止められない `gh help pr merge` にする（r8-5）。"""
    reason = _auto(tmp_path, "gh pr merge -R owner/repo --squash --bogus 5085")
    assert "gh help pr merge" in reason and "gh pr merge --help" not in reason
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=AUTO)
    assert _check(repo, "gh help pr merge") is None


def test_an_undecided_host_without_a_target_asks_for_the_host_and_the_target_at_once(tmp_path):
    """対象を省いた呼び出しでは、空でない `-R` に対象が要るので、ホストと PR の番号を一度に補う形を求める（r9-4）。"""
    for command in ("GH_REPO=owner/repo gh pr merge --squash", 'GH_REPO=owner/repo gh pr merge --squash ""'):
        reason = _auto(tmp_path, command, None)
        assert "`-R <ホスト>/owner/repo`" in reason and "作業中のブランチの追跡先" in reason and "その番号を付けて" in reason
        # 省いた対象は追跡先の PR で、ブランチ名で補うと別の検索になる（r10-5）
        assert "元の対象" not in reason and "ブランチ名）を付けて" not in reason


def test_an_empty_target_is_guided_like_an_omitted_one(tmp_path):
    """GitHub CLI は空の対象も作業中のブランチの追跡先として扱うので、対象を省いた呼び出しと同じく番号か URL を求める（r10-5）。"""
    for empty in ('""', "''"):
        reason = _auto(tmp_path, f"gh pr merge -R owner/repo --squash {empty}")
        assert "対象を省いた（空の対象を含む）" in reason and "番号か URL" in reason and "ndf ci merge --repo" not in reason


@pytest.mark.parametrize("target", ["fix/typo", "5085"])
def test_an_undecided_host_can_be_added_to_the_repo_flag(tmp_path, target):
    """ホストだけを決められないときは、URL のほか、`-R` にホストを足して元の対象のまま打ち直す形も示す（r8-7）。"""
    reason = _auto(tmp_path, f"gh pr merge -R owner/repo --squash {target}", None)
    assert "ホストを含む Pull Request の URL" in reason and "`-R <ホスト>/owner/repo`" in reason and "元の対象" in reason


def test_a_hostless_repo_in_the_default_environment_stops_until_the_design_gate(tmp_path, monkeypatch):
    """`GH_HOST` も `GH_REPO` も無い既定の環境で、手動の設定の作業中のリポジトリを `-R owner/repo` で指しても、ホストを決められず
    同じリポジトリだと確かめられないので止める。通すかは設計承認ゲートで利用者が決める（決定 5 の「作業場所による差」。r8-8）。"""
    monkeypatch.delenv("GH_HOST", raising=False)
    monkeypatch.delenv("GH_REPO", raising=False)
    repo = make_repo(tmp_path / "r", slug="owner/repo", deliveries=MANUAL)
    got, _ = strict.judge(bash(repo, "gh pr merge -R owner/repo --squash 5085"), frozenset())
    assert got is not None and "同じだと確かめられず" in got.reason and "`-R <ホスト>/owner/repo`" in got.reason
    assert strict.judge(bash(repo, "gh pr merge -R github.com/owner/repo --squash 5085"), frozenset())[0] is None
    assert strict.judge(bash(repo, "gh pr merge 5085 --squash"), frozenset())[0] is None
