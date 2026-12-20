// Browser-side recorder for a fresh HUMAN slider drag (manual fallback).
//
// 1. Start the local receiver:  .venv/bin/python ruyijs_solver/capture_server.py samples/traj_raw_manual.json
// 2. Open the punish page in a visible browser (Camoufox / MCP browser).
// 3. Inject this whole file (e.g. via evaluate_js). It returns "recorder installed".
// 4. Drag the slider manually to the right.
//    - after mousedown, incremental snapshots are POSTed to 127.0.0.1:18080 every ~120ms
//      (the page may reload right after a successful check, destroying the JS context);
//    - mouseup / pagehide / beforeunload also flush a final snapshot via sendBeacon.
// 5. Convert and replay with ruyijs:
//      .venv/bin/python ruyijs_solver/convert_traj.py samples/traj_raw_manual.json samples/traj_mouse_manual.json
//      .venv/bin/python ruyijs_solver/solve.py --traj samples/traj_mouse_manual.json
(function () {
  if (window.__trajRecorder && window.__trajRecorder.stop) window.__trajRecorder.stop();
  var events = [];
  var startedAt = Date.now();
  var timeOrigin = performance.timeOrigin || (Date.now() - performance.now());
  var rects = null;
  var downSeen = false;
  var postTimer = null;
  var interval = null;
  var lastPost = 0;
  var types = ['pointermove', 'mousemove', 'pointerdown', 'mousedown'];

  function snapRects() {
    var b = document.getElementById('nc_1_n1z');
    var bar = document.getElementById('nc_1_n1t');
    if (!b || !bar) return null;
    function r(el) {
      var x = el.getBoundingClientRect();
      return { x: x.x, y: x.y, left: x.left, top: x.top, width: x.width, height: x.height, right: x.right, bottom: x.bottom };
    }
    return {
      btn: r(b),
      bar: r(bar),
      win: {
        innerWidth: window.innerWidth, innerHeight: window.innerHeight,
        outerWidth: window.outerWidth, outerHeight: window.outerHeight,
        screenX: window.screenX, screenY: window.screenY, dpr: window.devicePixelRatio,
      },
    };
  }

  function payload() {
    return {
      startedAt: startedAt,
      timeOrigin: Math.round(timeOrigin),
      events: events,
      rects: rects || snapRects(),
      meta: { ua: navigator.userAgent, href: location.href },
    };
  }

  function send(force) {
    var now = Date.now();
    if (!force && now - lastPost < 100) return;
    if (!events.length) return;
    lastPost = now;
    var body = JSON.stringify(payload());
    // NOTE: navigator.sendBeacon() returns true here but Firefox drops the
    // beacon to http://127.0.0.1 from an https page. keepalive fetch works
    // (text/plain avoids a CORS preflight).
    try {
      fetch('http://127.0.0.1:18080/traj.json', {
        method: 'POST', mode: 'cors', keepalive: true,
        headers: { 'content-type': 'text/plain' }, body: body,
      }).catch(function () {});
    } catch (e) {}
  }

  function flush() { send(true); }

  function rec(e) {
    var t = e.target;
    events.push({
      type: e.type,
      ts: Math.round(performance.now()),
      dt: Date.now(),
      x: e.clientX, y: e.clientY,
      sx: e.screenX, sy: e.screenY,
      pageX: e.pageX, pageY: e.pageY,
      button: e.button, buttons: e.buttons,
      trusted: e.isTrusted,
      target: {
        tag: (t && t.tagName) || '',
        id: (t && t.id) || '',
        cls: (t && t.className) || '',
      },
    });
    if (e.type === 'mousedown') {
      downSeen = true;
      if (!rects) rects = snapRects();
      if (!interval) interval = setInterval(function () { send(false); }, 120);
      send(true);
    }
    if (downSeen) {
      clearTimeout(postTimer);
      postTimer = setTimeout(flush, 700);
    }
  }

  var triggers = ['mouseup', 'pointerup'];
  types.forEach(function (type) { window.addEventListener(type, rec, true); });
  triggers.forEach(function (type) { window.addEventListener(type, flush, true); });
  window.addEventListener('pagehide', flush, true);
  window.addEventListener('beforeunload', flush, true);
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'hidden') flush(); }, true);

  window.__trajRecorder = {
    payload: payload,
    post: flush,
    stop: function () {
      types.forEach(function (type) { window.removeEventListener(type, rec, true); });
      triggers.forEach(function (type) { window.removeEventListener(type, flush, true); });
      window.removeEventListener('pagehide', flush, true);
      window.removeEventListener('beforeunload', flush, true);
      clearTimeout(postTimer);
      if (interval) clearInterval(interval);
      interval = null;
    },
  };
  return 'recorder installed (events=' + events.length + ')';
})();
