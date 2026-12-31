# scenario-test ランタイム

このディレクトリは利用者プロジェクトに埋め込まれた **playwright_kit** ベースの
Web シナリオ E2E テストランタイムです。Skill の有無に関係なく、このディレクトリ
**単体で動作**します。

## クイックスタート

```bash
# 1) このディレクトリ (scenario-test/) で実行
./run.sh

# 2) プロジェクトルートから実行
./scenario-test/run.sh

# Windows
run.bat
```

初回は `uv sync` と `playwright install chromium` が自動実行されます (数分)。
2 回目以降はキャッシュ済 `.venv` を使うので即起動します。

## ディレクトリ構成

```
scenario-test/
├── playwright_kit/         ← Python パッケージ本体
├── scripts/                ← 補助 CLI (classify_page_role / accessibility / web_vitals 等)
├── tests/                  ← 利用者が書く pytest テスト
│   ├── conftest.py
│   └── test_*.py
├── reports/                ← 実行結果 (gitignore 推奨)
├── test-results/           ← テストごとの動画 (gitignore 推奨)
├── scenario.config.yaml    ← base_url / roles / accessibility / web_vitals 等
├── run.sh                  ← Linux/Mac 用ワンコマンドランチャ
├── run.bat                 ← Windows 用ワンコマンドランチャ
├── pyproject.toml          ← runtime 用 (testpaths=tests)
├── uv.lock                 ← 依存 lockfile (commit して再現性を確保)
└── README.md               ← 本ファイル
```

## 設定

`scenario.config.yaml` で以下を編集します。

- `target.base_url`: テスト対象 URL
- `target.basic_auth`: Basic 認証 (省略可)。`requires_basic_auth: true` のロールの `pwk_role_<id>` を引数に取るテストで、`base_url` の origin にだけ送る
- `verify_tls`: `false` で証明書の検査を外す。ログインとテスト本体の両方に効く (`tests/conftest.py` が古い形のときは[直してから使う](#古い-testsconftestpy-を直す))
- `roles`: ログインロール定義 (id / login.path / login.fields)
- `playwright`: ブラウザと証跡の設定。CLI の指定があれば CLI を優先する
  - `viewport` / `video_size`: 画面と動画の大きさ。テストが `browser_context_args` か `new_context` の引数で決めていればそちらを使う。`cdp-remote` で既存の context を使うときは効かない (`tests/conftest.py` が古い形のときは[直してから使う](#古い-testsconftestpy-を直す))
  - `step_delay_ms`: ページの移動が終わるたびに待つミリ秒。`0` なら待たない
  - `enable_overlay`: 動画に赤丸カーソル + 字幕を出すか。`false` でも `--pwk-overlay` を付ければ出る
  - `enable_trace`: `trace.zip` を残すか。`true` でも `--pwk-no-evidence` を付ければ残さない
  - `video_format`: `mp4` なら動画を変換して残し、`webm` なら変換しない。変換できなければ警告を出して webm のまま残す
  - `har_mode`: HAR 録画モード (`minimal` / `full` / `none`)
- `accessibility`: axe-core 自動スキャン (page_role による起動条件)
- `web_vitals`: Core Web Vitals 自動計測 (page_role による起動条件)
- `body_check`: PHP / SSR エラー文字列検出 (default 有効)

### 古い tests/conftest.py を直す

`init_project.sh` / `init_project.bat` を再実行しても、既にある `tests/conftest.py` は上書きされません。
その中の `context` が `browser.new_context()` を引数なしで呼んでいると、`verify_tls`・
Basic 認証・`viewport`・`video_size`・HAR の設定がテスト本体に効きません。次のように手で直してください。

1. `context` を次の形に置き換える

   ```python
   @pytest.fixture
   def context(new_context, _cdp_default_context):
       if _cdp_default_context is not None:
           return _cdp_default_context
       return new_context()
   ```

2. `page` の `@pytest.fixture(scope="session")` を `@pytest.fixture` に変える (中身はそのまま)
3. 自分で足した fixture のうち、`context` か `page` を引数に取るものからも `scope="session"` を外す
   (残すと ScopeMismatch のエラーになる)

直した後は、`browser.mode: local` ではテストごとに新しい context を使います。前のテストの
ログインは引き継がれないので、ログインが要るテストは `pwk_role_<id>` を引数に取ります。

## テストの書き方

`tests/test_*.py` で以下のように pytest-playwright スタイルで書きます。

```python
import pytest
from playwright.sync_api import Page, expect


@pytest.mark.page_role("dashboard")
@pytest.mark.role("admin")
def test_admin_dashboard(page: Page, pwk_role_admin, pwk_config):
    page.goto(f"{pwk_config.base_url}/admin", wait_until="domcontentloaded")
    expect(page.get_by_role("heading", name="ダッシュボード")).to_be_visible()
```

`@pytest.mark.page_role(...)` を付与すると accessibility (axe-core) と
web vitals (LCP/CLS/TTFB) が **autouse で自動実行** されます。

## 主要 fixture

- `pwk_config`: `scenario.config.yaml` をロードした `Config` オブジェクト
- `pwk_role_<id>`: 定義済 role でログイン済の `storage_state` を inject
- `pwk_evidence`: HAR / trace / console / pageerror collector
- `pwk_accessibility_scan()`: 明示的に axe-core を 1 回実行
- `pwk_web_vitals_measure()`: 明示的に Web Vitals を 1 回計測
- `pwk_body_check_scan()`: 明示的に body_check を 1 回実行

## 主要 CLI option

```bash
./run.sh \
  --pwk-config=./scenario.config.yaml \
  --pwk-out-dir=./reports/manual-run/ \
  --pwk-overlay \
  -k test_admin -m page_role
```

- `--pwk-config <path>`: 設定ファイル (env `PWK_CONFIG` でも上書き可)
- `--pwk-out-dir <path>`: 成果物出力先 (default: `./reports/<run-id>/`)
- `--pwk-no-evidence`: HAR / trace / 動画を OFF
- `--pwk-har-mode {minimal,full,none}`: HAR 録画モード
- `--pwk-overlay`: 動画に赤丸カーソル + 字幕を焼き込む (`playwright.enable_overlay: false` でも出す)

## 補助スクリプト

`scripts/` 配下に CLI ヘルパが置かれています。

- `scripts/classify_page_role.py --url <url>`: accessibility tree から page role を推定
- `scripts/run_a11y_scan.py --url <url>`: axe-core で違反を検出
- `scripts/check_cwv.py --url <url>`: Core Web Vitals を計測

## トラブルシューティング

| 症状 | 対処 |
|---|---|
| `uv が見つかりません` | https://docs.astral.sh/uv/ を参照してインストール |
| `playwright install chromium` が失敗 | オフライン環境なら `PLAYWRIGHT_BROWSERS_PATH` を共有キャッシュへ向ける |
| pytest plugin が discover されない | `cd scenario-test && uv sync` を再実行。または `tests/conftest.py` に `pytest_plugins = ["playwright_kit.pytest_plugin"]` を追加 |
| 設定は正しいのに、テスト本体の `page.goto` が 401 か証明書のエラーになる | `tests/conftest.py` の `context` が `browser.new_context()` を直接呼んでいないか確かめ、呼んでいれば「[古い tests/conftest.py を直す](#古い-testsconftestpy-を直す)」のとおりに直す |
| `viewport` / `video_size` を変えても、画面や動画の大きさが変わらない | テストが `browser_context_args` か `new_context` の引数で大きさを決めていないか、`cdp-remote` で既存の context を使っていないか確かめる。どちらでもなければ、`tests/conftest.py` を「[古い tests/conftest.py を直す](#古い-testsconftestpy-を直す)」のとおりに直す |
| 成果物 `reports/` の場所が想定と違う | `--pwk-out-dir` で明示的に指定する |

## ドキュメント

詳細な使い方は (このディレクトリの元になった) Skill ディレクトリの
`SKILL.md` / `docs/` を参照してください。Skill が利用者環境にない場合は
ソース管理リポジトリで参照可能です。
