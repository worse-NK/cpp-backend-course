// A reader opens this reference separately. Never navigate its original tab or
// reconstruct a quiz from the URL; the browser is already keeping it intact.
(function () {
  "use strict";
  if (new URLSearchParams(location.search).get("from") !== "station") return;
  var button = document.querySelector("[data-return-reading]");
  var hint = document.querySelector("[data-return-hint]");
  if (!button || !hint) return;
  var desktop = location.protocol === "course:";
  button.hidden = false;
  button.addEventListener("click", function () {
    window.close();
    window.setTimeout(function () {
      hint.textContent = desktop
        ? "Закрой это окно приложения — станция осталась в предыдущем окне."
        : "Закрой эту вкладку — станция осталась открыта на прежнем месте.";
    }, 160);
  });
})();
