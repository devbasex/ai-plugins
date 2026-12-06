"""止めた直の `gh pr merge` の打ち直しの案内（`strict` の guard の部品。#5133 の詳細設計「hook の案内」）。

表の上から順に照らし、GitHub CLI が何もしない呼び出しには解除もマージも勧めず、同じ PR を同じ条件でマージできると確かめられた
ときだけ `ndf ci merge` のコマンドを示す。案内には利用者が書いた値を写さない。標準ライブラリだけで書く。
"""

from __future__ import annotations

import re
import shlex
from typing import List, Optional, Tuple

from ndf import identity
from ndf.adapters import git_parse
from ndf.values import REQUIRE_METHOD_FLAG as REQUIRE_METHOD  # 選んだ方式を merge queue でも求める `ndf ci merge` のフラグ
from ndf.domains.hooks.strict_call import (
    _EMPTY_WORDS,
    _EXCLUSIVE_FLAGS,
    _KNOWN_FLAGS,
    _METHOD_FLAGS,
    _PFLAG_FALSE,
    _SHORT_ALIASES,
    MergeCall,
)

# `ndf ci merge` が扱うホスト
_GITHUB_HOST = git_parse.GITHUB_HOST
# 対象が PR の番号か github.com の PR の URL なら、その番号（ASCII の数字だけ。全角の数字は GitHub CLI がブランチ名として読む）
_PR_NUMBER = re.compile(r"(?:https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/pull/)?([0-9]+)")
# マージの方式の指定と、PR の画面のマージボタンでの名前（`_SHORT_ALIASES` の並び `-m`・`-s`・`-r` の順）
_SCREEN_METHODS = dict(zip(_SHORT_ALIASES.values(), ("Create a merge commit", "Squash and merge", "Rebase and merge")))
# シェルの展開なしに 1 つに決まる対象（番号・github.com の PR の URL・`<所有者>:<ブランチ>`・ブランチ名）とマージ先
_LITERAL_TARGET = re.compile(
    r"[0-9]+|https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/pull/[0-9]+|(?:[A-Za-z0-9._-]+:(?!/))?[A-Za-z0-9._/][A-Za-z0-9._/-]*"
)
_LITERAL_REPO = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
# 別のホストの、シェルの展開なしに 1 つに決まる PR の URL とホスト
_LITERAL_URL = re.compile(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/pull/[0-9]+")
_LITERAL_HOST = re.compile(r"[A-Za-z0-9.-]+(?::[0-9]+)?")
# 指定を確かめる手順として案内するヘルプ。無い指定を含む呼び出しの直し方として、マージの呼び出しの形をとらないヘルプを示す
_HELP_COMMAND = "gh help pr merge"


def _match_head_not_full_sha(call: MergeCall) -> bool:
    """`--match-head-commit` があり、その値が完全な SHA（40 桁。大文字も許す）でなければ True。"""
    return call.match_head is not None and not git_parse.FULL_SHA.fullmatch(call.match_head.lower())


def _target_host(call: MergeCall, gh_host: Optional[str]) -> Optional[str]:
    """マージ先を明示した呼び出しのマージ先のホスト（小文字）。決められなければ None。

    PR の URL・`-R`・`GH_REPO` に書いたホスト、無ければ環境変数 `GH_HOST` で決める。どちらも無ければ決めない。GitHub CLI は
    ホストを省いた `-R`・`GH_REPO` を既定のホストで解決し、既定のホストは設定に登録したホストが 1 件ならそのホストになる
    （github.com とは限らない）。hook はその設定のファイル（資格情報も入る `hosts.yml`）を読まず、作業ディレクトリのリモートの
    ホストでも補わない。
    """
    return call.host or gh_host


def _guide_host(call: MergeCall, gh_host: Optional[str], remote_host: Optional[str]) -> Optional[str]:
    """コマンドを示さない理由に使うホスト。URL・`-R`・`GH_REPO` のホスト・`GH_HOST`・リモートのホストのうち、最初の github.com でない
    もの（#5133 の設計の決定 2 の表の、github.com だと確かめられない条件）。github.com 以外のホストが一つも見つからない場合は、
    マージ先を明示していればマージ先のホスト（`_target_host`。決められなければ None）、明示していなければ None を返す。

    この値は抑止の根拠にだけ使い、画面や代わりの手順の操作先には使わない（`GH_HOST` は PR の URL のホストより弱い。操作先は
    `call.host`、つまり URL・`-R`・`GH_REPO` に書いたホストだけ）。"""
    known = [host for host in (call.host, gh_host, remote_host) if host]
    return next((host for host in known if host != _GITHUB_HOST), _target_host(call, gh_host) if call.repo else None)


def _shown_repo(repo: str) -> str:
    """拒否理由に出すマージ先。形を確かめた `<所有者>/<リポジトリ>` だけを出し、ほかの値は写さない（資格情報が混ざりうる）。"""
    return repo if _LITERAL_REPO.fullmatch(repo) else "（形を確かめられない値）"


def _shown_host(host: str) -> str:
    """拒否理由に出すホスト。形を確かめたホスト名だけを出し、ほかの値は写さない。"""
    return host if _LITERAL_HOST.fullmatch(host) else "（形を確かめられないホスト）"


def _shown_flags(items: Tuple[str, ...]) -> str:
    """拒否理由に出す指定の名前。形を確かめた名前（偽の値 `=false` などは添える）だけを出し、ほかは数だけを出す。"""
    shown: List[str] = []
    for item in items:
        name, _, value = item.partition("=")
        if name in _KNOWN_FLAGS and (not value or value in _PFLAG_FALSE):
            shown.append(item)
    hidden = len(items) - len(shown)
    return "・".join([*shown, *([f"名前を示せない指定 {hidden} 個"] if hidden else [])])


def _guide(call: MergeCall, repo: Optional[str], host: Optional[str], undecided: bool = False) -> str:
    """止めた呼び出しの打ち直しの案内。表の上から順に照らし、最初に当たった行の文を返す（#5133 の詳細設計「hook の案内」）。

    コマンドを示すのは、元の呼び出しと同じ PR を同じ条件でマージできると確かめられるときだけ。`host` は `_guide_host` の値
    （github.com でないホストがあればそのホスト）で、コマンドを示さない理由にだけ使う。画面や代わりの手順で示す操作先は、
    URL・`-R`・`GH_REPO` に書いたホスト（`call.host`）だけにする。案内には利用者が書いた値を写さず、形を確かめたホスト名・所有者名・リポジトリ名・
    番号と指定の名前だけを出す。`undecided` は、マージ先を明示したのにホストを決められない（`_target_host` が None）こと。
    """
    return _host_refusal(call, host, undecided) or _call_refusal(call, repo) or _command_guide(call)


def _host_refusal(call: MergeCall, host: Optional[str], undecided: bool = False) -> Optional[str]:
    """GitHub CLI が何もしない呼び出しと、操作か接続先のために `ndf ci merge` を示せない呼び出しの案内。無ければ None。

    先に `_argument_refusal`（引数の誤り）を照らし、何もしない呼び出しには解除もマージも勧めない。次に、マージ先を
    明示したのにホストを決められない呼び出し（`undecided`）に、ホストを補う形を求める。自動マージの解除の画面も、どのホストの
    PR かを決めてから案内する。最後に自動マージの解除と、github.com でない接続先を見る。
    """
    refusal = _argument_refusal(call)
    if refusal:
        return refusal
    if undecided:
        return _undecided_host_way(call)
    if [name for name in _EXCLUSIVE_FLAGS if name in call.unsupported] == ["--disable-auto"]:
        if call.body_file or call.body_file_unsure:
            # GitHub CLI は解除の前に本文のファイルを読み、読めなければ何もしない。hook は読めるか（展開する値なら読むか）を確かめない
            return (
                " 元の呼び出しは自動マージの解除（--disable-auto）だが、GitHub CLI は解除の前に -F・--body-file のファイルを読み、"
                "読めなければ何もしない。hook はそのファイルを読めるかを確かめないので、解除の手順は示さない。"
                "解除には本文は要らないので、-F・--body-file を外して打ち直す。"
            )
        where = f"マージ先 {_shown_host(call.host)} の" if call.host else "マージ先のホストの"
        return (
            " 元の呼び出しは自動マージの解除（--disable-auto）で、マージではない。`ndf ci merge` では解除できない。"
            f"マージはせず、{where} Pull Request の画面で自動マージを解除する（Disable auto-merge）。"
        )
    if host is not None and host != _GITHUB_HOST:
        return (
            " `ndf ci merge` は github.com の Pull Request だけを扱う。マージ先のホスト（PR の URL・-R・GH_REPO・GH_HOST・"
            f"作業ディレクトリのリモート）に {_shown_host(host)} がある。" + _other_host_way(call)
        )
    return None


def _argument_refusal(call: MergeCall) -> Optional[str]:
    """GitHub CLI が引数の誤りで終える呼び出しの案内。無ければ None。

    GitHub CLI と同じ順に照らす。指定の読み取り（pflag。無い指定・値の欠落・読めない値）、位置引数の数（cobra の `Args`）、
    `--repo` と対象の組み合わせ・方式の重複・同時に受けない指定・本文の指定の重複（`gh pr merge` の RunE）。ヘルプを表示するだけの
    呼び出し（cobra は引数の検査の前に表示して終える）は、`_judge` が止めずに通すのでここには来ない。
    """
    if call.unknown:
        return (
            f" 元の呼び出しには、gh pr merge に無い指定が {call.unknown} 個ある。GitHub CLI は無い指定を見つけた時点で引数の誤りで"
            f"終わり、何もしない。指定の名前と綴りを {_HELP_COMMAND} で確かめ、引数を見直してから打ち直す。"
        )
    if call.missing:
        return (
            f" 元の呼び出しの {_shown_flags(call.missing)} に値が無い。GitHub CLI は値の無い指定を引数の誤りとして終わり、何もしない。"
            "値を書いて打ち直す。"
        )
    if call.invalid:
        return (
            f" 元の呼び出しの {_shown_flags(call.invalid)} の値は、GitHub CLI が真偽値として読めない値で、元の呼び出しは引数の誤りで"
            "終わり、何もしない。値を直してから打ち直す。"
        )
    if call.unexpanded:
        return (
            f" 元の呼び出しの {_shown_flags(call.unexpanded)} の値は、シェルが展開するので、hook は GitHub CLI が受け取る値を確かめられない。"
            "その指定を、値を付けない形（真のとき）か、外した形（偽のとき）で書いて打ち直す。"
        )
    return _count_refusal(call)


def _count_refusal(call: MergeCall) -> Optional[str]:
    """位置引数の数と、`gh pr merge` が 1 つしか受けない指定の誤り（`_argument_refusal` の後半）。無ければ None。"""
    if call.extra:
        return (
            f" 対象の後ろに引数が {len(call.extra)} 個残っている。GitHub CLI は対象を 1 つしか受けず、2 つ以上なら引数の誤りで"
            "終わり、何もしない。展開される値なら展開後の数を確かめられない。Pull Request の番号か URL を 1 つだけ書いて打ち直す。"
        )
    if call.repo_flag and call.target is None:
        return (
            " 対象を省いた呼び出しに -R・--repo を付けると、GitHub CLI は引数の誤りで終わり、何もしない。"
            "Pull Request の番号か URL を付けて打ち直す。"
        )
    methods = [name for name in sorted(_METHOD_FLAGS) if name in call.unsupported]
    if len(methods) > 1:
        return (
            f" GitHub CLI は {'・'.join(sorted(_METHOD_FLAGS))} を 1 つしか受けず、元の呼び出し（{'・'.join(methods)}）は引数の誤りで"
            "終わり、何もしない。方式を 1 つに決めてから打ち直す。"
        )
    exclusive = [name for name in _EXCLUSIVE_FLAGS if name in call.unsupported]
    if len(exclusive) > 1:
        return (
            f" GitHub CLI は {'・'.join(_EXCLUSIVE_FLAGS)} を 1 つしか受けず、元の呼び出し（{'・'.join(exclusive)}）は引数の誤りで"
            "終わり、何もしない。どの操作をするかを決めてから打ち直す。"
        )
    if call.body_text and call.body_file:
        return (
            " GitHub CLI は本文の指定（-b・--body と -F・--body-file）を 1 つしか受けず、元の呼び出しは引数の誤りで終わり、何もしない。"
            "どちらかを外して打ち直す。"
        )
    if call.body_text and call.body_file_unsure:
        return (
            " -F・--body-file の値はシェルが展開するので、hook は展開後に空かを確かめられない。空でなければ GitHub CLI は"
            " -b・--body との併記を引数の誤りとして拒み、空ならファイルの指定なしとして受け付ける。"
            "-F・--body-file の値を確かめ、空でないなら本文の指定を 1 つにし、空なら -F・--body-file を外して打ち直す。"
        )
    return None


def _omits_target(call: MergeCall) -> bool:
    """対象を省いたか、空の対象（`""`）を書いたか。GitHub CLI はどちらも作業中のブランチの追跡先の PR を対象にする。"""
    return call.target is None or call.target in _EMPTY_WORDS


def _undecided_host_way(call: MergeCall) -> str:
    """マージ先を明示したのにホストを決められない呼び出しに、ホストを補う形を求める。

    PR の URL のほか、`-R` にホストを足して元の対象（番号・ブランチ名）のまま打ち直す形も示す（ブランチ名で指定した利用者に、
    PR の URL を調べる手順を増やさない）。所有者名・リポジトリ名は、形を確かめた値だけを出す。
    """
    repo = call.repo if call.repo and _LITERAL_REPO.fullmatch(call.repo) else "<所有者>/<リポジトリ>"
    # GitHub CLI は空でない `-R` に対象を求めるので、対象を省いた呼び出しには、ホストと対象を一度に補う形を示す。省いた対象
    # （空の対象を含む）は作業中のブランチの追跡先の PR で、ブランチ名とは別の検索になるので、ブランチ名でなく番号か URL を求める
    target = (
        "元の呼び出しが対象にする Pull Request（作業中のブランチの追跡先）を確かめ、その番号を付けて"
        if _omits_target(call)
        else "元の対象（番号かブランチ名）のまま"
    )
    return (
        " マージ先のホストが -R・GH_REPO・GH_HOST に無い。GitHub CLI はホストを設定から選ぶ（登録したホストが 1 件ならそのホスト）ので、"
        "どのホストの Pull Request か確かめられない。hook は資格情報の入る GitHub CLI の設定のファイルを読まない。"
        "ホストを含む Pull Request の URL（https://<ホスト>/<所有者>/<リポジトリ>/pull/<番号>）を書くか、"
        f"`-R <ホスト>/{repo}` のように -R にホストを足し、{target}打ち直す。"
    )


def _other_host_way(call: MergeCall) -> str:
    """別のホストの PR をマージする手順の案内。対象・操作先のホスト・元の操作が確定したときだけ、代わりの手順を示す。

    操作先のホストは URL・`-R`・`GH_REPO` に書いたホスト（`call.host`）だけにする。`GH_HOST` やリモートのホストは、抑止の根拠には
    なっても、GitHub CLI が PR の URL のホストを優先するので、操作先とは限らない。画面のマージは元の方式を選べるときだけ勧める。

    別のホストでは、完全な SHA かを先に照らし、その後に引き継げない指定、対象とマージ先を照らす。`--match-head-commit` が
    あれば、head の一致の条件を保てる手順だけを示す。GitHub CLI はマージ先が merge queue を必須にしていればキューに入れるが、
    hook はその設定を確かめられないので、REST API の直接のマージは、キューが必須でないと確かめたときの手順としてだけ示す。
    """
    if _match_head_not_full_sha(call):
        return (
            "--match-head-commit の値は完全な SHA（40 桁）ではなく、元の呼び出しは head と一致せずマージされない。"
            "確かめたコミットの完全な SHA（40 桁）を --match-head-commit に書いて打ち直す。"
        )
    if call.unsupported:
        return (
            f"元の呼び出しの指定（{_shown_flags(call.unsupported)}）のため、直接のマージと同じ操作だと確かめられず、代わりの手順は"
            "示さない。マージするなら、これらの指定を外して打ち直す。"
        )
    if _omits_target(call):
        return "対象を省いた（空の対象を含む）呼び出しは、作業中のブランチの設定が追跡する Pull Request を対象にする。Pull Request の URL を補って打ち直す。"
    target_fixed = _LITERAL_TARGET.fullmatch(call.target) or _LITERAL_URL.fullmatch(call.target)
    if not (target_fixed and call.repo and _LITERAL_REPO.fullmatch(call.repo)):
        return (
            "対象かマージ先に、変数・ブレース・ワイルドカードなどシェルが展開しうる記号か、案内で扱えない文字・形がある。"
            "Pull Request の URL を、それらを使わずに書いて打ち直す。"
        )
    host = call.host
    if host is None or not _LITERAL_HOST.fullmatch(host):
        return (
            "マージ先のホストを PR の URL・-R・GH_REPO で確かめられず、どのホストの Pull Request を操作するかを示せない。"
            "ホストを含む Pull Request の URL を書いて打ち直す。"
        )
    if host == _GITHUB_HOST:
        return _github_handoff(call)
    if call.match_head is None:
        return _screen_merge_way(call, host)
    method = f"merge_method に {call.method}" if call.method else "merge_method に選んだ方式（元の呼び出しは方式を選んでいない）"
    return (
        f"元の呼び出しは、PR の head が {call.match_head} と一致するときだけマージする。画面のマージボタンはこの条件を確かめないので使わない。"
        "マージ先のブランチが merge queue を必須にしていると、GitHub CLI は直接マージせずにキューへ入れ、方式もキューの設定に従う。"
        "hook はその設定を確かめられないので、REST API の直接のマージを元の呼び出しと同じ操作としては示さない。"
        f"マージ先のブランチの設定で merge queue が必須でないと確かめたときだけ、承認を得たうえで、{host} の REST API の Pull Request のマージに、"
        f"sha に {call.match_head}、{method} を渡してマージする。必須なら、承認を得た手順でキューへ入れる。"
    )


def _github_handoff(call: MergeCall) -> str:
    """操作先が github.com と確定した呼び出しを、元のマージ先・対象・方式・SHA を引き継いで NDF のマージの手順へ戻す。

    github.com の PR は工程の PR でありうるので、画面や API のマージは勧めない（r8-1）。`ndf ci merge` は `--repo` で対象を決め、
    github.com へ接続するので、`GH_HOST` の解除や作業ディレクトリの移動は求めない（r11-3）。`GH_HOST` かリモートが別のホストを
    指すので実行用のコマンドは示さないが、引き継ぐ値は指定ごとに示す（r11-1）。呼ぶ前に、指定・対象・マージ先・SHA の形は確かめてある。
    """
    if call.repo is None or call.target is None:
        raise ValueError("マージ先と対象のある呼び出しだけを案内する")
    number = _PR_NUMBER.fullmatch(call.target)
    if number:
        target = f"--pr {shlex.quote(number.group(1))}"
    elif ":" in call.target:
        target = "--pr に Pull Request の番号（元の対象は <所有者>:<ブランチ> の形なので、番号を確かめて付ける）"
    else:
        target = f"--pr-head {shlex.quote(call.target)}"
    values = [f"--repo {shlex.quote(call.repo)}", target]
    if call.match_head is not None:
        values.append(f"--match-head-commit {shlex.quote(call.match_head)}")
    values.append(
        f"{REQUIRE_METHOD} --method {shlex.quote(call.method)}"
        if call.method
        else f"{REQUIRE_METHOD} --method に選んだ方式（merge・squash・rebase。元の呼び出しは方式を選んでいないので、選んでから実行する）"
    )
    return (
        f"Pull Request は {_GITHUB_HOST} にあるが、GH_HOST か作業ディレクトリのリモートが別のホストを指す。"
        "画面や API でマージせず、NDF のマージの手順（`ndf ci merge`。工程の PR なら承認を求める）で、元の呼び出しの指定を"
        f"次のとおり引き継いで打つ: {'、'.join(values)}。"
    )


def _screen_merge_way(call: MergeCall, host: str) -> str:
    """`--match-head-commit` の無い別のホストの呼び出しに、画面でのマージを、元の方式を引き継いで案内する。"""
    where = f"マージ先 {host} の Pull Request の画面"
    if call.method is None:
        return (
            "元の呼び出しはマージの方式（merge・squash・rebase）を選んでいない。方式を決めてから、"
            f"{where}でその方式を選ぶか、承認を得た手順でその方式でマージする。"
        )
    label = _SCREEN_METHODS[f"--{call.method}"]
    return (
        f"{where}で、元の呼び出しと同じ方式（--{call.method}。画面では {label}）を選んでマージするか、承認を得た手順で同じ方式で"
        "マージする。その方式を選べない（リポジトリの設定で許可されていない）なら、ほかの方式ではマージしない。"
    )


def _call_refusal(call: MergeCall, repo: Optional[str]) -> Optional[str]:
    """元の呼び出しの指定を同じ条件で引き継げないときの案内（コマンドを示さない）。引き継げれば None。"""
    if call.unsupported:
        return (
            f" 元の呼び出しの指定（{_shown_flags(call.unsupported)}）は `ndf ci merge` で表せず、同じ条件でマージできない。"
            "マージするなら、これらの指定を外して打ち直す。"
        )
    if _match_head_not_full_sha(call):
        return (
            " --match-head-commit の値は完全な SHA（40 桁）ではなく、`ndf ci merge` へそのまま引き継ぐと条件が変わる。"
            "確かめたコミットの完全な SHA（40 桁）を --match-head-commit に書いて打ち直す。"
        )
    if (not _omits_target(call) and not _LITERAL_TARGET.fullmatch(call.target)) or (repo and not _LITERAL_REPO.fullmatch(repo)):
        return (
            " 対象かマージ先に、変数・ブレース・ワイルドカードなどシェルが展開しうる記号か、案内で扱えない文字・形がある。"
            "そのまま引き継げないので、Pull Request の番号か URL を、それらを使わずに書いて打ち直す。"
        )
    if _omits_target(call):
        return (
            " 対象を省いた（空の対象を含む）呼び出しは、作業中のブランチの設定が追跡する Pull Request を対象にし、ブランチ名からは決められない。"
            "Pull Request の番号か URL を補って打ち直す。"
        )
    if not call.repo:
        return (
            " マージ先を書いていないので、同じ Pull Request を指すと確かめられない。Pull Request の URL か、"
            "`-R <ホスト>/<所有者>/<リポジトリ>` と番号（またはブランチ名）を付けて打ち直す。"
        )
    if ":" in call.target and not _PR_NUMBER.fullmatch(call.target):
        return " 対象が <所有者>:<ブランチ> の形なので、Pull Request の番号か URL を付けて打ち直す。"
    return None


def _command_guide(call: MergeCall) -> str:
    """マージ先・対象・方式・`--match-head-commit` を引き継いだ `ndf ci merge` の案内（`_call_refusal` が None のときだけ呼ぶ）。"""
    if call.repo is None or call.target is None:
        raise ValueError("マージ先と対象のある呼び出しだけを案内する")
    # 番号は、対象の全体が番号か PR の URL のときだけ取り出す（`fix/pull/5085` はブランチ名）
    number = _PR_NUMBER.fullmatch(call.target)
    target = ["--pr", number.group(1)] if number else ["--pr-head", call.target]
    command = [identity.FIXED_WORDS["entrypoint"], "ci", "merge", "--repo", call.repo, *target]
    if call.match_head is not None:
        command += ["--match-head-commit", call.match_head]
    # 選んだ方式は、merge queue でもその方式でのマージを求める（キューの方式が違えば入れずに止める）
    command.append(REQUIRE_METHOD)
    if call.method is None:
        return (
            " マージの方式がまだ選ばれていない。選んだ方式（merge・squash・rebase）を末尾の --method の後ろに足して打つ"
            f"（書式: `{_command_text_of(command)} --method`）。"
        )
    return f" 次のコマンドで打つ: `{_command_text_of(command)} --method {shlex.quote(call.method)}`"


def _command_text_of(words: List[str]) -> str:
    """`ndf ci merge` の語を、シェルの引数 1 つずつに引用してつないだコマンド。"""
    return " ".join(shlex.quote(word) for word in words)
