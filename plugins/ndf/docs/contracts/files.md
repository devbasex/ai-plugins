# 受け渡しのファイル

<!-- ndf check --write-spec が生成する。手で直さない（SSOT は各節の出典） -->

NDF の工程が書くファイル（設定・計測値・実行の記録・文書・受け渡し）である。SSOT は `contracts/domains/ndf-files.json` と保存先の表 `contracts/domains/locations.json`。形（項目）を約束するのは公開する行だけで、内部の行は保存先と種類だけを載せる

## 一覧

| 行 | 保存先 | パス | 種類 | 追跡 | 書き手 | 消す時点 | 公開か |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `approval` | `issues` repo:issues | `approval-<id>.md` | document | — | 承認ゲート（P2） | cleanup | 内部（予告なく変えてよい） |
| `archived-docs` | `issues-old` repo:issues/old | `<name>.md` | document | 追跡 | クリーンアップの工程 | kept | 内部（予告なく変えてよい） |
| `ask` | `ndf` repo:.ndf | `ask.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `ask-journal` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `ask.jsonl` | record | — | 人への質問の守り（M3a） | kept | 公開 |
| `ask-question` | `ndf-ask` state:ask | `<id>/question.json` | exchange | — | ndf ask open（RN3。判断の材料を持つ質問。#5995） | kept | 内部（予告なく変えてよい） |
| `ask-received` | `ndf-ask` state:ask | `<id>/received.json` | exchange | — | ndf ask wait と hook の ask-unread（RN3。待つ側が回答を受け取ったマーカー。#5995・#6001） | kept | 内部（予告なく変えてよい） |
| `ask-settled` | `ndf-ask` state:ask | `<id>/settled.json` | exchange | — | ndf ask answer・retract（RN3。回答か取り下げ。先に書いた 1 つだけが効く。#5995） | kept | 内部（予告なく変えてよい） |
| `backlog` | `ndf` repo:.ndf | `backlog.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `backlog-before` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/before-<id>.json` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `backlog-candidates` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/candidates.json` | record | — | 棚卸し（M6） | replaced | 内部（予告なく変えてよい） |
| `backlog-depths` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/depths.jsonl` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `backlog-estimates` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/estimates.json` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `backlog-journal` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/journal.json` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `backlog-rank` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/rank.json` | record | — | 棚卸し（M6） | replaced | 内部（予告なく変えてよい） |
| `backlog-rejected` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/rejected.json` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `checkout-id` | `ndf-var` main:.ndf/var | `checkout-id` | record | — | 最初に必要とした処理（スプリントの作成。チェックアウトごとの無作為な識別。#5300 の決定 5） | kept | 内部（予告なく変えてよい） |
| `close-release-state` | `ndf-closing` main:.ndf/closing | `pr<pr>-<key>.json` | record | — | スプリントを閉じる工程（records close-release。<pr> は記録の PR、<key> は値と単位の SHA-256 の先頭 12 桁） | run | 内部（予告なく変えてよい） |
| `design` | `issues` repo:issues | `<n>/design.md` | document | 追跡 | 設計の工程 | archived | 内部（予告なく変えてよい） |
| `design-detail` | `issues` repo:issues | `<n>/design-detail.md` | document | 追跡 | 詳細設計の工程 | archived | 内部（予告なく変えてよい） |
| `design-mock` | `issues` repo:issues | `<n>/mock/<名前>` | document | 追跡 | 設計の工程 | archived | 内部（予告なく変えてよい） |
| `design-settings` | `ndf` repo:.ndf | `design.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `estimate` | `ndf` repo:.ndf | `estimate.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `gate-rejections` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `gate-rejections.jsonl` | record | — | 承認ゲート（P2） | kept | 公開 |
| `glossary` | `ndf` repo:.ndf | `glossary.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `gws-install-material` | `google-workspace` state:gws | `install.md` | document | — | gws の確認（S1d） | replaced | 内部（予告なく変えてよい） |
| `handoff` | `ndf-handoff` repo:.ndf/handoff | `<id>.md` | record | — | 中継（M3） | cleanup | 内部（予告なく変えてよい） |
| `instructions` | `ndf` repo:.ndf | `instructions.json` | ndf_settings | 追跡 | 人と解析（M7） | kept | 内部（予告なく変えてよい） |
| `issue-items` | `ndf` repo:.ndf | `issue-items.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `issue-request` | `issue-request` env:.（NDF_ISSUE_REQUEST_FILE で差し替え） | `.` | exchange | — | 起票（M7） | kept | 公開 |
| `issues-cleanup` | `ndf-var` main:.ndf/var | `issues-cleanup/<id>/` | record | — | ndf records issues cleanup（退避した文書と退避の記録。<id> は一覧の識別子。所有者だけの権限。役目を終えたら cleanup --purge が消す。#5300 の決定 5） | kept | 内部（予告なく変えてよい） |
| `issues-list` | `ndf-var` main:.ndf/var | `issues-lists/<id>.json` | record | — | ndf records issues propose（人に聞く一覧。<id> は一覧の識別子。#5300 の決定 5） | kept | 内部（予告なく変えてよい） |
| `issues-purge-report` | `ndf-var` main:.ndf/var | `issues-purge-reports/<id>.json` | exchange | — | ndf records issues cleanup --purge（利用者へ届ける、退避先に残した行と停止理由。<id> は実行ごとの識別子。#5300 の決定 5） | kept | 内部（予告なく変えてよい） |
| `issues-purged` | `ndf-var` main:.ndf/var | `issues-purged.jsonl` | record | — | ndf records issues cleanup --purge（完全な削除の記録の SSOT。#5300 の決定 5） | kept | 内部（予告なく変えてよい） |
| `issues-refusal-key` | `ndf-var` main:.ndf/var | `issues-refusal.key` | record | — | ndf records issues answer（拒否のキーの秘密の値。#5300 の決定 5） | kept | 内部（予告なく変えてよい） |
| `launch` | `ndf` repo:.ndf | `launch.json` | ndf_settings | 追跡 | 人（Skill launch-config の承認の後の反映か、手の編集。#1959） | kept | 内部（予告なく変えてよい） |
| `launch-answers` | `state-root` state:. | `launch-answers.jsonl` | record | — | 承認の質問への回答（hook launch-answer。#1959。追記だけ・所有者だけが読める） | kept | 公開 |
| `launch-approvals` | `state-root` state:. | `launch-approvals.jsonl` | record | — | 起動の承認と取り消し（#1959。追記だけ・所有者だけが読める） | kept | 内部（予告なく変えてよい） |
| `launch-candidates` | `state-root` state:. | `launch-candidates/<repo>/<id>/` | exchange | — | 起動の設定の候補と反映元のバージョン（ndf launch-config draft。#1959）。作成・掃除と候補を指すリクエストの作成はリポジトリごとの錠（<repo>.lock）の中で行う。作成途中は .draft-<id> に置き、片付ける候補は .removing-<id> へ退避して、次の掃除が比べ直してから消すか元へ戻す | cleanup | 内部（予告なく変えてよい） |
| `launch-experiments` | `usage-log` state:usage（NDF_USAGE_DIR で差し替え） | `launch-experiments-<YYYY-MM>.jsonl` | record | — | モデルと effort の実験の記録（#2944。追記だけ・所有者だけが読める。<YYYY-MM> は行の日時の UTC の月）。選択の計算に使う期間（window_days）に約 30 日を足した期間より古い月は、起動の値を選ぶ処理の月の掃除が消す | kept | 内部（予告なく変えてよい） |
| `launch-experiments-lock` | `usage-log` state:usage（NDF_USAGE_DIR で差し替え） | `launch-experiments.lock` | exchange | — | 実験の記録の追記の排他（#2944。全部の月で 1 つ） | kept | 内部（予告なく変えてよい） |
| `launch-mcp` | `state-root` state:. | `launch-mcp/<id>/` | exchange | — | full の起動の準備（#1959。<id> は <PID>-<一意な値>。承認を確かめた MCP の定義のコピーで、所有者だけが読める） | run | 内部（予告なく変えてよい） |
| `launch-pruned` | `usage-log` state:usage（NDF_USAGE_DIR で差し替え） | `launch-pruned` | record | — | 月の掃除を終えた月（YYYY-MM。#2944） | replaced | 内部（予告なく変えてよい） |
| `launch-questions` | `state-root` state:. | `launch-questions.jsonl` | record | — | 起動の承認のリクエスト（ndf launch-config show --question approve。#1959。追記だけ・所有者だけが読める） | kept | 公開 |
| `launch-reflected` | `state-root` state:. | `launch-reflected/<id>.done.json` | record | — | 候補の反映の記録（ndf launch-config approve。#1959）。反映先の絶対パスのハッシュを <id> とし、反映の途中の記録を <id>.pending.json、完了の記録を <id>.done.json に保存する。どちらも反映先ごとに 1 件 | replaced | 内部（予告なく変えてよい） |
| `launch-weights` | `usage-log` state:usage（NDF_USAGE_DIR で差し替え） | `launch-weights.json` | measured | — | 出現率の計算（#2944。実験の記録と使用量ログから作り直せるコピー）。期間を過ぎた項目は、出現率の計算と月の掃除が消す | replaced | 内部（予告なく変えてよい） |
| `launch-weights-lock` | `usage-log` state:usage（NDF_USAGE_DIR で差し替え） | `launch-weights.json.lock` | exchange | — | 出現率のファイルの書き換えの排他（#2944。出現率の計算と月の掃除） | kept | 内部（予告なく変えてよい） |
| `loop-record` | `ndf-loop` main:.ndf/loop | `<loop>/loop.json` | record | — | 開発ループとスプリント（M1） | cleanup | 公開 |
| `mvv` | `ndf` repo:.ndf | `mvv.json` | ndf_settings | 追跡 | 人の承認（M7） | kept | 内部（予告なく変えてよい） |
| `mvv-body` | `ndf` repo:.ndf | `mvv.md` | ndf_settings | 追跡 | 人の承認（M7） | kept | 内部（予告なく変えてよい） |
| `mvv-gate-failures` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `mvv-gate-failures.jsonl` | record | — | MVV 判定の失敗の診断の記録（#3959） | kept | 内部（予告なく変えてよい） |
| `mvv-signals` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `mvv-signals.jsonl` | record | — | 承認ゲートの回答の写し（M7） | kept | 内部（予告なく変えてよい） |
| `mvv-validation` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `mvv-validation.jsonl` | record | — | MVV 判定（M7） | kept | 内部（予告なく変えてよい） |
| `notes` | `ndf-notes` main:.ndf/notes | `<sprint>/` | record | — | スプリントの工程（承認資料・PR 本文の下書き・cross-review の出力） | cleanup | 内部（予告なく変えてよい） |
| `organizer-answer` | `organizer` env:.（NDF_ORGANIZER_DIR で差し替え） | `answers/<id>.json` | exchange | — | 外のオーガナイザー（サービス） | kept | 公開 |
| `organizer-lane` | `organizer` env:.（NDF_ORGANIZER_DIR で差し替え） | `lanes/<レーン>.json` | exchange | — | 計画とレーンのステートマシン（P3） | replaced | 公開 |
| `organizer-notice` | `organizer` env:.（NDF_ORGANIZER_DIR で差し替え） | `notices/<id>.json` | exchange | — | 計画とレーンのステートマシン（P3）と中継のラッパー | kept | 公開 |
| `organizer-request` | `organizer` env:.（NDF_ORGANIZER_DIR で差し替え） | `requests/<id>.json` | exchange | — | 計画とレーンのステートマシン（P3） | kept | 公開 |
| `pace` | `ndf` repo:.ndf | `pace.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `parallel` | `ndf-parallel` main:.ndf/parallel | `<id>/` | record | — | 計画のステートマシン（P3） | cleanup | 内部（予告なく変えてよい） |
| `parallel-keep-lock` | `ndf-parallel` main:.ndf/parallel | `<id>/keep.lock` | exchange | — | 見守りプロセス（ndf lanes keep。計画ごとの排他と pid。#4304） | cleanup | 内部（予告なく変えてよい） |
| `parallel-start` | `ndf-parallel` main:.ndf/parallel | `<id>/start.json` | record | — | ndf lanes start（見守りプロセスが起動し直す作業場所と残す変数。権限 0600。#4304） | cleanup | 内部（予告なく変えてよい） |
| `plan-progress` | `ndf-tmp` repo:.ndf/tmp | `<sprint>/<n>-<plan>-state/progress.jsonl` | record | — | プランの実行（ndf plan） | cleanup | 公開 |
| `project` | `ndf` repo:.ndf | `project.json` | ndf_settings | 追跡 | 人と解析（M7） | kept | 内部（予告なく変えてよい） |
| `project-analysis` | `analysis` repo:.ndf/analysis | `project.json` | record | — | 解析（M7） | replaced | 内部（予告なく変えてよい） |
| `queue-concurrency` | `ndf-queue` state:queue | `concurrency.json` | exchange | — | ndf queue --concurrency（RN2。このマシンで同時に流す ndf run の数の上限。#5997） | kept | 内部（予告なく変えてよい） |
| `queue-pause` | `ndf-queue` state:queue | `pause.json` | exchange | — | ndf queue --pause（RN2。中断の指示と時間の上限。--resume が消す。#5880） | run | 内部（予告なく変えてよい） |
| `queue-priority` | `ndf-queue` state:queue | `priority.json` | exchange | — | ndf queue --priority（RN2。このマシンでのリポジトリの優先。#5947） | kept | 内部（予告なく変えてよい） |
| `queue-record` | `ndf-queue` state:queue | `dbos.sqlite` | record | — | ndf queue（RN2。マシンに 1 本の並行開発計画の判断と起動の耐久ワークフローの記録。#5880） | kept | 内部（予告なく変えてよい） |
| `queue-runner` | `ndf-queue` state:queue | `runner.json` | exchange | — | ndf queue（RN2。計画を回しているプロセスの番号・開始時刻・ホスト名。#5880） | run | 内部（予告なく変えてよい） |
| `queue-scope` | `ndf-queue` state:queue | `scope.json` | exchange | — | ndf queue --scope（RN2。このマシンでのリポジトリの流してよい範囲。#5958） | kept | 内部（予告なく変えてよい） |
| `queue-window` | `ndf-queue` state:queue | `window.json` | exchange | — | ndf queue（RN2。計画の窓口の会話の ID・打った所・見張りが次に待つ事象の番号。中継の下の Stop の起床の hook が読み、番号を進める。#6162） | kept | 内部（予告なく変えてよい） |
| `reading-checks` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `reading-checks.jsonl` | record | — | 読み手役が確認した記録（#4285） | kept | 内部（予告なく変えてよい） |
| `reading-docs` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `reading-docs.jsonl` | record | — | 読み手役に読ませたものの記録（#4446） | kept | 内部（予告なく変えてよい） |
| `reading-materials` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `reading-materials/<repo>/<gate>-<n>.md` | record | — | 読み手役に読ませた承認資料のコピー（#4446。PR ごとに最後の 1 つ） | cleanup | 内部（予告なく変えてよい） |
| `relay-auth-held` | `relay-accounts` state:relay/accounts | `held.json` | measured | — | 中継のラッパー（M3b） | replaced | 内部（予告なく変えてよい） |
| `relay-busy` | `relay-wrappers` state:relay/wrappers | `<名前>/busy-<起動>.json` | exchange | — | 子の会話の SessionStart・PreToolUse・Stop の hook（M3a）。中継のラッパーはほかの起動のものを消す | run | 内部（予告なく変えてよい） |
| `relay-cache-log` | `relay-wrappers` state:relay/wrappers | `<名前>/cache-log.jsonl` | record | — | 子の会話の Stop の起床の hook と UserPromptSubmit の guard（#4068） | cleanup | 内部（予告なく変えてよい） |
| `relay-hub-log` | `relay-hub` state:relay/hub | `hub-log.jsonl` | record | — | 中継のリレーハブ（M3） | cleanup | 内部（予告なく変えてよい） |
| `relay-hub-registry` | `relay-hub` state:relay/hub | `registry.json` | exchange | — | 中継（M3） | replaced | 内部（予告なく変えてよい） |
| `relay-hub-request` | `relay-hub` state:relay/hub | `requests-v2/<id>.json` | exchange | — | 中継の頼む側（M3） | run | 内部（予告なく変えてよい） |
| `relay-hub-result` | `relay-hub` state:relay/hub | `results/<id>.json` | exchange | — | 中継のリレーハブ（M3） | run | 内部（予告なく変えてよい） |
| `relay-hub-state` | `relay-hub` state:relay/hub | `hub.json` | exchange | — | 中継（M3） | replaced | 内部（予告なく変えてよい） |
| `relay-keep` | `relay-wrappers` state:relay/wrappers | `<名前>/keep-<会話>.json` | exchange | — | 子の会話の Stop の起床の hook と UserPromptSubmit の guard（#4068） | cleanup | 内部（予告なく変えてよい） |
| `relay-marker` | `relay-markers` state:relay/markers | `<id>.json` | exchange | — | 中継のラッパー（M3b） | run | 内部（予告なく変えてよい） |
| `relay-next` | `relay-wrappers` state:relay/wrappers | `<名前>/next.json` | exchange | — | Stop の hook（M3a） | run | 内部（予告なく変えてよい） |
| `relay-pinned-account` | `relay-accounts` state:relay/accounts | `pinned.json` | ndf_settings | — | 人（ndf relay account use） | replaced | 内部（予告なく変えてよい） |
| `relay-question` | `relay-wrappers` state:relay/wrappers | `<名前>/question.json` | exchange | — | PreToolUse の hook（M3a） | run | 内部（予告なく変えてよい） |
| `relay-queue-watch-lock` | `relay-wrappers` state:relay/wrappers | `<名前>/queue-watch-<会話>.lock` | exchange | — | 窓口の会話の Stop の起床の hook（同じ会話の計画の見張りを 1 つにする排他。#6162） | cleanup | 内部（予告なく変えてよい） |
| `relay-shells-ended` | `relay-wrappers` state:relay/wrappers | `<名前>/shells-ended.json` | exchange | — | ndf relay ls --activity（M3b） | replaced | 内部（予告なく変えてよい） |
| `relay-stop` | `relay-wrappers` state:relay/wrappers | `<名前>/stop` | exchange | — | ndf relay stop（M3b）と人（touch） | run | 内部（予告なく変えてよい） |
| `relay-usage-fetch` | `relay-account-store` config:ndf/accounts（NDF_ACCOUNTS_DIR で差し替え） | `.usage-fetch/<名前>/<世代>.json` | measured | — | 中継のラッパー（使用率の API の取得） | replaced | 内部（予告なく変えてよい） |
| `relay-wrapper` | `relay-wrappers` state:relay/wrappers | `<名前>/wrapper.json` | exchange | — | 中継のラッパー（M3b） | replaced | 内部（予告なく変えてよい） |
| `relay-wrapper-lock` | `relay-wrappers` state:relay/wrappers | `<名前>/relay.lock` | exchange | — | 中継のラッパー（M3b） | replaced | 内部（予告なく変えてよい） |
| `relay-wrapper-log` | `relay-wrappers` state:relay/wrappers | `<名前>/log.jsonl` | record | — | 中継のラッパー（M3b） | cleanup | 内部（予告なく変えてよい） |
| `relay-wrapper-prev` | `relay-wrappers` state:relay/wrappers | `<名前>/wrapper.prev.json` | record | — | リレーハブ（起動の前に前の起動の wrapper.json を移す。#4575） | replaced | 内部（予告なく変えてよい） |
| `release` | `ndf` repo:.ndf | `release.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `requirements` | `issues` repo:issues | `<n>/requirements.md` | document | 追跡 | 要求の工程 | archived | 内部（予告なく変えてよい） |
| `requirements-stash` | `issues` repo:issues | `<n>/.ndf-move-<key>-requirements.md/requirements.md` | exchange | — | 作業場所の用意（progress move-requirements。要求仕様書と同じ Issue のディレクトリ <n> に置く、所有者だけのディレクトリ。<key> はステートマシンの ID の SHA-256 の先頭 12 桁。移行の前のバージョンが作った退避先は issues/ の直下の .ndf-move-<key>-issue-<n>-requirements.md/issue-<n>-requirements.md で、移送をもう一度実行するとここへ移す） | run | 内部（予告なく変えてよい） |
| `review` | `ndf` repo:.ndf | `review.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `run-record` | `ndf-run` main:.ndf/run | `dbos.sqlite` | record | — | ndf run（RN1。Issue ごとの耐久ワークフローの記録。#5858） | kept | 内部（予告なく変えてよい） |
| `runtime-policy` | `ndf` repo:.ndf | `runtimes.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `scratch` | `ndf-tmp` repo:.ndf/tmp | `<id>/` | record | — | 各サブコマンド | run | 内部（予告なく変えてよい） |
| `tickets-root` | `state-root` state:. | `tickets/` | record | — | チケットの読み書き（#5418。<所有者>/<リポジトリ>/ の下に、書き込みの記録 writes.jsonl・下書き drafts/・チケットのコピー copies/<接続先>/・受け入れ条件の確認の記録 acceptance/<接続先>/ を置く。所有者だけが読める） | kept | 内部（予告なく変えてよい） |
| `usage-log-file` | `usage-log` state:usage（NDF_USAGE_DIR で差し替え） | `usage.jsonl` | record | — | 使用量の使用量ログ（M7） | kept | 内部（予告なく変えてよい） |
| `worker-append-lock` | `state-root` state:. | `worker-append.lock` | exchange | — | worker の報告の追記（C5） | kept | 内部（予告なく変えてよい） |
| `worktree` | `ndf` repo:.ndf | `worktree.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `worktree-local` | `ndf-main` main:.ndf | `worktree.local.json` | ndf_settings | — | 人（各自の機械の値。worktree.json のキーを上書きする） | kept | 内部（予告なく変えてよい） |
| `worktree-registry` | `ndf-var` main:.ndf/var | `worktree-registry.json` | record | — | 作業場所の用意と片付け（M8） | replaced | 内部（予告なく変えてよい） |

## 公開する行の項目

書き手は項目の名前と意味を変えない。ほかの項目は足してよく、読み手は知らない項目を受け流す。

| 行 | 読む外の呼び手 | 項目 |
| --- | --- | --- |
| `ask-journal` | service | — |
| `gate-rejections` | service | — |
| `issue-request` | service | `repo`・`title`・`body`・`labels` |
| `launch-answers` | — | — |
| `launch-questions` | — | — |
| `loop-record` | service | — |
| `organizer-answer` | — | `result`・`bundle` |
| `organizer-lane` | service | `lane`・`sprint_state`・`touches`・`after_proposed`・`at`・`ndf_version` |
| `organizer-notice` | service | `kind`・`id`・`lane`・`with`・`files`・`detail`・`at`・`ndf_version` |
| `organizer-request` | service | `kind`・`id`・`lane`・`prs`・`issues`・`sprint_state`・`at`・`ndf_version` |
| `plan-progress` | service | `step`・`attention` |
