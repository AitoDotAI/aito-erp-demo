// A small lift is shown with its digits, never as "0.0". Run: npm test.
import assert from "node:assert/strict";
import { test } from "node:test";

import { liftText } from "./lift-text.ts";

test("under 0.05 a lift keeps two significant digits", () => {
  assert.equal(liftText(0.0052, 1), "0.0052");
  assert.equal(liftText(0.004, 2), "0.0040");
  assert.equal(liftText(0.00043, 2), "0.00043");
  assert.equal(liftText(0.0312, 1), "0.031");
});

test("from 0.05 up, and at 0, the page's own decimals stand", () => {
  assert.equal(liftText(0.05, 2), "0.05");
  assert.equal(liftText(0.7, 1), "0.7");
  assert.equal(liftText(1.3912, 2), "1.39");
  assert.equal(liftText(0, 1), "0.0");
});
