import { describe, expect, it } from 'vitest'
import {
  isTerminal,
  isWaiting,
  stateKind,
  stateLabel,
  waitingPrompt
} from '@/utils/taskState'

describe('taskState', () => {
  it('maps every waiting state to a human prompt', () => {
    expect(stateLabel('waiting_captcha')).toBe('等待验证码')
    expect(isWaiting('waiting_credential')).toBe(true)
    expect(waitingPrompt('waiting_captcha').title).toContain('验证码')
    expect(waitingPrompt('waiting_approval').action).toContain('批准')
  })

  it('classifies terminal and active states', () => {
    expect(isTerminal('done')).toBe(true)
    expect(isTerminal('stopped')).toBe(true)
    expect(isTerminal('finalizing')).toBe(false)
    expect(stateKind('running')).toBe('running')
    expect(stateKind('waiting_credential')).toBe('waiting')
  })
})
