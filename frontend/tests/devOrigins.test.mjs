// NEXT_DEV_ALLOWED_ORIGINS parsing in next.config.ts.
// Run: npm test   (node --experimental-strip-types --test tests/*.test.mjs)

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import nextConfig, {
  DEV_ORIGINS_ENV,
  normalizeDevHost,
  parseDevAllowedOrigins,
} from "../next.config.ts";

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

test("unset or blank means no extra host", () => {
  for (const value of [undefined, "", "   ", "\t"]) {
    assert.deepEqual(parseDevAllowedOrigins(value), []);
  }
});

test("the LAN address and host names are accepted", () => {
  assert.deepEqual(parseDevAllowedOrigins("192.168.1.10"), ["192.168.1.10"]);
  assert.deepEqual(parseDevAllowedOrigins(" 192.168.1.10 , My-PC.local ,,192.168.1.10 "), [
    "192.168.1.10",
    "my-pc.local",
  ]);
  for (const host of ["10.0.0.1", "0.0.0.0", "255.255.255.255", "devbox", "dev-box.example.com"]) {
    assert.equal(normalizeDevHost(host), host);
  }
});

test("wildcards and malformed entries are rejected", () => {
  const bad = [
    "*",
    "*.local",
    "*.example.com",
    "http://192.168.1.10",
    "http://192.168.1.10:3000",
    "192.168.1.10:3000",
    "192.168.1.10/",
    "192.168.1.10/app",
    "192.168.1.10?x",
    "192.168.1.10#x",
    "user@192.168.1.10",
    "192.168.1.256",
    "192.168.1",
    "192.168.01.10",
    "1.2.3.4.5",
    "[::1]",
    "::1",
    "my pc",
    "-dev.local",
    "dev-.local",
    "dev..local",
    "dev_box",
  ];
  for (const entry of bad) {
    assert.throws(() => normalizeDevHost(entry), new RegExp(DEV_ORIGINS_ENV), entry);
    assert.throws(() => parseDevAllowedOrigins(`192.168.1.10,${entry}`), new RegExp(DEV_ORIGINS_ENV), entry);
  }
});

test("a value that lists no host is rejected", () => {
  for (const value of [",", " , ,"]) {
    assert.throws(() => parseDevAllowedOrigins(value), /lists no host/);
  }
});

test("next.config takes allowedDevOrigins from the setting, with no fixed address", () => {
  // This test process has no NEXT_DEV_ALLOWED_ORIGINS (unless the shell sets one).
  assert.deepEqual(nextConfig.allowedDevOrigins, parseDevAllowedOrigins(process.env[DEV_ORIGINS_ENV]));
  const source = read("next.config.ts");
  assert.ok(source.includes("allowedDevOrigins: parseDevAllowedOrigins(process.env[DEV_ORIGINS_ENV])"));
  assert.ok(!/allowedDevOrigins:\s*\[/.test(source));
  assert.ok(!/["']\d{1,3}(\.\d{1,3}){3}["']/.test(source), "no IP address literal in next.config.ts");
});

test("frontend/.env.local is git-ignored", () => {
  const rules = read(".gitignore").split(/\r?\n/).map((line) => line.trim());
  assert.ok(rules.includes(".env*"));
  assert.ok(!rules.some((line) => line.startsWith("!.env")));
});
