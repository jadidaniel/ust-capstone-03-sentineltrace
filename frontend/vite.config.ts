import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// In development the Vite server forwards /api to the FastAPI BFF so the
// session cookie stays same-origin. The target is a local default only.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
