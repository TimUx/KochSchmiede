import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer } from "node:http";
import { test } from "node:test";

import { Agent, fetch } from "undici";

import { forwardedRequestHeaders } from "./proxyHeaders.ts";

const incoming = new Headers({
  Host: "frontend:3000",
  Connection: "keep-alive",
  "Content-Length": "3",
  "Content-Type": "application/octet-stream",
  Expect: "100-continue",
  Authorization: "Bearer token",
});

test("only headers meant for the backend are forwarded", () => {
  assert.deepEqual(Object.fromEntries(forwardedRequestHeaders(incoming, true)), {
    authorization: "Bearer token",
    "content-type": "application/octet-stream",
  });
});

test("a request without a body has no content type", () => {
  assert.equal(forwardedRequestHeaders(incoming, false).has("content-type"), false);
});

test("undici sends an upload that came with Expect: 100-continue", async () => {
  const server = createServer(async (req, res) => {
    let size = 0;
    for await (const chunk of req) size += chunk.length;
    res.end(String(size));
  }).listen(0, "127.0.0.1");
  await once(server, "listening");
  const dispatcher = new Agent();
  try {
    const res = await fetch(`http://127.0.0.1:${server.address().port}/`, {
      method: "POST",
      headers: forwardedRequestHeaders(incoming, true),
      body: new ArrayBuffer(2_000_000),
      dispatcher,
    });
    assert.equal(await res.text(), "2000000");
  } finally {
    await dispatcher.close();
    server.close();
  }
});
