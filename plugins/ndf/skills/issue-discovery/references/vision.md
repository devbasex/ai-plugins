# Vision への提案が読む材料

`ndf discover --aspect vision` は、利用の記録（`materials.needs.usage`）・市場と競合（`materials.needs.market`）・法令や OS などの環境（`materials.seeds.environment`）が `.ndf/project.json` にあれば読む。無くても提案は作り、足りない材料を結果に添える。形は `development-workflow/schemas/project.schema.json` にある。

## 利用の記録を読む範囲

本番の利用の記録には個人情報と秘密が含まれうる（共通原則 C3）。

- `scope.aggregate_only` が `true` の行だけを読む。`false` の行は読まず、足りない材料に理由を載せる
- 設定が無ければ利用の記録を何も読まない
- コマンドは `ndf discover` が打つ。期間 `scope.days` は環境変数 `NDF_USAGE_DAYS` で渡す
- 出力は、`scope.mask`（正規表現。当たった所を `***` にする）と秘密の伏せ字を通してから AI へ渡す。AI は読み先へ自分でつながない
- 読み先の認証は人が済ませる。NDF は認証の設定をしない
