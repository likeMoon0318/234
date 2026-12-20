#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ruyijs (real Firefox engine) solver for ditu.amap.com x5sec / sufei-NC slider.

Pipeline per attempt:
  1. Python HTTP GET target -> punish HTML + window._config_
     (SECDATA / NCAPPKEY / NCTOKENSTR / nonce / pp ...)
  2. ruyijs Context loads that HTML in a real Firefox 160 engine
     (SpiderMonkey + Necko). Subresources go through Necko; the secaptcha
     blob is served from put_resource with a small compatibility patch
     (Firefox Window getters are lenient about `this`, ruyijs is not).
  3. Wait until slider + fireye + ppSign + crypto.genRandomValues are ready.
  4. Replay the captured human drag trajectory (samples/traj_mouse_1.json)
     as trusted input events via Context.dispatch_input, shifting coordinates
     to the slider geometry of the current page.
  5. The page's own code builds and sends /_____tmd_____/slide; Necko sends it
     with real cookies and stores Set-Cookie x5sec in the Context cookie jar.
  6. Read x5sec from Context.export_cookies().

Usage:
  .venv/bin/python ruyijs_solver/solve.py
  .venv/bin/python ruyijs_solver/solve.py --attempts 8 --debug
  .venv/bin/python ruyijs_solver/solve.py --traj samples/traj_mouse_1.json
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests
from ruyijs import Context, JSError

try:
    import gen_traj
except ImportError:  # when imported from elsewhere
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gen_traj

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SAMPLES = ROOT / "samples"
ASSETS = ROOT / "scripts" / "page_assets"

TARGET = "https://ditu.amap.com/detail/get/detail?id=B00155L3DH"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:156.0) Gecko/20100101 Firefox/156.0"
HTML_HEADERS = {
    "user-agent": UA,
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "accept-language": "zh-CN,zh;q=0.9",
    "upgrade-insecure-requests": "1",
}
TRACK_HEADERS = {
    "user-agent": UA,
    "accept": "*/*",
    "accept-language": "zh-CN,zh;q=0.9",
    "referer": TARGET,
}

# Firefox fingerprint matching the captured browser session / trajectory.
PROFILE = {
    "navigator": {
        "userAgent": UA,
        "platform": "MacIntel",
        "appCodeName": "Mozilla",
        "appName": "Netscape",
        "appVersion": "5.0 (Macintosh)",
        "product": "Gecko",
        "productSub": "20100101",
        "vendor": "",
        "vendorSub": "",
        "language": "zh-CN",
        "languages": ["zh-CN", "zh", "en"],
        "hardwareConcurrency": 8,
        "maxTouchPoints": 0,
        "cookieEnabled": True,
        "webdriver": False,
        "oscpu": "Intel Mac OS X 10.15",
        "doNotTrack": "unspecified",
        "pdfViewerEnabled": True,
        "onLine": True,
        "globalPrivacyControl": False,
    },
    "screen": {
        "width": 1710,
        "height": 1112,
        "availWidth": 1710,
        "availHeight": 1082,
        "availLeft": 0,
        "availTop": 0,
        "colorDepth": 24,
        "pixelDepth": 24,
    },
    "viewport": {"width": 1280, "height": 640, "devicePixelRatio": 2},
    "locale": {"timezone": "Asia/Shanghai"},
}

# Observation hook: record the page's own /slide XHR response (status/body/headers)
# in window.__slideLog for reporting. Installed before page scripts so it wraps
# the native XHR prototype early; baxia's own wrapper still calls through it.
SLIDE_HOOK = r"""
(function () {
  try {
    window.__slideLog = [];
    var X = window.XMLHttpRequest;
    if (!X || X.prototype.__ruyijsSlideHook) return;
    Object.defineProperty(X.prototype, '__ruyijsSlideHook', { value: true, configurable: true });
    var origOpen = X.prototype.open;
    var origSend = X.prototype.send;
    X.prototype.open = function (method, url) {
      try { this.__ruyijsUrl = String(url); } catch (e) {}
      return origOpen.apply(this, arguments);
    };
    X.prototype.send = function () {
      var xhr = this;
      try {
        if (String(xhr.__ruyijsUrl || '').indexOf('/_____tmd_____/slide') >= 0) {
          xhr.addEventListener('loadend', function () {
            try {
              var h = '';
              try { h = xhr.getAllResponseHeaders() || ''; } catch (e) {}
              window.__slideLog.push({
                status: xhr.status,
                url: String(xhr.__ruyijsUrl || '').slice(0, 2000),
                text: String(xhr.responseText || '').slice(0, 2000),
                headers: String(h).slice(0, 4000),
              });
              try { sessionStorage.setItem('__ruyijsSlideLog', JSON.stringify(window.__slideLog)); } catch (e) {}
            } catch (e) {}
          });
        }
      } catch (e) {}
      return origSend.apply(this, arguments);
    };
  } catch (e) {}
})();
"""

# ruyijs' SpiderMonkey shell does not accept a Response object in
# WebAssembly.instantiateStreaming / compileStreaming (the page reports
# "WebAssembly解析失败: ... shell streaming consumes a buffer source").
# Fall back to arrayBuffer() + instantiate/compile on the buffer.
WASM_SHIM = r"""
(function () {
  var W = window.WebAssembly;
  if (!W) return;
  try {
    if (W.__ruyijsStreamingShim) return;
    Object.defineProperty(W, '__ruyijsStreamingShim', { value: true, configurable: true });
  } catch (e) {}
  var origInst = W.instantiateStreaming;
  var origCompile = W.compileStreaming;
  function isResponseLike(x) { return !!x && typeof x.arrayBuffer === 'function'; }
  W.instantiateStreaming = function (source, imports) {
    try {
      if (isResponseLike(source)) {
        return source.arrayBuffer().then(function (buf) { return W.instantiate(buf, imports); });
      }
      if (source && typeof source.then === 'function') {
        return Promise.resolve(source).then(function (resp) {
          if (isResponseLike(resp)) {
            return resp.arrayBuffer().then(function (buf) { return W.instantiate(buf, imports); });
          }
          return origInst.call(W, resp, imports);
        });
      }
      return origInst.call(W, source, imports);
    } catch (e) {
      return Promise.reject(e);
    }
  };
  if (origCompile) {
    W.compileStreaming = function (source) {
      try {
        if (isResponseLike(source)) {
          return source.arrayBuffer().then(function (buf) { return W.compile(buf); });
        }
        if (source && typeof source.then === 'function') {
          return Promise.resolve(source).then(function (resp) {
            if (isResponseLike(resp)) {
              return resp.arrayBuffer().then(function (buf) { return W.compile(buf); });
            }
            return origCompile.call(W, resp);
          });
        }
        return origCompile.call(W, source);
      } catch (e) {
        return Promise.reject(e);
      }
    };
  }
})();
"""

# The secaptcha JSVMP calls WebIDL getters as `(0, getter)(window)`.
# Real Firefox Window getters treat a null/undefined `this` as the global
# (so they work); ruyijs throws "Window receiver is incompatible" because the
# `window.document` getter is non-configurable and can't be wrapped.
# Patch the host-call helpers in the secaptcha header so a failed unbound
# call retries with the receiver / global as `this`.
SECAPTCHA_PATCHES = [
    (
        "function Mt(n,r){return(0,fe[n])(r)}",
        "function Mt(n,r){var f=fe[n];try{return(0,f)(r)}catch(e){try{return f.call(r)}catch(_){return f.call(globalThis)}}}",
    ),
    (
        "function Nt(n,r){return(0,fe[n])(r)}",
        "function Nt(n,r){var f=fe[n];try{return(0,f)(r)}catch(e){try{return f.call(r)}catch(_){return f.call(globalThis)}}}",
    ),
    (
        "function qt(n,r,t){return(0,fe[n])(r,t)}",
        "function qt(n,r,t){var f=fe[n];try{return(0,f)(r,t)}catch(e){try{return f.call(r,t)}catch(_){return f.call(globalThis,t)}}}",
    ),
    (
        "function zt(n,r,t){fe[n](r,t)}",
        "function zt(n,r,t){var f=fe[n];try{return f(r,t)}catch(e){try{return f.call(r,t)}catch(_){return f.call(globalThis,t)}}}",
    ),
    (
        "function Ht(n,r,t,f){fe[n](r,t,f)}",
        "function Ht(n,r,t,g){var f=fe[n];try{return f(r,t,g)}catch(e){try{return f.call(r,t,g)}catch(_){return f.call(globalThis,t,g)}}}",
    ),
    (
        "function Jt(n,r,t,f,u){fe[n](r,t,f,u)}",
        "function Jt(n,r,t,f,u){var g=fe[n];try{return g(r,t,f,u)}catch(e){try{return g.call(r,t,f,u)}catch(_){return g.call(globalThis,t,f,u)}}}",
    ),
    (
        "function Gt(n){return(0,fe[n])()}",
        "function Gt(n){var f=fe[n];try{return(0,f)()}catch(e){try{return f.call(globalThis)}catch(_){return f.call(arguments[1])}}}",
    ),
]

STATE_JS = r"""
(() => {
  try {
    const cfg = window._config_ || {};
    const rect = (el) => {
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: r.x, y: r.y, left: r.left, top: r.top, width: r.width, height: r.height, right: r.right, bottom: r.bottom };
    };
    const b = document.getElementById('nc_1_n1z');
    const bar = document.getElementById('nc_1_n1t');
    const sc = document.getElementById('nc_1__scale_text');
    return JSON.stringify({
      slider: !!b,
      bar: !!bar,
      text: (sc && sc.innerText || '').trim().slice(0, 40),
      ppSign: !!cfg.ppSign,
      ppModule: !!(cfg.ppModule || cfg.pp),
      genRand: typeof crypto.genRandomValues,
      randemUUID: typeof crypto.randemUUID,
      etSign: typeof window.etSign,
      ppt: (typeof cfg.ppt === 'undefined') ? null : String(cfg.ppt),
      fy: typeof window.AWSC,
      rects: { btn: rect(b), bar: rect(bar) },
      has: {
        nc_1_nocaptcha: !!document.getElementById('nc_1_nocaptcha'),
        scale_text: !!sc,
        langcnt: !!document.querySelector('.nc-lang-cnt'),
        span: !!document.querySelector('#nc_1__scale_text span'),
        center: !!document.querySelector('center'),
        nocaptcha: !!document.getElementById('nocaptcha'),
        qrcode: !!document.querySelector('.captcha-qrcode'),
      },
      href: location.href,
      title: document.title,
    });
  } catch (e) {
    return JSON.stringify({ error: String(e && e.message || e) });
  }
})()
"""

TARGET_EXPRS = {
    "nc_1_n1z": "document.getElementById('nc_1_n1z') || document.body",
    "nc_1_nocaptcha": "document.getElementById('nc_1_nocaptcha') || document.body",
    "nc_1__scale_text": "document.getElementById('nc_1__scale_text') || document.body",
    "SPAN": "(document.querySelector('.nc-lang-cnt') || document.querySelector('#nc_1__scale_text span') || document.body)",
    "CENTER": "((document.getElementById('nocaptcha') && document.getElementById('nocaptcha').parentElement) || document.querySelector('center') || document.body)",
    "DIV": "(document.querySelector('.captcha-qrcode') || document.body)",
}


def log(msg):
    print(msg, flush=True)


def extract_config(html):
    """Pull window._config_ object out of the punish page HTML."""
    idx = html.find("window._config_")
    if idx < 0:
        raise ValueError("no window._config_ in page")
    start = html.find("{", idx)
    if start < 0:
        raise ValueError("no config object after window._config_")
    depth, in_str, esc, quote = 0, False, False, ""
    for i in range(start, len(html)):
        ch = html[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                in_str = False
        else:
            if ch in ('"', "'"):
                in_str, quote = True, ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return json.loads(html[start : i + 1])
    raise ValueError("unterminated window._config_")


def fetch_punish_page(session):
    r = session.get(TARGET, headers=HTML_HEADERS, timeout=30)
    r.raise_for_status()
    html = r.text
    if "punish-component" not in html:
        raise RuntimeError(f"not a punish page (http {r.status_code}, len {len(html)})")
    cfg = extract_config(html)
    return html, cfg, r


def fetch_secaptcha(session, nonce):
    url = f"https://o.alicdn.com/secdev/storage-br/secaptcha/{nonce}.js"
    try:
        r = session.get(url, headers=TRACK_HEADERS, timeout=30)
        if r.status_code == 200 and b"\x00" in r.content and b"__DAT__" in r.content[: r.content.index(b"\x00")]:
            return url, r.content
    except Exception as e:
        log(f"  [warn] live secaptcha fetch failed: {e}")
    local = ASSETS / "secaptcha_0e473.bin"
    if nonce.startswith("0e473") and local.is_file():
        return url, local.read_bytes()
    raise RuntimeError(f"cannot obtain secaptcha blob for nonce {nonce}")


def patch_secaptcha_binary(raw):
    """Patch the JS host-call helpers inside the header text (before NUL)."""
    nul = raw.index(0)
    header = raw[:nul].decode("utf-8")
    tail = raw[nul + 1 :]
    patched = 0
    for old, new in SECAPTCHA_PATCHES:
        if old in header:
            header = header.replace(old, new)
            patched += 1
    if "function Mt(n,r){return(0,fe[n])(r)}" in header:
        raise RuntimeError("secaptcha patch targets not found (new version?)")
    return header.encode("utf-8") + b"\x00" + tail, patched


def wait_ready(ctx, timeout_s=25.0):
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        try:
            ctx.advance(400, max_tasks=3000)
        except JSError as e:
            if last is None or last.get("error") != str(e)[:120]:
                log(f"  [page JSError] {str(e)[:160]}")
        try:
            st = json.loads(ctx.eval(STATE_JS))
        except Exception as e:
            st = {"error": str(e)}
        last = st
        if (
            st.get("slider")
            and st.get("ppSign")
            and st.get("ppModule")
            and st.get("genRand") == "function"
            and st.get("etSign") == "function"
            and st.get("ppt") is not None
        ):
            return st
    return last or {"error": "timeout"}


def replay_trajectory(ctx, traj, rects, delay_ms=600):
    """Replay captured mouse events with trusted input, timing & geometry aligned."""
    evs = [e for e in traj.get("events", []) if str(e[0]).startswith("mouse")]
    if not evs:
        raise ValueError("empty trajectory")
    cap_btn = (traj.get("rects") or {}).get("btn") or {}
    cur_btn = (rects or {}).get("btn") or {}
    dx = float(cur_btn.get("x", 0)) - float(cap_btn.get("x", 0))
    dy = float(cur_btn.get("y", 0)) - float(cap_btn.get("y", 0))
    off_x = 0.0
    off_y = 0.0
    first_dt = evs[0][1]
    # Preserve the captured screenX/clientX and screenY/clientY offsets.
    sx0 = evs[0][4] if len(evs[0]) > 5 and evs[0][4] is not None else evs[0][2] + 4
    sy0 = evs[0][5] if len(evs[0]) > 5 and evs[0][5] is not None else evs[0][3] + 118
    off_x = float(sx0) - float(evs[0][2])
    off_y = float(sy0) - float(evs[0][3])

    if delay_ms > 0:
        ctx.advance(delay_ms, max_tasks=2000)

    t_start = time.monotonic()
    sent = 0
    for ev in evs:
        typ, dt, x, y, sx, sy, button, buttons, tgt = ev[:9]
        due = t_start + max(0.0, (dt - first_dt) / 1000.0)
        wait = due - time.monotonic()
        if wait > 0.001:
            try:
                ctx.advance(wait * 1000.0, max_tasks=2000)
            except JSError:
                pass
        nx = int(round(x + dx))
        ny = int(round(y + dy))
        nsx = int(round(nx + (off_x if sx is None else (sx - x))))
        nsy = int(round(ny + (off_y if sy is None else (sy - y))))
        btn = 0 if button is None or button < 0 else int(button)
        expr = TARGET_EXPRS.get(str(tgt), "document.body")
        try:
            ctx.dispatch_input(
                str(typ),
                target=expr,
                clientX=nx,
                clientY=ny,
                screenX=nsx,
                screenY=nsy,
                button=btn,
                buttons=int(buttons or 0),
            )
            sent += 1
        except Exception as e:
            log(f"  [dispatch err] {typ} #{sent}: {e}")
    return {"events": len(evs), "sent": sent, "dx": dx, "dy": dy}


def cookie_list(ctx):
    cookies = ctx.export_cookies()
    if isinstance(cookies, dict):
        cookies = cookies.get("cookies") or cookies.get("items") or []
    return cookies if isinstance(cookies, list) else []


def find_x5sec(ctx):
    for c in cookie_list(ctx):
        if isinstance(c, dict) and c.get("name") == "x5sec" and c.get("value"):
            return c
    return None


def read_slide_log(ctx):
    try:
        raw = ctx.eval(
            "(() => { try { if (window.__slideLog && window.__slideLog.length) return JSON.stringify(window.__slideLog); } catch (e) {} "
            "try { return sessionStorage.getItem('__ruyijsSlideLog') || '[]'; } catch (e) { return '[]'; } })()"
        )
        log = json.loads(raw)
        return log[-1] if isinstance(log, list) and log else None
    except Exception:
        return None


def slide_requests(ctx):
    out = []
    for e in ctx.net_log():
        if "/_____tmd_____/slide" in str(e.get("url", "")):
            out.append(e)
    return out


def poll_result(ctx, timeout_s=20.0):
    deadline = time.monotonic() + timeout_s
    saw_slide_at = None
    slide = None
    while time.monotonic() < deadline:
        cookie = find_x5sec(ctx)
        slides = slide_requests(ctx)
        if slides and slide is None:
            slide = slides[-1]
            saw_slide_at = time.monotonic()
        if cookie is not None:
            try:
                ctx.advance(120, max_tasks=1000)
            except JSError:
                pass
            slides = slide_requests(ctx)
            return {"ok": True, "x5sec": cookie.get("value"), "cookie": cookie, "slide": slides[-1] if slides else slide}
        if saw_slide_at is not None and time.monotonic() - saw_slide_at > 3.0:
            break
        try:
            ctx.advance(250, max_tasks=3000)
        except JSError:
            pass
    cookie = find_x5sec(ctx)
    slides = slide_requests(ctx)
    return {
        "ok": cookie is not None,
        "x5sec": cookie.get("value") if cookie else None,
        "cookie": cookie,
        "slide": slide or (slides[-1] if slides else None),
    }


def attempt(n, traj, args):
    t0 = time.time()
    session = requests.Session()
    html, cfg, resp = fetch_punish_page(session)
    nonce = cfg.get("nonce")
    if not nonce:
        raise RuntimeError("no nonce in config")
    sec_url, sec_raw = fetch_secaptcha(session, nonce)
    sec_patched, n_patched = patch_secaptcha_binary(sec_raw)
    log(f"  challenge: http {resp.status_code}, SECDATA len {len(cfg.get('SECDATA', ''))}, nonce {nonce}, secaptcha patched {n_patched}")

    with Context(timeout=60, http_timeout=30, tls="156") as ctx:
        ctx.configure_fingerprint(PROFILE)
        ctx.set_document_start_script(WASM_SHIM + SLIDE_HOOK)
        ctx.put_resource(
            sec_url,
            sec_patched,
            status=200,
            headers=[["content-type", "application/javascript"]],
        )
        ctx.configure_clock("system")
        try:
            ctx.load_page(TARGET, html)
        except JSError as e:
            log(f"  [load_page JSError] {str(e)[:200]}")
        st = wait_ready(ctx, timeout_s=args.ready_timeout)
        if not (st.get("slider") and st.get("genRand") == "function" and st.get("ppSign")):
            raise RuntimeError(f"page not ready: {json.dumps(st, ensure_ascii=False)[:300]}")
        log(f"  ready: text={st.get('text')!r} rects={json.dumps(st.get('rects', {}))[:200]}")
        if args.debug:
            log(f"  ready-state: {json.dumps(st, ensure_ascii=False)[:600]}")

        replay = replay_trajectory(ctx, traj, st.get("rects") or {}, delay_ms=args.drag_delay)
        if args.debug:
            log(f"  replay: {json.dumps(replay)}")
        res = poll_result(ctx, timeout_s=args.result_timeout)
        slides = slide_requests(ctx)
        slide = res.get("slide") or (slides[-1] if slides else None)
        slide_url = (slide or {}).get("url")
        sl = read_slide_log(ctx) or {}
        slide_code = None
        try:
            slide_code = ((json.loads(sl.get("text") or "{}") or {}).get("result") or {}).get("code")
        except Exception:
            pass
        meta = {
            "attempt": n,
            "ok": bool(res.get("ok")),
            "ms": int((time.time() - t0) * 1000),
            "x5sec": res.get("x5sec"),
            "cookie": res.get("cookie"),
            "slide_status": (slide or {}).get("status") or sl.get("status"),
            "slide_code": slide_code,
            "slide_url": slide_url,
            "slide_resp_text": sl.get("text"),
            "replay": replay,
            "state": {k: st.get(k) for k in ("text", "ppt", "rects", "has", "title")},
        }
        if args.debug:
            tail = [e for e in ctx.net_log() if "/_____tmd_____/" in str(e.get("url", ""))][-8:]
            for e in tail:
                log(f"    net: {e.get('id')} {e.get('status')} {str(e.get('url'))[:120]} err={e.get('error')}")
        return meta, cfg


def main(argv=None):
    ap = argparse.ArgumentParser(description="ruyijs solver for ditu.amap.com x5sec slider")
    ap.add_argument("--attempts", type=int, default=8, help="max fresh challenges (default 8)")
    ap.add_argument("--traj", default="auto", help="'auto' = generate a fresh synthetic trajectory per attempt, or a trajectory json path")
    ap.add_argument("--seed", type=int, default=None, help="base seed for generated trajectories")
    ap.add_argument("--ready-timeout", type=float, default=25.0, help="seconds to wait for slider ready")
    ap.add_argument("--result-timeout", type=float, default=20.0, help="seconds to wait for x5sec after drag")
    ap.add_argument("--drag-delay", type=int, default=600, help="ms to wait after ready before replaying drag")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args(argv)

    sys.stdout.reconfigure(encoding="utf-8") if hasattr(sys.stdout, "reconfigure") else None
    auto_traj = str(args.traj).lower() in ("auto", "gen", "generate")
    file_traj = None if auto_traj else json.loads(Path(args.traj).read_text())
    log(f"[ruyijs] target={TARGET}")
    log(f"[ruyijs] traj={'auto (synthetic per attempt)' if auto_traj else args.traj}")

    for n in range(1, args.attempts + 1):
        log(f"[attempt {n}]")
        if auto_traj:
            seed = None if args.seed is None else args.seed + (n - 1)
            traj = gen_traj.generate(seed)
            log(f"  generated trajectory: seed={traj.get('_seed')} events={len(traj.get('events', []))}")
        else:
            traj = file_traj
            log(f"  file trajectory: events={len(traj.get('events', []))}")
        try:
            meta, cfg = attempt(n, traj, args)
        except Exception as e:
            log(f"  error: {type(e).__name__}: {str(e)[:300]}")
            continue
        if meta.get("ok"):
            log(
                "  SUCCESS attempt=%s ms=%s slide_status=%s slide_code=%s"
                % (n, meta.get("ms"), meta.get("slide_status"), meta.get("slide_code") if meta.get("slide_code") is not None else "0(cookie set)")
            )
            log("\n=== X5SEC ===\n" + str(meta["x5sec"]) + "\n")
            (SAMPLES / "x5sec_ruyijs.txt").write_text(meta["x5sec"])
            saved = dict(meta)
            saved["cfg"] = cfg
            (SAMPLES / "last_success_ruyijs.json").write_text(json.dumps(saved, ensure_ascii=False, indent=2))
            return 0
        log(
            "  fail: slide_status=%s slide_code=%s ms=%s slide_url=%s"
            % (
                meta.get("slide_status"),
                meta.get("slide_code"),
                meta.get("ms"),
                str(meta.get("slide_url"))[:110],
            )
        )
    log(f"no success after {args.attempts} attempts")
    log("")
    log("=" * 64)
    log("⚠️  自动回放全部失败：这次需要你人工过验证码。")
    log("    请人工完成一次滑块拖动（浏览器中真人拖动并重新录制轨迹），")
    log("    然后用新轨迹重跑：.venv/bin/python ruyijs_solver/solve.py --traj <新轨迹.json>")
    log("=" * 64)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
