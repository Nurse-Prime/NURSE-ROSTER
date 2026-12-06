// Progressive enhancement for the last-off page (spec §5). With JS off every
// nurse's card renders stacked and one Save posts them all — nothing in this
// file is load-bearing. With JS on: one nurse at a time, a tap on any chip
// (even the one already ticked) answers and moves on, Back steps to the
// previous card, and Save appears once every card has an answer.
(function () {
  "use strict";

  // Save stays hidden until every card has an answer, so the last answer can
  // still be corrected before anything is posted.
  document.querySelectorAll(".carry-stack").forEach(function (stack) {
    var cards = Array.prototype.slice.call(stack.querySelectorAll(".carry-card"));
    var save = stack.querySelector(".carry-save");
    var stepping = cards.length >= 2;
    var at = 0;

    function answered(card) {
      return card.querySelector('input[type="radio"]:checked') !== null;
    }

    function allAnswered() {
      return cards.every(answered);
    }

    function showSave(focus) {
      if (!save) return;
      var ready = allAnswered();
      save.hidden = !ready;
      if (ready && focus) save.focus();
    }

    function show(focus) {
      cards.forEach(function (card, i) {
        card.hidden = stepping && i !== at;
      });
      if (focus) {
        var who = cards[at].querySelector(".carry-who");
        if (who) who.focus();
      }
    }

    function step(by) {
      var next = at + by;
      if (next < 0 || next >= cards.length) return;
      at = next;
      show(true);
    }

    if (stepping) {
      stack.querySelectorAll("[data-back]").forEach(function (btn) {
        btn.hidden = false; // dead without JS, so it stays hidden until now
      });
      var first = cards[0].querySelector("[data-back]");
      if (first) first.hidden = true;
      stack.addEventListener("click", function (event) {
        if (event.target.closest("[data-back]")) step(-1);
      });
    }

    // Save takes focus only when the answer did not move her to another card.
    function answer() {
      var moved = stepping && at < cards.length - 1;
      if (moved) step(1);
      showSave(!moved);
    }

    // Arrow keys move the tick inside a radio group and fire click as they go;
    // those clicks browse, they do not answer. Space or Enter answers: Space on
    // a ticked radio fires no click, and Enter would submit the whole form.
    var arrowing = false;
    stack.addEventListener("keydown", function (event) {
      var onRadio = event.target.matches('input[type="radio"]');
      if (onRadio && (event.key === " " || event.key === "Enter")) {
        event.preventDefault();
        event.target.checked = true;
        answer();
        return;
      }
      arrowing = /^Arrow/.test(event.key);
    });
    stack.addEventListener("keyup", function () {
      arrowing = false;
    });

    // click, not change: re-tapping the ticked chip fires no change, and in
    // change mode every card starts ticked.
    stack.addEventListener("click", function (event) {
      if (!event.target.matches('input[type="radio"]')) return;
      if (arrowing) {
        showSave(false);
        return;
      }
      answer();
    });

    show(false);
    showSave(false);
  });
})();
