// Schattengeometrie (#96): reines TypeScript, 1:1 wie proto/housesim/nature.py (shadow_vector/shadow_polygon).
// Koordinaten in Metern: x Ost, y Sued (Bildschirm: y nach unten). Azimut im Uhrzeigersinn ab Norden.

export type Pt = [number, number];

/** Schattenvektor (dx Ost, dy Sued) in Metern: Richtung Azimut+180 Grad, Laenge h / tan(el); null bei el <= 0,5 Grad. */
export function shadowVector(azDeg: number, elDeg: number, heightM: number, maxLenM = 70): Pt | null {
  if (elDeg <= 0.5) return null;
  const len = Math.min(maxLenM, heightM / Math.tan((elDeg * Math.PI) / 180));
  const a = (azDeg * Math.PI) / 180;
  return [-Math.sin(a) * len, Math.cos(a) * len];
}

/** Konvexe Huelle (Andrew monotone chain). */
export function hull(points: Pt[]): Pt[] {
  const pts = [...points].sort((p, q) => p[0] - q[0] || p[1] - q[1]);
  if (pts.length < 3) return pts;
  const cross = (o: Pt, a: Pt, b: Pt) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const half = (ps: Pt[]) => {
    const h: Pt[] = [];
    for (const p of ps) {
      while (h.length >= 2 && cross(h[h.length - 2], h[h.length - 1], p) <= 0) h.pop();
      h.push(p);
    }
    h.pop();
    return h;
  };
  return [...half(pts), ...half([...pts].reverse())];
}

/** Schattenpolygon eines Gebaeudes: Huelle aus Grundriss und um den Schattenvektor verschobenem Grundriss. */
export function shadowPolygon(footprint: Pt[], heightM: number, azDeg: number, elDeg: number): Pt[] | null {
  const v = shadowVector(azDeg, elDeg, heightM);
  if (!v) return null;
  return hull([...footprint, ...footprint.map((p): Pt => [p[0] + v[0], p[1] + v[1]])]);
}

/** Baumschatten: Ellipse (Kronenradius r) entlang des Schattenvektors fuer Baumhoehe h; Mitte auf halber Strecke. */
export function treeShadow(cx: number, cy: number, heightM: number, r: number, azDeg: number, elDeg: number, seg = 10): Pt[] | null {
  const v = shadowVector(azDeg, elDeg, heightM);
  if (!v) return null;
  const len = Math.hypot(v[0], v[1]);
  const ang = Math.atan2(v[1], v[0]);
  const rx = len / 2 + r, ry = r;
  const mx = cx + v[0] / 2, my = cy + v[1] / 2;
  const c = Math.cos(ang), s = Math.sin(ang);
  const out: Pt[] = [];
  for (let i = 0; i < seg; i++) {
    const t = (2 * Math.PI * i) / seg;
    const ex = rx * Math.cos(t), ey = ry * Math.sin(t);
    out.push([mx + c * ex - s * ey, my + s * ex + c * ey]);
  }
  return out;
}
