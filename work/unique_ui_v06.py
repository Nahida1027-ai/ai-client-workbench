from pathlib import Path
p=Path(__file__).with_name('ui_v06.cjs')
s=p.read_text(encoding='utf8')
s=s.replace(" const account=await p.evaluate", " const customerName='隐私合成客户-'+Date.now(),staffName='privacy-ui-staff-'+Date.now();\n const account=await p.evaluate")
s=s.replace("'隐私合成客户'",'customerName').replace("'privacy-ui-staff'",'staffName')
p.write_text(s,encoding='utf8')
