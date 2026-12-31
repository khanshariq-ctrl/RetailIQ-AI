(() => {
  const saved = localStorage.getItem("retail-theme");
  document.documentElement.setAttribute("data-bs-theme", saved === "light" ? "light" : "dark");
  document.addEventListener("click", (event) => {
    const toggle = event.target.closest("[data-theme-toggle]");
    if (!toggle) return;
    const dark = document.documentElement.getAttribute("data-bs-theme") !== "dark";
    document.documentElement.setAttribute("data-bs-theme", dark ? "dark" : "light");
    localStorage.setItem("retail-theme", dark ? "dark" : "light");
  });
})();
