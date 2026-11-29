from pathlib import Path
p=Path(__file__).parent.parent/'app/web/app.js'
s=p.read_text(encoding='utf8')
s=s.replace("let csrf='',me=null,schemas={},accounts=[]", "let customerCache=[];let csrf='',me=null,schemas={},accounts=[]")
s=s.replace("type==='select'||type==='account'", "type==='select'||type==='account'||type==='customer'")
s=s.replace(":options.map(o=>[o,o]);input=", ":type==='customer'?customerCache.map(c=>[c.id,c.name+' · '+getAccountName(c.account_id)]):options.map(o=>[o,o]);input=")
s=s.replace('function editRecord(record){', "async function editRecord(record){customerCache=await api('records/customer');")
s=s.replace("const originalWire=wire;\n",'')
s=s.replace("JSON.stringify(v,null,2)","JSON.stringify(v,null,2)")
p.write_text(s,encoding='utf8')
