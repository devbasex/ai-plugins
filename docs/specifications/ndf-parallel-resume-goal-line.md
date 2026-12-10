# 並列開発計画: 回答の後に起動し直したレーンの conductor にも、行を始めたときと同じ `/goal` コマンドを付ける

この文書は、回答の後に耐久ワークフローがレーンの conductor を新しい会話で起動し直すとき、その最初の入力の先頭に、行を始めたときと同じ `/goal` コマンドの行を付ける仕組みを決める。入力の本文の前に `/goal` コマンドの行を付ける関数 `with_goal` をレーンの起動のモジュールに置き、行を始める入力と、回答の後の 2 つの経路の入力がこの関数を使う。この文書は、その仕様・常に成り立つ条件と、そう決めた理由を残す（#4261）。

| 何を読むか | 正本 |
| --- | --- |
| レーンの conductor の手順・耐久ワークフローの全体 | `plugins/ndf/skills/development-workflow/references/parallel.md` |
| 中継のラッパーの起動と入力 | `plugins/ndf/skills/development-workflow/references/relay.md` |
| `/goal` の終わりの条件の文面（待ちの間にターンを終える） | [ndf-parallel-lane-turn-end-while-waiting.md](ndf-parallel-lane-turn-end-while-waiting.md) |
| 一時レーンの起動とレーンの再起動を耐久ワークフローが打つこと | [ndf-parallel-durable-lane-launch.md](ndf-parallel-durable-lane-launch.md) |

## 概要

**例: リリース承認の回答が記録され、耐久ワークフローがレーン `lane-a` の conductor を起動し直す。**

| 順 | 起きること |
| ---: | --- |
| 1 | 耐久ワークフローが、回答の後の起動（`act.resume`）として、続けるコマンドの並び（`row resumed` の後に工程を続けるコマンド）を本文に組む |
| 2 | 実際に起動すると決めた後に、起動先の `bin/ndf`（今導入されている版）を 1 回選ぶ |
| 3 | `with_goal` が本文の前に `/goal /ndf:development-workflow #<Issue の番号> -- <終わりの条件>` を付ける。前置き `ndf:` は選んだ起動先の `plugin.json` から読む |
| 4 | 新しい会話は `/goal` コマンドを持って始まり、最初のターンの終わりで止まらずに工程を続ける |

### 構成要素と責務

| 要素 | 責務 |
| --- | --- |
| `with_goal(lane, row, body, entry=None)`（[lane/launch.py](../../plugins/ndf/src/ndf/progress/lane/launch.py)） | `body` の前に、行を始める入力と同じ `/goal` コマンドの行と終わりの条件（`GOAL_END`）を付ける。`/goal` コマンドの行の組み方を持つ唯一の公開の関数 |
| `_goal_skill_prefix(entry)` | `/goal` コマンドの行の Skill の前置き。`entry` があればその導入先のプラグインの定義の名前から、無ければ自分の版の定義（`identity.load().prefix`）から読む |
| `start_prompt` | 行を始める入力。`entry` を渡さずに `with_goal` で組む |
| `goal_prompt` | 認証の失敗の後と再開の指示の起動し直しの入力。`with_goal` を通さず、自分で `/goal` コマンドの行を組む |
| `launch_lane`（[plan/run.py](../../plugins/ndf/src/ndf/progress/plan/run.py)。経路 1） | 起動の理由ごとの入力（`first_input`）を受け、回答の後の起動なら `_goal_launch` で包む |
| `deliver` と `_relaunch`（経路 2） | 回答・まとめたリリースの結果を返す。動いている会話の質問へ渡せないときは、回答の 1 行を `_relaunch` へ渡し、`_goal_launch` で包んで新しい会話を起動する |
| `_goal_launch` | 経路 1・2 が共有する。起動先（`installed_entry`）を選び、`with_goal` で包んだ入力と起動先を返す |

## 用語

並列開発計画の語（レーン・行・耐久ワークフロー・中継のラッパー）は用語集（[docs/glossary.md](../glossary.md)）にある。この文書では、次の 2 つを呼び分ける。

| 語 | 意味 |
| --- | --- |
| 行（レーンの行） | レーンが順に進める作業の単位。スプリントか開発ループである |
| `/goal` コマンドの行 | conductor へ渡す最初の入力の先頭に置く 1 行（`/goal /<前置き>development-workflow <Skill の引数> -- <終わりの条件>`）。Claude Code の `/goal` コマンド（ターンの終わりごとに条件を確かめ、満たすまで作業を続けさせる機能）を付ける |
| 前置き | `/goal` コマンドの行の Skill の名前の前に付く、プラグインの名前空間（`ndf:`） |

## 背景

回答の後に耐久ワークフローが起動し直したレーンの conductor は、最初の入力に `/goal` コマンドの行が無く、最初のターンの終わりで止まっていた。回答の後の起動し直しは 2 つの経路から起き、どちらの入力も `/goal` コマンドの行を持たなかった。`/goal` コマンドの行を付ける関数は、行を始める入力の `start_prompt` と、認証の失敗の後の入力の `goal_prompt` の 2 つだけだった。

- **`/goal` コマンドの行を付ける所を 1 つにした。** 本文を受け取る関数にしたので、コマンドの並びと回答の 1 行のどちらにも同じ行を付けられる。`first_input` と `deliver` は、どの本文を新しい会話へ渡すかを選ぶだけで、`/goal` コマンドの行の形を知らない。終わりの条件を変えたときに見る所も 1 か所で済む
- **前置きは、起動先として選んだ導入先の `plugin.json` から読む。** 耐久ワークフローは長く動き、プラグインを更新した後も旧版の保存先のコードで動いていることがある。旧版の保存先はプラグインの更新で片付けられることがある。自分の版の定義から読むと、記録済みの回答を受けたレーンが起動に失敗する
- **起動先を選ぶのは、実際に起動すると決めた後の 1 回だけにする。** 別のリポジトリの行を断る場合と、動いているラッパーを見つけて起動しない場合に、起動先を選ぶ `claude plugin list --json` の呼び出しを増やさないためである

## 対象範囲

| 含む | 含まない |
| --- | --- |
| 回答の後の起動（経路 1） | 中止の指示の後の起動の入力（`/goal` コマンドの行を持たないまま） |
| 回答の返送からの起動し直し（経路 2。まとめたリリースの結果も含む） | 動いている会話へ `ndf relay answer` で渡す回答の 1 行（会話の `/goal` が残っているため） |
| 行を始める入力（`start_prompt`。返す文字列は変えずに `with_goal` で組む） | 認証の失敗の後の入力（`goal_prompt`）の Skill の引数 |

## 仕様

### 起動の理由ごとの入力

| 起動の理由 | 入力 | `/goal` コマンドの行 |
| --- | --- | --- |
| 行を始める | `start_prompt` = `with_goal`（前置きは自分の版の定義）＋始めるコマンドの並び | あり |
| 回答の後（経路 1） | `first_input` が返す本文（`resume_commands` の並び）を、`launch_lane` が `_goal_launch` で包む | あり |
| 回答の返送で、質問が無い・入力できない（経路 2） | `deliver` の回答の 1 行（`answer_line`）を、`_relaunch` が `_goal_launch` で包む | あり |
| 動いている会話の質問へ回答する | `answer_line` を `ndf relay answer` で渡す | なし（今の会話の `/goal` が残る） |
| 認証の失敗・再開の指示 | `goal_prompt` | あり（Skill の引数は別の組み方） |
| 中止 | `prompt` | なし |

```mermaid
graph TD
    FI[first_input] -->|中止| CP[prompt<br/>/goal なし]
    FI -->|回答の後| RS[launch_lane が起動先を選んだ後に<br/>with_goal で包む<br/>/goal あり]
    FI -->|認証の失敗・再開の指示| GP[goal_prompt<br/>/goal あり]
    FI -->|行を始める| SP[start_prompt<br/>/goal あり]
    DV[deliver] -->|動いている会話の質問へ| AL[answer_line<br/>/goal なし]
    DV -->|質問が無い・入力できない| RL[_relaunch で with_goal + answer_line<br/>/goal あり]
```

### `/goal` コマンドの行の組み方

`with_goal` は `"{_goal_line(_workflow_args(lane, row), prefix)} {GOAL_END}。{body}"` を返す。

- Skill の引数（`_workflow_args`）は、スプリントの行なら `#<Issue の番号>`、開発ループの行なら `--loop <レーン>` である
- 1 行目の形 `/goal /<前置き>development-workflow` は、hook（`guards.unattended`）が conductor の起動と読むため変えない
- 終わりの条件 `GOAL_END` の文面は、待ちの間にターンを終える仕様（[ndf-parallel-lane-turn-end-while-waiting.md](ndf-parallel-lane-turn-end-while-waiting.md)）が決める。回答の後の 2 つの経路にも同じ条件が付く
- `/goal` コマンドの行の後ろの本文は、呼び手が組んだものをそのままつなぐ。続けるコマンドの並び（開発ループの行で引き継ぎが必要なら引き継ぎを先頭に置き、`row resumed` の後に工程を続ける）と、回答の 1 行（回答・`row resumed`・続け方）は変わらない
- `with_goal` は計画の記録を読み直さない。行（`LaneRow`）はどちらの呼び手も既に読んでいる値を渡す

### 起動先を選ぶ時点

`launch_lane` の判定の順は、`first_input` の呼び出し → 再開の指示の `_relaunch_check` → 続きの起動（`act.continues`）である。起動先を選ぶ `installed_entry` は、続きの起動で実際に起動すると決めた後に `_goal_launch` の中で 1 回だけ呼ぶ。`first_input` が別のリポジトリの行を `Unsupported` で断った場合と、`_relaunch_check` が動いているラッパーを見つけた場合は、起動先を選ばずに返る。

### 常に成り立つ条件

- 新しい会話を起動する入力のうち、中止の後の入力だけが `/goal` コマンドの行を持たない
- 行を始める入力と回答の後の 2 つの経路の入力は、同じ `with_goal` から作られ、`/goal` コマンドの行（Skill の引数・終わりの条件）が一致する
- 回答の後の 2 つの経路の前置きは、起動に使う導入先の定義から読む。耐久ワークフロー自身の版の `plugin.json` は読まない
- 起動しない続きの起動要求では、起動先を選ぶ処理が呼ばれない

### 決定と理由

| 決定 | 理由 |
| --- | --- |
| `/goal` コマンドの行を付ける関数（`with_goal`）をレーンの起動のモジュールに置き、行を始める入力と回答の後の 2 つの経路で使う | 組み立ての部品（`_goal_line`・`_workflow_args`・`GOAL_END`）が同じモジュールにそろい、同じ規則を 1 か所にまとめられる（MVV の Value 11）。回答の後の専用の関数、`answer_line` や `goal_prompt` への引数の追加は、`/goal` コマンドの行の形を 2 か所以上に持つことになるので採らなかった |
| 認証の失敗の後の入力（`goal_prompt`）の Skill の引数は変えない | 止まったという報告の無い経路の振る舞いを、先回りして変えない（MVV の Value 9）。スプリントの行で、`goal_prompt` の Skill の引数は空のまま残り、行を始める入力と違う |

## エラー処理

| 場面 | 振る舞い |
| --- | --- |
| 経路 1 で、起動先の導入先の名前を読めない・行が無い | `with_goal` か `_goal_launch` が `launch.Unsupported` を投げ、`launch_lane` は `{"ok": False, "final": True, "detail": …}` を返して起動しない |
| 経路 2 で、同じ失敗 | `_relaunch` が `{"ok": False, "detail": …}` を返して起動しない |

どちらも、その導入先の `bin/ndf` で起動しても失敗する場合である。

## 運用

- 起動の入力は、`/goal` コマンドの行の分（約 150 文字）だけ長くなる。行を始める入力が同じ長さで通っており、中継のラッパーへ引数で渡す長さの上限には当たらない
- 並列開発計画を使う利用先のどのリポジトリでも働く。プロジェクトごとの設定は無い

## テスト観点

| 観点 | テスト |
| --- | --- |
| スプリントの行で回答の後の起動の入力を組むと、先頭が行を始める入力と同じ `/goal` コマンドの行（`#<Issue の番号>`）である | `plugins/ndf/tests/progress/test_lane_launch.py`・`test_plan_run_relaunch.py` |
| 開発ループの行では `--loop <レーン>` の `/goal` コマンドの行になる | `test_lane_launch.py` |
| `/goal` コマンドの行の後ろに、続けるコマンドの並び（引き継ぎがあれば先頭）がそのまま続く。`start_prompt` の文字列は変わらない | `test_lane_launch.py` |
| 質問が開いていないレーンへ回答を返したとき、まとめたリリースの結果を返したときの起動し直しの入力が `/goal` コマンドの行を先頭に持ち、その後に今の回答の 1 行が続く。動いている会話へ渡す 1 行は `/goal` コマンドの行を持たない | `plugins/ndf/tests/progress/test_plan_run_deliver.py` |
| 中止の指示の後の起動の入力は `/goal` コマンドの行を持たない | `test_plan_run_relaunch.py` |
| 自分の版の `plugin.json` が無く、起動先が別の版の導入先を指すとき、前置きはその導入先の名前から組まれる。名前も読めないときは、経路 1 は `Unsupported`、経路 2 は `ok` が偽 | `test_lane_launch.py`・`test_plan_run_relaunch.py`・`test_plan_run_deliver.py` |
| 別のリポジトリの行の回答の後の起動と、動いているラッパーが見つかった再開の指示では、起動先を選ぶ処理が呼ばれない | `test_plan_run_relaunch.py` |
| 実地: 回答を 1 回返して起動し直したレーンの画面に `/goal active` が出る | リリース後に画面で確かめる |

## 関連リンク

- Issue: https://github.com/devbasex/ai-plugins/issues/4261
- Pull Request: https://github.com/devbasex/ai-plugins/pull/5531
