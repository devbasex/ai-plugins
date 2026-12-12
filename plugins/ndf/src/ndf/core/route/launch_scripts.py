"""既定の起動の値: 設定（`workflow.launch.review`・`workflow.launch.refactor`）が無いときの `{{review}}`・`{{refactor}}`。

打つ時点に PR の番号やマージ先を読むシェルの本文と、それを包む起動の並びを組む関数を持つ。テンプレートを読まない。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from ndf import identity

# 設定（`workflow.launch.review`）が無いときの `{{review}}`: 設計のテンプレートは purpose design、ほかは code の
# `ndf cross-review run` を、ステップを打つ時点でブランチの PR の番号を読んで `--pr` に足して打つ。設計のプランは PR を
# プランの中（pr のステップ）で作るため、組む時点に番号が無い。打つ時点で読めば、PR を作った後の番号で組める
REVIEW_WITH_PR = 'n=$(gh pr view "$0" --json number --jq .number) && [ -n "$n" ] || exit 1; exec "$@" --pr "$n"'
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
# 設定（`workflow.launch.refactor`）が無いときの `{{refactor}}`（#3908 の決定 7）: ブランチ（`$0`）の PR の番号と、起点
# （`$1`）からの差分のファイルを打つ時点に読み、`--pr`・`--scope` に足して `ndf refactor run` を打つ。どちらも前の工程
# （実装の PR の作成・push）が終わるまで決まらない。PR が無い・差分を読めない・差分が空なら、打たずに停止の結果 JSON を出す。
# 番号は gh の標準出力だけから読み、標準エラー（成功しても hint が出る）は停止の結果に載せるためだけに取る。
# 差分を読めないか（起点が無いなど）は `git diff` 自身の終了コードで見て、空の差分と分ける（#3908 の r2-5）。
# macOS 標準の Bash 3.2 でも動くよう `mapfile`・`wait $!`（プロセス置換の終了コード）を使わない（#3908 の r2-1）。
# NUL 区切りのパスをプロセス置換から `read -d ''` で 1 つずつ読み、パスの後ろに空の区切り（パスは空にならない）と
# `git diff` の終了コードを流して受け取る。配列を使うので包みは `sh` でなく `bash` で打つ。先頭がハイフンのパスを
# オプションと取り違えないよう、パスには `./` を前置して渡す（`ndf refactor run` がリポジトリ相対へ戻す。#3908 の r2-4）
REFACTOR_WITH_PR = """ref=$1; shift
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


def in_state_dir(path: str, state_dir: str) -> str:
    """テンプレートのパス `path` の `{state_dir}` を、回の状態の保存先 `state_dir` で埋める。"""
    return path.replace("{state_dir}", state_dir)


# レビューするブランチ（PR の head）を作業場所のブランチと別に渡す `ndf cross-review run` の引数
REVIEW_BRANCH_FLAG = "--branch"


def review_launch(template_name: str, branch: str, base: str, *, review_branch: Optional[str] = None) -> list[str]:
    """設定が無いときの `{{review}}` の値。PR の番号は打つ時点に読んで `--pr` に足す。

    実装のテンプレートは `pr` のステップが保存した番号（`REVIEW_WITH_SAVED_PR`）、ほかはブランチの PR（`REVIEW_WITH_PR`）。
    design-pr-review は `branch` に PR の番号を受ける（`REVIEW_WITH_PR_URL`）。`review_branch` は、PR の head のブランチが作業場所の
    ブランチと違うとき（分けた設計 PR。#4912）だけ渡す。渡さないと、レビューは作業場所のブランチの PR と照らして読めない。
    """
    if template_name == "impl":
        script, arg0 = REVIEW_WITH_SAVED_PR, PR_NUMBER_FILE
    else:
        script, arg0 = REVIEW_WITH_PR_URL if template_name == "design-pr-review" else REVIEW_WITH_PR, branch
    flags = [] if review_branch is None else [REVIEW_BRANCH_FLAG, review_branch]
    return ["sh", "-c", script, arg0, *review_command(template_name, base), *flags]


def review_command(template_name: str, base: str) -> list[str]:
    """設定が無いときのレビューの起動そのもの（`--pr` を持たない `ndf cross-review run`）。設計の文書を読むテンプレートは purpose design。

    `--state-dir` は渡さない（状態の保存先は、レビューがリポジトリと PR の番号から決める。#4850 の決定 1・11）。"""
    purpose = "design" if template_name in ("design", "design-pr-review") else "code"
    entry = identity.FIXED_WORDS["entrypoint"]
    return [entry, "cross-review", "run", "--base", base, "--purpose", purpose]


def unit_review_launch(repo: str, command: Sequence[str]) -> list[str]:
    """単位の経路の `{{review}}`: レビューの起動 `command`（`--pr` を持たない）を、読んだ PR を確かめる `UNIT_REVIEW` で打つ。"""
    return ["sh", "-c", UNIT_REVIEW, repo, "{state_dir}", *command]


def refactor_launch(branch: str, base_ref: str, gate: Sequence[str]) -> list[str]:
    """設定が無いときの `{{refactor}}` の値（`REFACTOR_WITH_PR`）。PR の番号と触るファイルは打つ時点に読んで足す。

    位置引数は `$0` がブランチ、`$1` が起点で、本文の先頭の `shift` の後の `"$@"` が `ndf refactor run` の argv になる。
    `gate` は最終ゲートの確かめ先の引数（`--required <名前>...` か `--local-test`。#4566）。
    """
    entry = identity.FIXED_WORDS["entrypoint"]
    run = [entry, "refactor", "run", "--branch", branch, "--base", base_ref, *gate]
    return ["bash", "-c", REFACTOR_WITH_PR, branch, base_ref, *run]
