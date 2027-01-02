import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { LoginRequiredError, loginRequired } from "./auth.ts";

let store;

beforeEach(() => {
  store = new Map([["ks_token", "old"], ["ks_username", "anna"]]);
  globalThis.localStorage = {
    getItem: (key) => store.get(key) ?? null,
    removeItem: (key) => store.delete(key),
  };
});

test("an expired session is dropped", () => {
  const error = loginRequired("old");
  assert.ok(error instanceof LoginRequiredError);
  assert.match(error.message, /abgelaufen/);
  assert.equal(store.size, 0);
});

test("a login made in the meantime is kept", () => {
  loginRequired("older");
  assert.equal(store.get("ks_token"), "old");
});

test("without a login the message does not mention an expired session", () => {
  store.clear();
  assert.equal(loginRequired(null).message, "Bitte melde dich an.");
});
