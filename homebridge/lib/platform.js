import path from 'node:path';
import { CoreClient, CREDENTIAL_FILE, readCredentials } from './client.js';
import { Lamp, markUnavailable } from './lamp.js';
import { writeStatus } from './status.js';

export const PLUGIN_NAME = 'homebridge-lights-can-communicate-v2';
export const PLATFORM_NAME = 'LightsCanCommunicateV2';
export const POLL_MS = 1000;
export const UNAVAILABLE_MS = 5000;
/** How often the credential file is read again: a pairing takes effect without a restart. */
export const CREDENTIAL_CHECK_MS = 5000;
/** Consecutive unsigned 403 answers that mean the key was revoked (or the clock moved). */
export const REVOKED_AFTER = 3;
export const MAX_BACKOFF_MS = 30000;

/**
 * The lamps come from the core: every Govee lamp that `/homekit` lists becomes an
 * accessory whose UUID derives from its Govee device ID, as the Govee plugin's
 * did, so Apple Home keeps rooms and scenes. An accessory is removed only when a
 * signed, successful list no longer names its lamp; a failed poll changes nothing.
 */
export class LightsCanCommunicateV2Platform {
  constructor(log, config, api, {
    client, makeClient = credentials => new CoreClient(credentials),
    // Deadlines use a monotonic clock: a wall clock step never stalls polling.
    setInterval: every = setInterval, now = () => performance.now(),
  } = {}) {
    this.log = log;
    this.config = config ?? {};
    this.api = api;
    this.cached = new Map();
    this.lamps = new Map();
    this.now = now;
    this.every = every;
    this.makeClient = makeClient;
    this.client = client;
    // An injected client stands for a paired plugin (tests); it is never replaced.
    this.fixedClient = client !== undefined;
    this.credentials = null;
    this.checkedAt = -Infinity;
    this.lastState = now();
    this.nextPoll = -Infinity;
    this.backoff = POLL_MS;
    this.refusals = 0;
    this.polling = false;
    this.status = null;
    // Lamps keep this object, so a new pairing reaches them without new Lamp objects.
    this.core = { set: intent => this.client.set(intent) };
    api.on('didFinishLaunching', () => this.start());
    api.on('shutdown', () => clearInterval(this.timer));
  }

  configureAccessory(accessory) {
    markUnavailable(this.api.hap, accessory);
    this.cached.set(accessory.UUID, accessory);
  }

  storage() {
    return this.api.user.storagePath();
  }

  start() {
    this.timer = this.every(() => this.tick(), POLL_MS);
    return this.tick();
  }

  /** Read the credential file again; a new or changed one makes a new client. */
  checkCredentials() {
    if (this.fixedClient || this.now() - this.checkedAt < CREDENTIAL_CHECK_MS) return;
    this.checkedAt = this.now();
    let credentials;
    try {
      credentials = readCredentials(path.join(this.storage(), CREDENTIAL_FILE));
    } catch (error) {
      if (error.code === 'ENOENT') {
        this.client = undefined;
        this.credentials = null;
        this.report('not-paired', null);
      } else if (!this.client) {
        this.report('not-paired', error.message);
      }
      return;
    }
    if (this.credentials && credentials.endpoint === this.credentials.endpoint
      && credentials.token === this.credentials.token) return;
    this.credentials = credentials;
    this.client = this.makeClient(credentials);
    this.refusals = 0;
    this.backoff = POLL_MS;
    this.nextPoll = -Infinity;
    this.log.info?.('Paired with the core');
  }

  async tick() {
    this.checkCredentials();
    if (!this.client || this.now() < this.nextPoll) return;
    return this.poll();
  }

  async poll() {
    if (this.polling || !this.client) return;
    this.polling = true;
    // An answer to an earlier pairing (the client changed meanwhile) is dropped:
    // another core's list must not remove accessories.
    const client = this.client;
    try {
      let answer;
      try {
        answer = await client.state();
      } catch (error) {
        if (client === this.client) this.failed(error);
        return;
      }
      if (client !== this.client) return;
      const { lights, core } = answer;
      this.lastState = this.now();
      this.refusals = 0;
      this.backoff = POLL_MS;
      this.nextPoll = -Infinity;
      try {
        this.follow(lights);
      } catch (error) {
        // Homebridge refused an accessory change (for example the bridge is full):
        // report it; the next list tries again. A poll never throws into the timer.
        this.log.warn(`Accessories not updated: ${error.message}`);
        this.report('paired', error.message, core);
        return;
      }
      for (const [deviceId, lamp] of this.lamps) lamp.update(lights[deviceId]);
      this.report('paired', null, core);
    } finally {
      this.polling = false;
    }
  }

  failed(error) {
    this.refusals = error.status === 403 ? this.refusals + 1 : 0;
    if (this.now() - this.lastState < UNAVAILABLE_MS && this.refusals < REVOKED_AFTER) return;
    for (const lamp of this.lamps.values()) lamp.unavailable();
    const revoked = this.refusals >= REVOKED_AFTER;
    if (this.report(revoked ? 'revoked' : 'unreachable', error.message)) {
      this.log.warn(revoked ? 'Pairing revoked in Light Studio (or the clocks differ)'
        : `Core unavailable: ${error.message}`);
    }
    // Retry less often while the core is away or the key is refused.
    this.backoff = Math.min(this.backoff * 2, MAX_BACKOFF_MS);
    this.nextPoll = this.now() + this.backoff;
  }

  /** Add an accessory for every listed lamp; remove those the list no longer names. */
  follow(lights) {
    const fresh = new Map();
    for (const [deviceId, state] of Object.entries(lights)) {
      if (this.lamps.has(deviceId) || !state || typeof state !== 'object') continue;
      const uuid = this.api.hap.uuid.generate(deviceId);
      const name = label(state.label, deviceId);
      const restored = this.cached.get(uuid);
      const accessory = restored ?? new this.api.platformAccessory(name, uuid);
      const lamp = new Lamp(this.api, accessory, {
        deviceId,
        name,
        model: typeof state.model === 'string' ? state.model : null,
        colorTemperatureRange: state.color_temperature_range,
        // A sectioned lamp (H60B0) lists its zones; without them nothing is added.
        zoned: Boolean(state.zones) && typeof state.zones === 'object',
      }, this.core, this.log);
      if (restored) {
        // Zone services added to a cached accessory must reach Homebridge's cache.
        if (lamp.added) this.api.updatePlatformAccessories([accessory]);
        this.cached.delete(uuid);
        this.lamps.set(deviceId, lamp);
      } else {
        fresh.set(deviceId, lamp);
      }
    }
    if (fresh.size) {
      // A new lamp counts once Homebridge has accepted its accessory.
      this.api.registerPlatformAccessories(PLUGIN_NAME, PLATFORM_NAME,
        [...fresh.values()].map(lamp => lamp.accessory));
      for (const [deviceId, lamp] of fresh) this.lamps.set(deviceId, lamp);
    }
    const gone = [];
    for (const [deviceId, lamp] of this.lamps) {
      if (!(deviceId in lights)) {
        gone.push(lamp.accessory);
        this.lamps.delete(deviceId);
      }
    }
    // Accessories of an earlier start that the first list does not name are stale;
    // the cache is empty after that list.
    gone.push(...this.cached.values());
    this.cached.clear();
    if (gone.length) this.api.unregisterPlatformAccessories(PLUGIN_NAME, PLATFORM_NAME, gone);
  }

  /** Write the status file when the state changes; return whether it changed. */
  report(state, error, core = this.status?.core ?? null) {
    const lamps = this.lamps.size;
    const same = this.status && this.status.state === state && this.status.lamps === lamps
      && this.status.core === core && this.status.error === error;
    if (same) return false;
    this.status = { state, lamps, core, error, since: new Date().toISOString() };
    try {
      writeStatus(this.storage(), this.status);
    } catch (failure) {
      this.log.warn(`Status not saved: ${failure.message}`);
    }
    return true;
  }
}

/** The name of a new accessory: the core's label, else the last digits of the device ID. */
function label(value, deviceId) {
  const text = typeof value === 'string' ? value.trim() : '';
  return text && text.length <= 64 ? text : `Govee ${deviceId.replaceAll(':', '').slice(-4)}`;
}
