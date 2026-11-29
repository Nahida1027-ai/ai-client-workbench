"""Deterministic draft rules; matching evidence is traceable to original text.

These presets are development starting points, not calibrated business models.
No rule in this module grants contact permission or initiates an external action.
"""
from copy import deepcopy
import datetime as dt
import unicodedata

TERM_FIELDS=('keywords','exclude_words','need_terms','price_terms','booking_terms',
             'context_terms','reject_terms','peer_terms','social_terms','support_terms')
TEXT_LIMITS={'name':80,'service_area':80,'description':2000}
ENGINE_VERSION='policy-2.0'


def freshness_points(occurred_at, evaluated_at):
    try:
        occurred = dt.datetime.fromisoformat(occurred_at.replace('Z', '+00:00'))
        if occurred.utcoffset() is None:
            return 0, 'occurred_at'
    except (ValueError, TypeError, AttributeError):
        return 0, 'occurred_at'
    age = evaluated_at - occurred
    if age < dt.timedelta(0):
        return 0, 'valid_occurred_at'
    for days, points in ((1, 10), (7, 7), (30, 3)):
        if age <= dt.timedelta(days=days):
            return points, ''
    return 0, ''


def grade_for_score(score):
    for threshold, grade in ((75, 'A'), (50, 'B'), (25, 'C')):
        if score >= threshold:
            return grade
    return '低相关'


def normalized(value):return unicodedata.normalize('NFKC',value).casefold()


def clean_text(value,limit,label,required=False,multiline=False):
    if not isinstance(value,str):raise ValueError(label+'必须是文字')
    value=unicodedata.normalize('NFKC',value).replace('\r\n','\n').strip()
    if len(value)>limit or required and not value:raise ValueError(label+f'需为{1 if required else 0}至{limit}字')
    if any(unicodedata.category(c).startswith('C') and not (multiline and c=='\n') for c in value):
        raise ValueError(label+'不能包含控制字符')
    return value


def normalize_policy(config):
    if not isinstance(config,dict) or set(config)-set(TEXT_LIMITS)-set(TERM_FIELDS):raise ValueError('评分规则格式或字段无效')
    result={key:clean_text(config.get(key,''),limit,key,key=='name',key=='description') for key,limit in TEXT_LIMITS.items()}
    for key in TERM_FIELDS:
        values=config.get(key,[])
        if not isinstance(values,list) or len(values)>50:raise ValueError(key+'最多填写50个词组')
        seen=set();result[key]=[]
        for value in values:
            value=clean_text(value,60,key,True)
            folded=normalized(value)
            if folded not in seen:result[key].append(value);seen.add(folded)
    return result


def presets():
    general=normalize_policy({'name':'通用咨询规则草案',
      'need_terms':['需要','想要','找服务','怎么安装','如何使用'],
      'price_terms':['多少钱','报价','价格','怎么收费'],
      'booking_terms':['预约','下单','想购买','请报价'],
      'context_terms':['今天','明天','周末','具体环境'],
      'reject_terms':['不需要','没有购买需求','不要联系','退订'],
      'peer_terms':['专业接单','同行互推','欢迎找我'],
      'social_terms':['一起玩','找搭子','免费组队'],
      'support_terms':['售后','投诉','退款','订单有问题']})
    delta=normalize_policy(dict(general,name='三角洲护航规则草案',keywords=['三角洲','护航'],
      description='游戏服务需求初筛草案。报价、区服、排期及售后条件由人工核实。合成规则尚未经独立业务样本校准。',
      need_terms=['找护航','求护航','有没有护航','想找护航','护航服务'],
      price_terms=['多少钱','怎么收费','什么价','报价','价格','收费'],
      booking_terms=['预约护航','想下单','准备下单','请报价'],
      context_terms=['今晚','今天','明天','周末','周六','周日','排期'],
      reject_terms=['不找护航','不需要护航','别再联系','不要联系','退订'],
      peer_terms=['我做护航','我是护航','护航接单','专业接单','招打手','欢迎找我'],
      social_terms=['一起玩','组队','找搭子','免费带','随便玩'],
      support_terms=['售后','投诉','退款','上次体验','上次服务','订单有问题']))
    return [{'id':'general_draft','name':'通用咨询（待校准）','config':deepcopy(general)},
            {'id':'delta_escort_draft','name':'三角洲护航（待校准）','config':deepcopy(delta)}]


def text_map(text):
    """Normalize clusters while keeping half-open Python character offsets."""
    pieces=[];starts=[];ends=[];index=0
    while index<len(text):
        end=index+1
        while end<len(text) and (unicodedata.combining(text[end]) or
              '\u1100'<=text[index]<='\u11ff' and '\u1100'<=text[end]<='\u11ff'):
            end+=1
        piece=normalized(text[index:end]);pieces.append(piece)
        starts.extend([index]*len(piece));ends.extend([end]*len(piece));index=end
    return ''.join(pieces),starts,ends


def evaluate(source,config,at=None):
    config=normalize_policy(config)
    if not isinstance(source,dict) or not isinstance(source.get('content_text'),str) or not 1<=len(source['content_text'].strip())<=30000:
        raise ValueError('评分正文需为1至30000字')
    text=source['content_text'];folded,starts,ends=text_map(text);signals=[];hits={key:[] for key in TERM_FIELDS}
    def mark(category,term,start,end):
        if end<=start:return
        left,right=starts[start],ends[end-1]
        item={'category':category,'term':term,'quote':text[left:right],'start':left,'end':right}
        if item not in signals:signals.append(item)
    def find_terms(category,values):
        found=[]
        for term in values:
            needle=normalized(term);start=folded.find(needle)
            if start>=0:found.append(term);mark(category,term,start,start+len(needle))
        return found
    for key in TERM_FIELDS:hits[key]=find_terms(key,config[key])
    # Fixed refusal markers remain effective even when a draft omits them.
    refusal=find_terms('reject_terms',['不要联系','别再联系','别联系','退订','没有购买需求','不需要','不购买','不想买','不找护航'])
    quoted=find_terms('N',['朋友说','转发','引用','开玩笑'])
    question=any(c in text for c in '?？') or any(t in folded for t in ('怎么','如何','能否','是否','有没有'))
    negative=bool(refusal or hits['reject_terms'])
    commercial=bool(hits['price_terms'] or hits['booking_terms'])
    inquiry=bool(hits['need_terms'] or commercial)
    if negative:category,label='rejected','明确拒绝或无需求'
    elif hits['support_terms']:category,label='support','售后或投诉，需人工处理'
    elif hits['peer_terms']:category,label='peer','同行推广或招募'
    elif hits['exclude_words']:category,label='excluded','命中业务排除词'
    elif hits['social_terms'] and not commercial:category,label='social','普通组队或社交'
    elif inquiry:category,label='inquiry','有需求表达，待人工核实'
    elif question:category,label='question','一般问题，采购意向未知'
    else:category,label='discussion','普通讨论，采购意向未知'
    candidate=category in ('inquiry','question')
    d=(30 if inquiry and hits['context_terms'] else 20 if inquiry else 10 if question else 0) if candidate else 0
    i=(25 if hits['booking_terms'] else 18 if hits['price_terms'] else 10 if inquiry else 0) if candidate else 0
    area=find_terms('F',[config['service_area']]) if config['service_area'] else []
    f=(25 if hits['keywords'] and inquiry and area else 18 if hits['keywords'] and inquiry else 10 if hits['keywords'] else 0) if candidate else 0
    if at is None:at=dt.datetime.now(dt.timezone.utc)
    elif isinstance(at,str):at=dt.datetime.fromisoformat(at.replace('Z','+00:00'))
    if not isinstance(at,dt.datetime) or at.tzinfo is None:raise ValueError('评分时间必须带时区')
    fresh,missing_time=freshness_points(source.get('occurred_at'),at)
    missing=[missing_time] if missing_time else []
    behavior=(10 if source.get('source_type')=='主动咨询记录' else 5 if source.get('source_type')=='自有内容咨询' else 0) if candidate and inquiry else 0
    noise=30 if category in ('peer','excluded') else 20 if quoted or category=='social' else 0
    total=max(0,min(100,d+i+f+fresh+behavior-noise)) if candidate else 0
    grade=grade_for_score(total)
    # A score without direct commercial and service evidence remains a B candidate.
    if grade=='A' and (not commercial or not hits['keywords'] or quoted):grade='B'
    if not hits['keywords']:missing.append('service_match')
    if not area:missing.append('service_conditions')
    if not commercial:missing.append('commercial_intent')
    if source.get('source_type') not in ('公开内容人工记录','自有内容咨询','主动咨询记录','官方导出'):missing.append('source_type')
    return {'score':total,'grade':grade,'components':{'D':d,'I':i,'F':f,'T':fresh,'B':behavior,'N':noise},
      'evidence':text[:800],'summary':text[:120],'matched_terms':hits['keywords'],'excluded_terms':hits['exclude_words'],
      'confidence':'规则判断，尚未校准，待人工复核','analysis_mode':'本地版本化规则','negative':negative,
      'inquiry':candidate and inquiry,'contact_status':'UNKNOWN','intent_category':category,'intent_label':label,
      'signals':signals,'missing_fields':missing,'engine_version':ENGINE_VERSION}
