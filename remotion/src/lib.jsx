import React from 'react';
import {AbsoluteFill, Img, staticFile, interpolate, spring, useCurrentFrame, delayRender, continueRender, random} from 'remotion';
export const FPS=30; export const F=(s)=>Math.round(s*FPS);
export const clamp={extrapolateLeft:'clamp',extrapolateRight:'clamp'};
export const W=2560, H=1440;
export const T={acc:'#F2A23A',acc2:'#D9482B',ink:'#FFF6E6',dark:'#120D09',card:'rgba(18,13,9,0.78)',head:'Oswald',body:'Inter'};
const FONTS={Oswald:'oswald.ttf',Inter:'inter.ttf',Playfair:'playfair.ttf',Russo:'russo.ttf'};
const fh=typeof window!=='undefined'?delayRender('fonts'):null;
if(typeof window!=='undefined'){Promise.all(Object.entries(FONTS).map(([n,f])=>new FontFace(n,'url('+staticFile(f)+')',{weight:'100 900'}).load().then(ff=>document.fonts.add(ff)).catch(e=>console.error('font',n,e)))).then(()=>continueRender(fh));}
export const pop=(f,at=0,d=12,s=170)=>spring({frame:f-at,fps:FPS,config:{damping:d,stiffness:s,mass:0.7}});
export const fade=(f,at=0,d=8)=>interpolate(f,[at,at+d],[0,1],clamp);
export const fmt=(n,dec=0)=>Number(n).toLocaleString('de-DE',{minimumFractionDigits:dec,maximumFractionDigits:dec});
export const src=(p)=>staticFile(p);
// warm nostalgic film grade on photos
export const GRADE='sepia(0.22) saturate(1.08) contrast(1.06) brightness(0.97)';
export const KenBurns=({img,dur,dir=1,dark=0,focus='50% 50%',blur=0,zoom=[1.06,1.2]})=>{
  const f=useCurrentFrame(); const p=f/Math.max(1,F(dur));
  const D=Math.max(0.1,dur); const n=Math.floor(D/3.2); const step=n>0?Math.min(n,Math.floor((f/FPS)/(D/(n+1)))):0; const P=[[1,0,0],[1.08,-50,-20],[1.04,40,14],[1.1,30,-26]]; const [ps,px,py]=P[step%P.length];
  const s=interpolate(p,[0,1],dir>0?zoom:[zoom[1],zoom[0]])*ps; const x=interpolate(p,[0,1],[-30*dir,30*dir]); const y=interpolate(p,[0,1],[10,-14]);
  return <AbsoluteFill style={{overflow:'hidden',background:'#000'}}>
    <Img src={src(img)} style={{width:'100%',height:'100%',objectFit:'cover',objectPosition:focus,transform:'translate('+(x+px)+'px,'+(y+py)+'px) scale('+s+')',filter:GRADE+(blur?' blur('+blur+'px)':'')}}/>
    {dark>0&&<AbsoluteFill style={{background:'rgba(10,6,3,'+dark+')'}}/>}
  </AbsoluteFill>;
};
export const Grain=()=>{const f0=useCurrentFrame(); const f=Math.floor(f0/2); const x=Math.floor(random('gx'+f)*512), y=Math.floor(random('gy'+f)*512);
  return <AbsoluteFill style={{pointerEvents:'none'}}>
    <AbsoluteFill style={{backgroundImage:'url('+src('grain.png')+')',backgroundPosition:x+'px '+y+'px',opacity:0.055,mixBlendMode:'overlay'}}/>
    <AbsoluteFill style={{background:'radial-gradient(ellipse at 50% 45%, rgba(0,0,0,0) 55%, rgba(8,4,0,0.55) 100%)'}}/>
    <AbsoluteFill style={{background:'linear-gradient(180deg, rgba(255,170,80,0.05), rgba(255,120,40,0.04))',mixBlendMode:'soft-light'}}/>
  </AbsoluteFill>;};
export const Stripes=({w=420,h=14,gap=8,style})=>(<div style={{display:'flex',flexDirection:'column',gap,...style}}>{['#F2A23A','#E36B2C','#C2362A'].map((c,i)=><div key={i} style={{width:w,height:h,background:c,borderRadius:3}}/>)}</div>);
export const Pill=({children,f,at=0,style})=>{const k=pop(f,at); return <div style={{display:'inline-block',padding:'14px 30px',background:T.card,border:'3px solid '+T.acc,borderRadius:14,color:T.ink,fontFamily:T.body,fontWeight:700,fontSize:46,transform:'translateY('+(1-k)*30+'px)',opacity:k,boxShadow:'0 10px 40px rgba(0,0,0,0.5)',...style}}>{children}</div>;};
