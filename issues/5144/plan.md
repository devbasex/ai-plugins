# ndf ci queue-setup: 既存のコピーを必須にしているルールセットから必須設定を外す変更 C を、提示・許可・適用できるようにする実装計画（#5144）

受け入れ条件のハッシュ値: #5144=374075386da9

## 関連リンク

- 要求仕様: [requirements.md](./requirements.md)
- 設計書: [design.md](./design.md)、詳細設計書: [design-detail.md](./design-detail.md)
- モード: `standard`（機能追加で、公開インタフェースの `outputs.changes[].kind` に `C` が増え、触るファイルが 9 つあるため）

## 修正対象

詳細設計書の「モジュールマップ」と、構成要素ごとの関数の仕様から転記する。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/ci_setup.py` | C の読み取り（`_Reads`・`_survey_c`・`_retire_scope`・`_c_candidates`・`_c_change`・`_c_items`・`_pinned_flows`・`_emits`・`_c_verdict`・`_c_key`・`_b5_fix` などを新設）、C の対象の解決（`c_recompute`・`c_wanted`・`_c_argv`）、C の書き先の確かめ（`writer_reached`・`ensure_writer`・`_presentable`・`_present_elsewhere`）。`survey_setup`・`_change_out`・`_survey_result`・`present`・`queue_setup`・`_apply_command` などを変える |
| `plugins/ndf/src/ndf/ci_setup_apply.py` | C の適用で対象を `c_wanted` で得て、意図の前と結果の前に書き先を確かめ、書けないときは手元に結果を記録する（`_applied_name`・`_keep_applied`・`_local_applied`・`_result_writable` を新設、`Run`・`apply`・`_already_applied`・`_record_applied`・`_write` を変える） |
| `plugins/ndf/src/ndf/adapters/github_rules.py` | 組織ごとの読み取りを 1 回にする（`OrgListing`・`org_listing`・`org_ruleset_repos`・`default_branch_only` を新設、`_listed_all`・`_by_property`・`_org_repos`・`ruleset_reach`・`_branches_of` を変える）。`with_rules` で空になった必須のチェックの規則を規則ごと外す |
| `plugins/ndf/src/ndf/adapters/github_queue.py` | `rule_workflow_text` が ID と完全名の対応 `full_names` を受け取る |
| `plugins/ndf/contracts/schemas/result.schema.json` | `outputs.changes[]` に `removed` を足し、`outputs.applied.record` の説明を直す |
| `plugins/ndf/skills/release/references/release-workflow.md` | 「merge queue の検査を置く」の 2 を、`queue-setup` で C を提示・許可・適用する手順に直す |
| `plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py` | 読み取り・提示・回答の C の振る舞いと、呼び出しの回数 |
| `plugins/ndf/tests/adapters/test_ci_cli_queue_setup_apply.py` | 適用の C の振る舞いと、手元の結果の記録 |
| `plugins/ndf/tests/adapters/test_github_rules.py` | `with_rules`・`ruleset_reach`・`default_branch_only` |

## タスク分解

分け方と順番の理由: 変更の種類は機能追加なので、最初に今の読み取りの出力を縛る退行テストを置き、C を足しても `--org` の無い読み取りが変わらないことを先に確かめられるようにする。その後は、詳細設計書の依存の向き（`adapters` → `ci_setup` → `ci_setup_apply`）に沿って、下から順に積む。読み取りの使い回しの部品（Task 2）を先に作るのは、C の判定（Task 3）と探索（Task 4）がどれも `_Reads` を通して読むためである。判定を探索より前に分けるのは、回答と適用の計算し直し（Task 6）が判定だけを使い、探索を通らないためである。適用（Task 7）は、対象の解決と書き先の確かめ（Task 6）が作る `c_wanted`・`ensure_writer`・`writer_reached` を呼ぶので、その後に置く。B5 の直し方（Task 5）は、適用（Task 7）の後に行う。B5 の `fix` が「C をすべて適用し」と案内するのは、C を提示・回答・適用できる経路がそろってからでなければならないためである。手順書（Task 8）は、案内する経路がすべてそろってから直す。

### Task 1: 今の読み取りの出力を縛る退行テストを置き、変更の項目に `removed` を足す

- **対象ファイル:**
  - `plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`
  - `plugins/ndf/src/ndf/ci_setup.py`（`_change_out`）
  - `plugins/ndf/contracts/schemas/result.schema.json`
- **変更内容:** 既存のコピーが無いときと `--org` の無いときの読み取りの出力を、`removed: []` が増えることを除いて今と同じだと縛るテストを置く。`_change_out` が A・B の項目に空の `removed` を出す。契約の `outputs.changes[].items` には必須の `removed` を足す（`changes` の説明の「（A・B）」を「（A・B・C）」に直す）
- **満たす受け入れ条件:** 14
- **進め方:** 退行テストを先に置いて今のコードで通ることを確かめ、`removed` を足す契約の検査のテスト（`removed` の無い項目は落ちる）を落ちる状態で書いてから実装する

### Task 2: 1 回の実行の中の読み取りを使い回す部品を作る

- **対象ファイル:**
  - `plugins/ndf/src/ndf/adapters/github_rules.py`（`OrgListing`・`org_listing`・`org_ruleset_repos`・`default_branch_only`・`_listed_all`・`_by_property`・`_org_repos`・`ruleset_reach`・`_branches_of`）
  - `plugins/ndf/src/ndf/adapters/github_queue.py`（`rule_workflow_text`）
  - `plugins/ndf/src/ndf/ci_setup.py`（`_Reads`・`_reach`）
  - `plugins/ndf/tests/adapters/test_github_rules.py`
  - `plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`
- **変更内容:** 組織のリポジトリの一覧と組織の情報を `org_listing` で 1 回だけ読み、`ruleset_reach`・`_org_repos` が読み済みの一覧を受け取れるようにする。ブランチの一覧を読まずに既定ブランチだけを指すかを決める `default_branch_only` を足す。`rule_workflow_text` に省略できる `full_names` を足し、渡さない今の呼び手（`queue_guard`・`ci_plan`）の振る舞いは変えない。`_Reads` で、ルールセットの本体・組織の一覧・固定した定義・アプリの ID を 1 回の実行で 1 回だけ読む。`test_ci_cli_queue_setup.py` は、`_Reads` の使い回し（失敗した読み取りも送り直さない）を縛るために触る（詳細設計の「単体テストの観点」の `_Reads` の行）
- **満たす受け入れ条件:** 無し（設計書の「テスト設計」の費用の行を縛る。受け入れ条件は Task 3 以降が使って満たす）
- **進め方:** 呼び出しの回数を数えるテスト（`listing` を渡すと一覧を読まない、同じルールセットを 2 回求めても `GET` は 1 回）を先に書いて落とし、部品を足して通す

### Task 3: 外す項目を判定する

- **対象ファイル:**
  - `plugins/ndf/src/ndf/ci_setup.py`（`JobChecks`・`_job_checks`・`_has_copy`・`_c_items`・`_pinned_flows`・`_emits`・`_c_verdict`）
  - `plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`
- **変更内容:** `_job_checks` がジョブの名前を確定できたか（`exact`）も返し、`_has_copy` は名前だけを見て今の判定を保つ。次の 4 つを足す
  - `_c_items`: 発行元が無いか GitHub Actions の `ndf-release-config` の項目を拾う
  - `_pinned_flows`: `workflows` の規則が `sha` で固定した定義を拾う。`ref` だけで指す定義が 1 つでもあれば None を返し、判定できない（`unknown`）として扱わせる
  - `_emits`: 固定した定義がそのチェックを出すかを見る
  - `_c_verdict`: 適用範囲の組ごとに `remove`・`keep`・`mixed`・`unknown` を返す
- **満たす受け入れ条件:** 11、12
- **進め方:** 発行元がほかのアプリの項目を返さないテストと、ファイル名でなくジョブで見分けるテスト（名前が式・matrix・`uses` は `unknown`）を先に落としてから実装する。`ref` だけを持つ `workflows` の規則で `unknown` になるテストも先に置く

### Task 4: `--org` 付きの読み取りで C を探して並べる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/ci_setup.py`（`PerRepo`・`Retire`・`_per_repo`・`b_unmet`・`_survey_a`・`_survey_b`・`_retire_scope`・`_c_candidates`・`_c_change`・`_c_key`・`_survey_c`・`survey_setup`・`_C_IMPACT`・`_survey_result`・`_wanted`）
  - `plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`
- **変更内容:** B の調べが読んだブランチの規則の一覧を `PerRepo` に残して C の探索へ渡す。読めなかった組は None で残し、C の探索は読み直さずに判定できない候補として扱う。既存のコピーがあるリポジトリの既定ブランチの規則の一覧から候補を拾い、適用範囲が廃止の範囲（既存のコピーのあるリポジトリの既定ブランチ）に収まるルールセットだけを C にする。収まらない・読めない・判定できない候補は B5 の `pending` にする。C を組織が先・所有者の名前の昇順・ID の昇順に並べ、変更を A、C、B の順に返す。条件 2・3 がそろって B の調べを省くときも C を探す。条件 2・3 の確かめも `_Reads` を通して読む
- **中間のマージで C を選ばせない:** この単位のマージの後、Task 7 がマージされるまでは、公開 CLI で C を扱えない。書き先の確かめ（`ensure_writer`）と提示先の選び方（`_presentable`）は Task 6 まで無く、C の適用は Task 7 まで無い。この間に C を提示できると、対象外のリポジトリの PR や Issue に、別のリポジトリのルールセットの対象と変更の内容を書きうる。そのため、この単位では C を出力の `outputs.changes` に載せるだけにする。`_survey_result` は `next` の選択で C を飛ばし、`_wanted` は C の識別子を渡されると、コメントを書く前に `precondition`「C の提示はまだ扱えない」で止める。Task 6 はこの 2 か所を変えない。2 か所とも、C の適用がそろう Task 7 で外す
- **満たす受け入れ条件:** 1、2、3、9、10、14
- **進め方:** 外せる項目を持つルールセットが 1 つ・2 つのときに C が載るテストと、範囲の外・`~ALL`・保守ブランチ・読めない既定ブランチで C を出さないテストを先に落とし、範囲の外にも当たるが、見つけたどの既定ブランチでも固定したワークフローがチェックを出す候補は、範囲の条件より先に維持と判定し、C も `pending` も出さず、適用範囲とブランチの一覧を読まないテストも置いて、探索を足して通す。呼び出しの回数のテスト（設計書の「テスト設計」の費用の行）もここで縛る。B の調べで既定ブランチの規則の取得に失敗した組を読み直さないテストと、条件 2・3 と C が同じ固定先を読むときに定義の取得とアプリの ID の問い合わせがそれぞれ 1 回になるテストも置く。中間のマージを確かめるため、C だけがある読み取りで `next` が C の提示でないこと、`--permit --present --change <C の識別子>` がコメントを送らずに `precondition` で止まることをテストする

### Task 5: B5 の直し方を C の有無で決め直す

- **対象ファイル:**
  - `plugins/ndf/src/ndf/ci_setup.py`（`_b5_fix`・`survey_setup`）
  - `plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`
- **変更内容:** C の探索を終えられなければ（`_survey_c` が返した `Unmet` が 1 つ以上あるか、廃止の範囲を作れなかったとき）、C の有無によらず削除の PR へ進めと案内しない。`Unmet` は出力のコードで絞らず、`reach` と条件 2 も含める。探索を終え C があれば、B5 の `fix` を「C をすべて適用し、読み取りを打ち直して C も C の探索の `pending` も残らないことを確かめてから、既存のコピーを消す PR を `ndf ci merge` で出す」にする。B の調べを省いたときも既存のコピーの B5 を足す（詳細設計書の `_b5_fix` の表）
- **行う時期:** Task 7 の後に、Task 7 と同じ単位で行う。C を提示できない（Task 4 の後）か適用できない（Task 6 の後）中間の版で B5 の `fix` が C の適用を案内すると、利用者が案内に従っても止まり、既存のコピーを廃止できないためである。それまでの単位では、B5 の `fix` は今の直し方（固定先へコピーを置いた後、既存のコピーを削除する PR を出す）のままにする
- **満たす受け入れ条件:** 13
- **進め方:** 中間の版を確かめるため、「C の探索」の単位で、C がある読み取りでも B5 の `fix` が今の直し方のままであることを縛るテストを置く（「C の適用と B5 の直し方」の単位で、そのテストを新しい振る舞いに書き換える）。C が 2 つあり 1 つを適用した後の読み取りでも `fix` が変わらないテストを先に落としてから実装する。C と判定できない候補が両方あるとき、C が無く適用範囲を列挙できないかアプリの ID を読めないときに、削除の PR へ進めと案内しないテストも先に置く。既定ブランチと保守ブランチの両方に当たる組織のルールセットで、固定したワークフローが見つけたどの既定ブランチでもチェック `ndf-release-config` を出すときは、C も `pending` も出ず、`fix` が今の直し方のまま削除の PR へ進めるテストも置く

### Task 6: C の提示・回答を、提示の URL と識別子だけで通し、書き先を確かめる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/ci_setup.py`（`c_recompute`・`c_wanted`・`_c_argv`・`writer_reached`・`ensure_writer`・`_presentable`・`_present_elsewhere`・`Survey`・`Target`・`resolve_target`・`_survey_a`・`survey_setup`・`_survey_result`・`present`・`queue_setup`・`_apply_command`）
  - `plugins/ndf/src/ndf/ci_setup_apply.py`（`apply`）
  - `plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`
  - `plugins/ndf/tests/adapters/test_ci_cli_queue_setup_apply.py`
- **変更内容:** C の提示と回答に使う部品を作り、関数単位のテストで縛る。公開 CLI で C を扱う振る舞いは、この単位では Task 4 のまま変えない。作る部品は次のとおりである
  - 対象の解決: 回答で提示の記録が C なら、記録のルールセット 1 つだけを読み直して C を計算し直す（`c_recompute`）。あわせて、`--ruleset`・`--org`・明示した `--base` を記録と突き合わせる（`c_wanted`）。次のコマンドの引数を `_c_argv` で作り、`--repo`・`--base` を付けない
  - 書き先の確かめ: 提示・許可を書く前に、書き先に C のルールセットが当たるかを確かめる（`writer_reached`・`ensure_writer`）。`present` と、回答で記録が C のときの経路に組み込む
  - 提示先の選び方: 対象のリポジトリで提示できる変更を選ぶ `_presentable` と、当たらない C のために提示先のリポジトリでの提示のコマンドを作る `_present_elsewhere` を作る。`_present_elsewhere` は当たらない C を並び順にすべて調べ、C ごとに提示先での提示（`--permit --present --change <C の識別子>`）のコマンドか、決められない理由を返す。探索の基準の組織のルールセットの ID を引き継ぎ、`--base` をそのリポジトリで組織のルールセットが当たるブランチにする（詳細設計書の `_present_elsewhere`・`_survey_result`）
  - 対象の決め方: `--org` を付けた読み取りでは、`--base` にリポジトリのルールセットが 2 つ以上当たっても止めず、ALLGREEN でなく A が必要なときだけ A を作れない理由を載せる（詳細設計書の `resolve_target`・`_survey_a`）。この変更は C によらず公開 CLI の読み取りに効く
  - 提示の本文: C の提示の影響の欄を、件数を含まない固定の文（`_C_IMPACT`）にする
- **中間のマージで C を案内しない:** この単位のマージの後、Task 7 がマージされるまでは、C を適用できない。この間に CLI が C を提示できると、利用者は適用できない C の資料を読んで承認することになる（Value 1 の「利用者が手を止めるのは、作るかを決めるときと、出してよいかを決めるときだけである」に反する）。承認しても、返った適用のコマンドは止まる。そのため、この単位では公開 CLI で C を次のとおり扱い、Task 7 の単位でまとめて有効にする
  - 読み取りの `next`: Task 4 と同じく C を飛ばす。`_presentable`・`_present_elsewhere` は作って関数単体のテストで縛るだけにする。`survey_setup` からは `_present_elsewhere` をまだ呼ばず、`_survey_result` の `next` の選択にも使わない。案内に使わない提示先のために、公開の読み取りでブランチの読み取り（ワイルドカードならリポジトリごとのブランチの一覧）を増やさないためである
  - 提示: Task 4 と同じく、`_wanted` は C の識別子を渡されると、コメントを書く前に `precondition`「C の提示はまだ扱えない」で止める。そのため C の許可も記録されない
  - 適用: `apply` は記録が C なら、許可を確かめる前に `precondition`「C の適用はまだ扱えない」で止め、`PUT` を送らない
- **満たす受け入れ条件:** 3、4、5
- **進め方:** 関数単位のテストを先に落としてから実装する。`present` と回答の経路を関数として呼び、書き先が当たれば提示と許可を書き、当たらなければコメントを送らず `precondition` で止まることを確かめる。`c_wanted`・`c_recompute`・`_present_elsewhere` が作る引数（先頭の C の提示先を決められず 2 番目の C で決まる場合を含む）も関数として縛る。中間のマージを確かめるため、公開 CLI のテストは、この単位で足す「記録が C の `--apply` が `PUT` を送らずに止まる」の 1 つだけを新しく書く。C だけがある読み取りの `next` が C を指さないことと、`--permit --present --change <C の識別子>` がコメントを送らずに止まることは、Task 4 が置いた 2 つのテストがそのまま確かめるので、同じテストを足さずに Task 4 のテストが通ることを確かめる（Value 11 の「同じことを確かめるテストが重ならず」）

### Task 7: 許可した C を適用し、提示した項目だけを外して確かめる

- **対象ファイル:**
  - `plugins/ndf/src/ndf/ci_setup_apply.py`（`Run`・`apply`・`_write`・`_record_applied`・`_result_writable`・`_already_applied`・`_applied_name`・`_keep_applied`・`_local_applied`）
  - `plugins/ndf/src/ndf/ci_setup.py`（`_survey_result`・`survey_setup`・`_wanted`・`queue_setup`。Task 4 の「中間のマージで C を選ばせない」と Task 6 の「中間のマージで C を案内しない」を外す）
  - `plugins/ndf/src/ndf/adapters/github_rules.py`（`with_rules`）
  - `plugins/ndf/contracts/schemas/result.schema.json`
  - `plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py`
  - `plugins/ndf/tests/adapters/test_ci_cli_queue_setup_apply.py`
  - `plugins/ndf/tests/adapters/test_github_rules.py`
- **変更内容:** Task 4 と Task 6 が置いた、公開 CLI で C を扱わない 3 か所の扱い（読み取りの `next` で C を飛ばす・`_wanted` で C の提示を止める・記録が C の適用を止める）を外し、C の案内・提示・回答・適用をこの単位でまとめて有効にする。読み取りの `next` を `_presentable` で選ぶ。`survey_setup` から `_present_elsewhere` を呼ぶのはこの単位からで、結果を `outputs.elsewhere` に載せ、`next` には使わない（読み取りの対象と違うリポジトリへの提示は、共通原則 C5 により人の承認を得てから打つ）。読み取りの `--change` は、これまでどおり使わない。`_wanted` は C の識別子を受け付け、書き先の確かめを通して提示する。C の回答の結果に適用の `next` を付ける。記録が C の適用を通す。適用で記録が C なら、`resolve_target`・`survey_setup` を通らない。記録から対象と種類を取り出して `Run` を作り、先に `_already_applied` で適用済みかを確かめ、確かめられないときだけ `c_wanted` で C を得る（詳細設計書の `apply` の順）。`with_rules` は項目が空になった必須のチェックの規則を規則ごと外す。意図の前に `ensure_writer` を呼び、書き込みの後の読み直しの停止理由を「提示した変更のほかにも変更前と違う」にする。結果のコメントの前に書き先を確かめ直し、外れていれば手元に `<識別子>-applied.json` を記録して `ok` を返す。打ち直しでは手元の記録を意図と照合して同じ結果を返す。契約の `outputs.applied.record` の説明を直す
- **満たす受け入れ条件:** 3、6、7、8
- **進め方:** C の許可で A・B を、A・B の許可で C を適用しようとすると `PUT` を送らないテストと、`PUT` の本体が提示した項目を除いただけになるテストを先に落とし、適用の経路を足して通す。`PUT` が成功した後に CLI の同じ `--apply` を打ち直すと、`c_wanted` で止まらず 1 回目と同じ結果を返すテストも先に置く。案内を有効にしたことを確かめるため、読み取りの `next` → 提示 → 回答 → 適用を引数を足さずに打ち通すテストを置く。組織のルールセットが C の当たるリポジトリの既定ブランチに当たらないときに、`outputs.elsewhere` のコマンドを打って提示まで通るテストも置く。このテストは、提示先のブランチにリポジトリのルールセットが 2 つ当たる場合と、提示先で A も作れる場合（A でなく C の提示のコメントを書く）を含む。読み取りの対象と違うリポジトリでの提示が `next` に入らないことも縛る。異なるリポジトリに当たる C が 2 つあるとき、1 回の読み取りが 2 つのコマンドを返し、2 つの提示を続けて打つまでの組織の探索が読み取り 1 回と提示 2 回だけであることも呼び出しを数えて縛る

### Task 8: 手順書の「merge queue の検査を置く」の 2 を、C の手順に直す

- **対象ファイル:** `plugins/ndf/skills/release/references/release-workflow.md`
- **変更内容:** 利用者が手で必須設定を外す案内を、次の順の手順に直す。`queue-setup` の読み取り（`--org` 付き）→ C の提示 → 回答 → 適用 → すべての C の後に読み取りを打ち直し、B5 の `fix` に従う → 既存のコピーを消す PR。削除の PR へ進む条件は手順書に写さず、B5 の `fix` が既存のコピーを消す PR を案内したときだけ進むと書く（判定の正本は `_b5_fix`。詳細設計書の「結果の契約と手順書」）。人の承認を `AskUserQuestion` で取る操作の表から「必須のチェック `ndf-release-config` を外す（手順 2）」の行を消す（設計書の決定 7）
- **満たす受け入れ条件:** 15
- **進め方:** 文書の変更なのでテスト駆動にしない（`.md` の文言のテストは書かない決まり）。レビューする人が読んで確かめる

## レビューの単位

分け方の理由: 見込みの差分は合わせて約 2,100 行で、1 単位の上限 1,000 行を超えるので、詳細設計書の依存の向きで 6 つに分けた。順は、部品（Task 1・2）→ 判定（Task 3）→ 探索（Task 4）→ 提示と回答（Task 6）→ 適用と B5（Task 7・5）→ 手順書（Task 8）である。どの単位も単独でテストが通り、マージした後も読み取りの出力が壊れない（C を出さない間は今と同じ）。C を利用者に案内するのは、提示から適用までがそろう「C の適用と B5 の直し方」からである。それより前の単位では、公開 CLI は C を提示も適用もせず、CLI の `next` と B5 の `fix` も C を案内しない（Task 4 の「中間のマージで C を選ばせない」、Task 6 の「中間のマージで C を案内しない」、Task 5 の「行う時期」）。

Task 5 は、B5 の `fix` が案内する C の適用が使えるようになる Task 7 と同じ単位に束ねた（Task 5 の「行う時期」）。そのため「C の適用と B5 の直し方」は目安の 400 行を超える（590 行）。「C の探索」（420 行）と「C の提示と回答」（420 行）も目安を超えるが、それぞれ 1 つのタスクで、探索・提示から回答までを途中で切ると単独で動かないので分けない。

行数は追加と削除の和で、工程が書く文書（`issues/5144/`）は数えない。数え方は `git diff --shortstat <ベース>...HEAD -- . ':(exclude,glob)issues/[0-9]*/**'` である。

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 退行テストと読み取りの使い回し | Task 1・2 | 5144:14 | 400 | 1 | 無し | 1 |  |
| 外す項目の判定 | Task 3 | 5144:11・5144:12 | 260 | 2 | 退行テストと読み取りの使い回し（固定した定義の判定（_emits）が _Reads の workflow_text を通して読み、同じテストのファイルを触る） | 2 |  |
| C の探索 | Task 4 | 5144:1・5144:2・5144:3・5144:9・5144:10・5144:14 | 420 | 3 | 外す項目の判定（候補ごとの C の組み立て（_c_change）が _c_items と _c_verdict で外す項目を決める） | 3 |  |
| C の提示と回答 | Task 6 | 5144:3・5144:4・5144:5 | 420 | 4 | C の探索（読み取りの next の選択（_survey_result）が C の並びを使い、計算し直し（c_recompute）が C の組み立てと同じ判定を通す） | 4 |  |
| C の適用と B5 の直し方 | Task 7・5 | 5144:3・5144:6・5144:7・5144:8・5144:13 | 590 | 5 | C の提示と回答（適用が c_wanted で C を得て、ensure_writer と writer_reached で書き先を確かめる） | 5 |  |
| 手順書 | Task 8 | 5144:15 | 40 | 6 | C の適用と B5 の直し方（手順書が案内する提示から適用までの経路と、結果の記録（outputs.applied.record）が C の適用でそろう） | 6 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 1 | 退行テストと読み取りの使い回し | 退行テストと読み取りの使い回し: 無し | 無し |
| 2 | 外す項目の判定 | 外す項目の判定: 無し | 退行テストと読み取りの使い回し → 外す項目の判定: 固定した定義の判定（_emits）が _Reads の workflow_text を通して読み、同じテストのファイルを触る |
| 3 | C の探索 | C の探索: 無し | 外す項目の判定 → C の探索: 候補ごとの C の組み立て（_c_change）が _c_items と _c_verdict で外す項目を決める |
| 4 | C の提示と回答 | C の提示と回答: 無し | C の探索 → C の提示と回答: 読み取りの next の選択（_survey_result）が C の並びを使い、計算し直し（c_recompute）が C の組み立てと同じ判定を通す |
| 5 | C の適用と B5 の直し方 | C の適用と B5 の直し方: 無し | C の提示と回答 → C の適用と B5 の直し方: 適用が c_wanted で C を得て、ensure_writer と writer_reached で書き先を確かめる |
| 6 | 手順書 | 手順書: 無し | C の適用と B5 の直し方 → 手順書: 手順書が案内する提示から適用までの経路と、結果の記録（outputs.applied.record）が C の適用でそろう |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（プレリファクタリング） | しない | `ci_setup.py` は 984 行で、8 タスク中 6 タスク（Task 1〜6）が触るが、覆うテストが 3 ファイルで 94 件あり、C の読み取りを同じファイルに置くことは設計書の「構成要素」が理由つきで決めた。依存の向きは詳細設計書のとおり一方向で、循環は無い |
| 実装の中 | 各タスクで行う | `tdd-cycle` のリファクタリングのステップ |
| スプリントの終わり（cross-refactoring） | `plugins/ndf/src/ndf/ci_setup.py` の C の読み取り（`_survey_c`・`_retire_scope`・`_c_*`）を別のモジュールへ分けるか | 6 単位のうち 4 単位が同じファイルを触り、C の関数を約 20 足すとファイルが 1,500 行前後になる見込みのため。単位をまたいだ形がそろってから境界を決める |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 同じ `ci_setup.py` とそのテストを 5 単位が触り、並列に流すと衝突する | 単位の依存を一直線にし、前の単位のマージの後に次を始める |
| 規則を外した後の GitHub の応答の形を実機で確かめていない（設計書の「未確認のまま残ること」） | 書き込みの後の突き合わせが違えば `precondition` で止まり、変更前の JSON の保存先を示す。実機での確認はリリースの後も未確認として残す |

## 完了の定義

- [ ] 受け入れ条件（1〜15）をすべて満たし、条件ごとに確かめ方と結果が対応している
- [ ] 要求仕様書の「検証手段」の範囲テストと `bash scripts/check-lint.sh` が通る。範囲テストのコマンドは次のとおりである

  ```bash
  uv run --frozen --project . --all-extras pytest plugins/ndf/tests/adapters/test_ci_cli_queue_setup.py plugins/ndf/tests/adapters/test_ci_cli_queue_setup_apply.py plugins/ndf/tests/adapters/test_github_rules.py plugins/ndf/tests/core/test_ruleset_permission.py -q
  ```
- [ ] 手順書の「merge queue の検査を置く」の 2 に、利用者が手で必須設定を外す案内が残っていないことを、レビューする人が読んで確かめた
