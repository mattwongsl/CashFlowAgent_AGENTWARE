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
alter table bank_transactions add column if not exists external_source text;
alter table bank_transactions add column if not exists external_id text;
create unique index if not exists bank_txn_external_idx on bank_transactions(external_source,external_id);
alter table invoices add column if not exists import_opening_paid numeric(12,2);
alter table invoices add column if not exists import_opening_paid_on date;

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

-- Pending forecasts are created in the same transaction as validated signals.
create table if not exists email_forecast_queue (
  message_id text primary key references emails(message_id) on delete cascade,
  business_date date not null,
  status text not null default 'pending',
  claim_token text,
  lease_until timestamptz,
  attempts integer not null default 0,
  completed_at timestamptz
);
alter table email_forecast_queue add column if not exists created_at timestamptz not null default now();
alter table email_forecast_queue add column if not exists available_at timestamptz not null default now();
alter table email_forecast_queue add column if not exists last_error text;

create table if not exists seed_forecast_queue (
  event_id text primary key, trigger text not null check (trigger in ('bill','invoice_change','manual')),
  business_date date not null, status text not null default 'pending', claim_token text,
  lease_until timestamptz, attempts integer not null default 0, completed_at timestamptz,
  created_at timestamptz not null default now(), available_at timestamptz not null default now(), last_error text
);
alter table seed_forecast_queue drop constraint if exists seed_forecast_queue_trigger_check;
alter table seed_forecast_queue add constraint seed_forecast_queue_trigger_check
  check (trigger in ('bill','invoice_change','manual','bank_txn','daily'));

create or replace function claim_email_forecast(p_token text, p_mailpit_workflow boolean)
returns setof email_forecast_queue language plpgsql security invoker as $$
declare mailpit_reserved boolean := not p_mailpit_workflow and exists(
  select 1 from agent_control where key='demo_auto_reminders' and value->>'on'='true');
begin
  update email_forecast_queue set status='failed', claim_token=null, lease_until=null, last_error='attempts_exhausted'
    where attempts >= 3 and (status='pending' or (status='processing' and lease_until < now()))
      and (not mailpit_reserved or message_id not like 'mailpit:%');
  return query update email_forecast_queue q set status='processing', claim_token=p_token,
    lease_until=now()+interval '30 minutes', attempts=q.attempts+1
  where q.message_id=(select x.message_id from email_forecast_queue x
    where x.attempts < 3 and ((x.status='pending' and x.available_at <= now()) or (x.status='processing' and x.lease_until < now()))
    and (not mailpit_reserved or x.message_id not like 'mailpit:%')
    order by x.business_date, x.message_id for update skip locked limit 1)
  returning q.*;
end $$;
revoke execute on function claim_email_forecast(text,boolean) from public;

create or replace function claim_email_forecast(p_token text)
returns setof email_forecast_queue language sql security invoker set search_path=public as $$
  select * from claim_email_forecast(p_token,false)
$$;
revoke execute on function claim_email_forecast(text) from public;

create or replace function claim_seed_forecast(p_token text, p_demo_overdraft boolean)
returns setof seed_forecast_queue language plpgsql security invoker as $$
begin
  update seed_forecast_queue set status='failed', claim_token=null, lease_until=null, last_error='attempts_exhausted'
    where attempts >= 3 and (status='pending' or (status='processing' and lease_until < now()))
      and (p_demo_overdraft or event_id not like 'demo-overdraft:%');
  return query update seed_forecast_queue q set status='processing', claim_token=p_token,
    lease_until=now()+interval '30 minutes', attempts=q.attempts+1
  where q.event_id=(select x.event_id from seed_forecast_queue x
    where x.attempts < 3 and ((x.status='pending' and x.available_at <= now()) or (x.status='processing' and x.lease_until < now()))
      and (p_demo_overdraft or x.event_id not like 'demo-overdraft:%')
    order by x.created_at, x.event_id for update skip locked limit 1)
  returning q.*;
end $$;
revoke execute on function claim_seed_forecast(text,boolean) from public;

create or replace function claim_seed_forecast(p_token text)
returns setof seed_forecast_queue language sql security invoker set search_path=public as $$
  select * from claim_seed_forecast(p_token,false)
$$;
revoke execute on function claim_seed_forecast(text) from public;

create or replace function finish_forecast_job(p_kind text, p_id text, p_token text, p_success boolean)
returns boolean language plpgsql security invoker as $$
begin
  if p_kind='email' then
    update email_forecast_queue set status=case when p_success then 'done' when attempts >= 3 then 'failed' else 'pending' end,
      available_at=case when p_success then available_at else now()+interval '5 minutes' * power(2,least(attempts-1, 2)) end,
      completed_at=case when p_success then now() else null end,
      last_error=case when p_success then null else 'forecast_failed' end, claim_token=null, lease_until=null
    where message_id=p_id and status='processing' and claim_token=p_token and lease_until > now();
  elsif p_kind='seed' then
    update seed_forecast_queue set status=case when p_success then 'done' when attempts >= 3 then 'failed' else 'pending' end,
      available_at=case when p_success then available_at else now()+interval '5 minutes' * power(2,least(attempts-1, 2)) end,
      completed_at=case when p_success then now() else null end,
      last_error=case when p_success then null else 'forecast_failed' end, claim_token=null, lease_until=null
    where event_id=p_id and status='processing' and claim_token=p_token and lease_until > now();
  else raise exception 'invalid forecast job kind'; end if;
  return found;
end $$;
revoke execute on function finish_forecast_job(text,text,text,boolean) from public;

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
  if p_status in ('processed','irrelevant','review_required') then
    insert into email_forecast_queue(message_id,business_date)
    select e.message_id, (now() at time zone 'America/Toronto')::date from emails e
    left join seed_meta sm on sm.key='seed'
    where e.message_id=p_message_id and not (e.source='gmail' and p_status='irrelevant')
      and (e.source <> 'seed' or e.held_back
      or sm.updated_at is null or e.created_at > sm.updated_at)
    on conflict (message_id) do nothing;
  end if;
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
create index if not exists forecast_runs_business_date_idx on forecast_runs ((details->>'as_of'), run_at desc);

create table if not exists action_plans (
  id text primary key,
  forecast_run_id int not null references forecast_runs(id) on delete cascade,
  terms jsonb not null check (jsonb_typeof(terms) = 'array'),
  requires_client_approval boolean not null,
  created_at timestamptz not null default now()
);

create table if not exists action_plan_decisions (
  plan_id text primary key references action_plans(id) on delete cascade,
  decision text not null check (decision in ('approved', 'rejected')),
  client_actor text not null check (btrim(client_actor) <> ''),
  terms jsonb not null,
  decided_at timestamptz not null default now()
);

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
alter table actions add column if not exists details jsonb;
alter table actions add column if not exists plan_id text references action_plans(id) on delete cascade;
create index if not exists actions_plan_idx on actions (plan_id);

create table if not exists event_log (
  id serial primary key,
  ts timestamptz default now(),
  step text,
  details jsonb
);
create index if not exists event_log_ts_idx on event_log (ts);
create unique index if not exists cash_risk_case_idx on event_log ((details->>'case_key'))
  where step = 'cash_risk_analyst';
create index if not exists cash_risk_business_date_idx on event_log ((details->'baseline'->>'as_of'), id desc)
  where step = 'cash_risk_analyst';

insert into action_plans(id, forecast_run_id, terms, requires_client_approval)
select details->>'case_key', (details->>'forecast_run_id')::int, details#>'{recommendation,actions}',
       coalesce(details#>>'{recommendation,status}' = 'awaiting_approval', false) or exists (
         select 1 from jsonb_array_elements(details#>'{recommendation,actions}') a
         where a->>'type' in ('overdraft','invoice_finance','discount_offer')
           or (a->>'cost')::numeric > 0 or (a->>'fee')::numeric > 0
       )
from event_log where step = 'cash_risk_analyst' and details->>'case_key' is not null
  and jsonb_typeof(details#>'{recommendation,actions}') = 'array'
  and details#>'{recommendation,actions}' <> '[]'::jsonb
on conflict (id) do nothing;

update actions a set plan_id = p.id,
  status = case when p.requires_client_approval and a.status = 'approved' then 'awaiting_approval' else a.status end
from action_plans p
where a.plan_id is null and a.details->>'plan_id' = p.id and a.forecast_run_id = p.forecast_run_id;

-- Stage only tested, free outreach for Mailpit demo cases. Financing and other terms keep their owner decision.
create or replace function stage_demo_reminders(p_report jsonb, p_run_id int)
returns jsonb language plpgsql security invoker set search_path=public as $$
declare automatic_plan text := (p_report->>'case_key') || ':mailpit-reminders';
  case_event text := p_report->>'event_id';
  proposed jsonb := coalesce(p_report#>'{recommendation,actions}','[]');
  reminders jsonb; tested jsonb; remaining jsonb; term jsonb;
begin
  if p_report->>'status' is distinct from 'act' or p_report ? 'investigation_status'
     or not exists(select 1 from agent_control where key='demo_auto_reminders' and value->>'on'='true')
     or exists(select 1 from agent_control where key='kill_switch' and value->>'on'='true')
     or not exists(select 1 from emails where message_id=case_event and source='mailpit' and visible) then
    return p_report;
  end if;

  select jsonb_agg(t) into reminders from jsonb_array_elements(proposed) t
    where t->>'type'='reminder' and t->>'target_type'='invoice' and (t->>'cost')::numeric=0;
  if reminders is null then
    with results as (
      select step->'result' as result from jsonb_array_elements(coalesce(p_report->'trace','[]')) step
        where step->>'tool' in ('test_fixes','test_plans','test_free_shortlist')
    ), comparisons as (
      select test from results cross join lateral jsonb_array_elements(
        coalesce(result->'plans',jsonb_build_array(result))) test
    )
    select test into tested from comparisons
      where (test->>'comparison_cost')::numeric=0 and jsonb_array_length(test->'actions')>0
        and (test#>>'{customer_outcomes,pays_by_deadline,p_shortfall_91d_after}')::numeric
            < (test->>'p_shortfall_91d_after')::numeric
        and not exists(select 1 from jsonb_array_elements(test->'actions') t where
          t->>'type' is distinct from 'reminder' or t->>'target_type' is distinct from 'invoice'
          or (t->>'cost')::numeric is distinct from 0)
      order by (test#>>'{customer_outcomes,pays_by_deadline,p_shortfall_91d_after}')::numeric,
               jsonb_array_length(test->'actions'), (test->>'test_id')::int limit 1;
    reminders := tested->'actions';
  end if;

  if reminders is null then return p_report; end if;
  perform pg_advisory_xact_lock(hashtextextended('demo-auto-reminders',0));
  select jsonb_agg(t) into reminders from jsonb_array_elements(reminders) t
    join invoices inv on inv.id=(t->>'target_id')::int
    join customers c on c.id=inv.customer_id
    where inv.status in ('sent','overdue','partially_paid') and inv.amount>coalesce(inv.amount_paid,0)
      and coalesce(nullif(trim(c.ap_email),''),trim(c.email))<>''
      and (t->>'pay_by')::date >= (now() at time zone 'America/Toronto')::date
      and (select type from payment_signals where invoice_id=inv.id and validation_status='validated'
           order by created_at desc,id desc limit 1) is distinct from 'dispute'
      and not exists(select 1 from actions a where a.type='reminder' and a.target_id=inv.id
        and a.status in ('approved','sending','captured_mailpit','sent') and a.created_at>now()-interval '7 days');
  if reminders is null then return p_report; end if;

  insert into action_plans(id,forecast_run_id,terms,requires_client_approval)
    values (automatic_plan,p_run_id,reminders,false) on conflict(id) do nothing;
  if not found then return p_report; end if;
  for term in select value from jsonb_array_elements(reminders) loop
    insert into actions(forecast_run_id,type,target_type,target_id,cost,status,details,plan_id)
      values (p_run_id,'reminder','invoice',(term->>'target_id')::int,0,'approved',
              term || jsonb_build_object('plan_id',automatic_plan),automatic_plan);
  end loop;
  if proposed<>'[]' then
    select coalesce(jsonb_agg(t),'[]') into remaining from jsonb_array_elements(proposed) t
      where not(reminders @> jsonb_build_array(t));
    p_report := jsonb_set(p_report,'{recommendation,actions}',remaining);
    if remaining='[]' then p_report := jsonb_set(p_report,'{recommendation,status}','"automatic"'); end if;
  end if;
  return p_report || jsonb_build_object('automatic_plan_id',automatic_plan);
end $$;
revoke execute on function stage_demo_reminders(jsonb,int) from public;

-- A forecast, its investigation trace and its action bundles publish together.
create or replace function save_cash_risk_case(p_report jsonb)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare
  case_key text := p_report->>'case_key';
  forecast_row jsonb := p_report->'forecast';
  saved jsonb;
  analysis_event_id int;
  run_id int;
  proposal jsonb;
  proposals jsonb := coalesce(p_report#>'{recommendation,actions}', '[]');
  needs_approval boolean;
  action_id int;
  action_ids jsonb := '[]'::jsonb;
begin
  if case_key is null or case_key = '' then raise exception 'case key required'; end if;
  perform pg_advisory_xact_lock(hashtextextended(case_key, 0));
  select id, details into analysis_event_id, saved from event_log
    where step = 'cash_risk_analyst' and details->>'case_key' = case_key;
  if found then
    if saved->>'status' = 'monitor' or saved ? 'recommendation' or saved ? 'automatic_plan_id' then return saved; end if;
    run_id := (saved->>'forecast_run_id')::int;
    insert into event_log(step,details) values ('cash_risk_analyst_attempt', saved - 'forecast');
  else
    insert into forecast_runs(trigger,n_simulations,shortfall_probability,worst_week,weekly_summary,details)
    values (forecast_row->>'trigger',(forecast_row->>'n_simulations')::int,
            (forecast_row->>'shortfall_probability')::numeric,(forecast_row->>'worst_week')::int,
            forecast_row->'weekly_summary',forecast_row->'details') returning id into run_id;
  end if;

  p_report := stage_demo_reminders(p_report,run_id);
  proposals := coalesce(p_report#>'{recommendation,actions}', '[]');
  if proposals <> '[]' then
    needs_approval := true;
    insert into action_plans(id, forecast_run_id, terms, requires_client_approval)
    values (case_key, run_id, proposals, needs_approval);
    if needs_approval then
      p_report := jsonb_set(p_report, '{recommendation,status}', '"awaiting_approval"');
    end if;
  end if;

  for proposal in select value from jsonb_array_elements(proposals)
  loop
    insert into actions(forecast_run_id,type,target_type,target_id,cost,status,draft_text,details,plan_id)
    values (run_id,proposal->>'type',proposal->>'target_type',(proposal->>'target_id')::int,
            (proposal->>'cost')::numeric,p_report#>>'{recommendation,status}',
            null,proposal || jsonb_build_object('plan_id', case_key),case_key)
    returning id into action_id;
    action_ids := action_ids || to_jsonb(action_id);
  end loop;
  saved := p_report || jsonb_build_object('forecast_run_id', run_id, 'action_ids', action_ids);
  if analysis_event_id is null then
    insert into event_log(step,details) values ('cash_risk_analyst', saved);
  else
    update event_log set details = saved where id = analysis_event_id;
  end if;
  return saved;
end $$;
revoke execute on function save_cash_risk_case(jsonb) from public;

create or replace function decide_action_plan(p_plan_id text, p_decision text, p_client_actor text, p_terms jsonb)
returns action_plan_decisions language plpgsql security invoker set search_path = public as $$
declare plan action_plans%rowtype; saved action_plan_decisions%rowtype;
begin
  if p_decision is null or p_decision not in ('approved', 'rejected')
     or p_client_actor is null or btrim(p_client_actor) = '' then raise exception 'a client decision and actor are required'; end if;
  select * into strict plan from action_plans where id = p_plan_id for update;
  if p_terms is distinct from plan.terms then raise exception 'plan terms changed'; end if;
  select * into saved from action_plan_decisions where plan_id = p_plan_id;
  if found then
    if saved.decision <> p_decision or saved.client_actor <> p_client_actor then
      raise exception 'a decision already exists for this plan';
    end if;
    return saved;
  end if;
  insert into action_plan_decisions(plan_id, decision, client_actor, terms)
  values (p_plan_id, p_decision, p_client_actor, plan.terms) returning * into saved;
  update actions set status = p_decision where plan_id = p_plan_id and status = 'awaiting_approval';
  return saved;
end $$;
revoke execute on function decide_action_plan(text,text,text,jsonb) from public;

-- Demo approval, simulated availability and the reforecast publish in one transaction.
create or replace function approve_demo_overdraft_plan(p_plan_id text, p_client_actor text, p_terms jsonb)
returns action_plan_decisions language plpgsql security invoker set search_path=public as $$
declare plan action_plans%rowtype; saved action_plan_decisions%rowtype;
  item actions%rowtype; facility credit_facilities%rowtype;
  already_decided boolean; active jsonb; expected numeric; available numeric; additional numeric;
  business_day date := (now() at time zone 'America/Toronto')::date;
  job_id text := 'demo-overdraft:' || p_plan_id;
begin
  select * into strict plan from action_plans where id=p_plan_id for update;
  select exists(select 1 from action_plan_decisions where plan_id=p_plan_id) into already_decided;
  select * into saved from decide_action_plan(p_plan_id,'approved',p_client_actor,p_terms);
  if already_decided then return saved; end if;

  select * into item from actions where plan_id=p_plan_id and type='overdraft' and status='approved' for update;
  if not found then return saved; end if;
  if item.target_type is distinct from 'credit_facility' or not exists (
    select 1 from jsonb_array_elements(saved.terms) as t(term) where term=item.details-'plan_id'
  ) or (select count(*) from actions where plan_id=p_plan_id and type='overdraft')<>1 then
    raise exception 'Overdraft action does not match the approved plan';
  end if;
  if exists(select 1 from agent_control where key='kill_switch' and value->>'on'='true') then
    raise exception 'The kill switch is on';
  end if;

  perform pg_advisory_xact_lock(hashtextextended('demo-overdraft-availability',0));
  select * into strict facility from credit_facilities where id=item.target_id and type='overdraft' for share;
  select details into active from event_log where step='demo.overdraft_activated' order by id desc limit 1;
  select coalesce((details->>'credit_line')::numeric,0) into strict expected from forecast_runs where id=plan.forecast_run_id;
  available := coalesce((active->>'available_limit')::numeric,0);
  additional := (item.details->>'limit')::numeric;
  if active is not null and (active->>'facility_id')::int is distinct from facility.id then
    raise exception 'The demo facility changed';
  end if;
  if expected<>available or additional is null or additional<=0 or additional<>round(additional,2)
     or facility.limit_amount is null or available+additional>facility.limit_amount
     or facility.annual_rate is distinct from (item.details->>'annual_rate')::numeric then
    raise exception 'The approved terms no longer match the available demo overdraft';
  end if;
  insert into event_log(step,details) values ('demo.overdraft_activated',jsonb_build_object(
    'action_id',item.id,'plan_id',plan.id,'facility_id',facility.id,'business_date',business_day,
    'additional_limit',additional,'available_limit',available+additional,'annual_rate',facility.annual_rate));
  update actions set status='done' where id=item.id;
  insert into seed_forecast_queue(event_id,trigger,business_date) values (job_id,'manual',business_day);
  return saved;
end $$;
revoke execute on function approve_demo_overdraft_plan(text,text,jsonb) from public;

-- Claim and record an outbound intent in one transaction. A claimed action is
-- never automatically reclaimed: a timeout can mean the provider accepted it.
drop function if exists claim_plan_email(int,jsonb,jsonb,text,text,text,text,text);
create or replace function claim_plan_email(p_action_id int, p_details jsonb, p_invoice jsonb,
  p_recipient text, p_sender text, p_subject text, p_body text, p_message_id text, p_transport text default 'gmail')
returns boolean language plpgsql security invoker set search_path=public as $$
declare item actions%rowtype; plan action_plans%rowtype; inv invoices%rowtype;
  customer customers%rowtype; outbound_source text;
begin
  if p_transport is null or p_transport not in ('gmail','mailpit') then return false; end if;
  outbound_source := 'outbound_'||p_transport;
  select * into item from actions where id=p_action_id for update;
  if not found or item.plan_id is null or item.status is distinct from 'approved'
    or item.type not in ('reminder','discount_offer') or item.target_type <> 'invoice'
    or item.details is distinct from p_details then return false; end if;
  select * into strict plan from action_plans where id=item.plan_id for share;
  if (plan.requires_client_approval and not exists (select 1 from action_plan_decisions d where d.plan_id=plan.id
      and d.decision='approved' and d.terms=plan.terms))
    or (not plan.requires_client_approval and (p_transport<>'mailpit' or item.type<>'reminder' or item.cost is distinct from 0
        or right(plan.id,length(':mailpit-reminders'))<>':mailpit-reminders'
        or not exists(select 1 from agent_control where key='demo_auto_reminders' and value->>'on'='true')))
    or not exists (select 1 from jsonb_array_elements(plan.terms) t where t = item.details - 'plan_id')
    then return false; end if;
  select * into inv from invoices where id=item.target_id for share;
  if not found or inv.status not in ('sent','overdue','partially_paid') or inv.amount-coalesce(inv.amount_paid,0) <= 0
    or inv.customer_id is distinct from (p_invoice->>'customer_id')::int
    or inv.invoice_number is distinct from p_invoice->>'invoice_number'
    or inv.due_date is distinct from (p_invoice->>'due_date')::date
    or inv.amount-coalesce(inv.amount_paid,0) is distinct from (p_invoice->>'amount_outstanding')::numeric
    or item.details->>'pay_by' is null
    or (item.details->>'pay_by')::date < (now() at time zone 'America/Toronto')::date
    then return false; end if;
  select * into customer from customers where id=inv.customer_id for share;
  if not found or p_recipient is null or lower(trim(coalesce(nullif(customer.ap_email,''),customer.email))) is distinct from lower(trim(p_recipient))
    then return false; end if;
  if not plan.requires_client_approval and
    (select type from payment_signals where invoice_id=inv.id and validation_status='validated'
     order by created_at desc,id desc limit 1)='dispute' then return false; end if;
  if item.type in ('reminder','discount_offer') then
    perform pg_advisory_xact_lock(hashtextextended('plan-email:'||item.type||':'||inv.id::text, 0));
    if exists (select 1 from actions a join emails e on e.thread_id='action:'||a.id
      where a.type=item.type and a.target_id=inv.id and a.id <> item.id and e.source=outbound_source
      and ('submission_pending'=any(e.labels) or (item.type='reminder' and e.received_at > now()-interval '7 days')))
      then return false; end if;
  end if;
  update actions set status='sending', draft_text=p_body where id=item.id;
  insert into emails(message_id,thread_id,source,from_address,to_address,subject,body_text,received_at,visible,held_back,labels)
  values(p_message_id,'action:'||item.id,outbound_source,p_sender,p_recipient,p_subject,p_body,now(),false,false,
         array['outbound','submission_pending']);
  insert into event_log(step,details) values ('plan_email.claimed',jsonb_build_object(
    'action_id',item.id,'plan_id',plan.id,'message_id',p_message_id,'transport',p_transport));
  return true;
end $$;
revoke execute on function claim_plan_email(int,jsonb,jsonb,text,text,text,text,text,text) from public;

create or replace function complete_plan_email(p_action_id int, p_message_id text, p_gmail_id text)
returns boolean language plpgsql security invoker set search_path=public as $$
begin
  if p_gmail_id = '' then return false; end if;
  update actions set status=case when p_gmail_id is null then 'captured_mailpit' else 'sent' end
    where id=p_action_id and status='sending'
    and exists (select 1 from emails where message_id=p_message_id and thread_id='action:'||p_action_id
                and source=case when p_gmail_id is null then 'outbound_mailpit' else 'outbound_gmail' end
                and 'submission_pending'=any(labels));
  if not found then return false; end if;
  update emails set labels=case when p_gmail_id is null then array['outbound','captured_mailpit']
                            else array['outbound','gmail_accepted','gmail_id:'||p_gmail_id] end where message_id=p_message_id;
  insert into event_log(step,details) values (
    case when p_gmail_id is null then 'plan_email.captured_mailpit' else 'plan_email.sent' end,jsonb_build_object(
    'action_id',p_action_id,'message_id',p_message_id,'gmail_id',p_gmail_id));
  return true;
end $$;
revoke execute on function complete_plan_email(int,text,text) from public;

-- An agreement is recorded once its terms are confirmed. Installments replace the original date in forecasts.
create table if not exists bill_payment_schedules (
  id serial primary key,
  bill_id int not null unique references bills(id) on delete cascade,
  confirmation_ref text not null check (btrim(confirmation_ref) <> ''),
  source_plan_id text,
  fee numeric(12,2) not null check (fee >= 0),
  prior_transaction_ids int[] not null default '{}',
  confirmed_at timestamptz not null default now()
);

create table if not exists bill_payment_installments (
  id serial primary key,
  schedule_id int not null references bill_payment_schedules(id) on delete cascade,
  pay_on date not null,
  amount numeric(12,2) not null check (amount > 0)
);
create index if not exists bill_installments_schedule_idx on bill_payment_installments (schedule_id);

create table if not exists bill_payment_allocations (
  installment_id int not null references bill_payment_installments(id) on delete cascade,
  transaction_id int not null references bank_transactions(id),
  amount numeric(12,2) not null check (amount > 0),
  recorded_at timestamptz not null default now(),
  primary key (installment_id, transaction_id)
);
create index if not exists bill_allocations_transaction_idx on bill_payment_allocations (transaction_id);

create or replace function confirm_bill_payment_schedule(p_bill_id int, p_confirmation_ref text,
  p_installments jsonb, p_fee numeric default 0, p_plan_id text default null)
returns int language plpgsql security invoker set search_path = public as $$
declare
  bill bills%rowtype; existing bill_payment_schedules%rowtype;
  paid numeric; prior_transaction_ids int[]; total numeric; schedule_id int;
begin
  select * into strict bill from bills where id = p_bill_id for update;
  if jsonb_typeof(p_installments) is distinct from 'array' or p_fee is null or p_fee < 0
     or p_fee <> round(p_fee, 2) then raise exception 'invalid schedule terms'; end if;
  if jsonb_array_length(p_installments) < 2 or exists (
    select 1 from jsonb_to_recordset(p_installments) as i(pay_on date, amount numeric)
    where i.pay_on is null or i.amount is null or i.amount <= 0 or i.amount <> round(i.amount, 2)
  ) or exists (select 1 from jsonb_array_elements(p_installments) item
               where item - array['pay_on','amount'] <> '{}'::jsonb)
  then raise exception 'a split requires valid installment dates and positive amounts in cents'; end if;

  select * into existing from bill_payment_schedules where bill_id = p_bill_id;
  if found then
    if existing.confirmation_ref = p_confirmation_ref and existing.fee = p_fee
      and existing.source_plan_id is not distinct from p_plan_id and p_installments = (
        select jsonb_agg(jsonb_build_object('pay_on', i.pay_on, 'amount', i.amount) order by i.id)
        from bill_payment_installments i where i.schedule_id = existing.id
      ) then return existing.id; end if;
    raise exception 'this bill already has a confirmed schedule';
  end if;
  if bill.paid_date is not null or not coalesce(bill.is_movable,false) or bill.supplier_id is null then
    raise exception 'the bill must be an unpaid, movable supplier bill';
  end if;

  if p_plan_id is not null or p_fee > 0 then
    if not exists (
      select 1 from action_plans p
      left join action_plan_decisions d on d.plan_id = p.id
      cross join lateral jsonb_array_elements(p.terms) a
      where p.id = p_plan_id and a->>'type' = 'split_supplier_payment'
        and (a->>'target_id')::int = p_bill_id and coalesce((a->>'fee')::numeric,0) = p_fee
        and a->'installments' = p_installments
        and d.decision = 'approved' and d.terms = p.terms
        and exists (select 1 from actions saved where saved.plan_id = p.id and saved.status = 'approved'
                    and saved.details - 'plan_id' = a)
    ) then raise exception 'the exact schedule requires a matching plan and applicable client approval'; end if;
  end if;

  select coalesce(sum(-amount), 0), coalesce(array_agg(id), '{}') into paid, prior_transaction_ids from bank_transactions
    where bill_id = p_bill_id and amount < 0 and date <= (now() at time zone 'America/Toronto')::date;
  select sum(i.amount) into total from jsonb_to_recordset(p_installments) as i(pay_on date, amount numeric);
  if paid >= bill.amount or total <> bill.amount - paid + p_fee then
    raise exception 'installments must sum to the outstanding bill amount plus its confirmed fee';
  end if;
  insert into bill_payment_schedules(bill_id, confirmation_ref, source_plan_id, fee, prior_transaction_ids)
    values (p_bill_id, p_confirmation_ref, p_plan_id, p_fee, prior_transaction_ids) returning id into schedule_id;
  insert into bill_payment_installments(schedule_id,pay_on,amount)
    select schedule_id,i.pay_on,i.amount from jsonb_to_recordset(p_installments) as i(pay_on date,amount numeric);
  update actions set status = 'done' where plan_id = p_plan_id and type = 'split_supplier_payment'
    and target_id = p_bill_id and status = 'approved' and details->'installments' = p_installments
    and coalesce((details->>'fee')::numeric,0) = p_fee;
  insert into event_log(step,details) values ('bill_payment_schedule_confirmed', jsonb_build_object(
    'schedule_id',schedule_id,'bill_id',p_bill_id,'plan_id',p_plan_id,'confirmation_ref',p_confirmation_ref));
  return schedule_id;
end $$;
revoke execute on function confirm_bill_payment_schedule(int,text,jsonb,numeric,text) from public;

create or replace function allocate_bill_payment(p_installment_id int, p_transaction_id int, p_amount numeric)
returns bill_payment_allocations language plpgsql security invoker set search_path = public as $$
declare
  item bill_payment_installments%rowtype; schedule bill_payment_schedules%rowtype;
  bank bank_transactions%rowtype; allocation bill_payment_allocations%rowtype;
  allocated numeric; item_paid numeric;
begin
  if p_amount is null or p_amount <= 0 or p_amount <> round(p_amount,2) then
    raise exception 'allocate a positive amount in cents';
  end if;
  select * into strict item from bill_payment_installments where id = p_installment_id;
  select * into strict schedule from bill_payment_schedules where id = item.schedule_id for update;
  select * into strict bank from bank_transactions where id = p_transaction_id for update;
  select * into allocation from bill_payment_allocations
    where installment_id = p_installment_id and transaction_id = p_transaction_id;
  if found then
    if allocation.amount <> p_amount then raise exception 'payment already matched with a different amount'; end if;
    return allocation;
  end if;
  if bank.amount >= 0 or bank.invoice_id is not null
      or bank.bill_id is not null and bank.bill_id <> schedule.bill_id
      or p_transaction_id = any(schedule.prior_transaction_ids)
      or bank.date < (schedule.confirmed_at at time zone 'America/Toronto')::date
      or bank.date > (now() at time zone 'America/Toronto')::date then
    raise exception 'match an outgoing bank transaction for this bill on or after confirmation';
  end if;
  select coalesce(sum(amount), 0) into allocated from bill_payment_allocations where transaction_id = p_transaction_id;
  select coalesce(sum(amount), 0) into item_paid from bill_payment_allocations where installment_id = p_installment_id;
  if allocated + p_amount > -bank.amount or item_paid + p_amount > item.amount then
    raise exception 'allocation exceeds the transaction or installment balance';
  end if;
  insert into bill_payment_allocations(installment_id,transaction_id,amount)
    values (p_installment_id,p_transaction_id,p_amount) returning * into allocation;
  update bank_transactions set bill_id = schedule.bill_id where id = p_transaction_id and bill_id is null;
  if (select sum(a.amount) from bill_payment_allocations a join bill_payment_installments i on i.id = a.installment_id
      where i.schedule_id = schedule.id) = (select sum(i.amount) from bill_payment_installments i where i.schedule_id = schedule.id) then
    update bills set paid_date = (
      select max(t.date) from bill_payment_allocations a join bill_payment_installments i on i.id = a.installment_id
      join bank_transactions t on t.id = a.transaction_id where i.schedule_id = schedule.id
    ) where id = schedule.bill_id;
  end if;
  return allocation;
end $$;
revoke execute on function allocate_bill_payment(int,int,numeric) from public;

create or replace function bill_payment_schedule_as_of(p_as_of date)
returns table(bill_id int, installment_id int, pay_on date, amount numeric, remaining_amount numeric)
language sql stable security invoker set search_path = public as $$
  select s.bill_id, i.id, i.pay_on, i.amount, i.amount - coalesce(sum(a.amount) filter (
    where t.date <= p_as_of and a.recorded_at < (p_as_of+1)::timestamp at time zone 'America/Toronto'
  ),0)
  from bill_payment_schedules s join bill_payment_installments i on i.schedule_id = s.id
  left join bill_payment_allocations a on a.installment_id = i.id
  left join bank_transactions t on t.id = a.transaction_id
  where s.confirmed_at < (p_as_of+1)::timestamp at time zone 'America/Toronto'
  group by s.bill_id, i.id order by i.pay_on, i.id
$$;
revoke execute on function bill_payment_schedule_as_of(date) from public;

-- Apply a due-date move only while the approved terms still match the ledger.
create or replace function apply_bill_due_date_move(p_action_id int)
returns bills language plpgsql security invoker set search_path = public as $$
declare item actions%rowtype; bill bills%rowtype; plan action_plans%rowtype; linked_plan_id text; old_date date; new_date date;
begin
  select plan_id into strict linked_plan_id from actions where id = p_action_id;
  select * into strict plan from action_plans where id = linked_plan_id for share;
  select * into strict item from actions where id = p_action_id for update;
  if item.type is distinct from 'reschedule_bill' or item.target_type is distinct from 'bill'
     or item.details ? 'verification_needed' then raise exception 'this action requires a different executor'; end if;
  if item.plan_id is distinct from linked_plan_id or not exists (
    select 1 from jsonb_array_elements(plan.terms) t where t = item.details - 'plan_id'
  ) then
    raise exception 'action terms differ from the recorded plan'; end if;
  select * into strict bill from bills where id = item.target_id for update;
  if item.status = 'done' then return bill; end if;
  if item.status is distinct from 'approved' or not exists (
    select 1 from action_plan_decisions where plan_id = plan.id and decision = 'approved' and terms = plan.terms
  ) then raise exception 'the plan requires approval before execution'; end if;
  old_date := (item.details->>'old_pay_date')::date;
  new_date := (item.details->>'new_pay_date')::date;
  if not coalesce(bill.is_movable,false) or bill.paid_date is not null or new_date is distinct from bill.due_date
      or old_date is null or old_date >= bill.due_date
      or new_date < (now() at time zone 'America/Toronto')::date
      or coalesce(bill.scheduled_pay_date,bill.due_date) <> old_date
      or exists (select 1 from bill_payment_schedules where bill_id = bill.id) then
    raise exception 'the bill no longer matches the planned move'; end if;
  update bills set scheduled_pay_date = new_date where id = bill.id returning * into bill;
  update actions set status = 'done' where id = p_action_id;
  insert into event_log(step,details) values ('bill_due_date_move', jsonb_build_object(
    'action_id',p_action_id,'plan_id',plan.id,'bill_id',bill.id,'old_pay_date',old_date,'new_pay_date',new_date));
  return bill;
end $$;
revoke execute on function apply_bill_due_date_move(int) from public;

-- Apply the exact saved terms of an approved action. A supplier's confirmation
-- is required for a split or a move beyond the contractual due date.
create or replace function apply_approved_bill_action(p_action_id int, p_confirmation text default null)
returns jsonb language plpgsql security invoker set search_path=public as $$
declare
  linked_plan_id text; plan action_plans%rowtype; item actions%rowtype; bill bills%rowtype;
  old_date date; new_date date;
  business_day date := (now() at time zone 'America/Toronto')::date;
begin
  if exists (select 1 from agent_control where key='kill_switch' and value->>'on'='true') then
    raise exception 'the kill switch is on'; end if;
  select plan_id into strict linked_plan_id from actions where id=p_action_id;
  select * into strict plan from action_plans where id=linked_plan_id for share;
  select * into strict item from actions where id=p_action_id for update;
  if item.target_type is distinct from 'bill' or item.type not in ('reschedule_bill','split_supplier_payment')
     or item.plan_id is distinct from linked_plan_id
     or not exists (select 1 from jsonb_array_elements(plan.terms) t where t=item.details-'plan_id')
     or not exists (select 1 from action_plan_decisions d where d.plan_id=plan.id and
                    d.decision='approved' and d.terms=plan.terms) then
    raise exception 'the exact payment change requires approval'; end if;
  if item.status='done' then return jsonb_build_object('action_id',item.id,'status','done','forecast_queued',false); end if;
  if item.status is distinct from 'approved' then raise exception 'action is no longer eligible'; end if;
  if item.type='reschedule_bill' and not (item.details ? 'verification_needed') then
    perform apply_bill_due_date_move(item.id);
  else
    if nullif(btrim(p_confirmation),'') is null or length(p_confirmation)>500 then
      raise exception 'record a supplier confirmation reference'; end if;
    if item.type='split_supplier_payment' then
      if exists (select 1 from jsonb_to_recordset(item.details->'installments') x(pay_on date)
                 where x.pay_on < business_day) then raise exception 'an installment date has passed'; end if;
      perform confirm_bill_payment_schedule(item.target_id,btrim(p_confirmation),item.details->'installments',
                                          (item.details->>'fee')::numeric,plan.id);
    else
      select * into strict bill from bills where id=item.target_id for update;
      old_date := (item.details->>'old_pay_date')::date;
      new_date := (item.details->>'new_pay_date')::date;
      if bill.supplier_id is null or not coalesce(bill.is_movable,false) or bill.is_recurring
         or bill.paid_date is not null or new_date is null or new_date < business_day or new_date <= bill.due_date
         or coalesce(bill.scheduled_pay_date,bill.due_date) is distinct from old_date
         or coalesce((item.details->>'cost')::numeric,0) <> 0
         or exists (select 1 from bill_payment_schedules where bill_id=bill.id)
         or exists (select 1 from bank_transactions where bill_id=bill.id and amount<0) then
        raise exception 'the bill no longer matches the proposed extension'; end if;
      update bills set scheduled_pay_date=new_date where id=bill.id;
      update actions set status='done' where id=item.id;
      insert into event_log(step,details) values('bill_due_date_move',jsonb_build_object(
        'action_id',item.id,'plan_id',plan.id,'bill_id',bill.id,'old_pay_date',old_date,'new_pay_date',new_date,
        'confirmation_ref',btrim(p_confirmation)));
    end if;
  end if;
  insert into seed_forecast_queue(event_id,trigger,business_date) values('bill-action:'||item.id,'bill',business_day)
    on conflict(event_id) do nothing;
  return jsonb_build_object('action_id',item.id,'status','done','forecast_queued',true);
end $$;
revoke execute on function apply_approved_bill_action(int,text) from public;

-- Post a reconciled statement and its reforecast job in one transaction.
create or replace function import_bank_statement(p_source text, p_as_of date, p_balance numeric, p_rows jsonb)
returns jsonb language plpgsql security invoker set search_path=public as $$
declare
  business_day date := (now() at time zone 'America/Toronto')::date;
  opening bank_balance%rowtype;
  tx bank_transactions%rowtype;
  invoice invoices%rowtype;
  row_data record;
  invoice_key int;
  reference text;
  paid numeric;
  net numeric := 0;
  inserted int := 0;
  job_id text;
begin
  if nullif(btrim(p_source),'') is null or p_as_of is null or p_as_of > business_day
     or p_balance is null or p_balance <> round(p_balance,2)
     or jsonb_typeof(p_rows) is distinct from 'array' then raise exception 'invalid statement'; end if;
  perform pg_advisory_xact_lock(hashtextextended('bank_statement',0));
  select * into strict opening from bank_balance order by date desc limit 1 for update;
  for row_data in
    select * from jsonb_to_recordset(p_rows)
      as item(external_id text, booked_on date, amount numeric, description text, invoice_number text)
    order by booked_on, external_id
  loop
    if nullif(btrim(row_data.external_id),'') is null or row_data.booked_on is null
       or row_data.booked_on > p_as_of or row_data.amount is null or row_data.amount = 0
       or row_data.amount <> round(row_data.amount,2) then raise exception 'invalid bank row'; end if;
    invoice_key := null;
    reference := nullif(upper(btrim(row_data.invoice_number)),'');
    if reference is null and row_data.amount > 0 then
      select min(candidate) into reference from (
        select distinct upper(m[1]) as candidate
        from regexp_matches(coalesce(row_data.description,''),'\mNB-[0-9]+\M','gi') m
      ) refs having count(*)=1;
      if not exists (select 1 from invoices where invoice_number=reference) then reference := null; end if;
    end if;
    if reference is not null then
      select * into strict invoice from invoices where invoice_number=reference for update;
      if row_data.amount <= 0 or invoice.issued_date > row_data.booked_on or invoice.status = 'draft' then
        raise exception 'invalid invoice receipt'; end if;
      invoice_key := invoice.id;
    end if;
    select * into tx from bank_transactions where external_source=p_source and external_id=row_data.external_id;
    if found then
      if (tx.date,tx.amount,tx.description,tx.invoice_id) is distinct from
         (row_data.booked_on,row_data.amount,row_data.description,invoice_key) then
        raise exception 'bank transaction identifier has different data'; end if;
      continue;
    end if;
    if row_data.booked_on < opening.date then raise exception 'new transactions predate the latest balance'; end if;
    if invoice_key is not null then
      if invoice.paid_date > row_data.booked_on then raise exception 'receipt predates a recorded invoice payment'; end if;
      paid := coalesce(invoice.amount_paid,0) + row_data.amount;
      if paid > invoice.amount then raise exception 'receipt exceeds the invoice balance'; end if;
      update invoices set
        import_opening_paid=coalesce(invoice.import_opening_paid,invoice.amount_paid,0),
        import_opening_paid_on=case when invoice.import_opening_paid is null then invoice.paid_date
                                    else invoice.import_opening_paid_on end,
        paid_date=row_data.booked_on, amount_paid=paid,
        status=case when paid=amount then 'paid' when invoice.status='disputed' then 'disputed' else 'partially_paid' end
        where id=invoice_key;
    end if;
    insert into bank_transactions(date,amount,description,invoice_id,external_source,external_id)
      values(row_data.booked_on,row_data.amount,row_data.description,invoice_key,p_source,row_data.external_id);
    net := net + row_data.amount;
    inserted := inserted + 1;
  end loop;
  if inserted = 0 and exists (select 1 from bank_balance where date=p_as_of and balance=p_balance) then
    return jsonb_build_object('imported',0,'forecast_queued',false); end if;
  if p_as_of < opening.date or opening.balance + net <> p_balance then
    raise exception 'statement rows do not reconcile to the closing balance'; end if;
  insert into bank_balance(date,balance) values(p_as_of,p_balance)
    on conflict(date) do update set balance=excluded.balance;
  insert into event_log(step,details) values('bank_statement.imported',
    jsonb_build_object('source',p_source,'date',p_as_of,'imported',inserted)) returning 'bank:'||id into job_id;
  insert into seed_forecast_queue(event_id,trigger,business_date) values(job_id,'bank_txn',business_day);
  return jsonb_build_object('imported',inserted,'forecast_queued',true);
end $$;
revoke execute on function import_bank_statement(text,date,numeric,jsonb) from public;

create or replace function imported_invoice_payments_as_of(p_as_of date)
returns table(invoice_id int, amount_paid numeric, paid_date date)
language sql stable security invoker set search_path=public as $$
  select i.id, case when i.import_opening_paid_on <= p_as_of then i.import_opening_paid else 0 end
       + coalesce(sum(t.amount),0),
       greatest(max(t.date),case when i.import_opening_paid_on <= p_as_of then i.import_opening_paid_on end)
    from invoices i
    left join bank_transactions t on t.invoice_id=i.id and t.external_source is not null and t.date <= p_as_of
    where i.import_opening_paid is not null and i.issued_date <= p_as_of
    group by i.id;
$$;
revoke execute on function imported_invoice_payments_as_of(date) from public;

create or replace function cash_followups(p_as_of date)
returns table(action_id int, invoice_id int, invoice_number text, pay_by date,
              sent_on date, outstanding numeric, outcome text, deadline_missed boolean,
              signal_type text, signal_message_id text, promised_date date)
language sql stable security invoker set search_path=public as $$
  select a.id, i.id, i.invoice_number, (a.details->>'pay_by')::date, sent.day, due.amount,
    case
      when due.amount <= 0 then 'paid'
      when received.amount > 0 then 'partially_paid'
      when signal.type='dispute' then 'disputed'
      when signal.type='promise' then 'promised'
      when signal.type='remittance' then 'remittance_received'
      when greatest((a.details->>'pay_by')::date,signal.promised_date) < p_as_of then
        case when bank.day >= greatest((a.details->>'pay_by')::date,signal.promised_date)
             then 'missed' else 'payment_unverified' end
      when sent.captured then 'awaiting_demo_reply' else 'awaiting_reply'
    end,
    coalesce(due.amount > 0 and greatest((a.details->>'pay_by')::date,signal.promised_date) < p_as_of
             and bank.day >= greatest((a.details->>'pay_by')::date,signal.promised_date),false),
    signal.type, signal.source_email_id, signal.promised_date
  from actions a join invoices i on a.target_id=i.id and a.target_type='invoice'
  join lateral (select (min(e.received_at) at time zone 'America/Toronto')::date as day,
                       min(e.received_at) as sent_at, bool_or(e.source='outbound_mailpit') as captured from emails e
                where e.thread_id='action:'||a.id
                  and ((e.source='outbound_gmail' and 'gmail_accepted'=any(e.labels))
                    or (e.source='outbound_mailpit' and 'captured_mailpit'=any(e.labels)))) sent
    on sent.day <= p_as_of
  left join imported_invoice_payments_as_of(p_as_of) imported on imported.invoice_id=i.id
  cross join lateral (select i.amount-coalesce(imported.amount_paid,
    case when i.paid_date <= p_as_of then i.amount_paid end,0) as amount) due
  cross join lateral (select sum(t.amount) as amount from bank_transactions t
    where t.invoice_id=i.id and t.amount > 0 and t.date between sent.day and p_as_of) received
  cross join (select max(date) as day from bank_balance where date <= p_as_of) bank
  left join lateral (
    select s.type, s.source_email_id, s.promised_date from payment_signals s join emails e on e.message_id=s.source_email_id
    where s.invoice_id=i.id and s.validation_status='validated' and e.received_at >= sent.sent_at and
      (e.received_at at time zone 'America/Toronto')::date <= p_as_of
    order by e.received_at desc,s.id desc limit 1
  ) signal on true
  where a.type in ('reminder','discount_offer') and a.status in ('sent','captured_mailpit')
    and a.details->>'pay_by' is not null
  order by sent.day desc,a.id desc;
$$;
revoke execute on function cash_followups(date) from public;

create or replace function queue_cash_monitoring(p_daily boolean default true)
returns integer language plpgsql security invoker set search_path=public as $$
declare business_day date := (now() at time zone 'America/Toronto')::date; queued int;
begin
  insert into seed_forecast_queue(event_id,trigger,business_date)
    select 'follow-up:'||f.action_id||':'||due.day,'daily',business_day
      from cash_followups(business_day) f
      cross join lateral (select greatest(f.pay_by,f.promised_date) as day) due
      where f.outstanding > 0 and due.day < business_day
    union all
    select 'daily:'||business_day,'daily',business_day where p_daily
    on conflict(event_id) do nothing;
  get diagnostics queued = row_count;
  return queued;
end $$;
revoke execute on function queue_cash_monitoring(boolean) from public;

-- The next later revision tells us which date was known at an earlier cutoff.
create or replace function bill_dates_before_later_changes(p_as_of date)
returns table(bill_id int, scheduled_on date)
language sql stable security invoker set search_path=public as $$
  select distinct on ((details->>'bill_id')::int) (details->>'bill_id')::int, (details->>'old_pay_date')::date
  from event_log
  where step='bill_due_date_move' and ts >= (p_as_of + 1)::timestamp at time zone 'America/Toronto'
  order by (details->>'bill_id')::int,ts,id
$$;
revoke execute on function bill_dates_before_later_changes(date) from public;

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
                           'actions','action_plans','action_plan_decisions','event_log','seed_meta','incidents',
                           'agent_control','email_forecast_queue','seed_forecast_queue','bill_payment_schedules','bill_payment_installments','bill_payment_allocations']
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
    grant execute on function save_cash_risk_case(jsonb) to service_role;
    grant execute on function stage_demo_reminders(jsonb,int) to service_role;
    grant execute on function claim_email_forecast(text) to service_role;
    grant execute on function claim_email_forecast(text,boolean) to service_role;
    grant execute on function claim_seed_forecast(text) to service_role;
    grant execute on function claim_seed_forecast(text,boolean) to service_role;
    grant execute on function finish_forecast_job(text,text,text,boolean) to service_role;
    grant execute on function decide_action_plan(text,text,text,jsonb) to service_role;
    grant execute on function approve_demo_overdraft_plan(text,text,jsonb) to service_role;
    grant execute on function claim_plan_email(int,jsonb,jsonb,text,text,text,text,text,text) to service_role;
    grant execute on function complete_plan_email(int,text,text) to service_role;
    grant execute on function confirm_bill_payment_schedule(int,text,jsonb,numeric,text) to service_role;
    grant execute on function allocate_bill_payment(int,int,numeric) to service_role;
    grant execute on function bill_payment_schedule_as_of(date) to service_role;
    grant execute on function apply_bill_due_date_move(int) to service_role;
    grant execute on function apply_approved_bill_action(int,text) to service_role;
    grant execute on function import_bank_statement(text,date,numeric,jsonb) to service_role;
    grant execute on function imported_invoice_payments_as_of(date) to service_role;
    grant execute on function cash_followups(date) to service_role;
    grant execute on function queue_cash_monitoring(boolean) to service_role;
    grant execute on function bill_dates_before_later_changes(date) to service_role;
  end if;
end $$;

-- Tell PostgREST (Supabase API) to pick up new tables/views immediately.
notify pgrst, 'reload schema';
