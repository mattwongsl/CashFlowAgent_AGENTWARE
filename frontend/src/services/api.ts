export async function get<T>(path:string, token:string, params:Record<string,string>):Promise<T>{
 const response=await fetch(`/api/${path}?${new URLSearchParams(params)}`,{headers:{Authorization:`Bearer ${token}`}});
 if (!response.ok) throw new Error(response.status===401?'Access key is missing or invalid.':'Could not load business data. Check the backend connection.');
 return response.json() as Promise<T>;
}
