(function () {

    const savedTheme = localStorage.getItem("theme");

    if (savedTheme && window.themePaths) {
        const themeLink = document.getElementById("themeStylesheet");
        if (themeLink) {
            themeLink.setAttribute("href", window.themePaths[savedTheme]);
        }
    }

    const themes = ["light", "dark", "custom"];
    let currentIndex = 0;

    const body = document.body;
    const icon = document.getElementById("themeIcon");

    let currentTheme = savedTheme || document.body.dataset.theme || "light";

    if (themes.includes(currentTheme)) {
        currentIndex = themes.indexOf(currentTheme);
    }

    applyTheme(currentTheme);

    document.addEventListener("click", function(e){
        if(e.target.closest("#themeToggle")){
            currentIndex = (currentIndex + 1) % themes.length;
            applyTheme(themes[currentIndex]);
        }
    });

    function applyTheme(theme) {

        localStorage.setItem("theme", theme);

        const themeLink = document.getElementById("themeStylesheet");

        if (!window.themePaths) return;

        const newHref = window.themePaths[theme];

        if (themeLink && newHref) {
            themeLink.setAttribute("href", newHref);
        }

        // icono
        if (theme === "light") {
            icon.className = "bi bi-sun";
        } else if (theme === "dark") {
            icon.className = "bi bi-moon";
        } else {
            icon.className = "bi bi-palette";
        }
    }

})();