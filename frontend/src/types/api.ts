export type Row = Record<string, unknown>;
export interface Page {items: Row[]; total: number; offset: number; limit: number}
export interface Dashboard {as_of:string; balance:Row|null; receivables:number; payables:number; invoices:Row[]; bills:Row[]; transactions:Row[]; signals:Row[]}
