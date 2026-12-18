// Client-side checks that mirror the server's onboarding rules (app/kyc_screening.py), so a mistake
// shows under its field before any request. The server stays the authority. A reason never repeats
// the value that was typed.
import type { DocRule } from '../api/kycApplications';

export const PHOTO_MAX_BYTES = 2 * 1024 * 1024;
export const PHOTO_MIN_SIDE = 200;

const NAME_PUNCTUATION = ' .\'-';
const MOBILE_E164 = /^\+\d{8,15}$/;
const MOBILE_IN = /^\+91[6-9]\d{9}$/;

export function documentLabel(type: string): string {
  return type.replace(/_/g, ' ');
}

export function checkName(raw: string): string {
  const name = raw.normalize('NFKC').replace(/\s+/g, ' ').trim();
  if (name === '') return 'Full name is required.';
  if (/\p{Nd}/u.test(name)) return 'Full name must not contain digits.';
  if (name.length < 2 || name.length > 100) return 'Full name must be 2 to 100 characters.';
  for (const ch of name) {
    if (!/\p{L}/u.test(ch) && !NAME_PUNCTUATION.includes(ch)) {
      return 'Full name may only contain letters, spaces, dots, apostrophes and hyphens.';
    }
  }
  if (/[.'-]{2,}/.test(name) || /(.)\1{3,}/u.test(name)) {
    return 'Full name has repeated punctuation or characters.';
  }
  return '';
}

export function checkMobile(raw: string, country: string): string {
  const mobile = raw.replace(/[\s\-()]/g, '');
  if (mobile === '') return '';
  if (!MOBILE_E164.test(mobile)) {
    return 'Mobile number must be in international format: + country code, then 8 to 15 digits in total.';
  }
  if (country.toUpperCase() === 'IN' && !MOBILE_IN.test(mobile)) {
    return 'An Indian mobile number is +91 followed by 10 digits starting with 6, 7, 8 or 9.';
  }
  return '';
}

function parseDate(text: string): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (match === null) return null;
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])];
  const date = new Date(Date.UTC(year, month - 1, day));
  const real = date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
  return real ? date : null;
}

function monthsAgo(today: Date, months: number): Date {
  const target = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth() - months, 1));
  const lastDay = new Date(Date.UTC(target.getUTCFullYear(), target.getUTCMonth() + 1, 0)).getUTCDate();
  target.setUTCDate(Math.min(today.getUTCDate(), lastDay));
  return target;
}

export interface PrecheckFields {
  full_name: string;
  mobile: string;
  country: string;
  document_type: string;
  issuing_country: string;
  document_expiry: string;
}

export function precheckOnboarding(
  fields: PrecheckFields,
  rule: DocRule | undefined,
  today: Date = new Date(),
): Record<string, string> {
  const errors: Record<string, string> = {};
  const nameReason = checkName(fields.full_name);
  if (nameReason !== '') errors.full_name = nameReason;
  const mobileReason = checkMobile(fields.mobile, fields.country);
  if (mobileReason !== '') errors.mobile = mobileReason;

  const label = documentLabel(fields.document_type);
  const issuing = fields.issuing_country.toUpperCase();
  const issuingRule = rule?.issuing_country ?? 'optional';
  if (issuingRule !== 'required' && issuingRule !== 'optional' && issuing !== issuingRule) {
    errors.issuing_country = `A ${label} must be issued in the country with code ${issuingRule}.`;
  } else if (issuingRule === 'required' && issuing === '') {
    errors.issuing_country = `Select the issuing country of the ${label}.`;
  }

  const expiryText = fields.document_expiry;
  const expiryRule = rule?.expiry ?? 'optional';
  const expiry = expiryText === '' ? null : parseDate(expiryText);
  if (expiryText !== '' && expiry === null) {
    errors.document_expiry = 'Document expiry must be a real date (YYYY-MM-DD).';
    return errors;
  }
  const midnight = new Date(Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()));
  if (expiryRule === 'none' && expiry !== null) {
    errors.document_expiry = `A ${label} has no expiry date.`;
  } else if (expiryRule === 'required_future') {
    if (expiry === null) errors.document_expiry = `Enter the expiry date of the ${label}.`;
    else if (expiry <= midnight) errors.document_expiry = `The ${label} has expired; the expiry date must be after today.`;
  } else if (expiryRule === 'recent_3m') {
    if (expiry === null) errors.document_expiry = 'Enter the bill date.';
    else if (expiry > midnight) errors.document_expiry = 'The bill date cannot be in the future.';
    else if (expiry < monthsAgo(midnight, 3)) errors.document_expiry = 'The bill must be dated within the last 3 months.';
  }
  return errors;
}

/** Size and type checks that need no decoding. Shape, blur and brightness are checked by the server. */
export function checkPhotoFile(file: File): string {
  if (file.size === 0) return 'The photo is empty.';
  if (file.size > PHOTO_MAX_BYTES) return 'The photo is larger than 2 MB.';
  if (file.type !== 'image/png' && file.type !== 'image/jpeg') return 'The photo must be a PNG or JPEG image.';
  return '';
}

export function checkPhotoSize(width: number, height: number): string {
  if (Math.min(width, height) < PHOTO_MIN_SIDE) {
    return `The photo must be at least ${PHOTO_MIN_SIDE} x ${PHOTO_MIN_SIDE} pixels.`;
  }
  if (Math.max(width, height) > 2 * Math.min(width, height)) return 'The photo is too narrow or too wide (at most 2:1).';
  return '';
}

/** Reads the pixel size in the browser. Returns null when it cannot be read; the server then decides. */
export function readImageSize(file: File): Promise<{ width: number; height: number } | null> {
  return new Promise((resolve) => {
    if (typeof Image === 'undefined' || typeof URL.createObjectURL !== 'function') {
      resolve(null);
      return;
    }
    let url: string;
    try {
      url = URL.createObjectURL(file);
    } catch {
      resolve(null);
      return;
    }
    const image = new Image();
    image.onload = () => {
      URL.revokeObjectURL(url);
      resolve({ width: image.naturalWidth, height: image.naturalHeight });
    };
    image.onerror = () => {
      URL.revokeObjectURL(url);
      resolve(null);
    };
    image.src = url;
  });
}
