# Web Scraper Tool

`tkinter` ベースのGUI付きWebスクレイピングツールです。  
Webページのタイトル・HTML・可視テキスト・`table` タグを取得し、業務で扱いやすい `CSV / Excel / JSON / TXT` に保存できます。

## スクリーンショット

![Web Scraper Tool Screenshot](assets/screenshot.png)

## 機能一覧

- URL入力
- User-Agent設定
- Timeout設定
- HTML取得
- ページタイトル取得
- ページ内 `table` タグ自動検出
- 検出表の一覧表示
- 選択表のプレビュー表示
- CSV保存
- Excel保存
- JSON保存
- HTMLテキストのTXT保存
- 取得失敗時のGUIエラー表示

## インストール方法

### 1. リポジトリに移動

```powershell
cd web_scraper_tool
```

### 2. 仮想環境を作成

```powershell
python -m venv .venv
.venv\Scripts\activate
```

### 3. 依存関係をインストール

```powershell
pip install -r requirements.txt
```

## 使い方

### 起動

```powershell
python main.py
```

### 基本操作

1. URLを入力します
2. 必要なら `User-Agent` と `Timeout` を調整します
3. `HTML取得` を押します
4. 左側の一覧から表を選ぶと右側にプレビューが表示されます
5. 必要な形式で保存します

### 保存できる形式

- `CSV保存`: 選択中の表をCSVで保存
- `Excel保存`: 選択中の表をExcel `.xlsx` で保存
- `JSON保存`: 選択中の表をJSONで保存
- `HTMLをTXT保存`: 取得したHTML本文をTXTで保存

### 動作確認に使いやすいURL例

`sample_files/sample_urls.txt` に公開サンプルURLを入れています。

## 注意事項

- `robots.txt` を確認し、アクセス可否や制限を必ず守ってください
- 対象サイトの利用規約、API利用条件、著作権、データ利用条件を必ず確認してください
- このツールは取得処理を補助するだけで、対象サイトへのアクセス許可を保証しません
- 同一サイトへ短時間に連続アクセスしないでください。過度なアクセスは迷惑行為や遮断対象になります
- ログインが必要なページ、JavaScript描画前提のページ、一部の複雑な表は正しく取得できない場合があります
- 業務利用時は保存データの正確性を必ず人間が確認してください

## ライセンス

MIT License です。詳細は `LICENSE` を参照してください。

## 今後の予定

- 複数表の一括保存
- `robots.txt` 確認支援
- CSSセレクタ指定抽出
- ページネーション対応
- JavaScript描画対応の別実装
