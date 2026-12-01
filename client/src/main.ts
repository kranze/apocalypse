import Phaser from 'phaser';
import { realApi, type Api, type GameEvent, type State } from './api';
import { Interact } from './interact';
import { PhoneOverlay } from './phone';
import { loadAssetIndex, type AssetIndex } from './assets';
import { Creation } from './creation';
import { makeMock } from './mock';
import { GameUI } from './ui';
import { WorldScene } from './scene';
import { World, type WorldJson } from './world';
import { loadWorldJson, RESUME_KEY } from './cells';

class BootScene extends Phaser.Scene {
  constructor(private world: World, private assets: AssetIndex, private onReady: (s: WorldScene) => void) {
    super('boot');
  }

  preload(): void {
    const failed = new Set<string>();
    this.load.on(Phaser.Loader.Events.FILE_LOAD_ERROR, (f: Phaser.Loader.File) => failed.add(f.key));
    for (const a of this.assets.all()) this.load.image(a.key, a.url);
    this.load.once(Phaser.Loader.Events.COMPLETE, () => this.assets.drop(failed));
  }

  create(): void {
    const ws = new WorldScene(this.world, this.assets);
    this.scene.add('world', ws, true);
    this.onReady(ws);
    this.scene.stop();
  }
}

async function main(): Promise<void> {
  const base = import.meta.env.BASE_URL;
  // Einzel-Ausschnitt: data/start_area.json; Hex-Welt (#88): Detail der Zelle der Figur (GET /api/cell/<id>)
  const loaded = await loadWorldJson(base);
  if (!loaded) {
    document.getElementById('hud')!.textContent =
      'Keine Weltdaten gefunden. Bitte "npm run worldgen" ausführen (siehe client/README.md).';
    return;
  }
  const world = new World(loaded.json as WorldJson);
  const cellId = loaded.cell; // angezeigte Zelle (null = Einzel-Ausschnitt)
  const assets = await loadAssetIndex();
  const api: Api = new URLSearchParams(location.search).get('mock') === '1' ? makeMock(world) : realApi;
  const sceneReady = new Promise<WorldScene>((resolve) => {
    new Phaser.Game({
      type: Phaser.AUTO,
      parent: 'game',
      backgroundColor: '#15171c',
      scale: { mode: Phaser.Scale.RESIZE, width: window.innerWidth, height: window.innerHeight },
      scene: new BootScene(world, assets, resolve),
    });
  });
  const scene = await sceneReady;

  // Ohne Server: reiner Kartenbetrachter
  let online = true;
  try {
    await api.options();
  } catch {
    online = false;
  }
  const hud = document.getElementById('hud')!;
  if (!online) {
    const n = document.createElement('div');
    n.className = 'notice';
    n.textContent = 'Server nicht erreichbar – nur Kartenansicht';
    n.style.top = '40px';
    document.body.append(n);
    return;
  }

  let lock: Promise<unknown> = Promise.resolve(); // Zuege laufen nacheinander (Server ist Single-Player)
  const queue = <T,>(fn: () => Promise<T>): Promise<T> => {
    const p = lock.then(fn, fn);
    lock = p.catch(() => undefined);
    return p;
  };
  const show = (events: GameEvent[]) => events.forEach((e) => ui.event(e));
  const refresh = (st: State) => {
    // Hex-Welt: ist die Figur in eine andere Zelle gewechselt, deren Detail laden (Seite neu, Sitzung laeuft weiter)
    if (cellId && st.player.cell && st.player.cell !== cellId) {
      try {
        sessionStorage.setItem(RESUME_KEY, '1');
      } catch {
        /* ohne Speicher: Weiterspielen-Dialog */
      }
      location.reload();
      return;
    }
    ui.setState(st);
    scene.setEntities(st.corpses, st.pets);
    interact.setInventory(st.inventory);
    void loadObjects();
    void loadPhone();
  };
  // Klickbare Objekte (#73): Liste nach jeder Zustandsaenderung neu holen (Leichen entdeckt, Behaelter geoeffnet ...)
  let objSeq = 0;
  const loadObjects = async () => {
    const mine = ++objSeq;
    try {
      const r = await api.objects();
      if (mine === objSeq) scene.setObjects(r.objects);
    } catch {
      /* ohne Objektliste bleibt der Boden-Klick */
    }
  };

  // Handy (#75): Zustand (Akku, Netz, Ungelesenes) nach jeder Zustandsaenderung neu holen
  let phSeq = 0;
  const loadPhone = async () => {
    const mine = ++phSeq;
    try {
      const p = await api.phone();
      if (mine !== phSeq) return;
      ui.setPhone(p);
      phone.setPhone(p);
    } catch {
      /* ohne Handy-Zustand bleibt der Knopf wie er ist */
    }
  };

  const ui = new GameUI({
    onFocus: (f) => scene.setKeyboard(!f && !phone.isOpen()),
    onInventory: () => interact.togglePanel(),
    onPhone: () => phone.toggle(),
    onNewGame: () => {
      ui.hide();
      interact.reset();
      phone.reset();
      scene.setObjects([]);
      hud.style.display = '';
      void creation.open();
    },
    onSubmit: (t) => {
      ui.you(t);
      ui.busy(true);
      void queue(async () => {
        try {
          const r = await api.act(t);
          ui.busy(false);
          ui.narrate(r.narration);
          show(r.events);
          refresh(r.state);
          scene.walkToTile(r.state.player.tile, r.state.player.frame ?? null, r.state.player.level ?? 0); // vom Sim-Kern bewegt: mit Wegfindung hinlaufen
        } catch (e) {
          ui.busy(false);
          ui.system(`Fehler: ${(e as Error).message}`);
        }
      });
    },
  });

  const interact = new Interact(
    {
      api,
      walkTo: (o, done) => scene.walkToObject(o, done),
      run: (optionId, label) => {
        ui.you(label);
        ui.busy(true);
        void queue(async () => {
          try {
            const r = await api.interactDo(optionId);
            ui.busy(false);
            if (r.ok) ui.narrate(r.narration);
            else ui.system(r.narration);
            show(r.events);
            refresh(r.state);
            scene.walkToTile(r.state.player.tile, r.state.player.frame ?? null, r.state.player.level ?? 0); // vom Sim-Kern bewegt: mit Wegfindung hinlaufen
          } catch (e) {
            ui.busy(false);
            ui.system(`Fehler: ${(e as Error).message}`);
          }
        });
      },
      prefill: (text) => ui.prefill(text),
      useMode: (label) => scene.setUseMode(label),
    },
    ui.root,
  );
  const phone = new PhoneOverlay(
    {
      api,
      // Jede Handy-Handlung ist ein Sim-Kern-Zug: Zug-Warteschlange, Erzaehlung ins Protokoll, Zustand neu
      act: (app, action, params) =>
        queue(async () => {
          const r = await api.phoneAct(app, action, params);
          if (r.narration) {
            if (r.ok) ui.narrate(r.narration);
            else ui.system(r.narration);
          }
          show(r.events);
          refresh(r.state);
          return r;
        }),
      setKeyboard: (on) => scene.setKeyboard(on),
      onToggle: () => undefined,
    },
    ui.root,
  );
  scene.setObjectHandler((o, x, y) => interact.open(o, x, y));
  scene.onGround = () => {
    interact.closeMenu();
    interact.cancelUse();
  };

  const begin = (st: State, narration: string | null) => {
    creation.close();
    ui.clear();
    ui.show();
    hud.style.display = 'none';
    scene.teleport(st.player.tile, st.player.frame ?? null, st.player.level ?? 0);
    refresh(st);
    if (narration) ui.narrate(narration);
    else st.log_tail.forEach((l) => ui.system(l));
    ui.focusInput();
  };
  scene.onVoidClick = cellId
    ? (tile) =>
        void queue(async () => {
          try {
            const r = await api.move(tile, null, 0, cellId); // Server rechnet die Kachel in die Nachbarzelle um
            if (r.narration) ui.narrate(r.narration);
            show(r.events);
            refresh(r.state);
          } catch (e) {
            ui.system(`Fehler: ${(e as Error).message}`);
          }
        })
    : null;
  scene.enableSync((tile, frame, level) =>
    queue(async () => {
      const r = await api.move(tile, frame, level, cellId);
      if (r.narration) ui.narrate(r.narration);
      show(r.events);
      refresh(r.state);
      return { ok: r.ok, tile: r.state.player.tile, frame: r.state.player.frame ?? null, level: r.state.player.level ?? 0 };
    }),
  );
  const creation = new Creation(api, async (answers) => {
    const r = await api.newGame(world.json.seed, answers);
    begin(r.state, r.narration);
  });

  // Läuft auf dem Server noch eine Sitzung? Dann Weiterspielen (Figur auf state.player.tile, Leichen und
  // Tiere aus dem State) oder Neues Spiel anbieten; sonst direkt die Charaktererstellung.
  let running: State | null = null;
  try {
    running = await api.state();
  } catch {
    running = null;
  }
  let autoResume = false;
  try {
    autoResume = sessionStorage.getItem(RESUME_KEY) === '1';
    sessionStorage.removeItem(RESUME_KEY);
  } catch {
    /* kein Speicher */
  }
  if (running && autoResume) {
    begin(running, null); // Zellwechsel: ohne Dialog weiterspielen
  } else if (running) {
    const st = running;
    creation.offerResume(
      st,
      () => {
        // Zustand frisch holen: zwischen Laden und Klick kann der Server weitergelaufen sein
        void queue(async () => begin(await api.state().catch(() => st), null)).catch((e) => ui.system(`Fehler: ${(e as Error).message}`));
      },
      () => void creation.open(),
    );
  } else void creation.open();
}

void main();
