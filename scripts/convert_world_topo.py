"""Converte world-atlas TopoJSON → GeoJSON compacto para o globo."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "app" / "static" / "world-110m.json"
DST = ROOT / "app" / "static" / "world-countries.json"


def main() -> None:
    topo = json.loads(SRC.read_text(encoding="utf-8"))
    arcs = topo["arcs"]
    transform = topo.get("transform") or {}
    scale = transform.get("scale") or [1, 1]
    translate = transform.get("translate") or [0, 0]

    def decode_arc(arc_index: int) -> list[list[float]]:
        arc = arcs[arc_index if arc_index >= 0 else ~arc_index]
        x = y = 0
        coords: list[list[float]] = []
        for dx, dy in arc:
            x += dx
            y += dy
            lon = x * scale[0] + translate[0]
            lat = y * scale[1] + translate[1]
            coords.append([round(lon, 3), round(lat, 3)])
        if arc_index < 0:
            coords.reverse()
        return coords

    def merge_ring(arc_indexes: list[int]) -> list[list[float]]:
        ring: list[list[float]] = []
        for ai in arc_indexes:
            pts = decode_arc(ai)
            if ring:
                pts = pts[1:]
            ring.extend(pts)
        return ring

    def simp(ring: list[list[float]], step: int = 2) -> list[list[float]]:
        if len(ring) < 14:
            return ring
        out = ring[::step]
        if out[-1] != ring[-1]:
            out.append(ring[-1])
        return out

    features = []
    for geom in topo["objects"]["countries"]["geometries"]:
        gtype = geom["type"]
        gid = geom.get("id")
        if gtype == "Polygon":
            coords = [simp(merge_ring(ring)) for ring in geom["arcs"]]
        elif gtype == "MultiPolygon":
            coords = [[simp(merge_ring(ring)) for ring in poly] for poly in geom["arcs"]]
        else:
            continue
        features.append(
            {
                "type": "Feature",
                "id": gid,
                "properties": {"id": gid},
                "geometry": {"type": gtype, "coordinates": coords},
            }
        )

    DST.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")),
        encoding="utf-8",
    )
    br = sum(1 for f in features if str(f.get("id")) == "76")
    print(f"features={len(features)} bytes={DST.stat().st_size} brazil={br}")


if __name__ == "__main__":
    main()
