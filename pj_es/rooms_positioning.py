import os
import json
import csv
import math
from dataclasses import dataclass
from typing import List, Dict, Tuple, Optional
import numpy as np

# ============================================
# 定数定義（敷地・建物グリッド）
# ============================================

# 敷地全体（SITE）のサイズ
SITE_X1 = 0
SITE_Y1 = 0
SITE_X2 = 49
SITE_Y2 = 38
SITE_AREA = (SITE_X2 - SITE_X1) * (SITE_Y2 - SITE_Y1)

# 建物（BLDG）の外形：既存CSVと揃える
BLDG_X1 = 9
BLDG_Y1 = 4
BLDG_X2 = 39
BLDG_Y2 = 34
BLDG_AREA = (BLDG_X2 - BLDG_X1) * (BLDG_Y2 - BLDG_Y1)

# CORE（コア）の標準サイズ（6㎡）
CORE_AREA = 6
CORE_WIDTH = 3   # 3m × 2m = 6㎡
CORE_HEIGHT = 2

# グリッドアライン（柱スパン=6m に合わせる）
GRID_ALIGN = 6
# スキャンステップも柱スパンに合わせて走査する
PLACEMENT_STEP = GRID_ALIGN

# ============================================
# データクラス定義
# ============================================

@dataclass
class RoomSpec:
    """object_raw.txt 内の 1室分の情報"""
    id: int
    name: str
    dept: str
    core: int
    area_m2: int
    notes: List[str]
    recommand_floor: List[str]
    name_jp: Optional[str] = None  # adjacency マッチ用の日本語名があれば使う


@dataclass
class PlacedRoom:
    """レイアウト済み1室分（CSV出力用）"""
    layer: str   # "F1" / "F2" / "F3" / "SITE" / "BLDG"
    name: str
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def area_m2(self) -> int:
        return (self.x2 - self.x1) * (self.y2 - self.y1)

    @property
    def center(self) -> Tuple[float, float]:
        return (self.x1 + (self.x2 - self.x1) / 2.0, self.y1 + (self.y2 - self.y1) / 2.0)

    def door_segment(self, side: str = "auto") -> Tuple[int, int, int, int]:
        """
        Return a small door segment on a given side ("left","right","top","bottom","auto").
        """
        w = self.x2 - self.x1
        h = self.y2 - self.y1
        if side == "auto":
            # prefer shortest side to minimize conflicts
            side = "left" if w <= h else "bottom"
        if side == "left":
            x = self.x1
            y1 = self.y1 + h // 2 - 1
            y2 = y1 + 1
            return (x, y1, x, y2)
        if side == "right":
            x = self.x2
            y1 = self.y1 + h // 2 - 1
            y2 = y1 + 1
            return (x, y1, x, y2)
        if side == "top":
            y = self.y2
            x1 = self.x1 + w // 2 - 1
            x2 = x1 + 1
            return (x1, y, x2, y)
        # bottom
        y = self.y1
        x1 = self.x1 + w // 2 - 1
        x2 = x1 + 1
        return (x1, y, x2, y)


# ============================================
# JSON 読み込み
# ============================================

def load_object_raw(path: str = os.path.join("outputs", "object_raw.txt")) -> Dict:
    """object_raw.txt(JSON) を読み込んで dict にして返す"""
    if not os.path.exists(path):
        raise FileNotFoundError(f"object_raw が見つかりません: {path}")

    with open(path, "r", encoding="utf-8") as f:
        text = f.read().strip()

    # もし ```json ... ``` で囲われていたら削除
    if text.startswith("```"):
        text = text.strip("` \n")
        # 最初の行に 'json' が付く場合を想定して1行目を飛ばす
        lines = text.splitlines()
        if lines and lines[0].startswith("json"):
            text = "\n".join(lines[1:])

    data = json.loads(text)
    return data


# ============================================
# 補助: フロアラベルの正規化
# ============================================

def normalize_floor_label(raw: str) -> Optional[str]:
    """
    "1F" / "F1" を "F1" に正規化。対象外なら None。
    """
    if not raw:
        return None
    s = raw.strip().upper()
    if s in ("1F", "F1"):
        return "F1"
    if s in ("2F", "F2"):
        return "F2"
    if s in ("3F", "F3"):
        return "F3"
    return None


# ============================================
# Floor / Zone / 室種 判定ロジック
# ============================================

def is_outdoor_or_exempt(room: RoomSpec) -> bool:
    """
    今回は「室内配置の対象外（SITE に配置）」とみなすものを判定。
    屋外遊戯場・イベント広場・屋上デッキ・駐車場など。
    dept が outside/屋外/外部 の場合も屋外扱い。
    """
    dept_lower = room.dept.lower()
    if any(k in dept_lower for k in ["outside", "屋外", "外部"]):
        return True

    outdoor_keywords = [
        "Outdoor playground",
        "Event plaza",
        "Rooftop deck",
        "deck",  # Playroom deck など
        "parking",
        "parking space",
        "park",
    ]
    for kw in outdoor_keywords:
        if kw.lower() in room.name.lower():
            return True
    # 「床面積に算入しない」系のものも、当面は室内レイアウト対象外にする
    joined_notes = " ".join(room.notes)
    if "床面積に算入しない" in joined_notes:
        return True
    return False


def place_outdoor_rooms(outdoor_rooms: List[RoomSpec]) -> List[PlacedRoom]:
    """
    屋外系（床面積算入外）を SITE レイヤーに配置する。
    外部帯（上・下・左・右）のいずれかに 1 件ずつ割り当てる（最大4件、最小3件は自動補完）。
    """
    # 帯の矩形定義
    bands = [
        ("top", (SITE_X1, BLDG_Y2, SITE_X2, SITE_Y2)),
        ("bottom", (SITE_X1, SITE_Y1, SITE_X2, BLDG_Y1)),
        ("left", (SITE_X1, BLDG_Y1, BLDG_X1, BLDG_Y2)),
        ("right", (BLDG_X2, BLDG_Y1, SITE_X2, BLDG_Y2)),
    ]

    # 件数を 3〜4 件に調整（不足時は自動生成して4件まで埋める、超過時は先頭4件まで）
    rooms = outdoor_rooms[:4]
    auto_idx = 1
    while len(rooms) < 4:
        rooms.append(
            RoomSpec(
                id=2000 + auto_idx,
                name=f"Outdoor space (auto {auto_idx})",
                dept="OUTDOOR",
                core=0,
                area_m2=0,
                notes=["auto-added outdoor"],
                recommand_floor=["SITE"],
            )
        )
        auto_idx += 1

    placed: List[PlacedRoom] = []

    # 各帯に1件ずつ割り当て（roomsが4未満なら上から順に割当）
    for band, room in zip(bands, rooms):
        _, (x1, y1, x2, y2) = band
        placed.append(PlacedRoom(layer="SITE", name=room.name, x1=x1, y1=y1, x2=x2, y2=y2))

    return placed


def normalize_side_label(raw: str) -> str:
    """
    site_zoning.recommended_zones の recommended_side を
    north / south / east / west / north-east / south-west / center に正規化。
    """
    if isinstance(raw, list):
        # 最初の要素を代表として扱う
        raw = raw[0] if raw else ""
    if not isinstance(raw, str):
        return "center"

    s = raw.lower()
    has_s = "south" in s
    has_n = "north" in s
    has_e = "east" in s
    has_w = "west" in s

    if has_n and has_e:
        return "north-east"
    if has_n and has_w:
        return "north-west"
    if has_s and has_e:
        return "south-east"
    if has_s and has_w:
        return "south-west"
    if has_n:
        return "north"
    if has_s:
        return "south"
    if has_e:
        return "east"
    if has_w:
        return "west"

    return "center"


def detect_preferred_side(room: RoomSpec, site_zoning: Dict) -> str:
    """
    recommended_zones を用いて、その室にとって好ましい方位ゾーンを推定。
    マッチしなければ、部門ごとのデフォルトにフォールバック。
    """
    recommended = site_zoning.get("recommended_zones", [])
    notes_jp = "".join(room.notes)

    # recommended_zones の target を、日本語メタ情報でマッチさせる
    for rec in recommended:
        target = rec.get("target", "")
        side = rec.get("recommended_side", "")
        if not side:
            continue

        # 部門名指定（例: "保育部門"）
        if target in room.dept:
            return normalize_side_label(side)

        # 室個別指定（例: "プレイルーム", "屋外遊戯場"）
        if target and target in notes_jp:
            return normalize_side_label(side)

    # マッチしなかった場合のデフォルト方位
    if room.dept == "保育部門":
        return "south"
    if room.dept == "コミュニティ部門":
        return "west"
    if room.dept == "共用部門":
        return "north"
    if room.dept == "CORE":
        return "center"

    return "center"


# ============================================
# adjacency 取り扱い
# ============================================

def build_adjacency_maps(adjacency_list: List[Dict]) -> Tuple[Dict[str, List[Tuple[str, str]]], Dict[str, List[Tuple[str, str]]]]:
    """
    adjacency_list から MUST / WANT の双方向マップを構築。
    戻り値: (must_map, want_map) 各キーは室名(str)、値は (相手名, type) のリスト。
    """
    must_map: Dict[str, List[Tuple[str, str]]] = {}
    want_map: Dict[str, List[Tuple[str, str]]] = {}

    for adj in adjacency_list:
        a = adj.get("a")
        b = adj.get("b")
        t = adj.get("type", "").upper()
        if not a or not b or t not in ("MUST", "WANT"):
            continue
        src = must_map if t == "MUST" else want_map
        src.setdefault(a, []).append((b, t))
        src.setdefault(b, []).append((a, t))
    return must_map, want_map


def rects_touch(a: PlacedRoom, b: PlacedRoom) -> bool:
    """
    2矩形が辺または頂点で接しているか判定（隙間なし）。
    """
    x_touch = not (a.x2 < b.x1 or b.x2 < a.x1)
    y_touch = not (a.y2 < b.y1 or b.y2 < a.y1)
    # 隙間なし
    if a.x2 == b.x1 or b.x2 == a.x1:
        return y_touch
    if a.y2 == b.y1 or b.y2 == a.y1:
        return x_touch
    return False


# ============================================
# 室サイズ（幅・奥行き）の決定ロジック
# ============================================

def factor_area(area: int) -> List[Tuple[int, int]]:
    """
    area の約数ペアリストを (w, h) で返す。
    w*h = area, w <= h として並べる。
    """
    pairs = []
    for w in range(1, int(math.sqrt(area)) + 1):
        if area % w == 0:
            h = area // w
            pairs.append((w, h))
    return pairs


def choose_room_dimensions(area: int, side: str) -> Tuple[int, int]:
    """
    面積と配置方位から、幅(w)・奥行き(h)を決める。
    グリッド(6m)にできるだけ揃え、方位に応じて横長/縦長/正方形を優先。
    - 面積 > 36㎡: 6mグリッド優先＋正方形寄せで細長い形状を抑制
    - 面積 <= 36㎡: 3:4 近辺の普通の長方形（箸状にならないように）
    """
    pairs = factor_area(area)
    if not pairs:
        # 万一割り切れない場合は、単純に sqrt に近い長方形にする
        w = int(math.sqrt(area))
        h = math.ceil(area / w)
        return w, h

    def alignment_score(wh: Tuple[int, int]) -> int:
        w, h = wh
        both = (w % GRID_ALIGN == 0) and (h % GRID_ALIGN == 0)
        one = (w % GRID_ALIGN == 0) or (h % GRID_ALIGN == 0)
        if both:
            return 0
        if one:
            return 1
        return 2

    def aspect_ratio_penalty(wh: Tuple[int, int], target: float) -> float:
        w, h = wh
        ratio = max(w / h, h / w)
        # 極端な細長さ(>3)は大きくペナルティ
        penalty = abs(ratio - target)
        if ratio > 3.0:
            penalty += (ratio - 3.0) * 5.0
        return penalty

    # 小規模(<=36㎡): 3:4 付近をターゲットに、箸状回避
    if area <= 36:
        target_ratio = 4 / 3
        if side in ("south", "north", "south-west", "south-east", "north-west", "north-east"):
            candidates = sorted(
                pairs,
                key=lambda wh: (
                    aspect_ratio_penalty(wh, target_ratio),
                    alignment_score(wh),
                    -wh[0],            # 横長を若干優先
                    abs(wh[0] - wh[1])
                )
            )
        elif side in ("east", "west"):
            candidates = sorted(
                pairs,
                key=lambda wh: (
                    aspect_ratio_penalty(wh, target_ratio),
                    alignment_score(wh),
                    -wh[1],            # 縦長を若干優先
                    abs(wh[0] - wh[1])
                )
            )
        else:
            candidates = sorted(
                pairs,
                key=lambda wh: (
                    aspect_ratio_penalty(wh, target_ratio),
                    alignment_score(wh),
                    abs(wh[0] - wh[1])
                )
            )
    else:
        # 大きめ(>36㎡): 6mグリッドを強く優先し、できるだけ正方形
        target_ratio = 1.0
        if side in ("south", "north", "south-west", "south-east", "north-west", "north-east"):
            candidates = sorted(
                pairs,
                key=lambda wh: (
                    alignment_score(wh),
                    aspect_ratio_penalty(wh, target_ratio),
                    -wh[0],            # 横長優先
                    abs(wh[0] - wh[1])
                )
            )
        elif side in ("east", "west"):
            candidates = sorted(
                pairs,
                key=lambda wh: (
                    alignment_score(wh),
                    aspect_ratio_penalty(wh, target_ratio),
                    -wh[1],            # 縦長優先
                    abs(wh[0] - wh[1])
                )
            )
        else:
            candidates = sorted(
                pairs,
                key=lambda wh: (
                    alignment_score(wh),
                    aspect_ratio_penalty(wh, target_ratio),
                    abs(wh[0] - wh[1])
                )
            )

    w, h = candidates[0]

    # 最終的に 30×30 の建物サイズを超えないように制限
    w = min(w, BLDG_X2 - BLDG_X1)
    h = min(h, BLDG_Y2 - BLDG_Y1)
    return w, h


# ============================================
# 建物内のゾーン矩形を算出
# ============================================

def get_zone_rect(side: str) -> Tuple[int, int, int, int]:
    """
    方位ラベルから、建物内のゾーン矩形(x1,y1,x2,y2)を決める。
    非常にシンプルな1/3分割ゾーニング。
    """
    width = BLDG_X2 - BLDG_X1
    height = BLDG_Y2 - BLDG_Y1

    x_mid1 = BLDG_X1 + width // 3
    x_mid2 = BLDG_X1 + 2 * width // 3
    y_mid1 = BLDG_Y1 + height // 3
    y_mid2 = BLDG_Y1 + 2 * height // 3

    if side == "south":
        return BLDG_X1, BLDG_Y1, BLDG_X2, y_mid1
    if side == "north":
        return BLDG_X1, y_mid2, BLDG_X2, BLDG_Y2
    if side == "west":
        return BLDG_X1, BLDG_Y1, x_mid1, BLDG_Y2
    if side == "east":
        return x_mid2, BLDG_Y1, BLDG_X2, BLDG_Y2
    if side == "south-west":
        return BLDG_X1, BLDG_Y1, x_mid1, y_mid1
    if side == "south-east":
        return x_mid2, BLDG_Y1, BLDG_X2, y_mid1
    if side == "north-west":
        return BLDG_X1, y_mid2, x_mid1, BLDG_Y2
    if side == "north-east":
        return x_mid2, y_mid2, BLDG_X2, BLDG_Y2

    # center or その他
    return BLDG_X1, BLDG_Y1, BLDG_X2, BLDG_Y2


def rects_overlap(a: PlacedRoom, b: PlacedRoom) -> bool:
    """2つの矩形が重なっているか判定"""
    if a.x1 >= b.x2 or a.x2 <= b.x1:
        return False
    if a.y1 >= b.y2 or a.y2 <= b.y1:
        return False
    return True


def can_place(
    x1: int,
    y1: int,
    w: int,
    h: int,
    existing: List[PlacedRoom],
    room_name: str = "tmp",
    is_core: bool = False,
) -> bool:
    """与えた矩形が既存の矩形と衝突せず、建物内に収まるかチェック。CORE 周辺に 6m 以上の離隔を確保。"""
    # 建物外に出ないように制約
    if x1 < BLDG_X1 or y1 < BLDG_Y1 or (x1 + w) > BLDG_X2 or (y1 + h) > BLDG_Y2:
        return False

    candidate = PlacedRoom(layer="F?", name="tmp", x1=x1, y1=y1, x2=x1 + w, y2=y1 + h)
    for r in existing:
        if rects_overlap(candidate, r):
            return False
        # CORE からの離隔を強制（CORE 以外のみ）：CORE を 6m ずつ膨らませた矩形と交差したら不可
        if not is_core and r.name in ("ELEV", "STAIR", "PS"):
            margin = GRID_ALIGN
            if not (candidate.x2 <= r.x1 - margin or candidate.x1 >= r.x2 + margin or
                    candidate.y2 <= r.y1 - margin or candidate.y1 >= r.y2 + margin):
                return False
    return True


def edge_positions(zx1: int, zy1: int, zx2: int, zy2: int, w: int, h: int, step: int) -> List[Tuple[int, int]]:
    """
    ゾーン矩形の外周に沿った配置候補座標を生成（重複は排除）。
    """
    coords = set()
    # 上端
    y = zy1
    for x in range(zx1, zx2 - w + 1, step):
        coords.add((x, y))
    # 下端
    y = max(zy1, zy2 - h)
    for x in range(zx1, zx2 - w + 1, step):
        coords.add((x, y))
    # 左端
    x = zx1
    for y in range(zy1, zy2 - h + 1, step):
        coords.add((x, y))
    # 右端
    x = max(zx1, zx2 - w)
    for y in range(zy1, zy2 - h + 1, step):
        coords.add((x, y))

    return list(coords)


def building_edge_positions(w: int, h: int, step: int) -> List[Tuple[int, int]]:
    """
    建物外形に沿った配置候補座標（外周優先）。
    """
    return edge_positions(BLDG_X1, BLDG_Y1, BLDG_X2, BLDG_Y2, w, h, step)


def building_edge_positions_by_side(w: int, h: int, step: int, side: str) -> List[Tuple[int, int]]:
    """
    方位に合わせて壁優先の候補を返す。side に応じて優先する壁を先に並べる。
    """
    walls = []
    if side in ("south", "south-west", "south-east"):
        walls.append(("south", BLDG_Y1))
    if side in ("north", "north-west", "north-east"):
        walls.append(("north", BLDG_Y2 - h))
    if side in ("west", "south-west", "north-west"):
        walls.append(("west", BLDG_X1))
    if side in ("east", "south-east", "north-east"):
        walls.append(("east", BLDG_X2 - w))

    # fallback: 全壁
    if not walls:
        walls = [("south", BLDG_Y1), ("north", BLDG_Y2 - h), ("west", BLDG_X1), ("east", BLDG_X2 - w)]

    coords = []
    for dir_, pos in walls:
        if dir_ == "south":
            y = pos
            for x in range(BLDG_X1, BLDG_X2 - w + 1, step):
                coords.append((x, y))
        elif dir_ == "north":
            y = pos
            for x in range(BLDG_X1, BLDG_X2 - w + 1, step):
                coords.append((x, y))
        elif dir_ == "west":
            x = pos
            for y in range(BLDG_Y1, BLDG_Y2 - h + 1, step):
                coords.append((x, y))
        elif dir_ == "east":
            x = pos
            for y in range(BLDG_Y1, BLDG_Y2 - h + 1, step):
                coords.append((x, y))
    return coords


def find_position_for_room(
    room: RoomSpec,
    layer: str,
    side: str,
    placed: List[PlacedRoom],
) -> Optional[PlacedRoom]:
    """
    指定レイヤー内で、room を side に応じたゾーンから順に配置可能な位置を探す。
    入らない場合はサイズを 6m 単位で段階的に縮小して再トライ。
    見つかれば PlacedRoom を返し、見つからなければ None。
    """
    # 望ましいゾーン矩形
    zx1, zy1, zx2, zy2 = get_zone_rect(side)

    def attempt_place(w: int, h: int) -> Optional[PlacedRoom]:
        # 建物外周でまずチェック（壁に寄せたい）
        for (x, y) in building_edge_positions(w, h, PLACEMENT_STEP):
            if can_place(x, y, w, h, placed, room.name, room.core == 1):
                return PlacedRoom(layer=layer, name=room.name, x1=x, y1=y, x2=x + w, y2=y + h)

        # 外周優先でチェック
        for (x, y) in edge_positions(zx1, zy1, zx2, zy2, w, h, PLACEMENT_STEP):
            if can_place(x, y, w, h, placed, room.name, room.core == 1):
                return PlacedRoom(layer=layer, name=room.name, x1=x, y1=y, x2=x + w, y2=y + h)

        # 希望ゾーン内をスキャン
        for y in range(zy1, zy2 - h + 1, PLACEMENT_STEP):
            for x in range(zx1, zx2 - w + 1, PLACEMENT_STEP):
                if can_place(x, y, w, h, placed, room.name, room.core == 1):
                    return PlacedRoom(layer=layer, name=room.name, x1=x, y1=y, x2=x + w, y2=y + h)

        # 希望ゾーンで入らなかった場合、建物全体で再スキャン（フォールバック）
        for y in range(BLDG_Y1, BLDG_Y2 - h + 1, PLACEMENT_STEP):
            for x in range(BLDG_X1, BLDG_X2 - w + 1, PLACEMENT_STEP):
                if can_place(x, y, w, h, placed, room.name, room.core == 1):
                    return PlacedRoom(layer=layer, name=room.name, x1=x, y1=y, x2=x + w, y2=y + h)
            return None

    # 元の面積でトライ
    w, h = choose_room_dimensions(room.area_m2, side)
    placed_room = attempt_place(w, h)
    if placed_room:
        return placed_room

    # 6㎡ずつ面積を削って（形状再計算しつつ）再挑戦
    area = room.area_m2
    for reduced_area in range(area - GRID_ALIGN, GRID_ALIGN - 1, -GRID_ALIGN):
        if reduced_area <= 0:
            break
        w, h = choose_room_dimensions(reduced_area, side)
        placed_room = attempt_place(w, h)
        if placed_room:
            return placed_room

    # どうしても入らない場合
    return None


def place_on_wall_first(room: RoomSpec, layer: str, side: str, placed: List[PlacedRoom]) -> Optional[PlacedRoom]:
    """
    最大室など、まず壁に貼り付けて配置したいときに使う。
    方位に合わせて優先壁を決め、壁沿いで配置可能な位置を探す。
    """
    w, h = choose_room_dimensions(room.area_m2, side)
    coords = building_edge_positions_by_side(w, h, PLACEMENT_STEP, side)
    for (x, y) in coords:
        if can_place(x, y, w, h, placed, room.name, room.core == 1):
            return PlacedRoom(layer=layer, name=room.name, x1=x, y1=y, x2=x + w, y2=y + h)

    # サイズを落としてでも壁沿いを試す
    area = room.area_m2
    for reduced_area in range(area - GRID_ALIGN, GRID_ALIGN - 1, -GRID_ALIGN):
        if reduced_area <= 0:
            break
        w, h = choose_room_dimensions(reduced_area, side)
        coords = building_edge_positions_by_side(w, h, PLACEMENT_STEP, side)
        for (x, y) in coords:
            if can_place(x, y, w, h, placed, room.name, room.core == 1):
                return PlacedRoom(layer=layer, name=room.name, x1=x, y1=y, x2=x + w, y2=y + h)
    return None


def place_in_corner(room: RoomSpec, layer: str, corner_idx: int, placed: List[PlacedRoom]) -> Optional[PlacedRoom]:
    """
    建物四隅に優先配置する。corner_idx 0:左下, 1:右下, 2:左上, 3:右上。
    指定コーナー座標を必ず矩形が含むように座標を決める。
    """
    target = [
        (BLDG_X1, BLDG_Y1),  # 左下
        (BLDG_X2, BLDG_Y1),  # 右下
        (BLDG_X1, BLDG_Y2),  # 左上
        (BLDG_X2, BLDG_Y2),  # 右上
    ][corner_idx]

    def place_with_size(w: int, h: int) -> Optional[PlacedRoom]:
        tx, ty = target
        # 四隅が互いに侵食しすぎないよう、最大サイズを建物半分にクリップ
        max_w = (BLDG_X2 - BLDG_X1) // 2
        max_h = (BLDG_Y2 - BLDG_Y1) // 2
        w = min(w, max_w)
        h = min(h, max_h)
        if corner_idx == 0:  # 左下
            x1, y1 = tx, ty
            x2, y2 = x1 + w, y1 + h
        elif corner_idx == 1:  # 右下
            x2, y1 = tx, ty
            x1, y2 = x2 - w, y1 + h
        elif corner_idx == 2:  # 左上
            x1, y2 = tx, ty
            x2, y1 = x1 + w, y2 - h
        else:  # 右上
            x2, y2 = tx, ty
            x1, y1 = x2 - w, y2 - h

        # 建物外に出ない
        if x1 < BLDG_X1 or y1 < BLDG_Y1 or x2 > BLDG_X2 or y2 > BLDG_Y2:
            return None
        if not can_place(x1, y1, w, h, placed, room.name, room.core == 1):
            return None
        # ターゲットコーナーが矩形に含まれるか
        if not (x1 <= tx <= x2 and y1 <= ty <= y2):
            return None
        return PlacedRoom(layer=layer, name=room.name, x1=x1, y1=y1, x2=x2, y2=y2)

    # 元の面積から 6㎡ ずつ落としながらトライ
    for area in range(room.area_m2, GRID_ALIGN - 1, -GRID_ALIGN):
        w, h = choose_room_dimensions(area, "center")
        pr = place_with_size(w, h)
        if pr:
            return pr
    return None


def place_adjacent_to(
    room: RoomSpec,
    layer: str,
    side: str,
    target: PlacedRoom,
    placed: List[PlacedRoom],
) -> Optional[PlacedRoom]:
    """
    既に配置済みの target に接する形で room を置く。
    左/右/下/上 の順に試す。
    """
    w, h = choose_room_dimensions(room.area_m2, side)

    def attempt(w: int, h: int) -> Optional[PlacedRoom]:
        candidates = []
        # 左側に付ける
        candidates.append((target.x1 - w, target.y1))
        # 右側
        candidates.append((target.x2, target.y1))
        # 下側
        candidates.append((target.x1, target.y1 - h))
        # 上側
        candidates.append((target.x1, target.y2))

        for (x, y) in candidates:
            if can_place(x, y, w, h, placed, room.name, room.core == 1):
                return PlacedRoom(layer=layer, name=room.name, x1=x, y1=y, x2=x + w, y2=y + h)
        return None

    placed_room = attempt(w, h)
    if placed_room:
        return placed_room

    # 面積を 6㎡ ずつ落としつつ接続を再トライ
    area = room.area_m2
    for reduced_area in range(area - GRID_ALIGN, GRID_ALIGN - 1, -GRID_ALIGN):
        if reduced_area <= 0:
            break
        w, h = choose_room_dimensions(reduced_area, side)
        placed_room = attempt(w, h)
        if placed_room:
            return placed_room
    return None


def ensure_must_adjacent(
    placed: List[PlacedRoom],
    must_pairs: List[Tuple[str, str]],
) -> List[PlacedRoom]:
    """
    MUST ペアが接していない場合、小さい方を動かして接触を試みる。
    """
    name_to_room: Dict[str, PlacedRoom] = {p.name: p for p in placed}
    updated = placed[:]

    for a, b in must_pairs:
        ra = name_to_room.get(a)
        rb = name_to_room.get(b)
        if not ra or not rb:
            continue
        if rects_touch(ra, rb):
            continue

        # 小さい方を動かす
        if ra.area_m2 <= rb.area_m2:
            mover, anchor = ra, rb
        else:
            mover, anchor = rb, ra

        others = [p for p in updated if p.name != mover.name]
        new_pos = place_adjacent_to(
            RoomSpec(id=0, name=mover.name, dept="", core=0, area_m2=mover.area_m2, notes=[], recommand_floor=[]),
            mover.layer,
            "center",
            anchor,
            others,
        )
        if new_pos:
            updated = [p for p in updated if p.name != mover.name] + [new_pos]
            name_to_room[mover.name] = new_pos

    return updated


def ensure_want_adjacent(
    placed: List[PlacedRoom],
    want_pairs: List[Tuple[str, str]],
) -> List[PlacedRoom]:
    """
    WANT ペアが接していない場合、小さい方を動かして接触を試みる（失敗しても元の位置を保持）。
    """
    name_to_room: Dict[str, PlacedRoom] = {p.name: p for p in placed}
    updated = placed[:]

    for a, b in want_pairs:
        ra = name_to_room.get(a)
        rb = name_to_room.get(b)
        if not ra or not rb:
            continue
        if rects_touch(ra, rb):
            continue

        # 小さい方を動かす
        if ra.area_m2 <= rb.area_m2:
            mover, anchor = ra, rb
        else:
            mover, anchor = rb, ra

        others = [p for p in updated if p.name != mover.name]
        new_pos = place_adjacent_to(
            RoomSpec(id=0, name=mover.name, dept="", core=0, area_m2=mover.area_m2, notes=[], recommand_floor=[]),
            mover.layer,
            "center",
            anchor,
            others,
        )
        if new_pos:
            updated = [p for p in updated if p.name != mover.name] + [new_pos]
            name_to_room[mover.name] = new_pos

    return updated


# ============================================
# 後処理ヘルパー
# ============================================

def reduce_empty_space(placed_all: List[PlacedRoom]) -> List[PlacedRoom]:
    """
    フロアごとの空きが 35% を超える場合、非コア室を 6m 単位で拡張して空き率を下げる。
    """
    def floor_areas(floor_rooms: List[PlacedRoom]) -> Tuple[int, int, float]:
        total = (BLDG_X2 - BLDG_X1) * (BLDG_Y2 - BLDG_Y1)
        filled = sum((r.x2 - r.x1) * (r.y2 - r.y1) for r in floor_rooms)
        empty_ratio = 1.0 - (filled / total) if total > 0 else 0.0
        return filled, total, empty_ratio

    def try_expand_room(pr: PlacedRoom, others: List[PlacedRoom]) -> Optional[PlacedRoom]:
        step = GRID_ALIGN
        is_core = pr.name in ("ELEV", "STAIR", "PS")
        candidates = [
            (pr.x1, pr.y1, pr.x2 + step, pr.y2),  # east
            (pr.x1 - step, pr.y1, pr.x2, pr.y2),  # west
            (pr.x1, pr.y1, pr.x2, pr.y2 + step),  # north
            (pr.x1, pr.y1 - step, pr.x2, pr.y2),  # south
        ]
        for (x1, y1, x2, y2) in candidates:
            if x1 < BLDG_X1 or y1 < BLDG_Y1 or x2 > BLDG_X2 or y2 > BLDG_Y2:
                continue
            w_new = x2 - x1
            h_new = y2 - y1
            if not can_place(x1, y1, w_new, h_new, others, pr.name, is_core):
                continue
            return PlacedRoom(pr.layer, pr.name, x1, y1, x2, y2)
        return None

    new_all: List[PlacedRoom] = [p for p in placed_all if p.layer not in ("F1", "F2", "F3")]
    for floor in ("F1", "F2", "F3"):
        floor_rooms = [p for p in placed_all if p.layer == floor]
        if not floor_rooms:
            continue
        filled, total, empty_ratio = floor_areas(floor_rooms)
        attempts = 0
        while empty_ratio > 0.35 and attempts < 200:
            attempts += 1
            grew = False
            for i, pr in enumerate(floor_rooms):
                if pr.name in ("ELEV", "STAIR", "PS"):
                    continue
                others = [o for o in floor_rooms if o is not pr]
                expanded = try_expand_room(pr, others)
                if expanded:
                    floor_rooms[i] = expanded
                    filled, _, empty_ratio = floor_areas(floor_rooms)
                    grew = True
                    break  # 再計算してループ再判定
            if not grew:
                break
        new_all.extend(floor_rooms)

    return new_all


def remove_pockets(placed_all: List[PlacedRoom]) -> List[PlacedRoom]:
    """
    外周から到達できない空きセルのポケットを検出し、隣接室を 6m 縮小して通路を作る。
    """
    def find_pockets(floor_rooms: List[PlacedRoom], resolution: float = 1.0) -> List[Tuple[int, int, int, int]]:
        grid = build_occupancy_grid(floor_rooms, resolution=resolution)
        h, w = grid.shape
        reachable = np.zeros_like(grid, dtype=np.uint8)
        from collections import deque
        q = deque()
        for x in range(w):
            if grid[0, x] == 0:
                q.append((x, 0))
            if grid[h - 1, x] == 0:
                q.append((x, h - 1))
        for y in range(h):
            if grid[y, 0] == 0:
                q.append((0, y))
            if grid[y, w - 1] == 0:
                q.append((w - 1, y))
        while q:
            x, y = q.popleft()
            if not (0 <= x < w and 0 <= y < h):
                continue
            if reachable[y, x] or grid[y, x] == 1:
                continue
            reachable[y, x] = 1
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                q.append((x + dx, y + dy))

        pockets: List[Tuple[int, int, int, int]] = []
        visited = np.zeros_like(grid, dtype=np.uint8)
        for y in range(h):
            for x in range(w):
                if grid[y, x] == 0 and reachable[y, x] == 0 and visited[y, x] == 0:
                    q = deque()
                    q.append((x, y))
                    visited[y, x] = 1
                    xs, ys = [x], [y]
                    while q:
                        cx, cy = q.popleft()
                        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                            nx, ny = cx + dx, cy + dy
                            if 0 <= nx < w and 0 <= ny < h and grid[ny, nx] == 0 and reachable[ny, nx] == 0 and visited[ny, nx] == 0:
                                visited[ny, nx] = 1
                                q.append((nx, ny))
                                xs.append(nx)
                                ys.append(ny)
                    pockets.append((min(xs), min(ys), max(xs) + 1, max(ys) + 1))
        return pockets

    def shrink_toward(room: PlacedRoom, px: float, py: float, others: List[PlacedRoom]) -> Optional[PlacedRoom]:
        step = GRID_ALIGN
        dx = px - ((room.x1 + room.x2) / 2)
        dy = py - ((room.y1 + room.y2) / 2)
        is_core = room.name in ("ELEV", "STAIR", "PS")

        if abs(dx) >= abs(dy):
            if dx > 0:
                x1, x2 = room.x1, room.x2 - step
            else:
                x1, x2 = room.x1 + step, room.x2
            y1, y2 = room.y1, room.y2
        else:
            if dy > 0:
                y1, y2 = room.y1, room.y2 - step
            else:
                y1, y2 = room.y1 + step, room.y2
            x1, x2 = room.x1, room.x2

        if x2 - x1 < step or y2 - y1 < step:
            return None
        w = x2 - x1
        h = y2 - y1
        if not can_place(x1, y1, w, h, others, room.name, is_core):
            return None
        return PlacedRoom(layer=room.layer, name=room.name, x1=x1, y1=y1, x2=x2, y2=y2)

    final_all: List[PlacedRoom] = [p for p in placed_all if p.layer not in ("F1", "F2", "F3")]
    for floor in ("F1", "F2", "F3"):
        floor_rooms = [p for p in placed_all if p.layer == floor]
        if not floor_rooms:
            continue
        attempts = 0
        while attempts < 50:
            attempts += 1
            pockets = find_pockets(floor_rooms, resolution=1.0)
            if not pockets:
                break
            changed = False
            pockets = sorted(pockets, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
            for (px1, py1, px2, py2) in pockets:
                pcx = BLDG_X1 + (px1 + px2) / 2.0
                pcy = BLDG_Y1 + (py1 + py2) / 2.0

                def dist_to_room(r: PlacedRoom) -> float:
                    rx = (r.x1 + r.x2) / 2.0
                    ry = (r.y1 + r.y2) / 2.0
                    return abs(rx - pcx) + abs(ry - pcy)
                target = min(floor_rooms, key=dist_to_room)
                others = [o for o in floor_rooms if o is not target]
                shrunk = shrink_toward(target, pcx, pcy, others)
                if shrunk:
                    floor_rooms = [shrunk if r is target else r for r in floor_rooms]
                    changed = True
                    break
            if not changed:
                break
        final_all.extend(floor_rooms)

    return final_all


def attach_doors(placed_all: List[PlacedRoom]) -> List[PlacedRoom]:
    """CORE/室に DOOR_* を追加して返す。"""
    door_targets = [p for p in placed_all if p.layer in ("F1", "F2", "F3") and not p.name.startswith("DOOR_")]
    doors = generate_doors(door_targets)
    return placed_all + doors


# ============================================
# グリッド占有と経路チェック
# ============================================

def build_occupancy_grid(placed: List[PlacedRoom], resolution: float = 1.0) -> np.ndarray:
    """
    建物領域を resolution[m] グリッドに分割し、配置矩形を占有としてマーキングした 2D 配列を返す。
    """
    width = int((BLDG_X2 - BLDG_X1) / resolution)
    height = int((BLDG_Y2 - BLDG_Y1) / resolution)
    grid = np.zeros((height, width), dtype=np.int32)  # room index用

    def to_idx(x: float, y: float) -> Tuple[int, int]:
        ix = int((x - BLDG_X1) / resolution)
        iy = int((y - BLDG_Y1) / resolution)
        return ix, iy

    for r in placed:
        if r.layer not in ("F1", "F2", "F3"):
            continue
        x1i, y1i = to_idx(r.x1, r.y1)
        x2i, y2i = to_idx(r.x2, r.y2)
        grid[y1i:y2i, x1i:x2i] = 1  # 占有を1で示す

    return grid


def is_path_exists(grid: np.ndarray, start: Tuple[int, int], goal: Tuple[int, int]) -> bool:
    """
    単純な4近傍BFSで経路有無だけ判定。grid=1 は壁、0 は通行可。
    """
    h, w = grid.shape
    sx, sy = start
    gx, gy = goal
    if not (0 <= sx < w and 0 <= sy < h and 0 <= gx < w and 0 <= gy < h):
        return False
    if grid[sy, sx] == 1 or grid[gy, gx] == 1:
        return False
    visited = np.zeros_like(grid, dtype=np.uint8)
    queue = [(sx, sy)]
    visited[sy, sx] = 1
    dirs = [(1,0),(-1,0),(0,1),(0,-1)]
    while queue:
        x, y = queue.pop(0)
        if x == gx and y == gy:
            return True
        for dx, dy in dirs:
            nx, ny = x+dx, y+dy
            if 0 <= nx < w and 0 <= ny < h and not visited[ny, nx] and grid[ny, nx] == 0:
                visited[ny, nx] = 1
                queue.append((nx, ny))
    return False


# ============================================
# CORE（ELEV / STAIR / PS）の配置
# ============================================

def place_core_rooms(rooms: List[RoomSpec]) -> List[PlacedRoom]:
    """
    CORE = 1 の室(ELEV, STAIR, PS)を、1F/2F/3F 全てに同一座標で配置。
    とりあえず建物中央付近に 3つ横並びで配置する。
    """
    placed: List[PlacedRoom] = []

    # 建物中央付近の基準点
    center_x = (BLDG_X1 + BLDG_X2) // 2
    center_y = (BLDG_Y1 + BLDG_Y2) // 2

    # 左から順に ELEV, STAIR, PS を並べる
    # 横方向に CORE_WIDTH 分だけずらしていく
    core_rooms = [r for r in rooms if r.core == 1]
    core_rooms_sorted = sorted(core_rooms, key=lambda r: r.name)

    start_x = center_x - CORE_WIDTH  # おおざっぱに中央付近から
    y1 = center_y - CORE_HEIGHT // 2

    for i, room in enumerate(core_rooms_sorted):
        x1 = start_x + i * CORE_WIDTH
        for layer in ("F1", "F2", "F3"):
            pr = PlacedRoom(
                layer=layer,
                name=room.name,
                x1=x1,
                y1=y1,
                x2=x1 + CORE_WIDTH,
                y2=y1 + CORE_HEIGHT,
            )
            placed.append(pr)

    return placed


# ============================================
# 後処理: 壁寄せコンパクション
# ============================================

def slide_to_wall(pr: PlacedRoom, others: List[PlacedRoom]) -> PlacedRoom:
    """
    既存配置を保ったまま、対象矩形を最も近い建物外周方向へスライドさせる。
    左・右・下・上のうち距離が最小の壁に寄せる。
    """
    distances = {
        "left": pr.x1 - BLDG_X1,
        "right": BLDG_X2 - pr.x2,
        "down": pr.y1 - BLDG_Y1,
        "up": BLDG_Y2 - pr.y2,
    }
    direction = min(distances, key=lambda k: distances[k])
    dx, dy = 0, 0
    step = PLACEMENT_STEP

    def collided(x1: int, y1: int) -> bool:
        test = PlacedRoom(pr.layer, pr.name, x1, y1, x1 + (pr.x2 - pr.x1), y1 + (pr.y2 - pr.y1))
        for o in others:
            if rects_overlap(test, o):
                return True
        return False

    if direction == "left":
        x = pr.x1
        while x - step >= BLDG_X1 and not collided(x - step, pr.y1):
            x -= step
        dx = x - pr.x1
    elif direction == "right":
        x = pr.x1
        while x + (pr.x2 - pr.x1) + step <= BLDG_X2 and not collided(x + step, pr.y1):
            x += step
        dx = x - pr.x1
    elif direction == "down":
        y = pr.y1
        while y - step >= BLDG_Y1 and not collided(pr.x1, y - step):
            y -= step
        dy = y - pr.y1
    elif direction == "up":
        y = pr.y1
        while y + (pr.y2 - pr.y1) + step <= BLDG_Y2 and not collided(pr.x1, y + step):
            y += step
        dy = y - pr.y1

    return PlacedRoom(pr.layer, pr.name, pr.x1 + dx, pr.y1 + dy, pr.x2 + dx, pr.y2 + dy)


def compact_floor(placed: List[PlacedRoom]) -> List[PlacedRoom]:
    """
    同一フロアの矩形群を、他室に衝突しない範囲で壁方向に寄せて整列。
    CORE は動かさない。
    """
    moved: List[PlacedRoom] = []
    static = [p for p in placed if p.name in ("ELEV", "STAIR", "PS")]
    movables = [p for p in placed if p.name not in ("ELEV", "STAIR", "PS")]

    # 既存順序でスライド（衝突判定は直前までに確定したもの + static）
    for pr in movables:
        others = static + moved + [p for p in movables if p is not pr]
        slid = slide_to_wall(pr, others)
        moved.append(slid)

    return static + moved


# ============================================
# レイアウト全体の生成
# ============================================

# ============================================
# 簡略版レイアウト生成（再定義）
# ============================================

def build_layout_from_json(data: Dict) -> List[PlacedRoom]:
    """
    コーナー固定 + 隣接優先 + 壁優先で単純配置する版。
    ドア生成・経路チェック・コンパクションは行わない。
    """
    objects = [
        RoomSpec(
            id=obj["id"],
            name=obj["name"],
            dept=obj["dept"],
            core=obj.get("core", 0),
            area_m2=int(obj["area_m2"]),
            notes=obj.get("notes", []),
            recommand_floor=obj.get("recommand_floor", []),
        )
        for obj in data.get("objects", [])
    ]
    site_zoning = data.get("site_zoning", {})
    adjacency_list = data.get("adjacency", [])
    must_map, want_map = build_adjacency_maps(adjacency_list)

    placed_all: List[PlacedRoom] = []

    # SITE / BLDG フレーム
    placed_all.append(PlacedRoom(layer="SITE", name="SITE", x1=SITE_X1, y1=SITE_Y1, x2=SITE_X2, y2=SITE_Y2))
    placed_all.append(PlacedRoom(layer="BLDG", name="BLDG", x1=BLDG_X1, y1=BLDG_Y1, x2=BLDG_X2, y2=BLDG_Y2))

    # 屋外（不足時は自動補完で4帯を埋める）
    outdoor_rooms: List[RoomSpec] = [r for r in objects if r.core == 0 and is_outdoor_or_exempt(r)]
    if not outdoor_rooms:
        defaults = [("PLAY", 168), ("EVTPL", 154), ("SVCY", 105), ("PARKING", 238)]
        outdoor_rooms = [
            RoomSpec(
                id=1000 + i,
                name=name,
                dept="outside",
                core=0,
                area_m2=area,
                notes=["auto-added outdoor facility"],
                recommand_floor=["SITE"],
            )
            for i, (name, area) in enumerate(defaults, 1)
        ]
    placed_all.extend(place_outdoor_rooms(outdoor_rooms))

    # CORE 固定
    placed_all.extend(place_core_rooms(objects))

    # 室内対象
    indoor_rooms: List[RoomSpec] = [r for r in objects if r.core == 0 and not is_outdoor_or_exempt(r)]

    def possible_floors(room: RoomSpec) -> List[str]:
        floors: List[str] = []
        for fl in room.recommand_floor:
            norm = normalize_floor_label(fl)
            if norm in ("F1", "F2", "F3"):
                floors.append(norm)
        return floors if floors else ["F1", "F2", "F3"]

    # 面積バランスで各階へ
    floor_buckets: Dict[str, List[RoomSpec]] = {"F1": [], "F2": [], "F3": []}
    floor_area_sum: Dict[str, int] = {"F1": 0, "F2": 0, "F3": 0}
    for room in sorted(indoor_rooms, key=lambda r: r.area_m2, reverse=True):
        candidates = possible_floors(room)
        target_floor = min(candidates, key=lambda f: floor_area_sum.get(f, 0))
        floor_buckets[target_floor].append(room)
        floor_area_sum[target_floor] += room.area_m2

    # 各階の配置
    for floor in ("F1", "F2", "F3"):
        placed_list = [p for p in placed_all if p.layer == floor]
        placed_by_name: Dict[str, PlacedRoom] = {p.name: p for p in placed_list}
        rooms_sorted = sorted(floor_buckets[floor], key=lambda r: r.area_m2, reverse=True)

        for idx, room in enumerate(rooms_sorted):
            side = detect_preferred_side(room, site_zoning)
            pr: Optional[PlacedRoom] = None

            # コーナー4室を必須で配置（左下,右下,左上,右上）
            if idx < 4:
                pr = place_in_corner(room, floor, idx, placed_list)
                if pr is None:
                    raise RuntimeError(f"Corner placement failed for {room.name} on {floor} (corner {idx})")
            else:
                # MUST 隣接
                for adj_room_name, adj_type in must_map.get(room.name, []):
                    if adj_type != "MUST":
                        continue
                    neighbor = placed_by_name.get(adj_room_name)
                    if neighbor:
                        pr = place_adjacent_to(room, floor, side, neighbor, placed_list)
                        if pr:
                            break
                # WANT 隣接
                if pr is None:
                    for adj_room_name, adj_type in want_map.get(room.name, []):
                        if adj_type != "WANT":
                            continue
                        neighbor = placed_by_name.get(adj_room_name)
                        if neighbor:
                            pr = place_adjacent_to(room, floor, side, neighbor, placed_list)
                            if pr:
                                break
                # 壁優先
                if pr is None:
                    pr = place_on_wall_first(room, floor, side, placed_list)
                # 通常探索
                if pr is None:
                    pr = find_position_for_room(room, floor, side, placed_list)

            if pr is None:
                print(f"[WARN] {room.name} を {floor} に配置できませんでした（area={room.area_m2}）")
                continue

            placed_list.append(pr)
            placed_by_name[room.name] = pr
            placed_all.append(pr)

    placed_all = reduce_empty_space(placed_all)
    placed_all = remove_pockets(placed_all)
    placed_all = attach_doors(placed_all)

    return placed_all


# ============================================
# CSV 出力
# ============================================

def write_layout_csv(placed: List[PlacedRoom], path: str = os.path.join("outputs", "layout.csv")) -> None:
    """
    layout.csv を出力する。
    形式: layer,name,x1,y1,x2,y2,area_m2
    """
    if not os.path.exists(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path), exist_ok=True)

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["layer", "name", "x1", "y1", "x2", "y2", "area_m2"])

        for r in placed:
            writer.writerow([r.layer, r.name, r.x1, r.y1, r.x2, r.y2, r.area_m2])

    print(f">> layout.csv 出力完了: {path}")


def generate_doors(placed: List[PlacedRoom]) -> List[PlacedRoom]:
    """
    各室に簡易的なドア線分を生成し、PlacedRoom として返す（area_m2 は 0）。
    EV/STAIR/PS を基準に、同フロアの室がどの方向にあるかでドア位置を決定する。
    """
    doors: List[PlacedRoom] = []
    by_layer: Dict[str, List[PlacedRoom]] = {"F1": [], "F2": [], "F3": []}
    for p in placed:
        if p.layer in by_layer:
            by_layer[p.layer].append(p)

    for layer, rooms in by_layer.items():
        grid = build_occupancy_grid(rooms, resolution=1.0)
        elev_centers = [r.center for r in rooms if r.name == "ELEV"]
        cores = [r for r in rooms if r.name in ("ELEV", "STAIR", "PS")]
        noncores = [r for r in rooms if r.name not in ("ELEV", "STAIR", "PS")]
        # EV/STAIR/PS にドア追加
        for core in cores:
            dir_ = choose_door_side(core, grid, resolution=1.0, elev_centers=elev_centers)
            x1, y1, x2, y2 = core.door_segment(dir_)
            doors.append(PlacedRoom(layer=layer, name=f"DOOR_{core.name}", x1=x1, y1=y1, x2=x2, y2=y2))
            # grid に影響を与えない（ドアは通路として扱う）
        # 各室にも1枚ずつドア追加（CORE 以外）
        for r in noncores:
            dir_ = choose_door_side(r, grid, resolution=1.0, elev_centers=elev_centers)
            x1, y1, x2, y2 = r.door_segment(dir_)
            doors.append(PlacedRoom(layer=layer, name=f"DOOR_{r.name}", x1=x1, y1=y1, x2=x2, y2=y2))

    return doors


def door_midpoint(pr: PlacedRoom) -> Tuple[float, float]:
    return ((pr.x1 + pr.x2) / 2.0, (pr.y1 + pr.y2) / 2.0)


def choose_door_side(room: PlacedRoom, grid: np.ndarray, resolution: float = 1.0, elev_centers: Optional[List[Tuple[float, float]]] = None) -> str:
    """
    周囲の空きセルを見て、外部空間側の面を選ぶ。空きが無ければ auto。
    elev_centers があれば、エレベーター方向を優先する。
    """
    h, w = grid.shape

    def cell_free(x: int, y: int) -> bool:
        return 0 <= x < w and 0 <= y < h and grid[y, x] == 0

    def to_idx(x: float, y: float) -> Tuple[int, int]:
        ix = int((x - BLDG_X1) / resolution)
        iy = int((y - BLDG_Y1) / resolution)
        return ix, iy

    w_room = room.x2 - room.x1
    h_room = room.y2 - room.y1
    candidates = []

    # left
    x, y = to_idx(room.x1, room.y1 + h_room / 2)
    if cell_free(x - 1, y):
        candidates.append("left")
    # right
    x, y = to_idx(room.x2, room.y1 + h_room / 2)
    if cell_free(x + 1, y):
        candidates.append("right")
    # bottom
    x, y = to_idx(room.x1 + w_room / 2, room.y1)
    if cell_free(x, y - 1):
        candidates.append("bottom")
    # top
    x, y = to_idx(room.x1 + w_room / 2, room.y2)
    if cell_free(x, y + 1):
        candidates.append("top")

    # エレベーター方向を優先（非COREのみ）
    if elev_centers and room.name not in ("ELEV", "STAIR", "PS"):
        rx = (room.x1 + room.x2) / 2.0
        ry = (room.y1 + room.y2) / 2.0
        # 最も近いEV
        ex, ey = min(elev_centers, key=lambda c: abs(c[0] - rx) + abs(c[1] - ry))
        dx = ex - rx
        dy = ey - ry
        if abs(dx) >= abs(dy):
            preferred = "right" if dx >= 0 else "left"
        else:
            preferred = "top" if dy >= 0 else "bottom"
        if preferred in candidates:
            return preferred

    if candidates:
        return candidates[0]  # 優先順は left→right→bottom→top
    return "auto"


def check_floor_connectivity(
    floor_rooms: List[PlacedRoom],
    doors: List[PlacedRoom],
    resolution: float = 1.0
) -> List[str]:
    """
    EV/STAIR/PS のドアを起点とし、各室のドアまで到達できない部屋名を返す。
    """
    grid = build_occupancy_grid(floor_rooms, resolution=resolution)
    # ドアの中点をグリッド座標に変換
    def to_idx(pt: Tuple[float, float]) -> Tuple[int, int]:
        x, y = pt
        ix = int((x - BLDG_X1) / resolution)
        iy = int((y - BLDG_Y1) / resolution)
        return ix, iy

    starts = []
    targets: Dict[str, Tuple[int, int]] = {}
    for d in doors:
        mid = to_idx(door_midpoint(d))
        if any(key in d.name for key in ("DOOR_ELEV", "DOOR_STAIR", "DOOR_PS")):
            starts.append(mid)
        else:
            room_name = d.name.replace("DOOR_", "", 1)
            targets[room_name] = mid

    unreachable = []
    for room_name, goal in targets.items():
        reachable = False
        for s in starts:
            if is_path_exists(grid, s, goal):
                reachable = True
                break
        if not reachable:
            unreachable.append(room_name)
    return unreachable


def try_reposition_room(
    room: RoomSpec,
    floor: str,
    side: str,
    placed_list: List[PlacedRoom],
) -> Optional[PlacedRoom]:
    """
    再配置を試みる。面積は変更せず位置のみ再探索。
    """
    pr = find_position_for_room(room, floor, side, placed_list)
    if pr:
        return pr
    return None





# ============================================
# メイン
# ============================================

def main():
    """
    - outputs/object_raw.txt を読み込む
    - 室配置アルゴリズムで 1F/2F/3F に室を配置
    - outputs/layout.csv を出力
    """
    json_path = os.path.join("outputs", "object_raw.txt")
    data = load_object_raw(json_path)

    placed = build_layout_from_json(data)
    write_layout_csv(placed)


if __name__ == "__main__":
    main()
