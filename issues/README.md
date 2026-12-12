# issues/ の構成

作業中の要求仕様書・設計書・実装計画・調査を置く。**Issue の文書は Issue ごとのディレクトリにまとめ**、
完了したものは確定仕様へ移してから消す（下の「完了した課題の扱い」）。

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
確定した仕様は [docs/specifications/](../docs/specifications/) を、リリース済みの変更点は [GitHub Releases の一覧](https://github.com/devbasex/ai-plugins/releases) を参照する。

## 完了した課題の扱い

**完了した課題の文書は、確定仕様（[docs/specifications/](../docs/specifications/)）へ移した後に
`ndf records spec finalize` で消す。** 文書を消すと、それを `pending_source` に持っていた用語集の語の
出所が確定仕様へ移る。消す前の版は git の履歴に残る。

```bash
ndf records spec finalize --spec docs/specifications/<確定仕様>.md --remove issues/<番号>/<消す文書>.md
```

`finalize` は、消した後に Issue のディレクトリが空になれば、そのディレクトリも消す（追跡していないファイルが残れば残す）。
`--spec` と `--remove` は 1 つのパスに 1 つずつ繰り返す。`finalize` は消す文書を未コミットの編集ごと
作業ツリーから消し、用語集の正本（`docs/glossary/glossary.json`）と生成 Markdown（`docs/glossary.md` と
`docs/glossary/` の下）を作り直して上書きする。消した文書を git の履歴から戻せるのは、`HEAD` までにコミットした版だけである。
打つ前に次の 2 つを確かめる。どちらかが通らなければ、消す文書と用語集の変更をコミットしてから、2 つとも確かめ直す。
2 で `!!` の行（`.gitignore`・`.git/info/exclude`・グローバルの除外設定に一致する無視されたファイル）が
出たら、コミットでは残せないため、作業ツリーの外へ退避してから確かめ直す。2 の対象は `finalize` が消す・
上書きするパスだけなので、`docs/glossary/` の下の `.DS_Store` やエディターの `.swp` は出ず、退避しなくてよい。

```bash
# 1. 消す文書ごとに、HEAD に版があること（終了コードが 0。ステージしただけ・未追跡なら 0 以外）
git cat-file -e "HEAD:issues/<番号>/<消す文書>.md"
# 2. 消す文書と用語集の書き換え先（SSOT と生成 Markdown）に、未コミット・未追跡・無視された変更が無いこと（出力が空であること）
git status --short --untracked-files=all --ignored=matching -- issues/<番号>/<消す文書>.md docs/glossary.md docs/glossary/glossary.json 'docs/glossary/*.md'
```

## 閉じた Issue の文書の扱い

**名前のすべての番号の Issue が閉じたディレクトリは、残しておかない。** 取りやめた Issue の文書も同じである。
開いた Issue が 1 つでも含まれるディレクトリは、作業中として扱う。

```bash
ndf records issues check     # 閉じた Issue の文書と旧い形の残りを出す。何も書き換えない
```

`check` は、週 1 回のワークフロー [issues-stale.yml](../.github/workflows/issues-stale.yml) と、工程「作業場所の用意」が打つ。
GitHub から開閉を読めなければ、読めなかったことを知らせて `stopped` を返す（文書が残っていないとは言わない）。

見つかった文書は、中身の行き先（確定仕様か Issue・PR）をファイルごとに確かめてから片付ける。追跡している文書は
`git rm` か `finalize` で消し、PR の差分で人が見る。追跡していない文書は、人の承認を得てから `ndf records issues cleanup` で
退避し、スプリントを完了か中止にしたときに NDF が完全に削除する。手順は `worktree` Skill の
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
