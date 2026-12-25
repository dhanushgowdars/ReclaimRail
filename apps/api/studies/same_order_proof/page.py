"""A page on this computer only. It opens Razorpay Checkout for an order that already exists."""

import json
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from studies.same_order_proof.proof import Log

_ID = r"^(pay|order)_[A-Za-z0-9]{1,64}$"
_WORD = r"^[A-Za-z0-9_]{1,64}$"


class BrowserEvent(BaseModel):
    """What Checkout told the page. Free text and contact data are refused, not stored."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(pattern=_WORD)
    session: str = Field(pattern=r"^[a-z0-9]{8}$")
    event: Literal["opened", "failed", "success", "closed", "refused"]
    payment: str | None = Field(default=None, pattern=_ID)
    code: str | None = Field(default=None, pattern=_WORD)
    reason: str | None = Field(default=None, pattern=_WORD)
    source: str | None = Field(default=None, pattern=_WORD)
    step: str | None = Field(default=None, pattern=_WORD)


_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Same-order proof</title>
<style>body{font:16px/1.5 system-ui;max-width:640px;margin:40px auto;padding:0 16px}
button{font:inherit;padding:10px 16px;margin:4px 0}pre{white-space:pre-wrap}</style>
<h1>Same-order proof</h1><p><b>Razorpay Test Mode. No real money.</b> Use only Razorpay's official
test cards, test UPI IDs and test banks. Browser session <b id="who"></b></p>
<div id="orders"></div><pre id="log"></pre>
<script src="https://checkout.razorpay.com/v1/checkout.js"></script><script>
const data=__DATA__;
let who=sessionStorage.getItem("who");
if(!who){const b=crypto.getRandomValues(new Uint8Array(4));
who=[...b].map(x=>x.toString(16).padStart(2,"0")).join("");sessionStorage.setItem("who",who)}
document.getElementById("who").textContent=who;
const word=v=>typeof v==="string"&&/^[A-Za-z0-9_]{1,64}$/.test(v)?v:null;
async function tell(label,event,more={}){
 const r=await fetch("/event",{method:"POST",headers:{"Content-Type":"application/json"},
 body:JSON.stringify({label,session:who,event,...more})});
 document.getElementById("log").textContent+=
 new Date().toLocaleTimeString()+" "+label+": "+event+" "+(more.reason||"")+
 (r.ok?"":" (NOT SAVED)")+"\\n"}
for(const [label,order] of Object.entries(data.orders)){
 const b=document.createElement("button");b.textContent="Open order "+label;
 b.onclick=()=>{
  const c=new Razorpay({key:data.key,order_id:order,name:"ReclaimRail Test Mode",
   description:"Same-order proof",retry:{enabled:false},
   handler:r=>tell(label,"success",{payment:r.razorpay_payment_id}),
   modal:{ondismiss:()=>tell(label,"closed")}});
  c.on("payment.failed",r=>{const e=r.error||{},id=e.metadata&&e.metadata.payment_id;
   tell(label,id?"failed":"refused",{payment:id||null,code:word(e.code),reason:word(e.reason),
   source:word(e.source),step:word(e.step)})});
  tell(label,"opened").then(()=>c.open())};
 const p=document.createElement("p");p.append(b);document.getElementById("orders").append(p)}
</script></html>"""


def build_app(log: Log, key_id: str) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.get("/", response_class=HTMLResponse)
    def show() -> str:
        data = json.dumps({"key": key_id, "orders": log.orders()}).replace("<", "\\u003c")
        return _PAGE.replace("__DATA__", data)

    @app.post("/event", status_code=204)
    def save(event: BrowserEvent) -> None:
        if event.label not in log.orders():
            raise HTTPException(404)
        log.add("browser", **event.model_dump(exclude_none=True))

    return app
