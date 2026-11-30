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

export type FrameLayer = 'ground' | 'shadow' | 'prop' | 'roof';
const DEPTH: Record<FrameLayer, number> = { ground: 0.5, shadow: 5, prop: 10, roof: 50 };

export class FrameView {
  readonly terrain: Terrain;

  constructor(scene: Phaser.Scene, world: World, assets: AssetIndex, readonly fr: FrameData) {
    this.terrain = new Terrain(
      scene,
      world,
      assets,
      { w: fr.w, h: fr.h, ground: fr.ground, struct: fr.struct, bld: fr.bld },
      { place: (img, x, y) => this.place(img, x, y, 'ground'), keyPrefix: `frame${fr.id}`, transparent: true },
    );
    this.terrain.buildAll();
  }

  /** Lokale Pixel (Kachel * 8) -> Weltpixel. */
  toWorldPx(lx: number, ly: number): [number, number] {
    const [wx, wy] = this.fr.toWorld(lx / T, ly / T);
    return [wx * T, wy * T];
  }

  /** Image an lokale Pixelposition setzen: Weltposition, Frame-Drehung (zusaetzlich zur eigenen) und Tiefe. */
  place(img: Phaser.GameObjects.Image, lx: number, ly: number, layer: FrameLayer): void {
    const [wx, wy] = this.toWorldPx(lx, ly);
    img.setPosition(wx, wy).setRotation(img.rotation + this.fr.rad).setDepth(DEPTH[layer]);
  }
}
