// Regression for browser findings: confirmations, safe field errors and task rereads.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),load=Module.createRequire(path.join(root,'package.json')),ts=load('typescript');
const compile=filename=>ts.transpileModule(fs.readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}}).outputText;
require.extensions['.ts']=(module,filename)=>module._compile(compile(filename),filename);
const {ApiError}=load('./src/api/client.ts');
const {datasetUploadErrorMessage}=load('./src/utils/validation-errors.ts');
const {decorateReferenceExcerpt}=load('./src/components/caseEvidenceHighlights.ts');
const words=(text,fields={},quote='')=>{
  const result=decorateReferenceExcerpt(text,fields,{showColors:true,quote});
  assert.equal(result.segments.map(s=>s.text).join(''),text,'Never rewrite the source, including CRLF or spaces');
  return result.segments.filter(s=>s.category).map(s=>[s.text,s.category.label]);
};
const labeledFields={
  西医病名:'肺纤维化',主诉:'反复干咳3周，活动后气短，否认胸痛、发热。',证型:'气阴两虚证',
  治法治则:'益气养阴',方剂名称:'麦门冬汤加减','方药（含剂量）':'麦冬 6 g、炙甘草 3 克，停用黄芪',
  既往史:'肺纤维化',药物:'截断值…',症状:'不同的词',
};
const labeledText=Object.entries(labeledFields).map(([k,v])=>k+'：'+v).join('\r\n');
assert.deepEqual(words(labeledText,labeledFields),[
  ['肺纤维化','病名'],['干咳','症状'],['气短','症状'],['气阴两虚证','证型'],
  ['益气养阴','治法'],['麦门冬汤','方剂'],['麦冬','药物'],['炙甘草','药物'],
],'Six exact categories; no durations, negated list, history, amounts or surrounding prose');
const decorated=decorateReferenceExcerpt(labeledText,labeledFields,{showColors:true,quote:'干咳3周，活动后气短'});
assert.deepEqual(decorated.legend.map(x=>x.label),['病名','症状','证型','治法','方剂','药物']);
assert.equal(decorated.segments.filter(s=>s.quoted).map(s=>s.text).join(''),'干咳3周，活动后气短');
assert.equal(decorateReferenceExcerpt(labeledText,labeledFields).legend.length,0,'Off by default');
assert.deepEqual(words('主诉：否认发热、胸痛，但活动后气短，干咳待查，疑似咽炎。'),[['气短','症状']]);
assert.deepEqual(words('患者干咳伴气短，否认发热。胸痛？\n未服黄芪、麦冬，但仍用炙甘草 3g。'),[['干咳','症状'],['气短','症状'],['炙甘草','药物']]);
assert.deepEqual(words('现病史：家属有咳嗽，仍有气短。父亲有中风。陪诊人诉干咳。'),[]);
assert.deepEqual(words('现病史：母亲有中风，患者仍有干咳。'),[['干咳','症状']]);
assert.deepEqual(words('否认咳嗽，咳痰，胸痛。疑似气阴两虚证，肺气虚证。'),[]);
assert.deepEqual(words('否认胸痛，仍有干咳。否认咳嗽,咳痰。气短。胸痛？咽干。'),[['干咳','症状'],['气短','症状'],['咽干','症状']]);
assert.deepEqual(words('主诉：干咳（－）。气短(-)。咳嗽（−）。'),[]);
for (const label of ['药物','具体药物','药物标签','中药处方内容']) {
  for (const instruction of ['每日一剂','水煎服','饭后服用','暂缺']) {
    assert.deepEqual(words(label+'：'+instruction+'。',{[label]:instruction}),[],'Directions are not drug names');
  }
}
assert.deepEqual(words('处方与药物原文：麦门冬汤加减，含炙甘草6克、黄芪10g。'),[['麦门冬汤','方剂'],['炙甘草','药物'],['黄芪','药物']]);
assert.deepEqual(words('中药处方内容：按原方，留意反应。',{中药处方内容:'按原方，留意反应。'}),[]);
assert.deepEqual(words('姓名：黄芪\n来源医生：麦冬\n模型回答：肺痿\n现病史：其他文字',{},'干咳'),[]);
assert.deepEqual(words('疾病分型：肺纤维化\n疾病（中医）：肺痿\n第一中医诊断：肺痿\n主要症状体征：反复干咳\n辨证：肺气虚证'),[
  ['肺纤维化','病名'],['肺痿','病名'],['肺痿','病名'],['干咳','症状'],['肺气虚证','证型'],
]);
assert.deepEqual(words('方用合成清汤，予合成药 6 g。',{方剂名称:'合成清汤',具体药物:'合成药 6 g'}),[['合成清汤','方剂'],['合成药','药物']]);
assert.deepEqual(words('主诉：干咳。',{主诉:'无干咳。'}),[],'A contradictory saved field is not confirmation');
assert.deepEqual(words('干咳',{病名:'干咳',症状:'干咳'}),[],'Conflicting classes abstain');
assert.deepEqual(words('主诉：干咳…\n药物：复方甘草片\n症状：气短',{症状:99}),[],'Clipped, embedded or malformed fields abstain');
assert.deepEqual(words('主诉：气短；姓名：麦冬；辨证：肺气虚证；治法：补益肺气'),[['气短','症状'],['肺气虚证','证型'],['补益肺气','治法']]);
for (const fields of [{症状:'合成词',药物:'合成词'},{药物:'合成词',症状:'合成词'}]) {
  assert.deepEqual(words('合成词',fields),[],'Field order never decides an ambiguous class');
}
const quoted=(text,quote)=>decorateReferenceExcerpt(text,{}, {quote}).segments.filter(s=>s.quoted);
assert.equal(quoted('否认胸痛。\n  胸痛。  ','胸痛。')[0].start,'否认胸痛。\n  '.length,'Prefer the unique complete line');
assert.equal(quoted('胸痛。\n胸痛。','胸痛。').length,0,'Multiple complete lines are ambiguous');
assert.equal(quoted('前文胸痛。后文胸痛。','胸痛。').length,0,'Multiple substrings are ambiguous');
assert.equal(quoted('前文胸痛。后文','胸痛。')[0].text,'胸痛。','A unique exact substring is preserved');

const failure=(details,status=400,code='VALIDATION_ERROR')=>new ApiError('提交的数据无效',code,details,'synthetic-request',status);
assert.equal(datasetUploadErrorMessage(failure({file:['XLSX 文件结构无效或已损坏。']})),'文件：XLSX 文件结构无效或已损坏。');
assert.equal(datasetUploadErrorMessage(failure({traceback:'PRIVATE_TRACE',file:{unexpected:'PRIVATE_FILE'}})),'提交的数据无效');
assert.equal(datasetUploadErrorMessage(failure({file:['PRIVATE_INTERNAL_EXCEPTION']},500,'INTERNAL_ERROR')),'提交的数据无效');
assert.equal(datasetUploadErrorMessage(failure({file:['PRIVATE_AUTH_EXCEPTION']},403,'PERMISSION_DENIED')),'提交的数据无效');
assert.equal(datasetUploadErrorMessage(failure({file:['重复','重复']})),'文件：重复');
assert.ok(datasetUploadErrorMessage(failure({file:Array(20).fill('长'.repeat(2000))})).length<=900);

const jsx=(type,props)=>({type,props});
function harness(relative,imports={}){
  const hooks=[];let cursor=0,effects=[],dirty=false,value,writes=0;
  const react={
    useState(initial){const i=cursor++;hooks[i]??={value:typeof initial==='function'?initial():initial};return [hooks[i].value,next=>{writes++;const current=typeof next==='function'?next(hooks[i].value):next;if(!Object.is(current,hooks[i].value)){hooks[i].value=current;dirty=true;}}];},
    useRef(initial){const i=cursor++;hooks[i]??={value:{current:initial}};return hooks[i].value;},
    useEffect(callback,deps){const i=cursor++,old=hooks[i];if(!old||deps.some((item,index)=>!Object.is(item,old.deps[index]))){hooks[i]={deps};effects.push(()=>{old?.cleanup?.();hooks[i].cleanup=callback();});}},
    useCallback(fn){return fn;},useId(){return 'test-confirmation';},
  };
  const filename=path.join(root,relative),subject=new Module(filename);
  subject.require=name=>name==='react'?react:name==='react/jsx-runtime'?{jsx,jsxs:jsx}:name in imports?imports[name]:(()=>{throw new Error('Unexpected import '+name);})();
  subject._compile(compile(filename),filename);
  let renderFunction;
  function render(name,props,beforeEffects){
    if(name)renderFunction=subject.exports[name];
    let guard=0;
    do{
      assert.ok(guard++<20,'render loop');dirty=false;cursor=0;effects=[];value=renderFunction(props);
      if(beforeEffects){beforeEffects();beforeEffects=undefined;}
      effects.forEach(run=>run());
    }while(dirty);
    return value;
  }
  return {render,get value(){return value;},get writes(){return writes;},cleanup(){hooks.forEach(hook=>hook?.cleanup?.());}};
}
const nodes=value=>!value||typeof value!=='object'?[]:Array.isArray(value)?value.flatMap(nodes):[value,...nodes(value.props?.children)];
const text=value=>typeof value==='string'||typeof value==='number'?String(value):Array.isArray(value)?value.map(text).join(''):value?.props?text(value.props.children):'';
const find=(h,predicate)=>{const result=nodes(h.value).find(predicate);assert.ok(result,'Expected rendered control');return result;};
const button=(h,label)=>find(h,node=>node.type==='button'&&text(node)===label);
const deferred=(name,calls)=>(...args)=>new Promise((resolve,reject)=>calls.push({name,args,resolve,reject}));
const flush=async(h,beforeEffects)=>{for(let i=0;i<10;i++)await Promise.resolve();h.render(undefined,undefined,beforeEffects);};

(async()=>{
  const confirm=harness('src/components/ConfirmationDialog.tsx');
  confirm.render('useConfirmation');
  let pending=confirm.value.confirm({title:'归档合成资料',description:'不会删除原件',confirmLabel:'确认归档'});
  confirm.render();
  assert.equal(await confirm.value.confirm({title:'重复请求'}),false,'A second prompt cannot replace pending intent');
  assert.equal(confirm.value.confirmation.props.prompt.title,'归档合成资料');
  confirm.value.confirmation.props.onDecision(false);assert.equal(await pending,false);confirm.render();assert.equal(confirm.value.confirmation,null);
  pending=confirm.value.confirm({title:'恢复',description:'保留所有者',confirmLabel:'确认恢复'});confirm.render();
  confirm.value.confirmation.props.onDecision(true);assert.equal(await pending,true);
  pending=confirm.value.confirm({title:'未提交',description:'取消导航',confirmLabel:'确认'});confirm.cleanup();
  assert.equal(await pending,false,'Navigating away cancels pending confirmation');

  const calls=[],timers=new Map();let timerId=0;
  global.window={setTimeout(fn){timers.set(++timerId,fn);return timerId;},clearTimeout(id){timers.delete(id);}};
  const assistant=(capabilities={},location={state:null})=>harness('src/pages/ResearchAssistantPage.tsx',{
    'react-router-dom':{Link:'Link',useLocation:()=>({...location}),useNavigate:()=>(...args)=>calls.push({name:'replaceEntry',args})},
    'lucide-react':new Proxy({}, {get:(_,key)=>key}),
    '../api/client':{ApiError},
    '../api/assistant':{createResearchAssistantTask:deferred('create',calls),getAssistantCasePage:deferred('casePage',calls)},
    '../api/datasets':{getAnalysisTask:deferred('poll',calls)},
    '../api/task-restoration':{restoreLatestAssistantTask:deferred('restore',calls)},
    '../api/catalog':{searchCatalogEntities:deferred('search',calls)},
    '../api/caseCorpus':{getCaseCorpusSummary:()=>Promise.resolve({available:true,recordCount:2,modelConfiguration:{configured:true,name:"ZhongJing-3-1.5B-V2"},categories:[{key:"fibrosis_test",label:"肺纤维化",count:2}],...capabilities})},
    '../components/CaseCorpusEvidence':{CaseCorpusEvidenceDetail:'CaseCorpusEvidenceDetail'},
  });
  const task=(id,status='succeeded',answer='保存的回答')=>({id,task_type:'research_assistant',status,input_parameters:{question:'保存的问题',modelConsentRecorded:true},result:{answer,evidence:{entities:[],relations:[]}}});
  const called=name=>calls.filter(call=>call.name===name);
  const runTimer=()=>{const [id,fn]=timers.entries().next().value;timers.delete(id);fn();};
  let h=assistant();h.render('ResearchAssistantPage');called('restore')[0].resolve(task(40));await flush(h);
  assert.ok(text(h.value).includes('保存的回答'));
  assert.equal(find(h,node=>node.type==='input'&&node.props.type==='checkbox').props.checked,false,'Historical consent is never restored');
  assert.equal(called('create').length,0,'Restoring results is read-only');
  find(h,node=>node.type==='input'&&node.props.placeholder?.startsWith('例如：黄芪')).props.onChange({target:{value:'合成证据'}});h.render();
  find(h,node=>node.type==='form'&&nodes(node).some(child=>child.type==='button'&&text(child)==='搜索本地目录')).props.onSubmit({preventDefault(){}});h.render();
  called('search')[0].resolve({results:[{id:1,label:'合成证据',entity_type:'herb',stable_id:'synthetic:1',source_slug:'fixture',source_version:'v1'}]});await flush(h);
  find(h,node=>node.type==='button'&&node.props.className==='knowledge-entity-option').props.onClick();h.render();
  const questionForm=()=>find(h,node=>node.type==='form'&&nodes(node).some(child=>child.props?.id==='assistant-question'));
  const event={preventDefault(){}};
  assert.ok(text(h.value).includes("本次使用仲景 1.5B"));
  const consent=()=>find(h,node=>node.type==='input'&&node.props.name==='useModel');
  const rewrite=()=>find(h,node=>node.type==='input'&&node.props.name==='rewriteQuery');
  const vector=()=>find(h,node=>node.type==='input'&&node.props.name==='useVector');
  consent().props.onChange({target:{checked:true}});h.render();
  button(h,"填入肺纤维化示例").props.onClick();h.render();
  assert.ok(find(h,node=>node.props?.id==='assistant-question').props.value.includes("气短"));
  assert.equal(consent().props.checked,false,'Prefilling an example must reset model consent');
  assert.equal(called('create').length,0,'Example must not submit');
  const scope=find(h,node=>node.type==='select'&&nodes(node).some(row=>row.props?.value==='fibrosis_test'));
  assert.equal(scope.props.value,'fibrosis_test');
  assert.ok(text(scope).includes('肺纤维化'));
  scope.props.onChange({target:{value:'fibrosis_test'}});h.render();
  const submit=questionForm().props.onSubmit;submit(event);submit(event);h.render();
  assert.equal(called('create').length,1,'Duplicate submit cannot create another task');
  assert.equal(called('create')[0].args[0].useModel,false);
  assert.equal(called('create')[0].args[0].rewriteQuery,undefined,'Older servers receive no new parameter');
  assert.ok(!text(h.value).includes('用本机仲景理解口语问题'));
  assert.ok(!text(h.value).includes('试用向量补检'));
  assert.equal(called('create')[0].args[0].useVector,undefined,'Older servers receive no vector option');
  assert.equal(called('create')[0].args[0].confirmModelSharing,false);
  assert.equal(called('create')[0].args[0].caseCategory,'fibrosis_test');
  called('create')[0].resolve(task(41,'queued'));await flush(h);runTimer();
  called('poll')[0].reject(new ApiError('连接中断','NETWORK_ERROR',null,null,0));await flush(h);
  assert.ok(text(h.value).includes('任务未重新提交'));
  button(h,'重新读取任务').props.onClick();h.render();runTimer();
  assert.equal(called('create').length,1,'Retry rereads the original task, never resubmits or calls a model');
  called('poll')[1].resolve(task(41,'succeeded','重读后完成'));await flush(h);assert.ok(text(h.value).includes('重读后完成'));

  questionForm().props.onSubmit(event);h.render();called('create')[1].resolve(task(42,'queued'));await flush(h);runTimer();
  questionForm().props.onSubmit(event);h.render();called('create')[2].resolve(task(43));await flush(h);
  called('poll')[2].resolve(task(42,'succeeded','过期任务不能覆盖'));await flush(h);
  assert.ok(!text(h.value).includes('过期任务不能覆盖'),'Late old task response is discarded');h.cleanup();

  h=assistant();h.render('ResearchAssistantPage');const pendingRestore=called('restore').at(-1);h.cleanup();const writes=h.writes;
  pendingRestore.resolve(task(88,'succeeded','PRIVATE_OLD_RESULT'));for(let i=0;i<10;i++)await Promise.resolve();
  assert.equal(h.writes,writes,'Unmounted restoration cannot write private results');
  h=assistant();h.render('ResearchAssistantPage');called('restore').at(-1).reject(new Error('offline'));await flush(h);
  button(h,'重新读取历史任务').props.onClick();h.render();called('restore').at(-1).resolve(task(90));await flush(h);
  assert.ok(text(h.value).includes('保存的回答'));h.cleanup();

  // Reopen a saved extract: quote order can differ from source order. Never guess a missing source.
  const saved=task(91,'succeeded','干咳\n无匹配出处\n摘录甲\n旧摘录无编号');
  saved.input_parameters.caseCategory='fibrosis_test';
  Object.assign(saved.result,{answerMode:'verbatim',quoteReferences:['B','unknown','A'],citations:['A','B']});
  saved.result.evidence.cases=[{id:11,refId:'A',title:'合成甲',visitStage:'初诊',originalExcerpt:'前文。摘录甲。后文。'},{id:22,refId:'B',title:'合成乙',visitStage:'二诊',originalExcerpt:'主诉：前文。干咳。后文。',clinicalFeatures:{'主诉':'前文。干咳。后文。'}},{id:33,title:'旧记录无编号'}];
  const submissions=called('create').length;
  h=assistant();h.render('ResearchAssistantPage');await flush(h);
  assert.equal(consent().props.disabled,true,'Cannot grant consent while the saved question is loading');
  called('restore').at(-1).resolve(saved);await flush(h);
  assert.equal(find(h,node=>node.props?.id==='assistant-question').props.value,saved.input_parameters.question);
  const links=nodes(h.value).filter(node=>node.type==='button'&&node.props.className?.split(' ').includes('assistant-source'));
  assert.equal(links.length,2,'Only quotes with a known source are actionable');
  assert.match(text(links[0]),/合成乙/);assert.match(text(links[1]),/合成甲/);
  const detail=()=>find(h,node=>node.type==='CaseCorpusEvidenceDetail');
  const pane=()=>find(h,node=>node.props?.id==='assistant-review-source');
  const heading=()=>find(h,node=>node.props?.className?.includes('assistant-review-source-heading'));
  assert.ok(text(pane()).includes('合成乙'),'Follow answer order, not retrieval order');
  assert.equal(find(h,n=>n.type==='select' && nodes(n).some(row=>row.props?.value==='fibrosis_test')).props.value,'fibrosis_test');
  assert.equal(links[0].props['aria-controls'],pane().props.id);
  assert.equal(detail().props.record.refId,'B');
  let focused=false,scrolled=false;
  heading().props.ref.current={focus(opts){assert.equal(opts.preventScroll,true);focused=true;},scrollIntoView(){scrolled=true;}};
  links[0].props.onClick();h.render();
  assert.ok(focused&&scrolled,'Citing a case focuses and scrolls to the comparison pane');
  assert.ok(text(pane()).includes('诊次：二诊'));
  assert.equal(detail().props.record.refId,'B');
  assert.equal(detail().props.highlightQuote,'干咳');
  const evidence=harness('src/components/CaseCorpusEvidence.tsx',{'../styles/case-library.css':{},'./caseEvidenceHighlights':{decorateReferenceExcerpt}});
  evidence.render('CaseCorpusEvidenceDetail',detail().props);
  assert.equal(text(find(evidence,node=>node.type==='mark')),'干咳');
  assert.ok(text(evidence.value).includes('前文。干咳。后文。'));
  const colorToggle=()=>find(h,node=>node.type==='input'&&node.props.name==='sourceColors');
  assert.equal(colorToggle().props.checked,false);
  colorToggle().props.onChange({target:{checked:true}});h.render();
  evidence.render('CaseCorpusEvidenceDetail',detail().props);
  const colouredQuote=find(evidence,node=>node.type==='mark');
  assert.equal(text(colouredQuote),'干咳');
  assert.match(colouredQuote.props.className,/assistant-review-mark assistant-entity-color/);
  assert.equal(colouredQuote.props.title,'症状');
  assert.equal(text(find(evidence,node=>node.props?.className==='case-reference-text')),'主诉：前文。干咳。后文。');
  assert.equal(text(find(evidence,node=>node.type==='ul'&&node.props.className==='assistant-entity-legend')),'症状');
  colorToggle().props.onChange({target:{checked:false}});h.render();
  evidence.render('CaseCorpusEvidenceDetail',detail().props);
  assert.equal(find(evidence,node=>node.type==='mark').props.className,'assistant-review-mark');

  evidence.render('CaseCorpusEvidenceDetail',{...detail().props,highlightQuote:'不在原文的摘录'});
  assert.ok(!nodes(evidence.value).some(node=>node.type==='mark'),'Never invent an exact match in the source');
  const choices=()=>nodes(h.value).filter(node=>node.type==='button'&&node.props.className==='assistant-review-choice');
  assert.equal(choices()[1].props['aria-current'],'true');
  choices()[0].props.onClick();h.render();
  assert.ok(text(pane()).includes('诊次：初诊'));
  assert.equal(detail().props.highlightQuote,undefined,'Selecting a source clears a previous span highlight');
  assert.equal(choices()[0].props['aria-current'],'true');
  let returned=false;
  find(h,node=>node.type==='h3'&&text(node)==='回答与证据').props.ref.current={focus(){returned=true;},scrollIntoView(){}};
  button(h,'返回回答与证据').props.onClick();
  assert.ok(returned,'Return link regains a sensible focus target on narrow screens');
  assert.equal(consent().props.checked,false);assert.equal(called('create').length,submissions);
  consent().props.onChange({target:{checked:true}});h.render();questionForm().props.onSubmit(event);h.render();
  const attempt=called('create').at(-1);
  assert.ok(attempt.args[0].useModel&&attempt.args[0].confirmModelSharing);
  assert.equal(consent().props.disabled,true);
  attempt.reject(new Error('offline'));await flush(h);
  assert.equal(consent().props.checked,false,'Model consent expires even if submission failed');h.cleanup();
  // Follow the demo's actual link to the research page without a real server or model.
  const params=new URLSearchParams();
  const entry=harness('src/pages/AssistantWorkspacePage.tsx',{
    'react-router-dom':{Link:'Link',useLocation:()=>({state:null}),useSearchParams:()=>[params]},
    'lucide-react':new Proxy({}, {get:(_,key)=>key}),
    '../components/assistant/AssistantExtraction':{AssistantExtraction:'AssistantExtraction'},
    '../components/assistant/AssistantRetrieval':{AssistantRetrieval:'AssistantRetrieval'},
    '../components/assistant/assistantDemo':{samples:[{}],questions:[{text:'合成问题'}],searchSamples:()=>[]},
    './ResearchAssistantPage':{ResearchAssistantPage:'ResearchAssistantPage'},'../styles/assistant-workspace.css':{},
  });
  entry.render('AssistantWorkspacePage');
  const route=find(entry,node=>node.type==='Link'&&text(node).includes('正式检索')).props.to;
  assert.equal(route,'/assistant?assistantView=research');
  params.set('assistantView',new URL(route,'https://example.invalid').searchParams.get('assistantView'));
  assert.equal(entry.render().type,'ResearchAssistantPage');
  const location={key:'one',state:null};
  h=assistant({queryRewriteAvailable:true,modelConfiguration:null},location);
  h.render(entry.value.type);entry.cleanup();await flush(h);
  assert.ok(text(h.value).includes('用本机仲景理解口语问题'));
  assert.equal(rewrite().props.disabled,true);
  const prior=task(92);prior.input_parameters.queryRewriteRequested=true;
  called('restore').at(-1).resolve(prior);await flush(h);
  assert.ok(!rewrite().props.disabled&&!rewrite().props.checked,'Rewrite is independent and never restored');
  assert.equal(consent().props.disabled,true);
  const optIn=()=>{rewrite().props.onChange({target:{checked:true}});h.render();assert.ok(rewrite().props.checked);};
  optIn();find(h,node=>node.props?.id==='assistant-question').props.onChange({target:{value:'合成口语问题'}});h.render();
  assert.equal(rewrite().props.checked,false);
  optIn();find(h,node=>node.type==='select'&&text(node).includes('肺纤维化')).props.onChange({target:{value:'fibrosis_test'}});h.render();
  assert.equal(rewrite().props.checked,false);
  optIn();location.key='two';h.render();assert.equal(rewrite().props.checked,false);
  optIn();location.state={referenceCases:[{id:7,title:'合成参考'}]};h.render();assert.equal(rewrite().props.checked,false);
  optIn();button(h,'清除选择').props.onClick();h.render();assert.equal(rewrite().props.checked,false);
  const send=()=>{questionForm().props.onSubmit(event);h.render();return called('create').at(-1);};
  optIn();const failed=send();
  assert.ok(rewrite().props.disabled&&!rewrite().props.checked);
  assert.equal(failed.args[0].rewriteQuery,true);
  assert.equal(failed.args[0].useModel,false);
  assert.equal(failed.args[0].confirmModelSharing,false);
  failed.reject(new Error('offline'));await flush(h);
  assert.ok(!rewrite().props.checked&&!rewrite().props.disabled);
  const retry=send();assert.equal(retry.args[0].rewriteQuery,false);
  retry.resolve(task(93));await flush(h);
  optIn();const retrieval=send();
  const retrieved=task(94,'succeeded','');
  retrieved.result.evidence.cases=[{id:8,refId:'S',title:'合成检索结果'}];
  retrieved.result.evidence.caseCorpus={available:true,matchedCount:1,queryRewrite:{status:'applied',terms:['合成甲','合成乙']}};
  retrieval.resolve(retrieved);await flush(h);
  assert.match(text(h.value),/合成甲、合成乙/);assert.match(text(h.value),/关键词候选 · 1 条/);assert.doesNotMatch(text(h.value),/模型回答|原案直接摘录/);
  assert.equal(rewrite().props.checked,false);h.cleanup();

  h=assistant({queryRewriteAvailable:true});h.render('ResearchAssistantPage');called('restore').at(-1).resolve(task(95));await flush(h);
  consent().props.onChange({target:{checked:true}});h.render();
  const modelOnly=send();assert.ok(modelOnly.args[0].useModel&&!modelOnly.args[0].rewriteQuery);
  const direct=task(96,'succeeded','合成摘录');
  Object.assign(direct.result,{answerOrigin:'direct',answerMode:'verbatim',quoteReferences:['A'],citations:['A']});
  direct.result.evidence.cases=[{id:9,refId:'A',title:'合成出处'}];
  direct.result.evidence.caseCorpus={available:true,matchedCount:1};
  modelOnly.resolve(direct);await flush(h);
  assert.match(text(h.value),/原案直接摘录/);
  assert.doesNotMatch(text(h.value),/未知模型|仲景 1.5B · 证据摘录|模型回答/);
  assert.equal(button(h,'查看出处 · 合成出处').props['aria-controls'],'assistant-review-source');
  assert.ok(!rewrite().props.checked&&!consent().props.checked);
  for (const status of ['unavailable','not_needed','no_terms','no_matches']){
    optIn();consent().props.onChange({target:{checked:true}});h.render();const both=send();
    assert.ok(both.args[0].useModel&&both.args[0].confirmModelSharing&&both.args[0].rewriteQuery);
    const fallback=task(97);Object.assign(fallback.result,{answerOrigin:'model',answerMode:'verbatim'});
    fallback.result.evidence.caseCorpus={available:true,matchedCount:0,queryRewrite:{status}};
    both.resolve(fallback);await flush(h);
    assert.match(text(h.value),/已按原问题检索/);assert.match(text(h.value),/仲景 1.5B · 证据摘录/);
    assert.ok(!rewrite().props.checked&&!consent().props.checked);
  }
  h.cleanup();
  // Vector retrieval is independent from both model choices. An old opt-in
  // explains a saved result, but never applies to the next search.
  const vectorTask=(id,status)=>{
    const item=task(id,'succeeded','');
    item.input_parameters.useVector=Boolean(status);
    item.result.evidence.caseCorpus={available:true,matchedCount:2,matchPolicy:{version:1,mode:'keyword',requiredTerms:[],candidateCount:2,excludedSelectedCount:0},
      ...(status?{vectorRetrieval:{status}}:{})};
    return item;
  };
  const optIntoVector=()=>{vector().props.onChange({target:{checked:true}});h.render();};
  h=assistant({vectorRetrievalAvailable:false});
  h.render('ResearchAssistantPage');called('restore').at(-1).resolve(vectorTask(201,'applied'));await flush(h);
  assert.ok(vector().props.disabled&&!vector().props.checked);
  assert.match(text(h.value),/DeepPulse-M3 暂不可用/);
  assert.match(text(h.value),/本次已用本机 DeepPulse-M3/,'Saved status is independent from current availability');
  assert.match(text(h.value),/关键词与向量候选 · 2 条/);
  assert.doesNotMatch(text(h.value),/向量仅覆盖抽样记录/);
  optIntoVector();assert.ok(!vector().props.checked);
  const disabledVector=send();assert.equal(disabledVector.args[0].useVector,undefined);
  disabledVector.resolve(task(202));await flush(h);h.cleanup();

  const routeState={key:'initial',state:null};
  h=assistant({vectorRetrievalAvailable:true,queryRewriteAvailable:true},routeState);
  h.render('ResearchAssistantPage');await flush(h);
  assert.ok(vector().props.disabled&&!vector().props.checked);
  called('restore').at(-1).resolve(vectorTask(203,'applied'));await flush(h);
  assert.ok(!vector().props.disabled&&!vector().props.checked);
  for (const change of [
    ()=>{routeState.key='other';},
    ()=>{routeState.state={referenceCases:[{id:5,title:'合成医案'}]};},
    ()=>button(h,'清除选择').props.onClick(),
    ()=>button(h,'填入肺纤维化示例').props.onClick(),
    ()=>find(h,n=>n.type==='select'&&text(n).includes('肺纤维化')).props.onChange({target:{value:''}}),
    ()=>find(h,n=>n.props?.id==='assistant-question').props.onChange({target:{value:'合成普通检索'}}),
  ]){
    optIntoVector();assert.ok(vector().props.checked);change();h.render();
    assert.ok(!vector().props.checked,'Changing the search scope clears vector consent');
  }
  optIntoVector();const vectorOnly=send();
  assert.ok(vectorOnly.args[0].useVector&&!vectorOnly.args[0].rewriteQuery&&!vectorOnly.args[0].useModel&&!vectorOnly.args[0].confirmModelSharing);
  assert.ok(vector().props.disabled&&!vector().props.checked);
  vectorOnly.reject(new Error('offline'));await flush(h);
  assert.ok(!vector().props.checked&&!vector().props.disabled);
  const noVector=send();assert.equal(noVector.args[0].useVector,false,'A retry requires fresh consent');
  noVector.resolve(vectorTask(204));await flush(h);
  assert.match(text(h.value),/本次未使用向量补检/);
  assert.doesNotMatch(text(h.value),/本次已用本机 DeepPulse-M3/);
  for (const [status,expected] of [['applied',/本次已用本机 DeepPulse-M3/],['unavailable',/向量补检不可用/],['not_needed',/本次无需向量补检/]]){
    optIntoVector();optIn();consent().props.onChange({target:{checked:true}});h.render();
    const all=send();
    assert.ok(all.args[0].useVector&&all.args[0].rewriteQuery&&all.args[0].useModel&&all.args[0].confirmModelSharing);
    assert.ok(!vector().props.checked&&!rewrite().props.checked&&!consent().props.checked);
    all.resolve(vectorTask(205,status));await flush(h);assert.match(text(h.value),expected);
    assert.doesNotMatch(text(h.value),/本次未使用向量补检/);
  }
  h.cleanup();

  // Browse task-specific pages only on demand. Page 1 and all answer links
  // stay bound to the saved evidence, even when a GET is in flight.
  const caseRecord=id=>({id,refId:'case:'+id,title:'合成医案'+id,originalExcerpt:'原文'+id+'。'});
  const makeTask=(id,exactCount)=>{
    const item=task(id,'succeeded','原文2。');
    Object.assign(item.result,{answerMode:'verbatim',quoteReferences:['case:2'],citations:['case:2']});
    item.result.evidence.cases=[1,2,3,4].map(caseRecord);
    item.result.evidence.caseCorpus={available:true,matchedCount:8,truncated:true,browsableCount:exactCount};
    return item;
  };
  const pageData=page=>({page,pageSize:4,count:9,results:(page===2?[5,6,7,8]:[9]).map(caseRecord)});
  const pages=()=>called('casePage');
  const pager=()=>find(h,n=>n.type==='nav'&&n.props['aria-label']==='参考医案分页');
  const turn=(label='下一页')=>{const b=button(h,label);assert.ok(!b.props.disabled);b.props.onClick();h.render();return pages().at(-1);};
  const openCaseTask=async item=>{
    h=assistant();h.render('ResearchAssistantPage');called('restore').at(-1).resolve(item);await flush(h);
  };
  const beforeBrowsing=called('create').length;
  const legacy=makeTask(101);
  legacy.input_parameters.question='检索咳嗽伴咳痰的肺系医案，查看症状、证型与方药原文依据。';
  await openCaseTask(legacy);
  assert.match(text(h.value),/关键词候选 · 8 条/);
  assert.match(text(h.value),/旧版检索结果。[^。]*重新检索/);
  assert.doesNotMatch(text(h.value),/同诊次同时满足|关键词命中/,'Do not reclassify an old query based on its wording');
  assert.equal(pages().length,0,'No second-page prefetch during restoration');
  assert.equal(choices().length,4);assert.equal(button(h,'上一页').props.disabled,true);
  assert.match(text(pager()),/第 1 页/);assert.doesNotMatch(text(pager()),/共|第 1 \/ 2 页/,'Old keyword counts are not totals');
  const firstClick=button(h,'下一页').props.onClick;
  firstClick();firstClick();h.render();
  assert.equal(pages().length,1,'A double click starts just one request');
  const second=pages()[0];assert.deepEqual(second.args.slice(0,2),[101,2]);
  assert.match(text(pager()),/正在读取第 2 页/);assert.equal(button(h,'下一页').props.disabled,true);
  let pageFocused=false;choices()[0].props.ref.current={focus(){pageFocused=true;}};
  second.resolve(pageData(2));await flush(h);
  assert.ok(pageFocused);
  assert.match(text(pager()),/第 2 \/ 3 页 · 共 9 条/);
  assert.deepEqual(choices().map(text),[5,6,7,8].map(i=>'合成医案'+i));
  assert.equal(detail().props.record.id,5);assert.equal(detail().props.highlightQuote,undefined);
  choices()[1].props.onClick();h.render();assert.equal(detail().props.record.id,6);
  const late=turn();
  button(h,'查看出处 · 合成医案2').props.onClick();h.render();
  assert.equal(late.args[2].aborted,true);
  assert.equal(detail().props.record.id,2);assert.equal(detail().props.highlightQuote,'原文2。');
  assert.match(text(pager()),/第 1 \/ 3 页/);assert.equal(pages().length,2);
  late.resolve(pageData(3));await flush(h);assert.equal(detail().props.record.id,2);
  turn().reject(new ApiError('PRIVATE_DETAILS','CONFLICT',null,null,409));await flush(h);
  assert.match(text(h.value),/版本已变化/);assert.equal(detail().props.record.id,2);
  turn('重试翻页').reject(new ApiError('PRIVATE_DETAILS','NOT_FOUND',null,null,404));await flush(h);
  assert.match(text(h.value),/当前账号无法访问/);assert.doesNotMatch(text(h.value),/PRIVATE_DETAILS/);
  turn('重试翻页').resolve(pageData(3));await flush(h);
  assert.equal(detail().props.record.id,2,'Ignore a response with another page number');
  turn('重试翻页').resolve(pageData(2));await flush(h);
  turn().resolve(pageData(3));await flush(h);
  assert.equal(choices().length,1);assert.equal(detail().props.record.id,9);assert.ok(button(h,'下一页').props.disabled);
  const back=turn('上一页');assert.equal(back.args[1],2);back.resolve(pageData(2));await flush(h);
  const previousRequests=pages().length;
  turn('上一页');assert.equal(pages().length,previousRequests,'Back to the snapshot requires no GET');
  assert.equal(detail().props.record.id,2);
  assert.equal(called('create').length,beforeBrowsing,'Paging never creates a task or submits model consent');
  const pendingPage=turn();
  questionForm().props.onSubmit(event);h.render();
  assert.ok(pendingPage.args[2].aborted,'Submitting another question invalidates the old page');
  called('create').at(-1).resolve(task(102));await flush(h);
  pendingPage.resolve(pageData(2));await flush(h);
  assert.doesNotMatch(text(h.value),/合成医案/,'An old task response cannot leak into the current view');h.cleanup();

  const plain=makeTask(103,9);delete plain.result.answerMode;
  plain.result.evidence.caseCorpus.matchPolicy={version:1,mode:'keyword',requiredTerms:[],candidateCount:8,excludedSelectedCount:0};
  plain.result.evidence.cases[0].selected=true;
  await openCaseTask(plain);
  assert.match(text(h.value),/关键词候选 · 8 条[^。]*未核实/);
  assert.match(text(h.value),/手动选择的医案保留在第 1 页/);
  assert.doesNotMatch(text(h.value),/旧版检索结果|同诊次同时满足/);
  assert.match(text(pager()),/第 1 \/ 3 页 · 共 9 条/);
  turn().resolve(pageData(2));await flush(h);
  button(h,'查看出处 · 合成医案2').props.onClick();h.render();
  assert.equal(detail().props.record.id,2);assert.equal(detail().props.highlightQuote,undefined);
  turn().resolve({page:2,pageSize:4,count:4,results:[]});await flush(h);
  assert.match(text(h.value),/已返回第 1 页/);assert.equal(detail().props.record.id,2);
  assert.ok(!nodes(h.value).some(n=>n.type==='nav'&&n.props['aria-label']==='参考医案分页'));h.cleanup();
  // React can paint a restored task before the prior passive effect cleans
  // up. A page click in that window belongs to the newly rendered task.
  h=assistant();h.render('ResearchAssistantPage');
  called('restore').at(-1).resolve(makeTask(108,9));
  await flush(h,()=>button(h,'下一页').props.onClick());
  const immediate=pages().at(-1);
  assert.deepEqual(immediate.args.slice(0,2),[108,2]);
  assert.ok(!immediate.args[2].aborted,'Delayed cleanup must not abort a newly restored task’s page');
  immediate.resolve(pageData(2));await flush(h);
  assert.equal(detail().props.record.id,5);assert.ok(!button(h,'下一页').props.disabled);h.cleanup();
  const mixed=makeTask(107,9);
  Object.assign(mixed.result.evidence.caseCorpus,{matchedCount:9,matchPolicy:plain.result.evidence.caseCorpus.matchPolicy,vectorRetrieval:{status:'applied',addedCount:1,partial:true}});
  await openCaseTask(mixed);
  assert.match(text(h.value),/关键词与向量候选 · 9 条/);assert.match(text(h.value),/向量补检新增 1 条候选/);
  assert.match(text(h.value),/向量仅覆盖抽样记录/);
  assert.ok(!choices().some(item=>text(item).includes('向量补检')));
  const merged=pageData(2);merged.results[2].vectorOnly=true;
  turn().resolve(merged);await flush(h);
  assert.deepEqual(choices().map(text),['合成医案5','合成医案6','合成医案7 · 向量补检','合成医案8']);
  button(h,'查看出处 · 合成医案2').props.onClick();h.render();
  assert.equal(detail().props.highlightQuote,'原文2。');h.cleanup();
  // Counts and raw symptom evidence come from the saved policy and each
  // individual visit, never from the question, answer, page size or total corpus.
  const strict=makeTask(105,9);
  const strictPolicy={version:1,mode:'same_visit',requiredTerms:['咳嗽','咳痰'],candidateCount:1593,excludedSelectedCount:1,categories:['pulmonary','fibrosis_test']};
  Object.assign(strict.result.evidence.caseCorpus,{matchedCount:9,matchPolicy:strictPolicy,categories:[{key:'pulmonary',label:'肺系'},{key:'fibrosis_test',label:'肺纤维化'}]});
  const quote='合成记录：反复咳嗽、咯痰。';
  strict.result.evidence.cases[1].matchEvidence=[{term:'咳嗽',quote},{term:'咳痰',quote}];
  strict.result.evidence.cases[0].matchEvidence=[{term:'咳嗽'},{term:'咳痰',quote:'   '}];
  await openCaseTask(strict);
  const rawQuotes=()=>nodes(pane()).filter(node=>node.type==='dd').map(text);
  assert.match(text(h.value),/同诊次同时满足 · 9 条/);
  assert.match(text(h.value),/同诊条件：咳嗽、咳痰。范围：肺系、肺纤维化。核验前候选 1593 条/);
  assert.match(text(h.value),/已排除不符合条件的手选医案 1 条/);
  assert.doesNotMatch(text(h.value),/同诊次同时满足 · 1593|旧版检索结果|关键词命中/);
  assert.deepEqual(rawQuotes(),[quote],'A shared quote is printed verbatim once even when a synonym was used');
  choices()[0].props.onClick();h.render();
  assert.deepEqual(rawQuotes(),[],'Missing raw passages cannot be synthesized from the excerpt or answer');
  const later=pageData(2);
  later.results[0].matchEvidence=[{term:'咳嗽',quote:'咳嗽未减。'},{term:'咳痰',quote:'咳白痰。'}];
  turn().resolve(later);await flush(h);
  assert.deepEqual(rawQuotes(),['咳嗽未减。','咳白痰。']);
  assert.match(text(pager()),/第 2 \/ 3 页 · 共 9 条/);
  button(h,'查看出处 · 合成医案2').props.onClick();h.render();
  assert.deepEqual(rawQuotes(),[quote]);assert.equal(detail().props.highlightQuote,'原文2。');h.cleanup();
  const verified=makeTask(119,9);
  verified.result.answerOrigin='verified';
  verified.result.verificationReason='model_abstained';
  await openCaseTask(verified);
  assert.match(text(h.value),/同诊原文 · 程序核验/);
  assert.match(text(h.value),/仲景未选出引文/);
  assert.doesNotMatch(text(h.value),/未知模型|仲景 1.5B · 证据摘录/);
  button(h,'查看出处 · 合成医案2').props.onClick();h.render();
  assert.equal(detail().props.highlightQuote,'原文2。');h.cleanup();
  verified.result.verificationReason='separate_passages';
  const repeatedRef=verified.result.quoteReferences[0];
  Object.assign(verified.result,{answer:'第一段。\n第二段。',quoteReferences:[repeatedRef,repeatedRef]});
  await openCaseTask(verified);
  for (const [index,line] of ['第一段。','第二段。'].entries()) {
    button(h,'查看出处 · 合成医案2 · 引文 '+(index+1)).props.onClick();h.render();
    assert.equal(detail().props.highlightQuote,line);
  }
  const jumps=[];
  const track=part=>({scrollIntoView({block,behavior}){jumps.push([part,block,behavior]);},
    focus({preventScroll}){assert.ok(preventScroll);jumps.push([part,'focus']);}});
  const marks=[track('first'),track('last')];
  heading().props.ref.current={...track('heading'),parentElement:{querySelectorAll:()=>marks},
    getBoundingClientRect:()=>({top:40})};
  button(h,'查看出处 · 合成医案2 · 引文 1').props.onClick();h.render();
  assert.deepEqual(jumps,[['heading','start','instant'],['last','nearest','instant'],
    ['first','nearest','instant'],['first','focus']],'Measure after scrolling and keep a split quote in view');
  assert.equal(marks[0].tabIndex,-1);
  assert.match(text(h.value),/同一诊次的条件分散/);
  assert.doesNotMatch(text(h.value),/仲景未选出引文/);h.cleanup();
  const sameSentence=makeTask(121,9);
  Object.assign(sameSentence.result.evidence.caseCorpus,{matchedCount:9,matchPolicy:{...strictPolicy,sameSentence:true}});
  sameSentence.result.answerOrigin='verified';
  sameSentence.result.verificationReason='same_sentence';
  await openCaseTask(sameSentence);
  assert.match(text(h.value),/同一句原文同时满足 · 9 条/);
  assert.match(text(h.value),/同句条件：咳嗽、咳痰/);
  assert.match(text(h.value),/同句原文 · 程序核验/);
  button(h,'查看出处 · 合成医案2').props.onClick();h.render();
  assert.equal(detail().props.highlightQuote,'原文2。');h.cleanup();
  const declined=makeTask(120,9);
  Object.assign(declined.result,{answer:'证据不足',quoteReferences:[],citations:[],answerMode:'verbatim',answerOrigin:'model'});
  await openCaseTask(declined);
  assert.match(text(h.value),/未选出引文/);assert.doesNotMatch(text(h.value),/查看出处|已引用/);h.cleanup();
  h=assistant({}, {state:{draftQuestion:'新问题'}});h.render('ResearchAssistantPage');
  called('restore').at(-1).resolve(saved);await flush(h);
  assert.equal(find(h,n=>n.props?.id==='assistant-question').props.value,'新问题');
  assert.equal(find(h,n=>n.type==='select' && nodes(n).some(row=>row.props?.value==='fibrosis_test')).props.value,'');h.cleanup();
  const beforeDraft=called('replaceEntry').length;
  const incoming={key:'inbound',pathname:'/assistant',search:'?keep=1',hash:'#answer',
    state:{draftQuestion:'旧草稿',referenceCases:[{id:11,title:'合成医案'}],other:7}};
  h=assistant({},incoming);h.render('ResearchAssistantPage');
  called('restore').at(-1).resolve(saved);await flush(h);
  button(h,'清除选择').props.onClick();button(h,'填入肺纤维化示例').props.onClick();h.render();
  questionForm().props.onSubmit(event);called('create').at(-1).reject(new Error('offline'));await flush(h);
  assert.equal(called('replaceEntry').length,beforeDraft,'A failed submission keeps the incoming draft');
  questionForm().props.onSubmit(event);called('create').at(-1).resolve(task(121));await flush(h);
  const [target,options]=called('replaceEntry').at(-1).args;
  assert.deepEqual(target,{pathname:'/assistant',search:'keep=1&assistantView=research',hash:'#answer'});
  assert.deepEqual(options,{replace:true,state:{other:7},preventScrollReset:true});
  assert.equal(incoming.state.referenceCases.length,1,'Router state must not be mutated');h.cleanup();
  h=assistant({}, {...target,state:options.state});h.render('ResearchAssistantPage');
  called('restore').at(-1).resolve(saved);await flush(h);
  assert.equal(find(h,n=>n.props?.id==='assistant-question').props.value,saved.input_parameters.question);
  assert.equal(find(h,n=>n.type==='select'&&nodes(n).some(row=>row.props?.value==='fibrosis_test')).props.value,'fibrosis_test');
  assert.doesNotMatch(text(h.value),/已选参考医案/);h.cleanup();
  h=assistant({},incoming);h.render('ResearchAssistantPage');
  called('restore').at(-1).resolve(null);await flush(h);
  questionForm().props.onSubmit(event);h.render();
  incoming.key='newer';incoming.state={draftQuestion:'更新的草稿'};h.render();
  called('create').at(-1).resolve(task(122));await flush(h);
  assert.equal(called('replaceEntry').length,beforeDraft+1,'A slow submission cannot consume a newer draft');
  assert.equal(find(h,n=>n.props?.id==='assistant-question').props.value,'更新的草稿');h.cleanup();
  const none=task(106,'succeeded','');
  none.result.evidence.caseCorpus={available:true,matchedCount:0,browsableCount:0,truncated:false,matchPolicy:strictPolicy};
  await openCaseTask(none);assert.match(text(h.value),/同诊次同时满足 · 0 条/);
  assert.match(text(h.value),/暂无足够原文依据/);
  assert.deepEqual(choices(),[]);h.cleanup();
  none.result.evidence.caseCorpus.matchPolicy={...strictPolicy,mode:'needs_clarification',requiredTerms:[]};
  await openCaseTask(none);
  assert.match(text(h.value),/请核对医案范围.*重新检索/);
  assert.doesNotMatch(text(h.value),/同诊次同时满足|关键词候选|没有找到参考医案|本页 0 条|暂无足够原文依据/);
  h.cleanup();
  const polarityQuestion='肺纤维化医案，同一诊次“干咳”且是否有“气短”？';
  const confirmTask=task(130,'succeeded','');
  Object.assign(confirmTask.input_parameters,{question:polarityQuestion,caseCategory:'fibrosis_test',entityIds:[],caseIds:[]});
  confirmTask.result.evidence.cases=[];
  confirmTask.result.evidence.caseCorpus={
    available:true,matchedCount:0,browsableCount:0,truncated:false,categories:[{key:'fibrosis_test',label:'肺纤维化'}],
    matchPolicy:{version:1,mode:'needs_clarification',requiredTerms:[],candidateCount:0,excludedSelectedCount:0,
      clarification:{version:1,term:'气短',positiveTerms:['干咳'],categories:['fibrosis_test']}},
  };
  const confirmStart=called('create').length;
  await openCaseTask(confirmTask);
  assert.match(text(h.value),/先确认一个条件.*同时仍要求本次就诊有：干咳.*范围：肺纤维化/);
  assert.equal(called('create').length,confirmStart,'Clarification is read-only until a choice');
  assert.deepEqual(choices(),[]);
  button(h,'暂不检索').props.onClick();h.render();
  assert.equal(called('create').length,confirmStart,'Cancelling creates no task');
  assert.equal(find(h,n=>n.props?.id==='assistant-question').props.value,polarityQuestion);
  assert.match(text(h.value),/已取消，原问题保留/);h.cleanup();
  await openCaseTask(confirmTask);
  find(h,n=>n.props?.id==='assistant-question').props.onChange({target:{value:'另一个问题'}});
  h.render();assert.match(text(h.value),/草稿或范围已变化/);
  assert.doesNotMatch(text(h.value),/查原文明示没有/);h.cleanup();
  await openCaseTask(confirmTask);
  consent().props.onChange({target:{checked:true}});h.render();
  const negate=button(h,'查原文明示没有「气短」').props.onClick;
  negate();negate();h.render();
  assert.equal(called('create').length,confirmStart+1);
  const confirmAttempt=called('create').at(-1);
  assert.equal(confirmAttempt.args[0].question,polarityQuestion);
  assert.equal(confirmAttempt.args[0].caseCategory,'fibrosis_test');
  assert.equal(confirmAttempt.args[0].confirmationTaskId,130);
  assert.equal(confirmAttempt.args[0].confirmationChoice,'absent');
  assert.equal(confirmAttempt.args[0].useModel,false);
  assert.equal(confirmAttempt.args[0].confirmModelSharing,false);
  confirmAttempt.reject(new Error('fail'));await flush(h);
  assert.match(text(h.value),/先确认一个条件/,'A failed confirmation can be retried');
  button(h,'查原文明示没有「气短」').props.onClick();h.render();
  const completed=task(131,'succeeded','');
  completed.result.evidence.cases=[{...caseRecord(1),matchEvidence:[
    {term:'干咳',quote:'有干咳',polarity:'present'},
    {term:'气短',quote:'否认气短',polarity:'absent'},
  ]}];
  completed.result.evidence.caseCorpus={available:true,matchedCount:1,browsableCount:1,truncated:false,matchPolicy:{
    version:1,mode:'polarity_visit',polarity:'absent',requiredTerms:['干咳','气短'],candidateCount:2,excludedSelectedCount:0,
  }};
  completed.input_parameters.question=polarityQuestion;
  called('create').at(-1).resolve(completed);await flush(h);
  assert.match(text(h.value),/同诊条件：干咳、原文明示没有气短/);
  assert.match(text(h.value),/没写不算没有/);
  assert.match(text(h.value),/否认气短/);
  assert.match(text(h.value),/明确没有气短/);
  find(h,n=>n.props?.['aria-label']==='定位原文：明确没有气短').props.onClick();h.render();
  assert.equal(detail().props.highlightQuote,'否认气短');h.cleanup();
  await openCaseTask(makeTask(104,9));const unmounted=turn();h.cleanup();const afterUnmount=h.writes;
  assert.ok(unmounted.args[2].aborted);unmounted.resolve(pageData(2));await flush(h);
  assert.equal(h.writes,afterUnmount,'No writes after leaving the page');
  console.log('PASS: safe upload errors; confirmation cancel/accept/duplicate/unmount; assistant entry, restoration, side-by-side source selection, same-visit filtering labels and raw evidence, lazy task paging and pinned citations, six-class term colours, uncertainty filtering and exact quote highlighting, independent one-shot vector, rewrite and model consent, rewrite fallback, duplicate submit, read-only retry, stale result and unmount isolation.');
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
