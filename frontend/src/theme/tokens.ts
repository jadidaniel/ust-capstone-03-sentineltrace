// Colour tokens carried over from ui/theme.py (the Streamlit prototype).
// Navy with one blue accent; no emoji. Status tones always pair a colour with
// a text label, so colour is never the only signal (TECH_SPEC 8.2).
export const tokens = {
  navy: '#14213D',
  accent: '#1D4ED8',
  accentHover: '#1E40AF',
  canvas: '#F4F6F9',
  surface: '#FFFFFF',
  border: '#E3E7EE',
  textPrimary: '#14213D',
  textBody: '#2B3445',
  textMuted: '#667085',
  sidebarText: '#D6DEEC',
  sidebarHover: '#1F3159',
  focusRing: '#1D4ED8',
  tone: {
    ok: { bg: '#E6F4EC', fg: '#17633F', border: '#C3E3D0' },
    info: { bg: '#E8EFFD', fg: '#1E40AF', border: '#C9D8F7' },
    warn: { bg: '#FFF3DC', fg: '#8A5A00', border: '#F2DDAA' },
    danger: { bg: '#FDEBEA', fg: '#A12A22', border: '#F3C9C5' },
    neutral: { bg: '#EEF1F5', fg: '#475467', border: '#DDE2EA' },
  },
} as const;

export type StatusTone = keyof typeof tokens.tone;
