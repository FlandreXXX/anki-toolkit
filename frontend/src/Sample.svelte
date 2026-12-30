<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { Play, Square, RefreshCw } from '@lucide/svelte';
  import { Button } from '$lib/components/ui/button';
  import { t } from '$lib/i18n';
  import { call, start, message, type Profile, type AudioResult } from './bridge';

  let { profile }: {profile: Profile} = $props();
  let texts = $state({word:'もうすこし{もう少し}',sentence:'もう少し待ってください。'});
  let mode = $state<'word'|'sentence'>('word');
  let side = $state<'source'|'output'>('output');
  let result = $state.raw<AudioResult>();
  let track = $derived(result?.[side]);
  let key = $derived(JSON.stringify([profile,mode,texts[mode]]));
  let prepared = $state('');
  let busy = $state(0);
  let error = $state('');
  let position = $state(0);
  let playing = $state(false);
  let context: AudioContext | undefined;
  let source: AudioBufferSourceNode | undefined;
  let frame = 0;
  let serial = 0;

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
    try {
      context ??= new AudioContext();
      await context.resume();
      if (id !== serial) return;
      if (force || prepared !== key) {
        const job = start('audio',{operation:'preview',text:texts[mode],mode,profile});
        busy = job.id;
        const response = await job.result;
        if (serial !== id || requested !== key) return;
        result = response;
        prepared = requested;
        busy = 0;
      }
      const available = await call('canPreview',{});
      if (serial !== id || requested !== key) return;
      if (!available) {
        error = t('spPlayerBusy');
        return;
      }
      if (!track) throw new Error();
      const raw = atob(track.pcm);
      const bytes = new Uint8Array(raw.length);
      for (let i=0;i<raw.length;i++) bytes[i]=raw.charCodeAt(i);
      const samples = new Float32Array(bytes.buffer);
      const buffer = context.createBuffer(track.channels,samples.length / track.channels,track.rate);
      for (let channel=0;channel<track.channels;channel++) {
        const dest = buffer.getChannelData(channel);
        for (let i=0;i<dest.length;i++) dest[i]=samples[i*track.channels+channel];
      }
      source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(context.destination);
      source.onended = () => { if (serial === id) stop(); };
      playing = true;
      const began = context.currentTime;
      source.start();
      function tick() {
        position = (context?.currentTime ?? began) - began;
        frame = requestAnimationFrame(tick);
      }
      tick();
    } catch (reason) {
      if (serial === id) {
        error = busy ? message(reason) : t('spPlayError');
        stop();
      }
    }
  }
</script>

<div class="grid gap-2">
  <div class="row">
    <select aria-label={t('spText')} bind:value={mode}><option value="word">{t('spOne')}</option><option value="sentence">{t('spPhrase')}</option></select>
    <input class="flex-1" lang="ja" aria-label={t('spText')} bind:value={texts[mode]}/>
    <Button size="sm" data-listen disabled={!busy && !playing && (profile.style_id === null || !texts[mode].trim())} onclick={() => playing || busy ? stop() : listen()}>
      {#if busy || playing}<Square size={13}/>{t('spStop')}{:else}<Play size={14}/>{t('spListen')}{/if}
    </Button>
  </div>
  <div class="bg-background relative grid h-20 place-items-center overflow-hidden rounded-lg">
    {#if track}
      <svg viewBox={'0 -1 '+track.envelope.length+' 2'} preserveAspectRatio="none" role="img" aria-label={t('preview')} class="text-primary h-full w-full">
        {#each track.envelope as pair,i (i)}
          <line x1={i+.5} x2={i+.5} y1={-pair[1]} y2={-pair[0]} stroke="currentColor" stroke-width=".85"/>
        {/each}
      </svg>
      <span class="bg-foreground absolute inset-y-0 w-px" style:left={100*position/track.seconds+'%'}></span>
    {:else}<span class="text-meta">{busy ? t('spWait') : profile.style_id === null ? t('spSelect') : t('preview')}</span>{/if}
  </div>
  {#if track}
    <div class="row text-meta justify-between tabular-nums">
      {#each [0,.25,.5,.75,1] as fraction (fraction)}<span>{(track.seconds*fraction).toFixed(2)} {t('spSeconds')}</span>{/each}
    </div>
  {/if}
  <div class="row">
    <Button size="sm" class={side==='source'?'bg-selected text-primary':''} variant="ghost" aria-pressed={side==='source'} onclick={()=>side='source'}>{t('spOriginal')}</Button>
    <Button size="sm" class={side==='output'?'bg-selected text-primary':''} variant="ghost" aria-pressed={side==='output'} onclick={()=>side='output'}>{t('spProcessed')}</Button>
    {#if track}
      <span class="text-meta tabular-nums">{track.lufs.toFixed(1)} LUFS · {track.peak_dbtp.toFixed(1)} dBTP · {position.toFixed(2)} / {track.seconds.toFixed(2)} {t('spSeconds')}</span>
      <Button size="sm" variant="ghost" disabled={!!busy} aria-label={t('spAgain')} onclick={()=>listen(true)}><RefreshCw size={14}/></Button>
    {/if}
  </div>
  {#if busy || (track && prepared !== key)}<p class="text-meta" role="status">{busy ? t('spWait'):t('spOld')}</p>{/if}
  {#if error}<p role="alert" class="notice error">{error}</p>{/if}
</div>
