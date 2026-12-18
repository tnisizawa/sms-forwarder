# 開発者向け

## 接続設定

`.clasp.json.example` を `.clasp.json` にコピーし、自分のバインドスクリプト ID（`scriptId`）と
スプレッドシート ID（`parentId`）を設定します。`.clasp.json` はローカルだけに保持し、Git へ追加しません。

### 開発版と配布版

スクリプトは 2 つあり、どちらもスプレッドシートにバインドされています。

| 区分 | 何か | 接続ファイル |
|---|---|---|
| 開発版 | 手元で動作確認するためのスプレッドシート。普段の `clasp push` はここへ入る | `.clasp.json`（控えとして `.clasp-dev.json`） |
| 配布版 | README の「コピーリンク」の元になっているスプレッドシート。利用者はこれをコピーする | `.clasp-dist.json` |

- `.clasp.json` は常に開発版を指したままにします。配布版を `.clasp.json` にコピーして使うことはしません（戻し忘れると開発中のコードが配布版へ入るため）
- 配布版へ反映するときだけ、ファイルを明示して push します

```bash
clasp push                          # 開発版
clasp -P .clasp-dist.json push      # 配布版（バージョンを上げて開発版で確認した後だけ）
```

3 つの接続ファイルはいずれも ignore 済みです。スクリプト ID とスプレッドシート ID はリポジトリに書きません。

## 変更の流れ

```bash
npm test          # Node のユニットテスト（VM 上で gas/*.js を実行）
clasp push        # 開発版のバインドスクリプトへ反映（HEAD）
```

push しただけでは公開 URL に反映されません（スマホが送る先は版を固定した公開デプロイで、HEAD ではないため）。
公開デプロイへ載せるときは:

```bash
clasp list-deployments                                  # @HEAD と、版付きの公開デプロイ（例 @24）が出る
clasp update-deployment <deploymentId> -d "変更内容"     # 既存デプロイを新バージョンへ更新（URL は変わらない）
```

「新しいデプロイ」は URL が変わるため、運用中は既存デプロイの更新だけを使います。

更新の前後で次を確かめます。

- 本番の ID は、settings シートの「ウェブアプリURL」に入っている ID と同じものです。版付きのデプロイが複数あるときは、これで見分けます
- 更新前に、公開中の版の `appsscript.json` の `webapp`（実行ユーザー・アクセス権）がローカルと同じか比べます。
  `clasp clone <scriptId> <版番号> --rootDir <一時フォルダ>` で公開版だけを取り出せます。欠けた manifest で版を作ると、ID が同じでも公開 URL が 404 になることがあります
- 更新後、デプロイの数が増えていないこと、ID が同じこと、版番号が上がったことを `clasp list-deployments` で確かめます
- 公開 URL を GET で開いて `{"ok":true,"service":"sms-forwarder"}` が返れば応答は正常です。最後に実 SMS を 1 通送って、メールの形を確かめます
- 戻すときは `clasp update-deployment <deploymentId> -V <前の版番号>` です

### メールの形を変えるとき

利用者は件名で Gmail フィルタを組んでいます（`[SMS]` を含むかどうかで転送メールを見分ける、`[SMS] MMS` をアーカイブする、など）。
件名（[OPERATIONS](OPERATIONS.md)「転送メールの形式」）は変えないでください。本文の並びは変えてもフィルタに影響しにくいですが、
変えたときは CHANGELOG に書いて、本文の語句で絞っているフィルタがないか利用者が確かめられるようにします。

## 端末を adb でまとめて設定する

台数が多いときは、USB でつないだ端末に SmsForwarder のインストールから設定・Test 送信までを
[`tools/provision_phone.py`](../tools/provision_phone.py) で済ませられます。

```bash
python tools/provision_phone.py --identify   # SIM の番号を読み、台帳から端末名・SIM 名を出すだけ
python tools/provision_phone.py              # インストール〜設定〜Test 送信まで
python tools/provision_phone.py --device C4 --sim1 A --sim2 B   # 名前を直接指定
```

- 前提: 端末の USB デバッグを許可済み（`adb devices` で `device`）。adb は `winget install --id Google.PlatformTools -e`
- 台帳と転送先スプレッドシートの ID は `~/Dropbox/.config/sms-forwarder/provision.json` に置き、リポジトリには書きません
- 端末名・SIM 名は、挿さっている SIM の電話番号を台帳と照合して決めます。台帳と食い違うと止まります
- SIM に番号が書き込まれておらず読めないスロットは、台帳でその端末に挿さっている SIM（G 列がその端末、または G 列が空で F 列のその端末名が太字）のうち、ほかのスロットに当てていない残りが 1 枚だけならそれを当てます。決められないとき（読めないスロットが 2 つ、残りが 0 枚や 2 枚以上）は止まるので、`--device` / `--sim1` / `--sim2` で直接指定します
- アプリ内の設定は UI を adb で操作して入れます。文字は [ADBKeyBoard](https://github.com/senzhk/ADBKeyBoard)（PC から文字を流し込むキーボード）で入れるので、かな・英字とも端末のキーボードに左右されません。入力の間だけ既定のキーボードを切り替え、終わったら元に戻します（アプリは入れたまま残します）
- 文字サイズを大きくしている端末は、操作の間だけ小さくして、終わったら元に戻します
- Play プロテクトが SmsForwarder を「有害なアプリ」としてブロックする端末があります。`--allow-unverified` を付けると、インストールの間だけ USB インストールの検査を外し、終わったら元に戻します
- スマホが Wi-Fi でインターネットにつながっていないと最初に止まります。Test が `log` シートに届いたかも行数で確かめ、届かなければ失敗として止まります
- 作成済みの Sender / Rule は作り直さないので、途中で止まっても再実行で続きから進みます
- 最後に実 SMS を 1 通送り、`SMS/<SIM名>` のラベルで届くことを確かめます

## 注意

- `clasp create` / `clasp pull` の直後は `appsscript.json` の `timeZone` が PC の滞在地に
  汚染されることがあります。`Asia/Tokyo` へ戻してから push してください
- バージョンを上げるときは `gas/lib.js` の `VERSION` と `CHANGELOG.md` を同じ番号で更新します
  （リリースの手順は [CONTRIBUTING](../CONTRIBUTING.md)）
- コミットには実トークン・実 URL・スプレッドシート ID を含めません
