// Hop-by-hop headers must not be forwarded by a proxy (RFC 7230 §6.1).
// Forwarding them can confuse the upstream server or cause undici (Node.js
// built-in fetch) to throw on conflicting header combinations.
export const HOP_BY_HOP_HEADERS = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailers",
  "transfer-encoding",
  "upgrade",
]);

// Request headers that fetch sets itself or cannot send:
// - host: must name the backend, not the frontend.
// - content-length: fetch computes it from the body. A manually set value
//   collides with the one fetch adds, and the undici Agent rejects it with
//   "invalid content-length header" (every POST then fails with a 502).
// - expect: curl sends "Expect: 100-continue" with bodies over 1 MB. undici
//   rejects it with "expect header not supported". Node.js has already answered
//   it and the proxy buffers the whole body, so the backend does not need it.
const NOT_FORWARDED = new Set(["host", "content-length", "expect"]);

/** Return the headers of an incoming request that go on to the backend. */
export function forwardedRequestHeaders(incoming: Headers, hasBody: boolean): Headers {
  const headers = new Headers();
  incoming.forEach((value, key) => {
    const name = key.toLowerCase();
    if (!HOP_BY_HOP_HEADERS.has(name) && !NOT_FORWARDED.has(name)) {
      headers.set(key, value);
    }
  });
  if (!hasBody) headers.delete("content-type");
  return headers;
}
