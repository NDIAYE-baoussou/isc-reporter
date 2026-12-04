/* Shared by the interactive reports, injected before each page's own script by isc_reporter.html_page:
   status pills, the summary bar, the sections of the details panel, code blocks and tables. */
var UI = (function () {
  "use strict";

  // The script runs: the note for viewers that do not run it goes (see html_page.NO_SCRIPT).
  var noScript = document.getElementById("no-script");
  if (noScript) noScript.parentNode.removeChild(noScript);

  function el(tag, props) {
    var node = document.createElement(tag);
    Object.keys(props || {}).forEach(function (key) {
      var value = props[key];
      if (value == null || value === false) return;
      if (key === "text") node.textContent = value;
      else if (key === "class") node.className = value;
      else if (key.slice(0, 2) === "on") node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value);
    });
    for (var i = 2; i < arguments.length; i++) {
      var child = arguments[i];
      if (child == null || child === "") continue;
      node.append(child instanceof Node ? child : String(child));
    }
    return node;
  }
  // -- in the page of all the configuration ---------------------------------------------------------------

  // A report can be shown in a tab of the page of all the configuration (isc_reporter.config_doc): that page
  // tells it what to open (onOpen), and opens what its links name, in this report or another (goto).
  var inHub = false;
  try { inHub = window.parent !== window; } catch (e) { inHub = false; }
  if (inHub) document.documentElement.classList.add("in-hub");

  function onOpen(handler) {
    window.addEventListener("message", function (event) {
      var data = event.data;
      if (event.source === window.parent && data && data.iscr === "open") handler(data.target || {});
    });
  }
  function goto(kind, name) {
    if (inHub) window.parent.postMessage({ iscr: "goto", kind: kind, name: String(name) }, "*");
  }
  // *text* as a link that opens the object of *kind* named *name* in the page of all the configuration;
  // plain text when the report is on its own.
  function link(text, kind, name) {
    if (!inHub || !kind || name == null || name === "") return String(text);
    // what the page of all the configuration documents (ISCR_KNOWN, kind -> {name: 1}): no link to anything else
    var known = window.ISCR_KNOWN;
    if (known && !(known[kind] && known[kind][String(name).toLowerCase()])) return String(text);
    function follow(event) { event.stopPropagation(); goto(kind, name); }
    return el("a", { class: "xlink", tabindex: "0", title: "Open " + kind.toLowerCase() + " " + name, onclick: follow,
                     onkeydown: function (event) { if (event.key === "Enter") follow(event); } }, String(text));
  }

  function get(item, key) {          // checks are {severity, where...} on some pages, {Severity, Where...} on others
    var value = item[key];
    return value != null ? value : item[key.charAt(0).toUpperCase() + key.slice(1)];
  }

  // -- pills ---------------------------------------------------------------------------------------------

  function pill(text, tone, title) {
    return el("span", { class: "pill" + (tone ? " " + tone : ""), title: title }, String(text));
  }
  function severityTone(value) { return value === "Warning" ? "warn" : "info"; }
  function severity(value) { return pill(value, severityTone(value)); }
  function count(value, tone, title) {
    return el("span", { class: "count" + (tone ? " " + tone : ""), title: title }, String(value));
  }
  function yesNo(value) { return value === "yes" ? "ok" : value === "no" ? "off" : null; }

  // The tone of a value, by its column: "yes" is good news in Enabled, a missing object bad news in Exists.
  var STATUS = {
    Severity: severityTone,
    Enabled: yesNo,
    Synchronized: yesNo,
    Exists: function (value) { return value === "yes" ? "ok" : value === "no" ? "warn" : value ? "off" : null; },
    Status: function (value) {
      var text = value.toLowerCase();
      return /fail|error|terminat/.test(text) ? "warn" : /complet|success/.test(text) ? "ok" : text ? "info" : null;
    },
    Health: function (value) {
      return value === "Healthy" ? "ok" : value === "Error" ? "warn" : value ? "off" : null;
    }
  };
  var ALERTS = { Warnings: true, Failures: true };     // counts that are bad news above zero

  // -- the summary bar --------------------------------------------------------------------------------------

  // *items*: {value, label, tone, title, on, onclick}; an item without a value is left out.
  function summary(box, items) {
    box.replaceChildren();
    items.forEach(function (item) {
      if (!item || item.value == null || item.value === "") return;
      var value = typeof item.value === "number" ? item.value.toLocaleString() : String(item.value);
      var classes = "stat" + (item.tone ? " " + item.tone : "") + (item.on ? " on" : "");
      var node = item.onclick ?
        el("button", { type: "button", class: classes, title: item.title, "aria-pressed": item.on ? "true" : "false",
                       onclick: item.onclick }) :
        el("div", { class: classes, title: item.title });
      node.append(el("b", { text: value }), el("span", { text: item.label }));
      box.append(node);
    });
    box.hidden = !box.children.length;
  }

  // -- the details panel ------------------------------------------------------------------------------------

  function head(box, title, sub, pills) {
    var node = el("div", { class: "dhead" }, el("h2", { text: title }), sub ? el("p", { class: "tech", text: sub }) : null);
    var shown = (pills || []).filter(Boolean);
    if (shown.length) {
      var row = el("div", { class: "pills" });
      shown.forEach(function (item) { row.append(item); });
      node.append(row);
    }
    box.append(node);
    return node;
  }
  function section(box, title) {
    var node = el("section", { class: "dsec" }, el("h3", { text: title }));
    box.append(node);
    return node;
  }
  // The sections left empty are removed.
  function tidy(box) {
    Array.prototype.forEach.call(box.querySelectorAll("section.dsec"), function (node) {
      if (node.children.length < 2) node.remove();
    });
  }
  // A label and its value: text, a node, or a list of either. Empty values are left out.
  function field(box, title, value, code) {
    if (value == null || value === "" || (Array.isArray(value) && !value.length)) return null;
    var dd = el("dd", { class: code ? "code" : null });
    if (Array.isArray(value)) {
      var list = el("ul");
      value.forEach(function (item) { list.append(el("li", {}, item)); });
      dd.append(list);
    } else {
      dd.append(value instanceof Node ? value : String(value));
    }
    var node = el("dl", { class: "field" }, el("dt", { text: title }), dd);
    box.append(node);
    return node;
  }
  // Checks as a list: their severity, what to check and where, the details. *onPick(check)* opens one.
  function checklist(checks, onPick) {
    var list = el("ul", { class: "checklist" });
    checks.forEach(function (check) {
      var where = get(check, "where");
      list.append(el("li", { class: onPick ? "pick" : null, tabindex: onPick ? "0" : null,
                             onclick: onPick ? function () { onPick(check); } : null,
                             onkeydown: onPick ? function (event) { if (event.key === "Enter") onPick(check); } : null },
        severity(get(check, "severity")),
        el("span", { class: "what", text: get(check, "check") + (where ? " · " + where : "") }),
        get(check, "details") ? el("span", { class: "why", text: get(check, "details") }) : null));
    });
    return list;
  }

  // -- code blocks ----------------------------------------------------------------------------------------

  function codeBlock(label, text) {
    var pre = el("pre", { text: text });
    var button = el("button", { type: "button", text: "Copy", title: "Copy to the clipboard" });
    function done(copied) {
      button.textContent = copied ? "Copied" : "Selected: press Ctrl+C";
      setTimeout(function () { button.textContent = "Copy"; }, 1800);
    }
    function select() {
      var range = document.createRange(), chosen = window.getSelection();
      range.selectNodeContents(pre);
      chosen.removeAllRanges();
      chosen.addRange(range);
      var copied = false;
      try { copied = document.execCommand("copy"); } catch (e) { /* not allowed */ }
      done(copied);
    }
    button.addEventListener("click", function () {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(function () { done(true); }, select);
          return;
        }
      } catch (e) { /* file:// in some browsers */ }
      select();
    });
    return el("div", { class: "codeblock" }, el("div", { class: "codeblock-head" }, el("span", { text: label }), button), pre);
  }

  // -- tables ---------------------------------------------------------------------------------------------

  function numeric(value) {
    if (typeof value === "number") return isFinite(value);
    return /^-?\d{1,3}(?:[,   ]\d{3})*(?:\.\d+)?$|^-?\d+(?:\.\d+)?$/.test(String(value).trim());
  }
  function content(column, value) {
    if (value == null || value === "") return "";
    var text = typeof value === "number" ? value.toLocaleString() : String(value);
    var tone = STATUS[column] ? STATUS[column](String(value)) : null;
    if (tone) return pill(text, tone);
    if (ALERTS[column] && Number(value) > 0) return pill(text, "warn");
    return text;
  }

  // *rows*: objects. *options*: columns (default: the keys of the first row), code (columns in monospace),
  // cell(column, value, row) giving a node or text instead of the value (undefined: the usual rendering),
  // links: per column, link(row) giving [kind, name] of what the value names (see link()),
  // onRow(row) and canPick(row) for rows that open something, rowClass(row), empty (the text without rows).
  // Numbers are aligned to the right; Severity, Enabled, Exists, Status... are shown as pills.
  function table(rows, options) {
    options = options || {};
    if (!rows || !rows.length) return el("p", { class: "empty", text: options.empty || "None." });
    var columns = options.columns || Object.keys(rows[0]), code = options.code || [], numbers = {};
    columns.forEach(function (column) {
      var values = rows.map(function (row) { return row[column]; }).filter(function (v) { return v != null && v !== ""; });
      numbers[column] = values.length > 0 && values.every(numeric);
    });
    var top = el("tr");
    columns.forEach(function (column) { top.append(el("th", { class: numbers[column] ? "n" : null, text: column })); });
    var body = el("tbody");
    rows.forEach(function (row) {
      var pick = !!options.onRow && (!options.canPick || options.canPick(row));
      var classes = [pick ? "pick" : "", options.rowClass ? options.rowClass(row) || "" : ""].join(" ").trim();
      var line = el("tr", { class: classes || null, tabindex: pick ? "0" : null,
                            onclick: pick ? function () { options.onRow(row); } : null,
                            onkeydown: pick ? function (event) { if (event.key === "Enter") options.onRow(row); } : null });
      columns.forEach(function (column) {
        var value = row[column], custom = options.cell ? options.cell(column, value, row) : undefined;
        var shown = custom !== undefined ? custom : content(column, value);
        var named = custom === undefined && value != null && value !== "" && options.links && options.links[column] ?
          options.links[column](row) : null;
        if (named) shown = link(value, named[0], named[1]);
        var classes = numbers[column] ? "n" : code.indexOf(column) >= 0 ? "code" : null;
        line.append(el("td", { class: classes }, el("div", { class: "cell" }, shown)));
      });
      body.append(line);
    });
    return el("div", { class: "table-wrap" }, el("table", {}, el("thead", {}, top), body));
  }

  // Cells taller than about six lines are cut, with a button to show them whole. Call it once the table is
  // in the page.
  function cap(container) {
    Array.prototype.forEach.call(container.querySelectorAll(".cell"), function (cell) {
      if (cell.scrollHeight <= cell.clientHeight + 2) return;
      cell.classList.add("more");
      var toggle = el("button", { type: "button", class: "cell-toggle", text: "Show all" });
      toggle.addEventListener("click", function (event) {
        event.stopPropagation();
        var open = cell.classList.toggle("open");
        toggle.textContent = open ? "Show less" : "Show all";
      });
      cell.parentNode.append(toggle);
    });
  }

  // A severity filter over checks: the bar to show above their table, and the checks it keeps.
  // *current*: "all", "Warning" or "Info".
  function severityFilter(checks, current, onChange) {
    var warnings = checks.filter(function (c) { return get(c, "severity") === "Warning"; }).length;
    var options = [["all", "All", checks.length], ["Warning", "Warnings", warnings], ["Info", "Information",
                                                                                      checks.length - warnings]];
    var group = el("div", { class: "seg", role: "group", "aria-label": "Show" });
    options.forEach(function (option) {
      var on = current === option[0];
      group.append(el("button", { type: "button", class: on ? "on" : null, "aria-pressed": on ? "true" : "false",
                                  onclick: function () { onChange(option[0]); } }, option[1] + " (" + option[2] + ")"));
    });
    var kept = current === "all" ? checks : checks.filter(function (c) {
      return (get(c, "severity") === "Warning") === (current === "Warning");
    });
    return { bar: el("div", { class: "panel-bar" }, el("span", { text: "Show" }), group), rows: kept };
  }

  // A tab's label with its count. With *warnings* above zero, the count is theirs, in red: the tab of the
  // checks shows what needs a look, as a list of problems does.
  function tabLabel(label, rows, warnings) {
    var fragment = document.createDocumentFragment();
    fragment.append(label);
    if (warnings) fragment.append(count(warnings, "warn", warnings + " warning(s), " + (rows - warnings) + " information"));
    else if (rows != null) fragment.append(count(rows));
    return fragment;
  }
  // The pill of a list item with warnings: their number, with the warning sign.
  function warnings(number) { return pill(number, "warn", number + " warning(s)"); }

  return { el: el, pill: pill, severity: severity, count: count, summary: summary, head: head, section: section,
           tidy: tidy, field: field, checklist: checklist, codeBlock: codeBlock, table: table, cap: cap,
           severityFilter: severityFilter, tabLabel: tabLabel, warnings: warnings, inHub: inHub, onOpen: onOpen,
           goto: goto, link: link };
})();
