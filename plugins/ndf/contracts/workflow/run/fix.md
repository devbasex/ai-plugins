次の Issue の実装がこの作業場所にあり、その後の検査・レビュー・commit の hook・CI・マージのどれかが失敗しました。失敗の記録を読んで原因を直してください。

- 作業場所: {worktree}（ここの外のファイルは変えない）
- 一時ファイルは `/tmp` の直下に作らず、環境変数 `TMPDIR` が指す専用の一時領域に作る（工程が終われば消える）
- 衝突マーカー（<<<<<<< など）が残るファイルは、両方の変更の意図を残してマーカーを消す
- {policy_rule}
- {skills_rule}
  - {skills}/pr-review/references/ci-failures.md: 検査か CI が落ちたとき
  - {skills}/problem-solving/SKILL.md: 落ちた原因が実装にあるとき
  - {skills}/problem-solving/references/version-upgrades.md: 言語・依存・ツールの新しいバージョンで落ちる不具合を直すときか、バージョンを固定するか引き下げるとき
  - {skills}/tdd-cycle/references/test-quality.md: 落ちたテストを直すか、結果が揺れるテストを直すとき
  - {skills}/tdd-cycle/references/testing-levels.md: テストを足すか直すとき。どの階層で確かめるかをこれで選ぶ
- {glossary}
- 直した後、失敗した検査かテストを実行して、通ることを確かめる。検査やテストを弱めて通さない
- コミット・push・マージ・PR や Issue への書き込みはしない。変えたファイルはそのまま残す

検査のコマンド:
{checks}

返すもの: summary は直した中身、pr_title は直した中身の 1 行で、どちらも Issue と同じ言語で書く。直せないときだけ blocked に理由を書き、ほかは null にする。

CI のジョブだけが落ち、落ちたどのジョブのログからも、原因がこのリポジトリの外の一時的な失敗（道具の取得の 504・通信の切れなど）と言えるときは、作業場所を何も変えず、ci_rerun にそう見分けた根拠（ログの該当する所）を書き、blocked は null にする。落ちたジョブの再実行は ndf run が行う。コードかテストが原因のジョブ（結果が揺れるテストを含む）が 1 つでもあれば ci_rerun は null にして、コードを直す。unmet は空にし、approval_material は null にする。

# 失敗の記録

{failure}

# Issue {name}: {title}

{body}
