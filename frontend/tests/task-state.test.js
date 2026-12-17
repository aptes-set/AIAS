import { describe, expect, it } from 'vitest'
import {
  describeTaskEvent,
  eventLabel,
  formatTime,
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

  it('covers conversation/tool/stream event labels and explicit missing time', () => {
    expect(eventLabel('message')).toBe('任务消息')
    expect(eventLabel('tool_call')).toBe('工具调用')
    expect(eventLabel('tool_result')).toBe('工具结果')
    expect(eventLabel('thinking_delta')).toBe('推理增量')
    expect(eventLabel('text_delta')).toBe('文本增量')
    expect(eventLabel('final_text')).toBe('最终回复')
    expect(eventLabel('custom_event')).toBe('custom_event')
    expect(formatTime(null)).toBe('时间缺失')
    expect(formatTime(undefined)).toBe('时间缺失')
    expect(formatTime('')).toBe('时间缺失')
    expect(formatTime('2026-12-15T10:01:00')).not.toContain('—')
  })

  it('describeTaskEvent extracts text/tool/evidence/status fields, full payload and refs', () => {
    const payload = {
      thinking: '先检查订单归属，再验证越权读取。',
      tool_name: 'http_request',
      tool_call_id: 'call-77',
      arguments: { url: 'https://target.test/api/orders/42', note: '长参数'.repeat(40) },
      result: '200 OK',
      error: null,
      evidence_ids: ['ev-1', 'ev-2'],
      status: 'confirmed'
    }
    const display = describeTaskEvent({ seq: 3, type: 'tool_call', payload })
    expect(display.missing).toBe(false)
    expect(display.summary).toContain('先检查订单归属，再验证越权读取。')
    expect(display.summary).toContain('http_request')
    expect(display.summary).toContain('call-77')
    expect(display.summary).toContain('200 OK')
    expect(display.summary).toContain('confirmed')
    expect(display.summary).not.toContain('—')
    expect(display.fullText).toContain('"tool_call_id": "call-77"')
    expect(display.fullText).toContain('长参数'.repeat(40))
    expect(display.refs).toContain('tool_call_id: call-77')
    expect(display.refs).toContain('evidence_id: ev-1')
    expect(display.refs).toContain('evidence_id: ev-2')
  })

  it('describeTaskEvent parses string payload without truncation and marks missing fields explicitly', () => {
    const raw = JSON.stringify({
      message: '消息正文：完整中文 🚀',
      delta: '增量正文 '.repeat(80),
      content: JSON.stringify({ nested: '结构完整保留' })
    })
    const parsed = describeTaskEvent({ type: 'text_delta', payload: raw })
    expect(parsed.missing).toBe(false)
    expect(parsed.summary).toContain('消息正文：完整中文 🚀')
    expect(parsed.summary).toContain('增量正文 '.repeat(80).trim())
    expect(parsed.summary).toContain('结构完整保留')
    expect(parsed.fullText).toContain('"message": "消息正文：完整中文 🚀"')

    const missing = describeTaskEvent({ seq: 9, type: 'missing', payload: {}, createdAt: null })
    expect(missing.missing).toBe(true)
    expect(missing.summary).toBe('暂无内容（字段缺失）')
    expect(missing.fullText).toBe('{}')
    expect(missing.refs).toEqual([])
    expect(missing.summary).not.toContain('—')
    expect(formatTime(null)).toBe('时间缺失')

    const absent = describeTaskEvent({ seq: 10, type: 'missing', payload: null })
    expect(absent).toMatchObject({ summary: '暂无内容（字段缺失）', fullText: '', missing: true, refs: [] })
  })
})
