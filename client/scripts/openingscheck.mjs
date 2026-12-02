// Selbsttest fuer die Tuer-/Fenster-Logik des Clients (Issue #95): node scripts/openingscheck.mjs
// Synthetisch (kein Netz, keine Weltdaten): verschlossene/verbarrikadierte Tueren sperren den Navigator,
// offene/zu/aufgebrochene nicht; Sperren lassen sich aufheben. Braucht Node >= 22.6 (Typ-Stripping).
import { applyBlocks, clearance, findPath, navFromWalk } from '../src/nav.ts';
import { blockingRects } from '../src/openings.ts';

let fails = 0;
const ok = (c, msg) => {
  console.log((c ? 'OK   ' : 'FAIL ') + msg);
  if (!c) fails++;
};

// 40 x 12 Raster: zwei Raeume (links/rechts), Trennwand bei x = 20 mit Tuer (y 4..7, 4 Kacheln hoch)
const n = 40, h = 12;
const walk = new Uint8Array(n * h).fill(1);
for (let y = 0; y < h; y++) walk[y * n + 20] = 0;
for (let y = 4; y < 8; y++) walk[y * n + 20] = 1; // Tuer
const nav = navFromWalk(walk, n, h);
const start = [5, 5], goal = [30, 5];
ok(findPath(nav, start, goal) !== null, 'Weg durch die offene Tuer');

const door = (state, passable) => ({ ref: { kind: 'door', id: 'door:a|b' }, rect: [20, 4, 1, 4], door: { state, passable, lock: null, front: false } });
const objs = [door('locked', false)];
const rects = blockingRects(objs).map((o) => o.rect);
ok(rects.length === 1, 'verschlossene Tuer sperrt');
applyBlocks(nav, rects);
ok(findPath(nav, start, goal) === null, 'verschlossen: kein Weg im Client-Navigator');
applyBlocks(nav, []);
ok(findPath(nav, start, goal) !== null, 'Sperre aufgehoben: Weg wieder da');
applyBlocks(nav, blockingRects([door('barricaded', false)]).map((o) => o.rect));
ok(findPath(nav, start, goal) === null, 'verbarrikadiert: kein Weg');
applyBlocks(nav, []);
for (const st of ['open', 'closed', 'broken']) {
  ok(blockingRects([door(st, true)]).length === 0, `${st}: keine Sperre`);
}
ok(nav.clear.every((v, i) => v === clearance(nav.walk, n, h)[i]), 'clear stimmt nach Aufheben mit walk ueberein');
ok(blockingRects([{ ref: { kind: 'window', id: 'window:x' }, rect: [1, 1, 2, 1], window: { state: 'closed', passable: false, latched: true } }]).length === 0, 'Fenster sperren den Laufweg nicht (schon unbegehbar)');

console.log(fails ? `${fails} FEHLER` : 'alles ok');
process.exit(fails ? 1 : 0);
