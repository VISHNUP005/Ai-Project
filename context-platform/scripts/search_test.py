import json, sys
from urllib import request
def http(m,u,b=None):
    r=request.Request(u,data=json.dumps(b).encode() if b is not None else None,method=m,headers={"content-type":"application/json"})
    return json.loads(request.urlopen(r,timeout=60).read())
INSTR="Instruct: Given a software feature request, retrieve the requirement rules, data model and API contract that are relevant\nQuery: "
def search(q,k=4,flt=None):
    v=http("POST","http://localhost:11434/api/embed",{"model":"qwen3-embedding:0.6b","input":[INSTR+q]})["embeddings"][0]
    body={"vector":v,"limit":k,"with_payload":True}
    if flt: body["filter"]=flt
    return http("POST","http://localhost:6333/collections/hrms_requirements/points/search",body)["result"]
for q in sys.argv[1:]:
    print(f"\nQ: {q}")
    for h in search(q):
        p=h["payload"]; tag=p["rule_id"] or p["type"]
        print(f"  {h['score']:.3f}  {tag:<13} {p['section'].split(' > ')[-1][:55]}")
