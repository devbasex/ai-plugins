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
  - "plugins/ndf/tests/support/relay_children.py"
  - "plugins/ndf/tests/support/relay_mac_fakes.py"
  - "plugins/ndf/tests/support/relay_shared_store.py"
  - "plugins/ndf/tests/domains/loop/**"
  - "plugins/ndf/tests/core/plan/**"
  - "plugins/ndf/tests/route/**"
  - "plugins/ndf/tests/core/test_design_results.py"
  - "plugins/ndf/tests/core/test_durable*.py"
  - "plugins/ndf/tests/core/format_source_hash.txt"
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

中継が起動するラッパーの会話とレーンは、起動を依頼した環境を、Redmine の API キーなどの秘密も含めてそのまま受け継ぐ。外す変数とその理由は [秘密の受け渡し](external-services.md#秘密の受け渡し) にある。

### 工程の定義を確かめる回数

工程の定義は、使う前に規約のスキーマで形を確かめる。`ndf progress` は状態を見るたびに、スプリントごとに保存した定義のスナップショットを読み直すので、毎回確かめると待ち時間の多くを同じ確かめに使ってしまう。そこで、確かめる中身は変えずに回数だけを減らす。

- 配布した定義はモードごとに、保存したスナップショットは同じ中身ごとに、形の確かめを 1 プロセスに 1 回にする。中身が違えば確かめ直し、壊れたスナップショットは読むたびに断る
- 工程の入力と出力の検証器は、規約のファイルを `$id` で引く登録簿を共有する。すべてのファイルを 1 つのスキーマに埋め込むと、参照を解くたびに全体をたどり直すためである

### 中継を残す理由

この文書のほかの仕組みと違い、中継は 12 系でも消さない。人の会話は、文脈の上限・利用上限・NDF の更新のたびに起動し直しが必要で、`ndf run` の AI も中継のアカウントの登録簿から起動先を選ぶためである。質問の転送（`ask-forward`）・作業の件数（`relay-busy`）・キャッシュの起床も、中継の下の会話を失わずに切り替え、待たせるための部品なので、中継と一緒に残す。

`ndf run` 自体は中継の下で動かない。会話が止まっても進むことと新しいバージョンへ移ることは、中継でなく `--detach` の tmux の中の繰り返しが受け持つ（[会話と分離して動かす](run.md#会話と分離して動かす)）。工程ごとに AI を起動し直すので、会話を引き継ぐ仕組みを必要としないためである。

## アカウントの選び方

登録済みアカウントは、中継の会話も `ndf run` の AI の起動も、`account_decide.choose` の 1 つの判断で選ぶ。基準は、止まらずに開発でき、7 日の上限を余さず使い切ることである。

- **7 日の窓のリセットの早いものから使う。** 7 日の窓は予算で、リセットで残りが捨てられるためである。5 時間の窓は速さの制限なので、起動の見込みの量が入りきるかの確かめにだけ使う。入りきるアカウントを入りきらないものより先に置き、明示の名前（環境変数と `ndf relay account use` の指定）はそれぞれの側の先頭に置く
- **見込みの量は起動の種類で変える。** `ndf run` の 1 回の呼び出しは小さく、直接対話の会話 1 本は大きい。値は `contracts/limits/relay.launch-need.json` の 1 か所にあり、使用量の記録と使用率の前後の差から測れるまでの既定値である。同時に動いている起動は、使用の届けが持つ起動の種類で数えて見込みに足す。届けが生きているかは [記録したプロセスの見分け](install.md#記録したプロセスの見分け) で決め、終わったものは数えない。登録簿を共有するほかのコンテナの起動も同じように数える（[登録簿をコンテナの間で共有する](#登録簿をコンテナの間で共有する)）。呼び出しは残りの少ないアカウントを使い切り、会話は残りに入らなければ別のアカウントで始まる
- **動いている会話は、上限に当たるまで替えない。** 上限の手前で替えると窓の残りを捨て、止めてよい時点を待つ手間もかかるためである。見回りで替えるのは、従量の接続から登録済みアカウントへ戻せるときだけである。`ndf run` は呼び出しごとに起動し直すので、そのたびに並びの先頭を選ぶ（[AI を起動するアカウント](run.md#ai-を起動するアカウント)）
- **付与のある API キーは、`ndf run` だけが同じ並びで使う。** 付与の有効期限を 7 日の窓のリセットの代わりに置く。直接対話の会話では、会話の長さで費用が膨らみ付与の額を超えうるので、今までどおり登録済みアカウントが使えないときの復帰先にだけ使う。残りの数え方と外す条件は [AI を起動するアカウント](run.md#ai-を起動するアカウント) にある
- **消費は管理用のプロファイルで読む。** API キー自身では組織の消費を読めないので、`ant` CLI で組織の管理者としてサインインし、キーの一覧と消費だけを読む。`ant` はサインインしたプロファイルを既定にするので、設定の保存先をアカウントの保存先の下に分け、利用者の `ant` の既定を管理の権限に替えない。`ant` が無ければ導入のコマンドを示して止まり、利用者が同意したときだけ入れる。使えないマシンでは Admin API キーで代える
- **人の操作で直るキーは知らせる。** 付与の期限切れとサインイン切れは待っても直らないので、一覧と `ndf run` とラッパーの起動で、打つコマンドを添えて 1 行で出す。ラッパーの起動は通信で遅らせず、登録簿と最後に読んだ結果だけで判断する

一覧（`ndf relay account list`）は、JSON の行に窓ごとの使用率とリセットの時刻（UTC）を持ち、端末では 80 桁に収まる表で出す。行は起動に使う順に並べ、上限のものとリセットの分からない行（使用率を取れなかったもの・従量の接続・付与の残りの無い API キー）を後ろに置く。列は 5 時間と 7 日の窓のリセットを分けて持ち、5 時間の窓のリセットと取得時刻は時分、7 日の窓のリセットは月日時分で出す。次にどれが使われ、それぞれの窓がいつ戻るかを表だけで読めるようにし、列を増やして表を折り返させないためである。メールアドレスと種類は JSON にだけ置き、取れなかった理由は理由のある行だけ表の下に出す。並びの細部と項目・状態の一覧は [アカウントの手順](../../../plugins/ndf/skills/development-workflow/references/relay-accounts.md) にある。

### 登録簿をコンテナの間で共有する

複数のコンテナが 1 つの登録簿をボリュームで共有し、同じアカウントを同時に使える。コンテナごとに登録を分けると、コンテナの数だけログインが必要になり、ほかのコンテナで動いている起動を見込みに数えられないためである。

- **使用中のアカウントは、どのコンテナからも登録し直しと削除を断る。** ほかのコンテナの起動が使っていれば、そのホスト名を断る理由に出す。人がどこの会話を終えればよいかを、pid では探せないためである
- **ほかのコンテナの起動は、届けの更新の時刻で見分ける。** 見分け方と期限は [記録したプロセスの見分け](install.md#記録したプロセスの見分け) にある。更新では時刻だけを進め、中身を書き直さない。登録の排他を待たせず、終わって消えた届けを作り直さないためである
- **コンテナのホスト名は別々にする。** 同じ名前では、ほかのコンテナの届けを自分のホストのものとして pid で読み、使用中の届けを消しうる
- **残る隙間。** コンテナが落ちると、その届けは期限まで使用中に見える。届けを書いたプロセスだけが落ちて AI が残ると、期限の後はほかのコンテナから終わったものに見える。更新の時刻を進めるのは、届けを書いたプロセスだけだからである

## 異常系

止まったときは、記録から `ndf progress next` が続きの手を返す。設計 PR のレビューが延長の枠を使い切って止まったときは、結果の `metrics.recovery` が続け方の選択肢と推奨を持つ。AI は利用者に問わずに推奨（上限を上げて再開する）を選んで `ndf progress recover` を打ち、経路 `ai` で選んだ理由を記録する。未解決の指摘も未完了の検査も無ければ、先に責了で終えられるかを確かめる。上限を上げるのは戻せる設定の変更で、人へ聞く操作に当たらないためである。承認の後に PR の head や承認資料が変わっていれば、承認を待ちへ戻す。DB は 1 日に 1 回検査してバックアップを取る。

並列の計画は、行を始めるレーンを起動する前に、作業場所の置き場と DB の置き場のディスクの空きを確かめる（下限の決め方は [作業場所の用意と片付け](worktree.md#ディスクの空き)）。下回れば起動せずに待たせ、起動の失敗には数えない。待たせている間は `disk_low` のリクエストを 1 件だけ開いてオーガナイザーへ知らせ（閉じられても待ちが続けば開き直す）、空きが戻って行を始める起動を打ち終えたら自分で閉じる。人が閉じ忘れても、計画の完了を妨げないためである。続きの起動と止める手は確かめない。走っている作業を空きのために止めると、作りかけの状態が残るためである。下限の設定の形が違えば、打ち直しても同じなので起動の失敗にし、空きを読めなければ `run.log` に残して起動する。

## 決めたことと理由

- **新しい機能を足さない。** 2 つの仕組みが並ぶ間の費用を抑えるためである。直すのは、使い続けるうえで止まる不具合だけにする
- **置き換える先。** 12.1 で、急ぎの直し・軽い変更・標準・厳格の工程を、`ndf run` の工程の定義（`contracts/workflow/run/`）にデータとして足す。承認は、リポジトリのフェーズの設定で必要な所にだけ置く。その後の 12.x で、この文書の `covers:` のコードと Skill を消す（[実装計画](../plan.md)）
- **耐久実行の部品（`core/durable*.py`）は消さない。** `ndf run` の記録も同じ部品で DBOS を扱う（[自動開発の記録と再開](run.md#記録と再開)）。混雑のリトライ・失敗したステップからの流し直し・形の違う実行の分け方を、2 つの仕組みで別々に持たないためである
- **形の番号の上げ忘れは、耐久ワークフローの関数のソースのハッシュで見つける。** 途中の実行は形の番号が同じときだけ回復するので、呼び出しの順を変えて番号を上げ忘れると、前の形の記録を新しい処理で流してしまう。関数を変えるとテストが落ちるので、番号を上げるか、呼び出しの順が変わらないと判断してから、ハッシュを作り直す。ハッシュはコードに書かず、生成したファイル（`tests/core/format_source_hash.txt`）に分ける。関数を変えた PR どうしが衝突しても、[AI を呼ばずに作り直せる](run.md#生成物の衝突) ようにするためである
- **一度に消さない。** 12.1 の工程が代わりに動く前に消すと、初期開発のほかのフェーズのリポジトリが開発を進められなくなる
