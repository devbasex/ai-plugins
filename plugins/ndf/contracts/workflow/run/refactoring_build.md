この Issue はリファクタリングなので、振る舞いを変えずに構造だけを直す。次の文書（作業場所の外だが読んでよい）に従う
  - 直す所の探し方と項目の形: {templates}/propose.md の「観点」「やること」「提出形式」。観点・兆候・手法の名前は {references}/vocabulary.md、兆候の説明と共通化してよい重複の見分け方は {references}/code-smells.md、データの形は {references}/data-representation.md
  - 項目ごとの進め方とコミットの形: {templates}/implement.md の「やること」「コミットの規約」「守ること」
  - テストを変えてよい範囲: {references}/test-changes.md。構造を変える前に、触る所の現状固定テスト（{references}/characterization-tests.md）が無ければ足し、今のコードで通ることを確かめてコミットする
  - 言語ごとの注意:
{language_notes}
- 直すものの順は Issue の優先順に従う。範囲の外に見つけたものは直さず、次の測定に任せる
- 既存のテストの期待値は変えない。名前や字面だけを変えて重複の検査を通さない
- 1 項目を 1 コミットにし、コミットの前に関係するテストを実行する。通せない項目は、そのコミットを戻して summary に項目と理由を書く
- どれか 1 つの指標（複雑度・重複・行数など）を良くするために、ほかを悪くしない
