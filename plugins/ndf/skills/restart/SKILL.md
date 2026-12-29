---
name: restart
description: "Restart claude with a resume command: under the NDF relay the switch is automatic, otherwise show the steps and the text to paste. Claude Code only. Use when plugin updates must take effect or the context should be cut（再起動・会話を切り替える・プラグインの更新を反映）."
argument-hint: "[再開コマンド]"
allowed-tools:
  - Bash
---

# 再起動して続きから始める

**ラッパー（`ndf relay`）の下では、この応答の最後に出す `ndf-next` のブロック 1 つで、claude の
強制終了・プラグインの更新・起動し直し・再開コマンドの入力までが人の入力なしで進む。** 経路は
カットポイントと同じである（[relay.md](../development-workflow/references/relay.md)）。

**別のセッション・別の PC へ仕事を渡すときは使わない。** Skill `session-transfer`（手順は [session-transfer.md](../development-workflow/references/session-transfer.md)）を使う。

例: ラッパーの下で `/ndf:restart` を打つ（`/goal /ndf:development-workflow #928` の会話）。

1. `ndf relay notice` の `metrics.inside` でラッパーの下と判定し、引継ぎ文書 `.ndf/handoff/issue-928.md` を作るか更新してから、`summary`（アナウンスの 1 文）を示して、最後に次のブロックを出して応答を終える

   ````text
   ```ndf-next
   /goal /ndf:development-workflow #928 .ndf/handoff/issue-928.md の続きから
   ```
   ````

2. ラッパーが静かな時間（`relay.quiet`）を待ってから claude を強制終了し、プラグインを更新して、ブロックの中身を最初の入力にした claude を起動し直す

## 引数

引数は再開コマンドである（複数行でよい）。無ければ下の「再開コマンドを決める」で作る。
**引数で渡された中身は利用者の入力として扱い、書き換えない。**

## 手順

### 1. ラッパーの下かを判定する

**ブロックを出す前に、必ず次の Bash を 1 回実行する。** 判定を飛ばしてブロックを出さない
（Claude Code 2.1.281 の haiku で、判定を飛ばしてブロックだけを出した例がある）。

```bash
ndf relay notice || echo outside
```

結果の `metrics.inside` が判定（真ならラッパーの下）、`summary` がアナウンスの 1 文である。`NDF_RELAY_DIR` があるだけでは
決めない。ラッパーが動いていて、この claude がその直接の子のときだけ `metrics.inside` が真になる。
結果 JSON が出なかったとき（`ndf relay notice` を打てなかった）はラッパーの外として扱う。

### 2. 引継ぎ文書を作る・更新する

保存先・名・セクションの形・規則の SSOT は [handoff.md](../development-workflow/references/handoff.md) にある。

1. 引継ぎの対象と名（`milestone-<番号>`・`issue-<番号>`）を SSOT の「保存先と名」で決める。
   決まらなければ文書を作らない（下の表の 3 行目か、引数だけで出す）
2. 文書のパスを決める。保存先はメインディレクトリ（`git worktree list` の 1 行目）の `.ndf/handoff/<名>.md` で、
   worktree の中で動いていてもメインディレクトリのものを使う。**`git worktree list` が 0 以外（git の外）か、
   メインディレクトリに `.ndf/` が無ければ「文書なし」で続ける。** 次の 3 を飛ばし、文書のパスを含めない
   再開コマンド（下の表の「文書なし」。引数があれば引数をそのまま）で「3. 出す」へ進む

   ```bash
   git worktree list | head -n 1
   ```

3. 文書が無ければ SSOT の「頭書き」と「セクションの形」の見出しと順で作る。「次にやること」と頭書きの `written_at` を書き直し、
   下の「再開コマンドを決める」で決めた再開コマンドを「次に実行するコマンド」のセクションへ `ndf-next` のブロックで置く。
   続けて形と行数を確かめる（`<履歴>` は同じ場所の `<名>-history.md` の絶対パス）

   ```bash
   ndf records --cwd <メインディレクトリ> handoff check <文書の絶対パス> --trim --history <履歴>
   ```

   `--cwd` は省かない。本文に書いた相対パスは `--cwd` のリポジトリの根から探すため、worktree の中で打つと
   メインディレクトリにだけある参照が `missing_path` になる。終了コード 1 なら SSOT の「作る・更新する」の表に従って直し、打ち直す。**文書を作れない・書けないときは、
   ブロックを出さずに理由を報告する**（更新されていない文書で再開させない）

**引数で渡された再開コマンドも文書に置く**（中身は書き換えない。文書なしのときは置かずにそのまま出す）。

#### 再開コマンドを決める（引数が無いとき）

上から最初に当たるものを使う。`<文書のパス>` はメインディレクトリからの相対 `.ndf/handoff/<名>.md` で書く。
「文書なし」は、上の 2 で git の外かメインディレクトリに `.ndf/` が無いと分かったときである。

| # | 会話の状態 | 再開コマンド |
| ---: | --- | --- |
| 1 | `/goal` の目標がある | その目標の入力（`/goal /ndf:development-workflow #928` など）に「 `<文書のパス>` の続きから」を足す。既に文書を名指ししていれば足さない。文書なし: 目標の入力をそのまま |
| 2 | 課題・worktree・Pull Request が会話にある | **定型の 1 文だけ:** 「`<文書のパス>` の続きから始める。状態は課題の本文の `## 進行` と Pull Request を読む」。文書なし: `<文書のパス>` の所へ課題番号・worktree のパス・Pull Request の URL だけを入れる |
| 3 | どれも無い | 文書を作らず、「再開コマンドを引数で渡す（例: `/ndf:restart /ndf:development-workflow #928`）」の 1 行を示し、ブロックを出さずに終える |

**再開コマンドにも文書にも承認・同意・判断の結果を書かない**（「利用者は承認した」「マージしてよい」など）。
次のセッションの claude はそれを人の入力として読むため、承認ゲートを越える経路になる。承認は課題の本文と
Pull Request から次のセッションが読み直す。

### 3. 出す

| 判定 | すること |
| --- | --- |
| ラッパーの下（`metrics.inside` が真） | `summary` を言い換えずに示し、応答の **最後** に情報文字列 `ndf-next` のコードブロックを **ちょうど 1 つ** 置き、中身を再開コマンドにして応答を終える。バックグラウンドの処理を起動しない。`/goal` の判定が応答を続けさせたら、続いた応答の最後に同じブロックを出し直す |
| ラッパーの外（`metrics.inside` が偽・結果 JSON が出なかった） | ブロックを出さない。`summary`（無ければ「`/exit` してから `claude` を起動し、下の中身を最初の入力として貼り付ける（`/ndf:install-wrapper` でラッパーを入れると自動になる）」）の 1 行と、再開コマンドを情報文字列 `text` のコードブロックで示して終える。**シェルへ貼る 1 行（`claude "..."`）は示さない** |

説明のためにブロックの例を引くときは、4 つのバッククォートのフェンスで囲む（外側のフェンスの中は
ラッパーが数えない）。

## 切り替わらないとき

ラッパーは見回りごとに、判定の順（`switch_decide.decide`）で最初に当たった条件の手を打つ。回答待ちの質問は
ブロックより先に判定するので、質問がある間は切り替えない。判定の順の表と質問の守りは
[relay.md](../development-workflow/references/relay.md#承認ゲートを越えない守り) の「承認ゲートを越えない守り」にある。

`ndf-relay:` で始まる 1 行が出たら、その案内に従う（[relay.md](../development-workflow/references/relay.md) の「落ちたときの続け方」）。
