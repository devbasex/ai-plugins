# 用語集: NDF の Google Workspace の操作（`ndf-google-workspace`）

この文書は `docs/glossary/glossary.json` から作る。手で直さない。索引は `docs/glossary.md` にある。

google-workspace の Skill が Google Workspace（Drive・Docs など）を操作するときの語

| 語 | 識別子 | 意味 | 廃止した語 | 廃止した識別子 | SSOT |
| --- | --- | --- | --- | --- | --- |
| gws | — | Google Workspace CLI（npm の @googleworkspace/cli）。Google の公式サポート外の CLI で、公式の gwscli が無く gws しか無い環境の Google Workspace の操作に使う | — | — | `docs/ndf/detail/external-services.md` |
| gws の状態 | — | google-workspace の確認のスクリプト（gws-check.py）が返す 4 つの値（authenticated / missing / unauthenticated / uninstallable）。状態ごとに次の手が 1 つに決まる | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-google-workspace-gws.md` |
| 導入の同意のフラグ | — | gws の確認の引数 --install。利用者が gws の導入に同意したことを示し、付いたときだけ npm で全体インストールする | — | — | `https://github.com/devbasex/ai-plugins/blob/8f14307d3537361843ffc2c550a2ce3ecea8b7fe/docs/specifications/ndf-next-gws-subcommands.md` |
| gwscli | — | Google の公式の Google Workspace CLI（npm の @googleworkspace/gwscli）。`document-systems` の Google Workspace の操作の既定の CLI で、コミュニティーの gws とは別のもの | — | — | `plugins/ndf/skills/document-systems/references/google-workspace.md` |
| 戻り先の URL | — | OAuth の許可の後にブラウザが移る URL（redirect_uri に認可コードと state が付いたもの）。`127.0.0.1` へ戻る形のログインでは、利用者がアドレス欄から会話に貼り、AI が照らして渡す | — | — | `plugins/ndf/skills/url-login/SKILL.md` |
