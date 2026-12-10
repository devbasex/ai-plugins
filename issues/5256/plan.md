# #5256: ndf self の錠と記録を状態の保存先の外へ移し、入れた直後の最初の起動が退避しないようにする

受け入れ条件のハッシュ値: #5256=6d0c9ff05059

## 関連リンク
- 課題: #5256
- 要求仕様書: [issue-5256-requirements.md](./issue-5256-requirements.md)（受け入れ条件 1〜5）
- 設計書: [issue-5256-design.md](./issue-5256-design.md)（詳細設計を畳んである）
- 親の設計: [issue-5214-design.md](./issue-5214-design.md) の `ndf self install` の排他とシェルの設定の行
- 単位: [issue-5256-plan.units.json](./issue-5256-plan.units.json) の単位「導入の記録の保存先」（タスク T1）。#5214 の単位「案内と検査」（[issue-5214-plan.units.json](./issue-5214-plan.units.json)）の後に流す

## タスク分解

### Task 1: ndf self の錠と記録を ndf.sh と同じディレクトリへ移し、退避の 1 行を呼び出し元だけが書く
- **対象ファイル:** `plugins/ndf/src/ndf/domains/entry/place.py`（`self_place`・モジュールの説明・`overlaps_state`・起動ファイルの行の追加と撤去）、`plugins/ndf/src/ndf/domains/entry/cli.py`（`_Work.run`）、`plugins/ndf/src/ndf/identity.py`（`_log_retired`）、`plugins/ndf/tests/domains/entry/test_self_install.py`、`plugins/ndf/tests/domains/entry/test_self_safety.py`、`plugins/ndf/tests/cli/test_cli.py`
- **変更内容:** 設計書の「詳細設計」。devbase でない環境の `self.lock`・`self.json` を `<XDG_CONFIG_HOME か ~/.config>/ndf/` に置き、`self_place` から状態の保存先のパスを外す。`_log_retired` を `log.info` に下げる。置くディレクトリが状態の保存先と重なれば導入と撤去を止め、撤去は記録の実体の識別が一致する起動ファイルだけを消す
- **満たす受け入れ条件:** 1〜5
- **進め方:** 設計書の「テスト設計」のテストを先に置いて落とす → 最小実装 → 全体のテストと静的解析。PR では使い捨ての環境（`env -i`）で入れて `claude --help` を打ち、退避の 1 行が出ないことを本文に残す

## レビューの単位

| 単位 | 含むタスク | 満たす受け入れ条件 | 見込みの差分の行数 | 実行順 | 先に要る単位 | マージの順 | 実際の行数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 導入の記録の保存先 | Task 1 | 5256:1・5256:2・5256:3・5256:4・5256:5 | 180 | 5 | 案内と検査（#5214。identity.py と entry/ を両方が書き換える（旧い保存先の表の文と退避のログ、ndf self の案内と錠と記録の保存先）） | 10 |  |

## 並列と直列

| 実行順 | この実行順の単位 | 並列に流れる単位（依存が無く、触るファイルが重ならない） | 直列に残す依存と理由 |
| --- | --- | --- | --- |
| 5 | 導入の記録の保存先 | 導入の記録の保存先: 打ち直しの案内（#5250） | 案内と検査（#5214） → 導入の記録の保存先: identity.py と entry/ を両方が書き換える（旧い保存先の表の文と退避のログ、ndf self の案内と錠と記録の保存先） |

## 単位を分ける理由

この単位は #5214 の単位に含めず、独立した Pull Request にする。受け入れ条件が別の課題（#5256）の要求仕様書にあり、単位のファイルはタスクの課題をファイル名の番号の並びに持つ必要があるためである。#5214 の単位に含めるには、進行中のスプリントの #5214 の実装計画と単位のファイルの名前を変えることになる。

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 単位「案内と検査」と `identity.py`・`entry/` が重なる | 「案内と検査」の後に流す（単位のファイルの依存） |
| 状態の保存先を用意しないほかのサブコマンドが、将来状態の保存先へ書く | `ndf self` が状態の保存先を作らないことをテストで縛る。ほかの経路はレビューで見る（設計書の「残る不足」） |
