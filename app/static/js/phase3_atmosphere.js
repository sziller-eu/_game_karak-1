// ============================================================
// Atmosphere view: an alternative renderer for the Phase 3 map and fights.
//
// Presentation only. It reads the state that phase3_game.js already keeps
// (latestMap, latestPlayers, latestFight) and acts on the game exclusively by
// pressing the existing move / rotate / confirm buttons, so permissions and
// turn rules stay in one place. With the view switched off, nothing here
// draws or handles input.
// ============================================================

(function () {
    "use strict";

    const VIEW_KEY = "karak.view";
    const SOUND_KEY = "karak.atmosphere.sound";

    const T = 230;               // world size of one tile, px
    const MOVE_SEC = 0.75;
    const DICE_SEC = 1.4;
    const RESULT_SEC = 5;
    const DIRS = {N: [0, 1], E: [1, 0], S: [0, -1], W: [-1, 0]};

    const frameEl = document.getElementById("map");
    if (!frameEl) return;

    function readSetting(key) {
        try { return window.localStorage.getItem(key); } catch (_) { return null; }
    }
    function writeSetting(key, value) {
        try { window.localStorage.setItem(key, value); } catch (_) { /* storage disabled */ }
    }

    let enabled = readSetting(VIEW_KEY) === "atmosphere";
    let soundOn = readSetting(SOUND_KEY) !== "off";
    let raf = null, last = 0, time = 0, shake = 0;
    let W = 0, H = 0, DPR = 1;
    let parts = [], eyes = null, eyeTimer = 2;
    let knownTiles = null;          // key -> reveal progress 0..1
    const walkers = new Map();      // player_id -> {x, y, fx, fy, p, face}
    let activeId = null;
    let pendingKey = null;          // square of the tile awaiting rotation / confirmation
    const cam = {x: 0, y: 0, ox: 0, oy: 0, z: 1, mx: 0, my: 0, placed: false};
    const dust = Array.from({length: 90}, () => ({
        x: Math.random(), y: Math.random(), z: 0.3 + Math.random(), p: Math.random() * 7,
    }));

    /* ---------- DOM ---------- */

    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    const canvas = el("canvas", "atmo-canvas");
    const g = canvas.getContext("2d");
    const dark = document.createElement("canvas");
    const dg = dark.getContext("2d");
    frameEl.appendChild(canvas);

    const controls = el("div", "atmo-controls");
    const viewBtn = el("button", "atmo-btn");
    const soundBtn = el("button", "atmo-btn atmo-only");
    const centerBtn = el("button", "atmo-btn atmo-only", "◎");
    viewBtn.type = soundBtn.type = centerBtn.type = "button";
    centerBtn.title = "Center on active player (C)";
    const boardBtn = el("button", "atmo-btn atmo-only atmo-board-only-map");
    boardBtn.type = "button";
    boardBtn.title = "Switch between the flat map and the board (B)";
    controls.append(boardBtn, viewBtn, soundBtn, centerBtn);
    frameEl.appendChild(controls);

    const tiltSlider = el("input", "atmo-tilt");
    tiltSlider.type = "range";
    tiltSlider.min = "0.35";
    tiltSlider.max = "1.1";
    tiltSlider.step = "0.01";
    tiltSlider.title = "Viewing angle";
    frameEl.appendChild(tiltSlider);

    // Fight stage, shown above the existing controls inside the fight modal.
    const modalWindow = document.querySelector("#fight-modal .modal-window");
    const stage = el("canvas", "atmo-stage");
    const sg = stage.getContext("2d");
    if (modalWindow) modalWindow.prepend(stage);

    // Outcome banner, shown over the whole page once a fight has resolved.
    const resultLayer = el("canvas", "atmo-result");
    const rg = resultLayer.getContext("2d");
    document.body.appendChild(resultLayer);

    function press(buttonId) {
        const b = document.getElementById(buttonId);
        if (!b || b.disabled) return false;
        b.click();
        return true;
    }

    /* ---------- images ---------- */

    const images = new Map();
    function trimMargins(c) {
        const b = opaqueBounds(c);
        const out = document.createElement("canvas");
        out.width = b.w;
        out.height = b.h;
        out.getContext("2d").drawImage(c, -b.x, -b.y);
        return out;
    }

    function image(src, maxSize, trim = false) {
        if (!src) return null;
        let entry = images.get(src);
        if (!entry) {
            entry = {ready: null};
            images.set(src, entry);
            const img = new Image();
            img.onload = () => {
                // Source art is large; draw from a smaller cached copy.
                const k = Math.min(1, maxSize / Math.max(img.width, img.height));
                const c = document.createElement("canvas");
                c.width = Math.round(img.width * k);
                c.height = Math.round(img.height * k);
                c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
                entry.ready = trim ? trimMargins(c) : c;
            };
            img.src = src;
        }
        return entry.ready;
    }

    function tileImage(tile, x, y) {
        const base = `${window.KARAK_STATIC_URL}/media/tiles/`;
        if (tile.collapse_state === "collapsed") {
            const path = tile.collapsed_tile_image_path || latestMap?.world_event?.collapsed_tile_image_path;
            return image(path ? karakStaticAsset(path) : base + "tile_start-back.png", 512);
        }
        if (tile.archetype_id === "entrance") return image(base + "entrance.png", 512);
        return image(`${base}${tile.img_base}-${getTileVariant(tile, x, y)}.png`, 512);
    }

    function entityImage(entityId) {
        return image(`${window.KARAK_STATIC_URL}/media/tile-content/${entityId}.png`, 512);
    }

    function figurine(player) {
        return player?.figurine_path ? image(karakStaticAsset(player.figurine_path), 512) : null;
    }

    // Heroes have dedicated art for fights, named after their figurine file.
    function fightImage(player) {
        const name = player?.figurine_path?.match(/([^/]+)-fig\.png$/)?.[1];
        const art = name
            ? image(`${window.KARAK_STATIC_URL}/media/hero-images/${name}_fight.png`, 1024, true)
            : null;
        return art || figurine(player);
    }

    // Monsters' fight art is named after the entity; those without any keep their tile picture.
    function monsterFightImage(entityId) {
        return image(`${window.KARAK_STATIC_URL}/media/monster-images/${entityId}_fight.png`, 1024, true)
            || entityImage(entityId);
    }

    /* ---------- sound ---------- */

    let ac = null, master = null, dripTimer = null;

    function startSound() {
        if (!enabled || !soundOn) return;
        if (!ac) {
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) return;
            ac = new Ctx();
            master = ac.createGain();
            master.gain.value = 0.5;
            master.connect(ac.destination);
            const buf = ac.createBuffer(1, ac.sampleRate * 4, ac.sampleRate);
            const d = buf.getChannelData(0);
            let prev = 0;
            for (let i = 0; i < d.length; i++) {
                prev = (prev + 0.02 * (Math.random() * 2 - 1)) / 1.02;
                d[i] = prev * 3.5;
            }
            const src = ac.createBufferSource();
            src.buffer = buf;
            src.loop = true;
            const filter = ac.createBiquadFilter();
            filter.type = "lowpass";
            filter.frequency.value = 220;
            const vol = ac.createGain();
            vol.gain.value = 0.35;
            src.connect(filter).connect(vol).connect(master);
            src.start();
        }
        if (ac.state === "suspended") ac.resume();
        if (dripTimer === null) scheduleDrip();
    }

    function stopSound() {
        window.clearTimeout(dripTimer);
        dripTimer = null;
        if (ac && ac.state === "running") ac.suspend();
    }

    function scheduleDrip() {
        dripTimer = window.setTimeout(() => {
            if (!document.hidden) tone(900 + Math.random() * 900, 0.25, 0.035, "sine", 0.5);
            scheduleDrip();
        }, 2500 + Math.random() * 6000);
    }

    function tone(freq, dur, vol, type = "sine", slide = 1) {
        if (!ac || ac.state !== "running" || !soundOn || !enabled) return;
        const o = ac.createOscillator(), a = ac.createGain(), n = ac.currentTime;
        o.type = type;
        o.frequency.setValueAtTime(freq, n);
        o.frequency.exponentialRampToValueAtTime(freq * slide, n + dur);
        a.gain.setValueAtTime(vol, n);
        a.gain.exponentialRampToValueAtTime(0.0001, n + dur);
        o.connect(a).connect(master);
        o.start();
        o.stop(n + dur);
    }

    /* ---------- state helpers ---------- */

    const ease = t => t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
    const clamp01 = v => Math.max(0, Math.min(1, v));
    const tiles = () => latestMap?.tiles || {};
    const players = () => latestPlayers?.players || [];
    const activePlayer = () => latestPlayers?.active_player || null;

    function syncTiles(dt) {
        const current = tiles();
        const keys = Object.keys(current);
        if (!keys.length) return;
        if (knownTiles === null) {
            knownTiles = new Map(keys.map(k => [k, 1]));
            return;
        }
        for (const k of keys) {
            if (!knownTiles.has(k)) {
                knownTiles.set(k, 0);
                const [x, y] = k.split(",").map(Number);
                shake = 7;
                tone(70, 0.9, 0.25, "sawtooth", 0.5);
                for (let i = 0; i < 70; i++) {
                    parts.push({
                        x: x * T + (Math.random() - 0.5) * T, y: -y * T + (Math.random() - 0.5) * T,
                        vx: (Math.random() - 0.5) * 70, vy: -Math.random() * 70,
                        life: 0.6 + Math.random() * 1.2, c: "170,145,110", r: 2 + Math.random() * 5,
                    });
                }
            }
            knownTiles.set(k, Math.min(1, knownTiles.get(k) + dt * 1.4));
        }
        for (const k of [...knownTiles.keys()]) {
            if (!(k in current)) knownTiles.delete(k);
        }
    }

    function syncWalkers(dt) {
        const seen = new Set();
        for (const p of players()) {
            const id = Number(p.player_id);
            const x = Number(p.position?.x || 0), y = Number(p.position?.y || 0);
            seen.add(id);
            let w = walkers.get(id);
            if (!w) {
                walkers.set(id, {x, y, fx: x, fy: y, p: 1, face: 1});
                continue;
            }
            if (w.x !== x || w.y !== y) {
                const e = ease(w.p);
                w.fx = w.fx + (w.x - w.fx) * e;
                w.fy = w.fy + (w.y - w.fy) * e;
                if (x !== w.x) w.face = x > w.x ? 1 : -1;
                w.x = x;
                w.y = y;
                w.p = 0;
                tone(130, 0.12, 0.1, "triangle", 0.5);
            }
            w.p = Math.min(1, w.p + dt / MOVE_SEC);
        }
        for (const id of [...walkers.keys()]) {
            if (!seen.has(id)) walkers.delete(id);
        }
        const id = activePlayer() ? Number(activePlayer().player_id) : null;
        if (id !== activeId) {
            activeId = id;
            cam.ox = cam.oy = 0;
        }
    }

    function walkerWorldPos(w) {
        const e = ease(w.p);
        return [(w.fx + (w.x - w.fx) * e) * T, -(w.fy + (w.y - w.fy) * e) * T];
    }

    // Directions the active player could step in right now, with whether the
    // destination has been discovered yet.
    function openExits() {
        const p = activePlayer();
        const here = p && tiles()[`${p.position?.x},${p.position?.y}`];
        if (!here) return [];
        const out = [];
        for (const [dir, [dx, dy]] of Object.entries(DIRS)) {
            const btn = document.getElementById(`move-${dir.toLowerCase()}-btn`);
            if (!btn || btn.disabled || !here.doors?.[dir]) continue;
            const x = p.position.x + dx, y = p.position.y + dy;
            const there = tiles()[`${x},${y}`];
            const opposite = {N: "S", S: "N", E: "W", W: "E"}[dir];
            if (there && there.doors && !there.doors[opposite]) continue;
            out.push({dir, x, y, known: !!there});
        }
        return out;
    }

    /* ---------- map drawing ---------- */

    function resize() {
        const w = frameEl.clientWidth, h = frameEl.clientHeight;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        if (w === W && h === H && dpr === DPR) return;
        W = w; H = h; DPR = dpr;
        canvas.width = Math.max(1, W * DPR);
        canvas.height = Math.max(1, H * DPR);
        dark.width = Math.max(1, W);
        dark.height = Math.max(1, H);
    }

    // Two cameras over the same world. World x/y lie on the floor (y grows
    // towards the viewer), h is height above it. The flat map looks straight
    // down; the board looks across the table, tilted by `tilt` radians.
    const BOARD_KEY = "karak.atmosphere.board";
    const TILT_KEY = "karak.atmosphere.tilt";
    const CAM_DIST = 1250;
    const SLAB = 22;
    let board = readSetting(BOARD_KEY) === "on";
    let tilt = Math.max(0.35, Math.min(1.1, Number(readSetting(TILT_KEY)) || 0.85));

    // Returns [screenX, screenY, scale at that point].
    function toScreen(wx, wy, h = 0) {
        const u = wx - cam.x, v = wy - cam.y;
        if (!board) return [u * cam.z + W / 2, v * cam.z + H / 2, cam.z];
        const sin = Math.sin(tilt), cos = Math.cos(tilt);
        const depth = Math.max(CAM_DIST * 0.08, CAM_DIST - v * sin - h * cos);
        const k = cam.z * CAM_DIST / depth;
        return [u * k + W / 2, (v * cos - h * sin) * k + H / 2, k];
    }

    // The point on the floor under a screen position.
    function toWorld(sx, sy) {
        const x = sx - W / 2, y = sy - H / 2;
        if (!board) return [x / cam.z + cam.x, y / cam.z + cam.y];
        const sin = Math.sin(tilt), f = cam.z * CAM_DIST;
        const v = y * CAM_DIST / Math.max(1, f * Math.cos(tilt) + y * sin);
        return [x * (CAM_DIST - v * sin) / f + cam.x, v + cam.y];
    }

    const squash = () => board ? Math.cos(tilt) : 1;

    function hole(x, y, r, strength, sq = 1) {
        if (r <= 0) return;
        dg.save();
        dg.translate(x, y);
        dg.scale(1, sq);
        const gr = dg.createRadialGradient(0, 0, 0, 0, 0, r);
        gr.addColorStop(0, `rgba(0,0,0,${strength})`);
        gr.addColorStop(0.5, `rgba(0,0,0,${strength * 0.65})`);
        gr.addColorStop(1, "rgba(0,0,0,0)");
        dg.fillStyle = gr;
        dg.fillRect(-r, -r, r * 2, r * 2);
        dg.restore();
    }

    function glow(ctx, x, y, r, a, sq = 1) {
        ctx.save();
        ctx.translate(x, y);
        ctx.scale(1, sq);
        const gr = ctx.createRadialGradient(0, 0, 0, 0, 0, r);
        gr.addColorStop(0, `rgba(255,140,40,${a})`);
        gr.addColorStop(1, "rgba(255,90,10,0)");
        ctx.fillStyle = gr;
        ctx.fillRect(-r, -r, r * 2, r * 2);
        ctx.restore();
    }

    // Puts the origin on the floor at (wx, wy), so flat drawings lie on it.
    function onFloor(wx, wy) {
        if (!board) {
            g.translate(wx, wy);
            return;
        }
        const o = toScreen(wx, wy), a = toScreen(wx + 1, wy), b = toScreen(wx, wy + 1);
        g.transform(a[0] - o[0], a[1] - o[1], b[0] - o[0], b[1] - o[1], o[0], o[1]);
    }

    function drawTile(key, tile) {
        const [x, y] = key.split(",").map(Number);
        const k = ease(knownTiles?.get(key) ?? 1);
        const cx = x * T, cy = -y * T, s = T * (0.82 + 0.18 * k);
        const img = tileImage(tile, x, y);
        g.save();
        g.globalAlpha = k;
        g.translate(cx, cy);
        g.save();
        g.rotate((tile.rotation_q || 0) * Math.PI / 2);
        if (img) {
            g.drawImage(img, -s / 2, -s / 2, s, s);
        } else {
            g.fillStyle = "#3a332b";
            g.fillRect(-s / 2, -s / 2, s, s);
        }
        g.restore();

        if (key === pendingKey) {
            g.strokeStyle = `rgba(255,185,100,${0.7 + Math.sin(time * 3) * 0.25})`;
            g.lineWidth = 5;
            g.setLineDash([16, 10]);
            g.lineDashOffset = -time * 22;
            g.strokeRect(-s / 2 + 3, -s / 2 + 3, s - 6, s - 6);
            g.setLineDash([]);
        }

        if (tile.collapse_state === "collapsed") {
            g.fillStyle = "rgba(0,0,0,.55)";
            g.fillRect(-s / 2, -s / 2, s, s);
        } else if (tile.will_collapse_next) {
            g.fillStyle = `rgba(255,70,20,${0.16 + Math.sin(time * 4) * 0.1})`;
            g.fillRect(-s / 2, -s / 2, s, s);
            if (Math.random() < 0.08) {
                parts.push({
                    x: cx + (Math.random() - 0.5) * T, y: cy + (Math.random() - 0.5) * T,
                    vx: 0, vy: 40 + Math.random() * 40, life: 0.8, c: "150,130,100", r: 3,
                });
            }
        }
        g.restore();
    }

    // The item or monster on a tile: a separate pass, so rats can run underneath.
    function drawTileContent(key, tile) {
        const [x, y] = key.split(",").map(Number);
        const content = tile.collapse_state === "collapsed" ? null
            : tile.entity_id ? entityImage(tile.entity_id)
            : tile.object_item?.image_path ? image(karakStaticAsset(tile.object_item.image_path), 512)
            : null;
        if (content) {
            g.save();
            g.globalAlpha = ease(knownTiles?.get(key) ?? 1);
            g.translate(x * T, -y * T);
            // As the piece swells it seems to lift: its shadow drifts out and softens.
            const pulse = 0.5 + 0.5 * Math.sin(time * 2.2 + x * 3 + y);
            const z = T * 0.5 * (0.965 + 0.07 * pulse);
            const k = cam.z * DPR; // canvas shadows ignore the current transform
            g.save();
            g.translate(T * 0.08, -T * 0.08);
            g.shadowColor = `rgba(0,0,0,${0.8 - 0.25 * pulse})`;
            g.shadowBlur = (9 + 14 * pulse) * k;
            g.shadowOffsetX = (7 + 8 * pulse) * k;
            g.shadowOffsetY = (10 + 10 * pulse) * k;
            g.drawImage(content, -z / 2, -z / 2, z, z);
            g.restore();
            g.restore();
        }
    }

    // Where heroes stand on a tile: [x, y] in tile widths from its centre (negative
    // y is the far side), by how many are there, plus how much they shrink to fit.
    // On the board they keep to the back, so the tile itself stays readable.
    const FORMATIONS = [
        {scale: 1, flat: [[-0.2, 0.33]], board: [[-0.24, -0.31]]},
        {scale: 0.88, flat: [[-0.26, 0.34], [0.26, 0.34]], board: [[-0.27, -0.32], [0.27, -0.32]]},
        {scale: 0.78, flat: [[0, 0.09], [-0.31, 0.4], [0.31, 0.4]],
            board: [[-0.33, -0.29], [0, -0.36], [0.33, -0.29]]},
        {scale: 0.7, flat: [[-0.28, 0.07], [0.28, 0.07], [-0.28, 0.42], [0.28, 0.42]],
            board: [[-0.33, -0.36], [0.33, -0.36], [-0.14, -0.16], [0.14, -0.16]]},
        {scale: 0.64, flat: [[-0.32, 0.05], [0.32, 0.05], [0, 0.24], [-0.32, 0.43], [0.32, 0.43]],
            board: [[-0.34, -0.36], [0, -0.38], [0.34, -0.36], [-0.18, -0.13], [0.18, -0.13]]},
    ];

    function placedHeroes() {
        const list = players()
            .map((p, idx) => ({p, idx, w: walkers.get(Number(p.player_id))}))
            .filter(e => e.w);
        const groups = new Map();
        for (const e of list) {
            const k = `${e.w.x},${e.w.y}`;
            if (!groups.has(k)) groups.set(k, []);
            groups.get(k).push(e);
        }
        for (const group of groups.values()) {
            const f = FORMATIONS[Math.min(group.length, FORMATIONS.length) - 1];
            group.forEach((e, i) => {
                const spots = board ? f.board : f.flat;
                const [ox, oy] = spots[i % spots.length];
                const w = e.w;
                if (w.scale === undefined) {
                    Object.assign(w, {ox, oy, scale: f.scale, placedAt: time});
                }
                // Shuffle into the new spot when someone arrives or leaves.
                const k = 1 - Math.exp(-Math.min(0.1, time - w.placedAt) * 7);
                w.ox += (ox - w.ox) * k;
                w.oy += (oy - w.oy) * k;
                w.scale += (f.scale - w.scale) * k;
                w.placedAt = time;
                const [wx, wy] = walkerWorldPos(w);
                e.x = wx + w.ox * T;
                e.y = wy + w.oy * T;
                e.scale = w.scale;
                e.active = Number(e.p.player_id) === activeId;
            });
        }
        return list.sort((a, b) => a.y - b.y);
    }

    function drawFigures() {
        for (const e of placedHeroes()) {
            const {active, x, y} = e;
            const h = (active ? 140 : 112) * e.scale, wd = h * 0.755;
            const walking = e.w.p < 1;
            const bob = walking ? Math.abs(Math.sin(e.w.p * Math.PI * 3)) * 18 : Math.sin(time * 2 + e.idx) * 2;
            g.fillStyle = "rgba(0,0,0,.5)";
            g.beginPath();
            g.ellipse(x, y, wd * 0.4, wd * 0.12, 0, 0, 7);
            g.fill();
            g.save();
            g.translate(x, y - bob);
            g.scale(e.w.face, 1 + (walking ? 0 : Math.sin(time * 2 + e.idx) * 0.012));
            g.rotate(walking ? Math.sin(e.w.p * Math.PI * 6) * 0.07 : 0);
            const img = figurine(e.p);
            if (img) {
                const iw = h * img.width / img.height;
                g.drawImage(img, -iw / 2, -h, iw, h);
            } else {
                g.fillStyle = getPlayerTokenColor(e.p.player_id, e.idx);
                g.beginPath();
                g.arc(0, -h * 0.35, h * 0.3, 0, 7);
                g.fill();
            }
            g.restore();
        }
    }

    /* ---------- board scene ---------- */

    function quad(points) {
        g.beginPath();
        points.forEach(([x, y, h], i) => {
            const [sx, sy] = toScreen(x, y, h);
            if (i) g.lineTo(sx, sy); else g.moveTo(sx, sy);
        });
        g.closePath();
    }

    const turnedArt = new WeakMap();   // tile image -> its four rotations
    function rotatedTile(img, q) {
        if (!q) return img;
        let set = turnedArt.get(img);
        if (!set) turnedArt.set(img, set = []);
        if (!set[q]) {
            const c = document.createElement("canvas");
            c.width = img.width;
            c.height = img.height;
            const x = c.getContext("2d");
            x.translate(c.width / 2, c.height / 2);
            x.rotate(q * Math.PI / 2);
            x.drawImage(img, -c.width / 2, -c.height / 2);
            set[q] = c;
        }
        return set[q];
    }

    function drawSlab(key, tile) {
        const [tx, ty] = key.split(",").map(Number);
        const k = ease(knownTiles?.get(key) ?? 1);
        const cx = tx * T, cy = -ty * T, half = T / 2 - 2.5;
        const x0 = cx - half, x1 = cx + half, y0 = cy - half, y1 = cy + half;
        const h = -(1 - k) * 160;   // a new tile rises into place
        g.save();
        g.globalAlpha = k;

        const face = (points, fill) => {
            quad(points);
            g.fillStyle = fill;
            g.fill();
        };
        if (x0 > cam.x) face([[x0, y0, h], [x0, y1, h], [x0, y1, h - SLAB], [x0, y0, h - SLAB]], "#3b2d20");
        if (x1 < cam.x) face([[x1, y0, h], [x1, y1, h], [x1, y1, h - SLAB], [x1, y0, h - SLAB]], "#3b2d20");
        face([[x0, y1, h], [x1, y1, h], [x1, y1, h - SLAB], [x0, y1, h - SLAB]], "#6b543a");

        const top = [[x0, y0, h], [x1, y0, h], [x1, y1, h], [x0, y1, h]];
        face(top, "#3a332b");
        const img = tileImage(tile, tx, ty);
        if (img) {
            // Canvas has no perspective transform; the top is drawn in thin rows.
            const tex = rotatedTile(img, tile.collapse_state === "collapsed" ? 0 : (tile.rotation_q || 0) & 3);
            g.save();
            quad(top);
            g.clip();
            const rows = Math.max(10, Math.min(72, Math.round((toScreen(cx, y1, h)[1] - toScreen(cx, y0, h)[1]) / 3)));
            for (let i = 0; i < rows; i++) {
                const va = y0 + i * (y1 - y0) / rows, vb = y0 + (i + 1) * (y1 - y0) / rows;
                const [left, sb, scale] = toScreen(x0, vb, h);
                const sa = toScreen(x0, va, h)[1];
                const [leftFar] = toScreen(x0, va, h);
                const l = Math.min(left, leftFar);
                const w = Math.max((x1 - x0) * scale, toScreen(x1, va, h)[0] - l);
                const midL = (left + leftFar) / 2, midW = (toScreen(x1, va, h)[0] + toScreen(x1, vb, h)[0]) / 2 - midL;
                g.drawImage(tex, 0, i * tex.height / rows, tex.width, tex.height / rows,
                    midL, sa - 0.4, midW || w, sb - sa + 0.8);
            }
            g.restore();
        }

        if (tile.collapse_state === "collapsed") {
            face(top, "rgba(0,0,0,.55)");
        } else if (tile.will_collapse_next) {
            face(top, `rgba(255,70,20,${0.16 + Math.sin(time * 4) * 0.1})`);
            if (Math.random() < 0.08) {
                parts.push({
                    x: cx + (Math.random() - 0.5) * T, y: cy + (Math.random() - 0.5) * T,
                    vx: 0, vy: 40 + Math.random() * 40, life: 0.8, c: "150,130,100", r: 3,
                });
            }
        }
        if (key === pendingKey) {
            quad(top);
            g.strokeStyle = `rgba(255,185,100,${0.7 + Math.sin(time * 3) * 0.25})`;
            g.lineWidth = 3.5;
            g.setLineDash([14, 9]);
            g.lineDashOffset = -time * 22;
            g.stroke();
            g.setLineDash([]);
        }

        // Loot lies flat on the tile; monsters are standees and are drawn later.
        const monster = tile.entity_id && tile.entity_can_combat;
        const loot = tile.collapse_state === "collapsed" || monster ? null
            : tile.entity_id ? entityImage(tile.entity_id)
            : tile.object_item?.image_path ? image(karakStaticAsset(tile.object_item.image_path), 512)
            : null;
        if (loot) drawItem(loot, cx + T * 0.1, cy - T * 0.08, h);
        g.restore();
    }

    // The image's silhouette in a single colour, for the sides of a standee.
    const silhouettes = new WeakMap();
    function silhouette(img, color) {
        let set = silhouettes.get(img);
        if (!set) silhouettes.set(img, set = {});
        if (!set[color]) {
            const c = document.createElement("canvas");
            c.width = img.width;
            c.height = img.height;
            const x = c.getContext("2d");
            x.drawImage(img, 0, 0);
            x.globalCompositeOperation = "source-in";
            x.fillStyle = color;
            x.fillRect(0, 0, c.width, c.height);
            set[color] = c;
        }
        return set[color];
    }

    // The opaque part of an image, so a standee's feet meet its base.
    const opaque = new WeakMap();
    function opaqueBounds(img) {
        let b = opaque.get(img);
        if (!b) {
            const data = img.getContext("2d").getImageData(0, 0, img.width, img.height).data;
            let x0 = img.width, y0 = img.height, x1 = -1, y1 = -1;
            for (let y = 0; y < img.height; y++) {
                for (let x = 0; x < img.width; x++) {
                    if (data[(y * img.width + x) * 4 + 3] < 40) continue;
                    if (x < x0) x0 = x;
                    if (x > x1) x1 = x;
                    if (y < y0) y0 = y;
                    y1 = y;
                }
            }
            b = x1 < 0 ? {x: 0, y: 0, w: img.width, h: img.height}
                : {x: x0, y: y0, w: x1 - x0 + 1, h: y1 - y0 + 1};
            opaque.set(img, b);
        }
        return b;
    }

    // The colour of a standee's or token's cut edge: the median colour of the
    // picture's own border, darkened so the side still reads as a side.
    const EDGE_SHADE = 0.8;
    const edgeColors = new WeakMap();
    function edgeColor(img) {
        let color = edgeColors.get(img);
        if (color) return color;
        const w = img.width, h = img.height;
        const data = img.getContext("2d").getImageData(0, 0, w, h).data;
        // Distance of every pixel from the outline, in pixels (two-pass sweep).
        const dist = new Uint16Array(w * h);
        for (let y = 0; y < h; y++) {
            for (let x = 0; x < w; x++) {
                const i = y * w + x;
                if (data[i * 4 + 3] < 128) continue;
                dist[i] = 1 + Math.min(x ? dist[i - 1] : 0, y ? dist[i - w] : 0);
            }
        }
        for (let y = h - 1; y >= 0; y--) {
            for (let x = w - 1; x >= 0; x--) {
                const i = y * w + x;
                if (!dist[i]) continue;
                dist[i] = Math.min(dist[i], 1 + Math.min(x < w - 1 ? dist[i + 1] : 0, y < h - 1 ? dist[i + w] : 0));
            }
        }
        // Sample a band just inside it; the outermost pixels are anti-aliased.
        const size = Math.max(w, h), from = Math.max(2, size * 0.006), to = Math.max(4, size * 0.016);
        const channels = [[], [], []];
        for (let i = 0; i < dist.length; i++) {
            if (dist[i] < from || dist[i] > to) continue;
            for (let c = 0; c < 3; c++) channels[c].push(data[i * 4 + c]);
        }
        const median = v => v.length ? v.sort((a, b) => a - b)[v.length >> 1] : 60;
        color = `rgb(${channels.map(v => Math.round(median(v) * EDGE_SHADE)).join(",")})`;
        edgeColors.set(img, color);
        return color;
    }

    // An image on a vertical plane through (wx, wy), turned `yaw` radians round
    // the vertical axis (0 faces south, positive turns the face east). Drawn as
    // a grid of small patches, each close enough to flat on screen to be affine.
    // `lean` shifts the picture sideways per unit of height.
    function uprightPlane(art, src, wx, wy, h0, width, height, face, lean, yaw, fine) {
        const cos = Math.cos(yaw), sin = Math.sin(yaw);
        const cols = fine ? 12 : 6, rows = fine ? 8 : 5;
        const pts = [];
        for (let r = 0; r <= rows; r++) {
            const h = h0 + height * (1 - r / rows);
            for (let c = 0; c <= cols; c++) {
                const t = (c / cols - 0.5) * width * face + lean * (h - h0);
                pts.push(toScreen(wx + t * cos, wy - t * sin, h));
            }
        }
        for (let r = 0; r < rows; r++) {
            for (let c = 0; c < cols; c++) {
                const p = pts[r * (cols + 1) + c], q = pts[r * (cols + 1) + c + 1];
                const d = pts[(r + 1) * (cols + 1) + c], e = pts[(r + 1) * (cols + 1) + c + 1];
                const ax = (q[0] - p[0] + e[0] - d[0]) / 2, ay = (q[1] - p[1] + e[1] - d[1]) / 2;
                const bx = (d[0] - p[0] + e[0] - q[0]) / 2, by = (d[1] - p[1] + e[1] - q[1]) / 2;
                const ox = (p[0] + q[0] + d[0] + e[0]) / 4 - (ax + bx) / 2;
                const oy = (p[1] + q[1] + d[1] + e[1]) / 4 - (ay + by) / 2;
                // A hair of overlap, so no seams show between patches.
                const padX = 0.35 / (Math.hypot(ax, ay) || 1), padY = 0.35 / (Math.hypot(bx, by) || 1);
                g.save();
                g.transform(ax, ay, bx, by, ox, oy);
                g.drawImage(art, src.x + c * src.w / cols, src.y + r * src.h / rows, src.w / cols, src.h / rows,
                    -padX, -padY, 1 + 2 * padX, 1 + 2 * padY);
                g.restore();
            }
        }
    }

    // An image lying parallel to the floor at height h.
    function levelPlane(art, cx, cy, size, h, maxRows = 48) {
        const x0 = cx - size / 2, y0 = cy - size / 2;
        const span = toScreen(cx, y0 + size, h)[1] - toScreen(cx, y0, h)[1];
        const rows = Math.max(8, Math.min(maxRows, Math.round(span / 2.5)));
        for (let i = 0; i < rows; i++) {
            const va = y0 + i * size / rows, vb = y0 + (i + 1) * size / rows;
            const [mx, , k] = toScreen(cx, (va + vb) / 2, h);
            const ya = toScreen(cx, va, h)[1], yb = toScreen(cx, vb, h)[1];
            g.drawImage(art, 0, i * art.height / rows, art.width, art.height / rows,
                mx - size * k / 2, ya - 0.3, size * k, yb - ya + 0.6);
        }
    }

    // The one shadow everything on the board casts. `shape` draws the footprint,
    // with the origin on the floor at (wx, wy).
    function floorShadow(wx, wy, shape) {
        g.save();
        onFloor(wx, wy);
        g.shadowColor = "rgba(0,0,0,.8)";
        g.shadowBlur = 11 * cam.z * DPR;
        g.shadowOffsetX = 5 * cam.z * DPR;
        g.shadowOffsetY = 4 * cam.z * DPR;
        g.fillStyle = "#1c130b";
        shape();
        g.restore();
    }

    // A token lying on the floor: a cardboard slab with the picture on top.
    function drawItem(img, cx, cy, floor) {
        const size = T * 0.42, thick = 15, layers = 8;
        floorShadow(cx, cy, () => g.drawImage(silhouette(img, "#1c130b"), -size / 2, -size / 2, size, size));
        for (let i = 0; i < layers; i++) {
            levelPlane(silhouette(img, edgeColor(img)), cx, cy, size, floor + thick * i / layers, 14);
        }
        levelPlane(img, cx, cy, size, floor + thick);
    }

    // A standee: a cardboard slab, front face and back face `depth` apart,
    // clipped into a round foot.
    function drawStandee(img, wx, wy, height, lift, o) {
        const foot = 7, depth = o.depth || 4;
        const src = img ? opaqueBounds(img) : null;
        const width = src ? height * src.w / src.h : height * 0.6;
        const radius = o.radius || width * 0.42;
        const disc = (h, fill) => {
            g.beginPath();
            for (let i = 0; i < 40; i++) {
                const a = i / 40 * Math.PI * 2;
                const [x, y] = toScreen(wx + Math.cos(a) * radius, wy + Math.sin(a) * radius, h);
                if (i) g.lineTo(x, y); else g.moveTo(x, y);
            }
            g.closePath();
            g.fillStyle = fill;
            g.fill();
        };
        g.save();
        g.globalAlpha = o.alpha ?? 1;
        floorShadow(wx, wy, () => {
            g.globalAlpha *= 1 - Math.min(0.45, lift / 90);   // fainter mid-hop
            g.beginPath();
            g.arc(0, 0, radius, 0, 7);
            g.fill();
        });
        const n = parseInt(o.base.slice(1), 16);
        const side = `rgb(${[n >> 16, n >> 8 & 255, n & 255].map(c => Math.round(c * EDGE_SHADE)).join(",")})`;
        for (let h = 0; h < foot; h += 1.4) disc(lift + h, side);
        disc(lift + foot, o.base);
        if (img) {
            const layers = 8;
            const yaw = o.yaw || 0;
            for (let i = layers; i >= 0; i--) {
                const off = depth / 2 - depth * i / layers;
                uprightPlane(i ? silhouette(img, edgeColor(img)) : img, src,
                    wx + Math.sin(yaw) * off, wy + Math.cos(yaw) * off,
                    lift + foot, width, height, o.face || 1, o.sway || 0, yaw, !i);
            }
        } else {
            const [x, y, k] = toScreen(wx, wy, lift + foot + height * 0.4);
            g.fillStyle = o.base;
            g.beginPath();
            g.arc(x, y, width * 0.4 * k, 0, 7);
            g.fill();
        }
        g.restore();
    }

    function torchSpot(x, y) {
        return [x * T - T * 0.34, -y * T - T * 0.34];
    }
    const FLAME_H = 92;

    function drawTorchPost(wx, wy) {
        const [fx, fy, k] = toScreen(wx, wy);
        const [hx, hy] = toScreen(wx, wy, FLAME_H - 8);
        g.save();
        g.strokeStyle = "#2b1b0d";
        g.lineCap = "round";
        g.lineWidth = 6 * k;
        g.beginPath();
        g.moveTo(fx, fy);
        g.lineTo(hx, hy);
        g.stroke();
        g.fillStyle = "#171009";
        g.beginPath();
        g.ellipse(hx, hy, 11 * k, 6 * k, 0, 0, 7);
        g.fill();
        g.restore();
    }

    const FACE_OFF = Math.PI / 6;     // 30 degrees
    const monsterYaw = new Map();     // tile key -> current yaw
    const monsterX = tx => tx * T + T * 0.13;

    function easeYaw(current, target, dt) {
        return current + (target - current) * (1 - Math.exp(-dt * 6));
    }

    /* ---------- the table under the board, and the fog on it ---------- */

    let deskTexel = 2.2;   // world px per texture px
    let deskPattern = null;

    // An image at /static/media/textures/desk.(png|webp|jpg) replaces the drawn planks.
    function loadDeskTexture(extensions) {
        if (!extensions.length) return;
        const img = new Image();
        img.onload = () => {
            deskPattern = g.createPattern(img, "repeat");
            deskTexel = 1126 / img.naturalWidth;
            deskView = "";
        };
        img.onerror = () => loadDeskTexture(extensions.slice(1));
        img.src = `${window.KARAK_STATIC_URL}/media/textures/desk.${extensions[0]}?t=${Date.now()}`;
    }

    function makeDeskPattern() {
        const n = 512, planks = 4, c = document.createElement("canvas");
        c.width = c.height = n;
        const x = c.getContext("2d");
        for (let p = 0; p < planks; p++) {
            const top = p * n / planks, tall = n / planks, tone = 24 + Math.random() * 12;
            x.fillStyle = `rgb(${tone * 1.35}, ${tone}, ${tone * 0.72})`;
            x.fillRect(0, top, n, tall);
            // Grain: wavy lines with whole periods, so the texture tiles seamlessly.
            for (let i = 0; i < 46; i++) {
                const y0 = top + Math.random() * tall, amp = 1 + Math.random() * 5;
                const waves = 1 + Math.floor(Math.random() * 3), phase = Math.random() * 7;
                x.strokeStyle = Math.random() < 0.65
                    ? `rgba(0,0,0,${0.12 + Math.random() * 0.3})`
                    : `rgba(190,140,90,${0.03 + Math.random() * 0.08})`;
                x.lineWidth = 0.6 + Math.random() * 1.8;
                x.beginPath();
                for (let px = 0; px <= n; px += 8) {
                    const y = y0 + Math.sin(px / n * Math.PI * 2 * waves + phase) * amp;
                    if (px) x.lineTo(px, y); else x.moveTo(px, y);
                }
                x.stroke();
            }
            x.fillStyle = "rgba(0,0,0,.75)";
            x.fillRect(0, top, n, 3);
            x.fillRect((p * 197 + 60) % n, top, 3, tall);
        }
        return g.createPattern(c, "repeat");
    }

    // The table only changes when the camera does, so it is projected once and reused.
    const deskImage = document.createElement("canvas");
    let deskView = "";

    function drawDesk() {
        const view = [cam.x.toFixed(1), cam.y.toFixed(1), cam.z.toFixed(3), tilt, W, H, DPR].join();
        if (view !== deskView) {
            deskView = view;
            deskImage.width = Math.max(1, (W + 24) * DPR);
            deskImage.height = Math.max(1, (H + 24) * DPR);
            const x = deskImage.getContext("2d");
            x.setTransform(DPR, 0, 0, DPR, 12 * DPR, 12 * DPR);
            projectDesk(x);
        }
        g.drawImage(deskImage, -12, -12, W + 24, H + 24);
    }

    // Drawn a few screen rows at a time, each with the scale of its distance.
    function projectDesk(ctx) {
        if (!deskPattern) {
            deskPattern = makeDeskPattern();
            loadDeskTexture(["png", "webp", "jpg"]);
        }
        const h = -SLAB, sin = Math.sin(tilt), cos = Math.cos(tilt), f = cam.z * CAM_DIST;
        const floorAt = sy => {
            const y = sy - H / 2, den = f * cos + y * sin;
            return den < f * 0.04 ? null : (y * (CAM_DIST - h * cos) + f * h * sin) / den;
        };
        const step = 3, S = deskTexel;
        for (let y0 = -12; y0 < H + 12; y0 += step) {
            const v0 = floorAt(y0), v1 = floorAt(y0 + step);
            if (v0 === null || v1 === null) continue;
            const k = f / (CAM_DIST - (v0 + v1) / 2 * sin - h * cos);
            const dy = S * step / (v1 - v0);
            deskPattern.setTransform(new DOMMatrix([
                k * S, 0, 0, dy, W / 2 - cam.x * k, y0 - dy * (v0 + cam.y) / S,
            ]));
            ctx.fillStyle = deskPattern;
            ctx.fillRect(-12, y0, W + 24, step + 0.6);
        }
    }

    const puff = document.createElement("canvas");
    puff.width = puff.height = 128;
    {
        const x = puff.getContext("2d"), gr = x.createRadialGradient(64, 64, 0, 64, 64, 64);
        gr.addColorStop(0, "rgba(190,175,160,1)");
        gr.addColorStop(0.45, "rgba(190,175,160,.42)");
        gr.addColorStop(1, "rgba(190,175,160,0)");
        x.fillStyle = gr;
        x.fillRect(0, 0, 128, 128);
    }
    const fog = [];
    // Fog has no detail, so it is composed small and scaled up in one draw.
    const FOG_RES = 0.2;
    const fogLayer = document.createElement("canvas");
    const fg = fogLayer.getContext("2d");

    function newPuff(age) {
        return {
            x: cam.x + between(-900, 900), y: cam.y + between(-850, 420),
            r: between(150, 330), rise: between(14, 32), drift: between(-18, 18),
            phase: between(0, 7), life: between(9, 17), age,
        };
    }

    function drawFog(dt) {
        while (fog.length < 30) fog.push(newPuff(between(0, 9)));
        const fw = Math.max(1, Math.round(W * FOG_RES)), fh = Math.max(1, Math.round(H * FOG_RES));
        if (fogLayer.width !== fw || fogLayer.height !== fh) {
            fogLayer.width = fw;
            fogLayer.height = fh;
        }
        fg.setTransform(1, 0, 0, 1, 0, 0);
        fg.clearRect(0, 0, fw, fh);
        fg.globalCompositeOperation = "lighter";
        fg.setTransform(FOG_RES, 0, 0, FOG_RES, 0, 0);
        for (let i = 0; i < fog.length; i++) {
            let p = fog[i];
            p.age += dt;
            if (p.age > p.life) p = fog[i] = newPuff(0);
            const t = p.age / p.life;
            const [x, y, k] = toScreen(p.x + p.drift * p.age + Math.sin(time * 0.35 + p.phase) * 40,
                p.y, -SLAB + p.rise * p.age);
            const r = p.r * (0.75 + 0.6 * t) * k;
            if (x + r < 0 || x - r > W || y + r < 0 || y - r > H) continue;
            fg.globalAlpha = Math.sin(t * Math.PI) * 0.075;
            fg.drawImage(puff, x - r, y - r * 0.62, r * 2, r * 1.24);
        }
        g.drawImage(fogLayer, 0, 0, W, H);
    }

    function drawBoardScene(all, dt) {
        const heroes = placedHeroes();
        for (const e of heroes) {
            const tile = all[`${e.w.x},${e.w.y}`];
            const facing = tile?.entity_id && tile.entity_can_combat
                && tile.collapse_state !== "collapsed" && e.w.p > 0.6;
            const target = facing ? (e.x < monsterX(e.w.x) ? FACE_OFF : -FACE_OFF) : 0;
            e.w.yaw = easeYaw(e.w.yaw || 0, target, dt);
        }
        // Far to near; within a row from the outside in, so slab sides are
        // covered by their neighbours.
        const keys = Object.keys(all).map(key => {
            const [x, y] = key.split(",").map(Number);
            return {key, x, y};
        }).filter(t => (-t.y * T - cam.y) * Math.sin(tilt) < CAM_DIST * 0.8);
        keys.sort((a, b) => (b.y - a.y) || (Math.abs(b.x * T - cam.x) - Math.abs(a.x * T - cam.x)));
        for (const t of keys) drawSlab(t.key, all[t.key]);

        // Everything that stands up, back to front.
        const standing = [];
        for (const t of keys) {
            const tile = all[t.key];
            if (tile.collapse_state === "collapsed") continue;
            if (tile.tile_type !== "corridor" && Object.values(tile.doors || {}).filter(Boolean).length >= 3) {
                const [wx, wy] = torchSpot(t.x, t.y);
                standing.push({y: wy, draw: () => drawTorchPost(wx, wy)});
            }
            if (tile.entity_id && tile.entity_can_combat) {
                const img = entityImage(tile.entity_id);
                const wx = monsterX(t.x), wy = -t.y * T - T * 0.02;
                // Turn towards the active hero if they are here, else towards whoever is.
                const here = heroes.filter(e => e.w.x === t.x && e.w.y === t.y && e.w.p > 0.6);
                const foe = here.find(e => e.active) || here[0];
                const target = foe ? (foe.x < wx ? -FACE_OFF : FACE_OFF) : 0;
                const yaw = easeYaw(monsterYaw.get(t.key) || 0, target, dt);
                monsterYaw.set(t.key, yaw);
                const alpha = ease(knownTiles?.get(t.key) ?? 1);
                standing.push({y: wy, draw: () => img && drawStandee(img, wx, wy, 122, 0, {base: "#1d2025", alpha, depth: 11, radius: 30, yaw})});
            }
        }
        for (const e of heroes) {
            const walking = e.w.p < 1;
            standing.push({y: e.y, draw: () => drawStandee(figurine(e.p), e.x, e.y, (e.active ? 158 : 130) * e.scale,
                walking ? Math.abs(Math.sin(e.w.p * Math.PI * 3)) * 30 : 0, {
                    base: getPlayerTokenColor(e.p.player_id, e.idx),
                    depth: 9 * e.scale,
                    radius: 30,
                    face: e.w.face,
                    yaw: e.w.yaw,
                    sway: walking ? Math.sin(e.w.p * Math.PI * 6) * 0.07 : Math.sin(time * 1.6 + e.idx) * 0.008,
                })});
        }
        standing.sort((a, b) => a.y - b.y);
        for (const item of standing) item.draw();
    }

    function drawMap(dt) {
        const active = walkers.get(activeId);
        let tx = 0, ty = 0;
        if (active) [tx, ty] = walkerWorldPos(active);
        if (!cam.placed && active) {
            cam.x = tx; cam.y = ty; cam.placed = true;
        }
        const follow = Math.min(1, dt * 4);
        let fx = tx, fy = ty, sway = 30;
        if (pendingKey) {
            const [px, py] = pendingKey.split(",").map(Number);
            [fx, fy, sway] = [px * T, -py * T, 0];   // hold still, the controls are on it
        }
        cam.x += (fx + cam.ox + cam.mx * sway - cam.x) * follow;
        cam.y += (fy + cam.oy + cam.my * sway - cam.y) * follow;

        g.setTransform(DPR, 0, 0, DPR, 0, 0);
        g.fillStyle = "#030205";
        g.fillRect(0, 0, W, H);

        const sx = (Math.random() - 0.5) * shake, sy = (Math.random() - 0.5) * shake;
        const all = tiles();
        const pending = latestMap?.turn?.mode === "pending_tile" ? getPendingDiscoveryTarget() : null;
        pendingKey = pending ? `${pending.x},${pending.y}` : null;
        g.save();
        if (board) {
            g.translate(sx, sy);
            drawDesk();
            drawBoardScene(all, dt);
        } else {
            g.translate(W / 2 + sx, H / 2 + sy);
            g.scale(cam.z, cam.z);
            g.translate(-cam.x, -cam.y);
            for (const key in all) drawTile(key, all[key]);
            drawRats(dt);
            for (const key in all) drawTileContent(key, all[key]);
            drawFigures();
        }
        g.restore();

        // Darkness, with light cut out of it.
        const flicker = 1 + Math.sin(time * 9) * 0.025 + Math.sin(time * 23.7) * 0.02 + Math.sin(time * 3.1) * 0.03;
        dg.globalCompositeOperation = "source-over";
        dg.clearRect(0, 0, W, H);
        dg.fillStyle = "rgba(3,2,7,.975)";
        dg.fillRect(0, 0, W, H);
        dg.globalCompositeOperation = "destination-out";
        // Just enough ambient light to make out the table.
        if (board) hole(W / 2, H * 0.55, Math.max(W, H) * 0.95, 0.46);
        const torches = [];
        for (const key in all) {
            const tile = all[key];
            if (tile.collapse_state === "collapsed") continue;
            const [x, y] = key.split(",").map(Number);
            const k = knownTiles?.get(key) ?? 1;
            const [px, py, ps] = toScreen(x * T, -y * T);
            const r = T * 1.1 * ps;
            if (px < -r || py < -r || px > W + r || py > H + r) continue;
            hole(px, py, T * 0.95 * ps * k, 0.34, squash());
            const exits = Object.values(tile.doors || {}).filter(Boolean).length;
            if (tile.tile_type !== "corridor" && exits >= 3) {
                const f = 1 + Math.sin(time * 7 + x * 5) * 0.06 + Math.sin(time * 17 + y * 3) * 0.04;
                const [wx, wy] = torchSpot(x, y);
                const [gx, gy, gs] = toScreen(wx, wy);
                const [lx, ly] = board ? toScreen(wx, wy, FLAME_H) : [gx, gy];
                hole(gx, gy, T * 1.05 * gs * f * k, 0.78, squash());
                if (board) hole(lx, ly, T * 0.5 * gs * f * k, 0.9);
                torches.push({lx, ly, s: gs, f: f * k, wx, wy});
            }
        }
        let hx = W / 2, hy = H / 2, hs = cam.z;
        if (active) {
            [hx, hy, hs] = toScreen(tx, ty);
            hole(hx + sx, hy + sy, T * 1.75 * hs * flicker, 1, board ? 0.85 : 1);
        }
        g.drawImage(dark, 0, 0, W, H);

        g.globalCompositeOperation = "lighter";
        if (active) {
            glow(g, hx, hy, T * 1.5 * hs * flicker, 0.13, squash());
            if (Math.random() < dt * 8) parts.push(ember(tx, ty));
        }
        for (const t of torches) {
            glow(g, t.lx, t.ly, T * 0.8 * t.s * t.f, 0.19);
            g.fillStyle = "rgba(255,190,90,.9)";
            g.beginPath();
            g.ellipse(t.lx, t.ly - 3 * t.s, 5 * t.s, 11 * t.s * t.f, Math.sin(time * 6 + t.wx) * 0.2, 0, 7);
            g.fill();
            if (Math.random() < dt * 5) parts.push(ember(t.wx, t.wy, board ? FLAME_H : 0));
        }
        for (const p of parts) {
            // Embers rise: on the board that is height, not distance.
            const [x, y, k] = board && p.y0 !== undefined
                ? toScreen(p.x, p.y0, p.h0 + p.y0 - p.y) : toScreen(p.x, p.y);
            g.fillStyle = `rgba(${p.c},${Math.min(1, p.life) * 0.7})`;
            g.beginPath();
            g.arc(x, y, p.r * k, 0, 7);
            g.fill();
        }
        if (board) drawFog(dt);
        drawEyes(dt);
        for (const d of dust) {
            const x = (((d.x + time * 0.006 * d.z - cam.x * 0.00012 * d.z) % 1) + 1) % 1 * W;
            const y = (((d.y - time * 0.004 * d.z + Math.sin(time * 0.3 + d.p) * 0.01 - cam.y * 0.00012 * d.z) % 1) + 1) % 1 * H;
            g.fillStyle = `rgba(255,205,140,${(0.06 + 0.08 * Math.sin(time + d.p * 3) ** 2) * d.z})`;
            g.beginPath();
            g.arc(x, y, 1.6 * d.z, 0, 7);
            g.fill();
        }
        g.globalCompositeOperation = "source-over";

        drawBats(dt);
        drawExits();

        const vg = g.createRadialGradient(W / 2, H / 2, Math.min(W, H) * 0.35, W / 2, H / 2, Math.max(W, H) * 0.75);
        vg.addColorStop(0, "rgba(0,0,0,0)");
        vg.addColorStop(1, "rgba(0,0,0,.75)");
        g.fillStyle = vg;
        g.fillRect(0, 0, W, H);

        drawTileControls();
        drawGroundTarget();
    }

    function ember(x, y, h = 0) {
        return {
            x, y, y0: y, h0: h, vx: (Math.random() - 0.5) * 40, vy: -40 - Math.random() * 75,
            life: 0.6 + Math.random(), c: "255,155,55", r: 1.5 + Math.random() * 2,
        };
    }

    function drawEyes(dt) {
        eyeTimer -= dt;
        if (eyeTimer < 0) {
            // Only in the dark: squares next to the discovered dungeon, with no tile yet.
            const all = tiles(), spots = new Set();
            for (const key in all) {
                const [x, y] = key.split(",").map(Number);
                for (const [dx, dy] of Object.values(DIRS)) {
                    const k = `${x + dx},${y + dy}`;
                    if (!(k in all)) spots.add(k);
                }
            }
            const list = [...spots];
            if (list.length) {
                const [x, y] = list[Math.floor(Math.random() * list.length)].split(",").map(Number);
                eyes = {x: x * T + (Math.random() - 0.5) * 90, y: -y * T + (Math.random() - 0.5) * 90, t: 0};
            }
            eyeTimer = 3.5 + Math.random() * 4;
        }
        if (!eyes) return;
        eyes.t += dt;
        const blink = eyes.t > 1.3 && eyes.t < 1.45 ? 0 : 1;
        const a = Math.sin(Math.min(eyes.t / 2.6, 1) * Math.PI) * blink;
        const [x, y, k] = toScreen(eyes.x, eyes.y, board ? 45 : 0);
        g.save();
        g.fillStyle = `rgba(255,55,20,${a})`;
        g.shadowColor = "#f20";
        g.shadowBlur = 16;
        for (const s of [-1, 1]) {
            g.beginPath();
            g.ellipse(x + s * 14 * k, y, 6 * k, 3.2 * k, s * 0.25, 0, 7);
            g.fill();
        }
        g.restore();
        if (eyes.t > 2.6) eyes = null;
    }

    /* ---------- bats and rats ---------- */

    // Seconds between appearances: [shortest, longest].
    const BAT_EVERY = [9, 24];
    const RAT_EVERY = [5, 15];
    let bats = [], rats = [], batTimer = 4, ratTimer = 2;
    const between = (a, b) => a + Math.random() * (b - a);

    function spawnBats() {
        const dir = Math.random() < 0.5 ? 1 : -1;
        const y = between(0.08, 0.65) * H, drift = between(-0.25, 0.25) * H;
        const count = Math.random() < 0.6 ? 1 + Math.floor(Math.random() * 2) : 4 + Math.floor(Math.random() * 4);
        for (let i = 0; i < count; i++) {
            bats.push({
                t: -i * between(0.08, 0.3), dur: between(2.4, 3.8), dir,
                y: y + between(-70, 70), drift: drift + between(-50, 50),
                size: between(13, 27), phase: between(0, 7), flap: between(17, 25),
            });
        }
        tone(3400, 0.09, 0.025, "square", 1.5);
        window.setTimeout(() => tone(4100, 0.07, 0.018, "square", 0.7), 160);
    }

    function drawBats(dt) {
        batTimer -= dt;
        if (batTimer < 0) {
            spawnBats();
            batTimer = between(...BAT_EVERY);
        }
        bats = bats.filter(b => (b.t += dt) < b.dur);
        for (const b of bats) {
            if (b.t < 0) continue;
            const u = b.t / b.dur, margin = 90;
            const x = b.dir > 0 ? -margin + u * (W + 2 * margin) : W + margin - u * (W + 2 * margin);
            const y = b.y + b.drift * u + Math.sin(u * 11 + b.phase) * 34;
            const up = Math.sin(time * b.flap + b.phase), s = b.size;
            g.save();
            g.translate(x, y);
            g.rotate(Math.cos(u * 11 + b.phase) * 0.22 * b.dir);
            g.fillStyle = "rgba(9,6,8,.96)";
            g.strokeStyle = "rgba(255,150,60,.38)";
            g.lineWidth = 1.2;
            for (const side of [-1, 1]) {
                const tipX = side * s * (2.2 - Math.abs(up) * 0.5), tipY = -up * s * 1.15;
                g.beginPath();
                g.moveTo(0, -s * 0.15);
                g.quadraticCurveTo(side * s * 1.1, tipY * 0.7 - s * 0.75, tipX, tipY);
                g.quadraticCurveTo(side * s * 1.55, tipY * 0.55 + s * 0.15, side * s * 1.3, tipY * 0.45 + s * 0.5);
                g.quadraticCurveTo(side * s * 0.95, tipY * 0.3 + s * 0.12, side * s * 0.68, tipY * 0.22 + s * 0.55);
                g.quadraticCurveTo(side * s * 0.38, s * 0.15, 0, s * 0.38);
                g.closePath();
                g.fill();
                g.stroke();
            }
            g.beginPath();
            g.ellipse(0, s * 0.08, s * 0.26, s * 0.5, 0, 0, 7);
            g.fill();
            for (const side of [-1, 1]) {
                g.beginPath();
                g.moveTo(side * s * 0.05, -s * 0.3);
                g.lineTo(side * s * 0.24, -s * 0.72);
                g.lineTo(side * s * 0.27, -s * 0.22);
                g.fill();
            }
            g.restore();
        }
    }

    function spawnRats() {
        // A tile near the hero, so there is a fair chance of seeing it.
        const hero = activePlayer()?.position;
        if (!hero) return;
        const near = Object.entries(tiles()).filter(([key, tile]) => {
            const [x, y] = key.split(",").map(Number);
            return key !== pendingKey && tile.collapse_state !== "collapsed"
                && Math.abs(x - hero.x) + Math.abs(y - hero.y) <= 2;
        });
        if (!near.length) return;
        const [key, tile] = near[Math.floor(Math.random() * near.length)];
        const doors = Object.keys(DIRS).filter(d => tile.doors?.[d]);
        if (doors.length < 2) return;
        // In through one doorway, out through another.
        const from = doors.splice(Math.floor(Math.random() * doors.length), 1)[0];
        const to = doors[Math.floor(Math.random() * doors.length)];
        const [x, y] = key.split(",").map(Number);
        const edge = d => [x * T + DIRS[d][0] * T * 0.5, -y * T - DIRS[d][1] * T * 0.5];
        const count = Math.random() < 0.7 ? 1 : 2 + Math.floor(Math.random() * 2);
        for (let i = 0; i < count; i++) {
            rats.push({
                t: -i * between(0.25, 0.6), dur: between(2.3, 3.6),
                a: edge(from), b: edge(to),
                c: [x * T + between(-25, 25), -y * T + between(-25, 25)],
                size: between(0.85, 1.2), pause: i === 0 && Math.random() < 0.6,
            });
        }
        tone(2600, 0.08, 0.03, "triangle", 1.6);
    }

    function drawRats(dt) {
        ratTimer -= dt;
        if (ratTimer < 0) {
            spawnRats();
            ratTimer = between(...RAT_EVERY);
        }
        rats = rats.filter(r => (r.t += dt) < r.dur);
        for (const r of rats) {
            if (r.t < 0) continue;
            let u = r.t / r.dur, running = true;
            if (r.pause) {
                // Run to the middle, stop to sniff, bolt.
                if (u < 0.38) u = ease(u / 0.38) * 0.5;
                else if (u < 0.66) { u = 0.5; running = false; }
                else u = 0.5 + ease((u - 0.66) / 0.34) * 0.5;
            }
            const q = 1 - u;
            const x = q * q * r.a[0] + 2 * q * u * r.c[0] + u * u * r.b[0];
            const y = q * q * r.a[1] + 2 * q * u * r.c[1] + u * u * r.b[1];
            const angle = Math.atan2(
                q * (r.c[1] - r.a[1]) + u * (r.b[1] - r.c[1]),
                q * (r.c[0] - r.a[0]) + u * (r.b[0] - r.c[0]));
            const wag = running ? Math.sin(r.t * 22) : Math.sin(r.t * 4) * 0.5;
            g.save();
            g.globalAlpha = Math.min(1, u * 9, (1 - u) * 9);
            onFloor(x, y);
            g.rotate(angle + (running ? wag * 0.06 : 0));
            g.scale(r.size, r.size);
            g.fillStyle = "rgba(0,0,0,.35)";
            g.beginPath();
            g.ellipse(0, 3, 24, 10, 0, 0, 7);
            g.fill();
            g.strokeStyle = "#6d4f48";
            g.lineWidth = 2.6;
            g.lineCap = "round";
            g.beginPath();
            g.moveTo(-17, 0);
            g.bezierCurveTo(-30, wag * 12, -42, -wag * 14, -56, wag * 9);
            g.stroke();
            g.fillStyle = "#171210";
            for (const [fx, fy, k] of [[9, -9, 1], [9, 9, -1], [-10, -10, -1], [-10, 10, 1]]) {
                g.beginPath();
                g.ellipse(fx + (running ? wag * k * 4 : 0), fy, 4.5, 2.4, 0, 0, 7);
                g.fill();
            }
            g.fillStyle = "#2d2521";
            g.beginPath();
            g.ellipse(-2, 0, 19, 9.5, 0, 0, 7);
            g.fill();
            const sniff = running ? 0 : Math.sin(r.t * 14) * 1.3;
            g.beginPath();
            g.moveTo(11, -7);
            g.quadraticCurveTo(26, -6, 31 + sniff, 0);
            g.quadraticCurveTo(26, 6, 11, 7);
            g.fill();
            g.fillStyle = "#7b5a53";
            for (const side of [-1, 1]) {
                g.beginPath();
                g.arc(14, side * 8, 4, 0, 7);
                g.fill();
            }
            g.fillStyle = "#ff4a2a";
            g.shadowColor = "#f20";
            g.shadowBlur = 6;
            for (const side of [-1, 1]) {
                g.beginPath();
                g.arc(22, side * 3.6, 1.7, 0, 7);
                g.fill();
            }
            g.restore();
        }
    }

    function drawExits() {
        for (const exit of openExits()) {
            const cx = exit.x * T, cy = -exit.y * T, d = T * 0.46;
            const [x, y, k] = toScreen(cx, cy);
            g.strokeStyle = `rgba(255,185,100,${(exit.known ? 0.2 : 0.34) + Math.sin(time * 2.5) * 0.09})`;
            g.lineWidth = 1.5;
            g.setLineDash(exit.known ? [] : [7, 9]);
            g.lineDashOffset = -time * 12;
            if (board) {
                quad([[cx - d, cy - d, 0], [cx + d, cy - d, 0], [cx + d, cy + d, 0], [cx - d, cy + d, 0]]);
            } else {
                g.beginPath();
                g.roundRect(x - d * k, y - d * k, d * 2 * k, d * 2 * k, 12);
            }
            g.stroke();
            if (!exit.known) {
                g.fillStyle = `rgba(230,180,110,${0.55 + Math.sin(time * 2.5) * 0.22})`;
                g.font = `${34 * k}px Georgia, serif`;
                g.textAlign = "center";
                g.textBaseline = "middle";
                g.fillText("?", x, y);
            }
        }
        g.setLineDash([]);
    }

    /* ---------- fights ---------- */

    let fightAnim = null;     // {t, dice: {role: {sig, t}}}
    let lastFight = null;     // last fight object seen, kept to stage the outcome
    let result = null;        // {fight, outcome, t}
    let resolvedByUs = null;

    function sidesOf(fight) {
        const a = fight.initiator_side, b = fight.challenged_side;
        // Against a monster the player is the challenged side; keep the player on the left.
        return fight.context?.fight_kind === "entity" ? [b, a] : [a, b];
    }

    function sideImage(side) {
        const ref = side?.participant;
        if (!ref) return null;
        if (ref.participant_kind === "entity") return monsterFightImage(ref.entity_id);
        return fightImage(players().find(p => Number(p.player_id) === Number(ref.player_id)));
    }

    function die(ctx, x, y, size, value, rot) {
        const P = {
            1: [[0, 0]], 2: [[-1, -1], [1, 1]], 3: [[-1, -1], [0, 0], [1, 1]],
            4: [[-1, -1], [1, -1], [-1, 1], [1, 1]], 5: [[-1, -1], [1, -1], [0, 0], [-1, 1], [1, 1]],
            6: [[-1, -1], [1, -1], [-1, 0], [1, 0], [-1, 1], [1, 1]],
        };
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(rot);
        ctx.fillStyle = "#e9dcc0";
        ctx.strokeStyle = "#3b2a1a";
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.roundRect(-size / 2, -size / 2, size, size, size * 0.18);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = "#3b2a1a";
        for (const [a, b] of P[value] || []) {
            ctx.beginPath();
            ctx.arc(a * size * 0.27, b * size * 0.27, size * 0.085, 0, 7);
            ctx.fill();
        }
        ctx.restore();
    }

    function drawCombatant(ctx, side, x, floor, height, k, fade, lunge, dir) {
        const img = sideImage(side);
        const isMonster = side?.participant?.participant_kind === "entity";
        ctx.fillStyle = `rgba(0,0,0,${0.6 * fade})`;
        ctx.beginPath();
        ctx.ellipse(x + lunge * dir, floor, height * 0.34, height * 0.06, 0, 0, 7);
        ctx.fill();
        if (!img) return;
        ctx.save();
        ctx.globalAlpha = fade;
        ctx.translate(x + lunge * dir - (1 - k) * 260 * dir, floor - (1 - fade) * 50);
        const breathe = 1 + Math.sin(time * 2.4 + dir) * 0.02;
        ctx.scale(breathe, breathe);
        if (isMonster) {
            ctx.shadowColor = "rgba(255,30,10,.85)";
            ctx.shadowBlur = 45;
        }
        // Wide poses (long weapons, companions) are scaled down to stay on their side.
        const fit = Math.min(height / img.height, height * 1.2 / img.width);
        const h = img.height * fit, w = img.width * fit;
        ctx.drawImage(img, -w / 2, -h, w, h);
        ctx.restore();
    }

    function drawStage(fight, dt) {
        const w = stage.clientWidth, h = stage.clientHeight;
        if (!w || !h) return;
        if (stage.width !== Math.round(w * DPR)) stage.width = Math.round(w * DPR);
        if (stage.height !== Math.round(h * DPR)) stage.height = Math.round(h * DPR);
        if (!fightAnim) {
            fightAnim = {t: 0, dice: {}};
            tone(55, 1.6, 0.3, "sawtooth", 0.7);
        }
        fightAnim.t += dt;
        const k = ease(clamp01(fightAnim.t / 0.9));
        const u = Math.min(w / 1100, h / 380);

        sg.setTransform(DPR, 0, 0, DPR, 0, 0);
        sg.fillStyle = "#060306";
        sg.fillRect(0, 0, w, h);
        sg.save();
        sg.translate(w / 2, h / 2);
        sg.scale(u, u);
        sg.globalCompositeOperation = "lighter";
        const fl = 1 + Math.sin(time * 8) * 0.05 + Math.sin(time * 19) * 0.03;
        glow(sg, -470, -160, 380 * fl, 0.24);
        glow(sg, 470, -160, 380 * fl, 0.24);
        sg.globalCompositeOperation = "source-over";

        const [left, right] = sidesOf(fight);
        drawCombatant(sg, left, -385, 145, 275, k, 1, 0, 1);
        drawCombatant(sg, right, 385, 145, 275, k, 1, 0, -1);

        sg.textAlign = "center";
        sg.textBaseline = "alphabetic";
        sg.fillStyle = "#d9c29a";
        sg.font = "28px Georgia, serif";
        sg.fillText(left?.participant?.display_name || "", -385, 182);
        sg.fillText(right?.participant?.display_name || "", 385, 182);

        sg.font = "bold 84px Georgia, serif";
        const totals = `${left?.total ?? 0}  :  ${right?.total ?? 0}`;
        sg.fillText(totals, 0, -55);

        const rollers = [left, right].filter(s => s?.participant?.participant_kind === "player");
        rollers.forEach((side, i) => {
            const d = side.dice_state;
            const cx = rollers.length === 1 ? 0 : (i ? 115 : -115);
            if (!d || !d.has_been_tossed) {
                sg.save();
                sg.globalAlpha = 0.3 + Math.sin(time * 3) * 0.12;
                die(sg, cx - 40, 55, 64, 0, -0.12);
                die(sg, cx + 40, 55, 64, 0, 0.15);
                sg.restore();
                return;
            }
            const role = side.participant.role;
            const sig = `${d.die_1}|${d.die_2}|${(d.reroll_history || []).length}`;
            let st = fightAnim.dice[role];
            if (!st || st.sig !== sig) {
                st = fightAnim.dice[role] = {sig, t: 0, landed: false};
            }
            st.t += dt;
            const p = clamp01(st.t / DICE_SEC);
            let a = d.die_1, b = d.die_2;
            if (p < 0.85) {
                a = 1 + Math.floor(st.t * 13) % 6;
                b = 1 + Math.floor(st.t * 17 + 3) % 6;
            } else if (!st.landed) {
                st.landed = true;
                tone(240, 0.3, 0.18, "triangle", 0.6);
            }
            const rot = Math.pow(1 - p, 2) * 14, hop = Math.abs(Math.sin(p * Math.PI * 3)) * 95 * (1 - p);
            die(sg, cx - 42, 55 - hop, 70, a, rot - 0.12);
            die(sg, cx + 42, 55 - hop * 0.8, 70, b, -rot * 1.2 + 0.15);
        });
        sg.restore();
    }

    function outcomeLabel(fight, outcome) {
        if (fight.context?.fight_kind === "entity") {
            if (outcome === "challenged_win") return {text: "VICTORY", good: true};
            if (outcome === "initiator_win") return {text: "WOUNDED", good: false};
            return {text: "A STANDOFF", good: false};
        }
        if (outcome === "draw") return {text: "A STANDOFF", good: false};
        const winner = outcome === "initiator_win" ? fight.initiator_side : fight.challenged_side;
        return {text: `${winner?.participant?.display_name || "Winner"} PREVAILS`, good: true};
    }

    function showResult(fight, outcome) {
        if (!enabled || !fight || !outcome) return;
        result = {fight, outcome, t: 0};
        const good = outcomeLabel(fight, outcome).good;
        tone(good ? 330 : 80, 0.9, 0.25, good ? "triangle" : "sawtooth", good ? 2 : 0.5);
    }

    function drawResult(dt) {
        result.t += dt;
        const w = window.innerWidth, h = window.innerHeight;
        resultLayer.style.display = "block";
        if (resultLayer.width !== Math.round(w * DPR)) resultLayer.width = Math.round(w * DPR);
        if (resultLayer.height !== Math.round(h * DPR)) resultLayer.height = Math.round(h * DPR);
        const t = result.t;
        const alpha = clamp01(t / 0.3) * clamp01((RESULT_SEC - t) / 0.6);
        const u = Math.min(w / 1200, h / 750);
        const [left, right] = sidesOf(result.fight);
        const o = result.outcome;
        const winner = o === "draw" ? null
            : (o === "initiator_win" ? result.fight.initiator_side : result.fight.challenged_side);
        const leftWins = winner === left, rightWins = winner === right;
        const lunge = t < 0.9 ? Math.sin(clamp01((t - 0.2) / 0.7) * Math.PI) * 190 : 0;
        const dying = clamp01((t - 0.7) / 1.5);
        const isEntity = result.fight.context?.fight_kind === "entity";

        rg.setTransform(DPR, 0, 0, DPR, 0, 0);
        rg.clearRect(0, 0, w, h);
        rg.globalAlpha = alpha;
        rg.fillStyle = "rgba(2,1,4,.88)";
        rg.fillRect(0, 0, w, h);
        rg.save();
        rg.translate(w / 2, h / 2);
        rg.scale(u, u);
        const leftFade = alpha;
        const rightFade = alpha * (isEntity && leftWins ? 1 - dying : 1);
        drawCombatant(rg, left, -340, 235, 470, 1, leftFade, leftWins ? lunge : 0, 1);
        drawCombatant(rg, right, 340, 235, 440, 1, rightFade, rightWins ? lunge : 0, -1);
        if (isEntity && leftWins && dying > 0 && dying < 1) {
            rg.globalCompositeOperation = "lighter";
            for (let i = 0; i < 45; i++) {
                rg.fillStyle = `rgba(255,${100 + Math.floor(Math.random() * 120)},30,${Math.random() * (1 - dying)})`;
                rg.beginPath();
                rg.arc(340 + (Math.random() - 0.5) * 450, 210 - Math.random() * 460 - dying * 120, 2 + Math.random() * 6, 0, 7);
                rg.fill();
            }
            rg.globalCompositeOperation = "source-over";
        }
        const label = outcomeLabel(result.fight, o);
        rg.globalAlpha = alpha;
        rg.textAlign = "center";
        rg.textBaseline = "alphabetic";
        rg.fillStyle = label.good ? "#ffc25a" : "#ff4a35";
        rg.font = "56px Georgia, serif";
        rg.fillText(label.text, 0, -290);
        rg.font = "bold 96px Georgia, serif";
        rg.fillText(`${left?.total ?? 0}  :  ${right?.total ?? 0}`, 0, -175);
        rg.font = "italic 24px Georgia, serif";
        rg.fillStyle = "rgba(217,194,154,.7)";
        rg.fillText("click to continue", 0, 340);
        rg.restore();
        if (t >= RESULT_SEC) dismissResult();
    }

    function dismissResult() {
        result = null;
        resultLayer.style.display = "none";
    }

    resultLayer.addEventListener("click", dismissResult);

    function syncFight(dt) {
        const fight = latestFight;
        if (fight) {
            lastFight = fight;
            if (result) dismissResult();
            drawStage(fight, dt);
            return;
        }
        if (lastFight) {
            // The server drops a fight as soon as it resolves. If we resolved it,
            // we have the real outcome; otherwise use the last predicted one.
            const predicted = lastFight.prediction?.is_resolvable ? lastFight.prediction.predicted_outcome : null;
            if (resolvedByUs) showResult(resolvedByUs.fight, resolvedByUs.outcome);
            else showResult(lastFight, predicted);
            lastFight = null;
            fightAnim = null;
        }
        resolvedByUs = null;
    }

    // Observe the resolve response; the request and response pass through untouched.
    const innerFetch = window.karakFetch;
    if (typeof innerFetch === "function") {
        window.karakFetch = async function (input, init) {
            const response = await innerFetch(input, init);
            if (enabled && response.ok && /\/game\/fight\/resolve$/.test(String(input))) {
                response.clone().json().then(data => {
                    if (!data?.fight || !data.outcome) return;
                    resolvedByUs = {fight: data.fight, outcome: data.outcome};
                    // The state refresh may already have cleared the fight.
                    if (!latestFight && result) showResult(resolvedByUs.fight, resolvedByUs.outcome);
                }).catch(() => {});
            }
            return response;
        };
    }

    /* ---------- controls on a tile waiting to be placed ---------- */

    // Everything here presses the game's own rotate / confirm buttons, so
    // whether it is allowed is still decided in one place.
    const pointer = {x: -1, y: -1};
    let pendingSeen = null, pendingSince = 0, tileActionAt = -1;

    // Which ways the pending tile can usefully be turned. The server accepts a
    // quarter turn only if the door the hero came in by stays open.
    function rotationsFor(tile) {
        const turn = latestMap?.turn || latestPlayers?.turn;
        const entry = turn?.pending_discovery?.required_entry_door;
        const order = ["N", "E", "S", "W"], at = order.indexOf(entry);
        const open = order.map(d => !!tile.doors?.[d]);
        const exits = open.filter(Boolean).length;
        const straight = exits === 2 && open[0] === open[2];
        if (at < 0 || exits === 4 || straight) return {left: false, right: false};
        // Turning right brings the door anticlockwise of the entry round to it, and vice versa.
        return {left: open[(at + 1) % 4], right: open[(at + 3) % 4]};
    }

    // The rotate buttons: two almost-semicircular bands around the tile's centre.
    // Their size is in screen pixels, whatever the zoom; on the board they lie in the tilt.
    const ARC = {radius: 60, width: 25, span: Math.PI * 0.15};

    function tileControls() {
        if (!pendingKey || !tiles()[pendingKey]) return null;
        const [tx, ty] = pendingKey.split(",").map(Number);
        const cx = tx * T, cy = -ty * T;
        const can = rotationsFor(tiles()[pendingKey]);
        const [x, y] = toScreen(cx, cy);
        const arrow = (side, buttonId) => ({
            side, buttonId, x, y,
            enabled: !document.getElementById(buttonId)?.disabled,
        });
        return {
            tx, ty, cx, cy,
            arrows: [
                can.left && arrow(-1, "rotate-left-btn"),
                can.right && arrow(1, "rotate-right-btn"),
            ].filter(Boolean),
            canPlace: !document.getElementById("confirm-tile-btn")?.disabled,
        };
    }

    function onArc(a, sx, sy) {
        const x = (sx - a.x) * a.side, y = (sy - a.y) / squash();
        return Math.abs(Math.hypot(x, y) - ARC.radius) <= ARC.width / 2 + 4
            && Math.abs(Math.atan2(y, x)) <= ARC.span + ARC.width / 2 / ARC.radius;
    }

    function tileControlAt(sx, sy) {
        const ui = tileControls();
        if (!ui) return null;
        const hit = ui.arrows.find(a => onArc(a, sx, sy));
        if (hit) return hit;
        const [wx, wy] = toWorld(sx, sy);
        if (Math.round(wx / T) === ui.tx && -Math.round(wy / T) === ui.ty) {
            return {buttonId: "confirm-tile-btn", enabled: ui.canPlace};
        }
        return null;
    }

    function useTileControl(control) {
        const placing = control.buttonId === "confirm-tile-btn";
        // The click that discovers a tile lands on it: don't let a double click place it unseen.
        if (placing && time - pendingSince < 0.5) return;
        if (time - tileActionAt < 0.25) return;
        if (press(control.buttonId)) {
            tileActionAt = time;
            tone(placing ? 300 : 520, 0.14, 0.09, "triangle", placing ? 0.6 : 1.3);
        }
    }

    /* ---------- clicking what is on the tile: fight a monster, open a chest, pick up an item ---------- */

    // Where a click on a ground item should put it. The server marks the slots that can
    // take it (skills and curses included); the first one wins: weapons, key, then scrolls.
    function pickupCall() {
        const box = document.getElementById("inventory-box");
        if (!box) return null;
        if (box.querySelector(".inventory-treasure-btn:not(:disabled)")) return () => pickupTreasure();
        for (const group of ["weapon", "key", "scroll"]) {
            const b = box.querySelector(
                `.inventory-action-btn[data-slot-group="${group}"][data-slot-action="pickup"]:not(:disabled)`);
            if (b) return () => inventorySlotAction(group, Number(b.dataset.slotIndex));
        }
        return null;
    }

    let fightPressedAt = -Infinity;
    function startFight() {
        // The button stays enabled until the server answers: one request per double click.
        const now = performance.now();
        if (now - fightPressedAt < 1000) return;
        if (press("fight-start-btn")) fightPressedAt = now;
    }

    // The server enables a key's USE button only where a key opens what is on the tile.
    function keyCall() {
        const b = document.querySelector(
            '#inventory-box .inventory-use-btn[data-use-effect="KEY_ENTITY_DAMAGE"]:not(:disabled)');
        return b && (() => useInventoryItem({slot_group: "key", slot_index: Number(b.dataset.slotIndex)}));
    }

    let groundBusy = false;
    async function onGround(findCall) {
        // A slot's action turns into "drop" once it is filled, and an opened chest into
        // loot, so nothing more may be sent until this request and its refresh are over.
        const call = findCall();
        if (groundBusy || !call) return;
        groundBusy = true;
        try {
            await call();
        } finally {
            groundBusy = false;
        }
    }

    // What clicking the thing on the active hero's tile would do right now, or null.
    function groundAction() {
        if (latestFight || result || latestMap?.turn?.mode === "pending_tile") return null;
        if (walkers.get(activeId)?.p !== 1) return null;
        const p = activePlayer()?.position;
        const tile = p && tiles()[`${p.x},${p.y}`];
        if (!tile || tile.collapse_state === "collapsed") return null;
        if (tile.entity_id) {
            // The game's own Start Fight button decides whether a fight is allowed.
            const b = document.getElementById("fight-start-btn");
            if (b && !b.disabled) return {label: "⚔  Fight", danger: true, run: startFight};
            // Not for what can also be fought: a stray click there should not spend a key.
            if (!tile.entity_can_combat && keyCall()) {
                return {label: "🗝  Open", danger: false, run: () => onGround(keyCall)};
            }
            return null;
        }
        if (tile.object_item && pickupCall()) {
            return {label: "✋  Pick up", danger: false, run: () => onGround(pickupCall)};
        }
        return null;
    }

    // The corner radius of the tile-content art (180 px on 700), as a share of its width.
    const FILLET = 180 / 700;

    // Points around a rounded rectangle centred on the origin.
    function roundedRect(hw, hh, r) {
        const points = [], steps = 8;
        [[1, 1], [-1, 1], [-1, -1], [1, -1]].forEach(([sx, sy], corner) => {
            for (let i = 0; i <= steps; i++) {
                const a = (corner + i / steps) * Math.PI / 2;
                points.push([sx * (hw - r) + Math.cos(a) * r, sy * (hh - r) + Math.sin(a) * r]);
            }
        });
        return points;
    }

    // Screen outline of the monster or item an action applies to, a hair outside its picture.
    function targetOutline() {
        const p = activePlayer().position;
        const key = `${p.x},${p.y}`, tile = tiles()[key], cx = p.x * T, cy = -p.y * T;
        const gap = T * 0.008;
        const flatOn = (x, y, size, h) => roundedRect(size / 2 + gap, size / 2 + gap, size * FILLET + gap)
            .map(([dx, dy]) => toScreen(x + dx, y + dy, h));
        if (!board) {
            // Same swell as in drawTileContent, so the outline breathes with the picture.
            const pulse = 0.5 + 0.5 * Math.sin(time * 2.2 + p.x * 3 + p.y);
            return flatOn(cx + T * 0.08, cy - T * 0.08, T * 0.5 * (0.965 + 0.07 * pulse), 0);
        }
        if (!tile.entity_id || !tile.entity_can_combat) return flatOn(cx + T * 0.1, cy - T * 0.08, T * 0.42, 15);
        const img = entityImage(tile.entity_id);
        if (!img) return null;
        const src = opaqueBounds(img), height = 122, k = height / src.h;
        const yaw = monsterYaw.get(key) || 0, wx = monsterX(p.x), wy = cy - T * 0.02;
        return roundedRect(src.w * k / 2 + gap, height / 2 + gap, img.width * FILLET * k + gap)
            .map(([t, h]) => toScreen(wx + t * Math.cos(yaw), wy - t * Math.sin(yaw), 7 + height / 2 + h));
    }

    function insideOutline(points, x, y) {
        let inside = false;
        for (let i = 0, j = points.length - 1; i < points.length; j = i++) {
            const [ax, ay] = points[i], [bx, by] = points[j];
            if ((ay > y) !== (by > y) && x < (bx - ax) * (y - ay) / (by - ay) + ax) inside = !inside;
        }
        return inside;
    }

    function drawActionLabel(ctx, x, y, hot, action) {
        const rgb = action.danger ? "255,50,20" : "255,170,50";
        ctx.save();
        ctx.font = "16px Georgia, serif";
        const w = ctx.measureText(action.label).width + 28, h = 30;
        ctx.beginPath();
        ctx.roundRect(x - w / 2, y - h / 2, w, h, h / 2);
        ctx.fillStyle = !hot ? "rgba(14,10,7,.82)" : action.danger ? "rgba(95,18,10,.95)" : "rgba(82,50,8,.95)";
        ctx.shadowColor = `rgba(${rgb},.9)`;
        ctx.shadowBlur = hot ? 22 : 9 + Math.sin(time * 3) * 5;
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.strokeStyle = action.danger ? (hot ? "#ff6a4a" : "#8e3328") : (hot ? "#ffc25a" : "#a97a3c");
        ctx.lineWidth = 1.2;
        ctx.stroke();
        ctx.fillStyle = hot ? "#ffd89a" : "#d9c29a";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(action.label, x, y + 1);
        ctx.restore();
    }

    function drawGroundTarget() {
        const action = groundAction();
        const points = action && targetOutline();
        if (!points) return;
        const hot = !drag?.moved && insideOutline(points, pointer.x, pointer.y);
        if (hot) canvas.style.cursor = "pointer";
        const rgb = action.danger ? "255,70,40" : "255,185,80";
        g.save();
        g.beginPath();
        points.forEach(([x, y], i) => g[i ? "lineTo" : "moveTo"](x, y));
        g.closePath();
        g.lineJoin = "round";
        g.strokeStyle = `rgba(${rgb},${hot ? 0.95 : 0.45 + Math.sin(time * 3) * 0.2})`;
        g.lineWidth = hot ? 3 : 1.8;
        g.shadowColor = `rgba(${rgb},.9)`;
        g.shadowBlur = hot ? 26 : 12;
        g.stroke();
        g.restore();
        const xs = points.map(q => q[0]), ys = points.map(q => q[1]);
        drawActionLabel(g, (Math.min(...xs) + Math.max(...xs)) / 2, Math.min(...ys) - 22, hot, action);
    }

    // For the room view, which draws its own monster and items.
    window.karakAtmosphere = {heroArt: fightImage, monsterArt: monsterFightImage, groundAction, drawActionLabel};

    function drawTileControls() {
        if (pendingKey !== pendingSeen) {
            pendingSeen = pendingKey;
            pendingSince = time;
            if (pendingKey) cam.ox = cam.oy = 0;
        }
        const ui = tileControls();
        const over = ui && !drag?.moved ? tileControlAt(pointer.x, pointer.y) : null;
        canvas.style.cursor = over?.enabled ? "pointer" : "";
        if (!ui) return;

        const overTile = over?.buttonId === "confirm-tile-btn" && over.enabled;
        if (overTile) {
            const d = T * 0.5;
            g.save();
            quad([[ui.cx - d, ui.cy - d, 0], [ui.cx + d, ui.cy - d, 0], [ui.cx + d, ui.cy + d, 0], [ui.cx - d, ui.cy + d, 0]]);
            g.fillStyle = "rgba(255,180,80,.16)";
            g.fill();
            g.strokeStyle = "rgba(255,200,120,.95)";
            g.lineWidth = 2.5;
            g.stroke();
            g.restore();
        }

        if (ui.canPlace) {
            const [lx, ly] = toScreen(ui.cx, ui.cy + T * 0.5);
            const text = "✓  click tile to place";
            g.save();
            g.font = "15px Georgia, serif";
            const w = g.measureText(text).width + 28, h = 30;
            const x = Math.max(6, Math.min(W - w - 6, lx - w / 2)), y = Math.min(H - h - 6, ly + 14);
            g.beginPath();
            g.roundRect(x, y, w, h, h / 2);
            g.fillStyle = overTile ? "rgba(70,42,12,.95)" : "rgba(14,10,7,.86)";
            g.fill();
            g.strokeStyle = overTile ? "#ffc25a" : "#5a4630";
            g.lineWidth = 1.2;
            g.stroke();
            g.fillStyle = overTile ? "#ffd89a" : "#d9c29a";
            g.textAlign = "center";
            g.textBaseline = "middle";
            g.fillText(text, x + w / 2, y + h / 2 + 1);
            g.restore();
        }

        for (const a of ui.arrows) {
            const hot = a.enabled && over?.buttonId === a.buttonId;
            const R = ARC.radius, width = ARC.width + (hot ? 3 : 0);
            g.save();
            g.translate(a.x, a.y);
            // Mirrored for the left one, so both are drawn as a clockwise arrow.
            g.scale(a.side, squash());
            g.globalAlpha = a.enabled ? 1 : 0.35;
            g.lineCap = "round";
            g.beginPath();
            g.arc(0, 0, R, -ARC.span, ARC.span);
            g.strokeStyle = hot ? "#ffc25a" : "#a97a3c";
            g.lineWidth = width + 3.5;
            g.shadowColor = "rgba(255,150,50,.9)";
            g.shadowBlur = hot ? 22 : 8 + Math.sin(time * 3) * 4;
            g.stroke();
            g.shadowBlur = 0;
            g.strokeStyle = hot ? "rgb(70,42,12)" : "rgb(20,14,9)";
            g.lineWidth = width;
            g.stroke();
            const end = ARC.span * 0.78;
            g.strokeStyle = g.fillStyle = hot ? "#ffd89a" : "#d9c29a";
            g.lineWidth = 3;
            g.beginPath();
            g.arc(0, 0, R, -ARC.span * 0.82, end);
            g.stroke();
            g.translate(Math.cos(end) * R, Math.sin(end) * R);
            g.rotate(end + Math.PI / 2);
            g.beginPath();
            g.moveTo(15, 0);
            g.lineTo(-3, -9);
            g.lineTo(-3, 9);
            g.closePath();
            g.fill();
            g.restore();
        }
    }

    /* ---------- input ---------- */

    let drag = null;

    canvas.addEventListener("pointerdown", e => {
        startSound();
        drag = {x: e.clientX, y: e.clientY, ox: cam.ox, oy: cam.oy, moved: false};
        canvas.setPointerCapture(e.pointerId);
    });
    canvas.addEventListener("pointermove", e => {
        const r = canvas.getBoundingClientRect();
        cam.mx = (e.clientX - r.left) / r.width - 0.5;
        cam.my = (e.clientY - r.top) / r.height - 0.5;
        pointer.x = e.clientX - r.left;
        pointer.y = e.clientY - r.top;
        if (!drag) return;
        if (Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 5) drag.moved = true;
        if (drag.moved) {
            cam.ox = drag.ox - (e.clientX - drag.x) / cam.z;
            cam.oy = drag.oy - (e.clientY - drag.y) / (cam.z * squash());
        }
    });
    canvas.addEventListener("pointerleave", () => {
        cam.mx = cam.my = 0;
        pointer.x = pointer.y = -1;
    });
    canvas.addEventListener("pointercancel", () => { drag = null; });
    canvas.addEventListener("pointerup", e => {
        const d = drag;
        drag = null;
        if (!d || d.moved) return;
        const r = canvas.getBoundingClientRect();
        if (pendingKey) {
            const control = tileControlAt(e.clientX - r.left, e.clientY - r.top);
            if (control) useTileControl(control);
            return;
        }
        const action = groundAction(), target = action && targetOutline();
        if (target && insideOutline(target, e.clientX - r.left, e.clientY - r.top)) {
            action.run();
            return;
        }
        const [wx, wy] = toWorld(e.clientX - r.left, e.clientY - r.top);
        const x = Math.round(wx / T);
        const y = -Math.round(wy / T);

        // While the game is asking for coordinates, a click picks them.
        const tx = document.getElementById("teleport-x"), ty = document.getElementById("teleport-y");
        if (tx && ty && !tx.disabled && tiles()[`${x},${y}`]) {
            tx.value = String(x);
            ty.value = String(y);
        }

        const exit = openExits().find(o => o.x === x && o.y === y);
        if (exit && walkers.get(activeId)?.p === 1) {
            cam.ox = cam.oy = 0;
            press(`move-${exit.dir.toLowerCase()}-btn`);
        }
    });
    canvas.addEventListener("wheel", e => {
        e.preventDefault();
        if (e.ctrlKey && board) {
            // Ctrl+wheel would zoom the page; preventDefault above stops that over the
            // board. Going through the slider keeps its knob, its limits and the saved
            // setting in step.
            tiltSlider.value = String(tilt + (e.deltaY || e.deltaX) * 0.001);
            tiltSlider.dispatchEvent(new Event("input"));
            return;
        }
        cam.z = Math.max(0.3, Math.min(1.9, cam.z * Math.exp(-e.deltaY * 0.001)));
    }, {passive: false});

    document.addEventListener("keydown", e => {
        if (!enabled || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
        if (e.target.closest?.("input, textarea, select, [contenteditable]")) return;
        if (latestFight) return;
        if (document.body.classList.contains("atmo-room-on")) return;
        const key = e.key.toLowerCase();
        if (result) {
            if (key === "escape") dismissResult();
            return;
        }
        if (key === "c") {
            recenter();
            return;
        }
        if (key === "b") {
            toggleBoard();
            return;
        }
        const dir = {arrowup: "n", w: "n", arrowdown: "s", s: "s", arrowleft: "w", a: "w", arrowright: "e", d: "e"}[key];
        if (!dir) return;
        e.preventDefault();
        startSound();
        if (walkers.get(activeId)?.p !== 1) return;
        cam.ox = cam.oy = 0;
        press(`move-${dir}-btn`);
    });

    function recenter() {
        cam.ox = cam.oy = 0;
        cam.z = 1;
    }

    centerBtn.addEventListener("click", recenter);

    function toggleBoard() {
        board = !board;
        rats = [];
        writeSetting(BOARD_KEY, board ? "on" : "off");
        updateLabels();
    }
    boardBtn.addEventListener("click", () => {
        boardBtn.blur();
        toggleBoard();
    });
    tiltSlider.value = String(tilt);
    tiltSlider.addEventListener("input", () => {
        tilt = Number(tiltSlider.value);
        writeSetting(TILT_KEY, String(tilt));
    });
    // Hand the keyboard back to the game once the slider is let go.
    tiltSlider.addEventListener("change", () => tiltSlider.blur());
    viewBtn.addEventListener("click", () => {
        enabled = !enabled;
        writeSetting(VIEW_KEY, enabled ? "atmosphere" : "classic");
        viewBtn.blur();
        applyMode();
    });
    soundBtn.addEventListener("click", () => {
        soundOn = !soundOn;
        writeSetting(SOUND_KEY, soundOn ? "on" : "off");
        soundBtn.blur();
        if (soundOn) startSound(); else stopSound();
        updateLabels();
    });
    // Browsers only allow audio after a user gesture.
    document.addEventListener("pointerdown", startSound);

    /* ---------- loop ---------- */

    function loop(now) {
        const dt = Math.min(0.05, (now - last) / 1000);
        last = now;
        time += dt;
        shake *= Math.exp(-dt * 5);
        parts = parts.filter(p => (p.life -= dt) > 0);
        for (const p of parts) {
            p.x += p.vx * dt;
            p.y += p.vy * dt;
            p.vx *= 0.99;
        }

        resize();
        syncTiles(dt);
        syncWalkers(dt);
        if (W > 0 && H > 0 && !document.body.classList.contains("atmo-room-on")) drawMap(dt);
        syncFight(dt);
        if (result) drawResult(dt);

        raf = window.requestAnimationFrame(loop);
    }

    function updateLabels() {
        viewBtn.textContent = enabled ? "Classic view" : "🔥 Atmosphere";
        viewBtn.title = enabled ? "Switch back to the classic map" : "Switch to the atmosphere view";
        soundBtn.textContent = soundOn ? "🔊" : "🔇";
        soundBtn.title = soundOn ? "Mute" : "Unmute";
        boardBtn.textContent = board ? "⬚ Flat" : "♟ Board";
        document.body.classList.toggle("atmo-board-on", board);
    }

    function applyMode() {
        document.body.classList.toggle("atmo-on", enabled);
        updateLabels();
        if (enabled && raf === null) {
            knownTiles = null;
            walkers.clear();
            cam.placed = false;
            lastFight = null;
            fightAnim = null;
            resolvedByUs = null;
            last = performance.now();
            raf = window.requestAnimationFrame(loop);
            startSound();
        } else if (!enabled) {
            if (raf !== null) window.cancelAnimationFrame(raf);
            raf = null;
            parts = [];
            bats = [];
            rats = [];
            eyes = null;
            dismissResult();
            stopSound();
            if (typeof renderMapVisual === "function" && latestMap) renderMapVisual();
        }
    }

    applyMode();
}());
