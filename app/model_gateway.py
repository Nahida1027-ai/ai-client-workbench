"""Explicitly configured model requests; no provider keys or models are bundled."""
import datetime as dt
import hashlib
import json
import math
from .security import remote_json
from .store import now


def fingerprint(config):
    return hashlib.sha256(json.dumps({k:config.get(k) for k in ('url','name','revision')},sort_keys=True).encode()).hexdigest()


def normalized(vector):
    if not isinstance(vector,list) or not 2<=len(vector)<=4096:raise ValueError('向量维度需在2至4096之间')
    if any(isinstance(v,bool) or not isinstance(v,(float,int)) or not math.isfinite(v) for v in vector):
        raise ValueError('模型返回非法向量数值')
    length=math.sqrt(sum(v*v for v in vector))
    if not math.isfinite(length) or length<1e-12:raise ValueError('模型返回零向量或无效向量')
    return [round(v/length,8) for v in vector]


class ModelGateway:
    def __init__(self,store):self.store=store

    def _call(self,kind,account_id,body):
        cfg=self.store.setting(kind)
        if not cfg.get('enabled') or not cfg.get('url') or not cfg.get('name'):
            raise ValueError('请先配置并明确启用'+('语义向量服务' if kind=='embedding' else '重排服务'))
        with self.store.lock:
            budget=self.store.setting(kind+'_budget');day=now()[:10]
            used=int(budget.get('used',0)) if budget.get('day')==day else 0
            if used>=int(cfg.get('daily_limit',100)):raise ValueError('今日模型请求预算已用尽')
            self.store.setting(kind+'_budget',{'day':day,'used':used+1})
        try:
            result=remote_json(cfg['url'],dict(body,model=cfg['name']),{'Authorization':'Bearer '+self.store.secret(kind+'_key')})
            self.store.put('model_run',{'purpose':kind,'model':cfg['name'],'success':True,'usage':result.get('usage',{}),
                           'request_fingerprint':hashlib.sha256(json.dumps(body,ensure_ascii=False).encode()).hexdigest()},account_id)
            return result
        except Exception:
            self.store.put('model_run',{'purpose':kind,'model':cfg['name'],'success':False,'error':'服务调用失败'},account_id)
            raise

    def embed(self,account_id,texts):
        if not texts or len(texts)>16 or any(not isinstance(t,str) or not t or len(t)>4000 for t in texts):
            raise ValueError('向量请求需为1至16段文本，每段不超过4000字')
        result=self._call('embedding',account_id,{'input':texts,'encoding_format':'float'})
        data=result.get('data')
        if not isinstance(data,list) or len(data)!=len(texts):raise ValueError('向量服务返回条数不一致')
        try:
            indices=[item['index'] for item in data]
            if any(type(i) is not int for i in indices) or set(indices)!=set(range(len(texts))):raise ValueError('向量服务返回索引无效')
            vectors=[normalized(item['embedding']) for item in sorted(data,key=lambda x:x['index'])]
        except (KeyError,TypeError):raise ValueError('向量服务返回结构无效') from None
        if len({len(v) for v in vectors})!=1:raise ValueError('同一批次向量维度不一致')
        return vectors

    def rerank(self,account_id,question,candidates):
        if not candidates:return []
        result=self._call('reranker',account_id,{'query':question,'documents':[c['content'] for c in candidates],
                         'top_n':min(20,len(candidates)),'return_documents':False})
        results=result.get('results');seen=set();ranked=[]
        if not isinstance(results,list):raise ValueError('重排服务返回结构无效')
        for item in results:
            i=item.get('index');score=item.get('relevance_score')
            if not isinstance(i,int) or isinstance(i,bool) or not 0<=i<len(candidates) or i in seen:
                raise ValueError('重排服务返回索引无效')
            if isinstance(score,bool) or not isinstance(score,(float,int)) or not math.isfinite(score):
                raise ValueError('重排服务返回分数无效')
            seen.add(i);ranked.append(dict(candidates[i],rank=float(score),reranked=True))
        if not ranked:raise ValueError('重排服务没有返回结果')
        return sorted(ranked,key=lambda x:x['rank'],reverse=True)
