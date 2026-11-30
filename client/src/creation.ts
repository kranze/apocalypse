// Charaktererstellung (HTML-Overlay): Fragen aus GET /api/profile/options, Zusammenfassung ueber
// POST /api/profile/preview, "Los" -> POST /api/new. Der Client rendert nur und schickt genau die
// Options-Werte des Servers. Ein fehlender Schluessel bedeutet "Zufall": der Server wuerfelt
// (deterministisch je Seed + "reroll") und liefert die Vorschau, die die einzige Wahrheit fuer die
// Zusammenfassung ist (Name passt zum Geschlecht, Familie mit Namen usw.).
import type { Answers, Api, Choice, Preview, Question, State } from './api';

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

const TITLE = 'Die erste Woche';
const newRoll = () => 1 + Math.floor(Math.random() * 1_000_000);

export class Creation {
  private root = el('div', 'creation hidden');
  private card = el('div', 'card');
  private questions: Question[] = [];
  private answers: Answers = {};
  private flow: Question[] = []; // aktuell durchlaufene Fragen (alle oder die hinter einer Zusammenfassungs-Zeile)
  private idx = 0;
  private roll = 0; // 0 = Standard-Zufall des Seeds, sonst "neu gewuerfelt"

  constructor(private api: Api, private onStart: (answers: Answers) => Promise<void>) {
    this.root.append(this.card);
    for (const t of ['keydown', 'keyup'] as const) this.root.addEventListener(t, (e) => e.stopPropagation());
    document.body.append(this.root);
  }

  async open(): Promise<void> {
    this.root.classList.remove('hidden');
    this.card.replaceChildren(el('h1', undefined, TITLE), el('p', 'help', 'Lade Fragen …'));
    try {
      this.questions = (await this.api.options()).questions;
    } catch (e) {
      this.card.replaceChildren(el('h1', undefined, TITLE), el('p', 'err', `Fragen konnten nicht geladen werden: ${(e as Error).message}`));
      return;
    }
    this.answers = {};
    this.roll = 0;
    this.renderIntro();
  }

  close(): void {
    this.root.classList.add('hidden');
  }

  /** Beim Laden: der Server hat noch eine Sitzung. */
  offerResume(st: State, onResume: () => void, onNew: () => void): void {
    this.root.classList.remove('hidden');
    const go = el('button', 'btn primary', 'Weiterspielen');
    go.onclick = onResume;
    const nw = el('button', 'btn', 'Neues Spiel');
    nw.onclick = onNew;
    const nav = el('div', 'nav');
    nav.append(go, nw);
    this.card.replaceChildren(
      el('h1', undefined, TITLE),
      el('p', 'help', `Es läuft noch ein Spiel: ${st.profile?.name ?? 'Spielfigur'}, Tag ${st.time.day + 1}, ${st.time.clock} Uhr.`),
      nav,
    );
  }

  private renderIntro(): void {
    const start = el('button', 'btn primary', 'Eigene Figur erstellen');
    start.onclick = () => this.startFlow(this.questions);
    const rnd = el('button', 'btn', 'Alles zufällig');
    rnd.onclick = () => this.allRandom();
    const nav = el('div', 'nav');
    nav.append(start, rnd);
    this.card.replaceChildren(el('h1', undefined, TITLE), el('p', 'help', 'Wer bist du?'), nav);
  }

  private startFlow(qs: Question[]): void {
    this.flow = qs;
    this.idx = 0;
    this.renderQuestion();
  }

  private allRandom(): void {
    this.answers = {};
    this.roll = newRoll();
    void this.renderSummary();
  }

  /** Antworten fuer den Server: nur gesetzte Werte; Zufall = Schluessel fehlt. */
  private payload(): Answers {
    const a: Answers = { ...this.answers };
    if (this.roll) a.reroll = this.roll;
    return a;
  }

  private chosenSex(): string | undefined {
    const v = this.answers.sex;
    return typeof v === 'string' ? v : undefined;
  }

  private renderQuestion(): void {
    const q = this.flow[this.idx];
    if (!q) return void this.renderSummary();
    const last = this.idx === this.flow.length - 1;
    const body = el('div');
    const err = el('p', 'err');
    const randomNote = el('p', 'help');

    const refreshNote = () => {
      randomNote.textContent = q.key in this.answers && this.answers[q.key] !== '' ? '' : 'Zufall: der Server wählt etwas Passendes.';
    };

    if (q.kind === 'choice') {
      const box = el('div', 'choices');
      const btns: [Choice, HTMLButtonElement][] = [];
      const mark = () => btns.forEach(([c, b]) => b.classList.toggle('sel', this.answers[q.key] === c.value));
      for (const c of q.choices ?? []) {
        const b = el('button', 'btn', c.label);
        b.onclick = () => {
          this.answers[q.key] = c.value;
          mark();
          refreshNote();
        };
        btns.push([c, b]);
        box.append(b);
      }
      mark();
      body.append(box);
    } else if (q.kind === 'children') {
      this.renderChildren(q, body);
    } else {
      const inp = el('input');
      inp.type = 'text';
      const sex = this.chosenSex();
      inp.placeholder = (sex && q.suggestions?.[sex]) || 'leer = passender Name zum Geschlecht';
      inp.value = typeof this.answers[q.key] === 'string' ? (this.answers[q.key] as string) : '';
      inp.oninput = () => {
        const t = inp.value.trim();
        if (t) this.answers[q.key] = t;
        else delete this.answers[q.key];
        refreshNote();
      };
      inp.onkeydown = (e) => {
        if (e.key === 'Enter') next.click();
      };
      body.append(inp);
      window.setTimeout(() => inp.focus(), 0);
    }
    refreshNote();

    const nav = el('div', 'nav');
    const back = el('button', 'btn', 'Zurück');
    back.onclick = () => (this.idx > 0 ? (this.idx--, this.renderQuestion()) : void this.renderSummary());
    back.disabled = this.idx === 0 && this.flow === this.questions;
    const rnd = el('button', 'btn', 'Zufall');
    rnd.hidden = q.allow_random === false;
    rnd.onclick = () => {
      delete this.answers[q.key];
      if (q.kind === 'children') delete this.answers[q.group_key ?? 'kind_groups'];
      this.renderQuestion();
    };
    const all = el('button', 'btn', 'Alles zufällig');
    all.onclick = () => this.allRandom();
    const next = el('button', 'btn primary', 'Weiter');
    next.onclick = () => {
      if (last) void this.renderSummary();
      else (this.idx++, this.renderQuestion());
    };
    nav.append(back, el('span', 'grow'), rnd, all, next);
    this.card.replaceChildren(
      el('h1', undefined, q.label),
      el('div', 'step', `Frage ${this.idx + 1} von ${this.flow.length}`),
      ...(q.help ? [el('p', 'help', q.help)] : []),
      body,
      randomNote,
      err,
      nav,
    );
  }

  /** Kinder: Anzahl (Server-Werte 0..3) und je Kind eine Altersgruppe (kind_groups, passend zum Alter). */
  private renderChildren(q: Question, body: HTMLElement): void {
    const gkey = q.group_key ?? 'kind_groups';
    const groupsFor = (): Choice[] => {
      const gc = q.group_choices ?? {};
      const age = this.answers.age_range;
      if (age !== undefined && gc[String(age)]) return gc[String(age)];
      const all = new Map<string, Choice>(); // Alter unbestimmt: alle Gruppen, die irgendwo moeglich sind
      for (const list of Object.values(gc)) for (const c of list) all.set(String(c.value), c);
      return [...all.values()];
    };
    const countBox = el('div', 'choices');
    const kids = el('div', 'kids');
    const draw = () => {
      const n = typeof this.answers[q.key] === 'number' ? (this.answers[q.key] as number) : null;
      countBox.querySelectorAll('.btn').forEach((b, i) => b.classList.toggle('sel', q.choices?.[i]?.value === n));
      kids.replaceChildren();
      if (n === null) return void kids.append(el('p', 'help', 'Zufall: Anzahl und Alter wählt der Server.'));
      if (n === 0) return void kids.append(el('p', 'help', 'Keine Kinder.'));
      const groups = Array.isArray(this.answers[gkey]) ? [...(this.answers[gkey] as (string | null)[])] : [];
      for (let i = 0; i < n; i++) {
        const row = el('div', 'row');
        const sel = el('select');
        const rnd = el('option', undefined, 'Alter zufällig');
        rnd.value = '';
        sel.append(rnd);
        for (const c of groupsFor()) {
          const o = el('option', undefined, c.label);
          o.value = String(c.value);
          o.selected = groups[i] === c.value;
          sel.append(o);
        }
        sel.onchange = () => {
          groups[i] = sel.value || null;
          while (groups.length && groups[groups.length - 1] === null) groups.pop();
          if (groups.length) this.answers[gkey] = groups;
          else delete this.answers[gkey];
        };
        row.append(el('span', undefined, `Kind ${i + 1}`), sel);
        kids.append(row);
      }
    };
    for (const c of q.choices ?? []) {
      const b = el('button', 'btn', c.label);
      b.onclick = () => {
        this.answers[q.key] = c.value;
        delete this.answers[gkey];
        draw();
      };
      countBox.append(b);
    }
    draw();
    body.append(countBox, kids);
  }

  private async renderSummary(): Promise<void> {
    this.card.replaceChildren(el('h1', undefined, TITLE), el('p', 'help', 'Einen Moment …'));
    let preview: Preview | null = null;
    let perr = '';
    try {
      preview = await this.api.preview(this.payload());
    } catch (e) {
      perr = (e as Error).message;
    }
    const tbl = el('table', 'sum');
    for (const row of preview?.summary_rows ?? []) {
      const tr = el('tr');
      const td = el('td', undefined, row.text);
      const qs = row.keys.map((k) => this.questions.find((q) => q.key === k)).filter((q): q is Question => !!q);
      if (qs.length) {
        const ch = el('button', 'btn', 'Ändern');
        ch.onclick = () => this.startFlow(qs);
        td.append(ch);
      }
      tr.append(el('td', undefined, row.label), td);
      tbl.append(tr);
    }
    const errEl = el('p', 'err', perr ? `Vorschau nicht verfügbar: ${perr}` : '');
    const go = el('button', 'btn primary', 'Los');
    go.disabled = !preview;
    go.onclick = async () => {
      go.disabled = true;
      go.textContent = 'Starte …';
      try {
        await this.onStart(this.payload());
      } catch (e) {
        go.disabled = false;
        go.textContent = 'Los';
        errEl.textContent = `Start fehlgeschlagen: ${(e as Error).message}`;
      }
    };
    const dice = el('button', 'btn', 'Neu würfeln');
    dice.onclick = () => {
      this.roll = newRoll();
      void this.renderSummary();
    };
    const back = el('button', 'btn', 'Neu anfangen');
    back.onclick = () => ((this.answers = {}), (this.roll = 0), this.renderIntro());
    const nav = el('div', 'nav');
    nav.append(back, el('span', 'grow'), dice, go);
    this.card.replaceChildren(el('h1', undefined, 'Deine Figur'), el('div', 'step', 'So beginnt deine erste Woche.'), tbl, errEl, nav);
  }
}
