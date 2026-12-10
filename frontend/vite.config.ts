import path from 'node:path';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import tailwind from '@tailwindcss/vite';
import { defineConfig } from 'vite';

export default defineConfig(({ mode }) => ({
  base: './',
  plugins: mode === 'card-pitch' ? [svelte()] : [tailwind(), svelte()],
  resolve: {
    alias: {
      $lib: path.resolve('./src/lib'),
    },
  },
  build: {
    target: 'chrome120',
    cssTarget: 'chrome120',
    emptyOutDir: true,
    license: { fileName: 'THIRD-PARTY-NOTICES.md' },
    ...(mode === 'card-pitch' ? {
      outDir: '../src/anki_toolkit/resources/card-pitch',
      lib: {
        entry: 'src/card-pitch.svelte.ts',
        formats: ['iife'],
        name: 'AnkiToolkitPitch',
        fileName: () => 'card-pitch.js',
        cssFileName: 'card-pitch',
      },
    } : {
      outDir: '../src/anki_toolkit/resources/configuration',
      rolldownOptions: {
        output: {
          entryFileNames: 'configuration.js',
          assetFileNames: 'configuration[extname]',
        },
      },
    }),
  },
}));
