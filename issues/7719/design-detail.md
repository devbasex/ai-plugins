# 設定のキー 249 個の分け方と理由（#7719）

[設計書](./design.md) の付表です。どのキーを公開の設定に残し、どのキーを外すかを、1 個ずつ理由と一緒に並べます。基準の語は [設計書の「置き分けの基準」](./design.md#置き分けの基準) にあります。

数はコミット `71bfd59d65` の `settings.definitions()` で数えました。既定の「—」は、書かないときの値をスキーマが持たないことを表します（読む側が決めるか、値がありません）。起点の後に足されたキーと無くなったキーは、「[起点の後に変わったキー](#起点の後に変わったキー)」に分けて書きます。

## 区分ごとの数

| 区分 | 今 | 公開に残す | 外す |
| --- | --- | --- | --- |
| `ask` | 4 | 4 | 0 |
| `backlog` | 14 | 7 | 7 |
| `beginner` | 1 | 1 | 0 |
| `design` | 4 | 4 | 0 |
| `estimate` | 4 | 1 | 3 |
| `features` | 4 | 4 | 0 |
| `glossary` | 13 | 11 | 2 |
| `instructions` | 7 | 6 | 1 |
| `issue-items` | 5 | 5 | 0 |
| `kids` | 2 | 2 | 0 |
| `local-env` | 2 | 2 | 0 |
| `mvv` | 3 | 3 | 0 |
| `notify` | 2 | 2 | 0 |
| `organizer` | 1 | 1 | 0 |
| `pace` | 1 | 1 | 0 |
| `project` | 25 | 25 | 0 |
| `queue` | 23 | 15 | 8 |
| `relay` | 3 | 3 | 0 |
| `release` | 27 | 12 | 15 |
| `resources` | 6 | 6 | 0 |
| `review` | 19 | 13 | 6 |
| `run` | 63 | 61 | 2 |
| `runtimes` | 1 | 1 | 0 |
| `verify` | 4 | 4 | 0 |
| `worktree` | 11 | 11 | 0 |
| 合計 | 249 | 205 | 44 |

## 起点の後に変わったキー

設計の起点の後に、別の Issue で次の 3 個が変わりました。249 個の数には、起点にあったキーだけを入れます。

| キー | 変わったこと | 基準 | 理由 |
| --- | --- | --- | --- |
| `release.queue.authors` | 無くなった（公開に残す 205 個から除く） | 守り | #7752 が、流す Issue を作成者で絞るのをやめて、設定そのものを消した |
| `release.queue.go_label` | 無くなった（公開に残す 205 個から除く） | 守り | #7752 が、流してよいことをラベルで示すのをやめて、設定そのものを消した |
| `queue.dependencies` | 足された（249 個に入れない） | 選択 | 依存の更新を見るか。機能を使うかどうかの選択なので、公開に残す |

実装した後の公開の設定は、205 − 2 + 1 = 204 個です。内訳は、守り 34 個・事実 66 個・選択 72 個・環境 32 個です。

## 外すキー（44 個）

### 内部の設定へ移す（20 個）

| キー | 今の既定 | 理由 |
| --- | --- | --- |
| `glossary.max_lines` | — | 生成する文書を分ける行数。利用先で変える理由が無く、既定は今も `limits/glossary.max-lines` にある |
| `queue.discover_min_seconds` | `21600` | 起票の無い回が続いたときに間隔を延ばす計算の下限。頻度は `queue.discover_interval_seconds` で選べる |
| `queue.history_days` | `90` | NDF の内部の記録を残す日数。利用者の成果物に影響しない |
| `queue.judge_interval_seconds` | `300` | 計画の判断を束ねる間隔。NDF が実測で調整する値で、利用者は適した秒を選べない |
| `release.debt.block_lines` | `6` | 負債を数える式の内訳。測る範囲と、コードの決まりに当たる 3 つの上限は公開に残る |
| `release.debt.max_attempts` | `2` | 負債の Issue 1 件に入れる量と、起票をやめる回数。NDF が AI の仕上がりを見て調整する値 |
| `release.debt.max_duplicate_lines` | `10` | 負債を数える式の内訳。測る範囲と、コードの決まりに当たる 3 つの上限は公開に残る |
| `release.debt.max_net_lines` | `300` | 負債を数える式の内訳。測る範囲と、コードの決まりに当たる 3 つの上限は公開に残る |
| `release.debt.max_new_complex` | `0` | 負債を数える式の内訳。測る範囲と、コードの決まりに当たる 3 つの上限は公開に残る |
| `release.debt.max_new_duplicates` | `1` | 負債を数える式の内訳。測る範囲と、コードの決まりに当たる 3 つの上限は公開に残る |
| `release.debt.max_place_lines` | `600` | 負債の Issue 1 件に入れる量と、起票をやめる回数。NDF が AI の仕上がりを見て調整する値 |
| `release.debt.max_places` | `10` | 負債の Issue 1 件に入れる量と、起票をやめる回数。NDF が AI の仕上がりを見て調整する値 |
| `release.debt.max_touches` | `3` | 負債を数える式の内訳。測る範囲と、コードの決まりに当たる 3 つの上限は公開に残る |
| `release.debt.max_unused` | `2` | 負債を数える式の内訳。測る範囲と、コードの決まりに当たる 3 つの上限は公開に残る |
| `release.queue.changed_lines` | `1000` | 計画が判断を始める契機。いつ見直すかの調整で、流す Issue の範囲や承認は変わらない |
| `release.queue.elapsed_hours` | `24` | 計画が判断を始める契機。いつ見直すかの調整で、流す Issue の範囲や承認は変わらない |
| `release.queue.merged_pulls` | `10` | 計画が判断を始める契機。いつ見直すかの調整で、流す Issue の範囲や承認は変わらない |
| `release.queue.same_failures` | `3` | 同じ失敗の繰り返しを見分ける回数。NDF の止まり方の調整 |
| `run.conflicts` | `5` | AI のやり直しの回数の上限。今も工程の定義（`workflow/run`）が値を持つ |
| `run.repairs` | `3` | AI のやり直しの回数の上限。今も工程の定義（`workflow/run`）が値を持つ |

### 使う所に閉じた定数へ戻す（15 個）

| キー | 今の既定 | 理由 |
| --- | --- | --- |
| `backlog.dependents_steps` | `[[0, 1], [1, 5], [2, 8], [3, 13], [5, 20]]` | 順位の計算式の係数。値は `backlog/model.py` のデータクラスの既定が持ち、ほかの係数と組で意味を持つ |
| `backlog.harm_guide` | `{"全体": [13, 20], "機能": [5, 8], "表示": [2, 3], "なし": [1, 1]}` | 順位の計算式の係数。値は `backlog/model.py` のデータクラスの既定が持ち、ほかの係数と組で意味を持つ |
| `backlog.large_min_size` | — | 順位の計算式の係数。値は `backlog/model.py` のデータクラスの既定が持ち、ほかの係数と組で意味を持つ |
| `backlog.large_slot_ratio` | `0.5` | 順位の計算式の係数。値は `backlog/model.py` のデータクラスの既定が持ち、ほかの係数と組で意味を持つ |
| `backlog.margin_steps` | `1` | 順位の計算式の係数。値は `backlog/model.py` のデータクラスの既定が持ち、ほかの係数と組で意味を持つ |
| `backlog.scale` | `[1, 2, 3, 5, 8, 13, 20]` | Size と順位の尺度。ほかの係数がこの値を前提にするので、これだけは変えられない |
| `backlog.size_exponent` | `0.3` | 順位の計算式の係数。値は `backlog/model.py` のデータクラスの既定が持ち、ほかの係数と組で意味を持つ |
| `estimate.scale` | — | Size と順位の尺度。ほかの係数がこの値を前提にするので、これだけは変えられない |
| `instructions.released.source` | — | 選べる値が `tags` の 1 つだけ |
| `queue.merge_full` | — | 同時に流す数（`queue.concurrency`）の 2 倍と決まる値。`queue/concurrency.py` だけが使う |
| `queue.theme_mix_count` | `1` | キューの並べ方の細部。`queue/theme_order.py` だけが使う |
| `queue.theme_mix_days` | `7` | キューの並べ方の細部。`queue/theme_order.py` だけが使う |
| `queue.theme_mix_head` | `5` | キューの並べ方の細部。`queue/theme_order.py` だけが使う |
| `queue.theme_mix_left` | `2` | キューの並べ方の細部。`queue/theme_order.py` だけが使う |
| `release.queue.ci_time_ratio` | `0.667` | CI の時間切れが近いと見なす割合。`queue/ci_time.py` だけが使う |

### 読む所が無いので消す（9 個）

| キー | 今の既定 | 理由 |
| --- | --- | --- |
| `estimate.allocation_minutes` | — | 読む所が無い。定義にも「まだ読まない」とある |
| `estimate.records_dir` | — | 読む所が無い。同じ名前の関数は環境変数から保存先を決める |
| `glossary.format` | `"json"` | 選べる値が `json` の 1 つだけで、読む所も無い |
| `review.fixer_sessions` | `false` | 読む所が無い。`ndf cross-review run` は今この値を使わない |
| `review.limits.code_rounds` | — | 読む所が無い。定義にも「実行には使わない」とある |
| `review.limits.design_rounds` | — | 読む所が無い。定義にも「実行には使わない」とある |
| `review.limits.extension_rounds` | — | 読む所が無い。定義にも「実行には使わない」とある |
| `review.limits.seconds` | — | 読む所が無い。定義にも「実行には使わない」とある |
| `review.limits.usd` | — | 読む所が無い。定義にも「実行には使わない」とある |

## 公開に残すキー（205 個）

名前・意味・既定の値は変えません。内訳は、守り 36 個・事実 66 個・選択 71 個・環境 32 個です。表には、[起点の後に無くなった 2 個](#起点の後に変わったキー)を除いた 203 個を並べます。

| キー | 基準 | 理由 |
| --- | --- | --- |
| `ask.allow` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `ask.cost` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `ask.extra` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `ask.mode` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `backlog.auto_threshold` | 選択 | 前倒しを承認なしに反映する閾値。人の判断をどこまで減らすかの選択 |
| `backlog.capacity` | 事実 | チームが 1 回に進められる量 |
| `backlog.depths` | 選択 | 見直しの深さごとの時間と契機 |
| `backlog.label_floor` | 事実 | プロジェクトのラベルの名前 |
| `backlog.quality.label` | 事実 | プロジェクトのラベルの名前 |
| `backlog.quality.min` | 選択 | 品質の Issue に割く量 |
| `backlog.quality.ratio` | 選択 | 品質の Issue に割く量 |
| `beginner.stage` | 選択 | 人に出す文のやさしさ |
| `design.layers` | 事実 | プロジェクトの設計の決まりと、代表のリポジトリ |
| `design.representative_repos.kinds` | 事実 | プロジェクトの設計の決まりと、代表のリポジトリ |
| `design.representative_repos.paths` | 事実 | プロジェクトの設計の決まりと、代表のリポジトリ |
| `design.representative_repos.redline` | 事実 | プロジェクトの設計の決まりと、代表のリポジトリ |
| `estimate.size_unit_seconds` | 事実 | プロジェクトごとに違う、Size 1 の作業時間 |
| `features.beginner_mode` | 選択 | 機能を使うかどうか |
| `features.design_first` | 選択 | 機能を使うかどうか |
| `features.issue_approval` | 選択 | 機能を使うかどうか |
| `features.safety_check` | 選択 | 機能を使うかどうか |
| `glossary.check.banned.exclude` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.check.banned.migrating` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.check.banned.paths` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.check.banned.words` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.check.paths` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.check.source_paths` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.check.term_sections` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.document` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.document_dir` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.source` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `glossary.terms_dir` | 事実 | 用語集のファイルの場所と、確かめる範囲・語 |
| `instructions.budget.bytes` | 事実 | 指示書のファイルと書き方の決まり |
| `instructions.decisions` | 事実 | 指示書のファイルと書き方の決まり |
| `instructions.files` | 事実 | 指示書のファイルと書き方の決まり |
| `instructions.imports` | 事実 | 指示書のファイルと書き方の決まり |
| `instructions.pending_marker` | 事実 | 指示書のファイルと書き方の決まり |
| `instructions.released.pattern` | 事実 | 指示書のファイルと書き方の決まり |
| `issue-items.items` | 事実 | Issue に書く項目の決まり |
| `issue-items.kind_labels` | 事実 | プロジェクトのラベルの名前 |
| `issue-items.kinds` | 事実 | Issue に書く項目の決まり |
| `issue-items.last` | 事実 | Issue に書く項目の決まり |
| `issue-items.record_headings` | 事実 | Issue に書く項目の決まり |
| `kids.kanji` | 事実 | その子が読める字 |
| `kids.stage` | 選択 | 人に出す文のやさしさ |
| `local-env.open` | 事実 | 手元で動かすサービスの定義 |
| `local-env.services` | 事実 | 手元で動かすサービスの定義 |
| `mvv.body` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `mvv.settings` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `mvv.versions` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `notify.slack_channel` | 事実 | 通知の宛て先 |
| `notify.slack_mention` | 事実 | 通知の宛て先 |
| `organizer.commands` | 事実 | プロジェクトに固有のコマンド |
| `pace.boundary_paths` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.accountability` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.analysis` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.branch_strategy` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.budget` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.ci` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.docs` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.issues` | 事実 | Issue の管理先 |
| `project.materials` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `project.phase` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.test` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `project.toolchain` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.workflow.assembled_docs` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.workflow.commit_tools` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.workflow.doc_patrol` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.workflow.health` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `project.workflow.pull_request.assignees` | 事実 | PR の担当者 |
| `project.workflow.pull_request.labels` | 事実 | プロジェクトのラベルの名前 |
| `project.workflow.pull_request.labels_by_kind.docs` | 事実 | プロジェクトのラベルの名前 |
| `project.workflow.pull_request.labels_by_kind.feature` | 事実 | プロジェクトのラベルの名前 |
| `project.workflow.pull_request.labels_by_kind.fix` | 事実 | プロジェクトのラベルの名前 |
| `project.workflow.pull_request.labels_by_kind.other` | 事実 | プロジェクトのラベルの名前 |
| `project.workflow.pull_request.labels_by_kind.refactoring` | 事実 | プロジェクトのラベルの名前 |
| `project.workflow.pull_request.verify_branches` | 選択 | 検証ブランチの PR にも担当者とラベルを付けるか |
| `project.workflow.regenerate` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `project.workflow.split_docs` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `queue.assignee` | 選択 | どの Issue をどの順で流すか |
| `queue.concurrency` | 環境 | マシンの大きさで変わる、同時に動かせる数 |
| `queue.debt_audit_days` | 選択 | 巡回の頻度。AI の費用と、見つける早さが変わる |
| `queue.debt_days` | 選択 | 巡回の頻度。AI の費用と、見つける早さが変わる |
| `queue.debt_merged_pulls` | 選択 | 巡回の頻度。AI の費用と、見つける早さが変わる |
| `queue.discover_below` | 選択 | 巡回の頻度。AI の費用と、見つける早さが変わる |
| `queue.discover_interval_seconds` | 選択 | 巡回の頻度。AI の費用と、見つける早さが変わる |
| `queue.judge_compare_count` | 選択 | 判断の AI の頼み方と、比べるのに使う量 |
| `queue.judge_out_of_scope` | 選択 | 範囲外の Issue の知らせを受け取るか |
| `queue.judge_talk` | 選択 | 判断の AI の頼み方と、比べるのに使う量 |
| `queue.max_operations` | 選択 | 人が同時に受け持つ作業の数 |
| `queue.priority` | 選択 | どの Issue をどの順で流すか |
| `queue.scope` | 選択 | どの Issue をどの順で流すか |
| `queue.stocktake_interval_seconds` | 選択 | 巡回の頻度。AI の費用と、見つける早さが変わる |
| `queue.sub_patrols` | 事実 | まとめて見るサブリポジトリ |
| `relay.context_decide_from` | 選択 | 会話を切り替える大きさ。費用と、覚えている量が変わる |
| `relay.context_limit` | 選択 | 会話を切り替える大きさ。費用と、覚えている量が変わる |
| `relay.max_named` | 環境 | マシンの大きさで変わる、同時に動かせる数 |
| `release.bump_undistributed` | 選択 | 対象に関わらない変化でもバージョンを上げるか |
| `release.debt.exclude` | 事実 | 測るコードと、リリースに含めないファイル |
| `release.debt.max_complexity` | 選択 | チームのコードの決まり（関数・ファイルの大きさと複雑さ） |
| `release.debt.max_file_lines` | 選択 | チームのコードの決まり（関数・ファイルの大きさと複雑さ） |
| `release.debt.max_function_lines` | 選択 | チームのコードの決まり（関数・ファイルの大きさと複雑さ） |
| `release.debt.paths` | 事実 | 測るコードと、リリースに含めないファイル |
| `release.queue.open_pulls` | 選択 | 開いたまま持つ PR の数 |
| `release.queue.patch_interval_hours` | 選択 | 自動で出すリリースの間隔 |
| `release.steps` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `release.undistributed` | 事実 | 測るコードと、リリースに含めないファイル |
| `resources.lint_slots.max_runs` | 環境 | マシンの大きさで変わる、同時に動かせる数 |
| `resources.lint_slots.suites` | 事実 | 順番を待たせる静的解析の名前 |
| `resources.test_slots.max_runs` | 環境 | マシンの大きさで変わる、同時に動かせる数 |
| `resources.test_slots.memory_floor_mib` | 環境 | マシンのメモリの大きさで変わる |
| `resources.test_slots.scoped` | 環境 | テストの重さとマシンの速さで変わる |
| `resources.test_slots.wait_limit_seconds` | 環境 | テストの重さとマシンの速さで変わる |
| `review.copy_dup.code` | 事実 | レビューの観点・基準・返信の決まり |
| `review.copy_dup.readme` | 事実 | レビューの観点・基準・返信の決まり |
| `review.copy_dup.section` | 事実 | レビューの観点・基準・返信の決まり |
| `review.criteria` | 事実 | レビューの観点・基準・返信の決まり |
| `review.focus` | 事実 | レビューの観点・基準・返信の決まり |
| `review.not_written` | 事実 | レビューの観点・基準・返信の決まり |
| `review.profile.categories` | 事実 | レビューの観点・基準・返信の決まり |
| `review.profile.criteria` | 事実 | レビューの観点・基準・返信の決まり |
| `review.profile.not_written` | 事実 | レビューの観点・基準・返信の決まり |
| `review.profile.replace_auto_categories` | 事実 | レビューの観点・基準・返信の決まり |
| `review.profile.reply` | 事実 | レビューの観点・基準・返信の決まり |
| `review.profile.waive_kinds` | 事実 | レビューの観点・基準・返信の決まり |
| `review.profiles` | 事実 | レビューの観点・基準・返信の決まり |
| `run.review_paths` | 事実 | 必ずレビューするパス |
| `run.split_files` | 選択 | 1 つの PR の大きさ。0 なら分けない |
| `run.steps.approve_merge.seconds` | 環境 | テスト・CI・デプロイを待つ秒。プロジェクトの速さで変わる |
| `run.steps.build.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.build.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.build.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.check.seconds` | 環境 | テスト・CI・デプロイを待つ秒。プロジェクトの速さで変わる |
| `run.steps.check_docs.seconds` | 環境 | テスト・CI・デプロイを待つ秒。プロジェクトの速さで変わる |
| `run.steps.docs.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.docs.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.docs.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.fix.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.fix.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.fix.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.fix_commit.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.fix_commit.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.fix_commit.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.fix_docs.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.fix_docs.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.fix_docs.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.merge.seconds` | 環境 | テスト・CI・デプロイを待つ秒。プロジェクトの速さで変わる |
| `run.steps.need_review.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.need_review.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.need_review.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.pr.seconds` | 環境 | テスト・CI・デプロイを待つ秒。プロジェクトの速さで変わる |
| `run.steps.preview.seconds` | 環境 | テスト・CI・デプロイを待つ秒。プロジェクトの速さで変わる |
| `run.steps.read_guides.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.read_guides.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.read_guides.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.resolve.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.resolve.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.resolve.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.review.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.review.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.review.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.review_criteria.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.review_criteria.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.review_criteria.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.review_docs.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.review_docs.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.review_docs.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.split.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.split.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.split.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.split_built.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.split_built.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.split_built.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.switch_build.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.switch_build.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.switch_build.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.switch_deploy.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.switch_deploy.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.switch_deploy.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.verify.seconds` | 環境 | テスト・CI・デプロイを待つ秒。プロジェクトの速さで変わる |
| `run.steps.write_design.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.write_design.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.write_design.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.steps.write_tests.effort` | 選択 | 工程の AI の考える深さ。費用・速さ・仕上がりが変わる |
| `run.steps.write_tests.model` | 選択 | 工程の AI のモデル。費用・速さ・仕上がりが変わる |
| `run.steps.write_tests.seconds` | 環境 | AI の工程の時間切れの秒。中で流すテストの重さとマシンの速さで変わる |
| `run.talk` | 選択 | AI の呼び方。費用と速さが変わる |
| `runtimes.allowed` | 守り | 承認・守り・実行するコマンドの区分（守り） |
| `verify.arrival` | 事実 | 確かめに使える環境と、届いたかの調べ方 |
| `verify.enabled` | 選択 | 機能を使うかどうか |
| `verify.environments` | 事実 | 確かめに使える環境と、届いたかの調べ方 |
| `verify.settled_at` | 選択 | 確かめを済みとする時点 |
| `worktree.deps.copy_as_real` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `worktree.deps.copy_from_main` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `worktree.deps.run` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `worktree.deps.uv_sync_args` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `worktree.disk.free_floor_gib` | 環境 | ディスクの大きさで変わる |
| `worktree.follow_branch` | 選択 | メインディレクトリを作業に合わせて切り替えるか |
| `worktree.localenv` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `worktree.remote` | 事実 | git のリモートの名前 |
| `worktree.testenv` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `worktree.testenv.expose` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
| `worktree.testenv.shared_store` | 守り | 承認・守り・実行するコマンドの区分（コマンド） |
