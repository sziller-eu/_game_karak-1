// ============================================================
// Character editor: pick the custom hero's look and skills
// ============================================================
// The server owns the rules and checks them again on save; this screen only keeps a
// player from picking something that would be refused.

(function () {
    "use strict";

    const $ = (id) => document.getElementById(id);
    const BASE = window.KARAK_BASE_URL || "";

    let editor = null;          // rules, skills and permissions from the server
    const picked = new Set();   // skill ids
    let look = null;            // profession of the chosen look

    function api(path) {
        return `${BASE}${karakGameScopedApiPath("lobby", `charactereditor${path}`)}`;
    }

    function asset(path) {
        return `${window.KARAK_STATIC_URL}/${String(path).replace(/^static\//, "")}`;
    }

    async function call(url, body) {
        const options = body === undefined
            ? {}
            : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
        const response = await karakFetch(url, options);
        const data = await response.json().catch(() => null);
        if (!response.ok) {
            const detail = data?.detail || `HTTP ${response.status}`;
            const error = new Error(typeof detail === "object" ? detail.message || JSON.stringify(detail) : detail);
            error.status = response.status;
            throw error;
        }
        karakSetLastRevision(data.revision);
        return data;
    }

    function element(tag, props, ...children) {
        const node = Object.assign(document.createElement(tag), props);
        node.append(...children);
        return node;
    }

    const lookEntry = () => editor.looks.find((entry) => entry.profession === look);
    const skill = (id) => editor.skills.find((s) => s.skill_id === id);
    const points = (ids) => ids.reduce((sum, id) => sum + skill(id).points, 0);

    // Picking replaces the pick of the same type once that type is full.
    function selectionWith(id) {
        const scope = skill(id).scope;
        const same = [...picked].filter((other) => skill(other).scope === scope);
        const dropped = new Set(same.slice(0, Math.max(0, same.length + 1 - editor.rules.max_per_scope)));
        return [...[...picked].filter((other) => !dropped.has(other)), id];
    }

    function allowed(ids) {
        return ids.length <= editor.rules.number_of_skills && points(ids) <= editor.rules.max_points;
    }

    function toggle(id) {
        if (picked.has(id)) {
            picked.delete(id);
        } else {
            const next = selectionWith(id);
            picked.clear();
            next.forEach((other) => picked.add(other));
        }
        $("editor-message").textContent = "";
        draw();
    }

    function skillButton(entry) {
        const isPicked = picked.has(entry.skill_id);
        const button = element("button", {
            type: "button",
            className: `skill${isPicked ? " picked" : ""}`,
            disabled: !editor.can_edit || (!isPicked && !allowed(selectionWith(entry.skill_id))),
        }, element("b", {}, entry.name),
            element("small", {}, entry.hero ? `${entry.hero}'s skill` : ""),
            element("small", {}, entry.description));
        button.dataset.skill = entry.skill_id;
        button.addEventListener("click", () => toggle(entry.skill_id));
        return button;
    }

    function drawGrid() {
        const scopes = Object.keys(editor.scopes);
        const values = [...new Set(editor.skills.map((s) => s.points))].sort((a, b) => b - a);
        const cells = [element("div", {}), ...scopes.map((s) => element("div", { className: "axis" }, editor.scopes[s]))];
        for (const value of values) {
            cells.push(element("div", { className: "axis" }, `${value} point${value === 1 ? "" : "s"}`));
            for (const scope of scopes) {
                cells.push(element("div", { className: "cell" },
                    ...editor.skills.filter((s) => s.scope === scope && s.points === value).map(skillButton)));
            }
        }
        const grid = $("skill-grid");
        const scroll = grid.scrollTop;
        grid.replaceChildren(...cells);
        grid.scrollTop = scroll;
    }

    function lookButton(entry) {
        const button = element("button", {
            type: "button",
            className: `look${entry.profession === look ? " picked" : ""}`,
            title: entry.label,
            disabled: !editor.can_edit,
        }, element("img", { src: asset(entry.tableau_path), alt: entry.label }));
        button.dataset.look = entry.profession;
        button.addEventListener("click", () => {
            look = entry.profession;
            $("editor-message").textContent = "";
            draw();
        });
        return button;
    }

    function draw() {
        const chosen = [...picked];
        drawGrid();
        $("hero-image").src = asset(lookEntry().image_path);
        $("hero-name").textContent = lookEntry().label;
        $("looks").replaceChildren(...editor.looks.map(lookButton));
        $("hero-picks").replaceChildren(...Object.keys(editor.scopes).map((scope) => {
            const id = chosen.find((other) => skill(other).scope === scope);
            return element("div", {}, `${editor.scopes[scope]}: ${id ? skill(id).name : "-"}`);
        }));
        $("points").textContent = `${points(chosen)} of ${editor.rules.max_points} points`;

        const saved = editor.custom_hero?.skills || [];
        const unchanged = saved.length === chosen.length && saved.every((id) => picked.has(id))
            && editor.custom_hero?.profession === look;
        $("save-btn").disabled = !editor.can_edit || unchanged || chosen.length !== editor.rules.number_of_skills;
        $("save-btn").textContent = saved.length ? (unchanged ? "Saved" : "Save changes") : "Save hero";
        $("remove-btn").hidden = !editor.can_edit || !saved.length;
    }

    async function load(message) {
        editor = await call(api(""));
        picked.clear();
        (editor.custom_hero?.skills || []).forEach((id) => picked.add(id));
        look = editor.custom_hero?.profession || editor.looks[0].profession;
        $("editor-message").textContent = message
            || (editor.can_edit ? "" : editor.in_lobby
                ? "Only the host can build the hero."
                : "The game has started; the hero can no longer be changed.");
        draw();
    }

    async function change(path, body, done) {
        try {
            await call(api(path), body);
            await load(done);
        } catch (error) {
            // 409: something else changed the lobby meanwhile. Show what is there now.
            if (error.status === 409) await load("The lobby changed meanwhile; please try again.");
            else $("editor-message").textContent = error.message;
        }
    }

    $("save-btn").addEventListener("click", () => change("/save", { skills: [...picked], look },
        `Saved. Assign the ${lookEntry().label} to a player in the lobby.`));
    $("remove-btn").addEventListener("click", () => change("/remove", {}, "Removed."));
    $("lobby-btn").addEventListener("click", () => { window.location.href = `${BASE}/phase2`; });

    if (karakRequireGameContext()) {
        load().catch((error) => { $("editor-message").textContent = error.message; });
    }
}());
