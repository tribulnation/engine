import adapter from '@sveltejs/adapter-static';
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';

/** @type {import('@sveltejs/kit').Config} */
export default {
  preprocess: vitePreprocess(),
  kit: {
    adapter: adapter({
      pages: '../lib/src/tribulnation/engine/ui',
      assets: '../lib/src/tribulnation/engine/ui',
      fallback: 'index.html',
      strict: false,
    }),
  },
};
