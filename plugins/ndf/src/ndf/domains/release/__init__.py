"""リリース（段階ごとのモジュール。#1142 の M2。旧い子 RF8 #2995）。

リリースは GitHub Actions の workflow（利用者のリポジトリは `skills/release/assets/workflows/ndf-release.yml` を置いて
再利用可能なワークフローを呼ぶ）が行う。リリースの PR の承認は GitHub のレビューか `ndf run` の承認の工程が持ち、
NDF は承認の記録を書かない（#5775）。

段階とオーナー:

| 段階 | モジュール |
| --- | --- |
| 設定から選ぶ | `forms_decide`（リリースの形の表）・`names_decide`（タグ・リリースブランチの書式）・`since_decide`（範囲の起点と終点） |
| 材料を集める | `version_store`（バージョンの保存先のアダプター）・`plugins`（マーケットプレイスとプラグインの定義）・`ndf_settings`（設定と設定の手順）・`units`（`release_branch` のスプリントを集める）・`gather` |
| 組み立て | `assemble`（版上げ・変更点・設定の手順・PR） |
| 資料 | `materials_decide`（リリースの PR の本文の資料） |
| クリーンアップ | `cleanup`（worktree のクリーンアップ） |
| リリース記録 | `record_decide`（記録の本文と読み方）・`record`（含めた PR の各々へ書く・同じ PR へリリース後テストの記録を書く） |
| タグと GitHub Release | `tagging` |
| リリース後テスト | `verify`（ベースブランチのそろえと利用者の設定のスナップショット） |

名前が `_decide.py` で終わるモジュールは副作用の無い判断（バージョン・名前の書式・リリースの形・範囲・変化・変更点・
CI の数え方・証跡・同期の手・設定のスナップショットの行・含む PR・記録の本文）で、単体で確かめる。サブコマンドは `cli`。
"""
