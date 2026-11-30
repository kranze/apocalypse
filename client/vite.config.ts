import { defineConfig } from 'vite';

// API_TARGET: Sim-Server, an den /api weitergeleitet wird (Standard: der Spiel-Server auf 8160);
// VITE_PORT: Port dieses Dev-Servers (Standard 5173). Fuer Tests parallel zum Spiel: API_TARGET=http://127.0.0.1:8161 VITE_PORT=5174
declare const process: { env: Record<string, string | undefined> }; // ohne @types/node
const API_TARGET = process.env.API_TARGET ?? 'http://127.0.0.1:8160';
const PORT = Number(process.env.VITE_PORT ?? 5173);

export default defineConfig({
  server: { port: PORT, host: '127.0.0.1', proxy: { '/api': API_TARGET } },
  build: { chunkSizeWarningLimit: 2000 },
});
