# Kawasaki Spatial Planning Engine

AI による要件解釈とルールベースの空間配置アルゴリズムを組み合わせ、建築プログラムデータを平面レイアウト案へ変換する自動化プロジェクトです。

本プロジェクトは、川崎重工業と大学生が協業して開発した社内システム共同開発の事例です。  
Azure OpenAI API を活用して要件解釈の自動化を実装し、ポートフォリオ公開版では企業機密保護のためにデータと成果物を再加工しています。  
公開版は、実システムと同一のロジック構造を維持しつつ、機密保持方針を反映しています。

また、実際の川崎重工業の建築設計者からの実務アドバイスをもとに、建築設計ノウハウをルールベースアルゴリズムとして構造化した点にも意義があります。

## ビジネスインパクト
- 企画・設計初期（エスキス）における反復作業を自動化し、リードタイムを短縮します。
- 面積・隣接・コア・ゾーニング制約を構造化し、品質の一貫性を高めます。
- 成果物を `Markdown + CSV + PNG` に標準化し、設計・PM・発注者間のコミュニケーションコストを削減します。

### 導入価値
- 既存設計プロセスを置き換えるのではなく、「初期案ジェネレータ」として追加できるため導入ハードルが低いです。
- プロンプトや入力ファイルの差し替えだけで、別案件タイプへ展開可能です。
- モジュール化された構成により、AI 依存度を段階的に下げる戦略（ルール/最適化中心）へ移行しやすいです。

### 運用観点
- 入出力パスが明確で、配置結果がファイルとして残るため監査性が高いです。
- 環境変数ベースのキー管理（`.env`）により、環境分離が容易です。
- CLI 実行型のため、DevOps パイプライン（CI、スケジューラ、バッチ）との連携がシンプルです。

## 技術スタックと設計

## Core Stack
- Language: `Python 3`
- AI SDK: `openai==2.8.1` (`AsyncOpenAI`, `responses.create`, `images.edit/generate`)
- Config: `python-dotenv==1.2.1`
- Data/Math: `pandas==2.3.3`, `numpy==2.3.5`
- Visualization: `matplotlib==3.10.7`, `pillow==12.0.0`
- Networking layer: `httpx==0.28.1`, `httpcore==1.0.9`, `anyio==4.11.0`
- Type/validation ecosystem: `pydantic==2.12.4`, `typing_extensions==4.15.0`

## Architecture
```mermaid
flowchart LR
  A["inputs/*.md"] --> B["main_koma.py (AI requirement extraction)"]
  B --> C["outputs/object_raw.txt (JSON)"]
  C --> D["rooms_positioning.py (rule-based placement)"]
  D --> E["outputs/layout.csv"]
  E --> F["draw_es.py (2D plan rendering)"]
  F --> G["outputs/layout.csv_f1.png / f2.png / f3.png / combined.png"]
  G --> H["main_img.py (optional image refinement)"]
```

## Module Breakdown
- `pj_es/main_koma.py`
  - 複数入力ドキュメント（`ESTEP...`, `敷地モデル化...`）を読み込み、AI 分析を実行
  - 強制 JSON フォーマット（`objects`, `adjacency`, `site_zoning`）で結果を保存
  - 非同期呼び出し + タイムアウト制御（`TIMEOUT_SEC=1800`）
- `pj_es/rooms_positioning.py`
  - `object_raw.txt` を読み込み、階別/ゾーン別の室配置を計算
  - 重なり回避、屋内/屋外分離、コア/ドアセグメントなどをルールベースで処理
  - 結果を図面用座標データ（`layout.csv`）へ正規化
- `pj_es/draw_es.py`
  - CSV を読み込み、階別レイアウト画像をレンダリング
  - ドア tick、柱、寸法線、室名テキストなどをレイヤリング
- `pj_es_img/main_img.py`
  - 図面画像を入力し、画像生成モデルで後処理（任意）

## Room Placement Algorithm (Detailed)

`pj_es/rooms_positioning.py` は、長方形ルーム配置を生成するルールベースエンジンです。  
中核は `面積維持`、`衝突回避`、`隣接制約反映`、`後処理による可用性改善` です。

### 1) 入力データモデル
- `objects`: 室名/面積/部門/コア有無/推奨階情報
- `adjacency`: 室間の隣接関係（`MUST`, `WANT`）
- `site_zoning`: 部門/空間ごとの推奨方位（`north`, `south-west` など）

### 2) 座標系と制約
- 敷地: `49 x 38` グリッド、建物: `30 x 30` グリッド（`BLDG_X1..Y2`）
- 配置ステップ: `6m`（`GRID_ALIGN=6`, `PLACEMENT_STEP=6`）
- コア（ELEV/STAIR/PS）: 全階で同一座標に固定配置
- 非コア室はコアから最小 `6m` 離隔を満たす必要あり
- すべての室は軸整列長方形（`x1,y1,x2,y2`）でモデル化

### 3) 屋内/屋外の分離
- `is_outdoor_or_exempt()` で屋外・面積算入外の空間を判定
- 屋外空間は `SITE` レイヤー外周帯（top/bottom/left/right）に配置
- 屋内空間のみ `F1~F3` 配置対象として処理

### 4) 階割り当てロジック
- 各室の推奨階（`recommand_floor`）を正規化（`1F -> F1`）
- 候補階のうち累積面積が最小の階へ割り当て
- 階ごとの面積偏りを抑える greedy 分配

### 5) 室サイズ（幅/奥行き）決定
- `choose_room_dimensions(area, side)` で面積の約数ペアを探索
- 小規模（<=36㎡）: 3:4 付近を優先し、過度な細長形状を抑制
- 大規模（>36㎡）: 6m グリッド整合と正方形近傍を優先
- 方位（`south`, `east` など）に応じて横長/縦長の優先を調整

### 6) 初期配置の優先順位
- 各階の上位4室（大面積）を建物4コーナーに優先固定
- その他の室は次の順で配置: `MUST` 隣接 -> `WANT` 隣接 -> 壁優先（`place_on_wall_first`）-> 通常探索（`find_position_for_room`）

### 6-1) 室関係（隣接関係）設定ロジック
- 入力 JSON の `adjacency` で室関係を定義
- 関係タイプは `MUST`（必須隣接）と `WANT`（推奨隣接）の2種類
- `build_adjacency_maps()` が `(a,b)` 関係を双方向マップへ変換し、どの室基準でも隣接対象を参照可能にする
- 配置時は `must_map` を先に適用し、失敗時に `want_map` へフォールバック
- 隣接判定は `rects_touch()` を使用し、辺または頂点が接する場合を隣接とみなす
- これにより、「どの室同士を近接させるか」を入力段階で設定し、配置エンジンに優先反映できます

### 7) 位置探索戦略
- 推奨ゾーン（`get_zone_rect`）の外周 -> 内部の順で候補探索
- 失敗時は建物全体スキャンへフォールバック
- それでも失敗する場合は面積を `6㎡` 単位で段階縮小して再探索
- 衝突判定は `can_place()` で実施（境界外/室重複/コア離隔違反）

### 8) 後処理最適化
- `reduce_empty_space()`: 空き率が 35% 超の階で、非コア室を 6m 単位で拡張
- `remove_pockets()`: 外周到達不能な内部空隙（ポケット）を BFS で検出し、隣接室の縮小で通路を確保
- `attach_doors()`: 各室/コアに `DOOR_*` セグメントを追加し、周辺空セルと EV 方向から開口面を選択

### 9) 出力
- 最終結果を `outputs/layout.csv` に保存
- フィールド: `layer, name, x1, y1, x2, y2, area_m2`
- その後 `draw_es.py` が CSV をもとに階別 PNG を生成

## Execution
```bash
cd pj_es
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main_koma.py
python rooms_positioning.py
python draw_es.py
```

## Environment Variables
`.env` に以下を設定します。

```env
AZURE_OPENAI_API_KEY=...
AZURE_OPENAI_ENDPOINT=...
AZURE_DEPLOYMENT_NAME=...
AZURE_IMAGE_DEPLOYMENT_NAME=gpt-image-1
```

## 結果画像（Portfolio Preview）

### Combined
![Combined Layout](./pj_es/outputs/layout.csv_conbined.png)

### Floor 1
![Floor 1 Layout](./pj_es/outputs/layout.csv_f1.png)

### Floor 2
![Floor 2 Layout](./pj_es/outputs/layout.csv_f2.png)

### Floor 3
![Floor 3 Layout](./pj_es/outputs/layout.csv_f3.png)

## Portfolio Summary
- 本プロジェクトは「要件解釈自動化 + 制約ベース配置 + 可視化自動化」を一連のチェーンとして実装した事例です。
- ビジネス観点ではプロセス改革と標準化価値、エンジニアリング観点ではモジュール性/拡張性/再現性を示せます。

## 今後の高度化方針
- 配置エンジンを `heuristic` / `optimizer` のストラテジーパターンに分離し、アルゴリズム差し替えコストを最小化
- 制約式をコードレベルの DSL（`Constraint` オブジェクト）として抽象化し、ルール追加・削除を宣言的に処理
- `Hypothesis` ベースの property test で、非重複・境界内配置・コア離隔などの不変条件を自動検証
- 大規模入力での性能ボトルネックを抑えるため、空間インデックス（例: R-tree / グリッドバケット）を適用
- 配置結果の品質回帰検知のため、golden snapshot テスト（`layout.csv` diff）と CI 自動比較を導入
- パイプラインをライブラリ API + CLI の二重インターフェースに分離し、再利用性とテスト容易性を向上
