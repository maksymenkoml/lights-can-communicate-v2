import { chmodSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import path from 'node:path';

/** What the plugin settings page shows; written by the platform, read by the UI server. */
export const STATUS_FILE = 'lights-can-communicate-v2-status.json';
export const STATES = ['paired', 'unreachable', 'revoked', 'not-paired'];

export function writeStatus(dir, status) {
  const file = path.join(dir, STATUS_FILE);
  const partial = `${file}.${process.pid}.tmp`;
  writeFileSync(partial, `${JSON.stringify({ version: 1, ...status })}\n`, { mode: 0o600 });
  chmodSync(partial, 0o600);
  renameSync(partial, file);
}

/** The last written status, or `not-paired` when there is none or it is unreadable. */
export function readStatus(dir) {
  try {
    const value = JSON.parse(readFileSync(path.join(dir, STATUS_FILE), 'utf8'));
    if (value && value.version === 1 && STATES.includes(value.state)) return value;
  } catch {
    // No status yet: the platform has not started since the plugin was installed.
  }
  return { version: 1, state: 'not-paired', lamps: 0, core: null, error: null, since: null };
}
