// SPDX-License-Identifier: GPL-3.0-or-later
// Opt-in navigation preview. Browser-local preferences; no network or data writes.
(function () {
  "use strict";
  var root = document.documentElement;
  var keys = {layout: "verso-shell-layout-v1", access: "verso-sidebar-access-v1", open: "verso-sidebar-open-v1"};
  function read(key, fallback) {
    try { return localStorage.getItem(key) || fallback; } catch (e) { return fallback; }
  }
  function save(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* private storage blocked */ }
  }
  function choice(value, values, fallback) { return values.indexOf(value) >= 0 ? value : fallback; }
  var layout = choice(read(keys.layout, "legacy"), ["legacy", "minimal"], "legacy");
  var access = choice(read(keys.access, "bookmark"), ["bookmark", "icon", "both"], "bookmark");
  var pinned = read(keys.open, "false") === "true";
  function apply() {
    root.dataset.versoLayout = layout;
    root.dataset.versoSidebarAccess = access;
    root.dataset.versoSidebarOpen = String(pinned);
  }
  apply();
  document.addEventListener("DOMContentLoaded", function () {
    var app = document.querySelector(".app");
    if (!app) return;
    var mobile = window.matchMedia("(max-width: 860px)");
    var library = app.dataset.minimalLibrary === "true";
    var controls = document.querySelectorAll("[data-minimal-toggle]");
    function sync() {
      var open = mobile.matches || !library ? app.classList.contains("nav-open") : pinned;
      controls.forEach(function (button) {
        button.setAttribute("aria-expanded", String(open));
        if (button.classList.contains("minimal-panel-button")) {
          var label = open ? button.dataset.closeLabel : button.dataset.openLabel;
          if (label) { button.setAttribute("aria-label", label); button.title = label; }
        }
      });
    }
    controls.forEach(function (button) {
      button.dataset.openLabel = button.getAttribute("aria-label") || "";
      button.dataset.closeLabel = app.querySelector(".minimal-sidebar-close").textContent.trim();
    });
    function setPinned(value) { pinned = value; save(keys.open, String(value)); apply(); sync(); }
    document.querySelectorAll("[data-minimal-layout]").forEach(function (select) {
      select.value = layout;
      select.addEventListener("change", function () {
        layout = choice(select.value, ["legacy", "minimal"], "legacy");
        save(keys.layout, layout);
        app.classList.remove("nav-open"); apply(); sync();
      });
    });
    document.querySelectorAll("[data-minimal-access]").forEach(function (select) {
      select.value = access;
      select.addEventListener("change", function () {
        access = choice(select.value, ["bookmark", "icon", "both"], "bookmark");
        save(keys.access, access); apply();
      });
    });
    document.addEventListener("click", function (event) {
      var accountToggle = event.target.closest(".minimal-account-links [data-nav-toggle]");
      if (accountToggle && layout === "minimal") {
        var menu = accountToggle.closest("details");
        if (menu) menu.open = false;
      }
      var button = event.target.closest("[data-minimal-toggle]");
      if (!button || layout !== "minimal") return;
      event.preventDefault();
      if (mobile.matches || !library) {
        var existing = app.querySelector(".menu-toggle");
        if (existing) existing.click();
        sync();
        if (!app.classList.contains("nav-open")) {
          var mobileButton = app.querySelector(".minimal-panel-button");
          if (mobileButton && mobileButton.getClientRects().length) mobileButton.focus();
        }
        return;
      }
      setPinned(!pinned);
      var next = pinned ? app.querySelector(".minimal-sidebar-close") :
        app.querySelector(access === "icon" ? ".minimal-panel-button" : ".minimal-bookmark");
      if (next) next.focus({preventScroll: true});
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && layout === "minimal" && library && !mobile.matches && pinned) {
        setPinned(false);
        var next = app.querySelector(access === "icon" ? ".minimal-panel-button" : ".minimal-bookmark");
        if (next) next.focus({preventScroll: true});
      }
    });
    new MutationObserver(sync).observe(app, {attributes: true, attributeFilter: ["class"]});
    if (mobile.addEventListener) mobile.addEventListener("change", sync);
    sync();
  });
})();
