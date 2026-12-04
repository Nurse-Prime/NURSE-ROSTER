// Progressive enhancement for the last-off page (spec §5). With JS off every
// nurse's card renders stacked and one Save posts them all — nothing in this
// file is load-bearing.
(function () {
  "use strict";

  // One nurse at a time: answering moves to the next card, Back steps to the
  // previous one. Save stays hidden until every card has an answer, so the
  // last answer can still be corrected before anything is posted.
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

    stack.addEventListener("change", function (event) {
      if (!event.target.matches('input[type="radio"]')) return;
      if (stepping && at < cards.length - 1) step(1);
      showSave(true);
    });

    show(false);
    showSave(false);
  });
})();
