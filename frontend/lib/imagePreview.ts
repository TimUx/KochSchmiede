/**
 * Creates a local preview URL for an image the user picked.
 *
 * The browser generates the URL (`blob:<origin>/<uuid>`), so it never contains
 * markup. The check states that explicitly; CodeQL otherwise treats the URL as
 * untrusted file content (js/xss-through-dom). Don't replace it with
 * `encodeURI`, which breaks blob URLs on IPv6 origins such as `http://[::1]`.
 *
 * The caller has to release the URL with `URL.revokeObjectURL`.
 */
export function createImagePreviewUrl(file: Blob): string | null {
  const url = URL.createObjectURL(file);
  if (/["&<>]/.test(url)) {
    URL.revokeObjectURL(url);
    return null;
  }
  return url;
}
