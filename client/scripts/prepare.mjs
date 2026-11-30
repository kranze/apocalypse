// Asset-/Datenfluss fuer den Client (siehe README.md).
//   node scripts/prepare.mjs worldgen [--seed N] [--rotate-start DEG]
//                                                    -> python -m proto.worldgen, Kopie nach public/data/
//                                                       (--rotate-start: Starthaus-Grundstueck gedreht, #76)
//   node scripts/prepare.mjs sprites               -> Kopie von ../art/sprites nach public/sprites/
//   node scripts/prepare.mjs auto                  -> fehlende Teile ergaenzen (fuer predev/prebuild)
// Schreibt ausschliesslich unter client/. art/ und proto/ werden nur gelesen/ausgefuehrt.
import { spawnSync } from 'node:child_process';
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, copyFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const clientDir = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = resolve(clientDir, '..');
const dataDir = join(clientDir, 'public', 'data');
const spritesDst = join(clientDir, 'public', 'sprites');
const spritesSrc = join(repoRoot, 'art', 'sprites');
const devSrcs = ['art/tests/grok_02/out', 'art/tests/grok_03/out'].map((p) => join(repoRoot, p));
const devDst = join(clientDir, 'public', 'sprites-dev');

function worldgen(seed, rotate = 0) {
  const out = mkdtempSync(join(tmpdir(), 'worldgen-'));
  const py = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
  const r = spawnSync(py, ['-m', 'proto.worldgen', '--seed', String(seed), '--out', out, ...(rotate ? ['--rotate-start', String(rotate)] : [])], {
    cwd: repoRoot,
    stdio: 'inherit',
  });
  if (r.status !== 0) {
    console.error('worldgen fehlgeschlagen (PYTHON=... setzen?)');
    process.exit(r.status ?? 1);
  }
  mkdirSync(dataDir, { recursive: true });
  copyFileSync(join(out, `start_area_${seed}.json`), join(dataDir, 'start_area.json'));
  rmSync(out, { recursive: true, force: true });
  console.log(`-> client/public/data/start_area.json (Seed ${seed}${rotate ? `, Starthaus ${rotate} Grad gedreht` : ''})`);
}

function sprites() {
  rmSync(spritesDst, { recursive: true, force: true });
  if (existsSync(join(spritesSrc, 'manifest.json'))) {
    cpSync(spritesSrc, spritesDst, { recursive: true });
    console.log('-> client/public/sprites/ (aus art/sprites)');
  } else {
    console.log('art/sprites/manifest.json fehlt: Client nutzt Platzhalter bzw. Dev-Fallback.');
  }
  // Dev-Fallback: Grok-Testbilder (nur PNGs), nur Lesen aus art/tests
  rmSync(devDst, { recursive: true, force: true });
  mkdirSync(devDst, { recursive: true });
  for (const d of devSrcs) {
    if (!existsSync(d)) continue;
    for (const f of readdirSync(d)) if (f.endsWith('.png')) copyFileSync(join(d, f), join(devDst, f));
  }
}

const [cmd = 'auto', ...rest] = process.argv.slice(2);
const si = rest.indexOf('--seed');
const seed = si >= 0 ? Number(rest[si + 1]) : 42;
const ri = rest.indexOf('--rotate-start');
const rotate = ri >= 0 ? Number(rest[ri + 1]) : 0;
if (cmd === 'worldgen') worldgen(seed, rotate);
else if (cmd === 'sprites') sprites();
else {
  if (!existsSync(join(dataDir, 'start_area.json'))) worldgen(seed);
  sprites();
}
