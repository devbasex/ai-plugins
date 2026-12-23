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
bad=0
export LC_ALL=C.UTF-8

snapshot() {
  # REACH は引数を含むコマンドなので、語に分けて使う
  # shellcheck disable=SC2086
  timeout 90 $SATELLITE_REACH python3 - snap < "$here/session_state.py" || return 1
  [ -z "${SATELLITE_REPO:-}" ] && return 0
  timeout 60 gh pr list -R "$SATELLITE_REPO" --state all --limit 20 --json number,state,title,statusCheckRollup -q '.[]
    | ([.statusCheckRollup[] | select((.conclusion // .state) | IN("FAILURE","ERROR","TIMED_OUT","CANCELLED"))] | length) as $failed
    | "PR #\(.number) \(.state) CI の失敗=\($failed) \(.title[:80])"'
}

while :; do
  if now=$(snapshot 2>/dev/null) && ! grep -q '^読めない' <<<"$now"; then
    [ "$bad" -ge 3 ] && echo "また読めるようになった"
    bad=0
    sort -u <<<"$now" > "$state.new"
    if [ -s "$state" ]; then
      comm -13 "$state" "$state.new" | grep -vE "$skip" | sed 's/^/[変化] /'
      # 質問と Issue は、同じ番号の行が無くなったときだけ消えたと出す
      comm -23 "$state" "$state.new" | grep -E '^(質問|Issue) ' | grep -vE "$skip" | while read -r kind id rest; do
        grep -qF "$kind $id " "$state.new" || echo "[消えた] $kind $id $rest"
      done
    else
      sed 's/^/[今] /' "$state.new" | grep -vE '^\[今\] PR #[0-9]+ (MERGED|CLOSED)'
    fi
    mv "$state.new" "$state"
  else
    bad=$((bad + 1))
    [ "$bad" = 3 ] && echo "3 回続けて読めない。セッション・経路・gh のどれかが止まっている"
  fi
  sleep "${SATELLITE_EVERY:-120}"
done
