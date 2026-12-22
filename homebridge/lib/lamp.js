/**
 * One desk lamp. The service layout mirrors the accessory that the Govee
 * plugin published (AccessoryInformation plus one Lightbulb without subtype,
 * with adaptive lighting), so HAP-NodeJS resolves the same AID and IIDs from
 * the bridge identifier cache and Apple Home keeps its rooms and scenes. Only a
 * sectioned lamp (the core lists `zones` for it, the H60B0 floor lamp) gets two
 * more Lightbulb services after the primary, subtypes `ring` and `lower`; every
 * other lamp keeps exactly the layout above.
 */
export const BATCH_MS = 30;
// Home switches the lights of a sectioned lamp with one write per light; those within
// this window go to the core as one intent. A lone section switch ends a Govee app scene.
export const ZONE_BATCH_MS = 100;
export const NAME_MAX = 64; // HAP limit of the Name characteristic
// ColorTemperature range in mired: the HAP limits, and the HAP default that a lamp
// keeps when the core names no range for its model.
export const MIRED_LIMITS = [50, 500];
export const DEFAULT_MIRED = [140, 500];
// The white of a zone of a sectioned lamp: 6500 K down to 2700 K.
export const ZONE_MIRED = [154, 370];
/** The extra Lightbulb services of a sectioned lamp; the primary one drives zone `top`. */
export const ZONE_SERVICES = [
  { zone: 'ring', name: 'Ring', color: true },
  { zone: 'lower', name: 'Lower', color: false },
];

/** The core's `[min, max]` mired of a lamp's white, or null when it is unusable. */
export function miredRange(value) {
  if (!Array.isArray(value) || value.length !== 2 || !value.every(Number.isInteger)) return null;
  const [min, max] = value;
  return MIRED_LIMITS[0] <= min && min < max && max <= MIRED_LIMITS[1] ? [min, max] : null;
}

/**
 * A restored accessory before a signed list confirms its lamp (core away, key
 * revoked): writes fail and On reads as not responding, so Apple Home never
 * shows a change that no lamp received. A Lamp replaces these handlers.
 */
export function markUnavailable(hap, accessory) {
  const { Characteristic } = hap;
  const failure = () => {
    throw new hap.HapStatusError(hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
  };
  // Every Lightbulb, the zone services of a sectioned lamp included.
  for (const service of accessory.services ?? []) {
    if (service.UUID !== hap.Service.Lightbulb.UUID) continue;
    for (const type of [Characteristic.On, Characteristic.Brightness, Characteristic.Hue,
      Characteristic.Saturation, Characteristic.ColorTemperature]) {
      if (service.testCharacteristic(type)) service.getCharacteristic(type).onSet(failure);
    }
    service.updateCharacteristic(Characteristic.On,
      new hap.HapStatusError(hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE));
  }
}

export class Lamp {
  constructor(api, accessory, lamp, client, log) {
    this.hap = api.hap;
    this.accessory = accessory;
    this.deviceId = lamp.deviceId;
    this.client = client;
    this.log = log;
    // A sectioned lamp keeps its look per zone: the primary service drives `top`.
    this.zoned = lamp.zoned === true;
    this.added = false;
    const { Service, Characteristic } = this.hap;
    // Accessories cached by an older plugin still carry the side they were bound to.
    delete accessory.context.role;
    accessory.context.deviceId = lamp.deviceId;

    const info = this.info = accessory.getService(Service.AccessoryInformation)
      || accessory.addService(Service.AccessoryInformation);
    info.setCharacteristic(Characteristic.Manufacturer, 'Govee')
      .setCharacteristic(Characteristic.Model, lamp.model || 'Govee lamp')
      .setCharacteristic(Characteristic.SerialNumber, lamp.deviceId);
    // The Govee plugin adds ConfiguredName here when it creates an accessory;
    // without it the cached IID would expire. Home writes it on renames, so an
    // existing value is kept.
    if (!info.testCharacteristic(Characteristic.ConfiguredName)) {
      info.setCharacteristic(Characteristic.ConfiguredName, lamp.name);
    }

    // The primary Lightbulb is the one without subtype (a zone service never is).
    this.service = accessory.services.find(
      service => service.UUID === Service.Lightbulb.UUID && !service.subtype)
      || accessory.addService(Service.Lightbulb);
    this.primary = { zone: this.zoned ? 'top' : null, service: this.service, values: {}, pending: null };
    this.bulbs = [this.primary];
    this.pendingSwitches = null;
    // The Lightbulb ConfiguredName is what Apple Home writes when the owner
    // renames the lamp. It is the one identifier beyond the Govee plugin's. A new one
    // takes the name Home already shows (the AccessoryInformation ConfiguredName), so a
    // clean install does not push a different name to Apple Home.
    if (!this.service.testCharacteristic(Characteristic.ConfiguredName)) {
      this.service.addOptionalCharacteristic(Characteristic.ConfiguredName);
      const shown = info.getCharacteristic(Characteristic.ConfiguredName).value;
      this.service.setCharacteristic(
        Characteristic.ConfiguredName,
        typeof shown === 'string' && shown !== '' ? shown : accessory.displayName);
    }
    for (const service of [info, this.service]) {
      const configured = service.getCharacteristic(Characteristic.ConfiguredName);
      configured.onSet(name => this.setName(name));
    }
    this.wire(this.primary, true);
    // The lamp turns dark outside its model's white range, so Home and adaptive
    // lighting must not offer more: the controller clamps its values to these props.
    this.advertise(lamp.colorTemperatureRange);

    if (this.zoned) {
      for (const spec of ZONE_SERVICES) this.bulbs.push(this.addZone(spec));
    }

    accessory.configureController(new this.hap.AdaptiveLightingController(this.service, {
      controllerMode: this.hap.AdaptiveLightingControllerMode.AUTOMATIC,
    }));
  }

  /** Send a bulb's HomeKit writes to the core; `color` bulbs also take hue and saturation. */
  wire(bulb, color) {
    const { Characteristic } = this.hap;
    const characteristic = (type) => bulb.service.getCharacteristic(type);
    characteristic(Characteristic.On).onSet(value => (bulb.zone
      ? this.switchZone(bulb.zone, value === true) : this.send(bulb, { on: value === true })));
    characteristic(Characteristic.Brightness)
      .onSet(value => (bulb.zone && Math.round(value) === 0
        ? this.switchZone(bulb.zone, false, true) : this.send(bulb, { brightness: Math.round(value) })));
    if (color) {
      characteristic(Characteristic.Hue).onSet(value => this.send(bulb, { hue: value }, true));
      characteristic(Characteristic.Saturation)
        .onSet(value => this.send(bulb, { saturation: value }, true));
    }
    characteristic(Characteristic.ColorTemperature)
      .onSet(value => this.send(bulb, { color_temperature: Math.round(value) }));
  }

  /**
   * The ring or lower light of a sectioned lamp: a Lightbulb with its own subtype.
   * Home may rename it; that name stays in Home (it is not a lamp name).
   */
  addZone({ zone, name, color }) {
    const { Service, Characteristic } = this.hap;
    let service = this.accessory.getServiceById(Service.Lightbulb, zone);
    if (!service) {
      service = this.accessory.addService(Service.Lightbulb, name, zone);
      this.added = true;
    }
    if (!service.testCharacteristic(Characteristic.ConfiguredName)) {
      service.addOptionalCharacteristic(Characteristic.ConfiguredName);
      service.setCharacteristic(Characteristic.ConfiguredName, name);
    }
    service.getCharacteristic(Characteristic.ConfiguredName)
      .onSet(value => this.renameZone(service, value));
    const bulb = { zone, service, values: {}, pending: null };
    this.wire(bulb, color);
    const [minValue, maxValue] = ZONE_MIRED;
    const white = service.getCharacteristic(Characteristic.ColorTemperature);
    if (white.props.minValue !== minValue || white.props.maxValue !== maxValue) {
      white.setProps({ minValue, maxValue });
    }
    return bulb;
  }

  /** A zone name written in Home is kept as written, trimmed; the core never sees it. */
  renameZone(service, name) {
    const value = typeof name === 'string' ? name.trim() : '';
    if (!value || value.length > NAME_MAX) {
      throw new this.hap.HapStatusError(this.hap.HAPStatus.INVALID_VALUE_IN_REQUEST);
    }
    if (name !== value) {
      setImmediate(() => service.updateCharacteristic(this.hap.Characteristic.ConfiguredName, value));
    }
  }

  /** Advertise the lamp's white range; without a usable one, the HAP default. */
  advertise(value) {
    const [minValue, maxValue] = miredRange(value) ?? DEFAULT_MIRED;
    const characteristic = this.service.getCharacteristic(this.hap.Characteristic.ColorTemperature);
    if (characteristic.props.minValue === minValue && characteristic.props.maxValue === maxValue) {
      return;
    }
    characteristic.setProps({ minValue, maxValue });
  }

  /** Hue and saturation arrive as separate writes; send them as one color, per bulb. */
  send(bulb, fields, color = false) {
    if (!color) return this.forward(bulb, fields);
    if (!bulb.pending) {
      const pending = { fields: {} };
      pending.promise = new Promise(resolve => setTimeout(resolve, BATCH_MS)).then(() => {
        bulb.pending = null;
        const merged = {
          hue: bulb.values.hue ?? 0, saturation: bulb.values.saturation ?? 0, ...pending.fields,
        };
        return this.forward(bulb, merged);
      });
      bulb.pending = pending;
    }
    Object.assign(bulb.pending.fields, fields);
    return bulb.pending.promise;
  }

  /**
   * Send the zones that Home switches together as one intent. Brightness 0 is an Off
   * too, but an On or Off written with it wins, in any order.
   */
  switchZone(zone, on, dimmed = false) {
    if (!this.pendingSwitches) {
      const pending = { dimmed: {}, zones: {} };
      pending.promise = new Promise(resolve => setTimeout(resolve, ZONE_BATCH_MS)).then(async () => {
        this.pendingSwitches = null;
        await this.submit({ device: this.deviceId, zones: { ...pending.dimmed, ...pending.zones } });
        // HAP stores the written values once the write handlers return. The core may
        // have left a zone as it was, so its answer is shown again right after.
        setImmediate(() => this.settle());
      });
      this.pendingSwitches = pending;
    }
    this.pendingSwitches[dimmed ? 'dimmed' : 'zones'][zone] = on;
    return this.pendingSwitches.promise;
  }

  /** Show the core's last On and brightness of each zone where HAP kept a written value. */
  settle() {
    const { Characteristic } = this.hap;
    // A newer write is on its way: its own answer is shown instead.
    if (this.pendingSwitches) return;
    for (const { service, values, pending } of this.bulbs) {
      if (pending) continue;
      for (const [type, value] of [[Characteristic.On, values.on],
        [Characteristic.Brightness, values.brightness]]) {
        if (value !== undefined && service.getCharacteristic(type).value !== value) {
          service.updateCharacteristic(type, value);
        }
      }
    }
  }

  async forward(bulb, fields) {
    // A sectioned lamp refuses whole-lamp brightness and color: name the zone.
    const intent = bulb.zone
      ? { device: this.deviceId, zone: bulb.zone, ...fields }
      : { device: this.deviceId, ...fields };
    return this.submit(intent);
  }

  async submit(intent) {
    try {
      const lights = await this.client.set(intent);
      this.update(lights?.[this.deviceId]);
    } catch (error) {
      this.log.warn(`${this.accessory.displayName}: ${error.message}`);
      throw new this.hap.HapStatusError(this.hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
    }
  }

  /**
   * A rename written in Apple Home goes to the core, which stores it for Light
   * Studio and the other bridges. The name is shown only after the core took
   * it; a name the core pushed itself is not sent back, but a padded write of it
   * is still put back trimmed.
   */
  async setName(name) {
    const value = typeof name === 'string' ? name.trim() : '';
    if (!value || value.length > NAME_MAX) {
      throw new this.hap.HapStatusError(this.hap.HAPStatus.INVALID_VALUE_IN_REQUEST);
    }
    if (value !== this.appliedName) {
      try {
        await this.client.set({ device: this.deviceId, name: value });
      } catch (error) {
        this.log.warn(`${this.accessory.displayName}: ${error.message}`);
        throw new this.hap.HapStatusError(this.hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
      }
      this.rename(value);
    }
    // HAP stores the raw written string once this handler returns (ConfiguredName
    // has no write response), so put the trimmed name back on both right after: the
    // applied one, because the core may have sent a newer name meanwhile.
    if (name !== value) {
      const { ConfiguredName } = this.hap.Characteristic;
      setImmediate(() => {
        for (const service of [this.info, this.service]) {
          service.updateCharacteristic(ConfiguredName, this.appliedName);
        }
      });
    }
  }

  /**
   * Show the owner's name from Light Studio or from a Home rename. Only
   * display names change: UUID, AID and IID stay, so rooms, scenes and
   * automations survive. Both ConfiguredNames and the AccessoryInformation
   * Name follow; the Lightbulb Name is updated only where the accessory
   * already has it, so no further characteristic (and no IID) is added.
   */
  rename(name) {
    const value = typeof name === 'string' ? name.trim() : '';
    if (!value || value.length > NAME_MAX || value === this.appliedName) return;
    this.appliedName = value;
    const { Characteristic } = this.hap;
    if (typeof this.accessory.updateDisplayName === 'function') {
      this.accessory.updateDisplayName(value);
    } else {
      this.accessory.displayName = value;
      this.accessory._associatedHAPAccessory.displayName = value;
    }
    this.info.updateCharacteristic(Characteristic.Name, value);
    this.info.updateCharacteristic(Characteristic.ConfiguredName, value);
    for (const type of [Characteristic.Name, Characteristic.ConfiguredName]) {
      if (type && this.service.testCharacteristic(type)) this.service.updateCharacteristic(type, value);
    }
    this.log.info?.(`Name from Light Studio: ${value}`);
  }

  /** Apply the core's state; unknown values keep the last known HomeKit value. */
  update(state) {
    if (!state || typeof state !== 'object') return;
    if (state.name !== undefined) this.rename(state.name);
    if (state.color_temperature_range !== undefined) {
      this.advertise(state.color_temperature_range);
    }
    const zones = this.zoned && state.zones && typeof state.zones === 'object' ? state.zones : null;
    for (const bulb of this.bulbs) {
      // A sectioned lamp's whole-lamp fields no longer change: each service reads its zone.
      const source = bulb.zone ? zones?.[bulb.zone] : state;
      if (source && typeof source === 'object') this.show(bulb, source);
    }
  }

  show(bulb, state) {
    const { Characteristic } = this.hap;
    const apply = (type, key, value) => {
      if (value === null || value === undefined || bulb.values[key] === value) return;
      bulb.values[key] = value;
      bulb.service.updateCharacteristic(type, value);
    };
    if (typeof state.on === 'boolean') apply(Characteristic.On, 'on', state.on);
    if (Number.isInteger(state.brightness)) {
      apply(Characteristic.Brightness, 'brightness', state.brightness);
    }
    if (typeof state.hue === 'number' && bulb.service.testCharacteristic(Characteristic.Hue)) {
      apply(Characteristic.Hue, 'hue', state.hue);
    }
    if (typeof state.saturation === 'number'
      && bulb.service.testCharacteristic(Characteristic.Saturation)) {
      apply(Characteristic.Saturation, 'saturation', state.saturation);
    }
    if (Number.isInteger(state.color_temperature)) {
      apply(Characteristic.ColorTemperature, 'color_temperature', state.color_temperature);
    }
  }

  unavailable() {
    for (const bulb of this.bulbs) {
      bulb.values = {};
      bulb.service.updateCharacteristic(
        this.hap.Characteristic.On,
        new this.hap.HapStatusError(this.hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE),
      );
    }
  }
}
