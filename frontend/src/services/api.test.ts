import {afterEach,describe,expect,it,vi} from 'vitest';
import {get} from './api';
afterEach(()=>vi.unstubAllGlobals());
describe('dashboard API',()=>{
 it('sends date and authorization and returns data',async()=>{
  const fetcher=vi.fn().mockResolvedValue({ok:true,json:async()=>({items:[]})});vi.stubGlobal('fetch',fetcher);
  expect(await get('invoices','key',{as_of:'2026-01-01'})).toEqual({items:[]});
  expect(fetcher).toHaveBeenCalledWith('/api/invoices?as_of=2026-01-01',{headers:{Authorization:'Bearer key'}});
 });
 it('shows an authentication error',async()=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue({ok:false,status:401}));
  await expect(get('dashboard','bad',{})).rejects.toThrow('Access key');
 });
 it('distinguishes an unavailable database from an old backend endpoint',async()=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValueOnce({ok:false,status:503}).mockResolvedValueOnce({ok:false,status:404}));
  await expect(get('analyst','key',{})).rejects.toThrow('Supabase');
  await expect(get('forecast-activity','key',{})).rejects.toThrow('restarted');
 });
});
