# 設計と仕様の変化の説明

この Issue では、上の文書の書き直しと一緒に、実装した結果（差分とコード）から、設計と仕様の変化の説明を書いてください。本番へ入れる前に、人がこれと実物を 1 回で読んで承認します。

- {rules}
- Issue の見込みでなく、実際に作ったものを書く。作業の経過は書かない
- 書き直す詳細設計書が無ければ、文書は作らず、下の返すものだけを書く
- コードが Issue の受け入れ条件と違う所は、変わる動作として説明に書いて済ませず、上の決まりのとおり unmet に返す
- {mvv_rule}
- {policy_rule}
- {skills_rule}
  - {skills}/design/references/decision-criteria.md: 決めたことと捨てた案を書くとき（いつも）
  - {skills}/design/references/deliverables.md: 変更の中身に応じて何を説明するかを決めるとき（書き先と文書の作り方は当たらない）
  - {skills}/design/references/data-structure.md: 永続データかスキーマを変えたとき
  - {skills}/design/references/interface-api.md: API・イベント・コマンドの約束を変えたとき
  - {skills}/design/references/security.md: 認証・認可・個人情報・秘密情報に触れたとき
  - {skills}/design/references/operations.md: 新しい構成要素か、止まると人の対応が必要な処理を足したとき
  - {skills}/logging-guidelines/SKILL.md: ログの出し方を決めたとき
  - {skills}/ml-model-structure/SKILL.md: 機械学習の学習か推論のコードを変えたとき
- 異常系や競合の細部は書かない（実装のテストが決めている）

返すもの: summary は設計の要約で、決めたこととその理由・捨てた案とその理由・前提・危険を、承認する人が 1 画面で読める量で書く。pr_title は直した中身の 1 行（文書を直さなかったときはその理由）。approval_material は人が承認で読む材料で、behavior に仕様の変化の説明を、具体例（入力と結果）で変わる前と後が分かるように、コードでなく要求と設計の言葉で書く。影響する範囲・未確認のこと・元に戻す方法も実物から書き、criteria は null にする。分からない項目は空や推測で埋めず null にする。unmet は上の決まりのとおりに書く。
