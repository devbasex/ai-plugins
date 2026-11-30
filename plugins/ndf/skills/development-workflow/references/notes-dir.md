# 作業メモのフォルダ（`<ndf-notes>/<スプリントの名前>/`）

conductor と supervisor が、承認資料・工程の出力の JSON・PR 本文の下書きなどの作業ファイルを置くフォルダの決まりである。
[agent-layers.md](agent-layers.md) の起動指示の「作業ディレクトリ」と「承認資料の置く場所」がここを指す。

## 例

スプリント `p9-lplace-r1` の設計のフェーズ（課題 #550）で、conductor は `ndf places path ndf-notes --prepare` の結果の
`outputs.path`（`/work/app/.ndf/notes`）を得て、supervisor の作業ディレクトリを `/work/app/.ndf/notes/p9-lplace-r1/設計-550/` に決める。

## 求め方

`<ndf-notes>` は conductor が `ndf places path ndf-notes --prepare` で得たパス（結果の `outputs.path`。メインディレクトリの
`.ndf/notes/`）である。どの worktree から打っても同じパスになり、中の `*` の `.gitignore` で git は無視する。
`<スプリントの名前>` はスプリントのステートマシンを作るときの名前（`ndf progress new` の第 1 引数）である。
conductor 自身の承認資料と PR 本文の下書きも `<ndf-notes>/<スプリントの名前>/` に書く。

## 消す時点

**このフォルダ `<ndf-notes>/<スプリントの名前>/` は、スプリントの全工程の記録を終えた後に conductor が消す。**
消す前に、次の 3 つをすべて確かめる。

1. スプリントの最後の工程である棚卸しの報告を受け取った（候補が 0 件で飛ばした場合を含む）
2. 各フェーズレポートの `終えた工程` に挙がった工程を、すべて `ndf progress finish` で終えた（打ち方は [agent-layers.md](agent-layers.md) の「conductor → supervisor」。プランで流した工程はプランが記録するので打たない）
3. 回答を待っている承認が残っていない

承認資料と工程の出力の JSON は、マージとクリーンアップの後も、リリース承認ゲート・仕上げのフェーズ・`finish` が使う。
先に消すと元に戻せず、工程がステートマシンで未完了のまま残る。本番へのリリースが無いスプリントでも条件は同じである。
3 つがそろうまでは消さない。スプリントの名前が分からないときも消さずに、残した旨を報告へ載せる。

```bash
rm -rf -- "<ndf-notes>/<スプリントの名前>"             # 名前を空にしない（<ndf-notes> ごと消える）
```
