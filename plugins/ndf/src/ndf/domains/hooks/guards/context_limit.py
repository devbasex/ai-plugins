"""文脈の量の guard（SF12・#2595・#2789）。

会話の記録の末尾の最後の応答の文脈の量（token）が運用上限（`context_thresholds.lenient` の `limit`。`cwd` から見た設定の
`relay.context_limit`・`NDF_CONTEXT_LIMIT`・上限の設定の `context.limit`。#3995・#6247）以上なら、引継ぎに要る呼び出し（メインディレクトリの引継ぎ文書の Read・Write・Edit、
`params.pass_tools` とその 1 つだけを読み込む ToolSearch（#6376）、`params.pass_ndf` の `ndf` のコマンドだけのフォアグラウンド Bash）を除いて止める。
拒否の文は、先頭に利用者へ伝える 1 文（故障でなく会話の量の上限であること・いつ切り替わるか）と中継の下か外か（頭書きの
`wrapper` の値）を、続けて注入の上限で切られないよう `--cwd <メインディレクトリ>` での引継ぎ文書の確かめ方と終え方（どちらも
ndf-next のブロック。中継の下はラッパーが拾い、外は人が貼る）を、後に背景の監視の止め方を書き、今の文脈の量を入れない（#6349）。拒否は数えず、
案内へ下げずに止め続ける（表の `deny_key` が `none`。#3995 の決定 6）。

PostToolUse では、文脈の量が判断開始の値（`decide_from`）以上・運用上限未満なら、超えたことと役ごとの切りどころを
案内する（利用者の入力ごとに 1 度。数え手の `NOTICE_KEY`）。知らせ済みの入力と数え手が使えないときはリポジトリを探さず、
会話の記録も読まない。文脈の量と判定の対象かどうかは、同じ呼び出し（`tool_use_id`）・同じ `cwd` の PreToolUse が数え手の
`memo` に覚えた値を使い、読み直さない（#3995 の決定 3）。

上限の延長を出す中継の会話では、延長の回答が決まるまで運用上限を超えても止めず、延ばした会話では 2 つの値を延ばした量だけ
高く読む（状態のファイルは `ndf.domains.relay.context_extension`。#7141）。

計測のマーカー `under_relay` は判定したときだけ書く（判定しなかった行と中継の外を見分ける。#2789）。

サブエージェント（入力の `agent_id`）と、メインディレクトリに `.ndf` の無い会話は判定せず、会話の記録も読まない（#3995 の 3995:15）。
メインディレクトリは `maindir.main_dir_of` で git のディレクトリのファイルから求め、git のコマンドを起動しない。
"""

from __future__ import annotations

import os
import re
import shlex
import time
from pathlib import Path
from typing import Optional

from ndf import identity, values
from ndf.core import settings
from ndf.domains.hooks import strict_shell, tables
from ndf.domains.hooks.guards.shell import background_call
from ndf.domains.hooks.maindir import _repo_root, main_dir_of
from ndf.domains.hooks.transcript_tail import context_tokens
from ndf.domains.hooks.verdict import Verdict, advise, deny, passing
from ndf.domains.relay import context_extension
from ndf.domains.relay.context_thresholds import Thresholds, lenient
from ndf.domains.relay.signals import keys_known, relay_dir
from ndf.values import DQUOTE_ESCAPABLE

# 運用上限で通す Bash に許さない形: 変数の展開・コマンド置換（`$`・バッククォート）とプロセス置換
_SUBSTITUTION = re.compile(r"[$`]|[<>]\(")
# 引用の外で展開や別の構文になる字（チルダ・グロブ・ブレース・extglob の括弧）。運用上限で通す Bash の語に許さない
_UNQUOTED_SPECIAL = frozenset("~*?[{(")
# この guard の名前（`guards.json` の行）
_NAME = "context-limit"
# 判断開始の値を知らせた回数を数える数え手の `counts` のキー（利用者の入力ごとに数え直す）
NOTICE_KEY = "context-limit:notice"
EXTENDED_NOTICE_KEY = f"{NOTICE_KEY}:extended"
# PreToolUse が読んだ文脈の量を `tool_use_id` ごとに覚える数え手の `memo` のキー
MEMO_KEY = "context-limit:tokens"
# 同じ入力の中で覚えておく `tool_use_id` の数の上限（1 つの応答の並列の呼び出しの数より大きく取る）
MEMO_KEEP = 16
# ファイルへ書かないリダイレクト（演算子と先を空白でつないだ字面）: 記述子の複製（先が数字か -）と、/dev/null へ向ける形
_SAFE_REDIRECT = re.compile(r"[<>]& (?:-|[0-9]+)|&?>>? /dev/null")
# Bash が引用の外で語を区切る空白（字句の blank。ほかの Unicode の空白は語の一部になる）
_BLANKS = frozenset(" \t")
# 引用の外で語を区切る字（Bash のメタ文字）。strict の字句の読みと同じ値
_METACHARS = strict_shell.METACHARS


def _main(cwd: str) -> Optional[str]:
    """`cwd` を含むリポジトリのメインディレクトリの実パス。求められないか `.ndf` のディレクトリが無ければ None。"""
    root = _repo_root(Path(os.path.realpath(cwd)))
    main = main_dir_of(root) if root is not None else None
    return str(main) if main is not None and (main / identity.FIXED_WORDS["ndf_settings_dir"]).is_dir() else None


def _extension(ctx) -> dict:
    """この会話の上限の延長の状態（中継の外・延長を出さない中継では空。#7141）。"""
    return context_extension.of_session(ctx.env, ctx.session_id)


def _notice_key(ctx) -> str:
    """判断開始の値の知らせを数えるキー。延ばした会話は別に数え、延ばした値に達したらもう一度知らせる。"""
    return EXTENDED_NOTICE_KEY if _extension(ctx).get("status") == context_extension.EXTENDED else NOTICE_KEY


def thresholds_of(ctx) -> Thresholds:
    """`cwd` から見た設定の 2 つの値（上限を延ばした会話では延ばした値）。設定のファイルが読めなければ止めずに上限の設定の値で動く（出所の `unread`）。"""
    root = _repo_root(Path(os.path.realpath(ctx.cwd)))
    main = main_dir_of(root) if root is not None else None
    opened = settings.Settings(root, main, ctx.env) if main is not None else settings.Settings(None, None, ctx.env)
    return context_extension.applied(lenient(ctx.env, tables.policy_value, opened), _extension(ctx))


def _settings_notes(t: Thresholds) -> dict[str, object]:
    """計測に残すマーカー。設定のファイルが読めずに上限の設定の値で動いたときだけ理由を残す。"""
    return {"settings_unread": t.sources["unread"]} if "unread" in t.sources else {}


def in_handoff(path: str, cwd: str, handoff_dir: str) -> bool:
    """実際の読み書きの先（リンクと `..` を解いた先）が、`cwd` を含むリポジトリのメインディレクトリの引継ぎディレクトリの直下か。"""
    main = _main(cwd)
    if main is None:
        return False
    real = os.path.realpath(os.path.join(cwd, path))
    return os.path.dirname(real) == os.path.join(main, handoff_dir.strip("/")) and bool(os.path.basename(real))


def _split_cwd(words: list[str]) -> Optional[tuple[list[str], list[str]]]:
    """`--cwd <値>`・`--cwd=<値>` を除いた語と、`--cwd` の値の列。値の無い `--cwd` なら None。"""
    rest: list[str] = []
    values: list[str] = []
    it = iter(words)
    for word in it:
        if word == "--cwd":
            value = next(it, None)
            if value is None:
                return None
            values.append(value)
        elif word.startswith("--cwd="):
            values.append(word[len("--cwd=") :])
        else:
            rest.append(word)
    return rest, values


def _path_args(words: list[str], spec: dict) -> Optional[list[str]]:
    """`spec`（`pass_ndf` の 1 行）の引数だけなら、`in_handoff` で照らす値の列。ほかの語・数の違う位置引数なら None。"""
    positional: list[str] = []
    paths: list[str] = []
    it = iter(words)
    for word in it:
        name, eq, value = word.partition("=")
        if word in spec["flags"]:
            continue
        if name not in spec["options"]:
            if word.startswith("-"):
                return None
            positional.append(word)
            continue
        got = value if eq else next(it, None)
        if got is None:
            return None
        paths += [got] if name in spec["paths"] else []
    if len(positional) != spec["positional"]:
        return None
    return paths + (positional if "positional" in spec["paths"] else [])


def _ndf_args_pass(words: list[str], cwd: str, params: dict) -> bool:
    """`ndf` に続く語が通すコマンドの形で、`handoff check` が読み書きする先がメインディレクトリの引継ぎディレクトリの中か。

    パスは CLI（`records/cli.py` の `_root` と `_handoff`）と同じく、先頭のチルダを展開してから、相対なら `--cwd`
    （無ければ `cwd`）の実パスを含む worktree の根から解く。
    """
    split = _split_cwd(words)
    if split is None or len(split[1]) > 1:
        return False
    rest, values = split
    here = os.path.realpath(cwd)
    start = os.path.realpath(os.path.join(cwd, values[0])) if values else here
    main = _main(here)
    base = _repo_root(Path(start))
    if main is None or _main(start) != main or base is None:
        return False
    for name, spec in params["pass_ndf"].items():
        head = name.split()
        if rest[: len(head)] == head:
            paths = _path_args(rest[len(head) :], spec)
            return paths is not None and all(in_handoff(os.path.expanduser(p), str(base), params["handoff_dir"]) for p in paths)
    return False


def _static_word(text: str) -> Optional[str]:
    """語の字面（引用とエスケープを残したもの）を、Bash が渡す値に読み直す。展開・グロブを含み値が静的に決まらなければ None。"""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        piece, i = _static_piece(text, i)
        if piece is None:
            return None
        out.append(piece)
    return "".join(out)


def _static_piece(text: str, i: int) -> tuple[Optional[str], int]:
    """`i` から始まる 1 つの区切り（エスケープ・引用・1 字）の値と次の位置。値が静的に決まらなければ値は None。"""
    c = text[i]
    if c == "\\":
        return text[i + 1 : i + 2], i + 2
    if c == "'":
        end = text.find("'", i + 1)
        return (None, i) if end < 0 else (text[i + 1 : end], end + 1)
    if c == '"':
        return _double_quoted(text, i)
    if c in "$`" or c in _UNQUOTED_SPECIAL:
        return None, i
    return c, i + 1


def _double_quoted(text: str, start: int) -> tuple[Optional[str], int]:
    """`start` の二重引用の値と閉じた後の位置。展開を含むか閉じなければ値は None。"""
    out: list[str] = []
    i, n = start + 1, len(text)
    while i < n and text[i] != '"':
        if text[i] in "$`":
            return None, i
        if text[i] == "\\" and text[i + 1 : i + 2] in DQUOTE_ESCAPABLE:
            i += 1
        out.append(text[i])
        i += 1
    if i >= n:
        return None, i
    return "".join(out), i + 1


def _continuations_between_words(command: str) -> bool:
    """`command` の行の継続（`\\<改行>`）がどれも、Bash の引用・エスケープの規則で引数の間にあるか。

    引用の外で、直前の字がエスケープされていない空白かタブ（字句の blank）のときだけ引数の間とみなす。Bash は継続を消して
    前後を 1 語につなぐので、それ以外（語の途中・引用の中・行の先頭・演算子の後）は構文木の語の切れ目と合う保証が無く偽。
    コメントの中の字は継続にならないので読み飛ばす。引用が閉じなければ偽。`$`・バッククォートを含まないこと（呼び手が先に止める）を前提にする。
    """
    blank = False  # 直前の字が引用の外のエスケープされていない blank か
    start = True  # 次の字が語の先頭か（行の先頭か、直前の字が引用の外のエスケープされていないメタ文字）
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if c == "\\":
            continuation = command[i + 1 : i + 2] == "\n"
            if continuation and not blank:
                return False
            if not continuation:
                blank = start = False
            i += 2
            continue
        if c in "'\"":
            end = _closing_quote(command, i)
            if end is None:
                return False
            i, blank, start = end + 1, False, False
            continue
        if c == "#" and start:
            nl = command.find("\n", i)
            i = n if nl < 0 else nl
            continue
        blank, start = c in _BLANKS, c in _METACHARS
        i += 1
    return True


def _closing_quote(command: str, start: int) -> Optional[int]:
    """`start` の引用符を閉じる位置。引用の中の行の継続（語の途中）があるか、閉じなければ None。"""
    if command[start] == "'":
        end = command.find("'", start + 1)
        return None if end < 0 or "\\\n" in command[start:end] else end
    i = start + 1
    while i < len(command):
        c = command[i]
        if c == '"':
            return i
        if c == "\\":
            if command[i + 1 : i + 2] == "\n":
                return None
            i += 2 if command[i + 1 : i + 2] in DQUOTE_ESCAPABLE else 1
            continue
        i += 1
    return None


def _redirect_ok(r) -> bool:
    """ファイルへ書かないリダイレクト（記述子の複製か /dev/null）か。"""
    return not r.dynamic and _SAFE_REDIRECT.fullmatch(f"{r.op} {r.target}") is not None


def _command_ok(cmd, cwd: str, params: dict) -> bool:
    """背景でなく、語が Bash と同じ値に静的に決まり、先頭の語が `ndf`（ラッパーを持たない）の通すコマンドか。"""
    if any("\\\n" in w for w in cmd.source):  # 引用の中の行の継続（二重引用では Bash が外す）
        return False
    words = [_static_word(w) for w in cmd.source]
    if cmd.background or None in words or words[:1] != [identity.FIXED_WORDS["entrypoint"]]:
        return False
    return _ndf_args_pass([w for w in words[1:] if w is not None], cwd, params)


def params() -> dict:
    """この guard の `guards.json` の `params`。"""
    return next(g for g in tables.guards() if g["name"] == _NAME)["params"]


def handoff_bash(ctx, params: dict) -> bool:
    """`pass_ndf` のコマンドだけを前景で打つ Bash か（連結は単純なコマンドを 1 つずつ照らす）。

    Tool の背景起動（`run_in_background`）と、Bash の引用・エスケープの規則で引数の間と確かめられない行の継続（構文木の語の
    切れ目が Bash と違い得る）は止める。
    判定は `ctx.memo` に置く。
    """
    if _NAME not in ctx.memo:
        ctx.memo[_NAME] = _handoff_bash(ctx, params)
    return ctx.memo[_NAME]


def _handoff_bash(ctx, params: dict) -> bool:
    shell = ctx.shell
    if background_call(ctx.tool_input):
        return False
    if not shell.commands or shell.assignments or shell.heredocs or len(shell.waits) > len(shell.commands):
        return False
    if _SUBSTITUTION.search(ctx.command) or not _continuations_between_words(ctx.command):
        return False
    if not all(_redirect_ok(r) for r in shell.redirects):
        return False
    return all(_command_ok(c, ctx.cwd, params) for c in shell.commands)


def _passes(ctx, params: dict) -> bool:
    """運用上限以上でも通す呼び出し（引継ぎ文書の Read・Write・Edit、`pass_tools` とその読み込み、`pass_ndf` だけの Bash）か。"""
    if ctx.tool in ("Read", "Write", "Edit"):
        path = ctx.tool_input.get("file_path")
        return isinstance(path, str) and in_handoff(path, ctx.cwd, params["handoff_dir"])
    if ctx.tool in params["pass_tools"]:
        return True
    if ctx.tool == "ToolSearch":  # 遅延読み込みの Tool は、読み込めなければ通しても使えない（#6376）
        return ctx.tool_input.get("query") in [f"select:{name}" for name in params["pass_tools"]]
    return ctx.tool == "Bash" and handoff_bash(ctx, params)


def _reason(t: Thresholds, under_relay: bool, main: str, handoff_dir: str) -> str:
    """運用上限の拒否の文（利用者へ伝える 1 文・中継の下か外か・メインディレクトリ `main` の引継ぎ文書と確かめ方・終え方・
    背景の監視と Bash の止め方）。今の文脈の量は入れない。

    利用者へ伝える 1 文の後は、注入の上限で切られても検査のコマンドと終え方が残るよう、それらを先に置き、メインディレクトリは `--cwd` の 1 回だけ書く
    （文書はその根から解く相対パス。CLI と `_ndf_args_pass` は相対パスを `--cwd` の worktree の根から解く）。
    `--cwd` の値と文書は、空白を含んでも Bash の 1 引数になるよう引用する（引用の 2 字を見込み、中継の外で空白を含む 243 字の
    メインディレクトリでも全文が注入の上限に収まるよう詰める）。保存か検査が失敗したら理由を伝えてブロックを出さない
    （今回の引継ぎが渡らないままセグメントを終えない）。
    """
    when = "引継ぎを書くと自動で新しい会話へ切り替わる。中継の下" if under_relay else "引継ぎを書きブロックを新しい会話へ貼る。中継の外"
    wrapper = "ndf relay" if under_relay else "none"
    doc = shlex.quote(f"{handoff_dir.strip('/')}/<文書>.md")
    return (
        f"利用者へ先に伝える: 故障でなく会話の量が上限（{t.limit} token）に達した。{when}（頭書きの wrapper: {wrapper}）。"
        f"前景で ndf records --cwd {shlex.quote(main)} handoff check {doc} が通ったら ndf-next のブロックで終える。"
        "状態は ndf supervisor --status・ndf run --status で読むと書く。"
        "背景の待ち・Bash は TaskStop（読込は ToolSearch select:TaskStop）で止め、"
        "張り直す ndf supervisor --wait --after <番号> を書く。"
        "ndf run は止めない。サブエージェントは終わりを待つ。"
    )


def _notice(tokens: int, t: Thresholds) -> str:
    """判断開始の値を超えたことと、切りどころを書いた案内の文。"""
    return (
        f"文脈の量が判断開始の値（{t.decide_from} token）を超えた（今 {tokens} token。運用上限は {t.limit} token）。"
        "工程の途中の Tool は止めないので、次の切りどころで引継ぎ文書を書いて切り替える。"
        "切ってよいのは、打ったコマンドが終わり、待っている作業が無い時点である。"
        "オーガナイザーは ndf supervisor --wait の結果を報告し終えた時点か、待ちを TaskStop で止めた時点で切る"
        "（待ちは監視なので、張ったままでも切り替えは止まらない）。run・supervisor の状態は文書に写さない。"
        "運用上限に達すると、引継ぎに要る呼び出しのほかは止まる。"
        "TaskStop を読み込んでいなければ、今のうちに ToolSearch の select:TaskStop で読み込む。"
        "利用者に頼まれた起票も上限の前に済ませ、残れば引継ぎ文書に書く。"
    )


def _tool_use_id(ctx) -> Optional[str]:
    value = ctx.payload.get("tool_use_id")
    return value if isinstance(value, str) and value else None


def _cwd_digest(cwd: str) -> str:
    """覚えた値の `cwd` を照らすのに使うダイジェスト（作業ディレクトリのパスを状態ファイルへ平文で残さない）。"""
    return values.text_digest(cwd)


def _remember(ctx, svc, tokens: int) -> None:
    """この入力の後にまだ知らせていなければ、同じ呼び出しの PostToolUse のために文脈の量と `cwd` のダイジェストを覚える。"""
    item = _tool_use_id(ctx)
    if item is not None and svc.counter.data["counts"].get(_notice_key(ctx), 0) == 0:  # noqa: NDF502 ファイル: 知らせる前は 0 回
        svc.counter.remember(MEMO_KEY, item, {"tokens": tokens, "cwd": _cwd_digest(ctx.cwd)}, MEMO_KEEP)


def _remembered(ctx, svc) -> Optional[int]:
    """同じ呼び出し・同じ `cwd` の PreToolUse が覚えた文脈の量（取り出して消す）。無ければ None。

    `cwd` はダイジェストで照らす。同じ呼び出しの PreToolUse と PostToolUse の間に新しい応答（`usage`）は足されないので値は同じ。
    Tool の実行で判定の対象から外れることがある（サブディレクトリでの `git init` など）ので、対象の判定は知らせる直前に確かめ直す。
    """
    item = _tool_use_id(ctx)
    got = svc.counter.take(MEMO_KEY, item) if item is not None else None
    if got is None or got.get("cwd") != _cwd_digest(ctx.cwd) or not isinstance(got.get("tokens"), int):
        return None
    return got["tokens"]


def _noticed(ctx, svc) -> bool:
    """この入力の後に知らせ済みか、数え手が使えないなら真。"""
    return not svc.counter.usable or svc.counter.data["counts"].get(_notice_key(ctx), 0) > 0  # noqa: NDF502 ファイル: 知らせる前は 0 回


def _post(ctx, svc) -> Verdict | None:
    """PostToolUse: 判断開始の値以上・運用上限未満で、判定の対象なら、利用者の入力ごとに 1 度知らせる。

    知らせ済みか数え手が使えなければ、リポジトリを探さず会話の記録も読まずに終える。PreToolUse が覚えた値があれば
    会話の記録を読み直さず、リポジトリは知らせる直前にだけ探す。
    """
    if _noticed(ctx, svc):
        return None
    tokens = _remembered(ctx, svc)
    checked = tokens is None
    if checked:
        if _main(ctx.cwd) is None:
            return None
        tokens = context_tokens(ctx.transcript_tail)
        if tokens is None:
            return None
    t = thresholds_of(ctx)
    if not t.decide_from <= tokens < t.limit:
        return passing(context_tokens=tokens, **_settings_notes(t))
    if not checked and _main(ctx.cwd) is None:
        return None
    if svc.counter.bump(_notice_key(ctx)) == 1:
        return advise(_notice(tokens, t))
    return passing(context_tokens=tokens, **_settings_notes(t))


def check(ctx, svc) -> Verdict | None:
    if "agent_id" in ctx.payload:
        return None
    if ctx.event == "PostToolUse":
        return _post(ctx, svc)
    main = _main(ctx.cwd)
    if main is None:
        return None
    tokens = context_tokens(ctx.transcript_tail)
    if tokens is None:
        return None
    _remember(ctx, svc, tokens)
    t = thresholds_of(ctx)
    waiting = context_extension.passes_limit(_extension(ctx), tokens, time.time())
    if tokens < t.limit or waiting or _passes(ctx, svc.params):
        return passing(context_tokens=tokens, **_settings_notes(t))
    # コントラクトの誤りで名前を引けなければ、拒否は保ったまま中継の外の案内にする（#4126 の決定 3）
    under = keys_known() and relay_dir(ctx.env) is not None
    # 引継ぎの手順はほかの guard の拒否より先に従い、連結で末尾（wait の行の扱い）が切れないよう単独で出す
    reason = _reason(t, under, main, svc.params["handoff_dir"])
    return deny(reason, notes={"context_tokens": tokens, "under_relay": under, **_settings_notes(t)}, sole=True)
