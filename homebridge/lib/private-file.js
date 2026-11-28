import { randomBytes } from 'node:crypto';
import { closeSync, openSync, renameSync, unlinkSync, writeSync } from 'node:fs';

/**
 * Replace `file` atomically with a private (0600) JSON document. The temporary
 * sibling has a random name and is created exclusively, so a file planted in a
 * shared folder never receives the content.
 */
export function writePrivateJson(file, value) {
  const partial = `${file}.${randomBytes(8).toString('hex')}.tmp`;
  const descriptor = openSync(partial, 'wx', 0o600);
  try {
    try {
      writeSync(descriptor, `${JSON.stringify(value)}\n`);
    } finally {
      closeSync(descriptor);
    }
    renameSync(partial, file);
  } catch (error) {
    try { unlinkSync(partial); } catch { /* already gone */ }
    throw error;
  }
}
