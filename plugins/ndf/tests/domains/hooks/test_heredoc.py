"""ヒアドキュメントの guard（#3699）: 区切りを引用符で囲まない本文のコマンド置換だけを止める。"""

from __future__ import annotations

import pytest

from ndf.domains.hooks import metrics

from ._hooks import bash, call_entry, deny_reason, records

BACKTICK = "python3 - <<EOF\nprint('`issues/a.md` を読む')\nEOF"
SUBST = "cat > note.md <<EOF\n今日は $(date) に書いた\nEOF"


@pytest.mark.parametrize(
    ("command", "denied"),
    [
        (BACKTICK, True),
        (SUBST, True),
        ("python3 - <<'EOF'\nprint('`issues/a.md` と $(date)')\nEOF", False),
        ('cat <<-"END"\n\t`x` と $(y)\n\tEND', False),
        ("cat <<EOF\n$HOME と ${NAME}\nEOF", False),
        ("echo `date` $(pwd)", False),
    ],
    ids=["unquoted-backtick", "unquoted-subst", "single-quoted", "dash-double-quoted", "variables-only", "no-heredoc"],
)
def test_heredoc_guard(tmp_path, command, denied):
    reason = deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, command)))
    assert (reason is not None) is denied
    if denied:
        assert "<<'EOF'" in reason and "環境変数" in reason


def test_substitution_after_the_delimiter_line_is_not_the_body(tmp_path):
    command = "cat <<EOF > a.txt\nplain\nEOF\necho $(pwd)"
    assert call_entry("claude", "PreToolUse", bash(tmp_path, command)) is None


@pytest.mark.parametrize(
    ("command", "denied"),
    [
        # 引用符で囲んだ本文の中の `<<EOF` は開きではない（ヒアドキュメントを説明する文書）
        ("cat > doc.md <<'MD'\n例: `cat <<EOF`\n```\ncat <<EOF\n$(date)\nEOF\n```\nMD", False),
        # 本文を読み飛ばした後の開きは探す
        ("cat > a.md <<'MD'\n`x`\nMD\ncat <<EOF\n$(date)\nEOF", True),
        # 1 行に並んだ開きの本文は順に続く
        ("cat <<'A' <<B\n`x`\nA\n$(y)\nB", True),
        ("cat <<A <<'B'\nplain\nA\n$(y)\nB", False),
    ],
    ids=["nested-in-quoted", "after-quoted", "second-unquoted", "second-quoted"],
)
def test_heredoc_bodies_are_skipped_before_looking_for_the_next_opening(tmp_path, command, denied):
    reason = deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, command)))
    assert (reason is not None) is denied


def test_refusals_are_recorded_as_deny(tmp_path):
    for command in (BACKTICK, SUBST):
        assert deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, command))) is not None
    assert metrics.stats(records())["guards"]["heredoc"]["denies"] == 2


@pytest.mark.parametrize(
    ("command", "denied"),
    [
        ("cat <<1E\n$(date)\n1E", True),
        ("cat <<E-O.F\n`date`\nE-O.F", True),
        ('bash -c "cat <<1E\n\\$(date)\n1E"', True),
        ("cat <<-EOF\n\t`date`\n\tEOF", True),
        ('echo "$(cat <<EOF\n`date`\nEOF\n)"', True),
        ("cat <<\\EOF\n$(date)\nEOF", False),
        ("cat <<'1E'\n$(date)\n1E", False),
        ("cat <<E'O'F\n$(date)\nEOF", False),
        ("cat <<1E\n$HOME\n1E", False),
        # 終わりの行が無い数字はビットシフト。その後の開きは探す
        ("echo $((1<<3))\necho $(date)", False),
        ("echo $((1<<3))\ncat <<EOF\n$(date)\nEOF", True),
    ],
)
def test_delimiter_words_the_shell_accepts(tmp_path, command, denied):
    reason = deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, command)))
    assert (reason is not None) is denied


@pytest.mark.parametrize(
    ("command", "option"),
    [
        ('gh issue create --body "a `id`"', "--body"),
        ('cd x && gh issue create --title "`--flag=<x>` を直す" --body-file b.md', "--title"),
        ('gh release create v1 --notes="`foo()`"', "--notes"),
        ('gh pr create -b "`a|b`"', "-b"),
        ('git -C x commit -am "`a.py` を直す"', "-am"),
        ('git commit -m"`a.py`"', "-m"),
        ("bash -c 'gh issue create --body \"`id`\"'", "--body"),
        ('url=$(gh issue create --body "`id`")', "--body"),
    ],
)
def test_backquotes_in_double_quoted_text_options_are_denied(tmp_path, command, option):
    reason = deny_reason(call_entry("claude", "PreToolUse", bash(tmp_path, command)))
    assert reason is not None
    assert f"（{option}）" in reason and "--body-file" in reason and "<<'EOF'" in reason


@pytest.mark.parametrize(
    "command",
    [
        'git commit -m "$(git rev-parse HEAD)"',
        "gh issue create --body 'a `id`'",
        'gh issue create --body "a \\`id\\`"',
        "git commit -m \"$(cat <<'EOF'\n`a.py` を直す (it's)\nEOF\n)\"",
        "gh issue create --body-file - <<'EOF'\n--body \"`id`\"\nEOF",
        'echo "`date`"',
        'python3 -m "`cat name`"',
        'gh pr create --body x --head "`git branch --show-current`"',
    ],
)
def test_other_substitutions_and_quoted_texts_pass(tmp_path, command):
    assert call_entry("claude", "PreToolUse", bash(tmp_path, command)) is None
