# 画面モック

**`standard` で画面を追加・変更する変更でだけ読む。** ほかのモードには求めない（[deliverables.md](deliverables.md) の要否表）。

画面モックは、設計承認ゲートで承認する人が画面の見た目を画像で判断するための、静的な HTML と、それを撮った PNG である。
画面の一覧・遷移・状態の表は [interface-ui.md](interface-ui.md) が持ち、この文書は画像の作り方・撮り方・見せ方だけを持つ。

例: 下書き一覧の画面を足す Issue #9999 の設計では、`issues/9999/mock/` に `drafts--empty.html` を置き、下の撮影のコマンドで
`drafts--empty--mobile.png` と `drafts--empty--pc.png` を作り、設計書の「画面モック」のセクションから 2 つの PNG を指す。
設計承認ゲートの前に `ndf records design mock` がそのセクションから設計 PR の本文の `## 画面モック` を作り、承認資料にも同じ画像が載る。

## 保存先

**設計書と同じ Issue のディレクトリの `mock/` に置く。** 複数の Issue をまとめた設計なら、そのディレクトリ（`issues/4336-4592/mock/`）に置く。

```text
issues/<番号の並び>/
├── design.md                      「画面モック」のセクションで PNG を指す
└── mock/
    ├── tokens.css                 リポジトリのデザイントークンを CSS 変数に写したもの
    ├── <画面>--<状態>.html
    ├── <画面>--<状態>--mobile.png
    └── <画面>--<状態>--pc.png
```

- 画面と状態の対応の表を `mock/` に別に置かない。状態の一覧は設計書の状態の表が持つ（同じ事実を 2 か所に持たないため）
- HTML と PNG はコミットして設計 PR に載せる。PR の本文と承認資料の画像は、コミットしたファイルを指す

## HTML の作り方

| 項目 | 決まり |
| --- | --- |
| ファイルの分け方 | 画面と状態の組ごとに 1 ファイル |
| 言語 | `<html lang="ja">`。`lang` が無いと、書体があっても中国語の字形で描かれることがある |
| 見た目の値 | 色・寸法・字の大きさは `tokens.css` の CSS 変数で書き、値を直に書かない。`tokens.css` はリポジトリのデザイントークン（[interface-ui.md の「見た目の値」](interface-ui.md#見た目の値)）を写して作る。デザイントークンを持たないリポジトリは、今の画面の CSS の値を写す |
| 外部の読み込み | 外部のネットワークを読まない（CDN の CSS・書体・画像を使わない）。`mock/` の中のファイルだけを相対パスで読む。撮る環境によって見た目が変わらないようにし、承認前の画面を外へ知らせないためである |
| 値 | 作り物の値だけを使う（`山田 太郎`・`example@example.com`・`000-0000-0000` など）。本番の利用者の名前・連絡先・識別子などの実データを載せない。PNG にも残り、PR の閲覧範囲で見えるためである |
| 名前 | `<画面>--<状態>.html`。画面と状態は半角の英小文字・数字・`-` で書く（`drafts--empty.html`） |

## そろえる状態と幅

**状態は、画面ごとに次の 5 つを下限にする。** 設計書の状態の表（[interface-ui.md](interface-ui.md)）に足した状態
（見つからない・通信が切れた など）があれば、その状態も描く。

| 状態 | 名前の例 |
| --- | --- |
| 初期 | `drafts--initial` |
| 読み込み中 | `drafts--loading` |
| 空 | `drafts--empty` |
| エラー | `drafts--error` |
| 権限なし | `drafts--forbidden` |

画面に当たらない状態（権限の分かれない画面の「権限なし」など）は描かず、設計書の状態の表にその理由を書く。

**幅は次の 2 つを撮る。** タブレットの幅など、ほかの幅も見せたいリポジトリは足してよい。

| 幅の名前 | ビューポート |
| --- | --- |
| `mobile` | 390×844 |
| `pc` | 1280×800 |

## 撮り方と測る項目

Playwright の Chromium で、`mock/` の HTML ごと・幅ごとにページ全体を撮り、同じ実行で 2 つの項目を測る。
リポジトリの根で次のとおりに打つ（`<番号の並び>` を置き換える）。プロジェクトへ依存を足さずに動く。

```bash
# 1. Chromium を入れる（入っていれば何もしない）
uv run --no-project --with playwright python -m playwright install chromium

# 2. 日本語の書体を確かめる（下の「書体の用意」）
fc-match 'sans-serif:lang=ja' family

# 3. 撮って測る
uv run --no-project --with playwright python - issues/<番号の並び>/mock <<'PY'
import pathlib, sys
from playwright.sync_api import sync_playwright

WIDTHS = {"mobile": (390, 844), "pc": (1280, 800)}
TAPPABLE = "a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button]"
MEASURE = """sel => {
  const out = [];
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || getComputedStyle(el).visibility === "hidden") continue;
    if (r.width < 44 || r.height < 44) {
      const label = (el.innerText || el.value || el.getAttribute("aria-label") || "").trim().slice(0, 20);
      out.push(`44px 未満: ${el.tagName.toLowerCase()} "${label}" ${Math.round(r.width)}x${Math.round(r.height)}`);
    }
  }
  const over = document.documentElement.scrollWidth - document.documentElement.clientWidth;
  if (over > 0) out.push(`横のはみ出し ${over}px`);
  return out;
}"""

mock = pathlib.Path(sys.argv[1])
failed = False
with sync_playwright() as p:
    browser = p.chromium.launch()
    for html in sorted(mock.glob("*.html")):
        for name, (w, h) in WIDTHS.items():
            page = browser.new_page(viewport={"width": w, "height": h})
            page.goto(html.resolve().as_uri(), wait_until="networkidle")
            page.screenshot(path=str(mock / f"{html.stem}--{name}.png"), full_page=True)
            for line in page.evaluate(MEASURE, TAPPABLE):
                print(f"{html.stem} {name}: {line}")
                failed = True
            page.close()
    browser.close()
sys.exit(1 if failed else 0)
PY
```

撮った PNG は HTML と同じ `mock/` に `<画面>--<状態>--<幅の名前>.png` の名前で置かれる。撮り直すと上書きする。

| 測る項目 | 測り方 | 基準 |
| --- | --- | --- |
| 押せる部品の大きさ | `a[href]`・`button`・`input`・`select`・`textarea`・`summary`・`[role=button]` のうち表示されているものの矩形 | 幅と高さがどちらも 44px 以上 |
| 横のはみ出し | `document.documentElement` の `scrollWidth - clientWidth` | 0（横にスクロールしない） |

**基準を外れたものを 1 行ずつ出し、1 件でもあれば終了コード 1 で終わる。** 出力は次の形である（600px 固定の帯と小さいリンクを持つ見本を撮った結果）。

```text
drafts--empty mobile: 44px 未満: a "小" 16x17
drafts--empty mobile: 横のはみ出し 226px
drafts--empty pc: 44px 未満: a "小" 16x17
```

**外れは直すか、理由を書く。** 直さないときは、設計書の「画面モック」のセクションに `測定の外れ: <画面>--<状態> — <理由>` の行を書く
（文中のリンクなど、44px にしない例外があるため）。理由は PR の本文と承認資料に載り、承認する人が画像と合わせて判断する。
外れを機械では止めない。

**撮った PNG は開いて見る。** 測る項目は大きさとはみ出しだけで、文字の重なりや字形の誤りは測れない。

## 書体の用意

**撮る前に、日本語の書体があることを確かめる。** 書体の無い環境で撮ると、日本語が中国語の字形や豆腐（□）で描かれる。

```bash
fc-match 'sans-serif:lang=ja' family
```

| 出力 | 扱い |
| --- | --- |
| 名前に `JP` を含む（`Noto Sans CJK JP` など） | 用意できている。そのまま撮る |
| `JP` を含まない（`DejaVu Sans`・`Noto Sans CJK SC` など）か、コマンドが無い | 日本語の書体を入れてから確かめ直す。Debian・Ubuntu では `sudo apt-get install -y fonts-noto-cjk fontconfig` の後に `fc-cache -f` を打つ |

確かめ直しても `JP` を含まなければ、書体を用意できなかったとして下の「撮れないとき」の扱いにする。

## 撮れないとき

**先に Chromium と書体を入れる。** それでも Chromium を動かせない環境（ブラウザの依存を入れられないコンテナなど）では、
HTML だけを置き、設計書の「画面モック」のセクションに `撮れない: <理由>` の行を書いて進む。理由は PR の本文と承認資料に載る。

- 画面モックの検査を有効にしたリポジトリでは、PNG が無いので `ndf records design mock` が `screen_mock_incomplete` で止まる。`撮れない:` の行は止まる規則を免除しない
- 検査を有効にしないリポジトリでは止まらず、承認する人は理由の行を見て判断する

## 承認前の画面モックを見せるとき

**承認前の画面モックをサーバーで見せるときは、`127.0.0.1` だけで待ち受ける。** 同じネットワークのほかの人や、
外へ開いたポートから承認前の画面を開けないようにするためである。

```bash
python3 -m http.server 8000 --bind 127.0.0.1 --directory issues/<番号の並び>/mock
```

- `--bind` を省かない（省くとすべてのアドレスで待ち受ける）。`0.0.0.0` やホストの IP アドレスを指定しない
- 開発コンテナの中で動かすときは、ポートの転送も手元のマシンの `127.0.0.1` に限る
- 公開の保存先（GitHub Pages・共有のストレージなど）へ載せない。承認前の画像を見せる場所は、閲覧範囲がリポジトリと同じ設計 PR だけにする

## 設計書の「画面モック」のセクション

設計書の「入出力のコントラクト」の後に `## 画面モック` のセクションを置き（位置は [design-template.md](design-template.md)）、
次の行だけを書く。行の頭は機械が読むので変えない。

```markdown
## 画面モック

![下書き一覧・空・スマホ](./mock/drafts--empty--mobile.png)
![下書き一覧・空・PC](./mock/drafts--empty--pc.png)

測定の外れ: drafts--empty — 文中のリンクのため 44px にしない
```

| 行 | 書くとき | 載る先 |
| --- | --- | --- |
| `![<代替テキスト>](./mock/<名前>.png)` | 撮った PNG ごとに 1 行。代替テキストは `<画面>・<状態>・<幅>` の形にする。書いた順に載る | PR の本文と承認資料に、代替テキストを見出しにして画像で載る |
| `測定の外れ: <画面>--<状態> — <理由>` | 測る項目の外れを直さないとき | 理由の行として載る |
| `画面を変えない: <理由>` | 触るファイルが画面のパターンに当たるが、見た目を変えないとき。画面モックを作らない | 理由の行として載る。検査は不足を問わない |
| `撮れない: <理由>` | 上の「撮れないとき」 | 理由の行として載る |

- `mock/` に置いた PNG はすべてこのセクションから指す。指していない PNG があると、検査を有効にしたリポジトリでは `screen_mock_unreferenced` で止まる
- 画像のパスは設計書からの相対パス `./mock/<名前>.png` で書く。リポジトリの根からのパスや URL で書かない

## 設計 PR の本文と承認資料に載せる

**PR の本文の `## 画面モック` のセクションは手で書かない。** `ndf records design mock` が設計書のセクションから作り、
画像をレビューした HEAD のコミットのファイル（`../blob/<head の sha>/<パス>?raw=true`）で指す。手で書いた文は置き換わる。

| 進め方 | 誰が打つか |
| --- | --- |
| 工程のプランで進める | 工程「ドキュメントレビュー」のステップ `design-mock` が、CI の後・MVV 判定の前に打つ |
| 工程のプランを使わない | 承認を求める人が、設計 PR の最後の push と CI の後、承認資料を組む前に打つ |

```bash
ndf records design mock --pr <設計 PR の番号> --issue <Issue の番号>
```

設計 PR が複数の Issue を扱うときは `--issue` を Issue ごとに並べる。結果が `check_failed` なら、`items` の不足を直して push し直してから、もう一度実行する。
不足の規則（`screen_design_missing`・`screen_mock_missing`・`screen_mock_incomplete`・`screen_mock_unreferenced`・`screen_mock_broken`）は
検査を有効にしたリポジトリでだけ止まる。承認資料への載せ方は `development-workflow` の
[approval-request.md](../../development-workflow/references/approval-request.md) の「設計 Pull Request のマージ」にある。

## 検査を有効にする

**画面モックの検査は、リポジトリの `.ndf/design.json` に `screen_mock.paths` を置いたときだけ働く。** 無ければ検査は無効で、
設計の工程と設計承認ゲートの振る舞いは変わらない（画面モックの画像があれば本文と承認資料に載る）。

```json
{
  "version": 1,
  "screen_mock": {"paths": ["src/pages/**/*", "src/**/*.vue"]}
}
```

| 項目 | 書くこと |
| --- | --- |
| `screen_mock.paths` | 画面のファイルのパターン（空でない配列）。一致の規則は GitHub のルールセットと同じで、`**/` だけが階層をまたぐ |

- 設計書の「設計の結果」の触るファイルか、ユニットのファイルのタスクが触るファイルがパターンに当たる設計を、画面を変える設計とみなす。「画面モック」のセクションを持つ設計も同じである
- 既にある `representative_repos` などの項目はそのまま並べる。形が違うと `ndf records design mock` が `precondition` で止まる
