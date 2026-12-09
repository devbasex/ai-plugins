# design: 画面を変える設計を、画面の画像を見て承認できるようにする（#5459）

これまで、画面の設計の承認で見られるのは表と図と文章だけで、画面の見た目は実装が終わるまで判断できなかった。この設計では、画面を変える設計に画面モック（静的な HTML と、それを撮った PNG）を成果物として足し、PNG を設計 PR の本文と承認資料に載せるようにする。画面モックの無い画面の設計を承認の前に止める検査は、`.ndf/design.json` に画面のパスを置いたリポジトリでだけ働くようにする。採らなかった案は「決定の記録」に、画像の載せ方と撮り方の調査は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[requirements.md](./requirements.md)。要求の正本）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

変更の位置は、`standard` の工程「ドキュメントレビュー」と、工程「設計」の手順書である。

```mermaid
graph TD
    A["設計・詳細設計・計画<br>（画面は表と図だけ）"] --> B["設計 PR の cross-review"]
    B --> C["単位の確かめ・CI"]
    C --> D["MVV 判定・承認の前の確認"]
    D --> E["設計承認ゲート<br>（承認資料に画像の欄が無い）"]
```

設計に使う今の構造は次のとおりである。

| 場所 | これまでの持ち方 |
| --- | --- |
| `plugins/ndf/contracts/workflow/stages/document-review.json` | `standard`・`legacy-refactor` のステップは、レビュー → 単位の確かめ → CI → MVV 判定 → 承認の前の確認 → 設計承認ゲート → マージ → 反映の順 |
| `ndf records design check` | 設計文書の「人へ残す判断」の書き方だけを見る。PR を読まない |
| 設計 PR の本文 | `ndf records requirements pr-body` が、要求仕様書へのリンクと `Refs` の行を書く |
| 承認資料 | 工程のプランで進めるときは `ndf.progress.gate.asking.material` が組む。画像の欄は無い |
| `.ndf/design.json` | 代表のリポジトリの設定（`representative_repos`）だけを持つ。`plugins/ndf` の Python にこの項目を読むコードは無く（2026-12-09 に検索）、設計者が読む。スキーマは無い |

この文書は、NDF の次の語を使う。

| 語 | 意味 |
| --- | --- |
| モード（`standard`・`legacy-refactor`・`light`・`operation`） | 変更の中身で決まる工程の振り分け。`standard` は本番の振る舞いを変える変更、`legacy-refactor` はテストの少ないコードの構造だけを変える変更、`light` は文言や設定値などの局所の変更、`operation` はコードも文書も変えずに外部の系の状態だけを変える操作である。定義は `plugins/ndf/skills/development-workflow/SKILL.md` のモード判定の表にある |
| 単位の確かめ | 実装計画の作業単位のファイル（`plan.units.json`）を確かめるステップ（`units-check`。コマンドは `ndf plan units check`） |
| MVV 判定 | 設計がプロジェクトの判断基準（MVV。Mission・Vision・Value）に反していないかを、承認の前に AI が判定するステップ（`design-mvv`） |
| 決定の「根拠」の Value の番号 | このリポジトリの MVV（バージョン 11）の Value の番号。この文書で挙げる番号の要旨は、1: 人の判断を大事な所だけにする、2: 安く使える、3: 同じ手順は毎回同じ結果になる、4: どのプロジェクトでもそのまま使える、8: 同じ事実を 2 か所に持たない、9: 責務を分けて設計する、11: 重複と冗長が無い、12: 調べて実績のあるやり方で作る、である |
| 代表のリポジトリ | NDF が扱えることを保つリポジトリの種類（Web サービス・モバイルアプリ・業務文書だけ）ごとに想定する利用先のリポジトリ。設計の振る舞いを確かめるために使う。設定は `.ndf/design.json` の `representative_repos` |
| 人へ残す判断 | 設計文書のうち、必ず人の承認が要る操作（レッドライン）に当たるため、AI が決めずに設計承認ゲートで人が決める判断 |
| 画面の参照文書 | `design` の手順書のうち、画面の一覧・遷移・状態・入力規則の書き方を決める文書（`plugins/ndf/skills/design/references/interface-ui.md`） |

## 文脈と制約

- 画面モックの検査は、設定を置かないリポジトリの工程を変えない（受け入れ条件 16）
- 検査はブラウザを動かさずに走る。撮る仕組みそのものは NDF に持たせない（要求の「含まない」）
- 承認する人はスマートフォンで PR を開く場合がある
- 画面モックと PNG に実データを載せない。このリポジトリも利用先も、PR の閲覧範囲はリポジトリの設定で決まる
- 承認ゲートの数は増やさない。足すのは設計承認ゲートの前のステップ 1 つである
- 承認資料の定義を作り直す Issue（ https://github.com/devbasex/ai-plugins/issues/2721 ）が開いている。この変更は承認資料へ項目を 1 つ足すだけにする

## 解き方の全体像

```mermaid
graph TD
    A["工程「設計」<br>画面モックを作って撮る"] --> B["issues/番号/mock/ と<br>設計書の「画面モック」"]
    B --> C["設計 PR の cross-review・<br>単位の確かめ・CI"]
    C --> D["画面モックの掲載と確かめ<br>（新しいステップ）"]
    D -->|足りないものがある| X["止まって一覧を示す"]
    D -->|そろっている・検査が無効| E["MVV 判定・承認の前の確認"]
    E --> F["設計承認ゲート<br>PR 本文と承認資料に画像"]
```

この設計では、次のようにする。

- 画面モックの HTML と PNG を Issue のディレクトリの `mock/` に置く。どの画像が何を表すかは、設計書の「画面モック」のセクションに書く
- 設計承認ゲートの前の新しいステップが、そのセクションの画像を設計 PR の本文へ載せる。人や AI が本文へ手でコピーしないので、画像はレビューした HEAD（cross-review を通したコミット）のファイルと一致する
- 同じステップが、`.ndf/design.json` に画面のパスを設定したリポジトリでだけ、画面モックの不足を調べて止める
- 撮り方と測り方は手順書にコマンドで書く。NDF のコマンドは、ブラウザを動かさずに読める事実（ファイルの有無と参照）だけを確かめる

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| `ndf-design` | 設計文書と、設計の成果物としての画面モック |
| `ndf-workflow` | 工程のステップと設計承認ゲート |

関係は顧客 / 供給者である。`ndf-design` が画面モックの確かめの結果を供給し、`ndf-workflow` のステップと承認資料がその結果を読む。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 画面モック | 設計の担当 | Issue のディレクトリの画面モック | HTML・PNG | 画像の参照（代替テキストとパス）・測定の外れの理由 |
| 設計 PR の本文の「画面モック」のセクション | `ndf records design mock` | セクション | — | 画像の URL |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 画面モック | 検査が有効なとき、画面を変える設計は、画面モックの不足が無い場合だけ設計承認ゲートへ進む | ステップが止まり、不足の一覧を返す |
| I2 | 本文のセクション | 本文の画像の URL は、レビューした HEAD のコミットのファイルを指す | PR の head がレビューした HEAD と違えば `approval_stale` で止まり、工程の先頭の cross-review からやり直す（流し直しの範囲は「処理の流れ」） |
| I3 | 本文のセクション | 検査が無効で、`mock/` も設計書の「画面モック」のセクションも無い設計では、PR を読み書きせず、承認資料も変わらない | — |
| I4 | 本文のセクション | このセクションの外の本文は書き換えない | — |

### ドメインイベント

番号は要求仕様の「ドメインイベント」を引き継ぐ。

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E2・E3 | 画面モックの HTML を置き、撮って測った | 設計の担当 | 画面モックの掲載と確かめのステップ |
| E4 | 設計 PR の本文に PNG を画像として載せた | `ndf records design mock` | 承認する人・承認の前の確認 |
| E5 | 画面モックの不足を確かめた | `ndf records design mock` | 工程のステートマシン |
| E6 | 承認資料に画像が載り、承認する人が判断した | 設計承認ゲート | 工程のステートマシン |

## 機能一覧

| # | 機能 | 誰が使うか |
| --- | --- | --- |
| F1 | 画面モックを作り、撮り、測る（手順書のコマンド） | 設計の担当 |
| F2 | 画面モックの画像を、設計 PR の本文と承認資料で見る | 承認する人 |
| F3 | 画面モックの無い画面の設計を、承認の前に止める（設定で有効にする） | 利用先のリポジトリの管理者 |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| 画面モックの参照文書（`screen-mock.md`。新設） | 保存先・HTML の作り方・状態と幅・撮り方と測る項目・書体・撮れないとき・見せる範囲・設定の書き方 |
| `design` の手順書（SKILL.md・成果物の表・画面の参照文書・テンプレート・書き方） | 画面を変える変更で画面モックを求め、「画面モック」のセクションを書かせる |
| 文書の役割の表（`document-roles.md`） | この設計で、「画面を変える変更は設計書を省かない」という条件を足す |
| 画面モックの判定（`screen_mock_rules`。新設） | 設計文書の本文・触るファイル・`mock/` のファイル名から、画面を変えるか・載せる画像・不足を決める。ファイルも GitHub も読まない |
| 画面モックのコマンド（`screen_mock`。新設。`ndf records design mock`） | 設定とレビューした HEAD の中身を読み、本文のセクションを書き換え、結果を返す |
| 工程の定義（`document-review.json`）と承認の記録（`design_record`） | ステップ `design-mock`（`standard` だけ）を CI と MVV 判定の間に置く。`design_record.STALE_STEPS` は、そのステップが `approval_stale` を返したときに工程を先頭から流し直すきっかけになるステップの一覧である。ここに `design-mock` を加える。未了に戻す範囲は `design_record.stale_step_drafts` が決め、この設計では変えない |
| 承認資料の組み立て（`asking.material`） | ステップの出力から「画面モック」の欄を組む |
| 承認と PR の手順書（`approval-request.md`・`development-workflow`・`pr`） | 工程のプランを使わず、人が手順書のとおりに進めるときに、同じコマンドを打ち、画像を承認資料に載せる |
| 設定のスキーマ（`ndf-settings/design.schema.json`。新設）と保存先の表（NDF が置くファイルの一覧 `contracts/domains/ndf-files.json`） | `.ndf/design.json` の形と、`mock/` のファイルの種類を定義する |

```mermaid
graph TD
    subgraph 手順書
        S["画面モックの参照文書<br>design・pr・承認の手順書"]
    end
    subgraph 工程
        W["document-review の<br>ステップ design-mock"]
        M["承認資料の組み立て"]
    end
    subgraph 記録の部品
        C["画面モックのコマンド"]
        R["画面モックの判定"]
    end
    W --> C
    C --> R
    M --> W
    S --> C
```

保存先は次のとおりである。`<番号の並び>` は Issue 番号で、複数の Issue を 1 つの設計で扱うときは `4336-4592` のように `-` でつなぐ。

```text
issues/<番号の並び>/
├── design.md                      「画面モック」のセクションを持つ
└── mock/                          新しい保存先
    ├── tokens.css
    ├── <画面>--<状態>.html
    ├── <画面>--<状態>--mobile.png
    └── <画面>--<状態>--pc.png
```

## 入出力のコントラクト

### 設定（`.ndf/design.json`）

```json
{
  "version": 1,
  "screen_mock": {"paths": ["src/pages/**/*", "src/**/*.vue"]}
}
```

| 項目 | 型 | 必須 | 意味 |
| --- | --- | --- | --- |
| `screen_mock` | オブジェクト | 任意 | 無ければ画面モックの検査は無効 |
| `screen_mock.paths` | 空でない文字列の配列 | `screen_mock` があれば必須 | 画面のファイルのパターン。一致の規則は GitHub のルールセットと同じ（`**/` だけが階層をまたぐ） |

- 既にある `representative_repos` の形は変えない
- 設定はレビューした HEAD のコミットから読む
- ファイルが無ければ無効。JSON として読めないか形が違えば `precondition` で止まる

### 画面モックと設計書の「画面モック」のセクション

| 項目 | 決まり |
| --- | --- |
| HTML | 画面と状態の組ごとに 1 ファイル。`<html lang="ja">`。外部のネットワークを読まない。色と寸法は `tokens.css` の CSS 変数（リポジトリのデザイントークンをコピーする） |
| 値 | 作り物の値だけを使う。本番の利用者の名前・連絡先などを載せない |
| 名前 | `<画面>--<状態>.html`。画面と状態は半角の英小文字・数字・`-` |
| 状態 | 初期・読み込み中・空・エラー・権限なし。設計書の状態の表に足した状態も描く。当たらない状態は表に理由を書き、描かない |
| 幅 | スマートフォン 390×844、PC 1280×800。ページ全体を撮る |

設計書のセクションは次の形にする。

```markdown
## 画面モック

![下書き一覧・空・スマホ](./mock/drafts--empty--mobile.png)
![下書き一覧・空・PC](./mock/drafts--empty--pc.png)

測定の外れ: drafts--empty — 文中のリンクのため 44px にしない
```

| 行 | 意味 |
| --- | --- |
| 画像の行（`![代替テキスト](./mock/<名前>.png)`） | PR の本文と承認資料へ、書いた順に載せる。代替テキストを画像の見出しにする |
| `測定の外れ: <名前> — <理由>` | 44px 未満か横のはみ出しを直さないときの理由。本文と承認資料へ載せる |
| `画面を変えない: <理由>` | 触るファイルが画面のパターンに当たるが、見た目を変えないとき。画面モックを求めず、理由を本文と承認資料へ載せる |
| `撮れない: <理由>` | 撮影の環境を用意できなかったとき。理由を本文と承認資料へ載せる。この行を書いても、下の不足の規則は免除されない |

### 撮影のコマンド（参照文書に書く）

```bash
uv run --no-project --with playwright python -m playwright install chromium
fc-match 'sans-serif:lang=ja' family          # 名前に JP を含むこと。含まなければ fonts-noto-cjk を入れる
uv run --no-project --with playwright python - issues/<番号>/mock <<'PY'
（HTML ごと・幅ごとにページ全体を撮り、測る）
PY
python3 -m http.server 8000 --bind 127.0.0.1 --directory issues/<番号>/mock   # 手元で操作して見るとき
```

| 測る項目 | 測り方 | 出力と終了コード |
| --- | --- | --- |
| 押せる部品が 44×44px 以上 | `a[href]`・`button`・`input`・`select`・`textarea`・`summary`・`[role=button]` のうち表示されているものの矩形 | 外れを 1 行ずつ出し、1 件でもあれば 1 |
| 横のはみ出しが無い | `documentElement` の `scrollWidth - clientWidth` | 同上 |

この形は 2026-12-09 に試作で確かめた（Playwright 1.65.3。600px 固定の要素と小さいリンクを持つ HTML を 2 つの幅で撮った）。

```text
a--normal mobile: 44px 未満: a "小" 16x17
a--normal mobile: 横のはみ出し 218px
a--normal pc: 44px 未満: a "小" 16x17
exit 1
```

同じ試作で、`fc-match` は `Noto Sans CJK JP` を返し、撮った PNG の日本語は日本語の字形で描かれた。

### コマンド `ndf records design mock`

```text
ndf records design mock --design-gate
ndf records design mock --pr <番号> --issue <番号> [--issue <番号>]...
```

| 項目 | 内容 |
| --- | --- |
| 入力 | `--design-gate` は工程が渡す入力（環境変数 `NDF_STAGE_INPUT` の JSON）のうち、Issue 番号の一覧 `issues`・作業場所 `worktree`・レビューしたコミット `reviewed` を読む。`--pr` は工程のプランを使わずに人が打つときの形で、PR の今の head を読む |
| 対象 | Issue のディレクトリ（`issues/<番号の並び>/`）のうち、名前を `-` で区切った番号のどれかが入力の Issue 番号と一致するものの、設計書（`design.md`・`design-<主題>.md`）・単位のファイル（実装計画の作業単位を持つ `plan.units.json`）・`mock/` |
| 画面を変える | 「画面モック」のセクションがある。または、検査が有効で、次のどれかのファイルが画面のパターンに当たる: 設計書の「設計の結果」の表の触るファイル、単位のファイルの各タスクが触るファイル。ただし、セクションに `画面を変えない:` の行があるディレクトリは、どちらに当たっても画面を変えない設計とし、不足の規則を当てずに、理由の行だけを本文と承認資料へ載せる |
| 本文への書き込み | 設計 PR の本文の `## 画面モック` のセクションを置き換え、載せる画像も理由の行も無ければセクションを消す。画像は `../blob/<head の sha>/<パス>?raw=true`。公開先へ書くときの秘密の検査（`adapters.publish`）を通す |
| `ok` の出力 | `outputs.screen_mock`: `enabled`・`repo`・`head`・`images`（代替テキストとパス）・`notes`（理由の行） |
| 失敗 | `check_failed`（不足。`items` に 1 件ずつ）・`approval_stale`（PR の head がレビューした HEAD と違う）・`precondition`（設定や中身を読めない）・`transient`（GitHub の一時的な失敗） |
| 互換性 | 新しいサブコマンドで、既存の呼び出し側は変わらない |

不足の規則は次の 5 つで、検査が有効なときだけ `check_failed` にする。無効なら結果の `warnings` に出して `ok` にし、実在する画像だけを載せる。`画面を変えない:` の行があるディレクトリには当てない。

| `rule` | 条件 | `name` に出すもの |
| --- | --- | --- |
| `screen_design_missing` | 画面のパターンに当たるのに設計書が無い | Issue のディレクトリ |
| `screen_mock_missing` | 画面を変える設計に `mock/` が無い | `issues/<番号>/mock/` |
| `screen_mock_incomplete` | `mock/` に HTML が 1 つも無いか、PNG が 1 つも無い | `issues/<番号>/mock/` と欠けた種類 |
| `screen_mock_unreferenced` | PNG を、設計書の「画面モック」のセクションからも、PR の本文のそのセクションの外からも指していない | PNG のパス |
| `screen_mock_broken` | セクションが指す PNG が無い | 指したパス |

## 処理の流れ

```mermaid
sequenceDiagram
    participant W as 工程のステップ
    participant C as コマンド
    participant G as 手元の git
    participant H as GitHub
    W->>C: design-mock（--design-gate）
    C->>G: レビューした HEAD の設定・設計書・単位のファイル・mock を読む
    Note over C: 画面モックの判定が、画面を変えるか・画像・不足を決める
    alt 検査が無効で、画面モックもセクションも無い
        C-->>W: ok（PR を読み書きしない）
    else それ以外
        C->>H: PR の head と本文を読む
        alt head がレビューした HEAD と違う
            C-->>W: approval_stale（レビューからやり直す）
        else 同じ
            C->>H: 本文の「画面モック」のセクションを置き換える
            alt 検査が有効で不足がある
                C-->>W: check_failed（不足の一覧）
            else
                C-->>W: ok（outputs.screen_mock）
            end
        end
    end
    Note over W: 承認資料の組み立てが出力を読み、画像の欄を作る
```

- 手順書・文書の役割の表・設定のスキーマ・保存先の表は実行の流れに現れないので、図に含めない
- 本文を書くのは、不足で `check_failed` を返す前である。止まった場合も、そろっている画像は PR で見られる
- 承認資料の組み立ては、このステップの `outputs.screen_mock` を読む。画像は `https://github.com/<repo>/blob/<head>/<パス>?raw=true` の絶対 URL で「画面モック」の欄に載せる
- 画面モックの判定は、コマンドが読んだ中身を受け取って、画面を変えるか・画像・不足を返すだけである
- `approval_stale` で止まると、工程は cross-review から流し直す。`design_record.stale_step_drafts` が、工程「ドキュメントレビュー」のステップを未了に戻す。戻す範囲は、先頭のステップ（`standard` では cross-review の `design-pr-review`）から設計承認ゲート（`design-gate`）までである。そのため、新しい HEAD で cross-review・単位の確かめ・CI・`design-mock`・MVV 判定・承認の前の確認を走らせ直す。`docs-ci` や `design-mvv` が `approval_stale` で止まったときと同じ扱いである

## 非機能の実現方式

| 大項目 | 要求の条件 | 実現方式 | 確かめ方 |
| --- | --- | --- | --- |
| セキュリティ | 承認前の画面モックは、リポジトリの外の人が開けるサーバーで見せない | 見せるコマンドを `--bind 127.0.0.1` の形で参照文書に書く。画像はリポジトリのファイルを指し、外部の保管先へ送らない | 参照文書を読む。本文の URL が同じリポジトリの相対リンクであることをテストで確かめる |
| セキュリティ | 画面モックと PNG に実データを載せない | 作り物の値だけを使う規則を参照文書に書く | 参照文書を読む。cross-review が HTML を読む |
| システム環境 | 撮影は Chromium と日本語の書体がある環境で行う。検査はブラウザを動かさない | 撮影は手順書のコマンド、検査は git の中身と PR の本文だけを読む | 撮影のコマンドを手で打つ。検査のテストはブラウザなしで走る |

## 決定の記録

### 決定 1: 見せる場のある変更だけに求めるため、画面モックは `standard` の画面を変える変更の成果物にする

- 質問: どのモードで画面モックを求めるか
- 選んだ案: `standard` の画面を変える変更では必ず書く。`light`・`operation`・`legacy-refactor` には求めない。画面を変える変更は、設計書を省ける条件に当たらないようにする
- 理由: `light` と `operation` には設計 PR と設計承認ゲートが無く、画像を見せる場が無い。`legacy-refactor` は振る舞いを変えないので、画面の見た目も変わらない。設計書を省くと、画像の一覧を持つ文書も無くなる
- 採らなかった案: すべてのモードで求める（見せる場の無いモードでは、作る費用だけが増える）
- 採らなかった案: 設計書を省いたときは実装計画に画像の一覧を書く（同じ形を 2 種類の文書で読むことになる）
- 代償: 小さな画面の直しでも `standard` では設計書と画面モックを書く。`light` の画面の直しは、これまでどおり実装の後に見る
- 根拠: Value 1・Value 2（MVV バージョン 11）

### 決定 2: 画像の一覧を 2 か所に持たないため、`mock/` に置いて設計書の「画面モック」のセクションで指す

- 質問: 画面モックをどこに置き、どの画像が何を表すかをどこに書くか
- 選んだ案: 保存先は設計書と同じ Issue のディレクトリの `mock/`。対応の一覧は設計書の「画面モック」のセクションの画像の行
- 理由: Issue のディレクトリは要求仕様書と設計書の保存先で、片付けと移し替えが同じ扱いになる。設計書の画像の行は、そのまま PR の本文と承認資料の元になる
- 採らなかった案: `issues/<番号>-mock/`（利用先の 1 つの形。Issue のディレクトリの構成と合わず、Issue 番号から保存先を探す処理がもう 1 種類要る）
- 採らなかった案: `mock/README.md` に画面と状態の表を置く（設計書の状態の表と同じ事実を 2 か所に持つ）
- 代償: PNG がリポジトリの履歴に残り、大きさが増える
- 根拠: Value 8・Value 11（MVV バージョン 11）

### 決定 3: 設計書の状態の表と画像を一致させるため、5 つの状態と 2 つの幅を下限にする

- 質問: どの状態と幅を描くか
- 選んだ案: 画面の参照文書の 5 状態を下限にし、設計書の状態の表に足した状態（見つからない・通信が切れた など）も描く。幅は 390px と 1280px の 2 つ
- 理由: 状態の SSOT は設計書の状態の表で、画像だけが別の一覧を持つと食い違う。利用先の 2 つはどちらもスマートフォンと PC の幅を含んでいた
- 採らなかった案: 「見つからない」「通信が切れた」を全画面で必須にする（持たない画面にも画像を作らせる）
- 採らなかった案: タブレットの幅を必須にする（画像が 1.5 倍になる。必要なリポジトリは撮る幅を足せる）
- 代償: タブレットだけで崩れる画面は、この下限では見つからない
- 根拠: Value 2・Value 11（MVV バージョン 11）

### 決定 4: 撮る仕組みを抱えないため、撮影と測定は手順書の Playwright のコマンドにする

- 質問: 撮影と測定を何で行い、どこに持つか
- 選んだ案: Playwright の Python ライブラリを `uv run --with` で呼ぶ短いスクリプトを、参照文書にコマンドとして書く
- 理由: 要求は撮る仕組みを NDF に持たせないとしている。この形はプロジェクトに依存を足さず、そのまま打て、2 つの測定も同じ実行で済む
- 採らなかった案: `npx playwright screenshot`（撮れるが、部品の大きさとはみ出しを測れない）
- 採らなかった案: `playwright-kit` を必須にする（別のプラグインで、E2E テスト向けの初期化が必要になる）
- 採らなかった案: `ndf` の撮影コマンドを作る（NDF がブラウザの依存を持ち、画面の無いリポジトリにも配られる）
- 代償: スクリプトはテストの対象にならず、手順書を打って確かめる
- 作り方: ライブラリやサービスを使う
- 比べた候補: LIB1 / LIB2 / LIB3
- 根拠: Value 2・Value 12（MVV バージョン 11）

### 決定 5: 例外のある基準で工程を止めないため、測定の外れは理由を書いて承認する人に見せる

- 質問: 44px 未満の部品や横のはみ出しがあるとき、止めるか、書いて進むか
- 選んだ案: 機械では止めない。設計の担当は直すか、`測定の外れ:` の行に理由を書く。理由は本文と承認資料に載る
- 理由: 44px は WCAG の最も厳しい水準（AAA）の値で、文中のリンクなどの例外がある。例外かどうかは画像と理由を見て人が判断できる
- 採らなかった案: 外れがあれば検査で止める（例外の部品でも進めなくなる。撮影の結果を別のファイルに残して検査が読む仕組みも必要になる）
- 代償: 設計の担当が外れを直さず理由も書かない場合、機械では見つからない
- 根拠: Value 1・Value 9（MVV バージョン 11）。STD1

### 決定 6: 撮れない環境の扱いを設定に合わせるため、理由を書いて進み、検査が有効なら PNG が無いので止まる

- 質問: Chromium を動かせないとき、止めるか、撮れなかったと書いて進むか
- 選んだ案: 手順は先に Chromium を入れる。それでも動かせなければ HTML を置き、「画面モック」のセクションに `撮れない: <理由>` の行を書いて進む。本文と承認資料に理由が載る。検査が有効なリポジトリでは PNG が無いので `screen_mock_incomplete` で止まる
- 理由: 画像を必ず求めるかは、利用先が設定で決める。検査を有効にしないリポジトリを、撮影の環境の有無で新たに止めない
- 採らなかった案: どのリポジトリでも止まる（設定を置かないリポジトリの工程が変わる）
- 代償: 検査が無効なリポジトリでは、画像の無い画面の設計が承認に届くことがある
- 根拠: Value 1・Value 4（MVV バージョン 11）

### 決定 7: どの画像かを検査で辿れるように、PR の本文はリポジトリのファイルを相対リンクで指す

- 質問: PNG を設計 PR の本文にどう載せるか。非公開のリポジトリでも表示できるか
- 選んだ案: `../blob/<head の sha>/<パス>?raw=true` の画像リンクで、コミットしたファイルを指す
- 理由: GitHub の文書はリポジトリの画像に相対リンクを勧めている。URL にパスが残るので、どの PNG を指したかを検査できる。閲覧の権限はリポジトリと同じになり、`gh` のバージョンや認証の種類に依らない
- 採らなかった案: `gh pr edit --attach` で添付する（`gh` 2.99.0 以上が必要で GitHub Enterprise Server では使えない。添付の URL からはどのファイルかを辿れず、同じ画像がリポジトリの外にもう 1 つできる）
- 採らなかった案: ブランチ名で指す（マージの後にブランチを消すと表示できなくなる）
- 代償: head が変わるたびに本文を書き直す。非公開のリポジトリのスマートフォンでの表示は実物で確かめる必要がある
- 作り方: 標準に倣う
- 比べた候補: STD3 / LIB4
- 根拠: Value 4・Value 8（MVV バージョン 11）

### 決定 8: 画像の写し漏れと古い画像を防ぐため、本文のセクションは仕組みが設計書から作る

- 質問: 設計 PR の本文へ画像を載せるのは誰か
- 選んだ案: `ndf records design mock` が、設計書の「画面モック」のセクションから本文の `## 画面モック` を作って置き換える
- 理由: 判断の要らないコピーで、head の sha を毎回入れ替える必要がある。画像ごとに縦に並べれば、スマートフォンでも縮まない
- 採らなかった案: 設計の担当が本文に手で書く（レビューの直しで head が変わると、古い画像を指したまま承認に届く）
- 採らなかった案: 画面の差分を見せる外部のサービスを使う（アカウントと費用が必要で、実装の前の静的な HTML には比べる相手が無い）
- 代償: 手で `## 画面モック` のセクションに書き足した文は置き換わる
- 作り方: 自前で作る
- 比べた候補: PRD1 / LIB4
- 根拠: Value 2・Value 3（MVV バージョン 11）

### 決定 9: 画面を変えるかを機械で決められるように、検査の設定は画面のパスの一覧にする

- 質問: 検査をどのファイルのどの項目で有効にするか
- 選んだ案: `.ndf/design.json` の `screen_mock.paths`。項目があれば有効。触るファイルがパターンに当たる設計と、「画面モック」のセクションを持つ設計を、画面を変える設計とする。当たるが見た目を変えない設計は `画面を変えない: <理由>` を書く
- 理由: 担当の申告だけに頼ると、申告し忘れた画面の設計がそのまま通る。`.ndf/design.json` は設計の工程の設定で、同じ書き方のパスの一覧（`representative_repos.paths`）をもう持っている
- 採らなかった案: 有効か無効かの真偽値だけにする（画面を変える設計かを機械で決められない）
- 採らなかった案: `.ndf/project.json` に置く（設計の工程の設定が 2 つのファイルに分かれる）
- 代償: リポジトリが画面のパスを保つ必要がある。パターンから漏れた画面は検査に当たらない。理由の行で外せるので、その妥当性は承認する人が見る
- 根拠: Value 4・Value 8（MVV バージョン 11）

### 決定 10: 承認する人が最後の中身を見られるように、確かめは CI の後と MVV 判定の前の 1 か所で行う

- 質問: 画面モックの掲載と確かめを、工程のどこで走らせるか
- 選んだ案: 工程「ドキュメントレビュー」の `standard` に、ステップ `design-mock` を `docs-ci` と `design-mvv` の間へ置く
- 理由: レビューの直しが終わって HEAD が決まり、PR の本文を読むステップ（MVV 判定・承認の前の確認）より前である。`legacy-refactor` の工程には `design-mock` を置かない。このモードは、画面のパスに当たるコードを触っても見た目を変えないためである
- 採らなかった案: `ndf records design check` に足す（このコマンドは push の前に走り、PR の本文がまだ無い）
- 採らなかった案: 単位の確かめ（`ndf plan units check`）に混ぜる（別の関心の失敗が 1 つの結果に混ざる）
- 代償: 不足で止まるのは cross-review と CI の後になる。直すとレビューからやり直す
- 根拠: Value 3・Value 9（MVV バージョン 11）

## 影響と危険

- **働く範囲**: 利用先のリポジトリでも働く。画面モックの手順は画面を変える `standard` の変更に当たる。画面モックの検査は `.ndf/design.json` に `screen_mock` を置いたリポジトリだけで働く
- **プロジェクトごとに違うもの**: 画面のパスは設定で受ける。画面の名前と状態は設計書で受ける
- **当たるモード**: `standard`
- **進行中のスプリント**: この変更の前に始まったステートマシンは、`design-mock` を走らせずに `docs-ci` から `design-mvv` へ進む。新しく始めたスプリントからはステップが走る。この振る舞いはテスト設計の「進行中のスプリント」の行で確かめる
  - 理由: ステートマシンは、開始の時点でコピーした工程の定義（スナップショット。`stages.Snapshot`）で進む。スナップショットを新しい定義へ移す仕組みは工程の並べ替え（`run_view.migrated_order`）にしか無く、この設計でもステップを足す移行は作らない。途中まで済んだ工程にステップを挟むと、済んだステップとの順序の扱いを別に決める必要があるためである
  - 開始済みのスプリントへの影響: 設計 PR には画像が自動では載らず、承認資料にも画面モックの欄が出ない。載せたいときは、人が `ndf records design mock --pr <番号> --issue <番号>` を打つ
- **同じファイルを触る別の変更**: 承認資料の定義を作り直す #2721（ https://github.com/devbasex/ai-plugins/issues/2721 ）と重なる。重なるファイルは `approval-request.md`・`asking.py` である。この変更は「画面モック」の欄を足すだけにし、#2721 はこの欄を含めて定義する
- **画像の中の秘密**: 秘密の検査は PNG の中を読めない。作り物の値だけを使う規則と、HTML を cross-review が読むことで抑える
- **リポジトリの大きさ**: PNG が履歴に残る。画面を変える Issue ごとに、画面 × 状態 × 2 枚が増える
- **承認資料の画像**: ターミナルで承認を求める会話では画像が描かれず、URL として出る。承認する人は PR を開いて見る

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | `screen_mock.paths` に画面のパスを置ける | 設計で画面モックを作り、承認の前に PR の本文へ画像が載る。有効なら不足で止まる | 無し |
| モバイルアプリ | 同上 | ネイティブの画面も静的な HTML で描いて撮る。撮る幅は足せる。cross-review は HTML を読む。MVV 判定は変わらない | 無し |
| 業務文書だけ | 設定を置かない | 画面を変える設計が無いので、ステップは何も読み書きせず ok になる | 無し |

### このリポジトリだけの事情

- 無し（このリポジトリは画面を持たないので、`.ndf/design.json` に `screen_mock` を置かない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 画面モック | 画面を変える設計の成果物。画面と状態ごとの静的な HTML と、それを幅ごとに撮った PNG | 追加（`ndf-design`） |
| 画面モックの検査 | 画面モックの不足を設計承認ゲートの前に調べて止める検査。`.ndf/design.json` の `screen_mock` を置いたリポジトリでだけ働く | 追加（`ndf-design`） |

## テスト設計

受け入れ条件 1〜10・12 のうち手順書の記載は、設計承認と cross-review で読んで確かめる（`.md` の文言のテストは書かない）。条件 7〜10 のコマンドは、実装の担当が書いたとおりに打って確かめる。条件 12 のうち承認資料の組み立ては、下の表のテストで確かめる。

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1〜3 | 成果物の表を読み、`standard` の画面を変える変更だけが「必ず書く」になり、ほかのモードの欄が埋まっている | （読んで確かめる） |
| 4〜6・8〜10 | 参照文書を読み、保存先・作り方・状態と幅・測る項目・書体・127.0.0.1 がある | （読んで確かめる） |
| 7 | 参照文書の撮影のコマンドを打つと、見本の HTML から 2 つの幅の PNG ができる | （手で打って確かめる） |
| 11・I4 | 画像の行を持つ設計書で走らせると、本文の `## 画面モック` に画像リンクが書いた順で載り、ほかのセクションは変わらない。2 回走らせても同じ本文になる | 本文を丸ごと置き換える、または追記を繰り返すように壊すと落ちる |
| 11（GitHub の表示） | 見本の PR を GitHub の画面で開き、画像が表示される | （手で確かめる） |
| 12 | `approval-request.md` に画像の欄があり、ステップの出力を持つ承認資料に画像の絶対 URL の欄が出る。出力が無い承認資料には欄が出ない | 欄の組み立てを消すと落ちる |
| 13・I1 | 検査が有効で、触るファイルがパターンに当たり `mock/` が無いと、`check_failed` と `screen_mock_missing` を返す。設計書が無ければ `screen_design_missing` を返す | パターンの判定か `mock/` の確かめを外すと落ちる |
| 14・I1 | 指されていない PNG があると、そのファイル名を持つ `screen_mock_unreferenced` を返す | 1 枚でも指されていれば通すように壊すと落ちる |
| 15 | 検査が有効でも、触るファイルがパターンに当たらずセクションも無い設計は ok になる。`画面を変えない:` の行がある設計も ok になる | すべての設計を画面の設計とみなすように壊すと落ちる |
| 16・I3 | 設定が無く画面モックも無い設計では、ok を返し、GitHub を読み書きしない。`ndf records design check` の結果は変わらない | 無効でも PR を読むように壊すと落ちる |
| I2 | 本文の画像の URL がレビューした HEAD の sha を持つ。PR の head が違うと `approval_stale` になり、`design-pr-review` から `design-gate` までのステップが未了に戻る | head を比べない、またはステップを流し直しの対象から外すと落ちる |
| 設定の形 | `screen_mock` の形が違う `.ndf/design.json` は `precondition` で止まる | 読めない設定を無効とみなすように壊すと落ちる |
| 進行中のスプリント | `design-mock` を持たないスナップショットで始めたステートマシンは、`docs-ci` を終えた後に `design-mvv` へ進む。スナップショットが `design-mock` を持てば、`docs-ci` の後に `design-mock` へ進む。テストは `plugins/ndf/tests/progress/test_design_record.py` に足す | 今の定義のステップを開始済みのスナップショットへ足すように壊すと落ちる |

詳細設計は別ファイルの詳細設計書（[design-detail.md](./design-detail.md)）に書く（新設する関数が 17 個あるため）。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #5459 | 実装する | — | `plugins/ndf/src/ndf/domains/records/screen_mock_rules.py`（新設）、`plugins/ndf/src/ndf/domains/records/screen_mock.py`（新設）、`plugins/ndf/src/ndf/domains/records/cli.py`、`plugins/ndf/src/ndf/domains/records/__init__.py`、`plugins/ndf/src/ndf/progress/design_record.py`、`plugins/ndf/src/ndf/progress/gate/asking.py`、`plugins/ndf/contracts/workflow/stages/document-review.json`、`plugins/ndf/contracts/workflow/context.schema.json`、`plugins/ndf/contracts/schemas/result.schema.json`、`plugins/ndf/contracts/schemas/io/records.args.schema.json`、`plugins/ndf/contracts/schemas/io/records.result.schema.json`、`plugins/ndf/contracts/schemas/ndf-settings/design.schema.json`（新設）、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/domains/pr-body.json`、`plugins/ndf/docs/contracts/index.md`、`plugins/ndf/docs/contracts/commands.md`、`plugins/ndf/docs/contracts/files.md`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/design/SKILL.md`、`plugins/ndf/skills/design/references/screen-mock.md`（新設）、`plugins/ndf/skills/design/references/deliverables.md`、`plugins/ndf/skills/design/references/interface-ui.md`、`plugins/ndf/skills/design/references/design-template.md`、`plugins/ndf/skills/design/references/design-writing.md`、`plugins/ndf/skills/requirements-design/references/document-roles.md`、`plugins/ndf/skills/development-workflow/SKILL.md`、`plugins/ndf/skills/development-workflow/references/approval-request.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/tests/domains/records/test_screen_mock.py`（新設）、`plugins/ndf/tests/progress/test_design_record.py`、`plugins/ndf/tests/progress/test_screen_mock_material.py`（新設） |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 非公開のリポジトリの画像の表示 | 相対リンクの画像が、非公開のリポジトリの PR をスマートフォンのブラウザと GitHub のアプリで開いて表示されるかは分からない。リリースの後、利用先の 1 つで画面を変える設計 PR を作ると分かる |
| マージの後の画像の表示 | head の sha を指す画像が、設計 PR のマージとブランチの削除の後も表示されるかは確かめていない。実装の手動確認の見本の PR で分かる |
| 利用先の画面の写り方 | 利用先のデザイントークンと部品を静的な HTML で再現したとき、承認の判断に足りる見た目になるかは分からない。同じリリース後の確認で分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 部品の大きさとはみ出しの基準、リポジトリの画像の指し方に公開の仕様がある |
| 主要な製品 | 調べる | PR で画面の見た目を承認する製品がある |
| ライブラリとサービス | 調べる | 撮影と添付に使える既存のものがある |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | WCAG 2.2 の 2.5.5 と 2.5.8 | 押せる対象の大きさ。AA は 24×24、AAA は 44×44 CSS ピクセルで、文中のリンクなどの例外がある | 測る値は要求の 44px にし、外れは理由を書いて通せるようにする | https://www.w3.org/TR/WCAG22/ （2026-12-09） |
| STD2 | WCAG 2.2 の 1.4.10 Reflow | 幅 320 CSS ピクセル相当で、2 方向のスクロールなしに読めること | 横のはみ出しを測る。撮る幅は要求の利用先に合わせて 390px にする | https://www.w3.org/TR/WCAG22/ （2026-12-09） |
| STD3 | GitHub の Markdown の画像の指し方 | リポジトリの画像は相対リンクで指す。Issue と PR では `../blob/<ref>/<パス>?raw=true` | 本文の画像の形にする | https://docs.github.com/en/get-started/writing-on-github/getting-started-with-writing-and-formatting-on-github/basic-writing-and-formatting-syntax#images （2026-12-09。原文は github/docs の main から取得） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | Chromatic（UI Tests・UI Review） | PR ごとに CI で部品の画像を撮り、ベースとの差分を担当者が承認する。承認は PR のチェックになる | PR に結び付けて画像で承認する形を採る。差分の比較と外部の画面は採らない（実装の前の HTML には比べる相手が無い） | https://www.chromatic.com/docs/in-pull-request ・ https://www.chromatic.com/docs/review （2026-12-09） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | Playwright（Python ライブラリ） | 1.65.3 | Apache-2.0 | 2026-12-01 | 無し（リポジトリはアーカイブされていない） | 満たす。撮影と測定を同じ実行でできることを試作で確かめた | https://pypi.org/pypi/playwright/json ・ `gh api repos/microsoft/playwright-python`（2026-12-09） |
| LIB2 | Playwright の `screenshot` コマンド | 1.65.2 | Apache-2.0 | 確かめていない | 確かめていない | 撮影だけ。測定はできない | https://registry.npmjs.org/playwright/latest ・ `playwright screenshot --help`（2026-12-09） |
| LIB3 | `playwright-kit` プラグイン | 4.1.0 | MIT | このリポジトリで開発中 | 無し | E2E テスト向けで、静的な HTML の撮影だけには準備が多い | `plugins/playwright-kit/plugin.json`（2026-12-09） |
| LIB4 | GitHub CLI の `--attach` | 2.99.0 で追加（手元は 2.106.1） | MIT | 2026-09-01（機能の公開） | 無し | 画像は載るが、URL からファイルを辿れない。GitHub Enterprise Server は対象外 | https://github.blog/changelog/2026-09-01-github-cli-media-in-issues-pull-requests-and-comments ・ https://docs.github.com/en/github-cli/github-cli/attaching-files-with-github-cli ・ `gh pr edit --help`（2026-12-09） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| GitHub のアプリでの、非公開リポジトリの画像の表示 | 検索「GitHub mobile app images in private repository markdown blob ?raw=true not displaying pull request」 | この組み合わせを述べる一次情報は見つからなかった |

調べた量: 候補 8 件・取得の試み 14 回。
