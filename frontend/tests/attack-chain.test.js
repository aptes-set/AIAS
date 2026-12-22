import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import AttackChainView from '@/components/AttackChainView.vue'

const chain = {
  candidate: [{ id: 'c1', claim: 'candidate claim', dimension: 'auth', evidence_ids: [] }],
  confirmed: [{ id: 'v1', claim: 'confirmed claim', dimension: 'authz', evidence_ids: ['EV-1'] }],
  dead: [{ id: 'd1', claim: 'dead claim', dimension: 'web', evidence_ids: [] }],
  edges: [{ from: 'v1', to: 'v1', status: 'confirmed', evidence_ids: ['EV-1'] }]
}

describe('AttackChainView', () => {
  it('renders three chain layers and edge evidence', () => {
    const wrapper = mount(AttackChainView, { props: { chain } })
    expect(wrapper.text()).toContain('candidate claim')
    expect(wrapper.text()).toContain('confirmed claim')
    expect(wrapper.text()).toContain('dead claim')
    expect(wrapper.text()).toContain('confirmed · 1 证据')
  })

  it('emits a node selection', async () => {
    const wrapper = mount(AttackChainView, { props: { chain } })
    await wrapper.find('.chain-node').trigger('click')
    expect(wrapper.emitted('select')?.[0]?.[0].id).toBe('c1')
  })

  it('does not turn a missing confidence score into 0%', () => {
    const wrapper = mount(AttackChainView, { props: { chain } })
    const candidate = wrapper.find('[data-test="chain-column-candidate"]').text()
    expect(candidate).toContain('置信度 —')
    expect(candidate).not.toContain('0%')
  })
})
