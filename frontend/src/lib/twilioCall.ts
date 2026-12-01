import { Call, Device } from '@twilio/voice-sdk'
import { apiClient } from './apiClient'

export interface TwilioCallOptions {
  /** Number the agent should treat as the caller ID ("" = hidden number) */
  callerNumber: string
  /** Record the call (Twilio records it, including a transfer to staff) */
  record: boolean
  onConnected: (info: { callSid: string }) => void
  onEnded: (message?: string) => void
}

/**
 * A real call to the agent through Twilio, placed from this browser (Twilio Voice SDK).
 * It takes exactly the same path as a patient phoning the clinic number, so transfers to staff
 * and Twilio recordings work. The browser's microphone and speaker are the "phone".
 */
export class TwilioCall {
  private device: Device | null = null
  private call: Call | null = null
  private ended = false

  constructor(private options: TwilioCallOptions) {}

  async start() {
    const { token } = await apiClient.browserCallToken()
    this.device = new Device(token, {
      codecPreferences: [Call.Codec.Opus, Call.Codec.PCMU],
      logLevel: 'warn',
    })
    // Read by the backend's inbound webhook (routers/clinic_twilio.py::_identify_caller)
    const params: Record<string, string> = { Record: this.options.record ? 'true' : 'false' }
    if (this.options.callerNumber) params.CallerNumber = this.options.callerNumber

    const call = await this.device.connect({ params })
    this.call = call
    call.on('accept', (c: Call) => this.options.onConnected({ callSid: c.parameters.CallSid || '' }))
    call.on('disconnect', () => this.finish())
    call.on('cancel', () => this.finish())
    call.on('reject', () => this.finish('The call was rejected.'))
    call.on('error', (err: { message?: string }) => this.finish(err?.message || 'The call failed.'))
  }

  setMuted(muted: boolean) {
    this.call?.mute(muted)
  }

  hangUp() {
    if (this.call) this.call.disconnect()
    else this.finish()
  }

  private finish(message?: string) {
    if (this.ended) return
    this.ended = true
    this.call = null
    this.device?.destroy()
    this.device = null
    this.options.onEnded(message)
  }
}
