---
covers:
  - "plugins/ndf/skills/AUTHORING.md"
  - "plugins/ndf/skills/EXCERPTS.md"
  - "plugins/ndf/skills/restraint.sh"
  - "plugins/ndf/skills/design/**"
  - "plugins/ndf/skills/requirements-design/**"
  - "plugins/ndf/skills/tdd-cycle/**"
  - "plugins/ndf/skills/refactoring/**"
  - "plugins/ndf/skills/problem-solving/**"
  - "plugins/ndf/skills/logging-guidelines/**"
  - "plugins/ndf/skills/qa-security-scan/**"
  - "plugins/ndf/skills/ml-model-structure/**"
  - "scripts/check-skill-repo-assumptions.py"
  - "scripts/check-skill-frontmatter.py"
  - "scripts/legacy-script-calls.json"
  - "scripts/repo-assumptions-allow/**"
  - "scripts/check-plugin-links.py"
  - "scripts/check-skill-shell-vars.py"
  - "scripts/count-skill-usage.py"
---

# 開発の手順と知識 詳細設計書

AI が会話の中で読んで使う、開発の手順と観点の Skill を書く。要求は [要求定義書の 10](../requirements.md#10-開発の手順と知識中)、Skill を 1 か所に置く理由は [設計書](../design.md#skill-は-1-か所に置き配る先を表で決める) にある。

## 何をするか

**仕事の種類ごとに、AI が自分で選んで読む手順と観点を持つ。** 利用者は Skill の名前を知らなくても、ふだんの言葉で頼めばよい。AI は各 Skill の `description` に並んだ語から、合うものを選ぶ。会話で設計や調査を進めるときに働く。

中身はほぼすべて Markdown で、Claude Code と Codex が Skill として読む。例外は `tdd-cycle` の `assets/` で、利用先のリポジトリへ写して使う CI のテストのテンプレートを持つ。NDF 自身はこのテンプレートを実行しない。

`ndf run` が起動する AI は Skill を自分では選ばず、工程の指示がパスで指す文書だけを読む（[詳細](run-skills.md)）。指される文書は、人と会話しない AI が、どの言語のリポジトリでも読む。そのため、会話や承認の手順を書かず、1 つの言語のコード例にはほかの言語への読み替えを添える。`refactoring` の `references/` はリファクタリングの Issue の指示も指し、`vocabulary.md` の表は `ndf run` のコードも読む（[詳細](run-refactoring.md#リファクタリングの-issue-を流す)）。

## 構成と責務

| Skill | 答える問い | 主な参照 |
| --- | --- | --- |
| `requirements-design` | 何を満たせば終わりか（受け入れ条件） | 受け入れ条件の書き方、非機能の要求、文書の役割（実装計画のタスクの分け方を含む）。`theme` が集めた回答を、呼ぶ側が決めた見出しの要件にまとめる基準も本文に持つ（[質問の並びの進め方](backlog.md#テーマの文書を読む)） |
| `design` | どう作るか（データの構造・入出力の約束・処理の流れ・決めた理由）と詳細設計 | アーキテクチャ設計書、構造と振る舞い、データの構造、画面と API、インフラ・セキュリティ・運用、帳票とスライドの割り付け |
| `tdd-cycle` | 先に落ちるテストを書き、通る最小の実装を足す | テストの段階、テストの質、外部への依存の扱い、CI のテストの立て方 |
| `refactoring` | 振る舞いを変えずに構造を直す | コードの兆候、分岐のデータ化、現状を固定するテスト、言語ごとの注意、実装の前に構造を整えるか（プレリファクタリング） |
| `problem-solving` | 不具合を根本の原因で直す | 根本原因の探し方、データとコードの整合、「無い」と書く前に探した方法を示す調査の報告の書き方（`references/negative-claims.md`）、新しいバージョンで落ちる不具合を固定でなく最新に上げて直す順と、固定するときの記録（`references/version-upgrades.md`） |
| `logging-guidelines` | ログの段階を選び、秘密と個人の情報を残さない | — |
| `qa-security-scan` | 設計書の「セキュリティ」のとおりに実装されているかと、OWASP Top 10 で、コード・認証・データの保護を確かめる | 点検の一覧、報告の形 |
| `ml-model-structure` | 学習と推論のコードを、バージョンごとのディレクトリと特徴量の 1 か所の定義で並べる | 推論と入出力の約束 |

書き方の規約は 2 つのファイルが持つ。

| ファイル | 決めること |
| --- | --- |
| `AUTHORING.md` | frontmatter の書き方。`description` を起動の判断の唯一の材料にすること、トリガ語、`allowed-tools`、起動の制御（自動・パス限定・明示の指示だけ・常に読む・工程から呼ぶだけ）、名前、字数の上限、対象のリポジトリを仮定しないこと。Skill を維持・統合・削除する判定の基準も持つ |
| `EXCERPTS.md` | サブエージェントへ本文の代わりに渡す抜粋の形。置く場所、3 つの見出し、40 行・2,000 字の上限 |

ai-plugins では、Skill の使われた回数を `scripts/count-skill-usage.py` が数える。Claude Code の会話の記録から、AI が選んだ起動（自動）と利用者が名前を打った起動（明示）を分けて数える。`ndf run` の AI が Skill を起動せずに文書を直接読んだ呼び出しは、`ndf run` が残す記録（状態の保存先の `skill-reads.jsonl`）から数える。Skill ごとの表と、起動も直接読んだ記録も無い Skill の一覧のファイルを出す。[Vision への提案](queue-discover.md#vision-への提案) の材料を集めるたびに流れるほか、Skill を直すときに人が流してもよい。

## 主な処理の流れ

```mermaid
flowchart LR
    U["利用者の頼み"] --> AI["AI"]
    D["各 Skill の description<br/>（会話の始めに読む）"] --> AI
    AI -->|"合うものを選ぶ"| S["SKILL.md の本文"]
    S -->|"必要なときだけ"| R["references/*.md"]
    S --> W["手順に沿って作業"]
```

1. ランタイムは、会話の始めにすべての Skill の `description` だけを読む
2. AI は頼みに合う Skill を選び、`SKILL.md` の本文を読む
3. 本文は手順と判断の基準を持ち、細かい観点は `references/` に分ける。本文はそれを、必要になった所で読むよう指す

Skill どうしは、問いで受け持ちを分ける。「何を満たすか」は `requirements-design`、「どう作るか」は `design`、「どう確かめるか」は `tdd-cycle` である。1 つの Skill の本文に、ほかの Skill の問いへの答えを書かない。

「どう分解するか」を受け持つ Skill は置かない。実装計画は文書の一式の 1 本で、タスクの分け方は `requirements-design` の [文書の役割](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/requirements-design/references/document-roles.md#実装計画のタスクの分け方) が、プレリファクタリングをするかの基準は `refactoring` の [pre-refactoring.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/refactoring/references/pre-refactoring.md) が持つ。

設計書か画面モックを実装より先に作るかの基準は、`design` の [design-first.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/design/references/design-first.md) だけが持つ。迷うときを先に作らない側に置くのは、作って使ってから直せるためである。`ndf run` がこの基準で判定する動きは [設計書か画面モックを先に作るかの判定](run.md#設計書か画面モックを先に作るかの判定) に書く。

### 設計の抜けと責務の混在を見つける

`design` は、書き手の注意だけでは落ちやすい点を、決まった行と列で確かめさせる。

- **横断の関心事。** `standard`・`strict` の設計書は、テスト設計の後に、国際化の基盤・アクセシビリティ・冪等と排他・失敗の応答の形・時刻帯と通貨・テストデータを 1 行ずつ確かめる。当たる行は扱いを書いたセクションか決定を指し、当たらない行は理由を書いて残す。当たるかの質問は [設計書の書き方](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/design/references/design-writing.md#横断の関心事の書き方) にある
- **層とコンテキスト。** 詳細設計のモジュールマップと関数の仕様の表は、ファイルと関数ごとに、属する層とコンテキストを書く。層の名前は `.ndf/design.json` の `layers` で差し替えられ、無ければ API・アプリケーション・ドメイン・インフラを使う。選び方は [詳細設計の書き方](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/design/references/detailed-design.md#層とコンテキストの列) にある

### インフラ・セキュリティ・運用を設計で決める

`design` は、コードの外で本番を左右する 3 つの領域を、当たる変更の設計書にだけセクションとして書かせる。当たらなければセクションごと消す。

| セクション | 当たる変更 | 決めたことの行き先 |
| --- | --- | --- |
| [インフラと IaC](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/design/references/infrastructure.md) | クラウドの資源・ネットワーク・権限か、その IaC を変える | 設計の時点で取った差分を承認資料に載せる。IaC が別のリポジトリにあれば、IaC への申し送りの行ごとにその Issue か PR を結ぶ |
| [セキュリティ](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/design/references/security.md) | 認証・認可・個人情報・秘密情報のどれかを触る | 対策ごとの実装とテストになる。実装の後は `qa-security-scan` が、書いた行とコードを照らす |
| [運用](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/design/references/operations.md) | 新しい構成要素か、止まると人の対応が必要な本番の振る舞いを足す | 監視の設定と障害対応の手順書になる。本番を使い始める条件は、リリースの前に確かめる |

3 つのセクションにまたがる事柄は 1 か所にだけ書き、ほかからは行の番号で指す。たとえば秘密情報の保存先は「セキュリティ」が、費用は「インフラと IaC」が、ログの保存先と期間は「運用」が持つ。

### プロジェクト全体の形に沿って設計する

`design` は、アーキテクチャ設計書（プロジェクト全体の形を 14 のセクションで残す文書）があるリポジトリでは、Issue の設計を次の順で進める。場所は `AGENTS.md`・`CLAUDE.md` の指定、無ければ `docs/architecture/README.md` で決める。

1. 設計を始める前に、触る領域に当たるセクションだけを番号の順に読み、従うセクションと ADR を設計文書からリンクで指す
2. 全体の形と違う形を選ぶときと、未決の質問を決めたときは、ADR を追記してから設計を進める。形が変わるセクションも合わせて直す
3. 追記した ADR は、その Issue の設計文書と同じ Pull Request に載せる

セクションの一覧・テンプレート・ADR の形と番号の衝突の解き方は [architecture-document.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/design/references/architecture-document.md) が持つ。

### テストの階層の既定

`tdd-cycle` の [testing-levels.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/tdd-cycle/references/testing-levels.md) は、単体テストを既定にし、端から端までのテスト（e2e）は [e2e に置くもの](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/tdd-cycle/references/testing-levels.md#e2e-に置くもの) の表に当たるものだけにする。画面の変更をいつも e2e で確かめると、画面を変える PR ごとに e2e が増え、CI の時間のほとんどを占めるためである。画面の出し分けや押した後の状態は、部品を描画する単体テストで確かめられる。

SQL・スキーマの制約・認可は、疑似実装で通っても本番で失敗するので、単体テストだけで済ませず、結合かコントラクトのテストで確かめる。e2e へは上げない。

今ある e2e が表に当たらなくても、NDF は自動で消さない。消すかはプロジェクトが決め、そのための Issue で行う。

プロジェクトの指針（`.ndf/policy.md`）に別の決まりがあれば、そちらが先に効く。画面の操作をいつも e2e で確かめたいプロジェクトは、指針に次のように書く。

```markdown
- テストの階層: 画面から操作して結果が見えることは、端から端までのテスト（e2e）で確かめる。画面を変える PR には、その画面の e2e を足す
```

### 外部依存を使うテスト

`tdd-cycle` の `references/external-dependencies.md` は、DB・キャッシュ・キューとワーカー・外部 API を使うテストの立て方を 1 本に持つ。外部依存に触れない変更では読む量を増やさないため、SKILL.md には置かない。

- 依存先ごとに階層を表で引く。単体はテストダブル、結合は本番と同じ種類の本物、外部 API は自動テストで本物を呼ばない
- DB を使うテストは本番と同じ種類の DB で走らせ、別の DB の実装で代用しない。方言の違いをテストで見つけるためである
- キューとワーカーは、ジョブの処理の単体・投入のコントラクト・実際のキューとワーカーの 3 つの階層に分け、本物の時間を待たない
- 本物を使うテストがつなぐ DB・キャッシュ・キューは、テストの実行ごとの使い捨てに限り、テスト用と確かめられなければ走らせない。共有のデータを消さないためである

### CI のテストをシャードに分けて走らせる

`tdd-cycle` は、DB やキャッシュを使うテストを CI で走らせるワークフローのテンプレートを持つ。利用先は、ワークフロー 1 本と、割り当てと件数の突き合わせを行う `shard.py` を写し、自分のリポジトリに合わせて書き換える。

```mermaid
flowchart LR
    P["plan<br/>テストの一覧を 1 回だけ作る"] --> T0["test (0)"]
    P --> T1["test (1)"]
    P --> Tn["test (…)"]
    T0 --> G["ci-test（集約ジョブ）<br/>全ジョブの成功と件数の突き合わせ"]
    T1 --> G
    Tn --> G
    P --> G
```

集約ジョブは、どれかのジョブが成功以外で終わるか、収集した件数と走らせた件数が違えば落ちる。必須のチェックにはこのジョブだけを登録する。DB の立て方ごとにワークフローが 2 本あり、`test_ci_testing.py` がほかの部分の一致を確かめる。

形の選び方・NDF の設定との対応・移行済みイメージ・CI の時間の目標は [ci-testing.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/tdd-cycle/references/ci-testing.md) が持つ。ai-plugins 自身の CI の分け方は [CI の詳細設計書](ci.md) にある。

### ミッションのセッションで行いの縛りを出さない

nd-factory の[ミッションのセッション](../../glossary.md)では、Claude が、利用者に頼まれたことを途中の確かめなしで最後まで進める。そのため Skill の本文は、行いの縛り（同意を取る・頼まれたことだけをする・人に決めてもらう、という決まり）を出さない。見分けるのは環境変数 `NDF_MISSION_SESSION` で、空でなければミッションのセッションとみなす。

**例:** 会話の流れで Skill `pr` が開き、push 先が開発対象のリポジトリだとする。ふだんは、push の前に push 先とファイルの一覧を示す手順が本文に出る。ミッションのセッションでは、同意を求めずに push する手順が出る。push 先が他のリポジトリなら、どちらのセッションでも、明示の依頼が無い限り同意を取る手順が出る。

```mermaid
flowchart LR
    S["SKILL.md の縛りの行"] -->|"Claude Code が開くときに実行"| R["restraint.sh"]
    F["同じ Skill の restraints.md"] --> R
    R -->|"ふだん"| A["縛りの文"]
    R -->|"ミッションのセッション"| B["代わりの文か、<br/>決まりは無いと伝える 1 文"]
```

- **出し分けるのは、途中の確かめと行動の範囲の決まりだけである。** 承認ゲートの回答を人が行うことと、共通原則の C3〜C5（必ず人の承認が要る操作）の文は、ミッションのセッションでも出す
- **縛りの行を実行しない読み手は、行の中の案内に従う。** Codex や、`SKILL.md` をファイルとして読む AI には、行がコマンドのまま見える。読む文書と縛りの名前を行に書いてあるので、ふだんの縛りを自分で読める
- **`references/` の文は出し分けない。** 代わりの文が無い縛りでは、参照の文書にある同じ決まりも当たらないことを、1 文で伝える

縛りの書き方は [AUTHORING.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/AUTHORING.md#ミッションのセッションで出さない縛り) が持つ。hook の側で外すものは [操作の見張り](hooks.md#決めたことと理由) にある。

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| 合う Skill が選ばれない | `description` のトリガ語を直す。ai-plugins では、`python3 scripts/count-skill-usage.py` が数えた使われた回数を材料にする |
| 2 つの Skill が同じ語で起動する | トリガ語を一意にする。`scripts/check-skill-frontmatter.py` が NDF の中の重複を見つける |
| 本文がリポジトリ固有の語を前提にする | `scripts/check-skill-repo-assumptions.py` が ai-plugins に固有の語を見つける。違反でない箇所は `scripts/repo-assumptions-allow/` に 1 件 1 ファイルで理由を添えて許す |
| 頼みの受け入れ条件が曖昧 | `requirements-design` が、実装の前に確かめられる形へ直すよう求める |
| 設計の時点で IaC の差分を取れない | 件数に「見込み」と付けて資源の表から数え、取れない理由と取る時期を「未確認のまま残ること」に書く |
| 設計書に「セキュリティ」が無いのに、コードが認証・認可・個人情報・秘密情報を触っている | `qa-security-scan` が設計の漏れとしてレポートに載せ、チェックリストの点検は続ける |
| アーキテクチャ設計書が無い | `design` は参照も読まずに次の手順へ進む。Issue の設計のついでに作らず、利用者が求めたときだけ作る |
| CI でどのシャードも走らせないテストがある | 集約ジョブが、件数の合わないファイルを出して落ちる |
| テストの一覧や JUnit XML が読めない | `shard.py` が件数の不一致とは別の終了コードで落ちる。0 件どうしの一致として通さない |

## 決めたことと理由

- **手順はコードでなく Markdown の Skill にする。** 設計や調査は状況ごとに判断が変わり、プログラムの分岐で書き切れない。AI が読んで当てはめる方が速い
- **Skill は特定の言語やサービスに寄せない。** 違いは `references/` の言語ごとの文書（`refactoring` の `lang-*.md` など）で持つ。どのリポジトリでも同じ本文を使える
- **`description` だけで選ばせる。** 会話の始めに全 Skill の本文を読むと、文脈を使い切る。frontmatter の合計の字数の目安は、最も厳しい Codex の予算から逆算した
- **ほかの Skill の手順を呼ぶだけの Skill は置かない。** 手順を持つ Skill を 1 つに決め、そこから直に呼ぶ。PR の指摘を直すのは `pr-review --fix`、PR の本文のテストを流すのは `quality-gates`、マージの後の片付けは `worktree` である。同じことをする Skill が 2 つあると、利用者はどちらを使うか迷い、案内の文書と配布の一覧も二重に保守することになる
- **本文は細かい観点を `references/` に分ける。** 使わない観点まで毎回読ませない
- **サブエージェントには抜粋を渡す。** 本文を丸ごと読ませると、上の層の責務（承認や記録）まで行おうとする。抜粋は本文から取り出すだけにし、本文に無い規則を足さない
- **横断の関心事は、当たらない行も残す。** ほかの当たらないセクションは見出しごと消すが、この表で行を消すと、確かめて当たらなかったのか、確かめ忘れたのかをレビューで見分けられない。扱いの中身は表へ写さず、書いた場所を指すだけにする
- **IaC の差分は設計の時点で 1 度取り、リリースの前に取り直す。** 資源の置き換えや削除は、定義を読むだけでは気付けず、承認する人にも見えない。ただし設計からリリースまでに環境が変わるので、設計の差分を反映の承認には使わない
- **別のリポジトリの IaC は、申し送りとして設計書に残す。** 「外の人手の作業」として工程から外すと、値と時期が IaC の担当へ伝わらず、アプリの反映に間に合わない
- **操作の記録は、調べるためのログと分ける。** 誰が何をしたかを後から示すものなので、追記だけにし、書き換えと削除の権限をアプリに与えない。個人情報の値を入れると記録そのものが漏えいの元になるので、対象は ID で指す
- **対策を取らないと決めた脅威も、理由と一緒に設計に残す。** 残さないと、`qa-security-scan` のレビューで作り忘れと見分けられない
- **監視の項目には、通知先と障害対応の手順書の保存先を必ず添える。** 通知を受けても何をすればよいか分からない監視は、見られなくなる
- **層とコンテキストは表の列に書く。** 層をまたぐ責務の混在と、コンテキストをまたぐ直接の依存を、実装の前に見つけるためである。層の分け方はリポジトリごとに違うので、名前は設定で差し替えられるようにした
- **全体の形を変える決定と、未決の質問を決めた決定だけを ADR に残す。** Issue の中だけの決定まで入れると、次の設計で読む量が増え、全体の形を変えた決定が埋もれる。そちらは設計文書の「決定の記録」だけに書く
- **ADR を設計文書と同じ Pull Request に載せる。** 承認する人が、全体の形を変える決定だと分かって承認できる。ADR だけを先にマージすると、設計が承認される前に全体の形が変わる
- **未決の質問と ADR は、始めから別のファイルに分ける。** 並列の作業が同時に追記するので、ほかのセクションの変更と衝突させない
- **データの「移行」の欄は、DB の移行の規則を `release` から借りる。** 移行を流す場所・拡張と縮小の分け方・戻し方はデプロイの順序と切り離せないため、[バージョンのリリース](release.md#サービスの-db-の移行) が 1 か所で持つ。`design` は欄に書く項目だけを示し、規則を写さない
- **CI のテストは、説明だけでなく写して使うテンプレートで渡す。** 集約ジョブの起動の条件や件数の突き合わせは、1 つ欠けても CI が成功に見える。毎回書き起こさせると、この抜けに気づけない
- **`shard.py` は標準ライブラリだけで動く 1 ファイルにする。** 利用先の CI は NDF を持たないので、写すだけで動く必要がある
- **割り当てを自動にしても、件数を突き合わせる。** 利用先はテストの実行の行を書き換えるので、割り当てが正しくても走らないテストが生まれうる
- **実測秒の表は CI に書き換えさせず、PR でコミットする。** CI に書き込みの権限を渡さずに済み、同じコミットの割り当てがいつも同じになる
- **新しい Skill を作る前に、既存の Skill へ足せないかを見る。** `refactoring` の言語ごとの参照、`design` の領域ごとの参照がその形である。数が増えると、選び間違いと `description` の予算の超過が起きる
- **使われた回数は、AI に数えさせず、ai-plugins のスクリプトで数える。** AI が会話の記録を検索して数えると、流すたびに AI の費用がかかり、人が頼んだときしか数が更新されない。配る Skill にはせず、ai-plugins の `scripts/` に置く。数える対象が NDF の Skill だけで、利用先のリポジトリでは使わないためである
- **集計に出すのは、Skill の名前と数だけにする。** 結果は提案を作る AI に渡るので、会話の本文とファイルのパスを含めない
- **数える前に、前の回のファイルを消す。** 会話の記録が無いなどで数えられなかった回は、古い数が載らず、足りない材料として提案に添えられる
- **使われた回数が 0 でも、すぐには消さない。** `ndf run` の AI が文書を直接読んだ回数は、`ndf run` が残した記録の分だけ数える。記録を残し始める前に読まれた分は入らないので、数える日数の分がそろうまでは、0 でも使われていることがある。消すかと、そろうまでに確かめることは [`AUTHORING.md`](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/AUTHORING.md) の基準で決める
- **工程を進める手順だけの Skill は持たず、判断の基準だけを残る Skill へ移す。** 工程の順序・承認・記録は `ndf run` のコードが持つので、Skill にも書くと 2 つの手順が食い違う。一方、タスクの分け方やプレリファクタリングの判断のような基準は、会話で設計するときにも `ndf run` の指示から指されたときにも使うので消さない。移す先は、その判断が答える問いを受け持つ Skill にする
- **設計・詳細設計・実装計画は、実装と同じ Pull Request に載せ、1 回のレビューと承認で見る。** 設計だけの Pull Request を先に通す形は持たない。実物の無い設計への指摘は直しが次の指摘を生み、実物と並べて読む方が誤りを確かめられるためである（[`ndf run` のレビューの工程](run.md#レビューの工程)）。`design` と `requirements-design` は承認を求める所を足さず、承認する人が読む欄の書き方だけを持つ
- **Skill はモードを選ばず、`ndf run` が選んだモードを受け取る。** モードの選び方は `ndf run` の [`contracts/workflow/run/mode.md`](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/contracts/workflow/run/mode.md) が 1 か所で持つ。Skill にも選び方を書くと、2 つの基準が食い違う。設計の成果物の要否（`design` の [deliverables.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/design/references/deliverables.md)）と完了の定義（`quality-gates` の [definition-of-done.md](https://github.com/devbasex/ai-plugins/blob/main/plugins/ndf/skills/quality-gates/references/definition-of-done.md)）は、モードを軽い変更（`prototype`・`hotfix`・`light`）と `standard`・`strict` にまとめて引く。リファクタリング・運用の作業・文書の提出はモードでは表せないので、変更の性質で別の行を引く。リファクタリングは振る舞いを変えないので要求と受け入れ条件を持たず、どのモードでも重なる。運用の作業と文書の提出はプロダクションコードを持たず、テストの代わりに外部の系へ届いたものか出典との一致を確かめるためである
- **行いの縛りは、本文から `restraints.md` へ分け、Skill を開くときに出し分ける。** 本文に「ミッションのセッションでは守らなくてよい」と書き足すと、縛りと打ち消しの両方を読むことになり、縛りに従って止まることがある。Skill をセッションの種類ごとに 2 本持つと、片方だけが古くなる
- **箇条書きや表の途中に置く縛りには、代わりの文を必ず書く。** 書かないと、決まりは無いと伝える 1 文が隣に出て、残すべき決まり（本番の承認など）まで打ち消して読める
- **行いの縛りは、頭書き（`description`・`when_to_use`）に書かない。** 頭書きは環境変数で出し分けられず、ミッションのセッションでも AI に渡る。縛りを書くと、本文で外していても、AI が途中で止まって人に問う。例外は `disable-model-invocation: true` の Skill（`issue-discovery` など）で、利用者が明示して起動する旨を頭書きに残す。Claude Code はこの Skill の頭書きを AI に渡さないので害が無く、このキーを持たない Codex には要るためである
