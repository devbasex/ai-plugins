#!/usr/bin/env bash
set -euo pipefail

cd "${PROJECT_DIR:?}"
install_result="${ARTIFACT_DIR:?}/codex-ndf-install.json"
if ! installed="$(jq -er 'select(.pluginId == "ndf@ai-plugins") | .installedPath | strings | select(length > 0)' "$install_result")"; then
  echo "Codex のプラグインの導入先を確認できない（$install_result）" >&2
  exit 1
fi
skill="$installed/skills/worktree/SKILL.md"
if [ ! -f "$skill" ] || [ ! -x "$installed/bin/ndf" ]; then
  echo "Codex のプラグインの導入先に worktree Skill または ndf CLI がない（$installed）" >&2
  exit 1
fi

# PATH には導入されたプラグインの CLI を先に置く。コマンドは隔離した Git リポジトリを読む。
export PATH="$installed/bin:$PATH"
git init -q
events="$ARTIFACT_DIR/codex-ndf-exec.jsonl"
stderr="$ARTIFACT_DIR/codex-ndf-exec.stderr"
# $worktree は Codex に渡す Skill 名で、シェル変数の展開はしない。
# shellcheck disable=SC2016
prompt='Use the $worktree skill from the installed NDF plugin. Open its SKILL.md with a shell command to read the instructions for listing development worktrees. Then execute exactly `ndf --output-format=json worktree list` in the current repository. Do not modify the repository. Report the result.'

# コンテナ内で動かす。コマンドには親プロセスの API キー等を継承させない。
if timeout 90s codex exec --ephemeral --json --dangerously-bypass-approvals-and-sandbox \
  -c 'shell_environment_policy.inherit="core"' \
  "$prompt" </dev/null >"$events" 2>"$stderr"; then
  echo "Codex の認証付きセッションが完了した"
else
  code=$?
  echo "Codex の認証付きセッションが失敗した（終了コード $code）。$stderr と $events を参照" >&2
  exit "$code"
fi

if ! jq -es --arg skill "$skill" '
  any(.[] | select(.type == "item.completed") | .item;
    .type == "command_execution" and .exit_code == 0 and
    (.command | contains($skill)) and (.aggregated_output | contains("name: worktree")))
' "$events" >/dev/null; then
  echo "Codex が配布された worktree Skill を読んだ記録がない。$events を参照" >&2
  exit 1
fi

if ! jq -es '
  any(.[] | select(.type == "item.completed") | .item;
    .type == "command_execution" and .exit_code == 0 and
    (.command | contains("ndf --output-format=json worktree list")) and
    any(.aggregated_output | split("\n")[] | fromjson?;
      .tool == "worktree" and .status == "ok" and .items == [] and .metrics.count == 0))
' "$events" >/dev/null; then
  echo "Codex のコマンド実行に ndf worktree list の成功結果がない。$events を参照" >&2
  exit 1
fi

echo "Codex が導入済みの worktree Skill を読み、ndf worktree list の結果を得た"
