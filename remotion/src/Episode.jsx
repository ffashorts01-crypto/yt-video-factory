import React from 'react';
import {AbsoluteFill, Sequence, Audio, interpolate, Easing, useCurrentFrame} from 'remotion';
import {F,FPS,clamp,src,Grain,VarietyContext,resolveVariety,useVariety} from './lib.jsx';
import {SCENES} from './scenes.jsx';
const OVER=7;
// Everything is driven by episode.json: segments in order, each with its own audio, word timings (subs) and visual beats.
// Appending seg_03..seg_11 to episode.json extends the video without code changes.
export const layout=(ep)=>{let off=0; const segs=ep.segments.map(s=>{const o={...s,off}; off+=s.duration; return o;});
  const beats=[]; const subs=[];
  segs.forEach(s=>{s.beats.forEach((b,i)=>{const e=i+1<s.beats.length?s.beats[i+1].t:s.duration; beats.push({...b,seg:s.id,s:s.off+b.t,e:s.off+e});});
    (s.subs||[]).forEach(c=>subs.push({s:c.s+s.off,e:c.e+s.off,toks:c.toks.map(t=>({...t,s:t.s+s.off,e:t.e+s.off}))}));});
  return {segs,beats,subs,total:off};};
export const episodeMeta=(ep)=>{const L=layout(ep); return {durationInFrames:Math.max(1,F(L.total)),props:ep};};
const TR_MAP={
  zoom_pan:['whip','scale','whipL','up','zoom'],
  drift_cut:['fade','zoom','scale','fade','up'],
  editorial_slide:['whipL','up','whip','scale','fade'],
};
const Enter=({type,children})=>{const f=useCurrentFrame(); const p=interpolate(f,[0,OVER],[0,1],{...clamp,easing:Easing.out(Easing.cubic)});
  let tr='',flt='',op=1;
  if(type==='scale'){tr='scale('+interpolate(p,[0,1],[1.3,1])+')';flt=p<1?'blur('+(1-p)*12+'px)':'';op=p;}
  else if(type==='whip'){tr='translateX('+(1-p)*55+'%) skewX('+(1-p)*-10+'deg)';flt=p<1?'blur('+(1-p)*22+'px)':'';}
  else if(type==='whipL'){tr='translateX('+(-(1-p)*55)+'%) skewX('+(1-p)*10+'deg)';flt=p<1?'blur('+(1-p)*22+'px)':'';}
  else if(type==='up'){tr='translateY('+(1-p)*100+'%)';}
  else if(type==='zoom'){tr='scale('+interpolate(p,[0,1],[0.7,1])+')';op=p;}
  else if(type==='fade'){op=interpolate(f,[0,14],[0,1],clamp);}
  return <AbsoluteFill style={{transform:tr||undefined,filter:flt||undefined,opacity:op,overflow:'hidden'}}>{children}</AbsoluteFill>;};
const Flash=()=>{const {theme}=useVariety(); const f=useCurrentFrame(); return <AbsoluteFill style={{background:theme.ink,opacity:interpolate(f,[0,2,7],[0,0.22,0],clamp),pointerEvents:'none'}}/>;};
const Subs=({subs})=>{const {theme}=useVariety(); const f=useCurrentFrame(); const t=f/FPS; const g=subs.find(x=>t>=x.s&&t<x.e); if(!g) return null;
  const k=interpolate(t,[g.s,g.s+0.1],[0,1],clamp);
  return <div style={{position:'absolute',left:160,right:160,bottom:70,display:'flex',justifyContent:'center',pointerEvents:'none'}}>
    <div style={{display:'flex',flexWrap:'wrap',justifyContent:'center',gap:'10px 18px',opacity:k,transform:'translateY('+(1-k)*16+'px)'}}>
      {g.toks.map((w,i)=>{const nx=g.toks[i+1]; const act=t>=w.s-0.03&&t<(nx?nx.s-0.03:g.e);
        return <span key={i} style={{fontFamily:theme.body,fontWeight:800,fontSize:68,lineHeight:1.2,color:act?theme.dark:theme.ink,background:act?theme.acc:'rgba(0,0,0,0)',padding:'2px 14px',borderRadius:10,textShadow:act?'none':'0 4px 0 #000, 0 0 16px rgba(0,0,0,0.95), 0 0 4px #000',whiteSpace:'nowrap'}}>{w.d}</span>;})}
    </div></div>;};
export const Episode=(ep)=>{
  const variety={...resolveVariety(ep.variety),rankLabel:ep.rankLabel||'PLATZ'};
  const TR=TR_MAP[variety.motion]||TR_MAP.zoom_pan;
  const L=layout(ep); const N=F(L.total); const f=useCurrentFrame(); const music=ep.music;
  return <VarietyContext.Provider value={variety}><AbsoluteFill style={{background:'#000'}}>
    {L.beats.map((b,i)=>{const from=F(b.s); const nxt=L.beats[i+1]; const d=(nxt?F(nxt.s):N)-from+(nxt?OVER:0); const Comp=SCENES[b.type]; const dur=d/FPS;
      return <Sequence key={i} from={from} durationInFrames={Math.max(1,d)} name={b.seg+' '+b.type}>
        <Enter type={i===0?'fade':(b.tr||TR[i%TR.length])}>{Comp?<Comp b={b} dur={dur}/>:<AbsoluteFill style={{background:'#400'}}/>}</Enter>
        {i>0&&<Flash/>}
        {i>0&&b.sfx!==false&&<Audio src={src(b.sfx||['whoosh.wav','whoosh2.wav','whoosh3.wav','swipe.wav'][i%4])} volume={b.sfxVol||0.22}/>}
      </Sequence>;})}
    <Grain/>
    <Subs subs={L.subs}/>
    {L.segs.map(s=><Sequence key={s.id} from={F(s.off)} durationInFrames={F(s.duration)+2} name={'audio '+s.id}><Audio src={src(s.audio)}/></Sequence>)}
    {music&&<Audio src={src(music.file)} loop volume={(fr)=>Math.pow(10,(music.db||-26)/20)*(N>80?interpolate(fr,[0,30,N-45,N-1],[0,1,1,0],clamp):1)}/>}
    <AbsoluteFill style={{background:'#000',opacity:interpolate(f,[N-15,N-1],[0,1],clamp),pointerEvents:'none'}}/>
  </AbsoluteFill></VarietyContext.Provider>;};
