# 用語集: playwright-kit のテスト計画（`playwright-kit`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

探索的テストとテスト設計技法の語。page role・oracle・HTSM など業界の定訳をそのまま使う

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| page role | — | ページの機能的な役割（LP / list / item / edit / form など）。URL や SEO の構造とは別 | — | — | `plugins/playwright-kit/skills/playwright-planning/docs/README.md` |
| oracle | — | 不具合だと判定する根拠（仕様・過去版・標準・ユーザーの期待・内部の一貫性など） | — | — | `plugins/playwright-kit/skills/playwright-planning/docs/README.md` |
| FEW HICCUPPS | — | oracle の 11 の軸（Familiarity, Explainability, World, History ほか） | — | — | `plugins/playwright-kit/skills/playwright-planning/docs/README.md` |
| HTSM | — | テスト戦略を Mission / Environment / Product Elements / Quality Criteria の 4 つで組む Heuristic Test Strategy Model | — | — | `plugins/playwright-kit/skills/playwright-planning/docs/README.md` |
| SFDIPOT | — | Product Elements の 7 因子（Structure / Function / Data / Interfaces / Platform / Operations / Time） | — | — | `plugins/playwright-kit/skills/playwright-planning/docs/README.md` |
| EP / BVA | — | 同値分割（Equivalence Partitioning）と境界値分析（Boundary Value Analysis） | — | — | `plugins/playwright-kit/skills/playwright-planning/docs/README.md` |
| nd-browser | — | nd-factory のセッションのコンテナにあるコマンド。会話を開いている PC の Chrome に、nd-factory の拡張機能を通してつなぐ。利用者が 1 回許可すれば、nd-factory 自身などの開けないページを除き、どのサイトも、開いているどのタブも操作できる | — | — | `plugins/ndf/skills/chrome-cdp/references/nd-browser.md` |
| ホストキー | — | SSH のサーバーが持つ公開キー。接続先が記録した機械と同じかを検証するのに使う。IP が変わる相手は `HostKeyAlias` の別名に結びつけて記録し、`StrictHostKeyChecking=yes` で違うキーの相手を拒む | — | — | `plugins/ndf/skills/chrome-cdp/references/wsl-ssh-route.md` |
| 未検査 | — | 自動の検査・計測の対象なのに、行えなかった状態。理由を付けて report.md と端末の要約に出し、テストの合否には数えない。検査して違反が無かったことや、検査の対象でないことは含まない | — | — | `plugins/playwright-kit/skills/playwright-kit-ops/playwright_kit/pytest_report.py` |
| 踏み台 | — | 開発コンテナから、直接は届かない機械へ SSH でつなぐときに経由する機械（bastion）。chrome-cdp の経路 C では Docker のホストが踏み台になり、`ProxyCommand` の `ssh -W` で WSL の sshd へ届く | — | — | `plugins/ndf/skills/chrome-cdp/references/wsl-ssh-route.md` |
