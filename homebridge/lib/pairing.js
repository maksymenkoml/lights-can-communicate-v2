import { chmodSync, renameSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { CREDENTIAL_FILE, localAddress, validateCredentials } from './client.js';

/** Light Studio's port; the plugin reaches the core only on the NAS it runs on. */
export const STUDIO_PORT = 19881;
export const DEFAULT_ADDRESS = '172.30.250.3';

/**
 * Exchange a one-time code from Light Studio for the core credential and keep it
 * in the private credential file. The key never leaves this function: the
 * settings page gets only the outcome.
 */
export async function pairWithCore(storageDir, address, code, {
  fetch = globalThis.fetch, timeout = 8000,
} = {}) {
  const host = typeof address === 'string' ? address.trim() : '';
  if (!localAddress(host)) throw new Error('Enter the core address, for example 172.30.250.3');
  if (typeof code !== 'string' || !code.trim() || code.length > 32) {
    throw new Error('Enter the pairing code from Light Studio');
  }
  let response;
  try {
    response = await fetch(`http://${host}:${STUDIO_PORT}/api/homebridge/pair`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: code.trim() }),
      signal: AbortSignal.timeout(timeout),
    });
  } catch {
    throw new Error('Light Studio does not answer at this address');
  }
  if (response.status === 403) throw new Error('Wrong or expired code');
  if (response.status !== 200) throw new Error(`Light Studio refused the pairing (${response.status})`);
  let credentials;
  try {
    credentials = validateCredentials(await response.json());
  } catch {
    throw new Error('Light Studio sent an unusable answer');
  }
  const file = path.join(storageDir, CREDENTIAL_FILE);
  const partial = `${file}.${process.pid}.tmp`;
  writeFileSync(partial, `${JSON.stringify({ version: 1, ...credentials })}\n`, { mode: 0o600 });
  chmodSync(partial, 0o600);
  renameSync(partial, file);
  return { paired: true };
}
