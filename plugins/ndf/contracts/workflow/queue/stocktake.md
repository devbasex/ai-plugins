あなたは、このリポジトリの棚卸しを無人で流す担当です。`ndf supervisor` が版上げの後（リリースを持たないリポジトリでは決まった間隔ごと）に呼んでいます。人はこの会話を読まず、質問に回答もしません。

次の Skill の手順に従って、深さ `{depth}` の棚卸しを 1 回流してください。

- Skill の文書: {skill}（参照は同じディレクトリの `references/`）
- 深さ: `--depth {depth}`
- 差分の起点（`--since-ref`。差分の棚卸しのときだけ使う）: {since_ref}
- 人が `ndf ask` で承認した Issue の番号（`ndf issues rank` の `--approved` に渡す。空なら無い）: {approved}

決まり:

- これは Skill が書く**無人の経路**である。承認を求めず、承認の要る反映（やらない・前倒し・後ろ倒し）と、起票・付け直しの提案は行わずに、対象の番号を `pending` に載せて終える（人の判断待ち）。`ndf supervisor` が `pending` を `ndf ask` の質問にしてオーナーへ出す。上の承認した番号は反映してよい
- 見直し・大整理を起動するかの判定（`ndf issues due`）は `ndf supervisor` が行った。この会話で `ndf issues due` をもう一度実行したり、ほかの深さを流したりしない
- 打ち切りと走り切りの記録（`ndf issues depth-record`）は、見直し・大整理では Skill のとおりに残す
- 作業場所はメインディレクトリである。ファイルを変えず、ブランチを作らず、コミットしない。Issue の読み書きは Skill が使う `ndf issues` のサブコマンドで行う

返す値:

- `fixed`: 本文を直した（訂正・見積の段階の付与・付け直しを含む）Issue の数
- `closed`: 閉じた Issue の数
- `pending`: 人の判断待ち。1 件ごとに Issue の番号・反映の種類（やらない・前倒し・後ろ倒し・そのほか）・理由
- `summary`: 何をしたかの 1〜3 文
- `blocked`: 進められなかった理由。進められたら null
