export type Row = Record<string, unknown>;
export interface Page {items: Row[]; total: number; offset: number; limit: number}
export interface Dashboard {as_of:string; balance:Row|null; receivables:number; payables:number; invoices:Row[]; bills:Row[]; transactions:Row[]; signals:Row[]}

export interface AnalystGap {id: string; start: string; end: string; description: string; depth_p50?: number}
export interface AnalysisTrace {tool: string; arguments: string; result: Row}
export interface AnalystAction extends Row {
  type: string;
  target_type: string;
  target_id: number | null;
  verification_needed?: string;
}
export interface AnalystReport {
  case_key?: string;
  status: string;
  model: string;
  investigation_status?: string;
  baseline: {as_of: string; risk_91d: number; action_threshold: number; gaps: AnalystGap[]};
  trace: AnalysisTrace[];
  summary?: string;
  recommendation?: {
    plan_id?: string;
    status: string;
    actions: AnalystAction[];
    rationale: string;
    test: Row | null;
    follow_up?: string;
    requires_supplier_agreement?: boolean;
    longer_term_drivers?: {
      receivable_concentration: {
        customer_id: number; customer: string | null; share_of_open_receivables: number;
        overdue: number; paid_history_count: number; observed_mean_days_late: number | null;
      }[];
      scheduled_recurring_costs_91d: Record<string, number>;
    };
  };
}
export interface AnalystCaseResult {
  as_of: string;
  report: AnalystReport | null;
  plan_state: {decision: string | null; decided_at: string | null;
    demo_auto_accept_overdraft?: boolean;
               terms?: Row[]; requires_client_approval?: boolean;
               actions: {id: number; status: string; type: string; target_id: number | null}[]} | null;
}
export interface AnalystHistory {items: (AnalystCaseResult & {id: number; recorded_at: string})[]}
