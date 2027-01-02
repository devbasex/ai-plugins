---
name: issue-discovery
description: "Check the system against the project MVV and file only well-evidenced issues via ndf discover. Use when the user explicitly types /ndf:issue-discovery（課題発見・問題を洗い出す）."
argument-hint: "[--aspect design|bug|nonfunctional|development] [--place ディレクトリ]"
disable-model-invocation: true
allowed-tools:
  - Bash
  - Read
---

# 課題発見

開発中のシステムを、プロジェクトの MVV に照らして 4 つの観点（設計・不具合・非機能・開発）で調べ、根拠のそろった問題だけを Issue にする。
!`sh "${CLAUDE_SKILL_DIR}/../restraint.sh" issue-discovery explicit-only # コマンドのまま見えるときは、同じ Skill の restraints.md の explicit-only を読む`

工程は `ndf discover` が進める。この Skill の会話は、コマンドを打って結果を読み上げるだけで、自分で問題を探したり起票したりしない。
`ndf supervisor` も、待機の Issue が少ないときなどに同じコマンドを子プロセスで打つ（`--plan`）。サブリポジトリでは、メインの設定 `queue.sub_patrols` で課題発見を選んだときだけ、その頻度で打つ。サブリポジトリで人が打って起票した Issue も流してよい範囲へ入れない。

## 引数

| 引数 | 意味 | 既定 |
| --- | --- | --- |
| `--aspect <観点>` | 調べる観点を 1 つに絞る（`design`・`bug`・`nonfunctional`・`development`） | 4 つ全部 |
| `--place <場所>` | 調べる場所（詳細設計書の名前 `docs/<対象>/detail/<名前>.md` かディレクトリ）を絞る | 観点ごとに前回からの差分の最も大きい場所 |

## 手順

1. メインディレクトリで `ndf discover`（引数があれば添える）を打つ。結果 JSON は標準出力の最後の 1 行に出る
2. 結果 JSON の `metrics.discover` を読み、次の順で利用者へ報告する
   - 調べた観点と場所（`looked`）
   - 起票した Issue（`filed` の番号。題は `ndf issues` か Issue の一覧で引く）
   - 落とした候補（`dropped`）を、題と理由（根拠が無い・MVV の項目が無い・見込みが無い・測り直す数値が無い・確かめで成り立たない・重複・上限を超えた・起票できない）の表で。題が「（非公開）」の行は、非公開で残した弱点と同じ候補で、中身は出ない
   - 非公開で残した数（`private`）。中身は読み上げない（公開リポジトリのセキュリティの弱点は、GitHub のセキュリティアドバイザリーの下書きになり、作れなければ状態の保存先の `discover-private.json` に残る）
   - 確かめで成り立った割合（`held` ÷ `checked`。`checked` が 0 なら確かめた候補が無いと伝える）
   - 止まった所（`errors`）・秒（`seconds`）・費用（`usd`）
3. `status` が `ok` でなければ、`summary` と `cause` を伝えて終える。実行し直しで直るかを推測で言わない

## 観点ごとの基準

調べる AI は観点ごとに次の文書を読む。観点を足すときは、ここと `ndf discover` の観点の表を同時に直す。

| 観点 | 基準 |
| --- | --- |
| 設計 | [references/design.md](references/design.md) |
| 不具合 | [references/bug.md](references/bug.md) |
| 非機能 | [references/nonfunctional.md](references/nonfunctional.md) |
| 開発 | [references/development.md](references/development.md) |

## 決まり

- 候補は、根拠（`file:line`・再現の手順・計測の値の 1 つ以上）・効く MVV の項目・見込み・変える見込みの所・開発方法論の軸（U・I・A・S）がそろったものだけを起票する。そろわない候補は `ndf discover` が理由を付けて落とす
- 改善の Issue には、リリースから 14 日後に同じ数値で測り直す `check:` の行が受け入れ条件に付く。不具合の直しには付かない。良くならなければ、変更を戻すか次の候補の材料にするかを決める Issue が起票される
- 調べた会話と別の会話の AI が根拠を確かめ、成り立つものだけを起票する
- 開いた Issue と「やらない」で閉じた Issue と同じ問題は起票しない。「やらない」の再検討条件に当たると確かめられたときだけ、元の Issue を指して起票し直す
- 公開リポジトリ（公開範囲を読めないときも）では、セキュリティの弱点を公開の Issue に書かない
- 1 回の起票の数・秒・費用は上限の設定 `queue.discover` で止まる
- `ndf discover --aspect vision`（Vision への提案）が読む利用の記録の範囲は [references/vision.md](references/vision.md) にある
- 本番へ繋がず、負荷をかけない。調べる AI と確かめる AI は `Read`・`Grep`・`Glob` だけを使い、コマンドを打たない
