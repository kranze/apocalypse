// Selbsttest fuer src/nav.ts (Issue #67): node scripts/navcheck.mjs
// Benoetigt public/data/start_area.json (npm run worldgen) und Node >= 22.6 (Typ-Stripping).
import { readFileSync } from 'node:fs';
import { buildNav, findPath, nearestReachable, boxFree, stepMove } from '../src/nav.ts';

const json = JSON.parse(readFileSync(new URL('../public/data/start_area.json', import.meta.url), 'utf8'));
const nav = buildNav(json);
const n = nav.n;
let fails = 0;
const ok = (c, msg) => {
  console.log((c ? 'OK   ' : 'FAIL ') + msg);
  if (!c) fails++;
};

const [px, py] = json.player_start;
const start = [px, py];
ok(nav.clear[py * n + px] === 1, `Startanker (${px},${py}) ist frei`);

const sb = json.buildings[json.start_building];
const [fx, fy, fw, fh] = sb.front_door;
console.log(`Starthaus ${sb.name}, Haustuer ${fx},${fy} ${fw}x${fh}, facing ${sb.facing}`);
const names = json.legend.struct;
const raw = Buffer.from(json.struct, 'base64');
const inDoor = (x, y) => x >= fx && x < fx + fw && y >= fy && y < fy + fh;
ok(names[raw[fy * n + fx]] === 'door', 'Haustuer-Kachel ist Struktur door');
ok(nav.walk[fy * n + fx] === 1, 'Tuer begehbar');
const wallIdx = names.indexOf('wall');
let wallTile = null;
for (let y = sb.rect[1]; y < sb.rect[1] + sb.rect[3] && !wallTile; y++)
  for (let x = sb.rect[0]; x < sb.rect[0] + sb.rect[2]; x++)
    if (raw[y * n + x] === wallIdx) { wallTile = [x, y]; break; }
ok(wallTile && nav.walk[wallTile[1] * n + wallTile[0]] === 0, `Wand ${wallTile} blockiert`);
const blk = json.objects.find((o) => o.blocks);
ok(nav.walk[blk.y * n + blk.x] === 0, `blockierendes Objekt ${blk.type} blockiert`);

// Ziel: ca. 3 m (12 Kacheln) vor der Haustuer, in Fassadenrichtung
const dir = { N: [0, -1], S: [0, 1], E: [1, 0], W: [-1, 0] }[sb.facing] ?? [0, 1];
const tx = Math.round(fx + fw / 2 - 1 + dir[0] * 12), ty = Math.round(fy + fh / 2 - 1 + dir[1] * 12);
const goal = nearestReachable(nav, start, tx, ty, 8);
ok(goal !== null, `Ziel vor der Haustuer erreichbar: ${goal}`);
const path = goal && findPath(nav, start, goal);
ok(path && path.length > 1, `A*-Pfad vorhanden (${path ? path.length : 0} Anker)`);
if (path) {
  ok(path.every(([x, y]) => nav.clear[y * n + x] === 1), 'jeder Anker auf freiem Anker');
  let bad = 0, door = false;
  for (const [ax, ay] of path)
    for (let dy = 0; dy < 2; dy++)
      for (let dx = 0; dx < 2; dx++) {
        if (!nav.walk[(ay + dy) * n + ax + dx]) bad++;
        if (inDoor(ax + dx, ay + dy)) door = true;
      }
  ok(bad === 0, 'Pfad betritt keine blockierte Kachel');
  ok(door, 'Pfad fuehrt durch die Haustuer');
  let cut = 0;
  for (let i = 1; i < path.length; i++) {
    const [x, y] = path[i - 1];
    const dx = path[i][0] - x, dy = path[i][1] - y;
    if (dx && dy && !(nav.clear[y * n + x + dx] && nav.clear[(y + dy) * n + x])) cut++;
  }
  ok(cut === 0, 'kein Eckenschneiden');
}
if (wallTile) {
  const r = nearestReachable(nav, start, wallTile[0], wallTile[1], 12);
  ok(r === null || nav.clear[r[1] * n + r[0]] === 1, `Klick auf Wand -> naechster freier Anker ${r}`);
}
// WASD: gegen Hindernisse laufen bleibt kollisionsfrei
for (const [dx, dy] of [[0.1, 0], [-0.1, 0], [0, 0.1], [0, -0.1], [0.07, 0.07], [-0.07, 0.07]]) {
  let cx = px + 1, cy = py + 1;
  let freeAll = true;
  for (let i = 0; i < 600; i++) {
    [cx, cy] = stepMove(nav, cx, cy, dx, dy);
    if (!boxFree(nav, cx, cy)) { freeAll = false; break; }
  }
  ok(freeAll, `WASD-Richtung (${dx},${dy}) 600 Schritte kollisionsfrei (Ende ${cx.toFixed(2)},${cy.toFixed(2)})`);
}
console.log(fails ? `${fails} Fehler` : 'alles ok');
process.exit(fails ? 1 : 0);
