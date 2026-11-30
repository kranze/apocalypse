// Datenmodell der proto.worldgen-Ausgabe (start_area_<seed>.json) und Raster-Lookups.

export interface Building {
  id: number;
  name: string;
  type: string;
  template: string;
  rect: [number, number, number, number]; // x, y, w, h in Kacheln
  start?: boolean;
  front_door: [number, number, number, number];
  rooms: number[];
}
export interface Room {
  id: number;
  building: number;
  name: string;
  type: string;
  rects: number[][];
}
export interface Obj {
  id: number;
  type: string;
  building: number | null;
  room: number | null;
  x: number;
  y: number;
  w: number;
  h: number; // Kacheln
  blocks: boolean;
  loot_tag: string | null;
  contents: { item: string; count: number }[] | null;
}
export interface Plot {
  id: number;
  zone: string;
  type: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface WorldJson {
  seed: number;
  width: number;
  height: number;
  tile_m: number;
  legend: { ground: string[]; struct: string[] };
  ground: string;
  struct: string;
  buildings: Building[];
  rooms: Room[];
  objects: Obj[];
  plots: Plot[];
  player_start: [number, number];
  start_building: number;
}

function b64(s: string): Uint8Array {
  const bin = atob(s);
  const a = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i);
  return a;
}

function fillR(a: Int16Array | Int32Array, n: number, x: number, y: number, w: number, h: number, v: number): void {
  for (let j = y; j < y + h; j++) a.fill(v, j * n + x, j * n + x + w);
}

export class World {
  readonly n: number;
  readonly tileM: number;
  readonly ground: Uint8Array;
  readonly struct: Uint8Array;
  readonly bld: Int16Array;
  readonly room: Int16Array;
  readonly obj: Int32Array;
  readonly plot: Int16Array;
  /** Aktuelle Anker-Kachel der Spielfigur (obere linke von 2x2); der Client aktualisiert sie beim Laufen. */
  player: [number, number];

  constructor(readonly json: WorldJson) {
    this.n = json.width;
    this.tileM = json.tile_m;
    this.player = [json.player_start[0], json.player_start[1]];
    this.ground = b64(json.ground);
    this.struct = b64(json.struct);
    const n = this.n;
    this.bld = new Int16Array(n * n).fill(-1);
    this.room = new Int16Array(n * n).fill(-1);
    this.obj = new Int32Array(n * n).fill(-1);
    this.plot = new Int16Array(n * n).fill(-1);
    json.plots.forEach((p) => fillR(this.plot, n, p.x, p.y, p.w, p.h, p.id));
    json.buildings.forEach((b) => fillR(this.bld, n, b.rect[0], b.rect[1], b.rect[2], b.rect[3], b.id));
    json.rooms.forEach((r) => r.rects.forEach((q) => fillR(this.room, n, q[0], q[1], q[2], q[3], r.id)));
    json.objects.forEach((o) => fillR(this.obj, n, o.x, o.y, o.w, o.h, o.id));
  }

  describe(x: number, y: number): string {
    const j = this.json;
    const i = y * this.n + x;
    const tm = this.tileM;
    const L: string[] = [];
    const g = j.legend.ground[this.ground[i]];
    const sc = this.struct[i];
    L.push(`Kachel (${x},${y}) = (${(x * tm).toFixed(1)} m, ${(y * tm).toFixed(1)} m)`);
    L.push(`Boden: ${g}${sc ? `  Struktur: ${j.legend.struct[sc]}` : ''}`);
    const b = this.bld[i];
    if (b >= 0) L.push(`Gebaeude: ${j.buildings[b].name}${j.buildings[b].start ? ' (Starthaus)' : ''}`);
    const r = this.room[i];
    if (r >= 0) L.push(`Raum: ${j.rooms[r].name}`);
    const o = this.obj[i];
    if (o >= 0) {
      const O = j.objects[o];
      L.push(
        `Objekt: ${O.type} ${(O.w * tm).toFixed(2)} x ${(O.h * tm).toFixed(2)} m${O.loot_tag ? `  (${O.loot_tag})` : ''}`,
      );
    }
    const ps = this.player;
    if (x >= ps[0] && x < ps[0] + 2 && y >= ps[1] && y < ps[1] + 2) L.push('Spielfigur');
    return L.join('\n');
  }
}
