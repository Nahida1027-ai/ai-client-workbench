from pathlib import Path
p=Path('app/web/app.js');s=p.read_text(encoding='utf8')
s=s.replace("esc(String(r[k]??'—').slice(0,100))", "esc((typeof cellText==='function'?cellText(k,r[k]):String(r[k]??'—')).slice(0,100))")
s=s.replace("['valid_until','due_at','created_at','collected_at'].includes(k)", "['valid_until','due_at','created_at','collected_at','verified_at','expires_at'].includes(k)")
s=s.replace('外部Webhook、许可与配额执行、自动客服发送尚未完成集成', '外部Webhook和自动客服发送尚未完成集成。许可、配额与发送状态引擎已完成本地契约测试')
p.write_text(s,encoding='utf8')
