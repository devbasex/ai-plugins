# #5250: 大きな版上げで止まったラッパーの 1 行が、元の引数を保つ起動し直しの経路を名指す

## 関連リンク
- 課題: #5250
- 要求仕様書: [issue-5250-requirements.md](./issue-5250-requirements.md)（受け入れ条件 1〜8）
- 設計書: [issue-5250-design.md](./issue-5250-design.md)（詳細設計を畳んである）
- 親の設計: [issue-5214-design.md](./issue-5214-design.md) の決定 6
- 単位: [issue-5214-plan.units.json](./issue-5214-plan.units.json) の単位「打ち直しの案内」（タスク T7）。単位のファイルは名前の番号の並びと載せる課題を一致させるので、#5214 のファイルの #5214 のタスクとして載せ、実装計画 [issue-5214-plan.md](./issue-5214-plan.md) の Task 7 からここを指す

## タスク

| 項目 | 内容 |
| --- | --- |
| 対象ファイル | `plugins/ndf/src/ndf/domains/relay/wrapper.py`（`MAJOR_CHANGED_LINE`・`AGAIN_RUN`・新設の `MAJOR_AGAIN_FIRST`・`MAJOR_AGAIN_LATER`・新設の `Wrapper._again`・`_spin_line`・`_stop_for_major`）、`plugins/ndf/skills/development-workflow/references/relay.md`、`plugins/ndf/tests/domains/relay/test_relay_wrapper.py`、`plugins/ndf/tests/domains/relay/test_relay_hub.py` |
| 変更内容 | 設計書の「詳細設計」。1 行の後半を、名前つきのラッパーは `ndf relay restart <名前>`、端末のラッパーは「同じ作業ディレクトリで、起動したときと同じコマンドを同じ引数で」（最初の子の後は最初の入力だけ `ndf-next` のブロックに替える）に出し分ける。出し分けは再起動ループの停止と同じ関数で行う。CLI・リレーハブ・状態ファイルには何も足さない |
| 満たすもの | 要求仕様書の受け入れ条件 1〜8。権限の制限を保つこと・最初の子の前の最初の入力と名前・役割・計画を失わないこと（端末のラッパーは 1 行の案内と利用者の打ち直しで保つ。設計書の「人へ残す判断」） |
| 先に要る単位 | 古い経路の撤去（`wrapper.py`・`relay.md`）、案内と検査（`relay.md`） |
| 見込みの差分 | 150 行 |
| 進め方 | 設計書の「テスト設計」の 4 つのテストを先に置いて落とす → 1 行の出し分けと `relay.md` → 全体のテストと静的解析 |

## リスクと対処

| リスク | 対処 |
| --- | --- |
| 単位「案内と検査」と `relay.md` が重なる | 「案内と検査」の後に流す（単位のファイルの依存） |
| 端末の利用者が引数を付けずに打ち直す | 1 行が同じ引数を名指す。仕組みで縛るかは設計承認で決める（設計書の「人へ残す判断」） |
