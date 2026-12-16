# 経路 C: 別の PC の WSL の SSH を経由してつなぐ

開発コンテナのホストと、利用者がエディタと Chrome を動かす PC が別で、ホストの 9222 が使用中のときの経路である。

例: 開発コンテナは Mac の Docker の上にあり、エディタ（VS Code）は別の Windows で動いている。Mac の 9222 は Mac の Chrome が使っているので、エディタの SSH に `RemoteForward 9222` を足すと番号がぶつかる。

## 全体の形

```
コンテナ 127.0.0.1:<空きポート>
  → Docker のホスト（踏み台）
  → Windows の WSL の sshd
  → Windows の Chrome 127.0.0.1:9222（専用プロファイル）
```

- Windows の設定の変更、エディタの再接続、中継のコンテナは必要ない
- 待ち受けはコンテナの `127.0.0.1` だけなので、ほかのコンテナからは届かない

## 前提

- コンテナから踏み台（Docker のホスト）へ SSH で入れる
- 踏み台から Windows の LAN の IP の 22 番へ届き、そこで WSL の sshd が待ち受けている
- WSL の利用者で、コンテナのキーによるログインが通る
- WSL の `127.0.0.1:9222` から Windows の Chrome に届く。届かないときは下の「WSL から Windows の 9222 に届かないとき」
- Windows の Chrome は、SKILL.md の 2 のとおり専用プロファイルで `--remote-debugging-port=9222` を付けて起動してある

## 1. Windows の今の IP を知る

Windows の LAN の IP は変わる。エディタは踏み台へ SSH でつないでいるので、踏み台の 22 番の接続元を見ると今の IP が分かる。

使うコマンドは踏み台の OS で変わる。`ssh <踏み台> uname -s` が `Linux` なら Linux の行、`Darwin` なら macOS の行を使う（macOS には `ss` が無く、`ss: command not found` で止まる）。

| 踏み台の OS | 打つもの | 接続元の読み方 |
| --- | --- | --- |
| Linux | `ssh <踏み台> "ss -tnH state established '( sport = :22 )'"` | 右の列が接続元 |
| macOS | 下のコードブロック | 接続元の IP だけが 1 行に 1 つ出る |

```bash
ssh <踏み台> "netstat -anp tcp" | awk '$4 ~ /\.22$/ && $6=="ESTABLISHED" && $5 !~ /^127\./ {sub(/\.[0-9]+$/,"",$5); print $5}' | sort -u
```

接続元のうち、コンテナ自身の接続を除いたものが Windows の IP である。候補が複数あるときは、次のホストキーの検証で違う相手を弾く。

## 2. ホストキーを記録して検証する

IP は変わるので、ホストキーは IP ではなく別名（`HostKeyAlias`）に結びつけて、検証用のファイルに記録する。記録は初回だけ行い、IP が変わっても同じ記録で検証する。

```bash
ssh <踏み台> "ssh-keyscan -t ed25519 <Windows の IP>" | sed "s/^[^ ]*/<別名>/" > <検証用のファイル>
ssh-keygen -lf <検証用のファイル>
```

- 出た指紋を、利用者に WSL で `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` を打って見せてもらった指紋と比べる（`ndf-ask:human-action`）。**一致しなければ記録を消して止める。** 別の機械につながっている
- 検証用のファイルはリポジトリに入れない（例: `~/.ssh/known_hosts.cdp`）
- 接続では `StrictHostKeyChecking=yes` にし、キーが違えば接続を拒ませる。`accept-new`・`no` にしない

## 3. 転送を張る

空きポートを 1 つ選び、コンテナの `127.0.0.1` だけで待ち受ける。

```bash
PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
ssh -f -N -o ExitOnForwardFailure=yes \
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile=<検証用のファイル> -o HostKeyAlias=<別名> \
  -o ProxyCommand="ssh -W <Windows の IP>:22 <踏み台>" \
  -L 127.0.0.1:"$PORT":127.0.0.1:9222 <WSL の利用者>@<別名>
```

- `-L` の待ち受けは `127.0.0.1` に限る。`0.0.0.0` や省略にしない（ほかのコンテナから届く）
- `ExitOnForwardFailure=yes` で、転送を張れなければ ssh が失敗して終わる

## 4. つながったか確かめる

```bash
curl -s -m 5 -H 'Host: localhost:9222' "http://127.0.0.1:$PORT/json/version"
```

`Browser` を含む JSON が返れば、つながった。以後の操作（SKILL.md の 5）は `CDP_HOST=127.0.0.1`・`CDP_PORT=$PORT` で行う。

| 応答 | 見るところ |
| --- | --- |
| ssh が `Host key verification failed` で終わる | 1 で選んだ IP が違う機械か、WSL のホストキーが変わった。2 の検証をやり直す |
| ssh が `Permission denied` で終わる | WSL の利用者名と、コンテナの公開キーが WSL の `~/.ssh/authorized_keys` にあるか |
| ssh が `Connection refused`・時間切れで終わる | WSL の sshd が動いているか。踏み台から `<Windows の IP>:22` へ届くか |
| ssh は動いているが空の応答 | SSH はつながったが、WSL から Windows の 9222 に届かない。下のセクション |

## 5. 切る

使い終えたら転送を切る。Windows の Chrome は閉じない。

```bash
pkill -f "127.0.0.1:$PORT:127.0.0.1:9222"
```

## WSL から Windows の 9222 に届かないとき

利用者に WSL と Windows で次を打ってもらう（`ndf-ask:human-action`）。

| どこで | 打つもの | 分かること |
| --- | --- | --- |
| Windows | `powershell.exe -NoProfile -Command "(Invoke-WebRequest -UseBasicParsing http://127.0.0.1:9222/json/version).Content"` | Chrome が 9222 で待ち受けているか。返らなければ、CDP 用の Chrome が起動していないか、同じ `--user-data-dir` の Chrome が先に動いている |
| WSL | `curl -s -m 5 http://127.0.0.1:9222/json/version` | WSL の `127.0.0.1` が Windows と共有されているか |
| WSL | `wslinfo --networking-mode`（無ければ Windows の `%USERPROFILE%\.wslconfig` の `networkingMode`） | `mirrored` でなければ（既定の `nat` など）、WSL の `127.0.0.1` は Windows の `127.0.0.1` と別で、9222 に届かない |

- Windows では返り、WSL で返らず、`networkingMode` が `mirrored` でないなら、この経路は前提を満たさない。`.wslconfig` を `mirrored` にするかは利用者が決める（変えたら `wsl --shutdown` で WSL を起動し直す）
- 届かせるために `netsh portproxy`・`--remote-debugging-address=0.0.0.0` を使わない（SKILL.md の「安全のための決まり」）
