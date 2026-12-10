import Plivo from 'plivo-browser-sdk'
import { apiClient } from './apiClient'

export interface PlivoCallOptions {
  /** Number the agent should treat as the caller ID ("" = hidden number) */
  callerNumber: string
  /** Record the call (Plivo records it, including a transfer to staff) */
  record: boolean
  onConnected: (info: { callSid: string }) => void
  onEnded: (message?: string) => void
}

/** Header values Plivo accepts: letters, digits and _-+().% (max 120) */
function headerValue(value: string) {
  return value.replace(/[^a-zA-Z0-9_\-+().%]/g, '').slice(0, 120)
}

/**
 * A real call to the agent through Plivo, placed from this browser (Plivo Browser SDK).
 * The browser logs in as the clinic's Plivo endpoint and dials the clinic number, so the call takes
 * exactly the same path as a patient phoning the clinic: transfers and Plivo recordings work.
 * The browser's microphone and speaker are the "phone".
 */
export class PlivoCall {
  private plivo: Plivo | null = null
  private ended = false
  private inCall = false

  constructor(private options: PlivoCallOptions) {}

  async start() {
    const { token, dial } = await apiClient.browserCallToken()
    const plivo = new Plivo({ debug: 'ERROR', permOnClick: true, codecs: ['OPUS', 'PCMU'] } as never)
    this.plivo = plivo
    const client = plivo.client

    // Read by the backend's answer webhook (routers/clinic_plivo.py::plivo_inbound)
    const headers: Record<string, string> = { 'X-PH-Record': this.options.record ? 'true' : 'false' }
    const caller = headerValue(this.options.callerNumber)
    if (caller) headers['X-PH-CallerNumber'] = caller

    await new Promise<void>((resolve, reject) => {
      client.on('onLogin', () => {
        if (!client.call(dial || 'clinic', headers)) reject(new Error('The call could not be started.'))
        else resolve()
      })
      client.on('onLoginFailed', (cause: unknown) => {
        // Plivo sends a code (e.g. 10007) or a text; turn codes into names like INVALID_ACCESS_TOKEN_SIGNATURE
        const reason =
          typeof cause === 'number' || /^\d+$/.test(String(cause))
            ? client.getErrorStringByErrorCodes(Number(cause))
            : String(cause || 'login failed')
        console.error('Plivo login failed:', cause, reason)
        reject(new Error(`Could not sign in to Plivo (${reason}).`))
      })
      client.on('onWebrtcNotSupported', () => reject(new Error('This browser cannot place calls.')))
      client.on('onCallAnswered', (info: { callUUID?: string } | undefined) => {
        this.inCall = true
        this.options.onConnected({ callSid: info?.callUUID || client.getCallUUID() || '' })
      })
      client.on('onCallTerminated', () => this.finish())
      client.on('onCallFailed', (cause: unknown) => this.finish(`The call failed (${String(cause || 'unknown reason')}).`))
      if (!client.loginWithAccessToken(token))
        reject(new Error('Could not sign in to Plivo: the login token was not accepted by the Plivo browser SDK.'))
    }).catch((err) => {
      this.cleanup()
      throw err
    })
  }

  setMuted(muted: boolean) {
    const client = this.plivo?.client
    if (!client) return
    if (muted) client.mute()
    else client.unmute()
  }

  hangUp() {
    if (this.plivo && this.inCall) this.plivo.client.hangup()
    else if (this.plivo) {
      // Still ringing / connecting
      this.plivo.client.hangup()
      this.finish()
    } else this.finish()
  }

  private cleanup() {
    try {
      this.plivo?.client.logout()
    } catch {
      /* already logged out */
    }
    this.plivo = null
  }

  private finish(message?: string) {
    if (this.ended) return
    this.ended = true
    this.inCall = false
    this.cleanup()
    this.options.onEnded(message)
  }
}
