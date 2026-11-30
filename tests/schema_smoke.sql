-- Run only against a disposable PostgreSQL database with the schema applied.
begin;
insert into customers(id,name,email) values (900001,'Test','ap@example.test');
insert into invoices(id,invoice_number,customer_id,subtotal,hst,amount,issued_date,due_date,status)
values (900001,'TEST-900001',900001,100,13,113,current_date,current_date,'sent');
insert into emails(message_id,from_address,to_address,received_at)
values ('test-extraction-message','ap@example.test','office@example.test',now());
do $$ begin
  if not claim_email('test-extraction-message','worker-a',3) then raise exception 'first claim failed'; end if;
  if claim_email('test-extraction-message','worker-b',3) then raise exception 'duplicate claim succeeded'; end if;
  if finish_email('test-extraction-message','worker-b',true,'payment_promise','test','processed','[]','{}')
     then raise exception 'wrong token completed'; end if;
  begin
    perform finish_email('test-extraction-message','worker-a',true,'payment_promise','test','processed',
      '[{"invoice_id":900001,"customer_id":900001,"type":"promise","signal_key":"a"},
        {"invoice_id":"invalid","customer_id":900001,"type":"promise","signal_key":"b"}]','{}');
    raise exception 'bad signal succeeded';
  exception when invalid_text_representation then null;
  end;
  if exists(select 1 from payment_signals where source_email_id='test-extraction-message')
     then raise exception 'partial write survived'; end if;
  if not fail_email('test-extraction-message','worker-a','processing_error',3) then raise exception 'retry failed'; end if;
  if not claim_email('test-extraction-message','worker-b',3) then raise exception 'retry claim failed'; end if;
  if not finish_email('test-extraction-message','worker-b',true,'payment_promise','test','processed',
     '[{"invoice_id":900001,"customer_id":900001,"type":"promise","signal_key":"a"}]','{}')
     then raise exception 'finish failed'; end if;
  if claim_email('test-extraction-message','worker-c',3) then raise exception 'terminal message reclaimed'; end if;
  if (select count(*) from payment_signals where source_email_id='test-extraction-message') <> 1
     then raise exception 'unexpected signal count'; end if;
  if (select count(*) from email_forecast_queue where message_id='test-extraction-message') <> 1
     then raise exception 'validated email was not queued for forecasting'; end if;
  if (select count(*) from claim_email_forecast('forecast-worker-a')) <> 1
     then raise exception 'forecast job was not claimed'; end if;
  if (select count(*) from claim_email_forecast('forecast-worker-b')) <> 0
     then raise exception 'forecast job claimed twice'; end if;
end $$;
rollback;
