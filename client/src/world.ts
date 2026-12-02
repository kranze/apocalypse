// Datenmodell der proto.worldgen-Ausgabe (start_area_<seed>.json) und Raster-Lookups.
import { FrameData } from './frames';
import { LevelData, type LevelJson, type ShaftJson } from './levels';

export interface Building {
  id: number;
  name: string;
  type: string;
  template: string;
  rect: [number, number, number, number]; // x, y, w, h in Kacheln
  start?: boolean;
  /** Etagen (OSM building:levels) und Hoehe in m (OSM height, nur wenn getaggt) - fuer Schatten (#96). */
  levels?: number | null;
  height_m?: number;
  front_door: [number, number, number, number];
  rooms: number[];
  /** Frame-ID (gedrehtes Grundstueck, #76): rect/front_door/Tueren liegen dann in lokalen Kacheln; fehlt = Welt. */
  frame?: number | null;
  /** Stockwerke (#83): [tiefste, hoechste] Ebene, Treppen/Aufzuege (vertikale Portale); fehlt = nur Ebene 0. */
  level_range?: [number, number];
  shafts?: ShaftJson[];
  flats?: { id: number; level: number; name: string; rooms: number[]; door: number[]; lockable: boolean }[];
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
  /** Fahrzeuge (#93): Grad im Uhrzeigersinn, 0 = Front nach oben; x/y/w/h ist die Achsenbox des gedrehten Fahrzeugs. */
  angle?: number;
  /** Fahrzeuge: [Breite, Laenge] in Metern (Darstellung, unabhaengig von der Drehung). */
  size_m?: [number, number];
  vehicle?: VehicleState;
}
export interface VehicleState {
  fuel: number | null; // 0..1 (Verbrenner), sonst null
  battery: number | null; // 0..1 (E-Auto), sonst null
  tank_l: number | null;
  battery_kwh: number | null;
  locked: boolean;
  key_in: boolean;
  doors_open: boolean;
  scene: string; // street | lot | yard | site | crash | flight
  charge_cable: boolean;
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
  /** Ebene der Startkachel (#83); fehlt = 0. */
  player_start_level?: number;
  /** Stockwerke/Keller (nur Ebenen != 0), siehe levels.ts. */
  levels?: LevelJson[];
  /** Hex-Welt (#88/#90): Zelle dieses Exports; globale Kachel = lokale Kachel + origin_tile. */
  cell?: { id: string; origin_tile: [number, number]; hex_m?: [number, number][] };
  /** Bauen (#99): Gelaende-Diff und Bauten der Zelle (nur wenn veraendert), siehe build.ts. */
  terrain?: import('./build').TerrainView;
  /** Photovoltaik (#84): Dachanlagen und Freiflaechen mit Modulraster (Kacheln), siehe pv.ts. */
  pv?: import('./pv').PvExport;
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
  /** Ebene der Figur (#83): -1 Keller, 0 Erdgeschoss/draussen, 1.. Obergeschosse. */
  playerLevel = 0;
  readonly frames: FrameData[];
  /** Stockwerke je Gebaeude und Ebene (#83). */
  readonly levels = new Map<string, LevelData>();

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
    this.playerLevel = json.player_start_level ?? 0;
    for (const l of json.levels ?? []) this.levels.set(`${l.building}:${l.level}`, new LevelData(l));
  }

  /** Ebene eines Gebaeudes oder undefined (Ebene 0 liegt in den normalen Rastern). */
  level(building: number, level: number): LevelData | undefined {
    return this.levels.get(`${building}:${level}`);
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
