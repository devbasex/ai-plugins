# リリース: 変更点を版上げの PR の本文に機械で組み、GitHub Release で届ける（#4882）

これまで変更点は AI が版上げのたびに手で組み直して `CHANGELOG.md` に書き足しており、ファイルは 1 週間で 700 行増え、手作業と誤りも生んでいた。この設計では、版上げの PR を組み立てるときに、そのバージョンに入る各 PR（以下「含む PR」）の本文から、NDF が単位（プラグイン）ごとの変更点を機械で組んで版上げの PR の本文に載せ、公開の処理がそれを GitHub Release の本文へコピーする。あわせて、版上げのコミットに変更点の SHA-256 を書き、本文の変更点がその値と違えば承認も公開も進まないようにする。さらに、CHANGELOG を読み書きするコード・設定の項目・このリポジトリの CHANGELOG を無くす。採らなかった案は「決定の記録」に、外部の製品とツールの調査は末尾の「外部の調査」にある。

## 今の姿

何が起きたか・目的・受け入れ条件は要求仕様（[issue-4882-requirements.md](./issue-4882-requirements.md)、正は #4882 の本文）にある。この文書は「どう解くか」と「なぜその解き方か」だけを書く。

次の図は、2026-11-30（`ndf` 11.0.58）までの変更点の流れである。太い枠の 3 つが、この設計で変える箇所である。

```mermaid
graph TD
    A[実装の PR の本文<br/>利用者向けの変化・移行の手順] --> B[組み立て assemble<br/>CHANGELOG に題名だけ書く]
    B --> C[AI が手で本文を組み直し<br/>CHANGELOG へコミット]
    C --> D[承認資料の提示と承認<br/>HEAD のコミットに対して]
    D --> E[公開 publish<br/>CHANGELOG のセクションを読む]
    E --> F[GitHub Release]
    style B stroke-width:4px
    style C stroke-width:4px
    style E stroke-width:4px
```

設計に要る今の構造は次のとおりである（`plugins/ndf/src/ndf/domains/release/` の下）。

| 箇所 | 今の振る舞い |
| --- | --- |
| 組み立て（`assemble.py` の `_write`） | 本番のバージョンで `CHANGELOG.md` があれば、単位ごとに見出しと含む PR の題名の行を書く。書いてよいパスに CHANGELOG を足す |
| CHANGELOG の部品（`changelog_decide.py`） | セクションを組む・差し込む・読み出す。組み立てと公開だけが呼ぶ |
| 含む PR の取得（`gather.pull_facts`） | GraphQL で題と CI の結論だけを読む。本文は読まない |
| 承認資料（`materials_decide.render`） | 「利用者向けの変化」は、リリース対象のファイルの件数だけを出す（PR の本文を読まない。不具合 #2601「承認資料の『配布物の変化なし』が、配布されるファイルの変化を見ずに PR 本文の『利用者向けの変化: 無し』だけで付く」 https://github.com/devbasex/ai-plugins/issues/2601 の直し） |
| 承認の証跡（`trail.py`・`approval_decide.py`） | 提示は「提示したコミット」と資料の SHA-256 を、回答は「承認したコミット」を持つ。判定は、承認したコミットが PR の今の HEAD である回答で決まり、本文の変化を見ない |
| 公開（`tagging.py` の `_publish_at`） | 公開するコミットの中身の CHANGELOG から、その単位とバージョンのセクションを読んで Release の本文にする。無ければ `<名前> v<バージョン>` の 1 行 |
| 設定 | `.ndf/release.json` の `changelog`、`.ndf/project.json` の `branch_strategy.release.changelog_heading`、`.ndf/instructions.json` の `released.source: changelog` |
| リリースのコミット | 件名 `Release: <単位> v<バージョン>` と、行 `Ndf-Included-Pulls: #…`（単位が 2 つ以上なら単位ごとの行 `Ndf-Unit-Pulls: <単位> <バージョン> #…` も）を持つ |

PR とバージョンの対応づけ（`scripts/lib/release_map.py`）は、CHANGELOG のセクションの `#番号` を第 1 の手がかりにしている。

## 文脈と制約

- 承認は PR の HEAD のコミットに対して数える。本文を書き換えても HEAD は動かないので、変更点を本文へ移すだけだと、承認の後の書き換えを見落とす。承認の方式は、NDF の証跡（`approval.via: gate`）と GitHub のレビュー（`review`）の 2 つがあり、人が画面からマージする設定もある。書き換えはどの場合も捕まえる必要がある
- GitHub の PR の本文は 65,536 文字まで、Release の本文は 125,000 文字までである（外部の調査の STD2・STD3）。承認資料の提示は、承認資料の全文にマーカーと数行を足して PR のコメントに投稿する。コメントにも本文と同じ上限がある
- 公開の処理は本番ブランチへの push で workflow が打ち、打ち直してよい（足りないものだけを作る）。既にあるタグと Release は変えない（P3）
- 含む PR を集める範囲の起点は、バージョンの単位ごとに違う。範囲の終点まで本番ブランチへ入った PR は、どの単位の範囲にも入りうる
- 普及のフェーズの前なので、無くす設定の項目を読み続ける後方互換は持たない（要求の前提 2）。移行は `ndf settings migrate` で行う
- 版上げの PR は workflow の権限（`NDF_RELEASE_TOKEN`）で作られる。本文の書き換えには、その PR に書き込める権限が要る
- 不具合 #2601 の直し（[承認資料の「配布物の変化なし」の誤り](https://github.com/devbasex/ai-plugins/issues/2601)）を保つ。承認資料の「利用者向けの変化」の件数と「利用者向けの変化なし」の表示は、リリース対象のファイルの変化だけで決める。実装の PR の本文が「無し」であることは別の扱いで、変更点にその PR を題名の 1 行で載せることだけを決める

## 解き方の全体像

```mermaid
graph TD
    A[実装の PR の本文] --> B[組み立て assemble<br/>単位ごとに変更点を組む]
    B --> C[版上げの PR の本文<br/>承認資料と変更点]
    G[組み直し notes] -->|本文の変更点を<br/>置き換える| C
    B -->|変更点の SHA-256| H[版上げのコミット]
    G -->|変わったら<br/>コミットを足す| H
    H --> D[承認の判定と公開<br/>本文の値と照らす]
    C --> D
    D --> E[公開 publish<br/>本文から単位の変更点を読む]
    E --> F[GitHub Release]
```

この設計では、実装を終えた後に次の形にする。

- 組み立てが含む PR の本文を読み、単位ごとの変更点を版上げの PR の本文にマーカーで囲んで載せる。単位ごとの変更点の SHA-256 は、版上げのコミットに書く。`CHANGELOG.md` は読みも書きもしない
- 承認の前に含む PR の本文を直したら、新しいサブコマンド `ndf release-steps notes --pr <版上げの PR>` で組み直す。PR は閉じない。変更点を置き換え、値が変わったときは版上げのブランチに空のコミットを足す
- 本文の変更点がコミットの値と違えば、提示と回答は止まり、判定は承認を数えない。変更点を正しく組み直すと HEAD が動くので、前の承認は今と同じ仕組みで外れる
- 公開は、公開するコミットで本番へ入った版上げの PR を 2 つの方法（コミットから引く・リリースブランチの名前で引く）で探す。その本文からその単位の変更点を読み、コミットの値と一致するときだけ Release の本文にする。版上げのはずの PR が見つからない・読めない・値が違うときは、Release を作らずに止まる
- このリポジトリでは `CHANGELOG.md` と `docs/changelog/before-ndf-v10.md` を消す。README は GitHub Releases の一覧を指す。PR とバージョンの対応づけは、リリースのコミットの行から読む

## ドメインモデル

### コンテキスト

| コンテキスト | 何の語が 1 つの意味に決まるか |
| --- | --- |
| リリース（`ndf-release`） | 版上げの PR・変更点・含む PR・承認の証跡・GitHub Release |

コンテキストは 1 つで、ほかのコンテキストとの関係は変わらない。

### 集約

| 集約 | オーナー（書き換えてよいもの） | 根 | エンティティ | 値オブジェクト |
| --- | --- | --- | --- | --- |
| 変更点 | 組み立て（`assemble`）と組み直し（`notes`） | 版上げの PR の本文の、単位 1 つ分の変更点のブロック | — | 単位とバージョン・含む PR の番号の並び・利用者向けの変化の箇条・移行の手順の箇条 |
| 変更点の SHA-256 の記録 | 組み立てと組み直し | 版上げのブランチのコミットの行 | — | 単位・バージョン・変更点の SHA-256 |
| 承認の証跡 | 提示（`present`）と回答（`answer`） | 証跡のコメント | — | 承認したコミット・資料の SHA-256（今と同じ） |
| GitHub Release | 公開（`publish`） | Release | — | タグ・題・本文 |

変更点は版上げの PR の本文の中にだけ持つ。ほかの場所（承認資料のコピー・Release）は、この本文から作る。

### 不変条件

| # | 集約 | 条件 | 破れたときの扱い |
| --- | --- | --- | --- |
| I1 | 変更点 | 単位の変更点は、その単位のブロックに並べた番号の PR の本文だけから組む。組んだ後に人や AI の編集を挟まない。どの単位のディレクトリも変えていない PR（単位の外の PR）で移行の手順か利用者向けの変化を持つものは、代表の単位（リリースブランチの名前のバージョンを決める単位）のブロックに並べる（決定 2） | 本文の値がコミットの値と違うので、承認も公開もできない。組み直しで本文から作り直す |
| I2 | 変更点 | 含む PR の本文を 1 件でも取得できないとき、または組んだ本文が長さの上限（下の「版上げの PR の本文の変更点のブロック」の「長さ」）を超えるときは、版上げの PR を作らず、組み直しなら本文を書き換えない | 失敗として理由を返す |
| I3 | 承認の証跡 | 版上げのブランチにコミットの値があるとき、本文の各単位の変更点の SHA-256 がその値と一致しなければ、提示せず、回答を書かず、承認を数えない | 提示と回答は止まる。判定は `stale` にする |
| I4 | GitHub Release | Release の本文は、その単位のブロックの中身から作り、ほかの単位の箇条を含まない。版上げに見えるコミットで PR が見つからないとき、PR を読めないとき、ブロックがコミットの値と違うとき、伏せる値があるときは Release を作らない | 公開を止め、原因を直して公開の実行を再実行すると作る |
| I5 | GitHub Release | 既にある Release は変えない | 作らずに `exists` を返す（今の振る舞い） |
| I6 | 変更点 | NDF は `CHANGELOG.md` を読まず、書かない | — |

### ドメインイベント

| # | イベント | 発生元 | 受け手 |
| --- | --- | --- | --- |
| E1 | 版上げの PR を組み立てた | 組み立て（workflow） | 承認資料の提示 |
| E2 | 版上げの PR の本文に変更点を載せた | 組み立て | 提示・回答・公開 |
| E3 | 変更点を直して組み直した | 組み直し（会話のセッション） | 承認の判定（`approval-check` がコミットの追加と本文の編集で起動する） |
| E4 | リリースを承認した | 回答 | マージ |
| E5 | GitHub Release を公開した | 公開（workflow） | 利用者 |

## 構成要素

| 要素 | 責務 |
| --- | --- |
| 変更点の部品（新設 `notes_decide.py`） | 実装の PR の本文からセクションを取り出し、単位ごとのブロックを組む・本文から読み戻す・置き換える・SHA-256 を求める。置き換える箇条を当てる。コミットの行を書く・読む。純粋な関数 |
| 含む PR の取得（`gather.py`） | 題と CI に加えて本文を読む。範囲の PR ごとに、その PR のコミットが変えたファイルを git から読む |
| 組み立て（`assemble.py`） | CHANGELOG を書かず、単位ごとのブロックを本文に載せ、その SHA-256 の行を版上げのコミットに書く。長さを push の前に確かめる |
| 承認資料（`materials_decide.py`） | 「利用者向けの変化」に、ファイルの件数に続けて単位ごとのブロックと、代表の単位に載せた単位の外の PR と、どの単位にも載らない PR を出す |
| 組み直し（新設 `notes.py` とサブコマンド `notes`） | 本文のブロックの番号から PR の本文を読み直し、ブロックを置き換える。値が変わったら、全単位の行を持つ空のコミットを版上げのブランチに足す。承認済みの PR で値が変わったら知らせる |
| 承認の提示と判定（`trail.py`・`approval_decide.py`・`land.py` の GitHub のレビューの判定） | 本文のブロックをコミットの値と照らす。違えば、提示せず、回答を書かず、承認を数えない。証跡の形は変えない。コミットの値は head の SHA が同じ間は変わらないので、1 回の実行で head ごとに 1 度だけ読んで使い回す。本文は、判定のために読んだ PR の値を使う（読み直さない） |
| 本文の伏せ字（`adapters/publish.py`） | 呼び手が引数で指定したときだけ、変更点のブロックの内側を、打つ環境に依らない規則で検査する（下の「ブロックの伏せ字」） |
| 承認資料の確認（`domains/docrebuild/gate.py`・`gate_decide.py`・`domains/records/reading.py` と起動指示 `contracts/worker/document-rebuild-gate.md`） | 変更点のブロックを読み手役に読ませず、直させない。ブロックを目印に置き換える関数と戻す関数は `reading.py` に 1 組だけ置く（下の「承認資料の確認（`gate`）とブロック」） |
| 公開（`tagging.py`） | 公開するコミットで本番へ入った PR を探し（版上げに見えるのにコミットから引けなければ、リリースブランチの名前で引き、それでも無ければ読み直す）、その PR の本文から単位のブロックを取る。コミットの値と照らし、伏せ字の検査に通してから Release の本文にする |
| 設定（`ndf_settings.py`・`names_decide.py`・スキーマ・改名表・`ndf settings migrate`） | CHANGELOG の項目を無くし、残っていれば名前と移行のコマンドを示して止める。`migrate` が消す |
| このリポジトリのスクリプト（`scripts/`） | PR とバージョンの対応づけと、トークン消費の記録の注記を、タグとリリースのコミットから作る |
| 手順書・文書 | CHANGELOG の手順を消し、変更点と GitHub Release の案内へ置き換える |

`changelog_decide.py` は消す。

## 入出力のコントラクト

### 版上げの PR の本文の変更点のブロック

承認資料の「## 利用者向けの変化」のセクションに、単位ごとに次の形で置く。マーカーの名前空間（`ndf`）は `identity.FIXED_WORDS["workflow_namespace"]` から作る。

```markdown
## 利用者向けの変化
- ndf: リリース対象のファイル 12 件
- どの単位のディレクトリも変えていないので ndf に載せた PR: 無し
- どの単位の変更点にも載らない PR: #4855
- 当たらなかった置き換える箇条: 無し

### ndf 11.0.59
<!-- ndf:release-notes ndf 11.0.59 #4820 #4899 -->
#### 利用者向けの変化

- 開発コンテナの再起動などで…（#4820）
  - 実行中の計画へ `start` を打っても…
- 並列の計画のオーガナイザーの仕事を…（#4899）

#### 移行の手順

- 前の版で作って動いている…（#4820）
<!-- ndf:release-notes-end -->
```

| 項目 | 決まり |
| --- | --- |
| 開始のマーカー | `<!-- ndf:release-notes <単位> <バージョン> #<番号>… -->`。番号はその単位の変更点に載せた PR（小さい順）。0 件なら `none` |
| 項目の取り方 | セクションは次の `## ` の見出しの前までである（コードブロックの中の行は見出しにも箇条にも数えない）。行頭が `- ` の行から、次の行頭が `- ` の行の前までを 1 項目にする。続きの行・子の箇条・コードブロック・後ろの地の文は項目に含め、字下げの無い行は 2 つ字下げする。1 行も落とさない。最初の箇条より前に地の文があるとき（箇条が 1 つも無いセクションを含む）は、`- <題名>（#番号）` の項目の下に字下げして置く |
| 利用者向けの変化 | 番号の順に、各 PR の `## 利用者向けの変化` の項目の 1 行目の末尾へ `（#番号）` を付ける。子の箇条は親の下に 1 階層の入れ子（`  - `）で残す。セクションが無い PR と、中身が「無し」「なし」だけの PR は `- <題名>（#番号）` の 1 行 |
| 移行の手順 | 番号の順に、各 PR の `## 移行の手順` の項目を `（#番号）` つきで並べる。「無し」「なし」だけの PR は載せない。0 件なら見出し `#### 移行の手順` を置かない |
| 置き換える箇条 | PR は `## 置き換える箇条` に `- #<指す PR>: <文>` と書く。指す PR が同じブロックにあれば、PR 番号の大小やマージの順を問わずに当てる。`<文>` と指す PR の項目の 1 行目を比べる。比べる前に、末尾の `（#N…）` / `(#N…)` を外し、空白の続きを 1 つにする。一致した項目は全体（子の箇条とコードブロックを含む）を利用者向けの変化から外す。指す PR の移行の手順は外さない |
| 当たらない置き換える箇条 | どのブロックでも一致する項目が無い行は、何も外さず、失敗にもしない。承認資料の「当たらなかった置き換える箇条」に `#<書いた PR> → #<指す PR>: <文>` を並べて人に知らせる |
| 変更点の SHA-256 | 単位ごとに、開始から終わりのマーカーまで（両方を含む）の文字列の SHA-256。改行を LF にそろえ、各行の末尾の空白を除いてから求める（GitHub の画面で保存すると改行が変わるため） |
| 長さ | 組んだ本文を提示のコメントの形（本文にマーカー・提示したコミット・資料の SHA-256 の行を足したもの）にして 65,536 文字を超えたら失敗にする。本文だけの長さより長いので、本文の上限も満たす（上限の宣言に足す。値は `contracts/limits/` が持つ）。超えたときの進め方は下の「上限を超えたとき」。組み立ての後に承認資料が伸びた場合は、`present` が投稿の前に同じ長さを確かめ、ブロックの外を縮めるよう返して止まる |
| 伏せ字 | ブロックは、先に本文の伏せ字の検査（`Publisher.guarded`）に下の「ブロックの伏せ字」の規則で通し、通した後の文字列を本文と SHA-256 の両方に使う |

### 上限を超えたとき

組み立てと組み直しは、何も書かずに `stopped`（`limit`）を返し、直す先が分かる情報を付ける。

- `outputs.excess`: 上限を超えた文字数
- `items`: 変更点に載せる PR ごとの `{"kind": "pull", "number", "chars"}`。`chars` はその PR の本文から変更点に入る文字数で、大きい順に並べる

手順書（`release`）には、次の直し方を書く。

1. `chars` の大きい PR から順に、超えた文字数が収まるまで、本文の `## 利用者向けの変化` と `## 移行の手順` を短くする。細かい説明は子の箇条ごと削り、利用者が行う操作は残す。マージ済みの PR の本文も編集でき、直す前の文は GitHub の編集履歴に残る
2. 組み立てを打ち直す（組み直しで超えた場合は `notes` を打ち直す）

項目を NDF が自動で 1 行目に縮める形は採らない。要求の受け入れ条件 6 が、箇条を落とした版上げの PR を作らないと決めているためである。

### ブロックの伏せ字

ブロックの内側は、どの環境で打っても同じ結果になる規則だけで検査する。組み立てと公開は workflow の runner で打ち、組み直し・`gate`・提示は会話のセッションで打つためである。打つ人のアカウント名などで結果が変わると、同じ PR の本文から違う SHA-256 ができる。

| 対象 | ブロックの内側での扱い |
| --- | --- |
| 秘密の形（トークンの形・認証情報の付いた URL・認証ヘッダー） | 今と同じく置き換える |
| 非公開のリポジトリへの参照・ホームのパス・メール（書き先が公開のとき） | 今と同じく置き換える |
| 打った環境のアカウント名（ログインの名前・ホームのディレクトリ名） | 照らさない（`runner`・`node` のような普通の語が本文に出る） |
| 打った環境の秘密の環境変数の値 | 置き換えない。値が含まれていれば、何も書かずに止まる |

この規則は、呼び手が引数で指定したときだけ当てる。指定しない呼び手（レビューのコメント・Issue の作成・記録のコメントなど）は、本文にマーカーがあっても今の検査のままにする。マーカーを引用しただけの文で、アカウント名が公開のリポジトリに出ないようにするためである。

指定するのは次の呼び手である。

| 呼び手 | 規則を当てる範囲 |
| --- | --- |
| 組み立てと組み直し（版上げの PR の本文の書き込み） | マーカーの内側 |
| `gate`（`--gate release` のとき）と提示（`present`） | マーカーの内側 |
| 公開（Release の本文） | 本文の全体（Release の本文はマーカーを持たない） |

内側に数えるのは、開始のマーカーと終わりのマーカーがそろい、間に別の開始のマーカーが無い組だけである。片方だけのマーカーの周りと、組の外側は、今の検査のままにする。

### 承認資料の確認（`gate`）とブロック

`ndf document-rebuild gate` は、変更点のブロックを読み手役に読ませず、直させない。ブロックは実装の PR の本文の文で、版上げの PR で直す手段が無いためである。毎回ブロック全体を読ませる token もかからない。

- 読み手役に渡す承認資料では、ブロックを単位ごとの 1 行の目印に置き換える。目印は「（<単位> <バージョン> の変更点は NDF が入れる。読む対象外）」と読める行である
- 読み手役が終わったら、目印をブロックの元の文字列に戻す。目印の行が消えた・変わった・増えたときは、確認の欠けにする
- 置き換えるのは `--gate release` の承認資料だけである。目印への置き換えと復元は、`domains/records/reading.py` の 1 組の関数で行う

ハッシュと中身を扱う処理は、次の表の形を使う。「目印の形」はブロックを目印に置き換えた本文、「戻した形」はブロックを含む本文である。

| 処理 | 使う形 |
| --- | --- |
| 読ませた本文のハッシュ（`material_hashes` の 1 つ目。読ませた行と完了の行の値、`outputs.material.sha256`） | 目印の形 |
| ファイル全体のハッシュ（`material_hashes` の 2 つ目。`outputs.material.file_sha256`、提示が照らす値、同じコメントの有無） | 戻した形 |
| 承認の前の突き合わせ（`material_matches`。`records reading check --material` と `gate` の前の確認のコピー） | 渡すのは戻した形。1 つ目は関数の中で目印の形にしてから求める |
| 読み直すかの判定（`plan_reads` の、始めの本文と完了の行の比較） | 目印の形 |
| 読み手役に渡すファイル（`material.md`・`previous-material.md`）と、変わった段落の切り出し、残った文の引き継ぎの照合 | 目印の形 |
| 読み手役が返したハッシュの照合（`verify_worker`） | 目印の形。ブロックを戻すのは照合の後 |
| 前の確認のコピーの保存、本文から写した行を変えたかの判定、伏せ字の検査、PR へのコメント | 戻した形 |

確認が途中で止まる場合も、`material.md` を戻した形にしてから結果を返す。目印の残ったファイルが提示に渡らないようにするためである。目印の行が消えたか変わって元の位置に戻せないときは、`material.md` を読ませる前の本文（ブロックを含む）に書き戻す。

変更点の文を直したいときは、含む PR の本文を直して `notes` を打つ。

### Release の本文

ブロックの中身（マーカーを除く）の見出し `#### 利用者向けの変化`・`#### 移行の手順` を `## ` に直したもの。題は今と同じ `<単位> v<バージョン>`。

次の表は、設定の `release.github_release` が真のときの振る舞いである。表の「コミットの行」は、その単位とバージョンの `Ndf-Notes` の行（下の「版上げのコミットの行」）である。

| 公開するコミットの状態 | Release の本文 |
| --- | --- |
| 本番へ入った PR があり、そのコミットに行があり、本文のブロックの SHA-256 が行の値と一致する | ブロックの中身 |
| 同じで、本文にブロックが無いか、値が違う（承認の後や公開の前に本文が直された） | Release を作らずに `stopped`（`cause.kind: precondition`）。GitHub の本文の編集履歴からブロックを戻して再実行すると作る |
| 本番へ入った PR があり、そのコミットに行が無い（手でバージョンを上げた PR） | `<単位> v<バージョン>` の 1 行 |
| 本番へ入った PR が見つからず、公開するコミットが版上げに見える（下の「版上げに見えるコミット」） | リリースブランチの名前で引く（下の「版上げの PR の探し方」）。無ければ同じ実行の中で読み直す。見つかれば上の行に従う。上限まで読んでも見つからなければ、Release を作らずに `stopped`（`github`） |
| 本番へ入った PR が見つからず、版上げに見えない（直接のコミット） | 読み直さずに `<単位> v<バージョン>` の 1 行 |
| PR の一覧・本文・コミットの取得が、404 を含むどの誤りでも失敗した | Release を作らずに `stopped`（`github`）。再実行すると作る |
| Release の本文が伏せ字の検査で変わる（秘密などが入っている） | Release を作らずに `stopped`（`precondition`） |

#### 版上げの PR の探し方

「本番へ入った PR」は、まず `commits/<コミット>/pulls` の一覧のうち、本番ブランチ宛てのマージ済みの PR から次のとおり選ぶ。

| 設定の `merge.commit` と `merge.method` | 選ぶ PR |
| --- | --- |
| `merge`・`squash` | 今の `_released_by_branch` と同じく、マージのコミットが公開するコミットと一致する PR。無くて `merge.method` が `strict` なら、squash で本番ブランチへ入れて閉じた PR |
| `rebase`（保存先がファイルを持つ場合） | マージのコミットの一致を求めない。積み直すと、版数を変えたコミットの後に別のコミットが並び、マージのコミットが版数を変えたコミットと違うことがある |

保存先がファイルを持つ場合、版上げに見えるコミットでここまでに見つからなければ、リリースブランチの名前でも引く。1 つの API の応答だけに公開の全体を預けないためである。

1. そのコミットでバージョンが変わった単位ごとに、バージョンからリリースブランチの名前を作る（設定の書式）。版上げの PR の head は、そのうちのどれかである
2. `pulls?state=closed&base=<本番ブランチ>&head=<所有者>:<ブランチ>` で閉じた PR を引く。ブランチを消した後も引ける
3. マージ済みの PR のうち、そのコミットの行に、出した単位とバージョンの `Ndf-Notes` があるものを選ぶ。この方法ではマージのコミットの一致を求めない

どちらの方法でも、本文のブロックは `Ndf-Notes` の値と照らすので、別の PR の文が Release に届くことは無い。保存先がファイルを持たない `tag` の場合は、出したバージョン自体を `commits/<コミット>/pulls` の PR の head から読むので、名前では引けない。PR の選び方は今のまま変えない。

#### 版上げに見えるコミット

マージの直後は PR の一覧が空で返ることがある。直接のコミットと取り違えないように、次のどれかに当たるコミットは版上げに見えるとする。

- 公開するコミットか、それが持ち込んだコミット（`<コミット>^1..<コミット>`）に、`Ndf-Notes` の行がある
- 公開するコミットの件名が `Release: ` で始まる（版上げの PR の題。squash の件名になる。rebase では版上げのコミットの件名になる）
- 公開するコミットの件名が、リリースブランチからのマージ（`Merge pull request #N from …/<リリースブランチ>` か `Land #N from <リリースブランチ>`）である

1 つ目だけでは足りない。squash の本文はリポジトリの設定で決まり、行が残るとは限らないためである。

読み直しは 10 秒の間隔で 5 回までとする。回数と間隔は上限の宣言（`contracts/limits/`）に持つ。1 回の読み直しは、上の 2 つの方法の両方を打つ。版上げに見えないコミットではリリースブランチの名前で引かず、読み直さないので、直接のコミットの公開には時間も API の呼び出しも増えない。コミットから PR を引ける場合も、呼び出しは増えない。保存先が `tag` の場合も、版上げに見えるコミットは同じく読み直し、見つからなければ黙って何も作らないのではなく `stopped` にする。

1 行だけの Release にするのは、一覧の取得が成功したうえで、該当する PR に行が無いときと、版上げに見えないコミットで該当する PR が 0 件のときに限る。PR が見つかったときのコミットの行は、その PR のコミット（`record.release_commits`）から読む。squash でマージしても読める。

### 公開が止まったときの打ち直し

`stopped` になった公開は、**その公開を起動した workflow の実行を再実行する**（GitHub の画面の Re-run failed jobs か `gh run rerun <実行の番号> --failed`）。再実行は、起動した時のコミットと `github.event.before` を引き継ぐので、同じ範囲のコミットを同じ順で公開し直す。作り終えたタグと Release は `exists` になり、止まったコミットから後ろが作られる。

`workflow_dispatch` の step=publish は使わない。起動した時の本番ブランチの先頭だけを見るので、後から別の PR が入っていると、版上げのコミットを対象にせず、何も作らずに成功で終わる。後の push の公開も、止まったコミットを範囲に含まない。

停止の出力と手順書（`release`）には、止まったコミットの SHA、原因の直し方、再実行の打ち方を書く。GitHub が実行の再実行を受け付けるのは、最初の実行から 30 日以内である。

### 版上げのコミットの行

版上げのコミットは、含む PR の行に加えて、単位ごとに次の行を持つ。

```text
Ndf-Notes: <単位> <バージョン> <変更点の SHA-256（64 桁）>
```

組み立てのコミットも組み直しのコミットも、値が変わらない単位を含めて、全単位の行を書く。読む側は、版上げの PR の HEAD から first-parent でたどり、`Ndf-Notes` の行を持つ最も新しいコミット 1 つから全単位の値を読む（含む PR の行の読み方と同じ）。

### サブコマンド `ndf release-steps notes`

| 項目 | 内容 |
| --- | --- |
| 名前 | `ndf release-steps notes --pr <版上げの PR>` |
| 入力 | 版上げの PR の番号（必須）。PR は開いていること |
| すること | 変更点を組み直す。順序は次のとおりである。(1) 承認済みの head の値が変わるなら、先に知らせのコメントを投稿する（下の説明）。(2) どれかの単位の値が版上げのコミットの行と違えば、同じ内容（tree）の空のコミット `Notes: 変更点を組み直す` に全単位の行を書き、GitHub の API で版上げのブランチへ足す（早送りだけ）。(3) 本文のブロックと「当たらなかった置き換える箇条」を置き換える |
| 権限 | 版上げのブランチにコミットを足せること（contents の書き込み）と、PR の本文を書けること |
| 出力（成功） | `status: ok`。`outputs.changed`（本文かコミットを変えたか）・`outputs.head`・`outputs.approval_reset`（承認済みの head から値を変えたか）。`items` に単位ごとの `{"kind": "unit", "name", "version", "pulls", "notes_sha256"}` |
| 失敗の形 | ブロックが無い・PR が閉じている → `stopped`（`precondition`）。含む PR の本文を読めない・今の承認を読めない・知らせのコメントを投稿できない → `stopped`（`github`）。上限を超える → `stopped`（`limit`）。ここまではコミットも本文も書かない。コミットを足した後に本文を書けなければ `stopped`（`github`）で、打ち直すと本文だけを書く |
| 互換性 | 新設。既存の呼び出しは無い |

承認の後に打って値が変わると HEAD が動き、NDF の判定は承認の方式によらず前の承認を数えない。NDF のマージは、新しい HEAD の承認が無ければ入れない。

人が GitHub の画面からマージする場合は、リポジトリの設定によって前の承認の表示が残る。マージする人が気づけるように、`notes` は打つ前に今の HEAD の承認を読み、承認済みで値が変わるときは次の 2 つを行う。コメントはコミットを足す前に投稿する。コミットや本文の書き込みに失敗して打ち直すと、head はもう承認済みと読めないことがあるためである。組み直しは断らない（断ると、承認の後に誤りを直す手段が PR を閉じることだけになる）。

- 版上げの PR に「変更点を組み直す。`<承認済みの head の SHA>` への承認は組み直す前の内容へのものなので、承認し直してからマージする」とコメントする。同じ head を指すコメントがあれば足さない
- 出力の `outputs.approval_reset` を真にし、同じ文を出す（コミットの後で止まった場合の出力も同じ）

手順書は「打ったら承認資料を本文から作り直して提示し直す」と書く。本文を手で直しただけのときは、打つと本文が元の値に戻り、コミットは足さない。

### 承認の照らし合わせ

版上げの PR のコミットに `Ndf-Notes` の行があるときだけ働く。証跡のコメントの形は変えない。

| 場面 | 照らすもの | 違うときの扱い |
| --- | --- | --- |
| 提示（`present`） | 承認資料の中のブロックと、版上げの PR の本文のブロック | 提示せずに止まる（古い資料や、書き直した資料を見せない） |
| 回答（`answer`。利用者も MVV 判定も） | 版上げの PR の本文のブロック | 証跡を書かずに止まる |
| 判定（`approval-check`・`merge`・GitHub のレビューの判定） | 版上げの PR の本文のブロック | `stale` にする |

承認資料を `gate` で確かめるときも、ブロックの中は変わらない（上の「承認資料の確認（`gate`）とブロック」）。

### 設定

| ファイル | 無くす項目 | `ndf settings migrate` の操作 |
| --- | --- | --- |
| `.ndf/release.json` | `changelog` | 項目を消す |
| `.ndf/project.json` | `branch_strategy.release.changelog_heading` | 項目を消す |
| `.ndf/instructions.json` | `released.source` の値 `changelog` と `released.path` | `source` が `changelog` の `released` を丸ごと消す（見出しの式はタグに使えないため） |

改名表（`contracts/data/ndf-settings-renames.json`）に、同じファイルの中の項目を消すことを表す行を足す。この行は列 `new` が `null` で、`new_file` を持たない。値が特定の場合だけ消す行は、その条件を列 `when`（JSON Pointer → 値）に書く。設定を読む側は、残った項目の名前と `ndf settings migrate --root <根>` の打ち方を示して止まる。この処理には旧いキーと同じ関数（`renames.legacy_detail`）を使う。

### 実装の PR の本文の部品（`contracts/domains/pr-body.json`）

このファイルは、NDF が PR の本文に書く部品（セクション・1 行のマーカー・末尾の署名）の一覧である。列 `reader` はその部品を読む工程を表し、末尾の `（M2）` は、その工程を持つ NDF のモジュール（リリース）の記号である。列 `order` は本文の中の並びで、小さいほど前に置く。

この設計では、`changes`・`migration` の行の `reader` を「版上げの PR の変更点と GitHub Release（M2）」に直す。`## 置き換える箇条` の行を足し、`order` を 25（移行の手順の 20 の後、同意を求めることの 30 の前）にする。

## 処理の流れ

```mermaid
sequenceDiagram
    participant W as workflow
    participant P as 版上げの PR
    participant S as 会話のセッション
    participant G as GitHub Release
    W->>W: 含む PR の題・CI・本文・変えたファイルを読む
    alt 本文を読めない・上限を超える
        W-->>W: push せずに失敗（I2）
    end
    W->>P: push と PR の作成（コミットに SHA-256、本文に変更点）
    S->>P: notes（必要なときだけ。値が変われば空のコミット）
    S->>P: present（資料と本文をコミットの値と照らす）
    S->>P: answer（本文をコミットの値と照らす）
    W->>P: approval-check（本文の編集でも起動）
    W->>P: merge（本文をコミットの値と照らして判定）
    W->>P: publish が本番へ入った PR の本文とコミットを読む
    Note over W,P: 版上げに見えるのにコミットから PR を引けなければ、<br/>リリースブランチの名前で引き、無ければ読み直す
    alt 見つからない・読めない・値が違う
        W-->>W: Release を作らずに失敗（I4）
    end
    W->>G: 単位のブロックを本文にして作る
```

次の構成要素は図に含めない。変更点の部品と承認資料は、組み立てと組み直しの中で呼ばれる。設定・このリポジトリのスクリプト・手順書は、リリースの流れの外で読まれる。

組み立ての中の順序は次のとおりである。

範囲の読み取り → 単位ごとの PR の振り分け → 本文の取得と変更点の組み立て → 長さの検査 → バージョンの書き込みとコミット → push → PR の作成

長さの検査を push の前に置くので、失敗しても版上げのブランチは残らない。

## 決定の記録

### 決定 1: 承認する人が見たものと利用者へ届くものを一致させるため、変更点を版上げの PR の本文に機械で組み、公開はその本文からコピーする

- **質問**: GitHub Release の本文をどこで、いつ組むか
- **選んだ案**: 組み立てが含む PR の本文から変更点を組んで版上げの PR の本文に載せ、公開はその本文のブロックを Release へコピーする
- 採らなかった案: 公開の時に含む PR の本文から直接組む（承認の後に含む PR の本文が直されると、承認していない文が届く）
- 採らなかった案: GitHub の自動生成のリリースノート（PRD1。題名とラベルの分類だけで、PR の本文の「利用者向けの変化」と移行の手順を載せられない）
- 採らなかった案: release-please・Changesets を導入する（LIB1・LIB2。どちらも CHANGELOG のファイルを正として書き、Release はそこから作る。ファイルを持たない目的と合わない。release-please の変更点の上書きもマージ済みの PR の本文の書き換えに頼る）
- 採らなかった案: 変更点を版上げのブランチのファイルにコミットする（バージョンごとに増えるファイルを持つことになり、CHANGELOG と同じ問題が残る）
- **代償**: 公開の処理が GitHub の API で PR の本文とコミットを読むようになり、API が使えないと公開が止まる。公開の実行を再実行すれば作れる
- 作り方: 自前で作る
- 比べた候補: PRD1 / PRD2 / LIB1 / LIB2 / LIB3 / STD1
- 根拠: Value 1「そこには、作る要否が決められた書式でそろい、一度で読み切れる量の材料が届く」・Value 3「判断の要らない手順（待ち・集計・検査・記録・整形・起動の組み立て）は仕組みが進めるので、結果が実行ごとにばらつかない」・Value 8（MVV バージョン 11）。PRD1・LIB1・LIB2

### 決定 2: ほかのプラグインの変更が載らず、移行の手順も落ちないよう、単位の変更点には自分のディレクトリを変えた PR を載せ、単位の外の PR は代表の単位に載せる

- **質問**: バージョンの単位が 2 つ以上あるとき、どの PR の箇条をどの単位の変更点に載せるか
- **選んだ案**: 単位の範囲の含む PR のうち、その PR が単位のディレクトリ（`Unit.dir`）の下のファイルを変えたものを載せる。ディレクトリがリポジトリの根（単位が 1 つ）なら、範囲の含む PR のすべてを載せる

どの単位のディレクトリも変えていない PR（以下「単位の外の PR」）にも、利用者が知る必要のあるものがある。`.claude-plugin/marketplace.json` だけを変える PR、プラグインの削除の PR（消したディレクトリはもう単位でない）、単位の外の共有コードや再利用ワークフローだけを変える PR である。この設計では次のように扱う。

- 移行の手順か利用者向けの変化を持つ単位の外の PR は、代表の単位のブロックに載せる。「持つ」とは、`## 移行の手順` か `## 利用者向けの変化` のセクションがあり、中身が「無し」「なし」だけでないことである
- 代表の単位は、リリースブランチの名前のバージョンを決める単位である（今の `_select_branch_unit`。`--plugin`、省けば上げる単位のうち単位の順の先頭）。対象の PR は、代表の単位の範囲に含まれるものである
- 承認資料の「どの単位のディレクトリも変えていないので <代表の単位> に載せた PR」の行に番号を並べ、承認する人が見られるようにする
- どちらも持たない単位の外の PR は載せず、「どの単位の変更点にも載らない PR」の行に番号を並べる

PR が変えたファイルは、「その PR のコミット」と第 1 親の差分とする。その PR のコミットは、含む PR を決めるとき（`gather.included`）に件名から PR の番号を読んだコミットである。そのコミットは次の順で見つかる。

- 範囲の終点の first-parent の履歴をたどる。範囲の終点は、`trunk` では本番ブランチ、版数を持つ `merge_base_branch` ではベースブランチ、`release_branch` では組んだリリースブランチ（本番ブランチの先頭にスプリントブランチを集めたもの）である
- `release_branch` で、スプリントブランチをリリースブランチへ入れたマージに当たったら、第 2 親の側（スプリントブランチ）の first-parent もたどる。スプリントブランチ宛てに入った PR はここにある

次の例は `release_branch` の履歴である。#4899 は本番ブランチ宛てに入った PR、#4820 と #4821 はスプリントブランチ宛てに入った PR である。#4820 が変えたファイルは、`C2` とその第 1 親の差分で読む。単位のマージ `M` 全体の差分は使わない（#4821 の変更が混ざる）。

```text
*   M   Merge sprint/lanes into release/v11.0.59        ← 範囲の終点。スプリントを集めたマージ
|\
| * C3  Merge pull request #4821 from example/task-b    ← #4821 のコミット（スプリントブランチ）
| * C2  Merge pull request #4820 from example/task-a    ← #4820 のコミット（スプリントブランチ）
|/
*   C1  Merge pull request #4899 from example/fix       ← #4899 のコミット（本番ブランチ）
```

- 採らなかった案: 単位の範囲の含む PR をすべて載せる（今の CHANGELOG の組み立てと同じ。範囲の起点は単位ごとの前のリリースなので、まれに上げる単位の Release に、その間のほかの単位の PR が数十件並ぶ。2026-11-23 の mcp-serena 3.0.5 では、AI が手で 1 件に絞っていた）
- 採らなかった案: PR の本文に単位を書かせる（実装の PR の本文の形を変え、書き忘れで漏れる）
- 採らなかった案: 単位の外の PR を上げる単位のすべてに載せる（前のリリースが古い単位の Release に、代表の単位で出し済みの手順が重ねて並ぶ）
- 採らなかった案: 単位の外の PR があれば組み立てを止める（共有コードを変える PR があるたびにリリースが止まり、扱いを指定する手段も要る）
- **代償**: 代表の単位の Release に、そのプラグインのディレクトリを変えていない変更が並ぶことがある。単位の外の PR で、利用者向けの変化も移行の手順も持たないもの（設計文書だけの PR など）は、どの Release にも載らない。振り分けは組み立ての時の本文で決まるので、組み立ての後に「無し」から書き足した単位の外の PR は、組み立て直すまで載らない。リリースの記録（行 `Ndf-Unit-Pulls`）は範囲の含む PR のままで、変更点の並びと定義が分かれる
- 根拠: Value 4「ai-plugins の流儀を、使う側のプロジェクトに持ち込まない」・Value 1（MVV バージョン 11）

### 決定 3: 承認していない変更点が利用者へ届かないよう、変更点の SHA-256 を版上げのコミットに書き、承認と公開で本文と照らす

- **質問**: 承認の記録は PR の HEAD を指し本文の変化を含まない。承認の後に本文の変更点が書き換えられたときをどう扱うか（要求の「未決」）
- **選んだ案**: 組み立てと組み直しが、単位ごとの変更点の SHA-256 を版上げのブランチのコミットの行に書く。提示・回答・判定・公開は、本文のブロックがその値と違えば進まない。承認は HEAD のコミットに対するものなので、承認した HEAD が承認した変更点も決める。承認の方式（`gate`・`review`）にもマージする担い手にもよらず、マージの後の書き換えは公開が止める
- 採らなかった案: 何もしない（CHANGELOG のときは書き換えがコミットになり承認が外れていた。本文へ移すと、承認していない文が Release に届く経路が新しくできる）
- 採らなかった案: 提示と回答の証跡に SHA-256 の行を足して比べる（GitHub のレビューで承認する方式と、人が画面からマージする場合には証跡が無く、比べる相手が無い。提示した資料と本文が同じかを別に確かめる必要があり、行を持たない旧い証跡の扱いも要る）
- 採らなかった案: 組み直しのサブコマンドだけを承認の後に断る（手の書き換えを捕まえられない）
- **代償**: 組み直しで値が変わると空のコミットが 1 つ増え、版上げの PR の CI が走り直す（含む PR の本文を直したときだけ。これまではリリースのたびに本文の組み直しのコミットで走り直していた）。判定が PR のコミットを GitHub の API で読む。読むのは 1 回の実行で head ごとに 1 度で（コミットが多ければページ送りになる）、マージキューの 30 秒ごとの読み直しでは増えない。版上げの PR が開いている間にほかの本番の PR を入れる実行では、その版上げの PR の head の分が 1 度増える。本文のブロックは手で直せない。NDF の外で人が画面からマージする操作は、止められない。人のマージはそれ自体がマージする内容への承認として扱う（今のコードのコミットと同じ）ので、組み直しを知らせるコメントで、承認し直しが要ることを伝える
- 根拠: Value 1「承認の場には、決めたこと・まだ確かめていないこと・MVV に照らした判定が中身の分かる語でそろって届き」・Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」（MVV バージョン 11）

### 決定 4: 版上げの PR を閉じずに変更点を直せるよう、ブロックに埋めた番号から読み直すサブコマンドを足す

- **質問**: 承認の前に含む PR の本文を直したとき、版上げの PR の変更点をどう組み直すか
- **選んだ案**: `ndf release-steps notes --pr <番号>` で組み直す。本文のブロックの開始のマーカーにある単位・バージョン・番号から PR の本文を読み直し、ブロックを置き換える。値が変われば空のコミットを GitHub の API で足す（決定 3）。git の履歴も範囲も読まず、手元の作業場所も要らない
- 採らなかった案: 組み立てをやり直す（PR を閉じてブランチを消す操作は戻せず、人の承認が要る）
- 採らなかった案: AI が本文を手で直す（今の手の組み直しと同じ誤りが起きる）
- 採らなかった案: 組み直しで範囲から振り分けをやり直す（組み立てと同じ git の作業場所が要り、会話のセッションから打てない）
- **代償**: 組み直しは PR の振り分けを変えない。振り分けを変えるには組み立て直す
- 根拠: Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」・Value 15（MVV バージョン 11）

### 決定 5: 無くす設定が黙って無視されないよう、改名表に消す行を足し、読む側が止まって `ndf settings migrate` が消す

- **質問**: 無くす 3 つの項目が残る設定ファイルをどう扱うか
- **選んだ案**: 改名表に、同じファイルの中の項目を消すことを表す行を足す。`ndf settings migrate` が消す差分を示し、`--apply` で書く。読む側は今の旧いキーと同じ文面で止まる。`released.source: changelog` は `released` を丸ごと消す
- 採らなかった案: スキーマから消すだけにする（スキーマの誤りで止まり、何をすればよいかが出ない）
- 採らなかった案: `released.source: changelog` をタグの読み方へ書き換える（見出しの式からタグの式は作れない。誤った式を書くより消して利用者が書き直す）
- **代償**: 改名表の行の種類が 1 つ増え、`ndf settings migrate` が消す操作（JSON Patch の `remove`）を持つ
- 根拠: Value 4「普及のフェーズに入るまで、後方互換は求めない。旧い設定の形を残す互換の仕組みを持たず、移行のコマンドできれいな最終形へ移す」（MVV バージョン 11）

### 決定 6: CHANGELOG を消しても PR とバージョンを同じ結果で対応づけるため、計測のスクリプトはリリースのコミットの行を読む

- **質問**: `scripts/lib/release_map.py` の第 1 の手がかり（CHANGELOG のセクションの `#番号`）を何に置き換えるか
- **選んだ案**: 本番ブランチの履歴のリリースのコミットから PR → バージョンを読む。対象は件名が `Release: <単位> v<バージョン>` のコミットである。読むのは行 `Ndf-Included-Pulls`（単位ごとの行があればそちら）である。対応づけの手がかりを示す値（寄せ方の名前）は、`changelog` から `release_commit` に変える
- 採らなかった案: GitHub Release の本文の `#番号` を読む（Release の無いバージョンが 37 ある。API を呼ぶ）
- 採らなかった案: PR へ書いたリリースの記録のコメントを読む（PR ごとに API を呼ぶ）
- **代償**: 行を持たないリリースのコミット（2026-11-30 の時点で 11.0.31 と、11.0.1 より前）は、マージの時刻でバージョンを決める方法へ落ちる。件名は `Release: <単位> v<バージョン>` の全体に一致するものだけを読む（`Release: ndf v11.0.7 の変更履歴に…` のような手の直しのコミットを読まない）
- 根拠: Value 2「利用者が払う費用（LLM の token・API の利用料・CI の時間・マシンの資源）が小さい」・Value 13（MVV バージョン 11）

2026-11-30 に、11.0.49〜11.0.58 の 10 バージョンで、CHANGELOG のセクションの番号とリリースのコミットの行の番号を比べた。CHANGELOG にだけある番号 15 件はすべて課題の番号（PR でない）だった。行にだけある PR は、11.0.53 の #4549・#4769・#4771・#4794 である。この 4 本はマージの時刻が 11.0.52 のタグの後で 11.0.53 のタグの前なので、マージの時刻で決めても 11.0.53 になる。したがって、番号の比較の上では、この 10 バージョンの PR とバージョンの対応づけは置き換えの前後で一致する。`release_map.py` を前後で実行した比較は、実装の PR で行う（受け入れ条件 21）。

### 決定 7: 公開が 1 つの API の応答に頼って止まり続けないよう、版上げの PR はリリースブランチの名前でも引く

- **質問**: `commits/<コミット>/pulls` が版上げの PR を返さないとき、公開はどう PR を見つけるか
- **選んだ案**: そのコミットで出したバージョンからリリースブランチの名前を作り、その head の閉じた PR を引く（「版上げの PR の探し方」）
- 採らなかった案: `commits/<コミット>/pulls` だけで探す（返らないコミットがあると、打ち直しても同じ結果になり、Release を作る手段が無い）
- 採らなかった案: 版上げのコミットの `Ndf-Notes` の行に PR の番号を書く（組み立てのコミットは PR を作る前に push するので、番号がまだ無い。後からコミットを足すと CI がもう 1 回走る）
- 採らなかった案: 件名の PR の番号から引く（`rebase` で積み直したコミットの件名に番号が無い）
- **代償**: 保存先が `tag` のリポジトリには、この代わりの方法が無い
- 根拠: Value 3「同じ操作を打ち直しても、結果は 1 回打ったときと変わらない」・Value 4（MVV バージョン 11）

## 影響と危険

- **働く範囲**: NDF を使うすべてのリポジトリで働く。版上げの PR を組み立てるリリース方式（`trunk`・`release_branch`・版数を持つ `merge_base_branch`）で変更点が組まれる。版上げの PR を作らない方式（`production_pr`）には変更点のブロックが無いので、この変更の後の Release は 1 行になる
- **プロジェクトごとに違うもの**: 単位とディレクトリは、バージョンの保存先（バージョンを持つファイルとその読み書きの方式。設定は `branch_strategy.release.version_store`）から受ける。GitHub Release を作るかは `release.github_release` で受ける。本文の上限は上限の宣言で受ける
- **当たるモード**: 開発のモードによらず、リリースの工程だけで働く
- **CHANGELOG を持ち続けるリポジトリ**: NDF は書かなくなる。版上げの PR を組み立てる方式なら、`.ndf/release.json` の `steps` に自分のコマンドを置き、`writes` に `CHANGELOG.md` を申告すれば書ける。実装の PR の「移行の手順」に載せる
- **手書きの CHANGELOG を Release の本文にしていたリポジトリ**: これまでの公開は、版上げの PR の有無に関係なく、CHANGELOG にそのバージョンのセクションがあれば Release の本文にしていた。この変更の後は読まないので、版上げの PR を作らない方式（`production_pr`）と、手でバージョンを上げる運用では、本文のあった Release が `<単位> v<バージョン>` の 1 行になる。要求の受け入れ条件 10 の「今と同じく 1 行」が当てはまるのは、CHANGELOG にセクションが無い場合だけである
  - NDF は代わりの読み取りを持たない。NDF が CHANGELOG を読まないことが要求（I6）だからである。`steps` は組み立てでしか走らないので、本文の代わりにもならない
  - 本文を載せたい場合は、公開の後に走る自分の workflow の手順で Release の本文を書く。NDF は既にある Release を変えない（I5）ので、公開を打ち直しても残る
  - この変化と対処は、実装の PR の「移行の手順」に載せる
- **`approval.via: review` と、人がマージするリポジトリ**: 証跡の有無によらず、判定と公開が本文をコミットの値と照らすので、決定 3 が同じように働く
- **進行中の版上げの PR**: リリースの時点で開いている版上げの PR は、旧い組み立てで作られ、ブロックもコミットの行も持たない。照らし合わせは働かず、公開は Release を 1 行で作る。マージの前に閉じて組み立て直せば、新しい形になる
- **PR の本文の秘密の伏せ字**: ブロックは NDF が伏せ字の検査に通してから本文に載せる。公開は、Release の本文を同じ検査にもう一度通し、変わるなら Release を作らない（今の `tagging._release` は検査を通さずに送る）。`Publisher.guarded` のブロックの内側の規則が変わる（「ブロックの伏せ字」）
- **同じファイルを触る別の変更**: リリースに含む PR の範囲の誤りを直す変更が、`gather.py` を変えうる（#4660 https://github.com/devbasex/ai-plugins/issues/4660 ・#4279 https://github.com/devbasex/ai-plugins/issues/4279 ）。先にマージされた側に合わせる

### 代表のリポジトリでの振る舞い

| 代表のリポジトリ | 設定の要点 | 直した後に起きること | この種類で扱えなくなること |
| --- | --- | --- | --- |
| Web サービス（単位 1 つ・`trunk`） | 単位のディレクトリが根。`github_release` が真 | 含む PR のすべての変更点が版上げの PR の本文に載り、マージの後に Release になる | 無し |
| モバイルアプリ（ストアへの提出） | 単位 1 つ。届け先の一覧（`.ndf/project.json` の `branch_strategy.release.deliveries`）に、ストアへ提出する届け先の行がある | 変更点は版上げの PR の本文に載る。ストアの説明文に使うなら本文のブロックからコピーする（これまで CHANGELOG からコピーしていた手順があれば、本文へ読み替える） | 無し |
| 業務文書だけ（バージョンを持たない保存先 `none`） | 版上げの PR を作らない | 変化は無い。Release も作らない | 無し |

### ai-plugins だけの事情

| 値 | 置く所 | 持つ Issue |
| --- | --- | --- |
| `CHANGELOG.md` と `docs/changelog/before-ndf-v10.md` を消す | このリポジトリのファイル | #4882 |
| `released` をタグの読み方（`source: tags`・`pattern: ^ndf--v(?P<version>\d+\.\d+\.\d+)$`）にする | `.ndf/instructions.json` | #4882 |
| 文書の検査の対象（`docs.tested`）と CI の対象のパスから `CHANGELOG.md` を外す | `.ndf/project.json`・`.github/workflows/runtime-plugin-validate.yml` | #4882 |
| 用語集の対象外から `docs/changelog/**` を外す | `.ndf/glossary.json` | #4882 |

## 用語

| 用語 | 意味 | 用語集への反映 |
| --- | --- | --- |
| 変更点 | 版上げの PR の本文に、NDF が単位ごとに組んでマーカーで囲んで載せる、利用者向けの変化の一覧と移行の手順の一覧。その単位の GitHub Release の本文になる。「バージョンのセクション」の置き換え先 | 追加（`ndf-release`） |
| 版上げの PR | 本文に変更点を持つようになり、CHANGELOG を書かない | 意味の変更（`ndf-release`） |
| 版上げのコミット | CHANGELOG のセクションを変えなくなり、単位ごとの変更点の SHA-256 の行を持つ | 意味の変更（`ndf-release`） |
| 置き換える箇条 | 外す先が CHANGELOG から変更点に変わる | 意味の変更（`ndf-release`） |
| 利用者向けの変化なし | PR の本文が「無し」だけを持つこと。対象が CHANGELOG から変更点に変わり、変更点には題名と番号の 1 行だけを載せ、移行の手順には載せない。承認資料の同じ文字の表示は、リリース対象のファイルの変化が 0 件のときだけ出す別の扱いである | 意味の変更（`ndf-release`） |
| 名前の書式 | CHANGELOG の見出しの書式を持たなくなる | 意味の変更（`ndf-release`） |
| 更新情報のセクション | 参照する先が GitHub Releases の一覧に変わる | 意味の変更（`ndf-release`） |
| バージョンのセクション | CHANGELOG のバージョンのセクション。CHANGELOG を持たなくなるので廃止し、「変更点」の廃止した語にする | 廃止（`ndf-release`）。実装の PR で反映する |

「バージョンのセクション」は、今の手順書とコードが使っている。廃止した語にすると禁止語の検査（`ndf check`）が落ちるため、設計の PR では用語集の項目を残す。実装の PR は、使っている所を直すのと同じ変更で項目を消し、この語と「版の節」を「変更点」の廃止した語にする。

## テスト設計

| 受け入れ条件・不変条件 | どの振る舞いで縛るか | どう壊したら落ちるべきか |
| --- | --- | --- |
| 1・I6 | `CHANGELOG.md` を持つ作業場所と持たない作業場所で組み立てると、どちらもコミットの差分に `CHANGELOG.md` が無い | 組み立てが CHANGELOG を書く・作る |
| 2・I1 | 子の箇条・続きの行・コードブロックを持つ 2 本の PR の本文から組んだブロックが、番号の順・末尾の `（#番号）`・1 階層の入れ子を保ち、1 行も落とさない。箇条の無い地の文だけのセクションは題名の項目の下に残る。単位が 2 つのとき、それぞれのブロックにその単位のディレクトリを変えた PR が載る。単位の外の PR は、移行の手順か利用者向けの変化を持てば代表の単位のブロックだけに載り、持たなければ承認資料の「載らない PR」の行に出る。スプリント経由の PR は、スプリントブランチの側の自分のコミットの差分で振り分けられる | 子の箇条・コードブロック・地の文を落とす。番号を付けない。単位の振り分けを外して全 PR を載せる。移行の手順を持つ単位の外の PR を落とすか、全単位に載せる。単位のマージ全体の差分で振り分ける |
| 3 | 移行の手順を持つ PR と持たない PR の組で、手順が `（#番号）` つきで並ぶ。全 PR が無しの単位には見出しが無い | 0 件でも見出しを出す |
| 4 | セクションの無い PR、「無し」だけ、「なし」だけの PR が、それぞれ題名と番号の 1 行になる | 「なし」を箇条として載せる |
| 5 | 置き換える箇条が指す PR の項目（末尾の番号と空白の違いを含む）が、番号の大小によらず全体で外れ、指した PR の移行の手順は残る。一致しない行と、ほかの単位の PR だけを指す行は何も外さず、承認資料の「当たらなかった置き換える箇条」に出る | 文の比べ方を完全一致にする。移行の手順も外す。番号が大きい側からだけ当てる。一致しない行を黙って捨てる |
| 6・I2 | 含む PR の本文の取得が誤りを返すと、組み立ては push もしない。提示のコメントの形が上限を超えると同じ（本文だけなら上限内の長さを含む）で、超えた文字数と、PR ごとの文字数が大きい順に返る。組み直しは何も書かずに `stopped` | push の後に検査する。本文だけの長さで確かめる。取得できない PR を飛ばす |
| 7 | 含む PR の本文を差し替えてから `notes` を打つと、ブロックと当たらなかった行だけが置き換わり、全単位の行を持つコミットが 1 つ足される。単位 2 つで片方の PR の本文だけを変えても、新しいコミットは両方の行を持ち、変えていない単位は照らし合わせと公開に値が使われる。同じ状態で打ち直すと `changed` が偽。本文を手で直してから打つと、コミットを足さずに本文が戻る。承認済みの head で値が変わると、コミットより先にコメントが 1 件足され `approval_reset` が真になる。コメントの投稿に失敗するとコミットを足さない。本文の書き込みに失敗した後に打ち直しても、コメントは残っていて 2 件にならない | ブロックの外を書き換える。変わった単位の行だけを書く。打ち直しでコミットが増える。本文の書き込みに失敗した後の打ち直しで直らない。承認済みでも知らせない。コミットや本文の書き込みの後にコメントする |
| 8・I4 | 単位 2 つの版上げの PR を本番へ入れたコミットで公開すると、各 Release の本文が自分の単位のブロックの中身で、見出しが `## ` に直る | ほかの単位のブロックを含める。ブロックを読まずに 1 行にする |
| 9・I4 | PR の一覧・本文・コミットの取得が誤り（404 を含む）を返すと、Release を作る要求を出さずに失敗する。版上げに見えるコミット（行がある・squash の件名・rebase の件名・リリースブランチからのマージの件名）で一覧が空なら読み直し、途中で返れば本文のそろった Release を作り、上限まで空なら作らずに失敗する。`commits/<SHA>/pulls` が空でも、リリースブランチの名前で版上げの PR が引ければ、読み直さずに Release を作る。止まった後に同じ `--revision` と `--since` で打ち直すと、残りのコミットまで作る。停止の出力に SHA と再実行の打ち方がある。時計は差し替え、実時間を待たない。`merge.commit` が rebase で版数を変えたコミットの後にコミットがあっても、PR が見つかる | 404 や空の一覧を「PR 無し」として 1 行の Release を作る。行の有無だけで版上げを見分ける。読み直さない。コミットから引けないと名前で引かずに止まる。rebase でマージのコミットの一致を求める |
| 10 | コミットの行の無い PR で入ったコミットと、版上げに見えないコミット（PR 無し）の公開で、本文が `<単位> v<バージョン>` の 1 行になる。後者は一覧を読み直さない | 行が無いと止まる。直接のコミットでも読み直す |
| 11・I5 | 同じタグの Release がある状態で公開を打ち直すと、作成も更新の要求も出ない | 既存の Release を書き換える |
| 12 | `github_release` が偽の設定で組み立てると本文にブロックが載り、公開は Release を作らず PR の本文も読まない | 偽のとき組み立てがブロックを省く |
| 13 | 3 つの項目を持つ設定がスキーマの検証で落ちる。`released.source: tags` は通る | スキーマに項目を残す |
| 14 | 3 つの項目が残る設定で、組み立て・公開・`ndf settings migrate` を打つと、前の 2 つは項目の名前と移行のコマンドを示して止まり、`migrate` は消す差分を示す。`--apply` の後の設定がスキーマに合う。`released.source: tags` の `released` は消さない | 止まらずに既定で進む。`tags` の `released` まで消す |
| 15 | 手順書の検査（参照切れのチェックスクリプト）が通る。文言は照合しない | — |
| 16・17・18・19 | 実装の PR で `git ls-files` と受け入れ条件 18 のコマンドを打った結果を PR の本文に載せる（`.md` の文言を照合するテストは書かない） | — |
| 20 | `CHANGELOG.md` の無い作業場所で `token-usage-snapshot.py --released <バージョン>` の注記を作ると、CHANGELOG の注記が出ず、タグから読んだ版で「表に出ない版」の注記が出る | CHANGELOG を読もうとして「読めない」の注記を出す |
| 21 | リリースのコミットの行を持つ git の履歴の模型で、行の番号がそのバージョンへ寄る。行の無いリリースのコミットはマージの時刻へ落ちる。実装の PR で 11.0.49〜11.0.58 の対応づけを削除の前後で比べた結果を本文に載せる | 行を読まずにマージの時刻だけで寄せる |
| 22 | 全体テスト・`claude plugin validate .`・CI | — |
| 23 | リリース後テストで、このリリースの Release の本文を版上げの PR の本文と見比べる | — |
| I3 | 本文のブロックを 1 字変えると、提示と回答は止まり、判定は `stale` になる（`gate` の証跡でも GitHub のレビューでも）。戻すと `approved` に戻る。古い承認資料を渡した提示は止まる。改行コードと行末の空白だけの違いは一致と数える。コミットの行の無い PR では照らさない。同じ head で判定を繰り返しても、コミットの読み取りは 1 度である | 判定で本文を比べない。提示で資料を比べない。レビューの方式だけ比べない。判定のたびにコミットを読む |
| 伏せ字の規則 | 規則を指定した呼び手では、アカウント名の語（`runner` など）を含むブロックが、アカウント名の違う 2 つの環境で同じ文字列になり、マーカーの外の同じ語は置き換わる。ブロックに秘密の環境変数の値があると、何も書かずに止まる。指定しない呼び手（コメント・Issue の作成）では、マーカーの内側のアカウント名も置き換わる。開始のマーカーだけの本文は内側が無いと数える | ブロックの内側にアカウント名の置き換えを当てる。秘密の値を黙って通す。マーカーの有無だけで規則を緩める。対にならないマーカーから後ろを内側にする |
| 承認資料の確認 | ブロックのある承認資料で `gate` を打つと、読み手役に渡るファイル（前に読ませた資料を含む）にブロックの中身が無く、終了後の資料のブロックは元と 1 字も変わらない。目印の行を変えると欠けになる。直後の `records reading check --material` は `material_changed` を返さず、ブロックを 1 字変えると返す。同じ資料で打ち直すと読み直さない。変更要求で止まった後のファイルもブロックを含む | ブロックを読み手役に渡す。戻さずに記録する。2 つのハッシュを同じ形の本文から求める。止まった経路で戻さない |
| I4（公開の照らし合わせ） | マージの後に本文のブロックを直して公開すると、Release を作る要求を出さずに失敗し、戻して同じコミットの範囲で打ち直すと作る。ブロックに秘密の形の値があると作らない | 今の本文をそのまま送る。伏せ字の検査を通さない |

## 設計の結果

| 課題 | 扱い | 統合先 | 触るファイル |
| --- | --- | --- | --- |
| #4882 | 実装する | — | `plugins/ndf/src/ndf/domains/release/notes_decide.py`（新設）、`plugins/ndf/src/ndf/domains/release/notes.py`（新設）、`plugins/ndf/src/ndf/domains/release/changelog_decide.py`（削除）、`plugins/ndf/src/ndf/domains/release/assemble.py`、`plugins/ndf/src/ndf/domains/release/gather.py`、`plugins/ndf/src/ndf/domains/release/materials_decide.py`、`plugins/ndf/src/ndf/domains/release/tagging.py`、`plugins/ndf/src/ndf/domains/release/trail.py`、`plugins/ndf/src/ndf/domains/release/approval_decide.py`、`plugins/ndf/src/ndf/domains/release/land.py`、`plugins/ndf/src/ndf/domains/release/record_decide.py`、`plugins/ndf/src/ndf/adapters/publish.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate.py`、`plugins/ndf/src/ndf/domains/docrebuild/gate_decide.py`、`plugins/ndf/src/ndf/domains/records/reading.py`、`plugins/ndf/tests/domains/records/test_reading.py`、`plugins/ndf/contracts/worker/document-rebuild-gate.md`、`plugins/ndf/contracts/limits/github.commit-pulls-retry.json`（新設）、`plugins/ndf/tests/adapters/test_publish.py`、`plugins/ndf/tests/domains/docrebuild/test_docrebuild_gate.py`、`plugins/ndf/src/ndf/domains/release/cli.py`、`plugins/ndf/src/ndf/domains/release/names_decide.py`、`plugins/ndf/src/ndf/domains/release/ndf_settings.py`、`plugins/ndf/src/ndf/domains/release/__init__.py`、`plugins/ndf/src/ndf/domains/release/record.py`、`plugins/ndf/src/ndf/domains/release/route_decide.py`、`plugins/ndf/src/ndf/domains/release/version_decide.py`、`plugins/ndf/src/ndf/checks/experimental.py`、`plugins/ndf/src/ndf/core/branch_strategy.py`、`plugins/ndf/src/ndf/domains/settings/renames.py`、`plugins/ndf/src/ndf/domains/settings/cli.py`、`plugins/ndf/src/ndf/contracts/settings_renames.py`、`plugins/ndf/contracts/data/ndf-settings-renames.json`、`plugins/ndf/contracts/schemas/ndf-settings/release.schema.json`、`plugins/ndf/contracts/schemas/ndf-settings/project.schema.json`、`plugins/ndf/contracts/schemas/ndf-settings/instructions.schema.json`、`plugins/ndf/skills/release/schemas/release.schema.json`、`plugins/ndf/skills/release/schemas/instructions.schema.json`、`plugins/ndf/skills/development-workflow/schemas/project.schema.json`、`plugins/ndf/contracts/domains/ndf-files.json`、`plugins/ndf/contracts/domains/pr-body.json`、`plugins/ndf/docs/contracts/ndf-settings.md`、`plugins/ndf/skills/release/SKILL.md`、`plugins/ndf/skills/release/references/release-steps.md`、`plugins/ndf/skills/release/references/form-package-plugin.md`、`plugins/ndf/skills/release/references/instruction-files.md`、`plugins/ndf/skills/pr/SKILL.md`、`plugins/ndf/skills/development-workflow/references/production-merge.md`、`plugins/ndf/skills/development-workflow/references/waiting.md`、`plugins/ndf/skills/development-workflow/references/glossary.md`、`plugins/ndf/skills/document-style/SKILL.md`、`plugins/ndf/skills/quality-gates/references/design-match.md`、`plugins/ndf/README.md`、`plugins/playwright-kit/README.md`、`plugins/mcp/mcp-aws-docs/README.md`、`plugins/mcp/mcp-bigquery/README.md`、`plugins/mcp/mcp-chrome-devtools/README.md`、`plugins/mcp/mcp-dbhub/README.md`、`plugins/mcp/mcp-devin/README.md`、`plugins/mcp/mcp-markitdown/README.md`、`plugins/mcp/mcp-notion/README.md`、`plugins/mcp/mcp-playwright/README.md`、`plugins/mcp/mcp-redash/README.md`、`plugins/mcp/mcp-serena/README.md`、`README.md`、`AGENTS.md`、`CLAUDE.md`、`CHANGELOG.md`（削除）、`docs/changelog/before-ndf-v10.md`（削除）、`docs/versioning-and-distribution.md`、`docs/plugin-development-guide.md`、`docs/glossary/glossary.json`、`docs/glossary/ndf-release.md`、`docs/specifications/README.md`、`docs/specifications/cross-review-participants-and-seats.md`、`docs/specifications/ndf-approval-gate-names.md`、`docs/specifications/ndf-deploy-and-release-terms.md`、`docs/specifications/ndf-document-rebuild.md`、`docs/specifications/ndf-google-workspace-gws.md`、`docs/specifications/ndf-instruction-files-check.md`、`docs/specifications/ndf-knowledge-and-kiro.md`、`docs/specifications/ndf-next-repo-neutral-defaults.md`、`docs/specifications/ndf-production-release-record.md`、`docs/specifications/ndf-release-approval-included-prs.md`、`docs/specifications/ndf-release-approval-rebuild-and-replacements.md`、`docs/specifications/ndf-release-approved-commit.md`、`docs/specifications/ndf-release-other-plugin-levels-and-migration.md`、`docs/specifications/ndf-release-pr-and-merge-route-terms.md`、`docs/specifications/ndf-release-production-land-and-trunk-sprint.md`、`docs/specifications/ndf-release-readme-update-info.md`、`docs/specifications/ndf-release-steps-and-token-usage-snapshot.md`、`docs/specifications/ndf-release-via-cd.md`、`docs/specifications/ndf-split-tables-toolchain-and-budget.md`、`docs/specifications/ndf-sprint-plan-and-parallel-plan.md`、`docs/specifications/ndf-supervise-plan-limits-and-slow-watch.md`、`docs/specifications/ndf-supervise-queue-concurrent-files-and-prerequisites.md`、`docs/specifications/quality-gates-design-match.md`、`docs/specifications/removed-rebuild-design-docs.md`、`.github/workflows/release-cd.yml`、`.github/workflows/runtime-plugin-validate.yml`、`.ndf/instructions.json`、`.ndf/project.json`、`.ndf/glossary.json`、`scripts/lib/release_map.py`、`scripts/token-usage-snapshot.py`、`scripts/token-usage.py`、`scripts/measure/claude-p-usage.py`、`scripts/check-doc-line-limit.py`、`scripts/check-doc-staleness.py`、`scripts/validate-runtime-plugins.sh`、`plugins/ndf/tests/domains/release/test_release_notes.py`（新設）、`plugins/ndf/tests/domains/release/test_release_assemble.py`、`plugins/ndf/tests/domains/release/test_release_decide.py`、`plugins/ndf/tests/domains/release/test_release_files.py`、`plugins/ndf/tests/domains/release/test_release_names.py`、`plugins/ndf/tests/domains/release/test_release_repos.py`、`plugins/ndf/tests/domains/release/test_trail.py`、`plugins/ndf/tests/domains/release/test_release_approval.py`、`plugins/ndf/tests/domains/settings/test_renames.py`、`plugins/ndf/tests/domains/settings/test_cli.py`、`plugins/ndf/tests/checks/test_experimental.py`、`scripts/tests/test_token_usage_snapshot.py`、`scripts/tests/test_token_usage.py`、`scripts/tests/test_claude_p_usage.py`、`scripts/tests/test_doc_line_limit.py`、`scripts/tests/test_doc_staleness.py`、`scripts/tests/doc_staleness_helpers.py` |

次のファイルは変えない。

- `CHANGELOG.md` をサンプルのファイル名として使うだけの次のファイル。NDF が CHANGELOG を読むことに依らないためである
  - `plugins/ndf/tests/domains/loop/test_loop_check_trigger.py`
  - `scripts/tests/test_ci_heavy_skip.py`
  - `scripts/tests/test_check_legacy_branch_decl.py`
  - `plugins/ndf/tests/domains/hooks/fixtures/wait-corpus.json`（会話の文の見本）
- `docs/ndf-swap-doc-destinations.md`。11.0.0 の入れ替えの記録で、`CHANGELOG.md` へのリンクを持たないためである

## 未確認のまま残ること

| 項目 | 内容 |
| --- | --- |
| Release の本文の上限 | 125,000 文字は GitHub の公式の文書に無く、他のツールの不具合報告の値である（STD3）。PR の本文の上限（65,536 文字）より大きいので、ブロックの中身は必ず収まる。実際の上限はこのリリースの公開で確かめられない（そこまで長い本文を作らない） |
| マージキューで入れたコミットと PR の対応 | 2026-11-30 に、このリポジトリでマージキューが入れた版上げのコミット 3 件（11.0.56〜11.0.58）で `commits/<SHA>/pulls` を打ち、3 件とも版上げの PR が返った。11.0.58 は、ブランチを消した後にリリースブランチの名前で引いても PR が返った。バージョンをファイルに持つ保存先（このリポジトリの `plugin`）の公開でこの探し方を使うのは初めてで、公開全体はこの変更を含むリリース（受け入れ条件 23）で分かる |
| `rebase` で積み直したコミットから PR が返ること | `commits/<SHA>/pulls` が、そのコミットを本番ブランチへ入れた PR を返すという GitHub の API の説明に依り、`rebase` のリポジトリでは確かめていない。返らない場合は、リリースブランチの名前で引く |
| 読み直しの回数と間隔 | 一覧が空で返る時間は測っていない。10 秒の間隔で 5 回は仮の値で、上限の宣言で変えられる |

## 外部の調査

| 種類 | 調べるか | 理由 |
| --- | --- | --- |
| 標準・仕様 | 調べる | 変更履歴の書き方の事実上の標準と、GitHub の本文の長さの上限がある |
| 主要な製品 | 調べる | GitHub が Release の本文を自動で作る機能を持つ |
| ライブラリとサービス | 調べる | Release の本文を作る既存のツール（release-please・Changesets・git-cliff）がある |

### 標準・仕様

| # | 標準・仕様 | 何を定めているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| STD1 | Keep a Changelog 1.1.0 | 変更履歴は人のために書き、バージョンごとに 1 項目を持ち、同じ種類の変更をまとめる | 単位とバージョンごとに 1 つのブロックにし、利用者向けの変化と移行の手順に分けて人が読む文で載せる。ファイルに書き足す形は採らない | https://keepachangelog.com/en/1.1.0/ （2026-11-30） |
| STD2 | GitHub の PR の本文の上限 | PR の本文は 65,536 コードポイントまで（API の PATCH で確かめた値） | 組んだ本文がこれを超えたら組み立てを止める | https://github.com/dead-claudia/github-limits （2026-11-30） |
| STD3 | GitHub Release の本文の上限 | API で作る Release の本文は 125,000 文字まで（公式の文書に無く、利用者の報告の値） | PR の本文の上限より大きいので、ブロックの中身を切り詰めない | https://github-redirect.dependabot.com/intuit/auto/issues/2418 （2026-11-30） |

### 主要な製品

| # | 製品 | どう解いているか | 設計への反映 | 出典 |
| --- | --- | --- | --- | --- |
| PRD1 | GitHub の自動生成のリリースノート | マージ済みの PR の題名と寄稿者を並べ、`.github/release.yml` のラベルで分類・除外する。PR の本文は読まない | 移行の手順と PR の本文の文を載せられないので採らない | https://docs.github.com/en/repositories/releasing-projects-on-github/automatically-generated-release-notes （2026-11-30） |
| PRD2 | releaser-pleaser | PR の説明の `rp-commits` のコードブロックで、リリースノートの文を PR ごとに上書きする | 変更点の文の出所を PR の本文に置く形は同じ。上書きのブロックは持たず、実装の PR の本文のセクションをそのまま使う | https://apricote.github.io/releaser-pleaser/print.html （2026-11-30） |

### ライブラリとサービス

| # | 候補 | バージョン | ライセンス | 最後のリリースの日付 | 終了のアナウンス | 要件を満たすか | 出典 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LIB1 | release-please | 確かめていない | Apache-2.0 | 確かめていない | 無し | 満たさない。CHANGELOG のファイルを書き、Conventional Commits の件名から組む。PR の本文の `BEGIN_COMMIT_OVERRIDE` で文を上書きできるが、マージ済みの PR の本文を書き換える運用になる | https://github.com/googleapis/release-please （2026-11-30） |
| LIB2 | Changesets | 確かめていない | 確かめていない | 確かめていない | 確かめていない | 満たさない。変更ごとのファイル（changeset）から CHANGELOG を組み、Release はそこから作る形が多い（公式の action が Release の本文を作るかは確かめていない） | https://github.com/darkbasic/changesets-action （2026-11-30） |
| LIB3 | git-cliff | 確かめていない | 確かめていない | 確かめていない | 確かめていない | 満たさない。git の履歴の件名（Conventional Commits）から変更履歴を作り、PR の本文を読まない | https://classic.yarnpkg.com/en/package/git-cliff （2026-11-30） |

### 確かめられなかったこと

| 対象 | 試した手段 | 結果と理由 |
| --- | --- | --- |
| release-please・Changesets・git-cliff の最新のバージョンと日付 | 試していない | 3 つとも要件の時点で満たさないと分かり、上限の前に調べるのをやめた |
| Changesets の公式の action が Release の本文を作るか | 検索の語 `changesets "release notes" GitHub Release body from changeset files` | 公式の文書が検索の結果に出なかった |
| GitHub Release の本文の上限の公式の値 | 検索の語 `GitHub release notes body "125000" characters limit` | 公式の文書が見つからず、他のツールの報告だけだった |

調べた量: 候補 8 件・取得の試み 6 回。
