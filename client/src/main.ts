import Phaser from 'phaser';
import { loadAssetIndex, type AssetIndex } from './assets';
import { WorldScene } from './scene';
import { World, type WorldJson } from './world';

class BootScene extends Phaser.Scene {
  constructor(private world: World, private assets: AssetIndex) {
    super('boot');
  }

  preload(): void {
    const failed = new Set<string>();
    this.load.on(Phaser.Loader.Events.FILE_LOAD_ERROR, (f: Phaser.Loader.File) => failed.add(f.key));
    for (const a of this.assets.all()) this.load.image(a.key, a.url);
    this.load.once(Phaser.Loader.Events.COMPLETE, () => this.assets.drop(failed));
  }

  create(): void {
    this.scene.add('world', new WorldScene(this.world, this.assets), true);
    this.scene.stop();
  }
}

async function main(): Promise<void> {
  const base = import.meta.env.BASE_URL;
  const res = await fetch(`${base}data/start_area.json`);
  const text = await res.text();
  if (!res.ok || text.trimStart().startsWith('<')) {
    document.getElementById('hud')!.textContent =
      'Keine Weltdaten gefunden. Bitte "npm run worldgen" ausfuehren (siehe client/README.md).';
    return;
  }
  const world = new World(JSON.parse(text) as WorldJson);
  const assets = await loadAssetIndex();
  new Phaser.Game({
    type: Phaser.AUTO,
    parent: 'game',
    backgroundColor: '#15171c',
    scale: { mode: Phaser.Scale.RESIZE, width: window.innerWidth, height: window.innerHeight },
    scene: new BootScene(world, assets),
  });
}

void main();
