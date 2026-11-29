"""Explicit contact fields and recognised phone/email minimisation at output boundaries."""
from copy import deepcopy
import re

MOBILE=re.compile(r'(?<![\dA-Za-z])(?:\+?86[ -]?)?(1[3-9]\d[ -]?\d{4}[ -]?\d{4})(?!\d)')
EMAIL=re.compile(r'(?<![A-Za-z0-9_.+-])[A-Za-z0-9.!#$%&\'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9-]+)+')
PRIVATE_KINDS={'account','source','lead','customer','conversation','draft','activity','permission','suppression','identity_link','delivery','auto_eval','import_job','import_batch','task','deal','discovery','capability','rule','cost','model_run'}
IDENTIFIERS={'id','kind','account_id','secondary_account_id','author_id','external_id','identity','source_id','source_lead_id',
 'customer_id','conversation_id','draft_id','left_customer_id','right_customer_id','faq_id','auto_eval_id','job_id','application_id',
 'created_at','updated_at','occurred_at','collected_at','confirmed_at','expires_at','valid_until','due_at','inbound_at'}


def mask_text(value,public_contacts=()):
    if not isinstance(value,str):return value
    value=MOBILE.sub(lambda m:m.group(0) if m.group(0) in public_contacts else m.group(0)[:3]+'****'+re.sub(r'\D','',m.group(1))[-4:],value)
    return EMAIL.sub(lambda m:m.group(0) if m.group(0) in public_contacts else m.group(0)[0]+'***@'+m.group(0).split('@',1)[1],value)


def mask_contact(value):
    if not value:return ''
    value=str(value)
    masked=mask_text(value)
    if masked!=value:return masked
    if re.fullmatch(r'.\*{3}(?:..|@[^\s]+)|\+?\d{1,3}\*{4}\d{4}',value):return value
    return value[:1]+'***'+value[-2:] if len(value)>3 else '***'


def mask_nested(value,public_contacts=()):
    if isinstance(value,str):return mask_text(value,public_contacts)
    if isinstance(value,list):return [mask_nested(item,public_contacts) for item in value]
    if isinstance(value,dict):return {key:(item if key in IDENTIFIERS else mask_nested(item,public_contacts)) for key,item in value.items()}
    return value


def public_record(record):
    result=deepcopy(record)
    if record.get('kind') in PRIVATE_KINDS:
        contacts=set()
        if record.get('kind')=='draft':
            for reference in record.get('knowledge_refs',[]):
                quote=str(reference.get('quote',''))
                contacts.update(m.group(0) for pattern in (MOBILE,EMAIL) for m in pattern.finditer(quote))
        result=mask_nested(result,contacts)
        if record.get('kind')=='lead':
            for key in ('owner_id','owner_revision'):
                value=record.get(key)
                if isinstance(value,str) and re.fullmatch('[0-9a-f]{32}',value):result[key]=value
        if record.get('kind')=='customer' and 'contact' in record:
            result['contact']=mask_contact(record.get('contact',''))
            result['contact_present']=bool(record.get('contact'))
        changed=[key for key,value in record.items() if key not in IDENTIFIERS and result.get(key)!=value]
        if changed:result['private_fields']=changed
    return result


def project_response(value):
    if isinstance(value,list):return [project_response(item) for item in value]
    if isinstance(value,dict):
        if isinstance(value.get('kind'),str) and value['kind'] in PRIVATE_KINDS and value.get('id'):return public_record(value)
        return {key:project_response(item) for key,item in value.items()}
    return value


def preserve_masked(old,clean):
    """A normal edit cannot silently replace original values with display masks."""
    public=public_record(old)
    for key in tuple(clean):
        if key in old and public.get(key)!=old[key]:
            if clean[key]==public.get(key):clean[key]=old[key]
            elif isinstance(clean[key],str) and '***' in clean[key]:
                raise ValueError('含脱敏片段的字段不能直接改写，请先获授权查看原文或重新填写完整内容')
    return clean
