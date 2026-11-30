import {renderToStaticMarkup} from 'react-dom/server';
import {describe, expect, it} from 'vitest';
import {AnalystCase} from './AnalystCase';
import type {AnalystCaseResult} from './types/api';

const asOf = '2026-01-02';

describe('Analyst case', () => {
  it('shows missing reports for the selected date', () => {
    const html = renderToStaticMarkup(<AnalystCase data={{as_of: asOf, report: null, plan_state: null}}/>);
    expect(html).toContain('2026-01-02');
    expect(html).toContain('Start an email investigation');
  });

  it('shows a paid bundle, draft, and conditional risk', () => {
    const data: AnalystCaseResult = {
      as_of: asOf,
      plan_state: null,
      report: {
        status: 'act', model: 'deepseek-v4-flash',
        baseline: {as_of: asOf, risk_91d: .35, action_threshold: .1, gaps: []},
        recommendation: {
          status: 'awaiting_approval', rationale: 'Prepare a discount offer.',
          test: {p_shortfall_91d_after: .09, comparison_cost: 100},
          actions: [{type: 'discount_offer', target_type: 'invoice', target_id: 23, discount_pct: .02,
                     discounted_amount: 4900, pay_by: '2026-01-06', draft_text: 'Please confirm.',
                     email_subject: 'Invoice payment'}],
        },
        trace: [{tool: 'test_fixes', arguments: '{}', result: {
          customer_outcomes: {pays_by_deadline: {p_shortfall_91d_after: .01},
                              misses_deadline_and_remains_unpaid: {p_shortfall_91d_after: .15}},
        }}],
      },
    };
    let html = renderToStaticMarkup(<AnalystCase data={data}/>);
    expect(html).toContain('Awaiting client approval');
    expect(html).toContain('Invoice payment');
    expect(html).toContain('If the customer pays by the deadline');
    expect(html).toContain('15.00%');
    data.plan_state = {decision: 'approved', decided_at: null, actions: []};
    html = renderToStaticMarkup(<AnalystCase data={data}/>);
    expect(html).toContain('>Approved<');
  });
});
