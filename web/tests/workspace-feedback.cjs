// Regression for browser findings: confirmations, safe field errors and task rereads.
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),load=Module.createRequire(path.join(root,'package.json')),ts=load('typescript');
const compile=filename=>ts.transpileModule(fs.readFileSync(filename,'utf8'),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}}).outputText;
require.extensions['.ts']=(module,filename)=>module._compile(compile(filename),filename);
const {ApiError}=load('./src/api/client.ts');
const {datasetUploadErrorMessage}=load('./src/utils/validation-errors.ts');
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
  function render(name,props){if(name)renderFunction=subject.exports[name];let guard=0;do{assert.ok(guard++<20,'render loop');dirty=false;cursor=0;effects=[];value=renderFunction(props);effects.forEach(run=>run());}while(dirty);return value;}
  return {render,get value(){return value;},get writes(){return writes;},cleanup(){hooks.forEach(hook=>hook?.cleanup?.());}};
}
const nodes=value=>!value||typeof value!=='object'?[]:Array.isArray(value)?value.flatMap(nodes):[value,...nodes(value.props?.children)];
const text=value=>typeof value==='string'||typeof value==='number'?String(value):Array.isArray(value)?value.map(text).join(''):value?.props?text(value.props.children):'';
const find=(h,predicate)=>{const result=nodes(h.value).find(predicate);assert.ok(result,'Expected rendered control');return result;};
const button=(h,label)=>find(h,node=>node.type==='button'&&text(node)===label);
const deferred=(name,calls)=>(...args)=>new Promise((resolve,reject)=>calls.push({name,args,resolve,reject}));
const flush=async h=>{for(let i=0;i<10;i++)await Promise.resolve();h.render();};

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
  const assistant=()=>harness('src/pages/ResearchAssistantPage.tsx',{
    'react-router-dom':{Link:'Link',useLocation:()=>({state:null})},
    'lucide-react':new Proxy({}, {get:(_,key)=>key}),
    '../api/client':{ApiError},
    '../api/assistant':{createResearchAssistantTask:deferred('create',calls)},
    '../api/datasets':{getAnalysisTask:deferred('poll',calls)},
    '../api/task-restoration':{restoreLatestAssistantTask:deferred('restore',calls)},
    '../api/catalog':{searchCatalogEntities:deferred('search',calls)},
    '../api/caseCorpus':{getCaseCorpusSummary:()=>Promise.resolve({available:true,recordCount:2,modelConfiguration:{configured:true,name:"ZhongJing-3-1.5B-V2"},categories:[{key:"fibrosis_test",label:"肺纤维化",count:2}]})},
    '../components/CaseCorpusEvidence':{CaseCorpusEvidence:'CaseCorpusEvidence'},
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
  const consent=()=>find(h,node=>node.type==='input'&&node.props.type==='checkbox');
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
  const saved=task(91,'succeeded','摘录乙\n无匹配出处\n摘录甲\n旧摘录无编号');
  Object.assign(saved.result,{answerMode:'verbatim',quoteReferences:['B','unknown','A'],citations:['A','B']});
  saved.result.evidence.cases=[{id:11,refId:'A',title:'合成甲'},{id:22,refId:'B',title:'合成乙'},{id:33,title:'旧记录无编号'}];
  const submissions=called('create').length;
  h=assistant();h.render('ResearchAssistantPage');await flush(h);
  assert.equal(consent().props.disabled,true,'Cannot grant consent while the saved question is loading');
  called('restore').at(-1).resolve(saved);await flush(h);
  assert.equal(find(h,node=>node.props?.id==='assistant-question').props.value,saved.input_parameters.question);
  const links=nodes(h.value).filter(node=>node.type==='button'&&node.props.className?.split(' ').includes('assistant-source'));
  assert.equal(links.length,2,'Only quotes with a known source are actionable');
  assert.match(text(links[0]),/合成乙/);assert.match(text(links[1]),/合成甲/);
  const evidence=harness('src/components/CaseCorpusEvidence.tsx',{'../styles/case-library.css':{}});
  evidence.render('CaseCorpusEvidence',find(h,node=>node.type==='CaseCorpusEvidence').props);
  const target=find(evidence,node=>node.type==='details'&&text(node).includes('合成乙'));
  assert.equal(links[0].props['aria-controls'],target.props.id);
  let focused=false,scrolled=false;
  global.HTMLDetailsElement=class {
    querySelector(selector){assert.equal(selector,'summary');return {focus(){focused=true;}};}
    scrollIntoView(){scrolled=true;}
  };
  const details=new HTMLDetailsElement();
  global.document={getElementById(id){assert.ok(id);assert.equal(id,target.props.id);return details;}};
  try { links[0].props.onClick(); } finally { delete global.document;delete global.HTMLDetailsElement; }
  assert.ok(details.open&&focused&&scrolled,'The cited case opens, receives focus and scrolls into view');
  assert.equal(consent().props.checked,false);assert.equal(called('create').length,submissions);
  consent().props.onChange({target:{checked:true}});h.render();questionForm().props.onSubmit(event);h.render();
  const attempt=called('create').at(-1);
  assert.ok(attempt.args[0].useModel&&attempt.args[0].confirmModelSharing);
  assert.equal(consent().props.disabled,true);
  attempt.reject(new Error('offline'));await flush(h);
  assert.equal(consent().props.checked,false,'Model consent expires even if submission failed');h.cleanup();
  console.log('PASS: safe upload errors; confirmation cancel/accept/duplicate/unmount; assistant restoration, quote navigation, no restored model consent, duplicate submit, read-only retry, stale result and unmount isolation.');
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
