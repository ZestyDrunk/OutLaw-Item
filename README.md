# OutLaw-Item

OutLawStone（outlawstone.com）の `item.dat` などから生成した、アイテムデータベースの静的サイトです。

- 公開物: `index.html`（単一 HTML。CSS・JS・アイコン・バッジ画像・全データを埋め込み済み）
- GitHub Pages では `index.html` をそのまま配信できます。

## フォルダ構成

```
.
├─ index.html                      公開物（トップはこれのみ）
├─ tools/
│   ├─ rsoutlow_item_pipeline.py   一括生成ツール（Python）
│   └─ item_viewer_template.html   出力 HTML のテンプレート
├─ data/                           入力データ（OutLawStone 由来）
│   ├─ item.dat                    /data/scenario/red%20stone/item.dat
│   ├─ textdata.dat                /data/textdata.dat
│   ├─ iconitem.smi                /data/misc/iconitem.smi
│   └─ itemtype.sad                /data/interface/game/itemtype.sad
├─ debug/                          --debug-json 指定時のみ生成（.gitignore 済み）
├─ .gitignore
└─ README.md
```

## 再生成

必要環境: Python 3.10 以上、Pillow（`pip install pillow`）

```powershell
python tools\rsoutlow_item_pipeline.py
# 解析結果のデバッグ JSON も出す場合（debug\index_debug.json）
python tools\rsoutlow_item_pipeline.py --debug-json
```

既定の入出力:

| 種類 | パス |
|---|---|
| 入力 | `data\item.dat` / `data\textdata.dat` / `data\iconitem.smi` / `data\itemtype.sad` |
| テンプレート | `tools\item_viewer_template.html` |
| 出力 | `index.html` |
| デバッグ JSON（任意） | `debug\index_debug.json` |

`--item-dat` `--textdata` `--smi` `--itemtype` `--template` `--out` で個別指定も可能です。

## 入力データ（revision）

| ファイル | 取得元 | rs-revision |
|---|---|---|
| `item.dat` | `/data/scenario/red%20stone/item.dat` | `e6fbe9d8308ae2ae44da1b84` |
| `textdata.dat` | `/data/textdata.dat` | `d4abead636fee3e399a5fe10` |
| `iconitem.smi` | `/data/misc/iconitem.smi` | `f5dba51860f9f7830523d6ab` |
| `itemtype.sad` | `/data/interface/game/itemtype.sad` | `41f80e08d00e1585ee483bf4` |

`item.dat` の sha256: `b305095a3adf990f76fbe1621c6c9e137267849feeae69c59caa52b2847516d7`

## サイトの主な機能

- **アイテムタブ**（4,606件）
  - キーワード検索、種別（見出しの「武器」「防具」等クリックでカテゴリ一括絞り込み）、職業（全職業含む切替）、性別、要求Lv（以上切替）、DropLv
  - 制限バッジ凡例クリックでの絞り込み: 取引不可／銀行不可／有効期限有／クエスト／スタック不可
  - クイック絞り込み: 朱洛星／ユニーク（ユニークオプション持ち・DX以外）／DXU（ユニークかつDX）
  - リスト／カード表示、ソート、ページング（表示形式はスレートの切り替えスイッチ）
  - 詳細フィルターはDefault以外の値が入っている項目を金枠で強調
  - 絞り込み条件・並び順・ページ・表示形式を URL に同期（URL を開くと条件を復元）
  - リスト行クリックで行直下に詳細を折りたたみ展開（ゲーム内ツールチップ風表示。カードは詳細表示済みのためクリック無反応）
  - ヘッダー右の DEV トグル（初期値OFF・localStorage保存）: ONにするとリスト・カードのクリックで詳細モーダルを表示（item.dat 全フィールド、基本/ユニークオプションの生値、attr/flags を含む全ビットフィールドの展開など）
- **オプションタブ**（639件）
  - 名前・効果・コード検索、テーブル／名称のみ表示、ページング
- **特徴ポップアップ**
  - ヘッダーの「特徴」ボタンからページ遷移なしで表示
  - 要求Lv・要求能力値の撤廃、消費アイテムの無効化、スタック上限、DXUの強化例（カード）、職業制限の緩和、価格変更、朱洛星
  - 該当する項目の下部に折りたたみ「OutLaw仕様情報」を設置（公式のサーバー仕様ガイドからの引用と出典を表示）
- **アイコンオーバーレイバッジ**（`itemtype.sad` の20アニメ・21フレームを CSS アニメーション表示）
  - 左上: UNIQUE(U) / QUEST(Q) / EXTRA（Rank10-EX〜至高-EX）
  - 右下: DX / ULTIMATE
  - 判定はゲームクライアントの表示仕様に準拠
  - 例外アイテム（`+344` = 1、80件。ジュディアのネックレス等）は全バッジ非表示

## クレジット

- Site icon: “locked-chest” by [Lorc, game-icons.net](https://game-icons.net/1x1/lorc/locked-chest.html), [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/), recoloured.

## 実装メモ

- アイテムレコードは 426 バイト固定長 × 4,832 件。`+76` 以降に種別・価格・要求値・効果/OP・期限・フラグ類を格納。
- 名前が `[D]` で終わるアイテム（決戦用特殊装備、226件）は生成時に除外し、4,606件を収録しています。
- 定数 `LIMIT_ORDER` / `LIMIT_META` は 5 種（取引不可・銀行不可・有効期限有・クエスト・スタック不可）＋性別バッジ。
- 装備数制限（`+340` bit25-27）はバッジではなく基本情報に `装備数制限(0/N)` として表示します（17件）。
- 要求Lv は 34 件のみ 5000（旧ポーション等）、残りは 0。要求ステータスは全件 0 のため実質非表示です。
- オプションタブの効果文は `textdata.dat` の OP テンプレート（175群）に、OP レコードの値（[0]=値1〜値2、[1]=値3〜値4、[2]=値5）を当てはめて生成しています。
