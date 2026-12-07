# 並列開発計画: 回答の後に起動し直したレーンの conductor にも、行を始めたときと同じ目標を付ける（#4261）

これまで、オーガナイザーが回答を記録した後に、耐久ワークフローがレーンの conductor を起動し直していた。その最初の入力には目標（`/goal`）の行が無く、conductor が最初のターンの終わりで止まっていた（[要求仕様](./issue-4261-requirements.md)）。この設計では、回答の後の起動の入力を組む関数をレーンの起動のモジュールに 1 つ足し、行を始める入力と同じ目標の行を先頭に置き、続けて今と同じコマンドの並びを渡す。採らなかった形は決定の記録に、調べなかった理由は末尾の外部の調査にある。

この文書では、次の語をこの意味で使う。「行」と「目標の行」は別のもので、この文書はこの呼び分けで書く。

| 語 | 意味 |
| --- | --- |
| レーン | 並列開発計画の下で、1 つの中継のラッパーの中の conductor（開発を進める AI）が進める開発の流れ |
| 中継のラッパー | `ndf relay spawn` が起動するプロセス。レーンの conductor（claude の会話）を動かし、入力を渡し、終わったら起動し直す（[relay.md](../plugins/ndf/skills/development-workflow/references/relay.md)） |
| 耐久ワークフロー | 計画を進め、レーンの conductor を中継のラッパーで起動・起動し直す処理（`ndf lanes run`）。落ちた後も計画の記録から続ける（[parallel.md](../plugins/ndf/skills/development-workflow/references/parallel.md)） |
| 行（レーンの行） | レーンが順に進める作業の単位。各行はスプリントか開発ループである |
| 目標の行 | conductor へ渡す最初の入力の先頭に置く 1 行（`/goal /ndf:development-workflow <Skill の引数> -- <終わりの条件>`）。Claude Code の目標（`/goal`。ターンの終わりごとに条件を確かめ、満たすまで作業を続けさせる機能）を付ける |
| 前置き | 目標の行の Skill の名前の前に付く、プラグインの名前空間（`ndf:`）。NDF のプラグインの定義（`plugin.json` の `name`）から `identity.load().prefix` が読む |
| 引き継ぎ（takeover） | 開発ループの行で、消えた会話が持っていたループのオーナーのキーを、起動し直した conductor の会話へ移すコマンド（`ndf loop start <レーン> --row <ID> --takeover`） |
| MVV の Value | このリポジトリの判断基準（プロジェクトの MVV。バージョン 11。本文は [.ndf/mvv.md](../.ndf/mvv.md)）の Value の番号と文。決定の記録の「根拠」で引く |

## 今の姿

要求仕様書（[issue-4261-requirements.md](./issue-4261-requirements.md)。要求の正本）が、回答の後に起動し直したレーンが目標を持たずに止まった事象を示している。この文書は、回答の後の起動の入力をどこで組み直すかだけを書く。

```mermaid
graph TD
    FI[first_input<br/>起動の入力を選ぶ] -->|中止| CP[prompt<br/>目標なし]
    FI -->|回答の後| RP[prompt<br/>目標なし]
    FI -->|認証の失敗・再開の指示| GP[goal_prompt<br/>目標あり]
    FI -->|行を始める| SP[start_prompt<br/>目標あり]
```

- 耐久ワークフローがレーンを起動するとき、最初の入力は `first_input`（[plan/run.py](../plugins/ndf/src/ndf/progress/plan/run.py)）が起動の理由ごとに選ぶ。回答の後の起動（`act.resume`）は、続け方のコマンドの並び（`resume_commands`）を目標の行を付けない `prompt` へ渡している
- 目標の行は `_goal_line`（Skill の引数）と `GOAL_END`（終わりの条件）から組む（[lane/launch.py](../plugins/ndf/src/ndf/progress/lane/launch.py)）。行を始める入力（`start_prompt`）は、Skill の引数をスプリントの行なら `#<Issue の番号>`、開発ループの行なら `--loop <レーン>` にする（`_workflow_args`）
- **根本原因**: 目標の行を付ける関数は、行を始める入力の `start_prompt` と、認証の失敗の後の入力の `goal_prompt` の 2 つだけである。回答の後の起動の分岐だけが、目標の行を付けない `prompt` を直接呼んでいる
- 同じ形の箇所が 2 つある。どちらも直さない
  - 動いている会話へ回答の 1 行を入力する経路（[plan/deliver.py](../plugins/ndf/src/ndf/progress/plan/deliver.py) の `answer_line`）も、同じ `resume_commands` を使う。会話の目標は付いたまま残るため直さない（要求仕様の「含まない」）
  - 認証の失敗の後の入力（`goal_prompt`）は、スプリントの行の Skill の引数を空にしており、`#<Issue の番号>` を持たない。この設計では変えない（決定 2）

## 文脈と制約

- 続けるコマンドの並びは変えない（受け入れ条件 3）。並びは `row resumed` の後に工程を続けるコマンドで、開発ループの行で引き継ぎが必要なときは引き継ぎを先頭に置く
- 中止の指示の後の起動の入力は、目標の行を持たないまま残す（受け入れ条件 4）
- 目標の行の 1 行目の形（`/goal /<前置き>development-workflow`）は、hook（`guards.unattended`）が conductor の起動と読むため変えない
- 目標の終わりの条件の文面は、待ちの間にターンを終えられるようにする #5350 の設計（[issue-5350-design.md](./issue-5350-design.md)）が変える。この設計は `GOAL_END` を読むだけで、文面に触れない

## 解き方の全体像

この設計では、回答の後の起動の入力を組む関数 `resume_prompt` をレーンの起動のモジュールに足し、`first_input` の回答の後の分岐はそれを呼ぶ。

```mermaid
graph TD
    FI[first_input] -->|中止| CP[prompt<br/>目標なし]
    FI -->|回答の後| RS[resume_prompt<br/>目標あり]
    FI -->|認証の失敗・再開の指示| GP[goal_prompt<br/>目標あり]
    FI -->|行を始める| SP[start_prompt<br/>目標あり]
```

この設計では、次のようにする。

- `resume_prompt` は、行を始める入力と同じ `_goal_line(_workflow_args(lane, row))` と `GOAL_END` を先頭に置く。続けて `resume_commands` の並びを `prompt` で渡す
- 目標の行を組む部品（Skill の引数と終わりの条件）は、行を始める入力と同じ関数を使う。#5350 で終わりの条件を変えると、回答の後の起動にも同じ条件が付く
- 中止の入力と、動いている会話へ回答を入力する経路は変わらない

## 決定の記録

### 決定 1: 目標の行の組み方を 1 か所に保つため、回答の後の入力を組む関数をレーンの起動のモジュールに足す

- 質問: 回答の後の起動に目標の行を付ける処理を、どこに置くか
- 選んだ案: レーンの起動のモジュール（[lane/launch.py](../plugins/ndf/src/ndf/progress/lane/launch.py)）に `resume_prompt(plan, lane, row, sprint_id, loop, takeover)` を足す。先頭は `start_prompt` と同じ `_goal_line(_workflow_args(lane, row))` と `GOAL_END` で組む。`first_input` は回答の後の分岐でこれを呼ぶ
- 理由: 目標の行を組む部品が同じモジュールにそろい、行を始める入力・認証の失敗の後の入力・回答の後の入力が同じ部品から作られる。`first_input` は起動の理由を選ぶだけになり、目標の行の形を知らない
- 採らなかった案: `first_input` の中で `_goal_line` と `GOAL_END` を連結する（目標の行の形を計画の側のモジュールにも持つことになる。終わりの条件を変えたときに 2 か所を見ることになる）
- 採らなかった案: `goal_prompt` に回答の後のコマンドの並びを渡す引数を足す（`goal_prompt` は止まった所から `progress next` で続ける関数である。`row resumed` を打つ並びと役割が違い、引数で分岐を持つことになる）
- 代償: レーンの起動のモジュールの公開の関数が 1 つ増える
- 根拠: Value 11（MVV バージョン 11）。Value 11「重複と冗長が無い」の「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」に当たる。起動の入力で共有する目標の行の組み方を 1 か所に置くため、既存の組み立て部品（`_goal_line`・`_workflow_args`・`GOAL_END`）を使う

### 決定 2: 回答の後の起動の範囲に絞るため、認証の失敗の後の入力の Skill の引数は変えない

- 質問: 認証の失敗の後の入力（`goal_prompt`）が、スプリントの行で `#<Issue の番号>` を持たない点も合わせて直すか
- 選んだ案: 直さない。`resume_prompt` だけが `_workflow_args` を使う
- 理由: 要求仕様の受け入れ条件と対象範囲は回答の後の起動だけで、認証の失敗の後の入力で、レーンが止まったという報告は無い。`goal_prompt` は目標の行を持っており、条件を満たすまで止まらない
- 採らなかった案: `goal_prompt` も `_workflow_args` に寄せる（呼び出しの引数が変わり、報告の無い経路の振る舞いを変える）
- 代償: スプリントの行で、認証の失敗の後の目標の行と、行を始める・回答の後の目標の行の Skill の引数が違ったまま残る
- 根拠: Value 9（MVV バージョン 11）。Value 9「責務の分かれた設計で作られる」の「まだ要らない仕組みは先回りして作らず、後から足せる土台に留める」に当たる。止まったという報告の無い経路の振る舞いを、この直しの中で先回りして変えない。直す範囲そのものは要求仕様の対象範囲が決めたもので、MVV の文から決めたものではない

## 影響と危険

- **働く範囲**: 並列開発計画を使う、利用先のどのリポジトリでも働く（NDF のレーンの起動の入力が変わる）
- **プロジェクトごとに違うもの**: 無い。目標の行の前置き（`ndf:`）は、今と同じくプロジェクトの設定ではなく NDF のプラグインの定義から読む
- **当たるモード**: 並列開発計画のレーンで動く、すべてのモードのスプリントの行と開発ループの行
- 同じファイルを触る別の変更: #5350 の設計が同じ [lane/launch.py](../plugins/ndf/src/ndf/progress/lane/launch.py) の `GOAL_END` を変える。この設計は `GOAL_END` を参照するだけである。同じファイルでも、変える関数・定数は重ならない
- 起動の入力が長くなる。目標の行の分（約 150 文字）だけ増えるが、中継のラッパーへ引数で渡す長さの上限には当たらない（行を始める入力が同じ長さで今も通っている）

## テスト設計

| 受け入れ条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1 | スプリントの行で回答の後の起動の入力を組むと、先頭が行を始める入力と同じ目標の行（`/goal /<前置き>development-workflow #<Issue の番号> -- <GOAL_END>`）である | 回答の後の分岐を `prompt` に戻す・Skill の引数を空にする |
| 2 | 開発ループの行で回答の後の起動の入力を組むと、先頭が `--loop <レーン>` の目標の行である | `_workflow_args` を使わずにスプリントの形で組む |
| 3 | 条件 1・2 の入力の目標の行の後のコマンドの並びが、`resume_commands` の並び（引き継ぎがあれば先頭）と一致する | `row resumed` を落とす・引き継ぎの位置を入れ替える |
| 4 | 中止の指示の後の起動の入力は、目標の行を持たない | 中止の分岐にも目標の行を付ける |
| 5 | 実地: 回答を 1 回返して起動し直したレーンの画面に `/goal active` が出る | （リリース後に、オーガナイザーか利用者が画面を見て確かめる） |

## どこを変えるか

詳細設計はこのセクションに畳む。新設する関数 1（`resume_prompt`）・シグネチャを変える関数 0 のため。

| ファイル | 変える中身 | 決定 |
| --- | --- | --- |
| `plugins/ndf/src/ndf/progress/lane/launch.py` | `resume_prompt(plan: str, lane: str, row: LaneRow, sprint_id: str, loop: Optional[str] = None, takeover: bool = False) -> str` を新設する。入力は計画の名前・レーン・回答の後に続ける行・その行のスプリントの ID・開発ループの名前（スプリントの行なら None）・引き継ぎを並べるか。返りは `start_prompt` と同じ形の文字列で、`_goal_line(_workflow_args(lane, row))`・`GOAL_END`・`prompt(plan, lane, resume_commands(sprint_id, loop, takeover))` をこの順につなぐ。例外を自分では投げない。`identity.load()` が NDF のプラグインの定義を読めないときの失敗は、`start_prompt` と同じく呼び出し元へそのまま上げる | 1 |
| `plugins/ndf/src/ndf/progress/plan/run.py` | `first_input` の回答の後の分岐（`act.resume is not None`）だけを、`launch.prompt(…resume_commands…)` から `launch.resume_prompt(view.name, act.lane, row, act.resume, loop, takeover)` に替える。シグネチャ・中止の分岐・認証の失敗の後の分岐・行を始める分岐は変えない | 1、2 |
| `plugins/ndf/tests/progress/test_lane_launch.py` | テスト設計の 1〜3（スプリントの行と開発ループの行の目標の行、目標の行の後のコマンドの並び、引き継ぎがあるときの並び） | — |
| `plugins/ndf/tests/progress/test_plan_run_relaunch.py` | テスト設計の 1・4（`first_input` が回答の後の起動で目標の行を先頭に持ち、中止の後の起動では持たない） | — |

`resume_prompt` は引数に `row` と `sprint_id` を両方持つ。目標の行の Skill の引数を行から（`_workflow_args`）組み、続けるコマンドの並びを回答を受けたスプリントの ID（`act.resume`）から組むためである。どちらも `first_input` が既に読んでいる値で、`resume_prompt` の中で計画の記録を読み直さない。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4261 | 実装する | — | `plugins/ndf/src/ndf/progress/lane/launch.py::resume_prompt`、`plugins/ndf/src/ndf/progress/plan/run.py::first_input`、`plugins/ndf/tests/progress/test_lane_launch.py`、`plugins/ndf/tests/progress/test_plan_run_relaunch.py` |

## 外部の調査

省く: 既存の形の延長（行を始める入力が使う目標の行の部品を、回答の後の起動の入力でも呼ぶ）で、外部の判断を必要としない。
