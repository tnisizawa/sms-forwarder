# 開発とリリースの手順

sms-forwarder の変更・リリースの進め方です。使い方は [README](README.md)、clasp でのデプロイは [開発者向け](docs/development.md) を見てください。

## 変更の進め方

main には直接 push せず、ブランチを切って Pull Request を出します。Issue や Pull Request は歓迎です。

1. ブランチを作って変更する
2. `npm test` を実行する（Node のユニットテスト。API キーも通信も不要です）
3. Pull Request を作る。GitHub Actions が Node 22 / 24 でテストを実行します
4. チェックが通ったら main にマージする（squash。マージしたブランチは自動で削除されます）

コミットや Issue に、実トークン・実際のウェブアプリ URL・スプレッドシート ID・電話番号を載せないでください。画面キャプチャを載せるときは、これらを伏せてください。

## バージョン

バージョンは `gas/lib.js` の `VERSION` と `CHANGELOG.md` を**同じ番号**で更新します。`settings` シートの「バージョン」行にも同じ番号が出ます。

| 変更の内容 | 上げる桁 | 例 |
| --- | --- | --- |
| 不具合の修正・文書の修正 | 3桁目 | 1.2.0 → 1.2.1 |
| 機能の追加・設定項目の追加・動作の変更 | 2桁目 | 1.2.1 → 1.3.0 |

リリースまでの変更は、`CHANGELOG.md` の「Unreleased」に書いておきます。リリースのときに、その節を新しい番号に書き換えます。

## リリース手順

1. `gas/lib.js` の `VERSION` を上げ、`CHANGELOG.md` の「Unreleased」を新しい番号に書き換える Pull Request を作る
2. チェックが通ったらマージする
3. main を最新にして、タグと GitHub Release を作る。ノートには CHANGELOG の該当の節を使う

```bash
git switch main && git pull --ff-only
gh release create v1.x.y --target main --title "v1.x.y" --notes-file <ノートのファイル>
```

Release を作っても、公開中のウェブアプリには反映されません。デプロイは [開発者向け](docs/development.md) の手順で、既存のデプロイを更新します。
