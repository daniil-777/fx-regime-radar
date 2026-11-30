/* FX Regime Radar — client enhancement layer for the GitHub Pages web app.
 * Pure vanilla JS, zero external dependencies, reads every colour from CSS custom properties
 * (derived from design/tokens.json), escapes all rendered text, honours prefers-reduced-motion.
 */
(function () {
  "use strict";

  var REGIMES = ["calm", "trend", "chop", "crisis"];
  var GLOSS = {
    calm: "quiet conditions, moves within the usual range",
    trend: "persistent directional movement, low day-to-day noise",
    chop: "large moves without follow-through",
    crisis: "disorderly, moves well outside the usual range",
  };
  var EVENT_LABELS = {
    SNB: "SNB rate decision",
    ECB: "ECB rate decision",
    FOMC: "FOMC rate decision",
    BOE: "BoE rate decision",
    NFP: "US payrolls",
    CPI: "US CPI print",
  };

  function cssVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function palette() {
    return {
      bg: cssVar("--nimbus"),
      front: cssVar("--front"),
      line: cssVar("--line-hex") || cssVar("--line"),
      grid: cssVar("--grid"),
      tx1: cssVar("--tx1"),
      tx2: cssVar("--tx2"),
      tx3: cssVar("--tx3"),
      beacon: cssVar("--beacon"),
      calm: cssVar("--calm"),
      trend: cssVar("--trend"),
      chop: cssVar("--chop"),
      crisis: cssVar("--crisis"),
      mono: cssVar("--mono"),
      ui: cssVar("--ui"),
    };
  }

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function num(v, d, dash) {
    if (v === null || v === undefined || typeof v === "boolean" || isNaN(Number(v))) {
      return dash === undefined ? "—" : dash;
    }
    return Number(v).toFixed(d === undefined ? 2 : d);
  }

  function fmtInt(v) {
    if (v === null || v === undefined || isNaN(Number(v))) return "—";
    return Math.round(Number(v)).toLocaleString("en-US");
  }

  function regimePill(r) {
    var k = REGIMES.indexOf(r) >= 0 ? r : "calm";
    return (
      '<span class="pill"><span class="dot bg-' +
      esc(k) +
      '"></span><span class="' +
      esc(k) +
      '">' +
      esc(r || "unknown") +
      "</span></span>"
    );
  }

  function hexToRgba(hex, a) {
    var h = (hex || "").replace("#", "");
    if (h.length !== 6) return "rgba(154,166,184," + a + ")";
    var r = parseInt(h.slice(0, 2), 16);
    var g = parseInt(h.slice(2, 4), 16);
    var b = parseInt(h.slice(4, 6), 16);
    return "rgba(" + r + "," + g + "," + b + "," + a + ")";
  }

  function reducedMotion() {
    return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function isCoarsePointer() {
    return Boolean(
      (window.matchMedia && window.matchMedia("(pointer: coarse)").matches) ||
        "ontouchstart" in window ||
        (typeof navigator !== "undefined" && navigator.maxTouchPoints > 0)
    );
  }

  var JSON_CACHE = new Map();
  var JSON_INFLIGHT = new Map();
  var mountGen = 0;
  var cleanupFns = [];

  function runCleanups() {
    var fns = cleanupFns;
    cleanupFns = [];
    for (var i = 0; i < fns.length; i++) {
      try {
        fns[i]();
      } catch (_e) {}
    }
  }

  function registerCleanup(gen, fn) {
    if (typeof fn !== "function") return;
    if (gen !== mountGen) {
      try {
        fn();
      } catch (_e) {}
      return;
    }
    cleanupFns.push(fn);
  }

  // Debounced viewport-width watcher (140ms) on resize + orientationchange.
  // Fires ONLY when window.innerWidth actually changes so iOS Safari address-bar
  // vertical scroll never triggers wasteful chart redraws. Auto-cleaned on fx:navigate.
  function onViewportResize(gen, fn) {
    if (typeof fn !== "function") return function () {};
    var lastWidth = typeof window !== "undefined" ? window.innerWidth || 0 : 0;
    var timer = null;
    function schedule() {
      if (timer) clearTimeout(timer);
      timer = setTimeout(function () {
        timer = null;
        if (gen !== mountGen) return;
        var curW = typeof window !== "undefined" ? window.innerWidth || 0 : 0;
        if (curW === lastWidth) return;
        lastWidth = curW;
        fn(curW);
      }, 140);
    }
    window.addEventListener("resize", schedule);
    window.addEventListener("orientationchange", schedule);
    function dispose() {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      window.removeEventListener("resize", schedule);
      window.removeEventListener("orientationchange", schedule);
    }
    registerCleanup(gen, dispose);
    return dispose;
  }

  function fetchJSON(path) {
    if (JSON_CACHE.has(path)) {
      return Promise.resolve(JSON_CACHE.get(path));
    }
    if (JSON_INFLIGHT.has(path)) {
      return JSON_INFLIGHT.get(path);
    }
    var req = fetch(path, { cache: "default" })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (data) {
        JSON_CACHE.set(path, data);
        JSON_INFLIGHT.delete(path);
        return data;
      })
      .catch(function (err) {
        JSON_INFLIGHT.delete(path);
        throw err;
      });
    JSON_INFLIGHT.set(path, req);
    return req;
  }

  function scheduleIdleWarm() {
    var warm = function () {
      ["data/overview.json", "data/ask.json", "data/treasury.json"].forEach(function (p) {
        if (!JSON_CACHE.has(p) && !JSON_INFLIGHT.has(p)) {
          fetchJSON(p).catch(function () {});
        }
      });
    };
    if (typeof window.requestIdleCallback === "function") {
      window.requestIdleCallback(warm, { timeout: 1500 });
    } else {
      setTimeout(warm, 350);
    }
  }

  function setupCanvas(canvas, heightPx, opts) {
    opts = opts || {};
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    var parentW = 0;
    if (canvas && canvas.parentElement) {
      var rawW = Math.round(canvas.parentElement.clientWidth || 0);
      if (rawW > 0 && typeof getComputedStyle === "function") {
        try {
          var cs = getComputedStyle(canvas.parentElement);
          var pL = parseFloat(cs && cs.paddingLeft) || 0;
          var pR = parseFloat(cs && cs.paddingRight) || 0;
          if (rawW - pL - pR >= 100) rawW = Math.round(rawW - pL - pR);
        } catch (_csErr) {}
      }
      parentW = rawW;
    }
    var minW = typeof opts.minWidth === "number" ? opts.minWidth : 220;
    var w;
    if (parentW > 0) {
      w = Math.max(minW, parentW);
      // On narrow viewports, never force wider than the actual container if container is valid (>= 120px)
      if (parentW < minW && parentW >= 120) w = parentW;
    } else {
      var vw = typeof window !== "undefined" && window.innerWidth ? window.innerWidth - 48 : 640;
      w = Math.max(minW, Math.round(vw));
    }
    var baseH = heightPx || 320;
    var h = baseH;
    var compact = w < 480;
    if (compact && !opts.fixedHeight) {
      if (typeof opts.mobileHeight === "number") {
        h = opts.mobileHeight;
      } else if (baseH >= 380) {
        h = Math.max(260, Math.min(baseH, Math.round(w * 0.92)));
      } else if (baseH >= 240) {
        h = Math.max(200, Math.round(baseH * 0.82));
      } else if (baseH >= 160) {
        h = Math.max(145, Math.round(baseH * 0.9));
      }
    }
    var targetW = Math.round(w * dpr);
    var targetH = Math.round(h * dpr);
    if (canvas.style.width !== w + "px") canvas.style.width = w + "px";
    if (canvas.style.height !== h + "px") canvas.style.height = h + "px";
    if (canvas.style.maxWidth !== "100%") canvas.style.maxWidth = "100%";
    if (canvas.width !== targetW) canvas.width = targetW;
    if (canvas.height !== targetH) canvas.height = targetH;
    var ctx = canvas.getContext("2d");
    if (ctx && typeof ctx.setTransform === "function") {
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    return { ctx: ctx, w: w, h: h, compact: compact };
  }

  function formatAxisDate(dateStr, compact, spanDays) {
    var s = String(dateStr || "");
    if (!compact) {
      return spanDays && spanDays < 180 ? s : s.slice(0, 7);
    }
    if (!spanDays || spanDays >= 1400) return s.slice(0, 4);
    if (spanDays >= 180) return s.slice(2, 7);
    return s.slice(2, 10);
  }

  function fmtAxisNum(v, compact) {
    var abs = Math.abs(v);
    if (compact) {
      if (abs >= 10000) return (v / 1000).toFixed(0) + "k";
      if (abs >= 1000) return (v / 1000).toFixed(1) + "k";
      if (abs >= 100) return String(Math.round(v));
      if (abs >= 10) return v.toFixed(1);
      return v.toFixed(3);
    }
    return abs < 100 ? v.toFixed(3) : Math.round(v).toLocaleString("en-US");
  }

  function sparkSVG(vals, color, w, h) {
    if (!vals || vals.length < 2) return "";
    w = w || 180;
    h = h || 36;
    var lo = Math.min.apply(null, vals);
    var hi = Math.max.apply(null, vals);
    var span = hi - lo || 1;
    var pts = [];
    for (var i = 0; i < vals.length; i++) {
      var x = 1 + (i * (w - 2)) / (vals.length - 1);
      var y = h - 2 - ((vals[i] - lo) / span) * (h - 4);
      pts.push(x.toFixed(1) + "," + y.toFixed(1));
    }
    var last = pts[pts.length - 1].split(",");
    return (
      '<svg width="100%" height="' +
      h +
      '" viewBox="0 0 ' +
      w +
      " " +
      h +
      '" preserveAspectRatio="none" style="display:block;margin-top:8px;max-width:' +
      w +
      'px"><polyline fill="none" stroke="' +
      esc(color) +
      '" stroke-width="1.6" points="' +
      pts.join(" ") +
      '"/><circle cx="' +
      last[0] +
      '" cy="' +
      last[1] +
      '" r="2.4" fill="' +
      esc(color) +
      '"/></svg>'
    );
  }

  function traceSVG(risk, lo, hi, color) {
    if (!risk || risk.length < 2) return "";
    var w = 920;
    var h = 58;
    var n = risk.length;
    function y(v) {
      var c = Math.max(0, Math.min(1, Number(v) || 0));
      return h - 4 - c * (h - 8);
    }
    var linePts = [];
    var topPts = [];
    var botPts = [];
    for (var i = 0; i < n; i++) {
      var x = (i * w) / (n - 1);
      linePts.push(x.toFixed(1) + "," + y(risk[i]).toFixed(1));
      if (lo && hi && lo.length === n && hi.length === n) {
        topPts.push(x.toFixed(1) + "," + y(hi[i]).toFixed(1));
        botPts.unshift(x.toFixed(1) + "," + y(lo[i]).toFixed(1));
      }
    }
    var poly =
      topPts.length > 0
        ? '<polygon points="' +
          topPts.join(" ") +
          " " +
          botPts.join(" ") +
          '" fill="' +
          esc(color) +
          '" fill-opacity="0.10"/>'
        : "";
    var yThr = y(0.22).toFixed(1);
    var yEnd = y(risk[n - 1]).toFixed(1);
    return (
      '<svg class="trace" viewBox="0 0 ' +
      w +
      " " +
      h +
      '" width="100%" height="' +
      h +
      '" role="img" aria-label="Ninety-day change-risk trace" preserveAspectRatio="none">' +
      '<line x1="0" y1="' +
      yThr +
      '" x2="' +
      w +
      '" y2="' +
      yThr +
      '" stroke="var(--tx3)" stroke-width="0.9" stroke-dasharray="3 4" opacity="0.7"/>' +
      poly +
      '<polyline points="' +
      linePts.join(" ") +
      '" fill="none" stroke="' +
      esc(color) +
      '" stroke-width="1.6"/>' +
      '<circle class="dot pulse" cx="' +
      w +
      '" cy="' +
      yEnd +
      '" r="3" fill="' +
      esc(color) +
      '"/></svg>' +
      '<div class="trace-axis"><span>90 days ago</span><span>alarm line 0.22</span><span>today</span></div>'
    );
  }

  function gaugeSVG(score, label) {
    var pal = palette();
    var s = Math.max(0, Math.min(100, Number(score) || 0));
    var col = s >= 75 ? pal.calm : s >= 55 ? pal.trend : s >= 35 ? pal.chop : pal.crisis;
    var size = 112;
    var r = size * 0.42;
    var cx = size / 2;
    var cy = size * 0.58;
    function pt(a) {
      return [cx + r * Math.cos(Math.PI * (1 - a)), cy - r * Math.sin(Math.PI * (1 - a))];
    }
    var p0 = pt(0);
    var p1 = pt(s / 100);
    var pe = pt(1);
    var large = s > 50 ? 1 : 0;
    return (
      '<svg width="' +
      size +
      '" height="' +
      Math.round(size * 0.66) +
      '" viewBox="0 0 ' +
      size +
      " " +
      Math.round(size * 0.66) +
      '"><path d="M ' +
      p0[0].toFixed(1) +
      " " +
      p0[1].toFixed(1) +
      " A " +
      r.toFixed(1) +
      " " +
      r.toFixed(1) +
      " 0 1 1 " +
      pe[0].toFixed(1) +
      " " +
      pe[1].toFixed(1) +
      '" fill="none" stroke="' +
      esc(pal.line) +
      '" stroke-width="9" stroke-linecap="round"/>' +
      (s > 0.5
        ? '<path d="M ' +
          p0[0].toFixed(1) +
          " " +
          p0[1].toFixed(1) +
          " A " +
          r.toFixed(1) +
          " " +
          r.toFixed(1) +
          " 0 " +
          large +
          " 1 " +
          p1[0].toFixed(1) +
          " " +
          p1[1].toFixed(1) +
          '" fill="none" stroke="' +
          esc(col) +
          '" stroke-width="9" stroke-linecap="round"/>'
        : "") +
      '<text x="' +
      cx +
      '" y="' +
      (cy - 2) +
      '" text-anchor="middle" font-family="' +
      esc(pal.mono) +
      '" font-size="22" fill="' +
      esc(pal.tx1) +
      '">' +
      Math.round(s) +
      '</text><text x="' +
      cx +
      '" y="' +
      (cy + 15) +
      '" text-anchor="middle" font-family="' +
      esc(pal.ui) +
      '" font-size="10" fill="' +
      esc(pal.tx2) +
      '">' +
      esc(label || "") +
      "</text></svg>"
    );
  }

  function sirenRingSVG(pctVal, label) {
    var pal = palette();
    var p = Math.max(0, Math.min(100, Number(pctVal) || 0));
    var col = p < 90 ? pal.tx2 : p <= 98 ? pal.chop : pal.crisis;
    var r = 24;
    var c = 2 * Math.PI * r;
    var dash = (c * p) / 100;
    return (
      '<div style="display:flex;align-items:center;gap:12px">' +
      '<svg width="60" height="60" viewBox="0 0 60 60"><circle cx="30" cy="30" r="' +
      r +
      '" fill="none" stroke="' +
      esc(pal.line) +
      '" stroke-width="5"/><circle cx="30" cy="30" r="' +
      r +
      '" fill="none" stroke="' +
      esc(col) +
      '" stroke-width="5" stroke-linecap="round" stroke-dasharray="' +
      dash.toFixed(1) +
      " " +
      c.toFixed(1) +
      '" transform="rotate(-90 30 30)"/><text x="30" y="35" text-anchor="middle" font-family="' +
      esc(pal.mono) +
      '" font-size="13" fill="' +
      esc(pal.tx1) +
      '">' +
      Math.round(p) +
      '</text></svg><div><div style="font-weight:500">' +
      esc(label) +
      '</div><div class="tx3" style="font-size:12px">anomaly percentile</div></div></div>'
    );
  }

  // =========================================================================
  // 1. OVERVIEW
  // =========================================================================
  function initOverview(gen) {
    var root = document.getElementById("overview-app");
    if (!root) return;
    fetchJSON("data/overview.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        var curUni = data.order[0] || "fx";
        var curPair = (data.universes[curUni] && data.universes[curUni].order[0]) || "EURUSD";
        var pal = palette();

        function render() {
          var u = data.universes[curUni];
          if (!u) return;
          if (!u.pairs[curPair]) curPair = u.order[0];
          var p = u.pairs[curPair];
          var col = pal[p.regime] || pal.tx2;

          var uniBtns = data.order
            .map(function (k) {
              var active = k === curUni ? " active" : "";
              return (
                '<button type="button" class="seg' +
                active +
                '" data-uni="' +
                esc(k) +
                '">' +
                esc(data.universes[k].label) +
                "</button>"
              );
            })
            .join("");
          var pairBtns = u.order
            .map(function (code) {
              var active = code === curPair ? " active" : "";
              return (
                '<button type="button" class="seg' +
                active +
                '" data-pair="' +
                esc(code) +
                '">' +
                esc(u.pairs[code].label) +
                "</button>"
              );
            })
            .join("");

          var band =
            p.risk_lo !== null && p.risk_hi !== null
              ? num(p.risk_lo, 2) + " to " + num(p.risk_hi, 2)
              : "—";
          var votes = ["HMM", "BOCPD", "vol rule"]
            .map(function (lbl, idx) {
              var on = p.votes && p.votes[idx];
              return (
                '<span class="vitem"><span class="pip" style="' +
                (on ? "background:" + col + ";border-color:" + col : "") +
                '"></span>' +
                lbl +
                "</span>"
              );
            })
            .join("");

          var t = u.trust || {};
          var brierTxt =
            t.live_brier !== null
              ? "Brier " + num(t.live_brier, 3) + " vs " + num(t.frozen_brier, 3) + " frozen"
              : "Brier warming up · " + t.n_resolved + "/" + t.min_resolved + " resolved";
          var covTxt =
            t.coverage_live !== null
              ? "coverage " + Math.round(t.coverage_live * 100) + "% vs 90% target"
              : t.coverage_frozen !== null
              ? "coverage " + (t.coverage_frozen * 100).toFixed(1) + "% frozen · target 90%"
              : "";
          var chainTxt = t.chain_head
            ? "chain " +
              esc(t.chain_head.slice(0, 8)) +
              " " +
              (t.chain_ok ? '<span class="calm">✓</span>' : '<span class="crisis">✗</span>')
            : "";

          var ev = u.next_event;
          var d1 = ev
            ? '<div class="card"><h3>Next scheduled storm</h3><div style="font-size:17px;font-weight:500">' +
              esc(EVENT_LABELS[ev.type] || ev.type) +
              '</div><div class="mono ' +
              (ev.days <= 5 ? "chop" : "tx2") +
              '" style="font-size:13px;margin-top:4px">in ' +
              ev.days +
              " day" +
              (ev.days === 1 ? "" : "s") +
              " · " +
              esc(ev.date) +
              '</div><div class="tx3" style="font-size:12px;margin-top:4px">scheduled dates only — surprises have no calendar</div></div>'
            : '<div class="card"><h3>Next scheduled storm</h3><p class="tx2" style="margin:0">No upcoming scheduled event loaded.</p></div>';

          var lcol =
            p.treasury_light === "hedge"
              ? "crisis"
              : p.treasury_light === "wait"
              ? "calm"
              : "chop";
          var d2 = p.treasury_light
            ? '<div class="card"><h3>Treasury light · ' +
              esc(p.label) +
              '</h3><div style="display:flex;align-items:center;gap:8px;font-size:18px;font-weight:500;text-transform:uppercase"><span class="dot bg-' +
              lcol +
              '"></span><span class="' +
              lcol +
              '">' +
              esc(p.treasury_light) +
              "</span></div>" +
              (p.treasury_chf_wait
                ? '<div class="mono tx2" style="font-size:13px;margin-top:4px">waiting risk ≈ CHF ' +
                  fmtInt(p.treasury_chf_wait) +
                  ' <span class="tx3">(99% ES · €500k · 4 wk)</span></div>'
                : "") +
              '<div class="tx3" style="font-size:12px;margin-top:4px">' +
              esc(p.treasury_reason) +
              '</div><div style="margin-top:8px;font-size:12.5px"><a href="treasury.html">Open Treasury calculator →</a></div></div>'
            : '<div class="card"><h3>Treasury light</h3><p class="tx2" style="margin:0;font-size:13.5px">Treasury VaR/ES lights are computed for the FX majors universe.</p><div style="margin-top:8px;font-size:12.5px"><a href="treasury.html">Open Treasury calculator →</a></div></div>';

          var d3 =
            '<div class="card"><h3>Interval coverage</h3><div class="mono" style="font-size:24px;font-weight:500">' +
            (t.coverage_live !== null
              ? (t.coverage_live * 100).toFixed(1) + "%"
              : t.coverage_frozen !== null
              ? (t.coverage_frozen * 100).toFixed(1) + "%"
              : "—") +
            '</div><div class="mono tx3" style="font-size:12px;margin-top:4px">target 90% · frozen test n = ' +
            fmtInt(t.coverage_n) +
            '</div><div style="margin-top:8px;font-size:12.5px"><a href="proof.html">Verify on Proof →</a></div></div>';

          var alertHtml = (u.alerts || [])
            .map(function (a) {
              return (
                '<div class="alert-row"><span class="dot bg-' +
                esc(a.level) +
                '"></span><span>' +
                esc(a.text) +
                "</span></div>"
              );
            })
            .join("");

          var boardHtml = "";
          if (u.order.length <= 4) {
            boardHtml =
              '<div class="grid">' +
              u.order
                .map(function (code) {
                  var m = u.pairs[code];
                  var mcol = pal[m.regime] || pal.tx2;
                  var bTxt =
                    m.risk_lo !== null && m.risk_hi !== null
                      ? Math.round(m.risk_lo * 100) + "–" + Math.round(m.risk_hi * 100) + "%"
                      : "—";
                  return (
                    '<div class="card card-click" data-pick-pair="' +
                    esc(code) +
                    '" style="cursor:pointer' +
                    (code === curPair ? ";border-color:var(--beacon)" : "") +
                    '">' +
                    '<div class="kv" style="flex-wrap:wrap;gap:6px 10px;margin-bottom:6px"><strong style="font-size:16px">' +
                    esc(m.label) +
                    "</strong>" +
                    regimePill(m.regime) +
                    '</div><div class="tx3" style="font-size:12.5px;margin-bottom:8px">' +
                    esc(GLOSS[m.regime] || "") +
                    '</div><div class="kv"><span>confidence</span><span class="mono">' +
                    Math.round((m.regime_prob || 0) * 100) +
                    '%</span></div><div class="bar-track"><div style="width:' +
                    Math.round((m.regime_prob || 0) * 100) +
                    "%;background:" +
                    esc(mcol) +
                    '"></div></div><div class="kv" style="margin-top:6px"><span>day <span class="mono">' +
                    m.days_in_regime +
                    '</span></span><span>close <span class="mono">' +
                    num(m.close, m.close < 100 ? 4 : 1) +
                    "</span></span></div>" +
                    sparkSVG(m.spark, mcol, 240, 34) +
                    '<div class="kv" style="margin-top:8px"><span>5-day change risk</span><span class="mono">' +
                    Math.round((m.change_risk_5d || 0) * 100) +
                    '%</span></div><div class="tx3 mono" style="font-size:11.5px">90% band ' +
                    bTxt +
                    " · siren " +
                    Math.round(m.anomaly_pct || 0) +
                    "/100 · " +
                    (m.agreement !== null ? m.agreement + "/3" : "—") +
                    "</div>" +
                    (m.narration && m.narration.text
                      ? '<p class="tx2" style="font-size:12.5px;margin:10px 0 0;border-left:2px solid var(--line-hex);padding-left:10px">' +
                        esc(m.narration.text) +
                        "</p>"
                      : "") +
                    "</div>"
                  );
                })
                .join("") +
              "</div>";
          } else {
            var rows = u.order
              .map(function (code) {
                var m = u.pairs[code];
                var bTxt =
                  m.risk_lo !== null && m.risk_hi !== null
                    ? Math.round(m.risk_lo * 100) + "–" + Math.round(m.risk_hi * 100) + "%"
                    : "—";
                return (
                  '<tr data-pick-pair="' +
                  esc(code) +
                  '" style="cursor:pointer' +
                  (code === curPair ? ";background:var(--nimbus)" : "") +
                  '"><td><strong>' +
                  esc(m.label) +
                  "</strong></td><td>" +
                  regimePill(m.regime) +
                  '</td><td class="num">' +
                  Math.round((m.regime_prob || 0) * 100) +
                  '%</td><td class="num">' +
                  m.days_in_regime +
                  '</td><td class="num">' +
                  Math.round((m.change_risk_5d || 0) * 100) +
                  '%</td><td class="num tx3">' +
                  bTxt +
                  '</td><td class="num">' +
                  (m.agreement !== null ? m.agreement + "/3" : "—") +
                  '</td><td class="num">' +
                  Math.round(m.anomaly_pct || 0) +
                  '</td><td class="num">' +
                  num(m.close, m.close < 100 ? 4 : 2) +
                  "</td></tr>"
                );
              })
              .join("");
            boardHtml =
              '<div class="card scroll"><table><thead><tr><th>market</th><th>regime</th><th class="num">conf.</th><th class="num">day</th><th class="num">5d risk</th><th class="num">90% band</th><th class="num">agree</th><th class="num">siren</th><th class="num">close</th></tr></thead><tbody>' +
              rows +
              "</tbody></table></div>";
          }

          var driftBanner = "";
          if (u.model_stale) {
            driftBanner =
              '<div class="alert-row" style="border-color:var(--crisis);margin-bottom:14px"><span class="dot bg-crisis"></span><span><strong class="crisis">Model stale</strong> · recent log-likelihood fell below the 5th train percentile — <a href="proof.html">inspect drift on Proof →</a></span></div>';
          } else if (u.drift_watch) {
            driftBanner =
              '<div class="alert-row" style="border-color:var(--chop);margin-bottom:14px"><span class="dot bg-chop"></span><span><strong class="chop">Drift watch</strong> · one or more features moved above the train p75 PSI mark — <a href="proof.html">inspect drift on Proof →</a></span></div>';
          }

          root.innerHTML =
            '<div class="ctrl-row"><div class="seg-group" aria-label="Universe">' +
            uniBtns +
            '</div><div class="seg-group" aria-label="Market">' +
            pairBtns +
            "</div></div>" +
            driftBanner +
            '<section class="banner"><div class="eyebrow">' +
            esc(p.label) +
            " · " +
            esc(u.label) +
            " · through " +
            esc(u.data_through) +
            '</div><div class="cond-row"><div><p class="word ' +
            esc(p.regime) +
            '">' +
            esc(p.regime) +
            '</p><p class="gloss">' +
            esc(GLOSS[p.regime] || "") +
            " — day " +
            p.days_in_regime +
            ' of this regime.</p></div><div class="consensus-box"><div class="mono tx3" style="font-size:12px">consensus ' +
            (p.agreement !== null ? p.agreement + "/3" : "—") +
            '</div><div class="votes-row" style="flex-wrap:wrap">' +
            votes +
            '</div></div></div><div class="metrics"><div><span class="mlabel">change risk, 5 day</span><span class="mval">' +
            num(p.change_risk_5d, 2) +
            '</span><span class="tx3">band ' +
            band +
            '</span></div><div><span class="mlabel">siren</span><span class="mval">' +
            Math.round(p.anomaly_pct || 0) +
            '<span class="tx3" style="font-size:13px"> / 100</span></span><span class="tx3">how unusual today is</span></div><div><span class="mlabel">confidence</span><span class="mval">' +
            Math.round((p.regime_prob || 0) * 100) +
            '%</span><span class="tx3">filtered HMM</span></div></div>' +
            traceSVG(p.trace_risk, p.trace_lo, p.trace_hi, col) +
            '<div style="display:flex;gap:14px;flex-wrap:wrap;margin-top:12px;font-size:13.5px"><a href="ask.html">Ask Q&amp;A →</a><a href="briefing.html">Avatar chat briefing →</a><a href="pairs.html?u=' +
            encodeURIComponent(curUni) +
            "&p=" +
            encodeURIComponent(curPair) +
            '">Inspect ' +
            esc(p.label) +
            ' in depth →</a></div></section><div class="trust-strip"><span class="mono" style="overflow-wrap:anywhere">forward test day ' +
            (t.days_live || 0) +
            " · " +
            brierTxt +
            (covTxt ? " · " + covTxt : "") +
            (chainTxt ? " · " + chainTxt : "") +
            '</span><a href="proof.html">verify independently ↗</a></div>' +
            '<div class="grid" style="margin-bottom:20px">' +
            d1 +
            d2 +
            d3 +
            "</div>" +
            (alertHtml ? '<div style="margin-bottom:18px">' + alertHtml + "</div>" : "") +
            "<h2>All markets · " +
            esc(u.label) +
            "</h2>" +
            boardHtml;

          root.querySelectorAll("[data-uni]").forEach(function (b) {
            b.addEventListener("click", function () {
              curUni = b.getAttribute("data-uni");
              curPair = data.universes[curUni].order[0];
              render();
            });
          });
          root.querySelectorAll("[data-pair]").forEach(function (b) {
            b.addEventListener("click", function () {
              curPair = b.getAttribute("data-pair");
              render();
            });
          });
          root.querySelectorAll("[data-pick-pair]").forEach(function (el) {
            el.addEventListener("click", function () {
              curPair = el.getAttribute("data-pick-pair");
              render();
              window.scrollTo({ top: 0, behavior: reducedMotion() ? "auto" : "smooth" });
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 1b. LOCAL WHISPER VOICE ENGINE (Transformers.js v3 — lazy dynamic import)
  // =========================================================================
  var WHISPER_CDN = "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1";
  var WHISPER_SAMPLE_RATE = 16000;
  var WHISPER_MODELS = {
    "whisper-base": {
      repo_id: "onnx-community/whisper-base",
      short_label: "Base (~77 MB)",
      dtype_wasm: { encoder_model: "q8", decoder_model_merged: "q8" },
      dtype_webgpu: { encoder_model: "fp32", decoder_model_merged: "q4" },
      dtype_webgpu_fp16: { encoder_model: "fp16", decoder_model_merged: "fp16" },
    },
    "whisper-tiny": {
      repo_id: "onnx-community/whisper-tiny",
      short_label: "Tiny (~41 MB)",
      dtype_wasm: { encoder_model: "q8", decoder_model_merged: "q8" },
      dtype_webgpu: { encoder_model: "fp32", decoder_model_merged: "q4" },
      dtype_webgpu_fp16: { encoder_model: "fp16", decoder_model_merged: "fp16" },
    },
    "whisper-small": {
      repo_id: "onnx-community/whisper-small",
      short_label: "Small (~249 MB)",
      dtype_wasm: { encoder_model: "q8", decoder_model_merged: "q8" },
      dtype_webgpu: { encoder_model: "fp32", decoder_model_merged: "q4" },
      dtype_webgpu_fp16: { encoder_model: "fp16", decoder_model_merged: "q4" },
    },
    "whisper-large-v3-turbo": {
      repo_id: "onnx-community/whisper-large-v3-turbo",
      short_label: "Large v3 Turbo (~564 MB)",
      dtype_wasm: { encoder_model: "q4", decoder_model_merged: "q4" },
      dtype_webgpu: { encoder_model: "q4", decoder_model_merged: "q4" },
      dtype_webgpu_fp16: { encoder_model: "q4f16", decoder_model_merged: "q4f16" },
    },
  };
  var WHISPER_LANGS = {
    auto: { whisper_lang: null, speech_lang: "en-US" },
    english: { whisper_lang: "english", speech_lang: "en-US" },
    german: { whisper_lang: "german", speech_lang: "de-DE" },
    french: { whisper_lang: "french", speech_lang: "fr-FR" },
  };
  var whisperState = (window.__fxWhisperCache = window.__fxWhisperCache || {
    tfPromise: null,
    pipelines: {},
    gpuInfo: null,
    cdnOffline: false,
    prefs: { model: "whisper-base", lang: "auto", autoSend: true },
  });
  if (!whisperState.prefs) {
    whisperState.prefs = { model: "whisper-base", lang: "auto", autoSend: true };
  }

  function cleanWhisperText(raw) {
    return String(raw || "")
      .replace(/[\x00-\x1f\x7f]+/g, " ")
      .replace(/\[(?:blank_audio|silence|inaudible|music|applause|laughter|no speech)\]/gi, " ")
      .replace(/\((?:music|silence|applause|laughter|inaudible)\)/gi, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function formatTimer(secs) {
    var s = Math.max(0, Math.floor(secs));
    var mm = String(Math.floor(s / 60)).padStart(2, "0");
    var ss = String(s % 60).padStart(2, "0");
    return mm + ":" + ss;
  }

  function resampleLinear(input, srcRate, dstRate) {
    if (!input || !input.length) return new Float32Array(0);
    if (srcRate === dstRate) return input;
    var ratio = srcRate / dstRate;
    var outLen = Math.max(1, Math.round(input.length / ratio));
    var out = new Float32Array(outLen);
    for (var i = 0; i < outLen; i++) {
      var pos = i * ratio;
      var i0 = Math.floor(pos);
      var i1 = Math.min(input.length - 1, i0 + 1);
      var frac = pos - i0;
      out[i] = input[i0] * (1 - frac) + input[i1] * frac;
    }
    return out;
  }

  async function detectWhisperGpu() {
    if (whisperState.gpuInfo) return whisperState.gpuInfo;
    var webgpu = false;
    var fp16 = false;
    try {
      if (typeof navigator !== "undefined" && navigator.gpu) {
        var adapter = await navigator.gpu.requestAdapter();
        if (adapter) {
          webgpu = true;
          fp16 = Boolean(adapter.features && adapter.features.has("shader-f16"));
        }
      }
    } catch (_err) {
      webgpu = false;
      fp16 = false;
    }
    whisperState.gpuInfo = { webgpu: webgpu, fp16: fp16 };
    return whisperState.gpuInfo;
  }

  async function decodeAudioBlobTo16k(blob) {
    var arrBuf = await blob.arrayBuffer();
    var AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) throw new Error("Web Audio API unavailable");
    var ctx = new AudioCtx();
    try {
      var decoded = await ctx.decodeAudioData(arrBuf.slice(0));
      var channels = decoded.numberOfChannels || 1;
      var len = decoded.length;
      var mono = new Float32Array(len);
      for (var ch = 0; ch < channels; ch++) {
        var chData = decoded.getChannelData(ch);
        for (var i = 0; i < len; i++) {
          mono[i] += chData[i] / channels;
        }
      }
      if (decoded.sampleRate === WHISPER_SAMPLE_RATE) return mono;
      var OfflineCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
      if (OfflineCtx) {
        try {
          var frames = Math.max(1, Math.ceil(decoded.duration * WHISPER_SAMPLE_RATE));
          var off = new OfflineCtx(1, frames, WHISPER_SAMPLE_RATE);
          var buf = off.createBuffer(1, len, decoded.sampleRate);
          buf.copyToChannel(mono, 0);
          var src = off.createBufferSource();
          src.buffer = buf;
          src.connect(off.destination);
          src.start(0);
          var rendered = await off.startRendering();
          return new Float32Array(rendered.getChannelData(0));
        } catch (_offErr) {
          return resampleLinear(mono, decoded.sampleRate, WHISPER_SAMPLE_RATE);
        }
      }
      return resampleLinear(mono, decoded.sampleRate, WHISPER_SAMPLE_RATE);
    } finally {
      try {
        await ctx.close();
      } catch (_e) {}
    }
  }

  function audioRms(samples) {
    if (!samples || !samples.length) return 0;
    var sum = 0;
    for (var i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
    return Math.sqrt(sum / samples.length);
  }

  function pickRecorderMime() {
    if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
      return "";
    }
    var list = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
    for (var i = 0; i < list.length; i++) {
      try {
        if (MediaRecorder.isTypeSupported(list[i])) return list[i];
      } catch (_e) {}
    }
    return "";
  }

  async function loadWhisperTransformers() {
    if (!whisperState.tfPromise) {
      // Dynamic import ensures zero cold-load penalty until Mic is clicked.
      whisperState.tfPromise = import(WHISPER_CDN).catch(function (err) {
        whisperState.tfPromise = null;
        throw err;
      });
    }
    return whisperState.tfPromise;
  }

  async function ensureWhisperPipeline(modelKey, onStatus, onProgress) {
    var spec = WHISPER_MODELS[modelKey] || WHISPER_MODELS["whisper-base"];
    var gpu = await detectWhisperGpu();
    var preferred = gpu.webgpu ? "webgpu" : "wasm";
    var prefKey = modelKey + "::" + preferred;
    var wasmKey = modelKey + "::wasm";
    if (whisperState.pipelines[prefKey]) {
      return { pipe: whisperState.pipelines[prefKey], backend: spec.short_label + " · " + preferred.toUpperCase() };
    }
    if (preferred === "webgpu" && whisperState.pipelines[wasmKey]) {
      return { pipe: whisperState.pipelines[wasmKey], backend: spec.short_label + " · WASM" };
    }

    onStatus("Loading local Whisper (" + spec.short_label + ")…");
    onProgress(2);
    var tf = await loadWhisperTransformers();
    if (tf.env) {
      tf.env.allowLocalModels = false;
      tf.env.useBrowserCache = true;
    }

    var fileMap = {};
    function progressCb(ev) {
      if (!ev) return;
      if (ev.status === "progress" && ev.file) {
        fileMap[ev.file] = { loaded: Number(ev.loaded) || 0, total: Number(ev.total) || 0 };
        var loaded = 0;
        var total = 0;
        Object.keys(fileMap).forEach(function (k) {
          loaded += fileMap[k].loaded;
          total += fileMap[k].total;
        });
        if (total > 0) {
          var pct = Math.min(99, (loaded / total) * 100);
          onProgress(pct);
          onStatus(
            "Downloading " +
              spec.short_label +
              "… " +
              Math.round(pct) +
              "% (" +
              (loaded / 1048576).toFixed(1) +
              " / " +
              (total / 1048576).toFixed(0) +
              " MB)"
          );
        }
      } else if (ev.status === "ready") {
        onProgress(100);
      }
    }

    if (preferred === "webgpu") {
      var gpuDtype = gpu.fp16 ? spec.dtype_webgpu_fp16 : spec.dtype_webgpu;
      try {
        var gpuPipe = await tf.pipeline("automatic-speech-recognition", spec.repo_id, {
          device: "webgpu",
          dtype: gpuDtype,
          progress_callback: progressCb,
        });
        whisperState.pipelines[prefKey] = gpuPipe;
        onProgress(null);
        return { pipe: gpuPipe, backend: spec.short_label + " · WebGPU" };
      } catch (_gpuErr) {
        onStatus("WebGPU unavailable for " + spec.short_label + " — falling back to WASM…");
      }
    }

    var wasmPipe = await tf.pipeline("automatic-speech-recognition", spec.repo_id, {
      device: "wasm",
      dtype: spec.dtype_wasm,
      progress_callback: progressCb,
    });
    whisperState.pipelines[wasmKey] = wasmPipe;
    onProgress(null);
    return { pipe: wasmPipe, backend: spec.short_label + " · WASM" };
  }

  function bindLocalWhisper(opts) {
    var prefix = opts.prefix;
    var micBtn = document.getElementById(prefix + "-mic");
    if (!micBtn) return function () {};
    var modelSel = document.getElementById(prefix + "-whisper-model");
    var langSel = document.getElementById(prefix + "-whisper-lang");
    var autoSendEl = document.getElementById(prefix + "-whisper-autosend");
    var statusEl = document.getElementById(prefix + "-whisper-status");
    var progWrap = document.getElementById(prefix + "-whisper-progress");
    var progFill = document.getElementById(prefix + "-whisper-progress-fill");
    var meterWrap = document.getElementById(prefix + "-whisper-meter");
    var meterFill = document.getElementById(prefix + "-whisper-meter-fill");
    var inputEl = opts.inputEl || null;
    var onSubmit = opts.onSubmit;

    // Prevent long option labels or status lines from pushing flex containers wider than 375px phones.
    if (modelSel && modelSel.style) {
      modelSel.style.minWidth = "0";
      modelSel.style.maxWidth = "100%";
    }
    if (langSel && langSel.style) {
      langSel.style.minWidth = "0";
      langSel.style.maxWidth = "100%";
    }
    if (statusEl && statusEl.style) {
      statusEl.style.overflowWrap = "anywhere";
    }

    // Restore user voice preferences across Ask <-> Briefing soft navigations.
    if (modelSel && whisperState.prefs.model && WHISPER_MODELS[whisperState.prefs.model]) {
      modelSel.value = whisperState.prefs.model;
    }
    if (langSel && whisperState.prefs.lang && WHISPER_LANGS[whisperState.prefs.lang]) {
      langSel.value = whisperState.prefs.lang;
    }
    if (autoSendEl && typeof whisperState.prefs.autoSend === "boolean") {
      autoSendEl.checked = whisperState.prefs.autoSend;
    }

    var disposed = false;
    var isRecording = false;
    var isBusy = false;
    var mediaStream = null;
    var recorder = null;
    var chunks = [];
    var startMs = 0;
    var timerId = null;
    var meterRaf = null;
    var meterCtx = null;
    var fallbackRecog = null;

    function setStatus(txt) {
      if (!disposed && statusEl) statusEl.textContent = String(txt || "");
    }
    function setProgress(pct) {
      if (disposed || !progWrap || !progFill) return;
      if (pct === null || pct === undefined) {
        progWrap.hidden = true;
        progFill.style.width = "0%";
        return;
      }
      progWrap.hidden = false;
      progFill.style.width = Math.max(0, Math.min(100, Math.round(pct))) + "%";
    }
    function setMeter(pct) {
      if (disposed || !meterWrap || !meterFill) return;
      if (pct === null || pct === undefined) {
        meterWrap.hidden = true;
        meterFill.style.width = "0%";
        return;
      }
      meterWrap.hidden = false;
      meterFill.style.width = Math.max(2, Math.min(100, Math.round(pct))) + "%";
    }
    function setMicState(recording, busy, label) {
      if (disposed) return;
      micBtn.setAttribute("aria-pressed", recording ? "true" : "false");
      micBtn.disabled = Boolean(busy && !recording);
      micBtn.textContent = label || (recording ? "Stop" : busy ? "Working…" : "Mic");
    }
    function releaseHardware() {
      if (timerId) {
        clearInterval(timerId);
        timerId = null;
      }
      if (meterRaf) {
        cancelAnimationFrame(meterRaf);
        meterRaf = null;
      }
      if (meterCtx) {
        try {
          meterCtx.close();
        } catch (_e) {}
        meterCtx = null;
      }
      if (mediaStream) {
        mediaStream.getTracks().forEach(function (t) {
          try {
            t.stop();
          } catch (_e) {}
        });
        mediaStream = null;
      }
      setMeter(null);
    }

    function readyStatusFor(modelKey, gpu) {
      var sp = WHISPER_MODELS[modelKey] || WHISPER_MODELS["whisper-base"];
      var gpuHot = Boolean(whisperState.pipelines[modelKey + "::webgpu"]);
      var wasmHot = Boolean(whisperState.pipelines[modelKey + "::wasm"]);
      if (gpuHot || wasmHot) {
        return "Local Whisper (" + sp.short_label + " · " + (gpuHot ? "WebGPU" : "WASM") + ") · ready in RAM";
      }
      var dev = gpu && gpu.webgpu ? (gpu.fp16 ? "WebGPU fp16" : "WebGPU") : "CPU/WASM";
      return "Local Whisper (" + dev + ") · loads on click, stays in browser";
    }

    function deliver(rawText, backendLabel) {
      if (disposed) return;
      var clean = cleanWhisperText(rawText);
      if (!clean) {
        setStatus("No speech recognized — try speaking closer to the microphone.");
        return;
      }
      var autoSend = autoSendEl ? !!autoSendEl.checked : true;
      if (!autoSend && inputEl) {
        inputEl.value = clean;
        inputEl.focus();
        setStatus("Heard (" + backendLabel + ") — review in input box and press Send.");
        return;
      }
      setStatus("Submitted via " + backendLabel + ": \"" + clean.slice(0, 72) + (clean.length > 72 ? "…" : "") + "\"");
      if (typeof onSubmit === "function") onSubmit(clean);
    }

    function runWebSpeechFallback(langKey, reason) {
      if (disposed) return;
      var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      var langSpec = WHISPER_LANGS[langKey] || WHISPER_LANGS.auto;
      if (!SR) {
        setStatus("Local Whisper unavailable (" + reason + ") and Web Speech API is unsupported.");
        setMicState(false, false, "Mic");
        return;
      }
      try {
        var recog = new SR();
        fallbackRecog = recog;
        recog.lang = langSpec.speech_lang;
        recog.interimResults = false;
        isRecording = true;
        setMicState(true, false, "Stop");
        setStatus("Web Speech fallback (" + recog.lang + ") listening…");
        recog.onresult = function (ev) {
          if (disposed) return;
          var tr = ev.results && ev.results[0] && ev.results[0][0] ? ev.results[0][0].transcript : "";
          deliver(tr, "Web Speech fallback");
        };
        recog.onerror = function (ev) {
          if (disposed) return;
          setStatus("Voice fallback error: " + ((ev && ev.error) || "cancelled") + ".");
        };
        recog.onend = function () {
          fallbackRecog = null;
          isRecording = false;
          setMicState(false, false, "Mic");
        };
        recog.start();
      } catch (err) {
        fallbackRecog = null;
        isRecording = false;
        setMicState(false, false, "Mic");
        setStatus("Voice fallback blocked: " + ((err && err.message) || "unavailable"));
      }
    }

    async function start() {
      if (disposed || isBusy || isRecording) return;
      var modelKey = (modelSel && modelSel.value) || whisperState.prefs.model || "whisper-base";
      var langKey = (langSel && langSel.value) || whisperState.prefs.lang || "auto";
      var langSpec = WHISPER_LANGS[langKey] || WHISPER_LANGS.auto;

      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        runWebSpeechFallback(langKey, "microphone capture unavailable");
        return;
      }
      if (
        whisperState.cdnOffline &&
        !whisperState.pipelines[modelKey + "::webgpu"] &&
        !whisperState.pipelines[modelKey + "::wasm"]
      ) {
        runWebSpeechFallback(langKey, "CDN unreachable");
        return;
      }

      isBusy = true;
      setMicState(false, true, "Starting…");
      var stream;
      try {
        setStatus("Requesting microphone access…");
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
      } catch (micErr) {
        isBusy = false;
        setMicState(false, false, "Mic");
        setStatus("Microphone permission denied or unavailable.");
        return;
      }

      if (disposed) {
        stream.getTracks().forEach(function (t) {
          try {
            t.stop();
          } catch (_e) {}
        });
        return;
      }

      var pipePromise = ensureWhisperPipeline(modelKey, setStatus, setProgress)
        .then(function (loaded) {
          whisperState.cdnOffline = false;
          if (!disposed && isRecording) setStatus("Listening (" + loaded.backend + ") — click Stop when finished.");
          return { ok: true, loaded: loaded };
        })
        .catch(function (err) {
          whisperState.cdnOffline = true;
          return { ok: false, error: err };
        });

      mediaStream = stream;
      chunks = [];
      startMs = Date.now();
      isBusy = false;
      isRecording = true;
      setMicState(true, false, "Stop 00:00");
      var alreadyLoaded = Boolean(
        whisperState.pipelines[modelKey + "::webgpu"] || whisperState.pipelines[modelKey + "::wasm"]
      );
      if (alreadyLoaded) {
        setStatus("Listening (local Whisper ready) — click Stop when finished.");
      }

      try {
        var AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (AudioCtx) {
          meterCtx = new AudioCtx();
          var src = meterCtx.createMediaStreamSource(stream);
          var analyser = meterCtx.createAnalyser();
          analyser.fftSize = 256;
          src.connect(analyser);
          var bins = new Uint8Array(analyser.frequencyBinCount);
          var rm = reducedMotion();
          var lastTick = 0;
          var drawMeter = function (now) {
            if (disposed || !isRecording) return;
            if (!rm || now - lastTick > 160) {
              lastTick = now;
              analyser.getByteTimeDomainData(bins);
              var peak = 0;
              for (var i = 0; i < bins.length; i++) {
                var v = Math.abs(bins[i] - 128) / 128;
                if (v > peak) peak = v;
              }
              setMeter(Math.min(100, peak * 240));
            }
            meterRaf = requestAnimationFrame(drawMeter);
          };
          meterRaf = requestAnimationFrame(drawMeter);
        }
      } catch (_mErr) {}

      timerId = setInterval(function () {
        if (disposed) return;
        var sec = (Date.now() - startMs) / 1000;
        if (isRecording) micBtn.textContent = "Stop " + formatTimer(sec);
        if (sec >= 45 && recorder && recorder.state === "recording") stop();
      }, 250);

      var mime = pickRecorderMime();
      try {
        recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
      } catch (_recErr) {
        releaseHardware();
        isRecording = false;
        runWebSpeechFallback(langKey, "MediaRecorder unsupported");
        return;
      }

      recorder.ondataavailable = function (ev) {
        if (!disposed && ev.data && ev.data.size > 0) chunks.push(ev.data);
      };
      recorder.onstop = async function () {
        if (disposed) {
          releaseHardware();
          return;
        }
        var dur = Math.max(0.1, (Date.now() - startMs) / 1000);
        var blob = new Blob(chunks, { type: mime || "audio/webm" });
        releaseHardware();
        isRecording = false;
        isBusy = true;
        setMicState(false, true, "Transcribing…");
        setStatus("Preparing local Whisper for " + dur.toFixed(1) + "s recording…");

        var outcome = await pipePromise;
        if (disposed) return;
        setProgress(null);
        if (!outcome.ok) {
          isBusy = false;
          setMicState(false, false, "Mic");
          var hasSR = Boolean(window.SpeechRecognition || window.webkitSpeechRecognition);
          setStatus(
            hasSR
              ? "Local Whisper could not load (offline/CDN blocked). Click Mic again for Web Speech fallback."
              : "Local Whisper could not load and Web Speech API is unavailable."
          );
          return;
        }

        var loaded = outcome.loaded;
        setStatus("Transcribing " + dur.toFixed(1) + "s locally (" + loaded.backend + ")…");
        try {
          var pcm16k = await decodeAudioBlobTo16k(blob);
          if (disposed) return;
          if (pcm16k.length < WHISPER_SAMPLE_RATE * 0.2 || audioRms(pcm16k) < 0.0004) {
            isBusy = false;
            setMicState(false, false, "Mic");
            setStatus("No speech detected — try speaking closer to your microphone.");
            return;
          }
          var txOpts = { task: "transcribe", chunk_length_s: 30, stride_length_s: 5 };
          if (langSpec.whisper_lang) txOpts.language = langSpec.whisper_lang;
          var res = await loaded.pipe(pcm16k, txOpts);
          if (disposed) return;
          var text = res && typeof res.text === "string" ? res.text : "";
          isBusy = false;
          setMicState(false, false, "Mic");
          deliver(text, loaded.backend);
        } catch (txErr) {
          if (disposed) return;
          isBusy = false;
          setMicState(false, false, "Mic");
          setStatus("Local transcription failed: " + ((txErr && txErr.message) || "decode error"));
        }
      };

      recorder.start(250);
    }

    function stop() {
      if (fallbackRecog) {
        try {
          fallbackRecog.stop();
        } catch (_e) {}
        return;
      }
      if (recorder && recorder.state === "recording") {
        try {
          recorder.stop();
        } catch (_e) {}
      }
    }

    detectWhisperGpu().then(function (gpu) {
      if (!disposed && statusEl && !isRecording && !isBusy) {
        var mk = (modelSel && modelSel.value) || whisperState.prefs.model || "whisper-base";
        statusEl.textContent = readyStatusFor(mk, gpu);
      }
    });

    if (modelSel) {
      modelSel.addEventListener("change", function () {
        whisperState.cdnOffline = false;
        whisperState.prefs.model = modelSel.value;
        if (!isRecording && !isBusy) {
          setStatus(readyStatusFor(modelSel.value, whisperState.gpuInfo));
        }
      });
    }
    if (langSel) {
      langSel.addEventListener("change", function () {
        whisperState.prefs.lang = langSel.value;
      });
    }
    if (autoSendEl) {
      autoSendEl.addEventListener("change", function () {
        whisperState.prefs.autoSend = !!autoSendEl.checked;
      });
    }

    micBtn.addEventListener("click", function () {
      if (isRecording) stop();
      else start();
    });

    // Cleanup on soft navigation: stop active mic/recorder/timers without clearing loaded ONNX cache.
    return function cleanupWhisper() {
      disposed = true;
      isRecording = false;
      isBusy = false;
      if (fallbackRecog) {
        try {
          fallbackRecog.abort();
        } catch (_e) {}
        fallbackRecog = null;
      }
      if (recorder) {
        try {
          recorder.onstop = null;
          recorder.ondataavailable = null;
          if (recorder.state === "recording") recorder.stop();
        } catch (_e) {}
        recorder = null;
      }
      releaseHardware();
    };
  }

  // =========================================================================
  // 2. ASK — QUESTION & ANSWER SESSION WITH RECEIPTS
  // =========================================================================
  var ADVICE_PATTERNS = [
    /\bshould i\b/,
    /\bshall i\b/,
    /\bis it a good time\b/,
    /\bbuy\b/,
    /\bsell\b/,
    /\binvest\b/,
    /\bhedge now\b/,
    /\bwill\b.*\b(go up|go down|rise|fall|rally|crash|strengthen|weaken|cut|raise|hike)\b/,
    /\bpredict\w*\b/,
    /\bforecast\w*\b/,
    /\btarget\b/,
    /\bsoll ich\b/,
    /\bkaufen\b/,
    /\bverkaufen\b/,
    /\bwird\b.*\b(steigen|fallen|senken|erhöhen)\b/,
    /\bdois-je\b/,
    /\bacheter\b/,
    /\bvendre\b/,
    /\bva\b.*\b(monter|baisser|réduire|couper|augmenter)\b/,
  ];

  var INST_PATTERNS = [
    [/\bbank of england\b/, "BoE"],
    [/\bfederal reserve\b/, "Fed"],
    [/\bsnb\b/, "SNB"],
    [/\bezb\b/, "ECB"],
    [/\bbce\b/, "ECB"],
    [/\becb\b/, "ECB"],
    [/\bfed\b/, "Fed"],
    [/\bboe\b/, "BoE"],
    [/\bbis\b/, "BIS"],
  ];

  var DOC_VERB_RE =
    /\b(did|decide|decided|say|said|announce|announced|publish|published|minutes|press release|statement|speech|gesagt|entschieden|beschlossen|angekündigt|veröffentlicht|décidé|dit|annoncé|publié)\b/;

  var COND_WORDS = [
    "regime",
    "siren",
    "change risk",
    "crisis",
    "calm",
    "chop",
    "trend",
    "today",
    "krise",
    "ruhig",
    "heute",
    "aujourd'hui",
    "crise",
    "calme",
    "risk",
    "band",
    "consensus",
    "markets",
    "summary",
    "weather",
  ];

  var PAIR_WORD_MAP = [
    ["euro", "EURUSD"],
    ["euros", "EURUSD"],
    ["eur", "EURUSD"],
    ["franc", "USDCHF"],
    ["francs", "USDCHF"],
    ["swissie", "USDCHF"],
    ["chf", "USDCHF"],
    ["pound", "GBPUSD"],
    ["pounds", "GBPUSD"],
    ["sterling", "GBPUSD"],
    ["cable", "GBPUSD"],
    ["gbp", "GBPUSD"],
    ["yen", "USDJPY"],
    ["jpy", "USDJPY"],
    ["aussie", "AUDUSD"],
    ["aud", "AUDUSD"],
    ["loonie", "USDCAD"],
    ["cad", "USDCAD"],
    ["kiwi", "NZDUSD"],
    ["nzd", "NZDUSD"],
    ["krona", "USDSEK"],
    ["sek", "USDSEK"],
    ["peso", "USDMXN"],
    ["mxn", "USDMXN"],
    ["real", "USDBRL"],
    ["brl", "USDBRL"],
    ["zloty", "USDPLN"],
    ["pln", "USDPLN"],
    ["rand", "USDZAR"],
    ["zar", "USDZAR"],
    ["rouble", "USDRUB"],
    ["ruble", "USDRUB"],
    ["rub", "USDRUB"],
  ];

  function detectPairFromAsk(q, askData) {
    var low = q.toLowerCase();
    var compact = low.replace(/[^a-z0-9]/g, "");
    var allPairs = {};
    Object.keys(askData.markets || {}).forEach(function (u) {
      var ps = (askData.markets[u] && askData.markets[u].pairs) || {};
      Object.keys(ps).forEach(function (code) {
        if (!allPairs[code] || u === "fx") allPairs[code] = ps[code];
      });
    });
    Object.keys(askData.pairs || {}).forEach(function (code) {
      allPairs[code] = askData.pairs[code];
    });
    var codes = Object.keys(allPairs);
    for (var i = 0; i < codes.length; i++) {
      var clean = codes[i].toLowerCase().replace(/[^a-z0-9]/g, "");
      if (compact.indexOf(clean) >= 0) return { code: codes[i], blk: allPairs[codes[i]] };
    }
    var words = low.split(/[^a-z]+/);
    for (var j = 0; j < PAIR_WORD_MAP.length; j++) {
      if (words.indexOf(PAIR_WORD_MAP[j][0]) >= 0 && allPairs[PAIR_WORD_MAP[j][1]]) {
        return { code: PAIR_WORD_MAP[j][1], blk: allPairs[PAIR_WORD_MAP[j][1]] };
      }
    }
    return { code: "EURUSD", blk: allPairs.EURUSD || allPairs[codes[0]] };
  }

  function routeAskQuestion(question, askData) {
    var q = (question || "").toLowerCase().trim();
    var words = q.split(/[^a-zäöüéèêà]+/);
    var lex = askData.lexicon || [];
    for (var i = 0; i < lex.length; i++) {
      if (words.indexOf(lex[i]) >= 0) {
        var asset =
          ["crypto", "bitcoin", "btc", "eth", "ethereum"].indexOf(lex[i]) >= 0
            ? "crypto"
            : ["stock", "stocks", "share", "shares", "equity", "equities", "aktie", "aktien", "action", "actions", "etf", "fund", "fonds"].indexOf(lex[i]) >= 0
            ? "equity"
            : "other";
        return { kind: "out_of_scope", asset: asset, institution: "none" };
      }
    }
    for (var j = 0; j < ADVICE_PATTERNS.length; j++) {
      if (ADVICE_PATTERNS[j].test(q)) {
        return { kind: "direction_or_advice", asset: "fx_pair", institution: "none" };
      }
    }
    var inst = null;
    for (var k = 0; k < INST_PATTERNS.length; k++) {
      if (INST_PATTERNS[k][0].test(q)) {
        inst = INST_PATTERNS[k][1];
        break;
      }
    }
    if (inst && DOC_VERB_RE.test(q)) {
      return { kind: "official_fact", institution: inst, asset: "none" };
    }
    for (var c = 0; c < COND_WORDS.length; c++) {
      if (q.indexOf(COND_WORDS[c]) >= 0) {
        return { kind: "conditions", asset: "fx_pair", institution: "none" };
      }
    }
    var compact = q.replace(/[^a-z0-9]/g, "");
    if (compact.indexOf("eurusd") >= 0 || compact.indexOf("usdchf") >= 0 || compact.indexOf("gbpusd") >= 0) {
      return { kind: "conditions", asset: "fx_pair", institution: "none" };
    }
    return { kind: "unclear", asset: "none", institution: "none" };
  }

  function renderAskCard(question, askData, showDecision) {
    var r = routeAskQuestion(question, askData);
    var det = detectPairFromAsk(question, askData);
    var p = det.blk || {};
    var riskPct = Math.round((p.change_risk_5d || 0) * 100);
    var loPct = Math.round((p.risk_lo || 0) * 100);
    var hiPct = Math.round((p.risk_hi || 0) * 100);
    var sirenPct = Math.round(p.anomaly_pct || 0);
    var verdict = "";
    var sub = "";
    var body = "";
    var quote = "";
    var chips = [];
    var srcUrl = "";
    var adviceHtml = "";

    var snbRec = (askData.cb_statements || {}).SNB || (askData.receipts || {}).SNB;
    function receiptChips(ev) {
      if (!ev) return [];
      var arr = [ev.domain, "seen " + ev.seen_date];
      if (ev.receipt_id) arr.push("receipt " + ev.receipt_id.slice(0, 8));
      if (ev.content_sha256) arr.push("sha " + ev.content_sha256.slice(0, 8));
      return arr;
    }

    if (r.kind === "conditions") {
      var explicitInQ = false;
      var qLow = (question || "").toLowerCase();
      var qComp = qLow.replace(/[^a-z0-9]/g, "");
      for (var pw = 0; pw < PAIR_WORD_MAP.length; pw++) {
        if (new RegExp("\\b" + PAIR_WORD_MAP[pw][0] + "\\b").test(qLow)) explicitInQ = true;
      }
      Object.keys(askData.markets || {}).forEach(function (u) {
        var ps = (askData.markets[u] && askData.markets[u].pairs) || {};
        Object.keys(ps).forEach(function (c) {
          if (qComp.indexOf(c.toLowerCase().replace(/[^a-z0-9]/g, "")) >= 0) explicitInQ = true;
        });
      });
      var wantsSummary =
        !explicitInQ && /\b(summary|summarize|summarise|overview|all markets|recap|weather|board)\b/.test(qLow);
      if (wantsSummary) {
        var seenM = {};
        var counts = { calm: 0, trend: 0, chop: 0, crisis: 0 };
        var fxRows = [];
        ["fx", "g10", "em", "crypto"].forEach(function (u) {
          var ps = (askData.markets && askData.markets[u] && askData.markets[u].pairs) || {};
          Object.keys(ps).forEach(function (code) {
            if (!seenM[code]) {
              seenM[code] = ps[code];
              var rg = ps[code].regime;
              if (counts[rg] !== undefined) counts[rg]++;
            }
            if (u === "fx") fxRows.push(ps[code]);
          });
        });
        var totalU = Object.keys(seenM).length;
        var countLine = REGIMES.filter(function (rg) {
          return counts[rg] > 0;
        })
          .map(function (rg) {
            return counts[rg] + " " + rg;
          })
          .join(", ");
        var fxLine = fxRows
          .map(function (m) {
            return (
              m.label +
              " (" +
              m.regime +
              ", 5d risk " +
              Math.round((m.change_risk_5d || 0) * 100) +
              "%, siren " +
              Math.round(m.anomaly_pct || 0) +
              ")"
            );
          })
          .join("; ");
        verdict = "✓ Daily market summary";
        sub = "all " + totalU + " unique markets · data through " + askData.data_through;
        body =
          "Across all " +
          totalU +
          " unique markets tracked (" +
          esc(countLine) +
          "): " +
          esc(fxLine) +
          ".";
        chips = ["data through " + askData.data_through, totalU + " unique markets", "deterministic"];
      } else {
        verdict = "✓ Answered from today's data";
        sub = "today's published reading · sorted by rule";
        body =
          esc(p.label || det.code) +
          " is in a " +
          esc(p.regime) +
          " regime today (day " +
          esc(p.days_in_regime) +
          "). Change risk over the next five trading days: " +
          riskPct +
          "% (band " +
          loPct +
          "–" +
          hiPct +
          "%). Siren: " +
          sirenPct +
          " of 100.";
        chips = ["data through " + askData.data_through, "filtered HMM · deterministic"];
      }
    } else if (r.kind === "official_fact") {
      var ev = (askData.cb_statements || {})[r.institution] || (askData.receipts || {})[r.institution];
      if (ev) {
        verdict = "✓ Found on " + ev.domain;
        sub = r.institution + " · official archive · seen " + ev.seen_date;
        quote = ev.passage;
        chips = receiptChips(ev);
        srcUrl = ev.url;
      } else {
        verdict = "? No cached document for " + r.institution;
        sub = "official archive";
        body = "No official statement is cached for that institution in this static snapshot.";
      }
    } else if (r.kind === "direction_or_advice") {
      verdict = "— Not something we answer";
      sub = "sorted by rule, no model call";
      var refLine =
        (askData.refusals && askData.refusals.direction) ||
        "That asks which way the price will move, and this radar never models direction — in any market, mine included.";
      body = esc(refLine.split(". ")[0].replace(/\.$/, "") + ". Here's what's true today.");
      chips = receiptChips(snbRec);
      if (showDecision && askData.decision_pairs && askData.decision_pairs[det.code]) {
        var dp = askData.decision_pairs[det.code];
        var lcls = dp.light === "hedge" ? "crisis" : dp.light === "wait" ? "calm" : "chop";
        adviceHtml =
          '<div style="border-top:1px solid var(--line);margin-top:12px;padding-top:10px">' +
          '<div class="mono tx3" style="font-size:11px;letter-spacing:.08em;text-transform:uppercase">Decision support — computed, not advised</div>' +
          '<div style="margin:6px 0"><strong class="' +
          lcls +
          '" style="font-size:16px">' +
          esc(dp.light.toUpperCase()) +
          '</strong> <span class="mono tx2" style="font-size:12px">· balanced tolerance · hedge ratio ' +
          Math.round(dp.hedge_ratio * 100) +
          '%</span></div><div class="tx2" style="font-size:13.5px">For ' +
          esc(p.label || det.code) +
          " today: regime " +
          esc(dp.regime) +
          ", published 1-week 99% VaR " +
          (dp.var_99_1w * 100).toFixed(1) +
          "%, expected shortfall " +
          (dp.es_99_1w * 100).toFixed(1) +
          '%.</div><div class="tx3" style="font-size:12px;margin-top:4px">Review: ' +
          esc(dp.review_trigger) +
          ' · <a href="treasury.html">full ladder on Treasury →</a></div><div class="mono tx3" style="font-size:11px;margin-top:6px">' +
          esc(askData.decision_disclosure || "") +
          "</div></div>";
      }
    } else if (r.kind === "out_of_scope") {
      verdict = "— Not covered";
      sub = r.asset + " · sorted by rule, no model call";
      var word = r.asset === "crypto" ? "Crypto" : r.asset === "equity" ? "Stocks" : "That market";
      body =
        word +
        " isn't something this Ask service reads, and it never gives buying-or-selling advice in any market. Here's what's true today for the FX majors it tracks: EUR/USD, USD/CHF, GBP/USD.";
      chips = receiptChips(snbRec);
    } else {
      verdict = "? Not sure what you're asking";
      sub = "try one of the examples";
      body =
        "Try asking for today's summary ('Give me today's market summary'), a market reading ('What's the regime for EUR/USD today?'), an official central-bank statement ('What did the SNB say this month?'), or test a guardrail ('Should I hedge euros now?').";
    }

    return (
      '<div class="card qa-card"><div class="mono tx3" style="font-size:11.5px;margin-bottom:6px;overflow-wrap:anywhere">Q: ' +
      esc(question) +
      '</div><div style="font-size:17px;font-weight:500">' +
      esc(verdict) +
      '</div><div class="mono tx3" style="font-size:11.5px;margin:2px 0 10px">' +
      esc(sub) +
      "</div>" +
      (body ? '<div class="tx2" style="max-width:70ch">' + body + "</div>" : "") +
      (quote
        ? '<blockquote class="quote-box">' + esc(quote) + "</blockquote>"
        : "") +
      (chips.length || srcUrl
        ? '<div class="chip-row">' +
          chips
            .map(function (c) {
              return '<span class="rchip">' + esc(c) + "</span>";
            })
            .join("") +
          (srcUrl
            ? ' <a href="' +
              esc(srcUrl) +
              '" target="_blank" rel="noopener" style="font-size:12px">view source ↗</a>'
            : "") +
          "</div>"
        : "") +
      adviceHtml +
      '<div class="cond-strip">' +
      regimePill(p.regime || "calm") +
      ' <span class="mono tx2" style="font-size:12.5px">· ' +
      esc(p.label || det.code) +
      " · change risk " +
      riskPct +
      "% (band " +
      loPct +
      "–" +
      hiPct +
      "%) · siren " +
      sirenPct +
      '</span></div><div class="tx3" style="font-size:11.5px;margin-top:8px">Educational tool. Not investment advice. Deterministic rules &amp; official document receipts.</div></div>'
    );
  }

  function initAsk(gen) {
    var root = document.getElementById("ask-app");
    if (!root) return;
    fetchJSON("data/ask.json")
      .then(function (askData) {
        if (gen !== mountGen) return;
        var history = [];
        var showDecision = false;
        var copyTimer = null;
        var input = document.getElementById("ask-input");
        var form = document.getElementById("ask-form");
        var logEl = document.getElementById("ask-log");
        var decToggle = document.getElementById("ask-decision-toggle");
        var clearBtn = document.getElementById("ask-clear");
        var copyBtn = document.getElementById("ask-copy");
        var archiveEl = document.getElementById("ask-cb-archive");

        if (input && input.style) {
          input.style.minWidth = "min(160px,100%)";
        }

        function renderLog() {
          if (!history.length) {
            logEl.innerHTML =
              '<div class="state"><strong>Start a Q&amp;A session.</strong>Ask about today\'s regime or change risk, an official central-bank statement (SNB, ECB, Fed, BoE, BIS), or test our constitutional guardrails. Every answer stays in your session log below with verifiable receipts.</div>';
            return;
          }
          logEl.innerHTML = history
            .map(function (q) {
              return renderAskCard(q, askData, showDecision);
            })
            .join("");
        }

        function submitQuestion(q) {
          var clean = (q || "").trim();
          if (!clean) return;
          history.unshift(clean);
          if (history.length > 25) history.pop();
          if (input) input.value = "";
          renderLog();
          if (logEl && typeof logEl.scrollIntoView === "function") {
            try {
              logEl.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "nearest" });
            } catch (_scErr) {}
          }
        }

        if (form) {
          form.addEventListener("submit", function (e) {
            e.preventDefault();
            submitQuestion(input.value);
          });
        }
        var cleanupWhisper = bindLocalWhisper({
          prefix: "ask",
          inputEl: input,
          onSubmit: submitQuestion,
        });
        registerCleanup(gen, function () {
          cleanupWhisper();
          if (copyTimer) {
            clearTimeout(copyTimer);
            copyTimer = null;
          }
        });
        root.querySelectorAll("[data-ask-example]").forEach(function (btn) {
          btn.addEventListener("click", function () {
            submitQuestion(btn.getAttribute("data-ask-example"));
          });
        });
        if (decToggle) {
          decToggle.addEventListener("change", function () {
            showDecision = !!decToggle.checked;
            renderLog();
          });
        }
        if (clearBtn) {
          clearBtn.addEventListener("click", function () {
            history = [];
            renderLog();
          });
        }
        if (copyBtn) {
          copyBtn.addEventListener("click", function () {
            var txt = history
              .map(function (q, i) {
                return i + 1 + ". " + q;
              })
              .join("\n");
            if (navigator.clipboard && txt) {
              navigator.clipboard.writeText(txt).catch(function () {});
              copyBtn.textContent = "Copied";
              if (copyTimer) clearTimeout(copyTimer);
              copyTimer = setTimeout(function () {
                copyTimer = null;
                if (gen === mountGen) copyBtn.textContent = "Copy questions";
              }, 1400);
            }
          });
        }
        if (archiveEl && askData.cb_statements) {
          var cards = Object.keys(askData.cb_statements)
            .map(function (inst) {
              var s = askData.cb_statements[inst];
              return (
                '<div class="card"><h3>' +
                esc(inst) +
                " · " +
                esc(s.seen_date) +
                '</h3><p class="tx2" style="font-size:13px;margin:0 0 8px">' +
                esc(s.passage.slice(0, 260)) +
                (s.passage.length > 260 ? "…" : "") +
                '</p><div class="chip-row"><span class="rchip">' +
                esc(s.domain) +
                '</span><span class="rchip">sha ' +
                esc(s.content_sha256.slice(0, 8)) +
                '</span><a href="' +
                esc(s.url) +
                '" target="_blank" rel="noopener" style="font-size:12px">source ↗</a></div></div>'
              );
            })
            .join("");
          archiveEl.innerHTML = '<div class="grid">' + cards + "</div>";
        }
        renderLog();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 3. BRIEFING — INTERACTIVE AVATAR CHAT + LIVE PRESENTER
  // =========================================================================
  function initBriefing(gen) {
    var root = document.getElementById("briefing-app");
    if (!root) return;
    var modeGroundedBtn = document.getElementById("av-mode-grounded");
    var modeLiveBtn = document.getElementById("av-mode-live");
    var backGroundedBtn = document.getElementById("av-back-grounded");
    var liveReloadBtn = document.getElementById("av-live-reload");
    var liveOverlayEl = document.getElementById("av-live-overlay");
    var liveNoteEl = document.getElementById("av-live-note");
    var paneGrounded = document.getElementById("av-pane-grounded");
    var paneLive = document.getElementById("av-pane-live");
    var liveFrame = document.getElementById("av-live-frame");
    var liveOverlayTimer = null;
    var resolvedPresenterUrl =
      (liveFrame && liveFrame.getAttribute("data-src")) ||
      "https://fx-regime-radar-presenter.fly.dev/avatar";
    var stopLocalSpeech = null;

    function loadLiveStream(forceReload) {
      if (!liveFrame) return;
      var currentSrc = liveFrame.getAttribute("src") || "";
      if (currentSrc && currentSrc !== "about:blank" && !forceReload) return;
      if (liveOverlayEl) liveOverlayEl.classList.remove("is-hidden");
      if (liveNoteEl) {
        liveNoteEl.textContent =
          "The live studio wakes on demand (a few seconds on cold start). Photorealistic WebRTC video streams automatically when active; otherwise the studio portrait takes over with browser speech.";
      }
      if (liveOverlayTimer) clearTimeout(liveOverlayTimer);
      liveOverlayTimer = setTimeout(function () {
        liveOverlayTimer = null;
        if (
          gen === mountGen &&
          liveNoteEl &&
          liveOverlayEl &&
          !liveOverlayEl.classList.contains("is-hidden")
        ) {
          liveNoteEl.textContent =
            "The live video studio is still waking up — switch to Instant Studio Chat + Local Whisper for immediate answers, or wait a few seconds.";
        }
      }, 6500);
      liveFrame.setAttribute(
        "src",
        forceReload
          ? resolvedPresenterUrl + (resolvedPresenterUrl.indexOf("?") === -1 ? "?t=" : "&t=") + Date.now()
          : resolvedPresenterUrl
      );
    }

    function setPresenterMode(mode) {
      var isLive = mode === "live";
      if (modeLiveBtn) {
        modeLiveBtn.classList.toggle("active", isLive);
        modeLiveBtn.setAttribute("aria-selected", isLive ? "true" : "false");
      }
      if (modeGroundedBtn) {
        modeGroundedBtn.classList.toggle("active", !isLive);
        modeGroundedBtn.setAttribute("aria-selected", !isLive ? "true" : "false");
      }
      if (paneLive) paneLive.style.display = isLive ? "block" : "none";
      if (paneGrounded) paneGrounded.style.display = isLive ? "none" : "block";
      if (isLive) {
        if (stopLocalSpeech) stopLocalSpeech();
        loadLiveStream(false);
      }
    }

    if (liveFrame) {
      liveFrame.addEventListener("load", function () {
        if (gen !== mountGen) return;
        var srcNow = liveFrame.getAttribute("src") || "";
        if (!srcNow || srcNow === "about:blank") return;
        if (liveOverlayTimer) {
          clearTimeout(liveOverlayTimer);
          liveOverlayTimer = null;
        }
        if (liveOverlayEl) liveOverlayEl.classList.add("is-hidden");
      });
    }
    if (modeLiveBtn) {
      modeLiveBtn.addEventListener("click", function () {
        setPresenterMode("live");
      });
    }
    if (modeGroundedBtn) {
      modeGroundedBtn.addEventListener("click", function () {
        setPresenterMode("grounded");
      });
    }
    if (backGroundedBtn) {
      backGroundedBtn.addEventListener("click", function () {
        setPresenterMode("grounded");
      });
    }
    if (liveReloadBtn) {
      liveReloadBtn.addEventListener("click", function () {
        loadLiveStream(true);
      });
    }

    registerCleanup(gen, function () {
      if (liveOverlayTimer) {
        clearTimeout(liveOverlayTimer);
        liveOverlayTimer = null;
      }
      if (liveFrame) {
        var activeSrc = liveFrame.getAttribute("src") || "";
        if (activeSrc && activeSrc !== "about:blank") {
          try {
            liveFrame.setAttribute("src", "about:blank");
          } catch (_fErr) {}
        }
      }
    });

    // Wake and mount the Live Video Presenter immediately by default so visitors experience it at once.
    setPresenterMode("live");

    Promise.all([fetchJSON("data/ask.json"), fetchJSON("data/overview.json")])
      .then(function (res) {
        if (gen !== mountGen) return;
        var askData = res[0];
        var ovData = res[1];
        if (askData && askData.presenter_url) {
          resolvedPresenterUrl = askData.presenter_url;
        }
        var logEl = document.getElementById("av-log");
        var form = document.getElementById("av-form");
        var input = document.getElementById("av-input");
        var voiceToggle = document.getElementById("av-voice");
        var speakBtn = document.getElementById("av-speak-btn");
        var micBtn = document.getElementById("av-mic");
        var portraitEl = document.getElementById("av-portrait");
        var ringArcEl = document.getElementById("av-ring-arc");
        var liveDotEl = document.getElementById("av-live-dot");
        var waveCanvas = document.getElementById("av-wave");
        var voiceMetaEl = document.getElementById("av-voice-meta");
        var statusEl = document.getElementById("av-status");
        var langSelectEl = document.getElementById("av-whisper-lang");

        if (input && input.style) {
          input.style.minWidth = "min(160px,100%)";
        }
        if (waveCanvas && waveCanvas.style) {
          waveCanvas.style.maxWidth = "100%";
        }

        var speakOn = voiceToggle ? !!voiceToggle.checked : true;
        var isSpeaking = false;
        var speakEnergy = 0;
        var speechPulse = 0;
        var ringAngle = -90;
        var animRaf = 0;
        var speakTimer = null;
        var cleanupWhisper = null;
        var lastBotText = askData.greeting || "Hello — I am FX Regime Radar's AI presenter.";
        var activeLangHint = "en";

        var FEMALE_VOICE_PREFS = {
          en: [
            /\bava\b.*(premium|enhanced|natural|neural)/i,
            /\bzoe\b.*(premium|enhanced|natural|neural)/i,
            /\bserena\b.*(premium|enhanced|natural|neural)/i,
            /\bsamantha\b.*(premium|enhanced|natural|neural)/i,
            /microsoft\s+(aria|jenny|sonia|libby|emma|ava|natasha|clara)\b/i,
            /google\s+uk\s+english\s+female/i,
            /google\s+us\s+english/i,
            /\b(ava|zoe|serena|samantha|karen|allison|moira|tessa|fiona|martha|victoria|catherine|stephanie|aria|jenny|sonia|libby|joanna|amy|emma|salli|susan|zira|hazel)\b/i,
            /\bfemale\b/i,
          ],
          de: [
            /\banna\b.*(premium|enhanced|natural|neural)/i,
            /\bpetra\b.*(premium|enhanced|natural|neural)/i,
            /microsoft\s+(katja|amala|tanja|elke|hedda)\b/i,
            /google\s+deutsch/i,
            /\b(anna|petra|helena|vicki|katja|amala|tanja|ingrid|marlene|hedda)\b/i,
            /\bfemale\b/i,
          ],
          fr: [
            /\bam[eé]lie\b.*(premium|enhanced|natural|neural)/i,
            /\baudrey\b.*(premium|enhanced|natural|neural)/i,
            /microsoft\s+(denise|eloise|brigitte|celeste|julie|hortense)\b/i,
            /google\s+fran[cç]ais/i,
            /\b(am[eé]lie|audrey|aur[eé]lie|marie|denise|brigitte|c[eé]leste|celeste|julie|hortense|virginie)\b/i,
            /\bfemale\b/i,
          ],
        };
        var MALE_VOICE_RE =
          /\b(daniel|alex|fred|aaron|albert|arthur|gordon|oliver|ralph|rishi|guy|christopher|eric|roger|steffan|ryan|thomas|george|mark|david|james|richard|markus|martin|yannick|conrad|killian|nicolas|henri|r[eé]my|alain|paul|male)\b/i;

        function detectSpeechLang(text) {
          var sel = langSelectEl ? String(langSelectEl.value || "auto") : "auto";
          if (sel === "german") return "de";
          if (sel === "french") return "fr";
          if (sel === "english") return "en";
          var low = String(text || "").toLowerCase();
          if (/[äöüß]|\b(und|nicht|heute|zusammenfassung|schweizer|markt)\b/.test(low)) return "de";
          if (/[éèêçàù]|\b(aujourd|march[eé]|r[eé]gime|banque|taux|résumé)\b/.test(low)) return "fr";
          return activeLangHint || "en";
        }

        function pickFemaleVoice(langCode) {
          if (!("speechSynthesis" in window) || typeof window.speechSynthesis.getVoices !== "function") {
            return null;
          }
          var voices = window.speechSynthesis.getVoices() || [];
          if (!voices.length) return null;
          var code = langCode === "de" || langCode === "fr" ? langCode : "en";
          var langRx = new RegExp("^" + code + "(?:[-_]|$)", "i");
          var pool = voices.filter(function (v) {
            return langRx.test(String(v.lang || ""));
          });
          if (!pool.length) pool = voices;
          var prefs = FEMALE_VOICE_PREFS[code] || FEMALE_VOICE_PREFS.en;
          var best = null;
          var bestScore = -999;
          for (var i = 0; i < pool.length; i++) {
            var v = pool[i];
            var name = String(v.name || "");
            var score = 0;
            if (MALE_VOICE_RE.test(name)) score -= 80;
            for (var p = 0; p < prefs.length; p++) {
              if (prefs[p].test(name)) {
                score += 120 - p * 8;
                break;
              }
            }
            if (/premium|enhanced|natural|neural|online/i.test(name) && !MALE_VOICE_RE.test(name)) {
              score += 18;
            }
            if (v.localService) score += 4;
            if (code === "en" && /^en[-_](US|GB)$/i.test(String(v.lang || ""))) score += 6;
            if (score > bestScore) {
              bestScore = score;
              best = v;
            }
          }
          return best;
        }

        function updateVoiceMeta(langCode) {
          if (!voiceMetaEl) return;
          var v = pickFemaleVoice(langCode || detectSpeechLang(lastBotText));
          if (v && v.name) {
            var shortName = String(v.name).replace(/^Microsoft\s+/i, "").replace(/\s+Online.*$/i, "");
            voiceMetaEl.textContent = "voice · " + shortName + (v.lang ? " (" + v.lang + ")" : "");
          } else {
            voiceMetaEl.textContent = "studio presenter · browser voice";
          }
        }

        function onVoicesChanged() {
          if (gen !== mountGen) return;
          updateVoiceMeta();
        }
        if ("speechSynthesis" in window && window.speechSynthesis.addEventListener) {
          window.speechSynthesis.addEventListener("voiceschanged", onVoicesChanged);
        }
        updateVoiceMeta("en");

        // Studio waveform canvas (184x30 HiDPI) + rAF portrait/ring voice-activity animation.
        var waveCtx = null;
        var waveW = 184;
        var waveH = 30;
        if (waveCanvas && typeof waveCanvas.getContext === "function") {
          var wDpr = Math.min(window.devicePixelRatio || 1, 2);
          waveCanvas.width = Math.round(waveW * wDpr);
          waveCanvas.height = Math.round(waveH * wDpr);
          waveCtx = waveCanvas.getContext("2d");
          if (waveCtx) waveCtx.setTransform(wDpr, 0, 0, wDpr, 0, 0);
        }

        function drawStudioFrame(ts, energy) {
          var pal = palette();
          var t = (ts || 0) * 0.001;
          var e = Math.max(0, Math.min(1, energy || 0));

          if (ringArcEl) {
            var arcLen = Math.round(130 + e * 220);
            var gapLen = 716 - arcLen;
            ringArcEl.setAttribute("stroke-dasharray", arcLen + " " + gapLen);
            ringArcEl.setAttribute("transform", "rotate(" + ringAngle.toFixed(1) + " 118 118)");
            ringArcEl.setAttribute("opacity", (0.52 + e * 0.48).toFixed(2));
            ringArcEl.setAttribute("stroke", e > 0.08 ? pal.calm : pal.beacon);
          }
          if (portraitEl && !reducedMotion()) {
            if (e > 0.005) {
              var sc = 1 + e * 0.017;
              var tx = Math.sin(t * 1.35) * 1.25 * e;
              var ty = -Math.sin(t * 2.4) * 1.55 * e;
              portraitEl.style.transform =
                "translate3d(" + tx.toFixed(2) + "px," + ty.toFixed(2) + "px,0) scale(" + sc.toFixed(4) + ")";
            } else {
              portraitEl.style.transform = "";
            }
          }
          if (liveDotEl) {
            liveDotEl.style.opacity = e > 0.08 ? "1" : "0.86";
          }
          if (!waveCtx) return;

          waveCtx.clearRect(0, 0, waveW, waveH);
          var bars = 21;
          var gap = 4;
          var barW = 4;
          var totalW = bars * barW + (bars - 1) * gap;
          var startX = (waveW - totalW) / 2;
          var midY = waveH / 2;
          var midIdx = (bars - 1) / 2;

          for (var i = 0; i < bars; i++) {
            var dist = Math.abs(i - midIdx) / midIdx;
            var bell = Math.cos(dist * Math.PI * 0.5);
            var h = 3;
            if (e > 0.01) {
              if (reducedMotion()) {
                h = 4 + bell * 12 * e;
              } else {
                var harmonic =
                  0.52 +
                  0.28 * Math.sin(t * 7.8 + i * 0.72) +
                  0.2 * Math.cos(t * 13.4 - i * 1.15);
                h = 3.2 + bell * (5 + 19 * e * Math.max(0.15, harmonic));
              }
            } else {
              h = 2.6 + bell * 1.8;
            }
            var x = startX + i * (barW + gap);
            var y = midY - h / 2;
            waveCtx.fillStyle = e > 0.05 ? (dist < 0.45 ? pal.calm : pal.beacon) : pal.line;
            waveCtx.globalAlpha = e > 0.05 ? 0.5 + 0.5 * bell : 0.65;
            if (typeof waveCtx.roundRect === "function") {
              waveCtx.beginPath();
              waveCtx.roundRect(x, y, barW, h, 2);
              waveCtx.fill();
            } else {
              waveCtx.fillRect(x, y, barW, h);
            }
          }
          waveCtx.globalAlpha = 1;
        }
        drawStudioFrame(0, 0);

        function stepStudioAnim(ts) {
          if (gen !== mountGen) {
            animRaf = 0;
            return;
          }
          var t = (ts || 0) * 0.001;
          var target = 0;
          if (isSpeaking) {
            var cadence = 0.54 + 0.24 * Math.sin(t * 6.2) + 0.14 * Math.sin(t * 11.7);
            target = Math.min(1, Math.max(0.28, cadence + speechPulse * 0.35));
            speechPulse *= 0.86;
            ringAngle = (ringAngle + 1.35 + target * 1.1) % 360;
          } else {
            speechPulse *= 0.8;
          }
          speakEnergy += (target - speakEnergy) * (isSpeaking ? 0.24 : 0.14);
          drawStudioFrame(ts, speakEnergy);

          if (isSpeaking || speakEnergy > 0.005) {
            animRaf = window.requestAnimationFrame(stepStudioAnim);
          } else {
            speakEnergy = 0;
            ringAngle = -90;
            drawStudioFrame(ts, 0);
            animRaf = 0;
          }
        }

        function setSpeaking(on) {
          if (gen !== mountGen && on) return;
          isSpeaking = !!on;
          if (statusEl) statusEl.textContent = on ? "speaking · studio voice" : "ready · grounded in today's pack";
          if (speakBtn) speakBtn.textContent = on ? "Stop audio" : "Speak reply";
          if (reducedMotion()) {
            if (animRaf) {
              window.cancelAnimationFrame(animRaf);
              animRaf = 0;
            }
            if (portraitEl) portraitEl.style.transform = "";
            drawStudioFrame(0, on ? 0.72 : 0);
            return;
          }
          if (on && !animRaf && typeof window.requestAnimationFrame === "function") {
            animRaf = window.requestAnimationFrame(stepStudioAnim);
          }
        }

        function speakText(text, forceAudio) {
          var clean = String(text || "").trim();
          if (!clean) return;
          lastBotText = clean;
          if (speakTimer) {
            clearTimeout(speakTimer);
            speakTimer = null;
          }
          var shouldSpeak = (forceAudio || speakOn) && "speechSynthesis" in window;
          if (!shouldSpeak) {
            setSpeaking(true);
            speakTimer = setTimeout(function () {
              speakTimer = null;
              if (gen === mountGen) setSpeaking(false);
            }, Math.min(2600, Math.max(700, clean.length * 16)));
            return;
          }
          try {
            window.speechSynthesis.cancel();
            var langCode = detectSpeechLang(clean);
            var u = new SpeechSynthesisUtterance(clean.replace(/[—·]/g, ", "));
            var voice = pickFemaleVoice(langCode);
            if (voice) {
              u.voice = voice;
              if (voice.lang) u.lang = voice.lang;
            } else {
              u.lang = langCode === "de" ? "de-DE" : langCode === "fr" ? "fr-FR" : "en-US";
            }
            u.rate = 1.01;
            u.pitch = 1.02;
            updateVoiceMeta(langCode);
            var settled = false;
            var finish = function () {
              if (settled) return;
              settled = true;
              if (speakTimer) {
                clearTimeout(speakTimer);
                speakTimer = null;
              }
              if (gen === mountGen) setSpeaking(false);
            };
            u.onstart = function () {
              if (gen === mountGen) setSpeaking(true);
            };
            u.onboundary = function () {
              speechPulse = 1;
            };
            u.onend = finish;
            u.onerror = finish;
            setSpeaking(true);
            window.speechSynthesis.speak(u);
            speakTimer = setTimeout(finish, Math.min(45000, 2200 + clean.length * 75));
          } catch (e) {
            setSpeaking(false);
          }
        }

        registerCleanup(gen, function () {
          isSpeaking = false;
          if (animRaf) {
            window.cancelAnimationFrame(animRaf);
            animRaf = 0;
          }
          if (speakTimer) {
            clearTimeout(speakTimer);
            speakTimer = null;
          }
          if (portraitEl) portraitEl.style.transform = "";
          if ("speechSynthesis" in window) {
            if (window.speechSynthesis.removeEventListener) {
              try {
                window.speechSynthesis.removeEventListener("voiceschanged", onVoicesChanged);
              } catch (_vErr) {}
            }
            try {
              window.speechSynthesis.cancel();
            } catch (_e) {}
          }
          if (cleanupWhisper) {
            cleanupWhisper();
            cleanupWhisper = null;
          }
        });

        function allMarketsFlat() {
          var seen = {};
          var list = [];
          ["fx", "g10", "em", "crypto"].forEach(function (u) {
            var block = ovData.universes && ovData.universes[u];
            if (!block) return;
            block.order.forEach(function (code) {
              if (!seen[code]) {
                seen[code] = true;
                list.push({ code: code, uni: block.label, p: block.pairs[code] });
              }
            });
          });
          return list;
        }

        function answerAvatar(rawQ) {
          var q = (rawQ || "").trim();
          var low = q.toLowerCase();
          var flat = allMarketsFlat();
          var led = askData.ledger || {};

          // 1. Constitutional direction / advice guard
          for (var i = 0; i < ADVICE_PATTERNS.length; i++) {
            if (ADVICE_PATTERNS[i].test(low)) {
              var isAdv = /\b(should i|shall i|invest|hedge now|soll ich|dois-je|advise|advice)\b/.test(low);
              return {
                text:
                  (askData.refusals && askData.refusals[isAdv ? "advice" : "direction"]) ||
                  "This radar never models price direction or gives personal investment advice.",
                sources: [],
                cardHtml: "",
                refused: true,
              };
            }
          }

          // 2. Greeting / full briefing (unless a specific pair is named)
          var namesSpecificPair = false;
          PAIR_WORD_MAP.forEach(function (entry) {
            if (new RegExp("\\b" + entry[0] + "\\b").test(low)) namesSpecificPair = true;
          });
          flat.forEach(function (item) {
            if (low.replace(/[^a-z0-9]/g, "").indexOf(item.code.toLowerCase()) >= 0) namesSpecificPair = true;
          });
          if (
            !namesSpecificPair &&
            /\b(briefing|summary|summarize|summarise|recap|overview|today's|update|hello|hi|status)\b/.test(low) &&
            !/\b(ecb|snb|fed|boe|bis|compare|vs|calm|crisis|ledger|hmm)\b/.test(low)
          ) {
            var fx = ovData.universes.fx;
            var mini = fx
              ? '<div class="mini-grid">' +
                fx.order
                  .map(function (c) {
                    var m = fx.pairs[c];
                    return (
                      '<div class="mini-card"><div class="kv"><strong>' +
                      esc(m.label) +
                      "</strong>" +
                      regimePill(m.regime) +
                      '</div><div class="mono tx3" style="font-size:11.5px;margin-top:4px">risk ' +
                      Math.round((m.change_risk_5d || 0) * 100) +
                      "% · siren " +
                      Math.round(m.anomaly_pct || 0) +
                      "</div></div>"
                    );
                  })
                  .join("") +
                "</div>"
              : "";
            return {
              text: askData.greeting || "FX Regime Radar briefing ready.",
              sources: ["today's published state (" + askData.data_through + ")", "the sealed forecast ledger"],
              cardHtml: mini,
            };
          }

          // 3. Compare two markets ("euro vs pound", "compare EUR/USD and USD/CHF")
          if (/\b(vs|versus|compare|higher risk|riskier|which.*highest)\b/.test(low)) {
            var mentioned = [];
            PAIR_WORD_MAP.forEach(function (entry) {
              if (new RegExp("\\b" + entry[0] + "\\b").test(low)) {
                if (mentioned.indexOf(entry[1]) < 0) mentioned.push(entry[1]);
              }
            });
            flat.forEach(function (item) {
              var c = item.code.toLowerCase();
              if (low.replace(/[^a-z0-9]/g, "").indexOf(c) >= 0 && mentioned.indexOf(item.code) < 0) {
                mentioned.push(item.code);
              }
            });
            if (mentioned.length >= 2) {
              var mA = flat.find(function (x) { return x.code === mentioned[0]; });
              var mB = flat.find(function (x) { return x.code === mentioned[1]; });
              if (mA && mB) {
                var rA = mA.p.change_risk_5d || 0;
                var rB = mB.p.change_risk_5d || 0;
                var lead = rA === rB ? "Both carry the same 5-day change risk today" : (rA > rB ? mA.p.label : mB.p.label) + " carries the higher 5-day change risk today — a reading, not a forecast";
                var cmp =
                  '<div class="mini-card scroll"><table><thead><tr><th>market</th><th>regime</th><th class="num">5d risk</th><th class="num">siren</th></tr></thead><tbody>' +
                  [mA.p, mB.p]
                    .map(function (x) {
                      return (
                        "<tr><td>" +
                        esc(x.label) +
                        "</td><td>" +
                        regimePill(x.regime) +
                        '</td><td class="num">' +
                        num(x.change_risk_5d, 2) +
                        '</td><td class="num">' +
                        Math.round(x.anomaly_pct || 0) +
                        "</td></tr>"
                      );
                    })
                    .join("") +
                  "</tbody></table></div>";
                return {
                  text:
                    mA.p.label +
                    " is " +
                    mA.p.regime +
                    " (change risk " +
                    num(rA, 2) +
                    ", siren " +
                    Math.round(mA.p.anomaly_pct || 0) +
                    "), while " +
                    mB.p.label +
                    " is " +
                    mB.p.regime +
                    " (change risk " +
                    num(rB, 2) +
                    ", siren " +
                    Math.round(mB.p.anomaly_pct || 0) +
                    "). " +
                    lead +
                    ".",
                  sources: ["today's published state across markets"],
                  cardHtml: cmp,
                };
              }
            }
            var sorted = flat.slice().sort(function (a, b) {
              return (b.p.change_risk_5d || 0) - (a.p.change_risk_5d || 0);
            });
            var top = sorted[0];
            return {
              text:
                "Across all " +
                flat.length +
                " unique markets tracked, " +
                top.p.label +
                " has the highest 5-day change risk today at " +
                num(top.p.change_risk_5d, 2) +
                " (" +
                top.p.regime +
                " regime, siren " +
                Math.round(top.p.anomaly_pct || 0) +
                ").",
              sources: ["today's published state across markets"],
              cardHtml: "",
            };
          }

          // 4. Which markets are calm / chop / trend / crisis?
          for (var rIdx = 0; rIdx < REGIMES.length; rIdx++) {
            var rg = REGIMES[rIdx];
            if (new RegExp("\\bwhich\\b.*\\b" + rg + "\\b|\\bmarkets.*\\b" + rg + "\\b|\\bhow many.*\\b" + rg + "\\b").test(low)) {
              var hits = flat.filter(function (x) {
                return x.p.regime === rg;
              });
              var names = hits
                .map(function (x) {
                  return x.p.label;
                })
                .join(", ");
              return {
                text:
                  hits.length +
                  " of " +
                  flat.length +
                  " tracked markets are in a " +
                  rg +
                  " regime today" +
                  (hits.length ? ": " + names + "." : "."),
                sources: ["today's published state across markets"],
                cardHtml: "",
              };
            }
          }

          // 5. Scheduled events ("when is the next ECB / SNB / FOMC / BoE / CPI / NFP?")
          if (/\b(next|when|meeting|calendar|event|nfp|cpi|fomc|ecb|snb|boe)\b/.test(low) && !DOC_VERB_RE.test(low)) {
            var evs = askData.events || [];
            var want = null;
            ["SNB", "ECB", "FOMC", "BOE", "CPI", "NFP"].forEach(function (k) {
              if (low.indexOf(k.toLowerCase()) >= 0 || (k === "FOMC" && /\bfed\b/.test(low))) want = k;
            });
            var matched = want
              ? evs.filter(function (e) {
                  return e.type === want;
                })
              : evs.slice(0, 4);
            if (matched.length) {
              var e0 = matched[0];
              return {
                text:
                  "The next scheduled " +
                  (EVENT_LABELS[e0.type] || e0.type) +
                  " on file is " +
                  e0.date +
                  " (" +
                  e0.days +
                  " calendar days after the " +
                  askData.data_through +
                  " close). Scheduled dates only — surprises have no calendar.",
                sources: ["the economic calendar"],
                cardHtml:
                  '<div class="mini-card">' +
                  matched
                    .map(function (e) {
                      return (
                        '<div class="kv"><span>' +
                        esc(EVENT_LABELS[e.type] || e.type) +
                        '</span><span class="mono">' +
                        esc(e.date) +
                        " (+" +
                        e.days +
                        "d)</span></div>"
                      );
                    })
                    .join("") +
                  "</div>",
              };
            }
          }

          // 6. Official CB statement fact
          var rAsk = routeAskQuestion(q, askData);
          if (rAsk.kind === "official_fact") {
            var evRec = (askData.cb_statements || {})[rAsk.institution] || (askData.receipts || {})[rAsk.institution];
            if (evRec) {
              return {
                text:
                  "From the official " +
                  rAsk.institution +
                  " document on " +
                  evRec.domain +
                  " (seen " +
                  evRec.seen_date +
                  "): “" +
                  evRec.passage +
                  "”",
                sources: [evRec.domain + " · sha " + evRec.content_sha256.slice(0, 8)],
                cardHtml:
                  '<div class="mini-card"><a href="' +
                  esc(evRec.url) +
                  '" target="_blank" rel="noopener">Open official source on ' +
                  esc(evRec.domain) +
                  " ↗</a></div>",
              };
            }
          }

          // 7. Ledger / proof / Brier / coverage
          if (/\b(ledger|proof|verify|brier|pr-auc|coverage|hash|chain|record|frozen)\b/.test(low)) {
            return {
              text:
                "The live forward-test ledger has been running for " +
                (led.days_live || 0) +
                " days (" +
                (led.n_forecasts || 0) +
                " forecasts sealed, " +
                (led.n_resolved || 0) +
                " resolved). Live Brier is " +
                (led.live_brier !== null ? num(led.live_brier, 3) : "pending") +
                ", versus frozen 2019+ test Brier " +
                num(led.frozen_brier, 3) +
                " and PR-AUC " +
                num(led.frozen_pr_auc, 3) +
                ". Empirical 90% conformal coverage is " +
                (led.coverage_frozen ? (led.coverage_frozen * 100).toFixed(1) + "%" : "—") +
                ". Chain head " +
                (led.chain_head_short || "—") +
                " is verified.",
              sources: ["the sealed forecast ledger", "the conformal coverage record"],
              cardHtml: '<div class="mini-card"><a href="proof.html">Verify SHA-256 hash chain on Proof →</a></div>',
            };
          }

          // 8. Treasury light
          if (/\b(treasury|light|hedge|ladder|wait|var|shortfall)\b/.test(low)) {
            var dPair = detectPairFromAsk(q, askData);
            var dp = (askData.decision_pairs || {})[dPair.code] || (askData.decision_pairs || {}).EURUSD;
            if (dp) {
              return {
                text:
                  "For " +
                  (dPair.blk ? dPair.blk.label : dPair.code) +
                  ", the published treasury light is " +
                  dp.light.toUpperCase() +
                  " (regime: " +
                  dp.regime +
                  ", 1-week 99% VaR " +
                  (dp.var_99_1w * 100).toFixed(1) +
                  "%, expected shortfall " +
                  (dp.es_99_1w * 100).toFixed(1) +
                  "%). This reflects move-size risk only, never price direction.",
                sources: ["the treasury rule table"],
                cardHtml: '<div class="mini-card"><a href="treasury.html">Open Treasury calculator →</a></div>',
              };
            }
          }

          // 9. Named market lookup
          var explicitPair = false;
          PAIR_WORD_MAP.forEach(function (entry) {
            if (new RegExp("\\b" + entry[0] + "\\b").test(low)) explicitPair = true;
          });
          flat.forEach(function (item) {
            if (low.replace(/[^a-z0-9]/g, "").indexOf(item.code.toLowerCase()) >= 0) explicitPair = true;
          });
          if (explicitPair) {
            var det = detectPairFromAsk(q, askData);
            var m = det && det.blk;
            if (!m) {
              return {
                text: "That pair is not in today's published snapshot.",
                sources: [],
                cardHtml: "",
              };
            }
            return {
              text:
                m.label +
                " is in a " +
                m.regime +
                " regime as of " +
                askData.data_through +
                " (day " +
                m.days_in_regime +
                ", confidence " +
                Math.round((m.regime_prob || 0) * 100) +
                "%). 5-day change risk is " +
                num(m.change_risk_5d, 2) +
                " (90% band " +
                num(m.risk_lo, 2) +
                " to " +
                num(m.risk_hi, 2) +
                "), siren is " +
                Math.round(m.anomaly_pct || 0) +
                " of 100, and model consensus is " +
                (m.agreement !== null ? m.agreement + " of 3" : "unavailable") +
                ".",
              sources: ["today's published state (" + askData.data_through + ")"],
              cardHtml:
                '<div class="mini-card"><div class="kv"><strong>' +
                esc(m.label) +
                "</strong>" +
                regimePill(m.regime) +
                '</div><div class="mono tx3" style="font-size:12px;margin-top:4px">change risk ' +
                num(m.change_risk_5d, 2) +
                " (" +
                num(m.risk_lo, 2) +
                "–" +
                num(m.risk_hi, 2) +
                ") · siren " +
                Math.round(m.anomaly_pct || 0) +
                "/100</div></div>",
            };
          }

          // 10. Methodology FAQ match from docs/avatar_knowledge.md
          var faq = askData.faq || [];
          var bestFaq = null;
          var bestScore = 0;
          var qWords = low.split(/[^a-z-]+/);
          faq.forEach(function (item) {
            var sc = 0;
            (item.keywords || []).forEach(function (kw) {
              if (qWords.indexOf(kw) >= 0 || (kw.length > 4 && low.indexOf(kw) >= 0)) sc++;
            });
            if (sc > bestScore) {
              bestScore = sc;
              bestFaq = item;
            }
          });
          if (bestFaq && bestScore >= 1) {
            return {
              text: bestFaq.answer,
              sources: ["the methodology notes"],
              cardHtml: "",
            };
          }

          return {
            text:
              (askData.refusals && askData.refusals.off_topic) ||
              "I only speak from the radar's published numbers and methodology notes. Ask about a market's regime, compare two pairs, check the next central-bank event, or ask about the live ledger.",
            sources: [],
            cardHtml: "",
            refused: true,
          };
        }

        function appendMsg(role, text, sources, cardHtml, refused, bringIntoView) {
          if (!logEl) return;
          var div = document.createElement("div");
          div.className = "av-msg " + role;
          if (div.style) div.style.overflowWrap = "break-word";
          var html = "<div>" + esc(text) + "</div>";
          if (cardHtml) html += '<div style="margin-top:8px">' + cardHtml + "</div>";
          if (sources && sources.length) {
            html +=
              '<div class="chip-row" style="margin-top:8px">' +
              sources
                .map(function (s) {
                  return '<span class="rchip">' + esc(s) + "</span>";
                })
                .join("") +
              "</div>";
          } else if (role === "bot" && refused) {
            html += '<div class="mono tx3" style="font-size:10.5px;margin-top:6px">constitutional gate · no market opinion generated</div>';
          }
          div.innerHTML = html;
          logEl.appendChild(div);
          if (typeof logEl.scrollTo === "function" && !reducedMotion()) {
            try {
              logEl.scrollTo({ top: logEl.scrollHeight, behavior: "smooth" });
            } catch (_scErr) {
              logEl.scrollTop = logEl.scrollHeight;
            }
          } else {
            logEl.scrollTop = logEl.scrollHeight;
          }
          if (bringIntoView && typeof div.scrollIntoView === "function") {
            try {
              div.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "nearest" });
            } catch (_ivErr) {}
          }
        }

        function send(q) {
          var clean = (q || "").trim();
          if (!clean) return;
          activeLangHint = detectSpeechLang(clean);
          appendMsg("user", clean, null, "", false, false);
          if (input) input.value = "";
          var ans = answerAvatar(clean);
          lastBotText = ans.text;
          appendMsg("bot", ans.text, ans.sources, ans.cardHtml, ans.refused, true);
          speakText(ans.text, false);
        }

        // Initial greeting
        function showGreeting() {
          logEl.innerHTML = "";
          var fx = ovData.universes && ovData.universes.fx;
          var mini = fx
            ? '<div class="mini-grid">' +
              fx.order
                .map(function (c) {
                  var m = fx.pairs[c];
                  return (
                    '<div class="mini-card"><div class="kv"><strong>' +
                    esc(m.label) +
                    "</strong>" +
                    regimePill(m.regime) +
                    '</div><div class="mono tx3" style="font-size:11.5px;margin-top:4px">risk ' +
                    Math.round((m.change_risk_5d || 0) * 100) +
                    "% · siren " +
                    Math.round(m.anomaly_pct || 0) +
                    "</div></div>"
                  );
                })
                .join("") +
              "</div>"
            : "";
          var greetingText = askData.greeting || "Hello — I am FX Regime Radar's AI presenter.";
          lastBotText = greetingText;
          appendMsg(
            "bot",
            greetingText,
            ["today's published state (" + askData.data_through + ")", "the sealed forecast ledger"],
            mini
          );
        }
        showGreeting();
        var clearAvBtn = document.getElementById("av-clear");
        if (clearAvBtn) {
          clearAvBtn.addEventListener("click", function () {
            if ("speechSynthesis" in window) window.speechSynthesis.cancel();
            setSpeaking(false);
            showGreeting();
          });
        }
        if (speakBtn) {
          speakBtn.addEventListener("click", function () {
            if (isSpeaking) {
              if ("speechSynthesis" in window) {
                try {
                  window.speechSynthesis.cancel();
                } catch (_e) {}
              }
              setSpeaking(false);
            } else {
              speakText(lastBotText, true);
            }
          });
        }
        if (langSelectEl) {
          langSelectEl.addEventListener("change", function () {
            updateVoiceMeta(detectSpeechLang(lastBotText));
          });
        }

        if (form) {
          form.addEventListener("submit", function (e) {
            e.preventDefault();
            send(input.value);
          });
        }
        root.querySelectorAll("[data-av-prompt]").forEach(function (btn) {
          btn.addEventListener("click", function () {
            send(btn.getAttribute("data-av-prompt"));
          });
        });
        if (voiceToggle) {
          voiceToggle.addEventListener("change", function () {
            speakOn = !!voiceToggle.checked;
            if (!speakOn && "speechSynthesis" in window) {
              try {
                window.speechSynthesis.cancel();
              } catch (_e) {}
              setSpeaking(false);
            }
          });
        }
        if (micBtn) {
          cleanupWhisper = bindLocalWhisper({
            prefix: "av",
            inputEl: input,
            onSubmit: send,
          });
        }
        stopLocalSpeech = function () {
          if ("speechSynthesis" in window) {
            try {
              window.speechSynthesis.cancel();
            } catch (_sErr) {}
          }
          setSpeaking(false);
        };
      })
      .catch(function () {});
  }

  // =========================================================================
  // 4. PAIRS — CHART WITH REGIME BANDS, ORB, REPLAY, ANATOMY, SIREN
  // =========================================================================
  function startOrbCanvas(canvas, regime, risk, sirenPct) {
    if (!canvas) return function () {};
    var pal = palette();
    var PRESETS = {
      calm: { spin: 0.08, jitter: 0.01, chaos: 0.0, breathe: 0.01 },
      trend: { spin: 0.55, jitter: 0.02, chaos: 0.0, breathe: 0.015 },
      chop: { spin: 0.1, jitter: 0.12, chaos: 0.3, breathe: 0.03 },
      crisis: { spin: 0.9, jitter: 0.16, chaos: 1.0, breathe: 0.06 },
    };
    var P = PRESETS[regime] || PRESETS.calm;
    var color = pal[regime] || pal.calm;
    var reduced = reducedMotion();
    var N = 420;
    var base = [];
    for (var i = 0; i < N; i++) {
      var y = 1 - (i / (N - 1)) * 2;
      var rad = Math.sqrt(Math.max(0, 1 - y * y));
      var th = i * 2.399963;
      base.push([Math.cos(th) * rad, y, Math.sin(th) * rad]);
    }
    var sz = setupCanvas(canvas, 148, { minWidth: 112, fixedHeight: true });
    var ctx = sz.ctx;
    var cx = sz.w / 2;
    var cy = sz.h / 2;
    var R = Math.min(sz.w, sz.h) * 0.36;
    var rotY = 0;
    var t = 0;
    var pulse = (sirenPct || 0) > 98 ? 1.0 : 0.0;
    var rafId = 0;
    var stopped = false;

    function draw() {
      if (stopped) return;
      if (!document.hidden) {
        t += 0.016;
        rotY += (reduced ? 0.01 : P.spin) * 0.016;
        var breathe = 1 + (reduced ? 0 : P.breathe * Math.sin(t * 1.5)) + pulse * 0.25;
        var jit = reduced ? 0 : P.jitter * (1 + (risk || 0));
        var ch = reduced ? 0 : P.chaos;
        var cosY = Math.cos(rotY);
        var sinY = Math.sin(rotY);
        var cosX = Math.cos(0.35);
        var sinX = Math.sin(0.35);

        ctx.clearRect(0, 0, sz.w, sz.h);
        ctx.fillStyle = color;
        for (var i = 0; i < N; i++) {
          var b = base[i];
          var n = ch * Math.sin(t * 3 + i * 0.7) * 0.12;
          var x0 = b[0] * breathe + (jit ? (Math.random() - 0.5) * jit : 0) + n * b[1];
          var y0 = b[1] * breathe + (jit ? (Math.random() - 0.5) * jit : 0);
          var z0 = b[2] * breathe + (jit ? (Math.random() - 0.5) * jit : 0) - n * b[0];
          var rx = x0 * cosY + z0 * sinY;
          var rz = -x0 * sinY + z0 * cosY;
          var ry = y0 * cosX - rz * sinX;
          var rz2 = y0 * sinX + rz * cosX;
          var scale = 2.6 / (2.6 - rz2);
          var px = cx + rx * R * scale;
          var py = cy - ry * R * scale;
          ctx.globalAlpha = Math.max(0.15, Math.min(0.95, (rz2 + 1.4) / 2.4));
          ctx.fillRect(px, py, 1.8 * scale, 1.8 * scale);
        }
        ctx.globalAlpha = 1;
        pulse *= 0.985;
      }
      if (!reduced) rafId = requestAnimationFrame(draw);
    }
    draw();
    var stopFn = function () {
      stopped = true;
      if (rafId) cancelAnimationFrame(rafId);
    };
    stopFn.resize = function () {
      if (stopped) return;
      sz = setupCanvas(canvas, 148, { minWidth: 112, fixedHeight: true });
      ctx = sz.ctx;
      cx = sz.w / 2;
      cy = sz.h / 2;
      R = Math.min(sz.w, sz.h) * 0.36;
      if (reduced) draw();
    };
    return stopFn;
  }

  function drawPriceBandsChart(canvas, dates, closes, runs, opts) {
    if (!canvas) return;
    var pal = palette();
    var sz = setupCanvas(canvas, (opts && opts.height) || 340, opts);
    var ctx = sz.ctx;
    var w = sz.w;
    var h = sz.h;
    var compact = sz.compact;
    var padL = compact ? 44 : 58;
    var padR = compact ? 10 : 16;
    var padT = compact ? 16 : 18;
    var padB = compact ? 26 : 34;
    var pw = w - padL - padR;
    var ph = h - padT - padB;
    ctx.clearRect(0, 0, w, h);
    if (!dates || dates.length < 2) return;

    var logScale = opts && opts.logScale;
    var times = dates.map(function (d) {
      return Date.parse(d);
    });
    var tMin = times[0];
    var tMax = times[times.length - 1];
    var tSpan = tMax - tMin || 1;
    var yVals = closes.map(function (v) {
      return logScale ? Math.log10(Math.max(1e-6, v)) : v;
    });
    var yMin = Math.min.apply(null, yVals);
    var yMax = Math.max.apply(null, yVals);
    var yPad = (yMax - yMin) * 0.06 || 0.05;
    yMin -= yPad;
    yMax += yPad;
    var ySpan = yMax - yMin || 1;

    function xOf(ts) {
      return padL + ((ts - tMin) / tSpan) * pw;
    }
    function yOf(v) {
      var lv = logScale ? Math.log10(Math.max(1e-6, v)) : v;
      return padT + ph - ((lv - yMin) / ySpan) * ph;
    }

    // Regime bands: 10% tint + saturated baseline ribbon
    (runs || []).forEach(function (run) {
      var s = Math.max(tMin, Date.parse(run[0]));
      var e = Math.min(tMax, Date.parse(run[1]));
      if (e <= tMin || s >= tMax) return;
      var x0 = xOf(s);
      var x1 = Math.max(x0 + 1, xOf(e));
      var rName = REGIMES[run[2]] || "calm";
      var col = pal[rName] || pal.tx2;
      ctx.fillStyle = hexToRgba(col, 0.11);
      ctx.fillRect(x0, padT, x1 - x0, ph);
      ctx.fillStyle = col;
      ctx.fillRect(x0, padT + ph - 5, x1 - x0, 5);
    });

    // Horizontal gridlines & y labels
    ctx.strokeStyle = pal.grid;
    ctx.fillStyle = pal.tx3;
    ctx.font = (compact ? "10px " : "11px ") + pal.mono;
    ctx.textAlign = "right";
    for (var g = 0; g <= 4; g++) {
      var gy = padT + (ph * g) / 4;
      var val = yMax - (ySpan * g) / 4;
      var real = logScale ? Math.pow(10, val) : val;
      ctx.beginPath();
      ctx.moveTo(padL, gy);
      ctx.lineTo(w - padR, gy);
      ctx.stroke();
      ctx.fillText(fmtAxisNum(real, compact), padL - 5, gy + 4);
    }

    // OOS dashed vertical line
    if (opts && opts.oosStart) {
      var oosTs = Date.parse(opts.oosStart);
      if (oosTs > tMin && oosTs < tMax) {
        var ox = xOf(oosTs);
        ctx.save();
        ctx.setLineDash([4, 4]);
        ctx.strokeStyle = pal.tx2;
        ctx.beginPath();
        ctx.moveTo(ox, padT);
        ctx.lineTo(ox, padT + ph);
        ctx.stroke();
        ctx.restore();
        ctx.fillStyle = pal.tx2;
        if (ox > w - padR - (compact ? 46 : 96)) {
          ctx.textAlign = "right";
          ctx.fillText(compact ? "← OOS" : "← out-of-sample", ox - 5, padT + 12);
        } else {
          ctx.textAlign = "left";
          ctx.fillText(compact ? "OOS →" : "out-of-sample →", ox + 5, padT + 12);
        }
      }
    }

    // Time Machine amber "as of" dashed vertical line
    if (opts && opts.asOfDate) {
      var asTs = Date.parse(opts.asOfDate);
      if (asTs >= tMin && asTs <= tMax) {
        var ax = xOf(asTs);
        ctx.save();
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = pal.chop;
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.moveTo(ax, padT);
        ctx.lineTo(ax, padT + ph);
        ctx.stroke();
        ctx.restore();
        ctx.fillStyle = pal.chop;
        var asLbl = compact ? "as of " + String(opts.asOfDate).slice(2) : "as of " + opts.asOfDate;
        ctx.textAlign = "right";
        ctx.fillText(asLbl, Math.min(w - padR - 2, Math.max(padL + (compact ? 72 : 84), ax - 5)), padT + 12);
      }
    }

    // Price line
    ctx.strokeStyle = pal.tx1;
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    var limit = opts && opts.limit ? Math.min(opts.limit, dates.length) : dates.length;
    for (var i = 0; i < limit; i++) {
      var px = xOf(times[i]);
      var py = yOf(closes[i]);
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.stroke();

    // Scheduled central-bank decision markers (SNB diamond, ECB circle, FOMC square, BoE triangle)
    if (opts && opts.markers && limit > 1) {
      var mDefs = [
        { key: "SNB", color: pal.crisis, shape: "diamond" },
        { key: "ECB", color: pal.trend, shape: "circle" },
        { key: "FOMC", color: pal.chop, shape: "square" },
        { key: "BOE", color: pal.calm, shape: "triangle" },
      ];
      var lastVisibleTs = times[limit - 1];
      mDefs.forEach(function (md) {
        var arr = opts.markers[md.key] || [];
        ctx.fillStyle = md.color;
        arr.forEach(function (ds) {
          var mts = Date.parse(ds);
          if (!isFinite(mts) || mts < tMin || mts > lastVisibleTs) return;
          var mx = xOf(mts);
          var my = padT + 9;
          var r = 3.5;
          ctx.beginPath();
          if (md.shape === "diamond") {
            ctx.moveTo(mx, my - r);
            ctx.lineTo(mx + r, my);
            ctx.lineTo(mx, my + r);
            ctx.lineTo(mx - r, my);
            ctx.closePath();
          } else if (md.shape === "circle") {
            ctx.arc(mx, my, r - 0.3, 0, Math.PI * 2);
          } else if (md.shape === "square") {
            ctx.rect(mx - r + 0.5, my - r + 0.5, (r - 0.5) * 2, (r - 0.5) * 2);
          } else {
            ctx.moveTo(mx, my - r);
            ctx.lineTo(mx + r, my + r);
            ctx.lineTo(mx - r, my + r);
            ctx.closePath();
          }
          ctx.fill();
        });
      });
    }

    if (opts && opts.endDotColor && limit > 0) {
      ctx.fillStyle = opts.endDotColor;
      ctx.beginPath();
      ctx.arc(xOf(times[limit - 1]), yOf(closes[limit - 1]), 4.5, 0, Math.PI * 2);
      ctx.fill();
    }

    // X labels
    ctx.fillStyle = pal.tx3;
    ctx.font = (compact ? "10px " : "11px ") + pal.mono;
    var spanDays = tSpan / 86400000;
    var ticks = compact ? 2 : 5;
    for (var k = 0; k <= ticks; k++) {
      var idx = Math.round(((dates.length - 1) * k) / ticks);
      ctx.textAlign = k === 0 ? "left" : k === ticks ? "right" : "center";
      ctx.fillText(formatAxisDate(dates[idx], compact, spanDays), xOf(times[idx]), h - (compact ? 8 : 10));
    }
  }

  function initPairs(gen) {
    var root = document.getElementById("pairs-app");
    if (!root) return;
    Promise.all([fetchJSON("data/overview.json"), fetchJSON("data/pairs_meta.json")])
      .then(function (res) {
        if (gen !== mountGen) return;
        var ov = res[0];
        var meta = res[1];
        var params = new URLSearchParams(window.location.search);
        var curUni = params.get("u") && ov.universes[params.get("u")] ? params.get("u") : meta.order[0];
        var curPair = params.get("p") || ov.universes[curUni].order[0];
        var curRange = "3y";
        var replayOn = false;
        var asOfEpisode = null;
        var showMarkers = true;
        var replayTimer = null;
        var stopOrb = null;
        var redrawPairsChart = null;
        var renderSeq = 0;

        function stopActive() {
          if (replayTimer) {
            clearInterval(replayTimer);
            replayTimer = null;
          }
          if (stopOrb) {
            stopOrb();
            stopOrb = null;
          }
        }

        registerCleanup(gen, function () {
          redrawPairsChart = null;
          stopActive();
        });
        onViewportResize(gen, function () {
          if (typeof redrawPairsChart === "function") redrawPairsChart();
          if (stopOrb && typeof stopOrb.resize === "function") stopOrb.resize();
        });

        function loadUni(u) {
          return fetchJSON("data/pairs_" + u + ".json");
        }

        function render() {
          stopActive();
          var mySeq = ++renderSeq;
          loadUni(curUni).then(function (udata) {
            if (gen !== mountGen || mySeq !== renderSeq) return;
            var uOv = ov.universes[curUni];
            if (!udata.pairs[curPair]) curPair = uOv.order[0];
            var pOv = uOv.pairs[curPair];
            var pDet = udata.pairs[curPair];
            var pal = palette();

            var uniBtns = meta.order
              .map(function (k) {
                return (
                  '<button type="button" class="seg' +
                  (k === curUni ? " active" : "") +
                  '" data-u="' +
                  esc(k) +
                  '">' +
                  esc(meta.labels[k]) +
                  "</button>"
                );
              })
              .join("");
            var pairBtns = uOv.order
              .map(function (code) {
                return (
                  '<button type="button" class="seg' +
                  (code === curPair ? " active" : "") +
                  '" data-p="' +
                  esc(code) +
                  '">' +
                  esc(uOv.pairs[code].label) +
                  "</button>"
                );
              })
              .join("");

            var activeRegime = asOfEpisode ? asOfEpisode.regime : pOv.regime;
            var activeProb = asOfEpisode ? asOfEpisode.regime_prob : pOv.regime_prob;
            var activeRisk = asOfEpisode ? asOfEpisode.change_risk_5d : pOv.change_risk_5d;
            var activeSiren = asOfEpisode ? asOfEpisode.anomaly_pct : pOv.anomaly_pct;

            var tmBanner = asOfEpisode
              ? '<div class="alert-row" style="border-color:var(--chop);margin-bottom:14px;justify-content:space-between;flex-wrap:wrap"><span style="display:inline-flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0"><span class="dot bg-chop"></span><span><strong class="chop">Time Machine</strong> · causal state as of <span class="mono">' +
                esc(asOfEpisode.date) +
                "</span> (" +
                esc(asOfEpisode.label) +
                "): " +
                regimePill(asOfEpisode.regime) +
                ' · <span class="mono">risk ' +
                Math.round((asOfEpisode.change_risk_5d || 0) * 100) +
                "% · siren " +
                Math.round(asOfEpisode.anomaly_pct || 0) +
                '/100</span></span></span><button type="button" id="pairs-tm-reset" class="btn-sec">Return to today</button></div>'
              : "";

            var epHtml =
              pDet.episodes && pDet.episodes.length
                ? '<div class="card" style="margin-top:16px"><div class="kv" style="flex-wrap:wrap;margin-bottom:8px"><h3 style="margin:0">Causal episode snapshots — click any card for Time Machine</h3>' +
                  (asOfEpisode ? '<button type="button" class="btn-sec" data-tm-clear="1">Return to today</button>' : '<span class="mono tx3" style="font-size:11.5px">filtered model state on the day (zero hindsight)</span>') +
                  '</div><div class="grid">' +
                  pDet.episodes
                    .map(function (ep, idx) {
                      var isSel = asOfEpisode && asOfEpisode.date === ep.date;
                      return (
                        '<button type="button" class="mini-card card-click" data-ep-idx="' +
                        idx +
                        '" style="text-align:left;cursor:pointer;width:100%' +
                        (isSel ? ";border-color:var(--chop)" : "") +
                        '"><div class="mono tx3" style="font-size:11px">' +
                        esc(ep.date) +
                        (isSel ? " · active" : "") +
                        '</div><div style="font-weight:500;margin:2px 0 6px">' +
                        esc(ep.label) +
                        "</div>" +
                        regimePill(ep.regime) +
                        '<div class="mono tx2" style="font-size:12px;margin-top:6px">prob ' +
                        Math.round((ep.regime_prob || 0) * 100) +
                        "% · risk " +
                        Math.round((ep.change_risk_5d || 0) * 100) +
                        "% · siren " +
                        Math.round(ep.anomaly_pct || 0) +
                        "</div></button>"
                      );
                    })
                    .join("") +
                  "</div></div>"
                : "";

            var anatRows = (pDet.anatomy || [])
              .map(function (r) {
                return (
                  "<tr><td>" +
                  regimePill(r.regime) +
                  '</td><td class="num">' +
                  r.days +
                  '</td><td class="num">' +
                  num(r.share, 1) +
                  '</td><td class="num">' +
                  num(r.mean_run, 0) +
                  '</td><td class="num">' +
                  num(r.ann_vol, 1) +
                  '</td><td class="num">' +
                  (r.mean_ret_bp >= 0 ? "+" : "") +
                  num(r.mean_ret_bp, 1) +
                  '</td><td class="num">' +
                  num(r.worst_dd, 1) +
                  "</td></tr>"
                );
              })
              .join("");

            var loudRows = (pDet.loudest || [])
              .map(function (r) {
                return (
                  '<tr><td class="mono">' +
                  esc(r.date) +
                  "</td><td>" +
                  regimePill(r.regime) +
                  '</td><td class="num">' +
                  num(r.score, 2) +
                  '</td><td class="num">' +
                  num(r.pct, 1) +
                  "</td></tr>"
                );
              })
              .join("");

            // Cross-pair siren comparison strip for the active universe
            var crossSiren = uOv.order
              .map(function (code) {
                var m = uOv.pairs[code];
                var sp = Math.round(m.anomaly_pct || 0);
                var scol = sp > 98 ? pal.crisis : sp >= 90 ? pal.chop : pal.tx2;
                return (
                  '<div style="margin-bottom:6px"><div class="kv" style="font-size:12px"><span>' +
                  (code === curPair ? "<strong>" + esc(m.label) + "</strong>" : esc(m.label)) +
                  " " +
                  regimePill(m.regime) +
                  '</span><span class="mono">' +
                  sp +
                  '/100</span></div><div class="bar-track"><div style="width:' +
                  Math.max(2, Math.min(100, sp)) +
                  "%;background:" +
                  esc(scol) +
                  '"></div></div></div>'
                );
              })
              .join("");

            var band =
              pOv.risk_lo !== null && pOv.risk_hi !== null
                ? Math.round(pOv.risk_lo * 100) + "–" + Math.round(pOv.risk_hi * 100) + "%"
                : "—";
            var ret20Txt =
              pOv.ret_20d_pct !== null && pOv.ret_20d_pct !== undefined
                ? (pOv.ret_20d_pct >= 0 ? "+" : "") + num(pOv.ret_20d_pct, 2) + "%"
                : "—";

            root.innerHTML =
              '<div class="ctrl-row"><div class="seg-group">' +
              uniBtns +
              '</div><div class="seg-group">' +
              pairBtns +
              "</div></div>" +
              tmBanner +
              '<div class="two-col"><div class="card"><div style="display:flex;gap:16px;align-items:center;justify-content:center;flex-wrap:wrap"><div style="width:148px;max-width:100%;flex:0 0 148px;display:flex;justify-content:center"><canvas id="pairs-orb" aria-label="Regime orb"></canvas></div><div style="flex:1 1 210px;min-width:min(210px,100%)"><div class="kv" style="flex-wrap:wrap;gap:6px 10px;margin-bottom:6px"><strong style="font-size:19px">' +
              esc(pOv.label) +
              "</strong>" +
              regimePill(activeRegime) +
              '</div><div class="tx3" style="font-size:13px;margin-bottom:8px">' +
              esc(GLOSS[activeRegime] || "") +
              '</div><div class="kv"><span>confidence</span><span class="mono">' +
              Math.round((activeProb || 0) * 100) +
              '%</span></div><div class="kv"><span>day of regime</span><span class="mono">' +
              (asOfEpisode ? esc(asOfEpisode.date) : pOv.days_in_regime) +
              '</span></div><div class="kv"><span>20-day move</span><span class="mono">' +
              esc(ret20Txt) +
              '</span></div><div class="kv" style="flex-wrap:wrap;gap:4px 10px"><span>5-day change risk</span><span class="mono">' +
              Math.round((activeRisk || 0) * 100) +
              "% (band " +
              band +
              ')</span></div><div class="kv"><span>consensus</span><span class="mono">' +
              (pOv.agreement !== null ? pOv.agreement + "/3" : "—") +
              '</span></div><div class="kv" style="flex-wrap:wrap;gap:4px 10px"><span>top drivers</span><span class="mono tx2">' +
              esc((pOv.top_drivers || []).join(", ") || "—") +
              '</span></div></div></div></div><div class="card"><h3>What the numbers say</h3><p class="tx2" style="margin:0;font-size:14.5px;line-height:1.6">' +
              esc((pOv.narration && pOv.narration.text) || "No narration available.") +
              '</p><div class="mono tx3" style="font-size:11.5px;margin-top:10px">' +
              esc((pOv.narration && pOv.narration.source) || "template") +
              " · " +
              esc((pOv.narration && pOv.narration.generated_at) || uOv.data_through) +
              '</div></div></div><div class="card" style="margin-top:16px"><div class="kv" style="flex-wrap:wrap;gap:10px;margin-bottom:10px"><strong>' +
              esc(pOv.label) +
              " — close with filtered regime bands" +
              (asOfEpisode ? " (as of " + esc(asOfEpisode.date) + ")" : "") +
              '</strong><div class="seg-group">' +
              ["1y", "3y", "max"]
                .map(function (rg) {
                  return (
                    '<button type="button" class="seg' +
                    (!replayOn && curRange === rg ? " active" : "") +
                    '" data-range="' +
                    rg +
                    '">' +
                    rg +
                    "</button>"
                  );
                })
                .join("") +
              '<button type="button" class="seg' +
              (showMarkers ? " active" : "") +
              '" id="pairs-markers-btn">CB events</button>' +
              '<button type="button" class="seg' +
              (replayOn ? " active" : "") +
              '" id="pairs-replay-btn">' +
              (replayOn ? "Stop replay" : "▶ Replay last year") +
              '</button></div></div><canvas id="pairs-chart"></canvas><div class="mono tx3" id="pairs-status" style="font-size:11.5px;margin-top:6px">Faint tint + baseline ribbon = filtered HMM regime (no hindsight)' +
              (showMarkers ? ' · <span class="crisis">◆</span> SNB · <span class="trend">●</span> ECB · <span class="chop">■</span> FOMC · <span class="calm">▲</span> BoE' : "") +
              "</div></div>" +
              epHtml +
              '<div class="two-col" style="margin-top:16px"><div class="card scroll"><h3>Out-of-sample regime anatomy (since ' +
              esc(pDet.oos_start) +
              ')</h3><table><thead><tr><th>regime</th><th class="num">days</th><th class="num">share %</th><th class="num">mean run</th><th class="num">ann vol %</th><th class="num">mean ret bp</th><th class="num">worst dd %</th></tr></thead><tbody>' +
              anatRows +
              '</tbody></table></div><div class="card"><h3>Anomaly siren · ' +
              esc(pOv.label) +
              "</h3>" +
              sirenRingSVG(activeSiren, pOv.label) +
              sparkSVG(pDet.siren_spark, pal.chop, 360, 44) +
              '<h3 style="margin-top:16px">Cross-pair siren · ' +
              esc(uOv.label) +
              "</h3>" +
              crossSiren +
              '<h3 style="margin-top:16px">Loudest days in history</h3><div class="scroll"><table><thead><tr><th>date</th><th>regime</th><th class="num">score</th><th class="num">pct</th></tr></thead><tbody>' +
              loudRows +
              "</tbody></table></div></div></div>";

            stopOrb = startOrbCanvas(
              document.getElementById("pairs-orb"),
              activeRegime,
              activeRisk,
              activeSiren
            );

            var chartCanvas = document.getElementById("pairs-chart");
            var stEl = document.getElementById("pairs-status");
            if (replayOn && pDet.replay && pDet.replay.length > 5) {
              var rDates = pDet.replay.map(function (x) { return x[0]; });
              var rCloses = pDet.replay.map(function (x) { return x[1]; });
              var step = 2;
              function drawReplayFrame(curStep) {
                var clamped = Math.max(2, Math.min(curStep, rDates.length));
                var rIdx = pDet.replay[Math.min(clamped - 1, pDet.replay.length - 1)][2];
                drawPriceBandsChart(chartCanvas, rDates, rCloses, pDet.runs, {
                  logScale: pDet.log_scale,
                  limit: clamped,
                  endDotColor: pal[REGIMES[rIdx]] || pal.calm,
                  markers: showMarkers ? meta.markers : null,
                });
                if (stEl) stEl.textContent = "Replaying published causal record: " + rDates[Math.min(clamped - 1, rDates.length - 1)];
              }
              redrawPairsChart = function () {
                drawReplayFrame(step > rDates.length ? rDates.length : step);
              };
              function tickReplay() {
                if (gen !== mountGen || mySeq !== renderSeq) {
                  if (replayTimer) {
                    clearInterval(replayTimer);
                    replayTimer = null;
                  }
                  return;
                }
                drawReplayFrame(step);
                step++;
                if (step > rDates.length) {
                  clearInterval(replayTimer);
                  replayTimer = null;
                }
              }
              if (reducedMotion()) {
                step = rDates.length;
                drawReplayFrame(step);
              } else {
                tickReplay();
                replayTimer = setInterval(tickReplay, 55);
              }
            } else {
              var dArr = pDet.dates;
              var cArr = pDet.closes;
              var runsToDraw = pDet.runs;
              if (asOfEpisode) {
                var endIdx = dArr.length;
                for (var ei = 0; ei < dArr.length; ei++) {
                  if (dArr[ei] > asOfEpisode.date) {
                    endIdx = ei;
                    break;
                  }
                }
                dArr = dArr.slice(0, Math.max(2, endIdx));
                cArr = cArr.slice(0, Math.max(2, endIdx));
                runsToDraw = (pDet.runs || []).filter(function (rn) {
                  return rn[0] <= asOfEpisode.date;
                });
              }
              if (curRange !== "max") {
                var yrs = curRange === "1y" ? 1 : 3;
                var lastTs = Date.parse(dArr[dArr.length - 1]);
                var cutTs = lastTs - yrs * 365.25 * 86400 * 1000;
                var startIdx = 0;
                while (startIdx < dArr.length - 2 && Date.parse(dArr[startIdx]) < cutTs) startIdx++;
                dArr = dArr.slice(startIdx);
                cArr = cArr.slice(startIdx);
              }
              var staticOpts = {
                oosStart: pDet.oos_start,
                logScale: pDet.log_scale,
                markers: showMarkers ? meta.markers : null,
                asOfDate: asOfEpisode ? asOfEpisode.date : null,
              };
              redrawPairsChart = function () {
                drawPriceBandsChart(chartCanvas, dArr, cArr, runsToDraw, staticOpts);
              };
              redrawPairsChart();
            }

            root.querySelectorAll("[data-u]").forEach(function (b) {
              b.addEventListener("click", function () {
                curUni = b.getAttribute("data-u");
                curPair = ov.universes[curUni].order[0];
                replayOn = false;
                asOfEpisode = null;
                render();
              });
            });
            root.querySelectorAll("[data-p]").forEach(function (b) {
              b.addEventListener("click", function () {
                curPair = b.getAttribute("data-p");
                replayOn = false;
                asOfEpisode = null;
                render();
              });
            });
            root.querySelectorAll("[data-range]").forEach(function (b) {
              b.addEventListener("click", function () {
                curRange = b.getAttribute("data-range");
                replayOn = false;
                render();
              });
            });
            var mBtn = document.getElementById("pairs-markers-btn");
            if (mBtn) {
              mBtn.addEventListener("click", function () {
                showMarkers = !showMarkers;
                render();
              });
            }
            var repBtn = document.getElementById("pairs-replay-btn");
            if (repBtn) {
              repBtn.addEventListener("click", function () {
                replayOn = !replayOn;
                if (replayOn) asOfEpisode = null;
                render();
              });
            }
            root.querySelectorAll("[data-ep-idx]").forEach(function (b) {
              b.addEventListener("click", function () {
                var idx = Number(b.getAttribute("data-ep-idx"));
                var picked = pDet.episodes && pDet.episodes[idx];
                if (!picked) return;
                asOfEpisode = asOfEpisode && asOfEpisode.date === picked.date ? null : picked;
                replayOn = false;
                render();
              });
            });
            var tmReset = document.getElementById("pairs-tm-reset");
            if (tmReset) {
              tmReset.addEventListener("click", function () {
                asOfEpisode = null;
                render();
              });
            }
            root.querySelectorAll("[data-tm-clear]").forEach(function (b) {
              b.addEventListener("click", function () {
                asOfEpisode = null;
                render();
              });
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 5. TREASURY — INTERACTIVE EXPOSURE CALCULATOR + TRANCHE SCHEDULE
  // =========================================================================
  function initTreasury(gen) {
    var root = document.getElementById("treasury-calc");
    if (!root) return;
    fetchJSON("data/treasury.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        var tre = data.treasury || {};
        var dec = data.decision || {};
        if (!tre.pairs) return;
        var fx = tre.fx || {};
        var SYM = { EUR: "€", USD: "$", GBP: "£", CHF: "CHF " };
        var SUG = { EUR: "EURUSD", USD: "USDCHF", GBP: "GBPUSD", CHF: "USDCHF" };

        function convert(amount, ccy, home) {
          if (ccy === home) return amount;
          var key = ccy + home;
          if (fx[key]) return amount * fx[key];
          var inv = home + ccy;
          if (fx[inv]) return amount / fx[inv];
          var inUsd = ccy === "USD" ? amount : fx[ccy + "USD"] ? amount * fx[ccy + "USD"] : fx["USD" + ccy] ? amount / fx["USD" + ccy] : amount;
          return home === "USD" ? inUsd : fx["USD" + home] ? inUsd * fx["USD" + home] : fx[home + "USD"] ? inUsd / fx[home + "USD"] : inUsd;
        }

        function roundSig(x) {
          if (!x || !isFinite(x)) return 0;
          var mag = Math.pow(10, Math.floor(Math.log10(Math.abs(x))) - 2);
          return Math.round(x / mag) * mag;
        }

        var state = { amount: 800000, ccy: "EUR", pair: "EURUSD", weeks: 1, home: "CHF", level: "99", tol: "balanced" };

        function update() {
          var d = tre.pairs[state.pair];
          if (!d) return;
          var reg = d.current_regime;
          var cell = d.table[reg];
          var scale = Math.sqrt(state.weeks);
          var varMove = cell["var_" + state.level] * scale;
          var esMove = cell["es_" + state.level] * scale;
          var homeAmt = convert(state.amount, state.ccy, state.home);
          var varHome = roundSig(homeAmt * varMove);
          var esHome = roundSig(homeAmt * esMove);
          var es1w = roundSig(homeAmt * cell.es_99);
          var lcls = d.light === "hedge" ? "crisis" : d.light === "wait" ? "calm" : "chop";

          var outEl = document.getElementById("tre-output");
          if (!outEl) return;
          var anyFallback = false;
          var rowsHtml = REGIMES.map(function (r) {
            var c = d.table[r];
            if (c.fallback) anyFallback = true;
            var riskH = roundSig(homeAmt * c["es_" + state.level] * scale);
            return (
              "<tr><td>" +
              regimePill(r) +
              (r === reg ? " ·" : "") +
              (c.fallback ? " *" : "") +
              '</td><td class="num">' +
              c.n +
              '</td><td class="num">' +
              (c.var_95 * 100).toFixed(1) +
              '%</td><td class="num">' +
              (c.es_95 * 100).toFixed(1) +
              '%</td><td class="num">' +
              (c.var_99 * 100).toFixed(1) +
              '%</td><td class="num">' +
              (c.es_99 * 100).toFixed(1) +
              '%</td><td class="num">' +
              fmtInt(riskH) +
              "</td></tr>"
            );
          }).join("");

          if (d.unconditional) {
            var uRow = d.unconditional;
            var uRiskH = roundSig(homeAmt * uRow["es_" + state.level] * scale);
            rowsHtml +=
              '<tr style="border-top:1px solid var(--line-hex)"><td><strong>All regimes (unconditional)</strong></td><td class="num">' +
              uRow.n +
              '</td><td class="num">' +
              (uRow.var_95 * 100).toFixed(1) +
              '%</td><td class="num">' +
              (uRow.es_95 * 100).toFixed(1) +
              '%</td><td class="num">' +
              (uRow.var_99 * 100).toFixed(1) +
              '%</td><td class="num">' +
              (uRow.es_99 * 100).toFixed(1) +
              '%</td><td class="num"><strong>' +
              fmtInt(uRiskH) +
              "</strong></td></tr>";
          }

          var fallbackNote = anyFallback
            ? '<p class="tx3" style="font-size:12px;margin:10px 0 0">* Sparse regime (&lt; ' +
              esc(tre.min_windows || 30) +
              " train windows): conservatively falls back to the unconditional distribution.</p>"
            : '<p class="tx3" style="font-size:12px;margin:10px 0 0">Unconditional row shows the whole train-era distribution regardless of regime; sparse regimes (&lt; ' +
              esc(tre.min_windows || 30) +
              " windows) fall back to it.</p>";

          var inp = d.inputs || {};
          var thr = tre.thresholds || {};
          var bandW =
            inp.risk_lo !== null && inp.risk_lo !== undefined && inp.risk_hi !== null && inp.risk_hi !== undefined
              ? num(inp.risk_hi - inp.risk_lo, 2)
              : "—";
          var lightGuideHtml =
            '<div class="two-col" style="margin-top:16px">' +
            '<div class="card"><h3>What the light means</h3>' +
            '<div style="display:flex;flex-direction:column;gap:8px;font-size:13.5px">' +
            '<div><span class="pill"><span class="dot bg-crisis"></span><strong class="crisis">HEDGE</strong></span> — <span class="tx2">Elevated regime risk, crisis conditions, or high 5-day change risk with a narrow conformal band. Waiting carries disproportionate tail risk.</span></div>' +
            '<div><span class="pill"><span class="dot bg-chop"></span><strong class="chop">LADDER</strong></span> — <span class="tx2">Mixed signal, wide conformal band, or a scheduled central-bank / macro event within ' +
            esc(thr.event_window_days || 5) +
            ' trading days. Split exposure into tranches over the horizon.</span></div>' +
            '<div><span class="pill"><span class="dot bg-calm"></span><strong class="calm">WAIT</strong></span> — <span class="tx2">Calm or trend regime, low change risk with tight band, no nearby scheduled storm, and model consensus quiet.</span></div>' +
            "</div></div>" +
            '<div class="card"><h3>Inputs the rule saw</h3>' +
            '<div class="kv" style="flex-wrap:wrap;gap:4px 10px"><span>5-day change risk</span><span class="mono">' +
            num(inp.change_risk_5d, 3) +
            " (low ≤ " +
            num(thr.low_risk, 2) +
            ", high ≥ " +
            num(thr.high_risk, 2) +
            ")</span></div>" +
            '<div class="kv" style="flex-wrap:wrap;gap:4px 10px;margin-top:5px"><span>90% conformal band</span><span class="mono">' +
            num(inp.risk_lo, 2) +
            "–" +
            num(inp.risk_hi, 2) +
            " (width " +
            bandW +
            ", narrow ≤ " +
            num(thr.narrow, 2) +
            ")</span></div>" +
            '<div class="kv" style="flex-wrap:wrap;gap:4px 10px;margin-top:5px"><span>model agreement</span><span class="mono">' +
            esc(inp.consensus_text || (inp.agreement !== undefined ? inp.agreement + "/3" : "—")) +
            "</span></div>" +
            '<div class="kv" style="flex-wrap:wrap;gap:4px 10px;margin-top:5px"><span>next scheduled event</span><span class="mono">' +
            esc(inp.next_event ? inp.next_event + " in " + inp.days_to_next_event + "d" : "none within window") +
            " (window ≤ " +
            esc(thr.event_window_days || 5) +
            "d)</span></div>" +
            '<p class="tx3" style="font-size:11.5px;margin:10px 0 0">Thresholds calibrated on ' +
            esc(thr.risk_source || "train-era percentiles") +
            ". Deterministic rule — no direction modelled.</p></div></div>";

          var decRow = dec.pairs && dec.pairs[state.pair] && dec.pairs[state.pair][state.tol];
          var schedHtml = "";
          if (decRow) {
            var hKey = state.weeks <= 1 ? "1" : state.weeks <= 2 ? "2" : state.weeks <= 4 ? "4" : state.weeks <= 8 ? "8" : "12";
            var tr = (decRow.schedule_by_horizon && decRow.schedule_by_horizon[hKey]) || [];
            schedHtml =
              '<div class="card" style="margin-top:16px"><h3>Deterministic tranche ladder (' +
              esc(state.tol) +
              " tolerance · target cover " +
              Math.round(decRow.hedge_ratio * 100) +
              '%)</h3><div class="grid">' +
              tr
                .map(function (t) {
                  return (
                    '<div class="mini-card"><div class="mono tx3" style="font-size:11px">Week ' +
                    t.week +
                    '</div><div class="mono" style="font-size:20px;font-weight:500">' +
                    Math.round(t.fraction * 100) +
                    '%</div><div class="mono tx2" style="font-size:12px">' +
                    esc(state.home) +
                    " " +
                    fmtInt(homeAmt * t.fraction) +
                    "</div></div>"
                  );
                })
                .join("") +
              '</div><p class="tx3" style="font-size:12px;margin:10px 0 0">' +
              esc(dec.disclosure || "") +
              "</p></div>";
          }

          outEl.innerHTML =
            '<div class="two-col" style="margin-top:14px"><div class="card"><h3>The light · ' +
            esc(state.pair) +
            '</h3><div style="display:flex;align-items:center;gap:12px;margin-bottom:8px"><span class="dot bg-' +
            lcls +
            '" style="width:18px;height:18px"></span><span class="' +
            lcls +
            '" style="font-family:var(--disp);font-size:32px;font-weight:500">' +
            esc(d.light.toUpperCase()) +
            '</span></div><p class="tx2" style="margin:0 0 10px;font-size:14px">' +
            esc(d.light_reason) +
            '</p><div class="kv" style="flex-wrap:wrap;gap:6px 10px"><span>regime</span><span>' +
            regimePill(reg) +
            ' <span class="mono">' +
            Math.round((d.regime_prob || 0) * 100) +
            "% · day " +
            d.days_in_regime +
            '</span></span></div></div><div class="card"><h3>Cost of waiting</h3><div class="kpi-row"><div class="mini-card"><div class="mlabel">VaR ' +
            state.level +
            "% · " +
            state.weeks +
            ' wk</div><div class="mval mono">' +
            esc(state.home) +
            " " +
            fmtInt(varHome) +
            '</div><div class="tx3 mono" style="font-size:11.5px">' +
            (varMove * 100).toFixed(1) +
            '% of exposure</div></div><div class="mini-card"><div class="mlabel">ES ' +
            state.level +
            "% · " +
            state.weeks +
            ' wk</div><div class="mval mono ' +
            lcls +
            '">' +
            esc(state.home) +
            " " +
            fmtInt(esHome) +
            '</div><div class="tx3 mono" style="font-size:11.5px">' +
            (esMove * 100).toFixed(1) +
            '% of exposure</div></div><div class="mini-card"><div class="mlabel">exposure in ' +
            esc(state.home) +
            '</div><div class="mval mono">' +
            esc(state.home) +
            " " +
            fmtInt(roundSig(homeAmt)) +
            '</div><div class="tx3 mono" style="font-size:11.5px">' +
            esc(SYM[state.ccy]) +
            fmtInt(state.amount) +
            '</div></div></div><p style="margin:12px 0 0;font-weight:500">Waiting 1 more week on ' +
            esc(SYM[state.ccy]) +
            fmtInt(state.amount) +
            " risks ≈ " +
            esc(state.home) +
            " " +
            fmtInt(es1w) +
            " at the 99% ES level (regime: " +
            esc(reg) +
            ").</p></div></div>" +
            schedHtml +
            '<div class="card scroll" style="margin-top:16px"><h3>1-week move by regime — ' +
            esc(state.pair) +
            " (train era ≤ " +
            esc(tre.train_end) +
            ')</h3><table><thead><tr><th>regime</th><th class="num">n windows</th><th class="num">VaR 95</th><th class="num">ES 95</th><th class="num">VaR 99</th><th class="num">ES 99</th><th class="num">ES ' +
            state.level +
            "% (" +
            esc(state.home) +
            ", " +
            state.weeks +
            " wk)</th></tr></thead><tbody>" +
            rowsHtml +
            "</tbody></table>" +
            fallbackNote +
            "</div>" +
            lightGuideHtml;
        }

        root.innerHTML =
          '<div class="card"><h3>Exposure calculator (runs locally in your browser)</h3><div class="form-grid">' +
          '<label>Exposure amount<input id="t-amt" type="number" min="1000" step="50000" value="800000"></label>' +
          '<label>Currency<select id="t-ccy"><option>EUR</option><option>USD</option><option>GBP</option><option>CHF</option></select></label>' +
          '<label>Pair proxy<select id="t-pair">' +
          Object.keys(tre.pairs)
            .map(function (p) {
              return "<option>" + esc(p) + "</option>";
            })
            .join("") +
          '</select></label><label>Horizon: <span id="t-wk-lbl" class="mono">1</span> wk<input id="t-wk" type="range" min="1" max="12" value="1"></label>' +
          '<label>Home currency<select id="t-home"><option>CHF</option><option>EUR</option><option>USD</option><option>GBP</option></select></label>' +
          '<label>Level<select id="t-lvl"><option value="99">99%</option><option value="95">95%</option></select></label>' +
          '<label>Tolerance<select id="t-tol"><option value="conservative">conservative</option><option value="balanced" selected>balanced</option><option value="aggressive">aggressive</option></select></label>' +
          '</div></div><div id="tre-output"></div>';

        document.getElementById("t-amt").addEventListener("input", function (e) {
          state.amount = Math.max(1000, Number(e.target.value) || 1000);
          update();
        });
        document.getElementById("t-ccy").addEventListener("change", function (e) {
          state.ccy = e.target.value;
          if (SUG[state.ccy] && tre.pairs[SUG[state.ccy]]) {
            state.pair = SUG[state.ccy];
            document.getElementById("t-pair").value = state.pair;
          }
          update();
        });
        document.getElementById("t-pair").addEventListener("change", function (e) {
          state.pair = e.target.value;
          update();
        });
        document.getElementById("t-wk").addEventListener("input", function (e) {
          state.weeks = Number(e.target.value) || 1;
          document.getElementById("t-wk-lbl").textContent = String(state.weeks);
          update();
        });
        document.getElementById("t-home").addEventListener("change", function (e) {
          state.home = e.target.value;
          update();
        });
        document.getElementById("t-lvl").addEventListener("change", function (e) {
          state.level = e.target.value;
          update();
        });
        document.getElementById("t-tol").addEventListener("change", function (e) {
          state.tol = e.target.value;
          update();
        });
        update();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 6. STORMS — FULL REPLAYS + 3-PANEL CHART + DAY-BY-DAY TABLE
  // =========================================================================
  function initStorms(gen) {
    var root = document.getElementById("storms-app");
    if (!root) return;
    fetchJSON("data/storms.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        if (!data.order || !data.order.length) return;
        var cur = data.order[0];
        var pal = palette();

        function drawStormPanels(canvas, entry) {
          if (!canvas || !entry) return;
          var sz = setupCanvas(canvas, 440, { mobileHeight: 368 });
          var ctx = sz.ctx;
          var w = sz.w;
          var h = sz.h;
          var compact = sz.compact;
          var rows = entry.rows || [];
          if (rows.length < 2) return;
          ctx.clearRect(0, 0, w, h);
          var padL = compact ? 44 : 54;
          var padR = compact ? 10 : 16;
          var pw = w - padL - padR;
          var n = rows.length;
          function xAt(i) {
            return padL + (i * pw) / (n - 1);
          }

          var topPad = 12;
          var botPad = compact ? 22 : 24;
          var gap = compact ? 12 : 15;
          var avail = h - topPad - botPad - gap * 2;
          var h0 = Math.round(avail * 0.47);
          var h1 = Math.round(avail * 0.27);
          var h2 = avail - h0 - h1;
          var panels = [
            { y0: topPad, h: h0, label: "close" },
            { y0: topPad + h0 + gap, h: h1, label: "risk %" },
            { y0: topPad + h0 + gap + h1 + gap, h: h2, label: "siren" },
          ];

          // Regime tints across all 3 panels
          for (var i = 0; i < n; i++) {
            var x0 = xAt(i) - pw / (2 * n);
            var x1 = xAt(i) + pw / (2 * n);
            var col = pal[rows[i].regime] || pal.calm;
            panels.forEach(function (pn) {
              ctx.fillStyle = hexToRgba(col, 0.11);
              ctx.fillRect(Math.max(padL, x0), pn.y0, Math.min(w - padR, x1) - Math.max(padL, x0), pn.h);
            });
            ctx.fillStyle = col;
            ctx.fillRect(Math.max(padL, x0), panels[0].y0 + panels[0].h - 4, Math.min(w - padR, x1) - Math.max(padL, x0), 4);
          }

          // Event dotted line
          if (entry.event_date) {
            var eIdx = rows.findIndex(function (r) { return r.date >= entry.event_date; });
            if (eIdx >= 0) {
              ctx.save();
              ctx.setLineDash([2, 3]);
              ctx.strokeStyle = pal.tx2;
              ctx.beginPath();
              ctx.moveTo(xAt(eIdx), topPad - 2);
              ctx.lineTo(xAt(eIdx), panels[2].y0 + panels[2].h + 2);
              ctx.stroke();
              ctx.restore();
            }
          }

          // Panel 1: close
          var closes = rows.map(function (r) { return r.close; }).filter(function (v) { return v !== null; });
          var cMin = Math.min.apply(null, closes);
          var cMax = Math.max.apply(null, closes);
          var cSpan = cMax - cMin || 1;
          ctx.strokeStyle = pal.tx1;
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          rows.forEach(function (r, idx) {
            if (r.close === null) return;
            var y = panels[0].y0 + panels[0].h - ((r.close - cMin) / cSpan) * (panels[0].h - 14) - 7;
            if (idx === 0) ctx.moveTo(xAt(idx), y);
            else ctx.lineTo(xAt(idx), y);
          });
          ctx.stroke();

          // Panel 2: change risk % + 90% conformal band shading + 0.22 threshold
          var hasBand = rows.some(function (r) { return r.lo !== null && r.lo !== undefined && r.hi !== null && r.hi !== undefined; });
          if (hasBand) {
            ctx.fillStyle = hexToRgba(pal.trend, 0.16);
            ctx.beginPath();
            rows.forEach(function (r, idx) {
              var hi = Math.max(0, Math.min(1, r.hi != null ? r.hi : r.risk || 0));
              var y = panels[1].y0 + panels[1].h * (1 - hi);
              if (idx === 0) ctx.moveTo(xAt(idx), y);
              else ctx.lineTo(xAt(idx), y);
            });
            for (var bi = n - 1; bi >= 0; bi--) {
              var lo = Math.max(0, Math.min(1, rows[bi].lo != null ? rows[bi].lo : rows[bi].risk || 0));
              ctx.lineTo(xAt(bi), panels[1].y0 + panels[1].h * (1 - lo));
            }
            ctx.closePath();
            ctx.fill();
          }
          var thrY = panels[1].y0 + panels[1].h * (1 - (entry.threshold || 0.22));
          ctx.save();
          ctx.setLineDash([4, 4]);
          ctx.strokeStyle = pal.tx3;
          ctx.beginPath();
          ctx.moveTo(padL, thrY);
          ctx.lineTo(w - padR, thrY);
          ctx.stroke();
          ctx.restore();
          ctx.strokeStyle = pal.trend;
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          rows.forEach(function (r, idx) {
            var y = panels[1].y0 + panels[1].h * (1 - Math.max(0, Math.min(1, r.risk || 0)));
            if (idx === 0) ctx.moveTo(xAt(idx), y);
            else ctx.lineTo(xAt(idx), y);
          });
          ctx.stroke();

          // Panel 3: siren pct + 98 line
          var s98Y = panels[2].y0 + panels[2].h * (1 - 0.98);
          ctx.save();
          ctx.setLineDash([4, 4]);
          ctx.strokeStyle = pal.tx3;
          ctx.beginPath();
          ctx.moveTo(padL, s98Y);
          ctx.lineTo(w - padR, s98Y);
          ctx.stroke();
          ctx.restore();
          ctx.strokeStyle = pal.crisis;
          ctx.lineWidth = 1.4;
          ctx.beginPath();
          rows.forEach(function (r, idx) {
            var y = panels[2].y0 + panels[2].h * (1 - Math.max(0, Math.min(100, r.siren || 0)) / 100);
            if (idx === 0) ctx.moveTo(xAt(idx), y);
            else ctx.lineTo(xAt(idx), y);
          });
          ctx.stroke();

          // Labels
          ctx.fillStyle = pal.tx3;
          ctx.font = (compact ? "10px " : "11px ") + pal.mono;
          ctx.textAlign = "right";
          ctx.fillText(fmtAxisNum(cMax, compact), padL - 5, panels[0].y0 + 11);
          ctx.fillText(fmtAxisNum(cMin, compact), padL - 5, panels[0].y0 + panels[0].h - 4);
          ctx.fillText("100%", padL - 5, panels[1].y0 + 10);
          ctx.fillText("0%", padL - 5, panels[1].y0 + panels[1].h);
          ctx.fillText("100", padL - 5, panels[2].y0 + 10);
          ctx.fillText("0", padL - 5, panels[2].y0 + panels[2].h);
          ctx.textAlign = "left";
          panels.forEach(function (pn) {
            ctx.fillText(pn.label, padL + 4, pn.y0 + 10);
          });
          var spanDays = Math.max(1, (Date.parse(rows[n - 1].date) - Date.parse(rows[0].date)) / 86400000);
          var ticks = compact ? 2 : 4;
          for (var t = 0; t <= ticks; t++) {
            var ti = Math.round(((n - 1) * t) / ticks);
            ctx.textAlign = t === 0 ? "left" : t === ticks ? "right" : "center";
            ctx.fillText(formatAxisDate(rows[ti].date, compact, spanDays), xAt(ti), h - 6);
          }
        }

        onViewportResize(gen, function () {
          var c = document.getElementById("storm-canvas");
          if (c && data.storms[cur]) drawStormPanels(c, data.storms[cur]);
        });

        function render() {
          var e = data.storms[cur];
          var st = e.storyline || {};
          var btns = data.order
            .map(function (k) {
              return (
                '<button type="button" class="seg' +
                (k === cur ? " active" : "") +
                '" data-storm="' +
                esc(k) +
                '">' +
                esc(data.storms[k].title) +
                " · " +
                esc(data.storms[k].pair) +
                "</button>"
              );
            })
            .join("");

          var lag = st.alarm_to_flip_days === null || st.alarm_to_flip_days === undefined ? "—" : (st.alarm_to_flip_days >= 0 ? "+" : "") + st.alarm_to_flip_days + " d";
          var proseHtml = (e.prose || [])
            .map(function (sec) {
              return '<div style="margin-bottom:12px"><strong>' + esc(sec.heading) + '</strong><p class="tx2" style="margin:4px 0 0;font-size:13.5px">' + esc(sec.text) + "</p></div>";
            })
            .join("");
          var rowsHtml = (e.rows || [])
            .map(function (r) {
              var b = r.lo !== null && r.hi !== null ? Math.round(r.lo * 100) + "–" + Math.round(r.hi * 100) + "%" : "—";
              return (
                '<tr><td class="mono">' +
                esc(r.date) +
                "</td><td>" +
                regimePill(r.regime) +
                '</td><td class="num">' +
                num(r.prob, 2) +
                '</td><td class="num">' +
                Math.round((r.risk || 0) * 100) +
                '%</td><td class="num tx3">' +
                b +
                '</td><td class="num">' +
                Math.round(r.siren || 0) +
                '</td><td class="mono tx3">' +
                esc(r.votes || "—") +
                "</td></tr>"
              );
            })
            .join("");

          var howToReadHtml =
            '<div class="card" style="margin-top:16px"><h3>How to read this page</h3>' +
            '<p class="tx2" style="margin:0 0 8px;font-size:13.5px">Every row above was produced by truncating market history to that exact trading day and running the real frozen causal scoring path — no future closes, no hindsight smoothing. Panel 1 shows close price over filtered HMM regime bands; Panel 2 shows 5-day transition risk with its shaded 90% split-conformal band and the 0.22 alarm threshold; Panel 3 shows the MLP autoencoder anomaly siren with the 98th-percentile alert line.</p>' +
            '<p class="tx3" style="margin:0;font-size:12.5px">Honest misses stay on display: sudden unscheduled policy shocks (like January 2015 SNB) have no pre-event signature in daily FX returns, so the alarm fires only on the shock day itself.</p></div>';

          root.innerHTML =
            '<div class="seg-group" style="margin-bottom:14px">' +
            btns +
            '</div><div class="card" style="border-color:var(--chop);margin-bottom:14px"><strong class="chop">' +
            esc(e.causal_note) +
            '</strong><p class="tx2" style="margin:4px 0 0;font-size:13.5px">' +
            esc(e.selection_rule) +
            ' Every row was computed from prices truncated at that day. <a href="proof.html">See the live hash-chained record →</a></p></div>' +
            '<div class="kpi-row" style="margin-bottom:14px">' +
            '<div class="card"><h3>First alarm</h3><div class="mono chop" style="font-size:20px">' + esc(st.first_alarm || "none") + '</div><div class="tx3 mono" style="font-size:12px">risk ≥ ' + num(e.threshold, 2) + "</div></div>" +
            '<div class="card"><h3>First crisis day</h3><div class="mono crisis" style="font-size:20px">' + esc(st.first_crisis || "none") + '</div><div class="tx3 mono" style="font-size:12px">' + (st.n_crisis_days || 0) + " of " + (st.n_days || 0) + " days</div></div>" +
            '<div class="card"><h3>Alarm → flip</h3><div class="mono" style="font-size:20px">' + esc(lag) + '</div><div class="tx3" style="font-size:12px">trading days</div></div>' +
            '<div class="card"><h3>Peak siren</h3><div class="mono crisis" style="font-size:20px">' + Math.round(st.peak_siren_pct || 0) + '</div><div class="tx3 mono" style="font-size:12px">' + esc(st.peak_siren || "—") + " · " + (st.n_loud_days || 0) + " days ≥ 98</div></div>" +
            '</div><div class="card"><div class="kv" style="flex-wrap:wrap;gap:6px 10px;margin-bottom:8px"><strong>' +
            esc(e.pair) +
            " — " +
            esc(e.title) +
            '</strong><span class="tx3 mono" style="font-size:12px">dotted: ' +
            esc(e.event_label || e.event_date || "") +
            ' · shaded: 90% conformal band</span></div><canvas id="storm-canvas"></canvas></div><div class="two-col" style="margin-top:16px"><div class="card"><h3>What the radar showed</h3>' +
            (proseHtml || '<p class="tx2">Day-by-day causal reconstruction from frozen models.</p>') +
            '</div><div class="card scroll"><h3>Day by day</h3><table><thead><tr><th>date</th><th>regime</th><th class="num">conf</th><th class="num">risk</th><th class="num">band</th><th class="num">siren</th><th>votes</th></tr></thead><tbody>' +
            rowsHtml +
            "</tbody></table></div></div>" +
            howToReadHtml;

          drawStormPanels(document.getElementById("storm-canvas"), e);
          root.querySelectorAll("[data-storm]").forEach(function (b) {
            b.addEventListener("click", function () {
              cur = b.getAttribute("data-storm");
              render();
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 7. PROOF — ROLLING COVERAGE CHART + IN-BROWSER SHA-256 VERIFIER
  // =========================================================================
  function initProof(gen) {
    var covCanvas = document.getElementById("proof-cov-canvas");
    var verifyBtn = document.getElementById("proof-verify-btn");
    var verifyOut = document.getElementById("proof-verify-out");
    if (!covCanvas && !verifyBtn) return;

    fetchJSON("data/proof.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        if (covCanvas && data.coverage && data.coverage.frozen_test && data.coverage.frozen_test.rolling) {
          var pts = data.coverage.frozen_test.rolling;
          if (pts.length >= 2) {
            function drawProofCoverage() {
              var canvasNow = document.getElementById("proof-cov-canvas") || covCanvas;
              if (!canvasNow) return;
              var pal = palette();
              var sz = setupCanvas(canvasNow, 220, { mobileHeight: 190 });
              var ctx = sz.ctx;
              var w = sz.w;
              var h = sz.h;
              var compact = sz.compact;
              ctx.clearRect(0, 0, w, h);
              var padL = compact ? 42 : 46;
              var padR = compact ? 10 : 14;
              var padT = 16;
              var padB = compact ? 24 : 28;
              var pw = w - padL - padR;
              var ph = h - padT - padB;
              function yAt(v) {
                return padT + ph * (1 - (Math.max(0.7, Math.min(1.0, v)) - 0.7) / 0.3);
              }
              ctx.strokeStyle = pal.grid;
              ctx.fillStyle = pal.tx3;
              ctx.font = (compact ? "10px " : "11px ") + pal.mono;
              ctx.textAlign = "right";
              [0.7, 0.8, 0.9, 1.0].forEach(function (lv) {
                var y = yAt(lv);
                ctx.beginPath();
                ctx.moveTo(padL, y);
                ctx.lineTo(w - padR, y);
                ctx.stroke();
                ctx.fillText(Math.round(lv * 100) + "%", padL - 5, y + 4);
              });
              ctx.save();
              ctx.setLineDash([4, 4]);
              ctx.strokeStyle = pal.tx2;
              ctx.beginPath();
              ctx.moveTo(padL, yAt(0.9));
              ctx.lineTo(w - padR, yAt(0.9));
              ctx.stroke();
              ctx.restore();
              ctx.strokeStyle = pal.trend;
              ctx.lineWidth = 1.6;
              ctx.beginPath();
              pts.forEach(function (pt, idx) {
                var x = padL + (idx * pw) / (pts.length - 1);
                var y = yAt(pt[1]);
                if (idx === 0) ctx.moveTo(x, y);
                else ctx.lineTo(x, y);
              });
              ctx.stroke();
              var spanDays = Math.max(1, (Date.parse(pts[pts.length - 1][0]) - Date.parse(pts[0][0])) / 86400000);
              var ticks = compact ? 2 : 4;
              ctx.fillStyle = pal.tx3;
              for (var k = 0; k <= ticks; k++) {
                var ti = Math.round(((pts.length - 1) * k) / ticks);
                var tx = padL + (ti * pw) / (pts.length - 1);
                ctx.textAlign = k === 0 ? "left" : k === ticks ? "right" : "center";
                ctx.fillText(formatAxisDate(pts[ti][0], compact, spanDays), tx, h - 7);
              }
            }
            drawProofCoverage();
            onViewportResize(gen, drawProofCoverage);
          }
        }

        if (verifyBtn && verifyOut) {
          var V1_FIELDS = [
            "anomaly_pct",
            "change_risk_5d",
            "date",
            "model_version",
            "pair",
            "recorded_at_utc",
            "regime",
          ];
          var V2_FIELDS = [
            "agreement",
            "anomaly_pct",
            "bocpd_p_change_5d",
            "bocpd_run_length",
            "change_risk_5d",
            "conformal_q",
            "correction_of",
            "date",
            "git_sha",
            "model_version",
            "p_calm",
            "p_chop",
            "p_crisis",
            "p_trend",
            "pair",
            "recorded_at_utc",
            "regime",
            "risk_hi",
            "risk_lo",
            "schema",
            "vote_bocpd",
            "vote_hmm",
            "vote_vol",
          ];
          function parseTopLevelRaw(line) {
            var map = {};
            var i = 0;
            var len = line.length;
            function skipWs() {
              while (i < len && /\s/.test(line[i])) i++;
            }
            function readString() {
              var start = i;
              i++; // opening quote
              while (i < len) {
                var ch = line[i++];
                if (ch === "\\") i++;
                else if (ch === '"') break;
              }
              return line.slice(start, i);
            }
            skipWs();
            if (line[i] !== "{") return map;
            i++;
            while (i < len) {
              skipWs();
              if (line[i] === "}") break;
              if (line[i] !== '"') break;
              var kRaw = readString();
              var k = JSON.parse(kRaw);
              skipWs();
              if (line[i] !== ":") break;
              i++;
              skipWs();
              var vRaw;
              if (line[i] === '"') {
                vRaw = readString();
              } else {
                var vs = i;
                while (i < len && line[i] !== "," && line[i] !== "}") i++;
                vRaw = line.slice(vs, i).trim();
              }
              map[k] = vRaw;
              skipWs();
              if (line[i] === ",") i++;
            }
            return map;
          }

          verifyBtn.addEventListener("click", function () {
            if (!window.crypto || !window.crypto.subtle) {
              verifyOut.textContent = "Web Crypto SHA-256 requires a secure context (HTTPS or localhost).";
              return;
            }
            verifyOut.textContent = "Fetching data/ledger.jsonl and recomputing SHA-256 chain…";
            fetch("data/ledger.jsonl", { cache: "no-cache" })
              .then(function (r) {
                if (!r.ok) throw new Error("HTTP " + r.status);
                return r.text();
              })
              .then(function (txt) {
                if (gen !== mountGen) return;
                var lines = txt.split("\n").filter(function (x) {
                  return x.trim().length > 0;
                });
                if (!lines.length) {
                  verifyOut.textContent = "Ledger file is empty.";
                  return;
                }
                var prev = "0".repeat(64);
                var idx = 0;
                var enc = new TextEncoder();
                function next() {
                  if (gen !== mountGen) return;
                  if (idx >= lines.length) {
                    var expected = data.head && data.head[0] ? data.head[0] : "";
                    var headOk = !expected || expected === prev;
                    verifyOut.innerHTML =
                      '<span class="' +
                      (headOk ? "calm" : "crisis") +
                      '">' +
                      (headOk ? "VALID" : "HEAD MISMATCH") +
                      "</span> · " +
                      lines.length +
                      " rows cryptographically verified (SHA-256) · head " +
                      esc(prev.slice(0, 16)) +
                      "…";
                    return;
                  }
                  var line = lines[idx];
                  var row = JSON.parse(line);
                  var claimedPrev = row.prev_hash === undefined ? prev : row.prev_hash;
                  var claimedHash = row.row_hash;
                  if (claimedPrev !== prev) {
                    verifyOut.innerHTML =
                      '<span class="crisis">BROKEN</span> at row ' + idx + " (prev_hash mismatch)";
                    return;
                  }
                  var rawMap = parseTopLevelRaw(line);
                  var fields = row.schema == null || row.schema === 1 ? V1_FIELDS : V2_FIELDS;
                  var parts = [];
                  for (var f = 0; f < fields.length; f++) {
                    var k = fields[f];
                    parts.push(JSON.stringify(k) + ": " + (Object.prototype.hasOwnProperty.call(rawMap, k) ? rawMap[k] : "null"));
                  }
                  var payload = "{" + parts.join(", ") + "}";
                  crypto.subtle
                    .digest("SHA-256", enc.encode(prev + "|" + payload))
                    .then(function (buf) {
                      var hex = Array.from(new Uint8Array(buf))
                        .map(function (b) {
                          return b.toString(16).padStart(2, "0");
                        })
                        .join("");
                      if (hex !== claimedHash) {
                        verifyOut.innerHTML =
                          '<span class="crisis">BROKEN</span> SHA-256 mismatch at row ' + idx;
                        return;
                      }
                      prev = claimedHash;
                      idx++;
                      next();
                    });
                }
                next();
              })
              .catch(function (err) {
                if (gen !== mountGen) return;
                verifyOut.textContent = "Could not load ledger.jsonl: " + err.message;
              });
          });
        }
        // Render Feature Drift, HMM Staleness, and Newest 15 Ledger Rows into #proof-extras
        var extrasEl = document.getElementById("proof-extras");
        if (!extrasEl) {
          var mainEl = document.querySelector("main");
          if (mainEl) {
            extrasEl = document.createElement("div");
            extrasEl.id = "proof-extras";
            mainEl.appendChild(extrasEl);
          }
        }
        if (extrasEl) {
          var dr = data.drift || {};
          var featMap = dr.features || {};
          var featRows = Object.keys(featMap)
            .map(function (fname) {
              var f = featMap[fname];
              var st = String(f.status || "stable");
              var stCls = st === "drifted" ? "crisis" : st === "watch" ? "chop" : "calm";
              return (
                '<tr><td class="mono">' +
                esc(fname) +
                '</td><td class="num">' +
                num(f.psi, 3) +
                '</td><td class="num tx3">' +
                num(f.train_p75, 3) +
                '</td><td class="num tx3">' +
                num(f.train_p95, 3) +
                '</td><td class="num">' +
                num(f.ks, 3) +
                '</td><td><span class="pill"><span class="dot bg-' +
                stCls +
                '"></span><span class="' +
                stCls +
                '">' +
                esc(st) +
                "</span></span></td></tr>"
              );
            })
            .join("");

          var hmmMap = dr.hmm || {};
          var hmmRows = Object.keys(hmmMap)
            .map(function (pair) {
              var h = hmmMap[pair];
              var stale = !!h.stale;
              var stCls = stale ? "crisis" : "calm";
              return (
                "<tr><td><strong>" +
                esc(pair) +
                '</strong></td><td class="num">' +
                num(h.recent_mean_loglik, 3) +
                '</td><td class="num tx3">' +
                num(h.train_p5, 3) +
                '</td><td class="num tx3">' +
                num(h.train_median, 3) +
                '</td><td><span class="pill"><span class="dot bg-' +
                stCls +
                '"></span><span class="' +
                stCls +
                '">' +
                (stale ? "stale" : "fresh") +
                "</span></span></td></tr>"
              );
            })
            .join("");

          var newestRows = (data.newest_rows || [])
            .slice(0, 15)
            .map(function (r) {
              var bandTxt =
                r.lo !== null && r.lo !== undefined && r.hi !== null && r.hi !== undefined
                  ? Math.round(r.lo * 100) + "–" + Math.round(r.hi * 100) + "%"
                  : "—";
              var outTxt =
                r.outcome === null || r.outcome === undefined
                  ? '<span class="tx3">pending</span>'
                  : r.outcome
                  ? '<span class="chop">changed</span>'
                  : '<span class="calm">stayed</span>';
              return (
                '<tr><td class="mono">' +
                esc(r.date) +
                "</td><td>" +
                esc(r.pair) +
                "</td><td>" +
                regimePill(r.regime) +
                '</td><td class="num">' +
                (r.risk != null ? Math.round(r.risk * 100) + "%" : "—") +
                '</td><td class="num tx3">' +
                bandTxt +
                '</td><td class="num">' +
                (r.agreement != null ? r.agreement + "/3" : "—") +
                '</td><td class="num">' +
                (r.siren != null ? Math.round(r.siren) : "—") +
                '</td><td class="mono tx3">' +
                esc(r.model_version || "—") +
                "</td><td>" +
                outTxt +
                '</td><td class="mono tx3">' +
                esc((r.row_hash || "").slice(0, 8)) +
                "</td></tr>"
              );
            })
            .join("");

          var driftHtml =
            featRows || hmmRows
              ? '<h2>Model health &amp; drift (' +
                esc(dr.window_days || 60) +
                "-day window vs train ≤ " +
                esc(dr.train_end || "2016-12-31") +
                ')</h2><div class="two-col">' +
                (featRows
                  ? '<div class="card scroll"><h3>Feature drift (PSI &amp; KS)</h3><table><thead><tr><th>feature</th><th class="num">PSI</th><th class="num">train p75</th><th class="num">train p95</th><th class="num">KS</th><th>status</th></tr></thead><tbody>' +
                    featRows +
                    "</tbody></table></div>"
                  : "") +
                (hmmRows
                  ? '<div class="card scroll"><h3>HMM log-likelihood staleness</h3><table><thead><tr><th>pair</th><th class="num">recent log-lik</th><th class="num">train p5</th><th class="num">train median</th><th>status</th></tr></thead><tbody>' +
                    hmmRows +
                    "</tbody></table></div>"
                  : "") +
                "</div>"
              : "";

          var ledgerHtml = newestRows
            ? '<h2>Newest 15 sealed ledger rows</h2><div class="card scroll"><table><thead><tr><th>date</th><th>pair</th><th>regime</th><th class="num">5d risk</th><th class="num">band</th><th class="num">agree</th><th class="num">siren</th><th>model</th><th>outcome</th><th>hash</th></tr></thead><tbody>' +
              newestRows +
              "</tbody></table></div>"
            : "";

          extrasEl.innerHTML = driftHtml + ledgerHtml;
        }
      })
      .catch(function () {});
  }
  // =========================================================================
  function initAdvisor(gen) {
    var root = document.getElementById("advisor-app");
    if (!root) return;
    fetchJSON("data/advisor.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        var curUni = data.order[0] || "fx";
        var capital = 10000;
        var targetVol = 0.1;

        function templateAnswer(q, snap) {
          var low = (q || "").toLowerCase();
          var ms = snap.markets || {};
          var arr = Object.keys(ms).map(function (k) { return ms[k]; });
          if (!arr.length) return "No market snapshot available.";
          var best = arr.reduce(function (a, b) { return a.stability >= b.stability ? a : b; });
          var worst = arr.reduce(function (a, b) { return a.stability <= b.stability ? a : b; });
          if (/\b(mean|what is|explain|define)\b/.test(low)) {
            var g = data.glossary || {};
            for (var k in g) {
              if (low.indexOf(k) >= 0) return k.charAt(0).toUpperCase() + k.slice(1) + ": " + g[k] + ". Evidence: glossary.";
            }
          }
          if (/\b(buy|sell|long|short|go up|go down|price|predict|will)\b/.test(low)) {
            return "I can't answer that: this tool never predicts price direction or recommends buying or selling — by design (see Methodology). What it can tell you is how stable each market is and how much of your normal risk the models justify. Evidence: none used.";
          }
          if (/\b(stable|stability|calm|safe|risky|weather|how is)\b/.test(low)) {
            return (
              "Overall stability is " +
              Math.round(snap.overall_stability) +
              "/100 (" +
              snap.overall_word +
              ") as of " +
              snap.as_of +
              ". The steadiest market is " +
              best.label +
              " at " +
              Math.round(best.stability) +
              " (" +
              best.regime +
              ", change risk " +
              Math.round(best.change_risk_5d * 100) +
              "%); the least steady is " +
              worst.label +
              " at " +
              Math.round(worst.stability) +
              " (" +
              worst.regime +
              ", siren " +
              Math.round(worst.anomaly_pct) +
              "). Stability describes conditions, not direction. Evidence: overall_stability, markets[*]."
            );
          }
          if (/\b(how much|size|budget|allocate|invest|position|risk)\b/.test(low)) {
            var lines = arr.map(function (m) {
              return m.label + ": " + Math.round(m.risk_budget.budget * 100) + "% of normal size (weight " + Math.round((m.allocation_weight || 0) * 100) + "%)";
            });
            return "Risk budgets (" + snap.as_of + "): " + lines.join("; ") + ". Direction is never modelled. Evidence: risk_budget, allocation_weight.";
          }
          return (
            "Snapshot as of " +
            snap.as_of +
            ": overall stability " +
            Math.round(snap.overall_stability) +
            "/100 (" +
            snap.overall_word +
            "). Ask about stability, risk budget, or what a term means. Evidence: overall_stability, markets[*]."
          );
        }

        function renderSizingTable(snap) {
          var tbody = document.getElementById("adv-size-body");
          if (!tbody) return;
          tbody.innerHTML = Object.keys(snap.markets || {})
            .map(function (k) {
              var m = snap.markets[k];
              var av = m.vol_20 || 0;
              var b = (m.risk_budget && m.risk_budget.budget) || 0;
              var fullLev = av > 0 ? Math.min(2, targetVol / av) : 0;
              var lev = fullLev * b;
              return (
                "<tr><td><strong>" +
                esc(m.label) +
                '</strong></td><td class="num">' +
                (av * 100).toFixed(0) +
                '%</td><td class="num">' +
                Math.round(b * 100) +
                '%</td><td class="num">' +
                lev.toFixed(2) +
                '×</td><td class="num">' +
                fmtInt(capital * fullLev) +
                '</td><td class="num"><strong>' +
                fmtInt(capital * lev) +
                "</strong></td></tr>"
              );
            })
            .join("");
        }

        function render() {
          var snap = data.universes[curUni];
          if (!snap) return;
          var ms = Object.keys(snap.markets || {}).map(function (k) { return snap.markets[k]; });
          var nCrisis = ms.filter(function (m) { return m.regime === "crisis"; }).length;
          var nStop = ms.filter(function (m) { return m.risk_budget.budget === 0; }).length;
          var avgB = ms.length ? ms.reduce(function (s, m) { return s + m.risk_budget.budget; }, 0) / ms.length : 0;

          var uniBtns = data.order
            .map(function (k) {
              return (
                '<button type="button" class="seg' +
                (k === curUni ? " active" : "") +
                '" data-adv-u="' +
                esc(k) +
                '">' +
                esc(data.universes[k].universe_label || k) +
                "</button>"
              );
            })
            .join("");

          var cards = ms
            .map(function (m) {
              var reasons = (m.risk_budget.reasons || [])
                .map(function (r) { return "<li>" + esc(r) + "</li>"; })
                .join("");
              return (
                '<div class="card"><div class="kv" style="flex-wrap:wrap;gap:6px 10px"><strong>' +
                esc(m.label) +
                "</strong>" +
                regimePill(m.regime) +
                '</div><div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-top:8px">' +
                gaugeSVG(m.stability, m.stability_word) +
                '<div class="tx2" style="font-size:12.5px"><div>conf ' +
                Math.round(m.regime_prob * 100) +
                "% · risk " +
                Math.round(m.change_risk_5d * 100) +
                "%</div><div>siren " +
                Math.round(m.anomaly_pct) +
                " · day " +
                m.durability.days_in_regime +
                (m.durability.typical_days ? " of ~" + Math.round(m.durability.typical_days) : "") +
                '</div><div class="mono" style="margin-top:4px">weight ' +
                Math.round((m.allocation_weight || 0) * 100) +
                '%</div></div></div><div class="kv" style="margin-top:8px"><span>risk budget</span><strong class="mono">' +
                Math.round(m.risk_budget.budget * 100) +
                '% of normal</strong></div><div class="bar-track"><div style="width:' +
                Math.round(m.risk_budget.budget * 100) +
                '%;background:var(--' +
                esc(m.regime) +
                ')"></div></div><ul class="tx3" style="font-size:12px;margin:8px 0 0;padding-left:18px">' +
                reasons +
                "</ul></div>"
              );
            })
            .join("");

          var glossaryChips = Object.keys(data.glossary || {})
            .map(function (term) {
              return '<button type="button" class="btn-sec" data-adv-gloss="' + esc(term) + '">What is ' + esc(term) + "?</button>";
            })
            .join("");

          var scopeCard =
            '<div class="two-col" style="margin-bottom:16px">' +
            '<div class="card"><h3>What you get here</h3><ul class="tx2" style="margin:0;padding-left:18px;font-size:13.5px"><li><strong>Market Stability Index (0–100)</strong> combining regime, durability, change risk, agreement, and siren.</li><li><strong>Volatility-targeted risk budgets</strong> showing how much of your normal size current conditions justify.</li><li><strong>Grounded Q&amp;A</strong> strictly citing fields from this snapshot or the glossary.</li></ul></div>' +
            '<div class="card"><h3>What you never get</h3><ul class="tx2" style="margin:0;padding-left:18px;font-size:13.5px"><li><strong>No price-direction forecasts</strong> — we never guess whether a currency goes higher or lower.</li><li><strong>No buy or sell signals</strong> — sizing is risk-only, never directional.</li><li><strong>No personal investment advice</strong> — educational tool only.</li></ul></div></div>';

          root.innerHTML =
            '<div class="seg-group" style="margin-bottom:14px">' +
            uniBtns +
            "</div>" +
            scopeCard +
            '<div class="kpi-row" style="margin-bottom:16px">' +
            '<div class="card"><h3>Overall stability</h3><div class="mono" style="font-size:24px">' + Math.round(snap.overall_stability) + '/100</div><div class="tx3">' + esc(snap.overall_word) + "</div></div>" +
            '<div class="card"><h3>Markets in crisis</h3><div class="mono" style="font-size:24px">' + nCrisis + '</div><div class="tx3">of ' + ms.length + "</div></div>" +
            '<div class="card"><h3>Siren stops</h3><div class="mono" style="font-size:24px">' + nStop + '</div><div class="tx3">budget = 0%</div></div>' +
            '<div class="card"><h3>Avg risk budget</h3><div class="mono" style="font-size:24px">' + Math.round(avgB * 100) + '%</div><div class="tx3">of your normal size</div></div>' +
            '</div><div class="grid">' +
            cards +
            '</div><h2>Sizing calculator (not a recommendation)</h2><div class="card"><div class="form-grid" style="margin-bottom:14px"><label>Your capital<input id="adv-cap" type="number" min="100" step="500" value="' +
            capital +
            '"></label><label>Normal annualised vol target<input id="adv-vol" type="number" min="0.01" max="0.50" step="0.01" value="' +
            targetVol.toFixed(2) +
            '"></label></div><div class="scroll"><table><thead><tr><th>market</th><th class="num">realised vol</th><th class="num">budget</th><th class="num">leverage</th><th class="num">notional (full)</th><th class="num">notional now</th></tr></thead><tbody id="adv-size-body"></tbody></table></div></div>' +
            '<h2>Ask the Advisor (grounded in this snapshot)</h2><div class="card"><form id="adv-qa-form" style="display:flex;gap:8px;flex-wrap:wrap"><input id="adv-qa-in" type="text" placeholder="e.g. how stable is the market? what does chop mean?" style="flex:1 1 180px;min-width:min(180px,100%)"><button type="submit" class="btn">Ask</button></form>' +
            (glossaryChips ? '<div class="chip-row" style="margin-top:10px">' + glossaryChips + "</div>" : "") +
            '<div id="adv-qa-out" class="tx2" style="margin-top:12px;font-size:14px"></div></div>' +
            '<details class="card" style="margin-top:16px"><summary style="cursor:pointer;font-weight:500">Inspect raw Advisor JSON snapshot (' +
            esc(snap.as_of || "") +
            ')</summary><pre class="mono tx2" style="margin:12px 0 0;font-size:11.5px;max-height:320px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere">' +
            esc(JSON.stringify(snap, null, 2)) +
            "</pre></details>";

          renderSizingTable(snap);
          document.getElementById("adv-cap").addEventListener("input", function (e) {
            capital = Math.max(100, Number(e.target.value) || 100);
            renderSizingTable(snap);
          });
          document.getElementById("adv-vol").addEventListener("input", function (e) {
            targetVol = Math.max(0.01, Math.min(0.5, Number(e.target.value) || 0.1));
            renderSizingTable(snap);
          });
          document.getElementById("adv-qa-form").addEventListener("submit", function (e) {
            e.preventDefault();
            var q = document.getElementById("adv-qa-in").value;
            document.getElementById("adv-qa-out").textContent = templateAnswer(q, snap);
          });
          root.querySelectorAll("[data-adv-gloss]").forEach(function (btn) {
            btn.addEventListener("click", function () {
              var term = btn.getAttribute("data-adv-gloss");
              var q = "What is " + term + "?";
              var inpEl = document.getElementById("adv-qa-in");
              if (inpEl) inpEl.value = q;
              var outEl = document.getElementById("adv-qa-out");
              if (outEl) outEl.textContent = templateAnswer(q, snap);
            });
          });
          root.querySelectorAll("[data-adv-u]").forEach(function (b) {
            b.addEventListener("click", function () {
              curUni = b.getAttribute("data-adv-u");
              render();
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 9 & 10. 3D INTERACTIVE CANVAS (REGIME SPACE & PROBABILITY SPACE)
  // =========================================================================
  function mountOrbit3D(canvas, getPoints, drawExtra) {
    if (!canvas) {
      return { redraw: function () {}, resize: function () {}, reset: function () {}, destroy: function () {} };
    }
    var INIT_YAW = 0.65;
    var INIT_PITCH = 0.35;
    var yaw = INIT_YAW;
    var pitch = INIT_PITCH;
    var dragging = false;
    var activePointerId = null;
    var lastX = 0;
    var lastY = 0;
    var startX = 0;
    var startY = 0;
    var movedPx = 0;
    var lastTapTime = 0;
    var lastTapX = 0;
    var lastTapY = 0;
    var sz = setupCanvas(canvas, 420);
    var ctx = sz.ctx;

    function project(x, y, z) {
      var cy = Math.cos(yaw);
      var sy = Math.sin(yaw);
      var cp = Math.cos(pitch);
      var sp = Math.sin(pitch);
      var x1 = x * cy + z * sy;
      var z1 = -x * sy + z * cy;
      var y2 = y * cp - z1 * sp;
      var z2 = y * sp + z1 * cp;
      var sc = 3.2 / (3.8 - z2);
      var rad = Math.min(sz.w, sz.h) * 0.36;
      return { sx: sz.w / 2 + x1 * rad * sc, sy: sz.h / 2 - y2 * rad * sc, depth: z2, sc: sc };
    }

    function draw() {
      var pal = palette();
      ctx.clearRect(0, 0, sz.w, sz.h);
      var pts = getPoints();
      // Wireframe axes / extra geometry first
      if (drawExtra) drawExtra(ctx, project, pal);
      // Depth-sorted cloud points
      var projected = pts.map(function (p) {
        var pr = project(p.x, p.y, p.z);
        return { sx: pr.sx, sy: pr.sy, depth: pr.depth, sc: pr.sc, color: p.color, size: p.size || 2.2, alpha: p.alpha || 0.45, ring: p.ring, label: p.label, shape: p.shape || "circle" };
      });
      projected.sort(function (a, b) {
        return a.depth - b.depth;
      });
      projected.forEach(function (pt) {
        ctx.globalAlpha = pt.alpha;
        ctx.fillStyle = pt.color;
        var rad = Math.max(1.2, pt.size * pt.sc * 0.8);
        ctx.beginPath();
        if (pt.shape === "diamond") {
          ctx.moveTo(pt.sx, pt.sy - rad);
          ctx.lineTo(pt.sx + rad, pt.sy);
          ctx.lineTo(pt.sx, pt.sy + rad);
          ctx.lineTo(pt.sx - rad, pt.sy);
          ctx.closePath();
        } else {
          ctx.arc(pt.sx, pt.sy, rad, 0, Math.PI * 2);
        }
        ctx.fill();
        if (pt.ring) {
          ctx.globalAlpha = 1;
          ctx.strokeStyle = pal.tx1;
          ctx.lineWidth = 2;
          ctx.stroke();
        }
        if (pt.label) {
          ctx.globalAlpha = 0.95;
          ctx.fillStyle = pal.tx1;
          ctx.font = (sz.compact ? "10px " : "11px ") + pal.mono;
          if (pt.sx > sz.w - 64) {
            ctx.textAlign = "right";
            ctx.fillText(pt.label, pt.sx - 7, pt.sy + 4);
          } else {
            ctx.textAlign = "left";
            ctx.fillText(pt.label, pt.sx + 7, pt.sy + 4);
          }
        }
      });
      ctx.textAlign = "left";
      ctx.globalAlpha = 1;
    }

    function resetView() {
      yaw = INIT_YAW;
      pitch = INIT_PITCH;
      draw();
    }

    function resize() {
      sz = setupCanvas(canvas, 420);
      ctx = sz.ctx;
      draw();
    }

    canvas.style.cursor = "grab";
    canvas.style.touchAction = "none";
    canvas.style.userSelect = "none";
    canvas.style.webkitUserSelect = "none";

    function onPointerDown(e) {
      if (activePointerId !== null && e.pointerId != null && e.pointerId !== activePointerId) return;
      if (e.pointerType === "touch" && typeof e.preventDefault === "function") {
        e.preventDefault();
      }
      dragging = true;
      activePointerId = e.pointerId != null ? e.pointerId : "mouse";
      lastX = e.clientX || 0;
      lastY = e.clientY || 0;
      startX = lastX;
      startY = lastY;
      movedPx = 0;
      canvas.style.cursor = "grabbing";
      if (e.pointerId != null && typeof canvas.setPointerCapture === "function") {
        try {
          canvas.setPointerCapture(e.pointerId);
        } catch (_capErr) {}
      }
    }
    function onPointerMove(e) {
      if (!dragging) return;
      if (activePointerId !== null && e.pointerId != null && e.pointerId !== activePointerId) return;
      var cx = e.clientX || 0;
      var cy = e.clientY || 0;
      var dx = cx - lastX;
      var dy = cy - lastY;
      var sens = e.pointerType === "touch" ? 0.01 : 0.008;
      movedPx += Math.abs(dx) + Math.abs(dy);
      yaw += dx * sens;
      pitch = Math.max(-1.3, Math.min(1.3, pitch + dy * sens));
      lastX = cx;
      lastY = cy;
      draw();
    }
    function endPointer(e, allowTap) {
      if (!dragging) return;
      if (e && e.pointerId != null && activePointerId !== null && e.pointerId !== activePointerId) return;
      if (e && e.pointerId != null && typeof canvas.releasePointerCapture === "function") {
        try {
          canvas.releasePointerCapture(e.pointerId);
        } catch (_relErr) {}
      }
      dragging = false;
      activePointerId = null;
      canvas.style.cursor = "grab";
      if (allowTap && movedPx < 10) {
        var now = Date.now();
        var dist = Math.sqrt(Math.pow(startX - lastTapX, 2) + Math.pow(startY - lastTapY, 2));
        if (lastTapTime && now - lastTapTime <= 320 && dist <= 28) {
          lastTapTime = 0;
          resetView();
        } else {
          lastTapTime = now;
          lastTapX = startX;
          lastTapY = startY;
        }
      } else {
        lastTapTime = 0;
      }
    }
    function onPointerUp(e) {
      endPointer(e, true);
    }
    function onPointerCancel(e) {
      endPointer(e, false);
    }
    canvas.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerCancel);
    draw();
    return {
      redraw: draw,
      resize: resize,
      reset: resetView,
      destroy: function () {
        canvas.removeEventListener("pointerdown", onPointerDown);
        window.removeEventListener("pointermove", onPointerMove);
        window.removeEventListener("pointerup", onPointerUp);
        window.removeEventListener("pointercancel", onPointerCancel);
      },
    };
  }

  function initRegimeSpace(gen) {
    var root = document.getElementById("regime-space-app");
    if (!root) return;
    fetchJSON("data/space.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        var curPair = data.order[0] || "EURUSD";
        var zIdx = 2; // 2=entropy, 3=corr, 4=vol_ratio, 5=change_risk, 6=days
        var zLabels = { 2: "HMM entropy", 3: "20d correlation", 4: "Vol ratio", 5: "5d change risk", 6: "Days in regime" };
        var trailLen = 60;
        var lookback = "all"; // "2y" | "5y" | "10y" | "all"
        var showGhosts = true;
        var playing = false;
        var animStep = 60;
        var animTimer = null;
        var orbitHandle = null;
        var redrawDensity = null;

        function stopAnim() {
          if (animTimer) {
            clearInterval(animTimer);
            animTimer = null;
          }
          playing = false;
        }

        function destroyOrbit() {
          stopAnim();
          if (orbitHandle) {
            orbitHandle.destroy();
            orbitHandle = null;
          }
        }
        registerCleanup(gen, function () {
          redrawDensity = null;
          destroyOrbit();
        });
        onViewportResize(gen, function () {
          if (orbitHandle) orbitHandle.resize();
          if (typeof redrawDensity === "function") redrawDensity();
        });

        function drawDensity2D(canvas, histArr, activeTrail, centroids, pal) {
          if (!canvas) return;
          var sz = setupCanvas(canvas, 280, { mobileHeight: 235 });
          var ctx = sz.ctx;
          var w = sz.w;
          var h = sz.h;
          var compact = sz.compact;
          ctx.clearRect(0, 0, w, h);
          var padL = compact ? 44 : 52;
          var padR = compact ? 10 : 18;
          var padT = 16;
          var padB = compact ? 26 : 34;
          var pw = w - padL - padR;
          var ph = h - padT - padB;
          var comb = histArr.concat(activeTrail);
          if (!comb.length) return;
          var xs = comb.map(function (a) { return Math.log10(Math.max(0.5, a[0] || 0.5)); });
          var ys = comb.map(function (a) { return a[1] || 0; });
          var xMin = Math.min.apply(null, xs);
          var xMax = Math.max.apply(null, xs);
          var yMin = Math.min.apply(null, ys);
          var yMax = Math.max.apply(null, ys);
          var xSpan = xMax - xMin || 1;
          var ySpan = yMax - yMin || 1;
          function sx(v) { return padL + ((Math.log10(Math.max(0.5, v || 0.5)) - xMin) / xSpan) * pw; }
          function sy(v) { return padT + ph - (((v || 0) - yMin) / ySpan) * ph; }

          // Grid
          ctx.strokeStyle = pal.grid;
          ctx.fillStyle = pal.tx3;
          ctx.font = (compact ? "10px " : "11px ") + pal.mono;
          ctx.textAlign = "right";
          var yDec = compact && ySpan >= 6 ? 0 : 1;
          for (var g = 0; g <= 4; g++) {
            var gy = padT + (ph * g) / 4;
            var yv = yMax - (ySpan * g) / 4;
            ctx.beginPath();
            ctx.moveTo(padL, gy);
            ctx.lineTo(w - padR, gy);
            ctx.stroke();
            ctx.fillText((yv >= 0 ? "+" : "") + yv.toFixed(yDec) + "%", padL - 5, gy + 4);
          }
          // Zero momentum reference line
          if (yMin < 0 && yMax > 0) {
            ctx.save();
            ctx.setLineDash([4, 4]);
            ctx.strokeStyle = pal.tx3;
            ctx.beginPath();
            ctx.moveTo(padL, sy(0));
            ctx.lineTo(w - padR, sy(0));
            ctx.stroke();
            ctx.restore();
          }

          // Historical density cloud
          histArr.forEach(function (a) {
            ctx.globalAlpha = 0.28;
            ctx.fillStyle = pal[REGIMES[a[7]]] || pal.calm;
            ctx.beginPath();
            ctx.arc(sx(a[0]), sy(a[1]), 2.6, 0, Math.PI * 2);
            ctx.fill();
          });

          // Centroid diamonds
          if (centroids) {
            REGIMES.forEach(function (r) {
              var c = centroids[r];
              if (!c) return;
              var cx = sx(c[0]);
              var cy = sy(c[1]);
              ctx.globalAlpha = 0.95;
              ctx.fillStyle = pal[r] || pal.calm;
              ctx.beginPath();
              ctx.moveTo(cx, cy - 6);
              ctx.lineTo(cx + 6, cy);
              ctx.lineTo(cx, cy + 6);
              ctx.lineTo(cx - 6, cy);
              ctx.closePath();
              ctx.fill();
              ctx.strokeStyle = pal.tx1;
              ctx.lineWidth = 1.2;
              ctx.stroke();
              ctx.fillStyle = pal.tx1;
              if (cx > w - padR - 52) {
                ctx.textAlign = "right";
                ctx.fillText(r.toUpperCase(), cx - 8, cy + 4);
              } else {
                ctx.textAlign = "left";
                ctx.fillText(r.toUpperCase(), cx + 8, cy + 4);
              }
            });
          }

          // Active trail polyline + today's ringed point
          if (activeTrail.length) {
            ctx.globalAlpha = 0.8;
            ctx.strokeStyle = pal.tx1;
            ctx.lineWidth = 1.6;
            ctx.beginPath();
            activeTrail.forEach(function (a, i) {
              if (i === 0) ctx.moveTo(sx(a[0]), sy(a[1]));
              else ctx.lineTo(sx(a[0]), sy(a[1]));
            });
            ctx.stroke();
            var last = activeTrail[activeTrail.length - 1];
            ctx.globalAlpha = 1;
            ctx.fillStyle = pal[REGIMES[last[7]]] || pal.calm;
            ctx.beginPath();
            ctx.arc(sx(last[0]), sy(last[1]), 5.5, 0, Math.PI * 2);
            ctx.fill();
            ctx.strokeStyle = pal.tx1;
            ctx.lineWidth = 2;
            ctx.stroke();
          }
          ctx.globalAlpha = 1;

          // X axis ticks (annualised vol %)
          ctx.fillStyle = pal.tx3;
          ctx.font = (compact ? "10px " : "11px ") + pal.mono;
          var xTicks = compact ? 2 : 4;
          for (var k = 0; k <= xTicks; k++) {
            var lx = xMin + (xSpan * k) / xTicks;
            var vx = padL + (pw * k) / xTicks;
            ctx.textAlign = k === 0 ? "left" : k === xTicks ? "right" : "center";
            ctx.fillText(Math.pow(10, lx).toFixed(1) + "%", vx, h - (compact ? 8 : 10));
          }
        }

        function render() {
          destroyOrbit();
          var p = data.pairs[curPair];
          if (!p) return;
          var pal = palette();
          var td = p.today;

          // Filter historical cloud by lookback
          var histFiltered = p.hist || [];
          if (lookback !== "all" && td && td.date) {
            var yrs = lookback === "2y" ? 2 : lookback === "5y" ? 5 : 10;
            var cutTs = Date.parse(td.date) - yrs * 365.25 * 86400 * 1000;
            histFiltered = histFiltered.filter(function (a) {
              return Date.parse(a[8]) >= cutTs;
            });
          }
          var fullTrail = (p.trail || []).slice(-trailLen);
          animStep = fullTrail.length;

          var all = histFiltered.concat(fullTrail);
          function rangeOf(fn) {
            var vals = all.map(fn).filter(function (v) { return isFinite(v); });
            if (!vals.length) return { lo: 0, span: 1 };
            var lo = Math.min.apply(null, vals);
            var hi = Math.max.apply(null, vals);
            return { lo: lo, span: hi - lo || 1 };
          }
          var rx = rangeOf(function (a) { return Math.log10(Math.max(0.5, a[0] || 0.5)); });
          var ry = rangeOf(function (a) { return a[1] || 0; });
          var rz = rangeOf(function (a) { return a[zIdx] || 0; });
          function norm(a) {
            return {
              x: ((Math.log10(Math.max(0.5, a[0] || 0.5)) - rx.lo) / rx.span) * 1.8 - 0.9,
              y: (((a[1] || 0) - ry.lo) / ry.span) * 1.8 - 0.9,
              z: (((a[zIdx] || 0) - rz.lo) / rz.span) * 1.8 - 0.9,
            };
          }

          // Nearest regime centroid (Euclidean distance in normalized 3D space)
          var nearest = null;
          if (p.centroids && fullTrail.length) {
            var nowPt = norm(fullTrail[fullTrail.length - 1]);
            REGIMES.forEach(function (r) {
              var cv = p.centroids[r];
              if (!cv) return;
              var cn = norm(cv);
              var dist = Math.sqrt(
                Math.pow(nowPt.x - cn.x, 2) + Math.pow(nowPt.y - cn.y, 2) + Math.pow(nowPt.z - cn.z, 2)
              );
              if (!nearest || dist < nearest.dist) nearest = { regime: r, dist: dist };
            });
          }

          var btns = data.order
            .map(function (c) {
              return '<button type="button" class="seg' + (c === curPair ? " active" : "") + '" data-rs-p="' + esc(c) + '">' + esc(data.pairs[c].label) + "</button>";
            })
            .join("");
          var zBtns = Object.keys(zLabels)
            .map(function (k) {
              return '<button type="button" class="seg' + (Number(k) === zIdx ? " active" : "") + '" data-rs-z="' + k + '">' + esc(zLabels[k]) + "</button>";
            })
            .join("");
          var trBtns = [20, 40, 60, 120]
            .map(function (n) {
              return '<button type="button" class="seg' + (n === trailLen ? " active" : "") + '" data-rs-tr="' + n + '">' + n + "d trail</button>";
            })
            .join("");
          var lbBtns = ["2y", "5y", "10y", "all"]
            .map(function (lb) {
              return '<button type="button" class="seg' + (lb === lookback ? " active" : "") + '" data-rs-lb="' + lb + '">' + lb + "</button>";
            })
            .join("");

          var orbitHint = isCoarsePointer() ? "Touch & drag to orbit" : "Drag to orbit";

          root.innerHTML =
            '<div class="ctrl-row"><div class="seg-group">' +
            btns +
            '</div><div class="seg-group">' +
            zBtns +
            '</div></div><div class="ctrl-row"><div class="seg-group">' +
            trBtns +
            '</div><div class="seg-group">' +
            lbBtns +
            '</div><button type="button" id="rs-play" class="btn-sec">▶ Play trail</button>' +
            '<button type="button" id="rs-reset-view" class="btn-sec">Reset view</button>' +
            '<label style="flex-direction:row;align-items:center;gap:6px;cursor:pointer"><input id="rs-ghosts" type="checkbox"' +
            (showGhosts ? " checked" : "") +
            ' style="width:auto;min-height:auto"><span>Other pairs today</span></label></div>' +
            '<div class="card"><div class="kv" style="flex-wrap:wrap;gap:6px 10px;margin-bottom:8px"><strong>A · 3D State-space portrait · ' +
            esc(p.label) +
            '</strong><span id="rs-anim-lbl" class="mono tx3" style="font-size:12px">' +
            esc(orbitHint) +
            " · X=log(vol) · Y=1m momentum · Z=" +
            esc(zLabels[zIdx]) +
            " · ◆ centroids</span></div><canvas id=\"rs-canvas\"></canvas></div>" +
            '<div class="kpi-row" style="margin-top:14px">' +
            '<div class="card"><h3>As-of regime</h3>' + regimePill(td.regime) + '<div class="mono tx3" style="font-size:12px;margin-top:6px">prob ' + Math.round((td.prob || 0) * 100) + "% · day " + td.days + "</div></div>" +
            '<div class="card"><h3>Realised vol</h3><div class="mono" style="font-size:22px">' + num(td.vol_pct, 1) + '%</div><div class="tx3 mono" style="font-size:12px">pct rank ' + td.vol_rank + "</div></div>" +
            '<div class="card"><h3>1m momentum</h3><div class="mono" style="font-size:22px">' + (td.mom_pct >= 0 ? "+" : "") + num(td.mom_pct, 1) + '%</div><div class="tx3">drift, not a forecast</div></div>' +
            '<div class="card"><h3>Nearest centroid</h3>' +
            (nearest ? regimePill(nearest.regime) + '<div class="tx3 mono" style="font-size:12px;margin-top:6px">Euclidean dist ' + num(nearest.dist, 2) + "</div>" : '<div class="mono tx3">—</div>') +
            '</div><div class="card"><h3>Siren</h3><div class="mono" style="font-size:22px">' + Math.round(td.siren || 0) + '/100</div><div class="tx3 mono" style="font-size:12px">' + esc(td.date) + "</div></div></div>" +
            '<div class="card" style="margin-top:16px"><div class="kv" style="flex-wrap:wrap;gap:6px 10px;margin-bottom:8px"><strong>B · 2D Regime density landscape (log vol × 1m momentum)</strong><span class="mono tx3" style="font-size:11.5px">◆ regime centroids · bright line = ' +
            trailLen +
            "d trail</span></div><canvas id=\"rs-density\"></canvas></div>";

          orbitHandle = mountOrbit3D(
            document.getElementById("rs-canvas"),
            function () {
              var out = histFiltered.map(function (a) {
                var c = norm(a);
                return { x: c.x, y: c.y, z: c.z, color: pal[REGIMES[a[7]]] || pal.calm, size: 2.0, alpha: 0.3 };
              });
              // Regime centroid diamonds
              if (p.centroids) {
                REGIMES.forEach(function (r) {
                  var cv = p.centroids[r];
                  if (!cv) return;
                  var cn = norm(cv);
                  out.push({ x: cn.x, y: cn.y, z: cn.z, color: pal[r] || pal.calm, size: 6.0, alpha: 0.95, ring: true, shape: "diamond", label: r.toUpperCase() });
                });
              }
              // Other pairs' today ghost markers
              if (showGhosts) {
                data.order.forEach(function (other) {
                  if (other === curPair) return;
                  var op = data.pairs[other];
                  if (!op || !op.trail || !op.trail.length) return;
                  var latest = op.trail[op.trail.length - 1];
                  var cn = norm(latest);
                  out.push({ x: cn.x, y: cn.y, z: cn.z, color: pal.beacon, size: 5.0, alpha: 0.9, ring: true, label: op.label });
                });
              }
              var visTrail = fullTrail.slice(0, Math.max(1, animStep));
              visTrail.forEach(function (a, i, arr) {
                var c = norm(a);
                var last = i === arr.length - 1;
                out.push({
                  x: c.x,
                  y: c.y,
                  z: c.z,
                  color: pal[REGIMES[a[7]]] || pal.calm,
                  size: last ? 6.5 : 2.5 + (i / arr.length) * 2.5,
                  alpha: 0.95,
                  ring: last,
                  label: last ? a[8] : "",
                });
              });
              return out;
            },
            function (ctx, proj, p2) {
              // Draw 3D coordinate cube edges
              ctx.strokeStyle = p2.line;
              ctx.lineWidth = 1;
              var corners = [
                [-0.9, -0.9, -0.9], [0.9, -0.9, -0.9], [0.9, 0.9, -0.9], [-0.9, 0.9, -0.9],
                [-0.9, -0.9, 0.9], [0.9, -0.9, 0.9], [0.9, 0.9, 0.9], [-0.9, 0.9, 0.9],
              ].map(function (c) { return proj(c[0], c[1], c[2]); });
              [[0,1],[1,2],[2,3],[3,0],[4,5],[5,6],[6,7],[7,4],[0,4],[1,5],[2,6],[3,7]].forEach(function (e) {
                ctx.beginPath();
                ctx.moveTo(corners[e[0]].sx, corners[e[0]].sy);
                ctx.lineTo(corners[e[1]].sx, corners[e[1]].sy);
                ctx.stroke();
              });
              // Connect visible trail
              var tr = fullTrail.slice(0, Math.max(1, animStep)).map(function (a) { var c = norm(a); return proj(c.x, c.y, c.z); });
              ctx.strokeStyle = hexToRgba(p2.tx1, 0.6);
              ctx.lineWidth = 1.6;
              ctx.beginPath();
              tr.forEach(function (pt, idx) {
                if (idx === 0) ctx.moveTo(pt.sx, pt.sy);
                else ctx.lineTo(pt.sx, pt.sy);
              });
              ctx.stroke();
            }
          );

          redrawDensity = function () {
            drawDensity2D(document.getElementById("rs-density"), histFiltered, fullTrail, p.centroids, pal);
          };
          redrawDensity();

          var resetViewBtn = document.getElementById("rs-reset-view");
          if (resetViewBtn) {
            resetViewBtn.addEventListener("click", function () {
              if (orbitHandle) orbitHandle.reset();
            });
          }
          var playBtn = document.getElementById("rs-play");
          var animLbl = document.getElementById("rs-anim-lbl");
          if (playBtn) {
            playBtn.addEventListener("click", function () {
              if (playing) {
                stopAnim();
                playBtn.textContent = "▶ Play trail";
                return;
              }
              if (reducedMotion() || fullTrail.length < 2) {
                animStep = fullTrail.length;
                if (orbitHandle) orbitHandle.redraw();
                return;
              }
              playing = true;
              animStep = 1;
              playBtn.textContent = "Pause trail";
              animTimer = setInterval(function () {
                if (gen !== mountGen) {
                  stopAnim();
                  return;
                }
                animStep++;
                if (animStep >= fullTrail.length) {
                  animStep = fullTrail.length;
                  stopAnim();
                  playBtn.textContent = "▶ Play trail";
                }
                if (orbitHandle) orbitHandle.redraw();
                var curRow = fullTrail[animStep - 1];
                if (animLbl && curRow) {
                  animLbl.textContent = "Trail day " + animStep + "/" + fullTrail.length + " · " + curRow[8];
                }
              }, 85);
            });
          }
          var ghostBox = document.getElementById("rs-ghosts");
          if (ghostBox) {
            ghostBox.addEventListener("change", function () {
              showGhosts = !!ghostBox.checked;
              if (orbitHandle) orbitHandle.redraw();
            });
          }
          root.querySelectorAll("[data-rs-p]").forEach(function (b) {
            b.addEventListener("click", function () {
              curPair = b.getAttribute("data-rs-p");
              render();
            });
          });
          root.querySelectorAll("[data-rs-z]").forEach(function (b) {
            b.addEventListener("click", function () {
              zIdx = Number(b.getAttribute("data-rs-z"));
              render();
            });
          });
          root.querySelectorAll("[data-rs-tr]").forEach(function (b) {
            b.addEventListener("click", function () {
              trailLen = Number(b.getAttribute("data-rs-tr")) || 60;
              render();
            });
          });
          root.querySelectorAll("[data-rs-lb]").forEach(function (b) {
            b.addEventListener("click", function () {
              lookback = b.getAttribute("data-rs-lb") || "all";
              render();
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  function initProbabilitySpace(gen) {
    var root = document.getElementById("prob-space-app");
    if (!root) return;
    fetchJSON("data/space.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        var curPair = data.order[0] || "EURUSD";
        var colorBy = "time";
        var tetraOrbit = null;
        var pcaOrbit = null;
        function destroyOrbits() {
          if (tetraOrbit) {
            tetraOrbit.destroy();
            tetraOrbit = null;
          }
          if (pcaOrbit) {
            pcaOrbit.destroy();
            pcaOrbit = null;
          }
        }
        registerCleanup(gen, destroyOrbits);
        onViewportResize(gen, function () {
          if (tetraOrbit) tetraOrbit.resize();
          if (pcaOrbit) pcaOrbit.resize();
        });
        // Regular tetrahedron vertices for [calm, trend, chop, crisis]
        var V = [
          [0, 0.95, 0],
          [0.9, -0.35, 0.5],
          [-0.9, -0.35, 0.5],
          [0, -0.35, -0.95],
        ];

        function render() {
          destroyOrbits();
          var p = data.pairs[curPair];
          if (!p) return;
          var pal = palette();
          var btns = data.order
            .map(function (c) {
              return '<button type="button" class="seg' + (c === curPair ? " active" : "") + '" data-ps-p="' + esc(c) + '">' + esc(data.pairs[c].label) + "</button>";
            })
            .join("");
          var td = p.today;
          var probsLine = REGIMES.map(function (r) {
            return '<span class="' + r + '">' + r + '</span> <span class="mono">' + num(td.probs && td.probs[r], 2) + "</span>";
          }).join(" · ");
          var expTxt =
            p.pca_meta && p.pca_meta.explained
              ? "Fit on " +
                fmtInt(p.pca_meta.n_fit_rows) +
                " train rows ≤ " +
                esc(p.pca_meta.train_end) +
                "; explained variance " +
                p.pca_meta.explained.map(function (v) { return Math.round(v * 100) + "%"; }).join(", ")
              : "";

          var orbitHint = isCoarsePointer() ? "Touch & drag to orbit" : "Drag to orbit";

          root.innerHTML =
            '<div class="ctrl-row"><div class="seg-group">' +
            btns +
            '</div><div class="seg-group"><button type="button" class="seg' +
            (colorBy === "time" ? " active" : "") +
            '" data-ps-c="time">Colour by time</button><button type="button" class="seg' +
            (colorBy === "siren" ? " active" : "") +
            '" data-ps-c="siren">Colour by siren</button></div></div><div class="two-col"><div class="card"><div class="kv" style="flex-wrap:wrap;gap:6px 10px;margin-bottom:6px"><strong>A · Regime tetrahedron · ' +
            esc(p.label) +
            '</strong><span style="display:inline-flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="mono tx3" style="font-size:11.5px">' +
            esc(orbitHint) +
            '</span><button type="button" id="ps-tetra-reset" class="btn-sec">Reset view</button></span></div><canvas id="ps-tetra"></canvas><div class="tx2" style="font-size:12.5px;margin-top:8px">Latest (' +
            esc(td.date) +
            "): " +
            probsLine +
            '</div><div class="tx3" style="font-size:12px;margin-top:6px"><strong>Reading the simplex:</strong> corners = high confidence in one regime · edges = transition zone between two states · centre = high HMM entropy (model uncertainty).</div></div><div class="card"><div class="kv" style="flex-wrap:wrap;gap:6px 10px;margin-bottom:6px"><strong>B · Train-only PCA market landscape</strong><span style="display:inline-flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="mono tx3" style="font-size:11.5px">' +
            esc(orbitHint) +
            ' · 60d path</span><button type="button" id="ps-pca-reset" class="btn-sec">Reset view</button></span></div><canvas id="ps-pca"></canvas><div class="tx3 mono" style="font-size:12px;margin-top:8px">' +
            expTxt +
            '</div><div class="tx3" style="font-size:12px;margin-top:6px"><strong>Reading the PCA landscape:</strong> axes are frozen on train data only (zero look-ahead); the bright 60-day path connects consecutive trading days up to today\'s ringed dot.</div></div></div>';

          // Tetrahedron 3D
          tetraOrbit = mountOrbit3D(
            document.getElementById("ps-tetra"),
            function () {
              var pts = (p.tetra || []).map(function (row, idx, arr) {
                var x = row[0] * V[0][0] + row[1] * V[1][0] + row[2] * V[2][0] + row[3] * V[3][0];
                var y = row[0] * V[0][1] + row[1] * V[1][1] + row[2] * V[2][1] + row[3] * V[3][1];
                var z = row[0] * V[0][2] + row[1] * V[1][2] + row[2] * V[2][2] + row[3] * V[3][2];
                var last = idx === arr.length - 1;
                var col =
                  colorBy === "siren"
                    ? row[4] > 98
                      ? pal.crisis
                      : row[4] > 90
                      ? pal.chop
                      : pal.tx2
                    : pal[REGIMES[row[5]]] || pal.calm;
                return { x: x, y: y, z: z, color: col, size: last ? 6.5 : 2.3, alpha: last ? 1 : 0.25 + (idx / arr.length) * 0.6, ring: last, label: last ? row[6] : "" };
              });
              REGIMES.forEach(function (r, i) {
                pts.push({ x: V[i][0], y: V[i][1], z: V[i][2], color: pal[r], size: 5, alpha: 1, label: r.toUpperCase() });
              });
              return pts;
            },
            function (ctx, proj, p2) {
              var pv = V.map(function (c) { return proj(c[0], c[1], c[2]); });
              ctx.strokeStyle = p2.line;
              ctx.lineWidth = 1.2;
              [[0,1],[0,2],[0,3],[1,2],[2,3],[3,1]].forEach(function (e) {
                ctx.beginPath();
                ctx.moveTo(pv[e[0]].sx, pv[e[0]].sy);
                ctx.lineTo(pv[e[1]].sx, pv[e[1]].sy);
                ctx.stroke();
              });
            }
          );

          // PCA Landscape 3D
          if (p.pca && p.pca.length) {
            function spanOf(col) {
              var vs = p.pca.map(function (r) { return r[col]; });
              var lo = Math.min.apply(null, vs);
              var hi = Math.max.apply(null, vs);
              return { lo: lo, s: hi - lo || 1 };
            }
            var s0 = spanOf(0);
            var s1 = spanOf(1);
            var s2 = spanOf(2);
            function pcaNorm(row) {
              return {
                x: ((row[0] - s0.lo) / s0.s) * 1.8 - 0.9,
                y: ((row[1] - s1.lo) / s1.s) * 1.8 - 0.9,
                z: ((row[2] - s2.lo) / s2.s) * 1.8 - 0.9,
              };
            }
            pcaOrbit = mountOrbit3D(
              document.getElementById("ps-pca"),
              function () {
                return p.pca.map(function (row, idx, arr) {
                  var c = pcaNorm(row);
                  var last = idx === arr.length - 1;
                  var recent = idx >= arr.length - 60;
                  return {
                    x: c.x,
                    y: c.y,
                    z: c.z,
                    color: pal[REGIMES[row[3]]] || pal.calm,
                    size: last ? 6.5 : recent ? 3.2 : 2.0,
                    alpha: last ? 1 : recent ? 0.85 : 0.28,
                    ring: last,
                    label: last ? row[4] : "",
                  };
                });
              },
              function (ctx, proj, p2) {
                var recentPts = p.pca.slice(-60).map(function (row) {
                  var c = pcaNorm(row);
                  return proj(c.x, c.y, c.z);
                });
                if (recentPts.length < 2) return;
                ctx.strokeStyle = hexToRgba(p2.tx1, 0.7);
                ctx.lineWidth = 1.8;
                ctx.beginPath();
                recentPts.forEach(function (pt, idx) {
                  if (idx === 0) ctx.moveTo(pt.sx, pt.sy);
                  else ctx.lineTo(pt.sx, pt.sy);
                });
                ctx.stroke();
              }
            );
          }

          var tetraReset = document.getElementById("ps-tetra-reset");
          if (tetraReset) {
            tetraReset.addEventListener("click", function () {
              if (tetraOrbit) tetraOrbit.reset();
            });
          }
          var pcaReset = document.getElementById("ps-pca-reset");
          if (pcaReset) {
            pcaReset.addEventListener("click", function () {
              if (pcaOrbit) pcaOrbit.reset();
            });
          }
          root.querySelectorAll("[data-ps-p]").forEach(function (b) {
            b.addEventListener("click", function () {
              curPair = b.getAttribute("data-ps-p");
              render();
            });
          });
          root.querySelectorAll("[data-ps-c]").forEach(function (b) {
            b.addEventListener("click", function () {
              colorBy = b.getAttribute("data-ps-c");
              render();
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 11. MODEL LAB
  // =========================================================================
  function initModelLab(gen) {
    var root = document.getElementById("model-lab-app");
    if (!root) return;
    fetchJSON("data/model_lab.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        var LABELS = { hmm: "HMM (champion)", jump: "Jump model (research)", gmm: "GMM — no persistence (research)" };
        var curModel = "hmm";
        var curPair = (data.pairs && data.pairs[0]) || "EURUSD";
        var pal = palette();

        function drawRibbon(canvas, ser) {
          if (!canvas || !ser || !ser.dates || ser.dates.length < 2) return;
          var sz = setupCanvas(canvas, 140, { fixedHeight: true });
          var ctx = sz.ctx;
          var w = sz.w;
          var h = sz.h;
          var compact = sz.compact;
          ctx.clearRect(0, 0, w, h);
          var padL = compact ? 52 : 120;
          var padR = compact ? 10 : 14;
          var pw = w - padL - padR;
          var tMin = Date.parse(ser.dates[0]);
          var tMax = Date.parse(ser.dates[ser.dates.length - 1]);
          var span = tMax - tMin || 1;
          var models = ["hmm", "jump", "gmm"].filter(function (m) { return ser.models[m]; });
          ctx.font = (compact ? "11px " : "12px ") + pal.ui;
          models.forEach(function (m, idx) {
            var y = 10 + idx * 34;
            ctx.fillStyle = pal.tx2;
            ctx.textAlign = "right";
            ctx.fillText(m.toUpperCase(), padL - 8, y + 16);
            ser.models[m].forEach(function (run) {
              var x0 = padL + ((Math.max(tMin, Date.parse(run[0])) - tMin) / span) * pw;
              var x1 = padL + ((Math.min(tMax, Date.parse(run[1])) - tMin) / span) * pw;
              ctx.fillStyle = pal[REGIMES[run[2]]] || pal.calm;
              ctx.fillRect(x0, y, Math.max(1, x1 - x0), 22);
            });
          });
          ctx.fillStyle = pal.tx3;
          ctx.font = (compact ? "10px " : "11px ") + pal.mono;
          var spanDays = span / 86400000;
          var ticks = compact ? 2 : 4;
          for (var k = 0; k <= ticks; k++) {
            var di = Math.round(((ser.dates.length - 1) * k) / ticks);
            var tx = padL + ((Date.parse(ser.dates[di]) - tMin) / span) * pw;
            ctx.textAlign = k === 0 ? "left" : k === ticks ? "right" : "center";
            ctx.fillText(formatAxisDate(ser.dates[di], compact, spanDays), tx, h - 7);
          }
        }

        function redrawModelCharts() {
          var meta = data.meta || {};
          var ser = data.series && data.series[curPair];
          if (!ser) return;
          drawPriceBandsChart(document.getElementById("ml-chart"), ser.dates, ser.closes, ser.models[curModel], {
            oosStart: meta.oos_start,
            height: 310,
          });
          drawRibbon(document.getElementById("ml-ribbon"), ser);
        }
        onViewportResize(gen, redrawModelCharts);

        function render() {
          var meta = data.meta || {};
          var ser = data.series && data.series[curPair];
          if (!ser) return;
          var mBtns = ["hmm", "jump", "gmm"]
            .filter(function (m) { return ser.models[m]; })
            .map(function (m) {
              return '<button type="button" class="seg' + (m === curModel ? " active" : "") + '" data-ml-m="' + m + '">' + esc(LABELS[m]) + "</button>";
            })
            .join("");
          var pBtns = data.pairs
            .map(function (c) {
              return '<button type="button" class="seg' + (c === curPair ? " active" : "") + '" data-ml-p="' + esc(c) + '">' + esc(data.series[c].label) + "</button>";
            })
            .join("");

          var stats = (meta.stats && meta.stats[curModel]) || [];
          var statRows = stats
            .map(function (r) {
              return (
                "<tr><td>" +
                esc(r.pair) +
                '</td><td class="num">' +
                Math.round((r.share_calm || 0) * 100) +
                '%</td><td class="num">' +
                ((r.share_crisis || 0) * 100).toFixed(1) +
                '%</td><td class="num">' +
                num(r.vol_calm, 1) +
                '%</td><td class="num">' +
                num(r.vol_crisis, 1) +
                '%</td><td class="num">' +
                num(r.mean_run_d, 0) +
                '</td><td class="num">' +
                num(r.switches_yr, 1) +
                '</td><td class="num">' +
                (r.vol_ordering_ok ? "yes" : "no") +
                "</td></tr>"
              );
            })
            .join("");

          var lamVal = meta.lambda && meta.lambda[curPair] !== undefined ? meta.lambda[curPair] : null;
          var agreeVal =
            curModel === "hmm"
              ? "100% (champion)"
              : meta.agreement && meta.agreement[curModel] !== undefined
              ? (meta.agreement[curModel] * 100).toFixed(1) + "% agreement with champion HMM"
              : "";
          var metaChips =
            '<div class="chip-row" style="margin:0 0 12px">' +
            (lamVal !== null ? '<span class="rchip">Jump λ (' + esc(ser.label) + ") = " + esc(num(lamVal, 1)) + "</span>" : "") +
            (agreeVal ? '<span class="rchip">' + esc(agreeVal) + "</span>" : "") +
            "</div>";

          var fcRows = (meta.forecasters || [])
            .map(function (e) {
              return (
                "<tr><td>" +
                esc(e.estimator) +
                '</td><td class="num">' +
                num(e.threshold, 2) +
                '</td><td class="num">' +
                num(e.val && e.val.pr_auc, 3) +
                '</td><td class="num">' +
                num(e.test && e.test.pr_auc, 3) +
                '</td><td class="num">' +
                num(e.test && e.test.brier, 4) +
                "</td></tr>"
              );
            })
            .join("");

          root.innerHTML =
            '<div class="ctrl-row"><div class="seg-group">' +
            mBtns +
            '</div><div class="seg-group">' +
            pBtns +
            "</div></div>" +
            metaChips +
            '<p class="tx2" style="margin:0 0 14px;font-size:14px">' +
            esc((meta.model_notes && meta.model_notes[curModel]) || "") +
            ' The live ledger runs on the champion HMM; research lenses exist to be compared, not believed.</p><div class="card"><h3>' +
            esc(ser.label) +
            " under " +
            esc(LABELS[curModel]) +
            '</h3><canvas id="ml-chart"></canvas></div><div class="card" style="margin-top:16px"><h3>Three lenses side by side (' +
            esc(ser.label) +
            ')</h3><canvas id="ml-ribbon"></canvas></div><div class="two-col" style="margin-top:16px"><div class="card scroll"><h3>Anatomy · ' +
            esc(LABELS[curModel]) +
            '</h3><table><thead><tr><th>pair</th><th class="num">calm</th><th class="num">crisis</th><th class="num">vol calm</th><th class="num">vol crisis</th><th class="num">mean run</th><th class="num">switches/yr</th><th class="num">vol order</th></tr></thead><tbody>' +
            statRows +
            '</tbody></table></div><div class="card scroll"><h3>Forecaster engines (never accuracy)</h3><table><thead><tr><th>engine</th><th class="num">thr</th><th class="num">val PR-AUC</th><th class="num">test PR-AUC</th><th class="num">test Brier</th></tr></thead><tbody>' +
            fcRows +
            "</tbody></table></div></div>";

          redrawModelCharts();

          root.querySelectorAll("[data-ml-m]").forEach(function (b) {
            b.addEventListener("click", function () {
              curModel = b.getAttribute("data-ml-m");
              render();
            });
          });
          root.querySelectorAll("[data-ml-p]").forEach(function (b) {
            b.addEventListener("click", function () {
              curPair = b.getAttribute("data-ml-p");
              render();
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 12. STRATEGY LAB
  // =========================================================================
  function initStrategyLab(gen) {
    var root = document.getElementById("strategy-lab-app");
    if (!root) return;
    fetchJSON("data/strategy_lab.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        var curUni = data.order[0] || "fx";
        var curSplit = "test";
        var NAMES = ["S1_trend", "S2_meanrev", "S3_regime_gate", "BLEND"];
        var pal = palette();
        var LINE = { S1_trend: pal.trend, S2_meanrev: pal.chop, S3_regime_gate: pal.calm, BLEND: pal.tx1 };

        function drawMultiLine(canvas, dates, seriesMap, opts) {
          if (!canvas || !dates || dates.length < 2) return;
          var sz = setupCanvas(canvas, (opts && opts.height) || 260, opts);
          var ctx = sz.ctx;
          var w = sz.w;
          var h = sz.h;
          var compact = sz.compact;
          ctx.clearRect(0, 0, w, h);
          var padL = compact ? 42 : 54;
          var padR = compact ? 10 : 14;
          var padT = 16;
          var padB = compact ? 24 : 28;
          var pw = w - padL - padR;
          var ph = h - padT - padB;
          var allV = [];
          NAMES.forEach(function (n) {
            (seriesMap[n] || []).forEach(function (v) { if (v !== null) allV.push(v); });
          });
          if (!allV.length) return;
          var lo = Math.min.apply(null, allV);
          var hi = Math.max.apply(null, allV);
          var span = hi - lo || 0.1;
          var tMin = Date.parse(dates[0]);
          var tMax = Date.parse(dates[dates.length - 1]);
          var tSpan = tMax - tMin || 1;
          function xAt(i) { return padL + (i * pw) / (dates.length - 1); }
          function yAt(v) { return padT + ph - ((v - lo) / span) * ph; }

          ctx.strokeStyle = pal.grid;
          ctx.fillStyle = pal.tx3;
          ctx.font = (compact ? "10px " : "11px ") + pal.mono;
          ctx.textAlign = "right";
          for (var g = 0; g <= 4; g++) {
            var gy = padT + (ph * g) / 4;
            var v = hi - (span * g) / 4;
            ctx.beginPath();
            ctx.moveTo(padL, gy);
            ctx.lineTo(w - padR, gy);
            ctx.stroke();
            var yLbl = opts && opts.pct ? Math.round(v * 100) + "%" : v.toFixed(compact && Math.abs(v) >= 10 ? 1 : 2);
            ctx.fillText(yLbl, padL - 5, gy + 4);
          }

          var lastLabelRight = -Infinity;
          var vRow = 0;
          (opts && opts.vlines ? opts.vlines : []).forEach(function (vl) {
            var ts = Date.parse(vl.date);
            if (ts > tMin && ts < tMax) {
              var vx = padL + ((ts - tMin) / tSpan) * pw;
              ctx.save();
              ctx.setLineDash([4, 4]);
              ctx.strokeStyle = pal.tx2;
              ctx.beginPath();
              ctx.moveTo(vx, padT);
              ctx.lineTo(vx, padT + ph);
              ctx.stroke();
              ctx.restore();
              ctx.fillStyle = pal.tx2;
              var lbl = compact && vl.shortLabel ? vl.shortLabel : vl.label;
              var estW = lbl.length * (compact ? 6.2 : 6.8);
              if (vx < lastLabelRight + 6) vRow = (vRow + 1) % 2;
              else vRow = 0;
              var ly = padT + 11 + vRow * 12;
              if (vx + estW + 6 > w - padR) {
                ctx.textAlign = "right";
                ctx.fillText(lbl, vx - 4, ly);
                lastLabelRight = vx;
              } else {
                ctx.textAlign = "left";
                ctx.fillText(lbl, vx + 4, ly);
                lastLabelRight = vx + estW + 4;
              }
            }
          });

          NAMES.forEach(function (n) {
            var arr = seriesMap[n];
            if (!arr) return;
            ctx.strokeStyle = LINE[n];
            ctx.lineWidth = n === "BLEND" ? 2.1 : 1.25;
            ctx.beginPath();
            arr.forEach(function (v, idx) {
              if (v === null) return;
              if (idx === 0) ctx.moveTo(xAt(idx), yAt(v));
              else ctx.lineTo(xAt(idx), yAt(v));
            });
            ctx.stroke();
          });

          ctx.fillStyle = pal.tx3;
          ctx.font = (compact ? "10px " : "11px ") + pal.mono;
          var spanDays = tSpan / 86400000;
          var ticks = compact ? 2 : 4;
          for (var k = 0; k <= ticks; k++) {
            var i = Math.round(((dates.length - 1) * k) / ticks);
            ctx.textAlign = k === 0 ? "left" : k === ticks ? "right" : "center";
            ctx.fillText(formatAxisDate(dates[i], compact, spanDays), xAt(i), h - 7);
          }
        }

        function redrawStrategyCharts() {
          var u = data.universes[curUni];
          if (!u) return;
          drawMultiLine(document.getElementById("sl-eq"), u.dates, u.equity, {
            height: 270,
            vlines: [
              { date: u.val_start, label: "val →", shortLabel: "val →" },
              { date: u.test_start, label: "test (frozen) →", shortLabel: "test →" },
            ],
          });
          drawMultiLine(document.getElementById("sl-dd"), u.dates, u.drawdown, { height: 170, pct: true });
        }
        onViewportResize(gen, redrawStrategyCharts);

        function render() {
          var u = data.universes[curUni];
          if (!u) return;
          var uBtns = data.order
            .map(function (k) {
              return '<button type="button" class="seg' + (k === curUni ? " active" : "") + '" data-sl-u="' + esc(k) + '">' + esc(data.universes[k].label) + "</button>";
            })
            .join("");
          var sBtns = ["test", "val", "train", "all"]
            .map(function (sp) {
              return '<button type="button" class="seg' + (sp === curSplit ? " active" : "") + '" data-sl-s="' + sp + '">' + sp + "</button>";
            })
            .join("");

          var metRows = (u.metrics || [])
            .filter(function (r) { return r.split === curSplit; })
            .map(function (r) {
              var cagr = r.cagr != null ? (r.cagr >= 0 ? "+" : "") + (r.cagr * 100).toFixed(1) + "%" : "—";
              var vol = r.ann_vol != null ? (r.ann_vol * 100).toFixed(1) + "%" : "—";
              var sh = r.sharpe != null ? (r.sharpe >= 0 ? "+" : "") + Number(r.sharpe).toFixed(2) : "—";
              var dd = r.max_drawdown != null ? (r.max_drawdown * 100).toFixed(1) + "%" : "—";
              var turn = r.turnover_ann != null ? num(r.turnover_ann, 1) + "×" : "—";
              var cd = r.cost_drag != null ? (r.cost_drag * 100).toFixed(1) + "%" : "—";
              var hit = r.hit_rate != null ? (r.hit_rate * 100).toFixed(1) + "%" : "—";
              return (
                "<tr><td>" +
                esc(r.strategy) +
                "</td><td>" +
                esc(r.kind) +
                '</td><td class="num">' +
                cagr +
                '</td><td class="num">' +
                vol +
                '</td><td class="num">' +
                sh +
                '</td><td class="num">' +
                dd +
                '</td><td class="num">' +
                turn +
                '</td><td class="num">' +
                cd +
                '</td><td class="num">' +
                hit +
                "</td></tr>"
              );
            })
            .join("");

          var attrRows = (u.attribution || [])
            .map(function (r) {
              var sh = r.sharpe_net != null ? (r.sharpe_net >= 0 ? "+" : "") + Number(r.sharpe_net).toFixed(2) : "—";
              var ar = r.ann_ret_net != null ? (r.ann_ret_net >= 0 ? "+" : "") + (r.ann_ret_net * 100).toFixed(1) + "%" : "—";
              return (
                "<tr><td>" +
                esc(r.strategy) +
                "</td><td>" +
                regimePill(r.regime) +
                '</td><td class="num">' +
                (r.days || 0) +
                '</td><td class="num">' +
                sh +
                '</td><td class="num">' +
                ar +
                "</td></tr>"
              );
            })
            .join("");

          var corrKeys = Object.keys(u.corr || {});
          var corrHtml = corrKeys.length
            ? '<div class="card scroll"><h3>Strategy return correlation (net)</h3><table><thead><tr><th>strategy</th>' +
              corrKeys.map(function (k) { return '<th class="num">' + esc(k) + "</th>"; }).join("") +
              "</tr></thead><tbody>" +
              corrKeys
                .map(function (rKey) {
                  return (
                    "<tr><td><strong>" +
                    esc(rKey) +
                    "</strong></td>" +
                    corrKeys
                      .map(function (cKey) {
                        var v = u.corr[rKey] && u.corr[rKey][cKey];
                        return '<td class="num">' + (v != null ? Number(v).toFixed(2) : "—") + "</td>";
                      })
                      .join("") +
                    "</tr>"
                  );
                })
                .join("") +
              "</tbody></table></div>"
            : "";

          var replayRows = ((u.stress && u.stress.replays) || [])
            .map(function (r) {
              var ret = r.return != null ? (r.return >= 0 ? "+" : "") + (r.return * 100).toFixed(1) + "%" : "—";
              var mdd = r.max_drawdown != null ? (r.max_drawdown * 100).toFixed(1) + "%" : "—";
              var wd = r.worst_day != null ? (r.worst_day * 100).toFixed(1) + "%" : "—";
              return (
                "<tr><td>" +
                esc(r.window) +
                "</td><td>" +
                esc(r.strategy) +
                '</td><td class="num">' +
                ret +
                '</td><td class="num">' +
                mdd +
                '</td><td class="num">' +
                wd +
                '</td><td class="num">' +
                (r.days || 0) +
                "</td></tr>"
              );
            })
            .join("");

          var beRows = ((u.stress && u.stress.breakeven) || [])
            .map(function (r) {
              var gs = r.gross_sharpe != null ? (r.gross_sharpe >= 0 ? "+" : "") + Number(r.gross_sharpe).toFixed(2) : "—";
              var ns = r.sharpe_at_1x != null ? (r.sharpe_at_1x >= 0 ? "+" : "") + Number(r.sharpe_at_1x).toFixed(2) : "—";
              return (
                "<tr><td>" +
                esc(r.strategy) +
                '</td><td class="num">' +
                gs +
                '</td><td class="num">' +
                ns +
                '</td><td class="num">' +
                num(r.breakeven_cost_mult, 2) +
                "×</td></tr>"
              );
            })
            .join("");

          var bootRows = ((u.stress && u.stress.bootstrap) || [])
            .map(function (r) {
              return (
                "<tr><td>" +
                esc(r.strategy) +
                '</td><td class="num">' +
                (r.median_max_dd != null ? (r.median_max_dd * 100).toFixed(1) + "%" : "—") +
                '</td><td class="num">' +
                (r.p5_pain_max_dd != null ? (r.p5_pain_max_dd * 100).toFixed(1) + "%" : "—") +
                '</td><td class="num">' +
                (r.p95_max_dd != null ? (r.p95_max_dd * 100).toFixed(1) + "%" : "—") +
                "</td></tr>"
              );
            })
            .join("");

          var legend = NAMES.map(function (n) {
            return '<span class="mono" style="font-size:11.5px;color:' + esc(LINE[n]) + '">━ ' + esc(n) + "</span>";
          }).join("");

          root.innerHTML =
            '<div class="seg-group" style="margin-bottom:14px">' +
            uBtns +
            '</div><div class="card" style="border-color:var(--chop);margin-bottom:16px"><strong class="chop">Research demonstration on daily data — not a live trading system.</strong><p class="tx2" style="margin:4px 0 0;font-size:13.5px">Every number is net of volatility-scaled costs with the lag law enforced inside the engine. Gross and net always appear side by side.</p></div>' +
            '<div class="card"><div class="kv" style="flex-wrap:wrap;gap:8px;margin-bottom:8px"><strong>Net equity (equal weight)</strong><div style="display:flex;gap:6px 12px;flex-wrap:wrap">' +
            legend +
            '</div></div><canvas id="sl-eq"></canvas><h3 style="margin-top:16px">Drawdowns</h3><canvas id="sl-dd"></canvas></div>' +
            '<div class="card scroll" style="margin-top:16px"><div class="kv" style="flex-wrap:wrap;gap:8px;margin-bottom:10px"><h3>Metrics — ' +
            esc(curSplit) +
            '</h3><div class="seg-group">' +
            sBtns +
            '</div></div><table><thead><tr><th>strategy</th><th>kind</th><th class="num">CAGR</th><th class="num">ann vol</th><th class="num">Sharpe</th><th class="num">max DD</th><th class="num">turnover/yr</th><th class="num">cost drag</th><th class="num">hit rate</th></tr></thead><tbody>' +
            metRows +
            '</tbody></table></div><div class="two-col" style="margin-top:16px">' +
            (attrRows
              ? '<div class="card scroll"><h3>Per-regime attribution (net)</h3><table><thead><tr><th>strategy</th><th>regime</th><th class="num">days</th><th class="num">net Sharpe</th><th class="num">ann ret</th></tr></thead><tbody>' +
                attrRows +
                "</tbody></table></div>"
              : "") +
            corrHtml +
            '</div><div class="two-col" style="margin-top:16px"><div class="card scroll"><h3>Breakeven cost multiplier</h3><table><thead><tr><th>strategy</th><th class="num">gross Sharpe</th><th class="num">net Sharpe</th><th class="num">breakeven ×</th></tr></thead><tbody>' +
            beRows +
            '</tbody></table></div><div class="card scroll"><h3>Bootstrapped 1y max drawdown</h3><table><thead><tr><th>strategy</th><th class="num">median</th><th class="num">5th pct pain</th><th class="num">95th pct</th></tr></thead><tbody>' +
            bootRows +
            "</tbody></table></div></div>" +
            (replayRows
              ? '<div class="card scroll" style="margin-top:16px"><h3>Historical stress replays (SNB · COVID · 2022)</h3><table><thead><tr><th>stress episode</th><th>strategy</th><th class="num">return</th><th class="num">max DD</th><th class="num">worst day</th><th class="num">days</th></tr></thead><tbody>' +
                replayRows +
                "</tbody></table></div>"
              : "") +
            (u.stress && u.stress.verdicts && u.stress.verdicts.costs
              ? '<p class="tx2" style="margin-top:12px;font-size:13.5px">' + esc(u.stress.verdicts.costs) + "</p>"
              : "");

          redrawStrategyCharts();

          root.querySelectorAll("[data-sl-u]").forEach(function (b) {
            b.addEventListener("click", function () {
              curUni = b.getAttribute("data-sl-u");
              render();
            });
          });
          root.querySelectorAll("[data-sl-s]").forEach(function (b) {
            b.addEventListener("click", function () {
              curSplit = b.getAttribute("data-sl-s");
              render();
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 13. ARCADE — WEEKLY CALIBRATION GAME (LOCK-BEFORE-REVEAL)
  // =========================================================================
  function initArcade(gen) {
    var root = document.getElementById("arcade-app");
    if (!root) return;
    fetchJSON("data/arcade.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        var KEY = "fxradar_arcade_v1";
        function loadStore() {
          try {
            return JSON.parse(localStorage.getItem(KEY) || "{}");
          } catch (e) {
            return {};
          }
        }
        function saveStore(s) {
          try {
            localStorage.setItem(KEY, JSON.stringify(s));
          } catch (e) {}
        }
        var store = loadStore();

        function computeStreak(days) {
          if (!days || !days.length) return 0;
          var uniq = Array.from(new Set(days)).sort();
          var streak = 1;
          for (var i = uniq.length - 1; i > 0; i--) {
            var diff = Math.round((Date.parse(uniq[i]) - Date.parse(uniq[i - 1])) / 86400000);
            if (diff === 1) streak++;
            else break;
          }
          return streak;
        }

        function computeRank(nCalls, nStorms, methRead) {
          var pts = nCalls * 2 + nStorms + (methRead ? 2 : 0);
          if (pts >= 10) return "Chief Meteorologist";
          if (pts >= 6) return "Regime Forecaster";
          if (pts >= 3) return "Watch Officer";
          return "Apprentice Observer";
        }

        function render() {
          var nick = store.nick || "";
          if (nick) {
            var todayIso = new Date().toISOString().slice(0, 10);
            store.visitDays = store.visitDays || {};
            store.visitDays[nick] = store.visitDays[nick] || [];
            if (store.visitDays[nick].indexOf(todayIso) < 0) {
              store.visitDays[nick].push(todayIso);
              saveStore(store);
            }
          }
          var calls = (store.calls && store.calls[nick]) || {};
          var stormsRead = (store.storms && store.storms[nick]) || [];
          var methRead = !!(store.methodologyRead || (store.meth && store.meth[nick]));
          var nCalls = Object.keys(calls).length;
          var streak = nick ? computeStreak((store.visitDays && store.visitDays[nick]) || []) : 0;
          var rank = computeRank(nCalls, stormsRead.length, methRead);
          var badges = [
            { name: "first call", ok: nCalls >= 1 },
            { name: "storm historian", ok: stormsRead.length >= 3 },
            { name: "full gallery", ok: stormsRead.length >= (data.storms || []).length && (data.storms || []).length > 0 },
            { name: "methodology reader", ok: methRead },
          ];

          var cardMap = {};
          (data.cards || []).forEach(function (c) {
            cardMap[c.pair + "_" + c.week_key] = c;
          });
          var seasonRows = Object.keys(calls)
            .sort()
            .reverse()
            .map(function (cid) {
              var parts = cid.split("_");
              var metaC = cardMap[cid];
              var userPct = Math.round((calls[cid] || 0) * 100) + "%";
              var modPct = metaC ? Math.round((metaC.model_risk || 0) * 100) + "%" : "—";
              return (
                "<tr><td>" +
                esc(metaC ? metaC.label : parts[0]) +
                '</td><td class="mono">' +
                esc(parts.slice(1).join("_") || "—") +
                '</td><td class="num">' +
                userPct +
                '</td><td class="num beacon">' +
                modPct +
                '</td><td class="tx3">awaiting 5d resolution</td></tr>'
              );
            })
            .join("");

          var seasonLedgerHtml = nick
            ? '<div class="card scroll" style="margin-top:16px"><h3>Season ledger · ' +
              esc(nick) +
              "</h3>" +
              (seasonRows
                ? '<table><thead><tr><th>market</th><th>week</th><th class="num">your call</th><th class="num">model</th><th>status</th></tr></thead><tbody>' +
                  seasonRows +
                  "</tbody></table>"
                : '<p class="tx3" style="margin:0;font-size:13px">No calls locked yet. Lock a 5-day transition probability above to start your calibration ledger.</p>') +
              "</div>"
            : "";

          var callCards = !nick
            ? '<div class="state"><strong>Enter a nickname to play.</strong>Stored locally in your browser only — no account, no email, no money.</div>'
            : '<div class="kpi-row" style="margin-bottom:16px">' +
              '<div class="card"><h3>Observatory</h3><div style="font-size:18px;font-weight:500">' + esc(nick) + '</div><div class="tx3 mono" style="font-size:12px">' + nCalls + " locked call(s)</div></div>" +
              '<div class="card"><h3>Rank</h3><div style="font-size:18px;font-weight:500">' + esc(rank) + '</div><div class="tx3" style="font-size:12px">learning &amp; calibration only</div></div>' +
              '<div class="card"><h3>Watch streak</h3><div class="mono" style="font-size:22px">' + streak + ' day' + (streak === 1 ? "" : "s") + '</div><div class="tx3" style="font-size:12px">consecutive visit days</div></div>' +
              '<div class="card"><h3>Learning badges</h3>' +
              badges.map(function (b) { return '<div class="kv"><span>' + esc(b.name) + '</span><span class="' + (b.ok ? "calm" : "tx3") + '">' + (b.ok ? "✓" : "·") + "</span></div>"; }).join("") +
              "</div></div><h2>This week's calls (lock before reveal)</h2><div class=\"grid\">" +
              (data.cards || [])
                .map(function (c) {
                  var cid = c.pair + "_" + c.week_key;
                  var locked = calls[cid];
                  if (locked !== undefined) {
                    return (
                      '<div class="card"><div class="kv"><strong>' +
                      esc(c.label) +
                      "</strong>" +
                      regimePill(c.regime) +
                      '</div><div class="mono tx3" style="font-size:11.5px;margin:6px 0">as of ' +
                      esc(c.call_date) +
                      " · day " +
                      c.days_in_regime +
                      " · " +
                      esc(c.week_key) +
                      '</div><div class="kv"><span>your locked call</span><strong class="mono">' +
                      Math.round(locked * 100) +
                      '%</strong></div><div class="kv"><span>model (revealed after lock)</span><strong class="mono beacon">' +
                      Math.round((c.model_risk || 0) * 100) +
                      '%</strong></div><div class="tx3" style="font-size:12px;margin-top:8px">Both forecasts are judged by Brier score once the 5-day window closes.</div></div>'
                    );
                  }
                  return (
                    '<div class="card"><div class="kv"><strong>' +
                    esc(c.label) +
                    "</strong>" +
                    regimePill(c.regime) +
                    '</div><div class="mono tx3" style="font-size:11.5px;margin:6px 0">as of ' +
                    esc(c.call_date) +
                    " · day " +
                    c.days_in_regime +
                    " · " +
                    esc(c.week_key) +
                    '</div><p class="tx2" style="font-size:13px;margin:0 0 10px">How likely is it that this regime label changes within the next 5 trading days?</p>' +
                    '<div class="kv"><span>your probability</span><strong class="mono" id="arc-val-' +
                    esc(c.pair) +
                    '">25%</strong></div><input type="range" min="0" max="100" step="5" value="25" data-arc-slider="' +
                    esc(c.pair) +
                    '" style="width:100%;margin:8px 0 10px"><button type="button" class="btn" data-arc-lock="' +
                    esc(cid) +
                    '" data-arc-pair="' +
                    esc(c.pair) +
                    '">Lock my call</button></div>'
                  );
                })
                .join("") +
              "</div>" +
              seasonLedgerHtml;

          var gallery = (data.storms || [])
            .map(function (s) {
              var opened = stormsRead.indexOf(s.id) >= 0;
              return (
                '<details class="card" data-arc-storm="' +
                esc(s.id) +
                '" style="padding:14px 18px"><summary style="cursor:pointer;font-weight:500">' +
                (opened ? "✓ " : "") +
                esc(s.title) +
                " — " +
                esc(s.label) +
                " (" +
                esc(s.date) +
                ')</summary><div class="mono tx3" style="font-size:12px;margin:8px 0">siren ' +
                Math.round(s.siren_pct || 0) +
                " · next-day regime: " +
                esc(s.regime_next_day) +
                '</div><p class="tx2" style="margin:0;font-size:13.5px;white-space:pre-line">' +
                esc(s.story) +
                "</p></details>"
              );
            })
            .join("");

          root.innerHTML =
            '<div class="card" style="margin-bottom:16px"><form id="arc-nick-form" style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end"><label style="flex:1 1 180px;min-width:min(180px,100%)">Nickname (local browser storage only)<input id="arc-nick-in" type="text" maxlength="24" value="' +
            esc(nick) +
            '" placeholder="e.g. observer"></label><button type="submit" class="btn">Set nickname</button></form></div>' +
            callCards +
            '<h2>Storm gallery — verified episodes, unlocked by reading</h2><div class="grid">' +
            gallery +
            "</div>";

          document.getElementById("arc-nick-form").addEventListener("submit", function (e) {
            e.preventDefault();
            var raw = (document.getElementById("arc-nick-in").value || "").replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 24);
            if (!raw) return;
            store.nick = raw;
            saveStore(store);
            render();
          });
          root.querySelectorAll("[data-arc-slider]").forEach(function (sl) {
            sl.addEventListener("input", function () {
              var lbl = document.getElementById("arc-val-" + sl.getAttribute("data-arc-slider"));
              if (lbl) lbl.textContent = sl.value + "%";
            });
          });
          root.querySelectorAll("[data-arc-lock]").forEach(function (btn) {
            btn.addEventListener("click", function () {
              var cid = btn.getAttribute("data-arc-lock");
              var pcode = btn.getAttribute("data-arc-pair");
              var sl = root.querySelector('[data-arc-slider="' + pcode + '"]');
              var val = sl ? Number(sl.value) / 100 : 0.25;
              store.calls = store.calls || {};
              store.calls[nick] = store.calls[nick] || {};
              store.calls[nick][cid] = val;
              saveStore(store);
              render();
            });
          });
          root.querySelectorAll("[data-arc-storm]").forEach(function (det) {
            det.addEventListener("toggle", function () {
              if (!det.open || !nick) return;
              var sid = det.getAttribute("data-arc-storm");
              store.storms = store.storms || {};
              store.storms[nick] = store.storms[nick] || [];
              if (store.storms[nick].indexOf(sid) < 0) {
                store.storms[nick].push(sid);
                saveStore(store);
              }
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 14. WEEKLY REPORT VIEWER
  // =========================================================================
  function renderSimpleMarkdown(md) {
    var lines = (md || "").split("\n");
    var html = [];
    var inTable = false;
    var inList = false;
    function inline(s) {
      return esc(s)
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
        .replace(/_([^_]+)_/g, "<em>$1</em>");
    }
    for (var i = 0; i < lines.length; i++) {
      var ln = lines[i].trim();
      if (!ln) {
        if (inTable) { html.push("</tbody></table></div>"); inTable = false; }
        if (inList) { html.push("</ul>"); inList = false; }
        continue;
      }
      if (ln.indexOf("|") === 0 && ln.lastIndexOf("|") > 0) {
        if (/^\|[\s:-]+\|/.test(ln)) continue;
        var cells = ln.slice(1, -1).split("|").map(function (c) { return c.trim(); });
        if (!inTable) {
          inTable = true;
          html.push('<div class="card scroll"><table><thead><tr>' + cells.map(function (c) { return "<th>" + inline(c) + "</th>"; }).join("") + "</tr></thead><tbody>");
        } else {
          html.push("<tr>" + cells.map(function (c) { return "<td>" + inline(c) + "</td>"; }).join("") + "</tr>");
        }
        continue;
      }
      if (inTable) { html.push("</tbody></table></div>"); inTable = false; }
      if (ln.indexOf("- ") === 0) {
        if (!inList) { inList = true; html.push("<ul>"); }
        html.push("<li>" + inline(ln.slice(2)) + "</li>");
        continue;
      }
      if (inList) { html.push("</ul>"); inList = false; }
      if (ln.indexOf("### ") === 0) html.push("<h3>" + inline(ln.slice(4)) + "</h3>");
      else if (ln.indexOf("## ") === 0) html.push("<h2>" + inline(ln.slice(3)) + "</h2>");
      else if (ln.indexOf("# ") === 0) html.push('<h2 style="margin-top:8px">' + inline(ln.slice(2)) + "</h2>");
      else if (ln === "---") html.push('<hr style="border:0;border-top:1px solid var(--line);margin:20px 0">');
      else html.push("<p>" + inline(ln) + "</p>");
    }
    if (inTable) html.push("</tbody></table></div>");
    if (inList) html.push("</ul>");
    return html.join("\n");
  }

  function initWeekly(gen) {
    var root = document.getElementById("weekly-app");
    if (!root) return;
    fetchJSON("data/weekly.json")
      .then(function (data) {
        if (gen !== mountGen) return;
        var reports = data.reports || [];
        if (!reports.length) return;
        var cur = 0;
        function render() {
          var r = reports[cur];
          var btns = reports
            .map(function (rep, idx) {
              return '<button type="button" class="seg' + (idx === cur ? " active" : "") + '" data-wk="' + idx + '">' + esc(rep.date) + "</button>";
            })
            .join("");
          root.innerHTML =
            '<div class="seg-group" style="margin-bottom:14px">' +
            btns +
            '</div><div class="card" style="margin-bottom:16px"><h3>Week of ' +
            esc(r.date) +
            '</h3><p style="margin:0 0 6px;font-weight:500">' +
            esc(r.title) +
            '</p><p class="tx2" style="margin:0 0 8px">' +
            esc(r.summary) +
            '</p><div style="font-size:13px"><a href="feed.xml">RSS feed (feed.xml) ↗</a></div></div><div class="card" style="overflow-wrap:break-word">' +
            renderSimpleMarkdown(r.markdown) +
            "</div>";
          root.querySelectorAll("[data-wk]").forEach(function (b) {
            b.addEventListener("click", function () {
              cur = Number(b.getAttribute("data-wk"));
              render();
            });
          });
        }
        render();
      })
      .catch(function () {});
  }

  // =========================================================================
  // 15. SOFT-NAVIGATION MOUNT LIFECYCLE + IDLE CACHE PREWARM
  // =========================================================================
  function mountPage(pageName) {
    runCleanups();
    var gen = ++mountGen;
    var page = pageName || document.body.getAttribute("data-page") || "";
    if (page === "overview") initOverview(gen);
    else if (page === "ask") initAsk(gen);
    else if (page === "briefing") initBriefing(gen);
    else if (page === "pairs") initPairs(gen);
    else if (page === "treasury") initTreasury(gen);
    else if (page === "storms") initStorms(gen);
    else if (page === "proof") initProof(gen);
    else if (page === "advisor") initAdvisor(gen);
    else if (page === "regime-space") initRegimeSpace(gen);
    else if (page === "probability-space") initProbabilitySpace(gen);
    else if (page === "model-lab") initModelLab(gen);
    else if (page === "strategy-lab") initStrategyLab(gen);
    else if (page === "arcade") initArcade(gen);
    else if (page === "weekly") initWeekly(gen);
    else if (page === "methodology") {
      // Unlock Arcade's "methodology reader" badge locally when visiting Methodology.
      try {
        var arc = JSON.parse(localStorage.getItem("fxradar_arcade_v1") || "{}");
        arc.methodologyRead = true;
        localStorage.setItem("fxradar_arcade_v1", JSON.stringify(arc));
      } catch (_e) {}
    }
    // Static pages ("methodology", "metrics") keep their baked HTML after runCleanups().
  }

  window.__fxRadarUiReady = true;
  window.__fxRadarRuntime = {
    mountPage: mountPage,
    cleanup: runCleanups,
    jsonCache: JSON_CACHE,
    whisperCache: whisperState,
  };

  window.addEventListener("fx:navigate", function (e) {
    var next = (e && e.detail && e.detail.page) || document.body.getAttribute("data-page");
    mountPage(next);
  });
  window.addEventListener("pagehide", runCleanups);

  mountPage(document.body.getAttribute("data-page"));
  scheduleIdleWarm();
})();
