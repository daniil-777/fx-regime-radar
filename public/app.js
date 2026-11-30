// Progressive shell controller: mobile drawer + swipe-close, bottom tab bar sync,
// instant soft-navigation router + hover prefetch, SW registration, and stale-build badge.
(function () {
  "use strict";

  var btn = document.getElementById("nav-toggle");
  var tabMore = document.getElementById("tab-more");
  var sidebar = document.getElementById("sidebar");
  var backdrop = document.getElementById("nav-backdrop");
  var mbarPage = document.getElementById("mbar-page");
  function setNav(open) {
    document.body.classList.toggle("nav-open", open);
    if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (tabMore) tabMore.setAttribute("aria-expanded", open ? "true" : "false");
  }
  function toggleNav() {
    setNav(!document.body.classList.contains("nav-open"));
  }
  if (btn) btn.addEventListener("click", toggleNav);
  if (tabMore) tabMore.addEventListener("click", toggleNav);
  if (backdrop) {
    backdrop.addEventListener("click", function () { setNav(false); });
  }
  if (sidebar) {
    var touchStartX = 0;
    var touchStartY = 0;
    var trackingSwipe = false;
    sidebar.addEventListener(
      "touchstart",
      function (e) {
        if (!document.body.classList.contains("nav-open") || !e.touches || e.touches.length !== 1) return;
        touchStartX = e.touches[0].clientX;
        touchStartY = e.touches[0].clientY;
        trackingSwipe = true;
      },
      { passive: true }
    );
    sidebar.addEventListener(
      "touchmove",
      function (e) {
        if (!trackingSwipe || !e.touches || e.touches.length !== 1) return;
        var dx = e.touches[0].clientX - touchStartX;
        var dy = e.touches[0].clientY - touchStartY;
        if (Math.abs(dy) > Math.abs(dx) && Math.abs(dy) > 14) {
          trackingSwipe = false;
        } else if (dx < -54 && Math.abs(dx) > Math.abs(dy) * 1.35) {
          trackingSwipe = false;
          setNav(false);
        }
      },
      { passive: true }
    );
    sidebar.addEventListener("touchend", function () { trackingSwipe = false; }, { passive: true });
    sidebar.addEventListener("touchcancel", function () { trackingSwipe = false; }, { passive: true });
  }
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") setNav(false);
  });

  // ---- instant client-side soft-navigation + hover prefetch ---------------------------------
  var BASE_DIR = location.pathname.replace(/[^/]*$/, "");
  var SHELL_PAGES = { "index.html": true };
  var NAV_LABELS = {};
  var sbLinks = document.querySelectorAll("#sidebar nav a");
  for (var i = 0; i < sbLinks.length; i++) {
    var hAttr = sbLinks[i].getAttribute("href") || "";
    if (hAttr && hAttr.indexOf("/") < 0 && hAttr.slice(-5) === ".html") {
      SHELL_PAGES[hAttr] = true;
      NAV_LABELS[hAttr] = (sbLinks[i].textContent || "").trim();
    }
  }

  function resolveShellFile(href) {
    try {
      var u = new URL(href, location.href);
      if (u.origin !== location.origin) return null;
      if (u.pathname.indexOf(BASE_DIR) !== 0) return null;
      var rel = u.pathname.slice(BASE_DIR.length) || "index.html";
      if (rel.indexOf("/") >= 0 || !SHELL_PAGES[rel]) return null;
      return { file: rel, url: u };
    } catch (e) {
      return null;
    }
  }

  var PAGE_CACHE = new Map();
  var mainEl = document.querySelector("main");
  var initialTarget = resolveShellFile(location.href);
  if (mainEl && initialTarget) {
    PAGE_CACHE.set(
      initialTarget.file,
      Promise.resolve({
        title: document.title,
        page: document.body.getAttribute("data-page") || "",
        mainHtml: mainEl.innerHTML,
        needsUiJs: !!document.querySelector('script[src*="radar-ui.js"]'),
        needsQaJs: !!document.querySelector('script[src*="qa-engine.js"]'),
      })
    );
  }

  function fetchPage(file) {
    if (PAGE_CACHE.has(file)) return PAGE_CACHE.get(file);
    var p = fetch(BASE_DIR + file)
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.text();
      })
      .then(function (htmlText) {
        var doc = new DOMParser().parseFromString(htmlText, "text/html");
        var nextMain = doc.querySelector("main");
        if (!nextMain) throw new Error("missing main");
        return {
          title: doc.title || document.title,
          page: (doc.body && doc.body.getAttribute("data-page")) || "",
          mainHtml: nextMain.innerHTML,
          needsUiJs: !!doc.querySelector('script[src*="radar-ui.js"]'),
          needsQaJs: !!doc.querySelector('script[src*="qa-engine.js"]'),
        };
      })
      .catch(function (err) {
        PAGE_CACHE.delete(file);
        throw err;
      });
    PAGE_CACHE.set(file, p);
    return p;
  }

  function syncActiveNav(file) {
    var links = document.querySelectorAll("#sidebar nav a, .qbar a.qchip, .tabbar a");
    var tabMatched = false;
    for (var j = 0; j < links.length; j++) {
      var lh = links[j].getAttribute("href") || "";
      if (lh === file) {
        links[j].setAttribute("aria-current", "page");
        if (links[j].closest && links[j].closest(".tabbar")) tabMatched = true;
      } else {
        links[j].removeAttribute("aria-current");
      }
    }
    if (tabMore) {
      if (tabMatched) tabMore.removeAttribute("data-active");
      else tabMore.setAttribute("data-active", "true");
    }
    if (mbarPage && NAV_LABELS[file]) {
      mbarPage.textContent = NAV_LABELS[file];
    }
  }

  function finishMount(entry, file, href) {
    function afterQa() {
      if (
        entry.needsUiJs &&
        !window.__fxRadarUiReady &&
        !document.querySelector('script[src*="radar-ui.js"]')
      ) {
        var s = document.createElement("script");
        s.src = BASE_DIR + "radar-ui.js";
        s.defer = true;
        document.body.appendChild(s);
        return;
      }
      window.dispatchEvent(
        new CustomEvent("fx:navigate", { detail: { page: entry.page, file: file, url: href } })
      );
    }
    if (entry.needsQaJs && !window.FXRadarQA) {
      var existingQa = document.querySelector('script[src*="qa-engine.js"]');
      if (existingQa) {
        existingQa.addEventListener("load", afterQa, { once: true });
        existingQa.addEventListener("error", afterQa, { once: true });
        return;
      }
      var qs = document.createElement("script");
      qs.src = BASE_DIR + "qa-engine.js";
      qs.defer = true;
      qs.addEventListener("load", afterQa, { once: true });
      qs.addEventListener("error", afterQa, { once: true });
      document.body.appendChild(qs);
      return;
    }
    afterQa();
  }

  var navSeq = 0;
  function navigateTo(target, push) {
    if (!mainEl || !window.DOMParser || !window.history || !history.pushState) {
      location.assign(target.url.href);
      return;
    }
    var seq = ++navSeq;
    fetchPage(target.file)
      .then(function (entry) {
        if (seq !== navSeq) return;
        document.title = entry.title;
        document.body.setAttribute("data-page", entry.page);
        mainEl.innerHTML = entry.mainHtml;
        syncActiveNav(target.file);
        setNav(false);
        if (push) {
          history.pushState(
            { file: target.file },
            entry.title,
            target.url.pathname + target.url.search + target.url.hash
          );
        }
        if (target.url.hash) {
          var anchor = document.getElementById(target.url.hash.slice(1));
          if (anchor) anchor.scrollIntoView();
          else window.scrollTo(0, 0);
        } else {
          window.scrollTo(0, 0);
        }
        finishMount(entry, target.file, target.url.href);
      })
      .catch(function () {
        if (seq === navSeq) location.assign(target.url.href);
      });
  }

  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) {
      return;
    }
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (!a || !a.closest("#sidebar, .qbar, .mbar, .tabbar, main")) return;
    if ((a.target && a.target !== "_self") || a.hasAttribute("download")) return;
    var raw = a.getAttribute("href") || "";
    if (!raw || raw.charAt(0) === "#") return;
    var target = resolveShellFile(a.href);
    if (!target) return;
    if (target.url.pathname === location.pathname && target.url.search === location.search) {
      e.preventDefault();
      setNav(false);
      if (!target.url.hash) window.scrollTo(0, 0);
      return;
    }
    e.preventDefault();
    navigateTo(target, true);
  });

  function maybePrefetch(el) {
    if (!el || (navigator.connection && navigator.connection.saveData)) return;
    var a = el.closest ? el.closest("#sidebar nav a[href], .qbar a[href], .tabbar a[href]") : null;
    if (!a) return;
    var target = resolveShellFile(a.href);
    if (target && !PAGE_CACHE.has(target.file)) {
      fetchPage(target.file).catch(function () {});
    }
  }
  document.addEventListener("pointerover", function (e) {
    if (e.pointerType === "touch") return;
    maybePrefetch(e.target);
  });
  document.addEventListener("focusin", function (e) {
    maybePrefetch(e.target);
  });

  window.addEventListener("popstate", function () {
    var target = resolveShellFile(location.href);
    if (target) navigateTo(target, false);
  });

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("sw.js").catch(function () {});
    });
  }

  var meta = document.querySelector("[data-through]");
  fetch("state.json", { cache: "no-cache" })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (fresh) {
      if (!fresh || !meta) return;
      if (fresh.data_through && fresh.data_through !== meta.getAttribute("data-through")) {
        var b = document.createElement("p");
        b.className = "badge";
        b.setAttribute("role", "status");
        b.textContent = "A newer reading is published — reload for " + fresh.data_through;
        var main = document.querySelector("main");
        if (main) main.insertBefore(b, main.firstChild);
      }
    })
    .catch(function () {});
})();
