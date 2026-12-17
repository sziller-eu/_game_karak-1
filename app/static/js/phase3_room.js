// ============================================================
// Room view: first-person "living painting" of the tile the active player
// stands on. A sub-view of the atmosphere view.
//
// Presentation only, same rule as phase3_atmosphere.js: it reads the state
// kept by phase3_game.js and walks by pressing the existing move buttons.
// Turning is local to this browser; the game has no notion of facing.
//
// Paintings live in /static/media/rooms/default/ and are all optional:
//   all, ahead, left, ahead-left, sides   (.png, .webp or .jpg)
// Missing ones fall back to `all` with the closed doorways barred, and
// without `all` to a drawn placeholder room.
// ============================================================

(function () {
    "use strict";

    const ROOM_KEY = "karak.atmosphere.room";
    const THEME = "default";

    // Where the three doorways are in a painting, as fractions of its size.
    // Adjust these if a painting puts its doorways elsewhere.
    const PAINTED_DOORS = {
        left:  {x: 0.04, y: 0.22, w: 0.15, h: 0.62},
        ahead: {x: 0.41, y: 0.28, w: 0.18, h: 0.42},
        right: {x: 0.81, y: 0.22, w: 0.15, h: 0.62},
    };

    const ORDER = ["N", "E", "S", "W"];
    const NAMES = {N: "North", E: "East", S: "South", W: "West"};
    const STEP = {N: [0, 1], E: [1, 0], S: [0, -1], W: [-1, 0]};
    const turned = (dir, by) => ORDER[(ORDER.indexOf(dir) + by + 4) % 4];

    const frameEl = document.getElementById("map");
    const controls = frameEl?.querySelector(".atmo-controls");
    if (!controls) return;

    let wanted = false;
    try { wanted = window.localStorage.getItem(ROOM_KEY) === "on"; } catch (_) { /* storage disabled */ }

    /* ---------- DOM ---------- */

    const canvas = document.createElement("canvas");
    canvas.className = "atmo-room";
    const g = canvas.getContext("2d");
    frameEl.appendChild(canvas);

    function button(label, title, onClick) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "atmo-btn";
        b.textContent = label;
        b.title = title;
        b.addEventListener("click", () => { b.blur(); onClick(); });
        return b;
    }

    const viewBtn = button("", "Switch between the map and the room (V)", toggle);
    viewBtn.classList.add("atmo-only");
    controls.prepend(viewBtn);

    const bar = document.createElement("div");
    bar.className = "atmo-roombar";
    const aheadBtn = button("↑", "Walk ahead (W)", () => walk(0));
    bar.append(
        button("⟲", "Turn left (A)", () => turn(-1)),
        aheadBtn,
        button("⟳", "Turn right (D)", () => turn(1)),
    );
    const backBtn = button("↓", "Step back (S)", () => walk(2));
    bar.appendChild(backBtn);
    frameEl.appendChild(bar);

    function toggle() {
        wanted = !wanted;
        try { window.localStorage.setItem(ROOM_KEY, wanted ? "on" : "off"); } catch (_) { /* ignore */ }
    }

    /* ---------- paintings ---------- */

    const paintings = {all: null, ahead: null, left: null, "ahead-left": null, sides: null};
    const loading = new Set();
    let nextScan = 0;

    function tryLoad(name, extensions) {
        if (!extensions.length) {
            loading.delete(name);
            return;
        }
        const img = new Image();
        img.onload = () => { paintings[name] = img; loading.delete(name); };
        img.onerror = () => tryLoad(name, extensions.slice(1));
        img.src = `${window.KARAK_STATIC_URL}/media/rooms/${THEME}/${name}.${extensions[0]}?t=${Date.now()}`;
    }

    // Keep looking for files that are not there yet, so a painting dropped
    // into the folder shows up without a reload.
    function scanPaintings(now) {
        if (now < nextScan) return;
        nextScan = now + 4000;
        for (const name in paintings) {
            if (paintings[name] || loading.has(name)) continue;
            loading.add(name);
            tryLoad(name, ["png", "webp", "jpg"]);
        }
    }

    function pickPainting(l, f, r) {
        const key = `${+l}${+f}${+r}`;
        const table = {
            "111": ["all", false], "010": ["ahead", false], "101": ["sides", false],
            "100": ["left", false], "001": ["left", true],
            "110": ["ahead-left", false], "011": ["ahead-left", true],
        };
        const [name, mirror] = table[key] || [];
        if (name && paintings[name]) return {img: paintings[name], mirror, bar: false};
        if (paintings.all) return {img: paintings.all, mirror: false, bar: true};
        return null;
    }

    const sprites = new Map();
    function sprite(src) {
        if (!src) return null;
        let img = sprites.get(src);
        if (!img) {
            img = new Image();
            img.src = src;
            sprites.set(src, img);
        }
        return img.complete && img.naturalWidth ? img : null;
    }

    /* ---------- state ---------- */

    const facings = new Map();   // player_id -> "N" | "E" | "S" | "W"
    let seen = null;             // {id, x, y}
    let turning = null;          // {from, by, t}
    let walking = null;          // {side, t, keepFacing}
    let fadeIn = 0;
    let time = 0, last = 0;
    let W = 0, H = 0, DPR = 1;
    let box = {x: 0, y: 0, w: 1, h: 1};   // where the painting sits on the canvas
    const mouse = {x: -1, y: -1};
    let miniBox = null;
    let targetShape = null;   // where the monster or item was last drawn, for clicks
    let actedAt = -Infinity;
    const art = window.karakAtmosphere;
    const dust = Array.from({length: 70}, () => ({
        x: Math.random(), y: Math.random(), z: 0.3 + Math.random(), p: Math.random() * 7,
    }));

    const player = () => latestPlayers?.active_player || null;
    const tileAt = (x, y) => latestMap?.tiles?.[`${x},${y}`] || null;

    function hereTile() {
        const p = player();
        return p ? tileAt(p.position?.x, p.position?.y) : null;
    }

    function canGo(dir) {
        const p = player(), here = hereTile();
        if (!here?.doors?.[dir]) return false;
        const b = document.getElementById(`move-${dir.toLowerCase()}-btn`);
        if (!b || b.disabled) return false;
        const there = tileAt(p.position.x + STEP[dir][0], p.position.y + STEP[dir][1]);
        return !there?.doors || !!there.doors[turned(dir, 2)];
    }

    function facing() {
        const p = player();
        const id = Number(p.player_id);
        if (!facings.has(id)) {
            const doors = hereTile()?.doors || {};
            facings.set(id, ORDER.find(d => doors[d]) || "N");
        }
        return facings.get(id);
    }

    function syncPosition() {
        const p = player();
        const now = {id: Number(p.player_id), x: Number(p.position?.x || 0), y: Number(p.position?.y || 0)};
        if (seen && seen.id === now.id && (seen.x !== now.x || seen.y !== now.y)) {
            const dir = ORDER.find(d => STEP[d][0] === now.x - seen.x && STEP[d][1] === now.y - seen.y);
            // You keep looking the way you walked, except when stepping backwards.
            if (dir && !walking?.keepFacing) facings.set(now.id, dir);
            walking = null;
            turning = null;
            fadeIn = 1;
        } else if (seen && seen.id !== now.id) {
            walking = null;
            turning = null;
            fadeIn = 1;
        }
        seen = now;
    }

    function turn(by) {
        if (!player() || turning || walking) return;
        const id = Number(player().player_id), from = facing();
        facings.set(id, turned(from, by));
        turning = {from, by, t: 0};
    }

    // side: -1 left, 0 ahead, 1 right, 2 behind.
    function walk(side) {
        if (!player() || turning || walking) return;
        const dir = turned(facing(), side);
        if (!canGo(dir)) return;
        walking = {side, t: 0, keepFacing: side === 2};
        document.getElementById(`move-${dir.toLowerCase()}-btn`).click();
    }

    /* ---------- drawing ---------- */

    const SIDES = {left: -1, ahead: 0, right: 1};

    function doorRects(painted) {
        if (painted) return PAINTED_DOORS;
        return {
            left:  {x: 0.085, y: 0.27, w: 0.095, h: 0.58},
            ahead: {x: 0.425, y: 0.33, w: 0.15, h: 0.425},
            right: {x: 0.82, y: 0.27, w: 0.095, h: 0.58},
        };
    }

    function toBox(r) {
        return {x: box.x + r.x * box.w, y: box.y + r.y * box.h, w: r.w * box.w, h: r.h * box.h};
    }

    function archPath(r) {
        const radius = Math.min(r.w / 2, r.h * 0.3);
        g.beginPath();
        g.moveTo(r.x, r.y + r.h);
        g.lineTo(r.x, r.y + radius);
        g.ellipse(r.x + r.w / 2, r.y + radius, r.w / 2, radius, 0, Math.PI, Math.PI * 2);
        g.lineTo(r.x + r.w, r.y + r.h);
        g.closePath();
    }

    function drawPlaceholder(open) {
        const {x, y, w, h} = box;
        const P = (u, v) => [x + u * w, y + v * h];
        const poly = (points, fill) => {
            g.beginPath();
            points.forEach(([u, v], i) => g[i ? "lineTo" : "moveTo"](...P(u, v)));
            g.closePath();
            g.fillStyle = fill;
            g.fill();
        };
        const line = (a, b) => {
            g.beginPath();
            g.moveTo(...P(...a));
            g.lineTo(...P(...b));
            g.stroke();
        };
        poly([[0, 0], [1, 0], [0.75, 0.2], [0.25, 0.2]], "#17120e");
        poly([[0, 1], [1, 1], [0.75, 0.755], [0.25, 0.755]], "#2b231b");
        poly([[0, 0], [0.25, 0.2], [0.25, 0.755], [0, 1]], "#2f271f");
        poly([[1, 0], [0.75, 0.2], [0.75, 0.755], [1, 1]], "#2f271f");
        poly([[0.25, 0.2], [0.75, 0.2], [0.75, 0.755], [0.25, 0.755]], "#3b3127");

        g.strokeStyle = "rgba(0,0,0,.38)";
        g.lineWidth = Math.max(1, h * 0.003);
        for (let i = 1; i < 7; i++) {
            const v = 0.2 + i * 0.555 / 7, k = i / 7;
            line([0.25, v], [0.75, v]);
            line([0, k], [0.25, v]);
            line([1, k], [0.75, v]);
        }
        for (let i = 1; i < 8; i++) line([i / 8, 1], [0.25 + i * 0.5 / 8, 0.755]);
        for (let i = 1; i < 6; i++) {
            const d = (i / 6) ** 1.6;
            line([0.25 * (1 - d), 0.755 + 0.245 * d], [0.75 + 0.25 * d, 0.755 + 0.245 * d]);
        }

        const rects = doorRects(false);
        const fillOpening = (path, cx) => {
            path();
            const gr = g.createLinearGradient(...P(cx, 0.3), ...P(cx, 0.85));
            gr.addColorStop(0, "#000");
            gr.addColorStop(1, "#0b0705");
            g.fillStyle = gr;
            g.fill();
            g.strokeStyle = "#5a4a38";
            g.lineWidth = h * 0.012;
            g.stroke();
        };
        if (open.ahead) fillOpening(() => archPath(toBox(rects.ahead)), 0.5);
        for (const side of ["left", "right"]) {
            if (!open[side]) continue;
            const m = u => side === "left" ? u : 1 - u;
            fillOpening(() => {
                g.beginPath();
                g.moveTo(...P(m(0.085), 0.933));
                g.lineTo(...P(m(0.085), 0.36));
                g.quadraticCurveTo(...P(m(0.13), 0.24), ...P(m(0.18), 0.37));
                g.lineTo(...P(m(0.18), 0.822));
                g.closePath();
            }, m(0.13));
        }
    }

    // A closed doorway on a painting that shows it open.
    function drawBars(r) {
        g.save();
        archPath(r);
        g.clip();
        g.fillStyle = "rgba(4,3,2,.55)";
        g.fillRect(r.x, r.y, r.w, r.h);
        g.strokeStyle = "#1c1815";
        g.lineWidth = Math.max(2, box.h * 0.008);
        const cols = Math.max(3, Math.round(r.w / (box.h * 0.04)));
        for (let i = 1; i < cols; i++) {
            const x = r.x + i * r.w / cols;
            g.beginPath();
            g.moveTo(x, r.y);
            g.lineTo(x, r.y + r.h);
            g.stroke();
        }
        for (let i = 1; i < 5; i++) {
            const y = r.y + i * r.h / 5;
            g.beginPath();
            g.moveTo(r.x, y);
            g.lineTo(r.x + r.w, y);
            g.stroke();
        }
        g.restore();
    }

    function openFor(dir) {
        const doors = hereTile()?.doors || {};
        return {left: !!doors[turned(dir, -1)], ahead: !!doors[dir], right: !!doors[turned(dir, 1)]};
    }

    function drawWalls(dir) {
        const open = openFor(dir);
        const pick = pickPainting(open.left, open.ahead, open.right);
        if (!pick) {
            drawPlaceholder(open);
            return false;
        }
        g.save();
        if (pick.mirror) {
            g.translate(box.x * 2 + box.w, 0);
            g.scale(-1, 1);
        }
        g.drawImage(pick.img, box.x, box.y, box.w, box.h);
        g.restore();
        if (pick.bar) {
            for (const side in SIDES) {
                if (!open[side]) drawBars(toBox(PAINTED_DOORS[side]));
            }
        }
        return true;
    }

    function drawStanding(img, u, floor, height, glow, maxWidth) {
        const iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
        const fit = Math.min(box.h * height / ih, box.w * maxWidth / iw);
        const h = ih * fit, w = iw * fit;
        const x = box.x + box.w * u, y = box.y + box.h * floor;
        g.fillStyle = "rgba(0,0,0,.6)";
        g.beginPath();
        g.ellipse(x, y, w * 0.42, h * 0.07, 0, 0, 7);
        g.fill();
        g.save();
        g.translate(x, y);
        const breathe = 1 + Math.sin(time * 2.2 + u * 9) * 0.018;
        g.scale(breathe, breathe);
        if (glow) {
            g.shadowColor = glow;
            g.shadowBlur = 35 + Math.sin(time * 3) * 14;
        }
        g.drawImage(img, -w / 2, -h, w, h);
        const shape = {img, w, h, toLocal: g.getTransform().inverse()};
        g.restore();
        return shape;
    }

    // "solid" on the picture itself, "near" on the empty space around it, else null.
    function targetAt(at) {
        if (!targetShape || turning || walking || !art?.groundAction()) return null;
        const {img, w, h, toLocal} = targetShape;
        const p = toLocal.transformPoint(new DOMPoint(at.x * DPR, at.y * DPR));
        const u = p.x / w + 0.5, v = p.y / h + 1;
        if (u < 0 || u >= 1 || v < 0 || v >= 1) return null;
        const ctx = img.getContext?.("2d");
        if (!ctx) return "solid";
        const alpha = ctx.getImageData(Math.floor(u * img.width), Math.floor(v * img.height), 1, 1).data[3];
        return alpha > 16 ? "solid" : "near";
    }

    function overWalkableDoor(at) {
        const rects = doorRects(!!paintings.all), dir = facing();
        return Object.keys(SIDES).some(side => {
            const r = toBox(rects[side]);
            return canGo(turned(dir, SIDES[side]))
                && at.x >= r.x && at.x <= r.x + r.w && at.y >= r.y && at.y <= r.y + r.h;
        });
    }

    function actionAt(at) {
        const hit = targetAt(at);
        return hit === "solid" || (hit === "near" && !overWalkableDoor(at));
    }

    function drawInhabitants() {
        const tile = hereTile(), me = player();
        targetShape = null;
        if (tile && tile.collapse_state !== "collapsed") {
            const monster = tile.entity_id && tile.entity_can_combat;
            const img = monster ? art?.monsterArt(tile.entity_id)
                : tile.entity_id
                ? sprite(`${window.KARAK_STATIC_URL}/media/tile-content/${tile.entity_id}.png`)
                : tile.object_item?.image_path ? sprite(karakStaticAsset(tile.object_item.image_path)) : null;
            const shape = img && drawStanding(img, 0.5, 0.87, monster ? 0.46 : 0.26,
                monster ? "rgba(255,30,10,.9)" : "rgba(255,190,60,.9)", monster ? 0.42 : 0.2);
            if (shape) targetShape = shape;
        }
        const others = (latestPlayers?.players || []).filter(p =>
            Number(p.player_id) !== Number(me.player_id)
            && p.position?.x === me.position?.x && p.position?.y === me.position?.y);
        const spots = [0.28, 0.72, 0.36, 0.64];
        others.forEach((p, i) => {
            const img = art?.heroArt(p);
            if (img) drawStanding(img, spots[i % 4], 0.93, 0.42, null, 0.28);
        });
    }

    function drawDoorHints(painted) {
        const rects = doorRects(painted), dir = facing(), p = player();
        const onTarget = mouse.x >= 0 && actionAt(mouse);
        let hovering = onTarget;
        for (const side in SIDES) {
            const to = turned(dir, SIDES[side]);
            if (!canGo(to)) continue;
            const r = toBox(rects[side]);
            const over = !onTarget && mouse.x >= r.x && mouse.x <= r.x + r.w && mouse.y >= r.y && mouse.y <= r.y + r.h;
            hovering = hovering || over;
            g.save();
            archPath(r);
            g.strokeStyle = `rgba(255,185,100,${over ? 0.85 : 0.22 + Math.sin(time * 2.5) * 0.1})`;
            g.lineWidth = over ? 3 : 1.5;
            g.shadowColor = "rgba(255,150,50,.9)";
            g.shadowBlur = over ? 24 : 8;
            g.stroke();
            g.restore();
            if (!tileAt(p.position.x + STEP[to][0], p.position.y + STEP[to][1])) {
                g.fillStyle = `rgba(230,180,110,${0.6 + Math.sin(time * 2.5) * 0.25})`;
                g.font = `${Math.round(box.h * 0.075)}px Georgia, serif`;
                g.textAlign = "center";
                g.textBaseline = "middle";
                g.fillText("?", r.x + r.w / 2, r.y + r.h * 0.28);
            }
        }
        const action = targetShape && art?.groundAction();
        if (action) {
            const {w, h, toLocal} = targetShape;
            const top = toLocal.inverse().transformPoint(new DOMPoint(0, -h));
            art.drawActionLabel(g, top.x / DPR, Math.max(24, top.y / DPR - 22), onTarget, action);
        }
        canvas.style.cursor = hovering ? "pointer" : "default";
    }

    function drawMinimap() {
        const tiles = latestMap?.tiles || {}, p = player();
        const size = Math.min(124, W * 0.22), cell = size / 7;
        const x0 = 8, y0 = 8;
        miniBox = {x: x0, y: y0, w: size, h: size};
        g.save();
        g.beginPath();
        g.roundRect(x0, y0, size, size, 8);
        g.fillStyle = "rgba(8,5,3,.78)";
        g.fill();
        g.strokeStyle = "#5a4630";
        g.lineWidth = 1;
        g.stroke();
        g.clip();
        const cx = x0 + size / 2, cy = y0 + size / 2;
        for (const key in tiles) {
            const [tx, ty] = key.split(",").map(Number);
            const sx = cx + (tx - p.position.x) * cell, sy = cy - (ty - p.position.y) * cell;
            const t = tiles[key], c = cell * 0.62, a = cell * 0.24;
            g.fillStyle = t.collapse_state === "collapsed" ? "#2a211b"
                : t.entity_id && t.entity_can_combat ? "#8e3328" : "#8d7756";
            g.fillRect(sx - c / 2, sy - c / 2, c, c);
            for (const d of ORDER) {
                if (!t.doors?.[d]) continue;
                const [dx, dy] = STEP[d];
                g.fillRect(sx + dx * cell * 0.4 - a / 2, sy - dy * cell * 0.4 - a / 2, a, a);
            }
        }
        g.translate(cx, cy);
        g.rotate(ORDER.indexOf(facing()) * Math.PI / 2);
        g.fillStyle = "#ffc25a";
        g.beginPath();
        g.moveTo(0, -cell * 0.38);
        g.lineTo(cell * 0.28, cell * 0.28);
        g.lineTo(0, cell * 0.12);
        g.lineTo(-cell * 0.28, cell * 0.28);
        g.closePath();
        g.fill();
        g.restore();
    }

    function draw(dt) {
        const w = frameEl.clientWidth, h = frameEl.clientHeight;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        if (w !== W || h !== H || dpr !== DPR) {
            W = w; H = h; DPR = dpr;
            canvas.width = Math.max(1, W * DPR);
            canvas.height = Math.max(1, H * DPR);
        }
        const painting = paintings.all;
        const aspect = painting ? painting.naturalWidth / painting.naturalHeight : 16 / 9;
        const bw = Math.min(W, H * aspect), bh = bw / aspect;
        box = {x: (W - bw) / 2, y: (H - bh) / 2, w: bw, h: bh};

        g.setTransform(DPR, 0, 0, DPR, 0, 0);
        g.globalAlpha = 1;
        g.fillStyle = "#030205";
        g.fillRect(0, 0, W, H);

        const dir = facing();
        let painted = false, black = fadeIn;
        g.save();
        g.beginPath();
        g.rect(box.x, box.y, box.w, box.h);
        g.clip();
        if (turning) {
            turning.t = Math.min(1, turning.t + dt / 0.55);
            const t = turning.t, e = t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
            g.save();
            g.translate(-turning.by * e * box.w, 0);
            drawWalls(turning.from);
            g.translate(turning.by * box.w, 0);
            drawWalls(dir);
            g.restore();
            black = Math.max(black, Math.sin(t * Math.PI) * 0.45);
            if (t >= 1) turning = null;
        } else {
            g.save();
            if (walking) {
                walking.t += dt;
                const t = Math.min(1, walking.t / 0.7);
                const rects = doorRects(!!paintings.all);
                const r = walking.side === 2 ? null : toBox(rects[walking.side < 0 ? "left" : walking.side > 0 ? "right" : "ahead"]);
                const fx = r ? r.x + r.w / 2 : box.x + box.w / 2, fy = r ? r.y + r.h / 2 : box.y + box.h / 2;
                const z = walking.side === 2 ? 1 + t * 0.06 : 1 + t * t * 0.9;
                g.translate(fx, fy);
                g.scale(z, z);
                g.translate(-fx, -fy);
                black = Math.max(black, t * 0.92);
                // The move was refused or became a choice; come back.
                if (walking.t > 2.5) walking = null;
            } else if (mouse.x >= 0) {
                const px = (mouse.x / W - 0.5) * -12, py = (mouse.y / H - 0.5) * -7;
                g.translate(box.x + box.w / 2 + px, box.y + box.h / 2 + py);
                g.scale(1.02, 1.02);
                g.translate(-box.x - box.w / 2, -box.y - box.h / 2);
            }
            painted = drawWalls(dir);
            drawInhabitants();
            g.restore();
        }

        // Torchlight that breathes, and darkness towards the edges.
        const flicker = 1 + Math.sin(time * 9) * 0.03 + Math.sin(time * 23.7) * 0.025 + Math.sin(time * 3.1) * 0.035;
        const cx = box.x + box.w / 2, cy = box.y + box.h * 0.55;
        const shade = g.createRadialGradient(cx, cy, box.h * 0.12, cx, cy, box.w * 0.62 * flicker);
        shade.addColorStop(0, "rgba(0,0,0,0)");
        shade.addColorStop(0.65, "rgba(0,0,0,.34)");
        shade.addColorStop(1, "rgba(0,0,0,.88)");
        g.fillStyle = shade;
        g.fillRect(box.x, box.y, box.w, box.h);
        g.globalCompositeOperation = "lighter";
        for (const u of [0.2, 0.8]) {
            const lx = box.x + box.w * u, ly = box.y + box.h * 0.25;
            const f = 1 + Math.sin(time * 7 + u * 11) * 0.09 + Math.sin(time * 17 + u * 5) * 0.06;
            const light = g.createRadialGradient(lx, ly, 0, lx, ly, box.h * 0.6 * f);
            light.addColorStop(0, `rgba(255,135,40,${0.2 * f})`);
            light.addColorStop(1, "rgba(255,90,10,0)");
            g.fillStyle = light;
            g.fillRect(box.x, box.y, box.w, box.h);
        }
        for (const d of dust) {
            const x = box.x + (((d.x + time * 0.007 * d.z) % 1) + 1) % 1 * box.w;
            const y = box.y + (((d.y - time * 0.005 * d.z + Math.sin(time * 0.3 + d.p) * 0.012) % 1) + 1) % 1 * box.h;
            g.fillStyle = `rgba(255,205,140,${(0.07 + 0.1 * Math.sin(time + d.p * 3) ** 2) * d.z})`;
            g.beginPath();
            g.arc(x, y, 1.7 * d.z, 0, 7);
            g.fill();
        }
        g.globalCompositeOperation = "source-over";
        if (black > 0) {
            g.fillStyle = `rgba(0,0,0,${black})`;
            g.fillRect(box.x, box.y, box.w, box.h);
        }
        g.restore();
        fadeIn = Math.max(0, fadeIn - dt / 0.8);

        if (!turning && !walking) drawDoorHints(painted);
        else canvas.style.cursor = "default";
        drawMinimap();

        g.fillStyle = "rgba(217,194,154,.75)";
        g.font = "16px Georgia, serif";
        g.textAlign = "left";
        g.textBaseline = "alphabetic";
        g.fillText(`Facing ${NAMES[dir]}`, 12, H - 32);
        if (!paintings.all) {
            g.fillStyle = "rgba(217,194,154,.4)";
            g.font = "italic 12px Georgia, serif";
            g.fillText("placeholder, waiting for all.png", 12, H - 14);
        }

        aheadBtn.disabled = !canGo(dir);
        backBtn.disabled = !canGo(turned(dir, 2));
    }

    /* ---------- input ---------- */

    const showing = () => document.body.classList.contains("atmo-room-on");

    function point(e) {
        const r = canvas.getBoundingClientRect();
        return {x: e.clientX - r.left, y: e.clientY - r.top};
    }

    canvas.addEventListener("pointermove", e => Object.assign(mouse, point(e)));
    canvas.addEventListener("pointerleave", () => { mouse.x = mouse.y = -1; });
    canvas.addEventListener("click", e => {
        const at = point(e);
        const inside = r => r && at.x >= r.x && at.x <= r.x + r.w && at.y >= r.y && at.y <= r.y + r.h;
        if (inside(miniBox)) {
            toggle();
            return;
        }
        if (actionAt(at)) {
            actedAt = performance.now();
            art.groundAction().run();
            return;
        }
        // The second half of a double click: the item may be gone already, baring the door behind it.
        if (performance.now() - actedAt < 700) return;
        const rects = doorRects(!!paintings.all);
        for (const side in SIDES) {
            if (inside(toBox(rects[side]))) {
                walk(SIDES[side]);
                return;
            }
        }
    });

    document.addEventListener("keydown", e => {
        if (!document.body.classList.contains("atmo-on") || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
        if (e.target.closest?.("input, textarea, select, [contenteditable]")) return;
        if (latestFight) return;
        const result = document.querySelector(".atmo-result");
        if (result && getComputedStyle(result).display !== "none") return;
        const key = e.key.toLowerCase();
        if (key === "v") {
            toggle();
            return;
        }
        if (!showing()) return;
        const act = {
            arrowleft: () => turn(-1), a: () => turn(-1),
            arrowright: () => turn(1), d: () => turn(1),
            arrowup: () => walk(0), w: () => walk(0),
            arrowdown: () => walk(2), s: () => walk(2),
        }[key];
        if (!act) return;
        e.preventDefault();
        act();
    });

    /* ---------- loop ---------- */

    function loop(now) {
        const dt = Math.min(0.05, (now - last) / 1000);
        last = now;
        time += dt;

        const atmo = document.body.classList.contains("atmo-on");
        // A freshly discovered tile is rotated and placed on the map.
        const pending = latestMap?.turn?.mode === "pending_tile";
        const show = atmo && wanted && !pending && !!hereTile();
        document.body.classList.toggle("atmo-room-on", show);
        viewBtn.textContent = wanted ? "🗺 Map" : "🚪 Step inside";
        if (atmo && player()) syncPosition();
        if (show) {
            scanPaintings(now);
            draw(dt);
        }
        window.requestAnimationFrame(loop);
    }

    window.requestAnimationFrame(loop);
}());
