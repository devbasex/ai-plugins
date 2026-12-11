# 並列開発計画の進行管理を、オーガナイザーの手を待たずに進める

並列開発計画では、回答のレーンへの返送、マージした後の触る場所の解放、まとめたリリースの組み立て、耐久ワークフローの起動し直しを、
計画を進める耐久ワークフロー（`ndf lanes run`）と見守りプロセス（`ndf lanes keep`）が受け持つ。オーガナイザー（レーンから届く
リクエストを受ける conductor のセッション）に残るのは、利用者との会話、承認ゲートの質問、計画の変更の受け付けである。

**なぜこうするか。** 以前は上の仕事をオーガナイザーが手で打っていた。そのため、利用者へ問うている間（数分から数時間）と
オーガナイザーが不調の間は、どのレーンの進行管理も止まった。手順の決まった仕事は仕組みが進め、人の判断だけをオーガナイザーに残す
（[#4304](https://github.com/devbasex/ai-plugins/issues/4304)）。

| 何を読むか | 正本 |
| --- | --- |
| オーガナイザーの手順（知らせごとの 1 手・質問への回答・まとめたリリース・再開・バージョンの入れ替え） | `plugins/ndf/skills/development-workflow/references/parallel.md` |
| レーンが区分の無い質問を自分で決めて記録する手順 | `plugins/ndf/skills/development-workflow/references/asking.md` |
| コマンドの引数・結果の形、事象と書き込み元、上限の値 | `plugins/ndf/contracts/`（`schemas/io/`・`workflow/progress.json`・`limits/`） |
| 並列開発計画の全体（11 系より前の形を含む） | [ndf-parallel-organizer.md](ndf-parallel-organizer.md)。回答の配送とリリースの進め方は、この文書が新しい |

## 用語

用語の定義は [docs/glossary.md](../glossary.md) にある（正本は `docs/glossary/glossary.json`）。この文書が定義の元になる語は次の 3 つである。

| 用語 | 意味 |
| --- | --- |
| 見守りプロセス | 並列開発計画ごとに 1 本動き、計画を進める耐久ワークフローを子として起動して、落ちたら起動し直し、プラグインの新しいバージョンが入ったら新しいバージョンで起動し直すプロセス（`ndf lanes keep`） |
| 回答の返送 | オーガナイザーが記録した回答を、計画を進める耐久ワークフローがレーンへ渡し、レーンが受け取った記録を見てリクエストを閉じること |
| リリースの提示のリクエスト | 計画を進める耐久ワークフローがまとめたリリースを承認の質問の用意まで組み立てた後に開く、オーガナイザーへ承認の質問を求めるリクエスト（`release_ready`） |

## コンテキスト

| コンテキスト | 持つ語 | 関係 |
| --- | --- | --- |
| NDF の並列開発計画（`ndf-parallel`） | 計画・レーン・レーンの作業・リクエスト・触る場所・見守りプロセス | 顧客。中継の CLI（`ndf relay`）の結果だけを読む |
| NDF の中継（`ndf-relay`） | ラッパー・質問シグナルファイル・ラッパーの状態 | 供給者。計画のステートマシンを読まない |

## 構成要素

```mermaid
graph TD
    U[利用者] -->|会話と承認| O[オーガナイザー]
    O -->|ndf lanes answer・計画の変更| P[(計画のステートマシン)]
    K[見守りプロセス] -->|起動し直す・移す| W[耐久ワークフロー]
    W -->|返送・触る場所・順序・リリース| P
    W -->|起動・回答の入力| L[レーンのラッパーと conductor]
    L -->|区分つきの質問・リリースのリクエスト・自分で決めた記録| P
```

| 要素（`plugins/ndf/src/ndf/`） | 責務 |
| --- | --- |
| `progress/plan/cli.py`・`__init__.py` | サブコマンド `answer`・`decided`・`keep`、`request close --level`、`status` の形の番号。各サブコマンドの後に、見守りプロセスが居なければ起動し直す |
| `progress/plan/run_decide.py`・`run.py` | 耐久ワークフローの判断（純粋な関数）と耐久ステップ。手 `Deliver`・`Release`・`Order`・`Assemble`・`Settle` |
| `progress/plan/deliver.py` | 返送の対象の選び方、回答の 1 行、ラッパーへの受け渡し、記録とクローズ |
| `progress/plan/run_order.py`・`progress/lane/rules.py` | 重なりの既定の順序と、触る場所を比較から外す扱い |
| `progress/plan/release_assemble.py`・`release_ports.py`、`contracts/templates/lanes-release.json` | まとめたリリースの組み立て、承認の後のマージ、記録、片付け |
| `progress/plan/keep.py`・`keep_decide.py` | 見守りプロセスの本体と判断、起動し直しの環境 |
| `domains/hooks/guards/ask.py` | レーンの質問の拒否と、拒否の回数（当時は `reading_check.py` も触った。#5132 で外した） |
| `domains/relay/wrapper_ask.py`・`wrapper_answer.py`・`wrapper_notice.py`・`cli.py` | 質問の打ち直しと止まり、回答の入力、停止の知らせ、`ndf relay answer`・`denials-reset` |
| `progress/plan/external.py`・`progress/gate/lane_notice.py` | 外のオーガナイザーとのファイル |
| `contracts/domains/env.json` の列 `keeper` | 見守りプロセスが残す・数える・取り除く環境変数の一覧 |

依存の向きの都合で、`progress` は `domains` を import しない。環境変数の一覧は両方が `env.json` から読み、同じ一覧を 2 か所に持たない。

## 仕様

### 集約と書き込み元

集約は計画（根は計画。レーンとリクエストを持つ）と、レーン（根はレーン。レーンの作業を持つ）である。どちらも事象の追記だけで状態を持ち、
今の値は事象から畳んで求める。**仕事（事象と、中身の `rule`・リクエストの種類の組）ごとの書き込み元は 1 つ**にする。
2 つの主体が同じ仕事を打つと、進みが食い違うためである。

| 仕事 | 書き込み元 | 事象 |
| --- | --- | --- |
| 回答の記録 | オーガナイザー（`ndf lanes answer`） | `request_answered` とレーンの `row_answered` |
| 返送の記録と、返送を終えたリクエストのクローズ | 耐久ワークフロー | `answer_delivered`・`request_closed` |
| まとめたリリースの開始・起動・結果の記録 | 耐久ワークフロー | `release_assembly_started`・`release_dispatched`・`release_recorded` |
| 触る場所を外す・戻す | 耐久ワークフロー | `touches_released`・`touches_restored` |
| 既定の規則で `after` を足す（`rule` を持つ） | 耐久ワークフロー | `lane_changed` |
| 規則に当たらない `touches`・`after` の変更 | オーガナイザー（`ndf lanes set`） | `lane_changed` |
| 区分の無い質問を決めた記録 | レーンの conductor（`ndf lanes decided`） | `lane_decided` |
| `delivery_failed`・`release_ready`・`release_stuck`・`release_leftover` を開く | 耐久ワークフロー | `request_opened` |
| `run_down` を開く | 見守りプロセス | `request_opened` |

### 常に成り立つ条件

| # | 条件 | 破れたときの扱い |
| --- | --- | --- |
| I1 | 回答かリリースの結果を記録したレーンのリクエストは、レーンが受け取った記録（`row_resumed`）ができるまで閉じない。レーンの作業を特定できなかった回答は、画面へ渡せた時点で閉じる | 猶予の内に記録が無ければ返送を打ち直し、上限を超えたら開いたまま `delivery_failed` で知らせる |
| I2 | 1 つのリクエストへの回答の記録は 1 回だけである | 同じ回答の打ち直しは何も書かずに成功、違う回答は断る |
| I3 | 計画のレーンと外のオーガナイザーのレーンでは、区分の無い質問はリクエストにならない | guard が拒否する |
| I4 | 計画のレーンの質問は、リクエストになるか、拒否されるか、レーンの止まりとして知らされるかのどれかで終わる | 載せられない質問は打ち直し、上限を超えるか拒否が上限を超えたら質問の止まりにする |
| I5 | 読み手役の確認の記録が無い（`no_record`）か、確認の後に PR が変わった（`head_moved`）区分つきの質問はリクエストにならない。レーンでは、同じ拒否が続いても通さない | I4 の止まりにする |
| I6 | PR のマージの記録があるスプリントの作業は、触る場所の重なりの検査（計画の検査の I13）と観測の重なりの比較に入らず、既定の順序が足す `after` の起点にもならない。単位はレーンではなく作業である | 下の「触る場所を外す」 |
| I7 | 同じ計画の耐久ワークフローは 1 本、見守りプロセスも 1 本である | 2 本目は排他を取れず、何もせずに終わる |
| I8 | 見守りプロセスは、形の番号が違うバージョンへ耐久ワークフローを移さない | 今のバージョンで続け、`run_down` で 1 回だけ知らせる |
| I9 | 仕事ごとの書き込み元は 1 つである | `progress.json` の `actors` に無い書き込み元は断る |
| I10 | 組み立て中・承認待ち・結果待ちのまとめたリリースは、計画ごとに 1 本までである。承認の回答の記録が無いリリースはマージへ進まない | 2 本目は組み立てない |
| I11 | 区分つきの質問と `release_ready` への回答は `--by human` のときだけ記録する。`--by organizer` で記録できるのは、問わずにレーンへ戻す `returned` だけで、`release_ready` は `returned` を受けない。レーンの環境（`NDF_RELAY_PLAN` か `NDF_ORGANIZER_DIR`）からの回答は記録しない | 何も書かずに断る |

### 質問のルート

```mermaid
graph TD
    Q[レーンの AskUserQuestion] --> C{区分があるか}
    C -->|無い| D[guard が拒否: 区分を付けて出し直すか、決めて記録する]
    C -->|ある| R{読み手役の記録の検査}
    R -->|no_record・head_moved| B[guard が拒否]
    R -->|ok・unreadable・no_head| S[質問シグナルファイル]
    S --> T{ndf lanes question}
    T -->|載った| OK[リクエスト]
    T -->|失敗| RT[間隔を倍々に広げて打ち直す]
    RT -->|上限を超えた| ST[子を止め、質問の止まりとして知らせる]
    D -->|拒否が上限を超えた| ST
    B -->|拒否が上限を超えた| ST
```

- **区分の無い質問はレーンが決める。** guard は区分の付け忘れと区分の無い質問を見分けられないので、拒否の理由は「区分に当たるなら付けて出し直す」を
  先に示し、その後に決め方を示す。どれが推奨の選択肢かは質問の形から機械で決められないので、質問を書いた conductor が決める。
  計画のレーンは `ndf lanes decided` で記録する。記録する先が無い場合（`row start` の前、外のオーガナイザーのレーン）は、決めたことを
  工程の報告に書いて `ndf relay denials-reset` を打つ
- **拒否の回数。** 区分の無い質問は、同じ文の回数（`denials`）と文が違っても足す通算（`denials_total`）を数える。文を少しずつ変えた
  出し直しも止めるためである。読み手役の記録の拒否は結果の語ごとに数える。区分つきの質問が 1 回通れば 0 に戻る
- **検査の結果。** 通した区分つきの質問は、シグナルファイルとリクエストに区分と `reading`（`ok`・`unreadable`・`no_head`）を持つ。
  `ok` でないものは検査を通っていない質問として読める
- **質問の止まり。** ラッパーは質問と会話の ID を `stalled-question.json` に残し、子を止めて状態 `stalled`（`stall: "ask"`）で保持する。
  生死の判定は承認ゲートの待ちより先に `ask_stalled` とし、`/goal` を入れ直す自動の起動し直しをしない（同じ質問と停止を繰り返すため）。
  保持の間も載せ直しは続け、載れば待ちに戻る。拒否が続いた質問はリクエストにしない

### 回答の返送

オーガナイザーは `ndf lanes answer` を 1 回打つだけで、返送とクローズは耐久ワークフローが行う。回答の記録と返送を分けるのは、
返送の途中でコマンドが止まると「記録はあるが届いていない」状態が残り、打ち直す人がオーガナイザーになるためである（transactional outbox の形）。

```mermaid
sequenceDiagram
    participant O as オーガナイザー
    participant P as 計画のステートマシン
    participant W as 耐久ワークフロー
    participant L as レーンのラッパー
    O->>P: ndf lanes answer
    W->>P: 未返送のリクエストを観測
    W->>L: ndf relay answer（同じ質問が開いているとき）
    alt 入力した
        L->>L: 同じ会話を回答の 1 行で続ける
    else no_question・not_entered
        W->>L: 回答の後の起動し直し
    end
    W->>P: answer_delivered
    L->>P: ndf lanes row resumed
    W->>P: リクエストを閉じる
```

- 動いているラッパーには、会話の文脈を読み直さないために、子を止めて同じ会話を回答の 1 行で続ける。質問の画面の選択肢をキー入力で選ぶ方法は、
  画面の作りに依存するので使わない。hook は回答を待てないので、hook からも入れない
- `ndf relay answer` が成功を返すのは、続けた子が 1 行を受けたと確かめられた場合だけである
- 画面へ渡すのは 1 つの回答につき 1 回だけで、猶予（`parallel-run.deliver`）の内に受け取った記録が無ければ、次は起動し直しで返す
- 返送の対象を持つ作業は、回答の後の通常の起動の候補から外し、返送だけが扱う
- 1 行には、回答とリクエストのキー、最初に打つ `ndf lanes row resumed`、工程の続け方が入る。開発ループの作業で引き継ぎが要る場合は、引き継ぎが先に来る

### 触る場所を外す

- 数えるマージの記録は、工程「Pull Request」のステップ `pr-merge` か、デプロイのステップ `release` の `step_recorded` の
  `report.metrics.merge` が `merged` か `already` のものである。プランの結果は中のステップの `metrics.merge` を引き継ぎ、
  済みの判定で飛ばしたマージは `already` になる
- 工程の終わりはマージを意味しない（`deferred`）ので、終わりでは外さない。値の無い記録も数えない。誤っても外すのが遅れるだけで、
  重なりを見落とす側には倒れないためである
- 直近の工程の開き直し（どの工程でも）より前の記録は数えない。外した後に開き直されると `touches_restored` で比較へ戻す。
  同じファイルをもう一度直すことがあるためである
- 開発ループの作業は、中でスプリントが続くので外さない
- 外した作業は、触る場所の観測（#4295）の重なりの比較にも入れない。開いたままの知らせの端が外した作業になれば、実装の入口は待たない。
  マージ済みの作業の終わりを後のレーンが待つと、外した意味が無くなるためである。比較へ戻せば比べ直す
- GitHub の PR の状態は読まない。工程の記録に同じ事実があり、観測のたびの呼び出しを増やさないためである

### 重なりの既定の順序

開いた触る場所の重なりの知らせ（`touches_overlap`）に、耐久ワークフローが順序を付ける（`rules.default_order`）。順序の判断の大半は
規則で書け、オーガナイザーが問うている間にレーンを待たせないためである。

- 順序を付けるのは、設計で確定した値どうしの重なり（`design_files` が空でない知らせ）だけである。変えたファイルだけの重なりと、
  比較から外した作業を含む知らせは、`after` を足さず、下の「付け直せない」と同じに理由を書いて閉じる。宣言の外の変更でレーンを
  止めないためである（#4295 の受け入れ条件 5）
- 知らせの `reorderable`（`after` が効くレーン）があれば、後にする側に `after` を足して（`rule: default_order`）閉じる
- `after` で付け直せなければ、後にマージする側がベースブランチをマージして直す、と理由を書いて閉じる
- `after` が輪になる組と、計画の検査に新しく当たる組は、開いたまま残してオーガナイザーが決める

知らせを開くのは、触る場所の観測（[ndf-parallel-touches-observation.md](ndf-parallel-touches-observation.md)。#4295）である。

### まとめたリリース

耐久ワークフローが組み立てるのは、`.ndf/project.json` の `branch_strategy` が次のすべてに当たるリポジトリだけである（`assemblable`）。
ほかの設定は版上げの PR を作らない、証跡を書かない、人がマージするなど流れが違うので、オーガナイザーが手で進める。

- CD の workflow（`release.cd.workflow`）を持つ
- 承認の対象が版上げの PR で、承認を証跡で取り、マージするのが人でない
- リリース方式が `release_branch` でない
- バージョン番号を持つ

```mermaid
graph TD
    A[結果の記録の無いリリースのリクエスト] --> B[開始の記録]
    B --> C[前の版上げの片付け・CD の step=assemble の起動・版上げの PR を待つ]
    C --> D[組み立てのプラン lanes-release]
    D -->|present まで済んだ| E[release_ready]
    D -->|止まった| S[release_stuck]
    E -->|ndf lanes answer| F{回答}
    F -->|approved| G[CD の step=merge の起動 → リリース記録がそろうのを確かめる]
    F -->|rejected| H[結果の記録 → 片付け]
    G --> I[各リクエストへ release_recorded → release_ready を閉じる]
    H --> I
```

- **1 回の観測で 1 つだけ進める。** 耐久ステップが長く止まると、レーンの起動と返送も止まるためである。起動の記録がある操作は起動し直さない
- **プランは版上げの PR の上の作業だけを持つ。** ステップは、手引きに沿った書き足し（作業場所の用意・書き足し・書き足しの後の HEAD・片付け）、
  承認資料の用意（作業の種類 `release-material`）、`ndf document-rebuild gate --gate release`、`ndf records reading check`、
  `ndf release-steps present` である。書き足しの 4 つは、`.ndf/release.json` の手順が手引き（`steps[].guide`）を持つ場合だけ流す（作業の種類
  `release-guide`）。`present` は回答のルートを持たないので、プランは `gate` で終わる。PR の番号をプランの組み立ての時点で決める必要があるので、
  片付け・起動・PR の待ちはプランの外で行う
- **CHANGELOG を組み直すステップは持たない。** CHANGELOG をファイルとして持つことをやめる方針（[#4882](https://github.com/devbasex/ai-plugins/issues/4882)）の
  ためである。プロジェクトが本文を要るなら、手引きで宣言する
- 組み立ての間に届いたリリースのリクエストは、次の回の対象にする。組み直しは世代の番号を変えるので、前の実行の結果を返さない
- 起動した実行が上限の秒（`parallel-run.release-listing`）を超えて一覧に現れない場合や、外の読み取りが続けて失敗する場合は、
  `release_waiting` で知らせる。世代は終わらせない。プランが結果を書かずに終わった場合は、上限（`parallel-run.release-plan`）まで打ち直す
- 承認の後のマージは、耐久ワークフローが `step=merge` を起動する。NDF が配る workflow のテンプレートは、承認のコメントでは起動しないためである。
  結果は `ndf release-steps records --pr <番号> --landed` で、版上げの PR が本番ブランチへ入り（`strict` の squash で閉じた PR を含む）、
  含めた PR がすべてリリース記録を持つことで確かめる。起動した実行がすべて終わっても記録がそろわなければ `release_stuck` を開き、閉じると起動し直す
- `release_recorded` の `release`（リリース記録の PR）、`store`、`delivery` は、記録の時点の設定とリリース記録から決める

**版上げの PR とブランチの片付け。** 組み立ては同じ名前のブランチか開いた PR があると失敗するので、組み直しの前と却下の後に片付ける。

- 開いた版上げの PR を閉じ、この計画が作ったブランチを削除する。削除は、先頭が計画の記録した HEAD である場合だけで、
  期待するコミットを条件にした削除（`--force-with-lease`）を使う。比較と削除の間にほかの人が push しても消さないためである
- 記録の HEAD は組み立ての時点の値から始め、プランが作ったコミット（親が直前の記録の HEAD のもの）だけで進める。ブランチの今の HEAD は読み直さない。
  読み直すと、ほかの人のコミットを確かめないまま削除できるためである
- 条件に当たらないブランチは削除しない。組み直しの前なら `release_stuck`、却下の後なら `release_leftover` を開く
- 本番へ出し終えた版上げは、`release_ready` を閉じる時に同じ条件で片付ける。残っても止めず、知らせも開かない
- `release_ready` を `--level` 付きで閉じて指定した桁は、そのリクエストの結果を記録するまで保つ。指定が無ければ workflow の既定である

### 見守りプロセス

```mermaid
stateDiagram-v2
    [*] --> 見回り: 耐久ワークフローを子として起動
    見回り --> 起動し直し: 子が異常に終わった
    起動し直し --> 見回り: 間隔を倍々に広げて起動
    起動し直し --> 終わり: 同じ失敗が上限の回数（run_down）
    見回り --> 移行: 導入済みのバージョンが違い、形の番号が同じ
    移行 --> 見回り: 排他を持ったまま新しいバージョンへ置き換わる
    見回り --> 見回り: 形の番号が違えば 1 回だけ知らせる
    見回り --> 終わり: 計画の終わり
    終わり --> [*]
```

- systemd や supervisor を使わず自前のプロセスにする。init が systemd でない実行環境があり、外のデーモンはそれ自身の起動し直しが別に要る。
  DBOS のスケジュールは、落ちたプロセスと同じプロセスが動かすので使えない
- 子は常に `ndf lanes run <計画> --instructed` で起動する。自動の起動し直しや移行で再開の指示を書くと、利用者が止めたレーンまで
  起動し直されるためである。消えたレーンを戻すのは、人が打つ `ndf lanes start --resume`（[ndf-parallel-resume-lost-lanes.md](ndf-parallel-resume-lost-lanes.md)）である
- 失敗の回数は、子が `stable_seconds` 以上動き続けた場合だけ 0 に戻す。短い値で戻すと、起動し直しをやめられない
- 移行では子を止め、排他のディスクリプタを継承して `ndf lanes keep <計画> --lock-fd <番号>` へ置き換わる
- 移れるかは、導入済みのバージョンの `ndf lanes status` の `metrics.formats`（形の番号）で決める。判定できたバージョンには打ち直さない
- 並列の進行の番号（`LANES_REVISION`）は、耐久ワークフローの手の並びを変えるバージョンで上げる。`durable.FORMAT` は上げない。
  `FORMAT` は `ndf plan` を含む全部の耐久ワークフローと、計画の作業の開始の判定に使うためである
- 起動し直しをやめたことは、開いた `run_down`（`gave_up`）として残る。閉じるのは `ndf lanes start` だけで、`request close` では閉じられない
- 見守りプロセスが居なければ、`ndf lanes` のサブコマンドが起動し直す。起動し直しをやめた計画と、`start` の環境に認証の秘密の変数があった計画は
  起動し直さず、`warnings` に `ndf lanes start --resume <計画名>` を打つよう載せる。`wait` はこの警告を 1 回返し、以後は
  `--keeper-down-known` で知らせを待つ

## データ・設定

### 保存先

| ファイル（`.ndf/parallel/<id>/`） | 中身 |
| --- | --- |
| `keep.lock` | 見守りプロセスの排他と pid |
| `start.json`（権限 0600） | 起動し直しに使う作業場所、残す環境変数の値、数えた秘密の変数の名前 |

事象の形は `contracts/workflow/progress.json` と `progress/plan/` が持つ。事象の追加だけなので、既存の記録はそのまま読める。

### 起動し直しの環境

呼び出し元はレーンのことがあるので、呼び出し元の環境から中継・セッション・アカウント・認証・接続先の変数を取り除き、`start` で残した値を入れる。
AWS の鍵は、`start` と呼び出し元のどちらも AWS を使う提供元を選んでいなければ残す。残すのは保存先・アカウント・接続先・モデルを指す
秘密でない値だけで、URL に userinfo かクエリを持つ値と、表に無い名前を含む従量の接続の設定は、秘密として名前だけを記録する。
秘密の値は保存しないので、選んでいる提供元と認証の方式が秘密の変数を使う計画は、サブコマンドから起動し直さない
（違う認証と課金先でレーンが起動しないようにするためである）。数える変数の規則は `keep.counted_secrets` にある。

### リクエストの種類

| 種類 | 開く主体 | 閉じ方 |
| --- | --- | --- |
| `delivery_failed` | 耐久ワークフロー | オーガナイザーが原因を直して閉じる。回数が 0 に戻り、返送し直す |
| `release_ready` | 耐久ワークフロー | 回答の結果を記録した後に耐久ワークフローが閉じる。組み直すときはオーガナイザーが `--level` を付けるなどして閉じる |
| `release_stuck` | 耐久ワークフロー | 原因を直して閉じると、組み直すかマージを起動し直す |
| `release_leftover` | 耐久ワークフロー | ブランチの扱いを利用者の承認（C4）で決めて閉じる。開いている間は次を組み立てない |
| `release_waiting` | 耐久ワークフロー | 進みが動けば耐久ワークフローが閉じる |
| `run_down` | 見守りプロセス | やめた場合は `ndf lanes start`。形の番号の違いは読んだら閉じる |

### 上限

値は `contracts/limits/` が持つ: `parallel-run.keep`・`parallel-run.deliver`・`parallel-run.release-plan`・`parallel-run.release-listing`・
`relay.lanes-ask`・`hook.ask-forward`。

## 外部連携

### コマンド

| コマンド | 役割 |
| --- | --- |
| `ndf lanes answer <計画> <リクエスト> --result … --reason … --by human\|organizer` | 承認ゲートの回答か承認の証跡を書けた後に、`request_answered` とレーンの回答を記録する。承認ゲートの値（`--gate` と見た値）は利用者に示したものを渡し、コマンドは足りない値を埋めない。`release_ready` の値はリクエストの中身から読み、`ndf release-steps answer --by user` と同じ証跡を書く。リクエストごとに排他する |
| `ndf lanes decided <スプリントの ID> --questions … --choice … --reason …` | 決めた区分の無い質問を `lane_decided` に記録し、拒否の通算を戻す |
| `ndf lanes keep <計画>` | 見守りプロセス。`start` が切り離して起動する |
| `ndf relay answer <ラッパー> --tool-use-id <ID> --line <1 行> [--require-cache]` | 開いている質問へ回答の 1 行を渡す。失敗は `no_question`・`not_entered`・`pending`（結果が未確定）。`--require-cache` を付けると、会話のキャッシュが失効か不明なら子を止めずに `cache_expired` を返す。未確定の要求は `--withdraw <試行の ID>` で取り下げる（待機レーンへの返送で使う。[ndf-parallel-standby-leave.md](ndf-parallel-standby-leave.md)）。レーンの環境からと、`-` で始まる行は断る |
| `ndf relay denials-reset <ラッパー>` | 区分の無い質問の拒否の通算を戻す |

### 外のオーガナイザーとのファイル

外のオーガナイザーの下には耐久ワークフローが無いので、レーンの側が書く。確定した `after` は外のオーガナイザーが持つ。

| id | パス | 書き込み元と時点 | 項目 |
| --- | --- | --- | --- |
| `organizer-notice` | `notices/<id>.json` | `ndf progress`（触る場所が重なった）と中継のラッパー（停止した） | `kind`（`touches_overlap`・`lane_stalled`）・`id`・`lane`・`with`・`files`・`detail`・`at`・`ndf_version`。`id` は中身から決め、上書きしない |
| `organizer-lane` | `lanes/<レーン>.json` | `ndf progress`。PR を作った・更新した・マージした時点 | `lane`・`sprint_state`・`touches`・`after_proposed`・`at`・`ndf_version` |

触る場所と `after` の案を 1 つのファイルにするのは、同じ時点の値として読むためである。追記ではなく今の値を置き換える。

## エラー処理

| 場面 | 扱い |
| --- | --- |
| `answer` の記録の途中で落ちた | 同じ引数で打ち直せる。承認ゲートの回答は冪等で、証跡は同じ行を重ねない |
| 承認ゲートの回答か証跡が断られた（HEAD が動いたなど） | `request_answered` を書かず、理由を返す |
| 返送が上限まで失敗した | `delivery_failed` |
| 耐久ワークフローが同じ失敗を繰り返す | 起動し直しをやめて `run_down`。例外で落ちたまま起動できない不具合は [#4298](https://github.com/devbasex/ai-plugins/issues/4298) |
| `release.cd.merge_on: dispatch` の設定 | まとめたリリースの起動は承認の ID を渡さないので、マージが断られる（[#5027](https://github.com/devbasex/ai-plugins/issues/5027)） |
| CHANGELOG に出し済みの PR が混ざる | この仕組みでは直さない（[#4279](https://github.com/devbasex/ai-plugins/issues/4279)） |

## セキュリティ

- **`--by human` は打った側の自己申告である。** 人が打ったかは確かめない。オーガナイザーの AI が問わずに付ければ承認の証跡が書かれ、
  耐久ワークフローはそれを条件にマージを起動する。承認権限を持つ人のアカウントでの AI による偽装は脅威の対象にしない前提
  （[#2773](https://github.com/devbasex/ai-plugins/issues/2773)）による。防ぐのは、`--by` の省略と、レーンの会話からの回答である
- **設計承認ゲートを PR のコメントやマージでは受けない。** NDF は利用者のアカウントで動くので、利用者の操作と AI の操作を見分けられないためである。
  利用者の回答はオーガナイザーの `AskUserQuestion` で受ける
- **レーンからの `ndf relay answer` の拒否は取り違えを防ぐもので、守りではない。** 環境変数を外して打てば通れる。回答の 1 行は
  `claude` の起動の引数の末尾に付くので、`-` で始まる行はオプションとして読まれないように断る
- 秘密の値は `start.json` に残さない

## 運用

- この仕組みより前のバージョンで動く計画は、`ndf lanes stop` で区切りまで止め、プラグインを入れ替えて `ndf lanes start --resume <計画名>` で
  続ける。前のバージョンの耐久ワークフローの実行は回復せず、起動を試した回数は 0 に戻る
- 動いている途中のラッパーのバージョンは入れ替えない（作業を中断するため）。作業の切れ目と起動し直しで、導入済みのバージョンになる
- 止まった原因の分類（本文で問うて止まる、英語で出力するなど）はしない。機械で決める規則が無いためである

## テスト観点

テストは `plugins/ndf/tests/progress/test_plan_*.py`・`test_lane*.py`、`tests/domains/relay/`、`tests/domains/hooks/test_ask_forward_lane.py` にある。
判断は純粋な関数に値を与えて確かめ、時間を待たず、子のプロセスを起動しない。

- レーンの区分の無い質問と、記録の無い区分つきの質問は、回数によらず拒否されてリクエストにならない。レーンでない会話では通る
- `answer` の後、同じ質問が開くラッパーには画面へ、ほかは起動し直しで返り、受け取った記録の後にだけ閉じる。猶予の間は打ち直さない。
  画面へ渡して猶予を過ぎた回答は起動し直しで返る
- 同じ回答の打ち直しは事象を増やさず、違う回答・`--by` の省略・`organizer` の承認・レーンの環境からの回答は断る
- 載せられない質問は間隔を広げて打ち直し、上限で質問の止まりになる。承認ゲートの待ちより先に判定する
- 数えるマージの記録で触る場所が外れ、`deferred` と開き直しより前の記録では外れない。開き直しで戻る
- 見守りプロセスは終わり方で起動し直すかを分け、形の番号が違えば移らない。秘密の値を残さず、呼び出し元のアカウントを引き継がない
- オーガナイザーが回答の記録しかしなくても、返送・解放・組み立ての手が出る。組み立ては 2 本目を出さない
- 承認の後のマージの起動は 1 回で、記録がそろう前に `released` にしない。片付けは条件に当たらないブランチを削除しない
- リリース承認の証跡は、`ndf release-steps answer --by user` と同じ形である

## 関連リンク

- 起点の Issue: [#4304](https://github.com/devbasex/ai-plugins/issues/4304)
- 設計の Pull Request: [#4899](https://github.com/devbasex/ai-plugins/pull/4899)、実装の Pull Request: [#5026](https://github.com/devbasex/ai-plugins/pull/5026)
- Factory のオーガナイザー: [#2439](https://github.com/devbasex/ai-plugins/issues/2439)
- 関連する仕様: [ndf-parallel-organizer.md](ndf-parallel-organizer.md)・[ndf-parallel-resume-lost-lanes.md](ndf-parallel-resume-lost-lanes.md)・
  [ndf-parallel-durable-lane-launch.md](ndf-parallel-durable-lane-launch.md)・[ndf-parallel-plan-phases-and-idle-list.md](ndf-parallel-plan-phases-and-idle-list.md)
