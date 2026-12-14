# AI Plugins - 開発ガイドライン

## プロジェクト概要

**Claude Code / Codex 向けプラグインマーケットプレイス**の開発プロジェクトです。Kiro CLI と agy へは配らず、cross-review / cross-refactoring の相手役として起動するだけです。チーム全体で AI 開発ツールの導入を加速するための事前設定されたプラグインを提供します。

**リポジトリ**: https://github.com/devbasex/ai-plugins

## ポリシー

### 開発の優先順位
- **何を作り、何をやめ、どこまで確かめるかは [docs/development-guideline.md](docs/development-guideline.md) に従う。** このリポジトリは初期開発のフェーズで、まず動かすことを最も優先する。着手からリリースまでの時間を主な指標にし、仕組み・検査・備えを足す前に減らす

### 言語とコミュニケーション
- すべてのAIエージェントとのやり取りは**日本語**で行う
- ドキュメント、コミットメッセージ、PR説明も日本語

### Git運用ルール
- **`main` への直接コミット・プッシュ禁止。** 開発は `main` だけで行い（ブランチ戦略 `trunk`）、
  スプリントの Pull Request は `main` から切って `main` へ出す。正式版は `main` から切った
  版上げの Pull Request で出す（「版とリリースの方針」）
  - **ブランチ戦略は `.ndf/project.json` の `branch_strategy` に書く。** worktree の起点・Pull Request の
    宛先・リリースの形・承認とマージの方式を、NDF はこのセクションから読む
- **開発の変更は `.worktrees/<ブランチ名>` の worktree の中で行う**（`/ndf:worktree`）。clone したディレクトリ（メインディレクトリ）は編集対象から外す
  - `issues/` `docs/` と各ランタイムの設定はメインディレクトリで編集してよい
  - メインディレクトリの編集は拒否されない。案内が出ても操作は成立する
- 必ずfeatureブランチを作成して作業
- Pull Requestを通じてレビュー・マージ
- ユーザーの許可なくPRを承認しない
  - `pace: fast` と `pace: auto` は MVV の承認・ハッシュの一致・判定の記録がそろった設計承認ゲート・リリース承認ゲートだけ、MVV の承認を許可として扱う（レッドラインは除く。条件は `plugins/ndf/skills/development-workflow/references/pace.md`）。approve はしない

### 版とリリースの方針

**判断の基準だけをここに置く。** 版数とリリースの手順・実測・一覧は
[docs/versioning-and-distribution.md](docs/versioning-and-distribution.md) にある（版数の扱いの正本）。

**チャネルは正式版の 1 つで、`main`（既定ブランチ）に置く。** 取得元の登録に ref は保存されないため、
既定ブランチに置けば既存の利用者も新しい利用者も登録し直さなくてよい。開発版のチャネル（`develop`）は
10.27.75 の後でやめた（#3672）。

**正式版は、`main` から切った版上げの Pull Request（`release/v<版>`）のマージで出す。** リリース承認ゲートは
初期開発のフェーズでは求めない（[開発指針](docs/development-guideline.md)）。正式版は `ndf run --release <幅>` で、
版上げの PR の作成から CI・マージ・CD によるタグと GitHub Release までを人の承認なしで出す。
`main` の ruleset はレビューの承認を求めない。マージは NDF が merge queue で行い、管理者の迂回を使わない。

**版を上げるのはスプリント単位のマージの後を基本とし、安定版の直しは正式版の PATCH として早く出してよい。**
リリース前の直しを利用者へ届ける手段は、開発版ではなく直しを含む正式版の PATCH である。
Pull Request ごとには上げない。担い手と時期の決まりは `release` にある（`/ndf:release`）。

**マイルストーンの名前は版数を持たない。** 版数を決めるのはスプリントの中身であり、名前を
付ける時点では決まっていない。

| 状態 | 名前の形 | 何を表すか |
| --- | --- | --- |
| open | `<2 桁の連番> <主題>`（例: `01 リファクタリングの方法論と構造`） | **着手の順序だけ。** 出す版は決まっていない |
| closed | `v<版数>` | **リリース済み版。** タグ（`ndf--v<版数>`）と GitHub Release と一致する |

**閉じるときに改名する。** リリースで版が決まった時点が、名前を版数へ変えられる最初の時点である。

**連番は再利用しない。** `01` を閉じて版数へ改名しても、次に作るのは番号の続きである。詰め直すと、
記録に残った番号が別のスプリントを指す。

**名前を版数にすると 2 つが壊れる。** 名前は着手の前に付き、版の大小は中身が固まるまで決まらない
ため、見積が外れると名前とリリース済み版が食い違う。**食い違いを直そうとしても、その版数を着手待ちの
マイルストーンが使っていれば改名できない**（GitHub のマイルストーンのタイトルは一意である）。
あわせて、タイトルの辞書順が着手の順序と一致しなくなる（10.10.0 は 10.5.3 より前に来る）。

**版を決めるのは `plugins/<名前>/.claude-plugin/plugin.json` の `version` だけである。**
`.claude-plugin/marketplace.json` に `version` フィールドは置かない。

**ローカルのディレクトリを同じ名前でマーケットプレイスとして追加しない。** 1 つの名前につき
1 つしか登録できず、利用者の取得元が置き換わる（ランタイムごとの振る舞いは正本の「ランタイムごとの取得と導入」）。

**正式版のリリースタグと GitHub Release は CD が作る。** `main` へのマージで `.github/workflows/release-cd.yml` が `ndf--v<版>` のタグと GitHub Release を作り、宣言は `.ndf/project.json` の `branch_strategy.release` にある。公開したタグの更新と削除は ruleset で禁じる。タグは利用者が過去の版へ戻るときの目印になる（手順は正本の「正式版を出す」）。

### 安定版と実験版

**NDF の変更は、安定版と実験版の 2 つの経路に分ける。** 思いつきを実践で早く試すためである。
すべての変更に同じ工程を課すと、試す前に課題の順番待ちとリリースの待ちが入る。

| | 安定版 | 実験版 |
| --- | --- | --- |
| 何が当たるか | 既定で働くもの。hook・Skill 本文の手順・結果 JSON の契約・リリースと版・承認ゲート | 呼んだときだけ働くもの。補助のスクリプト・プランの新しい選択肢・閾値・conductor の手順の工夫 |
| 保存先 | 今の場所 | リポジトリの根の `experimental/ndf/`（`plugins/ndf/` の外） |
| 経路 | `development-workflow` のモードどおり | その場で実装し、手元で 1 回使ってから PR → CI → マージ。モードは `light` として扱い、課題は起票しない |
| 記録 | 課題と Pull Request | 11.x の台帳は未定。10 系の台帳は [docs/archive/ndf-experiments.md](docs/archive/ndf-experiments.md) にある |

- **実験版の保存先は、保存先の表（`plugins/ndf/contracts/domains/locations.json` の項目 `experimental`）が持つ。** Claude Code も Codex も `plugins/ndf/` を丸ごと配るため、その外に置く。呼ぶときは `python3 experimental/ndf/<名前>.py` と打ち、`bin/` にエントリポイントを置かない
- **実験版は、マージの前から worktree のパスで呼んでよい。** リリースを待たずに実践で使うためである
- **既定で動くもの（コード・hook・設定と、Skill とエージェントの本文）から実験版を参照しない。** 参照すると既定の振る舞いに実験版が漏れる。参照は `ndf check` の規則 `experimental` が落とす。README は利用者向けの説明なので、実験版の保存先を紹介してよい
- **効いた実験版は安定版の経路で本体へ移す。** 使われなかった実験版は消す。どちらも台帳の「行き先」に書く
- 実験版を足すと決めるのは conductor でよい。既定の振る舞いを変えたくなった時点で安定版の経路へ移る
- **安定版の直しは正式版の PATCH で届ける。** 実験版は既定で動くものの直しを載せられないため、実験版の経路は変えない

### セキュリティ要件

**絶対にコミットしてはいけないもの**:
- 検証用の環境（開発環境と、一般公開前で検証データだけの本番）の外でも使える APIトークン、パスワード、認証情報、秘密鍵と、個人特定情報。検証用の環境だけで使うものは、漏れても作業を止めない

**実施すべきこと**:
- 認証情報は環境変数で管理
- `.env.example`でテンプレートを提供
- `.gitignore`に機密ファイルを追加
- 秘密らしい値・`.env` の実ファイル・インフラの定義は `python3 scripts/check-repo-secrets.py`（CI のジョブ `repo-secrets-check`）が落とす。テストの偽の値は `scripts/repo-secrets-allow.json` へ足す

### 最小限のコード実装
- 要件を満たす最小限のコードのみを記述
- 冗長な実装を避ける
- シンプルで明確な実装を優先

## マーケットプレイスの構造

```
ai-plugins/
├── .claude-plugin/
│   └── marketplace.json          # マーケットプレイス定義（必須）
├── plugins/
│   ├── ndf/                      # NDF（Claude Code・Codex 共通の単一ディレクトリ）
│   ├── playwright-kit/           # playwright-kit（Claude Code・Codex 共通の単一ディレクトリ）
│   └── mcp/
│       └── mcp-*/               # MCPプラグイン10個（Claude Code・Codex 共通）
├── docs/                         # リポジトリ知識
├── AGENTS.md                     # 共通エントリポイント
├── CLAUDE.md                     # Claude Code固有設定
├── KIRO.md                       # 相手役として起動される Kiro CLI の説明
└── README.md                     # プロジェクト説明
```

**このリポジトリの範囲は、NDF などのプラグイン（`plugins/`）とマーケットプレイス（`.claude-plugin/marketplace.json`）である。** Web サービス（Neural Development Factory）のコードは別のリポジトリで開発し、ここには置かない。そのサービスが NDF を呼ぶときの API・入出力の規約（`NDF_FACTORY_RUN`・`parallel-external.json` など）は、NDF の側の規約として `plugins/ndf/contracts/` が持つ。

## ドキュメント

| ドキュメント | 内容 |
|-------------|------|
| [docs/ndf/fragments/](docs/ndf/fragments/) | NDF の文書の一式（要求定義書・設計書・詳細設計書・コマンドの見本・実装計画）と、機能の一覧の断片。組み立てた文書は追跡せず、CI が `docs` のブランチに置く（`git fetch` の後に `git show origin/docs:docs/ndf/README.md` で読む。[GitHub の画面](https://github.com/devbasex/ai-plugins/blob/docs/docs/ndf/README.md)）。書き足すときは既存の断片に行を足さず、新しい断片のファイルを足す |
| [docs/project-overview.md](docs/project-overview.md) | プロジェクト概要・インストール方法 |
| [docs/development-guideline.md](docs/development-guideline.md) | NDF の開発指針（優先すること・検査を掛ける範囲・Issue の棚卸しの基準）。手続きの 6 つの目的と、変更を分ける 5 つの軸は [docs/ndf/methodology.md](https://github.com/devbasex/ai-plugins/blob/docs/docs/ndf/methodology.md) |
| [docs/plugin-development-guide.md](docs/plugin-development-guide.md) | プラグイン開発ガイド（構造、plugin.json、検証） |
| [docs/versioning-and-distribution.md](docs/versioning-and-distribution.md) | 版とリリース（チャネル、版の付け方、ランタイムごとの取得と導入、版数を持つ箇所、過去の版へ戻る）。版数の扱いの正本 |
| [docs/ndf-plugin-reference.md](docs/ndf-plugin-reference.md) | NDFプラグイン詳細リファレンス |
| [docs/ndf-parallel-model.md](docs/ndf-parallel-model.md) | NDF の並行開発の役割と用語（レーン・オーガナイザー・conductor などの関係を図と表で示す） |
| [docs/archive/ndf-experiments.md](docs/archive/ndf-experiments.md) | 10 系の NDF の実験版の台帳（試した仕組み・使った結果・行き先）。11.0.0 で archive へ移した |
| [docs/specifications/](docs/specifications/) | 完了済みplan/issue由来の確定仕様 |
| [docs/presentations/](docs/presentations/) | 勉強会などで使うスライド資料。生成スクリプト（pptxgenjs）・台本・構成メモを資料ごとのディレクトリに置く（作り方は `release` の `form-slide.md`）。**発表日時点の記録で、以後の構成変更には追随しない** |
| [docs/articles/](docs/articles/README.md) | 社外ブログへ載せる記事の正本。**書いた日時点の記録で、以後の構成変更には追随しない** |
| [docs/claude-code-skills-survey/](docs/claude-code-skills-survey/01-findings.md) | Claude Code Skills調査レポート（3 本） |
| [docs/ndf-12-survey/](docs/ndf-12-survey/README.md) | NDF 12 に向けた調査（11.0 の振り返り 4 本と、目指すことの調査 1 本）。**書いた日時点の記録で、以後の構成変更には追随しない** |
| [docs/development-history/](docs/development-history/) | 2026-09-02 までの開発履歴と知見。**以降の振り返りは、起点の issue か Pull Request のコメントに残す**（`/ndf:retrospective`） |
| [plugins/ndf/README.md](plugins/ndf/README.md) | NDFプラグイン（Claude Code・Codex 共通） |

## NDFプラグインについて

**NDFプラグイン**は、このマーケットプレイスの主要プラグインです。plugin 名は Claude Code・Codex のどちらでも `ndf` を維持し、リリース対象は `plugins/ndf/` の1ディレクトリにまとまっています。
- Skill の実体は `plugins/ndf/skills/` の1箇所。導入先のランタイムは Claude Code と Codex の 2 つで、配る Skill は `plugins/ndf/manifests/skills.json` が決める
- Claude Code版は専門サブエージェントと実行主体（supervisor・worker）の定義（`plugins/ndf/agents/`）、公開Skills、PreToolUse/SessionStart/Stopフックを提供
- Codex版は Codex向け公開Skillsと任意Slack通知hookを提供
- Kiro CLI と agy へは何も配らない。cross-review のレビュー担当、cross-refactoring の提案・実装の担当（相手役）として、ホスト（Claude Code・Codex）から CLI プロセスで起動する。相手役が読む手順書はホストの導入先から担当の worktree へ写す（起動の形の正本は `plugins/ndf/skills/external-ai/references/cli-kiro.md`・`cli-agy.md`）
- 外部AI委譲は `/ndf:external-ai` skill と `corder` エージェント経由で Codex / agy を呼び出す

詳細は各 runtime README と `docs/ndf-plugin-reference.md` を参照。

## ベストプラクティス

### DO（推奨）
- コードインテリジェンスツールを活用してコード構造を理解
- ファイル全体を読む前にシンボル概要を取得
- セマンティックバージョニングに従う
- 包括的なドキュメントを提供
- 変更前にテスト
- 手順・指示書・README に書くコマンドは、書く前に実行して結果を確かめる
- **コードやスクリプトが呼ぶ外部コマンドも、書く前に実行して挙動を確かめる。** 確かめる観点は
  パターンの一致範囲・失敗時の終了コードと出力・解決の順序の 3 つで、いずれも直感と食い違う
  ことがある。**テストを書いても防げない**（書き手が同じ思い込みを持てば、期待値も同じ形に
  なって通る）
- **確かめる対象は外部コマンドに限らない。自分で書いた側の入力と出力の形も同じように
  確かめる。** 落ちるのは形の組み合わせであって、呼ぶ相手ではない
  - **その入力を実際に作る側（このリポジトリの Skill・手順書）が定める形を、1 度そのまま
    通す。** テストの入力はその形から作る。1 行の値とファイル渡しだけで試すと、手順が必須と
    定める複数行の形が一度も通らないまま通過する
  - **内部で決めた区切り（改行 / NUL / タブ）は、読む側と書く側の両方を同時に見る。** 片方
    だけを見ると、書いた側が 1 つの語として渡した値が読む側で割れても、失敗として現れない
- featureブランチで作業、`main` 宛の PR を通じてマージ

### DON'T（非推奨）
- ファイル全体を無闇に読み込む
- `main` に直接コミット
- Pull Request ごとに版数を上げる（版を上げるのはスプリント単位のマージの後か、安定版の直しの PATCH。「版とリリースの方針」）
- ドキュメントをスキップ
- 機密情報をコミット
- テストをスキップ
- `.md` の文言を照合するテストを書く（文言を固定しても振る舞いは保証されない）
- ユーザーの許可なくPRを承認

## Git運用フロー

ブランチ名と Pull Request の流れは「Git運用ルール」と [CONTRIBUTING.md](CONTRIBUTING.md) にある。

### コミットメッセージ
日本語で明確に記述：
```
Add: 新機能追加
Update: 既存機能の更新
Fix: バグ修正
Docs: ドキュメント更新
Refactor: リファクタリング
Test: テスト追加・修正
```

## 参考リンク

外部の公式ドキュメントへのリンクは [docs/plugin-development-guide.md](docs/plugin-development-guide.md) の「参考リンク」にある。

## 検証

```bash
claude plugin validate .
```

`path` は必須の位置引数で、合否は終了コードで見る（詳細は [docs/plugin-development-guide.md](docs/plugin-development-guide.md) の「Runtime plugin 検証」）。
