# 文書のリンク: 切れていても CI がマージを止めないようにする（#4883）

これまで、文書のリンクが 1 本切れると必須のチェックが落ち、確定仕様化や文書の削除のたびにリンクを付け替えていた。この設計では、リンクの検査のスクリプトと CI のジョブ `markdown-link-check`、製品の Skill の手順にあるリンクの追跡を削る。削るジョブとスクリプトが担っていた検査のうち、2 つ（配る Skill からプラグインの外を指す相対リンク、旧いスクリプトの呼び出し）は残し、必須のチェック `runtime-plugin-validate` の中で打つようにする。調べた標準とライブラリは末尾の「外部の調査」、採らなかった案は「決定の記録」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様書（[issue-4883-requirements.md](./issue-4883-requirements.md)。要求の正）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

```mermaid
graph TD
    W1[CI のジョブ<br/>markdown-link-check<br/>削る] --> L[check-markdown-links.py<br/>削る]
    W1 --> O[旧い呼び出しの検査<br/>移す]
    W2[CI のジョブ<br/>runtime-plugin-validate] --> V[validate-runtime-plugins.sh<br/>変える]
    V --> L
    W3[CI のジョブ<br/>script-structure-check] --> R[check-plugin-refs.py<br/>変える]
    S[製品の 5 つの Skill の手順<br/>変える]
```

設計に要る、これまでの構造は次の 4 つである（2026-11-30、`ndf` 11.0.60 の作業場所で確かめた）。

- `scripts/check-markdown-links.py` は 1 本で、リンク先の実在・見出し・配る Skill の外向きリンクを見ていた。`--removing` を付けると、消すファイルを指すリンクの一覧も出していた。CI のジョブ `markdown-link-check` と `scripts/validate-runtime-plugins.sh` の 2 か所が打っていた
- 配る Skill の外向きリンクの検査は、`manifests/skills.json` を持つプラグイン（`ndf`）の Skill だけを見ていた。`playwright-kit` と MCP のプラグインの Skill は対象外だった
- `scripts/check-plugin-refs.py check --tree current` は、`plugins/ndf/` のパスを文字の並びで拾い、Markdown も対象にしていた。そのため、README のリンク先が消えても落ちた。拾った 138 件のうち 28 件が `.md` の中にあった（2026-11-30 に `collect_refs` を打って数えた）
- `scripts/lib/md.py` の見出しのアンカーと、行の位置を指定した読み取りを使うのは、リンクの検査だけだった

## 文脈と制約

- main の ruleset `protect main` の必須のチェックに `markdown-link-check` が載っている。ジョブだけを消すと、必須のチェックの結果が来ない。`required-checks-check` はワークフローのジョブと必須のチェックを突き合わせるので、ruleset だけから外すと「未登録」で落ちる
- `required-checks-check` は `pull_request` でだけ動き、merge queue の一時コミットでは飛ばされる
- 配るプラグインは、利用者の環境へプラグインのディレクトリだけがコピーされる（STD2）
- `plugins/ndf/skills/` の下に、実体の無いスクリプト名を残すと `check-legacy-script-calls.py` が落とす。`plugins/ndf/skills/AUTHORING.md` は消すスクリプトの名前を書いているため、同じ変更で直す必要がある
- 今あるリンクと日付のある記録の文書は書き換えない（要求仕様の「対象範囲」）

## 解き方の全体像

この設計では、リンクの実在を見る仕組みを全部削り、残す 2 つの検査を 1 つの必須のチェックから打つ。

```mermaid
graph TD
    W2[CI のジョブ<br/>runtime-plugin-validate] --> V[validate-runtime-plugins.sh]
    V --> P[check-plugin-links.py<br/>新設: 配る Skill の外向きリンク]
    V --> O[check-legacy-script-calls.py<br/>中身は変えない]
    W3[CI のジョブ<br/>script-structure-check] --> R[check-plugin-refs.py<br/>.md は読まない]
```

- 実装の後は、切れたリンクと消した文書を指すリンクを理由に落ちる CI のチェックが無くなるようにする
- 配る Skill からプラグインの外を指す相対リンクは、引き続き落ちるようにする
- 製品の Skill は、利用者のリポジトリでもリンクの追跡と修正を求めないようにする
- この設計では、必須のチェック `markdown-link-check` を ruleset から外すようにする。外すのは、ジョブの削除を main へ入れる PR をマージする直前である（「処理の流れ」）

## 機能一覧

| # | 機能 | 誰が使うか |
| --- | --- | --- |
| F1 | 配る Skill の外向きリンクの検査（`check-plugin-links.py`） | このリポジトリの開発者と CI |
| F2 | リンクの追跡を求めない `plan-to-spec`・`quality-gates`・`tdd-cycle`・`ml-model-structure`・`development-workflow` の手順 | NDF の利用者と AI |

## 構成要素

| 要素 | 責務（実装の後） |
| --- | --- |
| `scripts/check-plugin-links.py`（新設） | 配る Skill の文書のリンクが、そのプラグインの中を指すことだけを確かめる。リンク先の実在と見出しは見ない |
| `scripts/check-markdown-links.py` とそのテスト | 削る（`--removing` を含む） |
| `scripts/lib/md.py` | リンク・`<a href>`・引用の行・見出し・節の読み取り。呼び出し元が無くなるアンカーと行の位置の指定は削る |
| `scripts/validate-runtime-plugins.sh` | `check-markdown-links.py` の代わりに、`check-plugin-links.py` と `check-legacy-script-calls.py` を打つ |
| `.github/workflows/runtime-plugin-validate.yml` | ジョブ `markdown-link-check` を削る |
| `scripts/check-plugin-refs.py` | `check --tree current` が `.md` の中の参照を判定しない。`plugins/ndf/` の入れ替え（`plugins/ndf-next/` で置き換える作業。終了済み）に使ったサブコマンドの `swapped` と `apply` は変えない |
| `.ndf/project.json` | `test.suites` の `markdown-link-check`、`ci.required_checks` の同じ名前、`docs.tested` から、リンクの検査をテストする行を削る |
| main の ruleset | 必須のチェックから `markdown-link-check` を外す |
| `scripts/check-skill-repo-assumptions.py` | このスクリプトが持つ、このリポジトリだけの語の一覧で、`check-markdown-links` を `check-plugin-links` に替える |
| テスト（`test_check_required_checks.py`・`test_check_plugin_refs.py`）、テストの所要時間の表（`pytest-shard-seconds.json`）、`ci-heavy-skip.py` の説明 | 消えるジョブ名・スクリプト名・「リンクを CI が確かめる」の説明を合わせる |
| 製品の 5 つの Skill と `AUTHORING.md` | リンクを追跡して直す手順と完了の条件を削る（下の表） |
| 指示書・貢献の案内・PR テンプレート・`issues/README.md`・確定仕様 | 検査と付け替えの記述を直す |

製品の Skill は次のように変える。

| 文書 | この設計で変える中身 |
| --- | --- |
| `plan-to-spec/SKILL.md` | 手順 5「リンクを再調査して修正する」を削り、後ろの番号を詰める。一時リンク・ローカルの絶対パス・transcript のリンクを残さない決まりと、外部リンクを必要最小限にする決まりは、手順 4 の「残さないもの」へ移す。レビューの観点と完了報告のテンプレートからリンクの行を削る |
| `plan-to-spec/references/excerpt.md` | 「リンクは移した後の位置から有効に直す」の行を、一時リンクとローカルの絶対パスを残さない決まりに替える |
| `quality-gates/SKILL.md`・`references/definition-of-done.md` | 「リンクと記法のチェック」を「記法と行数のチェック」にする。「リンクが切れていない」を削り、`light` の「リンクと手順が実行可能」は「手順が実行可能」にする |
| `tdd-cycle/SKILL.md`・`references/test-quality.md` | 文書の変更の代わりの確認を「手順の実行可能性を確認する」にする。例 8 の表の参照切れの行と、「削除してよいテスト」の項にある、参照切れを述べた括弧書きを削る。`.md` の文言を確かめるテストを書かない決まりは残す |
| `ml-model-structure/SKILL.md` | パスの更新の対象をコードとビルドが読むパスに限り、完了の確認の「dead link なし」を削る |
| `development-workflow/references/workflow-modes.md` | モードの例の表で、文書の更新（`light`）の「リンクと手順の実行可能性を確認する」を「手順の実行可能性を確認する」にする |
| `AUTHORING.md` | CI で同じワークフローが打つスクリプトの例から、消すスクリプトを外す |

## 入出力のコントラクト

`python3 scripts/check-plugin-links.py [--root <リポジトリのルート>]`（`--root` の既定はカレント）。

| 項目 | 内容 |
| --- | --- |
| 対象 | `plugins/` の下で `.claude-plugin/plugin.json` を持つディレクトリをプラグインのルートとし、その `skills/<名前>/` の下の `.md` |
| 読むリンク | Markdown のリンクと `<a href>`。画像・コード・引用の中は読まない（今の検査と同じ） |
| 読み飛ばす宛先 | 外部の URL・`//`・`/` で始まるもの・`{}` を含むもの・見出しだけのもの（同上） |
| 落とす条件 | 解決した先がプラグインのルートの外。先の実在は見ない |
| 出力 | 落ちた 1 件ごとに `- <文書>: link escapes plugin: <宛先>`（標準エラー） |
| 終了コード | 0 = 指摘なし / 1 = 指摘あり |

`check-markdown-links.py` のコマンドは無くなる。製品の `ndf` のコマンド・設定・結果の形は変えない。

## 処理の流れ

必須のチェックの切り替えは、ジョブの削除を main へ入れる PR（以下「切り替えの PR」）を基準に、次の順にする。スプリントで進める場合、切り替えの PR はスプリントの PR（スプリントブランチから main へ出す PR）である。実装の単位（実装を PR に分ける単位）ごとの PR はスプリントブランチ宛てなので、切り替えの PR ではない。

- ruleset から外すのは、切り替えの PR をマージする直前である。ジョブを消す単位の PR をマージする時点では、main にジョブが残っているので ruleset を変えない
- この手順は切り替えの PR の本文に書く
- 打ち直す `required-checks-check` は、切り替えの PR のものである

```mermaid
sequenceDiagram
    participant P as 切り替えの PR（main 宛て）
    participant A as AI（承認を受けて操作）
    participant G as main の ruleset
    participant O as ほかの開いている PR
    P->>P: markdown-link-check と required-checks-check を除くチェックが通るのを待つ
    A->>G: 必須から markdown-link-check を外す
    A->>P: required-checks-check を打ち直し、通ることを確かめて merge queue へ入れる
    P-->>G: マージ（ジョブが main から消える）
    A->>O: 切り替えの間に required-checks-check が落ちた PR のブランチを main へ追従させる
```

- ruleset から外す前は、切り替えの PR の `required-checks-check` は必ず落ちる。PR はジョブ `markdown-link-check` を消すのに、ruleset にはその名前が必須として残り、「消えた必須」と判定されるためである。ruleset から外した後に打ち直せば通る（この検査は実行のたびに今の ruleset を読む）
- ruleset を変える前に今の必須の一覧を読み、`markdown-link-check` の 1 件だけを除いて書く。書いた後に読み直す
- 切り替えの間に落ちた PR は、打ち直し（re-run）では直らない。打ち直しは元のコミットのワークフローを使うためである。main の取り込みで新しい実行を起こす
- 切り替えの PR がマージできないと分かったら、ruleset へ `markdown-link-check` を戻す
- マージの後に次のコマンドを打ち、0 で終わることを確かめる

```bash
python3 scripts/check-required-checks.py --repo devbasex/ai-plugins --branch main
```

## 非機能の実現方式

| 条件 | 実現方式 |
| --- | --- |
| 運用・保守性: 外向きリンクの検査の出力で、直す文書とリンクが分かる | 出力の 1 行に、リポジトリのルートからの文書のパスと、書かれたままの宛先を載せる |

## 決定の記録

各決定の「根拠」の `Value` は、このプロジェクトの判断基準（MVV）の項目を指す。

### 決定 1: 残す検査を打つ場所を 1 つにするため、ジョブ markdown-link-check を消して runtime-plugin-validate に寄せる

- **質問**: 残す 2 つの検査（外向きリンク・旧い呼び出し）を、どのジョブで打つか
- **選んだ案**: 両方を `validate-runtime-plugins.sh` から打ち、ジョブ `markdown-link-check` を消す。手元でも同じ 1 コマンドで確かめられる
- 採らなかった案: ジョブ名 `markdown-link-check` を残して中身を差し替える（ruleset の操作は要らない。ただし、リンクの検査をやめた後も名前はリンクの検査を指し、その名前の下に旧い呼び出しの検査が残る）
- 採らなかった案: 新しい名前のジョブを作る（必須のチェックの追加と削除の 2 つの切り替えになる）
- **代償**: ruleset の変更が 1 回要る。切り替えの間は、ほかの PR の `required-checks-check` が落ちることがある
- 根拠: Value 3「手順は使うほど増えるのではなく、減っていく」・Value 11「同じ規則・定数・処理は 1 か所にまとまり、ほかはそこを参照する」（MVV バージョン 11）

### 決定 2: 外向きリンクの検査を保つため、今のリンクの読み取りを使う小さい専用のスクリプトを置く

- **質問**: 配る Skill の外向きリンクの検査を、何で行うか
- **選んだ案**: `scripts/check-plugin-links.py` を新設し、`lib/md.py`（markdown-it-py。LIB3）のリンクの読み取りを使う。呼び出し元が無くなる読み取り（アンカー・行の位置）は削る。つまり、リンクの読み取りはライブラリを使い、宛先がプラグインの中か外かの判定は自前で作る
- 採らなかった案: lychee（LIB1）。`--root-dir` は `/` で始まるリンクの解決先を指定するもので、確かめた範囲では、「この文書のリンクはこのディレクトリの中」という制限を指定する方法が無い
- 採らなかった案: remark-validate-links（LIB2）。目的がリンク先の実在の検査で、ディレクトリごとの制限を指定する方法は、確かめた範囲では無い。Node の依存が増える
- 採らなかった案: `check-markdown-links.py` を名前のまま削り込む（名前が「リンク全般の検査」と読める）
- 採らなかった案: `check-cross-skill-refs.py` へ足す（この検査の合否が変わり、合否を変えないという受け入れ条件 6 に反する）
- 採らなかった案: `lib/validate_manifests.py` へ足す（定義ファイルの形の検証で、責務が違う）
- **代償**: 数十行の自前の検査を保守する
- 作り方: 自前で作る・ライブラリやサービスを使う
- 比べた候補: LIB1 / LIB2 / LIB3
- 根拠: Value 9「1 つのモジュール・クラス・関数が 1 つの責務を持ち、名前から役割が読める」・Value 12「広く利用され、メンテナンスが活発で実績のある、著名かつ最新のものがあればそれが使われ、独自実装はできるだけ避けられる」（MVV バージョン 11）。リンクの読み取りは広く使われるライブラリに任せる。リンク先がプラグインの中かどうかの判定だけは、要件を満たすものが見つからなかったので自前で書く

### 決定 3: 配る Skill を漏れなく見るため、対象を plugin.json を持つプラグインの Skill にする

- **質問**: 「配る Skill」をどう決めるか
- **選んだ案**: `.claude-plugin/plugin.json` を持つディレクトリの `skills/<名前>/`。一覧の書式（`skills.json`・`*-skills.txt`）に依らず、`playwright-kit` と MCP のプラグインも入る。2026-11-30 に同じ範囲を読み、外向きのリンクは 0 件だった
- 採らなかった案: 今のまま `manifests/skills.json` を持つプラグインだけ（受け入れ条件 3 の「プラグインとして配る Skill」を満たさない）
- **代償**: `skills/` の直下の文書（`AUTHORING.md`）は、今と同じく対象外のままになる。`AUTHORING.md` はプラグインのディレクトリにあるので、利用者の環境へもコピーされる。そのため、`AUTHORING.md` が `docs/` を指すリンク 5 か所（宛先は 4 つ）は利用者の環境では開けない。それでも直さない理由は次の 3 つである。(1) リンク先は、このリポジトリで Skill を編集する人向けの手順・実測の記録・公式文書のコピーである。(2) 製品の Skill が `AUTHORING.md` を参照するのは、`AUTHORING.md` の本文に直接書かれた基準を読ませるためで、利用者の作業にこれらのリンク先は要らない。(3) 要求の受け入れ条件 3 が対象にするのは Skill の文書である
- 根拠: Value 4「ai-plugins の流儀を、使う側のプロジェクトに持ち込まない」（MVV バージョン 11）。STD2

### 決定 4: README のリンク切れで CI を落とさないため、check-plugin-refs の `check --tree current` の判定は .md を読まない

- **質問**: 指示書と README に書かれた `plugins/ndf/` のパスを、引き続き調べるか
- **選んだ案**: `check --tree current` の判定から `.md` のファイルを外す。workflow・設定・このリポジトリの検査のコード（`scripts/` と、ルートの `tests/` など）は、今のまま判定する
- 採らなかった案: `.md` のリンクの宛先だけを除いて地の文とコマンドは調べる（Markdown を解析して除く処理を足すことになり、文書の参照の追跡が残る）
- 採らなかった案: 走査の一覧（`SCAN_PATHSPEC`）から `.md` を外す（終わった入れ替え用の `swapped` と `apply` の対象まで変わる）
- **代償**: 指示書や README のコマンドが指すスクリプトが消えても、CI は知らせない。レビューで見る
- 根拠: Value 3「手順は使うほど増えるのではなく、減っていく」（MVV バージョン 11）。要求の受け入れ条件 1・5

### 決定 5: 手順を増やさないため、リンクに頼らない書き方の決まりは足さない

- **質問**: 消えるかもしれない相手へのリンクに頼らない書き方を、決まりにするか
- **選んだ案**: 足さない。文書の書き方の基準には、Issue と PR について「内容を書いた後ろにリンクを添える」という決まりが既にある
- 採らなかった案: 基準へ「ファイルへのリンクも内容を先に書く」を足す（全部の書き手とレビューに確認が 1 つ増え、リンクの追跡をレビューへ移すことになる）
- **代償**: リンクだけで中身を指す文は、リンク先が消えると読み手が内容を失う
- 根拠: Value 3「同じ手当てが繰り返されたら、まずその手順そのものを無くす」（MVV バージョン 11）

### 決定 6: 付け替えを無くすため、固定のコミットの URL へ付け替える運用もやめる

- **質問**: 文書を消すときに、残る文書のリンクを固定のコミットの URL へ付け替える運用を残すか
- **選んだ案**: やめる。`issues/README.md` の「完了した課題の扱い」の指示も削る（日付のある記録ではなく、今の運用の案内のため）。すでに固定した URL は残す
- 採らなかった案: 固定の URL への付け替えだけ残す（付け替えそのものである）
- **代償**: 消した文書を指すリンクは開けなくなる。読み手は git の履歴から探す
- 根拠: Value 3「手順は使うほど増えるのではなく、減っていく」（MVV バージョン 11）。要求の S4

### 決定 7: 結果の来ないチェックを待たせないため、ruleset を先に外して 1 つの PR でマージする

- **質問**: ruleset の変更とジョブの削除を、どの順で行うか
- **選んだ案**: 切り替えの PR（ジョブの削除を main へ入れる PR。「処理の流れ」）をマージする直前に ruleset から外し、すぐマージする
- 採らなかった案: PR を 2 本に分ける。1 本目で `required-checks-allow.json` の追加待ち（`awaiting`）へジョブ名 `markdown-link-check` を載せる。ruleset の必須のチェックから外してから、2 本目でジョブを消す。`awaiting` に載せた名前は、必須に無くても「未登録」の失敗にならない。そのため、ジョブが残る間もほかの PR は落ちない。ただし PR が 2 本になり、1 本目の宣言は 2 本目で消すだけのものになる
- 採らなかった案: マージの後に ruleset の必須のチェックから外す（切り替えの PR が、結果の来ないチェックを待ってマージできない）
- **代償**: 切り替えの数分の間に実行された `required-checks-check` は落ち、そのブランチは main の取り込みが要る
- 根拠: Value 5「完璧なものより、小さく「たぶん動く」ものが早く届く」・Value 3（MVV バージョン 11）。STD1

## 影響と危険

- **働く範囲**: CI・検査・指示書の変更はこのリポジトリだけで働く。5 つの Skill の手順の変更は、NDF を使うすべてのリポジトリで働く
- **プロジェクトごとに違うもの**: 設定も引数も足さない。利用者が自分で置いたリンクの検査には触れない
- **当たるモード**: このスプリントは、開発の進め方の区分（モード）の `standard` で進める。利用先ではモードが `documentation`（文書だけの変更）・`light` のときの完了の定義と、確定仕様化の手順が変わる

壊れうる箇所と扱いは次のとおりである。

| 箇所 | 扱い |
| --- | --- |
| 実装の単位（実装を PR に分ける単位）ごとに PR を出すと、ジョブを消した後の単位の PR が、`.ndf/project.json` に残る `markdown-link-check` を待つ恐れがある | 単位の PR が待つチェックは実装の開始時に固定される。開始前に `workflow.unit_required_checks` へ `markdown-link-check` を除いた一覧を宣言し、ジョブを消す単位で削る（実装計画の「実装の開始前の準備」） |
| スクリプトを消した後に、`plugins/ndf/skills/` に名前が残ると旧い呼び出しの検査が落ちる | `AUTHORING.md` を同じ単位で直す |
| `test_check_required_checks.py` は、実物の workflow と固定の必須の一覧を突き合わせる | ジョブの削除と同じ単位で一覧を直す |
| 同じファイルを触る開いている PR | 2026-11-30 に開いている PR の変更ファイルを、検査・workflow・`.ndf/project.json`・4 つの Skill で絞った。当たりは PR 4548 の `quality-gates/references/design-match.md` だけで、この設計は触らない。後から対象に足した `development-workflow/references/workflow-modes.md` を変える開いている PR は、同じ日に調べて 0 件だった |
| CHANGELOG の廃止（#4882）の実装が、指示書や `.ndf/project.json` を同時に変える | 後からマージする側が main を取り込んで直す |

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス | コードと CI を持つ | 確定仕様化と完了の判定で、AI がリンクの追跡をしなくなる。利用者の CI は変わらない | 無し |
| モバイルアプリ | コードと CI を持つ | 同上 | 無し |
| 業務文書だけ（`documentation`） | 文書が成果物 | 完了の条件からリンク切れの確認が無くなり、事実確認・記法・行数が残る。リンクの確認が要るチームは、受け入れ条件か自分の CI に置く | 無し |

### このリポジトリだけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| 必須のチェックの名前（`markdown-link-check` を外す） | main の ruleset と `.ndf/project.json` の `ci.required_checks` | #4883 |
| 配る Skill の外向きリンクの検査 | `scripts/`（このリポジトリの CI） | #4883 |

## テスト設計

| 受け入れ条件 | どの振る舞いを確かめるか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・2 | 存在しないファイルと見出しへのリンクを足し、リンクされた `.md` を消した試しの変更で、文書を読む検査のコマンドが通る（手動確認）。`check-plugin-links.py` は、プラグインの中を指す無いファイルへのリンクを通す。`check-plugin-refs.py check --tree current` は、`.md` だけが指す無いパスで落ちない | 実在の確認を足すか、`.md` の除外を外すと落ちる |
| 3 | 配る Skill の文書の外向きリンクで終了コード 1 になり、文書名と宛先が出る。中を指すリンクと `skills/` の直下の文書は通る。`manifests/skills.json` の無いプラグインの Skill でも落ちる | 判定を常に通す、対象を `skills.json` のあるプラグインに戻すと落ちる |
| 3・4 | `validate-runtime-plugins.sh` が 2 つの検査を、リポジトリのルートを引数で渡して呼ぶ | 呼び出しの行を消すと落ちる |
| 4 | 旧い呼び出しの検査の今のテストが通る | 中身は変えない |
| 5 | `check-plugin-refs.py` が workflow・設定・コードの指す無いパスで落ちる | `.md` 以外まで除くと落ちる |
| 6 | 残す検査の今のテストが通る | 中身は変えない |
| 7〜11・15 | レビューで見る（`.md` の文言を確かめるテストは書かない） | — |
| 12 | `test_check_required_checks.py` が、実物の workflow と直した一覧で失敗 0 件になる。CI の `required-checks-check` が通る | ジョブか一覧の片方だけを直すと落ちる |
| 13 | 切り替えの PR の本文の手順を管理者が読み、マージの後に `check-required-checks.py` を打つ（手動確認） | — |
| 14 | 全体テスト・`claude plugin validate .`・CI | — |

ファイルと関数の粒度は、詳細設計書（[issue-4883-design-detail.md](./issue-4883-design-detail.md)）にある。

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4883 | 実装する | — | `scripts/check-plugin-links.py`、`scripts/tests/test_check_plugin_links.py`、`scripts/check-markdown-links.py`、`scripts/tests/test_check_markdown_links.py`、`scripts/lib/md.py`、`scripts/validate-runtime-plugins.sh`、`scripts/tests/test_validate_wiring.py`、`scripts/check-plugin-refs.py`、`scripts/tests/test_check_plugin_refs.py`、`scripts/check-skill-repo-assumptions.py`、`scripts/tests/test_check_required_checks.py`、`scripts/ci-heavy-skip.py`、`scripts/pytest-shard-seconds.json`、`.github/workflows/runtime-plugin-validate.yml`、`.github/pull_request_template.md`、`.ndf/project.json`、`AGENTS.md`、`CONTRIBUTING.md`、`issues/README.md`、`plugins/ndf/skills/AUTHORING.md`、`plugins/ndf/skills/plan-to-spec/SKILL.md`、`plugins/ndf/skills/plan-to-spec/references/excerpt.md`、`plugins/ndf/skills/quality-gates/SKILL.md`、`plugins/ndf/skills/quality-gates/references/definition-of-done.md`、`plugins/ndf/skills/tdd-cycle/SKILL.md`、`plugins/ndf/skills/tdd-cycle/references/test-quality.md`、`plugins/ndf/skills/ml-model-structure/SKILL.md`、`plugins/ndf/skills/development-workflow/references/workflow-modes.md`、`docs/specifications/README.md`、`docs/specifications/doc-consistency-checks.md`、`docs/specifications/removed-rebuild-design-docs.md`、`docs/specifications/ndf-rebuild.md`、`docs/specifications/runtime-plugin-distribution.md`、`docs/specifications/ndf-whole-test-duration.md`、`docs/specifications/cross-refactoring-apply-intake.md`、`docs/specifications/cross-refactoring-lint-suite-and-ci-coverage.md`、`docs/specifications/cross-refactoring-round-tests-and-assess.md`、`docs/specifications/cross-review-evidence-based.md`、`docs/specifications/cross-review-launch-outcome.md`、`docs/specifications/cross-review-participants-and-seats-10x.md`、`docs/specifications/ndf-design-phase.md`、`docs/specifications/ndf-development-document-roles.md`、`docs/specifications/ndf-document-rebuild.md`、`docs/specifications/ndf-parallel-cross-repo-lane.md`、`docs/specifications/ndf-post-release-records-close-gate-and-handoff-sections.md`、`docs/specifications/ndf-relay-docs-match-11-wrapper.md`、`docs/specifications/ndf-relay-launch-failure.md`、`docs/specifications/ndf-release-readme-update-info.md`、`docs/specifications/ndf-repo-assumptions-check.md`、`docs/specifications/ndf-workflow-unit-and-gates.md` |

確定仕様は、検査を打つ・CI が落とす・リンクを付け替えて保つという記述を直す。`doc-consistency-checks.md` は、リンクの検査の仕様を削り、次の 3 つを持つ形にする。用語集がこの文書を出典にしているため、ファイル名は変えない。

- 版数の例の検査
- 配る Skill の外向きリンクの検査
- 追跡をやめたことと理由

## 人へ残す判断

レッドラインは、人の承認が要る判断の分類である。

| 判断 | 当たるレッドライン | なぜ当たるか |
| --- | --- | --- |
| main の ruleset の必須のチェックから `markdown-link-check` を外す（決定 1・7） | C2 | マージの条件を変える。この設計の承認で見て、操作は切り替えの PR のマージの直前に行う |
| `.ndf/project.json` と `AGENTS.md` の運用の記述を書き換える | C7 | 利用者の設定と指示書の書き換え。実装の中でコミットし、承認ゲートで見る |

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| ほかの検査がリンク切れで落ちないこと | `ndf check` の各規則と pytest がリンク先の実在を見ないことは、コードを検索して見当を付けただけで、検査を実行しては確かめていない。実装で、切れたリンクを足した試しの変更に検査を打って確かめる |
| 実装の単位の PR が待つチェックの読み先 | 実装の工程は、単位の PR が待つチェックの一覧を `.ndf/project.json` から決める。ジョブを消した単位より後の単位の PR について、どのブランチの `.ndf/project.json` から決めるかは、この設計では確かめていない。実装計画で単位を分けるときに確かめる |
| 切り替えの間に落ちる PR の数 | 切り替えの時点で開いている PR しだいで、事前には決まらない |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 必須のチェックの切り替えと、配るプラグインのコピーの範囲が決定を左右する |
| 主要な製品 | 調べない | 追跡をやめることは利用者が決めていて、解き方を比べる問いが無い |
| ライブラリとサービス | 調べる | 外向きリンクの検査を自前で作るかを決める |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | GitHub の必須のステータスチェック | 起動しなかった workflow の必須のチェックは結果待ちのままマージを止める。merge queue には `merge_group` の起動が要る | 決定 7 の順序 | https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks （2026-11-30。検索結果の要約で確かめた） |
| STD2 | Claude Code のプラグインの読み込み | 導入でコピーされるのはプラグインのディレクトリで、外のファイルを指す相対パスは使えない | 決定 3 | https://code.claude.com/docs/en/plugins/loading （2026-11-30。検索結果の要約で確かめた） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | lychee | 0.24.2 | Apache-2.0 | 2026-05-01 | 無し | 満たさない（ディレクトリの中に限る指定が確かめた範囲に無い） | `gh api repos/lycheeverse/lychee/releases/latest`、https://lychee.cli.rs/recipes/root-dir/ （2026-11-30） |
| LIB2 | remark-validate-links | 13.1.0 | MIT | 2025-02-21 | 無し | 満たさない（同上） | `https://registry.npmjs.org/remark-validate-links`、`gh api repos/remarkjs/remark-validate-links` （2026-11-30） |
| LIB3 | markdown-it-py（導入済み） | 4.3.0 | MIT | 2026-11-10 | 無し | リンクの読み取りを満たす | `https://pypi.org/pypi/markdown-it-py/json`、`gh api repos/executablebooks/markdown-it-py` （2026-11-30） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| lychee と remark-validate-links にディレクトリごとの制限の指定が無いこと | 検索 2 回（`lychee ... root-dir`、`remark-validate-links ... outside repository root`） | 指定は見つからなかった。全部の設定項目は読んでいない |

調べた量: 候補 5 件・取得の試み 12 回。
