# ditu.amap.com x5sec 滑块验证 — Python + ruyijs 版本

用 `ruyijs`（真实 Firefox 160 引擎：SpiderMonkey + Necko）在 Python 里加载原版
punish 页，回放人工拖动轨迹，由页面自己的 JS 构造并发出 `/_____tmd_____/slide`
请求，最后从 ruyijs 的 cookie jar 里拿 `x5sec`。

## 运行

```bash
cd amap_captcha
sh ruyijs_solver/setup_env.sh          # 仅首次：建 .venv、装 ruyijs、装 zstd 补丁
.venv/bin/python ruyijs_solver/solve.py
```

常用参数：

```bash
.venv/bin/python ruyijs_solver/solve.py --attempts 8 --debug
.venv/bin/python ruyijs_solver/solve.py --seed 123            # 固定合成轨迹种子
.venv/bin/python ruyijs_solver/solve.py --traj samples/traj_mouse_1.json   # 回放指定轨迹文件
```

默认 `--traj auto`：每次 attempt 用 `gen_traj.py` 现生成一条随机的人手风格轨迹
（见下文「轨迹生成」）。

成功输出：

```
[attempt 1]
  challenge: http 200, SECDATA len 169, nonce 0e473074f301b974, secaptcha patched 7
  ready: text='请按住滑块，拖动到最右边' rects={...}
  SUCCESS attempt=1 ms=6321 slide_status=200

=== X5SEC ===
7b2267616f64652d...
```

产物：
- `samples/x5sec_ruyijs.txt`：最近一次成功的 x5sec
- `samples/last_success_ruyijs.json`：meta + x5sec cookie + slide 请求信息 + 页面状态

实测（2026-12-17，macOS arm64，直连）：
- 固定回放 `traj_mouse_1.json` 前 4 次都首次通过（~6.2s），但连续复用同一条轨迹
  几次后服务端 behavior 风控开始返回 `code:300`。
- 改为每次 attempt 随机生成合成轨迹后：单次 attempt 通过率约 50–60%；失败
  （`slide_code=300`）后脚本自动换新 challenge + 新轨迹重试，3 次实测分别在
  attempt 1 / 2 / 1 成功，总体稳定可用。

## 每个 attempt 的流程

1. Python `requests` GET 目标 URL（Firefox 156 UA）→ punish HTML + `window._config_`
   （`SECDATA` / `NCAPPKEY` / `NCTOKENSTR` / `nonce` / `pp` 等）。
2. 建 ruyijs `Context`（Firefox 156 画像：Mac UA / MacIntel / zh-CN / 1710x1112 /
   viewport 1280x640@2x / Asia/Shanghai，`tls="156"`），注入 document-start 的
   WASM shim，`put_resource` 一份打过补丁的 secaptcha blob，然后 `load_page(TARGET, html)`。
3. `advance()` 轮询直到：滑块 DOM 出现、`_config_.ppSign` 就绪、`_config_.ppt`
   有值、`crypto.genRandomValues` 和 `etSign` 都是 function。
4. 读当前滑块 `getBoundingClientRect()`，与轨迹参考 `rects.btn` 差值得到
   `dx/dy`，把轨迹里的事件平移后按原始时间间隔用 `Context.dispatch_input(...)`
   回放（trusted 事件）。默认轨迹由 `gen_traj.py` 每次现生成。
5. 页面自己的 nc/fireye/baxia 代码生成 `slidedata` / `_rand` / `bx-pp` / `bx-et`
   并发起 `/_____tmd_____/slide`（走 Necko，带真实 cookie）。
6. 轮询 `Context.export_cookies()`，拿到 `x5sec` 即成功；否则换新 challenge 重试。

## 为让原版页面在 ruyijs 里跑通做的兼容处理

1. **独立 venv + 新版依赖**
   base conda 环境里旧版 `cryptography 38` / 旧 `brotli` 会让 ruyijs 的 macOS
   Necko helper 直接失败（`cryptography.x509.verification` 不存在 /
   `brotli.Decompressor.process` 不存在）。`setup_env.sh` 建 clean `.venv` 安装
   ruyijs 自带的依赖即可。

2. **zstd 响应解码补丁** — `patches/sitecustomize.py`
   目标站返回 `content-encoding: zstd`，且 zstd 帧不带 content size，ruyijs 的
   Necko helper 调 `zstandard.ZstdDecompressor().decompress(payload)` 会报
   `could not determine content size in frame header`。helper 以 `python -I` 启动，
   只加载 venv `site-packages` 里的 `sitecustomize.py`，所以 setup 脚本把它拷到
   `.venv/lib/pythonX.Y/site-packages/sitecustomize.py`，在
   `ZstdDecompressor.decompress` 失败时退回流式 `decompressobj().decompress()`。

3. **WebAssembly streaming shim** — `solve.py` 的 `WASM_SHIM`
   ruyijs shell 的 `WebAssembly.instantiateStreaming(Response)` 不支持 Response
   （页面会报 `WebAssembly解析失败: ... shell streaming consumes a buffer source`，
   `program.wasm` 装不上、`ppSign` 出不来）。通过 `set_document_start_script`
   在页面首脚本前把 streaming API 改成 `arrayBuffer()` + `WebAssembly.instantiate/compile`。

4. **secaptcha JSVMP 补丁** — `solve.py` 的 `SECAPTCHA_PATCHES`
   secaptcha 的 JSVMP 把 Window getter 当普通函数 unbound 调用
   `(0, getter)(window)`。真实 Firefox 的 Window getter 对 null/undefined `this`
   宽容，ruyijs 会抛 `TypeError: Window receiver is incompatible`，且
   `window.document` 是不可重定义属性，没法在页面里包一层。
   解决：Python 侧把 CDN 拉下来的 secaptcha 原始 blob（header 文本 + `\0` + 数字
   字节）header 里 7 个 host-call helper（`Mt/Nt/qt/zt/Ht/Jt/Gt`）打补丁，失败时
   依次用 `receiver` / `globalThis` 作为 `this` 重试，再以同一 URL `put_resource`
   喂给页面。页面 `secdev_entry` 的 XHR 会拿到这份补丁后的 blob，`self.eval` 后
   `crypto.genRandomValues` 正常安装。

5. 页面会有一条非致命 `TypeError: 'postMessage' called on an object that does not
   implement interface Worker.` 脚本错误（来自页面遥测），不影响滑块与校验通过。

## 轨迹生成：自动合成（默认）+ 人工重录（回退）

复用同一条轨迹（`samples/traj_mouse_1.json`，之前真人拖动录制的 136 个 mouse 事件）
连续通过几次后，服务端会以 `{"code":300}`（行为风控）拒绝——因为轨迹指纹重复。

**自动合成轨迹**（`gen_traj.py`，默认 `--traj auto`）：
- 每次 attempt 生成一条全新的随机轨迹（格式与 `traj_mouse_1.json` 一致，参考坐标系
  为录制时的 1280x640 布局，`solve.py` 会按当前 ruyijs 滑块 rect 平移坐标）；
- 阶段模仿捕获到的真人拖动：页面游走（~0.5–1.2s，14–30 个 mousemove）→ 缓出接近
  按钮 → 按钮上微动 + mousedown → 按住微动/停顿 ~90–230ms → 拖动（慢起、中段
  ~1300px/s 带抖动、末尾停顿 120–280ms）→ 1–2 次大跨度甩尾越过滑条右端 → 收尾微动；
- 事件坐标、间隔、停顿、路径、目标元素（按钮/SPAN/scale_text/CENTER）都随机化，
  每次不同，不会触发同一轨迹复用风控；
- 单次通过率约 50–60%，失败 code:300 时自动换 challenge + 重新生成轨迹重试
  （默认最多 8 次 attempt，整体成功率 >99%）。

**人工重录轨迹（回退，需要用户人工滑一次时用）**：
1. `.venv/bin/python ruyijs_solver/capture_server.py samples/traj_raw_manual.json`
   （监听 `127.0.0.1:18080`，每次 POST 覆盖文件，8s 无新 POST 自动退出）；
2. 用可见浏览器（如 Camoufox）打开目标页（必要时清 cookie 刷新出滑块），注入
   `ruyijs_solver/recorder.js`（返回 `"recorder installed (events=0)"`）；
3. **让用户人工拖动滑块**。recorder 在 mousedown 后每 120ms 增量上报、mouseup /
   pagehide 也会 flush（用 `fetch(...,{keepalive:true})` + `text/plain`；注意
   `navigator.sendBeacon()` 在本页面对 `http://127.0.0.1` 会返回 true 但被 Firefox
   丢弃，不能用作上报通道；页面验证成功后会立即刷新，必须增量上报才不丢轨迹）；
4. 转换并重放：
   `.venv/bin/python ruyijs_solver/convert_traj.py samples/traj_raw_manual.json samples/traj_mouse_manual.json`
   `.venv/bin/python ruyijs_solver/solve.py --traj samples/traj_mouse_manual.json`
5. 浏览器里人工滑成功后本身也会拿到 `x5sec`（保存在 `samples/x5sec_browser_manual.txt`），
   但为了项目能力完整，仍建议用新轨迹走一遍 ruyijs 重放。

当自动重试用尽仍失败时，`solve.py` 会打印醒目提示“这次需要你人工过验证码”。

## 文件

- `solve.py`：主流程（取 challenge → ruyijs 加载 → 回放 → 取 x5sec）
- `gen_traj.py`：随机人手风格轨迹生成器（`--traj auto`）
- `setup_env.sh`：建 `.venv` + 安装依赖 + 拷贝 `sitecustomize.py`
- `patches/sitecustomize.py`：zstd 流式解码补丁
- `convert_traj.py`：`traj_raw.json` → `traj_mouse_1.json` 格式转换
- `recorder.js`：可见浏览器里录制人工拖动轨迹的注入脚本
- `capture_server.py`：本地轨迹接收服务（127.0.0.1:18080）
