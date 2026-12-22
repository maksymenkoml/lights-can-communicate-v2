// Plugin contracts against the HAP-NodeJS release used by Homebridge 2.5.0.
import assert from 'node:assert/strict';
import {
  chmodSync, existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import test from 'node:test';

import * as hap from '../homebridge/node_modules/@homebridge/hap-nodejs/dist/index.js';
import { IdentifierCache } from '../homebridge/node_modules/@homebridge/hap-nodejs/dist/lib/model/IdentifierCache.js';
import {
  CORE_API, CoreClient, readCredentials, sign, signResponse,
} from '../homebridge/lib/client.js';
import {
  CREDENTIAL_CHECK_MS, LightsCanCommunicateV2Platform, PLATFORM_NAME, PLUGIN_NAME,
  REVOKED_AFTER, UNAVAILABLE_MS,
} from '../homebridge/lib/platform.js';
import { DEFAULT_MIRED, miredRange } from '../homebridge/lib/lamp.js';
import { readStatus, STATUS_FILE } from '../homebridge/lib/status.js';

const LEFT = 'AA:AA:AA:AA:AA:AA:AA:AA';
const RIGHT = 'BB:BB:BB:BB:BB:BB:BB:BB';
const TABLE = 'CC:CC:CC:CC:CC:CC:CC:CC';
const LAMPS = [
  { deviceId: LEFT, name: 'Mykola office L' },
  { deviceId: RIGHT, name: 'Mykola office R' },
];

/** The relevant surface of Homebridge's PlatformAccessory. */
class PlatformAccessory {
  constructor(displayName, UUID) {
    this._associatedHAPAccessory = new hap.Accessory(displayName, UUID);
    this.displayName = displayName;
    this.UUID = UUID;
    this.context = {};
  }

  get services() { return this._associatedHAPAccessory.services; }
  getService(type) { return this._associatedHAPAccessory.getService(type); }
  getServiceById(type, id) { return this._associatedHAPAccessory.getServiceById(type, id); }
  addService(...args) { return this._associatedHAPAccessory.addService(...args); }
  configureController(controller) { this._associatedHAPAccessory.configureController(controller); }
}

class FakeClient {
  constructor() {
    this.sent = [];
    this.fail = false;
    this.error = null;
    this.lights = {
      [LEFT]: { on: true, brightness: 40, label: 'Mykola office L', model: 'H6076' },
      [RIGHT]: { on: false, label: 'Mykola office R', model: 'H6076' },
    };
  }

  async set(intent) {
    this.sent.push(intent);
    if (this.fail) throw new Error('Core did not confirm the HomeKit intent (503)');
    return this.lights;
  }

  async state() {
    if (this.error) throw this.error;
    if (this.fail) throw new Error('Core state unavailable (0)');
    return { lights: this.lights, core: '1.0.0' };
  }
}

function refused() {
  const error = new Error('Core response is not authentic (403)');
  error.status = 403;
  return error;
}

function harness({ cached = [], client = new FakeClient(), clock, makeClient } = {}) {
  const storage = mkdtempSync(path.join(tmpdir(), 'tmp_plugin_storage_'));
  test.after(() => rmSync(storage, { recursive: true, force: true }));
  const events = {};
  const registered = [];
  const unregistered = [];
  const updated = [];
  const logs = [];
  const api = {
    hap,
    platformAccessory: PlatformAccessory,
    user: { storagePath: () => storage },
    on: (name, handler) => { events[name] = handler; },
    registerPlatformAccessories: (plugin, platform, list) => registered.push(
      [plugin, platform, list]),
    unregisterPlatformAccessories: (plugin, platform, list) => unregistered.push(
      [plugin, platform, list]),
    updatePlatformAccessories: list => updated.push(list),
  };
  const log = { warn: m => logs.push(m), error: m => logs.push(m), info: () => {} };
  const time = { now: clock ?? 0 };
  const platform = new LightsCanCommunicateV2Platform(log, {}, api, {
    client: makeClient ? undefined : client, makeClient, setInterval: () => 0,
    now: () => time.now,
  });
  for (const accessory of cached) platform.configureAccessory(accessory);
  return { platform, events, registered, unregistered, updated, logs, client, time, storage };
}

/** An accessory shaped like the cached Govee H6076 (inventory 2026-11-17). */
// Mirrors addAccessory of @homebridge-plugins/homebridge-govee 11.40.0.
function goveeAccessory(name, deviceId) {
  const accessory = new hap.Accessory(name, hap.uuid.generate(deviceId));
  accessory.getService(hap.Service.AccessoryInformation)
    .setCharacteristic(hap.Characteristic.Name, name)
    .setCharacteristic(hap.Characteristic.ConfiguredName, name)
    .setCharacteristic(hap.Characteristic.Manufacturer, 'Govee')
    .setCharacteristic(hap.Characteristic.SerialNumber, deviceId)
    .setCharacteristic(hap.Characteristic.Model, 'H6076')
    .setCharacteristic(hap.Characteristic.Identify, true);
  const service = accessory.addService(hap.Service.Lightbulb);
  for (const type of [hap.Characteristic.Brightness, hap.Characteristic.Hue,
    hap.Characteristic.Saturation, hap.Characteristic.ColorTemperature]) {
    service.getCharacteristic(type);
  }
  accessory.configureController(new hap.AdaptiveLightingController(service));
  return accessory;
}

function identifiers(accessory) {
  const result = {};
  for (const service of accessory.services) {
    for (const characteristic of service.characteristics) {
      result[`${service.UUID}|${service.subtype ?? ''}|${characteristic.UUID}`] = characteristic.iid;
    }
  }
  return result;
}

function lightbulbConfiguredName(accessory) {
  return `${accessory.UUID}|${hap.Service.Lightbulb.UUID}|${hap.Characteristic.ConfiguredName.UUID}`;
}

test('the plugin reuses the AIDs and IIDs that the Govee accessories had on the bridge', async () => {
  const before = new hap.Bridge('Govee', hap.uuid.generate('govee-child-bridge'));
  const goveeLeft = goveeAccessory('Mykola office L', LEFT);
  const goveeRight = goveeAccessory('Mykola office R', RIGHT);
  before.addBridgedAccessories([goveeAccessory('Table Lamp', TABLE), goveeLeft, goveeRight]);
  const cache = new IdentifierCache('0E:00:00:00:00:01');
  before._assignIDs(cache);
  const saved = JSON.parse(JSON.stringify(cache._cache));

  const { platform } = harness();
  await platform.start();
  const after = new hap.Bridge('Govee', hap.uuid.generate('govee-child-bridge'));
  const leftAccessory = platform.lamps.get(LEFT).accessory._associatedHAPAccessory;
  const rightAccessory = platform.lamps.get(RIGHT).accessory._associatedHAPAccessory;
  after.addBridgedAccessories([leftAccessory, rightAccessory]);
  const reloaded = new IdentifierCache('0E:00:00:00:00:01');
  reloaded._cache = JSON.parse(JSON.stringify(saved));
  after._assignIDs(reloaded);

  assert.equal(leftAccessory.UUID, goveeLeft.UUID);
  assert.equal(leftAccessory.aid, goveeLeft.aid);
  assert.equal(rightAccessory.aid, goveeRight.aid);
  for (const [goveeAcc, ours] of [[goveeLeft, leftAccessory], [goveeRight, rightAccessory]]) {
    const expected = identifiers(goveeAcc);
    const actual = identifiers(ours);
    for (const [key, iid] of Object.entries(expected)) {
      assert.equal(actual[key], iid, `IID changed for ${key}`);
    }
    // The one identifier created beyond the cached ones is the Lightbulb ConfiguredName.
    const added = Object.keys(reloaded._cache).filter(key => key.startsWith(ours.UUID)
      && !(key in saved));
    assert.deepEqual(added, [lightbulbConfiguredName(ours)]);
  }
});

test('new lamps register with the Govee-derived UUID; stale cache entries are removed', async () => {
  const stale = new PlatformAccessory('Old', hap.uuid.generate('stale'));
  const cachedLeft = new PlatformAccessory('Mykola office L', hap.uuid.generate(LEFT));
  const { platform, registered, unregistered } = harness({ cached: [stale, cachedLeft] });
  await platform.start();
  assert.equal(registered.length, 1);
  assert.deepEqual(registered[0].slice(0, 2), [PLUGIN_NAME, PLATFORM_NAME]);
  assert.deepEqual(registered[0][2].map(a => a.UUID), [hap.uuid.generate(RIGHT)]);
  assert.deepEqual(unregistered[0][2], [stale]);
  assert.equal(platform.lamps.get(LEFT).accessory, cachedLeft);
  assert.equal(cachedLeft.context.deviceId, LEFT);
});

test('a plugin started before pairing pairs without a restart', async () => {
  const client = new FakeClient();
  const made = [];
  const { platform, registered, time, storage } = harness({
    makeClient: credentials => { made.push(credentials); return client; } });
  await platform.start();
  assert.equal(registered.length, 0);
  assert.equal(readStatus(storage).state, 'not-paired');
  const file = path.join(storage, 'lights-can-communicate-v2.json');
  writeFileSync(file, JSON.stringify({ version: 1, endpoint: 'http://172.30.250.3:19880',
    token: 'b'.repeat(64) }), { mode: 0o600 });
  chmodSync(file, 0o600);
  await platform.tick();
  assert.equal(registered.length, 0, 'the credential file is read again only on its interval');
  time.now += CREDENTIAL_CHECK_MS;
  await platform.tick();
  assert.deepEqual(made, [{ endpoint: 'http://172.30.250.3:19880', token: 'b'.repeat(64) }]);
  assert.deepEqual(registered[0][2].map(a => a.displayName), ['Mykola office L', 'Mykola office R']);
  // A new pairing (another key) makes a new client; lamps keep their accessories.
  writeFileSync(file, JSON.stringify({ version: 1, endpoint: 'http://172.30.250.3:19880',
    token: 'c'.repeat(64) }), { mode: 0o600 });
  time.now += CREDENTIAL_CHECK_MS;
  await platform.tick();
  assert.equal(made.length, 2);
  assert.equal(registered.length, 1);
});

test('accessories follow the core list: new lamps appear, removed lamps leave', async () => {
  const { platform, client, registered, unregistered } = harness();
  await platform.start();
  client.lights[TABLE] = { on: true, label: 'Table', model: 'H6008' };
  await platform.poll();
  const table = registered[1][2][0];
  assert.equal(table.UUID, hap.uuid.generate(TABLE));
  assert.equal(table.displayName, 'Table');
  const info = table.getService(hap.Service.AccessoryInformation);
  assert.equal(info.getCharacteristic(hap.Characteristic.Model).value, 'H6008');
  await platform.lamps.get(TABLE).service.getCharacteristic(hap.Characteristic.On)
    .handleSetRequest(false);
  assert.deepEqual(client.sent, [{ device: TABLE, on: false }]);
  const right = platform.lamps.get(RIGHT).accessory;
  delete client.lights[RIGHT];
  await platform.poll();
  assert.deepEqual(unregistered.at(-1)[2], [right]);
  assert.deepEqual([...platform.lamps.keys()], [LEFT, TABLE]);
});

test('a failed, unsigned or refused list keeps every accessory', async () => {
  const stale = new PlatformAccessory('Old', hap.uuid.generate('stale'));
  const { platform, client, unregistered, time, storage, logs } = harness({ cached: [stale] });
  client.fail = true;
  await platform.start();
  time.now += UNAVAILABLE_MS;
  await platform.poll();
  assert.equal(unregistered.length, 0, 'no list yet: even a stale accessory stays');
  assert.equal(readStatus(storage).state, 'unreachable');
  client.fail = false;
  await platform.poll();
  assert.equal(unregistered.length, 1);
  client.error = refused();
  for (let i = 1; i < REVOKED_AFTER; i += 1) await platform.poll();
  assert.equal(readStatus(storage).state, 'paired', 'one refusal can be a clock step');
  await platform.poll();
  assert.equal(readStatus(storage).state, 'revoked');
  assert.match(logs.at(-1), /Pairing revoked/);
  assert.equal(unregistered.length, 1);
  assert.equal(platform.lamps.size, 2);
});

test('a restored accessory refuses writes until a signed list confirms its lamp', async () => {
  const restored = new PlatformAccessory('Mykola office L', hap.uuid.generate(LEFT));
  const bulb = restored.addService(hap.Service.Lightbulb);
  for (const type of [hap.Characteristic.Brightness, hap.Characteristic.Hue]) bulb.getCharacteristic(type);
  const { platform, client, time } = harness({ cached: [restored] });
  client.fail = true;
  await platform.start();
  time.now += UNAVAILABLE_MS;
  await platform.poll();
  const service = restored.getService(hap.Service.Lightbulb);
  const on = service.getCharacteristic(hap.Characteristic.On);
  assert.equal(on.statusCode, hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
  for (const type of [hap.Characteristic.On, hap.Characteristic.Brightness, hap.Characteristic.Hue]) {
    await assert.rejects(service.getCharacteristic(type).handleSetRequest(type === hap.Characteristic.On
      ? true : 10), error => error === hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
  }
  assert.deepEqual(client.sent, []);
  client.fail = false;
  await platform.poll();
  assert.equal(on.statusCode, 0);
  assert.equal(on.value, true);
  await on.handleSetRequest(false);
  assert.deepEqual(client.sent, [{ device: LEFT, on: false }]);
});

test('an answer from the previous pairing neither removes nor marks accessories', async () => {
  const fresh = new FakeClient();
  const { platform, unregistered, storage, time } = harness({ client: fresh });
  await platform.start();
  const stale = new FakeClient();
  let release;
  // The owner pairs again while the old core's answer is on its way.
  const pairAgainDuring = answer => {
    stale.state = async () => {
      await new Promise(resolve => { release = resolve; });
      return answer();
    };
    platform.client = stale;
    const pending = platform.poll();
    platform.client = fresh;
    release();
    return pending;
  };
  await pairAgainDuring(() => ({ lights: {}, core: '1.0.0' }));
  assert.equal(unregistered.length, 0, 'an empty list from the old core removes nothing');
  assert.equal(platform.lamps.size, 2);
  time.now += UNAVAILABLE_MS;
  for (let i = 0; i < REVOKED_AFTER; i += 1) {
    await pairAgainDuring(() => { throw refused(); });
  }
  assert.equal(readStatus(storage).state, 'paired', 'old refusals do not count');
  assert.equal(platform.refusals, 0);
});

test('a refused accessory registration is reported and tried again on the next list', async () => {
  const { platform, registered, storage, logs } = harness();
  const register = platform.api.registerPlatformAccessories;
  platform.api.registerPlatformAccessories = () => { throw new Error('Bridge is full'); };
  await platform.start();
  assert.equal(platform.lamps.size, 0);
  assert.equal(readStatus(storage).error, 'Bridge is full');
  assert.match(logs.at(-1), /Accessories not updated: Bridge is full/);
  platform.api.registerPlatformAccessories = register;
  await platform.poll();
  assert.equal(platform.lamps.size, 2);
  assert.equal(registered.length, 1);
  assert.equal(readStatus(storage).error, null);
});

test('the status file is private and names the lamps and the core', async () => {
  const { platform, storage } = harness();
  await platform.start();
  const file = path.join(storage, STATUS_FILE);
  assert.equal(statSync(file).mode & 0o777, 0o600);
  const status = JSON.parse(readFileSync(file, 'utf8'));
  assert.deepEqual([status.state, status.lamps, status.core], ['paired', 2, '1.0.0']);
  assert.ok(!readFileSync(file, 'utf8').includes('b'.repeat(64)));
  assert.ok(existsSync(file));
});

test('the plugin settings hold no lamps and use the custom settings page', () => {
  const schema = JSON.parse(readFileSync(new URL('../homebridge/config.schema.json',
    import.meta.url), 'utf8'));
  assert.equal(schema.customUi, true);
  assert.deepEqual(Object.keys(schema.schema.properties), ['name']);
});

test('a core with the side-keyed HomeKit API 1 is refused', async () => {
  const token = 'b'.repeat(64);
  const fetch = async (url, init) => {
    const body = JSON.stringify({ version: 1, roles: { right: { on: true } } });
    return new Response(body, { headers: {
      'X-LCC-Response': signResponse(token, init.headers['X-LCC-Nonce'], 200, body) } });
  };
  const client = new CoreClient({ endpoint: 'http://192.168.99.10:19880', token }, { fetch });
  await assert.rejects(client.state(), /HomeKit API 1 is not supported \(plugin expects 4\)/);
});

test('HomeKit writes become core intents; hue and saturation are sent as one color', async () => {
  const { platform, client } = harness();
  await platform.start();
  const service = platform.lamps.get(LEFT).service;
  await service.getCharacteristic(hap.Characteristic.On).handleSetRequest(false);
  await service.getCharacteristic(hap.Characteristic.Brightness).handleSetRequest(55);
  await Promise.all([
    service.getCharacteristic(hap.Characteristic.Hue).handleSetRequest(120),
    service.getCharacteristic(hap.Characteristic.Saturation).handleSetRequest(80),
  ]);
  await service.getCharacteristic(hap.Characteristic.ColorTemperature).handleSetRequest(300);
  assert.deepEqual(client.sent, [
    { device: LEFT, on: false },
    { device: LEFT, brightness: 55 },
    { device: LEFT, hue: 120, saturation: 80 },
    { device: LEFT, color_temperature: 300 },
  ]);
});

test('an unconfirmed intent is a HomeKit communication failure', async () => {
  const { platform, client } = harness();
  await platform.start();
  client.fail = true;
  const on = platform.lamps.get(RIGHT).service.getCharacteristic(hap.Characteristic.On);
  // HAP converts the thrown HapStatusError into the status sent to the controller.
  await assert.rejects(on.handleSetRequest(true),
    error => error === hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
});

function miredProps(service) {
  const { props } = service.getCharacteristic(hap.Characteristic.ColorTemperature);
  return [props.minValue, props.maxValue];
}

test('each lamp advertises its model white range before adaptive lighting is configured', async () => {
  const client = new FakeClient();
  client.lights[LEFT].color_temperature_range = [154, 370];
  const configured = [];
  const original = PlatformAccessory.prototype.configureController;
  PlatformAccessory.prototype.configureController = function configure(controller) {
    configured.push([this.UUID, miredProps(this.getService(hap.Service.Lightbulb))]);
    original.call(this, controller);
  };
  try {
    const { platform } = harness({ client });
    await platform.start();
  } finally {
    PlatformAccessory.prototype.configureController = original;
  }
  // The adaptive lighting controller reads these props and clamps its values to them.
  assert.deepEqual(configured, [
    [hap.uuid.generate(LEFT), [154, 370]],
    // A lamp without a range from the core keeps the HAP default.
    [hap.uuid.generate(RIGHT), DEFAULT_MIRED],
  ]);
});

test('a restored accessory takes the range; a changed or unusable one follows the core', async () => {
  const client = new FakeClient();
  client.lights[LEFT].color_temperature_range = [154, 455];
  // Cached by an earlier plugin version: the HAP default range.
  const restored = new PlatformAccessory('Mykola office L', hap.uuid.generate(LEFT));
  restored.addService(hap.Service.Lightbulb).getCharacteristic(hap.Characteristic.ColorTemperature);
  assert.deepEqual(miredProps(restored.getService(hap.Service.Lightbulb)), DEFAULT_MIRED);
  const { platform } = harness({ cached: [restored], client });
  await platform.start();
  const service = platform.lamps.get(LEFT).service;
  assert.equal(platform.lamps.get(LEFT).accessory, restored);
  assert.deepEqual(miredProps(service), [154, 455]);
  client.lights[LEFT] = { ...client.lights[LEFT], color_temperature_range: [154, 370] };
  await platform.poll();
  assert.deepEqual(miredProps(service), [154, 370]);
  // A value the core reports is inside the range and shown as it is.
  client.lights[LEFT] = { ...client.lights[LEFT], color_temperature: 370 };
  await platform.poll();
  assert.equal(service.getCharacteristic(hap.Characteristic.ColorTemperature).value, 370);
  client.lights[LEFT] = { ...client.lights[LEFT], color_temperature_range: [400, 300] };
  await platform.poll();
  assert.deepEqual(miredProps(service), DEFAULT_MIRED);
  // A list without the field (an older core) leaves the props as they are.
  client.lights[LEFT] = { ...client.lights[LEFT], color_temperature_range: [154, 370] };
  await platform.poll();
  delete client.lights[LEFT].color_temperature_range;
  await platform.poll();
  assert.deepEqual(miredProps(service), [154, 370]);
});

test('only a usable mired range inside the HAP limits is accepted', () => {
  assert.deepEqual(miredRange([154, 370]), [154, 370]);
  assert.deepEqual(miredRange([50, 500]), [50, 500]);
  for (const value of [null, undefined, [154], [154, 370, 400], [49, 370], [154, 501],
    [370, 370], [370, 154], [154.5, 370], ['154', '370'], { 0: 154, 1: 370 }]) {
    assert.equal(miredRange(value), null, JSON.stringify(value));
  }
});

test('polling mirrors the core state and marks the lamps unavailable only after a timeout', async () => {
  const { platform, client, time } = harness();
  await platform.start();
  const service = platform.lamps.get(LEFT).service;
  assert.equal(service.getCharacteristic(hap.Characteristic.On).value, true);
  assert.equal(service.getCharacteristic(hap.Characteristic.Brightness).value, 40);
  client.lights[LEFT] = { on: false, brightness: null, hue: 30, saturation: 100 };
  await platform.poll();
  assert.equal(service.getCharacteristic(hap.Characteristic.On).value, false);
  assert.equal(service.getCharacteristic(hap.Characteristic.Brightness).value, 40);
  assert.equal(service.getCharacteristic(hap.Characteristic.Hue).value, 30);
  client.fail = true;
  time.now += UNAVAILABLE_MS - 1;
  await platform.poll();
  assert.equal(service.getCharacteristic(hap.Characteristic.On).statusCode, 0);
  time.now += 1;
  await platform.poll();
  assert.equal(service.getCharacteristic(hap.Characteristic.On).statusCode,
    hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
});

test('an owner name from the core renames the accessory without changing identifiers', async () => {
  const { platform, client } = harness();
  await platform.start();
  const lamp = platform.lamps.get(LEFT);
  const accessory = lamp.accessory._associatedHAPAccessory;
  const info = accessory.getService(hap.Service.AccessoryInformation);
  const before = { ...identifiers(accessory), aid: accessory.aid, uuid: accessory.UUID };
  // No owner name from the core: the label of the new accessory stays.
  assert.equal(lamp.accessory.displayName, 'Mykola office L');
  client.lights[LEFT] = { on: true, name: '  Desk left  ' };
  await platform.poll();
  assert.equal(lamp.accessory.displayName, 'Desk left');
  assert.equal(accessory.displayName, 'Desk left');
  assert.equal(info.getCharacteristic(hap.Characteristic.Name).value, 'Desk left');
  assert.equal(info.getCharacteristic(hap.Characteristic.ConfiguredName).value, 'Desk left');
  assert.equal(platform.lamps.get(RIGHT).accessory.displayName, 'Mykola office R');
  assert.deepEqual({ ...identifiers(accessory), aid: accessory.aid, uuid: accessory.UUID }, before);
  // A later answer without a name keeps the last name; another name renames again.
  client.lights[LEFT] = { on: true };
  await platform.poll();
  assert.equal(lamp.accessory.displayName, 'Desk left');
  client.lights[LEFT] = { on: true, name: 'Left floor' };
  await platform.poll();
  assert.equal(lamp.accessory.displayName, 'Left floor');
});

test('the Lightbulb ConfiguredName always exists; Name follows only where the accessory has it', async () => {
  const { platform, client } = harness();
  await platform.start();
  const lamp = platform.lamps.get(LEFT);
  const { Characteristic } = hap;
  assert.equal(lamp.service.testCharacteristic(Characteristic.Name), false);
  assert.equal(lamp.service.getCharacteristic(Characteristic.ConfiguredName).value, 'Mykola office L');
  client.lights[LEFT] = { on: true, name: 'Desk left' };
  await platform.poll();
  // The renaming added no Name characteristic that would need a new IID.
  assert.equal(lamp.service.testCharacteristic(Characteristic.Name), false);
  assert.equal(lamp.service.getCharacteristic(Characteristic.ConfiguredName).value, 'Desk left');

  lamp.service.getCharacteristic(Characteristic.Name);
  client.lights[LEFT] = { on: true, name: 'Left floor' };
  await platform.poll();
  assert.equal(lamp.service.getCharacteristic(Characteristic.Name).value, 'Left floor');
  assert.equal(lamp.service.getCharacteristic(Characteristic.ConfiguredName).value, 'Left floor');
});

test('a new Lightbulb ConfiguredName takes the AccessoryInformation name Home already shows', async () => {
  const cached = new PlatformAccessory('Govee name', hap.uuid.generate(LEFT));
  cached.getService(hap.Service.AccessoryInformation)
    .setCharacteristic(hap.Characteristic.ConfiguredName, 'Desk left');
  cached.addService(hap.Service.Lightbulb);
  const { platform } = harness({ cached: [cached] });
  await platform.start();
  const lamp = platform.lamps.get(LEFT);
  assert.equal(lamp.service.getCharacteristic(hap.Characteristic.ConfiguredName).value, 'Desk left');
  assert.equal(lamp.info.getCharacteristic(hap.Characteristic.ConfiguredName).value, 'Desk left');
});

test('a Home rename of the Lightbulb ConfiguredName is sent to the core', async () => {
  const { platform, client } = harness();
  await platform.start();
  const lamp = platform.lamps.get(RIGHT);
  const accessory = lamp.accessory._associatedHAPAccessory;
  await lamp.service.getCharacteristic(hap.Characteristic.ConfiguredName)
    .handleSetRequest('  Table Lamp Test ');
  assert.deepEqual(client.sent, [{ device: RIGHT, name: 'Table Lamp Test' }]);
  assert.equal(lamp.accessory.displayName, 'Table Lamp Test');
  assert.equal(accessory.displayName, 'Table Lamp Test');
  const info = accessory.getService(hap.Service.AccessoryInformation);
  assert.equal(info.getCharacteristic(hap.Characteristic.Name).value, 'Table Lamp Test');
  assert.equal(info.getCharacteristic(hap.Characteristic.ConfiguredName).value, 'Table Lamp Test');
  // The next poll that carries the stored name changes nothing and sends nothing.
  client.lights[RIGHT] = { on: false, name: 'Table Lamp Test' };
  await platform.poll();
  assert.equal(client.sent.length, 1);
});

test('a Home rename of the AccessoryInformation ConfiguredName is sent to the core', async () => {
  const { platform, client } = harness();
  await platform.start();
  const lamp = platform.lamps.get(LEFT);
  const info = lamp.accessory._associatedHAPAccessory
    .getService(hap.Service.AccessoryInformation);
  await info.getCharacteristic(hap.Characteristic.ConfiguredName).handleSetRequest('Desk left');
  assert.deepEqual(client.sent, [{ device: LEFT, name: 'Desk left' }]);
  assert.equal(lamp.service.getCharacteristic(hap.Characteristic.ConfiguredName).value, 'Desk left');
});

test('a Home rename the core refuses fails the HomeKit write', async () => {
  const { platform, client } = harness();
  await platform.start();
  const lamp = platform.lamps.get(LEFT);
  client.fail = true;
  await assert.rejects(
    lamp.service.getCharacteristic(hap.Characteristic.ConfiguredName).handleSetRequest('Desk left'),
    error => error === hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
  // The refused name is not shown, so a later write of it is sent again.
  assert.equal(lamp.accessory.displayName, 'Mykola office L');
  client.fail = false;
  await lamp.service.getCharacteristic(hap.Characteristic.ConfiguredName).handleSetRequest('Desk left');
  assert.deepEqual(client.sent.map(intent => intent.name), ['Desk left', 'Desk left']);
});

test('an unusable name written in Home is refused without a request', async () => {
  const { platform, client } = harness();
  await platform.start();
  const lamp = platform.lamps.get(LEFT);
  const configured = lamp.service.getCharacteristic(hap.Characteristic.ConfiguredName);
  for (const name of ['', '   ', 'x'.repeat(65)]) {
    await assert.rejects(configured.handleSetRequest(name),
      error => error === hap.HAPStatus.INVALID_VALUE_IN_REQUEST);
  }
  assert.deepEqual(client.sent, []);
  assert.equal(lamp.accessory.displayName, 'Mykola office L');
});

test('a padded name written in Home is stored trimmed on the written characteristic', async () => {
  const { platform, client } = harness();
  await platform.start();
  const lamp = platform.lamps.get(LEFT);
  const configured = lamp.service.getCharacteristic(hap.Characteristic.ConfiguredName);
  await configured.handleSetRequest('  X ');
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(client.sent, [{ device: LEFT, name: 'X' }]);
  assert.equal(configured.value, 'X');
  const infoConfigured = lamp.info.getCharacteristic(hap.Characteristic.ConfiguredName);
  await infoConfigured.handleSetRequest(' Y');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(infoConfigured.value, 'Y');
  assert.equal(configured.value, 'Y');
});

test('a name the core pushed is not sent back', async () => {
  const { platform, client } = harness();
  await platform.start();
  const lamp = platform.lamps.get(LEFT);
  client.lights[LEFT] = { on: true, name: 'Desk' };
  await platform.poll();
  const configured = lamp.service.getCharacteristic(hap.Characteristic.ConfiguredName);
  const infoConfigured = lamp.info.getCharacteristic(hap.Characteristic.ConfiguredName);
  await configured.handleSetRequest('Desk');
  await infoConfigured.handleSetRequest(' Desk ');
  assert.deepEqual(client.sent, []);
  // The padded echo is not sent, but both ConfiguredNames still show the trimmed name.
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(infoConfigured.value, 'Desk');
  assert.equal(configured.value, 'Desk');
  await configured.handleSetRequest('Desk  ');
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(client.sent, []);
  assert.equal(configured.value, 'Desk');
  assert.equal(infoConfigured.value, 'Desk');
  // A newer core name that arrives before the deferred trim stays.
  await configured.handleSetRequest(' Desk');
  lamp.rename('Shelf');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(configured.value, 'Shelf');
  assert.equal(infoConfigured.value, 'Shelf');
});

test('an unusable core name is ignored; Homebridge updateDisplayName is preferred', async () => {
  const { platform, client } = harness();
  await platform.start();
  const lamp = platform.lamps.get(LEFT);
  const calls = [];
  lamp.accessory.updateDisplayName = name => { calls.push(name); lamp.accessory.displayName = name; };
  for (const name of ['', '   ', 'x'.repeat(65), 7, null]) {
    client.lights[LEFT] = { on: true, name };
    await platform.poll();
  }
  assert.deepEqual(calls, []);
  assert.equal(lamp.accessory.displayName, 'Mykola office L');
  client.lights[LEFT] = { on: true, name: 'Desk left' };
  await platform.poll();
  assert.deepEqual(calls, ['Desk left']);
});

test('requests are signed and never carry the credential itself', async () => {
  assert.equal(sign('b'.repeat(64), 'POST', '/homekit', '1000.000', 'c'.repeat(32),
    JSON.stringify({ role: 'left', on: true })),
  '7f700addbd1e66dda66bc369cb670882c6e92ce71c92c587658fbf9e2b21fa64');
  const token = 'b'.repeat(64);
  const seen = [];
  const fetch = async (url, init) => {
    seen.push({ url, init });
    const body = JSON.stringify({ accepted: true, version: 2, lights: {} });
    return new Response(body, { headers: {
      'X-LCC-Response': signResponse(token, init.headers['X-LCC-Nonce'], 200, body) } });
  };
  const client = new CoreClient({ endpoint: 'http://192.168.99.10:19880', token },
    { fetch, now: () => 1000000 });
  await client.set({ device: RIGHT, on: true });
  await client.set({ device: RIGHT, on: true });
  const [first, second] = seen;
  assert.equal(first.url, 'http://192.168.99.10:19880/homekit');
  assert.ok(!JSON.stringify(first.init).includes(token));
  const headers = first.init.headers;
  assert.equal(headers['X-LCC-Timestamp'], '1000.000');
  assert.equal(headers['X-LCC-Signature'], sign(token, 'POST', '/homekit', '1000.000',
    headers['X-LCC-Nonce'], first.init.body));
  assert.notEqual(headers['X-LCC-Nonce'], second.init.headers['X-LCC-Nonce']);
});

test('unsigned, altered or replayed core responses are not trusted', async () => {
  const token = 'b'.repeat(64);
  const forged = JSON.stringify({ accepted: true, version: 2, lights: { [RIGHT]: { on: true } } });
  let answer;
  const fetch = async (url, init) => answer(init.headers['X-LCC-Nonce']);
  const client = new CoreClient({ endpoint: 'http://192.168.99.10:19880', token }, { fetch });
  answer = () => new Response(forged);
  await assert.rejects(client.set({ device: RIGHT, on: true }), /not authentic/);
  answer = nonce => new Response(forged, { headers: {
    'X-LCC-Response': signResponse(token, nonce, 200, '{"accepted":true}') } });
  await assert.rejects(client.set({ device: RIGHT, on: true }), /not authentic/);
  answer = () => new Response(forged, { headers: {
    'X-LCC-Response': signResponse(token, 'd'.repeat(32), 200, forged) } });
  await assert.rejects(client.state(), /not authentic/);
});

test('a core with another HomeKit API version is refused before any write', async () => {
  const token = 'b'.repeat(64);
  let version = 3;
  const fetch = async (url, init) => {
    const body = JSON.stringify({ version, lights: { [RIGHT]: { on: true } } });
    return new Response(body, { headers: {
      'X-LCC-Response': signResponse(token, init.headers['X-LCC-Nonce'], 200, body) } });
  };
  const client = new CoreClient({ endpoint: 'http://192.168.99.10:19880', token }, { fetch });
  await assert.rejects(client.state(), /HomeKit API 3 is not supported \(plugin expects 4\)/);
  version = CORE_API;
  assert.deepEqual(await client.state(), { lights: { [RIGHT]: { on: true } }, core: null });
});

test('the core credential must be a private, well-formed file', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'tmp_plugin_credentials_'));
  try {
    const file = path.join(dir, 'lights-can-communicate-v2.json');
    const write = (value, mode = 0o600) => {
      writeFileSync(file, JSON.stringify(value));
      chmodSync(file, mode);
    };
    const token = 'b'.repeat(64);
    write({ version: 1, endpoint: 'http://192.168.99.10:19880', token });
    assert.deepEqual(readCredentials(file), { endpoint: 'http://192.168.99.10:19880', token });
    for (const [value, mode] of [
      [{ version: 1, endpoint: 'http://192.168.99.10:19880', token }, 0o644],
      [{ version: 1, endpoint: 'http://192.168.99.10:19880/x', token }, 0o600],
      [{ version: 1, endpoint: 'http://user:PRIVATE@host:1', token }, 0o600],
      [{ version: 1, endpoint: 'http://192.168.99.10:19880', token: 'PRIVATE' }, 0o600],
      [{ version: 1, endpoint: 'http://8.8.8.8:19880', token }, 0o600],
      [{ version: 1, endpoint: 'http://core.example:19880', token }, 0o600],
    ]) {
      write(value, mode);
      assert.throws(() => readCredentials(file), error => !error.message.includes('PRIVATE'));
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('the rehearsal reports exact reuse and flags missing or new identifiers', async () => {
  const { rehearse } = await import('../homebridge/tools/rehearse-identity.mjs');
  const bridge = new hap.Bridge('Govee', hap.uuid.generate('govee-child-bridge'));
  bridge.addBridgedAccessories([goveeAccessory('Mykola office L', LEFT),
    goveeAccessory('Mykola office R', RIGHT), goveeAccessory('Table Lamp', TABLE)]);
  const cache = new IdentifierCache('0E:00:00:00:00:02');
  bridge._assignIDs(cache);
  const report = rehearse(cache._cache, LAMPS);
  // Exactly one new identifier per lamp: the Lightbulb ConfiguredName.
  assert.deepEqual(report.map(item => [item.known, item.added, item.unused]),
    LAMPS.map(lamp => [true, [lightbulbConfiguredName({ UUID: hap.uuid.generate(lamp.deviceId) })], []]));
  // A cached characteristic the plugin does not publish would lose its IID.
  const extra = `${hap.uuid.generate(LEFT)}|${hap.Service.Lightbulb.UUID}|0000FFFF-0000-1000-8000-0026BB765291`;
  const changed = rehearse({ ...cache._cache, [extra]: 99 }, LAMPS);
  assert.deepEqual(changed[0].unused, [extra]);
  const unknown = rehearse({}, LAMPS);
  assert.equal(unknown[0].known, false);
});

test('pairing with a code writes the private credential and returns no key', async () => {
  const { pairWithCore } = await import('../homebridge/lib/pairing.js');
  const dir = mkdtempSync(path.join(tmpdir(), 'tmp_plugin_pairing_'));
  try {
    const token = 'b'.repeat(64);
    const calls = [];
    let answer = () => Response.json({ version: 1, endpoint: 'http://172.30.250.3:19880', token });
    const fetch = async (url, init) => { calls.push([url, init]); return answer(); };
    const result = await pairWithCore(dir, ' 172.30.250.3 ', '7KQ4-M2XD', { fetch });
    assert.deepEqual(result, { paired: true });
    assert.equal(calls[0][0], 'http://172.30.250.3:19881/api/homebridge/pair');
    assert.deepEqual(JSON.parse(calls[0][1].body), { code: '7KQ4-M2XD' });
    // A redirect could carry the code past the address check.
    assert.equal(calls[0][1].redirect, 'error');
    // Light Studio on another port: the owner enters the address as Studio shows it.
    await pairWithCore(dir, '172.30.250.3:20881', '7KQ4-M2XD', { fetch });
    assert.equal(calls[1][0], 'http://172.30.250.3:20881/api/homebridge/pair');
    const file = path.join(dir, 'lights-can-communicate-v2.json');
    assert.equal(statSync(file).mode & 0o777, 0o600);
    assert.deepEqual(readCredentials(file), { endpoint: 'http://172.30.250.3:19880', token });

    const refusals = [
      [() => new Response('{}', { status: 403 }), /Wrong or expired code/],
      [() => { throw new TypeError('fetch failed'); }, /does not answer/],
      // Another HTTP service reads like none: the page does not map open ports.
      [() => new Response('not found', { status: 404 }), /does not answer/],
      [() => Response.json({ version: 1, endpoint: 'http://8.8.8.8:19880', token }), /unusable/],
      [() => Response.json({ version: 1, endpoint: 'http://172.30.250.3:19880', token: 'x' }),
        /unusable/],
    ];
    for (const [reply, message] of refusals) {
      answer = reply;
      await assert.rejects(pairWithCore(dir, '172.30.250.3', 'code', { fetch }),
        error => message.test(error.message) && !error.message.includes(token));
    }
    await assert.rejects(pairWithCore(dir, 'core.example', 'code', { fetch }), /core address/);
    await assert.rejects(pairWithCore(dir, '8.8.8.8', 'code', { fetch }), /core address/);
    for (const bad of ['192.168.10.10', '127.0.0.1', '172.30.250.1', '172.30.250.7', '10.0.0.3',
      '172.30.250.3:0', '172.30.250.3:70000', '172.30.250.3:', 'http://172.30.250.3']) {
      await assert.rejects(pairWithCore(dir, bad, 'code', { fetch }), /core address/);
    }
    await assert.rejects(pairWithCore(dir, '172.30.250.3', ' ', { fetch }), /pairing code/);
    // A refused pairing keeps the earlier credential; no temporary file is left.
    assert.deepEqual(readCredentials(file).token, token);
    assert.deepEqual(readdirSync(dir).filter(name => name.endsWith('.tmp')), []);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

const ZONES = {
  top: { on: true, brightness: 70, color_temperature: null, hue: 30, saturation: 90 },
  ring: { on: true, brightness: 50, color_temperature: 250, hue: 200, saturation: 10 },
  lower: { on: false, brightness: 20, color_temperature: 300 },
};

function zonedHarness(options = {}) {
  const harnessed = harness(options);
  harnessed.client.lights[TABLE] = {
    on: true, brightness: 100, label: 'Floor', model: 'H60B0',
    color_temperature_range: [154, 370], zones: structuredClone(ZONES),
  };
  return harnessed;
}

const { Service: S, Characteristic: C } = hap;
const bulb = (accessory, subtype) => (subtype
  ? accessory.getServiceById(S.Lightbulb, subtype) : accessory.getService(S.Lightbulb));

test('a zoned lamp adds ring and lower services; the primary keeps the lamp name', async () => {
  const { platform } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  const bulbs = accessory.services.filter(service => service.UUID === S.Lightbulb.UUID);
  assert.deepEqual(bulbs.map(service => service.subtype), [undefined, 'ring', 'lower']);
  assert.equal(bulb(accessory, 'ring').displayName, 'Ring');
  assert.equal(bulb(accessory, 'lower').displayName, 'Lower');
  for (const subtype of ['ring', 'lower']) {
    const service = bulb(accessory, subtype);
    assert.equal(service.getCharacteristic(C.ConfiguredName).value, subtype === 'ring' ? 'Ring' : 'Lower');
    assert.deepEqual(miredProps(service), [154, 370]);
  }
  assert.equal(bulb(accessory).getCharacteristic(C.ConfiguredName).value, 'Floor');
});

test('a lamp without zones keeps one service', async () => {
  const { platform, updated } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(LEFT);
  assert.equal(accessory.services.filter(service => service.UUID === S.Lightbulb.UUID).length, 1);
  assert.equal(updated.length, 0);
});

test('a primary write sends zone top', async () => {
  const { platform, client } = zonedHarness();
  await platform.start();
  const service = bulb(platform.lamps.get(TABLE).accessory);
  await service.getCharacteristic(C.On).handleSetRequest(false);
  await service.getCharacteristic(C.Brightness).handleSetRequest(55);
  await Promise.all([
    service.getCharacteristic(C.Hue).handleSetRequest(120),
    service.getCharacteristic(C.Saturation).handleSetRequest(80),
  ]);
  await service.getCharacteristic(C.ColorTemperature).handleSetRequest(300);
  assert.deepEqual(client.sent, [
    { device: TABLE, zones: { top: false } },
    { device: TABLE, zone: 'top', brightness: 55 },
    { device: TABLE, zone: 'top', hue: 120, saturation: 80 },
    { device: TABLE, zone: 'top', color_temperature: 300 },
  ]);
});

test('ring and lower writes send their zone; each zone batches its own color', async () => {
  const { platform, client } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  const ring = bulb(accessory, 'ring');
  const lower = bulb(accessory, 'lower');
  const top = bulb(accessory);
  await ring.getCharacteristic(C.On).handleSetRequest(false);
  await lower.getCharacteristic(C.Brightness).handleSetRequest(33.4);
  await lower.getCharacteristic(C.ColorTemperature).handleSetRequest(200);
  await Promise.all([
    ring.getCharacteristic(C.Hue).handleSetRequest(10),
    top.getCharacteristic(C.Hue).handleSetRequest(300),
    ring.getCharacteristic(C.Saturation).handleSetRequest(20),
    top.getCharacteristic(C.Saturation).handleSetRequest(40),
  ]);
  const colors = client.sent.slice(3);
  assert.deepEqual(client.sent.slice(0, 3), [
    { device: TABLE, zones: { ring: false } },
    { device: TABLE, zone: 'lower', brightness: 33 },
    { device: TABLE, zone: 'lower', color_temperature: 200 },
  ]);
  assert.deepEqual(colors.sort((a, b) => a.zone.localeCompare(b.zone)), [
    { device: TABLE, zone: 'ring', hue: 10, saturation: 20 },
    { device: TABLE, zone: 'top', hue: 300, saturation: 40 },
  ]);
});

test('zones that Home switches together go to the core as one intent', async () => {
  const { platform, client } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  const all = on => Promise.all([undefined, 'ring', 'lower'].map(
    subtype => bulb(accessory, subtype).getCharacteristic(C.On).handleSetRequest(on)));
  await all(false);
  await all(true);
  assert.deepEqual(client.sent, [
    { device: TABLE, zones: { top: false, ring: false, lower: false } },
    { device: TABLE, zones: { top: true, ring: true, lower: true } },
  ]);
});

test('brightness 0 joins the zone batch as an Off; a written On wins over it', async () => {
  const { platform, client } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  const write = (subtype, type, value) => (
    bulb(accessory, subtype).getCharacteristic(type).handleSetRequest(value));
  await Promise.all([write(undefined, C.Brightness, 0), write(undefined, C.On, false),
    write('ring', C.On, false)]);
  await write('ring', C.Brightness, 0);
  await Promise.all([write('ring', C.On, true), write('ring', C.Brightness, 0)]);
  await Promise.all([write('ring', C.Brightness, 0), write('ring', C.On, true)]);
  assert.deepEqual(client.sent.map(item => item.zones), [
    { top: false, ring: false }, { ring: false }, { ring: true }, { ring: true }]);
});

test('a zone the core left off is shown off after HAP stored the written On', async t => {
  const { platform } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  await Promise.all([undefined, 'ring', 'lower'].map(
    subtype => bulb(accessory, subtype).getCharacteristic(C.On).handleSetRequest(true)));
  await bulb(accessory, 'ring').getCharacteristic(C.Brightness).handleSetRequest(0);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(bulb(accessory, 'lower').getCharacteristic(C.On).value, false);
  assert.equal(bulb(accessory, 'ring').getCharacteristic(C.Brightness).value, 50);
  // A queued color write of the same light does not hold the correction back.
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const dimmed = bulb(accessory, 'ring').getCharacteristic(C.Brightness).handleSetRequest(0);
  t.mock.timers.tick(99);
  const colored = bulb(accessory, 'ring').getCharacteristic(C.Hue).handleSetRequest(200);
  t.mock.timers.tick(1);
  await dimmed;
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(platform.lamps.get(TABLE).bulbs.find(item => item.zone === 'ring').pending);
  assert.equal(bulb(accessory, 'ring').getCharacteristic(C.Brightness).value, 50);
  t.mock.timers.tick(1000);
  await colored;
});

test('the lower light has no hue or saturation', async () => {
  const { platform } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  const lower = bulb(accessory, 'lower');
  assert.equal(lower.testCharacteristic(C.Hue), false);
  assert.equal(lower.testCharacteristic(C.Saturation), false);
  assert.equal(lower.testCharacteristic(C.ColorTemperature), true);
  const ring = bulb(accessory, 'ring');
  assert.equal(ring.testCharacteristic(C.Hue), true);
  assert.equal(ring.testCharacteristic(C.Saturation), true);
});

test('zone state updates each service; the top-level fields no longer drive the primary', async () => {
  const { platform, client } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  const read = (subtype, type) => bulb(accessory, subtype).getCharacteristic(type).value;
  assert.deepEqual([read(undefined, C.On), read(undefined, C.Brightness), read(undefined, C.Hue)],
    [true, 70, 30]);
  assert.deepEqual([read('ring', C.On), read('ring', C.Brightness), read('ring', C.Hue),
    read('ring', C.Saturation), read('ring', C.ColorTemperature)], [true, 50, 200, 10, 250]);
  assert.deepEqual([read('lower', C.On), read('lower', C.Brightness),
    read('lower', C.ColorTemperature)], [false, 20, 300]);
  client.lights[TABLE].zones.top.on = false;
  client.lights[TABLE].zones.lower = { on: true, brightness: 80, color_temperature: 154 };
  client.lights[TABLE].on = true;
  client.lights[TABLE].brightness = 5;
  await platform.poll();
  assert.equal(read(undefined, C.On), false);
  assert.equal(read(undefined, C.Brightness), 70, 'the top-level brightness is ignored');
  assert.equal(read('ring', C.On), true);
  assert.deepEqual([read('lower', C.On), read('lower', C.Brightness),
    read('lower', C.ColorTemperature)], [true, 80, 154]);
});

test('a write answer updates every zone service', async () => {
  const { platform, client } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  client.lights[TABLE].zones.ring.on = false;
  await bulb(accessory).getCharacteristic(C.Brightness).handleSetRequest(60);
  assert.equal(bulb(accessory, 'ring').getCharacteristic(C.On).value, false);
});

test('a Home rename of ring or lower stays local', async () => {
  const { platform, client } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  const configured = bulb(accessory, 'ring').getCharacteristic(C.ConfiguredName);
  await configured.handleSetRequest(' Halo ');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(configured.value, 'Halo');
  await assert.rejects(configured.handleSetRequest('  '),
    error => error === hap.HAPStatus.INVALID_VALUE_IN_REQUEST);
  assert.deepEqual(client.sent, []);
  assert.equal(accessory.displayName, 'Floor');
});

test('a Home rename of the primary of a zoned lamp is still sent to the core', async () => {
  const { platform, client } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  await bulb(accessory).getCharacteristic(C.ConfiguredName).handleSetRequest('Floor lamp');
  assert.deepEqual(client.sent, [{ device: TABLE, name: 'Floor lamp' }]);
});

test('a name from the core renames the primary and leaves ring and lower', async () => {
  const { platform, client } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  client.lights[TABLE].name = 'Reading lamp';
  await platform.poll();
  assert.equal(bulb(accessory).getCharacteristic(C.ConfiguredName).value, 'Reading lamp');
  assert.equal(bulb(accessory, 'ring').getCharacteristic(C.ConfiguredName).value, 'Ring');
});

test('markUnavailable fails every lightbulb of a restored zoned accessory', async () => {
  const restored = new PlatformAccessory('Floor', hap.uuid.generate(TABLE));
  restored.addService(S.Lightbulb, 'Floor');
  restored.addService(S.Lightbulb, 'Ring', 'ring');
  restored.addService(S.Lightbulb, 'Lower', 'lower');
  for (const subtype of [undefined, 'ring', 'lower']) bulb(restored, subtype).getCharacteristic(C.Brightness);
  const { platform, client, time } = zonedHarness({ cached: [restored] });
  client.fail = true;
  await platform.start();
  time.now += UNAVAILABLE_MS;
  await platform.poll();
  for (const subtype of [undefined, 'ring', 'lower']) {
    const service = bulb(restored, subtype);
    assert.equal(service.getCharacteristic(C.On).statusCode,
      hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE, `${subtype} On`);
    await assert.rejects(service.getCharacteristic(C.Brightness).handleSetRequest(10),
      error => error === hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
  }
  assert.deepEqual(client.sent, []);
});

test('an unavailable zoned lamp fails every service, and a list restores them', async () => {
  const { platform, client, time } = zonedHarness();
  await platform.start();
  const { accessory } = platform.lamps.get(TABLE);
  client.fail = true;
  time.now += UNAVAILABLE_MS;
  await platform.poll();
  for (const subtype of [undefined, 'ring', 'lower']) {
    assert.equal(bulb(accessory, subtype).getCharacteristic(C.On).statusCode,
      hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
  }
  client.fail = false;
  await platform.poll();
  for (const subtype of [undefined, 'ring', 'lower']) {
    assert.equal(bulb(accessory, subtype).getCharacteristic(C.On).statusCode, 0);
  }
  assert.equal(bulb(accessory, 'lower').getCharacteristic(C.On).value, false);
});

test('a restored zoned accessory gains missing zone services and is saved; its own are reused', async () => {
  const restored = new PlatformAccessory('Floor', hap.uuid.generate(TABLE));
  restored.addService(S.Lightbulb, 'Floor');
  restored.addService(S.Lightbulb, 'Halo', 'ring');
  const ring = bulb(restored, 'ring');
  const { platform, updated } = zonedHarness({ cached: [restored] });
  await platform.start();
  assert.equal(bulb(restored, 'ring'), ring);
  assert.equal(restored.services.filter(service => service.UUID === S.Lightbulb.UUID).length, 3);
  assert.deepEqual(updated, [[restored]]);
});

test('an accessory whose entry has no zones keeps the zone services it already has', async () => {
  const restored = new PlatformAccessory('Floor', hap.uuid.generate(TABLE));
  restored.addService(S.Lightbulb, 'Floor');
  const ring = restored.addService(S.Lightbulb, 'Ring', 'ring');
  const { platform, client } = harness({ cached: [restored] });
  client.lights[TABLE] = { on: true, label: 'Floor', model: 'H60B0' };
  await platform.start();
  assert.equal(restored.services.filter(service => service.UUID === S.Lightbulb.UUID).length, 2);
  assert.equal(bulb(restored, 'ring'), ring);
  await platform.lamps.get(TABLE).service.getCharacteristic(C.On).handleSetRequest(false);
  assert.deepEqual(client.sent, [{ device: TABLE, on: false }]);
});

test('zone services leave the identifiers of a lamp already on the bridge unchanged', async () => {
  const { rehearse } = await import('../homebridge/tools/rehearse-identity.mjs');
  const bridge = new hap.Bridge('Govee', hap.uuid.generate('govee-child-bridge'));
  bridge.addBridgedAccessories([goveeAccessory('Floor', TABLE)]);
  const cache = new IdentifierCache('0E:00:00:00:00:03');
  bridge._assignIDs(cache);
  const [plain] = rehearse(cache._cache, [{ deviceId: TABLE, name: 'Floor' }]);
  const [zoned] = rehearse(cache._cache, [{ deviceId: TABLE, name: 'Floor', zoned: true }]);
  assert.deepEqual(zoned.unused, [], 'no cached identifier is lost');
  assert.ok(zoned.added.length > plain.added.length);
  for (const key of plain.added) assert.ok(zoned.added.includes(key));
  const ringKeys = zoned.added.filter(key => key.split('|')[1] === hap.Service.Lightbulb.UUID
    && key.split('|')[2] === 'ring');
  assert.ok(ringKeys.length > 0, 'the new identifiers belong to the ring subtype');
});
