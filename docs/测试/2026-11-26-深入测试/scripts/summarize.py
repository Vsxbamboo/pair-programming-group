import json,xml.etree.ElementTree as ET
from pathlib import Path
root=Path(__file__).resolve().parent.parent
result={}
for p in root.glob('*.xml'):
    groups={};failures=[]
    for t in ET.parse(p).iter('testcase'):
        name=t.attrib['name'];impl='reference' if '[reference' in name else ('real' if '[real' in name else 'shared')
        item=t.find('failure');item=t.find('error') if item is None else item
        status='passed'
        if t.find('skipped') is not None:status='skipped'
        elif item is not None:status='not_implemented' if 'NotImplementedError' in (item.text or '') else 'failed'
        group=groups.setdefault(impl,{});group[status]=group.get(status,0)+1
        if status=='failed':failures.append({'test':name,'message':item.attrib.get('message','')[:400]})
    result[p.stem]={'groups':groups,'failures':failures}
(root/'test-summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps({k:v['groups'] for k,v in result.items()},ensure_ascii=False,indent=2))
