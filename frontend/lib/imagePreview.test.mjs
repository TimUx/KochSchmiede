import assert from "node:assert/strict";
import { test } from "node:test";

import { createImagePreviewUrl } from "./imagePreview.ts";

const file = new File(["<img src=x onerror=alert(1)>"], '"><script>alert(1)</script>.png', {
  type: "image/png",
});

test("file name and content do not end up in the preview URL", () => {
  const url = createImagePreviewUrl(file);
  assert.match(url, /^blob:[^"&<>]+$/);
  URL.revokeObjectURL(url);
});

test("blob URLs of an IPv6 origin stay unchanged", (t) => {
  const url = "blob:http://[::1]:3000/5f0c1f0e-6a3b-4c55-9a53-0d1c6d3f2b11";
  t.mock.method(URL, "createObjectURL", () => url);
  assert.equal(createImagePreviewUrl(file), url);
});

test("a URL with markup is rejected and released", (t) => {
  for (const char of ['"', "&", "<", ">"]) {
    const url = `blob:x${char}y`;
    t.mock.method(URL, "createObjectURL", () => url);
    const revoke = t.mock.method(URL, "revokeObjectURL", () => {});
    assert.equal(createImagePreviewUrl(file), null);
    assert.deepEqual(revoke.mock.calls.map((c) => c.arguments), [[url]]);
    t.mock.restoreAll();
  }
});
