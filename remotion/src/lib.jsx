import React from 'react';
import {AbsoluteFill, Img, staticFile, interpolate, spring, useCurrentFrame, delayRender, continueRender, random} from 'remotion';
export const FPS=30; export const F=(s)=>Math.round(s*FPS);
export const clamp={extrapolateLeft:'clamp',extrapolateRight:'clamp'};
export const W=2560, H=1440;
export const T={acc:'#F2A23A',acc2:'#D9482B',ink:'#FFF6E6',dark:'#120D09',card:'rgba(18,13,9,0.78)',bg_glow:'#3A2616',head:'Oswald',body:'Inter'};
export const GRADE='sepia(0.22) saturate(1.08) contrast(1.06) brightness(0.97)';
export const DEFAULT_VARIETY={
  theme:T,
  stripes:['#F2A23A','#E36B2C','#C2362A'],
  grade:GRADE,
  tint:'linear-gradient(180deg, rgba(255,170,80,0.05), rgba(255,120,40,0.04))',
  hud:'ribbon',
  intro:'left_editorial',
  motion:'zoom_pan',
};
export const resolveVariety=(v)=>{
  if(!v||typeof v!=='object') return DEFAULT_VARIETY;
  return {
    theme:{...T,...(v.theme||{})},
    stripes:Array.isArray(v.stripes)&&v.stripes.length?v.stripes:DEFAULT_VARIETY.stripes,
    grade:v.grade||GRADE,
    tint:v.tint||DEFAULT_VARIETY.tint,
    hud:v.hud||'ribbon',
    intro:v.intro||'left_editorial',
    motion:v.motion||'zoom_pan',
  };
};
export const VarietyContext=React.createContext(DEFAULT_VARIETY);
export const useVariety=()=>React.useContext(VarietyContext);

const FONTS={Oswald:'oswald.ttf',Inter:'inter.ttf',Playfair:'playfair.ttf',Russo:'russo.ttf'};
const fh=typeof window!=='undefined'?delayRender('fonts'):null;
if(typeof window!=='undefined'){Promise.all(Object.entries(FONTS).map(([n,f])=>new FontFace(n,'url('+staticFile(f)+')',{weight:'100 900'}).load().then(ff=>document.fonts.add(ff)).catch(e=>console.error('font',n,e)))).then(()=>continueRender(fh));}
export const pop=(f,at=0,d=12,s=170)=>spring({frame:f-at,fps:FPS,config:{damping:d,stiffness:s,mass:0.7}});
export const fade=(f,at=0,d=8)=>interpolate(f,[at,at+d],[0,1],clamp);
export const fmt=(n,dec=0)=>Number(n).toLocaleString('de-DE',{minimumFractionDigits:dec,maximumFractionDigits:dec});
export const src=(p)=>staticFile(p);

export const KenBurns=({img,dur,dir=1,dark=0,focus='50% 50%',blur=0,zoom=[1.06,1.2]})=>{
  const {grade,motion}=useVariety();
  const f=useCurrentFrame(); const p=f/Math.max(1,F(dur));
  const D=Math.max(0.1,dur);
  let ps=1, px=0, py=0;
  if(motion==='zoom_pan'){
    const n=Math.floor(D/3.2); const step=n>0?Math.min(n,Math.floor((f/FPS)/(D/(n+1)))):0;
    const P=[[1,0,0],[1.08,-50,-20],[1.04,40,14],[1.1,30,-26]];
    [ps,px,py]=P[step%P.length];
  } else if(motion==='editorial_slide'){
    const n=Math.floor(D/3.6); const step=n>0?Math.min(n,Math.floor((f/FPS)/(D/(n+1)))):0;
    const P=[[1.02,0,0],[1.07,-42,0],[1.05,36,-10]];
    [ps,px,py]=P[step%P.length];
  }
  const zRange=motion==='drift_cut'?[1.04,1.15]:zoom;
  const s=interpolate(p,[0,1],dir>0?zRange:[zRange[1],zRange[0]])*ps;
  const xSpan=motion==='drift_cut'?46:30;
  const x=interpolate(p,[0,1],[-xSpan*dir,xSpan*dir]);
  const y=interpolate(p,[0,1],motion==='drift_cut'?[4,-6]:[10,-14]);
  return <AbsoluteFill style={{overflow:'hidden',background:'#000'}}>
    <Img src={src(img)} style={{width:'100%',height:'100%',objectFit:'cover',objectPosition:focus,transform:'translate('+(x+px)+'px,'+(y+py)+'px) scale('+s+')',filter:grade+(blur?' blur('+blur+'px)':'')}}/>
    {dark>0&&<AbsoluteFill style={{background:'rgba(10,6,3,'+dark+')'}}/>}
  </AbsoluteFill>;
};
export const Grain=()=>{
  const {tint}=useVariety();
  const f0=useCurrentFrame(); const f=Math.floor(f0/2); const x=Math.floor(random('gx'+f)*512), y=Math.floor(random('gy'+f)*512);
  return <AbsoluteFill style={{pointerEvents:'none'}}>
    <AbsoluteFill style={{backgroundImage:'url('+src('grain.png')+')',backgroundPosition:x+'px '+y+'px',opacity:0.055,mixBlendMode:'overlay'}}/>
    <AbsoluteFill style={{background:'radial-gradient(ellipse at 50% 45%, rgba(0,0,0,0) 55%, rgba(8,4,0,0.55) 100%)'}}/>
    <AbsoluteFill style={{background:tint,mixBlendMode:'soft-light'}}/>
  </AbsoluteFill>;
};
export const Stripes=({w=420,h=14,gap=8,style})=>{
  const {stripes,hud}=useVariety();
  if(hud==='minimal_pill'){
    return <div style={{width:w,height:Math.max(6,h-4),background:'linear-gradient(90deg,'+stripes[0]+','+stripes[stripes.length-1]+')',borderRadius:999,...style}}/>;
  }
  if(hud==='editorial_bar'){
    return <div style={{display:'flex',gap:10,alignItems:'center',...style}}>
      <div style={{width:Math.round(w*0.65),height:Math.max(8,h-2),background:stripes[0],borderRadius:2}}/>
      <div style={{width:Math.round(w*0.25),height:Math.max(8,h-2),background:stripes[stripes.length-1],borderRadius:2}}/>
    </div>;
  }
  return <div style={{display:'flex',flexDirection:'column',gap,...style}}>{stripes.map((c,i)=><div key={i} style={{width:w,height:h,background:c,borderRadius:3}}/>)}</div>;
};
export const Pill=({children,f,at=0,style})=>{
  const {theme,hud}=useVariety();
  const k=pop(f,at);
  const hudStyle=hud==='minimal_pill'
    ? {borderRadius:999,border:'2px solid '+theme.acc,padding:'14px 36px'}
    : hud==='editorial_bar'
      ? {borderRadius:4,border:'none',borderLeft:'10px solid '+theme.acc,padding:'14px 32px'}
      : {borderRadius:14,border:'3px solid '+theme.acc,padding:'14px 30px'};
  return <div style={{display:'inline-block',background:theme.card,color:theme.ink,fontFamily:theme.body,fontWeight:700,fontSize:46,transform:'translateY('+(1-k)*30+'px)',opacity:k,boxShadow:'0 10px 40px rgba(0,0,0,0.5)',...hudStyle,...style}}>{children}</div>;
};
