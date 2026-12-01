#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

run() {
  echo "==> $*"
  "$@"
}

run bash "$ROOT_DIR/scripts/build-runtime-plugins.sh" --check

# Skill を配る plugin family を manifests/ の有無と marketplace.json の登録から検出する（plugins/mcp/* は別系統）。
# 固定リストを置かないのは、family を足したときにチェック対象から漏れる経路を作らないためである。
# 後段の静的解析（claude plugin validate）もこの一覧で回す。
families_out="$(python3 "$ROOT_DIR/scripts/lib/plugin_families.py" "$ROOT_DIR")"
FAMILIES=()
# mapfile は macOS 標準の Bash 3.2 に無いため、read で 1 行ずつ足す
while IFS= read -r family; do
  if [ -n "$family" ]; then FAMILIES+=("$family"); fi
done <<< "$families_out"
if [ "${#FAMILIES[@]}" -eq 0 ]; then
  echo "ERROR: plugin family が見つからない（plugins/<family>/manifests）" >&2
  exit 1
fi
echo "==> plugin families: ${FAMILIES[*]}"

run python3 -m json.tool "$ROOT_DIR/.claude-plugin/marketplace.json" >/dev/null

while IFS= read -r manifest; do
  run python3 -m json.tool "$manifest" >/dev/null
done < <(find "$ROOT_DIR/plugins" -path '*/.claude-plugin/plugin.json' -o -path '*/.codex-plugin/plugin.json' | sort)

for family in "${FAMILIES[@]}"; do
  root_manifest="$ROOT_DIR/plugins/$family/plugin.json"
  [ -f "$root_manifest" ] || continue
  run python3 -m json.tool "$root_manifest" >/dev/null
done

while IFS= read -r mcp_config; do
  run python3 -m json.tool "$mcp_config" >/dev/null
done < <(find "$ROOT_DIR/plugins/mcp" -maxdepth 2 -name .mcp.json | sort)

# 定義ファイルの形と突き合わせ。形の検証に pydantic（lib/schema.py）を使うため、根の uv の環境で動く本体へ渡す（#1142 の D8）
run python3 "$ROOT_DIR/scripts/lib/validate_manifests.py" "$ROOT_DIR" "${FAMILIES[@]}"

if command -v claude >/dev/null 2>&1; then
  for family in "${FAMILIES[@]}"; do
    run claude plugin validate "$ROOT_DIR/plugins/$family"
  done
  run claude plugin validate "$ROOT_DIR/.claude-plugin/marketplace.json"
else
  echo "==> claude CLI not found; skipped claude plugin validate"
fi

# 配る Skill に、そのプラグインの外を指す相対リンクが無いことを見る。利用者の環境で開けないリンクを配らない（#3910）
run python3 "$ROOT_DIR/scripts/check-plugin-links.py" --root "$ROOT_DIR"

# Skill とエージェントの本文に残る 10 系のスクリプトの呼び出しを、一覧の数に固定する（#3799）
run python3 "$ROOT_DIR/scripts/check-legacy-script-calls.py" --root "$ROOT_DIR"

# 説明文書（README.md / plugins/ndf/README.md）に書かれた Skill 数と版数を、
# マニフェスト・実体・plugin.json と突き合わせる。上の Python ブロックがプラグインの定義
# ファイルだけを見ているため、利用者が読む側の数は版を上げるたびに古くなっていた。
# plugin の README に版ごとの更新の節（`## v<版> へ更新するとき`）が無いことも見る（更新情報は GitHub Release）。
run python3 "$ROOT_DIR/scripts/check-doc-staleness.py" --root "$ROOT_DIR"

# Skill の境界をまたぐ実行の参照を数える。配る Skill を絞る配布先では、相手を
# 配らないと解決できない。例外の一覧に無い参照が増えたときに落ちる。
run python3 "$ROOT_DIR/scripts/check-cross-skill-refs.py" --root "$ROOT_DIR"

# 説明文書と配布物の Markdown が分割の基準（501 行以上）を超えていないかを見る。
# `check-skill-frontmatter.py` は SKILL.md の行数しか見ておらず、docs/ と
# references/ と README.md とリポジトリ直下の文書が対象に入っていなかった。
run python3 "$ROOT_DIR/scripts/check-doc-line-limit.py" --root "$ROOT_DIR"

echo "runtime plugin validation passed"
