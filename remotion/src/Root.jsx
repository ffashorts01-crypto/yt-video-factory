import React from 'react';
import {Composition} from 'remotion';
import {Episode, episodeMeta} from './Episode.jsx';
import {KidsQuiz, kidsQuizMeta} from './KidsQuiz.jsx';
export const Root=()=>(<>
  <Composition id="Episode" component={Episode} fps={30} width={2560} height={1440} durationInFrames={300}
    defaultProps={{segments:[]}} calculateMetadata={({props})=>episodeMeta(props)}/>
  <Composition id="KidsQuiz" component={KidsQuiz} fps={30} width={1920} height={1080} durationInFrames={300}
    defaultProps={{format:'kids_quiz', timeline:null, ui:{}, audio:null}} calculateMetadata={({props})=>kidsQuizMeta(props)}/>
</>);
