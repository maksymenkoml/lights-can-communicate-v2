// The server of the plugin settings page in the Homebridge UI. It pairs with the
// core and reads the platform status; the key stays in the credential file.
import { HomebridgePluginUiServer, RequestError } from '@homebridge/plugin-ui-utils';
import { pairWithCore } from '../lib/pairing.js';
import { readStatus } from '../lib/status.js';

class UiServer extends HomebridgePluginUiServer {
  constructor() {
    super();
    this.onRequest('/pair', async (payload) => {
      try {
        return await pairWithCore(this.homebridgeStoragePath, payload?.address, payload?.code);
      } catch (error) {
        throw new RequestError(error.message, { status: 400 });
      }
    });
    this.onRequest('/status', () => readStatus(this.homebridgeStoragePath));
    this.ready();
  }
}

(() => new UiServer())();
