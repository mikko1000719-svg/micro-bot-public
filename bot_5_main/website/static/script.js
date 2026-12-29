/* 微國機器人家族官網 — 前端邏輯（無框架、離線可用） */
(function () {
  "use strict";

  var DATA = null;
  var state = { q: "", bot: "all", cat: "all" };

  var TOTAL_PLACEHOLDER = "—";

  function el(id) { return document.getElementById(id); }

  function countBot(b) {
    var n = 0;
    Object.keys(b.categories).forEach(function (k) { n += b.categories[k].length; });
    return n;
  }

  function allCats() {
    var cats = {};
    DATA.bots.forEach(function (b) {
      Object.keys(b.categories).forEach(function (c) {
        if (!cats[c]) cats[c] = { name: c, bots: {} };
        cats[c].bots[b.id] = true;
      });
    });
    return Object.keys(cats).map(function (k) { return cats[k]; }).sort(function (a, b) { return a.name.localeCompare(b.name, "zh-Hant"); });
  }

  function renderBotCards() {
    var host = el("botCards");
    host.innerHTML = "";
    DATA.bots.forEach(function (b) {
      var card = document.createElement("div");
      card.className = "bot-card";
      card.innerHTML =
        '<span class="bot-emoji">' + b.emoji + "</span>" +
        '<span class="bot-version">' + b.version + "</span>" +
        "<h3>" + b.name + "</h3>" +
        "<p>" + b.desc + "</p>" +
        '<p class="bot-count">📦 ' + countBot(b) + " 個指令</p>";
      host.appendChild(card);
    });
  }

  function renderBotFilter() {
    var host = el("botFilter");
    host.innerHTML = "";
    var all = document.createElement("button");
    all.className = "filter-btn bot-btn" + (state.bot === "all" ? " active" : "");
    all.textContent = "🤖 全部機器人";
    all.onclick = function () { state.bot = "all"; renderBotFilter(); apply(); };
    host.appendChild(all);
    DATA.bots.forEach(function (b) {
      var btn = document.createElement("button");
      btn.className = "filter-btn bot-btn" + (state.bot === b.id ? " active" : "");
      btn.textContent = b.emoji + " " + b.name.split(" — ")[1];
      btn.onclick = function () { state.bot = b.id; renderBotFilter(); apply(); };
      host.appendChild(btn);
    });
  }

  function renderCatFilter(cats) {
    var host = el("catFilter");
    host.innerHTML = "";
    var all = document.createElement("button");
    all.className = "filter-btn" + (state.cat === "all" ? " active" : "");
    all.textContent = "全部分類";
    all.onclick = function () { state.cat = "all"; renderCatFilter(cats); apply(); };
    host.appendChild(all);
    cats.forEach(function (c) {
      var btn = document.createElement("button");
      btn.className = "filter-btn" + (state.cat === c.name ? " active" : "");
      btn.textContent = c.name;
      btn.onclick = function () { state.cat = c.name; renderCatFilter(cats); apply(); };
      host.appendChild(btn);
    });
  }

  function cmdMatches(bid, cat, cmd) {
    if (state.bot !== "all" && state.bot !== bid) return false;
    if (state.cat !== "all" && state.cat !== cat) return false;
    if (state.q) {
      var q = state.q.toLowerCase();
      var hay = (cmd.name + " " + cmd.description + " " + cat).toLowerCase();
      if (hay.indexOf(q) === -1) return false;
    }
    return true;
  }

  function renderGroups() {
    var host = el("cmdList");
    host.innerHTML = "";
    var shown = 0;
    var botName = {};
    DATA.bots.forEach(function (b) { botName[b.id] = b.name.split(" — ")[1] || b.name; });

    DATA.bots.forEach(function (b) {
      Object.keys(b.categories).forEach(function (cat) {
        var cmds = b.categories[cat].filter(function (c) { return cmdMatches(b.id, cat, c); });
        if (!cmds.length) return;
        shown += cmds.length;
        var grp = document.createElement("div");
        grp.className = "cmd-group";
        var head = document.createElement("div");
        head.className = "cmd-group-header";
        head.innerHTML = "<h3>" + cat + '</h3>' + '<span class="cat-count">' + cmds.length + "</span>";
        if (state.bot === "all") {
          var tag = document.createElement("span");
          tag.className = "cat-count";
          tag.textContent = botName[b.id];
          head.appendChild(tag);
        }
        grp.appendChild(head);
        var grid = document.createElement("div");
        grid.className = "cmd-grid";
        cmds.forEach(function (c) {
          var card = document.createElement("div");
          card.className = "cmd-card";
          var html = '<div class="cmd-name">/' + escapeHtml(c.name);
          if (state.bot === "all") html += '<span class="cmd-bot-tag">' + escapeHtml(botName[b.id]) + "</span>";
          html += "</div>";
          html += '<div class="cmd-desc">' + escapeHtml(c.description || "暫無說明") + "</div>";
          if (c.usage) html += '<div class="cmd-usage">💡 ' + escapeHtml(c.usage) + "</div>";
          card.innerHTML = html;
          grid.appendChild(card);
        });
        grp.appendChild(grid);
        host.appendChild(grp);
      });
    });
    el("emptyMsg").hidden = shown > 0;
    el("resultCount").textContent = "共顯示 " + shown + " 個指令";
  }

  function escapeHtml(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function apply() { renderGroups(); }

  function init() {
    fetch("/static/commands.json", { cache: "no-cache" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (data) {
        DATA = data;
        var total = 0, cats = {};
        DATA.bots.forEach(function (b) {
          total += countBot(b);
          Object.keys(b.categories).forEach(function (c) { cats[c] = true; });
        });
        el("statTotal").textContent = total;
        el("statCats").textContent = Object.keys(cats).length;
        renderBotCards();
        renderBotFilter();
        renderCatFilter(allCats());
        renderGroups();
      })
      .catch(function (err) {
        el("resultCount").textContent = "⚠️ 無法載入指令資料（" + err.message + "）";
      });

    var search = el("cmdSearch");
    var t = null;
    search.addEventListener("input", function () {
      state.q = search.value.trim();
      clearTimeout(t);
      t = setTimeout(apply, 120);
    });

    var toggle = el("navToggle");
    toggle.addEventListener("click", function () {
      el("navMenu").classList.toggle("open");
    });
    document.querySelectorAll('.nav-menu a').forEach(function (a) {
      a.addEventListener("click", function () { el("navMenu").classList.remove("open"); });
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();