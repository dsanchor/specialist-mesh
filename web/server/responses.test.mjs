import { describe, expect, it } from 'vitest'

import { extractApprovalRequest } from './responses.mjs'

describe('approval response parsing', () => {
  it('extracts and redacts MCP approval requests', () => {
    const approval = extractApprovalRequest({
      type: 'response.output_item.added',
      data: {
        item: {
          type: 'mcp_approval_request',
          id: 'mcpr_123',
          server_label: 'billing',
          name: 'billing___updatePaymentMethod',
          arguments: JSON.stringify({
            customer_id: 'cust_acme',
            payment_method_token: 'demo_visa_4242',
          }),
        },
      },
    })

    expect(approval).toEqual({
      id: 'mcpr_123',
      serverLabel: 'billing',
      name: 'billing___updatePaymentMethod',
      arguments: {
        customer_id: 'cust_acme',
        payment_method_token: '[redactado]',
      },
    })
  })
})
