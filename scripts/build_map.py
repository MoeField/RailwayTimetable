#!/usr/bin/env python3
"""Embed the generated network into the standalone map page."""
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
template = (ROOT / "web" / "map.template.html").read_text(encoding="utf-8")
network = json.loads((ROOT / "data" / "processed" / "network.json").read_text(encoding="utf-8"))
payload = json.dumps(network, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
out = template.replace("/*__NETWORK_JSON__*/null", payload)
(ROOT / "web" / "map.html").write_text(out, encoding="utf-8")
# Keep a copy next to the page so the map + CSV can be served as a self-contained folder.
(ROOT / "web" / "stations.csv").write_bytes((ROOT / "data" / "processed" / "stations.csv").read_bytes())
(ROOT / "web" / "transfer_times.csv").write_bytes((ROOT / "data" / "transfer_times.csv").read_bytes())
(ROOT / "web" / "intercity_trips.json").write_bytes((ROOT / "data" / "processed" / "intercity_trips.json").read_bytes())
print(f"wrote web/map.html ({len(out):,} chars)")
