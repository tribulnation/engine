import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vitest/config';

const MANAGER = process.env.MANAGER_URL || 'http://localhost:3121';

export default defineConfig({
  plugins: [sveltekit()],
  server: {
    // In dev, forward API calls to the running manager.
    // In production the UI is served by the manager itself (same origin).
    proxy: {
      '/api': { target: MANAGER, ws: true, changeOrigin: true },
    },
  },
  // Component tests mount the browser build of Svelte in jsdom.
  resolve: process.env.VITEST ? { conditions: ['browser'] } : undefined,
  test: {
    include: ['src/**/*.test.ts'],
    setupFiles: ['src/test-setup.ts'],
  },
});
