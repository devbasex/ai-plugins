"""既定の起動の値: 設定（`workflow.launch.review`・`workflow.launch.refactor`）が無いときの `{{review}}`・`{{refactor}}`。

打つ時点に PR の番号や差分のファイルを読むシェルの本文と、起動の並びを組む関数を持つ。テンプレートを読まない。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NamedTuple, Optional

from ndf import identity

# 最終ゲートの確かめ先を手元のテストにする引数（#4566）
LOCAL_TEST_FLAG = "--local-test"

# 前のバージョン（#4716 より前）の既定の `{{review}}` の台本。ブランチの PR の番号を `gh pr view` で読んで `--pr` に足していた。
# マージ済みの PR も返すため置き換えた。前のバージョンが `values.json` に保存した起動を見分ける目印にだけ使い、起動しない
LEGACY_REVIEW_WITH_PR = 'n=$(gh pr view "$0" --json number --jq .number) && [ -n "$n" ] || exit 1; exec "$@" --pr "$n"'
# design-pr-review の既定の `{{review}}`: `$0` は決まった PR の番号（`design_pr`。ブランチ名で探すと対象が変わりうる）。その URL を
# `gh` で 1 回読み、リポジトリと番号を組で渡す。github.com でない URL は、同じ名前の別の PR に置き換えず止める
REVIEW_WITH_PR_URL = """u=$(gh pr view "$0" --json url --jq .url) && [ -n "$u" ] || exit 1
p=${u#https://github.com/}; r=${p%/pull/*}; n=${p##*/pull/}; ok=1
case $u in https://github.com/*/pull/*) ;; *) ok=;; esac
case $r in */*/*) ok=;; ?*/?*) ;; *) ok=;; esac
case $n in ''|*[!0-9]*) ok=;; esac
[ -z "$ok" ] || exec "$@" --repo "$r" --pr "$n"
printf '{"status": "stopped", "cause": {"kind": "precondition"}, "summary": "設計 PR #%s の URL が github.com の PR でない"}\\n' "$0"
exit 3
"""
# 実装のテンプレートの既定の `{{review}}`: ブランチから引き直さず、`pr` のステップが保存した番号（`$0` のファイル）を読む
# （#4369。同じブランチから別のマージ先へ出した PR をレビューしない）
PR_NUMBER_FILE = "{state_dir}/pr-number"
REVIEW_WITH_SAVED_PR = 'n=$(cat "$0") && [ -n "$n" ] || exit 1; exec "$@" --pr "$n"'
# 単位の経路の `{{review}}`（#4369 の決定 6・14）: `$0` がリポジトリ、`$1` が保存先、残りがレビューの起動とステップが後ろに
# 足す引数。保存した番号の PR を `--repo`・`--pr` で渡し、レビューが読んだ PR（`reviewed-pr`）が違うか無ければ、
# `--reviewed-out` のファイルを消して止める。終了コード 0 と 6（incomplete）のほかは、起動の理由を残してそのまま返す。
# 6 で `--reviewed-out` が書かれていない起動（延長ラウンドが残らないなど、どのラウンドも読んでいない）は、確かめる PR が
# 無いので 6 のまま返し、プランが incomplete として CI まで進める（#4850 の決定 4）
UNIT_REVIEW = """d=$1; shift
n=$(cat "$d/pr-number") && [ -n "$n" ] || exit 2
rm -f "$d/reviewed-pr" || exit 2
out= prev=
for a in "$@"; do [ "$prev" != --reviewed-out ] || out=$a; prev=$a; done
"$@" --repo "$0" --pr "$n" --stop-on-hold --reviewed-pr-out "$d/reviewed-pr"
c=$?
case $c in
  0|6)
    [ "$(cat "$d/reviewed-pr" 2>/dev/null)" != "$0#$n" ] || exit "$c"
    [ "$c" != 6 ] || [ -z "$out" ] || [ -s "$out" ] || exit 6
    [ -z "$out" ] || rm -f "$out"
    printf '{"status": "stopped", "cause": {"kind": "precondition"}, "summary": "レビューが読んだ PR が %s#%s でないか、記録が無い"}\\n' "$0" "$n"
    exit 3;;
esac
[ -z "$out" ] || rm -f "$out"
exit "$c"
"""
# 設定（`workflow.launch.refactor`）が無いときの `{{refactor}}`（#3908 の決定 7・#4716）: 起点（`$0`）からの差分のファイルを打つ
# 時点に読み、`--scope` に足して `ndf refactor run`（`$1` が `ndf` の実行ファイル）を打つ。差分は前の工程（実装の push）が
# 終わるまで決まらない。PR は `ndf refactor run` が `--pr-base` で選ぶ（台本の中で引かない）。差分を読めない・差分が空なら、
# 打たずに停止の結果 JSON を出す。差分を読めないか（起点が無いなど）は `git diff` 自身の終了コードで見て、空の差分と分ける
# （#3908 の r2-5）。macOS 標準の Bash 3.2 でも動くよう `mapfile`・`wait $!`（プロセス置換の終了コード）を使わない（#3908 の r2-1）。
# NUL 区切りのパスをプロセス置換から `read -d ''` で 1 つずつ読み、パスの後ろに空の区切り（パスは空にならない）と
# `git diff` の終了コードを流して受け取る。配列を使うので包みは `sh` でなく `bash` で打つ。先頭がハイフンのパスを
# オプションと取り違えないよう、パスには `./` を前置して渡す（`ndf refactor run` がリポジトリ相対へ戻す。#3908 の r2-4）
REFACTOR_WITH_SCOPE = """ref=$0
files=() rc=1 end=
while IFS= read -r -d '' f; do
  if [ -n "$end" ]; then rc=$f
  elif [ -z "$f" ]; then end=1
  else files+=("./$f"); fi
done < <(git diff --name-only -z --diff-filter=d "$ref...HEAD" --; printf '\\0%s\\0' "$?")
if [ "$rc" != 0 ]; then
  exec "$1" contracts emit --tool refactor --status stopped \\
    --summary "起点 $ref からの差分を作業場所で読めない（取得し直してから実行し直す）" --cause precondition "git diff が失敗"
fi
if [ "${#files[@]}" -eq 0 ]; then
  exec "$1" contracts emit --tool refactor --status stopped \\
    --summary "起点 $ref からの差分のファイルが無い" --cause precondition "差分が空"
fi
exec "$@" --scope "${files[@]}"
"""
# 前のバージョン（#4716 より前）の既定の `{{refactor}}` の台本（`$0` がブランチ、`$1` が起点）。ブランチの PR の番号を
# `gh pr view` で読んで `--pr` に足していた。前のバージョンが保存した起動を見分ける目印にだけ使い、起動しない
LEGACY_REFACTOR_WITH_PR = """ref=$1; shift
err=$(mktemp); n=$(gh pr view "$0" --json number --jq .number 2>"$err"); got=$?; msg=$(cat "$err"); rm -f "$err"
if [ "$got" != 0 ] || [ -z "$n" ]; then
  exec "$1" contracts emit --tool refactor --status stopped \\
    --summary "ブランチ $0 の PR が無い（工程「実装」の PR を作ってから打ち直す）" --cause precondition "gh: $msg"
fi
files=() rc=1 end=
while IFS= read -r -d '' f; do
  if [ -n "$end" ]; then rc=$f
  elif [ -z "$f" ]; then end=1
  else files+=("./$f"); fi
done < <(git diff --name-only -z --diff-filter=d "$ref...HEAD" --; printf '\\0%s\\0' "$?")
if [ "$rc" != 0 ]; then
  exec "$1" contracts emit --tool refactor --status stopped \\
    --summary "起点 $ref からの差分を作業場所で読めない（取得し直してから打ち直す）" --cause precondition "git diff が失敗"
fi
if [ "${#files[@]}" -eq 0 ]; then
  exec "$1" contracts emit --tool refactor --status stopped \\
    --summary "起点 $ref からの差分のファイルが無い" --cause precondition "差分が空"
fi
exec "$@" --pr "$n" --scope "${files[@]}"
"""


class LegacyLaunch(NamedTuple):
    """前のバージョンの既定のレビューの起動から引き継ぐ、ブランチと区分の名前（無ければ None）。"""

    branch: str
    pool: Optional[str]


def _is_argv(value: Any) -> bool:
    """値が文字列の並びか。"""
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def legacy_review(template_name: str, value: Any, pool_flag: str) -> Optional[LegacyLaunch]:
    """値が、テンプレート `template_name` の前のバージョンの既定のレビューの起動（`LEGACY_REVIEW_WITH_PR`）なら、そのブランチと区分。

    後ろは空か `<pool_flag> <区分の名前>` だけを認める。実装と design-pr-review は、前のバージョンでもこの台本を使っていない。
    """
    if template_name in ("impl", "design-pr-review") or not _is_argv(value) or len(value) < 11:
        return None
    # `sh -c <台本> <ブランチ>` の後に `review_command` の 7 語（起点は 9 語目）
    head, rest = value[:11], value[11:]
    if head != ["sh", "-c", LEGACY_REVIEW_WITH_PR, head[3], *review_command(template_name, head[8])]:
        return None
    if rest and (len(rest) != 2 or rest[0] != pool_flag):
        return None
    return LegacyLaunch(head[3], rest[1] if rest else None)


def legacy_refactor(value: Any) -> Optional[str]:
    """値が、前のバージョンの既定のリファクタリングの起動（`LEGACY_REFACTOR_WITH_PR`）なら、そのブランチ。

    後ろは最終ゲートの確かめ先の引数（`--required` か `--local-test`）で始まる。
    """
    if not _is_argv(value) or len(value) < 13:
        return None
    branch, base = value[3], value[4]
    entry = identity.FIXED_WORDS["entrypoint"]
    head = ["bash", "-c", LEGACY_REFACTOR_WITH_PR, branch, base, entry, "refactor", "run", "--branch", branch, "--base", base]
    return branch if value[:12] == head and value[12] in ("--required", LOCAL_TEST_FLAG) else None


def in_state_dir(path: str, state_dir: str) -> str:
    """テンプレートのパス `path` の `{state_dir}` を、回の状態の保存先 `state_dir` で埋める。"""
    return path.replace("{state_dir}", state_dir)


def review_launch(template_name: str, branch: str, base: str, pr_base: str) -> list[str]:
    """設定が無いときの `{{review}}` の値。`base` は差分の起点（`--base`）、`pr_base` は選ぶ PR のマージ先（`--pr-base`）。

    実装のテンプレートは `pr` のステップが保存した番号（`REVIEW_WITH_SAVED_PR`）、design-pr-review は `branch` に受けた
    PR の番号（`REVIEW_WITH_PR_URL`）を打つ時点に読み、`pr_base` を使わない。ほかは台本で包まずに `--branch`・`--pr-base` を
    渡し、`ndf cross-review run` が head が `branch`・マージ先が `pr_base` の開いた PR を選ぶ（無ければ止まる。#4716）。
    """
    if template_name == "impl":
        return ["sh", "-c", REVIEW_WITH_SAVED_PR, PR_NUMBER_FILE, *review_command(template_name, base)]
    if template_name == "design-pr-review":
        return ["sh", "-c", REVIEW_WITH_PR_URL, branch, *review_command(template_name, base)]
    return [*review_command(template_name, base), "--branch", branch, "--pr-base", pr_base]


def review_command(template_name: str, base: str) -> list[str]:
    """設定が無いときのレビューの起動そのもの（`--pr` を持たない `ndf cross-review run`）。設計の文書を読むテンプレートは purpose design。

    `--state-dir` は渡さない（状態の保存先は、レビューがリポジトリと PR の番号から決める。#4850 の決定 1・11）。"""
    purpose = "design" if template_name in ("design", "design-pr-review") else "code"
    entry = identity.FIXED_WORDS["entrypoint"]
    return [entry, "cross-review", "run", "--base", base, "--purpose", purpose]


def unit_review_launch(repo: str, command: Sequence[str]) -> list[str]:
    """単位の経路の `{{review}}`: レビューの起動 `command`（`--pr` を持たない）を、読んだ PR を確かめる `UNIT_REVIEW` で打つ。"""
    return ["sh", "-c", UNIT_REVIEW, repo, "{state_dir}", *command]


def refactor_launch(branch: str, diff_ref: str, base: str, pr_base: str, gate: Sequence[str]) -> list[str]:
    """設定が無いときの `{{refactor}}` の値（`REFACTOR_WITH_SCOPE`）。触るファイルは打つ時点に読んで足す。

    台本の位置引数は `$0` が `git diff` に渡す起点の参照 `diff_ref`（`base` は `--base` に渡す表記）で、`$1` 以降の `"$@"` が
    `ndf refactor run` の argv になる。PR は `ndf refactor run` が head が `branch`・マージ先が `pr_base` の開いた PR を選ぶ
    （#4716）。`gate` は最終ゲートの確かめ先の引数（`--required <名前>...` か `--local-test`。#4566）。
    """
    entry = identity.FIXED_WORDS["entrypoint"]
    run = [entry, "refactor", "run", "--branch", branch, "--base", base, "--pr-base", pr_base, *gate]
    return ["bash", "-c", REFACTOR_WITH_SCOPE, diff_ref, *run]
