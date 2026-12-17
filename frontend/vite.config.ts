import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// In development the Vite server forwards /api/v1 to the FastAPI backend and
// strips the prefix, so /api/v1/findings reaches the backend's /findings route.
// The target is a local default only (API_BASE_URL is not read here).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api/v1': {
        target: 'http://localhost:8000',
        changeOrigin: false,
        rewrite: (path) => path.replace(/^\/api\/v1/, ''),
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
