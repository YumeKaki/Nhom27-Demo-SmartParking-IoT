/** Dependency-free 3D world renderer (real X/Y/Z geometry, perspective via projection).
 *  Canvas 2D is the rasterizer, not a flat parking image. Drag to orbit the world.
 *  The device FSM is authoritative; this module NEVER calculates parking capacity.
 */
const PALETTE = ['#44b9e4','#e7b74f','#d87e72','#9b8fee','#49c9a5','#e7e4db'];
// Positions derived from verified slot IDs; no independent occupancy or FSM.
const positions = slots => Object.fromEntries(Object.keys(slots).map((id,i,all)=>[id,(i-(all.length-1)/2)*2.4]));
const lerp = (a,b,t)=> a+(b-a)*t;
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
function shade(hex, factor=1){
  if(!hex.startsWith('#')) return hex;
  const n=parseInt(hex.slice(1),16),r=n>>16,g=(n>>8)&255,b=n&255;
  return `rgb(${clamp(Math.round(r*factor),0,255)},${clamp(Math.round(g*factor),0,255)},${clamp(Math.round(b*factor),0,255)})`;
}

export class ParkingScene {
  constructor(canvas,onSlotClick){
    this.canvas=canvas;this.ctx=canvas.getContext('2d');this.yaw=-0.58;this.pitch=0.88;this.zoom=1;
    this.onSlotClick=onSlotClick;this.state=null;this.drag=null;this.moved=false;
    this.cars=new Map();this.gateAngles={entry:0,exit:0};this.hitZones=[];
    this.width=800;this.height=500;this.dpr=1;this.prevTime=0;
    this.canvas.addEventListener('pointerdown',e=>{this.drag={x:e.clientX,y:e.clientY,ox:e.clientX,oy:e.clientY};this.moved=false;canvas.setPointerCapture(e.pointerId)});
    this.canvas.addEventListener('pointermove',e=>{if(!this.drag)return;let dx=e.clientX-this.drag.x,dy=e.clientY-this.drag.y;this.drag.x=e.clientX;this.drag.y=e.clientY;if(Math.abs(e.clientX-this.drag.ox)+Math.abs(e.clientY-this.drag.oy)>6)this.moved=true;if(this.moved){this.yaw+=dx*.009;this.pitch=clamp(this.pitch+dy*.006,.38,1.34)}});
    this.canvas.addEventListener('pointerup',e=>{if(!this.drag)return;const clicked=!this.moved;this.drag=null;if(clicked){const r=canvas.getBoundingClientRect(),p=[e.clientX-r.left,e.clientY-r.top];for(let i=this.hitZones.length-1;i>=0;i--)if(pointInPolygon(p,this.hitZones[i].poly)){onSlotClick(this.hitZones[i].slot);break}}});
    this.canvas.addEventListener('wheel',e=>{e.preventDefault();this.zoom=clamp(this.zoom*(e.deltaY>0?.91:1.09),.58,1.85)},{passive:false});
    this.resizeObserver=new ResizeObserver(()=>this.resize());this.resizeObserver.observe(canvas);this.resize();
    requestAnimationFrame(t=>this.tick(t));
  }
  setState(state){this.state=state}
  cameraReset(){this.yaw=-0.58;this.pitch=0.88;this.zoom=1}
  zoomBy(mult){this.zoom=clamp(this.zoom*mult,.58,1.85)}
  resize(){const r=this.canvas.getBoundingClientRect();this.width=r.width||800;this.height=r.height||500;this.dpr=Math.min(window.devicePixelRatio||1,2);this.canvas.width=Math.floor(this.width*this.dpr);this.canvas.height=Math.floor(this.height*this.dpr);this.ctx.setTransform(this.dpr,0,0,this.dpr,0,0)}
  proj(p){const [x,y,z]=p,c=Math.cos(this.yaw),s=Math.sin(this.yaw),cp=Math.cos(this.pitch),sp=Math.sin(this.pitch);
    const rx=x*c-z*s,rz=x*s+z*c;
    const depth=rz*cp+y*sp;const size=Math.min(this.width/29.0,this.height/20.0)*this.zoom;
    const perspective=1/(1+depth*.013); // mild depth scaling, keeps wide views usable
    return {x:this.width*.5+rx*size*perspective,y:this.height*.565-(y*cp-rz*sp)*size*perspective,depth:rz,size:size*perspective};
  }
  face(points,fill,stroke=null,alpha=1){this.faces.push({points,fill,stroke,alpha,layer:Math.max(...points.map(p=>p[1]))<=.09?0:1,depth:points.reduce((s,p)=>s+this.proj(p).depth,0)/points.length})}
  box(x,y,z,w,h,d,base,top){
    const xa=x-w/2,xb=x+w/2,ya=y,yb=y+h,za=z-d/2,zb=z+d/2;
    const p=[ [xa,ya,za],[xb,ya,za],[xb,ya,zb],[xa,ya,zb],[xa,yb,za],[xb,yb,za],[xb,yb,zb],[xa,yb,zb] ];
    this.face([p[0],p[1],p[2],p[3]],shade(base,.43));
    this.face([p[0],p[1],p[5],p[4]],shade(base,.78));
    this.face([p[1],p[2],p[6],p[5]],shade(base,.7));
    this.face([p[2],p[3],p[7],p[6]],shade(base,.62));
    this.face([p[3],p[0],p[4],p[7]],shade(base,.58));
    this.face([p[4],p[5],p[6],p[7]],top||shade(base,1.1));
  }
  plane(cx,cy,cz,w,d,color){this.face([[cx-w/2,cy,cz-d/2],[cx+w/2,cy,cz-d/2],[cx+w/2,cy,cz+d/2],[cx-w/2,cy,cz+d/2]],color)}
  stroke(a,b,color,width=1){this.lines.push({a,b,color,width})}
  label(text,point,color='#e7f8f4',size=12,bg=true){this.labels.push({text,point,color,size,bg})}
  disk(x,y,z,r,color,steps=12){const pts=[];for(let i=0;i<steps;i++){let a=i*2*Math.PI/steps;pts.push([x+Math.cos(a)*r,y,z+Math.sin(a)*r])}this.face(pts,color)}
  tree(x,z,sc=1){this.box(x,.01,z,.28*sc,1.2*sc,.28*sc,'#5b4638');this.disk(x,1.2*sc,z,.8*sc,'#1f7b6a');this.disk(x,1.36*sc,z,.62*sc,'#249482')}
  car(cid,x,z){
    const idx=Math.max(0,(Number(cid.split('-').at(-1))||1)-1)%PALETTE.length,color=PALETTE[idx];
    this.box(x,0.11,z,1.35,.37,2.1,color);this.box(x,.46,z-.14,1.12,.40,1.16,'#1e394a','#3f7785');
    this.box(x,.855,z-.14,.90,.03,.95,'#254353','#52838d');
    for(const side of [-1,1]){this.box(x+side*.60,.05,z-.7,.2,.28,.44,'#141d2b');this.box(x+side*.60,.05,z+.7,.2,.28,.44,'#141d2b')}
    this.box(x-.41,.36,z+1.03,.22,.11,.04,'#ffddaa');this.box(x+.41,.36,z+1.03,.22,.11,.04,'#ffddaa');
  }
  boom(side,angle){
    let x=side==='entry'?-6.2:6.2,z=4.25,dir=side==='entry'?1:-1;
    this.box(x,0,z,.38,1.04,.42,'#f5efe5','#d9e9ea');
    const t=angle*Math.PI/180,base=[x,.99,z],tip=[x+dir*Math.cos(t)*2.25,.99+Math.sin(t)*2.25,z];
    this.stroke(base,tip,'#eaf3f5',10);
    for(let i=0;i<5;i+=2){let a=i/5,b=(i+1)/5;this.stroke([lerp(base[0],tip[0],a),lerp(base[1],tip[1],a),z+.015],[lerp(base[0],tip[0],b),lerp(base[1],tip[1],b),z+.015],'#e56c69',6)}
    this.disk(x,1.02,z,.17,'#49bed1');
  }
  makeWorld(dt){
    this.faces=[];this.lines=[];this.labels=[];this.hitZones=[];
    let st=this.state||{},slots=st.slots||{},sensors=st.sensors||{},gateIn=st.entry||{state:'CLOSED',car:null,A:false,B:false},gateOut=st.exit||{state:'CLOSED',car:null,A:false,B:false};
    const SLOT_X=positions(slots);
    // Park, surrounding landscape, roads. All objects have explicit 3D dimensions.
    this.box(0,-.26,0,24,.18,18,'#153c3c','#1b514a');
    this.box(0,-.15,0,16.6,.14,11.2,'#344553','#384f58');
    this.plane(0,.01,3.9,15.6,3.7,'#273741');
    this.plane(0,.015,-1.6,15.6,5.2,'#354852');
    this.plane(0,.022,-4.8,15.6,.1,'#8aa8a0');
    for(let i=-7;i<=7;i+=2){this.plane(i,.03,4.65,.75,.085,'#d8ce95')}
    this.plane(0,.02,2.1,15.0,.065,'#8595a0');
    for(let i=-7;i<=7;i+=2.35){this.box(i,.01,-5.5,.1,.43,.11,'#335f5d');}
    for(const key of Object.keys(slots)){const x=SLOT_X[key],occupied=!!slots[key],fault=sensors['IR_'+key]===null;
      this.plane(x,.037,-1.75,2.25,4.3,occupied?'#3c4645':fault?'#623f45':'#284c4e');
      const c=fault?'#e66d75':occupied?'#e9ad6c':'#50bb9e';
      this.plane(x-1.1,.042,-1.75,.085,4.35,c);this.plane(x+1.1,.042,-1.75,.085,4.35,c);
      this.plane(x,.043,-3.9,2.25,.085,c);
      this.box(x+1.0,.05,-3.5,.25,.55,.25,'#152b35','#123d40');
      this.disk(x+1.0,.65,-3.5,.14,fault?'#f6656d':occupied?'#f5aa61':'#50e1b7');
      this.label(key,[x,.04,-1.7],'#e8f5f4',15,true);
      this.label(fault?'SENSOR ERROR':occupied?'CÓ XE':'TRỐNG',[x,.04,-.85],fault?'#ff858d':occupied?'#ffc187':'#64f0c4',10,true);
    }
    // Entry/exit lane markings and directional arrows.
    for(const x of [-4.7,4.7]){this.plane(x-1.25,.026,4.6,.08,3.0,'#b9c1bc');this.plane(x+1.25,.026,4.6,.08,3.0,'#b9c1bc')}
    this.label('ENTRANCE / IN',[-4.7,.08,6.3],'#79e9d1',10,true);this.label('EXIT / OUT',[4.7,.08,6.3],'#99c9ef',10,true);
    // Security kiosk, lampposts, greenery and nonfunctional decorations.
    this.box(-8.0,.02,2.7,1.7,1.5,1.8,'#62757b','#93a9ae');this.box(-8.0,1.53,2.7,2,.19,2,'#16404e','#1c5963');this.box(-7.14,.74,2.8,.06,.64,.78,'#19445c','#77a0af');
    this.box(7.95,.02,-3.25,1.2,.78,1.2,'#245166','#2b6a76');
    this.label('SMART PARKING',[0,.4,-5.2],'#a7f0e0',12,true);
    for(const [x,z,s] of [[-10,-4.8,1.0],[10,-5,1.1],[-10,6.5,.9],[10,6.5,.9],[-9,-.5,.7],[9,-.1,.8]])this.tree(x,z,s);
    this.box(-7.3,.01,-4.7,.17,2.7,.17,'#8bada7');this.box(7.3,.01,-4.7,.17,2.7,.17,'#8bada7');
    this.disk(-7.3,2.8,-4.7,.36,'#b2fff1');this.disk(7.3,2.8,-4.7,.36,'#b2fff1');
    // Animated car positions derived only from device state (authoritative backend).
    const goals=new Map();
    for(const [key,cid] of Object.entries(slots)){if(cid)goals.set(cid,{x:SLOT_X[key],z:-1.7})}
    for(const cid of (st.pending||[]))goals.set(cid,{x:-4.7,z:1.35});
    if(gateIn.car)goals.set(gateIn.car,{x:-4.7,z:gateIn.A?5.55:3.4});
    if(gateOut.car)goals.set(gateOut.car,{x:4.7,z:gateOut.A?2.7:5.1});
    for(const [cid,goal] of goals){let existing=this.cars.get(cid);if(!existing)existing={x:goal.x,z:goal.z};const smooth=1-Math.pow(.003,dt/1000);existing.x=lerp(existing.x,goal.x,smooth);existing.z=lerp(existing.z,goal.z,smooth);this.cars.set(cid,existing)}
    for(const cid of Array.from(this.cars.keys()))if(!goals.has(cid))this.cars.delete(cid);
    for(const [cid,pos] of this.cars)this.car(cid,pos.x,pos.z);
    // Gate sensors and traffic-control equipment.
    for(const [x,z,name] of [[-4.7,5.35,'IN_A'],[-4.7,3.2,'IN_B'],[4.7,3.2,'OUT_A'],[4.7,5.35,'OUT_B']]){
      const bad=sensors[name]===null,on=sensors[name]===1;
      const atx=x+(x<0?1.35:-1.35);
      this.box(atx,.03,z,.22,.36,.22,'#294b5c','#356579');
      this.disk(atx,.42,z,.14,bad?'#ff626c':on?'#f8b45b':'#47e3bc');
      this.label(name,[atx,.65,z],bad?'#ff8686':on?'#ffc078':'#9cd9cf',9,true);
    }
    this.gateAngles.entry=lerp(this.gateAngles.entry,gateIn.state==='OPEN'?89:0,1-Math.pow(.006,dt/1000));
    this.gateAngles.exit=lerp(this.gateAngles.exit,gateOut.state==='OPEN'?89:0,1-Math.pow(.006,dt/1000));
    this.boom('entry',this.gateAngles.entry);this.boom('exit',this.gateAngles.exit);
  }
  render(){
    const ctx=this.ctx,w=this.width,h=this.height;
    const grd=ctx.createLinearGradient(0,0,w,h);grd.addColorStop(0,'#1a3b4b');grd.addColorStop(.5,'#112a3a');grd.addColorStop(1,'#091d2b');ctx.fillStyle=grd;ctx.fillRect(0,0,w,h);
    ctx.save();ctx.globalAlpha=.16;ctx.strokeStyle='#63d4b4';ctx.lineWidth=.5;
    for(let i=-20;i<=20;i++){const p1=this.proj([i,-.45,-16]),p2=this.proj([i,-.45,16]);ctx.beginPath();ctx.moveTo(p1.x,p1.y);ctx.lineTo(p2.x,p2.y);ctx.stroke()}
    for(let j=-16;j<=16;j++){const p1=this.proj([-20,-.45,j]),p2=this.proj([20,-.45,j]);ctx.beginPath();ctx.moveTo(p1.x,p1.y);ctx.lineTo(p2.x,p2.y);ctx.stroke()}ctx.restore();
    this.faces.sort((a,b)=>a.layer-b.layer||a.depth-b.depth);
    for(const f of this.faces){const pts=f.points.map(p=>this.proj(p));ctx.beginPath();ctx.moveTo(pts[0].x,pts[0].y);for(let i=1;i<pts.length;i++)ctx.lineTo(pts[i].x,pts[i].y);ctx.closePath();ctx.globalAlpha=f.alpha;ctx.fillStyle=f.fill;ctx.fill();ctx.lineWidth=.6;ctx.strokeStyle=f.stroke||'rgba(16,31,37,.3)';ctx.stroke()}
    ctx.globalAlpha=1;
    for(const ln of this.lines){const a=this.proj(ln.a),b=this.proj(ln.b);ctx.lineCap='round';ctx.beginPath();ctx.moveTo(a.x,a.y);ctx.lineTo(b.x,b.y);ctx.strokeStyle=ln.color;ctx.lineWidth=ln.width*this.zoom*.92;ctx.stroke()}
    // Projected labels, pin backgrounds, and pick areas are tied to 3D world coordinates.
    for(const l of this.labels){const p=this.proj(l.point),size=clamp(l.size*this.zoom,.75*l.size,1.3*l.size);ctx.font=`700 ${size}px system-ui`;ctx.textAlign='center';ctx.textBaseline='middle';const wid=ctx.measureText(l.text).width;let x=p.x,y=p.y;
      if(l.bg){ctx.fillStyle='rgba(6,24,31,.78)';rounded(ctx,x-wid/2-6,y-size/2-4,wid+12,size+8,4);ctx.fill()}
      ctx.shadowColor='rgba(0,0,0,.6)';ctx.shadowBlur=4;ctx.fillStyle=l.color;ctx.fillText(l.text,x,y+.5);ctx.shadowBlur=0;
    }
    for(const [slot,x] of Object.entries(positions(this.state?.slots||{}))){const pts=[[x-1.1,.09,-3.9],[x+1.1,.09,-3.9],[x+1.1,.09,.4],[x-1.1,.09,.4]].map(p=>this.proj(p));this.hitZones.push({slot,poly:pts.map(p=>[p.x,p.y])})}
    const vignette=ctx.createRadialGradient(w/2,h/2,Math.min(w,h)*.25,w/2,h/2,Math.max(w,h)*.77);vignette.addColorStop(0,'#0b1c2700');vignette.addColorStop(1,'#030c1d7a');ctx.fillStyle=vignette;ctx.fillRect(0,0,w,h)
  }
  tick(t){const dt=clamp(t-this.prevTime||16,8,75);this.prevTime=t;this.makeWorld(dt);this.render();requestAnimationFrame(x=>this.tick(x))}
}
function rounded(ctx,x,y,w,h,r){r=Math.min(r,w/2,h/2);ctx.beginPath();ctx.moveTo(x+r,y);ctx.lineTo(x+w-r,y);ctx.quadraticCurveTo(x+w,y,x+w,y+r);ctx.lineTo(x+w,y+h-r);ctx.quadraticCurveTo(x+w,y+h,x+w-r,y+h);ctx.lineTo(x+r,y+h);ctx.quadraticCurveTo(x,y+h,x,y+h-r);ctx.lineTo(x,y+r);ctx.quadraticCurveTo(x,y,x+r,y);ctx.closePath()}
function pointInPolygon([px,py],poly){let inside=false;for(let i=0,j=poly.length-1;i<poly.length;j=i++){const [xi,yi]=poly[i],[xj,yj]=poly[j];if((yi>py)!==(yj>py)&&px<(xj-xi)*(py-yi)/(yj-yi)+xi)inside=!inside}return inside}
