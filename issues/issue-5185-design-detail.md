# #5185 の詳細設計: 人の承認を待つ指摘を危険な操作の実行に当たるものに絞り、品質の指摘は修正担当が直す

[設計文書](./issue-5185-design.md) の構成要素を、ファイルと関数の粒度へ下ろした文書である。次のものはここに写さず、元の文書を指す。

| 指す先 | 中身 |
| --- | --- |
| 設計文書 | 決定の理由・欄の意味・同じ行に重なった報告の分け方の表・再掲の扱いの表・用語（相手役・修正担当・判定役・単位・範囲外の後回し・MVV に反する指摘など） |
| [要求仕様](./issue-5185-requirements.md) | 受け入れ条件 |

同じスプリントの [#5181 の詳細設計](./issue-5181-design-detail.md) と、触るファイルの一部を共有する。共有するのは `journal.py`・`report_decide.py`・`prior_decide.py`・`review-criteria.json`・`reviewing.py` である。この文書の変更を先に入れ、#5181 はその上に足す（見送り済みの一覧の要素に `answered_head` を足すなど）。

| 語 | 意味 |
| --- | --- |
| 行 | 指摘のジャーナル（状態ファイルの `findings`）に記録した指摘 1 件。コードの行は「差分で変えた行」と書いて分ける |
| 番号 | 共通原則かプロジェクト MVV の「必ず人の承認が要る操作」の表の行（`C<番号>`・`P<番号>`）。`criteria_decide.redline` が真になる MVV の項目 |
| 書き分け | 相手役（差分を読んで指摘を返す別の AI）が番号と一緒に書く `redline_case` の値。`run` は PR が承認なしにその操作を実行するようになる指摘、`fix` は直すこと自体が承認の要る操作になる指摘、`code` はその種類のデータや処理を扱うコードの品質の指摘（線引きは設計文書の決定 1） |
| 待つ番号 | 書き分けが `run`・`fix`・無い・知らない値だった番号。行の `redline_items` に入る |
| 番号ごとの書き分け | 待つ番号を持つ行が、`redline_items` の番号ごとに持つ、観測した書き分けの集合（行の欄 `redline_cases`。`{番号: [書き分け, ...]}`）。書き分けは `run`・`fix`・`code`・`unknown`（無い・知らない値）で、重複を除いてこの決まった順に並べる。同じ番号に報告が重なったら和集合を取るので、報告の到着順によらず同じ値になる（決定 2） |
| 品質の番号 | 書き分けが `code` だった番号。行の `noted_redlines` に入る |
| `code` の行 | 待つ番号を持たず、品質の番号を持つ行（`redline` を持たない） |
| 記録のコメント | cross-review が PR に残す、指摘ごとの扱いを表にしたコメント（`report_decide` が本文を作る）。状態ファイルは作業場所にあって消えるので、PR に残すのはこのコメントである |
| 隠しの欄 | 記録のコメントの末尾の、画面に表示されない HTML コメント（`<!-- …:cross-review-open {JSON} -->`）。次の実行が機械で読んで判定を引き継ぐ値（`report_decide.MARKS` の欄）を JSON で持つ |

## 地図

パッケージ・モジュール構成（触るファイルだけ。`*` は新設）:

```text
plugins/ndf/
├── contracts/data/review-criteria.json        基準 5 の文・指摘の形・code の理由の文
├── src/ndf/domains/
│   ├── crossreview/
│   │   ├── criteria_decide.py   書き分けの読み取りと理由の文・code の行の修正担当への指示
│   │   ├── raised_decide.py     （変えない関数だけ。下の表を参照）
│   │   ├── journal.py           行の分け方・見送りの解き方・見送り済みの一覧
│   │   ├── reviewing.py         見送り済みの一覧を相手役への指示に載せる
│   │   ├── fixer.py             見送った時の head を渡す
│   │   ├── drive.py             ラウンドの head をジャーナルへ渡す
│   │   ├── finish_decide.py     filed で見送った code の行を人の判断を待つ指摘に数える
│   │   ├── verify_decide.py     code の行を判定役の確認で下げない
│   │   ├── leftover_decide.py   code の行を範囲外の後回しにしない
│   │   ├── prior_decide.py      記録のコメントから書き分けと品質の番号を戻す
│   │   └── report_decide.py     記録のコメントに番号と理由を載せ、隠しの欄に残す
│   └── records/mvv_decide.py    code の行を承認ゲートの保留の読み方で普通の行に数え、filed の見送りも保留にする
├── skills/cross-review/ SKILL.md, docs/01-state-and-review.md, docs/02-fix-and-rotation.md
└── tests/domains/ crossreview/test_crossreview_*.py, records/test_mvv_review_holds.py
docs/specifications/cross-review-project-mvv.md
```

依存の向き（輪は無い）:

- `drive` と `fixer` が `journal` を読む
- `journal` が `criteria_decide`・`raised_decide`・`leftover_decide`・`prior_decide`・`report_decide`・`records.mvv_decide` を読む
- `reviewing` は `journal` の結果（見送り済みの一覧）だけを読む
- `records.mvv_decide` は crossreview のモジュールを読まない。欄の名前は `mvv_decide` が持ち、`report_decide` がそれを読む今の向きのまま

| パス | 種類 | 役割 1 文 | 依存する先 | クラスまたはモジュール | メソッドと最上位の関数 |
| --- | --- | --- | --- | --- | --- |
| `plugins/ndf/contracts/data/review-criteria.json` | 変更 | 基準 5 の文に書き分けの線引きと 4 つの例を足し、指摘の形に `redline_case` を足し、`code` の理由の文を置く | 無し | — | 変更: キー `mvv_criterion`・`mvv.reviewer`・`mvv.shape`。新設: キー `mvv.code_reason` |
| `plugins/ndf/src/ndf/domains/crossreview/criteria_decide.py` | 変更 | 書き分けの値を読み、`code` の理由の文を返す | `review-criteria.json` | モジュール | 新設: `redline_case_of`・`code_reason`。定数 `REDLINE_CASES`・`CASE_CODE`。変更: `fixer_impact` |
| `plugins/ndf/src/ndf/domains/crossreview/journal.py` | 変更 | 報告を行へ統合して待つか品質かを分け、見送りを解く条件を書き分けと head で決め、見送り済みの一覧を番号と head つきで返す | `criteria_decide`・`report_decide`・`records.mvv_decide` | `FindingJournal` | 変更: `_classify`・`_unclassify`・`_skip_is_void`・`_restore`・`_merged_parking`・`FindingJournal.enter`・`FindingJournal._raised_again`・`FindingJournal.merge_marks`・`FindingJournal.apply_fix`・`FindingJournal._revive`・`FindingJournal.findings`。名前とシグネチャを変える: `skipped_texts` → `skipped_entries`。新設: `_noted` |
| `plugins/ndf/src/ndf/domains/crossreview/reviewing.py` | 変更 | 見送り済みの一覧を、番号と見送った時の head を添えて資料のディレクトリのファイルへ書き、相手役への指示にはそのパスだけを載せる（設計文書の触るファイルの一覧に無く、詳細設計で足した。下の「見送り済みの一覧」） | `journal` | モジュール | 変更: `review_prompt`。新設: `_skipped_line`・`_skipped_file` |
| `plugins/ndf/src/ndf/domains/crossreview/fixer.py` | 変更 | 修正担当の結果を取り込むときに、そのラウンドの head を渡す（設計文書の触るファイルの一覧に無く、詳細設計で足した。`skipped_head` を書くため） | `journal`・`store` | モジュール | 変更: `_fix_record`・`take_fix`・`merge_fix` |
| `plugins/ndf/src/ndf/domains/crossreview/drive.py` | 変更 | ラウンドの head をジャーナルの `enter` へ渡す（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `journal` | モジュール | 変更: `_enter_raised` |
| `plugins/ndf/src/ndf/domains/crossreview/finish_decide.py` | 変更 | 品質の番号を持つ行を `filed` で見送ったときも、人の判断を待つ指摘に数える（設計文書の触るファイルの一覧に無く、詳細設計で足した） | `records.mvv_decide` | `Finding` | 変更: `Finding`（欄 `noted`）・`_held` |
| `plugins/ndf/src/ndf/domains/crossreview/verify_decide.py` | 変更 | `code` の行を、回答によらず下げない指摘に数える | `records.mvv_decide` | モジュール | 変更: `_never_lowered` |
| `plugins/ndf/src/ndf/domains/crossreview/leftover_decide.py` | 変更 | `code` の行を、指摘の位置が PR の差分で変えたコードの行の内か外かによらず、範囲外の後回しにせず修正へ進める | `records.mvv_decide` | モジュール | 変更: `proceeds` |
| `plugins/ndf/src/ndf/domains/crossreview/prior_decide.py` | 変更 | 記録のコメントの隠しの欄から、書き分けと品質の番号を戻す | `report_decide` | `Carried` | 変更: `Carried`（欄 2 つ）・`_marks_of` |
| `plugins/ndf/src/ndf/domains/crossreview/report_decide.py` | 変更 | 記録のコメントの表で `code` の行に番号と理由を添え、隠しの欄に書き分け・品質の番号・待つ番号ごとの書き分けを残す | `criteria_decide`・`records.mvv_decide` | モジュール | 変更: 定数 `MARKS`・`_finding_rows`。新設: 定数 `REDLINE_CASE`・`NOTED`・`CASES` |
| `plugins/ndf/contracts/schemas/internal/mvv-validation.schema.json` | 変更 | MVV 判定の記録の行に、省略できる欄 `noted_redlines` を足す（設計文書の触るファイルの一覧に無く、詳細設計で足した） | — | — | — |
| `plugins/ndf/src/ndf/domains/records/mvv_decide.py` | 変更 | 承認ゲートの資料へ載せる保留の指摘を集めるとき（`judged_findings`）、品質の番号を持つ行を、MVV で判定していない普通の行（`plain_row` が真）と同じに数える。この変更の後は、修正担当が人の判断を求めて見送った `code` の行が、保留として承認ゲートへ届く（今は `code` の行が無い。判定済みで `mvv` も `redline` も持たない行は、この読み方から落ちる） | 無し | モジュール | 変更: `plain_row`・`defer_holds`・`review_entry`・`_key_hold`・`_user_deferral`・`_plain_hold`・定数 `_REVIEW_STATE`。新設: 定数 `REVIEW_CASE`・`REVIEW_NOTED`・`REVIEW_CASES` |
| `plugins/ndf/src/ndf/domains/crossreview/raised_decide.py` | 変更 | 変える関数は無い。`raised_of` の `redline` の引数に、待つ番号かどうかを渡すのは呼び手（`journal.enter`）である | `criteria_decide` | モジュール | 変えない（下の注を参照） |

`raised_decide.py` は設計文書の触るファイルの一覧にあるが、詳細設計でコードを読んだ結果、変える関数は無かった。`raised_of(item, named)` は `effective_severity(..., redline=criteria_decide.redline(named))` で重さを決める。`code` の番号でも `named` は番号のままなので、起きることの 1 文（指摘の欄 `impact`）が無くても重さを下げない今の振る舞いが続く。この設計で `_classify` が `code` の行を `major` 以上に固定するので、ここを変えなくても受け入れ条件 2 を満たす。

## 書き分けの読み取りと基準の文

満たす決定: 決定 1、決定 2、決定 4、受け入れ条件 1〜4・7・9

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `redline_case_of` | `criteria_decide.py` | 新設 | `(value: object) -> Optional[str]` | 相手役が書いた `redline_case` の値を、`run`・`fix`・`code` のどれかか None（無い・知らない値）にする |
| `code_reason` | `criteria_decide.py` | 新設 | `() -> str` | `code` の行を普通の指摘として扱った理由の文（`review-criteria.json` の `mvv.code_reason`）を返す |

- `redline_case_of`
  - 事後条件: 前後の空白を除いた値が `REDLINE_CASES` にあればその値、それ以外（文字列でない・空・大文字の違いを含む）は None
- `code_reason`
  - 副作用: `review-criteria.json` を読む（`_table` の今の読み方と同じ。読めないときの扱いも今の `_table` と同じ）

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `REDLINE_CASES` | 定数 | `criteria_decide.py` | `("run", "fix", "code")` |
| `CASE_CODE` | 定数 | `criteria_decide.py` | `"code"` |
| `mvv.code_reason` | 設定値（基準の文） | `review-criteria.json` | 設計文書の決定 4 の文 |
| `mvv.shape` | 設定値（基準の文） | `review-criteria.json` | 今の `mvv` のキーに続けて `"redline_case": "<mvv が P か C の番号のとき run・fix・code のどれか か 空>"` を足す |
| `mvv.reviewer`・`mvv_criterion` | 設定値（基準の文） | `review-criteria.json` | 3 つの値の線引きと、設計文書の「入出力のコントラクト」の 4 つの例を足す。見送り済みの再掲の文は設計文書の再掲の表の「この設計」の列どおりに書き換える |

承認済みの MVV が無いときは、`mvv_shape` と `_mvv_lines` が空を返す今の作りのまま、`redline_case` の欄も基準の文も相手役へ出ない（受け入れ条件 9）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `code_reason` | `mvv.code_reason` が無い | 基準の文のファイルの書き誤り | `_table()["mvv"]["code_reason"]` の `KeyError` | 止める（今の基準の文の欠けと同じく、テストが落とす） | 開発の時点で単体テストが落ちる | ファイルを直す |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `redline_case_of` | `criteria_decide.mvv_item`・`criteria_decide.severity_of`・`criteria_decide.protect_of` | `grep -n "^def " criteria_decide.py` | 使えない。どれも別の値の集合を読む。同じ形（空白を除いて集合に照らす）なので並べて置く |
| `code_reason` | `criteria_decide._mvv_lines`・`criteria_decide.mvv_shape` | 同上 | 使えない。両方とも MVV が承認済みのときだけ文を返し、番号を差し込む。理由の文は記録のコメントで MVV の有無によらず要る |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `redline_case_of` | `"code"` → `"code"`、`" run "` → `"run"` | `""`・`"Code"` → None | `None`・数値・リスト → None |
| `code_reason` | 基準の文のファイルの値を返す | — | — |

## 行の分け方

満たす決定: 決定 1、決定 2、決定 3、受け入れ条件 1〜6・8

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_classify` | `journal.py` | 変更 | `(row: dict[str, Any], item: dict[str, Any], named: str, items: Sequence[str], mvv: Optional[str]) -> None` | 行が持つ待つ番号・品質の番号・MVV の項目と、今回の報告の番号と書き分けを統合し、設計文書の「同じ行に重なった報告の分け方」の表のとおりに行を分ける |
| `_noted` | `journal.py` | 新設 | `(row: Mapping[str, Any]) -> list[str]` | 行の品質の番号（`noted_redlines`。文字列でない要素は除く） |
| `_unclassify` | `journal.py` | 変更 | `(row: dict[str, Any]) -> None` | 履歴へ写す欄と外す欄に `redline_case`・`redline_cases`・`noted_redlines` を足す |
| `FindingJournal.enter` | `journal.py` | 変更 | `(self, round_no: int, raised: Sequence[dict[str, Any]], items: Sequence[str] = (), mvv: Optional[str] = None, *, head: Optional[str] = None) -> frozenset[str]` | 今の責務に加え、出し直しを読んだラウンドの head `head` を `_raised_again` へ渡す |
| `FindingJournal._raised_again` | `journal.py` | 変更 | `(self, known: dict[str, Any], item: dict[str, Any], round_no: int, named: Optional[str], mvv: Optional[str], head: Optional[str]) -> None` | `_skip_is_void` に書き分けと head を渡す |
| `_merged_parking` | `journal.py` | 変更 | `(row: Mapping[str, Any], found: Collection[str]) -> Optional[str]` | 出し直された指摘の位置が PR の変更によるものか（帰属）を判定できないとき、今は `redline` の行と保護の種類（指摘が触れる領域の種類。秘密・利用者のデータなどを相手役が欄 `protect` に書く）を持つ行だけを範囲外の後回し（`parked`）にせず修正へ残す。この変更の後は `code` の行も修正へ残す側に数える。戻り値は後回しの理由で、修正へ残す行には None を返す |
| `_never_lowered` | `verify_decide.py` | 変更 | `(row: Mapping[str, Any]) -> bool` | 品質の番号を持つ行も、判定役（重い指摘が実際に起きるかをコードを読んで確かめる AI）の回答によらず、重さを下げない |
| `defer_holds` | `records/mvv_decide.py` | 変更 | `(defer: Any, *, noted: bool = False) -> bool` | 見送りの種別が保留になるか。`noted`（行が品質の番号を持つ）が真なら、`filed` も保留になる種別に数える。`not_applicable` は数えない。保留の判定はこの関数の 1 か所にまとめ、呼び手は行が `noted_redlines` を持つかを渡す。呼び手は、ジャーナルの行を読む `finish_decide._held` と `_plain_hold`、MVV 判定の記録の行を読む `_key_hold` と `_user_deferral` である。記録の行は `review_entry` が `noted_redlines` を写すので、記録から読み直しても同じ判定になる |
| `review_entry` | `records/mvv_decide.py` | 変更 | シグネチャは今のまま | 見送った行が `noted_redlines` を持てば、記録に `noted_redlines`（番号の並び）を書く。番号は自由記述でないので、伏せた記録（`withheld`）にも書く。承認ゲートは MVV 判定の記録を読み直して保留を作るので、`defer: filed` だけでは品質の番号を持つ行の見送りか見分けられないためである |
| `_REVIEW_STATE` | `records/mvv_decide.py` | 変更（定数） | `("head", "outcome", "mvv_version", "sha256", REVIEW_DEFER, REVIEW_NOTED)` | 同じキーの最後の記録と状態が同じかを比べる欄に、品質の番号を足す。足さないと、この変更の前に書いた同じ head の `defer: filed` の記録がある PR を打ち直したとき、番号だけが違う記録を `review_recorded` が同じとみなして書かず、承認資料から保留が抜ける |
| `noted_redlines` の欄 | `contracts/schemas/internal/mvv-validation.schema.json` | 変更 | `{"type": "array", "items": {"type": "string", "pattern": "^[CP][0-9]+$"}}` を足す | MVV 判定の記録の契約は未定義の欄を拒み（`additionalProperties: false`）、追記と読み戻しの両方で検証するので、欄を足さないと記録を書けずにレビューが止まる。必須にはしないので、欄の無い既存の記録も通る |
| `_key_hold`・`_user_deferral`・`_plain_hold` | `records/mvv_decide.py` | 変更 | シグネチャは今のまま | `defer_holds(r.get(REVIEW_DEFER), noted=bool(r.get(REVIEW_NOTED)))` で判定する。`noted_redlines` の無い記録（この変更の前の記録を含む）は今と同じ判定になる |
| `Finding` | `finish_decide.py` | 変更 | 欄 `noted: bool = False` を足す | 行が品質の番号を持つか。`_held` が `mvv_decide.defer_holds(f.defer, noted=f.noted)` で読む |
| `FindingJournal.findings` | `journal.py` | 変更 | シグネチャは今のまま | 行の `noted_redlines` が空でなければ `Finding.noted` を真にする |
| `fixer_impact` | `criteria_decide.py` | 変更 | シグネチャは今のまま | 品質の番号を持つ行の修正担当への指示に「範囲外として起票しても閉じない。直すか、指摘の前提が違えば `not_applicable` で見送る。直すのに人の判断が要れば `needs_user` で見送る」を添える（文は基準の文のファイルに置く） |
| `proceeds` | `leftover_decide.py` | 変更 | `(row: Mapping[str, Any], touched: Touched, *, returned: bool = False, unconfirmed: bool = False) -> bool` | 品質の番号を持つ行も、ほかの条件によらず真（PR の差分の外を指す指摘を後で起票する処理（範囲外の後回し）へ回さず、このラウンドで修正へ進める） |

`_classify` のシグネチャは変えない。書き分けは今も受け取っている `item` から `criteria_decide.redline_case_of(item.get("redline_case"))` で読む。前の実行から戻すとき（`_restore`・`merge_marks`）は `item` が空なので、戻した行の欄から読む（下の「引き継ぎと記録のコメント」）。

- `_classify`
  - 事前条件: `named` は `items` にある MVV の項目
  - 事後条件（どれか 1 つが成り立つ）:
    - 待つ番号が 1 つ以上ある: 行は `redline: true`。`redline_items` に待つ番号と品質の番号を `items` の順で持ち、`mvv` は先頭の番号。`redline_cases` に、`redline_items` の番号ごとの観測した書き分けの集合を持つ（品質の番号から移した番号は `code` を含み、書き分けの無い報告は `unknown` を足す）。`noted_redlines`・`redline_case` を持たない。重さの固定を外し、`parked` を外す（今と同じ）
    - 書き分けを番号ごとに残す理由: 行は待つ番号を 1 つでも持てば人の判断待ちになるので、行の扱いを決めるには番号だけで足りる。しかし #5181 は、人が回答した時点の書き分けを回答の対象に写し、同じ C4 が `run` から `fix` に変わったら新しく承認が要る操作として前の回答を外す（[#5181 の詳細設計](./issue-5181-design-detail.md) の `basis_of`・`carries_over`）。行に書き分けが無いと、この違いを見分けられない
    - 待つ番号が無く、品質の番号と Value などの項目がある: `mvv` は Value などの項目の先頭で、`major` 以上に固定。`noted_redlines` は品質の番号、`redline_case` は `code`。`redline`・`redline_items` を持たない
    - 待つ番号が無く、品質の番号だけがある: `mvv` を持たない。`noted_redlines` は品質の番号、`redline_case` は `code`、重さは `major` 以上に固定。固定には `PINNED`・`UNPINNED` を Value の固定と同じに使い、MVV が変わったら `_unclassify` が固定を外す
    - 番号が無い: 今と同じ（Value などの項目で固定）
  - どの場合も `judged_mvv` に今の MVV を書く

### 処理の手順

`_classify` が待つ番号と品質の番号を決める表（行の今の値と今回の報告を合わせる。到着の順によらない）:

| 行の今の値 | 今回の報告の番号と書き分け | 待つ番号 | 品質の番号 |
| --- | --- | --- | --- |
| `redline: true`（`redline_items` に X） | どれでも | X と、今回の番号（書き分けによらず） | 空 |
| `noted_redlines` に Y | 番号 Z と `code` | 空 | Y と Z |
| `noted_redlines` に Y | 番号 Z と `run`・`fix`・無い・知らない値 | Z と Y | 空 |
| 番号無し | 番号 Z と `code` | 空 | Z |
| 番号無し | 番号 Z と `run`・`fix`・無い・知らない値 | Z | 空 |
| どれでも | Value などの項目だけ | 行の値のまま | 行の値のまま |

- 待つ側から品質の側へは移さない（1 行目）。`redline` の行に後から `code` の報告が来ても、待つ番号に足すだけで行を `code` にしない（決定 2）
- 計算量の注意: 行ごとの番号は MVV の項目の数を超えないので、統合は項目の数に比例する

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `_classify` | 書き分けが無い・知らない値 | 古い相手役か書き忘れ | `criteria_decide.redline_case_of` が None を返す | 既定値で続ける（待つ番号に入れる） | 今と同じく「人の承認を待つ」の行に載る。終了コードは変わらない | 状態は正しく保存される。次の実行でも待つ側のまま |
| `_noted` | `noted_redlines` が並びでない・文字列でない要素 | 手で書き換えた状態ファイル | `store.list_of` と型の確かめ | 既定値で続ける（形の違う要素を除く） | 出力なし | 再実行できる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_noted` | `store.list_of`・`journal._judged_items` | `grep -n "def list_of\|def _judged_items" store.py journal.py` | `list_of` を使って並びを読み、文字列の要素だけを残す。`_judged_items` は MVV の項目にあるかで絞るので、MVV が変わった行の番号を落とす |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_classify` | `C1`・`code` の報告で `code` の行になり `major` 以上に固定。`C1`・`fix` で `redline` の行になり、`redline_cases` が `{"C1": ["fix"]}` | 同じキーの `code` と `run` の報告を両方の順で入れて同じ `redline` の行になり、`redline_cases` がどちらの順でも `{"C1": ["run", "code"]}`。`C1`・`code` と `Value 5` を両方の順で入れて同じ行（`mvv` が `Value 5`、`noted_redlines` が `C1`）。`redline` の行への後のラウンドの `code` の出し直しで `redline` のまま | 書き分けの無い番号で `redline` の行 |
| `_unclassify` | `code` の行の MVV が変わると、履歴に `noted_redlines` が残り、行から外れる | — | — |
| `_never_lowered` | `noted_redlines` を持つ行は真 | `noted_redlines` が空の並びなら偽 | — |
| `proceeds` | `noted_redlines` を持つ `major` の行は、変えた行の外でも真 | — | — |
| `defer_holds`・`_held` | `noted_redlines` を持つ行を修正担当が `filed` で見送ると、`held_finding` の欠けに残り、承認ゲートの保留（`judged_findings(holds=True)`）にも載る | `not_applicable` の見送りは欠けにならない。番号の無い行の `filed` は今と同じく欠けにならない | — |
| スキーマ | `noted_redlines` の無い既存の記録と、`noted_redlines: ["C4"]` を持つ新しい記録が、どちらも追記と読み戻しの検証を通る | `noted_redlines` に番号の形でない文字列があると検証で落ちる | — |
| `review_recorded` | この変更の前の形で同じキー・同じ head の `defer: filed` の記録（`noted_redlines` 無し）がある PR を、同じ head で打ち直すと、`noted_redlines` 付きの記録が足され、承認資料に保留が載る | `noted_redlines` も含めて同じ記録なら足さない | — |
| `review_entry`・`_key_hold` | 設計 PR で `noted_redlines`（C4）を持つ行を `filed` で見送った記録を書き、承認ゲートがその記録を読み直すと、`_key_hold` が保留を返し、承認資料に載る。同じキーで後に直した記録を書くと、保留が解ける | 伏せた記録にも `noted_redlines` が書かれる。`noted_redlines` の無い `filed` の記録は保留にならない（今と同じ） | — |
| `_merged_parking` | 帰属を判定できない `code` の行は None（後回しの理由を返さず、修正へ残す） | — | — |

## 見送りの解き方と見送り済みの一覧

満たす決定: 決定 2、決定 3、設計文書の「入出力のコントラクト」の再掲の表、受け入れ条件 1・2

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `_skip_is_void` | `journal.py` | 変更 | `(row: dict[str, Any], named: Optional[str], mvv: Optional[str], case: Optional[str], head: Optional[str]) -> bool` | 出し直された見送り済みの指摘を判定し直すかを、番号と書き分けと head で決める |
| `FindingJournal.apply_fix` | `journal.py` | 変更 | `(self, items: Sequence[Any], handed: Sequence[fin.Handed], round_no: int, *, mvv: Optional[str] = None, head: Optional[str] = None) -> list[dict[str, Any]]` | 今の責務に加え、見送った行に `skipped_head`（`head`。None なら書かない）を書く |
| `FindingJournal._revive` | `journal.py` | 変更 | シグネチャは今のまま | 未解決へ戻すときに外す欄へ `skipped_head` を足す |
| `FindingJournal.skipped_entries` | `journal.py` | 変更（`skipped_texts` から名前と戻り値の型を変える） | `(self, mvv: Optional[str] = None) -> list[dict[str, Any]]` | 今回と同じ MVV で見送った指摘ごとに `{"text", "redlines", "skipped_head"}` を返す |
| `_fix_record` | `fixer.py` | 変更 | `(journal: FindingJournal, ref: store.StateRef, path: Path, handed: Sequence[fin.Handed], round_no: int, mvv: Optional[str] = None, head: Optional[str] = None) -> dict[str, Any]` | `head` を `apply_fix` へ渡す |
| `take_fix` | `fixer.py` | 変更 | シグネチャは今のまま | 最後のラウンドの記録の `head`（修正担当が読んだ head）を `_fix_record` へ渡す |
| `merge_fix` | `fixer.py` | 変更 | シグネチャは今のまま | 最後のラウンドの記録の `head` を `_fix_record` へ渡す（無ければ None） |
| `_enter_raised` | `drive.py` | 変更 | シグネチャは今のまま | `journal.enter` に `head=prep.head` を渡す |
| `review_prompt` | `reviewing.py` | 変更 | シグネチャは今のまま | 見送り済みの一覧の本文を指示の文字列に書かず、`_skipped_file` が書いたファイルのパスと読み方だけを書く。読み方は、番号と head の意味と、出し直しの規則である。一覧の指摘は原則として出し直さない。例外は 2 つで、番号の付く指摘は基準 5 の文（`mvv.reviewer`）の再掲の規則に従う。`answered_head` の付いた指摘（人が直さずに残すと回答した指摘）は、#5181 の `answer.reviewer` の規則に従う（承認済みの MVV の有無によらない） |
| `_skipped_line` | `reviewing.py` | 新設 | `(entry: Mapping[str, Any]) -> str` | 見送り済みの 1 件を「本文・見送った時の番号・見送った時の head」の 1 行にする |
| `_skipped_file` | `reviewing.py` | 新設 | `(run: ReviewingRun, round_no: int, entries: Sequence[Mapping[str, Any]]) -> Optional[Path]` | 見送り済みの一覧を `_skipped_line` で 1 件 1 行にし、資料のディレクトリのファイル（`run.input_path(round_no, SKIPPED_SUFFIX)`。`round<n>.skipped.txt`）へ書いてパスを返す。一覧が空なら書かずに None |

`skipped_head` は、修正担当が読んだラウンドの head（ラウンドの記録の `head`）にする。修正担当が自分のコミットで見送りの根拠を変えても、相手役はその head からの差分で確かめられる。修正の後のコミットを `skipped_head` にすると、修正担当のコミットの中身が相手役の確かめる差分から落ちる。

- `_skip_is_void`
  - 事後条件: 下の表の結果を返す。行が `answered` を持つときは偽（#5181 の照合が決める）
- `FindingJournal.skipped_entries`
  - 事後条件: `redlines` は `noted_redlines`、無ければ `redline_items`、どちらも無ければ空。`skipped_head` は行の値（無ければ空文字列）。並びは行の並びのまま
- `_skipped_line`
  - 事後条件: 番号と head は空なら書かない。1 行全体に `run_log.redact` を当てる（`_recheck_line` と同じ）
- `_skipped_file`
  - 事後条件: ファイルは、実行ごとに新しく作る資料のディレクトリ（`drive._Run.input_path` が `tempfile.mkdtemp` で作る。作った利用者だけが読める）にある。指示の文字列に入るのはこのパスだけで、本文は入らない
  - ファイルへ移す理由: 相手役への指示は、別のランタイムのプロセスの引数になる。これまでの一覧は、修正担当の見送りで閉じた行の本文だけを、指示の文字列に載せていた。この変更と #5181 では、`code` の行と、人が `keep` で見送った待つ番号の行の本文も載る。これらの本文には、差分から拾った認証情報や利用者のデータが入りうる。`run_log.redact` が伏せるのは、環境変数にある値と既知の形だけで、それ以外の値は残る。そこで、PR に既にあるコメント（`round<n>.remarks.txt`）と同じく、本文を資料のディレクトリのファイルに置き、プロセスの引数にはパスだけを渡す

### 処理の手順

`_skip_is_void` の判定表（上の行を先に当てる。「今の番号」は今回の報告の番号 `named`）:

| 条件 | 結果 |
| --- | --- |
| 行の終わり方が見送ったでない | 偽 |
| 行が `answered` を持つ | 偽 |
| 今の番号があり、書き分けが `run`・`fix`・無い・知らない値で、行が `redline` を持たない | 真（今と同じ） |
| 今の番号があり、書き分けが `code` で、今の番号が行の `redlines`（`noted_redlines` か `redline_items`）に無い | 真 |
| 今の番号があり、書き分けが `code` で、`head` が行の `skipped_head` と違う（`skipped_head` が無い・`head` が None を含む） | 真 |
| 今の番号があり、書き分けが `code` で、番号も head も同じ | 見送った MVV が今と違えば真、同じなら偽 |
| 今の番号が無い | 見送った MVV が今と違えば真、同じなら偽（今と同じ） |

真を返した行は `_revive` で未解決へ戻り、同じ `enter` の中の `_classify` が「行の分け方」の表で分け直す。書き分けが `code` の出し直しだけなら `code` の行として `major` 以上で固定して修正担当へ渡す。`run`・`fix`・無い・知らない値の出し直しなら `redline` の行として人の承認を待ち、重さは固定しない（`_classify` の事後条件の「待つ番号が 1 つ以上ある」）。

### 異常系の処理

| 関数 | 失敗 | 原因 | 検出する場所 | 扱い | 利用者に見える出力と終了コード | 後始末と再実行の可否 |
| --- | --- | --- | --- | --- | --- | --- |
| `take_fix`・`merge_fix` | 最後のラウンドの記録に `head` が無い | 11.0.54 までの状態を移したラウンド、`merge_fix` が足した空のラウンド | `store.last_round` の値の確かめ | 既定値で続ける（`skipped_head` を書かない） | 出力なし。その行への `code` の出し直しは head が違うとみなして見送りを解く | 再実行できる |

### 既存の部品の再利用

| 新設する関数 | 確かめた既存の部品 | 確かめた手段 | 結果 |
| --- | --- | --- | --- |
| `_skipped_line` | `reviewing._recheck_line`・`run_log.redact` | `grep -n "def _recheck_line\|redact" reviewing.py` | `_recheck_line` は確かめ直しの行の形（id と場所）を作るので、行の形には使えない。秘密を伏せる処理は同じ `run_log.redact` を使う |
| `_skipped_file` | PR のコメントのファイル（`reviewing.py` で `run.input_path(round_no, REMARKS_SUFFIX)` へ書く関数）・`drive._Run.input_path` | `grep -n "REMARKS_SUFFIX\|def input_path" reviewing.py drive.py` | 同じ作り（資料のディレクトリへ書いてパスを返す）にならう。資料のディレクトリは `input_path` が実行ごとに作るものを使う |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_skip_is_void` | 同じ head・同じ番号の `code` の出し直しは偽。違う head は真。`run` の出し直しは真 | `redlines` に無い番号の `code` の出し直しは真。番号の無い普通の見送りへの `C1`・`code` は真。`answered` を持つ行は偽 | `skipped_head` の無い行への `code` の出し直しは真 |
| `apply_fix` | 見送りで `skipped_head` が書かれ、直したでは書かれない | `head` が None なら書かない | — |
| `skipped_entries` | 本文・番号・head を返す | 番号の無い普通の見送りは `redlines` が空 | — |
| `_skipped_line` | 番号と head が 1 行に載る | 番号も head も無いときは本文だけ | 本文に含めた秘密の形の文字列が伏せられる |
| `_skipped_file`・`review_prompt` | 見送り済みの行が `round<n>.skipped.txt` に入り、指示の文字列にはそのパスが入る | 一覧が空ならファイルを作らず、指示に案内の行も無い | 既知の伏せ字の形に合わない値（例: 任意の文字列の認証情報）を本文に含めた見送りでも、その値が指示の文字列に入らない |

## 引き継ぎと記録のコメント

満たす決定: 決定 2、決定 4、受け入れ条件 7

### 関数の仕様

| 関数 | 保存先 | 種類 | シグネチャ | 責務 |
| --- | --- | --- | --- | --- |
| `Carried` | `prior_decide.py` | 変更 | 欄 `redline_case: Optional[str] = None`・`noted_redlines: Optional[Sequence[str]] = None`・`redline_cases: Optional[Mapping[str, Sequence[str]]] = None` を足す | 記録のコメントから戻した書き分け・品質の番号・待つ番号ごとの書き分けの集合を持つ |
| `_marks_of` | `prior_decide.py` | 変更 | シグネチャは今のまま | 隠しの欄の `redline_case`（`criteria_decide.redline_case_of` で読む）・`noted_redlines`（文字列の並び）・`redline_cases`（番号から書き分けの並びへの対応。書き分けは `run`・`fix`・`code`・`unknown` だけを残す）も返す |
| `_restore` | `journal.py` | 変更 | シグネチャは今のまま | 戻した行が品質の番号を持てば、`item` に `{"redline_case": "code"}` を与えて `_classify` へ渡す。待つ番号の行は、戻した `redline_cases` を行の `redline_cases` に戻す（`redline_items` に無い番号の鍵は捨て、鍵の無い番号は `["unknown"]`）。品質の番号と待つ番号のどちらも `items` に無ければ、今と同じく判定を外して偽 |
| `FindingJournal.merge_marks` | `journal.py` | 変更 | シグネチャは今のまま | 前の判定の品質の番号も重ね、`_classify` へ書き分けを渡す。閉じた行を未解決へ戻すのは、今と同じく待つ番号が今回初めて分かったときだけ（品質の番号では戻さない） |
| `MARKS` | `report_decide.py` | 変更 | `(MVV, PINNED, REDLINE_ITEMS, JUDGED, UNPINNED, REDLINE_CASE, NOTED, CASES)` | 隠しの欄に残す判定の欄 |
| `_finding_rows` | `report_decide.py` | 変更 | シグネチャは今のまま | `redline_case` が `code` の行の「指摘」のセルに、本文の後ろへ「（付いていた番号: C1・C4。<code_reason>）」を添える。`noted_redlines` を持っても `redline_case` が `code` でない行（#5181 で人が `fix` と回答した行）には、この理由の文を添えない（#5181 が人の回答と日付を根拠として添える） |
| `plain_row` | `mvv_decide.py` | 変更 | シグネチャは今のまま | `noted_redlines` を持ち、`mvv`・`redline` を持たず、NDF が作った指摘でない行も真 |

- `_restore`・`merge_marks`
  - 事後条件: 待つ番号を持っていた行は、戻した後も待つ側（決定 2）。`code` の行は、戻した後も `code` の行（受け入れ条件 7）
- `plain_row`
  - 事後条件: `judged_findings(holds=True)` が、修正担当が見送りの種別 `needs_user`・種別の無い・知らない値で見送った `code` の行を `plain` の保留として返す。`code` の行は `mvv` を持たないので、`judged_findings` の判定済みの枝には入らず、行が 2 回返らない

### 内部のデータと定数

| 名前 | 種類 | 保存先 | 既定値 |
| --- | --- | --- | --- |
| `REVIEW_CASE` | 定数（欄の名前） | `records/mvv_decide.py` | `"redline_case"` |
| `REVIEW_NOTED` | 定数（欄の名前） | `records/mvv_decide.py` | `"noted_redlines"` |
| `REDLINE_CASE`・`NOTED`・`CASES` | 定数（別名） | `report_decide.py` | `mvv_decide.REVIEW_CASE`・`mvv_decide.REVIEW_NOTED`・`mvv_decide.REVIEW_CASES` |
| `REVIEW_CASES` | 定数（欄の名前） | `records/mvv_decide.py` | `"redline_cases"`（`journal.CASES_BY_ITEM` はこの別名にする） |
| `SKIPPED_HEAD` | 定数（欄の名前） | `journal.py` | `"skipped_head"`（手元の状態ファイルだけに持ち、記録のコメントへ載せない） |
| `CASES_BY_ITEM` | 定数（欄の名前。`criteria_decide.REDLINE_CASES`（書き分けの 3 つの値）とは別の定数） | `journal.py` | `mvv_decide.REVIEW_CASES`（`"redline_cases"`）。待つ番号の行は、記録のコメントの隠しの欄にも載せる。状態ファイルを別の保存先で作り直しても、番号ごとの書き分けが戻り、#5181 の回答の対象と出し直しの照合（`carries_over`）が元の保存先と同じに働く。番号と書き分けの値だけで、指摘の本文や秘密を含まない |

欄の名前は `mvv_decide` が持ち、`report_decide`・`journal` はそれを読む（今の `REVIEW_REDLINE_ITEMS` と同じ向き）。`redline_cases` を記録のコメントへ載せるのは、載せないと、別の保存先で戻した待つ番号の行の書き分けが `unknown` になるためである。その保存先で人が回答した後、相手役が同じ操作を元どおり `run` と書き分けると、#5181 の `carries_over` は回答の対象（`unknown`）に無い書き分けとみなして回答を外し、同じ変更への回答を人に求め直す。`skipped_head` は記録のコメントへ載せない。今の隠しの欄は未解決の行だけを載せ、見送った行を載せないためである。

### ログと記録の出力

| 関数 | 出すもの | レベルまたは書き先 | 出さないもの |
| --- | --- | --- | --- |
| `_finding_rows` | `code` の行の付いていた番号と理由の文 | PR の記録のコメントの表 | 相手役が書いた自由記述の理由（理由は値で決まる文だけ） |
| `open_block`（`_open_item` が `MARKS` を読む） | `redline_case`・`noted_redlines`・`redline_cases` | 記録のコメントの隠しの欄 | `skipped_head` |

### 単体テストの観点

| 関数 | 正常 | 境界値 | 異常 |
| --- | --- | --- | --- |
| `_marks_of` | 隠しの欄の `redline_case: "code"` と `noted_redlines: ["C1"]` を返す。`redline_cases: {"C4": ["run"]}` を返す | — | 知らない値の `redline_case` は None、並びでない `noted_redlines` は None。対応でない `redline_cases` は None で、知らない書き分けの値は捨てる |
| `_restore`（書き分けの引き継ぎ） | `run` と書き分けた C4 の待つ行を、別の `--state-dir` で記録のコメントから戻すと、行の `redline_cases` が `{"C4": ["run"]}` | 隠しの欄に `redline_cases` が無い（この変更の前の記録のコメント）と `["unknown"]` | — |
| `_restore` | 記録のコメントから戻した `code` の行が `code` のまま | 戻した `redline` の行に後で `code` の出し直しが来ても `redline` | 品質の番号が今の MVV の項目に無ければ判定を外して偽を返し、呼び手の `FindingJournal.carry` が結果 JSON の `warnings` に「引き継いだ指摘 <id> の mvv が承認済みの MVV の項目に無いので、普通の指摘として扱った」を足す（今の `_unknown_items` の文） |
| `_finding_rows` | `code` の行の指摘のセルに番号と理由の文 | 品質の番号の無い行は今と同じ。`noted_redlines` を持ち `redline_case` の無い行には理由の文を添えない | — |
| `plain_row` | `needs_user` で見送った `code` の行で真 | `mvv` に `Value 5` を持つ品質の番号つきの行は偽（判定済みの枝で返る） | — |
