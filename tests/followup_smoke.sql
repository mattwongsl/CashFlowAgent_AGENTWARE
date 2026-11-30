-- Run on a disposable database with schema.sql applied.
begin;
do $$
declare
  today date := (now() at time zone 'America/Toronto')::date;
  inv int; vendor int; bill int; a int; move int; split_bill int; split int; terms jsonb; report jsonb; result jsonb;
  first_row jsonb; second_row jsonb;
begin
  insert into bank_balance(date,balance) values(today-4,1000);
  insert into invoices(invoice_number,subtotal,hst,amount,issued_date,due_date,status)
    values ('NB-900101',100,0,100,today-20,today-4,'overdue') returning id into inv;
  terms := jsonb_build_array(jsonb_build_object('type','reminder','target_type','invoice','target_id',inv,
      'pay_by',today-3,'cost',0));
  report := save_cash_risk_case(jsonb_build_object('case_key','test-follow','status','act','forecast',
    '{"trigger":"manual","n_simulations":10,"shortfall_probability":0.5}'::jsonb,
    'recommendation',jsonb_build_object('status','awaiting_approval','actions',terms)));
  a := (report#>>'{action_ids,0}')::int;
  update actions set status='sent' where id=a;
  insert into emails(message_id,thread_id,source,from_address,to_address,received_at,labels) values
    ('test-sent','action:'||a,'outbound_gmail','me@example.test','them@example.test',now()-interval '5 days',array['gmail_accepted']),
    ('test-reply','original-thread','gmail','them@example.test','me@example.test',now()-interval '4 days',null);
  if (select outcome from cash_followups(today) where action_id=a) <> 'payment_unverified' then
    raise exception 'a stale bank statement should leave the outcome unverified'; end if;
  insert into payment_signals(invoice_id,type,promised_date,source_email_id,validation_status)
    values(inv,'promise',today-2,'test-reply','validated');
  if (select outcome from cash_followups(today) where action_id=a) <> 'promised' then
    raise exception 'the validated reply should be linked to the follow-up'; end if;
  if queue_cash_monitoring(false) <> 1 or queue_cash_monitoring(false) <> 0 then
    raise exception 'missed deadlines must schedule one reforecast'; end if;
  first_row := jsonb_build_array(jsonb_build_object('external_id','first','booked_on',today-1,'amount',40,
      'description','deposit for NB-900101'));
  result := import_bank_statement('test-bank',today-1,1040,first_row);
  if (result->>'imported')::int <> 1 or not exists(select 1 from seed_forecast_queue where trigger='bank_txn') then
    raise exception 'receipt must book and queue a reforecast'; end if;
  if not exists (select 1 from cash_followups(today) where action_id=a and outcome='partially_paid' and outstanding=60) then
    raise exception 'balance should reflect the partial payment'; end if;
  if (import_bank_statement('test-bank',today-1,1040,first_row)->>'imported')::int <> 0 then
    raise exception 'repeat statement should be idempotent'; end if;
  second_row := jsonb_build_array(jsonb_build_object('external_id','second','booked_on',today,'amount',60,
      'description','balance','invoice_number','NB-900101'));
  begin
    perform import_bank_statement('test-bank',today,1101,second_row);
    raise exception 'unreconciled statement accepted' using errcode='XX000';
  exception when raise_exception then null;
  end;
  if (select amount_paid from invoices where id=inv) <> 40 then raise exception 'failed batch changed the invoice'; end if;
  perform import_bank_statement('test-bank',today,1100,first_row||second_row);
  if not exists (select 1 from cash_followups(today) where action_id=a and outcome='paid' and outstanding=0) then
    raise exception 'verified payment should close the follow-up'; end if;
  if (select amount_paid from imported_invoice_payments_as_of(today-1) where invoice_id=inv) <> 40 then
    raise exception 'later receipts leaked into the historical snapshot'; end if;

  insert into suppliers(name) values ('Test vendor') returning id into vendor;
  insert into bills(supplier_id,category,amount,bill_date,due_date,scheduled_pay_date)
    values(vendor,'raw_materials',500,today-3,today+5,today+2) returning id into bill;
  insert into bills(supplier_id,category,amount,bill_date,due_date,scheduled_pay_date)
    values(vendor,'raw_materials',500,today-3,today+5,today+2) returning id into split_bill;
  terms := jsonb_build_array(
    jsonb_build_object('type','reschedule_bill','target_type','bill','target_id',bill,'old_pay_date',today+2,
      'new_pay_date',today+9,'verification_needed','supplier confirmation','cost',0),
    jsonb_build_object('type','split_supplier_payment','target_type','bill','target_id',split_bill,'fee',5,'cost',5,
      'installments',jsonb_build_array(jsonb_build_object('pay_on',today+5,'amount',200),
                                      jsonb_build_object('pay_on',today+9,'amount',305))));
  report := save_cash_risk_case(jsonb_build_object('case_key','test-supplier','status','act','forecast',
    '{"trigger":"manual","n_simulations":10,"shortfall_probability":0.5}'::jsonb,
    'recommendation',jsonb_build_object('status','awaiting_approval','actions',terms)));
  move := (report#>>'{action_ids,0}')::int;
  split := (report#>>'{action_ids,1}')::int;
  begin
    perform apply_approved_bill_action(move,'signed email');
    raise exception 'unapproved action applied' using errcode='XX000';
  exception when raise_exception then null;
  end;
  perform decide_action_plan('test-supplier','approved','owner',terms);
  begin
    perform apply_approved_bill_action(split,null);
    raise exception 'unconfirmed split applied' using errcode='XX000';
  exception when raise_exception then null;
  end;
  perform apply_approved_bill_action(move,'signed email');
  perform apply_approved_bill_action(split,'supplier mail reference');
  if (select scheduled_pay_date from bills where id=bill) <> today+9
      or (select count(*) from bill_payment_installments i join bill_payment_schedules s on s.id=i.schedule_id
          where s.bill_id=split_bill) <> 2
      or (select count(*) from seed_forecast_queue where trigger='bill') <> 2 then
    raise exception 'approved terms were not applied and queued'; end if;
  if (apply_approved_bill_action(split,'supplier mail reference')->>'forecast_queued')::boolean then
    raise exception 'duplicate supplier application'; end if;
  if (select scheduled_on from bill_dates_before_later_changes(today-1) where bill_id=bill) <> today+2 then
    raise exception 'approved date leaked into historical forecast'; end if;
end $$;
rollback;
