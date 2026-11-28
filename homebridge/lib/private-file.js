import { chmodSync, renameSync, writeFileSync } from 'node:fs';

/** Replace `file` atomically with a private (0600) JSON document. */
export function writePrivateJson(file, value) {
  const partial = `${file}.${process.pid}.tmp`;
  writeFileSync(partial, `${JSON.stringify(value)}\n`, { mode: 0o600 });
  chmodSync(partial, 0o600);
  renameSync(partial, file);
}
