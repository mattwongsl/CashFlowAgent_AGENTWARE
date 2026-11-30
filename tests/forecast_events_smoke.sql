-- Run only on a disposable database with the schema applied.
begin;
insert into emails(message_id,from_address,to_address,received_at)
values ('forecast-event-email','buyer@example.test','office@example.test',now());
do $$
declare job email_forecast_queue%rowtype; seed_job seed_forecast_queue%rowtype;
begin
  if not claim_email('forecast-event-email','extractor',3) then raise exception 'claim failed'; end if;
  if not finish_email('forecast-event-email','extractor',true,'needs_review','test','processed',
    '[{"type":"payment_delay","validation_status":"unverified","signal_key":"unverified-1"}]','{}')
    then raise exception 'email completion failed'; end if;
  select * into job from claim_email_forecast('worker-1');
  if job.message_id is distinct from 'forecast-event-email' then raise exception 'processed email not queued'; end if;
  if not finish_forecast_job('email', job.message_id, 'worker-1', false) then raise exception 'failure not recorded'; end if;
  if exists(select 1 from claim_email_forecast('worker-2')) then raise exception 'retry was not delayed'; end if;
  update email_forecast_queue set available_at=now() where message_id=job.message_id;
  select * into job from claim_email_forecast('worker-2');
  if not finish_forecast_job('email',job.message_id,'worker-2',true) then raise exception 'success not recorded'; end if;
  if exists(select 1 from claim_email_forecast('worker-3')) then raise exception 'completed job repeated'; end if;
  insert into seed_forecast_queue(event_id,trigger,business_date) values ('seed-change:test','bill',current_date);
  select * into seed_job from claim_seed_forecast('seed-worker');
  if seed_job.event_id is distinct from 'seed-change:test' then raise exception 'seed job not claimed'; end if;
  if not finish_forecast_job('seed',seed_job.event_id,'seed-worker',true) then raise exception 'seed job not completed'; end if;
  insert into seed_meta(key,value,updated_at) values ('seed','{}',now())
    on conflict (key) do update set updated_at=excluded.updated_at;
  insert into emails(message_id,source,from_address,to_address,received_at,created_at,held_back)
  values ('old-seed','seed','a@example.test','b@example.test',now(),now()-interval '1 day',false),
         ('released-seed','seed','a@example.test','b@example.test',now(),now()-interval '1 day',true),
         ('new-seed','seed','a@example.test','b@example.test',now(),now()+interval '1 second',false);
  perform claim_email('old-seed','c1',3);
  perform finish_email('old-seed','c1',false,'noise',null,'irrelevant','[]','{}');
  perform claim_email('released-seed','c2',3);
  perform finish_email('released-seed','c2',false,'noise',null,'irrelevant','[]','{}');
  perform claim_email('new-seed','c3',3);
  perform finish_email('new-seed','c3',false,'noise',null,'irrelevant','[]','{}');
  if exists(select 1 from email_forecast_queue where message_id='old-seed') then raise exception 'initial backlog triggered forecast'; end if;
  if (select count(*) from email_forecast_queue where message_id in ('released-seed','new-seed')) <> 2
    then raise exception 'new or released seed email did not trigger forecast'; end if;
  insert into seed_forecast_queue(event_id,trigger,business_date) values ('seed-change:failure','bill',current_date);
  for n in 1..3 loop
    select * into seed_job from claim_seed_forecast('retry-worker');
    if not finish_forecast_job('seed',seed_job.event_id,'retry-worker',false) then raise exception 'failure not saved'; end if;
    update seed_forecast_queue set available_at=now() where event_id=seed_job.event_id;
  end loop;
  if (select status from seed_forecast_queue where event_id='seed-change:failure') <> 'failed'
    or exists(select 1 from claim_seed_forecast('retry-worker')) then raise exception 'retry limit not enforced'; end if;
end $$;
rollback;
