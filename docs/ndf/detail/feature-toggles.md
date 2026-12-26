# フィーチャートグル: 新しい機能を設定のフラグで On/Off する（設計を承認済み・設定の区分・値の読み方・`ndf run` の工程の On/Off・開発指針の決まり・外す時機を過ぎたフラグの測定・常設の On/Off の設定の見直しまで作った）

[設定と規約の詳細設計書](settings.md) のうち、新しい機能を `ndf settings` のフラグ（フィーチャートグル）の下に置き、利用者・リポジトリ・nd-factory の SaaS 管理ページから On/Off できるようにする所を受け持つ。コードの受け持ちは `settings.md` の `covers:` にある。設定の区分 `features` と値を解く部品の `feature()`・環境変数 `NDF_FEATURE_<名前>` と、`ndf run` の工程の On/Off・記録・`--report` の集計は使える。フラグの下に置く変更と外す時機の決まりは開発指針にあり、外す時機を過ぎたフラグは版上げのたびに数えて起票する。今あるフラグには `features.beginner_mode`（ビギナーモードとキッズモードを使うか）がある。nd-factory 側の設計（devbasex/nd-factory#1686）と合わせてオーナーの設計の承認を受けた（2026-12-21）。[作りの Issue の分け方](#作りの-issue-の分け方) のとおりに分けて作る（#6691）。

**例:** `ndf run` に、マージの前に変更の要約を Issue に書く新しい工程を足すとする。工程はフラグ `features.issue_digest`（既定は Off）の下に置き、Off なら工程を飛ばして今と同じに進む。

| 誰が | どこに書く | 書いた値 |
| --- | --- | --- |
| NDF の開発 | 設定のスキーマ（既定） | `false` |
| 試したい開発者 | 自分のリポジトリの `.ndf/settings.json`（リポジトリ） | `true` |
| nd-factory の SaaS 管理ページの管理者 | ユーザーのスコープ（nd ランタイムが `ndf settings receive --scope user` で渡す） | 書かない |

このリポジトリの `ndf run` は要約の工程を通る。後で工程に不具合が見つかり、管理者がSaaS 管理ページで Off にすると、nd ランタイムがユーザーのコピーへ `false` を渡し、そのリポジトリでも次の工程から Off になる。書かれた値に 1 つでも Off があれば Off にするためである（[重ね方](#重ね方)）。どこで決まったかは `ndf settings get features.issue_digest` が `scope: user`・`unused: [{"scope": "repo", "value": true, "reason": "larger"}]` で答える。

## 決めたこと

| 決めること | 決めたこと | 主な理由 |
| --- | --- | --- |
| フラグの置き場 | `ndf settings` の新しい区分 `features` に、1 つの機能を 1 つの真偽のキー `features.<名前>` で置く。スコープの並びと置き場は今の設定と同じで、新しいファイル・スコープ・コマンドを作らない | 値を解く部品・書く経路・記録・`schema` の出力をそのまま使える（Value 10・Value 11）。人・AI・nd-factory が同じ `ndf settings` から読み書きする（Value 15） |
| 重ね方 | 書かれた値のうち 1 つでも Off（`false`）なら Off にする（今の重ね方の `min`）。どこにも書いていなければ既定 | SaaS 管理ページ・リポジトリ・個人のどこからでも、不具合のある機能を止められる。止めた値を、優先するスコープの On で黙って上書きさせない |
| 既定値 | 入れるときの既定は Off。Off の側は、その機能を入れる前と同じ振る舞いにする | 渡されなかったときに、入れる前の安全な振る舞いへ倒れる |
| 評価する所 | `ndf` の各コマンドと hook が、値を解く部品（`core/settings.py`）の 1 つの関数で引く。`ndf run` の工程の On/Off は、工程の定義のデータに書く | 分岐をスクリプトとデータに置き、AI に判断させない（Value 3）。hook も標準ライブラリだけで読める |
| 新しい機能の決まり | 既定で働く振る舞いを変える新しい機能は、原則フラグの下に置く。外す時機は「既定を On にした版から 2 つ目の MINOR の版上げ」とし、過ぎたら負債として数えて外す Issue を起票する | 動くものを早く出し、止める手段を残す（Value 5）。フラグを残し続けると、分岐と両方のテストが増え続ける（Value 10） |
| nd-factory との受け渡し | nd ランタイムが、SaaS 管理ページで決めたフラグだけをユーザーのコピーに入れて `ndf settings receive --scope user` で渡す。フラグの一覧は `ndf settings schema` から読み、形は設定のスキーマを正本にする | 受け渡しの道は今あるユーザーのコピーの 1 つにする。SaaS 管理ページがフラグの一覧を持つと、NDF の版ごとに食い違う |

## フラグの定義

1 つのフラグの決まりは、ほかのキーと同じく設定のスキーマ（`contracts/schemas/ndf-settings/scoped-settings.schema.json`）の `features` の下に置く（[キーの定義](settings.md#キーの定義)）。

```json
"features": {
  "type": "object", "additionalProperties": false,
  "description": "フィーチャートグル。新しい機能ごとの On/Off",
  "properties": {
    "issue_digest": {
      "type": "boolean", "default": false,
      "description": "マージの前に変更の要約を Issue に書く工程を通るか",
      "x-ndf": {
        "scopes": ["user", "pc", "repo", "local", "launch"],
        "merge": "min", "applies": "step",
        "since": "12.5.0", "on_since": null, "issue": 7001,
        "description_en": "Whether ndf run writes a change digest to the issue before merging"
      }
    }
  }
}
```

- **フラグかどうかは、キーが `features.` で始まるかで決める。** `x-ndf` に新しい区分（`class`）を足さない。区分を足すと、`schema` を読む SaaS 管理ページと検査の両方に分岐が増える
- **`x-ndf` に足す項目は `on_since`（既定を On にした版。Off の間は `null`）と `issue`（入れた Issue の番号）の 2 つだけにする。** 外す時機の数え方と、外す Issue の起票に要る値である。入れた版は今ある `since` を使う
- **名前は機能の中身の分かる英小文字と `_` にする。** 番号や版を名前にしない（Value 14）。日本語の説明は `description` に書き、SaaS 管理ページはこれを出す
- **起動ごとの値は、キーから作った環境変数 `NDF_FEATURE_<名前の大文字>`（例: `NDF_FEATURE_ISSUE_DIGEST=0`）で受ける。** `1` か `true` は On、`0` か `false` は Off で、ほかの値は使わない。フラグごとに `env` を書かせない。名前を 2 か所に持たないためである
- **On にすると承認・検査・排他・認証の守りを緩めるフラグは作らない。** そうなる機能は、フラグでなく守りのキー（リポジトリだけに置ける。[守り](settings.md#守り)）にする。ユーザーのスコープは外の管理の場が書くので、そこから守りを外せないようにする

## 重ね方

- **どのフラグも重ね方は `min`（`false` は `true` より小さい）にする。** 今の値を解く部品の `min` は、人が書いた値だけを比べ、既定は比べない（[重ね方](settings.md#重ね方)）。そのため、どこかに `true` があり `false` が無ければ On、どこかに `false` があれば Off、どこにも無ければ既定になる。新しい重ね方を作らない
- **SaaS 管理ページで決めていないフラグは、ユーザーのコピーに書かない。** 既定の値を書き写すと、既定が Off のフラグはどのリポジトリでも On にできなくなる。「書かない」と「Off と書く」を分けるのは、受け渡しの約束の中心である（[nd-factory との受け渡し](#nd-factory-との受け渡し)）
- **効かない値は今の決まりで知らせる。** On と書いたのに Off が効いたスコープは、`ndf settings list`・`get` の `unused` に `reason: larger` で出る。フラグのための警告を足さない

## 評価する所

- **値を引くのは、値を解く部品の関数 `feature(<名前>)` の 1 つにする。** 中身は今の `resolve("features.<名前>")` で、真偽だけを返す。知らない名前は、外したフラグを読み残したコードの誤りなので、例外で止める。hook も同じ関数を `in_hook=True` で呼び、設定のファイルを読めなければ既定（Off）にする（[hook の失敗は、操作を通す側に倒す](../design.md#hook-の失敗は操作を通す側に倒す)と同じ考えで、hook は止めない）
- **`ndf run` の工程の On/Off は、工程の定義（`contracts/workflow/run/<モード>.json`）の工程に `feature: "<名前>"` を書いて決める。** Off なら、ワークフローがその工程を飛ばして次へ進む。工程の中の振る舞いの違いは、コードで `feature()` を呼んで分ける。どこへ進むかを AI に決めさせない（Value 3）。飛ばした工程は、することが無くて省いた工程と同じ印を記録に付ける。フラグの名前が設定のスキーマに無ければ、飛ばさずに理由を記録して止まる。直す工程（`repair`）には書けない。飛ばすと失敗を直せないためである
- **効く時点は、工程の始め（`applies: step`）にする。** 1 つの工程の途中で値が変わっても、その工程は始めの値のまま終える。一時的な失敗のリトライと、落ちた後の流し直しは、工程を始め直すので値も読み直す。不具合のある工程を、途中で Off にして止められるようにするためである。hook は呼ばれるたびに読む
- **`ndf run` は、起動ごとの記録に、その起動で効いたフラグの値と決めたスコープを残す。** On と Off の時間・費用・手戻りを `ndf run --report` で比べ、既定を On にしてよいかを実測で決めるためである（Value 13）。`ndf run` の工程の中では `Job.feature(<名前>)` で引く。引いた工程の記録（`times` の `features`）に値とスコープを残し、同じ工程の中では残した値を返す。使っていないフラグは残さない。集計の分け方は [時間と費用の集計](run-report.md) にある
- **AI にはフラグを渡さない。** AI へ渡す指示や材料を変える機能も、どちらを渡すかはスクリプトが決める。AI は工程の全体を知らなくてよい
- **フラグの一覧と今効いている値は、今の `ndf settings schema`・`list`・`get` に出る。** 一覧のための新しいコマンドを作らない

## 新しい機能の決まりと外す時機

どの変更をフラグの下に置くか、フラグの 3 つの段階（入れた・既定で On・外した）と段階を変える条件、フラグを入れる Pull Request が示すことは、[開発指針の「新しい機能の決まりと外す時機」](../../development-guideline.md#新しい機能の決まりと外す時機) が正本である。外す時機を過ぎたフラグは、次のとおり扱う。

- **外す時機を過ぎたフラグは、`ndf run --release` の負債の測定で数え、外すリファクタリングの Issue を起票する。** 既定で On にしないまま 3 つの MINOR を過ぎたフラグも数え、On にするか機能ごと消すかを決める Issue にする。版上げの CI を落とすと、リリースが止まり Value 5 に反するので、検査では落とさない。数え方と起票する Issue の中身は [負債を測る](run-refactoring.md#外す時機を過ぎたフィーチャートグル) にある

## nd-factory との受け渡し

```mermaid
flowchart LR
    S["NDF の設定のスキーマ<br/>features の定義"] -->|ndf settings schema| A["nd-factory の SaaS 管理ページ<br/>フラグの一覧と説明を出す"]
    A -->|管理者が決めたフラグだけ| R["nd ランタイム"]
    R -->|"ndf settings receive --scope user<br/>コンテナを作った直後と、値が変わったとき"| C["コンテナのユーザーのコピー"]
    C --> F["値を解く部品<br/>feature(名前)"]
```

| 約束 | 中身 |
| --- | --- |
| 渡す形 | ユーザーのコピーの全体（`{"version": 1, ..., "features": {"<名前>": true or false}}`）。`features` の形の正本は NDF の設定のスキーマで、nd-factory の `packages/contracts/` はその型を写さず、`ndf settings schema` の出力から読む |
| 渡す値 | SaaS 管理ページで決めたフラグだけ。決めていないフラグは書かない |
| 渡す時機 | 今のユーザーのコピーと同じく、コンテナを作った直後と、SaaS 管理ページで値が変わったとき |
| 渡されないとき | NDF の既定を使う。管理の場が無い人も、ほかのスコープで同じように On/Off できる |
| 知らないフラグ | 新しい版の NDF のフラグを古い版へ渡したときと、外したフラグを渡したときは、`receive` が受け取って `unknown_key` に並べ、使わない。SaaS 管理ページはそのマシンの `schema` に無いフラグを編集させない |
| 決めた所の表示 | SaaS 管理ページは `ndf settings list` の値・スコープ・`unused` をそのまま出し、効く値を自分で計算しない |

- **SaaS 管理ページがどの単位（組織・プロジェクト・利用者）で決めるかは nd-factory が決め、NDF には利用者ごとの 1 つの値にして渡す。** NDF に組織のスコープを足さない
- **環境変数でコンテナへ渡さない。** 動いているコンテナへ後から渡せず、子のプロセスに古い値が残るためで、ユーザーのコピーの決定と同じである

## 作りの Issue の分け方

次の順で Issue に分ける。1〜5 は作ったので、新しい機能をフラグの下に置き始められる。

1. 設定のスキーマに `features` の区分と `x-ndf` の `on_since`・`issue` を足し、値を解く部品に `feature()` と環境変数 `NDF_FEATURE_<名前>` を足す。`ndf settings schema`・`list`・`get`・`receive` で `features` が読み書きできることをテストで示す
2. `ndf run` の工程の定義に `feature` の項目を足し、Off の工程を飛ばす。起動ごとの記録に効いたフラグを残す
3. `ndf run --release` の負債の測定で、外す時機を過ぎたフラグを数えて起票する
4. 開発指針に [新しい機能の決まりと外す時機](../../development-guideline.md#新しい機能の決まりと外す時機) を足す
5. 新しい機能の導入のために足した常設の On/Off の設定を、フラグへ移すか今のまま残すかを 1 件ずつ決めて移す（[決めた結果](#常設の-onoff-の設定を移すか残すか)）。足す仕組みに見合う量を減らすためである（開発指針の指針 1）
6. nd-factory の側（devbasex/nd-factory#1686）で、SaaS 管理ページからユーザーのコピーへ `features` を渡す

## 常設の On/Off の設定を移すか残すか

設定のスキーマ（`contracts/schemas/ndf-settings/`）にある真偽の項目と、`off` を選べる項目は、フラグへ移すか今のまま残すかを 1 件ずつ決めてある。移すのは、新しい機能の導入のために足し、機能が落ち着けば要らなくなるものだけである。リポジトリやマシンの違いで値が分かれ続けるものと、On か Off のどちらかで守りが緩むものは残す。

| 設定 | 既定 | 決めたこと | 理由 |
| --- | --- | --- | --- |
| `queue.discover_enabled` | 真 | 外した。課題発見はいつも計画から呼ぶ | 課題発見を計画から呼ぶ機能の導入のために足した設定である。呼ぶ頻度は `queue.discover_below`・`queue.discover_interval_seconds`・`queue.discover_min_seconds` で決められるので、On/Off は落ち着けば外せる。守りには関わらない |
| `verify.enabled` | 真 | 残す | 確かめをこのマシンで流すかを決める、所有PC だけの設定である。届く手段はマシンごとに違い、機能が落ち着いても値が分かれ続ける |
| `worktree.follow_branch` | 偽 | 残す | メインディレクトリのブランチを動かすかの好みで、リポジトリと人ごとに分かれ続ける |
| `worktree.testenv` の `discard_volumes`・`expose.enabled` | — | 残す | テスト環境のデータを消すかと、外へ見せるかを決める。消えたデータは戻せず、見せると公開の範囲が広がる（守り） |
| `release.bump_undistributed` | 偽 | 残す | バージョンの付け方の決まりで、リポジトリごとに分かれ続ける |
| `release.steps` の `github_auth` | 偽 | 残す | コマンドへ認証を渡すかを決める。On にすると守りが緩む |
| `review.fixer_sessions` | 偽 | 残す | On にすると、未公開の指摘を含む会話の記録が残る（守り） |
| `review.profile.replace_auto_categories` | — | 残す | 自動の観点を置き換えるかを決める。On にすると検査の観点が減りうる（守り） |
| `ask.mode`（`enforce`・`advise`・`off`） | `enforce` | 残す | 守りのキー（リポジトリだけに置ける）である |
| `project.branch_strategy` の `merge.admin`・環境の `approval` | — | 残す | 管理者の迂回と承認の要否を決める（守り） |
| `project.json` のほかの真偽の項目（`release.github_release`・`versioned`・`production`・`publishes_release`・`include_subprojects`・`defect`・`only`・`aggregate_only`） | — | 残す | リポジトリの事実と方針を書く項目で、新しい機能の On/Off ではない |
| `mvv.json` の `accepted_unknown` | 偽 | 残す | 確かめの結果の記録で、機能の On/Off ではない |

- **課題発見はいつも計画から呼び、止める設定を持たない。** 呼ぶ頻度は `queue.discover_below`・`queue.discover_interval_seconds`・`queue.discover_min_seconds` で決める（[起動の条件と歯止め](queue-discover.md#起動の条件と歯止め)）。前に止めるのに使ったキー（`queue.discover_enabled`・`features.issue_discovery`）は、設定に残っていても読まない。ユーザー・所有PC のファイルに残るものは、ほかの知らないキーと同じく `ndf settings` が使われないキーとして示す。古いキーの値を読み替える互換は持たない（Value 4）

## まだ確かめていないこと

- nd-factory 側の設計（devbasex/nd-factory#1686）の中身は読んでいない。SaaS 管理ページで決める単位と、ユーザーのコピーの全体を渡す今の `receive` の形で足りるかは、2 つの設計を並べたオーナーの設計の承認で確かめる
- 外す時機（既定で On にしてから 2 つ目の MINOR）と、既定で On にしないまま数える 3 つの MINOR は仮の値で、最初のフラグを外すまでの実測で決め直す
