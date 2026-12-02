// Objekte (Sprites/Platzhalter + Silhouettenschatten), Spielfigur und Dachoverlays.
import Phaser from 'phaser';
import type { AssetIndex, AssetRef } from './assets';
import type { FrameView } from './frameview';
import { WORLD_PPM } from './terrain';
import type { Building, Obj, World } from './world';

const T = 8; // Weltpixel pro Kachel
const SHADOW_OFFSET_M = 0.06;
const SHADOW_ALPHA = 0.35;
const SHADOW_BLUR_PX = 4; // in Texturpixeln

const OBJ_COLORS = { container: 0xc0792a, plain: 0x8a6a9a, remains: 0xd62d2d, fuel_pump: 0xe5c100, car: 0x4a78c2, boiler: 0x7a8088 };
function objColor(o: Obj): number {
  if (o.type === 'boiler') return OBJ_COLORS.boiler;
  if (o.type === 'remains') return OBJ_COLORS.remains;
  if (o.type === 'fuel_pump') return OBJ_COLORS.fuel_pump;
  if (o.type in VEHICLE_COLORS) return VEHICLE_COLORS[o.type];
  if (o.type === 'hydrant') return 0xc0504a; // Wasserquellen (#85): Platzhalter bis zum Sprite
  if (o.type.startsWith('well_') || o.type === 'drinking_fountain' || o.type === 'fountain_deco') return 0x4f86a6;
  return o.loot_tag ? OBJ_COLORS.container : OBJ_COLORS.plain;
}

/** Platzhalterfarben der Fahrzeuge (#93) bis zu den Sprites (art/ASSETLIST.md). */
const VEHICLE_COLORS: Record<string, number> = {
  car: 0x4a78c2, car_electric: 0x2fb5a6, van: 0xe6e6e6, truck: 0xd9822b, tractor: 0x3f9a3f,
  farm_trailer: 0x8a6a3a, excavator: 0xf2c200, wheel_loader: 0xe8a800, motorcycle: 0x2c2c2c, bicycle: 0xb02020,
};
const CAR_PALETTE = [0x4a78c2, 0xb03a3a, 0x8c9096, 0xe9e9e9, 0x3a3f46, 0xd9822b];
const VEHICLE_PX_PER_M = 16; // Aufloesung der Platzhalter-Texturen

function hex(c: number): string {
  return '#' + c.toString(16).padStart(6, '0');
}

/** Draufsicht-Platzhalter eines Fahrzeugs (Front oben), gecacht je Typ/Farbe/Tuerzustand. Gibt Schluessel und Pixelgroesse zurueck. */
function vehicleTexture(scene: Phaser.Scene, o: Obj): { key: string; wm: number; lm: number } {
  const [wm, lm] = o.size_m!;
  const base = o.type === 'car' ? CAR_PALETTE[Math.abs(o.id) % CAR_PALETTE.length] : (VEHICLE_COLORS[o.type] ?? 0x8a6a9a);
  const open = !!o.vehicle?.doors_open;
  const pad = open && wm >= 1.2 ? 0.5 : 0; // aufgeklappte Tueren ragen seitlich heraus
  const key = `phv:${o.type}:${base.toString(16)}:${open ? 1 : 0}`;
  if (scene.textures.exists(key)) return { key, wm: wm + 2 * pad, lm };
  const P = VEHICLE_PX_PER_M;
  const [c, x] = mkCanvas((wm + 2 * pad) * P, lm * P);
  const bx = pad * P, bw = wm * P, bl = lm * P;
  x.lineJoin = 'round';
  x.strokeStyle = 'rgba(0,0,0,0.75)';
  x.lineWidth = 1.5;
  if (o.type === 'bicycle') {
    x.strokeStyle = hex(base);
    x.lineWidth = 2;
    x.beginPath();
    x.moveTo(bx + bw / 2, 3);
    x.lineTo(bx + bw / 2, bl - 3);
    x.moveTo(bx + 2, 6);
    x.lineTo(bx + bw - 2, 6);
    x.stroke();
    x.fillStyle = '#222';
    x.fillRect(bx + bw / 2 - 2.5, 2, 5, 7);
    x.fillRect(bx + bw / 2 - 2.5, bl - 9, 5, 7);
  } else if (o.type === 'motorcycle') {
    x.fillStyle = '#111';
    x.fillRect(bx + bw / 2 - 2, 2, 4, 9);
    x.fillRect(bx + bw / 2 - 2, bl - 11, 4, 9);
    x.fillStyle = hex(base);
    x.fillRect(bx + 3, bl * 0.3, bw - 6, bl * 0.4);
    x.strokeRect(bx + 3, bl * 0.3, bw - 6, bl * 0.4);
    x.fillStyle = '#aaa';
    x.fillRect(bx, bl * 0.22, bw, 2);
  } else {
    if (open) {
      x.fillStyle = hex(base);
      for (const side of [0, 1]) for (const fy of [0.3, 0.55]) x.fillRect(side ? bx + bw : 0, bl * fy, pad * P, bl * 0.18);
    }
    const r = Math.min(6, bw / 4);
    x.fillStyle = hex(base);
    x.beginPath();
    x.roundRect(bx + 1, 1, bw - 2, bl - 2, r);
    x.fill();
    x.stroke();
    const glass = '#2b3b48';
    if (o.type === 'car' || o.type === 'car_electric' || o.type === 'van') {
      x.fillStyle = glass;
      x.fillRect(bx + 3, bl * 0.2, bw - 6, bl * 0.14); // Frontscheibe
      x.fillRect(bx + 3, bl * (o.type === 'van' ? 0.9 : 0.8) - bl * 0.08, bw - 6, bl * 0.08); // Heckscheibe
      x.fillStyle = 'rgba(255,255,255,0.18)';
      x.fillRect(bx + 3, bl * 0.4, bw - 6, bl * 0.3); // Dach
    } else if (o.type === 'truck') {
      x.fillStyle = glass;
      x.fillRect(bx + 3, 4, bw - 6, bl * 0.07);
      x.fillStyle = 'rgba(255,255,255,0.22)';
      x.fillRect(bx + 2, bl * 0.22, bw - 4, bl * 0.75); // Ladeflaeche/Plane
    } else if (o.type === 'tractor') {
      x.fillStyle = glass;
      x.fillRect(bx + bw * 0.25, bl * 0.35, bw * 0.5, bl * 0.25); // Kabine
      x.fillStyle = '#222';
      x.fillRect(bx, bl * 0.58, 5, bl * 0.34); // Hinterraeder
      x.fillRect(bx + bw - 5, bl * 0.58, 5, bl * 0.34);
    } else if (o.type === 'farm_trailer') {
      x.fillStyle = 'rgba(0,0,0,0.25)';
      x.fillRect(bx + 4, 4, bw - 8, bl - 8); // Ladewanne
    } else if (o.type === 'excavator' || o.type === 'wheel_loader') {
      x.fillStyle = '#222';
      x.fillRect(bx, 2, 6, bl - 4); // Ketten/Raeder
      x.fillRect(bx + bw - 6, 2, 6, bl - 4);
      x.fillStyle = glass;
      x.fillRect(bx + bw * 0.3, bl * 0.4, bw * 0.4, bl * 0.2); // Kabine
      x.fillStyle = '#555';
      x.fillRect(bx + bw * 0.4, 0, bw * 0.2, bl * 0.35); // Ausleger/Schaufel
    }
  }
  scene.textures.addCanvas(key, c);
  return { key, wm: wm + 2 * pad, lm };
}

const ROOF_COLORS: Record<string, string> = {
  house: '#a4573f', garage: '#767676', gas_station: '#b53b3b', default: '#808690',
};

function mkCanvas(w: number, h: number): [HTMLCanvasElement, CanvasRenderingContext2D] {
  const c = document.createElement('canvas');
  c.width = Math.max(1, Math.round(w));
  c.height = Math.max(1, Math.round(h));
  return [c, c.getContext('2d')!];
}

/** Weicher Schatten aus der Silhouette eines Bildes (Texturgroesse + 2 * Rand). */
function shadowCanvas(src: CanvasImageSource, w: number, h: number): HTMLCanvasElement {
  const pad = SHADOW_BLUR_PX * 2;
  const [sil, sctx] = mkCanvas(w, h);
  sctx.drawImage(src, 0, 0, w, h);
  sctx.globalCompositeOperation = 'source-in';
  sctx.fillStyle = '#000';
  sctx.fillRect(0, 0, w, h);
  const [out, octx] = mkCanvas(w + 2 * pad, h + 2 * pad);
  octx.filter = `blur(${SHADOW_BLUR_PX}px)`;
  octx.drawImage(sil, pad, pad);
  return out;
}

export interface Roof {
  b: Building;
  img: Phaser.GameObjects.Image;
  alpha: number;
}

interface FigFrame {
  key: string;
  shadowKey: string;
  dw: number;
  dh: number;
  sw: number;
  sh: number;
}

export function makeRoofs(scene: Phaser.Scene, world: World, assets: AssetIndex, views: FrameView[], buildings: Building[], tag: string, off = { x: 0, y: 0 }): Roof[] {
    const roofs: Roof[] = [];
    const roofAsset = assets.roof;
    const roofImg = roofAsset ? (scene.textures.exists(roofAsset.key) ? (scene.textures.get(roofAsset.key).getSourceImage() as HTMLImageElement) : null) : null;
    for (const b of buildings) {
      const [bx, by, bw, bh] = b.rect;
      const ppt = 6;
      const [cv, x] = mkCanvas(bw * ppt, bh * ppt);
      if (roofImg && roofAsset) {
        const pat = x.createPattern(roofImg, 'repeat')!;
        const period = ((roofAsset.entry.tile_m ?? 1) / world.tileM) * ppt;
        pat.setTransform(new DOMMatrix().scale(period / roofImg.width, period / roofImg.height));
        x.fillStyle = pat;
        x.fillRect(0, 0, cv.width, cv.height);
      } else {
        x.fillStyle = ROOF_COLORS[b.type] ?? ROOF_COLORS.default;
        x.fillRect(0, 0, cv.width, cv.height);
        // Dachziegel-Andeutung: Streifen quer zur kurzen Seite + First
        x.strokeStyle = 'rgba(0,0,0,0.18)';
        x.lineWidth = 1;
        const step = 4 * ppt; // 1 m
        x.beginPath();
        if (bw >= bh) for (let i = step; i < cv.width; i += step) { x.moveTo(i, 0); x.lineTo(i, cv.height); }
        else for (let i = step; i < cv.height; i += step) { x.moveTo(0, i); x.lineTo(cv.width, i); }
        x.stroke();
        x.strokeStyle = 'rgba(0,0,0,0.3)';
        x.lineWidth = 2;
        x.beginPath();
        if (bw >= bh) { x.moveTo(0, cv.height / 2); x.lineTo(cv.width, cv.height / 2); }
        else { x.moveTo(cv.width / 2, 0); x.lineTo(cv.width / 2, cv.height); }
        x.stroke();
      }
      x.strokeStyle = 'rgba(0,0,0,0.55)';
      x.lineWidth = 3;
      x.strokeRect(1.5, 1.5, cv.width - 3, cv.height - 3);
      const key = `roof:${tag}:${b.id}`;
      if (scene.textures.exists(key)) scene.textures.remove(key);
      scene.textures.addCanvas(key, cv);
      const img = scene.add
        .image(bx * T + off.x, by * T + off.y, key)
        .setOrigin(0, 0)
        .setDisplaySize(bw * T, bh * T)
        .setDepth(50);
      const fv = b.frame != null ? views[b.frame] : null;
      fv?.place(img, bx * T, by * T, 'roof');
      roofs.push({ b, img, alpha: 1 });
    }
    return roofs;
}


export class Props {
  /** Figur im Fahrzeug (#97): Sprite, Ring und Schatten ausblenden (gilt fuer alle Zellen). */
  static figureHidden = false;
  readonly roofs: Roof[] = [];
  figure!: Phaser.GameObjects.Image;
  private figShadow: Phaser.GameObjects.Image | null = null;
  private frames: FigFrame[] = []; // [Stand] oder [Stand, Gehen]
  ring!: Phaser.GameObjects.Image;

  constructor(
    private scene: Phaser.Scene,
    private world: World,
    private assets: AssetIndex,
    private views: FrameView[] = [],
    private tag = '',
  ) {
    this.makeBaseTextures();
    this.addObjects();
    this.addFigure();
    this.addRoofs();
  }

  private makeBaseTextures(): void {
    if (this.scene.textures.exists('ph')) return; // Hex-Welt (#90): nach Zellwechsel nicht doppelt anlegen
    const tex = this.scene.textures;
    // Platzhalter-Block: weiss mit grauem Rand (wird per Tint eingefaerbt)
    let [c, x] = mkCanvas(16, 16);
    x.fillStyle = '#fff';
    x.fillRect(0, 0, 16, 16);
    x.strokeStyle = '#8a8a8a';
    x.lineWidth = 2;
    x.strokeRect(1, 1, 14, 14);
    tex.addCanvas('ph', c);
    // weicher Rechteckschatten
    [c, x] = mkCanvas(48, 48);
    x.filter = 'blur(4px)';
    x.fillStyle = '#000';
    x.fillRect(12, 12, 24, 24);
    tex.addCanvas('ph-shadow', c);
    // Treppe (Platzhalter, Hochformat): Stufen + Pfeil nach oben; Aufzug: Metalltuer mit Pfeilen (#83)
    [c, x] = mkCanvas(32, 64);
    x.fillStyle = '#b89a6b';
    x.fillRect(0, 0, 32, 64);
    x.strokeStyle = '#5a4528';
    x.lineWidth = 2;
    for (let i = 4; i < 64; i += 6) {
      x.beginPath();
      x.moveTo(0, i);
      x.lineTo(32, i);
      x.stroke();
    }
    x.strokeRect(1, 1, 30, 62);
    x.fillStyle = '#2d2418';
    x.beginPath();
    x.moveTo(16, 6);
    x.lineTo(26, 22);
    x.lineTo(6, 22);
    x.fill();
    tex.addCanvas('ph-stairs', c);
    [c, x] = mkCanvas(48, 48);
    x.fillStyle = '#9aa6ad';
    x.fillRect(0, 0, 48, 48);
    x.strokeStyle = '#3d474d';
    x.lineWidth = 3;
    x.strokeRect(1.5, 1.5, 45, 45);
    x.beginPath();
    x.moveTo(24, 4);
    x.lineTo(24, 44);
    x.stroke();
    x.fillStyle = '#26303a';
    x.beginPath();
    x.moveTo(12, 20);
    x.lineTo(18, 10);
    x.lineTo(6, 10);
    x.fill();
    x.beginPath();
    x.moveTo(36, 28);
    x.lineTo(42, 38);
    x.lineTo(30, 38);
    x.fill();
    tex.addCanvas('ph-elev', c);
    // Figur-Platzhalter
    [c, x] = mkCanvas(64, 64);
    x.fillStyle = '#00e5ff';
    x.strokeStyle = '#000';
    x.lineWidth = 4;
    x.beginPath();
    x.arc(32, 36, 22, 0, Math.PI * 2);
    x.fill();
    x.stroke();
    x.fillStyle = '#000';
    x.beginPath();
    x.moveTo(32, 2);
    x.lineTo(42, 18);
    x.lineTo(22, 18);
    x.fill();
    tex.addCanvas('fig', c);
    // Markierungsring
    [c, x] = mkCanvas(64, 64);
    x.strokeStyle = '#00e5ff';
    x.lineWidth = 5;
    x.beginPath();
    x.arc(32, 32, 28, 0, Math.PI * 2);
    x.stroke();
    tex.addCanvas('ring', c);
  }

  private texImage(a: AssetRef): HTMLImageElement | null {
    return this.scene.textures.exists(a.key) ? (this.scene.textures.get(a.key).getSourceImage() as HTMLImageElement) : null;
  }

  private shadowKey(a: AssetRef, img: HTMLImageElement): string {
    const k = `sh:${a.key}`;
    if (!this.scene.textures.exists(k)) this.scene.textures.addCanvas(k, shadowCanvas(img, img.width, img.height));
    return k;
  }

  /** Bilder (Sprite + Schatten) je Gebaeude-ID fuer Objekte der Ebene 0; zum Ausblenden, wenn die Figur
   *  in einem anderen Stockwerk desselben Gebaeudes steht (#83). */
  private byBuilding = new Map<number, Phaser.GameObjects.Image[]>();
  private all: Phaser.GameObjects.Image[] = [];

  /** Alle Bilder (Objekte, Figur, Daecher) freigeben (Zellwechsel, #90). */
  destroy(): void {
    for (const i of [...this.all, ...this.roofs.map((r) => r.img), this.figure, this.ring, ...(this.figShadow ? [this.figShadow] : [])]) i.destroy();
    for (const r of this.roofs) if (this.scene.textures.exists(`roof:${this.tag}:${r.b.id}`)) this.scene.textures.remove(`roof:${this.tag}:${r.b.id}`);
    this.all = [];
    this.roofs.length = 0;
  }

  /** Objekte des Erdgeschosses eines Gebaeudes aus-/einblenden (Stockwerke, #83). */
  setBuildingHidden(building: number, hidden: boolean): void {
    for (const i of this.byBuilding.get(building) ?? []) i.setVisible(!hidden);
  }

  private addObjects(): void {
    for (const o of this.world.json.objects) {
      const imgs = this.makeObjects([o]);
      if (o.building != null && o.building >= 0) {
        const l = this.byBuilding.get(o.building) ?? [];
        l.push(...imgs);
        this.byBuilding.set(o.building, l);
      }
    }
  }

  /** Sprites/Platzhalter + Schatten fuer eine Objektliste anlegen (Ebene 0 und Stockwerke); gibt die Bilder zurueck. */
  makeObjects(objs: Obj[]): Phaser.GameObjects.Image[] {
    const sc = this.scene;
    const off = SHADOW_OFFSET_M * WORLD_PPM;
    const made: Phaser.GameObjects.Image[] = [];
    for (const o of objs) {
      if (o.angle != null && o.size_m && o.frame == null) {
        made.push(...this.makeVehicle(o)); // Fahrzeug (#93): gedreht, echte Groesse
        continue;
      }
      const fv = o.frame != null ? this.views[o.frame] : null; // gedrehtes Grundstueck: Kinder liegen im Container
      const fw = o.w * T, fh = o.h * T;
      const cx = o.x * T + fw / 2, cy = o.y * T + fh / 2;
      const asset = this.assets.objectFor(o.type, o.id);
      const img = asset ? this.texImage(asset) : null;
      if (asset && img) {
        const sw = asset.entry.width_m ?? img.width, sh = asset.entry.height_m ?? img.height;
        // Sprite-Ausrichtung gegen Footprint pruefen; bei Querformat/Hochformat-Unterschied 90 Grad drehen
        const rot = sw / sh > 1.15 !== fw / fh > 1.15 && Math.abs(sw / sh - 1) > 0.15 && Math.abs(fw / fh - 1) > 0.15;
        const bw = rot ? fh : fw, bh = rot ? fw : fh; // Footprint in Sprite-Ausrichtung
        // Echte Groesse aus dem Manifest, proportional in den Footprint eingepasst (nie gestreckt)
        const hasM = asset.entry.width_m !== undefined && asset.entry.height_m !== undefined;
        const nw = hasM ? sw * WORLD_PPM : bw, nh = hasM ? sh * WORLD_PPM : bh;
        const fit = Math.min(1, bw / nw, bh / nh);
        const dw = nw * fit, dh = nh * fit; // Anzeigegroesse vor Drehung
        const sk = this.shadowKey(asset, img);
        const pad = SHADOW_BLUR_PX * 2;
        const shd = sc.add
          .image(cx, cy, sk)
          .setDisplaySize(dw * (1 + (2 * pad) / img.width), dh * (1 + (2 * pad) / img.height))
          .setAngle(rot ? 90 : 0)
          .setAlpha(SHADOW_ALPHA)
          .setDepth(5);
        const im = sc.add.image(cx, cy, asset.key).setDisplaySize(dw, dh).setAngle(rot ? 90 : 0).setDepth(10);
        made.push(shd, im);
        this.all.push(shd, im);
        if (fv) {
          fv.place(shd, cx, cy, 'shadow');
          shd.x += off; // Schattenversatz bleibt in Weltrichtung (nicht mitgedreht)
          shd.y += off;
          fv.place(im, cx, cy, 'prop');
        } else {
          shd.x += off;
          shd.y += off;
        }
      } else {
        const shd = sc.add
          .image(cx, cy, 'ph-shadow')
          .setDisplaySize(fw * 2, fh * 2) // Textur: Kern 24 von 48 px
          .setAlpha(SHADOW_ALPHA)
          .setDepth(5);
        const special = o.type === 'stairs' ? 'ph-stairs' : o.type === 'elevator' ? 'ph-elev' : null;
        const im = special
          ? sc.add.image(cx, cy, special)
          : sc.add.image(cx, cy, 'ph').setTint(objColor(o));
        // Treppe/Aufzug: Platzhalter-Textur im Hochformat, bei Querformat-Grundflaeche um 90 Grad gedreht
        const landscape = special && fw > fh;
        im.setDisplaySize(landscape ? fh : fw, landscape ? fw : fh).setAngle(landscape ? 90 : 0).setDepth(special ? 9 : 10);
        made.push(shd, im);
        this.all.push(shd, im);
        if (fv) {
          fv.place(shd, cx, cy, 'shadow');
          fv.place(im, cx, cy, 'prop');
        }
        shd.x += off;
        shd.y += off;
      }
    }
    return made;
  }

  /** Fahrzeug (#93): Sprite (Front oben) oder Platzhalter in echter Groesse, um die Mitte der Achsenbox gedreht. */
  private makeVehicle(o: Obj): Phaser.GameObjects.Image[] {
    const sc = this.scene;
    const cx = (o.x + o.w / 2) * T, cy = (o.y + o.h / 2) * T;
    const off = SHADOW_OFFSET_M * WORLD_PPM;
    const [nwm, nlm] = o.size_m!;
    const asset = this.assets.objectFor(o.type, o.id);
    const img = asset ? this.texImage(asset) : null;
    let key: string, dw: number, dh: number;
    if (asset && img) {
      const hasM = asset.entry.width_m !== undefined && asset.entry.height_m !== undefined;
      key = asset.key;
      dw = (hasM ? asset.entry.width_m! : nwm) * WORLD_PPM;
      dh = (hasM ? asset.entry.height_m! : nlm) * WORLD_PPM;
    } else {
      const t = vehicleTexture(sc, o);
      key = t.key;
      dw = t.wm * WORLD_PPM;
      dh = t.lm * WORLD_PPM;
    }
    const shd = sc.add
      .image(cx + off, cy + off, 'ph-shadow')
      .setDisplaySize(dw * 2, dh * 2) // Textur: Kern 24 von 48 px
      .setAngle(o.angle!)
      .setAlpha(SHADOW_ALPHA)
      .setDepth(5);
    const im = sc.add.image(cx, cy, key).setDisplaySize(dw, dh).setAngle(o.angle!).setDepth(10);
    this.all.push(shd, im);
    return [shd, im];
  }

  private addFigure(): void {
    const [px, py] = this.world.json.player_start;
    const pf = this.world.json.player_start_frame;
    const [wx, wy] = pf != null ? this.world.frames[pf].toWorld(px + 1, py + 1) : [px + 1, py + 1];
    const cx = wx * T, cy = wy * T; // Figur belegt 2x2 Kacheln = 0,5 m
    const sc = this.scene;
    const mk = (a: AssetRef | null): FigFrame | null => {
      const img = a ? this.texImage(a) : null;
      if (!a || !img) return null;
      const hm = a.entry.height_m ?? 0.5;
      const wm = a.entry.width_m ?? (hm * img.width) / img.height;
      return {
        key: a.key,
        shadowKey: this.shadowKey(a, img),
        dw: wm * WORLD_PPM,
        dh: hm * WORLD_PPM,
        sw: wm * WORLD_PPM * (1 + (SHADOW_BLUR_PX * 4) / img.width),
        sh: hm * WORLD_PPM * (1 + (SHADOW_BLUR_PX * 4) / img.height),
      };
    };
    const stand = mk(this.assets.player);
    if (stand) {
      this.frames = [stand];
      const walk = mk(this.assets.playerWalk);
      if (walk) this.frames.push(walk);
      this.figShadow = sc.add
        .image(cx, cy, stand.shadowKey)
        .setDisplaySize(stand.sw, stand.sh)
        .setAlpha(SHADOW_ALPHA)
        .setDepth(19);
      this.figure = sc.add.image(cx, cy, stand.key).setDisplaySize(stand.dw, stand.dh).setDepth(20);
    } else {
      this.figure = sc.add.image(cx, cy, 'fig').setDisplaySize(0.5 * WORLD_PPM, 0.5 * WORLD_PPM).setDepth(20);
    }
    this.ring = sc.add.image(cx, cy, 'ring').setDepth(19).setAlpha(0.85);
    this.placeFigure(cx, cy, 0, false, 0);
  }

  /** Figur setzen: Mittelpunkt (Weltpixel), Blickwinkel (rad, 0 = Norden), Schrittwechsel ueber stepPhase. */
  placeFigure(x: number, y: number, rot: number, walking: boolean, stepPhase: number): void {
    const off = SHADOW_OFFSET_M * WORLD_PPM;
    this.figure.setPosition(x, y).setRotation(rot).setVisible(!Props.figureHidden);
    this.ring.setPosition(x, y).setVisible(!Props.figureHidden);
    this.figShadow?.setVisible(!Props.figureHidden);
    if (this.frames.length) {
      const cur = walking && this.frames.length > 1 ? this.frames[Math.floor(stepPhase) & 1] : this.frames[0];
      this.figure.setTexture(cur.key).setDisplaySize(cur.dw, cur.dh);
      this.figShadow?.setTexture(cur.shadowKey).setDisplaySize(cur.sw, cur.sh).setPosition(x + off, y + off).setRotation(rot);
    }
  }

  /** Markierungsring: mindestens ~16 Bildschirmpixel gross. */
  updateRing(zoom: number): void {
    const d = Math.max(1.2 * WORLD_PPM, 16 / zoom);
    this.ring.setDisplaySize(d, d);
  }

  private addRoofs(): void {
    this.roofs.push(...makeRoofs(this.scene, this.world, this.assets, this.views, this.world.json.buildings, this.tag));
  }

  /** Daecher ein-/ausblenden. insideIds: Gebaeude, in denen Zeiger oder Figur stehen. */
  updateRoofs(dtMs: number, closeUp: boolean, insideIds: Set<number>): void {
    const k = 1 - Math.exp(-dtMs / 120);
    for (const r of this.roofs) {
      const target = closeUp || insideIds.has(r.b.id) ? 0 : 1;
      r.alpha += (target - r.alpha) * k;
      if (Math.abs(target - r.alpha) < 0.01) r.alpha = target;
      r.img.setAlpha(r.alpha).setVisible(r.alpha > 0);
    }
  }
}
