"""첫 화면 지도의 경계 파일(frontend/src/mapAreas.json)을 만든다. 전국 시·도와 시·도별 시·군·구.

자료: 통계청 통계지리정보서비스 2018 행정구역(공공누리 1유형)
  https://github.com/southkorea/southkorea-maps 의 kostat/2018/json
  skorea-submunicipalities-2018-topo-simple.json, skorea-municipalities-2018-topo-simple.json

    python scripts/build_map.py <두 파일이 있는 폴더>

동 경계를 합쳐 지금 행정구역으로 그린다: 전남광주통합특별시, 대구 군위군, 인천 제물포구·영종구·서해구·검단구.
"""

from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "frontend" / "src" / "mapAreas.json"
SIDO = {
    "11": "서울특별시", "31": "경기도", "23": "인천광역시", "21": "부산광역시", "22": "대구광역시",
    "24": "전남광주통합특별시", "36": "전남광주통합특별시", "25": "대전광역시", "26": "울산광역시",
    "29": "세종특별자치시", "32": "강원특별자치도", "33": "충청북도", "34": "충청남도",
    "35": "전북특별자치도", "37": "경상북도", "38": "경상남도", "39": "제주특별자치도",
}  # fmt: skip
YEONGJONG = {"용유동", "운서동", "영종동", "영종1동"}
SIZE = 1000  # 지도마다 긴 쪽의 길이
TOLERANCE = 1.2  # 이보다 작은 굴곡은 편다
KX = math.cos(math.radians(36))
# 지도가 놓이는 칸과 그 화면에서 보일 이름 글자 크기(px). 자리가 모자라면 뒤의 크기를 쓴다
WIDE = (960, 700), (17, 16, 15)  # PC
SMALL = (390, 550), (13, 12.5, 12, 11.5, 11)  # 휴대폰
# 멀리 떨어진 섬은 네모 칸에 옮겨 그린다: (경도 범위, 위도 범위) 묶음들, 붙일 쪽, 줄이는 비율
EAST = [((130.5, 131.3), (37, 38)), ((131.5, 132.5), (37, 38))]  # 울릉도, 독도
NATION_INSET = (EAST, "corner", 1)
INSETS = {
    "인천광역시": (
        [((124, 125.5), (37, 39)), ((125.5, 125.9), (37.5, 38)), ((125.5, 126.6), (36.8, 37.33))],
        "left",
        0.4,
    ),
    "제주특별자치도": ([((126, 127), (33.8, 34.2))], "right", 1),
    "경상북도": (EAST, "right", 1),
}


def main(folder: Path) -> None:
    dong = json.loads((folder / "skorea-submunicipalities-2018-topo-simple.json").read_text("utf-8"))
    gu = json.loads((folder / "skorea-municipalities-2018-topo-simple.json").read_text("utf-8"))
    names = {g["properties"]["code"]: g["properties"]["name"] for g in objects(gu)}
    (sx, sy), (tx, ty) = dong["transform"]["scale"], dong["transform"]["translate"]
    arcs = []
    for arc in dong["arcs"]:
        x = y = 0
        pts = []
        for dx, dy in arc:
            x, y = x + dx, y + dy
            pts.append((x, y))
        arcs.append(pts)

    def geo(p):  # 격자 → 위에서 아래로 커지는 평면 좌표
        return (p[0] * sx + tx) * KX, -(p[1] * sy + ty)

    by_sido: dict[str, list] = defaultdict(list)
    by_area: dict[tuple[str, str], list] = defaultdict(list)
    for g in objects(dong):
        code, name = g["properties"]["code"], g["properties"]["name"]
        sido, area = place(code, name, names[code[:5]])
        by_sido[sido].append(g)
        by_area[sido, area].append(g)

    nation = draw(by_sido, arcs, geo, NATION_INSET)
    sidos = {
        s: draw({a: gs for (t, a), gs in by_area.items() if t == s}, arcs, geo, INSETS.get(s))
        for s in dict.fromkeys(SIDO.values())
    }
    text = json.dumps({"nation": nation, "sidos": sidos}, ensure_ascii=False, separators=(",", ":"))
    OUT.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"{OUT.name} {len(text) // 1024}KB, 시·군·구 {len(by_area)}곳")


def objects(topo: dict) -> list:
    return next(iter(topo["objects"].values()))["geometries"]


def place(code: str, dong: str, name: str) -> tuple[str, str]:
    sido = SIDO[code[:2]]
    if name == "군위군":
        return "대구광역시", name
    if sido == "세종특별자치시":
        return sido, "세종시"
    if sido == "인천광역시":
        if name == "중구":
            return sido, "영종구" if dong in YEONGJONG else "제물포구"
        if name == "서구":
            return sido, "검단구" if dong.startswith("검단") else "서해구"
        name = {"동구": "제물포구", "남구": "미추홀구"}.get(name, name)
    return sido, re.sub(r"^(..+시).+구$", r"\1", name)  # 수원시장안구 → 수원시


def rings(geometries: list, arcs: list) -> list[list]:
    """여러 동을 합친 바깥선. 이웃한 동이 반대 방향으로 함께 쓰는 선분은 지운다."""
    edges: Counter = Counter()
    for g in geometries:
        for poly in g["arcs"] if g["type"] == "MultiPolygon" else [g["arcs"]]:
            for a in (a for ring in poly for a in ring):
                pts = arcs[a] if a >= 0 else arcs[~a][::-1]
                for p, q in pairwise(pts):
                    if edges[q, p] > 0:
                        edges[q, p] -= 1
                    elif p != q:
                        edges[p, q] += 1
    start = defaultdict(list)
    for (p, q), n in edges.items():
        start[p] += [q] * n
    out = []
    for first in list(start):
        while start[first]:
            ring = [first, start[first].pop()]
            while ring[-1] != first:
                ring.append(start[ring[-1]].pop())
            out.append(ring)
    return out


def draw(groups: dict[str, list], arcs: list, geo, inset=None) -> dict:
    """이름 → 동 목록을 긴 쪽이 SIZE인 지도 하나로 그린다."""
    clusters, side, shrink = inset or ([], "right", 1)

    def cluster_of(ring) -> int | None:
        x, y = geo(ring[0])
        for i, ((w, e), (s, n)) in enumerate(clusters):
            if w <= x / KX < e and s <= -y < n:
                return i
        return None

    raw = [r for gs in groups.values() for r in rings(gs, arcs)]
    core = box([geo(p) for r in raw if cluster_of(r) is None for p in r])
    parts = [box([geo(p) for r in raw if cluster_of(r) == i for p in r]) for i in range(len(clusters))]
    x0, y0, x1, y1 = core
    shift, frame = [], None
    if parts:
        pad = (x1 - x0) * 0.04
        width = max(b[2] - b[0] for b in parts) * shrink + 2 * pad
        left = {"left": x0 - pad - width, "right": x1 + pad, "corner": x1 - width}[side]
        top = y0
        for b in parts:
            shift.append((left + width / 2 - (b[0] + b[2]) / 2 * shrink, top + pad - b[1] * shrink))
            top += (b[3] - b[1]) * shrink + 2 * pad
        frame = (left, y0, left + width, top)
        x0, x1 = min(x0, left), max(x1, left + width)
    scale = SIZE / max(x1 - x0, y1 - y0)
    unit = (geo((1, 0))[0] - geo((0, 0))[0]) * scale  # 격자 한 칸의 화면 길이
    # 독도는 다듬으면 사라지므로 그대로 둔다
    thin = [a if geo(a[0])[0] / KX > 131.5 else simplify(a, TOLERANCE / unit) for a in arcs]

    drawn = {}
    for name, gs in groups.items():
        shapes = []
        for ring in rings(gs, thin):
            i = cluster_of(ring)
            (dx, dy), z = (shift[i], shrink) if i is not None else ((0, 0), 1)
            pts = []
            for p in ring[:-1]:
                x, y = geo(p)
                q = round((x * z + dx - x0) * scale), round((y * z + dy - y0) * scale)
                if not pts or q != pts[-1]:
                    pts.append(q)
            dokdo = geo(ring[0])[0] / KX > 131.5
            shapes.append((abs(signed_area(pts)), dokdo, pts))
        shapes.sort(key=lambda t: -t[0])
        kept = []
        for k, (size, dokdo, pts) in enumerate(shapes):
            if dokdo:  # 실제 크기로는 보이지 않아 점으로 키운다
                x, y = pts[0]
                pts = [(x - 5, y), (x, y - 5), (x + 5, y), (x, y + 5)]
            elif k and size < 6:
                continue
            kept.append(pts)
        drawn[name] = kept
    width, height = round((x1 - x0) * scale), round((y1 - y0) * scale)
    fonts, spots, counts = [], [], []
    rooms = {n: room_of(shapes) for n, shapes in drawn.items()}
    for stage, sizes in (WIDE, SMALL):
        zoom = min(stage[0] / (width + 20), stage[1] / (height + 20))
        # 공고 수까지 쓰면 겹치는 지도는 이름만 쓴다
        for px, count in [*((px, True) for px in sizes[:3]), *((px, False) for px in sizes)]:
            if at := label_points(rooms, px / zoom, (width, height), count):
                break
        else:
            raise SystemExit(f"이름이 겹친다: {', '.join(list(drawn)[:3])} … {stage}")
        if px != sizes[0] or not count:
            print(next(iter(drawn)), stage, px, "공고 수" if count else "이름만")
        fonts.append(round(px / zoom, 1))
        spots.append(at)
        counts.append(count)
    areas = [
        {"name": n, "at": [at[n] for at in spots], "d": "".join(map(path, shapes))}
        for n, shapes in drawn.items()
    ]
    out = {"width": width, "height": height, "fonts": fonts, "counts": counts, "areas": areas}
    if frame:
        a, b, c, d = frame
        out["inset"] = [round(v * scale) for v in (a - x0, b - y0, c - a, d - b)]
    return out


def box(points) -> tuple:
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def simplify(arc: list, tol: float) -> list:
    """더글러스-포이커. 끝점은 그대로라 이웃한 지역의 경계가 어긋나지 않는다."""
    keep = {0, len(arc) - 1}
    todo = [(0, len(arc) - 1)]
    while todo:
        a, b = todo.pop()
        far, at = tol, None
        for i in range(a + 1, b):
            d = to_segment(arc[i], arc[a], arc[b])
            if d > far:
                far, at = d, i
        if at is not None:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [arc[i] for i in sorted(keep)]


def to_segment(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n)) if n else 0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def signed_area(pts) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1], strict=True)) / 2


def room_of(shapes: list) -> list[tuple]:
    """이름을 둘 만한 자리들: (x, y, 경계까지 거리, 땅 안인지)."""
    edges = [e for pts in shapes for e in zip(pts, pts[1:] + pts[:1], strict=True)]
    x0, y0, x1, y1 = box(shapes[0])
    out = []
    for i in range(-6, 37):
        for j in range(-6, 37):
            p = x0 + (x1 - x0) * i / 30, y0 + (y1 - y0) * j / 30
            out.append((*p, min(to_segment(p, a, b) for a, b in edges), inside(p, edges)))
    return out


def label_points(rooms: dict[str, list], font: float, limit: tuple, counts: bool) -> dict | None:
    """이름을 쓸 자리. 자기 땅 안에서 경계와 먼 곳을 고르고, 다른 이름과 겹치면 옮긴다.

    counts면 '서울 12'처럼 공고 수까지 쓸 너비를 잡는다. 어떻게 해도 겹치면 None.
    """
    size, spots = {}, {}
    for name, room_at in rooms.items():
        text = 2 if name in SIDO.values() else max(2, len(name) - 1)
        w, h = (text + (1.5 if counts else 0.2)) * font, font * 1.15
        size[name] = w, h
        found = []
        for x, y, room, own in room_at:
            if abs(x - limit[0] / 2) > (limit[0] - w) / 2 + 8:
                continue
            if abs(y - limit[1] / 2) > (limit[1] - h) / 2 + 8:
                continue
            # 땅 밖이면 멀수록 나쁘다. 글자의 반 넘게 벗어나면 어디 이름인지 모른다
            if own:
                found.append((-min(room, w / 2) - room / 4, x, y))
            elif room < font * 0.6:
                found.append((font + room * 4, x, y))
        spots[name] = sorted(found)
    at = {n: spots[n][0][1:] for n in rooms}

    def overlap(name, x, y) -> float:
        w, h = size[name]
        return sum(
            max(0, (w + size[o][0]) / 2 - abs(x - ox)) * max(0, (h + size[o][1]) / 2 - abs(y - oy))
            for o, (ox, oy) in at.items()
            if o != name
        )

    for _ in range(12):
        before = dict(at)
        for name in sorted(rooms, key=lambda n: len(spots[n])):
            best = math.inf
            for cost, x, y in spots[name]:
                if cost >= best:
                    break
                total = cost + overlap(name, x, y)
                if total < best:
                    best, at[name] = total, (x, y)
        if at == before:
            break
    if any(overlap(n, *at[n]) > 0 for n in rooms):
        return None
    return {n: (round(x), round(y)) for n, (x, y) in at.items()}


def inside(p, edges) -> bool:
    hit = False
    for (ax, ay), (bx, by) in edges:
        if (ay > p[1]) != (by > p[1]) and p[0] < (bx - ax) * (p[1] - ay) / (by - ay) + ax:
            hit = not hit
    return hit


def path(pts) -> str:
    (x, y), rest = pts[0], []
    for a, b in pairwise(pts):
        rest.append(f"{b[0] - a[0]} {b[1] - a[1]}")
    return f"M{x} {y}l" + " ".join(rest).replace(" -", "-") + "z"


if __name__ == "__main__":
    main(Path(sys.argv[1]))
