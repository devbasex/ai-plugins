---
covers:
  - "plugins/ndf/hooks/**"
  - "plugins/ndf/contracts/hooks/**"
  - "plugins/ndf/src/ndf/domains/hooks/**"
  - "plugins/ndf/tests/domains/hooks/**"
---

# 操作の見張り 詳細設計書

会話の中の AI が Tool を呼ぶたびに動く hook の作りを書く。要求は [要求定義書の 7](../requirements.md#7-操作の見張り中)、hook を通す側に倒す理由は [設計書](../design.md#hook-の失敗は操作を通す側に倒す) にある。

## 何をするか

**データを失う操作と、終わらない待ちに入る前に止め、代わりの方法を示す。** あわせて、中継（会話をまたいで AI を動かし続ける 11 系の仕組み）へ質問と作業の件数を渡し、待ちの知らせを Slack へ送る。

`ndf run` が起動する AI は hook を読まずに動く（[設計書](../design.md#ai-には工程を伝えない)）。hook が働くのは、利用者が会話で使う Claude Code と Codex だけである。

**hook はセキュリティの境界ではない。** hook を外した実行では呼ばれもしない。取り返しのつかない操作は、ブランチの規則、CI の必須チェック、コマンドの前提条件で止める。

## モジュールの構成

| まとまり | 場所 | 責務 |
| --- | --- | --- |
| 登録 | `hooks/claude.json`・`hooks/codex.json` | 事象ごとに 1 行。`ndf hooks render` が表と予算から作る |
| 入り口 | `hooks/entry.py`・`hooks/boot.py` | 用意済みの Python で本体を呼ぶ。Python が無ければシステムの `python3` で `boot.py` を呼ぶ |
| 表 | `contracts/hooks/guards.json` | guard の一覧。当たる事象と Tool、順、同じ拒否の数え方、失敗したときの倒し方 |
| 表 | `contracts/hooks/runtimes.json` | ランタイムごとの事象、読む入力、出力の形、働かない guard |
| 表 | `contracts/hooks/imports.json` | hook の経路が import してよいモジュール |
| 本体 | `domains/hooks/main.py`・`dispatch.py` | 入力を 1 度だけ解析し、guard を順に呼び、判定を 1 つにまとめて出す |
| 文脈 | `domains/hooks/context.py`・`transcript_tail.py` | payload、シェルの構文木、会話の記録の末尾を、最初に使う guard のときに作る |
| 数え手 | `domains/hooks/counter.py` | 利用者の入力ごとに、同じ拒否と変更要求の回数を数える |
| 予算と計測 | `domains/hooks/budget.py`・`metrics.py` | 事象ごとの締め切りと、起動ごとの 1 行の計測 |
| 通知 | `domains/hooks/outbox.py`・`sender.py` | 通知を送信待ちのファイルへ書き、別のプロセスが Slack へ送る |
| 環境 | `domains/hooks/env.py` | 依存の仮想環境を、切り離したプロセスで用意する |
| guard | `domains/hooks/guards/` | 1 つの guard が 1 つのモジュール |

### guard

| 種類 | guard | 止めるもの |
| --- | --- | --- |
| データを守る | `rm-variable` | 空になりうる変数を削除の対象に含む `rm` |
| データを守る | `heredoc` | 区切りを引用符で囲まず、本文にコマンド置換を含むヒアドキュメント |
| 待ちを止める | `sleep`・`process-wait` | 前景の長い `sleep`、`sleep` のループ、`pgrep -f` のループ。Monitor か背景の起動を勧める |
| 文脈の量 | `context-limit` | 会話の量が上限を超えた後の、引き継ぎに関わらない呼び出し |
| 中継との連携 | `ask-forward`・`ask-answered`・`ask-closed`・`relay-busy`・`relay-marker`・`launch-answer` | 質問と作業の件数を中継へ渡す。止めるのは、中継の下で質問を書けないときだけ |
| 数え手と案内 | `turn`・`session`・`unattended` | 利用者の入力で数え直す。予算の破れや、人のいない実行の報告の形を知らせる |

## 主な処理の流れ

```mermaid
flowchart TB
    RT["Claude Code・Codex"] -->|"事象と payload"| SH["登録の command（sh）"]
    SH -->|"仮想環境あり"| EN["hooks/entry.py"]
    SH -->|"仮想環境なし"| BO["hooks/boot.py<br/>SessionStart なら環境を用意"]
    EN --> MA["main.run_entry"]
    MA --> DI["dispatch<br/>表の順に guard を呼ぶ"]
    DI --> V["判定を 1 つにまとめる<br/>deny > pushback > halt > advise > pass"]
    V --> OUT["ランタイムの形で出す"]
    MA --> ME["計測の 1 行"]
```

1. 表のうち、事象と Tool が当たり、利用者が止めておらず、ランタイムで外していない guard を、`order` の順に呼ぶ
2. 締め切りの残りが余白を下回ったら、残りの guard を呼ばずに通す
3. 同じ拒否が上限（2 回）を超えたら、止めずに案内へ下げる。Stop の変更要求も入力ごとの合計で上限を持つ
4. 判定を `runtimes.json` の出力の形に当てはめ、注入する文を事象ごとの字数で切る

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| 本体を import できない・例外・知らない事象・入力の形が違う | 出力なし・終了コード 0 で通す |
| guard の例外 | その guard を `pass` にし、計測に例外の種類を残す |
| 締め切りを過ぎた | 残りの guard を呼ばずに通す |
| 数え手のファイルを取れない・壊れている | 数えずに通す。拒否は案内へ下げる |
| 仮想環境がまだ無い | `boot.py` が環境の用意を切り離して起動し、待たずに通す |
| 中継の下で質問を書けない | `ask-forward` だけは拒否する。書けないまま続けると、人への質問が消えるためである |

`fail_closed` が真の guard（`ask-forward`・`relay-busy`）は、締め切りの後も呼び、例外を拒否にし、拒否を数えない。

## 決めたことと理由

- **登録は事象ごとに 1 行にし、Tool では絞らない。** Tool の絞り込みを表に 1 か所で持つため、ランタイムの matcher と表がずれない
- **guard は表で並べる。** 足す・外すのは表の行の操作で済み、入り口のコードは変わらない
- **入力の解析は 1 回だけにする。** guard ごとに解析すると、Tool を呼ぶたびの待ちが増える。PreToolUse の p95 の目標は 100 ミリ秒である
- **数え手と通知の排他は filelock の記述子のロックで取る。** 標準ライブラリだけで動く縛りのある環境の用意（`env.py`）だけは `fcntl` を直接呼ぶ（[設定と規約](settings.md#検査)）
- **hook の経路は通信しない。** 通知は送信待ちのファイルに書き、別のプロセスが送る。`imports.json` が通信の部品の import を禁じる
- **利用者は 1 つの環境変数 `NDF_HOOK_OFF` で止められる。** guard の名前をカンマでつなぐか、`all` を渡す。閾値は `contracts/limits/hook.*` にあり、コードに写さない
- **作業を止めるだけの guard は持たない。** 止めた回数に比べて得たものが少なかったため、ブランチの書き込み先、テストの流し方、マージの方法などを止める guard は外した。残したのは、データを失うものと待ちを止めるものだけである
