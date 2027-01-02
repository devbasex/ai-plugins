"""反映が必要なパス（設定 `verify.arrival` の `deploy_paths`）に、変えたファイルが当たるかの判定（#7659）。

glob は、CodePipeline のトリガーの条件（`filePaths`）と同じ意味で読む。決まりは
https://docs.aws.amazon.com/codepipeline/latest/userguide/syntax-glob.html にある。git の `:(glob)`
（`release.record_decide.glob_matches`）は `{a,b}` を持たず、`**.js` の `**` が `/` を越えないので使わない。

`**/` が 0 階層にも当たるかは、その文書に無い。届いたと早まらず環境の応答で決めるよう、当たるとする。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from ndf.core.settings import SettingsError

# glob の区切り: `**/`・`**`・`\` と次の 1 文字・`[ ]` の組・ほかの 1 文字
_TOKENS = re.compile(r"(?<![^/{,])\*\*/|\*\*|\\.|\[!?[^\]]+\]|.", re.DOTALL)
# `{ }` の中でも外でも、そのまま正規表現に置き換わる区切り
_EVERYWHERE = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]", "{": "(?:"}


def _one_of(token: str) -> str:
    """`[abc]`・`[a-c]`・`[!a-c]` の正規表現。`/` には当てない。"""
    negated = token.startswith("[!")
    chars = "".join(c if c == "-" else re.escape(c) for c in token[2 if negated else 1 : -1])
    return f"(?!/)[{'^' if negated else ''}{chars}]"


def _regex(glob: str) -> str:
    out, in_group = [], False
    for token in _TOKENS.findall(glob):
        if token in _EVERYWHERE:
            out.append(_EVERYWHERE[token])
        elif in_group and token in ",}":  # `{ }` の中でだけ意味を持つ
            out.append("|" if token == "," else ")")
        elif token in "[\\":  # 組にならない `[` と `\` は、正規表現の誤りにする
            out.append(token)
        elif token[0] == "[":
            out.append(_one_of(token))
        else:
            out.append(re.escape(token[-1]))  # `\` と次の 1 文字は、その文字そのもの
        in_group = token == "{" or (in_group and token != "}")
    return "".join(out)


def _compiled(glob: str) -> re.Pattern[str]:
    """`glob` の正規表現。閉じない括弧などで読めなければ `SettingsError`。"""
    try:
        return re.compile(_regex(glob), re.DOTALL)
    except re.error as exc:
        raise SettingsError(f"verify.arrival の deploy_paths の glob を読めない: {glob}（{exc}）") from exc


def any_deployed(files: Iterable[str], globs: Sequence[str]) -> bool:
    """変えたファイル `files`（リポジトリの根からのパス）のどれかが、反映が必要なパス `globs` のどれかに当たるか。"""
    patterns = [_compiled(g) for g in globs]
    return any(p.fullmatch(f) for f in files for p in patterns)
