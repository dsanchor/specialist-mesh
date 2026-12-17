import { describe, expect, it } from 'vitest'

import { deduplicateStoredContent } from './storage'

describe('stored chat sanitization', () => {
  it('removes one exact replay from old assistant messages', () => {
    const answer =
      'Hay 3 clientes con facturas pendientes y los resultados ya fueron consultados.'

    expect(deduplicateStoredContent(answer + answer)).toBe(answer)
  })

  it('preserves legitimate and short repeated text', () => {
    expect(deduplicateStoredContent('jajaja')).toBe('jajaja')
    expect(
      deduplicateStoredContent(
        'Esta frase es distinta. Y esta segunda frase también es distinta.',
      ),
    ).toBe('Esta frase es distinta. Y esta segunda frase también es distinta.')
  })
})
