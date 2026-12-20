#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic human-like mouse trajectory generator for the amap/sufei NC slider.

Output format matches samples/traj_mouse_1.json:
  {"rects": {...reference layout...}, "events": [[type, dt_ms, x, y, sx, sy, button, buttons, targetKey], ...]}

The reference layout is the captured browser layout (1280x640 viewport, bar at
x=490..790). solve.py shifts every event to the current ruyijs slider rect.

Phases (modeled after the captured human drag):
  1. pre-drag mouse wandering on the page
  2. approach to the slider button (ease-out, micro jitter)
  3. a few micro moves on the button, then mousedown
  4. hold + small micro movements, then drag:
     - slow start, steady ~1300 px/s middle with jitter
     - brief pause near the end
     - fast final flick past the bar's right edge (1-2 big jumps)
Every run is randomized (timing, coordinates, step counts, pauses).
"""
import json
import random
import sys

REF_RECTS = {
    "btn": {"x": 492, "y": 366.95001220703125, "width": 42, "height": 30,
            "top": 366.95001220703125, "bottom": 396.95001220703125,
            "left": 492, "right": 534},
    "bar": {"x": 490, "y": 364.95001220703125, "width": 300, "height": 34,
            "top": 364.95001220703125, "bottom": 398.95001220703125,
            "left": 490, "right": 790},
    "win": {"innerWidth": 1280, "innerHeight": 640, "outerWidth": 1280,
            "outerHeight": 724, "screenX": 0, "screenY": 30, "dpr": 2},
}

T0 = 1797490157000  # arbitrary epoch ms base; solve.py only uses dt differences


def _clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def generate(seed=None):
    seed = random.randrange(1 << 60) if seed is None else int(seed)
    rng = random.Random(seed)
    btn, bar = REF_RECTS["btn"], REF_RECTS["bar"]

    events = []
    now = 0.0  # ms since start

    def add(typ, x, y, button, buttons, tgt, dt):
        nonlocal now
        now += max(0.0, dt)
        xi, yi = int(round(x)), int(round(y))
        events.append([typ, T0 + int(round(now)), xi, yi, xi + 4, yi + 118, button, buttons, tgt])

    def target_of(x, y):
        if btn["left"] <= x <= btn["right"] and btn["top"] <= y <= btn["bottom"]:
            return "nc_1_n1z"
        if bar["left"] <= x <= bar["right"] and bar["top"] <= y <= bar["bottom"]:
            return rng.choice(["SPAN", "SPAN", "nc_1__scale_text"])
        if 430 <= x <= 850 and 330 <= y <= 420:
            return rng.choice(["nc_1_nocaptcha", "SPAN"])
        return rng.choice(["DIV", "DIV", "CENTER"])

    # ---- 1. pre-drag wandering (0.4-1.2s) ----------------------------------
    x = rng.uniform(650, 1150)
    y = rng.uniform(220, 470)
    add("mousemove", x, y, 0, 0, target_of(x, y), 0)
    wander_n = rng.randint(14, 30)
    for _ in range(wander_n):
        x = _clamp(x + rng.uniform(-48, 48), 520, 1210)
        y = _clamp(y + rng.uniform(-32, 32), 150, 520)
        add("mousemove", x, y, 0, 0, target_of(x, y), rng.uniform(12, 38))

    # ---- 2. approach the button (ease-out) ---------------------------------
    press_x = btn["x"] + rng.uniform(10, 31)
    press_y = btn["y"] + rng.uniform(8, 23)
    start_x, start_y = x, y
    n_app = rng.randint(10, 26)
    dur_app = rng.uniform(220, 620)
    for i in range(1, n_app + 1):
        f = i / n_app
        e = 1 - (1 - f) ** 2  # ease-out
        tx = start_x + (press_x - start_x) * e
        ty = start_y + (press_y - start_y) * e
        if i < n_app:
            tx += rng.uniform(-1.6, 1.6)
            ty += rng.uniform(-2.0, 2.0)
        add("mousemove", tx, ty, 0, 0, target_of(tx, ty), dur_app / n_app + rng.uniform(-2, 2))

    # ---- 3. micro moves on the button + mousedown --------------------------
    for _ in range(rng.randint(1, 4)):
        add("mousemove",
            press_x + rng.uniform(-1.4, 1.4), press_y + rng.uniform(-1.4, 1.4),
            0, 0, "nc_1_n1z", rng.uniform(14, 44))
    down_x, down_y = press_x + rng.uniform(-0.6, 0.6), press_y + rng.uniform(-0.6, 0.6)
    add("mousedown", down_x, down_y, 0, 1, "nc_1_n1z", rng.uniform(35, 130))

    # ---- 4. hold after mousedown -------------------------------------------
    y_cur = down_y
    x_cur = down_x
    # captured human: ~200ms pause after down, then a y wobble, then the drag
    add("mousemove", x_cur + rng.uniform(-0.8, 0.8), y_cur + rng.uniform(-1.5, 0.5),
        0, 1, "nc_1_n1z", rng.uniform(90, 230))
    for _ in range(rng.randint(1, 3)):
        x_cur = _clamp(x_cur + rng.uniform(-0.8, 1.5), btn["left"] + 2, btn["right"] - 2)
        y_cur = _clamp(y_cur + rng.uniform(-1.0, 1.0), btn["top"] + 2, btn["bottom"] - 2)
        add("mousemove", x_cur, y_cur, 0, 1, "nc_1_n1z", rng.uniform(10, 35))

    # ---- 5. drag: slow start, steady middle, pause, fast final flick --------
    end_x = bar["right"] + rng.uniform(140, 260)          # beyond the bar's right edge
    total_dx = end_x - x_cur
    main_ratio = rng.uniform(0.50, 0.68)
    main_dx = total_dx * main_ratio
    main_dur = rng.uniform(0.85, 1.45) * (main_dx / 1300.0) * 1000.0  # ~1300 px/s
    main_dur = _clamp(main_dur, 140, 360)
    n_main = rng.randint(10, 28)
    y_drift = rng.uniform(-2, 16)                          # slight downward drift
    y_base = down_y
    accel_steps = rng.randint(2, 4)
    moved = 0.0
    for i in range(n_main):
        if i == 0:
            step = min(rng.uniform(1.2, 3.0), main_dx - moved)
        elif i < accel_steps:
            step = min(rng.uniform(2.0, 3.5) * (i + 1), main_dx - moved)
        else:
            step = min(rng.uniform(8.0, 15.5) * (1.25 if rng.random() < 0.12 else 1.0), main_dx - moved)
        if i == n_main - 1:
            step = main_dx - moved  # land exactly at main target
        moved += step
        frac = moved / main_dx if main_dx else 1.0
        x_cur = down_x + moved + rng.uniform(-1.0, 1.0)
        y_cur = y_base + y_drift * frac + rng.uniform(-1.2, 1.2)
        dt = main_dur / n_main + rng.uniform(-2.2, 2.8)
        if rng.random() < 0.08:
            dt += rng.uniform(6, 14)  # occasional slower sample
        # target under the pointer: button early, SPAN occasionally, then the
        # scale-text / center once the pointer passes the bar's right edge
        if x_cur > bar["right"] - 5:
            key = rng.choice(["nc_1__scale_text", "CENTER", "CENTER"])
        elif rng.random() < 0.18:
            key = "SPAN"
        else:
            key = "nc_1_n1z"
        add("mousemove", x_cur, y_cur, 0, 1, key, max(3.0, dt))

    # brief pause near the end, then fast flick to end_x (1-2 big jumps)
    pause = rng.uniform(120, 280)
    remaining = end_x - (down_x + main_dx)
    if rng.random() < 0.65 or remaining < 120:
        jump1 = remaining * rng.uniform(0.80, 1.0)
        x_final = down_x + main_dx + jump1
        add("mousemove", x_final, y_base + y_drift + rng.uniform(0.5, 6),
            0, 1, target_of(x_final, y_base + y_drift), pause)
        if remaining - jump1 > 25:
            add("mousemove", end_x, y_base + y_drift + rng.uniform(0.5, 5),
                0, 1, target_of(end_x, y_base + y_drift), rng.uniform(30, 90))
    else:
        x_mid = down_x + main_dx + remaining * rng.uniform(0.45, 0.6)
        add("mousemove", x_mid, y_base + y_drift + rng.uniform(0, 4), 0, 1, "nc_1_n1z", pause)
        add("mousemove", end_x, y_base + y_drift + rng.uniform(0, 6),
            0, 1, target_of(end_x, y_base + y_drift), rng.uniform(30, 110))

    # small settle move at the end (still holding)
    if rng.random() < 0.6:
        add("mousemove", end_x + rng.uniform(-3, 6), y_base + y_drift + rng.uniform(-1, 3),
            0, 1, target_of(end_x, y_base + y_drift), rng.uniform(15, 45))

    return {"rects": REF_RECTS, "events": events, "_seed": seed}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    seed = int(argv[0]) if argv and argv[0] not in ("-", "auto") else None
    out = argv[1] if len(argv) > 1 else "samples/traj_gen.json"
    traj = generate(seed)
    with open(out, "w") as f:
        json.dump(traj, f, ensure_ascii=False)
    print(f"generated {len(traj['events'])} events (seed={traj['_seed']}) -> {out}")


if __name__ == "__main__":
    main()
