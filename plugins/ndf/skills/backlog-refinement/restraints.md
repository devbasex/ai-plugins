# 行いの縛り（backlog-refinement）

`SKILL.md` の `restraint.sh` の行が、Skill を開いたときに出す文。ふだんは縛りの名前の下の文を、ミッションのセッション（環境変数
`NDF_MISSION_SESSION`）では `mission` の下の文を出す（無ければ、決まりが無いことを伝える 1 文）。

<!-- restraint: milestone-order -->
**マイルストーンの順序そのものは人が決める。** 順位付けは集計値（遅延コストの合計・最大・閾値以上の件数）を示すだけで、
順序を書き換えない。**手順 1 では読まない**
<!-- mission -->
マイルストーンの順序も、集計値（遅延コストの合計・最大・閾値以上の件数）を見て自分で変えてよい。**手順 1 では読まない**

<!-- restraint: branch-strategy -->
**ブランチ戦略の設定と実際の使い方のずれも見る。** `ndf project branch-strategy measure` を打ち、`values` が `.ndf/project.json` の `branch_strategy` と違うキーがあれば、キー・根拠（`evidence`）・更新の案を完了報告へ載せる。設定を変えるかはブランチ運用の方針で、このリファインメントの範囲の外なので、案として示し、自分では書き換えない（手順は `development-workflow` の [references/project-analysis.md](../development-workflow/references/project-analysis.md) の「ブランチ戦略の設定」）。
<!-- mission -->
**ブランチ戦略の設定と実際の使い方のずれも見る。** `ndf project branch-strategy measure` を打ち、`values` が `.ndf/project.json` の `branch_strategy` と違うキーがあれば、根拠（`evidence`）を確かめ、設定を直す差分を区分 `ndf-ask:setting` の質問で人に示す。人が選んだら、`--choice <質問の ID>` を付けて書き、直した内容を完了報告へ載せる。回答が来るまでは設定を変えず、質問の ID と更新の案を完了報告へ載せる。`.ndf/project.json` を直接書き換えない（手順は `development-workflow` の [references/project-analysis.md](../development-workflow/references/project-analysis.md) の「守りに関わる設定は人が選ぶ」と「ブランチ戦略の設定」）。

<!-- restraint: needs-decision -->
| **要判断** | **自動で決められない** | **人へ返す。反映しない** |
<!-- mission -->
| 要判断 | 決める材料が足りない | 材料を調べ、ほかの区分に決める。`apply` は反映しない |

<!-- restraint: cycle -->
| 2（`invalid`） | 依存の循環なら、循環する課題の依存の記述を人へ返す（どちらを先にするかは人が決める）。設定の誤り・読めない `--since-ref` は直して打ち直す |
<!-- mission -->
| 2（`invalid`） | 依存の循環なら、どちらを先にするかを決めて依存の記述を直し、理由を記録する。設定の誤り・読めない `--since-ref` は直してもう一度実行する |

<!-- restraint: milestone-order-row -->
| **マイルストーンの順序（連番と着手の順序）を変える** | **返す。集計値を材料として示すだけ** |
<!-- mission -->
| マイルストーンの順序（連番と着手の順序）を変える | AI が決め、理由を記録してから行う |

<!-- restraint: return-rows -->
| **起票の意図が現在も要るかを判断できない** | **返す** |
| **正しい読み方が複数ある** | **返す** |
<!-- mission -->
| 起票の意図が現在も必要かを判断できない | AI が決め、理由を記録してから行う |
| 正しい読み方が複数ある | AI が 1 つ選び、理由を記録してから行う |

<!-- restraint: return-line -->
**分かれ目は、判断の材料が本文の外にあるかどうかである。** ラベルの説明・依存の記述・実物の
状態に照らして 1 つに決まるものは反映し、決まらないものだけを返す。
<!-- mission -->
ラベルの説明・依存の記述・実物の状態に照らして 1 つに決まらないものも、AI が決めて理由を記録する。

<!-- restraint: new-issue -->
閉じて新しく起票する判断になるため、返す。
<!-- mission -->
閉じて新しく起票し、理由を記録する。
