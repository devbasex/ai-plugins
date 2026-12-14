# 用語集: NDF の並列開発計画（`ndf-parallel`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

並列開発計画がレーンを同時に進め、オーガナイザーがレーンのリクエストへ答え、エピックを進めるときの語。レーン・一時レーン・計画のジャーナル・マシンの上限

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| スプリント実行計画 | `sprint_plan` | Issue のまとまりごとのスプリントを作業として JSON に並べる計画（形はスキーマ sprint-plan.schema.json）。計画全体の目標を goal に、各作業に対象の Issue・触る場所・先に終わる作業を書く。並列開発計画のレーンが名前で指すか、単独で ndf lanes init または ndf lanes start に渡し、作成の時点で作業がレーンの行へ展開される | 実行計画 | — | `plugins/ndf/contracts/workflow/sprint-plan.schema.json` |
| 並列開発計画 | `parallel_plan` | 計画の保存先のリポジトリに置き、同時に進めるレーンの一覧と、レーンに共通の決まりを書く JSON の計画（形はスキーマ parallel-plan.schema.json。レーンは別のリポジトリでもよい）。オーガナイザーが読む。名前（計画名）を持つ | 並列の計画 | — | `plugins/ndf/contracts/workflow/parallel-plan.schema.json` |
| 計画のロック | — | どの PC が計画を動かしているかを示す、期限のある記録（refs/ndf/locks/<計画名>）。PC の識別値と最後の更新の時刻を持ち、期限は最後の更新から 30 分 | — | — | — |
| 計画の作業 | `plan_work` | スプリント実行計画に並べる 1 件。Issue のまとまり 1 つを流すスプリント 1 つで、耐久ワークフローがレーンの行として起動する | — | — | `plugins/ndf/contracts/workflow/sprint-plan.schema.json` |
| 見守りプロセス | `keep` | 計画ごとに 1 本動き、耐久ワークフローを子として起動して、落ちたら起動し直し、プラグインの新しいバージョンが入ったら新しいバージョンで起動し直すプロセス（ndf lanes keep） | — | — | `docs/specifications/ndf-parallel-unattended-progress.md` |
| 回答の返送 | `deliver` | オーガナイザーが記録した回答を、耐久ワークフローがレーンへ渡し、レーンが受け取った記録を見てリクエストを閉じること | — | — | `docs/specifications/ndf-parallel-unattended-progress.md` |
| リリースの提示のリクエスト | `release_ready` | 耐久ワークフローがまとめたリリースを承認の質問の用意まで組み立てた後に開く、オーガナイザーへ承認の質問を求めるリクエスト（release_ready） | — | — | `docs/specifications/ndf-parallel-unattended-progress.md` |
| バンドル | `bundle` | 1 本の設計 Pull Request で決める Issue の集合 | — | — | `docs/specifications/ndf-execution-plan-and-parallel-capacity.md` |
| Issue グループ | — | マイルストーンの説明に書く、触る場所の見込みと依存で分けた Issue の集合。スプリント実行計画を書くときの作業の候補。スプリント実行計画の JSON では、Issue グループ 1 つを作業 1 つ（works[].issues）にし、Issue グループの依存を作業の after にする | 課題グループ | — | `docs/specifications/ndf-execution-plan-and-parallel-capacity.md` |
| 変更重複 | — | 2 つの Pull Request が同じファイルを触ること。セクション（見出し）・関数ごとに程度を分ける | — | — | `docs/specifications/ndf-execution-plan-and-parallel-capacity.md` |
| 並行度 | — | 対象の Pull Request のうち、2 本以上が同時に開いていた時間の割合 | — | — | `docs/specifications/ndf-execution-plan-and-parallel-capacity.md` |
| 予備メモリ | — | 同じ VM に常駐する他のプロセスの揺れのために空けておくメモリ。既に動いているオーケストレーターの本体と担当は MemAvailable から引かれているため含めない | — | — | `docs/specifications/ndf-execution-plan-and-parallel-capacity.md` |
| エピック | `epic` | 複数のスプリント・レーン・バージョンにまたがる作業のまとまり。並列開発計画 1 つか、続く複数の並列開発計画で進める | — | — | — |
| 1 本の重さ | — | 担当 1 つ（worktree 1 つ分）が使う cgroup の anon の量。実測（per_lane_observed_mib）と、本数の判定に使った値（per_lane_used_mib）を分けて出す | — | — | `docs/specifications/ndf-execution-plan-and-parallel-capacity.md` |
| anon の起点 | — | スプリント実行計画の開始時（動いている本数が 0）に測った cgroup の anon。1 本の重さを測る差の基準 | — | — | `docs/specifications/ndf-execution-plan-and-parallel-capacity.md` |
| 判定の区分 | — | parallel-measure.py capacity が本数を決めた理由の区分。grow（足してよい）/ hold（今の本数を超えて足さない）/ shrink（1 本減らす） | — | — | `docs/specifications/ndf-execution-plan-and-parallel-capacity.md` |
| ランナー | — | 作業を動かす 1 台。スタンドアロンではマシンそのもの、Factory を使う形では実行を受け取る手元のマシンか ECS のタスク。Factory の実行ジョブの中のプログラムはランナーのエージェントと呼ぶ | — | — | `docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md` |
| レーン | — | 並列開発計画の下で、名前つきのラッパー 1 本が進める開発の流れ。最初の入力には、初期の 1 行（input）か行の一覧（rows）を指定する。スプリント実行計画の名前（sprint_plan）も指定でき、参照したスプリント実行計画の作業を順に起動する行へ展開する。レーンのリポジトリは計画の保存先と違ってもよい（別のリポジトリのレーン）。名前は役割を含めず、役割は計画の設定の入力で読む。物理層のラッパーとフロー層の流れの組 | — | — | `plugins/ndf/skills/issue-plan-strategy/references/parallel-plan.md` |
| 同時実行数の 1 つ分 | — | 並列開発計画で、スプリントを始めた起動が上限の判定を通って得た、マシン全体の同時実行数の 1 本分。実行中のスプリントが 1 つずつ持つ | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 数え方の状態 | `seat` | 実行中のスプリントを同時実行数に数えるかを表す状態。稼働中（seated）・一時停止の処理中（vacating）・一時停止中（vacated）・再開の処理中（reseating）の 4 つで、マシン全体の同時実行数に数えないのは一時停止中だけ | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 待機中のレーンの一時停止 | — | #4982 の設計案で、まだ実装していない。今のバージョンでは待機レーンの claude を止めずに残す（「待機レーン」）。設計案では、会話のキャッシュが生きていると確かめられなくなった待機レーン（待ちの種類を問わない。最後の応答から 50 分を過ぎたもの）のラッパーを耐久ワークフローが止め、止まったと一覧で確かめた後に、残りうる claude の数から外すこと。キャッシュが生きている間に待ちが解ければ止めずに同じ会話で続ける。新しいレーンを起動するための同時実行数の空きが足りないときは、キャッシュが生きている待機レーンも必要な本数だけ止める | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 一時停止中のレーンの再開 | — | #4982 の設計案で、まだ実装していない。今のバージョンでは待機レーンの claude を止めずに残す（「待機レーン」）。設計案では、一時停止した待機レーンを、待機を出る手として稼働中の数と残りうる claude の数の上限の判定を通し、新しい会話で起動し直すこと。上限なら待つ | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| オーガナイザー | — | --parallel <計画名> で起動した conductor の役割。レーンの承認待ちをリクエストとして受けて問うか自分で決め、回答を送る（設計の承認ではレーンのリポジトリで設計 Pull Request をマージする）。レーンの起動・再起動・監視とリリースのまとめは耐久ワークフローが行う。人との窓口は計画ごとにオーガナイザー 1 つ。リレーハブとは別。並列開発計画のまとめ役はオーケストレーターと呼ばない。開発者ごとの手元のマシンでは手元で起動しない。ndf queue では、計画を見守り、ndf queue --wait が戻るたびに利用者へ報告する会話を指す | — | — | `docs/specifications/ndf-parallel-durable-lane-launch.md` |
| リリースの組み方 | — | リリースのリクエストを受けたときに、まとめたリリースをどう扱うか。組む・組まない・組めないの 3 つがあり、設定から決まる | 配布の組み方 | — | `docs/specifications/ndf-parallel-organizer.md` |
| 一時レーン | — | オーナーのいない共有の作業（まとめたリリースプランの実行・その失敗の対応・止まったレーンの保留したループの 1 回の残り・released の後のバージョンが必要なまとめ）のために耐久ワークフローが起動するラッパー（<計画名>-rel<連番>、役割 helper）。同時に 1 本までで、作業を終えると自分で止まる | — | — | `docs/specifications/ndf-parallel-durable-lane-launch.md` |
| 別のリポジトリのレーン | — | 並列開発計画の置かれたリポジトリと違うリポジトリで動く、計画のレーン。質問と承認はオーガナイザーを通し、リリースは自分のリポジトリのチャネルへ出す | — | — | `plugins/ndf/skills/development-workflow/references/parallel.md` |
| リクエストした側 | — | 作業の途中で、別のリポジトリの改修が先に必要だと分かったレーンと、そのレーンが進めている Issue | — | — | `plugins/ndf/skills/development-workflow/references/parallel-cross-repo.md` |
| 相手のリポジトリ | — | リクエストした側が改修を必要とする、リクエストした側と違うリポジトリ。改修はそのリポジトリの規約（Issue・承認ゲート・漏れの検査）で進む | — | — | `plugins/ndf/skills/development-workflow/references/parallel-cross-repo.md` |
| 完全な形の参照 | — | <所有者>/<リポジトリ>#<番号> の形で Issue を指す書き方。リポジトリをまたいで Issue を対に結ぶときに使い、番号だけの #<番号> は使わない | — | — | `plugins/ndf/skills/development-workflow/references/parallel-cross-repo.md` |
| 代わりの手順 | — | 別のリポジトリの改修が必要なときの既定の手順（別のリポジトリのレーンの起動）を使えないときに取る、out-of-scope の別のリポジトリへの起票 | — | — | `plugins/ndf/skills/development-workflow/references/parallel-cross-repo.md` |
| 相手のレーン | — | リクエストした側が並列開発計画へ足す、相手のリポジトリのクローンを repo にした別のリポジトリのレーン。相手の Issue を最初の入力に持つ | — | — | `plugins/ndf/skills/development-workflow/references/parallel-cross-repo.md` |
| 計画の外のセッション | — | 動いている計画があるマシンで、計画のレーンでもオーガナイザーでもないのに開発ループかスプリントを始めるセッション。基本不許可で、必要ならレーン数の上限を変えて計画へレーンを足す | — | — | `plugins/ndf/skills/development-workflow/references/parallel.md` |
| レーン数の上限 | — | 同時に動かす稼働中のレーンと名前つきのラッパーの数の上限。判定のたびにマシンの設定（ndf relay cap が書く）→ NDF_RELAY_MAX_NAMED → 上限の設定 relay.max-named（6）の順で読み、耐久ワークフローの起動の許可とリレーハブが同じ値を使う | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 計画の保存先 | — | 並列開発計画を作ったリポジトリのメインディレクトリ（計画ごとのファイルはその下の .ndf/parallel/<計画名>/ に置く）。計画の所在の一覧は、このメインディレクトリの絶対パスで持つ。リクエスト・回答の記録のキーは計画の保存先と計画名から求め、その値は <計画の保存先>/.ndf/parallel/<計画名> の絶対パスのまま変えない | — | — | `docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md` |
| レーンのリポジトリ | — | レーンが開発するリポジトリのメインディレクトリ。計画の設定のレーンの repo で指し、省くと計画の保存先のリポジトリ | — | — | `docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md` |
| 計画の所在の一覧 | — | マシンにある計画の保存先を指す一覧（$XDG_STATE_HOME/ndf/parallel/homes/）。別のリポジトリのセッションが、レーンの判定と計画の外のセッションの判定に使う | — | — | `docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md` |
| 例外の起動 | — | 計画の外のセッションが、理由を添えた明示の指定（--outside-plan <理由>）で開発ループかスプリントを始めること。理由はマシンの記録に残る | — | — | `docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md` |
| 保留したループの 1 回 | — | 並列開発計画のループのレーンで、回答を待たずに締めたループの 1 回（リリース待ち・質問待ち）。Issue は締め直すまで選定から外し、回答の後に残りの工程を流して 1 回だけ締め直す | — | — | `plugins/ndf/skills/development-workflow/references/loop.md` |
| 質問待ち | — | 作業の途中の質問を質問の hook がオーガナイザーへ送り、止まったプランとステップを残して締めたループの 1 回の結果 | — | — | `plugins/ndf/skills/development-workflow/references/loop.md` |
| 設計の承認のリクエスト | — | 並列開発計画のレーンが、設計承認ゲートの判断をオーガナイザーへ求めて送るリクエスト。設計 PR の先頭の SHA を持つ | — | — | `docs/specifications/ndf-loop-human-answer-delivery.md` |
| 前のループ | — | 同じリポジトリの開発ループのうち、並列開発計画のレーンでないもの。その回答がまだの人の判断待ちは、オーガナイザーの質問の一覧に出す | — | — | `docs/specifications/ndf-loop-human-answer-delivery.md` |
| 当たらなかった回答 | — | オーガナイザーの回答のうち、オーナーのループの記録の行へ当てられなかったもの。回答は耐久の記録に残し、区分 unmatched の質問としてオーガナイザーの質問の一覧に出す | — | — | `docs/specifications/ndf-loop-human-answer-delivery.md` |
| 一覧の失敗の質問 | — | 状態の一覧の失敗が停滞の区切りより長く続いたときに、並列開発計画のオーガナイザーの耐久ワークフローが自分で立てる質問（kind は observe）。一覧の終了コードと標準エラーの末尾 1 行を持ち、一覧が成功に戻れば外れる | — | — | `docs/specifications/ndf-shared-venv-and-relay-ls-failure.md` |
| 状態の一覧 | — | ラッパーの relay.py ls --json が返す、名前つきのラッパーごとの状態（running・awaiting_approval・stopped など）と最後に動いた時刻の一覧。オーガナイザーはこれでレーンの状態を観測する | — | — | `docs/specifications/ndf-shared-venv-and-relay-ls-failure.md` |
| リリース待ち | — | リリースのリクエストを送り、回答を待たずに締めたループの 1 回の結果。まとめはまだ流していない | 配布待ち | — | `plugins/ndf/skills/development-workflow/references/loop.md` |
| リリースのリクエスト | — | レーンがリリース承認ゲートの手前で、リリースをオーガナイザーへ頼むために送る 1 件のメッセージ（parallel.py request）。テンプレートで出すリポジトリのレーンだけが送る | 配布の依頼 | — | `plugins/ndf/skills/development-workflow/references/parallel.md` |
| Issue の差し込み | — | リリースのリクエストのプランのコマンドが、Issue の番号の代わりに持つ `{plan_issues}`。ステップを流す時点に、プランの `課題` の空白区切りで埋まる | 課題の差し込み | — | `plugins/ndf/skills/development-workflow/references/parallel.md` |
| まとめたリリース | — | オーガナイザーが複数のレーンの Pull Request を 1 つのバージョンとして出すリリース。提示のプランとリリースのワークフローからなる | まとめた配布 | — | `docs/specifications/ndf-parallel-organizer.md` |
| 回答待ちのリクエスト | — | オーガナイザーに届いて、まだ回答していないリクエスト。設計の承認・リリース承認ゲート・承認ゲートの外の質問・耐久ワークフローが自分で立てた質問の 4 種類 | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 計画の閾値 | — | 計画全体の回答待ちのリクエストの件数の閾値。既定は 8 で、これを超えると計画のすべてのレーンを止める | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| レーンの閾値 | — | 1 つのレーンが送った回答待ちのリクエストの件数の閾値。既定は 3 で、これを超えるとそのレーンを止める | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 回答待ちの停止 | — | 回答待ちのリクエストが閾値を超えたため、レーンに新しい承認を生む作業を始めさせない状態。件数が閾値以下へ戻ると解ける | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 止める指示のファイル | — | 耐久ワークフローが今の回答待ちの停止の範囲を書き、レーンが区切りで読むファイル（answer-hold.json）。停止が無ければファイルも無い | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 再開のマーカー | — | 回答待ちの停止が解けたら起動するレーンを示すファイル（resume/<レーン>.mark.json）。レーンが止まるとき、または停止の間に回答を受けたオーナーへ置く | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 物理層 | — | 並行開発の実行の入れ物の軸。マシン → ラッパー → セッション → プロセスの順に入れ子になる | — | — | `docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md` |
| ロール層 | — | 並行開発の役割の軸。オーガナイザー → conductor → supervisor → worker の順に仕事を渡す | — | — | `docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md` |
| フロー層 | — | 並行開発の仕事の流れの軸。レーン → ループ → スプリント → フェーズ → 作業の順に入れ子になる | — | — | `docs/specifications/ndf-parallel-other-repo-lanes-and-outside-plan.md` |
| 今の起動 | — | 一時レーンでは、耐久ワークフローが最後に打った起動。通常のレーンでは、ラッパーが最後に起動した回 | — | — | `docs/specifications/ndf-parallel-durable-lane-launch.md` |
| レーンの再起動 | — | 止まった、または動かないレーンを `relay.py restart` で起動し直すこと。質問の選択肢の「再起動する」がこれに当たる | — | — | `docs/specifications/ndf-parallel-durable-lane-launch.md` |
| 計画のジャーナル | — | 1 つの並列開発計画を続けるのに必要な状態を、計画の保存先に持つ記録。受けた行を足す ledger.jsonl と、ジャーナルのチェックポイントからなる | — | — | `docs/specifications/ndf-parallel-plan-ledger.md` |
| 耐久ワークフローの作り直し | — | 失われた計画で、耐久ワークフローを新しく始めて計画のジャーナルから状態を戻すこと | — | — | `docs/specifications/ndf-parallel-plan-ledger.md` |
| ジャーナルのチェックポイント | — | 耐久ワークフローが自分の状態（回答したリクエスト・リリース記録・起動したレーン）と読み終えた位置を書く、計画の保存先の 1 ファイル。書くたびに全体を置き換える | — | — | `docs/specifications/ndf-parallel-plan-ledger.md` |
| 失われた計画 | — | 閉じていないのに、耐久ワークフローが動いていない計画。ERROR か、耐久の記録が無い状態を指す | — | — | `docs/specifications/ndf-parallel-plan-ledger.md` |
| 耐久の記録の退避 | — | 失われた計画の耐久の記録のファイルを、別の名前へ移すこと。同じ計画の新しい記録を同じ保存先で開くために行う | — | — | `docs/specifications/ndf-parallel-plan-ledger.md` |
| 業務時間 | — | 利用者が承認ゲートへ回答できる時間帯。進め方の設定に、時刻帯・曜日・始まりと終わりの時刻で書く。時間外は承認のリクエストを溜め、業務時間の始めにまとめて示す | — | — | `docs/specifications/ndf-work-during-approval-wait-and-business-hours.md` |
| 新しい承認を生む作業 | — | 設計のステップ（設計承認ゲートのリクエストを生む）を含む作業。ループのレーンではループの 1 回のプランに設計承認ゲートを含む作業、1 スプリントのレーンでは開始のステップから設計を書くステップへ行けるプラン。回答待ちの停止の範囲に入ったレーンは始めない | — | — | `docs/specifications/ndf-work-during-approval-wait-and-business-hours.md` |
| 承認が不要な作業 | — | 新しい承認を生む作業以外の作業。開発ループの中では承認した設計の実装と回答の届いた保留したループの 1 回の残り（ループは設計を承認していない Issue にモードに依らず設計のステップを置く）、1 スプリントのレーンでは設計 PR のマージ・実装・検査・リリースのプランがこれに当たる | 承認の要らない作業 | — | `docs/specifications/ndf-work-during-approval-wait-and-business-hours.md` |
| 次に始めるプラン | — | 1 スプリントのレーンのスプリントで、ステージの並びの先頭から見て、結果が完了でも承認ゲートでもないプランを持つ最初のステージの、そのプランの集まり。回答待ちの停止の範囲で回答を受けたレーンを起動するかを決める | — | — | `docs/specifications/ndf-work-during-approval-wait-and-business-hours.md` |
| 溜めたリクエスト | — | 業務時間外にオーガナイザーが利用者へ問わずに持っておく、設計の承認と質問のリクエスト。業務時間の始めにまとめて示す | — | — | `docs/specifications/ndf-work-during-approval-wait-and-business-hours.md` |
| 立ち上がりの確認 | — | 耐久ワークフローが起動かレーンの再起動を打った後に、レーンの状態の一覧でそのレーンが動いている（または打った時刻より後に動いた）と読めるまで、決まった間隔で一覧を読むこと。上限は既定 120 秒 | — | — | `docs/specifications/ndf-parallel-durable-lane-launch.md` |
| 起動の再試行 | — | 立ち上がりの確認で立ち上がらなかった起動かレーンの再起動を、耐久ワークフローがもう 1 回だけ打つこと。2 回目も立ち上がらなければ区分 spawn の質問を立てる | — | — | `docs/specifications/ndf-parallel-durable-lane-launch.md` |
| 手順どおりの停止 | — | 一時レーンが、リリース承認ゲートのリクエストか settle を送った後に自分のラッパーを止めること。区分 helper の質問の対象にしない | — | — | `docs/specifications/ndf-parallel-durable-lane-launch.md` |
| 長い待ち | — | オーガナイザーが次の知らせまで待つ見込みの時間が長く、状況報告を続けるよりセッションを切り替えた方が入力の費用が小さいと parallel.py wait が判定する待ち | — | — | `docs/specifications/ndf-parallel-organizer-long-wait.md` |
| 状況報告 | — | parallel.py wait が上限で戻ったときに、オーガナイザーがレーンごとの様子を利用者へ 1 行ずつ出す報告 | — | — | `docs/specifications/ndf-parallel-organizer-long-wait.md` |
| 切り替えの判定 | — | parallel.py wait が上限で戻るときに出す「切り替える」「報告して待つ」の判定と、その材料（metrics.switch） | — | — | `docs/specifications/ndf-parallel-organizer-long-wait.md` |
| プロンプトキャッシュの寿命 | — | 会話の入力がプロンプトキャッシュに残る時間。最後に使われた時点から数える | — | — | `docs/specifications/ndf-parallel-organizer-long-wait.md` |
| 出し直しの提示 | — | まとめたリリースで、承認の回答の時点でベースブランチが承認したコミットより進んでいたとき、加わった範囲を添えて同じリリース承認ゲートをもう 1 回出す提示（represent: true）。承認したコミットのまま出すバージョンより前に始めた計画の記録の再実行でだけ現れ、新しく始めた計画では出さない | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 加わった範囲 | — | まとめたリリースで、提示 1 で承認したコミットから承認の回答の時点のベースブランチの先頭までに入った変更。新しく始めた計画では今のリリースに入らず、次のリリースの範囲に入る | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 文書だけの範囲 | — | 加わった範囲のファイルを設定 docs で分けて、コードのファイルと振る舞いを決める文書が 0 件、文書のファイルが 1 件以上の範囲。出し直しの提示を省く条件 | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 出し直しを省く | — | 加わった範囲が文書だけの範囲のとき、出し直しの提示を出さず、新しい範囲で確定してリリースへ進むこと | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 確かめ直しの範囲 | — | まとめたリリースで出し直しを省いたとき、提示 1 のコミットから提示 2 の承認資料を作った時点のコミットまでに入った変更。判定の後にベースブランチが進めば加わった範囲より広くなる。引き継いだ承認を記録する前にこの範囲が文書だけかを確かめる | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| 引き継いだ承認 | — | まとめたリリースで出し直しを省いたとき、提示 1 への承認を提示 2 の承認として回答の記録に書いたもの。何を引き継いだかを記録の what に残す | — | — | `docs/specifications/ndf-parallel-organizer.md` |
| Issue のまとまり | — | 並列開発計画のレーンに行（input・rows）を直接書くときは、同じスプリントの中で 1 つの実装の Pull Request としてレビューする Issue の組。1 つのスプリントに複数のまとまりを置け、まとまりごとに実装の Pull Request を作る。スプリント実行計画では、この組を 1 つの作業として書き、1 つのスプリントで進める。そのスプリントで作る実装の Pull Request の分け方は、スプリントの中の実装計画で決める。1 件の Issue だけのまとまりもある | 課題のまとまり | — | `docs/specifications/ndf-parallel-issue-bundles.md` |
| 代表の Issue | — | Issue のまとまりの先頭の Issue。まとまりの設計文書と実装の Pull Request はこの Issue の番号で作り、ほかの Issue の受け入れ条件をマージする | 代表の課題 | — | `docs/specifications/ndf-parallel-issue-bundles.md` |
| 疎なまとまり | — | 触る場所の見込みが互いに重ならない、Issue のまとまりの組 | — | — | `docs/specifications/ndf-parallel-issue-bundles.md` |
| まとまりごとのレビュー | — | 1 つの Issue のまとまりの Issue が変えた差分だけを範囲にした cross-review | まとまりの単位のレビュー | — | `docs/specifications/ndf-parallel-issue-bundles.md` |
| 起動の待ち | — | 行を始める起動をせず、次の周で実行し直すこと。マシン全体の稼働中のレーンとほかの動いている名前つきのラッパーの数に 1 を足すと上限を超えるとき・起動の排他を取れないとき・ラッパーの一覧を読めず自分の計画だけで上限を超えるときに耐久ワークフローが置く。起動の失敗に数えない | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 起動の排他 | — | 同じマシンの耐久ワークフローが、稼働中の数を数えてからレーンを起動するまでを 1 つずつ行うための排他（<状態の保存先>/parallel/admit.lock） | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 1 スプリントのレーン | — | 並列開発計画のレーンのうち、最初の入力が Issue の番号（`/goal /ndf:development-workflow #<課題>`）のもの。開発ループのレーン・一時レーンと区別する | — | — | `docs/specifications/ndf-parallel-lane-end-and-verify-close.md` |
| まとめ | — | リリースの後に流す作業のまとまり（`supervise.py new close` のプラン）。確定仕様化・Issue を閉じる・リリース後テスト・振り返り・棚卸しを持つ | — | — | `docs/specifications/ndf-parallel-lane-end-and-verify-close.md` |
| バージョンが不要なまとめ | — | まとめのうち、出したバージョンが無くても流せる作業（確定仕様化・振り返り・棚卸し）。1 スプリントのレーンはリリースの回答を待たずに流す | バージョンの要らないまとめ | — | `docs/specifications/ndf-parallel-lane-end-and-verify-close.md` |
| バージョンが必要なまとめ | — | まとめのうち、出したバージョンの上でしか流せない作業（リリース後テストと、その結果で Issue を閉じる作業） | バージョンの要るまとめ | — | `docs/specifications/ndf-parallel-lane-end-and-verify-close.md` |
| レーンの終わり | — | 1 スプリントのレーンがバージョンが不要なまとめを流し切った時点。終わりの記録として耐久ワークフローが読める保存先に残り、耐久ワークフローがそのレーンのラッパーを止める | — | — | `docs/specifications/ndf-parallel-lane-end-and-verify-close.md` |
| 終わりの記録 | — | レーンの終わりを示す記録。耐久ワークフローはこの記録のある止まったレーンだけを終わったと数え、無いまま止まったレーンは再開のマーカーで起動する | — | — | `docs/specifications/ndf-parallel-lane-end-and-verify-close.md` |
| 止められなかったレーンの質問 | — | 終わりの記録のあるレーンを耐久ワークフローが止められなかったときに立てる質問（kind は halt）。止める 1 行を持ち、レーンが止まって観えるまで消えない | — | — | `docs/specifications/ndf-parallel-lane-end-and-verify-close.md` |
| 終わりの記録の無い停止の質問 | — | 1 スプリントのレーンが終わりの記録も回答待ちも無いまま停滞の区切りより長く止まって観えたときに、耐久ワークフローが立てる質問（kind は unended）。「終わったと数える」で終わりの記録を書く | — | — | `docs/specifications/ndf-parallel-lane-end-and-verify-close.md` |
| 中身の無いリクエスト | — | リリースのリクエストのうち、載せた Pull Request がすべてマージされずに閉じたもの。耐久ワークフローはリリースを組まずに、バージョンなしのリリース済みと理由（閉じた Pull Request の番号）で回答して外す | — | — | `docs/specifications/ndf-parallel-empty-requests-and-settled-gates.md` |
| 処理済みのリリース承認ゲート | — | 計画のジャーナルで、同じ連番の確定か締めの行がそれより後にあるリリース承認ゲートの行。回答待ちのリクエストに数えない | — | — | `docs/specifications/ndf-parallel-empty-requests-and-settled-gates.md` |
| 確定の後の承認ゲート | — | 並列開発計画で、リリース承認ゲートの承認（確定）を受けた後に、リリースのワークフローが承認ゲート（終了コード 10）で終わること | — | — | `docs/specifications/ndf-parallel-helper-confirmed-gate-and-launch-wait.md` |
| リクエスト | `request` | 並列開発計画のレーンか一時レーンがオーガナイザーへ送る質問・承認の求め。ジャーナルに 1 行で残り、id を持つ | 依頼 | — | `docs/specifications/ndf-parallel-helper-confirmed-gate-and-launch-wait.md` |
| 同じ質問 | — | 並列開発計画で、一時レーンの区分つきの質問のうち、同じ一時レーンの名前・同じ区分・同じ質問の対象（ブランチなら HEAD のコミットの 40 桁まで）を持つもの。言い回しの違いは数えない。1 スプリントのレーンと開発ループのレーンの質問は比べず、質問の対象が空の質問はどの質問とも同じ質問にならない | — | — | `docs/specifications/ndf-parallel-sprint-design-gate-and-helper-reused-answers.md` |
| 起き直し | — | 止まった一時レーンを、耐久ワークフローが同じ名前で起動し直すこと | — | — | `docs/specifications/ndf-parallel-helper-confirmed-gate-and-launch-wait.md` |
| 質問の対象 | — | 並列開発計画で、区分つきの質問が操作する対象を表す 1 つの文字列。`<ブランチ名>@<HEAD のコミットの 40 桁>` か `#<課題か PR の番号>`。`request-ask` が質問の文の対象の行から読み、ブランチの HEAD のコミットは質問を受けた時点に求めて足し、計画のジャーナルのリクエストの行の `target` に残す | — | — | `docs/specifications/ndf-parallel-sprint-design-gate-and-helper-reused-answers.md` |
| 対象の行 | — | 区分つきの質問の最初の質問の文に置く `対象: <ブランチ名>` か `対象: #<番号>` の 1 行。`request-ask` が質問の対象を読む唯一の場所で、複数あれば最後の行を使う | — | — | `docs/specifications/ndf-parallel-sprint-design-gate-and-helper-reused-answers.md` |
| 承認の行 | — | 1 スプリントのレーンが設計 PR のマージの承認を求める区分 `ndf-gate:1` の質問の、最初の質問の文に置く `承認: #<設計 PR の番号>` の 1 行。`request-ask` が設計承認のリクエストに組む質問を見分ける唯一のマーカーで、質問の文のほかの場所で PR を指しても設計承認のリクエストにならない | — | — | `docs/specifications/ndf-parallel-sprint-design-gate-and-helper-reused-answers.md` |
| 回答の引き継ぎ | — | 起き直した一時レーンの同じ質問へ、前の起動で送ったリクエストの回答を当てるか、回答待ちのリクエストの id を返すこと。どちらの場合も新しいリクエストの行を書かず、計画のジャーナルに `reused` の行で残る | — | — | `docs/specifications/ndf-parallel-sprint-design-gate-and-helper-reused-answers.md` |
| 一時レーンの空き待ち | — | 一時レーンの起動が、別の一時レーンが動いているために断られた後、耐久ワークフローが前の一時レーンが止まるまで区分 `spawn` の質問を立てずに待つこと。上限は既定 3,600 秒 | — | — | `docs/specifications/ndf-parallel-helper-confirmed-gate-and-launch-wait.md` |
| 設計承認のリクエスト | — | 並列開発計画のレーン（開発ループのレーンと 1 スプリントのレーン）が設計承認ゲートでオーガナイザーへ送る、設計 PR の承認のリクエスト。計画のジャーナルの `kind: gate1` の行で、`answer --approved` が設計 PR をマージし、MVV 判定と古いリクエストの整理が掛かる | — | — | `docs/specifications/ndf-parallel-sprint-design-gate-and-helper-reused-answers.md` |
| 区分つきの質問 | — | `metadata.source` に区分（`ndf-gate:<番号>`・`ndf-ask:<名前>`）を持つ `AskUserQuestion`。並列開発計画のレーンと一時レーンが出すと、質問の hook が `parallel.py request-ask` でオーガナイザーへ送り、計画のジャーナルの `kind: ask` の行になる。1 スプリントのレーンの区分 `ndf-gate:1` の質問が、承認の行で承認ゲートで終わった設計 PR を 1 本だけ指し、その PR が開いていて先頭のコミットを読めたときは `kind: gate1` の行（設計承認のリクエスト）になる | — | — | `docs/specifications/ndf-parallel-sprint-design-gate-and-helper-reused-answers.md` |
| マシンの設定 | — | 同時に動かす稼働中のレーンと名前つきのラッパーの数の上限を、マシンごとに状態の保存先（relay/hub/cap.json）へ置く値。ndf relay cap が書き、リレーハブと耐久ワークフローが判定のたびに環境変数と上限の設定より先に読む | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 稼働中のレーン | — | 実行中の行を持つか、ラッパーが動いているレーンのうち、待機レーンでないもの。承認ゲートでない質問・CI・背景の作業を待つ行を持つレーンを含む。マシン全体の同時実行の上限はこの数とほかの名前つきのラッパーを 1 本ずつ数える | マシンのプランの本数 | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 待機レーン | `standby` | 並列開発計画のスプリントの行を実行中に持ち、フェーズの待ちか、設計承認ゲート・リリース承認ゲートの回答待ちを 1 つ以上持つレーン。待ちごとに、その待ちを覆う待機を出た記録（standby_left）が書かれるまでは、回答や待ちの解消が記録された後も待機レーンとして数える。同じレーンで次の待ちが起きれば、その待ちで再び待機レーンになる。マシン全体の稼働中の数に入れない。claude は止めずに残す | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 起動の許可 | — | 耐久ワークフローが行を始める起動の前に、マシンの起動の排他の中で稼働中の数を数え、上限に収まるときだけ起動させる判定。収まらなければ起動の待ちに置く | — | — | `docs/specifications/ndf-parallel-machine-plan-limit.md` |
| 変えたファイル | `changed_files` | ユニットの PR の差分に現れたファイル。計画を進める耐久ワークフローが拾ってレーンの行に記録し、重なりの知らせだけに使う。レーンの触る場所には足さない。計画の検査（I13）では断らない | — | — | `docs/specifications/ndf-parallel-touches-observation.md` |
| 重なりの知らせ | `touches_overlap` | 同じ時間帯に動く 2 本のレーンの触る場所か変えたファイルが重なったことを、オーガナイザーへ伝えるリクエスト。別の計画のレーンとの重なりも含む | — | — | `docs/specifications/ndf-parallel-touches-observation.md` |
| 消えたレーン | — | 再開の判定で、実行中の作業（スプリントか開発ループ）を持ち、ラッパーが動いていないと確かめられ、記録の読み取りの失敗・動いている工程の処理・回答待ちによる持ち越しにも当たらないレーン | — | — | `plugins/ndf/skills/development-workflow/references/parallel.md` |
| 再開の指示 | `row_recovery_requested` | 実行中か区切りで止めた計画に ndf lanes start を実行するか、--instructed を付けずに ndf lanes run で監視を再開したときに、実行中の作業へ記録する指示。耐久ワークフローは、指示のあった作業のレーンが消えていれば 1 回だけ起動し直す | — | — | `plugins/ndf/skills/development-workflow/references/parallel.md` |
| フェーズ | — | 並列開発計画が排他と順序を決める区切りで、工程の定義の `metadata.ndf.phase` が表す、触る共有のものが同じ工程のまとまり。設計・実装・リリース・確定仕様化・検証・振り返り・棚卸しの 7 つで、フェーズの表（`contracts/workflow/phases.json`）が規則を持つ。supervisor が通す工程のグループ（ndf-workflow のフェーズ）とは別の語。計画がレーンに流す最小のまとまりで、待機レーンが待機を出て次のフェーズを始めるときに、マシン全体の上限の判定を通る | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| フェーズの排他 | — | ほかのレーンの行との間で、同じフェーズに入ってよいかを決める規則。`none`・`after_touches`・`registered_paths`・`organizer_batch` の 4 種類 | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| フェーズの順序 | — | 同じ行の中で、どのフェーズが終わった後に始めてよいか。フェーズの表の `requires` が持ち、排他とは別に判定する | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| フェーズの待ち | — | 行がフェーズの最初の工程の手前で、そのフェーズの排他が許すまで止まっている状態。レーンのステートマシンの `row_held` で表す。実装の待ちはその 1 つ | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| ターンを終える合図 | `TURN_END` | 並列開発計画のレーンで、NDF のコマンドが、自分では進められない待ち（フェーズの待ち・計画へ出したリリース承認ゲートの回答待ち）に入り応答を終えてよいことを示す 1 文。待ちの結果・レーンの `/goal` の終わりの条件・本文の待ちの検査が同じ定数から読む | — | — | `docs/ndf/detail/legacy-workflow.md` |
| 担い手 | — | フェーズの工程を流す主体。フェーズの表の `carrier` に、レーンの conductor（`lane`）かオーガナイザー（`organizer`）の値で持つ | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| 設計のフェーズ | — | 工程の定義の `metadata.ndf.phase` が `design` の工程の並び。設計承認ゲートと設計 Pull Request のマージを含む | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| 実装のフェーズ | — | 工程の定義の `metadata.ndf.phase` が `implement` の工程の並び（`standard` では実装〜Pull Request） | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| 実装の待ち | — | スプリントの行が実装のフェーズの最初の工程の手前で、レーンの `after` と、その行に当たる後ろの行の after を満たし、`touches` が確定するまで止まっている状態 | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| 意味の依存 | — | 片方の Issue の変更が、もう片方の Issue が作るインターフェースや決定を前提にすること。GitHub の Issue の依存（blocked by）で表し、ndf run はそれで順番を守る。触るファイルの重なりでは順番を付けない | — | — | `docs/ndf/design.md` |
| 空いた時間にやることの一覧 | — | 計画のステートマシンが持つ、マシンのスロットが空いたときに耐久ワークフローが新しいレーンとして流す Issue の並び。優先順位の順に並ぶ | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| 割り当て | — | 耐久ワークフローが、空きのある読み直しで、空いた時間にやることの一覧の先頭の Issue を新しいレーンとして計画へ足すこと | — | — | `docs/specifications/ndf-parallel-plan-phases-and-idle-list.md` |
| 見守りプロセス | `keep` | 並列開発計画ごとに 1 本動き、計画を進める耐久ワークフローを子として起動して、落ちたら起動し直し、プラグインの新しいバージョンが入ったら新しいバージョンで起動し直すプロセス（ndf lanes keep） | — | — | `docs/specifications/ndf-parallel-unattended-progress.md` |
| 一時的な失敗 | — | 並列開発計画の耐久ワークフローで、時間が経てば解ける失敗。ステートマシンの DB の混雑による StoreBusy（database is locked で待ちの上限を超えたもの）のうち、繰り返しても外の操作（レーンの起動・回答の送信・git や GitHub の操作）を繰り返さない耐久ステップで起きたものだけを指し、コードの例外は含めない。そのステップの中で自動でリトライし、上限を超えて記録されたら失敗したステップから自動で流し直す。回答の返送やリリースのステップで、外の操作が済んだかを記録から確かめられない失敗は一時的な失敗に数えず、自動では続けない。見守りプロセスの知らせに従ってオーガナイザーが確かめてから続ける（#5550） | — | — | `docs/specifications/ndf-parallel-store-busy-and-failed-run-fork.md` |
| 回答の返送 | — | オーガナイザーが記録した回答を、計画を進める耐久ワークフローがレーンへ渡し、レーンが受け取った記録を見てリクエストを閉じること | — | — | `docs/specifications/ndf-parallel-unattended-progress.md` |
| リリースの提示のリクエスト | `release_ready` | 計画を進める耐久ワークフローがまとめたリリースを承認の質問の用意まで組み立てた後に開く、オーガナイザーへ承認の質問を求めるリクエスト | — | — | `docs/specifications/ndf-parallel-unattended-progress.md` |
| 確かめ待ち | `verifying` | ndf queue で、ndf run が partial（マージしたが満たしていない受け入れ条件が残った）で終わった Issue を、閉じず流し直さず待ち行列の外に置いた状態。Issue の本文の `## 進行` に確かめの結果が書かれるか、受け入れ条件が書き換えられると外れる。残りにコードの作業がある Issue は入れない | — | — | `plugins/ndf/src/ndf/domains/queue/settle.py` |
| Issue のロック | `refs/ndf/lock` | ndf run が工程を始めるときに Issue に掛け、done・partial と、掛けた後に Issue が閉じていたときに外す、マシン間の期限つきのマーカー（git ref refs/ndf/lock/<番号>）。指すコミットにマシンの名前・掛けた時刻・期限・今の工程・最後に進んだ時刻を持つ。待ち行列に並べただけの Issue には掛けず、止まった Issue のものは延ばさない。期限の切れたロックは別のマシンが取り直す | — | — | `plugins/ndf/src/ndf/domains/run/lock.py` |
| マージの順番の押さえ | `hold` | merge の工程に着いた ndf run の Issue が、マージされるまで記録と Issue のロックに書いておく、押さえた時刻と実際に変えたファイル。ファイルの重なる後の PR はこれが消えるまでマージを待つ | — | — | `plugins/ndf/src/ndf/domains/run/order.py` |
| 版上げのロック | `refs/ndf/lock/release` | ndf run --release が版上げの間だけリポジトリに 1 つ掛ける、マシン間の期限つきのマーカー（git ref refs/ndf/lock/release）。取れなければ版上げを始めない。成功・失敗・承認待ちのどれで終わっても外す | — | — | `plugins/ndf/src/ndf/domains/run/lock.py` |
| Issue の依存（blocked by） | `blocked_by` | GitHub の Issue の依存の機能で、ある Issue が前提にする別の Issue を指すリンク。ndf queue は判断の AI が見つけた意味の依存をここへ足し、外すと決めたものは理由を本文に残して外す。開いた blocked by が残る Issue は流さない。相手がすべて確かめ待ちの Issue なら待たない | — | — | `plugins/ndf/src/ndf/domains/queue/observe.py` |
| 起票元 | `from_label` | ndf queue が利用先のリポジトリで見つけた NDF の不具合を NDF のリポジトリへ起票したときの、起票したリポジトリ（owner/name）。本文の先頭とラベル `ndf: from <リポジトリ>` に残し、マシンの名前は使わない。起票元を計画に持つマシンはその Issue を先に流し、ほかのマシンは空いたときだけ流す | — | — | `plugins/ndf/src/ndf/domains/queue/ndf_bug.py` |
| リポジトリの優先 | `priority` | ndf queue の計画にあるリポジトリの、空いたスロットを埋める順（1 以上の整数。小さいほど先）。`ndf queue --priority` でマシンごとに決め、ほかのマシンと共有しない。決めていないリポジトリは最後に置く。リポジトリの中の Issue の順は変えない | — | — | `plugins/ndf/src/ndf/domains/queue/priority.py` |
| 同時に流す数の上限 | `concurrency` | ndf queue の計画が、すべてのリポジトリを合わせて同時に流す ndf run の数の上限（1 以上の整数）。`ndf queue --concurrency` でマシンごとに決め、回っている計画を止めずに変えられる。承認待ちと止まった Issue は数えない | — | — | `plugins/ndf/src/ndf/domains/queue/concurrency.py` |
| 流してよい範囲 | `scope` | ndf queue の計画にあるリポジトリで、流す・閉じる・まとめることを許す Issue の範囲（マイルストーン 1 つかラベル 1 つ）。`ndf queue --scope` で人がマシンごとに決め、外すまで残る。範囲の外の Issue は、判断の AI が選んでもスクリプトが流さない。決めていないリポジトリはすべての開いている Issue が範囲に入る。設定 `queue.authors` で絞っている間（公開リポジトリの既定）は、書き込み権限のある人と ndf queue 自身が作成した Issue と、流してよいラベルの効く Issue だけが入る | — | — | `plugins/ndf/src/ndf/domains/queue/scope.py` |
| 流してよいラベル | `go_label` | 書き込み権限の無い人や bot が作成した Issue を流してよい範囲へ入れるラベル（設定 `queue.go_label`。既定 `ndf: go`）。書き込み権限のある人が付けたときだけ効き、付けた後に本文か題が変わると、付け直すまで効かない | — | — | `plugins/ndf/src/ndf/domains/queue/authors.py` |
| 計画の事象 | `events` | ndf queue の計画に起きた変化（Issue が終わった・止まった、人に問う、バージョンを出した、流しているものが無くなったなど）を、番号の順に計画の記録へ残したもの。ndf queue --wait が前の待ちの番号より後を読み、オーガナイザーの状況報告にする | — | — | `plugins/ndf/src/ndf/domains/queue/events.py` |
| 一時領域 | `Scratch` | 一時ファイルを置くディレクトリ。OS の一時領域（/tmp など）と、ndf run が Issue の工程ごとに OS の一時領域の直下へ作り、工程の子へ TMPDIR で渡して、工程が終われば丸ごと消す専用の一時領域がある | — | — | `plugins/ndf/src/ndf/domains/run/scratch.py` |
| 待っている理由 | `waits` | ndf queue --status が、待機中の Issue（待ち行列のものと、開いた blocked by が残って待ち行列に入らないもの）に種類の値で出す、まだ流し始めない理由。空き待ち（slot）・blocked by の完了待ち（blocked_by）・アカウントの上限（account_limit）・認証切れ（auth）・中断中（paused）・ほかのマシンが流している（other_machine）で、当たるものをすべて並べる | — | — | `plugins/ndf/src/ndf/domains/queue/status.py` |
| 見回りで流し直す続き | `patrol` | `ndf queue` が休みの読み直しで見つけた、必須のチェックが現れずに止まった `ndf run` を、判断を待たずに止まった工程から起動する続き。承認の回答を渡す続きと同じく、スロットの空きを待たずに起動し、一時的に上限を超えてよい | — | — | `docs/ndf/detail/queue.md` |
| まだ出さないの止め | `release_stop` | `ndf queue` の計画に残す、人がバージョンを出すかの質問に「まだ出さない」と回答したことと、添えた条件（閉じるのを待つ Issue の番号）。人が出すと回答するまで、同じリポジトリではもう一度問わず、出さない。条件の Issue が閉じると外れ、1 回だけもう一度問う | — | — | `docs/ndf/detail/queue.md` |
