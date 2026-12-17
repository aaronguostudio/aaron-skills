import {execFileSync, spawnSync} from 'node:child_process';
import {existsSync,readFileSync} from 'node:fs';
import {homedir} from 'node:os';
import {join} from 'node:path';
import {privateDirectory} from '../capture/scripts/platform.mjs';
import {externalPath, locked, privateJson, validateProfile, type VoiceProfile} from './voice-config';

const script = join(import.meta.dir, 'local-voice.py');
const python = () => process.env.AARON_DEMO_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
export const qwenDirectory = () => join(homedir(), '.local', 'share', 'aaron-skills', 'voices', 'qwen-v1');
export const qwenVoices = [{name:'Aiden',id:'aiden'}, {name:'Ryan',id:'ryan'}];

export function checkLocalDirectory(directory: string, provider: 'kokoro' | 'qwen') {
  const marker = join(directory, 'ready.json');
  externalPath(directory);
  externalPath(marker);
  if (!existsSync(marker)) return;
  const saved = JSON.parse(readFileSync(marker, 'utf8'));
  if (provider === 'qwen' ? !saved?.model?.startsWith('qwen3-tts-') : !saved?.voices_path) {
    throw Error('Choose a separate --local-dir for each local voice engine. The existing installation was preserved.');
  }
}

function detect(directory: string): {engine: 'torch'|'mlx'|null; state:string; machine:string; system:string} {
  externalPath(directory);
  try {
    return JSON.parse(execFileSync(python(), ['-I','-X','utf8',script,'options',directory], {encoding:'utf8',timeout:15000}));
  } catch {
    throw Error('Cannot check local voices. Run aaron-demo doctor and verify your Python installation.');
  }
}

export function options(directory=qwenDirectory()): string {
  const info = detect(directory);
  const size = info.engine === 'mlx' ? 'MLX, 3.1 GB' : info.engine === 'torch' ? 'CPU, 4.5 GB' : 'unavailable';
  return info.system+' '+info.machine+' · Free local Kokoro Heart (af_heart, US English default, ~143 MB). '+
    'Qwen3-TTS Aiden (optional high quality, '+size+'): '+info.state+'. Downloads also include Python dependencies.';
}

export async function localPython(directory: string) {
  externalPath(directory);
  if (!existsSync(directory)) await privateDirectory(directory);
  const result = spawnSync(python(), ['-I','-X','utf8',script,'python',directory],
    {encoding:'utf8',stdio:['ignore','pipe','inherit']});
  if (result.status !== 0) throw Error('Local voice setup needs Python 3.11 or 3.12. Retry with --python <executable>.');
  return result.stdout.trim();
}

export async function setupQwen(directory: string, voice: string, requested?: string): Promise<VoiceProfile> {
  if (!qwenVoices.some(v=>v.id===voice)) throw Error('Choose Aiden or Ryan for US English Qwen narration.');
  const info = detect(directory);
  if (!info.engine || !['available','installed'].includes(info.state)) throw Error('Qwen '+info.state+'. Choose Kokoro or imported audio.');
  if (!existsSync(directory)) await privateDirectory(directory);
  const ready = join(directory,'ready.json');
  return locked(ready,async()=>{
    const result = spawnSync(python(), ['-I','-X','utf8',script,'install',directory,...(requested?[requested]:[])],
      {stdio:['ignore','inherit','inherit']});
    if (result.status !== 0) throw Error('Qwen setup failed. Check free space and network access, then retry setup. No new profile was saved.');
    const profile: VoiceProfile = {
      provider:'qwen', voice_id:voice, language:'en-us', voice_settings:{speed:1},
      model_id:'qwen3-tts-1.7b-'+info.engine+'-v1', output_format:'mp3_44100_192',
      python:join(directory,process.platform==='win32'?'env/Scripts/python.exe':'env/bin/python3'),
      model_path:join(directory,'model')
    };
    validateProfile(profile);
    await privateJson(ready,{model:profile.model_id});
    return profile;
  });
}

export function checkQwen(profile:VoiceProfile) {
  const status = spawnSync(profile.python!,['-I','-X','utf8',script,'doctor',join(profile.model_path!,'..')],
    {stdio:['ignore','ignore','inherit'],timeout:300000});
  if (status.status!==0) throw Error('Local Qwen failed verification. Retry voice setup --provider qwen or choose another profile.');
}

export function qwenWav(profile: VoiceProfile, text:string): Uint8Array {
  const result = spawnSync(profile.python!, ['-I','-X','utf8',script,'speak',join(profile.model_path!,'..')], {
    input:Buffer.from(JSON.stringify({text,voice:profile.voice_id})), timeout:1800000,
    maxBuffer:32*1024*1024,stdio:['pipe','pipe','pipe']
  });
  if (result.status!==0) throw Error('Local Qwen synthesis failed. Check voice doctor and try a shorter passage. No fallback was selected.');
  return result.stdout;
}
