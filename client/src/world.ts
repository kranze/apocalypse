// Datenmodell der proto.worldgen-Ausgabe (start_area_<seed>.json) und Raster-Lookups.
import { FrameData } from './frames';

export interface Building {
  id: number;
  name: string;
  type: string;
  template: string;
  rect: [number, number, number, number]; // x, y, w, h in Kacheln
  start?: boolean;
  front_door: [number, number, number, number];
  rooms: number[];
  /** Frame-ID (gedrehtes Grundstueck, #76): rect/front_door/Tueren liegen dann in lokalen Kacheln; fehlt = Welt. */
  frame?: number | null;
}
export interface Room {
  id: number;
  building: number;
  name: string;
  type: string;
  rects: number[][];
  frame?: number | null;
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
  frame?: number | null;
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

/** Portal (#76): Anker (obere linke Kachel der 2x2-Figur) im Frame <-> Anker in der Welt; vom Generator berechnet. */
export interface PortalJson {
  id: number;
  frame: number;
  local: [number, number];
  world: [number, number];
}
/** Gedrehtes Grundstueck mit eigenem Raster. welt = origin + R(angle) * lokal (Kachel-Koordinaten). */
export interface FrameJson {
  id: number;
  kind: string;
  plot: number;
  angle: number; // Grad, im Uhrzeigersinn (y nach unten)
  origin: [number, number];
  width: number;
  height: number;
  ground: string;
  struct: string;
  portals: PortalJson[];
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
  /** Frame der Startkachel (#76); fehlt/null = Welt. */
  player_start_frame?: number | null;
  start_building: number;
  frames?: FrameJson[];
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
  /** Aktuelle Anker-Kachel der Spielfigur (obere linke von 2x2) im Raster `playerFrame`; der Client aktualisiert sie beim Laufen. */
  player: [number, number];
  /** Raster der Figur: null = Welt, sonst Frame-ID (#76). */
  playerFrame: number | null = null;
  readonly frames: FrameData[];

  constructor(readonly json: WorldJson) {
    this.n = json.width;
    this.tileM = json.tile_m;
    this.player = [json.player_start[0], json.player_start[1]];
    this.playerFrame = json.player_start_frame ?? null;
    this.ground = b64(json.ground);
    this.struct = b64(json.struct);
    const n = this.n;
    this.bld = new Int16Array(n * n).fill(-1);
    this.room = new Int16Array(n * n).fill(-1);
    this.obj = new Int32Array(n * n).fill(-1);
    this.plot = new Int16Array(n * n).fill(-1);
    json.plots.forEach((p) => fillR(this.plot, n, p.x, p.y, p.w, p.h, p.id));
    // Gebaeude/Raeume/Objekte in Frames liegen in lokalen Kacheln (FrameData), nicht im Welt-Raster
    json.buildings.forEach((b) => b.frame == null && fillR(this.bld, n, b.rect[0], b.rect[1], b.rect[2], b.rect[3], b.id));
    json.rooms.forEach((r) => r.frame == null && r.rects.forEach((q) => fillR(this.room, n, q[0], q[1], q[2], q[3], r.id)));
    json.objects.forEach((o) => o.frame == null && fillR(this.obj, n, o.x, o.y, o.w, o.h, o.id));
    this.frames = (json.frames ?? []).map((f) => new FrameData(f, json));
  }

  describe(x: number, y: number, frame: number | null = null): string {
    const j = this.json;
    const fr = frame === null ? null : this.frames[frame];
    const n = fr ? fr.w : this.n;
    const i = y * n + x;
    const tm = this.tileM;
    const ground = fr ? fr.ground : this.ground, struct = fr ? fr.struct : this.struct;
    const bld = fr ? fr.bld : this.bld, room = fr ? fr.room : this.room, obj = fr ? fr.obj : this.obj;
    const L: string[] = [];
    const g = j.legend.ground[ground[i]];
    const sc = struct[i];
    L.push(`Kachel (${x},${y})${fr ? ` im Grundstueck ${fr.id} (${fr.angle} Grad)` : ''} = (${(x * tm).toFixed(1)} m, ${(y * tm).toFixed(1)} m)`);
    L.push(`Boden: ${g}${sc ? `  Struktur: ${j.legend.struct[sc]}` : ''}`);
    const b = bld[i];
    if (b >= 0) L.push(`Gebaeude: ${j.buildings[b].name}${j.buildings[b].start ? ' (Starthaus)' : ''}`);
    const r = room[i];
    if (r >= 0) L.push(`Raum: ${j.rooms[r].name}`);
    const o = obj[i];
    if (o >= 0) {
      const O = j.objects[o];
      L.push(
        `Objekt: ${O.type} ${(O.w * tm).toFixed(2)} x ${(O.h * tm).toFixed(2)} m${O.loot_tag ? `  (${O.loot_tag})` : ''}`,
      );
    }
    const ps = this.player;
    if (frame === this.playerFrame && x >= ps[0] && x < ps[0] + 2 && y >= ps[1] && y < ps[1] + 2) L.push('Spielfigur');
    return L.join('\n');
  }
}
