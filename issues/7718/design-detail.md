# NDF 設定の質問: どの答えが、どの設定を決めるか（#7718）

[design.md](./design.md) の「質問」の詳細です。前半は、質問ごとに属するキーと、答えごとの値を示します。後半は、コマンドと質問の形です。

表の「既定」「今の値」「事実」「案」は、design.md の「答えから値を決める」の決め方です。どの質問にも、ここに書かない 4 つ目の選択肢「今のままにする」があり、選ぶと属するキーはすべて「今の値」になります。推す答えに使う段階が未回答なら、#7714 の質問が推す値で代えます。

表の値は、まだ書いていないキーに当てる値です。すでに値が書いてあるキーには、design.md の「答えから値を決める」の決まりを先に当てます。対応表の値をそのまま当てる選択肢（`loosens`）は、次のものです。ほかの選択肢では、前からある守りの値が残ります。

| 質問 | 表の値をそのまま当てる選択肢 |
| --- | --- |
| 任せる範囲・守る所・確かめ・環境と公開 | 任せる・決めない・速さを優先・検証環境と、外への公開 |
| 段階・届け方・使う人 | すべて（今の値を別の値に選び直す質問で、変わる値を必ず見せる） |
| 目指す姿・受ける Issue | 置かない・担当者で絞らない |
| 文書と見張り | 見張りだけ・できるだけ任せない |

実装の後は、`plugins/ndf/contracts/data/setting-questions.json` を正とします。

## 守りの方針

### 任せる範囲（`autonomy`）

「AI が人に聞かずに進めてよいのは、どこまでですか」

| キー | 慎重に | 標準 | 任せる |
| --- | --- | --- | --- |
| `backlog.auto_threshold` | 値: 20（早めるのは、いちばん影響の大きい直しだけ） | 既定（8） | 値: 5 |
| `ask.cost` | 既定（費用が掛かるものは聞く） | 既定 | 値: 10 ドルを超える費用だけ聞く |
| `features.design_first` | 既定（設計の承認を分ける） | 既定 | 値: `false`（設計の承認を分けない） |
| `ask.mode` | 既定（区分の無い質問を断る） | 既定 | 既定 |
| `ask.allow`・`ask.extra` | 今の値 | 今の値 | 今の値 |

- 推す答え: 段階が `initial` なら「標準」、`production` か未設定なら「慎重に」、`early` なら「標準」。「任せる」は推さない
- `ask.mode`・`ask.allow`・`ask.extra` は、どの方針でも緩める理由が無いので変えない。値を変えたい人は、設定を直接書く

### 守る所（`protected`）

「人の承認やレビューなしに変えてはいけないのは、どこですか」

| キー | 広く守る | 要点だけ守る | 決めない |
| --- | --- | --- | --- |
| `pace.boundary_paths` | 案: 認証・権限・データの移行・本番の設定・公開しているインタフェースのパス | 案: 認証・権限・データの移行のパス | 既定（無し） |
| `run.review_paths` | 上と同じ案 | 上と同じ案 | 既定（無し） |
| `project.accountability` | 案: README や契約の文書に、外の監査・認証・顧客への説明の責任が書いてある所 | 同左 | 既定（無し） |

- 推す答え: 当たるパスがあれば「要点だけ守る」、段階が `production` なら「広く守る」、当たるパスが無ければ「決めない」
- 案のパスは、当たるファイルが 1 つも無ければスクリプトが断る
- 「広く守る」「要点だけ守る」で、説明の責任の記述が見つからなければ、`project.accountability` は決まらない。追加の質問で「外へ説明する責任のある所はあるか」を聞く

### 確かめ（`checks`）

「マージと完了の前に、どこまで確かめますか」

| キー | 念入りに | 標準 | 速さを優先 |
| --- | --- | --- | --- |
| `project.ci` | 事実: PR で流れるチェックのすべて | 事実: GitHub で必須にしているチェック | 標準と同じ |
| `project.budget` | 事実: 今の件数を上限にする | 既定（比べない） | 既定 |
| `features.safety_check` | 値: `true` | 既定（`false`） | 既定 |
| `verify.settled_at` | 既定（リリースしたもので確かめる） | 既定 | 検証環境のブランチがあれば、値: `staging`。無ければ既定 |
| `project.toolchain` | 事実: CI のワークフローに書いてあるバージョン | 同左 | 同左 |
| `project.workflow.commit_tools` | 事実: commit の hook が使うコマンド | 同左 | 同左 |
| `review.profile.waive_kinds` | 今の値 | 今の値 | 今の値 |

- 推す答え: 段階が `production` なら「念入りに」、ほかは「標準」
- CI が無いと確かめられたリポジトリでは、`project.ci` と `project.toolchain` は既定にする。読めなかったときは、決まらないキーにする

### 環境と公開（`exposure`）

「AI が使ってよい環境と、外から見えてよい範囲は、どこまでですか」

| キー | 手元だけ | 検証環境まで | 検証環境と、外への公開 |
| --- | --- | --- | --- |
| `verify.environments` | 既定（無し） | 案: 名前・説明・届く手段 | 検証環境までと同じ |
| `worktree.testenv.expose` | 既定（公開しない） | 既定（公開しない） | 案: 公開するホスト名の基底・期限・開け閉めのコマンド |
| `worktree.testenv`（`expose` と `shared_store` のほか） | 今の値 | 案: ポートとリセットのコマンド | 検証環境までと同じ |
| `runtimes.allowed` | 今の値 | 今の値 | 今の値 |

- 推す答え: 検証環境の跡（デプロイの設定・Compose のファイル）があれば「検証環境まで」、無ければ「手元だけ」。「検証環境と、外への公開」は推さない
- 公開のホスト名やコマンドの案を作れなければ、`worktree.testenv.expose` は決まらず、公開しないまま残る

## 運用の質問

人が決めるキーは、守りの方針と同じく表で決めます。AI が決めるキーには表を作らず、答えを材料に AI が根拠を残して決めます。人が決めた値と決めた者の分からない値を変えるときだけ、AI の案を選択肢に並べ、選ばれた値を書きます。

### 目指す姿（`purpose`）

「このリポジトリは、だれのために、何を目指しますか」

| キー | 案のとおりに書く | 要点だけ書く | 置かない |
| --- | --- | --- | --- |
| `mvv.body` | 既定（`mvv.md`） | 既定（`mvv.md`） | 既定（ファイルは作らない） |
| `mvv.settings`・`mvv.versions` | 案: README と Issue から作った目的・目指す姿・判断の基準の承認の記録 | 案: 目的と目指す姿だけの承認の記録 | 既定（無し） |

- 推す答え: README に目的の記述があれば「案のとおりに書く」、無ければ「置かない」
- 本文の案は質問の資料として見せる。直したい所を文で答えると、追加の質問に直した案が載る

### 届け方（`delivery`）

「変更を、どう利用者へ届けますか」

| キー | そのまま届ける | リリースにまとめる | 検証環境を通す |
| --- | --- | --- | --- |
| `project.branch_strategy` | 案: マージがそのまま本番になる差分 | 案: タグかリリースのブランチで出す差分 | 案: 検証のブランチを通してから出す差分 |

- 差分は `ndf project branch-strategy` が作り、選択肢にはそのハッシュを付ける。作れない選択肢は出さない
- 推す答え: 今あるブランチとリリースの跡に、いちばん近いもの
- AI が決めるキー（15 個）: `release.*`（`release.debt.*` を除く）・`project.workflow.pull_request.*`・`project.workflow.regenerate`・`verify.arrival`

### 文書と見張り（`docs`）

「文書の手入れと健全さの見張りを、どこまで NDF に任せますか」

| キー | 任せる | 見張りだけ | できるだけ任せない |
| --- | --- | --- | --- |
| `project.workflow.doc_patrol` | 文書の目次があれば、事実: その場所。無ければ既定（巡回しない） | 既定（巡回しない） | 既定（巡回しない） |
| `project.workflow.split_docs` | 既定（自動で切り替える） | 値: 切り替えない | 値: 切り替えない |
| `project.workflow.health` | 既定 | 既定 | 値: 同時に開く Issue を 1 件にする |
| `project.workflow.assembled_docs` | 今の値 | 今の値 | 今の値 |
| `project.docs` | 事実: 文書の置き場と、文書を読むテスト | 同左 | 同左 |

- 推す答え: 「任せる」。`production` で文書の承認の決まりがあれば「見張りだけ」
- AI が決めるキー（21 個）: `glossary.*`・`instructions.*`・`design.*`

### AI が決めるキーだけの質問

次の 3 つは、人の値を変えるときにだけ出します。

| 質問 | 選択肢 | 属するキー |
| --- | --- | --- |
| 仕事の受け方（`intake`）「何を、どこから取り込んで仕事にしますか」 | 人が書いた Issue だけ・AI が見つけた改善も・依存の更新も | `backlog.*`（`auto_threshold` を除く）・`issue-items.*`・`project.issues`・`project.materials`・`organizer.commands`・`estimate.*`・`queue.discover_*`・`queue.dependencies`・`queue.sub_patrols`・`queue.judge_out_of_scope`（20 個） |
| 開発とテスト（`workshop`）「何で作り、何で確かめますか」 | 今ある CI に合わせる・手元の手順に合わせる・両方を通す | `project.test`・`worktree.*`（`testenv` と `testenv.expose` を除く）・`local-env.*`・`review.*`（`waive_kinds` を除く）・`release.debt.*`・`queue.debt_*`（32 個） |
| 費用と速さ（`speed`）「費用と速さの、どちらを優先しますか」 | 費用を抑える・釣り合い・速さ | `run.*`（`review_paths` を除く）・`relay.*`・`resources.*`・`queue.judge_talk`・`queue.judge_compare_count`（70 個） |

`project.phase` は #7714 の質問だけが決めます。`project.analysis` は決めなくてよいキーで、どの質問にも属しません。

## PC と個人の質問

### 使う人（`user`）

「この PC で NDF を使うのは、だれですか」

| キー | 開発に慣れた人 | 初めての人 | 子ども |
| --- | --- | --- | --- |
| `beginner.stage` | 既定（使わない） | 案: 段階の名前 | 既定（使わない） |
| `kids.stage` | 既定（使わない） | 既定（使わない） | 案: 段の名前 |
| `features.beginner_mode` | 既定（`true`） | 既定 | 既定 |

- 推す答え: 今の値に合うもの。書いていなければ「開発に慣れた人」
- AI が決めるキー（3 個）: `kids.kanji`・`notify.*`

### 受ける Issue（`workload`）

「この PC に、どの Issue を任せますか」

| キー | 自分の担当だけ | 自分の担当のうち、決めた範囲だけ | 担当者で絞らない |
| --- | --- | --- | --- |
| `queue.assignee` | 既定（`me`） | 既定（`me`） | 値: `all` |
| `queue.scope` | 既定（絞らない） | 案: マイルストーンかラベル | 今の値 |
| `features.issue_approval` | 既定（ほかの人の文を確かめる） | 既定 | 既定 |

- 推す答え: 「自分の担当だけ」
- AI が決めるキー（6 個）: `queue.concurrency`・`queue.max_operations`・`queue.priority`・`queue.stocktake_interval_seconds`・`relay.max_named`・`verify.enabled`

## 入出力のコントラクト

### `ndf settings decisions`

一覧と数を返します。何も書きません。`--state` で状態を、`--scope pc` で PC の設定を選びます。

```json
{
  "metrics": {"total": 189, "decided": 120, "undecided": 68, "not_needed": 1, "setup": "yes"},
  "items": [
    {
      "kind": "setting-decision",
      "key": "project.phase",
      "state": "undecided",
      "decider": "human",
      "question": "phase",
      "set": true,
      "value": "initial",
      "findings": [{"kind": "mismatch", "text": "リリースが 6 件ある", "evidence": ["releases: v1.0.0（2026-12-20）"]}]
    }
  ]
}
```

### `ndf settings decide --file <JSON> [--choice <質問の ID>]`

今の値を読み、決定として記録します。設定の値は書きません（値を書く道は今のままです）。複数のキーを一度に受け、1 つでも断る理由があれば何も書きません。

次のときに断ります。

- 根拠が空、知らないキー、知らない前提、スキーマに合わない値、同じキーの重なり
- 根拠が秘密（token・API キー）の形に当たる
- 決めなくてよいキー
- PC と個人の設定のキーを、コンテナの中で記録しようとした（作り直すと消えるため）
- リポジトリの設定のキーに、PC か個人の設定を前提として付けた（PC の値が共有の記録に入るため）
- AI の会話の中で、人が決めるキーか、変えるには人に聞く値を、人の選択（`--choice`）なしに記録しようとした。未設定から書くときも同じ
- 今の値が、`--choice` の質問で人が選んだ値と違う。値の決まらなかったキーを、その答えで記録しようとした

人が選んだ値は、質問の種類で決まります。

| `--choice` に渡す質問 | 受ける値 |
| --- | --- |
| 方針と運用の質問 | 選んだ答えから対応表で導いた値 |
| 追加の質問 | 選んだ選択肢に載っている値の案 |
| 会話で人が値を指定したときの質問 | 選んだ選択肢に載っている値。対応表とは照らさない |

どの質問でも「今のままにする」を選んだときは、質問を出したときの値を受けます。

人が自分の端末で打つときは、`ndf settings decide <キー> --reason <理由>` の形も使えます。

### `ndf settings set`・`unset`

- `--reason` を足し、値と決定を一度に残せるようにする。`--choice` を付けたときは、質問の答えを根拠にするので `--reason` は要らない
- AI の会話の中では、人が決めるキーと、変えるには人に聞く値を、`--choice` なしに書けないようにする（今そうしているのは `phase` とブランチ戦略だけ）。受ける値は `decide` の表と同じで、会話の質問ではスコープも照らす
- 断る文には、「会話で人が値を指定したとき」の質問の出し方と、回答の後に打つコマンドを載せる
- 1 つの質問で書けるのは、キーごとに 1 回だけである。複数のキーを受けた質問は、キーごとに使える。`decide` は値を書かないので、使用済みの質問も受ける
- 同じ関門を通る `ndf supervisor --scope` も、AI の会話の中では、`queue.scope` の値が変わるときに断り、`ndf settings set queue.scope … --choice` の手順を示す。今と同じ値なら断らない
- 人の端末からの書き込みと、NDF が前のバージョンの値を移す処理（`write.adopt`）は断らない。`ndf settings migrate` は、今と同じく差分のハッシュで承認を受ける

### `ndf settings setup <yes|no> [--reason <理由>] [--choice <質問の ID>]`

「NDF の設定を行うか」の答えを記録します。人の端末か、人の選択（`--choice`）があるときだけ受けます。記録だけを、段階の自動設定（`phase_setup`）と同じ書き方で既定のブランチへ入れます。ブランチの保護で断られたら PR にします。設定の値は書きません。

### 質問の形

区分は今の `ndf-ask:setting` を使います。`setting` の形を広げ、質問の名前と、選択肢ごとに書くキーと値の一覧を持たせます。どのキーの値も、JSON の値とスコープで載せます。今の形の質問も、そのまま読めます。選ばれた選択肢の一覧にある値だけを `--choice` が通します。どの選択肢でもない答えは、今の `ndf ask answer --note` で受けます。

### 会話で人が値を指定したとき

人が会話で「このパスだけ守って」「全員の分を流して」のように値を頼んだら、AI はその値を選択肢に持つ質問を 1 件出し、人が選んだらその値を書きます。人が端末でコマンドを打つ必要はありません。会話の文だけでは記録にならない（AI が人の代わりに承認できてしまう）ので、選ぶ操作を 1 回だけ挟みます。

1. AI が、キー・スコープ・書く値を持つ `ndf-ask:setting` の質問を `ndf ask open` で出す。選択肢は「この値にする」と「今のままにする」の 2 つを基本とし、値の候補が複数あるときだけ増やす。書く値の全文は、スクリプトが選択肢の説明に載せる
2. 人は、端末の Claude Code の会話なら `AskUserQuestion` でその場で選ぶ。ほかの窓口での答え方は、今の `phase` の質問と同じである
3. AI が `ndf settings set <キー> <値> --scope <スコープ> --choice <質問の ID>` を打つ。値と決定が一度に残る。消すときは `unset` を使う

- 受けるのは、人が決めるキーと、変えるには人に聞く値の両方である。`phase` は今の質問の形のまま、ブランチ戦略は今の `ndf project branch-strategy` のまま変えない
- 値は、対応表の値や、追加の質問で選ばれた値と違ってよい。人が値そのものを見て選んだためである。スキーマに合わない値は、質問を出すときに断る
- 決定は「人が決めた」とし、根拠に質問の ID と人の理由を残す。前の方針の答えは書き換えず、同じ質問のほかのキーも変えない
- 値の案を AI が出す手順（対応の項目など）も、この質問で案と理由を示す。示して承認を受けた後に、もう一度聞くことはしない
- 見回りはこの形の質問を出さず、1 回の上限にも数えない。この質問が開いている間は、見回りは同じキーを聞かない

`--choice` が要るようになるので、付けずに打つよう案内している次の所を、`set` を絞るのと同じ PR で直します。

| 案内 | キー | 直した後 |
| --- | --- | --- |
| `contracts/upgrades/items/boundary-paths.json` | `pace.boundary_paths` | パスの案をこの質問で示し、選ばれたら `--choice` を付けて書く |
| `contracts/upgrades/items/verify-environments.json` | `verify.environments` | 環境の案をこの質問で示し、選ばれたら `--choice` を付けて書く |
| `contracts/upgrades/items/queue-assignee.json` | `queue.assignee` | 担当者で絞らないなら、`all` をこの質問で選んでもらい、`--choice` を付けて書く |
| `skills/development-workflow/organizer-commands.json` | `queue.assignee` | 「人に確かめてから」を、この質問と `--choice` 付きのコマンドにする |
| `skills/local-env/SKILL.md` | `verify.environments` | 足した後の全体の値をこの質問で示し、選ばれたら `--choice` を付けて書く |
| `ndf supervisor --status` の、担当の Issue が 0 件のときの文 | `queue.assignee` | AI の会話では、この質問と `--choice` が要ることを添える |
| `skills/development-workflow/references/` の `project-analysis.md`・`settings-choice.md` | 人が決めるキーのすべて | 質問の出し方の正。対象を `phase` とブランチ戦略から広げ、この節の手順を書く |

対応の項目を見回りの Issue で進めるときは、方針の質問の答えがもうあれば、その質問の ID を `--choice` に渡し、聞き直しません。
