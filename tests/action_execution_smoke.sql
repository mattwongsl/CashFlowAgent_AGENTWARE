-- Run only against a disposable PostgreSQL database with db/schema.sql applied.
begin;
do $$
declare
  today date := (now() at time zone 'America/Toronto')::date;
  supplier int;
  split_bill int;
  move_bill int;
  prior_tx int;
  payment_tx int;
  final_tx int;
  first_item int;
  second_item int;
  plan_report jsonb;
  saved jsonb;
  installments jsonb;
  terms jsonb;
  schedule int;
  move_action int;
  draft_action int;
  moved bills%rowtype;
  denied boolean;
begin
  insert into suppliers(name) values ('Schedule smoke supplier') returning id into supplier;
  insert into bills(supplier_id, category, amount, bill_date, due_date, scheduled_pay_date)
    values (supplier, 'raw_materials', 1000, today-3, today+7, today+2) returning id into split_bill;
  insert into bills(supplier_id, category, amount, bill_date, due_date, scheduled_pay_date)
    values (supplier, 'ink', 100, today-3, today+8, today+3) returning id into move_bill;
  insert into bank_transactions(date, amount, bill_id) values (today,-100,split_bill) returning id into prior_tx;
  installments := jsonb_build_array(jsonb_build_object('pay_on',today+4,'amount',450),
                                    jsonb_build_object('pay_on',today+12,'amount',460));
  terms := jsonb_build_array(jsonb_build_object('type','split_supplier_payment','target_type','bill',
    'target_id',split_bill,'installments',installments,'fee',10), jsonb_build_object(
    'type','reschedule_bill','target_type','bill','target_id',move_bill,'old_pay_date',today+3,'new_pay_date',today+8));
  plan_report := jsonb_build_object('case_key','smoke-split','status','act',
    'forecast',jsonb_build_object('trigger','bill','n_simulations',5000,'shortfall_probability',0.4),
    'recommendation',jsonb_build_object('status','approved','actions',terms));
  saved := save_cash_risk_case(plan_report);
  move_action := (saved#>>'{action_ids,1}')::int;
  if saved#>>'{recommendation,status}' <> 'awaiting_approval'
      or (save_cash_risk_case(plan_report))->'action_ids' <> saved->'action_ids' then
    raise exception 'paid bundle incorrectly approved or duplicated'; end if;

  denied := false;
  begin perform confirm_bill_payment_schedule(split_bill,'supplier-confirmation',installments,10,'smoke-split');
  exception when raise_exception then denied := true; end;
  if not denied then raise exception 'unapproved schedule accepted'; end if;
  denied := false;
  begin perform apply_bill_due_date_move(move_action);
  exception when raise_exception then denied := true; end;
  if not denied then raise exception 'one move escaped the bundle approval'; end if;
  denied := false;
  begin perform decide_action_plan('smoke-split','approved','client-fixture','[]');
  exception when raise_exception then denied := true; end;
  if not denied then raise exception 'client approved different terms'; end if;

  perform decide_action_plan('smoke-split','approved','client-fixture',terms);
  perform decide_action_plan('smoke-split','approved','client-fixture',terms);
  moved := apply_bill_due_date_move(move_action);
  perform apply_bill_due_date_move(move_action);
  if moved.scheduled_pay_date <> today+8
     or (select count(*) from event_log where step='bill_due_date_move' and details->>'action_id'=move_action::text) <> 1
  then raise exception 'bill move failed or was duplicated'; end if;
  schedule := confirm_bill_payment_schedule(split_bill,'supplier-confirmation',installments,10,'smoke-split');
  if confirm_bill_payment_schedule(split_bill,'supplier-confirmation',installments,10,'smoke-split') <> schedule
  then raise exception 'agreement was duplicated'; end if;
  if exists (select 1 from bill_payment_schedule_as_of(today-1) where bill_id=split_bill)
     or (select sum(remaining_amount) from bill_payment_schedule_as_of(today) where bill_id=split_bill) <> 910
  then raise exception 'incorrect as-of schedule balance'; end if;
  select min(id),max(id) into first_item,second_item from bill_payment_installments where schedule_id=schedule;
  denied := false;
  begin perform allocate_bill_payment(first_item,prior_tx,100);
  exception when raise_exception then denied := true; end;
  if not denied then raise exception 'prior payment counted a second time'; end if;
  insert into bank_transactions(date,amount) values (today,-600) returning id into payment_tx;
  perform allocate_bill_payment(first_item,payment_tx,450);
  perform allocate_bill_payment(first_item,payment_tx,450);
  denied := false;
  begin perform allocate_bill_payment(second_item,payment_tx,151);
  exception when raise_exception then denied := true; end;
  if not denied then raise exception 'bank transfer overallocated'; end if;
  perform allocate_bill_payment(second_item,payment_tx,150);
  if (select sum(remaining_amount) from bill_payment_schedule_as_of(today) where bill_id=split_bill) <> 310
  then raise exception 'incorrect remaining amount after partial settlement'; end if;
  insert into bank_transactions(date,amount) values (today,-310) returning id into final_tx;
  perform allocate_bill_payment(second_item,final_tx,310);
  if (select sum(remaining_amount) from bill_payment_schedule_as_of(today) where bill_id=split_bill) <> 0
     or (select paid_date from bills where id=split_bill) is distinct from today
  then raise exception 'bill did not settle'; end if;

  terms := '[{"type":"reminder","target_type":"invoice","target_id":111,"cost":0,
              "draft_text":"Please confirm the payment date.","email_subject":"Payment follow-up"}]'::jsonb;
  saved := save_cash_risk_case(plan_report || jsonb_build_object('case_key','smoke-reminder',
    'recommendation',jsonb_build_object('status','approved','actions',terms)));
  draft_action := (saved#>>'{action_ids,0}')::int;
  if not exists (select 1 from actions where id=draft_action and status='awaiting_approval'
                and draft_text is null and plan_id='smoke-reminder')
    then raise exception 'reminder must wait for approval before drafting'; end if;
  perform decide_action_plan('smoke-reminder','approved','client-fixture',terms);
end $$;
rollback;
