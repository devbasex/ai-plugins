# 受け渡しのファイル

<!-- ndf check --write-spec が生成する。手で直さない（SSOT は各節の出典） -->

NDF の工程が書くファイル（設定・計測値・実行の記録・文書・受け渡し）である。SSOT は `contracts/domains/ndf-files.json` と保存先の表 `contracts/domains/locations.json`。形（項目）を約束するのは公開する行だけで、内部の行は保存先と種類だけを載せる

## 一覧

| 行 | 保存先 | パス | 種類 | 追跡 | 書き手 | 消す時点 | 公開か |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `archived-docs` | `issues-old` repo:issues/old | `<name>.md` | document | 追跡 | クリーンアップの工程 | kept | 内部（予告なく変えてよい） |
| `ask` | `ndf` repo:.ndf | `ask.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `ask-applied` | `ndf-ask` state:ask | `<id>/applied.json` | exchange | — | ndf supervisor（RN2。検証リクエストの回答で対象の Issue を変えた結果。書いた後は同じ回答で Issue を変え直さない。#6389） | kept | 内部（予告なく変えてよい） |
| `ask-applying-lock` | `ndf-ask` state:ask | `<id>/applying.lock` | exchange | — | ndf supervisor と ndf ask answer（RN2。1 つの回答で Issue を変える間の排他。2 つのプロセスが同じ回答を重ねて反映しない。#7247） | kept | 内部（予告なく変えてよい） |
| `ask-chosen` | `ndf-ask` state:ask | `<id>/chosen-<n>.json` | exchange | — | ndf ask answer・hook の setting-answer（RN3。提案を 1 件ずつ選ぶ途中の、<n> 番の提案に選んだもの。全部そろうと質問の回答になる。先に書いた 1 つだけが効く。#7895） | kept | 内部（予告なく変えてよい） |
| `ask-first-read` | `ndf-ask` state:ask | `first-read-<id>.json` | exchange | — | 初見の確かめ（RN2。同じリクエストを続けて断った回数と、最後に断った時刻。<id> は同じリクエストを見分けるキーの要約値。リクエストの文は書かない。通じたら消し、1 時間を過ぎたものは次の確かめが消す。#7825） | kept | 内部（予告なく変えてよい） |
| `ask-forwarded` | `ndf-ask` state:ask | `<id>/forwarded.json` | exchange | — | ndf ask forward（RN3。オーガナイザーが受け付けの質問の形を直して人へ出した項目と言語。書いた質問だけがフロントに出る。#6518） | kept | 内部（予告なく変えてよい） |
| `ask-journal` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `ask.jsonl` | record | — | 人への質問の守り（M3a） | kept | 公開 |
| `ask-noted` | `ndf-ask` state:ask | `<id>/noted.json` | exchange | — | ndf supervisor（RN2。オーガナイザーが回答したか取り下げた受け付けの質問を Issue に 1 行残したマーカー。書いた後は残し直さない。#6518） | kept | 内部（予告なく変えてよい） |
| `ask-question` | `ndf-ask` state:ask | `<id>/question.json` | exchange | — | ndf ask open（RN3。判断の材料を持つ質問。#5995） | kept | 内部（予告なく変えてよい） |
| `ask-received` | `ndf-ask` state:ask | `<id>/received.json` | exchange | — | ndf ask wait・hook の ask-unread・ndf supervisor（RN3。待つ側が回答を受け取ったマーカー。計画が受け取ったら by が ndf-supervisor。#5995・#6001・#7633） | kept | 内部（予告なく変えてよい） |
| `ask-refused` | `ndf-ask` state:ask | `<id>/refused-<n>.json` | exchange | — | ndf ask answer（RN3。終わった質問への、受けなかった回答と理由。<n> は回答の中身から作る短い ID。#7633） | kept | 内部（予告なく変えてよい） |
| `ask-refused-told` | `ndf-ask` state:ask | `<id>/told-<n>.json` | exchange | — | ndf supervisor（RN2。受けなかった回答を窓口の会話へ知らせたマーカー。#7633） | kept | 内部（予告なく変えてよい） |
| `ask-replied` | `ndf-ask` state:ask | `<id>/replied.json` | exchange | — | ndf ask answer（RN3。学ぶ問いへの「説明してほしい」「あとで」。質問を終わらせず、選び直すと置き換える。#6736） | kept | 内部（予告なく変えてよい） |
| `ask-revised` | `ndf-ask` state:ask | `<id>/revised-<n>.json` | exchange | — | ndf ask revise（RN3。人へ出した後の <n> 回目の直し。変えた項目の新しい値・理由・言語・直した会話。追記だけで、上書きしない。#7578） | kept | 内部（予告なく変えてよい） |
| `ask-settled` | `ndf-ask` state:ask | `<id>/settled.json` | exchange | — | ndf ask answer・retract（RN3。回答か取り下げ。先に書いた 1 つだけが効く。#5995） | kept | 内部（予告なく変えてよい） |
| `ask-spent` | `ndf-ask` state:ask | `<id>/spent.json` | exchange | — | hook の beginner-outbound（守りの質問の許しを使ったマーカー。書いた後は同じ許しで通さない。#6703） | kept | 内部（予告なく変えてよい） |
| `ask-spent-setting` | `ndf-ask` state:ask | `<id>/spent-<n>.json` | exchange | — | ndf settings set・setup・ndf project branch-strategy（設計の承認を 1 つのリポジトリの 1 つの設定に、複数の設定を選ぶ質問を 1 つのキーに使ったマーカー。<n> はリポジトリとキーかキーから作る短い ID。先に書いた 1 回だけが通る。#7711） | kept | 内部（予告なく変えてよい） |
| `ask-told` | `ndf-ask` state:ask | `<id>/told.json` | exchange | — | ndf supervisor（RN2。回答を窓口の会話へ知らせる事象が計画に残ったマーカー。書いた後は知らせ直さない。#7633） | kept | 内部（予告なく変えてよい） |
| `backlog` | `ndf` repo:.ndf | `backlog.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `backlog-before` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/before-<id>.json` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `backlog-candidates` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/candidates.json` | record | — | 棚卸し（M6） | replaced | 内部（予告なく変えてよい） |
| `backlog-depths` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/depths.jsonl` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `backlog-estimates` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/estimates.json` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `backlog-journal` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/journal.json` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `backlog-rank` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/rank.json` | record | — | 棚卸し（M6） | replaced | 内部（予告なく変えてよい） |
| `backlog-rejected` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/rejected.json` | record | — | 棚卸し（M6） | kept | 内部（予告なく変えてよい） |
| `backlog-seen` | `backlog-state` main:.ndf/backlog/state（NDF_UPKEEP_STATE_DIR で差し替え） | `<repo>/seen.json` | record | — | 棚卸し（M6） | replaced | 内部（予告なく変えてよい） |
| `beginner-fixed` | `state-root` state:. | `beginner-fixed.jsonl` | record | — | 人との窓口の問う・知らせる口と ndf ask forward（#6700。ビギナーモードの段階に合わせて文を直した数。追記だけで、文は残さない） | kept | 内部（予告なく変えてよい） |
| `checkout-id` | `ndf-var` main:.ndf/var | `checkout-id` | record | — | 最初に必要とした処理（スプリントの作成。チェックアウトごとの無作為な識別。#5300 の決定 5） | kept | 内部（予告なく変えてよい） |
| `design` | `issues` repo:issues | `<n>/design.md` | document | 追跡 | 設計の工程 | archived | 内部（予告なく変えてよい） |
| `design-detail` | `issues` repo:issues | `<n>/design-detail.md` | document | 追跡 | 詳細設計の工程 | archived | 内部（予告なく変えてよい） |
| `design-mock` | `issues` repo:issues | `<n>/mock/<名前>` | document | 追跡 | 設計の工程 | archived | 内部（予告なく変えてよい） |
| `design-settings` | `ndf` repo:.ndf | `design.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `estimate` | `ndf` repo:.ndf | `estimate.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `glossary` | `ndf` repo:.ndf | `glossary.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `gws-install-material` | `google-workspace` state:gws | `install.md` | document | — | gws の確認（S1d） | replaced | 内部（予告なく変えてよい） |
| `handoff` | `ndf-handoff` repo:.ndf/handoff | `<id>.md` | record | — | 中継（M3） | cleanup | 内部（予告なく変えてよい） |
| `handoff-backup` | `ndf-run` main:.ndf/run | `handoff-backup/<時刻>-<名>/<履歴のファイル>` | record | — | ndf supervisor の健全さの見張り（引継ぎの履歴を掃除する前の全文のバックアップ。上限の設定 queue.handoff-history の count の日数で消す。#7346） | cleanup | 内部（予告なく変えてよい） |
| `handoff-cleanings` | `ndf-run` main:.ndf/run | `handoff-history.json` | record | — | ndf supervisor の健全さの見張り（引継ぎの履歴を掃除した時刻と前後の大きさ。#7346） | replaced | 内部（予告なく変えてよい） |
| `instructions` | `ndf` repo:.ndf | `instructions.json` | ndf_settings | 追跡 | 人と解析（M7） | kept | 内部（予告なく変えてよい） |
| `issue-items` | `ndf` repo:.ndf | `issue-items.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `issue-request` | `issue-request` env:.（NDF_ISSUE_REQUEST_FILE で差し替え） | `.` | exchange | — | 起票（M7） | kept | 公開 |
| `local-env` | `ndf` repo:.ndf | `local-env.json` | ndf_settings | 追跡 | 人と AI（Skill local-env。ローカル検証環境の環境定義。nd-factory の nd ランタイムも読む） | kept | 内部（予告なく変えてよい） |
| `local-env-compose` | `ndf-var` main:.ndf/var | `local-env-compose.json` | record | — | ndf local-env up（環境定義から作った compose の定義） | replaced | 内部（予告なく変えてよい） |
| `local-env-state` | `ndf-var` main:.ndf/var | `local-env-state.json` | record | — | ndf local-env（ポート・本人が止めたか・写したファイルの一覧） | replaced | 内部（予告なく変えてよい） |
| `mvv` | `ndf` repo:.ndf | `mvv.json` | ndf_settings | 追跡 | 人の承認（M7） | kept | 内部（予告なく変えてよい） |
| `mvv-body` | `ndf` repo:.ndf | `mvv.md` | ndf_settings | 追跡 | 人の承認（M7） | kept | 内部（予告なく変えてよい） |
| `mvv-signals` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `mvv-signals.jsonl` | record | — | cross-review の見送りの兆候（M7） | kept | 内部（予告なく変えてよい） |
| `mvv-validation` | `mvv-state` state:.（NDF_MVV_STATE_DIR で差し替え） | `mvv-validation.jsonl` | record | — | MVV 判定（M7） | kept | 内部（予告なく変えてよい） |
| `pace` | `ndf` repo:.ndf | `pace.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `policy` | `ndf` repo:.ndf | `policy.md` | ndf_settings | 追跡 | 人（オーナーが決めた判断の基準。#6489） | kept | 内部（予告なく変えてよい） |
| `project` | `ndf` repo:.ndf | `project.json` | ndf_settings | 追跡 | 人と解析（M7） | kept | 内部（予告なく変えてよい） |
| `project-analysis` | `analysis` repo:.ndf/analysis | `project.json` | record | — | 解析（M7） | replaced | 内部（予告なく変えてよい） |
| `queue-concurrency` | `ndf-queue` state:queue | `concurrency.json` | exchange | — | ndf supervisor --concurrency（RN2。このマシンで同時に流す ndf run の数の上限。#5997） | kept | 内部（予告なく変えてよい） |
| `queue-pause` | `ndf-queue` state:queue | `pause.json` | exchange | — | ndf supervisor --pause・--stop（RN2。中断の指示と時間の上限。--resume と、止め終えた --stop が消す。#5880・#6254） | run | 内部（予告なく変えてよい） |
| `queue-person-holds` | `ndf-queue` state:queue | `person-holds.json` | exchange | — | ndf supervisor --hold・--unhold（RN2。人が保留した Issue と保留した時刻。計画が起動の直前と周ごとに読み、閉じた・流し終えた Issue の行を消す。#6986） | kept | 内部（予告なく変えてよい） |
| `queue-person-holds-lock` | `ndf-queue` state:queue | `person-holds.lock` | exchange | — | ndf supervisor（RN2。保留の書き込みと Issue の起動の排他。保留した後に起動しない。#6986） | kept | 内部（予告なく変えてよい） |
| `queue-plan-decisions` | `ndf-queue` state:queue | `plan-decisions.json` | exchange | — | ndf supervisor（RN2。人が決めたこと: リポジトリの一覧・待たせている Issue・「まだ出さない」の回答・名指しした Issue・まだ扱っていない要望と回答。計画の記録の写しで、壊れたときに引き継ぐ。所有者だけが読める。#8065） | kept | 内部（予告なく変えてよい） |
| `queue-plan-identity` | `ndf-queue` state:queue | `plan-identity.json` | exchange | — | ndf supervisor・ndf run・ndf verify（RN2。計画の識別値の元の UUID。初めて使うときに作り、Issue の受け持ちとロックを計画ごとに見分ける。--export と --import が別の PC へ運ぶ。#7877） | kept | 内部（予告なく変えてよい） |
| `queue-priority` | `ndf-queue` state:queue | `priority.json` | exchange | — | ndf supervisor --priority（RN2。このマシンでのリポジトリの優先。#5947） | kept | 内部（予告なく変えてよい） |
| `queue-record` | `ndf-queue` state:queue | `dbos.sqlite` | record | — | ndf supervisor（RN2。マシンに 1 本の並行開発計画の判断と起動の耐久ワークフローの記録。#5880） | kept | 内部（予告なく変えてよい） |
| `queue-record-broken` | `ndf-queue` state:queue | `broken/dbos-<時刻>.sqlite` | record | — | ndf supervisor（RN2。壊れて退避した計画の記録。上限の設定 durable.keep の count の日数で消す。#8065） | cleanup | 内部（予告なく変えてよい） |
| `queue-record-rebuild` | `ndf-queue` state:queue | `rebuild.json` | exchange | — | ndf supervisor（RN2。壊れた目印。壊れた時刻と退避した先を持つ。ndf supervisor --rebuild が作り直しを許したフラグ allowed を足し、作り直した計画の最初の書き込みの後に消える。#8065） | run | 内部（予告なく変えてよい） |
| `queue-record-use` | `ndf-queue` state:queue | `use.lock` | exchange | — | ndf supervisor（RN2。計画の記録の使用中のロック。開いている間は共有で持つ。#8064） | kept | 内部（予告なく変えてよい） |
| `queue-runner` | `ndf-queue` state:queue | `runner.json` | exchange | — | ndf supervisor（RN2。計画を回しているプロセスの番号・開始時刻・ホスト名。#5880） | run | 内部（予告なく変えてよい） |
| `queue-scope` | `ndf-queue` state:queue | `scope.json` | exchange | — | ndf supervisor --scope（RN2。このマシンでのリポジトリの流してよい範囲。#5958） | kept | 内部（予告なく変えてよい） |
| `queue-window` | `ndf-queue` state:queue | `window.json` | exchange | — | ndf supervisor（RN2。計画の窓口の会話の ID・打った所・見張りが次に待つ事象の番号。中継の下の Stop の起床の hook が読み、番号を進める。中継のラッパーは、窓口の会話を同じ中継で引き継いだ会話を起動したとき窓口をその会話へ移す。外した後も、渡した最後の番号と前に窓口だった会話を残す。#6162・#6203・#7633） | kept | 内部（予告なく変えてよい） |
| `relay-auth-held` | `relay-accounts` state:relay/accounts | `held.json` | measured | — | 中継のラッパー（M3b） | replaced | 内部（予告なく変えてよい） |
| `relay-busy` | `relay-wrappers` state:relay/wrappers | `<名前>/busy-<起動>.json` | exchange | — | 子の会話の SessionStart・PreToolUse・Stop の hook（M3a）。中継のラッパーはほかの起動のものを消す | run | 内部（予告なく変えてよい） |
| `relay-cache-log` | `relay-wrappers` state:relay/wrappers | `<名前>/cache-log.jsonl` | record | — | 子の会話の Stop の起床の hook と UserPromptSubmit の guard（#4068） | cleanup | 内部（予告なく変えてよい） |
| `relay-hold` | `relay-wrappers` state:relay/wrappers | `<名前>/handoff-hold.json` | exchange | — | 中継のラッパー（人の入力まで待つ会話の引継ぎ文書。#6850） | run | 内部（予告なく変えてよい） |
| `relay-hub-log` | `relay-hub` state:relay/hub | `hub-log.jsonl` | record | — | 中継のリレーハブ（M3） | cleanup | 内部（予告なく変えてよい） |
| `relay-hub-registry` | `relay-hub` state:relay/hub | `registry.json` | exchange | — | 中継（M3） | replaced | 内部（予告なく変えてよい） |
| `relay-hub-request` | `relay-hub` state:relay/hub | `requests-v2/<id>.json` | exchange | — | 中継の頼む側（M3） | run | 内部（予告なく変えてよい） |
| `relay-hub-result` | `relay-hub` state:relay/hub | `results/<id>.json` | exchange | — | 中継のリレーハブ（M3） | run | 内部（予告なく変えてよい） |
| `relay-hub-state` | `relay-hub` state:relay/hub | `hub.json` | exchange | — | 中継（M3） | replaced | 内部（予告なく変えてよい） |
| `relay-keep` | `relay-wrappers` state:relay/wrappers | `<名前>/keep-<会話>.json` | exchange | — | 子の会話の Stop の起床の hook と UserPromptSubmit の guard（#4068） | cleanup | 内部（予告なく変えてよい） |
| `relay-login-notice` | `relay-account-store` config:ndf/accounts（NDF_ACCOUNTS_DIR で差し替え） | `.login-notice.json` | measured | — | 中継のラッパー（ログインの期限の予告） | replaced | 内部（予告なく変えてよい） |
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
| `resources` | `ndf` repo:.ndf | `resources.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `review` | `ndf` repo:.ndf | `review.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `run-record` | `ndf-run` main:.ndf/run | `dbos.sqlite` | record | — | ndf run（RN1。Issue ごとの耐久ワークフローの記録。#5858） | kept | 内部（予告なく変えてよい） |
| `run-record-broken` | `ndf-run` main:.ndf/run | `broken/dbos-<時刻>.sqlite` | record | — | ndf run（RN1。壊れて退避した実行の記録。上限の設定 durable.keep の count の日数で消す。#8064） | cleanup | 内部（予告なく変えてよい） |
| `run-record-rebuild` | `ndf-run` main:.ndf/run | `rebuild.json` | exchange | — | ndf run（RN1。壊れた目印。壊れた時刻と退避した先を持ち、ある間は実行の記録を開かない。ndf run --rebuild が消す。#8064） | run | 内部（予告なく変えてよい） |
| `run-record-use` | `ndf-run` main:.ndf/run | `use.lock` | exchange | — | ndf run（RN1。実行の記録の使用中のロック。開いている間は共有で持ち、プロセスの番号と画面へ入るコマンドを書く。--rebuild が排他で取る。#8064） | kept | 内部（予告なく変えてよい） |
| `run-transfers` | `ndf-run` main:.ndf/run | `transfers.json` | exchange | — | ndf supervisor --transfer・--receive・--take-back と計画の周（RN2。渡した印。別のセッションへ渡した Issue の組・時刻・状態・伝えること。計画と ndf run が読んで流さない。閉じた Issue の分は計画の周が消す。#7593） | kept | 内部（予告なく変えてよい） |
| `run-transfers-lock` | `ndf-run` main:.ndf/run | `transfers.lock` | exchange | — | ndf supervisor（RN2。渡す・渡し終える・受け取る・取り戻すの排他。#7593） | kept | 内部（予告なく変えてよい） |
| `runtime-policy` | `ndf` repo:.ndf | `runtimes.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `scoped-settings` | `ndf` repo:.ndf | `settings.json` | ndf_settings | 追跡 | 人 | kept | 内部（予告なく変えてよい） |
| `scoped-settings-local` | `ndf-main` main:.ndf | `settings.local.json` | ndf_settings | — | 人・ndf settings set --scope local・ndf supervisor --priority・--scope（その clone の値。settings.json のキーを上書きする。#6247） | kept | 内部（予告なく変えてよい） |
| `scratch` | `ndf-tmp` repo:.ndf/tmp | `<id>/` | record | — | 各サブコマンド | run | 内部（予告なく変えてよい） |
| `settings-changes` | `state-root` state:. | `settings-changes.jsonl` | record | — | ndf settings の set・unset・receive と、設計の承認を根拠にした ndf project branch-strategy（#6247・#7711。誰が・いつ・どのスコープの何を・どの承認で変えたか。追記だけ） | kept | 内部（予告なく変えてよい） |
| `skill-reads` | `state-root` state:. | `skill-reads.jsonl` | record | — | ndf run の AI の呼び出し（#8193。AI が直接読んだ Skill の名前と時刻を、呼び出し 1 回につき 1 行。追記だけで、会話の本文とパスは残さない） | kept | 内部（予告なく変えてよい） |
| `status-signal-plan` | `status-signal` env:.（NDF_STATUS_SIGNAL_DIR で差し替え） | `plan.json` | exchange | — | ndf supervisor（計画の見える状態が変わったとき。形は schemas/status-signal.schema.json。1 日より古いものは次に置くときに消す。#7710） | replaced | 公開 |
| `status-signal-run` | `status-signal` env:.（NDF_STATUS_SIGNAL_DIR で差し替え） | `run-<digest>-<n>.json` | exchange | — | ndf run（実行 1 件の見える状態が変わったとき。<digest> はクローンの場所の要約値。形は schemas/status-signal.schema.json。1 日より古いものは次に置くときに消す。#7710） | replaced | 公開 |
| `tickets-root` | `state-root` state:. | `tickets/` | record | — | チケットの読み書き（#5418。<所有者>/<リポジトリ>/ の下に、書き込みの記録 writes.jsonl・下書き drafts/・チケットのコピー copies/<接続先>/・受け入れ条件の確認の記録 acceptance/<接続先>/ を置く。所有者だけが読める） | kept | 内部（予告なく変えてよい） |
| `upgrades` | `ndf` repo:.ndf | `upgrades.json` | record | 追跡 | ndf settings upgrades（#6855）・ndf settings decide（#7718）・ndf settings setup（#7910）・ndf settings set・unset（--choice か --reason を渡したときの決定。#7937） | kept | 内部（予告なく変えてよい） |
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
| `issue-request` | service | `repo`・`title`・`body`・`labels` |
| `status-signal-plan` | service | `signal_version`・`at` |
| `status-signal-run` | service | `signal_version`・`clone`・`item` |
