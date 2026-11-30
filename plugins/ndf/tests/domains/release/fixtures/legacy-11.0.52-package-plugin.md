# リリースの承認資料（production）

提示したコミット: `aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`

## 届き方
- 届き方: パッケージ・プラグイン: タグと GitHub Release を作り、パッケージの登録先やマーケットプレイスから利用者が取得する
- ndf プラグイン（Claude Code・Codex）（自動）: .github/workflows/release-cd.yml（main へのマージでタグと GitHub Release を作る）
- GitHub Pages のインストーラ（自動）: pages.yml（main へのマージで公開する）

## バージョン
- ndf: 11.0.52 → 11.0.53（範囲の起点 cccccccccccc）

## 含む PR
- #4800 リリースの例（CI 3/3）

## 検査の結果
- 含む PR の CI: すべて通った

## 利用者向けの変化
- 利用者向けの変化なし（リリース対象のファイルの変化が 0 件）

## 指示書と設定の変化
- 無し
