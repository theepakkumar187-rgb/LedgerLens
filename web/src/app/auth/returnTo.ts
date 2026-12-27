/** Only same-origin absolute paths are accepted as a post-login destination (no open redirect). */
export function safeReturnTo(value: string | null | undefined, fallback = '/'): string {
  if (!value || !value.startsWith('/') || value.startsWith('//') || value.startsWith('/\\')) {
    return fallback;
  }
  if (value.startsWith('/login') || value.startsWith('/auth/')) return fallback;
  return value;
}
