<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { Play, Square, RefreshCw, TriangleAlert, Volume2 } from '@lucide/svelte';
  import { Button } from '$lib/components/ui/button';
  import NumberControl from '$lib/components/NumberControl.svelte';
  import { t, locale } from '$lib/i18n';
  import { call, start, message, type Profile, type AudioResult } from './bridge';

  let { profile, available = true }: {profile: Profile; available?: boolean} = $props();
  let texts = $state({word:'さくら{桜}',sentence:'桜が咲きました。'});
  let mode = $state<'word'|'sentence'>('word');
  let side = $state<'source'|'output'>('output');
  let result = $state.raw<AudioResult>();
  let track = $derived(result?.[side]);
  let key = $derived(JSON.stringify([profile,mode,texts[mode]]));
  let prepared = $state('');
  let synthesis = $derived(JSON.stringify([mode, texts[mode], profile.model, profile.style_id,
    profile.speed, profile.tempo, profile.pitch, profile.expression, profile.volume,
    profile.before, profile.after, profile.source_rate, profile.source_channels]));
  let original = $state('');
  let stale = $derived(!!track && prepared !== key);
  let unavailable = $derived(!available || profile.style_id === null || !texts[mode].trim());
  const seconds = new Intl.NumberFormat(locale,{minimumFractionDigits:2,maximumFractionDigits:2});
  const level = new Intl.NumberFormat(locale,{minimumFractionDigits:1,maximumFractionDigits:1});
  let busy = $state(0);
  let error = $state('');
  let failed = $state('');
  let position = $state(0);
  let playing = $state(false);
  let context: AudioContext | undefined;
  let source: AudioBufferSourceNode | undefined;
  let gain: GainNode | undefined;
  let frame = 0;
  let serial = 0;
  const VOLUME_KEY = 'anki-toolkit:preview-volume';
  function storedVolume() {
    try {
      const raw = localStorage.getItem(VOLUME_KEY);
      const value = raw === null ? .5 : Number(raw);
      return Number.isFinite(value) ? Math.min(1, Math.max(0, value)) : .5;
    } catch { return .5; }
  }
  let volume = $state(storedVolume());

  $effect(() => {
    try { localStorage.setItem(VOLUME_KEY, String(volume)); } catch { /* предпочтение необязательно */ }
    if (gain) gain.gain.value = volume;
  });

  function stop() {
    serial++;
    if (busy) void call('cancel',{id:busy});
    busy = 0;
    source?.stop();
    source = undefined;
    cancelAnimationFrame(frame);
    playing = false;
    position = 0;
  }
  onMount(() => {
    window.addEventListener('anki-toolkit:interruptPreview',stop);
    return () => window.removeEventListener('anki-toolkit:interruptPreview',stop);
  });
  onDestroy(() => {stop(); void context?.close()});
  $effect(() => {
    void key;
    void side;
    return stop;
  });

  async function listen(force = false) {
    stop();
    const id = serial;
    const requested = key;
    error = '';
    failed = requested;
    try {
      context ??= new AudioContext();
      if (!gain) {
        gain = context.createGain();
        gain.connect(context.destination);
      }
      gain.gain.value = volume;
      await context.resume();
      if (id !== serial) return;
      if (force || prepared !== key) {
        const job = start('audio',{operation:'preview',text:texts[mode],mode,profile,force});
        busy = job.id;
        const response = await job.result;
        if (serial !== id || requested !== key) return;
        result = response;
        prepared = requested;
        original = synthesis;
        busy = 0;
      }
      const available = await call('canPreview',{});
      if (serial !== id || requested !== key) return;
      if (!available) {
        error = t('spPlayerBusy');
        return;
      }
      if (!track) throw new Error();
      const raw = atob(track.media);
      const bytes = new Uint8Array(raw.length);
      for (let i=0;i<raw.length;i++) bytes[i]=raw.charCodeAt(i);
      const buffer = await context.decodeAudioData(bytes.buffer);
      if (serial !== id || requested !== key) return;
      source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(gain);
      source.onended = () => { if (serial === id) stop(); };
      playing = true;
      const began = context.currentTime;
      source.start();
      function tick() {
        position = Math.min(buffer.duration,(context?.currentTime ?? began) - began);
        frame = requestAnimationFrame(tick);
      }
      tick();
    } catch (reason) {
      if (serial === id) {
        error = busy ? t('spPreviewError') + ' ' + message(reason) : t('spPlayError');
        stop();
      }
    }
  }
</script>

<div class="border-border grid min-w-0 gap-2 border-t pt-3">
  <div class="sample-heading">
    <strong>{t('spAudioPreview')}</strong>
    <select aria-label={t('spExample')} bind:value={mode} data-sample-mode>
      <option value="word">{t('spOne')}</option><option value="sentence">{t('spPhrase')}</option>
    </select>
    <label class="grid min-w-0 gap-1">{t('spText')}
      <input lang="ja" bind:value={texts[mode]} data-sample-text/>
    </label>
  </div>
  <div class="grid gap-1">
    <div class="bg-background relative grid h-20 place-items-center overflow-hidden rounded-lg" data-wave>
      {#if track}
        <svg viewBox={'0 -1 '+track.envelope.length+' 2'} preserveAspectRatio="none" role="img" aria-label={t('spAudioPreview')} class="text-primary h-full w-full">
          {#each track.envelope as pair,i (i)}
            <line x1={i+.5} x2={i+.5} y1={-pair[1]} y2={-pair[0]} stroke="currentColor" stroke-width=".85"/>
          {/each}
        </svg>
        <span class="bg-foreground absolute inset-y-0 w-px" style:left={100*position/track.seconds+'%'}></span>
      {:else}<span class="text-meta">{busy ? t('spGenerating') : profile.style_id === null ? t('spSelect') : t('spNoSample')}</span>{/if}
    </div>
    {#if track}
      <div class="flex justify-between text-meta tabular-nums">
        {#each [0,.25,.5,.75,1] as fraction (fraction)}<span>{seconds.format(track.seconds*fraction)} {t('spSeconds')}</span>{/each}
      </div>
    {/if}
  </div>
  {#if track}
    <div class="row justify-between">
      <span class={['flex flex-auto basis-40 items-start gap-1.5', stale ? 'text-warning' : 'text-meta']} role="status">
        {#if stale}
          <TriangleAlert class="mt-0.5 shrink-0" size={14} aria-hidden="true"/>
          <span><strong>{t('spOld')}</strong> · {t(original === synthesis ? 'spReprocess' : 'spResynth')}
            {#if busy || playing}<span class="text-meta block">{t(busy ? 'spGenerating' : 'spPlaying')}</span>{/if}
          </span>
        {:else}
          {t(busy ? 'spGenerating' : playing ? 'spPlaying' : 'spCurrent')}
        {/if}
      </span>
      <Button size="sm" variant="outline" disabled={!!busy || unavailable} onclick={()=>listen(true)}><RefreshCw size={14}/>{t('spAgain')}</Button>
    </div>
  {/if}
  <div class="row justify-between">
    <div class="row">
      <Button size="sm" data-listen data-state={playing ? 'playing' : busy ? 'busy' : 'idle'} disabled={!busy && !playing && unavailable} onclick={() => playing || busy ? stop() : listen()}>
        {#if busy || playing}<Square size={13}/>{t('spStop')}{:else}<Play size={14}/>{t('spListen')}{/if}
      </Button>
      {#if track}
        <span class="text-meta tabular-nums">{seconds.format(position)} / {seconds.format(track.seconds)} {t('spSeconds')}</span>
      {/if}
    </div>
    <div class="flex gap-1">
      <Button size="sm" variant="ghost" disabled={!track || !!busy} data-track="source" aria-pressed={side==='source'} onclick={()=>side='source'}>{t('spOriginal')}</Button>
      <Button size="sm" variant="ghost" disabled={!track || !!busy} data-track="output" aria-pressed={side==='output'} onclick={()=>side='output'}>{t('spProcessed')}</Button>
    </div>
  </div>
  {#if error && failed === key}
    <p role="alert" class="notice error wrap-anywhere" data-notice {@attach element => element.scrollIntoView({block:'nearest'})}>{error}</p>
  {/if}
  <div class="control">
    <span class="inline-flex items-center gap-1.5"><Volume2 size={14} aria-hidden="true"/>{t('spPreviewVolume')}</span>
    <NumberControl id="preview-volume" label={t('spPreviewVolume')} range={[0,1]} step={.01} unit="%" percent bind:value={volume}/>
  </div>
  {#if track}
    <dl class="border-border flex flex-wrap gap-2 border-t pt-2 tabular-nums" data-metrics>
      {#each [[t('spLoudness'),level.format(track.lufs)+' LUFS'],[t('spTruePeak'),level.format(track.peak_dbtp)+' dBTP'],[t('spDuration'),seconds.format(track.seconds)+' '+t('spSeconds')]] as [label,value] (label)}
        <div class="flex-1 basis-24"><dt class="text-meta">{label}</dt><dd class="text-primary font-medium">{value}</dd></div>
      {/each}
    </dl>
  {/if}
</div>

<style>
  .sample-heading {display:grid;grid-template-columns:max-content minmax(0,1fr);align-items:end;gap:8px}
  .sample-heading strong {padding-bottom:8px}
  .sample-heading label {grid-column:1/-1}
  @media(min-width:720px){
    .sample-heading {grid-template-columns:max-content minmax(8.5rem,max-content) minmax(0,1fr)}
    .sample-heading label {grid-column:auto}
  }
  .control {display:grid;grid-template-columns:max-content minmax(0,1fr);align-items:center;gap:12px}
  @media(max-width:580px){.control{grid-template-columns:1fr;gap:4px}}
</style>
