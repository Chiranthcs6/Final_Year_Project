import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

// The dashboard is a pure client of the FastAPI server. During development the
// dev server proxies /api -> the server, so the browser never hits CORS.
export default defineConfig({
  plugins: [sveltekit()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.DHRITVAN_SERVER_URL ?? 'http://localhost:8000',
        changeOrigin: true
      }
    }
  }
});
