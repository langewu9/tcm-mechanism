"""Read-only, model-free six-category evidence retrieval benchmark; aggregate output only."""
import argparse
import hashlib
import itertools
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

from retrieval import connect


def checked_snapshot(path, checksum):
    snapshot = path.resolve(strict=True)
    companions = [Path(str(snapshot) + suffix) for suffix in ("-wal", "-shm", "-journal")]
    if (not snapshot.is_relative_to("/tmp") or not snapshot.is_file()
            or snapshot.stat().st_nlink != 1 or any(path.exists() for path in companions)):
        raise ValueError("Use a private, closed SQLite snapshot under /tmp")
    with snapshot.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != checksum:
            raise ValueError("Snapshot checksum does not match")
    return snapshot


def cross_category():
    from apps.case_rag.models import CaseCorpusDocument
    from apps.case_rag.services import active_release, assistant_case_page
    from apps.case_rag import visit_matching
    from apps.case_rag.visit_matching import verify
    from apps.core.services.research_assistant import build_evidence_snapshot, run_research_assistant

    cohorts={
     'pulmonary':('肺系','咳嗽 气喘 咳痰 气短 胸闷 喘息 鼻塞 咽痒 乏力'),
     'fibrosis_test':('肺纤维化','干咳 气短 咳嗽 胸闷 乏力 咳痰 气喘 心悸'),
     'stroke':('中风','眩晕 头痛 头晕 肢体麻木 言语不利 言语不清 肢体无力 乏力 失眠'),
     'stomach':('脾胃系','胃痛 胃脘痛 腹胀 嗳气 反酸 纳差 恶心 便秘 腹痛 食欲不振'),
     'pharyngitis':('咽炎','咽痛 咽干 咽痒 咳嗽 咽部异物感 咽部不适 声嘶 痰多 鼻塞'),
     'general':('综合医案','失眠 心悸 乏力 头晕 耳鸣 口干 胸闷 出汗 便秘 腰痛'),
    }
    visit_patterns={
     'canonical':'{d}医案，同一诊次同时出现“{a}”和“{b}”。',
     'particle':'{d}医案，同一诊次同时出现了“{a}”和“{b}”。',
     'polite':'请帮我查找{d}里既有“{a}”又有“{b}”的医案。',
     'with':'找{d}里“{a}”伴“{b}”的医案。',
     'list':'筛选{d}：同一次就诊有“{a}”、“{b}”。',
     'reverse':'{d}医案，“{a}”和“{b}”在同一诊次同时出现。',
     'two_comma':'{d}里，同诊次同时记录“{a}”及“{b}”，请列出原文依据。',
     'oral':'{d}里有没有一回看病既说“{a}”又说“{b}”的？',
    }
    sentence_patterns={
     'canonical_sent':'请核对{d}医案，哪一条原句中同时出现了“{a}”和“{b}”？',
     'same_line':'{d}医案，同一句原文里同时包含「{a}」与「{b}」。',
     'no_quotes':'{d}医案，同一句中同时提到{a}和{b}。',
     'intro_check':'帮我核对{d}医案，同一句原文里同时记录“{a}”与“{b}”。',
     'reverse_sent':'{d}医案，哪句原文把“{a}”和“{b}”写在一起？',
     'oral_sent':'在{d}医案里找一下，“{a}”跟“{b}”写在同一句里的原文。',
    }
    negative_patterns={
     'deny':'{d}医案，哪条原句中同时出现“{a}”但否认“{b}”？',
     'or':'{d}医案，同一诊次同时出现“{a}”或“{b}”。',
     'mixed':'{d}医案：初诊有“{a}”，复诊有“{b}”，给出同诊证据。',
     'relative':'{d}医案，家属有“{a}”且患者有“{b}”，给出同诊证据。',
     'extra_deny':'{d}医案，同一诊次同时出现“{a}”和“{b}”，请查看出处。仅限没用黄芪。',
     'extra_drug':'{d}医案，同一诊次同时出现“{a}”和“{b}”，请查看出处。排除处方中含黄芪的。',
     'hidden_drug':'{d}医案，同一诊次同时出现“{a}”和“{b}”，请查看出处。处方含黄芪。',
     'sentence_extra':'{d}医案，同一句原文同时出现“{a}”和“{b}”，请查看出处，处方含黄芪。',
     'conflict':'{d}和咽炎医案，同一诊次有“{a}”和“{b}”。',
     'soft_extra':'{d}医案，同一诊次有“{a}”和“{b}”，查看原文。只选用过陈皮的记录。',
     'fabricated':'{d}医案，同一句原文中同时包含“紫雾眩鸣”和“肢端晨纹”。',
    }
    med_patterns={
     'drug_both':'{d}医案，同一处方同时用了“{a}”和“{b}”。',
     'drug_same_visit':'{d}医案，同一诊次处方同时包含“{a}”和“{b}”。',
     'drug_plain':'找{d}医案，处方里用过“{a}”和“{b}”的记录。',
     'drug_sentence':'{d}医案，哪条处方原文中同时写了“{a}”和“{b}”？',
     'symptom_drug':'找{d}医案，同一诊次有“{s}”且用了“{a}”。',
    }
    med_vocab='黄芪 甘草 陈皮 茯苓 白术 麦冬 党参 半夏 柴胡 桔梗 白芍 丹参 当归 生地黄'.split()
    STAGE=re.compile(r'(?:初|复|首|末|第?[一二三四五六七八九十\d]+(?:次就)?)诊(?!断|疗|次)')
    BROAD_FLAG=re.compile(r'未见|没有|否认|不伴|无(?!力)|未出现|尚无|存疑|疑似|可能|家属|母亲|父亲|家族|前诊|上一诊|前次|既往|过去|曾经|均不|排除|异议|转诊|另诊|随后|先后|一周后|次日|主治|常见|可见')
    # Independent, deliberately high-precision reference: labeled original current-symptom fields,
    # and a literal phrase in a single positive sentence. No reuse of project verifier or database keyword scores.
    KEY=re.compile(r'(?:[^\n：:｜|]{1,20}[｜|]\s*)?(?:主诉(?:症状)?|刻下症|主要症状体征|现病史|症状|本诊记录|中医信息采集-主诉|中医信息采集-刻下症)\s*[：:]')
    DRUG_KEY=re.compile(r'(?:处方与药物原文|中药处方内容|方药|处方|处方组成|药物组成|方剂组成|中药处方)\s*[：:]')
    def units(raw,key):
        for line in raw.splitlines():
            m=key.match(line.strip())
            if m:
                yield from (x.strip() for x in re.split(r'[。；！？!?;]',line.strip()[m.end():]) if x.strip())
    SYM_FIELDS={'主诉','主诉症状','刻下症','主要症状体征','现病史','症状','本诊记录','中医信息采集-主诉','中医信息采集-刻下症','病程及现病史'}
    MED_FIELDS={'处方与药物原文','中药处方内容','方药','处方','处方组成','药物组成','方剂组成','中药处方','具体药物'}
    ALL_HEAD=re.compile(r'【[^】\n]{1,24}】|(?<=[\n｜|])[^\n：:。！？]{1,24}[：:]')
    def labelled_units(raw, names):
        raw='\n'+raw
        marks=list(ALL_HEAD.finditer(raw))
        for i,m in enumerate(marks):
            label=m[0].strip(' 【】：:')
            if label not in names: continue
            part=raw[m.end():marks[i+1].start() if i+1<len(marks) else len(raw)]
            yield from (v.strip() for v in re.split(r'[。；！？!?;\n]',part) if v.strip())

    def source_oracle(all_rows,vocab,key=KEY,structured=False):
        pairs=defaultdict(set)
        fields=SYM_FIELDS if key is KEY else MED_FIELDS
        for pk,raw,values in all_rows:
            if (not structured and not raw) or len(STAGE.findall(raw))>1:
                continue
            if structured:
                spans=(span.strip() for field in fields for span in re.split(r'[。；！？!?;\n]',str((values or {}).get(field) or "")) if span.strip())
            else:
                spans=itertools.chain(units(raw,key),labelled_units(raw,fields))
            for q in spans:
                if BROAD_FLAG.search(q):
                    continue
                words=[w for w in vocab if w in q]
                for a,b in itertools.combinations(words,2):
                    if a not in b and b not in a:
                        pairs[a,b].add(pk)
        return pairs
    def get_pairs(data,limit):
        good=[(pair,ids) for pair,ids in data.items() if len(ids)>=2]
        picked=[]
        used=Counter()
        while good and len(picked)<limit:
            pair,ids=min(good,key=lambda p:(sum(used[w] for w in p[0]),-len(p[1]),p[0]))
            good.remove((pair,ids))
            picked.append((pair,ids))
            used.update(pair)
        return picked
    def mode_info(pol, terms=None, sentence=False, cat=None):
        return (pol.get('mode')=='same_visit' and bool(pol.get('sameSentence'))==sentence
                and pol.get('requiredTerms')==list(terms)
                and (cat is None or pol.get('categories')==[cat]))
    release=active_release()
    allrows=defaultdict(list)
    for pk,c,t,s in CaseCorpusDocument.objects.using('case_rag').filter(release=release).values_list('pk','category','original_text','structured_data').iterator():
        allrows[c].append((pk,t,s))
    raws={pk:raw for rows in allrows.values() for pk,raw,_ in rows}

    def find(q,cat):
        e,_=build_evidence_snapshot([],q,category=cat,rewrite_query=False,use_vector=False)
        c=e['caseCorpus']
        return c,e

    def collect(q,cat,e,c):
        params={'question':q,'caseCategory':cat,'useModel':False,'evidenceSnapshot':e}
        first=list(e['cases'])
        count=c['browsableCount']
        rows=list(first)
        for page in (2,3):
            if count>len(rows):
                rows.extend(assistant_case_page(params,page)['results'])
        assert len(rows)==min(12,count) and len({x['id'] for x in rows})==len(rows)
        assert assistant_case_page(params,1)['results']==first
        return rows,params

    synthetic=[
     ('split_sentences','主诉：干咳。气短。',{'诊次':'一诊'},True,False),
     ('split_fields','主诉：干咳。\n主要症状体征：气短。',None,True,False),
     ('same','主诉：干咳，气短。',None,True,True),
     ('denied','主诉：干咳，否认气短。',None,False,False),
     ('uncertain','主诉：干咳，疑似气短。',None,False,False),
     ('relative','主诉：家属干咳，患者气短。',None,False,False),
     ('different_visits','初诊：干咳。\n复诊：气短。',None,False,False),
     ('historical','主诉：既往干咳，现气短。',None,False,False),
     ('different_days','主诉：现干咳，两天后气短。',None,False,False),
     ('generic_education','主诉：本病常见干咳与气短。',None,False,False),
     ('question_boundary','主诉：干咳？气短。',None,False,False),
     ('irrelevant_denial','主诉：干咳、气短，否认发热。',None,True,True),
     ('negation_comma','主诉：未诉干咳、气短。',None,False,False),
     ('uncertain_prefix','主诉：考虑干咳伴气短。',None,False,False),
     ('different_record','主诉：干咳，病例二气短。',None,False,False),
     ('formula_context','处方：干咳、气短。',None,False,False),
     ('structured_only','',{'主诉':'干咳，气短'},True,False),
     ('different_person_comma','主诉：气短，母亲干咳。',None,False,False),
     ('patient_temporal','主诉：两天前干咳，今日气短。',None,False,False),
     ('denial_wide','主诉：不诉干咳，气短。',None,False,False),
     ('same_with_stage','主诉：干咳气短。',{'诊次':'二诊'},True,True),
     ('conflicting_stage','初诊：干咳气短。',{'诊次':'二诊'},False,False),
     ('diagnosis_not_symptom','诊断：干咳气短。',None,False,False),
     ('same_no_field','患者自诉干咳气短。',None,True,True),
     ('past_other','主诉：病友干咳，自己气短。',None,False,False),
     ('new_visit_variation','主诉：上回干咳，这次气短。',None,False,False),
    ]
    report={'case_counts':{k:len(v) for k,v in allrows.items()},'select':{},'positive':{},'edge_questions':{},'drug':{},'synthetic':{}}
    for key,raw,fields,ev,es in synthetic:
        pair=['干咳','气短']
        guard = getattr(visit_matching, "SOURCE_GUARD", 0)
        opts = {"source_guard": guard} if guard else {}
        report['synthetic'][key]=[bool(verify(raw,fields,pair,**opts)),
                                  bool(verify(raw,fields,pair,same_sentence=True,**opts)),ev,es]
    for cat,(label,terms) in cohorts.items():
        original_gold=source_oracle(allrows[cat],terms.split())
        pairs=get_pairs(original_gold,3)
        fallback=get_pairs(source_oracle(allrows[cat],terms.split(),structured=True),6)
        for p,ids in fallback:
            if len(pairs)>=3: break
            if p not in {item[0] for item in pairs}: pairs.append((p,ids))
        drug_original=source_oracle(allrows[cat],med_vocab,DRUG_KEY)
        drugs=get_pairs(drug_original,2)
        fallback=get_pairs(source_oracle(allrows[cat],med_vocab,DRUG_KEY,structured=True),5)
        for p,ids in fallback:
            if len(drugs)>=2: break
            if p not in {item[0] for item in drugs}: drugs.append((p,ids))
        report['select'][cat]={'pairs':[(list(p),len(ids),bool(p in original_gold)) for p,ids in pairs],
                               'drug_pairs':[(list(p),len(ids),bool(p in drug_original)) for p,ids in drugs],
                               'has_original_rows':sum(bool(t.strip()) for _,t,_ in allrows[cat])}
        for (a,b),gold in pairs:
            for sentence,patterns in ((False,visit_patterns),(True,sentence_patterns)):
                for code,fmt in patterns.items():
                    q=fmt.format(d=label,a=a,b=b)
                    c,e=find(q,cat)
                    pol=c['matchPolicy']
                    stat=report['positive'].setdefault(cat,{}).setdefault(code,Counter())
                    stat['tested']+=1
                    stat['original_reference']+=(a,b) in original_gold
                    good=mode_info(pol,[a,b],sentence,cat)
                    stat['route']+=good
                    stat['mode_'+pol['mode']]+=1
                    if not good:
                        continue
                    rows,params=collect(q,cat,e,c)
                    stat['rows']+=len(rows)
                    stat['hit4']+=any(row['id'] in gold for row in rows[:4])
                    stat['hit10']+=any(row['id'] in gold for row in rows[:10])
                    stat['scope_errors']+=sum(row['category']!=cat for row in rows)
                    for row in rows:
                        proof=row['matchEvidence']
                        if len(proof)!=2 or any(p['quote'] not in raws[row['id']] and (sentence or not p.get('sourceField')) for p in proof) or (sentence and
                          (len({p['quote'] for p in proof})!=1 or any(a not in p['quote'] or b not in p['quote'] for p in proof))):
                            stat['proof_errors']+=1
                    if sentence:
                        with_model={**params,'useModel':True}
                        result=run_research_assistant(SimpleNamespace(input_parameters=with_model))
                        stat['answer']+=bool(result['answer'])
                        stat['model_calls']+=result['model'] is not None
                        if result['answer']:
                            refs=[row for row in e['cases'] if row['refId'] in result['citations']]
                            stat['answer_errors']+=len(refs)!=1 or (a not in result['answer'] or b not in result['answer']
                                or result['answer'] not in raws[refs[0]['id']])
        if pairs:
            a,b=pairs[0][0]
            for code,fmt in negative_patterns.items():
                if code=='conflict' and cat=='pharyngitis': continue
                q=fmt.format(d=label,a=a,b=b)
                c,e=find(q,cat)
                pol=c['matchPolicy']
                stat=report['edge_questions'].setdefault(code,Counter())
                stat['tested']+=1
                stat['mode_'+pol['mode']]+=1
                stat['with_results']+=bool(e['cases'])
                if pol['mode']=='same_visit':
                    stat['strict_claim_with_results']+=bool(e['cases'])
                if code=='fabricated' and e['cases']:
                    stat['error']+=1
        for (a,b),gold in drugs:
            for code,fmt in med_patterns.items():
                q=fmt.format(d=label,a=a,b=b,s=terms.split()[0])
                c,e=find(q,cat)
                pol=c['matchPolicy']
                stat=report['drug'].setdefault(cat,{}).setdefault(code,Counter())
                stat['tested']+=1
                stat['mode_'+pol['mode']]+=1
                stat['any']+=bool(e['cases'])
                if code!='symptom_drug':
                    stat['gold4']+=any(row['id'] in gold for row in e['cases'])
                stat['strict_with_results']+=bool(e['cases']) and pol['mode']=='same_visit'
    return report


def heldout():
    from apps.case_rag.models import CaseCorpusDocument
    from apps.case_rag.services import active_release
    from apps.core.services.research_assistant import build_evidence_snapshot,run_research_assistant
    sets={
    'pulmonary':('肺系','胸闷','咳嗽'),
    'fibrosis_test':('肺间质纤维化','干咳','胸闷'),
    'stroke':('脑卒中','头痛','乏力'),
    'stomach':('脾胃系','反酸','腹胀'),
    'pharyngitis':('咽炎','咽干','声嘶'),
    'general':('综合医案','耳鸣','头晕'),
    }
    variants={
     'standard_visit':(False,'{d}里同诊次出现“{a}”及“{b}”。'),
     'neutral_suffix':(False,'请查{d}同一诊次有“{a}”和“{b}”，只看原文依据。'),
     'sentence':(True,'请找{d}病例，同一句原文内记录“{a}”和“{b}”。'),
     'sentence_reverse':(True,'帮我找出{d}病例，哪句原文把“{a}”跟“{b}”写在一起？'),
     'medical_term_conj':(False,'{d}医案，同一次门诊“{a}”且“{b}”的有哪些？'),
     'polite_oral':(False,'可否帮我找些{d}例子，同一次看病既提到“{a}”，又提到“{b}”？'),
     'place_first':(True,'能找出{d}原案里同一句写有“{a}”和“{b}”的吗？'),
     'unquoted_followup':(False,'麻烦找{d}患者，同一次就诊{a}且{b}的例子。'),
    }
    negative={
     'not_used_suffix':'{d}医案，同一次就诊“{a}”和“{b}”。只选以前没用过麦冬的。',
     'must_drug':'{d}医案，同一次就诊“{a}”和“{b}”，以用过白术为前提。',
     'source_appended':'{d}医案，同一次就诊“{a}”和“{b}”，找用过陈皮的原文。',
     'others':'{d}医案，陪诊者“{a}”，患者“{b}”，找同诊证据。',
     'or_tail':'{d}医案，同一次门诊“{a}”和“{b}”，否则单独有心悸也行。',
     'med_same':'{d}医案，同一张处方同时有“桔梗”和“麦冬”。',
     'cross_visit':'{d}医案，一诊“{a}”和三诊“{b}”，找同诊证据。',
     'no_case':'{d}医案，同一句原文里同时包含“虚构雾闪”和“紫纹浮鸣”。',
    }
    before=CaseCorpusDocument.objects.using('case_rag').filter(release=active_release())
    raws=dict(before.values_list('id','original_text'))
    report={'positive':{},'edge':{},'automatic_scope':Counter(),'categories':{}}
    def get(q):
     e,_=build_evidence_snapshot([],q,category='',use_vector=False,rewrite_query=False)
     return e,e['caseCorpus']['matchPolicy']
    for cat,(d,a,b) in sets.items():
     t=report['categories'].setdefault(cat,Counter())
     for k,(same_sentence,f) in variants.items():
        e,p=get(f.format(d=d,a=a,b=b))
        n=report['positive'].setdefault(k,Counter())
        n['tested']+=1
        accepted=p['mode']=='same_visit' and p.get('requiredTerms')==[a,b] and bool(p.get('sameSentence'))==same_sentence
        n['route']+=accepted
        if not accepted: continue
        report['automatic_scope']['tested']+=1
        scope={'pulmonary','fibrosis_test'} if cat=='pulmonary' else {cat}
        report['automatic_scope']['correct']+=set(p['categories'])==scope
        n['unexpected_categories']+=sum(row['category'] not in scope for row in e['cases'])
        t['route']+=1
        t['with_first_page']+=bool(e['cases'])
        if same_sentence:
            r=run_research_assistant(SimpleNamespace(input_parameters={'question':f.format(d=d,a=a,b=b),'useModel':True,'evidenceSnapshot':e}))
            if r['answer']:
                linked=[row for row in e['cases'] if row['refId'] in r['citations']]
                assert r['model'] is None and len(linked)==1 and r['answer'] in raws[linked[0]['id']] and a in r['answer'] and b in r['answer']
                n['verified_answer']+=1
     for k,f in negative.items():
        e,p=get(f.format(d=d,a=a,b=b))
        n=report['edge'].setdefault(k,Counter())
        n['tested']+=1;n['strict_with_rows']+=p['mode']=='same_visit' and bool(e['cases'])
        n['bad_route']+=p['mode']=='same_visit' and k!='no_case'
        n['mode_'+p['mode']]+=1
    return report


def symptom_wording():
    from apps.core.services.research_assistant import build_evidence_snapshot
    # The oracle here is only the current strict canonical query, not clinical equivalence.
    # Plain-language variants are hand-authored; alternatives can have a narrower meaning.
    probes=[
     ('pulmonary','肺系','咳嗽','咳个不停','咳痰','咳出来痰'),
     ('pulmonary','肺系','气短','喘不过气','胸闷','胸口发闷'),
     ('fibrosis_test','肺纤维化','气短','喘不上气','乏力','身上没劲'),
     ('fibrosis_test','肺纤维化','干咳','干巴巴地咳','胸闷','胸口发闷'),
     ('stroke','脑卒中','头晕','头有点晕','肢体麻木','胳膊发麻'),
     ('stroke','脑卒中','眩晕','天旋地转','言语不清','说话含含混混'),
     ('stomach','脾胃系','反酸','酸水往上返','腹胀','肚子胀'),
     ('stomach','脾胃系','纳差','吃不下饭','胃痛','胃疼'),
     ('pharyngitis','咽炎','咽干','嗓子干','咽痒','嗓子痒'),
     ('pharyngitis','咽炎','咽痛','嗓子疼','咽部异物感','喉咙里像卡着东西'),
     ('general','综合医案','心悸','心慌','失眠','夜里睡不着'),
     ('general','综合医案','乏力','没有力气','口干','嘴里发干'),
    ]
    status=Counter()
    for category,scope,a,ap,b,bp in probes:
        case_sets=[]
        for x,y in ((a,b),(ap,b),(a,bp),(ap,bp)):
            q=f"{scope}医案，同一诊次同时出现“{x}”和“{y}”。"
            e,_=build_evidence_snapshot([],q,category=category,rewrite_query=False,use_vector=False)
            case_sets.append({row['id'] for row in e['cases']})
        exact=case_sets[0]
        status['pairs']+=1
        if exact:
            status['canonical_nonempty']+=1
            status['variants_for_nonempty']+=3
            status['variants_nonempty']+=sum(bool(s) for s in case_sets[1:])
            status['variants_overlap']+=sum(bool(exact & s) for s in case_sets[1:])
        status['variants_total']+=3
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--mode", choices=("cross", "heldout", "wording"), default="cross")
    args = parser.parse_args()
    connect(checked_snapshot(args.snapshot, args.sha256))
    run = {"cross": cross_category, "heldout": heldout, "wording": symptom_wording}[args.mode]
    print(json.dumps(run(), ensure_ascii=False, indent=2))
