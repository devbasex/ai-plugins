---
covers:
  - "plugins/playwright-kit/**"
---

# E2E テストの計画・実装・証跡（playwright-kit）

Playwright で E2E テストを計画し、書き、動画や trace などの証跡と報告書を残すための、NDF とは別のプラグインである。使う場面が限られる割に Skill の frontmatter が大きいため、必要な人だけが入れられるように NDF から分けてある（[プラグインの説明](https://github.com/devbasex/ai-plugins/blob/main/plugins/playwright-kit/README.md)）。この文書は、中心の部品である pytest のプラグインの作りと、テスト計画の入力になるページの役割の推定、URL を渡して行う単発の検査の合否を書く。

## 今の姿

| 部品 | 場所 | 役割 |
| --- | --- | --- |
| Skill 4 個 | `skills/playwright-*/` | 計画（ページの役割とテスト技法の選択）・実装・証跡の手順と、スクリプトの実行 |
| pytest のプラグイン | `skills/playwright-kit-ops/playwright_kit/pytest_plugin.py` | 証跡の収集、marker の登録、報告書の作成。entry-point（`pytest11`）で読まれる |
| fixture | `playwright_kit/fixtures/` | ログイン、証跡、a11y・Web Vitals・本文・JavaScript のエラーの検査 |
| 単発の検査 | `skills/playwright-kit-ops/scripts/run_a11y_scan.py`・`check_cwv.py` | テストを書かずに、渡した URL の a11y と Web Vitals を検査する |
| 報告書の描画 | `playwright_kit/pytest_report.py` | test の結果の一覧から `report.md` を作る |
| 雛形 | `templates/`・`scripts/init_project.*` | 対象のプロジェクトへ置く `conftest.py`・設定・テストの見本 |

証跡と報告書は、実行ごとに `reports/<実行の ID>/` へ置く。実行の ID は開始の時刻（`YYYYmmdd-HHMMSS`）で、`--pwk-out-dir` で置き場を変えられる。動画だけは pytest-playwright が録るので、その出力先（既定は `test-results/`）にテストごとに残る。出力先は次の実行の始めに pytest-playwright が消すため、残る動画は最後の実行の分だけである。どちらにもログイン後の画面や通信が写りうるので、雛形の `.gitignore` で commit の対象から外す。

pytest-xdist の `-n` で並列に実行しても、置き場は 1 つである。親プロセスが worker プロセスを起動する前に置き場を決めて渡し、worker は渡された場所へ証跡を書く。親プロセスは全 test の後に、同じ場所へ `report.md` を書く。

報告書を利用者に見せるときは、`nd-doc` コマンドがあれば `report.md` を `nd-doc publish` で出して返った URL を示し、無いか失敗したときは `report.md` のパスを示す。利用者は別の端末から見ており、コンテナの中のファイルを開けないためである。出すのは `report.md` だけで、動画・trace・HAR は大きく、秘密を含みうるのでパスのまま示す。手順は NDF の `document-style` のルール 13 と同じだが、playwright-kit は NDF と別に入れるプラグインなので、そのルールへリンクせずに Skill `playwright-evidence` が自分で持つ。

## 画面・待ち・証跡の設定が効く条件

設定ファイルの `playwright:` の節で、画面と動画の大きさ、ページの移動の後の待ち、残す証跡を決める。設定ファイルが無いときは、trace を残し、赤丸のカーソルと字幕・待ち・mp4 への変換は行わず、画面と動画の大きさは pytest-playwright の既定に任せる。

| 設定 | 動き | 設定より優先するもの |
| --- | --- | --- |
| `viewport`・`video_size` | context をその画面の大きさ・録画の大きさで作る | テストが `browser_context_args`（fixture か marker）か `new_context` の引数で決めた値。`no_viewport` を指定した context にも `viewport` を足さない |
| `step_delay_ms` | ページの読み込みが終わる（`load`）たびに、その時間だけテストを止める。リンクや送信ボタンでの移動も含む。`0` なら待たない。読み込みを伴わない画面の切り替えでは待たない | 無い |
| `enable_overlay` | クリックの位置を示す赤丸のカーソルと字幕を、画面に重ねて動画に写す | `--pwk-overlay`。`false` でも出す |
| `enable_trace` | `trace.zip` を残す | `--pwk-no-evidence`。`true` でも残さない |
| `video_format` | `mp4` なら動画を変換して webm と置き換え、`webm` なら録ったまま残す | 無い |

`browser.mode: cdp-remote` で既存の context を使うときは、`viewport`・`video_size` が効かず、動画も残らない。待ち・赤丸のカーソルと字幕・trace は、作り終えた context にも付けられるので効く。

## ブラウザの context とテストの間の分離

雛形の `conftest.py` は、`scenario.config.yaml` の `browser.mode` で、テストに渡す `context` と `page` を変える。

| `browser.mode` | `context` と `page` | Cookie・localStorage | HAR・動画 |
| --- | --- | --- | --- |
| `local`（既定） | pytest-playwright 既定のもの。テストごとに新しく作り、終わると閉じる | 次のテストへ残らない。ロールの違うテストを続けても混ざらない | テストごとに残る |
| `cdp-remote` | 接続先の Chrome に既にある context と、その最初のページ。テストが終わっても閉じない | 次のテストへ残る | 残らない。録る設定は context を作る時にしか渡せないためである |

HAR は、プラグインが pytest-playwright の `new_context` を上書きし、テストごとの保存先を足して録る。テストの中で `new_context` を呼んで作った context にも同じ設定が渡る。利用者が HAR の設定を自分で決めていれば、そちらを優先する。

## Basic 認証と証明書の設定が効く範囲

設定ファイルの `verify_tls` と `target.basic_auth` は、fixture `pwk_role_<id>` が裏で行うログインと、テスト本体の両方に効く。どちらも Playwright の context（Cookie や接続の設定を持つ、ブラウザの中の区画。`BrowserContext`）を別々に作るため、同じ関数で引数を組み立てて渡す。テスト本体へは、HAR と同じく、pytest-playwright の fixture `new_context` を上書きして渡す。

| 設定 | 効くテスト | 効く相手 |
| --- | --- | --- |
| `verify_tls: false`（証明書を検査しない） | すべてのテスト | すべての接続先 |
| `target.basic_auth` | `requires_basic_auth: true` のロールの `pwk_role_<id>` を使うテストだけ | `target.base_url` と origin（スキーム・ホスト・ポート）が同じサーバだけ |

この 2 つの設定は、証跡を取らない `--pwk-no-evidence` や、HAR を取らない `--pwk-har-mode none` を付けても効く。利用者が `browser_context_args` か `new_context` の引数で同じ引数を決めたときは、利用者の値を優先する。

今の雛形の `conftest.py` は fixture `context` を上書きするが、pytest-playwright の `new_context` で作るので、雛形を置いても置かなくても同じ設定が効く。前の版の雛形をコピー済みのプロジェクトは除く（「異常系」の表に直し方がある）。利用者が `context` を書き換えるときも `new_context` を使う。`browser.new_context()` を直接呼ぶと、上の設定も、`viewport`・`video_size` も、HAR の記録も渡らない。

## 画面の JavaScript エラーでテストを失敗させる条件

テストが開いた画面で未捕捉の例外（`pageerror`）か `console.error` が 1 件でも出ると、テストの操作がすべて通っていても、後片付け（teardown）で失敗にする。pytest の終了コードは 0 以外になり、`report.md` の status も失敗になる。失敗のメッセージには、種類ごとの件数とエラーの本文を出す。

- **対象のテスト**: 設定ファイルを読み込めた session で、`page` を直接か、ほかの fixture を通して引数に持つテスト。`pwk_evidence` を引数に持つテストは、設定ファイルが無くても対象になる。本文の検査を止める `body_check.enabled: false` や `@pytest.mark.no_body_check`、証跡を止める `--pwk-no-evidence` を付けても効く
- **対象の画面**: fixture `page` が渡すページだけ。テストの中で開いた別のタブやポップアップのエラーは集めない
- **許容するエラー**: 本文が `tolerated_page_errors`（`pageerror` 用）か `tolerated_console_errors`（`console.error` 用）の正規表現に当たるもの。件数に数えず、失敗にもしない。どちらも既定は空で、すべてのエラーが失敗になる
- **許容パターンが効く範囲**: その設定ファイルを使うすべてのテスト。照合するのはエラーの本文だけで、URL やテストごとには絞れない。わざと 404 などを開くテストのために許容すると、ほかのテストで起きた同じ status の読み込み失敗も見逃す。避け方は[共通チェックリスト](https://github.com/devbasex/ai-plugins/blob/main/plugins/playwright-kit/skills/playwright-planning/docs/checklists/checklist-common.md#わざとエラーを起こすテストの扱い)に書く

## 報告書を作る条件と古い実行の片付け

1. test の結果ができるたびに、その test が playwright_kit を使っているかを見る。使っていれば結果に印を付ける
   - 使っているとみなすのは、ブラウザの fixture（`page`・`context`）か `pwk_` で始まる fixture を使う test と、playwright_kit の marker（`page_role`・`role`・`phase`・`priority`・`no_body_check`）が付いた test
   - すべての test に自動で付く `_pwk_*` の fixture は数えない
2. session の終わりに、印の付いた結果が 1 件も無ければ何もしない。`reports/` も作らない
3. 印の付いた結果があれば、実行のディレクトリを作って `report.md` を書く。その前に、同じ親の下の 7 日より古い実行のディレクトリを消す

## 検査できなかったテストの表示

自動の検査・計測の対象なのに行えなかったテストは、合否を変えずに「未検査」として理由を出す。出す先は `report.md` と端末の要約の両方で、テストの名前と並べる。`report.md` では、冒頭に未検査のあるテストの件数を、「未検査の詳細」の章に理由を書く。1 件も無ければ、件数も章も出さない。

| 検査 | 未検査になるとき |
| --- | --- |
| アクセシビリティ | axe-playwright-python が入っていない。テストの終わりにページが既に閉じていた |
| Web Vitals | 計測が例外で失敗した。ブラウザーが対応していない指標があった（指標の名前を理由に出す）。テストの終わりにページが既に閉じていた |
| 本文の検査（body_check） | 応答を受け取る listener の登録か実行に失敗した。応答の本文を取れなかった。リダイレクトの応答は本文を取れないのが正常なので、数えない |

テストの中から fixture `pwk_accessibility_scan`・`pwk_web_vitals_measure`・`pwk_body_check_scan` を呼んで検査できなかったときも、同じように出す。検査して違反が無かったテストと、設定か `page_role` によって対象から外れたテストには出さない。自動の検査で axe-core の実行中に例外が出たときは、未検査にせず、テストの後片付け（teardown）のエラーにする。

trace の開始・停止、画面に重ねる操作の表示（overlay）の埋め込みなど、検査ではない処理の失敗は「未検査」と呼ばない。テストが合格していても、`report.md` の「合否に数えない失敗の詳細」の章に、テストの名前と理由を書く。端末の要約には出さない。

理由は 1 件を 1 行にまとめ、500 文字で切る。同じテストで同じ理由が続いたときは 1 回だけ残す。応答ごとに同じ失敗が起きても、報告書が埋まらないようにするためである。

## ページの役割の推定

`playwright-kit-ops` の `classify_page_role.py` は、ページを開いて役割（`list`・`form`・`auth` など）の候補に点を付ける。`playwright-planning` の `plan_skeleton.py` は、その結果からチェックリストを選び、計画書の雛形を作る。点は次の順に決まる。

1. 画面の要素の種類ごとの数から、候補と点を作る
2. URL の規則に当たった役割へ点を足す。照合するのは path と、クエリの項目名（`?q=` など）で、クエリの値は照合しない。`/items?q=shoes` には `search` の点が付き、`/items?next=/login` には `auth` の点が付かない
3. Email と Password のラベルが両方あれば、`auth` に 1.0 点を足す。`auth` が候補に無ければ、2.0 点の候補として加える
4. すべての加点の後に点の高い順に並べ、先頭を推定した役割（`primary_role`）、残りの上位を代わりの候補（`alternates`）にする。先頭が 1.0 点に満たなければ `unknown` にする

`plan_skeleton.py` は、`unknown` のときと、上位 2 件の点の差が `--margin`（既定 0.5）に満たないときは、役割を決めずに候補を返し、人の判断へ回す。

## 単発の検査の合否

`run_a11y_scan.py` と `check_cwv.py` は、検査できなかった URL が 1 件でもあれば終了コード 3 で終わる。`--fail-on-violations`・`--fail-on-poor` を付けたかどうかにも、検査できた URL に違反や poor があったかどうかにもよらない。終了コードの一覧は [Skill の説明](https://github.com/devbasex/ai-plugins/blob/main/plugins/playwright-kit/skills/playwright-kit-ops/SKILL.md#出力と終了コード)にある。検査できなかったとみなすのは、次の場合である。

- **両方のスクリプト**: ブラウザを起動できない、URL を開けないなど、検査の途中で例外が出た
- **`run_a11y_scan.py`**: axe-playwright-python が入っていない。ブラウザを起動せずに、すべての URL を検査できなかったものとし、導入のコマンドを標準エラーに出す。ページの通信が 30 秒以内に落ち着かないときも、検査できなかったものとする
- **`check_cwv.py`**: 指標が 1 つも取れなかった、または `--device` の名前が Playwright に無い。一部の指標だけが取れたときは、取れた指標で合否を決める。ブラウザーが対応していない指標は、値を `null`、判定を `unknown` として指標の名前とともに JSON に残し、poor には数えない

一部の URL を検査できなくても、残りの URL の検査は続け、結果をすべて JSON に残す。検査できなかった URL の要素には、件数や判定の代わりに `error` として理由が入る。標準エラーには、検査できなかった URL の件数を出す。`run_a11y_scan.py` は違反の件数も別に出し、1 件も検査できなかったときは 0 件でなく「未検査」と出す。

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| 単体テストだけの session（並列実行を含む） | 報告書を作らず、`reports/` も作らない |
| test を 1 件も回していない（collect-only など） | 報告書を作らない |
| 親の下に、実行の ID の形でない名前か `report.md` の無いディレクトリがある | 古くても消さない |
| 古い実行のディレクトリを消せない | 無視して報告書の作成を続ける |
| 設定ファイルが読めない | 警告にとどめ、test は止めない |
| `browser.mode: cdp-remote` で、起動済みの Chrome の context を使う | `verify_tls`・Basic 認証・`viewport`・`video_size`・HAR の設定は、テスト本体に効かない。context を作るときにしか渡せないためである |
| テストの途中で `request.getfixturevalue` を使ってロールの fixture を呼ぶ | context を作った後なので、テスト本体に Basic 認証が渡らない。ロールの fixture は、テストか、テストが使う fixture の引数に書く |
| 動画を mp4 に変換できない | 警告を出し、webm のまま残す。書きかけの mp4 は消す。テストの合否は変えない |
| 前の版の雛形からコピーした `tests/conftest.py` が残っている | `verify_tls`・Basic 認証・`viewport`・`video_size`・HAR の設定は、テスト本体に効かない。`context` が `browser.new_context()` を引数なしで呼ぶためである。`init_project.*` を再実行しても、利用者の編集を守るために `tests/conftest.py` は上書きしない。利用者が `context` と `page` を、配置先の `README.md` にある手順で直す |

## 決めたことと理由

- **playwright_kit を使った test があるときだけ報告書を作る。** プラグインは entry-point で読まれるので、同じ環境で動く単体テストにも効く。そのたびに空に近い `reports/` が増えると、作業場所が散らかり、本当の E2E の結果を探しにくくなる。
- **古い実行は 7 日で消す。** trace などの証跡は大きく、実行のたびに増える。報告書を作る時に片付ければ、別の掃除の仕組みを持たずに済む。1 週間あれば、結果を見返して共有するには足りる
- **消すのは playwright_kit が作ったと分かるものだけ。** 名前が実行の ID の形で、`report.md` を持つディレクトリに限る。`--pwk-out-dir` で利用者のディレクトリを指したときに、ほかのファイルを消さないためである
- **並列実行の置き場は親プロセスだけが決める。** 実行の ID は時刻なので、プロセスごとに決めると秒がずれて別のディレクトリに分かれる。分かれると報告書と証跡が同じ実行のものだと示せず、`report.md` の無い証跡だけのディレクトリは片付けの対象からも外れて溜まり続ける。親プロセスが先に決めるのは場所だけで、ディレクトリは作らない。この時点では playwright_kit を使う test があるか分からないためである
- **証跡は既定で取る。** 動画は `--video` を明示しない限り常に録る。失敗を後から確かめられることを優先し、要らない時は `--pwk-no-video`・`--pwk-no-evidence` で止める。trace だけなら設定の `enable_trace: false` で止める
- **`local` では context を共有しない。** 共有すると、前のテストのロールやログアウトの結果が後のテストへ漏れ、権限のテストが誤って通る。Basic 認証の有無と HAR の保存先も、テストごとに変えられない。`cdp-remote` だけは、ログイン済みの Session を使うことが目的なので、分離と HAR・動画をあきらめて既存の context を使う
- **Basic 認証の情報は、要るテストから対象の origin にだけ送る。** Playwright は origin を指定しないと、401 を返したどのサーバにも認証情報を送る。外部のサーバへ漏らさないように origin を絞る。ロールを使わないテストには渡さず、認証の無い利用者が 401 になることも同じ実行の中で確かめられるようにする
- **HAR の設定は `browser_context_args` でなく `new_context` に足す。** 保存先はテストごとに違うので、`browser_context_args` に足すにはテストごとの fixture へ変えることになる。そうすると、利用者が session scope で書いた `browser_context_args` の上書きが、scope の食い違いでエラーになる
- **`new_context` を上書きする fixture は、ほかのプラグインがそろった後に登録する。** 同じ名前の fixture は後から登録したものが使われる。entry-point の読み込み順は環境で変わるので、順番に任せると、pytest-playwright のものが使われて HAR が残らず、`verify_tls` と Basic 認証も効かない環境が出る
- **JavaScript のエラーの判定は、テストごとに止める marker を持たない。** 例外の出ている画面が合格と記録されると、報告書の合格を根拠にできない。外部の SDK の既知の警告などは、許容パターンに書いて除く。何を許したかが設定ファイルに残り、ほかのエラーは引き続き見つけられる
- **役割の推定では、クエリの値を照合しない。** 値には、ログイン後の戻り先のように別のページの path が入ることがある。値まで照合すると、そのページ自身の役割でない候補に点が付く。path とクエリの項目名は別々に照合するので、`/cart?ref=1` のようにクエリが付いても、path の末尾を見る規則は外れない
- **JavaScript のエラーの判定は、証跡を保存する処理の後に行う。** 先に失敗させると trace の停止と HAR の確認が飛ばされ、失敗の原因を追う材料が残らない
- **ログインのラベルを見つけても、`auth` に決め打ちしない。** ログイン欄を備えた一覧ページのように、ほかの役割の点が上回ることがある。点で比べて選べば、先頭は必ず最高点になり、上位 2 件の差で人へ回すかを正しく決められる
- **検査できなかったことは、合格とも違反ありとも別の終了コードで示す。** 合格に含めると、対象のサイトの停止や依存の不足が続いても CI が成功し、違反を見逃す。違反ありに含めると、直す相手がページなのか検査の環境なのかを、終了コードで見分けられない。違反と検査できなかった URL が両方あるときに後者を優先するのは、検査が済んでいないうちは違反の件数が確定しないためである
- **移動の後の待ちは、`page.goto` でなく `load` のイベントで入れる。** `page.goto` だけを包むと、リンクや送信ボタンで移動した画面が動画で一瞬しか映らない。`cdp-remote` では同じ context を次のテストでも使うので、テストの終わりにイベントの受け手を外し、待ちが重ならないようにする
- **検査できなかったテストは、不合格にせず「未検査」と表示する。** 検査の道具の不足や計測の失敗は、テスト対象の不具合ではないので、合否と終了コードには数えない。何も出さないと、検査して問題が無かったテストと見分けられず、確かめていないものを合格と読み違える。終了コードで知らせる[単発の検査](#単発の検査の合否)と違い、同じテストが画面の操作の合否も持つため、合否とは別の欄で示す
- **Web Vitals の指標にブラウザーが対応しているかは、ブラウザーが返す対応の一覧（`PerformanceObserver.supportedEntryTypes`）で決める。** 対応していない種類を監視しても、例外が出ないことがある。例外の有無だけで決めると、レイアウトのずれ（CLS）と最も長い処理の時間は初期値の 0 のまま残り、測れていないのに good になる。一覧に無い指標と、一覧にあっても監視を始められなかった指標は、値が無いものとして `unknown` と判定する。対応しているブラウザーで、ずれも長い処理も起きなかったときの 0 は、測った結果なので good とする
- **mp4 への変換は、pytest-playwright が動画を出力先へ移した後に行う。** 録画は context を閉じるまで書き終わらず、残すかどうかも pytest-playwright が `--video` で決めるためである。残った動画の場所は pytest-playwright がテストの結果に入れるパスで知る。このパスは 0.10 から入るので、依存の下限を 0.10 にする
- **mp4 に変換できなくても、テストを失敗にしない。** 形式は見やすさのための設定で、対象の画面の合否とは関係が無い。webm が残れば証跡として使える
