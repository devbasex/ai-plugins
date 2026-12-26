#!/usr/bin/env bash
# セッションの状態と GitHub の PR の変化だけを 1 行ずつ出し続ける。張り直しても、前回の状態の続きから出る。
#   SATELLITE_REACH  セッションのコンテナの作業場所へ届くコマンド（必須。中身は SKILL.md の「1. 届く経路を決める」）
#   SATELLITE_STATE  前回の状態を置くファイル（必須。監視ごとに分ける）
#   SATELLITE_REPO   PR も見るリポジトリ（owner/name。無ければ見ない）
#   SATELLITE_SKIP   知らせない行の正規表現（同じ出入りが続くとき）
#   SATELLITE_EVERY  間隔の秒（既定 120）
set -u
: "${SATELLITE_REACH:?セッションのコンテナへ届くコマンドが無い}" "${SATELLITE_STATE:?前回の状態を置くファイルが無い}"
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
state=$SATELLITE_STATE
skip=${SATELLITE_SKIP:-^$}
export LC_ALL=C.UTF-8

# 読むもの・読めない周に前回のまま残す行・続けて読めない回数。番号で組になる（経路が切れると、計画と質問も読めない）
kinds=(経路 計画 質問 gh)
rows=('計画|Issue|質問|報告' '計画|Issue' '質問' 'PR')
bad=(0 0 0 0)

# 失敗の出力の最後の 1 行。$1 は終了コード
last_line() {
  local line
  line=$(tr -d '\r' < "$state.err" | grep -v '^[[:space:]]*$' | tail -n 1)
  echo "${line:-終了コード $1（出力なし）}"
}

# セッションの状態を session に、読めなかった理由を why に置く
read_session() {
  # REACH は引数を含むコマンドなので、語に分けて使う
  # shellcheck disable=SC2086
  if session=$(timeout 90 $SATELLITE_REACH python3 - snap < "$here/session_state.py" 2> "$state.err"); then
    why[1]=$(sed -n 's/^読めない 計画 //p' <<<"$session")
    why[2]=$(sed -n 's/^読めない 質問 //p' <<<"$session")
  else
    why[0]=$(last_line $?)
    session=
  fi
}

# PR の一覧を prs に、読めなかった理由を why に置く
read_prs() {
  prs=
  [ -z "${SATELLITE_REPO:-}" ] && return
  prs=$(timeout 60 gh pr list -R "$SATELLITE_REPO" --state all --limit 20 --json number,state,title,statusCheckRollup -q '.[]
    | ([.statusCheckRollup[] | select((.conclusion // .state) | IN("FAILURE","ERROR","TIMED_OUT","CANCELLED"))] | length) as $failed
    | "PR #\(.number) \(.state) CI の失敗=\($failed) \(.title[:80])"' 2> "$state.err") && return
  why[3]=$(last_line $?)
  prs=
}

# 今回読めた行と、読めなかったものの前回の行
merged() {
  local i keep='^$'
  for i in "${!kinds[@]}"; do
    [ -n "${why[i]}" ] && keep="$keep|^(${rows[i]}) "
  done
  {
    grep -v '^読めない ' <<<"$session"
    echo "$prs"
    [ -s "$state" ] && grep -E "$keep" "$state"
  } | grep . | sort -u
}

changes() {
  local closed='^$'
  if [ -s "$state" ]; then
    # PR を初めて読めた周は、終わった PR を並べない
    grep -q '^PR ' "$state" || closed='^PR #[0-9]+ (MERGED|CLOSED) '
    comm -13 "$state" "$state.new" | grep -vE "$skip" | grep -vE "$closed" | sed 's/^/[変化] /'
    # 質問と Issue は、同じ番号の行が無くなったときだけ消えたと出す
    comm -23 "$state" "$state.new" | grep -E '^(質問|Issue) ' | grep -vE "$skip" | while read -r kind id rest; do
      grep -qF "$kind $id " "$state.new" || echo "[消えた] $kind $id $rest"
    done
  else
    sed 's/^/[今] /' "$state.new" | grep -vE '^\[今\] PR #[0-9]+ (MERGED|CLOSED)'
  fi
}

# 3 回続けて読めないものと、また読めるようになったものを、1 行ずつにまとめて知らせる
outages() {
  local i lost='' back=''
  for i in "${!kinds[@]}"; do
    if [ -n "${why[i]}" ]; then
      bad[i]=$((bad[i] + 1))
      [ "${bad[i]}" = 3 ] && lost="$lost、${kinds[i]}（${why[i]:0:200}）"
    elif [ "$i" = 1 ] || [ "$i" = 2 ] && [ -n "${why[0]}" ]; then
      continue # 経路が切れた周は、計画と質問が読めるかが分からない
    else
      [ "${bad[i]}" -ge 3 ] && back="$back、${kinds[i]}"
      bad[i]=0
    fi
  done
  [ -n "$back" ] && echo "また読めるようになった: ${back#、}"
  [ -n "$lost" ] && echo "3 回続けて読めない: ${lost#、}"
}

while :; do
  why=('' '' '' '')
  read_session
  read_prs
  merged > "$state.new"
  changes
  mv "$state.new" "$state"
  outages
  sleep "${SATELLITE_EVERY:-120}"
done
