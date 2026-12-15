/**
 * One desk lamp. The service layout mirrors the accessory that the Govee
 * plugin published (AccessoryInformation plus one Lightbulb without subtype,
 * with adaptive lighting), so HAP-NodeJS resolves the same AID and IIDs from
 * the bridge identifier cache and Apple Home keeps its rooms and scenes.
 */
export const BATCH_MS = 30;
export const NAME_MAX = 64; // HAP limit of the Name characteristic
// ColorTemperature range in mired: the HAP limits, and the HAP default that a lamp
// keeps when the core names no range for its model.
export const MIRED_LIMITS = [50, 500];
export const DEFAULT_MIRED = [140, 500];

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
  const service = accessory.getService(hap.Service.Lightbulb);
  if (!service) return;
  const { Characteristic } = hap;
  const failure = () => {
    throw new hap.HapStatusError(hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE);
  };
  for (const type of [Characteristic.On, Characteristic.Brightness, Characteristic.Hue,
    Characteristic.Saturation, Characteristic.ColorTemperature]) {
    if (service.testCharacteristic(type)) service.getCharacteristic(type).onSet(failure);
  }
  service.updateCharacteristic(Characteristic.On,
    new hap.HapStatusError(hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE));
}

export class Lamp {
  constructor(api, accessory, lamp, client, log) {
    this.hap = api.hap;
    this.accessory = accessory;
    this.deviceId = lamp.deviceId;
    this.client = client;
    this.log = log;
    this.pending = null;
    this.values = {};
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

    this.service = accessory.getService(Service.Lightbulb) || accessory.addService(Service.Lightbulb);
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
    const characteristic = (type) => this.service.getCharacteristic(type);
    characteristic(Characteristic.On).onSet(value => this.send({ on: value === true }));
    characteristic(Characteristic.Brightness)
      .onSet(value => this.send({ brightness: Math.round(value) }));
    characteristic(Characteristic.Hue).onSet(value => this.send({ hue: value }, true));
    characteristic(Characteristic.Saturation).onSet(value => this.send({ saturation: value }, true));
    characteristic(Characteristic.ColorTemperature)
      .onSet(value => this.send({ color_temperature: Math.round(value) }));
    // The lamp turns dark outside its model's white range, so Home and adaptive
    // lighting must not offer more: the controller clamps its values to these props.
    this.advertise(lamp.colorTemperatureRange);

    accessory.configureController(new this.hap.AdaptiveLightingController(this.service, {
      controllerMode: this.hap.AdaptiveLightingControllerMode.AUTOMATIC,
    }));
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

  /** Hue and saturation arrive as separate writes; send them as one color. */
  send(fields, color = false) {
    if (!color) return this.forward(fields);
    if (!this.pending) {
      const pending = { fields: {} };
      pending.promise = new Promise(resolve => setTimeout(resolve, BATCH_MS)).then(() => {
        this.pending = null;
        const merged = {
          hue: this.values.hue ?? 0, saturation: this.values.saturation ?? 0, ...pending.fields,
        };
        return this.forward(merged);
      });
      this.pending = pending;
    }
    Object.assign(this.pending.fields, fields);
    return this.pending.promise;
  }

  async forward(fields) {
    try {
      const lights = await this.client.set({ device: this.deviceId, ...fields });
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
    const { Characteristic } = this.hap;
    if (state.name !== undefined) this.rename(state.name);
    if (state.color_temperature_range !== undefined) {
      this.advertise(state.color_temperature_range);
    }
    const apply = (type, key, value) => {
      if (value === null || value === undefined || this.values[key] === value) return;
      this.values[key] = value;
      this.service.updateCharacteristic(type, value);
    };
    if (typeof state.on === 'boolean') apply(Characteristic.On, 'on', state.on);
    if (Number.isInteger(state.brightness)) {
      apply(Characteristic.Brightness, 'brightness', state.brightness);
    }
    if (typeof state.hue === 'number') apply(Characteristic.Hue, 'hue', state.hue);
    if (typeof state.saturation === 'number') {
      apply(Characteristic.Saturation, 'saturation', state.saturation);
    }
    if (Number.isInteger(state.color_temperature)) {
      apply(Characteristic.ColorTemperature, 'color_temperature', state.color_temperature);
    }
  }

  unavailable() {
    this.values = {};
    this.service.updateCharacteristic(
      this.hap.Characteristic.On,
      new this.hap.HapStatusError(this.hap.HAPStatus.SERVICE_COMMUNICATION_FAILURE),
    );
  }
}
