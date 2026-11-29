from pathlib import Path
p=Path('app/web/app.js');s=p.read_text(encoding='utf8')
s=s.replace("async function dashboard(){const s=await api('stats');", "async function dashboard(epoch=loadEpoch){const s=await api('stats');")
s=s.replace("const tasks=await api('records/task');const pending=", "const tasks=await api('records/task');if(epoch!==loadEpoch)return;const pending=")
s=s.replace("async function settingsView(){const cfg=await api('settings');", "async function settingsView(epoch=loadEpoch){const cfg=await api('settings');if(epoch!==loadEpoch)return;")
s=s.replace("async function usersView(){const users=await api('users');", "async function usersView(epoch=loadEpoch){const users=await api('users');if(epoch!==loadEpoch)return;")
p.write_text(s,encoding='utf8')
