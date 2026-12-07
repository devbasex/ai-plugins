# 工程「要求と受け入れ条件」: まとめ用の Issue の要求仕様書 1 本で工程を終え、同じスプリントのまま先へ進める（#5140）

元の Issue: https://github.com/devbasex/ai-plugins/issues/5140

## 何が起きたか

NDF でスプリントを流すと、最初の工程「要求と受け入れ条件」で、要求仕様書を書く AI（作業の担当。worker）は手順どおりに作業を終えた。それでも、工程の出力の検査に断られて先へ進めなかった。

作業の担当は、要求と受け入れ条件が同じ Issue が複数あると判断した。手順書（[requirements-design の手順 7a](../plugins/ndf/skills/requirements-design/SKILL.md) ）と作業への指示のとおり、まとめ用の Issue を起票し、その番号の要求仕様書を 1 本だけ書いた。ところが工程の出力の検査は、スプリントの Issue ごとに要求仕様書があることを求め、まとめ用の番号の要求仕様書を断った。

これは 2026-12-02 から 2026-12-07 までに 5 回起きた（NDF 11.2.1〜11.3.3）。そのたびに、スプリントを進める AI（conductor）が次の手当てをした。

1. まとめ用の番号でスプリントの行を足す（`ndf lanes row carry`）
2. 元の行のステートマシンを中止する
3. 足した行で、要求の工程を最初からやり直す

まとめ用の Issue を作ったスプリントは、毎回、最初の工程を 1 回捨てている。

## 種類

機能追加（手順書は要求の工程の中でまとめ用の Issue を作るよう求めるが、工程の出力の約束はスプリントの Issue ごとの要求仕様書だけを受ける。その約束に、まとめ用の番号の要求仕様書を受ける形を足すため。Issue の種類のラベルは `bug` のままにする）

## 今の姿

要求仕様書と Issue は 1 対 1 である。同じ要求仕様書で扱える Issue が複数あれば、まとめ用の Issue を 1 件起票し、その番号で要求仕様書を 1 本だけ書く。まとめ用の Issue の本文の 1 行目は `まとめ: #7 #8` の形で、この行がまとめた Issue の一覧の正である。この決まりは手順書（[requirements-design の手順 7・7a](../plugins/ndf/skills/requirements-design/SKILL.md) ）と確定仕様（[ndf-requirements-doc-as-source.md の「まとめ用の Issue」](../docs/specifications/ndf-requirements-doc-as-source.md) ）にある。確定仕様は「コードは足していない」と書いている。

確定仕様は、まとめ用の Issue を作る時点を 2 つに分けている。

| 時点 | 確定仕様の扱い |
| --- | --- |
| 計画を組むとき | まとめ用の番号を作業の対象にし、元の Issue は計画に書かない |
| スプリントを始めた後 | conductor が元の Issue のレーンを止め、項目をまとめ用の番号に置き換える |

一方、手順書の手順 7a と作業種別 `requirements` の起動指示は、要求の工程の作業の担当に、工程の中でまとめ用の Issue を起票させる。手順書は、工程の中での起票を「始めた後」の扱いとは書いていない。

**工程の出力の検査は、スプリントを作ったときの Issue の番号だけから、受けるパスを決める。** 検査（[requirements_stage.py](../plugins/ndf/src/ndf/progress/requirements_stage.py) の `recorded_docs`）は、スプリントの Issue ごとの `issues/issue-<番号>-requirements.md` だけを受ける。それ以外のパスと、欠けたパスを断る。まとめ用の Issue の本文の 1 行目は、どこからも読まれない。

**Issue ごとに要求仕様書を書いても通らない。** 要求仕様書の読み込み（[requirements_decide.py](../plugins/ndf/src/ndf/core/requirements_decide.py) の `parse_doc`）は、`元の Issue:` の行がファイル名の番号の 1 件だけであることを求める。そのため、同じ要求を Issue の数だけコピーするしかない。コピーは、手順 7a の「元の Issue には要求仕様書を作らない」に反する。

## 何を足すか・変えるか

| | 今 | 足した後 |
| --- | --- | --- |
| 工程の出力の検査が受けるパス | スプリントの Issue ごとの要求仕様書のパスだけ | まとめ用の Issue の 1 行目が挙げる Issue については、まとめ用の番号の要求仕様書のパス 1 本 |
| 工程を終えた後の工程が使う Issue の番号 | スプリントを作ったときの番号のまま | まとめた Issue の代わりに、まとめ用の番号を使う |
| 工程の中でまとめたときの conductor の手当て | 行を足し、ステートマシンを中止して、要求の工程からやり直す | 手当ては不要。同じステートマシンのまま次の工程へ進む |

## 今の利用者への影響と互換

- NDF でスプリントを流す人と conductor は、工程の中でまとめ用の Issue が作られても、行を足し直さずに済む
- 今受けている出力（スプリントの Issue ごとのパス）は、足した後も受ける。まとめ用の Issue を作らないスプリントの動きは変わらない
- 確定仕様の「スプリントを始めた後」の扱いと手順書の手順 7a は、足した動きに合わせて書き直す対象になる

## 事象

まとめ用の Issue #5138 の要求仕様書 1 本を出力に渡すと、検査は次のとおり断った（2026-12-02、NDF 11.2.1）。

```
$ ndf progress check sprint:2cea9b46d998:p9-lmac-r1-06afc4860739 要求と受け入れ条件 --output <出力>
requirements_docs: 対象の Issue の要求仕様書でないパス issues/issue-5138-requirements.md;
requirements_docs: 要求仕様書のパスが無い: issues/issue-5090-requirements.md;
requirements_docs: 要求仕様書のパスが無い: issues/issue-4805-requirements.md
```

2026-12-06（NDF 11.3.1）と 2026-12-07（NDF 11.3.3）にも、`ndf progress finish` と `ndf progress check` で同じ形の断りが出た。

## 期待する結果

まとめ用の Issue を作ったスプリントでも、工程「要求と受け入れ条件」はまとめ用の番号の要求仕様書 1 本で完了し、同じステートマシンのまま次の工程へ進む。

## 再現手順

1. 要求と受け入れ条件が同じ Issue A・B を渡して、`ndf progress new <名前> --mode standard --issues <A> <B>` の後に `ndf progress next` を打つ
2. 作業の担当が手順 7a に従ってまとめ用の Issue C を起票し、`issues/issue-<C>-requirements.md` を書く
3. 工程の出力の検査が、上の「事象」の形で断る

作業の結果がパスの一覧を工程へ渡せない不具合（[#4974](https://github.com/devbasex/ai-plugins/issues/4974) ）が重なると、先に「文脈のキー requirements_docs が無い」が出る。そのときは、出力を手で渡すと上の形で断られる。報告された 5 回は、すべてこの形で止まった。

## 環境

- 観測したバージョン: NDF 11.2.1・11.2.2・11.3.1・11.3.3
- 検査の箇所が変わっていないことを確かめたバージョン: NDF 11.3.5（コミット 7c143e01e）
- Claude Code、Linux

## なぜ困るか

- **手順に従った作業が、どの書き方でも工程を通らない。** まとめて 1 本で書けば検査が断り、Issue ごとに書けば同じ要求をコピーすることになる。作業の担当には、通る書き方が無い
- **工程の中でまとめたスプリントは、最初の工程を必ず 1 回捨てる。** 6 日間で 5 回起き、そのたびに要求仕様書を書く時間と費用がもう 1 回かかった
- **conductor が前例の手当てを知っていないと先へ進めない。** 行を足し、ステートマシンを中止し、行を終える操作を、毎回手で行っている。MVV の Value 3「同じ手当てが繰り返されたら、まずその手順そのものを無くす」に反する
- 同じ原因の Issue をまとめて渡すほど起きやすい。棚卸しで同じ原因の Issue を 1 本のスプリントへ集めるほど、最初の工程で止まる

## 目的

- 手順 7a に従った作業が、そのまま工程「要求と受け入れ条件」を終えられるようにする（手順書と検査の食い違いを無くし、作業の担当が通る書き方を持つため）
- 工程の中でまとめた後も、同じスプリントを止めずに続けられるようにする（最初の工程を捨てるやり直しと、conductor の手当てを無くすため）

## 対象範囲

含む:

- 工程の出力の検査が、まとめ用の番号の要求仕様書を受けること
- 工程を終えた後の工程（作業場所の用意・設計・実装・受け入れ条件の確認の記録）が、まとめた Issue の代わりにまとめ用の番号で進むこと
- 確定仕様と手順書の「スプリントを始めた後にまとめた場合」の扱いを、足した動きに合わせること

含まない:

- 作業の結果がパスの一覧を工程へ渡せない不具合（[#4974](https://github.com/devbasex/ai-plugins/issues/4974) で扱う。作業の結果の受け取り方が原因で、この Issue とは別の原因である）
- 計画を組むときのまとめ方（確定仕様の今の扱いのまま。計画の側の検査は足さないと確定仕様で決めている）
- まとめ用の Issue を作るかの判断の基準と、本文の書式（手順 7a のまま）
- まとめた元の Issue を閉じる手順（[progress-tracking の「まとめ用の Issue を閉じた後」](../plugins/ndf/skills/progress-tracking/SKILL.md) のまま）

## 前提

- 前提 1: まとめた Issue の一覧は、まとめ用の Issue の本文の 1 行目 `まとめ: #A #B` だけから読む（確定仕様がこの行を一覧の正と定めているため）
- 前提 2: まとめ用の Issue は、スプリントと同じリポジトリに起票されている（手順 7a が同じリポジトリへの起票を求めているため）

## 受け入れ条件

- [ ] 1. スプリントの Issue が A・B で、本文の 1 行目が `まとめ: #A #B` のまとめ用の Issue C があるとき、出力のパスが `issues/issue-<C>-requirements.md` の 1 本なら、`ndf progress check` は断らない。工程は完了し、`ndf progress show` の記録にそのパスと SHA-256 が載る
- [ ] 2. スプリントの Issue が A・B・D で、C が A・B をまとめ、D は単独のとき、C と D の 2 本のパスで工程が完了する
- [ ] 3. C の 1 行目がスプリントの Issue の一部しか挙げない（例: `まとめ: #A #X` で B が無い）とき、B の要求仕様書のパスが出力に無ければ、今と同じく `要求仕様書のパスが無い: issues/issue-<B>-requirements.md` で断る
- [ ] 4. 1 行目が `まとめ:` の形でない Issue の番号のパスは、スプリントの Issue でなければ、今と同じく `対象の Issue の要求仕様書でないパス` で断る
- [ ] 5. 出力に C の要求仕様書と、C がまとめた A の要求仕様書の両方があるときは断り、理由に A が C にまとめられていることを示す
- [ ] 6. C の本文を読めない（GitHub に届かない・Issue が無い）ときは、工程を完了にせず、読めなかった番号と理由を示して止まる
- [ ] 7. 受け入れ条件 1 で工程が完了した後、同じステートマシンの作業場所の用意（`ndf progress move-requirements`）が、C の要求仕様書を worktree へ移す
- [ ] 8. 受け入れ条件 1 の後、設計・実装・受け入れ条件の確認の記録の工程が、A・B の代わりに C の番号で要求仕様書を読み、記録を書く。conductor が行を足したりステートマシンを中止したりしなくても、設計承認ゲートまで進む
- [ ] 9. スプリントを閉じるとき、A・B はスプリントの Issue として自動では閉じられない。A・B は、C の確認の記録で直ったことを conductor が確かめてから閉じる今の手順のまま扱われる
- [ ] 10. まとめ用の Issue を作らないスプリントでは、今と同じく Issue ごとのパスだけを受け、欠けたパスと余分なパスを断る（退行しない）
      前提の確認: `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/test_requirements_stage.py -q -n 4 -k "refuses_an_output_without_the_path_of_each_issue or records_each_path_with_its_sha256 or check_on_the_requirements_stage_refuses or finish_refuses_requirements"` → 6 件が通る（NDF 11.3.5、2026-12-07）

## 影響

| 対象 | 影響 |
| --- | --- |
| 公開インタフェース | 変わる。`ndf progress check`・`ndf progress finish`・工程を流すプランが受ける要求仕様書のパスが広がる。今受けている出力は引き続き受けるので、互換はある |
| 重さ | 工程の中でまとめ用の Issue を作ったスプリントは、最初の工程から先へ進めない。回避の手段は、conductor がまとめ用の番号で行を足し（`ndf lanes row carry`）、元のステートマシンを中止して行を終えること。要求の工程を 1 回やり直す時間と費用がかかる |
| データ | 記録の形を変えるかは設計で決める。今の記録（スプリントの Issue ごとのパスと SHA-256）を読む処理は、そのまま読める必要がある |
| 既存の振る舞い | 工程の出力の検査と、工程を終えた後に Issue の番号を使う工程（作業場所の用意・設計・実装・受け入れ条件の確認の記録・スプリントを閉じる手順）。確定仕様と手順書の「スプリントを始めた後にまとめた場合」の扱い |

## 用語

| 用語 | 意味 |
| --- | --- |
| まとめ用の Issue | 同じ要求仕様書で扱える複数の Issue をまとめるために起票する Issue。本文の 1 行目が `まとめ: #A #B` の形 |
| 要求仕様書 | Issue の報告をもとに要求と受け入れ条件を書いたファイル `issues/issue-<番号>-requirements.md` |
| 作業 | supervisor か工程が worker に任せる 1 回の仕事。ここでは要求仕様書を書く仕事 |
| conductor | スプリントを進める AI。工程を流し、止まった工程の手当てをする |

## ドメインイベント

| # | イベント | 引き金 | 失敗したとき | 順序の前提 |
| --- | --- | --- | --- | --- |
| E1 | スプリントを Issue A・B で作った | `ndf progress new` | — | — |
| E2 | 作業の担当が A と B の要求が同じだと判断し、まとめ用の Issue C を起票した | 工程「要求と受け入れ条件」の作業 | 起票できなければ作業の担当は判断を求めて返す（今の振る舞い） | E1 |
| E3 | 作業の担当が C の要求仕様書を書き、出力に C のパスを並べた | E2 | パスを並べ忘れたとき → [#4974](https://github.com/devbasex/ai-plugins/issues/4974) の扱い | E2 |
| E4 | 工程が C の 1 行目を読み、A・B がまとめられていることを確かめた | 工程の出力の検査 | 読めない → 受け入れ条件 6。A・B の一部しか挙げない → 受け入れ条件 3 | E3 |
| E5 | 工程が C のパスと SHA-256 を記録し、以後の工程が使う番号を C にした | E4 | 同じ要求の 2 本が並ぶ → 受け入れ条件 5 | E4 |
| E6 | 作業場所の用意が C の要求仕様書を worktree へ移した | 次の工程の開始 | 今の `ndf progress move-requirements` の扱い | E5 |
| E7 | 設計・実装・受け入れ条件の確認が C の番号で進んだ | 各工程の開始 | 各工程の今の扱い | E6 |
| E8 | スプリントを閉じるとき C を閉じ、conductor が A・B を確かめて閉じた | 最終工程の後 | 直っていない元の Issue は開いたままにし、C の 1 行目から外す（今の手順） | E7 |

## 検証手段

| 項目 | 手段 |
| --- | --- |
| テスト | `uv run --frozen --project . --all-extras pytest plugins/ndf/tests/progress/test_requirements_stage.py plugins/ndf/tests/core/test_requirements_docs.py -q -n 4` |
| 静的解析・型検査 | `uv sync --frozen --all-extras --group lint` の後に `bash scripts/check-lint.sh` |
| 手動確認 | リリースの後、conductor が、要求と受け入れ条件が同じ Issue を 2 件含む `standard` のスプリントを 1 本流す。工程の中でまとめ用の Issue が作られても、行を足さずに設計承認ゲートまで進むことを、`ndf progress show` の記録で見る |

## リリース後の確認の計画

| 条件 | 経路を動かすバージョン | 確かめる時点 |
| --- | --- | --- |
| 8. まとめ用の番号で、行を足さずに設計承認ゲートまで進む | 配ったバージョン | このリリースの後 |

## 起票者の推定

| # | 条件 | 推した出所 | この要求での扱い |
| --- | --- | --- | --- |
| S1 | 工程は、まとめ用の番号の要求仕様書 1 本で通る | Issue の本文の「期待する結果」（作業への指示文と手順 7a から起票者が推した） | 受け入れ条件 1・2 |
| S2 | まとめ用の Issue の 1 行目がスプリントの Issue をすべて覆っていれば受ける | Issue の本文の「期待する結果」の「たとえば」 | 前提 1、受け入れ条件 1・3 |
| S3 | 工程を終えた後は、まとめた Issue の代わりにまとめ用の番号で進む | 要求を書いた担当が、確定仕様の「計画」の行（元の Issue の番号を置き換える）と手順 7a（設計・実装・受け入れ条件の確認の記録もまとめ用の番号で行う）から推した。A・B を残す形では、設計の工程が A・B の要求仕様書を探して止まる | 受け入れ条件 7・8 |
| S4 | まとめ用の番号の要求仕様書と、まとめた Issue の要求仕様書を同時に受けない | 要求を書いた担当が、手順 7a の「元の Issue には要求仕様書を作らない」から推した | 受け入れ条件 5 |

## リクエスト（原文）

Issue の本文は、起票した AI（conductor）が不具合の報告と再発の記録として書いた（Issue の作成者は利用者のアカウントだが、本文の書き方と経緯から起票者と決めた）。本文が引く作業への指示文の書き手は、AI の起動指示である。利用者の指示の原文は含まれない。

<details>
<summary>Issue #5140 の本文</summary>

> ## 事象
>
> 2026-12-02 22 時台（JST）、計画 p9 のレーン lmac の行 r1（#5090・#4805 のスプリント）で、工程「要求と受け入れ条件」が先へ進めなくなった。
>
> 作業は `requirements-design` の手順 7a に従った。2 件の要求と受け入れ条件が同じだと判断して、まとめ用の Issue #5138 を起票し、要求仕様書を `issues/issue-5138-requirements.md` の 1 本だけ書いた。作業への指示文にも「同じ要求仕様書で扱える課題が複数あれば手順 7a のまとめ用の Issue を起票し、その番号の要求仕様書を 1 本だけ書く」と書かれていた。
>
> ところが工程の出力の検査（`ndf.progress.requirements_stage.recorded_docs`）は、スプリントの課題ごとに `issues/issue-<番号>-requirements.md` があることを求め、まとめ用の番号のパスを断る。
>
> ```
> $ ndf progress check sprint:2cea9b46d998:p9-lmac-r1-06afc4860739 要求と受け入れ条件 --output <出力>
> requirements_docs: 対象の Issue の要求仕様書でないパス issues/issue-5138-requirements.md;
> requirements_docs: 要求仕様書のパスが無い: issues/issue-5090-requirements.md;
> requirements_docs: 要求仕様書のパスが無い: issues/issue-4805-requirements.md
> ```
>
> 課題ごとに要求仕様書を書いても通らない。`parse_doc`（`ndf.core.requirements_decide`）は要求仕様書と Issue を 1 対 1 とし、ほかの番号の「元の Issue」の行を持つ要求仕様書を断る。そのため、同じ要求を 2 本に写すしかない。
>
> ## 期待する結果
>
> まとめ用の Issue を作ったスプリントでも、工程「要求と受け入れ条件」がまとめ用の番号の要求仕様書 1 本で通る。たとえば、まとめ用の Issue の 1 行目 `まとめ: #5090 #4805` が、スプリントの課題をすべて覆っていれば受ける。
>
> ## 再現手順
>
> 1. 要求と受け入れ条件が同じ課題を 2 つ渡して `ndf progress new <名前> --mode standard --issues <A> <B>` → `ndf progress next`
> 2. 作業が手順 7a でまとめ用の Issue <C> を起票し、`issues/issue-<C>-requirements.md` を書く
> 3. 工程が出力の検査で断られる（#4974 で `outputs` が落ちることと重なると「文脈のキー requirements_docs が無い」と出る。`outputs` を手で写しても上のとおり断られる）
>
> ## 環境
>
> NDF 11.2.1、Claude Code、Linux。ステートマシン `sprint:2cea9b46d998:p9-lmac-r1-06afc4860739`。
>
> ## 影響
>
> 同じ根本原因の課題をまとめて渡したスプリントは、最初の工程から先へ進めない。指示（Skill の手順 7a と作業の指示文）に従った作業が、検査で必ず断られる。
>
> ## 由来
>
> #5090・#4805 のスプリントの実行で見つけた。このスプリントの範囲（macOS で relay を動かすこと）の外である。即時修正は見送った。直すと工程の出力の規約（`recorded_docs` が受けるパス）を変えるため、即時修正の条件 2 を満たさない。
>
>
>
>
> ## 再発（2026-12-03 22 時台 JST、NDF 11.2.2、#5185・#5181 のスプリント）
>
> - 計画 p9 のレーン lholdline の行 r1（ステートマシン `sprint:2cea9b46d998:p9-lholdline-r1-0f12968b3d99`）で、要求から開き直した 2 回目の工程「要求と受け入れ条件」（`run-1084e3f20dfcdd066f62ea9242547a01`）が同じ形で止まった
> - 作業は手順 7a でまとめ用の Issue #5204 を起票し、要求仕様書を `issues/issue-5204-requirements.md` の 1 本だけ書いて、前の試行の `issue-5185-requirements.md`・`issue-5181-requirements.md` を消した。作業の結果（`requirements.result.json`）には `outputs.requirements_docs` があったが、工程の記録では #4974 の形で `outputs` が落ちて `bad_report` になった
> - 回避: lmac の前例に倣い、`ndf lanes row carry p9 lholdline r1 --issues 5204` で次の行 r2 を足し、r1 のステートマシンを中止して行を cancelled で終えた。r2 は #5204 だけで新しいステートマシンを作るので、検査に通る
>
>
> ## 再発（2026-12-06 21 時台 JST、NDF 11.3.1、#4350・#4182・#4183・#4285・#4294 のスプリント）
>
> - 計画 p9 のレーン lcrinput の行 r1（ステートマシン `sprint:2cea9b46d998:p9-lcrinput-r1-91eacfd1d05f`）で、工程「要求と受け入れ条件」が同じ形で止まった
> - 作業は手順 7a でまとめ用の Issue #5304（#4350 #4182 #4183 #4294）を起票し、要求仕様書を `issues/issue-5304-requirements.md` の 1 本にした。#4285 は単独で `issues/issue-4285-requirements.md` を書いた。作業が判断を求めて止まり、回答の後に #4974 の形で `requirements_docs` が無く `bad_report` になった。`ndf progress finish` で出力を手で渡すと、上と同じく「対象の Issue の要求仕様書でないパス issues/issue-5304-requirements.md」と元の 4 件のパスの欠けで断られた
> - 回避: 前例に倣い、`ndf lanes row carry p9 lcrinput r1 --issues 5304 4285` で次の行 r2 を足し、r1 のステートマシンを中止して `ndf lanes row end --outcome cancelled` で行を終えた
> - 3 回目の再発で、まとめ用の Issue を作るスプリントは毎回、最初の工程で行を 1 つ捨てている
>
>
>
> ## 再発（2026-12-07 07 時台 JST、NDF 11.3.3、#4634・#4716・#4163 のスプリント）
>
> - 計画 p9 のレーン lrefstep の行 r1（ステートマシン `sprint:2cea9b46d998:p9-lrefstep-r1-da49d2b2c7e0`）で、工程「要求と受け入れ条件」が同じ形で止まった
> - 作業は手順 7a でまとめ用の Issue #5335（#3890 #4163）を起票し、要求仕様書を `issues/issue-5335-requirements.md` の 1 本にした。#4634・#4716 は単独で書いた。作業の結果（`requirements.result.json`）には `outputs.requirements_docs` があったが、工程の記録では #4974 の形で `bad_report`（文脈のキー requirements_docs が無い）になった
> - 回避: 前例に倣い、`ndf lanes row carry p9 lrefstep r1 --issues 4634 4716 5335` で次の行 r2 を足し、r1 のステートマシンを中止して `ndf lanes row end --outcome cancelled` で行を終えた
> - 4 回目の再発
>
>
>
> ## 再発（2026-12-07 9 時台 JST、NDF 11.3.3、#4558・#5055・#4261・#5012・#4542 のスプリント）
>
> - 計画 p9 のレーン llanefix の行 r1（ステートマシン `sprint:2cea9b46d998:p9-llanefix-r1-f59679c37e64`）で、工程「要求と受け入れ条件」が同じ形で止まった
> - 作業は手順 7a でまとめ用の Issue #5350（#5012 #4542）を起票し、要求仕様書を `issues/issue-5350-requirements.md` の 1 本にした。ほかの 3 件は課題ごとに書いた。作業の結果には `outputs.requirements_docs` があったが、工程の記録では「文脈のキー requirements_docs が無い」で `bad_report` になった。`ndf progress check` に出力を手で渡すと、「対象の Issue の要求仕様書でないパス issues/issue-5350-requirements.md」と、#5012・#4542 のパスの欠けで断られた
> - 回避: 前例に倣い、`ndf lanes row carry p9 llanefix r1 --issues 4558 5055 4261 5350` で次の行 r2 を足し、r1 のステートマシンを中止して `ndf lanes row end --outcome cancelled` で行を終えた
> - 4 回目の再発

（書き手: 起票者、日付: 2026-12-02。再発の記録は追記した日付をそれぞれの見出しに持つ）

</details>
