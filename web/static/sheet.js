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
})();
