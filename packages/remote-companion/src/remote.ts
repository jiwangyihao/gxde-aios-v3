import { immutable } from './state.js';

/** Narrow observed service surface; upstream 0.6.9 public.d.ts omits service types.
 * ds-harness-remote/dist/index.js:120264-120305,120313-120321,112810-112822.
 * Do not widen this to currentIdentity(), control mutations, or a generic RPC.
 */
export interface NativeHostStatus {
  readonly deviceId?: string;
  readonly configured: boolean;
  readonly online: boolean;
  readonly reconnecting: boolean;
  readonly authorized: boolean;
  readonly connectedClients: readonly { deviceId: string; name: string; platform?: string; mode?: string }[];
}

export interface NativeRemoteHost {
  hostStatus(): NativeHostStatus;
  pairingControl(action: 'status', input: Record<string, never>): Promise<NativePairingView | undefined>;
}

export interface NativePairingView {
  readonly sessionId: string;
  readonly state: string;
  readonly expiresAt: number;
  readonly hostFingerprint: string;
  readonly localSaved: boolean;
  readonly canRetry: boolean;
  readonly mobile?: { readonly deviceId: string; readonly name: string; readonly fingerprint: string };
  /** Sensitive native field: never retain it in public presentation state. */
  readonly qrPayload?: string;
}

export type PairingSummary = Pick<NativePairingView, 'sessionId' | 'state' | 'expiresAt' | 'hostFingerprint' | 'localSaved' | 'canRetry' | 'mobile'>;

export interface RemoteStatus {
  readonly available: boolean;
  readonly hostId: string | null;
  readonly configured: boolean;
  /** Relay/control registration, not proof that a mobile peer is connected. */
  readonly online: boolean;
  readonly reconnecting: boolean;
  readonly authorized: boolean;
  readonly connectedClients: readonly { readonly deviceId: string; readonly name: string; readonly platform?: string; readonly mode?: string }[];
  readonly pairing: PairingSummary | null;
  readonly errorCode?: 'native-status-unavailable' | 'native-pairing-unavailable';
}

export function unavailableRemote(hostId: string | null): RemoteStatus {
  return immutable({ available: false, hostId, configured: false, online: false, reconnecting: false, authorized: false, connectedClients: [], pairing: null });
}

/** Explicit allow-list projection. QR, scanSecret, authorization/account data and
 * server URLs stay with ds-harness-remote's trusted local control route/UI.
 * Never serialize the native source object or include its error messages.
 */
export async function readRemoteStatus(native: NativeRemoteHost, hostId: string | null): Promise<RemoteStatus> {
  let host: NativeHostStatus;
  try {
    host = native.hostStatus();
  } catch {
    return immutable({ ...unavailableRemote(hostId), errorCode: 'native-status-unavailable' });
  }
  let view: NativePairingView | undefined;
  let errorCode: RemoteStatus['errorCode'];
  if (host.configured) {
    try {
      view = await native.pairingControl('status', {});
    } catch {
      errorCode = 'native-pairing-unavailable';
    }
  }
  return projectRemoteStatus(host, view, hostId, errorCode);
}

/** W4's local presentation adapter can reuse this exact credential-free projection. */
export function projectRemoteStatus(host: NativeHostStatus, view?: NativePairingView, hostId: string | null = null, errorCode?: RemoteStatus['errorCode']): RemoteStatus {
  const pairing: PairingSummary | null = view ? {
    sessionId: view.sessionId,
    state: view.state,
    expiresAt: view.expiresAt,
    hostFingerprint: view.hostFingerprint,
    localSaved: view.localSaved,
    canRetry: view.canRetry,
    ...(view.mobile ? { mobile: { deviceId: view.mobile.deviceId, name: view.mobile.name, fingerprint: view.mobile.fingerprint } } : {}),
  } : null;
  return immutable({
    available: true,
    hostId: hostId ?? host.deviceId ?? null,
    configured: host.configured,
    online: host.online,
    reconnecting: host.reconnecting,
    authorized: host.authorized,
    connectedClients: host.connectedClients.map(client => ({
      deviceId: client.deviceId,
      name: client.name,
      ...(client.platform === undefined ? {} : { platform: client.platform }),
      ...(client.mode === undefined ? {} : { mode: client.mode }),
    })),
    pairing,
    ...(errorCode ? { errorCode } : {}),
  });
}
