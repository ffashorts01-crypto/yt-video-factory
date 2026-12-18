import React from 'react';
import {Composition} from 'remotion';
import {Episode, episodeMeta} from './Episode.jsx';
export const Root=()=>(<Composition id="Episode" component={Episode} fps={30} width={2560} height={1440} durationInFrames={300}
  defaultProps={{segments:[]}} calculateMetadata={({props})=>episodeMeta(props)}/>);
