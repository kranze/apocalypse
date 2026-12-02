// Mock des Server-Vertrags (?mock=1) zum Testen ohne Python-Server. Kein Spielwissen, nur Schein.
// Ausloeser: Bewegung/Text in "Wohnzimmer" entdeckt eine Leiche; Text mit "hund/komm/folg" laesst den
// Hund folgen; "Bad" ist verschlossen (/api/move -> ok:false); "geh in die <Raum>" bewegt die Figur.
import type { Api, ActResp, Phone, PhoneAppId, PhoneContent, PhoneResp, Answers, Corpse, DoResp, GameEvent, IdeasResp, Labelled, MoveResp, NewResp, Opt, OptionsResp, Pet, Question, State, Tile, WorldObject } from './api';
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
  // ---- Handy (Schein): Akku, ein paar Nachrichten, ein Feed; Handlungen kosten Zeit und Akku wie im Server
  let battery = 80;
  let flash = false;
  let msgSeen = false;
  let feedSeen = false;
  let newsSeen = false;
  const myPosts: { idx: number; clock: string; day: number; text: string; channels: string[] }[] = [];
  const calls: { idx: number; clock: string; day: number; target: string; name: string; kind: string; text: string }[] = [];
  const clockNow = (): string => `${String(Math.floor((minutes % 1440) / 60)).padStart(2, '0')}:${String(Math.floor(minutes % 60)).padStart(2, '0')}`;
  const CHANNELS = [{ id: 'nachbarschaft', name: 'Nachbarschaftsforum' }, { id: 'regional', name: 'Regionalforum' }, { id: 'ueberregional', name: 'Überregionaler Feed' }, { id: 'international', name: 'International' }];
  const APP_NAMES: Record<PhoneAppId, string> = { messages: 'Nachrichten', calls: 'Telefon', social: 'Social', contacts: 'Kontakte', news: 'News', flashlight: 'Taschenlampe', settings: 'Einstellungen' };
  const phoneView = (): Phone => ({
    available: battery >= 3, reason: battery >= 3 ? null : 'Der Akku des Handys ist leer.', reason_code: battery >= 3 ? null : 'battery_empty',
    battery_pct: Math.round(battery), charging: false, clock: clockNow(), day: Math.floor(minutes / 1440), flashlight: flash,
    network: { mobile: 0.6, internet: 0.9, wifi: true, online: true, bars: 4, label: 'WLAN verbunden' },
    apps: (Object.keys(APP_NAMES) as PhoneAppId[]).map((id) => ({ id, name: APP_NAMES[id], badge: id === 'messages' && !msgSeen ? 2 : id === 'social' && !feedSeen ? 3 : 0 })),
    unread: { messages: msgSeen ? 0 : 2, social: feedSeen ? 0 : 3 }, can_charge: true, can_charge_reason: null,
  });
  const phoneContent = (app: PhoneAppId): PhoneContent => {
    if (app === 'messages') return { threads: msgSeen ? [{ from: 'Mama', kategorie: 'familie', messages: [{ id: 'f0', wann: 'gestern 21:40', text: 'Schlaf gut, mein Schatz.' }] }, { from: 'Chefin', kategorie: 'arbeit', messages: [{ id: 'a0', wann: 'gestern 17:40', text: 'Schönen Feierabend.' }] }] : [], unread: msgSeen ? 0 : 2 };
    if (app === 'calls') return { contacts: [{ target: 'emergency', name: 'Notruf' }, { target: 'family:Mama', name: 'Mama', ...(msgSeen ? { last_message: { wann: 'gestern 21:40', text: 'Schlaf gut, mein Schatz.' } } : {}) }], calls: [...calls].reverse(), last_call: calls[calls.length - 1] ?? null };
    if (app === 'social') return { channels: CHANNELS, feed: feedSeen ? [{ id: 'p1', sid: 's1', von: 'Ingrid M. (38 km Richtung Osten)', kind: 'post', kanal: 'Regionalforum', channel: 'regional', wann: 'vor 2 Stunden', clock: '05:10', day: 0, text: 'Seit heute Morgen ist es so still. Ist noch jemand da?', bitte: { id: 'req:s1', art: 'melden', frist: 'bis 18:00', stand: 'offen', sid: 's1' } }] : [], my_posts: myPosts, my_answers: [], profiles: [], reply_targets: feedSeen ? [{ sid: 's1', name: 'Ingrid M.' }] : [], post_kinds: ['lebenszeichen', 'suche', 'hilfe_angebot', 'frage_lage'], max_text: 600, online: true };
    if (app === 'news') return { items: newsSeen ? [{ id: 'n1', source: 'Sportticker (automatisch)', title: 'Liveticker abgebrochen', text: 'Der Liveticker bricht mitten in der Halbzeit ab.', clock: '06:50', day: 0 }] : [], online: true };
    if (app === 'settings') return { battery_pct: Math.round(battery), hours_active: +(battery / 30).toFixed(1), hours_standby: Math.round(battery / 0.4), charge_per_hour_pct: 50, can_charge: true, charge_options: [15, 30, 60, 120] };
    return { on: flash, note: 'Nur Anzeige' };
  };
  const phoneResp = (ok: boolean, reason: string | null, mins: number, dBat: number, narration: string, app: PhoneAppId): PhoneResp => ({
    ok, reason, minutes: mins, battery_delta_pct: dBat, narration, events: [], phone: phoneView(), state: view(), content: phoneView().available ? phoneContent(app) : null,
  });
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
        // Zeit & Natur (#96): feste Werte fuer die Offline-Ansicht (Morgensonne aus Suedost, leichte Bewoelkung)
        date: { month: 5, day: 15, doy: 135, text: '15.05.' },
        sun: { az: 112, el: 22, sunrise: '05:30', sunset: '20:30', day_length_h: 15, phase: 'tag' },
        weather: { kind: 'cloudy', label: 'bewoelkt', temp_c: 14, wind_dir: 270, wind_ms: 3, precip_mm_h: 0, precip_kind: null, cloud: 0.5, pv_factor: 0.9, rain_collect_l_m2_h: 0 },
        light: { outdoor: 0.9, here: 0.9, dark: false },
        ground: { snow_cm: 0, wet: 0, walk_factor: 1 },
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
    async phone() {
      if (!s) throw new Error('keine Sitzung');
      return phoneView();
    },
    async phoneOpen(app) {
      if (!s) throw new Error('keine Sitzung');
      return phoneResp(phoneView().available, phoneView().reason, 0, 0, '', app);
    },
    async phoneAct(app, action, params = {}) {
      if (!s) throw new Error('keine Sitzung');
      await sleep(250);
      if (action === 'charge') {
        const m = Number(params.minutes ?? 60);
        minutes += m;
        battery = Math.min(100, battery + m * 0.83);
        return phoneResp(true, null, m, m * 0.83, 'Das Handy lädt.', 'settings');
      }
      if (battery < 3) return phoneResp(false, 'Der Akku des Handys ist leer.', 0, 0, 'Der Akku des Handys ist leer.', app);
      if (action === 'toggle') {
        flash = !!params.on;
        return phoneResp(true, null, 0, 0, `Du schaltest die Taschenlampe ${flash ? 'an' : 'aus'}.`, 'flashlight');
      }
      if (app === 'messages') msgSeen = true;
      if (app === 'social' && action === 'read') feedSeen = true;
      if (app === 'news') newsSeen = true;
      let mins = app === 'messages' ? 1.5 : 3;
      let narr = 'Du schaust aufs Handy (Mock).';
      if (app === 'calls') {
        const who = String(params.contact ?? params.number ?? '');
        calls.push({ idx: calls.length, clock: clockNow(), day: 0, target: who, name: who === 'family:Mama' ? 'Mama' : who === 'emergency' ? 'Notruf' : who, kind: 'freizeichen', text: 'Es klingelt. Und klingelt. Niemand nimmt ab.' });
        narr = 'Es klingelt. Und klingelt. Niemand nimmt ab.';
      }
      if (app === 'social' && action === 'post') {
        const chs = (params.channels as string[]) ?? [];
        mins = 3 + chs.length - 1;
        myPosts.push({ idx: myPosts.length, clock: clockNow(), day: 0, text: String(params.text ?? ''), channels: chs.map((c) => CHANNELS.find((x) => x.id === c)?.name ?? c) });
        narr = `Du schreibst: „${params.text}“`;
      }
      if (app === 'social' && action === 'reply') narr = `Du schreibst: „${params.text ?? params.answer}“`;
      minutes += mins;
      battery = Math.max(0, battery - mins * 0.5);
      return phoneResp(true, null, mins, -mins * 0.5, narr, app);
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
