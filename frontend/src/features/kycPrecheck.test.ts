import { describe, expect, it } from 'vitest';
import { checkMobile, checkName, checkPhotoFile, checkPhotoSize, precheckOnboarding } from './kycPrecheck';

const today = new Date(2026, 11, 18);
const base = {
  full_name: 'Priya Sample',
  mobile: '',
  country: '',
  document_type: 'passport',
  issuing_country: 'IN',
  document_expiry: '2030-01-01',
};

describe('checkName', () => {
  it.each([
    ['', 'required'],
    ['A', '2 to 100'],
    ['Priya 2', 'digits'],
    ['Priya <b>', 'letters, spaces'],
    ['Priyaaaaa', 'repeated'],
    ['Pri--ya', 'repeated'],
  ])('refuses %j', (value, fragment) => {
    expect(checkName(value)).toContain(fragment);
  });

  it('accepts accented letters, dots, apostrophes and hyphens', () => {
    expect(checkName("Mary-Anne O'Neil Jr.")).toBe('');
    expect(checkName('José Müller')).toBe('');
  });

  it('never repeats the typed value in the reason', () => {
    expect(checkName('SECRET123')).not.toContain('SECRET');
  });
});

describe('checkMobile', () => {
  it('allows an empty number and E.164', () => {
    expect(checkMobile('', '')).toBe('');
    expect(checkMobile('+44 7123 456789', 'GB')).toBe('');
  });
  it('refuses a number without a country code', () => {
    expect(checkMobile('0123456789', '')).toContain('international format');
  });
  it('applies the Indian mobile rule', () => {
    expect(checkMobile('+919876543210', 'IN')).toBe('');
    expect(checkMobile('+915876543210', 'IN')).toContain('Indian mobile');
  });
});

describe('precheckOnboarding', () => {
  const passport = { expiry: 'required_future', issuing_country: 'required' };

  it('passes a valid passport', () => {
    expect(precheckOnboarding(base, passport, today)).toEqual({});
  });
  it('requires an issuing country and a future expiry', () => {
    const errors = precheckOnboarding({ ...base, issuing_country: '', document_expiry: '' }, passport, today);
    expect(errors.issuing_country).toContain('Select the issuing country');
    expect(errors.document_expiry).toContain('Enter the expiry date');
  });
  it('refuses an expired document and an impossible date', () => {
    expect(precheckOnboarding({ ...base, document_expiry: '2020-01-01' }, passport, today).document_expiry).toContain('expired');
    expect(precheckOnboarding({ ...base, document_expiry: '2030-02-31' }, passport, today).document_expiry).toContain('real date');
  });
  it('enforces a fixed issuing country and no expiry for a PAN card', () => {
    const pan = { expiry: 'none', issuing_country: 'IN' };
    const errors = precheckOnboarding(
      { ...base, document_type: 'pan_card', issuing_country: 'GB', document_expiry: '2030-01-01' },
      pan,
      today,
    );
    expect(errors.issuing_country).toContain('IN');
    expect(errors.document_expiry).toContain('no expiry');
  });
  it('limits a utility bill to the last 3 months', () => {
    const bill = { expiry: 'recent_3m', issuing_country: 'optional' };
    const fields = { ...base, document_type: 'utility_bill', issuing_country: '' };
    expect(precheckOnboarding({ ...fields, document_expiry: '2026-11-01' }, bill, today)).toEqual({});
    expect(precheckOnboarding({ ...fields, document_expiry: '2026-06-01' }, bill, today).document_expiry).toContain('3 months');
    expect(precheckOnboarding({ ...fields, document_expiry: '2027-01-01' }, bill, today).document_expiry).toContain('future');
  });
});

describe('photo checks', () => {
  it('checks size, type and shape', () => {
    expect(checkPhotoFile(new File([], 'a.png', { type: 'image/png' }))).toContain('empty');
    expect(checkPhotoFile(new File(['x'], 'a.gif', { type: 'image/gif' }))).toContain('PNG or JPEG');
    expect(checkPhotoFile(new File(['x'], 'a.png', { type: 'image/png' }))).toBe('');
    expect(checkPhotoSize(100, 100)).toContain('at least 200');
    expect(checkPhotoSize(1000, 300)).toContain('2:1');
    expect(checkPhotoSize(400, 400)).toBe('');
  });
});
