// Darstellung eines gedrehten Grundstuecks (Frame, #76).
// Bewusst OHNE Phaser-Container: Jedes Kind (Boden-Chunk, Schatten, Objekt, Dach) ist ein normales
// Szenen-Image; seine Weltposition und Drehung werden hier aus der Frame-Transformation berechnet
// (welt = origin + R(angle) * lokal). Tests im Browser zeigten bei rotierten Containern mit vielen
// Kindern unvollstaendig gezeichnete Bilder; so entfaellt das Problem und Tiefen bleiben global
// (Boden 0.5 ueber dem Welt-Terrain, Schatten 5, Objekte 10, Daecher 50; Figuren dazwischen).
import Phaser from 'phaser';
import type { AssetIndex } from './assets';
import type { FrameData } from './frames';
import { Terrain } from './terrain';
import type { World } from './world';

const T = 8; // Weltpixel pro Kachel
const SMALL_TILES = 1600; // Frames bis zu dieser Flaeche immer voll aufgeloest

export type FrameLayer = 'ground' | 'shadow' | 'prop' | 'roof';
const DEPTH: Record<FrameLayer, number> = { ground: 0.5, shadow: 5, prop: 10, roof: 50 };

export class FrameView {
  readonly terrain: Terrain;
  /** Hex-Welt (#90): Versatz (Weltpixel) der Zelle gegenueber der aktiven; Teil von `place`. */
  off = { x: 0, y: 0 };
  built = false;

  /** `lazy`: Boden erst bei `ensureBuilt()` zeichnen (Nachbarzellen: nur sichtbare Frames); `prefix` macht die Texturen je Zelle eindeutig. */
  constructor(scene: Phaser.Scene, world: World, assets: AssetIndex, readonly fr: FrameData, prefix = '', lazy = false) {
    this.terrain = new Terrain(
      scene,
      world,
      assets,
      { w: fr.w, h: fr.h, ground: fr.ground, struct: fr.struct, bld: fr.bld },
      { place: (img, x, y) => this.place(img, x, y, 'ground'), keyPrefix: `${prefix}frame${fr.id}`, transparent: true },
    );
    // Viele Frames (#81): grosse Frames zunaechst grob (8 px/Kachel), voll aufgeloest nur, solange die Figur drin steht
    this.lod = fr.w * fr.h <= SMALL_TILES ? 0 : 1;
    if (!lazy) this.ensureBuilt();
  }

  ensureBuilt(): void {
    if (this.built) return;
    this.built = true;
    this.terrain.buildAll(this.lod);
  }

  /** Umschliessendes Rechteck (Weltpixel, ohne Zellversatz). */
  bounds(): { x0: number; y0: number; x1: number; y1: number } {
    const T8 = 8;
    const c = [this.toWorldPx(0, 0), this.toWorldPx(this.fr.w * T8, 0), this.toWorldPx(0, this.fr.h * T8), this.toWorldPx(this.fr.w * T8, this.fr.h * T8)];
    return { x0: Math.min(...c.map((p) => p[0])), y0: Math.min(...c.map((p) => p[1])), x1: Math.max(...c.map((p) => p[0])), y1: Math.max(...c.map((p) => p[1])) };
  }

  /** Zelle verschieben: Versatz und vorhandene Bilder um (dx, dy) Weltpixel. */
  shift(dx: number, dy: number): void {
    this.off = { x: this.off.x + dx, y: this.off.y + dy };
    this.terrain.moveImages(dx, dy);
  }

  destroy(): void {
    this.terrain.destroy();
    this.built = false;
  }

  private lod = 0;

  /** Aufloesung an den Fokus koppeln: hohe Detailstufe fuer den Frame der Figur. */
  focus(on: boolean): void {
    if (!this.built) return;
    const want = on || this.fr.w * this.fr.h <= SMALL_TILES ? 0 : 1;
    if (want === this.lod) return;
    this.lod = want;
    this.terrain.rebuildAll(want);
  }

  /** Lokale Pixel (Kachel * 8) -> Weltpixel. */
  toWorldPx(lx: number, ly: number): [number, number] {
    const [wx, wy] = this.fr.toWorld(lx / T, ly / T);
    return [wx * T, wy * T];
  }

  /** Image an lokale Pixelposition setzen: Weltposition, Frame-Drehung (zusaetzlich zur eigenen) und Tiefe. */
  place(img: Phaser.GameObjects.Image, lx: number, ly: number, layer: FrameLayer): void {
    const [wx, wy] = this.toWorldPx(lx, ly);
    img.setPosition(wx + this.off.x, wy + this.off.y).setRotation(img.rotation + this.fr.rad).setDepth(DEPTH[layer]);
  }
}
