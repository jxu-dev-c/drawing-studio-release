import { QWEN_EDIT_WORKFLOW } from './defaultParams.js';
// ComfyUI nodes_minimax_h3.py: temporal_shape uses 17k+5 frames at 24 fps.
export const H3_VIDEO_NODES=['MiniMaxH3ReferenceToVideo','MiniMaxH3ImageToVideo'];
export const H3_T4_WORKFLOW='h3-fl2va-keyframes-t4-int8';
export const H3_L4_WORKFLOW='h3-l4';
export const videoDurations=[5,8,10,12,15];
const longFrames=videoDurations.map(s=>s*24);
export const h3FixedPresets = new Map([
 [H3_T4_WORKFLOW,{tier:'t4',label:'T4 两步',gpu:'T4',steps:2,frames:[30,60],resolution:1080}],
 [H3_L4_WORKFLOW,{tier:'l4',label:'L4 推荐',gpu:'L4',steps:2,frames:longFrames,resolution:0}],
]);
export const h3Upscalers={anime:'realesr-animevideov3.pth',live_action:'realesr-general-x4v3.pth'};
export function defaultKeyframeWorkflow(workflows, runtime) {
 const l4 = /\bL4\b/i.test(runtime?.actual_gpu || runtime?.gpu || '');
 return (l4 && workflows.find(w => w.id === H3_L4_WORKFLOW)) ||
  workflows.find(w => w.id === 'h3-fl2va-keyframes-8step-int8') ||
  workflows.find(w => h3Mode(w) === 'keyframes') ||
  workflows.find(w => h3Mode(w));
}
// Explicit editor action only. Never rewrite a submitted prompt or a replay.
export function h3ShotPrompt(prompt) {
 const text = String(prompt ?? '').trim();
 if(!text || /(?:^|\n)\s*(integrated_multimodal_description|overall_soundscape|non_diegetic_music)\s*[:：]/i.test(text))return prompt;
 const [, shot, audio] = text.match(/^([\s\S]*?)(?:\n[ \t]*(?:Audio|音效|声音)[ \t]*[:：]\s*([\s\S]+))?$/i);
 if(!shot.trim())return prompt;
 const prefix = /^\[Shot\s+\d+\]/i.test(shot) ? '' : '[Shot 1] ';
 return 'integrated_multimodal_description: '+prefix+shot.trim()+
  '\n\noverall_soundscape: '+(audio?.trim() || 'Natural ambience matching the scene.')+
  '\n\nnon_diegetic_music: None.';
}
export function h3ExportModels(params) {
 return Number(params.h3_output_resolution)?[[h3Upscalers[params.h3_style||'anime'],'超分']]:[];
}
export function h3NativeSize(item,base){
 const source=item?.params?.h3_output_resolution?item.params:item;
 const {width,height}=source||{};
 if(width>0&&height>0&&width%32===0&&height%32===0)return {width,height};
 if(!item?.width||!item?.height)return {width:base.width,height:base.height};
 const [w,h]=videoOrientation(base.width,base.height,item.width<item.height);
 return {width:w,height:h};
}
export function h3FixedClip(params,frames){
 const preset=h3FixedPresets.get(params.workflow_id||params.workflow);
 const next={...params,...videoTiming(frames/24),h3_output_frames:frames,
  actual_duration_seconds:frames/24,output_fps:24,frame_interp:'off',
  h3_output_resolution:params.h3_output_resolution??preset?.resolution??1080,h3_style:params.h3_style||'anime'};
 delete next.duration_seconds;
 return next;
}
// Keep the user's shot when comparing presets, but never carry a short timeline
// into a long preset (or vice versa). Unset indices are spread over the new clip.
export function switchKeyframePreset(current, target) {
 const id = target.workflow_id;
 const preset = h3FixedPresets.get(id);
 const next = {...target, keyframes:h3Keyframes(current), prompt:current.prompt, seed:current.seed, video_crf:current.video_crf};
 if(current.width>current.height && next.width<next.height)[next.width,next.height]=[next.height,next.width];
 if(current.width && current.width===current.height)next.width=next.height=Math.min(next.width,next.height);
 const frames = Number(current.h3_output_frames);
 if(!frames){
  const duration = Number(current.duration_seconds)*24;
  return preset?.frames.includes(duration) ? h3FixedClip(next,duration) : next;
 }
 const count = preset && !preset.frames.includes(frames) ? preset.frames[0] : frames;
 if(id==='h3-fl2va-keyframes-8step-int8') {
  // A/B comparison should keep the same native canvas and VAE as the source.
  next.width=current.width;
  next.height=current.height;
  if(current.video_vae)next.video_vae=current.video_vae;
 }
 // Entering an L4 preset must not carry over e.g. T4's default super-resolution.
 return h3FixedClip({...next,h3_output_resolution:preset?.gpu==='L4'?0:current.h3_output_resolution,h3_style:current.h3_style,
  keyframe_frames:count===frames?current.keyframe_frames:undefined},count);
}
export function h3ExportSize({width,height,h3_output_resolution}) {
 const edge=Number(h3_output_resolution);
 if(!edge)return [width,height];
 let ratio=Math.max(width,height)/Math.min(width,height);
 if(Math.abs(ratio*9/16-1)<=0.03)ratio=16/9;
 const long=2*Math.round(edge*ratio/2);
 return Number(width)<Number(height)?[edge,long]:[long,edge];
}
export function h3Mode(w){
 const nodes=Object.values(w?.workflow||{});
 const hasI2V=nodes.some(n=>n.class_type==='MiniMaxH3ImageToVideo');
 if(hasI2V)return nodes.some(n=>n.class_type==='LoadVideo')?'continue':'keyframes';
 if(nodes.some(n=>n.class_type==='MiniMaxH3ReferenceToVideo'))return 'ref';
 return null;
}
export const h3Video=w=>!!h3Mode(w);
export const videoResolutions=[['480p',864,480],['约 720p',1280,736],['768p',1344,768]];
export const t4VideoResolutions=[['T4',960,544],['16∶9',1024,576],...videoResolutions];
export const l4VideoResolutions=[['544p',960,544],['576p · 16∶9',1024,576],['640p',1120,640],...videoResolutions];
export const continueFrameOptions=[[5,'5 帧（约 0.21s · 推荐）'],[22,'22 帧（约 0.92s · 强惯性）']];
export function videoOrientation(width,height,portrait=false){
 const short=Math.min(Number(width),Number(height));
 const long=width===height?Math.round(short*16/9/32)*32:Math.max(Number(width),Number(height));
 return portrait?[short,long]:[long,short];
}
export const frameInterpOptions=[['off','关 · 24 fps'],['48','48 fps'],['60','60 fps']];
export const videoCrfOptions=[
 [12,'CRF 12 · 近无损母版（文件较大）'],
 [15,'CRF 15 · 极高画质（推荐）'],
 [18,'CRF 18 · 高画质均衡'],
 [22,'CRF 22 · 轻量压缩'],
];
export function parseVideoCrf(value,fallback=15){
 if(value==null||value==='')return fallback;
 const n=Number(value);
 if(!Number.isFinite(n))return fallback;
 return Math.max(0,Math.min(30,Math.round(n)));
}
export const seedvr2ResolutionOptions=[
 [720,'720p（快速 · 低显存）'],
 [1080,'1080p（高清推荐）'],
 [1440,'1440p / 2K（超清慢速）'],
];
export const seedvr2BatchOptions=[
 [5,'5 帧（均衡推荐）'],
 [9,'9 帧（时序更稳 · 需高显存）'],
 [13,'13 帧（长段稳态 · 仅 G4/A100）'],
];
export const seedvr2ColorOptions=[
 ['lab','LAB 色彩对齐（推荐）'],
 ['wavelet','Wavelet 小波保细节'],
 ['wavelet_adaptive','Wavelet 自适应饱和度'],
 ['none','关闭色彩校正'],
];
export function parseFrameInterp(value){
 if(value==48||value==='48'||value==='48fps'||value===2||value==='2x'||value==='2×')return 48;
 if(value==60||value==='60'||value==='60fps')return 60;
 return null;
}
export function videoTiming(seconds=5,fps=24){
 const length=5+17*Math.max(0,Math.ceil((Number(seconds)*fps-5)/17-1e-9));
 return {fps,length,actual_duration_seconds:length/fps};
}
export function computeKeyframeIndices(count,length,{continueMode=false,continueFrames=5,customFrames=null}={}){
 if(count<=0)return [];
 let auto;
 if(continueMode){
  if(count===1){auto=[length-1];}
  else{
   auto=Array.from({length:count},(_,i)=>Math.round((i+1)*(length-1)/count));
   const minIdx=Math.min(length-1,Number(continueFrames)||5);
   for(let i=0;i<count;i++){
    const floor=i===0?minIdx:Math.min(length-1,auto[i-1]+1);
    if(auto[i]<floor)auto[i]=floor;
   }
   auto[count-1]=length-1;
  }
 }else{
  auto=count===1?[0]:Array.from({length:count},(_,i)=>Math.round(i*(length-1)/(count-1)));
 }
 if(!Array.isArray(customFrames)||customFrames.length!==count)return auto;
 const minAllowed=continueMode?(Number(continueFrames)||5):0;
 return customFrames.map((raw,i)=>{
  if(raw==null||raw==='')return auto[i];
  let idx=Number(raw);
  if(!Number.isFinite(idx))return auto[i];
  idx=Math.round(idx);
  if(idx<0)idx=length+idx;
  return Math.max(minAllowed,Math.min(length-1,idx));
 });
}
export function keyframeRole(frameIdx,length,continueMode=false){
 if(!continueMode&&frameIdx===0)return '首帧';
 if(frameIdx===length-1)return '尾帧';
 return '关键帧';
}
export function videoPayload(params,workflow){
 const out={...params};
 const mode=h3Mode(workflow);
 if(mode){
  const original=Object.values(workflow.workflow).find(n=>H3_VIDEO_NODES.includes(n.class_type)).inputs;
  const preset=h3FixedPresets.get(workflow.id);
  const defaultFrames=preset?.gpu==='L4' && out.duration_seconds!=null
   ? Number(out.duration_seconds)*24 : preset?.frames[0];
  const frames=Number(out.h3_output_frames??defaultFrames??0);
  if(preset && out.h3_output_resolution==null)out.h3_output_resolution=preset.resolution;
  const timing=out.duration_seconds!=null?videoTiming(out.duration_seconds):{fps:24,length:5+17*Math.max(0,Math.ceil(((out.length??original.length??124)-5)/17-1e-9))};
  const next=frames?h3FixedClip(out,frames):{...out,...timing,fps:24,actual_duration_seconds:timing.length/24};
  if(!frames){
   const frame_interp=parseFrameInterp(out.frame_interp);
   if(frame_interp){next.frame_interp=frame_interp;next.output_fps=frame_interp;}
   else{delete next.frame_interp;delete next.output_fps;}
   delete next.h3_output_resolution;
   delete next.h3_output_frames;
  }
  if(!next.h3_output_resolution)delete next.h3_style;
  if(out.video_crf!=null&&out.video_crf!==''){next.video_crf=parseVideoCrf(out.video_crf,15);}
  else{delete next.video_crf;}
  if(mode==='ref'){
   for(const key of ['keyframes','keyframe_frames','source_video','source_video_id','continue_frames'])delete next[key];
  }else{
   delete next.ref_images;
   if(mode==='continue'){
    next.continue_frames=Number(next.continue_frames)||5;
   }else{
    for(const key of ['source_video','source_video_id','continue_frames'])delete next[key];
   }
   if(Array.isArray(next.keyframes)){
    if(next.image==='first_frame.png')delete next.image;
    if(next.last_image==='last_frame.png')delete next.last_image;
    next.keyframe_frames=computeKeyframeIndices(next.keyframes.length,frames||timing.length,{
     continueMode:mode==='continue',
     continueFrames:next.continue_frames||5,
     customFrames:Array.isArray(next.keyframe_frames)&&next.keyframe_frames.length===next.keyframes.length?next.keyframe_frames:null,
    });
   }else{
    delete next.keyframe_frames;
   }
  }
  return next;
 }
 delete out.h3_output_frames;
 delete out.h3_output_resolution;
 delete out.h3_style;
 const isVideoSeedvr2=workflow?.mode==='video_seedvr2'||out.mode==='video_seedvr2'||(out.workflow||out.workflow_id)==='video-seedvr2';
 if(isVideoSeedvr2){
  const next={...out,mode:'video_seedvr2',workflow:'video-seedvr2',workflow_id:'video-seedvr2'};
  for(const key of ['duration_seconds','fps','length','actual_duration_seconds','ref_images','keyframes','keyframe_frames','continue_frames','frame_interp','output_fps'])delete next[key];
  next.video_crf=parseVideoCrf(next.video_crf,15);
  next.free_gpu_before_run=next.free_gpu_before_run!==false;
  return next;
 }
 // Qwen uses ordered image references too. Keep removing the other video fields.
 const editing=(out.workflow||out.workflow_id||workflow?.id)===QWEN_EDIT_WORKFLOW;
 // Leave unrelated video workflows alone; strip stale H3 state from image jobs.
 if(!Object.values(workflow?.workflow||{}).some(n=>['CreateVideo','SaveVideo','VHS_VideoCombine'].includes(n.class_type))){
  if(!editing)delete out.ref_images;
  for(const key of ['duration_seconds','fps','length','actual_duration_seconds','keyframes','keyframe_frames','source_video','source_video_id','continue_frames','frame_interp','output_fps','video_crf'])delete out[key];
 }
 return out;
}

export function h3References(params){
 if(Array.isArray(params.ref_images))return [...params.ref_images];
 const image=params.image||params.input_image;
 return image&&!/^__.*__$/.test(image)?[image]:[];
}
export function h3Keyframes(params,continueMode=false){
 if(Array.isArray(params.keyframes))return [...params.keyframes];
 if(continueMode)return [];
 const out=[];
 for(const v of [params.image||params.input_image,params.last_image]){
  if(v&&!/^__.*__$/.test(v)&&!['first_frame.png','last_frame.png'].includes(v))out.push(v);
 }
 return out;
}
export function moveReference(paths,index,delta){
 const next=[...paths],target=index+delta;
 if(target<0||target>=next.length)return next;
 [next[index],next[target]]=[next[target],next[index]];return next;
}
export const referenceThumbnail=path=>{const s=String(path??'');return /^(data:|blob:|https?:\/\/)/i.test(s)?s:'/api/uploads/'+encodeURIComponent(s.replace(/\\/g,'/').split('/').pop());};
