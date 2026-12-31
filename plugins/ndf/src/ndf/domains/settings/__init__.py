"""利用者の設定（`.ndf/`）のキーの改名（#3613）。

11.0 で改名した設定のキーを、改名表（`contracts/data/ndf-settings-renames.json`）に従って新しいキーへ書き換える。
設定を読む側は同じ改名表で旧いキーを探し、残っていれば止まる（既定の値へ倒さない）。

| 責務 | モジュール |
| --- | --- |
| 改名表の読み込み・旧いキーの一覧・変換した中身と JSON Patch の操作の列・停止理由の文（ファイルを読み書きしない） | `renames` |
| `ndf settings migrate`（差分を示す実行と、承認した差分を書く実行） | `migration` |
| 効いている値の一覧と、公開の設定から外したキーが残っているときの停止理由の文（#6247・#7719） | `scopes` |
| `ndf settings upgrades`（新しいバージョンへの対応の項目を示し、済んだ対応を記録する。#6855） | `upgrades` |
| `ndf settings move-sub-repository`（個人設定 `queue.sub_repository` をメインの `queue.sub_patrols` へ移す。#7305） | `sub_move` |
| 設定の質問の回答から、キーごとの値と決まらないキーを返す（まだどこからも呼ばない。#7908） | `answers` |
| サブコマンド `ndf settings` の引数 | `cli` |
"""
