元の Issue: https://github.com/devbasex/ai-plugins/issues/4882

## 何が起きたか

これまで、変更点はリポジトリの `CHANGELOG.md`（バージョンごとの変更点を書き足していくファイル）にためてきた。2026-11-30 の時点で、このファイルは 4,000 行を超えていた。このリポジトリの開発の依頼者は、同じ日に「CHANGELOG をファイルとして持つことを廃止する」と決めた（以下、この文書の「利用者」は NDF のプラグインを使う人を指す）。理由は、AI エージェントが開発を進める速さでは行数が膨大になり、保守が難しくなったことだった。

同じ理由で、これまで行ってきた文書のリンクの追跡と修正もやめる方針で、こちらは別の Issue で扱う（ https://github.com/devbasex/ai-plugins/issues/4883 ）。

2026-11-30 に `release/v11.0.56` の時点で測った値は次のとおりだった。

| 項目 | 値 |
| --- | --- |
| `CHANGELOG.md` の大きさ | 4,153 行・428,215 バイト（バージョンのセクション 240 個。最古は ndf 10.0.0、2026-09-03） |
| 直近 1 週間の増え方 | +706 行・+90,913 バイト。セクションが 42 個増えた |
| 直近 1 週間に CHANGELOG を変えたコミット | 98 件。うち 53 件は、AI が本文を組み直す `Docs:` のコミット |
| 直近 30 日の増え方 | +2,026 行 |

同じ問題は 2026-09 にも報告され、そのときは「1 ファイル 500 行まで」という文書の行数の上限の対象外にして閉じた（ https://github.com/devbasex/ai-plugins/issues/399 ）。

## 種類

機能追加（これまでの振る舞いは約束どおりで、この変更は約束そのものを変える。CHANGELOG の機能の削除を含み、製品 NDF の振る舞いと、このリポジトリの運用の両方を変える）

## 今の姿

利用者は、新しいバージョンで何が変わったかと、移るときに自分で行う操作（移行の手順）を知る必要がある。これまで、それは次の流れで届いていた。

1. 実装の PR の本文に、`## 利用者向けの変化`・`## 移行の手順`・`## 置き換える箇条`（前の PR の説明を取り下げる指定）を書いていた
2. バージョンを上げる PR（版上げの PR）を NDF が組み立てるとき、`CHANGELOG.md` にはバージョンの見出しと、含む PR の題名だけを書いていた
3. AI が版上げの PR のブランチで、各 PR の本文から CHANGELOG のセクションを手で組み直してコミットしていた（手順は `release` の [release-steps.md の「CHANGELOG の本文」](https://github.com/devbasex/ai-plugins/blob/ndf--v11.0.58/plugins/ndf/skills/release/references/release-steps.md)）。写すコードは無かった
4. 本番ブランチへのマージの後、公開の処理が、CHANGELOG のそのセクションを GitHub Release（GitHub 上でバージョンごとに公開する説明ページ）の本文にしていた。セクションが無ければ、本文は `<名前> v<バージョン>` の 1 行にしていた

つまり、**これまで GitHub Release の本文の入手元は CHANGELOG のセクションだけだった。** CHANGELOG の無いリポジトリでは、Release の本文は 1 行だけになっていた。一方でこれまでの手順書は、プラグインを配るリポジトリが根に `CHANGELOG.md` を置くことを、設定では外せない必須の決まりとしていた（`release` の `references/form-package-plugin.md`）。つまり、コードはファイルが無くても動くのに、手順書の上ではファイルを無くせなかった。この食い違いも、この変更で無くす。また、版上げの PR の本文には承認資料が機械で組まれていたが、各 PR の「利用者向けの変化」の文は載らず、変わったファイルの件数だけが載っていた。

過去の変更点が GitHub Release にも残っているかを、2026-11-30（`ndf` 11.0.58）に突き合わせた。比べたのは、CHANGELOG の各バージョンのセクションと、`gh api repos/devbasex/ai-plugins/releases --paginate` で取得した Release の本文である。結果は次のとおりだった。

| CHANGELOG のバージョンのセクション 241 個の内訳 | 件数 |
| --- | --- |
| GitHub Release の本文が同じ | 194 |
| GitHub Release の本文が違う | 10（11.0.33・10.27.66・11.0.47・11.0.20 などには、CHANGELOG にだけある行があった。11.0.33 は公開の後に CHANGELOG へ書き足していた） |
| GitHub Release が無い | 37（10.x 系の `ndf` と他のプラグイン。うち 25 はタグがあった） |

このほかに、ndf 10.0.0 より前の変更点を移した `docs/changelog/before-ndf-v10.md`（488 行）があった。

### エンジニア向けの補足

2026-11-30 の時点で CHANGELOG を読む・書く・前提にしていた主な箇所は次のとおりだった（`git grep -i changelog`）。

| 領域 | 箇所 |
| --- | --- |
| 製品のコード | `plugins/ndf/src/ndf/domains/release/` の `assemble.py`・`changelog_decide.py`・`tagging.py`・`names_decide.py`（見出しの書式 `changelog_heading`）・`ndf_settings.py`（`.ndf/release.json` の `changelog`）、`checks/experimental.py` |
| コントラクト | `contracts/schemas/ndf-settings/` の `release.schema.json`・`project.schema.json`・`instructions.schema.json`（`released.source: changelog`）と Skill の側のコピー、`contracts/domains/ndf-files.json`・`pr-body.json`、`docs/contracts/ndf-settings.md` |
| Skill の手順書 | `release`（`SKILL.md`・`release-steps.md`・`form-package-plugin.md`・`instruction-files.md`）、`pr/SKILL.md`、`development-workflow` の `references/`（`production-merge.md`・`waiting.md`・`glossary.md`）、`document-style/SKILL.md`、`quality-gates/references/design-match.md` |
| CI と設定 | `.github/workflows/runtime-plugin-validate.yml`、`.ndf/instructions.json`、`.ndf/project.json` |
| このリポジトリのスクリプト | `scripts/lib/release_map.py`（セクションの `#番号` から PR とバージョンを対応づける）・`token-usage-snapshot.py`（リリースの手順として毎回動く）・`token-usage.py`・`measure/claude-p-usage.py`・`check-doc-line-limit.py`・`check-doc-staleness.py` |
| 文書 | `AGENTS.md`・`CLAUDE.md`・README（根・NDF・playwright-kit・MCP の 10 本）・`docs/versioning-and-distribution.md`・`docs/plugin-development-guide.md`・用語集・確定仕様 |
| テスト | `plugins/ndf/tests/domains/release/` と `scripts/tests/` の CHANGELOG を使うもの |

## 何を足すか・変えるか

| | これまで | この変更の後 |
| --- | --- | --- |
| 変更点を置くファイル | `CHANGELOG.md` に書き足していた | NDF はファイルに書かず、読まないようにする。このリポジトリからは無くす |
| 利用者向けの文を組む担当 | AI が各 PR の本文から手で組み直してコミットしていた | NDF が各 PR の本文から機械で組む |
| 承認する人が見る場所 | CHANGELOG の差分を見ていた | 版上げの PR の本文を見られるようにする |
| GitHub Release の本文の入手元 | CHANGELOG のセクションだった | 版上げの PR の本文に載せた変更点にする |
| 製品の設定 | `changelog`・`changelog_heading`・指示書の設定の `released.source: changelog` があった | これらの項目を無くす |

## 今の利用者への影響と互換

- NDF で `CHANGELOG.md` を持っているリポジトリでは、この変更の後、NDF が書き足さなくなる。すでにあるファイルは変えない。持ち続ける場合は、リリースの設定（`.ndf/release.json`）の `steps`（版上げの PR を組み立てるときに実行するコマンドの並び）に CHANGELOG を書く自分のコマンドを置き、`writes` に `CHANGELOG.md` を申告して書くことになる
- 無くす設定の項目が残っているリポジトリでは、この変更の後、`ndf settings migrate` で取り除く操作が必要になる
- この 2 つの操作は、実装の PR の「移行の手順」に載せる

## なぜ困るか

- これまで CHANGELOG は 1 週間で 700 行増え、だれも通して読めない大きさになっていた
- これまではバージョンを上げるたびに AI が本文を手で組み直しており、承認の前の作業と待ちが増えていた。組み直しの誤りも起きた（実装が入っていない変更が載った: https://github.com/devbasex/ai-plugins/issues/4766 ）
- これまでは並行する版上げの PR が同じファイルの先頭を変えていたので、衝突の原因になっていた

## 目的

- この変更の目的は、リリースのたびに膨らむ CHANGELOG のファイルを無くし、利用者向けの変化と移行の手順を GitHub Release で届けられるようにすることである
- あわせて、版上げのたびに AI が本文を手で組み直す作業を無くすことを目指す

## 対象範囲

含む:
- NDF（製品）が `CHANGELOG.md` を書くことと読むことをやめる
- 利用者向けの変化と移行の手順を、版上げの PR の本文と GitHub Release へ機械で組んで届ける
- CHANGELOG のための製品の設定・コントラクト・手順書・テストを、無くすか直す
- このリポジトリの `CHANGELOG.md` と `docs/changelog/before-ndf-v10.md` を消し、これを前提にしたスクリプト・CI・README・今の振る舞いを述べる文書を直す

含まない:
- 公開済みの GitHub Release とタグを作る・直す・消すこと（Release の無い 37 バージョンの穴埋めもしない）
- 日付のある記録の文書（`docs/archive/`・`docs/development-history/`・`docs/articles/`・`docs/presentations/`・`docs/metrics/`・`docs/ndf-12-survey/`・`issues/`）の書き換え
- リリースに含む PR の範囲の誤りを直すこと（ https://github.com/devbasex/ai-plugins/issues/4660 ・ https://github.com/devbasex/ai-plugins/issues/4279 ）
- 版上げの PR の手順の誤りのうち、CHANGELOG に関係しないもの（ https://github.com/devbasex/ai-plugins/issues/3795 ）
- 文書のリンクの追跡と修正をやめること（ https://github.com/devbasex/ai-plugins/issues/4883 ）

## 前提

- 前提 1: 削除の前の `CHANGELOG.md` の全文は git の履歴とタグ（`ndf--v11.0.58` など）に残るので、削除で失われる情報は無い
- 前提 2: NDF の普及の前なので、無くす設定の項目を読み続ける後方互換は持たない

## 受け入れ条件

「含む PR」は、承認資料に並ぶ、そのバージョンに入る PR のことである。「単位」は、バージョンを別々に上げる対象（このリポジトリではプラグイン）のことである。「変更点」は、利用者向けの変化の一覧と移行の手順の一覧を合わせたものを指す。

- [ ] 1. `CHANGELOG.md` があるリポジトリで版上げの PR を組み立てても `CHANGELOG.md` は変わらず、無いリポジトリでも作られない
- [ ] 2. 版上げの PR の本文に、単位ごとに、その単位の含む PR の「利用者向けの変化」の箇条が、末尾の `（#番号）` と字下げした子の箇条を保って、人や AI の編集なしで載る
- [ ] 3. 版上げの PR の本文に、単位ごとに、含む PR の「移行の手順」の箇条が `（#番号）` つきで載る。移行の手順が 0 件の単位には、その見出しが無い
- [ ] 4. 「利用者向けの変化」のセクションが無い PR と、中身が「無し」「なし」だけの PR は、変化の一覧で題名と番号の 1 行になる
- [ ] 5. 同じバージョンの後の PR が「置き換える箇条」で指した前の PR の箇条は変化の一覧に載らず、前の PR の移行の手順は載る
- [ ] 6. 含む PR の本文を取得できないときと、組んだ本文が GitHub の本文の長さの上限を超えるときは、箇条を落とした版上げの PR を作らず、失敗として理由を返す
- [ ] 7. 承認の前に含む PR の本文を直した後、版上げの PR を閉じずに、版上げの PR の本文の変更点を直した内容へ組み直せる
- [ ] 8. 公開の処理が作る GitHub Release の本文は、版上げの PR の本文に載ったその単位の変更点と同じ内容で、ほかの単位の箇条を含まない
- [ ] 9. 版上げの PR の本文を GitHub から取得できないとき、公開の処理は 1 行だけの Release を作らずに失敗し、打ち直すと本文のそろった Release ができる
- [ ] 10. NDF が組んだ変更点を持たない PR でバージョンが上がったとき（手でバージョンを上げた PR）は、今と同じく `<名前> v<バージョン>` の 1 行を本文にした Release ができる
- [ ] 11. すでにある GitHub Release は、公開の処理を打ち直しても本文が変わらない
- [ ] 12. GitHub Release を作らない設定（`release.github_release` が偽）のリポジトリでは Release を作らず、変更点は版上げの PR の本文に載る
- [ ] 13. 設定のスキーマは、`.ndf/release.json` の `changelog`、`.ndf/project.json` の `changelog_heading`、指示書の設定（`.ndf/instructions.json`）の `released.source: changelog` を受け付けない
- [ ] 14. 13 の項目が残る設定ファイルを読むコマンド（版上げの PR の組み立てと公開の処理。設定を読み込む関数 `ndf_settings.load` を通るもの）は、残っている項目の名前と `ndf settings migrate` の打ち方を示して止まる。`ndf settings migrate` はその項目を取り除く差分を示し、適用した後の設定はスキーマに合う
- [ ] 15. 手順書（`release`・`pr`・`development-workflow`・`quality-gates`・`document-style`）・コントラクト・用語集に、CHANGELOG を書く・読む・組み直す手順と約束が無い。`release` の手順は、これまで CHANGELOG のバージョンのセクションに載せたコマンドを対象のランタイムごとに実行して確かめていた（`release` の SKILL.md の「変更履歴のバージョンのセクション」）。この確かめを、版上げの PR の本文の「移行の手順」に載せたコマンドに対して行う
- [ ] 16. このリポジトリに `CHANGELOG.md` と `docs/changelog/before-ndf-v10.md` が無い
- [ ] 17. README（根・NDF・playwright-kit・MCP の各プラグイン）の、バージョンごとの変更点の案内は、GitHub Releases の一覧（ https://github.com/devbasex/ai-plugins/releases ）を指す
- [ ] 18. 「含まない」に挙げた記録の文書を除く追跡中のファイルに、`CHANGELOG.md` への Markdown のリンクが 0 件である
- [ ] 19. `AGENTS.md`・`CLAUDE.md`・`docs/versioning-and-distribution.md`・`docs/plugin-development-guide.md`・今の振る舞いを述べる確定仕様に、`CHANGELOG.md` を変更点の保存先とする記述が無い
- [ ] 20. 削除の後、トークン消費の記録の手順（`python3 scripts/token-usage-snapshot.py --released <バージョン>`）は終了コード 0 で終わり、CHANGELOG を読めないという注記を出さない
- [ ] 21. 公開済みの直近 10 バージョンについて、PR とバージョンの対応づけ（`scripts/lib/release_map.py`）の結果が削除の前と一致する
- [ ] 22. 全体テスト、`claude plugin validate .`、CI の検査が通る
- [ ] 23. この変更を含むリリースの GitHub Release の本文に、利用者向けの変化と移行の手順が載る

条件 10 と 11 は、2026-11-30 の時点の振る舞いを保つ条件である。公開の処理のコード（`domains/release/tagging.py`）を読み、本文が無ければ 1 行にすることと、同じタグの Release があれば作り直さないことを確かめた。同じ日に `pytest plugins/ndf/tests/domains/release/test_release_files.py -k publish` は 21 件通った（この 2 つの場合を直接確かめるテストがあるかは未確認）。

## 非機能の条件

| 大項目 | 条件 |
| --- | --- |
| 移行性 | 実装の PR の「移行の手順」に、無くす設定の項目を `ndf settings migrate` で取り除く操作と、CHANGELOG を持ち続けるリポジトリが行う操作が、プラグインの名前（ndf）を添えて載る |

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる。互換なし。設定の項目 `changelog`・`changelog_heading`・`released.source: changelog` を無くし、GitHub Release の本文の入手元を CHANGELOG から版上げの PR の本文へ変える |
| データ | CHANGELOG の全文はファイルとして無くなる。git の履歴とタグには残る。公開済みの Release は変えない |
| 既存の振る舞い | 版上げの組み立て・公開の処理・承認資料・指示書の設定と、このリポジトリのスクリプト・CI・文書が変わる |

## 用語

| 用語 | 意味 |
| --- | --- |
| 版上げの PR | バージョンを上げて本番ブランチへ入れ、リリースの承認を受ける Pull Request。これまでは CHANGELOG も書き換えていた |
| 承認資料 | 承認を求めるときに示す資料。リリースでは版上げの PR の本文に組まれる |
| 移行の手順 | 利用者が新しいバージョンへ移るときに自分で行う操作 |
| 置き換える箇条 | 後の PR が本文に書く、同じバージョンの前の PR の「利用者向けの変化」の箇条を取り下げる指定 |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | 版上げの PR を組み立てた | 組み立ての起動 | 範囲や権限の誤りがあれば、今と同じく止まる | — |
| E2 | 版上げの PR の本文に変更点を載せた | E1 の中 | 受け入れ条件 6 | E1 |
| E3 | 変更点を直して組み直した | 承認の前に誤りが見つかった | 組み直せなければ、前の本文が残り、理由が返る | E2 |
| E4 | リリースを承認した | 承認する人の回答 | 承認しなければ公開されない | E2 |
| E5 | GitHub Release を公開した | 本番ブランチへのマージ | 受け入れ条件 9 | E4（手でバージョンを上げた PR は E2 を通らない。受け入れ条件 10） |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | 範囲: `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/domains/release scripts/tests -q -n 4`、全体: `uv run --frozen --project . --all-extras pytest . -q -n 4` |
| 静的解析・型検査 | `claude plugin validate .` と CI の検査 |
| 手動確認 | リリースの後に、GitHub Release の本文を版上げの PR の本文と見比べる（受け入れ条件 8・23） |

受け入れ条件 18 は `git grep -nE '\]\([^)]*CHANGELOG\.md[^)]*\)'` で、記録の文書を外して確かめる。2026-11-30 の時点では、README の類と確定仕様の 15 ファイルが当たった（`CHANGELOG.md` と `docs/changelog/` 自身は数えていない）。

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 23. この変更を含むリリースの GitHub Release に変更点が載る | 配ったバージョン | このリリースの後 |

## 境界

| 区分 | 内容 |
| --- | --- |
| 常に行う | 変更した範囲のテストを通し、コントラクトとスキーマのコピーをそろえる |
| 確認してから行う | このリポジトリの `.ndf/` の設定と `AGENTS.md`・`CLAUDE.md` の書き換え（設計かリリースの承認ゲートで人が見る） |
| 行わない | 公開済みの GitHub Release・タグの作成・変更・削除と、記録の文書の書き換え |

## 方針の分け方

| 方針 | このリポジトリの運用の決まり（設定の値） | 作るものの振る舞い |
| --- | --- | --- |
| CHANGELOG をファイルとして持たない | この変更で `CHANGELOG.md` と `docs/changelog/before-ndf-v10.md` を消し、`.ndf/instructions.json` の `released` と CI の対象パスから外す | この変更の後、NDF は CHANGELOG を書かず読まない。CHANGELOG の設定の項目を無くす |
| 変更点は GitHub Release で届ける | `.ndf/project.json` の `release.github_release` は真のままにする | この変更の後、Release の本文は版上げの PR の本文から組む。Release を作らない設定も選べるままにする |

## 未決

| 項目 | 誰が決めるか | 期限 |
| --- | --- | --- |
| 承認の後に版上げの PR の本文の変更点が書き換えられた場合の扱い（承認の記録は PR の HEAD のコミットを指し、本文の変化を含まない） | 設計者が案を出し、このリポジトリの開発の依頼者が設計承認ゲート（設計を人が承認する場面）で確かめる | 設計の承認まで |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | この変更の後、変更点は GitHub Release で届ける | 課題の題と起票時の本文 | 受け入れ条件 8・23 |
| S2 | この変更では版上げの PR の本文に変更点を組み、公開の処理がそれを Release へ写す。含む PR の本文から公開の時に直接組む方法と、GitHub の自動生成は採らない（承認する人が見たものと利用者へ届くものを一致させ、移行の手順を載せるため） | 起票時の本文の推奨 | 受け入れ条件 2・8 |
| S3 | この変更では `CHANGELOG.md` を `docs/archive/` へ移さずに消し、公開済みの Release の穴埋めと直しはしない。理由: 全文は git の履歴とタグに残る。Release を後から作る・直すのは、リリースの経路の外の操作で人の承認が要る。Release が無いか本文が違うバージョンは 47 件あった（「今の姿」の表） | 起票時の本文の案と、2026-11-30 の突き合わせ | 受け入れ条件 16、対象範囲の「含まない」、前提 1 |
| S4 | この変更では `docs/changelog/before-ndf-v10.md` も CHANGELOG の一部として消す | 同ファイルが `CHANGELOG.md` から移した中身であること | 受け入れ条件 16 |
| S5 | この変更では、このリポジトリの運用だけでなく、製品 NDF からも CHANGELOG の扱いを無くす。理由（行数と保守）は NDF を使うリポジトリにも当たる。持ち続けたいリポジトリには、リリースの設定の手順という代わりの方法が残る | 起票時の本文 | 受け入れ条件 1・13・15 |
| S6 | この変更では、無効にできる値を足さず、製品の設定の項目ごと無くす | 起票時の本文の推奨 | 受け入れ条件 13・14、前提 2 |
| S7 | この変更の後、AI が版上げのたびに本文を組み直す作業は無くし、機械で組む | 起票時の本文の「期待する結果」 | 受け入れ条件 2〜5 |
| S8 | この変更の後も、「利用者向けの変化」が「無し」の PR は題名の 1 行を載せる。手順書（`release-steps.md`・`pr`）の定めに合わせる。用語集と、今の振る舞いを述べる確定仕様（`docs/specifications/` の文書）は「載せない」と述べていて食い違っていたので、実装で直す。対象範囲の「含まない」に挙げた記録の文書は直さない | 手順書と用語集の突き合わせ | 受け入れ条件 4・15 |
| S9 | この変更の後は、版上げの PR を閉じずに本文の誤りを組み直して直せるようにする。手で組み直す手順を無くすと、直す手段がほかに無くなるため | この要求を書くときの推定 | 受け入れ条件 7 |
| S10 | この変更では、README の案内は GitHub Releases の一覧を指すようにする | 起票時の本文の「期待する結果」 | 受け入れ条件 17 |
| S11 | この変更の後も、このリポジトリのスクリプトは PR とバージョンを同じ結果で対応づけられるようにする（手がかりをタグとリリース記録にするかは設計で決める） | 起票時の本文の案 | 受け入れ条件 20・21 |

## リクエスト（原文）

> CHANGELOG をファイルとして持つことを廃止する

> AIエージェント時代、ペースが早すぎてCHANGELOGの行数が膨大になること、メンテナンスが困難となるためです。

（書き手: このリポジトリの開発の依頼者、日付: 2026-11-30。起票時の本文が引用していた 2 つの文を写した）
