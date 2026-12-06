import path from 'node:path';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import tailwind from '@tailwindcss/vite';
import { defineConfig } from 'vite';

export default defineConfig({
  base: './',
  plugins: [tailwind(), svelte()],
  resolve: {
    alias: {
      $lib: path.resolve('./src/lib'),
    },
  },
  build: {
    target: 'chrome120',
    cssTarget: 'chrome120',
    outDir: '../src/anki_toolkit/resources/configuration',
    emptyOutDir: true,
    license: { fileName: 'THIRD-PARTY-NOTICES.md' },
    rolldownOptions: {
      output: {
        entryFileNames: 'configuration.js',
        assetFileNames: 'configuration[extname]',
      },
    },
  },
});
