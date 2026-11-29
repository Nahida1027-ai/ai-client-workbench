const fs=require('fs'),path=require('path'),crypto=require('crypto'),{spawnSync}=require('child_process');
const root=path.resolve(__dirname,'..'),exe=path.resolve(root,process.env.EXE_PATH||'outputs/AIClientWorkbench.exe');
const digest=()=>crypto.createHash('sha256').update(fs.readFileSync(exe)).digest('hex').toUpperCase();
const reportName=process.env.UI_REPORT||'ui-release-v17-results.json';if(path.basename(reportName)!==reportName)throw Error('UI report requires a local filename');
const expected=digest(),results=[];const report=path.join(__dirname,reportName);
const scripts=['ui_v09.cjs','ui_v10.cjs','ui_v11.cjs','ui_v13.cjs','ui_v14.cjs','ui_v15.cjs','ui_v16.cjs','ui_v17.cjs','ui_smoke.cjs','ui_advanced.cjs','ui_v03.cjs','ui_v04.cjs','ui_v05.cjs','ui_v06.cjs','ui_v07.cjs','ui_v08.cjs'];
if(process.env.UI_RESUME_FROM){
 const count=Number(process.env.UI_RESUME_FROM),previous=JSON.parse(fs.readFileSync(report,'utf8'));
 if(!Number.isInteger(count)||count<0||count>scripts.length||previous.exe_sha256!==expected||previous.results.length<count)throw Error('Cannot resume without matching executable evidence');
 for(let i=0;i<count;i++){const item=previous.results[i];if(!item.passed||item.script!==scripts[i])throw Error('Previous suite was not verified');results.push({...item,reused:true});}
}
for(const file of scripts.slice(results.length)){
 const result=spawnSync(process.execPath,[path.join(__dirname,file)],{cwd:root,env:process.env,encoding:'utf8',timeout:240000});
 results.push({script:file,passed:result.status===0,output:result.stdout?.trim()||'',error:result.error?.message||result.stderr?.trim()||''});
 console.log(JSON.stringify(results.at(-1)));if(result.status!==0)break;
}
const passed=results.length===scripts.length&&results.every(r=>r.passed)&&digest()===expected;
fs.writeFileSync(report,JSON.stringify({passed,exe_sha256:expected,date:new Date().toISOString(),results},null,2));
process.exit(passed?0:1);
