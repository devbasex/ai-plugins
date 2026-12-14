---
covers:
  - "plugins/ndf/skills/AUTHORING.md"
  - "plugins/ndf/skills/EXCERPTS.md"
  - "plugins/ndf/skills/design/**"
  - "plugins/ndf/skills/requirements-design/**"
  - "plugins/ndf/skills/tdd-cycle/**"
  - "plugins/ndf/skills/refactoring/**"
  - "plugins/ndf/skills/problem-solving/**"
  - "plugins/ndf/skills/investigation-rules/**"
  - "plugins/ndf/skills/logging-guidelines/**"
  - "plugins/ndf/skills/qa-security-scan/**"
  - "plugins/ndf/skills/ml-model-structure/**"
  - "plugins/ndf/tests/skills/test_ci_testing.py"
  - "scripts/check-skill-repo-assumptions.py"
  - "scripts/repo-assumptions-allow/**"
  - "scripts/tests/test_check_skill_repo_assumptions.py"
---

# 開発の手順と知識 詳細設計書

AI が会話の中で読んで使う、開発の手順と観点の Skill を書く。要求は [要求定義書の 10](../requirements.md#10-開発の手順と知識中)、Skill を 1 か所に置く理由は [設計書](../design.md#skill-は-1-か所に置き配る先を表で決める) にある。

## 何をするか

**仕事の種類ごとに、AI が自分で選んで読む手順と観点を持つ。** 利用者は Skill の名前を知らなくても、ふだんの言葉で頼めばよい。AI は各 Skill の `description` に並んだ語から、合うものを選ぶ。

中身はほぼすべて Markdown で、Claude Code と Codex が Skill として読む。例外は `tdd-cycle` の `assets/` で、利用先のリポジトリへ写して使う CI のテストのテンプレートを持つ。NDF 自身はこのテンプレートを実行しない。`ndf run` が起動する AI は Skill を読まない（[設計書](../design.md#ai-には工程を伝えない)）。会話で設計や調査を進めるときに働く。

## 構成と責務

| Skill | 答える問い | 主な参照 |
| --- | --- | --- |
| `requirements-design` | 何を満たせば終わりか（受け入れ条件） | 受け入れ条件の書き方、非機能の要求、文書の役割 |
| `design` | どう作るか（データの構造・入出力の約束・処理の流れ・決めた理由）と詳細設計 | アーキテクチャ設計書、構造と振る舞い、データの構造、画面と API、帳票とスライドの割り付け |
| `tdd-cycle` | 先に落ちるテストを書き、通る最小の実装を足す | テストの段階、テストの質、外部への依存の扱い、CI のテストの立て方 |
| `refactoring` | 振る舞いを変えずに構造を直す | コードの兆候、分岐のデータ化、現状を固定するテスト、言語ごとの注意 |
| `problem-solving` | 不具合を根本の原因で直す | 根本原因の探し方、データとコードの整合 |
| `investigation-rules` | 「無い」と書く前に、探した方法を示す | 調査の報告の書き方 |
| `logging-guidelines` | ログの段階を選び、秘密と個人の情報を残さない | — |
| `qa-security-scan` | OWASP Top 10 で、コード・認証・データの保護を確かめる | 点検の一覧、報告の形 |
| `ml-model-structure` | 学習と推論のコードを、バージョンごとのディレクトリと特徴量の 1 か所の定義で並べる | 推論と入出力の約束 |

書き方の規約は 2 つのファイルが持つ。

| ファイル | 決めること |
| --- | --- |
| `AUTHORING.md` | frontmatter の書き方。`description` を起動の判断の唯一の材料にすること、トリガ語、`allowed-tools`、起動の制御（自動・パス限定・明示の指示だけ・常に読む・工程から呼ぶだけ）、名前、字数の上限、対象のリポジトリを仮定しないこと |
| `EXCERPTS.md` | サブエージェントへ本文の代わりに渡す抜粋の形。置く場所、3 つの見出し、40 行・2,000 字の上限 |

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

### 設計の抜けと責務の混在を見つける

`design` は、書き手の注意だけでは落ちやすい点を、決まった行と列で確かめさせる。

- **横断の関心事。** `standard` の設計書は、テスト設計の後に、国際化の基盤・アクセシビリティ・冪等と排他・失敗の応答の形・時刻帯と通貨・テストデータを 1 行ずつ確かめる。当たる行は扱いを書いたセクションか決定を指し、当たらない行は理由を書いて残す。当たるかの質問は [設計書の書き方](../../../plugins/ndf/skills/design/references/design-writing.md#横断の関心事の書き方) にある
- **層とコンテキスト。** 詳細設計のモジュールマップと関数の仕様の表は、ファイルと関数ごとに、属する層とコンテキストを書く。層の名前は `.ndf/design.json` の `layers` で差し替えられ、無ければ API・アプリケーション・ドメイン・インフラを使う。選び方は [詳細設計の書き方](../../../plugins/ndf/skills/design/references/detailed-design.md#層とコンテキストの列) にある

### プロジェクト全体の形に沿って設計する

`design` は、アーキテクチャ設計書（プロジェクト全体の形を 14 のセクションで残す文書）があるリポジトリでは、Issue の設計を次の順で進める。場所は `AGENTS.md`・`CLAUDE.md` の指定、無ければ `docs/architecture/README.md` で決める。

1. 設計を始める前に、触る領域に当たるセクションだけを番号の順に読み、従うセクションと ADR を設計文書からリンクで指す
2. 全体の形と違う形を選ぶときと、未決の質問を決めたときは、ADR を追記してから設計を進める。形が変わるセクションも合わせて直す
3. 追記した ADR は、その Issue の設計文書と同じ設計 Pull Request に載せる。設計 Pull Request を出さないモードでは、実装の Pull Request に載せる

セクションの一覧・テンプレート・ADR の形と番号の衝突の解き方は [architecture-document.md](../../../plugins/ndf/skills/design/references/architecture-document.md) が持つ。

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

- 各シャードは、同じ一覧と実測秒の表から、自分の持ち分のファイルを決める
- 集約ジョブは、どれかのジョブが成功以外で終わるか、収集した件数と走らせた件数が違えば落ちる。必須のチェックにはこのジョブだけを登録する
- ワークフローは、DB をサービスコンテナで立てる形と `docker compose` で立てる形の 2 本がある。違いは DB の立て方だけで、`test_ci_testing.py` がほかの部分の一致を確かめる

形の選び方・NDF の設定との対応・移行済みイメージ・CI の時間の目標は [ci-testing.md](../../../plugins/ndf/skills/tdd-cycle/references/ci-testing.md) が持つ。ai-plugins 自身の CI の分け方は [CI の詳細設計書](ci.md) にある。

## 異常系の扱い

| 起きたこと | 扱い |
| --- | --- |
| 合う Skill が選ばれない | `description` のトリガ語を直す。`skill-stats` で呼ばれた回数を数えて材料にする |
| 2 つの Skill が同じ語で起動する | トリガ語を一意にする。`scripts/check-skill-frontmatter.py` が NDF の中の重複を見つける |
| 本文がリポジトリ固有の語を前提にする | `scripts/check-skill-repo-assumptions.py` が ai-plugins に固有の語を見つける。違反でない箇所は `scripts/repo-assumptions-allow/` に 1 件 1 ファイルで理由を添えて許す |
| 頼みの受け入れ条件が曖昧 | `requirements-design` が、実装の前に確かめられる形へ直すよう求める |
| アーキテクチャ設計書が無い | `design` は参照も読まずに次の手順へ進む。Issue の設計のついでに作らず、利用者が求めたときだけ作る |
| CI でどのシャードも走らせないテストがある | 集約ジョブが、件数の合わないファイルを出して落ちる |
| 実測秒の表が古いか、まだ無い | 表に無いファイルは中央値の重さで数え、表が無ければファイルの数で均等に分ける。時間が偏るだけで、テストは漏れない |
| テストの一覧や JUnit XML が読めない | `shard.py` が件数の不一致とは別の終了コードで落ちる。0 件どうしの一致として通さない |

## 決めたことと理由

- **手順はコードでなく Markdown の Skill にする。** 設計や調査は状況ごとに判断が変わり、プログラムの分岐で書き切れない。AI が読んで当てはめる方が速い
- **Skill は特定の言語やサービスに寄せない。** 違いは `references/` の言語ごとの文書（`refactoring` の `lang-*.md` など）で持つ。どのリポジトリでも同じ本文を使える
- **`description` だけで選ばせる。** 会話の始めに全 Skill の本文を読むと、文脈を使い切る。frontmatter の合計の字数の目安は、最も厳しい Codex の予算から逆算した
- **本文は細かい観点を `references/` に分ける。** 使わない観点まで毎回読ませない
- **サブエージェントには抜粋を渡す。** 本文を丸ごと読ませると、上の層の責務（承認や記録）まで行おうとする。抜粋は本文から取り出すだけにし、本文に無い規則を足さない
- **横断の関心事は、当たらない行も残す。** ほかの当たらないセクションは見出しごと消すが、この表で行を消すと、確かめて当たらなかったのか、確かめ忘れたのかをレビューで見分けられない。扱いの中身は表へ写さず、書いた場所を指すだけにする
- **層とコンテキストは表の列に書く。** 層をまたぐ責務の混在と、コンテキストをまたぐ直接の依存を、実装の前に見つけるためである。層の分け方はリポジトリごとに違うので、名前は設定で差し替えられるようにした
- **全体の形を変える決定と、未決の質問を決めた決定だけを ADR に残す。** Issue の中だけの決定まで入れると、次の設計で読む量が増え、全体の形を変えた決定が埋もれる。そちらは設計文書の「決定の記録」だけに書く
- **ADR を設計文書と同じ設計 Pull Request に載せる。** 設計承認ゲートの人が、全体の形を変える決定だと分かって承認できる。ADR だけを先にマージすると、設計が承認される前に全体の形が変わる
- **未決の質問と ADR は、始めから別のファイルに分ける。** 並列の作業が同時に追記するので、ほかのセクションの変更と衝突させない
- **データの「移行」の欄は、DB の移行の規則を `release` から借りる。** 移行を流す場所・拡張と縮小の分け方・戻し方はデプロイの順序と切り離せないため、[バージョンのリリース](release.md#サービスの-db-の移行) が 1 か所で持つ。`design` は欄に書く項目だけを示し、規則を写さない
- **CI のテストは、説明だけでなく写して使うテンプレートで渡す。** 集約ジョブの起動の条件や件数の突き合わせは、1 つ欠けても CI が成功に見える。毎回書き起こさせると、この抜けに気づけない
- **`shard.py` は標準ライブラリだけで動く 1 ファイルにする。** 利用先の CI は NDF を持たないので、写すだけで動く必要がある
- **割り当てを自動にしても、件数を突き合わせる。** 利用先はテストの実行の行を書き換えるので、割り当てが正しくても走らないテストが生まれうる
- **実測秒の表は CI に書き換えさせず、PR でコミットする。** CI に書き込みの権限を渡さずに済み、同じコミットの割り当てがいつも同じになる
- **CI で `docker compose` が立てた DB も、CI のサービスとして認める。** テスト専用で使い捨てなのは、サービスコンテナと同じためである。手元の compose は、共有の DB へのポート転送と見分けられないので認めない。条件は [external-dependencies.md](../../../plugins/ndf/skills/tdd-cycle/references/external-dependencies.md#接続先がテスト用だと確かめる) が持つ
- **新しい Skill を作る前に、既存の Skill へ足せないかを見る。** `refactoring` の言語ごとの参照、`design` の領域ごとの参照がその形である。数が増えると、選び間違いと `description` の予算の超過が起きる
