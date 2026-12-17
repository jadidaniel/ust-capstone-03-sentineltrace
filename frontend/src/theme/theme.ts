import { createTheme } from '@mui/material/styles';
import { tokens } from './tokens';

export const appTheme = createTheme({
  palette: {
    mode: 'light',
    primary: { main: tokens.accent, dark: tokens.accentHover, contrastText: tokens.surface },
    background: { default: tokens.canvas, paper: tokens.surface },
    text: { primary: tokens.textPrimary, secondary: tokens.textMuted },
  },
  shape: { borderRadius: 6 },
  typography: {
    fontFamily: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
    h1: { fontSize: '1.55rem', fontWeight: 650 },
  },
  components: {
    MuiCssBaseline: {
      styleOverrides: {
        'a:focus-visible, button:focus-visible': {
          outline: `2px solid ${tokens.focusRing}`,
          outlineOffset: 2,
        },
      },
    },
  },
});
