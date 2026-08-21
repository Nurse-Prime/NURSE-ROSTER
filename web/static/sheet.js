// Progressive enhancement for the sheet (design 2026-08-20 §7). With JS off the
// cards render stacked and one Save posts them all, and the name lines are a
// plain form — nothing in this file is load-bearing.
(function () {
  "use strict";

  // --- the carry-over card stack: one nurse at a time, auto-advancing -------
  document.querySelectorAll(".carry-stack").forEach(function (stack) {
    var cards = Array.prototype.slice.call(stack.querySelectorAll(".carry-card"));
    if (cards.length < 2) return;
    var at = 0;

    function show() {
      cards.forEach(function (card, i) {
        card.hidden = i !== at;
      });
    }

    function advance() {
      if (at < cards.length - 1) {
        at += 1;
        show();
      } else {
        // requestSubmit runs validation and fires submit handlers; submit()
        // does neither, and would bypass anything wired to the form later.
        stack.requestSubmit();
      }
    }

    stack.querySelectorAll("[data-skip]").forEach(function (btn) {
      btn.hidden = false; // dead without JS, so it stays hidden until now
    });
    stack.addEventListener("change", function (event) {
      if (!event.target.matches('input[type="radio"]')) return;
      advance();
    });
    stack.addEventListener("click", function (event) {
      // Skipping is a real answer here: it leaves her radio group untouched,
      // so nothing is posted for her and she lands in the warnings instead.
      if (event.target.closest("[data-skip]")) advance();
    });
    show();
  });

  // --- name entry: filling a line reveals the next one ----------------------
  // The server always renders a fixed number of lines; this only hides the
  // spare ones so an empty ward is not a wall of boxes. Without JS every line
  // is visible from the start, which is the same form.
  var lines = Array.prototype.slice.call(document.querySelectorAll(".sheet-row.is-entry"));
  if (lines.length > 1) {
    var typed = lines.filter(function (line) {
      var input = line.querySelector(".name-input");
      return input && input.value.trim() !== "";
    }).length;
    var shown = Math.max(typed + 1, 1);

    function reveal() {
      lines.forEach(function (line, i) {
        line.hidden = i >= shown;
      });
    }

    document.addEventListener("input", function (event) {
      if (!event.target.matches(".name-input")) return;
      var index = lines.indexOf(event.target.closest(".sheet-row.is-entry"));
      if (event.target.value.trim() !== "" && index === shown - 1) {
        shown = Math.min(shown + 1, lines.length);
        reveal();
      }
    });
    reveal();
  }

  // --- cell marking: the paper's own codes, one tap ------------------------
  // Replaces the old double-tap cycle, which had no visual affordance and
  // collides with pinch-zoom on a phone (design §4). The posted field names
  // are exactly what _parse_off_entries already reads — no second parser.
  var I18N = window.SHEET_I18N;
  var menu = document.getElementById("markMenu");
  var genForm = document.getElementById("genForm");
  var cells = Array.prototype.slice.call(document.querySelectorAll(".cell.io"));
  if (!I18N || !menu || !genForm || cells.length === 0) return;

  var title = document.getElementById("markTitle");
  var overlay = document.getElementById("genOverlay");
  var active = null;
  var opener = null; // where focus returns when the menu closes
  var selection = [];

  function paint(cell) {
    cell.classList.toggle("is-selected", selection.indexOf(cell) !== -1);
  }

  function render(cell) {
    var state = cell.dataset.state || "";
    cell.classList.remove("is-off", "is-leave");
    if (state === "requested") {
      cell.classList.add("is-off");
      cell.innerHTML = '<span class="lab"></span>';
      cell.firstChild.textContent = I18N.off;
    } else if (state === "leave") {
      cell.classList.add("is-leave");
      cell.innerHTML = '<span class="lab"></span>';
      cell.firstChild.textContent = I18N.short[cell.dataset.leave] || I18N.leave;
    } else {
      cell.textContent = "\u00b7";
    }
  }

  function openMenu(targets, label, from) {
    active = targets;
    opener = from || null;
    title.textContent = label;
    menu.hidden = false;
    var first = menu.querySelector(".sheet-opt");
    if (first) first.focus();
  }

  function closeMenu() {
    var restore = opener;
    active = null;
    opener = null;
    menu.hidden = true;
    if (restore) restore.focus();
  }

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !menu.hidden) closeMenu();
  });

  // Tapping a name marks her whole week at once — it pays for itself on any
  // leave entry, which is almost always a run of days.
  document.querySelectorAll(".sheet-row .row-select").forEach(function (btn) {
    btn.addEventListener("click", function () {
      selection = cells.filter(function (cell) {
        return cell.dataset.nurse === btn.dataset.row;
      });
      selection.forEach(paint);
      openMenu(selection, btn.dataset.row + " — " + I18N.whatLeave, btn);
    });
  });

  cells.forEach(function (cell) {
    render(cell);
    cell.addEventListener("click", function () {
      selection = [cell];
      openMenu(selection, cell.dataset.nurse + " · " + cell.dataset.label, cell);
    });
  });

  menu.querySelectorAll(".sheet-opt").forEach(function (opt) {
    opt.addEventListener("click", function () {
      (active || []).forEach(function (cell) {
        var type = opt.dataset.type;
        cell.dataset.state = type === "" ? "" : type === "requested" ? "requested" : "leave";
        cell.dataset.leave = type === "requested" || type === "" ? "" : type;
        render(cell);
        cell.classList.remove("is-selected");
      });
      selection = [];
      closeMenu();
    });
  });
  menu.addEventListener("click", function (event) {
    if (event.target === menu) {
      selection.forEach(function (cell) {
        cell.classList.remove("is-selected");
      });
      selection = [];
      closeMenu();
    }
  });

  // On submit, serialise the marked cells into hidden `off` inputs. The
  // server-rendered ones (the no-JS path) are dropped first so a mark cleared
  // in the page cannot come back from the previous render.
  genForm.addEventListener("submit", function () {
    genForm.querySelectorAll('input[name="off"]').forEach(function (input) {
      input.remove();
    });
    cells.forEach(function (cell) {
      var state = cell.dataset.state || "";
      if (!state) return;
      var input = document.createElement("input");
      input.type = "hidden";
      input.name = "off";
      input.value =
        cell.dataset.nurse +
        "|" +
        cell.dataset.date +
        "|" +
        (state === "leave" ? "leave:" + (cell.dataset.leave || "sick") : "requested");
      genForm.appendChild(input);
    });
    if (overlay) overlay.hidden = false;
    // The disable must NOT happen while the submit event is dispatching: a
    // submitter disabled at form-data-construction time is dropped from the
    // POST (found live 2026-07-14). One tick later the form is serialised.
    setTimeout(function () {
      genForm.querySelectorAll('button[type="submit"]').forEach(function (b) {
        b.disabled = true;
      });
    }, 0);
  });

  // Restored from the bfcache, the overlay would still be up and the button
  // still disabled — reset both.
  window.addEventListener("pageshow", function () {
    if (overlay) overlay.hidden = true;
    genForm.querySelectorAll('button[type="submit"]').forEach(function (b) {
      b.disabled = false;
    });
  });
})();
