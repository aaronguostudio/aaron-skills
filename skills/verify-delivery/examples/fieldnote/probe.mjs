// Fieldnote S3 and S4. Each case gets a fresh in-memory store.
async function main() {
  const {createStore, RuleError} = await import('./model.mjs')
  let failures = 0
  function check(id, observe) {
    const ok = observe(createStore())
    if (typeof ok !== 'boolean') throw new TypeError()
    console.log((ok ? 'PASS ' : 'FAIL ') + id)
    if (!ok) failures++
  }
  const submit = {id: 'REQ-104', actorId: 'jules', action: 'submit', expectedVersion: 1, operationId: 'send'}

  check('drafts', store => {
    const ids = store.list('morgan').map(row => row.id)
    return ids.includes('REQ-105') && !ids.includes('REQ-107')
  })
  check('same-day', store => {
    const date = '2028-02-29'
    try {
      store.apply({...submit, patch: {startDate: date, endDate: date}})
    } catch (error) {
      if (error instanceof RuleError && error.code === 'invalid') return false
      throw error
    }
    const saved = store.read(submit.id, submit.actorId)
    return saved.status === 'Submitted' && saved.startDate === date && saved.endDate === date
  })
  check('backwards', store => {
    const original = store.read(submit.id, submit.actorId)
    try {
      store.apply({...submit, patch: {startDate: '2028-03-01', endDate: '2028-02-29'}})
      return false
    } catch (error) {
      if (!(error instanceof RuleError)) throw error
      const saved = store.read(submit.id, submit.actorId)
      return error.code === 'invalid' && saved.version === original.version &&
        saved.startDate === original.startDate && saved.endDate === original.endDate
    }
  })
  check('purpose', store => {
    const original = store.read(submit.id, submit.actorId)
    try {
      store.apply({...submit, patch: {purpose: 'x'.repeat(241)}})
      return false
    } catch (error) {
      if (!(error instanceof RuleError)) throw error
      const saved = store.read(submit.id, submit.actorId)
      return error.code === 'invalid' && saved.version === original.version && saved.purpose === original.purpose
    }
  })
  check('retry', store => {
    store.apply(submit)
    try {
      store.apply({...submit, patch: {purpose: 'A different request'}})
      return false
    } catch (error) {
      if (!(error instanceof RuleError)) throw error
      return error.code === 'conflict' && store.read(submit.id, submit.actorId).history.length === 1
    }
  })
  check('history', store => {
    const id = 'REQ-105', reason = 'Include the room number'
    store.apply({id, actorId: 'morgan', action: 'reject', expectedVersion: 1, operationId: 'r', reason})
    store.apply({id, actorId: 'casey', action: 'revise', expectedVersion: 2, operationId: 'v'})
    const saved = store.read(id, 'casey')
    return saved.status === 'Draft' && saved.rejectionReason === '' &&
      saved.history.length === 2 && saved.history[0].reason === reason
  })
  return failures ? 1 : 0
}
try { process.exitCode = await main() } catch { process.exitCode = 2 }
