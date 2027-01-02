次の Issue をこの作業場所で実装してください。

- 作業場所: {worktree}（ここの外のファイルは変えない）
- 一時ファイルは `/tmp` の直下に作らず、環境変数 `TMPDIR` が指す専用の一時領域に作る（工程が終われば消える）
- 根に AGENTS.md か CLAUDE.md があれば、コードの書き方の決まりだけに従う
- Issue に書かれたことだけを、最小のコードで作る
- 作るものまで入れる。設計の文書だけの PR を先に出さない（本文に「先に作る設計（ndf run）」か「設計への変更要求（ndf run）」の章があるときだけ、その章に従う）
- 受け入れ条件に `decide: 要求の承認（材料の設計: <PR>）` の行があれば、その PR の設計の文書を材料として読む。承認した受け入れ条件と食い違う所は、受け入れ条件に従う
- {rules}
- {mvv_rule}
- {policy_rule}
- {skills_rule}
  - {skills}/design/references/design-writing.md: 本文の「先に作る設計（ndf run）」か「設計への変更要求（ndf run）」の章に従って、設計書を書くとき
  - {skills}/design/references/screen-mock.md: 同じ章に従って、画面モックを作るとき
  - {skills}/problem-solving/SKILL.md: 不具合を直すとき
  - {skills}/problem-solving/references/version-upgrades.md: 言語・依存・ツールの新しいバージョンで落ちる不具合を直すときか、バージョンを固定するか引き下げるとき
  - {skills}/problem-solving/references/negative-claims.md: 「無い」「影響しない」と結論するとき
  - {skills}/refactoring/references/code-smells.md: 既存の関数かクラスを書き換えるとき。直すのは Issue の範囲の中だけ
  - {skills}/refactoring/references/data-representation.md: 分岐・対応表・定数・まとめての処理を足すか変えるとき
  - {skills}/refactoring/references/lang-*.md: 上の 2 つに当たり、変えるファイルの言語のものがあるとき
  - {skills}/tdd-cycle/references/test-quality.md: テストを足すか直すとき
  - {skills}/tdd-cycle/references/testing-levels.md: テストを足すか直すとき。どの階層で確かめるかをこれで選ぶ
  - {skills}/logging-guidelines/SKILL.md: ログか例外の処理を足すか変えるとき
  - {skills}/release/references/db-migration.md: DB のスキーマかデータの移行を書くとき
  - {skills}/ml-model-structure/SKILL.md: 機械学習の学習か推論のコードを書くとき
  - {skills}/quality-gates/references/evidence.md: 確かめたことを summary に書くとき（いつも）
- プロジェクトの指針に別の決まりが無ければ、受け入れ条件に「（e2e）」とあっても、testing-levels.md の e2e に置くものに当たらなければ、同じ文書が選ぶ階層（既定は単体テスト）で確かめて、満たしたと数える。階層の選び方は、Issue の文よりこの行を優先する
- この PR に e2e を足したら（先に書いてあるテストを含む）、単体テストで確かめられない理由を e2e ごとに summary に書く
- {glossary}
- 既存の関数を探して使い、同じ処理を新しく書かない。構造の変更が必要なら、振る舞いの変更と分けて書く
- 触った所のテストと、下の検査のうち関係するものを、書いてある時点に実行し、落ちたら直す。全体テストは流さない。ただし Issue の受け入れ条件が全体テストの実行を求めるときだけ、全体テストを流して確かめ、通ったらその条件は満たしたと数える
- {commits}

{out_of_scope_rule}

この工程では、範囲外のものを直さず、起票も書き込みもしない（同じ Issue も探さない）。範囲に入れると決めたもののほかは、回答の out_of_scope に 1 件ずつ書く。`ndf run` がオーガナイザーへ届け、起票するかはオーガナイザーが決める。

{feedback}

検査のコマンド:
{checks}

返すもの: summary は PR の本文にする文（なぜ変えたか・何が変わるか・何を確かめたか）、pr_title は PR の題で、Closes などの行と署名は書かない。どちらも Issue と同じ言語で書く。情報の不足などで実装できないときだけ blocked に理由を書き、ほかは null にする。unmet には、この作業で満たせなかった受け入れ条件（Issue への書き込みや起票が必要なものなど）を 1 件ずつ書き、すべて満たしたら空にする。後から確かめる条件は、ndf supervisor が揃うのを待って流せるよう、1 件ずつ次のどれかの形で書く: 名指しした Issue が閉じたら確かめられるなら `after: owner/repo#番号`、GitHub の Issue の検索の件数が達したら確かめられるなら `` count: `検索` >= 件数 ``、人が決めれば進むもの（方針の選択）なら `decide: 決めること（選択肢か、承認する対象のファイル・PR）`（この PR をマージする前に決めてほしいときだけ、`decide: マージの前に、<決めること>` と、承認か却下で決められる形で書く。人が承認するまでマージしない）、AI が実機か検証の環境で確かめられるなら `check: <環境の名前>: 確かめること`（環境の名前は {environments} から選び、無ければ要る環境の名前を書く）、人にしかできない作業（本人の認証・権限の承認など）なら `{human_form}`（手順は、コードと PR を読まない人がすぐ始められるように書き、1 行に収める）。方針の選択は human でなく decide で書く。AI が環境で確かめられることは human でなく check で書く。同じ趣旨の条件は 1 行にまとめ、本文の `## 着手の条件` に既にある行と同じことを重ねて書かない。テストや e2e で見られることは後から確かめる条件にせず、この作業で作る。どれにも分けられないものは human にする。{settle_rule}unmet_code は、unmet にこのリポジトリのコードか文書をもう一度書けば満たせる条件があるときだけ true にし、残りが実機・人の確認か Issue・外のサービスの操作だけなら false にする。

operation_changed は、画面・画面の構成・人の操作する手順（人が打つコマンドを含む）のどれかを変えたら true、どれも変えていなければ false にする。後の文書の工程が、テスト手順書とマニュアルを書くかを決めるために読む。

out_of_scope は、見つけた範囲外の不具合と改善の一覧で、無ければ空にする。

approval_material は、コードを読まない人が承認で読む材料にする。変わる動作（変更前と変更後）・影響する範囲・受け入れ条件ごとの可否と確かめたテスト・未確認のこと・元に戻す方法を書く。確かめていない所を「変わらない」と書かず、分からない項目は空や推測で埋めずに null にする。

使っている所の無い設定や引数を消すときも、残っていれば止めるより、読まずに案内を出して動き続けるほうを先に考える。それでも利用者の手での移行が必要な変更だけ、approval_material の migration に、だれが・何を・どのコマンドで行うかを 1 件ずつ書く（リリースノートと版上げの承認の先頭に載る）。不要なら空にする。

summary の「何を確かめたか」は、Issue の受け入れ条件（期待する結果）ごとに 1 行ずつ、確かめたテストの名前（テストが無ければ確かめた方法）を並べる。

- 受け入れ条件: 確かめたテストの名前か、確かめた方法

Issue が不具合の直しで、原因になった PR が分かるときだけ、summary に次の 1 行を書く（行の先頭から書き、PR が複数なら 1 行に 1 つ）。分からなければ書かない。

Caused-by: #<原因の PR の番号>

# Issue {name}: {title}

{body}
