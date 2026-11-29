# 並列の計画: オーガナイザーが問うている間も不調の間も、レーンの進行管理が機械で進む（#4304）

これまで、並列の計画では、回答の返送・触る場所の付け替え・まとめたリリースの組み立て・耐久ワークフローの起動し直しを、オーガナイザーのセッションが手で打っていたため、オーガナイザーが利用者へ問うている間と不調の間は、どのレーンの進行管理も止まっていた（ [要求仕様](./issue-4304-requirements.md) ）。この設計では、手順の決まった進行管理を、計画を進める耐久ワークフロー（`ndf lanes run`）と `ndf lanes` のコマンドへ移し、オーガナイザーには利用者との会話・承認ゲートの質問・計画の変更の受け付けだけを残す。この設計では、耐久ワークフローが落ちたときとプラグインのバージョンが上がったときは、見守りプロセス（`ndf lanes keep`）が起動し直すようにする。比べた案は決定の記録（ [issue-4304-design-decisions.md](./issue-4304-design-decisions.md) ）に、調べた標準と製品は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様（ [issue-4304-requirements.md](./issue-4304-requirements.md) 、正は #4304 の本文）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。この章に書くのは、この設計で変える前（これまで）の状態である。

オーガナイザー・耐久ワークフロー・リクエスト・区分の無い質問・重なりの知らせ・まとめたリリースの意味は、要求仕様の「用語」にある。この文書では、ほかに次の語を次の意味で使う。

| 語 | 意味 |
| --- | --- |
| レーン | 同時に進める開発作業の列 |
| レーンの作業 | レーンの中の 1 件の作業（スプリントか開発ループ） |
| 触る場所（`touches`） | 計画の設定でレーンごとに書く、そのレーンが変えるパスか glob の並び |
| `after` | 計画の設定でレーンごとに書く、そのレーンを始める条件。`<レーン>`（そのレーンの全作業の後）か `<レーン>/<作業のキー>`（その作業の後） |
| ラッパー | レーンの Claude Code のセッションを起動して見回る中継のプロセス（`ndf relay`） |
| conductor | スプリントを持ち、プランを流す役割。レーンの conductor は、質問をオーガナイザーへ送る |
| プラン | 工程の手順をステップの並びとして持つ 1 本の JSON（`ndf plan` が流す）。並列の計画とは別のものである |
| worker | 1 つの作業（調査・修正・検証・集計）を行うサブエージェント |
| 手 | 耐久ワークフローの判断の関数が返す、次に行う操作（`Observe`・`Launch` など） |
| 読み手役 | 文書を書いた会話を知らずに、想定した読み手の立場で文書を読む AI。利用者へ示す文が読み手に通じるかを確かめる。要求仕様の「不自然な語の検査」は、この確認の記録を調べる検査（#4285）を指す |

```mermaid
graph TD
    U[利用者] -->|会話と承認| O[オーガナイザーのセッション]
    O -->|手で打つ: 回答の記録と返送・<br/>触る場所と after の付け替え・<br/>リリースの組み立て・起動し直し| P[計画のステートマシン]
    W[耐久ワークフロー<br/>ndf lanes run] -->|レーンの起動・生死の判定・<br/>計画の完了| P
    W -->|起動する| L[レーンのラッパーと conductor]
    L -->|質問とリリースのリクエスト| P
```

これまでの担当は次のとおりだった。太字の行が、この設計で担当を変える仕事である。

| 仕事 | これまでの担当 | 根拠 |
| --- | --- | --- |
| レーンの起動・生死の判定・計画の完了 | 耐久ワークフロー | `plugins/ndf/src/ndf/progress/plan/run_decide.py` の手（`Observe`・`Launch`・`Complete`・`Report`・`Withdraw`・`Sleep`） |
| **回答の記録・レーンへの返送・リクエストのクローズ** | オーガナイザーが `ndf answer` → `ndf lanes answered` → `ndf lanes request close` を順に打っていた | `plugins/ndf/skills/development-workflow/references/parallel.md` の「質問に回答する」 |
| **区分の無い質問への回答** | レーンの質問が区分の有無によらずリクエストになり、オーガナイザーが回答していた | hook の guard `reading-check` は区分の無い質問を調べずに通し、guard `ask-forward` がそのまま中継へ書いていた（`plugins/ndf/contracts/hooks/guards.json`） |
| **載せられなかった質問の扱い** | ラッパーが `ndf lanes question` に失敗すると、理由を記録に書くだけで打ち直さず、質問はレーンの画面に残っていた | `plugins/ndf/src/ndf/domains/relay/wrapper.py` の `_on_wait_like`（1 つの質問は 1 回だけ転送する） |
| **マージした後の触る場所の解放** | レーンの最後の作業が終わるまで触る場所が比較に残り、早く空けるにはオーガナイザーが `ndf lanes set` を打っていた | `plugins/ndf/src/ndf/progress/lane/rules.py` の `_live_lanes`（未着手か実行中の作業を持つレーンを比べる） |
| **まとめたリリースの組み立てと結果の記録** | オーガナイザーが組み立て・承認資料・提示・回答・`ndf lanes release`・`ndf lanes answered` を順に打っていた | `parallel.md` の「まとめたリリース」。耐久ワークフローの手にリリースを組み立てるものは無い（上の `run_decide.py` の手の一覧） |
| **耐久ワークフローが動いているかの確認と起動し直し** | オーガナイザーが `ps` と記録を見て `ndf lanes start` を打ち直していた | `plugins/ndf/src/ndf/progress/plan/run.py` の `detach`（起動は `start` の 1 回だけで、落ちた後に起動し直すものが無い） |
| 利用者との会話・承認ゲートの質問・計画の変更の受け付け | オーガナイザー | `parallel.md` の「手順」「レーンをまたぐ変更」 |

要求仕様の「今の姿」は、まとめたリリースの組み立てを耐久ワークフローが行っていると書いている。11 系のコードでは上の表のとおりオーガナイザーが手で打っており、この設計は表の状態を出発点にする。

設計承認ゲートの承認は、これまでも設計 PR へのコメントの証跡（マーカー `ndf:merge-approval`）として残っていた。マージのコマンドはその証跡を読んでいた（`plugins/ndf/src/ndf/core/merge_approval.py`）。リリース承認ゲートの証跡（`ndf:release-approval`）と同じ形である。どちらの承認ゲートも、利用者の回答を受ける入力は `AskUserQuestion` だった。

## 文脈と制約

- 承認ゲートは設計承認ゲートとリリース承認ゲートの 2 つのままにする（要求仕様の前提 3）。承認を確定するのは人だけである（プロジェクト MVV の Value 15）
- 1 台の中だけの仕組みは最小にとどめ、計画の外にセッションを足さない（要求仕様の「決まったこと」の 1）
- 耐久ワークフローの分岐は、耐久ステップの結果だけで決める。時刻・外のコマンド・ファイルを読むのは耐久ステップである（`run_decide.py` は DB も時計も読まない純粋な関数）
- 並列の計画は中継を `ndf relay` の CLI だけで呼び、中継は計画の設定を読まない
- hook の guard は標準ライブラリだけで書き、締め切りの中で終える。hook は回答を待てない
- 読み手役の確認の記録を調べる検査（#4285 https://github.com/devbasex/ai-plugins/issues/4285 ）は、guard `reading-check` として既に main にある。この設計は検査の規則を変えない
- 次の 2 つの変更は、設計が main にあり、実装はまだ無い。`grep -rn "touches_overlap\|touches_found" plugins/ndf/src` は 0 件だった（2026-11-29）
  - 触る場所をファイル単位にして設計から決める変更（#4295 https://github.com/devbasex/ai-plugins/issues/4295 ）
  - 工程をフェーズに分けて排他を掛ける変更（#4050 https://github.com/devbasex/ai-plugins/issues/4050 ）
- 次の 2 つの不具合は、この設計では直さない
  - 耐久ワークフローが例外で落ちたまま起動できない不具合（#4298 https://github.com/devbasex/ai-plugins/issues/4298 ）
  - CHANGELOG に出し済みの PR が混ざる不具合（#4279 https://github.com/devbasex/ai-plugins/issues/4279 ）
- 普及のフェーズまで後方互換を求めない（Value 4）。今あるサブコマンドは残すが、手順書は新しいコマンドへ書き換える

## 解き方の全体像

```mermaid
graph TD
    U[利用者] -->|会話と承認| O[オーガナイザーのセッション]
    O -->|回答を 1 コマンドで記録・<br/>計画の変更| P[計画のステートマシン]
    K[見守りプロセス<br/>ndf lanes keep] -->|起動し直す・<br/>新しいバージョンへ移す| W[耐久ワークフロー<br/>ndf lanes run]
    W -->|回答の返送・触る場所を外す・<br/>既定の順序・リリースの組み立て| P
    W -->|起動する・回答を渡す| L[レーンのラッパーと conductor]
    L -->|区分つきの質問・リリースのリクエスト・<br/>自分で決めた質問の記録| P
```

- この設計では、オーガナイザーは回答を `ndf lanes answer` の 1 コマンドで記録するだけにする。レーンへの返送とリクエストのクローズは、耐久ワークフローが行う
- この設計では、区分の無い質問と、読み手役の確認の記録が無い質問は、レーンの中で hook の guard が拒否する。レーンの conductor は、区分を付け忘れていれば付けて出し直し、区分に当たらなければ自分で決めて `ndf lanes decided` で記録する。拒否が上限を越えて続く質問と、載せられない質問は、レーンの止まりとして知らせる
- この設計では、耐久ワークフローが、PR をマージしたスプリントの触る場所を外し、触る場所の重なりに既定の順序を付け、まとめたリリースを承認の質問の用意まで組み立てる
- この設計では、見守りプロセスが耐久ワークフローを子として起動し、落ちたら起動し直し、プラグインの新しいバージョンが入ったら新しいバージョンで起動し直す
- この設計では、外のオーガナイザー（Factory のランナーなど）の下のレーンが、重なりと停止の知らせ、自分の触る場所の今の値と `after` の案をファイルで書く

## ドメインモデル

この章の不変条件の番号（I1〜I11）は、この文書の中だけの番号である。今ある計画の検査は「計画の検査の I13」のように呼び分ける。

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| NDF の並列開発計画（`ndf-parallel`） | 計画・レーン・レーンの作業・リクエスト・触る場所・見守りプロセス |
| NDF の中継（`ndf-relay`） | ラッパー・質問シグナルファイル・ラッパーの状態 |

並列開発計画が顧客、中継が供給者の関係（顧客 / 供給者）である。並列開発計画は中継の CLI（`ndf relay`）の結果だけを読み、中継は計画のステートマシンを読まない。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 計画 | 計画のステートマシンの書き込み（`ndf.progress.plan`）。仕事ごとの書き込み元は下の表 | 計画 | レーン・リクエスト | 触る場所・`after`・回答 |
| レーン | レーンのステートマシンの書き込み（`ndf.progress.lane`） | レーン | レーンの作業 | レーンの作業への回答 |

この設計では、仕事ごとの書き込み元を 1 つにする（不変条件 I9）。仕事は、事象と、その中身（`rule`・リクエストの種類）の組で分ける。そのため、`lane_changed`・`request_opened`・`request_closed` のように、1 つの事象に複数の書き込み元があるものは、事象の定義（`progress.json` の `actors`）に書き込み元を並べる。この設計で足す・変える分は次のとおりである。

| 仕事 | 書き込み元 | 事象 |
| --- | --- | --- |
| 回答を記録する | オーガナイザー（`ndf lanes answer`） | `request_answered`（新設）と、レーンの `row_answered` |
| まとめたリリースの結果をリクエストごとに記録する | 耐久ワークフロー | `release_recorded`（新設）と、レーンの `row_answered` |
| 回答をレーンへ渡したことを記録する | 耐久ワークフロー | `answer_delivered`（新設） |
| 返送を終えたリクエストを閉じる | 耐久ワークフロー | `request_closed`（今の事象） |
| 結果を記録し終えた `release_ready` を閉じる | 耐久ワークフロー | `request_closed` |
| 回答せずに閉じる（`delivery_failed`・`release_stuck`・`release_leftover`・組み直す `release_ready`・形の番号の違いを知らせる `run_down`、今の `ndf lanes release`） | オーガナイザー（`ndf lanes request close`・`release`） | `request_closed` |
| 起動し直しをやめた知らせ（`run_down`）を閉じる | オーガナイザー（`ndf lanes start`） | `request_closed` |
| 触る場所を外す | 耐久ワークフロー | `touches_released`（新設） |
| 既定の規則で `after` を足す（`rule` を持つ） | 耐久ワークフロー | `lane_changed`（今の事象） |
| 既定の規則に当たらない `touches`・`after` の変更（`rule` を持たない） | オーガナイザー（`ndf lanes set`） | `lane_changed` |
| 区分の無い質問を自分で決めた記録 | レーンの conductor（`ndf lanes decided`） | `lane_decided`（新設） |
| 返送できない・リリースの提示の用意ができた・組み立てられない、の知らせ | 耐久ワークフロー | `request_opened`（今の事象。種類を足す） |
| 耐久ワークフローを起動し直せない、の知らせ（種類 `run_down`） | 見守りプロセス | `request_opened` |

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 計画 | `ndf lanes answer` が回答を、耐久ワークフローがリリースの結果を記録したレーンのリクエストは、レーンが受け取った記録（`row_resumed`）ができるまで閉じない | 猶予の間に受け取った記録ができなければ、返送を上限の回数まで打ち直す。尽きたら開いたまま残し、種類 `delivery_failed` のリクエストで知らせる |
| I2 | 計画 | 1 つのリクエストへの回答の記録は 1 回だけである | 同じ回答の打ち直しは何も書かずに成功で返す。違う回答の打ち直しは断る |
| I3 | 計画 | 計画のレーンと外のオーガナイザーのレーンでは、区分の無い質問はリクエストにならない | guard が質問を拒否する。理由の先頭に「承認ゲート・レッドライン・費用・取り消せない操作などの区分に当たるなら、区分を付けて出し直す」を示し、当たらないときの決め方と記録の手段はその後に示す |
| I4 | 計画 | 計画のレーンの質問は、リクエストになるか、拒否されるか、レーンの止まりとして知らされるかのどれかで終わる | 載せられない質問は見回りごとに打ち直す。上限を越えたら、ラッパーが子を止めて状態を止まりにする。拒否が上限（同じ理由で続いた回数か、区分の無い質問の通算）を越えた場合も同じに止める |
| I5 | 計画 | 計画のレーンと外のオーガナイザーのレーンでは、guard `reading-check` が `no_record` か `head_moved` で拒否する区分つきの質問をリクエストにしない。同じ理由の拒否が続いた後に質問を通す今の緩め（`hook.deny-repeat`）は、どちらの理由にも当てない（決定 8） | guard が拒否し続け、上限を越えたら I4 の止まりにする |
| I6 | 計画 | PR のマージの記録があるスプリント（レーンの作業 1 件）は、計画の検査の I13（触る場所の重なり）の比較に入らない。外す単位はレーンではなくレーンの作業で、同じレーンの残りの作業は今のとおり比べる。工程「Pull Request」が終わっても、マージを先送りした記録（`metrics.merge: deferred`）だけなら外さない | 外した記録（`touches_released`）が無いレーンの作業は、今のとおり比べる |
| I7 | 計画 | 同じ計画の耐久ワークフローは 1 本、見守りプロセスも 1 本である | 2 本目は排他を取れず、何もせずに終わる |
| I8 | 計画 | 見守りプロセスは、計画が記録した形の番号（`format_check` が比べる 3 つ）が違うバージョンへ耐久ワークフローを移さない | 移さずに今のバージョンで続け、種類 `run_down` のリクエストで 1 回だけ知らせる（閉じた後も開き直さない） |
| I9 | 計画 | 仕事（事象と、中身の `rule`・リクエストの種類の組）ごとの書き込み元は 1 つである。耐久ワークフローが `after` を足すのは、既定の規則に当たる重なりの知らせに応えるときだけである | 事象の定義（`progress.json` の `actors`。複数を並べる事象がある）に無い書き込み元の書き込みは断る。仕事ごとの分担は、各コマンドと手が書く中身をテストで固定する |
| I10 | 計画 | 組み立て中・承認待ち・結果待ち（`release_ready` が開いている）のまとめたリリースは、1 つの計画に 1 本までである。組み立ての対象は、結果の記録（`release_recorded`）が無いリリースのリクエストだけである。承認の回答の記録が無いリリースはマージへ進まない | 2 本目は組み立てず、開いているリリースが終わるまでリリースのリクエストを残す。却下の後に残ったブランチの知らせ（`release_leftover`）が開いている間も組み立てない |
| I11 | 計画 | 区分つきの質問（承認ゲート・レッドライン・費用・取り消せない操作・規約への同意・人の操作・プロジェクトが足した区分）と `release_ready` への回答は、`--by human` を指定したときだけ記録する。`--by organizer` で記録できるのは、利用者に問わずにレーンへ戻す `returned`（差し戻し）だけである。`release_ready` には差し戻す先のレーンが無いので、`returned` を記録しない。組み直すときは `ndf lanes request close`（桁は `--level`）で閉じる。コマンドは、`--by human` を打ったのが人かどうかは確かめない（決定 3）。レーンの環境（`NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR` がある）から打った回答は記録しない。レーンの AI が、自分の送ったリクエストに回答できないようにするためである | `returned` でない `--by organizer`・`release_ready` への `returned`・レーンの環境からの `answer` は、何も書かずに断る |

### ドメインイベント

E1〜E11 は要求仕様の番号を引き継ぐ。E12 と E13 はこの設計で足す。

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | レーンがリクエストを送った | レーンのラッパー（質問）・レーンの `ndf progress`（リリース） | 耐久ワークフロー・オーガナイザー |
| E2 | リクエストの文を検査した | レーンの hook の guard `reading-check` | レーンの conductor（拒否の理由を受ける） |
| E3 | オーガナイザーが利用者へ問うた | オーガナイザー | 利用者 |
| E4 | 利用者が回答した | 利用者 | オーガナイザー |
| E5 | 回答をレーンへ返し、リクエストを閉じた | 耐久ワークフロー（回答の記録はオーガナイザーの `ndf lanes answer`） | レーンの conductor |
| E6 | レーンが区分の無い質問を推奨で決めて記録した | レーンの conductor（`ndf lanes decided`） | オーガナイザー（`ndf lanes status` で読む） |
| E7 | スプリントの PR がマージされた | レーンのスプリントの工程（「Pull Request」か、マージを先送りした場合はデプロイの `release-merge`） | 耐久ワークフロー |
| E8 | そのレーンの触る場所を外した | 耐久ワークフロー | 計画の検査（`ndf lanes set`・`lane add`） |
| E9 | 待っていたレーンが起動した | 耐久ワークフロー | レーンの conductor |
| E10 | 耐久ワークフローが落ちたか、新しいバージョンが入ったことを検知した | 見守りプロセス | 見守りプロセス |
| E11 | 耐久ワークフローを新しいバージョンで起動し直した | 見守りプロセス | 耐久ワークフロー |
| E12 | まとめたリリースの提示の用意ができた | 耐久ワークフロー | オーガナイザー |
| E13 | 触る場所の重なりに既定の順序を付けた | 耐久ワークフロー | 後にしたレーンの conductor |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| 計画のコマンド（`progress/plan/cli.py`・`progress/plan/__init__.py`） | サブコマンド `answer`（回答の記録）・`decided`（自分で決めた質問の記録）・`keep`（見守りプロセス）を足し、`request close` に桁の指定 `--level` を足す。`start` は `run` の代わりに `keep` を切り離して起動する。どのサブコマンドも、計画が動いているのに見守りプロセスが居なければ起動し直す（起動し直しをやめた後と、`start` の環境に認証の秘密の変数があった計画を除く。「見守りプロセス」） |
| 耐久ワークフローの判断（`progress/plan/run_decide.py`） | 手を 5 つ足す。返送（`Deliver`）・触る場所を外す（`Release`）・既定の順序を付ける（`Order`）・リリースを組み立てる（`Assemble`）・リリースの結果を記録する（`Settle`） |
| 耐久ワークフローの手（`progress/plan/run.py`） | 上の 5 つの手を耐久ステップとして打つ。観測に、スプリントの PR のマージの記録と、回答を記録したリクエストを足す |
| 返送（新設 `progress/plan/deliver.py`） | 回答の 1 行を組み立て、動いているラッパーへ `ndf relay answer` で渡す。渡せなければ、代わりに今の起動し直し（回答の後の `Launch`）で渡す。渡せたら `answer_delivered` を書く |
| 既定の順序（`progress/lane/rules.py`） | 重なりの知らせの組から、後にするレーンと足す `after` を決める純粋な関数。I6 の比較の除外もここに置く |
| まとめたリリースの組み立て（新設 `progress/plan/release_assemble.py` と、プランのテンプレート `contracts/templates/lanes-release.json`） | リリースのリクエストを 1 本にまとめるプランを流し、提示の用意ができたら結果を返す。承認の後は、`cd.workflow` のマージを起動し、マージと CD の結果を読んで各リクエストへ記録する。版上げの PR とブランチの片付けと、組み直しの桁の引き継ぎも持つ |
| 見守りプロセス（新設 `progress/plan/keep.py`・`progress/plan/keep_decide.py`） | 耐久ワークフローを子として起動し、終わり方と導入済みのバージョンを見て、起動し直す・移す・終わる・知らせるを決める。判断は純粋な関数に分ける |
| 質問の guard（`domains/hooks/guards/ask.py`・`reading_check.py`） | レーンでは、区分の無い質問を拒否する（I3）。読み手役の記録の無い質問を回数によらず拒否する（I5）。同じ理由の拒否が上限を越えたら、ラッパーへ止めるように知らせる。通した質問シグナルファイルに区分と検査の結果を載せる |
| 中継のラッパー（`domains/relay/wrapper.py`・`switch_decide.py`・`signals.py`・`cli.py`） | 載せられない質問を打ち直し、上限を越えるか guard の拒否が上限を越えたら、子を止めて止まりにする（I4）。サブコマンド `ndf relay answer` と回答のシグナルファイルで、開いている質問へ回答を渡す。サブコマンド `ndf relay denials-reset` で、拒否の通算の回数を戻す。外のオーガナイザーのレーンでは、止まりを知らせのファイルに書く |
| 外のオーガナイザーとのファイル（`progress/plan/external.py`・`contracts/domains/ndf-files.json`・`entrypoints.json`） | 知らせ（`organizer-notice`）とレーンの今の値（`organizer-lane`）の行を足し、レーンの側の書き込みを持つ |
| 事象と上限のコントラクト（`contracts/workflow/progress.json`・`contracts/limits/`） | 事象 5 つと書き込み元を足す。上限 `parallel-run.keep`・`parallel-run.deliver`・`relay.lanes-ask` を足す・変える |
| 手順書（`skills/development-workflow/references/parallel.md`・`asking.md`・`parallel-checks.md`） | オーガナイザーの手作業を新しいコマンドの手順へ書き換える。レーンの側に、区分の無い質問を決めて記録する手順を足す |

```mermaid
graph TD
    subgraph オーガナイザー
        A[ndf lanes answer]
    end
    subgraph 計画の進行
        K[見守りプロセス] --> R[耐久ワークフローの判断と手]
        R --> D[返送]
        R --> G[既定の順序・触る場所を外す]
        R --> S[まとめたリリースの組み立て]
    end
    subgraph レーン
        H[質問の guard] --> X[中継のラッパー]
        C[ndf lanes decided]
    end
    A --> M[(計画のステートマシン)]
    C --> M
    R --> M
    X -->|ndf lanes question| M
    D -->|ndf relay answer| X
    X --> F[外のオーガナイザーとのファイル]
```

図に含めない要素は、事象と上限のコントラクトと手順書である。

## データ構造

計画のステートマシンは事象の追記だけで状態を持つ。この設計も追記だけを足し、今の値は事象から畳んで求める。既存の事象の形は変えないので、動いている計画の記録はそのまま読める。

| 事象 | 書き込み元 | ステートマシンの行のキー | 中身 | 空の値の意味 |
| --- | --- | --- | --- | --- |
| `request_answered`（新設） | オーガナイザー | リクエストのキー | `result`（回答の語）・`reason`・`by`（`human`。`result` が `returned` のときだけ `organizer`） | — |
| `answer_delivered`（新設） | 耐久ワークフロー | リクエストのキー | `via`（`screen` はラッパーが受け取った、`launch` は起動し直した） | — |
| `release_recorded`（新設） | 耐久ワークフロー | リクエストのキー | `result`（`released` か `rejected`）・`version`・`release`（リリース記録の PR）・`batch`（まとめたリクエストのキー）。`ndf progress` がレーンの回答として読む | `rejected` では `version`・`release` が空 |
| `touches_released`（新設） | 耐久ワークフロー | レーンの名前 | `row`（レーンの作業のキー）・`sprint_id` | — |
| `lane_decided`（新設） | レーンの conductor | レーンの名前 | `row`・`questions`（質問と選択肢）・`choice`（選んだ選択肢）・`reason` | `row` が空は、レーンの作業を特定できなかった記録 |
| `lane_changed`（今の事象） | オーガナイザー・耐久ワークフロー | レーンの名前 | 今の形に `rule`（既定の規則で足したときの規則の名前）を足す | `rule` が無いのは、オーガナイザーが決めた変更 |
| `request_opened`（今の事象） | 耐久ワークフロー・見守りプロセス | リクエストのキー | 種類 `delivery_failed`・`release_ready`・`release_stuck`・`release_leftover`・`run_down` を足す（下の「入出力のコントラクト」） | — |
| `request_closed`（今の事象） | 耐久ワークフロー・オーガナイザー | リクエストのキー | 今の形に `level`（`release_ready` を閉じて組み直すときの桁）を足す | `level` が無ければ、そのリリースで直前に指定された桁を保つ。指定が一度も無ければ CD の workflow の既定（patch） |

| 機能 | リクエスト | レーンの設定 | レーンの作業 |
| --- | --- | --- | --- |
| 回答の記録（`ndf lanes answer`） | U | — | U（回答を載せる） |
| 返送（耐久ワークフロー） | U（閉じる） | — | R |
| 触る場所を外す | — | U | R |
| 既定の順序 | U（閉じる） | U | R |
| 自分で決めた質問の記録 | — | C（記録を足す） | R |
| まとめたリリース | C・U | — | U（結果を載せる） |

耐久ワークフローの手を足すと、耐久の記録の呼び出しの順が変わる。`core/durable.py` の `FORMAT` は `ndf plan` を含むすべての耐久ワークフローが使い、計画も記録している（`lanes row start` が違いを断る）。そのため、この設計では `FORMAT` を上げない。代わりに、並列の進行の耐久ワークフローだけの番号を新しく持ち、その実行のアプリのバージョンと耐久ワークフローの ID に入れる。

- 番号が違うバージョンは、前の実行を回復せず、新しい ID の耐久ワークフローを始める。進みは計画とレーンのステートマシンから読み直す。失うのは、起動を試した回数などワークフローの中だけの値である
- `ndf plan` の実行と、計画が記録した形の番号は変わらない。この設計のバージョンへ入れ替えるときは、動いている計画を区切りで止め（`ndf lanes stop`）、入れ替えた後に `ndf lanes start` で続ける

## 入出力のコントラクト

### コマンド

| 名前 | 入力 | 出力 | 失敗の形 | 互換性 |
| --- | --- | --- | --- | --- |
| `ndf lanes answer <計画> <リクエスト> --result <回答の語> --reason <理由> --by human\|organizer`（承認ゲートの質問では、続けて下の「承認ゲートの質問の引数」） | 開いているリクエストのキーと回答。`--by` は省けない | 結果 JSON。承認ゲートの回答（今の `ndf answer` と同じ記録と証跡）・`request_answered`・`row_answered` を書いたこと。`release_ready` では今の `ndf release-steps answer --by user` と同じ証跡と `request_answered` | リクエストが無い・閉じている・違う回答が既にある（I2）・`--by` が無い・`returned` でない回答に `--by organizer`・`release_ready` への `returned`・承認ゲートの引数が足りないは、断って何も書かない。この設計では、レーンの環境（環境変数 `NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR` がある）から打った `answer` も、引数によらず断る（I11）。承認ゲートの回答か証跡が断られたら（HEAD が動いたなど）、その理由を返し、`request_answered` を書かない | `ndf answer`・`ndf lanes answered`・`ndf lanes request close` は残す。手順書は `answer` だけを案内する |
| `ndf lanes decided <スプリントのステートマシンの ID> --questions <JSON のファイル> --choice <選んだ選択肢> --reason <理由>` | 自分で決めた質問と選んだ選択肢 | 結果 JSON。`lane_decided` を書いたこと。書いた後に `ndf relay denials-reset` で拒否の通算の回数を 0 に戻す | そのスプリントを持つレーンの作業が無ければ断る | 新設 |
| `ndf lanes keep <計画>` | 計画の名前 | 計画が終わるまでフォアグラウンドで動き続ける。終わりに結果 JSON | 同じ計画の見守りプロセスが居れば、その pid を示して 0 で終わる（I7） | `ndf lanes run` は残し、見守りプロセスが子として打つ |
| `ndf lanes request close ... --level patch\|minor\|major`（引数を足す） | `release_ready` のキーと、組み直す桁 | 結果 JSON。閉じて桁を記録したこと | `release_ready` でないリクエストに付けると断る | `--level` の無い今の使い方は変えない |
| `ndf relay denials-reset <ラッパーの名前>` | ラッパーの名前 | 結果 JSON。区分の無い質問の拒否の通算の回数を 0 にしたこと | ラッパーが動いていなければ何もせずに成功で返す | 新設 |
| `ndf relay answer <ラッパーの名前> --tool-use-id <ID> --line <1 行>` | 開いている質問の ID と、会話へ入力する 1 行 | 結果 JSON。ラッパーが受け取ったこと | その ID の質問が開いていない・ラッパーが動いていないは `no_question` で断る | 新設 |

`ndf lanes answer` の `--result` に渡す語は、リクエストで決まる。

| リクエスト | `--result` の語 |
| --- | --- |
| 承認ゲートの質問 | `approved`・`rejected`・`request_changes` のうち、承認ゲートの結果の `routes` にあるキー（`ndf answer --result` と同じ） |
| `release_ready` | `approved` か `rejected` |
| ほかの質問 | 選んだ選択肢の文字列（今の `ndf lanes answered --answer` と同じ） |
| 利用者に問わずに戻す質問（どの区分でも。`release_ready` は除く） | `returned`。`--by organizer` で打ち、`--reason` に直してほしい点を書く。承認ゲートの回答も証跡も書かず、レーンは差し戻しとして受け取る |

**承認ゲートの質問の引数。** 承認ゲートの結果の `routes` が持つ値を、`ndf answer` と同じ名前の引数で受ける: `--gate`（質問の id）・`--head`・`--material-sha256`・`--body-sha256`・`--title-sha256`・`--presentation`（`routes` にあるもの）。利用者の回答で決まる引数も同じ名前で受けて `ndf answer` へ渡す: 変更要求の `--notes` と、設計承認で外す課題の `--drop`。オーガナイザーは、利用者に示した質問の `routes` の値をそのまま渡す。コマンドは足りない値を実行時の最新の HEAD や資料から埋めない。冪等のキーはリクエストのキーを使う。`release_ready` では、提示した HEAD と資料の SHA-256 をリクエストの中身から読む。

### リクエストの種類

| 種類 | 開く主体 | 中身 | オーガナイザーのすること |
| --- | --- | --- | --- |
| `delivery_failed` | 耐久ワークフロー | 元のリクエスト・レーン・試した回数・最後の失敗 | レーンの状態を見て原因を直し、`ndf lanes request close` でこのリクエストを閉じる。閉じると、耐久ワークフローが回数を 0 に戻して元のリクエストを返送し直す |
| `release_ready` | 耐久ワークフロー | まとめたリリースのリクエストのキーの並び・版上げの PR・承認資料のパス・質問のファイルのパス・提示した HEAD・資料の SHA-256 | 質問のファイルを 1 字も変えずに `AskUserQuestion`（質問の区分は `ndf-gate:2`）で利用者へ問うて、`ndf lanes answer` を打つ。耐久ワークフローが結果を記録し終えると閉じる。HEAD が動いて `answer` が断られた場合と、利用者が別の桁を指示した場合は、`ndf lanes request close`（桁は `--level`）で閉じる。閉じると耐久ワークフローが組み直す。HEAD が動いた場合は、ブランチの片付けの条件に当たらないので、組み直しの前に `release_stuck` が開く |
| `release_stuck` | 耐久ワークフロー | まとめたリリースのリクエストのキーの並び・止まったステップ・理由・作った版上げの PR とブランチ・計画が記録した HEAD（作っていれば）。片付けで止まった場合は、ブランチの今の HEAD も | 理由を直して閉じる。閉じると耐久ワークフローが組み立て直す。片付けで止まった場合は、下の「残ったブランチの扱い」を先に行う |
| `release_leftover` | 耐久ワークフロー | 承認されなかったリリースの版上げの PR・ブランチ・計画が記録した HEAD・今の HEAD・削除しなかった理由 | 下の「残ったブランチの扱い」を行って閉じる。閉じても組み直さない。開いている間、耐久ワークフローは次のまとめたリリースを組み立てない |
| `run_down` | 見守りプロセス | 理由（同じ失敗が続いた・形の番号が違う）・導入済みのバージョン・起動し直しをやめたか・最後の終了コード・`run.log` のパス | 起動し直しをやめた場合は、理由を直して `ndf lanes start` を打ち直す（`start` がこのリクエストを閉じる。`request close` では閉じられない）。形の番号が違う場合は、起動し直しをやめていないので、知らせを読んだら `ndf lanes request close` で閉じる。開いたままでは、全レーンが終わっても計画が完了しない。閉じた後は、今のバージョンのまま計画を終わりまで進める。新しいバージョンに変えるなら、閉じた上で `ndf lanes stop` で区切りまで止め、残りの作業で計画を作り直す |

`touches_overlap`（#4295 の設計が足す種類）の知らせは、既定の規則に当たれば耐久ワークフローが閉じる（決定 10）。

### 質問シグナルファイル

guard `ask-forward` が書く `question.json` に、質問の区分（`source`。`AskUserQuestion` の `metadata.source`）と、読み手役の記録の検査の結果（`reading`。`ok`・`unreadable`・`no_head`）を足す。`ndf lanes question` はこの 2 つをリクエストの中身へコピーする。オーガナイザーは、`reading` が `ok` でないリクエストを、検査を通っていない質問として読める。guard `reading-check` の結果と、レーンでの扱いは次のとおりである。

| 結果 | どういう場合か | レーンでの扱い |
| --- | --- | --- |
| `ok` | 同じ質問の記録があり、承認する PR の HEAD も記録と同じ | 通して書く |
| `unreadable` | 記録のファイルを開けない・新しいバージョンの行がある・リポジトリの名前が決まらないので、調べられない | 通して書く |
| `no_head` | 記録はあるが、承認する PR の HEAD を手元で読めないものがある | 通して書く |
| `no_record` | 同じ質問の記録が無い | 拒否する |
| `head_moved` | 記録の後に、承認する PR の HEAD が変わった | 拒否する |

回答のシグナルファイル `answer.json`（新設。`ndf relay answer` が書き、ラッパーが読む）は、`tool_use_id`・`line`・`at` を持つ。

### 外のオーガナイザーとのファイル

| id | パス | 書き込み元 | 項目 | 書く時点 |
| --- | --- | --- | --- | --- |
| `organizer-notice`（新設） | `notices/<id>.json` | レーンの側（`ndf progress` と中継のラッパー） | `kind`（`touches_overlap` か `lane_stalled`）・`id`・`lane`・`with`（重なった相手のレーン。停止では空の並び）・`files`（重なったファイル。停止では空の並び）・`detail`・`at`・`ndf_version` | 重なり: 自分の今の値を書いた直後に、ほかのレーンの今の値と比べて重なったとき。停止: ラッパーの状態が止まりになったとき |
| `organizer-lane`（新設） | `lanes/<レーン>.json` | レーンの側（`ndf progress`） | `lane`・`sprint_state`・`touches`（今の触る場所。外した後は空の並び）・`after_proposed`（レーンが出す `after` の案。無ければ空の並び）・`at`・`ndf_version` | スプリントの PR を作った・更新した時点（触る場所は PR が変えたファイル）と、マージした時点（空の並び） |

- `organizer-notice` は同じ `id` を上書きしない（今の `organizer-request` と同じ書き方）。`id` は中身から決め、打ち直しで同じ値になる
- `organizer-lane` はレーンごとの今の値で、変わるたびに一時ファイルからの置き換えで書く
- 外のオーガナイザーの下では計画のステートマシンが無いので、`after` を確定するのは外のオーガナイザーである。レーンが書くのは案（`after_proposed`）だけである。レーンは、既定の規則で自分が後になる重なりを見つけたとき、相手のレーンを `after_proposed` に載せ、知らせにも同じ組を載せる。レーンはこの案で自分から待たない。待たせるかどうかは外のオーガナイザーが決める
- どちらの行も、エントリポイントの表（`entrypoints.json` の `file-organizer` の `files`）へ足す

## 処理の流れ

### 回答の返送

```mermaid
sequenceDiagram
    participant O as オーガナイザー
    participant P as 計画のステートマシン
    participant W as 耐久ワークフロー
    participant L as レーンのラッパー
    O->>P: ndf lanes answer（回答の記録）
    W->>P: 観測（回答か結果を記録した未返送のリクエスト）
    W->>L: ndf relay answer（同じ質問が開いているとき）
    alt 受け取った
        L->>L: 同じ会話へ回答の 1 行を入力
    else no_question・失敗
        W->>L: 回答の後の起動し直し（今の Launch）
    end
    W->>P: 渡したことを記録（answer_delivered）
    Note over W,L: 猶予の間は打ち直しも起動し直しもしない
    L->>P: ndf lanes row resumed（conductor）
    W->>P: リクエストを閉じる
    Note over W,P: 上限の回数まで返送できなければ delivery_failed を開く
```

この設計では、返送と、今ある起動し直しが重ならないように、次のように分ける。

- 今の判断は、回答が載って（`row_answered`）受け取った記録（`row_resumed`）が無い行を、そのまま起動し直す（`run.py` の `snapshot_of` の `answered`）。この設計では、回答か結果を記録した開いたリクエスト（`request_answered`・`release_recorded`）を持つ行を、この `answered` から外し、返送だけが扱う。`delivery_failed` が開いている間も外したままにする。手順書に残る `ndf lanes answered` だけで回答した行は、今のとおり起動し直す
- 耐久ワークフローは、ラッパーが受け取るか起動し直しができたら、`answer_delivered` を書く。そこから猶予の秒（上限 `parallel-run.deliver` に置く）の間は、打ち直しも起動し直しもしない。猶予を過ぎても `row_resumed` が無ければ、失敗の 1 回に数えて返送し直す
- 会話へ入力する 1 行には、回答とリクエストのキーに加えて、最初に `ndf lanes row resumed <スプリントのステートマシンの ID>` を打ち、その後にスプリントを続けるという指示を入れる。続け方は今の起動し直しの入力と同じで、スプリントは `ndf progress next`、開発ループの行は `ndf loop get <レーン>` を読む

### 質問のルート

```mermaid
graph TD
    Q[レーンの AskUserQuestion] --> C{区分があるか}
    C -->|無い| D[guard が拒否<br/>区分に当たるなら付けて出し直す<br/>当たらなければ決めて<br/>ndf lanes decided]
    C -->|ある| R{読み手役の記録の検査}
    R -->|no_record・head_moved| B[guard が拒否<br/>読み手役に読ませて出し直す]
    B -->|拒否が上限を越えた| ST
    D -->|拒否が上限を越えた| ST
    R -->|ok・unreadable・no_head| S[シグナルファイルへ書く]
    S --> T{ndf lanes question}
    T -->|載った| OK[リクエスト]
    T -->|失敗| RT[見回りごとに打ち直す]
    RT -->|上限を越えた| ST[子を止め、止まりとして知らせる]
```

拒否の上限と止めた後の扱いは次のとおりである。

- guard は、同じ起動の中で続いた拒否を理由ごとに数える。上限（`relay.lanes-ask` に足す `denials`）を越えたら、拒否した質問を中継のシグナルファイルに書く。ラッパーはそれを読んで子を止め、状態を止まりにする
  - 区分の無い質問は、同じ文の質問を出し直した回数を数える。別の質問の拒否は足さない
  - 区分の無い質問は、これとは別に、文が違っても足す通算の回数も数える。文を少しずつ変えた出し直しを止めるためで、上限は `relay.lanes-ask` に足す `denials_total`（`denials` より大きい値）である。`ndf lanes decided` が記録するか、区分つきの質問が guard を通れば 0 に戻す。外のオーガナイザーのレーンの戻し方は次の項目に書く
  - 外のオーガナイザーのレーンには `ndf lanes decided` が無い。この設計では、拒否の理由に、決めたことを報告に書いた後で `ndf relay denials-reset "$NDF_RELAY_NAME"` を打つ手順を示す。このコマンドでも通算の回数は 0 に戻る。同じ手順はレーンの手順書（`asking.md`）にも書く
  - 読み手役の記録で拒否した質問（`no_record`・`head_moved`）は、文を直して出し直すので文が違っても数える。区分つきの質問が 1 回でも guard を通れば 0 に戻す
- 止めるとき、ラッパーは質問の中身と会話の ID を記録の保存先に残し、そのパスを止まりの理由に入れる。理由は今の `lane_stalled` に載ってオーガナイザーへ届く
- 載せられなかった質問は、子を止めた後もラッパーが同じ間隔で載せ直す。載ればリクエストになり、回答は返送の起動し直しでレーンへ届く
- 拒否が続いた質問はリクエストにしない。オーガナイザーは質問と理由を利用者へ伝え、原因を直して `ndf relay restart <レーン>` で起動し直す

### 見守りプロセス

```mermaid
stateDiagram-v2
    [*] --> 起動: ndf lanes start か、ほかのサブコマンドが起動する
    起動 --> 見回り: 耐久ワークフローを子として起動した
    見回り --> 終わり: 子が計画の終わりで終わった
    見回り --> 待ち: 子が異常に終わった
    待ち --> 起動: 間隔を置いた
    待ち --> 知らせ: 同じ失敗が上限の回数続いた
    見回り --> 移行: 導入済みのバージョンが子と違い、計画の形の番号が同じ
    移行 --> 起動: 子を止め、新しいバージョンへ置き換わった
    見回り --> 知らせ: 導入済みのバージョンの計画の形の番号が違う
    知らせ --> 見回り: 形の番号の違いを 1 回知らせた（今のバージョンで続ける）
    知らせ --> 終わり: 起動し直しをやめた
    終わり --> [*]
```

- 起動し直しの間隔は、初めの値から上限まで倍々に広げる（上限 `parallel-run.keep` の `seconds`・`max_seconds`・`attempts`）
- 計画の終わりは、今の耐久ワークフローの終わりの語（完了・区切りで止めた・中止・中止を起動できなかった）で見分ける
- 見守りプロセスが落ちたときは、`ndf lanes` のサブコマンド（オーガナイザーの `status`・`wait`・`answer`、レーンの conductor の `row`、ラッパーの `question`）が起動し直す
- 起動し直しをやめたことは、開いた `run_down`（起動し直しをやめた印を持つ）として計画に残る。このリクエストが開いている間、サブコマンドは見守りプロセスを起動しない。起動するのは `ndf lanes start` だけである
- `start` は、打った作業場所と、認証と設定の保存先を指す環境変数の値を、計画の記録の保存先に残す。このファイルは、持ち主だけが読み書きできる権限（0600）で作る。サブコマンドが起動し直すときは、呼び出し元の作業場所を使わず、この作業場所を使う。環境変数は、次のように作る
  1. 呼び出し元の環境から、中継とセッションの変数（`NDF_RELAY_*`・`NDF_ORGANIZER_DIR` など）を取り除く
  2. アカウントと認証と接続先の変数も取り除く。呼び出し元はレーンのことがあり、残すとレーンのアカウントを引き継ぐためである。対象は、`env.json` の `child` が `account-set`・`account-drop` の行、アカウントとキーの指定（`NDF_CLAUDE_ACCOUNT`・`NDF_CLAUDE_API_KEY_NAME`・`NDF_CLAUDE_API_KEY_GENERATION`・`NDF_CLAUDE_KEY_ACCOUNT`）、従量の接続で比べる変数（`account_registry.METERED_CHECKED`）、下の「残す変数」である
  3. `start` で残した値を入れる。`start` の時点で未設定だった変数は、取り除いたままにする
- 残す変数は、次の 2 つに限り、ほかは保存しない。1 つは、環境変数のコントラクト（`contracts/domains/env.json`）に持たせる固定の一覧で、最初の中身は `CLAUDE_CONFIG_DIR`・`NDF_SHARED_CONFIG_DIR`・`CODEX_HOME`・`NDF_STATE_HOME`・`XDG_STATE_HOME`・`XDG_CONFIG_HOME`・`GH_CONFIG_DIR`・`NDF_CLAUDE_ACCOUNT` である。もう 1 つは、従量の接続で比べる変数のうち秘密でないもの（提供元の選択・接続先・地域など。`METERED_CHECKED` から `SECRET_ENV` を除く）である。`GH_TOKEN` のように値そのものが秘密の変数は、どちらにも入れない
- 秘密の値は残せない。そのため、`start` の環境に Claude の認証の秘密の変数（`ANTHROPIC_API_KEY` など。`SECRET_ENV` と、`account-drop` の秘密の行）があった計画では、その名前だけを記録し、サブコマンドは見守りプロセスを起動し直さない。違う認証と課金先でレーンが起動しないようにするためである。サブコマンドは結果の `warnings` に、利用者の環境で `ndf lanes start` を打ち直すことを載せる。`wait` は知らせが無くても、この警告を持って返る
- 形の番号が違う間に子が落ちたら、見守りプロセスは自分の（今の）バージョンで起動し直す。今のバージョンの保存先が消えていて起動できなければ、起動の失敗として数え、上限で起動し直しをやめる

### まとめたリリース

耐久ワークフローが組み立てるのは、リリースの設定（`.ndf/project.json` の `branch_strategy.release`）が次のすべてに当たるリポジトリだけである。

- CD の workflow（`cd.workflow`）を持つ
- 承認の対象が版上げの PR である（`approval.target: release_pr`）
- 承認を証跡で取る（`approval.via: gate`）
- マージするのは NDF である（`merge.actor: ndf`）
- リリース方式が `release_branch` でない。この方式は、組み立てに集めるスプリントブランチの指定（`units`）が要る
- バージョン番号を持つ（`version_store.kind` が `none` でない）

どれかに当たらないリポジトリでは、組み立てず、今の手順（`parallel.md` の「まとめたリリース」）のままオーガナイザーが進める。

1. 耐久ワークフローは、組み立ての対象のリクエストがあれば、組み立てのプラン（`lanes-release`）を流す（I10）。対象は、開いたリリースのリクエストのうち、結果の記録（`release_recorded`）が無いものである。出し終えたか却下されたリクエストは、返送が済むまで開いたままだが、対象にしない。組み立て中・承認待ち・結果待ちのリリースか、開いた `release_stuck`・`release_leftover` がある間は流さない
2. プランは次の順にステップを打つ
   1. 前の版上げの片付け: 組み直しで前の版上げの PR かリリースブランチが残っていれば、下の「版上げの PR とブランチの片付け」を行う
   2. 組み立ての起動: `cd.workflow` を `step=assemble` で起動する。桁は、下の「組み直しの桁」で決める
   3. 版上げの PR を待つ
   4. CHANGELOG の組み直し: worker が版上げの PR のブランチで CHANGELOG の本文を書き、コミットして push する。このステップは常に要る。`assemble` が書くのは見出しと PR の題だけで、利用者向けの本文と移行の手順は、各 PR の本文の「利用者向けの変化」「移行の手順」「置き換える箇条」から組み直すためである（`release` の `release-steps.md` の「CHANGELOG の本文」）。#4279 が直るまでは、同じステップで、出し済みの PR の混入も取り除く。HEAD が動くので、承認資料より前に置く
   5. 手引きに沿った書き足し: リリースの手順の設定（`.ndf/release.json`）で、本番の組み立てで流す手順（`stage: production`）に手引き（`steps[].guide`）があれば、worker が版上げの PR のブランチで手引きを読み、判断の要る部分を書き足して、コミットして push する。`assemble` は手引きを読まないためである（`release` の `release-steps.md`）。手引きを持つ手順が無ければ、worker を起動せずに次へ進む。HEAD が動くので、これも承認資料より前に置く
   6. 承認資料の用意
   7. `ndf document-rebuild gate --gate release`
   8. `ndf records reading check`
   9. `ndf release-steps present`
3. プランが終わると、耐久ワークフローが `release_ready` のリクエストを開く。途中で止まれば `release_stuck` を開く
4. オーガナイザーは利用者へ問うて、`ndf lanes answer --by human` を打つ。このコマンドがリリースの承認の証跡を書く（今の `ndf release-steps answer --by user`）
5. 承認なら、耐久ワークフローは `cd.workflow` を `step=merge`（`pr` は版上げの PR の番号）で起動し、マージと CD の結果を待つ。配布するテンプレートの workflow は承認のコメントでは起動しないためである。承認のコメントで先にマージされていた場合、この起動はマージ済みの PR の記録を補うだけで終わる。承認されなければ `rejected` とする。どちらの場合も、まとめた各リクエストへ `release_recorded` を書き、それぞれのレーンの作業へ回答を載せる。記録し終えたら `release_ready` を閉じる。この時点では各リクエストを閉じない。`rejected` では、その後に版上げの PR とブランチを片付ける。片付けに失敗しても、記録は残り、組み直さない
6. 各リクエストは、返送してレーンが受け取った記録（`row_resumed`）ができてから閉じる（I1）。返送の失敗は、質問の回答と同じに `delivery_failed` で知らせる

**版上げの PR とブランチの片付け。** `assemble` は、同じ名前のリリースブランチか開いたリリースの PR があると失敗する。そこで耐久ワークフローは、`rejected` を記録して `release_ready` を閉じた後と、組み直しの組み立ての前に、次の順で片付ける。

1. 版上げの PR が開いていれば閉じる
2. リリースブランチを削除する。削除するのは、この計画の組み立てが作ったブランチで、PR がマージされておらず、ブランチの先頭が計画の記録した HEAD と同じ場合だけである。閉じた PR がコミットを持ち続けるので、ブランチは戻せる
3. 条件に当たらないブランチは削除しない。組み直しの前なら `release_stuck`、`rejected` の後なら `release_leftover` を開き、ブランチ名・計画が記録した HEAD・今の HEAD・理由を載せる

どの PR・ブランチ・HEAD を片付けるかは、`release_ready` と `release_stuck` の中身から読む。計画が記録した HEAD は組み立てと提示の時点の値のままにし、ブランチの今の HEAD で置き換えない。置き換えると、後から積まれたコミットを誰も確かめないまま削除できてしまう。

**残ったブランチの扱い。** オーガナイザーは、記録の HEAD より後に積まれたコミットを利用者に示し、ブランチを削除してよいかを問う（`ndf-ask:redline:C4`）。リリースに含めたいコミットは、先にベースブランチへ入れる。承認されたらブランチを削除し、リクエストを閉じる。次の片付けは、ブランチが無ければ何もせずに組み立てへ進む。削除せずに `release_stuck` を閉じると、同じ理由でまた開く。

**組み直しの桁。** `release_ready` を `--level` を付けて閉じると、その桁を、まとめた各リクエストの結果を記録するまで使う。その後に `--level` を付けずに閉じて組み直しても（`release_stuck` を含む）、桁は変わらない。指定が一度も無ければ、workflow の既定の patch である。

## 決定の記録

決定 1〜12 は [issue-4304-design-decisions.md](./issue-4304-design-decisions.md) にある。

## 影響と危険

- **働く範囲**: NDF を導入したすべてのリポジトリの並列の計画。見守りプロセスと返送は 1 台の中で働く。外のオーガナイザーの下では、質問の guard・ファイルの書き込みだけが働く
- **プロジェクトごとに違うもの**: リリースの組み立て方は、設定（`.ndf/project.json` の `branch_strategy.release`）から読む。書き足しの手引きは、リリースの手順の設定（`.ndf/release.json` の `steps[].guide`）から読む。上限は `contracts/limits/` の値で、引数は足さない
- **当たるモード**: オーガナイザーはモードを持たない。レーンのスプリントのモードは変えない
- **同じファイルを触る別の変更**: #4295 と #4050 の実装が `progress/plan/run.py`・`run_decide.py`・`progress/lane/rules.py`・`progress.json`・`parallel.md` を変える。先にマージされた側に合わせて直す。決定 10 の規則は #4295 の知らせの形（`reorderable`・`design_files`）に依存し、その形が実装で変われば合わせる
- **壊れうる箇所と扱い**:
  - 子を止めて同じ会話を続けたとき、開いていた質問の扱いは実機で確かめていない。実装の最初に確かめ、続けられなければ起動し直しだけにする（決定 5 の代わりの手段）
  - 見守りプロセスが移行で子を止めるのは、耐久ステップの途中のことがある。耐久の記録は最後に終えたステップから続くので、起動の耐久ステップが二重に起動しないこと（今の「済んだ起動を打ち直さない」）をテストで縛る
  - この設計では、レーンで質問の拒否を緩めない（決定 8）。そのため、読み手役の記録を作れない質問を出し続けるレーンは進めなくなる。拒否の出し直しの間は出力が続き、今の静かな時間による止まりの判定に当たらないので、拒否の回数の上限で止めて知らせる
  - 並列の進行の耐久ワークフローの番号が変わると、前の実行は回復せず、新しい実行が始まる。起動を試した回数は 0 に戻る。この設計のバージョンへの入れ替えの手順は `parallel.md` に書く

要求仕様の役割の表（16 個）のうち、この設計で作らないものは次のとおりである。

| 役割 | 扱い | 理由 |
| --- | --- | --- |
| 7・8（変えたファイルを拾う・設計から触る場所を置き換える） | #4295 の設計が持つ | 要求仕様の「含まない」 |
| 11 のうち、止まった原因の分類（本文で問うて止まる・英語で出力する） | 作らない。止まりの検知は今の `lane_stalled` のままにする | 応答の文から原因を機械で決める規則が無い |
| 13（動いている途中のラッパーのバージョンの入れ替え） | 作らない。レーンの作業の切れ目と回答の返送の起動し直しでは、今も導入済みのバージョンから起動する（`progress/lane/launch.py` の `installed_entry`） | 動いている途中の入れ替えは作業を中断する |
| 15（起票）・16（引継ぎ文書を `ndf lanes status` から作る） | 作らない | 受け入れ条件に無く、進行を止める原因でもない |

「何が起きたか」の表の 4 つの手作業は、次のとおりになる（要求仕様の受け入れ条件 11）。

| 手作業 | コマンドで進むようになる手段 | オーガナイザーに残ること |
| --- | --- | --- |
| リリース（01:12〜01:22） | 耐久ワークフローが組み立てから承認の質問の用意までを進め、承認の後の記録と返送も行う（決定 11）。CHANGELOG の本文の組み直しは worker のステップが行う（混入した出し済みの PR を取り除く作業は、#4279 が直るまで） | リリース承認ゲートを利用者へ問うて、`ndf lanes answer` を打つ（承認ゲートの質問） |
| 触る場所の付け替え（01:20） | 設計で確定した触る場所への置き換えは #4295 の設計が、マージしたスプリントの触る場所を外すのはこの設計が受け持つ（決定 9） | 無し |
| 画面の質問への回答（01:30） | 区分の無い質問はレーンが決めて記録する（決定 6）。載せられない質問は打ち直し、上限で止まりとして知らせる（決定 7） | 止まりとして知らされたレーンの扱い（利用者との会話） |
| 実装を始めてよいかの判断（01:42〜01:55） | 実装のフェーズに入る手前の待ちは #4050 の設計が、重なりの知らせは #4295 の設計が受け持つ。順序はこの設計の既定の規則が付ける（決定 10） | `after` が輪になる組だけを決める（計画の変更の受け付け） |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | CD の workflow でリリースし、版上げの PR を証跡で承認して NDF がマージする。並列の計画を使う | 設計・設計の検査・cross-review・MVV 判定は変わらない。並列の計画では、回答の返送・触る場所の解放・リリースの組み立てが機械で進む | 無し |
| モバイルアプリ | `release_branch` の方式か、ストアへの提出など手で届ける経路を持つ | 同上。まとめたリリースは今の手順のままオーガナイザーが進める | 無し |
| 業務文書だけ | バージョン番号を持たない | 同上。まとめたリリースは今の手順のままオーガナイザーが進める | 無し |

### ai-plugins だけの事情

- 無し（リリースの組み立て方は設定から読み、ai-plugins の CD の workflow の名前をコードと既定に置かない）

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 見守りプロセス | 計画ごとに 1 本動き、耐久ワークフローを子として起動して、落ちたら起動し直し、プラグインの新しいバージョンが入ったら新しいバージョンで起動し直すプロセス（`ndf lanes keep`） | 追加（`ndf-parallel`） |
| 回答の返送 | オーガナイザーが記録した回答を、耐久ワークフローがレーンへ渡し、レーンが受け取った記録を見てリクエストを閉じること | 追加（`ndf-parallel`） |
| リリースの提示のリクエスト | 耐久ワークフローがまとめたリリースを承認の質問の用意まで組み立てた後に開く、オーガナイザーへ承認の質問を求めるリクエスト（`release_ready`） | 追加（`ndf-parallel`） |

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 受け入れ条件 1・I5 | 計画のレーンの会話（`NDF_RELAY_PLAN` を持つ）で、`no_record` と `head_moved` のそれぞれになる区分つきの質問を `hook.deny-repeat` の上限より多く出しても、毎回拒否され、質問シグナルファイルが書かれない。`ok`・`unreadable`・`no_head` の質問は、区分と検査の結果を持つリクエストになる | レーンでも回数で通すようにすると落ちる。`head_moved` だけ緩めると落ちる。拒否した質問を書くようにすると落ちる |
| 受け入れ条件 2・I1 | `ndf lanes answer` を 1 回打つと、回答が記録される。観測の後、同じ質問が開いているラッパーには `ndf relay answer` が、そうでないレーンには回答の後の起動し直しが打たれ、レーンが受け取った記録の後にリクエストが閉じる | 受け取った記録の前に閉じると落ちる。開いた質問のあるラッパーを起動し直すと落ちる。回答を記録した行に今の `answered` の起動の手が出ると落ちる。渡した後の猶予の間に打ち直すか起動し直すと落ちる。1 行から `ndf lanes row resumed` の指示を落とすと落ちる。返送を上限まで失敗させても `delivery_failed` が開かなければ落ちる |
| I2 | 同じ回答の打ち直しは事象を増やさず、違う回答の打ち直しは断られる | 2 回目を書くようにすると落ちる |
| I11・承認ゲートの引数 | 区分つきの質問（`ndf-ask:irreversible`・`cost` などを含む）と `release_ready` への `answer` は、`--by` が無いと何も書かず、`--by organizer` では `returned` のほかを断る。`returned` は承認ゲートの回答も証跡も書かない。`release_ready` への `returned` は断られる。承認ゲートの引数が足りないと断る。`--drop` は `ndf answer` へ渡り、外した課題が記録される。提示の後に HEAD を変えると、渡した `--head` との違いで断る | `--by` に既定の値を与えると落ちる。区分の一部で `organizer` の回答を通すと落ちる。`--drop` を捨てると落ちる。`release_ready` で `returned` を受け付けると落ちる。足りない `--head` を今の値で埋めると落ちる |
| I11・レーンからの回答 | `NDF_RELAY_PLAN` を持つ環境と `NDF_ORGANIZER_DIR` を持つ環境のそれぞれで、`ndf lanes answer`（`--by human` と `--by organizer`）を打つと断られ、事象も証跡も増えない | レーンの環境の確かめを外すと落ちる。片方の変数だけ見ると落ちる |
| I1・まとめたリリースの結果 | 結果の記録の後、返送に失敗させると、各リクエストは開いたまま残る。`delivery_failed` を閉じると返送し直す。`release_ready` は結果の記録の後に閉じる | 記録と同時にリクエストを閉じると落ちる。閉じた `delivery_failed` の後に返送し直さないと落ちる |
| まとめたリリースの起動と組み直し | 承認の記録の後に `step=merge` の起動が 1 回出る。組み直しでは、版上げの PR を閉じ、計画が作ったブランチを削除してから組み立てる。先頭が記録の HEAD と違うブランチは削除せず `release_stuck` になり、記録の HEAD は変わらない。そのブランチが無くなった後に閉じると組み立てへ進む。`rejected` では、片付けより先に `release_recorded` と `release_ready` のクローズが済み、削除できなければ `release_leftover` になる。それが開いている間と閉じた後に、却下したリリースを組み直さない。`--level minor` で閉じて組み直した後、`--level` なしで閉じても minor のままである（GitHub と workflow の呼び出しは差し替える） | 承認の後にマージを起動しないと落ちる。片付けずに組み立てると落ちる。条件に当たらないブランチを削除すると落ちる。記録の HEAD を今の値で置き換えると落ちる。片付けを記録より先にすると落ちる。却下したリリースを組み直すと落ちる。桁が patch に戻ると落ちる |
| まとめたリリースの手引き | 組み立てのプランは、`stage: production` の手順が `guide` を持つ設定では、承認資料の用意より前に、その手引きのパスを渡した書き足しのステップを持つ。`guide` が無い設定と `.ndf/release.json` が無い設定では、このステップの worker を起動しない（プランの組み立ての結果を確かめ、worker は起動しない） | `guide` を読まないと落ちる。手引きのパスをコードに書くと落ちる。書き足しを承認資料の後に置くと落ちる。`guide` が無いのに worker を起動すると落ちる |
| まとめたリリースの設定 | `approval.via: review`・`merge.actor: human`・`approval.target: production_pr`・`release_branch`・`version_store.kind: none`・CD の workflow 無しの設定では、組み立ての手が出ない | どれかで組み立てると落ちる |
| 受け入れ条件 3・I3 | 計画のレーンの会話と外のオーガナイザーのレーンの会話で区分の無い質問を出すと拒否され、シグナルファイルもリクエストもできない。拒否の理由は、区分を付けて出し直す案内が先頭にあり、決めて記録する案内がその後にある。`ndf lanes decided` が計画に記録を残す。レーンでない会話では、今のとおり通る | レーンで通すようにすると落ちる。区分の案内を落とすか後ろへ回すと落ちる。レーンでない会話で拒否すると落ちる |
| 受け入れ条件 4・I4 | `ndf lanes question` を失敗させ続けると、見回りごとに打ち直され、上限の後に子が止まり、ラッパーの状態が止まりになり、理由に質問の保存先が載る。止まった後に成功すれば、リクエストが 1 件だけできる。同じ理由の拒否が続いて `denials` を越えた場合も止まりになる。文を毎回変えた区分の無い質問は、通算が `denials_total` を越えると止まりになる。別々の区分の無い質問が 1 回ずつ拒否されて毎回 `ndf lanes decided`（外のオーガナイザーのレーンでは `ndf relay denials-reset`）で記録した場合と、拒否の後に区分つきの質問が通った場合は、止まりにならない（打ち直しと上限は、ラッパーと guard の判断の関数に回数を与えて確かめ、時間を待たない） | 打ち直さないようにすると落ちる。上限の後も子を動かし続けると落ちる。止まった後に載せ直さないと落ちる。打ち直しでリクエストが 2 件になると落ちる。回数を戻さないと落ちる。外のオーガナイザーのレーンの拒否の理由から `denials-reset` の手順を落とすと落ちる。通算を数えないと落ちる |
| 受け入れ条件 5・I6 | PR のマージの記録があるスプリントを観測すると `touches_released` が書かれ、同じ場所を触るレーンの追加と `ndf lanes set` が計画の検査の I13 に断られない。マージの記録の前と、工程「Pull Request」がマージを先送りして（`metrics.merge: deferred`）終わった後は断られる。先送りの後に `release-merge` が成功すれば外れる。同じレーンの残りの作業と開発ループは外れない | 外したスプリントを比較に入れると落ちる。工程の終わりだけで外すと落ちる。レーン全体を外すと落ちる |
| 受け入れ条件 6・I7・I8 | 見守りプロセスの判断の関数へ、子の終わり方と導入済みのバージョンを与えて確かめる（時間を待たず、子のプロセスを起動しない）。異常の終わりは間隔を置いた起動し直し、バージョンの変化は移行、計画の終わりは終了、計画の形の番号の違いは移らずに `run_down` を 1 回、同じ失敗が上限の回数続けば起動し直しをやめて `run_down` になる。やめた `run_down` が開いている間、サブコマンドは起動しない。起動し直しは、`start` で残した作業場所と変数を使う（起動の呼び出しは差し替える）。並列の進行の番号を変えても、`ndf plan` の実行のアプリのバージョンと計画の形の番号は変わらない | 終わり方を見ずに起動し直すと落ちる。形の番号を確かめずに移ると落ちる。やめた後に起動すると落ちる。形の番号の違いの `run_down` を閉じた後にもう一度開くと落ちる。呼び出し元の `cwd` を使うと落ちる。`durable.FORMAT` を上げると落ちる。排他を外すと落ちる |
| 見守りプロセスが残す環境変数 | `GH_TOKEN`・`GITHUB_TOKEN`・残す対象でない変数を持つ環境で `start` が残すファイルには、残す変数の値と、認証の秘密の変数の名前だけがあり、権限は 0600 である。残す変数は、どれも秘密でない | 環境をすべて保存すると落ちる。秘密の値を保存すると落ちる。権限を指定せずに作ると落ちる |
| 起動し直しの環境変数 | `start` で `CLAUDE_CONFIG_DIR` と `NDF_CLAUDE_ACCOUNT` が未設定の計画を、レーンのアカウントの値（設定ディレクトリ・`NDF_CLAUDE_ACCOUNT`・`ANTHROPIC_API_KEY`・接続先）を持つ環境から起動し直すと、起動の環境にそれらが無い。`start` で設定されていた値は、その値になる。`start` の環境に認証の秘密の変数があった計画では、起動の呼び出しが出ず、`warnings` に載る（環境を作る関数と判断の関数に値を与えて確かめ、子のプロセスを起動しない） | 未設定の変数に呼び出し元の値を残すと落ちる。`NDF_CLAUDE_ACCOUNT` か認証の変数を残すと落ちる。秘密の変数に頼る計画を起動し直すと落ちる |
| 受け入れ条件 7 | 外のオーガナイザーの保存先を持つレーンで、スプリントの PR を作ると今の値のファイルが、マージすると触る場所が空の今の値が、ほかのレーンの今の値と重なると重なりの知らせと `after_proposed` が、ラッパーが止まりになると停止の知らせが、表の項目どおりに書かれる。表に無い項目を持つファイルは書かれない | 項目を足す・欠くと落ちる。同じ `id` の知らせを上書きすると落ちる |
| 受け入れ条件 8・I9・I10 | 耐久ワークフローの判断の関数（`run_decide.decide`）へ、観測の結果を順に与え、返る手の並びを確かめる。この間、オーガナイザーのコマンドが書く事象は回答の記録のほかに足さない。それでも返送・触る場所を外す・リリースの組み立ての手が出る。組み立て中・承認待ち・結果待ちの間は 2 本目の組み立ての手が出ない。承認と却下のそれぞれで、`release_ready` を閉じた後、レーンが受け取る前（返送を待つ間と `delivery_failed` の間）の観測では、組み立ての手が出ない。承認の回答の記録が無い `release_ready` ではマージの結果を待つ手へ進まない。事象の定義に無い書き込み元の書き込みは断られる | 返送や解放をオーガナイザーのコマンドの中だけで行うと落ちる。2 本目を組み立てると落ちる。回答の記録を見ずに進むと落ちる。結果を記録したリクエストを、開いているという理由で組み立て直すと落ちる |
| 決定 10 | `after` が効くレーンを持つ重なりの知らせで、先に実装へ入る側が先になり、後の側に `after` が足されて知らせが閉じる。効くレーンが無い知らせは理由付きで閉じる。輪になる組は開いたまま残る | 輪になる `after` を書くと落ちる。効かないレーンに `after` を足すと落ちる |
| 受け入れ条件 9・10・11 | 設計承認ゲートで利用者がこの文書の決定 3・決定 1・「影響と危険」の 2 つの表を読んで判定する | — |
| 受け入れ条件 12 | 今のリリースの承認の証跡のテスト（`plugins/ndf/tests/domains/release/test_release_approval.py`）が通る。`ndf lanes answer --by human` が `release_ready` に書く証跡は、`ndf release-steps answer --by user` と同じ形になる | 証跡の行を変えると落ちる |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4304 | 実装する | — | `plugins/ndf/src/ndf/progress/plan/cli.py`、`plugins/ndf/src/ndf/progress/plan/__init__.py`、`plugins/ndf/src/ndf/progress/plan/run.py`、`plugins/ndf/src/ndf/progress/plan/run_decide.py`、`plugins/ndf/src/ndf/progress/plan/deliver.py`（新設）、`plugins/ndf/src/ndf/progress/plan/keep.py`（新設）、`plugins/ndf/src/ndf/progress/plan/keep_decide.py`（新設）、`plugins/ndf/src/ndf/progress/plan/release_assemble.py`（新設）、`plugins/ndf/src/ndf/progress/plan/external.py`、`plugins/ndf/src/ndf/progress/lane/rules.py`、`plugins/ndf/src/ndf/progress/lane/fold.py`、`plugins/ndf/src/ndf/progress/lane/types.py`、`plugins/ndf/src/ndf/progress/gate/release.py`、`plugins/ndf/src/ndf/core/durable.py`、`plugins/ndf/src/ndf/domains/hooks/guards/ask.py`、`plugins/ndf/src/ndf/domains/hooks/guards/reading_check.py`、`plugins/ndf/src/ndf/domains/relay/signals.py`、`plugins/ndf/src/ndf/domains/relay/wrapper.py`、`plugins/ndf/src/ndf/domains/relay/switch_decide.py`、`plugins/ndf/src/ndf/domains/relay/cli.py`、`plugins/ndf/contracts/workflow/progress.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/domains/entrypoints.json`、`plugins/ndf/contracts/domains/env.json`、`plugins/ndf/docs/contracts/env.md`、`plugins/ndf/contracts/hooks/guards.json`、`plugins/ndf/contracts/templates/lanes-release.json`（新設）、`plugins/ndf/contracts/limits/parallel-run.keep.json`（新設）、`plugins/ndf/contracts/limits/parallel-run.deliver.json`（新設）、`plugins/ndf/contracts/limits/relay.lanes-ask.json`、`plugins/ndf/docs/contracts/files.md`、`plugins/ndf/skills/development-workflow/references/parallel.md`、`plugins/ndf/skills/development-workflow/references/asking.md`、`plugins/ndf/skills/development-workflow/references/parallel-checks.md`、`docs/glossary/glossary.json`、`docs/glossary.md`、`plugins/ndf/tests/progress/test_plan.py`、`plugins/ndf/tests/progress/test_plan_run.py`、`plugins/ndf/tests/progress/test_plan_external.py`、`plugins/ndf/tests/progress/test_lane.py`、`plugins/ndf/tests/progress/test_plan_keep.py`（新設）、`plugins/ndf/tests/progress/test_plan_deliver.py`（新設）、`plugins/ndf/tests/progress/test_plan_release_assemble.py`（新設）、`plugins/ndf/tests/domains/relay/test_relay_wrapper.py`、`plugins/ndf/tests/domains/relay/test_relay_cli.py`、`plugins/ndf/tests/domains/hooks/test_reading_check.py`、`plugins/ndf/tests/domains/hooks/test_ask_forward_lane.py`（新設） |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| 2026-11-24 01:30 の質問がリクエストに載らなかった経路 | 当時のラッパーの記録（`log.jsonl`）を確かめていない。載せる呼び出しの失敗・今の子のものでないと判定された質問・中継の変数の名前を引けない場合の 3 つが、質問が画面に残りうる経路である。この設計はどの経路でも止まりとして知らせる形にする。画面に残る質問が 0 件になったかは、リリースの後の並列の計画の記録で分かる |
| 待ちの短縮の量 | オーガナイザーが問うている間に進んだ返送・解放・組み立ての件数と、レーンの待ちの長さは、リリースの後の並列の計画の `ndf lanes status` の記録で分かる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 記録と配送を分ける形・プロセスの起動し直し・1 本だけ動かす排他・PR の承認の形に、事実上の標準がある |
| 主要な製品 | 調べる | 承認を受ける画面と、質問へ機械で回答する手段を、使っている製品がどう持つかを比べる |
| ライブラリとサービス | 調べる | 見守りプロセスを自前で作る前に、使える監視の仕組みを比べる |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | Transactional outbox パターン | 状態の更新と送信を 1 つのトランザクションにできないとき、送るものを同じデータベースに記録し、別のプロセスが配送する | 回答の記録と返送を分ける（決定 4） | https://microservices.io/patterns/data/transactional-outbox.html （2026-11-29） |
| STD2 | systemd.service の `Restart=`・`RestartSec=`・`RestartSteps=`・`RestartMaxDelaySec=` | 異常に終わったサービスを起動し直し、間隔を倍々に広げて上限で止める | 見守りプロセスの起動し直しの間隔と、終わり方で起動し直すかを分ける形（決定 2） | https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html （2026-11-29） |
| STD3 | GitHub REST API の Pull Request のレビュー | レビューは `commit_id`（見たコミット）と `author_association`（書いた人の権限）を持つ | 承認を見たコミットに結び付ける形は、今の証跡が既に持つ。入力の経路としては採らない（決定 3） | https://docs.github.com/en/rest/pulls/reviews （2026-11-29） |
| STD4 | Kubernetes の Lease | 同じ役割のプロセスのうち 1 本だけを動かすために、期限付きの占有を使う | 1 台の中ではファイルの排他で足りるので、期限付きの占有は作らない（I7） | https://kubernetes.io/docs/concepts/architecture/leases/ （2026-11-29） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub Actions の環境の必須レビュアー | デプロイのジョブを、指定した人が Web の画面で承認するまで止める | 承認を受ける画面を製品の側に持つ形である。Factory では Web の画面が同じ役を持つので、1 台の中に別の入力の経路を足さない（決定 3） | https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments （2026-11-29） |
| PRD2 | Claude Code の hook | `PreToolUse` の hook は `AskUserQuestion` を拒否でき、`updatedInput` の `answers` で質問に回答できる。`defer` は `-p` の実行でだけ使える | 区分の無い質問の拒否に使う（決定 6）。回答の入力には使わない（決定 5） | https://code.claude.com/docs/en/hooks （2026-11-29） |
| PRD3 | DBOS のワークフロー | 中断したワークフローは最後に終えたステップから続く。例外で終わったワークフローは `ERROR` になり、回復しない。スケジュールは DBOS のプロセスが動かす | 移行で子を止めても続きから進む（決定 2）。例外で終わった落ち方は起動し直しで直らないので、知らせに分ける（#4298） | https://docs.dbos.dev/python/tutorials/workflow-tutorial ・ https://docs.dbos.dev/python/tutorials/scheduled-workflows （2026-11-29） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | systemd（サービスの監視） | 実行環境による | 確かめていない | 確かめていない | 無し | 満たさない。init が systemd でない実行環境では使えない（この開発環境の `ps -p 1 -o comm=` は `docker-init`） | STD2 の出典・`ps -p 1 -o comm=`（2026-11-29） |
| LIB2 | supervisor | 4.3.0 | BSD 系（repoze） | 2025-08-23 | 無し | 満たさない。常駐のデーモンと設定ファイルの導入が要り、デーモン自身の起動し直しが別に要る | https://pypi.org/pypi/supervisor/json （2026-11-29） |
| LIB3 | dbos（依存にある。スケジュールの機能） | 3.4.0（依存の固定）。最新は 3.7.0 | MIT | 2026-11-24（3.7.0） | 無し | 満たさない。スケジュールを動かすプロセスが、落ちた耐久ワークフローのプロセスと同じである | https://pypi.org/pypi/dbos/json ・`plugins/ndf/pyproject.toml`（2026-11-29） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| Pull Request の作成者が、自分の Pull Request をレビューで承認できるか | https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/reviewing-changes-in-pull-requests/about-pull-request-reviews | 取得できたが、作成者の承認についての記述を見つけられなかった。実際に承認のレビューを送る確かめは、外へ書き込むので行っていない |
| systemd のライセンスと最後のリリースの日付 | 試していない | 採らない候補で、判断に使わない |

調べた量: 候補 10 件・取得の試み 11 回。
