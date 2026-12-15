/**
 * Indian mobile numbers, the same rule as the backend (backend/app/services/phone.py):
 * 10 digits starting with 6, 7, 8 or 9, always saved with the country code as +91XXXXXXXXXX.
 * Accepted as typed: 9849012345, 98490 12345, +91 98490 12345, 919849012345, 09849012345.
 */
export const MOBILE_HINT = '10-digit mobile number starting with 6, 7, 8 or 9'

/** The number as +91XXXXXXXXXX, or null if it is not an Indian mobile number. */
export function toIndianMobile(raw: string): string | null {
  let digits = raw.replace(/\D/g, '')
  if (digits.length === 12 && digits.startsWith('91')) digits = digits.slice(2)
  else if (digits.length === 11 && digits.startsWith('0')) digits = digits.slice(1)
  return /^[6-9]\d{9}$/.test(digits) ? `+91${digits}` : null
}
