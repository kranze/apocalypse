// Mock des Server-Vertrags (?mock=1) zum Testen ohne Python-Server. Kein Spielwissen, nur Schein.
// Ausloeser: Bewegung/Text in "Wohnzimmer" entdeckt eine Leiche; Text mit "hund/komm/folg" laesst den
// Hund folgen; "Bad" ist verschlossen (/api/move -> ok:false); "geh in die <Raum>" bewegt die Figur.
import type { Api, ActResp, Answers, Corpse, DoResp, GameEvent, IdeasResp, Labelled, MoveResp, NewResp, Opt, OptionsResp, Pet, Question, State, Tile, WorldObject } from './api';
import { buildNav, nearestClear } from './nav';
import type { World } from './world';

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const QUESTIONS: Question[] = [
  { key: 'sex', label: 'Geschlecht', kind: 'choice', allow_random: true,
    choices: [{ value: 'weiblich', label: 'weiblich' }, { value: 'maennlich', label: 'männlich' }, { value: 'divers', label: 'divers' }] },
  { key: 'name', label: 'Name', kind: 'text', suggestion: 'Lena H.', suggestions: { weiblich: 'Lena H.', maennlich: 'Jonas H.', divers: 'Alex H.' }, allow_random: true },
  { key: 'beruf', label: 'Beruf', kind: 'choice', allow_random: true,
    choices: [{ value: 'Pflegekraft', label: 'Pflegekraft' }, { value: 'Handwerker', label: 'Handwerker' }, { value: 'Buero', label: 'Bueroangestellte' }] },
  { key: 'kinder', label: 'Kinder', kind: 'children', allow_random: true, group_key: 'kind_groups',
    choices: [{ value: 0, label: 'keine' }, { value: 1, label: '1' }, { value: 2, label: '2' }, { value: 3, label: '3' }],
    group_choices: { '0': [{ value: 'kleinkind', label: 'Kleinkind (1-5)' }, { value: 'schulkind', label: 'Schulkind (6-12)' }] } },
];
const lab = (v: number, names: string[]): Labelled => ({ value: v, label: names[Math.min(names.length - 1, Math.max(0, Math.floor(v * names.length)))] });

export function makeMock(world: World): Api {
  const n = world.n;
  const nav = buildNav(world.json);
  const sb = world.json.buildings[world.json.start_building];
  const roomByName = (s: string) => world.json.rooms.find((r) => sb.rooms.includes(r.id) && r.name.toLowerCase().startsWith(s));
  const roomAt = (t: Tile) => world.room[(t[1] + 1) * n + t[0] + 1]; // Figurmitte
  const centerOf = (rid: number, dx = 0): Tile => {
    const r = world.json.rooms[rid].rects[0];
    const a = nearestClear(nav, r[0] + Math.floor(r[2] / 2) + dx, r[1] + Math.floor(r[3] / 2), 6);
    return a ?? [r[0] + 2, r[1] + 2];
  };
  let s: State | null = null;
  let minutes = 7 * 60 + 12;
  let corpseFound = false;
  let follow = false;
  const opened = new Set<string>();

  const mkCorpse = (): Corpse => ({
    id: 'corpse:1', tile: centerOf(roomByName('wohn')!.id, 3), name: 'Jonas', stage: 3,
    stage_name: 'beginnende Verwesung', visual: 'fresh', covered: false,
  });
  const mkDog = (): Pet => {
    const t: Tile = follow ? [s!.player.tile[0] + 3, s!.player.tile[1] + 1] : centerOf(roomByName('schlaf')!.id, -3);
    return { id: 'pet:1', species: 'hund', name: 'Bello', tile: t, alive: true, following: follow, own: true };
  };
  const view = (): State => {
    const st = JSON.parse(JSON.stringify(s)) as State;
    const m = Math.floor(minutes);
    st.time = { day: Math.floor(m / 1440), clock: `${String(Math.floor((m % 1440) / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`, minutes: m };
    const k = Math.min(0.9, (m - 432) / 1500);
    st.status.hunger = lab(k, ['satt', 'leicht hungrig', 'hungrig', 'sehr hungrig']);
    st.status.thirst = lab(k * 1.2, ['nicht durstig', 'durstig', 'sehr durstig']);
    st.corpses = corpseFound ? [mkCorpse()] : [];
    st.pets = [mkDog()];
    return st;
  };
  const setNode = (rid: number): void => {
    s!.player.node = `r${rid}`;
    s!.player.node_name = world.json.rooms[rid].name;
  };
  const discover = (rid: number): GameEvent[] => {
    if (rid === roomByName('wohn')!.id && !corpseFound) {
      corpseFound = true;
      return [{ kind: 'discovery', text: 'Auf dem Boden liegt ein Mensch. Es ist Jonas.' }];
    }
    return [];
  };

  return {
    mock: true,
    async options() {
      await sleep(120);
      return { questions: QUESTIONS };
    },
    async preview(a: Answers) {
      await sleep(120);
      return { summary_rows: [{ label: 'Name', text: String(a.name || 'Lena Hofmann'), keys: ['sex', 'name'] }, { label: 'Beruf', text: String(a.beruf || 'Pflegekraft'), keys: ['beruf'] }] };
    },
    async newGame(_seed, a): Promise<NewResp> {
      await sleep(250);
      const answers = a ?? {};
      minutes = 7 * 60 + 12;
      corpseFound = false;
      follow = false;
      const start: Tile = [world.json.player_start[0], world.json.player_start[1]];
      s = {
        seed: 42,
        time: { day: 0, clock: '07:12', minutes },
        player: { node: 'r87', node_name: 'Schlafzimmer', tile: start, alive: true },
        status: { hunger: { label: 'satt', value: 0.9 }, thirst: { label: 'kein Durst', value: 0.9 }, fatigue: { label: 'wach', value: 0.9 },
          mood: { label: 'ruhig', value: 0.5 }, health: { label: 'gesund', value: 1 }, illness: null,
          load_kg: 3.2, capacity_kg: 17, power: true, water: true, indoor_temp_c: 20.1 },
        profile: { name: String(answers.name || 'Lena Hofmann'), age: 34, beruf: String(answers.beruf || 'Pflegekraft'), wohnort: 'Kleinstadt' },
        corpses: [], pets: [], inventory: [{ id: 'flashlight', item: 'Taschenlampe', qty: 1, unit_kg: 0.3, mass_kg: 0.3 }], log_tail: [],
      };
      setNode(87);
      return { narration: 'Du wachst auf. Das Haus ist still. Zu still. (Mock)', state: view() };
    },
    async state() {
      if (!s) throw new Error('keine Sitzung');
      return view();
    },
    async act(text): Promise<ActResp> {
      if (!s) throw new Error('keine Sitzung');
      await sleep(900); // LLM-Latenz simulieren
      const t = text.toLowerCase();
      const events: GameEvent[] = [];
      let narr = `Du ueberlegst: "${text}". Nichts Besonderes passiert.`;
      minutes += 5;
      if (/hund|komm|folg|bello/.test(t)) {
        follow = true;
        narr = 'Bello hebt den Kopf, trottet zu dir und bleibt dicht an deinem Bein.';
        events.push({ kind: 'pet', text: 'Bello folgt dir.' });
      }
      const key = ['kueche', 'küche', 'wohn', 'bad', 'schlaf', 'flur'].find((k) => t.includes(k));
      if (key && /geh|lauf|renn/.test(t)) {
        const room = roomByName(key.replace('ü', 'ue'));
        if (room && room.name !== 'Bad') {
          s.player.tile = centerOf(room.id);
          setNode(room.id);
          narr = `Du gehst in den Raum: ${room.name}.`;
          events.push({ kind: 'travel', text: `-> ${room.name}` }, ...discover(room.id));
          minutes += 2;
        } else narr = 'Die Tuer ist verschlossen.';
      }
      s.log_tail.push(`${view().time.clock} ${narr}`);
      return { narration: narr, events, state: view() };
    },
    async objects() {
      // Behaelter des Starthauses (nur Schein: gleiche Typen wie der Server, Ziel-IDs o<id>)
      const objs: WorldObject[] = world.json.objects
        .filter((o) => o.building === world.json.start_building && o.loot_tag)
        .map((o) => ({
          ref: { kind: 'container', id: `o${o.id}` }, name: o.type.replace(/_/g, ' '), node: null, node_name: null,
          rect: [o.x, o.y, o.w, o.h] as [number, number, number, number], tile: [o.x, o.y] as Tile, here: false,
          state: opened.has(`o${o.id}`) ? 'durchsucht' : 'ungeöffnet',
        }));
      if (corpseFound) objs.push({ ref: { kind: 'corpse', id: 'corpse:1' }, name: 'Leiche: Jonas', node: 'r90', node_name: 'Wohnzimmer', rect: null, tile: mkCorpse().tile, here: false, state: 'unberührt' });
      objs.push({ ref: { kind: 'pet', id: 'pet:1' }, name: 'Bello (Hund)', node: 'r87', node_name: 'Schlafzimmer', rect: null, tile: mkDog().tile ?? null, here: false });
      return { objects: objs };
    },
    async interactOptions(ref, withItem): Promise<OptionsResp> {
      await sleep(150);
      const name = ref.kind === 'container' ? ref.id : ref.kind;
      const o: Opt[] = [];
      if (ref.kind === 'container') {
        o.push({ option_id: `${ref.kind}/${ref.id}/open`, label: `${name} durchsuchen`, group: 'Aktion', minutes: 4, available: !opened.has(ref.id), reason: opened.has(ref.id) ? 'Schon durchsucht' : null, uses: [], needs: [], idea: false });
        o.push({ option_id: `${ref.kind}/${ref.id}/force`, label: 'Aufbrechen', group: 'Aktion', minutes: 6, available: false, reason: 'Dafür fehlt ein Werkzeug – Brecheisen würde helfen', uses: [], needs: ['Brecheisen'], idea: false });
      } else {
        o.push({ option_id: `${ref.kind}/${ref.id}/look`, label: 'Genau hinsehen', group: 'Aktion', minutes: 1, available: true, reason: null, uses: withItem ? [{ item: withItem, name: withItem }] : [], needs: [], idea: false });
      }
      return { ref, name, with_item: withItem ? { item: withItem, name: withItem } : null, options: o, prefix: `${name}: `, note: null };
    },
    async interactIdeas(ref): Promise<IdeasResp> {
      await sleep(600);
      return { ref, proposed: 2, dropped: 1, note: null, options: [{ option_id: `${ref.kind}/${ref.id}/idea.1`, label: 'Gründlich nachsehen (Mock-Idee)', group: 'Idee', minutes: 5, available: true, reason: null, uses: [], needs: [], idea: true }] };
    },
    async interactDo(optionId): Promise<DoResp> {
      await sleep(300);
      minutes += 5;
      const id = optionId.split('/')[1];
      if (optionId.endsWith('/open')) opened.add(id);
      return { ok: true, reason: null, narration: `Du tust es (Mock): ${optionId}`, events: [], state: view() };
    },
    async move(tile): Promise<MoveResp> {
      if (!s) throw new Error('keine Sitzung');
      await sleep(150);
      const rid = roomAt(tile);
      if (rid >= 0 && world.json.rooms[rid].name === 'Bad') {
        return { ok: false, narration: 'Die Badtuer klemmt und ist verschlossen.', events: [{ kind: 'info', text: 'Verschlossen.' }], state: view() };
      }
      const events: GameEvent[] = [];
      if (rid >= 0 && s.player.node !== `r${rid}`) {
        setNode(rid);
        minutes += 1;
        events.push({ kind: 'travel', text: `-> ${world.json.rooms[rid].name}` }, ...discover(rid));
      }
      s.player.tile = [tile[0], tile[1]];
      return { ok: true, narration: events.some((e) => e.kind === 'discovery') ? 'Du erstarrst.' : null, events, state: view() };
    },
  };
}
