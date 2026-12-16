// Progressive enhancement for the sheet (design 2026-08-20 §7). With JS off the
// name lines are a plain form — nothing in this file is load-bearing.
(function () {
  "use strict";

  var I18N = window.SHEET_I18N || {};

  // --- name entry: filling a line reveals the next one ----------------------
  // The server renders a fixed number of lines; this only hides the spare ones
  // so an empty ward is not a wall of boxes. Without JS every line is visible
  // from the start, which is the same form.
  var lines = Array.prototype.slice.call(
    document.querySelectorAll(".sheet-row.is-entry:not(.is-adding)")
  );
  if (lines.length > 1) {
    var typed = lines.filter(function (line) {
      var input = line.querySelector(".name-input");
      return input && input.value.trim() !== "";
    }).length;
    var shown = Math.max(typed + 1, 1);

    var reveal = function () {
      lines.forEach(function (line, i) {
        line.hidden = i >= shown;
      });
    };

    document.addEventListener("input", function (event) {
      if (!event.target.matches(".sheet-row.is-entry:not(.is-adding) .name-input")) return;
      var index = lines.indexOf(event.target.closest(".sheet-row.is-entry"));
      if (event.target.value.trim() !== "" && index === shown - 1) {
        shown = Math.min(shown + 1, lines.length);
        reveal();
      }
    });
    reveal();
  }

  // --- leaving with names typed but not saved -------------------------------
  // Marks are kept for her (below); a typed name is not, so leaving asks first.
  var submitting = false;
  document.querySelectorAll("form").forEach(function (form) {
    // Marking a holiday saves no typed name, so it still asks first.
    if (form.closest(".holidays-panel")) return;
    form.addEventListener("submit", function () {
      submitting = true;
    });
  });
  window.addEventListener("beforeunload", function (event) {
    if (submitting) return;
    var unsaved = Array.prototype.some.call(
      document.querySelectorAll(".sheet-row.is-entry .name-input"),
      function (input) {
        return input.value.trim() !== "" && input.value !== input.defaultValue;
      }
    );
    if (unsaved) event.preventDefault();
  });

  // --- adding nurses to a team that already has a register -----------------
  // The lines wait behind "Add a nurse". While any of them holds a name, the
  // roster cannot be made: the new nurse is not on the team until she is saved.
  var adding = Array.prototype.slice.call(document.querySelectorAll(".sheet-row.is-adding"));
  var addBtn = document.querySelector("[data-add-nurse]");
  var saveBtn = document.querySelector("[data-save-nurses]");
  var barSay = document.querySelector("[data-bar-say]");
  var generateBtn = document.querySelector("[data-generate]");
  var barSayText = barSay ? barSay.textContent : "";

  function addingTyped() {
    return adding.some(function (line) {
      var input = line.querySelector(".name-input");
      return input && input.value.trim() !== "";
    });
  }

  function syncAdding() {
    var pending = addingTyped();
    if (saveBtn) saveBtn.hidden = !pending;
    if (generateBtn) generateBtn.disabled = pending;
    if (barSay) barSay.textContent = pending ? I18N.saveFirst : barSayText;
  }

  function addLine() {
    var next = adding.filter(function (line) {
      return line.hidden;
    })[0];
    if (!next) return;
    next.hidden = false;
    var input = next.querySelector(".name-input");
    if (input) input.focus();
    if (addBtn && !adding.some(function (line) { return line.hidden; })) addBtn.hidden = true;
  }

  if (adding.length) {
    adding.forEach(function (line) {
      line.hidden = true;
    });
    if (addBtn) {
      addBtn.hidden = false;
      addBtn.addEventListener("click", addLine);
    }
    var barAdd = document.querySelector("[data-add-nurse-bar]");
    if (barAdd) {
      barAdd.addEventListener("click", function (event) {
        event.preventDefault();
        addLine();
      });
    }
    document.addEventListener("input", function (event) {
      if (event.target.closest(".sheet-row.is-adding")) syncAdding();
    });
    syncAdding();
  }

  // --- the marks she has made survive leaving the page ----------------------
  // Marks are only posted when she makes the roster, so a trip to Team or
  // Settings, or the phone's Back button, used to lose them. They are kept for
  // this tab in sessionStorage, keyed by ward and week (decision 032).
  var grid = document.querySelector(".sheet-grid[data-marks-key]");
  var storeKey = grid ? "nr-marks:" + grid.dataset.marksKey : null;

  function readMarks() {
    try {
      return JSON.parse(window.sessionStorage.getItem(storeKey) || "{}") || {};
    } catch (e) {
      return {};
    }
  }

  function writeMarks(marks) {
    try {
      if (Object.keys(marks).length) {
        window.sessionStorage.setItem(storeKey, JSON.stringify(marks));
      } else {
        window.sessionStorage.removeItem(storeKey);
      }
    } catch (e) {
      // Private mode or storage full: marking still works, it just won't
      // survive leaving the page.
    }
  }

  // "Redo this week": carry the week's days off and leave back to the
  // register the redo lands on, each leave day with its kind. A week stored
  // before kinds were kept (decision 039) has none; it comes back as annual.
  document.querySelectorAll("[data-redo]").forEach(function (link) {
    link.addEventListener("click", function () {
      if (!storeKey) return;
      var marks = {};
      document.querySelectorAll(".cell-rest-req[data-nurse], .cell-leave[data-nurse]").forEach(
        function (cell) {
          var key = cell.dataset.nurse + "|" + cell.dataset.date;
          marks[key] = cell.classList.contains("cell-leave")
            ? ["leave", cell.dataset.leave || ""]
            : ["requested", ""];
        }
      );
      writeMarks(marks);
    });
  });

  // --- cell marking: the paper's own codes, one tap ------------------------
  // Replaces the old double-tap cycle, which had no visual affordance and
  // collides with pinch-zoom on a phone (design §4). The posted field names
  // are exactly what _parse_off_entries already reads — no second parser.
  var menu = document.getElementById("markMenu");
  var genForm = document.getElementById("genForm");
  var cells = Array.prototype.slice.call(document.querySelectorAll(".cell.io"));
  if (!menu || !genForm || cells.length === 0) {
    // A made week has nothing left to mark; whatever was kept for it is spent.
    // ("Redo this week" writes afresh when tapped, after this has run.)
    if (storeKey && document.querySelector(".cell[data-nurse]:not(.io)")) writeMarks({});
    return;
  }

  var title = document.getElementById("markTitle");
  var overlay = document.getElementById("genOverlay");
  var status = document.getElementById("genStatus");
  var active = null;
  var opener = null; // where focus returns when the menu closes
  var pushed = false; // whether opening the menu added a history entry
  var selection = [];

  function paint(cell) {
    cell.classList.toggle("is-selected", selection.indexOf(cell) !== -1);
  }

  function describe(cell) {
    var state = cell.dataset.state || "";
    if (state === "requested") return I18N.full.requested;
    if (state === "leave") return I18N.full[cell.dataset.leave] || I18N.leave;
    return I18N.notMarked;
  }

  function render(cell) {
    var state = cell.dataset.state || "";
    cell.classList.remove("is-off", "is-leave");
    if (state === "requested" || state === "leave") {
      cell.classList.add(state === "requested" ? "is-off" : "is-leave");
      cell.innerHTML = '<span class="lab"></span>';
      cell.firstChild.textContent =
        state === "requested" ? I18N.off : I18N.code[cell.dataset.leave] || I18N.leave;
    } else {
      cell.textContent = "·";
    }
    // The label is what a screen reader and voice control use, so it must say
    // what the cell now shows, not only whose day it is.
    cell.setAttribute(
      "aria-label",
      cell.dataset.nurse + " — " + cell.dataset.label + ": " + describe(cell)
    );
  }

  function saveMarks() {
    var marks = {};
    cells.forEach(function (cell) {
      var state = cell.dataset.state || "";
      if (state) marks[cell.dataset.nurse + "|" + cell.dataset.date] = [state, cell.dataset.leave || ""];
    });
    writeMarks(marks);
  }

  function focusables() {
    return Array.prototype.slice.call(menu.querySelectorAll("button:not([hidden])"));
  }

  function openMenu(targets, label, from) {
    active = targets;
    opener = from || null;
    title.textContent = label;
    menu.hidden = false;
    // Android's Back button should close the sheet, not leave the register.
    window.history.pushState({ nrMarkMenu: true }, "");
    pushed = true;
    var first = focusables()[0];
    if (first) first.focus();
  }

  function closeMenu(fromHistory) {
    var restore = opener;
    selection.forEach(function (cell) {
      cell.classList.remove("is-selected");
    });
    selection = [];
    active = null;
    opener = null;
    menu.hidden = true;
    if (pushed && !fromHistory) {
      pushed = false;
      window.history.back();
    }
    pushed = false;
    if (restore) restore.focus();
  }

  window.addEventListener("popstate", function () {
    if (!menu.hidden) closeMenu(true);
  });

  document.addEventListener("keydown", function (event) {
    if (menu.hidden) return;
    if (event.key === "Escape") {
      closeMenu(false);
      return;
    }
    // Keep Tab inside the open sheet; the register behind it is inert.
    if (event.key === "Tab") {
      var items = focusables();
      var first = items[0];
      var last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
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

  // Restore what this tab kept; a mark the server stamped back (a refused
  // generate re-renders with her marks) always wins over the kept copy.
  var kept = readMarks();
  cells.forEach(function (cell) {
    var mark = kept[cell.dataset.nurse + "|" + cell.dataset.date];
    if (!cell.dataset.state && mark) {
      cell.dataset.state = mark[0];
      cell.dataset.leave = mark[1] || "";
    }
    render(cell);
    cell.addEventListener("click", function (event) {
      if (slid) return; // the slide already opened the menu for its run
      // Shift-click (or Shift+Enter) marks the run from the last day she
      // picked in this row — the keyboard's way to do what a slide does.
      if (event.shiftKey && anchor && anchor !== cell && anchor.dataset.nurse === cell.dataset.nurse) {
        openRun(run(anchor, cell), cell);
        return;
      }
      anchor = cell;
      selection = [cell];
      openMenu(selection, cell.dataset.nurse + " · " + cell.dataset.label, cell);
    });
  });
  saveMarks();

  // --- slide along a row to mark several days -------------------------------
  // A finger (or mouse) pressed on a day and slid sideways selects the run of
  // that nurse's days between where it started and where it is, then the
  // usual menu opens for the whole run — a five-day workshop in one move.
  // Only one nurse's row, only a run without gaps. touch-action: pan-y on the
  // cells keeps up-and-down for scrolling the page; a plain tap is untouched.
  var anchor = null; // the last single day picked, for Shift-click
  var press = null; // { cell, id } while a pointer is down on a day
  var slid = false; // true from a slide's release until its click has passed

  function rowOf(cell) {
    return cells.filter(function (c) {
      return c.dataset.nurse === cell.dataset.nurse;
    });
  }

  function run(from, to) {
    var row = rowOf(from);
    var a = row.indexOf(from);
    var b = row.indexOf(to);
    return row.slice(Math.min(a, b), Math.max(a, b) + 1);
  }

  function openRun(days, from) {
    selection = days;
    selection.forEach(paint);
    var first = days[0].dataset.label;
    var last = days[days.length - 1].dataset.label;
    openMenu(selection, days[0].dataset.nurse + " · " + first + " – " + last, from);
  }

  function clearSlide() {
    selection.forEach(function (cell) {
      cell.classList.remove("is-selected");
    });
    selection = [];
    press = null;
  }

  cells.forEach(function (cell) {
    cell.addEventListener("pointerdown", function (event) {
      if (event.button !== 0 || !menu.hidden) return;
      press = { cell: cell, id: event.pointerId, moved: false };
    });
  });

  document.addEventListener("pointermove", function (event) {
    if (!press || event.pointerId !== press.id) return;
    var hit = document.elementFromPoint(event.clientX, event.clientY);
    var over = hit && hit.closest ? hit.closest(".cell.io") : null;
    if (!over || over.dataset.nurse !== press.cell.dataset.nurse) return;
    if (over === press.cell && !press.moved) return;
    press.moved = true;
    selection.forEach(function (cell) {
      cell.classList.remove("is-selected");
    });
    selection = run(press.cell, over);
    selection.forEach(paint);
  });

  document.addEventListener("pointerup", function (event) {
    if (!press || event.pointerId !== press.id) return;
    var moved = press.moved && selection.length > 1;
    var from = press.cell;
    press = null;
    if (!moved) {
      clearSlide();
      return;
    }
    // The click that follows this release must not reopen the menu for one
    // day; it fires in the same task, so a zero-delay reset is enough.
    slid = true;
    setTimeout(function () {
      slid = false;
    }, 0);
    anchor = from;
    openRun(selection, from);
  });

  // The page began to scroll (or the gesture was taken over): no selection.
  document.addEventListener("pointercancel", function (event) {
    if (press && event.pointerId === press.id) clearSlide();
  });

  var slideHint = document.querySelector("[data-slide-hint]");
  if (slideHint) slideHint.hidden = false; // the slide needs this script

  menu.querySelectorAll(".sheet-opt").forEach(function (opt) {
    opt.addEventListener("click", function () {
      (active || []).forEach(function (cell) {
        var type = opt.dataset.type;
        cell.dataset.state = type === "" ? "" : type === "requested" ? "requested" : "leave";
        cell.dataset.leave = type === "requested" || type === "" ? "" : type;
        render(cell);
      });
      saveMarks();
      closeMenu(false);
    });
  });
  menu.querySelector("[data-cancel]").addEventListener("click", function () {
    closeMenu(false);
  });
  menu.addEventListener("click", function (event) {
    if (event.target === menu) closeMenu(false);
  });

  // On submit, serialise the marked cells into hidden `off` inputs. The
  // server-rendered ones (the no-JS path) are dropped first so a mark cleared
  // in the page cannot come back from the previous render.
  var submitters = function () {
    return document.querySelectorAll('button[form="genForm"], #genForm button[type="submit"]');
  };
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
      // A leave mark with no kind (a redo of a week stored before kinds were
      // kept) posts as annual leave.
      input.value =
        cell.dataset.nurse +
        "|" +
        cell.dataset.date +
        "|" +
        (state === "leave" ? "leave:" + (cell.dataset.leave || "annual") : "requested");
      genForm.appendChild(input);
    });
    if (overlay) {
      overlay.hidden = false;
      var heading = document.getElementById("genTitle");
      if (heading) heading.focus();
    }
    if (status) status.textContent = I18N.working;
    // The disable must NOT happen while the submit event is dispatching: a
    // submitter disabled at form-data-construction time is dropped from the
    // POST. One tick later the form is serialised.
    setTimeout(function () {
      submitters().forEach(function (b) {
        b.disabled = true;
      });
    }, 0);
  });

  // Restored from the bfcache, the overlay would still be up and the button
  // still disabled — reset both.
  window.addEventListener("pageshow", function () {
    if (overlay) overlay.hidden = true;
    if (status) status.textContent = "";
    submitters().forEach(function (b) {
      b.disabled = false;
    });
    syncAdding();
  });
})();
