# issues/ の構成

作業中の要求仕様書・設計書・実装計画・調査を置く。**Issue の文書は Issue ごとのディレクトリにまとめる。** これらは下書きで
成果物ではなく、Issue を終える PR の中で文書の一式へ写して消す（下の「終わった Issue の文書の扱い」）。

| 場所 | 中身 |
| --- | --- |
| `issues/<番号>/` | 1 つの Issue の文書。要求仕様書はここにだけ置く |
| `issues/<番号1>-<番号2>/` | 複数の Issue が共有する設計・詳細設計・実装計画（番号は昇順に `-` でつなぐ） |
| `issues/` の直下 | Issue の番号を持たない文書（この README・MVV・共通原則・実行計画・調査資料） |

Issue のディレクトリの中のファイルは、種類の名前にする。

| 種類 | ファイルの名前 |
| --- | --- |
| 要求仕様書 | `requirements.md` |
| 設計書（分けた設計書） | `design.md`（`design-<主題>.md`） |
| 詳細設計書 | `design-detail.md` |
| 実装計画 | `plan.md` |
| 単位のファイル | `plan.units.json` |
| ほかの調査など | 内容を表す英小文字とハイフンの名前 |

番号を持たない文書は、直下に置く。番号の形でない名前のディレクトリも、Issue の文書としては扱わない。

旧い形（直下の `issue-<番号>-<内容>`）は、工程が読まない。`ndf records issues migrate` で新しい形へ移す（打つ場所と、
人の承認が要るものの扱いは `restart` Skill の「旧い形の文書の移行」）。

2026-12-12 に、閉じた Issue の文書 67 件をまとめて消した。消す前の版は [15877fb4e0 の `issues/`](https://github.com/devbasex/ai-plugins/tree/15877fb4e039c524907088fa60d170c80abc943e/issues) にある。
11.0.x までに完了した課題の記録を置いていた `old/` は #4474 で消した。消す前の版は [eb4d652de の `issues/old/`](https://github.com/devbasex/ai-plugins/tree/eb4d652deeb08105ef65a4353aa3c58a6c92e289/issues/old) にある。
NDF の今の姿は [文書の一式（docs/ndf/）](../docs/ndf/README.md) を、リリース済みの変更点は [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) を参照する。

## 終わった Issue の文書の扱い

**Issue を終える PR の中で、決まったことを文書の一式（`docs/<対象>/`）へ写し、同じ PR で下書きを消す。**
`docs/specifications/` には足さない。決まりの正本は [開発指針の「残す文書」](../docs/development-guideline.md#残す文書) にある。
一式が持つのは今の姿と理由だけで、Issue ごとの経緯は Git の履歴と Issue に残る。

| 進め方 | 写して消すもの |
| --- | --- |
| `ndf run` | 工程「文書」が一式を書き直す。下書きは読まず消さないので、下書きのある Issue は PR のうちに `/ndf:plan-to-spec` で写して消す（工程「文書」に任せる直しは [#5763](https://github.com/devbasex/ai-plugins/issues/5763)） |
| 11 系の工程 | 工程「確定仕様化」が `/ndf:plan-to-spec` を呼ぶ |

`/ndf:plan-to-spec` は最後に `ndf records spec finalize` で下書きを消し、用語集の語の確定前の出所（`pending_source`）を写し先の文書へ付け替える。

**すべての番号の Issue が閉じたディレクトリは、残しておかない。** 取りやめた Issue の文書も同じである。
開いた Issue が 1 つでも含まれるディレクトリは、作業中として扱う。残りは `ndf records issues check` が出す
（週 1 回のワークフロー [issues-stale.yml](../.github/workflows/issues-stale.yml) と、工程「作業場所の用意」が打つ）。
見つかったものは、追跡している文書なら `git rm` の PR で消す。追跡していない文書の片付けは `worktree` Skill の
[閉じた Issue の文書の片付け](../plugins/ndf/skills/worktree/references/issue-docs.md)にある。

## いま開いている課題を見る

**課題の一覧はここに置かない。** 開閉は GitHub 側で起き、書き写した一覧はその事実を
受け取らないため、書いた時点から古くなる。

```bash
gh issue list --limit 100                     # 開いている課題
gh issue list --milestone "<まとまりの名前>"   # まとまりごと
```

**このディレクトリにあるのは、着手した課題の計画と調査だけである。**

```bash
ls -d issues/[0-9]*/   # 進行中の Issue のディレクトリ
```

要求の工程が `issues/<番号>/requirements.md` を作り、設計・詳細設計・計画の工程が同じディレクトリへ文書を足す。
着手していない課題のディレクトリは作らない。

並行して進める複数の課題は、**進行側が 1 つの実行計画にまとめる**。置き場所は
`issues/execution-plan-<キー>.md`（キーはマイルストーンの先頭の 2 桁の連番、または
`issue-<最小の課題番号>`）で、束ごとの依存・触るファイルと節・起動してよい本数を持つ。

**実行計画はコミットしない。** 見直しのたびに Pull Request を通すと、計画の更新がマージを待つ。
すべてマージされたら、測定を書き足した全文を最後にマージした Pull Request へコメントとして投稿し、
ファイルを消す。形と手順は `issue-plan-strategy` の `references/execution-plan.md` が持つ。

## Issue の番号を持たない文書の名前

内容を表す英小文字とハイフンの名前を付ける。1 ファイルに収まらない規模のときだけディレクトリにして、
`01-` から始まる連番のファイルへ分ける。ディレクトリの名前は番号の形にしない。
