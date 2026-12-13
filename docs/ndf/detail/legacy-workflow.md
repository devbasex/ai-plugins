---
covers:
  - "plugins/ndf/contracts/templates/**"
  - "plugins/ndf/contracts/workflow/*.json"
  - "plugins/ndf/contracts/workflow/dsl/**"
  - "plugins/ndf/contracts/workflow/modes/**"
  - "plugins/ndf/contracts/workflow/stages/**"
  - "plugins/ndf/src/ndf/progress/**"
  - "plugins/ndf/src/ndf/domains/relay/**"
  - "plugins/ndf/src/ndf/domains/loop/**"
  - "plugins/ndf/src/ndf/domains/materials/**"
  - "plugins/ndf/src/ndf/core/plan/**"
  - "plugins/ndf/src/ndf/core/route/**"
  - "plugins/ndf/src/ndf/core/refs/**"
  - "plugins/ndf/src/ndf/core/acceptance_port.py"
  - "plugins/ndf/src/ndf/core/actors.py"
  - "plugins/ndf/src/ndf/core/approval_words.py"
  - "plugins/ndf/src/ndf/core/design_results.py"
  - "plugins/ndf/src/ndf/core/durable*.py"
  - "plugins/ndf/src/ndf/core/issue_docs.py"
  - "plugins/ndf/src/ndf/core/loop.py"
  - "plugins/ndf/src/ndf/core/requirements_*.py"
  - "plugins/ndf/src/ndf/core/run_trailer_decide.py"
  - "plugins/ndf/skills/development-workflow/**"
  - "plugins/ndf/skills/decision-request/**"
  - "plugins/ndf/tests/skills/test_schema_refs.py"
  - "plugins/ndf/skills/implementation-plan/**"
  - "plugins/ndf/skills/install-wrapper/**"
  - "plugins/ndf/skills/issue-plan-strategy/**"
  - "plugins/ndf/skills/plan-to-spec/**"
  - "plugins/ndf/skills/progress-tracking/**"
  - "plugins/ndf/skills/restart/**"
  - "plugins/ndf/tests/progress/**"
  - "plugins/ndf/tests/domains/relay/**"
  - "plugins/ndf/tests/domains/loop/**"
  - "plugins/ndf/tests/core/plan/**"
  - "plugins/ndf/tests/route/**"
  - "plugins/ndf/tests/core/test_design_results.py"
  - "plugins/ndf/tests/core/test_durable*.py"
  - "plugins/ndf/tests/core/test_issue_docs.py"
  - "plugins/ndf/tests/core/test_requirements_*.py"
---

# 会話で進める開発の工程（置き換えて消す）

11 系の開発の流れである。AI の会話が `ndf` のサブコマンドを打って工程を進め、プログラムが記録と承認でそれを見張る。12.0.0 では、初期開発のほかのフェーズのリポジトリのために残す。新しい機能は足さない。要求は [要求定義書](../requirements.md) の「13.」、置き換える理由は [設計書](../design.md) の「古い仕組みを改造せず、横に新しく作る」にある。

## 今の姿

```mermaid
flowchart LR
    S["development-workflow<br/>モードを決める"] --> P["ndf progress<br/>工程の状態"]
    P --> PL["ndf plan・ndf route<br/>プランを流す"]
    PL --> G["ndf answer<br/>承認ゲート"]
    P --> L["ndf lanes<br/>レーンを並べる"]
    L --> R["ndf relay<br/>会話の中継"]
```

| 部品 | 場所 | 役割 |
| --- | --- | --- |
| 入り口と手順 | `development-workflow` ほかの Skill | 変更からモード（`light`・`standard`・`documentation`・`operation`・`legacy-refactor`）を決め、工程を順に起動する |
| 工程の定義 | `contracts/workflow/` | 工程（要求・設計・実装・PR・リリースなど）、モードごとの工程の並び、承認ゲートの語、スプリントのフェーズ |
| プランのひな形 | `contracts/templates/`・`core/route/` | リクエストの種類からプランのひな形を選んで埋める |
| 工程の状態 | `progress/` | ステートマシンを SQLite（Factory では PostgreSQL）に事象の追記で持つ。承認ゲートの質問と回答、レーンのリリース |
| プランの実行 | `core/plan/`・`core/durable*.py`・`core/refs/` | プランのステップを打ち、DBOS で途中から再開する。前の工程の成果を参照で解く |
| 開発ループ | `domains/loop/` | 周ごとに Issue を選び、モードを決め、スプリントを流して締める |
| 会話の中継 | `domains/relay/` | 会話の切れ目で次のセッションへ切り替え、利用上限に当たればアカウントを替えて起動し直す |
| モードの材料 | `domains/materials/` | モードを決める材料を集める |

## 主な流れ

1. 利用者が会話で頼むと、AI が `development-workflow` を読んでモードを決め、スプリントの状態を作る
2. 工程ごとに `ndf progress next` が次の手を返し、AI がそれを打つ。工程の多くはプランとして `ndf plan` が流す
3. 設計とリリースの前で、工程は承認ゲートの待ちに入る。人の回答を `ndf answer` が記録し、そこから進む
4. 会話が長くなるか利用上限に当たると、中継が引き継ぎ文書を書いて新しいセッションへ切り替える

登録したアカウントの一覧（`ndf relay account list`）は、JSON の行に窓ごとの使用率とリセットの時刻（UTC）を持ち、端末では 80 桁に収まる表で出す。表は名前・使用率・状態・次のリセット・取得時刻に絞り、時刻は利用者の時間帯で年月日時分まで出す。次のリセットは、上限の行なら上限に当たった窓のもの、ほかは早く来る窓のもので、いつ打ち直せるかを表だけで読めるようにする。メールアドレスと種類は JSON にだけ置き、取れなかった理由は理由のある行だけ表の下に出す。列を増やすと表が折り返して読めなくなるためである。項目と状態の一覧は [アカウントの手順](../../../plugins/ndf/skills/development-workflow/references/relay-accounts.md) にある。

中継が起動するラッパーの会話とレーンは、起動を依頼した環境を、Redmine の API キーなどの秘密も含めてそのまま受け継ぐ。外す変数とその理由は [秘密の受け渡し](external-services.md#秘密の受け渡し) にある。

## 異常系

止まったときは、記録から `ndf progress next` が続きの手を返す。設計 PR のレビューが延長の枠を使い切って止まったときは、結果の `metrics.recovery` が続け方の選択肢と推奨を持つ。AI は利用者に問わずに推奨（上限を上げて再開する）を選んで `ndf progress recover` を打ち、経路 `ai` で選んだ理由を記録する。未解決の指摘も未完了の検査も無ければ、先に責了で終えられるかを確かめる。上限を上げるのは戻せる設定の変更で、人へ聞く操作に当たらないためである。承認の後に PR の head や承認資料が変わっていれば、承認を待ちへ戻す。DB は 1 日に 1 回検査してバックアップを取る。

並列の計画は、行を始めるレーンを起動する前に、作業場所の置き場と DB の置き場のディスクの空きを確かめる（下限の決め方は [作業場所の用意と片付け](worktree.md#ディスクの空き)）。下回れば起動せずに待たせ、起動の失敗には数えない。待たせている間は `disk_low` のリクエストを 1 件だけ開いてオーガナイザーへ知らせ（閉じられても待ちが続けば開き直す）、空きが戻って行を始める起動を打ち終えたら自分で閉じる。人が閉じ忘れても、計画の完了を妨げないためである。続きの起動と止める手は確かめない。走っている作業を空きのために止めると、作りかけの状態が残るためである。下限の設定の形が違えば、打ち直しても同じなので起動の失敗にし、空きを読めなければ `run.log` に残して起動する。

## 決めたことと理由

- **新しい機能を足さない。** 2 つの仕組みが並ぶ間の費用を抑えるためである。直すのは、使い続けるうえで止まる不具合だけにする
- **置き換える先。** 12.1 で、急ぎの直し・軽い変更・標準・厳格の工程を、`ndf run` の工程の定義（`contracts/workflow/run/`）にデータとして足す。承認は、リポジトリのフェーズの設定で必要な所にだけ置く。その後の 12.x で、この文書の `covers:` のコードと Skill を消す（[実装計画](../plan.md)）
- **耐久実行の部品（`core/durable*.py`）は消さない。** `ndf run` の記録も同じ部品で DBOS を扱う（[自動開発の記録と再開](run.md#記録と再開)）。混雑のリトライ・失敗したステップからの流し直し・形の違う実行の分け方を、2 つの仕組みで別々に持たないためである
- **一度に消さない。** 12.1 の工程が代わりに動く前に消すと、初期開発のほかのフェーズのリポジトリが開発を進められなくなる
