(function () {
  try {
    var saved = localStorage.getItem("theme");
    if (saved === "dark" || saved === "light") {
      document.documentElement.setAttribute("data-theme", saved);
    }
  } catch (e) {}

  document.addEventListener("DOMContentLoaded", function () {
    var btn = document.getElementById("theme-toggle");
    if (!btn) return;

    function updateLabel(theme) {
      if (theme === "dark") btn.textContent = "Tema: Koyu";
      else if (theme === "light") btn.textContent = "Tema: Açık";
      else btn.textContent = "Tema: Otomatik";
    }

    var current = null;
    try {
      current = localStorage.getItem("theme");
    } catch (e) {}
    updateLabel(current);

    btn.addEventListener("click", function () {
      var next = current === "light" ? "dark" : current === "dark" ? null : "light";
      current = next;
      if (next) {
        document.documentElement.setAttribute("data-theme", next);
        try {
          localStorage.setItem("theme", next);
        } catch (e) {}
      } else {
        document.documentElement.removeAttribute("data-theme");
        try {
          localStorage.removeItem("theme");
        } catch (e) {}
      }
      updateLabel(next);
    });
  });
})();
