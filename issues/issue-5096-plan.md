# #5096: 会話の登録と同じレーンの再開

## 関連リンク

- [要求仕様](issue-5096-requirements.md)。条件は番号で参照する。
- [設計書](issue-5093-5096-design.md)・[詳細設計の地図](issue-5093-5096-design-detail.md)。
- モード: standard。relay の公開引数と複数モジュールの振る舞いを変える。

## 修正対象

詳細設計の地図の相関の単位を引く。

| ファイル | 変える中身 |
| --- | --- |
| `plugins/ndf/src/ndf/domains/relay/runtime_sessions.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/src/ndf/domains/relay/signals.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/src/ndf/domains/relay/wrapper.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/src/ndf/domains/relay/hub.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/src/ndf/adapters/relay_codex.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/src/ndf/domains/hooks/guards/relay_busy.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/src/ndf/domains/hooks/guards/relay_mark.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/src/ndf/domains/hooks/main.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/contracts/hooks/runtimes.json` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/contracts/domains/env.json` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/tests/domains/relay/test_runtime_sessions.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/tests/domains/hooks/test_relay_runtime_events.py` | 詳細設計の地図・関数仕様に従う |
| `plugins/ndf/skills/development-workflow/references/relay.md` | 詳細設計の地図・関数仕様に従う |

## タスク分解

### Task 1: 既存経路と実CLIの形を固定する

- **対象ファイル:** 上表のテストファイル。実際のCLI・hook入力の形を先に調べる。
- **変更内容:** Claude の既存動作を固定し、Codexの最初の場面を実CLIで1度試して引数とイベントの形を保存する。新機能の不成立は失敗する契約テストへ移す。
- **進め方:** 退行テスト → 落ちる契約試験 → 最小実装。テストはCIに寄せ、手元で全体テストを打たない。
- **満たす受け入れ条件:** 5096:8。

### Task 2: 会話登録・再開を通す

- **対象ファイル:** 修正対象の全ファイル。
- **変更内容:** 詳細設計の契約を実装し、失敗・未知の能力を正しい結果へ変換する。生成スキーマを再生成する。機能を端から端まで通す単位として実装し、土台だけで完了にしない。
- **進め方:** 失敗する契約テスト → 最小実装 → 整理。実CLIとtmuxの確認は認証や設定を変更せずに行い、確認不能なら未達を報告する。
- **満たす受け入れ条件:** 5096:1〜9。

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 会話登録と再開 | Task 1・2 | 5096:1・5096:2・5096:3・5096:4・5096:5・5096:6・5096:7・5096:8・5096:9 | 800 | 2 | ランタイム別の起動と管理（#5093。会話登録が先行単位のruntime契約とCodex起動を使い、hubとwrapperの変更箇所が重なるため） | 2 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 2 | 会話登録と再開 | 会話登録と再開: 無し | ランタイム別の起動と管理（#5093） → 会話登録と再開: 会話登録が先行単位のruntime契約とCodex起動を使い、hubとwrapperの変更箇所が重なるため |

## リファクタリングの時機

| 時機 | 対象 | 理由 |
| --- | --- | --- |
| 実装の前（準備のリファクタリング） | 独立した準備タスクは作らない | 最初の単位の退行テストと一緒に境界を切り出す |
| 実装の中 | 各タスク | TDD の整理 |
| スプリントの終わり（cross-refactoring） | runtime境界と相関の重複 | 両単位を集めた後に1回で見直す |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 実CLIのイベントが設計の相関証拠を持たない | Task 1で最初に実測し、確認不能を成功扱いにせず設計へ戻す |
| 差分が見込みを超える | 各単位1000行上限を再計測し、承認済み単位定義を更新してから継続する |

## 切り戻し手順

実装PRをrevertし、利用者が追加したCodexレーンは停止して起動し直す。認証・利用者設定の移行を行わない。

## 完了の定義

- [ ] 各受け入れ条件に実測・CIの証跡が対応し、未確認を合格と数えない。
- [ ] 全必須CI、契約検査、cross-reviewを通す。
