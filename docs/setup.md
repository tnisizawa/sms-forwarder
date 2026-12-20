# 初回セットアップ（受け取る人向け）

コピーリンクを受け取ってから、スマホの SmsForwarder が動くまでの通し手順です。
スマホ側の細かい入力値は最後に届く「設定手順メール」に全部埋め込まれているので、
このページは PC で読みながら進める形で十分です。

## 1. スプレッドシートをコピーする

1. 配布されたコピーリンクを開く
2. 「**コピーを作成**」を押す → 自分のドライブにコピーができる

## 2. 初期設定を実行する

1. コピーしたスプレッドシートを開き、少し待つとメニューバーに「**SMS転送**」が出る
2. 「SMS転送」→「**初期設定**」を実行する

   ![メニュー](images/menu-sms-forwarder.png)

3. 初回は「認証が必要です」と出るので「**OK**」を押す

   ![認証が必要です](images/auth-required.png)

4. Google の承認画面が開く。「このアプリは Google で確認されていません」と出たら
   「**詳細**」→ 下部の「**SMS Forwarder（安全ではないページ）に移動**」

   ![警告](images/auth-warning.png)
   ![詳細を開いたところ](images/auth-warning-detail.png)

5. アカウントの確認画面で「**次へ**」

   ![アカウント確認](images/auth-consent.png)

6. スコープの一覧が出ます。要求されるのは
   「このスプレッドシート」「Gmail の閲覧・作成・送信」「メールアドレスの確認」などだけです。
   「**すべて選択**」にチェックして「**続行**」

   ![スコープ](images/auth-scopes.png)
7. 「初期設定が完了しました」と出たら OK。`settings` / `log` / `filter` の3シートができ、
   `settings` には「バージョン」「合言葉*」などの行が入ります（合言葉は自動生成済み）

## 3. ウェブアプリを公開する

1. メニューの「**拡張機能**」→「**Apps Script**」でエディタを開く
2. 右上の「**デプロイ**」→「**新しいデプロイ**」
3. 種類の歯車から「**ウェブアプリ**」を選び、実行ユーザー「**自分**」/ アクセスできるユーザー「**全員**」にして「デプロイ」

   ![デプロイ設定](images/deploy-dialog.png)

4. 完了画面に表示された **ウェブアプリの URL**（`https://script.google.com/macros/s/.../exec` で終わる）をコピーする

## 4. URL を settings へ貼る

1. スプレッドシートの `settings` シートを開く
2. 「**ウェブアプリURL\***」行の B 列に、さきほどの URL を貼り付ける

   ![settings](images/settings-sheet.png)

   貼り忘れると手順メールが送れません。貼った URL は形式だけを確認し、公開状態は保証しません。
   `/exec` で終わらない・https でない・別ドメインの URL は拒否されるので、デプロイ完了画面の値をそのまま使ってください

## 5. 手順メールを送る

1. 「SMS転送」→「**スマホの設定手順をメールで送る**」を実行
2. 送り先を聞かれるので、スマホで見るアカウントのアドレスを入れて OK。複数ならカンマ区切りで、空欄のまま OK なら自分宛
3. 指定したアドレスに「[SMS転送] スマホ側の設定手順（トークン入り）」が届く

## 6. スマホ側を設定する

届いたメールをスマホで開き、書かれている通りに進めます。

### 6-1. インストールと英語化（初回は中国語で出ます）

SmsForwarder の APK を GitHub Releases からインストールします（「提供元不明のアプリ」の許可が要ります）。

**初回起動は中国語で出ます。**「同意」（同意する）を押すと、ヒントのカルーセルが出るので
「下一条」（次へ）を最後まで進めるか「✗」で閉じてください。

![初回は中国語](images/app-welcome-zh.png) ![中国語のメイン画面](images/app-main-zh.png)

英語への切り替え: 画面下の右端「**通用设置**」（SETTINGS）→ 下までスクロールして
「**多语言设置**」→「**English**」を選びます。

![言語の切り替え](images/app-language-zh.png)

### 6-2. 権限と端末名

1. 「SETTINGS」タブの「**Forward Sms**」を ON にし、求められた権限を許可します
   （SMS・電話。電話の権限が無いと SIM 名が取れずラベルが付きません。
   「通知へのアクセス」は他アプリの通知転送用なので SMS だけなら不要です。
   Android 13 以降で「制限付き設定」と出たら、アプリのアイコンを長押し →「アプリ情報」→「⋮」→「制限付き設定を許可」）

   ![Forward Sms を ON](images/app-settings-en.png)

2. 同じ画面を下へスクロールし、「**Device Name**」に端末名、「**SIM1 SubId/Label**」に
   その SIM の名前を入れます。この名前が Gmail のラベル名になります

   ![端末名と SIM 名](images/app-device-sim.png)

3. 電池の制限を外します。外さないと、しばらく使わないうちにアプリが止まって転送されなくなります。
   SmsForwarder のアイコンを長押しして「**アプリ情報**」を開き、機種ごとに次を選びます

   | 機種 | 開く項目 | 選ぶもの |
   |---|---|---|
   | Pixel | アプリのバッテリー使用量 | 制限なし |
   | Galaxy | バッテリー | 制限なし |
   | OPPO | バッテリー使用量 | 「バックグラウンド動作を許可」と「自動起動を許可」を ON |

   ほかの機種でも、たいてい「アプリ情報」のバッテリーの項目に同じような設定があります

### 6-3. 送り先（Webhook）

「SENDERS」タブ → 右上「+」→「**Webhook**」を選び、メールに書かれた **Webhook Server**（URL）と
**Web params** をそのまま貼ります。「Test」を押すと実 SMS を待たずに GAS への疎通を確認できます
（`log` シートに1行増えます）。できたら「Save」。

![送信先の種類](images/app-sender-type.png) ![Webhook の設定](images/app-sender-webhook.png)

### 6-4. ルール

「RULES」タブ → 右上「+」→ 「Select Sender」に作った Sender、「Field」は「All」、
「SIM Slot」は「Any SIM」のまま（両 SIM が対象になります。片方だけに変えるともう一方の SMS が転送されません）、
「Enable This Forwarding Rule」を ON にして「Save」。

![ルールの作成](images/app-rule-add.png)

## 7. 確認

先にスプレッドシートの「SMS転送」→「**テスト送信**」を実行すると、実際の SMS を待たずに
転送先へテストメールが 1 通届き、`log` シートにも 1 行記録されます（filter で落ちる内容ならその旨が表示されます）。

そのあと別の電話から SMS を1通送り、`[SMS] <番号>` という件名のメールが届けば完了です。
同じ番号からのメールは Gmail で1つのスレッド（会話）にまとまり、番号が違うと別スレッドになります。
届かないときは [トラブルシューティング](troubleshooting.md) へ。

## USB で自動設定する（任意）

PC と USB ケーブルがあれば、SmsForwarder のインストールから設定・Test 送信までを自動で進められます。
先に手順 1〜5 を済ませ、URL と合言葉が入った手順メールを用意してください。

1. PC に Python 3.10 以上と adb（Android Platform Tools）を入れます。Windows では adb を次のコマンドで入れられます。

   ```powershell
   winget install --id Google.PlatformTools -e
   ```

   ターミナルを開き直し、`python --version` と `adb version` で使えることを確かめます。
2. [このリポジトリ](https://github.com/tnisizawa/sms-forwarder)を開き、「Code」→「Download ZIP」でダウンロードします。
   ZIP を展開し、`tools` フォルダのある場所でターミナルを開きます。Git が使える場合は次でも入手できます。

   ```bash
   git clone https://github.com/tnisizawa/sms-forwarder.git
   cd sms-forwarder
   ```

3. スマホの開発者向けオプションで「USB デバッグ」を ON にし、Wi-Fi でインターネットにつなぎます。
   USB ケーブルで PC に接続し、スマホに「USB デバッグを許可しますか？」と出たら許可します。
   `adb devices` を実行し、端末の状態が `device` になっていることを確かめます。
4. SIM のスロットを確認します。番号が読めない場合でも、挿さっているスロットは表示されます。

   ```bash
   python tools/provision_phone.py --identify
   ```

   複数の端末を接続している場合は、確認と設定の両方のコマンドに `--serial "<端末のシリアル>"` を追加します。
   シリアルは `adb devices` で確認できます。
5. PC で手順メールを開き、自動設定のコマンドをコピーします。端末名と SIM 名を置き換えて実行します。
   コマンドの形は次のとおりです。URL は `/exec` で終わる公開 URL、合言葉は settings の値です。

   ```bash
   python tools/provision_phone.py --url "<ウェブアプリURL>" --token "<合言葉>" --device "<端末名>" --sim1 "<SIM名>"
   ```

   SIM2 にも挿さっている場合は `--sim2 "<SIM2の名前>"` を追加します。SIM2 だけの場合は `--sim1` の代わりに `--sim2` を使います。
   手順メールにコマンドがない場合は URL の設定を確かめてください。合言葉に引用符などシェルで解釈される文字が入っている場合は、上の「6. スマホ側を設定する」の手作業で設定してください。
6. Play プロテクトにインストールを止められ、USB インストールの検査を一時的に外してよい場合は、
   コマンドに `--allow-unverified` を追加して再実行します。APK のインストール中だけ検査を外し、終了時に元の設定へ戻します。
7. 自動設定が終わったら、スプレッドシートの `log` シートに Test の行が増えたことを確認します。
   最後に別の電話から実 SMS を1通送り、メールが届くことを確認します。

新規インストール時は常に最新リリースの SmsForwarder を取得します。画面の自動操作なので、機種やアプリの版によっては失敗することがあります。
途中で止まったら上の「6. スマホ側を設定する」の手作業で設定できます。PIN 入力を求められたときはスマホで解除してください。
作成済みの Sender / Rule は作り直しません。URL や合言葉を変えた場合は、作成済みの `gas-sms` Sender を手で修正するか、削除してから自動設定を実行してください。

## 複数台に増やすとき

設定をファイル経由で複製できます。左上「≡」→「**Client**」→「**OneKey Clone**」→
「**Offline**」で「**Export**」（保存先は `Download/SmsForwarder.json`）。
新しい端末では同じ画面の「**Import**」で読み込みます（両端末のアプリ版を揃えてください）。

ファイルの受け渡しは `SmsForwarder.json` を Google ドライブ・メール添付・USB などで新端末の
`Download` フォルダへ置くだけです。同じ Wi-Fi 上なら「Network」タブの端末間直送
（旧端末 Push → 新端末 Pull）も使えます。

![設定のエクスポート/インポート](images/app-onekey-clone.png)

送り先（Sender）とルールは複製されますが、**個人設定（Device Name・Forward Sms のスイッチ等）は引き継がれません**。
読み込み後は新しい端末で SETTINGS の Forward Sms を ON にし直し、Device Name と SIM 名を入れてください。
権限・電池最適化・自動起動の許可も端末ごとに手でやり直します。

- 更新のやり方: [updating.md](updating.md)
- つまずいたとき: [troubleshooting.md](troubleshooting.md)
