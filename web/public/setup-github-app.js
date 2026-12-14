const origin="https://git-insights.pages.dev";
const form=document.getElementById("register"),message=document.getElementById("message");
if(location.origin!==origin){form.hidden=true;message.textContent="Use the canonical Git Insights website."}
else{
 const params=new URLSearchParams(location.search),code=params.get("code"),returnedState=params.get("state");
 if(code||returnedState){
  history.replaceState(null,"",location.pathname);
  const expected=sessionStorage.getItem("gi-app-state");sessionStorage.removeItem("gi-app-state");
  if(expected&&returnedState===expected&&code&&/^[a-zA-Z0-9_-]{10,256}$/.test(code)){
   form.hidden=true;document.getElementById("code").value=code;document.getElementById("result").hidden=false;
  }else{message.textContent="Registration could not be verified. Start again from this page.";}
 }
 form.addEventListener("submit",()=>{
  const state=Array.from(crypto.getRandomValues(new Uint8Array(32)),b=>b.toString(16).padStart(2,"0")).join("");
  sessionStorage.setItem("gi-app-state",state);
  form.action="https://github.com/settings/apps/new?state="+state;
  document.getElementById("manifest").value=JSON.stringify({name:"Git Insights MTCX",url:origin,description:"Read-only repository analytics",hook_attributes:{url:origin+"/webhooks/github",active:true},redirect_url:origin+"/setup-github-app.html",callback_urls:[origin+"/auth/callback"],public:false,request_oauth_on_install:false,default_permissions:{metadata:"read",contents:"read",pull_requests:"read",issues:"read",actions:"read"},default_events:["push","repository"]});
 });
}
