import React from 'react';
import {AbsoluteFill, Img, interpolate, useCurrentFrame, Easing} from 'remotion';
import {F,FPS,clamp,T,W,H,pop,fade,fmt,src,KenBurns,Stripes,Pill,GRADE} from './lib.jsx';

const Caption=({b,f})=>b.cap?<div style={{position:'absolute',left:110,top:110}}><Pill f={f} at={4} style={{fontSize:54,borderColor:T.acc}}>{b.cap}</Pill></div>:null;
const Credit=({b})=>b.credit?<div style={{position:'absolute',right:40,top:30,color:'rgba(255,246,230,0.55)',fontFamily:T.body,fontSize:22}}>{b.credit}</div>:null;
const Big=({text,f,at=6,size=170,style})=>{const k=pop(f,at,13,150); return <div style={{fontFamily:T.head,fontWeight:700,fontSize:size,lineHeight:1.0,color:T.ink,textTransform:'uppercase',letterSpacing:2,textShadow:'0 8px 0 rgba(0,0,0,0.55), 0 0 40px rgba(0,0,0,0.6)',transform:'scale('+(0.7+0.3*k)+')',opacity:Math.min(1,k*1.4),transformOrigin:'left center',...style}}>{text}</div>;};

const Photo=({b,dur})=>{const f=useCurrentFrame();
  return <AbsoluteFill><KenBurns img={b.img} dur={dur} dir={b.dir||1} dark={b.big||b.tags?0.25:0} focus={b.focus}/>
    <Caption b={b} f={f}/>
    {b.big&&<div style={{position:'absolute',left:120,top:b.bigTop||430,maxWidth:1500}}><Big text={b.big} f={f} size={b.bigSize||170} style={{textTransform:'none'}}/>{b.sub&&<div style={{marginTop:24,opacity:fade(f,14),fontFamily:T.body,fontWeight:700,fontSize:56,color:T.acc,textShadow:'0 4px 12px #000'}}>{b.sub}</div>}</div>}
    {b.tags&&<div style={{position:'absolute',right:120,top:300,display:'flex',flexDirection:'column',gap:26,alignItems:'flex-end'}}>{b.tags.map((t,i)=><Pill key={i} f={f} at={8+i*9} style={{fontSize:54,background:'rgba(194,54,42,0.88)',borderColor:'#FFD9A0'}}>{t}</Pill>)}</div>}
    {b.stamp&&(()=>{const k=pop(f,10,9,220); return <div style={{position:'absolute',right:180,top:260,transform:'rotate(-9deg) scale('+(2-k)+')',opacity:Math.min(1,k),border:'12px solid #F2A23A',borderRadius:22,padding:'26px 50px',color:'#F2A23A',fontFamily:T.head,fontWeight:700,fontSize:120,lineHeight:1.0,textAlign:'center',background:'rgba(18,13,9,0.82)',boxShadow:'0 20px 60px rgba(0,0,0,0.6)'}}>{b.stamp.split('\n').map((l,i)=><div key={i} style={{fontSize:i?90:120}}>{l}</div>)}</div>;})()}
    <Credit b={b}/>
  </AbsoluteFill>;};

const Mosaic=({b,dur})=>{const f=useCurrentFrame(); const imgs=b.imgs; const cols=3, gw=W/cols, gh=H/2;
  return <AbsoluteFill style={{background:T.dark}}>
    {imgs.map((im,i)=>{const k=pop(f,i*5,14,160); const z=interpolate(f,[0,F(dur)],[1.04,1.14],clamp);
      return <div key={i} style={{position:'absolute',left:(i%cols)*gw+8,top:Math.floor(i/cols)*gh+8,width:gw-16,height:gh-16,overflow:'hidden',borderRadius:10,opacity:k,transform:'scale('+(0.85+0.15*k)+')'}}>
        <Img src={src(im)} style={{width:'100%',height:'100%',objectFit:'cover',transform:'scale('+z+')',filter:GRADE}}/></div>;})}
    <AbsoluteFill style={{background:'radial-gradient(ellipse at 50% 50%, rgba(10,6,3,0.55) 0%, rgba(10,6,3,0.25) 60%)'}}/>
    {b.title&&<AbsoluteFill style={{alignItems:'center',justifyContent:'center',flexDirection:'column'}}>
      <div style={{background:'rgba(18,13,9,0.82)',padding:'40px 90px',borderRadius:22,border:'5px solid '+T.acc,transform:'scale('+pop(f,16,12,140)+')',textAlign:'center'}}>
        <div style={{fontFamily:T.head,fontWeight:700,fontSize:190,color:T.ink,lineHeight:1}}>{b.title}</div>
        {b.sub&&<div style={{fontFamily:T.body,fontWeight:700,fontSize:56,color:T.acc,marginTop:14}}>{b.sub}</div>}
      </div></AbsoluteFill>}
  </AbsoluteFill>;};

const TitleCard=({b,dur})=>{const f=useCurrentFrame();
  return <AbsoluteFill style={{background:'radial-gradient(ellipse at 30% 30%, #3A2616 0%, '+T.dark+' 70%)'}}>
    {b.img&&<KenBurns img={b.img} dur={dur} dark={0.62} blur={b.blur||3}/>}
    <AbsoluteFill style={{justifyContent:'center',paddingLeft:180,paddingBottom:120}}>
      {b.kicker&&<div style={{fontFamily:T.body,fontWeight:800,fontSize:56,color:T.acc,letterSpacing:6,textTransform:'uppercase',opacity:fade(f,2),marginBottom:20}}>{b.kicker}</div>}
      {b.lines.map((l,i)=><Big key={i} text={l} f={f} at={6+i*8} size={b.size||180}/>)}
      <Stripes style={{marginTop:46,opacity:fade(f,16)}} w={interpolate(f,[10,30],[0,560],{...clamp,easing:Easing.out(Easing.cubic)})}/>
    </AbsoluteFill></AbsoluteFill>;};

const Rank=({b,dur})=>{const f=useCurrentFrame(); const k=pop(f,3,10,160); const k2=pop(f,14,14,150);
  return <AbsoluteFill><KenBurns img={b.img} dur={dur} dir={-1} focus={b.focus}/>
    <AbsoluteFill style={{background:'linear-gradient(90deg, rgba(10,6,3,0.85) 0%, rgba(10,6,3,0.35) 45%, rgba(0,0,0,0) 70%)'}}/>
    <div style={{position:'absolute',left:140,top:250,transform:'scale('+k+') rotate('+(1-k)*-10+'deg)',transformOrigin:'left center'}}>
      <div style={{fontFamily:T.head,fontWeight:700,fontSize:110,color:T.acc,letterSpacing:14,lineHeight:1}}>PLATZ</div>
      <div style={{fontFamily:T.head,fontWeight:700,fontSize:430,color:T.ink,lineHeight:0.9,textShadow:'0 14px 0 #C2362A, 0 0 50px rgba(0,0,0,0.6)'}}>{b.rank}</div>
    </div>
    <div style={{position:'absolute',left:150,top:860,opacity:k2,transform:'translateX('+(1-k2)*-80+'px)'}}>
      <Stripes w={520} h={12} gap={7}/>
      <div style={{fontFamily:T.head,fontWeight:700,fontSize:120,color:T.ink,marginTop:24,textTransform:'uppercase',textShadow:'0 6px 0 rgba(0,0,0,0.5)'}}>{b.name}</div>
      {b.sub&&<div style={{fontFamily:T.body,fontWeight:700,fontSize:50,color:T.acc,marginTop:6}}>{b.sub}</div>}
    </div></AbsoluteFill>;};

const Spec=({b,dur})=>{const f=useCurrentFrame(); const kc=pop(f,2,14,150);
  return <AbsoluteFill><KenBurns img={b.img} dur={dur} focus={b.focus||'35% 50%'}/>
    <AbsoluteFill style={{background:'linear-gradient(270deg, rgba(10,6,3,0.8) 0%, rgba(10,6,3,0.2) 50%, rgba(0,0,0,0) 70%)'}}/>
    <div style={{position:'absolute',right:120,top:150,width:1020,background:T.card,borderRadius:26,border:'4px solid rgba(242,162,58,0.85)',padding:'44px 56px',transform:'translateX('+(1-kc)*600+'px)',boxShadow:'0 20px 60px rgba(0,0,0,0.6)'}}>
      <div style={{fontFamily:T.head,fontWeight:700,fontSize:78,color:T.ink,textTransform:'uppercase'}}>{b.title}</div>
      <Stripes w={360} h={9} gap={5} style={{margin:'14px 0 26px'}}/>
      {b.rows.map((r,i)=>{const k=pop(f,10+i*8,14,170); return <div key={i} style={{display:'flex',justifyContent:'space-between',alignItems:'baseline',padding:'18px 0',borderBottom:i<b.rows.length-1?'2px solid rgba(255,246,230,0.15)':'none',opacity:k,transform:'translateX('+(1-k)*60+'px)'}}>
        <div style={{fontFamily:T.body,fontWeight:600,fontSize:44,color:'rgba(255,246,230,0.75)'}}>{r.k}</div>
        <div style={{fontFamily:T.head,fontWeight:700,fontSize:64,color:r.hl?T.acc:T.ink}}>{r.v}</div></div>;})}
    </div></AbsoluteFill>;};

const Counter=({b,dur})=>{const f=useCurrentFrame(); const p=interpolate(f,[6,Math.min(F(dur)-10,F(1.8))],[0,1],{...clamp,easing:Easing.out(Easing.cubic)}); const v=b.value*p;
  return <AbsoluteFill style={{background:'radial-gradient(ellipse at 50% 40%, #3A2616 0%, '+T.dark+' 70%)'}}>
    {b.img&&<KenBurns img={b.img} dur={dur} dark={0.6} blur={2}/>}
    <AbsoluteFill style={{alignItems:'center',justifyContent:'center',flexDirection:'column',paddingBottom:120}}>
      {b.label&&<div style={{fontFamily:T.body,fontWeight:800,fontSize:62,color:T.acc,letterSpacing:5,textTransform:'uppercase',opacity:fade(f,0)}}>{b.label}</div>}
      <div style={{fontFamily:T.head,fontWeight:700,fontSize:b.size||300,color:T.ink,lineHeight:1.05,textShadow:'0 12px 0 #C2362A, 0 0 60px rgba(0,0,0,0.7)',fontVariantNumeric:'tabular-nums'}}>{fmt(v,b.dec||0)}{b.unit?<span style={{fontSize:(b.size||300)*0.45}}>{' '+b.unit}</span>:null}</div>
      {b.sub&&<div style={{marginTop:20}}><Pill f={f} at={F(1.4)} style={{fontSize:54}}>{b.sub}</Pill></div>}
    </AbsoluteFill></AbsoluteFill>;};

const Compare=({b,dur})=>{const f=useCurrentFrame(); const half=W/2;
  const side=(s,i)=>{const k=pop(f,i*7,14,160); const z=interpolate(f,[0,F(dur)],[1.05,1.15],clamp);
    return <div key={i} style={{position:'absolute',left:i*half,top:0,width:half,height:H,overflow:'hidden',transform:'translateY('+(1-k)*(i?1:-1)*300+'px)',opacity:k}}>
      <Img src={src(s.img)} style={{width:'100%',height:'100%',objectFit:'cover',objectPosition:s.focus||'50% 50%',transform:'scale('+z+')',filter:GRADE+(s.dim?' grayscale(0.6) brightness(0.7)':'')}}/>
      <AbsoluteFill style={{background:'linear-gradient(0deg, rgba(10,6,3,0.9) 0%, rgba(10,6,3,0.1) 55%)'}}/>
      <div style={{position:'absolute',left:0,right:0,top:120,textAlign:'center'}}><Pill f={f} at={8+i*6} style={{fontSize:50}}>{s.name}</Pill></div>
      <div style={{position:'absolute',left:0,right:0,top:690,textAlign:'center',fontFamily:T.head,fontWeight:700,fontSize:210,lineHeight:1,color:s.win?T.acc:T.ink,textShadow:'0 10px 0 rgba(0,0,0,0.5)',transform:'scale('+pop(f,14+i*6,12,170)+')'}}>{s.value}</div>
      {s.sub&&<div style={{position:'absolute',left:0,right:0,top:935,textAlign:'center',fontFamily:T.body,fontWeight:700,fontSize:50,color:'rgba(255,246,230,0.85)'}}>{s.sub}</div>}
    </div>;};
  const kv=pop(f,12,9,200);
  return <AbsoluteFill style={{background:T.dark}}>{b.sides.map(side)}
    <div style={{position:'absolute',left:half-8,top:0,width:16,height:H,background:T.acc}}/>
    <div style={{position:'absolute',left:half-130,top:H/2-230,width:260,height:260,borderRadius:'50%',background:'#C2362A',border:'8px solid '+T.ink,display:'flex',alignItems:'center',justifyContent:'center',fontFamily:T.head,fontWeight:700,fontSize:120,color:T.ink,transform:'scale('+kv+')'}}>{b.vs||'VS'}</div>
  </AbsoluteFill>;};

const Timeline=({b,dur})=>{const f=useCurrentFrame(); const a=b.from, z=b.to; const L=260, R=W-260, Y=640;
  const span=Math.max(1,z-a); const p=interpolate(f,[6,Math.max(7,Math.min(F(dur)-6,F(2.6)))],[0,1],{...clamp,easing:Easing.inOut(Easing.cubic)}); const xr=L+(R-L)*p; const yr=Math.round(a+(z-a)*p);
  return <AbsoluteFill style={{background:T.dark}}>
    {b.img&&<KenBurns img={b.img} dur={dur} dark={0.66} blur={2}/>}
    {b.title&&<div style={{position:'absolute',left:L,top:150,fontFamily:T.head,fontWeight:700,fontSize:96,color:T.ink,textTransform:'uppercase',opacity:fade(f,0)}}>{b.title}</div>}
    <div style={{position:'absolute',left:L,top:Y,width:R-L,height:14,background:'rgba(255,246,230,0.2)',borderRadius:7}}/>
    <div style={{position:'absolute',left:L,top:Y,width:xr-L,height:14,background:'linear-gradient(90deg,#F2A23A,#C2362A)',borderRadius:7}}/>
    <div style={{position:'absolute',left:xr-26,top:Y-19,width:52,height:52,borderRadius:'50%',background:T.ink,border:'8px solid #C2362A'}}/>
    <div style={{position:'absolute',left:xr-160,top:Y-190,width:320,textAlign:'center',fontFamily:T.head,fontWeight:700,fontSize:120,color:T.acc,fontVariantNumeric:'tabular-nums'}}>{yr}</div>
    {(b.marks||[]).map((m,i)=>{const mx=L+(R-L)*(m.y-a)/span; const on=xr>=mx-2; const k=on?pop(f,Math.round(6+(F(2.6)-12)*(m.y-a)/span),12,180):0;
      return <div key={i} style={{position:'absolute',left:mx-240,top:Y+60,width:480,textAlign:'center',opacity:k,transform:'translateY('+(1-k)*40+'px)'}}>
        <div style={{width:6,height:60,background:T.acc,margin:'0 auto 14px'}}/>
        <div style={{fontFamily:T.head,fontWeight:700,fontSize:70,color:T.ink}}>{m.yl||m.y}</div>
        <div style={{fontFamily:T.body,fontWeight:700,fontSize:42,color:'rgba(255,246,230,0.85)',marginTop:4}}>{m.label}</div></div>;})}
  </AbsoluteFill>;};

const Mystery=({b,dur})=>{const f=useCurrentFrame(); const pulse=1+0.05*Math.sin(f/5);
  return <AbsoluteFill style={{background:'#000'}}>
    <AbsoluteFill style={{overflow:'hidden'}}><Img src={src(b.img)} style={{width:'100%',height:'100%',objectFit:'cover',filter:'brightness(0.12) contrast(1.6) blur(22px) grayscale(1)',transform:'scale('+interpolate(f,[0,F(dur)],[1.1,1.25])+')'}}/></AbsoluteFill>
    <AbsoluteFill style={{background:'radial-gradient(ellipse at 50% 50%, rgba(242,162,58,0.20) 0%, rgba(0,0,0,0) 55%)'}}/>
    <AbsoluteFill style={{alignItems:'center',justifyContent:'center',flexDirection:'column',paddingBottom:140}}>
      <div style={{fontFamily:T.head,fontWeight:700,fontSize:120,color:T.acc,letterSpacing:16,opacity:fade(f,0)}}>PLATZ 1</div>
      <div style={{fontFamily:T.head,fontWeight:700,fontSize:480,color:T.ink,lineHeight:1,transform:'scale('+pop(f,6,9,160)*pulse+')',textShadow:'0 14px 0 #C2362A'}}>?</div>
      {b.sub&&<Pill f={f} at={14} style={{fontSize:60}}>{b.sub}</Pill>}
    </AbsoluteFill></AbsoluteFill>;};

export const SCENES={photo:Photo,mosaic:Mosaic,title:TitleCard,rank:Rank,spec:Spec,counter:Counter,compare:Compare,timeline:Timeline,mystery:Mystery};
