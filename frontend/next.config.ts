import type { NextConfig } from "next";

// Extra hosts allowed to load development-only resources from `next dev`
// (Next.js blocks cross-origin access to them by default; localhost is
// always allowed). Set NEXT_DEV_ALLOWED_ORIGINS in frontend/.env.local,
// which is never committed, as comma-separated host names without scheme
// or port, for example:
//
//   NEXT_DEV_ALLOWED_ORIGINS=192.168.1.50
//
// Wildcards and anything that is not a plain host name or IPv4 address
// are rejected: an invalid value stops `next dev` / `next build` with an
// error instead of silently allowing more hosts than intended. Unset or
// blank means no extra host. Development only; production is unaffected.

export const DEV_ORIGINS_ENV = "NEXT_DEV_ALLOWED_ORIGINS";

const IPV4 = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/;
const LABEL = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;

function invalid(entry: string, reason: string): Error {
  return new Error(
    `${DEV_ORIGINS_ENV}: ${JSON.stringify(entry)} is not allowed (${reason}). ` +
      "Use host names or IPv4 addresses such as 192.168.1.50, separated by commas.",
  );
}

export function normalizeDevHost(entry: string): string {
  if (entry.includes("*")) throw invalid(entry, "wildcards are not allowed");
  if (entry.includes("://")) throw invalid(entry, "give the host only, without http://");
  if (/[\s/?#@:\[\]]/.test(entry)) {
    throw invalid(entry, "give the host only, without port, path or other characters");
  }
  const host = entry.toLowerCase();
  if (/^[\d.]+$/.test(host)) {
    if (!IPV4.test(host)) throw invalid(entry, "is not a valid IPv4 address");
    return host;
  }
  if (host.length > 253 || !host.split(".").every((label) => LABEL.test(label))) {
    throw invalid(entry, "is not a valid host name");
  }
  return host;
}

export function parseDevAllowedOrigins(value: string | undefined): string[] {
  if (value === undefined || value.trim() === "") return [];
  const hosts: string[] = [];
  for (const item of value.split(",")) {
    const entry = item.trim();
    if (entry === "") continue;
    const host = normalizeDevHost(entry);
    if (!hosts.includes(host)) hosts.push(host);
  }
  if (hosts.length === 0) throw new Error(`${DEV_ORIGINS_ENV} is set but lists no host`);
  return hosts;
}

const nextConfig: NextConfig = {
  allowedDevOrigins: parseDevAllowedOrigins(process.env[DEV_ORIGINS_ENV]),
};

export default nextConfig;
