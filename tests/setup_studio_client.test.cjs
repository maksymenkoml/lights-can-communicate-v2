// Light Studio client contracts. The real index.html and app.js run in a vm with a
// small DOM (HTML/SVG parser, selector engine, events) and a fake clock and server.
const nodeTest=require('node:test').test;
const assert=require('node:assert/strict');
// The page catches a failed request, so an assertion inside the fake server (an
// unexpected request, or a handler's own check) would only look like a network error.
// The harness records each one and the test fails after its body.
let harnessFailures=[];
function test(name,fn){
 return nodeTest(name,async t=>{
  harnessFailures=[];
  await fn(t);
  const failures=harnessFailures;harnessFailures=[];
  if(failures.length)throw failures[0];
 });
}
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const STATIC=path.join(__dirname,'../studio/static');
const code=fs.readFileSync(path.join(STATIC,'app.js'),'utf8');
const page=fs.readFileSync(path.join(STATIC,'index.html'),'utf8');
const SVG_NS='http://www.w3.org/2000/svg';
const VOID=new Set(['input','br','img','meta','link','hr']);
const ENTITIES={amp:'&',lt:'<',gt:'>',quot:'"','#39':"'",apos:"'",nbsp:' '};
const decode=text=>text.replace(/&(#x?[0-9a-f]+|[a-z]+|#39);/gi,(m,name)=>name in ENTITIES?ENTITIES[name]:name[0]==='#'?String.fromCodePoint(name[1]==='x'?parseInt(name.slice(2),16):+name.slice(1)):m);
const escAttr=value=>String(value).replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;');
const escText=value=>String(value).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');

// ---------------------------------------------------------------- mini DOM --
function createDom(clock){
 let document;
 class Text{constructor(text){this.nodeType=3;this.data=text;this.parentNode=null;}get textContent(){return this.data}set textContent(v){this.data=String(v)}remove(){detach(this)}}
 const detach=node=>{if(node.parentNode){const list=node.parentNode.childNodes;list.splice(list.indexOf(node),1);node.parentNode=null;}};
 const adopt=(parent,node,index)=>{detach(node);node.parentNode=parent;parent.childNodes.splice(index??parent.childNodes.length,0,node);};
 const styleObject=()=>{const props=new Map();return {setProperty(k,v){props.set(k,String(v))},getPropertyValue(k){return props.get(k)??''},removeProperty(k){props.delete(k)},_props:props};};
 class Element{
  constructor(tag,ns){this.nodeType=1;this.namespaceURI=ns;this.localName=ns===SVG_NS?tag:tag.toLowerCase();this.attrs=new Map();this.childNodes=[];this.parentNode=null;this.listeners=[];this.style=styleObject();this.writes=0;this.scrollTop=0;this.offsetWidth=0;this.offsetHeight=0;this.inert=false;}
  get tagName(){return this.namespaceURI===SVG_NS?this.localName:this.localName.toUpperCase()}
  getAttribute(k){return this.attrs.has(k)?this.attrs.get(k):null}
  hasAttribute(k){return this.attrs.has(k)}
  setAttribute(k,v){v=String(v);this.attrs.set(k,v);if(k==='style')for(const part of v.split(';')){const i=part.indexOf(':');if(i>0)this.style.setProperty(part.slice(0,i).trim(),part.slice(i+1).trim())}if(k==='value')this._value=v;}
  removeAttribute(k){this.attrs.delete(k)}
  get attributes(){return [...this.attrs].map(([name,value])=>({name,value}))}
  get id(){return this.getAttribute('id')||''}set id(v){this.setAttribute('id',v)}
  get className(){return this.getAttribute('class')||''}set className(v){this.setAttribute('class',v)}
  get title(){return this.getAttribute('title')||''}set title(v){this.setAttribute('title',v)}
  get hidden(){return this.hasAttribute('hidden')}set hidden(v){v?this.setAttribute('hidden',''):this.removeAttribute('hidden')}
  get disabled(){return this.hasAttribute('disabled')}set disabled(v){v?this.setAttribute('disabled',''):this.removeAttribute('disabled')}
  get readOnly(){return this.hasAttribute('readonly')}
  get value(){return this._value??this.getAttribute('value')??''}set value(v){this._value=String(v)}
  get valueAsNumber(){return this.value===''?NaN:Number(this.value)}
  get classList(){const el=this,list=()=>el.className.split(/\s+/).filter(Boolean);return {contains:c=>list().includes(c),add:(...cs)=>el.className=[...new Set([...list(),...cs])].join(' '),remove:(...cs)=>el.className=list().filter(c=>!cs.includes(c)).join(' '),toggle(c,force){const on=force===undefined?!list().includes(c):!!force;on?this.add(c):this.remove(c);return on}};}
  get dataset(){const el=this,attr=k=>'data-'+k.replace(/[A-Z]/g,c=>'-'+c.toLowerCase());return new Proxy({},{get:(_,k)=>typeof k==='string'&&el.hasAttribute(attr(k))?el.getAttribute(attr(k)):undefined,set:(_,k,v)=>{el.setAttribute(attr(k),v);return true},deleteProperty:(_,k)=>{el.removeAttribute(attr(k));return true},has:(_,k)=>el.hasAttribute(attr(k))});}
  get children(){return this.childNodes.filter(n=>n.nodeType===1)}
  get firstElementChild(){return this.children[0]||null}
  get textContent(){return this.childNodes.map(n=>n.textContent).join('')}
  set textContent(v){this.childNodes.forEach(n=>n.parentNode=null);this.childNodes=[];if(v!=='')adopt(this,new Text(String(v)));}
  get innerHTML(){return this.childNodes.map(serialize).join('')}
  set innerHTML(html){this.writes++;this.childNodes.forEach(n=>n.parentNode=null);this.childNodes=[];for(const node of parse(html,this.namespaceURI===SVG_NS&&this.localName!=='foreignObject'?SVG_NS:null))adopt(this,node);}
  get outerHTML(){return serialize(this)}
  set outerHTML(html){const parent=this.parentNode;if(!parent)return;const index=parent.childNodes.indexOf(this);detach(this);parse(html,this.namespaceURI).forEach((node,i)=>adopt(parent,node,index+i));}
  insertAdjacentHTML(where,html){const nodes=parse(html,this.namespaceURI);if(where==='beforeend')nodes.forEach(n=>adopt(this,n));else if(where==='afterbegin')nodes.reverse().forEach(n=>adopt(this,n,0));else if(where==='afterend')this.after(...nodes);else this.before(...nodes);}
  append(...nodes){nodes.forEach(n=>adopt(this,typeof n==='string'?new Text(n):n))}
  prepend(...nodes){nodes.reverse().forEach(n=>adopt(this,n,0))}
  after(...nodes){const p=this.parentNode;nodes.forEach((n,i)=>{detach(n);adopt(p,n,p.childNodes.indexOf(this)+1+i)})}
  before(...nodes){const p=this.parentNode;nodes.forEach(n=>{detach(n);adopt(p,n,p.childNodes.indexOf(this))})}
  remove(){detach(this)}
  replaceWith(node){const p=this.parentNode;if(!p)return;const i=p.childNodes.indexOf(this);detach(this);adopt(p,node,i)}
  contains(node){for(let n=node;n;n=n.parentNode)if(n===this)return true;return false}
  get isConnected(){let n=this;while(n.parentNode)n=n.parentNode;return n===document.documentElement}
  descendants(){const out=[];const walk=n=>{for(const c of n.children){out.push(c);walk(c)}};walk(this);return out}
  querySelectorAll(selector){const list=parseSelector(selector);return this.descendants().filter(el=>list.some(s=>matchComplex(el,s,this)))}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null}
  matches(selector){return parseSelector(selector).some(s=>matchComplex(this,s,null))}
  closest(selector){const list=parseSelector(selector);for(let n=this;n&&n.nodeType===1;n=n.parentNode)if(list.some(s=>matchComplex(n,s,null)))return n;return null}
  cloneNode(){return parse(serialize(this),this.namespaceURI)[0]}
  focus(){if(!this.disabled)document.activeElement=this}
  blur(){if(document.activeElement===this)document.activeElement=document.body}
  select(){}
  scrollIntoView(){}
  getBoundingClientRect(){return {left:0,top:0,right:0,bottom:0,width:0,height:0}}
  getClientRects(){return []}
  getScreenCTM(){return {inverse:()=>({})}}
  setPointerCapture(id){this.capture=id}
  getBBox(){return {x:0,y:0,width:0,height:0}}
  animate(_frames,options){const animation={cancel(){},play(){},updatePlaybackRate(){},onfinish:null};clock.setTimeout(()=>animation.onfinish?.(),options?.duration||0);return animation}
  addEventListener(type,fn,options){this.listeners.push({type,fn,capture:options===true||!!options?.capture})}
  removeEventListener(type,fn){this.listeners=this.listeners.filter(l=>l.type!==type||l.fn!==fn)}
 }
 function serialize(node){
  if(node.nodeType===3)return escText(node.data);
  const attrs=[...node.attrs].map(([k,v])=>v===''&&k!=='style'?' '+k:' '+k+'="'+escAttr(v)+'"').join('');
  if(node.namespaceURI!==SVG_NS&&VOID.has(node.localName))return '<'+node.localName+attrs+'>';
  return '<'+node.localName+attrs+'>'+node.childNodes.map(serialize).join('')+'</'+node.localName+'>';
 }
 function parse(html,ns){
  const root=new Element('root',ns),stack=[root],tag=/<!--[\s\S]*?-->|<\/([a-zA-Z][\w:-]*)\s*>|<([a-zA-Z][\w:-]*)((?:\s+[^\s=/>]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>/g;
  let last=0,m;
  const text=t=>{if(t)adopt(stack.at(-1),new Text(decode(t)))};
  while((m=tag.exec(html))){
   text(html.slice(last,m.index));last=tag.lastIndex;
   if(m[0].startsWith('<!--'))continue;
   if(m[1]){for(let i=stack.length-1;i>0;i--)if(stack[i].localName.toLowerCase()===m[1].toLowerCase()){stack.length=i;break}continue}
   const parent=stack.at(-1),childNs=m[2].toLowerCase()==='svg'?SVG_NS:parent.namespaceURI===SVG_NS?SVG_NS:null;
   const el=new Element(m[2],childNs);
   for(const a of m[3].matchAll(/([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g))el.setAttribute(a[1],decode(a[2]??a[3]??a[4]??''));
   adopt(parent,el);
   if(!m[4]&&!(childNs!==SVG_NS&&VOID.has(el.localName)))stack.push(el);
  }
  text(html.slice(last));
  const nodes=[...root.childNodes];nodes.forEach(n=>n.parentNode=null);return nodes;
 }
 // Selectors: compounds of tag, #id, .class, [attr], [attr="v"], [attr*="v"], :not(), :disabled, :scope; ' ' and '>' combinators.
 const selectorCache=new Map();
 function split(text,separator){const out=[];let depth=0,quote=null,start=0;for(let i=0;i<text.length;i++){const c=text[i];if(quote){if(c===quote)quote=null;continue}if(c==='"'||c==="'")quote=c;else if(c==='['||c==='(')depth++;else if(c===']'||c===')')depth--;else if(!depth&&separator(c,i)){out.push(text.slice(start,i));start=i+1}}out.push(text.slice(start));return out}
 function parseCompound(text){
  const parts=[],re=/^(\*|[a-zA-Z][\w-]*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:([*^]?=)"([^"]*)")?\]|:not\(([^)]*\)?)\)|:(disabled|scope|focus-visible)/gy;let m;re.lastIndex=0;
  while(re.lastIndex<text.length&&(m=re.exec(text))){
   const g=m;
   if(g[1])parts.push(el=>g[1]==='*'||el.localName.toLowerCase()===g[1].toLowerCase());
   else if(g[2])parts.push(el=>el.id===g[2]);
   else if(g[3])parts.push(el=>el.classList.contains(g[3]));
   else if(g[4])parts.push(el=>el.hasAttribute(g[4])&&(g[5]===undefined||(g[5]==='*='?el.getAttribute(g[4]).includes(g[6]):g[5]==='^='?el.getAttribute(g[4]).startsWith(g[6]):el.getAttribute(g[4])===g[6])));
   else if(g[7]!==undefined){const inner=parseCompound(g[7]);parts.push((el,scope)=>!inner(el,scope))}
   else if(g[8]==='disabled')parts.push(el=>el.disabled);
   else if(g[8]==='focus-visible')parts.push(()=>false);
   else if(g[8]==='scope')parts.push((el,scope)=>el===scope);
  }
  if(re.lastIndex!==text.length&&text.length)throw new Error('Unsupported selector: '+text);
  return (el,scope)=>parts.every(p=>p(el,scope));
 }
 function parseSelector(selector){
  if(selectorCache.has(selector))return selectorCache.get(selector);
  const list=split(selector,c=>c===',').map(s=>{
   const tokens=s.trim().replace(/\s*>\s*/g,' > ').split(/\s+/).filter(Boolean),steps=[];let combinator=' ';
   for(const t of tokens){if(t==='>'){combinator='>';continue}steps.push({match:parseCompound(t),combinator});combinator=' '}
   return steps;
  });
  selectorCache.set(selector,list);return list;
 }
 function matchComplex(el,steps,scope,index=steps.length-1){
  if(!steps[index].match(el,scope))return false;
  if(index===0)return true;
  const {combinator}=steps[index];
  if(combinator==='>'){const p=el.parentNode;return !!p&&p.nodeType===1&&matchComplex(p,steps,scope,index-1)}
  for(let p=el.parentNode;p&&p.nodeType===1;p=p.parentNode)if(matchComplex(p,steps,scope,index-1))return true;
  return false;
 }
 const html=new Element('html',null);
 const body=new Element('body',null);adopt(html,body);
 const markup=page.slice(page.indexOf('<body>')+6,page.indexOf('<script'));
 parse(markup,null).forEach(n=>adopt(body,n));
 const target={listeners:[],addEventListener:Element.prototype.addEventListener,removeEventListener:Element.prototype.removeEventListener};
 document=Object.assign(Object.create(target),{
  listeners:[],documentElement:html,body,activeElement:body,hidden:false,
  querySelector:s=>html.querySelector(s)||(html.matches(s)?html:null),querySelectorAll:s=>html.querySelectorAll(s),
  createElement:t=>new Element(t,null),createElementNS:(ns,t)=>new Element(t,ns),elementFromPoint:()=>null
 });
 html.parentNode=document;
 return {document,Element};
}

// ------------------------------------------------------------- harness --
function saved(){return {version:3,gridStepCm:5,room:'Office',desk:{width:160,height:85},monitorInches:32,devices:[
 ['govee-left',20,60,65],['govee-right',180,60,65],['hue-monitor',100,110,100],
 ['play-left',70,40,100],['play-center',100,40,50],['play-right',130,40,100]
].map(([id,x,height,scale])=>({id,scale,positionCm:{x,height},orientation:'horizontal'}))};}
// The depth rules of bridge/desk_layout.py for a layout from before version 9.
const deepOf={desk:70,cabinet:40};
const clampPiece=(depth,piece)=>Math.max(piece.depth,Math.min(piece.depth+piece.deep,depth));
function migratedDepth(row,furniture,screen){
 if(row.id==='hue-monitor'&&screen)return screen.positionCm.depth;
 const shape=['govee-left','govee-right'].includes(row.id)?'floor':['play-left','play-center','play-right'].includes(row.id)?'bar':row.shape;
 if(shape==='bar'||shape==='table'){
  const piece=furniture.find(p=>Math.abs(row.positionCm.x-p.x)<=p.width/2&&(shape==='bar'||row.positionCm.height===p.height));
  if(piece)return clampPiece(piece.depth+20,piece);
 }
 return 30;
}
const ROLE_ROWS=['govee-left','govee-right','hue-monitor','play-left','play-center','play-right'];
function canonical(layout){
 // What the server answers: version 10, whose role rows carry no name. An older layout gets the desk as a piece, the monitor
 // on it, the depths of the server's migration, and the default seat; both configurations'
 // zones and fade switches are always present.
 const result=structuredClone(layout);
 // Older files carry the screen as monitorInches and the monitor row.
 if(result.desk){
  const screen=result.screen??{positionCm:structuredClone(result.devices.find(row=>row.id==='hue-monitor').positionCm),inches:result.monitorInches};
  result.furniture=[{id:'piece-00000001',kind:'desk',x:100,width:result.desk.width,height:result.desk.height}];
  result.screen={positionCm:screen.positionCm,inches:screen.inches,on:'piece-00000001'};
 }
 delete result.monitorInches;delete result.desk;
 if(result.version<9){
  for(const piece of result.furniture){piece.depth=0;piece.deep=deepOf[piece.kind]}
  if(result.screen){
   const support=result.furniture.find(p=>p.id===result.screen.on);
   result.screen.positionCm.depth=support?clampPiece(support.depth+15,support):0;
   result.seat={x:result.screen.positionCm.x,depth:130,height:115};
  }
  for(const row of result.devices)row.positionCm.depth=migratedDepth(row,result.furniture,result.screen);
 }else if(result.screen&&!result.seat)result.seat={x:result.screen.positionCm.x,depth:130,height:115};
 result.version=10;
 result.syncZone??=null;result.sceneZone??=null;result.syncFalloff??=true;result.sceneFalloff??=false;
 for(const row of result.devices){if(ROLE_ROWS.includes(row.id))delete row.name;if(row.enabled!==false)delete row.enabled;if(row.syncRole!=='own')delete row.syncRole;row.orientation??='horizontal';row.sceneScale??=row.scale;}
 return result;
}
const discovered=(overrides={})=>({id:'device-'+'a'.repeat(32),provider:'govee',name:'Third <lamp>',model:'H6076',shape:'floor',zones:7,supported:true,online:true,selectable:true,ambiguous:false,layout_id:null,height_cm:136,width_cm:null,...overrides});
// The light change server: it takes every enrollment and removal (a placed lamp connects at once).
const acceptLight=()=>({status:200,body:{accepted:true,restarting:true}});
const liveOk=(overrides={})=>({version:1,connected:true,mode:'sync',sync:{state:'active',reason:'frames_received',blockers:[]},lamps:{},...overrides});
const lit=(colors,extra={})=>({online:true,on:true,brightness:80,colors,source:'sync-output',stale:false,included:true,...extra});
const json=(app,source)=>JSON.parse(app.run('JSON.stringify('+source+')'));
const response=(status,body)=>({status,ok:status>=200&&status<300,json:async()=>structuredClone(body)});
async function settle(){for(let i=0;i<12;i++)await new Promise(resolve=>setImmediate(resolve));}

async function harness({rooms=null,roomPost=null,roomsDown=()=>false,layout=saved(),revision='r1',storage=new Map(),live=liveOk(),discovery={connected:true,devices:[discovered()],providers:{govee:'ready',hue:'ready'}},onPost,layoutGet,identify,calibrate,lights,power,names={},namePost=null,syncBox=()=>({state:'none'}),roomsGate=null,hueBridge=null,bridge=null,appleHome=null,setup=null,hidden=false,reducedMotion=false}={}){
 let now=0,timerId=0;const timers=new Map();
 const clock={setTimeout:(fn,delay=0)=>{timers.set(++timerId,{fn,at:now+Math.max(0,delay),delay});return timerId},clearTimeout:id=>timers.delete(id)};
 const {document}=createDom(clock);document.hidden=hidden;
 const FIRST='room-00000001';
 const server={layout:layout&&canonical(layout),revision,names:structuredClone(names),rooms:{},index:rooms||{rooms:[{id:FIRST,name:'Office'}],sync:FIRST,lights:{},assigned:{},placed:{}}};
 for(const r of server.index.rooms)if(r.id!==FIRST)server.rooms[r.id]={layout:r.layout?canonical(r.layout):null,revision:'q1'};
 server.index={...server.index,rooms:server.index.rooms.map(({id,name})=>({id,name}))};
 const roomsAnswer=()=>structuredClone(server.index);
 const posts=[],requests={renameOrder:[],names:[],layout:0,discovery:[],live:[],box:[],hue:[],bridge:[],homekit:[],rooms:[],roomPosts:[],otherLayouts:[]};
 const context={structuredClone,AbortController,console,
  // Enough of CSS.escape for the plain ids the page builds selectors from.
  CSS:{escape:value=>String(value).replace(/[^\w-]/g,c=>'\\'+c)},
  setTimeout:clock.setTimeout,clearTimeout:clock.clearTimeout,
  requestAnimationFrame:fn=>clock.setTimeout(()=>fn(now),16),
  performance:{now:()=>now},document,innerWidth:1400,innerHeight:900,
  localStorage:{getItem:k=>storage.has(k)?storage.get(k):null,setItem:(k,v)=>storage.set(k,String(v)),removeItem:k=>storage.delete(k)},
  matchMedia:()=>({matches:reducedMotion}),
  MutationObserver:class{observe(){}disconnect(){}},
  DOMPoint:class{constructor(x,y){this.x=x;this.y=y}matrixTransform(){return this}},
  listeners:[],addEventListener(type,fn,options){this.listeners.push({type,fn,capture:options===true||!!options?.capture})},
  fetch:async(url,options={})=>{
   // An aborted request fails at once, as in a browser, even when the server never answers.
   const signal=options.signal,aborted=signal?new Promise((_,fail)=>{const stop=()=>fail(Object.assign(new Error('aborted'),{name:'AbortError'}));if(signal.aborted)stop();else signal.addEventListener('abort',stop,{once:true})}):null;
   try{return await (aborted?Promise.race([serve(url,options),aborted]):serve(url,options))}
   catch(error){if(error instanceof assert.AssertionError)harnessFailures.push(error);throw error}
  }};
 async function serve(url,options){
   if(url==='/api/live'){requests.live.push(now);const value=typeof live==='function'?live(requests.live.length):live;if(value instanceof Error)throw value;return response(200,await value)}
   if(url==='/api/discovery'){requests.discovery.push(now);const value=typeof discovery==='function'?discovery(requests.discovery.length):discovery;if(value instanceof Error)throw value;return response(200,await value)}
   if(url.startsWith('/api/calibration')){assert.ok(calibrate,'unexpected calibration');const result=await calibrate(url,JSON.parse(options.body));return response(result.status,result.body)}
   if(url.startsWith('/api/sync-box')){const body=options.body?JSON.parse(options.body):null;requests.box.push({url,body,at:now});const result=await syncBox(url,body);return result&&'status' in result?response(result.status,result.body):response(200,result)}
   if(url.startsWith('/api/bridge')){const body=options.body?JSON.parse(options.body):null;requests.bridge.push({url,body,at:now});if(!bridge)return response(404,{});const result=await bridge(url,body);return result&&'status' in result?response(result.status,result.body):response(200,result)}
   if(url.startsWith('/api/hue-bridge')){const body=options.body?JSON.parse(options.body):null;requests.hue.push({url,body,at:now});if(!hueBridge)return response(404,{});const result=await hueBridge(url,body);return result&&'status' in result?response(result.status,result.body):response(200,result)}
   if(url.startsWith('/api/homekit')){const type=options.headers?.['Content-Type'];const body=options.body===undefined?null:type==='application/json'?JSON.parse(options.body):options.body;requests.homekit.push({url,body,type,at:now});if(!appleHome)return response(404,{});const result=await appleHome(url,body,type);return result&&'status' in result?response(result.status,result.body):response(200,result)}
   if(url==='/api/setup'){if(!setup)return response(404,{});const result=await setup(options.body?JSON.parse(options.body):null);return 'status' in result?response(result.status,result.body):response(200,result)}
   if(url.startsWith('/api/lights/')){assert.ok(lights,'unexpected light change');const result=await lights(url,JSON.parse(options.body));return response(result.status,result.body)}
   if(url==='/api/names'){
    const post=options.method==='POST',{client,seq,...sent}=post?JSON.parse(options.body):{},body=post?sent:null;requests.names.push({method:post?'POST':'GET',body,at:now});if(post)requests.renameOrder.push({client,seq});
    if(post){const result=namePost?await namePost(body,server,options):null;if(result)return response(result.status,result.body);server.names[body.light]=body.name}
    return response(200,{names:structuredClone(server.names)});
   }
   if(url==='/api/power'){assert.ok(power,'unexpected power change');const result=await power(JSON.parse(options.body));return response(result.status,result.body)}
   if(url==='/api/identify'){assert.ok(identify,'unexpected Blink');const result=await identify(JSON.parse(options.body));return response(result.status,result.body)}
   if(url==='/api/rooms'){requests.rooms.push(now);const gate=roomsGate&&roomsGate(requests.rooms.length);if(gate)await gate;if(roomsDown(requests.rooms.length))return response(503,{});return response(200,roomsAnswer())}
   if(url.startsWith('/api/rooms/')){const body=JSON.parse(options.body);requests.roomPosts.push({url,body});const result=roomPost?await roomPost(url.slice(11),body,server):null;return result?response(result.status,result.body):response(200,roomsAnswer())}
   const [route,query]=url.split('?');assert.equal(route,'/api/layout');
   const asked=query?decodeURIComponent(query.replace(/^room=/,'')):FIRST;
   if(asked!==FIRST){
    if(options.method!=='POST'){requests.otherLayouts.push(asked);const value=server.rooms[asked];return value?response(200,{layout:value.layout,revision:value.revision}):response(404,{error:'unknown room'})}
    const body=JSON.parse(options.body);posts.push({body,ifMatch:options.headers['If-Match'],room:asked});const value=server.rooms[asked];
    if(options.headers['If-Match']!=='"'+(value.layout?value.revision:'')+'"')return response(409,{error:'layout changed'});
    value.layout=canonical(body);value.revision='r'+(posts.length+1);return response(200,{layout:value.layout,revision:value.revision});
   }
   if(options.method!=='POST'){requests.layout++;if(layoutGet)return layoutGet(server);return response(200,{layout:server.layout,revision:server.layout?server.revision:null})}
   const body=JSON.parse(options.body);posts.push({body,ifMatch:options.headers['If-Match']});
   if(onPost){const result=await onPost(body,server,options);if(result)return result}
   if(options.headers['If-Match']!=='"'+(server.layout?server.revision:'')+'"')return response(409,{error:'layout changed'});
   server.layout=canonical(body);server.revision='r'+(posts.length+1);
   return response(200,{layout:server.layout,revision:server.revision});
 }
 context.window=context;
 vm.createContext(context);
 vm.runInContext(code,context,{filename:'app.js'});
 await settle();
 const $=s=>document.querySelector(s),stage=$('#stage');
 function dispatch(target,type,extra={}){
  const event={type,target,defaultPrevented:false,stopped:false,immediate:false,clientX:0,clientY:0,pointerId:1,buttons:0,key:'',metaKey:false,ctrlKey:false,shiftKey:false,...extra,
   preventDefault(){this.defaultPrevented=true},stopPropagation(){this.stopped=true},stopImmediatePropagation(){this.stopped=this.immediate=true}};
  const pathNodes=[];for(let n=target;n;n=n.parentNode)pathNodes.push(n);pathNodes.push(context);
  const run=(node,capture,atTarget)=>{for(const l of [...node.listeners]){if(l.type!==type||(!atTarget&&l.capture!==capture))continue;if(atTarget&&l.capture!==capture)continue;l.fn.call(node,event);if(event.immediate)return}};
  for(let i=pathNodes.length-1;i>0&&!event.stopped;i--)run(pathNodes[i],true,false);
  if(!event.stopped)run(target,true,true);
  if(!event.stopped)run(target,false,true);
  for(let i=1;i<pathNodes.length&&!event.stopped;i++)run(pathNodes[i],false,false);
  return event;
 }
 async function advance(ms){
  const end=now+ms;
  for(;;){const next=[...timers].filter(([,t])=>t.at<=end).sort((a,b)=>a[1].at-b[1].at||a[0]-b[0])[0];if(!next)break;timers.delete(next[0]);now=next[1].at;next[1].fn();await settle()}
  now=end;await settle();
 }
 return {document,context,$,stage,posts,requests,server,storage,timers,dispatch,advance,settle,
  now:()=>now,
  run:source=>vm.runInContext(source,context),
  click:async el=>{assert.ok(el,'click target');dispatch(el,'pointerdown');dispatch(el,'pointerup');dispatch(el,'click');await settle()},
  press:async(el,key,extra={})=>{dispatch(el,'keydown',{key,...extra});await settle()},
  lamp:id=>stage.querySelector('[data-lamp="'+id+'"]'),
  async visible(visible){document.hidden=!visible;dispatch(document,'visibilitychange');await settle()}};
}

// ----------------------------------------------------------------- tests --
test('the harness fails a test whose page made an unexpected request',async()=>{
 const app=await harness();
 app.run("fetch('/api/lights/enroll',{method:'POST',body:'{}'}).catch(()=>{})");await app.settle();
 assert.deepEqual(harnessFailures.map(e=>e.message),['unexpected light change']);
 harnessFailures=[];
});

test('server layout is authoritative and maps layout rows to room coordinates',async()=>{
 const remote=saved();remote.devices[0].positionCm={x:50,height:80};remote.devices[2].positionCm={x:105,height:115};
 const app=await harness({layout:remote});await app.advance(1000);
 assert.deepEqual(json(app,'lamps.map(l=>[l.id,l.x,l.h])'),[['govee-left',-50,20],['govee-right',80,0],['hue-monitor',5,115],['play-left',-30,40],['play-center',0,40],['play-right',30,40]]);
 assert.equal(app.posts.length,0);
 assert.equal(app.$('#draft-status').dataset.state,'saved');
 assert.deepEqual(JSON.parse(app.run('JSON.stringify(pack())')),canonical(remote));
 assert.equal(app.$('#count').textContent,'6');
});

test('version 4 rows keep own light, removal, device bindings and a custom zone through a round trip',async()=>{
 const remote=saved();remote.version=4;remote.devices[3].syncRole='own';remote.devices[4].enabled=false;remote.devices[1].orientation='horizontal';
 remote.devices.push({id:discovered().id,name:'Third <lamp>',model:'H6076',shape:'floor',zones:7,scale:45,positionCm:{x:150,height:60},orientation:'horizontal'});
 remote.syncZone={version:1,points:[{u:-2,h:0},{u:2,h:0},{u:2,h:-65},{u:1,h:-15},{u:-1,h:-15},{u:-2,h:-65}]};
 const app=await harness({layout:remote});
 const packed=JSON.parse(app.run('JSON.stringify(pack())'));
 assert.deepEqual(packed,canonical(remote));
 assert.equal(app.run('lamps.find(l=>l.id==="'+discovered().id+'").unbound'),true);
 assert.equal(app.run('syncProjection(lamps[3]).length'),0,'own light takes no screen colour');
 assert.equal(app.run('syncProjection(lamps[5]).length'),1);
});

test('a light without a recorded room is in the default room, whatever the order',async()=>{
 const app=await harness();
 const rooms="[{id:'room-0a1b2c3d',name:'Bedroom'},{id:'room-00000001',name:'Office'}]";
 assert.equal(app.run("takeRooms({rooms:"+rooms+",default:'room-00000001',assigned:{}});roomOf('govee-left')"),'room-00000001');
 assert.equal(app.run("takeRooms({rooms:"+rooms+",assigned:{}});roomOf('govee-left')"),'room-0a1b2c3d','an older server: the first room');
});

test('in a room without the Monitor Strip a light strip wraps the monitor',async()=>{
 const strip='device-'+'a'.repeat(32),other='device-'+'b'.repeat(32);
 const layout={version:7,gridStepCm:5,room:'Anna',desk:{width:160,height:85},screen:{positionCm:{x:100,height:110},inches:32},devices:[
  {id:strip,scale:80,positionCm:{x:180,height:60},orientation:'horizontal',shape:'strip',name:'Lightstrip 27',model:'LCX005',zones:9},
  {id:other,scale:80,positionCm:{x:40,height:60},orientation:'horizontal',shape:'strip',name:'Lightstrip 32',model:'LCX006',zones:9}]};
 const removed='device-'+'c'.repeat(32);
 // A removed strip listed first does not wrap the monitor.
 layout.devices.unshift({id:removed,scale:80,positionCm:{x:60,height:50},orientation:'horizontal',enabled:false,shape:'strip',name:'Old strip',model:'LCX005',zones:9});
 const app=await harness({layout});await app.advance(1000);
 const lamp=id=>JSON.parse(app.run('JSON.stringify(lamps.find(l=>l.id==="'+id+'"))'));
 assert.equal(lamp(strip).form,'strip','the first strip wraps the monitor');
 assert.deepEqual([lamp(strip).x,lamp(strip).h],[0,110],'it takes the screen place');
 const row=id=>app.run('JSON.stringify(pack().devices.find(d=>d.id==="'+id+'").positionCm)');
 assert.equal(row(strip),JSON.stringify({x:180,height:60,depth:30}),'its saved place is kept');
 assert.equal(app.run('JSON.stringify(pack().screen.positionCm)'),JSON.stringify({x:100,height:110,depth:15}));
 assert.equal(lamp(other).form,'bar','a second strip draws as a bar');
 assert.deepEqual([lamp(removed).x,lamp(removed).h],[-40,50],'a removed strip keeps its place');
 assert.equal(app.lamp(strip).querySelectorAll('stop').length>0,true);
 assert.equal(app.run('stripStops([[1,2,3]]).length'),5,'any zone count gives five stops');
 // While the first strip is disconnected the second wraps the monitor, then takes its place back.
 app.run('lamps.find(l=>l.id==="'+strip+'").enabled=false;render()');
 assert.deepEqual([lamp(other).form,lamp(other).x,lamp(other).h],['strip',0,110]);
 app.run('lamps.find(l=>l.id==="'+strip+'").enabled=true;render()');
 assert.deepEqual([lamp(other).form,lamp(other).x,lamp(other).h],['bar',-60,60]);
 assert.equal(lamp(strip).form,'strip');
});

test('a chosen monitor dims its strip like any lamp; a chosen strip keeps the monitor',async()=>{
 const app=await harness();
 const opacity=()=>({monitor:+app.stage.querySelector('[data-select="monitor"]').style.opacity,
  strip:+app.lamp('hue-monitor').style.opacity,play:+app.lamp('play-left').style.opacity});
 await app.click(app.stage.querySelector('[data-select="monitor"]'));await app.advance(100);
 assert.equal(app.run('selected'),'monitor');
 assert.deepEqual({...opacity()},{monitor:1,strip:0.22,play:0.22},'the strip dims');
 await app.click(app.lamp('hue-monitor'));await app.advance(100);
 assert.equal(app.run('selected'),'hue-monitor');
 assert.deepEqual({...opacity()},{monitor:1,strip:1,play:0.22});
});

test('edits autosave once after 300 ms with If-Match and version 10, undo saves too',async()=>{
 const app=await harness();
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'ArrowRight');
 assert.equal(app.$('#draft-status').dataset.state,'pending');
 await app.advance(299);assert.equal(app.posts.length,0);
 await app.advance(1);assert.equal(app.posts.length,1);
 assert.equal(app.posts[0].ifMatch,'"r1"');assert.equal(app.posts[0].body.version,10);
 assert.equal(app.posts[0].body.monitorInches,undefined);
 assert.deepEqual(app.posts[0].body.screen,{positionCm:{x:100,height:110,depth:15},inches:32,on:'piece-00000001'});
 assert.deepEqual(app.posts[0].body.devices[3].positionCm,{x:75,height:40,depth:20});
 assert.equal(app.$('#draft-status').dataset.state,'saved');
 // Rapid edits coalesce into one request.
 for(const key of ['ArrowUp','ArrowUp','ArrowUp'])await app.press(app.lamp('play-left'),key);
 await app.advance(300);assert.equal(app.posts.length,2);assert.equal(app.posts[1].ifMatch,'"r2"');
 assert.deepEqual(app.posts[1].body.devices[3].positionCm,{x:75,height:55,depth:20});
 await app.click(app.$('#undo'));await app.advance(300);
 assert.equal(app.posts.length,3);assert.deepEqual(app.posts[2].body.devices[3].positionCm,{x:75,height:50,depth:20},'undo reverts one step');
});

test('a stale revision refetches and merges field by field',async()=>{
 const app=await harness();
 // Another tab changed the desk and a different lamp.
 app.server.layout={...app.server.layout,furniture:[{...app.server.layout.furniture[0],width:180}]};app.server.layout.devices[1]={...app.server.layout.devices[1],scale:30};app.server.revision='r9';
 await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 assert.equal(app.posts.length,2);
 assert.equal(app.posts[0].ifMatch,'"r1"');assert.equal(app.posts[1].ifMatch,'"r9"');
 const merged=app.posts[1].body;
 assert.equal(merged.furniture[0].width,180);assert.equal(merged.devices[1].scale,30);assert.deepEqual(merged.devices[3].positionCm,{x:75,height:40,depth:20});
 assert.equal(app.run('environment.width'),180);
});

test('an open page follows a layout saved elsewhere every 3 s while it is visible',async()=>{
 const app=await harness();
 const place=()=>JSON.parse(app.run('JSON.stringify(pack().devices[3].positionCm)'));
 const moveOnServer=(x,revision)=>{app.server.layout=structuredClone(app.server.layout);app.server.layout.devices[3].positionCm={x,height:40,depth:20};app.server.revision=revision};
 const before=app.requests.layout;
 // The Hue app moved Play left.
 moveOnServer(105,'r9');
 await app.advance(2999);assert.deepEqual(place(),{x:70,height:40,depth:20});
 await app.advance(1);assert.equal(app.requests.layout,before+1);assert.deepEqual(place(),{x:105,height:40,depth:20});
 assert.equal(app.posts.length,0,'following a change saves nothing');assert.equal(app.$('#draft-status').dataset.state,'saved');
 // An unchanged layout is fetched again but changes nothing.
 await app.advance(3000);assert.equal(app.requests.layout,before+2);assert.equal(app.posts.length,0);
 // A later edit saves on top of the followed revision.
 await app.press(app.lamp('play-right'),'ArrowLeft');await app.advance(300);
 assert.equal(app.posts.length,1);assert.equal(app.posts[0].ifMatch,'"r9"');assert.deepEqual(app.posts[0].body.devices[3].positionCm,{x:105,height:40,depth:20});
 // A hidden page does not ask; it catches up when it is shown again.
 await app.visible(false);const hidden=app.requests.layout;moveOnServer(150,'r20');
 await app.advance(10000);assert.equal(app.requests.layout,hidden);
 await app.visible(true);assert.equal(app.requests.layout,hidden+1);assert.deepEqual(place(),{x:150,height:40,depth:20});
});

// A version 9 room: a desk and a nightstand with depth, a Play 25 cm from the front wall, a
// screen 15 cm in front of the desk's back edge and a seat of its own.
function depthRoom(){
 const layout=canonical(saved());
 layout.furniture=[{id:'piece-00000001',kind:'desk',x:100,width:160,height:85,depth:10,deep:80},{id:'piece-0000abcd',kind:'cabinet',x:300,width:60,height:50,depth:5,deep:30}];
 layout.screen.positionCm.depth=25;layout.devices.find(r=>r.id==='hue-monitor').positionCm.depth=25;
 layout.devices.find(r=>r.id==='play-left').positionCm.depth=25;
 layout.devices.find(r=>r.id==='govee-left').positionCm.depth=45;
 layout.seat={x:130,depth:150,height:120};
 return layout;
}

test('the current version keeps depth through a round trip',async()=>{
 const layout=depthRoom();
 const app=await harness({layout});await app.advance(1000);
 assert.equal(app.posts.length,0,'loading saves nothing');
 const packed=json(app,'pack()');
 assert.equal(packed.version,10);
 assert.equal(packed.devices.find(r=>r.id==='play-left').positionCm.depth,25);
 assert.deepEqual(packed.seat,{x:130,depth:150,height:120});
 assert.deepEqual(packed,layout);
 // The model: lamp depth, pieces, screen and seat, in room coordinates like x.
 assert.equal(app.run('lamps.find(l=>l.id==="govee-left").d'),45);
 assert.deepEqual(json(app,'[environment.deskDepth,environment.deskDeep,environment.cabinets[0].depth,environment.cabinets[0].deep]'),[10,80,5,30]);
 assert.deepEqual(json(app,'environment.screen'),{x:0,h:110,d:25});
 assert.deepEqual(json(app,'environment.seat'),{x:30,d:150,h:120});
 // An edit keeps every depth.
 await app.press(app.lamp('play-right'),'ArrowLeft');await app.advance(300);
 const body=app.posts.at(-1).body;
 assert.deepEqual(body.furniture,layout.furniture);assert.deepEqual(body.seat,layout.seat);assert.deepEqual(body.screen,layout.screen);
 assert.equal(body.devices.find(r=>r.id==='govee-left').positionCm.depth,45);
});

test('an older layout loads with the server\'s depths',async()=>{
 // Version 8: a desk and a nightstand; a Play and a table lamp stand on the nightstand.
 const table='virtual-table1',high='virtual-table2',strip='virtual-strip1';
 const layout=saved();layout.version=8;delete layout.desk;delete layout.monitorInches;
 layout.furniture=[{id:'piece-00000001',kind:'desk',x:100,width:160,height:85},{id:'piece-0000abcd',kind:'cabinet',x:300,width:60,height:50}];
 layout.screen={positionCm:{x:100,height:110},inches:32,on:'piece-00000001'};
 layout.devices.find(r=>r.id==='play-left').positionCm={x:300,height:90};
 layout.devices.push(
  {id:table,scale:80,positionCm:{x:300,height:50},orientation:'horizontal',shape:'table',name:'Nightstand lamp'},
  {id:high,scale:80,positionCm:{x:300,height:40},orientation:'horizontal',shape:'table',name:'Low lamp'},
  {id:strip,scale:80,positionCm:{x:100,height:85},orientation:'horizontal',shape:'strip',name:'Back strip'});
 const app=await harness({layout});await app.advance(1000);
 assert.equal(app.posts.length,0,'a fresh load of an older layout saves nothing');
 const packed=json(app,'pack()');
 const row=id=>packed.devices.find(r=>r.id===id).positionCm.depth;
 assert.equal(row('play-left'),20,'a Play on a piece stands 20 cm in front of its back edge, at any height');
 assert.equal(row(table),20,'a table lamp on the top of a piece');
 assert.equal(row(high),30,'a table lamp below the top is not on the piece');
 assert.equal(row(strip),30,'a strip that is not the Monitor Strip');
 assert.equal(row('hue-monitor'),15,'the Monitor Strip takes the screen depth');
 assert.equal(row('govee-left'),30);
 assert.deepEqual(packed.screen.positionCm,{x:100,height:110,depth:15});
 assert.deepEqual(packed.seat,{x:100,depth:130,height:115});
 assert.deepEqual(packed.furniture.map(p=>[p.depth,p.deep]),[[0,70],[0,40]]);
 assert.deepEqual(packed,app.server.layout,'the page writes what the server answers');
});

test('a newly placed light gets the depth the server gives a migrated one',async()=>{
 const app=await harness({layout:depthRoom()});await app.advance(1000);
 const at=(shape,x,h)=>app.run('placedDepth("'+shape+'",{x:'+x+',h:'+h+'})');
 assert.equal(at('bar',0,40),30,'a Play over the desk (back edge 10): 10 + 20');
 assert.equal(at('table',0,85),30,'a table lamp on the desk top');
 assert.equal(at('table',0,0),30,'a table lamp on the floor under the desk');
 assert.equal(at('table',200,50),25,'a table lamp on the nightstand (back edge 5): 5 + 20');
 assert.equal(at('bar',200,90),25,'a Play over the nightstand at any height');
 assert.equal(at('floor',0,0),30,'a floor lamp');
 assert.equal(at('bar',-150,40),30,'a Play away from every piece');
});

test('a stale save merges a remote depth change field by field',async()=>{
 const app=await harness({layout:depthRoom()});await app.advance(1000);
 // Another tab moved Play right toward the wall, deepened the desk and moved the seat back.
 const remote=structuredClone(app.server.layout);
 remote.devices.find(r=>r.id==='play-right').positionCm.depth=45;
 remote.furniture[0].deep=90;remote.seat.depth=170;remote.screen.positionCm.depth=30;remote.devices.find(r=>r.id==='hue-monitor').positionCm.depth=30;
 app.server.layout=remote;app.server.revision='r9';
 await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 assert.equal(app.posts.length,2);assert.equal(app.posts[1].ifMatch,'"r9"');
 const merged=app.posts[1].body,row=id=>merged.devices.find(r=>r.id===id).positionCm;
 assert.deepEqual(row('play-left'),{x:75,height:40,depth:25},'the local x stays');
 assert.equal(row('play-right').depth,45,'the remote depth stays');
 assert.equal(merged.furniture[0].deep,90);assert.equal(merged.seat.depth,170);assert.equal(merged.screen.positionCm.depth,30);
 assert.deepEqual(json(app,'[environment.deskDeep,environment.seat.d,environment.screen.d,lamps.find(l=>l.id==="play-right").d]'),[90,170,30,45]);
});

test('a stale save keeps a local depth next to a remote change of the other fields',async()=>{
 const app=await harness({layout:depthRoom()});await app.advance(1000);
 const remote=structuredClone(app.server.layout);
 remote.devices.find(r=>r.id==='play-left').positionCm.x=140;remote.seat.x=150;
 app.server.layout=remote;app.server.revision='r9';
 app.run('lamps.find(l=>l.id==="play-left").d=40;environment.seat.d=155;persistIfChanged()');await app.advance(300);
 const merged=app.posts.at(-1).body;
 assert.deepEqual(merged.devices.find(r=>r.id==='play-left').positionCm,{x:140,height:40,depth:40});
 assert.deepEqual(merged.seat,{x:150,depth:155,height:120});
});

test('a followed layout brings a depth change',async()=>{
 const app=await harness({layout:depthRoom()});await app.advance(1000);
 const depth=()=>app.run('lamps.find(l=>l.id==="play-left").d');
 assert.equal(depth(),25);
 const remote=structuredClone(app.server.layout);
 remote.devices.find(r=>r.id==='play-left').positionCm.depth=60;remote.seat.depth=140;
 app.server.layout=remote;app.server.revision='r9';
 await app.advance(3000);
 assert.equal(depth(),60);assert.equal(app.run('environment.seat.d'),140);
 assert.equal(app.posts.length,0,'following a change saves nothing');
});

test('a layout saved elsewhere waits while a lamp card is open',async()=>{
 const app=await harness({layout:flat()});
 app.dispatch(app.lamp('play-right').querySelector('.hit'),'pointerdown',{clientX:599,clientY:608});app.dispatch(app.stage,'pointerup');await app.settle();
 app.dispatch(app.stage.querySelector('[data-chip-action="more"]'),'pointerdown');await app.settle();
 assert.equal(app.run('menuOpen'),true);
 app.server.layout=structuredClone(app.server.layout);app.server.layout.devices[3].positionCm={x:105,height:40,depth:0};app.server.revision='r9';
 await app.advance(9000);assert.deepEqual(app.server.layout.devices[3].positionCm,{x:105,height:40,depth:0});
 assert.equal(app.run('pack().devices[3].positionCm.x'),70,'the open card is not redrawn under the owner');
 await app.click(app.$('#object-menu').querySelector('.card-head [data-menu="close"]'));
 await app.advance(3000);assert.equal(app.run('pack().devices[3].positionCm.x'),105);
 assert.equal(app.run('selected'),'play-right','following keeps the selection');
});

test('a slow layout answer does not undo an edit saved while it was on its way',async()=>{
 let held=null,asks=0;
 const app=await harness({layoutGet:server=>{
  const answer=response(200,{layout:structuredClone(server.layout),revision:server.revision});
  // The first follow-up answer is late: it arrives after the next save.
  if(++asks===2)return new Promise(resolve=>{held=()=>resolve(answer)});
  return answer;
 }});
 await app.advance(3000);assert.ok(held,'the page asked for the layout');
 await app.press(app.lamp('play-right'),'ArrowLeft');await app.advance(300);
 assert.equal(app.posts.length,1);const saved=app.posts[0].body;
 assert.notEqual(app.server.revision,'r1');
 held();await app.settle();
 assert.deepEqual(json(app,'pack()'),saved,'the edit stays');
 assert.equal(app.posts.length,1);
 // The next answer is the saved layout; nothing changes.
 await app.advance(3000);assert.deepEqual(json(app,'pack()'),saved);
});

test('offline edits stay in the browser draft and are retried',async()=>{
 let offline=true;
 const app=await harness({onPost:()=>{if(offline)throw new Error('offline')}});
 await app.press(app.lamp('play-right'),'ArrowLeft');await app.advance(300);
 assert.equal(app.posts.length,1);assert.equal(app.$('#draft-status').dataset.state,'error');
 assert.equal(app.storage.get('light-studio-grid-v3-pending'),'true');
 assert.deepEqual(JSON.parse(app.storage.get('light-studio-grid-v3')).devices[5].positionCm,{x:125,height:40,depth:20});
 offline=false;await app.advance(3000);await app.advance(300);
 assert.equal(app.posts.length,2);assert.deepEqual(app.posts[1].body.devices[5].positionCm,{x:125,height:40,depth:20});
 assert.equal(app.storage.has('light-studio-grid-v3-pending'),false);assert.equal(app.$('#draft-status').dataset.state,'saved');
});

test('the first load imports a browser draft when the server has none',async()=>{
 const draft=saved();draft.devices[0].positionCm={x:-10,height:60};
 const storage=new Map([['light-studio-grid-v3',JSON.stringify(draft)]]);
 const app=await harness({layout:null,storage});
 assert.equal(app.run('lamps[0].x'),-110);
 await app.advance(300);
 assert.equal(app.posts.length,1);assert.equal(app.posts[0].ifMatch,'""');
 assert.deepEqual(app.posts[0].body,canonical(draft));
 // With a server layout and no pending edits, the server wins over the draft.
 const again=await harness({layout:saved(),storage:new Map([['light-studio-grid-v3',JSON.stringify(draft)]])});
 await again.advance(1000);assert.equal(again.posts.length,0);assert.equal(again.run('lamps[0].x'),-80);
});

test('discovery is polled every 3 s only while the Lamps panel is open',async()=>{
 const app=await harness();
 await app.advance(10000);assert.equal(app.requests.discovery.length,0);
 await app.click(app.$('#list-toggle'));
 assert.equal(app.$('#lamp-panel').hidden,false);assert.equal(app.requests.discovery.length,1);
 await app.advance(2999);assert.equal(app.requests.discovery.length,1);
 await app.advance(1);assert.equal(app.requests.discovery.length,2);
 const panel=app.$('#lamp-panel');
 assert.match(panel.textContent,/Third <lamp>/);assert.ok(panel.querySelector('[data-place="'+discovered().id+'"]'));
 await app.press(app.document.body,'Escape');
 assert.equal(panel.hidden,true);
 await app.advance(10000);assert.equal(app.requests.discovery.length,2);
 await app.advance(1000);assert.equal(app.posts.length,0);
});

test('the Bridge card pairs the Hue bridge after its button is pressed, without keys in the page',async()=>{
 let state={state:'none'},polls=0;
 const app=await harness({hueBridge:(url,body)=>{
  if(url==='/api/hue-bridge/find')return {bridges:[{ip:'192.168.10.5',name:'Hue <Bridge>'}]};
  if(url==='/api/hue-bridge/pair'){assert.deepEqual(body,{ip:'192.168.10.5'});state={state:'pairing',name:'Hue <Bridge>',ip:'192.168.10.5',left:30};return state}
  if(url==='/api/hue-bridge'&&state.state==='pairing'&&++polls===2)state={state:'paired',name:'Hue <Bridge>',ip:'192.168.10.5',result:'paired'};
  return state}});
 await app.click(app.$('#bridge-toggle'));
 const panel=app.$('#bridge-card');
 assert.match(panel.textContent,/Hue bridgeConnect/);
 await app.click(panel.querySelector('[data-hue="find"]'));
 assert.match(panel.textContent,/^Hue bridgeHue <Bridge>192\.168\.10\.5Another address/);
 assert.equal(panel.querySelector('[data-hue-input]'),null,'no address field beside a found bridge');
 await app.click(panel.querySelector('[data-hue="type"]'));
 assert.equal(app.document.activeElement,panel.querySelector('[data-hue-input]'));
 await app.click(panel.querySelector('[data-hue-ip="192.168.10.5"]'));
 assert.match(panel.textContent,/press its round button\. You have one minute/);assert.ok(!app.requests.hue.some(r=>r.url.endsWith('/pair')),'the time starts after the owner confirms');
 await app.click(panel.querySelector('[data-hue="go"]'));
 assert.match(panel.textContent,/30Waiting for the button…/);
 await app.advance(1000);await app.advance(1000);
 assert.match(panel.textContent,/Hue bridgeConnectedChange/);
 await app.click(panel.querySelector('[data-hue="find"]'));
 assert.match(panel.textContent,/Another address/,'a paired bridge can be paired again');
 // Closing the card ends the search.
 await app.press(app.document.body,'Escape');await app.click(app.$('#bridge-toggle'));
 assert.match(panel.textContent,/Hue bridgeConnectedChange/);
});

test('a Hue bridge from the service configuration cannot be changed here',async()=>{
 const app=await harness({hueBridge:()=>({state:'configured'})});
 await app.click(app.$('#bridge-toggle'));
 const panel=app.$('#bridge-card');
 assert.match(panel.textContent,/Hue bridgeConnected/);
 assert.ok(!panel.querySelector('[data-hue]'));
});

test('a Hue bridge address is typed when none is found, and errors stay readable',async()=>{
 const app=await harness({hueBridge:(url,body)=>{
  if(url==='/api/hue-bridge/find')return {bridges:[]};
  if(url==='/api/hue-bridge/pair')return body.ip==='192.168.10.9'?{status:409,body:{reason:'other_bridge'}}:{status:503,body:{}};
  return {state:'none',...(url==='/api/hue-bridge'?{}:{})}}});
 await app.click(app.$('#bridge-toggle'));
 const panel=app.$('#bridge-card');
 await app.click(panel.querySelector('[data-hue="find"]'));
 assert.match(panel.textContent,/None found on this network/);
 const input=panel.querySelector('[data-hue-input]');
 input.value='192.168.10.7';app.dispatch(input,'input');
 await app.press(input,'Enter');await app.click(panel.querySelector('[data-hue="go"]'));
 assert.match(panel.textContent,/No Hue bridge answers at this address\./);
 const again=panel.querySelector('[data-hue-input]');
 again.value='192.168.10.9';app.dispatch(again,'input');
 await app.click(panel.querySelector('[data-hue="address"]'));await app.click(panel.querySelector('[data-hue="go"]'));
 assert.match(panel.textContent,/Another Hue bridge has connected lamps\. Remove them first\./);
 assert.deepEqual(app.requests.hue.filter(r=>r.url==='/api/hue-bridge/pair').map(r=>r.body.ip),['192.168.10.7','192.168.10.9']);
 await app.click(panel.querySelector('[data-hue="close"]'));
 assert.ok(panel.querySelector('[data-hue="find"]'));
});

test('Found shows unavailable lamps after the lamps that can be placed, with their reason, and hides placed ones',async()=>{
 const id=n=>'device-'+String(n).repeat(32);
 const devices=[discovered({id:id(1),name:'Gone',online:false}),discovered({id:id(2),name:'Odd',supported:false,shape:null,zones:null}),
  discovered({id:id(3),name:'Twin',ambiguous:true}),discovered({id:id(4),name:'Role',layout_id:'govee-left'}),discovered({id:id(5),name:'Placed'})];
 const remote=saved();remote.devices.push({id:id(5),name:'Placed',model:'H6076',shape:'floor',zones:7,scale:80,positionCm:{x:200,height:60}});
 const app=await harness({layout:remote,discovery:{connected:true,devices,providers:{}}});
 await app.click(app.$('#list-toggle'));
 const rows=[...app.$('#lamp-panel').querySelectorAll('.lp-row.found')].map(r=>r.textContent);
 // Unsupported devices (plugs and other kinds) are not listed at all.
 assert.deepEqual(rows,['GoneH6076 · 7 zonesOffline','TwinH6076 · 7 zonesAddress is ambiguous'],'closest to usable first');
 assert.doesNotMatch(app.$('#lamp-panel').textContent,/Odd|Unsupported/);
 assert.equal(app.$('#lamp-panel').querySelectorAll('[data-place]').length,0);
 const down=await harness({discovery:new Error('down')});await down.click(down.$('#list-toggle'));
 assert.match(down.$('#lamp-panel').textContent,/Lamp search is unavailable/);
});

test('valid saved positions far from the desk load unchanged and widen the room',async()=>{
 const remote=saved();remote.devices[0].positionCm={x:-200,height:300};remote.devices[3].positionCm={x:400,height:300};
 const app=await harness({layout:remote,syncBox:fakeBox(BOX).api});await app.advance(1000);
 assert.deepEqual(json(app,"lamps.filter(l=>['govee-left','play-left'].includes(l.id)).map(l=>[l.x,l.h])"),[[-300,240],[300,300]]);
 const [left,,width]=app.stage.getAttribute('viewBox').split(' ').map(Number);
 assert.ok(left<=500-300*3.3&&left+width>=500+300*3.3,'both lamps are inside the room view');
 await startSync(app);await stopSync(app);await app.advance(300);
 assert.equal(app.posts.length,0,'loading and viewing never rewrite positions');
 app.lamp('play-center').focus();await app.press(app.lamp('play-center'),'ArrowRight');await app.advance(300);
 const body=app.posts.at(-1).body;
 assert.deepEqual(body.devices[4].positionCm,{x:105,height:40,depth:20});
 assert.deepEqual(body.devices[0].positionCm,{x:-200,height:300,depth:30},'another edit keeps the far lamp');
 assert.deepEqual(body.devices[3].positionCm,{x:400,height:300,depth:30});
});

test('placing a found lamp adds a configuration-only device row with its canonical fields',async()=>{
 const app=await harness({live:liveOk({lamps:{'govee-left':lit([[255,0,0]])}}),lights:()=>({status:200,body:{accepted:true,restarting:true}})});
 await app.click(app.$('#list-toggle'));
 await app.click(app.$('#lamp-panel').querySelector('[data-place]'));
 assert.equal(app.$('#lamp-panel').hidden,true);assert.ok(app.$('#app').classList.contains('placing'));
 assert.match(app.$('#placement-hint').textContent,/Click in the room to place Third <lamp>/);
 app.dispatch(app.stage,'pointerdown',{clientX:500+100*3.3,clientY:600});await app.settle();
 assert.ok(!app.$('#app').classList.contains('placing'));
 await app.advance(300);
 const row=app.posts.at(-1).body.devices.at(-1);
 // The click is on the wall: the floor lamp stands at the wall under it.
 assert.deepEqual(row,{id:discovered().id,scale:80,sceneScale:80,positionCm:{x:200,height:60,depth:0},orientation:'horizontal',shape:'floor',name:'Third <lamp>',model:'H6076',zones:7});
 const placed=app.lamp(discovered().id);
 assert.equal(placed.querySelector('[data-sync-power]').getAttribute('opacity'),'0','not connected rows stay neutral');
 await app.click(app.$('#list-toggle'));
 assert.match(app.$('#lamp-panel').querySelector('[data-list-lamp="'+discovered().id+'"]').textContent,/Connecting…/,'the lamp connects at once');
 assert.equal(app.$('#lamp-panel').querySelector('[data-place]'),null);
});

// ---------------------------------------------------------- lamp types --
const TYPE_IDS=['floor','uplighter','floor-shade','table','strip','bar','bulb','spot','pendant','ceiling','wall','panels','string','other'];
test('the type vocabulary comes from discovery, with the built-in copy until it answers',async()=>{
 const types=JSON.parse(fs.readFileSync(path.join(__dirname,'../lights_can_communicate_v2_core/lamp_types.py'),'utf8').match(/^TYPES = (\{[\s\S]*?\n\})/m)[1].replace(/#.*$/gm,'').replace(/None/g,'null').replace(/,(\s*\})/g,'$1'));
 const served={...types,lantern:{mount:'wall',height_cm:40,width_cm:20,lens_cm:0}};
 const app=await harness({discovery:{connected:true,devices:[discovered()],providers:{},types:served}});
 assert.deepEqual(json(app,'SHAPES'),TYPE_IDS,'the copy before discovery answers');
 assert.deepEqual(json(app,'TYPE_FALLBACK'),types,'the copy is the core vocabulary');
 await app.click(app.$('#list-toggle'));
 assert.deepEqual(json(app,'SHAPES'),[...TYPE_IDS,'lantern'],'the served vocabulary');
 assert.equal(json(app,"typeLabel('lantern')"),'Lantern');
 assert.equal(json(app,"typeLabel('floor-shade')"),'Floor lamp with shade');
 // A malformed answer keeps what the page has.
 assert.equal(json(app,"takeTypes({floor:{mount:'roof',height_cm:1,width_cm:1,lens_cm:0}})"),false);
 assert.equal(json(app,"takeTypes([])"),false);
 assert.equal(json(app,'SHAPES.length'),15);
 // A vocabulary without 'other' still has it.
 assert.equal(json(app,"takeTypes({floor:"+JSON.stringify(types.floor)+"})&&SHAPES.join()"),'floor,other');
});

test('a layout type the page does not know loads as Other and draws a placeholder',async()=>{
 const id='device-'+'e'.repeat(32);
 const remote=saved();remote.devices.push({id,name:'Odd light',model:'X9',shape:'spaceship',zones:1,scale:80,positionCm:{x:150,height:90}});
 const app=await harness({layout:remote});await app.advance(100);
 const lamp=json(app,"(l=>({shape:l.shape,form:l.form,h:l.h}))(lamps.find(l=>l.id==='"+id+"'))");
 assert.deepEqual(lamp,{shape:'other',form:'lamp',h:90});
 assert.ok(app.lamp(id),'it is drawn');
 assert.ok(app.lamp(id).querySelector('rect.lens-off'),'a neutral placeholder with a lens');
 assert.equal(app.lamp(id).querySelectorAll('[id="lens-'+id+'"] stop').length,3,'one colour');
});

test('a found lamp without a type asks for one before it is placed',async()=>{
 const lamp=discovered({id:'device-'+'7'.repeat(32),name:'Corner uplighter',model:'H60B9',shape:null,zones:1,height_cm:null});
 const app=await harness({discovery:{connected:true,devices:[lamp],providers:{}},lights:acceptLight});
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-place="'+lamp.id+'"]'));
 assert.ok(!app.$('#app').classList.contains('placing'),'no placement without a type');
 assert.equal(panel.hidden,false);
 assert.match(panel.querySelector('h2').textContent,/What kind of lamp is this\?/);
 assert.match(panel.textContent,/Corner uplighter/);
 const labels=[...panel.querySelectorAll('[data-type-pick]')].map(b=>b.textContent);
 assert.deepEqual(labels,['Floor lamp','Uplighter floor lamp','Floor lamp with shade','Table lamp','Light strip','Light bar','Bulb','Spotlight','Pendant','Ceiling light','Wall light','Panels','String lights','Other']);
 // Back returns to the list; the lamp is still found.
 await app.click(panel.querySelector('[data-type-back]'));
 assert.equal(panel.querySelector('[data-type-pick]'),null);assert.ok(panel.querySelector('[data-place="'+lamp.id+'"]'));
 await app.click(panel.querySelector('[data-place="'+lamp.id+'"]'));
 await app.click(panel.querySelector('[data-type-pick="uplighter"]'));
 assert.ok(app.$('#app').classList.contains('placing'));assert.equal(panel.hidden,true);
 // A floor light stands on the floor wherever the pointer is on the wall.
 app.dispatch(app.stage,'pointerdown',{clientX:500+100*3.3,clientY:600});await app.settle();await app.advance(300);
 const row=app.posts.at(-1).body.devices.at(-1);
 assert.deepEqual([row.id,row.shape,row.zones,row.positionCm],[lamp.id,'uplighter',1,{x:200,height:60,depth:0}],'saved with the chosen type, its base on the floor');
 const placed=json(app,"(l=>({form:l.form,h:l.h,sample:sampleHeight(l)}))(lamps.find(l=>l.id==='"+lamp.id+"'))");
 assert.deepEqual(placed,{form:'lamp',h:0,sample:166},'Sync samples its lens above the base');
 assert.ok(app.lamp(lamp.id).querySelector('ellipse.lens-off'),'drawn as a floor lamp with a head that lights up');
});

test('the Type row changes a lamp type, places it by its mount and saves with undo',async()=>{
 const id='device-'+'8'.repeat(32);
 const remote=saved();remote.devices.push({id,name:'Desk light',model:'X2',shape:'bar',zones:1,scale:80,positionCm:{x:100,height:90,depth:30}});
 const app=await harness({layout:remote});await app.advance(100);
 const open=async()=>{app.run('select("'+id+'")');await app.settle();app.dispatch(app.stage.querySelector('.chip-main'),'pointerdown');await app.settle()};
 await open();
 const menu=app.$('#object-menu'),row=menu.querySelector('[data-menu="type"]');
 assert.ok(row&&!row.disabled);assert.match(row.textContent,/TypeLight bar/);
 await app.click(row);await app.advance(20);
 assert.match(menu.textContent,/What kind of lamp is this\?/);
 assert.equal(menu.querySelectorAll('[data-menu^="type-to-"]').length,14);
 assert.equal(menu.querySelector('[data-menu="type-to-bar"]').getAttribute('aria-pressed'),'true','the current type is marked');
 const lamp=()=>json(app,"(l=>({shape:l.shape,form:l.form,h:l.h}))(lamps.find(l=>l.id==='"+id+"'))");
 const saved1=()=>app.posts.at(-1).body.devices.find(d=>d.id===id);
 // A table lamp stands on the desk top under it.
 await app.click(menu.querySelector('[data-menu="type-to-table"]'));await app.advance(300);
 assert.deepEqual(lamp(),{shape:'table',form:'table',h:85});
 assert.deepEqual([saved1().shape,saved1().positionCm.height],['table',85]);
 // A floor lamp with a shade stands on the floor: its anchor is 60 cm above its base.
 await open();await app.click(app.$('#object-menu').querySelector('[data-menu="type"]'));await app.advance(20);
 await app.click(app.$('#object-menu').querySelector('[data-menu="type-to-floor-shade"]'));await app.advance(300);
 assert.deepEqual(lamp(),{shape:'floor-shade',form:'lamp',h:0});
 assert.deepEqual([saved1().shape,saved1().positionCm.height],['floor-shade',60]);
 // A pendant hangs under the ceiling.
 await open();await app.click(app.$('#object-menu').querySelector('[data-menu="type"]'));await app.advance(20);
 await app.click(app.$('#object-menu').querySelector('[data-menu="type-to-pendant"]'));await app.advance(300);
 assert.deepEqual(lamp(),{shape:'pendant',form:'lamp',h:285});
 assert.match(app.$('#toast').textContent,/Type: Pendant/);
 // Each change is one undo step.
 await app.click(app.$('#undo'));await app.advance(300);
 assert.deepEqual(lamp(),{shape:'floor-shade',form:'lamp',h:0});assert.equal(saved1().shape,'floor-shade');
 await app.click(app.$('#undo'));await app.click(app.$('#undo'));await app.advance(300);
 assert.deepEqual(lamp(),{shape:'bar',form:'bar',h:90});assert.equal(saved1().shape,'bar');
 await app.click(app.$('#redo'));await app.advance(300);
 assert.deepEqual(lamp(),{shape:'table',form:'table',h:85});
});

test('the type list closes and says why when its lamp can no longer be added',async()=>{
 const lamp=discovered({id:'device-'+'7'.repeat(32),name:'Corner',model:'H60B9',shape:null,zones:1});
 let answer={connected:true,devices:[lamp],providers:{}};
 const app=await harness({discovery:()=>answer});
 await app.click(app.$('#list-toggle'));const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-place="'+lamp.id+'"]'));assert.ok(panel.querySelector('[data-type-pick]'));
 answer={...answer,devices:[{...lamp,blocked:'ambiguous',ambiguous:true,selectable:false}]};await app.advance(3000);
 assert.equal(panel.querySelector('[data-type-pick]'),null);
 assert.match(app.$('#toast').textContent,/Corner cannot be added now · Address is ambiguous/);
 answer={...answer,devices:[lamp]};await app.advance(3000);
 await app.click(panel.querySelector('[data-place="'+lamp.id+'"]'));
 answer=new Error('down');await app.advance(3000);
 assert.equal(panel.querySelector('[data-type-pick]'),null);
 assert.match(app.$('#toast').textContent,/Corner cannot be added now · Lamp search is unavailable/);
});

test('a new type keeps the light where it was when its mount allows',async()=>{
 const id='device-'+'6'.repeat(32);
 const remote=saved();remote.devices.push({id,name:'Tall light',model:'X3',shape:'uplighter',zones:1,scale:80,positionCm:{x:250,height:60,depth:30}});
 const app=await harness({layout:remote});await app.advance(100);
 const lamp=()=>json(app,"(l=>({shape:l.shape,h:l.h,light:sampleHeight(l)}))(lamps.find(l=>l.id==='"+id+"'))");
 const type=shape=>app.run("setLampType(lamps.find(l=>l.id==='"+id+"'),'"+shape+"')");
 assert.deepEqual(lamp(),{shape:'uplighter',h:0,light:166});
 // A bulb hangs where the uplighter's light was, below the highest free height.
 type('bulb');assert.deepEqual(lamp(),{shape:'bulb',h:165,light:165});
 // A floor column stays on the floor: its light is at its own lens.
 type('floor');assert.deepEqual(lamp(),{shape:'floor',h:0,light:70});
 // A wall light takes the column's light height; a table lamp snaps to the floor under it here.
 type('wall');assert.deepEqual(lamp(),{shape:'wall',h:70,light:70});
 type('table');assert.deepEqual(lamp(),{shape:'table',h:0,light:17});
 // Back from a table lamp the light is 17 cm above the floor, within the clamps.
 type('spot');assert.deepEqual(lamp(),{shape:'spot',h:15,light:15});
 await app.advance(300);const row=app.posts.at(-1).body.devices.find(d=>d.id===id);
 assert.deepEqual([row.shape,row.positionCm.height],['spot',15]);
});

test('a floor column with one zone draws and samples one colour; the H6076 keeps seven',async()=>{
 const one='device-'+'9'.repeat(32),seven=discovered().id;
 const remote=saved();
 remote.devices.push({id:one,name:'Signe',model:'',shape:'floor',zones:1,scale:80,positionCm:{x:150,height:60}});
 remote.devices.push({id:seven,name:'Third <lamp>',model:'H6076',shape:'floor',zones:7,scale:80,positionCm:{x:250,height:60}});
 const app=await harness({layout:remote});await app.advance(100);
 assert.equal(app.lamp(one).querySelectorAll('[id="lens-'+one+'"] stop').length,3,'one colour along the column');
 assert.equal(app.lamp(one).querySelector('[id="wash-'+one+'"]'),null,'one wall light');
 assert.equal(app.lamp(seven).querySelectorAll('[id="lens-'+seven+'"] stop').length,14,'seven segments');
 app.run("for(const l of lamps)if(l.id==='"+one+"'||l.id==='"+seven+"')l.unbound=false");
 assert.equal(app.run("syncProjection(lamps.find(l=>l.id==='"+one+"')).length"),1,'Sync samples it once');
 assert.equal(app.run("zoneHeight(lamps.find(l=>l.id==='"+one+"'),0)"),70,'at its lens, 70 cm above the base');
 assert.equal(app.run("syncProjection(lamps.find(l=>l.id==='"+seven+"')).length"),7);
 assert.equal(app.run('syncProjection(lamps[0]).length'),7,'the Govee role lamps keep their segments');
});

test('found lights that cannot be added are greyed with the reason; a light without a model shows its zones alone',async()=>{
 const id=n=>'device-'+String(n).repeat(32);
 const devices=[discovered({id:id(1),name:'White bulb',provider:'hue',model:'LWB010',shape:'bulb',zones:1,blocked:'white_only',selectable:false}),
  discovered({id:id(2),name:'Twin',blocked:'ambiguous',ambiguous:true,selectable:false}),
  discovered({id:id(3),name:'No model',provider:'hue',model:'',shape:'bulb',zones:1})];
 const app=await harness({discovery:{connected:true,devices,providers:{}}});
 await app.click(app.$('#list-toggle'));
 const rows=[...app.$('#lamp-panel').querySelectorAll('.lp-row.found')];
 assert.deepEqual(rows.map(r=>r.textContent),['No model1 zone','White bulbLWB010 · 1 zoneWhite only','TwinH6076 · 7 zonesAddress is ambiguous']);
 assert.deepEqual(rows.map(r=>r.classList.contains('unavailable')),[false,true,true]);
 assert.deepEqual([...app.$('#lamp-panel').querySelectorAll('[data-place]')].map(b=>b.dataset.place),[id(3)],'only the addable light');
 assert.equal(app.run("beginPlacement('"+id(1)+"');!!pendingDevice"),false,'a blocked light cannot be placed');
 assert.equal(app.run("lampInfo({model:'',zones:3})"),'3 zones');
});

test('a table lamp stands on the desk by default, keeps its shape and draws a shade',async()=>{
 const table=discovered({model:'H6022',shape:'table',zones:1,height_cm:26,width_cm:16,name:'Bedroom Lamp'});
 const app=await harness({discovery:{connected:true,devices:[table],providers:{govee:'ready',hue:'ready'}},lights:acceptLight});
 await app.click(app.$('#list-toggle'));
 const found=app.$('#lamp-panel').querySelector('[data-place]');
 assert.ok(found,'a table lamp can be placed');
 assert.ok(!found.closest('.lp-row').classList.contains('unavailable'));
 await app.click(found);
 const ghost=app.$('#placement-ghost');
 assert.equal(json(app,"lampFrame({form:'table',x:0,h:0}).bottom-lampFrame({form:'table',x:0,h:0}).ref"),6);
 assert.ok(ghost.querySelector('.table-glass'),'the ghost is a table lamp');
 // The foot snaps to the top under it nearest to the click: here the floor under the desk, at the wall.
 app.dispatch(app.stage,'pointerdown',{clientX:500+40*3.3,clientY:740});await app.settle();
 await app.advance(300);
 const row=app.posts.at(-1).body.devices.at(-1);
 assert.deepEqual([row.shape,row.zones,row.positionCm],['table',1,{x:140,height:0,depth:0}]);
 app.run('render()');assert.equal(json(app,"lamps.find(l=>l.id==='"+table.id+"').h"),0,'it stays under the desk');
 const lamp=app.lamp(table.id);
 assert.ok(lamp.querySelector('path.lens-off.solid'),'an unlit shade is black');
 assert.equal(json(app,"lamps.find(l=>l.id==='"+table.id+"').form"),'table','a table lamp never wraps the monitor');
 assert.equal(json(app,"sampleHeight(lamps.find(l=>l.id==='"+table.id+"'))"),17,'Sync samples its shade');
});
test('removing asks inline, keeps the place, and Found returns the lamp',async()=>{
 // A migrated lamp leaves the core when it is removed and joins it again when it returns.
 const calls=[],device='device-'+'b'.repeat(32);
 let lights=['govee-left','govee-right','hue-monitor','play-left','play-center','play-right'].map(id=>enrolledRow(id,{migrated:true}));
 const found=discovered({id:device,name:'Hue Play',provider:'hue',layout_id:'play-center'});
 const app=await harness({live:()=>liveOk({lights}),discovery:{connected:true,devices:[found],providers:{govee:'ready',hue:'ready'}},
  lights:(url,body)=>{calls.push([url,body]);return {status:200,body:{accepted:true,restarting:true,...(url.endsWith('enroll')?{id:'play-center'}:{})}}}});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="play-center"]'));
 assert.match(panel.querySelector('.lp-row.confirm').textContent,/Remove Hue Play Center\?/);
 await app.click(panel.querySelector('[data-remove-cancel]'));
 assert.equal(panel.querySelector('.lp-row.confirm'),null);await app.advance(300);assert.equal(app.posts.length,0);assert.deepEqual(calls,[]);
 await app.click(panel.querySelector('[data-remove="play-center"]'));
 await app.click(panel.querySelector('[data-remove-ok="play-center"]'));
 assert.deepEqual(calls,[['/api/lights/remove',{id:'play-center'}]]);
 lights=lights.filter(r=>r.id!=='play-center');await app.advance(1500);
 assert.deepEqual(app.posts.at(-1).body.devices[4],{id:'play-center',scale:50,sceneScale:50,positionCm:{x:100,height:40,depth:20},orientation:'horizontal',enabled:false});
 assert.equal(app.lamp('play-center'),null);assert.equal(app.$('#count').textContent,'5');
 assert.equal(app.$('#toast').textContent,'Removed Hue Play Center');
 await app.click(app.$('#list-toggle'));
 await app.click(app.$('#lamp-panel').querySelector('[data-restore="play-center"]'));
 assert.deepEqual(calls.at(-1),['/api/lights/enroll',{id:device,room:'room-00000001',placed:true}],'it returns through the found device');
 lights=[...lights,enrolledRow('play-center',{migrated:true})];await app.advance(1500);
 assert.equal(app.posts.at(-1).body.devices[4].enabled,undefined);assert.ok(app.lamp('play-center'));
 assert.equal(app.run('lamps.find(l=>l.id==="play-center").unbound'),false);
 assert.equal(app.$('#toast').textContent,'Added Hue Play Center');
});

test('removing a placed found lamp that is not connected deletes its row so the slot is free again',async()=>{
 // The core lists its lights without it and cannot take it when the page opens: removing
 // it disconnects nothing.
 const remote=saved(),calls=[];remote.devices.push({id:discovered().id,scale:80,positionCm:{x:200,height:60},orientation:'horizontal',shape:'floor',name:'Third <lamp>',model:'H6076',zones:7});
 const app=await harness({layout:remote,live:liveOk({lights:[]}),discovery:{connected:true,devices:[discovered({layout_id:null})],providers:{govee:'ready',hue:'ready'}},lights:(url,body)=>{calls.push([url,body]);return {status:503,body:{accepted:false}}}});
 await act(app);await app.advance(100);
 assert.deepEqual(calls,[['/api/lights/enroll',{id:discovered().id,room:'room-00000001'}]],'tried once at the first action');
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+discovered().id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+discovered().id+'"]'));
 await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices.length,6,'the optional row is gone');
 assert.match(app.$('#toast').textContent,/Third <lamp> removed/);
 assert.equal(calls.length,1,'nothing is disconnected');
 assert.equal(app.lamp(discovered().id),null);
 await app.click(app.$('#list-toggle'));
 assert.ok(app.$('#lamp-panel').querySelector('[data-place="'+discovered().id+'"]'),'the lamp is back in Found');
 assert.equal(app.$('#lamp-panel').querySelector('[data-restore="'+discovered().id+'"]'),null);
});

test('the lamp card closes from its corner button',async()=>{
 const app=await harness({layout:flat()});
 app.dispatch(app.lamp('play-right').querySelector('.hit'),'pointerdown',{clientX:599,clientY:608});app.dispatch(app.stage,'pointerup');await app.settle();
 const more=app.stage.querySelector('[data-chip-action="more"]');
 app.dispatch(more,'pointerdown');await app.settle();
 const menu=app.$('#object-menu'),close=menu.querySelector('.card-head [data-menu="close"]');
 assert.ok(close,'the card has a close button');assert.equal(close.getAttribute('aria-label'),'Close');
 await app.click(close);await app.advance(300);
 assert.equal(app.run('menuOpen'),false);assert.equal(menu.hidden,true);
 assert.equal(app.run('selected'),'play-right','closing the card keeps the lamp selected');
});

test('the lamp card removes with a confirmation and sets Own light during Sync',async()=>{
 const calls=[];let lights=['govee-left','govee-right','hue-monitor','play-left','play-center','play-right'].map(id=>({id,provider:'hue',migrated:true}));
 const app=await harness({layout:flat(),live:()=>liveOk({lights}),lights:(url,body)=>{calls.push([url,body]);return acceptLight()}});
 app.dispatch(app.lamp('play-right').querySelector('.hit'),'pointerdown',{clientX:599,clientY:608});app.dispatch(app.stage,'pointerup');await app.settle();
 assert.equal(app.run('selected'),'play-right');
 const more=app.stage.querySelector('[data-chip-action="more"]');assert.ok(more);
 app.dispatch(more,'pointerdown');await app.settle();
 const menu=app.$('#object-menu');assert.equal(menu.hidden,false);
 assert.equal(menu.querySelector('.card-name').readOnly,false,'desk lamps can be renamed');
 assert.equal(menu.querySelector('[data-menu="blink"]').disabled,false,'a connected lamp can blink');
 assert.ok(menu.querySelector('[data-menu="role-off"]'),'role lamps can be switched off during Sync');
 assert.equal(menu.querySelectorAll('.seg button').length,3,'Sync, Own light and Off');
 await app.click(menu.querySelector('[data-menu="role-own"]'));
 await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices[5].syncRole,'own');
 assert.equal(app.$('#object-menu').querySelector('[data-menu="role-own"]').getAttribute('aria-pressed'),'true');
 await app.click(app.$('#object-menu').querySelector('[data-menu="role-sync"]'));await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices[5].syncRole,undefined);
 await app.click(app.$('#object-menu').querySelector('[data-menu="remove"]'));
 assert.match(app.$('#object-menu').querySelector('.confirm').textContent,/Remove Hue Play Right\?/);
 await app.click(app.$('#object-menu').querySelector('[data-menu="remove-ok"]'));await app.advance(300);
 assert.deepEqual(calls,[['/api/lights/remove',{id:'play-right'}]],'a connected lamp is disconnected');
 lights=lights.filter(r=>r.id!=='play-right');await app.advance(1500);
 assert.equal(app.posts.at(-1).body.devices[5].enabled,false);
});

test('Own light is shown in Sync view and device rows cannot change their Sync role',async()=>{
 const remote=saved();remote.devices[3].syncRole='own';
 remote.devices.push({id:discovered().id,name:'Third <lamp>',model:'H6076',shape:'floor',zones:7,scale:45,positionCm:{x:150,height:60}});
 const app=await harness({layout:remote,syncBox:syncingBox()});
 assert.equal(app.run('mode'),'sync','the page shows the Sync view while the Sync Box syncs');
 app.run('select("play-left")');await app.settle();
 assert.match(app.stage.querySelector('.obj-chip').textContent,/own light/);
 app.run('select("'+discovered().id+'")');await app.settle();
 app.dispatch(app.stage.querySelector('[data-chip-action="more"]'),'pointerdown');await app.settle();
 assert.ok([...app.$('#object-menu').querySelectorAll('.seg button')].every(b=>b.disabled));
 assert.match(app.stage.querySelector('.obj-chip').textContent,/not connected/);
 await app.advance(1000);assert.equal(app.posts.length,0);
});

test('live polling: 50 ms after each answer, 1000 ms deadline, 1500 ms freshness, paused while hidden',async()=>{
 let hang=false;
 const app=await harness({live:()=>hang?new Promise(()=>{}):liveOk()});
 assert.deepEqual(app.requests.live,[0]);
 await app.advance(49);assert.equal(app.requests.live.length,1);
 await app.advance(1);assert.deepEqual(app.requests.live,[0,50]);
 await app.advance(100);assert.deepEqual(app.requests.live,[0,50,100,150]);
 hang=true;await app.advance(50);assert.equal(app.requests.live.at(-1),200);
 assert.equal(app.$('#sync-status span').textContent,'Syncing');
 await app.advance(999);assert.equal(app.requests.live.length,5);
 await app.advance(1);assert.equal(app.$('#sync-status span').textContent,'Sync status unknown');
 await app.advance(50);assert.equal(app.requests.live.at(-1),1250);
 await app.visible(false);const count=app.requests.live.length;
 await app.advance(5000);assert.equal(app.requests.live.length,count);
 hang=false;await app.visible(true);assert.equal(app.requests.live.length,count+1);
 assert.equal(app.$('#sync-status span').textContent,'Syncing');
 const hiddenStart=await harness({hidden:true});await hiddenStart.advance(3000);assert.equal(hiddenStart.requests.live.length,0);
});

test('a fresh answer expires after 1500 ms even when the next poll is delayed',async()=>{
 const app=await harness();
 assert.equal(app.$('#sync-status span').textContent,'Syncing');
 // A throttled background timer: the next poll does not run, the freshness guard still does.
 for(const [id,timer] of app.timers)if(timer.delay===50)app.timers.delete(id);
 await app.advance(1499);assert.equal(app.$('#sync-status span').textContent,'Syncing');
 await app.advance(1);assert.equal(app.$('#sync-status span').textContent,'Sync status unknown');
 assert.equal(app.requests.live.length,1);
});

test('Sync states map to short labels and unknown reasons stay readable',async()=>{
 const cases=[
  [{state:'active',reason:'frames_received'},'Syncing','ok'],
  [{state:'waiting',reason:'grace_elapsed'},'Waiting for frames','wait'],
  [{state:'waiting',reason:'source_timeout'},'Waiting for frames','wait'],
  [{state:'waiting',reason:'dtls_closed'},'Waiting for frames','wait'],
  [{state:'waiting',reason:'native_unavailable'},'Hue not responding','wait'],
  [{state:'foreign',reason:'unknown'},'Hue busy','bad'],
  [{state:'off',reason:'explicit_stop'},'Not syncing','idle'],
  [{state:'unknown',reason:'source_reconnected'},'Sync status unknown','unknown'],
  [{state:'brand-new-state',reason:{}},'Sync status unknown','unknown'],
  [undefined,'Sync status unknown','unknown']
 ];
 for(const [sync,label,level] of cases){
  const app=await harness({live:liveOk({sync})});
  assert.equal(app.$('#sync-status span').textContent,label,JSON.stringify(sync));
  assert.equal(app.$('#sync-status').dataset.level,level);
 }
 const paused=await harness({live:{version:1,connected:false,mode:'paused',sync:{state:'paused'},lamps:{}}});
 assert.equal(paused.$('#sync-status span').textContent,'Not syncing');
 const disconnected=await harness({live:{version:1,connected:false,mode:'unknown',sync:{state:'unknown'},lamps:{}}});
 assert.equal(disconnected.$('#sync-status span').textContent,'Sync status unknown');
});

test('blockers name the lamp, badge it, and the pill selects it',async()=>{
 const app=await harness({live:liveOk({sync:{state:'active',reason:'frames_received',blockers:[{role:'govee-left',code:'native_stale'}]},lamps:{'govee-left':lit(Array(7).fill([255,0,0]))}})});
 assert.equal(app.$('#sync-status span').textContent,'Govee Left not responding');
 const badge=app.lamp('govee-left').querySelector('[data-badge]');
 assert.equal(badge.getAttribute('visibility'),'visible');assert.equal(badge.dataset.tooltip,'Not responding');
 assert.ok(!badge.classList.contains('off'),'a fault shows "!"');
 assert.equal(app.lamp('govee-left').querySelector('[data-sync-power]').getAttribute('opacity'),'0');
 await app.click(app.$('#sync-status'));assert.equal(app.run('selected'),'govee-left');
 const many=await harness({live:liveOk({sync:{state:'active',blockers:[{role:'play-left',code:'native_stale'},{role:'hue-monitor',code:'color_fenced'},{role:'nobody',code:'x'},{role:'govee-right',code:'future_code'}]}})});
 assert.equal(many.$('#sync-status span').textContent,'3 lamps not lit');
 assert.equal(many.lamp('govee-right').querySelector('[data-badge]').dataset.tooltip,'Not ready');
});

test('live colours repaint existing nodes without rebuilding the room or saving',async()=>{
 let answer=liveOk({lamps:{'play-left':lit([[255,0,0]]),'govee-left':lit([[0,0,255],[0,0,255],[0,0,255],[0,255,0],[0,255,0],[0,255,0],[255,255,255]]),
  'hue-monitor':lit(Array.from({length:9},(_,i)=>[i*20,0,0])),'play-center':lit([[9,9,9]],{on:false}),'play-right':lit([[9,9,9]],{stale:true}),'govee-right':lit(Array(7).fill([1,2,3]),{included:false})}});
 const unverified=liveOk({lamps:{'play-left':lit([[255,0,0]],{source:'unknown'})}});
 const app=await harness({live:()=>answer,syncBox:syncingBox()});
 assert.equal(app.run('mode'),'sync');
 const writes=app.stage.writes,node=app.lamp('play-left');
 assert.equal(node.querySelector('[data-beam]').style.getPropertyValue('--beam'),'#ff0000');
 assert.equal(node.querySelector('[data-sync-power]').getAttribute('opacity'),'1');
 const floorStops=[...app.lamp('govee-left').querySelectorAll('[id="lens-govee-left"] stop')].map(s=>s.getAttribute('stop-color'));
 assert.equal(floorStops[0],'#ffffff');assert.equal(floorStops.at(-1),'#0000ff','zones run bottom to top');
 const washStops=[...app.lamp('govee-left').querySelectorAll('[id="wash-govee-left"] stop')].map(s=>s.getAttribute('stop-color'));
 assert.deepEqual(washStops,['#0000ff','#0000ff','#0000ff','#00ff00','#00ff00','#00ff00','#ffffff'],'the wall next to each zone takes its colour, foot first');
 for(const id of ['play-center','play-right','govee-right'])assert.equal(app.lamp(id).querySelector('[data-sync-power]').getAttribute('opacity'),'0',id);
 assert.equal(app.stage.querySelector('[data-screen-demo]').getAttribute('opacity'),'0','the live picture carries no demo label');
 answer=liveOk({lamps:{'play-left':lit([[0,128,0]])}});
 await app.advance(200);
 assert.equal(node.querySelector('[data-beam]').style.getPropertyValue('--beam'),'#00ff00');
 assert.equal(app.stage.querySelector('[data-wash-for="play-left"]').style.getPropertyValue('--beam'),'#00ff00');
 assert.equal(app.lamp('govee-left').querySelector('[data-sync-power]').getAttribute('opacity'),'0');
 assert.equal(app.stage.querySelector('[data-screen-demo]').getAttribute('opacity'),'1','without strip colours the screen shows the labelled demo picture');
 assert.equal(app.stage.writes,writes,'the stage markup was not rebuilt');
 assert.equal(app.lamp('play-left'),node);
 answer=liveOk({sync:{state:'off'},lamps:{'play-left':lit([[0,128,0]],{source:'scene-output'})}});
 await app.advance(200);
 assert.equal(app.$('#sync-status span').textContent,'Waiting for frames','the box syncs, the adapter has stopped');
 assert.equal(node.querySelector('[data-sync-power]').getAttribute('opacity'),app.run('opacityText(lampLevel(demoColors(lamps.find(l=>l.id==="play-left"))))'),'the Sync view previews the demo picture instead of the scene');
 assert.equal(app.stage.writes,writes);
 answer=unverified;await app.advance(200);
 assert.equal(node.querySelector('[data-sync-power]').getAttribute('opacity'),'0','colours without a verified output source are not light');
 await app.advance(2000);assert.equal(app.posts.length,0);
});

test('a lamp outside Sync shows its own scene, never Sync output',async()=>{
 const outside=source=>liveOk({sync:{state:'active'},lamps:{'govee-right':lit(Array(7).fill([0,0,255]),{included:false,source})}});
 let answer=outside('scene-output');
 const app=await harness({live:()=>answer});
 const power=()=>app.lamp('govee-right').querySelector('[data-sync-power]').getAttribute('opacity');
 assert.equal(power(),'1','another room keeps its live scene colours');
 answer=outside('sync-output');await app.advance(200);
 assert.equal(power(),'0','Sync output is not shown for a lamp outside Sync');
});

test('a selected lamp shows rays in the hue of its emitted zones',async()=>{
 const hues=['#ff0000','#00ff00','#0000ff','#ffff00','#00ffff','#ff00ff','#ffffff'];
 const app=await harness({live:liveOk({lamps:{'govee-left':lit([[10,0,0],[0,20,0],[0,0,30],[40,40,0],[0,50,50],[60,0,60],[70,70,70]]),'hue-monitor':lit(Array(9).fill([9,9,9]))}}),syncBox:syncingBox()});
 assert.equal(app.run('mode'),'sync');
 app.run('select("govee-left")');await app.settle();
 const rays=[...app.stage.querySelectorAll('#sync-links .ray')];
 assert.ok(rays.length>0&&rays.length<7,'zones below the Sync zone have no ray');
 for(const ray of rays){const i=+ray.dataset.k.split(':r')[1];assert.equal(ray.getAttribute('stroke'),hues[i])}
 app.run('select("monitor")');await app.settle();
 assert.equal(app.stage.querySelectorAll('#sync-links .ray').length,rays.length,'the monitor shows every lit lamp');
});

test('Sync output the Sync Box does not report shows a demo scene; once the box syncs the page shows Sync and cannot leave it',async()=>{
 const remote=saved();remote.devices.find(r=>r.id==='play-left').sceneScale=50;
 // The adapter streams Sync output while the box still reports Sync off (it starts elsewhere).
 const box=fakeBox(BOX);
 const app=await harness({layout:remote,syncBox:box.api,live:liveOk({lamps:{'play-left':lit([[255,0,0]]),'play-right':lit([[0,0,255]],{source:'scene-output'}),'play-center':lit([[0,255,0]],{on:false})}})});
 assert.equal(app.run('mode'),'placement');
 const beam=id=>app.lamp(id).querySelector('[data-beam]').style.getPropertyValue('--beam');
 assert.match(beam('play-left'),/^#ffd[56]a[9a]$/,'a Sync lamp shows the demo warm white, not its Sync red');
 assert.equal(app.lamp('play-left').querySelector('[data-sync-power]').getAttribute('opacity'),String(+Math.sqrt(128/255).toFixed(3)),'at its correction without Sync');
 assert.equal(beam('play-right'),'#0000ff','own light stays as it is');
 assert.equal(app.lamp('play-center').querySelector('[data-sync-power]').getAttribute('opacity'),'0','a lamp that is off stays dark');
 assert.equal(app.stage.querySelector('[data-scene-demo]').getAttribute('opacity'),'1','the screen says Demo');
 box.status={...BOX,syncing:true};await app.advance(3000);
 assert.equal(app.run('mode'),'sync','the next box poll takes the page into the Sync view');
 assert.equal(beam('play-left'),'#ff0000','the Sync view shows the real Sync colours');
 assert.equal(app.$('#sync-tool'),null,'no switch shows the view without Sync while Sync runs');
 await app.advance(6000);
 assert.equal(app.run('mode'),'sync','the view stays with Sync while the box syncs');
 assert.equal(app.run('scenePreview()'),false,'no demo scene in the Sync view');
 box.status={...BOX,syncing:false};await app.advance(3000);
 assert.equal(app.run('mode'),'placement','Sync that stops elsewhere takes the page back');
 assert.match(beam('play-left'),/^#ffd[56]a[9a]$/);
 const off=await harness({live:liveOk({sync:{state:'off',reason:'explicit_stop'},lamps:{'play-right':lit([[0,0,255]],{source:'scene-output'})}})});
 assert.equal(off.stage.querySelector('[data-scene-demo]').getAttribute('opacity'),'0','without Sync the scene is real');
});

test('without running Sync the Sync view previews the demo picture on the screen and every Sync lamp',async()=>{
 const app=await harness({syncBox:fakeBox(BOX).api,live:liveOk({sync:{state:'off'},lamps:{'govee-left':lit(Array(7).fill([0,255,0]),{source:'scene-output'}),'play-left':lit([[0,255,0]],{source:'scene-output',on:false})}})});
 assert.equal(app.lamp('govee-left').querySelector('[data-beam]').style.getPropertyValue('--beam'),'#00ff00','the view without Sync shows the scene');
 // Sync has just started on the box; the adapter has no frames yet.
 await startSync(app);
 assert.equal(app.stage.querySelector('#screen-demo-image').getAttribute('opacity'),'1');
 assert.equal(app.stage.querySelector('#screen-image').getAttribute('opacity'),'0');
 assert.equal(app.stage.querySelectorAll('#screen-demo-image path').length,90,'a colour wheel of wedges');
 assert.equal(app.stage.querySelector('[data-screen-demo]').textContent,'Demo');
 assert.equal(app.stage.querySelector('[data-screen-demo]').getAttribute('opacity'),'1');
 const left=json(app,'lamps.find(l=>l.id==="govee-left")');
 assert.deepEqual(json(app,'liveColors(lamps.find(l=>l.id==="govee-left"))'),json(app,'demoColors(lamps.find(l=>l.id==="govee-left"))'));
 assert.notEqual(app.lamp('govee-left').querySelector('[data-beam]').style.getPropertyValue('--beam'),'#00ff00','the lamp no longer shows its scene colour');
 assert.equal(app.run('demoColors(lamps.find(l=>l.id==="govee-left"))').length,left.zones);
 // Right is red, top yellow-green, left cyan, bottom violet: every edge point has its own hue.
 assert.equal(app.run('demoHue(1,.5)'),0);assert.equal(app.run('demoHue(.5,1)'),90);assert.equal(app.run('demoHue(0,.5)'),180);assert.equal(app.run('demoHue(.5,0)'),270);
 assert.equal(app.run('demoColor(1,.5)'),'#d34545');
 const points=json(app,'syncProjection(lamps.find(l=>l.id==="govee-left")).filter(r=>r.point).map(r=>r.point)');
 const hues=points.map(p=>Math.round(app.run('demoHue('+p.join()+')')));
 assert.ok(new Set(points.map(String)).size>1);
 assert.equal(new Set(hues).size,new Set(points.map(String)).size,'zones that sample different screen points get different hues');
 assert.equal(json(app,'demoColors(lamps.find(l=>l.id==="govee-left"))').at(-1).join(),json(app,'(()=>{const l=lamps.find(l=>l.id==="govee-left"),r=syncProjection(l).at(-1);return [1,3,5].map(k=>Math.round(parseInt(demoColor(...r.point).slice(k,k+2),16)*r.gain*l.scale/100))})()').join(),'a zone takes the picture colour where it samples, dimmed by gain and correction');
 app.run('select("govee-left")');await app.settle();
 const rays=[...app.stage.querySelectorAll('#sync-links .ray')];
 assert.ok(rays.length>0);
 for(const ray of rays){const i=+ray.dataset.k.split(':r')[1];assert.equal(ray.getAttribute('stroke'),app.run('zoneColor(lamps.find(l=>l.id==="govee-left"),'+i+')'))}
 const correction=app.run('lampLevel(demoColors(lamps.find(l=>l.id==="govee-left")))');
 app.run('lamps.find(l=>l.id==="govee-left").scale=40');
 assert.ok(app.run('lampLevel(demoColors(lamps.find(l=>l.id==="govee-left")))')<correction,'the correction dims the preview');
});

test('the monitor strip glows left to right in its side and top colours',async()=>{
 const colors=[[255,0,0],[255,0,0],[255,0,0],[0,255,0],[0,0,255],[255,255,0],[0,0,128],[0,0,128],[0,0,128]];
 const app=await harness({live:liveOk({lamps:{'hue-monitor':lit(colors,{source:'scene-output'})}})});
 const stops=()=>[...app.lamp('hue-monitor').querySelectorAll('stop')].map(s=>s.getAttribute('stop-color')+'/'+s.getAttribute('stop-opacity'));
 assert.deepEqual(stops(),['#ff0000/1','#00ff00/1','#0000ff/1','#ffff00/1','#0000ff/0.708']);
 assert.equal(app.lamp('hue-monitor').querySelector('linearGradient').getAttribute('gradientUnits'),'userSpaceOnUse');
 assert.match(app.lamp('hue-monitor').querySelector('.render-emission').getAttribute('style'),/url\(#lens-hue-monitor\)/);
});

test('a lamp wash takes its hue from the emitted colours weighted by brightness',async()=>{
 const app=await harness({live:liveOk({lamps:{'govee-left':lit([[255,0,0],[0,0,1],[0,0,0],[0,0,0],[0,0,0],[0,0,0],[0,0,0]],{source:'scene-output'})}})});
 assert.equal(app.lamp('govee-left').querySelector('[data-beam]').style.getPropertyValue('--beam'),'#ff0001','a nearly-off blue zone does not turn the red lamp purple');
});

test('dim zones glow faintly in their hue and black zones emit no light',async()=>{
 const app=await harness({live:liveOk({lamps:{'govee-left':lit([[0,0,0],[0,0,0],[0,0,0],[64,32,0],[255,128,0],[0,0,0],[0,0,0]],{source:'scene-output'}),'play-left':lit([[0,0,64]],{source:'scene-output'})}})});
 const floor=app.lamp('govee-left'),stops=[...floor.querySelectorAll('stop')];
 // Stops run top to bottom in pairs; zone 4 (index 3 from the bottom) is dim, zone 5 bright.
 const zone=i=>stops[2*(6-i)];
 assert.equal(zone(4).getAttribute('stop-color'),'#ff8000');assert.equal(zone(4).getAttribute('stop-opacity'),'1');
 assert.equal(zone(3).getAttribute('stop-color'),'#ff8000','a dim zone keeps its hue');
 assert.equal(zone(3).getAttribute('stop-opacity'),'0.501','and glows at its brightness');
 assert.equal(zone(0).getAttribute('stop-opacity'),'0','a black zone emits nothing');
 assert.equal(floor.querySelector('[data-sync-power]').getAttribute('opacity'),'1');
 const play=app.lamp('play-left');
 assert.equal(play.querySelector('[data-beam]').style.getPropertyValue('--beam'),'#0000ff');
 assert.equal(play.querySelector('[data-sync-power]').getAttribute('opacity'),'0.501','a dim Play glows faintly');
});

test('the view follows Sync and is stored neither in the browser nor in the layout',async()=>{
 // Keys from the old view switch and the removed dark scene are cleared on start.
 const storage=new Map([['light-studio-view-v1','sync'],['light-studio-dark-scene-v1','true']]);
 const app=await harness({storage,syncBox:fakeBox(BOX).api});
 assert.equal(storage.has('light-studio-view-v1'),false);assert.equal(storage.has('light-studio-dark-scene-v1'),false);
 assert.equal(app.run('mode'),'placement','an old stored Sync view does not come back while Sync is off');
 assert.equal(app.$('#scene-toggle'),null);assert.ok(!app.$('#app').classList.contains('dark-scene'),'there is no dark scene');
 await startSync(app);
 assert.ok(app.$('#app').classList.contains('sync-mode'));
 assert.deepEqual([...storage.keys()].filter(k=>/view|dark/.test(k)),[],'the view is never written to the browser');
 await app.advance(2000);assert.equal(app.posts.length,0,'nor to the layout');
 const again=await harness({storage});assert.equal(again.run('mode'),'placement','a new page starts from the Sync state, not a remembered view');
});

test('each view edits its own correction, fade zone and fade switch',async()=>{
 const app=await harness({syncBox:fakeBox(BOX).api});
 const left=()=>json(app,'lamps.find(l=>l.id==="govee-left")');
 assert.equal(app.run('view()'),'scene');
 app.run('select("govee-left")');await openCard(app);
 await app.click(app.$('#object-menu [data-menu="calibrate"]'));
 const bri=app.$('#object-menu [data-cal="correction"]');bri.value='40';app.dispatch(bri,'input');
 await app.click(app.$('#object-menu [data-menu="cal-save"]'));await app.advance(300);
 let body=app.posts.at(-1).body,row=body.devices.find(r=>r.id==='govee-left');
 assert.equal(row.sceneScale,40,'the room view edits the correction without Sync');assert.equal(row.scale,65,'the Sync correction stays');
 assert.equal(body.syncFalloff,true);assert.equal(body.sceneFalloff,false,'the fade without Sync is off by default');
 app.run('select("zone")');
 assert.ok(app.stage.querySelector('#sync-visibility.fade-off'),'a switched-off zone stays as a faint outline in the room view');
 assert.equal(app.stage.querySelectorAll('[data-handle^="zp-"]').length,0,'no corners while the fade is off');
 app.run('toggleFade()');await app.advance(300);
 assert.equal(app.posts.at(-1).body.sceneFalloff,true);
 app.run('drag={handle:"zp-3",before:snapshot(),moved:false};dragHandle("zp-3",{x:500+90*3.3,y:740-70*3.3});');
 app.dispatch(app.stage,'pointerup');await app.advance(300);
 body=app.posts.at(-1).body;
 assert.equal(body.sceneZone.points[3].u,90/80);assert.equal(body.syncZone,null,'the Sync zone stays automatic');
 await startSync(app);
 assert.equal(app.run('corr(lamps.find(l=>l.id==="govee-left"))'),65,'the Sync view shows the Sync correction');
 const gains=()=>json(app,'syncProjection(lamps.find(l=>l.id==="govee-left")).map(r=>r.gain)');
 assert.ok(gains().some(g=>g<1),'the Sync fade dims lower zones');
 app.run('select("zone")');app.run('toggleFade()');await app.advance(300);
 assert.equal(app.posts.at(-1).body.syncFalloff,false);
 assert.deepEqual(gains(),Array(7).fill(1),'without the fade every zone keeps full brightness');
 assert.equal(left().sceneScale,40);
});

async function openCard(app){app.dispatch(app.stage.querySelector('[data-chip-action="more"]'),'pointerdown');await app.settle()}
// A Play bar turns from its lamp card, not from a button on its chip.
test('Rotate 90° is a row of the card of a bar lamp; the chip has only the card button',async()=>{
 const app=await harness();
 app.run('select("play-left")');await app.settle();
 assert.equal(app.stage.querySelector('[data-chip-action="rotate"]'),null);
 assert.ok(app.stage.querySelector('[data-chip-action="more"]'));
 await openCard(app);
 const row=app.$('#object-menu [data-menu="rotate"]');assert.ok(row);assert.equal(row.textContent.trim(),'Rotate 90°');
 const before=app.run('lamps.find(l=>l.id==="play-left").vertical');
 await app.click(row);
 assert.equal(app.run('lamps.find(l=>l.id==="play-left").vertical'),!before);
 assert.ok(app.$('#object-menu [data-menu="rotate"]'),'the card stays open to rotate back');
 await app.click(app.$('#object-menu [data-menu="rotate"]'));
 assert.equal(app.run('lamps.find(l=>l.id==="play-left").vertical'),before);
 app.run('closeObjectMenu();select("govee-left")');await app.settle();await openCard(app);
 assert.equal(app.$('#object-menu [data-menu="rotate"]'),null,'a floor lamp does not rotate');
});

const SYNC_IDLE={sync:{state:'idle',reason:'no_source',blockers:[]}};

test('a lamp chip is one button that opens the card, and the scene has no correction rail',async()=>{
 const app=await harness();
 app.run('select("govee-left")');await app.settle();
 const chip=()=>app.stage.querySelector('.chip-main');
 assert.equal(chip().getAttribute('aria-expanded'),'false');
 assert.equal(app.stage.querySelector('[data-handle="scale"]'),null,'no correction rail');
 assert.equal(app.stage.querySelector('[data-edit="corr"]'),null,'no correction label');
 app.dispatch(chip(),'pointerdown');await app.settle();
 const menu=app.$('#object-menu');assert.equal(menu.hidden,false);
 assert.ok(menu.classList.contains('opening'),'the card grows in');
 assert.equal(chip().getAttribute('aria-expanded'),'true');
 assert.equal(menu.querySelector('[data-menu="reset"]'),null,'Reset correction moved to the Calibrate page');
 assert.deepEqual([...menu.querySelectorAll('.card-row')].map(b=>b.dataset.menu),['blink','type','calibrate','remove']);
 assert.equal(menu.querySelector('[data-menu="type"]').disabled,true,'a migrated lamp keeps its type');
 assert.match(menu.querySelector('[data-menu="type"]').textContent,/TypeFloor lamp/);
 app.dispatch(chip(),'pointerdown');await app.settle();
 assert.ok(menu.classList.contains('closing'),'the card fades out first');
 await app.advance(200);assert.equal(menu.hidden,true,'the chip closes the card too');
 app.dispatch(app.lamp('govee-left'),'dblclick');await app.advance(20);
 assert.equal(menu.hidden,false,'a double click on the lamp opens its card');
});

test('calibrating a Govee lamp compares it with a reference and saves only on Save',async()=>{
 const calls=[];
 const app=await harness({live:liveOk(SYNC_IDLE),calibrate:(url,body)=>{calls.push([url,body]);return {status:200,body:{active:url==='/api/calibration'}}}});
 app.run('select("govee-left")');await openCard(app);
 const row=app.$('#object-menu [data-menu="calibrate"]');
 assert.equal(row.querySelector('em').textContent,'65%','the row shows the correction');
 await app.click(row);
 assert.deepEqual(calls[0],['/api/calibration',{lamp:'govee-left',reference:'play-left',level:'bright',view:'scene',correction:65,calibration:{warmth:0,tint:0,lowLight:0}}],'the nearest Hue Play is the reference');
 await app.advance(20);
 assert.ok(app.$('#object-menu .card-pages').classList.contains('at-cal'),'the card slides to the Calibrate page');
 assert.ok(app.$('#app').classList.contains('calibrating'));
 assert.ok(app.lamp('govee-left').classList.contains('cal-keep')&&app.lamp('play-left').classList.contains('cal-keep'));
 assert.ok(!app.lamp('govee-right').classList.contains('cal-keep'));
 assert.ok(app.stage.querySelector('#cal-ref-tag'),'the reference is labelled');
 const set=async(key,v)=>{const s=app.$('#object-menu [data-cal="'+key+'"]');s.value=String(v);app.dispatch(s,'input');await app.settle()};
 await set('warmth',40);await set('correction',50);
 assert.deepEqual(calls.at(-1)[1],{...calls[0][1],correction:50,calibration:{warmth:40,tint:0,lowLight:0}},'a slider shows on the lamp at once');
 assert.equal(app.posts.length,0,'nothing is saved while the sliders move');
 await app.advance(2000);assert.equal(calls.at(-1)[0],'/api/calibration','the session is renewed');
 await app.click(app.$('#object-menu [data-menu="cal-level-dim"]'));assert.equal(calls.at(-1)[1].level,'dim');
 await app.click(app.$('#object-menu [data-menu="cal-save"]'));
 assert.equal(calls.at(-1)[0],'/api/calibration/end');
 assert.ok(!app.$('#app').classList.contains('calibrating'));
 assert.ok(!app.$('#object-menu .card-pages').classList.contains('at-cal'),'back on the first page');
 assert.equal(app.$('#object-menu').hidden,false,'the card stays open');
 await app.advance(300);
 const saved=app.posts.at(-1).body.devices.find(r=>r.id==='govee-left');
 assert.deepEqual(saved.calibration,{warmth:40,tint:0,lowLight:0});assert.equal(saved.sceneScale,50);
 assert.equal(app.$('#object-menu [data-menu="calibrate"] em').textContent,'50% · color');
 const count=calls.length;await app.advance(5000);assert.equal(calls.length,count,'no renewal after the session');
});

test('a Hue lamp calibrates its brightness only; Reset and Esc save nothing',async()=>{
 const calls=[];
 const app=await harness({live:liveOk(SYNC_IDLE),calibrate:(url,body)=>{calls.push([url,body]);return {status:200,body:{active:true}}}});
 app.run('select("play-center")');await openCard(app);
 await app.click(app.$('#object-menu [data-menu="calibrate"]'));await app.advance(20);
 assert.equal(calls[0][1].calibration,undefined,'no colour for a Hue lamp');
 assert.equal(app.$('#object-menu [data-cal="warmth"]'),null);
 const s=app.$('#object-menu [data-cal="correction"]');s.value='30';app.dispatch(s,'input');await app.settle();
 assert.equal(calls.at(-1)[1].correction,30);
 await app.click(app.$('#object-menu [data-menu="cal-reset"]'));
 assert.equal(calls.at(-1)[1].correction,100,'the reset shows on the lamp at once');
 await app.advance(100);const mid=+app.$('#object-menu [data-cal="correction"]').value;
 assert.ok(mid>30&&mid<100,'the slider glides to its reset value');
 await app.advance(300);
 assert.equal(app.$('#object-menu [data-cal="correction"]').value,'100','Reset is unsaved: brightness back to 100%');
 assert.equal(app.$('#object-menu [data-menu="cal-reset"]').disabled,true);
 await app.press(app.$('#object-menu'),'Escape');
 assert.equal(calls.at(-1)[0],'/api/calibration/end');
 assert.equal(app.$('#object-menu').hidden,false,'Esc leaves the page, the card stays');
 await app.advance(300);assert.equal(app.posts.length,0);
});

test('a lamp alone in its room calibrates its brightness without a test light',async()=>{
 const layout=saved();for(const r of layout.devices)if(r.id!=='play-center')r.enabled=false;
 const app=await harness({layout,live:liveOk(SYNC_IDLE),calibrate:()=>assert.fail('no test light without a lamp to compare with')});
 app.run('select("play-center")');await openCard(app);
 await app.click(app.$('#object-menu [data-menu="calibrate"]'));await app.advance(20);
 assert.equal(app.$('#object-menu select.cal-ref'),null,'no Compare with');
 assert.equal(app.$('#object-menu .card-note').textContent,'No other lamp in this room to compare with');
 const s=app.$('#object-menu [data-cal="correction"]');s.value='30';app.dispatch(s,'input');await app.settle();
 await app.click(app.$('#object-menu [data-menu="cal-save"]'));await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices.find(r=>r.id==='play-center').sceneScale,30,'Save keeps the brightness');
});

test('during Sync the brightness changes the running Sync and Cancel restores it',async()=>{
 const app=await harness({calibrate:()=>assert.fail('no test light during Sync'),syncBox:syncingBox()});
 assert.equal(app.run('mode'),'sync');
 app.run('select("govee-left")');await openCard(app);
 await app.click(app.$('#object-menu [data-menu="calibrate"]'));await app.advance(20);
 assert.equal(app.$('#object-menu select.cal-ref'),null,'no Compare with during Sync');
 assert.equal(app.$('#object-menu .card-note').textContent,'Turn Sync off to calibrate color');
 assert.match(app.$('#object-menu .card-slider-top').textContent,/with Sync/);
 const s=app.$('#object-menu [data-cal="correction"]');s.value='30';app.dispatch(s,'input');await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices.find(r=>r.id==='govee-left').scale,30,'saved at once');
 await app.click(app.$('#object-menu [data-menu="cal-cancel"]'));await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices.find(r=>r.id==='govee-left').scale,65,'Cancel restores it');
});

test('ending a test waits for the update still on its way',async()=>{
 const order=[];let release;
 const app=await harness({live:liveOk(SYNC_IDLE),calibrate:(url,body)=>{
  order.push(url+(body.correction!==undefined?':'+body.correction:''));
  if(body.correction===40)return new Promise(done=>{release=()=>done({status:200,body:{active:true}})});
  return {status:200,body:{active:url==='/api/calibration'}};
 }});
 app.run('select("govee-left")');await openCard(app);
 await app.click(app.$('#object-menu [data-menu="calibrate"]'));await app.advance(20);
 const s=app.$('#object-menu [data-cal="correction"]');s.value='40';app.dispatch(s,'input');await app.settle();
 await app.click(app.$('#object-menu [data-menu="cal-cancel"]'));
 assert.deepEqual(order,['/api/calibration:65','/api/calibration:40'],'the end waits');
 release();await app.settle();
 assert.deepEqual(order,['/api/calibration:65','/api/calibration:40','/api/calibration/end']);
});

test('Reset during Sync keeps the colour calibration it does not show',async()=>{
 const remote=saved();remote.devices.find(r=>r.id==='govee-left').calibration={warmth:50,tint:-10,lowLight:20};
 const app=await harness({layout:remote,calibrate:()=>assert.fail('no test light during Sync'),syncBox:syncingBox()});
 assert.equal(app.run('mode'),'sync');
 app.run('select("govee-left")');await openCard(app);
 await app.click(app.$('#object-menu [data-menu="calibrate"]'));await app.advance(20);
 const s=app.$('#object-menu [data-cal="correction"]');s.value='30';app.dispatch(s,'input');await app.advance(300);
 await app.click(app.$('#object-menu [data-menu="cal-reset"]'));await app.advance(400);
 await app.click(app.$('#object-menu [data-menu="cal-save"]'));await app.advance(300);
 const row=app.posts.at(-1).body.devices.find(r=>r.id==='govee-left');
 assert.equal(row.scale,100);assert.deepEqual(row.calibration,{warmth:50,tint:-10,lowLight:20});
});

test('a test stops when Sync starts',async()=>{
 let answer={status:200,body:{active:true}};
 const app=await harness({live:liveOk(SYNC_IDLE),calibrate:()=>answer});
 app.run('select("govee-right")');await openCard(app);
 await app.click(app.$('#object-menu [data-menu="calibrate"]'));await app.advance(20);
 assert.ok(app.$('#app').classList.contains('calibrating'));
 const before=app.posts.length;answer={status:409,body:{active:false,reason:'sync active'}};
 await app.advance(2000);
 assert.ok(!app.$('#app').classList.contains('calibrating'));
 assert.equal(app.$('#toast').textContent,'Calibration stopped: Sync started');
 await app.advance(300);assert.equal(app.posts.length,before,'nothing was saved');
});

test('the correction without Sync is the lamp\'s own value, never the Sync one',async()=>{
 const remote=saved();remote.devices.find(r=>r.id==='play-left').scale=70;
 for(const r of remote.devices)delete r.sceneScale;
 const app=await harness({layout:remote,syncBox:fakeBox(BOX).api,lights:acceptLight});
 const lamp=id=>json(app,'lamps.find(l=>l.id==="'+id+'")');
 assert.equal(lamp('play-left').sceneScale,70,'a row without it starts from a copy of the Sync correction');
 await startSync(app);
 app.run('select("play-left")');await openCard(app);
 await app.click(app.$('#object-menu [data-menu="calibrate"]'));
 const bri=app.$('#object-menu [data-cal="correction"]');bri.value='30';app.dispatch(bri,'input');
 await app.click(app.$('#object-menu [data-menu="cal-save"]'));await app.advance(300);
 const row=app.posts.at(-1).body.devices.find(r=>r.id==='play-left');
 assert.equal(row.scale,30);assert.equal(row.sceneScale,70,'a Sync correction change keeps the one without Sync');
 await stopSync(app);
 assert.equal(app.run('corr(lamps.find(l=>l.id==="play-left"))'),70);
 await app.click(app.$('#list-toggle'));
 await app.click(app.$('#lamp-panel').querySelector('[data-place]'));
 app.dispatch(app.stage,'pointerdown',{clientX:500+100*3.3,clientY:600});await app.settle();
 const added=lamp(discovered().id);assert.equal(added.sceneScale,added.scale,'a new lamp starts with equal corrections');
});

test('a drawn lamp that is not connected shows a broken-link badge where problems show',async()=>{
 const remote=saved();remote.devices.push({id:discovered().id,name:'Third <lamp>',model:'H6076',shape:'floor',zones:7,scale:45,positionCm:{x:150,height:60}});
 const app=await harness({layout:remote});
 const node=app.lamp(discovered().id),badge=node.querySelector('[data-link-badge]');
 assert.ok(badge,'the badge is drawn');assert.equal(badge.dataset.tooltip,'Not connected');
 assert.equal(node.querySelector('[data-badge]'),null,'no problem badge');
 assert.equal(app.lamp('govee-left').querySelector('[data-link-badge]'),null,'connected lamps have none');
 app.run('select("'+discovered().id+'")');await app.settle();
 assert.equal(app.lamp(discovered().id).querySelector('[data-link-badge]'),null,'hidden while the chip is shown');
});

test('a drawn lamp is connected while the core lists it, and shows its live light',async()=>{
 const id=discovered().id,remote=saved();
 remote.devices.push({id,name:'Third <lamp>',model:'H6008',shape:'bar',zones:1,scale:80,positionCm:{x:150,height:40},calibration:{warmth:10,tint:0,lowLight:0}});
 let lights=[{id,provider:'govee',model:'H6008',zones:1,migrated:false}];
 const app=await harness({layout:remote,live:()=>liveOk({lights,lamps:{[id]:lit([[0,0,255]])}})});
 await app.advance(1500);
 assert.equal(app.lamp(id).querySelector('[data-link-badge]'),null,'an enrolled lamp is connected');
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
 assert.ok(app.run('emittedColors(lamps.find(l=>l.id==="'+id+'"))'),'its live light is drawn');
 assert.equal(app.run('calMode(lamps.find(l=>l.id==="'+id+'"))'),'live','a connected Govee lamp can be calibrated');
 // The calibration of an enrolled Govee row is saved with the row.
 app.run('setLamp(lamps.find(l=>l.id==="'+id+'"),l=>{l.scale=70})');await app.advance(300);
 assert.deepEqual(app.posts.at(-1).body.devices.find(r=>r.id===id).calibration,{warmth:10,tint:0,lowLight:0});
 lights=[];await app.advance(1500);
 assert.ok(app.lamp(id).querySelector('[data-link-badge]'),'a removed light is not connected again');
});

test('an off lamp shows the power mark at any time; clicking it or the card switch switches the lamp as the owner',async()=>{
 const calls=[];let state={on:false,power:true},answer={status:200,body:{accepted:true}};
 const app=await harness({live:()=>liveOk({mode:'idle',sync:{state:'off',reason:'idle',blockers:[]},lamps:{'play-left':lit([],{on:state.on,power:state.power,...(state.reason?{power_reason:state.reason}:{})})}}),
  power:body=>{calls.push(body);return answer}});
 await app.advance(100);
 const badge=()=>app.lamp('play-left').querySelector('[data-badge]');
 assert.equal(badge().getAttribute('visibility'),'visible','off without Sync still shows the mark');
 assert.ok(badge().classList.contains('off')&&badge().classList.contains('switch-on'));
 assert.equal(badge().getAttribute('data-tooltip'),'Off · Click to turn on');
 // Clicking the mark switches the lamp on; the mark goes at once and stays gone.
 await app.click(badge());
 assert.deepEqual(JSON.parse(JSON.stringify(calls)),[{lamp:'play-left',on:true}]);
 assert.equal(json(app,'selected'),null,'the click does not select the lamp');
 await app.advance(100);
 assert.equal(badge().getAttribute('visibility'),'hidden','the requested state shows until the lamp reports it');
 state.on=true;await app.advance(200);
 assert.equal(badge().getAttribute('visibility'),'hidden');
 assert.equal(json(app,'powerPending.size'),0,'settled once the lamp reports on');
 // The card switch turns it off; nothing goes into the layout or its history.
 app.run('select("play-left");openObjectMenu($("#stage").querySelector(\'[data-chip-action="more"]\'))');await app.advance(50);
 const sw=()=>app.$('#object-menu [data-menu="power"]');
 assert.equal(sw().getAttribute('aria-checked'),'true');
 // Live polls update the switch in place: a replaced button would lose a click.
 const button=sw();await app.advance(300);assert.equal(sw(),button,'the same switch across live polls');
 const posts=app.posts.length,history=json(app,'past.length');
 app.run('menuAction("power")');await app.settle();
 assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1))),{lamp:'play-left',on:false});
 await app.advance(100);
 assert.equal(sw().getAttribute('aria-checked'),'false');
 assert.equal(app.posts.length,posts,'no layout save');assert.equal(json(app,'past.length'),history,'no undo entry');
 // A refusal explains itself and keeps the lamp's state.
 state.on=false;answer={status:409,body:{accepted:false,reason:'unavailable'}};await app.advance(9000);
 app.run('menuAction("power")');await app.settle();
 assert.equal(app.$('#toast').textContent,'Light Studio cannot switch this lamp now');
 await app.advance(100);assert.equal(sw().getAttribute('aria-checked'),'false');
 // A Hue lamp held on by a running Sync explains how to keep it dark.
 state.on=true;state.power=false;state.reason='sync';await app.advance(200);
 assert.ok(sw().disabled);
 assert.equal(app.$('#object-menu [data-power-field]').getAttribute('data-tooltip'),'Sync is running: choose Off under During Sync to keep it dark');
 // A lamp Light Studio cannot switch shows its state with the switch disabled.
 state.on=false;state.reason=undefined;await app.advance(200);
 assert.ok(sw().disabled);
 assert.equal(app.$('#object-menu [data-power-field]').getAttribute('data-tooltip'),'Light Studio cannot switch this lamp');
 app.run('closeObjectMenu();select(null)');await app.advance(100);
 assert.ok(!badge().classList.contains('switch-on'),'the mark is not a button then');
});

test('the power mark is a button: only a primary click switches, it stays dimmed while the request runs, and an older snapshot does not settle the switch',async()=>{
 const calls=[];let state={on:false},release;
 const app=await harness({live:()=>liveOk({mode:'idle',sync:{state:'off',reason:'idle',blockers:[]},lamps:{'play-left':lit([],{on:state.on,power:true})}}),
  power:body=>{calls.push(body);return new Promise(resolve=>{release=()=>resolve({status:200,body:{accepted:true}})})}});
 await app.advance(100);
 const badge=()=>app.lamp('play-left').querySelector('[data-badge]');
 // A press alone, a secondary click or a press dragged away sends nothing.
 app.dispatch(badge(),'pointerdown');app.dispatch(badge(),'pointerup');await app.settle();
 app.dispatch(badge(),'click',{button:2});await app.settle();
 assert.equal(calls.length,0);
 // The primary click sends one request; the mark stays, dimmed and inert, meanwhile.
 app.dispatch(badge(),'click',{button:0});await app.settle();
 assert.deepEqual(JSON.parse(JSON.stringify(calls)),[{lamp:'play-left',on:true}]);
 await app.advance(100);
 assert.equal(badge().getAttribute('visibility'),'visible');
 assert.ok(badge().classList.contains('busy')&&!badge().classList.contains('switch-on'));
 assert.equal(badge().getAttribute('data-tooltip'),'Turning on…');
 app.dispatch(badge(),'click',{button:0});await app.settle();assert.equal(calls.length,1,'no second request while it runs');
 // Accepted: the mark goes although the lamp still reports off.
 release();await app.settle();await app.advance(100);
 assert.equal(badge().getAttribute('visibility'),'hidden');
 // Snapshots that still show the old Off do not settle the accepted On.
 assert.equal(json(app,'powerPending.size'),1,'the On holds until a later snapshot confirms it');
 assert.equal(json(app,'livePower(lamps.find(l=>l.id==="play-left")).on'),true);
 state.on=true;await app.advance(200);assert.equal(json(app,'powerPending.size'),0);
 // A delegated click right after the mark still works: the mark leaves no click
 // suppression behind.
 assert.equal(json(app,'skipClick'),false);
 // The lamp reports On while the write still runs, then Apple Home switches it Off:
 // once the write is accepted the newer Off shows at once.
 state.on=false;await app.advance(200);
 app.dispatch(badge(),'click',{button:0});await app.settle();
 state.on=true;await app.advance(200);
 state.on=false;await app.advance(200);
 release();await app.settle();await app.advance(100);
 assert.equal(json(app,'powerPending.size'),0);
 assert.equal(badge().getAttribute('visibility'),'visible','the Off from Apple Home shows');
 // A quick reversal: On accepted, then Off accepted while the lamp still reports the
 // original Off. That repeated Off does not settle the Off; the lamp must be seen to
 // pass through On first (or the settle time pass).
 app.run('switchPower(lamps.find(l=>l.id==="play-left"),true)');await app.settle();release();await app.settle();
 app.run('switchPower(lamps.find(l=>l.id==="play-left"),false)');await app.settle();release();await app.settle();
 await app.advance(200);
 assert.equal(json(app,'powerPending.size'),1,'not settled by the old Off');
 // An unknown reading is not a transition: the old Off after it still does not settle.
 state.on=null;await app.advance(200);state.on=false;await app.advance(200);
 assert.equal(json(app,'powerPending.size'),1,'not settled after unknown, then the old Off');
 state.on=true;await app.advance(200);state.on=false;await app.advance(200);
 assert.equal(json(app,'powerPending.size'),0,'settled after On, then Off');
});

test('Blink asks the server once and explains a refusal; Off is saved for role lamps only',async()=>{
 const calls=[];
 const app=await harness({identify:body=>{calls.push(body);return calls.length===1?{status:200,body:{accepted:true}}:{status:409,body:{accepted:false,reason:'lamp off'}}}});
 app.run('select("play-left")');
 await app.run('blinkLamp(lamps.find(l=>l.id==="play-left"))');await app.settle();
 assert.deepEqual(JSON.parse(JSON.stringify(calls)),[{lamp:'play-left'}]);
 assert.ok(app.lamp('play-left').classList.contains('blinking'),'the drawing blinks too');
 assert.equal(app.$('#toast').textContent,'Blinking Hue Play Left');
 await app.run('blinkLamp(lamps.find(l=>l.id==="play-left"))');await app.settle();
 assert.equal(app.$('#toast').textContent,'The lamp is off');
 app.run('menuAction("role-off")');await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices.find(r=>r.id==='play-left').syncRole,'off');
 assert.equal(json(app,'syncProjection(lamps.find(l=>l.id==="play-left"))').length,0,'an Off lamp takes no screen colour');
});

test('a layout is saved as version 10 and role rows carry no name',async()=>{
 const app=await harness();
 await app.advance(300);
 assert.equal(app.run('pack().version'),10);
 assert.equal(app.run('pack().devices.some(r=>"name" in r&&["govee-left","govee-right","hue-monitor","play-left","play-center","play-right"].includes(r.id))'),false,'built-in names are not stored');
 // Renaming a role lamp goes to the name store, not the layout.
 await app.run('renameLamp("govee-left","  Left tower ")');await app.advance(300);
 assert.equal(app.run('lamps.find(l=>l.id==="govee-left").name'),'Left tower');
 assert.deepEqual(app.server.names,{'govee-left':'Left tower'});
 for(const post of app.posts)assert.equal(post.body.devices.some(r=>['govee-left','govee-right','hue-monitor','play-left','play-center','play-right'].includes(r.id)&&'name' in r),false,'no saved role row has a name');
 // Other rows keep their names in the layout.
 const remote=saved();remote.devices.push({id:discovered().id,scale:80,positionCm:{x:200,height:60},orientation:'horizontal',shape:'floor',name:'Third <lamp>',model:'H6076',zones:7});
 const kept=await harness({layout:remote});
 assert.equal(kept.run('pack().devices.find(r=>r.id==="'+discovered().id+'").name'),'Third <lamp>');
});

test('a version 9 layout with role names still opens, and its role names are not read',async()=>{
 const layout=canonical(saved());
 layout.version=9;
 layout.devices.find(r=>r.id==='govee-left').name='Left tower';
 layout.devices.find(r=>r.id==='play-left').name='P'.repeat(32);
 const app=await harness({layout});await app.advance(1000);
 assert.equal(app.posts.length,0,'loading saves nothing');
 assert.equal(app.run('lamps.filter(l=>["govee-left","play-left"].includes(l.id)).length'),2,'the role lamps open');
 assert.equal(app.run('lamps.find(l=>l.id==="govee-left").name'),'Govee Left','a role name of an older file is not read');
 assert.equal(app.run('lamps.find(l=>l.id==="play-left").name'),'Hue Play Left');
 const packed=json(app,'pack()');
 assert.equal(packed.version,10);
 assert.equal(packed.devices.some(r=>'name' in r&&['govee-left','play-left'].includes(r.id)),false);
 assert.equal(app.run('lamps.find(l=>l.id==="govee-left").d'),layout.devices.find(r=>r.id==='govee-left').positionCm.depth,'depth survives');
});

// The lamps the core drives: the six migrated ones and one enrolled Govee lamp.
const coreLights=()=>[
 ...['govee-left','govee-right'].map(id=>enrolledRow(id,{migrated:true})),
 ...['hue-monitor','play-left','play-center','play-right'].map(id=>enrolledRow(id,{provider:'hue',model:'Hue',zones:1,migrated:true})),
 enrolledRow(discovered().id)];
function namedRoom(extra={}){
 const remote=saved();
 remote.devices.push({id:discovered().id,name:'Third <lamp>',model:'H6076',shape:'floor',zones:7,scale:45,positionCm:{x:150,height:60}});
 remote.devices.push({id:'virtual-lamp1',name:'Shelf',shape:'bar',scale:80,positionCm:{x:200,height:90}});
 return harness({layout:remote,live:()=>liveOk({lights:coreLights()}),...extra});
}
async function openLampCard(app,id){
 app.run('select("'+id+'")');await app.settle();
 app.dispatch(app.stage.querySelector('[data-chip-action="more"]'),'pointerdown');await app.settle();
 return app.$('#object-menu');
}
async function typeLampName(app,value){
 const input=app.$('#object-menu').querySelector('.card-name');
 input.value=value;app.dispatch(input,'change');await app.settle();
 return input;
}
// A paste into the field as a browser does it: a maxlength attribute cuts the text to that
// many UTF-16 code units before any script sees it.
async function pasteLampName(app,value){
 const input=app.$('#object-menu').querySelector('.card-name'),max=input.getAttribute('maxlength');
 return typeLampName(app,max===null?value:value.slice(0,+max));
}

test('every enrolled lamp can be renamed and the rename is not in undo',async()=>{
 const app=await namedRoom();await app.advance(1000);
 const third=discovered().id,limits={};
 for(const id of ['play-left','govee-left',third]){
  const menu=await openLampCard(app,id),input=menu.querySelector('.card-name');
  assert.equal(input.readOnly,false,id+' can be renamed');limits[id]=input.getAttribute('maxlength');
  app.run('closeObjectMenu()');
 }
 // The limit is checked when the name is sent, not cut by the field.
 assert.deepEqual(limits,{'play-left':null,'govee-left':null,[third]:null},'no maxlength');
 const undoDepth=app.run('past.length');
 await openLampCard(app,'play-left');
 const input=await typeLampName(app,'  Reading <lamp>  ');
 assert.deepEqual(app.requests.names.filter(r=>r.method==='POST').map(r=>r.body),[{light:'play-left',name:'Reading <lamp>'}]);
 assert.equal(app.run('lamps.find(l=>l.id==="play-left").name'),'Reading <lamp>');
 assert.equal(app.lamp('play-left').getAttribute('aria-label'),'Reading <lamp>','the stage shows it');
 assert.equal(input.value,'Reading <lamp>');
 assert.equal(app.run('past.length'),undoDepth,'a rename is not an undo step');
 app.run('closeObjectMenu()');
 await openLampCard(app,third);await typeLampName(app,'Kitchen');
 assert.deepEqual(app.server.names,{'play-left':'Reading <lamp>',[third]:'Kitchen'});
 // The name store keeps the name; the layout row keeps the lamp's own name.
 await app.advance(500);
 assert.equal(app.posts.length,0,'no layout save');
 assert.equal(app.run('pack().devices.find(r=>r.id==="'+third+'").name'),'Third <lamp>');
 assert.equal(app.run('lamps.find(l=>l.id==="'+third+'").name'),'Kitchen');
 await app.click(app.$('#undo'));
 assert.equal(app.run('lamps.find(l=>l.id==="'+third+'").name'),'Kitchen','undo leaves the name');
});

test('a rename made in Apple Home appears while Studio is open',async()=>{
 const app=await namedRoom({names:{'play-right':'Sofa'}});await app.advance(100);
 assert.equal(app.run('lamps.find(l=>l.id==="play-right").name'),'Sofa','the names are read on load');
 assert.equal(app.lamp('play-right').getAttribute('aria-label'),'Sofa');
 app.server.names['play-left']='Window';app.server.names['govee-left']='Floor';
 app.run('select("play-left")');await app.settle();
 await app.advance(3000);
 assert.equal(app.lamp('play-left').getAttribute('aria-label'),'Window','the lamp on the stage');
 assert.match(app.stage.querySelector('.obj-chip').textContent,/Window/,'the chip of the chosen lamp');
 assert.equal(app.run('lamps.find(l=>l.id==="govee-left").name'),'Floor');
 // The card, once it opens, shows the name.
 const menu=await openLampCard(app,'play-left');
 assert.equal(menu.querySelector('.card-name').value,'Window');
 // A name changed while the card is open waits until the card closes.
 app.server.names['play-left']='Door';await app.advance(3000);
 assert.equal(menu.querySelector('.card-name').value,'Window');
 app.run('closeObjectMenu()');await app.advance(3000);
 assert.equal(app.lamp('play-left').getAttribute('aria-label'),'Door');
 assert.equal(app.posts.length,0,'a followed name saves nothing');
 assert.equal(app.run('pack().devices.some(r=>r.id==="play-left"&&"name" in r)'),false);
});

test('a refused rename restores the field and says why',async()=>{
 let answer={status:400,body:{error:'invalid lamp name'}};
 const app=await namedRoom({namePost:()=>{if(answer instanceof Error)throw answer;return answer}});await app.advance(100);
 const menu=await openLampCard(app,'play-left');
 let input=await typeLampName(app,'New name');
 assert.equal(input.value,'Hue Play Left','the field is restored');
 assert.equal(app.run('lamps.find(l=>l.id==="play-left").name'),'Hue Play Left');
 assert.equal(app.$('#toast').textContent,'Name not accepted');
 answer={status:503,body:{error:'names unavailable'}};
 input=await typeLampName(app,'Other name');
 assert.equal(input.value,'Hue Play Left');assert.equal(app.$('#toast').textContent,'Name not saved');
 answer=new Error('offline');
 input=await typeLampName(app,'Third name');
 assert.equal(input.value,'Hue Play Left');assert.equal(app.$('#toast').textContent,'Name not saved');
 // A name past the lamp's limit is not sent.
 const before=app.requests.names.filter(r=>r.method==='POST').length;
 input=await typeLampName(app,'x'.repeat(33));
 assert.equal(app.requests.names.filter(r=>r.method==='POST').length,before);
 assert.equal(input.value,'Hue Play Left');assert.equal(app.$('#toast').textContent,'Name is too long');
 // An empty name only restores the field.
 input=await typeLampName(app,'   ');
 assert.equal(input.value,'Hue Play Left');assert.equal(app.requests.names.filter(r=>r.method==='POST').length,before);
 assert.equal(menu.hidden,false,'the card stays open');
 assert.deepEqual(app.server.names,{});
});

test('a pasted name past the limit is refused, never saved cut',async()=>{
 const app=await namedRoom();await app.advance(100);
 const posts=()=>app.requests.names.filter(r=>r.method==='POST').map(r=>r.body);
 await openLampCard(app,'play-left');
 let input=await pasteLampName(app,'H'.repeat(33));
 assert.deepEqual(posts(),[],'nothing is sent');
 assert.equal(input.value,'Hue Play Left');assert.equal(app.$('#toast').textContent,'Name is too long');
 // The limit counts characters (code points), not UTF-16 units: 32 emoji fit a Hue lamp.
 input=await pasteLampName(app,'\u{1F4A1}'.repeat(32));
 assert.deepEqual(posts(),[{light:'play-left',name:'\u{1F4A1}'.repeat(32)}]);
 app.run('closeObjectMenu()');
 await openLampCard(app,'govee-left');
 input=await pasteLampName(app,'G'.repeat(65));
 assert.equal(posts().length,1,'a 65-character Govee name is not sent');
 assert.equal(input.value,'Govee Left');assert.equal(app.$('#toast').textContent,'Name is too long');
 await pasteLampName(app,'G'.repeat(64));
 assert.deepEqual(posts()[1],{light:'govee-left',name:'G'.repeat(64)});
 assert.deepEqual(app.server.names,{'play-left':'\u{1F4A1}'.repeat(32),'govee-left':'G'.repeat(64)});
});

test('a rename answer keeps a name typed while it was pending',async()=>{
 let release;
 const app=await namedRoom({namePost:()=>new Promise(resolve=>{release=resolve})});await app.advance(100);
 const menu=await openLampCard(app,'play-left');
 const input=await typeLampName(app,'First');
 // The owner types again before the answer comes.
 input.value='Second draft';
 release({status:200,body:{names:{'play-left':'First'}}});await app.settle();
 assert.equal(app.run('lamps.find(l=>l.id==="play-left").name'),'First');
 assert.equal(menu.querySelector('.card-name'),input);
 assert.equal(input.value,'Second draft','the draft stays');
 // A refusal says why and keeps the draft as well.
 await typeLampName(app,'Third');
 input.value='Fourth draft';
 release({status:503,body:{error:'names unavailable'}});await app.settle();
 assert.equal(input.value,'Fourth draft');assert.equal(app.$('#toast').textContent,'Name not saved');
 // A field that still holds the sent name is set to the stored one.
 await typeLampName(app,'  Fifth  ');
 release({status:200,body:{names:{'play-left':'Fifth'}}});await app.settle();
 assert.equal(input.value,'Fifth');
});

// A name server that answers when the test says so, in order.
async function pendingNames(){
 const waiting=[];
 const app=await namedRoom({names:{'play-left':'Desk'},namePost:()=>new Promise(resolve=>waiting.push(resolve))});await app.advance(100);
 const sent=()=>app.requests.names.filter(r=>r.method==='POST').map(r=>r.body.name);
 const answer=async name=>{app.server.names['play-left']=name;waiting.shift()({status:200,body:{names:{'play-left':name}}});await app.settle()};
 const refuse=async()=>{waiting.shift()({status:503,body:{error:'names unavailable'}});await app.settle()};
 const field=()=>app.$('#object-menu').querySelector('.card-name');
 return {app,sent,answer,refuse,field};
}

test('a card opened again while a rename is pending ends with the new name',async()=>{
 for(const how of ['reopened','refreshed']){
  const {app,sent,answer,refuse,field}=await pendingNames();
  const again=async()=>{
   if(how==='reopened'){app.run('closeObjectMenu()');await openLampCard(app,'play-left')}
   else{app.run('refreshCard()');await app.advance(100)}
  };
  await openLampCard(app,'play-left');const first=await typeLampName(app,'Lamp');
  await again();
  assert.notEqual(field(),first,how);
  // Enter in the untouched field is no new choice.
  app.dispatch(field(),'keydown',{key:'Enter'});await app.settle();
  await answer('Lamp');
  assert.equal(field().value,'Lamp',how);assert.deepEqual(sent(),['Lamp'],how);
  // A refused name leaves the stored one in the new field.
  await typeLampName(app,'Shelf');await again();await refuse();
  assert.equal(field().value,'Lamp',how);
  // A draft in the new field stays.
  await typeLampName(app,'Window');await again();field().value='My draft';await answer('Window');
  assert.equal(field().value,'My draft',how);
 }
});

test('the last name chosen while a rename is pending wins, the old name too',async()=>{
 const {app,sent,answer,field}=await pendingNames();
 await openLampCard(app,'play-left');
 await typeLampName(app,'Lamp');
 await typeLampName(app,'Desk');
 assert.deepEqual(sent(),['Lamp'],'one request at a time');
 await answer('Lamp');
 assert.deepEqual(sent(),['Lamp','Desk']);assert.equal(field().value,'Desk','the choice stays in the field');
 await answer('Desk');
 assert.equal(field().value,'Desk');assert.equal(app.run('lamps.find(l=>l.id==="play-left").name'),'Desk');
 // Only the last of several choices follows.
 await typeLampName(app,'One');await typeLampName(app,'Two');await typeLampName(app,'Three');
 await answer('One');await answer('Three');
 assert.deepEqual(sent().slice(2),['One','Three']);assert.equal(field().value,'Three');
});

test('a rename that gets no answer ends and the name chosen meanwhile is sent',async()=>{
 const sent=[];
 const app=await namedRoom({names:{'play-left':'Desk'},namePost:(body,server,options)=>{
  sent.push(body.name);
  if(body.name!=='Lamp')return null;
  return new Promise((_,reject)=>options.signal.addEventListener('abort',()=>reject(new Error('aborted'))));
 }});await app.advance(100);
 await openLampCard(app,'play-left');const input=await typeLampName(app,'Lamp');
 await typeLampName(app,'Shelf');assert.deepEqual(sent,['Lamp']);
 await app.advance(10000);
 assert.deepEqual(sent,['Lamp','Shelf']);assert.equal(input.value,'Shelf');
 // The server can tell that the held-up request is the older one.
 const [first,second]=app.requests.renameOrder;
 assert.match(first.client,/^[0-9a-f]+$/);assert.equal(second.client,first.client);assert.ok(second.seq>first.seq);
 // Without a newer choice the stored name comes back with a reason.
 await typeLampName(app,'Lamp');await app.advance(10000);
 assert.equal(input.value,'Shelf');assert.equal(app.$('#toast').textContent,'Name not saved');
});

test('an unusable name typed while a rename is pending gives way to the answer',async()=>{
 for(const bad of ['   ','x'.repeat(33)]){
  const {app,sent,answer,refuse,field}=await pendingNames();
  await openLampCard(app,'play-left');
  await typeLampName(app,'Lamp');await typeLampName(app,bad);
  await answer('Lamp');
  assert.equal(field().value,'Lamp');
  await typeLampName(app,'Shelf');await typeLampName(app,bad);
  await refuse();
  assert.equal(field().value,'Lamp','the stored name after a refusal');
  assert.deepEqual(sent(),['Lamp','Shelf']);
 }
});

test('a lamp the core does not drive cannot be renamed',async()=>{
 // The core cannot take it when the page opens, so it stays not connected.
 const app=await namedRoom({live:()=>liveOk({lights:coreLights().filter(l=>l.id!==discovered().id)}),lights:()=>({status:503,body:{accepted:false}})});await app.advance(1000);
 await openLampCard(app,discovered().id);
 assert.equal(app.$('#object-menu').querySelector('.card-name').readOnly,true);
});

test('a drawn lamp rename stays a layout edit with undo',async()=>{
 const app=await namedRoom();await app.advance(1000);
 const menu=await openLampCard(app,'virtual-lamp1');
 assert.equal(menu.querySelector('.card-name').getAttribute('maxlength'),'35');
 await typeLampName(app,'  Bookshelf  ');
 assert.equal(app.requests.names.filter(r=>r.method==='POST').length,0,'no name store request');
 assert.equal(app.run('lamps.find(l=>l.id==="virtual-lamp1").name'),'Bookshelf');
 await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices.find(r=>r.id==='virtual-lamp1').name,'Bookshelf','the layout row keeps it');
 app.run('closeObjectMenu()');
 await app.click(app.$('#undo'));await app.advance(300);
 assert.equal(app.run('lamps.find(l=>l.id==="virtual-lamp1").name'),'Shelf','undo brings the old name back');
 assert.equal(app.posts.at(-1).body.devices.find(r=>r.id==='virtual-lamp1').name,'Shelf');
});

test('a stale save merges the second configuration field by field',async()=>{
 const app=await harness();
 const base=canonical(saved()),local=json(app,'pack()'),remote=canonical(saved());
 delete base.syncFalloff;delete base.sceneFalloff;delete remote.syncFalloff;delete remote.sceneFalloff;
 local.sceneFalloff=true;local.devices[0].sceneScale=30;remote.devices[1].scale=10;
 const merged=JSON.parse(app.run('JSON.stringify(mergeLayouts('+JSON.stringify(base)+','+JSON.stringify(local)+','+JSON.stringify(remote)+'))'));
 assert.equal(merged.sceneFalloff,true);assert.equal(merged.syncFalloff,undefined,'a default switch is not a change');
 assert.equal(merged.devices[0].sceneScale,30);assert.equal(merged.devices[1].scale,10);
});

test('fromLayout reads version 6 and version 7 screens and pack writes the screen from the monitor lamp',async()=>{
 const app=await harness();
 const old=saved();old.version=6;old.monitorInches=43;
 const fromOld=json(app,'fromLayout('+JSON.stringify(old)+').environment.inches');
 assert.equal(fromOld,43);
 const current=canonical(old);current.screen.inches=40;
 assert.equal(json(app,'fromLayout('+JSON.stringify(current)+').environment.inches'),40);
 assert.equal(json(app,'fromLayout('+JSON.stringify(current)+').lamps.find(l=>l.id==="hue-monitor").x'),0);
 // The monitor lamp's position is the screen position.
 app.run('lamps.find(l=>l.id==="hue-monitor").x=-20;lamps.find(l=>l.id==="hue-monitor").h=125');
 const packed=json(app,'pack()');
 assert.deepEqual(packed.screen.positionCm,{x:80,height:125,depth:15});
 assert.deepEqual(packed.devices.find(r=>r.id==='hue-monitor').positionCm,{x:80,height:125,depth:15});
 assert.equal('monitorInches' in packed,false);
});

test('version 8 keeps the desk id and place; a room with only lamps or a hanging display opens',async()=>{
 const app=await harness();
 const layout=canonical(saved());
 layout.furniture=[{id:'piece-12345678',kind:'desk',x:100,width:140,height:75,depth:0,deep:70}];
 layout.screen.on='piece-12345678';
 const model=json(app,'fromLayout('+JSON.stringify(layout)+').environment');
 assert.deepEqual([model.desk,model.display,model.width,model.height,model.support],[true,true,140,75,'piece-12345678']);
 app.run('applyModel(fromLayout('+JSON.stringify(layout)+'));environment.width=150');
 const packed=json(app,'pack()');
 assert.deepEqual(packed.furniture,[{id:'piece-12345678',kind:'desk',x:100,width:150,height:75,depth:0,deep:70}]);
 assert.deepEqual([packed.version,packed.screen.on],[10,'piece-12345678']);
 // Lamps only: no desk, no display.
 const bare={...structuredClone(layout),furniture:[]};delete bare.screen;
 const empty=json(app,'fromLayout('+JSON.stringify(bare)+').environment');
 assert.deepEqual([empty.desk,empty.display],[false,false]);
 app.run('applyModel(fromLayout('+JSON.stringify(bare)+'))');
 const packedBare=json(app,'pack()');
 assert.deepEqual(packedBare.furniture,[]);assert.equal('screen' in packedBare,false);
 // A display hanging in a room without a desk.
 const hanging={...structuredClone(layout),furniture:[],screen:{...layout.screen,on:null}};
 assert.deepEqual(json(app,'(m=>[m.desk,m.display])(fromLayout('+JSON.stringify(hanging)+').environment)'),[false,true]);
 // A desk off the room axis keeps its place; its zone and Sync Box are relative to it.
 const offset={...structuredClone(layout),furniture:[{...layout.furniture[0],x:110}],syncZone:{version:1,points:[{u:-2,h:0},{u:2,h:0},{u:2,h:-65},{u:1,h:-15},{u:-1,h:-15},{u:-2,h:-65}]}};
 app.run('applyModel(fromLayout('+JSON.stringify(offset)+'))');
 assert.equal(json(app,'environment.deskX'),10);
 assert.equal(json(app,'zonePoints("sync")[3].x'),10+70,'u=1 is the right edge of the desk at x 110');
 const moved=json(app,'pack()');
 assert.equal(moved.furniture[0].x,110);assert.deepEqual(moved.syncZone,offset.syncZone);
 // A display added to the desk stands in its middle; the desk view (Show the whole room
 // toggles back to it) widens to the desk.
 app.run('environment.display=false;render();addFurniture("monitor")');
 assert.equal(json(app,'pack()').screen.positionCm.x,110);
 app.run('environment.deskX=200;render()');
 const view=json(app,'(()=>{const r=roomBox(),v=deskView(r),w=r.w/v.z,h=r.h/v.z;return [v.cx-w/2,v.cy-h/2,w,h]})()');
 assert.ok(view[0]+view[2]>=500+(200+70)*3.3,'the desk at x 300 is inside the desk view');
 // In a room without lamps the desk view fits a 65-inch display on a narrow desk at x 300,
 // whose resize handle lies beyond the desk.
 app.run('lamps=[];environment.width=80;environment.deskX=200;environment.inches=65;environment.display=false;render();addFurniture("monitor")');
 const wide=json(app,'(()=>{const r=roomBox(),v=deskView(r),w=r.w/v.z,h=r.h/v.z;return [v.cx-w/2,v.cy-h/2,w,h]})()');
 assert.ok(wide[0]+wide[2]>=500+(200+json(app,'monitorWidthCm(65)')/2)*3.3+30,'the display and its handle are inside the desk view');
 app.run('environment.width=140');
 // A desk is added at the room axis; a display that would miss its top moves onto it.
 app.run('environment.inches=32;environment.deskX=10;strip().x=400;removeFurniture("desk");addFurniture("desk")');
 const both=json(app,'pack()');
 assert.equal(both.furniture[0].x,100);
 assert.ok(Math.abs(both.screen.positionCm.x-100)<=70,'the display stands on the tabletop');
 app.run('environment.display=false;removeFurniture("desk");addFurniture("desk")');
 assert.equal(json(app,'pack()').furniture[0].x,100);
 // A display on a cabinet, or hanging over a desk, is not drawn yet.
 const cabinet={...structuredClone(layout),furniture:[...layout.furniture,{id:'piece-0000abcd',kind:'cabinet',x:300,width:60,height:50,depth:0,deep:40}]};
 assert.deepEqual(json(app,'fromLayout('+JSON.stringify(cabinet)+').environment.cabinets'),[{id:'piece-0000abcd',kind:'cabinet',x:200,width:60,height:50,depth:0,deep:40}]);
 assert.equal(app.run('fromLayout('+JSON.stringify({...cabinet,screen:{...cabinet.screen,on:'piece-0000abcd'}})+')'),null);
 assert.equal(app.run('fromLayout('+JSON.stringify({...layout,screen:{...layout.screen,on:null}})+')'),null);
});

test('a 65-inch display (a TV) keeps its size through an edit',async()=>{
 const app=await harness();
 const layout=canonical(saved());layout.screen={...layout.screen,inches:65};
 app.run('applyModel(fromLayout('+JSON.stringify(layout)+'))');
 assert.equal(app.run('environment.inches'),65);
 app.run('lamps[0].scale=40');
 const packed=json(app,'pack()');
 assert.equal(packed.screen.inches,65);
 assert.equal('kind' in packed.screen,false,'one display kind');
 app.run('select("monitor");changeField("inches",120)');
 assert.equal(app.run('environment.inches'),100,'a display is 19-100 inches');
});

test('a local resize keeps a remote change of the screen support',async()=>{
 const app=await harness();
 const merge=(base,local,remote)=>JSON.parse(app.run('JSON.stringify(mergeLayouts('+JSON.stringify(base)+','+JSON.stringify(local)+','+JSON.stringify(remote)+'))'));
 const base=canonical(saved()),local=json(app,'pack()'),remote=canonical(saved());
 local.screen.inches=40;
 remote.furniture=[{id:'piece-0000beef',kind:'desk',x:100,width:160,height:85}];remote.screen.on='piece-0000beef';
 const merged=merge(base,local,remote);
 assert.deepEqual([merged.screen.on,merged.screen.inches],['piece-0000beef',40]);
 assert.deepEqual(merged.furniture.map(p=>p.id),['piece-0000beef']);
});

test('a room thumbnail draws the desk around its own centre',async()=>{
 const app=await harness();
 const layout=flat();layout.furniture[0]={...layout.furniture[0],x:250,width:80};layout.screen.positionCm.x=250;
 const svg=app.run('roomThumb('+JSON.stringify(layout)+')');
 const desk=/class="rc-desk" x="([\d.]+)"[^>]*width="([\d.]+)"/.exec(svg),screen=/class="rc-screen" x="([\d.]+)"[^>]*width="([\d.]+)"/.exec(svg);
 const centre=m=>+m[1]+ +m[2]/2;
 assert.ok(Math.abs(centre(desk)-centre(screen))<0.01,'the screen stands in the middle of its desk');
 // A desk far right still fits the card.
 layout.furniture[0].x=400;layout.screen.positionCm.x=400;
 const far=app.run('roomThumb('+JSON.stringify(layout)+')'),edge=/class="rc-desk" x="([\d.]+)"[^>]*width="([\d.]+)"/.exec(far);
 assert.ok(+edge[1]>=0&&+edge[1]+ +edge[2]<=200,'the desk is inside the 200-wide card');
 // A tall TV fits too.
 layout.screen={...layout.screen,inches:100,positionCm:{x:400,height:235}};
 const tall=/class="rc-screen" x="[\d.]+" y="(-?[\d.]+)"/.exec(app.run('roomThumb('+JSON.stringify(layout)+')'));
 assert.ok(+tall[1]>=0,'the top of the TV is inside the card');
});

test('a room this page cannot draw yet is never overwritten',async()=>{
 const layout=canonical(saved());layout.furniture.push({id:'piece-0000abcd',kind:'cabinet',x:300,width:60,height:50});layout.screen.on='piece-0000abcd';
 const app=await harness({layout});
 assert.equal(app.$('#toast').textContent,'Light Studio cannot edit the furniture of this room yet');
 // An edit is kept in this browser only.
 app.run('environment.width=200;save()');await app.advance(300);
 assert.equal(app.posts.length,0);
});

test('a stale save merges a remote screen change like one field',async()=>{
 const app=await harness();
 const merge=(base,local,remote)=>JSON.parse(app.run('JSON.stringify(mergeLayouts('+JSON.stringify(base)+','+JSON.stringify(local)+','+JSON.stringify(remote)+'))'));
 const base=canonical(saved()),local=json(app,'pack()'),remote=canonical(saved());
 remote.screen.inches=40;
 assert.equal(merge(base,local,remote).screen.inches,40,'a remote size change survives an untouched local screen');
 local.screen.inches=34;
 assert.equal(merge(base,local,remote).screen.inches,34,'a local size change wins');
 const untouched=json(app,'pack()'),moved=canonical(saved());
 moved.screen.positionCm={x:60,height:120};
 assert.deepEqual(merge(base,untouched,moved).screen.positionCm,{x:60,height:120});
 // A baseline saved before version 7 carries monitorInches: it does not count as a local change.
 const old=saved();old.version=6;
 assert.equal(merge(old,json(app,'pack()'),remote).screen.inches,40);
 assert.equal('monitorInches' in merge(old,json(app,'pack()'),remote),false);
});

test('an unlit lens or zone shows black under the light',async()=>{
 const app=await harness({live:liveOk({sync:{state:'off'},lamps:{'play-left':lit([[255,0,0]],{source:'scene-output',on:false})}})});
 const node=app.lamp('play-left'),off=node.querySelector('.lens-off');
 assert.ok(off,'a black lens is drawn');
 let inside=false;for(let n=off.parentNode;n&&n!==node;n=n.parentNode)if(n.getAttribute?.('data-sync-power')!=null)inside=true;
 assert.ok(!inside,'outside the brightness groups, so it shows when the lamp is off');
 assert.equal(node.querySelector('[data-sync-power]').getAttribute('opacity'),'0');
 for(const id of ['govee-left','hue-monitor'])assert.ok(app.lamp(id).querySelector('.lens-off'),id);
});

test('the desk, monitor and zone are edited in place and saved in layout units',async()=>{
 const app=await harness({syncBox:fakeBox(BOX).api});
 app.run('select("desk")');app.run('changeField("height",90)');
 await app.advance(300);
 const body=app.posts.at(-1).body;
 assert.deepEqual(body.furniture,[{id:'piece-00000001',kind:'desk',x:100,width:160,height:90,depth:0,deep:70}]);assert.deepEqual(body.devices[2].positionCm,{x:100,height:115,depth:15},'the monitor rides on the tabletop');
 app.run('select("monitor")');app.run('changeField("inches",34)');await app.advance(300);
 assert.equal(app.posts.at(-1).body.screen.inches,34);assert.equal(app.posts.at(-1).body.monitorInches,undefined);
 await startSync(app);app.run('select("zone")');
 const before=app.run('JSON.stringify(zonePoints())');
 app.run('drag={handle:"zp-3",before:snapshot(),moved:false};dragHandle("zp-3",{x:500+90*3.3,y:740-70*3.3});');
 app.dispatch(app.stage,'pointerup');await app.advance(300);
 const zone=app.posts.at(-1).body.syncZone;
 assert.equal(zone.version,1);assert.equal(zone.points[3].u,90/80);assert.equal(zone.points[3].h,-20);
 assert.notEqual(app.run('JSON.stringify(zonePoints())'),before);
 assert.equal(app.run('validSyncZone({version:1,points:[{u:0,h:0},{u:1,h:0},{u:1,h:-1},{u:2,h:-2},{u:-1,h:-2},{u:0,h:-1}]})'),false);
});

test('names from discovery are escaped in the room and the panel',async()=>{
 const remote=saved();remote.devices.push({id:discovered().id,name:'<img src=x onerror=alert(1)>',model:'H6076',shape:'floor',zones:7,scale:45,positionCm:{x:150,height:60}});
 const app=await harness({layout:remote});
 await app.click(app.$('#list-toggle'));
 assert.equal(app.document.querySelectorAll('img').length,0);
 assert.match(app.$('#lamp-panel').textContent,/<img src=x onerror=alert\(1\)>/);
});

// ---------------------------------------------------------------- Sync Box --
const BOX={state:'ready',syncing:false,name:'Sync Box 8K',ip:'192.168.10.101'};
const WAITING=liveOk({sync:{state:'waiting',reason:'no_frames',blockers:[]}});
// A fake Light Studio Sync Box API: state moves the way the server moves it.
function fakeBox(start={state:'none'}){
 const box={status:structuredClone(start),pressAfter:Infinity,polls:0};
 box.api=(url,body)=>{
  if(url==='/api/sync-box'){
   if(box.status.state==='connecting'&&++box.polls>=box.pressAfter)box.status={...BOX};
   else if(box.status.state==='connecting')box.status={...box.status,remaining:box.status.remaining-1};
   return box.status;
  }
  if(url==='/api/sync-box/find')return {boxes:[{ip:BOX.ip,name:BOX.name}]};
  if(url==='/api/sync-box/pair'){if(body.ip==='8.8.8.8')return {status:400,body:{error:'invalid'}};box.status={state:'connecting',remaining:30,name:BOX.name,ip:body.ip};box.polls=0;return box.status}
  if(url==='/api/sync-box/cancel'){box.status={state:'none'};return box.status}
  if(url==='/api/sync-box/sync'){if(box.offline)return {status:503,body:{...box.status,state:'offline'}};if(box.silent)return {status:503,body:box.status};box.status={...box.status,syncing:body.active};return box.status}
  if(url==='/api/sync-box/forget'){box.status={state:'none'};return box.status}
  assert.fail('unexpected '+url);
 };
 return box;
}
// The corner bar: the one Sync status, then the one action.
const status=app=>app.$('#sync-status span').textContent;
const action=app=>{const act=app.$('#sync-box .box-act');return act.hidden?'':act.textContent.trim()};
const actionButton=app=>app.$('#sync-box .box-act button');
const said=app=>{const el=app.$('#sync-box .box-said');return el.hidden?'':el.textContent.trim()};
// The settings view follows the Sync Box: a box that syncs from the start puts the page in
// the Sync view at its first poll; Start Sync and Stop Sync switch it on a ready box.
const syncingBox=()=>fakeBox({...BOX,syncing:true}).api;
async function startSync(app){
 assert.equal(action(app),'Start Sync');await app.click(actionButton(app));
 assert.equal(app.run('mode'),'sync','Start Sync shows the Sync view');
}
async function stopSync(app){
 assert.equal(action(app),'Stop Sync');await app.click(actionButton(app));
 assert.equal(app.run('mode'),'placement','Stop Sync shows the view without Sync');
}

test('no switch chooses the view; the Sync status and Start/Stop are in the Sync bar at the bottom',async()=>{
 const app=await harness({syncBox:fakeBox(BOX).api});
 for(const gone of ['#sync-tool','#scene-toggle','.toolbar'])assert.equal(app.$(gone),null,gone+' is gone');
 const bar=app.$('#sync-box');
 assert.ok(bar.classList.contains('sync-bar')&&bar.classList.contains('box-corner'));
 assert.equal(bar.parentNode,app.$('#app'),'the bar is not in the header');assert.equal(bar.closest('.header'),null);
 assert.ok(bar.querySelector('.box-bar #sync-status'),'the Sync status');
 assert.equal(action(app),'Start Sync');assert.ok(bar.querySelector('.box-bar .box-act [data-box="toggle"]'),'Start/Stop beside it');
 assert.ok(bar.querySelector('.box-said')&&bar.querySelector('#box-card'),'the bar keeps its line and card');
 // The header: the app name and the draft status on the left, the room button on the right.
 assert.ok(app.$('.header .brand #draft-status'));assert.equal(app.$('.brand #room-switch'),null);
 assert.ok(app.$('.header > .room > #room-switch .room-icon'),'the room button has a home icon');
 assert.deepEqual(app.$('#room-switch').children.map(n=>n.id||n.getAttribute('class')),['room-icon','room-name','room-box','room-chevron']);
 assert.match(fs.readFileSync(path.join(STATIC,'style.css'),'utf8'),/\.app\.no-sync #sync-box,\.app\.room-pending #sync-box\{display:none\}/,'a room without the Sync Box, or a room not known yet, hides the bar');
});

test('without a box the corner shows Connect, and the adapter status only once Sync is attempted',async()=>{
 const app=await harness();
 assert.equal(status(app),'Syncing');
 assert.equal(action(app),'Connect Sync Box');
 const idle=await harness({live:liveOk({sync:{state:'off',reason:'explicit_stop'}})});
 assert.equal(idle.$('#sync-status').hidden,true,'Not syncing next to Connect is not news');
 assert.equal(action(idle),'Connect Sync Box');
 const waiting=await harness({live:WAITING});
 assert.equal(waiting.$('#sync-status').hidden,false);
});

test('controls in the box card have no tooltips that repeat their words',async()=>{
 const app=await harness({syncBox:fakeBox().api});
 await app.click(app.$('#sync-box [data-box="connect"]'));
 app.run('annotateTooltips()');
 assert.deepEqual(app.$('#box-card').querySelectorAll('[data-tooltip]').map(n=>n.dataset.tooltip),[]);
});

test('the card connects the box found on the network in two steps, all inside the corner',async()=>{
 const box=fakeBox();box.pressAfter=3;
 const app=await harness({syncBox:box.api});
 await app.click(app.$('#sync-box [data-box="connect"]'));
 const card=app.$('#box-card');
 assert.equal(card.hidden,false);
 assert.equal(app.$('#sync-box').classList.contains('open'),true);
 assert.match(card.textContent,/1Choose your Sync BoxFound on this network:/);
 const row=card.querySelector('[data-box-ip]');assert.match(row.textContent,/Sync Box 8K.*192\.168\.10\.101/);
 await app.click(row);
 assert.deepEqual(app.requests.box.at(-1),{url:'/api/sync-box/pair',body:{ip:'192.168.10.101'},at:app.now()});
 assert.ok(card.querySelector('.box-step.done'),'step 1 is ticked');
 assert.match(card.querySelector('.box-step.active').textContent,/Hold the button on the box/);
 assert.equal(card.querySelector('.box-ring b').textContent,'30');
 assert.equal(status(app),'Connecting…');
 await app.advance(1000);
 assert.equal(card.querySelector('.box-ring b').textContent,'29','the countdown follows the server');
 await app.advance(2000);
 assert.equal(said(app),'Connected');
 assert.equal(card.hidden,true);
 assert.equal((status(app)+' | '+action(app)),'Sync off | Start Sync');
 assert.equal(app.$('#toast').textContent,'','nothing is said at the bottom');
 await app.advance(4000);assert.equal(said(app),'');
});

test('Start Sync reads Starting until frames arrive, then Syncing',async()=>{
 let live=WAITING;let release;const box=fakeBox(BOX);
 const app=await harness({live:()=>live,syncBox:(url,body)=>url==='/api/sync-box/sync'?new Promise(done=>{release=()=>done(box.api(url,body))}):box.api(url,body)});
 assert.equal(status(app)+' | '+action(app),'Sync off | Start Sync','the adapter health is not news while Sync is off');
 await app.click(actionButton(app));
 assert.equal(status(app)+' | '+action(app),'Starting… | Start Sync');
 assert.ok(actionButton(app).disabled,'one change at a time');
 const sent=app.requests.box.length;await app.click(actionButton(app));assert.equal(app.requests.box.length,sent);
 release();await app.settle();
 assert.equal(status(app)+' | '+action(app),'Starting… | Stop Sync','the box runs Sync, the frames are still to come');
 await app.advance(10000);
 assert.equal(status(app),'Starting…');
 live=liveOk();await app.advance(200);
 assert.equal(status(app),'Syncing');
 assert.equal(app.$('#sync-status').dataset.level,'ok');
});

test('Sync that never gets frames says so after its start time',async()=>{
 const box=fakeBox(BOX);
 const app=await harness({live:WAITING,syncBox:box.api});
 await app.click(actionButton(app));
 await app.advance(19000);assert.equal(status(app),'Starting…');
 await app.advance(1500);assert.equal(status(app),'Waiting for frames');
});

test('Stop Sync reads Stopping, then Sync off however the stream winds down',async()=>{
 let release;const box=fakeBox({...BOX,syncing:true});
 const app=await harness({syncBox:(url,body)=>url==='/api/sync-box/sync'?new Promise(done=>{release=()=>done(box.api(url,body))}):box.api(url,body)});
 assert.equal(status(app)+' | '+action(app),'Syncing | Stop Sync');
 await app.click(actionButton(app));
 assert.equal(status(app)+' | '+action(app),'Stopping… | Stop Sync');
 release();await app.settle();
 assert.equal(status(app)+' | '+action(app),'Sync off | Start Sync');
 app.context.liveSnapshot=null;
});

test('a Stop refused while the Sync Box is busy says so and can be tried again',async()=>{
 let busy=true;const box=fakeBox({...BOX,syncing:true});
 const app=await harness({syncBox:(url,body)=>url==='/api/sync-box/sync'&&busy?{status:503,body:{error:'sync command busy'}}:box.api(url,body)});
 assert.equal(action(app),'Stop Sync');
 await app.click(actionButton(app));
 assert.equal(said(app),'Sync Box is busy · try again');
 assert.equal(action(app),'Stop Sync','still syncing: Stop stays');
 assert.equal(actionButton(app).disabled,false,'the button can be used again');
 busy=false;await app.click(actionButton(app));
 assert.equal(status(app)+' | '+action(app),'Sync off | Start Sync');
 app.context.liveSnapshot=null;
});

test('a box that does not answer is offline without an action, and a failed Start says so in the corner',async()=>{
 const box=fakeBox(BOX);
 const app=await harness({syncBox:box.api});
 box.silent=true;
 await app.click(actionButton(app));
 assert.equal(said(app),'The Sync Box did not respond');
 assert.equal(status(app),'Sync off');
 box.silent=false;box.offline=true;
 await app.click(actionButton(app));
 assert.equal(status(app)+' | '+action(app),'Sync Box offline | ');
 assert.equal(app.$('#toast').textContent,'');
});

test('another page sees Starting while the box switches',async()=>{
 const box=fakeBox({...BOX,changing:true});
 const app=await harness({syncBox:box.api});
 assert.equal(status(app),'Starting…');
 assert.ok(actionButton(app).disabled);
 box.status={...BOX,syncing:true};
 await app.advance(3000);
 assert.equal(status(app)+' | '+action(app),'Syncing | Stop Sync');
});

test('an address can be typed, and a wrong one is explained at its step',async()=>{
 const box=fakeBox();
 const app=await harness({syncBox:(url,body)=>url==='/api/sync-box/find'?{boxes:[]}:box.api(url,body)});
 await app.click(app.$('#sync-box [data-box="connect"]'));
 const card=app.$('#box-card');
 assert.match(card.textContent,/None found\. Enter its IP address/);
 const input=card.querySelector('#box-ip');input.value='8.8.8.8';app.dispatch(input,'input');
 await app.press(input,'Enter');
 assert.match(card.querySelector('.note.bad').textContent,/Enter an address on this network/);
 assert.equal(app.$('#toast').textContent,'');
 const again=card.querySelector('#box-ip');assert.equal(again.value,'8.8.8.8','the typed address stays');
 again.value=' 192.168.10.101 ';app.dispatch(again,'input');
 assert.equal(card.querySelector('.note.bad'),null,'typing clears the error');
 await app.click(card.querySelector('[data-box="address"]'));
 assert.deepEqual(app.requests.box.at(-1).body,{ip:'192.168.10.101'});
 assert.match(card.textContent,/Hold the button/);
});

test('Escape while connecting stops asking the box',async()=>{
 const box=fakeBox();
 const app=await harness({syncBox:box.api});
 await app.click(app.$('#sync-box [data-box="connect"]'));
 await app.click(app.$('#box-card [data-box-ip]'));
 await app.press(app.$('#box-card'),'Escape');
 assert.equal(app.requests.box.at(-1).url,'/api/sync-box/cancel');
 assert.equal(app.$('#box-card').hidden,true);
 assert.equal(action(app),'Connect Sync Box');
});

test('a missed button press offers Try again',async()=>{
 const box=fakeBox({state:'timeout',name:BOX.name,ip:BOX.ip});
 const app=await harness({syncBox:box.api});
 app.run('openBoxCard("connect")');await app.settle();
 assert.match(app.$('#box-card').textContent,/not held in time/);
 await app.click(app.$('#box-card [data-box="retry"]'));
 assert.deepEqual(app.requests.box.at(-1),{url:'/api/sync-box/pair',body:{ip:BOX.ip},at:app.now()});
});

test('the status opens the box details, where Forget asks first',async()=>{
 const box=fakeBox(BOX);
 const app=await harness({syncBox:box.api});
 await app.click(app.$('#sync-status'));
 const card=app.$('#box-card');
 assert.match(card.textContent,/Sync Box 8K192\.168\.10\.101Forget Sync Box/);
 await app.click(card.querySelector('[data-box="forget"]'));
 assert.ok(!app.requests.box.some(r=>r.url==='/api/sync-box/forget'),'nothing is forgotten before the confirmation');
 await app.click(card.querySelector('[data-box="forget-cancel"]'));
 await app.click(card.querySelector('[data-box="forget"]'));
 await app.click(card.querySelector('[data-box="forget-yes"]'));
 assert.equal(app.requests.box.at(-1).url,'/api/sync-box/forget');
 assert.equal(action(app),'Connect Sync Box');
 assert.equal(said(app),'Sync Box forgotten');
});

test('the corner follows the box and stops asking while the page is hidden',async()=>{
 const box=fakeBox(BOX);
 const app=await harness({syncBox:box.api});
 box.status={...BOX,syncing:true};
 await app.advance(3000);
 assert.equal(status(app)+' | '+action(app),'Syncing | Stop Sync','Sync started elsewhere and frames already flow');
 box.status={state:'unauthorized',name:BOX.name,ip:BOX.ip};
 await app.advance(3000);
 assert.equal(status(app)+' | '+action(app),'Sync Box disconnected | Reconnect');
 await app.visible(false);
 const asked=app.requests.box.length;
 await app.advance(10000);
 assert.equal(app.requests.box.length,asked);
 await app.visible(true);
 assert.equal(app.requests.box.length,asked+1);
});

test('Start Sync shows the Sync view before the box answers, Stop leaves it, a failed Start returns',async()=>{
 let release=null;const box=fakeBox(BOX);
 const hold=(url,body)=>url==='/api/sync-box/sync'?new Promise(done=>{release=()=>done(box.api(url,body))}):box.api(url,body);
 const app=await harness({syncBox:hold});
 const view=()=>app.run('mode')+(app.$('#app').classList.contains('sync-mode')?'+class':'');
 const fade=()=>app.$('#app').querySelector('.scene-snapshot.mode-fade');
 assert.equal(view(),'placement');assert.equal(fade(),null,'the first box state needs no fade');
 await app.click(actionButton(app));
 assert.equal(app.requests.box.at(-1).url,'/api/sync-box/sync');
 assert.equal(view(),'sync+class','the view switches at the press, before the answer');
 assert.ok(fade(),'the old view fades out over the new one');
 await app.advance(3000);
 assert.equal(view(),'sync+class','a poll that still reads Sync off does not take the view back');
 assert.equal(fade(),null,'the fade is gone after 600 ms');
 release();await app.settle();
 assert.equal(view(),'sync+class');assert.equal(action(app),'Stop Sync');
 await app.click(actionButton(app));
 assert.equal(view(),'placement','Stop switches back at the press');
 release();await app.settle();
 assert.equal(view(),'placement');assert.equal(action(app),'Start Sync');
 // A refused Start: the box keeps Sync off and the view returns.
 box.silent=true;
 await app.click(actionButton(app));assert.equal(view(),'sync+class');
 release();await app.settle();
 assert.equal(view(),'placement','a refused Start returns to the view without Sync');
 assert.equal(said(app),'The Sync Box did not respond');
 // A box that went offline: no Sync, no Sync view.
 box.silent=false;box.offline=true;
 await app.click(actionButton(app));release();await app.settle();
 assert.equal(view(),'placement');assert.equal(status(app),'Sync Box offline');
 // With reduced motion the view switches without the fade.
 const still=await harness({syncBox:fakeBox(BOX).api,reducedMotion:true});
 await startSync(still);
 assert.equal(still.$('#app').querySelector('.mode-fade'),null);
});

test('a page that opens while the box syncs starts in the Sync view without a fade',async()=>{
 const app=await harness({syncBox:syncingBox(),storage:new Map([['light-studio-room-v1','room-00000001']])});
 assert.equal(app.run('mode'),'sync');assert.ok(app.$('#app').classList.contains('sync-mode'));
 assert.equal(app.$('#app').querySelector('.mode-fade'),null);
 const unknown=await harness({syncBox:()=>({status:503,body:{}})});
 assert.equal(unknown.run('mode'),'placement','a box that cannot be read is not Sync');
 // The box switching for another page: the view shows the state it switches to.
 const starting=await harness({syncBox:()=>({...BOX,changing:true}),storage:new Map([['light-studio-room-v1','room-00000001']])});
 assert.equal(starting.run('mode'),'sync','a Start from another page shows Sync');
 const stopping=await harness({syncBox:()=>({...BOX,syncing:true,changing:false}),storage:new Map([['light-studio-room-v1','room-00000001']])});
 assert.equal(stopping.run('mode'),'placement','a Stop from another page shows the view without Sync');
});

// In a browser without a remembered room the rooms arrive before the page picks its
// room; the view waits for the room, so the first box state still applies without a fade.
test('a first visit while the box syncs also starts in the Sync view without a fade',async()=>{
 const app=await harness({syncBox:syncingBox()});
 assert.equal(app.run('mode'),'sync');
 assert.equal(app.$('#app').querySelector('.mode-fade'),null);
});

// A failed room lookup is the single-room fallback: connectLayout() stops at the room
// list, keeps the browser's layout and shows the Sync bar for its one room.
test('without the room list the page falls back to one room with the Sync bar and Start working',async()=>{
 const box=fakeBox({...BOX,syncing:false});
 const app=await harness({roomsDown:()=>true,syncBox:box.api});await app.advance(100);
 assert.equal(app.requests.layout,0,'the layout waits for the room list');
 assert.ok(!app.$('#app').classList.contains('room-pending'),'the Sync bar shows');
 assert.ok(!app.$('#app').classList.contains('no-sync'));
 await startSync(app);
 assert.ok(app.requests.box.some(r=>r.body),'Start reaches the box');
});

// The box can answer before the room list: the page waits for its room before it
// settles the view, so neither a room without the box nor the Sync room fades at start.
test('a box answer that arrives before the room list settles no view until the room is known',async()=>{
 for(const [room,want] of [[BEDROOM,'placement'],[OFFICE,'sync']]){
  let release;
  const app=await harness({rooms:twoRooms(),storage:new Map([['light-studio-room-v1',room]]),syncBox:syncingBox(),roomsGate:n=>n===1?new Promise(done=>{release=done}):null});
  await app.advance(100);
  assert.equal(app.run('viewSettled'),false,'no view settles before the rooms answer');
  assert.equal(app.run('mode'),'placement');
  assert.ok(app.$('#app').classList.contains('room-pending'),'the Sync bar is hidden until the room is known');
  const sent=()=>app.requests.box.filter(r=>r.body).length,before=sent();
  const act=app.$('#sync-box [data-box]');assert.ok(act,'the box answered with its Stop action');
  await app.click(act);
  assert.equal(sent(),before,'no box action before the room is known');
  release();await app.advance(100);
  assert.equal(app.run('mode'),want);
  assert.equal(app.$('#app').querySelector('.mode-fade'),null,'the first view shows without a fade');
  assert.equal(app.$('#app').classList.contains('no-sync'),room===BEDROOM);
  assert.ok(!app.$('#app').classList.contains('room-pending'));
 }
});

test('a lamp that is off is not a problem: an owner Off during Sync shows the grey power mark without a status',async()=>{
 const off=state=>liveOk({sync:{state,blockers:[{role:'govee-left',code:'owner_off'},{role:'play-left',code:'native_off'}]},lamps:{}});
 let answer=off('off');
 const app=await harness({live:()=>answer});
 const badge=id=>app.lamp(id).querySelector('[data-badge]');
 assert.equal(app.$('#sync-status span').textContent,'Not syncing');
 for(const id of ['govee-left','play-left'])assert.equal(badge(id).getAttribute('visibility'),'hidden',id);
 answer=off('active');await app.advance(200);
 assert.equal(app.$('#sync-status span').textContent,'Syncing','an off lamp is not counted as a problem');
 assert.equal(badge('govee-left').getAttribute('visibility'),'visible');
 assert.ok(badge('govee-left').classList.contains('off'),'the power mark, not "!"');
 assert.equal(badge('govee-left').dataset.tooltip,'Off','no source named: power stays in sync everywhere');
 assert.equal(app.run('chipStatus(lamps.find(l=>l.id==="govee-left"))'),'','off is not a chip status');
 assert.equal(badge('play-left').style.getPropertyValue('--h-color'),'var(--unknown)');
 app.run('select("govee-left")');await app.settle();
 assert.equal(app.$('#object-menu .card-alert'),null,'the Power switch shows off; no alert');
});

test('a lamp problem during Sync is the status, and clicking it shows the lamp',async()=>{
 const box=fakeBox({...BOX,syncing:true});
 const app=await harness({live:liveOk({sync:{state:'active',reason:'frames_received',blockers:[{role:'govee-left',code:'native_foreign'}]},lamps:{'govee-left':lit(Array(7).fill([255,0,0]))}}),syncBox:box.api});
 assert.equal(status(app)+' | '+action(app),'Govee Left another app in control | Stop Sync');
 await app.click(app.$('#sync-status'));
 assert.equal(app.run('selected'),'govee-left');
 assert.equal(app.$('#box-card').hidden,true,'a problem click shows the lamp, not the box details');
});

test('Sync that ends without a Stop from here is said in the corner',async()=>{
 const box=fakeBox({...BOX,syncing:true});
 const app=await harness({syncBox:box.api});
 box.status={...BOX,syncing:false};
 await app.advance(3000);
 assert.equal(status(app)+' | '+action(app),'Sync off | Start Sync');
 assert.equal(said(app),'Sync stopped on the Sync Box');
 await app.click(actionButton(app));await app.click(actionButton(app));
 assert.equal(said(app),'Sync stopped on the Sync Box','a Stop from here says nothing new');
 await app.advance(4000);assert.equal(said(app),'');
});

test('the corner shows the guard restarting Sync and says when it gives up',async()=>{
 const box=fakeBox({...BOX,syncing:true});
 const app=await harness({live:WAITING,syncBox:box.api});
 box.status={...BOX,syncing:false,recovery:'restarting'};
 await app.advance(3000);
 assert.equal(status(app),'Restarting Sync…');
 assert.equal(said(app),'','the guard\'s own Stop is not news');
 box.status={...BOX,syncing:true,recovery:'failed'};
 await app.advance(3000);
 assert.equal(said(app),'Sync did not come back. Stop and start it again');
 await app.advance(20100);
 assert.equal(status(app)+' | '+action(app),'Waiting for frames | Stop Sync','after the start time');
});

test('a connection that could not be saved is said at step 2 with Try again',async()=>{
 const box=fakeBox({state:'failed',name:'Sync Box 8K',ip:'192.168.10.101'});
 const app=await harness({syncBox:box.api});
 app.run('openBoxCard("connect")');await app.settle();
 const card=app.$('#box-card');
 assert.match(card.textContent,/Light Studio could not save the connection\./);
 assert.doesNotMatch(card.textContent,/not held in time/);
 await app.click(card.querySelector('[data-box="retry"]'));
 assert.deepEqual(app.requests.box.at(-1),{url:'/api/sync-box/pair',body:{ip:BOX.ip},at:app.now()});
});

test('the lamp card keeps its fixed width: no comment splits a selector list',()=>{
 const css=fs.readFileSync(path.join(STATIC,'style.css'),'utf8');
 assert.match(css,/#object-menu\.card\{width:280px;/);
 assert.doesNotMatch(css,/,\s*\/\*/,'a comment after a comma joins two rules into one selector list');
});

// ------------------------------------------------------------ connecting --
const enrolledRow=(id,extra={})=>({id,provider:'govee',model:'H6076',zones:7,migrated:false,...extra});
async function placeFound(app){
 await app.click(app.$('#list-toggle'));
 await app.click(app.$('#lamp-panel').querySelector('[data-place]'));
 app.dispatch(app.stage,'pointerdown',{clientX:500+100*3.3,clientY:600});await app.settle();
 await app.advance(40);
}
const acceptLights=calls=>(url,body)=>{calls.push([url,body]);return {status:200,body:{accepted:true,restarting:true}}};
const chipText=app=>app.stage.querySelector('.obj-chip')?.textContent||'';
const rowText=(app,id)=>app.$('#lamp-panel').querySelector('[data-list-lamp="'+id+'"]').textContent;
// A device row the core lists, in the saved layout.
function withThird(){const remote=saved();remote.devices.push({id:discovered().id,name:'Third <lamp>',model:'H6076',shape:'floor',zones:7,scale:45,positionCm:{x:150,height:60}});return remote}
async function openLampMenu(app,id){
 app.run('select("'+id+'")');await app.settle();
 await app.click(app.stage.querySelector('[data-chip-action="more"]'));await app.advance(40);
 return app.$('#object-menu');
}
test('placing a found lamp connects it at once and says Added',async()=>{
 const id=discovered().id,calls=[];let lights=[];
 const app=await harness({live:()=>liveOk({lights}),lights:acceptLights(calls)});
 await app.advance(100);const steps=app.run('past.length');
 await placeFound(app);
 assert.equal(app.$('#object-menu').hidden,true,'no card opens beside the new lamp');
 assert.deepEqual(calls,[['/api/lights/enroll',{id,room:'room-00000001',placed:true}]]);
 assert.match(chipText(app),/Connecting…/);
 await app.click(app.$('#list-toggle'));
 assert.match(rowText(app,id),/Connecting…/);
 assert.equal(app.$('#lamp-panel').querySelector('[data-connect]'),null,'no Connect button');
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
 assert.equal(app.run('linking.size'),0);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 assert.equal(app.run('past.length'),steps+1,'the placement is one undo step');
 assert.equal(app.posts.at(-1).body.devices.at(-1).id,id,'the row is saved');
});

test('a refused placement leaves the room and says why',async()=>{
 const id=discovered().id;let release,answer={status:409,body:{accepted:false,reason:'area_full'}};
 const app=await harness({live:()=>liveOk({lights:[]}),lights:()=>new Promise(done=>{release=()=>done(answer)})});
 await app.advance(100);const steps=app.run('past.length');
 await placeFound(app);await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices.at(-1).id,id,'drawn and saved while it connects');
 release();await app.advance(400);
 assert.equal(app.lamp(id),null);
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id),'the row leaves the saved layout');
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be added · the Hue entertainment area is full');
 assert.equal(app.run('past.length'),steps,'no undo step');
 assert.equal(app.run('linking.size'),0);
 await app.click(app.$('#list-toggle'));
 assert.ok(app.$('#lamp-panel').querySelector('[data-place="'+id+'"]'),'Found offers it again');
 // Every refusal and failure says why in words.
 for(const [next,words] of [[{status:409,body:{accepted:false,reason:'channels_shared'}},'Hue gives this lamp the same channels as another lamp'],
  [{status:409,body:{accepted:false,reason:'sync_active'}},'Sync could not be paused'],
  [{status:409,body:{accepted:false,reason:'odd'}},'the adapter refused it'],
  [{status:503,body:{error:'light change queue full'}},'too many light changes at once; try again in a moment'],
  [{status:503,body:{accepted:false}},'the adapter is not responding']]){
  answer=next;await app.click(app.$('#lamp-panel').querySelector('[data-place="'+id+'"]'));
  app.dispatch(app.stage,'pointerdown',{clientX:500+100*3.3,clientY:600});await app.settle();
  release();await app.advance(300);
  assert.equal(app.$('#toast').textContent,'Third <lamp> could not be added · '+words);
  assert.equal(app.lamp(id),null);
  await app.click(app.$('#list-toggle'));
 }
});

test('Undo of an edit made while a refused placement connected does not bring the lamp back',async()=>{
 const id=discovered().id,calls=[];let release;
 const app=await harness({live:()=>liveOk({lights:[]}),lights:(url,body)=>{calls.push([url,body]);return new Promise(done=>{release=()=>done({status:409,body:{accepted:false,reason:'area_full'}})})}});
 await app.advance(100);const steps=app.run('past.length');
 await placeFound(app);await app.advance(300);
 // The desk moves while the lamp connects: that undo step has the lamp in the room.
 const desk=()=>app.run('environment.deskX??0'),start=desk();
 const node=app.stage.querySelector('[data-select="desk"][tabindex]');
 node.focus();await app.press(node,'ArrowRight');await app.advance(300);
 assert.notEqual(desk(),start,'the desk moved');
 assert.equal(app.run('past.length'),steps+2);
 release();await app.advance(400);
 assert.equal(app.lamp(id),null,'the refused lamp left the room');
 assert.equal(app.run('past.length'),steps+1,'only the desk move is an undo step');
 assert.ok(app.run('past.every(e=>!JSON.parse(e.s).lamps.some(l=>l.id==='+JSON.stringify(id)+'))'),'no step has the refused lamp');
 await app.click(app.$('#undo'));await app.advance(400);
 assert.equal(desk(),start,'Undo takes the desk back');
 assert.equal(app.lamp(id),null,'and not the refused lamp');
 assert.equal(calls.length,1,'no new connection is asked');
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id));
});

test('a placed lamp the core already has stays as placed; one the room refuses leaves',async()=>{
 const id=discovered().id,calls=[];let lights=[],answer={status:409,body:{accepted:false,reason:'enrolled'}};
 const app=await harness({live:()=>liveOk({lights}),lights:(url,body)=>{calls.push(body);return answer}});
 await app.advance(100);const steps=app.run('past.length');
 // The core has the lamp already (its list was not seen yet): the server takes the placement
 // as the owner's room move, so it stays here, connected, as one undo step.
 await placeFound(app);
 assert.deepEqual(calls.at(-1),{id,room:'room-00000001',placed:true});
 assert.ok(app.lamp(id),'waits for the core like an accepted change');
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.ok(app.lamp(id));
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 assert.equal(app.run('past.length'),steps+1,'the placement is an undo step');
 await app.advance(300);
 assert.ok(app.server.layout.devices.some(r=>r.id===id),'saved');
 // The room rules refuse the move: the lamp leaves, in the room's words, with no undo step.
 app.run('lamps=lamps.filter(l=>l.id!=="'+id+'");past=[];render()');lights=[];await app.advance(1500);
 answer={status:409,body:{accepted:false,reason:'layout_full'}};
 await placeFound(app);await app.advance(400);
 assert.equal(app.lamp(id),null);
 assert.match(app.$('#toast').textContent,/^Third <lamp> could not be added · that room holds up to \d+ lamps$/);
 assert.equal(app.run('past.length'),0,'no undo step');
 assert.ok(!app.server.layout.devices.some(r=>r.id===id),'the row leaves the saved layout');
});

test('an accepted placement the core never confirms keeps its row and says it did not finish',async()=>{
 const id=discovered().id;let lights=[];
 const app=await harness({live:()=>liveOk({lights}),lights:()=>({status:200,body:{accepted:true,restarting:true}})});
 await app.advance(100);const steps=app.run('past.length');
 await placeFound(app);
 await app.advance(95000);
 assert.equal(app.run('linking.size'),0);
 assert.ok(app.lamp(id),'the adapter took it: it keeps its room');
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),true,'not connected until the core lists it');
 assert.equal(app.$('#toast').textContent,'Connecting Third <lamp> did not finish');
 assert.equal(app.run('past.length'),steps+1,'the placement stays an undo step');
 assert.equal(app.posts.at(-1).body.devices.at(-1).id,id,'the row stays saved');
 // The core lists it later: it is connected.
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
});

test('a placement whose request timed out keeps its row and says it did not finish',async()=>{
 const id=discovered().id;let lights=[];
 const app=await harness({live:()=>liveOk({lights}),lights:()=>({status:503,body:{error:'light change timed out'}})});
 await app.advance(100);const steps=app.run('past.length');
 await placeFound(app);
 assert.ok(app.lamp(id),'the core may still finish it: the row stays');
 assert.doesNotMatch(app.$('#toast').textContent,/could not be added/);
 await app.advance(95000);
 assert.equal(app.run('linking.size'),0);
 assert.ok(app.lamp(id));
 assert.equal(app.$('#toast').textContent,'Connecting Third <lamp> did not finish');
 assert.equal(app.run('past.length'),steps+1,'the placement stays an undo step');
 assert.equal(app.posts.at(-1).body.devices.at(-1).id,id,'the row stays saved');
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false,'the core finished it later');
});

test('a placement the core finishes after its request timed out says Added',async()=>{
 const id=discovered().id;let lights=[];
 const app=await harness({live:()=>liveOk({lights}),lights:()=>({status:503,body:{error:'light change timed out'}})});
 await placeFound(app);
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.run('linking.size'),0);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 assert.ok(app.lamp(id));
});

test('a light change request the server never answers ends as not finished, not refused',async()=>{
 const id=discovered().id,calls=[];
 const app=await harness({live:()=>liveOk({lights:[]}),lights:(url,body)=>{calls.push(body.id);return new Promise(()=>{})}});
 await placeFound(app);
 await app.advance(150000);
 assert.equal(app.run('linking.size'),1,'still waiting: the server gives up first');
 await app.advance(15000);
 assert.ok(app.lamp(id),'the row stays after the page stopped waiting for the answer');
 assert.doesNotMatch(app.$('#toast').textContent,/could not be added/);
 await app.advance(95000);
 assert.equal(app.run('linking.size'),0);
 assert.ok(app.lamp(id));
 assert.equal(app.$('#toast').textContent,'Connecting Third <lamp> did not finish');
 assert.deepEqual(calls,[id],'asked once');
});

test('a light change the server never sent is a refusal',async()=>{
 const id=discovered().id;const notSent={status:503,body:{error:'light change not sent'}};
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[enrolledRow(id)]}),lights:()=>notSent});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(300);
 assert.ok(app.lamp(id),'the core never disconnected it: it stays');
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be removed · the adapter is not responding');
 assert.ok(app.server.layout.devices.some(r=>r.id===id&&r.enabled!==false),'still saved in its room');
 await app.advance(95000);
 assert.ok(app.lamp(id),'still there after the core window');
 // A placement that was never sent leaves the room.
 const other=discovered({id:'device-'+'e'.repeat(32),name:'Fourth'});
 app.run('placeDevice('+JSON.stringify({...other,form:'lamp'})+',{x:-150,h:0})');await app.advance(40);
 assert.equal(app.lamp(other.id),null);
 assert.equal(app.$('#toast').textContent,'Fourth could not be added · the adapter is not responding');
});

test('a removal whose request timed out keeps the row until the core lets the lamp go',async()=>{
 const id=discovered().id;let lights=[enrolledRow(id)];
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),lights:()=>({status:503,body:{error:'light change timed out'}})});
 await app.advance(1500);const steps=app.run('past.length');
 await app.click(app.$('#list-toggle'));const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(300);
 assert.ok(app.lamp(id),'drawn while the core may still let it go');
 assert.doesNotMatch(app.$('#toast').textContent,/could not be removed/);
 await app.advance(95000);
 assert.ok(app.lamp(id),'the server may still refuse it: the row stays');
 assert.notEqual(app.run('lamps.find(l=>l.id==="'+id+'").enabled'),false);
 assert.equal(app.$('#toast').textContent,'Disconnecting Third <lamp> did not finish');
 assert.equal(app.run('past.length'),steps,'the removal is no undo step');
 assert.ok(app.server.layout.devices.some(r=>r.id===id),'still saved in its room');
 // A removal the core finishes after its request timed out takes the row.
 await app.click(app.$('#list-toggle'));
 await app.click(app.$('#lamp-panel').querySelector('[data-remove="'+id+'"]'));
 await app.click(app.$('#lamp-panel').querySelector('[data-remove-ok="'+id+'"]'));await app.advance(300);
 lights=[];await app.advance(1500);
 assert.equal(app.lamp(id),null);
 assert.equal(app.$('#toast').textContent,'Removed Third <lamp>');
 assert.equal(app.run('past.length'),steps+1,'one undo step');
});

test('the deadline starts when the server answers and holds while live status is unavailable',async()=>{
 const id=discovered().id;let release,fail=false;
 const app=await harness({live:()=>fail?new Error('offline'):liveOk({lights:[]}),lights:()=>new Promise(done=>{release=()=>done({status:200,body:{accepted:true,restarting:true}})})});
 await placeFound(app);
 // The server may take long to pause Sync and send the change.
 await app.advance(100000);
 assert.equal(app.run('linking.size'),1,'still waiting for the server');
 assert.ok(app.lamp(id));
 release();fail=true;await app.advance(85000);
 assert.equal(app.run('linking.size'),1,'90 s from the answer');
 await app.advance(10000);
 assert.equal(app.run('linking.size'),0);
 assert.ok(app.lamp(id),'accepted: the row stays');
 assert.equal(app.$('#toast').textContent,'Connecting Third <lamp> did not finish');
});

test('the label says Pausing Sync while the server pauses it',async()=>{
 const id=discovered().id;let release,live=liveOk({lights:[]});
 const app=await harness({live:()=>live,lights:()=>new Promise(done=>{release=()=>done({status:200,body:{accepted:true,restarting:true}})})});
 await placeFound(app);
 assert.match(chipText(app),/Pausing Sync…/,'Sync ran when the change was sent');
 await app.click(app.$('#list-toggle'));
 assert.match(rowText(app,id),/Pausing Sync…/);
 release();await app.advance(100);
 assert.match(rowText(app,id),/Connecting…/,'the server answered');
 // Without Sync at the send, the server's pause shows the same words.
 live=liveOk({mode:'idle',lights:[enrolledRow(id)]});await app.advance(1500);
 assert.equal(app.run('linking.size'),0);
 const other=discovered({id:'device-'+'e'.repeat(32),name:'Fourth'});
 app.run('placeDevice('+JSON.stringify({...other,form:'lamp'})+',{x:-150,h:0})');await app.advance(40);
 assert.doesNotMatch(rowText(app,other.id),/Pausing Sync…/);
 assert.match(rowText(app,other.id),/Connecting…/);
 live=liveOk({mode:'idle',lights:[enrolledRow(id)],light_changes:{sync_paused:true,sync_resume_failed:false}});await app.advance(100);
 assert.match(rowText(app,other.id),/Pausing Sync…/);
 release();await app.advance(100);
 assert.match(rowText(app,other.id),/Connecting…/);
});

test('Start Sync waits while a light change holds Sync stopped',async()=>{
 let paused=true,refuse=false;const box=fakeBox({...BOX});
 const api=(url,body)=>refuse&&url==='/api/sync-box/sync'?{status:409,body:{accepted:false,reason:'light_change'}}:box.api(url,body);
 const app=await harness({syncBox:api,live:()=>liveOk({mode:'idle',light_changes:{sync_paused:paused,sync_resume_failed:false}})});
 await app.advance(200);
 assert.equal(action(app),'Sync starts after the change');
 assert.ok(actionButton(app).disabled,'Start is disabled during the change');
 await app.click(actionButton(app));
 assert.ok(!app.requests.box.some(r=>r.url==='/api/sync-box/sync'),'no Start is sent');
 paused=false;await app.advance(1500);
 assert.equal(action(app),'Start Sync');
 assert.ok(!actionButton(app).disabled);
 // A change that began after the last poll: the server refuses Start and the bar says why.
 refuse=true;await app.click(actionButton(app));await app.advance(10);
 assert.equal(said(app),'Sync starts after the change');
 assert.equal(box.status.syncing,false);
});

test('a failed Sync resume is said once',async()=>{
 let failed=false;
 const app=await harness({live:()=>liveOk({light_changes:{sync_paused:false,sync_resume_failed:failed}})});
 await app.advance(200);
 assert.doesNotMatch(app.$('#toast')?.textContent||'',/Sync did not start again/);
 failed=true;await app.advance(60);
 assert.equal(app.$('#toast').textContent,'Sync did not start again · start it in Sync Box');
 app.run('tell("Other")');await app.advance(300);
 assert.equal(app.$('#toast').textContent,'Other','said once across polls');
 failed=false;await app.advance(100);failed=true;await app.advance(100);
 assert.equal(app.$('#toast').textContent,'Sync did not start again · start it in Sync Box','a new failure is said again');
});

test('the lamp card has no Connected switch and no Connect prompt',async()=>{
 const id=discovered().id;
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[enrolledRow(id)]})});
 await app.advance(1500);
 const menu=await openLampMenu(app,id);
 assert.equal(menu.hidden,false);
 assert.equal(menu.querySelector('[data-menu="connected"]'),null);
 assert.equal(menu.querySelector('[data-menu="connect-now"]'),null);
 assert.doesNotMatch(menu.textContent,/Connected|Connect /);
});

test('removing a connected lamp disconnects it first',async()=>{
 const id=discovered().id,calls=[];let lights=[enrolledRow(id)];
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),lights:acceptLights(calls)});
 await app.advance(1500);const steps=app.run('past.length');
 const menu=await openLampMenu(app,id);
 await app.click(menu.querySelector('[data-menu="remove"]'));
 await app.click(menu.querySelector('[data-menu="remove-ok"]'));await app.advance(40);
 assert.deepEqual(calls,[['/api/lights/remove',{id}]]);
 assert.ok(app.lamp(id),'drawn until the core lets it go');
 assert.match(chipText(app),/Disconnecting…/);
 await app.click(app.$('#list-toggle'));
 assert.match(rowText(app,id),/Disconnecting…/);
 lights=[];await app.advance(1500);
 assert.equal(app.lamp(id),null);
 assert.equal(app.$('#toast').textContent,'Removed Third <lamp>');
 await app.advance(300);
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id),'the row is gone');
 assert.equal(app.run('past.length'),steps+1,'one undo step');
});

test('a refused removal keeps the lamp',async()=>{
 const id=discovered().id;let answer={status:409,body:{accepted:false,reason:'unavailable'}};
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[enrolledRow(id)]}),lights:()=>answer});
 await app.advance(1500);const steps=app.run('past.length');
 const menu=await openLampMenu(app,id);
 await app.click(menu.querySelector('[data-menu="remove"]'));
 await app.click(menu.querySelector('[data-menu="remove-ok"]'));await app.advance(40);
 assert.ok(app.lamp(id));
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be removed · the lamp does not respond');
 assert.equal(app.run('past.length'),steps,'the undo step is taken back');
 // From the Lamps panel, a failed request says so as well.
 answer={status:503,body:{accepted:false}};
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(40);
 assert.ok(app.lamp(id));
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be removed · the adapter is not responding');
});

test('an accepted removal the core never confirms still takes the row and says it did not finish',async()=>{
 const id=discovered().id;
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[enrolledRow(id)]}),lights:()=>({status:200,body:{accepted:true,restarting:true}})});
 await app.advance(1500);const steps=app.run('past.length');
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));
 await app.advance(95000);
 assert.equal(app.run('linking.size'),0);
 assert.equal(app.lamp(id),null,'the adapter took the removal: the row goes');
 assert.equal(app.$('#toast').textContent,'Disconnecting Third <lamp> did not finish');
 assert.equal(app.run('past.length'),steps+1,'the removal stays an undo step');
 await app.advance(300);
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id),'the saved layout has no row to connect again');
});

test('a lamp being disconnected stays in every save, and a refusal keeps it there',async()=>{
 const id=discovered().id;let release;
 const app=await harness({layout:withThird(),live:()=>liveOk({mode:'idle',lights:[enrolledRow(id),enrolledRow('govee-left',{migrated:true})]}),lights:()=>new Promise(done=>{release=done})});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));let panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(300);
 assert.ok(app.lamp(id),'drawn while it disconnects');
 assert.match(rowText(app,id),/Disconnecting…/);
 // An edit made while the removal runs is saved with the lamp in its room: the server
 // takes the row out only when the core lets the lamp go.
 const sent=app.posts.length,placed=row=>!!row&&row.enabled===undefined;
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 assert.equal(app.posts.length,sent+1,'the edit is saved');
 assert.ok(placed(app.posts.at(-1).body.devices.find(r=>r.id===id)),'saved as placed');
 assert.ok(placed(app.run('readJson(KEY)').devices.find(r=>r.id===id)),'and so is the browser draft');
 release({status:409,body:{accepted:false,reason:'unavailable'}});await app.advance(400);
 assert.ok(app.lamp(id));
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be removed · the lamp does not respond');
 assert.ok(placed(app.server.layout.devices.find(r=>r.id===id)),'still saved in its room');
 // A role lamp is saved as placed too while it disconnects.
 await app.click(app.$('#list-toggle'));panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="govee-left"]'));
 await app.click(panel.querySelector('[data-remove-ok="govee-left"]'));await app.advance(300);
 assert.ok(app.lamp('govee-left'),'drawn while it disconnects');
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 assert.ok(placed(app.posts.at(-1).body.devices.find(r=>r.id==='govee-left')),'saved as placed');
 release({status:503,body:{accepted:false}});await app.advance(400);
 assert.ok(placed(app.server.layout.devices.find(r=>r.id==='govee-left')),'shown, as saved');
});

test('a page reloaded while a removal runs keeps the lamp the core does not let go',async()=>{
 const id=discovered().id,live=()=>liveOk({mode:'idle',lights:[enrolledRow(id)]});
 const first=await harness({layout:withThird(),live,lights:()=>new Promise(()=>{})});
 await first.advance(1500);
 await first.click(first.$('#list-toggle'));const panel=first.$('#lamp-panel');
 await first.click(panel.querySelector('[data-remove="'+id+'"]'));
 await first.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await first.advance(300);
 first.lamp('play-left').focus();await first.press(first.lamp('play-left'),'ArrowRight');await first.advance(300);
 // The owner reloads before the answer; the core refuses and the server leaves the layout.
 const again=await harness({layout:first.server.layout,revision:first.server.revision,storage:new Map(first.storage),live});
 await again.advance(1500);
 assert.ok(again.lamp(id),'the lamp is still in its room');
 assert.notEqual(again.run('lamps.find(l=>l.id==="'+id+'").enabled'),false);
 assert.equal(again.run('lamps.find(l=>l.id==="'+id+'").unbound'),false,'and connected');
 // An accepted removal took the row out of the saved layout: a reload does not bring it back.
 const layout=structuredClone(first.server.layout);layout.devices=layout.devices.filter(r=>r.id!==id);
 const after=await harness({layout,revision:'r90',storage:new Map(first.storage),live:()=>liveOk({mode:'idle',lights:[]})});
 await after.advance(1500);
 assert.equal(after.lamp(id),null,'the row is gone');
 assert.ok(after.posts.every(p=>!p.body.devices.some(r=>r.id===id)),'and is not saved again');
});

test('an accepted removal leaves the row to the server, no later save brings it back, and Undo does',async()=>{
 const id=discovered().id,calls=[];let lights=[enrolledRow(id)],release,hold=null;
 const app=await harness({layout:withThird(),live:()=>liveOk({mode:'idle',lights}),
  lights:(url,body)=>{calls.push([url,body]);return url==='/api/lights/remove'?new Promise(done=>{release=done}):{status:200,body:{accepted:true,restarting:true}}},
  onPost:async()=>{if(hold)await hold}});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(300);
 await app.click(app.$('#list-toggle'));
 // The owner moves the lamp while it disconnects; that save is on its way when the server
 // takes the row out of the saved layout as the removal ends, before it answers.
 let open;hold=new Promise(done=>open=done);
 app.lamp(id).focus();await app.press(app.lamp(id),'ArrowRight');await app.advance(300);
 const sent=app.posts.length;
 assert.ok(app.posts.at(-1).body.devices.some(r=>r.id===id),'saved as placed while it disconnects');
 const layout=structuredClone(app.server.layout);layout.devices=layout.devices.filter(r=>r.id!==id);
 app.server.layout=layout;app.server.revision='r90';lights=[];
 release({status:200,body:{accepted:true,restarting:true}});await app.settle();
 hold=null;open();await app.advance(2000);
 assert.equal(app.lamp(id),null,'the lamp left the room');
 assert.equal(app.$('#toast').textContent,'Removed Third <lamp>');
 assert.ok(app.posts.length>sent,'the edit was merged and saved again');
 assert.ok(app.posts.slice(sent).every(p=>!p.body.devices.some(r=>r.id===id)),'no later save has the row');
 assert.ok(!app.server.layout.devices.some(r=>r.id===id));
 // A later edit does not bring it back either.
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id));
 assert.ok(!app.server.layout.devices.some(r=>r.id===id));
 // Undo of the later edit and of the move made while it disconnected leaves it out; Undo
 // of the removal itself brings the lamp back and connects it.
 await app.click(app.$('#undo'));await app.advance(300);
 await app.click(app.$('#undo'));await app.advance(300);
 assert.equal(app.lamp(id),null,'the move made meanwhile does not bring it back');
 assert.deepEqual(calls.map(c=>c[0]),['/api/lights/remove']);
 await app.click(app.$('#undo'));await app.advance(300);
 assert.ok(app.lamp(id),'Undo of the removal brings the lamp back');
 assert.deepEqual(calls.at(-1),['/api/lights/enroll',{id,room:'room-00000001',placed:true}]);
});

test('an accepted removal of a role lamp keeps its place excluded, and Undo brings it back',async()=>{
 // The server marks an accepted role row excluded: it keeps its place and Restore.
 const calls=[];let release,lights=[enrolledRow('govee-left',{migrated:true})];
 const found=discovered({id:'device-'+'b'.repeat(32),layout_id:'govee-left'});
 const app=await harness({live:()=>liveOk({mode:'idle',lights}),discovery:{connected:true,devices:[found],providers:{govee:'ready',hue:'ready'}},lights:(url,body)=>{calls.push([url,body]);return url==='/api/lights/remove'?new Promise(done=>{release=done}):{status:200,body:{accepted:true,restarting:true}}}});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="govee-left"]'));
 await app.click(panel.querySelector('[data-remove-ok="govee-left"]'));await app.advance(300);
 const layout=structuredClone(app.server.layout);layout.devices.find(r=>r.id==='govee-left').enabled=false;
 app.server.layout=layout;app.server.revision='r90';lights=[];
 const sent=app.posts.length;
 release({status:200,body:{accepted:true,restarting:true}});await app.advance(2000);
 assert.equal(app.lamp('govee-left'),null);
 assert.equal(app.run('lamps.find(l=>l.id==="govee-left").enabled'),false,'kept, excluded');
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 assert.ok(app.posts.length>sent);
 assert.ok(app.posts.slice(sent).every(p=>p.body.devices.find(r=>r.id==='govee-left')?.enabled===false),'every later save keeps it excluded');
 assert.equal(app.server.layout.devices.find(r=>r.id==='govee-left').enabled,false);
 assert.equal(app.run('removedHere.size'),0,'the merge saw the removal');
 await app.click(app.$('#undo'));await app.advance(300);
 await app.click(app.$('#undo'));await app.advance(300);
 assert.ok(app.lamp('govee-left'),'Undo brings it back');
 assert.deepEqual(calls.at(-1),['/api/lights/enroll',{id:found.id,room:'room-00000001',placed:true}]);
});

test('an undone placement stays saved until the core lets the lamp go',async()=>{
 const id=discovered().id,calls=[];let lights=[],release,answer=acceptLight();
 const app=await harness({live:()=>liveOk({mode:'idle',lights}),
  lights:(url,body)=>{calls.push([url,body]);return url==='/api/lights/remove'?new Promise(done=>{release=done}):answer}});
 await app.advance(100);
 await placeFound(app);
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 app.run('undo()');await app.advance(40);
 assert.deepEqual(calls.at(-1),['/api/lights/remove',{id}]);
 assert.ok(app.lamp(id),'drawn while it disconnects');
 assert.equal(app.run('changeLabel(lamps.find(l=>l.id==="'+id+'"))'),'Disconnecting…');
 // An edit made meanwhile is saved with the lamp in its room.
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 const placed=devices=>devices.some(r=>r.id===id&&r.enabled!==false);
 assert.ok(placed(app.posts.at(-1).body.devices),'saved as placed');
 assert.ok(placed(app.server.layout.devices));
 // A reload before the answer keeps it in its room.
 const again=await harness({layout:app.server.layout,revision:app.server.revision,storage:new Map(app.storage),live:()=>liveOk({mode:'idle',lights:[enrolledRow(id)]})});
 await again.advance(1500);
 assert.ok(again.lamp(id),'a reload keeps the lamp');
 // The core lets it go: the server takes the row out, and no later save brings it back.
 const layout=structuredClone(app.server.layout);layout.devices=layout.devices.filter(r=>r.id!==id);
 app.server.layout=layout;app.server.revision='r90';lights=[];
 const sent=app.posts.length;
 release({status:200,body:{accepted:true,restarting:true}});await app.advance(2000);
 assert.equal(app.lamp(id),null);
 assert.equal(app.$('#toast').textContent,'Removed Third <lamp>');
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 assert.ok(app.posts.length>sent);
 assert.ok(app.posts.slice(sent).every(p=>!p.body.devices.some(r=>r.id===id)),'no later save has the row');
 assert.ok(!app.server.layout.devices.some(r=>r.id===id));
});

test('a layout saved elsewhere during a refused removal keeps the lamp in the undo history',async()=>{
 const id=discovered().id,calls=[];let release;
 const app=await harness({layout:withThird(),live:()=>liveOk({mode:'idle',lights:[enrolledRow(id)]}),
  lights:(url,body)=>{calls.push([url,body]);return calls.length===1?new Promise(done=>{release=done}):{status:409,body:{accepted:false,reason:'unavailable'}}}});
 await app.advance(1500);
 // An edit before the removal: Undo goes back to it.
 const place=()=>app.run('lamps.find(l=>l.id==="play-left").x'),start=place();
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 assert.notEqual(place(),start);
 await app.click(app.$('#list-toggle'));const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(300);
 assert.ok(app.server.layout.devices.some(r=>r.id===id),'saved in its room while it disconnects');
 // The Hue app moves Play right while the removal waits; the page follows it.
 app.server.layout=structuredClone(app.server.layout);app.server.layout.devices.find(r=>r.id==='play-right').positionCm.x=140;app.server.revision='r90';
 await app.advance(3000);
 assert.equal(app.run('revision'),'r90','the page followed the other layout');
 assert.ok(app.run('past.every(e=>JSON.parse(e.s).lamps.some(l=>l.id==="'+id+'"))'),'every undo step still has the lamp');
 release({status:409,body:{accepted:false,reason:'unavailable'}});await app.advance(400);
 assert.ok(app.lamp(id),'the refusal keeps the lamp');
 assert.equal(app.run('past.length'),1,'the refused removal leaves no undo step, even after the merge');
 await app.click(app.$('#undo'));await app.advance(400);
 assert.equal(place(),start,'one Undo undoes the edit');
 assert.deepEqual(calls.map(c=>c[0]),['/api/lights/remove'],'Undo of the edit does not disconnect the kept lamp');
 assert.ok(app.lamp(id));
 assert.notEqual(app.run('lamps.find(l=>l.id==="'+id+'").enabled'),false);
 assert.ok(app.posts.at(-1).body.devices.some(r=>r.id===id),'saved with the lamp');
});

test('a removal that finishes during a drag stays removed when the drag is cancelled',async()=>{
 const id=discovered().id;let lights=[enrolledRow(id)];
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),lights:acceptLight});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(40);
 await app.click(app.$('#list-toggle'));
 app.dispatch(app.lamp('play-left').querySelector('.hit'),'pointerdown',{clientX:599,clientY:608});
 app.dispatch(app.stage,'pointermove',{clientX:640,clientY:608});await app.settle();
 assert.equal(app.run('!!drag'),true,'a drag is in progress');
 lights=[];await app.advance(1500);
 assert.equal(app.lamp(id),null,'the core let it go');
 await app.press(app.document.body,'Escape');await app.advance(300);
 assert.equal(app.run('!!drag'),false);
 assert.equal(app.lamp(id),null,'the cancelled drag does not bring it back');
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id));
});

test('removing a lamp that is still connecting says it finishes first',async()=>{
 const id=discovered().id;let release;
 const app=await harness({live:()=>liveOk({lights:[]}),lights:()=>new Promise(done=>{release=done})});
 await placeFound(app);
 app.run('removeLampById('+JSON.stringify(id)+')');await app.settle();
 assert.equal(app.$('#toast').textContent,'Finishing Third <lamp>… remove after it');
 assert.ok(app.lamp(id));
 release({status:409,body:{accepted:false,reason:'unavailable'}});await app.advance(100);
});

test('a placement answered restarting leaves the room and says why',async()=>{
 const id=discovered().id,calls=[];
 const app=await harness({live:()=>liveOk({lights:[]}),lights:(url,body)=>{calls.push(body.id);return {status:409,body:{accepted:false,reason:'restarting'}}}});
 await placeFound(app);await app.advance(10000);
 assert.deepEqual(calls,[id],'the page does not ask again: the server already waited');
 assert.equal(app.lamp(id),null);
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be added · the lamps are restarting; try again in a moment');
});

test('removing a device row before live lists the lights still disconnects it',async()=>{
 const id=discovered().id,calls=[];let answer={status:409,body:{accepted:false,reason:'not_enrolled'}},live={version:1,connected:false,mode:'unknown',sync:{state:'unknown'},lamps:{}};
 const remote=withThird();remote.devices.push({id:'device-'+'f'.repeat(32),name:'Spare',model:'H6076',shape:'floor',zones:7,scale:45,positionCm:{x:-150,height:60}});
 const app=await harness({layout:remote,live:()=>live,lights:(url,body)=>{calls.push([url,body]);return answer}});
 await app.advance(1500);
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),true,'drawn as not connected: the core is unknown');
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 // An adapter that is not responding keeps the lamp.
 answer={status:503,body:{accepted:false}};
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(40);
 assert.deepEqual(calls,[['/api/lights/remove',{id}]]);
 assert.ok(app.lamp(id));
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be removed · the adapter is not responding');
 // An adapter that does not have it: the row goes.
 answer={status:409,body:{accepted:false,reason:'not_enrolled'}};
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(100);
 assert.equal(calls.length,2);
 assert.equal(app.lamp(id),null);
 assert.equal(app.$('#toast').textContent,'Removed Third <lamp>');
 // Once the core's lights are known, a row it does not list is only taken out.
 live=liveOk({lights:[]});await app.advance(200);
 await app.click(app.$('#list-toggle'));
 await app.click(app.$('#lamp-panel').querySelector('[data-remove="device-'+'f'.repeat(32)+'"]'));
 await app.click(app.$('#lamp-panel').querySelector('[data-remove-ok="device-'+'f'.repeat(32)+'"]'));await app.advance(40);
 assert.equal(calls.length,2,'no request');
 assert.equal(app.lamp('device-'+'f'.repeat(32)),null);
});
// -------------------------------------------------------- any set of lamps --
function screenLayout(keep){
 const layout=canonical(saved());
 layout.devices=layout.devices.filter(row=>keep.includes(row.id));
 return layout;
}
test('a room without some of the six lamps loads as saved and writes no lamp back',async()=>{
 const app=await harness({layout:screenLayout(['govee-right','play-left','play-center','play-right'])});
 await app.advance(1000);
 assert.deepEqual(json(app,'lamps.map(l=>l.id)'),['govee-right','play-left','play-center','play-right']);
 assert.equal(app.lamp('govee-left'),null);assert.equal(app.lamp('hue-monitor'),null);
 app.run('setLamp(lamps.find(l=>l.id==="play-left"),l=>{l.scale=70})');await app.advance(300);
 const body=app.posts.at(-1).body;
 assert.deepEqual(body.devices.map(r=>r.id),['govee-right','play-left','play-center','play-right']);
 assert.deepEqual(body.screen.positionCm,{x:100,height:110,depth:15},'the screen keeps its place without the strip row');
});

test('an empty room has no lamps and the monitor alone moves the screen',async()=>{
 const app=await harness({layout:screenLayout([])});
 await app.advance(1000);
 assert.equal(app.run('lamps.length'),0);
 assert.equal(app.$('#count').textContent,'0');
 app.run('strip().x=20;persistIfChanged()');await app.advance(300);
 assert.deepEqual(app.posts.at(-1).body.screen.positionCm,{x:120,height:110,depth:15});
 assert.deepEqual(app.posts.at(-1).body.devices,[]);
});

test('a migrated lamp without a row is found under its registry id and placed without a prompt',async()=>{
 const found=discovered({id:'device-'+'b'.repeat(32),name:'H6076 1A2B',layout_id:'govee-left',selectable:false});
 const app=await harness({layout:screenLayout(['govee-right']),discovery:{connected:true,devices:[found],providers:{govee:'ready',hue:'ready'}}});
 await app.click(app.$('#list-toggle'));
 const place=app.$('#lamp-panel').querySelector('[data-place="govee-left"]');
 assert.ok(place,'Found offers Govee Left');
 await app.click(place);
 app.dispatch(app.stage,'pointerdown',{clientX:500-80*3.3,clientY:600});await app.settle();await app.advance(40);
 assert.equal(app.$('#object-menu').hidden,true,'a connected lamp gets no prompt');
 await app.advance(300);
 const row=app.posts.at(-1).body.devices.find(r=>r.id==='govee-left');
 assert.ok(row,'saved under its registry id');
 assert.equal(row.shape,undefined,'a migrated row stores no drawing metadata');
});

test('a layout without a screen and without the monitor row is not loaded',async()=>{
 const broken=saved();broken.devices=broken.devices.filter(r=>r.id!=='hue-monitor');
 const app=await harness();
 assert.equal(app.run('fromLayout('+JSON.stringify(broken)+')'),null);
});

test('the screen keeps the place of a moved monitor strip after the strip row goes',async()=>{
 const app=await harness({layout:screenLayout(['hue-monitor','play-left'])});
 await app.advance(1000);
 app.run('lamps.find(l=>l.id==="hue-monitor").x=20;render();lamps=lamps.filter(l=>l.id!=="hue-monitor");render()');
 assert.deepEqual(json(app,'pack().screen.positionCm'),{x:120,height:110,depth:15});
});

test('removing a migrated lamp says HomeKit keeps it, then disconnects it and keeps its row',async()=>{
 const calls=[];
 let lights=['govee-left','govee-right','hue-monitor','play-left','play-center','play-right'].map(id=>enrolledRow(id,{migrated:true}));
 const app=await harness({live:()=>liveOk({lights}),lights:(url,body)=>{calls.push([url,body]);return {status:200,body:{accepted:true,restarting:true}}}});
 await app.advance(1500);
 const menu=await openLampMenu(app,'play-center');
 await app.click(menu.querySelector('[data-menu="remove"]'));
 assert.match(menu.querySelector('.confirm').textContent,/Remove Hue Play Center\?HomeKit will show it as not responding/);
 await app.click(menu.querySelector('[data-menu="remove-ok"]'));
 assert.deepEqual(calls,[['/api/lights/remove',{id:'play-center'}]]);
 lights=lights.filter(r=>r.id!=='play-center');await app.advance(1500);
 assert.equal(app.lamp('play-center'),null);
 assert.deepEqual(json(app,'lamps.filter(l=>l.id==="play-center").map(l=>[l.enabled,l.unbound])'),[[false,true]],'the row stays, excluded');
 await app.advance(300);
 assert.equal(app.posts.at(-1).body.devices[4].enabled,false);
});

test('a removed migrated lamp that is not discovered cannot return connected',async()=>{
 const calls=[],remote=saved();remote.devices[4].enabled=false;
 const lights=['govee-left','govee-right','hue-monitor','play-left','play-right'].map(id=>enrolledRow(id,{migrated:true}));
 const app=await harness({layout:remote,live:()=>liveOk({lights}),discovery:{connected:true,devices:[],providers:{govee:'ready',hue:'ready'}},lights:(url,body)=>{calls.push([url,body]);return {status:200,body:{accepted:true}}}});
 await app.advance(1500);const steps=app.run('past.length');
 await app.click(app.$('#list-toggle'));await app.advance(40);
 await app.click(app.$('#lamp-panel').querySelector('[data-restore="play-center"]'));await app.advance(40);
 assert.deepEqual(calls,[]);
 assert.equal(app.$('#toast').textContent,'Hue Play Center could not be added · the lamp does not respond');
 assert.equal(app.lamp('play-center'),null,'it stays out of the room');
 assert.equal(app.run('lamps.find(l=>l.id==="play-center").enabled'),false);
 assert.equal(app.run('past.length'),steps,'no undo step');
});

test('linkLamp resolves once the core lists the change, or false when it is refused',async()=>{
 // Discovery does not offer the lamp, so opening the page does not connect it first.
 const id=discovered().id;let lights=[],answer={status:200,body:{accepted:true,restarting:true}};
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),discovery:{connected:true,devices:[],providers:{govee:'ready',hue:'ready'}},lights:()=>answer});
 await app.advance(1500);
 app.run('globalThis.linked=[];linkLamp(lamps.find(l=>l.id==="'+id+'"),"connect").then(ok=>linked.push(ok))');await app.advance(100);
 assert.deepEqual(json(app,'linked'),[],'not before the core lists it');
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.deepEqual(json(app,'linked'),[true]);
 // A lamp already in the wanted state needs no request.
 answer=null;app.run('linkLamp(lamps.find(l=>l.id==="'+id+'"),"connect").then(ok=>linked.push(ok))');await app.advance(100);
 assert.deepEqual(json(app,'linked'),[true,true]);
 answer={status:409,body:{accepted:false,reason:'unavailable'}};
 app.run('linkLamp(lamps.find(l=>l.id==="'+id+'"),"disconnect").then(ok=>linked.push(ok))');await app.advance(100);
 assert.deepEqual(json(app,'linked'),[true,true,false]);
});

// Undo and redo keep the rule: a lamp in the room is connected.
test('undo of a placement disconnects the lamp, and redo connects it again',async()=>{
 const id=discovered().id,calls=[];let lights=[];
 const app=await harness({live:()=>liveOk({lights}),lights:acceptLights(calls)});
 await app.advance(100);
 await placeFound(app);
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 const steps=app.run('past.length');
 app.run('undo()');await app.advance(40);
 assert.deepEqual(calls.at(-1),['/api/lights/remove',{id}]);
 assert.ok(app.lamp(id),'drawn until the core lets it go');
 assert.equal(app.run('changeLabel(lamps.find(l=>l.id==="'+id+'"))'),'Disconnecting…');
 assert.equal(app.run('past.length'),steps-1);
 lights=[];await app.advance(1500);
 assert.equal(app.lamp(id),null);
 assert.equal(app.$('#toast').textContent,'Removed Third <lamp>');
 assert.equal(app.run('linking.size'),0);
 await app.advance(300);
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id),'the row is not saved');
 app.run('redo()');await app.advance(40);
 assert.deepEqual(calls.at(-1),['/api/lights/enroll',{id,room:'room-00000001',placed:true}]);
 assert.ok(app.lamp(id));
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
 assert.equal(calls.length,3);
});

test('undo of a removal connects the lamp again',async()=>{
 const id=discovered().id,calls=[];let lights=[enrolledRow(id)];
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),lights:acceptLights(calls)});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));
 lights=[];await app.advance(1500);
 assert.equal(app.lamp(id),null);
 app.run('undo()');await app.advance(40);
 assert.deepEqual(calls,[['/api/lights/remove',{id}],['/api/lights/enroll',{id,room:'room-00000001',placed:true}]]);
 assert.ok(app.lamp(id),'drawn again while it connects');
 assert.equal(app.run('changeLabel(lamps.find(l=>l.id==="'+id+'"))'),'Connecting…');
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
 await app.advance(300);
 assert.ok(app.posts.at(-1).body.devices.some(r=>r.id===id),'the row is saved again');
});

test('a refused change after undo or redo is taken back without a history step',async()=>{
 const id=discovered().id;let lights=[enrolledRow(id)],answer={status:200,body:{accepted:true,restarting:true}};
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),lights:()=>answer});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));
 lights=[];await app.advance(1500);
 // Undo of the removal: the core refuses the lamp, so it leaves the room again.
 answer={status:409,body:{accepted:false,reason:'area_full'}};
 app.run('undo()');await app.advance(40);
 const steps=[app.run('past.length'),app.run('future.length')];
 await app.advance(100);
 assert.equal(app.lamp(id),null);
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be added · the Hue entertainment area is full');
 assert.deepEqual([app.run('past.length'),app.run('future.length')],steps,'no history step');
 await app.advance(300);
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id),'the row is not saved');
 // Redo of the removal while the core keeps the lamp: it stays.
 answer={status:200,body:{accepted:true,restarting:true}};
 app.run('redo()');await app.advance(40);
 assert.equal(app.lamp(id),null,'already out of the room: nothing to disconnect');
 // A placement undone while the core refuses the removal: the lamp comes back.
 await app.click(app.$('#list-toggle'));
 await placeFound(app);
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 answer={status:409,body:{accepted:false,reason:'unavailable'}};
 const before=[app.run('past.length'),app.run('future.length')];
 app.run('undo()');await app.advance(100);
 assert.ok(app.lamp(id),'the lamp is back in the room');
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be removed · the lamp does not respond');
 assert.deepEqual([app.run('past.length'),app.run('future.length')],[before[0]-1,before[1]+1],'only the undo itself');
 await app.advance(300);
 assert.ok(app.posts.at(-1).body.devices.some(r=>r.id===id),'the row is saved');
});

test('Undo of an edit made while an undone removal connected does not bring a refused lamp back',async()=>{
 const id=discovered().id,calls=[];let lights=[enrolledRow(id)],release;
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),
  lights:(url,body)=>{calls.push([url,body]);return url==='/api/lights/remove'?acceptLight():new Promise(done=>{release=()=>done({status:409,body:{accepted:false,reason:'area_full'}})})}});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));
 lights=[];await app.advance(1500);
 assert.equal(app.lamp(id),null);
 // Undo of the removal connects it; the desk moves while it connects.
 app.run('undo()');await app.advance(40);
 assert.deepEqual(calls.at(-1),['/api/lights/enroll',{id,room:'room-00000001',placed:true}]);
 const desk=()=>app.run('environment.deskX??0'),start=desk();
 const node=app.stage.querySelector('[data-select="desk"][tabindex]');
 node.focus();await app.press(node,'ArrowRight');await app.advance(300);
 assert.notEqual(desk(),start,'the desk moved');
 release();await app.advance(400);
 assert.equal(app.lamp(id),null,'the refused lamp left the room');
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be added · the Hue entertainment area is full');
 assert.ok(app.run('past.every(e=>!JSON.parse(e.s).lamps.some(l=>l.id==='+JSON.stringify(id)+'&&l.enabled!==false))'),'no step has the refused lamp in the room');
 const sent=calls.length;
 await app.click(app.$('#undo'));await app.advance(400);
 assert.equal(desk(),start,'Undo takes the desk back');
 assert.equal(app.lamp(id),null,'and not the refused lamp');
 assert.equal(calls.length,sent,'no new connection is asked');
});

test('a placement whose request timed out leaves the room when the server takes its row out',async()=>{
 const id=discovered().id,calls=[];
 const app=await harness({live:()=>liveOk({mode:'idle',lights:[]}),lights:(url,body)=>{calls.push(body.id);return {status:503,body:{error:'light change timed out'}}}});
 await app.advance(100);
 await placeFound(app);await app.advance(300);
 assert.ok(app.server.layout.devices.some(r=>r.id===id),'saved while the core may still finish it');
 // The server learns the change was refused and takes the row out (a layout write).
 const layout=structuredClone(app.server.layout);layout.devices=layout.devices.filter(r=>r.id!==id);
 app.server.layout=layout;app.server.revision='r90';
 const sent=app.posts.length;
 await app.advance(3000);
 assert.equal(app.run('revision'),'r90','the page followed the server');
 assert.equal(app.lamp(id),null,'the row left the room');
 await app.advance(95000);
 assert.equal(app.lamp(id),null);
 assert.ok(app.posts.slice(sent).every(p=>!p.body.devices.some(r=>r.id===id)),'no save brings it back');
 assert.deepEqual(calls,[id],'not asked again');
});

test('Undo of an edit made while a removal ran does not bring the removed lamp back',async()=>{
 const id=discovered().id,calls=[];let lights=[enrolledRow(id)],release;
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),
  lights:(url,body)=>{calls.push([url,body]);return url==='/api/lights/remove'?new Promise(done=>{release=()=>done({status:200,body:{accepted:true,restarting:true}})}):acceptLight()}});
 await app.advance(1500);
 await app.click(app.$('#list-toggle'));const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));
 await app.click(panel.querySelector('[data-remove-ok="'+id+'"]'));await app.advance(40);
 await app.click(app.$('#list-toggle'));
 // The desk moves while the lamp disconnects: that entry has the lamp in the room.
 const desk=()=>app.run('environment.deskX??0'),start=desk();
 const node=app.stage.querySelector('[data-select="desk"][tabindex]');
 node.focus();await app.press(node,'ArrowRight');await app.advance(300);
 assert.notEqual(desk(),start,'the desk moved');
 release();lights=[];await app.advance(1500);
 assert.equal(app.lamp(id),null,'removed');
 assert.equal(app.run('past.length'),2,'the removal and the desk move');
 assert.ok(!app.run('JSON.parse(past[1].s).lamps.some(l=>l.id==='+JSON.stringify(id)+')'),'the desk move entry lost the lamp');
 await app.click(app.$('#undo'));await app.advance(400);
 assert.equal(desk(),start,'Undo takes the desk back');
 assert.equal(app.lamp(id),null,'and not the removed lamp');
 assert.equal(calls.length,1,'no connection is asked');
 // Undo of the removal itself brings the lamp back and connects it.
 await app.click(app.$('#undo'));await app.advance(40);
 assert.ok(app.lamp(id));
 assert.deepEqual(calls.at(-1),['/api/lights/enroll',{id,room:'room-00000001',placed:true}]);
});

test('Undo of an edit made while an undone placement disconnected does not bring the lamp back',async()=>{
 const id=discovered().id,calls=[];let lights=[],release;
 const app=await harness({live:()=>liveOk({lights}),
  lights:(url,body)=>{calls.push([url,body]);return url==='/api/lights/remove'?new Promise(done=>{release=()=>done({status:200,body:{accepted:true,restarting:true}})}):acceptLight()}});
 await app.advance(100);
 app.run('setLamp(lamps.find(l=>l.id==="play-left"),l=>{l.scale=70})');
 await placeFound(app);
 lights=[enrolledRow(id)];await app.advance(1500);
 app.run('undo()');await app.advance(40);
 assert.deepEqual(calls.at(-1),['/api/lights/remove',{id}]);
 const desk=()=>app.run('environment.deskX??0'),start=desk();
 const node=app.stage.querySelector('[data-select="desk"][tabindex]');
 node.focus();await app.press(node,'ArrowRight');await app.advance(300);
 release();lights=[];await app.advance(1500);
 assert.equal(app.lamp(id),null);
 const sent=calls.length;
 await app.click(app.$('#undo'));await app.advance(400);
 assert.equal(desk(),start,'Undo takes the desk back');
 assert.equal(app.lamp(id),null,'and not the lamp');
 assert.equal(calls.length,sent,'no connection is asked');
});

test('overlapping placements each find their own undo step',async()=>{
 const a=discovered(),b=discovered({id:'device-'+'e'.repeat(32),name:'Fourth'}),answers=new Map();
 const app=await harness({live:()=>liveOk({lights:[]}),discovery:{connected:true,devices:[a,b],providers:{govee:'ready',hue:'ready'}},
  lights:(url,body)=>new Promise(done=>answers.set(body.id,done))});
 await app.advance(100);
 const place=(entry,x)=>app.run('placeDevice('+JSON.stringify({...entry,form:'lamp'})+',{x:'+x+',h:0})');
 const refuse=id=>answers.get(id)({status:409,body:{accepted:false,reason:'area_full'}});
 const steps=app.run('past.length');
 // Both refused, the first one first: B's undo step had A in it.
 place(a,-150);await app.advance(40);place(b,150);await app.advance(40);
 assert.equal(app.run('past.length'),steps+2);
 refuse(a.id);await app.advance(100);
 assert.equal(app.lamp(a.id),null);
 refuse(b.id);await app.advance(100);
 assert.equal(app.lamp(b.id),null);
 assert.equal(app.run('past.length'),steps,'neither placement is an undo step');
 // The first one accepted, the second refused.
 answers.clear();
 place(a,-150);await app.advance(40);place(b,150);await app.advance(40);
 answers.get(a.id)({status:200,body:{accepted:true,restarting:true}});await app.advance(40);
 refuse(b.id);await app.advance(100);
 assert.ok(app.lamp(a.id));assert.equal(app.lamp(b.id),null);
 assert.equal(app.run('past.length'),steps+1,'only the accepted placement is an undo step');
 assert.ok(app.run('past.every(e=>!JSON.parse(e.s).lamps.some(l=>l.id==='+JSON.stringify(b.id)+'))'),'no entry has the refused lamp');
});

test('a placement both the page and the server take out after a refusal saves once more, without the row',async()=>{
 const id=discovered().id;let app,release;
 // The server takes the staged row out of the saved layout (a layout write), then refuses.
 app=await harness({live:()=>liveOk({mode:'idle',lights:[]}),lights:()=>new Promise(done=>{release=()=>{
  const layout=structuredClone(app.server.layout);layout.devices=layout.devices.filter(r=>r.id!==id);
  app.server.layout=layout;app.server.revision='r90';done({status:409,body:{accepted:false,reason:'area_full'}});
 }})});
 await app.advance(100);
 await placeFound(app);await app.advance(300);
 assert.ok(app.server.layout.devices.some(r=>r.id===id),'saved while it connects');
 const sent=app.posts.length;
 release();await app.advance(3000);
 assert.equal(app.lamp(id),null);
 const after=app.posts.slice(sent);
 assert.ok(after.length<=2,'at most one save and one more after the conflict');
 assert.ok(after.every(p=>!p.body.devices.some(r=>r.id===id)),'no save has the row');
 assert.ok(!app.server.layout.devices.some(r=>r.id===id));
 assert.equal(app.run('revision'),app.server.revision,'the page is on the server revision');
 await app.advance(5000);
 assert.equal(app.posts.length,sent+after.length,'no conflict loop');
});

test('Redo of an edit after a refused Redo of a placement does not bring the lamp back',async()=>{
 const id=discovered().id,calls=[];let lights=[],answer=acceptLight();
 const app=await harness({live:()=>liveOk({lights}),lights:(url,body)=>{calls.push([url,body]);return url==='/api/lights/remove'?acceptLight():answer}});
 await app.advance(100);
 await placeFound(app);
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 const desk=()=>app.run('environment.deskX??0'),start=desk();
 const node=()=>app.stage.querySelector('[data-select="desk"][tabindex]');
 node().focus();await app.press(node(),'ArrowRight');await app.advance(300);
 const moved=desk();assert.notEqual(moved,start);
 // Undo the desk move, then the placement (the lamp disconnects).
 app.run('undo()');await app.advance(300);assert.equal(desk(),start);
 app.run('undo()');await app.advance(40);lights=[];await app.advance(1500);
 assert.equal(app.lamp(id),null);
 // Redo of the placement is refused.
 answer={status:409,body:{accepted:false,reason:'area_full'}};
 app.run('redo()');await app.advance(400);
 assert.equal(app.lamp(id),null,'the refused lamp left the room');
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be added · the Hue entertainment area is full');
 assert.ok(app.run('future.every(e=>!JSON.parse(e.s).lamps.some(l=>l.id==='+JSON.stringify(id)+'))'),'no Redo entry has the refused lamp');
 // Redo of the desk move keeps the move, without the lamp.
 const sent=calls.length;
 app.run('redo()');await app.advance(400);
 assert.equal(desk(),moved,'Redo moves the desk again');
 assert.equal(app.lamp(id),null,'and does not bring the lamp back');
 assert.equal(calls.length,sent,'no new connection is asked');
});

test('a refused Redo of a placement leaves a later, separate placement of the lamp redoable',async()=>{
 const id=discovered().id,calls=[],core=new Set();let refuse=false;
 const app=await harness({live:()=>liveOk({lights:[...core].map(x=>enrolledRow(x))}),lights:(url,body)=>{
  calls.push([url,body]);
  if(url==='/api/lights/remove'){core.delete(body.id);return acceptLight()}
  if(refuse)return {status:409,body:{accepted:false,reason:'area_full'}};
  core.add(body.id);return acceptLight();
 }});
 await app.advance(1500);
 const place=x=>app.run('placeDevice('+JSON.stringify({...discovered(),form:'lamp'})+',{x:'+x+',h:0})');
 const at=()=>app.run('lamps.find(l=>l.id==="'+id+'"&&l.enabled!==false)?.x??null');
 // Place, remove, place again elsewhere.
 place(-150);await app.advance(1500);assert.equal(at(),-150);
 app.run('removeLampById("'+id+'")');await app.advance(1500);assert.equal(at(),null);
 place(150);await app.advance(1500);assert.equal(at(),150);
 // Undo all three.
 for(let i=0;i<3;i++){app.run('undo()');await app.advance(1500)}
 assert.equal(at(),null);assert.equal(app.run('future.length'),3);
 // Redo of the first placement is refused.
 refuse=true;app.run('redo()');await app.advance(400);
 assert.equal(at(),null);
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be added · the Hue entertainment area is full');
 assert.ok(app.run('future.some(e=>JSON.parse(e.s).lamps.some(l=>l.id==="'+id+'"&&l.x===150))'),'the second placement stays');
 // The removal redoes nothing; the second placement places and connects the lamp again.
 refuse=false;app.run('redo()');await app.advance(1500);assert.equal(at(),null);
 app.run('redo()');await app.advance(1500);
 assert.equal(at(),150,'the second placement is redone');
 assert.deepEqual(calls.at(-1),['/api/lights/enroll',{id,room:'room-00000001',placed:true}]);
});

test('undo and redo wait while a lamp is connecting or disconnecting',async()=>{
 const id=discovered().id;let release,lights=[];
 const app=await harness({live:()=>liveOk({lights}),lights:()=>new Promise(done=>{release=()=>done({status:200,body:{accepted:true,restarting:true}})})});
 await app.advance(100);
 app.run('setLamp(lamps.find(l=>l.id==="play-left"),l=>{l.scale=70})');
 await placeFound(app);
 const steps=app.run('past.length');
 app.run('undo()');await app.advance(40);
 assert.equal(app.$('#toast').textContent,'Finishing Third <lamp>… undo after it');
 assert.ok(app.lamp(id));assert.equal(app.run('past.length'),steps);
 release();await app.advance(100);
 app.run('undo()');await app.advance(40);
 assert.equal(app.$('#toast').textContent,'Finishing Third <lamp>… undo after it','also while the core has not listed it');
 lights=[enrolledRow(id)];await app.advance(1500);
 app.run('undo();undo()');await app.advance(40);
 app.run('redo()');await app.advance(40);
 assert.equal(app.$('#toast').textContent,'Finishing Third <lamp>… redo after it');
});

// Rows left in a room without a connection by earlier versions are connected on open.
// The first use of a control in the page; opening it alone connects nothing.
async function act(app){app.dispatch(app.$('#undo'),'pointerdown');await app.settle()}

test('opening Light Studio connects nothing until the owner uses it',async()=>{
 for(const [type,extra] of [['pointerdown',{}],['keydown',{key:'Enter'}]]){
  const calls=[],app=await harness({layout:withThird(),live:()=>liveOk({lights:[]}),lights:acceptLights(calls)});
  await app.advance(5000);
  assert.deepEqual(calls,[],'another site can open the page');
  // Dismissing an unexpected window is not a use of Light Studio.
  app.dispatch(app.document.body,'keydown',{key:'Escape'});
  app.dispatch(app.$('#undo'),'keydown',{key:'Escape'});
  app.dispatch(app.document.body,'keydown',{key:'Enter'});
  app.dispatch(app.document.body,'pointerdown');await app.advance(5000);
  assert.deepEqual(calls,[]);
  app.dispatch(app.$('#undo'),type,extra);await app.advance(1500);
  assert.equal(calls.length,1,type);
  await act(app);await app.advance(5000);
  assert.equal(calls.length,1,'one try per room entry');
 }
});

test('a lamp that discovery finds late is still connected in this visit',async()=>{
 const calls=[],id=discovered().id;let devices=[];
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[]}),lights:acceptLights(calls),
  discovery:()=>({connected:true,devices,providers:{govee:'scanning',hue:'ready'}})});
 await act(app);await app.advance(5000);
 assert.deepEqual(calls,[],'the scan has not found it');
 devices=[discovered()];await app.advance(5000);
 assert.deepEqual(calls,[['/api/lights/enroll',{id,room:'room-00000001'}]]);
 await app.advance(10000);assert.equal(calls.length,1);
});

test('a discovery request that never answers does not block the reconnect',async()=>{
 const calls=[];
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[]}),lights:acceptLights(calls),
  discovery:n=>n===1?new Promise(()=>{}):{connected:true,devices:[discovered()],providers:{govee:'ready',hue:'ready'}}});
 await act(app);await app.advance(4000);
 assert.equal(app.requests.discovery.length,1);
 await app.advance(4000);
 assert.equal(calls.length,1,'asked again after the deadline');
 // Entering a room does not wait for the deadline of the last one.
 const next=await harness({layout:withThird(),live:()=>liveOk({lights:[]}),discovery:()=>new Promise(()=>{})});
 await act(next);await next.advance(200);assert.equal(next.requests.discovery.length,1);
 next.run('enterRoom(currentRoom);connectLayout()');await next.advance(2000);
 assert.equal(next.requests.discovery.length,2);
});

test('a failed discovery request connects nothing from an older answer',async()=>{
 const calls=[];let failed=true;const found={connected:true,devices:[discovered()],providers:{govee:'ready',hue:'ready'}};
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[]}),lights:acceptLights(calls),discovery:()=>failed?new Error('down'):found});
 app.run('discovery='+JSON.stringify(found));
 await act(app);await app.advance(8000);
 assert.deepEqual(calls,[]);assert.ok(app.lamp(discovered().id),'the row stays');
 failed=false;await app.advance(5000);
 assert.equal(calls.length,1,'the next answer connects it');
});

test('a lamp another page connected and removed between two requests is not connected again',async()=>{
 const calls=[];let devices=[],lights=[],hold=null;
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),lights:acceptLights(calls),
  discovery:async()=>{if(hold)await hold;return {connected:true,devices,providers:{govee:'ready',hue:'ready'}}}});
 let answer;hold=new Promise(done=>{answer=done});
 await act(app);
 // The other page connects and removes it, here while a request runs.
 lights=[enrolledRow(discovered().id)];await app.advance(1500);
 lights=[];devices=[discovered()];await app.advance(1500);
 hold=null;answer();await app.advance(10000);
 assert.deepEqual(calls,[]);
});

test('a lamp another page connected and removed during the last request is not connected again',async()=>{
 const calls=[],none={connected:true,devices:[],providers:{govee:'ready',hue:'ready'}};let lights=[],answer;
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),lights:acceptLights(calls),
  discovery:n=>n<20?none:new Promise(done=>{answer=done})});
 await act(app);
 for(let i=0;i<90&&app.requests.discovery.length<20;i++)await app.advance(1000);
 assert.equal(app.requests.discovery.length,20,'the last request has started');
 lights=[enrolledRow(discovered().id)];await app.advance(1500);
 lights=[];await app.advance(1500);
 answer({...none,devices:[discovered()]});await app.advance(1500);
 assert.deepEqual(calls,[]);
});

test('a lamp that is never found stops the discovery requests',async()=>{
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[]}),discovery:{connected:true,devices:[],providers:{govee:'ready',hue:'ready'}}});
 await act(app);await app.advance(65000);
 const asked=app.requests.discovery.length;assert.equal(asked,20);
 await app.advance(10000);assert.equal(app.requests.discovery.length,asked);
});

test('a lamp disconnected during the visit is not connected again by itself',async()=>{
 const calls=[],id=discovered().id;let lights=[enrolledRow(id)];
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),lights:acceptLights(calls)});
 await act(app);await app.advance(1500);
 lights=[];await app.advance(5000);
 assert.deepEqual(calls,[]);
});

test('an unbound row is connected at the first owner action',async()=>{
 const id=discovered().id,calls=[];let lights=[];
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),lights:acceptLights(calls)});
 await act(app);await app.advance(1500);
 assert.deepEqual(calls,[['/api/lights/enroll',{id,room:'room-00000001'}]],'no further step');
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 assert.equal(app.run('past.length'),0,'no undo step');
 assert.equal(calls.length,1);
});

test('a connect the owner made is sent as placed; a retry at room open is not',async()=>{
 const id=discovered().id,other=discovered({id:'device-'+'e'.repeat(32),name:'Fourth'}),calls=[];let lights=[];
 const app=await harness({layout:withThird(),live:()=>liveOk({lights}),discovery:{connected:true,devices:[discovered(),other],providers:{govee:'ready',hue:'ready'}},lights:acceptLights(calls)});
 await act(app);await app.advance(1500);
 assert.deepEqual(calls,[['/api/lights/enroll',{id,room:'room-00000001'}]],'the row left by an earlier version: no placed');
 lights=[enrolledRow(id)];await app.advance(1500);
 app.run('placeDevice('+JSON.stringify({...other,form:'lamp'})+',{x:-150,h:0})');await app.advance(40);
 assert.deepEqual(calls.at(-1),['/api/lights/enroll',{id:other.id,room:'room-00000001',placed:true}],'a placement is placed');
});

test('a row refused at room open leaves the room history too',async()=>{
 const id=discovered().id,calls=[];let release=null;
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[]}),
  lights:(url,body)=>{calls.push(body);return calls.length===1?{status:409,body:{accepted:false,reason:'restarting'}}:new Promise(done=>{release=()=>done({status:409,body:{accepted:false,reason:'area_full'}})})}});
 await act(app);await app.advance(1500);
 assert.equal(calls.length,1);assert.ok(app.lamp(id),'kept for the next entry');
 // The room is entered again; the desk moves while the retry runs, so that undo step has the row.
 app.run('enterRoom(currentRoom);connectLayout()');await app.advance(1500);
 assert.deepEqual(calls.at(-1),{id,room:'room-00000001'},'a retry, not a placement');
 const desk=()=>app.run('environment.deskX??0'),start=desk();
 const node=app.stage.querySelector('[data-select="desk"][tabindex]');
 node.focus();await app.press(node,'ArrowRight');await app.advance(300);
 assert.notEqual(desk(),start);
 assert.ok(app.run('past.some(e=>JSON.parse(e.s).lamps.some(l=>l.id==='+JSON.stringify(id)+'))'),'the step has the row');
 release();await app.advance(400);
 assert.equal(app.lamp(id),null,'refused: the row leaves');
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be added · the Hue entertainment area is full');
 assert.ok(app.run('past.every(e=>!JSON.parse(e.s).lamps.some(l=>l.id==='+JSON.stringify(id)+'))'),'no step has it');
 const sent=calls.length;
 await app.click(app.$('#undo'));await app.advance(400);
 assert.equal(desk(),start,'Undo takes the desk back');
 assert.equal(app.lamp(id),null,'and not the refused row');
 assert.equal(calls.length,sent,'no new connection is asked');
 await app.advance(300);
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id),'not saved again');
});

test('open connects only lamps the core does not list and discovery offers',async()=>{
 const id=discovered().id,calls=[];
 // The core's lights are not known yet: nothing is sent.
 let app=await harness({layout:withThird(),live:()=>liveOk(),lights:acceptLights(calls)});
 await app.advance(3000);assert.deepEqual(calls,[]);
 // The lamp is offline: it stays Not connected.
 app=await harness({layout:withThird(),live:()=>liveOk({lights:[]}),discovery:{connected:true,devices:[discovered({online:false})],providers:{govee:'ready',hue:'ready'}},lights:acceptLights(calls)});
 await app.advance(3000);assert.deepEqual(calls,[]);
 assert.equal(app.lamp(id).querySelector('[data-link-badge]').dataset.tooltip,'Not connected');
});

test('an unreachable core on open keeps the unbound row',async()=>{
 const id=discovered().id,calls=[];let answer={status:503,body:{accepted:false}};
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[]}),lights:(url,body)=>{calls.push([url,body]);return answer}});
 await act(app);await app.advance(1500);
 assert.equal(calls.length,1);
 assert.ok(app.lamp(id),'the row stays');
 assert.equal(app.lamp(id).querySelector('[data-link-badge]').dataset.tooltip,'Not connected');
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),true);
 assert.doesNotMatch(app.$('#toast').textContent,/could not be added/,'a row that stays is no failure to say');
 await app.advance(300);
 assert.ok(app.server.layout.devices.some(r=>r.id===id),'the row stays saved');
 // A lamp that is restarting is tried again later as well; nothing is sent until then.
 await app.advance(5000);assert.equal(calls.length,1,'one try per open');
 answer={status:409,body:{accepted:false,reason:'restarting'}};
 app.run('enterRoom(currentRoom);connectLayout()');await app.advance(1500);
 assert.equal(calls.length,2,'tried again when the room is entered');
 assert.ok(app.lamp(id));
 assert.doesNotMatch(app.$('#toast').textContent,/could not be added/);
 // Sync that could not be stopped keeps the row for the next entry too.
 answer={status:409,body:{accepted:false,reason:'sync_active'}};
 app.run('enterRoom(currentRoom);connectLayout()');await app.advance(1500);
 assert.equal(calls.length,3);
 assert.ok(app.lamp(id));
 assert.doesNotMatch(app.$('#toast').textContent,/could not be added/);
 // So does a full light change queue: nothing was sent.
 answer={status:503,body:{error:'light change queue full'}};
 app.run('enterRoom(currentRoom);connectLayout()');await app.advance(1500);
 assert.equal(calls.length,4);
 assert.ok(app.lamp(id));
 assert.doesNotMatch(app.$('#toast').textContent,/could not be added/);
 // A definite refusal takes the row out of the room.
 answer={status:409,body:{accepted:false,reason:'area_full'}};
 app.run('enterRoom(currentRoom);connectLayout()');await app.advance(1500);
 assert.equal(calls.length,5);
 assert.equal(app.lamp(id),null);
 assert.equal(app.$('#toast').textContent,'Third <lamp> could not be added · the Hue entertainment area is full');
 assert.equal(app.run('past.length'),0,'no undo step');
 await app.advance(300);
 assert.ok(!app.posts.at(-1).body.devices.some(r=>r.id===id),'the row leaves the saved layout');
});

// ---------------------------------------------------------------- rooms --
const BEDROOM='room-0000000b',OFFICE='room-00000001';
function bedroomLayout(){return {version:7,gridStepCm:5,room:'Bedroom',desk:{width:120,height:75},screen:{positionCm:{x:60,height:100},inches:27},devices:[{id:'govee-right',scale:70,positionCm:{x:140,height:60},orientation:'horizontal'}]};}
function twoRooms(extra={}){return {rooms:[{id:OFFICE,name:'Office'},{id:BEDROOM,name:'Bedroom',layout:bedroomLayout()}],sync:OFFICE,lights:{},assigned:{'govee-right':BEDROOM},placed:{'govee-right':BEDROOM},...extra};}

test('a room switch waits for a retry that starts while the last save finishes',async()=>{
 const id=discovered().id,calls=[];let connected=false,hold=null,release;
 const app=await harness({rooms:twoRooms(),layout:withThird(),
  live:()=>connected?liveOk({lights:[]}):{version:1,connected:false,mode:'unknown',sync:{state:'unknown'},lamps:{}},
  onPost:async()=>{if(hold)await hold},
  lights:(url,body)=>{calls.push(body);return new Promise(done=>{release=()=>done({status:409,body:{accepted:false,reason:'area_full'}})})}});
 await app.advance(1500);
 assert.deepEqual(calls,[],'the core is not known yet: no retry');
 // An edit is saved while the owner switches rooms; the save waits.
 let open;hold=new Promise(done=>open=done);
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'ArrowRight');await app.advance(300);
 app.run('switchRoom("'+BEDROOM+'")');await app.advance(10);
 // The core answers meanwhile, and the retry of the unconnected row starts.
 connected=true;await app.advance(100);
 assert.deepEqual(calls,[{id,room:OFFICE}]);
 hold=null;open();await app.advance(10);
 assert.equal(app.run('currentRoom'),OFFICE,'the switch waits for the change');
 assert.equal(app.$('#toast').textContent,'Finishing Third <lamp>… switch rooms after it');
 release();await app.advance(400);
 assert.equal(app.lamp(id),null,'the refusal acts on its own room');
 assert.equal(app.run('currentRoom'),OFFICE);
});

test('the room cards switch rooms; each room has its own layout, draft and Sync settings',async()=>{
 const storage=new Map([['light-studio-view-v1','sync']]);
 const layout=saved();layout.devices=layout.devices.filter(d=>d.id!=='govee-right');
 const app=await harness({rooms:twoRooms(),layout,storage,syncBox:syncingBox()});await app.advance(100);
 assert.equal(app.$('#room-name').textContent,'Office');
 assert.equal(app.$('#room-box').hidden,false,'the Sync Box room is marked');
 assert.equal(app.run('mode'),'sync');assert.ok(!app.$('#app').classList.contains('no-sync'));
 await app.click(app.$('#room-switch'));await app.advance(0);
 const cards=app.$('#room-cards');assert.equal(cards.hidden,false);
 assert.deepEqual(cards.querySelectorAll('[data-room-card]').map(c=>c.dataset.roomCard),[OFFICE,BEDROOM]);
 assert.ok(cards.querySelector('[data-room-card="'+OFFICE+'"]').classList.contains('current'));
 assert.ok(cards.querySelector('[data-room-card="'+OFFICE+'"] .rc-box'),'the Sync Box shows on its room');
 assert.deepEqual(app.requests.otherLayouts,[BEDROOM],'the other rooms are drawn from their layouts');
 assert.equal(cards.querySelectorAll('[data-room-card="'+BEDROOM+'"] .rc-lamp').length,1);
 await app.click(cards.querySelector('[data-room-go="'+BEDROOM+'"]'));await app.advance(0);
 assert.equal(cards.hidden,true);
 assert.equal(app.$('#room-name').textContent,'Bedroom');
 assert.deepEqual(json(app,'lamps.map(l=>l.id)'),['govee-right']);
 assert.equal(app.storage.get('light-studio-room-v1'),BEDROOM);
 assert.ok(app.$('#app').classList.contains('no-sync'),'Sync settings stay in the Sync Box room');
 assert.equal(app.run('mode'),'placement','the view without Sync while the box syncs another room');
 assert.equal(app.storage.has('light-studio-view-v1'),false,'no view is stored');
 assert.equal(app.run('past.length'),0,'undo history belongs to its room');
 app.lamp('govee-right').focus();await app.press(app.lamp('govee-right'),'ArrowRight');await app.advance(300);
 assert.equal(app.posts.at(-1).room,BEDROOM);assert.equal(app.posts.at(-1).body.devices[0].positionCm.x,145);
 assert.ok(app.storage.has('light-studio-grid-v3:'+BEDROOM),'the room keeps its own browser draft');
 assert.equal(JSON.parse(app.storage.get('light-studio-grid-v3')).room,'Office','the first room keeps its draft');
 await app.click(app.$('#room-switch'));await app.advance(0);
 await app.click(app.$('#room-cards').querySelector('[data-room-go="'+OFFICE+'"]'));await app.advance(0);
 assert.equal(app.$('#room-name').textContent,'Office');assert.equal(app.run('mode'),'sync');
 assert.equal(app.lamp('govee-right'),null);assert.ok(app.lamp('govee-left'));
});

test('a remembered room opens first; a room deleted elsewhere falls back to the first room',async()=>{
 const app=await harness({rooms:twoRooms(),storage:new Map([['light-studio-room-v1',BEDROOM]])});await app.advance(100);
 assert.equal(app.$('#room-name').textContent,'Bedroom');assert.equal(app.requests.layout,0,'the first room is not loaded');
 const gone=await harness({rooms:twoRooms(),storage:new Map([['light-studio-room-v1','room-000000ff']])});await gone.advance(100);
 assert.equal(gone.$('#room-name').textContent,'Office');assert.equal(gone.storage.get('light-studio-room-v1'),OFFICE);
});

test('Found leaves out lamps of other rooms, and placing a lamp from the first room moves it first',async()=>{
 const other=discovered({id:'device-'+'c'.repeat(32),name:'Spare'});
 const rooms=twoRooms({placed:{'govee-right':BEDROOM,[discovered().id]:OFFICE}});
 const app=await harness({rooms,storage:new Map([['light-studio-room-v1',BEDROOM]]),discovery:{connected:true,devices:[discovered(),other],providers:{govee:'ready',hue:'ready'}},
  roomPost:(action,body,server)=>{if(action==='move'){server.index.assigned[body.light]=body.room;return null}return {status:404,body:{}}},lights:acceptLight});
 await app.advance(100);
 await app.click(app.$('#list-toggle'));await app.advance(0);
 const panel=app.$('#lamp-panel');
 assert.equal(panel.querySelector('[data-place="'+discovered().id+'"]'),null,'a lamp in another room is not found here');
 await app.click(panel.querySelector('[data-place="'+other.id+'"]'));
 app.dispatch(app.stage,'pointerdown',{clientX:500+100*3.3,clientY:600});await app.settle();await app.advance(300);
 assert.deepEqual(app.requests.roomPosts,[{url:'/api/rooms/move',body:{light:other.id,room:BEDROOM}}]);
 assert.equal(app.posts.at(-1).room,BEDROOM);assert.ok(app.posts.at(-1).body.devices.some(d=>d.id===other.id));
});

test('switching rooms during a pending placement is refused and the placement completes in its room',async()=>{
 const id=discovered().id;let release,lights=[];
 const app=await harness({rooms:twoRooms(),live:()=>liveOk({lights}),lights:()=>new Promise(done=>{release=()=>done({status:200,body:{accepted:true,restarting:true}})})});
 await app.advance(100);
 await placeFound(app);
 await app.click(app.$('#room-switch'));await app.advance(0);
 await app.click(app.$('#room-cards').querySelector('[data-room-go="'+BEDROOM+'"]'));await app.advance(0);
 assert.equal(app.run('currentRoom'),OFFICE,'the room stays');
 assert.equal(app.$('#toast').textContent,'Finishing Third <lamp>… switch rooms after it');
 release();await app.advance(100);
 // Still waiting for the core to list it: still refused.
 await app.click(app.$('#room-switch'));await app.advance(0);
 await app.click(app.$('#room-cards').querySelector('[data-room-go="'+BEDROOM+'"]'));await app.advance(0);
 assert.equal(app.run('currentRoom'),OFFICE);
 lights=[enrolledRow(id)];await app.advance(1500);
 assert.equal(app.$('#toast').textContent,'Added Third <lamp>');
 assert.equal(app.run('lamps.find(l=>l.id==="'+id+'").unbound'),false);
 await app.advance(300);
 assert.ok(app.posts.filter(p=>!p.room).at(-1).body.devices.some(r=>r.id===id),'saved in the room it was placed in');
 // Afterwards the switch works.
 await app.click(app.$('#room-switch'));await app.advance(0);
 await app.click(app.$('#room-cards').querySelector('[data-room-go="'+BEDROOM+'"]'));await app.advance(100);
 assert.equal(app.run('currentRoom'),BEDROOM);
});

test('during Sync a found lamp placed in another room connects there without a move',async()=>{
 const id=discovered().id,calls=[];
 const app=await harness({rooms:twoRooms(),storage:new Map([['light-studio-room-v1',BEDROOM]]),live:()=>liveOk({lights:[]}),
  roomPost:action=>action==='move'?{status:409,body:{accepted:false,reason:'sync_active'}}:null,lights:acceptLights(calls)});
 await app.advance(1500);
 assert.equal(app.run('currentRoom'),BEDROOM);
 await placeFound(app);await app.advance(300);
 assert.deepEqual(app.requests.roomPosts,[],'no move: the enrollment records the room');
 assert.deepEqual(calls,[['/api/lights/enroll',{id,room:BEDROOM,placed:true}]]);
 assert.ok(app.lamp(id));
 assert.doesNotMatch(app.$('#toast').textContent,/Not while Sync is on/);
});

test('Move to room moves a lamp with its corrections and reads the room again',async()=>{
 const app=await harness({layout:flat(),rooms:twoRooms(),roomPost:(action,body,server)=>{
  if(action!=='move')return {status:404,body:{}};
  server.index.assigned[body.light]=body.room;server.layout.devices=server.layout.devices.filter(d=>d.id!==body.light);server.revision='r9';return null}});
 await app.advance(100);
 app.dispatch(app.lamp('play-right').querySelector('.hit'),'pointerdown',{clientX:599,clientY:608});app.dispatch(app.stage,'pointerup');await app.settle();
 app.dispatch(app.stage.querySelector('[data-chip-action="more"]'),'pointerdown');await app.settle();
 await app.click(app.$('#object-menu').querySelector('[data-menu="move"]'));await app.advance(20);
 const target=app.$('#object-menu').querySelector('[data-menu="move-to-'+BEDROOM+'"]');assert.ok(target);
 assert.equal(app.$('#object-menu').querySelector('[data-menu="move-to-'+OFFICE+'"]'),null,'only the other rooms');
 await app.click(target);await app.advance(300);
 assert.deepEqual(app.requests.roomPosts.at(-1),{url:'/api/rooms/move',body:{light:'play-right',room:BEDROOM}});
 assert.equal(app.lamp('play-right'),null);assert.match(app.$('#toast').textContent,/Hue Play Right moved to Bedroom/);
 assert.equal(app.run('past.length'),0,'undo cannot bring the row back');
 assert.ok(app.posts.every(p=>!p.body.devices.some(d=>d.id==='play-right')),'the page never writes the moved row back');
});

test('rooms are added, renamed and deleted on the cards; a refusal is said on its card',async()=>{
 const NEW='room-0000000c';
 const app=await harness({rooms:twoRooms(),roomPost:(action,body,server)=>{
  if(action==='create'){server.index.rooms.push({id:NEW,name:body.name});server.rooms[NEW]={layout:{...bedroomLayout(),room:body.name,devices:[],version:7},revision:'n1'};return null}
  if(action==='rename'){server.index.rooms.find(r=>r.id===body.room).name=body.name;if(body.room===OFFICE){server.layout.room=body.name;server.revision='r7'}return null}
  if(action==='delete'){if(body.room===OFFICE)return {status:409,body:{accepted:false,reason:'has_sync_box'}};server.index.rooms=server.index.rooms.filter(r=>r.id!==body.room);return null}
  return {status:404,body:{}}}});
 await app.advance(100);
 await app.click(app.$('#room-switch'));await app.advance(0);
 await app.click(app.$('#room-cards').querySelector('[data-room-add]'));
 await app.press(app.$('#room-cards').querySelector('[data-room-new]'),'Escape');
 assert.equal(app.$('#room-cards').hidden,false,'Esc in a name field only leaves the field');
 assert.equal(app.$('#room-cards').querySelector('[data-room-new]'),null);
 await app.click(app.$('#room-cards').querySelector('[data-room-add]'));
 const input=app.$('#room-cards').querySelector('[data-room-new]');input.value='Hall';await app.press(input,'Enter');await app.advance(0);
 assert.deepEqual(app.requests.roomPosts.at(-1),{url:'/api/rooms/create',body:{name:'Hall'}});
 assert.equal(app.$('#room-name').textContent,'Hall','a new room opens');assert.equal(app.storage.get('light-studio-room-v1'),NEW);
 await app.click(app.$('#room-switch'));await app.advance(0);
 await app.click(app.$('#room-cards').querySelector('[data-room-delete="'+OFFICE+'"]'));
 await app.click(app.$('#room-cards').querySelector('[data-room-delete-ok="'+OFFICE+'"]'));await app.advance(0);
 assert.match(app.$('#room-cards').querySelector('[data-room-card="'+OFFICE+'"]').textContent,/The Sync Box is in this room/);
 await app.click(app.$('#room-cards').querySelector('[data-room-delete="'+NEW+'"]'));
 await app.click(app.$('#room-cards').querySelector('[data-room-delete-ok="'+NEW+'"]'));await app.advance(0);
 assert.equal(app.$('#room-name').textContent,'Office','deleting the open room opens the first one');
 assert.equal(app.storage.has('light-studio-grid-v3:'+NEW),false,'its draft is gone');
 assert.equal(app.$('#room-cards').hidden,false,'the cards stay open');
 await app.click(app.$('#room-cards').querySelector('[data-room-rename="'+OFFICE+'"]'));
 const name=app.$('#room-cards').querySelector('[data-room-name="'+OFFICE+'"]');name.value='Studio';await app.press(name,'Enter');await app.advance(0);
 assert.deepEqual(app.requests.roomPosts.at(-1),{url:'/api/rooms/rename',body:{room:OFFICE,name:'Studio'}});
 assert.equal(app.$('#room-name').textContent,'Studio','the open room reads its new name');
});

test('a room deleted elsewhere falls back to the first room when the rooms are read again',async()=>{
 const app=await harness({rooms:twoRooms(),storage:new Map([['light-studio-room-v1',BEDROOM]])});await app.advance(100);
 assert.equal(app.$('#room-name').textContent,'Bedroom');
 app.server.index.rooms=app.server.index.rooms.filter(r=>r.id!==BEDROOM);
 await app.click(app.$('#list-toggle'));await app.advance(0);
 assert.equal(app.$('#room-name').textContent,'Office');assert.match(app.$('#toast').textContent,/That room was deleted/);
 assert.equal(app.$('#lamp-panel').hidden,true);
});

test('the room cards say so when the rooms cannot be read',async()=>{
 const app=await harness({rooms:twoRooms(),roomsDown:()=>true});await app.advance(100);
 await app.click(app.$('#room-switch'));await app.advance(0);
 const cards=app.$('#room-cards');assert.equal(cards.hidden,false);
 assert.match(cards.textContent,/Light Studio server is unavailable/);
 assert.equal(cards.querySelector('[data-room-add]'),null,'nothing to add to without the rooms');
});

test('in a room without the Sync Box the view stays without Sync while the box syncs, and the Sync bar is hidden',async()=>{
 const box=fakeBox({...BOX,syncing:true});
 const app=await harness({rooms:twoRooms(),storage:new Map([['light-studio-room-v1',BEDROOM]]),syncBox:box.api});await app.advance(100);
 assert.equal(app.$('#room-name').textContent,'Bedroom');
 assert.equal(app.run('mode'),'placement');assert.ok(!app.$('#app').classList.contains('sync-mode'));
 assert.ok(app.$('#app').classList.contains('no-sync'),'the Sync bar is hidden here');
 await app.advance(6000);assert.equal(app.run('mode'),'placement','box polls do not bring the Sync view');
 await app.click(app.$('#room-switch'));await app.advance(0);
 await app.click(app.$('#room-cards').querySelector('[data-room-go="'+OFFICE+'"]'));await app.advance(0);
 assert.equal(app.run('mode'),'sync','the Sync Box room shows Sync');assert.ok(!app.$('#app').classList.contains('no-sync'));
 await stopSync(app);
 await app.click(app.$('#room-switch'));await app.advance(0);
 await app.click(app.$('#room-cards').querySelector('[data-room-go="'+BEDROOM+'"]'));await app.advance(0);
 box.status={...BOX,syncing:true};await app.advance(3000);
 assert.equal(app.run('mode'),'placement','Sync started elsewhere does not change this room');
 assert.ok(app.$('#app').classList.contains('no-sync'));
});

test('without a registered Sync Box no room shows the Sync settings',async()=>{
 const app=await harness({rooms:twoRooms({sync:null}),storage:new Map([['light-studio-view-v1','sync']])});await app.advance(100);
 assert.ok(app.$('#app').classList.contains('no-sync'));assert.equal(app.run('mode'),'placement');
 assert.equal(app.$('#room-box').hidden,true);
});

test('a click outside the lamp card keeps it open; its chip and Esc close it',async()=>{
 const app=await harness({layout:flat()});
 app.run('select("govee-left")');await app.settle();await openCard(app);
 const menu=app.$('#object-menu'),name=()=>menu.querySelector('.card-name').value;
 assert.equal(name(),'Govee Left');
 app.dispatch(app.stage,'pointerdown',{clientX:20,clientY:20});app.dispatch(app.stage,'pointerup');await app.click(app.stage);await app.advance(200);
 assert.equal(menu.hidden,false,'a click on the empty scene keeps the card');
 assert.equal(app.run('selected'),'govee-left','and the selection');
 await app.click(app.$('#list-toggle'));await app.advance(200);
 assert.equal(menu.hidden,false,'a click on the header keeps the card');
 await app.click(app.$('#list-toggle'));await app.advance(200);
 app.dispatch(app.lamp('play-right').querySelector('.hit'),'pointerdown',{clientX:599,clientY:608});app.dispatch(app.stage,'pointerup');await app.advance(200);
 assert.equal(menu.hidden,false,'another lamp takes over the open card');
 assert.equal(app.run('selected'),'play-right');assert.equal(name(),'Hue Play Right');
 app.dispatch(app.stage.querySelector('[data-chip-action="more"]'),'pointerdown');await app.advance(200);
 assert.equal(menu.hidden,true,'the chip closes the card');
 await openCard(app);await app.press(menu,'Escape');await app.advance(200);
 assert.equal(menu.hidden,true,'Esc closes the card');
});

test('while calibrating, a click on another lamp keeps the calibration',async()=>{
 const calls=[];
 const app=await harness({layout:flat(),live:liveOk(SYNC_IDLE),calibrate:(url,body)=>{calls.push([url,body]);return {status:200,body:{active:true}}}});
 app.run('select("play-center")');await openCard(app);
 await app.click(app.$('#object-menu [data-menu="calibrate"]'));await app.advance(20);
 app.dispatch(app.lamp('play-right').querySelector('.hit'),'pointerdown',{clientX:599,clientY:608});app.dispatch(app.stage,'pointerup');await app.advance(200);
 assert.equal(app.run('selected'),'play-center');assert.ok(app.$('#object-menu [data-cal="correction"]'),'still on the Calibrate page');
 assert.ok(!calls.some(([url])=>url==='/api/calibration/end'),'the session goes on');
});

test('a click outside the Sync Box connect card keeps it open; Cancel closes it',async()=>{
 const box=fakeBox();
 const app=await harness({syncBox:box.api});
 await app.click(app.$('#sync-box [data-box="connect"]'));
 await app.click(app.$('#box-card [data-box-ip]'));
 app.dispatch(app.stage,'pointerdown',{clientX:20,clientY:20});await app.click(app.stage);
 assert.equal(app.$('#box-card').hidden,false,'pairing goes on');
 assert.ok(!app.requests.box.some(r=>r.url==='/api/sync-box/cancel'));
 await app.click(app.$('#box-card [data-box="close"]'));
 assert.equal(app.$('#box-card').hidden,true);
});

test('every text button, icon button, confirmation and field comes from the shared controls',()=>{
 // Rows, segments, switches and cards are their own components; any other button goes
 // through btn() or iconBtn(), so a new Cancel cannot get a style of its own again.
 const own=new Set(['btn','icon-btn','card-row','lp-row','lp-tile','card-switch','box-action','rc-pick','rc-card','setup-pick']);
 const raw=[...code.matchAll(/<button[^>]*/g)].map(m=>m[0]).filter(b=>!/data-menu="'\+prefix/.test(b)&&!b.startsWith("<button ','"));
 for(const b of raw)assert.ok(own.has((/class="([a-z-]+)/.exec(b)||[])[1]),'a button outside the shared controls: '+b.slice(0,80));
 assert.deepEqual([...code.matchAll(/<input(?![^>]*type="(?:range|file)")[^>]*/g)].map(m=>m[0]).filter(i=>!/class="field/.test(i)&&!/class="card-name"/.test(i)&&!/class="dim-input"/.test(i)),[],'text fields use field()');
 const css=fs.readFileSync(path.join(STATIC,'style.css'),'utf8');
 for(const old of ['lp-confirm-btn','lp-connect','card-confirm','rc-confirm','rc-input','box-retry','card-reset','box-error'])
  assert.equal(css.includes(old)||code.includes(old),false,old+' is replaced by the shared controls');
});

test('the author byline sits under the name and opens the GitHub profile in a new tab',async()=>{
 const app=await harness();
 const by=app.$('.brand > a.byline');assert.ok(by,'the byline is part of the brand');
 assert.equal(by.textContent,'by Mykola Maksymenko');
 assert.equal(by.getAttribute('href'),'https://github.com/maksymenkoml');
 assert.equal(by.getAttribute('target'),'_blank');
 assert.equal(by.getAttribute('rel'),'noopener');
 assert.ok(app.$('.brand > .brand-line > #draft-status'),'the saved mark stays next to the name');
});

test('the page uses three type sizes and scene labels keep them at any window size',async()=>{
 const css=fs.readFileSync(path.join(STATIC,'style.css'),'utf8');
 assert.match(css,/--fs-title:15px;--fs-ui:13px;--fs-small:12px/);
 const raw=[...css.matchAll(/([^{}]+)\{[^{}]*font-size:(\d[\d.]*px)/g)].map(m=>m[1].trim()+' '+m[2]);
 // Only the "!" glyphs of the draft status and the health badge keep a size of their own.
 assert.deepEqual(raw.map(r=>r.split(' ').pop()).sort(),['10px','11px'],'font sizes outside the scale: '+raw.join(', '));
 const app=await harness();
 assert.match(app.run("labelUnit=.5,chipSvg(100,200,'Govee Left','',[])"),/translate\(100 200\) scale\(0\.5\)/,'a chip is drawn at screen size around its anchor');
 assert.match(app.run("labelUnit=.5,tagSvg(40,60,'80 cm')"),/^<g transform="translate\(40 60\) scale\(0\.5\) translate\(-40 -60\)">/,'so is a dimension tag');
});

test('a Play lamp lights the wall around it, below the desktop as well as above',async()=>{
 const app=await harness();
 const washes=[...app.stage.querySelectorAll('[data-wash-for="play-left"] .render-wash')];
 assert.ok(washes.length>0,'the Play has a wall wash');
 for(const w of washes){
  assert.equal(w.tagName.toLowerCase(),'ellipse');
  assert.equal(+w.getAttribute('cy'),0,'centred on the lamp');
  assert.ok(+w.getAttribute('ry')>0,'reaching below it as far as above it');
 }
});

test('a segmented floor lamp lights the wall in its zone colours along its whole length',async()=>{
 const app=await harness();
 const washes=[...app.stage.querySelectorAll('[data-wash-for="govee-left"] .render-wash')];
 assert.ok(washes.length>0);
 for(const w of washes)assert.match(w.getAttribute('style')||'',/fill:url\(#wash-govee-left\)/,'not one averaged colour');
 const column=washes.find(w=>w.tagName.toLowerCase()==='rect');
 assert.ok(column,'an even column, not a shape that narrows to the foot');
 assert.equal(+column.getAttribute('width'),200);
});

test('every lamp gives the wall the same light: a long lamp spreads it thinner, white shows as clearly as colour',async()=>{
 const app=await harness();
 const share=id=>+app.stage.querySelector('[data-wash-for="'+id+'"] .render-wash').style.getPropertyValue('--wash-a');
 const play=share('play-left'),floor=share('govee-left');
 assert.equal(play,.7);
 assert.ok(floor<play/2,'the floor lamp wash covers more than twice the area of a Play spot');
 assert.ok(app.run('washBoost([[255,235,207]])')>app.run('washBoost([[255,0,0]])'),'a white light is drawn stronger than a saturated one');
 assert.equal(app.run('washBoost([[255,0,0]])'),1);
});

test('wall light adds up without burning out: washes blend with screen, so no lamp covers another whatever their order',async()=>{
 const css=fs.readFileSync(path.join(STATIC,'style.css'),'utf8');
 assert.match(css,/#wash-layer\{isolation:isolate\}/,'the blend stays inside the wash layer, over the wall');
 assert.match(css,/#wash-layer>\.lamp-wash\{mix-blend-mode:screen\}/,'commutative and never clips to white');
 assert.doesNotMatch(css,/mix-blend-mode:plus-lighter/);
 const app=await harness();
 const layer=app.stage.querySelector('#wash-layer');
 assert.ok([...layer.children].every(w=>w.tagName.toLowerCase()==='defs'||w.classList.contains('lamp-wash')),'every lamp wash is a direct child of the layer');
});

test('the lens glow is blurred even for a straight-line lamp: the bloom region does not use the bounding box',async()=>{
 const app=await harness();
 const f=app.stage.querySelector('filter#bloom');
 assert.equal(f.getAttribute('filterUnits'),'userSpaceOnUse','a vertical floor-lamp line has a zero-width box that disables an objectBoundingBox filter');
 for(const k of ['x','y'])assert.ok(+f.getAttribute(k)<=-400);
 for(const k of ['width','height'])assert.ok(+f.getAttribute(k)>=800);
});

const READY_BOX=()=>({state:'ready',name:'Sync Box',ip:'192.0.2.20',syncing:false});
const placeBox=(action,body,server)=>{if(action!=='sync-box')return {status:404,body:{}};server.index.sync=body.room;return null};

test('the Objects panel lists the Sync Box in its own room, which removes it after a confirm',async()=>{
 const app=await harness({rooms:twoRooms(),syncBox:READY_BOX,roomPost:placeBox});await app.advance(100);
 await app.click(app.$('#list-toggle'));await app.advance(0);
 const panel=app.$('#lamp-panel');
 assert.ok(panel.querySelector('[data-box-row]'),'the box is an object of its room');
 assert.equal(panel.querySelector('[data-box-room="ask"]'),null,'nothing to move in its own room');
 assert.match(panel.textContent,/Syncs this room with the screen/);
 await app.click(panel.querySelector('[data-remove="box"]'));
 assert.match(panel.querySelector('.confirm').textContent,/Remove the Sync Box from this room\?/);
 assert.deepEqual(app.requests.roomPosts,[],'nothing changes before the confirm');
 await app.click(panel.querySelector('[data-remove-ok="box"]'));await app.settle();
 assert.deepEqual(app.requests.roomPosts,[{url:'/api/rooms/sync-box',body:{room:null}}]);
 assert.equal(panel.querySelector('[data-box-row] [data-remove]'),null);
 assert.ok(panel.querySelector('[data-box-room="ask"]'),'a box in no room is offered again');
});

test('the Sync Box of another room is not listed',async()=>{
 const app=await harness({rooms:twoRooms(),storage:new Map([['light-studio-room-v1',BEDROOM]]),syncBox:READY_BOX});await app.advance(100);
 await app.click(app.$('#list-toggle'));await app.advance(0);
 const panel=app.$('#lamp-panel');
 assert.equal(panel.querySelector('[data-box-row]'),null);
 assert.doesNotMatch(panel.textContent,/Sync Box/);
});

test('a room adds the Sync Box in no room after a calm confirm, and Sync follows it there',async()=>{
 const app=await harness({rooms:twoRooms({sync:null}),storage:new Map([['light-studio-room-v1',BEDROOM]]),syncBox:READY_BOX,roomPost:placeBox});
 await app.advance(100);
 assert.ok(app.$('#app').classList.contains('no-sync'),'no Sync settings without the box');
 await app.click(app.$('#list-toggle'));await app.advance(0);
 const panel=app.$('#lamp-panel');
 assert.match(panel.textContent,/In no room/);
 await app.click(panel.querySelector('[data-box-room="ask"]'));
 const confirm=panel.querySelector('.confirm');
 assert.ok(confirm.classList.contains('calm'),'adding is not destructive');
 assert.match(confirm.textContent,/Sync drives the lamps of this room/);
 assert.ok(confirm.querySelector('[data-box-room="place"]').classList.contains('primary'));
 assert.deepEqual(app.requests.roomPosts,[],'nothing moves before the confirm');
 await app.click(confirm.querySelector('[data-box-room="place"]'));await app.settle();
 assert.deepEqual(app.requests.roomPosts,[{url:'/api/rooms/sync-box',body:{room:BEDROOM}}]);
 assert.ok(!app.$('#app').classList.contains('no-sync'),'Sync settings and Start/Stop appear in the new room');
 assert.ok(panel.querySelector('[data-box-row]'),'the box is now listed with this room');
 assert.equal(app.requests.box.filter(r=>r.url!=='/api/sync-box').length,0,'a paired box is not paired again');
});

test('cancelling the Sync Box confirm moves nothing',async()=>{
 const app=await harness({rooms:twoRooms({sync:null}),storage:new Map([['light-studio-room-v1',BEDROOM]]),syncBox:READY_BOX,roomPost:placeBox});
 await app.advance(100);
 await app.click(app.$('#list-toggle'));await app.advance(0);
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-box-room="ask"]'));
 await app.click(panel.querySelector('[data-box-room="cancel"]'));
 assert.equal(panel.querySelector('.confirm'),null);
 assert.deepEqual(app.requests.roomPosts,[]);
});

test('an unpaired Sync Box added to a room opens the connect card there',async()=>{
 const app=await harness({rooms:twoRooms({sync:null}),storage:new Map([['light-studio-room-v1',BEDROOM]]),roomPost:placeBox,
  syncBox:url=>url.endsWith('/find')?{boxes:[]}:{state:'none'}});
 await app.advance(100);
 await app.click(app.$('#list-toggle'));await app.advance(0);
 const panel=app.$('#lamp-panel');
 assert.match(panel.textContent,/Syncs a room with a display/);
 await app.click(panel.querySelector('[data-box-room="ask"]'));
 await app.click(panel.querySelector('[data-box-room="place"]'));await app.settle();
 assert.equal(app.server.index.sync,BEDROOM);
 assert.ok(panel.hidden,'the lamp panel gives way to the connect card');
 assert.ok(!app.$('#box-card').hidden,'the Sync Box connect card is open in this room');
});

test('a refused Sync Box move keeps the room and says why',async()=>{
 const app=await harness({rooms:twoRooms({sync:null}),storage:new Map([['light-studio-room-v1',BEDROOM]]),syncBox:READY_BOX,
  roomPost:()=>({status:409,body:{accepted:false,reason:'sync_active'}})});
 await app.advance(100);
 await app.click(app.$('#list-toggle'));await app.advance(0);
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-box-room="ask"]'));
 await app.click(panel.querySelector('[data-box-room="place"]'));await app.settle();
 assert.ok(app.$('#app').classList.contains('no-sync'));
 assert.match(app.$('#toast').textContent,/Not while Sync is on/);
 assert.ok(panel.querySelector('[data-box-room="ask"]'),'the move can be asked again');
});

test('a Sync Box that must connect again offers Reconnect in its own room',async()=>{
 const app=await harness({rooms:twoRooms(),syncBox:url=>url.endsWith('/find')?{boxes:[]}:{state:'unauthorized',name:'Sync Box',ip:'192.0.2.20'}});
 await app.advance(100);
 await app.click(app.$('#list-toggle'));await app.advance(0);
 const panel=app.$('#lamp-panel'),row=panel.querySelector('[data-box-row]');
 assert.match(row.textContent,/Needs connecting again/);
 await app.click(row.querySelector('[data-box-room="connect"]'));await app.settle();
 assert.ok(panel.hidden);assert.ok(!app.$('#box-card').hidden,'the connect card opens');
});

test('the Sync Box lies on the desk of its room only, beside the monitor stand until it is dragged',async()=>{
 const app=await harness({rooms:twoRooms(),syncBox:READY_BOX});await app.advance(100);
 const node=app.stage.querySelector('[data-select="box"]');
 assert.ok(node,'drawn in the Sync Box room');
 assert.equal(node.dataset.led,'ready','the front light shows a ready box');
 assert.equal(app.run('boxX()'),app.run('clampBoxX(environment.screen.x+BOX_GAP)'),'right of the stand');
 assert.equal(app.run('environment.box'),undefined,'no own place until dragged');
 assert.ok(!('syncBox' in app.run('pack()')),'nothing stored for the default place');
 const other=await harness({rooms:twoRooms(),storage:new Map([['light-studio-room-v1',BEDROOM]]),syncBox:READY_BOX});await other.advance(100);
 assert.equal(other.stage.querySelector('[data-select="box"]'),null,'not drawn in a room without it');
});

test('dragging the Sync Box moves it along the desktop and stores its place',async()=>{
 const app=await harness({rooms:twoRooms(),syncBox:READY_BOX});await app.advance(100);
 // The box lies halfway into the desk, never at the wall: the pointer takes it where it is
 // drawn and moves 10 cm at its depth.
 const start=app.run('boxX()'),at=json(app,'camera.at(boxX(),environment.height,boxDepth())'),x=at.x,y=at.y-5*at.k;
 assert.ok(at.k>1,'drawn in depth');
 app.dispatch(app.stage.querySelector('[data-select="box"] .box-body'),'pointerdown',{clientX:x,clientY:y});
 app.dispatch(app.stage,'pointermove',{clientX:x-10*3.3*at.k,clientY:y-200});
 app.dispatch(app.stage,'pointerup');await app.settle();await app.advance(2000);
 assert.equal(app.run('boxX()'),start-10,'it follows the pointer in 5 cm steps and stays on the desktop');
 assert.equal(app.posts.at(-1).body.syncBox.x,start-10+100,'the place is saved with the layout');
 assert.ok(app.$('#box-card').hidden,'a drag does not open the card');
 app.run('undo()');assert.equal(app.run('boxX()'),start,'undo puts it back');
 app.dispatch(app.stage.querySelector('[data-select="box"] .box-body'),'pointerdown',{clientX:x,clientY:y});
 app.dispatch(app.stage,'pointermove',{clientX:x+2000,clientY:y});app.dispatch(app.stage,'pointerup');await app.settle();
 const edge=app.run('environment.width')/2-9;
 assert.ok(app.run('boxX()')<=edge,'it cannot leave the desktop');
});

test('a click on the Sync Box opens its card, and another click closes it',async()=>{
 const app=await harness({rooms:twoRooms(),syncBox:READY_BOX});await app.advance(100);
 const body=()=>app.stage.querySelector('[data-select="box"] .box-body');
 await app.click(body());
 assert.ok(!app.$('#box-card').hidden,'the Sync Box card opens');
 assert.match(app.$('#box-card').textContent,/192\.0\.2\.20/);
 await app.click(body());
 assert.ok(app.$('#box-card').hidden,'a second click closes it');
});

test('the front light of the Sync Box follows Sync',async()=>{
 let state=READY_BOX();
 const app=await harness({rooms:twoRooms(),syncBox:url=>url==='/api/sync-box'?state:state});await app.advance(100);
 state={...state,syncing:true};await app.advance(10000);
 assert.equal(app.stage.querySelector('[data-select="box"]').dataset.led,'sync');
 state={state:'offline'};await app.advance(10000);
 assert.equal(app.stage.querySelector('[data-select="box"]').dataset.led,'off');
});

test('Found lists the lamps that can be placed and leaves unsupported devices out',async()=>{
 const id=n=>'device-'+String(n).repeat(32);
 const devices=[discovered({id:id(1),name:'Plug',supported:false,shape:null,zones:null}),discovered({id:id(2),name:'Strip'})];
 const app=await harness({discovery:{connected:true,devices,providers:{}}});
 await app.click(app.$('#list-toggle'));
 const rows=[...app.$('#lamp-panel').querySelectorAll('.lp-row.found')];
 assert.equal(rows.length,1);
 assert.ok(rows[0].querySelector('[data-place]'),'the supported lamp is listed');
});

test('hovering a furniture or Sync Box row frames it in the room; leaving the panel clears it; a click selects the box',async()=>{
 const app=await harness({syncBox:fakeBox(BOX).api});await app.advance(100);
 await app.click(app.$('#list-toggle'));await app.advance(0);
 const panel=app.$('#lamp-panel'),stage=app.stage;
 // The mini DOM lays nothing out: give each drawn shape a screen box, and the hit areas
 // and selection lines a larger one that the frame must leave out.
 const SHAPE={left:100,top:200,right:180,bottom:240,width:80,height:40},WIDE={left:0,top:0,right:900,bottom:900,width:900,height:900};
 const layOut=id=>{const g=stage.querySelector('[data-select="'+id+'"]');assert.ok(g,id+' is drawn');
  for(const n of g.querySelectorAll('rect,path,ellipse,circle,line,polygon,polyline'))n.getBoundingClientRect=()=>n.getAttribute('fill')==='transparent'||n.closest('.furniture-select')?WIDE:SHAPE;return g};
 const mark=()=>stage.querySelector('#list-mark');
 const frame=()=>['x','y','width','height'].map(k=>+mark().getAttribute(k));
 for(const id of ['desk','box']){
  const group=layOut(id),row=panel.querySelector('[data-list-lamp="'+id+'"]');assert.ok(row,id+' row');
  app.dispatch(row.querySelector('.lp-name')||row,'mouseover');await app.settle();
  assert.ok(group.classList.contains('list-hover'),id+' is marked');
  assert.ok(mark(),id+' gets the frame');assert.equal(stage.querySelectorAll('#list-mark').length,1,'one frame at a time');
  assert.ok(mark().classList.contains('outline')&&mark().classList.contains('list-mark'));
  assert.equal(mark().getAttribute('pointer-events'),'none');
  assert.deepEqual(frame(),[90,190,100,60],'round what is drawn, 10 px out, without the hit area');
 }
 assert.ok(!stage.querySelector('[data-select="desk"]').classList.contains('list-hover'),'the next row takes the mark over');
 const lampRow=panel.querySelector('[data-list-lamp="govee-left"]');
 app.dispatch(lampRow,'mouseover');await app.settle();
 assert.equal(mark(),null,'a lamp row marks the lamp without a frame');assert.ok(app.lamp('govee-left').classList.contains('list-hover'));
 layOut('box');app.dispatch(panel.querySelector('[data-list-lamp="box"]'),'mouseover');await app.settle();assert.ok(mark());
 app.dispatch(panel,'mouseleave');await app.settle();
 assert.equal(mark(),null,'leaving the panel removes the frame');
 assert.equal(stage.querySelectorAll('.list-hover').length,0);
 // The Sync Box row is a button that selects the box.
 const boxRow=panel.querySelector('[data-list-lamp="box"]');
 assert.equal(boxRow.getAttribute('role'),'button');assert.equal(boxRow.getAttribute('tabindex'),'0');assert.ok(!boxRow.classList.contains('active'));
 await app.click(boxRow.querySelector('.lp-name'));
 assert.equal(app.run('selected'),'box');
 assert.ok(panel.querySelector('[data-list-lamp="box"]').classList.contains('active'),'the selected box row is marked');
 assert.equal(app.requests.box.filter(r=>r.url!=='/api/sync-box').length,0,'selecting the box asks nothing of it');
});

test('the Objects panel lists lamps and furniture; the desk and display are removed with a confirmation and come back',async()=>{
 const app=await harness({rooms:twoRooms(),storage:new Map([['light-studio-room-v1',BEDROOM]])});await app.advance(100);
 assert.equal(app.$('.list-word').textContent,'Objects');
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 assert.equal(panel.querySelector('h2').textContent,'Objects');
 assert.ok(panel.querySelector('[data-list-lamp="desk"]')&&panel.querySelector('[data-list-lamp="monitor"]'),'the desk and the display are listed');
 // The trash asks first; Remove takes the desk away and the display hangs where it was.
 await app.click(panel.querySelector('[data-remove="desk"]'));
 assert.ok(panel.querySelector('[data-remove-ok="desk"]'),'removal is confirmed in place');
 const before=app.posts.length;
 await app.click(panel.querySelector('[data-remove-ok="desk"]'));await app.advance(300);
 assert.equal(app.stage.querySelector('.desk-group'),null);
 const body=app.posts.at(-1).body;
 assert.ok(app.posts.length>before);
 assert.deepEqual(body.furniture,[]);assert.equal(body.screen.on,null);
 // The display goes too: a room of lamps only.
 await app.click(panel.querySelector('[data-remove="monitor"]'));await app.click(panel.querySelector('[data-remove-ok="monitor"]'));await app.advance(300);
 assert.equal(app.stage.querySelector('.monitor-group'),null);
 assert.equal('screen' in app.posts.at(-1).body,false);
 assert.equal(app.stage.querySelector('#sync-visibility'),null,'no desk under a display: no automatic fade zone');
 assert.ok(panel.querySelector('[data-furniture-add="desk"]')&&panel.querySelector('[data-furniture-add="monitor"]'));
 // Undo brings the display back; adding the desk puts the display on it again.
 await app.click(app.$('#undo'));await app.advance(300);
 assert.ok(app.stage.querySelector('.monitor-group'));
 await app.click(app.$('#lamp-panel').querySelector('[data-furniture-add="desk"]'));await app.advance(300);
 const back=app.posts.at(-1).body;
 assert.equal(back.furniture.length,1);assert.equal(back.screen.on,back.furniture[0].id);
 assert.ok(back.screen.positionCm.height>back.furniture[0].height,'the display stands above the tabletop');
});

test('the Delete key removes a selected desk; the display of the Sync Box room stays and hangs without a stand',async()=>{
 const app=await harness({rooms:twoRooms(),syncBox:READY_BOX});await app.advance(100);
 app.run('select("monitor")');
 await app.press(app.document.body,'Delete');
 assert.equal(app.$('#toast').textContent,'The Sync Box needs a display in its room');
 assert.equal(app.$('#lamp-panel').querySelector('[data-remove-ok="monitor"]'),null);
 app.run('select("desk")');
 await app.press(app.document.body,'Delete');
 const panel=app.$('#lamp-panel');
 assert.ok(panel.querySelector('[data-remove-ok="desk"]'));
 await app.click(panel.querySelector('[data-remove-ok="desk"]'));await app.advance(300);
 assert.deepEqual(app.posts.at(-1).body.furniture,[]);
 // The display hangs without its desktop stand; the Sync Box lies on the floor under it.
 assert.doesNotMatch(app.run('displaySvg(wallGeometry())'),/l-31 7h62Z/);
 assert.match(app.run('(environment.desk=true,displaySvg(wallGeometry()))'),/l-31 7h62Z/,'on a desk it has its stand');app.run('environment.desk=false');
 const y=+app.stage.querySelector('.box-group .box-body').getAttribute('y');
 assert.ok(y>720,'on the floor');
});

test('a nightstand is added beside the desk, resized and moved like the desk, and carries its table lamp',async()=>{
 const app=await harness({rooms:twoRooms({sync:null})});await app.advance(100);
 await app.click(app.$('#list-toggle'));
 await app.click(app.$('#lamp-panel').querySelector('[data-furniture-add="cabinet"]'));await app.advance(300);
 const piece=app.posts.at(-1).body.furniture.find(p=>p.kind==='cabinet');
 assert.match(piece.id,/^piece-[0-9a-f]{8}$/);
 assert.deepEqual([piece.width,piece.height],[45,55]);
 const deskRight=json(app,'(environment.deskX??0)+environment.width/2');
 assert.ok(piece.x-100-22.5>=deskRight,'it stands right of the desk, not inside it');
 assert.equal(json(app,'selected'),piece.id);
 assert.match(app.$('#lamp-panel').textContent,/Nightstand\s*45 × 55 cm/);
 // A table lamp put on it stands on its top and follows its height, place and removal.
 app.run('lamps.push({id:"govee-test-table",name:"Table",model:"H6022",shape:"table",form:"table",zones:1,x:'+(piece.x-100)+',h:55,d:0,scale:80,sceneScale:80,vertical:false,enabled:true,syncRole:"sync",unbound:true});render()');
 const lampH=()=>json(app,'lamps.find(l=>l.id==="govee-test-table").h');
 assert.equal(lampH(),55);
 app.run('drag={handle:"cab-h",before:snapshot(),moved:false};dragHandle("cab-h",{x:0,y:camera.at(0,80,pieceFront(cabinetOf(selected))).y});drag=null;render()');
 assert.equal(json(app,'cabinetOf(selected).height'),80);assert.equal(lampH(),80);
 app.run('drag={handle:"cab-w",before:snapshot(),moved:false};dragHandle("cab-w",{x:camera.at(cabinetOf(selected).x+60,0,pieceFront(cabinetOf(selected))).x,y:0});drag=null;render()');
 assert.equal(json(app,'cabinetOf(selected).width'),120);
 app.run('changeField("width",13)');assert.equal(json(app,'cabinetOf(selected).width'),20,'at least 20 cm');
 app.run('changeField("height",400)');assert.equal(json(app,'cabinetOf(selected).height'),150,'at most 150 cm');
 app.run('changeField("width",45);changeField("height",55)');
 const x0=json(app,'cabinetOf(selected).x');
 app.run('changeField("x",'+(x0+30)+')');
 assert.equal(json(app,'lamps.find(l=>l.id==="govee-test-table").x'),x0+30,'the lamp moves with it');assert.equal(lampH(),55);
 await app.press(app.document.body,'Delete');
 const panel=app.$('#lamp-panel');
 assert.ok(panel.querySelector('[data-remove-ok="'+piece.id+'"]'),'removal asks first');
 await app.click(panel.querySelector('[data-remove-ok="'+piece.id+'"]'));await app.advance(300);
 assert.equal(app.posts.at(-1).body.furniture.filter(p=>p.kind==='cabinet').length,0);
 assert.equal(lampH(),0,'the lamp is on the floor');
 app.run('undo()');
 assert.equal(json(app,'environment.cabinets.length'),1);assert.equal(lampH(),55);
 // The room card draws the nightstand.
 assert.match(app.run('roomThumb(pack())'),/class="rc-cabinet"/);
 // A dragged lamp keeps its height on the top under it, and stands on the floor once off it.
 const top=d=>json(app,'camera.at('+(x0+30)+',55,'+d+')'),move=d=>app.dispatch(app.stage,'pointermove',{clientX:top(d).x,clientY:top(d).y});
 app.dispatch(app.lamp('govee-test-table').querySelector('.hit'),'pointerdown',{clientX:top(0).x,clientY:top(0).y});
 move(25);assert.equal(lampH(),55);
 move(60);assert.equal(lampH(),0,'past the front of the nightstand');
 app.dispatch(app.stage,'pointerup');await app.settle();
});

test('a nightstand draws its drawer, handle and top edge at its own height, and its list frame stays round it',async()=>{
 const app=await harness({rooms:twoRooms({sync:null})});await app.advance(100);
 app.run('environment.cabinets=[{id:"piece-0000aaaa",kind:"cabinet",x:0,width:20,height:20}];render()');
 const svg=app.run('cabinetSvg(environment.cabinets[0])');
 assert.doesNotMatch(svg,/NaN/,'every number is a number');
 // The top of a 20 cm nightstand is at 740-20*3.3=674 in the front view.
 const ys=[...svg.matchAll(/ y="([^"]+)"/g)].map(m=>Number(m[1]));
 assert.ok(ys.every(y=>y>=674&&y<=740),'the drawer and handle are inside the nightstand: '+ys);
 assert.match(svg,/d="M470 675H530"/,'the top edge highlight');
 assert.match(svg,/class="furniture-select"[^>]*d="M467 668H533"/,'the selection line over the top');
});

test('a table lamp steps between tops by keys, drops below when its piece goes, and survives a resize within one drag',async()=>{
 const app=await harness({rooms:twoRooms({sync:null})});await app.advance(100);
 // A nightstand under the desk, the lamp on the nightstand.
 app.run('environment.cabinets=[{id:"piece-0000aaaa",kind:"cabinet",x:0,width:45,height:55}];lamps.push({id:"govee-test-table",name:"Table",model:"H6022",shape:"table",form:"table",zones:1,x:15,h:55,scale:80,sceneScale:80,vertical:false,enabled:true,syncRole:"sync",unbound:true});render()');
 const lampH=()=>json(app,'lamps.find(l=>l.id==="govee-test-table").h');
 const desk=json(app,'environment.height');
 const key=async k=>{await app.press(app.stage.querySelector('[data-lamp="govee-test-table"]'),k)};
 await key('ArrowUp');assert.equal(lampH(),desk,'up to the desktop');
 await key('ArrowUp');assert.equal(lampH(),desk,'nothing higher');
 await key('ArrowDown');assert.equal(lampH(),55,'down to the nightstand');
 await key('ArrowDown');assert.equal(lampH(),0,'down to the floor');
 await key('ArrowUp');assert.equal(lampH(),55);
 // Narrowed away and widened back within one drag, the lamp stays on the nightstand.
 app.run('select("piece-0000aaaa");drag={handle:"cab-w",before:snapshot(),moved:false}');
 app.run('dragHandle("cab-w",{x:500+10*3.3,y:0})');assert.equal(lampH(),0,'off the narrowed top');
 app.run('dragHandle("cab-w",{x:500+22.5*3.3,y:0});drag=null;render()');assert.equal(lampH(),55,'back on it');
 // Removed from under the desk, the nightstand leaves the lamp on the floor, not the desk.
 app.run('removeCabinet("piece-0000aaaa")');assert.equal(lampH(),0);
 // A free stretch far from the desk is still found.
 app.run('environment.deskX=280;environment.width=240;environment.cabinets=[{id:"piece-0000bbbb",kind:"cabinet",x:0,width:300,height:50}]');
 assert.equal(json(app,'freeCabinetX(45)'),-180);
 // A saved top off the 5 cm grid is reached exactly by ArrowUp.
 app.run('environment.deskX=0;environment.cabinets=[{id:"piece-0000cccc",kind:"cabinet",x:0,width:45,height:52}];environment.desk=false;const l=lamps.find(l=>l.id==="govee-test-table");l.x=15;l.h=0;render()');
 await key('ArrowUp');assert.equal(lampH(),52);
 await key('ArrowUp');assert.equal(lampH(),52);
});

test('a room holds at most twelve pieces and a nightstand needs free floor',async()=>{
 const app=await harness({rooms:twoRooms({sync:null})});await app.advance(100);
 app.run('removeFurniture("desk");environment.cabinets=[-155,155].map((x,i)=>({id:"piece-0000000"+i,kind:"cabinet",x,width:300,height:50}));render()');
 app.run('addFurniture("cabinet")');
 assert.equal(app.$('#toast').textContent,'No free floor for a nightstand');
 assert.equal(json(app,'environment.cabinets.length'),2);
 app.run('environment.cabinets=Array.from({length:12},(_,i)=>({id:"piece-000000"+(10+i),kind:"cabinet",x:-275+i*50,width:20,height:50}));render()');
 await app.click(app.$('#list-toggle'));
 const panel=app.$('#lamp-panel');
 assert.equal(panel.querySelector('[data-furniture-add="desk"]'),null);assert.equal(panel.querySelector('[data-furniture-add="cabinet"]'),null);
 app.run('addFurniture("desk")');assert.equal(json(app,'environment.desk'),false);
});

test('furniture has a settings card like a lamp, with Remove from layout',async()=>{
 const app=await harness({rooms:twoRooms(),syncBox:READY_BOX});await app.advance(100);
 const open=async id=>{app.run('select('+JSON.stringify(id)+')');app.dispatch(app.stage.querySelector('[data-chip-action="more"]'),'pointerdown');await app.settle()};
 // The display of the Sync Box room stays.
 await open('monitor');
 const menu=app.$('#object-menu');
 assert.ok(!menu.hidden);assert.equal(menu.querySelector('.card-name').value,'Display');
 await app.click(menu.querySelector('[data-menu="remove"]'));
 assert.equal(app.$('#toast').textContent,'The Sync Box needs a display in its room');
 assert.equal(menu.querySelector('.confirm'),null);
 app.run('closeObjectMenu()');
 await open('desk');
 assert.equal(menu.querySelector('.card-name').value,'Desk');
 assert.match(menu.querySelector('.card-sub').textContent,/^\d+ × \d+ cm$/);
 await app.click(menu.querySelector('[data-menu="remove"]'));
 assert.match(menu.querySelector('.confirm').textContent,/Remove the desk\?/);
 await app.click(menu.querySelector('[data-menu="remove-ok"]'));await app.advance(300);
 assert.deepEqual(app.posts.at(-1).body.furniture,[]);
 // A nightstand's card shows its size.
 app.run('addFurniture("cabinet")');
 await open(json(app,'selected'));
 assert.equal(menu.querySelector('.card-name').value,'Nightstand');
 assert.equal(menu.querySelector('.card-sub').textContent,'45 × 55 cm');
});

test('without a display the Monitor Strip draws as a bar where it was, and wraps the display again when one is added',async()=>{
 const app=await harness({rooms:twoRooms({sync:null})});await app.advance(100);
 const before=json(app,'(l=>[l.form,l.x,l.h])(lamps.find(l=>l.id==="hue-monitor"))');
 assert.equal(before[0],'strip');
 app.run('removeFurniture("monitor")');await app.advance(300);
 assert.deepEqual(json(app,'(l=>[l.form,l.x,l.h])(lamps.find(l=>l.id==="hue-monitor"))'),['bar',before[1],before[2]]);
 const row=app.posts.at(-1).body.devices.find(d=>d.id==='hue-monitor');
 assert.deepEqual(row.positionCm,{x:before[1]+100,height:before[2],depth:15});
 // The strip, moved meanwhile, keeps its own place; the new display hangs at 110 cm on the axis.
 app.run('(l=>{l.x=60;l.h=70})(lamps.find(l=>l.id==="hue-monitor"));render()');
 app.run('addFurniture("monitor")');await app.advance(300);
 assert.equal(json(app,'lamps.find(l=>l.id==="hue-monitor").form'),'strip');
 const added=app.posts.at(-1).body;
 assert.deepEqual(added.screen.positionCm.x,100);
 assert.ok(added.screen.positionCm.height>85,'on the desk');
});

test('a room without a display is not offered the Sync Box',async()=>{
 const app=await harness({rooms:twoRooms({sync:null}),syncBox:READY_BOX,storage:new Map([['light-studio-room-v1',BEDROOM]])});await app.advance(100);
 await app.click(app.$('#list-toggle'));
 assert.ok(app.$('#lamp-panel').querySelector('[data-box-room="ask"]'),'with a display it can be added here');
 app.run('removeFurniture("monitor")');
 const panel=app.$('#lamp-panel');
 assert.equal(panel.querySelector('[data-box-room="ask"]'),null);
 assert.match(panel.textContent,/Add a display to sync here/);
});

test('an undragged Sync Box follows the monitor strip when the monitor moves',async()=>{
 const app=await harness({rooms:twoRooms(),syncBox:READY_BOX});await app.advance(100);
 const before=app.run('boxX()');
 app.run("strip().x-=20");
 assert.equal(app.run('boxX()'),before-20,'it stays beside the stand');
});

// ------------------------------------------------------------- apple home --
// Apple Home is a connection of our bridge: its section is in the Bridge card, not in Objects.
const QR=['1111111','1000001','1011101','1011101','1011101','1000001','1111111'];
const notAdded={state:'not-added',setupCode:'031-45-154',qr:QR};
async function appleHomePanel(state,more={}){
 let current=typeof state==='function'?state:()=>state;
 const app=await harness({bridge:fakeBridge().api,appleHome:(url,body,type)=>more.post&&url!=='/api/homekit'?more.post(url,body,type):current(),...more.options});
 await app.click(app.$('#bridge-toggle'));
 return {app,panel:app.$('#bridge-card'),set:next=>{current=typeof next==='function'?next:()=>next}};
}

test('Apple Home shows the setup code in the Bridge card until the lamps are added',async()=>{
 const {app,panel,set}=await appleHomePanel(notAdded);
 assert.match(panel.textContent,/Apple HomeShow code/);
 assert.equal(panel.querySelector('svg.ah-qr'),null,'the code stays closed until it is asked for');
 await app.click(panel.querySelector('[data-ah="code"]'));
 assert.match(panel.textContent,/Scan it in the Home app/);
 assert.equal(panel.querySelector('.ah-code').textContent,'031-45-154');
 const qr=panel.querySelector('svg.ah-qr');
 assert.ok(qr,'a QR code');
 assert.equal(qr.getAttribute('viewBox'),'0 0 15 15','the modules plus a quiet zone of 4');
 assert.equal(qr.querySelectorAll('path').length,1,'drawn as one path');
 assert.equal(qr.getAttribute('aria-label'),'Apple Home setup code 031-45-154');
 assert.doesNotMatch(panel.textContent,/Get code|Revoke|Homebridge/);
 // Scanned in the Home app: the panel follows the bridge.
 set({state:'added'});
 await app.advance(5000);
 assert.match(panel.textContent,/Apple HomeAdded/);
 assert.doesNotMatch(panel.textContent,/Govee lamps|Rooms, scenes/,'Added is only a status');
 assert.equal(panel.querySelector('svg.ah-qr'),null);
});

test('the Objects panel no longer shows Apple Home',async()=>{
 for(const state of [notAdded,{state:'added'},{state:'external'},{state:'off'}]){
  const app=await harness({bridge:fakeBridge().api,appleHome:()=>state});
  await app.click(app.$('#list-toggle'));
  const objects=app.$('#lamp-panel');
  assert.doesNotMatch(objects.textContent,/Apple Home|Add the Govee lamps|Home app/,state.state);
  assert.equal(objects.querySelector('[data-ah],svg.ah-qr,.ah-row'),null,state.state);
  assert.match(objects.textContent,/Lamps/);assert.ok(objects.querySelector('.lp-section'));
 }
});

test('the Bridge card is a list of connections: a row for the link button and one for Apple Home',async()=>{
 const expected=[[notAdded,'Show code'],[{state:'added'},'Added'],[{state:'external'},'Through Homebridge'],[{state:'waiting'},'Moving'],[{state:'off'},'Off'],[{state:'not-running',reason:'x'},'Not running']];
 for(const [state,label] of expected){
  const {panel}=await appleHomePanel(state);
  const rows=panel.querySelectorAll('.bridge-row').map(n=>n.textContent.replace(/\s+/g,' ').trim());
  assert.deepEqual(rows,['Hue app, Sync BoxLink button','Apple Home'+label],label);
  assert.equal(panel.querySelector('.lp-section,.bridge-copy'),null,'no section labels or sentences');
  assert.ok(panel.querySelector('.bridge-row [data-bridge="press"]'),'the link button is on the right of its row');
 }
 const {panel}=await appleHomePanel({state:'added'});
 assert.equal(panel.querySelectorAll('.bridge-row').length,2);
 assert.doesNotMatch(panel.textContent,/Govee lamps|Rooms, scenes|Press it when/);
});

test('the Bridge button shows a dot when Apple Home needs setup, and the card does not open by itself',async()=>{
 const dot=app=>!app.$('#bridge-toggle .bridge-attn').hidden;
 const needs=[notAdded,{state:'external'},{state:'waiting'},{state:'not-running',reason:'x'}];
 for(const state of needs){
  const app=await harness({bridge:fakeBridge().api,appleHome:()=>state});
  assert.equal(dot(app),true,state.state);
  assert.equal(app.$('#bridge-card').hidden,true,'the card stays closed');
  assert.equal(app.$('#bridge-toggle').dataset.attention,'apple-home');
  assert.match(app.$('#bridge-toggle .bridge-attn').textContent,/Apple Home needs setup/,'an accessible label');
  app.run('annotateTooltips()');
  assert.match(app.$('#bridge-toggle').dataset.tooltip,/Apple Home needs setup/);
 }
 for(const state of [{state:'added'},{state:'off'}]){
  const app=await harness({bridge:fakeBridge().api,appleHome:()=>state});
  assert.equal(dot(app),false,state.state);assert.equal(app.$('#bridge-toggle').dataset.attention,undefined);
 }
 // No Apple Home on this install: no dot.
 assert.equal(dot(await harness({bridge:fakeBridge().api})),false);
 // The dot goes when the lamps are added in the Home app while the card is open.
 let state=notAdded;
 const app=await harness({bridge:fakeBridge().api,appleHome:()=>state});
 await app.click(app.$('#bridge-toggle'));assert.equal(dot(app),true);
 state={state:'added'};await app.advance(5000);
 assert.equal(dot(app),false);assert.match(app.$('#bridge-card').textContent,/Apple HomeAdded/);
});

test('the Apple Home dot goes when the lamps are added while the card is closed',async()=>{
 let state=notAdded,reads=0;
 const app=await harness({bridge:fakeBridge().api,appleHome:()=>{reads++;return state}});
 assert.equal(app.$('#bridge-toggle .bridge-attn').hidden,false);
 state={state:'added'};await app.advance(30000);
 assert.equal(app.$('#bridge-toggle .bridge-attn').hidden,true);
 assert.equal(app.$('#bridge-card').hidden,true,'the card stays closed');
 const after=reads;await app.advance(120000);
 assert.equal(reads,after,'nothing to follow once the lamps are added');
});

test('a failed Apple Home read keeps the dot and reads again',async()=>{
 let state=notAdded,down=false;
 const app=await harness({bridge:fakeBridge().api,appleHome:()=>down?{status:503,body:{}}:state});
 const dot=()=>!app.$('#bridge-toggle .bridge-attn').hidden;
 down=true;await app.advance(30000);
 assert.equal(dot(),true,'a passing failure is not an answer');
 down=false;state={state:'added'};await app.advance(30000);
 assert.equal(dot(),false,'the next read clears it');
});

test('the Apple Home actions keep the focus in the Bridge card when it repaints',async()=>{
 const {app,panel}=await appleHomePanel({state:'external'},{post:()=>({status:409,body:{error:'paired'}})});
 const before=panel.innerHTML;
 await app.click(panel.querySelector('[data-ah="new"]'));
 assert.notEqual(panel.innerHTML,before,'the answer repainted the card');
 assert.match(panel.querySelector('[role="alert"]').textContent,/Apple Home already uses the built-in bridge\./);
 panel.querySelector('[data-ah="new"]').focus();
 await app.click(panel.querySelector('[data-ah="new"]'));
 assert.equal(app.document.activeElement.dataset.ah,'new');
});

test('Apple Home says when the bridge does not run or HomeKit power is off',async()=>{
 const {app,panel,set}=await appleHomePanel({state:'not-running',reason:'See the container log.'});
 assert.match(panel.textContent,/Apple HomeNot running/);
 assert.match(panel.textContent,/See the container log\./);
 set({state:'off'});
 await app.click(app.$('#bridge-toggle'));await app.click(app.$('#bridge-toggle'));
 assert.match(panel.textContent,/Apple HomeOff/);
 assert.match(panel.textContent,/HomeKit power is off in core\.json/);
});

test('a plugin install moves to the built-in bridge with a Homebridge backup',async()=>{
 const posts=[];let state={state:'external'};
 const {app,panel}=await appleHomePanel(()=>state,{post:(url,body,type)=>{posts.push({url,body,type});state={state:'waiting'};return state}});
 assert.match(panel.textContent,/Apple HomeThrough Homebridge/);
 assert.match(panel.textContent,/Homebridge, Settings, Backup: download a backup and choose it here/);
 app.run('annotateTooltips()');
 assert.equal(panel.querySelector('[data-ah="new"]').dataset.tooltip,'Apple Home gets the lamps again, without their rooms and scenes');
 // One picker outside the panel: the panel repaints while the owner chooses the file.
 const input=app.$('input[type="file"]#ah-file');
 assert.ok(input,'a backup picker');
 assert.equal(panel.querySelector('input[type="file"]'),null);
 assert.match(input.getAttribute('accept'),/\.tar\.gz/);
 assert.ok(panel.querySelector('[data-ah="move"]'),'Move from Homebridge');
 assert.match(panel.querySelector('[data-ah="move"]').textContent,/Move from Homebridge/);
 const file={name:'homebridge-backup.tar.gz',size:155328};
 app.run('paintBridge()');
 input.files=[file];app.dispatch(input,'change');await app.settle();
 assert.equal(posts.length,1);
 assert.deepEqual([posts[0].url,posts[0].body,posts[0].type],['/api/homekit/move',file,'application/gzip']);
 assert.match(panel.textContent,/Remove the plugin from Homebridge to finish the move/);
 assert.equal(panel.querySelector('[data-ah="move"]'),null);
});

test('a refused backup says why and offers adding the lamps as new',async()=>{
 const posts=[];let state={state:'external'};
 const {app,panel}=await appleHomePanel(()=>state,{post:(url,body)=>{
  posts.push(url);
  if(url==='/api/homekit/move')return {status:409,body:{error:'no-identity'}};
  assert.deepEqual(body,{});state={state:'waiting'};return state}});
 const input=app.$('#ah-file');
 input.files=[{name:'x.tar.gz',size:10}];app.dispatch(input,'change');await app.settle();
 assert.match(panel.querySelector('[role="alert"]').textContent,/This backup lacks the bridge keys\. Add the lamps as new instead\./);
 await app.click(panel.querySelector('[data-ah="new"]'));
 assert.deepEqual(posts,['/api/homekit/move','/api/homekit/new']);
 assert.match(panel.textContent,/Remove the plugin from Homebridge to finish the move/);
});

test('every import refusal has its own text',async()=>{
 const texts={'not-a-backup':'This file is not a Homebridge backup.','no-plugin':'This backup has no Lights Can Communicate bridge.','paired':'Apple Home already uses the built-in bridge.','too-large':'This file is too large for a Homebridge backup.'};
 for(const [code,text] of Object.entries(texts)){
  const {app,panel}=await appleHomePanel({state:'external'},{post:()=>({status:409,body:{error:code}})});
  const input=app.$('#ah-file');
  input.files=[{name:'x.tar.gz',size:10}];app.dispatch(input,'change');await app.settle();
  assert.equal(panel.querySelector('[role="alert"]').textContent,text,code);
 }
});

test('removing a connected Govee lamp warns that it leaves Apple Home',async()=>{
 const id=discovered().id;
 let status={state:'not-added',...notAdded};
 const app=await harness({layout:withThird(),live:()=>liveOk({lights:[enrolledRow(id)]}),lights:()=>assert.fail('nothing is removed'),
  appleHome:()=>status});
 await app.advance(1500);
 // The lamps were added after the last status Light Studio fetched: the warning asks again.
 status={state:'added'};
 const menu=await openLampMenu(app,id);
 await app.click(menu.querySelector('[data-menu="remove"]'));await app.settle();
 assert.match(menu.querySelector('.confirm').textContent,/Remove Third <lamp>\?It also leaves Apple Home with its rooms and scenes/);
 status={state:'external'};
 await app.click(menu.querySelector('[data-menu="remove-cancel"]'));
 await app.click(menu.querySelector('[data-menu="remove"]'));await app.settle();
 assert.match(menu.querySelector('.confirm').textContent,/leaves Apple Home/,'through Homebridge too');
 status={state:'not-added',...notAdded};
 await app.click(menu.querySelector('[data-menu="remove-cancel"]'));
 await app.click(menu.querySelector('[data-menu="remove"]'));await app.settle();
 assert.doesNotMatch(menu.querySelector('.confirm').textContent,/Apple Home/);
 await app.click(menu.querySelector('[data-menu="remove-cancel"]'));
 // The Lamps panel asks with the same warning.
 status={state:'added'};
 await app.click(app.$('#list-toggle'));await app.settle();
 const panel=app.$('#lamp-panel');
 await app.click(panel.querySelector('[data-remove="'+id+'"]'));await app.settle();
 assert.match(panel.querySelector('.lp-row.confirm').textContent,/Remove Third <lamp>\?It also leaves Apple Home/);
});

test('a Hue bridge stopped by a changed runtime is the corner status, with or without a box',async()=>{
 const live={version:1,connected:false,mode:'hue-runtime',sync:{state:'hue-runtime',reason:'Light._setV1State'},lamps:{},lights:[]};
 for(const syncBox of [undefined,fakeBox(BOX).api]){
  const app=await harness(syncBox?{live,syncBox}:{live});
  await app.settle();
  assert.equal(app.$('#sync-status span').textContent,"Hue bridge can't start");
  assert.equal(app.$('#sync-status').dataset.level,'bad');
  assert.equal(app.$('#sync-status').hidden,false);
  assert.equal(app.run('cornerStatus().detail'),'The Hue runtime changed (Light._setV1State)');
 }
});

test('a Hue bridge stopped by an unreadable pairing removal record names the file',async()=>{
 const live={version:1,connected:false,mode:'hue-runtime',sync:{state:'hue-runtime',reason:'revocation record'},lamps:{},lights:[]};
 const app=await harness({live});
 await app.settle();
 assert.equal(app.$('#sync-status span').textContent,"Hue bridge can't start");
 assert.equal(app.run('cornerStatus().detail'),"The pairing removal record can't be read (state/hue-revoked.json)");
});

// --------------------------------------------------------------- depth view --
// A version 9 layout with every light, the screen and the furniture at the front wall:
// drawn exactly as the flat wall of earlier versions.
function flat(layout=saved()){
 const result=canonical(layout);
 for(const row of result.devices)row.positionCm.depth=0;
 if(result.screen)result.screen.positionCm.depth=0;
 for(const piece of result.furniture)piece.depth=0;
 return result;
}
const docIndex=(app,node)=>[app.stage,...app.stage.descendants()].indexOf(node);

test('the camera keeps the wall mapping at depth 0',async()=>{
 const app=await harness();
 assert.deepEqual(json(app,'camera.at(40,85,0)'),{x:632,y:459.5,k:1});
 for(const [x,h] of [[-300,0],[300,300],[-35,40],[0,110],[115,62]])
  assert.deepEqual(json(app,'camera.at('+x+','+h+',0)'),{x:500+x*3.3,y:740-h*3.3,k:1},'the old wall numbers at '+x+','+h);
 assert.ok(app.run('CAMERA_DISTANCE_CM')>300,'the camera stands in front of the deepest place');
});

test('a light farther from the wall is drawn lower and larger',async()=>{
 const app=await harness();
 const wall=json(app,'camera.at(40,0,0)'),deep=json(app,'camera.at(40,0,100)');
 assert.ok(deep.k>1,'larger');
 assert.ok(deep.y>wall.y,'lower');
 assert.ok(Math.abs(deep.x-500)>Math.abs(wall.x-500),'farther from the axis');
 const layout=flat();layout.devices[0].positionCm.depth=100;
 const room=await harness({layout});
 const lamp=json(room,'(({x,h,d})=>({x,h,d}))(lamps.find(l=>l.id==="govee-left"))'),k=room.run('camera.at(0,0,100).k');
 const t=room.lamp('govee-left').getAttribute('transform'),m=/translate\(([-\d.]+) ([-\d.]+)\) scale\(([\d.]+)\)/.exec(t);
 assert.ok(m,'a light at depth is scaled: '+t);
 assert.ok(Math.abs(+m[3]-k)<1e-3);
 const base=json(room,'camera.at('+lamp.x+','+lamp.h+','+lamp.d+')');
 assert.ok(Math.abs(+m[1]-base.x)<1e-3);
 assert.ok(Math.abs(+m[2]-(base.y-224*k))<1e-3,'the floor lamp stands on the floor at its depth');
 assert.equal(room.lamp('govee-right').getAttribute('transform'),'translate('+(500+80*3.3)+' '+(740-224)+')','a light at the wall keeps its numbers');
});

test('camera.floor inverts camera.at on the floor',async()=>{
 const app=await harness();
 for(const [x,d] of [[0,0],[-300,0],[300,300],[-120,45],[75,130],[200,295]]){
  const back=json(app,'(p=>camera.floor(p.x,p.y))(camera.at('+x+',0,'+d+'))');
  assert.ok(Math.abs(back.x-x)<.01&&Math.abs(back.d-d)<.01,'floor '+x+','+d+' came back as '+JSON.stringify(back));
 }
 for(const [x,h,d] of [[40,85,20],[-200,150,250],[10,40,0]]){
  const back=json(app,'(p=>camera.plane(p.x,p.y,'+h+'))(camera.at('+x+','+h+','+d+'))');
  assert.ok(Math.abs(back.x-x)<.01&&Math.abs(back.d-d)<.01,'plane '+h+': '+JSON.stringify(back));
 }
});

test('objects are drawn far first',async()=>{
 const layout=canonical(saved());layout.devices[1].positionCm.depth=120;
 const app=await harness({layout});
 const desk=docIndex(app,app.$('.desk-group')),display=docIndex(app,app.$('.monitor-group')),far=docIndex(app,app.lamp('govee-right'));
 assert.ok(desk>0&&display>desk,'the display stands on the desk');
 assert.ok(far>desk&&far>display,'a floor lamp at depth 120 is drawn after the desk and the display');
 assert.ok(docIndex(app,app.lamp('play-left'))<far,'a Play at depth 20 is drawn before it');
 assert.ok(docIndex(app,app.$('#room-floor'))<desk,'the floor is under every object');
 assert.ok(docIndex(app,app.$('#wash-layer'))<docIndex(app,app.$('#room-floor')),'wall light is on the wall, behind the floor');
 assert.ok(docIndex(app,app.$('#floor-light'))>docIndex(app,app.$('#room-floor'))&&docIndex(app,app.$('#floor-light'))<desk,'floor light lies on the floor');
});

test('only the selected light draws a floor ring and a drop line',async()=>{
 const app=await harness();app.run('select("monitor")');
 const lights=json(app,'activeLamps().filter(l=>l.form!=="strip").map(({id,x,h,d})=>({id,x,h,d}))');
 assert.ok(lights.some(l=>l.h>0),'some light is above the floor');
 const overlay=app.$('#light-marks');
 assert.ok(overlay,'one overlay for the marks');
 assert.equal(overlay.childNodes.length,0,'empty while no light is selected');
 assert.equal(app.stage.querySelectorAll('.light-mark').length,0,'no mark per unselected light');
 for(const l of lights)assert.ok(docIndex(app,overlay)>docIndex(app,app.lamp(l.id)),'over the objects');
 assert.ok(docIndex(app,overlay)<docIndex(app,app.$('.handles')),'under the labels');
 assert.equal(app.stage.querySelectorAll('.floor-mark,.drop-line').length,0,'neither while no light is selected');
 for(const l of lights){
  app.run('select("'+l.id+'")');
  const rings=[...app.stage.querySelectorAll('.floor-mark')],drops=[...app.stage.querySelectorAll('.drop-line')];
  assert.equal(rings.length,1,'one ring while '+l.id+' is selected');
  assert.equal(app.stage.querySelectorAll('.light-mark').length,1);
  assert.equal(rings[0].closest('.light-mark').dataset.markFor,l.id,'it is the selected light\'s');
  assert.equal(app.$('#light-marks').childNodes.length,1,'in the one overlay');
  const foot=json(app,'camera.at('+l.x+',0,'+l.d+')');
  assert.ok(Math.abs(+rings[0].getAttribute('cx')-foot.x)<.01&&Math.abs(+rings[0].getAttribute('cy')-foot.y)<.01,l.id+' marks its place on the floor');
  if(l.h>0){
   const top=json(app,'camera.at('+l.x+','+l.h+','+l.d+')');
   assert.equal(drops.length,1,'one drop line');assert.equal(drops[0].closest('.light-mark').dataset.markFor,l.id);
   assert.equal(drops[0].getAttribute('d'),'M'+top.x+' '+top.y+'V'+foot.y,l.id+' drops to the floor');
  }else assert.equal(drops.length,0,l.id+' stands on the floor');
 }
 app.run('deselect()');
 assert.equal(app.stage.querySelectorAll('.floor-mark,.drop-line').length,0,'deselecting takes both away');
});

test('pressing a light draws its ring and drop line at once and keeps them through the drag',async()=>{
 const app=await harness({layout:flat()});await app.advance(1000);
 const l=lampAt(app,'play-left'),from=at(app,l.x,l.h,l.d);
 assert.equal(app.stage.querySelectorAll('.floor-mark').length,0);
 app.dispatch(app.lamp('play-left').querySelector('.hit'),'pointerdown',{clientX:from.x,clientY:from.y});
 assert.equal(app.run('selected'),'play-left');
 const ring=()=>[...app.stage.querySelectorAll('.floor-mark')].map(n=>n.closest('.light-mark').dataset.markFor);
 const drops=()=>[...app.stage.querySelectorAll('.drop-line')].map(n=>n.closest('.light-mark').dataset.markFor);
 assert.deepEqual(ring(),['play-left'],'the press selects it and draws its ring');
 assert.deepEqual(drops(),['play-left'],'and its line down to the floor');
 const to=at(app,l.x,l.h,l.d+40);
 app.dispatch(app.stage,'pointermove',{clientX:to.x,clientY:to.y});
 assert.deepEqual(ring(),['play-left'],'the ring stays while it is dragged');
 assert.deepEqual(drops(),['play-left']);
 const top=json(app,'camera.at(lamps.find(l=>l.id==="play-left").x,40,lamps.find(l=>l.id==="play-left").d)'),root=json(app,'camera.at(lamps.find(l=>l.id==="play-left").x,0,lamps.find(l=>l.id==="play-left").d)');
 assert.equal(app.stage.querySelector('.drop-line').getAttribute('d'),'M'+top.x+' '+top.y+'V'+root.y,'the line follows the light');
 app.dispatch(app.stage,'pointerup');await app.settle();
 assert.deepEqual(ring(),['play-left']);
 // Pressing another light moves the ring to it.
 const g=lampAt(app,'govee-right'),gp=at(app,g.x,150,g.d);
 app.dispatch(app.lamp('govee-right').querySelector('.hit'),'pointerdown',{clientX:gp.x,clientY:gp.y});
 assert.deepEqual(ring(),['govee-right']);
 assert.deepEqual(drops(),[],'a floor lamp stands on the floor: no line');
 app.dispatch(app.stage,'pointerup');await app.settle();
});

test('the room has no chair: no drawing, no ring, no eye, nothing to select',async()=>{
 const layout=canonical(saved());layout.seat={x:140,depth:150,height:120};
 const app=await harness({layout});await app.advance(100);
 assert.equal(app.$('#seat-chair'),null,'no chair');
 assert.equal(app.stage.querySelector('[data-select="seat"]'),null,'nothing selects the seat');
 for(const sel of ['.seat-group','.seat-ring','.seat-eye','.seat-hit','.chair'])assert.equal(app.stage.querySelector(sel),null,sel);
 assert.deepEqual(json(app,'environment.seat'),{x:40,d:150,h:120},'the seat stays as data');
 assert.deepEqual(json(app,'[typeof seatSvg,typeof seatFrame,typeof SEAT_RING_CM]'),['undefined','undefined','undefined'],'no dead chair code');
 await app.click(app.$('#list-toggle'));
 assert.ok(!/Seat/.test(app.$('#lamp-panel').textContent),'not in the Objects panel');
 const body=json(app,'pack()');
 assert.deepEqual(body.seat,{x:140,depth:150,height:120},'the layout keeps the seat');
});

test('the seat is not reserved room: the opening view fits the desk, not a seat behind it',async()=>{
 const app=await harness();await app.advance(1000);
 const before=json(app,'[deskBox(),roomBox()]');
 app.run('environment.seat.d=300;environment.seat.x=300;render()');
 assert.deepEqual(json(app,'[deskBox(),roomBox()]'),before,'a far seat changes neither the desk view nor the room box');
});

test('the seat follows the desk and the display left-right and in depth',async()=>{
 const app=await harness();await app.advance(100);
 assert.deepEqual(json(app,'environment.seat'),{x:0,d:130,h:115});
 // The desk follows the pointer by its front edge: 30 cm right, 20 cm deeper.
 await dragFrom(app,app.stage.querySelector('.desk-group .desk-top'),at(app,0,85,70),at(app,30,85,90));
 await app.advance(300);
 assert.deepEqual(json(app,'[environment.deskX,environment.deskDepth,environment.screen.x,environment.screen.d]'),[30,20,30,35]);
 assert.deepEqual(json(app,'environment.seat'),{x:30,d:150,h:115},'the seat moved with the desk in x and depth');
 assert.deepEqual(app.posts.at(-1).body.seat,{x:130,depth:150,height:115},'and is saved so');
 await app.press(app.stage.querySelector('[data-select="desk"]'),'ArrowDown',{shiftKey:true});
 assert.deepEqual(json(app,'environment.seat'),{x:30,d:155,h:115},'a key step too');
 await app.press(app.stage.querySelector('[data-select="desk"]'),'ArrowLeft');
 assert.equal(app.run('environment.seat.x'),25);
 app.run('undo();undo();undo()');
 assert.deepEqual(json(app,'environment.seat'),{x:0,d:130,h:115},'undo puts the seat back with the desk');
 // The desk's typed size and a nightstand leave the seat where it is.
 app.run('select("desk");changeField("width",200)');
 assert.deepEqual(json(app,'environment.seat'),{x:0,d:130,h:115});
 // The display alone: left-right by drag and by the typed number.
 const s=json(app,'environment.screen'),c=at(app,s.x,s.h,s.d);
 const to=at(app,s.x+20,s.h,s.d);
 await dragFrom(app,app.stage.querySelector('[data-select="monitor"]'),c,to);
 assert.equal(app.run('strip().x'),20);
 assert.equal(app.run('environment.seat.x'),20,'the seat follows the display');
 app.run('select("monitor");changeField("x",50)');
 assert.equal(app.run('environment.seat.x'),50);
 assert.equal(app.run('environment.seat.d'),130);
 app.run('removeFurniture("desk")');
 assert.deepEqual(json(app,'[environment.screen.d,environment.seat.d]'),[0,115],'a display left without its desk hangs on the wall and the seat moves back by the same 15 cm');
 app.run('addFurniture("desk")');
 assert.deepEqual(json(app,'[environment.screen.d,environment.seat.d]'),[15,130]);
});

test('a layout without a seat gets the default one below the screen and keeps it hidden',async()=>{
 const layout=canonical(saved());delete layout.seat;layout.screen.positionCm.x=140;
 const app=await harness({layout});await app.advance(300);
 assert.deepEqual(json(app,'environment.seat'),{x:40,d:130,h:115});
 assert.deepEqual(json(app,'pack().seat'),{x:140,depth:130,height:115});
});

test('the scene has one dusk palette and no theme toggle',async()=>{
 const css=fs.readFileSync(path.join(STATIC,'style.css'),'utf8');
 const rule=/\.app #stage,\.app \.scene-snapshot\.snapshot-light \.stage\{([^}]*)\}/.exec(css)?.[1]||'';
 for(const token of ['--wall:#a9b7c4','--wall-top:#b4c0cb','--ink:#0e2235','--accent:#064a52','--muted:#2c3f53','--tag-text:#0e2235','--halo:#a9b7c4'])
  assert.ok(rule.includes(token),'the scene sets '+token);
 assert.doesNotMatch(css,/prefers-color-scheme|data-theme/,'one scene, no theme');
 const app=await harness();
 assert.equal(app.document.querySelectorAll('[data-theme],[data-view-toggle],#theme,#night').length,0);
 assert.doesNotMatch(app.document.body.textContent,/\bNight\b|\bDay mode\b|\bTheme\b/);
 assert.match(app.$('#room-wall rect').getAttribute('fill'),/url\(#wall-face\)/,'the wall');
 assert.match(app.$('#room-floor .floor-face').getAttribute('fill'),/url\(#floor-face\)/,'a darker floor');
 const grid=app.$('#room-floor .floor-grid').getAttribute('d');
 assert.equal((grid.match(/M/g)||[]).length,13+6,'a 50 cm grid: 13 lines into the room, 6 across');
});

test('a light farther from the wall makes a larger, softer pool on the wall and one on the floor',async()=>{
 const layout=flat();layout.devices[3].positionCm.depth=150;
 const app=await harness({layout});
 const near=app.$('#wash-layer [data-wash-for="play-center"]'),far=app.$('#wash-layer [data-wash-for="play-left"]');
 assert.equal(near.getAttribute('transform'),app.lamp('play-center').getAttribute('transform'),'at the wall the pool is where it was');
 assert.equal(near.dataset.soft,'1');
 const wall=json(app,'camera.at(-30,40,0)');
 assert.equal(far.getAttribute('transform'),'translate('+wall.x+' '+wall.y+') scale(2)','twice the radius at 150 cm, on the wall behind the light');
 assert.equal(far.dataset.soft,'0.5','half the strength');
 assert.equal(far.querySelector(':scope > g').getAttribute('opacity'),String(+(app.run('opacityText(lampLevel(liveColors(lamps.find(l=>l.id==="play-left"))))')*.5).toFixed(3)));
 for(const id of ['govee-left','play-left','play-center'])assert.ok(app.$('#floor-light [data-wash-for="'+id+'"] .render-pool'),id+' lights the floor');
 const pool=app.$('#floor-light [data-wash-for="play-left"]'),foot=json(app,'camera.at(-30,0,150)');
 assert.match(pool.getAttribute('transform'),new RegExp('^translate\\('+foot.x+' '+foot.y+'\\)'),'under the light');
});

test('a room thumbnail draws a light farther from the wall lower, in the room view perspective',async()=>{
 const app=await harness();
 const dots=layout=>[...app.run('roomThumb('+JSON.stringify(layout)+')').matchAll(/class="rc-lamp" cx="([-\d.]+)" cy="([-\d.]+)"/g)].map(m=>[+m[1],+m[2]]);
 const wall=flat(),deep=flat();deep.devices[1].positionCm.depth=200;
 const near=dots(wall),far=dots(deep);
 assert.equal(far.length,6);assert.equal(near.length,6);
 const y=list=>list.map(p=>p[1]).sort((a,b)=>a-b).at(-1);
 assert.ok(y(far)>y(near),'the deepest light is the lowest dot');
 for(const [x,cy] of far)assert.ok(x>=0&&x<=200&&cy>=0&&cy<=110,'inside the card');
});

test('a lens glow stays on a light away from the wall, at full strength',async()=>{
 const live=liveOk({lamps:{'play-left':lit([[255,120,0]],{source:'scene-output'}),'govee-left':lit(Array(7).fill([0,255,80]),{source:'scene-output'})}});
 const app=await harness({live});await app.advance(200);
 assert.deepEqual(json(app,'["play-left","govee-left"].map(id=>lamps.find(l=>l.id===id).d)'),[20,30],'the migrated depths');
 for(const id of ['play-left','govee-left']){
  const lamp=app.lamp(id),glow=app.$('#lens-glow [data-wash-for="'+id+'"]');
  assert.ok(glow&&glow.querySelector('.render-bloom'),id+' has its lens glow');
  assert.equal(glow.getAttribute('transform'),lamp.getAttribute('transform'),id+': the glow is drawn where the light is');
  const power=lamp.querySelector('[data-sync-power]').getAttribute('opacity');
  assert.ok(+power>0,id+' is lit');
  assert.equal(glow.querySelector(':scope > g').getAttribute('opacity'),power,id+': the glow is not softened by depth');
  assert.equal(app.$('#wash-layer [data-wash-for="'+id+'"] .render-bloom'),null,id+': no lens glow on the wall');
  assert.notEqual(app.$('#wash-layer [data-wash-for="'+id+'"]').dataset.soft,'1','while the wall light is softened');
 }
 assert.ok(docIndex(app,app.$('#lens-glow'))>docIndex(app,app.$('#floor-light')),'over the floor and its light');
});

// ------------------------------------------------------------ depth editing --
// A pointer drag from one room place to another, in SVG units (the test DOM maps client to SVG 1:1).
async function dragFrom(app,node,from,to,steps=2){
 app.dispatch(node,'pointerdown',{clientX:from.x,clientY:from.y});
 for(let i=1;i<=steps;i++)app.dispatch(app.stage,'pointermove',{clientX:from.x+(to.x-from.x)*i/steps,clientY:from.y+(to.y-from.y)*i/steps});
 app.dispatch(app.stage,'pointerup');await app.settle();
}
const at=(app,x,h,d)=>json(app,'camera.at('+x+','+h+','+d+')');
const lampAt=(app,id)=>json(app,'(({x,h,d})=>({x,h,d}))(lamps.find(l=>l.id==="'+id+'"))');

test('dragging a light moves it on the floor and keeps its height',async()=>{
 const app=await harness({layout:flat()});await app.advance(1000);
 const l=lampAt(app,'play-left');assert.deepEqual(l,{x:-30,h:40,d:0});
 // The pointer takes the Play where it is drawn and leaves it 50 cm deeper, a little off the grid.
 await dragFrom(app,app.lamp('play-left').querySelector('.hit'),at(app,l.x,l.h,l.d),at(app,l.x+2,l.h,l.d+52),4);
 await app.advance(300);
 assert.equal(app.posts.length,1,'one save');
 assert.deepEqual(app.posts[0].body.devices.find(r=>r.id==='play-left').positionCm,{x:70,height:40,depth:50});
 // Above the line where its height meets the wall the plane reads a negative depth: it stops at the wall.
 await dragFrom(app,app.lamp('play-left').querySelector('.hit'),at(app,-30,40,50),at(app,-30,40,-80));
 assert.deepEqual(lampAt(app,'play-left'),{x:-30,h:40,d:0});
 // A floor lamp follows by its foot wherever it is grabbed.
 const g=lampAt(app,'govee-right'),grab=at(app,g.x,150,g.d),foot=at(app,g.x,0,g.d),there=at(app,g.x-20,0,g.d+100);
 await dragFrom(app,app.lamp('govee-right').querySelector('.hit'),grab,{x:grab.x+there.x-foot.x,y:grab.y+there.y-foot.y});
 assert.deepEqual(lampAt(app,'govee-right'),{x:g.x-20,h:0,d:100});
});

test('the height handle changes only the height',async()=>{
 const layout=flat();layout.devices.find(r=>r.id==='play-left').positionCm.depth=40;
 const app=await harness({layout});await app.advance(1000);
 app.run('select("play-left")');
 const knob=app.stage.querySelector('[data-handle="lamp-h"]');
 assert.ok(knob,'a height handle');
 const dot=knob.querySelector('.knob'),base=at(app,-30,40,40),frame=json(app,'lampFrame(lamps.find(l=>l.id==="play-left"))');
 assert.ok(Math.abs(+dot.getAttribute('cy')-base.y)<.01,'at the height of the light');
 assert.ok(+dot.getAttribute('cx')>frame.right,'on the side toward the screen axis');
 const target=at(app,-30,72,40);
 app.dispatch(knob,'pointerdown',{clientX:+dot.getAttribute('cx'),clientY:base.y});
 app.dispatch(app.stage,'pointermove',{clientX:+dot.getAttribute('cx')+40,clientY:target.y});
 app.dispatch(app.stage,'pointerup');await app.advance(300);
 assert.deepEqual(app.posts.at(-1).body.devices.find(r=>r.id==='play-left').positionCm,{x:70,height:70,depth:40});
});

test('Shift+ArrowDown moves a light 5 cm away from the wall, Shift+ArrowUp toward it',async()=>{
 const app=await harness({layout:flat()});await app.advance(1000);
 const node=()=>app.lamp('play-left');
 await app.press(node(),'ArrowDown',{shiftKey:true});assert.deepEqual(lampAt(app,'play-left'),{x:-30,h:40,d:5});
 await app.press(node(),'ArrowDown',{shiftKey:true});assert.deepEqual(lampAt(app,'play-left'),{x:-30,h:40,d:10});
 await app.press(node(),'ArrowUp',{shiftKey:true});assert.deepEqual(lampAt(app,'play-left'),{x:-30,h:40,d:5});
 await app.press(node(),'ArrowUp');assert.deepEqual(lampAt(app,'play-left'),{x:-30,h:45,d:5},'the arrows keep x and height');
 await app.press(node(),'ArrowRight');assert.deepEqual(lampAt(app,'play-left'),{x:-25,h:45,d:5});
 for(let i=0;i<3;i++)await app.press(node(),'ArrowUp',{shiftKey:true});
 assert.equal(lampAt(app,'play-left').d,0,'not past the wall');
 await app.advance(300);
 assert.deepEqual(app.posts.at(-1).body.devices.find(r=>r.id==='play-left').positionCm,{x:75,height:45,depth:0});
});

test('moving the desk in depth carries what stands on it',async()=>{
 const app=await harness({rooms:twoRooms(),syncBox:READY_BOX});await app.advance(100);
 const before=json(app,'({plays:lamps.filter(l=>l.form==="bar").map(l=>l.d),screen:environment.screen.d,box:boxDepth(),govee:lamps.find(l=>l.id==="govee-left").d})');
 assert.deepEqual(before,{plays:[20,20,20],screen:15,box:35,govee:30});
 // The desk follows the pointer by its front edge.
 const from=at(app,0,85,70),to=at(app,0,85,90);
 await dragFrom(app,app.stage.querySelector('.desk-group .desk-top'),from,to);
 await app.advance(300);
 assert.equal(app.run('selected'),'desk');
 const after=json(app,'({plays:lamps.filter(l=>l.form==="bar").map(l=>l.d),screen:environment.screen.d,box:boxDepth(),govee:lamps.find(l=>l.id==="govee-left").d,x:environment.deskX})');
 assert.deepEqual(after,{plays:[40,40,40],screen:35,box:55,govee:30,x:0},'the Plays, the screen and the Sync Box move 20 cm with it; a floor lamp stays');
 const body=app.posts.at(-1).body;
 assert.deepEqual(body.furniture[0],{id:'piece-00000001',kind:'desk',x:100,width:160,height:85,depth:20,deep:70});
 assert.equal(body.screen.positionCm.depth,35);
 assert.equal(body.devices.find(r=>r.id==='play-center').positionCm.depth,40);
 // Sideways too, and with the keys.
 await dragFrom(app,app.stage.querySelector('.desk-group .desk-top'),at(app,0,85,90),at(app,30,85,90));
 assert.deepEqual(json(app,'[environment.deskX,environment.screen.x,lamps.find(l=>l.id==="play-left").x]'),[30,30,0]);
 await app.press(app.stage.querySelector('[data-select="desk"]'),'ArrowDown',{shiftKey:true});
 assert.deepEqual(json(app,'[environment.deskDepth,environment.screen.d]'),[25,40]);
 // A piece stays in the room: its front edge at 300 cm at most.
 await dragFrom(app,app.stage.querySelector('.desk-group .desk-top'),at(app,30,85,95),at(app,30,85,600));
 assert.equal(app.run('environment.deskDepth'),230);
});

test('the desk depth handle changes deep and clamps riders onto the desk',async()=>{
 const app=await harness();await app.advance(100);
 app.run('lamps.find(l=>l.id==="play-right").d=60;render()');
 app.run('select("desk")');
 const knob=app.stage.querySelector('[data-handle="desk-deep"]');
 assert.ok(knob,'a handle for the size front to back');
 const deep=app.stage.querySelector('[data-edit="deep"]');
 assert.equal(deep.textContent,'70 cm');
 const right=json(app,'(environment.deskX??0)+environment.width/2'),corner=at(app,right,85,70);
 const dot=knob.querySelector('.knob');
 assert.ok(Math.abs(+dot.getAttribute('cx')-corner.x)<.01&&Math.abs(+dot.getAttribute('cy')-corner.y)<.01,'at the front right corner of the top');
 const to=at(app,right,85,42);
 app.dispatch(knob,'pointerdown',{clientX:corner.x,clientY:corner.y});
 app.dispatch(app.stage,'pointermove',{clientX:to.x,clientY:to.y});
 app.dispatch(app.stage,'pointerup');await app.advance(300);
 assert.equal(app.run('environment.deskDeep'),40);
 assert.equal(lampAt(app,'play-right').d,40,'a Play in front of the new edge stays on the desk');
 assert.equal(lampAt(app,'play-left').d,20,'one already on it keeps its place');
 assert.equal(app.run('environment.screen.d'),15);
 assert.equal(app.posts.at(-1).body.furniture[0].deep,40);
 app.run('changeField("deep",400)');assert.equal(app.run('environment.deskDeep'),120,'at most 120 cm');
 app.run('changeField("deep",10)');assert.equal(app.run('environment.deskDeep'),40,'at least 40 cm');
});

// The box of a dimension tag: its hit rectangle, drawn at one unit per pixel in the test DOM.
function tagBox(node){const r=node.querySelector('.tag-hit');return {left:+r.getAttribute('x'),top:+r.getAttribute('y'),right:+r.getAttribute('x')+ +r.getAttribute('width'),bottom:+r.getAttribute('y')+ +r.getAttribute('height')}}
const overlaps=(a,b)=>a.left<b.right&&b.left<a.right&&a.top<b.bottom&&b.top<a.bottom;
function pathPoints(d){const out=[];let x=0,y=0;for(const [,c,a,b] of d.matchAll(/([MLHVhv])\s*([-\d.]+)(?:\s+([-\d.]+))?/g)){if(c==='M'||c==='L'){x=+a;y=+b}else if(c==='H')x=+a;else if(c==='V')y=+a;else if(c==='h')x+=+a;else if(c==='v')y+=+a;out.push([x,y])}return out}

test('dimension lines: from the screen axis, from the wall as an offset dimension beside the light, height only above the floor',async()=>{
 const layout=flat();
 const set=(id,depth,x)=>{const r=layout.devices.find(r=>r.id===id);r.positionCm.depth=depth;if(x!==undefined)r.positionCm.x=x};
 set('play-right',100);set('play-left',5);set('govee-left',150,-40);set('govee-right',60);
 const app=await harness({layout});await app.advance(1000);
 for(const id of ['play-right','play-left','govee-left','govee-right']){
  app.run('select("'+id+'")');
  const l=lampAt(app,id),frame=json(app,'lampFrame(lamps.find(l=>l.id==="'+id+'"))'),box={left:frame.left-6,right:frame.right+6,top:frame.top-6,bottom:frame.bottom+6};
  const tag=key=>app.stage.querySelector('.handles [data-edit="'+key+'"]');
  assert.equal(tag('x').textContent,Math.abs(l.x)+' cm',id+': left-right from the screen axis');
  assert.equal(tag('d').textContent,l.d+' cm',id+': depth from the wall');
  for(const key of ['x','d'])assert.match(tag(key).textContent,/^\d+ cm$/,'numbers only');
  if(l.h>0)assert.equal(tag('h').textContent,l.h+' cm');else assert.equal(tag('h'),null,id+' stands on the floor: no height');
  assert.ok(!overlaps(tagBox(tag('d')),box),id+': the depth number is beside the light, not over it');
  const line=app.stage.querySelector('.handles [data-dim="d"]');
  assert.ok(line,id+': a depth dimension');
  const outer=l.x>=0?1:-1,edge=outer>0?box.right:box.left;
  for(const [x] of pathPoints(line.getAttribute('d')))assert.ok(outer*(x-edge)>0,id+': the depth line stays outside the selection box');
  const ext=[...app.stage.querySelectorAll('.handles [data-dim="d-ext"]')];
  assert.equal(ext.length,2,id+': two extension lines');
  const knob=+app.stage.querySelector('[data-handle="lamp-h"] .knob').getAttribute('cx');
  assert.ok(-outer*(knob-frame.x)>0,id+': the height knob is on the side toward the screen axis');
  // A short depth line puts its number past the extension lines.
  const [w,f]=pathPoints(line.getAttribute('d')).filter((p,i,a)=>i===0||i===a.length-1).sort((a,b)=>a[1]-b[1]);
  const t=tagBox(tag('d'));
  if(f[1]-w[1]<34)assert.ok(t.top>f[1],id+': a short line has its number past its near end');
  else assert.ok(t.top<f[1]&&t.bottom>w[1],id+': a long line has its number beside it');
 }
});

// Every tape measure of a light is anchored at its floor point, the foot of its drop line.
function tickXs(app,key){return pathPoints(app.stage.querySelector('.handles [data-dim="'+key+'"]').getAttribute('d')).map(p=>p[0])}
for(const [name,make,id,depth] of [['at depth 20',()=>canonical(saved()),'play-right',null],['at depth 0',()=>flat(),'play-right',0]]){
 test('the left-right tape of a light ends on its drop line '+name,async()=>{
  const app=await harness({layout:make()});await app.advance(1000);
  app.run('select("'+id+'")');
  const l=lampAt(app,id);if(depth!==null)assert.equal(l.d,depth);else assert.ok(l.d>0,'a light in depth');
  assert.ok(l.h>0,'a raised light');
  const foot=at(app,l.x,0,l.d),axis=at(app,app.run('strip().x'),0,l.d),wall=at(app,app.run('strip().x'),0,0);
  const drop=app.stage.querySelector('.drop-line'),dropX=+/^M([-\d.]+) /.exec(drop.getAttribute('d'))[1];
  assert.ok(Math.abs(dropX-foot.x)<.5,'the drop line stands on the floor point');
  const xs=tickXs(app,'x');
  assert.ok(xs.some(x=>Math.abs(x-dropX)<.5),'its end tick is on the drop line: '+xs+' vs '+dropX);
  assert.ok(xs.some(x=>Math.abs(x-axis.x)<.5),'its other end is the screen axis at the same depth');
  // The height tape starts at the same floor point.
  const leader=app.stage.querySelector('.handles .dim.leader'),start=/^M([-\d.]+) ([-\d.]+)/.exec(leader.getAttribute('d'));
  assert.ok(Math.abs(+start[1]-foot.x)<.5&&Math.abs(+start[2]-foot.y)<.5,'the height connector starts at the floor point');
  // The depth tape goes from the wall base to the same floor point (none at the wall).
  const dline=app.stage.querySelector('.handles [data-dim="d"]');
  if(l.d>0){const pts=pathPoints(dline.getAttribute('d'));assert.ok(Math.abs(pts.at(-1)[1]-foot.y)<.5,'it ends on the floor point row')}else assert.equal(dline,null);
  // The screen axis is carried onto the floor as a short dashed segment from the wall base to that depth.
  for(const sx of [0,-40]){
   app.run('strip().x='+sx+';environment.screen.x='+sx+';render()');
   const seg=app.stage.querySelector('.handles [data-dim="axis-floor"]');
   if(l.d>0){
    assert.ok(seg,'the axis is carried onto the floor');assert.equal(seg.getAttribute('class'),'axis');
    const a=at(app,sx,0,0),b=at(app,sx,0,l.d);
    assert.deepEqual(pathPoints(seg.getAttribute('d')).map(p=>p.map(Math.round)),[[a.x,a.y],[b.x,b.y]].map(p=>p.map(Math.round)));
    assert.ok(tickXs(app,'x').some(x=>Math.abs(x-b.x)<.5),'the left end is the moved axis at that depth');
   }else assert.equal(seg,null,'at the wall the wall axis is the floor axis');
   assert.ok(tickXs(app,'x').some(x=>Math.abs(x-dropX)<.5),'the end tick stays on the drop line');
  }
 });
}

test('the monitor strip shows Follows the monitor and has no dimensions',async()=>{
 const app=await harness({layout:flat()});await app.advance(1000);
 const before=lampAt(app,'hue-monitor'),c=at(app,before.x,before.h,before.d);
 await dragFrom(app,app.lamp('hue-monitor').querySelector('.hit'),{x:c.x-100,y:c.y},{x:c.x-20,y:c.y+80});
 assert.equal(app.run('selected'),'hue-monitor');
 assert.deepEqual(lampAt(app,'hue-monitor'),before,'it follows the screen and does not drag');
 const handles=app.stage.querySelector('.handles');
 assert.match(handles.textContent,/Follows the monitor/);
 assert.equal(handles.querySelectorAll('[data-edit],[data-handle],[data-dim]').length,0);
 await app.press(app.lamp('hue-monitor'),'ArrowRight');assert.deepEqual(lampAt(app,'hue-monitor'),before);
});

test('a dropped table light re-seats on the surface under it, including depth',async()=>{
 const app=await harness({layout:flat()});await app.advance(1000);
 app.run('lamps.push({id:"virtual-table1",name:"Table",model:"Layout only",shape:"table",form:"table",zones:1,x:40,h:85,d:30,scale:80,sceneScale:80,vertical:false,enabled:true,syncRole:"sync",unbound:true});render()');
 const node=()=>app.lamp('virtual-table1').querySelector('.hit');
 // Forward off the front of the desk it stands on the floor; back over the desk within the
 // same drag it stands on the top again.
 app.dispatch(node(),'pointerdown',{clientX:at(app,40,85,30).x,clientY:at(app,40,85,30).y});
 const move=p=>app.dispatch(app.stage,'pointermove',{clientX:p.x,clientY:p.y});
 move(at(app,40,85,100));assert.deepEqual(lampAt(app,'virtual-table1'),{x:40,h:0,d:100});
 move(at(app,40,85,50));assert.deepEqual(lampAt(app,'virtual-table1'),{x:40,h:85,d:50});
 move(at(app,40,85,100));app.dispatch(app.stage,'pointerup');await app.advance(300);
 assert.deepEqual(app.posts.at(-1).body.devices.find(r=>r.id==='virtual-table1').positionCm,{x:140,height:0,depth:100});
 // Pushed back toward the wall it stays on the floor under the desk, the top nearest its height.
 await app.press(app.lamp('virtual-table1'),'ArrowUp',{shiftKey:true});
 for(let i=0;i<9;i++)await app.press(app.lamp('virtual-table1'),'ArrowUp',{shiftKey:true});
 assert.deepEqual(lampAt(app,'virtual-table1'),{x:40,h:0,d:50});
 // A table lamp on a nightstand drops when the nightstand moves out from under it in depth... it rides along.
 app.run('environment.cabinets=[{id:"piece-0000aaaa",kind:"cabinet",x:200,width:45,height:55,depth:0,deep:40}];const t=lamps.find(l=>l.id==="virtual-table1");t.x=200;t.h=55;t.d=20;render()');
 await dragFrom(app,app.stage.querySelector('[data-select="piece-0000aaaa"] .cabinet-top'),at(app,200,55,40),at(app,200,55,100));
 assert.deepEqual(json(app,'[cabinetOf("piece-0000aaaa").depth,lamps.find(l=>l.id==="virtual-table1").d,lamps.find(l=>l.id==="virtual-table1").h]'),[60,80,55],'it rides on the nightstand');
});

test('a nightstand follows the pointer by the face it grabs',async()=>{
 const app=await harness({layout:flat()});await app.advance(1000);
 app.run('environment.cabinets=[{id:"piece-0000aaaa",kind:"cabinet",x:200,width:45,height:55,depth:100,deep:40}];render()');
 const front=at(app,200,55,140);
 await dragFrom(app,app.stage.querySelector('[data-select="piece-0000aaaa"] .cabinet-top'),front,at(app,230,55,140));
 assert.deepEqual(json(app,'[cabinetOf("piece-0000aaaa").x,cabinetOf("piece-0000aaaa").depth]'),[230,100]);
 await dragFrom(app,app.stage.querySelector('[data-select="piece-0000aaaa"] .cabinet-top'),at(app,230,55,140),at(app,230,55,300));
 assert.equal(app.run('cabinetOf("piece-0000aaaa").depth'),260,'its front edge stays in the room');
});

test('a found lamp is placed on the floor or the top under the pointer',async()=>{
 const table=discovered({id:'device-'+'b'.repeat(32),model:'H6022',shape:'table',zones:1,name:'Table'});
 const app=await harness({layout:flat(),discovery:{connected:true,devices:[discovered(),table],providers:{govee:'ready',hue:'ready'}},lights:acceptLight});
 const place=async(id,p)=>{
  await app.click(app.$('#list-toggle'));await app.click(app.$('#lamp-panel').querySelector('[data-place="'+id+'"]'));
  app.dispatch(app.stage,'pointermove',{clientX:p.x,clientY:p.y});
  const ghost=app.$('#placement-ghost [data-lamp]');
  app.dispatch(app.stage,'pointerdown',{clientX:p.x,clientY:p.y});await app.advance(300);
  return ghost.getAttribute('transform');
 };
 const ghost=await place(discovered().id,at(app,150,0,120));
 assert.deepEqual(app.posts.at(-1).body.devices.at(-1).positionCm,{x:250,height:60,depth:120},'a floor lamp where the pointer is on the floor');
 assert.equal(ghost,app.lamp(discovered().id).getAttribute('transform'),'the ghost stood where the lamp is placed');
 await place(table.id,at(app,40,85,50));
 assert.deepEqual(app.posts.at(-1).body.devices.at(-1).positionCm,{x:140,height:85,depth:50},'a table lamp on the desk top under the pointer');
});

test('a merge whose result has no screen drops the seat',async()=>{
 const app=await harness();await app.advance(100);
 const base=json(app,'pack()'),local=structuredClone(base),remote=structuredClone(base);
 local.seat.depth=170;delete remote.screen;delete remote.seat;
 const merged=json(app,'mergeLayouts('+JSON.stringify(base)+','+JSON.stringify(local)+','+JSON.stringify(remote)+')');
 assert.equal(merged.screen,undefined);assert.equal(merged.seat,undefined,'the server refuses a seat without a screen');
});

test('a merge keeps every piece inside the room',async()=>{
 const app=await harness();await app.advance(100);
 const merge=(base,local,remote)=>json(app,'mergeLayouts('+JSON.stringify(base)+','+JSON.stringify(local)+','+JSON.stringify(remote)+')');
 const base=json(app,'pack()');
 base.furniture.push({id:'piece-0000abcd',kind:'cabinet',x:300,width:60,height:50,depth:0,deep:40});
 const local=structuredClone(base),remote=structuredClone(base);
 // Here the size front to back grows; there the piece moves back from the wall.
 local.furniture[0].deep=120;remote.furniture[0].depth=250;
 local.furniture[1].deep=80;remote.furniture[1].depth=280;
 const [desk,cabinet]=merge(base,local,remote).furniture;
 assert.deepEqual([desk.depth,desk.deep],[250,50],'the desk keeps the moved depth and is cut to the room');
 assert.deepEqual([cabinet.depth,cabinet.deep],[280,20],'a nightstand as well');
 // When even the smallest size does not fit, the piece comes forward.
 local.furniture[0].deep=120;remote.furniture[0].depth=290;
 const far=merge(base,local,remote).furniture[0];
 assert.deepEqual([far.depth,far.deep],[260,40],'the desk at its smallest size, its front at 300 cm');
 for(const p of [desk,cabinet,far])assert.ok(p.depth+p.deep<=300,p.id+' fits');
});

test('a merge keeps a light on the piece it rides when both sides moved them',async()=>{
 const app=await harness();await app.advance(100);
 const merge=(base,local,remote)=>json(app,'mergeLayouts('+JSON.stringify(base)+','+JSON.stringify(local)+','+JSON.stringify(remote)+')');
 const base=json(app,'pack()'),desk=base.furniture[0],row=l=>l.devices.find(d=>d.id==='play-left').positionCm;
 Object.assign(desk,{depth:10,deep:80});Object.assign(row(base),{x:desk.x,height:desk.height,depth:85});
 const local=structuredClone(base),remote=structuredClone(base);
 // Here the desk is cut to 40 cm front to back, which brings the Play to its new front;
 // there the desk moves 100 cm back from the wall and takes the Play with it.
 local.furniture[0].deep=40;row(local).depth=50;
 remote.furniture[0].depth=110;row(remote).depth=185;
 let merged=merge(base,local,remote);
 assert.deepEqual([merged.furniture[0].depth,merged.furniture[0].deep],[110,40]);
 assert.equal(row(merged).depth,150,'the Play stays at the front of the merged desk');
 // A move of the Play along the desk here and of the desk there: both hold.
 const along=structuredClone(base);row(along).depth=60;row(along).x=desk.x+20;
 remote.furniture[0].x=desk.x-30;row(remote).x=desk.x-30;
 merged=merge(base,along,remote);
 assert.deepEqual([row(merged).x,row(merged).depth],[desk.x-10,160],'the Play keeps its place on the desk');
 // A Play taken off the desk here keeps the place it was given.
 const off=structuredClone(base);row(off).depth=250;
 assert.equal(row(merge(base,off,remote)).depth,250);
});

test('a merge keeps a display on the desk it stands on and the seat with the display',async()=>{
 const app=await harness();await app.advance(100);
 const merge=(base,local,remote)=>json(app,'mergeLayouts('+JSON.stringify(base)+','+JSON.stringify(local)+','+JSON.stringify(remote)+')');
 const base=json(app,'pack()'),desk=base.furniture[0],strip=l=>l.devices.find(d=>d.id==='hue-monitor').positionCm;
 Object.assign(desk,{depth:10,deep:80});Object.assign(base.screen.positionCm,{x:desk.x,depth:85});Object.assign(strip(base),{x:desk.x,depth:85});base.seat={x:desk.x,depth:130,height:115};
 const local=structuredClone(base),remote=structuredClone(base);
 // Here the desk is cut to 40 cm front to back, which brings the display (and the seat) 35 cm forward;
 // there the desk moves 100 cm back from the wall and takes the display and the seat with it.
 local.furniture[0].deep=40;local.screen.positionCm.depth=50;strip(local).depth=50;local.seat.depth=95;
 remote.furniture[0].depth=110;remote.screen.positionCm.depth=185;strip(remote).depth=185;remote.seat.depth=230;
 let merged=merge(base,local,remote);
 assert.deepEqual([merged.furniture[0].depth,merged.furniture[0].deep],[110,40]);
 assert.equal(merged.screen.on,desk.id);
 assert.equal(merged.screen.positionCm.depth,150,'the display stays at the front of the merged desk');
 assert.equal(strip(merged).depth,150,'and so does the strip that wraps it');
 assert.equal(merged.seat.depth,195,'the seat moved with the display: 130 + 65');
 // A move of the display along the desk here and of the desk there: both hold.
 const along=structuredClone(base);along.screen.positionCm.depth=60;along.screen.positionCm.x=desk.x+20;along.seat={x:desk.x+20,depth:105,height:115};
 const there=structuredClone(base);there.furniture[0].x=desk.x-30;there.screen.positionCm.x=desk.x-30;there.seat.x=desk.x-30;
 merged=merge(base,along,there);
 assert.deepEqual([merged.screen.positionCm.x,merged.screen.positionCm.depth],[desk.x-10,60]);
 assert.deepEqual([merged.seat.x,merged.seat.depth],[desk.x-10,105],'the seat follows the merged display');
 // A display that moved only here and a desk that did not move there change nothing else.
 merged=merge(base,along,structuredClone(base));
 assert.deepEqual([merged.screen.positionCm.x,merged.screen.positionCm.depth],[desk.x+20,60]);
 assert.deepEqual(merged.seat,along.seat);
 // A display no longer on the desk on one side is merged field by field, as before.
 const off=structuredClone(base);off.screen.on=null;off.screen.positionCm.depth=0;
 merged=merge(base,off,remote);
 assert.equal(merged.screen.positionCm.depth,0);
});

test('a merge of unrelated edits leaves a display and its seat where they were saved, even off the desk',async()=>{
 const app=await harness();await app.advance(100);
 const merge=(base,local,remote)=>json(app,'mergeLayouts('+JSON.stringify(base)+','+JSON.stringify(local)+','+JSON.stringify(remote)+')');
 const base=json(app,'pack()'),desk=base.furniture[0],row=(l,id)=>l.devices.find(d=>d.id===id);
 // The desk was narrowed to 80 cm under a display at 70 cm from its middle, and the display is
 // 30 cm in front of the desk's front edge: the server accepts that, and so does Studio.
 Object.assign(desk,{x:100,width:80,depth:10,deep:80});
 Object.assign(base.screen.positionCm,{x:170,depth:120});Object.assign(row(base,'hue-monitor').positionCm,{x:170,depth:120});
 base.seat={x:170,depth:200,height:115};
 const local=structuredClone(base),remote=structuredClone(base);
 row(local,'play-left').scale=60;row(remote,'play-right').scale=40;
 let merged=merge(base,local,remote);
 assert.deepEqual(merged.screen.positionCm,base.screen.positionCm,'the display keeps its saved place');
 assert.deepEqual(merged.seat,base.seat,'and so does the seat');
 assert.deepEqual(row(merged,'hue-monitor').positionCm,row(base,'hue-monitor').positionCm);
 assert.equal(row(merged,'play-left').scale,60);assert.equal(row(merged,'play-right').scale,40);
 for(const id of ['play-left','play-center','play-right','govee-left'])assert.deepEqual(row(merged,id).positionCm,row(base,id).positionCm,id+' stays where it was saved');
 // A move of the desk along x there still brings the display along; its depth, which nobody
 // changed, stays where it was saved.
 remote.furniture[0].x=desk.x+20;remote.screen.positionCm.x=170+20;remote.seat.x=190;row(remote,'hue-monitor').positionCm.x=190;
 merged=merge(base,local,remote);
 assert.deepEqual([merged.screen.positionCm.x,merged.screen.positionCm.depth],[190,120]);
 assert.deepEqual([merged.seat.x,merged.seat.depth],[190,200]);
});

test('changing only the desk width keeps a display and seat that stand off its footprint',async()=>{
 const app=await harness();await app.advance(100);
 // Studio and the server accept a display 30 cm in front of a desk that spans 10 to 90 cm.
 app.run('environment.deskDepth=10;environment.deskDeep=80;strip().d=120;strip().x=70;environment.seat.d=200;environment.seat.x=70;render()');
 const place=()=>json(app,'[strip().x,strip().d,environment.seat.x,environment.seat.d]');
 assert.deepEqual(place(),[70,120,70,200]);
 app.run('select("desk");changeField("width",100)');
 assert.deepEqual(place(),[70,120,70,200],'a typed width leaves them');
 const k=app.stage.querySelector('[data-handle="desk-w"]'),kn=knobAt(k);
 app.dispatch(k,'pointerdown',{clientX:kn.x,clientY:kn.y});
 app.dispatch(app.stage,'pointermove',{clientX:kn.x-20,clientY:kn.y});app.dispatch(app.stage,'pointerup');
 assert.deepEqual(place(),[70,120,70,200],'so does the width handle');
 // Moving the back edge or changing the depth still brings the display onto the desk.
 app.run('changeField("deep",40)');
 assert.deepEqual(json(app,'[strip().d,environment.seat.d]'),[50,130],'a shallower desk cuts the display to its front, the seat follows');
});

test('a desk added under a display seats the display on it, depth included',async()=>{
 const app=await harness();await app.advance(100);
 app.run('removeFurniture("desk");strip().d=0;render()');
 assert.equal(app.run('environment.screen.d'),0);
 app.run('addFurniture("desk")');
 assert.equal(app.run('environment.screen.d'),15,'15 cm in front of the back edge, like the server default');
});

test('a display left after the desk is removed hangs on the wall',async()=>{
 const app=await harness();await app.advance(1000);
 assert.equal(app.run('environment.screen.d'),15,'on the desk, 15 cm from the wall');
 app.run('removeFurniture("desk")');
 assert.deepEqual(json(app,'[environment.screen.d,strip().d,lamps.find(l=>l.id==="hue-monitor").d]'),[0,0,0],'the screen and the strip that wraps it are at the wall');
 await app.advance(400);
 const body=app.posts.at(-1).body;
 assert.equal(body.screen.on,null);
 assert.equal(body.screen.positionCm.depth,0,'the Hue frame reads the screen at the wall');
 assert.equal(body.devices.find(r=>r.id==='hue-monitor').positionCm.depth,0);
 app.run('undo()');
 assert.equal(app.run('environment.screen.d'),15,'undo puts it back on the desk');
});

// The display moves in depth like a light: on the floor plane through its middle, on the grid.
const screenAt=app=>json(app,'(({x,h,d})=>({x,h,d}))(strip())');
const screenGrab=(app,s)=>at(app,s.x,app.run('Math.min(strip().h,PLANE_TOP)'),s.d);
test('dragging the display moves it left-right and in depth and keeps its height',async()=>{
 const app=await harness();await app.advance(100);
 const s=screenAt(app);assert.equal(s.d,15);
 const node=app.stage.querySelector('[data-select="monitor"]');
 // A little off the grid: it settles on five centimetres.
 await dragFrom(app,node,screenGrab(app,s),at(app,s.x+20,app.run('Math.min(strip().h,PLANE_TOP)'),s.d+27),4);
 await app.advance(300);
 assert.equal(app.run('selected'),'monitor');
 assert.deepEqual(screenAt(app),{x:20,h:s.h,d:40});
 assert.deepEqual(json(app,'[environment.screen.d,lamps.find(l=>l.id==="hue-monitor").d]'),[40,40],'the strip that wraps it follows');
 assert.equal(app.run('lamps.find(l=>l.id==="hue-monitor").x'),20);
 assert.equal(app.posts.length,1,'one save');
 const body=app.posts.at(-1).body;
 assert.deepEqual(body.screen.positionCm,{x:120,height:s.h,depth:40},'the layout carries the screen depth');
 assert.equal(body.devices.find(r=>r.id==='hue-monitor').positionCm.depth,40);
 assert.deepEqual(body.seat,{x:120,depth:155,height:115},'the seat follows the display');
 app.run('undo()');
 assert.deepEqual(screenAt(app),s);
 assert.deepEqual(json(app,'environment.seat'),{x:0,d:130,h:115});
});

test('the display on a desk stays within the depth of the desk and rides it',async()=>{
 const app=await harness();await app.advance(100);
 const node=()=>app.stage.querySelector('[data-select="monitor"]'),h=()=>app.run('Math.min(strip().h,PLANE_TOP)');
 assert.deepEqual(json(app,'[environment.deskDepth,environment.deskDeep]'),[0,70]);
 let s=screenAt(app);
 await dragFrom(app,node(),screenGrab(app,s),at(app,s.x,h(),250));
 assert.equal(app.run('strip().d'),70,'no deeper than the front edge of the desk');
 s=screenAt(app);
 await dragFrom(app,node(),screenGrab(app,s),at(app,s.x,h(),-40));
 assert.equal(app.run('strip().d'),0,'no nearer than its back edge');
 // A desk that stands off the wall: the footprint is where the display may stand.
 await dragFrom(app,app.stage.querySelector('.desk-group .desk-top'),at(app,0,85,70),at(app,0,85,90));
 assert.deepEqual(json(app,'[environment.deskDepth,strip().d]'),[20,20],'the display rides the desk');
 s=screenAt(app);
 await dragFrom(app,node(),screenGrab(app,s),at(app,s.x,h(),0));
 assert.equal(app.run('strip().d'),20,'the back edge of the desk, not the wall');
 await dragFrom(app,node(),screenGrab(app,screenAt(app)),at(app,0,h(),200));
 assert.equal(app.run('strip().d'),90);
 app.run('select("desk");changeField("deep",40)');
 assert.equal(app.run('strip().d'),60,'a shallower desk carries the display in');
});

test('a display without a desk moves over the room depth',async()=>{
 const app=await harness();await app.advance(100);
 app.run('removeFurniture("desk")');
 assert.equal(app.run('strip().d'),0);
 const h=()=>app.run('Math.min(strip().h,PLANE_TOP)'),node=()=>app.stage.querySelector('[data-select="monitor"]');
 await dragFrom(app,node(),screenGrab(app,screenAt(app)),at(app,0,h(),180));
 assert.equal(app.run('strip().d'),180);
 assert.equal(app.run('environment.seat.d'),115+180,'the seat follows');
 await dragFrom(app,node(),screenGrab(app,screenAt(app)),at(app,0,h(),900));
 assert.equal(app.run('strip().d'),300,'at most the room depth');
 await app.advance(300);
 assert.equal(app.posts.at(-1).body.screen.positionCm.depth,300);
 assert.equal(app.posts.at(-1).body.screen.on,null);
 await app.press(node(),'ArrowUp',{shiftKey:true});
 assert.equal(app.run('strip().d'),295,'toward the wall with the keys');
});

test('the selected display has a depth tape measure and a typed depth',async()=>{
 const app=await harness();await app.advance(100);
 app.run('select("monitor")');
 const tag=key=>app.stage.querySelector('.handles [data-edit="'+key+'"]');
 assert.equal(tag('d').textContent,'15 cm');assert.match(tag('d').textContent,/^\d+ cm$/,'numbers only');
 assert.equal(app.stage.querySelectorAll('.handles [data-edit="x"]').length,1,'one left-right number');
 assert.equal(app.stage.querySelectorAll('.handles [data-handle="lamp-h"]').length,0,'the gap stays the display\'s own height number');
 const f=json(app,'frameOf(sceneGeometry())'),box={left:f.left,right:f.right,top:f.top,bottom:f.bottom};
 assert.ok(!overlaps(tagBox(tag('d')),box),'the depth number is not over the display');
 const line=app.stage.querySelector('.handles [data-dim="d"]');
 assert.ok(line,'a depth dimension');
 const outer=app.run('strip().x')>=0?1:-1,edge=outer>0?box.right:box.left;
 for(const [x] of pathPoints(line.getAttribute('d')))assert.ok(outer*(x-edge)>0,'the depth line stays outside the display');
 assert.equal(app.stage.querySelectorAll('.handles [data-dim="d-ext"]').length,2,'two extension lines');
 // A typed depth: kept on the desk, rounded to the grid.
 app.run('applyLabelEdit("d",45)');assert.equal(app.run('strip().d'),45);
 assert.equal(tag('d').textContent,'45 cm');
 app.run('applyLabelEdit("d",200)');assert.equal(app.run('strip().d'),70,'no deeper than the desk');
 assert.equal(app.run('environment.seat.d'),130+55,'the seat follows a typed depth');
 app.run('undo();undo()');
 assert.equal(app.run('strip().d'),15);
 // The strip that wraps the display shows no measures of its own.
 app.run('select("hue-monitor")');
 assert.equal(app.stage.querySelectorAll('.handles [data-edit]').length,0);
});

// The display's height handle: at its bottom-left corner, like a light's height handle in look.
const knobAt=node=>{const k=node.querySelector('.knob');return {x:+k.getAttribute('cx'),y:+k.getAttribute('cy')}};
test('the selected display has a height handle that changes the gap above the desk',async()=>{
 const app=await harness();await app.advance(100);
 assert.equal(app.stage.querySelector('[data-handle="mon-h"]'),null,'nothing selected: no handle');
 app.run('select("play-left")');assert.equal(app.stage.querySelector('[data-handle="mon-h"]'),null,'a light selected: no display handle');
 app.run('select("monitor")');
 const handle=()=>app.stage.querySelector('[data-handle="mon-h"]'),g=json(app,'sceneGeometry()');
 assert.ok(handle(),'a handle on the selected display');
 assert.equal(handle().querySelectorAll('.knob').length,1);
 assert.equal(handle().getAttribute('aria-label'),'Height');
 assert.match(handle().getAttribute('style'),/ns-resize/);
 const k=knobAt(handle()),size=knobAt(app.stage.querySelector('[data-handle="mon-size"]'));
 assert.ok(Math.abs(k.x-(g.cx-g.mw/2))<.01&&Math.abs(k.y-(g.cy+g.mh/2))<.01,'at the bottom-left corner of the display');
 assert.ok(Math.hypot(k.x-size.x,k.y-size.y)>g.mw/2,'far from the diagonal handle at the bottom-right');
 const gapTag=tagBox(app.stage.querySelector('.handles [data-edit="gap"]'));
 assert.ok(!(k.x>gapTag.left-14&&k.x<gapTag.right+14&&k.y>gapTag.top-14&&k.y<gapTag.bottom+14),'clear of the gap number');
 const leader=app.stage.querySelector('.handles .dim.leader');
 assert.ok(pathPoints(leader.getAttribute('d')).every(([x])=>x<k.x-7),'the gap leader stops short of the knob');
 // Two grid steps up raise the gap by 10 cm and save the screen height.
 const before=json(app,'({gap:monitorGap(),h:strip().h,seat:environment.seat})'),s=screenAt(app),kk=at(app,s.x,s.h,s.d).k;
 app.dispatch(handle(),'pointerdown',{clientX:k.x,clientY:k.y});
 app.dispatch(app.stage,'pointermove',{clientX:k.x,clientY:k.y-10*3.3*kk});
 assert.equal(app.run('monitorGap()'),before.gap+10);
 assert.equal(app.stage.querySelector('.handles [data-edit="gap"]').textContent,(before.gap+10)+' cm');
 app.dispatch(app.stage,'pointerup');await app.advance(300);
 assert.equal(app.run('strip().h'),before.h+10);
 assert.equal(app.posts.length,1,'one save');
 assert.equal(app.posts.at(-1).body.screen.positionCm.height,before.h+10,'the saved screen height');
 assert.equal(app.posts.at(-1).body.devices.find(r=>r.id==='hue-monitor').positionCm.height,before.h+10,'the strip that wraps it follows');
 assert.deepEqual(json(app,'environment.seat'),before.seat,'the seat keeps its height and place');
 assert.equal(app.run('selected'),'monitor');
 // The keys raise and lower it by 5 cm like a light.
 await app.press(app.stage.querySelector('[data-select="monitor"]'),'ArrowUp');assert.equal(app.run('strip().h'),before.h+15);
 await app.press(app.stage.querySelector('[data-select="monitor"]'),'ArrowDown');assert.equal(app.run('strip().h'),before.h+10);
 app.run('undo()');assert.equal(app.run('strip().h'),before.h+15,'undo steps back one key press at a time');
});

test('the display height handle stops at the tabletop, at 300 cm and at the floor without a desk',async()=>{
 const app=await harness();await app.advance(100);
 app.run('select("monitor")');
 const pull=async y=>{const k=knobAt(app.stage.querySelector('[data-handle="mon-h"]'));
  app.dispatch(app.stage.querySelector('[data-handle="mon-h"]'),'pointerdown',{clientX:k.x,clientY:k.y});
  app.dispatch(app.stage,'pointermove',{clientX:k.x,clientY:y});app.dispatch(app.stage,'pointerup');await app.advance(300)};
 await pull(-4000);
 assert.equal(app.run('strip().h'),300,'at most 300 cm');
 await pull(4000);
 assert.ok(app.run('monitorGap()')>=0&&app.run('monitorGap()')<5,'down to the tabletop, not into it: '+app.run('monitorGap()'));
 assert.equal(app.posts.at(-1).body.screen.positionCm.height,app.run('strip().h'));
 app.run('removeFurniture("desk");select("monitor")');
 await pull(4000);
 assert.equal(app.run('strip().h'),app.run('minimumHeight({form:"strip"})'),'on no desk: down to the lowest height above the floor');
 assert.ok(app.run('strip().h-monitorHalfCm()')>0,'the display stays above the floor');
});

test('the display diagonal handle still resizes it',async()=>{
 const app=await harness();await app.advance(100);
 app.run('select("monitor")');
 const handle=app.stage.querySelector('[data-handle="mon-size"]'),k=knobAt(handle),before=app.run('environment.inches');
 app.dispatch(handle,'pointerdown',{clientX:k.x,clientY:k.y});
 app.dispatch(app.stage,'pointermove',{clientX:k.x+80,clientY:k.y+45});app.dispatch(app.stage,'pointerup');await app.advance(300);
 assert.ok(app.run('environment.inches')>before,'a larger display: '+before+' to '+app.run('environment.inches'));
 assert.equal(app.posts.at(-1).body.screen.inches,app.run('environment.inches'));
});

// The tapes of a piece are anchored at its front: the height tape stands at the front-left
// corner, from the floor point at the front edge up to the tabletop there; the width tape runs
// along the front edge; their handles ride with them.
const frontOf=(app,x,h,d)=>at(app,x,h,d);
function pieceTapes(app,id){
 const p=json(app,'(p=>({x:p.x,width:p.width,height:p.height,back:pieceBack(p),front:pieceFront(p)}))('+(id==='desk'?'deskPiece()':'cabinetOf("'+id+'")')+')');
 return {p,x0:p.x-p.width/2,x1:p.x+p.width/2,T0:at(app,p.x-p.width/2,p.height,p.front),T1:at(app,p.x+p.width/2,p.height,p.front),F0:at(app,p.x-p.width/2,0,p.front)};
}
const dimPoints=(app,key)=>pathPoints(app.stage.querySelector('.handles [data-dim="'+key+'"]').getAttribute('d'));
for(const [name,make,id] of [['the desk',()=>canonical(saved()),'desk'],['a nightstand',()=>{const l=canonical(saved());l.furniture.push({id:'piece-0000abcd',kind:'cabinet',x:300,width:60,height:50,depth:10,deep:40});return l},'piece-0000abcd']]){
 test(name+' has its height and width tapes anchored at its front edge',async()=>{
  const app=await harness({layout:make()});await app.advance(100);
  app.run('select("'+id+'")');
  const t=pieceTapes(app,id),k=t.T0.k;
  assert.ok(t.p.front>t.p.back,'it has depth');
  // Height: from the floor point at the front edge to the tabletop there, left of the front-left corner.
  const hp=dimPoints(app,'height'),ys=hp.map(q=>q[1]),xs=hp.map(q=>q[0]);
  assert.ok(Math.abs(Math.max(...ys)-t.F0.y)<.5,'the bottom end is the floor at the front edge: '+Math.max(...ys)+' vs '+t.F0.y);
  assert.ok(Math.abs(Math.min(...ys)-t.T0.y)<.5,'the top end is the tabletop at the front edge: '+Math.min(...ys)+' vs '+t.T0.y);
  const hx=xs.at(-1);assert.ok(hx<t.T0.x,'it stands left of the corner');
  // Dotted connectors join both ends to the corner.
  const leader=app.stage.querySelector('.handles .dim.leader'),lp=pathPoints(leader.getAttribute('d'));
  assert.ok(lp.some(([x,y])=>Math.abs(x-t.T0.x)<.5&&Math.abs(y-t.T0.y)<.5)&&lp.some(([x,y])=>Math.abs(x-t.F0.x)<.5&&Math.abs(y-t.F0.y)<.5),'connectors end on the corner and its floor point');
  // Width: along the front edge, just in front of the tabletop.
  const wp=dimPoints(app,'width'),wx=wp.map(q=>q[0]),wy=wp.map(q=>q[1]);
  assert.ok(Math.abs(Math.min(...wx)-t.T0.x)<.5&&Math.abs(Math.max(...wx)-t.T1.x)<.5,'it spans the front edge');
  assert.ok(wy.every(y=>y>t.T0.y),'below the tabletop front edge, not across the tabletop');
  assert.ok(wy.every(y=>y<t.T0.y+60*k),'and close to it');
  // Handles ride with the tapes.
  const kn=h=>[...app.stage.querySelectorAll('[data-handle="'+h+'"]')].map(knobAt);
  const [hk]=kn(id==='desk'?'desk-h':'cab-h'),ws=kn(id==='desk'?'desk-w':'cab-w');
  assert.ok(Math.abs(hk.x-hx)<.5&&Math.abs(hk.y-t.T0.y)<.5,'the height handle is at the top of its tape');
  assert.equal(ws.length,2);
  assert.ok(Math.abs(ws[0].x-t.T0.x)<.5&&Math.abs(ws[1].x-t.T1.x)<.5&&ws.every(q=>Math.abs(q.y-(Math.min(...wy)+Math.max(...wy))/2)<.5),'the width handles are on the ends of the width tape');
  const deep=knobAt(app.stage.querySelector('[data-handle="'+(id==='desk'?'desk-deep':'cab-deep')+'"]'));
  assert.ok(ws.every(q=>Math.hypot(q.x-deep.x,q.y-deep.y)>=20),'clear of the depth handle at the front-right corner');
 });
 test(name+' resizes by the handles at its front',async()=>{
  const app=await harness({layout:make()});await app.advance(100);
  app.run('select("'+id+'")');
  const t=pieceTapes(app,id),k=t.T0.k,hName=id==='desk'?'desk-h':'cab-h',wName=id==='desk'?'desk-w':'cab-w';
  const drag=(node,from,to)=>{app.dispatch(node,'pointerdown',{clientX:from.x,clientY:from.y});app.dispatch(app.stage,'pointermove',{clientX:to.x,clientY:to.y});app.dispatch(app.stage,'pointerup')};
  const read=()=>json(app,'(p=>({w:p.width,h:p.height}))('+(id==='desk'?'deskPiece()':'cabinetOf("'+id+'")')+')');
  const h0=read().h,w0=read().w;
  const hh=app.stage.querySelector('[data-handle="'+hName+'"]'),hk=knobAt(hh);
  drag(hh,hk,{x:hk.x,y:hk.y-10*3.3*k});await app.advance(300);
  assert.equal(read().h,h0+10,'two steps up raise the top by 10 cm at the front edge');
  const t2=pieceTapes(app,id),right=[...app.stage.querySelectorAll('[data-handle="'+wName+'"]')][1],rk=knobAt(right);
  drag(right,rk,{x:rk.x+10*3.3*t2.T0.k,y:rk.y});await app.advance(300);
  assert.equal(read().w,w0+20,'10 cm out of the right corner widens it by 20 cm about its middle');
 });
}

test('a piece away from the wall shows its depth from the wall to its back edge, editable',async()=>{
 const app=await harness();await app.advance(100);
 app.run('select("desk")');
 assert.equal(app.stage.querySelector('.handles [data-edit="depth"]'),null,'at the wall: no depth tape');
 app.run('environment.deskDepth=20;render()');
 const tag=app.stage.querySelector('.handles [data-edit="depth"]');
 assert.ok(tag,'a depth number');assert.equal(tag.textContent,'20 cm');
 const line=dimPoints(app,'d'),back=at(app,0,0,20);
 assert.ok(Math.abs(Math.max(...line.map(q=>q[1]))-back.y)<1.5,'it ends at the floor row of the back edge');
  const box=json(app,'(p=>({left:Math.min(...[-1,1].map(s=>camera.at(p.x+s*p.width/2,0,pieceFront(p)).x)),right:Math.max(...[-1,1].map(s=>camera.at(p.x+s*p.width/2,0,pieceFront(p)).x))}))(deskPiece())');
 assert.ok(line.every(([x])=>x>box.right||x<box.left),'the depth line stays outside the desk, front legs included');
 app.run('applyLabelEdit("depth",40)');
 assert.equal(app.run('environment.deskDepth'),40);
 assert.equal(app.run('strip().d'),40,'the display on it is kept on the desk');
 app.run('applyLabelEdit("depth",900)');
 assert.equal(app.run('environment.deskDepth'),230,'the front edge stays in the room');
});

test('a nightstand shows its left-right tape on the floor at its front, ending on its floor point',async()=>{
 const layout=canonical(saved());layout.furniture.push({id:'piece-0000abcd',kind:'cabinet',x:300,width:60,height:50,depth:10,deep:40});
 const app=await harness({layout});await app.advance(100);
 app.run('select("piece-0000abcd")');
 const c=json(app,'cabinetOf("piece-0000abcd")'),front=50,foot=at(app,c.x,0,front),axis=at(app,app.run('strip().x'),0,front);
 const xs=dimPoints(app,'x').map(q=>q[0]);
 assert.ok(xs.some(x=>Math.abs(x-foot.x)<.5),'it ends under the middle of the front edge');
 assert.ok(xs.some(x=>Math.abs(x-axis.x)<.5),'and starts at the screen axis at that depth');
 assert.ok(Math.max(...dimPoints(app,'x').map(q=>q[1]))>foot.y,'on the floor row of the front edge, a little below it');
 assert.equal(app.stage.querySelector('.handles [data-edit="x"]').textContent,Math.abs(c.x-app.run('strip().x'))+' cm');
 app.run('applyLabelEdit("depth",30)');
 assert.equal(app.run('cabinetOf("piece-0000abcd").depth'),30);
});

test('a resize handle keeps the viewport of the moment it was pressed',async()=>{
 const layout=canonical(saved());layout.furniture.push({id:'piece-0000abcd',kind:'cabinet',x:400,width:120,height:50,depth:230,deep:40});
 const app=await harness({layout});await app.advance(100);
 app.run('select("piece-0000abcd");setView(wholeView(),true)');await app.advance(100);
 const t=pieceTapes(app,'piece-0000abcd'),right=[...app.stage.querySelectorAll('[data-handle="cab-w"]')][1],rk=knobAt(right);
 const before=viewBox(app),w0=app.run('cabinetOf("piece-0000abcd").width');
 // Widening the cabinet whose right edge sets the room box must not change the mapping of the drag.
 app.dispatch(right,'pointerdown',{clientX:rk.x,clientY:rk.y});
 app.dispatch(app.stage,'pointermove',{clientX:rk.x+10*3.3*t.T0.k,clientY:rk.y});
 const widened=app.run('cabinetOf("piece-0000abcd").width');
 assert.ok(widened>w0,'the first move widens it');
 assert.deepEqual(viewBox(app),before,'the viewport did not move with the first redraw');
 // The pointer only moves down: the cabinet keeps its width.
 app.dispatch(app.stage,'pointermove',{clientX:rk.x+10*3.3*t.T0.k,clientY:rk.y+20});
 assert.equal(app.run('cabinetOf("piece-0000abcd").width'),widened);
 app.dispatch(app.stage,'pointerup');await app.advance(300);
 assert.notDeepEqual(viewBox(app),before,'the viewport follows once the drag has ended');
});

test('enlarging the display near the tabletop keeps its bottom above the desk',async()=>{
 const app=await harness();await app.advance(100);
 app.run('select("monitor")');
 assert.ok(app.run('monitorGap()')<10,'it starts near the tabletop');
 const handle=app.stage.querySelector('[data-handle="mon-size"]'),k=knobAt(handle),g=json(app,'sceneGeometry()');
 // Out to a 55 inch diagonal.
 const wcm=55*2.54*16/Math.hypot(16,9),x=g.cx+wcm*3.3*g.k/2;
 app.dispatch(handle,'pointerdown',{clientX:k.x,clientY:k.y});
 app.dispatch(app.stage,'pointermove',{clientX:x,clientY:k.y});app.dispatch(app.stage,'pointerup');await app.advance(300);
 assert.equal(app.run('environment.inches'),55);
 assert.ok(app.run('monitorGap()')>=0,'its lower edge is not below the tabletop: gap '+app.run('monitorGap()'));
 assert.equal(app.posts.at(-1).body.screen.positionCm.height,app.run('strip().h'));
 assert.ok(app.run('strip().h')>110,'it rose with its size');
});

test('the diagonal handle measures from the display centre of the press, even when the tabletop lifts it',async()=>{
 const app=await harness();await app.advance(100);
 app.run('select("monitor")');
 const handle=app.stage.querySelector('[data-handle="mon-size"]'),k=knobAt(handle),g=json(app,'sceneGeometry()');
 assert.equal(app.run('environment.inches'),32);assert.equal(app.run('strip().h'),110);
 // The corner of a 42 inch display about the centre it has now.
 const w=42*2.54*16/Math.hypot(16,9)*3.3*g.k,corner={x:g.cx+w/2,y:g.cy+w*9/16/2};
 app.dispatch(handle,'pointerdown',{clientX:k.x,clientY:k.y});
 app.dispatch(app.stage,'pointermove',{clientX:corner.x,clientY:corner.y});
 assert.equal(app.run('environment.inches'),42);
 assert.equal(app.run('strip().h'),115,'the tabletop lifted the centre to clear it');
 // The pointer stays level and moves slightly in: the size does not creep up from the lifted centre.
 app.dispatch(app.stage,'pointermove',{clientX:corner.x-3,clientY:corner.y});
 assert.equal(app.run('environment.inches'),42);
 app.dispatch(app.stage,'pointermove',{clientX:corner.x-6,clientY:corner.y});
 assert.equal(app.run('environment.inches'),42);
 // Back to a smaller size: the centre is not left lifted.
 app.dispatch(app.stage,'pointermove',{clientX:g.cx+10,clientY:g.cy+10});
 assert.equal(app.run('environment.inches'),19);
 assert.equal(app.run('strip().h'),110,'the lift follows the size');
 app.dispatch(app.stage,'pointerup');await app.advance(300);
 assert.ok(app.run('monitorGap()')>=0);
});

test('the diagonal handle grows a display that is already larger than 55 inches',async()=>{
 const app=await harness();await app.advance(100);
 app.run('select("monitor");changeField("inches",65)');
 assert.equal(app.run('environment.inches'),65);
 const handle=app.stage.querySelector('[data-handle="mon-size"]'),k=knobAt(handle),centre=json(app,'(({cx,cy})=>({cx,cy}))(sceneGeometry())');
 // Outward by a little: it grows from 65 and does not drop to 55.
 app.dispatch(handle,'pointerdown',{clientX:k.x,clientY:k.y});
 app.dispatch(app.stage,'pointermove',{clientX:k.x+30,clientY:k.y+17});
 assert.ok(app.run('environment.inches')>65,'it grew: '+app.run('environment.inches'));
 // Far out: the range of the size field, not 55.
 app.dispatch(app.stage,'pointermove',{clientX:k.x+4000,clientY:k.y+2250});
 assert.equal(app.run('environment.inches'),app.run('DISPLAY_INCHES[1]'),'up to the largest size');
 app.dispatch(app.stage,'pointermove',{clientX:centre.cx,clientY:centre.cy});
 assert.equal(app.run('environment.inches'),app.run('DISPLAY_INCHES[0]'),'down to the smallest');
 app.dispatch(app.stage,'pointerup');
});

test('the monitor gap is measured at the screen depth',async()=>{
 const app=await harness();await app.advance(100);
 app.run('select("monitor")');
 const gap=app.stage.querySelector('.handles [data-dim="gap"]'),s=json(app,'environment.screen');
 assert.ok(gap,'a gap dimension');
 const ys=pathPoints(gap.getAttribute('d')).map(p=>p[1]),top=at(app,s.x,85,s.d).y;
 assert.ok(ys.some(y=>Math.abs(y-top)<.01),'from the desk top at the screen depth, not at the desk back edge');
});

test('only a Play standing on the desk rides it: not one on the wall behind it, on the floor under it or high above it',async()=>{
 const layout=flat();
 const row=id=>layout.devices.find(r=>r.id===id).positionCm;
 Object.assign(row('play-left'),{height:100,depth:0});// on the wall behind the desk's back edge
 Object.assign(row('play-center'),{height:5,depth:30});// on the floor under the desk
 Object.assign(row('play-right'),{height:120,depth:30});// more than 30 cm above the 85 cm top
 const app=await harness({layout});await app.advance(1000);
 const before=json(app,'lamps.filter(l=>l.form==="bar").map(({id,x,h,d})=>({id,x,h,d}))');
 await dragFrom(app,app.stage.querySelector('.desk-group .desk-top'),at(app,0,85,70),at(app,30,85,90));
 assert.deepEqual(json(app,'[environment.deskX,environment.deskDepth]'),[30,20],'the desk moved');
 assert.deepEqual(json(app,'lamps.filter(l=>l.form==="bar").map(({id,x,h,d})=>({id,x,h,d}))'),before,'none of them rides');
 // A Play on the top, in front of the back edge, still rides.
 app.run('Object.assign(lamps.find(l=>l.id==="play-right"),{x:30,h:90,d:40});render()');
 await app.press(app.stage.querySelector('[data-select="desk"]'),'ArrowDown',{shiftKey:true});
 assert.equal(lampAt(app,'play-right').d,45);
});

test('an edited left-right number keeps the side of the screen axis',async()=>{
 const app=await harness({layout:flat()});await app.advance(1000);
 app.run('select("play-left")');
 const label=app.stage.querySelector('.handles [data-edit="x"]');
 assert.equal(label.textContent,'30 cm');assert.equal(label.dataset.value,'30','the editor opens with the number shown');
 app.run('applyLabelEdit("x",50)');assert.equal(lampAt(app,'play-left').x,-50,'still left of the axis');
 app.run('select("play-right")');app.run('applyLabelEdit("x",50)');assert.equal(lampAt(app,'play-right').x,50,'still right of it');
});

test('the display and a nightstand show their left-right distance without a sign',async()=>{
 const layout=flat();layout.furniture.push({id:'piece-0000abcd',kind:'cabinet',x:300,width:60,height:50,depth:0,deep:40});
 const app=await harness({layout});await app.advance(1000);
 const label=()=>app.stage.querySelector('.handles [data-edit="x"]');
 // The display: its distance from the room axis, the side kept on an edit.
 app.run('select("monitor");strip().x=-40;render()');
 assert.equal(label().textContent,'40 cm');assert.equal(label().dataset.value,'40','the editor opens with the number shown');
 app.run('applyLabelEdit("x",50)');assert.equal(app.run('strip().x'),-50,'still left of the room axis');
 app.run('strip().x=20;render()');assert.equal(label().textContent,'20 cm');
 app.run('applyLabelEdit("x",30)');assert.equal(app.run('strip().x'),30,'still right of it');
 // A nightstand: its distance from the screen axis, like a light.
 app.run('strip().x=-50;select("piece-0000abcd");render()');
 assert.equal(label().textContent,'250 cm');assert.equal(label().dataset.value,'250');
 app.run('applyLabelEdit("x",230)');assert.equal(app.run('cabinetOf("piece-0000abcd").x'),180,'still right of the screen axis');
 app.run('cabinetOf("piece-0000abcd").x=-200;render()');
 assert.equal(label().textContent,'150 cm');
 app.run('applyLabelEdit("x",-160)');assert.equal(app.run('cabinetOf("piece-0000abcd").x'),-210,'still left of it; a typed sign is read as a distance');
});

// ------------------------------------------------------------------ X-ray --
// play-right under the desk top, 10 cm from the wall (room x 50, behind the desk's front edge).
function hiddenPlay(){
 const layout=flat();
 Object.assign(layout.devices.find(r=>r.id==='play-right').positionCm,{x:150,height:70,depth:10});
 return layout;
}
const inside=(pt,poly)=>{let c=false;for(let i=0,j=poly.length-1;i<poly.length;j=i++){const [xi,yi]=poly[i],[xj,yj]=poly[j];if((yi>pt[1])!==(yj>pt[1])&&pt[0]<(xj-xi)*(pt[1]-yi)/(yj-yi)+xi)c=!c}return c};

test('a light behind the desk front is drawn again as a see-through ghost',async()=>{
 let answer=liveOk({lamps:{'play-right':lit([[255,0,0]])}});
 const app=await harness({layout:hiddenPlay(),live:()=>answer,syncBox:syncingBox()});await app.advance(1000);
 const lamp=app.lamp('play-right'),desk=app.$('.desk-group');
 assert.ok(docIndex(app,lamp)<docIndex(app,desk),'the desk is drawn over the Play under its top');
 const o=json(app,'occlusion(lamps.find(l=>l.id==="play-right"))');
 assert.equal(o.hidden,1,'seen from above, the top and the front edge hide the whole Play');
 const side=json(app,'occlusion(lamps.find(l=>l.id==="govee-left"))');
 assert.ok(side.hidden>0&&side.hidden<1,'the front leg hides part of a floor lamp at the desk corner: '+side.hidden);
 assert.ok(app.stage.querySelector('[data-ghost="govee-left"]'),'a partly hidden light has a ghost too');
 const corner=at(app,-80,85,70);
 assert.ok(o.polygons.some(p=>p.some(([x,y])=>Math.abs(x-corner.x)<.01&&Math.abs(y-corner.y)<.01)),'the desk top as drawn covers it');
 const middle=at(app,50,70,10);
 assert.ok(o.polygons.some(p=>inside([middle.x,middle.y+3],p)),'the desk front covers the lower half of its body');
 const ghost=app.stage.querySelector('[data-ghost="play-right"]');
 assert.ok(ghost,'a ghost');
 assert.ok(docIndex(app,ghost)>docIndex(app,desk),'drawn over the desk');
 assert.ok(docIndex(app,ghost)<docIndex(app,app.$('#light-marks')),'under the marks and labels');
 const clip=/^url\(#(.+)\)$/.exec(ghost.getAttribute('clip-path'))[1],shape=app.stage.querySelector('[id="'+clip+'"]');
 assert.equal(shape.localName,'clipPath','clipped');
 assert.equal(shape.querySelectorAll('polygon').length,o.polygons.length,'to the covering polygons');
 const body=ghost.querySelector('.xray-body');
 assert.ok(Math.abs(+body.getAttribute('opacity')-.55)<.01,'see-through');
 assert.equal(body.getAttribute('transform'),lamp.getAttribute('transform'),'where the light is drawn');
 assert.ok(body.querySelector('.lens-off')&&body.querySelector('[data-beam]'),'the light drawn again');
 assert.equal(body.querySelector('.render-wash'),null,'without its wall light');
 assert.equal(ghost.querySelector('[id]:not(clipPath)'),null,'no repeated ids');
 assert.equal(ghost.hasAttribute('tabindex'),false,'the light itself keeps the focus');
 const outline=()=>ghost.querySelector('.xray-outline').getAttribute('stroke');
 assert.equal(outline(),'#ff0000','an outline in its colour');
 answer=liveOk({lamps:{'play-right':lit([[0,128,0]])}});await app.advance(200);
 assert.equal(app.stage.querySelector('[data-ghost="play-right"]'),ghost,'not rebuilt');
 assert.equal(outline(),'#00ff00','the outline follows the live colour');
 assert.equal(body.querySelector('[data-beam]').style.getPropertyValue('--beam'),'#00ff00','so does the light');
});

test('a fully visible light has no ghost',async()=>{
 const layout=hiddenPlay();
 Object.assign(layout.devices.find(r=>r.id==='play-center').positionCm,{height:90,depth:40});// on the desk top
 const app=await harness({layout});await app.advance(1000);
 for(const id of ['play-left','play-center'])assert.equal(json(app,'occlusion(lamps.find(l=>l.id==="'+id+'"))').hidden,0,id);
 assert.equal(app.stage.querySelector('[data-ghost="play-left"]'),null,'a Play in front of the wall, clear of the desk');
 assert.equal(app.stage.querySelector('[data-ghost="play-center"]'),null,'a Play standing on the desk top is drawn after it');
 assert.ok(docIndex(app,app.lamp('play-center'))>docIndex(app,app.$('.desk-group')));
 assert.ok(app.stage.querySelector('[data-ghost="play-right"]'));
});

test('dragging the ghost moves the light',async()=>{
 const app=await harness({layout:hiddenPlay()});await app.advance(1000);
 const ghost=app.stage.querySelector('[data-ghost="play-right"]');
 await dragFrom(app,ghost.querySelector('.hit'),at(app,50,70,10),at(app,60,70,40),4);
 assert.equal(app.run('selected'),'play-right');
 assert.deepEqual(lampAt(app,'play-right'),{x:60,h:70,d:40});
 await app.advance(300);
 assert.equal(app.posts.length,1,'one save');
 assert.deepEqual(app.posts[0].body.devices.find(r=>r.id==='play-right').positionCm,{x:160,height:70,depth:40});
 app.run('undo()');
 assert.deepEqual(lampAt(app,'play-right'),{x:50,h:70,d:10},'one undo');
 assert.equal(app.run('past.length'),0);
});

test('a light in front of the desk takes a press over a ghost behind it',async()=>{
 // play-right under the desk top has a ghost over the desk; play-left stands in front of the
 // desk, over part of that ghost.
 const layout=hiddenPlay();
 Object.assign(layout.devices.find(r=>r.id==='play-left').positionCm,{x:175,height:85,depth:75});
 const app=await harness({layout});await app.advance(1000);
 const ghost=app.stage.querySelector('[data-ghost="play-right"]');assert.ok(ghost,'a ghost');
 assert.ok(docIndex(app,app.lamp('play-left'))>docIndex(app,app.$('.desk-group')),'play-left is drawn over the desk');
 const front=json(app,'lampFrame(lamps.find(l=>l.id==="play-left"))'),back=json(app,'lampFrame(lamps.find(l=>l.id==="play-right"))');
 const polygons=json(app,'occlusion(lamps.find(l=>l.id==="play-right")).polygons');
 const both={x:(front.left+back.right)/2,y:back.y},alone={x:(back.left+front.left)/2,y:back.y};
 assert.ok(both.x>front.left&&both.x<back.right&&alone.x<front.left&&alone.x>back.left,'the lights overlap');
 for(const q of [both,alone])assert.ok(polygons.some(poly=>inside([q.x,q.y],poly)),'the desk hides the ghost there');
 const press=async q=>{app.run('deselect()');await app.advance(100);app.dispatch(app.stage.querySelector('[data-ghost="play-right"] .hit'),'pointerdown',{clientX:q.x,clientY:q.y});const chosen=app.run('selected');app.dispatch(app.stage,'pointerup');await app.settle();return chosen};
 assert.equal(await press(both),'play-left','the light in front wins where it covers the ghost');
 assert.equal(await press(alone),'play-right','where only the desk covers it the ghost still takes the press');
 assert.deepEqual(lampAt(app,'play-right'),{x:50,h:70,d:10},'nothing moved');
});

test('the ghost follows selection dimming',async()=>{
 const app=await harness({layout:hiddenPlay()});await app.advance(1000);
 const ghost=()=>app.stage.querySelector('[data-ghost="play-right"]');
 app.run('select("play-left")');await app.advance(100);
 assert.equal(+ghost().style.opacity,.22,'dimmed with its light');
 assert.equal(+app.lamp('play-right').style.opacity,.22);
 app.run('select("play-right")');await app.advance(100);
 assert.equal(+ghost().style.opacity,1);
 assert.ok(ghost().classList.contains('chosen'),'the chosen light shows its selection outline over the desk');
 assert.ok(ghost().querySelector('.xray-select .outline'),'at full strength');
 app.run('deselect()');await app.advance(100);
 app.dispatch(ghost().querySelector('.hit'),'pointerdown',{clientX:at(app,50,70,10).x,clientY:at(app,50,70,10).y});
 assert.ok(ghost().classList.contains('chosen')&&app.lamp('play-right').classList.contains('chosen'),'a press on the ghost chooses the light');
 app.dispatch(app.stage,'pointerup');await app.settle();
 app.run('cal={mode:"test",lamp:"play-right",reference:"play-left"};paintCalibration()');
 assert.ok(ghost().classList.contains('cal-keep'),'calibration keeps it lit with its light');
});

test('on the desk top, a light behind the monitor or the Sync Box is drawn before it and shows through',async()=>{
 const layout=canonical(saved());// the screen 15 cm from the wall, the Sync Box mid-desk (35 cm)
 Object.assign(layout.devices.find(r=>r.id==='play-center').positionCm,{x:100,height:110,depth:5});// behind the screen
 Object.assign(layout.devices.find(r=>r.id==='play-right').positionCm,{x:130,height:85,depth:20});// behind the Sync Box
 const app=await harness({layout});await app.advance(1000);
 assert.equal(json(app,'[environment.screen.d,boxDepth(),boxX()]').join(),'15,35,30');
 for(const [id,cover] of [['play-center','.monitor-group'],['play-right','.box-group']]){
  assert.ok(docIndex(app,app.lamp(id))<docIndex(app,app.$(cover)),id+' is drawn before '+cover);
  assert.ok(json(app,'occlusion(lamps.find(l=>l.id==="'+id+'"))').hidden>0,id+' is hidden by it');
  assert.ok(app.stage.querySelector('[data-ghost="'+id+'"]'),id+' has a ghost');
 }
 assert.ok(docIndex(app,app.$('.desk-group'))<docIndex(app,app.lamp('play-center')),'the desk is still under them');
 assert.ok(docIndex(app,app.lamp('hue-monitor'))>docIndex(app,app.$('.monitor-group')),'the strip still wraps the monitor');
});

test('the desk\'s back legs stay behind a light standing in front of them',async()=>{
 const layout=canonical(saved());// the Govees at the desk corners, 30 cm from the wall
 Object.assign(layout.devices.find(r=>r.id==='govee-left').positionCm,{x:27});// room x -73, in front of the left back leg
 const app=await harness({layout});await app.advance(1000);
 const back=app.$('.desk-back'),lamp=app.lamp('govee-left');
 assert.ok(back,'the back legs and the crossbar are drawn on their own');
 assert.equal(back.dataset.select,'desk','a press on them chooses the desk');
 assert.ok(docIndex(app,back)<docIndex(app,lamp),'before the floor lamp in front of them');
 assert.ok(docIndex(app,lamp)<docIndex(app,app.$('.desk-group')),'the top and the front legs after it');
 // The back parts as drawn and the front parts (front legs, top, edge), on the screen.
 const parts=json(app,'(s=>({back:[...s.legs.flatMap(l=>[wallCover(s.back,l),wallCover(s.back,l.foot)]),wallCover(s.back,s.bar)],front:[...s.legs.flatMap(l=>[wallCover(s.front,l),wallCover(s.front,l.foot)]),roomCover(s.top),wallCover(s.d1,s.edge)]}))(deskShape(wallGeometry()))');
 for(const id of ['govee-left','govee-right']){
  const o=json(app,'occlusion(lamps.find(l=>l.id==="'+id+'"))'),pts=json(app,'lampSamples(lamps.find(l=>l.id==="'+id+'"))');
  const same=(p,q)=>JSON.stringify(p)===JSON.stringify(q);
  assert.ok(!o.polygons.some(p=>parts.back.some(q=>same(p,q))),id+': the back legs hide nothing of it');
  const behindFront=pts.filter(p=>parts.front.some(q=>inside(p,q))).length/pts.length;
  assert.ok(Math.abs(o.hidden-behindFront)<.01,id+': hidden only where the top and the front legs cover it ('+o.hidden+' vs '+behindFront+')');
  assert.equal(!!app.stage.querySelector('[data-ghost="'+id+'"]'),behindFront>0,id+': a ghost only when something hides it');
 }
 // Under the top, behind the front legs, a light is still hidden by them.
 app.run('Object.assign(lamps.find(l=>l.id==="govee-left"),{x:-60,d:50});render()');
 assert.ok(json(app,'occlusion(lamps.find(l=>l.id==="govee-left"))').hidden>0,'the top and the front legs hide a light under the desk');
});

// ---------------------------------------------------------- pan and zoom --
const viewBox=app=>{const [x,y,w,h]=app.stage.getAttribute('viewBox').split(' ').map(Number);return {x,y,w,h}};
const zoom=app=>app.run('stageView.z');
const inView=(box,x,y)=>x>=box.x-1e-6&&x<=box.x+box.w+1e-6&&y>=box.y-1e-6&&y<=box.y+box.h+1e-6;
// The whole room: the floor to its front (300 cm deep) across its width and the wall to the ceiling.
function roomCorners(app){return [at(app,-300,0,300),at(app,300,0,300),at(app,-300,300,0),at(app,300,300,0),at(app,-300,300,300),at(app,300,300,300)]}

test('every handle of a piece at the room edge can be brought into view on a narrow stage',async()=>{
 // The widest nightstand at the right edge of the room, at the front: its front-right
 // corner reaches past the room's side wall.
 const layout=canonical(saved());
 layout.furniture=[...layout.furniture,{id:'piece-0000abcd',kind:'cabinet',x:400,width:300,height:80,depth:220,deep:80}];
 const app=await harness({layout});
 app.stage.getBoundingClientRect=()=>({left:0,top:0,right:390,bottom:800,width:390,height:800});
 await app.advance(1000);
 app.run('select("piece-0000abcd")');await app.advance(300);
 const knobs=()=>[...app.stage.querySelectorAll('.handles [data-handle] .knob')].map(n=>({handle:n.parentNode.dataset.handle,x:+n.getAttribute('cx'),y:+n.getAttribute('cy')}));
 assert.ok(knobs().some(k=>k.handle==='cab-deep'),'the depth handle at the front-right corner');
 // A view stays inside the room box, so a handle in it can be panned to at any zoom.
 const room=json(app,'roomBox()');
 for(const k of knobs())assert.ok(inView(room,k.x,k.y),k.handle+' at '+k.x+' '+k.y+' is inside the room box');
 for(const z of [1,4]){
  for(const k of knobs()){
   app.run('setView({z:'+z+',cx:'+k.x+',cy:'+k.y+'},true)');await app.advance(50);
   assert.ok(inView(viewBox(app),k.x,k.y),k.handle+' in view at '+z+'x');
  }
 }
});

test('the page opens zoomed on the desk',async()=>{
 const app=await harness();await app.advance(1000);
 const box=viewBox(app),g=json(app,'sceneGeometry()');
 assert.ok(zoom(app)>1&&zoom(app)<=4,'zoomed in: '+zoom(app));
 assert.ok(inView(box,g.left,g.top)&&inView(box,g.left+g.w,g.top),'the whole desk top is in view');
 assert.ok(inView(box,g.cx-g.mw/2,g.cy-g.mh/2)&&inView(box,g.cx+g.mw/2,g.cy+g.mh/2),'so is the display');
 assert.ok(roomCorners(app).some(p=>!inView(box,p.x,p.y)),'not the whole room');
});

test('Zoom in, Zoom out and Show the whole room buttons',async()=>{
 const app=await harness();await app.advance(1000);
 const [zin,zout,whole]=['#zoom-in','#zoom-out','#zoom-whole'].map(s=>app.$(s));
 app.run('annotateTooltips()');
 assert.deepEqual([zin,zout,whole].map(b=>[b.getAttribute('aria-label'),b.dataset.tooltip]),[['Zoom in','Zoom in'],['Zoom out','Zoom out'],['Show the whole room','Show the whole room']]);
 assert.ok(zin.closest('.zoom'),'one group');
 const z0=zoom(app),c0=json(app,'[stageView.cx,stageView.cy]');
 await app.click(zin);await app.advance(80);
 assert.ok(zoom(app)>z0&&zoom(app)<Math.min(4,z0*1.4),'it animates');
 await app.advance(300);
 assert.ok(Math.abs(zoom(app)-Math.min(4,z0*1.4))<1e-9,'one step is x1.4');
 await app.click(whole);await app.advance(300);
 assert.equal(zoom(app),1,'the whole room');
 const box=viewBox(app);
 for(const p of roomCorners(app))assert.ok(inView(box,p.x,p.y),'the whole room is in view: '+JSON.stringify(p));
 assert.equal(zout.disabled,true,'no zoom out at 1x');assert.equal(zin.disabled,false);
 await app.click(whole);await app.advance(300);
 assert.ok(Math.abs(zoom(app)-z0)<1e-9,'and back to the desk');
 assert.deepEqual(json(app,'[stageView.cx,stageView.cy]').map(v=>+v.toFixed(6)),c0.map(v=>+v.toFixed(6)));
 for(let i=0;i<6;i++){await app.click(zin);await app.advance(300)}
 assert.equal(zoom(app),4,'up to 4x');assert.equal(zin.disabled,true,'no zoom in at 4x');assert.equal(zout.disabled,false);
 await app.click(zout);await app.advance(300);
 assert.ok(Math.abs(zoom(app)-4/1.4)<1e-9,'one step out');
 // Two quick presses zoom twice.
 await app.click(whole);await app.advance(300);
 await app.click(zin);await app.advance(50);await app.click(zin);await app.advance(300);
 assert.ok(Math.abs(zoom(app)-1.96)<1e-9,'two quick steps: '+zoom(app));
 await app.click(zin);await app.advance(300);await app.click(zin);await app.advance(300);await app.click(zin);await app.advance(300);await app.click(zin);await app.advance(300);
 await app.click(zout);await app.advance(300);
 // Zooming steps around the view centre.
 const c=json(app,'[stageView.cx,stageView.cy]');await app.click(zout);await app.advance(300);
 assert.deepEqual(json(app,'[stageView.cx,stageView.cy]').map(v=>+v.toFixed(6)),c.map(v=>+v.toFixed(6)));
 const still=await harness({reducedMotion:true});await still.advance(1000);
 const s0=zoom(still);await still.click(still.$('#zoom-in'));
 assert.ok(Math.abs(zoom(still)-Math.min(4,s0*1.4))<1e-9,'at once with reduced motion');
});

test('a high-resolution mouse step zooms and a trackpad scroll keeps panning',async()=>{
 const app=await harness();await app.advance(1000);
 const v=viewBox(app),p={x:v.x+v.w/2,y:v.y+v.h/2},wheel=(dx,dy)=>app.dispatch(app.stage,'wheel',{clientX:p.x,clientY:p.y,deltaX:dx,deltaY:dy,deltaMode:0});
 const z0=zoom(app);
 wheel(0,-60);await app.advance(400);
 assert.ok(zoom(app)>z0,'a 60 px step of a high-resolution mouse zooms in: '+zoom(app));
 const z1=zoom(app);
 wheel(0,60);await app.advance(400);
 assert.ok(zoom(app)<z1,'and out');
 app.run('zoomAt({x:500,y:400},2)');await app.advance(400);
 // A two-finger scroll starts small; it pans all through, also once its steps grow.
 const z2=zoom(app),c=json(app,'[stageView.cx,stageView.cy]');
 for(const dy of [2,8,30,120,120,60,20]){wheel(0,dy);await app.advance(16)}
 assert.equal(zoom(app),z2,'the scroll keeps the zoom');
 assert.notDeepEqual(json(app,'[stageView.cx,stageView.cy]'),c,'and pans');
 // After a pause the next mouse step zooms again.
 await app.advance(400);wheel(0,-60);await app.advance(400);
 assert.ok(zoom(app)>z2,'a later mouse step zooms');
});

test('the wheel zooms around the pointer between 1x and 4x',async()=>{
 const app=await harness();await app.advance(1000);
 const z0=zoom(app),before=viewBox(app),p={x:before.x+before.w*.3,y:before.y+before.h*.6};
 const e=app.dispatch(app.stage,'wheel',{clientX:p.x,clientY:p.y,deltaX:0,deltaY:-100,deltaMode:0});await app.advance(40);
 assert.equal(e.defaultPrevented,true,'the page does not scroll');
 assert.ok(zoom(app)>z0,'a wheel step up zooms in');
 const after=viewBox(app);
 assert.ok(Math.abs((p.x-after.x)/after.w-.3)<1e-6&&Math.abs((p.y-after.y)/after.h-.6)<1e-6,'the point under the pointer stays under it');
 for(let i=0;i<40;i++)app.dispatch(app.stage,'wheel',{clientX:p.x,clientY:p.y,deltaX:0,deltaY:-100,deltaMode:0});await app.advance(40);
 assert.equal(zoom(app),4,'at most 4x');
 for(let i=0;i<80;i++)app.dispatch(app.stage,'wheel',{clientX:p.x,clientY:p.y,deltaX:0,deltaY:3,deltaMode:1});await app.advance(40);
 assert.equal(zoom(app),1,'at least 1x');
 const box=viewBox(app);for(const q of roomCorners(app))assert.ok(inView(box,q.x,q.y),'the whole room');
 // A trackpad pinch (ctrl + wheel) zooms too; a two-finger scroll pans.
 app.dispatch(app.stage,'wheel',{clientX:p.x,clientY:p.y,deltaX:0,deltaY:-40,ctrlKey:true});await app.advance(40);
 const z1=zoom(app);assert.ok(z1>1.5,'pinch zooms in: '+z1);
 const c=json(app,'[stageView.cx,stageView.cy]');
 app.dispatch(app.stage,'wheel',{clientX:p.x,clientY:p.y,deltaX:12.5,deltaY:-7.5,deltaMode:0});await app.advance(40);
 assert.equal(zoom(app),z1,'a scroll keeps the zoom');
 assert.deepEqual(json(app,'[stageView.cx,stageView.cy]').map(v=>+v.toFixed(6)),[c[0]+12.5,c[1]-7.5].map(v=>+v.toFixed(6)),'and pans');
 // Two fingers on a touch screen pinch around their middle.
 const z2=zoom(app),v2=viewBox(app),m={x:v2.x+v2.w/2,y:v2.y+v2.h/2};
 app.dispatch(app.stage,'pointerdown',{pointerId:7,pointerType:'touch',clientX:m.x-50,clientY:m.y});
 app.dispatch(app.stage,'pointerdown',{pointerId:8,pointerType:'touch',clientX:m.x+50,clientY:m.y});
 app.dispatch(app.stage,'pointermove',{pointerId:8,pointerType:'touch',clientX:m.x+75,clientY:m.y});await app.advance(40);
 assert.ok(Math.abs(zoom(app)-z2*1.25)<1e-6,'fingers 1.25 times apart zoom 1.25 times: '+zoom(app));
 app.dispatch(app.stage,'pointerup',{pointerId:8,pointerType:'touch'});app.dispatch(app.stage,'pointerup',{pointerId:7,pointerType:'touch'});await app.settle();
 assert.equal(app.run('drag'),null,'no object moved');
});

test('dragging empty space pans and a short click still deselects',async()=>{
 const app=await harness();await app.advance(1000);
 app.run('select("play-left")');await app.click(app.$('#zoom-in'));await app.advance(300);
 const v0=viewBox(app),c0=json(app,'[stageView.cx,stageView.cy]');
 app.dispatch(app.stage,'pointerdown',{clientX:500,clientY:500});
 app.dispatch(app.stage,'pointermove',{clientX:503,clientY:502.5,buttons:1});await app.advance(40);
 assert.deepEqual(viewBox(app),v0,'a move of 4 px or less is still a click');
 app.dispatch(app.stage,'pointerup',{clientX:503,clientY:502.5});app.dispatch(app.stage,'click');await app.settle();
 assert.equal(app.run('selected'),null,'the click deselects');
 app.run('select("play-left")');
 app.dispatch(app.stage,'pointerdown',{clientX:500,clientY:500});
 app.dispatch(app.stage,'pointermove',{clientX:540,clientY:470,buttons:1});await app.advance(40);
 assert.deepEqual(json(app,'[stageView.cx,stageView.cy]').map(v=>+v.toFixed(6)),[c0[0]-40,c0[1]+30].map(v=>+v.toFixed(6)),'the room follows the pointer');
 assert.ok(app.$('#app').classList.contains('panning'));
 app.dispatch(app.stage,'pointerup',{clientX:540,clientY:470});app.dispatch(app.stage,'click');await app.settle();
 assert.equal(app.run('selected'),'play-left','a pan keeps the selection');
 assert.equal(app.$('#app').classList.contains('panning'),false);
 assert.equal(app.posts.length,0,'a pan changes no layout');
 // The room stays in view however far the pointer goes.
 const room=json(app,'roomBox()');
 app.dispatch(app.stage,'pointerdown',{clientX:500,clientY:500});
 app.dispatch(app.stage,'pointermove',{clientX:-50000,clientY:-50000,buttons:1});await app.advance(40);
 let box=viewBox(app);
 assert.ok(Math.abs(box.x+box.w-(room.x+room.w))<1e-3&&Math.abs(box.y+box.h-(room.y+room.h))<1e-3,'at the room front right corner');
 app.dispatch(app.stage,'pointermove',{clientX:50000,clientY:50000,buttons:1});await app.advance(40);
 box=viewBox(app);
 assert.ok(Math.abs(box.x-room.x)<1e-3&&Math.abs(box.y-room.y)<1e-3,'at the room top left corner');
 app.dispatch(app.stage,'pointerup',{clientX:50000,clientY:50000});await app.settle();
 // A press on a light still drags the light.
 await dragFrom(app,app.lamp('play-center').querySelector('.hit'),at(app,0,40,20),at(app,10,40,20));
 assert.equal(lampAt(app,'play-center').x,10);
});

test('keys + − 0 work when the stage has focus',async()=>{
 const app=await harness();await app.advance(1000);
 const z0=zoom(app);
 await app.press(app.document.body,'+');await app.advance(300);
 assert.equal(zoom(app),z0,'not without focus on the stage');
 app.stage.focus();await app.press(app.stage,'+');await app.advance(300);
 assert.ok(Math.abs(zoom(app)-Math.min(4,z0*1.4))<1e-9,'+ zooms in');
 await app.press(app.stage,'-');await app.advance(300);
 assert.ok(Math.abs(zoom(app)-z0)<1e-9,'- zooms out');
 await app.press(app.stage,'=',{metaKey:true});await app.advance(300);
 assert.ok(Math.abs(zoom(app)-z0)<1e-9,'the browser keeps its own zoom keys');
 app.lamp('play-left').focus();await app.press(app.lamp('play-left'),'0');await app.advance(300);
 assert.equal(zoom(app),1,'0 shows the whole room, also from a focused light');
 await app.press(app.lamp('play-left'),'0');await app.advance(300);
 assert.ok(Math.abs(zoom(app)-z0)<1e-9,'and the desk again');
});

test('double-click on empty space toggles the whole room and the desk',async()=>{
 const app=await harness();await app.advance(1000);
 const z0=zoom(app),dbl=async()=>{for(let i=0;i<2;i++)await app.click(app.stage);app.dispatch(app.stage,'dblclick');await app.advance(300)};
 await dbl();
 assert.equal(zoom(app),1,'the whole room');
 await dbl();
 assert.ok(Math.abs(zoom(app)-z0)<1e-9,'the desk');
 app.run('select("play-left")');
 app.dispatch(app.lamp('play-left'),'dblclick');await app.advance(300);
 assert.ok(Math.abs(zoom(app)-z0)<1e-9,'a double click on a light opens its card, the view stays');
 assert.equal(app.$('#object-menu').hidden,false);
});

test('a double click on a light keeps the view when the browser sends it to the stage',async()=>{
 // A press on a light redraws the stage under pointer capture, so the clicks and the double
 // click reach the stage itself.
 const app=await harness();await app.advance(1000);
 const z0=zoom(app),p=at(app,-30,40,20);
 for(let i=0;i<2;i++){
  app.dispatch(app.lamp('play-left').querySelector('.hit'),'pointerdown',{clientX:p.x,clientY:p.y});
  app.dispatch(app.stage,'pointerup',{clientX:p.x,clientY:p.y});app.dispatch(app.stage,'click');await app.settle();
 }
 app.dispatch(app.stage,'dblclick');await app.advance(300);
 assert.ok(Math.abs(zoom(app)-z0)<1e-9,'the view stays');
 assert.equal(app.run('selected'),'play-left');
 assert.equal(app.$('#object-menu').hidden,false,'the light opens its card');
 // A press on empty space, then a double click on the stage, shows the whole room.
 await app.press(app.document.body,'Escape');await app.advance(300);
 for(let i=0;i<2;i++){app.dispatch(app.stage,'pointerdown',{clientX:10,clientY:10});app.dispatch(app.stage,'pointerup',{clientX:10,clientY:10});app.dispatch(app.stage,'click');await app.settle()}
 app.dispatch(app.stage,'dblclick');await app.advance(300);
 assert.equal(zoom(app),1);
});

test('a double press on a light opens its card when the browser sends no click',async()=>{
 // Chromium sends neither a click nor a double click when the release redraws the pressed
 // light; the second mousedown still counts two.
 const app=await harness();await app.advance(1000);
 const p=at(app,-30,40,20),z0=zoom(app);
 const pressOn=async(detail,to=p)=>{
  const pressed=app.lamp('play-left').querySelector('.hit'),down={clientX:p.x,clientY:p.y};
  app.dispatch(pressed,'pointerdown',down);app.dispatch(pressed,'mousedown',{...down,detail});
  if(to!==p)app.dispatch(app.stage,'pointermove',{clientX:to.x,clientY:to.y});
  app.dispatch(app.stage,'pointerup',{clientX:to.x,clientY:to.y});await app.advance(50);
  assert.ok(!app.stage.contains(pressed),'the release replaces the pressed light');
 };
 await pressOn(1);
 assert.equal(app.$('#object-menu').hidden,true,'one press only selects the light');
 await pressOn(2,{x:p.x+60,y:p.y});
 assert.equal(app.$('#object-menu').hidden,true,'a drag is not a double press');
 app.run('undo()');
 await pressOn(2);
 assert.equal(app.$('#object-menu').hidden,true,'the press after a drag is the first one');
 const near={clientX:p.x+3,clientY:p.y};
 app.dispatch(app.stage,'pointerdown',near);app.dispatch(app.stage,'mousedown',{...near,detail:1});app.dispatch(app.stage,'pointerup',near);await app.settle();
 await pressOn(2);
 assert.equal(app.$('#object-menu').hidden,true,'a press beside the light does not count');
 await pressOn(1);await pressOn(2);
 assert.equal(app.run('selected'),'play-left');
 assert.equal(app.$('#object-menu').hidden,false,'the light opens its card');
 assert.equal(zoom(app),z0,'the view stays');
});

test('the open Sync card stays above the zoom buttons',()=>{
 const css=fs.readFileSync(path.join(STATIC,'style.css'),'utf8');
 const z=sel=>+css.match(new RegExp('(?:^|\\n)'+sel.replace('.','\\.')+'\\{[^}]*z-index:(\\d+)'))[1];
 assert.ok(z('.sync-bar')>z('.zoom'),'the Sync bar and its card are above the zoom group');
 assert.ok(z('.sync-bar')<z('.lamp-panel'),'and under the panels');
});

test('a followed layout keeps the pan and zoom',async()=>{
 const app=await harness({layout:depthRoom()});await app.advance(1000);
 await app.click(app.$('#zoom-in'));await app.advance(300);
 app.dispatch(app.stage,'pointerdown',{clientX:500,clientY:500});app.dispatch(app.stage,'pointermove',{clientX:530,clientY:520,buttons:1});app.dispatch(app.stage,'pointerup',{clientX:530,clientY:520});await app.advance(40);
 const view=viewBox(app);
 const remote=structuredClone(app.server.layout);
 Object.assign(remote.devices.find(r=>r.id==='govee-left').positionCm,{x:-200,depth:280});
 app.server.layout=remote;app.server.revision='r9';
 await app.advance(3000);
 assert.deepEqual(lampAt(app,'govee-left'),{x:-300,h:json(app,'lamps.find(l=>l.id==="govee-left").h'),d:280},'the change arrived');
 assert.deepEqual(viewBox(app),view,'the view stays');
 // An unmoved view stays too: it is the owner's once the room is loaded.
 const plain=await harness({layout:depthRoom()});await plain.advance(1000);
 const opened=viewBox(plain);
 plain.server.layout=structuredClone(remote);plain.server.revision='r9';await plain.advance(3000);
 assert.equal(json(plain,'lamps.find(l=>l.id==="govee-left").d'),280);
 assert.deepEqual(viewBox(plain),opened);
});

test('labels keep their screen size when zoomed',async()=>{
 const app=await harness();await app.advance(1000);
 // The stage is 1000 px wide on the screen.
 app.stage.getScreenCTM=()=>({a:1000/viewBox(app).w,inverse:()=>({})});
 app.run('select("play-left")');await app.advance(100);
 const scale=()=>+app.stage.querySelector('.obj-chip').getAttribute('transform').match(/scale\(([\d.]+)\)/)[1];
 const tag=()=>+app.stage.querySelector('.tag').closest('g[transform]').getAttribute('transform').match(/scale\(([\d.]+)\)/)[1];
 const w0=viewBox(app).w;
 assert.ok(Math.abs(scale()-w0/1000)<1e-3&&Math.abs(tag()-w0/1000)<1e-3,'one unit per pixel before');
 await app.click(app.$('#zoom-in'));await app.advance(300);
 const w1=viewBox(app).w;assert.ok(w1<w0);
 assert.ok(Math.abs(scale()-w1/1000)<1e-3,'the chip keeps its size: '+scale()+' vs '+w1/1000);
 assert.ok(Math.abs(tag()-w1/1000)<1e-3,'so does a dimension tag');
 app.dispatch(app.stage,'wheel',{clientX:500,clientY:500,deltaX:0,deltaY:100,deltaMode:0});await app.advance(40);
 const w2=viewBox(app).w;assert.ok(w2>w1);
 assert.ok(Math.abs(scale()-w2/1000)<1e-3,'after a wheel step too');
});

// ------------------------------------------------- Sync from the seat in depth --
// The desk room of the Python projection tests (tests/test_sync_projection.py `room`):
// every light at the wall unless given a depth, the default seat unless given one.
function seatRoom(depths={},moves={},seat=null){
 const layout=canonical(saved());
 for(const row of layout.devices){row.positionCm.depth=depths[row.id]??0;Object.assign(row.positionCm,moves[row.id]||{})}
 if(seat)layout.seat=seat;
 return layout;
}
const litRoom=()=>liveOk({lamps:{'govee-left':lit(Array(7).fill([0,200,0])),'govee-right':lit(Array(7).fill([200,0,0])),'play-left':lit([[0,0,255]]),'play-center':lit([[0,255,255]]),'hue-monitor':lit(Array(9).fill([9,9,9]))}});
const zonesOf=(app,id)=>json(app,'syncProjection(lamps.find(l=>l.id==="'+id+'")).map(r=>[r.point,r.gain,r.spread])');
// The rows of bridge/sync_projection.light_entry: samples, gains and spreads zipped.
const entryRows=({samples,gains,spreads})=>samples.map((point,i)=>[point,gains[i],spreads[i]]);

test('the preview projects a light from the seat like the server',async()=>{
 // Every number below is the output of bridge/sync_projection.py for the same room (the
 // version 7 desk room, the seat at x 100, depth 130, eye height 115), so the preview and the
 // server agree number for number.
 const cases=[
  ['a light at the wall',{'play-left':0},{'play-left':{x:35,height:105}},null,'play-left',{samples:[[0,0.3745245533226308]],gains:[1],spreads:[0]}],
  ['the same light closer to the seat samples farther out',{'play-left':60},{'play-left':{x:35,height:105}},null,'play-left',{samples:[[0,0.15942378758999798]],gains:[1],spreads:[0.1]}],
  ['a fractional sample on the top edge',{'play-center':50},{'play-center':{x:105,height:118}},null,'play-center',{samples:[[0.6146924004785328,1]],gains:[1],spreads:[0.08333333333333333]}],
  ['behind the seat a light takes its side edge',{'govee-left':200},{'govee-left':{x:-100}},null,'govee-left',{samples:[[0,0],[0,0],[0,0],[0,0],[0,0],[0,0],[0,1]],gains:[0.47398033880741514,0.6726165928212906,0.8452763473059661,0.9621390467480999,0.9994101343715907,1,1],spreads:Array(7).fill(0.3333333333333333)}],
  ['at the eye a light takes the middle of the top edge',{'play-center':130},{'play-center':{x:100,height:115}},null,'play-center',{samples:[[0.5,1]],gains:[1],spreads:[0.21666666666666667]}],
  ['a floor light keeps its fade and projects each lit centroid',{'govee-left':40},{},null,'govee-left',{samples:[null,null,null,[0,0],[0,0],[0,0.31995269238675905],[0,0.9827817186443539]],gains:[0,0,0,0.12914717633084963,0.9606965736691502,1,1],spreads:Array(7).fill(0.06666666666666667)}],
  ['at the back of the room the window is a quarter of the perimeter',{'govee-right':300},{},null,'govee-right',{samples:[null,null,null,[1,0],[1,0],[1,0],[1,1]],gains:[0,0,0,0.12914717633084963,0.9606965736691502,1,1],spreads:Array(7).fill(0.5)}],
  ['a moved seat',{'play-right':120},{},{x:40,depth:200,height:160},'play-right',{samples:[[1,0]],gains:[0],spreads:[0.2]}],
 ];
 for(const [name,depths,moves,seat,id,entry] of cases){
  const app=await harness({layout:seatRoom(depths,moves,seat)});
  assert.deepEqual(zonesOf(app,id),entryRows(entry),name);
 }
 const app=await harness({layout:seatRoom()});
 // bridge/sync_projection.seat_projection and spread_for.
 const seat='{x:100,depth:130,height:115}';
 assert.deepEqual(json(app,'[[70,40,0],[70,85,65],[50,100,130],[100,140,200],[100,115,130]].map(([x,h,d])=>seatProjection(x,h,d,'+seat+'))'),
  [[70,40],[40,55],[-499900,-149885],[100,250115],null]);
 assert.deepEqual(json(app,'[0,5,150,300].map(syncSpread)'),[0,0.008333333333333333,0.25,0.5]);
 // bridge/sync_projection._window_sample on the test frame of tests/test_sync_projection.py,
 // through a copy of _sample: nine samples across the window, wrapped round the corners, each
 // rounded half to even and their mean rounded half to even again.
 const windows=json(app,`(()=>{
  const palette=[[0,2],[.5,3],[1,4],[1.25,5],[1.5,6],[1.75,7],[2,8],[2.5,9],[3,10],[3.25,13],[3.5,12],[3.75,11],[4,2]],frame=c=>[c*1000,c*2000,c*3000];
  const sample=point=>{const distance=perimeterDistance(point);for(let i=0;i+1<palette.length;i++){const [start,first]=palette[i],[end,last]=palette[i+1];if(start<=distance&&distance<=end){const f=(distance-start)/(end-start);return frame(first).map((a,k)=>roundHalfEven(a+(frame(last)[k]-a)*f))}}throw new Error('outside')};
  return [[[.5,1],.5],[[.75,0],.25],[[0,.05],.15],[[1,.3],.5],[[.1,0],.4],[[.5,1],0]].map(([point,spread])=>windowSample(sample,point,spread));
 })()`);
 assert.deepEqual(windows,[[6000,12000,18000],[11889,23778,35667],[2892,5783,8675],[9706,19411,29117],[6533,13067,19600],[6000,12000,18000]]);
 assert.deepEqual(json(app,'[2.5,3.5,-2.5,0.5,1.5,2.4999,7].map(roundHalfEven)'),[2,4,-2,0,2,2,7],"Python's round()");
 // The preview colour of a deep light is the window mean of the demo picture.
 const deep=await harness({layout:seatRoom({'play-left':150},{'play-left':{x:70,height:85}})});
 assert.deepEqual(json(deep,'demoColors(lamps.find(l=>l.id==="play-left"))'),json(deep,`(()=>{const l=lamps.find(l=>l.id==="play-left"),[r]=syncProjection(l),rgb=hex=>[1,3,5].map(k=>parseInt(hex.slice(k,k+2),16));
  return [windowSample(p=>rgb(demoColor(p[0],p[1])),r.point,r.spread).map(v=>Math.round(v*r.gain*l.scale/100))]})()`));
 assert.equal(json(deep,'syncProjection(lamps.find(l=>l.id==="play-left"))[0].spread'),.25);
 assert.notDeepEqual(json(deep,'demoColors(lamps.find(l=>l.id==="play-left"))'),json(deep,'(()=>{const l=lamps.find(l=>l.id==="play-left"),[r]=syncProjection(l),rgb=hex=>[1,3,5].map(k=>parseInt(hex.slice(k,k+2),16));return [rgb(demoColor(...r.point)).map(v=>Math.round(v*r.gain*l.scale/100))]})()'),'the window, not the point');
});

test('a deep light shows its smoothing window as a band on the screen edge',async()=>{
 const app=await harness({layout:seatRoom({'play-left':150,'play-center':60},{'play-left':{x:70,height:85},'play-center':{x:105,height:118}}),syncBox:syncingBox(),live:litRoom()});
 assert.equal(app.run('mode'),'sync');
 const geo=json(app,'sceneGeometry()');
 // A band point back on the screen's normalised edge and its perimeter distance.
 const onScreen=([x,y])=>[(x-geo.cx)/geo.mw+.5,.5-(y-geo.cy)/geo.mh];
 const distance=([u,v])=>{const e=1e-9;return Math.abs(u)<e?v:Math.abs(v-1)<e?1+u:Math.abs(u-1)<e?3-v:4-u};
 const band=async id=>{
  app.run('select("'+id+'")');await app.advance(400);
  const bands=[...app.stage.querySelectorAll('#sync-links .sync-window:not(.ray-ghost)')];
  assert.equal(bands.length,1,id+' has one band');
  const points=bands[0].getAttribute('d').slice(1).split('L').map(p=>onScreen(p.trim().split(/\s+/).map(Number)));
  for(const [u,v] of points)assert.ok([u,1-u,v,1-v].some(e=>Math.abs(e)<1e-9)&&u>-1e-9&&u<1+1e-9&&v>-1e-9&&v<1+1e-9,'on the screen edge: '+[u,v]);
  // Each leg runs along one edge, so its perimeter length is its change in u or v.
  const length=points.slice(1).reduce((sum,p,i)=>sum+Math.abs(p[0]-points[i][0])+Math.abs(p[1]-points[i][1]),0);
  return {points,length,stroke:bands[0].getAttribute('stroke'),ray:app.stage.querySelector('#sync-links .ray').getAttribute('stroke')};
 };
 const left=await band('play-left'),centre=await band('play-center');
 // play-left samples the bottom-left corner with a window of 0.25 each way: the band wraps
 // round the corner from the bottom edge to the left edge.
 assert.ok(Math.abs(left.length-.5)<1e-9,'band length '+left.length);
 assert.deepEqual(left.points.map(p=>p.map(v=>+v.toFixed(9)+0)),[[.25,0],[0,0],[0,.25]]);
 assert.ok(Math.abs(centre.length-2*0.1)<1e-9,'60 cm deep: a window of 0.1 each way');
 assert.ok(Math.abs(left.length/centre.length-150/60)<1e-9,'band length grows with depth');
 const c=distance(json(app,'syncProjection(lamps.find(l=>l.id==="play-center"))[0].point'));
 assert.ok(c>1&&c<2,'play-center samples the top edge');
 assert.ok(Math.abs(distance(centre.points[0])-(c-.1))<1e-9&&Math.abs(distance(centre.points.at(-1))-(c+.1))<1e-9,'centred on the sample');
 assert.equal(left.stroke,left.ray,'in the colour of its ray');
 // The monitor shows every light's band.
 app.run('select("monitor")');await app.advance(400);
 assert.deepEqual([...app.stage.querySelectorAll('#sync-links .sync-window:not(.ray-ghost)')].map(n=>n.dataset.k).sort(),['play-center:w0','play-left:w0']);
});

test('a strip that wraps the display in place of the Monitor Strip syncs from its own place like the server',async()=>{
 // bridge/sync_projection classifies by the row: only the Monitor Strip follows the screen.
 // A substitute strip is drawn round the display but samples from its saved place and depth.
 const id='device-'+'a'.repeat(32),layout=seatRoom();
 layout.devices=layout.devices.filter(row=>row.id!=='hue-monitor');
 layout.devices.push({id,scale:80,positionCm:{x:120,height:125,depth:45},orientation:'horizontal',shape:'strip',name:'Lightstrip',model:'LCX005',zones:9});
 const room=litRoom(),live=liveOk({lamps:{...room.lamps,[id]:lit(Array(9).fill([200,100,50]))},lights:[enrolledRow(id,{provider:'hue',model:'LCX005',zones:9})]});
 const app=await harness({layout,syncBox:syncingBox(),live:()=>live});await app.advance(1500);
 assert.deepEqual(json(app,'[lamps.find(l=>l.id==="'+id+'").form,lamps.find(l=>l.id==="'+id+'").unbound]'),['strip',false],'it wraps the display');
 // The output of bridge/sync_projection.light_entry for that row in the same room.
 assert.deepEqual(zonesOf(app,id),entryRows({samples:[[0.9317831547427117,1]],gains:[1],spreads:[0.075]}));
 // The Sync view shows its window, from its own place.
 app.run('select("'+id+'")');await app.advance(400);
 assert.equal(app.stage.querySelectorAll('#sync-links .sync-window:not(.ray-ghost)').length,1,'its band');
 const start=json(app,'camera.at(20,125+0,45)'),ray=app.stage.querySelector('#sync-links .ray:not(.ray-ghost)').getAttribute('d');
 assert.ok(ray.startsWith('M'+start.x+' '+start.y+'L'),'the ray starts at its saved place: '+ray);
 app.run('select("monitor")');await app.advance(400);
 assert.ok([...app.stage.querySelectorAll('#sync-links .sync-window:not(.ray-ghost)')].some(n=>n.dataset.k===id+':w0'),'the display shows it too');
});

test('a light at depth 0 shows exactly today\'s rays',async()=>{
 const app=await harness({layout:seatRoom({},{'play-left':{x:35,height:105}}),syncBox:syncingBox(),live:litRoom()});
 assert.equal(app.run('mode'),'sync');
 // The server's pinned wall samples (test_a_light_at_the_wall_samples_as_before), no window.
 assert.deepEqual(zonesOf(app,'govee-left'),entryRows({samples:[null,null,null,[0,0],[0,0],[0,0.4139596937069468],[0,0.8728413272698972]],gains:[0,0,0,0.12914717633084963,0.9606965736691502,1,1],spreads:Array(7).fill(0)}));
 assert.deepEqual(zonesOf(app,'hue-monitor').map(r=>r[2]),Array(9).fill(0),'the monitor strip never has a window');
 // The rays the Sync view drew before depth existed, pinned from that code.
 const drawn=async id=>{app.run('select("'+id+'")');await app.advance(400);return [...app.stage.querySelectorAll('#sync-links [data-k]:not(.ray-ghost)')].map(n=>[n.dataset.k,n.getAttribute('d')||[n.getAttribute('cx')??n.getAttribute('x'),n.getAttribute('cy')??n.getAttribute('y')].join(' ')])};
 assert.deepEqual(await drawn('govee-left'),[['govee-left:r3','M236 509L383.11126156515246 442.74991536960175'],['govee-left:t3','233 506'],['govee-left:s3','383.11126156515246 442.74991536960175'],['govee-left:r4','M236 448.65714285714284L383.11126156515246 442.74991536960175'],['govee-left:t4','233 445.65714285714284'],['govee-left:s4','383.11126156515246 442.74991536960175'],['govee-left:r5','M236 388.31428571428575L383.11126156515246 388.31428571428575'],['govee-left:t5','233 385.31428571428575'],['govee-left:s5','383.11126156515246 388.31428571428575'],['govee-left:r6','M236 327.9714285714286L383.11126156515246 327.97142857142853'],['govee-left:t6','233 324.9714285714286'],['govee-left:s6','383.11126156515246 327.97142857142853']]);
 assert.deepEqual(await drawn('play-left'),[['play-left:r0','M285.5 393.5L383.11126156515246 393.5'],['play-left:t0','282.5 390.5'],['play-left:s0','383.11126156515246 393.5']]);
 assert.equal(app.stage.querySelectorAll('#sync-links .sync-window').length,0,'no band at the wall');
 assert.deepEqual(json(app,'["govee-left","govee-right","hue-monitor","play-left"].map(id=>demoColors(lamps.find(l=>l.id===id)))'),[
  [[0,0,0],[0,0,0],[0,0,0],[6,9,18],[43,66,132],[45,122,137],[45,137,81]],
  [[0,0,0],[0,0,0],[0,0,0],[18,6,15],[132,43,110],[137,45,60],[137,101,45]],
  [[69,105,211],[69,211,211],[69,211,105],[77,211,69],[140,211,69],[203,211,69],[211,176,69],[211,69,69],[211,69,176]],
  [[69,178,211]]],'the preview colours of today');
});

test('a press on the empty room shows no focus frame; Tab brings it back',async()=>{
 const app=await harness({layout:flat()});
 const css=fs.readFileSync(path.join(STATIC,'style.css'),'utf8');
 assert.match(css,/\.stage\.pointer-focus:focus-visible\{outline:none\}/,'a pointer-focused room draws no frame');
 app.dispatch(app.stage,'pointerdown',{clientX:20,clientY:20});app.dispatch(app.stage,'pointerup');await app.settle();
 assert.ok(app.stage.classList.contains('pointer-focus'),'a press marks the room as focused by the pointer');
 await app.press(app.stage,'+');
 assert.ok(app.stage.classList.contains('pointer-focus'),'a zoom key keeps the frame hidden');
 await app.press(app.stage,'Tab');
 assert.ok(!app.stage.classList.contains('pointer-focus'),'Tab shows the keyboard frame again');
});

// ------------------------------------------------------- bridge pairing --
// The Bridge button opens the virtual bridge's 30-second pairing window; a fake gateway keeps it.
function fakeBridge({name='Lights can communicate',ip='192.168.1.40',left=null,fail=null}={}){
 const state={calls:[],fail,clock:()=>0,until:left===null?null:1000+left};
 const now=()=>1000+state.clock()/1000;
 state.api=(url,body)=>{
  state.calls.push({url,body});
  if(state.fail)return {status:503,body:{error:'bridge unavailable',reason:state.fail}};
  if(url==='/api/bridge/pairing')state.until=now()+30;
  return {name,ip,pairing_until:state.until!==null&&state.until>now()?state.until:null,now:now()};
 };
 return state;
}
async function bridgeApp(options){
 const fake=fakeBridge(options);
 const app=await harness({bridge:fake.api});fake.clock=app.now;
 return {app,fake};
}
const bridgeToggle=app=>app.$('#bridge-toggle');
// What the button shows: the countdown while the window is open, otherwise its word.
const toggleText=app=>{const time=app.$('#bridge-toggle .bridge-time');return (time.hidden?app.$('#bridge-toggle .bridge-word'):time).textContent.trim()};
const pressButton=app=>app.$('#bridge-card [data-bridge="press"]');
const cardText=app=>app.$('#bridge-card').textContent.replace(/\s+/g,' ').trim();

test('the Bridge button sits beside undo and redo and keeps its card closed until clicked',async()=>{
 const app=await harness({bridge:fakeBridge().api});
 assert.equal(bridgeToggle(app).parentNode.parentNode,app.$('#app'),'a control of the stage, not of a panel');
 assert.equal(toggleText(app),'Bridge');
 assert.ok(bridgeToggle(app).querySelector('svg'),'a bridge icon');
 assert.equal(bridgeToggle(app).querySelector('path').getAttribute('d'),app.run("boxSvg('bridge')").match(/<path d="([^"]+)"/)[1],'the icon the card uses');
 assert.doesNotMatch(fs.readFileSync(path.join(STATIC,'index.html'),'utf8'),/<rect x="3" y="10\.5"/,'drawn once, in app.js');
 assert.equal(bridgeToggle(app).getAttribute('aria-expanded'),'false');
 assert.equal(bridgeToggle(app).getAttribute('aria-controls'),'bridge-card');
 assert.equal(app.$('#bridge-card').hidden,true);
 assert.equal(app.$('#lamp-panel').querySelector('#bridge-toggle'),null,'not in the Objects panel');
 const css=fs.readFileSync(path.join(STATIC,'style.css'),'utf8');
 assert.match(css,/\.bridge-control\{[^}]*right:128px;[^}]*bottom:25px/,'directly left of the undo and redo group');
 assert.match(css,/@media\(max-width:550px\)\{[^@]*\.bridge-control\{[^}]*right:88px/,'and on a phone');
});

test('the card names the bridge, its address and the link button it presses',async()=>{
 const {app,fake}=await bridgeApp();
 await app.click(bridgeToggle(app));
 assert.equal(app.$('#bridge-card').hidden,false);
 assert.equal(bridgeToggle(app).getAttribute('aria-expanded'),'true');
 assert.equal(app.$('#bridge-card .bridge-head b').textContent,'Lights can communicate');
 assert.equal(app.$('#bridge-card .bridge-head span').textContent,'192.168.1.40');
 // The explanation is the button's tooltip and description, not text in the card.
 const hint='Press it when the Hue app or Sync Box asks you to press the button on the bridge.';
 assert.doesNotMatch(cardText(app),/Press it when/);
 assert.equal(app.$('#bridge-card .bridge-head').querySelector('svg'),null,'no icon in the header');
 assert.equal(pressButton(app).getAttribute('aria-description'),hint);
 app.run('annotateTooltips()');assert.equal(pressButton(app).dataset.tooltip,hint);
 assert.deepEqual(app.$('#bridge-card').querySelectorAll('.bridge-row').map(n=>n.querySelector('.bridge-name').textContent),['Hue app, Sync Box']);
 assert.equal(pressButton(app).textContent.trim(),'Link button');
 assert.equal(app.$('#bridge-card').getAttribute('aria-label'),'Bridge link button');
 assert.ok(pressButton(app).classList.contains('sm')&&!pressButton(app).classList.contains('primary'),'a small secondary button');
 assert.equal(app.document.activeElement,pressButton(app),'focus moves into the card');
 assert.ok(fake.calls.filter(c=>c.url==='/api/bridge').length>=2,'read on load and again when the card opens');
 assert.equal(fake.calls.some(c=>c.url==='/api/bridge/pairing'),false,'opening the card presses nothing');
});

test('names from the bridge are escaped',async()=>{
 const {app}=await bridgeApp({name:'<img src=x>',ip:'<b>1</b>'});
 await app.click(bridgeToggle(app));
 assert.equal(app.$('#bridge-card img'),null);assert.equal(app.$('#bridge-card .bridge-head b').textContent,'<img src=x>');
});

test('The Link button opens a 30 s window that counts down on the button and in the card',async()=>{
 const {app,fake}=await bridgeApp();
 await app.click(bridgeToggle(app));await app.click(pressButton(app));
 assert.deepEqual(fake.calls.filter(c=>c.url==='/api/bridge/pairing').map(c=>c.body),[{}]);
 assert.equal(pressButton(app).textContent.trim(),'Pressed · 0:30');
 assert.equal(toggleText(app),'0:30');assert.equal(bridgeToggle(app).dataset.pairing,'open','highlighted');
 assert.match(fs.readFileSync(path.join(STATIC,'style.css'),'utf8'),/\.bridge-toggle\[data-pairing="open"\] \.bridge-word\{position:absolute/,'the word gives way to the countdown but is still read out');
 await app.advance(3000);
 assert.equal(pressButton(app).textContent.trim(),'Pressed · 0:27');assert.equal(toggleText(app),'0:27');
 await app.advance(26000);assert.equal(toggleText(app),'0:01');
 await app.advance(1000);
 assert.equal(pressButton(app).textContent.trim(),'Link button');assert.equal(toggleText(app),'Bridge');
 assert.equal(bridgeToggle(app).dataset.pairing,undefined);
 assert.equal(app.$('#bridge-card').hidden,false,'the card stays open');
});

test('the countdown keeps the focus on the button',async()=>{
 const {app}=await bridgeApp();
 await app.click(bridgeToggle(app));await app.click(pressButton(app));
 pressButton(app).focus();await app.advance(2000);
 assert.equal(app.document.activeElement,pressButton(app));
});

test('pressing again while the window is open gives a fresh 30 s',async()=>{
 const {app,fake}=await bridgeApp();
 await app.click(bridgeToggle(app));await app.click(pressButton(app));
 await app.advance(20000);assert.equal(toggleText(app),'0:10');
 assert.equal(pressButton(app).disabled,false,'the button stays usable');
 await app.click(pressButton(app));
 assert.equal(toggleText(app),'0:30');assert.equal(fake.calls.filter(c=>c.url==='/api/bridge/pairing').length,2);
 await app.advance(29000);assert.equal(toggleText(app),'0:01');
});

test('a reload inside the window shows the countdown without opening the card',async()=>{
 const {app}=await bridgeApp({left:12});
 assert.equal(toggleText(app),'0:12');assert.equal(bridgeToggle(app).dataset.pairing,'open');
 assert.equal(app.$('#bridge-card').hidden,true);
 await app.advance(4000);assert.equal(toggleText(app),'0:08');
 await app.advance(8000);assert.equal(toggleText(app),'Bridge');
 await app.click(bridgeToggle(app));assert.equal(pressButton(app).textContent.trim(),'Link button');
});

test('the countdown follows the server clock, not the page clock',async()=>{
 const app=await harness({bridge:()=>({name:'B',ip:'192.168.1.40',pairing_until:5000+9,now:5000})});
 assert.equal(toggleText(app),'0:09');
 await app.advance(2000);assert.equal(toggleText(app),'0:07');
});

test('the card closes on Escape, on an outside click and on a second click; the window stays open',async()=>{
 const {app}=await bridgeApp();
 const open=async()=>{await app.click(bridgeToggle(app));assert.equal(app.$('#bridge-card').hidden,false)};
 await open();await app.click(pressButton(app));
 await app.press(pressButton(app),'Escape');
 assert.equal(app.$('#bridge-card').hidden,true);assert.equal(bridgeToggle(app).getAttribute('aria-expanded'),'false');
 assert.equal(app.document.activeElement,bridgeToggle(app),'focus returns to the button');
 assert.equal(bridgeToggle(app).dataset.pairing,'open','closing does not close the window');
 await open();app.dispatch(app.$('#stage'),'pointerdown');await app.settle();
 assert.equal(app.$('#bridge-card').hidden,true);
 await open();app.dispatch(app.$('#bridge-card'),'pointerdown');await app.settle();
 assert.equal(app.$('#bridge-card').hidden,false,'a click inside the card keeps it');
 await app.click(bridgeToggle(app));assert.equal(app.$('#bridge-card').hidden,true);
 await app.advance(5000);assert.equal(toggleText(app),'0:25');
 await open();assert.equal(pressButton(app).textContent.trim(),'Pressed · 0:25','the open window shows when the card returns');
});

test('a bridge that does not answer is explained in the card and opens no window',async()=>{
 const {app,fake}=await bridgeApp({fail:'unavailable'});
 await app.click(bridgeToggle(app));await app.click(pressButton(app));
 const note=app.$('#bridge-card .note.bad');
 assert.ok(note&&note.getAttribute('role')==='alert');
 assert.match(note.textContent,/The bridge did not answer\. Try again in a moment\./);
 assert.equal(toggleText(app),'Bridge');assert.equal(pressButton(app).textContent.trim(),'Link button');
 assert.equal(pressButton(app).disabled,false,'it can be tried again');
 fake.fail=null;await app.click(pressButton(app));
 assert.equal(app.$('#bridge-card .note.bad'),null,'the message goes with the next success');
 assert.equal(toggleText(app),'0:30');
});

// The bridge answers the card's status read only when the test lets it.
async function heldBridgeApp(options){
 const fake=fakeBridge(options);let hold=null,reads=0;
 const app=await harness({bridge:(url,body)=>url==='/api/bridge'&&++reads===2?new Promise(resolve=>{hold=resolve}):fake.api(url,body)});
 fake.clock=app.now;
 return {app,fake,answer:async body=>{hold(body);await app.settle()}};
}

test('a status read sent before a press does not end its countdown',async()=>{
 const {app,answer}=await heldBridgeApp();
 await app.click(bridgeToggle(app));await app.click(pressButton(app));
 assert.equal(toggleText(app),'0:30');
 await answer({name:'Lights can communicate',ip:'192.168.1.40',pairing_until:null,now:1000});
 assert.equal(toggleText(app),'0:30');assert.equal(pressButton(app).textContent.trim(),'Pressed · 0:30');
 await app.advance(2000);assert.equal(toggleText(app),'0:28');
});

test('the Link button keeps the focus when the card fills in',async()=>{
 const {app,answer}=await heldBridgeApp();
 await app.click(bridgeToggle(app));
 assert.equal(app.document.activeElement,pressButton(app));
 await answer({name:'Living room bridge',ip:'192.168.1.41',pairing_until:null,now:1000});
 assert.equal(app.$('#bridge-card .bridge-head b').textContent,'Living room bridge');
 assert.equal(app.document.activeElement,pressButton(app));
});

test('a status read that fails keeps the countdown',async()=>{
 // The server still knows the window it opened when the gateway does not answer.
 const app=await harness({bridge:()=>({status:503,body:{error:'bridge unavailable',reason:'unavailable',ip:'192.168.1.40',pairing_until:1012,now:1000}})});
 assert.equal(toggleText(app),'0:12');
 await app.click(bridgeToggle(app));
 assert.match(cardText(app),/The bridge did not answer/);
 assert.equal(pressButton(app).textContent.trim(),'Pressed · 0:12');
 // An answer without a window, from a lost connection, leaves the countdown as it is.
 const {app:other,fake}=await bridgeApp({left:12});
 fake.fail='unavailable';await other.click(bridgeToggle(other));
 assert.match(cardText(other),/The bridge did not answer/);
 assert.equal(toggleText(other),'0:12');
});

test('a name the bridge cannot give just now keeps the name and address the card knows',async()=>{
 let down=false;const fake=fakeBridge();
 const app=await harness({bridge:(url,body)=>down&&url==='/api/bridge'?{status:503,body:{error:'bridge unavailable',reason:'unavailable',ip:'192.168.1.41',pairing_until:null,now:1000}}:fake.api(url,body)});
 fake.clock=app.now;down=true;
 await app.click(bridgeToggle(app));
 assert.match(cardText(app),/The bridge did not answer/);
 assert.equal(app.$('#bridge-card .bridge-head b').textContent,'Lights can communicate','the last name read');
 assert.equal(app.$('#bridge-card .bridge-head span').textContent,'192.168.1.41','the address Light Studio is configured with');
 await app.click(pressButton(app));
 assert.equal(app.$('#bridge-card .note.bad'),null);
 assert.equal(app.$('#bridge-card .bridge-head span').textContent,'192.168.1.41');assert.equal(toggleText(app),'0:30');
});

test('a missing or refused token is reported in its own words',async()=>{
 const {app}=await bridgeApp({fail:'token'});
 await app.click(bridgeToggle(app));await app.click(pressButton(app));
 assert.match(app.$('#bridge-card .note.bad').textContent,/Light Studio has no access to the bridge's link button\. Restart the core and try again\./);
 assert.doesNotMatch(app.$('#bridge-card').innerHTML,/token/i);
});

test('an older server without the bridge route still opens the card with a clear note',async()=>{
 const app=await harness();
 assert.equal(toggleText(app),'Bridge');
 await app.click(bridgeToggle(app));
 assert.match(cardText(app),/The bridge did not answer/);
 assert.equal(pressButton(app).textContent.trim(),'Link button');
});

test('the Bridge button has a tooltip that adds to its label; inside the card only the button has one',async()=>{
 const {app}=await bridgeApp();
 app.run('annotateTooltips()');
 assert.equal(bridgeToggle(app).dataset.tooltip,'Press the link button for the Hue app or a Sync Box');
 await app.click(bridgeToggle(app));app.run('annotateTooltips()');
 assert.equal(bridgeToggle(app).dataset.tooltip,undefined);
 assert.deepEqual(app.$('#bridge-card').querySelectorAll('[data-tooltip]').map(n=>n.dataset.bridge),['press'],'the Link button says what it is for');
});

// A fresh install: the server keeps the skipped steps, the page reads what is connected.
function freshInstall(options={}){
 const state={card:{open:true,have:['govee','hue','box','home'],skipped:[],app:false,box:false},hue:{state:'none'},home:{state:'not-added',setupCode:'000-00-000',qr:[]},box:{state:'none'},saved:[]};
 const first='room-00000001';
 return {state,start:()=>harness({layout:null,rooms:{rooms:[{id:first,name:'Office'}],sync:null,lights:{},assigned:{},placed:{}},
  hueBridge:url=>url.endsWith('/find')?{bridges:[]}:state.hue,appleHome:()=>state.home,syncBox:url=>url.endsWith('/find')?{boxes:[]}:state.box,
  bridge:()=>({name:'Bridge',ip:'192.168.1.40',now:1000,pairing_until:null}),
  setup:body=>{if(body){state.saved.push(body);if(body.closed)state.card={open:false};else Object.assign(state.card,body)}return state.card},...options})};
}
const setupTitle=app=>app.$('#setup-title')?.textContent;
const setupAction=(app,id)=>app.click(app.$('#setup [data-setup="'+id+'"]'));

test('the setup window leads a fresh install through the steps and closes for good',async()=>{
 const {state,start}=freshInstall(),app=await start(),card=app.$('#setup');
 assert.equal(card.hidden,false);assert.equal(app.$('#bridge').inert,true,'the rest of the page waits');
 assert.equal(setupTitle(app),'Connect the Hue bridge');assert.match(card.textContent,/1 of 5/);
 assert.match(card.textContent,/None found on this network/,'the search starts by itself, in the window');
 assert.equal(app.$('#bridge-card').hidden,true);
 await setupAction(app,'skip');
 assert.deepEqual(state.saved,[{skipped:['hue']}]);assert.equal(setupTitle(app),'Add your lamps');
 assert.match(card.textContent,/Philips HueConnect the Hue bridgeGoveeThird/);
 await setupAction(app,'hue');assert.equal(setupTitle(app),'Connect the Hue bridge');await setupAction(app,'skip');
 // Back leads to the step that was left; one that is done elsewhere moves on by itself.
 await setupAction(app,'back');
 assert.equal(setupTitle(app),'Connect the Hue bridge');assert.deepEqual(state.saved.at(-1),{skipped:[]});
 state.hue={state:'paired',name:'Hue',ip:'192.168.1.20'};await app.advance(3000);
 assert.equal(setupTitle(app),'Add your lamps');
 await setupAction(app,'skip');assert.equal(setupTitle(app),'Add this bridge to the Hue app');
 assert.match(card.textContent,/choose Bridge \(192\.168\.1\.40\)/);
 assert.equal(app.document.activeElement.id,'setup-title','a new step does not keep the focus on Skip');
 app.run('annotateTooltips()');assert.equal(card.querySelector('[data-tooltip]'),null,'the window says it all');
 await app.click(card.querySelector('[data-bridge="press"]'));
 assert.equal(app.requests.bridge.at(-1).url,'/api/bridge/pairing');
 state.card.app=true;await app.advance(3000);assert.equal(setupTitle(app),'Connect the Sync Box');
 await setupAction(app,'skip');assert.match(card.querySelector('.ah-code').textContent,/000-00-000/);
 assert.match(card.querySelector('footer').textContent,/^Continues by itself once connectedSkip$/);
 state.home={state:'added'};await app.advance(3000);
 assert.equal(setupTitle(app),'Ready');assert.match(card.textContent,/Hue bridgeConnectedLampsSkippedHue appLinkedSync BoxSkippedApple HomeAdded/);
 await setupAction(app,'close');
 assert.deepEqual(state.saved.at(-1),{closed:true});assert.equal(card.hidden,true);assert.equal(app.$('#bridge').inert,false);
 await app.advance(10000);assert.equal(card.hidden,true);
});

test('the setup window asks what the owner has and shows only the steps for that',async()=>{
 const {state,start}=freshInstall();state.card.have=null;
 const app=await start(),card=app.$('#setup'),names=()=>card.querySelectorAll('.setup-pick:not(.away)').map(n=>n.textContent);
 const pick=id=>app.click(card.querySelector('[data-setup-have="'+id+'"]'));
 assert.equal(setupTitle(app),'What do you have?');assert.deepEqual(names(),['Philips Hue lamps','Hue Sync Box','Govee lamps']);
 await pick('govee');assert.deepEqual(names(),['Philips Hue lamps','Hue Sync Box','Govee lamps','Apple Home'],'it is for Govee lamps');
 const row=card.querySelector('[data-setup-have="home"]');
 await pick('home');await app.advance(3000);assert.equal(card.querySelector('[data-setup-have="home"]'),row,'the rows stay, so they can animate');
 assert.equal(card.querySelectorAll('[aria-checked="true"]').length,2,'a poll keeps the choice');
 await setupAction(app,'have');
 assert.deepEqual(state.saved,[{have:['govee','home']}]);assert.equal(setupTitle(app),'Add your lamps');
 assert.match(card.textContent,/1 of 2.*LAN Control/);
 // Without lamps there is no step for them.
 await setupAction(app,'back');await pick('govee');await pick('box');await setupAction(app,'have');
 assert.match(card.textContent,/^Add this bridge to the Hue app1 of 2/);await setupAction(app,'back');await pick('box');await pick('govee');await setupAction(app,'have');
 // The answers can be changed.
 await setupAction(app,'back');
 await pick('govee');await pick('hue');await setupAction(app,'have');
 assert.deepEqual(state.saved.at(-1),{have:['hue']},'Apple Home goes with the Govee lamps');
 assert.match(card.textContent,/^Connect the Hue bridge1 of 3/);
 await setupAction(app,'skip');assert.doesNotMatch(card.textContent,/LAN Control/);
});

test('the setup window places the chosen lamps and connects them one after another',async()=>{
 const id=c=>'device-'+c.repeat(32),sent=[],on=[];let release;
 const {state,start}=freshInstall({discovery:{connected:true,providers:{},devices:[discovered({id:id('a'),name:'A'}),discovered({id:id('b'),name:'B'})]},
  live:()=>liveOk({lights:on.map(id=>({id,provider:'govee'}))}),
  lights:(url,body)=>{sent.push(body.id);return new Promise(done=>{release=()=>done({status:200,body:{accepted:true}})})}});
 state.card.have=['govee'];
 const app=await start(),card=app.$('#setup'),add=()=>app.click(card.querySelector('[data-setup-lamp]'));
 assert.match(card.textContent,/AH6076 · 7 zonesAdd/);
 // One change at a time: the next lamp waits for the answer to the last.
 await add();await add();await app.advance(500);
 assert.deepEqual(sent,[id('a')],'one request at a time');
 const places=json(app,'lamps.map(l=>l.x)');assert.equal(new Set(places).size,2,'each has its own place');
 assert.equal(app.run('menuOpen'),false,'no card opens behind the window');
 // The server queues the changes, so the next one goes as soon as the last is answered.
 release();await app.advance(100);assert.deepEqual(sent,[id('a'),id('b')]);
 release();await app.advance(100);assert.deepEqual(sent,[id('a'),id('b')],'one request per lamp');
 assert.equal(card.querySelectorAll('.lp-status.ok').length,0);
 on.push(id('a'));await app.advance(500);
 assert.equal(card.querySelectorAll('.lp-status.ok').length,1);
 await setupAction(app,'skip');assert.match(card.textContent,/Ready.*LampsConnecting 1…/,'a lamp counts once the core has it');
 on.push(id('b'));await app.advance(500);
 assert.match(card.textContent,/Ready.*Lamps2 added/);assert.doesNotMatch(card.textContent,/Drag/);
 const hint=app.$('#placement-hint');assert.equal(hint.hidden,true);
 await setupAction(app,'close');assert.match(hint.textContent,/^Drag each lamp/);assert.equal(hint.hidden,false);
 app.dispatch(app.stage,'pointerdown',{clientX:20,clientY:20});assert.equal(hint.hidden,true);
});

test('the setup window asks the type of a lamp without one before it places and connects it',async()=>{
 const lamp=discovered({id:'device-'+'c'.repeat(32),name:'Hallway',provider:'hue',model:'',shape:null,zones:1});
 let devices=[lamp];const sent=[];
 const {state,start}=freshInstall({discovery:()=>({connected:true,providers:{},devices}),live:()=>liveOk({lights:[]}),
  lights:(url,body)=>{sent.push(body.id);return {status:200,body:{accepted:true}}}});
 state.card.have=['govee'];
 const app=await start(),card=app.$('#setup');
 assert.match(card.textContent,/Hallway1 zoneAdd/,'no model: the zones alone');
 await app.click(card.querySelector('[data-setup-lamp]'));await app.advance(100);
 assert.match(card.textContent,/What kind of lamp is this\?Hallway/);
 assert.equal(card.querySelectorAll('[data-setup-type]').length,14);
 assert.deepEqual([json(app,'lamps.length'),sent],[0,[]],'nothing placed or connected before the answer');
 // Back returns to the lamps; the next Add asks again.
 await setupAction(app,'back');assert.ok(card.querySelector('[data-setup-lamp]'));assert.match(card.textContent,/Add your lamps/);
 await app.click(card.querySelector('[data-setup-lamp]'));
 await app.click(card.querySelector('[data-setup-type="wall"]'));await app.advance(500);
 assert.deepEqual(json(app,"lamps.map(l=>[l.id,l.shape,l.form])"),[[lamp.id,'wall','lamp']]);
 assert.deepEqual(sent,[lamp.id],'connected after the answer');
 assert.equal(card.querySelector('[data-setup-type]'),null);
 // An asked lamp that is gone closes the list and says so.
 const other=discovered({id:'device-'+'d'.repeat(32),name:'Porch',model:'H60ZZ',shape:null,zones:1});devices=[other];
 await app.advance(3000);
 await app.click(card.querySelector('[data-setup-lamp="'+other.id+'"]'));assert.ok(card.querySelector('[data-setup-type]'));
 devices=[{...other,online:false,selectable:false}];await app.advance(3000);
 assert.equal(card.querySelector('[data-setup-type]'),null);
 assert.match(app.$('#toast').textContent,/Porch cannot be added now · Offline/);
});

test('the Sync Box step adds a display, saves it and puts the box in the room first',async()=>{
 const order=[],{state,start}=freshInstall({roomPost:(action,body,server)=>{order.push(action,!!server.layout?.screen);server.index.sync=body.room},
  syncBox:url=>{if(url.endsWith('/find'))return {boxes:[{name:'Sync Box',ip:'192.168.1.30'}]};if(url.endsWith('/pair'))state.box={state:'connecting',name:'Sync Box',ip:'192.168.1.30',remaining:30};return state.box}});
 state.card.skipped=['hue','lamps','home','app'];const app=await start(),card=app.$('#setup');
 assert.equal(setupTitle(app),'Connect the Sync Box');assert.deepEqual(order,[],'looking for it changes nothing');
 await app.click(card.querySelector('[data-box-ip]'));
 assert.deepEqual(order,[]);assert.match(card.textContent,/go to the Sync Box and hold its button/);
 await app.click(card.querySelector('[data-box="go"]'));
 assert.deepEqual(order,['sync-box',true]);
 assert.ok(app.stage.querySelector('[data-select="box"]'),'the box is drawn in the room');
 assert.match(card.textContent,/Waiting for the button…/);assert.equal(app.$('#box-card').hidden,true);
 // Connected to Light Studio, the box still has to pair with our bridge.
 state.box={state:'ready',name:'Sync Box',ip:'192.168.1.30',syncing:false};await app.advance(6000);
 assert.equal(setupTitle(app),'Link the Sync Box');assert.ok(card.querySelector('[data-bridge="press"]'));
 state.card.box=true;await app.advance(3000);assert.equal(setupTitle(app),'Ready');
});

test('the setup window keeps the order of the choices, the last known links and a failed first read',async()=>{
 const sent=[],release=[];let down=true;const {state,start}=freshInstall({setup:body=>{
  if(down)return {status:503,body:{}};
  if(!body)return state.card;
  sent.push(body.skipped);return new Promise(done=>release.push(()=>{Object.assign(state.card,body);done({...state.card})}))}});
 const app=await start(),card=app.$('#setup');
 assert.equal(card.hidden,true);down=false;await app.advance(3000);assert.equal(card.hidden,false,'a failed first read is asked again');
 await setupAction(app,'skip');await setupAction(app,'skip');
 assert.deepEqual(sent,[['hue']],'the next save waits');assert.equal(setupTitle(app),'Add this bridge to the Hue app');
 release.shift()();await app.advance(0);assert.deepEqual(sent,[['hue'],['hue','lamps']]);
 release.shift()();await app.advance(0);
 state.card.app=true;await app.advance(3000);assert.equal(setupTitle(app),'Connect the Sync Box');
 state.card.app=null;await app.advance(3000);assert.equal(setupTitle(app),'Connect the Sync Box','a bridge that does not answer changes nothing');
});

test('a poll that waited for a save does not bring the setup window back after Done',async()=>{
 const saves=[],reads=[];let hold=false;const {state,start}=freshInstall({setup:body=>{
  const answer=()=>structuredClone(state.card);
  if(!hold)return answer();
  if(!body){const seen=answer();return new Promise(done=>reads.push(()=>done(seen)))}
  return new Promise(done=>saves.push(()=>{if(body.closed)state.card={open:false};else Object.assign(state.card,body);done(answer())}));
 }});
 state.card.have=['box'];state.card.skipped=['app'];const app=await start();hold=true;
 await setupAction(app,'skip');assert.equal(setupTitle(app),'Ready');
 // The poll starts while Skip is being saved; Done is chosen while it waits.
 await app.advance(3000);await setupAction(app,'close');
 saves.shift()();await settle();assert.equal(reads.length,1);
 saves.shift()();await settle();assert.equal(app.$('#setup').hidden,true);
 reads.shift()();await settle();assert.equal(app.$('#setup').hidden,true);
});

test('the setup window leaves Apple Home out without HomeKit power, and stays away when closed',async()=>{
 const off=freshInstall();off.state.home={state:'off'};
 assert.match((await off.start()).$('#setup').textContent,/1 of 4/);
 const closed=freshInstall();closed.state.card={open:false};
 assert.equal((await closed.start()).$('#setup').hidden,true);
 assert.equal((await harness()).$('#setup').hidden,true);
});
