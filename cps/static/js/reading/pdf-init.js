// Scriptorium – based on Calibre-Web Automated · Copyright (C) 2026 Mrcoloo · SPDX-License-Identifier: GPL-3.0-or-later
// pdf.js viewer options. A classic script, so it runs before the viewer module fires the event.
(function () {
  "use strict";
  var cfg = JSON.parse(document.getElementById("pdf-config").textContent);
  var requestedPage = cfg.progressUrl ? Number(cfg.resumePage) || 1 : 1;
  var isVerso = document.documentElement.classList.contains("verso-pdf");
  var quality = new URLSearchParams(location.search).get("pdf_quality");
  if (quality !== "sharp" && quality !== "native") {
    try { quality = localStorage.getItem("verso-pdf-quality"); } catch (e) {}
  }
  if (quality !== "sharp" && quality !== "native") {
    quality = matchMedia("(pointer:fine)").matches && (navigator.deviceMemory || 4) >= 4 ? "sharp" : "native";
  }
  if (isVerso) document.documentElement.dataset.versoPdfQuality = quality;
  if (cfg.progressUrl) {
    var hashPage = new URLSearchParams(location.hash.slice(1)).get("page");
    if (hashPage && /^\d+$/.test(hashPage)) requestedPage = Math.max(1, Number(hashPage));
    else if (!location.hash) history.replaceState(null, "", "#page=" + requestedPage);
  }
  window.addEventListener("webviewerloaded", function () {
    var o = window.PDFViewerApplicationOptions;
    o.set("disableAutoFetch", true);
    o.set("disableRange", false);
    o.set("disableStream", true);
    o.set("disablePreferences", true);
    o.set("sidebarViewOnLoad", 0);
    o.set("cMapUrl", cfg.cMapUrl);
    o.set("imageResourcesPath", cfg.imageResourcesPath);
    o.set("workerSrc", cfg.workerSrc);
    o.set("defaultUrl", cfg.defaultUrl);
    if (isVerso) {
      o.set("cursorToolOnLoad", 1);
      o.set("defaultZoomDelay", 100);
      // Keep a bounded page canvas even on large or high-DPI displays.
      o.set("maxCanvasPixels", (navigator.deviceMemory || 4) >= 8 ? 2 ** 26 : 2 ** 25);
      o.set("viewerCssTheme", document.documentElement.dataset.theme === "dark" ? 2 : 1);
      o.set("enableScripting", false);
      o.set("isEvalSupported", false);
      window.PDFViewerApplication.initializedPromise.then(initVersoPdf);
    }
  });

  function initVersoPdf() {
    var app = window.PDFViewerApplication, viewer = app.pdfViewer;
    var root = document.documentElement;
    var layout = document.getElementById("versoPdfLayout");
    var fit = document.getElementById("versoPdfFit");
    var fullscreen = document.getElementById("versoPdfFullscreen");
    var focusControls = document.getElementById("versoPdfFocusControls");
    var showControls = document.getElementById("versoPdfShowControls");
    var exit = document.getElementById("versoPdfExitFocus");
    var container = document.getElementById("viewerContainer");
    if (!layout || !viewer) return;
    // PDF.js 4.5 ScrollMode and SpreadMode values; native rendering queue retained.
    var modes = {vertical:[0,0], horizontal:[1,0], spreads:[0,2], paired:[0,1], page:[3,0],
      pageSpreads:[3,2], pagePaired:[3,1], wrapped:[2,0], wrappedSpreads:[2,2], wrappedPaired:[2,1]};
    // Keep PDF.js's original event handlers, permissions and accessibility state.
    // Move the actual controls rather than duplicate them or dispatch synthetic clicks.
    var right = document.getElementById("toolbarViewerRight");
    ["firstPage","lastPage","pageRotateCcw","pageRotateCw","cursorSelectTool","cursorHandTool","viewBookmark","documentProperties"].forEach(function(id) {
      var control = document.getElementById(id);
      if (!control || !right) return;
      control.classList.remove("secondaryToolbarButton", "visibleMediumView");
      control.classList.add("toolbarButton", "verso-direct-tool");
      if (control.title) control.setAttribute("aria-label",control.title);
      right.appendChild(control);
    });
    var qualitySelect = document.getElementById("versoPdfQuality");
    qualitySelect.value = quality;
    qualitySelect.addEventListener("change", function() {
      var page = viewer.currentPageNumber;
      var url = new URL(location.href);
      url.searchParams.set("pdf_quality", qualitySelect.value);
      // Reload with a new rendering policy and the current page, not the cover.
      url.hash = "page=" + page + "&zoom=" + encodeURIComponent(viewer.currentScaleValue === String(viewer.currentScale) ? Math.round(viewer.currentScale * 100) : viewer.currentScaleValue);
      try { localStorage.setItem("verso-pdf-quality",qualitySelect.value); } catch (e) {}
      location.assign(url.href);
    });
    var toolbar = document.getElementById("toolbarContainer");
    var resize = function() {
      var height = toolbar.getBoundingClientRect().height;
      if (height > 0) root.style.setProperty("--verso-pdf-top", Math.ceil(height) + "px");
    };
    if (window.ResizeObserver) new ResizeObserver(resize).observe(toolbar);
    resize();
    var ready = false, nativeFullscreen = false, focus = false;
    function syncLayout() {
      layout.value = Object.keys(modes).find(function (key) {
        return modes[key][0] === viewer.scrollMode && modes[key][1] === viewer.spreadMode;
      }) || "other";
    }
    function restorePage(page, fitPage) {
      requestAnimationFrame(function () {
        if (!ready) return;
        if (fitPage) viewer.currentScaleValue = "page-fit";
        if (viewer.currentPageNumber !== page) viewer.currentPageNumber = page;
        viewer.scrollPageIntoView({pageNumber:page});
        viewer.update();
      });
    }
    function enable() {
      ready = true;
      layout.disabled = fit.disabled = fullscreen.disabled = false;
      syncLayout();
    }
    app.eventBus.on("documentinit", enable);
    if (cfg.progressUrl) {
      var saveTimer, lastPage = null, pending = null, started = false;
      function flush() {
        clearTimeout(saveTimer);
        if (!pending) return;
        var payload = pending;
        pending = null;
        fetch(cfg.progressUrl, {method:"POST", credentials:"same-origin", keepalive:true,
          headers:{"Content-Type":"application/json","X-CSRFToken":cfg.csrfToken},
          body:JSON.stringify(payload)}).catch(function(){});
      }
      app.eventBus.on("pagerendered", function (event) {
        if (!ready || started || !app.pagesCount) return;
        var target = Math.min(requestedPage, app.pagesCount);
        // Do not overwrite a server bookmark while the initial cover is rendering.
        if (event.pageNumber !== target) return;
        started = true;
        lastPage = target;
        pending = {page:lastPage,pages:app.pagesCount};
        saveTimer = setTimeout(flush,700);
      });
      app.eventBus.on("pagechanging", function (event) {
        if (!ready || !started || event.pageNumber === lastPage || !app.pagesCount) return;
        lastPage = event.pageNumber;
        pending = {page:lastPage,pages:app.pagesCount};
        clearTimeout(saveTimer);
        saveTimer = setTimeout(flush,700);
      });
      window.addEventListener("pagehide",flush);
    }
    app.eventBus.on("scrollmodechanged", syncLayout);
    app.eventBus.on("spreadmodechanged", syncLayout);
    if (app.isInitialViewSet && app.pdfDocument) enable();
    layout.addEventListener("change", function () {
      var mode = modes[layout.value];
      if (!ready || !mode) return;
      var page = viewer.currentPageNumber;
      // Drop incompatible spread grouping before switching to horizontal.
      if (mode[1] === 0) viewer.spreadMode = 0;
      viewer.scrollMode = mode[0];
      viewer.spreadMode = mode[1];
      restorePage(page, true);
      syncLayout();
    });
    fit.addEventListener("click", function () {
      if (ready) restorePage(viewer.currentPageNumber, true);
    });
    function setFocus(active) {
      if (focus === active) return;
      var page = viewer.currentPageNumber;
      focus = active;
      root.classList.toggle("verso-pdf-focus", active);
      root.classList.toggle("verso-pdf-controls-open", active);
      focusControls.hidden = !active;
      showControls.setAttribute("aria-expanded", "true");
      showControls.textContent = showControls.dataset.hideLabel || "Hide toolbar";
      fullscreen.setAttribute("aria-pressed",String(active));
      if (active) {
        app.secondaryToolbar?.close();
        fullscreen.focus({preventScroll:true});
      } else {
        fullscreen.focus({preventScroll:true});
      }
      restorePage(page, false);
    }
    fullscreen.addEventListener("click", async function () {
      if (!ready) return;
      if (focus) {
        if (document.fullscreenElement === root) await document.exitFullscreen();
        else setFocus(false);
        return;
      }
      setFocus(true);
      if (root.requestFullscreen) {
        try { await root.requestFullscreen(); nativeFullscreen = true; }
        catch (e) { /* Browser denied fullscreen: distraction-free in-tab fallback. */ }
      }
    });
    document.addEventListener("fullscreenchange", function () {
      if (document.fullscreenElement === root) nativeFullscreen = true;
      else if (nativeFullscreen) { nativeFullscreen = false; setFocus(false); }
    });
    exit.addEventListener("click", function () {
      if (document.fullscreenElement === root) document.exitFullscreen().catch(function(){setFocus(false);});
      else setFocus(false);
    });
    showControls.addEventListener("click", function () {
      var page = viewer.currentPageNumber;
      var open = root.classList.toggle("verso-pdf-controls-open");
      showControls.setAttribute("aria-expanded", String(open));
      showControls.textContent = open ? (showControls.dataset.hideLabel || "Hide toolbar") : (showControls.dataset.showLabel || "Show toolbar");
      if (!open) { app.pdfSidebar?.close(); app.secondaryToolbar?.close(); app.findBar?.close(); }
      restorePage(page, false);
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && focus && !document.fullscreenElement &&
          !document.querySelector("dialog[open]")) setFocus(false);
    });
    // Standard mouse wheel scrolls the horizontal strip, but leave native
    // trackpad horizontal movement, pinch zoom and vertical panning alone.
    container.addEventListener("wheel", function (event) {
      if (!ready || viewer.scrollMode !== 1 || event.ctrlKey || event.metaKey ||
          Math.abs(event.deltaX) >= Math.abs(event.deltaY) ||
          container.scrollHeight > container.clientHeight + 4) return;
      if (container.scrollWidth <= container.clientWidth) return;
      var delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? container.clientWidth : 1);
      container.scrollLeft += delta;
      event.preventDefault();
    }, {passive:false});
  }
})();
