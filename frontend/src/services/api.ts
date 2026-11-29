export async function get<T>(path:string, token:string, params:Record<string,string>):Promise<T>{
 const response=await fetch(`/api/${path}?${new URLSearchParams(params)}`,{headers:{Authorization:`Bearer ${token}`}});
 if (!response.ok) throw new Error(response.status===401?'Access key is missing or invalid.':'Could not load business data. Check the backend connection.');
 return response.json() as Promise<T>;
}

export async function post<T>(path:string, token:string, body:unknown):Promise<T>{
 const response=await fetch(`/api/${path}`,{method:'POST',headers:{Authorization:`Bearer ${token}`,'Content-Type':'application/json'},body:JSON.stringify(body)});
 if(!response.ok){
  if(response.status===401) throw new Error('Access key is missing or invalid.');
  const data=await response.json().catch(()=>({}));
  throw new Error(typeof data.detail==='string'?data.detail:'Send could not be confirmed. Check Gmail Sent before retrying.');
 }
 return response.json() as Promise<T>;
}
