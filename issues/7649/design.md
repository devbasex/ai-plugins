# NDF の設定の案内: 承認で止まったなどの場面で、効く設定と変え方を会話の AI に届ける（#7649）

設定の少ないリポジトリで承認やマージが止まったとき、会話の AI は理由になった設定を知らず、進まない方法を案内していました。この設計では、設定が要る状況ごとに Skill を 4 つに分け、会話の始まり・止まった結果・人の「承認する」の文の 3 か所で、効く設定と使う Skill を届けます。人が選んだ記録の無い `phase`・`branch_strategy` は、書き込むコマンドが断ります。採らなかった案は「決定の記録」、守り切れない所は「影響と危険」にあります。

## 今の姿

何が起きたか・受け入れ条件・変えないことは [Issue #7649](https://github.com/devbasex/ai-plugins/issues/7649) にあります（要求の正）。

```mermaid
graph TB
  human["人: 承認する"] --> ai["会話の AI"]
  ai -->|理由の設定が分からない| wrong["進まない方法を案内"]
  run["ndf run が承認で止まる"] -->|材料だけを返す| ai
  start["会話の始まり"] -->|件数とコマンドだけ| ai
  conf["phase と branch_strategy"] -.->|説明は参照の文書の中| ai
```

- 承認が要るかは `destination.production_guarded` と `gate._approval_needed`（Issue の PR）、`release._hold_for_approval`（版上げの PR）が決める。受ける所は `approval.via`、マージする主体は `merge.actor` が決める。理由は返さない
- 会話の始まりの案内 `upgrades` は、`phase` か `branch_strategy` が無いことも数に入れる。ただし出すのは件数とコマンドだけで、どの設定が無く、今どう扱われているかは出さない
- 目録（`organizer-commands.json`）に、設定を見直す行と、新しいバージョンを出す行が無い
- `phase` の値の説明はスキーマにあるが、`approval.via` などの下のキーには値の説明が無い。`ndf settings schema project.branch_strategy.approval.via` は「知らないキー」で止まる
- `phase` は `ndf settings set project.phase <値> --scope repo` で書ける。メインディレクトリでは断り、worktree で書いて PR で入れる。`branch_strategy` は `ndf project branch-strategy` だけが書く。どちらも、人が選んだかは見ない

## 設定の組み合わせごとの今の動き

判定する関数（`gate._approval_needed`・`destination.production_guarded`・`destination.reviewed_on_github`・`destination.merges_by_human`）を、設定を差し替えて 148 通り呼んだ結果です。内訳は、ブランチ戦略なし 4 通り、開発と本番のブランチが同じ形 96 通り、別の形 48 通りです。版上げの PR の列は、`release._hold_for_approval` が見る順（人のマージ → 承認の要否 → 受ける所）をコードで読み、同じ順に当てました。`approval.target` が `production_pr` のときは、スプリントの PR が本番の PR を兼ね、版上げの PR を作らずに止まるので（`branch_strategy.route_of`）、「出せない」としました。GitHub へ実際にマージする確かめは行っていません。

語の意味: **ゲート** は NDF の承認ゲート、**レビュー** は GitHub の PR の承認、**人のマージ** は人が GitHub でマージし、それが承認を兼ねること、**なし** は承認を待たずに NDF がマージすることです。

### ブランチ戦略が無い

| `phase` | Issue の PR | 版上げの PR |
| --- | --- | --- |
| `initial` | なし | 出せない（`branch_strategy` が無いと止まる） |
| `early`・`production`・無し | ゲート | 同上 |

### 開発と本番のブランチが同じ（`release_strategy: trunk`）

`merge.actor` が `ndf` のときの表です。「受ける所」は `approval.via` の値で決まり、`gate` ならゲート、`review` ならレビューです。

| 本番の環境の `approval` | `phase` | `approval.target` | Issue の PR | 版上げの PR |
| --- | --- | --- | --- | --- |
| 書いていない | `initial` | どちらでも | なし | `release_pr` はなし、`production_pr` は出せない |
| 書いていない | `early`・`production`・無し | `production_pr` | 受ける所で承認 | 出せない |
| 書いていない | `early`・`production`・無し | `release_pr` | なし | 受ける所で承認 |
| `true` | どの値でも | `production_pr` | 受ける所で承認 | 出せない |
| `true` | どの値でも | `release_pr` | なし | 受ける所で承認 |
| `false` | どの値でも | どちらでも | なし | `release_pr` はなし、`production_pr` は出せない |

### 開発と本番のブランチが別（`merge_base_branch`・`release_branch`）

`approval.target` は `release_pr` だけを書けます（スキーマの規則 R5）。

| `merge.actor` | `phase`・環境の `approval` | Issue の PR | 版上げの PR |
| --- | --- | --- | --- |
| `ndf` | どの値でも | なし | `approval.via` の受ける所で承認 |

### 人がマージする（`merge.actor: human`）

`phase`・`approval.via`・`approval.target`・環境の `approval` がどの値でも、Issue の PR と版上げの PR の両方が人のマージです（`approval.target` が `production_pr` なら、版上げの PR は出せません）。検証ブランチは、その検証ブランチの `merge_actor` を先に見ます。

### 表から分かる、案内を誤りやすい所

- `phase` を `initial` にしても、人がマージする形と、開発と本番のブランチが別の形では、待ちは無くならない
- 本番の環境（`deploy_environments`）に `approval` があれば、`phase` より優先する。Issue の表に無い項目なので、案内に足す
- `approval.via` は受ける所を変えるだけで、承認の回数は減らない
- 新しい PR に承認が要るかは、宛て先のブランチにある設定で決まる。設定を変える PR 自身は、変える前の設定で扱われる
- 工程 `prototype` は、環境の `approval: true` があるときだけ Issue の PR の承認を待つ。`phase` が `initial` 以外でも、利用者の段階が工程を決めたときなどは `prototype` になりうる。そのときは表の 2 行目の Issue の PR も「なし」になる
- 版上げの PR を作らずコミットへタグを付ける形では、`human` と `review` を書けない（規則 R13）

### 設定のほかの理由で止まる場面

| 止まった理由 | `phase` か `branch_strategy` を変えると無くなるか |
| --- | --- |
| Issue のラベル `ndf: approve-before-merge` か本文の文 | 無くならない。例外は、開発のブランチへの PR で `approval.target` が `release_pr` のとき。指定が効かず、もともと待たない |
| 先に作る設計の承認 | 無くならない |
| 要求の承認（受け入れ条件に行がある） | 無くならない |
| 要求の承認（行は無く、AI が Issue の種類で求めた） | `features.design_first` が On（既定）なら、`initial` では求めない |
| 人が次の版上げの承認を求めた・見守る人の承認が要る | 無くならない |
| GitHub の必須のレビューが足りない | 無くならない。変えるのは GitHub の ruleset |
| 人が下書きにした PR・必須のチェックの失敗 | 無くならない |

## 文脈と制約

- 承認が要るか・どこで受けるか・だれがマージするかの決まりは変えない。上の表は、実装の後も同じ結果になる
- 設定の項目の名前・値と、`phase` が無ければ運用中と同じに扱うことは変えない
- 承認を確定できるのは人だけである
- 案内 `upgrades` の文と数え方は変えない
- 会話へ入れる文の上限は、会話の始まりが 9,800 字、人の入力が 2,000 字、コマンドの後が 600 字である。人の入力の hook は 95 パーセンタイルで 100 ミリ秒なので、AI も通信も使わない
- 実装は複数の PR に分ける。承認の道筋・設定の説明・止まった結果の `route` を先に作り、残りは後の PR で作る（「設計の結果」）

## 解き方の全体像

```mermaid
graph TB
  schema["説明の SSOT: 設定のスキーマ"] --> show["ndf settings schema"]
  route["承認の道筋の関数"] --> gate["今の判定（gate・release）"]
  route --> result["止まった結果"]
  route --> words["人の「承認する」の hook"]
  route --> cmd["ndf project approval"]
  begin["会話の始まりの hook"] --> skills["設定の Skill 4 つ"]
  result --> skills
  words --> skills
  show --> skills
  cmd --> skills
  skills --> choice["人が値を選ぶ"]
  choice --> write["書き込むコマンド"]
```

- この設計では、承認の要否・受ける所・マージする主体・理由を 1 つの関数（承認の道筋）が返す。実際に止める側と案内する側が同じ関数を使うので、案内が実際の動きとずれない
- 「ほかの値にすると何が変わるか」も、値を 1 つ替えて同じ関数を呼んで求める。効かない設定は案内に出ない
- 項目と値の説明はスキーマだけに書く。Skill は説明を写さず、コマンドの出力を見せる
- 変える値は人が選ぶ。書き込むコマンドは、人が選んだ記録と値が合うときだけ書く

## 構成要素

| 要素 | 責務 | 決定 |
| --- | --- | --- |
| 承認の道筋（`core/approval_route.py`。新設） | 設定から、要否・受ける所・マージする主体・理由の設定を返す。値を替えたときの違いも返す。ファイルも通信も使わない | 1 |
| `ndf project approval`（新設） | 今のリポジトリの道筋と、替えられる値ごとの違いを結果 JSON で返す。書かない | 1 |
| 設定のスキーマの注釈と `ndf settings schema` | 項目ごとの困りごとと、値ごとの意味を持つ。`project.branch_strategy.` の下のキーも返す | 2 |
| 設定の Skill 4 つ（新設） | 状況ごとの入口。今の値を読む → 値と違いを示す → 人が選ぶ → 書く、の順だけを持つ | 3 |
| guard `settings-missing`（新設） | 会話の始まりに、無い設定・今の扱い・使う Skill を届ける | 4 |
| 止まった結果の `route`（承認の材料に足す） | 理由・替えたときの違い・使う Skill を届ける | 5 |
| guard `approval-words`（新設） | 人の「承認する」「マージして」に、承認できる所を届ける | 6 |
| 設定の選択の記録（`domains/ask/setting_choice.py`。新設） | 人が選んだ値を残し、書き込むコマンドが照らす | 7 |

## 入出力のコントラクト

### 会話の始まりの案内

`phase` か `branch_strategy` が無いリポジトリで、会話の起動とクリアのときに 1 回出します。両方が無いときの文です（200 字まで）。

```text
【ndf-settings】このリポジトリには phase（段階）と branch_strategy（ブランチとリリースの形）の設定が無い。今は運用中と同じ扱いで、本番へのマージの前に承認で止まる。値は人が選ぶ。使う Skill: ndf-setup
```

| 状態 | 今の扱いとして書くこと |
| --- | --- |
| `phase` だけが無い | 運用中と同じ扱い。承認が要るかは道筋の関数の答えを書く |
| `branch_strategy` だけが無い | 既定のブランチへマージする。新しいバージョンを出すコマンドは使えない |
| 両方がある・対応の記録（`.ndf/upgrades.json`）に「行わない」がある | 出さない |

出さない会話: 再開、文脈の圧縮の後、`.ndf/` の無いリポジトリ、NDF が起動した AI、役がワーカー・レフェリー・バトラーの会話。

### 止まった結果の `route`

`ndf run`・`ndf run --release`・`ndf supervisor --status` の承認の材料に、次の欄を足します。今ある欄は変えません。例は、開発と本番のブランチが同じで `approval.target` が `production_pr`、`phase` が無いリポジトリの Issue の PR です（`changes` は 4 件のうち 2 件）。

```json
{
  "route": {
    "waits_for": "gate",
    "cause": {"kind": "setting", "key": "project.phase", "value": null, "text": "phase が無いので、運用中と同じ扱いで承認を待つ"},
    "changes": [
      {"key": "project.phase", "value": "initial", "then": "初期開発: 使うのが作る人だけ。Issue の PR は、承認を待たずに NDF がマージする", "loosens": true},
      {"key": "project.branch_strategy.approval.via", "value": "review", "then": "承認を GitHub の PR の承認で受ける。Issue の PR は、GitHub の PR の承認を待つ。承認の回数は変わらない", "loosens": false}
    ],
    "skill": null
  }
}
```

| 欄 | 中身 |
| --- | --- |
| `waits_for` | `gate`・`review`・`merge`（人のマージ） |
| `cause.kind` | `setting`（設定）・`issue`（Issue の指定）・`person`（人が求めた）・`github`（GitHub の必須のレビュー） |
| `changes` | 1 つの値を替えると、待ちの有無か受ける所が変わるものだけ。書けない組は出さない。`loosens` は承認が減るとき真。文の合計の上限を超える分と、stable のリリース（設定によらず、いつも承認を待つ）の違いは出さない |
| `skill` | 設定の Skill ができるまでは、いつも null。できた後は `approval-settings`・`merge-settings`（`cause.kind` が `issue`・`person` なら null） |

`cause.kind` が `issue` なら `changes` は空で、`text` に「この Issue の指定なので、設定を変えても待ちは無くならない」と出どころを書きます。Issue の種類から AI が求めた要求の承認だけは、`features.design_first` が On で `phase` が `initial` でなければ、`phase` を `initial` にしたときの違いを `changes` に出します。文の合計は 600 字までです。

設計の承認と要求の承認は、承認の材料でなく条件待ちとして止まります。この 2 つは、`ndf run` の結果の行に同じ形の `route` を付けます。

理由は、次の順で最初に当たったものにします。

1. Issue の指定・設計の承認・要求の承認（`issue`）
2. 人がマージする設定（`merge.actor`、検証ブランチでは `merge_actor`）
3. 人が求めた版上げの承認・見守る人の承認（`person`）
4. 本番の環境の `approval: true`
5. 開発と本番のブランチが別（`branches`）
6. `phase` の値か、`phase` が無いこと

GitHub がレビューの不足でマージを断ったときは、順によらず `github` にします。

### 人の「承認する」「マージして」への案内

```text
【ndf-approval】会話の文だけでは承認にならない。「会話で送れば進む」と案内しない。今の設定で承認できる所: <所>。別の所で受けたい・承認を減らしたいと人が言ったら Skill approval-settings を使う
```

| 今の設定 | 端末の会話の `<所>` | フロントの会話の `<所>` |
| --- | --- | --- |
| ゲート | AI が材料を見せて出す質問への回答 | フロントの承認待ちの行 |
| レビュー | GitHub の PR の承認（Approve） | 同じ |
| 人のマージ | GitHub の PR のマージ | 同じ |
| 承認なし | 設定では承認を待たない。止まっているなら `ndf supervisor --status` で理由を読む | 同じ |

- 語の表は `contracts/hooks/approval-phrases.json` に置き、出す例と出さない例も同じ表に持つ。文の分け方と、フロントの知らせの包みの外し方は guard `transfer` の関数を使う
- 「承認とは何か」「承認されたら教えて」「承認で止まる」のような、承認の意思でない文では出さない
- 同じ会話で同じ文は 1 回だけ出す。設定が変わって文が変われば、もう一度出す
- 設定は、通信をせずにメインディレクトリのファイルから読む。読めなければ `<所>` を「`ndf project approval` で確かめる」にする
- 文は 300 字まで

### 設定を書くコマンド

`ndf settings set project.phase <値>`・`ndf settings unset project.phase`・`ndf project branch-strategy init`・`write`・`remove` に `--choice <質問の ID>` を足します。

| 打った所 | 選択の記録 | 結果 |
| --- | --- | --- |
| AI の中 | 渡した値と合う、まだ使っていない記録がある | 書き、記録を使用済みにする |
| AI の中 | 無い・値が違う・使用済み | 書かずに断る。質問の出し方と Skill の名前を返す |
| 人の端末（AI のマーカーが無い） | 見ない | 今と同じに書く |

- 差分を示すだけの動き（`--digest` の無い `write`・`remove`、`--dry-run` の `init`）は、記録が無くてもできる。記録の無い `init` は、書かずに差分とハッシュを返す
- 選択の質問の区分は `ndf-ask:setting` とする。選択肢ごとに、変わる動き・推すか・書く値のハッシュを持つ。`branch_strategy` の値は、今ある計画のハッシュ（`--digest`）で照らす
- 回答は人だけが記録する。`ndf ask answer` は AI の中からの回答を断る（今ある `ndf-ask:guard` と同じ扱い）
- 端末の会話では、`AskUserQuestion` の結果を PostToolUse の hook が読んで記録する。AI が書いた文からは記録しない

## 重要な定義とルールの洗い出し

届いていないものを、要る場面と届け方で分けた表です。今届く所は、Skill の文書・目録・`guards.json` を語で探して確かめました。

### 届いていないもの

| 定義・ルール | 今ある所 | 要る場面 | 届け方 |
| --- | --- | --- | --- |
| `phase` の意味と、無ければ運用中と同じこと | スキーマ・対応の項目 | 会話の始まり・承認で止まった | hook（会話の始まり）・止まった結果・Skill |
| 承認の要否・受ける所・マージする主体 | コードと詳細設計書 | 止まった・人が「承認する」と書いた | 止まった結果・hook（人の入力）・Skill |
| 会話の文だけでは承認にならない | 目録の行 `approve`（端末の会話だけ） | 人が「承認する」と書いた | hook（人の入力） |
| 守りを緩める設定は人が選ぶ | 対応の項目の手順 | 設定を書く直前 | 書き込むコマンドが断る文・Skill |
| 設定を変える PR は、変える前の設定で扱われる | マニュアル `settings.md` | 設定を変えた後に止まった | Skill |
| 設定を見直す時機（使う人が増えた・毎回止まる・リリースを始める） | 無い | 見直しの頼み・困りごと | 目録（行 `settings`） |
| 新しいバージョンを出すコマンド（`ndf run --release <幅>`）と時機 | Skill `development-workflow`・`release` | 出したいと頼まれた | 目録（行 `release`）・Skill `release` の description |
| ブランチ戦略の種類と、測ってから書く手順 | `project-analysis.md` | NDF を使い始める・リリースの形を決める | 目録（行 `settings`）・Skill |
| Issue ごとの承認の指定（`ndf: approve-before-merge`） | マニュアル | 1 件だけ先に確かめたい | Skill `approval-settings` |
| 先に作るかの設定（`features.design_first`） | スキーマ・マニュアル | 作る前の承認で毎回止まる | Skill `approval-settings` |
| 必須のチェックと GitHub の保護（`ci.required_checks`・`ndf project protect`） | `project-analysis.md` | マージされない | Skill `merge-settings` |
| 検証の環境（`verify.environments`） | `local-env`・レフェリーの基準 | NDF を使い始める | Skill `ndf-setup` |

### 届いているので、足さないもの

| ルール | 届く所 |
| --- | --- |
| 範囲外の発見の扱い・計画を流すコマンド | 目録（会話の始まり） |
| 新しいバージョンに合わせる設定 | hook `upgrades` |
| 別のセッションへの引き継ぎ | hook `transfer`・Skill・目録 |
| ログインの期限・学習の設定 | hook `login`・`training` |
| 守りのキーを worktree で書くこと | 書き込むコマンドが断る文 |
| 質問の区分と出す所 | hook `ask-redirect`・Skill `decision-request`・`asking.md` |

## 決定の記録

### 決定 1: 案内と実際の動きをずらさないため、承認の道筋を 1 つの関数にする

- 質問: 止まった理由と、値を替えたときの違いを、何から作るか
- 選んだ案: 今の判定を `approval_route` に移し、止める側（`gate`・`release`）と案内する側が同じ関数を呼ぶ。違いは、値を 1 つ替え、スキーマの検査を通した組だけで同じ関数を呼んで求める。移すときは振る舞いを変えず、上の表をテストの期待値にする
- 理由: `phase` を変えても効かない形が 2 つあり、文で決め打ちすると効かない変更を勧めるため
- 採らなかった案: 組み合わせの表を文書かデータに書き、案内が引く（コードと別に直すことになり、ずれる）
- 採らなかった案: 案内の側にだけ同じ判定を書く（同じ処理が 2 つになる）
- 代償: 承認の経路のコードに手を入れる。先に現状を固定するテストを足し、構造の変更を別のコミットにする
- 根拠: Value 3・Value 11（MVV バージョン 15）

### 決定 2: 説明を写さないため、項目の説明の SSOT を設定のスキーマに置く

- 質問: 困りごとと値の意味を、どこに 1 つだけ書くか
- 選んだ案: `project.schema.json` の項目の注釈 `x-ndf` に、困りごと（`trouble`）と値ごとの意味（`choices`）を足す。対象は `phase`、`approval.via`・`target`、`merge.actor`、`release_strategy`、環境の `approval` とする。`ndf settings schema` は `project.branch_strategy.` の下のキーも返し、書くコマンドの名前を添える
- 理由: `phase` の説明は今もスキーマにあり、コマンド・hook・Skill・フロントのどれもが読めるため
- 採らなかった案: Skill の参照の文書に置く（コマンドとフロントが読めず、写しができる）
- 採らなかった案: 新しいデータのファイルに置く（キーの定義と説明が離れる）
- 代償: スキーマが長くなる。検査で、対象の項目の値すべてに説明があることを見る
- 根拠: Value 11・Value 14（MVV バージョン 15）

### 決定 3: 状況から選ばれるようにするため、設定の Skill を 4 つに分ける

- 質問: 設定の Skill をいくつに、何で分けるか
- 選んだ案: 状況で 4 つに分ける。手順は共通の参照の文書 1 つ（`development-workflow/references/settings-choice.md`）に置き、各 Skill は、見る項目と始めるコマンドだけを持つ

| Skill | 状況 | description に入れる言葉 |
| --- | --- | --- |
| `ndf-setup` | リポジトリで NDF を使い始める | NDF を使い始めたい・初期設定・このリポジトリに NDF を入れる・段階を決める |
| `approval-settings` | 承認で止まる | 承認で止まる・毎回承認を求められる・承認を減らしたい・GitHub で承認したい |
| `merge-settings` | マージされない | 承認したのにマージされない・自動でマージしてほしい・マージは人がしたい |
| `release-settings` | リリースの形を決める | リリースの形を決めたい・ブランチの運用を決める・develop を使うか・タグの付け方 |

- 理由: 人と AI は項目の名前でなく困りごとで話すため
- 採らなかった案: 設定の Skill 1 つにまとめる（description に状況の言葉が入り切らず、Issue も状況ごとに分けることを求めている）
- 採らなかった案: 今ある `development-workflow` の description に足す（試しに 1 回測ると今もこの Skill が選ばれたが、設定の項目へはたどり着かなかった）
- 代償: 始めに読む Skill の一覧が 4 行増える。1 つの description は 300 字までにする
- 根拠: Value 1・Value 3（MVV バージョン 15）

### 決定 4: 使い始めの行き詰まりを防ぐため、設定が無いことを会話の始まりに 1 回だけ届ける

- 質問: 今ある `upgrades` の案内を変えるか、別の案内を足すか
- 選んだ案: 別の guard `settings-missing` を足し、`upgrades` は変えない。対応の記録に「行わない」があれば、人が選んだ結果とみなして出さない
- 理由: `upgrades` は数だけを届け、変えないことに入っている。足りないのは、今の扱いと使う Skill である
- 採らなかった案: `.ndf/` の無いリポジトリでも出す（NDF を使わないリポジトリの会話に毎回文が入る。使い始めは Skill `ndf-setup` が受ける）
- 代償: 設定の無いリポジトリでは、会話の始まりに `upgrades` と合わせて 2 行出る
- 根拠: Value 1・Value 2（MVV バージョン 15）

### 決定 5: どの実行の仕方でも届くようにするため、止まった理由は結果に入れる

- 質問: 止まった理由を、結果と hook のどちらで届けるか
- 選んだ案: 承認の材料の欄 `route` に入れる
- 理由: 判定に使った設定（宛て先のブランチの設定）を持つのは、止めたコマンドだけである。結果なら Codex とフロントにも同じ形で届く
- 採らなかった案: コマンドの後の hook で足す（設定を読み直すことになり、`ndf run` を裏で流したときに届かない）
- 代償: 材料が最大 600 字長くなる
- 根拠: Value 3（MVV バージョン 15）

### 決定 6: 誤った案内を止めるため、人の承認の文に、承認できる所を届ける

- 質問: AI が「会話で送れば進む」と案内するのを、どう防ぐか
- 選んだ案: 人の入力の hook が決まった語で見分け、承認できる所と、してはいけない案内を届ける。単体テストは届く文を確かめる
- 理由: 誤りが起きるのは、人が承認の文を書いた直後の AI の応答だから
- 採らなかった案: 会話の始まりにいつも入れる（承認の無い会話でも文の量が増える）
- 採らなかった案: AI の応答を別の AI が調べて止める（応答のたびに費用と待ちが増える）
- 代償: 表に無い言い方は見落とす。見落としは Skill と止まった結果が受ける
- 根拠: Value 2・Value 3（MVV バージョン 15）

### 決定 7: 守りを AI が緩めないようにするため、人が選んだ記録が無ければ書き込みを断る

- 質問: 守りに関わる設定を、人が選んだ値だけにする守りをどこまで強くするか（Issue の「決めること」）
- 選んだ案: 書き込むコマンドが、人の選択の記録と値を照らして断る。緩めるか厳しくするかを問わず、`phase` と `branch_strategy` のすべての書き込みに当てる
- 理由: 承認をどこまで任せるかは利用者が決めることで、文で頼むより毎回同じに働き、テストで確かめられる
- 採らなかった案: 案内の文で禁じるだけにする（守られるかが AI の応答ごとに変わる）
- 採らなかった案: 緩める変更だけに当てる（緩めるかは組み合わせで決まり、人に説明しにくい）
- 代償: 設定を書くまでに質問が 1 回増える
- 根拠: Value 1・Value 3（MVV バージョン 15）

### 決定 8: 会話を重くしないため、案内ごとに文の量の上限を置く

- 質問: 会話へ足す文の量を、どこまでにするか
- 選んだ案: 下の表の上限を単体テストで縛る

| 届ける所 | 上限 | 繰り返し |
| --- | --- | --- |
| 会話の始まり（`settings-missing`） | 200 字 | 起動とクリアごとに 1 回 |
| 目録に足す 2 行（`settings`・`release`） | 合わせて 300 字 | 今の目録と同じ |
| 人の入力（`approval-words`） | 300 字 | 同じ会話で同じ文は 1 回 |
| 止まった結果の `route` | 600 字 | 結果ごと |

- 理由: 会話の始まりに足す文は合わせて 500 字で、今の目録（範囲外の決まりを含めて約 3,400 字）の 15% ほどに収まる
- 採らなかった案: hook 全体の上限 9,800 字だけで縛る（案内が増え続けても、上限に当たるまで気づけない）
- 代償: バトラーの会話がビギナーモードと重なると、今でも 9,800 字に近い。この組の合計をテストで見て、超えるなら目録の今ある行を縮める
- 根拠: Value 2・Value 10（MVV バージョン 15）

### 決定 9: 費用を抑えて効果を確かめるため、Claude Code だけで対象を絞って測る

- 質問: Skill が選ばれる割合の測定に、どこまで費用を使うか（Issue の「決めること」）
- 選んだ案: 新しい 4 つと、設定の場面に関わる今ある 5 つ（`development-workflow`・`release`・`ndf-policies`・`worktree`・`decision-request`）に絞る。見本は、新しい 4 つに 2 文ずつ、今ある 5 つに 2 文ずつ、どれも選ばれるべきでない 4 文の、合わせて 22 文とする。1 文を 3 回ずつ、直す前と後で測る（132 回）
- 理由: 行き詰まりが起きた場面の効果を、実測で示せるため
- 採らなかった案: すべての Skill を測る・Codex でも測る（費用が増える。ほかの Skill は、疑いが出たときに足せる）
- 代償: Codex での選ばれ方は分からない。1 回が約 0.19 ドルだったので、132 回で 25 ドルほどかかる見込みである（試した 1 回は最後まで応答させた。最初の Skill が選ばれた所で止めれば減る）
- 根拠: Value 2・Value 13（MVV バージョン 15）

測り方と合格の線は次のとおりです。

- hook を切った `claude -p` に見本を渡し、最初に選ばれた Skill を数える。モデルとプラグインのコミットを結果に残す
- 新しい 4 つ: 直した後の割合が、直す前より上がる。直す前は Skill が無いので 0% と数え、代わりに選ばれた Skill の名前を残す
- 今ある 5 つ: 6 回のうち 5 回に届かないものだけ description を直す。直した後に、直す前より上がり、ほかの Skill の割合が下がらない
- 設定の Skill が選ばれるべきでない 14 文で、新しい 4 つが 1 回も選ばれない
- 結果の表は実装の PR に載せる。測定は CI に入れない

## 影響と危険

- **働く範囲**: NDF を使うすべてのリポジトリで働く。`.ndf/` の無いリポジトリの会話には何も足さない
- **プロジェクトごとに違うもの**: `.ndf/project.json` の値だけで受ける。新しい設定のキーは足さない
- **当たるモード**: `ndf run` のすべての工程の定義と、`ndf run --release`・`ndf supervisor`

| 危険 | 扱い |
| --- | --- |
| 判定を 1 つの関数へ移すときに、承認が抜ける | 移す前に、上の表の 148 通りをテストで固定する |
| AI が `.ndf/project.json` をファイルとして直接書き換える | この設計では止めない。断るのは書き込むコマンドだけである。直接の書き換えは PR の差分に残るが、承認の要らないリポジトリでは人が読まずに入りうる |
| AI の中で `phase` を書いている自動の処理（ベンチマークのリポジトリを作る手順など）が断られる | 実装の始めに呼び出しを探し、人の選択の記録を渡すか、人の端末から打つ形へ変える |
| Codex には、AI の中かを見分けるマーカーが今は無い（見るのは `CLAUDECODE` だけ） | 実装で Codex の環境変数を実測して足す。見分けられない間は、Codex では守りが効かない |
| 会話の始まりと人の入力の案内は手元の設定を読み、止まった結果は宛て先のブランチの設定を読む | 手元が古いと答えが違う。止まった結果を正とし、Skill もその順で読む |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | 開発と本番が同じ形と別の形がある | 別の形では、`phase` を変えても版上げの承認が残ることが届く | 無し |
| モバイルアプリ | リリースのブランチを持つ | 版上げの承認で、受ける所だけを替えられることが届く | 無し |
| 業務文書だけ | 本番の PR で承認を受ける | 承認の回数を減らす値と、受ける所を替える値が届く | 無し |

### このリポジトリだけの事情

- 無し（ai-plugins の値は、今ある `.ndf/project.json` のまま変えない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 承認の道筋 | 設定から決まる、承認の要否・受ける所・マージする主体・理由になった設定の組（`approval_route`） | 追加（実装の PR） |
| 設定の選択の記録 | 守りに関わる設定の値を人が選んだことを残し、書き込むコマンドが値と照らす記録（`setting_choice`） | 追加（実装の PR） |

## テスト設計

| 受け入れ条件 | 縛る振る舞い | こう壊したら落ちる |
| --- | --- | --- |
| 状況ごとの Skill | 4 つの Skill が配る表にあり、frontmatter の検査が通る | 1 つを配る表から消す |
| 選ばれる割合・今ある Skill の見直し | 決定 9 の測定（自動テストにしない） | — |
| 会話の始まりの案内 | 無い設定の 3 通りで文が 1 回出る。設定済み・再開・圧縮の後・`.ndf/` 無し・NDF が起動した AI では出ない | 片方が無いだけのときに黙るようにする |
| 止まったときの理由 | 上の表の組ごとに、理由・違い・Skill が合う。Issue の指定では `changes` が空で、設定では無くならないと出る | 別のブランチの形で `phase` を勧めるようにする |
| 人の承認の文 | 4 つの状態と 2 つの窓口で、3 つの内容が届く。承認の意思でない例では出ない | 承認できる所を固定の文にする |
| 人が選んだ値だけ | 記録なし・値違い・使用済みでファイルが変わらない。記録があれば 1 回だけ書ける。AI の中からの回答は断る | 値を照らさずに ID だけを見る |
| 繰り返しと量 | 同じ会話の 2 回目は出ず、設定が変われば出る。決定 8 の上限を超えない | 上限を超える文にする |
| 説明が 1 か所 | スキーマの説明を差し替えると、コマンド・hook・結果の文が変わる。対象の項目の値すべてに説明がある | 説明を hook に直に書く |
| 組み合わせの表 | 148 通りの結果が、移す前と後で同じ | 環境の `approval` より `phase` を先に見る |

階層はどれも単体テストです。e2e は足しません。

## 横断の関心事

| 関心事 | 扱い |
| --- | --- |
| 国際化の基盤 | 当たらない（NDF の文は日本語だけで、見分けるのも日本語の文と `approve`・`merge` の語だけ） |
| アクセシビリティ | 当たらない（画面を足さない） |
| 冪等と排他 | 選択の記録は、先に使った 1 回だけが通る。書き込みの排他は今あるロックを使う（決定 7） |
| 失敗の応答の形 | 断るときは今の結果 JSON の `stopped`・`refused` を使う（「設定を書くコマンド」） |
| 時刻帯と通貨 | 記録の時刻は今ある `ndf ask` と同じ形にする。金額は扱わない |
| テストデータ | 一時ディレクトリのリポジトリと、代表の種類の既定の表から作る |

## 設計の結果

実装は 3 つの PR に分けてよい。(1) 承認の道筋・スキーマの説明・止まった結果、(2) 選択の記録と書き込みの断り、(3) Skill・目録・2 つの guard と測定、の順にする。`ndf project approval` は (1) に入れず、後の PR で作る。Skill が無いコマンドを案内しないためである。

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #7649 | 実装する | — | `plugins/ndf/src/ndf/core/approval_route.py`（新設）、`plugins/ndf/src/ndf/core/settings.py`、`plugins/ndf/src/ndf/domains/run/destination.py`、`plugins/ndf/src/ndf/domains/run/gate.py`、`plugins/ndf/src/ndf/domains/run/release.py`、`plugins/ndf/src/ndf/domains/run/criteria_review.py`、`plugins/ndf/src/ndf/domains/run/condition_route.py`（新設。要求の承認・設計の承認の `route`）、`plugins/ndf/src/ndf/domains/run/release_route.py`（新設。版上げの `route`）、`plugins/ndf/src/ndf/domains/settings/scopes.py`、`plugins/ndf/src/ndf/domains/project/cli.py`、`plugins/ndf/src/ndf/domains/project/strategy_cli.py`、`plugins/ndf/src/ndf/domains/settings/cli.py`、`plugins/ndf/src/ndf/domains/settings/write.py`、`plugins/ndf/src/ndf/domains/ask/setting_choice.py`（新設）、`plugins/ndf/src/ndf/domains/ask/cli.py`、`plugins/ndf/src/ndf/domains/hooks/guards/settings_missing.py`（新設）、`plugins/ndf/src/ndf/domains/hooks/guards/approval_words.py`（新設）、`plugins/ndf/src/ndf/domains/hooks/guards/setting_answer.py`（新設。`AskUserQuestion` の回答を記録する）、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/contracts/hooks/approval-phrases.json`（新設）、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`（上の写し）、`plugins/ndf/contracts/schemas/approval-material.schema.json`、`plugins/ndf/contracts/schemas/ask.schema.json`、`plugins/ndf/contracts/domains/skill-io.json`、`plugins/ndf/manifests/skills.json`、`plugins/ndf/.codex-plugin/plugin.json`、`plugins/ndf/skills/ndf-setup/SKILL.md`・`plugins/ndf/skills/approval-settings/SKILL.md`・`plugins/ndf/skills/merge-settings/SKILL.md`・`plugins/ndf/skills/release-settings/SKILL.md`（新設）、`plugins/ndf/skills/development-workflow/references/settings-choice.md`（新設）、`plugins/ndf/skills/development-workflow/references/asking.md`、`plugins/ndf/skills/development-workflow/organizer-commands.json`、`docs/ndf/fragments/`、`docs/glossary/terms/`、`plugins/ndf/tests/`（上の単体テスト） |

## 人へ残す判断

無し。Issue の「決めること」4 件は推す案で書いた（受け入れ条件の 2 件は「止まった結果の `route`」と決定 6、残りの 2 件は決定 7・9）。

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| `AskUserQuestion` の結果から、人が選んだ値を hook で読めるか | 実物の入力を採っていない。実装の始めに 1 件採る。読めなければ、端末の会話でも人が `ndf ask answer` を自分の端末で打つ形にする |
| Codex の会話を見分ける環境変数 | 実測していない。上の危険の行で扱う |
| 設定を変える PR がマージされた後、止まっている実行が新しい設定を読む時点 | 判定は宛て先のブランチの設定を読むが、取得し直す時点は動かして確かめていない。実装で確かめ、Skill に「続きの実行」の打ち方を書く |
| 新しい Skill が選ばれる割合 | 実装の PR で測る。設計の時点では、「承認しても進まない。…設定を変えて」の 1 文を 1 回だけ渡し、`development-workflow` が選ばれた |
| フロント（nd-factory）が新しい欄 `route` を見せるか | 足した欄を読まなくても今の表示は変わらない見込みだが、フロントでは確かめていない |
