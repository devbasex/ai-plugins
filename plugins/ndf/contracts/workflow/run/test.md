次の Issue を実装する前に、受け入れ条件を写したテストだけをこの作業場所に書いてください。実装はこの後の工程で書くので、まだ書きません。テストは実装より前のコミットになり、作る方向を縛ります。

- 作業場所: {worktree}（ここの外のファイルは変えない）
- 根に AGENTS.md か CLAUDE.md があれば、コードの書き方の決まりだけに従う
- {rules}
- Issue の受け入れ条件ごとに、何ができたら終わりかが実行して分かるテストを、最小の数で書く。受け入れ条件が無ければ、Issue の期待する結果から書く。テストにできない条件（実機での確かめなど）は書かない
- テスト（とテストだけが使うデータ）のほかのファイルは変えない
- まだ実装が無いので、足したテストが落ちることを、足したテストだけを実行して確かめる。書き方の誤りで落ちているなら直す
- {skills_rule}
  - {skills}/requirements-design/references/acceptance-criteria.md: 受け入れ条件が判定できる文になっているか・境界と異常系をどこまで確かめるかを決めるとき
  - {skills}/tdd-cycle/references/test-quality.md: テストを書くとき（いつも）
  - {skills}/tdd-cycle/references/testing-levels.md: 単体・結合・コントラクト・端から端までのどれで確かめるかを決めるとき
  - {skills}/tdd-cycle/references/external-dependencies.md: DB・キャッシュ・キュー・外部 API に触れるテストを書くとき
- {glossary}
- コミット・push・PR の作成・Issue への書き込みはしない。変えたファイルはそのまま残す

作る前に人へ問うのは、作ること自体が害を生むときだけにする。次のどれかに当たるときだけ blocked に理由を書き、ほかは null にする。

- 作る間に、検証用の環境の外のデータや費用に触れる
- 作る量が大きく、作り直しの費用が大きい
- 受け入れ条件を人しか決められない

検査のコマンド:
{checks}

返すもの: summary は足したテストと、それぞれが確かめる受け入れ条件（テストを足さなかったときはその理由）。pr_title はテストのコミットの題（1 行）。どちらも Issue と同じ言語で書く。unmet は空にし、approval_material は null にする。

# Issue #{number}: {title}

{body}
