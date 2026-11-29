"""Validated file extraction, encrypted chunk indexing, and hybrid retrieval."""
from collections import Counter
import hashlib
import json
import math
import re
from .security import protect,unprotect,remote_json
from .store import now,uid
from .model_gateway import ModelGateway,fingerprint
from .file_parsing import extract_file


def tokenize(text):
    english=re.findall(r'[a-z0-9]+',text.lower())
    chinese=re.findall(r'[\u4e00-\u9fff]+',text)
    result=english[:]
    for sequence in chinese:
        result.extend(sequence)
        result.extend(sequence[i:i+2] for i in range(len(sequence)-1))
    return result


def local_vector(text):
    # Stable lexical vectors; intentionally not described as semantic model embeddings.
    counts=Counter(tokenize(text));vector={}
    for token,count in counts.items():
        index=str(int(hashlib.sha256(token.encode()).hexdigest()[:8],16)%2048)
        vector[index]=vector.get(index,0)+1+math.log(count)
    length=math.sqrt(sum(v*v for v in vector.values())) or 1
    return {key:round(value/length,6) for key,value in vector.items()}


def chunks(text,size=500,overlap=80):
    result=[];start=0
    while start<len(text):
        end=min(start+size,len(text))
        if end<len(text):
            boundary=max(text.rfind('\n',start+size//2,end),text.rfind('。',start+size//2,end))
            if boundary>start:end=boundary+1
        result.append({'text':text[start:end],'start':start,'end':end})
        if end==len(text):break
        start=max(start+1,end-overlap)
    return result


class KnowledgeEngine:
    def __init__(self,core):self.core=core;self.store=core.store

    def preview(self,user,data):
        account_id=data.get('account_id','')
        self.core.writable(user,'knowledge');self.core.check_account(user,account_id)
        result=extract_file(data.get('filename',''),data.get('base64',''))
        result['chunks']=len(chunks(result['text']))
        with self.store.lock:
            user=self.core.current_user(user['id'])
            self.core.writable(user,'knowledge');self.core.check_account(user,account_id)
            self.store.log(user,'knowledge.file_preview','',result['filename'],account_id=account_id)
        return result

    def history(self,user,record_id):
        record=self.core.get(user,record_id)
        if user['role']=='审计只读':raise PermissionError('审计角色不显示知识正文')
        if record['kind'] not in ('knowledge','fact','faq'):raise ValueError('请选择知识、标准事实或标准问答')
        with self.store.connect() as db:
            versions=[self.store._decode(r) for r in db.execute('SELECT * FROM record_versions WHERE id=? ORDER BY version DESC',(record_id,))]
        return versions or [record]

    def restore(self,user,record_id,version):
        self.core.owner(user);record=self.core.get(user,record_id)
        snapshot=next((r for r in self.history(user,record_id) if r['version']==int(version)),None)
        if not snapshot:raise ValueError('历史版本不存在')
        # Restored content is a new draft and must be reviewed, never implicitly republished.
        result=self.core.save(user,record['kind'],snapshot,record_id,record['version'])
        self.store.log(user,'knowledge.restored',record_id,f'from version {version}')
        return result

    def index(self,record):
        if record['kind']=='fact':
            title=record['sku']+' '+record['name']
            content=record['name']+'：'+record['value']+' '+record.get('currency','')+'。适用条件：'+record['conditions']
        elif record['kind']=='faq':title=record['question'];content=record['answer']
        else:title=record['title'];content=record['content']
        pieces=chunks(content)
        prepared=[]
        for n,piece in enumerate(pieces):
            piece.update(title=title,keywords=record.get('keywords',''),part=n+1,vector=local_vector(title+' '+piece['text']),
                         vector_type='lexical-hash-v1')
            prepared.append((uid(),record['id'],record['account_id'],record['version'],protect(json.dumps(piece,ensure_ascii=False))))
        with self.store.lock,self.store.connect() as db:
            current=self.store.get(record['id'],db)
            if current['version']!=record['version'] or current['status']!='已发布':return
            db.execute('DELETE FROM knowledge_chunks WHERE doc_id=?',(record['id'],))
            db.executemany('INSERT INTO knowledge_chunks VALUES (?,?,?,?,?)',prepared)

    def search(self,user,account_id,question,limit=5):
        if user['role']=='审计只读':raise PermissionError('审计角色只能读取知识版本元数据，不能检索业务正文')
        from .privacy import mask_text
        question=mask_text(question)
        account=self.core.check_account(user,account_id)
        if user['role']=='审计只读':raise PermissionError('审计角色不显示知识正文')
        valid={}
        for kind in ('knowledge','fact','faq'):
            for doc in self.core.list(user,kind):
                if doc['account_id']!=account_id or doc.get('status')!='已发布' or doc.get('valid_until','')<=now():continue
                if kind in ('knowledge','faq') and doc.get('business_line')!=account.get('business_line'):continue
                valid[doc['id']]=doc
        with self.store.connect() as db:
            indexed={r[0]:r[1] for r in db.execute('SELECT doc_id,max(doc_version) FROM knowledge_chunks WHERE account_id=? GROUP BY doc_id',(account_id,))}
        for doc in valid.values():
            if indexed.get(doc['id'])!=doc['version']:self.index(doc)
        with self.store.connect() as db:
            rows=db.execute('SELECT * FROM knowledge_chunks WHERE account_id=?',(account_id,)).fetchall()
        qterms=Counter(tokenize(question));qvec=local_vector(question)
        semantic_config=self.store.setting('embedding');semantic_stamp=fingerprint(semantic_config)
        query_vector=None;degraded=''
        if question.strip() and semantic_config.get('enabled') and any(json.loads(unprotect(r['payload'])).get('semantic_stamp')==semantic_stamp for r in rows if r['doc_id'] in valid):
            try:query_vector=ModelGateway(self.store).embed(account_id,[question[:4000]])[0]
            except Exception:degraded='语义服务失败，已降级为本地检索'
        candidates=[]
        for row in rows:
            doc=valid.get(row['doc_id'])
            if not doc or doc['version']!=row['doc_version']:continue
            piece=json.loads(unprotect(row['payload']))
            counts=Counter(tokenize(piece['title']+' '+piece['text']))
            lexical=sum((counts[t]/(counts[t]+1.2)) for t in qterms if counts[t])
            cosine=sum(v*piece['vector'].get(k,0) for k,v in qvec.items())
            semantic=None
            if query_vector is not None and piece.get('semantic_stamp')==semantic_stamp and len(piece.get('semantic_vector',[]))==len(query_vector):
                semantic=sum(a*b for a,b in zip(query_vector,piece['semantic_vector']))
            threshold=float(semantic_config.get('min_similarity',0.65))
            if lexical<=0 and (semantic is None or semantic<threshold):continue
            rank=0.6*lexical/max(1,len(qterms))+0.4*cosine
            if semantic is not None:rank=0.35*lexical/max(1,len(qterms))+0.65*max(0,semantic)
            candidates.append(dict(id=doc['id'],chunk_id=row['id'],version=doc['version'],title=piece['title'],
                                   content=piece['text'],part=piece['part'],start=piece['start'],end=piece['end'],
                                   rank=round(rank,5),retrieval='关键词 + 语义模型向量' if semantic is not None else '关键词 + 本地词项向量',
                                   degraded=degraded,semantic_similarity=semantic))
        candidates.sort(key=lambda d:d['rank'],reverse=True)
        if self.store.setting('reranker').get('enabled') and candidates:
            try:candidates=ModelGateway(self.store).rerank(account_id,question,candidates[:20])
            except Exception:
                for item in candidates:item['degraded']='重排服务失败，保留原始检索排序'
        return candidates[:min(20,max(1,limit))]

    def build_semantic(self,user,account_id):
        self.core.owner(user);self.core.check_account(user,account_id)
        config=self.store.setting('embedding');stamp=fingerprint(config)
        if not config.get('enabled'):raise ValueError('请先启用语义向量服务，并确认知识可发送给该服务商')
        # Build the ordinary index and apply the same account/business/publishing filter as search.
        self.search(user,account_id,'')
        account=self.store.get(account_id)
        valid={}
        for kind in ('knowledge','fact','faq'):
            for doc in self.core.list(user,kind):
                if doc['account_id']==account_id and doc.get('status')=='已发布' and doc.get('valid_until','')>now() and (kind=='fact' or doc.get('business_line')==account.get('business_line')):
                    valid[doc['id']]=doc
        with self.store.connect() as db:rows=db.execute('SELECT * FROM knowledge_chunks WHERE account_id=?',(account_id,)).fetchall()
        pending=[]
        for row in rows:
            if row['doc_id'] not in valid or valid[row['doc_id']]['version']!=row['doc_version']:continue
            chunk=json.loads(unprotect(row['payload']))
            if chunk.get('semantic_stamp')!=stamp:pending.append((dict(row),chunk))
        processed=0
        for start in range(0,len(pending),16):
            batch=pending[start:start+16]
            vectors=ModelGateway(self.store).embed(account_id,[c['title']+'\n'+c['text'] for _,c in batch])
            with self.store.lock,self.store.connect() as db:
                for (row,chunk),vector in zip(batch,vectors):
                    doc=self.store.get(row['doc_id'],db)
                    if doc['version']!=row['doc_version'] or doc.get('status')!='已发布':continue
                    chunk.update(semantic_vector=vector,semantic_stamp=stamp)
                    db.execute('UPDATE knowledge_chunks SET payload=? WHERE id=? AND doc_version=?',
                               (protect(json.dumps(chunk,ensure_ascii=False)),row['id'],row['doc_version']))
                    processed+=1
        self.store.log(user,'knowledge.semantic_indexed',account_id,str(processed))
        return {'indexed':processed,'total_chunks':len(pending),'model':config.get('name')}
