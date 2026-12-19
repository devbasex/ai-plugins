次の Issue の実装と設計の差分をレビューし、指摘を決まった形で返してください。ファイルは変えずに、読むだけにしてください。

- 作業場所: {worktree}
- 差分: 下の「差分」に載せた（Issue #{number} の実装と、書き直した文書）。Bash は使えない。ファイルの中身は Read・Grep・Glob で読む
- 指摘にするのは、次の 5 つの観点で、検証用の環境の外に害が出るものだけ: 秘密・権限・承認の経路（secrets_permissions_approval）、外部への公開（external_exposure）、データの移行と保存の形（data_migration_storage）、公開したコントラクト（public_contract。今の使い方が動かなくなる変え方）、内部統制に関係する所（internal_control）{rules}
- ほかの観点（文の読みやすさ・命名・書き方の好み・テストの足りなさ）は指摘にしない。テストと実際の利用で確かめるため
- {mvv_rule}
- {policy_rule}
- 差分が上の MVV（あるときだけ）の項目に反するなら、上の 5 つの観点に当たらなくても指摘にする（観点は mvv）。body には反する項目の番号と、なぜ反するかを書く
- {skills_rule}
  - {skills}/qa-security-scan/01-owasp-checklist.md: 差分が入力の受け取り・秘密・外部への公開に触れるとき
  - {skills}/qa-security-scan/02-auth-checklist.md: 差分が認証・認可に触れるとき
  - {skills}/design/references/security.md: 差分が権限・個人情報・操作の記録に触れるとき
  - {skills}/release/references/db-migration.md: 差分がデータの移行と保存の形に触れるとき
  - {skills}/design/references/interface-api.md: 差分が公開したコントラクトに触れるとき
- 秘密・認証認可・利用者のデータ・戻せない操作に触れる指摘は、起きる確率によらず書く。critical と major には、何が起きるかを 1 文で書けるものだけを入れる
- 重要度（severity）は 3 つの軸で決める: 何が起きるか（害の大きさ。取り返しがつくか）・どこで起きるか（検証用の環境の外か、普段の使い方で起きるか稀な場合だけか）・既にある防御（ほかの検査・承認・権限で既に止まるか）。稀な場合だけのものや、既にある防御で止まるものは下げ、防御の重ね掛けを求める指摘は minor にする
- 指摘はこの回で出し切る。2 回目のレビューは、下の「前の回の指摘」と「直した差分」を読み、前の指摘が直ったかと、直した所が新しい害を生んでいないかだけを確かめる。前の回に指さなかった所を新しく指さない

返すもの: findings は指摘の一覧で、1 件ごとに重要度（severity）・観点（aspect）・場所（path と line）・中身（body。何が起きるか・どこで起きるか・既にある防御と、どう直すか）を Issue と同じ言語で書く。指摘が無ければ空の一覧にする。

# Issue #{number}: {title}

{body}

# 前の回の指摘

{previous}

# 差分

```diff
{diff}
```
