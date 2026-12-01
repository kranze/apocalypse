// Stockwerke, Keller, Treppenhaeuser und Aufzuege (#83).
// Eine Ebene (level != 0) ist ein eigenes Kachelraster im Host-Raster ihres Gebaeudes (Welt oder Frame), gleiche
// Koordinaten wie das Erdgeschoss; Ebene 0 liegt unveraendert in den normalen Rastern. Reines Datenmodell
// (LevelData, Navigation) plus LevelView (Darstellung der aktuellen Ebene, andere Ebenen bleiben ausgeblendet).
import Phaser from 'phaser';
import type { AssetIndex } from './assets';
import type { FrameView } from './frameview';
import { b64, navFromWalk, type NavMap } from './nav';
import type { Props } from './props';
import { Terrain } from './terrain';
import type { Obj, Room, World } from './world';

/** Export eines Stockwerks (proto/worldgen/levels.py): Raeume/Objekte/Tueren in Host-Koordinaten. */
export interface LevelJson {
  building: number;
  level: number;
  frame: number | null;
  rect: [number, number, number, number];
  struct: string;
  rooms: (Room & { level: number; flat?: number })[];
  objects: (Obj & { level: number; shaft?: string })[];
  doors: number[][];
  loose: { x: number; y: number; items: string[] }[];
}

/** Treppe/Aufzug eines Gebaeudes (vertikales Portal): auf jeder Ebene dasselbe Rechteck. */
export interface ShaftJson {
  id: string;
  kind: 'stairs' | 'elevator';
  rect: [number, number, number, number];
  levels: number[];
  rooms: Record<string, number>;
}

export const levelName = (n: number): string => (n < 0 ? 'Keller' : n === 0 ? 'Erdgeschoss' : `${n}. Obergeschoss`);
export const levelShort = (n: number): string => (n < 0 ? 'UG' : n === 0 ? 'EG' : `${n}. OG`);

export class LevelData {
  readonly building: number;
  readonly level: number;
  readonly frame: number | null;
  readonly rect: [number, number, number, number];
  readonly struct: Uint8Array;
  readonly roomMap: Int16Array; // Raum-ID je Kachel (lokal zum rect), -1 = keiner
  readonly objects: Obj[];
  private navCache: NavMap | null = null;

  constructor(readonly json: LevelJson) {
    this.building = json.building;
    this.level = json.level;
    this.frame = json.frame ?? null;
    this.rect = json.rect;
    this.struct = b64(json.struct);
    const [, , bw, bh] = json.rect;
    this.roomMap = new Int16Array(bw * bh).fill(-1);
    for (const r of json.rooms) {
      for (const [x, y, w, h] of r.rects as number[][]) {
        for (let j = y - json.rect[1]; j < y - json.rect[1] + h; j++) {
          this.roomMap.fill(r.id, j * bw + x - json.rect[0], j * bw + x - json.rect[0] + w);
        }
      }
    }
    this.objects = json.objects.map((o) => ({ ...o, frame: this.frame }));
  }

  contains(x: number, y: number): boolean {
    const [bx, by, bw, bh] = this.rect;
    return x >= bx && y >= by && x < bx + bw && y < by + bh;
  }

  /** Raum-ID an der Host-Kachel oder -1. */
  roomAt(x: number, y: number): number {
    if (!this.contains(x, y)) return -1;
    const [bx, by, bw] = this.rect;
    return this.roomMap[(Math.floor(y) - by) * bw + (Math.floor(x) - bx)];
  }

  /** Navigationskarte im Host-Raster (nur das Gebaeude-Rechteck ist begehbar); lazy. */
  nav(world: World): NavMap {
    if (this.navCache) return this.navCache;
    const fr = this.frame === null ? null : world.frames[this.frame];
    const n = fr ? fr.w : world.n, h = fr ? fr.h : world.n;
    const [bx, by, bw, bh] = this.rect;
    const names = world.json.legend.struct;
    const ok = new Uint8Array(256);
    names.forEach((nm, i) => (ok[i] = nm === '' || nm === 'door' ? 1 : 0));
    const walk = new Uint8Array(n * h);
    for (let y = 0; y < bh; y++) for (let x = 0; x < bw; x++) walk[(by + y) * n + bx + x] = ok[this.struct[y * bw + x]];
    for (const o of this.objects) {
      if (!o.blocks) continue;
      for (let y = o.y; y < o.y + o.h; y++) walk.fill(0, y * n + o.x, y * n + o.x + o.w);
    }
    return (this.navCache = navFromWalk(walk, n, h));
  }
}

/** Darstellung einer Ebene: Boden + Waende als ein Bild ueber dem Erdgeschoss, Objekte der Ebene. */
export class LevelView {
  private terrain: Terrain;
  private imgs: Phaser.GameObjects.Image[] = [];
  private visible = true;

  constructor(scene: Phaser.Scene, world: World, assets: AssetIndex, props: Props, views: FrameView[], readonly lv: LevelData, tag = '') {
    const [bx, by, bw, bh] = lv.rect;
    const legend = world.json.legend;
    const floor = legend.ground.indexOf('floor');
    const voidCode = legend.struct.indexOf('void');
    const ground = new Uint8Array(bw * bh).fill(255); // 255 = nichts zeichnen (Terrain)
    const bld = new Int16Array(bw * bh).fill(-1);
    for (let i = 0; i < ground.length; i++) {
      if (lv.struct[i] !== voidCode) {
        ground[i] = floor;
        bld[i] = lv.building;
      }
    }
    const fv = lv.frame === null ? null : views[lv.frame];
    this.terrain = new Terrain(
      scene,
      world,
      assets,
      { w: bw, h: bh, ground, struct: lv.struct, bld },
      {
        keyPrefix: `${tag}lv:${lv.building}:${lv.level}`,
        transparent: true,
        place: (img, x, y) => {
          if (fv) fv.place(img, x + bx * 8, y + by * 8, 'ground');
          else img.setPosition(x + bx * 8, y + by * 8);
          img.setDepth(0.7); // ueber Boden/Waenden von Ebene 0 (0 bzw. 0,5), unter Objekten (5/10)
        },
      },
    );
    this.terrain.buildAll(0);
    const whole = this.terrain.wholeImage();
    if (whole) this.imgs.push(whole);
    this.imgs.push(...props.makeObjects(lv.objects));
    this.show(false);
  }

  show(on: boolean): void {
    this.visible = on;
    for (const i of this.imgs) i.setVisible(on);
  }

  get shown(): boolean {
    return this.visible;
  }

  /** Bilder und Texturen freigeben (Zellwechsel, #90). */
  destroy(): void {
    for (const i of this.imgs) i.destroy();
    this.imgs = [];
    this.terrain.destroy();
  }
}
