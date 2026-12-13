import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { App } from './App'
import type { Backend, Doc } from './backend'
import { ErrorBoundary, pct, reach } from './ui'
import { stripPos } from './Reports'
import { entryOf, lanes, offered } from './Calendar'

afterEach(cleanup)

function fake(data: Record<string, Doc[]>, docs: Record<string, Doc> = {}, status = 200, reply?: (path: string) => Response) {
  const subs: Record<string, (d: Doc[]) => void> = {}
  const b = {
    subscribe: vi.fn((col: string, _lab: string, cb: (d: Doc[]) => void) => { subs[col] = cb; cb(data[col] ?? []); return () => {} }),
    subscribeDoc: vi.fn((path: string[], cb: (d: Doc | null) => void) => { cb(docs[path.join('/')] ?? null); return () => {} }),
    request: vi.fn(async (p: string, _i?: unknown) => reply?.(p) ?? new Response('{"detail":"SECRET internal text"}', { status })),
  }
  return { b: b as unknown as Backend & typeof b, push: (col: string, d: Doc[]) => act(() => subs[col](d)) }
}
const show = (b: Backend, role = 'staff') =>
  render(<App backend={b} session={{ email: 'a@x.test', labId: 'lab-1', role }} onSignOut={() => {}} />)
const tab = (n: string) => userEvent.click(screen.getByRole('button', { name: new RegExp('^' + n) }))
const PATIENTS = [{ id: 'p1', name: 'Asha Rao' }]

describe('portal', () => {
  it('every listener filters by the lab', () => {
    const { b } = fake({})
    show(b)
    const cols = ['patients', 'reports', 'calls', 'escalations', 'actions', 'slots']
    for (const c of cols) expect(b.subscribe).toHaveBeenCalledWith(c, 'lab-1', expect.any(Function), expect.any(Function))
  })

  it('shows role and lab in the header', () => {
    show(fake({}).b, 'supervisor')
    expect(screen.getByText('a@x.test')).toBeTruthy()
    expect(screen.getByText('supervisor · lab lab-1')).toBeTruthy()
  })

  it('renders model and patient text as literal text', async () => {
    const evil = '<img src=x onerror=alert(1)>'
    const { b } = fake({ patients: PATIENTS, calls: [{ id: 'c1', status: 'completed', patientId: 'p1' }] },
      { 'calls/c1/outcome/final': { id: 'final', summary: evil, requests: [evil], safetyFlags: [evil] } })
    const { container } = show(b)
    await tab('Calls')
    expect(screen.getAllByText(evil).length).toBe(3)
    expect(container.querySelector('img')).toBeNull()
  })

  it('needs_review requires the confirm step and sends confirmUnknown true', async () => {
    const { b } = fake({ patients: PATIENTS, reports: [{ id: 'r1', status: 'needs_review', patientId: 'p1', tests: [{ name: 'HGB', value: '?', flag: 'unknown' }] }] })
    show(b)
    await tab('Reports')
    await userEvent.click(screen.getByRole('button', { name: /Asha Rao/ }))
    expect(screen.queryByRole('button', { name: 'Schedule call' })).toBeNull()
    expect(screen.getByText('Needs a check')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Confirm unknown values and schedule' }))
    const [path, init] = b.request.mock.calls.find(([p]) => p.endsWith('/schedule')) as any
    expect(path).toBe('/api/reports/r1/schedule')
    expect(init.json).toEqual({ confirmUnknown: true })
  })

  it('a parsed report schedules with confirmUnknown false', async () => {
    const { b } = fake({ patients: PATIENTS, reports: [{ id: 'r1', status: 'parsed', patientId: 'p1', tests: [] }] })
    show(b)
    await tab('Reports')
    await userEvent.click(screen.getByRole('button', { name: /Asha Rao/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Schedule call' }))
    expect((b.request.mock.calls.find(([p]) => p.endsWith('/schedule')) as any)[1].json).toEqual({ confirmUnknown: false })
  })

  const esc = [{ id: 'e1', status: 'open', reason: 'critical_value' }, { id: 'e2', status: 'open', reason: 'distress' }]
  it('only supervisors see Resolve on a critical value; critical is listed first', async () => {
    show(fake({ escalations: esc }).b, 'staff')
    await tab('Escalations')
    const items = screen.getAllByRole('listitem')
    expect(within(items[0]).getByText('Critical value')).toBeTruthy()
    expect(within(items[0]).queryByRole('button', { name: 'Resolve' })).toBeNull()
    expect(within(items[1]).getByRole('button', { name: 'Resolve' })).toBeTruthy()
    cleanup()
    show(fake({ escalations: esc }).b, 'supervisor')
    await tab('Escalations')
    expect(screen.getAllByRole('button', { name: 'Resolve' }).length).toBe(2)
  })

  it('API errors show a short message, never the response body, and announce it', async () => {
    const { b } = fake({ patients: PATIENTS, actions: [{ id: 'a1', status: 'proposed', type: 'book_retest', patientId: 'p1' }] }, {}, 409)
    show(b)
    await tab('Approvals')
    await userEvent.click(screen.getByRole('button', { name: 'Approve book retest for Asha Rao' }))
    await userEvent.click(screen.getByRole('button', { name: 'Confirm approve' }))
    expect(screen.getAllByText(/not possible in the current state/).length).toBeGreaterThan(0)
    expect(document.body.textContent).not.toContain('SECRET')
    expect(screen.getByRole('status').textContent).toMatch(/not possible/)
  })

  it('approval works from the keyboard and is announced', async () => {
    const { b } = fake({ patients: PATIENTS, actions: [{ id: 'a1', status: 'proposed', type: 'book_retest', patientId: 'p1' }] })
    show(b)
    await tab('Approvals')
    screen.getByRole('button', { name: 'Approve book retest for Asha Rao' }).focus()
    await userEvent.keyboard('{Enter}')
    expect(b.request).not.toHaveBeenCalled()
    await userEvent.keyboard('{Enter}')  // focus moved to Confirm
    const [path, init] = b.request.mock.calls[0] as any
    expect(path).toBe('/api/actions/a1/decision')
    expect(init.json).toEqual({ decision: 'approved' })
    expect(screen.getByRole('status').textContent).toMatch(/Approved/)
  })

  it('a ringing call shows the join link and QR code; call status changes are announced', async () => {
    const { b, push } = fake({ patients: PATIENTS, calls: [{ id: 'c1', status: 'scheduled', patientId: 'p1' }] },
      { 'calls/c1/private/link': { id: 'link', joinUrl: 'https://x.test/call.html#c=c1&t=tok' } })
    show(b)
    await tab('Calls')
    push('calls', [{ id: 'c1', status: 'ringing', patientId: 'p1' }])
    expect((await screen.findByRole('link')).getAttribute('href')).toBe('https://x.test/call.html#c=c1&t=tok')
    expect(await screen.findByAltText('QR code for the join link')).toBeTruthy()
    expect(screen.getByRole('status').textContent).toBe('Call for Asha Rao is now ringing.')
  })

  const LONG = { patients: PATIENTS }
  const ok = (body: unknown = {}) => () => new Response(JSON.stringify(body), { status: 200 })

  it('escalation cards show whose it is, link to the report and call, and ask before resolving', async () => {
    const { b } = fake({
      ...LONG, reports: [{ id: 'r1', patientId: 'p1', status: 'parsed', tests: [] }],
      calls: [{ id: 'c1', reportId: 'r1', patientId: 'p1', status: 'completed' }],
      escalations: [{ id: 'e1', status: 'open', reason: 'distress', reportId: 'r1', callId: 'c1' }],
    }, {}, 200, ok())
    show(b, 'supervisor')
    await tab('Escalations')
    const card = screen.getAllByRole('listitem')[0]
    expect(within(card).getByText(/Asha Rao/)).toBeTruthy()
    expect(within(card).getByText(/Report r1/)).toBeTruthy()
    expect(within(card).getByText(/Call c1/)).toBeTruthy()
    await userEvent.click(within(card).getByRole('button', { name: 'Resolve' }))
    expect(b.request).not.toHaveBeenCalled()
    expect(within(card).getByText('Resolve Patient distressed for Asha Rao?')).toBeTruthy()
    await userEvent.click(within(card).getByRole('button', { name: 'Cancel' }))
    expect(b.request).not.toHaveBeenCalled()
    await userEvent.click(within(card).getByRole('button', { name: 'Resolve' }))
    await userEvent.click(within(card).getByRole('button', { name: 'Confirm resolve' }))
    expect((b.request.mock.calls[0] as any)[0]).toBe('/api/escalations/e1/resolve')
    await userEvent.click(within(card).getByRole('button', { name: 'View report' }))
    expect(screen.getByRole('heading', { name: 'Report for Asha Rao' })).toBeTruthy()
  })

  it('an escalation view-call link opens that call', async () => {
    const { b } = fake({
      ...LONG, calls: [{ id: 'c1', status: 'completed', patientId: 'p1' }, { id: 'c2', status: 'completed', patientId: 'p1' }],
      escalations: [{ id: 'e1', status: 'open', reason: 'distress', callId: 'c2' }],
    })
    show(b)
    await tab('Escalations')
    await userEvent.click(screen.getByRole('button', { name: 'View call' }))
    const rows = within(screen.getByRole('navigation', { name: 'Calls' })).getAllByRole('button')
    expect(rows.map((r) => r.getAttribute('aria-current'))).toEqual([null, 'true'])
  })

  it('approval cards show the slot and the reason; confirm before approve or reject, except mark_acknowledged', async () => {
    const acts = [
      { id: 'a1', status: 'proposed', type: 'home_collection', patientId: 'p1', slotId: 's1', reason: 'wants a morning visit' },
      { id: 'a2', status: 'proposed', type: 'doctor_callback', patientId: 'p1', reason: 'asks about the potassium' },
      { id: 'a3', status: 'proposed', type: 'mark_acknowledged', patientId: 'p1' },
    ]
    const { b } = fake({ ...LONG, actions: acts, slots: [{ id: 's1', type: 'home_collection', start: '2026-12-05T10:00:00Z' }] }, {}, 200, ok())
    show(b)
    await tab('Approvals')
    expect(screen.getByText(/Slot: home collection, .*2026/)).toBeTruthy()
    expect(screen.getByText(/wants a morning visit/)).toBeTruthy()
    expect(screen.getByText(/asks about the potassium/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Reject doctor callback for Asha Rao' }))
    expect(b.request).not.toHaveBeenCalled()
    expect(screen.getByText('Reject doctor callback for Asha Rao?')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Confirm reject' }))
    expect((b.request.mock.calls[0] as any)[1].json).toEqual({ decision: 'rejected' })
    await userEvent.click(screen.getByRole('button', { name: 'Approve mark acknowledged for Asha Rao' }))
    expect((b.request.mock.calls[1] as any)[0]).toBe('/api/actions/a3/decision')
  })

  it('a ringing call without a usable link says so', async () => {
    const ringing = { calls: [{ id: 'c1', status: 'ringing', patientId: 'p1' }], patients: PATIENTS }
    for (const link of [undefined, { joinUrl: 'javascript:alert(1)' }, { joinUrl: 'http://evil.test/x' }, { joinUrl: 5 }]) {
      vi.stubEnv('DEV', false)
      const { b } = fake(ringing, link ? { 'calls/c1/private/link': { id: 'link', ...link } } : {})
      show(b)
      await tab('Calls')
      expect(screen.getByText('Join link unavailable, check the call')).toBeTruthy()
      expect(screen.queryByRole('link')).toBeNull()
      expect(screen.queryByAltText('QR code for the join link')).toBeNull()
      cleanup(); vi.unstubAllEnvs()
    }
  })

  it('http localhost join links are allowed only in dev; links carry rel noreferrer noopener', async () => {
    const link = { 'calls/c1/private/link': { id: 'link', joinUrl: 'http://localhost:5173/call.html#c=c1&t=t' } }
    const data = { calls: [{ id: 'c1', status: 'ringing', patientId: 'p1' }], patients: PATIENTS }
    show(fake(data, link).b)
    await tab('Calls')
    const a = await screen.findByRole('link')
    expect(a.getAttribute('rel')).toBe('noreferrer noopener')
    cleanup()
    vi.stubEnv('DEV', false)
    show(fake(data, link).b)
    await tab('Calls')
    expect(screen.getByText('Join link unavailable, check the call')).toBeTruthy()
    vi.unstubAllEnvs()
  })

  it('no link or QR unless the call is ringing', async () => {
    const { b } = fake({ calls: [{ id: 'c1', status: 'in_progress', patientId: 'p1' }], patients: PATIENTS },
      { 'calls/c1/private/link': { id: 'link', joinUrl: 'https://x.test/call.html#c=c1&t=t' } })
    show(b)
    await tab('Calls')
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.queryByAltText('QR code for the join link')).toBeNull()
  })

  it('tabs show counts of open escalations and ringing calls, and a new critical escalation is announced once', async () => {
    const e0 = { id: 'e0', status: 'open', reason: 'critical_value' }
    const { b, push } = fake({ ...LONG, escalations: [e0], calls: [{ id: 'c1', status: 'ringing', patientId: 'p1' }] })
    show(b)
    expect(screen.getByRole('button', { name: /^Escalations 1 open 1 CRITICAL/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Calls 1 live' })).toBeTruthy()
    expect(screen.getByRole('status').textContent).toBe('')  // the first snapshot is not "new"
    push('escalations', [e0, { id: 'e9', status: 'open', reason: 'critical_value' }])
    expect(screen.getByRole('status').textContent).toMatch(/New critical escalation/)
    expect(screen.getByRole('button', { name: /^Escalations 2 open 2 CRITICAL/ })).toBeTruthy()
    await tab('Calls'); await tab('Reports')
    expect(screen.getByRole('status').textContent).toBe('')
    push('escalations', [e0, { id: 'e9', status: 'open', reason: 'critical_value' }])
    expect(screen.getByRole('status').textContent).toBe('')  // keyed by id: not announced again
  })

  it('a critical row says CRITICAL in text', async () => {
    const { b } = fake({ ...LONG, reports: [{ id: 'r1', status: 'parsed', patientId: 'p1', tests: [{ name: 'K', value: '7', flag: 'critical' }] }] })
    show(b)
    await tab('Reports')
    await userEvent.click(screen.getByRole('button', { name: /Asha Rao/ }))
    expect(within(screen.getByRole('row', { name: /K 7/ })).getByText('CRITICAL')).toBeTruthy()
  })

  it('the transcript is hidden without consent', async () => {
    const { b } = fake({ ...LONG, calls: [{ id: 'c1', status: 'completed', patientId: 'p1' }, { id: 'c2', status: 'completed', patientId: 'p1', consentGiven: false }] })
    show(b)
    await tab('Calls')
    expect(screen.queryByRole('button', { name: 'Show transcript' })).toBeNull()
  })

  it('a malformed transcript response shows an error', async () => {
    const { b } = fake({ ...LONG, calls: [{ id: 'c1', status: 'completed', patientId: 'p1', consentGiven: true }] }, {}, 200, ok({ not: 'a list' }))
    show(b)
    await tab('Calls')
    await userEvent.click(screen.getByRole('button', { name: 'Show transcript' }))
    expect(screen.getAllByText(/unexpected response/).length).toBeGreaterThan(0)
  })

  it('the PDF blob URL is revoked on unmount', async () => {
    const create = vi.fn(() => 'blob:pdf-1'), revoke = vi.fn()
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke })
    const { b } = fake({ ...LONG, reports: [{ id: 'r1', status: 'parsed', patientId: 'p1', tests: [] }] }, {}, 200,
      () => new Response(new Blob(['%PDF-1']), { status: 200 }))
    const { unmount } = show(b)
    await tab('Reports')
    await userEvent.click(screen.getByRole('button', { name: /Asha Rao/ }))
    await screen.findByTitle('Report PDF')
    expect(revoke).not.toHaveBeenCalled()
    unmount()
    expect(revoke).toHaveBeenCalledWith('blob:pdf-1')
  })

  it('every model or patient field is literal text: transcript, reasons, test names, names', async () => {
    const evil = '<img src=x onerror=alert(1)>'
    const { b } = fake({
      patients: [{ id: 'p1', name: evil }],
      reports: [{ id: 'r1', status: 'parsed', patientId: 'p1', reviewReason: evil, tests: [{ name: evil, value: evil, flag: 'normal' }] }],
      calls: [{ id: 'c1', status: 'completed', patientId: 'p1', consentGiven: true }],
      actions: [{ id: 'a1', status: 'proposed', type: 'doctor_callback', patientId: 'p1', reason: evil }],
      escalations: [{ id: 'e1', status: 'open', reason: evil, reportId: 'r1', callId: 'c1' }],
    }, {}, 200, ok([{ role: evil, text: evil }]))
    const { container } = show(b)
    await tab('Reports')
    await userEvent.click(screen.getAllByRole('button').find((x) => x.textContent?.includes(evil))!)
    expect(container.querySelector('img')).toBeNull()
    for (const t of ['Calls', 'Approvals', 'Escalations']) {
      await tab(t)
      if (t === 'Calls') await userEvent.click(screen.getByRole('button', { name: 'Show transcript' }))
      expect(container.querySelector('img')).toBeNull()
      expect(container.textContent).toContain(evil)
    }
  })

  it('upload clears the form after success', async () => {
    const { b } = fake(LONG, {}, 200, ok({ reportId: 'r9' }))
    show(b)
    await tab('Reports')
    await userEvent.selectOptions(screen.getByLabelText('Patient'), 'p1')
    await userEvent.upload(screen.getByLabelText('PDF file'), new File(['%PDF-1'], 'r.pdf', { type: 'application/pdf' }))
    fireEvent.submit(screen.getByRole('button', { name: 'Upload' }).closest('form')!)  // jsdom does not count the file as filled for form validation
    await screen.findByText('Report uploaded. It will be read shortly.')
    expect((b.request.mock.calls[0] as any)[0]).toBe('/api/reports')
    expect((screen.getByLabelText('Patient') as HTMLSelectElement).value).toBe('')
    expect((screen.getByLabelText('PDF file') as HTMLInputElement).value).toBe('')
  })

  it('focus moves to the heading when a report opens and closes', async () => {
    const { b } = fake({ ...LONG, reports: [{ id: 'r1', status: 'parsed', patientId: 'p1', tests: [] }] })
    show(b)
    await tab('Reports')
    await userEvent.click(screen.getByRole('button', { name: /Asha Rao/ }))
    expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Report for Asha Rao' }))
    await userEvent.click(screen.getByRole('button', { name: 'Back to reports' }))
    expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Reports' }))
  })

  it('an error boundary shows a short message instead of a blank page', () => {
    const Boom = () => { throw new Error('secret stack detail') }
    vi.spyOn(console, 'error').mockImplementation(() => {})
    render(<ErrorBoundary><Boom /></ErrorBoundary>)
    expect(screen.getByRole('alert').textContent).toMatch(/Something went wrong/)
    expect(document.body.textContent).not.toContain('secret stack detail')
  })

  it('Today counts critical results not yet reached and today\'s reach rate; the banner names the critical value', async () => {
    const now = new Date().toISOString()
    const { b } = fake({
      ...LONG,
      reports: [{ id: 'r1', status: 'call_scheduled', patientId: 'p1', hasCritical: true, tests: [{ name: 'K', value: '7.1', unit: 'mmol/L', flag: 'critical' }] }],
      calls: [
        { id: 'c1', status: 'no_answer', patientId: 'p1', reportId: 'r1', scheduledAt: now },
        { id: 'c2', status: 'completed', patientId: 'p1', scheduledAt: now },
        { id: 'c3', status: 'ringing', patientId: 'p1', scheduledAt: now },
        { id: 'c4', status: 'scheduled', patientId: 'p1', scheduledAt: now },
      ],
      escalations: [{ id: 'e1', status: 'open', reason: 'critical_value', reportId: 'r1' }],
    })
    show(b)
    expect(screen.getByRole('heading', { name: 'Today' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /^ ?1 Critical, not yet reached Asha Rao/ })).toBeTruthy()
    expect(screen.getByText('1 of 2 finished · 1 live · 1 scheduled')).toBeTruthy()
    expect(screen.getByRole('region', { name: 'Critical results' }).textContent).toMatch(/K 7.1 mmol\/L, Asha Rao\. Not yet reached\./)
    await userEvent.click(screen.getByRole('button', { name: /^Open escalations/ }))
    expect(screen.getByRole('heading', { name: 'Escalations' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /^Open escalations/ })).toBeNull()
  })

  it('charts have a table view', async () => {
    const { b } = fake({ ...LONG, calls: [{ id: 'c1', status: 'completed', patientId: 'p1', scheduledAt: new Date().toISOString() }] })
    show(b)
    const chart = screen.getByRole('region', { name: 'Calls by hour' })
    await userEvent.click(within(chart).getByRole('button', { name: 'Show as table' }))
    expect(within(chart).getByRole('table')).toBeTruthy()
    expect(within(chart).getByRole('button', { name: 'Show as chart' }).getAttribute('aria-pressed')).toBe('true')
  })

  it('Malayalam patients get their own label and their own colour on the language bar', async () => {
    const patients = [{ id: 'p1', name: 'Asha Rao', preferredLanguage: 'en-hi' }, { id: 'p2', name: 'Selvi', preferredLanguage: 'ta' },
      { id: 'p3', name: 'Anjali Nair', preferredLanguage: 'ml' }]
    const { b } = fake({ patients, calls: [{ id: 'c1', status: 'completed', patientId: 'p3' }] })
    const { container } = show(b)
    const bar = [...container.querySelectorAll('.mix div')].map((d) => [d.textContent, d.className])
    expect(bar).toEqual([['English/Hindi 1', 'a'], ['Tamil 1', 'b'], ['Malayalam 1', 'c']])
    await tab('Calls')
    expect(screen.getByText(/^Malayalam · attempt 1/)).toBeTruthy()
  })

  it('a language keeps its colour on the bar when another language has no patients', () => {
    const { b } = fake({ patients: [{ id: 'p1', name: 'Asha Rao', preferredLanguage: 'en-hi' }, { id: 'p3', name: 'Anjali Nair', preferredLanguage: 'ml' }] })
    const { container } = show(b)
    expect([...container.querySelectorAll('.mix div')].map((d) => [d.textContent, d.className])).toEqual([['English/Hindi 1', 'a'], ['Malayalam 1', 'c']])
  })
})

describe('calendar', () => {
  const today = (h: number) => { const d = new Date(); d.setHours(h, 0, 0, 0); return d.toISOString() }
  const day = (n: number, h: number, m = 0) => { const d = new Date(); d.setDate(d.getDate() + n); d.setHours(h, m, 0, 0); return d }
  const tmr = (h: number) => day(1, h).toISOString() // tomorrow's slots are always ahead, whenever the tests run
  const nextDay = () => userEvent.click(screen.getByRole('button', { name: 'Next day' }))
  // A slot block on the grid, by service and tomorrow's hour, in the test locale's time format.
  const blk = (svc: string, h: number, rest = '') => screen.getByRole('button',
    { name: new RegExp(`^${svc} slot, .*, ${day(1, h).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}, ${rest}`) })
  const dayView = () => userEvent.click(screen.getByRole('button', { name: 'Day' })) // the week shown may not hold tomorrow

  it('the day grid shows slots as blocks with their seats; a block opens its panel, where staff approve in place', async () => {
    const { b } = fake({
      patients: PATIENTS,
      slots: [{ id: 's1', type: 'home_collection', start: tmr(10), capacity: 2, booked: 1 }],
      actions: [
        { id: 'a1', status: 'proposed', type: 'home_collection', patientId: 'p1', slotId: 's1', createdAt: today(0), callId: 'c2' },
        { id: 'a2', status: 'approved', type: 'doctor_callback', patientId: 'p1', createdAt: new Date().toISOString() },
        { id: 'a3', status: 'executed', type: 'mark_acknowledged', requiresApproval: false, patientId: 'p1', createdAt: new Date().toISOString() },
      ],
    })
    show(b)
    await tab('Calendar')
    await dayView()
    await userEvent.click(screen.getByRole('button', { name: '1 any time' })) // automatic housekeeping is not on the calendar
    expect(screen.getByText('Approved, to do')).toBeTruthy()
    expect(screen.queryByText('Mark acknowledged')).toBeNull()
    await nextDay()
    const block = blk('Home collection', 10, '1 of 2 seats free, 1 waiting approval$')
    await userEvent.click(block)
    expect(block.getAttribute('aria-expanded')).toBe('true')
    expect(document.activeElement?.textContent).toMatch(/^Home collection, /) // focus moves to the panel heading
    await userEvent.click(screen.getByRole('button', { name: 'Approve home collection for Asha Rao' }))
    expect(b.request).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Confirm approve' }))
    expect((b.request.mock.calls[0] as any)[0]).toBe('/api/actions/a1/decision')
    expect(screen.getByRole('status').textContent).toMatch(/Approved/)
    await userEvent.keyboard('{Escape}')
    expect(screen.getByRole('region', { name: 'Offered to patients next' })).toBeTruthy()
    expect(document.activeElement).toBe(block)
  })

  it('a calendar item opens its call', async () => {
    const { b } = fake({
      patients: PATIENTS, calls: [{ id: 'c1', status: 'completed', patientId: 'p1' }, { id: 'c2', status: 'completed', patientId: 'p1' }],
      actions: [{ id: 'a1', status: 'approved', type: 'doctor_callback', patientId: 'p1', callId: 'c2', createdAt: new Date().toISOString() },
        { id: 'a2', status: 'approved', type: 'complaint_ticket', patientId: 'p1', createdAt: new Date().toISOString() }],
    })
    show(b)
    await tab('Calendar')
    await dayView()
    await userEvent.click(screen.getByRole('button', { name: '2 any time' }))
    expect(screen.getAllByRole('button', { name: /^View call/ }).length).toBe(1) // no call, no link
    await userEvent.click(screen.getByRole('button', { name: 'View call with Asha Rao' }))
    const rows = within(screen.getByRole('navigation', { name: 'Calls' })).getAllByRole('button')
    expect(rows.map((r) => r.getAttribute('aria-current'))).toEqual([null, 'true'])
  })

  it('lays out overlapping slots side by side, each drawn an hour long', () => {
    const at = (id: string, h: number, m = 0) => ({ id, start: new Date(2026, 11, 14, h, m).toISOString() })
    const got = lanes([at('c', 11, 30), at('a', 10), at('b', 10, 30), at('d', 14)]).map(({ s, lane, of }) => [s.id, lane, of])
    expect(got).toEqual([['a', 0, 2], ['b', 1, 2], ['c', 0, 1], ['d', 0, 1]])
  })

  it('the month view names each day with its counts, and picking a day opens it', async () => {
    const { b } = fake({ patients: PATIENTS, actions: [{ id: 'a1', status: 'proposed', type: 'doctor_callback', patientId: 'p1', createdAt: new Date().toISOString() }] })
    show(b)
    await tab('Calendar')
    await userEvent.click(screen.getByRole('button', { name: 'Month' }))
    const day = screen.getByRole('button', { name: /, 1 waiting approval$/ })
    expect(day.getAttribute('aria-current')).toBe('date')
    await userEvent.click(day)
    expect(screen.getByRole('button', { name: 'Day' }).getAttribute('aria-pressed')).toBe('true')
    expect(document.activeElement?.tagName).toBe('H2')
  })

  it('bookings sit at their slot, others on the day they came in; done means approved and past', () => {
    const now = new Date(2026, 11, 12, 12, 0)
    const slot = (h: number) => ({ id: 's', start: new Date(2026, 11, 12, h).toISOString() })
    const a = (status: string, type = 'book_retest', made = new Date(2026, 11, 10, 9)) => ({ id: 'a', status, type, createdAt: made.toISOString() })
    expect(entryOf(a('approved'), slot(10), now)).toMatchObject({ timed: true, state: 'done' })
    expect(entryOf(a('executed'), slot(16), now)).toMatchObject({ timed: true, state: 'todo' })
    expect(entryOf(a('proposed'), slot(10), now)!.state).toBe('waiting')
    expect(entryOf(a('rejected'), slot(16), now)!.state).toBe('rejected')
    expect(entryOf(a('approved', 'doctor_callback'), undefined, now)).toMatchObject({ timed: false, state: 'done' })
    expect(entryOf(a('approved', 'doctor_callback', new Date(2026, 11, 12, 8)), undefined, now)!.state).toBe('todo')
    expect(entryOf(a('approved'), undefined, now)!.timed).toBe(false) // slot gone: the day it came in
    expect(entryOf({ id: 'x', status: 'approved', type: 'doctor_callback' }, undefined, now)).toBeNull()
  })

  it('offers what the call assistant offers: future, a seat free, this service, earliest first, at most 5', () => {
    const now = new Date(2026, 11, 12, 12)
    const s = (id: string, d: number, h: number, booked = 0, type = 'book_retest') =>
      ({ id, type, start: new Date(2026, 11, d, h).toISOString(), capacity: 2, booked })
    const list = [s('late', 20, 10), s('past', 12, 10), s('full', 14, 10, 2), s('other', 14, 11, 0, 'home_collection'),
      s('a', 14, 16), s('b', 15, 10), s('c', 16, 10), s('d', 17, 10), s('e', 18, 10)]
    expect(offered(list, 'book_retest', now).map((x) => x.id)).toEqual(['a', 'b', 'c', 'd', 'e'])
  })

  it('says when no slot of a service is free', async () => {
    show(fake({ slots: [{ id: 's1', type: 'book_retest', start: tmr(10), capacity: 2, booked: 0 },
      { id: 's2', type: 'home_collection', start: tmr(11), capacity: 1, booked: 1 }] }).b)
    await tab('Calendar')
    const panel = screen.getByRole('region', { name: 'Offered to patients next' })
    expect(within(panel).getAllByRole('button').length).toBe(1)
    expect(within(panel).getByText(/Patients will be offered a doctor callback instead/)).toBeTruthy()
  })

  it('moves a booking only to a free, future slot of the same service, and reminds staff to tell the patient', async () => {
    const { b } = fake({
      patients: PATIENTS,
      slots: [
        { id: 's1', type: 'book_retest', start: tmr(10), capacity: 1, booked: 1 },
        { id: 's2', type: 'book_retest', start: tmr(14), capacity: 2, booked: 0 },
        { id: 's3', type: 'book_retest', start: tmr(16), capacity: 1, booked: 1 },
        { id: 's4', type: 'home_collection', start: tmr(11), capacity: 2, booked: 0 },
        { id: 's5', type: 'book_retest', start: day(-1, 10).toISOString(), capacity: 2, booked: 0 },
      ],
      actions: [{ id: 'a1', status: 'executed', type: 'book_retest', patientId: 'p1', slotId: 's1', seatHeld: true, createdAt: today(0) }],
    })
    show(b)
    await tab('Calendar')
    await dayView()
    await nextDay()
    await userEvent.click(blk('Re-test', 10, 'full'))
    await userEvent.click(screen.getByRole('button', { name: 'Move book retest for Asha Rao' }))
    const pick = screen.getByRole('combobox', { name: 'New time' }) as HTMLSelectElement
    expect([...pick.options].map((o) => o.value)).toEqual(['', 's2'])
    expect(screen.getByRole('button', { name: 'Move booking' }).hasAttribute('disabled')).toBe(true)
    await userEvent.selectOptions(pick, 's2')
    await userEvent.click(screen.getByRole('button', { name: 'Move booking' }))
    const [path, init] = b.request.mock.calls[0] as any
    expect(path).toBe('/api/actions/a1/move')
    expect(init.json).toEqual({ slotId: 's2' })
    expect(screen.getByRole('status').textContent).toMatch(/Tell the patient the new time/)
  })

  it('drags a booking onto another slot: only a free, future slot of the same service takes it', async () => {
    const { b } = fake({
      patients: PATIENTS,
      slots: [
        { id: 's1', type: 'book_retest', start: tmr(10), capacity: 1, booked: 1 },
        { id: 's2', type: 'book_retest', start: tmr(14), capacity: 2, booked: 0 },
        { id: 's3', type: 'book_retest', start: tmr(16), capacity: 1, booked: 1 },
      ],
      actions: [{ id: 'a1', status: 'proposed', type: 'book_retest', patientId: 'p1', slotId: 's1', seatHeld: true, createdAt: today(0) }],
    })
    show(b)
    await tab('Calendar')
    await dayView()
    await nextDay()
    await userEvent.click(blk('Re-test', 10, 'full'))
    const item = screen.getByText('Asha Rao').closest('li')!
    expect(item.getAttribute('draggable')).toBe('true')
    const dataTransfer = { setData: () => {}, effectAllowed: '', dropEffect: '' }
    fireEvent.dragStart(item, { dataTransfer })
    const full = blk('Re-test', 16, 'full')
    const open = blk('Re-test', 14, '2 of 2 seats free')
    expect(full.className).toMatch(/drop-no/)
    expect(open.className).toMatch(/drop-ok/)
    fireEvent.drop(full, { dataTransfer })
    expect(b.request).not.toHaveBeenCalled()
    fireEvent.dragStart(item, { dataTransfer })
    fireEvent.drop(blk('Re-test', 14, '2 of 2 seats free'), { dataTransfer })
    const [path, init] = b.request.mock.calls[0] as any
    expect(path).toBe('/api/actions/a1/move')
    expect(init.json).toEqual({ slotId: 's2' })
    await waitFor(() => expect(screen.getByRole('status').textContent).toMatch(/Tell the patient the new time/)) // a drop is not awaited like a click
  })

  it('only supervisors and managers manage slots; seats never go below those booked; only empty slots can go', async () => {
    const data = { slots: [{ id: 's1', type: 'book_retest', start: tmr(10), capacity: 2, booked: 1 },
      { id: 's2', type: 'book_retest', start: tmr(14), capacity: 2, booked: 0 }] }
    show(fake(data).b)
    await tab('Calendar')
    await dayView()
    await nextDay()
    await userEvent.click(blk('Re-test', 10))
    expect(screen.queryByRole('button', { name: /^Change seats/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Add a slot' })).toBeNull()
    cleanup()

    const { b } = fake(data)
    show(b, 'supervisor')
    await tab('Calendar')
    await dayView()
    await nextDay()
    await userEvent.click(blk('Re-test', 10))
    expect(screen.queryByRole('button', { name: /^Remove the/ })).toBeNull() // s1 has a booking
    await userEvent.click(blk('Re-test', 14))
    await userEvent.click(screen.getByRole('button', { name: /^Remove the/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Confirm remove' }))
    expect(b.request.mock.calls[0][0]).toBe('/api/slots/s2')
    expect((b.request.mock.calls[0] as any)[1].method).toBe('DELETE')

    await userEvent.click(blk('Re-test', 10))
    await userEvent.click(screen.getByRole('button', { name: /^Change seats/ }))
    const seats = screen.getByRole('spinbutton', { name: /^Seats for the Re-test slot/ })
    fireEvent.change(seats, { target: { value: '0' } })
    expect(screen.getByText("1 seat booked; seats can't go below that.")).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Save seats' }).hasAttribute('disabled')).toBe(true)
    fireEvent.change(seats, { target: { value: '3' } })
    await userEvent.click(screen.getByRole('button', { name: 'Save seats' }))
    expect(b.request.mock.calls[1][0]).toBe('/api/slots/s1')
    expect((b.request.mock.calls[1] as any)[1]).toEqual({ method: 'PATCH', json: { capacity: 3 } })
  })

  it('adds a slot from an empty time on the grid, and refuses a time already gone without calling the server', async () => {
    const { b } = fake({ slots: [] })
    show(b, 'manager')
    await tab('Calendar')
    await dayView()
    const form = () => screen.getByRole('form', { name: 'Add a slot' })
    await userEvent.click(screen.getByRole('button', { name: 'Add a slot' }))
    fireEvent.change(within(form()).getByLabelText('Time'), { target: { value: '00:00' } })
    await userEvent.click(screen.getByRole('button', { name: 'Add slot' }))
    expect(screen.getByText(/Pick a time in the future/)).toBeTruthy()
    expect(b.request).not.toHaveBeenCalled()
    await userEvent.click(within(form()).getByRole('button', { name: 'Cancel' }))

    await nextDay()
    fireEvent.click(document.querySelector('.tg-body.can-add')!, { clientY: 60 * 0.5 + 5 }) // the grid starts at 9: half past
    expect((within(form()).getByLabelText('Time') as HTMLInputElement).value).toBe('09:30')
    expect((within(form()).getByLabelText('Day') as HTMLInputElement).value).toBe(day(1, 0).toLocaleDateString('en-CA'))
    await userEvent.selectOptions(within(form()).getByLabelText('Service'), 'home_collection')
    fireEvent.change(within(form()).getByLabelText('Seats'), { target: { value: '3' } })
    await userEvent.click(screen.getByRole('button', { name: 'Add slot' }))
    const [path, init] = b.request.mock.calls[0] as any
    expect(path).toBe('/api/slots')
    expect(init.json).toEqual({ start: day(1, 9, 30).toISOString(), type: 'home_collection', capacity: 3 })
  })
})

describe('figures', () => {
  it('places a value on the range strip', () => {
    expect(stripPos({ value: 14, refLow: 12, refHigh: 16 })).toEqual({ band: [25, 50], pos: 50, arrow: '' })
    expect(stripPos({ value: '10.9', refLow: 12, refHigh: 16 })!.pos).toBeCloseTo(11.25)
    expect(stripPos({ value: 238, refHigh: 200 })!.pos).toBeCloseTo(89.25)
    expect(stripPos({ value: 18, refLow: 30 })).toEqual({ band: [25, 75], pos: 15, arrow: '' })
    expect(stripPos({ value: 412, refLow: 70, refHigh: 100 })).toEqual({ band: [25, 50], pos: 97, arrow: '→' })
    expect(stripPos({ value: 'Non-reactive' })).toBeNull()
    expect(stripPos({ value: 5 })).toBeNull()
  })

  it('reach rate counts only finished calls; percentiles use nearest rank', () => {
    const c = (status: string) => ({ id: status, status })
    expect(reach([c('completed'), c('escalated'), c('no_answer'), c('scheduled'), c('ringing')])).toEqual({ reached: 2, finished: 3, rate: 2 / 3 })
    expect(reach([c('scheduled')]).rate).toBeNull()
    expect(pct([], 50)).toBeNull()
    expect(pct(Array.from({ length: 20 }, (_, i) => i + 1), 95)).toBe(19)
    expect(pct([3, 1, 2], 50)).toBe(2)
  })
})
