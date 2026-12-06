// ============================================================
// Karak game-scoped browser context
// ============================================================

(function () {
    "use strict";

    const GAME_ID_KEY = "karak.game_id";
    const PARTICIPANT_TOKEN_KEY = "karak.participant_token";
    let lastRevision = null;

    function getGameContext() {
        try {
            const gameId = window.localStorage.getItem(GAME_ID_KEY) || "";
            const participantToken = window.localStorage.getItem(PARTICIPANT_TOKEN_KEY) || "";
            if (!gameId || !participantToken) {
                return null;
            }
            return {
                game_id: gameId,
                participant_token: participantToken,
            };
        } catch (_) {
            return null;
        }
    }

    function setGameContext(gameId, participantToken) {
        const cleanGameId = String(gameId || "").trim();
        const cleanToken = String(participantToken || "").trim();
        if (!cleanGameId || !cleanToken) {
            clearGameContext();
            return;
        }
        try {
            window.localStorage.setItem(GAME_ID_KEY, cleanGameId);
            window.localStorage.setItem(PARTICIPANT_TOKEN_KEY, cleanToken);
        } catch (_) {
            // Keep this adapter replaceable; storage failures are surfaced by later API failures.
        }
        lastRevision = null;
    }

    function clearGameContext() {
        try {
            window.localStorage.removeItem(GAME_ID_KEY);
            window.localStorage.removeItem(PARTICIPANT_TOKEN_KEY);
        } catch (_) {
            // Storage may be disabled.
        }
        lastRevision = null;
    }

    function requireGameContext() {
        const context = getGameContext();
        if (!context) {
            window.location.href = (window.KARAK_BASE_URL || "") + "/phase1";
            return null;
        }
        return context;
    }

    function gameScopedApiPath(section, path) {
        const context = requireGameContext();
        if (!context) {
            return "";
        }
        const cleanSection = String(section || "").replace(/^\/+|\/+$/g, "");
        const cleanPath = String(path || "").startsWith("/") ? path : `/${path || ""}`;
        return `/api/games/${encodeURIComponent(context.game_id)}/${cleanSection}${cleanPath}`;
    }

    function gameStateApiPath(query = "") {
        const context = requireGameContext();
        if (!context) {
            return "";
        }
        const suffix = query ? `?${String(query).replace(/^\?/, "")}` : "";
        return `/api/games/${encodeURIComponent(context.game_id)}/state${suffix}`;
    }

    function getLastRevision() {
        return typeof lastRevision === "number" ? lastRevision : null;
    }

    function setLastRevision(revision) {
        const parsed = Number(revision);
        if (Number.isInteger(parsed) && parsed >= 0) {
            lastRevision = parsed;
        }
    }

    window.KarakGameContext = {
        get: getGameContext,
        set: setGameContext,
        clear: clearGameContext,
        require: requireGameContext,
        gameScopedApiPath,
        gameStateApiPath,
        getLastRevision,
        setLastRevision,
        participantTokenHeader: "X-Karak-Participant-Token",
        expectedRevisionHeader: "X-Karak-Expected-Revision",
    };

    window.karakGetGameContext = getGameContext;
    window.karakSetGameContext = setGameContext;
    window.karakClearGameContext = clearGameContext;
    window.karakRequireGameContext = requireGameContext;
    window.karakGameScopedApiPath = gameScopedApiPath;
    window.karakGameStateApiPath = gameStateApiPath;
    window.karakGetLastRevision = getLastRevision;
    window.karakSetLastRevision = setLastRevision;
}());
