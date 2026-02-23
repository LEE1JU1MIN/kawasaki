import os, re
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, FancyArrowPatch, Polygon, Circle
from matplotlib.lines import Line2D
from PIL import Image

# -------- CONFIG --------
CSV_PATH = "outputs/layout.csv"

# ドア短線（tick）設定
DOOR_TICK_LEN = 1.6   # ドア短線（tick）の長さ（図面座標単位）
DOOR_TICK_LW  = 1.0   # ドア短線の線幅

# 柱設定（50cm x 50cm）
PILLAR_SIZE_M    = 0.5   # 柱の一辺（m）
PILLAR_EDGE_LW   = 1.2   # 柱枠の線幅
PILLAR_EDGE_COL  = "black"

# 柱グリッドのピッチ（m）
PILLAR_GRID_STEP = 6.0

GRID_STEP = 5   # grid spacing
DPI = 220       # image DPI

# 塗りつぶし色
SITE_FILL_COLOR = "#f5e6cc"  # 薄茶色（SITE サブ領域）
BLDG_FILL_COLOR = "#e6e6e6"  # 薄いグレー（建物内）

# 「name」がこのプレフィックスで始まる場合、建物内と同じ色で塗りつぶし＋枠線なし
FILL_LIKE_BLDG_NAME_PREFIXES = ["HALL","ENT_HALL","VOID"]

# ------------------------
# Output filenames
img1 = CSV_PATH + "_f1.png"
img2 = CSV_PATH + "_f2.png"
img3 = CSV_PATH + "_f3.png"
combined_path = CSV_PATH + "_conbined.png"  # 既存名を踏襲

df = pd.read_csv(CSV_PATH)

# Normalize: ensure ints
for c in ["x1","y1","x2","y2"]:
    df[c] = df[c].astype(int)

# Canvas extents from SITE if present
if "SITE" in df["layer"].unique():
    site_rows = df[(df["layer"]=="SITE") & (df["name"]=="SITE")]
    if not site_rows.empty:
        max_x = int(site_rows.iloc[0]["x2"])
        max_y = int(site_rows.iloc[0]["y2"])
    else:
        max_x = int(df[["x1","x2"]].values.max())
        max_y = int(df[["y1","y2"]].values.max())
else:
    max_x = int(df[["x1","x2"]].values.max())
    max_y = int(df[["y1","y2"]].values.max())

def is_door_name(name: str) -> bool:
    n = str(name).strip()
    u = n.upper()
    if ("DOOR" in u) or ("ドア" in n) or ("扉" in n):
        return True
    if re.fullmatch(r"D\d+", u):  # D1, D2 ...
        return True
    if re.fullmatch(r"DR\d+", u): # DR1 ...
        return True
    if re.match(r"DOOR[-_A-Z0-9]*", u):
        return True
    return False

def is_pillar_name(name: str) -> bool:
    """柱の名称検出（日本語/英語/略称を幅広くカバー）。"""
    n = str(name).strip()
    u = n.upper()
    if ("柱" in n) or ("PILLAR" in u) or ("COLUMN" in u) or re.fullmatch(r"COL(\d+)?", u):
        return True
    return False

# 「name」が指定プレフィックスで始まるかどうか判定
def should_fill_like_bldg(name: str) -> bool:
    n = str(name).strip()
    for p in FILL_LIKE_BLDG_NAME_PREFIXES:
        if n.startswith(p):
            return True
    return False

def door_segment_from_rect(x1,y1,x2,y2):
    """ドア矩形から、長辺方向の中心線の両端点(p1->p2)を返す。"""
    w, h = (x2-x1), (y2-y1)
    cx, cy = x1 + w/2, y1 + h/2
    if abs(w) >= abs(h):
        p1 = (x1, cy); p2 = (x2, cy)  # 横長 → 中心水平線
    else:
        p1 = (cx, y1); p2 = (cx, y2)  # 縦長 → 中心垂直線
    return p1, p2

def draw_door_tick(ax, x1, y1, x2, y2,
                   length=DOOR_TICK_LEN, edge_lw=DOOR_TICK_LW):
    """
    ドア線分(x1,y1)-(x2,y2)の中点を中心に、
    ドアが『縦方向』なら横向きtick、『横方向』なら縦向きtickを描画。
    （新しい線分の中点は元線分の中点と一致）
    """
    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0  # 中点
    dx, dy = (x2 - x1), (y2 - y1)

    # 軸方向の判定
    is_vertical = False
    is_horizontal = False
    if x1 == x2 and y1 != y2:
        is_vertical = True
    elif y1 == y2 and x1 != x2:
        is_horizontal = True
    else:
        # 斜めや矩形由来の中心線など：長さ比較で判定
        if abs(dx) < abs(dy):
            is_vertical = True   # y変化が大きい → 縦
        else:
            is_horizontal = True # x変化が大きい → 横

    half = length / 2.0
    if is_vertical:
        # 横向きtick（x方向）
        xA, yA = mx - half, my
        xB, yB = mx + half, my
    else:
        # 縦向きtick（y方向）
        xA, yA = mx, my - half
        xB, yB = mx, my + half

    ax.add_line(Line2D([xA, xB], [yA, yB],
                       linewidth=edge_lw, color="black", zorder=6))

def draw_dimension(ax, x1, y1, x2, y2, offset=1.6, is_horizontal=True, label=None):
    """寸法線（点線両矢印＋補助線）。"""
    if is_horizontal:
        ax.add_line(Line2D([x1, x1], [y1, y1 - offset], linewidth=1))
        ax.add_line(Line2D([x2, x2], [y2, y2 - offset], linewidth=1))
        ax.add_patch(FancyArrowPatch((x1, y1 - offset), (x2, y2 - offset),
                                     arrowstyle="<->", mutation_scale=10,
                                     linewidth=1, linestyle=":"))
        if label is None: label = f"{abs(x2-x1)} m"
        ax.text((x1+x2)/2, y1 - offset - 1.2, label, ha="center", va="top")
    else:
        ax.add_line(Line2D([x1 - offset, x1], [y1, y1], linewidth=1))
        ax.add_line(Line2D([x2 - offset, x2], [y2, y2], linewidth=1))
        ax.add_patch(FancyArrowPatch((x1 - offset, y1), (x2 - offset, y2),
                                     arrowstyle="<->", mutation_scale=10,
                                     linewidth=1, linestyle=":"))
        if label is None: label = f"{abs(y2-y1)} m"
        ax.text(x1 - offset - 1.2, (y1+y2)/2, label,
                ha="right", va="center", rotation=90)

def draw_north(ax, x=0.92, y=0.08):
    # N は +Y 方向（画面上）を指す
    ax.annotate(
        "N",
        xy=(x, y + 0.05),     # 先端（上）
        xytext=(x, y),        # テキスト位置（下）
        xycoords="axes fraction", textcoords="axes fraction",
        arrowprops=dict(arrowstyle="->", linewidth=1),
        ha="center", va="top"
    )

# 単一の柱を描画（中心座標 cx, cy を受け取る）
def draw_pillar_at(ax, cx, cy):
    half = PILLAR_SIZE_M / 2.0
    px, py = cx - half, cy - half  # 左下座標
    rect = Rectangle(
        (px, py),
        PILLAR_SIZE_M,
        PILLAR_SIZE_M,
        fill=False,
        linewidth=PILLAR_EDGE_LW,
        edgecolor=PILLAR_EDGE_COL,
        zorder=5
    )
    ax.add_patch(rect)

# 建物領域内に指定mピッチで柱を配置
def draw_pillars_in_building(ax, bldg_row, grid_step=PILLAR_GRID_STEP):
    """
    bldg_row: layer=BLDG, name=BLDG の行
    建物矩形 (x1,x2,y1,y2) 内を x,y それぞれ grid_step[m] 間隔で走査し、
    各グリッド交点に柱(0.5m四角)を描画する。
    柱の中心 = グリッド交点。
    """
    bx1 = float(bldg_row["x1"])
    by1 = float(bldg_row["y1"])
    bx2 = float(bldg_row["x2"])
    by2 = float(bldg_row["y2"])

    x = bx1
    while x <= bx2 + 1e-6:  # 誤差を考慮して少し余裕
        y = by1
        while y <= by2 + 1e-6:
            draw_pillar_at(ax, x, y)
            y += grid_step
        x += grid_step

def add_room(ax, row, fontsize=6):
    x1,y1,x2,y2 = row["x1"], row["y1"], row["x2"], row["y2"]
    w, h = x2-x1, y2-y1
    nm = str(row["name"])
    u  = nm.upper()

    # --- Pillar: 50cm x 50cm square centered at pillar coordinate (CSV由来の柱) ---
    if is_pillar_name(nm):
        # 中心座標を決定
        if (x1 == x2) and (y1 == y2):
            cx, cy = x1, y1
        else:
            cx, cy = x1 + w/2.0, y1 + h/2.0
        draw_pillar_at(ax, cx, cy)
        return  # テキストは記載しない

    # --- Door: 中点に短線（軸固定：縦→横tick、横→縦tick）を描画 ---
    if is_door_name(nm):
        if (w == 0) or (h == 0):
            p1, p2 = (x1, y1), (x2, y2)  # 既に線分形式
        else:
            p1, p2 = door_segment_from_rect(x1, y1, x2, y2)  # 矩形 → 中心線
        draw_door_tick(ax, p1[0], p1[1], p2[0], p2[1])
        return

    # BLDG 本体はここでは描画しない（塗りつぶし＆外枠は make_figure で制御）
    if row["layer"] == "BLDG" and u == "BLDG":
        return

    # 枠色と塗りつぶし色
    edgecolor = "black"
    edge_lw   = 1.0
    facecolor = None

    # SITE の外枠（SITE,SITE）は枠のみ（塗りつぶしなし）
    if row["layer"] == "SITE" and u == "SITE":
        edgecolor = "green"
        facecolor = None

    # F1,F2,F3 の矩形は基本は白背景
    if row["layer"] in ("F1", "F2", "F3"):
        facecolor = "white"

    # name が指定プレフィックスで始まる場合は
    # 建物内と同じ色で塗りつぶし、境界線は描画しない
    if should_fill_like_bldg(nm):
        facecolor = BLDG_FILL_COLOR
        edgecolor = "none"  # 枠線なし
        edge_lw   = 0.0

    rect = Rectangle(
        (x1, y1),
        w, h,
        fill=(facecolor is not None),
        facecolor=facecolor if facecolor is not None else None,
        linewidth=edge_lw,
        edgecolor=edgecolor,
        zorder=4
    )
    ax.add_patch(rect)

    # 特殊表現
    if "STAIR" in u:
        dy = 0.4
        yy = y1 + dy
        while yy < y2:
            ax.add_line(Line2D([x1, x2], [yy, yy], linewidth=0.5, zorder=5))
            yy += dy

    if "VOID" in u:
        ax.add_line(Line2D([x1, x2], [y1, y2], linewidth=0.7, zorder=5))
        ax.add_line(Line2D([x1, x2], [y2, y1], linewidth=0.7, zorder=5))

    # ラベル（SITE/BLDGは非表示、柱も前段でreturn済み）
    if not (row["layer"] in ("SITE","BLDG") and u in ("SITE","BLDG")):
        cx, cy = x1 + w/2, y1 + h/2
        ax.text(cx, cy, nm, ha="center", va="center",
                fontsize=fontsize, zorder=6)

def make_figure(layers_to_show, title, outfile, df):
    site_rows = df[(df["layer"]=="SITE") & (df["name"]=="SITE")]
    if not site_rows.empty:
        max_x = int(site_rows.iloc[0]["x2"])
        max_y = int(site_rows.iloc[0]["y2"])
    else:
        max_x = int(df[["x1","x2"]].values.max())
        max_y = int(df[["y1","y2"]].values.max())

    fig, ax = plt.subplots(figsize=(8, 6), dpi=DPI)
    ax.set_aspect('equal', adjustable='box')
    ax.set_xlim(0, max_x)

    # <<< ここを正方向上向きに変更 >>>
    ax.set_ylim(0, max_y)

    ax.set_title(title)
    ax.set_xticks(range(0, max_x+1, GRID_STEP))
    ax.set_yticks(range(0, max_y+1, GRID_STEP))

    # 目盛り線（グリッド）を点線に
    ax.grid(True, linewidth=0.3, linestyle=":")

    # SITE の領域のうち、何らかの矩形が定義されている部分を薄茶色で塗る
    # （layer=SITE かつ name != "SITE" の矩形を対象）
    if "SITE" in layers_to_show:
        site_sub = df[(df["layer"]=="SITE") & (df["name"]!="SITE")]
        for _, r in site_sub.iterrows():
            x1, y1, x2, y2 = r["x1"], r["y1"], r["x2"], r["y2"]
            w, h = x2 - x1, y2 - y1
            rect = Rectangle(
                (x1, y1), w, h,
                linewidth=0,
                facecolor=SITE_FILL_COLOR,
                zorder=0
            )
            ax.add_patch(rect)

    site = df[(df["layer"]=="SITE") & (df["name"]=="SITE")]
    bldg = df[(df["layer"]=="BLDG") & (df["name"]=="BLDG")]

    # BLDG の領域内を薄いグレーで塗りつぶし
    if ("BLDG" in layers_to_show) and (not bldg.empty):
        b = bldg.iloc[0]
        bx1, by1, bx2, by2 = b["x1"], b["y1"], b["x2"], b["y2"]
        bw, bh = bx2 - bx1, by2 - by1
        b_rect = Rectangle(
            (bx1, by1), bw, bh,
            linewidth=0,
            facecolor=BLDG_FILL_COLOR,
            zorder=1
        )
        ax.add_patch(b_rect)

    # 各レイヤの矩形（SITE,SITE・BLDG,BLDG は add_room では描かない）
    subset = df[df["layer"].isin(layers_to_show)].copy()
    for _, r in subset.iterrows():
        add_room(ax, r, fontsize=6)

    # BLDG が表示対象に含まれているとき、建物領域内に柱を描画
    if ("BLDG" in layers_to_show) and (not bldg.empty):
        b = bldg.iloc[0]
        draw_pillars_in_building(ax, b, grid_step=PILLAR_GRID_STEP)

    if "BLDG" in layers_to_show and not bldg.empty:
        b = bldg.iloc[0]
        draw_dimension(ax, b["x1"], b["y1"], b["x2"], b["y1"],
                       offset=2.2, is_horizontal=True,
                       label=f"{b['x2']-b['x1']} m")
        draw_dimension(ax, b["x1"], b["y1"], b["x1"], b["y2"],
                       offset=2.2, is_horizontal=False,
                       label=f"{b['y2']-b['y1']} m")

    # BLDG の線は最前面に描画（F1,F2,F3 の線より優先）
    if "BLDG" in layers_to_show and not bldg.empty:
        b = bldg.iloc[0]
        bx1, by1, bx2, by2 = b["x1"], b["y1"], b["x2"], b["y2"]
        bw, bh = bx2 - bx1, by2 - by1
        outline = Rectangle(
            (bx1, by1), bw, bh,
            fill=False,
            linewidth=1.2,
            edgecolor="blue",
            zorder=10
        )
        ax.add_patch(outline)

    draw_north(ax)

    fig.tight_layout()
    fig.savefig(outfile, bbox_inches="tight")
    plt.close(fig)

def main():
    make_figure(["SITE","BLDG","ENT","F1"], "Image 1: F1", img1, df)
    make_figure(["BLDG","F2"], "Image 2: F2", img2, df)
    make_figure(["BLDG","F3","ROOF"], "Image 3: F3", img3, df)

    im1 = Image.open(img1)
    im2 = Image.open(img2)
    im3 = Image.open(img3)

    # --- 統合画像を横並びで作成 ---
    w = im1.width + im2.width + im3.width
    h = max(im1.height, im2.height, im3.height)
    combined = Image.new("RGB", (w, h), (255,255,255))

    xoff = 0
    for im in [im1, im2, im3]:
        combined.paste(im, (xoff, 0))  # 上揃え
        xoff += im.width

    combined.save(combined_path)
    return img1, img2, img3, combined_path

if __name__ == "__main__":
    out = main()
    print(out)

