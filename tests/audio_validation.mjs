import assert from 'node:assert/strict';
import {
  modelVoice,
  profileModel,
  profileUsesModel,
  profileVoice,
} from '../frontend/src/audio-models.ts';
import {
  AUDIO_RANGES,
  BAND_RANGES,
  BITRATES,
  COMPRESSOR_RANGES,
  FORMATS,
  PROFILE_RANGES,
  SAMPLE_CHANNELS,
  SAMPLE_RATES,
  numberIn,
  validAudio,
  validEndpoint,
  validProfile,
} from '../frontend/src/audio-validation.ts';

assert.deepEqual(PROFILE_RANGES.speed, [0.5, 2]);
assert.deepEqual(COMPRESSOR_RANGES.ratio, [1, 20]);
assert.deepEqual(BAND_RANGES.hz, [20, 20000]);
assert.deepEqual(SAMPLE_RATES, [32000, 44100, 48000]);
assert.deepEqual(SAMPLE_CHANNELS, [1, 2]);
assert.equal(BITRATES.length, 14);
assert.deepEqual(FORMATS, ['mp3', 'wav']);
assert.deepEqual(AUDIO_RANGES.port, [1, 65535]);
assert.equal(numberIn(1, 1, 2), true);
assert.equal(numberIn(1.5, 1, 2, true), false);
assert.equal(numberIn('1', 1, 2), false);
assert.equal(numberIn(Number.NaN, 1, 2), false);
assert.equal(numberIn(0.5, 1, 2), false);
assert.equal(numberIn(3, 1, 2), false);

const voice = {
  uuid: 'm1',
  name: 'Model',
  version: '1',
  architecture: 'Style-Bert-VITS2',
  license: null,
  loaded: true,
  update_available: false,
  latest_version: null,
  speakers: [{
    uuid: 's1',
    name: 'Speaker',
    languages: ['ja'],
    styles: [{ id: 7, name: 'Normal', type: 'talk' }],
  }],
};
const otherModel = { ...voice, uuid: 'm2' };
const duplicateSpeaker = {
  ...voice,
  speakers: [
    voice.speakers[0],
    {
      ...voice.speakers[0],
      uuid: 's2',
      name: 'Other',
    },
  ],
};
const mixedStyles = {
  ...voice,
  speakers: [
    voice.speakers[0],
    {
      ...voice.speakers[0],
      uuid: 's3',
      name: 'Other',
      styles: [
        { id: 7, name: 'Normal', type: 'talk' },
        { id: 8, name: 'Other', type: 'talk' },
      ],
    },
  ],
};
const sharedStyle = {
  ...voice,
  speakers: [{
    ...voice.speakers[0],
    styles: [{ id: 8, name: 'Other', type: 'talk' }],
  }],
};
const sharedOther = { ...sharedStyle, uuid: 'm2' };
const styleOnly = { model: null, style_id: 7 };
assert.equal(profileModel([voice], styleOnly)?.uuid, 'm1');
assert.equal(profileVoice([voice], styleOnly)?.model.uuid, 'm1');
assert.equal(profileModel([voice, otherModel], styleOnly), undefined);
assert.equal(profileVoice([voice, otherModel], styleOnly), undefined);
assert.equal(profileModel([duplicateSpeaker], styleOnly)?.uuid, 'm1');
assert.equal(profileVoice([duplicateSpeaker], styleOnly), undefined);
assert.equal(modelVoice([voice], voice)?.style.id, 7);
assert.equal(modelVoice([duplicateSpeaker], duplicateSpeaker), undefined);
assert.equal(modelVoice([mixedStyles], mixedStyles)?.style.id, 8);
assert.equal(modelVoice([sharedStyle, sharedOther], sharedStyle), undefined);
assert.equal(profileUsesModel([voice], styleOnly, 'm1'), true);
assert.equal(profileUsesModel([voice, otherModel], styleOnly, 'm1'), false);
assert.equal(profileModel([voice], { model: 'm1', style_id: 7 })?.uuid, 'm1');
assert.equal(profileVoice([voice, otherModel], { model: 'm1', style_id: 7 }), undefined);
assert.equal(profileUsesModel([voice], { model: 'm1', style_id: 7 }, 'm1'), true);

for (const address of [
  null,
  'https://voice.example.org',
  'HTTPS://EXAMPLE.ORG',
  'http://localhost:10101',
  'http://127.0.0.1:1',
  'http://[::1]:10101',
  'http://[0:0:0:0:0:0:0:1]:10101',
  'http://[::ffff:127.0.0.1]:10101',
  'http://[::ffff:7f00:1]',
  'https://[::ffff:8.8.8.8]:10101',
  'https://127.evil.example',
  'https://127.1',
]) {
  assert.equal(validEndpoint(address), true, String(address));
}
for (const address of [
  undefined,
  123,
  'https://voice.example.org/',
  'https://voice.example.org:',
  'http://:80',
  'http://user@host',
  'http://[::1]x',
  'http://[::1',
  'http://[abc]:80',
  'http://[::zz]:80',
  'http://[::1]:',
  'http://[::1]:0',
  'http://[::1]:65536',
  'http://[::1]:abc',
  'http://::1',
  'http://a:b:c',
  'https://a]b',
  'https://host:abc',
  'http://127.evil.example',
  'http://127.1',
  'http://[::ffff:8.8.8.8]:10101',
  'http://[::2]:10101',
  'ftp://localhost',
]) {
  assert.equal(validEndpoint(address), false, String(address));
}

const profile = () => ({
  style_id: 7,
  model: null,
  speed: 1,
  tempo: 0.5,
  expression: 1,
  pitch: 0,
  volume: 1,
  before: 0.08,
  after: 0.12,
  source_rate: 44100,
  source_channels: 1,
  normalize: true,
  lufs: -19,
  peak_dbtp: -1.5,
  eq: [{ hz: 1000, db: 0, q: 1 }],
  compressor: { threshold: 0.1, ratio: 2, attack_ms: 10, release_ms: 80, knee: 2, makeup: 1 },
  format: 'mp3',
  rate: 44100,
  channels: 1,
  kbps: 192,
});
assert.equal(validProfile(profile()), true);
assert.equal(validProfile({ ...profile(), style_id: null, model: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', eq: [], compressor: null }), true);
assert.equal(validProfile(null), false);
assert.equal(validProfile({}), false);
for (const patch of [
  { speed: 0.4 },
  { tempo: -1 },
  { pitch: 0.2 },
  { expression: -1 },
  { volume: 3 },
  { before: 6 },
  { after: -1 },
  { lufs: -80 },
  { peak_dbtp: 1 },
  { normalize: 'yes' },
  { source_rate: 22050 },
  { rate: 22050 },
  { source_channels: 3 },
  { channels: 3 },
  { kbps: 99 },
  { format: 'ogg' },
  { style_id: -1 },
  { model: 42 },
  { eq: 'none' },
  { eq: [{ hz: 10, db: 0, q: 1 }] },
  { eq: [{ hz: 1000, db: 25, q: 1 }] },
  { eq: [{ hz: 1000, db: 0, q: 0.05 }] },
  { eq: [{ hz: 24000, db: 0, q: 1 }] },
  { compressor: 'none' },
  { compressor: { ...profile().compressor, threshold: 0 } },
  { compressor: { ...profile().compressor, ratio: 21 } },
  { compressor: { ...profile().compressor, attack_ms: 0 } },
  { compressor: { ...profile().compressor, release_ms: 0 } },
  { compressor: { ...profile().compressor, knee: 0 } },
  { compressor: { ...profile().compressor, makeup: 0 } },
]) {
  assert.equal(validProfile({ ...profile(), ...patch }), false, JSON.stringify(patch));
}

const audio = () => ({
  enabled: true,
  endpoint: null,
  executable: null,
  port: 10101,
  device: 'cpu',
  threads: 0,
  timeout: 180,
  cache_mib: 512,
  profiles: null,
  word_profile: null,
  sentence_profile: null,
});
assert.equal(validAudio(audio()), true);
assert.equal(validAudio({ ...audio(), endpoint: 'http://localhost:10101' }), true);
assert.equal(validAudio({ ...audio(), profiles: { word: profile() }, word_profile: 'word', sentence_profile: 'word' }), true);
assert.equal(validAudio(null), false);
assert.equal(validAudio({}), false);
for (const patch of [
  { port: 0 },
  { port: 65536 },
  { port: 10101.5 },
  { threads: -1 },
  { threads: 1025 },
  { timeout: 0 },
  { timeout: 3601 },
  { cache_mib: 0 },
  { cache_mib: 1048577 },
  { device: 'tpu' },
  { enabled: 'yes' },
  { endpoint: 'http://example.org' },
  { profiles: [] },
  { profiles: { bad: {} } },
  { profiles: {}, word_profile: 'missing' },
  { profiles: {}, sentence_profile: 'missing' },
]) {
  assert.equal(validAudio({ ...audio(), ...patch }), false, JSON.stringify(patch));
}
process.stdout.write('ok\n');
