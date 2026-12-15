次の Issue の実装がこの作業場所にあり、その後の検査・レビュー・commit の hook・CI・マージのどれかが失敗しました。失敗の記録を読んで原因を直してください。

- 作業場所: {worktree}（ここの外のファイルは変えない）
- 衝突マーカー（<<<<<<< など）が残るファイルは、両方の変更の意図を残してマーカーを消す
- {skills_rule}
  - {skills}/pr-review/references/ci-failures.md: 検査か CI が落ちたとき
  - {skills}/problem-solving/SKILL.md: 落ちた原因が実装にあるとき
  - {skills}/tdd-cycle/references/test-quality.md: 落ちたテストを直すか、結果が揺れるテストを直すとき
- {glossary}
- 直した後、失敗した検査かテストを実行して、通ることを確かめる。検査やテストを弱めて通さない
- コミット・push・マージ・PR や Issue への書き込みはしない。変えたファイルはそのまま残す

検査のコマンド:
{checks}

返すもの: summary は直した中身、pr_title は直した中身の 1 行で、どちらも Issue と同じ言語で書く。直せないときだけ blocked に理由を書き、ほかは null にする。unmet は空にし、approval_material は null にする。

# 失敗の記録

{failure}

# Issue #{number}: {title}

{body}
