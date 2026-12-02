# 要求仕様: 開発の工程の外で作った Pull Request のマージを、hook で止めない

元の Issue: https://github.com/devbasex/ai-plugins/issues/5133

## 何が起きたか

これまで、NDF の開発の工程（`/ndf:development-workflow`）は、本番へ届く Pull Request（以下 PR）のマージの前に、利用者の承認を求めてきた。承認したことは PR のコメントに証跡として残し、証跡がそろってからマージしてきた。

ところが NDF の hook は、これまで PR が工程で作られたかを見ずに、本番へ自動で届くリポジトリでの `gh pr merge` をすべて止めていた。NDF の工程を使わずに人や AI が自由に作った PR も、本番チャネル（リリースしたバージョンが利用者へ届くブランチ）へのマージなら同じように止まっていた。

利用者は 2026-12-02 に、承認の証跡を求めるのは開発の工程のための機能であり、工程の外で自由に作った PR はそのままマージできるべきで、hook で止めるのはやりすぎだと判断した。

## 種類

機能追加（今の確定仕様は「本番へ自動で届くリポジトリでは直の `gh pr merge` を止める」と約束しており、その約束を工程の PR だけに狭めるため）

## 今の姿

これまで、NDF の hook の guard `merge-production` は、AI が Bash で直に打つ `gh pr merge` を、マージ先のリポジトリの設定（`.ndf/project.json` の `branch_strategy.release.deliveries`）で判定している。マージした時点で本番へ自動で届く設定なら止め、NDF のマージの手順（`ndf ci merge`）へ回す。hook の中では通信しないので、PR のマージ先のブランチも、PR を誰がどう作ったかも見ていない。

| マージの手段 | 本番へ自動で届く設定のリポジトリでの今の振る舞い |
| --- | --- |
| Bash で直に `gh pr merge` | hook が必ず止める。承認の証跡がそろっていても止める |
| `ndf ci merge` | 承認の証跡が無ければ、承認待ちで止まる（工程のマージは `--production-gate` で終え方を選ぶ） |
| GitHub の画面からのマージ | hook は関わらない |

本番へ自動で届かない設定（届け先が手動だけ）のリポジトリでは、hook は `gh pr merge` を止めていなかった。

実際に確かめた結果（2026-12-02、11.2.1 の main、このリポジトリ）: 承認済みの PR https://github.com/devbasex/ai-plugins/pull/5085 を指す `gh pr merge 5085 --merge` の判定を guard に渡すと、「本番チャネルへのマージが自動で本番へ届く。hook の中では Pull Request のマージ先を確かめられないため、直の gh pr merge を止めた」で止まった。

これまで、CI の側では、リリースの workflow（`.github/workflows/release-cd.yml`）の承認の検査（approval-check）が、承認の証跡を確かめて PR に commit status `ndf/release-approval` を付けてきた。ブランチ戦略が `trunk` のリポジトリではバージョンを上げる PR（リリースブランチの名前の PR）だけを扱い、ほかの PR には何も付けない。`trunk` 以外では、本番ブランチへ向かう PR をすべて扱う。2026-12-02 に確かめたとき、このリポジトリの `main` の必須チェックに `ndf/release-approval` は入っていなかった。

SSOT（その事実の唯一の保存先）:

- hook の判定の決まり: [docs/specifications/ndf-production-merge-approval.md](../docs/specifications/ndf-production-merge-approval.md) と [docs/specifications/ndf-rebuild.md](../docs/specifications/ndf-rebuild.md) の決定 91
- guard の一覧: [plugins/ndf/contracts/hooks/guards.json](../plugins/ndf/contracts/hooks/guards.json) の `merge-production`

### エンジニア向けの補足

これまでのコードは次のとおりだった。

- 判定は `plugins/ndf/src/ndf/domains/hooks/strict.py` の `_judge` で、`core/production_merge.py` の `automatic_rows` が `automatic` を返すと止める。証跡は読まない
- 同じ guard は、コメントを書く `gh` の呼び出しに承認の証跡のマーカーが入っていても止める（証跡を NDF の回答の経路だけが書くため。 https://github.com/devbasex/ai-plugins/issues/4409 ）
- `ndf ci merge` は `ci_cli.py` の `_approved_by` で証跡を探し、無ければ `--production-gate`（既定は `stop`）で終える
- CD が扱う PR の規則は `domains/release/route_decide.py` の `unhandled_reason`

## 何を足すか・変えるか

| | 今 | 変えた後 |
| --- | --- | --- |
| 工程が扱っている PR に Bash で直に `gh pr merge` | hook が止める | 今と同じく止める |
| 工程の外で作った PR に Bash で直に `gh pr merge` | hook が止める | hook は止めない |
| 工程が扱っている PR を `ndf ci merge` でマージ | 証跡が無ければ承認待ちで止まる | 今と同じ |
| 工程の外で作った PR を `ndf ci merge` でマージ | 証跡が無ければ承認待ちで止まる | 証跡が無くても承認待ちで止まらない（「起票者の推定」S2） |
| 工程の PR かを見分ける手段 | 無い | 設計で決める（スプリントのステートマシンの記録・ブランチの名前・PR の本文のマーカーなど） |

## 今の利用者への影響と互換

この変更により、本番へ自動で届く設定のリポジトリで、工程の外で作った PR を AI がマージできるようになる。これまで止まっていた操作が通るので、止まることを前提にした運用（hook を避けて GitHub の画面からマージするなど）は要らなくなる。工程の PR の扱いは変わらない。

## なぜ困るか

これまで、NDF を入れたリポジトリでは、NDF の工程を使わない小さな PR（手で作った修正など）も、AI に頼むとマージできなかった。毎回 hook を止める環境変数を付けるか、GitHub の画面から人がマージする必要があった。NDF の流儀を、工程を使わない作業にまで持ち込んでいた。

## 目的

この変更により、承認の証跡を求めるのは開発の工程が扱う PR だけにする。工程の外で自由に作った PR は、hook に止められずにマージできるようにする。

## 対象範囲

含む:

- hook の guard `merge-production` が、工程の PR と工程の外の PR を見分け、工程の外の PR の `gh pr merge` を止めないようにすること
- `ndf ci merge` が、工程の外の PR を承認待ちで止めないようにすること
- CI の承認の検査（`release-cd.yml` の approval-check）が工程の外の PR を止めるかを確かめ、結果を設計書に書くこと

含まない:

- 工程の PR の承認の求め方と、承認の証跡の形の変更
- コメントに承認の証跡のマーカーを書く `gh` の呼び出しを止める振る舞いの変更
- `ndf ci merge` が merge queue の構成の不足で承認済みの PR を入れられない不具合（ https://github.com/devbasex/ai-plugins/issues/5099 で扱う）
- 読み手役の確認の記録で質問を止める guard の削除（ https://github.com/devbasex/ai-plugins/issues/5132 で扱う）

## 前提

- 前提 1: この変更の後は、工程の外で作った PR を本番へマージしてよいかを、マージを指示した人か AI が決める。NDF は承認を求めない
- 前提 2: この設計では、工程の PR を hook の中で通信せずに見分けられる（hook はこれまでどおり通信しない）

## 受け入れ条件

この変更の後に、次の条件を満たす。

- ~~1. 本番へ自動で届く設定のリポジトリで、工程の外で作った PR に Bash で `gh pr merge` を打つと、hook は止めない~~ → 次の条件へ変更の案（2026-12-02、設計レビューの指摘による。設計承認ゲートで利用者が確かめる）。理由: hook は通信しない（前提 2）ので、番号か URL で打つ呼び出しでは PR のブランチ名が分からず、工程の PR を確実に見分けられない。手元の工程の記録で見分けると、別の端末で作った工程の PR が承認なしに通る
- [ ] 1. 本番へ自動で届く設定のリポジトリで、工程の外で作った PR に、ブランチ名を指定するか対象を省いて（作業中のブランチの PR へ）Bash で `gh pr merge` を打つと、hook は止めない。番号か URL で打つと hook は止めて `ndf ci merge` を案内し、`ndf ci merge` は承認を求めずにマージへ進む（受け入れ条件 4）
- [ ] 2. 本番へ自動で届く設定のリポジトリで、工程が扱っている PR に Bash で直に `gh pr merge` を打つと、今と同じく hook が止め、NDF のマージの手順へ回す（退行しない）
      前提の確認: `pytest plugins/ndf/tests/domains/hooks/test_strict.py -k direct_merge_in_auto_delivery_repo_is_denied` が通る。PR 5085 を指す呼び出しも止まった（2026-12-02）
- [ ] 3. 工程の PR かを決められない（工程の記録を読めない・形が違う）ときは、今と同じく止める側へ倒す
- [ ] 4. 工程の外で作った PR を `ndf ci merge` で打つと、承認の証跡が無くても承認待ち（`--production-gate` の終え方）で止まらずにマージへ進む
- [ ] 5. 工程が扱っている PR を `ndf ci merge` で打つと、承認の証跡が無ければ今と同じく承認待ちで止まる（退行しない）
- [ ] 6. 本番へ自動で届かない設定（届け先が手動だけ）のリポジトリでは、今と同じく工程の内外によらず hook が `gh pr merge` を止めない（退行しない）
      前提の確認: `pytest plugins/ndf/tests/domains/hooks/test_strict.py -k merge_in_manual_delivery_repo_passes` が通る（2026-12-02）
- [ ] 7. コメントを書く `gh` の呼び出しに承認の証跡のマーカーがあれば、今と同じく hook が止める（退行しない）
      前提の確認: `pytest plugins/ndf/tests/domains/hooks/test_strict.py -k comment` → 13 件が通る（2026-12-02）
- [ ] 8. 設計書に、CI の承認の検査（approval-check）が工程の外の PR のマージを止めるかを、ブランチ戦略ごと（`trunk` とそれ以外）に確かめた結果と、変えるかの判断がある

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる。この変更により、hook の guard `merge-production` と `ndf ci merge` の判定に「工程の PR か」が加わり、工程の外の PR で止まらなくなる。互換の経路は持たない（`互換なし`） |
| データ | 工程の PR の見分けに使う記録を足すかは設計で決める。今ある記録の移行は要らない見込み |
| 既存の振る舞い | この変更により、本番へ自動で届く設定のリポジトリで、工程の外の PR のマージが通るようになる。工程の PR の振る舞いは変えない |

## 用語

| 用語 | 意味 |
| --- | --- |
| 工程 | 工程表（モードごとに起動する Skill の表）の 1 行。要求と受け入れ条件・設計・実装・リリースなど |
| 承認の証跡 | 承認ゲートで利用者が承認したことを示す、プランの外で残った記録 |
| 本番チャネル | リリースしたバージョンが常用する利用者へ届くブランチ |
| ステートマシン | 工程の並びと、それぞれの状態を持つ表 |

## ドメインイベント

この変更の後に起きることを、時間の順に並べる。

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | AI が PR のマージを打った | `gh pr merge` か `ndf ci merge` の呼び出し | — | — |
| E2 | hook かコマンドが、マージ先の設定から本番へ自動で届くかを決めた | E1 | 設定を読めなければ、今と同じく止める | E1 |
| E3 | hook かコマンドが、PR が工程の PR かを決めた | E2 で本番へ自動で届くと決まった | 決められなければ止める（受け入れ条件 3） | E2 |
| E4 | 工程の外の PR はマージへ進んだ。工程の PR は承認の証跡を確かめた | E3 | 証跡が無い工程の PR は今と同じく止まる | E3 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/hooks/test_strict.py -q` と、`ndf ci merge` の範囲テスト（`plugins/ndf/tests/` の `ci` の配下） |
| 静的解析・型検査 | CI のジョブ `lint`・`guard` |
| 手動確認 | リリースの後、本番へ自動で届く設定のリポジトリで、工程の外で作った PR を AI に `gh pr merge` でマージさせ、hook に止められないことを見る（受け入れ条件 1） |

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 1. 工程の外の PR の `gh pr merge` を hook が止めない | 配ったバージョン | このリリースの後 |

## 未決

| 項目 | 誰が決めるか | 期限 |
| --- | --- | --- |
| 工程の PR をどう見分けるか（スプリントのステートマシンの記録・ブランチの名前・PR の本文のマーカーなど） | 設計者（設計承認ゲートで利用者が確かめる） | 設計承認ゲート |
| CI の承認の検査（approval-check）を、工程の外の PR に合わせて変えるか | 設計者（設計承認ゲートで利用者が確かめる） | 設計承認ゲート |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 工程の PR かの見分け方は設計で決める | 課題の本文「直したい振る舞い」 | 未決 |
| S2 | `ndf ci merge` も工程の外の PR を承認待ちで止めない | 課題の本文「確かめること」と、利用者の判断「自由に作った PR は、そのままマージできるべき」を `ndf ci merge` にも当てた要求の担当の推定（hook だけ直しても、NDF のマージの手順で同じ PR が止まるため） | 受け入れ条件 4 |
| S3 | 工程の PR かを決められないときは止める側へ倒す | 要求の担当の推定。guard `merge-production` が自分の失敗で止める側へ倒す今の方針に合わせた | 受け入れ条件 3 |
| S4 | CI の承認の検査が工程の外の PR を止めるかを確かめる | 課題の本文「確かめること」 | 受け入れ条件 8・未決 |

## リクエスト（原文）

> **マージの承認の証跡を求めるのは `/ndf:development-workflow` のための機能である。** NDF の流儀に従わずに自由に作った PR は、そのままマージできるべきで、hook で止めるのはやりすぎである。

（書き手: 利用者。課題の本文の「利用者の判断」に起票者が書き留めたもの、日付: 2026-12-02）

> - `/ndf:development-workflow` の工程（スプリントのステートマシン・プラン・承認ゲート）が扱っている PR だけ、承認の証跡を求めて止める
> - 工程の外で作った PR の `gh pr merge` は止めない
> - 工程の PR かどうかをどう見分けるか（スプリントのステートマシンの記録・ブランチの名前・PR の本文の印など）は設計で決める
>
> ## 確かめること
>
> - CI の側の承認の検査（`release-cd.yml` の approval-check）や `ndf ci merge` も、工程の外の PR を止めていないか。2026-12-02 には、工程の外の PR ではないが、`ndf ci merge` が merge queue の構成の不足で承認済みの PR #5085 を入れられず、利用者が GitHub の画面から merge queue へ入れた（#5099）

（書き手: 起票者。課題の本文の「直したい振る舞い」と「確かめること」、日付: 2026-12-02。利用者の指示の原文としては扱わない）
