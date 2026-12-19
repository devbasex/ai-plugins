---
covers:
  - "plugins/playwright-kit/**"
---

# E2E テストの計画・実装・証跡（playwright-kit）

Playwright で E2E テストを計画し、書き、動画や trace などの証跡と報告書を残すための、NDF とは別のプラグインである。使う場面が限られる割に Skill の frontmatter が大きいため、必要な人だけが入れられるように NDF から分けてある（[プラグインの説明](https://github.com/devbasex/ai-plugins/blob/main/plugins/playwright-kit/README.md)）。この文書は、中心の部品である pytest のプラグインの作りを書く。

## 今の姿

| 部品 | 場所 | 役割 |
| --- | --- | --- |
| Skill 4 個 | `skills/playwright-*/` | 計画（ページの役割とテスト技法の選択）・実装・証跡の手順と、スクリプトの実行 |
| pytest のプラグイン | `skills/playwright-kit-ops/playwright_kit/pytest_plugin.py` | 証跡の収集、marker の登録、報告書の作成。entry-point（`pytest11`）で読まれる |
| fixture | `playwright_kit/fixtures/` | ログイン、証跡、a11y・Web Vitals・本文の検査 |
| 報告書の描画 | `playwright_kit/pytest_report.py` | test の結果の一覧から `report.md` を作る |
| 雛形 | `templates/`・`scripts/init_project.*` | 対象のプロジェクトへ置く `conftest.py`・設定・テストの見本 |

証跡と報告書は、実行ごとに `reports/<実行の ID>/` へ置く。実行の ID は開始の時刻（`YYYYmmdd-HHMMSS`）で、`--pwk-out-dir` で置き場を変えられる。

報告書を利用者に見せるときは、`nd-doc` コマンドがあれば `report.md` を `nd-doc publish` で出して返った URL を示し、無いか失敗したときは `report.md` のパスを示す。利用者は別の端末から見ており、コンテナの中のファイルを開けないためである。出すのは `report.md` だけで、動画・trace・HAR は大きく、秘密を含みうるのでパスのまま示す。手順は NDF の `document-style` のルール 13 と同じだが、playwright-kit は NDF と別に入れるプラグインなので、そのルールへリンクせずに Skill `playwright-evidence` が自分で持つ。

## 報告書を作る条件と古い実行の片付け

1. test の結果ができるたびに、その test が playwright_kit を使っているかを見る。使っていれば結果に印を付ける
   - 使っているとみなすのは、ブラウザの fixture（`page`・`context`）か `pwk_` で始まる fixture を使う test と、playwright_kit の marker（`page_role`・`role`・`phase`・`priority`・`no_body_check`）が付いた test
   - すべての test に自動で付く `_pwk_*` の fixture は数えない
2. session の終わりに、印の付いた結果が 1 件も無ければ何もしない。`reports/` も作らない
3. 印の付いた結果があれば、実行のディレクトリを作って `report.md` を書く。その前に、同じ親の下の 7 日より古い実行のディレクトリを消す

## 異常系

| 起きたこと | 扱い |
| --- | --- |
| 単体テストだけの session | 報告書を作らず、`reports/` も作らない |
| test を 1 件も回していない（collect-only など） | 報告書を作らない |
| 親の下に、実行の ID の形でない名前か `report.md` の無いディレクトリがある | 古くても消さない |
| 古い実行のディレクトリを消せない | 無視して報告書の作成を続ける |
| 設定ファイルが読めない | 警告にとどめ、test は止めない |

## 決めたことと理由

- **playwright_kit を使った test があるときだけ報告書を作る。** プラグインは entry-point で読まれるので、同じ環境で動く単体テストにも効く。そのたびに空に近い `reports/` が増えると、作業場所が散らかり、本当の E2E の結果を探しにくくなる。判定は fixture と marker の利用で行い、全 test に付く autouse の fixture は数えない
- **古い実行は 7 日で消す。** 動画と trace は大きく、実行のたびに増える。報告書を作る時に片付ければ、別の掃除の仕組みを持たずに済む。1 週間あれば、結果を見返して共有するには足りる
- **消すのは playwright_kit が作ったと分かるものだけ。** 名前が実行の ID の形で、`report.md` を持つディレクトリに限る。`--pwk-out-dir` で利用者のディレクトリを指したときに、ほかのファイルを消さないためである
- **証跡は既定で取る。** 動画は `--video` を明示しない限り常に録る。失敗を後から確かめられることを優先し、要らない時は `--pwk-no-video`・`--pwk-no-evidence` で止める
