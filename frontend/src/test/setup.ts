import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, vi } from 'vitest';
import { setCsrfToken } from '../api/client';

// jsdom does not implement scrolling. TanStack Router calls window.scrollTo on
// navigation, so the test double makes it a no-op.
window.scrollTo = () => {};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  // The CSRF token lives in module memory; each test starts without one.
  setCsrfToken(null);
});
