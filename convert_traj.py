#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convert a raw browser-recorded drag (samples/traj_raw.json) into the compact
replay format used by solve.py (samples/traj_mouse_1.json).

Raw format (recorder.js / previous browser capture):
  {startedAt, timeOrigin, events: [{type, dt, x, y, sx, sy, button, buttons, target:{tag,id,cls}}], rects, meta}

Replay format:
  {rects, events: [[type, dt, x, y, sx, sy, button, buttons, targetKey], ...]}
  only mouse* events are kept.
"""
import json
import sys
from pathlib import Path


def target_key(t):
    t = t or {}
    if t.get("id"):
        return t["id"]
    tag = t.get("tag") or ""
    cls = t.get("cls") or ""
    if tag == "SPAN":
        return "SPAN"
    if tag == "CENTER":
        return "CENTER"
    if cls == "captcha-qrcode" or "captcha-qrcode" in cls:
        return "DIV"
    return tag or "BODY"


def convert(raw):
    events = []
    for e in raw.get("events", []):
        typ = str(e.get("type", ""))
        if not typ.startswith("mouse"):
            continue
        events.append(
            [
                typ,
                int(e.get("dt")),
                e.get("x"),
                e.get("y"),
                e.get("sx"),
                e.get("sy"),
                e.get("button"),
                e.get("buttons"),
                target_key(e.get("target")),
            ]
        )
    return {"rects": raw.get("rects"), "events": events, "meta": raw.get("meta")}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    src = Path(argv[0] if len(argv) > 0 else "samples/traj_raw.json")
    dst = Path(argv[1] if len(argv) > 1 else "samples/traj_mouse_manual.json")
    raw = json.loads(src.read_text())
    out = convert(raw)
    dst.write_text(json.dumps(out, ensure_ascii=False))
    print(f"converted {len(out['events'])} mouse events: {src} -> {dst}")


if __name__ == "__main__":
    main()
