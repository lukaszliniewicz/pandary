import { newUuid } from "$lib/browserCrypto";
import type { DeviceInput } from "$lib/api/types";

const STORAGE_KEY = "pandary.browser-device-id";
let volatileInstallationHint: string | null = null;

function stableDeviceId(): string {
  // This hint identifies the browser installation. The server publishes a
  // separately scoped session device_id. It must not replace this request ID.
  if (volatileInstallationHint) return volatileInstallationHint;
  try {
    const existing = globalThis.localStorage?.getItem(STORAGE_KEY);
    if (existing) {
      volatileInstallationHint = existing;
      return existing;
    }
    const created = newUuid();
    globalThis.localStorage?.setItem(STORAGE_KEY, created);
    volatileInstallationHint = created;
    return created;
  } catch {
    volatileInstallationHint = newUuid();
    return volatileInstallationHint;
  }
}

export function browserDevice(): DeviceInput {
  const platform = globalThis.navigator?.platform?.trim();
  return {
    id: stableDeviceId(),
    display_name: platform ? `${platform} browser` : "Web browser",
    platform: "web",
    app_version: "0.2.0-alpha.1",
    api_version: "v1",
  };
}
