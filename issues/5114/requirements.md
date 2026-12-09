# ユニットのレビューのテスト: ruff を使うテストが、新しい worktree でも CI と同じ環境で走って通る（#5114）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5114

## 何が起きたか

ユニットは、実装の工程がスプリントの作業を分けた単位である。ユニットごとに PR を作り、レビューを通してからスプリントブランチへマージする。ユニットの PR には、AI が PR ごとにレビュー（cross-review）を行う。

2026-12-02、Issue #5042（ https://github.com/devbasex/ai-plugins/issues/5042 ）のユニットの PR #5102 の実装の工程で、このレビューが手元で走らせる関連テストが落ち、`test_failed` で止まった。落ちたのは `plugins/ndf/tests/checks/test_run.py` の 7 件で、どれも「ruff の結果を読めない」（停止理由 `config_broken`）だった。#5042 の変更を含まない worktree でも同じ 7 件が落ち、PR の CI の `pytest` は通っていた。

レビューが走らせたコマンドは `uv run --frozen --project . --all-extras pytest <ファイル…>` で、リポジトリの根の Python の環境を使う。当時、このコマンドで作られる根の環境には ruff が入っていなかった。ruff は開発用の依存のまとまり `lint` にだけあり、このコマンドでは入らないためである（2026-12-07 の時点でも同じ。「今の姿」の表）。スプリントの進行を受け持つ AI（conductor）が worktree へ `uv sync --frozen --all-extras --group lint` を実行して ruff を入れると、20 件通った。止まった後、conductor が環境の不足に気づくまで数十分から 1 時間かかった。

## 種類

不具合。cross-review の手順は、ユニットのレビューで差分に関連するテストを手元で走らせ、その結果で合否を決めると定めている。2026-12-01 の設定の直し（#5081）を含まないスプリントでは、`plugins/ndf/tests/` のテストのファイルが CI と違う環境で走り、コードに問題が無くても落ちた。今の main の設定ではこの失敗は起きない（「今の姿」）。

## 今の姿

cross-review が各ラウンドで走らせるテストは、`test.ci.only` が真のリポジトリでも、差分に関連するテストをリポジトリの設定（`.ndf/project.json` の `test.suites`）の `scope_command` で手元で走らせる。テストのファイルごとに、`paths` が当たる最初の suite のコマンドを使う（`plugins/ndf/src/ndf/testing/scoped.py` の `scoped_runs`）。設定はマージ先のコミットから読む。

このリポジトリには、Python の環境が 2 つある。

| 環境 | 定義 | ruff | 走らせるテスト |
| --- | --- | --- | --- |
| 根の環境 | 根の `pyproject.toml` | 開発用の依存のまとまり `lint`（`[dependency-groups]`）にだけある。`uv run --all-extras` では入らない | 根の `tests/`・`scripts/` のテスト（根の `conftest.py` は `plugins/ndf` を集めない） |
| NDF の環境 | `plugins/ndf/pyproject.toml` | 通常の依存にある | `plugins/ndf/tests/`（CI は `.github/workflows/pytest.yml` の「NDF のテスト」で `--project plugins/ndf` を使う） |

**根本原因**: 2026-12-02 の時点で、レビューが読んだ設定には根の環境の suite（`pytest`。`paths` は `.`）しか無かった。そのため `plugins/ndf/tests/` のテストのファイルも根の環境で走り、ruff の無い環境で ruff を使うテストが落ちた。

同じ原因は、2026-12-01 に Issue #5081（ https://github.com/devbasex/ai-plugins/issues/5081 ）で直してある。設定に NDF の環境の suite（`pytest-ndf`。`paths` は `plugins/ndf`）を根の suite より前に足した（コミット 6de2137cc、NDF 11.2.1 から）。PR #5102 のマージ先（スプリントブランチ）と HEAD は、どちらもこのコミットを含んでいなかった（`git merge-base --is-ancestor` で確かめた）。レビューは設定をマージ先のコミットから読むので、古い設定が使われた。

2026-12-07 の main（7c143e01e、NDF 11.3.5）で確かめた結果:

| 確かめたこと | 結果 |
| --- | --- |
| 設定から `plugins/ndf/tests/checks/test_run.py` に選ばれるコマンド（`scoped_runs`） | `pytest-ndf` の `uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf …` |
| 新しい worktree で、上のコマンドで `test_run.py` を走らせる | 20 件通った |
| 新しい worktree で、Issue の再現手順のコマンド（根の環境）で同じファイルを走らせる | 7 件落ちた（「ruff が無い」） |

今の設定では、マージ先が 6de2137cc を含むスプリントで、報告された失敗（`plugins/ndf` のテストが根の環境で走って落ちること）は起きない。根の環境のテストで ruff を使うものは `scripts/tests/test_check_lint.py` だけで、これは ruff を `scripts/check-lint.sh` 経由で呼び、そのスクリプトが自分で `lint` のまとまりを入れて起動する。

## 起きている問題

PR #5102 のレビューで、関連テストとして選ばれた `plugins/ndf/tests/checks/test_run.py` の 7 件が落ちた。

```text
uv run --frozen --project . --all-extras pytest plugins/ndf/tests/checks/test_run.py
→ 7 件が `ruff の結果を読めない`（.venv/bin/python -m ruff が No module named ruff）
```

2026-12-07 の main（7c143e01e）で同じコマンドを新しい worktree で実行すると、7 件が「ruff が無い: …/.venv/bin/python の環境に ruff を入れる」（停止理由 `config_broken`）で落ちた。メッセージは #5081 の直しで変わっている。

## 期待する結果

ユニットのレビューが関連テストを走らせるとき、ruff を使うテストは CI と同じく ruff のある環境で走り、環境の違いで落ちない。

## 再現手順

1. マージ先の設定（`.ndf/project.json`）に `pytest-ndf` の suite が無いスプリントで、`plugins/ndf` を変えるユニットの PR を作る
2. ユニットのレビューが、関連テストとして `plugins/ndf/tests/checks/test_run.py` を選ぶ
3. 根の環境のコマンドで走り、7 件が落ちて `test_failed` で止まる

手元で確かめるときは、新しい worktree で `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/checks/test_run.py` を実行する。

## 環境

- 発生: NDF 11.2.0、Linux。根の `pyproject.toml` の `lint` のまとまり（`ruff==0.17.5`・`shellcheck-py`）
- 2026-12-07 の main（7c143e01e、NDF 11.3.5）で、上の「今の姿」の表のとおり確かめた

## なぜ困るか

- ruff を使うテストを関連テストに選んだユニットは、コードに問題が無くても `test_failed` で止まる
- conductor が環境の不足と気づいて worktree へ `uv sync --group lint` を実行するまで進まず、数十分から 1 時間を失う
- CI では通るので、落ちた理由がコードにあるのか環境にあるのかを見分けるのに手間がかかる

## 目的

- ユニットのレビューが手元で走らせるテストが、CI と同じ環境で走るようにすることです（手元と CI で合否が食い違わず、同じ手順が毎回同じ結果になるため。MVV の Value 3）
- 環境の不足でレビューが止まり、conductor の手と時間を使う状態をなくすことです（MVV の Value 5「速く届く」）

## 対象範囲

含む:
- ユニットのレビューが関連テストを走らせるときの環境（`plugins/ndf/tests/` のテストのファイルが NDF の環境で走ること）
- 新しい worktree で、追加の `uv sync` を実行せずに通ること

含まない:
- 根の環境の suite のコマンドへ `lint` のまとまりを足すこと（今の設定では、根の環境で走るテストに ruff を直接使うものが無いため）
- #5081 で扱った次の 2 つの問題。どちらも cross-review が各ラウンドで手元で走らせるテストで起きる
  - 関連テストの選び方が、テストでない補助のファイル（子プロセス用の `plugins/ndf/tests/core/_durable_run.py` など）や `conftest.py` を pytest の引数に入れ、それらの取り込みで ERROR になる問題
  - `scripts/tests/test_plugin_deps.py` のテストが環境変数 `RUNNER_TEMP` を設定せずに使い、GitHub Actions の外では書き込み先が `/changed` になって落ちる問題
- 設定をマージ先のコミットから読む仕組みそのもの（マージ先の設定と合わせて走らせるための決まりで、この不具合の原因ではないため）

## 受け入れ条件

- [ ] 1. 新しい worktree で、追加の `uv sync` を実行せずに、ユニットのレビューと同じ選び方（`scoped_runs`）で `plugins/ndf/tests/checks/test_run.py` を走らせると、すべて通る
      前提の確かめ: 2026-12-07 の main（7c143e01e）で、`scoped_runs` が `pytest-ndf` のコマンドを選び、新しい worktree でそのコマンドを実行すると 20 件通った
- [ ] 2. `plugins/ndf/` の下のテストのファイルと根の `tests/` の下のテストのファイルを一緒に渡すと、前者は NDF の環境のコマンド、後者は根の環境のコマンドで走る
      前提の確かめ: 2026-12-07 の main（7c143e01e）で、`scoped_runs` に `plugins/ndf/tests/checks/test_run.py` と `tests/test_x.py` を渡すと、前者に `pytest-ndf`（`--project plugins/ndf`）、後者に `pytest`（`--project .`）のコマンドが選ばれた（コマンドを選ぶところまでを確かめ、走らせてはいない）
- [ ] 3. 根の環境で走るテストのうち ruff を使うもの（`scripts/tests/test_check_lint.py`）は、新しい worktree で追加の `uv sync` を実行せずに通る
      前提の確かめ: 2026-12-07 の main（7c143e01e）で、新しい worktree で `uv run --frozen --project . --all-extras pytest scripts/tests/test_check_lint.py` を実行すると 10 件通った

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わらない |
| 重さ | #5081 の直しを含まないスプリントでは、これまで、ruff を使うテストを関連テストに選んだユニットのレビューが、コードに問題が無くても止まっていた。その場合の回避の手段は、worktree へ `uv sync --frozen --all-extras --group lint` を実行してからレビューを実行し直すことである |
| データ | 変わらない |
| 既存の振る舞い | この Issue の対応では変わらない（受け入れ条件は、2026-12-01 の設定の変更で入った振る舞いを確かめるものである） |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project plugins/ndf pytest -c plugins/ndf/pyproject.toml --rootdir plugins/ndf plugins/ndf/tests -q -n 4` と `uv run --frozen --project . --all-extras pytest . -q -n 4`（CI テストの設定があるので、合否は PR の CI の `pytest` で決める） |
| 手動確認（マージ前） | 新しい worktree（`git worktree add`）で、追加の `uv sync` をせずに、受け入れ条件 1〜3 のコマンドを実行して通ることを確かめる |

## 未決

| 項目 | 誰が決めるか | 期限 |
| --- | --- | --- |
| 今の main で受け入れ条件がすでに満たされている場合に、設計と実装へ進まずに Issue を閉じるか（2026-12-07 に、受け入れ条件 1 と 3 を満たすことと、2 のコマンドの選び方を確かめた） | conductor | 設計の工程に入る前 |

2026-12-07 の設計で、この未決は決まった。閉じずに設計と実装へ進み、コードと設定は変えず、受け入れ条件 2 の振る舞いを縛るテストを 1 つ足す（[issue-5114-design.md](./issue-5114-design.md) の決定 1）。閉じない理由は、選び方を縛るテストが無く、選び方が変わると同じ失敗が戻っても気づけないためである。

## 起票者の推定

| # | 条件 | 推定の根拠 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 直す場所は、テストのコマンドか worktree の準備のどちらか | Issue の本文の「起票者の推定」（コマンドを組む側のコードは読んでいない） | 採らない。原因は、`plugins/ndf` のテストが根の環境の suite で走ったことで、#5081 で設定に NDF の環境の suite を足して直してある（「今の姿」） |
| S2 | テストの worktree の準備（またはテストのコマンド）が `lint` のまとまりを含む | Issue の本文の「期待する結果」（S1 から書いた） | 採らない。ruff を使うテストを CI と同じ環境で走らせることを受け入れ条件 1〜3 に書いた |

## リクエスト（原文）

Issue の本文（書き手: 起票者、日付: 2026-12-02）を、書き換えずに載せる。

```text
## 起きている問題

工程「実装」の単位のレビューで流すテストのコマンドは `uv run --frozen --project . --all-extras pytest <ファイル…>` である。このコマンドでは、ruff（`pyproject.toml` の依存グループ `lint`）が `.venv` に入らない。`plugins/ndf/tests/checks/test_run.py` は ruff を `python -m ruff` で起こすため、新しい作業場所では 7 件が `ruff の結果を読めない`（`config_broken`）で落ちる。

2026-12-02、#5042 の単位 PR #5102 で、関連テストとして `test_run.py` が選ばれ、レビューが `test_failed` で止まった。#5042 の変更を含まない作業場所でも同じ 7 件が落ちた。`uv sync --frozen --all-extras --group lint` で ruff を入れると、20 件通った。CI の `pytest` は通っていた。

## 期待する結果

テストの作業場所の準備（またはテストのコマンド）が `lint` グループを含み、ruff を呼ぶテストが、環境の違いで落ちない。

## 再現手順

1. 新しい worktree で `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/checks/test_run.py` を打つ
2. 7 件が `ruff の結果を読めない` で落ちる（`.venv/bin/python -m ruff` が `No module named ruff`）

## 環境

NDF 11.2.0。Linux。uv の依存グループ `lint`（`ruff==0.17.5`・`shellcheck-py`）。

## 影響

ruff を呼ぶテストを選んだ単位は、コードに問題が無くても `test_failed` で止まる。conductor が環境の不足と気づいて作業場所へ `uv sync --group lint` を打つまで進まず、数十分から 1 時間を失う。

## 起票者の推定

- 直す場所は、テストのコマンドか作業場所の準備のどちらか（推した出所: 今回の調査。コマンドを組む側のコードは読んでいない）

## 由来

PR #5102（#5042 の単位）の工程「実装」のレビュー。#5042・#4857・#5039 のスプリント（PR #5110）で見つけた。

範囲外とした理由: #5042 の受け入れ条件はラウンドの上限の区分で、テストの環境の準備は含まない。根拠: MVV 版 11 の Value 3（同じ手順は毎回同じ結果になる）と Value 5（待ちを作らない）。
```
