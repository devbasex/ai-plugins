`ndf supervisor` が、このリポジトリで衝突しやすい文書を見つけた。並行する PR が同じ文書を変えてもマージで衝突しないよう、断片に分けて管理する形へ切り替える。

## 切り替える文書

直近 {days} 日に {base} へ入った PR のうち {pulls} 本以上が変えたか、`ndf run` が {conflicts} 件以上の Issue で衝突した文書である。

| 文書 | 変えた PR | 衝突した Issue | 切り替え方 |
| --- | --- | --- | --- |
{rows}
{later}
## 行うこと

1. {mode}
2. 「断片へ分ける」の文書は、`ndf records docs split <文書>...` で分ける。分けられないと返った文書は、理由を PR に書いて元のまま残す。文の中身はこの PR で直さない
3. 「語の断片の保存先を決める」の文書は用語集の元データで、`.ndf/glossary.json` に `terms_dir`（1 語 1 ファイルの保存先。元データと同じディレクトリの `terms` など）を足す。元データに既にある語は移さない
4. 分けた文書のパスを読むもの（検査の対象・CI・スクリプト。`.ndf/glossary.json` の `check` も）が、断片（`docs/<対象>/fragments/`）でも同じ働きをするように直す
5. `ndf settings upgrades --done split-docs` で、対応の項目に済んだと記録する（断られたら、理由を PR に書いて残す）

文書の中身・リンク先のパスは変えない。

## 受け入れ条件

- [ ] 上の表の文書が断片で管理されているか、分けない理由が PR にある
- [ ] `ndf records docs build --check` が通り、組み立てた文書が分ける前の文書と同じである
- [ ] ふだんの PR が、組み立てた文書を変えずに断片だけを変えられる

## 行わないとき

`.ndf/project.json` の `workflow.split_docs` で選ぶ。`{{"enabled": false}}` はリポジトリの全体で行わず、`{{"exclude": ["docs/app/design.md"]}}` はその文書だけを外す（`:(glob)` のパターン）。設定を `{base}` へ入れてから、この Issue を閉じる。
