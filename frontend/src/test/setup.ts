import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, vi } from 'vitest';
import { setAccessToken } from '../api/client';
import { setSession } from '../api/session';

// jsdom does not implement scrolling. TanStack Router calls window.scrollTo on
// navigation, so the test double makes it a no-op.
window.scrollTo = () => {};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  // The demo session lives in module memory; each test starts signed out.
  setSession(null);
  setAccessToken(null);
});
