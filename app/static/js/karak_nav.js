// ============================================================
// Area navigation bar
// ============================================================
// Hero Editor, Lobby, Game and Results belong to a game. Without one they would only bounce back to
// the bootstrap page, so they are greyed out. With one, plain links are enough: each
// page reads the stored game context and moves on to wherever the game really is.

(function () {
    "use strict";

    const NEEDS_GAME = ["charactereditor", "lobby", "game", "results"];
    const links = Array.from(document.querySelectorAll(".karak-nav a"));

    function hasGame() {
        try {
            return Boolean(window.localStorage.getItem("karak.game_id")
                && window.localStorage.getItem("karak.participant_token"));
        } catch (_) {
            return false;
        }
    }

    function refresh() {
        const playing = hasGame();
        for (const link of links) {
            const off = NEEDS_GAME.includes(link.dataset.area) && !playing;
            link.classList.toggle("off", off);
            link.setAttribute("aria-disabled", String(off));
            link.title = off ? "No game joined in this browser yet" : "";
        }
    }

    for (const link of links) {
        link.addEventListener("click", (event) => {
            refresh();
            if (link.classList.contains("off")) event.preventDefault();
        });
    }
    // The context changes when a game is created or left, in this tab or another one.
    window.addEventListener("storage", refresh);
    window.addEventListener("pageshow", refresh);
    window.setInterval(refresh, 1000);
    refresh();
}());
