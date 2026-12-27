# スマートフォンのアプリのローカル検証環境

**Web で動く形で確かめる。** 同じ PC の Chrome で開き、スマートフォンの幅で操作する。nd-factory では、本物のスマートフォンのブラウザーからも、Tailscale の URL で同じアプリを開ける。

## エミュレーターを使わない理由

- Android のエミュレーターをコンテナで動かすには `/dev/kvm` が必要で、Linux の PC でしか動かない。macOS と Windows の Docker Desktop では動かない
- iOS のシミュレーターには macOS と Xcode が必要で、コンテナでは動かない
- PC の側で直に動かすと、AI がコンテナの外でコマンドを打つ道が必要になり、今の守りの前提が変わる

## 手順

| 作り | テンプレート | 先にすること |
| --- | --- | --- |
| Expo・React Native | [assets/mobile/expo.local-env.json](../assets/mobile/expo.local-env.json) | `npx expo install react-dom react-native-web` で Web で動く形の依存を足す |
| Flutter | [assets/mobile/flutter.local-env.json](../assets/mobile/flutter.local-env.json) | `web/` フォルダが無ければ `flutter create --platforms web .` で足す |

1. テンプレートを `.ndf/local-env.json` に写す。アプリがリポジトリの根に無ければ、`command` の初めで `cd` し、`caches` のパスも合わせる
2. API のサーバーも必要なら、[web.md](web.md) と同じ形でサービスを足す。画面から呼ぶ API は、ブラウザーから届く必要がある。PC に出るポートは `open` の 1 つだけなので、アプリの開発用サーバーから API へ中継する
3. `up` を打ち、返った URL を開いて、Chrome のデバイスの表示（幅 390 px など）で確かめる
4. 変更は `up` で映す。Flutter は、変更のたびに `stop` してから `up` を打つ。初めの表示には 30 秒ほどかかることがある
5. 確かめ終えたら `stop` を打つ

Web で動く形を作れないアプリ（Swift・Kotlin だけで書いたもの）は、この Skill では動かせない。利用者にそう伝え、画面の外の処理を単体テストで確かめる。

## Web で動く形で確かめられないもの

**報告に「確かめていないこと」として書き、本物の端末で確かめる行を残す。**

- プッシュ通知・カメラ・生体認証・Bluetooth・バックグラウンドの処理など、端末の機能
- iOS と Android で違う見た目と動き、ストアの審査に関わるもの
- ネイティブのモジュール。Web の実装が無ければ、起動の時点で落ちることがある。Web のときだけ別の実装に分ける（Expo なら `<名前>.web.js`）
