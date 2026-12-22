import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// In development the Vite server forwards /api/v1 to the FastAPI backend. The sign-in routes
// (/api/v1/auth/*) go through unchanged; every other call has the prefix stripped, so
// /api/v1/findings reaches the backend's /findings route.
// Sign-in needs the browser origin to equal the backend's PUBLIC_BASE_URL (for example
// http://localhost:5173), because the session cookie is set for that origin.
// The target is a local default only (API_BASE_URL is not read here).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api/v1/auth': {
        target: 'http://localhost:8000',
        changeOrigin: false,
      },
      '/api/v1': {
        target: 'http://localhost:8000',
        changeOrigin: false,
        rewrite: (path) => path.replace(/^\/api\/v1/, ''),
      },
    },
  },
  test: {
    environment: 'jsdom',
    // MUI screens are slow to render under parallel load; 5 s is too tight on a busy machine.
    testTimeout: 20000,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
