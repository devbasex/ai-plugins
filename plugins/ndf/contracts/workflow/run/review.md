次の Issue の実装の差分をレビューし、指摘を決まった形で返してください。ファイルは変えずに、読むだけにしてください。

- 作業場所: {worktree}
- 差分: `git diff --staged {since}` で読む（Issue #{number} の実装）
- 指摘にするのは、次の 5 つの観点で、検証用の環境の外に害が出るものだけ: 秘密・権限・承認の経路（secrets_permissions_approval）、外部への公開（external_exposure）、データの移行と保存の形（data_migration_storage）、公開したコントラクト（public_contract。今の使い方が動かなくなる変え方）、内部統制に関係する所（internal_control）
- ほかの観点（文の読みやすさ・命名・書き方の好み・テストの足りなさ）は指摘にしない。テストと実際の利用で確かめるため
- 前の回の指摘を直した後なら、直した所だけを確かめる

返すもの: findings は指摘の一覧で、1 件ごとに重要度（severity）・観点（aspect）・場所（path と line）・中身（body。何が起きるかと、どう直すか）を Issue と同じ言語で書く。指摘が無ければ空の一覧にする。

# Issue #{number}: {title}

{body}
