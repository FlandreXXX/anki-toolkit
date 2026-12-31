import {
  AUDIO_RANGES,
  BAND_RANGES,
  BITRATES,
  COMPRESSOR_RANGES,
  FORMATS,
  PROFILE_RANGES,
  SAMPLE_CHANNELS,
  SAMPLE_RATES,
} from '../frontend/src/audio-validation.ts';

process.stdout.write(JSON.stringify({
  profile: PROFILE_RANGES,
  compressor: COMPRESSOR_RANGES,
  band: BAND_RANGES,
  audio: AUDIO_RANGES,
  sample_rates: SAMPLE_RATES,
  sample_channels: SAMPLE_CHANNELS,
  bitrates: BITRATES,
  formats: FORMATS,
}) + '\n');
