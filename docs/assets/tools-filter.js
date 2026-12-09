// Tools page filter chips. Without this script the chips stay hidden and every row stays visible.
(function () {
  var box = document.querySelector("[data-chips]");
  var rows = document.querySelectorAll("#tools-table tr[data-key]");
  var count = document.querySelector("[data-count]");
  if (!box || !rows.length) return;
  box.hidden = false;
  box.addEventListener("click", function (event) {
    var chip = event.target.closest("[data-filter]");
    if (!chip) return;
    var key = chip.getAttribute("data-filter"), shown = 0;
    box.querySelectorAll("[data-filter]").forEach(function (c) { c.setAttribute("aria-pressed", String(c === chip)); });
    rows.forEach(function (row) {
      var show = key === "all" || row.getAttribute("data-key") === key;
      row.hidden = !show;
      if (show) shown += 1;
    });
    count.hidden = key === "all";
    count.textContent = "Showing " + shown + " of " + rows.length + " tools.";
  });
})();
