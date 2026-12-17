import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = resolve(__dirname, '../src/components')

function ruleBody(source, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const match = source.match(new RegExp(`${escaped}\\s*\\{([\\s\\S]*?)\\}`))
  return match ? match[1] : ''
}

describe('scrollable vertical flex lists', () => {
  it('keeps event cards at their natural height instead of shrinking to border lines', () => {
    const source = readFileSync(resolve(SRC, 'TaskEventStream.vue'), 'utf8')
    const list = ruleBody(source, '.event-list')
    const card = ruleBody(source, '.event-card')
    expect(list).toMatch(/display:\s*flex/)
    expect(list).toMatch(/flex-direction:\s*column/)
    expect(list).toMatch(/max-height:/)
    expect(list).toMatch(/overflow-y:\s*auto/)
    // Real-browser root cause: 166 event cards in a max-height flex column all
    // shrank to 2px borders while their children stayed clipped by overflow.
    expect(card).toMatch(/flex:\s*0\s+0\s+auto|flex-shrink:\s*0/)
  })

  it('keeps conversation cards from being compressed inside the message scroller', () => {
    const source = readFileSync(resolve(SRC, 'TaskConversation.vue'), 'utf8')
    const list = ruleBody(source, '.message-list')
    const card = ruleBody(source, '.message-card')
    expect(list).toMatch(/max-height:/)
    expect(list).toMatch(/overflow-y:\s*auto/)
    expect(card).toMatch(/flex:\s*0\s+0\s+auto|flex-shrink:\s*0/)
  })
})
