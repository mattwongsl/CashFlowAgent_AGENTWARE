export async function get<T>(path:string, token:string, params:Record<string,string>):Promise<T>{
 const response=await fetch(`/api/${path}?${new URLSearchParams(params)}`,{headers:{Authorization:`Bearer ${token}`}});
 if (!response.ok) {
  if(response.status===401) throw new Error('Access key is missing or invalid.');
  if(response.status===503) throw new Error('The backend could not load business data (503). Check Supabase settings and the database schema.');
  if(response.status===404) throw new Error('The backend endpoint was not found (404). Check that the backend was restarted after updating.');
  if(response.status===409) {
   const data=await response.json().catch(()=>({}));
   if(typeof data.detail==='string') throw new Error(data.detail);
  }
  throw new Error(`Could not load business data (HTTP ${response.status}). Check the backend terminal.`);
 }
 return response.json() as Promise<T>;
}

export async function post<T>(path:string, token:string, body:unknown):Promise<T>{
 const response=await fetch(`/api/${path}`,{method:'POST',headers:{Authorization:`Bearer ${token}`,'Content-Type':'application/json'},body:JSON.stringify(body)});
 if(!response.ok){
  if(response.status===401) throw new Error('Access key is missing or invalid.');
  const data=await response.json().catch(()=>({}));
  throw new Error(typeof data.detail==='string'?data.detail:'The request could not be confirmed. Refresh and check its status.');
 }
 return response.json() as Promise<T>;
}
