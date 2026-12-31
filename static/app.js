/* 围棋对战 —— 前端 */
(function () {
  "use strict";

  const $ = function (id) { return document.getElementById(id); };
  const MARK = "__META__";
  const SIDE_CN = { 1: "黑棋", 2: "白棋" };

  let CFG = null;
  let ST = null;               // 服务端回来的棋局状态
  let BUSY = false;
  let ABORTS = [];
  let USAGE = { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 };

  /* ================= 小工具 ================= */
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function toast(msg, type) {
    const el = document.createElement("div");
    el.className = "toast" + (type ? " " + type : "");
    el.textContent = msg;
    $("toastBox").appendChild(el);
    setTimeout(function () {
      el.style.transition = "opacity .25s";
      el.style.opacity = "0";
      setTimeout(function () { el.remove(); }, 260);
    }, type === "err" ? 4000 : 1900);
  }

  function sleep(ms) {
    return new Promise(function (r) { setTimeout(r, ms); });
  }

  function visible(full) {
    const i = full.indexOf(MARK);
    if (i >= 0) return full.slice(0, i);
    for (let k = Math.min(MARK.length - 1, full.length); k > 1; k--) {
      if (full.slice(-k) === MARK.slice(0, k)) return full.slice(0, full.length - k);
    }
    return full;
  }

  function addUsage(u) {
    if (!u) return;
    USAGE.prompt_tokens += u.prompt_tokens || 0;
    USAGE.completion_tokens += u.completion_tokens || 0;
    USAGE.total_tokens += u.total_tokens ||
      ((u.prompt_tokens || 0) + (u.completion_tokens || 0));
    $("pTokens").textContent = USAGE.total_tokens + " tokens";
  }

  /* ================= 流式请求 ================= */
  async function streamPost(url, payload, onText) {
    const ctl = new AbortController();
    ABORTS.push(ctl);
    let res;
    try {
      res = await fetch(url, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload), signal: ctl.signal
      });
    } catch (e) {
      ABORTS = ABORTS.filter(function (x) { return x !== ctl; });
      if (e && e.name === "AbortError") return { text: "", meta: null, error: "已停止" };
      return { text: "", meta: null, error: "请求发不出去：" + (e && e.message) };
    }
    if (!res.ok) {
      ABORTS = ABORTS.filter(function (x) { return x !== ctl; });
      let msg = "HTTP " + res.status;
      try { const j = await res.json(); msg = j.error || msg; } catch (e) { }
      return { text: "", meta: null, error: msg };
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let full = "";
    try {
      while (true) {
        const r = await reader.read();
        if (r.done) break;
        full += dec.decode(r.value, { stream: true });
        onText(visible(full));
      }
    } catch (e) {
      if (!(e && e.name === "AbortError")) {
        ABORTS = ABORTS.filter(function (x) { return x !== ctl; });
        return { text: visible(full), meta: null, error: String(e && e.message || e) };
      }
    }
    ABORTS = ABORTS.filter(function (x) { return x !== ctl; });
    const idx = full.indexOf(MARK);
    const text = (idx >= 0 ? full.slice(0, idx) : full).replace(/\s+$/, "");
    let meta = null;
    if (idx >= 0) {
      try { meta = JSON.parse(full.slice(idx + MARK.length)); } catch (e) { }
    }
    onText(text);
    return { text: text, meta: meta, error: meta && meta.error };
  }

  /* ================= 棋盘渲染（只给你看） ================= */
  function draw() {
    const cv = $("board");
    const box = cv.parentElement;
    const dpr = window.devicePixelRatio || 1;
    const W = Math.max(100, box.clientWidth), H = Math.max(100, box.clientHeight);
    cv.width = Math.round(W * dpr);
    cv.height = Math.round(H * dpr);
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    if (!ST) {
      ctx.fillStyle = "#1b222c";
      ctx.fillRect(0, 0, W, H);
      ctx.fillStyle = "#61707f";
      ctx.font = "14px -apple-system, PingFang SC, Microsoft YaHei, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("点「新开一局」", W / 2, H / 2);
      return;
    }

    const n = ST.n;
    // 决定显示哪一块：大棋盘自动缩放到有棋子的地方
    let x0 = 1, y0 = 1, x1 = n, y1 = n;
    if ($("fit").checked && n > 25 && ST.moves.length) {
      let minx = n, maxx = 1, miny = n, maxy = 1, any = false;
      for (let i = 0; i < ST.moves.length; i++) {
        const m = ST.moves[i];
        if (!m.x) continue;
        any = true;
        if (m.x < minx) minx = m.x; if (m.x > maxx) maxx = m.x;
        if (m.y < miny) miny = m.y; if (m.y > maxy) maxy = m.y;
      }
      if (any) {
        const pad = Math.max(3, Math.round(n * 0.06));
        x0 = Math.max(1, minx - pad); x1 = Math.min(n, maxx + pad);
        y0 = Math.max(1, miny - pad); y1 = Math.min(n, maxy + pad);
      }
    }
    const cols = x1 - x0 + 1, rows = y1 - y0 + 1;

    // 木纹底
    ctx.fillStyle = "#d9b483";
    ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = "rgba(150,110,70,.07)";
    for (let i = 0; i < 26; i++) {
      ctx.fillRect(0, (i * 37) % H, W, 2);
    }

    const pad = Math.max(4, Math.min(18, Math.min(W, H) * 0.03));
    const cell = Math.min((W - pad * 2) / cols, (H - pad * 2) / rows);
    const ox = (W - cell * cols) / 2, oy = (H - cell * rows) / 2;

    const cx = function (x) { return ox + (x - x0 + 0.5) * cell; };
    const cy = function (y) { return oy + (y - y0 + 0.5) * cell; };

    // 网格
    if (cell >= 5) {
      ctx.strokeStyle = "rgba(60,40,20,.65)";
      ctx.lineWidth = cell >= 12 ? 1 : 0.6;
      ctx.beginPath();
      for (let x = x0; x <= x1; x++) {
        ctx.moveTo(cx(x), cy(y0) - cell / 2);
        ctx.lineTo(cx(x), cy(y1) + cell / 2);
      }
      for (let y = y0; y <= y1; y++) {
        ctx.moveTo(cx(x0) - cell / 2, cy(y));
        ctx.lineTo(cx(x1) + cell / 2, cy(y));
      }
      ctx.stroke();
    }

    // 星位（只有小棋盘画得下才画）
    if (cell >= 10 && (n === 9 || n === 13 || n === 19)) {
      const pts = n === 9 ? [[3, 3], [3, 7], [7, 3], [7, 7], [5, 5]]
        : n === 13 ? [[4, 4], [4, 10], [10, 4], [10, 10], [7, 7]]
          : [[4, 4], [4, 10], [4, 16], [10, 4], [10, 10], [10, 16],
             [16, 4], [16, 10], [16, 16]];
      ctx.fillStyle = "rgba(40,25,10,.8)";
      pts.forEach(function (p) {
        if (p[0] < x0 || p[0] > x1 || p[1] < y0 || p[1] > y1) return;
        ctx.beginPath();
        ctx.arc(cx(p[0]), cy(p[1]), Math.max(1.5, cell * 0.09), 0, 6.2832);
        ctx.fill();
      });
    }

    // 棋子
    const r = Math.max(1.4, cell * 0.46);
    const grid = ST.grid;
    for (let x = x0; x <= x1; x++) {
      for (let y = y0; y <= y1; y++) {
        const v = grid.charAt((x - 1) * n + (y - 1));
        if (v === "0") continue;
        ctx.beginPath();
        ctx.arc(cx(x), cy(y), r, 0, 6.2832);
        if (v === "1") {
          ctx.fillStyle = cell >= 8 ? "#1a1f26" : "#20262e";
          ctx.fill();
        } else {
          ctx.fillStyle = "#f2f5f8";
          ctx.fill();
          if (cell >= 8) {
            ctx.strokeStyle = "rgba(90,105,120,.6)";
            ctx.lineWidth = 0.8;
            ctx.stroke();
          }
        }
      }
    }

    // 最后一手的标记
    const last = ST.moves.length ? ST.moves[ST.moves.length - 1] : null;
    if (last && last.x && last.x >= x0 && last.x <= x1
      && last.y >= y0 && last.y <= y1) {
      ctx.beginPath();
      ctx.arc(cx(last.x), cy(last.y), Math.max(1, r * 0.34), 0, 6.2832);
      ctx.fillStyle = last.c === 1 ? "#ff6b6b" : "#e0453c";
      ctx.fill();
    }

    // 坐标（只有格子够大才画得下）
    if (cell >= 16) {
      ctx.fillStyle = "rgba(60,40,20,.75)";
      ctx.font = Math.min(12, cell * 0.42) + "px ui-monospace, Consolas, monospace";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      for (let y = y0; y <= y1; y++) {
        ctx.fillText(String(y), cx(x0) - cell * 0.75, cy(y));
      }
      for (let x = x0; x <= x1; x++) {
        ctx.fillText(String(x), cx(x), cy(y0) - cell * 0.75);
      }
    }
  }

  /* ================= 界面更新 ================= */
  function render() {
    if (!ST) {
      $("pInfo").textContent = "-";
      $("turnBar").textContent = "点「新开一局」开始";
      $("recs").innerHTML = '<div class="empty">还没有落子</div>';
      $("moveNo").textContent = "0";
      $("bCaps").textContent = "0";
      $("wCaps").textContent = "0";
      draw();
      return;
    }
    $("pInfo").textContent = ST.n + "×" + ST.n + " · 吃 " + ST.target + " 子胜";
    $("bName").textContent = (CFG && CFG.black.name) || "黑棋";
    $("wName").textContent = (CFG && CFG.white.name) || "白棋";
    $("bCaps").textContent = ST.caps_black;
    $("wCaps").textContent = ST.caps_white;
    $("tgt").textContent = "目标 " + ST.target;
    $("moveNo").textContent = ST.move_no;

    if (ST.over) {
      const w = ST.winner;
      $("turnBar").innerHTML = w === 0
        ? '<span class="who">下完了，吃子数一样，和棋</span>'
        : '<span class="who ' + (w === 1 ? "b" : "w") + '">' +
          esc(w === 1 ? $("bName").textContent : $("wName").textContent) +
          " 赢了</span>";
    } else {
      const t = ST.to_move;
      $("turnBar").innerHTML = '轮到 <span class="who ' + (t === 1 ? "b" : "w") +
        '">' + esc(t === 1 ? $("bName").textContent : $("wName").textContent) +
        "</span> 走第 " + (ST.move_no + 1) + " 手";
    }

    $("recCount").textContent = ST.move_no ? "共 " + ST.move_no + " 手" : "";
    const rs = ST.moves.slice().reverse();
    $("recs").innerHTML = rs.length ? rs.map(function (m, i) {
      const no = ST.moves.length - i;
      const mv = m.x ? m.x + "," + m.y : "pass";
      return '<div class="rec' + (i === 0 ? " hot" : "") + '">' +
        '<span class="no">' + no + "</span>" +
        '<span class="mv ' + (m.c === 1 ? "b" : "w") + '">' + esc(mv) + "</span>" +
        '<span class="rs">' + esc(m.reason || "") + "</span>" +
        (m.taken ? '<span class="tk">提' + m.taken + "</span>" : "") +
        "</div>";
    }).join("") : '<div class="empty">还没有落子</div>';

    draw();
  }

  function addComment(no, text, live) {
    const box = $("comments");
    const ph = box.querySelector(".empty");
    if (ph) ph.remove();
    if (live) {
      let el = box.querySelector(".cm.live");
      if (!el) {
        el = document.createElement("div");
        el.className = "cm live";
        el.innerHTML = '<span class="n">#' + no + "</span><span class=\"tx\"></span>";
        box.appendChild(el);
      }
      el.querySelector(".tx").textContent = text.trim();
      box.scrollTop = box.scrollHeight;
      return el;
    }
    let el = box.querySelector(".cm.live");
    if (!el) {
      el = document.createElement("div");
      el.className = "cm";
      el.innerHTML = '<span class="n">#' + no + "</span><span class=\"tx\"></span>";
      box.appendChild(el);
    }
    el.className = "cm";
    el.querySelector(".tx").textContent = text.trim();
    box.scrollTop = box.scrollHeight;
    return el;
  }

  function setBusy(on) {
    BUSY = on;
    $("btnNew").disabled = on;
    $("btnStep").disabled = on;
    $("btnAuto").disabled = on;
    $("btnStop").style.display = on ? "" : "none";
    $("btnAuto").textContent = on ? "进行中…" : "自动对局";
  }

  /* ================= 走一手 ================= */
  async function doMove() {
    if (!ST || ST.over) return false;
    const who = ST.to_move === 1
      ? ((CFG && CFG.black.name) || "黑棋") : ((CFG && CFG.white.name) || "白棋");
    $("thinkWho").textContent = " · " + who;
    const think = $("think");
    think.textContent = "（正在想…）";
    think.classList.add("live");

    const res = await streamPost("/api/move", {}, function (t) {
      if ($("showText").checked) {
        think.textContent = t || "（正在想…）";
        think.scrollTop = think.scrollHeight;
      }
    });
    think.classList.remove("live");
    if (res.meta && res.meta.usage) addUsage(res.meta.usage);
    if (!res.meta) {
      toast(res.error || "这一手失败了", "err");
      return false;
    }
    if ($("showText").checked && res.text) think.textContent = res.text.trim();
    if (res.meta.error) toast("出错：" + res.meta.error, "err");

    const before = ST.move_no;
    if (res.meta.state) ST = res.meta.state;
    render();

    const applied = res.meta.move;
    if (applied && ST.move_no > before) {
      const no = ST.move_no;
      // 解说
      if ($("useComment").checked && CFG && CFG.commentator) {
        const el = addComment(no, "（解说正在看…）", true);
        const r2 = await streamPost("/api/comment", { index: no - 1 },
          function (t) { addComment(no, t || "（正在写…）", true); });
        if (r2.meta && r2.meta.usage) addUsage(r2.meta.usage);
        if (r2.text) addComment(no, r2.text, false);
        else if (r2.error) el.remove();
      }
    }
    return true;
  }

  async function autoPlay() {
    if (BUSY) return;
    if (!ST || ST.over) {
      const okNew = await newGame();
      if (!okNew) return;
    }
    setBusy(true);
    let guard = 0;
    while (BUSY && ST && !ST.over && guard < 2000) {
      guard += 1;
      const moved = await doMove();
      if (!moved) break;
      if (!BUSY) break;
      await sleep(260);
    }
    setBusy(false);
  }

  /* ================= 开局 ================= */
  async function newGame() {
    const n = parseInt($("selN").value, 10) || 9;
    const target = parseInt($("selTarget").value, 10) || 10;
    try {
      const r = await fetch("/api/new", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ n: n, target: target })
      });
      const j = await r.json();
      if (!j.ok) { toast(j.error || "开不了局", "err"); return false; }
      ST = j.state;
      USAGE = { prompt_tokens: 0, completion_tokens: 0, total_tokens: 0 };
      $("pTokens").textContent = "0 tokens";
      $("comments").innerHTML = '<div class="empty">开局后解说会在这里点评每一手</div>';
      $("think").textContent = "（还没开始）";
      $("thinkWho").textContent = "";
      render();
      toast("新开一局：" + n + "×" + n + "，吃 " + target + " 子获胜", "ok");
      return true;
    } catch (e) {
      toast("开不了局：" + e.message, "err");
      return false;
    }
  }

  /* ================= 启动 ================= */
  async function boot() {
    $("btnNew").onclick = newGame;
    $("btnStep").onclick = async function () {
      if (BUSY || !ST || ST.over) return;
      setBusy(true);
      await doMove();
      setBusy(false);
    };
    $("btnAuto").onclick = autoPlay;
    $("btnStop").onclick = function () {
      BUSY = false;
      ABORTS.forEach(function (c) { try { c.abort(); } catch (e) { } });
      ABORTS = [];
      setBusy(false);
      toast("已停下", "ok");
    };
    $("fit").onchange = draw;
    $("showText").onchange = function () {
      if (!this.checked) $("think").textContent = "（已隐藏，勾上就看得到）";
    };
    window.addEventListener("resize", draw);

    try {
      const r = await fetch("/api/config");
      CFG = await r.json();
    } catch (e) {
      toast("连不上本地服务，确认 gobattle.py 还在跑", "err");
      return;
    }
    if (!CFG || !CFG.ok) { toast("读配置失败", "err"); return; }

    $("pModel").textContent = CFG.model || "-";
    $("selN").value = String(CFG.board_size || 9);
    $("selTarget").value = String(CFG.capture_target || 10);
    $("bName").textContent = CFG.black.name;
    $("wName").textContent = CFG.white.name;
    $("useComment").checked = !!CFG.commentator;
    $("useComment").disabled = !CFG.commentator;

    const notes = [];
    notes.push("黑：" + CFG.black.name + "（" + CFG.black.hint + "）");
    notes.push("白：" + CFG.white.name + "（" + CFG.white.hint + "）");
    if (CFG.commentator) notes.push("解说：" + CFG.commentator.name);
    const el = document.querySelector(".card .note");
    if (el) {
      el.textContent = notes.join("　") +
        "　　模型看不到棋盘，只拿到一份文字落子记录。棋盘是给你看的。" +
        (CFG.ai_hints ? "（已开启「告诉它哪儿只剩一口气」）" : "");
    }

    const st = await (await fetch("/api/state")).json();
    if (st.state) ST = st.state;
    render();
  }

  boot();
})();
