import assert from 'node:assert/strict'
import { test } from 'node:test'
import { acceptEvent, authorizeChange, markdownBlocks, mentionRecipient, safeInline, splitDiff } from '../src/conversation.ts'

test('only a leading supported mention changes the composer recipient', () => {
  assert.equal(mentionRecipient('  @cOdEx review this'), 'codex')
  assert.equal(mentionRecipient('@Codex, explain'), 'codex')
  assert.equal(mentionRecipient('@Antigravity\nExplore this'), 'antigravity')
  assert.equal(mentionRecipient('@Team compare'), 'team')
  assert.equal(mentionRecipient('CC @Team'), undefined)
  assert.equal(mentionRecipient('@CodexOther'), undefined)
})

test('chat Markdown groups lists and keeps fenced code verbatim for copying', () => {
  const message = '# Proposal\n\n- First\n- Second\n\n' + '```python\n  print("<img>")\n# literal\n```' +
    '\n<script>alert(1)</script>'
  assert.deepEqual(markdownBlocks(message), [
    { kind: 'heading', value: 'Proposal' },
    { kind: 'list', ordered: false, items: ['First', 'Second'] },
    { kind: 'code', language: 'python', value: '  print("<img>")\n# literal' },
    { kind: 'paragraph', value: '<script>alert(1)</script>' },
  ])
})

test('reconnection and duplicate event IDs never move the cursor backwards', () => {
  let cursor = 0
  for (const id of ['1', '2', '2', '1', 'invalid', '3']) cursor = acceptEvent(cursor, id)
  assert.equal(cursor, 3)
})

test('changing a project, objective or policy invalidates authorization', () => {
  const draft = { project: 'demo', objective: 'Improve a queue', policy: { limit: 12 } }
  assert.equal(authorizeChange(true, draft, structuredClone(draft)), true)
  assert.equal(authorizeChange(true, draft, { ...draft, project: 'another' }), false)
  assert.equal(authorizeChange(true, draft, { ...draft, objective: 'A different goal' }), false)
  assert.equal(authorizeChange(true, draft, { ...draft, policy: { limit: 13 } }), false)
  assert.equal(authorizeChange(false, draft, draft), false)
})

test('safe Markdown keeps HTML and executable links as literal text', () => {
  const result = safeInline('<img onerror=run()> [link](javascript:run()) **strong** `code`')
  assert.equal(result[0].kind, 'text')
  assert.match(result[0].value, /<img onerror=run\(\)>/)
  assert.match(result[0].value, /javascript:/)
  assert.deepEqual(result.filter(token => token.kind !== 'text'), [
    { kind: 'strong', value: 'strong' }, { kind: 'code', value: 'code' },
  ])
})

test('split diff aligns replacements and keeps side-specific hunk line numbers', () => {
  const rows = splitDiff('diff --git a/x b/x\n@@ -4,2 +8,3 @@\n-before\n+after\n+another\n shared')
  assert.deepEqual(rows[2], { old: { text: 'before', number: 4 }, next: { text: 'after', number: 8 }, changed: true })
  assert.deepEqual(rows[3].next, { text: 'another', number: 9 })
  assert.equal(rows[4].old.number, 5)
  assert.equal(rows[4].next.number, 10)
})
