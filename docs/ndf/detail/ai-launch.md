---
covers:
  - "plugins/ndf/agents/**"
  - "plugins/ndf/contracts/worker/**"
  - "plugins/ndf/src/ndf/core/worker*.py"
  - "plugins/ndf/src/ndf/adapters/agents.py"
  - "plugins/ndf/src/ndf/adapters/claude*.py"
  - "plugins/ndf/src/ndf/adapters/cli.py"
  - "plugins/ndf/src/ndf/adapters/cli_floor.py"
  - "plugins/ndf/src/ndf/adapters/experiment_rows.py"
  - "plugins/ndf/src/ndf/adapters/launch_*.py"
  - "plugins/ndf/src/ndf/adapters/llm.py"
  - "plugins/ndf/src/ndf/adapters/model_*.py"
  - "plugins/ndf/src/ndf/adapters/run_log.py"
  - "plugins/ndf/src/ndf/adapters/training*.py"
  - "plugins/ndf/src/ndf/adapters/transcript.py"
  - "plugins/ndf/skills/external-ai/**"
  - "plugins/ndf/skills/launch-config/**"
  - "plugins/ndf/tests/adapters/test_claude*.py"
  - "plugins/ndf/tests/adapters/test_cli_*.py"
  - "plugins/ndf/tests/adapters/test_launch_*.py"
  - "plugins/ndf/tests/adapters/test_training*.py"
  - "plugins/ndf/tests/core/test_worker*.py"
  - "plugins/ndf/tests/worker/**"
---

# AI の起動

NDF のプログラムから AI（主に `claude -p`）を起動し、決まった形の回答を受け取る。呼び出しごとに許す操作を決め、起動してよいかを起動の直前に確かめる。

## モジュールの構成

| まとまり | 主なモジュール | 責務 |
| --- | --- | --- |
| `claude -p` の起動 | `claude.py`・`claude_precheck.py`・`claude_gate.py` | 権限ごとの引数を組み、起動し、回答を読む。期限を超えたらプロセスの組ごと止める |
| 起動の前置き | `launch_slot.py`・`training*.py`・`cli_floor.py` | 学習に使わない設定か、メモリの空きがあるか、CLI が古すぎないかを確かめる |
| 判断の呼び出し | `llm.py` | Tool を使わせずに選択肢か JSON のスキーマで回答させる |
| worker | `core/worker*.py`・`contracts/worker/` | 文書の組み直しと読み手役の確かめを `claude -p` の 1 回に渡し、結果ファイルで受け取る |
| 起動の設定 | `launch_settings.py`・`launch_approval.py`・`launch_candidates.py`・`launch_records.py` | `.ndf/launch.json` の MCP と Tool の追加を、利用者の承認の後にだけ使う |
| モデルの選択 | `model_*.py`・`claude_choice.py`・`experiment_rows.py` | 起動ごとのモデルと effort を、引数・環境変数・設定・実験の表の順で決める |
| 外部の CLI | `agents.py`・`cli.py`・`skills/external-ai/` | codex・kiro・agy を起動して見張る（11 系のレビューの相手役） |
| 記録 | `run_log.py`・`transcript.py`・`claude_usage.py` | 1 回の実行を識別子で追う記録、会話の記録の末尾、アカウントの使用率 |
| 会話の中の役割 | `agents/*.md` | Claude Code のサブエージェントの定義 |

`ndf run` が使うのは `claude -p` の起動と前置き、起動先のアカウントの確かめだけである（[自動開発](run.md)）。worker・起動の設定・モデルの選択・外部の CLI は、会話の中の Skill とレビューのためにあり、置き換えたら消す。

## 権限

起動の権限は `Permission` の 3 つだけで、権限ごとの引数は 1 か所（`permission_args`）が持つ。

| 権限 | 使う所 | 起動の形 |
| --- | --- | --- |
| `judge` | 判断の呼び出し | Tool を使わせない |
| `tools` | `ndf run` のコードと文書の作成 | 渡した Tool だけを読み込んで許し、編集を受ける |
| `full` | Skill を回す worker | 利用者の設定・プラグイン・hook を読み、`--plugin-dir` でこのプラグインを読んで、決めた Tool を許す |

`judge` と `tools` は最小の構成で起動する。設定の読み込み（`--setting-sources ""`）・MCP・スラッシュコマンドを外し、システムプロンプトを差し替える。利用者ごとの設定と Skill で結果が変わらず、読み込みの費用もかからない。どの権限でも、許可を飛ばすフラグ（`--dangerously-skip-permissions`・`bypassPermissions`）は使わない。

## 起動の流れ

```mermaid
flowchart TD
    A[呼び出し] --> T{学習に使わない<br/>設定か}
    T -- いいえ --> R1[起動しない]
    T -- はい --> S{スロットが<br/>空くか}
    S -- 上限まで空かない --> R2[起動しない]
    S -- 取れた --> T2{もう一度<br/>学習の設定}
    T2 -- 変わった --> R1
    T2 -- 同じ --> F{CLI が<br/>下限以上か}
    F -- 古い --> R1
    F -- 以上 --> L[起動して回答を読む]
    L --> V{回答がスキーマに<br/>合うか}
```

- **学習に使わない設定。** アカウントの設定を確かめた記録を、期限と認証の文脈（アカウント・保存先・認証情報の要約）つきで持つ。記録が無い・期限切れ・文脈が違うときは、その場で確かめ直す。確かめられなかった記録も、文脈が変われば（読めなかった認証情報が読めるようになったなど）確かめ直す。同じ文脈のまま確かめ直しても結果は変わらないので、文脈が同じ間は記録のまま断る。学習に使う設定なら、その項目を切って読み直し、それでも切れなければ起動しない
- **確かめに使う認証情報。** 設定ディレクトリの認証ファイルを読み、無ければ macOS では Keychain を読む。`CLAUDE_CONFIG_DIR` があればその設定ディレクトリの項目、無ければ既定の項目である。登録簿のアカウントは資格情報を設定ディレクトリごとの項目にだけ持つので、ここを読まないと確かめられずに起動を断る。別のアカウントの項目や既定の項目では代えない。代えると、起動するアカウントと違うアカウントの設定を確かめることになる
- **登録済み API キーの起動。** ログインのアカウントの設定を見ずに、学習に使わない接続として通す。商用の利用規約が入力を学習に使わないと定めているためである。共有の設定ディレクトリに残る別のログインの記録と取り違えないよう、認証の文脈はキーの名前と世代だけで作る。登録簿を通らない環境変数のキー（`ANTHROPIC_API_KEY` など）は、中継の先が分からないので確かめられないとして断る
- **スロット。** AI の起動 1 つをテストと同じ数え方の重みとして取る（[テスト・CI・マージ](ci.md#同時に動かす数)）。待つ間に学習の設定が変わりうるので、取った後にもう一度確かめる
- **CLI の下限。** 実際に起動する実行ファイルの `--version` を下限の表（`contracts/domains/cli-floors.json`）と比べる。バージョンを読めないときは 1 行の警告を出して起動を通す
- **回答。** 回答の JSON をスキーマで確かめ直す。合わなければ成功として扱わない

子の環境は NDF の起動の環境を元にし、呼ぶ側が渡した値（起動の選び方の `env`）を上に重ねる。`ndf run` が作業場所ごとの `COMPOSE_PROJECT_NAME` と、登録簿から選んだ起動先のアカウントを AI へ渡すのに使う（[自動開発](run.md#作業場所の-compose-のプロジェクト名)）。

中継のアカウントの確かめ（起動の前の使用の届け・認証の上書きと、利用上限での替え先での 1 回の実行し直し）は、中継のマーカーを受け継いだ起動と、呼ぶ側が登録簿から選んだ起動先を渡した起動（起動の選び方の `chosen`）に当てる。呼ぶ側が登録済み API キーを選んだときも同じで、起動の直前に設定を確かめ直してからキーを渡す。回答には実際に起動したアカウント（替え先で実行し直したら替え先）を載せ、呼ぶ側が記録と次の選び直しに使う（[AI を起動するアカウント](run.md#ai-を起動するアカウント)）。

起動の失敗・期限切れ・前置きで断ったことは、例外でなく「失敗の回答」として理由の種類（`REFUSED`・`NO_SLOT`・`CREDIT_LOW` など）つきで返す。呼ぶ側はその種類で、止まるか待つかを決める。期限を超えたら、AI が動かした Tool の子孫も含めてプロセスの組ごと止める。組は既定で新しく作るので、呼ぶ側への Ctrl+C やシグナルは子に届かない。そのため起動の口は、子を起動した直後にその pid（＝組の番号）を呼ぶ側へ渡し（起動の選び方の `started`）、呼ぶ側が自分の止まる・落ちた後に残った組を止められるようにする（[自動開発](run.md#子のプロセスを止める)）。

## 判断の呼び出し

`llm.py` は、選択肢から 1 つを選ばせるか、任意の JSON のスキーマに合わせて回答させる。回答がスキーマに合わなければ 1 回だけもう一度呼び、なお合わなければ人へ戻す。回答の文から近い選択肢を拾わない。拾うと、AI が回答していない判断を NDF が作ることになる。

## worker

文書の組み直しと読み手役の確かめは、`ndf worker run` が `contracts/worker/` の手順（`document-rebuild.md`・`document-rebuild-gate.md`）に入力を差し込み、`full` の権限で起動する。worker は作業の結果を決まった保存先の結果ファイルに書き、`ndf worker run` はその `status`（`ok`・`gate`・`stopped`）だけで成否を決める。worker の応答の文から成否を読まないのは、文の書き方で結果が変わらないようにするためである。

worker へ渡す規則には、`ndf check` の重複の指摘を名前の付け替えで通さない指示を足す。指示の文は `contracts/worker/copy-dup.md` の 1 か所だけが持ち、起動のたびに読む。サブエージェントの定義でなく規約（`contracts/`）に置くのは、会話の役割の定義を変えても worker の指示が変わらないようにするためである。

## 起動の設定

`full` の起動で MCP や Tool を足すときは、リポジトリの `.ndf/launch.json` に書き、利用者がそのマシンで承認する（`launch-config` の Skill）。この質問は、設定の書き換えの承認ではなく、AI へ権限を与える人にしかできない操作（区分 `ndf-ask:human-action`）として問う。AI が自分に許可を足せないようにするためである。承認の記録は利用者の状態の保存先にだけ置き、リポジトリのファイルを承認の根拠にしない。リポジトリを書き換えられる人が、承認を書き足せないようにするためである。設定を確かめた後に書き換えられても効かないよう、MCP の定義は確かめた中身のコピーを渡す。

## サブエージェント

`agents/` は、会話の中の Claude Code が起動するサブエージェントの定義である。調査・デバッグ・レビューなどの専門の役割を持つ。

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| 学習に使う設定・確かめられない | 起動せず、確かめるコマンド（`ndf training check`）を理由に示す |
| スロットが上限の時間まで空かない | 起動せずに `NO_SLOT` |
| CLI が下限より古い | 起動せず、バージョンと下限を示す |
| 回答の形が違う | 成功として扱わない（`ndf run` ではその Issue が止まる） |
| 承認していない起動の設定 | 起動せず、`launch-config` の Skill を案内する |
| アカウントの利用上限（中継の起動・`ndf run` が起動先を選んだ起動） | 登録済みの替え先で 1 回だけもう一度起動する |
| API キーの残高切れ | 利用上限と分けて `CREDIT_LOW` を返す。待っても戻らないので、次の付与までそのキーを外すかは呼ぶ側が決める（[AI を起動するアカウント](run.md#ai-を起動するアカウント)） |

## 決めたことと理由

- **権限の引数は 1 か所に置く。** 呼ぶ所ごとに引数を組むと、許す範囲が少しずつずれる
- **前置きは起動の口に入れ、呼ぶ側に任せない。** 新しく AI を呼ぶ所を足しても、確かめが漏れない
- **当面は Claude Code だけを使う。** 呼ぶ場所は 1 つなので、後で足せる（[設計書](../design.md#採らなかった案)）
