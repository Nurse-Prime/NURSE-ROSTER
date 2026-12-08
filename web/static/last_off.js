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

    // A new card must read as a new person (problem 2, 2026-12-08): the
    // ticked chip holds a beat, then the card slides out the way she is going
    // and the next slides in. Taps are blocked until it lands. Reduced motion
    // swaps at once and washes the new name instead.
    var HOLD_MS = 150;
    var moving = false;
    var still = window.matchMedia("(prefers-reduced-motion: reduce)");

    // Resolves with the animation, still holding its last frame, so the
    // leaving card cannot flash back in before it is hidden; the caller
    // cancels it once the swap is done.
    function slide(card, from, to, ms, easing) {
      if (!card.animate) return Promise.resolve(null);
      var anim = card.animate(
        [
          { transform: "translateX(" + from + ")", opacity: from === "0" ? 1 : 0 },
          { transform: "translateX(" + to + ")", opacity: to === "0" ? 1 : 0 },
        ],
        { duration: ms, easing: easing, fill: "forwards" }
      );
      return anim.finished.then(
        function () {
          return anim;
        },
        function () {
          return anim;
        }
      );
    }

    function release(anim) {
      if (anim) anim.cancel();
    }

    function step(by, hold) {
      var next = at + by;
      if (moving || next < 0 || next >= cards.length) return;
      var leaving = cards[at];
      at = next;
      moving = true;
      stack.classList.add("is-moving");
      function land() {
        moving = false;
        stack.classList.remove("is-moving");
      }
      if (still.matches) {
        // No slide, but the same beat and the same guard: a double tap must
        // not answer the next nurse just because the swap is instant.
        setTimeout(
          function () {
            show(true);
            var who = cards[at].querySelector(".carry-who");
            if (who) {
              who.classList.remove("is-new");
              void who.offsetWidth; // restart the wash
              who.classList.add("is-new");
            }
            setTimeout(land, 300);
          },
          hold ? HOLD_MS : 0
        );
        return;
      }
      var away = by > 0 ? "-35%" : "35%";
      var toward = by > 0 ? "35%" : "-35%";
      new Promise(function (done) {
        setTimeout(done, hold ? HOLD_MS : 0);
      })
        .then(function () {
          return slide(leaving, "0", away, 160, "cubic-bezier(0.4, 0, 1, 1)");
        })
        .then(function (out) {
          show(true);
          release(out);
          return slide(cards[at], toward, "0", 260, "cubic-bezier(0.2, 0.7, 0.3, 1)");
        })
        .then(function (inn) {
          release(inn);
          land();
        });
    }

    if (stepping) {
      stack.querySelectorAll("[data-back]").forEach(function (btn) {
        btn.hidden = false; // dead without JS, so it stays hidden until now
      });
      var first = cards[0].querySelector("[data-back]");
      if (first) first.hidden = true;
      stack.addEventListener("click", function (event) {
        if (event.target.closest("[data-back]")) step(-1, false);
      });
    }

    // Save takes focus only when the answer did not move her to another card.
    function answer() {
      var moved = stepping && at < cards.length - 1;
      if (moved) step(1, true);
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
        if (moving) return;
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
