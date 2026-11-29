-- =============================================================================
-- Northbound Box & Print Ltd. — cash-flow agent schema (AGENTWARE 2026)
-- Idempotent: safe to run repeatedly (python -m db.apply_schema).
-- Column names follow Xero's vocabulary so a later Xero sync can fill the same tables.
-- =============================================================================

-- ---------------------------------------------------------------- accounting mirror

create table if not exists customers (
  id serial primary key,
  name text not null,
  segment text,                  -- craft_brewery | ecommerce_brand | food_producer | retail_chain | distributor | cosmetics | local_business
  contact_name text,
  contact_title text,
  email text,                    -- main contact
  ap_email text,                 -- accounts payable address if different
  email_domain text,
  vendor_number text,            -- the number THIS customer assigned to Northbound
  payment_terms_days int,        -- 15 / 30 / 45 / 60
  payment_method text,           -- eft | cheque | credit_card | vendor_portal
  company_number text,           -- fake Ontario/federal corp number (public-records lookup later)
  is_large_company boolean default false,
  payment_profile text,          -- seed metadata: on_time | slightly_late | very_late | erratic | new_no_history
  avg_days_late numeric,         -- computed AFTER seeding from fully paid invoices, never hardcoded
  std_days_late numeric,
  xero_contact_id text unique,
  created_at timestamptz default now()
);
create index if not exists customers_email_idx on customers (email);
create index if not exists customers_ap_email_idx on customers (ap_email);
create index if not exists customers_domain_idx on customers (email_domain);

create table if not exists products (
  id serial primary key,
  sku text unique,
  name text,
  category text,                 -- shipping_box | mailer_box | display_tray | printed_carton | die_cut_insert | charge
  unit_price numeric(10,4)
);

create table if not exists purchase_orders (
  id serial primary key,
  po_number text,                -- the CUSTOMER's PO number (format varies by customer)
  customer_id int references customers(id),
  order_date date,
  requested_ship_date date,
  status text                    -- quoted | proof_sent | approved | in_production | shipped | invoiced
);
create index if not exists purchase_orders_customer_idx on purchase_orders (customer_id);
create index if not exists purchase_orders_po_idx on purchase_orders (po_number);
create index if not exists purchase_orders_ship_idx on purchase_orders (requested_ship_date);

create table if not exists invoices (
  id serial primary key,
  invoice_number text unique,    -- NB-24051 upward in date order
  customer_id int references customers(id),
  purchase_order_id int references purchase_orders(id),
  subtotal numeric(12,2) not null,
  hst numeric(12,2) not null,    -- 13% Ontario HST
  amount numeric(12,2) not null, -- total incl. HST (what the bank receives)
  issued_date date not null,     -- = ship date
  due_date date not null,        -- issued + customer terms
  paid_date date,                -- null = unpaid
  amount_paid numeric(12,2) default 0,
  status text not null,          -- sent | paid | partially_paid | overdue | disputed | draft
  xero_invoice_id text unique,
  -- seed snapshot, used by `python -m db.reset --agent-only` to undo agent edits
  seed_status text,
  seed_paid_date date,
  seed_amount_paid numeric(12,2),
  created_at timestamptz default now()
);
create index if not exists invoices_customer_idx on invoices (customer_id);
create index if not exists invoices_po_idx on invoices (purchase_order_id);
create index if not exists invoices_due_idx on invoices (due_date);
create index if not exists invoices_issued_idx on invoices (issued_date);
create index if not exists invoices_paid_idx on invoices (paid_date);
create index if not exists invoices_status_idx on invoices (status);

create table if not exists invoice_lines (
  id serial primary key,
  invoice_id int references invoices(id),
  product_id int references products(id),
  description text,
  quantity int,
  unit_price numeric(10,4),
  line_total numeric(12,2)
);
create index if not exists invoice_lines_invoice_idx on invoice_lines (invoice_id);
create index if not exists invoice_lines_product_idx on invoice_lines (product_id);

create table if not exists suppliers (
  id serial primary key,
  name text,
  contact_name text,
  email text,
  email_domain text,
  category text,                 -- linerboard | ink | adhesive | tooling | freight | pallets | utilities | maintenance | software | insurance
  payment_terms_days int
);

create table if not exists bills (
  id serial primary key,
  supplier_id int references suppliers(id),   -- null for payroll / HST / rent / loan
  category text not null,        -- wages | payroll_remittance | rent | raw_materials | ink | adhesive | tooling | freight | utilities | maintenance | software | insurance | hst | loan | pallets
  description text,
  reference text,                -- supplier invoice number
  amount numeric(12,2) not null,
  bill_date date,
  due_date date not null,
  scheduled_pay_date date,       -- planned pay date; may be EARLIER than due_date (agent can move it)
  paid_date date,
  is_recurring boolean default false,
  is_movable boolean default true,   -- payroll, remittances, HST, rent and loan are NOT movable
  xero_bill_id text unique,
  -- seed snapshot, used by `python -m db.reset --agent-only`
  seed_scheduled_pay_date date,
  seed_paid_date date
);
create index if not exists bills_supplier_idx on bills (supplier_id);
create index if not exists bills_due_idx on bills (due_date);
create index if not exists bills_scheduled_idx on bills (scheduled_pay_date);
create index if not exists bills_paid_idx on bills (paid_date);

create table if not exists bank_transactions (
  id serial primary key,
  date date not null,
  amount numeric(12,2) not null, -- positive = in, negative = out
  description text,
  invoice_id int references invoices(id),
  bill_id int references bills(id)
);
create index if not exists bank_transactions_date_idx on bank_transactions (date);
create index if not exists bank_transactions_invoice_idx on bank_transactions (invoice_id);
create index if not exists bank_transactions_bill_idx on bank_transactions (bill_id);

create table if not exists bank_balance (
  date date primary key,
  balance numeric(12,2) not null
);

create table if not exists credit_facilities (
  id serial primary key,
  type text,                     -- overdraft | invoice_finance | early_payment_discount
  provider text,
  limit_amount numeric(12,2),
  annual_rate numeric,
  fee_pct numeric,
  notes text
);

-- ---------------------------------------------------------------- inbox

create table if not exists emails (
  id serial primary key,
  message_id text unique not null,   -- seed: '<seed-00001@northboundbox.local>'; gmail: Gmail message id
  thread_id text,
  source text not null default 'seed',   -- seed | gmail
  from_name text,
  from_address text not null,
  to_address text not null,
  cc text,
  subject text,
  body_text text,
  has_attachment boolean default false,
  attachment_names text[],
  received_at timestamptz not null,
  in_reply_to text,
  labels text[],
  visible boolean not null default true,     -- false = held back for the live-demo drip
  held_back boolean not null default false,  -- set at seed time; agent-only reset re-hides these
  -- GROUND TRUTH: for scoring the agent only. The agent pipeline must NEVER read these.
  gt_category text,          -- payment_promise | dispute | remittance | customer_other | supplier | noise
  gt_invoice_id int references invoices(id),
  gt_promised_date date,
  gt_disputed_amount numeric(12,2),
  gt_story text,             -- which demo story email this is (1..7), null otherwise
  created_at timestamptz default now()
);
create index if not exists emails_received_idx on emails (received_at);
create index if not exists emails_thread_idx on emails (thread_id);
create index if not exists emails_from_idx on emails (from_address);
create index if not exists emails_gt_invoice_idx on emails (gt_invoice_id);
create index if not exists emails_visible_idx on emails (visible, held_back);

create table if not exists sync_state (
  source text primary key,       -- seed | gmail
  cursor text,                   -- gmail: last historyId
  updated_at timestamptz default now()
);

-- ---------------------------------------------------------------- agent memory (empty after seeding)

create table if not exists processed_emails (
  message_id text primary key references emails(message_id),
  processed_at timestamptz default now(),
  passed_filter boolean,
  classification text,
  model_used text,
  tokens_in int,
  tokens_out int
);

create table if not exists payment_signals (
  id serial primary key,
  invoice_id int references invoices(id),
  type text,                 -- promise | dispute | remittance
  promised_date date,
  disputed_amount numeric(12,2),
  source_email_id text references emails(message_id),
  confidence numeric,
  created_at timestamptz default now()
);
create index if not exists payment_signals_invoice_idx on payment_signals (invoice_id);
create index if not exists payment_signals_email_idx on payment_signals (source_email_id);

-- Incremental extraction metadata; legacy processing records remain terminal.
alter table processed_emails add column if not exists status text not null default 'processed';
alter table processed_emails add column if not exists attempts integer not null default 0;
alter table processed_emails add column if not exists claim_token text;
alter table processed_emails add column if not exists lease_until timestamptz;
alter table processed_emails add column if not exists error_code text;
alter table processed_emails add column if not exists extraction_result jsonb;
alter table payment_signals add column if not exists customer_id int references customers(id);
alter table payment_signals add column if not exists evidence text;
alter table payment_signals add column if not exists validation_status text not null default 'legacy';
alter table payment_signals add column if not exists signal_key text;
create unique index if not exists payment_signals_source_key_idx on payment_signals(source_email_id, signal_key) where signal_key is not null;

-- Claims are leased and bound to a random worker token. Existing inbox design
-- remains the queue: processing rows describe state, not a second queue.
create or replace function claim_email(p_message_id text, p_token text, p_max_attempts int)
returns boolean language plpgsql security invoker as $$
declare p processed_emails%rowtype;
begin
  perform 1 from emails where message_id = p_message_id and visible for update;
  if not found then return false; end if;
  select * into p from processed_emails where message_id = p_message_id for update;
  if found and p.status in ('retry', 'processing') and p.attempts >= p_max_attempts
     and (p.status='retry' or p.lease_until <= now()) then
    update processed_emails set status='failed', error_code='attempts_exhausted', claim_token=null, lease_until=null
      where message_id=p_message_id;
    return false;
  end if;
  if found and (p.status not in ('retry', 'processing') or p.attempts >= p_max_attempts
                or (p.status = 'processing' and p.lease_until > now())) then return false; end if;
  insert into processed_emails(message_id,status,attempts,claim_token,lease_until)
  values(p_message_id,'processing',1,p_token,now() + interval '10 minutes')
  on conflict(message_id) do update set status='processing', attempts=processed_emails.attempts+1,
      claim_token=p_token, lease_until=now()+interval '10 minutes', error_code=null;
  return true;
end $$;

create or replace function fail_email(p_message_id text, p_token text, p_error text, p_max_attempts int)
returns boolean language plpgsql security invoker as $$
begin
  update processed_emails set status=case when attempts >= p_max_attempts then 'failed' else 'retry' end,
    error_code=p_error, claim_token=null, lease_until=null
  where message_id=p_message_id and status='processing' and claim_token=p_token and lease_until > now();
  return found;
end $$;

-- Signal writes and the final processing state commit as one transaction.
create or replace function finish_email(p_message_id text, p_token text, p_passed boolean,
  p_classification text, p_model text, p_status text, p_signals jsonb, p_extraction jsonb)
returns boolean language plpgsql security invoker as $$
declare signal jsonb;
begin
  if p_status not in ('processed','irrelevant','review_required') then raise exception 'invalid status'; end if;
  perform 1 from processed_emails where message_id=p_message_id and status='processing'
      and claim_token=p_token and lease_until > now() for update;
  if not found then return false; end if;
  for signal in select * from jsonb_array_elements(p_signals) loop
    insert into payment_signals(invoice_id,customer_id,type,promised_date,disputed_amount,
      source_email_id,confidence,evidence,validation_status,signal_key)
    values((signal->>'invoice_id')::int,(signal->>'customer_id')::int,signal->>'type',
      (signal->>'promised_date')::date,(signal->>'disputed_amount')::numeric,p_message_id,
      (signal->>'confidence')::numeric,signal->>'evidence',case when signal->>'validation_status' = 'unverified' then 'unverified' else 'validated' end,signal->>'signal_key')
    on conflict (source_email_id,signal_key) where signal_key is not null do nothing;
  end loop;
  update processed_emails set status=p_status, passed_filter=p_passed, classification=p_classification,
    model_used=p_model, extraction_result=p_extraction, processed_at=now(), claim_token=null,lease_until=null,error_code=null
  where message_id=p_message_id;
  return true;
end $$;

create table if not exists forecast_runs (
  id serial primary key,
  run_at timestamptz default now(),
  trigger text,              -- email | invoice_change | bill | bank_txn | daily | manual
  n_simulations int,
  shortfall_probability numeric,
  worst_week int,
  weekly_summary jsonb       -- [{week, p10, p50, p90, p_negative}, ...]
);
create index if not exists forecast_runs_run_at_idx on forecast_runs (run_at);
-- Daily risk + cash gaps of a run (forecast engine mc-1.1). Additive.
alter table forecast_runs add column if not exists details jsonb;

create table if not exists actions (
  id serial primary key,
  forecast_run_id int references forecast_runs(id),
  type text,                 -- reminder | reschedule_bill | discount_offer | overdraft | invoice_finance
  target_type text,          -- invoice | bill
  target_id int,
  cost numeric(12,2),
  risk_removed numeric,
  status text,               -- done | awaiting_approval | approved | rejected
  draft_text text,
  created_at timestamptz default now()
);
create index if not exists actions_run_idx on actions (forecast_run_id);
create index if not exists actions_created_idx on actions (created_at);

create table if not exists event_log (
  id serial primary key,
  ts timestamptz default now(),
  step text,
  details jsonb
);
create index if not exists event_log_ts_idx on event_log (ts);

-- ---------------------------------------------------------------- seed + incidents (admin / scoring only)

-- What the database was seeded with: {"mode": "healthy"|"story", "today": ..., "seed": 42}.
create table if not exists seed_meta (
  key text primary key,
  value jsonb,
  updated_at timestamptz default now()
);

-- GROUND TRUTH of injected problems (scripts/inject_incidents.py). The agent must NEVER read this:
-- it has to notice incidents from the emails, bills and orders they create. Used for scoring,
-- for clean-up (`affected` lists every row an incident created) and for the demo's oracle mode.
create table if not exists incidents (
  id text primary key,               -- e.g. 'inc-07-breakdown'
  kind text not null,                -- late_payment | dispute | customer_bust | price_hike | breakdown | rush_order | tax_surprise | lost_customer
  title text,
  as_of date,                        -- the business day it arrived
  injected_at timestamptz default now(),
  mode text,                         -- scripted | random
  seed int,
  severity text,                     -- solvable | hard (expected)
  params jsonb,                      -- sizes, dates, customer/supplier chosen
  affected jsonb,                    -- {"bill_ids":[], "invoice_ids":[], "purchase_order_ids":[], "email_message_ids":[]}
  expected_signals jsonb,            -- what a perfect email reader would extract (oracle / scoring)
  notes text
);

-- Operator controls (kill switch). The agent reads it before every step; only operators write it.
create table if not exists agent_control (
  key text primary key,              -- 'kill_switch'
  value jsonb not null,              -- {"on": true, "reason": "...", "by": "...", "at": "..."}
  updated_at timestamptz default now()
);

-- ---------------------------------------------------------------- views

-- Per-customer lateness from FULLY PAID invoices (status = 'paid').
create or replace view customer_payment_stats with (security_invoker = true) as
select c.id as customer_id,
       c.name,
       count(i.id)                                              as paid_invoice_count,
       round(avg(i.paid_date - i.due_date)::numeric, 2)          as avg_days_late,
       round(stddev_samp(i.paid_date - i.due_date)::numeric, 2)  as std_days_late
from customers c
left join invoices i on i.customer_id = c.id and i.status = 'paid' and i.paid_date is not null
group by c.id, c.name;

-- What the agent is allowed to see of the inbox: NO ground-truth (gt_*) columns, visible only,
-- not yet processed. app/db.get_unprocessed_emails() reads from here.
create or replace view agent_inbox with (security_invoker = true) as
select e.id, e.message_id, e.thread_id, e.source, e.from_name, e.from_address, e.to_address,
       e.cc, e.subject, e.body_text, e.has_attachment, e.attachment_names, e.received_at,
       e.in_reply_to, e.labels
from emails e
where e.visible
  and not exists (select 1 from processed_emails p where p.message_id = e.message_id
                  and (p.status not in ('retry','processing') or
                       (p.status='processing' and p.lease_until > now())));

-- ---------------------------------------------------------------- access
-- RLS on with no policies: the anon/public key sees nothing; the service key bypasses RLS.
do $$
declare t text;
begin
  foreach t in array array['customers','products','purchase_orders','invoices','invoice_lines',
                           'suppliers','bills','bank_transactions','bank_balance','credit_facilities',
                           'emails','sync_state','processed_emails','payment_signals','forecast_runs',
                           'actions','event_log','seed_meta','incidents','agent_control']
  loop
    execute format('alter table %I enable row level security', t);
  end loop;
end $$;

do $$
begin
  if exists (select 1 from pg_roles where rolname = 'service_role') then
    grant usage on schema public to service_role;
    grant all on all tables in schema public to service_role;
    grant all on all sequences in schema public to service_role;
  end if;
end $$;

-- Tell PostgREST (Supabase API) to pick up new tables/views immediately.
notify pgrst, 'reload schema';
