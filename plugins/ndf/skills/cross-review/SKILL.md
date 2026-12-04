---
name: cross-review
description: "Review a PR with codex and kiro as read-only reviewers while claude fixes, looping rounds until no unresolved finding remains. Use when a converging multi-AI review is wanted（クロスレビュー・両AIレビュー・収束レビュー）."
argument-hint: "--pr N --base BRANCH [--state-dir DIR] [--worktree DIR] [--branch NAME] [--purpose P] [--reviewer RUNTIME]... [--max-rounds N] [--gate-rejections N] [--round-pool NAME] [--findings FILE]"
allowed-tools:
  - Bash
  - Read
  - Edit
  - Write
  - Glob
  - Grep
---

# クロスレビュー収束ループ

PR を**読むだけの相手役（既定は codex と kiro）**にレビューさせ、**修正担当（claude）**が指摘を直すか理由を添えて見送る。
ラウンドを回すのは `ndf cross-review run` で、メインは打って結果を読むだけである。**ラウンドの数は PR を通して上限がある**（下の「ラウンドと終わり方」）。

相手役の既定は、ランタイムの表（`contracts/domains/runtimes.json`）の既定の席のうち読むだけの起動（`review_args`）を持つ者から
修正担当を除いた並びで、選び方は `ndf.core.converge.participants` が cross-refactoring と 1 つだけ持つ。`--reviewer` で名指しすると
その並びで回し、表に無い名前や読むだけの起動を持たない名前は `invalid` で止まる。メインディレクトリの `.ndf/runtimes.json` の
`allowed` があれば、相手役はその中から選び、外の名前を名指せば `invalid` で止まる。修正担当（claude）が `allowed` に無ければ、どの担当も起動する前に `precondition` で止まる。

**1 ラウンドは 2 つの席で読む。席が空けば、修正担当とは別のプロセスで動く claude の読むだけの起動（席の名前 `claude`・`claude-2`）で埋める。**
席の claude は会話を残さず、`Read`・`Grep`・`Glob` だけを許され、読めるのはレビューする worktree と、その実行の資料のディレクトリだけである。

| 席が空く場面 | 扱い |
| --- | --- |
| 相手役が 2 者とも読めた | 埋めない（claude を相手役として起動しない） |
| `--reviewer` が無く、`allowed` の中の相手役が 2 に満たない | 起動の前に足りない席を埋める（`allowed` が claude と codex なら codex と claude、claude だけなら `claude` と `claude-2`） |
| 始める前の確かめ（学習に使わない設定か）で相手役が断られた | 断られた相手役を起動せず、その席を埋める（1 者でも 2 者でも） |
| 少なくとも 1 席が結果を返し、起動し直した後も結果の無い席がどれも claude 以外である | 同じラウンドで結果の無い席を claude で埋め、`--base` からの全差分を読ませる。以後のラウンドも埋めた claude が座り、欠けた相手役を起動しない |
| `--reviewer` で 1 者だけを名指した | どの場面でも埋めない（1 者で回る） |

埋めた席は、状態ファイルのラウンドの記録（`filled`）・結果 JSON の `warnings`・記録のコメントのラウンドの表の「相手役」の列に残る。
**claude の席は起動し直さない。** 結果を返さなかった席の数と種類で、止まり方が次のように決まる。

- どの席も結果を返さなければ、結果 JSON は `status: stopped`・`cause.kind: precondition` になる。席ごとの理由と対処は `cause.detail` に出る
- 一部の席が結果を返し、結果の無い席に claude の席が含まれれば、そのラウンドを `incomplete_reviewers` と判定する。結果 JSON は `status: stopped`・`cause.kind: work_stopped` になる。読めなかった相手役とその理由・対処は `warnings` に出る
- 席の claude が、リクエストで渡した差分のファイルの読み取りを拒否された場合（出力の `permission_denials`）は、`{"findings": []}` で終わっても結果を返さなかった席と数える
- 読み取りを拒否された席の対処は、ログインの確認ではない。claude が理由に示された差分のファイルを読める設定かを確かめる。`warnings` と `cause.detail` にも、この対処が出る

席の claude の起動は claude 2.1.316 以上を要する
（`--restricted` の読み取りの境界のため。古いかバージョンを確かめられなければ、その席だけが起動されずに結果の無い席になる）。

相手役は指摘の基準（利用者の経路の誤動作・秘密や戻せない操作・`.ndf/review.json` の重点・設計の食い違い・プロジェクト MVV に反する変更）に当たる指摘だけを
重要度つきで書き、`minor`・`nit` の指摘は収束を止めず修正担当へ渡らない。新しく出たか再発した `critical`・`major` の指摘のうち対象になるものは、
読むだけの claude（判定役）が実際に起きるかを確かめ、成り立たないと確認できた指摘を `minor` へ下げる。MVV に反する指摘（必ず人の承認が要る操作に当たるものを含む）、
秘密に触れる指摘などは下げない（条件は docs/01 の「重要度が決まる 2 段階」）。相手役へは PR に既にあるコメントも渡し、
同じ論点を出し直させない。基準と重要度の扱いは [docs/01](docs/01-state-and-review.md) の「指摘の基準」にある。

**実装の PR は、2 ラウンド目以降、原則として前のラウンドからの差分を確認する。** 差分からは、マージ先をマージして入った変更を行の
単位で差し引く。前の差分を読んでいない相手役がいる場合などは、全差分を渡す（[docs/01](docs/01-state-and-review.md) の「範囲」）。

## ラウンドと終わり方

ラウンドは起動ごとではなく PR を通して数える。状態は PR ごとの保存先にあり、再開しても掛け直しても数は戻らない。

| ラウンドの種類 | PR を通した上限 | 回すとき |
| --- | --- | --- |
| 通常ラウンド | `--max-rounds`。省くと設定の `design_rounds`（設計の PR）・`code_rounds`（ほか）、設定が無ければ既定（設計の PR は 5、ほかは 10） | 最初の起動から番号の順に回す。途中で止まった後の再開では残りを回す |
| 延長ラウンド | 予備延長枠。基本の上限は設定の `extension_rounds`（省略時は 15）。実際に使う区分が既定の区分の場合だけ、渡した承認ゲートの変更要求の回数（`--gate-rejections`）と記録済みの回数の大きい方を足す。判定待ちのラウンドを再開するときは、`--round-pool` の有無によらず、その記録の区分を使う | 終わった後の掛け直し（1 つ）・変更要求の後の掛け直し・通常ラウンドの残りが無い再開・最後のラウンドで critical を直した後 |

**3 つの上限はプロジェクトの設定で変えられる。** 元の clone の `.ndf/review.json` の `limits` に、`design_rounds`（設計の PR の通常ラウンド）・`code_rounds`（ほかの通常ラウンド）・`extension_rounds`（予備延長枠の基本の大きさ）を 1 以上の整数で書く。どれも省けて、省いたキーは既定を使う。`--max-rounds` を渡せば、通常ラウンドだけ設定より引数を使う（延長ラウンドは引数の有無によらず設定の値）。正しくない値はレビューを始める前に `invalid` で止まり、既定へ黙って置き換えない。既定は、過去のレビューの記録の集計では規則が値を決められなかったため、止まりを防ぐ多めの初期値にした。これまでの上限に戻すには、既存の `.ndf/review.json` の `limits` の `design_rounds`・`code_rounds`・`extension_rounds` の 3 項目だけを次の値に変える。ほかの項目（`focus` や `limits` のほかのキーなど）は残す。ファイルが無ければ、`version` を付けた次の形で新しく作る。

```json
{"version": 1, "limits": {"design_rounds": 3, "code_rounds": 4, "extension_rounds": 2}}
```

`.ndf` か `review.json` がシンボリックリンクなら、PR が書き換えられるため `limits` を読まず、既定を使う。

1 ラウンドは「レビュー → 修正 → 関連するテスト」である。テストは `run` が差分から機械で選んで手元で実行する。関連する
テストが失敗するか、実行の途中で止まれば、収束にも責了にもしない。

**収束や責了は、テストが通ったことを意味しない。** 手元で実行する手段が無いテストと、実行を許可しない PR（フォークなど）の
テストは、実行せずに終える。このテストは CI の結果（`gh pr checks <PR>`）で確かめる。

主な終わり方は次のとおりである（決め方は [docs/01](docs/01-state-and-review.md) の「判定」と
[docs/03](docs/03-rounds-and-tests.md)）。表の「テストの失敗も中断も無い」には、テストを実行しなかった場合と、対応するテストが
無い場合を含む。

| 終わり方 | いつ |
| --- | --- |
| 収束（`converged`） | 直すものが無く、テストの失敗も中断も無い |
| 責了（`signed_off`） | 最後のラウンドで critical の無い修正が入り、修正担当が直した差分の自己レビューを残し、テストの失敗も中断も無い。相手役のラウンドは足さず、レビュー済みと同じに扱う |
| 上限（`max_rounds`） | 予備延長枠の残らない最後のラウンドで critical が残る（修正担当を起動せずに人へ戻す） |
| テストの失敗（`test_failed`） | 修正担当に 2 回直させても、関連するテストが失敗する |

実装の PR の 2 ラウンド目以降は、`major` を修正するか記録に残すかを線引きする。修正して次のラウンドへ進むのは、`critical`・
そのラウンドで変えた行への `major`・秘密や認証認可などの保護の対象の `major` などである。ほかの `major` は直さずに残し、起票して
よい種類なら GitHub の Issue にし、ほかは記録のコメントに残す。設計の PR は線引きしない（[docs/01](docs/01-state-and-review.md) の「残す指摘の線引き」）。

**マージ先のブランチに承認済みのプロジェクト MVV があれば、`run` は MVV も確かめる。** 無いリポジトリでは何も変わらない。

| 見つけたもの | 扱い |
| --- | --- |
| Mission・Vision・Value に反する指摘（基準 5） | `major` 以上として扱い、修正担当へ渡す。修正担当は直すか、反しない理由を書いて見送る。実装の PR の 2 ラウンド目以降の `major` は、上の線引きに従い、修正担当へ渡さずに記録に残すことがある |
| 必ず人の承認が要る操作（MVV の `P<番号>`・共通原則の `C<番号>`）に当たる指摘（基準 5） | `major` 以上として扱い、線引きによらず修正担当へ渡す。修正担当は、承認が要る変更を取り除いて直すか、理由を添えて見送る。見送りは、修正担当が書いた区分によらず「利用者の判断が要る」（`needs_user`）として MVV の記録に残す。修正担当の判断だけで人の承認を省かないためである。設計 PR の見送りは、その PR の設計承認ゲートの保留になり、ゲートを自動で省かずに人へ問う。実装 PR の変更は、リリース承認ゲートで人が確認する。リリース承認ゲートは MVV 判定で省かれないが、今は見送りの保留を読まないので、承認資料に見送りは載らない |
| PR が足した MVV の根拠の行の誤り（違うバージョン・実在しない項目・読み取れない形） | 相手役ではなく NDF が見つけ、修正担当へ渡す。見送れず、直るまで残る。cross-review の指示と結果では「根拠の記述」と呼ぶ |

修正担当へ渡した反する指摘か根拠の行の誤りが未解決のまま終わるか、根拠の行を最後のコミットで確かめられなければ、`mvv_unresolved` で
止まる。線引きで記録に残した指摘は、この停止の条件に数えない。

/goal の引数として、または development-workflow の工程として呼ばれた場合は、`status: ok` になるまで同じコマンドを打ち直す。
次のときは打ち直さずに異常終了とする。

- `work_stopped`・`test_failed`・`deps_missing`・`mvv_unresolved`・`mvv_record_failed`・`precondition`・`invalid` で止まった
- `incomplete` で、予備延長枠を使い切り（欠けの種類 `no_extension_round`）、未解決の指摘か `critical` が残る。未解決が 0 件・`critical` が無く CI が通るなら、呼び出した AI が読まれていない差分を読んで責了とし、人へ戻さない（[docs/03](docs/03-rounds-and-tests.md) の「延長ラウンド」）

詳細は `docs/` 配下に分割している。収束ループは `ndf cross-review run` が回す:

- [docs/01-state-and-review.md](docs/01-state-and-review.md) — `run` の始め・状態の保存先・1 ラウンド・範囲・判定・状態ファイル・部分の命令
- [docs/02-fix-and-rotation.md](docs/02-fix-and-rotation.md) — 修正・送る・責了・終わり方・PR の巻き直し
- [docs/03-rounds-and-tests.md](docs/03-rounds-and-tests.md) — ラウンドの数え方・最後のラウンドと責了・関連するテスト・CI の失敗・ラウンドを足す
- `ndf cross-review run` — 収束ループの駆動（相手役の起動・指摘のジャーナル・修正担当の起動・push・記録）。下位の命令と引数は [commands.md](../../docs/contracts/commands.md) の `ndf cross-review`
- **PR に残る記録**（#3939）: `run` は終わるときに、指摘を PR のインラインのスレッドにする（行の分かる指摘はコミットごとに 1 つのレビューへまとめる。#4016）。この実行で直した・見送った指摘は、閉じた理由（修正のコミット・見送った理由）を最初のコメントへ入れて返信を省き、resolve する。前の実行のスレッドを持つ指摘が閉じたときだけ、そのスレッドへ理由を返信して resolve する。未解決の指摘のスレッドは開いたまま残し、別の保存先で始めた次の実行が未解決の指摘として引き継ぐ。あわせて、ラウンドと修正の記録・指摘ごとの終わり方を 1 つのコメントに書く（次の起動は同じコメントを書き換える）。書けなければ終わり方は変えず `warnings` に残すので、`ndf cross-review report --pr <N>` で書き足す。状態の保存先は PR が閉じた後に消えるため、PR の記録が後から読める記録になる

## 設計方針

長丁場のため、メインの文脈の消費を最小にする。修正の担い手・送る担い手・再開・終わり方の方針は
[references/design-principles.md](references/design-principles.md) にある。

## 引数

`ndf cross-review run` の引数である（`ndf cross-review run --help`）。

| 引数 | 意味 | 既定 |
| --- | --- | --- |
| `--pr N` | 対象 PR（巻き直した後は元の番号でも今の番号でもよい） | 必須 |
| `--state-dir DIR` | 状態ファイル・相手役の出力・要約を置く保存先を指定する。ふだんは省く。渡すなら、レビューする worktree の外に置き（中なら `precondition`）、再開と掛け直しでも同じ値を渡す | メインディレクトリの `.ndf/cross-review/<所有者>/<リポジトリ>/pr-<元の番号>/` |
| `--base BRANCH` | 差分の起点（`--base...HEAD`） | 必須 |
| `--worktree DIR` / `--branch NAME` | レビューする worktree と head ブランチ | 打った場所とその現在のブランチ |
| `--purpose P` | PR の目的。設計のプランのテンプレートの purpose（`ndf loop review-args --purpose design` が組む値）なら、変わったセクションを必ず詳細レビューへ通す | `cross-review` |
| `--reviewer RUNTIME` | 相手役（繰り返して複数。同じ名前の重なりは 1 者に数え、1 者だけなら席を埋めない） | 既定の席（codex・kiro。`allowed` で足りなければ claude で埋める） |
| `--max-rounds N` | PR を通した通常ラウンドの上限。設定の `design_rounds`・`code_rounds` より優先する | 設定の値。設定が無ければ、設計の PR（`--purpose design`）は `5`、ほかは `10` |
| `--gate-rejections N` | その PR の承認ゲートの変更要求の回数。実際に使う区分が既定の区分の場合だけ予備延長枠に足す（「ラウンドと終わり方」の表の延長ラウンドの行）。渡した値と記録の大きいほうを使うので、後で省いても減らない | `0` |
| `--round-pool NAME` | ラウンドを数える区分の名前（半角英数字・`.`・`-`・`_` の 1〜64 文字）。通常ラウンドと延長ラウンドをこの区分だけで数える。`ndf progress` が既定のコマンドでレビューを起動するときは、工程の進行が渡す。`workflow.launch.review` で指定したコマンドには足さない | 省くと、区分名が記録されていないラウンドだけを数える。判定待ちのラウンドは、記録されている区分で再開する |
| `--findings FILE` | 組み直しが残した足すべき内容（組み直しの結果 JSON のファイル。`items` に文字列か `{"id", "text"}`）。指摘と同じく直したか見送ったかで終わらせる | なし |

例:

```
ndf cross-review run --pr 123 --base <ベースブランチ>
ndf cross-review run --pr 123 --base <ベースブランチ> --reviewer codex --max-rounds 5
ndf cross-review run --pr 123 --base <ベースブランチ> --gate-rejections 1   # 承認ゲートで 1 回変更を求められた後の掛け直し
```

## 前提

- `gh` CLI と git が origin へ送れる。相手役の CLI（既定は codex と kiro）と修正担当の claude がログイン済みで、PATH にある
- `--worktree`（省けば打った場所）が git に登録された worktree で、PR の head ブランチを持つ。リポジトリのメインディレクトリ
  そのものは渡さない（同期が PR の `.ndf/` の設定で書き換えるため、実行者の設定を読む場所にならない。`run` は precondition で止まる）
- ユーザー名前空間を作れない環境（`unshare -Ur true` が通らない）では、codex は自身のサンドボックスを使えない。`run` が codex を
  サンドボックスを外して（`--dangerously-bypass-approvals-and-sandbox`）起動するのは、起動の設定（`.ndf/launch.json` の
  `permissions.unsandboxed`）で codex を承認したときだけである。承認が無ければ、どの担当も起動せずに `precondition` で止まる。
  外で隔離されたコンテナの中であることを確かめてから `/ndf:launch-config` で承認する。承認は起動の直前にも照らし直し、
  待っている間に取り消すとその担当は起動しない。kiro は承認の有無に関わらず読むだけの指定（`--trust-tools=fs_read`）で起動する

**テストは `run` が打つ。メインと修正担当は打たない。** `run` は差分に関連するテストを、`.ndf/project.json` の `test.suites` の
`scope_command` で手元で実行する（`test.ci.only` が真でも実行し、suite の全体は実行しない。条件は
[docs/03](docs/03-rounds-and-tests.md) の「関連するテスト」）。修正担当への指示には、テストを打たないこと（静的解析は打ってよい）を
いつも載せる。全体テストの合否は PR の CI の結果（`gh pr checks <PR>`）で読む。

## 全体フロー

1 ラウンドは「範囲を決める → CI の失敗を読む → 相手役を並べて起動する → 指摘をジャーナルへ入れる → 判定」と進み、修正が要れば
修正担当を起動して修正のコミットを送り、関連するテストを実行する。終わり方が決まらなければ次のラウンドへ進む。前々ラウンドの指摘が
戻れば `oscillating` で終わる（[docs/01](docs/01-state-and-review.md)・[docs/02](docs/02-fix-and-rotation.md)）。

## 実行

**対象のリポジトリの中（worktree）で**、次の 1 行を打ち、最後の行の結果 JSON の `status` と終了コードを見る。
`run` はリポジトリを作業ディレクトリ（または `--worktree`）から求めるため、**Skill のディレクトリへ `cd` しない**。

待ちはコマンドの中で行う（1 ラウンドで 20 分を超えうる）。Claude Code では Bash の `run_in_background` で起動し、完了通知を
1 回受ける。NDF のコマンドは 1 回の呼び出しに 1 つだけ打つ（`&&`・`;`・パイプ・ループでつなぐと hook が止める）。

```bash
ndf cross-review run --pr <PR> --base <マージ先のブランチ> [--worktree <W>] [--branch <B>] [--purpose <P>] \
  [--reviewer <R>]... [--max-rounds N] [--gate-rejections N] [--findings <F>] [--state-dir <D>]
```

待ち方の規約は [waiting.md](../development-workflow/references/waiting.md)、待ちから戻った後に同じ応答で次の手順へ
進む規則は [agent-layers.md](../development-workflow/references/agent-layers.md) の supervisor の規則にある。
結果の形と終了コードは [exit-codes.md](../../docs/contracts/exit-codes.md) と結果のコントラクト
（[result.schema.json](../../contracts/schemas/result.schema.json)）にある。

| 結果（`status`・`cause.kind`） | 止まった地点 | すること |
| --- | --- | --- |
| `ok` | 終わり方に欠けが無い（収束・責了、または上限・振動・誤りで終わったが欠け 0 件。理由は `decisions`） | `items`・`metrics`・`decisions`・`outputs` を「作業完了報告」へ写す |
| `stopped`・`incomplete` | 未解決の指摘・扱わなかった足すべき内容・理由の無い見送りが残る（`gaps`） | `gaps` を報告する。続けるなら同じコマンドを打ち直す（延長ラウンドが 1 つ回る） |
| `stopped`・`incomplete`（`gaps` に `no_extension_round`） | 延長ラウンドが要るのに予備延長枠が残らない。相手役も修正担当も起動していない | 打ち直さない。未解決が 0 件・`critical` が無く CI が通るなら、読まれていない差分（最後の修正と後のコミット）を呼び出した AI が読み、責了として次へ進む（レーンでは `ndf lanes decided` で記録し、利用者へ問わない）。未解決か `critical` が残れば人へ戻す。既定の区分で承認ゲートの変更要求の後なら `--gate-rejections` を渡して打ち直す。名前付きの区分には足せない。上限を上げて続けるには、元の clone の `.ndf/review.json` の `limits.extension_rounds` を、欠けの名前 `extension_rounds>=<要る値>` の値以上にする。`unreviewed_fix`（名前 `last_round`）の欠けは、最後のラウンドの修正を相手役がまだ読んでいないことを示す |
| `stopped`・`test_failed` | 修正担当に直させても関連するテストが失敗する（コマンドは `items` の `kind: test`） | 直すものを人へ戻す。直してコミットし、head ブランチへ push してから、同じコマンドを打ち直す（`run` は人が足したコミットを送らないことがある） |
| `stopped`・`wait_timeout` / `infra_wait` | テストのスロットの空きを待ちきれない・メモリの見張りがテストを止めた | 同じ HEAD で打ち直すと、そのラウンドテストから続く |
| `stopped`・`deps_missing` | テストのコマンドを起動できない（実行ファイルが無い・終了コード 126 か 127） | 依存を用意して打ち直す。手元で実行できないリポジトリは、マージ先の設定から `scope_command` を外す |
| `stopped`・`mvv_unresolved` | 上限のラウンドまで回しても、MVV に反する指摘か根拠の行の誤りが残った・根拠の行を最後のコミットで確かめられなかった（欠けは `outputs.gaps`。理由は `warnings`） | 次の工程へ進まない。残った指摘と反する項目を報告して人へ戻す。PR を直した後に同じコマンドを打ち直す |
| `stopped`・`work_stopped` | 1 ラウンドも終えずに誤りで終わった・最後のラウンドが責了の条件をそろえずに誤りで終わった・前の起動の修正を送れない・一部の席が結果を返さなかった（`incomplete_reviewers`。claude の席が結果を返さない・埋めた claude も結果を返さない。席ごとの直し方は `warnings`） | `summary` と `warnings` を報告して止まる |
| `stopped`・`mvv_record_failed` | 承認ゲートの判定に要るレビューの記録の行（`deferred`）を書けなかった。記録が無いと、人の承認が必要な PR でも設計承認ゲートを自動で省くおそれがあるため、どの終わり方より優先してレビューを停止する（本来の終わり方は `summary`、注意は `warnings`、原因は状態ファイルの `mvv_record_error`） | 記録の保存先を直して同じコマンドを打ち直す |
| `stopped`・`precondition` / `invalid` | worktree が登録されていない・同期で衝突した・相手役の名指しの誤り・`.ndf/runtimes.json` の外の相手役・`.ndf/review.json` が `version: 1` でない・マージ先のブランチの MVV を読めない（本文が承認の記録と合わないときも同じ）・席が誰も差分を読めなかった（未ログイン・起動やサンドボックスの失敗。席ごとの直し方は `cause.detail`）・始める前の確かめで修正担当か、1 者だけ名指した相手役が断られた・1 者だけ名指した相手役が読めなかった | `summary` を報告して止まる。原因を取り除いて打ち直す |

**修正はメインで書かない。** 修正担当（claude）は `run` が起動し、送るのも `run` が行う（[docs/02](docs/02-fix-and-rotation.md)）。

再開は同じコマンドを打ち直すだけである。進みは PR の状態の保存先にあり、前の起動が残した修正の結果ファイルが
あればそれを読み込んでから続ける。**終わったレビューにもう一度回すときも、同じコマンドを打ち直すだけである。** 状態ファイルを
開かない・`mv` しない・書き換えない。掛け直しで回るのは延長ラウンド 1 つである（critical が残れば予備延長枠の内で続く）。
最後のラウンドが収束か責了で、HEAD も条件も変わっていなければ、相手役を起動せずに前回の結果を返す
（[docs/03](docs/03-rounds-and-tests.md) の「ラウンドを足す」）。同じ PR の `run` は同時に 1 つで、後から打った方は状態のロックを待つ。

## プランから打つとき

実装と設計のプランのテンプレートは `--state-dir` を渡さず、レビューの前後を次の順で流す。レビューの後にコミットが入ると延長ラウンドを
使うため、その経路をレビューの前へ寄せている。

| 順 | ステップ | 備考 |
| ---: | --- | --- |
| 1 | マージ先のマージ（先へ進んでいれば）→ push → PR | 実装のプランはその後に衝突を確かめる |
| 2 | レビューの前の CI の待ち | 失敗はレビューの前に直して push し、待ち直す |
| 3 | レビュー | `--round-pool <工程の id>.g<世代>.r<戻し回数>` を足す。変更要求・開き直し・読み手役の戻しで入り直すたびに名前が変わり、新しい区分は通常ラウンドから数える。`--gate-rejections` は渡さない。差し替えたレビューの起動には足さない |
| 4 | push → CI の待ち | CI の修正などで HEAD が変われば、実装のプランは 3 へ戻る（掛け直し＝延長ラウンド） |

実装のプランは、3 が `incomplete` なら未解決のフラグを置いて CI まで進めてから止まる。フラグは 3 が成功したときに消える。
差分だけをレビューする別のステップは無い。

## 作業完了報告（必須）

`run` の結果（`status: ok`、または欠けを残して終わった `status: stopped`）と、状態ファイル（`ndf cross-review state-file` が返すパス）の
ラウンドの記録を材料に、次を報告する。

- **終わり方**（`summary` と `decisions`）・**ラウンド数**（`metrics.rounds`。今回の起動の分）・**指摘の数**（`metrics.findings`）
- **各ラウンドの表**（round・種類（通常か延長）・head・範囲・判定・テスト・修正のコミットと送れたか。状態ファイルの `rounds[]`）
- **責了**（`outputs.signed_off`。責了で終えたときの、責了としたコミットとテストのコマンドと成否。相手役が読んでいないコミットであることを書く）
- **指摘ごとの終わり方**（`items` の `id` と `outcome`。見送りは理由を状態ファイルの `findings[]` から写す）
- **直さずに残した指摘**（`items` の `disposition` と `url`。`issue` は起票した Issue、`comment` は記録のコメント）と、起票できなかった理由（`warnings`）
- **MVV**（`outputs.mvv`。承認済みの MVV があるときだけ）: 確かめた MVV の `version`、`findings` と `citations` の終わり方、`disputed`
  （修正担当が反しないとして見送った指摘）の理由。キーは [docs/02](docs/02-fix-and-rotation.md) の「終わり方」にある
- **欠け**（`gaps`。`mvv_unresolved` では `outputs.gaps`）と**注意**（`warnings`。回答しなかった相手役・修正担当が結果を書かなかった・送れなかった）
- **最終 PR URL** と **記録のコメントの URL**（`items` の `kind: comment`）
- **検証**: 関連するテストの結果（`outputs.tests`。手元で実行しなかったファイル `unrunnable` を含む）と、CI のチェックの名前と結論（`gh pr checks <PR>`）

## 関連

- `/ndf:pr-review` — 単発レビュー
- `/ndf:fix` — 指摘の振り分けと修正
- `/ndf:external-ai` — codex / agy / kiro の CLI 呼び出し手順
- `/ndf:out-of-scope` — 範囲外と判断した指摘の起票
