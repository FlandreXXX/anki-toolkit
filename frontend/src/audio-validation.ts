import type { Config, Profile } from './bridge';

export const PROFILE_RANGES = {speed:[0.5,2],tempo:[0,2],expression:[0,2],pitch:[-0.15,0.15],volume:[0,2],before:[0,5],after:[0,5],lufs:[-70,-5],peak_dbtp:[-9,0]} as const;
export const COMPRESSOR_RANGES = {threshold:[1/1024,1],ratio:[1,20],attack_ms:[0.01,2000],release_ms:[0.01,9000],knee:[1,8],makeup:[1,64]} as const;
export const BAND_RANGES = {hz:[20,20000],db:[-24,24],q:[0.1,30]} as const;
export const SAMPLE_RATES = [32000,44100,48000];
export const SAMPLE_CHANNELS = [1,2];
export const BITRATES = [32,40,48,56,64,80,96,112,128,160,192,224,256,320];
export const FORMATS = ['mp3','wav'];
export const AUDIO_RANGES = {port:[1,65535],threads:[0,1024],timeout:[1,3600],cache_mib:[1,1048576]} as const;

const IPV4 = /^(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)$/;

export function numberIn(value: unknown, low: number, high: number, integer = false) {
  return typeof value === 'number' && Number.isFinite(value)
    && (!integer || Number.isInteger(value)) && value >= low && value <= high;
}

function loopbackHost(host: string) {
  const lower = host.toLowerCase();
  if (lower === 'localhost') return true;
  if (IPV4.test(lower)) return lower.startsWith('127.');
  if (!lower.includes(':')) return false;
  try {
    const canonical = new URL(`http://[${lower}]`).hostname.slice(1,-1);
    return canonical === '::1' || /^::ffff:7f[0-9a-f]{2}:[0-9a-f]{1,4}$/.test(canonical);
  } catch {
    return false;
  }
}

function endpointParts(authority: string) {
  if (authority.startsWith('[')) {
    const close = authority.indexOf(']');
    if (close < 0) return null;
    const host = authority.slice(1,close);
    const rest = authority.slice(close+1);
    if (!host.includes(':') || (rest && !/^:\d+$/.test(rest))) return null;
    try {
      new URL(`http://[${host}]`);
    } catch {
      return null;
    }
    return {host,port:rest ? rest.slice(1) : ''};
  }
  const parts = authority.split(':');
  if (parts.length > 2) return null;
  const host = parts[0];
  const port = parts[1] ?? '';
  if (!host || host.includes('[') || host.includes(']') || (port && !/^\d+$/.test(port))) return null;
  return {host,port};
}

function validPort(port: string) {
  if (!port) return true;
  return Number(port) >= AUDIO_RANGES.port[0] && Number(port) <= AUDIO_RANGES.port[1];
}

export function validEndpoint(value: unknown) {
  if (value === null) return true;
  if (typeof value !== 'string' || value.endsWith(':')
    || !/^https?:\/\/[a-z0-9.[\]:-]+$/i.test(value)) return false;
  const match = /^(https?):\/\/(.+)$/i.exec(value);
  if (!match) return false;
  const parts = endpointParts(match[2]);
  if (!parts || !validPort(parts.port)) return false;
  return match[1].toLowerCase() === 'https' || loopbackHost(parts.host);
}

export function validProfile(profile: Profile) {
  if (!profile || typeof profile !== 'object') return false;
  if (!numberIn(profile.speed,...PROFILE_RANGES.speed) || !numberIn(profile.tempo,...PROFILE_RANGES.tempo)
    || !numberIn(profile.pitch,...PROFILE_RANGES.pitch) || !numberIn(profile.expression,...PROFILE_RANGES.expression)
    || !numberIn(profile.volume,...PROFILE_RANGES.volume) || !numberIn(profile.before,...PROFILE_RANGES.before)
    || !numberIn(profile.after,...PROFILE_RANGES.after) || !numberIn(profile.lufs,...PROFILE_RANGES.lufs)
    || !numberIn(profile.peak_dbtp,...PROFILE_RANGES.peak_dbtp) || typeof profile.normalize !== 'boolean'
    || !SAMPLE_RATES.includes(profile.source_rate) || !SAMPLE_RATES.includes(profile.rate)
    || !Number.isInteger(profile.source_rate) || !Number.isInteger(profile.rate)
    || !SAMPLE_CHANNELS.includes(profile.source_channels) || !SAMPLE_CHANNELS.includes(profile.channels)
    || !Number.isInteger(profile.source_channels) || !Number.isInteger(profile.channels)
    || !BITRATES.includes(profile.kbps) || !Number.isInteger(profile.kbps)
    || !FORMATS.includes(profile.format)
    || (profile.style_id !== null && !(Number.isInteger(profile.style_id) && profile.style_id >= 0))
    || (profile.model !== null && typeof profile.model !== 'string')) return false;
  const nyquist = Math.min(profile.source_rate,profile.rate)/2;
  if (!Array.isArray(profile.eq) || !profile.eq.every(band =>
    band && typeof band === 'object'
    && numberIn(band.hz,...BAND_RANGES.hz) && band.hz < nyquist
    && numberIn(band.db,...BAND_RANGES.db) && numberIn(band.q,...BAND_RANGES.q))) return false;
  if (profile.compressor !== null) {
    const c = profile.compressor;
    if (!c || typeof c !== 'object'
      || !numberIn(c.threshold,...COMPRESSOR_RANGES.threshold) || !numberIn(c.ratio,...COMPRESSOR_RANGES.ratio)
      || !numberIn(c.attack_ms,...COMPRESSOR_RANGES.attack_ms) || !numberIn(c.release_ms,...COMPRESSOR_RANGES.release_ms)
      || !numberIn(c.knee,...COMPRESSOR_RANGES.knee) || !numberIn(c.makeup,...COMPRESSOR_RANGES.makeup)) return false;
  }
  return true;
}

export function validAudio(audio: Config['audio']) {
  if (!audio || typeof audio !== 'object') return false;
  if (!numberIn(audio.port,...AUDIO_RANGES.port,true) || !numberIn(audio.threads,...AUDIO_RANGES.threads,true)
    || !numberIn(audio.timeout,...AUDIO_RANGES.timeout,true) || !numberIn(audio.cache_mib,...AUDIO_RANGES.cache_mib,true)
    || (audio.device !== 'cpu' && audio.device !== 'gpu')
    || typeof audio.enabled !== 'boolean'
    || !validEndpoint(audio.endpoint)) return false;
  if (audio.profiles !== null) {
    if (typeof audio.profiles !== 'object' || Array.isArray(audio.profiles)
      || !Object.values(audio.profiles).every(validProfile)) return false;
  }
  for (const key of ['word_profile','sentence_profile'] as const) {
    const name = audio[key];
    if (name !== null && (typeof name !== 'string' || !audio.profiles || !(name in audio.profiles)))
      return false;
  }
  return true;
}
