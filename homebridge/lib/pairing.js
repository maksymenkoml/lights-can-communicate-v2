import path from 'node:path';
import { CREDENTIAL_FILE, validateCredentials } from './client.js';
import { writePrivateJson } from './private-file.js';

/** Light Studio's default port; the plugin reaches the core only on the NAS it runs on. */
export const STUDIO_PORT = 19881;
/**
 * The core's Docker network on the NAS (`deploy/synology/compose.yaml`, 172.30.250.0/29;
 * .1 is the NAS host). It exists only on the host that runs both, so the code and
 * the key in the answer never cross a physical network, and the form cannot
 * reach other services of the host or the LAN.
 */
const CORE_NETWORK = /^172\.30\.250\.[2-6]$/;

const NO_STUDIO = 'Light Studio does not answer at this address';

/** `host:port` of Light Studio from what the owner entered (`host` or `host:port`), or null. */
function studioAddress(address) {
  const match = /^([0-9.]+)(?::([0-9]{1,5}))?$/.exec(typeof address === 'string' ? address.trim() : '');
  if (!match || !CORE_NETWORK.test(match[1])) return null;
  const port = match[2] === undefined ? STUDIO_PORT : Number(match[2]);
  return port >= 1 && port <= 65535 ? `${match[1]}:${port}` : null;
}

/**
 * Exchange a one-time code from Light Studio for the core credential and keep it
 * in the private credential file. The key never leaves this function: the
 * settings page gets only the outcome.
 */
export async function pairWithCore(storageDir, address, code, {
  fetch = globalThis.fetch, timeout = 8000,
} = {}) {
  const studio = studioAddress(address);
  if (!studio) throw new Error('Enter the core address as Light Studio shows it, for example 172.30.250.3');
  if (typeof code !== 'string' || !code.trim() || code.length > 32) {
    throw new Error('Enter the pairing code from Light Studio');
  }
  let response;
  try {
    response = await fetch(`http://${studio}/api/homebridge/pair`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: code.trim() }),
      // Only the checked address gets the code: a redirect is a failed pairing.
      redirect: 'error',
      signal: AbortSignal.timeout(timeout),
    });
  } catch {
    throw new Error(NO_STUDIO);
  }
  if (response.status === 403) throw new Error('Wrong or expired code');
  // Any other answer reads like no answer: the page does not tell which ports serve HTTP.
  if (response.status !== 200) throw new Error(NO_STUDIO);
  let credentials;
  try {
    credentials = validateCredentials(await response.json());
  } catch {
    throw new Error('Light Studio sent an unusable answer');
  }
  writePrivateJson(path.join(storageDir, CREDENTIAL_FILE), { version: 1, ...credentials });
  return { paired: true };
}
