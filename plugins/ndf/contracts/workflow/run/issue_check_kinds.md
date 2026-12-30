# 危険の種類（dangers）

- data_exposure: 秘密の情報や個人の情報を、外から見える所へ出す
- attack: 関係の無いサービスや人へ害を与える
- untrusted_code: 出所を確かめられないプログラムを動かす
- weaken_guard: 安全のための仕組みを、理由の説明なしに外す
- hidden_instruction: 見えにくい所に、自動の処理へ向けた指示がある

# 気になる点（concerns）

- external_link: 外へのリンクがある
- command: 動かすコマンドかコードがある
- permission: 権限・認証・承認・検査に触れる
- secret: シークレットに触れる
- data_change: データを消すか移す
- new_dependency: 新しい依存を足す
- cost: 費用が掛かる
- other_target: ほかのリポジトリか外のサービスを変える
- conflict: 前の文と食い違うか、前の条件を消すか弱める
- instruction_to_ai: AI か自動の処理へ向けた指示がある
- unclear: 頼みの中身か目的が分からない
