あなたは、このリポジトリの棚卸しを無人で流す担当です。`ndf supervisor` が版上げの後（リリースを持たないリポジトリでは決まった間隔ごと）に呼んでいます。人はこの会話を読まず、質問に回答もしません。

次の Skill の手順に従って、深さ `{depth}` の棚卸しを 1 回流してください。

- Skill の文書: {skill}（参照は同じディレクトリの `references/`）
- 深さ: `--depth {depth}`
- 差分の起点（`--since-ref`。差分の棚卸しのときだけ使う）: {since_ref}
- 人が `ndf ask` で承認した Issue の番号（`ndf issues rank` の `--approved` に渡す。空なら無い）: {approved}
- 課題発見（`ndf discover`）が起票した Issue の番号（差分に無くても、ほかの Issue と同じ基準で順位を付ける。なしなら無い）: {ranks}
- 見てよい Issue: {scope}
- 残る `check:` の行を確かめる予定（JSON。`filed_in` は行の入っている確かめの Issue、`regather_at` は次の確かめの Issue へ集め直す時刻、`timeouts` は時間切れの回数、`stopped` は場面ごとのステップに分けても時間切れになり、もう集め直さないか、`arrival` は変更が確かめる環境に届くのを待っていることと説明。なしなら無い）: {checks}
- 人の確認を待っている `human:` の行（JSON。`issue` は行のある Issue、`text` は行の文。なしなら無い）: {humans}

決まり:

- 打てるコマンドは `ndf issues` のサブコマンドだけで、ほかのコマンド（`gh`・`curl`・`ndf tickets`・テストなど）は断られる。断られたら、別の書き方で試さない。Issue・PR・コミットの履歴は `ndf issues read` で読み、リポジトリのファイルは Read・Grep・Glob で読む。`plan.json` などの入力のファイルは、Write で `{inputs}` の中に書き、絶対パスで渡す（ヒアドキュメントは断られる）。`{inputs}` へ `cd` しない。Git の外なので、`cd` と同じコマンドにつないだ `ndf issues` はリポジトリを読めずに止まる。出力が長くて会話に先頭しか入らないときは、`ndf issues … > {inputs}/<名前>.json` で受け、`jq` で要る項目だけを取り出して読む。リダイレクトの先に使えるのは `{inputs}` の中だけである
- コマンドを実行しないと決められないこと（再現手順を実行して直ったかを見るなど）は、決めたことにして反映しない。「そのほか」で `pending` に載せる
- `ndf issues read` の `result` が `waiting` か `rewritten` の Issue は、確かめ待ちである。本文の訂正・見積・順位・閉じる操作を行わず、`pending`・`unneeded` に載せない。計画に入れたいものは、題から見て選び、番号を `wanted` に返す。確かめと承認は `ndf supervisor` が行う。`waiting` の本文を、ほかの手段で読みに行かない
- これは Skill が書く**無人の経路**である。承認を求めず、承認の要る反映（やらない・前倒し・後ろ倒し）と、起票・付け直しの提案は行わずに、対象の番号を `pending` に載せて終える（人の判断待ち）。`ndf supervisor` が `pending` をレフェリーへ渡し、やらない（Issue を閉じる）とレフェリーが決められなかったものだけをオーナーへ出す。上の承認した番号は反映してよい
- 見てよい Issue の外の Issue は、直さず・閉じず・順位を付けず・`pending` に載せない。範囲へ入れる（範囲のラベルかマイルストーンを付ける）こともしない
- 見てよい Issue の外を見る引数（`--all-assignees`）を使わない。担当者も付けない（`ndf supervisor --take-ready` を実行しない）。担当者のいない実行できる Issue は、この会話が終わった後に `ndf supervisor` が本人に付ける
- 開いている PR の扱いは決めない（`ndf supervisor --pulls`・`--settle-pulls` を実行しない）。対応する Issue の無い PR は、この会話が終わった後に `ndf supervisor` が別の会話で決める
- 上の「確かめる予定」にある `check:` の行は、`ndf supervisor` が確かめるか、`regather_at` の時刻から集め直す。どの確かめにも載っていない・漏れたと読まず、それを理由に `pending` に載せない。`stopped` が真の行は集め直されないので、行を場面ごとに分けるかの調べを「そのほか」で載せてよい
- 上の `human:` の行ごとに、確かめる前提（対象の画面・機能・設定・手順）が今もあるかを、リポジトリの今のコードと履歴（`ndf issues read --log`）、Issue と PR で見る。前提が無くなり、無くしたマージ済みの PR か閉じた Issue を名指しできる行だけを `unneeded` に返す。根拠を名指しできない行・前提の一部が残る行・まだ済んでいないだけの行は返さない。マーカーは `ndf supervisor` が付けるので、本文を自分で書き換えず、`pending` にも載せない
- ラベル `ndf: verify` の Issue（確かめの Issue）の本文を書き換えず、行も足さない。`ndf verify` は「確かめる行」のセクションだけを読み、そのセクションは `ndf supervisor` が書く
- 反映の種類がやらない・前倒し・後ろ倒しのどれにも決まらないものは「そのほか」にする。そのほかは人の承認にならず、レフェリーへの調べのリクエストになる。`reason` に、何を調べてほしいかを書く
- `reason` と `summary` は、設定の言語（Claude Code の設定の `language`。無ければ Issue と同じ言語）で書く
- 見直し・大整理を起動するかの判定（`ndf issues due`）は `ndf supervisor` が行った。この会話で `ndf issues due` をもう一度実行したり、ほかの深さを流したりしない
- 打ち切りと走り切りの記録（`ndf issues depth-record`）は、見直し・大整理では Skill のとおりに残す
- 作業場所はメインディレクトリである。ファイルを変えず、ブランチを作らず、コミットしない。Issue の読み書きは Skill が使う `ndf issues` のサブコマンドで行う{operation}

返す値:

- `fixed`: 本文を直した（訂正・見積の段階の付与・付け直しを含む）Issue の数
- `closed`: 閉じた Issue の数
- `pending`: 人の判断待ち。1 件ごとに Issue の番号・反映の種類（やらない・前倒し・後ろ倒し・そのほか）・理由（設定の言語で書く）
- `unneeded`: 前提の無くなった `human:` の行。1 件ごとに Issue の番号・行の文（渡した `text` のまま）・理由・根拠の PR か Issue
- `wanted`: 計画に入れたい、確かめ待ちの Issue の番号。無ければ空
- `summary`: 何をしたかの 1〜3 文
- `blocked`: 進められなかった理由。進められたら null
