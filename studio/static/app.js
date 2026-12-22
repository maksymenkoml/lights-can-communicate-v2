'use strict';
/* Light Studio: the page is the room.
 *
 * Layout edits autosave to /api/layout with If-Match revisions; a 409 refetches
 * and merges field by field. A browser draft keeps offline edits for retry.
 * /api/live telemetry only repaints existing SVG attributes: it never rebuilds
 * the layout and never saves. /api/discovery is polled only while the Lamps
 * panel is open. /api/layout is asked every 3 s while the page is idle, so a
 * layout saved elsewhere (another page, the Hue app) shows without a reload. */

const $=selector=>document.querySelector(selector);
const clone=value=>structuredClone(value);
const esc=value=>String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const clamp=(v,a=0,b=1)=>Math.max(a,Math.min(b,v));
const store={
 get(key){try{return localStorage.getItem(key)}catch{return null}},
 set(key,value){try{localStorage.setItem(key,value);return true}catch{return false}},
 remove(key){try{localStorage.removeItem(key)}catch{}}
};
function readJson(key){try{return JSON.parse(store.get(key))}catch{return null}}

// ---------------------------------------------------------------- model --
const ROOM_KEY='light-studio-room-v1';
// Each room keeps its own browser draft; the first room keeps the draft from before rooms.
const FIRST_ROOM='room-00000001',ROOM_ID=/^room-[0-9a-f]{8}$/;
const draftKey=id=>!id||id===FIRST_ROOM?'light-studio-grid-v3':'light-studio-grid-v3:'+id;
// The room this browser edits; the server's first room until the rooms are known.
let currentRoom=ROOM_ID.test(store.get(ROOM_KEY)||'')?store.get(ROOM_KEY):null,KEY=draftKey(currentRoom);
// /api/rooms: the rooms in order, the Sync Box's room and where each light is.
// roomsKnown: the room list answered, or the page fell back to one room without it.
let roomsKnown=false,roomsInfo=null,roomsOpen=false,roomEditing=null,roomAdding=false,roomConfirm=null,roomNote=null,roomDragged=null,roomLayouts={},moveOpen=false,typeOpen=false;
const SAVE_DELAY_MS=300,RETRY_MS=3000,DISCOVERY_POLL_MS=3000,LAYOUT_POLL_MS=3000;
// About 20 updates a second: Sync frames arrive at 15-25 Hz and a loopback answer takes a few ms.
const LIVE_POLL_MS=50,LIVE_DEADLINE_MS=1000,LIVE_FRESH_MS=1500;
const STEP=5,MAX_ROWS=12,DESK_CENTER=100,FLOOR_ANCHOR=60;
const MONITOR='hue-monitor';
// Adapter keys of the six enrolled lamps: the Govee light id or the Hue role name.
// The six role lamps; the adapter names each by its registry light id.
const ROLES={'govee-left':'govee-left','govee-right':'govee-right','hue-monitor':'hue-monitor','play-left':'play-left','play-center':'play-center','play-right':'play-right'};
// How the six migrated lamps are drawn: their rows store no shape, name or model.
// None of them is required; a room can hold any set of lamps, or none. A row or the
// placement gives the position; scale is the first brightness correction.
const MIGRATED=[
 {id:'govee-left',name:'Govee Left',model:'H6076',shape:'floor',zones:7,scale:65},
 {id:'govee-right',name:'Govee Right',model:'H6076',shape:'floor',zones:7,scale:65},
 {id:'hue-monitor',name:'Monitor Strip',model:'Hue LCX006',shape:'strip',zones:9,scale:100},
 {id:'play-left',name:'Hue Play Left',model:'Hue Play',shape:'bar',zones:1,scale:100},
 {id:'play-center',name:'Hue Play Center',model:'Hue Play',shape:'bar',zones:1,scale:50},
 {id:'play-right',name:'Hue Play Right',model:'Hue Play',shape:'bar',zones:1,scale:100}
];
// Lamp types (the layout's shape): how a light looks and where it is mounted, from
// lights_can_communicate_v2_core/lamp_types.TYPES. /api/discovery serves them with the
// catalog; this copy draws a layout before it answers. lens_cm is the height of the light
// above its anchor, where Sync samples the screen; a floor-mount light's lens is measured
// from its base on the floor.
const TYPE_FALLBACK={"floor":{"mount":"floor","height_cm":136,"width_cm":20,"lens_cm":70},"uplighter":{"mount":"floor","height_cm":173,"width_cm":30,"lens_cm":166},"floor-shade":{"mount":"floor","height_cm":150,"width_cm":40,"lens_cm":120},"table":{"mount":"surface","height_cm":30,"width_cm":18,"lens_cm":17},"strip":{"mount":"wall","height_cm":3,"width_cm":null,"lens_cm":0},"bar":{"mount":"free","height_cm":4,"width_cm":25,"lens_cm":0},"bulb":{"mount":"free","height_cm":12,"width_cm":7,"lens_cm":0},"spot":{"mount":"free","height_cm":10,"width_cm":8,"lens_cm":0},"pendant":{"mount":"ceiling","height_cm":30,"width_cm":30,"lens_cm":0},"ceiling":{"mount":"ceiling","height_cm":8,"width_cm":35,"lens_cm":0},"wall":{"mount":"wall","height_cm":20,"width_cm":15,"lens_cm":0},"panels":{"mount":"wall","height_cm":25,"width_cm":25,"lens_cm":0},"string":{"mount":"wall","height_cm":5,"width_cm":300,"lens_cm":0},"other":{"mount":"free","height_cm":15,"width_cm":15,"lens_cm":0}};
const MOUNTS=['floor','surface','wall','ceiling','free'];
const TYPE_LABELS={floor:'Floor lamp',uplighter:'Uplighter floor lamp','floor-shade':'Floor lamp with shade',table:'Table lamp',strip:'Light strip',bar:'Light bar',bulb:'Bulb',spot:'Spotlight',pendant:'Pendant',ceiling:'Ceiling light',wall:'Wall light',panels:'Panels',string:'String lights',other:'Other'};
// takeTypes replaces the table and never changes it, so the built-in one is used as is.
let TYPES=TYPE_FALLBACK,SHAPES=Object.keys(TYPES);
// The served vocabulary replaces the copy when every entry is well formed; 'other' always
// stays. It answers whether the vocabulary changed.
function takeTypes(value){
 if(!value||typeof value!=='object'||Array.isArray(value))return false;
 const size=v=>typeof v==='number'&&Number.isFinite(v)&&v>0&&v<=400,next={};
 for(const [id,t] of Object.entries(value)){
  if(!/^[a-z][a-z0-9-]{0,31}$/.test(id)||!t||typeof t!=='object'||!MOUNTS.includes(t.mount)||!size(t.height_cm)||!(t.width_cm===null||size(t.width_cm))||!(typeof t.lens_cm==='number'&&Number.isFinite(t.lens_cm)&&Math.abs(t.lens_cm)<=400))return false;
  next[id]={mount:t.mount,height_cm:t.height_cm,width_cm:t.width_cm,lens_cm:t.lens_cm};
 }
 next.other??=TYPE_FALLBACK.other;
 if(JSON.stringify(next)===JSON.stringify(TYPES))return false;
 TYPES=next;SHAPES=Object.keys(next);return true;
}
// A type the page does not know reads as 'other'.
const knownShape=shape=>SHAPES.includes(shape)?shape:'other';
const typeOf=shape=>TYPES[shape]??TYPES.other??TYPE_FALLBACK.other;
const typeLabel=shape=>TYPE_LABELS[shape]??String(shape).replace(/-/g,' ').replace(/^./,c=>c.toUpperCase());
const realDevice=id=>/^device-[a-f0-9]{32}$/.test(id||'');
// A lamp the core can drive: a discovered device or one of the six migrated lamps.
const linkable=id=>realDevice(id)||MIGRATED.some(s=>s.id===id);
const virtualDevice=id=>/^virtual-[a-z0-9]{1,32}$/.test(id||'');
const isRole=id=>Object.hasOwn(ROLES,id);
// Lights enrolled in the core, from /api/live: the six migrated lamps always are; a
// device row is connected while the adapter lists it.
let enrolled=new Map();
const connected=l=>isRole(l.id)||enrolled.has(l.id);
const goveeLight=id=>/^govee-/.test(id)||enrolled.get(id)?.provider==='govee';
// The core name store keeps one name per enrolled lamp (Hue up to 32 characters, Govee up
// to 64); a drawn lamp's name belongs to the layout (up to 35).
const nameLimit=id=>virtualDevice(id)?35:goveeLight(id)?64:32;
// A lamp's name can be changed while the core drives it, and a drawn lamp's always.
const nameEditable=l=>virtualDevice(l.id)||linkable(l.id)&&!l.unbound;
let storeNames={};
// A lamp shows its name from the store when it has one, else its own: the six lamps'
// built-in names and a discovered lamp's name from its row. The row's own name stays
// what the layout saves (rowName), so a followed or typed name never changes a layout.
function showNames(){
 let changed=false;
 for(const l of lamps){
  const name=virtualDevice(l.id)?undefined:storeNames[l.id];
  if(name!==undefined&&name!==l.name){l.rowName??=l.name;l.name=name;changed=true}
 }
 return changed;
}
function takeNames(names){
 const next={};
 for(const [id,name] of Object.entries(names??{}))if((isRole(id)||realDevice(id))&&typeof name==='string'&&name)next[id]=name;
 storeNames=next;
 if(showNames()&&!drag){render();paintPanel()}
}
async function refreshNames(){
 try{
  const r=await fetch('/api/names',{cache:'no-store'});if(!r.ok)return;
  const b=await r.json();if(b&&typeof b.names==='object'&&b.names&&!Array.isArray(b.names))takeNames(b.names);
 }catch{}
}
// The drawing form: the monitor strip wraps the monitor; other strips draw as bars. The floor
// column and the table lamp have their own drawing; every other type draws a placeholder ('lamp').
const formOf=(id,shape)=>id===MONITOR?'strip':shape==='floor'||shape==='table'?shape:shape==='strip'||shape==='bar'?'bar':'lamp';
// Where a light stands: the floor column on the floor, a table lamp on a top; strips and bars
// keep their free placement; a placeholder follows its type's mount.
const mountOf=l=>l.form==='floor'?'floor':l.form==='table'?'surface':l.form==='lamp'?typeOf(l.shape).mount:'free';
// A floor-mount light's height (h) is its base on the floor; its saved anchor is FLOOR_ANCHOR above it.
const onFloor=l=>mountOf(l)==='floor';
// A surface light (a table lamp) stands on its foot: on a top or the floor.
const onSurface=l=>mountOf(l)==='surface';
// The lamp that wraps the monitor: the Monitor Strip, or in a room without it the first
// connected light strip (a Hue gradient strip is made for a screen). Any other strip
// draws as a bar.
// Without a display nothing is wrapped: every strip draws as a bar at its own place.
const wrapOf=(list,env=environment)=>env.display?list.find(l=>l.id===MONITOR)||list.find(l=>l.shape==='strip'&&l.enabled!==false):undefined;
// During Sync a lamp takes screen colour, keeps its own light, or (role lamps only) is switched off.
const SYNC_ROLES=['sync','own','off'];
function migratedLamp(s){return {...clone(s),sceneScale:s.scale,form:formOf(s.id,s.shape),vertical:false,enabled:true,syncRole:'sync',unbound:false}}
// The Sync Box lies on the desktop of its room, 18 cm wide and 3.5 cm high from the front.
// Until it is dragged it sits right of the monitor stand and follows the monitor; a dragged
// box keeps its own place (desk-centred cm, like the lamps), stored as the layout's syncBox.
const BOX_W=18,BOX_H=3.5,BOX_GAP=30;
// On the desktop it stays on the desk; without a desk it lies on the floor under the display.
function clampBoxX(x,env=environment){const c=env.desk?env.deskX??0:0,edge=env.desk?Math.floor((env.width/2-BOX_W/2-2)/STEP)*STEP:X_LIMIT;return clamp(Math.round(x/STEP)*STEP,c-edge,c+edge)}
function boxX(env=environment){
 // The monitor: the strip lamp that carries it when there is one, else the screen.
 const monitor=env===environment?strip():env.screen;
 return clampBoxX(env.box?env.box.x:(monitor?.x??0)+BOX_GAP,env);
}
function defaults(){
 // A new room is empty: lamps are placed from the Found list, furniture is added.
 // The desk and display sizes are kept for when they are added.
 const environment={desk:false,display:false,deskX:0,deskDepth:0,deskDeep:PIECE_DEEP.desk.fallback,cabinets:[],width:160,height:85,inches:32,screen:{x:0,h:110,d:0},seat:defaultSeat(0),zones:{sync:null,scene:null},fade:{sync:true,scene:false}};
 return {room:'Office',environment,lamps:[]};
}
function monitorWidthCm(inches){return inches*2.54*16/Math.hypot(16,9)}
function minimumHeight(l,env=environment){if(onFloor(l)||onSurface(l))return 0;if(l.form==='strip')return Math.ceil((env.inches*2.54*9/Math.hypot(16,9)/2+4.8)/5)*5;return l.vertical?15:5}
// Layout anchors must stay within x -200..400 cm and height 0..300 cm (desk_layout);
// a floor lamp's anchor is its bottom + 60 cm.
const X_LIMIT=300,ROOM_HEIGHT=300;
function maximumHeight(l){return onFloor(l)?ROOM_HEIGHT-FLOOR_ANCHOR:ROOM_HEIGHT}
// A ceiling light hangs just below the ceiling, its middle half its height below it.
function ceilingHeight(l){return Math.floor((ROOM_HEIGHT-Math.max(STEP,typeOf(l.shape).height_cm/2))/STEP)*STEP}
const clampX=l=>{l.x=clamp(Math.round(l.x/5)*5,-X_LIMIT,X_LIMIT)};
function clampFixture(l,env=environment){clampX(l);l.d=clamp(Math.round(finite(l.d,0,ROOM_DEPTH,DEPTH_DEFAULTS.free)/5)*5,0,ROOM_DEPTH);l.h=clamp(Math.round(l.h/5)*5,minimumHeight(l,env),maximumHeight(l))}
const deskPiece=(env=environment)=>env.desk?{kind:'desk',x:env.deskX??0,width:env.width,height:env.height,depth:env.deskDepth??0,deep:env.deskDeep??PIECE_DEEP.desk.fallback}:null;
// A piece's footprint on the floor: its width about x and, front to back, from its back edge
// (depth) to its front edge. A piece from before version 9 stands at the wall.
const pieceBack=p=>p.depth??0,pieceFront=p=>pieceBack(p)+(p.deep??PIECE_DEEP[p.kind]?.fallback??PIECE_DEEP.cabinet.fallback);
const covers=(p,x,d)=>!!p&&Math.abs(x-p.x)<=p.width/2&&(d??0)>=pieceBack(p)&&(d??0)<=pieceFront(p);
// A depth kept on a piece, on the five-cm grid.
const ontoPiece=(d,p)=>clamp(d,pieceBack(p),pieceBack(p)+Math.floor((pieceFront(p)-pieceBack(p))/STEP)*STEP);
// A table lamp placed or moved snaps to the top under its foot nearest to its height: a
// nightstand, the desk or the floor. A loaded lamp keeps its saved height.
function surfaceNear(x,d,h,env=environment){
 const tops=[0,...[deskPiece(env),...(env.cabinets??[])].filter(p=>covers(p,x,d)).map(p=>p.height)];
 return tops.reduce((best,t)=>Math.abs(t-h)<Math.abs(best-h)||Math.abs(t-h)===Math.abs(best-h)&&t>best?t:best);
}
// Cabinets ("Nightstand" in the page) stand anywhere on the floor at any size in range.
const CABINET={name:'Nightstand',width:[20,300],height:[20,150]},MAX_PIECES=12;
const cabinetOf=id=>(environment.cabinets??[]).find(c=>c.id===id);
const isCabinet=id=>!!cabinetOf(id);
const finite=(v,lo,hi,fallback)=>typeof v==='number'&&Number.isFinite(v)?clamp(v,lo,hi):fallback;
// A Govee lamp's colour calibration: slider positions, zero is neutral and not stored.
const CALIBRATION={warmth:[-100,100],tint:[-100,100],lowLight:[0,100]};
function calibrationOf(v){const c={};for(const [k,[lo,hi]] of Object.entries(CALIBRATION))c[k]=Math.round(finite(v?.[k],lo,hi,0));return c}
const calibrated=c=>!!c&&Object.keys(CALIBRATION).some(k=>c[k]);
// Layout version 9 adds depth: cm from the front wall, 0..300 on the same five-cm grid as x
// and height. Every light and the screen have a depth, every piece has a depth (its back
// edge) and a size front to back (deep), and a room with a screen has the seat, the
// owner's eye (not drawn: it follows the screen). Version 8 lists the room's furniture and the screen stands on one piece.
// Older files had one desk at the room axis and a monitor on it; all of them read as
// the current version, with the depths the server gives them (bridge/desk_layout.py).
// Version 10 leaves the owner names of the role lamps to the name store: role rows carry
// no name, and the name of an older file's role row is not read.
const LAYOUT_VERSION=10,MIGRATED_DESK='piece-00000001',DISPLAY_INCHES=[19,100];
const ROOM_DEPTH=300,SEAT_HEIGHT=[80,200],SEAT_DEFAULT={depth:130,height:115};
const DEPTH_DEFAULTS={onPiece:20,free:30,screenOnPiece:15};
// The front-to-back size of a piece: its range, and the size of a piece from before version 9.
const PIECE_DEEP={desk:{range:[40,120],fallback:70},cabinet:{range:[20,80],fallback:40}};
const FOREIGN_ROOM='Light Studio cannot edit the furniture of this room yet';
// The seat starts below the screen's centre (room x). Light Studio does not draw it or let it
// be moved: it keeps its place relative to the screen (seatStart and seatFollow), and Sync
// projects from it.
function defaultSeat(x){return {x,d:SEAT_DEFAULT.depth,h:SEAT_DEFAULT.height}}
const clampToPiece=(depth,piece)=>Math.max(piece.depth,Math.min(piece.depth+piece.deep,depth));
// Depth of a screen from before version 9: 15 cm in front of the back edge of its piece
// (kept on the piece), 0 hanging on the wall.
function defaultScreenDepth(support,furniture){
 const piece=support===null||support===undefined?null:furniture.find(p=>p.id===support);
 return piece?clampToPiece(piece.depth+DEPTH_DEFAULTS.screenOnPiece,piece):0;
}
const rowShape=row=>['govee-left','govee-right'].includes(row.id)?'floor':['play-left','play-center','play-right'].includes(row.id)?'bar':row.shape;
// Depth of a row from before version 9: the monitor strip takes the screen's; a bar (a Play) over
// a piece or a table lamp on its top stands 20 cm in front of the piece's back edge; any
// other light is 30 cm from the wall.
function defaultRowDepth(row,furniture,screenDepth){
 if(row.id===MONITOR&&screenDepth!==undefined)return screenDepth;
 return placedDepth(rowShape(row),{x:row.positionCm.x,h:row.positionCm.height},furniture);
}
// A layout of any version as the current one. An older one gets the depths the server would
// give it, and its role rows lose their names.
function currentLayout(data){
 if(!data||typeof data!=='object'||![3,4,5,6,7,8,9,LAYOUT_VERSION].includes(data.version)||!Array.isArray(data.devices))return null;
 const result=clone(data);
 if(data.version===LAYOUT_VERSION)return Array.isArray(data.furniture)?result:null;
 for(const row of result.devices)if(row&&typeof row==='object'&&isRole(row.id))delete row.name;
 if(data.version===9){result.version=LAYOUT_VERSION;return Array.isArray(data.furniture)?result:null}
 if(data.version<8){
  if(!data.desk||typeof data.desk!=='object')return null;
  // Before version 7 the screen was monitorInches and the monitor row's position.
  const position=data.screen?.positionCm??data.devices.find(d=>d?.id===MONITOR)?.positionCm;
  delete result.desk;delete result.monitorInches;
  result.furniture=[{id:MIGRATED_DESK,kind:'desk',x:DESK_CENTER,width:data.desk.width,height:data.desk.height}];
  result.screen={positionCm:clone(position),inches:data.screen?.inches??data.monitorInches,on:MIGRATED_DESK};
 }else if(!Array.isArray(data.furniture))return null;
 result.version=LAYOUT_VERSION;
 for(const piece of result.furniture)if(piece&&typeof piece==='object'){piece.depth=0;piece.deep=PIECE_DEEP[piece.kind]?.fallback??PIECE_DEEP.desk.fallback}
 const furniture=result.furniture.filter(p=>p&&typeof p==='object');
 let screenDepth;
 if(result.screen&&result.screen.positionCm&&typeof result.screen.positionCm==='object'){
  screenDepth=defaultScreenDepth(result.screen.on,furniture);
  result.screen.positionCm.depth=screenDepth;
  result.seat={x:result.screen.positionCm.x,...SEAT_DEFAULT};
 }
 for(const row of result.devices)if(row&&typeof row==='object'&&row.positionCm&&typeof row.positionCm==='object')
  row.positionCm.depth=defaultRowDepth(row,furniture,screenDepth);
 return result;
}
// The piece the screen stands on.
const supportOf=layout=>layout?.screen?layout.furniture?.find(p=>p?.id===layout.screen.on)??null:null;
// The furniture this page draws: at most one desk, where it stands, any cabinets, and one
// display on the desk or, in a room without a desk, hanging. A display on a cabinet is not
// drawn yet.
function drawnFurniture(data){
 if(!data||data.furniture.some(p=>!p||!['desk','cabinet'].includes(p.kind)))return undefined;
 const desks=data.furniture.filter(p=>p.kind==='desk'),desk=desks[0]??null;
 if(desks.length>1||data.screen&&(desk?data.screen.on!==desk.id:data.screen.on!==null))return undefined;
 return {desk,cabinets:data.furniture.filter(p=>p.kind==='cabinet')};
}
function fromLayout(source){
 const data=currentLayout(source),pieces=drawnFurniture(data);
 if(!data||!pieces)return null;
 const {desk}=pieces;
 const environment={desk:!!desk,display:!!data.screen,width:finite(desk?.width,80,240,160),height:finite(desk?.height,50,120,85),inches:finite(data.screen?.inches,...DISPLAY_INCHES,32),
  support:desk?.id,deskX:finite(desk?.x,-200,400,DESK_CENTER)-DESK_CENTER,
  deskDepth:finite(desk?.depth,0,ROOM_DEPTH,0),deskDeep:finite(desk?.deep,...PIECE_DEEP.desk.range,PIECE_DEEP.desk.fallback),
  cabinets:pieces.cabinets.map(p=>({id:p.id,kind:'cabinet',x:finite(p.x,-200,400,DESK_CENTER)-DESK_CENTER,width:finite(p.width,...CABINET.width,45),height:finite(p.height,...CABINET.height,55),depth:finite(p.depth,0,ROOM_DEPTH,0),deep:finite(p.deep,...PIECE_DEEP.cabinet.range,PIECE_DEEP.cabinet.fallback)})),
  zones:{sync:null,scene:null},fade:{sync:data.syncFalloff!==false,scene:data.sceneFalloff===true}};
 for(const [c,key] of [['sync','syncZone'],['scene','sceneZone']])if(validSyncZone(data[key]))environment.zones[c]=data[key].points.map(p=>({u:p.u,h:p.h}));
 const rows=new Map(data.devices.filter(r=>r&&typeof r.id==='string'&&r.positionCm&&typeof r.positionCm==='object').map(r=>[r.id,r]));
 const screenAt=data.screen?data.screen.positionCm:{x:DESK_CENTER,height:110};
 if(!screenAt||typeof screenAt!=='object')return null;
 environment.screen={x:finite(screenAt.x,-400,600,DESK_CENTER)-DESK_CENTER,h:finite(screenAt.height,-400,600,110),d:finite(screenAt.depth,0,ROOM_DEPTH,0)};
 // The seat belongs to a room with a screen; a missing one starts at its default.
 const seat=data.seat&&typeof data.seat==='object'?data.seat:{};
 environment.seat=data.screen?{x:finite(seat.x,-400,600,environment.screen.x+DESK_CENTER)-DESK_CENTER,d:finite(seat.depth,0,ROOM_DEPTH,SEAT_DEFAULT.depth),h:finite(seat.height,...SEAT_HEIGHT,SEAT_DEFAULT.height)}:defaultSeat(environment.screen.x);
 if(typeof data.syncBox?.x==='number'&&Number.isFinite(data.syncBox.x))environment.box={kind:'box',x:clampBoxX(data.syncBox.x-DESK_CENTER,environment),h:0};
 const place=(lamp,row)=>{
  lamp.x=finite(row.positionCm.x,-400,600,DESK_CENTER)-DESK_CENTER;
  const height=finite(row.positionCm.height,-400,600,0);
  lamp.h=onFloor(lamp)?height-FLOOR_ANCHOR:height;
  lamp.d=finite(row.positionCm.depth,0,ROOM_DEPTH,DEPTH_DEFAULTS.free);
  lamp.scale=Math.round(finite(row.scale,0,100,lamp.scale));
  // The correction without Sync is the lamp's own value; a row without it starts from the Sync one.
  lamp.sceneScale=Math.round(finite(row.sceneScale,0,100,lamp.scale));
  lamp.calibration=calibrationOf(row.calibration);
  lamp.vertical=row.orientation==='vertical';lamp.enabled=row.enabled!==false;lamp.syncRole=SYNC_ROLES.includes(row.syncRole)&&(row.syncRole!=='off'||isRole(row.id))?row.syncRole:'sync';
  clampFixture(lamp,environment);return lamp;
 };
 const lamps=[];
 for(const row of data.devices){
  if(lamps.length>=MAX_ROWS)break;
  const real=realDevice(row?.id),virtual=virtualDevice(row?.id),migrated=MIGRATED.find(s=>s.id===row?.id);
  if(!real&&!virtual&&!migrated||!rows.has(row.id)||lamps.some(l=>l.id===row.id))continue;
  if(migrated){lamps.push(place(migratedLamp(migrated),row));continue}
  const shape=knownShape(row.shape);
  const zones=real&&Number.isInteger(row.zones)?clamp(row.zones,1,32):shape==='floor'?7:shape==='strip'?9:1;
  lamps.push(place({id:row.id,name:String(row.name??'New lamp').slice(0,real?80:35),model:real?String(row.model||'').slice(0,64):'Layout only',shape,form:formOf(row.id,shape),zones,unbound:true,scale:80},row));
 }
 return {room:typeof data.room==='string'&&data.room?data.room.slice(0,40):'Office',environment,lamps};
}
// The seat in layout coordinates, in the server's key order.
function packSeat(env){const seat=env.seat??defaultSeat(env.screen.x);return {x:seat.x+DESK_CENTER,depth:seat.d,height:seat.h}}
// A lamp being disconnected is saved as placed: the server takes its row out of the saved
// layout when the core lets it go, so a reload before a refusal keeps it in its room.
function pack(m={room,environment,lamps}){
 const env=m.environment;
 const zone=z=>z?{version:1,points:z.map(p=>({u:p.u,h:p.h}))}:null;
 // The strip that wraps the display, when there is one, carries the screen position.
 const monitor=wrapOf(m.lamps,env)||env.screen;
 // The desk keeps its id; the display stands on it, or hangs in a room without one.
 const support=env.support??MIGRATED_DESK;
 return {version:LAYOUT_VERSION,gridStepCm:STEP,room:m.room,furniture:[...(env.desk?[{id:support,kind:'desk',x:(env.deskX??0)+DESK_CENTER,width:env.width,height:env.height,depth:env.deskDepth??0,deep:env.deskDeep??PIECE_DEEP.desk.fallback}]:[]),
  ...(env.cabinets??[]).map(c=>({id:c.id,kind:'cabinet',x:c.x+DESK_CENTER,width:c.width,height:c.height,depth:c.depth??0,deep:c.deep??PIECE_DEEP.cabinet.fallback}))],
  ...(env.display?{screen:{positionCm:{x:monitor.x+DESK_CENTER,height:monitor.h,depth:monitor.d??env.screen.d??0},inches:env.inches,on:env.desk?support:null}}:{}),
  ...(env.display?{seat:packSeat(env)}:{}),
  syncZone:zone(env.zones.sync),sceneZone:zone(env.zones.scene),syncFalloff:env.fade.sync,sceneFalloff:env.fade.scene,
  ...(env.box?{syncBox:{x:boxX(env)+DESK_CENTER}}:{}),
  // A strip that wraps the monitor in place of the Monitor Strip keeps its own saved place.
  devices:m.lamps.map(l=>({id:l.id,scale:l.scale,sceneScale:l.sceneScale,positionCm:l.barAt?{x:l.barAt.x+DESK_CENTER,height:l.barAt.h,depth:l.barAt.d??l.d??DEPTH_DEFAULTS.free}:{x:l.x+DESK_CENTER,height:onFloor(l)?l.h+FLOOR_ANCHOR:l.h,depth:l.d??DEPTH_DEFAULTS.free},orientation:l.vertical?'vertical':'horizontal',
   ...(l.enabled===false?{enabled:false}:{}),...((/^govee-/.test(l.id)||realDevice(l.id))&&calibrated(l.calibration)?{calibration:{...l.calibration}}:{}),...(syncRole(l)!=='sync'?{syncRole:syncRole(l)}:{}),
   ...(realDevice(l.id)?{shape:l.shape,name:l.rowName??l.name,model:l.model,zones:l.zones}:virtualDevice(l.id)?{shape:l.shape,name:l.name}:{})}))};
}

let room,environment,lamps;
({room,environment,lamps}=fromLayout(readJson(KEY))||defaults());
let selected=null,mode='placement',past=[],future=[],drag=null,toastTimer;
// The monitor: the strip lamp when the room has one, otherwise the screen alone.
const strip=()=>wrapOf(lamps)||environment.screen;
const activeLamps=()=>lamps.filter(l=>l.enabled!==false);
const syncRole=l=>SYNC_ROLES.includes(l.syncRole)?l.syncRole:'sync';
// The desk as a movable piece: its place and sizes live in the environment's desk fields.
function deskMover(){
 if(!environment.desk)return null;
 return {kind:'desk',get x(){return environment.deskX??0},set x(v){environment.deskX=v},get depth(){return environment.deskDepth??0},set depth(v){environment.deskDepth=v},
  get width(){return environment.width},get height(){return environment.height},get deep(){return environment.deskDeep??PIECE_DEEP.desk.fallback}};
}
function movableFixture(){
 if(selected==='box')return environment.box||{kind:'box',x:boxX(),h:0};
 if(selected==='desk')return deskMover();
 const c=cabinetOf(selected);if(c)return c;
 return selected==='monitor'?strip():lamps.find(l=>l.id===selected&&l.enabled!==false);
}
const isPiece=l=>l.kind==='cabinet'||l.kind==='desk';
// The strip that wraps the monitor follows the screen: selecting it does not move it.
const followsMonitor=l=>selected!=='monitor'&&l.form==='strip';
// What moves in depth: a light, a piece (by its back edge) and the display; the Sync Box keeps
// its own (it lies halfway into the desk).
const movesInDepth=l=>l.kind!=='box'&&!followsMonitor(l);
function depthOf(l){return isPiece(l)?pieceBack(l):l.kind==='box'?boxDepth():l.d??0}
function setDepth(l,d){if(isPiece(l))l.depth=d;else l.d=d}
const onGrid=v=>Math.round(v/STEP)*STEP;
// The display stays in the room and, on a desk, within the desk's depth, on the five-cm grid.
// On a desk it also rests on the tabletop: its lower edge is not below it.
function clampScreen(s){
 clampFixture(s);
 if(environment.desk){s.d=ontoPiece(s.d,deskPiece());s.h=Math.max(s.h,Math.ceil((deskTop()+monitorHalfCm())/STEP)*STEP)}
}
function clampSeat(s){s.x=clamp(onGrid(s.x),-X_LIMIT,X_LIMIT);s.d=clamp(onGrid(s.d),0,ROOM_DEPTH);s.h=clamp(onGrid(s.h),...SEAT_HEIGHT)}
// A piece stays in the room: on the grid, its front edge at 300 cm at most.
function clampPiece(p){p.x=clamp(onGrid(p.x),-X_LIMIT,X_LIMIT);p.depth=clamp(onGrid(p.depth),0,Math.floor((ROOM_DEPTH-(pieceFront(p)-pieceBack(p)))/STEP)*STEP)}
// A size front to back in the range of its kind that keeps the piece in the room.
function deepFor(p,v){const [lo,hi]=PIECE_DEEP[p.kind].range;return clamp(onGrid(v),lo,Math.min(hi,ROOM_DEPTH-pieceBack(p)))}
// The Sync Box moves along the desktop only; it keeps a place of its own once it has moved.
function clampMovable(l){
 if(isPiece(l)){clampPiece(l);return}
 if(l===strip()){clampScreen(l);return}
 if(l.kind!=='box'){clampFixture(l);if(onSurface(l))l.h=surfaceNear(l.x,l.d,l.h);return}
 l.x=clampBoxX(l.x);l.h=0;
 if(!environment.box&&l.x!==boxX())environment.box=l;
}
// An edit of a piece keeps what stands on it there: table lamps on its top, Plays (bars) over
// it, and on the desk the display and the Sync Box. They move with it left-right and in depth,
// a size front to back keeps them on it, and a table lamp stands on its new top or, once off
// it (narrowed or removed), on the highest top below where it stood. A drag resolves every
// step from the riders and the piece as they were when it began, so narrowing and widening
// back within one drag leaves a lamp where it was.
// A Play (bar) stands on a piece when it is in front of the back edge (one at the back edge is
// on the wall behind it) and near the top: up to 50 cm below it (older layouts saved the Plays
// low) and 30 cm above it.
const BAR_BELOW=50,BAR_ABOVE=30;
const barOn=(p,l)=>l.form==='bar'&&Math.abs(l.x-p.x)<=p.width/2&&(l.d??0)>pieceBack(p)&&(l.d??0)<=pieceFront(p)&&l.h>=p.height-BAR_BELOW&&l.h<=p.height+BAR_ABOVE;
function surfaceBelow(x,d,h){return Math.max(0,...[deskPiece(),...(environment.cabinets??[])].filter(p=>covers(p,x,d)&&p.height<=h).map(p=>p.height))}
function ridersOf(get){
 const p0=get();if(!p0)return {list:[]};
 const on=l=>onSurface(l)?covers(p0,l.x,l.d)&&l.h===p0.height:barOn(p0,l),desk=p0.kind==='desk';
 return {x0:p0.x,d0:pieceBack(p0),front0:pieceFront(p0),list:lamps.filter(on).map(l=>({id:l.id,x:l.x,d:l.d??0,h:l.h,table:onSurface(l)})),
  screen:desk&&environment.display?{x:strip().x,d:strip().d??0}:null,box:desk&&environment.box?{x:environment.box.x}:null,follow:desk?seatStart():null};
}
// The seat keeps its place relative to the screen: where the screen and the seat stood when an
// edit began, and the seat set from them once the screen has moved (clamped to the room).
function seatStart(){return environment.display&&environment.seat?{screen:{x:strip().x,d:strip().d??0},seat:{x:environment.seat.x,d:environment.seat.d}}:null}
function seatFollow(start){
 if(!start||!environment.display||!environment.seat)return;
 const seat=environment.seat,screen=strip();
 seat.x=start.seat.x+screen.x-start.screen.x;seat.d=start.seat.d+(screen.d??0)-start.screen.d;clampSeat(seat);
}
function seatRiders(get,start){
 const p=get(),dx=p?p.x-start.x0:0,dd=p?pieceBack(p)-start.d0:0;
 // A depth is brought onto the piece only when its back edge or its front edge moved: a
 // width or height edit leaves a rider that stands off the footprint where it was saved.
 const along=p&&(dd!==0||pieceFront(p)!==start.front0),onto=d=>along?ontoPiece(d+dd,p):d;
 for(const r of start.list){
  const l=lamps.find(l=>l.id===r.id);if(!l)continue;
  l.x=r.x+dx;clampX(l);l.d=p?onto(r.d):r.d;
  if(r.table)l.h=covers(p,l.x,l.d)?p.height:surfaceBelow(l.x,l.d,r.h);
 }
 if(p&&start.screen){const s=strip();s.x=start.screen.x+dx;s.d=onto(start.screen.d);clampFixture(s)}
 if(p&&start.box&&environment.box)environment.box.x=clampBoxX(start.box.x+dx);
 if(p&&start.screen)seatFollow(start.follow);
}
function keepRiders(get,edit){
 // During a drag the riders are taken once, at its first step.
 const start=drag?drag.riders??=ridersOf(get):ridersOf(get);
 edit();seatRiders(get,start);
}
function selectionFocus(){return ['monitor','box','desk'].includes(selected)||isCabinet(selected)?'[data-select="'+selected+'"][tabindex]':'[data-lamp="'+selected+'"]'}
function snapshot(){return JSON.stringify({lamps,environment})}
// A history entry holds its snapshot in s. A light change still on its way holds its entry
// by identity, so a rewrite of the snapshots (a merge, a refused or finished change) never
// loses it.
function remember(){past.push({s:snapshot()});future=[];if(past.length>40)past.shift()}
function recordChange(before){if(snapshot()===before)return;past.push({s:before});if(past.length>40)past.shift();future=[]}
function restore(s){({lamps,environment}=JSON.parse(s));if(selected&&!present(selected))selected=null;render()}
// Whether a selectable thing is in the room: a lamp, the desk, the display, the fade zone or the box.
function present(id){
 if(id==='desk')return !!environment.desk;
 if(id==='monitor')return !!environment.display;
 if(id==='zone')return !!zonePoints();
 if(id==='box')return syncHere();
 if(isCabinet(id))return true;
 return lamps.some(l=>l.id===id&&l.enabled!==false);
}
// A restored step connects the lamps it brings into the room and disconnects the ones it
// takes out. A light change in progress finishes first, so the history stays as the core has it.
function undo(){if(!past.length||historyBusy('undo'))return;const before=lamps;future.push({s:snapshot()});restore(past.pop().s);tell('Undone');reconcileAfterRestore(before,lamps)}
function redo(){if(!future.length||historyBusy('redo'))return;const before=lamps;past.push({s:snapshot()});restore(future.pop().s);reconcileAfterRestore(before,lamps)}
function historyBusy(word){const busy=changingLamp();if(busy)tell('Finishing '+busy.name+'… '+word+' after it');return !!busy}
function tell(text){$('#toast').textContent=text;$('#toast').classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').classList.remove('show'),1800)}

// ------------------------------------------------------------ live data --
let liveSnapshot=null,liveAt=-Infinity,liveRequest=null,liveGeneration=0,liveTimer,liveWatchdog,lastStatusKey='';
function liveFresh(){return !!liveSnapshot&&!document.hidden&&performance.now()-liveAt<LIVE_FRESH_MS}
const validRgb=c=>Array.isArray(c)&&c.length===3&&c.every(v=>Number.isInteger(v)&&v>=0&&v<=255);
function rgbHex(rgb){return '#'+rgb.map(v=>Math.round(clamp(v,0,255)).toString(16).padStart(2,'0')).join('')}
// Zone colours to draw (Govee bottom-to-top, strip nine anchors, Play one), or null when unlit.
// The Sync view without running Sync previews Sync on every Sync lamp from the demo picture;
// the view without Sync while Sync runs previews the lamps' own light as a demo scene.
function liveColors(l){return syncPreview()?demoColors(l):emittedColors(l)}
// What the lamp emits now, as the adapter reports it.
function emittedColors(l){
 if(l.unbound||l.enabled===false||!connected(l)||!liveFresh()||lampBlocker(l))return null;
 const row=liveSnapshot.lamps&&typeof liveSnapshot.lamps==='object'?liveSnapshot.lamps[l.id]:null;
 if(!row||typeof row!=='object'||row.online!==true||row.on!==true||row.stale!==false)return null;
 // A lamp outside Sync (another room) shows its own scene, never Sync output.
 if(row.included===false&&row.source!=='scene-output')return null;
 // The view without Sync shows the lamps' own light; a lamp that runs Sync shows the demo scene.
 if(row.source==='sync-output'&&mode!=='sync')return sceneDemoColors(l);
 if(row.source!=='scene-output'&&!(row.source==='sync-output'&&mode==='sync'))return null;
 if(!Array.isArray(row.colors)||!row.colors.length||!row.colors.every(validRgb))return null;
 const colors=Array.from({length:l.zones},(_,i)=>row.colors[row.colors.length===1?0:Math.min(i,row.colors.length-1)]);
 return colors.some(c=>c.some(v=>v>0))?colors:null;
}
const NEUTRAL_BEAM='#b5c7e6',NEUTRAL_RAY='#8e9cab';
// Light adds to the wall: a colour's hue is drawn at full strength and its
// brightness becomes opacity, so a dim zone glows faintly instead of painting it dark.
function light(c){const m=Math.max(c[0],c[1],c[2]);return m>0?{rgb:c.map(v=>v*255/m),level:Math.sqrt(m/255)}:{rgb:[0,0,0],level:0}}
const opacityText=v=>String(+v.toFixed(3));
function lampLevel(colors){return colors?Math.max(0,...colors.map(c=>light(c).level)):0}
// Average the emitted colours first, so a nearly-off zone barely shifts the hue, then take the hue.
function beamColor(colors){
 const lit=(colors||[]).filter(c=>c.some(v=>v>0));
 return lit.length?rgbHex(light([0,1,2].map(i=>lit.reduce((a,c)=>a+c[i],0)/lit.length)).rgb):NEUTRAL_BEAM;
}
// Each lens zone keeps its hue; its opacity is its brightness relative to the lamp's brightest zone.
function zoneStop(c,level){const z=light(c);return {color:rgbHex(z.rgb),opacity:level>0?opacityText(clamp(z.level/level)):'0'}}
function lampDark(l){return !liveColors(l)}
// With the demo picture every Sync lamp shows where it samples; with a live picture only lit lamps do.
function liveState(){
 if(!liveFresh())return 'unknown';
 const state=liveSnapshot.sync&&typeof liveSnapshot.sync==='object'?liveSnapshot.sync.state:undefined;
 if(liveSnapshot.connected!==true&&state!=='paused'&&state!=='hue-runtime')return 'unknown';
 return ['active','waiting','foreign','off','paused','hue-runtime'].includes(state)?state:'unknown';
}
const BLOCKER_TEXT={owner_off:'off in HomeKit',color_fenced:'color still locked',native_off:'off',native_stale:'not responding',native_foreign:'another app in control'};
const BLOCKER_HINT={owner_off:'HomeKit requests Off, so Sync keeps it off',color_fenced:'The lamp is turning on; color is allowed once power is confirmed',native_off:'The lamp reports that it is off',native_stale:'No recent response from the lamp',native_foreign:'Another app, such as Hue Sync, is streaming to Hue'};
const blockerText=b=>BLOCKER_TEXT[b.code]||'not ready';
const blockerHint=b=>BLOCKER_HINT[b.code]||'The adapter reports a problem with this lamp';
const capital=t=>t[0].toUpperCase()+t.slice(1);
function lampBlocker(l){
 const role=connected(l)?l.id:null;
 if(!role||l.unbound||!liveFresh())return null;
 const list=liveSnapshot.sync&&Array.isArray(liveSnapshot.sync.blockers)?liveSnapshot.sync.blockers:[];
 return list.find(b=>b&&typeof b==='object'&&b.role===role&&typeof b.code==='string')||null;
}
// Waiting reasons with a clearer label; any other reason keeps "Waiting for frames".
const WAIT_LABEL={native_unavailable:'Hue not responding',starting:'Starting Sync'};
function globalHealth(){
 const state=liveState(),reason=liveFresh()&&liveSnapshot.sync?liveSnapshot.sync.reason:undefined;
 const stopped=hueRuntimeStatus();if(stopped)return stopped;
 if(state==='active')return {level:'ok',short:'running',label:'Syncing',detail:'Lamps take color from the screen'};
 if(state==='off'||state==='paused')return {level:'idle',short:'not syncing',label:'Not syncing',detail:'Lamps keep their own light'};
 if(state==='foreign'||state==='waiting'&&reason==='native_foreign')return {level:'bad',short:'busy',label:'Hue busy',detail:'Close the other Hue app'};
 if(state==='waiting'){const label=typeof reason==='string'&&Object.hasOwn(WAIT_LABEL,reason)?WAIT_LABEL[reason]:'Waiting for frames';return {level:'wait',short:label.toLowerCase(),label,detail:'No image from the monitor'}}
 return {level:'unknown',short:'status unknown',label:'Sync status unknown',detail:'No reason reported yet'};
}
const levelColor={idle:'var(--unknown)',ok:'var(--ok)',wait:'var(--wait)',bad:'var(--bad)',unknown:'var(--unknown)'};
// A lamp that is off is in a normal state, not a fault: it is grey and never counts as a problem.
const OFF_CODES=new Set(['native_off','owner_off']);
const isOff=b=>OFF_CODES.has(b.code);
function blockerLevel(b){return isOff(b)?'idle':b.code==='color_fenced'?'wait':'bad'}
function problemLamps(){return lamps.filter(l=>{if(l.unbound||l.enabled===false)return false;const b=lampBlocker(l);return b&&!isOff(b)})}
// Power: the lamp's reported state and whether Light Studio can switch it. A switch
// shows the requested state while it runs and until the lamp reports it (or a few
// seconds pass), so the mark and the card do not flicker back.
const POWER_SETTLE_MS=8000;
const powerPending=new Map();
// A switch settles once a live snapshot received after it began shows the lamp reach
// the requested state (even while the write still runs); later changes, say from
// Apple Home, then show at once. A reading that only repeats the state the lamp
// already had when the switch began (a quick reversal) does not count until the lamp
// was seen to leave it.
function reportedPower(l){
 const s=liveFresh()&&liveSnapshot?.lamps?.[l.id];
 return s&&typeof s==='object'?{on:typeof s.on==='boolean'?s.on:null,can:s.power===true,held:s.power_reason==='sync'}:{on:null,can:false};
}
function livePower(l){
 const live=reportedPower(l),p=powerPending.get(l.id);
 // Only a reading of the opposite state counts as leaving; an unknown one does not.
 if(p&&liveAt>p.started){if(live.on===!p.on)p.left=true;else if(live.on===p.on&&(p.base!==p.on||p.left))p.seen=true}
 if(p&&p.sent&&(p.seen||performance.now()>p.until))powerPending.delete(l.id);
 else if(p)return {on:p.on,can:live.can,held:live.held,busy:!p.sent,pending:true};
 return live;
}
// The badge marks a fault with "!". An off lamp always shows the grey power mark, which
// switches it on; an owner Off during Sync shows it too. A turn-on keeps the mark,
// dimmed and inert, while it runs; once accepted the mark goes, even before the Off
// blocker clears, and a refusal brings it back.
function lampBadge(l,p){
 const b=lampBlocker(l);
 if(b&&!isOff(b))return {b,off:false};
 const off={b:b||{code:'native_off'},off:true};
 if(p.busy)return p.on===true?off:null;
 if(p.on===false)return off;
 if(p.pending)return null;
 return b&&['active','waiting'].includes(liveState())?off:null;
}
function badgeTip(p,m){
 if(!m)return '';
 if(!m.off)return capital(blockerText(m.b));
 return p.busy?'Turning on…':p.can?'Off · Click to turn on':'Off';
}
const POWER_REFUSED={paused:'Light output is paused','sync active':'Sync is running: choose Off under During Sync to keep it dark',unavailable:'Light Studio cannot switch this lamp now'};
async function switchPower(l,on){
 if(powerPending.has(l.id)&&!powerPending.get(l.id).sent)return;
 const entry={on,sent:false,started:performance.now(),base:reportedPower(l).on,until:0};
 powerPending.set(l.id,entry);paintPower();
 let ok=false,reason='';
 try{
  const response=await fetch('/api/power',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({lamp:l.id,on})});
  const body=await response.json().catch(()=>({}));ok=response.ok&&body.accepted===true;reason=body.reason||'';
 }catch{}
 if(ok){entry.sent=true;entry.until=performance.now()+POWER_SETTLE_MS}
 else{powerPending.delete(l.id);tell(POWER_REFUSED[reason]||'Could not turn '+l.name+(on?' on':' off'))}
 paintPower();
 if(ok)setTimeout(paintPower,POWER_SETTLE_MS+50);
}
function syncStatus(){
 if(!activeLamps().some(l=>!l.unbound))return {level:'idle',label:'No lamps',detail:'Nothing to sync'};
 const g=globalHealth(),p=problemLamps();
 if(g.level!=='ok')return {level:g.level,label:g.label,detail:g.detail,lamp:p[0]?.id};
 if(p.length){const worst=p.some(l=>blockerLevel(lampBlocker(l))==='bad')?'bad':'wait';return {level:worst,label:p.length===1?p[0].name+' '+blockerText(lampBlocker(p[0])):p.length+' lamps not lit',detail:p.length===1?'Click to show the lamp':p.map(l=>l.name).join(', '),lamp:p[0].id}}
 return {level:'ok',label:'Syncing',detail:'Lamps take color from the screen'};
}
// One Sync status in the corner. With a box, the box decides whether Sync is on;
// the adapter's health speaks only once Sync has had time to start, and never
// while it starts or after it stopped (the stream winding down is not news).
const SYNC_START_MS=20000;
let syncStartedAt=null,syncStartTimer=null;
// The status may change when the start time ends even if nothing else does.
function markSyncStart(){syncStartedAt=performance.now();clearTimeout(syncStartTimer);syncStartTimer=setTimeout(paintStatus,SYNC_START_MS+50)}
// The gateway stopped because diyHue no longer has a name the bridge patches
// (bridge/hue_runtime_guard.py): nothing works through the Hue bridge until it is fixed.
function hueRuntimeStatus(){
 if(liveState()!=='hue-runtime')return null;
 const name=typeof liveSnapshot.sync.reason==='string'?liveSnapshot.sync.reason:'';
 // The gateway also stops when its record of removed pairings can't be read.
 const detail=name==='revocation record'?"The pairing removal record can't be read (state/hue-revoked.json)":'The Hue runtime changed'+(name?' ('+name+')':'');
 return {level:'bad',short:"hue bridge can't start",label:"Hue bridge can't start",detail};
}
function cornerStatus(){
 const stopped=hueRuntimeStatus();if(stopped)return stopped;
 const st=syncStatus(),s=box.state;
 // Without a box the adapter's view is news only once Sync is attempted (from the Hue app).
 if(s==='unknown'||s==='none')return st.level==='idle'||st.level==='unknown'?{...st,quiet:true}:st;
 const busy=boxBusy??box.changing??null;
 if(s==='offline')return {level:'bad',label:'Sync Box offline',detail:'The Sync Box does not answer'};
 if(s==='unauthorized')return {level:'bad',label:'Sync Box disconnected',detail:'Its access was removed'};
 if(s==='connecting'||s==='timeout'||s==='failed')return {level:'wait',label:'Connecting…',detail:'Connecting the Sync Box'};
 if(s==='ready'&&box.recovery==='restarting')return {level:'wait',label:'Restarting Sync…',detail:'No frames reached the lamps, so Sync starts again'};
 if(busy===true)return {level:'wait',label:'Starting…',detail:'The Sync Box is starting Sync'};
 if(busy===false)return {level:'wait',label:'Stopping…',detail:'The Sync Box is stopping Sync'};
 if(!box.syncing)return {level:'idle',label:'Sync off',detail:'Lamps keep their own light'};
 if(st.level!=='ok'&&syncStartedAt!==null&&performance.now()-syncStartedAt<SYNC_START_MS)return {level:'wait',label:'Starting…',detail:'Waiting for the first frames'};
 if(st.level==='idle'&&st.label==='Not syncing')return {level:'wait',label:'Waiting for frames',detail:'No image from the monitor'};
 return st;
}
function paintStatus(){
 const el=$('#sync-status');if(!el)return;const st=cornerStatus(),label='Sync status: '+st.label;
 if(el.hidden!==!!st.quiet)el.hidden=!!st.quiet;
 if(el.dataset.level!==st.level)el.dataset.level=st.level;
 el.style.setProperty('--s-color',levelColor[st.level]||'var(--unknown)');
 const text=el.querySelector('span');if(text.textContent!==st.label)text.textContent=st.label;
 if(el.getAttribute('aria-label')!==label)el.setAttribute('aria-label',label);el.style.cursor=st.lamp?'pointer':'default';
}

// ---------------------------------------------------- sync projection model --
const stripPoints=[[0,0],[0,.5],[0,1],[.25,1],[.5,1],[.75,1],[1,1],[1,.5],[1,0]];
// Mirrors sync_projection.screen_point. x is room x, or layout x with origin DESK_CENTER.
function syncPoint(x,h,origin=0){
 const m=strip(),w=monitorWidthCm(environment.inches),height=w*9/16;
 const u=clamp((x-(m.x+origin))/w+.5),v=clamp((h-m.h)/height+.5),edges=[u,1-u,v,1-v];
 const edge=edges.indexOf(Math.min(...edges));return [[0,v],[1,v],[u,0],[u,1]][edge];
}
// Mirrors the depth part of sync_projection: the depth (cm) at which the smoothing window
// spans a quarter of the perimeter, "far along the direction" beside the seat, and the
// samples across a window.
const SPREAD_DEPTH_CM=300,SEAT_FAR=1e4,WINDOW_STEPS=9;
// Mirrors spread_for: the window's half-width in perimeter units (the perimeter is 4).
const syncSpread=depth=>.5*depth/SPREAD_DEPTH_CM;
// Mirrors seat_projection, in layout coordinates like the server so the numbers agree: the
// seat's ray through a point at a depth meets the front wall; at or past the seat's depth
// only the direction counts. null for a point exactly at the eye.
function seatProjection(x,h,depth,seat){
 if(depth<=0)return [x,h];
 let scale;
 if(depth<seat.depth)scale=Math.min(seat.depth/(seat.depth-depth),SEAT_FAR);
 else if(x===seat.x&&h===seat.height)return null;
 else scale=SEAT_FAR;
 return [seat.x+(x-seat.x)*scale,seat.height+(h-seat.height)*scale];
}
// Mirrors _Projector.seen_point: where the seat sees a point at a depth on the screen. A
// point at the wall keeps today's sample; one at the eye takes the middle of the top edge.
function seenPoint(x,h,depth){
 if(!(depth>0))return syncPoint(x,h);
 const p=seatProjection(x+DESK_CENTER,h,depth,packSeat(environment));
 return p?syncPoint(p[0],p[1],DESK_CENTER):[.5,1];
}
// Mirrors _perimeter_distance and its inverse: clockwise from the bottom-left corner.
function perimeterDistance([u,v]){return u===0?v:v===1?1+u:u===1?3-v:4-u}
function perimeterPoint(t){return t<1?[0,t]:t<2?[t-1,1]:t<3?[1,3-t]:[4-t,0]}
// Python's float modulo by 4 and round(): halves go to the even neighbour.
const wrap4=t=>{const m=t%4;return m<0?m+4:m};
function roundHalfEven(v){const r=Math.round(v);return Math.abs(v%1)===.5&&r%2?r-1:r}
// The window's sample points, centred on a screen point, wrapped round the corners.
function windowPoints(point,spread){
 const centre=perimeterDistance(point);
 return Array.from({length:WINDOW_STEPS},(_,step)=>perimeterPoint(wrap4(centre-spread+2*spread*step/(WINDOW_STEPS-1))));
}
// Mirrors _window_sample: the mean of the samples across the window, each channel rounded
// as Python rounds; sample(point) gives a point's RGB. A zero spread is the plain sample.
function windowSample(sample,point,spread){
 if(!(spread>0))return sample(point);
 const colors=windowPoints(point,spread).map(sample);
 return [0,1,2].map(c=>roundHalfEven(colors.reduce((sum,color)=>sum+color[c],0)/WINDOW_STEPS));
}
// Mirrors sync_zone.default_zone in desk-centred coordinates.
function autoZonePoints(){
 const H=environment.height,c=environment.deskX??0,dl=c-environment.width/2,dr=c+environment.width/2,mx=strip().x,mh=environment.inches*2.54*8/Math.hypot(16,9),xs=activeLamps().map(l=>l.x);
 const left=Math.floor(Math.min(dl-50,mx-mh-20,...xs.map(x=>x-20))/5)*5,right=Math.ceil(Math.max(dr+50,mx+mh+20,...xs.map(x=>x+20))/5)*5;
 return [{x:left,h:H},{x:right,h:H},{x:right,h:H-15-Math.max(0,right-dr)},{x:dr,h:H-15},{x:dl,h:H-15},{x:left,h:H-15-Math.max(0,dl-left)}];
}
// Two configurations: the Sync view edits the Sync one, the room view the one without Sync.
const view=()=>mode==='sync'?'sync':'scene';
const corr=(l,c=view())=>c==='sync'?l.scale:l.sceneScale;
function setCorr(l,v,c=view()){if(c==='sync')l.scale=v;else l.sceneScale=v}
// Mirrors sync_zone: a zone is relative to the desk under the display, else to the floor
// at the room axis (half width 100 cm). Without that desk there is no automatic zone.
const zoneSupport=(env=environment)=>!!(env.desk&&env.display);
const zoneRef=(env=environment)=>zoneSupport(env)?{x:env.deskX??0,half:env.width/2,top:env.height}:{x:0,half:100,top:0};
const deskTop=()=>environment.desk?environment.height:0;
function zonePoints(c=view()){const z=environment.zones[c],r=zoneRef();return z?z.map(p=>({x:r.x+p.u*r.half,h:r.top+p.h})):zoneSupport()?autoZonePoints():null}
function zoneConfig(points){const r=zoneRef();return {version:1,points:points.map(p=>({u:(p.x-r.x)/r.half,h:p.h-r.top}))}}
function zoneIntersections(P,x){
 const hs=[];
 P.forEach((a,i)=>{const b=P[(i+1)%P.length];if(x<Math.min(a.x,b.x)||x>Math.max(a.x,b.x))return;
  if(a.x===b.x)hs.push(a.h,b.h);else if(x===a.x)hs.push(a.h);else if(x===b.x)hs.push(b.h);else hs.push(a.h+(x-a.x)/(b.x-a.x)*(b.h-a.h))});
 return [...new Set(hs)].sort((a,b)=>a-b);
}
// The Sync fade switched off leaves every zone at full brightness.
function syncBounds(x){if(!environment.fade.sync)return null;const P=zonePoints('sync');if(!P)return null;const hs=zoneIntersections(P,x);return hs.length?[hs[0],hs[hs.length-1]]:null}
// The same validation as sync_zone.validate_zone, so a dragged corner is never refused by the server.
function validSyncZone(config){
 const exact=(value,keys)=>value&&typeof value==='object'&&!Array.isArray(value)&&Object.keys(value).length===keys.length&&keys.every(key=>Object.hasOwn(value,key));
 if(!exact(config,['version','points'])||config.version!==1||!Array.isArray(config.points)||config.points.length!==6)return false;
 if(!config.points.every(p=>exact(p,['u','h'])&&typeof p.u==='number'&&Number.isFinite(p.u)&&Math.abs(p.u)<=20&&typeof p.h==='number'&&Number.isFinite(p.h)&&Math.abs(p.h)<=400))return false;
 const p=config.points;
 if(new Set(p.map(point=>JSON.stringify([point.u,point.h]))).size!==6)return false;
 if(!(p[0].u<p[1].u&&p[5].u<p[4].u&&p[4].u<p[3].u&&p[3].u<p[2].u))return false;
 const slope=(p[1].h-p[0].h)/(p[1].u-p[0].u),top=x=>p[0].h+slope*(x-p[0].u);
 if(p.slice(2).some(point=>top(point.u)-point.h<1))return false;
 const cross=(a,b,c)=>(b.u-a.u)*(c.h-a.h)-(b.h-a.h)*(c.u-a.u);
 const on=(a,b,c)=>cross(a,b,c)===0&&c.u>=Math.min(a.u,b.u)&&c.u<=Math.max(a.u,b.u)&&c.h>=Math.min(a.h,b.h)&&c.h<=Math.max(a.h,b.h);
 for(let i=0;i<6;i++)for(let j=i+1;j<6;j++){
  if(j===i+1||(i===0&&j===5))continue;
  const a=p[i],b=p[(i+1)%6],c=p[j],d=p[(j+1)%6];
  const opposite=(a,b)=>(a<0&&b>0)||(b<0&&a>0);
  if((opposite(cross(a,b,c),cross(a,b,d))&&opposite(cross(c,d,a),cross(c,d,b)))||on(a,b,c)||on(a,b,d)||on(c,d,a)||on(c,d,b))return false;
 }
 if(p.reduce((area,a,i)=>{const b=p[(i+1)%6];return area+(a.u*b.h-b.u*a.h);},0)>=0)return false;
 const xs=[...new Set(p.map(point=>point.u))].sort((a,b)=>a-b);
 const sections=[...xs,...xs.slice(1).map((x,i)=>(xs[i]+x)/2)];
 const world=p.map(point=>({x:point.u,h:point.h}));
 return sections.every(x=>zoneIntersections(world,x).length<=2);
}
function syncGain(x,h){const b=syncBounds(x);if(!b)return 1;const [low,high]=b;if(high<=low)return h>=high?1:0;const t=clamp((h-low)/(high-low));return t*t*(3-2*t)}
// Mirrors sync_projection._segment_visibility.
function syncSegment(low,high,upper,fade){
 if(fade<=1e-9){const start=Math.max(low,upper);return high>start?[(high-start)/(high-low),(start+high)/2]:[0,null]}
 const lower=upper-fade;
 if(high<=lower)return [0,null];if(low>=upper)return [1,(low+high)/2];
 function integral(h){if(h<=lower)return [0,0];if(h>=upper)return [fade/2+h-upper,lower*fade/2+.35*fade*fade+(h*h-upper*upper)/2];const t=(h-lower)/fade;return [fade*(t**3-.5*t**4),lower*fade*(t**3-.5*t**4)+fade*fade*(.75*t**4-.4*t**5)]}
 const [a0,m0]=integral(low),[a1,m1]=integral(high),area=a1-a0;
 return area<=0?[0,null]:[clamp(area/(high-low)),clamp((m1-m0)/area,low,high)];
}
// Each zone's screen point, fade gain and smoothing half-width (spread), as
// sync_projection._Projector.light: the point is seen from the seat at the light's depth,
// the fade stays at the light's own place. A floor light keeps its per-segment fade and
// projects each segment's lit centroid. The monitor strip follows the screen: no depth.
// Like light_geometry.geometry_for, only the Monitor Strip has the screen's geometry: a
// strip that wraps the display in its place samples from its own saved place and depth.
const followsScreen=l=>l.id===MONITOR;
function syncPlace(l){return l.barAt?{x:l.barAt.x,h:l.barAt.h,d:l.barAt.d??0}:{x:l.x,h:l.h,d:l.d||0}}
// The seven-segment floor lamp (H6076), like light_geometry.geometry_for: the two Govee role
// lamps and a light of that model. Any other floor column is one light, however many zones.
const segmentedFloor=l=>l.form==='floor'&&(l.id==='govee-left'||l.id==='govee-right'||l.model==='H6076');
// Where a zone is on the room: a segmented floor light's segment middle, else where Sync samples it.
function zoneHeight(l,i){const p=syncPlace(l);return segmentedFloor(l)?p.h+6+(i+.5)*128/7:sampleHeight({form:l.form,shape:l.shape,h:p.h})}
function syncProjection(l){
 // Sync samples the picture on the display: a room without one has no samples.
 if(!environment.display||l.unbound||l.enabled===false||syncRole(l)!=='sync')return [];
 if(followsScreen(l)){const width=monitorWidthCm(environment.inches),height=width*9/16;return stripPoints.map(([u,v])=>({point:[u,v],gain:syncGain(l.x+(u-.5)*width,l.h+(v-.5)*height),spread:0}))}
 const {x,h:base,d:depth}=syncPlace(l),spread=syncSpread(depth);
 if(segmentedFloor(l)){const b=syncBounds(x);return Array.from({length:7},(_,i)=>{const lo=base+6+i*128/7,hi=base+6+(i+1)*128/7,[gain,center]=b?syncSegment(lo,hi,b[1],b[1]-b[0]):[1,(lo+hi)/2];return {point:center===null?null:seenPoint(x,center,depth),gain,spread}})}
 const h=zoneHeight(l,0);return [{point:seenPoint(x,h,depth),gain:syncGain(x,h),spread}];
}
// Where Sync samples a lamp that is one light: its type's lens above its anchor (a table
// lamp's shade 17 cm above its foot). A floor-mount light's h is its base and its lens is
// measured from there. Strips and bars have no lens. light_geometry.zone_points samples
// at the same height.
function sampleHeight(l){return l.h+typeOf(l.shape).lens_cm}
function syncSummary(l){const rows=syncProjection(l);return {rows,active:rows.filter(r=>r.gain>1e-8).length}}
function zoneColor(l,i){
 const colors=liveColors(l),c=colors?.[Math.min(i,colors.length-1)];return c&&c.some(v=>v>0)?rgbHex(light(c).rgb):NEUTRAL_RAY;
}

// ------------------------------------------------------------- drawing --
const glyph={floor:'<svg viewBox="0 0 22 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M11 3v17M6 22h10"/><path d="M11 3v13" stroke-width="3" stroke-linecap="round"/></svg>',bar:'<svg viewBox="0 0 22 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="2" y="9" width="18" height="6" rx="3"/></svg>',strip:'<svg viewBox="0 0 22 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 20V5h16v15"/></svg>',table:'<svg viewBox="0 0 22 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M6 14V7a5 5 0 0 1 10 0v7Z"/><path d="M6 14h10M7 20h8M9 14.5c1 2 1 3.5-1 5.5M13 14.5c-1 2-1 3.5 1 5.5"/></svg>',desk:'<svg viewBox="0 0 22 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M1 9h20M4 9v12M18 9v12"/></svg>',monitor:'<svg viewBox="0 0 22 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="1" y="4" width="20" height="14" rx="2"/><path d="M11 18v4M6 22h10"/></svg>'};
// The type glyphs: one small drawing per lamp type for the lists. An unknown type has the Other one.
{const g=d=>'<svg viewBox="0 0 22 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">'+d+'</svg>';
 Object.assign(glyph,{
  uplighter:g('<path d="M11 9v11M7 22h8"/><path d="M6 4h10l-2.5 5h-5Z"/>'),
  'floor-shade':g('<path d="M11 11v9M7 22h8"/><path d="M8 3h6l3 8H5Z"/>'),
  bulb:g('<path d="M8 15.5a5.5 5.5 0 1 1 6 0V18H8Z"/><path d="M9 21h4"/>'),
  spot:g('<path d="M4 9h6l7-4v14l-7-4H4Z"/>'),
  pendant:g('<path d="M11 2v9"/><path d="M4.5 17a6.5 6.5 0 0 1 13 0Z"/>'),
  ceiling:g('<path d="M3 5h16"/><path d="M5 5a6 5.5 0 0 0 12 0"/>'),
  wall:g('<path d="M5 4v16"/><path d="M5 7a5 5 0 0 1 0 10"/>'),
  panels:g('<path d="M6 4h5l2.5 4.5L11 13H6L3.5 8.5Z"/><path d="M11 13h5l2.5 4.5L16 22h-5l-2.5-4.5Z"/>'),
  string:g('<path d="M2 6c6 6 12 6 18 0"/><circle cx="6" cy="11" r="1.6"/><circle cx="11" cy="12.5" r="1.6"/><circle cx="16" cy="11" r="1.6"/>'),
  other:g('<circle cx="11" cy="12" r="6.5"/><circle cx="11" cy="12" r="2"/>')
 });
}
const glyphOf=shape=>glyph[SHAPES.includes(shape)?shape:'other']??glyph.other;
const closeIcon='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.4"><path d="m5 5 10 10M15 5 5 15"/></svg>';
const trashIcon='<svg viewBox="-7 -7 14 14" aria-hidden="true"><path d="M-4.4 -3H4.4M-2.2 -3V-4.6H2.2V-3M-3.3 -3l.6 7.4H2.7l.6-7.4"/></svg>';
const plusIcon='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M10 4v12M4 10h12"/></svg>';
const chipIcons={
 fade:'<path d="M-4.6 -1.5H4.6M-3.6 1.5H3.6M-2.2 4.4H2.2"/><path d="M-4.6 -4.4H4.6"/>',
 calibrate:'<circle r="4.6" style="fill:none;stroke:currentColor"/><path d="M0 -4.6A4.6 4.6 0 0 1 0 4.6Z" style="fill:currentColor;stroke:none"/>',
 next:'<path d="M-1.5 -3.5 2 0 -1.5 3.5"/>',back:'<path d="M1.5 -3.5 -2 0 1.5 3.5"/>',down:'<path d="M-3 -1.4 0 1.6 3 -1.4"/>',
 auto:'<path d="M-4 -1.5A4.2 4.2 0 1 1 -2.6 3.2M-4 -1.5V-5M-4 -1.5H-0.6"/>',
 rotate:'<path d="M-3.4 -2.6A4.2 4.2 0 1 1 -3.8 1.9M-3.4 -2.6V-5.8M-3.4 -2.6H-0.2"/>',
 blink:'<path d="M2 0A2 2 0 1 1 -2 0A2 2 0 1 1 2 0M0 -5.6V-4M0 4V5.6M-5.6 0H-4M4 0H5.6M-4 -4l1.1 1.1M2.9 2.9 4 4M4 -4 2.9 -2.9M-2.9 2.9-4 4"/>',
 reset:'<path d="M-4 -1.5A4.2 4.2 0 1 1 -2.6 3.2M-4 -1.5V-5M-4 -1.5H-0.6"/>',
 remove:'<path d="M-4.4 -3H4.4M-2.2 -3V-4.6H2.2V-3M-3.3 -3l.6 7.4H2.7l.6-7.4"/>',
 room:'<path d="M-4.8 -0.4 0 -4.6 4.8 -0.4M-3.5 -1.5V4.6H3.5V-1.5"/>',
 type:'<path d="M-3.6 -0.8 -2.2 -5H2.2L3.6 -0.8ZM0 -0.8V4M-2.6 4.8H2.6"/>'
};
function iconSvg(id){return '<svg viewBox="-7 -7 14 14" aria-hidden="true">'+chipIcons[id]+'</svg>'}
function knob(kind,x,y,cursor,label){return '<g class="handle'+(drag?.handle===kind?' active':'')+'" data-handle="'+kind+'" style="cursor:'+cursor+'" data-tooltip="'+label+'" aria-label="'+label+'"><circle cx="'+x+'" cy="'+y+'" r="14" fill="transparent"/><circle class="knob" cx="'+x+'" cy="'+y+'" r="5.5"/></g>'}
// ------------------------------------------------------------- camera --
// The room in front three-quarter view: one-point perspective from a raised eye in front
// of the room, on the axis through the desk centre (room x 0). The front wall (depth 0)
// keeps the flat mapping of the wall-only view, 3.3 units per cm with the floor at y 740,
// so everything at the wall is drawn exactly as before. A plane parallel to the wall at
// depth d is the wall drawing scaled by k about the vanishing point; with the eye at the
// ceiling and 10 m away, the front of a 3 m deep room is drawn 1.43 times the wall's size.
const CAMERA_SCALE=3.3,CAMERA_X=500,FLOOR_Y=740,EYE_HEIGHT_CM=300,CAMERA_DISTANCE_CM=1000;
const HORIZON_Y=FLOOR_Y-EYE_HEIGHT_CM*CAMERA_SCALE;
const camera={
 scale:d=>d?CAMERA_DISTANCE_CM/(CAMERA_DISTANCE_CM-d):1,
 // The SVG point of room x, height and depth (cm), and the drawing scale there.
 at(x,h,d=0){const k=camera.scale(d),wall=FLOOR_Y-h*CAMERA_SCALE;return {x:CAMERA_X+x*CAMERA_SCALE*k,y:wall+(k-1)*(wall-HORIZON_Y),k}},
 // The room point under an SVG point on the horizontal plane at height h (h 0 is the
 // floor). A point at or above the horizon has no place on the plane: it reads as the wall.
 plane(sx,sy,h){
  const k=(sy-HORIZON_Y)/((EYE_HEIGHT_CM-h)*CAMERA_SCALE);
  if(!(h<EYE_HEIGHT_CM)||!(k>0))return {x:(sx-CAMERA_X)/CAMERA_SCALE,d:0};
  return {x:(sx-CAMERA_X)/(CAMERA_SCALE*k),d:CAMERA_DISTANCE_CM*(1-1/k)};
 },
 floor:(sx,sy)=>camera.plane(sx,sy,0),
 // The wall drawing moved to depth d: a uniform scale about the vanishing point.
 depth(d){const k=camera.scale(d),f=v=>+v.toFixed(6);return k===1?'':' transform="matrix('+f(k)+' 0 0 '+f(k)+' '+f(CAMERA_X*(1-k))+' '+f(HORIZON_Y*(1-k))+')"'},
 // The SVG radii of a circle of r cm lying on the floor at depth d.
 floorRadii(r,d){const k=camera.scale(d);return {rx:r*CAMERA_SCALE*k,ry:r*CAMERA_SCALE*k*k*EYE_HEIGHT_CM/CAMERA_DISTANCE_CM}}
};
const num=v=>+v.toFixed(3);
// Where a light is drawn: its origin (a floor lamp's is its middle, 224 units above its
// foot at the wall), its base on its support and the scale at its depth.
function lampOrigin(l){const p=camera.at(l.x,l.h,l.d||0);return {x:p.x,y:l.form==='floor'?p.y-224*p.k:p.y,base:p.y,k:p.k}}
// A light's box around its origin, in wall units.
function lampBox(l){
 if(l.form==='floor')return {left:-25,right:25,top:-239,bottom:238};
 if(l.form==='strip'){const w=monitorWidthCm(environment.inches)*3.3/2,h=w*9/16;return {left:-w-24,right:w+24,top:-h-24,bottom:h+6}}
 if(l.form==='table')return {left:-32,right:32,top:-94,bottom:6};
 if(l.form==='lamp'){const f=placeholderFrame(l);return {left:-f.w/2-6,right:f.w/2+6,top:f.top-6,bottom:f.top+f.h+6}}
 return l.vertical?{left:-23,right:23,top:-55,bottom:55}:{left:-55,right:55,top:-23,bottom:23};
}
function lampFrame(l){
 const o=lampOrigin(l),b=lampBox(l),k=o.k;
 return {x:o.x,y:o.y,left:o.x+b.left*k,right:o.x+b.right*k,top:o.y+b.top*k,bottom:o.y+b.bottom*k,ref:l.form==='floor'?o.base:o.y,k};
}
function lampTransform(l){const o=lampOrigin(l);return 'translate('+o.x+' '+o.y+')'+(o.k===1?'':' scale('+(+o.k.toFixed(6))+')')}
// Labels in the scene (chips, dimension tags, the placement label) keep the UI's type size:
// the scene scales with the window, so each label is drawn at one screen pixel per unit
// around its anchor. labelUnit is the scene units per screen pixel at the last render.
let labelUnit=1;
function stageUnit(){const m=$('#stage').getScreenCTM?.(),a=m&&m.a;return a>0?1/a:1}
function atScreenSize(x,y,inner){return '<g transform="translate('+x+' '+y+') scale('+(+labelUnit.toFixed(4))+') translate('+(-x)+' '+(-y)+')">'+inner+'</g>'}
// Every object chip has one shape. A lamp chip is one button (name, status, chevron) that
// opens the lamp card; other actions (rotate, fade) sit after a divider.
function chipSvg(centerX,bottom,title,status,actions){
 const more=actions.find(a=>a.id==='more'),rest=actions.filter(a=>a.id!=='more'),bw=24;
 const main=title.length*6.9+(more?14:18)+(status?status.length*6.2+8:0)+(more?20:0),w=main+(rest.length?7+rest.length*bw:0);
 let out='<g class="obj-chip" transform="translate('+centerX+' '+bottom+') scale('+(+labelUnit.toFixed(4))+') translate('+(-w/2)+' -24)"><rect width="'+w+'" height="24" rx="5"/>';
 if(more)out+='<g class="chip-main'+(menuOpen?' open':'')+'" data-chip-action="more" role="button" aria-label="'+esc(more.label)+'" aria-expanded="'+menuOpen+'"><rect class="chip-hit" x="1" y="1" width="'+(main-2)+'" height="22" rx="4"/>';
 out+='<text x="10" y="15.8">'+esc(title)+(status?'<tspan class="chip-status" dx="7">'+esc(status)+'</tspan>':'')+'</text>';
 if(more)out+='<g class="chev" transform="translate('+(main-13)+' 12)"><path d="M-3.2 -1.4 0 1.6 3.2 -1.4"/></g></g>';
 if(rest.length)out+='<line class="chip-sep" x1="'+(main+3)+'" x2="'+(main+3)+'" y1="5" y2="19"/>';
 rest.forEach((a,i)=>{const cx=main+7+i*bw+bw/2;out+='<g class="chip-btn" data-chip-action="'+a.id+'" data-tooltip="'+a.label+'" aria-label="'+a.label+'"><rect x="'+(cx-11)+'" y="1" width="22" height="22" rx="4"/><g transform="translate('+cx+' 12)">'+chipIcons[a.id]+'</g></g>'});
 return out+'</g>';
}
function editAttrs(edit,value){return edit?' data-edit="'+edit+'" data-value="'+value+'" data-tooltip="Type an exact value"':''}
function tagSvg(x,y,text,edit,value,anchor='middle'){
 const w=text.length*6.3+8,x0=anchor==='end'?x-w:anchor==='start'?x:x-w/2;
 return atScreenSize(x,y,'<g class="tag'+(edit?' editable':'')+'"'+editAttrs(edit,value)+'><rect class="tag-hit" x="'+(x0-3)+'" y="'+(y-10)+'" width="'+(w+6)+'" height="20" rx="6"/><text class="tag-text" x="'+(anchor==='end'?x-4:anchor==='start'?x+4:x)+'" y="'+(y+4)+'" text-anchor="'+anchor+'">'+esc(text)+'</text></g>');
}
const dimKey=key=>key?' data-dim="'+key+'"':'';
function vDim(x,y1,y2,key){return Math.abs(y2-y1)<2?'':'<path class="dim"'+dimKey(key)+' d="M'+(x-4)+' '+y1+'h8M'+(x-4)+' '+y2+'h8M'+x+' '+y1+'V'+y2+'"/>'}
function hDim(x1,x2,y,key){return Math.abs(x2-x1)<2?'':'<path class="dim"'+dimKey(key)+' d="M'+x1+' '+(y-4)+'v8M'+x2+' '+(y-4)+'v8M'+x1+' '+y+'H'+x2+'"/>'}
const pt=(x,y)=>num(x)+' '+num(y);
// The tape measures of a light and the depth of the display, numbers only: left-right from the screen axis
// along the wall base; depth from the wall as an offset dimension beside it, on the side away
// from the axis, with extension lines from the wall base and from its floor mark, clear of
// its selection box (a short one has its number past its near end); and the height above the
// floor, only when it is raised. The height handle sits on the side toward the axis. Gaps
// are in screen pixels, like the labels.
// The left-right tape of an object lies in the floor plane at its depth, from the screen axis
// there to its floor point (the foot of a light's drop line), a little below it like at the
// wall. Away from the wall the screen axis is carried onto the floor as far as that depth.
function leftRightDims(x,d){
 const s=strip(),dx=x-s.x,W0=camera.at(s.x,0,0),A=camera.at(s.x,0,d),F=camera.at(x,0,d),rowY=F.y+18;
 let lines=hDim(A.x,F.x,rowY,'x');
 if(d>0&&Math.hypot(A.x-W0.x,A.y-W0.y)>=2)lines+='<path class="axis" data-dim="axis-floor" d="M'+pt(W0.x,W0.y)+'L'+pt(A.x,A.y)+'"/>';
 return {lines,labels:tagSvg((A.x+F.x)/2,rowY+13,Math.abs(dx)+' cm','x',Math.abs(dx))};
}
function placeDims(o){
 const u=labelUnit,s=strip(),outer=o.x-s.x>=0?1:-1,f=o.frame,box={left:f.left-6*u,right:f.right+6*u,top:f.top-6*u,bottom:f.bottom+6*u},edge=outer>0?box.right:box.left;
 const W=camera.at(o.x,0,0),F=camera.at(o.x,0,o.d),G=22*u;
 const del=Math.max(0,(G-outer*(W.x-edge))/CAMERA_SCALE,(G-outer*(F.x-edge))/(CAMERA_SCALE*F.k));
 const W2=camera.at(o.x+outer*del,0,0),F2=camera.at(o.x+outer*del,0,o.d);
 const inBox=y=>y>=box.top&&y<=box.bottom,from=(P,gap)=>outer>0?Math.max(P.x+gap,inBox(P.y)?box.right+4*u:-Infinity):Math.min(P.x-gap,inBox(P.y)?box.left-4*u:Infinity);
 const across=o.depthOnly?{lines:'',labels:''}:leftRightDims(o.x,o.d);
 let lines=across.lines;
 lines+='<path class="dim ext" data-dim="d-ext" d="M'+pt(from(W,3*u),W.y)+'H'+num(W2.x+outer*6*u)+'"/><path class="dim ext" data-dim="d-ext" d="M'+pt(from(F,o.mark+2*u),F.y)+'H'+num(F2.x+outer*6*u)+'"/>';
 const len=Math.hypot(F2.x-W2.x,F2.y-W2.y);
 if(len>=2){
  const nx=-(F2.y-W2.y)/len*5*u,ny=(F2.x-W2.x)/len*5*u;
  lines+='<path class="dim" data-dim="d" d="M'+pt(W2.x,W2.y)+'L'+pt(F2.x,F2.y)+'"/><path class="dim" data-dim="d-tick" d="M'+pt(W2.x-nx,W2.y-ny)+'L'+pt(W2.x+nx,W2.y+ny)+'M'+pt(F2.x-nx,F2.y-ny)+'L'+pt(F2.x+nx,F2.y+ny)+'"/>';
 }
 let labels=across.labels;
 const depthText=o.d+' cm';
 if(F2.y-W2.y>=34*u)labels+=tagSvg((W2.x+F2.x)/2+outer*9*u,(W2.y+F2.y)/2,depthText,o.editKey??'d',o.d,outer>0?'start':'end');
 else{
  // Past the near end; moved clear of the selection box when it would touch it.
  const half=(depthText.length*6.3+8)/2+3,y=F2.y+20*u;let x=F2.x;
  if(outer*(x-outer*half*u-edge)<4*u&&y-10*u<box.bottom)x=edge+outer*(half+4)*u;
  labels+=tagSvg(x,y,depthText,o.editKey??'d',o.d);
 }
 const rulerX=f.x-outer*Math.max(34*u,(f.right-f.left)/2+22*u);
 if(o.h>0&&!o.depthOnly){
  lines+='<path class="dim leader" d="M'+pt(F.x,F.y)+'H'+num(rulerX)+'M'+pt(f.x,o.ky)+'H'+num(rulerX)+'"/>'+vDim(rulerX,F.y,o.ky,'h');
  labels+=tagSvg(rulerX-outer*8*u,(F.y+o.ky)/2,o.h+' cm','h',o.h,outer>0?'end':'start');
 }
 return {lines,labels,knob:o.depthOnly?'':knob(o.handle,rulerX,o.ky,'ns-resize',o.label)};
}
// A piece's size front to back: along its right side on the top, the handle at the front corner.
function deepDim(p,handle){
 const right=p.x+p.width/2,B=camera.at(right,p.height,pieceBack(p)),C=camera.at(right,p.height,pieceFront(p)),off=12*labelUnit,deep=pieceFront(p)-pieceBack(p);
 return {lines:'<path class="dim" data-dim="deep" d="M'+pt(B.x+off,B.y)+'L'+pt(C.x+off,C.y)+'"/>',labels:tagSvg((B.x+C.x)/2+off+8*labelUnit,(B.y+C.y)/2,deep+' cm','deep',deep,'start'),knob:knob(handle,num(C.x),num(C.y),'ns-resize','Depth')};
}
function frameOf({cx,cy,mw,mh,w,left,top}){
 if(selected==='desk')return {left,right:left+w,top:top-8,bottom:top+18,x:left+w/2};
 const c=cabinetOf(selected);if(c){const a=camera.at(c.x-c.width/2,c.height,c.depth??0),cw=c.width*3.3*a.k;return {left:a.x,right:a.x+cw,top:a.y-8,bottom:camera.at(c.x,0,c.depth??0).y,x:a.x+cw/2}}
 if(selected==='monitor'){const mx=cx-mw/2,my=cy-mh/2;return {left:mx-24,right:mx+mw+24,top:my-24,bottom:my+mh+6,x:cx}}
 const l=lamps.find(l=>l.id===selected&&l.enabled!==false);return l?lampFrame(l):null;
}
// The tapes of a piece (the desk or a nightstand) are anchored at its front: the height tape
// stands left of the front-left corner, from the floor point at the front edge up to the top
// there, with dotted connectors to both; the width tape runs just in front of the front edge,
// and the handles sit on the ends of the tapes (the width ones clear of the depth handle at the
// front-right corner). Its depth from the wall is measured to its back edge, on the
// outer side of a frame that includes the front legs.
function pieceTapes(p,edgeCm,{heightHandle,widthHandle}){
 const d=pieceFront(p),x0=p.x-p.width/2,x1=p.x+p.width/2,T0=camera.at(x0,p.height,d),T1=camera.at(x1,p.height,d),F0=camera.at(x0,0,d);
 const hx=deskHeightX(T0.x,T0.y),wy=T0.y+edgeCm*T0.k+14;
 const lines=vDim(hx,F0.y,T0.y,'height')+'<path class="dim leader" d="M'+pt(hx,F0.y)+'H'+num(F0.x)+'M'+pt(hx,T0.y)+'H'+num(T0.x)+'"/>'
  +hDim(T0.x,T1.x,wy,'width')+'<path class="dim ext" d="M'+pt(T0.x,T0.y+edgeCm*T0.k)+'V'+num(wy+4)+'M'+pt(T1.x,T1.y+edgeCm*T1.k)+'V'+num(wy+4)+'"/>';
 const labels=tagSvg(hx-4,Math.abs(F0.y-T0.y)<2?T0.y-9:(F0.y+T0.y)/2,p.height+' cm','height',p.height,'end')+tagSvg((T0.x+T1.x)/2,wy+13,p.width+' cm','width',p.width);
 const knobs=knob(heightHandle,hx,T0.y,'ns-resize','Height')+knob(widthHandle,T0.x,wy,'ew-resize','Width')+knob(widthHandle,T1.x,wy,'ew-resize','Width');
 const back=camera.at(x0,p.height,pieceBack(p)),frame={left:T0.x,right:T1.x,top:back.y-8,bottom:F0.y,x:(T0.x+T1.x)/2};
 const depth=pieceBack(p)>0?placeDims({x:p.x,d:pieceBack(p),h:0,frame,mark:0,depthOnly:true,editKey:'depth'}):{lines:'',labels:'',knob:''};
 return {lines:lines+depth.lines,labels:labels+depth.labels,knobs:knobs};
}
function deskHeightX(left,top){
 let x=left-14;const frames=activeLamps().map(lampFrame).filter(f=>f.bottom>top&&f.top<740);
 for(let i=0;i<frames.length+1;i++){const hit=frames.find(f=>x>=f.left-8&&x<=f.right+8);if(!hit)break;x=hit.left-16}
 return x;
}
function monitorHalfCm(){return environment.inches*2.54*9/Math.hypot(16,9)/2}
function monitorGap(){return Math.round(strip().h-monitorHalfCm()-deskTop())}
function chipStatus(l){
 const link=changeLabel(l);if(link)return link;
 if(l.unbound)return 'not connected';
 // Off is shown by the power mark and the card's Power switch, not as a status.
 const b=lampBlocker(l);if(b&&!isOff(b))return blockerText(b);
 if(mode!=='sync')return '';
 if(syncRole(l)==='own')return 'own light';
 if(syncRole(l)==='off')return 'off in Sync';
 const g=globalHealth();if(g.level!=='ok')return g.short;
 return syncSummary(l).active?'':'outside Sync';
}
function handlesSvg(geo){
 if(!selected)return '';
 if(selected==='zone')return '<g class="handles">'+zoneHandlesSvg()+'</g>';
 const {cx,cy,mw,mh,w,left,top,ax}=geo,f=frameOf(geo);if(!f)return '';
 const s=strip(),l=lamps.find(l=>l.id===selected&&l.enabled!==false);
 const m=[];let knobs='',extra='',chip='',diag=null;
 const add=part=>{extra+=part.lines+part.labels;knobs+=part.knob};
 if(selected==='desk'){
  const t=pieceTapes(deskPiece(),16,{heightHandle:'desk-h',widthHandle:'desk-w'});
  extra+=t.lines+t.labels;knobs+=t.knobs;
  add(deepDim(deskPiece(),'desk-deep'));
  chip=chipSvg(left+w/2,top-12,'Desk','',[{id:'more',label:'Desk'+' settings'}]);
 }else if(selected==='monitor'){
  // The gap from the tabletop to the display, both at the screen's depth.
  const mx=cx-mw/2,my=cy-mh/2,gap=monitorGap();
  m.push({axis:'v',x:f.left-12,y1:camera.at(s.x,deskTop(),s.d??0).y,y2:my+mh,text:gap+' cm',edit:'gap',value:gap,leader:mx-12});
  // Its left-right distance from the room axis, which it defines the screen axis against.
  m.push({axis:'h',x1:500,x2:ax,y:758,text:Math.abs(s.x)+' cm',edit:'x',value:Math.abs(s.x)});
  // Its depth from the wall, like a light's: the display has its own height and left-right numbers above.
  add(placeDims({x:s.x,d:s.d??0,h:0,frame:f,mark:camera.floorRadii(10,s.d??0).rx,depthOnly:true}));
  // Its height above the desk (the gap): a handle at the bottom-left corner, mirroring the diagonal one.
  knobs+=knob('mon-h',mx,my+mh,'ns-resize','Height')+knob('mon-size',mx+mw,my+mh,'nwse-resize','Display diagonal');
  diag={x:mx+mw+12,y:my+mh,text:environment.inches+'″',edit:'inches',value:environment.inches};
  chip=chipSvg(cx,my-30,'Display','',[{id:'more',label:'Display'+' settings'}]);
 }else if(isCabinet(selected)){
  const c=cabinetOf(selected),ct=camera.at(c.x,c.height,c.depth??0).y,t=pieceTapes(c,14,{heightHandle:'cab-h',widthHandle:'cab-w'});
  const across=leftRightDims(c.x,pieceFront(c));
  extra+=t.lines+t.labels+across.lines+across.labels;knobs+=t.knobs;
  add(deepDim(c,'cab-deep'));
  chip=chipSvg(f.x,ct-12,CABINET.name,'',[{id:'more',label:CABINET.name+' settings'}]);
 }else if(l){
  // The strip that wraps the monitor follows it: no measures and no handle.
  if(l.form==='strip')extra+=tagSvg(f.right+8*labelUnit,f.top+14*labelUnit,'Follows the monitor','',0,'start');
  else{const d=l.d??0;add(placeDims({x:l.x,d,h:l.h,ky:lampOrigin(l).base,frame:f,mark:camera.floorRadii(lightRadius(l),d).rx,handle:'lamp-h',label:'Height'}))}
  const actions=[{id:'more',label:'Lamp settings'}];
  chip=chipSvg(f.x,f.top-6,l.name,chipStatus(l),actions);
 }
 let lines='',labels='';
 for(const it of m){if(it.axis==='v'){lines+=vDim(it.x,it.y1,it.y2,it.edit);if(it.leader!==undefined)lines+='<path class="dim leader" d="M'+it.x+' '+it.y2+'H'+it.leader+'"/>'}else lines+=hDim(it.x1,it.x2,it.y,it.edit)}
 for(const it of m)labels+=it.axis==='v'?tagSvg(it.x-4,Math.abs(it.y2-it.y1)<2?it.y1-9:(it.y1+it.y2)/2,it.text,it.edit,it.value,'end'):tagSvg((it.x1+it.x2)/2,it.y+13,it.text,it.edit,it.value);
 if(diag)labels+=tagSvg(diag.x,diag.y,diag.text,diag.edit,diag.value,'start');
 return '<g class="handles">'+lines+labels+extra+knobs+chip+'</g>';
}
function zoneHandlesSvg(){
 const c=view(),P=zonePoints(),sx=x=>500+x*3.3,sy=h=>740-h*3.3,auto=!environment.zones[c],on=environment.fade[c];
 if(!P)return '';
 let out='';
 if(on)P.forEach((p,i)=>out+=knob('zp-'+i,sx(p.x),sy(p.h),'move','Zone corner · drag'));
 const actions=[{id:'fade',label:on?'Turn the fade off':'Turn the fade on'}].concat(on&&!auto?[{id:'auto',label:'Restore the automatic zone'}]:[]);
 const {x:rx,half}=zoneRef();return out+chipSvg((sx(P[0].x)+sx(rx-half))/2,sy(P[0].h)-12,'Fade zone',on?auto?'auto':'':'off',actions);
}
function toggleFade(){const c=view();remember();environment.fade[c]=!environment.fade[c];render();tell(environment.fade[c]?'Fade on':'Fade off')}
function dragZone(kind,p){
 const x=Math.round((p.x-500)/3.3/5)*5,h=Math.round((740-p.y)/3.3/5)*5;
 const i=+kind.slice(3),P=zonePoints().map(q=>({...q}));P[i]={x,h};
 const config=zoneConfig(P);if(validSyncZone(config))environment.zones[view()]=config.points;
}
function resetZone(){const c=view();if(!environment.zones[c])return;remember();environment.zones[c]=null;renderScene();renderHistory();tell('The zone is automatic again')}
// A lamp that is drawn but not connected shows a broken link where a problem shows "!".
const POWER_ICON='<path class="power" d="M0 -4.2V-0.8M2.5 -2.6A3.6 3.6 0 1 1 -2.5 -2.6"/>';
const UNLINKED_ICON='<path d="M-1.3 1.3 -2.4 2.4A1.8 1.8 0 0 1 -4.9 -0.1L-3.8 -1.2M1.3 -1.3 2.4 -2.4A1.8 1.8 0 0 1 4.9 0.1L3.8 1.2M-0.6 -3.4V-4.6M3.4 0.6H4.6"/>';
function healthMarkSvg(l){
 if(selected===l.id||l.enabled===false)return '';
 const edge=lampBox(l),cx=edge.right-3,cy=edge.top+3;
 const link=changeLabel(l);
 if(link||l.unbound)return '<g class="health-badge unlinked'+(link?' linking':'')+'" data-link-badge data-tooltip="'+(link||'Not connected')+'"><circle cx="'+cx+'" cy="'+cy+'" r="7.5"/><g transform="translate('+cx+' '+cy+')">'+UNLINKED_ICON+'</g></g>';
 const p=livePower(l),m=lampBadge(l,p),b=m?.b;
 return '<g class="health-badge'+(m?.off?' off':'')+(m?.off&&p.can&&!p.busy?' switch-on':'')+(m?.off&&p.busy?' busy':'')+'" data-badge visibility="'+(b?'visible':'hidden')+'" style="--h-color:'+(b?levelColor[blockerLevel(b)]:'var(--bad)')+'" data-tooltip="'+esc(badgeTip(p,m))+'"><circle cx="'+cx+'" cy="'+cy+'" r="7.5"/><text x="'+cx+'" y="'+(cy+3.6)+'">!</text><g transform="translate('+cx+' '+cy+')">'+POWER_ICON+'</g></g>';
}
// The monitor strip glows left to right like the screen picture: left side, three top zones, right side.
function stripStops(colors){
 // Nine zones, sampled evenly from a strip of any zone count.
 const raw=colors?.length?colors:[[0,0,0]],cs=Array.from({length:9},(_,i)=>raw[Math.round(i*(raw.length-1)/8)]),avg=(...c)=>[0,1,2].map(i=>c.reduce((a,x)=>a+x[i],0)/c.length);
 return [avg(cs[0],cs[1],cs[2]),cs[3],cs[4],cs[5],avg(cs[6],cs[7],cs[8])];
}
function lensStops(l,colors,beam){
 if(l.form==='strip'){const level=lampLevel(colors);return stripStops(colors).map((c,i)=>{const z=zoneStop(c,level);return '<stop offset="'+i*25+'%" stop-color="'+z.color+'" stop-opacity="'+z.opacity+'"/>'}).join('')}
 if(l.zones>1){const cs=(colors||Array.from({length:l.zones},()=>[0,0,0])).slice().reverse(),n=cs.length,level=lampLevel(colors);return cs.map((c,i)=>{const z=zoneStop(c,level),a='" stop-color="'+z.color+'" stop-opacity="'+z.opacity+'"/>';return '<stop offset="'+(i/n*100)+'%'+a+'<stop offset="'+((i+1)/n*100)+'%'+a}).join('')}
 return '<stop stop-color="#fff8ed"/><stop offset=".48" stop-color="'+beam+'"/><stop offset="1" stop-color="'+beam+'" stop-opacity=".65"/>';
}
// A segmented floor lamp's wall light: its zones from the foot (y 200) to the top (y -220),
// each at the centre of its zone, so the blur blends neighbours as the wall does.
function washStops(colors,zones){
 const cs=colors||Array.from({length:zones},()=>[0,0,0]),n=cs.length,level=lampLevel(colors);
 return cs.map((c,i)=>{const z=zoneStop(c,level);return {offset:(i+.5)/n,color:z.color,opacity:z.opacity}});
}
function washGradient(l,colors){
 if(l.form!=='floor'||l.zones<=1)return '';
 return '<linearGradient id="wash-'+l.id+'" gradientUnits="userSpaceOnUse" x1="0" y1="200" x2="0" y2="-220">'
  +washStops(colors,l.zones).map(z=>'<stop offset="'+z.offset.toFixed(4)+'" stop-color="'+z.color+'" stop-opacity="'+z.opacity+'"/>').join('')+'</linearGradient>';
}
function lensAxis(l){
 if(l.form!=='strip')return 'x1="0" y1="0" x2="0" y2="1"';
 const w=monitorWidthCm(environment.inches)*3.3/2+11;return 'gradientUnits="userSpaceOnUse" x1="'+(-w)+'" y1="0" x2="'+w+'" y2="0"';
}
// Every lamp gives the wall the same amount of light at the same brightness. A Play's
// spot is the reference; a larger wash spreads that light thinner (--wash-a is its opacity
// on the light wall, the dark scene scales the same way). White light is drawn stronger
// (--wash-boost): a pale wash barely shows on the light wall, while it brightens a real one.
const WASH_SPOT=Math.PI*125*100,WASH_LIGHT=.7;
function washShare(area){return +Math.min(1,WASH_LIGHT*WASH_SPOT/area).toFixed(3)}
function washBoost(colors){
 const lit=(colors||[]).filter(c=>Math.max(...c)>0);if(!lit.length)return 1;
 const sat=lit.reduce((a,c)=>a+(Math.max(...c)-Math.min(...c))/Math.max(...c),0)/lit.length;
 return +(1+.8*(1-sat)).toFixed(3);
}
// A neutral stand-in for a type without its own drawing yet: a rounded body of the type's
// size (3.3 units a cm, like the room) whose face glows, and a soft wall light round it. A
// floor or surface light stands on its origin; any other hangs centred on it. The visual
// library replaces this pair of functions.
function placeholderFrame(l){
 const t=typeOf(l.shape),w=clamp((t.width_cm??t.height_cm)*CAMERA_SCALE,20,400),h=clamp(t.height_cm*CAMERA_SCALE,16,600);
 const grounded=t.mount==='floor'||t.mount==='surface',top=grounded?-h:-h/2;
 // The light: a grounded type's lens above its foot, inside its body; else its middle.
 const glow=grounded?-clamp(t.lens_cm*CAMERA_SCALE,h*.15,h*.9):0;
 return {w,h,top,glow};
}
// A floor lamp on a thin pole: a round base, and at the top the uplighter's shallow head (its
// light faces the ceiling, with a light ring round its side) or a glowing shade.
function poleLampArt(l,glowOpacity){
 const {w,h,top}=placeholderFrame(l),up=l.shape==='uplighter';
 const head=up?clamp(9*CAMERA_SCALE,16,w*.4):clamp(30*CAMERA_SCALE,40,h*.3),hw=w/2;
 const base='<ellipse class="contact-shadow" cx="3" cy="2" rx="'+num(hw+6)+'" ry="4"/><ellipse fill="url(#body-metal)" stroke="#526075" stroke-width="1" cx="0" cy="-3" rx="'+num(hw*.85)+'" ry="5"/>';
 const pole='<rect x="-3" y="'+num(top+head-2)+'" width="6" height="'+num(h-head-3)+'" rx="3" fill="url(#body-metal)" stroke="#718097" stroke-width=".8"/>';
 const box='x="'+num(-hw-6)+'" y="'+num(top-6)+'" width="'+num(w+12)+'" height="'+num(h+12)+'"';
 if(up){
  const bowl='M'+num(-hw)+' '+num(top)+'H'+num(hw)+'L'+num(hw*.45)+' '+num(top+head)+'H'+num(-hw*.45)+'Z';
  const ring='x="'+num(-hw*.86)+'" y="'+num(top+head*.25)+'" width="'+num(hw*1.72)+'" height="'+num(Math.max(3,head*.22))+'" rx="1.5"';
  const rim='cx="0" cy="'+num(top)+'" rx="'+num(hw)+'" ry="4"';
  const a=washShare(Math.PI*(hw+130)*160);
  return {box,
   body:base+pole+'<path d="'+bowl+'" fill="url(#body-metal)" stroke="#64738a" stroke-width="1"/>',
   // Its light goes up the wall and onto the ceiling above the head.
   wash:'<ellipse class="render-wash" opacity="'+num(glowOpacity*1.1)+'" style="--wash-a:'+a+'" cx="0" cy="'+num(top-70)+'" rx="'+num(hw+130)+'" ry="160"/><ellipse class="render-wash" opacity="'+num(glowOpacity*1.2)+'" style="--wash-a:'+WASH_LIGHT+'" cx="0" cy="'+num(top-24)+'" rx="'+num(hw+40)+'" ry="60"/>',
   off:'<ellipse class="lens-off" '+rim+'/><rect class="lens-off" '+ring+'/>',
   lens:'<ellipse '+rim+' fill="url(#lens-'+l.id+')"/><rect '+ring+' fill="url(#lens-'+l.id+')"/><path class="render-bloom" stroke-width="22" opacity=".3" d="M'+num(-hw*.8)+' '+num(top-2)+'H'+num(hw*.8)+'"/>'};
 }
 const shade='M'+num(-hw*.62)+' '+num(top)+'H'+num(hw*.62)+'L'+num(hw)+' '+num(top+head)+'H'+num(-hw)+'Z',mid=top+head/2;
 return {box,
  body:base+pole,
  wash:'<ellipse class="render-wash" opacity="'+num(glowOpacity*1.1)+'" style="--wash-a:'+washShare(Math.PI*(hw+110)*170)+'" cx="0" cy="'+num(mid)+'" rx="'+num(hw+110)+'" ry="170"/><ellipse class="render-wash" opacity="'+num(glowOpacity*1.2)+'" style="--wash-a:'+WASH_LIGHT+'" cx="0" cy="'+num(mid)+'" rx="'+num(hw+40)+'" ry="'+num(head/2+40)+'"/>',
  off:'<path class="lens-off solid" d="'+shade+'"/>',
  lens:'<path d="'+shade+'" fill="url(#lens-'+l.id+')"/><path class="render-bloom" stroke-width="'+num(Math.min(40,hw))+'" opacity=".25" d="M0 '+num(top+6)+'V'+num(top+head-6)+'"/>'};
}
function placeholderArt(l,glowOpacity){
 if(l.shape==='uplighter'||l.shape==='floor-shade')return poleLampArt(l,glowOpacity);
 const {w,h,top,glow}=placeholderFrame(l),r=num(Math.min(w,h)/2*.6),inset=Math.min(4,w/6,h/6);
 // The glowing face: all of a small light; on a tall one a window round its light.
 const fh=h>w*1.6?Math.min(h-2*inset,Math.max(w*1.2,40)):h-2*inset;
 const fy=clamp(glow-fh/2,top+inset,top+h-inset-fh),fr=num(Math.max(0,Math.min(w-2*inset,fh)/2*.6));
 const face='x="'+num(-w/2+inset)+'" y="'+num(fy)+'" width="'+num(w-2*inset)+'" height="'+num(fh)+'" rx="'+fr+'"';
 const rx=num(w/2+90),ry=num(Math.min(h/2,220)+80),a=washShare(Math.PI*rx*ry);
 return {
  box:'x="'+num(-w/2-6)+'" y="'+num(top-6)+'" width="'+num(w+12)+'" height="'+num(h+12)+'"',
  body:'<ellipse class="contact-shadow" cx="3" cy="'+num(top+h+2)+'" rx="'+num(w/2+6)+'" ry="4"/><rect x="'+num(-w/2)+'" y="'+num(top)+'" width="'+num(w)+'" height="'+num(h)+'" rx="'+r+'" fill="url(#body-metal)" stroke="#64738a" stroke-width="1"/>',
  wash:'<ellipse class="render-wash" opacity="'+num(glowOpacity*1.1)+'" style="--wash-a:'+a+'" cx="0" cy="'+num(glow)+'" rx="'+rx+'" ry="'+ry+'"/><ellipse class="render-wash" opacity="'+num(glowOpacity*1.2)+'" style="--wash-a:'+WASH_LIGHT+'" cx="0" cy="'+num(glow)+'" rx="'+num(w/2+30)+'" ry="'+num(Math.min(h/2,160)+30)+'"/>',
  off:'<rect class="lens-off" '+face+'/>',
  lens:'<rect '+face+' fill="url(#lens-'+l.id+')"/><path class="render-bloom" stroke-width="'+num(Math.min(30,w*.6))+'" opacity=".25" d="M0 '+num(fy+4)+'V'+num(fy+fh-4)+'"/>'
 };
}
function lampSvg(l){
 const colors=liveColors(l),beam=beamColor(colors),power=opacityText(lampLevel(colors));
 let box='',body='',wash='',off='',lens='',hit='';
 const glowOpacity=.21;
 if(l.form==='floor'){
  box='x="-25" y="-239" width="50" height="477"';
  body='<ellipse class="contact-shadow" cx="5" cy="225" rx="28" ry="5"/><ellipse fill="url(#body-metal)" stroke="#526075" stroke-width="1" cx="0" cy="220" rx="20" ry="5"/><path d="M0 218v-17" stroke="#49566c" stroke-width="5"/><rect x="-7.5" y="-225" width="15" height="432" rx="7.5" fill="url(#body-metal)" stroke="#718097" stroke-width=".8"/><path class="object-edge" d="M-5 -215V196"/>';
  // The wall light runs the length of the lamp, as wide at the foot as at the top; a
  // segmented lamp lights the wall next to each zone in that zone's colour.
  const a=washShare(200*482-(4-Math.PI)*100*100),style=' style="--wash-a:'+a+(l.zones>1?';fill:url(#wash-'+l.id+')':'')+'"',dark=+(glowOpacity*a/WASH_LIGHT).toFixed(3);
  wash='<rect class="render-wash" opacity="'+dark+'"'+style+' x="-100" y="-262" width="200" height="482" rx="100"/><ellipse class="render-wash" opacity="'+dark+'"'+style+' cx="0" cy="-10" rx="44" ry="205"/>';
  off='<rect class="lens-off" x="-3.5" y="-220" width="7" height="420" rx="3.5"/>';
  lens='<path class="render-bloom" stroke-width="35" opacity=".3" d="M0 198V-218"'+(l.zones>1?' style="stroke:url(#wash-'+l.id+')"':'')+'/><rect x="-3.5" y="-220" width="7" height="420" rx="3.5" fill="url(#lens-'+l.id+')"/>';
 }else if(l.form==='strip'){
  const w=monitorWidthCm(environment.inches)*3.3/2,h=w*9/16;
  box='x="'+(-w-24)+'" y="'+(-h-24)+'" width="'+(2*w+48)+'" height="'+(2*h+48)+'"';
  const path='M'+(-w-11)+' '+h+'V'+(-h-11)+'H'+(w+11)+'V'+h;
  hit='<path class="hit" d="'+path+'" style="fill:none;stroke:transparent;stroke-width:25;pointer-events:stroke"/>';
  body='<path d="'+path+'" fill="none" stroke="#58667a" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>';
  const a=washShare((4*h+2*w+44)*94);
  wash='<path class="render-bloom" stroke-width="94" opacity="'+(+(glowOpacity*1.6*a/WASH_LIGHT).toFixed(3))+'" d="'+path+'" style="--wash-a:'+a+';stroke:url(#lens-'+l.id+')"/>';
  off='<path class="lens-off" stroke-width="5" d="'+path+'"/>';
  lens='<path class="render-emission" stroke-width="5" d="'+path+'" style="stroke:url(#lens-'+l.id+')"/><path d="'+path+'" fill="none" stroke="#fff3df" stroke-opacity=".6" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>';
 }else if(l.form==='table'){
  // Govee Table Lamp 2: a glowing shade with a rounded top over a light ring, a clear
  // glass foot round a dark waisted core, and a dark base. The origin is the foot.
  const shade='M-26 -29V-72A14 14 0 0 1 -12 -86H12A14 14 0 0 1 26 -72V-29Z';
  box='x="-32" y="-94" width="64" height="100"';
  body='<ellipse class="contact-shadow" cx="3" cy="0" rx="30" ry="4"/><rect x="-24" y="-6" width="48" height="6" rx="2" fill="#2b3442"/><rect class="table-glass" x="-25" y="-26" width="50" height="21" rx="3"/><path d="M-16 -7C-6 -12 -6 -20 -18 -25H18C6 -20 6 -12 16 -7Z" fill="url(#body-metal)" stroke="#526075" stroke-width=".6"/><rect x="-26" y="-29.5" width="52" height="3.5" rx="1.5" fill="#e6ebef" stroke="#9aa6b5" stroke-width=".6"/>';
  wash='<ellipse class="render-wash" opacity="'+(glowOpacity*1.1)+'" style="--wash-a:'+WASH_LIGHT+'" cx="0" cy="-57" rx="110" ry="100"/><ellipse class="render-wash" opacity="'+(glowOpacity*1.2)+'" style="--wash-a:'+WASH_LIGHT+'" cx="0" cy="-57" rx="60" ry="55"/>';
  off='<path class="lens-off solid" d="'+shade+'"/>';
  lens='<path d="'+shade+'" fill="url(#lens-'+l.id+')"/><path class="render-bloom" stroke-width="40" opacity=".25" d="M0 -40V-74"/><path class="object-edge" d="M-21 -36V-70"/>';
 }else if(l.form==='lamp'){
  ({box,body,wash,off,lens}=placeholderArt(l,glowOpacity));
 }else{
  box=l.vertical?'x="-23" y="-55" width="46" height="110"':'x="-55" y="-23" width="110" height="46"';
  const rotation=l.vertical?-90:0;
  body='<g transform="rotate('+rotation+')"><ellipse class="contact-shadow" cx="3" cy="13" rx="43" ry="5"/><rect x="-41" y="-12" width="82" height="24" rx="10" fill="url(#body-metal)" stroke="#64738a" stroke-width="1"/><path class="object-edge" d="M-30 -9h60"/></g>';
  // A Play faces the wall like every other lamp: its light spreads around it, above
  // and below the desktop, longest along the bar.
  wash='<g transform="rotate('+rotation+')"><ellipse class="render-wash" opacity="'+(glowOpacity*1.1)+'" style="--wash-a:'+WASH_LIGHT+'" cx="0" cy="0" rx="125" ry="100"/><ellipse class="render-wash" opacity="'+(glowOpacity*1.2)+'" style="--wash-a:'+WASH_LIGHT+'" cx="0" cy="0" rx="72" ry="48"/></g>';
  off='<g transform="rotate('+rotation+')"><rect class="lens-off" x="-35" y="-7" width="70" height="13" rx="6.5"/></g>';
  lens='<g transform="rotate('+rotation+')"><rect x="-35" y="-7" width="70" height="13" rx="6.5" fill="url(#lens-'+l.id+')"/><path class="render-bloom" stroke-width="29" opacity=".25" d="M-30 -2H30"/></g>';
 }
 const mark=healthMarkSvg(l);
 return '<g class="lamp '+(selected===l.id?'chosen':'')+'" data-lamp="'+l.id+'" transform="'+lampTransform(l)+'" role="button" tabindex="0" aria-label="'+esc(l.name)+'"><g data-beam style="--beam:'+beam+';--wash-boost:'+washBoost(colors)+'" pointer-events="none"><defs><linearGradient id="lens-'+l.id+'" '+lensAxis(l)+'>'+lensStops(l,colors,beam)+'</linearGradient>'+washGradient(l,colors)+'</defs><g data-sync-power opacity="'+power+'">'+wash+'</g>'+body+off+'<g data-sync-power opacity="'+power+'">'+lens+'</g></g>'+(hit||'<rect class="hit" '+box+' rx="8"/>')+'<rect class="outline" '+box+' rx="8" pointer-events="none"/>'+mark+'</g>';
}
const BEZEL=5;
// The room: the front wall, a floor with a 50 cm grid that runs toward the viewer and faint
// side walls, 600 cm wide (x -300..300), 300 cm high (ROOM_HEIGHT) and 300 cm deep.
// An SVG path point of a room place.
const spot=(x,h,d)=>{const p=camera.at(x,h,d);return num(p.x)+' '+num(p.y)};
function roomWallSvg(){
 const a=camera.at(-X_LIMIT,ROOM_HEIGHT),b=camera.at(X_LIMIT,0);
 return '<g id="room-wall" pointer-events="none"><rect x="'+a.x+'" y="'+a.y+'" width="'+(b.x-a.x)+'" height="'+(b.y-a.y)+'" fill="url(#wall-face)"/></g>';
}
function roomFloorSvg(){
 const X=X_LIMIT,D=ROOM_DEPTH,H=ROOM_HEIGHT;let grid='';
 for(let x=-X;x<=X;x+=50)grid+='M'+spot(x,0,0)+'L'+spot(x,0,D);
 for(let d=50;d<=D;d+=50)grid+='M'+spot(-X,0,d)+'L'+spot(X,0,d);
 return '<g id="room-floor" pointer-events="none">'
  +'<path class="side-wall" d="M'+spot(-X,0,0)+'L'+spot(-X,0,D)+'L'+spot(-X,H,D)+'L'+spot(-X,H,0)+'Z" fill="url(#side-left)"/>'
  +'<path class="side-wall" d="M'+spot(X,0,0)+'L'+spot(X,0,D)+'L'+spot(X,H,D)+'L'+spot(X,H,0)+'Z" fill="url(#side-right)"/>'
  +'<path class="floor-face" d="M'+spot(-X,0,0)+'L'+spot(X,0,0)+'L'+spot(X,0,D)+'L'+spot(-X,0,D)+'Z" fill="url(#floor-face)"/>'
  +'<path class="floor-grid" d="'+grid+'"/>'
  +'<path class="room-edge" d="M'+spot(-X,0,D)+'L'+spot(-X,0,0)+'L'+spot(X,0,0)+'L'+spot(X,0,D)+'M'+spot(-X,0,0)+'L'+spot(-X,H,0)+'M'+spot(X,0,0)+'L'+spot(X,H,0)+'"/></g>';
}
// The objects of the room, far first. A piece is drawn at its front edge, over what stands
// under its top; the desk's back legs and crossbar are drawn apart at their own depth, so a
// light under the top in front of them is drawn over them. Whatever stands on or above a
// piece's top inside its footprint (a light, the display, the Sync Box) is drawn after the
// piece; the rest goes by its depth: a light by its base. Among objects raised to the same piece front, the piece comes
// first and the rest go by their own depth (d), so a light behind the monitor on the desk top
// is still drawn before it. Each item that hides what is drawn before it gives its shapes on
// the screen (cover), which the X-ray reads.
function drawDepth(x,d,h){let k=d;for(const p of [deskPiece(),...(environment.cabinets??[])])if(p&&covers(p,x,d)&&h>=p.height)k=Math.max(k,pieceFront(p));return k}
function sceneItems(){
 const g=wallGeometry(),s=strip(),items=[];
 for(const c of environment.cabinets??[])items.push({key:pieceFront(c),piece:true,d:pieceBack(c),svg:()=>cabinetSvg(c),cover:()=>cabinetCover(c)});
 if(environment.desk){
  const s=deskShape(g);
  items.push({key:s.back,piece:true,d:s.d0,svg:()=>deskBackSvg(g),cover:()=>deskBackCover(g)});
  items.push({key:s.d1,piece:true,d:s.d0,svg:()=>deskSvg(g),cover:()=>deskFrontCover(g)});
 }
 if(environment.display)items.push({key:drawDepth(s.x,s.d??0,s.h),d:s.d??0,svg:()=>displaySvg(g)+(mode==='sync'?syncScreenSvg(g):sceneScreenSvg(g)),cover:()=>displayCover(g)});
 if(syncHere())items.push({key:drawDepth(boxX(),boxDepth(),deskTop()),d:boxDepth(),svg:syncBoxSvg,cover:boxCover});
 for(const l of activeLamps())items.push({key:drawDepth(l.x,l.d||0,l.h),d:l.d||0,lamp:l.id,svg:()=>lampSvg(l)});
 // The sort is stable: items of the same key, piece priority and depth keep their order.
 return items.sort((a,b)=>a.key-b.key||!!b.piece-!!a.piece||a.d-b.d);
}
// Screen shapes for the X-ray: a wall-units rectangle drawn at depth d (as camera.depth moves
// it) and a polygon of room places.
function wallCover(d,{x,y,w,h}){const k=camera.scale(d),p=(px,py)=>[num(k*px+CAMERA_X*(1-k)),num(k*py+HORIZON_Y*(1-k))];return [p(x,y),p(x+w,y),p(x+w,y+h),p(x,y+h)]}
function roomCover(places){return places.map(([x,h,d])=>{const p=camera.at(x,h,d);return [num(p.x),num(p.y)]})}
// The desk: a tabletop from its back edge to its front, the wall drawing of its front edge
// and legs moved to their depths. It is two scene items: deskBackSvg draws the floor shadow,
// the back legs and the crossbar, deskSvg the front legs, the top and the edge; deskBackCover
// and deskFrontCover give their shapes on the screen.
function deskShape({w,left,top}){
 const right=left+w,d0=environment.deskDepth??0,d1=d0+(environment.deskDeep??PIECE_DEEP.desk.fallback),ht=environment.height,x0=(environment.deskX??0)-environment.width/2,x1=x0+environment.width;
 const legs=[left+15,right-27].map(x=>({x,y:top+13,w:12,h:740-top-15,foot:{x:x-9,y:736,w:30,h:4}}));
 return {d0,d1,x0,x1,ht,legs,back:d0+4,front:d1-4,bar:{x:left+17,y:top+23,w:w-34,h:5},edge:{x:left,y:top,w,h:16},top:[[x0,ht,d0],[x1,ht,d0],[x1,ht,d1],[x0,ht,d1]]};
}
const deskLegCovers=(s,d)=>s.legs.flatMap(l=>[wallCover(d,l),wallCover(d,l.foot)]);
function deskBackCover(g){const s=deskShape(g);return [...deskLegCovers(s,s.back),wallCover(s.back,s.bar)]}
function deskFrontCover(g){const s=deskShape(g);return [...deskLegCovers(s,s.front),roomCover(s.top),wallCover(s.d1,s.edge)]}
function deskLegsSvg(s,top){return s.legs.map(l=>'<rect x="'+l.x+'" y="'+l.y+'" width="'+l.w+'" height="'+l.h+'" rx="2" fill="var(--furniture-metal)"/><path d="M'+(l.x+1)+' '+(top+22)+'V736" stroke="#ffffff" stroke-opacity=".18"/><rect x="'+l.foot.x+'" y="'+l.foot.y+'" width="'+l.foot.w+'" height="'+l.foot.h+'" rx="2" fill="var(--furniture-metal)"/>').join('')}
// The back of the desk is pressed like the desk; the front part keeps the keyboard focus.
function deskBackSvg(g){
 const s=deskShape(g),{d0,d1,x0,x1}=s;
 const shadow='<path class="furniture-shadow" d="M'+spot(x0-3,0,d0)+'L'+spot(x1+3,0,d0)+'L'+spot(x1+6,0,d1+6)+'L'+spot(x0-6,0,d1+6)+'Z" fill="#172334" opacity=".14" filter="url(#furniture-shadow)"/>';
 return '<g class="desk-back'+(selected==='desk'?' chosen':'')+'" data-select="desk" aria-hidden="true">'+shadow+'<g'+camera.depth(s.back)+'>'+deskLegsSvg(s,g.top)+'<rect x="'+s.bar.x+'" y="'+s.bar.y+'" width="'+s.bar.w+'" height="'+s.bar.h+'" rx="2" fill="var(--furniture-metal)" opacity=".55"/></g></g>';
}
function deskSvg(g){
 const {w,left,top}=g,right=left+w,s=deskShape(g),{d0,d1,x0,x1,ht}=s;
 let desk='<g'+camera.depth(s.front)+'>'+deskLegsSvg(s,top)+'</g>';
 desk+='<path class="desk-top" d="M'+s.top.map(p=>spot(...p)).join('L')+'Z" fill="url(#wood-top)"/>';
 desk+='<g'+camera.depth(d1)+'><rect x="'+s.edge.x+'" y="'+s.edge.y+'" width="'+s.edge.w+'" height="'+s.edge.h+'" rx="3" fill="url(#wood-face)"/><path d="M'+(left+3)+' '+(top+1)+'H'+(right-3)+'" stroke="var(--wood-edge)" stroke-width="2"/><path d="M'+(left+8)+' '+(top+8)+'H'+(right-8)+'M'+(left+17)+' '+(top+11)+'H'+(right-28)+'" stroke="#70451f" stroke-opacity=".12" stroke-width=".6"/></g>';
 const deskHit='<path d="M'+spot(x0-1.5,ht+3.6,d0)+'L'+spot(x1+1.5,ht+3.6,d0)+'L'+spot(x1+1.5,ht-10,d1)+'L'+spot(x0-1.5,ht-10,d1)+'Z" fill="transparent"/>';
 return '<g class="desk-group '+(selected==='desk'?'chosen':'')+'" data-select="desk" tabindex="0" role="button" aria-label="Desk">'+desk+'<path class="furniture-select"'+camera.depth(d0)+' d="M'+left+' '+(top-6)+'H'+right+'"/>'+deskHit+'</g>';
}
// The display at the screen's depth; on a desk it stands on the tabletop, else it hangs.
// The diagonal measures the picture, so the bezel is drawn outside it and Sync samples sit on
// the picture's edge. On a desk a stem (5 units wide) and a foot hold it on the top.
function displayShape({cx,cy,mw,mh,top}){
 const bottom=cy+mh/2,B=BEZEL;
 return {d:strip().d??0,bezel:{x:cx-mw/2-B,y:cy-mh/2-B,w:mw+2*B,h:mh+2*B},stem:environment.desk?{x:cx-2.5,y:bottom+B,w:5,h:Math.max(0,top-bottom-B-9)}:null,foot:environment.desk?[[cx,top-10],[cx-31,top-3],[cx+31,top-3]]:null};
}
function displayCover(g){
 const s=displayShape(g),k=camera.scale(s.d),p=([x,y])=>[num(k*x+CAMERA_X*(1-k)),num(k*y+HORIZON_Y*(1-k))];
 return [wallCover(s.d,s.bezel),...(s.stem?[wallCover(s.d,s.stem),s.foot.map(p)]:[])];
}
function displaySvg(g){
 const {cx,cy,mw,mh}=g,mx=cx-mw/2,my=cy-mh/2,s=displayShape(g),B=BEZEL;
 const stand=s.stem?'<path d="M'+cx+' '+s.stem.y+'v'+s.stem.h+'" stroke="var(--furniture-metal)" stroke-width="'+s.stem.w+'"/><path d="M'+s.foot[0].join(' ')+'l'+(s.foot[1][0]-s.foot[0][0])+' '+(s.foot[1][1]-s.foot[0][1])+'h'+(s.foot[2][0]-s.foot[1][0])+'Z" fill="var(--furniture-metal)"/>':'';
 const monitor='<rect x="'+s.bezel.x+'" y="'+s.bezel.y+'" width="'+s.bezel.w+'" height="'+s.bezel.h+'" rx="7" fill="#445367" stroke="#77879b" stroke-width="1"/><rect x="'+mx+'" y="'+my+'" width="'+mw+'" height="'+mh+'" rx="3" fill="url(#glass-face)"/><path d="M'+(mx+3)+' '+(my+1)+'H'+(mx+mw-3)+'" stroke="#eaf5ff" stroke-opacity=".4"/>'+stand+'<circle cx="'+cx+'" cy="'+(my+mh+B/2)+'" r=".9" fill="#c8d7e9" opacity=".5"/>';
 return '<g class="monitor-group '+(selected==='monitor'?'chosen':'')+(selected&&selected===wrapOf(lamps)?.id?' paired':'')+'" data-select="monitor" tabindex="0" role="button" aria-label="Display"'+camera.depth(strip().d??0)+'>'+monitor+'<rect class="furniture-select" x="'+(mx-3-BEZEL)+'" y="'+(my-3-BEZEL)+'" width="'+(mw+6+2*BEZEL)+'" height="'+(mh+6+2*BEZEL)+'" rx="9"/></g>';
}
// A cabinet: a wood top from its back edge to its front over a front with one drawer and a
// plinth, at any width and height.
// cabinetSvg draws these shapes (top is the height of the front, lid the wood top); cabinetCover gives the solid ones on the screen (the plinth
// shadow is see-through).
function cabinetShape(c){
 const w=c.width*3.3,left=500+c.x*3.3-w/2,top=740-c.height*3.3,d0=c.depth??0,d1=d0+(c.deep??PIECE_DEEP.cabinet.fallback),x0=c.x-c.width/2,x1=c.x+c.width/2;
 return {w,left,top,d0,d1,x0,x1,body:{x:left+2,y:top+10,w:w-4,h:732-top-10},edge:{x:left,y:top,w,h:14},lid:[[x0,c.height,d0],[x1,c.height,d0],[x1,c.height,d1],[x0,c.height,d1]]};
}
function cabinetCover(c){const s=cabinetShape(c);return [roomCover(s.lid),wallCover(s.d1,s.body),wallCover(s.d1,s.edge)]}
function cabinetSvg(c){
 const sh=cabinetShape(c),{w,left,top,d0,d1,x0,x1}=sh,right=left+w,cx=left+w/2,body=732-top-14,dh=Math.min(18*3.3,body*.4),pw=Math.min(34,w*.4);
 let s='<path class="furniture-shadow" d="M'+spot(x0-2,0,d0)+'L'+spot(x1+2,0,d0)+'L'+spot(x1+4,0,d1+4)+'L'+spot(x0-4,0,d1+4)+'Z" fill="#172334" opacity=".16" filter="url(#furniture-shadow)"/>';
 s+='<path class="cabinet-top" d="M'+sh.lid.map(p=>spot(...p)).join('L')+'Z" fill="url(#wood-top)"/>';
 let f='<rect x="'+(left+6)+'" y="732" width="'+(w-12)+'" height="8" fill="#2b3442" opacity=".5"/>';
 f+='<rect x="'+sh.body.x+'" y="'+sh.body.y+'" width="'+sh.body.w+'" height="'+sh.body.h+'" rx="2" fill="var(--wood-front)"/>';
 f+='<rect x="'+(left+5)+'" y="'+(top+16)+'" width="'+(w-10)+'" height="'+(dh-3)+'" rx="2" fill="var(--wood-top)" fill-opacity=".3" stroke="#5a3d22" stroke-opacity=".25"/>';
 f+='<rect x="'+(cx-pw/2)+'" y="'+(top+14.5+dh/2-2.5)+'" width="'+pw+'" height="5" rx="2.5" fill="var(--furniture-metal)"/>';
 if(body-dh>8)f+='<rect x="'+(left+5)+'" y="'+(top+16+dh)+'" width="'+(w-10)+'" height="'+(732-top-19-dh)+'" rx="2" fill="none" stroke="#5a3d22" stroke-opacity=".2"/>';
 f+='<rect x="'+sh.edge.x+'" y="'+sh.edge.y+'" width="'+sh.edge.w+'" height="'+sh.edge.h+'" rx="3" fill="url(#wood-face)"/><path d="M'+(left+3)+' '+(top+1)+'H'+(right-3)+'" stroke="var(--wood-edge)" stroke-width="2"/>';
 return '<g class="cabinet-group'+(selected===c.id?' chosen':'')+'" data-select="'+c.id+'" tabindex="0" role="button" aria-label="'+CABINET.name+'">'+s+'<g'+camera.depth(d1)+'>'+f+'</g><path class="furniture-select"'+camera.depth(d0)+' d="M'+left+' '+(top-6)+'H'+right+'"/></g>';
}
// The Sync Box on the desktop of its room, halfway between the desk's back and front edges.
// Its front light shows the box: dark when it is not connected or not answering, dim when
// ready, lit while it syncs.
function boxLed(){return box.syncing===true?'sync':box.state==='ready'?'ready':'off'}
function boxDepth(){return environment.desk?(environment.deskDepth??0)+(environment.deskDeep??PIECE_DEEP.desk.fallback)/2:0}
function boxShape(){const top=740-deskTop()*3.3,bx=500+boxX()*3.3,w=BOX_W*3.3,h=BOX_H*3.3;return {bx,x:bx-w/2,y:top-h,w,h}}
function boxCover(){return [wallCover(boxDepth(),boxShape())]}
function syncBoxSvg(){
 if(!syncHere())return '';
 const {bx,x,y,w,h}=boxShape();
 return '<g class="box-group'+(selected==='box'?' chosen':'')+'" data-select="box" data-led="'+boxLed()+'" tabindex="0" role="button" aria-label="Sync Box"'+camera.depth(boxDepth())+'>'
  +'<rect x="'+(x-5)+'" y="'+(y-10)+'" width="'+(w+10)+'" height="'+(h+12)+'" fill="transparent"/>'
  +'<rect class="box-body" x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="3"/>'
  +'<path d="M'+(x+3)+' '+(y+1)+'H'+(x+w-3)+'" stroke="#ffffff" stroke-opacity=".2"/>'
  +'<rect class="box-led" x="'+(bx-10)+'" y="'+(y+h-3.6)+'" width="20" height="1.6" rx=".8"/>'
  +'<rect class="furniture-select" x="'+(x-4)+'" y="'+(y-4)+'" width="'+(w+8)+'" height="'+(h+8)+'" rx="5"/></g>';
}
// What is drawn under the selected light, over the objects: its place on the floor (a dashed
// ring) and, for a light above the floor, a line down to it. Other lights draw neither.
const lightRadius=l=>l.form==='floor'||l.form==='lamp'?12:l.form==='table'?10:14;
function lightMarkSvg(l){
 const d=l.d||0,foot=camera.at(l.x,0,d),r=camera.floorRadii(lightRadius(l),d);
 let out='<ellipse class="floor-mark" cx="'+foot.x+'" cy="'+foot.y+'" rx="'+num(r.rx)+'" ry="'+num(r.ry)+'"/>';
 if(l.h>0){const top=camera.at(l.x,l.h,d);out+='<path class="drop-line" d="M'+top.x+' '+top.y+'V'+foot.y+'"/>'}
 return out;
}
// One overlay holds the mark of the selected light, or nothing.
function lightMarkGroup(){
 const l=activeLamps().find(l=>l.id===selected&&l.form!=='strip');
 return l?'<g class="light-mark" data-mark-for="'+l.id+'">'+lightMarkSvg(l)+'</g>':'';
}
function lightMarksSvg(){return '<g id="light-marks" pointer-events="none">'+lightMarkGroup()+'</g>'}
// A press selects without drawing the scene again: the mark moves to the pressed light here.
function moveLightMark(){const overlay=$('#stage').querySelector('#light-marks');if(overlay)overlay.innerHTML=lightMarkGroup()}
// X-ray: a light that furniture hides, even partly, is drawn again over that furniture,
// clipped to its shapes, see-through and outlined in its own colour. What hides a light is
// read from the drawing: the shapes of the furniture drawn after it (sceneItems) that cover
// points on its body.
const XRAY_OPACITY=.55;
function insidePolygon([x,y],poly){
 let inside=false;
 for(let i=0,j=poly.length-1;i<poly.length;j=i++){const [xi,yi]=poly[i],[xj,yj]=poly[j];if((yi>y)!==(yj>y)&&x<(xj-xi)*(y-yi)/(yj-yi)+xi)inside=!inside}
 return inside;
}
// Points on a light's body as lampSvg draws it, on the screen.
function lampSamples(l){
 const o=lampOrigin(l),pts=[],line=(x0,y0,x1,y1,n)=>{for(let i=0;i<=n;i++)pts.push([x0+(x1-x0)*i/n,y0+(y1-y0)*i/n])},grid=(x0,x1,y0,y1,nx,ny)=>{for(let j=0;j<=ny;j++)line(x0,y0+(y1-y0)*j/ny,x1,y0+(y1-y0)*j/ny,nx)};
 if(l.form==='floor')grid(-6,6,-222,218,2,22);
 else if(l.form==='table')grid(-24,24,-84,-2,4,6);
 else if(l.form==='lamp'&&(l.shape==='uplighter'||l.shape==='floor-shade')){const f=placeholderFrame(l),head=f.h*.15;grid(-f.w/2+3,f.w/2-3,f.top+2,f.top+head,4,2);line(0,f.top+head,0,-3,12)}
 else if(l.form==='lamp'){const f=placeholderFrame(l);grid(-f.w/2+3,f.w/2-3,f.top+3,f.top+f.h-3,4,6)}
 else if(l.form==='strip'){const w=monitorWidthCm(environment.inches)*3.3/2,h=w*9/16,X=w+11,T=-h-11;line(-X,h,-X,T,8);line(-X,T,X,T,16);line(X,T,X,h,8)}
 else{grid(-40,40,-11,11,8,2);if(l.vertical)pts.forEach(p=>{const [x,y]=p;p[0]=y;p[1]=-x})}
 return pts.map(([x,y])=>[o.x+x*o.k,o.y+y*o.k]);
}
// How much of a light is hidden (0..1) and the screen polygons of what hides it.
function occlusion(l,items=sceneItems()){
 const at=items.findIndex(item=>item.lamp===l.id),covers=at<0?[]:items.slice(at+1).filter(item=>item.cover).map(item=>item.cover());
 const pts=lampSamples(l),used=new Set();let hidden=0;
 for(const p of pts){let hit=false;covers.forEach((polys,i)=>{if(polys.some(q=>insidePolygon(p,q))){hit=true;used.add(i)}});if(hit)hidden++}
 return {hidden:pts.length?num(hidden/pts.length):0,polygons:covers.filter((_,i)=>used.has(i)).flat()};
}
// The ghost is the light's own drawing without its wall light, glow and ids (the gradients stay
// with the light, so live colours reach both), and it is pressed and dragged like the light.
// It sits over the objects, under the marks and labels.
function layerGhosts(items){
 const stage=$('#stage'),NS='http://www.w3.org/2000/svg';
 stage.querySelector('#xray')?.remove();
 const layer=document.createElementNS(NS,'g');layer.id='xray';
 const defs=document.createElementNS(NS,'defs');layer.append(defs);
 for(const l of activeLamps()){
  const node=stage.querySelector('[data-lamp="'+l.id+'"]'),o=node&&occlusion(l,items);if(!o?.hidden)continue;
  const clip=document.createElementNS(NS,'clipPath');clip.id='xray-clip-'+l.id;clip.setAttribute('clipPathUnits','userSpaceOnUse');
  clip.innerHTML=o.polygons.map(q=>'<polygon points="'+q.map(p=>p.join(',')).join(' ')+'"/>').join('');defs.append(clip);
  const copy=node.cloneNode(true),beam=copy.querySelector('[data-beam]');
  beam?.querySelector(':scope > g[data-sync-power]')?.remove();
  copy.querySelectorAll('defs,.render-bloom').forEach(n=>n.remove());
  copy.querySelectorAll('[id]').forEach(n=>n.removeAttribute('id'));
  const ghost=document.createElementNS(NS,'g');ghost.setAttribute('class','lamp xray-ghost'+(selected===l.id?' chosen':''));
  ghost.dataset.ghost=l.id;ghost.setAttribute('clip-path','url(#'+clip.id+')');ghost.setAttribute('aria-hidden','true');
  const body=document.createElementNS(NS,'g');body.setAttribute('class','xray-body');body.setAttribute('opacity',String(XRAY_OPACITY));body.setAttribute('transform',node.getAttribute('transform'));
  const outline=copy.querySelector(':scope > .outline');outline?.remove();
  body.append(...copy.childNodes);
  const b=lampBox(l);
  body.insertAdjacentHTML('beforeend','<rect class="xray-outline" x="'+b.left+'" y="'+b.top+'" width="'+(b.right-b.left)+'" height="'+(b.bottom-b.top)+'" rx="8" fill="none" stroke="'+(beam?.style.getPropertyValue('--beam')||NEUTRAL_BEAM)+'" stroke-width="1.2" vector-effect="non-scaling-stroke" pointer-events="none"/>');
  // The selection outline, dashed, at full strength over the furniture.
  const chosen=document.createElementNS(NS,'g');chosen.setAttribute('class','xray-select');chosen.setAttribute('transform',node.getAttribute('transform'));chosen.setAttribute('pointer-events','none');
  if(outline){outline.setAttribute('stroke-dasharray','5 4');chosen.append(outline)}
  ghost.append(body,chosen);layer.append(ghost);
 }
 if(!layer.querySelector('[data-ghost]'))return;
 const marks=stage.querySelector('#light-marks');if(marks)marks.before(layer);else stage.append(layer);
}
// The monitor picture in the Sync view: a soft gradient of the strip's emitted colours
// while Sync runs; otherwise a fixed radial demo picture that the lamps preview.
function liveScreenStops(){
 const colors=liveState()==='active'?emittedColors(strip()):null;
 return colors&&colors.length>=9?stripStops(colors).map(rgbHex):null;
}
const syncPreview=()=>mode==='sync'&&liveState()!=='active';
const scenePreview=()=>mode!=='sync'&&liveState()==='active'&&activeLamps().some(l=>liveSnapshot.lamps?.[l.id]?.source==='sync-output');
// A warm white, each lamp at its correction without Sync: what the demo scene shows.
const SCENE_DEMO=[255,214,170];
function sceneDemoColors(l){
 if(!connected(l)||l.unbound||l.enabled===false)return null;
 const k=corr(l,'scene')/100;if(!(k>0))return null;
 return Array.from({length:l.zones},()=>SCENE_DEMO.map(v=>Math.round(v*k)));
}
// The view without Sync has no picture; while its scene is a demo the screen says so.
function sceneScreenSvg({cx,cy,mh}){
 return '<g id="scene-screen" pointer-events="none"'+camera.depth(strip().d??0)+'><text class="screen-demo" x="'+(cx+mh*.03)+'" y="'+cy+'" font-size="'+(+(mh*.2).toFixed(1))+'" text-anchor="middle" dominant-baseline="central" opacity="'+(scenePreview()?1:0)+'" data-scene-demo>Demo</text></g>';
}
const screenDemo=()=>mode==='sync'&&!liveScreenStops();
const screenStops=()=>liveScreenStops()||Array(5).fill(SCREEN_DARK);
const SCREEN_DARK='#1d222b',DEMO_WEDGES=90;
// The demo picture is a colour wheel around the screen centre, so every point of the
// perimeter, and so every lamp zone, gets its own hue. u runs left to right, v bottom to top.
function demoHue(u,v){const a=Math.atan2((v-.5)*2,(u-.5)*2)*180/Math.PI;return (a+360)%360}
function hueRgb(hue){
 const s=.62,l=.55,c=(1-Math.abs(2*l-1))*s,x=c*(1-Math.abs(hue/60%2-1)),m=l-c/2;
 const [r,g,b]=hue<60?[c,x,0]:hue<120?[x,c,0]:hue<180?[0,c,x]:hue<240?[0,x,c]:hue<300?[x,0,c]:[c,0,x];
 return [r,g,b].map(v=>(v+m)*255);
}
const demoColor=(u,v)=>rgbHex(hueRgb(demoHue(u,v)));
// What Sync would send each zone from the demo picture: its colour where the zone samples,
// dimmed by the zone's falloff gain and the lamp's correction.
function demoColors(l){
 if(!connected(l)||l.unbound)return null;
 const rows=syncProjection(l);if(!rows.length)return null;
 const rgb=hex=>[1,3,5].map(k=>parseInt(hex.slice(k,k+2),16)),k=l.scale/100;
 const sample=point=>rgb(demoColor(point[0],point[1]));
 // A deep light averages the picture over its window, as Sync averages the capture.
 const colors=rows.map(row=>row.point&&row.gain>0?windowSample(sample,row.point,row.spread).map(v=>Math.round(v*row.gain*k)):[0,0,0]);
 return colors.some(c=>c.some(v=>v>0))?colors:null;
}
// The demo watermark is .2 of the screen height with .3em tracking; tracking trails the last letter,
// so the anchor moves right by half of it (.03 of the height) to centre the letters.
// Wedges in the screen's normalised space, so a wedge's hue is the hue demoColor gives its points.
function demoWheelSvg(cx,cy,mw,mh){
 let out='';
 for(let i=0;i<DEMO_WEDGES;i++){
  const a0=i*360/DEMO_WEDGES,a1=(i+1)*360/DEMO_WEDGES,p=a=>{const t=a*Math.PI/180;return (cx+Math.cos(t)*mw)+' '+(cy-Math.sin(t)*mh)};
  const color=rgbHex(hueRgb((a0+a1)/2));
  out+='<path d="M'+cx+' '+cy+'L'+p(a0)+'L'+p(a1)+'Z" fill="'+color+'" stroke="'+color+'" stroke-width=".8"/>';
 }
 return out;
}
function syncScreenSvg({cx,cy,mw,mh}){
 const stops=screenStops(),offsets=[0,25,50,75,100],x=cx-mw/2,y=cy-mh/2,w=mw,h=mh,demo=screenDemo();
 return '<g id="sync-screen" pointer-events="none"'+camera.depth(strip().d??0)+'><defs><clipPath id="screen-clip"><rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="3"/></clipPath><linearGradient id="screen-colors" x1="0" y1="0" x2="1" y2="0">'+offsets.map((o,i)=>'<stop offset="'+o+'%" stop-color="'+stops[i]+'"/>').join('')+'</linearGradient><linearGradient id="screen-shade" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0f1c2a" stop-opacity="0"/><stop offset="1" stop-color="#0f1c2a" stop-opacity=".45"/></linearGradient></defs><rect class="screen-off" x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="3"/><rect id="screen-image" x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="3" fill="url(#screen-colors)" opacity="'+(demo?0:1)+'"/><g id="screen-demo-image" clip-path="url(#screen-clip)" opacity="'+(demo?1:0)+'">'+demoWheelSvg(cx,cy,mw,mh)+'</g><rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="3" fill="url(#screen-shade)"/><text class="screen-demo" x="'+(cx+h*.03)+'" y="'+cy+'" font-size="'+(+(h*.2).toFixed(1))+'" text-anchor="middle" dominant-baseline="central" opacity="'+(demo?1:0)+'" data-screen-demo>Demo</text></g>';
}
function syncZones(l,{cx,cy,mw,mh}){
 const screen=([u,v])=>[cx+(u-.5)*mw,cy+(.5-v)*mh];
 return syncProjection(l).map((row,i)=>{
  const p=syncPlace(l),{x,y}=camera.at(p.x,zoneHeight(l,i),p.d);
  if(!row.point||row.gain<=0)return {x,y,on:false};
  const [u,v]=row.point,[sx,sy]=screen(row.point);
  return {x,y,on:true,u,v,sx,sy,c:zoneColor(l,i),band:row.spread>0?windowBand(row.point,row.spread).map(screen):null};
 });
}
// The smoothing window on the screen edge: from one end of the window to the other along the
// perimeter, through every corner it wraps round. The window is at most half an edge each
// way (syncSpread at the back of the room), so it never closes on itself.
function windowBand(point,spread){
 const centre=perimeterDistance(point),start=centre-spread,end=centre+spread,points=[perimeterPoint(wrap4(start))];
 for(let corner=Math.floor(start)+1;corner<end;corner++)points.push(perimeterPoint(wrap4(corner)));
 points.push(perimeterPoint(wrap4(end)));
 return points;
}
function bandMarkup(l,z,i){return z.band?'<path class="sync-window" data-k="'+l.id+':w'+i+'" stroke="'+z.c+'" d="M'+z.band.map(p=>p.join(' ')).join('L')+'"/>':''}
function rayMarkup(l,z,i){return '<path class="ray" data-k="'+l.id+':r'+i+'" stroke="'+z.c+'" d="M'+z.x+' '+z.y+'L'+z.sx+' '+z.sy+'"/><rect class="zone-tick" data-k="'+l.id+':t'+i+'" x="'+(z.x-3)+'" y="'+(z.y-3)+'" width="6" height="6" rx="1.5" fill="'+z.c+'"/>'}
function sampleMarkup(l,z,i){return '<circle class="sample" data-k="'+l.id+':s'+i+'" cx="'+z.sx+'" cy="'+z.sy+'" r="3.5" fill="'+z.c+'"/>'}
function syncLinksSvg(geo){
 let out='<g id="sync-links" pointer-events="none">';
 if(selected==='monitor'){
  for(const l of lamps){
   if(followsScreen(l)||l.unbound||l.enabled===false||lampDark(l))continue;
   syncZones(l,geo).forEach((z,i)=>{if(z.on)out+=bandMarkup(l,z,i)+rayMarkup(l,z,i)+sampleMarkup(l,z,i)});
  }
  return out+'</g>';
 }
 const l=lamps.find(l=>l.id===selected);if(!l||l.unbound)return '';
 syncZones(l,geo).forEach((z,i)=>{
  if(!z.on){if(!followsScreen(l))out+='<circle class="zone-off" cx="'+z.x+'" cy="'+z.y+'" r="2.5"/>';return}
  if(!followsScreen(l))out+=bandMarkup(l,z,i)+rayMarkup(l,z,i);
  out+=sampleMarkup(l,z,i);
 });
 return out+'</g>';
}
// The fade zone of the current view; switched off, it stays as a faint outline to select and turn on.
function syncVisibilitySvg(){
 const P=zonePoints(),sx=x=>500+x*3.3,sy=h=>740-h*3.3,pt=p=>sx(p.x)+' '+sy(p.h),on=environment.fade[view()];
 if(!P)return '';
 let out='<g id="sync-visibility" class="zone-group'+(selected==='zone'?' chosen':'')+(on?'':' fade-off')+'" data-select="zone" role="button" aria-label="Fade zone">';
 out+='<path class="zone-hit" pointer-events="all" d="M'+P.map(pt).join('L')+'Z"/>';
 out+='<path class="fade-line" pointer-events="none" d="M'+pt(P[0])+'L'+pt(P[1])+'"/>';
 out+='<path class="fade-line zero" pointer-events="none" d="M'+pt(P[2])+'L'+pt(P[3])+'L'+pt(P[4])+'L'+pt(P[5])+'"/>';
 out+='<path class="fade-line side" pointer-events="none" d="M'+pt(P[1])+'L'+pt(P[2])+'M'+pt(P[5])+'L'+pt(P[0])+'"/>';
 if(on)out+='<g pointer-events="none">'+tagSvg(sx(P[1].x)+4,sy(P[1].h),'100%','',0,'start')+tagSvg(sx(P[2].x)+4,sy(P[2].h),'0%','',0,'start')+'</g>';
 return out+'</g>';
}
// The wall drawing of the display and the desk (depth 0, as the flat view drew them);
// camera.depth moves each to its depth.
function wallGeometry(){const s=strip(),cx=500+s.x*3.3,cy=740-s.h*3.3,mw=monitorWidthCm(environment.inches)*3.3,mh=mw*9/16,w=environment.width*3.3,dc=500+(environment.deskX??0)*3.3;return {cx,cy,mw,mh,w,left:dc-w/2,top:740-environment.height*3.3}}
// Where they are drawn: the display at the screen's depth, the tabletop's back edge (the
// desk's stored depth, where its handles are) and ax, the screen centre on the wall.
function sceneGeometry(){
 const s=strip(),m=camera.at(s.x,s.h,s.d??0),mw=monitorWidthCm(environment.inches)*3.3*m.k,a=camera.at((environment.deskX??0)-environment.width/2,environment.height,environment.deskDepth??0);
 return {cx:m.x,cy:m.y,mw,mh:mw*9/16,k:m.k,w:environment.width*3.3*a.k,left:a.x,top:a.y,ax:camera.at(s.x,0).x};
}

// ------------------------------------------------------------ render --
let focusState=new Map(),skipClick=false,menuOpen=false;
function focusKey(n){return n.dataset.lamp||n.dataset.ghost||n.dataset.washFor||n.dataset.select}
function applyFocus(){
 const on=!!selected,keep=new Set([selected]);
 if(cal?.mode==='test')keep.add(cal.reference);
 // The monitor is furniture: its strip dims like any other lamp, except in the Sync
 // view, where every lamp that syncs from the screen stays bright.
 if(selected==='monitor'&&mode==='sync')lamps.forEach(l=>{if(!l.unbound&&l.enabled!==false&&!lampDark(l)&&syncSummary(l).active)keep.add(l.id)});
 // The strip wraps the monitor, so a chosen strip keeps it.
 if(selected&&selected===wrapOf(lamps)?.id)keep.add('monitor');
 const next=new Map(),changed=[],nodes=$('#stage').querySelectorAll('.lamp,.desk-group,.desk-back,.cabinet-group,.monitor-group,.box-group');
 nodes.forEach(n=>{
  const key=focusKey(n),want=on&&!keep.has(key)?.22:1,was=focusState.has(key)?focusState.get(key):want;
  next.set(key,want);n.style.transition='none';n.style.opacity=was;if(was!==want)changed.push([n,want]);
 });
 focusState=next;
 requestAnimationFrame(()=>{nodes.forEach(n=>n.style.transition='');requestAnimationFrame(()=>changed.forEach(([n,want])=>n.style.opacity=want))});
}
function renderBaseScene(){
 updateStageViewport();labelUnit=stageUnit();
 const g=sceneGeometry();
 // The bloom region is in each lamp's own coordinates, not its bounding box: a floor lamp's
 // glow is a vertical line and a Play's a horizontal one, whose zero-width box would switch the
 // blur off and leave a hard coloured capsule around the lens.
 let out='<defs><linearGradient id="body-metal" x1="0" y1="0" x2="1" y2="0"><stop stop-color="#344257"/><stop offset=".22" stop-color="#73829a"/><stop offset=".48" stop-color="#a6b2c3"/><stop offset=".62" stop-color="#738198"/><stop offset="1" stop-color="#344257"/></linearGradient><filter id="wall-wash" x="-100%" y="-100%" width="300%" height="300%"><feGaussianBlur stdDeviation="35"/></filter><filter id="bloom" filterUnits="userSpaceOnUse" x="-600" y="-600" width="1200" height="1200"><feGaussianBlur stdDeviation="23"/></filter>'
  +'<filter id="floor-glow" x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="16"/></filter>'
  +'<linearGradient id="wall-face" x1="0" y1="0" x2="0" y2="1"><stop stop-color="var(--wall-top)"/><stop offset="1" stop-color="var(--wall)"/></linearGradient>'
  +'<linearGradient id="floor-face" x1="0" y1="0" x2="0" y2="1"><stop stop-color="var(--floor-far)"/><stop offset="1" stop-color="var(--floor-near)"/></linearGradient>'
  +'<linearGradient id="side-left" x1="0" y1="0" x2="1" y2="0"><stop stop-color="var(--wall-side)" stop-opacity="0"/><stop offset="1" stop-color="var(--wall-side)" stop-opacity=".85"/></linearGradient>'
  +'<linearGradient id="side-right" x1="1" y1="0" x2="0" y2="0"><stop stop-color="var(--wall-side)" stop-opacity="0"/><stop offset="1" stop-color="var(--wall-side)" stop-opacity=".85"/></linearGradient>'
  +'<linearGradient id="wood-face" x1="0" y1="0" x2="0" y2="1"><stop stop-color="var(--wood-top)"/><stop offset="1" stop-color="var(--wood-front)"/></linearGradient><linearGradient id="wood-top" x1="0" y1="0" x2="0" y2="1"><stop stop-color="var(--wood-front)"/><stop offset="1" stop-color="var(--wood-top)"/></linearGradient><linearGradient id="glass-face" x1="0" y1="0" x2="1" y2="1"><stop stop-color="var(--glass-top)"/><stop offset=".5" stop-color="var(--glass-bottom)"/><stop offset="1" stop-color="var(--glass-top)"/></linearGradient><filter id="furniture-shadow" x="-100%" y="-200%" width="300%" height="500%"><feGaussianBlur stdDeviation="5"/></filter></defs>';
 // The wall with its light and the lines drawn on it, then the floor and the light on it,
 // the objects far first, the marks under the lights and the labels.
 out+=roomWallSvg()+'<path class="desk-axis" d="M500 120V740"/>';if(selected&&Math.abs(g.ax-500)>1)out+='<path class="axis" d="M'+g.ax+' 170V740"/>';
 // One drawing order for the objects and their X-ray ghosts.
 const items=sceneItems();
 out+=syncVisibilitySvg()+roomFloorSvg()+items.map(item=>item.svg()).join('')+lightMarksSvg()+(mode==='sync'?syncLinksSvg(g):'')+handlesSvg(g);
 $('#stage').innerHTML=out;layerGhosts(items);applyFocus();
}
const RAY_MS=280;
let rayBorn=new Map(),rayGhosts=[];
function rayElements(root){return root?[...root.querySelectorAll('[data-k]:not(.ray-ghost)')]:[]}
function renderScene(){
 const before=new Map(rayElements($('#sync-links')).map(n=>[n.dataset.k,n.outerHTML]));
 renderBaseScene();paintStatus();paintTitle();layerWashes();animateRays(before);paintPanel();paintEmptyRoom();paintCalibration();
}
function animateRays(prev){
 const now=performance.now(),links=$('#sync-links'),cur=new Map(rayElements(links).map(n=>[n.dataset.k,n]));
 const reduce=matchMedia('(prefers-reduced-motion:reduce)').matches;
 cur.forEach((n,k)=>{if(!rayBorn.has(k))rayBorn.set(k,now);const age=now-rayBorn.get(k);if(!reduce&&age<RAY_MS){n.style.animation='ray-in '+RAY_MS+'ms ease both';n.style.animationDelay=(-age)+'ms'}});
 prev.forEach((html,k)=>{if(!cur.has(k)){rayGhosts.push({k,html,dead:now});rayBorn.delete(k)}});
 [...rayBorn.keys()].forEach(k=>{if(!cur.has(k))rayBorn.delete(k)});
 rayGhosts=rayGhosts.filter(g=>now-g.dead<RAY_MS&&!cur.has(g.k));
 if(reduce||!rayGhosts.length)return;
 let host=links;if(!host){host=document.createElementNS('http://www.w3.org/2000/svg','g');host.id='sync-links';host.setAttribute('pointer-events','none');$('#stage').append(host)}
 rayGhosts.forEach(g=>{
  const box=document.createElementNS('http://www.w3.org/2000/svg','g');box.innerHTML=g.html;const el=box.firstElementChild;if(!el)return;
  el.classList.add('ray-ghost');el.style.animation='ray-out '+RAY_MS+'ms ease both';el.style.animationDelay=(-(now-g.dead))+'ms';
  host.append(el);setTimeout(()=>el.remove(),RAY_MS-(now-g.dead)+20);
 });
}
// ------------------------------------------------------------ pan and zoom --
// The owner's view of the room: a zoom from 1 (the whole room) to 4 and the scene point in
// the middle of the stage. The page opens on the desk; once the room's layout is known the
// view is the owner's: edits and layouts saved elsewhere keep it.
const ZOOM_MIN=1,ZOOM_MAX=4,ZOOM_STEP=1.4,ZOOM_MS=200,CLICK_SLOP_PX=4;
let stageView=null,viewKept=false,viewRun=null,viewFrame=0,pan=null,pinch=null;
// The last press on the stage: on empty space or not, and the light under it. A press on a
// light redraws the stage, so the browser may send the double click to the stage itself.
let press={empty:false,lamp:undefined};
const touches=new Map();
// The whole room: the wall to the ceiling, the floor to the room's front across its width and
// both side walls, and every object as drawn (a piece can reach past a side wall, its handles
// with it), with a margin, widened to the stage's shape so that 1x fills the stage. A view never
// leaves it, so every handle can be panned to. It holds still while something is dragged: a
// press takes it before the first move changes any geometry.
function sceneCorners(){
 const pts=[];
 for(const p of [deskPiece(),...(environment.cabinets??[])].filter(Boolean))for(const side of [-1,1])for(const d of [pieceBack(p),pieceFront(p)])for(const h of [0,p.height])pts.push(camera.at(p.x+side*p.width/2,h,d));
 for(const l of activeLamps()){const f=lampFrame(l);pts.push({x:f.left,y:f.top},{x:f.right,y:f.bottom})}
 if(environment.display){
  const g=sceneGeometry();
  pts.push({x:g.cx-g.mw/2,y:g.cy-g.mh/2},{x:g.cx+g.mw/2,y:g.cy+g.mh/2});
 }
 return pts;
}
function roomBox(){
 if(drag?.room)return drag.room;
 const pad=30,front=[camera.at(-X_LIMIT,0,ROOM_DEPTH),camera.at(X_LIMIT,0,ROOM_DEPTH)],top=Math.min(camera.at(0,ROOM_HEIGHT,0).y,camera.at(0,ROOM_HEIGHT,ROOM_DEPTH).y);
 const pts=sceneCorners(),x0=Math.min(front[0].x,...pts.map(p=>p.x))-pad,x1=Math.max(front[1].x,...pts.map(p=>p.x))+pad,y0=Math.min(top,...pts.map(p=>p.y))-pad,y1=Math.max(front[0].y,...pts.map(p=>p.y))+pad;
 const box={x:x0,y:y0,w:x1-x0,h:y1-y0};
 const r=$('#stage').getBoundingClientRect(),ratio=r.width>0&&r.height>0?r.width/r.height:0;
 if(ratio&&box.w/box.h<ratio){const w=box.h*ratio;box.x-=(w-box.w)/2;box.w=w}
 else if(ratio){const h=box.w/ratio;box.y-=(h-box.h)/2;box.h=h}
 if(drag)drag.room=box;
 return box;
}
// The desk view fits every object where it is drawn, from the highest top to the floor in
// front of the deepest object (a light or the front edge of a piece) and the labels below.
function deskBox(){
 const g=sceneGeometry(),lit=activeLamps(),cabinets=environment.cabinets??[],far=x=>Math.abs(x-CAMERA_X);
 const front=p=>(p.depth??0)+(p.deep??0),desk=deskPiece(),pieces=[desk,...cabinets].filter(Boolean);
 const lift=l=>l.form==='floor'?470:l.form==='table'?110:l.form==='lamp'?-placeholderFrame(l).top+20:l.vertical?65:35;
 const top=Math.min(90,environment.display?g.cy-g.mh/2-28:90,...lit.map(l=>{const o=lampOrigin(l);return o.base-lift(l)*o.k}),...cabinets.map(c=>camera.at(c.x,c.height,c.depth??0).y-50));
 // Widen the view symmetrically so a lamp placed far from the desk stays visible.
 const reach=Math.max(500,...lit.map(l=>{const f=lampFrame(l);return far(f.x)+90*f.k}),environment.display?far(g.cx)+g.mw/2+90:0,
  ...pieces.map(p=>Math.max(...[-1,1].map(side=>far(camera.at(p.x+side*p.width/2,0,front(p)).x)))+90));
 const deepest=Math.max(0,...lit.map(l=>l.d||0),...pieces.map(front));
 const bottom=Math.max(830,camera.at(0,0,deepest).y+90);
 return {x:CAMERA_X-reach,y:top,w:2*reach,h:bottom-top};
}
// A zoomed view shows the room box divided by the zoom; it never leaves the room box.
function clampView(v,room=roomBox()){
 const z=clamp(v.z,ZOOM_MIN,ZOOM_MAX),w=room.w/z/2,h=room.h/z/2;
 return {z,cx:clamp(v.cx,room.x+w,room.x+room.w-w),cy:clamp(v.cy,room.y+h,room.y+room.h-h)};
}
function wholeView(room=roomBox()){return {z:1,cx:room.x+room.w/2,cy:room.y+room.h/2}}
function deskView(room=roomBox()){const f=deskBox();return clampView({z:Math.min(room.w/f.w,room.h/f.h),cx:f.x+f.w/2,cy:f.y+f.h/2},room)}
function updateStageViewport(){
 const room=roomBox();stageView=stageView&&(viewKept||drag)?clampView(stageView,room):deskView(room);
 const w=room.w/stageView.z,h=room.h/stageView.z;
 $('#stage').setAttribute('viewBox',[stageView.cx-w/2,stageView.cy-h/2,w,h].map(num).join(' '));
 $('#zoom-in').disabled=stageView.z>=ZOOM_MAX-1e-6;$('#zoom-out').disabled=stageView.z<=ZOOM_MIN+1e-6;
}
// The view the room's layout opened on stays until the owner moves it (another room opens on its desk).
function keepView(){if(stageView)viewKept=true}
function releaseView(){viewKept=false;viewRun=null}
// A new view is drawn at once; labels are drawn again at their type size on the next frame
// (within 0.1 %, so a zoom never leaves them a little off).
function setView(v,now=false){
 viewKept=true;stageView=v;updateStageViewport();
 const relabel=()=>{viewFrame=0;rescaleLabels(.001);placeOpenMenu()};
 if(now)relabel();else if(!viewFrame)viewFrame=requestAnimationFrame(relabel);
}
function zoomAt(p,z){const z2=clamp(z,ZOOM_MIN,ZOOM_MAX),s=stageView.z/z2;setView({z:z2,cx:p.x+(stageView.cx-p.x)*s,cy:p.y+(stageView.cy-p.y)*s})}
// Buttons, keys and the double click move the view in 200 ms (at once with reduced motion).
function animateView(target){
 target=clampView(target);
 if(reduceMotion()){viewRun=null;setView(target,true);return}
 const from={...stageView},start=performance.now(),run={target};viewRun=run;viewKept=true;
 const step=now=>{
  if(viewRun!==run)return;
  const t=Math.min(1,Math.max(0,now-start)/ZOOM_MS),e=1-(1-t)**3,mix=k=>from[k]+(target[k]-from[k])*e;
  setView(t<1?{z:mix('z'),cx:mix('cx'),cy:mix('cy')}:target,true);
  if(t<1)requestAnimationFrame(step);else viewRun=null;
 };
 requestAnimationFrame(step);
}
// A step during an animation goes on from where the animation is heading, so two quick
// presses zoom twice.
const viewGoal=()=>viewRun?.target??stageView;
function zoomStep(f){const v=viewGoal();animateView({...v,z:v.z*f})}
function toggleWholeRoom(){animateView(viewGoal().z>1.05?wholeView():deskView())}
function zoomAction(a){if(!stageView||cal)return;if(a==='in')zoomStep(ZOOM_STEP);else if(a==='out')zoomStep(1/ZOOM_STEP);else toggleWholeRoom()}
function zoomKey(e){
 if(e.ctrlKey||e.metaKey||e.altKey||e.target.matches?.('input,textarea,select'))return false;
 const a=e.key==='+'||e.key==='='?'in':e.key==='-'||e.key==='_'?'out':e.key==='0'?'whole':null;
 if(!a)return false;e.preventDefault();zoomAction(a);return true;
}
// A press on empty space pans once the pointer moves more than 4 px; a shorter move is a click.
function startPan(e,deselects){
 press.empty=true;viewRun=null;pan={id:e.pointerId,x:e.clientX,y:e.clientY,from:{...stageView},unit:stageUnit(),moved:false,deselects};
 stage.setPointerCapture?.(e.pointerId);stage.classList.add('pointer-focus');stage.focus({preventScroll:true});
}
function movePan(e){
 const dx=e.clientX-pan.x,dy=e.clientY-pan.y;
 if(!pan.moved&&Math.hypot(dx,dy)<=CLICK_SLOP_PX)return;
 if(!pan.moved){pan.moved=true;$('#app').classList.add('panning');showHover(null)}
 setView({z:pan.from.z,cx:pan.from.cx-dx*pan.unit,cy:pan.from.cy-dy*pan.unit});
}
function endPan(click){
 const p=pan;pan=null;$('#app').classList.remove('panning');
 if(p.moved)skipClick=true;else if(click&&p.deselects)deselect();
}
function syncScreenAxis(){const g=sceneGeometry(),stage=$('#stage'),ax=stage.querySelector('.axis'),need=!!selected&&Math.abs(g.ax-500)>1,d='M'+g.ax+' 170V740';if(!need){ax?.remove();return}if(ax){ax.setAttribute('d',d);return}const p=document.createElementNS('http://www.w3.org/2000/svg','path');p.setAttribute('class','axis');p.setAttribute('d',d);stage.querySelector('.desk-axis')?.after(p)}
function refreshHandles(washes=true){syncScreenAxis();const old=$('#stage').querySelector('.handles'),box=document.createElementNS('http://www.w3.org/2000/svg','g');box.innerHTML=handlesSvg(sceneGeometry());const fresh=box.firstElementChild;if(old&&fresh)old.replaceWith(fresh);else if(fresh)$('#stage').append(fresh);else old?.remove();if(washes)syncWashes()}
function renderHistory(){$('#undo').disabled=!past.length;$('#redo').disabled=!future.length;persistIfChanged()}
function renderList(){$('#count').textContent=activeLamps().length}
// The strip that wraps the monitor carries the screen position while the room has one;
// the screen keeps it, so removing the strip later leaves the screen where it was. A
// strip that starts to wrap the monitor takes the screen's place and remembers its own,
// which it takes back when another strip wraps the monitor again.
function syncScreen(){
 const w=wrapOf(lamps);
 for(const l of lamps){
  if(l.form==='floor'||l.form==='table'||l.form==='lamp')continue;
  if(l===w&&l.form!=='strip'){l.barAt={x:l.x,h:l.h,d:l.d};l.x=environment.screen.x;l.h=environment.screen.h;l.d=environment.screen.d}
  else if(l!==w&&l.form==='strip'&&l.barAt){l.x=l.barAt.x;l.h=l.barAt.h;l.d=l.barAt.d;delete l.barAt}
  l.form=l===w?'strip':'bar';
 }
 if(w)environment.screen={x:w.x,h:w.h,d:w.d};
}
function render(){showNames();syncScreen();renderScene();renderInspector();renderList();renderHistory()}
function renderInspector(){if(menuOpen&&!lamps.some(l=>l.id===selected)&&!(furnitureId(selected)&&present(selected)))closeObjectMenu()}
function paintTitle(){
 const node=$('#room-name');if(node&&node.textContent!==room)node.textContent=room;
 const mark=$('#room-box');if(mark)mark.hidden=!(roomsInfo&&roomsInfo.sync===currentRoom&&roomsInfo.rooms.length>1);
}
function paintEmptyRoom(){$('#empty-room').hidden=activeLamps().length>0}

// Light from the lights sits behind every object: on the wall in one layer over the wall
// (#wash-layer), on the floor in one layer over the floor (#floor-light), and the glow
// round each lens where the light is drawn (#lens-glow, over the floor light). A light's wall
// light is on the wall behind it, and a light farther from the wall makes a larger, softer
// pool there: the radius grows by 1 + depth/150 and the strength falls by as much.
const washSpread=l=>1+(l.d||0)/150;
function washTransform(l){const o=lampOrigin({...l,d:0}),g=washSpread(l);return 'translate('+o.x+' '+o.y+')'+(g===1?'':' scale('+num(g)+')')}
// The floor pool is a circle in centimetres on the floor at the light's place, fainter for a
// light high above it.
function poolTransform(l){const d=l.d||0,p=camera.at(l.x,0,d),r=camera.floorRadii(1,d);return 'translate('+p.x+' '+p.y+') scale('+num(r.rx)+' '+num(r.ry)+')'}
function poolSvg(l){
 const d=l.d||0,r=(l.form==='floor'?45:l.form==='strip'?55:35)+d*.2,strength=(l.form==='floor'?.38:.22)*(1-clamp(Math.max(0,l.h)/220,0,.7));
 return '<ellipse class="render-pool" rx="'+num(r)+'" ry="'+num(r)+'" opacity="'+num(strength)+'"/>';
}
const washFor=w=>lamps.find(l=>l.id===w.dataset.washFor);
// A lens glow stays on the lens: it has the light's own transform and full strength.
function placeWash(w,l){
 const kind=['lamp-pool','lamp-glow'].find(c=>w.classList.contains(c));
 setAttr(w,'transform',kind==='lamp-pool'?poolTransform(l):kind==='lamp-glow'?lampTransform(l):washTransform(l));
 if(!kind)w.dataset.soft=String(num(1/washSpread(l)));
}
function syncWashes(){
 const stage=$('#stage');
 stage.querySelectorAll('[data-wash-for]').forEach(w=>{
  const lamp=stage.querySelector('[data-lamp="'+w.dataset.washFor+'"]'),l=washFor(w);if(!lamp||!l){w.remove();return}
  placeWash(w,l);paintWash(w,lamp);
 });
 maskWashes();
}
function paintWash(w,lamp){
 const lit=lamp.querySelector('[data-beam]');if(lit)for(const k of ['--beam','--wash-boost'])if(w.style.getPropertyValue(k)!==lit.style.getPropertyValue(k))w.style.setProperty(k,lit.style.getPropertyValue(k));
 const power=lamp.querySelector('[data-sync-power]'),soft=+(w.dataset.soft??1);
 if(power){const v=soft===1?power.getAttribute('opacity'):String(num(+power.getAttribute('opacity')*soft));[...w.children].forEach(g=>{if(g.tagName.toLowerCase()==='g'&&g.getAttribute('opacity')!==v)g.setAttribute('opacity',v)})}
}
function layerWashes(){
 const stage=$('#stage'),NS='http://www.w3.org/2000/svg';
 for(const id of ['#wash-layer','#floor-light','#lens-glow'])stage.querySelector(id)?.remove();
 const layer=document.createElementNS(NS,'g');layer.id='wash-layer';layer.setAttribute('pointer-events','none');
 const floor=document.createElementNS(NS,'g');floor.id='floor-light';floor.setAttribute('pointer-events','none');
 const wall=stage.querySelector('#room-wall')||stage.querySelector(':scope > defs');if(wall)wall.after(layer);else stage.prepend(layer);
 const ground=stage.querySelector('#room-floor');if(ground)ground.after(floor);else layer.after(floor);
 const glows=document.createElementNS(NS,'g');glows.id='lens-glow';glows.setAttribute('pointer-events','none');floor.after(glows);
 stage.querySelectorAll('.lamp[data-lamp]').forEach(n=>{
  const lit=n.querySelector('[data-beam]'),wash=lit?.querySelector(':scope > g[data-sync-power]'),l=lamps.find(l=>l.id===n.dataset.lamp);if(!wash||!l)return;
  // The colours come from paintWash; a copy starts with its light's opacity only.
  const tint=g=>{g.style.opacity=n.style.opacity};
  const w=document.createElementNS(NS,'g');w.setAttribute('class','lamp lamp-wash');w.dataset.washFor=n.dataset.lamp;tint(w);
  wash.removeAttribute('data-sync-power');w.append(wash);
  const lens=lit.querySelector(':scope > g[data-sync-power]'),blooms=lens?[...lens.querySelectorAll('.render-bloom')]:[];
  placeWash(w,l);paintWash(w,n);layer.append(w);
  if(blooms.length){const g=document.createElementNS(NS,'g');g.setAttribute('class','lamp lamp-glow');g.dataset.washFor=n.dataset.lamp;tint(g);
   const glow=document.createElementNS(NS,'g');glow.setAttribute('opacity',lens.getAttribute('opacity'));
   blooms.forEach(b=>{const parent=b.parentNode;if(parent!==lens&&parent.getAttribute('transform')){const t=document.createElementNS(NS,'g');t.setAttribute('transform',parent.getAttribute('transform'));t.append(b);glow.append(t)}else glow.append(b)});
   g.append(glow);placeWash(g,l);paintWash(g,n);glows.append(g)}
  const pool=document.createElementNS(NS,'g');pool.setAttribute('class','lamp lamp-pool');pool.dataset.washFor=n.dataset.lamp;tint(pool);
  pool.innerHTML='<g>'+poolSvg(l)+'</g>';placeWash(pool,l);paintWash(pool,n);floor.append(pool);
 });
 requestAnimationFrame(()=>requestAnimationFrame(()=>stage.querySelectorAll('[data-wash-for]').forEach(w=>{if(focusState.has(w.dataset.washFor))w.style.opacity=focusState.get(w.dataset.washFor)})));
 maskWashes();
}
// In Sync a floor lamp lights the wall only next to its lit zones.
function washMask(w){
 const NS='http://www.w3.org/2000/svg',l=lamps.find(l=>l.id===w.dataset.washFor),id='wash-mask-'+w.dataset.washFor;
 let defs=$('#wash-masks');
 const rows=l&&l.form==='floor'&&mode==='sync'?syncSummary(l).rows:[];
 if(rows.length<2){w.removeAttribute('mask');defs?.querySelector('[id="'+id+'"]')?.remove();return}
 if(!defs){defs=document.createElementNS(NS,'defs');defs.id='wash-masks';$('#wash-layer').prepend(defs)}
 const n=rows.length,stops=rows.map((r,i)=>'<stop offset="'+((i+.5)/n).toFixed(4)+'" stop-color="#fff" stop-opacity="'+clamp(Math.max(0,r.gain)).toFixed(3)+'"/>').join('');
 let mask=defs.querySelector('[id="'+id+'"]');
 if(!mask){mask=document.createElementNS(NS,'mask');mask.id=id;mask.setAttribute('maskUnits','userSpaceOnUse');mask.setAttribute('maskContentUnits','userSpaceOnUse');['x','y','width','height'].forEach((k,i)=>mask.setAttribute(k,[-400,-520,800,1040][i]));defs.append(mask)}
 mask.innerHTML='<linearGradient id="'+id+'-g" gradientUnits="userSpaceOnUse" x1="0" y1="200" x2="0" y2="-220">'+stops+'</linearGradient><rect x="-400" y="-520" width="800" height="1040" fill="url(#'+id+'-g)"/>';
 w.setAttribute('mask','url(#'+id+')');
}
function maskWashes(){document.querySelectorAll('#wash-layer [data-wash-for],#lens-glow [data-wash-for]').forEach(washMask)}

// ------------------------------------------------- live paint (no rebuild) --
function setAttr(node,key,value){if(node&&node.getAttribute(key)!==String(value))node.setAttribute(key,String(value))}
function setVar(node,key,value){if(node&&node.style.getPropertyValue(key)!==value)node.style.setProperty(key,value)}
function statusKey(){
 return JSON.stringify([syncStatus(),lamps.map(l=>[l.id,!!lampBlocker(l)&&blockerText(lampBlocker(l)),lampDark(l)]),globalHealth().level,screenDemo(),syncPreview(),scenePreview()]);
}
// Telemetry changes existing SVG attributes only: no layout rebuild, no save.
function paintLive(){
 const stage=$('#stage');
 for(const l of activeLamps()){
  const colors=liveColors(l),beam=beamColor(colors);
  const level=lampLevel(colors),lamp=stage.querySelector('[data-lamp="'+l.id+'"]');
  // The gradients live on the light only; its X-ray ghost uses them.
  if(lamp){
   const stops=lamp.querySelectorAll('[id="lens-'+l.id+'"] stop');
   const washStopNodes=lamp.querySelectorAll('[id="wash-'+l.id+'"] stop');
   if(washStopNodes.length)washStops(colors,l.zones).forEach((z,i)=>{setAttr(washStopNodes[i],'stop-color',z.color);setAttr(washStopNodes[i],'stop-opacity',z.opacity)});
   if(l.form==='strip')stripStops(colors).forEach((c,i)=>{const z=zoneStop(c,level);setAttr(stops[i],'stop-color',z.color);setAttr(stops[i],'stop-opacity',z.opacity)});
   else if(l.zones>1){const cs=(colors||Array.from({length:l.zones},()=>[0,0,0])).slice().reverse();cs.forEach((c,i)=>{const z=zoneStop(c,level);for(const stop of [stops[2*i],stops[2*i+1]]){setAttr(stop,'stop-color',z.color);setAttr(stop,'stop-opacity',z.opacity)}})}
   else{setAttr(stops[1],'stop-color',beam);setAttr(stops[2],'stop-color',beam)}
  }
  // The light and its X-ray ghost share the beam, power, outline and badge.
  for(const node of stage.querySelectorAll('[data-lamp="'+l.id+'"],[data-ghost="'+l.id+'"]')){
   setAttr(node.querySelector('.xray-outline'),'stroke',beam);
   setVar(node.querySelector('[data-beam]'),'--beam',beam);setVar(node.querySelector('[data-beam]'),'--wash-boost',String(washBoost(colors)));
   node.querySelectorAll('[data-sync-power]').forEach(g=>setAttr(g,'opacity',opacityText(level)));
   const badge=node.querySelector('[data-badge]');
   if(badge){const p=livePower(l),m=lampBadge(l,p),b=m?.b;badge.classList.toggle('off',!!m?.off);badge.classList.toggle('switch-on',!!m?.off&&p.can&&!p.busy);badge.classList.toggle('busy',!!m?.off&&!!p.busy);setAttr(badge,'visibility',b?'visible':'hidden');setVar(badge,'--h-color',b?levelColor[blockerLevel(b)]:'var(--bad)');setAttr(badge,'data-tooltip',badgeTip(p,m))}
  }
 }
 stage.querySelectorAll('[data-wash-for]').forEach(w=>{const lamp=stage.querySelector('[data-lamp="'+w.dataset.washFor+'"]');if(lamp)paintWash(w,lamp)});
 setAttr(stage.querySelector('[data-scene-demo]'),'opacity',scenePreview()?1:0);
 const screen=stage.querySelector('#sync-screen');
 if(screen){const stops=screenStops();screen.querySelectorAll('#screen-colors stop').forEach((s,i)=>setAttr(s,'stop-color',stops[i]));const demo=screenDemo()?1:0;setAttr(screen.querySelector('[data-screen-demo]'),'opacity',demo);setAttr(screen.querySelector('#screen-demo-image'),'opacity',demo);setAttr(screen.querySelector('#screen-image'),'opacity',1-demo)}
 stage.querySelectorAll('#sync-links [data-k]').forEach(n=>{
  const [id,part]=n.dataset.k.split(':'),l=lamps.find(l=>l.id===id);if(!l)return;
  const color=zoneColor(l,+part.slice(1));setAttr(n,part[0]==='r'?'stroke':'fill',color);
 });
 paintSwatches();
 const key=statusKey();
 if(key!==lastStatusKey){
  lastStatusKey=key;paintStatus();
  // Overlays follow the new status; the layout itself is left untouched.
  if(!drag&&!editingLabel){
   refreshHandles(false);
   if(mode==='sync'){const links=$('#sync-links'),markup=syncLinksSvg(sceneGeometry());if(links)links.outerHTML=markup||'<g id="sync-links" pointer-events="none"></g>';else if(markup)stage.insertAdjacentHTML('beforeend',markup)}
   applyFocus();
  }
  paintPanel();
 }
}

// -------------------------------------------------------------- editing --
let editingLabel=false;
function startLabelEdit(node){
 const a=$('#app').getBoundingClientRect(),r=node.getBoundingClientRect(),edit=node.dataset.edit,target=selected;
 const input=document.createElement('input');input.className='dim-input';input.type='number';input.value=node.dataset.value;
 input.setAttribute('aria-label',node.dataset.tooltip);
 input.style.left=(r.left-a.left+r.width/2)+'px';input.style.top=(r.top-a.top+r.height/2)+'px';
 $('#app').append(input);node.style.visibility='hidden';editingLabel=true;
 input.focus();input.select();requestAnimationFrame(()=>{if(document.activeElement!==input&&input.isConnected){input.focus();input.select()}});
 let done=false;
 const finish=apply=>{if(done)return;done=true;editingLabel=false;const v=input.valueAsNumber;input.remove();if(apply&&Number.isFinite(v)&&selected===target)applyLabelEdit(edit,v);else renderScene()};
 input.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();finish(true)}else if(e.key==='Escape'){e.preventDefault();e.stopPropagation();finish(false)}});
 input.addEventListener('blur',()=>finish(true));
}
function applyLabelEdit(edit,v){
 if(edit==='gap'){changeField('h',v+monitorHalfCm()+deskTop());return}
 changeField(edit,v);
}
// The left-right number of a light or a nightstand is a distance from the screen
// axis: an edit keeps the side it is on (right of the axis when it is on it).
function alongAxis(l,value){const s=strip().x;return s+(l.x<s?-1:1)*Math.abs(value)}
function changeField(key,value){
 if(!Number.isFinite(value))return;
 const before=snapshot(),l=movableFixture();
 if(selected==='desk'){
  const previous=environment.height;
  keepRiders(deskPiece,()=>{if(key==='deep')environment.deskDeep=deepFor(deskPiece(),value);else if(key==='depth'){const desk=deskMover();desk.depth=value;clampPiece(desk)}else environment[key]=clamp(onGrid(value),key==='width'?80:50,key==='width'?240:120)});
  // The display on the desk rides on the tabletop.
  if(key==='height'&&environment.display){strip().h+=environment.height-previous;clampFixture(strip())}
 }else if(selected==='monitor'){
  // The left-right number is a distance from the room axis: an edit keeps the side.
  const follow=seatStart();
  if(key==='inches')environment.inches=clamp(Math.round(value),...DISPLAY_INCHES);else strip()[key]=key==='x'?(strip().x<0?-1:1)*Math.abs(value):value;
  clampScreen(strip());seatFollow(follow);
 }else if(l?.kind==='cabinet'){
  keepRiders(()=>cabinetOf(l.id),()=>{if(key==='deep')l.deep=deepFor(l,value);else if(key==='depth'){l.depth=value;clampPiece(l)}else{const [lo,hi]=key==='x'?[-X_LIMIT,X_LIMIT]:CABINET[key];l[key]=clamp(onGrid(key==='x'?alongAxis(l,value):value),lo,hi)}});
 }else if(l&&!followsMonitor(l)){l[key]=key==='x'?alongAxis(l,value):value;clampFixture(l);if(onSurface(l))l.h=surfaceNear(l.x,l.d,l.h)}
 recordChange(before);renderScene();renderHistory();
}
function dragHandle(kind,p){
 if(kind.startsWith('zp-')){const before=snapshot();dragZone(kind,p);if(snapshot()!==before){drag.moved=true;renderScene();renderHistory()}return}
 const s=strip(),c=cabinetOf(selected),before=snapshot();
 // Each handle reads the pointer at the depth of what it moves: a piece's front edge, the screen,
 // a light or the display; a size front to back reads it on the top of its piece.
 const halfWidth=(x,d)=>{const o=camera.at(x,0,d);return Math.abs(p.x-o.x)*2/3.3/o.k},heightAt=d=>{const o=camera.at(0,0,d);return (o.y-p.y)/3.3/o.k},onTop=h=>camera.plane(p.x,p.y,h).d;
 if(kind==='cab-w'&&c)keepRiders(()=>cabinetOf(c.id),()=>c.width=clamp(Math.round(halfWidth(c.x,pieceFront(c))/STEP)*STEP,...CABINET.width));
 else if(kind==='cab-h'&&c)keepRiders(()=>cabinetOf(c.id),()=>c.height=clamp(Math.round(heightAt(pieceFront(c))/STEP)*STEP,...CABINET.height));
 else if(kind==='cab-deep'&&c)keepRiders(()=>cabinetOf(c.id),()=>c.deep=deepFor(c,onTop(c.height)-pieceBack(c)));
 else if(kind==='desk-w')keepRiders(deskPiece,()=>environment.width=clamp(Math.round(halfWidth(environment.deskX??0,pieceFront(deskPiece()))/5)*5,80,240));
 else if(kind==='desk-h'){const prev=environment.height;keepRiders(deskPiece,()=>environment.height=clamp(Math.round(heightAt(pieceFront(deskPiece()))/5)*5,50,120));if(environment.height!==prev&&environment.display){s.h+=environment.height-prev;clampFixture(s)}}
 else if(kind==='desk-deep'&&environment.desk)keepRiders(deskPiece,()=>environment.deskDeep=deepFor(deskPiece(),onTop(environment.height)-(environment.deskDepth??0)));
 else if(kind==='mon-size'){
  // The size is read from the display centre of the press: clearing the tabletop lifts the centre, which must not feed back (the lift is worked out again from that centre at every step).
  const g=drag.size??=Object.assign(sceneGeometry(),{h:s.h}),wcm=Math.max(Math.abs(p.x-g.cx)*2,Math.abs(p.y-g.cy)*2*16/9)/3.3/g.k;environment.inches=clamp(Math.round(wcm/2.54*Math.hypot(16,9)/16),...DISPLAY_INCHES);const follow=seatStart();s.h=g.h;clampScreen(s);seatFollow(follow)}
 else if(kind==='mon-h'&&environment.display){s.h=heightAt(s.d??0)+monitorHalfCm();clampScreen(s)}
 else if(kind==='lamp-h'){const l=lamps.find(l=>l.id===selected&&l.enabled!==false);if(l){l.h=heightAt(l.d??0);clampFixture(l);if(onSurface(l))l.h=surfaceNear(l.x,l.d,l.h)}}

 if(snapshot()===before)return;
 drag.moved=true;renderScene();renderInspector();renderHistory();
}
function rotateSelected(){const l=lamps.find(l=>l.id===selected);if(!l||l.shape!=='bar')return;remember();l.vertical=!l.vertical;clampFixture(l);render()}
function select(id){if(id!==selected)closeObjectMenu();selected=id;render()}
function deselect(){closeObjectMenu();selected=null;render()}
function endDragView(){$('#app').classList.remove('is-dragging')}
function point(e){return new DOMPoint(e.clientX,e.clientY).matrixTransform($('#stage').getScreenCTM().inverse())}

// ---------------------------------------------------- scene and Sync view --
let modeFade=null,sceneSweepId=0;
// A static copy of the room for the Sync-view transition.
function captureScene(){
 const layer=document.createElement('div');
 layer.className='scene-snapshot snapshot-light mode-fade';
 layer.setAttribute('aria-hidden','true');layer.inert=true;
 layer.append($('#app > .scene-background').cloneNode(true));
 const vector=$('#stage').cloneNode(true),prefix='sweep-'+(++sceneSweepId)+'-';
 vector.removeAttribute('id');vector.removeAttribute('role');vector.removeAttribute('aria-label');
 vector.querySelectorAll('[tabindex]').forEach(n=>n.removeAttribute('tabindex'));
 vector.querySelectorAll('[id]').forEach(n=>n.id=prefix+n.id);
 vector.querySelectorAll('*').forEach(n=>{
  for(const attr of [...n.attributes])if(attr.value.includes('url(#'))n.setAttribute(attr.name,attr.value.replace(/url\(#([^)]+)\)/g,(_,id)=>'url(#'+prefix+id+')'));
 });
 vector.querySelectorAll('.render-wash').forEach(n=>n.style.filter='url(#'+prefix+'wall-wash)');
 vector.querySelectorAll('.render-bloom,.contact-shadow').forEach(n=>n.style.filter='url(#'+prefix+'bloom)');
 layer.append(vector);return layer;
}
// The page shows the settings of the Sync state it sees: with Sync while the Sync Box
// syncs (or starts), without Sync otherwise. Only the Sync Box room has Sync settings.
function applyMode(m){
 mode=m;
 $('#app').classList.toggle('sync-mode',m==='sync');
 renderScene();renderInspector();
}
function setMode(m){
 if(m===mode)return;
 if(matchMedia('(prefers-reduced-motion:reduce)').matches)return applyMode(m);
 if(modeFade){modeFade.animation.cancel();modeFade.layer.remove();modeFade=null}
 const layer=captureScene();
 applyMode(m);
 $('#app').append(layer);
 const animation=layer.animate([{opacity:1},{opacity:0}],{duration:600,easing:'ease',fill:'forwards'});
 const fade={layer,animation};modeFade=fade;
 animation.onfinish=()=>{if(modeFade===fade)modeFade=null;layer.remove()};
}
// The Sync state the page follows: the one Start or Stop is switching to, else the box's.
function syncTarget(){return (boxBusy??box.changing??box.syncing)===true}
let viewSettled=false;
const roomPending=()=>!roomsKnown||!!roomsInfo&&!currentRoom;
function followSync(){
 // Until the page knows its room it cannot tell whether that room has Sync: the Sync
 // bar stays hidden and the view unsettled.
 const pending=roomPending();$('#app').classList.toggle('room-pending',pending);
 if(pending)return;
 const want=syncHere()&&syncTarget()?'sync':'placement';
 // The first known box state is the page's starting view, without a fade.
 const fade=viewSettled;if(box.state!=='unknown')viewSettled=true;
 if(want!==mode)fade?setMode(want):applyMode(want);
}

// ------------------------------------------------------ shared controls --
// Every text button, icon button, confirmation and text field is built here and styled
// once ("Shared controls" in style.css), so the same control looks the same everywhere.
// Attribute values are escaped; labels and icons are HTML.
function attrs(a){return Object.entries(a).filter(([,v])=>v!==false&&v!=null).map(([k,v])=>' '+k+(v===true?'':'="'+esc(String(v))+'"')).join('')}
// kind: '' (secondary), 'primary', 'danger' or 'quiet', plus 'sm' in rows and confirmations
// and 'square' for an icon-only button.
function btn(label,a={},kind=''){return '<button type="button" class="btn'+(kind?' '+kind:'')+'"'+attrs(a)+'>'+label+'</button>'}
function iconBtn(icon,label,a={},kind=''){return '<button type="button" class="icon-btn'+(kind?' '+kind:'')+'" aria-label="'+esc(label)+'"'+attrs(a)+'>'+icon+'</button>'}
// A destructive step asks once, in place: the question, then Cancel and the red action.
// A confirm is destructive (danger) unless it only moves something (primary).
function confirmHtml({text,sub='',cancel,ok,okLabel,cls='',a={},label='Confirm',tone='danger'}){
 return '<div class="confirm'+(tone==='primary'?' calm':'')+(cls?' '+cls:'')+'" role="group" aria-label="'+esc(label)+'"'+attrs(a)+'><span class="confirm-text"><b>'+text+'</b>'+(sub?'<small>'+sub+'</small>':'')+'</span>'
  +btn('Cancel',cancel,'sm')+btn(okLabel,ok,'sm '+tone)+'</div>';
}
function field(a,size=''){return '<input type="text" class="field'+(size?' '+size:'')+'"'+attrs(a)+'>'}
function ipField(a){return field({inputmode:'decimal',maxlength:15,autocomplete:'off',spellcheck:'false',...a})}

// ---------------------------------------------------------- lamp card --
function zonesText(n){return n+' '+(n===1?'zone':'zones')}
function lampInfo(l){return lampSub(l.model,l.zones)}
const reduceMotion=()=>matchMedia('(prefers-reduced-motion:reduce)').matches;
let menuHideTimer=null;
function closeObjectMenu(){
 if(!menuOpen)return;if(cal)closeCalibrate(false);menuOpen=false;moveOpen=false;typeOpen=false;
 const menu=$('#object-menu'),c=$('#stage').querySelector('[data-chip-action="more"]');c?.classList.remove('open');c?.setAttribute('aria-expanded','false');
 clearTimeout(menuHideTimer);
 if(reduceMotion()){menu.hidden=true;return}
 // The card fades toward its chip, then hides.
 menu.classList.remove('opening');menu.classList.add('closing');
 menuHideTimer=setTimeout(()=>{if(!menuOpen){menu.hidden=true;menu.classList.remove('closing')}},140);
}
function seg(prefix,options,value,disabled){return '<div class="seg" role="group">'+options.map(([v,t])=>'<button data-menu="'+prefix+v+'" aria-pressed="'+(v===value)+'"'+(disabled?' disabled':'')+'>'+t+'</button>').join('')+'</div>'}
function calSummary(l){return corr(l)+'%'+(goveeLight(l.id)&&calibrated(l.calibration)?' · color':'')}
// A Hue lamp in a running Sync is held on by the stream; its Off would stop Sync.
function powerWhy(p){return p.can?'':p.held?'Sync is running: choose Off under During Sync to keep it dark':p.on===null?'No recent response from the lamp':'Light Studio cannot switch this lamp'}
function powerField(l){
 if(l.unbound)return '';
 const p=livePower(l),why=powerWhy(p);
 return '<div class="card-field'+(p.can?'':' disabled')+'" data-power-field'+(why?' data-tooltip="'+why+'"':'')+'><span>Power</span><button class="card-switch" role="switch" aria-label="Power" aria-checked="'+(p.on===true)+'" data-menu="power"'+(p.can&&!p.busy?'':' disabled')+'><span class="switch"><i></i></span></button></div>';
}
// Live power reaches the open card and the stage marks without a rebuild. The switch
// is updated in place: the live poll runs every few dozen milliseconds, and a
// replaced button would lose a click between its pointerdown and pointerup.
function paintPower(){
 paintLive();
 const l=lamps.find(l=>l.id===selected),f=menuOpen&&l?$('#object-menu')?.querySelector('[data-power-field]'):null;
 const b=f?.querySelector('[data-menu="power"]');if(!b)return;
 const p=livePower(l),why=powerWhy(p);
 f.classList.toggle('disabled',!p.can);
 if(why)setAttr(f,'data-tooltip',why);else f.removeAttribute('data-tooltip');
 setAttr(b,'aria-checked',String(p.on===true));
 b.disabled=!(p.can&&!p.busy);
}
function cardMenu(l){
 const b=lampBlocker(l),editable=nameEditable(l);
 // The card closes from its corner as well as from the lamp's chip.
 return '<div class="card-head">'+iconBtn(closeIcon,'Close',{'data-menu':'close','data-tooltip':'Close · Esc'},'card-close')+'<input class="card-name" value="'+esc(chosenName(l))+'" aria-label="Lamp name"'+(virtualDevice(l.id)?' maxlength="'+nameLimit(l.id)+'"':'')+(editable?'':' readonly')+'>'
  +'<div class="card-sub">'+esc(lampInfo(l))+'</div>'
  +(b&&!isOff(b)?'<div class="card-alert" style="--h-color:'+levelColor[blockerLevel(b)]+'"><i></i><div><b>'+esc(capital(blockerText(b)))+'</b><span>'+esc(blockerHint(b))+'</span></div></div>':'')+'</div>'
  +powerField(l)
  +(syncHere()?'<div class="card-field'+(l.unbound?' disabled':'')+'"><span>During Sync</span>'+seg('role-',[['sync','Sync'],['own','Own light']].concat(isRole(l.id)?[['off','Off']]:[]),syncRole(l),l.unbound)+'</div>':'')
  +'<div class="card-list"><button class="card-row" data-menu="blink"'+(l.unbound?' disabled title="Not connected"':'')+'>'+iconSvg('blink')+'<span>Blink</span></button>'
  +(l.shape==='bar'?'<button class="card-row" data-menu="rotate">'+iconSvg('rotate')+'<span>Rotate 90°</span></button>':'')
  // The six migrated lamps keep their built-in type.
  +'<button class="card-row" data-menu="type"'+(isRole(l.id)?' disabled title="This lamp keeps its type"':'')+'>'+iconSvg('type')+'<span>Type</span><em>'+esc(typeLabel(l.shape))+'</em>'+iconSvg('next')+'</button>'
  +'<button class="card-row" data-menu="calibrate">'+iconSvg('calibrate')+'<span>Calibrate</span><em>'+calSummary(l)+'</em>'+iconSvg('next')+'</button>'
  +(movable(l)?'<button class="card-row" data-menu="move">'+iconSvg('room')+'<span>Move to room</span>'+iconSvg('next')+'</button>':'')+'</div>'
  +'<div class="card-list card-end"><button class="card-row danger" data-menu="remove">'+iconSvg('remove')+'<span>Remove from layout</span></button></div>';
}
// A piece of furniture has a card too: its name, its size and Remove from layout.
const furnitureId=id=>id==='desk'||id==='monitor'||isCabinet(id);
function furnitureCard(id){
 const c=cabinetOf(id),name=c?CABINET.name:FURNITURE[id].name,info=c?c.width+' × '+c.height+' cm':furnitureInfo(id);
 return '<div class="card-head">'+iconBtn(closeIcon,'Close',{'data-menu':'close','data-tooltip':'Close · Esc'},'card-close')+'<input class="card-name" value="'+esc(name)+'" aria-label="Name" readonly>'
  +'<div class="card-sub">'+esc(info)+'</div></div>'
  +'<div class="card-list card-end"><button class="card-row danger" data-menu="remove">'+iconSvg('remove')+'<span>Remove from layout</span></button></div>';
}
// The card sits beside the selected object, never over it, and does not follow the chip width.
function selectionRect(){
 // A piece of furniture keeps its dimension labels clear of the card too.
 const nodes=[$('#stage').querySelector('[data-lamp="'+selected+'"] .outline')||$('#stage').querySelector('[data-lamp="'+selected+'"]'),...$('#stage').querySelectorAll(furnitureId(selected)?'.handle,.handles .tag':'.handle')].filter(Boolean);
 const rs=nodes.map(n=>n.getBoundingClientRect()).filter(r=>r.width||r.height);if(!rs.length)return null;
 return {left:Math.min(...rs.map(r=>r.left)),right:Math.max(...rs.map(r=>r.right)),top:Math.min(...rs.map(r=>r.top)),bottom:Math.max(...rs.map(r=>r.bottom))};
}
// The card opens toward the nearer screen edge, where it covers less of the scene, and
// takes the other side when it does not fit there. While calibrating it leaves the side
// where the reference lamp is.
function placeMenu(menu,anchorRect){
 // A card whose height animates to a new page is placed by its target height.
 const a=$('#app').getBoundingClientRect(),base=selectionRect(),pad=12,gap=12,w=menu.offsetWidth,h=parseFloat(menu.style.height)||menu.offsetHeight;
 menu.style.top=Math.max(pad,Math.min(a.height-h-pad,anchorRect.bottom-a.top+8))+'px';
 const sel=base?{left:Math.min(base.left,anchorRect.left),right:Math.max(base.right,anchorRect.right)}:null;
 if(!sel){menu.style.left=Math.max(pad,Math.min(a.width-w-pad,anchorRect.left+anchorRect.width/2-a.left-w/2))+'px';return}
 const mid=(sel.left+sel.right)/2,right=sel.right-a.left+gap,left=sel.left-a.left-gap-w,fits={left:left>=pad,right:right+w<=a.width-pad};
 let side=mid-a.left<a.width/2?'left':'right';
 const ref=cal?.mode==='test'?$('#stage').querySelector('[data-lamp="'+cal.reference+'"]')?.getBoundingClientRect():null;
 if(ref&&(ref.left+ref.width/2<mid?'left':'right')===side)side=side==='left'?'right':'left';
 if(!fits[side])side=side==='left'?'right':'left';
 menu.style.left=(fits[side]?side==='left'?left:right:Math.max(pad,Math.min(a.width-w-pad,left)))+'px';
 menu.style.transformOrigin=(fits[side]&&side==='left'?'right':'left')+' top';
}
function placeOpenMenu(){
 if(!menuOpen)return;const chip=$('#stage').querySelector('.chip-main')?.closest('.obj-chip');
 if(chip)placeMenu($('#object-menu'),chip.getBoundingClientRect());
}
function openObjectMenu(anchor){
 const l=lamps.find(l=>l.id===selected),piece=!l&&furnitureId(selected);if(!l&&!piece)return;
 if(menuOpen){closeObjectMenu();return}
 menuOpen=true;anchor.classList.add('open');anchor.setAttribute('aria-expanded','true');
 const menu=$('#object-menu');clearTimeout(menuHideTimer);menu.className='object-menu card opening';
 menu.innerHTML='<div class="card-pages"><div class="card-page">'+(l?cardMenu(l):furnitureCard(selected))+'</div><div class="card-page"></div></div>';menu.hidden=false;menu.style.height='';
 menu.style.transition='none';placeMenu(menu,anchor.closest('.obj-chip').getBoundingClientRect());void menu.offsetWidth;menu.style.transition='';
 const name=menu.querySelector('.card-name');
 if(l&&name&&!name.readOnly){name.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();renameLamp(l.id,name.value);name.blur()}else if(e.key==='Escape'){restoreName(l);closeObjectMenu()}});name.addEventListener('change',()=>renameLamp(l.id,name.value))}
}
function refreshCard(){requestAnimationFrame(()=>{closeObjectMenu();const b=$('#stage').querySelector('[data-chip-action="more"]');if(b)openObjectMenu(b)})}
// A drawn lamp's name is a layout edit with undo. An enrolled lamp's name goes to the core
// name store, which Apple Home, the Hue apps and this page share; it is not an undo step.
// Its field has no maxlength, which would cut a pasted name: a name past the limit (in
// characters, as the core counts) is refused. A refusal puts the previous name back in
// the field and says why.
function renameLamp(id,value){
 const l=lamps.find(l=>l.id===id);if(!l||!nameEditable(l))return;
 const v=String(value).trim();
 if(virtualDevice(id)){
  const name=v.slice(0,nameLimit(id));if(!name||name===l.name)return;
  const before=snapshot();l.name=name;recordChange(before);renderScene();renderList();renderHistory();
  placeOpenMenu();return;
 }
 return renameEnrolled(l,v);
}
// The last name chosen for a lamp whose rename has no answer yet; its field shows it.
const namesSending=new Map();
const chosenName=l=>namesSending.get(l.id)??l.name;
const nameField=l=>menuOpen&&selected===l.id?$('#object-menu')?.querySelector('.card-name'):null;
// The field's value attribute is the text that the card or a commit put there. After an
// answer, a field that holds something else has a newer draft and keeps it.
function restoreName(l,why,answered){
 const field=nameField(l);
 if(field&&(!answered||field.value===field.getAttribute('value'))){const name=chosenName(l);field.setAttribute('value',name);field.value=name}
 if(why)tell(why);
}
// One request at a time per lamp: a name chosen meanwhile is sent after the answer, so the
// last choice wins. Enter and the field's change event both ask: the same name is sent once.
// A request without an answer ends after a while, so it does not hold back the next name.
// The server may still be working on it, so the requests are numbered: an older one never
// replaces the name of a newer one.
const RENAME_TIMEOUT_MS=10000,renameClient=Math.floor(Math.random()*2**32).toString(16);
let renameSeq=0;
async function renameEnrolled(l,v){
 const long=[...v].length>nameLimit(l.id);
 if(!v||long||v===chosenName(l)){restoreName(l,long?'Name is too long':'');return}
 const sending=namesSending.has(l.id),field=nameField(l);
 namesSending.set(l.id,v);field?.setAttribute('value',field.value);
 if(sending)return;
 let status,body,name;
 do{
  name=namesSending.get(l.id);status=0;body={};
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),RENAME_TIMEOUT_MS);
  try{const r=await fetch('/api/names',{signal:controller.signal,method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({light:l.id,name,client:renameClient,seq:++renameSeq})});status=r.status;body=await r.json()}catch{}finally{clearTimeout(timer)}
  if(status===200&&!(body&&typeof body.names==='object'&&body.names&&!Array.isArray(body.names)))status=0;
  if(status===200)takeNames(body.names);
 }while(namesSending.get(l.id)!==name);
 namesSending.delete(l.id);
 // An undo or another room may have replaced the lamp meanwhile.
 restoreName(lamps.find(x=>x.id===l.id)??l,status===200?'':status===400?'Name not accepted':'Name not saved',true);
 if(status===200)placeOpenMenu();
}
// Blink asks the adapter to flash the real lamp once; the drawing blinks too, so the owner sees which lamp was asked.
const BLINK_REFUSED={'lamp off':'The lamp is off','writer closed':'The lamp is still turning on','sync active':'The lamp is syncing','busy':'The lamp is already blinking','paused':'Light output is paused','brightness unknown':'The lamp has not reported its brightness yet'};
async function blinkLamp(l){
 for(const node of $('#stage').querySelectorAll('[data-lamp="'+l.id+'"],[data-ghost="'+l.id+'"]')){node.classList.remove('blinking');void node.getBoundingClientRect?.();node.classList.add('blinking');setTimeout(()=>node.classList.remove('blinking'),1000)}
 try{
  const response=await fetch('/api/identify',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({lamp:l.id})});
  const body=await response.json().catch(()=>({}));
  if(response.ok)tell('Blinking '+l.name);
  else tell(response.status===409?BLINK_REFUSED[body.reason]||'The lamp cannot blink now':'Blink failed: the adapter is not responding');
 }catch{tell('Blink failed: the adapter is not responding')}
}
// ------------------------------------------------------------ connecting --
// A lamp placed in a room is connected (the core enrolls it); a removed one is
// disconnected. The server pauses Sync around each change and answers once the adapter
// has taken it; the core then restarts with the new light set, so the lamp shows
// Connecting or Disconnecting until /api/live lists it (or no longer lists it).
const LINK_TIMEOUT_MS=90000;
// The server answers a change within about 150 s, or says it timed out; the page stops
// waiting for an answer a little later.
const LINK_REQUEST_MS=160000,LINK_TIMED_OUT='light change timed out',LINK_QUEUE_FULL='light change queue full';
let linking=new Map(),linkQueue=[],linkSending=false,syncPausedSeen=false,resumeFailedSaid=false;
// Lamps being disconnected: drawn (Disconnecting…) and saved as placed until the core
// lets them go. The server takes an accepted removal's row out of the saved layout, a
// layout write like one from another page; removedHere keeps the lamps this page removed
// that way until a merge has seen the server's layout without them.
const leaving=new Set(),removedHere=new Set();
// Whether a connected live answer has listed the core's lights since the room loaded;
// until then a device row's "not connected" is a guess.
let enrollmentKnown=false;
// A lamp the core may hold: connected, or not yet known not to be.
const mayBeEnrolled=l=>linkable(l.id)&&(!l.unbound||!enrollmentKnown);
// The lamp whose change runs now, if any.
function changingLamp(){
 const id=linking.keys().next().value??linkQueue[0]?.id;if(id===undefined)return null;
 return lamps.find(l=>l.id===id)??linkQueue.find(q=>q.id===id)?.lamp??{id,name:id};
}
const LIGHT_REFUSED={unknown_room:'this room no longer exists',sync_active:'Sync could not be paused',restarting:'the lamps are restarting; try again in a moment',enrolled:'the lamp is already connected',not_enrolled:'the lamp is already disconnected',unavailable:'the lamp does not respond',area_full:'the Hue entertainment area is full',channels_shared:'Hue gives this lamp the same channels as another lamp'};
// A placement the server takes as a room move can be refused by the room rules.
function refusedWords(reason){const room=ROOM_REFUSED[reason];return LIGHT_REFUSED[reason]||(room?room[0].toLowerCase()+room.slice(1):'the adapter refused it')}
const linkState=l=>linking.get(l.id)?.kind||linkQueue.find(q=>q.id===l.id)?.kind||null;
// The words a changing lamp shows: the server pauses Sync before it sends the change.
function changeLabel(l){
 const kind=linkState(l);if(!kind)return '';
 const link=linking.get(l.id);
 if(link&&link.answered===null&&(link.sync||liveSnapshot?.light_changes?.sync_paused===true))return 'Pausing Sync…';
 return kind==='connect'?'Connecting…':'Disconnecting…';
}
// A disconnected migrated lamp is discovered under a device id and named by its row
// (layout_id); the core enrolls that device and gives it its migrated id back.
function enrollId(l){return realDevice(l.id)?l.id:catalogRows().find(d=>d.layout_id===l.id)?.id||null}
// Connects or disconnects a lamp and says how it went. Resolves true once the core
// lists the change (or nothing had to change), false when it was refused, failed or
// the core never showed it. Changes go one after another. ticket.accepted turns true
// when the adapter took the change: a lamp the core then never shows did not finish,
// but it was not refused. ticket.timedOut says the answer never came: the change may
// still finish or be refused. With ticket.quiet a failure is not said; ticket.reason keeps
// its words for the caller. ticket.placed marks a connect the owner made in this room (a
// placement, a return, an undo or redo); the server then takes a refused lamp's row out of
// the saved layout too. A retry at room open is not one.
function linkLamp(l,kind,ticket={}){
 return new Promise(resolve=>{
  if(!linkable(l.id)||linkState(l)){resolve(false);return}
  const name=()=>(lamps.find(x=>x.id===l.id)??l).name,verb=kind==='connect'?'added':'removed';
  const finish=(ok,reason)=>{ticket.reason=reason;if(ok||!ticket.quiet)tell(ok?(kind==='connect'?'Added ':'Removed ')+name():ticket.accepted?(kind==='connect'?'Connecting ':'Disconnecting ')+name()+' did not finish':name()+' could not be '+verb+' · '+reason);resolve(ok)};
  linkQueue.push({id:l.id,kind,lamp:l,resolve,finish,ticket});paintLink();linkNext();
 });
}
// The server queues the changes and keeps one Sync pause for changes close together,
// so the next request goes as soon as the last one is answered.
async function linkNext(){
 if(linkSending||!linkQueue.length)return;
 const q=linkQueue[0],l=lamps.find(x=>x.id===q.id)??(q.kind==='disconnect'?q.lamp:null);
 const drop=()=>{linkQueue.shift();paintLink();linkNext()};
 // A lamp that left the layout meanwhile is not connected.
 if(!l){drop();q.resolve(false);return}
 // A removal is sent while the core's lights are unknown: the lamp may be enrolled.
 if(q.kind==='connect'?!l.unbound:l.unbound&&enrollmentKnown){drop();q.resolve(true);return}
 const id=q.kind==='connect'?enrollId(l):l.id;
 if(!id){drop();q.finish(false,LIGHT_REFUSED.unavailable);return}
 const link={kind:q.kind,sync:liveSnapshot?.mode==='sync',answered:null,finish:q.finish};
 linkSending=true;linking.set(q.id,link);paintLink();
 let status=0,body={},timedOut=false;
 const controller=new AbortController(),timer=setTimeout(()=>{timedOut=true;controller.abort()},LINK_REQUEST_MS);
 try{const r=await fetch(q.kind==='connect'?'/api/lights/enroll':'/api/lights/remove',{signal:controller.signal,method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(q.kind==='connect'?{id,...(roomsInfo?{room:currentRoom}:{}),...(q.ticket.placed?{placed:true}:{})}:{id})});status=r.status;body=await r.json().catch(()=>({}))}catch{}finally{clearTimeout(timer)}
 linkSending=false;
 if(!body||typeof body!=='object')body={};
 // A request that timed out (the server's answer, or no answer at all) was not refused:
 // the core may still finish the change, so it waits for the core like an accepted one.
 if(status===503&&body.error===LINK_TIMED_OUT)timedOut=true;
 // A lamp already in the wanted state waits for the core like an accepted change.
 const done=status===409&&body.reason===(q.kind==='connect'?'enrolled':'not_enrolled');
 if(status===200&&body.accepted===true||done||timedOut){
  // The deadline starts with the answer: the server may take long to pause Sync. It
  // holds even when /api/live stops answering.
  link.answered=performance.now();q.ticket.accepted=true;q.ticket.timedOut=timedOut;linkQueue.shift();setTimeout(settleLinks,LINK_TIMEOUT_MS+50);
  paintLink();settleLinks();linkNext();return;
 }
 linking.delete(q.id);
 // The server already waits for a restarting core up to its deadline, so "restarting" is
 // a refusal like any other; so is a full queue: nothing was sent.
 linkQueue.shift();if(status===409)q.ticket.refused=body.reason||'refused';
 q.finish(false,status===409?refusedWords(body.reason):status===503&&body.error===LINK_QUEUE_FULL?'too many light changes at once; try again in a moment':'the adapter is not responding');
 paintLink();linkNext();
}
// A finished change says so; one the core never confirms gives up after a while.
function settleLinks(){
 let changed=false;
 for(const [id,link] of linking){
  // The server is still working on it.
  if(link.answered===null)continue;
  const done=link.kind==='connect'?enrolled.has(id):!enrolled.has(id);
  if(done){linking.delete(id);changed=true;link.finish(true)}
  else if(performance.now()-link.answered>LINK_TIMEOUT_MS){linking.delete(id);changed=true;link.finish(false)}
 }
 if(changed){paintLink();linkNext()}
}
// A snapshot without a lamp: a row that stays in the layout is excluded, any other row is
// deleted. A snapshot without the lamp is returned as it is.
// With `outOnly`, a snapshot where the lamp is already absent or excluded comes back
// unchanged, so a history walk can stop there.
function removeFromSnapshot(snapshot,id,exclude,outOnly){
 const m=JSON.parse(snapshot),row=m.lamps.find(x=>x.id===id);
 if(!row||(outOnly&&row.enabled===false))return snapshot;
 if(exclude)row.enabled=false;else m.lamps=m.lamps.filter(x=>x.id!==id);
 return JSON.stringify(m);
}
// A lamp that leaves the room again: a row that stays in the layout (a role lamp) is
// excluded, any other row is deleted.
function takeOut(id,exclude){
 // A drag cancelled later goes back to its starting state: the lamp is out there too.
 if(drag)drag.before=removeFromSnapshot(drag.before,id,exclude);
 const row=lamps.find(x=>x.id===id);if(!row)return;
 if(exclude)row.enabled=false;else lamps=lamps.filter(x=>x.id!==id);
 if(selected===id){if(menuOpen)closeObjectMenu();selected=null}
 render();paintPanel();
}
// After undo or redo: lamps the restored step brings into the room are connected, lamps it
// takes out are disconnected. A refused change is taken back without a history step: the
// lamp leaves the room again, or stays in it. A lamp being disconnected stays drawn and
// saved in its room until the answer, as with Remove.
function reconcileAfterRestore(before,after){
 const shown=l=>!!l&&l.enabled!==false,was=new Map(before.map(l=>[l.id,l])),now=new Map(after.map(l=>[l.id,l]));
 // A step remembers the connection of its time: the core's list (or the current row) says.
 for(const l of after)if(linkable(l.id))l.unbound=enrollmentKnown||!was.has(l.id)?!enrolled.has(l.id):was.get(l.id).unbound;
 for(const l of after){
  if(!linkable(l.id)||!shown(l)||shown(was.get(l.id))||!l.unbound)continue;
  // The entry before is kept: a refusal also takes the lamp out of the entries recorded
  // after it (all of them when there was none).
  const ticket={placed:true},kept=was.has(l.id),entry=past.at(-1)??null,generation=roomGeneration;
  linkLamp(l,'connect',ticket).then(ok=>{if(!ok&&!ticket.accepted&&generation===roomGeneration)refuseConnect(entry,l.id,kept)});
 }
 for(const b of before){
  if(!shown(b)||!mayBeEnrolled(b)||shown(now.get(b.id)))continue;
  const ticket={},kept=now.has(b.id),row=lamps.find(x=>x.id===b.id),entry=past.at(-1)??null,generation=roomGeneration;
  if(row){row.enabled=b.enabled;row.unbound=b.unbound}else lamps.push(b);
  leaving.add(b.id);
  linkLamp(b,'disconnect',ticket).then(ok=>{
   leaving.delete(b.id);
   // A change made in a room left since: the server and the next visit settle its row.
   if(generation!==roomGeneration)return;
   // Accepted: the server took the row out of the saved layout; the page takes it out as
   // the restored step has it, from the entries recorded meanwhile too. Otherwise it stays
   // (a merge may have taken it out meanwhile).
   if(ok||ticket.accepted&&!ticket.timedOut){removedHere.add(b.id);leaveHistory(entry,b.id,kept);takeOut(b.id,kept);return}
   const row=lamps.find(x=>x.id===b.id);
   if(row){row.enabled=b.enabled;row.unbound=b.unbound}else lamps.push(b);
   render();paintPanel();
  });
 }
 render();
}
// Rows left in a room without a connection (by an earlier Light Studio) are connected once
// per room entry, when the core's lights are known and discovery offers the lamp; a scan
// that has not found it yet is asked again for a while. A core that does not answer, or
// restarts, leaves the row Not connected until the next entry; a refusal takes it out of
// the room. Opening the page alone connects nothing: another site can open it, and over
// plain HTTP on the LAN the browser does not mark such a navigation. The first use of a
// control or an object in the page starts it; other presses and keys, such as Escape, do not.
const LINK_LATER=['restarting','sync_active'],UNBOUND_ASKS=20,UNBOUND_ASK_MS=5000;
const OWNER_CONTROLS='button,input,select,a[href],[role="button"],[data-select],[data-lamp]';
const PASSIVE_KEYS=['Escape','Tab','Shift','Control','Alt','Meta'];
let unboundRoom=-1,unboundLeft=new Set(),unboundAsks=0,unboundNext=0,unboundAsk=null,ownerActed=false;
function ownerAction(e){
 if(ownerActed||e.type==='keydown'&&PASSIVE_KEYS.includes(e.key)||!e.target?.closest?.(OWNER_CONTROLS))return;
 ownerActed=true;connectUnbound();
}
for(const type of ['pointerdown','keydown'])window.addEventListener(type,ownerAction,true);
async function connectUnbound(){
 if(!ownerActed||!serverReady||!enrollmentKnown)return;
 const generation=roomGeneration,waits=l=>l.enabled!==false&&linkable(l.id)&&!enrolled.has(l.id)&&!linkState(l)&&!leaving.has(l.id);
 // Only the rows found at the entry: a lamp disconnected later in the visit stays so.
 if(unboundRoom!==generation){unboundAsk?.abort();unboundAsk=null;unboundRoom=generation;unboundLeft=new Set(lamps.filter(waits).map(l=>l.id));unboundAsks=0;unboundNext=0}
 if(!unboundLeft.size||unboundAsks>=UNBOUND_ASKS&&!unboundAsk)return;
 // On every poll, also between two requests and during the last one: a lamp another page connected meanwhile is
 // done here, so it is not connected again when that page removes it.
 const want=()=>lamps.filter(l=>unboundLeft.has(l.id)&&waits(l));
 unboundLeft=new Set(want().map(l=>l.id));
 if(unboundAsk||!unboundLeft.size||performance.now()<unboundNext)return;
 const ask=unboundAsk=new AbortController(),timer=setTimeout(()=>ask.abort(),UNBOUND_ASK_MS);
 let fresh=null;unboundAsks++;unboundNext=performance.now()+DISCOVERY_POLL_MS;
 try{const r=await fetch('/api/discovery',{signal:ask.signal,cache:'no-store'});if(r.ok)fresh=await r.json()}catch{}
 finally{clearTimeout(timer);if(unboundAsk===ask)unboundAsk=null}
 // Without a fresh answer the rows wait for the next one: an older one may offer a lamp that left.
 if(!fresh||generation!==roomGeneration)return;
 discovery=fresh;if(takeTypes(fresh.types)&&!drag)render();
 for(const l of want()){
  const migrated=MIGRATED.some(s=>s.id===l.id),d=catalogRows().find(d=>migrated?d.layout_id===l.id:d.id===l.id);
  if(!d||catalogReason(migrated?{...d,selectable:true}:d))continue;
  unboundLeft.delete(l.id);
  // A row that stays is not a failure to say: it is tried again at the next entry.
  l.unbound=true;const ticket={quiet:true};
  linkLamp(l,'connect',ticket).then(ok=>{
   // A retry for a room left since: its row stays for the next visit.
   if(ok||ticket.accepted||!ticket.refused||LINK_LATER.includes(ticket.refused)||generation!==roomGeneration)return;
   tell((lamps.find(x=>x.id===l.id)??l).name+' could not be added · '+ticket.reason);
   // The row leaves the room and the history entries of the room that have it (all were
   // recorded since the room was entered), so Undo or Redo does not connect it again.
   refuseConnect(null,l.id,isRole(l.id));
  });
 }
}
// Sync paused by the server shows on a waiting lamp; a Sync that did not start again
// after the change is said once.
function noticeLightChanges(){
 const c=liveSnapshot?.light_changes;if(!c||typeof c!=='object')return;
 const failed=c.sync_resume_failed===true,paused=c.sync_paused===true;
 if(failed&&!resumeFailedSaid)tell('Sync did not start again · start it in Sync Box');
 resumeFailedSaid=failed;
 if(paused!==syncPausedSeen){syncPausedSeen=paused;paintBox();if([...linking.values()].some(link=>link.answered===null))paintLink()}
}
function paintLink(){paintSetup();if(drag)return;render();paintPanel();if(menuOpen&&!cal)refreshCard()}
function setLamp(l,change,message){remember();change(l);render();if(message)tell(message);refreshCard()}
// Removing a connected lamp disconnects it. With the lamps in Apple Home a Govee lamp leaves
// it; a migrated Hue lamp's HomeKit accessory and Hue app light stay, without a response.
function removeSub(l){return !l||!linkable(l.id)||l.unbound?'':goveeLight(l.id)&&inAppleHome()?'It also leaves Apple Home with its rooms and scenes':realDevice(l.id)?'':'HomeKit will show it as not responding'}
// The plugin may have paired since the last status: ask again and correct the warning.
function rewarnRemove(confirm,l,fallback=''){
 if(!goveeLight(l.id)||l.unbound)return;
 refreshAppleHome().then(()=>{
  const t=confirm()?.querySelector('.confirm-text');if(!t)return;
  const sub=removeSub(l)||fallback;let small=t.querySelector('small');
  if(!sub){small?.remove();return}
  if(!small){small=document.createElement('small');t.append(small)}
  small.textContent=sub;
 });
}
function menuAction(id){
 const menu=$('#object-menu'),l=lamps.find(l=>l.id===selected);
 if(!l&&!furnitureId(selected))return false;
 if(id==='close'){closeObjectMenu();$('#stage').querySelector('[data-chip-action="more"]')?.focus();return true}
 // Lamps and furniture share the removal confirmation; the Sync Box room keeps its display.
 if(id==='remove'){
  const refusal=l?'':furnitureRefusal(selected);if(refusal){tell(refusal);return true}
  const b=menu.querySelector('[data-menu="remove"]');if(b)b.outerHTML=confirmHtml({text:l?'Remove '+esc(l.name)+'?':'Remove the '+(isCabinet(selected)?CABINET.name:FURNITURE[selected].name).toLowerCase()+'?',sub:esc(removeSub(l)),cancel:{'data-menu':'remove-cancel'},ok:{'data-menu':'remove-ok'},okLabel:'Remove'});menu.querySelector('[data-menu="remove-cancel"]')?.focus();
  if(l)rewarnRemove(()=>selected===l.id?menu.querySelector('.confirm'):null,l);
  return true}
 if(id==='remove-cancel'){const c=menu.querySelector('.confirm');if(c)c.outerHTML='<button class="card-row danger" data-menu="remove">'+iconSvg('remove')+'<span>Remove from layout</span></button>';return true}
 if(id==='remove-ok'){closeObjectMenu();removeLampById(selected);return true}
 if(!l)return false;
 if(id.startsWith('role-')){const v=id.slice(5);if(SYNC_ROLES.includes(v)&&(v!=='off'||isRole(l.id))&&v!==syncRole(l)&&!l.unbound)setLamp(l,l=>{l.syncRole=v});return true}
 if(id==='power'){const p=livePower(l);if(p.can&&!p.busy)switchPower(l,p.on!==true);return true}
 if(id==='blink'){if(!l.unbound){const row=menu.querySelector('[data-menu="blink"]');row?.classList.remove('pulsing');void row?.offsetWidth;row?.classList.add('pulsing');setTimeout(()=>row?.classList.remove('pulsing'),1000);blinkLamp(l)}return true}
 if(id==='rotate'){rotateSelected();return true}
 if(id==='calibrate'){openCalibrate(l);return true}
 if(id==='move'){openMovePage(l);return true}
 if(id==='type'){openTypePage(l);return true}
 if(id==='type-back'){closeTypePage();return true}
 if(id.startsWith('type-to-')){setLampType(l,id.slice(8));return true}
 if(id==='move-back'){closeMovePage();return true}
 if(id.startsWith('move-to-')){moveLamp(l,id.slice(8));return true}
 if(!cal)return false;
 if(id==='cal-back'||id==='cal-cancel'){closeCalibrate(false);return true}
 if(id==='cal-save'){closeCalibrate(true);return true}
 if(id==='cal-reset'){cal.correction=100;if(colorShown(cal))cal.values=calibrationOf({});animateCalSliders();calApplyLive();sendCalibration();return true}
 if(id.startsWith('cal-level-')){cal.level=id.slice(10);menu.querySelectorAll('[data-menu^="cal-level-"]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.menu===id));sendCalibration();return true}
 return false;
}

// ---------------------------------------------------------- calibration --
// "Calibrate" slides the lamp card to its second page. With the test ('test'), the lamp
// and a reference show the same test white through an adapter session that Light Studio
// renews every 2 s; the unsaved values apply at once. During Sync ('live') only the
// brightness changes, on the running Sync. A lamp the adapter does not drive ('plain')
// edits its brightness alone.
const CAL_REFUSED={'sync active':'Turn Sync off to calibrate','lamp off':'The lamp is off','reference off':'The reference lamp is off','busy':'Another lamp is being calibrated','writer closed':'The lamp is still turning on','paused':'Light output is paused'};
const CAL_STOPPED={'sync active':'Calibration stopped: Sync started','lamp off':'Calibration stopped: the lamp is off','reference off':'Calibration stopped: the reference lamp is off'};
const CAL_SLIDERS=[['warmth','Warmth','Cooler','Warmer'],['tint','Tint','Greener','Pinker'],['lowLight','Low light','Darker','Brighter']];
let cal=null,calTimer=null,calSending=false,calQueued=false,calLine=Promise.resolve();
const liveLampOff=id=>liveSnapshot?.lamps?.[id]?.on===false;
const calReferences=id=>lamps.filter(l=>connected(l)&&!l.unbound&&l.id!==id&&l.enabled!==false);
const isGoveeRole=l=>goveeLight(l.id);
function defaultReference(l){
 const on=calReferences(l.id).filter(r=>!liveLampOff(r.id)),plays=on.filter(r=>/^play-/.test(r.id));
 return (plays.length?plays:on).sort((a,b)=>Math.abs(a.x-l.x)-Math.abs(b.x-l.x))[0]?.id||null;
}
// A lamp alone in its room has nothing to compare with: its brightness is set without a test light.
const aloneInRoom=l=>!calReferences(l.id).length;
function calMode(l){return !connected(l)||l.unbound?'plain':liveState()==='active'?'live':aloneInRoom(l)?'plain':'test'}
const calBody=c=>({lamp:c.lamp,reference:c.reference,level:c.level,view:c.view,correction:c.correction,...(goveeLight(c.lamp)?{calibration:{...c.values}}:{})});
const colorShown=c=>c.mode==='test'&&goveeLight(c.lamp);
const calChanged=c=>colorShown(c)&&calibrated(c.values)||c.correction!==100;
async function calPost(path,body){
 try{const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),keepalive:path.endsWith('/end')});return {status:r.status,body:await r.json().catch(()=>({}))}}
 catch{return {status:0,body:{}}}
}
// Session requests go out one after another: an end never overtakes an update that
// would otherwise start the session again after it ended.
function calSend(path,body){const sent=calLine.then(()=>calPost(path,body));calLine=sent.catch(()=>{});return sent}
async function openCalibrate(l){
 if(cal)return;
 const v=view(),next={lamp:l.id,mode:calMode(l),view:v,level:'bright',reference:null,correction:corr(l,v),start:corr(l,v),values:calibrationOf(l.calibration),before:snapshot()};
 if(next.mode==='test'){
  next.reference=defaultReference(l);if(!next.reference){tell('No reference lamp is on');return}
  const r=await calSend('/api/calibration',calBody(next));
  if(r.status!==200){tell(r.status===409?CAL_REFUSED[r.body.reason]||'Calibration is not possible now':'Calibration failed: the adapter is not responding');return}
  if(cal||!menuOpen||selected!==l.id){if(!cal)calSend('/api/calibration/end',{});return}
 }
 cal=next;
 if(cal.mode==='test')renewCalibration();
 const menu=$('#object-menu'),pages=menu.querySelector('.card-pages');if(!pages)return;
 const [main,page]=pages.children;page.innerHTML=calPageHtml(l);
 menu.style.height=main.offsetHeight+'px';
 requestAnimationFrame(()=>{pages.classList.add('at-cal');menu.style.height=page.offsetHeight+'px';placeOpenMenu();page.querySelector('[data-menu="cal-back"]')?.focus?.({preventScroll:true})});
 render();
}
function closeCalibrate(save,message){
 if(!cal)return;
 const c=cal,l=lamps.find(x=>x.id===c.lamp);
 clearTimeout(calTimer);calTimer=null;calQueued=false;cal=null;
 if(c.mode==='test')calSend('/api/calibration/end',{});
 if(l){
  if(save){if(corr(l,c.view)!==c.correction)setCorr(l,c.correction,c.view);if(colorShown(c))l.calibration={...c.values}}
  else if(c.mode==='live'&&corr(l,c.view)!==c.start)setCorr(l,c.start,c.view);
  recordChange(c.before);
 }
 const menu=$('#object-menu'),pages=menu.querySelector('.card-pages');
 if(menuOpen&&pages&&l){
  const [main,page]=pages.children,sum=main.querySelector('[data-menu="calibrate"] em');if(sum){if(save&&sum.textContent!==calSummary(l)){sum.classList.remove('flash');void sum.offsetWidth;sum.classList.add('flash')}sum.textContent=calSummary(l)}pages.classList.remove('at-cal');menu.style.height=main.offsetHeight+'px';placeOpenMenu();
  setTimeout(()=>{if(!cal){page.innerHTML='';menu.style.height=''}},300);
 }
 render();
 if(message)tell(message);else if(save)tell('Calibration saved');
}
function renewCalibration(){clearTimeout(calTimer);calTimer=setTimeout(()=>{if(cal?.mode!=='test')return;sendCalibration();renewCalibration()},2000)}
async function sendCalibration(){
 if(cal?.mode!=='test')return;if(calSending){calQueued=true;return}
 calSending=true;const sent=cal,r=await calSend('/api/calibration',calBody(cal));calSending=false;
 if(cal!==sent)return;
 if(r.status===409){closeCalibrate(false,CAL_STOPPED[r.body.reason]||'Calibration stopped');return}
 if(r.status!==200){closeCalibrate(false,'Calibration stopped: the adapter is not responding');return}
 if(calQueued){calQueued=false;sendCalibration()}
}
// During Sync the brightness shows on the running Sync: each change is saved at once.
function calApplyLive(){
 if(cal?.mode!=='live')return;const l=lamps.find(x=>x.id===cal.lamp);if(!l)return;
 setCorr(l,cal.correction,cal.view);renderScene();persistIfChanged();
}
function calSlider(key,label,min,max,value,text,sub,ends){
 return '<label class="card-slider"><span class="card-slider-top"><span>'+label+(sub?' <i>'+sub+'</i>':'')+'</span><output>'+text+'</output></span>'
  +'<input type="range" min="'+min+'" max="'+max+'" step="1" value="'+value+'" data-cal="'+key+'" aria-label="'+label+'" style="--p:'+((value-min)/(max-min)*100)+'%">'
  +(ends?'<span class="card-ends"><span>'+ends[0]+'</span><span>'+ends[1]+'</span></span>':'')+'</label>';
}
const calText=(k,v)=>k==='correction'?v+'%':k==='lowLight'?String(v):(v>0?'+':v<0?'−':'')+Math.abs(v);
function calPageHtml(l){
 const c=cal;let html='<div class="card-back">'+iconBtn(iconSvg('back'),'Back',{'data-menu':'cal-back'})+'<div><b>Calibrate</b><div class="card-sub">'+esc(l.name)+'</div></div></div>';
 if(c.mode==='test'){
  const refs=calReferences(l.id).map(r=>'<option value="'+r.id+'"'+(r.id===c.reference?' selected':'')+(liveLampOff(r.id)?' disabled':'')+'>'+esc(r.name)+(liveLampOff(r.id)?' (off)':'')+'</option>').join('');
  html+='<label class="card-field"><span>Compare with</span><span class="card-select"><select class="cal-ref" aria-label="Compare with">'+refs+'</select>'+iconSvg('down')+'</span></label>'
   +'<div class="card-field"><span>Test light</span>'+seg('cal-level-',[['bright','Bright'],['dim','Dim']],c.level)+'</div>';
 }
 html+='<div class="card-sliders">'+calSlider('correction','Brightness',0,100,c.correction,calText('correction',c.correction),c.view==='sync'?'with Sync':'without Sync');
 if(c.mode==='plain'&&connected(l)&&!l.unbound&&aloneInRoom(l))html+='<p class="note card-note">No other lamp in this room to compare with</p>';
 if(isGoveeRole(l))html+=c.mode==='test'?CAL_SLIDERS.map(([k,label,lo,hi])=>calSlider(k,label,CALIBRATION[k][0],CALIBRATION[k][1],c.values[k],calText(k,c.values[k]),'',[lo,hi])).join(''):c.mode==='live'?'<p class="note card-note">Turn Sync off to calibrate color</p>':'';
 return html+'</div><div class="card-foot">'+btn(iconSvg('reset')+'Reset',{'data-menu':'cal-reset',disabled:!calChanged(c)},'quiet')+'<span class="card-gap"></span>'+btn('Cancel',{'data-menu':'cal-cancel'})+btn('Save',{'data-menu':'cal-save'},'primary')+'</div>';
}
function setSliderView(input,k,v){
 const [lo,hi]=k==='correction'?[0,100]:CALIBRATION[k];
 input.value=String(v);input.style.setProperty('--p',((v-lo)/(hi-lo)*100)+'%');
 const out=input.closest('.card-slider')?.querySelector('output');if(out)out.textContent=calText(k,v);
}
// Reset glides each slider to its new value instead of jumping.
function animateCalSliders(){
 const inputs=[...cardMenuNode.querySelectorAll('[data-cal]')],target=k=>k==='correction'?cal.correction:cal.values[k];
 const from=inputs.map(i=>+i.value),start=performance.now(),ms=reduceMotion()?0:260;
 const reset=cardMenuNode.querySelector('[data-menu="cal-reset"]');if(reset)reset.disabled=!calChanged(cal);
 const step=now=>{
  const t=ms?Math.min(1,Math.max(0,(now-start)/ms)):1,e=1-Math.pow(1-t,3);
  inputs.forEach((input,i)=>{const k=input.dataset.cal;setSliderView(input,k,t<1?Math.round(from[i]+(target(k)-from[i])*e):target(k))});
  if(t<1)requestAnimationFrame(step);
 };
 requestAnimationFrame(step);
}
// The scene shows only the lamp and its reference, both lit with the test white.
function paintCalibration(){
 const app=$('#app'),stage=$('#stage'),test=cal?.mode==='test';
 app.classList.toggle('calibrating',test);
 stage.querySelector('#cal-ref-tag')?.remove();
 const keep=id=>test&&(id===cal.lamp||id===cal.reference);
 stage.querySelectorAll('.lamp[data-lamp]').forEach(n=>n.classList.toggle('cal-keep',keep(n.dataset.lamp)));
 stage.querySelectorAll('[data-ghost]').forEach(n=>n.classList.toggle('cal-keep',keep(n.dataset.ghost)));
 stage.querySelectorAll('[data-wash-for]').forEach(n=>n.classList.toggle('cal-keep',keep(n.dataset.washFor)));
 const r=test&&lamps.find(x=>x.id===cal.reference);
 if(r){const f=lampFrame(r),g=document.createElementNS('http://www.w3.org/2000/svg','g');g.id='cal-ref-tag';g.setAttribute('pointer-events','none');g.innerHTML=tagSvg(f.x,f.top-12,'Compared with','',0);stage.append(g)}
 if(menuOpen)requestAnimationFrame(placeOpenMenu);
}
const cardMenuNode=$('#object-menu');
cardMenuNode.addEventListener('input',e=>{
 const s=e.target.closest('[data-cal]');if(!s||!cal)return;
 const k=s.dataset.cal,v=Math.round(+s.value);
 if(k==='correction')cal.correction=v;else cal.values[k]=v;
 setSliderView(s,k,v);
 const reset=cardMenuNode.querySelector('[data-menu="cal-reset"]');if(reset)reset.disabled=!calChanged(cal);
 if(cal.mode==='test')sendCalibration();else calApplyLive();
});
cardMenuNode.addEventListener('change',e=>{if(!cal||!e.target.matches('.cal-ref'))return;cal.reference=e.target.value;render();sendCalibration()});
window.addEventListener('keydown',e=>{if(e.key==='Escape'&&cal){e.preventDefault();e.stopImmediatePropagation();closeCalibrate(false)}},true);
window.addEventListener('pagehide',()=>{if(cal?.mode==='test')calPost('/api/calibration/end',{})});
// A resized scene moves the object; the card follows it.
window.addEventListener('resize',placeOpenMenu);
// A new window size changes the scene scale: labels are drawn again at their type size.
function rescaleLabels(tolerance=.01){if(!drag&&Math.abs(stageUnit()/labelUnit-1)>tolerance)renderScene()}
if(typeof ResizeObserver==='function')new ResizeObserver(()=>{updateStageViewport();rescaleLabels();placeOpenMenu()}).observe($('#stage'));
// A double click on a lamp opens its card; on empty space it shows the whole room or the desk.
$('#stage').addEventListener('dblclick',e=>{
 if(press.empty&&!e.target.closest('[data-lamp],[data-ghost],[data-select],[data-handle],[data-edit],.obj-chip')){if(!pendingDevice)zoomAction('whole');return}
 openLampCard(pressedLamp(e)||press.lamp);
});
function openLampCard(id){
 if(!id||cal||menuOpen)return;
 requestAnimationFrame(()=>{const chip=$('#stage').querySelector('[data-chip-action="more"]');if(chip&&selected===id&&!menuOpen)openObjectMenu(chip)});
}

// ---------------------------------------------------------- lamp panel --
let panelKind=null,confirmRemove=null,pendingDevice=null,typeAsk=null;
let discovery=null,discoveryTimer=null,discoverySession=0,discoveryLoading=null;
function catalogRows(){return discovery&&discovery.connected===true&&Array.isArray(discovery.devices)?discovery.devices.filter(d=>d&&realDevice(d.id)):[]}
// Discovered lamps that are not in the layout. A migrated lamp is found under its
// registry id (layout_id) and placed with that id; a removed row returns through Found too.
function catalogEntries(){
 return catalogRows().map(d=>{const m=MIGRATED.find(s=>s.id===d.layout_id);return m?{...d,id:m.id,shape:m.shape,zones:m.zones,selectable:true}:d})
  .filter(d=>(!d.layout_id||MIGRATED.some(s=>s.id===d.id))&&!lamps.some(l=>l.id===d.id)&&!elsewhere(d.id))}
// Why a found lamp cannot be added. A lamp without a known type can: the owner chooses it.
// The core lists no plugs; a row that is not a light is not listed here either.
const BLOCKED={white_only:'White only',ambiguous:'Address is ambiguous'};
function catalogReason(d){
 if(d.supported!==true||!Number.isInteger(d.zones))return 'Unsupported';
 if(Object.hasOwn(BLOCKED,d.blocked??''))return BLOCKED[d.blocked];
 if(d.ambiguous!==false)return BLOCKED.ambiguous;
 if(d.online!==true)return 'Offline';
 if(d.selectable!==true)return 'Unavailable';
 return '';
}
// The model and zones under a lamp's name; a light without a model shows its zones alone.
function lampSub(model,zones){return [model?String(model):'',Number.isInteger(zones)?zonesText(zones):''].filter(Boolean).join(' · ')}
function removedLamps(){return lamps.filter(l=>l.enabled===false)}
function lampSwatch(l){
 const colors=liveColors(l);
 if(!colors)return '<span class="lp-swatch off" data-swatch="'+l.id+'"></span>';
 return '<span class="lp-swatch" data-swatch="'+l.id+'" style="--sw:'+swatchFill(l,colors)+'"></span>';
}
function swatchFill(l,colors){
 if(mode==='sync'&&colors.length>1){const cs=colors.slice().reverse(),n=cs.length;return 'linear-gradient('+cs.map((c,i)=>rgbHex(c)+' '+(i/n*100)+'% '+((i+1)/n*100)+'%').join(',')+')'}
 return beamColor(colors);
}
function paintSwatches(){
 const panel=$('#lamp-panel');if(!panel||panel.hidden)return;
 panel.querySelectorAll('[data-swatch]').forEach(node=>{
  const l=lamps.find(l=>l.id===node.dataset.swatch);if(!l)return;const colors=liveColors(l);
  node.classList.toggle('off',!colors);if(colors)setVar(node,'--sw',swatchFill(l,colors));
 });
}
function lampRowStatus(l){
 const link=changeLabel(l);if(link)return '<span class="lp-status">'+link+'</span>';
 if(l.unbound)return '<span class="lp-status">Not connected</span>';
 const b=lampBlocker(l);if(b&&!isOff(b))return '<span class="lp-status warn" style="--h-color:'+levelColor[blockerLevel(b)]+'">'+esc(capital(blockerText(b)))+'</span>';
 if(mode==='sync'&&syncRole(l)==='own')return '<span class="lp-status">Own light</span>';
 if(mode==='sync'&&syncRole(l)==='off')return '<span class="lp-status">Off during Sync</span>';
 if(mode==='sync'&&!syncSummary(l).active)return '<span class="lp-status">Outside Sync</span>';
 return '';
}
function roomRows(){
 // The Lamps panel lists lamps only: the desk, the monitor and the Sync Box are picked on the scene.
 if(!activeLamps().length)return '<div class="lp-empty">No lamps yet. Place one from Found</div>';
 return activeLamps().map(l=>confirmRemove===l.id
  ?confirmHtml({text:'Remove '+esc(l.name)+'?',sub:esc(removeSub(l))||'⌘Z brings it back',cancel:{'data-remove-cancel':true},ok:{'data-remove-ok':l.id},okLabel:'Remove',cls:'lp-row lamp-row',label:'Confirm removal'})
  :'<div class="lp-row lamp-row'+(selected===l.id?' active':'')+'" role="button" tabindex="0" data-list-lamp="'+l.id+'">'+lampSwatch(l)+'<span><span class="lp-name">'+esc(l.name)+'</span><span class="lp-sub">'+esc(lampInfo(l))+'</span></span>'+(lampRowStatus(l)||'<span></span>')+iconBtn(trashIcon,'Remove '+l.name,{'data-remove':l.id,'data-tooltip':'Remove from layout'},'danger lp-remove')+'</div>').join('')
;
}
// The desk and the display: each listed with its size, removed with the same inline
// confirmation as a lamp, and added back from the row of buttons below.
const FURNITURE={desk:{name:'Desk',glyph:'<svg viewBox="0 0 22 22" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M2 8h18M4.5 8v10M17.5 8v10"/></svg>'},
 monitor:{name:'Display',glyph:'<svg viewBox="0 0 22 22" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="2.5" y="4" width="17" height="11" rx="1.5"/><path d="M8 19h6M11 15v4"/></svg>'}};
const furnitureHere=kind=>kind==='desk'?!!environment.desk:!!environment.display;
const pieceCount=()=>(environment.desk?1:0)+(environment.cabinets??[]).length;
const CABINET_GLYPH='<svg viewBox="0 0 22 22" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="4" y="5" width="14" height="13" rx="1"/><path d="M4 10h14M9.5 7.5h3M6 18v2M16 18v2"/></svg>';
function furnitureInfo(kind){return kind==='desk'?environment.width+' × '+environment.height+' cm':environment.inches+'″'}
function furnitureRows(){
 const row=(id,name,glyph,info)=>confirmRemove===id
  ?confirmHtml({text:'Remove the '+name.toLowerCase()+'?',sub:'⌘Z brings it back',cancel:{'data-remove-cancel':true},ok:{'data-remove-ok':id},okLabel:'Remove',cls:'lp-row lamp-row',label:'Confirm removal'})
  :'<div class="lp-row lamp-row'+(selected===id?' active':'')+'" role="button" tabindex="0" data-list-lamp="'+id+'"><span class="lp-glyph">'+glyph+'</span><span><span class="lp-name">'+name+'</span><span class="lp-sub">'+esc(info)+'</span></span><span></span>'+iconBtn(trashIcon,'Remove the '+name.toLowerCase(),{'data-remove':id,'data-tooltip':'Remove from the room'},'danger lp-remove')+'</div>';
 const piece=kind=>row(kind,FURNITURE[kind].name,FURNITURE[kind].glyph,furnitureInfo(kind));
 const rows=(furnitureHere('desk')?piece('desk'):'')+(environment.cabinets??[]).map(c=>row(c.id,CABINET.name,CABINET_GLYPH,c.width+' × '+c.height+' cm')).join('')+(furnitureHere('monitor')?piece('monitor'):'');
 // Three tiles add a desk, a nightstand or a display; a tile is dimmed when the room
 // already has its one desk or display, or holds twelve pieces.
 const addable=kind=>kind==='monitor'?!furnitureHere(kind):pieceCount()<MAX_PIECES&&(kind==='cabinet'||!furnitureHere(kind));
 const tiles=['desk','cabinet','monitor'].map(kind=>{const name=kind==='cabinet'?CABINET.name:FURNITURE[kind].name,glyph=kind==='cabinet'?CABINET_GLYPH:FURNITURE[kind].glyph,on=addable(kind);
  return '<button type="button" class="lp-tile"'+(on?' data-furniture-add="'+kind+'"':' disabled')+' aria-label="Add a '+name.toLowerCase()+'">'+glyph+'<span>+ '+name+'</span></button>'}).join('');
 return rows+'<div class="lp-tiles">'+tiles+'</div>';
}
// The Sync Box samples the display, so its room keeps one.
function furnitureRefusal(kind){return kind==='monitor'&&syncHere()?'The Sync Box needs a display in its room':''}
function removeFurniture(kind){
 const refusal=furnitureRefusal(kind);if(refusal){tell(refusal);return}
 if(!furnitureHere(kind))return;
 remember();
 if(kind==='desk'){
  keepRiders(deskPiece,()=>environment.desk=false);
  // A display left without its desk hangs on the wall (depth 0), like the server's migration,
  // and the strip that wraps it follows it, the seat too.
  const follow=seatStart();
  if(environment.display)for(const s of new Set([strip(),environment.screen,wrapOf(lamps)]))if(s)s.d=0;
  seatFollow(follow);
 }else environment.display=false;
 if(selected&&!present(selected))selected=null;
 render();tell(FURNITURE[kind].name+' removed · ⌘Z to restore');
}
// A new nightstand stands on the first free stretch of floor: right of the desk, else at
// the room axis, moving right and then left past the other pieces.
function freeCabinetX(w){
 const spans=[...(environment.desk?[[environment.deskX??0,environment.width]]:[]),...(environment.cabinets??[]).map(c=>[c.x,c.width])];
 const free=x=>Math.abs(x)<=X_LIMIT&&spans.every(([c,cw])=>Math.abs(x-c)>=(w+cw)/2+5);
 const start=environment.desk?Math.ceil(((environment.deskX??0)+environment.width/2+w/2+5)/STEP)*STEP:0;
 for(let d=0;d<=Math.abs(start)+X_LIMIT;d+=STEP){if(free(start+d))return start+d;if(free(start-d))return start-d}
 return null;
}
function newPieceId(){
 const taken=new Set([environment.support,...(environment.cabinets??[]).map(c=>c.id)]);
 for(;;){const id='piece-'+Math.floor(Math.random()*2**32).toString(16).padStart(8,'0');if(!taken.has(id))return id}
}
function addCabinet(){
 if(pieceCount()>=MAX_PIECES)return;
 const x=freeCabinetX(45);if(x===null){tell('No free floor for a nightstand');return}
 remember();
 const c={id:newPieceId(),kind:'cabinet',x,width:45,height:55,depth:0,deep:PIECE_DEEP.cabinet.fallback};
 environment.cabinets=[...(environment.cabinets??[]),c];
 selected=c.id;render();tell(CABINET.name+' added');
}
function removeCabinet(id){
 if(!isCabinet(id))return;
 remember();keepRiders(()=>cabinetOf(id),()=>environment.cabinets=environment.cabinets.filter(c=>c.id!==id));
 if(selected===id)selected=null;
 render();tell(CABINET.name+' removed · ⌘Z to restore');
}
// An added desk stands at the room axis, and a display that would miss its top moves onto
// it; an added display stands in the middle of the desk, or hangs at 110 cm on the axis.
// A display on a new desk rises above its top and stands 15 cm in front of its back edge.
function addFurniture(kind){
 if(kind==='cabinet'){addCabinet();return}
 if(furnitureHere(kind)||kind==='desk'&&pieceCount()>=MAX_PIECES)return;
 remember();
 const clearance=()=>Math.ceil((monitorHalfCm()+5)/STEP)*STEP;
 if(kind==='desk'){
  environment.desk=true;environment.deskX=0;environment.deskDepth=0;environment.deskDeep=PIECE_DEEP.desk.fallback;
  const follow=seatStart();
  if(environment.display){const s=strip(),edge=Math.floor((environment.width/2-10)/STEP)*STEP;s.x=clamp(s.x,-edge,edge);s.h=Math.max(s.h,environment.height+clearance());s.d=clampToPiece(environment.deskDepth+DEPTH_DEFAULTS.screenOnPiece,deskPiece());seatFollow(follow)}
 }else{
  environment.display=true;
  // A display on the desk stands 15 cm in front of its back edge; a hanging one is on the wall.
  environment.screen={x:environment.desk?environment.deskX??0:0,h:environment.desk?environment.height+clearance():110,d:environment.desk?clampToPiece(deskPiece().depth+DEPTH_DEFAULTS.screenOnPiece,deskPiece()):0};
  environment.seat=defaultSeat(environment.screen.x);
 }
 selected=kind;render();tell(FURNITURE[kind].name+' added');
}
function foundRows(){
 const back=removedLamps().map(l=>'<div class="lp-row found"><span class="lp-glyph">'+glyphOf(l.shape)+'</span><span><span class="lp-name">'+esc(l.name)+'</span><span class="lp-sub">'+esc(lampInfo(l))+'</span></span>'+btn(plusIcon,{'data-restore':l.id,'aria-label':'Return '+l.name,'data-tooltip':'Return to its place'},'sm square')+'</div>').join('');
 // Devices Light Studio cannot place as a lamp (plugs, other kinds) are not listed.
 const items=catalogEntries().map(e=>({e,reason:catalogReason(e)})).filter(i=>i.reason!=='Unsupported');
 if(!items.length&&!back){
  // Found shows only when it has something: lamps to place or return, or a search that fails.
  if(!discovery)return '';
  if(discovery.connected!==true)return '<div class="lp-empty">Lamp search is unavailable</div>';
  return '';
 }
 // Lamps that can be placed come first, then the others by how close they are to usable.
 const rank=i=>['','Offline','Unavailable',BLOCKED.white_only,BLOCKED.ambiguous].indexOf(i.reason);
 return back+items.sort((a,b)=>rank(a)-rank(b)).map(({e,reason})=>{return '<div class="lp-row found'+(reason?' unavailable':'')+'"'+(reason?' aria-disabled="true"':'')+'><span class="lp-glyph">'+glyphOf(e.shape)+'</span><span><span class="lp-name">'+esc(e.name)+'</span><span class="lp-sub">'+esc(lampSub(e.model,e.zones))+'</span></span>'+(reason?'<span class="lp-status">'+reason+'</span>':btn(plusIcon,{'data-place':e.id,'aria-label':'Place '+e.name,'data-tooltip':'Place in the room'},'sm square'))+'</div>'}).join('');
}
// The physical Hue bridge: Light Studio pairs it after its link button is pressed.
// The keys stay in the core's private state; the page only sees name and address.
let setup=null,setupShown=null;
let hueBridge={state:'unknown'},hueFlow=false,hueFound=null,hueTyped=false,hueAsk='',hueAddress='',hueError='',hueTimer=null,hueBusy=false;
const hueGlyph='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.3"><rect x="3.5" y="3.5" width="13" height="13" rx="3.5"/><circle cx="10" cy="10" r="2.6"/></svg>';
const HUE_RESULTS={timeout:'The button was not pressed in time.',failed:'The bridge did not accept the connection.'};
async function hueCall(path,body){
 try{const r=await fetch(path,body===undefined?{cache:'no-store'}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});return {status:r.status,body:await r.json().catch(()=>({}))}}
 catch{return {status:0,body:{}}}
}
async function refreshHueBridge(){
 const r=await hueCall('/api/hue-bridge'),was=hueBridge.state;
 if(r.status===200&&typeof r.body.state==='string')hueBridge=r.body;
 if(was==='pairing'&&hueBridge.state!=='pairing'){hueError=HUE_RESULTS[hueBridge.result]||'';if(hueBridge.state==='paired'){hueFlow=false;hueAsk=''}}
 clearTimeout(hueTimer);hueTimer=hueBridge.state==='pairing'&&(bridgeOpen||setup)?setTimeout(refreshHueBridge,1000):null;
 paintBridge();
}
async function findHueBridges(){
 hueFlow=true;hueFound=null;hueTyped=ahCode=false;hueAsk=hueError='';paintBridge();
 const r=await hueCall('/api/hue-bridge/find',{});
 hueFound=r.status===200&&Array.isArray(r.body.bridges)?r.body.bridges:[];paintBridge();
 if(!hueFound.length)$('[data-hue-input]')?.focus();
}
// The owner first says they go to the bridge; only then its time starts.
function askHueBridge(ip){hueAsk=ip;hueError=ip?'':'Enter an address on this network.';paintBridge()}
async function pairHueBridge(ip){
 if(hueBusy)return;hueBusy=true;hueError='';
 const r=await hueCall('/api/hue-bridge/pair',{ip});hueBusy=false;
 if(r.status===200){hueBridge=r.body;await refreshHueBridge()}
 else{hueAsk='';hueError=r.status===400?'Enter an address on this network.':r.status===409?'Another Hue bridge has connected lamps. Remove them first.':'No Hue bridge answers at this address.'}
 paintBridge();
}
// Devices found on the network, to choose one. An address is typed only when the search does
// not list it. Attributes: data-<kind>-ip on a device, data-<kind> on the actions.
function finderHtml(kind,icon,found,typed,input){
 const row=(a,text)=>'<button type="button" class="card-row"'+attrs(a)+'>'+icon+text+iconSvg('next')+'</button>';
 const field='<div class="find-address">'+ipField({placeholder:'IP address',...input})+btn('Connect',{['data-'+kind]:'address'})+'</div>';
 if(!found)return '<p class="note">Looking on this network…</p>';
 if(!found.length)return '<p class="note">None found on this network. Enter its IP address.</p>'+field;
 return '<div class="find-list">'+found.map(d=>row({['data-'+kind+'-ip']:d.ip},'<span>'+esc(d.name)+'</span><em>'+esc(d.ip)+'</em>')).join('')+'</div>'
  +(typed?field:btn('Another address',{['data-'+kind]:'type'},'sm quiet'));
}
const badNote=text=>text?'<p class="note bad" role="alert">'+boxSvg('alert')+'<span>'+esc(text)+'</span></p>':'';
const pressHtml=(left,cancel)=>'<div class="find-press">'+boxRing(Math.max(0,Math.min(BOX_PAIR_S,left|0)))+'<p>Waiting for the button…</p>'+btn('Cancel',cancel,'sm')+'</div>';
const askHtml=(text,go)=>'<p class="find-ask">'+text+' You have one minute.</p>'+btn('I’m on my way',go,'primary');
// Connecting the physical Hue bridge, in the Bridge card and in the first setup.
function hueConnect(){
 if(hueBridge.state==='pairing')return pressHtml(hueBridge.left,{'data-hue':'cancel'});
 if(hueAsk)return askHtml('Next, go to the Hue bridge and press its round button.',{'data-hue':'go'})+badNote(hueError);
 return finderHtml('hue',hueGlyph,hueFound,hueTyped,{'data-hue-input':true,'aria-label':'Hue bridge IP address',value:hueAddress})+badNote(hueError);
}
// The physical Hue bridge is a connection of ours, so the Bridge card shows it like Apple Home.
function hueRow(){
 const b=hueBridge;if(b.state==='unknown')return '';
 const connected='<span class="bridge-status">Connected</span>';
 // One from the service configuration cannot be changed here. Another bridge, or the same one
 // at a new address, is paired through the same steps; the core refuses another bridge while
 // its Hue lamps are connected.
 return bridgeRow(hueGlyph,'Hue bridge','<span class="bridge-end">'+(b.state==='configured'?connected
  :b.state==='paired'?connected+btn('Change',{'data-hue':'find','data-tooltip':'Pair another bridge or a new address'},'sm quiet')
  :btn('Connect',{'data-hue':'find'},'sm'))+'</span>');
}
function hueClick(e){
 const ip=e.target.closest('[data-hue-ip]');if(ip){askHueBridge(ip.dataset.hueIp);return true}
 const b=e.target.closest('[data-hue]');if(!b)return false;
 const action=b.dataset.hue;
 if(action==='find')findHueBridges();
 else if(action==='type'){hueTyped=true;paintBridge();$('[data-hue-input]')?.focus()}
 else if(action==='address')askHueBridge(hueAddress.trim());
 else if(action==='go')pairHueBridge(hueAsk);
 else if(action==='close'&&hueBridge.state!=='pairing'){if(hueAsk)hueAsk='';else hueFlow=false;hueError='';paintBridge()}
 else hueCall('/api/hue-bridge/cancel',{}).then(r=>{if(r.status===200)hueBridge=r.body;hueAsk=hueError='';paintBridge()});
 return true;
}
// Apple Home: the built-in HomeKit bridge says itself whether the Govee lamps are in
// Apple Home. It is a connection of our bridge, so the Bridge card shows it. Until they are
// added, Show code opens the setup code to scan in the Home app;
// an install with the external Homebridge plugin moves to it with a Homebridge backup.
let appleHome=null,ahCode=false,ahBusy=false,ahError='',ahTimer=null;
const ahGlyph='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"><path d="M3.5 9 10 3.5 16.5 9v7.5h-13z"/><path d="M8 16.5v-4h4v4"/></svg>';
const AH_ERRORS={'not-a-backup':'This file is not a Homebridge backup.','no-plugin':'This backup has no Lights Can Communicate bridge.','no-identity':'This backup lacks the bridge keys. Add the lamps as new instead.','paired':'Apple Home already uses the built-in bridge.','too-large':'This file is too large for a Homebridge backup.','off':'HomeKit power is off in core.json.'};
const AH_STATES=['not-added','added','not-running','off','external','waiting'];
// Apple Home shows the lamps for these states: disconnecting one removes it there.
function inAppleHome(){return appleHome?.state==='added'||appleHome?.state==='external'}
async function refreshAppleHome(){
 const r=await hueCall('/api/homekit');
 // Only a server without Apple Home clears it; a passing failure keeps the last state,
 // which is read again below while it needs the owner.
 if(r.status===200&&AH_STATES.includes(r.body.state))appleHome=r.body;
 else if(r.status===404)appleHome=null;
 clearTimeout(ahTimer);
 // While the owner scans the code or the move waits, follow the bridge; with the card
 // closed, follow it slower so the Bridge button's dot goes when nothing is left to do.
 const follow=appleHome&&['not-added','waiting','not-running'].includes(appleHome.state);
 ahTimer=follow&&bridgeOpen?setTimeout(refreshAppleHome,5000):appleHomeNeedsAction()?setTimeout(refreshAppleHome,30000):null;
 paintBridge();
}
// Apple Home needs the owner in every state but Added and Off: the Bridge button shows a dot.
function appleHomeNeedsAction(){return !!appleHome&&!['added','off'].includes(appleHome.state)}
async function appleHomeAnswer(r){
 ahBusy=false;
 if(r.status===200&&AH_STATES.includes(r.body.state)){appleHome=r.body;ahError=''}
 else ahError=AH_ERRORS[r.body?.error]||'The core is not answering; try again in a moment.';
 await refreshAppleHome();
}
async function appleHomeMove(file){
 if(ahBusy||!file)return;ahBusy=true;ahError='';paintBridge();
 let r;
 try{const res=await fetch('/api/homekit/move',{method:'POST',headers:{'Content-Type':'application/gzip'},body:file});r={status:res.status,body:await res.json().catch(()=>({}))}}
 catch{r={status:0,body:{}}}
 await appleHomeAnswer(r);
}
async function appleHomeNew(){
 if(ahBusy)return;ahBusy=true;ahError='';
 await appleHomeAnswer(await hueCall('/api/homekit/new',{}));
}
function qrSvg(rows,code){
 const n=rows.length,size=n+8;let d='';
 rows.forEach((row,y)=>{for(let x=0;x<n;x++)if(row[x]==='1')d+='M'+(x+4)+' '+(y+4)+'h1v1h-1z'});
 return '<svg class="ah-qr" viewBox="0 0 '+size+' '+size+'" role="img" aria-label="Apple Home setup code '+esc(code)+'" shape-rendering="crispEdges"><rect width="'+size+'" height="'+size+'" fill="#fff"/><path fill="#000" d="'+d+'"/></svg>';
}
// Apple Home in the Bridge card: one row with its state on the right; what the owner needs
// to do (the code to scan, the move, the reason) shows compactly under the row.
function appleHomeRows(){
 const h=appleHome;if(!h)return '';
 const error=ahError?'<p class="note bad" role="alert">'+boxSvg('alert')+'<span>'+esc(ahError)+'</span></p>':'';
 const rowOf=(status,detail='')=>bridgeRow(ahGlyph,'Apple Home','<span class="bridge-status">'+status+'</span>')+detail;
 const hint=text=>'<p class="bridge-hint">'+text+'</p>';
 if(h.state==='off')return rowOf('Off',hint('HomeKit power is off in core.json'));
 if(h.state==='added')return rowOf('Added');
 if(h.state==='not-running')return rowOf('Not running',h.reason?hint(esc(h.reason)):'');
 if(h.state==='waiting')return rowOf('Moving',hint('Remove the plugin from Homebridge to finish the move. The built-in bridge starts a minute after the plugin stops.')+error);
 if(h.state==='external'){
  const actions='<div class="ah-actions">'+btn('Add as new',{'data-ah':'new'},'sm quiet')+btn(ahBusy?'Moving…':'Move from Homebridge',{'data-ah':'move',...(ahBusy?{disabled:true}:{})},'sm')+'</div>';
  return rowOf('Through Homebridge',hint('Homebridge, Settings, Backup: download a backup and choose it here')+actions+error);
 }
 return bridgeRow(ahGlyph,'Apple Home',btn('Show code',{'data-ah':'code'},'sm'))+error;
}
function appleHomeCode(){
 const code=appleHome.setupCode||'';
 return '<div class="ah-setup">'+qrSvg(appleHome.qr||[],code)+'<div><span class="ah-code">'+esc(code)+'</span><p class="note">Scan it in the Home app</p></div></div>';
}
function appleHomeClick(e){
 const b=e.target.closest('[data-ah]');if(!b)return false;e.stopPropagation();
 if(b.dataset.ah==='move')$('#ah-file').click();
 else if(b.dataset.ah==='new')appleHomeNew();
 else if(b.dataset.ah==='code'){ahCode=!ahCode;paintBridge()}
 return true;
}
// The Sync Box is a device of one room. Another room adds it, or moves it in after a
// confirm; Sync, its settings and its Start/Stop then follow it. Moving it never asks for a
// new pairing in the Hue app: the stream keeps its group, only the driven lamps change.
let boxRoomAsk=false,boxRoomBusy=false;
function boxRoomName(){return roomsInfo?.rooms.find(r=>r.id===roomsInfo.sync)?.name||''}
function boxRow(sub,action,cls='lp-row found',extra=''){
 const name=box.state!=='none'?esc(box.name||'Sync Box'):'Sync Box';
 return '<div class="'+cls+'" data-box-row'+extra+'><span class="lp-glyph">'+boxSvg('box')+'</span><span><span class="lp-name">'+name+'</span><span class="lp-sub">'+sub+'</span></span>'+(action||'<span></span>')+'</div>';
}
// In its own room the section offers connecting a box that is not connected, and removing
// the box from the room with the same inline confirmation as a lamp.
function boxHereRow(){
 if(confirmRemove==='box')return confirmHtml({text:'Remove the Sync Box from this room?',sub:'Another room can add it then',cancel:{'data-remove-cancel':true},ok:{'data-remove-ok':'box'},okLabel:'Remove',cls:'lp-row lamp-row',label:'Confirm removal'});
 const trash=iconBtn(trashIcon,'Remove the Sync Box from this room',{'data-remove':'box','data-tooltip':'Remove from the room'},'danger lp-remove');
 const connect=box.state==='none'?btn('Connect',{'data-box-room':'connect'},'sm'):box.state==='unauthorized'?btn('Reconnect',{'data-box-room':'connect'},'sm'):'<span></span>';
 const sub=box.state==='none'?'Not connected':box.state==='unauthorized'?'Needs connecting again':'Syncs this room with the screen';
 // The box drawn in this room is listed like a lamp: hover marks it, a click selects it.
 return boxRow(sub,connect+trash,'lp-row lamp-row'+(selected==='box'?' active':''),' role="button" tabindex="0" data-list-lamp="box"');
}
// The Sync Box of another room is not listed here: it is removed there first, then added
// here. A box in no room is offered to a room with a display.
function boxSection(){
 if(!roomsInfo||box.state==='unknown')return '';
 if(roomsInfo.sync===currentRoom)return '<div class="lp-section"><span>Sync Box</span></div>'+boxHereRow();
 if(roomsInfo.sync)return '';
 const paired=box.state!=='none';
 let body;
 // The Sync Box samples a display: a room without one is not offered.
 if(!environment.display)body=boxRow('Add a display to sync here','');
 else if(boxRoomAsk)body=confirmHtml({text:'Add the Sync Box here?',sub:'Sync drives the lamps of this room',
  cancel:{'data-box-room':'cancel'},ok:{'data-box-room':'place'},okLabel:'Add here',cls:'lp-row',label:'Confirm the Sync Box room',tone:'primary'});
 else body=boxRow(paired?'In no room':'Syncs a room with a display',btn(paired?'Add here':'Add Sync Box',{'data-box-room':'ask'},'sm'));
 return '<div class="lp-section"><span>Sync Box</span></div>'+body;
}
async function removeBoxFromRoom(){
 if(boxRoomBusy||!syncHere())return;boxRoomBusy=true;
 const ok=await roomChange('sync-box',{room:null});
 boxRoomBusy=false;paintPanel();render();
 if(ok)tell('Sync Box removed from the room');
}
async function placeBoxHere(){
 if(boxRoomBusy)return;boxRoomBusy=true;
 const moved=!!roomsInfo?.sync;
 const ok=await roomChange('sync-box',{room:currentRoom});
 boxRoomBusy=false;boxRoomAsk=false;
 if(!ok){paintPanel();return}
 render();
 if(box.state==='none'||box.state==='unauthorized'){closePanel();openBoxCard('connect');return}
 paintPanel();tell(moved?'Sync Box moved here':'Sync Box added here');
}
function boxRoomClick(e){
 const b=e.target.closest('[data-box-room]');if(!b)return false;e.stopPropagation();
 const action=b.dataset.boxRoom;
 if(action==='ask'){boxRoomAsk=true;paintPanel();$('#lamp-panel [data-box-room="cancel"]')?.focus()}
 else if(action==='cancel'){boxRoomAsk=false;paintPanel()}
 else if(action==='place')placeBoxHere();
 else if(action==='connect'){closePanel();openBoxCard('connect')}
 return true;
}
const PANEL_FOCUS=['data-furniture-add','data-box-room','data-list-lamp','data-remove','data-remove-cancel','data-remove-ok','data-restore','data-place','data-close'];
// A found lamp without a type: the panel asks for it, one row per type, then placement starts.
function askType(id){const e=catalogEntries().find(e=>e.id===id);typeAsk=e?{id,name:e.name}:null;const p=$('#lamp-panel');paintPanel();if(p){p.scrollTop=0;p.querySelector('[data-type-pick]')?.focus({preventScroll:true})}}
// The type list, one row per type; the Objects panel and the first setup ask with it.
const TYPE_QUESTION='What kind of lamp is this?';
function typeRows(attr){return SHAPES.map(id=>'<button type="button" class="lp-row type-row" '+attr+'="'+esc(id)+'"><span class="lp-glyph">'+glyphOf(id)+'</span><span class="lp-name">'+esc(typeLabel(id))+'</span><span></span></button>').join('')}
function typeAskHtml(entry){
 return '<div class="lp-head lp-ask">'+iconBtn(iconSvg('back'),'Back',{'data-type-back':true,'data-tooltip':'Back · Esc'})+'<h2>'+TYPE_QUESTION+'</h2></div>'
  +'<div class="lp-section"><span>'+esc(entry.name)+'</span></div>'+typeRows('data-type-pick');
}
// A lamp whose type was being asked can no longer be added: the list closes and says why.
// The asked entry: the lamp that is being asked about, while it can still be added.
function askedEntry(ask){return ask?catalogEntries().find(e=>e.id===ask.id&&!catalogReason(e))??null:null}
function typeAskGone(ask){
 const e=catalogRows().find(d=>d.id===ask.id),why=discovery?.connected!==true?'Lamp search is unavailable':e?catalogReason(e)||'':'It is no longer found';
 tell(ask.name+' cannot be added now'+(why?' · '+why:''));
}
function paintPanel(){
 const p=$('#lamp-panel');if(!p||p.hidden)return;const top=p.scrollTop;
 const asked=askedEntry(typeAsk);
 if(typeAsk&&!asked){const gone=typeAsk;typeAsk=null;typeAskGone(gone)}
 if(asked){const focus=p.contains(document.activeElement)&&document.activeElement.getAttribute('data-type-pick');p.innerHTML=typeAskHtml(asked);p.scrollTop=top;if(focus)p.querySelector('[data-type-pick="'+CSS.escape(focus)+'"]')?.focus({preventScroll:true});return}
 const active=p.contains(document.activeElement)?document.activeElement:null;
 const focusAttr=active&&PANEL_FOCUS.find(a=>active.hasAttribute(a)),focusValue=focusAttr&&active.getAttribute(focusAttr);
 const found=foundRows();
 p.innerHTML='<div class="lp-head"><h2>Objects</h2>'+iconBtn(closeIcon,'Close',{'data-close':true,'data-tooltip':'Close · Esc'})+'</div>'
  +'<div class="lp-section"><span>Lamps</span></div>'+roomRows()
  +'<div class="lp-section"><span>Furniture</span></div>'+furnitureRows()
  +(found?'<div class="lp-section" id="lp-found"><span>Found</span></div>'+found:'')
  +boxSection();
 p.scrollTop=top;
 const caret=active?.selectionStart;
 if(focusAttr){const next=p.querySelector('['+focusAttr+(focusValue?'="'+focusValue+'"':'')+']');next?.focus({preventScroll:true});if(next&&Number.isInteger(caret))next.setSelectionRange(caret,caret)}
}
function placePanel(){
 const p=$('#lamp-panel'),a=$('#app').getBoundingClientRect(),r=$('#list-toggle').getBoundingClientRect();
 p.style.left=(r.left-a.left)+'px';p.style.bottom=(a.bottom-r.top+8)+'px';
}
// A row under the pointer marks its object in the room: a lamp shows its outline; a piece
// of furniture or the Sync Box gets the same frame round what is drawn of it.
function markLamp(id){
 const stage=$('#stage');stage.querySelectorAll('.list-hover').forEach(n=>n.classList.remove('list-hover'));stage.querySelector('#list-mark')?.remove();
 if(!id)return;
 const q=CSS.escape(id),lamp=stage.querySelector('[data-lamp="'+q+'"]');if(lamp){lamp.classList.add('list-hover');stage.querySelector('[data-ghost="'+q+'"]')?.classList.add('list-hover');return}
 // The desk is drawn in two parts; the frame goes round both.
 const parts=[...stage.querySelectorAll('[data-select="'+q+'"]')];if(!parts.length)return;parts.forEach(n=>n.classList.add('list-hover'));
 let box=null;
 parts.flatMap(n=>[...n.querySelectorAll('rect,path,ellipse,circle,line,polygon,polyline')]).forEach(n=>{
  if(n.closest('.furniture-select,[class*="hit"],.contact-shadow,.render-wash,.render-bloom,[filter]')||n.getAttribute('fill')==='transparent')return;
  const r=n.getBoundingClientRect();if(!r.width&&!r.height)return;
  box=box?{l:Math.min(box.l,r.left),t:Math.min(box.t,r.top),r:Math.max(box.r,r.right),b:Math.max(box.b,r.bottom)}:{l:r.left,t:r.top,r:r.right,b:r.bottom};
 });
 if(!box)return;
 const m=stage.getScreenCTM().inverse(),pad=10,p0=new DOMPoint(box.l-pad,box.t-pad).matrixTransform(m),p1=new DOMPoint(box.r+pad,box.b+pad).matrixTransform(m);
 const mark=document.createElementNS('http://www.w3.org/2000/svg','rect');
 mark.id='list-mark';mark.setAttribute('class','outline list-mark');mark.setAttribute('pointer-events','none');
 mark.setAttribute('x',p0.x);mark.setAttribute('y',p0.y);mark.setAttribute('width',p1.x-p0.x);mark.setAttribute('height',p1.y-p0.y);
 stage.append(mark);
}
function openPanel(kind){
 cancelPlacement();closeRooms();panelKind=kind;refreshRooms().then(paintPanel);const p=$('#lamp-panel');p.hidden=false;p.scrollTop=0;paintPanel();p.scrollTop=0;placePanel();
 $('#list-toggle').setAttribute('aria-expanded','true');$('#list-toggle').classList.add('active');
 startDiscovery();
}
function closePanel(){
 confirmRemove=null;boxRoomAsk=false;typeAsk=null;$('#lamp-panel').hidden=true;panelKind=null;markLamp(null);stopDiscovery();
 $('#list-toggle').setAttribute('aria-expanded','false');$('#list-toggle').classList.remove('active');
 if(document.activeElement?.id==='list-toggle')document.activeElement.blur();
}
function toggleList(){if(panelKind==='list')closePanel();else openPanel('list')}
function openAdd(){
 openPanel('list');const f=$('#lp-found');
 if(f){f.scrollIntoView({block:'nearest'});$('#lamp-panel').querySelectorAll('.lp-row.found').forEach(r=>{r.classList.remove('lp-flash');void r.offsetWidth;r.classList.add('lp-flash')})}
}
// The six role rows must stay in the layout, so removing one only excludes it.
// Optional rows are deleted to free their slot; a discovered lamp returns to Found.
function removeLampById(id){
 if(id==='box'){removeBoxFromRoom();return}if(id in FURNITURE){removeFurniture(id);return}if(isCabinet(id)){removeCabinet(id);return}
 const l=lamps.find(l=>l.id===id);if(!l)return;
 if(linkState(l)){tell('Finishing '+l.name+'… remove after it');return}
 const drop=()=>takeOut(id,isRole(id));
 // A row the core does not drive is only taken out of the layout.
 if(!mayBeEnrolled(l)){remember();drop();tell(l.name+' removed · ⌘Z to restore');return}
 // A connected lamp stays drawn, Disconnecting, and saved in its room until the core lets
 // it go; the removal is one undo step. Once the adapter took the change the server takes
 // the row out of the saved layout, and the page drops it even if the core does not show
 // it in time. A refusal takes the step back. A request that timed out leaves
 // the row to the server: it goes when the core lets the lamp go, or with the server's layout.
 remember();const step=past.at(-1),ticket={},shown=l.enabled,generation=roomGeneration;
 leaving.add(id);
 linkLamp(l,'disconnect',ticket).then(ok=>{
  leaving.delete(id);
  // A change made in a room left since: the server and the next visit settle its row.
  if(generation!==roomGeneration)return;
  // The removal's own entry keeps the lamp: undoing it brings the lamp back. The entries
  // recorded while it disconnected (edits made meanwhile) lose it.
  if(ok||ticket.accepted&&!ticket.timedOut){removedHere.add(id);leaveHistory(step,id,isRole(id));drop();return}
  forgetStep(step);
  // A merge with the server's layout may have taken the row out meanwhile.
  const row=lamps.find(x=>x.id===id);if(row)row.enabled=shown;else lamps.push(l);
  render();paintPanel();
 });
 render();
}
// A light change still on its way keeps the history entry that was last when it started
// (null when there was none) and finds it again by identity: a merge with a layout saved
// elsewhere rewrites the entries in place, and equal snapshots are never confused.
// An undo step recorded for a change the core refused.
function forgetStep(entry){const i=past.indexOf(entry);if(i>=0)past.splice(i,1);renderHistory()}
// The lamp leaves the entries that follow on from a light change, in the order Undo or
// Redo reaches them, up to the first one where it is not in the room: an entry past that
// one has the lamp through an edit of its own (placed again, returned), which stays.
function leaveEntries(entries,id,exclude){
 for(const entry of entries){
  const s=removeFromSnapshot(entry.s,id,exclude,true);
  if(s===entry.s)return;
  entry.s=s;
 }
}
// A lamp that left the room through a light change also leaves the history entries
// recorded after the kept one, while the change ran (edits made meanwhile), so Undo of
// such an edit does not bring it back and change it again. Undo and redo wait for the
// change, so only past entries can have been recorded meanwhile. The kept entry keeps it.
function leaveHistory(entry,id,exclude){
 // An entry shifted out of the history (or none) leaves only later entries.
 const i=entry?past.indexOf(entry):-1;
 leaveEntries(past.slice(i+1).reverse(),id,exclude);
 renderHistory();
}
// A connection the core refused: the lamp leaves the room (a kept row is excluded), the
// entries recorded while it connected, and the Redo entries that follow on from it (a Redo
// that connected it leaves later ones that still have it), so neither Undo nor Redo brings
// it back and connects it again. Each entry keeps its other edits.
function refuseConnect(entry,id,exclude){
 leaveEntries([...future].reverse(),id,exclude);
 leaveHistory(entry,id,exclude);takeOut(id,exclude);
}
// A refused placement or return: its own undo step goes too.
function forgetConnect(entry,id,exclude){refuseConnect(entry,id,exclude);forgetStep(entry)}
// A returned lamp is connected again; if the core refuses it, it stays out of the room.
function restoreLamp(id){
 const l=lamps.find(l=>l.id===id&&l.enabled===false);if(!l)return;remember();const step=past.at(-1);l.enabled=true;clampFixture(l);selected=l.id;render();
 if(!linkable(id)||!l.unbound){tell(l.name+' is back in the layout');return}
 const ticket={placed:true},generation=roomGeneration;
 linkLamp(l,'connect',ticket).then(ok=>{
  const row=lamps.find(x=>x.id===id);if(ok||ticket.accepted||!row||generation!==roomGeneration)return;
  forgetConnect(step,id,true);
 });
}
function askRemove(id){
 if(id in FURNITURE){const refusal=furnitureRefusal(id);if(refusal){tell(refusal);return}if(!furnitureHere(id))return}
 else if(id==='box'?!(roomsInfo&&syncHere()):!isCabinet(id)&&!lamps.some(l=>l.id===id&&l.enabled!==false))return;if(panelKind!=='list')openPanel('list');confirmRemove=id;paintPanel();const p=$('#lamp-panel');p.querySelector('.lp-row.confirm')?.scrollIntoView({block:'nearest'});p.querySelector('[data-remove-cancel]')?.focus();
 const l=lamps.find(l=>l.id===id);if(l)rewarnRemove(()=>confirmRemove===id?$('#lamp-panel').querySelector('.lp-row.confirm'):null,l,'⌘Z brings it back');
}
function startDiscovery(){discoverySession++;clearTimeout(discoveryTimer);refreshDiscovery(discoverySession)}
function stopDiscovery(){discoverySession++;clearTimeout(discoveryTimer);discoveryTimer=null}
async function refreshDiscovery(session){
 if(panelKind!=='list'&&setupShown!=='lamps'||session!==discoverySession||discoveryLoading===session)return;
 discoveryLoading=session;
 try{const response=await fetch('/api/discovery',{cache:'no-store'});if(!response.ok)throw new Error('discovery');const snapshot=await response.json();if(session===discoverySession){discovery=snapshot;if(takeTypes(snapshot?.types)&&!drag)render()}}
 catch{if(session===discoverySession)discovery={connected:false,devices:[],providers:{}}}
 finally{
  if(discoveryLoading===session)discoveryLoading=null;
  if((panelKind==='list'||setupShown==='lamps')&&session===discoverySession){paintPanel();paintSetup();clearTimeout(discoveryTimer);discoveryTimer=setTimeout(()=>refreshDiscovery(session),DISCOVERY_POLL_MS)}
 }
}

// ------------------------------------------------------------ placement --
function cancelPlacement(){pendingDevice=null;$('#placement-ghost')?.remove();$('#placement-hint').hidden=true;$('#app').classList.remove('placing')}
// A found lamp without a type asks for one first (askType); the chosen type is the lamp's shape.
function beginPlacement(id,shape){
 const found=catalogEntries().find(e=>e.id===id);if(!found||catalogReason(found))return;
 if(lamps.length>=MAX_ROWS){tell('The layout holds up to '+MAX_ROWS+' lamps');return}
 const chosen=SHAPES.includes(shape)?shape:SHAPES.includes(found.shape)?found.shape:null;
 if(!chosen){askType(id);return}
 const entry={...found,shape:chosen};
 typeAsk=null;closePanel();cancelPlacement();
 pendingDevice={...entry,form:formOf(entry.id,entry.shape)};$('#app').classList.add('placing');
 const hint=$('#placement-hint');hint.textContent='Click in the room to place '+entry.name+' · Esc to cancel';hint.hidden=false;
 const ghost={id:entry.id,shape:entry.shape,form:pendingDevice.form,vertical:false},mount=mountOf(ghost);
 paintPlacementGhost({x:mount==='floor'?105:45,h:mount==='floor'?0:mount==='surface'?environment.height:mount==='ceiling'?ceilingHeight(ghost):65});
}
// The height a light of this form and type takes at a place: on the floor, on the top under
// it, under the ceiling, or (wall and free lights) the height it was given.
function mountHeight(l,x,d,h){
 const mount=mountOf(l);
 return mount==='floor'?0:mount==='surface'?surfaceNear(x,d,h):mount==='ceiling'?ceilingHeight(l):h;
}
// A found lamp is placed where the pointer is in the room: a table lamp or a bar on the top of
// a piece under the pointer, a bar on the wall where the pointer is on it, anything else on
// the floor under the pointer (at the wall when the pointer is on the wall).
// A ceiling light goes under the ceiling above the floor place under the pointer (at the wall
// when the pointer is on the wall).
function placementPosition(event){
 const p=point(event),mount=mountOf(pendingDevice),fit=(x,d)=>({x:clamp(onGrid(x),-X_LIMIT,X_LIMIT),d:clamp(onGrid(d),0,ROOM_DEPTH)});
 if(mount!=='floor'&&mount!=='ceiling'){
  const pieces=[deskPiece(),...(environment.cabinets??[])].filter(Boolean).sort((a,b)=>b.height-a.height);
  for(const piece of pieces){
   const q=camera.plane(p.x,p.y,piece.height);if(!covers(piece,q.x,q.d))continue;
   const at=fit(q.x,q.d);return {x:at.x,d:ontoPiece(at.d,piece),h:mount==='surface'?piece.height:piece.height+STEP};
  }
  if(p.y<FLOOR_Y&&mount!=='surface')return {x:fit((p.x-CAMERA_X)/CAMERA_SCALE,0).x,d:0,h:clamp(onGrid((FLOOR_Y-p.y)/CAMERA_SCALE),5,160)};
 }
 const q=camera.floor(p.x,p.y),at=p.y<FLOOR_Y?fit((p.x-CAMERA_X)/CAMERA_SCALE,0):fit(q.x,q.d);
 return {x:at.x,d:at.d,h:mountHeight(pendingDevice,at.x,at.d,mount==='surface'?0:5)};
}
function paintPlacementGhost(position){
 if(!pendingDevice)return;let ghost=$('#placement-ghost');
 if(!ghost){ghost=document.createElementNS('http://www.w3.org/2000/svg','g');ghost.id='placement-ghost';ghost.classList.add('placement-ghost');ghost.setAttribute('aria-hidden','true');ghost.style.pointerEvents='none';$('#stage').append(ghost)}
 const lamp={id:'pending-placement',name:pendingDevice.name,model:pendingDevice.model,shape:pendingDevice.shape,form:pendingDevice.form,zones:pendingDevice.zones,x:position.x,h:position.h,d:position.d??placedDepth(pendingDevice.shape,position),scale:80,unbound:true,vertical:false};
 const f=lampFrame(lamp),off=position.x===0?'0 cm':(position.x>0?'+':'−')+Math.abs(position.x)+' cm';
 ghost.innerHTML=lampSvg(lamp)+atScreenSize(f.x,f.top-10,'<text class="ghost-label" x="'+f.x+'" y="'+(f.top-10)+'">'+esc(pendingDevice.name)+'<tspan class="sub"> · '+off+'</tspan></text>');
}
// A newly placed light gets the depth the server gives a migrated one: a bar over a piece or
// a table lamp on its top stands 20 cm in front of the piece's back edge, else 30 cm from the wall.
// The depth a light gets without one: on a piece it stands on (a Play at any height, a table
// light on its top), 20 cm in front of the piece's back edge; otherwise 30 cm.
function placedDepth(shape,position,furniture=[deskPiece(),...(environment.cabinets??[])].filter(Boolean)){
 if(shape==='bar'||shape==='table'){
  const piece=furniture.find(p=>Math.abs(position.x-p.x)<=p.width/2&&(shape==='bar'||position.h===p.height));
  if(piece)return clampToPiece(piece.depth+DEPTH_DEFAULTS.onPiece,piece);
 }
 return DEPTH_DEFAULTS.free;
}
// A placed lamp is connected at once; if the core refuses it (or the request fails), it
// leaves the room again and the placement is no undo step. The first setup places without selecting (link);
// the owner moves the lamp later.
function placeDevice(entry,position,link=false){
 if(lamps.length>=MAX_ROWS||lamps.some(l=>l.id===entry.id))return;
 // A lamp the core does not hold and no other room draws needs no move: its enrollment
 // records this room (a move would be refused while Sync is on).
 const free=enrollmentKnown&&!enrolled.has(entry.id)&&!roomsInfo?.placed?.[entry.id];
 if(roomsInfo&&roomOf(entry.id)!==currentRoom&&!free){
  const room=currentRoom;
  roomChange('move',{light:entry.id,room}).then(ok=>{if(ok&&room===currentRoom&&roomOf(entry.id)===room)placeDevice(entry,position,link);else cancelPlacement()});
  return;
 }
 remember();const step=past.at(-1);
 const m=MIGRATED.find(s=>s.id===entry.id);
 // The monitor strip wraps the screen, so it takes the screen's place.
 // A migrated lamp is connected unless the core lists its lights without it.
 const listed=liveSnapshot?.connected===true&&Array.isArray(liveSnapshot.lights);
 const l=m?{...migratedLamp(m),...(m.id===MONITOR?{x:environment.screen.x,h:environment.screen.h,d:environment.screen.d}:{x:position.x,h:position.h,d:position.d??placedDepth(m.shape,position)}),unbound:listed&&!enrolled.has(m.id)}
  :{id:entry.id,name:entry.name,model:entry.model,shape:entry.shape,form:entry.form,zones:entry.zones,x:position.x,h:position.h,d:position.d??placedDepth(entry.shape,position),scale:80,sceneScale:80,vertical:false,enabled:true,syncRole:'sync',unbound:!enrolled.has(entry.id)};
 clampFixture(l);lamps.push(l);selected=link?null:l.id;
 cancelPlacement();render();
 // A lamp the core already drives is simply added.
 if(!l.unbound||!linkable(l.id)){if(!link)tell('Added '+l.name);return}
 // After the adapter took it, a lamp the core does not show in time stays drawn, not
 // connected: the adapter has it, so it keeps its room.
 const ticket={placed:true},generation=roomGeneration;
 linkLamp(l,'connect',ticket).then(ok=>{
  if(ok||ticket.accepted||!lamps.some(x=>x.id===l.id)||generation!==roomGeneration)return;
  forgetConnect(step,l.id,false);
 });
}

// ----------------------------------------------------------- persistence --
let serverReady=false,revision=null,pendingLayout=null,saving=false,saveTimer,retryTimer,offlineNotice=false,editGeneration=0,flushDone=Promise.resolve(),roomGeneration=0;
let serverBaseline=readJson(KEY+'-base')||pack();
// A drag in progress is not saved; the last committed state is.
function committedModel(){return drag?{...JSON.parse(drag.before),room}:{room,environment,lamps}}
let lastPersisted=JSON.stringify(pack());
function persistIfChanged(){const value=JSON.stringify(pack(committedModel()));if(value===lastPersisted)return;lastPersisted=value;editGeneration++;save()}
function setDraftState(state){
 const node=$('#draft-status');if(!node)return;const label={saved:'Saved',pending:'Saving',error:'Not saved'}[state];
 if(node.dataset.state!==state)node.dataset.state=state;if(node.getAttribute('aria-label')!==label)node.setAttribute('aria-label',label);node.title=label;
}
function save(){
 const saved=pack(committedModel());
 if(!store.set(KEY,JSON.stringify(saved))){setDraftState('error');tell('The browser did not keep the local draft')}
 else if(editGeneration>0)store.set(KEY+'-pending','true');
 pendingLayout=saved;clearTimeout(saveTimer);
 if(serverReady)saveTimer=setTimeout(flushLayout,SAVE_DELAY_MS);
 setDraftState(serverReady||!offlineNotice?'pending':'error');
}
function acceptBaseline(saved){serverBaseline=clone(saved.layout);revision=saved.revision;store.set(KEY+'-base',JSON.stringify(serverBaseline))}
function applyModel(m){
 ({room,environment,lamps}=m);
 // A layout read from the server draws device rows not connected; the core's list says.
 if(enrollmentKnown)for(const l of lamps)if(linkable(l.id))l.unbound=!enrolled.has(l.id);
 if(selected&&!present(selected))selected=null;
 lastPersisted=JSON.stringify(pack());
}
// The drawing form of a layout row, as fromLayout gives it, and whether the row rides a piece
// of the same layout, as ridersOf decides for the room on the page.
function rowShapeOf(row){const m=MIGRATED.find(s=>s.id===row.id);return m?m.shape:knownShape(row.shape)}
function rowForm(row){return formOf(row.id,rowShapeOf(row))}
function ridesPiece(p,row){
 const form=rowForm(row),{x,height,depth}=row.positionCm;
 return onSurface({form,shape:rowShapeOf(row)})?covers(p,x,depth)&&height===p.height:barOn(p,{form,x,h:height,d:depth});
}
// The merged place (x and depth) of something that rides a piece, from the merged piece, the
// piece in the base, here and there, and its position in the same three layouts. Its place
// relative to the piece merges like a field: the side that changed it wins. On an axis the
// side that supplies the offset kept the piece's geometry as merged, its offset is carried over
// as saved; otherwise the place is cut to the merged piece (its reach, its footprint).
function ridingPlace(piece,pieces,places){
 const along=(axis,at,fit,still,limits)=>{
  const offsets=places.map((position,i)=>position[axis]-at(pieces[i])),from=offsets[0]===offsets[1]?2:1;
  const value=at(piece)+offsets[from];
  return still(pieces[from])?clamp(value,...limits):fit(value);
 };
 const reach=Math.floor(piece.width/2/STEP)*STEP,alike=(q,keys)=>keys.every(key=>q[key]===piece[key]);
 return {
  x:along('x',q=>q.x,v=>clamp(piece.x+clamp(v-piece.x,-reach,reach),DESK_CENTER-X_LIMIT,DESK_CENTER+X_LIMIT),q=>alike(q,['x','width']),[DESK_CENTER-X_LIMIT,DESK_CENTER+X_LIMIT]),
  depth:along('depth',pieceBack,v=>ontoPiece(v,piece),q=>alike(q,['depth','deep']),[0,ROOM_DEPTH])
 };
}
function mergeLayouts(base,local,remote){
 // Older files read as version 8, so an older baseline is no local change by itself.
 const result=currentLayout(remote),theirs=clone(result),equal=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
 [base,local]=[base,local].map(currentLayout);
 const field=(out,key,b,l)=>{if(!equal(b,l)){if(l===undefined)delete out[key];else out[key]=clone(l);}};
 field(result,'room',base.room,local.room);
 // Screen fields merge one by one, so a local resize keeps a remote change of support.
 if(result.screen&&base.screen&&local.screen){
  for(const key of ['inches','on'])field(result.screen,key,base.screen[key],local.screen[key]);
  const [target,before,after]=[result.screen,base.screen,local.screen].map(s=>s.positionCm);
  if(target&&before&&after)for(const key of ['x','height','depth'])field(target,key,before[key],after[key]);
  else field(result.screen,'positionCm',before,after);
 }else field(result,'screen',base.screen,local.screen);
 // The seat likewise, one coordinate at a time.
 if(result.seat&&base.seat&&local.seat)for(const key of ['x','depth','height'])field(result.seat,key,base.seat[key],local.seat[key]);
 else field(result,'seat',base.seat,local.seat);
 // A seat belongs to a room with a screen: the server refuses one without it.
 if(!result.screen)delete result.seat;
 // Canonical responses omit an automatic zone; treat that like this client's explicit null.
 for(const key of ['syncZone','sceneZone'])field(result,key,base[key]??null,local[key]??null);
 // Canonical responses also omit fade switches at their defaults.
 field(result,'syncFalloff',base.syncFalloff??true,local.syncFalloff??true);
 field(result,'sceneFalloff',base.sceneFalloff??false,local.sceneFalloff??false);
 // A piece is merged by its id, each size on its own.
 const pieces=l=>new Map(l.furniture.map(p=>[p.id,p])),was=pieces(base),now=pieces(local);
 for(const [id,piece] of now){
  const target=result.furniture.find(p=>p.id===id),previous=was.get(id);
  if(target&&previous)for(const key of ['x','width','height','depth','deep'])field(target,key,previous[key],piece[key]);
 }
 // A size front to back and a depth merged from two sides can reach past the room: the size
 // is cut to fit behind the depth within its kind's range, then the piece comes forward.
 for(const p of result.furniture){
  const range=PIECE_DEEP[p.kind]?.range;if(!range||!Number.isFinite(p.depth)||!Number.isFinite(p.deep))continue;
  p.deep=Math.max(range[0],Math.min(range[1],ROOM_DEPTH-p.depth,p.deep));
  p.depth=Math.max(0,Math.min(p.depth,ROOM_DEPTH-p.deep));
 }
 const old=new Map(base.devices.map(d=>[d.id,d])),mine=new Map(local.devices.map(d=>[d.id,d]));
 for(const [id]of old)if(!mine.has(id))result.devices=result.devices.filter(d=>d.id!==id);
 for(const [id,current]of mine){
  const previous=old.get(id),target=result.devices.find(d=>d.id===id);
  if(!previous){if(!target)result.devices.push(clone(current));continue;}
  if(!target){if(!equal(previous,current))result.devices.push(clone(current));continue;}
  for(const key of ['scale','sceneScale','orientation','name','shape','model','zones','calibration'])field(target,key,previous[key],current[key]);
  field(target,'enabled',previous.enabled===false?false:undefined,current.enabled===false?false:undefined);
  field(target,'syncRole',previous.syncRole!=='sync'?previous.syncRole:undefined,current.syncRole!=='sync'?current.syncRole:undefined);
  for(const key of ['x','height','depth'])field(target.positionCm,key,previous.positionCm[key],current.positionCm[key]);
 }
 // A display that stands on the same piece in the base and on both sides moves with it like a
 // light that rides one: its place relative to the piece merges like a field, it stays on the
 // merged piece, and the seat and the strip that wraps it follow the display's resulting move.
 if(result.screen?.on&&result.screen.positionCm){
  const id=result.screen.on,piece=result.furniture.find(p=>p.id===id),layouts=[base,local,theirs];
  const pieces=layouts.map(l=>l.furniture.find(q=>q.id===id));
  if(piece&&pieces.every(q=>q&&Number.isFinite(q.depth))&&layouts.every(l=>l.screen?.on===id&&Number.isFinite(l.screen.positionCm?.depth))&&Number.isFinite(piece.depth)){
   const pos=result.screen.positionCm,was={x:pos.x,depth:pos.depth};
   Object.assign(pos,ridingPlace(piece,pieces,layouts.map(l=>l.screen.positionCm)));
   const dx=pos.x-was.x,dd=pos.depth-was.depth;
   if(result.seat){result.seat.x=clamp(result.seat.x+dx,DESK_CENTER-X_LIMIT,DESK_CENTER+X_LIMIT);result.seat.depth=clamp(result.seat.depth+dd,0,ROOM_DEPTH)}
   const row=result.devices.find(d=>d.id===MONITOR)?.positionCm;
   if(row){if(row.x===was.x)row.x=pos.x;if(row.depth===was.depth)row.depth=pos.depth}
  }
 }
 // A light that rides a piece in the base and on both sides moves with the piece: its place
 // relative to the piece merges like a field, and it stays on the merged piece. So a piece
 // edit here and a piece move there do not leave the light behind.
 for(const p of result.furniture){
  const pieces=[base,local,theirs].map(l=>l.furniture.find(q=>q.id===p.id));if(pieces.some(q=>!q))continue;
  for(const target of result.devices){
   const rows=[base,local,theirs].map(l=>l.devices.find(d=>d.id===target.id));
   if(rows.some(r=>!r)||!rows.every((r,i)=>ridesPiece(pieces[i],r)))continue;
   const pos=target.positionCm;
   Object.assign(pos,ridingPlace(p,pieces,rows.map(r=>r.positionCm)));
   if(onSurface({form:rowForm(target),shape:rowShapeOf(target)}))pos.height=p.height;
  }
 }
 return result;
}
function reconcile(saved,base=serverBaseline){
 if(drag){({lamps,environment}=JSON.parse(drag.before));drag=null;endDragView()}
 // The server takes the row of a removal it accepted out of the saved layout: for a lamp
 // this page is removing or removed, the saved row is this page's own change. The page's
 // model follows it (a lamp being disconnected is not brought back; a refusal does that),
 // but a history step keeps the lamp as it was, so Undo still brings it back.
 const theirs=new Map((saved.layout?.devices??[]).map(d=>[d.id,d])),own=new Set([...leaving,...removedHere]);
 const current=own.size?currentLayout(base):null;
 const stepBase=current?{...current,devices:current.devices.flatMap(d=>!own.has(d?.id)?[d]:theirs.has(d.id)?[clone(theirs.get(d.id))]:[])}:base;
 const remapped=new Map(),remap=s=>{
  if(!remapped.has(s)){const m=fromLayout(mergeLayouts(stepBase,pack({...JSON.parse(s),room}),saved.layout));remapped.set(s,m?JSON.stringify({lamps:m.lamps,environment:m.environment}):s)}
  return remapped.get(s);
 };
 // In place: a light change on its way finds its entry by identity.
 for(const entry of [...past,...future])entry.s=remap(entry.s);
 const local=pack();local.devices=local.devices.filter(d=>!leaving.has(d.id)||theirs.has(d.id));
 applyModel(fromLayout(mergeLayouts(base,local,saved.layout))||fromLayout(saved.layout)||defaults());
 // Once the saved layout shows the removal, the baseline has it too.
 for(const id of removedHere)if(!theirs.has(id)||theirs.get(id).enabled===false)removedHere.delete(id);
 acceptBaseline(saved);store.set(KEY,JSON.stringify(pack()));render();
}
async function flushLayout(){
 if(saving||!serverReady)return;
 if(drag){clearTimeout(saveTimer);saveTimer=setTimeout(flushLayout,SAVE_DELAY_MS);return}
 saving=true;let finish;flushDone=new Promise(resolve=>finish=resolve);
 try{
  let conflicts=0;
  while(pendingLayout){
   const payload=pendingLayout,base=clone(serverBaseline);pendingLayout=null;
   const response=await fetch(layoutUrl(),{method:'POST',headers:{'Content-Type':'application/json','If-Match':'"'+(revision||'')+'"'},body:JSON.stringify(payload)});
   if(response.status===409&&conflicts++<2){
    const current=await fetch(layoutUrl(),{cache:'no-store'});if(!current.ok)throw new Error('offline');
    const fresh=await current.json();
    if(fresh.layout&&!fromLayout(fresh.layout)){serverReady=false;setDraftState('error');tell(FOREIGN_ROOM);return}
    reconcile(fresh,base);pendingLayout=pack(committedModel());continue;
   }
   if(!response.ok){pendingLayout=pendingLayout||payload;throw new Error('save');}
   acceptBaseline(await response.json());if(!pendingLayout)store.remove(KEY+'-pending');offlineNotice=false;
  }
  setDraftState('saved');
 }catch{
  serverReady=false;setDraftState('error');if(!offlineNotice)tell('Changes are not saved yet. They are kept in this browser.');offlineNotice=true;
  clearTimeout(retryTimer);retryTimer=setTimeout(connectLayout,RETRY_MS);
 }finally{saving=false;finish();}
}
async function connectLayout(retried=false){
 const generation=roomGeneration;
 try{
  if(!await refreshRooms(false))throw new Error('offline');
  if(generation!==roomGeneration)return;
  const first=roomsInfo.rooms[0].id;
  if(!currentRoom&&draftKey(first)===KEY){currentRoom=first;applyRoomChrome()}
  // A room deleted elsewhere: this browser edits the first room instead.
  else if(!roomsInfo.rooms.some(r=>r.id===currentRoom)){enterRoom(first);return connectLayout(retried)}
  const response=await fetch(layoutUrl(),{cache:'no-store'});
  if(generation!==roomGeneration)return;
  if(response.status===404&&!retried)return connectLayout(true);
  if(!response.ok)throw new Error('offline');
  const saved=await response.json(),hasLocalEdits=editGeneration>0||!!store.get(KEY+'-pending');
  if(generation!==roomGeneration)return;
  // A room this page cannot draw yet (no desk under its screen) is never overwritten.
  if(saved.layout&&!fromLayout(saved.layout)){serverReady=false;setDraftState('error');tell(FOREIGN_ROOM);return}
  revision=saved.revision;
  if(saved.layout){
   if(hasLocalEdits)reconcile(saved);
   else{const m=fromLayout(saved.layout);if(m)applyModel(m);acceptBaseline(saved);pendingLayout=null;store.set(KEY,JSON.stringify(pack()));render();}
  }else render();// the room list says now whether the Sync Box is in this room
  serverReady=true;offlineNotice=false;keepView();refreshNames();connectUnbound();
  // The first load imports this browser's draft when the server has no layout yet.
  if(!saved.layout||hasLocalEdits)save();else setDraftState('saved');
 }catch{
  if(generation!==roomGeneration)return;
  // Without the room list the page edits one room, which has Sync.
  if(!roomsKnown){roomsKnown=true;followSync()}
  keepView();
  serverReady=false;setDraftState('error');if(!offlineNotice)tell('Light Studio server is unavailable. The layout is kept in this browser.');offlineNotice=true;
  clearTimeout(retryTimer);retryTimer=setTimeout(connectLayout,RETRY_MS);
 }
}

// A layout saved elsewhere (another page, a move in the Hue app) shows on its own.
// The page asks every LAYOUT_POLL_MS while it is visible and idle: no save on its way,
// no drag, no open lamp card, calibration or typing, so nothing changes under the owner.
let layoutTimer,layoutAsking=false;
function layoutIdle(){return serverReady&&!saving&&!pendingLayout&&!drag&&!menuOpen&&!cal&&!roomEditing&&!document.hidden&&!document.activeElement?.matches?.('input,textarea,select')}
async function followLayout(){
 clearTimeout(layoutTimer);
 if(document.hidden)return;
 if(layoutIdle()&&!layoutAsking){
  // An answer counts only if the page's layout did not change while it was on its way.
  layoutAsking=true;const generation=roomGeneration,asked=revision;
  try{
   const response=await fetch(layoutUrl(),{cache:'no-store'});
   const fresh=response.ok?await response.json():null;
   if(fresh?.layout&&fresh.revision!==revision&&asked===revision&&generation===roomGeneration&&layoutIdle()&&fromLayout(fresh.layout))reconcile(fresh);
   // A name changed in Apple Home or the Hue app shows with the layout.
   if(generation===roomGeneration&&layoutIdle())await refreshNames();
  }catch{}finally{layoutAsking=false}
 }
 clearTimeout(layoutTimer);
 if(!document.hidden)layoutTimer=setTimeout(followLayout,LAYOUT_POLL_MS);
}
document.addEventListener('visibilitychange',followLayout);

// -------------------------------------------------------------- live poll --
// A device row is connected while the core lists its light; an unreachable core keeps
// the last known state.
function applyEnrollment(){
 const list=liveSnapshot?.connected===true&&Array.isArray(liveSnapshot.lights)?liveSnapshot.lights:null;
 if(!list)return;
 enrollmentKnown=true;
 const next=new Map(list.filter(r=>r&&typeof r.id==='string'&&['govee','hue'].includes(r.provider)).map(r=>[r.id,r]));
 let changed=false;
 for(const l of lamps)if(linkable(l.id)){const unbound=!next.has(l.id);if(l.unbound!==unbound){l.unbound=unbound;changed=true}}
 enrolled=next;
 if(changed&&!drag){render();paintPanel()}
 settleLinks();connectUnbound();
}
function expireLive(){liveSnapshot=null;liveAt=-Infinity;paintLive()}
function watchLive(){
 clearTimeout(liveWatchdog);
 if(document.hidden)return;
 paintPower();
 const remaining=LIVE_FRESH_MS-(performance.now()-liveAt);
 if(remaining>0)liveWatchdog=setTimeout(watchLive,remaining);
}
async function refreshLive(){
 if(document.hidden||liveRequest)return;
 const generation=++liveGeneration,controller=new AbortController();
 let rejectCancelled;
 const cancelled=new Promise((_,reject)=>{rejectCancelled=reject;});
 const request={controller,cancel:()=>{controller.abort();rejectCancelled(new Error('live status cancelled'));}};
 liveRequest=request;
 const deadline=setTimeout(request.cancel,LIVE_DEADLINE_MS);
 try{
  const snapshot=await Promise.race([fetch('/api/live',{signal:controller.signal,cache:'no-store'}).then(async response=>{if(!response.ok)throw new Error('live status unavailable');return response.json();}),cancelled]);
  if(generation!==liveGeneration||document.hidden)return;
  liveSnapshot=snapshot&&typeof snapshot==='object'?snapshot:null;liveAt=performance.now();applyEnrollment();noticeLightChanges();watchLive();
 }catch{if(generation===liveGeneration)expireLive();}
 finally{
  clearTimeout(deadline);
  if(liveRequest===request)liveRequest=null;
  if(generation===liveGeneration&&!document.hidden)liveTimer=setTimeout(refreshLive,LIVE_POLL_MS);
 }
}
document.addEventListener('visibilitychange',()=>{
 ++liveGeneration;clearTimeout(liveTimer);clearTimeout(liveWatchdog);
 liveRequest?.cancel();liveRequest=null;expireLive();
 if(!document.hidden){watchLive();refreshLive();}
});

// ----------------------------------------------------------------- hover --
let hoverKey=null;
function hoverAnchor(key){
 if(key==='box'){const p=camera.at(boxX(),deskTop()+BOX_H,boxDepth());return {x:p.x,y:p.y-17*p.k,name:'Sync Box'}}
 const c=cabinetOf(key);if(c){const p=camera.at(c.x,c.height,c.depth??0);return {x:p.x,y:p.y-23,name:CABINET.name}}
 if(key==='desk'){if(!environment.desk)return null;const p=camera.at(environment.deskX??0,environment.height,environment.deskDepth??0);return {x:p.x,y:p.y-23,name:'Desk'}}
 if(key==='monitor'){if(!environment.display)return null;const g=sceneGeometry();return {x:g.cx,y:g.cy-g.mh/2-41,name:'Display'}}
 if(key==='zone'){const P=zonePoints();if(!P)return null;const {x:rx,half}=zoneRef();return {x:(500+P[0].x*3.3+500+(rx-half)*3.3)/2,y:740-P[0].h*3.3-23,name:'Fade zone'}}
 const l=lamps.find(l=>l.id===key&&l.enabled!==false);if(!l)return null;const f=lampFrame(l);return {x:f.x,y:f.top-17,name:l.name};
}
function showHover(key){
 const stage=$('#stage');stage.querySelector('#hover-tag')?.remove();hoverKey=key;
 if(!key||key===selected||drag)return;
 const a=hoverAnchor(key);if(!a)return;
 const g=document.createElementNS('http://www.w3.org/2000/svg','g');g.id='hover-tag';g.setAttribute('pointer-events','none');
 g.innerHTML=tagSvg(a.x,a.y,a.name,'',0);stage.append(g);
}

// -------------------------------------------------------------- tooltips --
// Tooltips only on icon-only controls; they never repeat visible text.
let tooltipTarget=null,tooltipTimer=null;
function repeatsText(node,label){
 if(!label)return false;if(node.closest('#object-menu'))return true;
 const words=t=>String(t).toLowerCase().match(/[a-z]+|[0-9]+%?/g)||[],shown=new Set(words(node.textContent));if(!shown.size)return false;
 const said=words(label).filter(w=>!['the','to','a','of','from','in','·'].includes(w));return said.length>0&&said.filter(w=>shown.has(w)).length/said.length>=.5;
}
function tooltipLabelText(node){
 const native=node.getAttribute('title');if(native){node.dataset.originalTitle=native;node.removeAttribute('title')}
 if(node.classList.contains('lp-row'))return '';
 if(node.id==='sync-status')return cornerStatus().detail;
 // Every control in the box card and in the first setup says what it does in its own words.
 if(node.closest('#box-card,#setup'))return '';
 if(node.classList.contains('health-badge'))return node.dataset.tooltip;
 if(node.id==='undo')return node.disabled?'Nothing to undo':'Undo · ⌘Z';
 if(node.id==='redo')return node.disabled?'Nothing to redo':'Redo · ⇧⌘Z';
 if(node.id==='list-toggle')return 'All objects';
 if(node.dataset.bridge==='press')return BRIDGE_HINT;
 if(node.dataset.ah==='new')return 'Apple Home gets the lamps again, without their rooms and scenes';
 if(node.closest('#bridge-card'))return '';
 if(node.id==='bridge-toggle')return bridgeOpen?'':(bridgeLeft()?'Link button pressed':'Press the link button for the Hue app or a Sync Box')+(appleHomeNeedsAction()?' · Apple Home needs setup':'');
 if(node.dataset.lamp)return '';
 if(node.closest('#stage')&&(['zone','desk','monitor','box'].includes(node.dataset.select)||isCabinet(node.dataset.select)))return '';
 return node.dataset.originalTitle||node.getAttribute('aria-label')||node.textContent.trim().replace(/\s+/g,' ');
}
function tooltipLabel(node){const label=tooltipLabelText(node);return repeatsText(node,label)?'':label}
function annotateTooltips(){
 document.querySelectorAll('#app button,#app [role="button"],#app [title],#app [data-tooltip]').forEach(node=>{
  const label=tooltipLabel(node);if(label&&node.dataset.tooltip!==label)node.dataset.tooltip=label;
  else if(!label&&node.dataset.tooltip!==undefined)delete node.dataset.tooltip;
 });
 if(tooltipTarget&&!tooltipTarget.isConnected)hideTooltip();else if(tooltipTarget&&!$('#ui-tooltip').hidden&&$('#ui-tooltip').textContent!==tooltipTarget.dataset.tooltip)revealTooltip(tooltipTarget);
}
function hideTooltip(){
 clearTimeout(tooltipTimer);tooltipTimer=null;const tip=$('#ui-tooltip');tip.hidden=true;tip.classList.remove('visible');
 if(tooltipTarget){const ids=(tooltipTarget.getAttribute('aria-describedby')||'').split(/\s+/).filter(id=>id&&id!=='ui-tooltip');if(ids.length)tooltipTarget.setAttribute('aria-describedby',ids.join(' '));else tooltipTarget.removeAttribute('aria-describedby')}
 tooltipTarget=null;
}
function revealTooltip(node){
 if(!node.isConnected||!node.getClientRects().length)return;
 const tip=$('#ui-tooltip'),label=tooltipLabel(node);if(!label)return;
 tip.textContent=label;tip.hidden=false;tip.classList.remove('visible');
 const box=node.getBoundingClientRect(),size=tip.getBoundingClientRect();
 let x=box.left+box.width/2-size.width/2,y=box.top-size.height-10;
 if(y<8)y=box.bottom+10;
 x=Math.max(8,Math.min(innerWidth-size.width-8,x));y=Math.max(8,Math.min(innerHeight-size.height-8,y));
 tip.style.left=x+'px';tip.style.top=y+'px';
 const ids=new Set((node.getAttribute('aria-describedby')||'').split(/\s+/).filter(Boolean));ids.add('ui-tooltip');node.setAttribute('aria-describedby',[...ids].join(' '));
 tip.classList.add('visible');
}
function queueTooltip(node,immediate=false){
 if(!node||!node.dataset.tooltip){hideTooltip();return}
 if(tooltipTarget===node)return;
 hideTooltip();tooltipTarget=node;
 tooltipTimer=setTimeout(()=>{if(tooltipTarget===node)revealTooltip(node)},immediate?0:180);
}

// ---------------------------------------------------------------- events --
const stage=$('#stage');
// A script focus after a press would draw the keyboard frame round the room; Tab brings it back.
window.addEventListener('keydown',e=>{if(e.key==='Tab')stage.classList.remove('pointer-focus')},true);
// A light is pressed on its drawing or on its X-ray ghost.
const LAMP_NODES='[data-lamp],[data-ghost]';
function lampIdOf(target){const n=target?.closest?.(LAMP_NODES);return n?n.dataset.lamp||n.dataset.ghost:undefined}
// The ghosts lie over every object, so a press on a ghost goes to what is drawn on top at
// that point: a light in front of what hides the ghost takes it; where furniture alone
// covers the ghost, the ghost's light does. (A strip that wraps the display is pressed on
// its own outline, so it never takes a ghost's press.)
function frontLamp(id,{x,y}){
 let top=id;
 for(const item of sceneItems()){
  if(item.lamp){
   const l=lamps.find(l=>l.id===item.lamp);if(!l||l.form==='strip')continue;
   const f=lampFrame(l);if(x>=f.left&&x<=f.right&&y>=f.top&&y<=f.bottom)top=l.id;
  }else if(item.cover?.().some(q=>insidePolygon([x,y],q)))top=id;
 }
 return top;
}
function pressedLamp(e){const n=e.target?.closest?.(LAMP_NODES);return !n?undefined:n.dataset.lamp||frontLamp(n.dataset.ghost,point(e))}
document.addEventListener('pointerdown',e=>{skipClick=false;press={empty:false,lamp:pressedLamp(e),before:press.lamp}},true);
// The release of a pressed light redraws it, and Chromium then sends no click and no double
// click. The mousedown before the release still carries the click count, which also counts a
// press beside the light: both presses must be on the same one.
stage.addEventListener('mousedown',e=>{press.double=!e.button&&e.detail===2&&press.before===press.lamp});
stage.addEventListener('click',e=>{
 const mark=e.target.closest('.health-badge.switch-on');
 if(!mark||(e.button??0)!==0)return;
 e.stopPropagation();
 const l=lamps.find(l=>l.id===lampIdOf(mark));
 if(l)switchPower(l,true);
},true);
document.addEventListener('click',e=>{
 if(skipClick){skipClick=false;return}
 const b=e.target.closest('[data-select]');if(b&&b.closest('#stage')){select(b.dataset.select);return}
});
stage.addEventListener('pointerdown',event=>{
 if(!pendingDevice)return;
 event.preventDefault();event.stopImmediatePropagation();skipClick=true;placeDevice(pendingDevice,placementPosition(event));
},true);
stage.addEventListener('pointerdown',()=>showHover(null),true);
// Two fingers pinch the room around their middle. A press that becomes a pinch moves no object.
const touchPair=()=>{const [a,b]=[...touches.values()];return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,d:Math.hypot(a.x-b.x,a.y-b.y)||1}};
stage.addEventListener('pointerdown',e=>{
 if(e.pointerType!=='touch')return;
 touches.set(e.pointerId,{x:e.clientX,y:e.clientY});
 if(touches.size!==2||!stageView)return;
 e.preventDefault();e.stopImmediatePropagation();skipClick=true;
 if(pan){pan=null;$('#app').classList.remove('panning')}
 if(drag){const before=drag.before;drag=null;restore(before);endDragView()}
 viewRun=null;pinch=touchPair();stage.setPointerCapture?.(e.pointerId);
},true);
stage.addEventListener('pointermove',e=>{
 if(!touches.has(e.pointerId))return;
 touches.set(e.pointerId,{x:e.clientX,y:e.clientY});
 if(!pinch||touches.size<2)return;
 e.stopImmediatePropagation();
 const next=touchPair();
 zoomAt(point({clientX:pinch.x,clientY:pinch.y}),stageView.z*next.d/pinch.d);
 const u=stageUnit();setView({...stageView,cx:stageView.cx-(next.x-pinch.x)*u,cy:stageView.cy-(next.y-pinch.y)*u});
 pinch=next;
},true);
const dropTouch=e=>{touches.delete(e.pointerId);if(pinch&&touches.size<2)pinch=null};
document.addEventListener('pointerup',dropTouch,true);document.addEventListener('pointercancel',dropTouch,true);
// The wheel and a trackpad pinch (ctrl + wheel) zoom around the pointer; a two-finger
// trackpad scroll pans. Browsers do not tell the device, so the first step of a gesture
// (after a pause, or when ctrl changes) decides for all of it: a mouse step is in lines,
// or whole pixels, vertical only and at least MOUSE_STEP_PX (a high-resolution mouse
// sends 60); a trackpad scroll starts with small steps, and keeps panning when they grow.
const WHEEL_GAP_MS=200,MOUSE_STEP_PX=50;
let wheelGesture=null;
stage.addEventListener('wheel',e=>{
 if(!stageView||cal||editingLabel)return;
 e.preventDefault();if(drag||pinch)return;viewRun=null;
 const line=e.deltaMode===1,dy=(e.deltaY||0)*(line?16:1),dx=(e.deltaX||0)*(line?16:1),now=performance.now();
 if(!wheelGesture||now-wheelGesture.at>WHEEL_GAP_MS||wheelGesture.ctrl!==e.ctrlKey)
  wheelGesture={ctrl:e.ctrlKey,mouse:line||!e.ctrlKey&&dx===0&&Math.abs(dy)>=MOUSE_STEP_PX&&Number.isInteger(dy)};
 wheelGesture.at=now;
 const mouse=wheelGesture.mouse&&dy!==0;
 if(e.ctrlKey||mouse){zoomAt(point(e),stageView.z*Math.exp(-dy*(e.ctrlKey?.012:.0015)));return}
 const u=stageUnit();setView({...stageView,cx:stageView.cx+dx*u,cy:stageView.cy+dy*u});
},{passive:false});
stage.addEventListener('pointerdown',e=>{
 // The power mark of an off lamp is a button: its press neither selects nor drags the
 // lamp, and its click (below) switches the lamp on.
 if(e.target.closest('.health-badge.off')){e.preventDefault();e.stopPropagation();return}
 const action=e.target.closest('[data-chip-action]'),label=e.target.closest('[data-edit]');
 if(action||label){e.preventDefault();skipClick=true;if(label){closeObjectMenu();startLabelEdit(label)}else if(action.dataset.chipAction==='auto'){resetZone()}else if(action.dataset.chipAction==='fade'){toggleFade()}else openObjectMenu(action);return}
 if(e.target.closest('.obj-chip')){e.preventDefault();skipClick=true;return}
 const grip=e.target.closest('[data-handle]');
 // The lamp card stays open until its chip or Esc closes it: a stray click must not lose
 // a setting. Another lamp takes the card over, except during a calibration.
 if(menuOpen&&!grip&&!keepsCard(e)){e.preventDefault();skipClick=true;if(!lampIdOf(e.target)&&!e.target.closest('[data-select]'))startPan(e,false);return}
 if(grip){e.preventDefault();skipClick=true;drag={handle:grip.dataset.handle,before:snapshot(),moved:false};roomBox();$('#app').classList.add('is-dragging');stage.setPointerCapture(e.pointerId);return}
 const node=e.target.closest(LAMP_NODES)||e.target.closest('[data-select="monitor"],[data-select="box"],[data-select="desk"],.cabinet-group');
 if(!node){if(e.target.closest('[data-select]'))return;startPan(e,true);return}
 const card=boxCard==='info';
 selected=node.dataset.select||press.lamp;
 const l=movableFixture();if(!l)return;
 drag={start:point(e),...dragFrame(l),x:l.x,d:depthOf(l),h:l.h,before:snapshot(),moved:false,card};roomBox();$('#app').classList.add('is-dragging');stage.setPointerCapture(e.pointerId);renderInspector();renderList();
 stage.querySelectorAll('[data-lamp],[data-ghost],[data-select="monitor"],[data-select="box"],[data-select="desk"],.cabinet-group').forEach(n=>n.classList.toggle('chosen',(n.dataset.lamp||n.dataset.ghost)===selected||n.dataset.select===selected));
 moveLightMark();
});
// How a dragged thing follows the pointer. A light and a piece move on the
// horizontal plane through their base (a light's foot or middle, a piece's top), keeping their height: the base point under the pointer when the drag began stays
// under it. The display and the Sync Box move in the wall plane at their depth. The strip
// that wraps the monitor stays with the screen.
const PLANE_TOP=EYE_HEIGHT_CM-60;
function dragFrame(l){
 if(followsMonitor(l))return {fixed:true};
 if(!movesInDepth(l))return {plane:null};
 if(isPiece(l))return {plane:l.height,base:camera.at(l.x,l.height,pieceFront(l)),reach:pieceFront(l)-pieceBack(l)};
 const plane=clamp(l.h,0,PLANE_TOP);return {plane,base:camera.at(l.x,plane,l.d??0),reach:0};
}
function keepsCard(e){
 const id=lampIdOf(e.target);
 if(id===selected||e.target.closest('[data-select]')?.dataset.select===selected)return true;
 if(!id||cal||!lamps.some(l=>l.id===id))return false;
 selected=id;render();refreshCard();return false;
}
stage.addEventListener('pointermove',e=>{
 if(pan&&e.pointerId===pan.id){movePan(e);return}
 if(!drag)return;if(drag.handle){dragHandle(drag.handle,point(e));placeOpenMenu();return}
 if(drag.fixed)return;
 const l=movableFixture();if(!l)return;const p=point(e),place=()=>[l.x,l.h,depthOf(l)].join(),old=place();
 let move;
 if(drag.plane===null){
  // Left-right and up-down at the object's depth: it follows the pointer where it is drawn.
  const k=camera.scale(depthOf(l));
  move=()=>{l.x=drag.x+(p.x-drag.start.x)/3.3/k;l.h=drag.h-(p.y-drag.start.y)/3.3/k;clampMovable(l)};
 }else{
  // Between the horizon and the wall the plane reads a negative depth: the clamp keeps it in the room.
  const q=camera.plane(drag.base.x+p.x-drag.start.x,drag.base.y+p.y-drag.start.y,drag.plane);
  move=()=>{l.x=q.x;setDepth(l,q.d-drag.reach);if(!isPiece(l))l.h=drag.h;clampMovable(l)};
 }
 // The seat stays where it was relative to the display.
 if(selected==='monitor')drag.follow??=seatStart();
 if(isPiece(l))keepRiders(()=>l,move);else move();
 if(selected==='monitor')seatFollow(drag.follow);
 if(place()===old)return;
 drag.moved=place()!==[drag.x,drag.h,drag.d].join();
 renderScene();refreshHandles();renderInspector();placeOpenMenu();
});
stage.addEventListener('pointerup',e=>{
 if(pan&&e.pointerId===pan.id){endPan(true);return}
 if(!drag)return;const {before,card,moved,handle}=drag,clicked=!moved&&selected==='box',double=press.double&&!moved&&!handle;drag=null;
 if(clicked){if(card)closeBoxCard();else openBoxCard(['ready','offline'].includes(box.state)?'info':'connect')}recordChange(before);endDragView();render();stage.querySelector(selectionFocus())?.focus({preventScroll:true});
 if(double)openLampCard(press.lamp);
 if(moved)press.lamp=undefined;
});
stage.addEventListener('pointercancel',e=>{if(pan&&e.pointerId===pan.id)endPan(false);if(drag){const before=drag.before;drag=null;restore(before)}endDragView()});
stage.addEventListener('keydown',e=>{
 if(zoomKey(e))return;
 const id=e.target.dataset.lamp||(e.target.dataset.select==='monitor'?'monitor':e.target.dataset.select);
 if(e.key==='Enter'||e.key===' '){e.preventDefault();if(id)select(id);if(id==='box')openBoxCard(['ready','offline'].includes(box.state)?'info':'connect');return}
 if(!e.key.startsWith('Arrow')||!id||id==='zone')return;
 e.preventDefault();selected=id;const l=movableFixture();if(!l)return;const before=snapshot();
 // Shift with up or down moves in depth: down away from the wall, up toward it. A table lamp
 // steps up or down to the next top under it, at that top's exact height; a piece moves
 // along the floor only; the strip that wraps the monitor stays with the screen.
 const up=e.key==='ArrowUp',down=e.key==='ArrowDown',deep=e.shiftKey&&(up||down);
 const move=()=>{
  if(followsMonitor(l)||deep&&!movesInDepth(l))return;
  if(deep){setDepth(l,depthOf(l)+(down?STEP:-STEP));clampMovable(l);return}
  if(onSurface(l)&&(up||down)){
   let next=l.h;
   for(const t of [0,...[deskPiece(),...(environment.cabinets??[])].filter(p=>covers(p,l.x,l.d)).map(p=>p.height)])if(up?t>l.h&&(next===l.h||t<next):t<l.h&&(next===l.h||t>next))next=t;
   l.h=next;return;
  }
  if(e.key==='ArrowLeft')l.x-=5;if(e.key==='ArrowRight')l.x+=5;
  if(!isPiece(l)){if(up)l.h+=5;if(down)l.h-=5}clampMovable(l)};
 const follow=selected==='monitor'?seatStart():null;
 if(isPiece(l))keepRiders(()=>l,move);else move();
 seatFollow(follow);recordChange(before);render();stage.querySelector(selectionFocus())?.focus({preventScroll:true});
});
stage.addEventListener('pointermove',event=>{if(pendingDevice)paintPlacementGhost(placementPosition(event))});
stage.addEventListener('pointermove',e=>{
 if(drag||pan||pinch){if(hoverKey)showHover(null);return}
 const node=e.target.closest('#stage [data-lamp],#stage [data-ghost],#stage [data-select]');
 const key=node?(node.dataset.ghost?pressedLamp(e):node.dataset.lamp||node.dataset.select):null;
 if(key!==hoverKey||(key&&!stage.querySelector('#hover-tag')&&key!==selected))showHover(key);
});
stage.addEventListener('pointerleave',()=>showHover(null));
document.addEventListener('keydown',e=>{
 const typing=['INPUT','TEXTAREA'].includes(document.activeElement?.tagName);
 if(['Delete','Backspace'].includes(e.key)&&!typing&&(selected in FURNITURE||selected==='box'||isCabinet(selected)||lamps.some(l=>l.id===selected))){e.preventDefault();closeObjectMenu();askRemove(selected);return}
 if(e.key==='Escape'&&menuOpen){closeObjectMenu();return}
 if(e.key==='Escape'){if(drag){restore(drag.before);drag=null;endDragView()}else deselect()}
 if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='z'&&!typing){e.preventDefault();e.shiftKey?redo():undo()}
});
window.addEventListener('keydown',event=>{
 if(event.key==='Escape'&&pendingDevice){event.preventDefault();event.stopImmediatePropagation();cancelPlacement()}
},true);
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&confirmRemove){e.preventDefault();e.stopImmediatePropagation();confirmRemove=null;paintPanel();return}
 if(e.key==='Escape'&&typeAsk&&panelKind){e.preventDefault();e.stopImmediatePropagation();typeAsk=null;paintPanel();return}
 if(e.key==='Escape'&&panelKind){e.preventDefault();e.stopImmediatePropagation();closePanel()}
},true);
document.addEventListener('pointerdown',e=>{if(panelKind&&!e.target.closest('#lamp-panel,#list-toggle'))closePanel()},true);
$('#object-menu').addEventListener('click',e=>{const b=e.target.closest('[data-menu]');if(!b||b.disabled)return;e.stopPropagation();menuAction(b.dataset.menu)});
const panel=$('#lamp-panel');
// The backup picker lives outside the Bridge card, which repaints while the owner chooses.
$('#ah-file').addEventListener('change',e=>{const file=e.target.files?.[0];e.target.value='';appleHomeMove(file)});
panel.addEventListener('click',e=>{
 if(e.target.closest('[data-close]')){e.stopPropagation();closePanel();return}
 if(boxRoomClick(e))return;
 const rm=e.target.closest('[data-remove]');if(rm){e.stopPropagation();askRemove(rm.dataset.remove);return}
 const furnish=e.target.closest('[data-furniture-add]');if(furnish){e.stopPropagation();addFurniture(furnish.dataset.furnitureAdd);return}
 if(e.target.closest('[data-remove-cancel]')){e.stopPropagation();const id=confirmRemove;confirmRemove=null;paintPanel();panel.querySelector('[data-list-lamp="'+id+'"]')?.focus();return}
 const ok=e.target.closest('[data-remove-ok]');if(ok){e.stopPropagation();confirmRemove=null;removeLampById(ok.dataset.removeOk);return}
 const back=e.target.closest('[data-restore]');if(back){e.stopPropagation();restoreLamp(back.dataset.restore);return}
 const add=e.target.closest('[data-place]');if(add){e.stopPropagation();beginPlacement(add.dataset.place);return}
 if(e.target.closest('[data-type-back]')){e.stopPropagation();const id=typeAsk?.id;typeAsk=null;paintPanel();panel.querySelector('[data-place="'+CSS.escape(id??'')+'"]')?.focus({preventScroll:true});return}
 const pick=e.target.closest('[data-type-pick]');if(pick){e.stopPropagation();if(typeAsk)beginPlacement(typeAsk.id,pick.dataset.typePick);return}
 const row=e.target.closest('[data-list-lamp]');if(row){e.stopPropagation();select(row.dataset.listLamp);paintPanel()}
});
panel.addEventListener('mouseover',e=>{const row=e.target.closest('[data-list-lamp]');markLamp(row?.dataset.listLamp)});
panel.addEventListener('mouseleave',()=>markLamp(null));
panel.addEventListener('keydown',e=>{const row=e.target.closest('[data-list-lamp]');if(row&&e.target===row&&(e.key==='Enter'||e.key===' ')){e.preventDefault();select(row.dataset.listLamp);paintPanel()}if(row&&e.target===row&&['Delete','Backspace'].includes(e.key)){e.preventDefault();e.stopPropagation();askRemove(row.dataset.listLamp)}});
$('#list-toggle').addEventListener('click',toggleList);
$('#zoom').addEventListener('click',e=>{const b=e.target.closest('[data-zoom]');if(b&&!b.disabled)zoomAction(b.dataset.zoom)});
$('#undo').addEventListener('click',undo);
$('#redo').addEventListener('click',redo);
$('#empty-add').addEventListener('click',e=>{e.stopPropagation();openAdd()});
$('#sync-status').addEventListener('click',()=>{const st=cornerStatus();if(st.lamp)select(st.lamp);else if(['ready','offline','unauthorized'].includes(box.state))boxCard==='info'?closeBoxCard():openBoxCard('info')});
new MutationObserver(annotateTooltips).observe($('#app'),{subtree:true,childList:true,attributes:true,attributeFilter:['title','aria-label','disabled','aria-pressed','aria-expanded','data-state','data-pairing','data-attention']});
document.addEventListener('pointermove',event=>{
 if(event.buttons||drag||pendingDevice){hideTooltip();return}
 const target=document.elementFromPoint(event.clientX,event.clientY)?.closest('[data-tooltip]');queueTooltip(target);
},true);
document.addEventListener('pointerleave',hideTooltip,true);
document.addEventListener('focusin',event=>queueTooltip(event.target.closest('[data-tooltip]'),true));
document.addEventListener('focusout',hideTooltip);
document.addEventListener('click',hideTooltip,true);
document.addEventListener('keydown',event=>{if(event.key==='Escape')hideTooltip()});
window.addEventListener('blur',hideTooltip);window.addEventListener('resize',hideTooltip);document.addEventListener('scroll',hideTooltip,true);

// ---------------------------------------------------------------- Sync Box --
// The server owns the box and its token. The page sees public states only:
// none, connecting, timeout, failed, ready, offline, unauthorized (unknown until the first answer).
// Everything about the box, messages included, happens inside the corner block.
const BOX_POLL_MS=3000,BOX_FAST_MS=1000,BOX_PAIR_S=60,BOX_RING=119.4,BOX_SAY_MS=4000;
const boxIcons={
 box:'<rect x="3" y="7" width="14" height="6.5" rx="1.6"/><path d="M6 10.2h.01M14 10.2h2"/>',
 bridge:'<rect x="3" y="10.5" width="14" height="6" rx="2"/><path d="M6.5 13.5h.01M7 7.8a4.2 4.2 0 0 1 6 0M4.8 5.4a7.5 7.5 0 0 1 10.4 0"/>',
 link:'<path d="M8.5 11.5l3-3M7 9l-1.8 1.8a2.6 2.6 0 0 0 3.7 3.7L10.7 13M13 11l1.8-1.8a2.6 2.6 0 0 0-3.7-3.7L9.3 7"/>',
 play:'<path d="M7 5.2v9.6L15 10z" fill="currentColor"/>',
 stop:'<rect x="6" y="6" width="8" height="8" rx="1.3" fill="currentColor"/>',
 check:'<path d="m5 10.5 3.2 3L15 6.5"/>',
 alert:'<circle cx="10" cy="10" r="7"/><path d="M10 6.5v4.2M10 13.4h.01"/>'};
const boxSvg=id=>'<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+boxIcons[id]+'</svg>';
let box={state:'unknown'},boxTimer=null,boxGeneration=0,boxBusy=null,boxCard=null,boxFound=null,boxForget=false,boxHtml='',boxTyped=false,boxAsk='',boxAddress='',boxError='',boxSaid=null,boxSayTimer=null;
const boxPairing=()=>box.state==='connecting'||box.state==='timeout'||box.state==='failed';
async function boxPost(action,body={}){
 try{const r=await fetch('/api/sync-box/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});return {status:r.status,body:await r.json().catch(()=>({}))}}
 catch{return {status:0,body:{}}}
}
function scheduleBox(){clearTimeout(boxTimer);if(!document.hidden)boxTimer=setTimeout(refreshBox,box.state==='connecting'?BOX_FAST_MS:BOX_POLL_MS)}
async function refreshBox(){
 clearTimeout(boxTimer);const generation=++boxGeneration;
 let next={state:'unknown'};
 try{const r=await fetch('/api/sync-box',{cache:'no-store'});if(r.ok)next=await r.json()}catch{}
 if(generation!==boxGeneration)return;
 setBox(next);scheduleBox();
}
// An action answer is newer than any poll still on its way.
function applyBox(next){++boxGeneration;if(next&&typeof next.state==='string')setBox(next);scheduleBox()}
function setBox(next){
 const was=box.state,wasSyncing=box.syncing===true,wasRecovery=box.recovery;box=next&&typeof next.state==='string'?next:{state:'unknown'};
 // Sync that starts while this page watches gets time for its first frames.
 if(box.syncing===true&&!wasSyncing&&was!=='unknown')markSyncStart();
 if(box.syncing!==true&&box.changing!==true&&boxBusy!==true)syncStartedAt=null;
 // Sync that ends without a Stop from Light Studio (the box gave up, or the Hue app) is news.
 if(wasSyncing&&box.state==='ready'&&box.syncing===false&&boxBusy===null&&box.changing==null&&!box.recovery&&!wasRecovery)boxSay('Sync stopped on the Sync Box','bad');
 if(box.recovery==='failed'&&wasRecovery!=='failed')boxSay('Sync did not come back. Stop and start it again','bad');
 if(was==='connecting'&&box.state==='ready'){closeBoxCard(false);boxSay('Connected','ok')}
 paintBox();if(was!==box.state&&panelKind)paintPanel();
 $('#stage [data-select="box"]')?.setAttribute('data-led',boxLed());
}
// A short line inside the corner block; it replaces the page toast for the box.
function boxSay(text,kind='ok'){
 clearTimeout(boxSayTimer);boxSaid={text,kind};paintBox();
 boxSayTimer=setTimeout(()=>{boxSaid=null;paintBox()},BOX_SAY_MS);
}
function boxAction(action,label,icon,kind=''){return '<button type="button" class="box-action'+(kind?' '+kind:'')+'" data-box="'+action+'">'+boxSvg(icon)+'<span>'+label+'</span></button>'}
// The one action beside the status; while the box switches, the action it is
// switching away from stays visible but disabled.
function boxBar(){
 const s=box.state;
 if(s==='none')return boxAction('connect','Connect Sync Box','link','box-connect');
 if(s==='unauthorized')return boxAction('connect','Reconnect','link','box-connect');
 if(s!=='ready')return '';
 const busy=boxBusy??box.changing??null,on=busy===null?box.syncing:!busy;
 // A light change holds Sync stopped and starts it again after the change.
 if(!on&&busy===null&&changeHoldsSync())return boxAction('toggle','Sync starts after the change','play','box-start').replace('<button ','<button disabled ');
 const html=on?boxAction('toggle','Stop Sync','stop','box-stop'):boxAction('toggle','Start Sync','play','box-start');
 return busy===null?html:html.replace('<button ','<button disabled ');
}
function paintBox(){
 const el=$('#sync-box');if(!el)return;paintStatus();
 const html=boxBar(),act=el.querySelector('.box-act'),said=el.querySelector('.box-said');
 el.classList.toggle('open',!!boxCard);
 if(html!==boxHtml){boxHtml=html;act.innerHTML=html}
 act.hidden=!html;
 $('#sync-status').setAttribute('aria-expanded',String(boxCard==='info'));
 act.querySelector('[data-box="connect"]')?.setAttribute('aria-expanded',String(boxCard==='connect'));
 const text=boxSaid?boxSvg(boxSaid.kind==='ok'?'check':'alert')+'<span>'+esc(boxSaid.text)+'</span>':'';
 said.hidden=!text;said.dataset.kind=boxSaid?.kind||'';if(said.innerHTML!==text)said.innerHTML=text;
 paintBoxCard();
 followSync();
 paintSetup();
}
function boxRing(left){const share=Math.max(0,Math.min(1,left/BOX_PAIR_S));return '<div class="box-ring"><svg viewBox="0 0 44 44" aria-hidden="true"><circle class="box-track" cx="22" cy="22" r="19"/><circle class="box-arc" cx="22" cy="22" r="19" style="stroke-dashoffset:'+(BOX_RING*(1-share)).toFixed(1)+'"/></svg><b>'+left+'</b></div>'}
function boxStep(n,state,title,body=''){return '<li class="box-step '+state+'"><i>'+(state==='done'?boxSvg('check'):n)+'</i><div><b>'+title+'</b>'+body+'</div></li>'}
function boxCardHtml(){
 if(boxCard==='info'){
  return '<div class="box-info">'+boxSvg('box')+'<div><b>'+esc(box.name||'Sync Box')+'</b><span>'+esc(box.ip||'')+'</span></div></div>'
   +'<div class="card-list card-end">'+(boxForget
    ?confirmHtml({text:'Forget this Sync Box?',cancel:{'data-box':'forget-cancel'},ok:{'data-box':'forget-yes'},okLabel:'Forget'})
    :'<button class="card-row danger" data-box="forget">'+iconSvg('remove')+'<span>Forget Sync Box</span></button>')+'</div>';
 }
 const error=boxError?'<p class="note bad" role="alert">'+boxSvg('alert')+'<span>'+esc(boxError)+'</span></p>':'';
 let first,second;
 if(boxPairing()){
  first=boxStep(1,'done','Choose your Sync Box','<span>'+esc(box.name+' · '+box.ip)+'</span>');
  second=box.state==='connecting'
   ?boxStep(2,'active','Hold the button on the box','<div class="box-hold">'+boxRing(box.remaining??BOX_PAIR_S)+'<span>Press and hold it for about 3 seconds, until its light blinks green.</span></div>')
   :boxStep(2,'active','Hold the button on the box','<p class="note bad" role="alert">'+boxSvg('alert')+'<span>'+(box.state==='failed'?'Light Studio could not save the connection.':'The button was not held in time.')+'</span></p>'+btn('Try again',{'data-box':'retry'}));
 }else{
  const rows=(boxFound||[]).map(b=>'<button class="card-row" data-box-ip="'+esc(b.ip)+'">'+boxSvg('box')+'<span>'+esc(b.name)+'</span><em>'+esc(b.ip)+'</em>'+iconSvg('next')+'</button>').join('');
  const hint=boxFound===null?'Looking on this network…':boxFound.length?'Found on this network:':'None found. Enter its IP address:';
  first=boxStep(1,'active','Choose your Sync Box','<span>'+hint+'</span>'+(rows?'<div class="card-list">'+rows+'</div>':'')
   +'<div class="box-address">'+ipField({id:'box-ip',placeholder:boxFound?.length?'Or an IP address':'IP address','aria-label':'Sync Box IP address',value:boxAddress})+btn('Connect',{'data-box':'address'},'primary')+'</div>'+error);
  second=boxStep(2,'todo','Hold the button on the box');
 }
 return '<ol class="box-steps">'+first+second+'</ol><div class="card-foot"><span class="card-gap"></span>'+btn('Cancel',{'data-box':'close'})+'</div>';
}
function paintBoxCard(){
 const card=$('#box-card');if(!card)return;
 if(boxCard==='info'&&!['ready','offline','unauthorized'].includes(box.state)){boxCard=null;boxForget=false}
 card.hidden=!boxCard;$('#sync-box').classList.toggle('open',!!boxCard);
 if(!boxCard){if(card.innerHTML)card.innerHTML='';return}
 const focused=document.activeElement?.id==='box-ip';
 const html=boxCardHtml();if(card.innerHTML!==html){card.innerHTML=html;if(focused)card.querySelector('#box-ip')?.focus()}
}
function openBoxCard(kind){
 boxCard=kind;boxForget=false;boxError='';
 if(kind==='connect'&&!boxPairing()){boxFound=null;findBoxes()}
 paintBox();
 const card=$('#box-card');card.classList.remove('opening');void card.offsetWidth;card.classList.add('opening');
 (card.querySelector('#box-ip')||card.querySelector('button'))?.focus();
}
function closeBoxCard(cancelPairing=true){
 if(!boxCard)return;
 if(cancelPairing&&boxPairing())boxPost('cancel').then(r=>applyBox(r.body));
 boxCard=null;boxForget=false;boxError='';paintBox();
}
async function findBoxes(){
 const r=await boxPost('find');if(boxCard!=='connect'&&!setup)return;
 boxFound=r.status===200&&Array.isArray(r.body.boxes)?r.body.boxes:[];paintBox();
}
async function pairBox(ip){
 boxError='';paintBox();
 if(setup&&!await setupBoxRoom())return;
 boxAsk='';
 const r=await boxPost('pair',{ip});
 if(r.status===200)return applyBox(r.body);
 boxError=r.status===400?'Enter an address on this network, like 192.168.1.20.':'No Sync Box answered at '+ip+'.';
 paintBox();
}
// In the first setup the owner first says they go to the box, as with the Hue bridge.
function chooseBox(ip){if(setup){boxAsk=ip;paintSetup()}else pairBox(ip)}
function submitAddress(){boxAddress=$('#box-ip').value.trim();if(boxAddress)chooseBox(boxAddress)}
const changeHoldsSync=()=>liveSnapshot?.light_changes?.sync_paused===true;
async function toggleSync(){
 if(box.state!=='ready'||boxBusy!==null)return;
 const active=!box.syncing;if(active&&changeHoldsSync())return;
 boxBusy=active;if(active)markSyncStart();paintBox();
 const r=await boxPost('sync',{active});boxBusy=null;
 applyBox(r.body);
 if(r.status===409&&r.body?.reason==='light_change'){syncStartedAt=null;paintBox();boxSay('Sync starts after the change','bad')}
 // A Stop that waits for the worker's own Sync command can be tried again at once.
 else if(r.status===503&&r.body?.error==='sync command busy')boxSay('Sync Box is busy · try again','bad');
 else if(r.status!==200&&r.body?.state==='ready')boxSay('The Sync Box did not respond','bad');
}
function boxClick(e){
 if(roomPending())return;
 const ip=e.target.closest('[data-box-ip]');if(ip){chooseBox(ip.dataset.boxIp);return}
 const b=e.target.closest('[data-box]');if(!b||b.disabled)return;
 const id=b.dataset.box;
 if(id==='connect')boxCard==='connect'?closeBoxCard():openBoxCard('connect');
 else if(id==='toggle')toggleSync();
 else if(id==='close')closeBoxCard();
 else if(id==='retry')pairBox(box.ip);
 else if(id==='go')pairBox(boxAsk);
 else if(id==='address')submitAddress();
 else if(id==='type'){boxTyped=true;paintBox();$('#box-ip')?.focus()}
 else if(id==='cancel')boxPost('cancel').then(r=>applyBox(r.body));
 else if(id==='forget'){boxForget=true;paintBox();$('#box-card [data-box="forget-yes"]')?.focus()}
 else if(id==='forget-cancel'){boxForget=false;paintBox()}
 else if(id==='forget-yes'){closeBoxCard(false);boxPost('forget').then(r=>{applyBox(r.body);if(r.status===200)boxSay('Sync Box forgotten','ok')})}
}
$('#sync-box').addEventListener('click',boxClick);
for(const id of ['#sync-box','#setup']){
 $(id).addEventListener('input',e=>{if(e.target.id==='box-ip'){boxAddress=e.target.value;if(boxError){boxError='';$(id+' .note.bad')?.remove()}}});
 $(id).addEventListener('keydown',e=>{if(e.target.id==='box-ip'&&e.key==='Enter'){e.preventDefault();submitAddress()}});
}
// The connect card stays open while the owner pairs the box; Cancel or Esc closes it.
document.addEventListener('pointerdown',e=>{if(boxCard==='info'&&!e.target.closest('#sync-box,#stage [data-select="box"]'))closeBoxCard()},true);
window.addEventListener('keydown',e=>{if(e.key==='Escape'&&boxCard){e.preventDefault();e.stopImmediatePropagation();closeBoxCard();$('#sync-box .box-bar button')?.focus()}},true);
document.addEventListener('visibilitychange',()=>{++boxGeneration;clearTimeout(boxTimer);if(!document.hidden)refreshBox()});

// ---------------------------------------------------------------- bridge --
// The Bridge button opens the virtual Hue bridge's link-button window (30 s) for the Hue app
// or a Sync Box. The server keeps the window; the page counts down on its own clock from
// the seconds left when the answer arrived, so a different clock on the server does not matter.
const BRIDGE_TICK_MS=250;
// Said by the button's tooltip and description, not as text in the card.
const BRIDGE_HINT='Press it when the Hue app or Sync Box asks you to press the button on the bridge.';
const bridgeRow=(icon,name,end)=>'<div class="bridge-row">'+icon+'<span class="bridge-name">'+name+'</span>'+end+'</div>';
const bridgeErrors={token:"Light Studio has no access to the bridge's link button. Restart the core and try again.",unavailable:'The bridge did not answer. Try again in a moment.'};
let bridge=null,bridgeOpen=false,bridgeEnd=null,bridgeError='',bridgeBusy=false,bridgeTimer=null,bridgeKeyHtml='',bridgePresses=0;
async function bridgeCall(route,body){
 try{
  const r=await fetch('/api/bridge'+route,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store'});
  return {status:r.status,body:await r.json().catch(()=>({}))};
 }catch{return {status:0,body:{}}}
}
function bridgeLeft(){return bridgeEnd===null?0:Math.max(0,Math.ceil((bridgeEnd-performance.now())/1000))}
const bridgeClock=seconds=>Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');
// The window Light Studio keeps, on the server's clock; an answer without one changes nothing.
function takeWindow(next){
 if(typeof next?.now!=='number')return;
 const left=typeof next.pairing_until==='number'?next.pairing_until-next.now:0;
 bridgeEnd=left>0?performance.now()+left*1000:null;
}
async function refreshBridge(){
 const presses=bridgePresses,r=await bridgeCall('');
 if(r.status===200){bridge={name:typeof r.body.name==='string'?r.body.name:'',ip:typeof r.body.ip==='string'?r.body.ip:''};bridgeError=''}
 else{
  // Without the gateway's name the card keeps the last one and the configured address.
  if(typeof r.body?.ip==='string')bridge={name:bridge?.name||'',ip:r.body.ip};
  bridgeError=bridgeErrors[r.body?.reason]||bridgeErrors.unavailable;
 }
 // A read sent before a press may say the window is closed: the press's answer is newer.
 if(presses===bridgePresses)takeWindow(r.body);
 paintBridge();
}
async function pressLinkButton(){
 if(bridgeBusy)return;
 bridgeBusy=true;bridgeError='';bridgePresses++;paintBridge();
 const r=await bridgeCall('/pairing',{});
 bridgeBusy=false;
 if(r.status===200){takeWindow(r.body);bridgeError=''}
 else bridgeError=bridgeErrors[r.body?.reason]||bridgeErrors.unavailable;
 paintBridge();
}
const linkLabel=()=>bridgeLeft()?'Pressed · '+bridgeClock(bridgeLeft()):'Link button';
// Replaces the content and keeps the focus, with its caret, on the control the owner is on.
function repaint(el,html){
 const active=el.contains(document.activeElement)?document.activeElement:null,caret=active?.selectionStart;
 const focusVisible=!!active?.matches(':focus-visible');
 const attr=active&&['id','data-ah','data-bridge','data-hue','data-hue-input','data-box','data-setup','data-setup-have','data-setup-lamp','data-setup-type'].find(a=>active.hasAttribute(a));
 const had=attr&&'['+attr+'="'+active.getAttribute(attr)+'"]';
 el.innerHTML=html;
 const next=had?el.querySelector(had):null;next?.focus({preventScroll:true,focusVisible});
 if(next&&Number.isInteger(caret))next.setSelectionRange(caret,caret);
 return !active||!!next;
}
function paintBridge(){
 clearTimeout(bridgeTimer);bridgeTimer=null;
 const left=bridgeLeft();if(left===0)bridgeEnd=null;
 const toggle=$('#bridge-toggle'),time=toggle.querySelector('.bridge-time'),card=$('#bridge-card');
 toggle.setAttribute('aria-expanded',String(bridgeOpen));
 if(left>0)toggle.dataset.pairing='open';else delete toggle.dataset.pairing;
 const attention=appleHomeNeedsAction();
 if(attention)toggle.dataset.attention='apple-home';else delete toggle.dataset.attention;
 toggle.querySelector('.bridge-attn').hidden=!attention;
 time.hidden=!left;time.textContent=left?bridgeClock(left):'';
 card.hidden=!bridgeOpen;
 if(!bridgeOpen){if(card.innerHTML)card.innerHTML='';bridgeKeyHtml='';}
 else{
  // Connecting the Hue bridge and the Apple Home code each take the whole card.
  const view=(name,back,body)=>'<div class="card-back">'+iconBtn(iconSvg('back'),'Back',back)+'<b>'+name+'</b></div><div class="bridge-view">'+body+'</div>';
  const html=hueFlow||hueBridge.state==='pairing'?view('Hue bridge',{'data-hue':'close'},hueConnect())
   :ahCode&&appleHome?.state==='not-added'?view('Apple Home',{'data-ah':'code'},appleHomeCode())
   :'<div class="bridge-head"><b>'+esc(bridge?.name||'Hue bridge')+'</b><span>'+esc(bridge?.ip||'')+'</span></div>'
   +bridgeRow(boxSvg('bridge'),'Hue app, Sync Box','<button type="button" class="btn sm" data-bridge="press" aria-description="'+esc(BRIDGE_HINT)+'"></button>')
   +badNote(bridgeError)+hueRow()+badNote(hueError)+appleHomeRows();
  // The words change every second; the rest of the card is replaced only when it changes.
  if(html!==bridgeKeyHtml){bridgeKeyHtml=html;repaint(card,html)}
  const press=card.querySelector('[data-bridge="press"]');
  if(press){
   press.textContent=linkLabel();
   press.classList.toggle('on',left>0);
   press.disabled=bridgeBusy;
  }
 }
 paintSetup();
 if(left>0)bridgeTimer=setTimeout(paintBridge,BRIDGE_TICK_MS);
}
function openBridgeCard(){
 bridgeOpen=true;bridgeError='';paintBridge();refreshBridge();refreshAppleHome();refreshHueBridge();
 const card=$('#bridge-card');card.classList.remove('opening');void card.offsetWidth;card.classList.add('opening');
 card.querySelector('[data-bridge="press"]')?.focus();
}
function closeBridgeCard(){if(!bridgeOpen)return;bridgeOpen=hueFlow=ahCode=false;hueAsk=hueError='';paintBridge()}
$('#bridge-toggle').addEventListener('click',()=>bridgeOpen?closeBridgeCard():openBridgeCard());
$('#bridge-card').addEventListener('click',e=>{if(appleHomeClick(e)||hueClick(e))return;if(e.target.closest('[data-bridge="press"]'))pressLinkButton()});
for(const id of ['#bridge-card','#setup']){
 $(id).addEventListener('input',e=>{if(e.target.matches('[data-hue-input]')){hueAddress=e.target.value;if(hueError){hueError='';paintBridge()}}});
 $(id).addEventListener('keydown',e=>{if(e.target.matches('[data-hue-input]')&&e.key==='Enter'){e.preventDefault();askHueBridge(hueAddress.trim())}});
}
document.addEventListener('pointerdown',e=>{if(bridgeOpen&&!e.target.closest('#bridge'))closeBridgeCard()},true);
window.addEventListener('keydown',e=>{if(e.key==='Escape'&&bridgeOpen){e.preventDefault();e.stopImmediatePropagation();closeBridgeCard();$('#bridge-toggle').focus()}},true);
$('#bridge-toggle').insertAdjacentHTML('afterbegin',boxSvg('bridge'));
refreshBridge();

// ----------------------------------------------------------------- rooms --
// The room name opens the room cards: each card draws its room small, the current one
// is marked, and the Sync Box's room shows the box. The page edits one room at a time;
// its layout, browser draft and undo history belong to that room.
const ROOM_REFUSED={invalid_name:'A name has 1 to 40 characters',room_limit:'A home has up to ten rooms',unknown_room:'This room no longer exists',unknown_light:'This lamp cannot change rooms',
 last_room:'The last room stays',has_sync_box:'The Sync Box is in this room',has_lights:'Move its lamps to another room first',layout_full:'That room holds up to '+MAX_ROWS+' lamps',no_screen:'Sync needs a display in the room',
 sync_active:'Not while Sync is on',restarting:'The lamps are restarting; try again in a moment',unavailable:'Light Studio cannot reach the lamps now'};
const boxIcon='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" aria-hidden="true"><rect x="3" y="7" width="14" height="6.5" rx="1.6"/><path d="M6 10.2h.01M14 10.2h2"/></svg>';
const roomIcons={pen:'<path d="m12.5 4.5 3 3-8 8H4.5v-3z"/>',trash:'<path d="M4.5 6h11M8 6V4.5h4V6m-6 0 .7 9.5h6.6L14 6"/>',plus:'<path d="M10 4v12M4 10h12"/>'};
const roomSvg=id=>'<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+roomIcons[id]+'</svg>';
function layoutUrl(){return '/api/layout'+(currentRoom?'?room='+encodeURIComponent(currentRoom):'')}
const roomName=id=>roomsInfo?.rooms.find(r=>r.id===id)?.name||'Room';
// A light's room: its recorded room, otherwise the first room (as the core decides).
// A light without a recorded room is in the default room, whatever the room order.
function roomOf(id){return roomsInfo?.assigned?.[id]||roomsInfo?.default||roomsInfo?.rooms[0]?.id}
// A light that another room holds: its row is there, or the core put it there.
function elsewhere(id){
 if(!roomsInfo)return false;const placed=roomsInfo.placed?.[id],assigned=roomsInfo.assigned?.[id];
 return !!(placed&&placed!==currentRoom||assigned&&assigned!==currentRoom);
}
// Sync settings belong to the Sync Box's room; until the rooms are known the page shows them.
function syncHere(){return !roomsInfo||roomsInfo.sync===currentRoom}
function validRooms(b){return !!b&&Array.isArray(b.rooms)&&b.rooms.length>0&&b.rooms.every(r=>r&&ROOM_ID.test(r.id)&&typeof r.name==='string')}
function takeRooms(b){roomsInfo={rooms:b.rooms,sync:typeof b.sync==='string'?b.sync:null,assigned:b.assigned||{},placed:b.placed||{},default:b.rooms.some(r=>r.id===b.default)?b.default:null}}
// connectLayout handles a missing room itself; any other refresh leaves a room deleted
// elsewhere for the first room (its unsent draft stays under the deleted room's key).
async function refreshRooms(follow=true){
 try{
  const r=await fetch('/api/rooms',{cache:'no-store'});if(!r.ok)return false;
  const b=await r.json();if(!validRooms(b))return false;
  takeRooms(b);roomsKnown=true;
  if(!currentRoom||roomsInfo.rooms.some(r=>r.id===currentRoom))applyRoomChrome();
  else if(follow){closeRooms();closePanel();closeObjectMenu();enterRoom(roomsInfo.rooms[0].id);tell('That room was deleted');connectLayout()}
  return true;
 }catch{return false}
}
function applyRoomChrome(){
 if(roomPending()){followSync();return}
 $('#app').classList.toggle('no-sync',!syncHere());followSync();
 paintTitle();if(roomsOpen)paintRooms();
}
// Loads a room's browser draft into the page; the server's layout follows from connectLayout.
function enterRoom(id){
 roomGeneration++;currentRoom=id;store.set(ROOM_KEY,id);KEY=draftKey(id);
 clearTimeout(retryTimer);clearTimeout(saveTimer);serverReady=false;revision=null;pendingLayout=null;editGeneration=0;offlineNotice=false;
 past=[];future=[];selected=null;releaseView();removedHere.clear();
 const m=fromLayout(readJson(KEY));({room,environment,lamps}=m||{...defaults(),room:roomName(id)});
 serverBaseline=readJson(KEY+'-base')||pack();lastPersisted=JSON.stringify(pack());
 for(const l of lamps)if(linkable(l.id)&&liveSnapshot?.connected===true)l.unbound=!enrolled.has(l.id);
 enrollmentKnown=liveSnapshot?.connected===true&&Array.isArray(liveSnapshot.lights);
 applyRoomChrome();render();setDraftState('pending');
}
// Edits not yet on the server go first; what cannot be sent stays in the room's draft.
async function settleSave(){clearTimeout(saveTimer);if(serverReady&&pendingLayout&&!saving)flushLayout();await flushDone}
async function switchRoom(id){
 if(id===currentRoom){closeRooms();return}
 // A light change finishes in the room it was made in.
 const busy=changingLamp();if(busy){closeRooms();tell('Finishing '+busy.name+'… switch rooms after it');return}
 closeRooms();cancelPlacement();closePanel();if(cal)closeCalibrate(false);closeObjectMenu();
 await settleSave();
 // A change may have started while the save finished (a retry at room open).
 const late=changingLamp();if(late){tell('Finishing '+late.name+'… switch rooms after it');return}
 enterRoom(id);connectLayout();
}
// Room changes go through the server; a refusal is said where it was asked.
async function roomChange(action,body,where=null){
 let status=0,answer={};
 try{const r=await fetch('/api/rooms/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});status=r.status;answer=await r.json().catch(()=>({}))}catch{}
 if(status===200&&validRooms(answer)){takeRooms(answer);applyRoomChrome();return true}
 const text=status===409||status===503?ROOM_REFUSED[answer.reason]||'Not changed now':status===400?ROOM_REFUSED.invalid_name:'Light Studio server is unavailable';
 if(roomsOpen){roomNote={room:where,text};paintRooms()}else tell(text);
 return false;
}
async function addRoom(name){
 if(!await roomChange('create',{name:String(name).trim()},'new'))return;
 roomAdding=false;switchRoom(roomsInfo.rooms[roomsInfo.rooms.length-1].id);
}
async function renameRoom(id,name){
 const value=String(name).trim();roomEditing=null;
 if(!value||value===roomName(id)){paintRooms();return}
 if(id===currentRoom)await settleSave();
 if(await roomChange('rename',{room:id,name:value},id)&&id===currentRoom)connectLayout();
 paintRooms();
}
async function deleteRoom(id){
 roomConfirm=null;
 if(!await roomChange('delete',{room:id},id))return;
 for(const suffix of ['','-base','-pending'])store.remove(draftKey(id)+suffix);
 delete roomLayouts[id];
 if(id===currentRoom){enterRoom(roomsInfo.rooms[0].id);connectLayout()}
 paintRooms();
}
async function reorderRooms(from,to){
 const ids=roomsInfo.rooms.map(r=>r.id),at=ids.indexOf(to);if(from===to||at<0)return;
 ids.splice(ids.indexOf(from),1);ids.splice(at,0,from);
 await roomChange('order',{rooms:ids});paintRooms();
}
async function openRooms(){
 closePanel();closeObjectMenu();cancelPlacement();
 roomsOpen=true;roomNote=null;roomEditing=null;roomAdding=false;roomConfirm=null;paintRooms();
 const known=await refreshRooms();if(!roomsOpen)return;
 if(!known||!roomsInfo){roomNote={room:'all',text:'Light Studio server is unavailable'};paintRooms();return}
 await Promise.all(roomsInfo.rooms.filter(r=>r.id!==currentRoom).map(async r=>{
  try{const a=await fetch('/api/layout?room='+encodeURIComponent(r.id),{cache:'no-store'});if(a.ok)roomLayouts[r.id]=(await a.json()).layout}catch{}
 }));
 if(roomsOpen)paintRooms();
}
function closeRooms(){
 if(!roomsOpen)return;roomsOpen=false;roomEditing=null;roomAdding=false;roomConfirm=null;roomNote=null;
 $('#room-cards').hidden=true;$('#room-switch').setAttribute('aria-expanded','false');
}
// The room drawn small in the room view's perspective: floor, furniture, screen and a dot
// per lamp at its place in all three axes, in the room's own centimetres.
function roomThumb(layout){
 layout=currentLayout(layout);
 if(!layout)return '<svg class="rc-thumb" viewBox="0 0 200 110" aria-hidden="true"></svg>';
 // Each piece is drawn around its own centre, the display where it is: a room may have
 // a desk, a display, both or neither.
 const pieces=layout.furniture.filter(p=>p&&typeof p.x==='number'),screen=layout.screen;
 const sw=screen?monitorWidthCm(screen.inches):0,sh=sw*9/16,sx=screen?.positionCm.x??0,sy=screen?.positionCm.height??0,sd=screen?.positionCm.depth??0;
 const placed=layout.devices.filter(d=>d.enabled!==false&&d.positionCm),xs=placed.map(d=>d.positionCm.x);
 const depth=p=>p.depth??0,front=p=>depth(p)+(p.deep??PIECE_DEEP[p.kind]?.fallback??0);
 // The card shows at least -40..280 cm and 0..220 cm high at the wall, and grows to fit the
 // furniture, the display and every lamp where they are drawn.
 const edges=pieces.flatMap(p=>[p.x-p.width/2,p.x+p.width/2]).concat(screen?[sx-sw/2,sx+sw/2]:[]);
 const lo=Math.min(-40,...edges,...xs.map(x=>x-10)),hi=Math.max(280,...edges,...xs.map(x=>x+10));
 const top=Math.max(220,screen?sy+sh/2:0,...pieces.map(p=>p.height),...placed.map(d=>d.positionCm.height+10));
 const deep=Math.max(0,...pieces.map(front),...placed.map(d=>d.positionCm.depth??0));
 const P=(x,h,d)=>camera.at(x-DESK_CENTER,h,d);
 const box=[P(lo,0,0),P(hi,top,0),P(lo,0,deep),P(hi,0,deep),...pieces.flatMap(p=>[P(p.x-p.width/2,0,front(p)),P(p.x+p.width/2,0,front(p))]),
  ...(screen?[P(sx-sw/2,sy+sh/2,sd),P(sx+sw/2,sy-sh/2,sd)]:[]),...placed.map(d=>P(d.positionCm.x,d.positionCm.height,d.positionCm.depth??0))];
 const x0=Math.min(...box.map(p=>p.x)),x1=Math.max(...box.map(p=>p.x)),y0=Math.min(...box.map(p=>p.y)),y1=Math.max(...box.map(p=>p.y));
 const X=v=>+(20+(v-x0)*160/(x1-x0)).toFixed(2),Y=v=>+(12+(v-y0)*92/(y1-y0)).toFixed(2),pt=(x,h,d)=>{const p=P(x,h,d);return X(p.x)+' '+Y(p.y)};
 let out='<path class="rc-room" d="M'+pt(lo,0,deep)+'L'+pt(lo,0,0)+'L'+pt(hi,0,0)+'L'+pt(hi,0,deep)+'"/><line class="rc-floor" x1="'+X(P(lo,0,0).x)+'" y1="'+Y(P(lo,0,0).y)+'" x2="'+X(P(hi,0,0).x)+'" y2="'+Y(P(hi,0,0).y)+'"/>';
 for(const p of [...pieces].sort((a,b)=>depth(a)-depth(b))){
  const dl=p.x-p.width/2,dr=p.x+p.width/2,d0=depth(p),d1=front(p),a=P(dl,p.height,d0),b=P(dr,p.height,d0);
  out+='<path class="rc-top" d="M'+pt(dl,p.height,d0)+'L'+pt(dr,p.height,d0)+'L'+pt(dr,p.height,d1)+'L'+pt(dl,p.height,d1)+'Z"/>';
  if(p.kind==='cabinet'){const f=P(dl,p.height,d1),g=P(dr,0,d1);out+='<rect class="rc-cabinet" x="'+X(f.x)+'" y="'+Y(f.y)+'" width="'+(X(g.x)-X(f.x))+'" height="'+(Y(g.y)-Y(f.y))+'" rx="1"/>';continue}
  out+='<rect class="rc-desk" x="'+X(a.x)+'" y="'+Y(a.y)+'" width="'+(X(b.x)-X(a.x))+'" height="3"/><path class="rc-leg" d="M'+pt(dl+6,p.height,d1)+'L'+pt(dl+6,0,d1)+'M'+pt(dr-6,p.height,d1)+'L'+pt(dr-6,0,d1)+'"/>';
 }
 if(screen){const a=P(sx-sw/2,sy+sh/2,sd),b=P(sx+sw/2,sy-sh/2,sd);out+='<rect class="rc-screen" x="'+X(a.x)+'" y="'+Y(a.y)+'" width="'+(X(b.x)-X(a.x))+'" height="'+(Y(b.y)-Y(a.y))+'" rx="1"/>'}
 for(const d of [...placed].sort((a,b)=>(a.positionCm.depth??0)-(b.positionCm.depth??0))){const p=P(d.positionCm.x,d.positionCm.height,d.positionCm.depth??0);out+='<circle class="rc-lamp" cx="'+X(p.x)+'" cy="'+Y(p.y)+'" r="4"/>'}
 return '<svg class="rc-thumb" viewBox="0 0 200 110" aria-hidden="true">'+out+'</svg>';
}
function roomCount(id){
 const layout=id===currentRoom?pack():roomLayouts[id];
 const n=layout?(layout.devices||[]).filter(d=>d.enabled!==false).length:null;
 return n===null?'':n?n+(n===1?' lamp':' lamps'):'No lamps';
}
function roomNoteHtml(where){return roomNote&&roomNote.room===where?'<p class="note bad rc-note" role="alert">'+esc(roomNote.text)+'</p>':''}
function roomCard(r){
 const here=r.id===currentRoom,box=roomsInfo?.sync===r.id;
 if(roomConfirm===r.id)return '<div class="rc-card confirm">'+confirmHtml({text:'Delete '+esc(r.name)+'?',cancel:{'data-room-cancel':true},ok:{'data-room-delete-ok':r.id},okLabel:'Delete',cls:'stacked'})+roomNoteHtml(r.id)+'</div>';
 const name=roomEditing===r.id?field({'data-room-name':r.id,maxlength:40,value:r.name,'aria-label':'Room name'},'sm'):'<span class="rc-name">'+esc(r.name)+'</span>';
 return '<div class="rc-card'+(here?' current':'')+'" draggable="'+(roomEditing?'false':'true')+'" data-room-card="'+r.id+'">'
  +'<button class="rc-pick" data-room-go="'+r.id+'" aria-label="'+esc(r.name)+(here?' (this room)':'')+'"'+(here?' aria-current="true"':'')+'>'+roomThumb(here?pack():roomLayouts[r.id])+'</button>'
  // The Sync Box mark sits in the drawing's corner, so every card's name starts at the same place.
  +(box?'<span class="rc-box" data-tooltip="Sync Box">'+boxIcon+'</span>':'')
  +'<div class="rc-foot"><div class="rc-text">'+name+'<span class="rc-sub">'+roomCount(r.id)+'</span></div></div>'
  +'<span class="rc-acts">'+iconBtn(roomSvg('pen'),'Rename '+r.name,{'data-room-rename':r.id,'data-tooltip':'Rename'})+iconBtn(roomSvg('trash'),'Delete '+r.name,{'data-room-delete':r.id,'data-tooltip':'Delete'},'danger')+'</span>'
  +roomNoteHtml(r.id)+'</div>';
}
function paintRooms(){
 const node=$('#room-cards');if(!roomsOpen){node.hidden=true;return}
 $('#room-switch').setAttribute('aria-expanded','true');
 const list=roomsInfo?roomsInfo.rooms:[{id:currentRoom||FIRST_ROOM,name:room}];
 const add=roomAdding?'<div class="rc-card rc-add editing">'+field({'data-room-new':true,maxlength:40,placeholder:'Room name','aria-label':'New room name'},'sm')+btn('Add',{'data-room-create':true},'sm primary')+roomNoteHtml('new')+'</div>'
  :list.length<10?'<button class="rc-card rc-add" data-room-add>'+roomSvg('plus')+'<span>Add room</span></button>':'';
 // Up to four cards a row, the panel as wide as the cards, every card as tall as the tallest.
 const cards=list.length+(roomsInfo&&add?1:0);
 node.innerHTML='<div class="rc-grid" style="--cols:'+Math.max(1,Math.min(4,cards))+'">'+list.map(roomCard).join('')+(roomsInfo?add:'')+'</div>'+roomNoteHtml('all')+(roomsInfo&&list.length>1?'<p class="rc-hint">Drag a card to change the order</p>':'');
 node.hidden=false;
 const a=$('#app').getBoundingClientRect(),r=$('#room-switch').getBoundingClientRect();
 // The cards open under the room button, right-aligned with it.
 node.style.left=Math.max(12,r.right-a.left-node.offsetWidth)+'px';node.style.top=(r.bottom-a.top+8)+'px';
 const input=node.querySelector('[data-room-name],[data-room-new]');if(input&&document.activeElement!==input){input.focus();input.select?.()}
}
$('#room-cards').addEventListener('click',e=>{
 e.stopPropagation();
 const t=e.target.closest('[data-room-go],[data-room-add],[data-room-create],[data-room-rename],[data-room-delete],[data-room-cancel],[data-room-delete-ok]');if(!t)return;
 const d=t.dataset;roomNote=null;
 if('roomGo' in d){if(!roomEditing)switchRoom(d.roomGo);return}
 if('roomAdd' in d){roomAdding=true;roomEditing=null;roomConfirm=null;paintRooms();return}
 if('roomCreate' in d){addRoom($('#room-cards [data-room-new]').value);return}
 if('roomRename' in d){roomEditing=d.roomRename;roomAdding=false;roomConfirm=null;paintRooms();return}
 if('roomDelete' in d){roomConfirm=d.roomDelete;roomEditing=null;paintRooms();$('#room-cards [data-room-cancel]')?.focus();return}
 if('roomCancel' in d){roomConfirm=null;paintRooms();return}
 if('roomDeleteOk' in d)deleteRoom(d.roomDeleteOk);
});
$('#room-cards').addEventListener('keydown',e=>{
 const t=e.target;
 if(t.matches('[data-room-name]')){if(e.key==='Enter'){e.preventDefault();renameRoom(t.dataset.roomName,t.value)}else if(e.key==='Escape'){e.preventDefault();roomEditing=null;paintRooms()}e.stopPropagation();return}
 if(t.matches('[data-room-new]')){if(e.key==='Enter'){e.preventDefault();addRoom(t.value)}else if(e.key==='Escape'){e.preventDefault();roomAdding=false;roomNote=null;paintRooms()}e.stopPropagation();return}
 if(e.key==='Escape'){e.stopPropagation();closeRooms();$('#room-switch').focus()}
});
$('#room-cards').addEventListener('focusout',e=>{const t=e.target;if(t.matches?.('[data-room-name]'))setTimeout(()=>{if(roomEditing===t.dataset.roomName&&document.activeElement!==t)renameRoom(t.dataset.roomName,t.value)},0)});
$('#room-cards').addEventListener('dragstart',e=>{const c=e.target.closest?.('[data-room-card]');if(!c)return;roomDragged=c.dataset.roomCard;if(e.dataTransfer)e.dataTransfer.effectAllowed='move';c.classList.add('dragging')});
$('#room-cards').addEventListener('dragover',e=>{const c=e.target.closest?.('[data-room-card]');if(!c||!roomDragged)return;e.preventDefault();$('#room-cards').querySelectorAll('.drop').forEach(n=>n.classList.remove('drop'));if(c.dataset.roomCard!==roomDragged)c.classList.add('drop')});
$('#room-cards').addEventListener('drop',e=>{const c=e.target.closest?.('[data-room-card]');if(!c||!roomDragged)return;e.preventDefault();const from=roomDragged;roomDragged=null;reorderRooms(from,c.dataset.roomCard)});
$('#room-cards').addEventListener('dragend',()=>{roomDragged=null;$('#room-cards').querySelectorAll('.drop,.dragging').forEach(n=>n.classList.remove('drop','dragging'))});
document.addEventListener('pointerdown',e=>{if(roomsOpen&&!e.target.closest('#room-cards,#room-switch'))closeRooms()},true);
// Inside the cards Esc first leaves a name field; the cards' own handler decides.
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&roomsOpen&&!e.target.closest?.('#room-cards')){e.preventDefault();e.stopImmediatePropagation();closeRooms()}},true);

// A connected or found lamp moves to another room with its corrections; layout-only
// drawings stay in their room.
function movable(l){return !!roomsInfo&&roomsInfo.rooms.length>1&&linkable(l.id)&&l.enabled!==false}
function movePageHtml(l){
 const rows=roomsInfo.rooms.filter(r=>r.id!==currentRoom).map(r=>'<button class="card-row" data-menu="move-to-'+r.id+'">'+iconSvg('room')+'<span>'+esc(r.name)+'</span>'+(roomsInfo.sync===r.id?'<em>Sync Box</em>':'')+'</button>').join('');
 return '<div class="card-back">'+iconBtn(iconSvg('back'),'Back',{'data-menu':'move-back'})+'<div><b>Move to room</b><div class="card-sub">'+esc(l.name)+'</div></div></div>'
  +'<div class="card-list">'+rows+'</div><p class="note bad card-refusal" data-move-note role="alert" hidden></p>';
}
function openMovePage(l){
 const menu=$('#object-menu'),pages=menu.querySelector('.card-pages');if(!pages||!movable(l))return;
 const [main,page]=pages.children;page.innerHTML=movePageHtml(l);moveOpen=true;
 menu.style.height=main.offsetHeight+'px';
 requestAnimationFrame(()=>{pages.classList.add('at-cal');menu.style.height=page.offsetHeight+'px';placeOpenMenu();page.querySelector('[data-menu="move-back"]')?.focus?.({preventScroll:true})});
}
function closeMovePage(){
 const menu=$('#object-menu'),pages=menu.querySelector('.card-pages');moveOpen=false;if(!pages)return;
 const [main,page]=pages.children;pages.classList.remove('at-cal');menu.style.height=main.offsetHeight+'px';placeOpenMenu();
 setTimeout(()=>{if(!moveOpen&&!typeOpen&&!cal){page.innerHTML='';menu.style.height=''}},300);
}
// The Type row opens the same list as adding a lamp without a type; the current type is marked.
function typePageHtml(l){
 const rows=SHAPES.map(id=>'<button class="card-row" data-menu="type-to-'+esc(id)+'" aria-pressed="'+(id===l.shape)+'"><span class="type-glyph">'+glyphOf(id)+'</span><span>'+esc(typeLabel(id))+'</span>'+(id===l.shape?'<em>Current</em>':'')+'</button>').join('');
 return '<div class="card-back">'+iconBtn(iconSvg('back'),'Back',{'data-menu':'type-back'})+'<div><b>What kind of lamp is this?</b><div class="card-sub">'+esc(l.name)+'</div></div></div>'
  +'<div class="card-list card-types">'+rows+'</div>';
}
function openTypePage(l){
 const menu=$('#object-menu'),pages=menu.querySelector('.card-pages');if(!pages||isRole(l.id))return;
 const [main,page]=pages.children;page.innerHTML=typePageHtml(l);typeOpen=true;
 menu.style.height=main.offsetHeight+'px';
 requestAnimationFrame(()=>{pages.classList.add('at-cal');menu.style.height=page.offsetHeight+'px';placeOpenMenu();page.querySelector('[aria-pressed="true"]')?.focus?.({preventScroll:true})});
}
function closeTypePage(){
 const menu=$('#object-menu'),pages=menu.querySelector('.card-pages');typeOpen=false;if(!pages)return;
 const [main,page]=pages.children;pages.classList.remove('at-cal');menu.style.height=main.offsetHeight+'px';placeOpenMenu();
 setTimeout(()=>{if(!moveOpen&&!typeOpen&&!cal){page.innerHTML='';menu.style.height=''}},300);
}
// A new type places the lamp again by its mount: on the floor, on the top under it, under the
// ceiling, or (wall and free lights) with its light where it was, within the clamps. It is
// one undo step.
function setLampType(l,shape){
 if(isRole(l.id)||!SHAPES.includes(shape)||shape===l.shape)return;
 setLamp(l,l=>{
  // A strip that wrapped the monitor takes its own place back.
  if(l.barAt){l.x=l.barAt.x;l.h=l.barAt.h;l.d=l.barAt.d;delete l.barAt}
  // Its light stays where it was when the new mount allows: the new anchor puts the new
  // type's lens at the old one's height (sampleHeight), then the mount places it.
  const light=sampleHeight(l);
  l.shape=shape;l.form=formOf(l.id,shape);if(shape!=='bar')l.vertical=false;
  l.h=mountHeight(l,l.x,l.d??DEPTH_DEFAULTS.free,light-typeOf(shape).lens_cm);clampFixture(l);
  if(onSurface(l))l.h=surfaceNear(l.x,l.d,l.h);
 },'Type: '+typeLabel(shape));
}
// The row moves on the server with its corrections, so the page's edits are saved first
// and the room's layout is read again afterwards; undo cannot bring the row back here.
async function moveLamp(l,target){
 if(!roomsInfo?.rooms.some(r=>r.id===target))return;
 await settleSave();
 if(!serverReady){tell('Light Studio server is unavailable');return}
 const note=$('#object-menu [data-move-note]');
 let status=0,answer={};
 try{const r=await fetch('/api/rooms/move',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({light:l.id,room:target})});status=r.status;answer=await r.json().catch(()=>({}))}catch{}
 if(!(status===200&&validRooms(answer))){
  const text=ROOM_REFUSED[answer.reason]||'Light Studio server is unavailable';
  if(note){note.textContent=text;note.hidden=false;const menu=$('#object-menu'),page=note.closest('.card-page');if(page)menu.style.height=page.offsetHeight+'px';placeOpenMenu()}else tell(text);return;
 }
 takeRooms(answer);
 moveOpen=false;closeObjectMenu();selected=null;past=[];future=[];
 lamps=lamps.filter(x=>x.id!==l.id);lastPersisted=JSON.stringify(pack());render();
 tell(l.name+' moved to '+roomName(target));
 connectLayout();
}

// ------------------------------------------------------------- first setup --
// A fresh install opens one window until the owner finishes it: it asks what the owner has,
// then connects that, one step at a time. Everything happens in the window. A step moves on
// by itself from the real state; Skip and Continue leave it. The server keeps the answers.
const SETUP_POLL_MS=3000;
let setupHave=null,setupPressed=false,setupTimer=null,setupAsks=false,setupHtml='',setupChange=0,setupSaves=Promise.resolve();
const boxConnected=()=>['ready','offline'].includes(box.state)&&!!roomsInfo?.sync;
const SETUP_STEPS=[
 {id:'hue',name:'Hue bridge',title:()=>'Connect the Hue bridge',done:()=>['paired','configured'].includes(hueBridge.state),said:()=>'Connected',body:hueConnect,enter:findHueBridges,leave(){hueFlow=false;hueAsk=hueError=''}},
 {id:'lamps',name:'Lamps',title:()=>'Add your lamps',done:()=>false,body:setupLampRows,enter:startDiscovery,leave:()=>{setupTypeAsk=null;stopDiscovery()}},
 {id:'app',name:'Hue app',title:()=>'Add this bridge to the Hue app',done:()=>setup.app,said:()=>'Linked',body:()=>setupLink('In the Hue app, add a bridge')},
 {id:'box',name:'Sync Box',title:()=>boxConnected()?'Link the Sync Box':'Connect the Sync Box',done:()=>boxConnected()&&setup.box,said:()=>'Connected',body:setupBoxConnect,enter(){boxFound=null;boxAsk='';findBoxes()}},
 {id:'home',name:'Apple Home',title:()=>'Add the lamps to Apple Home',done:inAppleHome,said:()=>'Added',waits:true,body:()=>appleHome.state==='not-added'?appleHomeCode():'<p class="note">'+esc(appleHome.reason||'The HomeKit bridge is starting…')+'</p>'}];
// Our HomeKit bridge has the Govee lamps only, so Apple Home is asked about after them.
const SETUP_DEVICES=[['hue','Philips Hue lamps'],['box','Hue Sync Box'],['govee','Govee lamps'],['home','Apple Home']];
// Without HomeKit power there is nothing to add to Apple Home.
const setupHomeKit=()=>!!appleHome&&appleHome.state!=='off';
// The Hue app belongs to an owner of Hue devices, the lamps to an owner of Hue or Govee ones.
const setupSteps=()=>SETUP_STEPS.filter(s=>({lamps:['hue','govee'],app:['hue','box']}[s.id]||[s.id]).some(d=>setup.have.includes(d))&&(s.id!=='home'||setupHomeKit()));
const setupStep=()=>setupSteps().find(s=>!s.done()&&!setup.skipped.includes(s.id));
// Pairing with our bridge from an app, which asks to press the button on the bridge. A press
// for the step before does not count as one for this step.
function setupLink(where){
 const left=setupPressed?bridgeLeft():0;
 return '<ol class="setup-do"><li>'+where+' and choose <b>'+esc(bridge?.name||'Hue bridge')+'</b>'+(bridge?.ip?' ('+esc(bridge.ip)+')':'')+'.</li><li>When it asks for the bridge button, press it here:</li></ol>'
  +btn(left?linkLabel():'Press the bridge button',{'data-bridge':'press'},left?'on':'primary')+badNote(bridgeError);
}
function setupBoxConnect(){
 const ask=go=>askHtml('Next, go to the Sync Box and hold its button for about 3 seconds, until its light blinks green.',{'data-box':go});
 if(boxConnected())return setupLink('In the app of the Sync Box, change the bridge');
 if(box.state==='connecting')return pressHtml(box.remaining??BOX_PAIR_S,{'data-box':'cancel'});
 if(boxPairing())return badNote(box.state==='failed'?'Light Studio could not save the connection.':'The button was not held in time.')+ask('retry');
 if(boxAsk)return ask('go');
 return finderHtml('box',boxSvg('box'),boxFound,boxTyped,{id:'box-ip','aria-label':'Sync Box IP address',value:boxAddress})+badNote(boxError);
}
// The Sync Box samples a display, so the saved room needs one before the box joins it.
async function setupBoxRoom(){
 if(roomsInfo?.sync)return true;
 if(!environment.display){addFurniture('monitor');selected=null}
 await settleSave();const ok=await roomChange('sync-box',{room:currentRoom});
 render();return ok;
}
// Found lamps and the ones already in the room, in one order that does not change as they connect.
const lampMakers=new Map();
function setupLamps(){
 for(const d of catalogRows())lampMakers.set(d.id,d.provider);
 const here=activeLamps().filter(l=>linkable(l.id)).map(l=>({id:l.id,name:l.name,shape:l.shape,sub:lampInfo(l),added:!l.unbound||!!linkState(l),connected:!l.unbound}));
 const found=catalogEntries().map(e=>({id:e.id,name:e.name,shape:e.shape,sub:lampSub(e.model,e.zones),reason:catalogReason(e)})).filter(e=>e.reason!=='Unsupported');
 return [...here,...found].map(l=>({...l,maker:lampMakers.get(l.id)??(goveeLight(l.id)?'govee':'hue')})).sort((a,b)=>a.name.localeCompare(b.name)||a.id.localeCompare(b.id));
}
// The lamps by maker, so a missing one shows why: its bridge or its setting.
// A found lamp without a type asks for it here too (setupTypeAsk), with the same list.
let setupTypeAsk=null;
function setupLampRows(lamps){
 const asked=askedEntry(setupTypeAsk);
 if(setupTypeAsk&&!asked){const gone=setupTypeAsk;setupTypeAsk=null;typeAskGone(gone)}
 if(asked)return '<div class="setup-lamps setup-types"><h3>'+TYPE_QUESTION+'</h3><p class="note">'+esc(asked.name)+'</p>'+typeRows('data-setup-type')+'</div>';
 const group=(maker,name,hint)=>{
  const rows=lamps.filter(l=>l.maker===maker);
  return rows.length||setup.have.includes(maker)?'<h3>'+name+'</h3>'+rows.map(setupLampRow).join('')+(setup.have.includes(maker)?hint(rows.length):''):'';
 };
 const looking='<p class="note">Looking for lamps on this network…</p>',hue=['paired','configured'].includes(hueBridge.state);
 const html=group('hue','Philips Hue',n=>n?'':hue?looking:btn('Connect the Hue bridge',{'data-setup':'hue'},'sm'))
  +group('govee','Govee',n=>'<p class="note">'+(n?'A lamp is missing? ':'No lamps found yet. ')+'Turn on LAN Control for it in the Govee Home app.</p>');
 return '<div class="setup-lamps">'+(html||looking)+'</div>';
}
function setupLampRow(l){
 return '<div class="lp-row found"><span class="lp-glyph">'+glyphOf(l.shape)+'</span><span><span class="lp-name">'+esc(l.name)+'</span><span class="lp-sub">'+esc(l.sub)+'</span></span>'
  +(l.connected?'<span class="lp-status ok">'+boxSvg('check')+'Added</span>':l.added?'<span class="lp-status">Connecting…</span>':l.reason?'<span class="lp-status">'+l.reason+'</span>':btn('Add',{'data-setup-lamp':l.id,'aria-label':'Add '+l.name},'sm'))+'</div>';
}
// A free place along the wall; the owner drags the lamp to its own place later. A lamp
// without a type asks for it first; nothing is placed or connected before the answer.
function addSetupLamp(id,chosen){
 const l=lamps.find(l=>l.id===id);if(l){linkLamp(l,'connect');return}
 const e=catalogEntries().find(e=>e.id===id);if(!e||catalogReason(e))return;
 const shape=SHAPES.includes(chosen)?chosen:SHAPES.includes(e.shape)?e.shape:null;
 if(!shape){setupTypeAsk={id,name:e.name};paintSetup();$('#setup').querySelector('[data-setup-type]')?.focus({preventScroll:true});return}
 setupTypeAsk=null;
 const form=formOf(e.id,shape),x=[-80,80,-130,130,-180,180,-230,230,-280,280].find(x=>!activeLamps().some(l=>Math.abs(l.x-x)<40))??0;
 const lamp={...e,shape,form};
 placeDevice(lamp,{x,h:mountHeight(lamp,x,DEPTH_DEFAULTS.free,onSurface(lamp)?0:STEP)},true);
}
async function refreshSetup(){
 // A choice made from here on is newer than what this reads.
 const change=setupChange;clearTimeout(setupTimer);await setupSaves;
 const r=await hueCall('/api/setup');
 // The first step depends on what is connected already.
 if(r.status===200&&r.body.open===true)await Promise.all([refreshHueBridge(),refreshAppleHome()]);
 takeSetup(r,change);
 // A failed read is asked again, also the first one.
 setupAsks=!!setup||![200,404].includes(r.status);
 clearTimeout(setupTimer);if(setupAsks&&!document.hidden)setupTimer=setTimeout(refreshSetup,SETUP_POLL_MS);
 paintSetup();
}
// An answer older than the last choice changes nothing. While the bridge does not answer, the
// server does not know whether the Hue app and the Sync Box are linked: the last answer stays.
function takeSetup(r,change){
 if(r.status!==200||change!==setupChange)return;
 const known=setup||{};setup=r.body.open===true?{...r.body,app:r.body.app??known.app,box:r.body.box??known.box}:null;
}
// Each save holds the whole list, so the saves go out one after another.
function saveSetup(body){
 const change=++setupChange;Object.assign(setup,body);paintSetup();
 return setupSaves=setupSaves.then(async()=>{
  const r=await hueCall('/api/setup',body);takeSetup(r,change);
  if(r.status!==200)tell('Light Studio server is unavailable');
  paintSetup();
 });
}
function enterSetup(step){
 const id=step?.id??null;if(id===setupShown)return;
 const was=SETUP_STEPS.find(s=>s.id===setupShown);setupShown=id;setupPressed=false;was?.leave?.();step?.enter?.();
}
function paintSetup(){
 const el=$('#setup');
 if(!setup&&el.hidden)return;
 // The rest of the page waits while the window is open.
 if(el.hidden===!!setup){el.hidden=!setup;for(const n of el.parentNode.children)if(n!==el&&n.id!=='toast')n.inert=!!setup}
 if(!setup){enterSetup(null);el.innerHTML=setupHtml='';return}
 if(!setup.have&&!setupHave)setupHave=[];
 const now=setupHave?null:setupStep();enterSetup(now);
 const html='<div class="setup-window" role="dialog" aria-modal="true" aria-labelledby="setup-title">'+(setupHave?setupQuestion():now?setupStepHtml(now):setupReady())+'</div>';
 if(html===setupHtml)return;
 if(setupHave&&patchQuestion(el,html)){setupHtml=html;return}
 const scroll=el.querySelector('.setup-lamps')?.scrollTop;setupHtml=html;
 // A new step starts at its title; within a step the focus stays where it is.
 const page=setupHave?'have':now?.id??'ready',moved=el.dataset.page!==page;el.dataset.page=page;
 if(!repaint(el,html)||moved)el.querySelector('#setup-title').focus({preventScroll:true});
 const list=el.querySelector('.setup-lamps');if(list&&scroll)list.scrollTop=scroll;
}
// The rows of the question stay in place and change, so Apple Home can fade in and out.
function patchQuestion(el,html){
 const next=document.createElement('div');next.innerHTML=html;
 const rows=[...el.querySelectorAll('.setup-pick')],fresh=[...next.querySelectorAll('.setup-pick')];
 if(!rows.length||rows.length!==fresh.length)return false;
 rows.forEach((row,i)=>{row.className=fresh[i].className;row.setAttribute('aria-checked',fresh[i].getAttribute('aria-checked'));row.firstElementChild.innerHTML=fresh[i].firstElementChild.innerHTML});
 return true;
}
const setupPage=(back,title,count,body,foot)=>'<header>'+back+'<h2 id="setup-title" tabindex="-1">'+title+'</h2><span>'+count+'</span></header><div class="setup-body">'+body+'</div><footer>'+foot+'</footer>';
const setupBack=()=>iconBtn(iconSvg('back'),'Back',{'data-setup':'back'});
function setupQuestion(){
 const row=([id,name])=>{
  const on=setupHave.includes(id),away=id==='home'&&!setupHave.includes('govee');
  return '<button type="button" class="setup-pick'+(away?' away':'')+'" role="checkbox" aria-checked="'+on+'" data-setup-have="'+id+'"><i>'+(on?boxSvg('check'):'')+'</i>'+name+'</button>';
 };
 return setupPage('','What do you have?','',SETUP_DEVICES.filter(([id])=>id!=='home'||setupHomeKit()).map(row).join(''),btn('Continue',{'data-setup':'have'},'primary'));
}
function setupStepHtml(now){
 const steps=setupSteps(),lamps=now.id==='lamps'?setupLamps():[],next=lamps.some(l=>l.added);
 return setupPage(setupBack(),now.title(),steps.length>1?steps.indexOf(now)+1+' of '+steps.length:'',now.body(lamps),(now.waits?'<p class="setup-wait"><i></i>Continues by itself once connected</p>':'')+btn(next?'Continue':'Skip',{'data-setup':'skip'},next?'primary':'quiet'));
}
function setupReady(){
 const rows=setupSteps().map(s=>{
  let ok=false,said='Skipped';
  if(s.id==='lamps'){
   // A lamp counts once the core has it; one that is still connecting may fail.
   const lamps=setupLamps(),added=lamps.filter(l=>l.connected).length,waiting=lamps.filter(l=>l.added&&!l.connected).length;
   if(waiting)said='Connecting '+waiting+'…';else if(added){ok=true;said=added+' added'}
  }else if(s.done()){ok=true;said=s.said()}
  return '<li class="'+(ok?'ok':'')+'"><i>'+(ok?boxSvg('check'):'')+'</i>'+s.name+'<em>'+said+'</em></li>';
 }).join('');
 return setupPage(setupBack(),'Ready','','<ul class="setup-list">'+rows+'</ul>'+(!rows||rows.includes('Skipped')?'<p class="note">You can connect more later in Objects and Bridge.</p>':''),btn('Done',{'data-setup':'close'},'primary'));
}
// Once the window is gone, the room says what to do with the new lamps, until the next press.
function setupArrange(){
 if(setup||!activeLamps().length)return;
 const hint=$('#placement-hint');hint.textContent='Drag each lamp to where it stands in your room';hint.hidden=false;
 const hide=()=>{hint.hidden=true;document.removeEventListener('pointerdown',hide,true)};
 document.addEventListener('pointerdown',hide,true);
}
$('#setup').addEventListener('click',e=>{
 e.stopPropagation();
 if(hueClick(e))return;
 if(e.target.closest('[data-bridge="press"]')){setupPressed=true;pressLinkButton();return}
 if(e.target.closest('[data-box],[data-box-ip]')){boxClick(e);return}
 const lamp=e.target.closest('[data-setup-lamp]');if(lamp){addSetupLamp(lamp.dataset.setupLamp);return}
 const typed=e.target.closest('[data-setup-type]');if(typed){if(setupTypeAsk)addSetupLamp(setupTypeAsk.id,typed.dataset.setupType);return}
 const pick=e.target.closest('[data-setup-have]')?.dataset.setupHave;
 if(pick){setupHave=setupHave.includes(pick)?setupHave.filter(d=>d!==pick&&(pick!=='govee'||d!=='home')):[...setupHave,pick];paintSetup();return}
 const id=e.target.closest('[data-setup]')?.dataset.setup,now=id&&!setupHave?setupStep():null;
 if(id==='close')saveSetup({closed:true}).then(setupArrange);
 else if(id==='have'){const have=setupHave;setupHave=null;saveSetup({have})}
 else if(id==='hue')saveSetup({skipped:setup.skipped.filter(s=>s!=='hue')});
 else if(id==='skip')saveSetup({skipped:[...setup.skipped,now.id]});
 else if(id==='back'){
  // Back from the type list to the lamps.
  if(setupTypeAsk){setupTypeAsk=null;paintSetup();return}
  // Back to the devices, to the last step that was left unfinished, or to the question.
  if(now&&(hueAsk||boxAsk)&&hueBridge.state!=='pairing'){hueAsk=boxAsk=hueError='';paintSetup();return}
  const steps=setupSteps(),prev=steps.slice(0,now?steps.indexOf(now):steps.length).filter(s=>!s.done()).pop();
  if(prev)saveSetup({skipped:setup.skipped.filter(s=>s!==prev.id)});
  else{setupHave=setup.have;paintSetup()}
 }
});
document.addEventListener('visibilitychange',()=>{if(setupAsks&&!document.hidden)refreshSetup()});

// ----------------------------------------------------------------- start --
$('#room-switch').addEventListener('click',e=>{e.stopPropagation();roomsOpen?closeRooms():openRooms()});
store.remove('light-studio-view-v1');store.remove('light-studio-dark-scene-v1');
applyMode(mode);render();annotateTooltips();
connectLayout();layoutTimer=setTimeout(followLayout,LAYOUT_POLL_MS);
// The Disconnect warning names Apple Home when the lamps are there.
refreshAppleHome();
refreshSetup();
if(!document.hidden){watchLive();refreshLive();refreshBox();}
