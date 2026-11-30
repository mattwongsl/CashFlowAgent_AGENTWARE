-- Run against a disposable database with schema.sql applied.
begin;
do $$
declare c int; i int; a int; d date := (now() at time zone 'America/Toronto')::date + 7;
  terms jsonb; report jsonb; detail jsonb; snap jsonb;
begin
  insert into customers(name,ap_email) values ('Test', 'ap@example.test') returning id into c;
  insert into invoices(invoice_number,customer_id,subtotal,hst,amount,issued_date,due_date,status)
    values ('PLAN-TEST',c,100,0,100,d-30,d,'sent') returning id into i;
  terms := jsonb_build_array(jsonb_build_object('type','reminder','target_type','invoice',
      'target_id',i,'pay_by',d,'cost',0));
  report := save_cash_risk_case(jsonb_build_object('case_key','plan-email-test','status','act',
     'forecast',jsonb_build_object('trigger','manual','n_simulations',10,'shortfall_probability',0.5),
     'recommendation',jsonb_build_object('status','awaiting_approval','actions',terms)));
  a := (report#>>'{action_ids,0}')::int;
  detail := terms->0 || jsonb_build_object('plan_id','plan-email-test');
  snap := jsonb_build_object('customer_id',c,'invoice_number','PLAN-TEST','due_date',d,'amount_outstanding',100);
  if claim_plan_email(a,detail,snap,'ap@example.test','office@example.test','subject','body','plan-test-message')
    then raise exception 'unapproved claim succeeded'; end if;
  perform decide_action_plan('plan-email-test','approved','test',terms);
  if claim_plan_email(a,detail,snap,'wrong@example.test','office@example.test','subject','body','plan-test-message')
    then raise exception 'wrong recipient accepted'; end if;
  if not claim_plan_email(a,detail,snap,'ap@example.test','office@example.test','subject','body','plan-test-message')
    then raise exception 'approved claim failed'; end if;
  if claim_plan_email(a,detail,snap,'ap@example.test','office@example.test','subject','body','plan-test-message-2')
    then raise exception 'duplicate claim succeeded'; end if;
  if not complete_plan_email(a,'plan-test-message','gmail-123') then raise exception 'completion failed'; end if;
  if not exists (select 1 from emails where message_id='plan-test-message' and 'gmail_accepted'=any(labels))
    then raise exception 'sent record missing'; end if;
  report := save_cash_risk_case(jsonb_build_object('case_key','plan-mailpit-test','status','act',
     'forecast',jsonb_build_object('trigger','manual','n_simulations',10,'shortfall_probability',0.5),
     'recommendation',jsonb_build_object('status','awaiting_approval','actions',terms)));
  a := (report#>>'{action_ids,0}')::int;
  detail := terms->0 || jsonb_build_object('plan_id','plan-mailpit-test');
  perform decide_action_plan('plan-mailpit-test','approved','test',terms);
  if not claim_plan_email(a,detail,snap,'ap@example.test','office@example.test','subject','body','mailpit-test','mailpit')
    then raise exception 'approved local capture failed to claim'; end if;
  if complete_plan_email(a,'mailpit-test','gmail-456') then raise exception 'local capture was marked as sent'; end if;
  if not complete_plan_email(a,'mailpit-test',null) then raise exception 'local capture was not recorded'; end if;
  if not exists(select 1 from emails where message_id='mailpit-test'
      and source='outbound_mailpit' and 'captured_mailpit'=any(labels))
    then raise exception 'local capture record missing'; end if;
  if not exists(select 1 from cash_followups(d-7) where action_id=a and outcome='awaiting_demo_reply')
    then raise exception 'captured message missing from follow-up'; end if;
end $$;
rollback;
