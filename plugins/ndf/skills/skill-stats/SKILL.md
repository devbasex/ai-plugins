---
name: skill-stats
description: "Measure Skill usage from Claude Code transcripts: invocations, trigger hit rate, per-Skill breakdown. Use when auditing which Skills fire（skill統計・skill利用分析）."
allowed-tools:
  - Bash
  - Read
---

# Skill 利用統計スキル

Claude Code の会話の記録（`~/.claude/projects/<プロジェクト>/*.jsonl`）を AI が `jq` で読み、NDF の Skill の利用統計を数える。
**ローカルの記録を読むだけで、外へ送らない。** 出すのは数値と Skill の名前だけで、プロンプト・応答の本文・ファイルのパスを出さない。

## 用途

- どの Skill がよく呼び出されているか把握する
- 呼び出されるべきだったのに呼ばれなかった Skill を見つける
- Skill の description と triggers の網羅性を直す材料にする

## 引数

| 引数 | 意味 | 既定 |
| --- | --- | --- |
| 期間（`--days N` / `--from <日付>` / `--to <日付>`） | 数える記録の `timestamp` の範囲 | 直近 90 日 |
| `--skill <語>` | Skill の名前の部分一致で絞る | なし |
| `--project <語>` | プロジェクトのディレクトリ名の部分一致で絞る | すべて |

```
/ndf:skill-stats                                    # 直近 90 日の全プロジェクト
/ndf:skill-stats --days 30 --project <プロジェクト>
```

## 呼び出しを数える

自動起動（`tool_use` の `Skill`）と明示起動（`<command-name>/ndf:<名前></command-name>`）を、記録の行の `timestamp` で絞って数える。

```bash
cd ~/.claude/projects
find . -maxdepth 2 -name '*.jsonl' -print0 | xargs -0 jq -r --arg from 2026-10-19 '
  select((.timestamp // "") >= $from)
  | if .type == "assistant" then (.message.content[]? | select(.type == "tool_use" and .name == "Skill") | "auto\t" + .input.skill)
    elif .type == "user" then (.message.content | if type == "string" then . else (.[]? | select(.type == "text") | .text) end
         | scan("<command-name>/([^<]+)</command-name>") | "explicit\t" + .[0])
    else empty end' 2>/dev/null | grep -P '\tndf:' | sort | uniq -c | sort -rn
```

プロジェクトで絞るときは `find` の起点を `./<プロジェクトのディレクトリ>` にする。`--to` があれば `select` に
`and .timestamp < $to` を足す。結果は次の表にまとめる。

| skill | 計 | 自動 | 明示 | 関連話題 | ヒット | ヒット率 |
|---|---:|---:|---:|---:|---:|---:|
| ndf:fix | 11 | 3 | 8 | 8 | 3 | 37.5% |

## 関連話題とヒット率

| 項目 | 定義 |
|---|---|
| **関連話題数** (triggers) | 利用者のメッセージのテキストに、Skill の `description` 末尾の全角括弧（`（語・語）`）の語が含まれる件数 |
| **ヒット数** (hits) | 関連話題を含む利用者のメッセージの後、次の利用者のメッセージまでに、その Skill が**自動起動**した件数。間にスラッシュコマンドが入ったらそこで打ち切る |
| **ヒット率** (hit_rate) | `hits / triggers` (%) |

1 つの会話の記録を、利用者のメッセージ（語を含むか・スラッシュコマンドか）と Skill の起動の並びにして読み、AI が数える。
`<system-reminder>` と tool_result は利用者のメッセージに数えない。

```bash
jq -r --arg w '<語>' '
  if .type == "user" and (.isSidechain | not) then
    (.message.content | if type == "string" then . else ([.[]? | select(.type == "text") | .text] | join(" ")) end
     | gsub("<system-reminder>[\\s\\S]*?</system-reminder>"; "")
     | if test("<command-name>") then "SLASH" elif test($w) then "TOPIC" else empty end)
  elif .type == "assistant" then (.message.content[]? | select(.type == "tool_use" and .name == "Skill") | "SKILL\t" + .input.skill)
  else empty end' <記録のファイル>
```

`TOPIC` の後、次の `TOPIC` か `SLASH` までに `SKILL	ndf:<名前>` があれば 1 ヒットである。

- **高い (80%+)**: description と triggers が適切で、該当文脈で正しく起動できている
- **低い (< 30%)**: 語が広すぎて関係ない話題にマッチしているか、モデルが Skill を起動しにくい description になっている
- **triggers が 0**: 語が利用者の入力に出ていない。使われていないか、語の見直しが要る

## 前提条件

- `jq` が使える
- `~/.claude/projects/` に会話の記録がある。保持期間は `~/.claude/settings.json` の `cleanupPeriodDays` に依存する

## 制限事項

- **モデル起動型以外は関連話題数が出ないことがある**: `disable-model-invocation: true` の Skill は利用者がスラッシュコマンドで呼ぶのが通常で、語が無ければ関連話題が 0 になる
- **日本語の語の一致**: 単純な部分一致のため、文脈を考慮した判定ではない

## 関連スキル

- `document-style` — 結果を読みやすく整形するためのガイドライン
