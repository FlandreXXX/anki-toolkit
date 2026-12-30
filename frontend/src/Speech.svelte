<script lang="ts">
  import { onMount, onDestroy, untrack } from 'svelte';
  import { AudioLines, Cpu, Database, RefreshCw, SlidersHorizontal } from '@lucide/svelte';
  import { Button } from '$lib/components/ui/button';
  import { Switch } from '$lib/components/ui/switch';
  import { t, locale } from '$lib/i18n';
  import { BridgeError, call, message, start, type AudioAction, type AudioResult, type Config, type Profile, type Voice } from './bridge';
  import Confirm from './Confirm.svelte';
  import Profiles from './Profiles.svelte';
  import Sample from './Sample.svelte';

  type Audio = Config['audio'];
  let { audio = $bindable(), saved, defaults }: {audio: Audio; saved: Audio; defaults: Profile} = $props();
  const tabs = ['spSettings','spProfiles','spModels','spCache'] as const;
  const states = { missing:'spMissing', stopped:'spStopped', ready:'spReady', starting:'spStarting', external:'spExternal' } as const;
  const assignments = ['word_profile','sentence_profile'] as const;
  let tab = $state(0);
  let engine = $state<AudioResult['engine']>();
  let models = $state<Voice[]>();
  let support = $state(false);
  let missing = $state<string[]>([]);
  let cache = $state<AudioResult['cache']>();
  let hub = $state<AudioResult['hub']>();
  let busy = $state<AudioAction>();
  let job = 0;
  let error = $state('');
  let note = $state('');
  let configure = $state(false);
  let adding = $state(false);
  let source = $state('');
  let direct = $state(false);
  let sample = $state<Voice>();
  let confirm = $state<{action: 'add'|'update'|'delete'|'clear'; value:string; title:string}>();
  let ready = $derived(engine?.state === 'ready' || engine?.state === 'external');
  const connection = (a: Audio) => JSON.stringify([a.endpoint,a.executable,a.port,a.device,a.threads,a.timeout]);
  let pending = $derived(connection(audio) !== connection(saved));
  let savedKey = $derived(connection(saved) + saved.cache_mib);
  let disposed = false;
  let previous = '';
  let reload = false;

  $effect(() => {
    const key = savedKey;
    if (previous && previous !== key) untrack(refresh);
    previous = key;
  });
  onMount(refresh);
  onDestroy(() => { disposed = true; cancel(); });

  function cancel() {
    if (job && (busy === 'status' || busy === 'verify' || busy === 'support')) void call('cancel',{id:job});
  }
  function refresh() {
    if (busy) {
      reload = true;
      if (tab === 3) cancel();
    }
    else void run(tab === 3 ? 'stats' : 'status');
  }
  function change(index: number) {
    tab = index;
    sample = undefined;
    note = error = '';
    if (index === 3 || !engine || (ready && !models) || engine.state === 'starting') refresh();
  }
  function used(id: string) {
    return Object.keys({...saved.profiles,...audio.profiles}).filter(name =>
      [audio,saved].some(a => a.profiles?.[name]?.model === id)).join(', ');
  }
  async function request(operation: AudioAction, value = '') {
    busy = operation;
    const task = start('audio',{operation,value});
    job = task.id;
    return task.result;
  }
  async function status() {
    support = false;
    engine = undefined;
    models = undefined;
    sample = undefined;
    const result = await request('status');
    engine = result.engine;
    missing = result.missing ?? [];
    if (!disposed && tab !== 3 && (engine?.state === 'ready' || engine?.state === 'external'))
      models = (await request('list')).models;
  }
  async function run(action: AudioAction, value = '') {
    if (busy) return;
    error = note = '';
    try {
      if (action === 'status') return await status();
      const result = await request(action,value);
      if (result.cache) {
        cache = result.cache;
        if (action !== 'stats') note = t('spRemoved') + ' · ' + cache.removed +
          (cache.bytes > cache.limit ? ' · ' + t('spOver') : '');
      } else if (result.hub) hub = result.hub;
      else if (result.model) {
        const item = result.model;
        models = models?.map(m => m.uuid === item.uuid ? item : m);
        note = item.name + ' · ' + item.version + (item.latest_version ? ' → ' + item.latest_version : '');
      } else if (action === 'discover') audio.executable = result.details?.executable ?? null;
      else if (action === 'verify') note = [result.details?.version,result.details?.executable].join(' · ');
      else if (!disposed) {
        adding = false;
        sample = undefined;
        await status();
      }
    } catch (reason) {
      support = reason instanceof BridgeError && reason.diagnostic.kind === 'audio.psutil';
      error = support && action !== 'support' ? t('spSupport') : message(reason);
    } finally {
      busy = undefined;
      job = 0;
      if (reload && !disposed) { reload = false; refresh(); }
    }
  }
  async function pick(model: boolean) {
    try {
      const file = await call('audioFile',{model});
      if (!file) return;
      if (model) confirm = {action:'add',value:file,title:file};
      else audio.executable = file;
    } catch (reason) { error = message(reason); }
  }
  function size(bytes: number) {
    return (bytes / 1048576).toLocaleString(locale,{maximumFractionDigits:2}) + ' ' + t('spMiB');
  }
</script>

<div class="speech grid min-w-0 gap-3">
  <h1 class="text-[23px] leading-tight font-semibold tracking-[-0.025em]">{t('speech')}</h1>
  <div class="row border-border border-b pb-2">
    {#each tabs as key,i (key)}
      <Button size="sm" variant="ghost" data-audio-tab={i} aria-pressed={tab === i}
        class={tab === i ? 'bg-selected text-primary' : 'text-muted-foreground'} onclick={() => change(i)}>{t(key)}</Button>
    {/each}
  </div>
  {#if busy}
    <div role="status" class="row text-meta">{busy === 'start' || busy === 'restart' ? t('spStarting') : t('spWait')}
      {#if busy === 'status' || busy === 'verify' || busy === 'support'}<Button size="sm" variant="ghost" onclick={cancel}>{t('stop')}</Button>{/if}
    </div>
  {/if}
  {#if error}<div class="notice error wrap-anywhere" role="alert">{error}</div>{/if}
  {#if support && tab !== 3}<div><Button size="sm" disabled={!!busy} onclick={() => run('support')}>{t('install')} psutil</Button></div>{/if}
  {#if note}<div class="notice wrap-anywhere" role="status">{note}</div>{/if}
  {#if tab !== 3 && pending}<p class="notice">{t('spPending')}</p>{/if}
  {#if tab < 2 && missing.length}<p class="notice error">{t('spTools')} · {missing.join(', ')}</p>{/if}
  {#if tab === 0}
    <div class="row justify-between py-1">
      <div class="min-w-0 flex-1"><strong>{t('spDynamic')}</strong>
        <span class="bg-selected text-primary ml-1 rounded-full px-2 py-1 text-[11px]">{audio.enabled ? t('spOn') : t('spOff')}</span>
        <p class="text-meta mt-1">{t('spHint')}</p>
      </div>
      <Switch aria-label={t('spDynamic')} bind:checked={audio.enabled}/>
    </div>
    <section>
      <div class="row"><Cpu size={17}/><h2>AivisSpeech Engine</h2>
        <span class="text-primary">{engine ? t(states[engine.state]) : busy ? t('spWait') : t('spError')}</span>
        <Button size="sm" variant="ghost" class="ml-auto" aria-label={t('refresh')} disabled={!!busy} onclick={refresh}><RefreshCw size={15}/></Button>
      </div>
      {#if saved.endpoint}<p class="text-meta">{t('spPrivacy')}</p>{/if}
      <p class="text-meta wrap-anywhere">{[saved.endpoint ? t('spExternal') : t('spLocal'),engine?.version,engine?.device?.toUpperCase(),engine?.endpoint ?? saved.endpoint ?? engine?.executable].filter(Boolean).join(' · ')}</p>
      {#if engine?.state === 'ready' || engine?.state === 'external'}
        <details><summary>{t('spDiagnose')}</summary>
          <p class="text-meta pt-2 wrap-anywhere">{[engine.executable,engine.endpoint,engine.version,
            ...Object.entries(engine.devices ?? {}).filter(([,v])=>v).map(([k])=>k.toUpperCase())].filter(Boolean).join(' · ')}</p>
        </details>
      {/if}
      {#if engine?.restart_required}<p class="notice">{t('spRequired')}</p>{/if}
      <div class="row">
        {#if !saved.endpoint}
          {#if engine?.state === 'missing' || engine?.installation === 'managed'}
            <Button size="sm" disabled={!!busy} onclick={() => run(engine?.state === 'missing' ? 'install':'update-engine')}>{engine?.state === 'missing' ? t('install'):t('update')}</Button>
          {/if}
          {#if engine?.state === 'stopped' || (!engine && !busy && !support)}
            <Button size="sm" disabled={!!busy || support} onclick={() => run('start')}>{t('spStart')}</Button>
          {:else if ready}
            <Button size="sm" variant="outline" disabled={!!busy} onclick={() => run('stop')}>{t('spStop')}</Button>
            <Button size="sm" variant="outline" disabled={!!busy} onclick={() => run('restart')}>{t('spRestart')}</Button>
          {/if}
          {#if engine?.state === 'stopped'}<Button size="sm" variant="ghost" disabled={!!busy} onclick={() => run('verify')}>{t('spDiagnose')}</Button>{/if}
        {/if}
        <Button size="sm" variant="outline" aria-expanded={configure} data-configure onclick={() => configure = !configure}><SlidersHorizontal size={14}/>{t('spConfigure')}</Button>
      </div>
      {#if configure}
        <div class="fields connection">
          <label>{t('spMode')}<select value={audio.endpoint !== null ? 'api':'local'} onchange={e => audio.endpoint = e.currentTarget.value === 'api' ? saved.endpoint ?? '' : null}>
            <option value="local">{t('spLocal')}</option><option value="api">{t('spExternal')}</option>
          </select></label>
          <label>{t('spTimeout')}<input type="number" min="1" max="3600" bind:value={audio.timeout}/></label>
          {#if audio.endpoint !== null}
            <label class="col-span-full">{t('spAddress')}<input bind:value={audio.endpoint} placeholder="https://…"/></label>
            {#if !saved.endpoint}<p class="text-meta col-span-full">{t('spPrivacy')}</p>{/if}
          {:else}
            <label>{t('spDevice')}<select bind:value={audio.device}><option value="cpu">CPU</option><option value="gpu">GPU</option></select></label>
            <label>{t('spPort')}<input type="number" min="1" max="65535" bind:value={audio.port}/></label>
            <label>{t('spThreads')}<input type="number" min="0" max="1024" bind:value={audio.threads}/></label>
            <div class="row col-span-full">
              <input aria-label={t('spPath')} class="flex-1" placeholder={engine?.executable ?? t('spPath')} value={audio.executable ?? ''} oninput={e => audio.executable = e.currentTarget.value || null}/>
              <Button variant="outline" size="sm" onclick={() => pick(false)}>{t('spFile')}</Button>
              <Button variant="ghost" size="sm" disabled={!!busy} onclick={() => run('discover')}>{t('spFind')}</Button>
            </div>
          {/if}
        </div>
      {/if}
    </section>
    <section>
      <h2>{t('spCard')}</h2>
      <div class="fields">
        {#each assignments as key (key)}
          <label>{t(key === 'word_profile' ? 'spWord':'spSentence')}
            <select bind:value={audio[key]}><option value={null}>{t('spNone')}</option>
              {#each Object.keys(audio.profiles ?? {}) as name (name)}<option value={name}>{name}</option>{/each}
            </select>
          </label>
        {/each}
      </div>
      <div><Button size="sm" variant="outline" onclick={() => change(1)}>{t('spManage')}</Button></div>
    </section>
  {:else if tab === 1}
    {#key connection(saved)}
      <Profiles bind:audio {models} {defaults} onModels={() => change(2)}/>
    {/key}
  {:else if tab === 2}
    <div class="row"><h2 class="mr-auto">{t('spModels')}</h2>
      <Button size="sm" variant="outline" disabled={!!busy} onclick={refresh}>{t('refresh')}</Button>
      <Button size="sm" disabled={!models || !!busy} data-add onclick={() => adding = !adding}>{t('spAdd')}</Button>
    </div>
    {#if adding && models}
      <section>
        <div class="row">
          <select aria-label={t('spAdd')} disabled={!!busy} bind:value={direct} onchange={() => {source='';hub=undefined}}>
            <option value={false}>AivisHub</option><option value={true}>HTTPS · AIVMX</option>
          </select>
          <input class="flex-1" placeholder={direct ? 'https://…/model.aivmx' : t('spSource')} aria-label={t('spSource')} bind:value={source} oninput={() => hub=undefined} disabled={!!busy}/>
          {#if !direct}<Button size="sm" disabled={!!busy || !source} onclick={() => run('hub',source.trim())}>{t('check')}</Button>{/if}
          <Button size="sm" variant="outline" disabled={!!busy} onclick={() => pick(true)}>{t('spFile')}</Button>
        </div>
        {#if hub}<strong>{hub.name} · {hub.version} · {hub.license_type}</strong><p class="max-h-40 overflow-auto whitespace-pre-wrap wrap-anywhere">{hub.license_text ?? ''}</p>{/if}
        {#if hub || (direct && /^https:\/\//i.test(source) && !source.toLowerCase().startsWith('https://hub.aivis-project.com/'))}
          <Button size="sm" disabled={!!busy} onclick={() => confirm={action:'add',value:hub?.uuid ?? source,title:hub?.name ?? source}}>{t('install')}</Button>
        {/if}
      </section>
    {/if}
    {#if !models && !busy}<p class="notice">{t('spNoCatalog')}</p>
    {:else if models?.length === 0}<p class="text-meta">{t('spEmpty')}</p>{/if}
    {#each models ?? [] as model (model.uuid)}
      <section>
        <div class="row"><AudioLines size={17}/><h2 class="min-w-0 flex-[1_1_230px] wrap-anywhere">{model.name}</h2>
          <span class="text-meta">{model.loaded ? t('spMemory'):t('spDisk')}</span>
          <Button size="sm" variant="outline" disabled={!!busy} onclick={() => sample = sample?.uuid === model.uuid ? undefined : model}>{t('spListen')}</Button>
        </div>
        {#if used(model.uuid)}<p class="text-meta wrap-anywhere">{t('spUsed')} · {used(model.uuid)}</p>{/if}
        {#if sample?.uuid === model.uuid}
          {#each model.speakers.flatMap(s=>s.styles).filter(s=>s.type === 'talk').slice(0,1) as style (style.id)}
            <Sample profile={{...defaults,model:model.uuid,style_id:style.id}}/>
          {:else}<p>{t('spUnavailable')}</p>{/each}
        {/if}
        <details><summary>{t('details')}</summary>
          <div class="grid gap-2 pt-2 wrap-anywhere">
            <p>{[model.version,model.architecture,model.license,model.uuid].filter(Boolean).join(' · ')}</p>
            {#each model.speakers as s (s.uuid)}<p>{s.name} · {s.styles.map(v=>v.name).join(', ')} {s.languages?.join(', ')}</p>{/each}
            {#if model.latest_version}<p>{t('version',{version:model.latest_version})}</p>{/if}
            <div class="row">
              <Button size="sm" variant="outline" disabled={!!busy} onclick={() => run(model.loaded?'unload':'load',model.uuid)}>{model.loaded?t('spUnload'):t('spLoad')}</Button>
              <Button size="sm" variant="outline" disabled={!!busy} onclick={() => run('check',model.uuid)}>{t('check')}</Button>
              {#if model.update_available}<Button size="sm" disabled={!!busy} onclick={() => confirm={action:'update',value:model.uuid,title:model.name}}>{t('update')}</Button>{/if}
              <Button size="sm" variant="ghost" data-delete disabled={!!busy} onclick={() => confirm={action:'delete',value:model.uuid,title:model.name}}>{t('remove')}</Button>
            </div>
          </div>
        </details>
      </section>
    {/each}
  {:else}
    <section>
      <div class="row"><Database size={16}/><h2 class="mr-auto">{t('spCache')}</h2>
        <Button size="sm" variant="ghost" disabled={!!busy} onclick={refresh}>{t('refresh')}</Button>
      </div>
      {#if cache}
        <strong>{size(cache.bytes)} / {size(cache.limit)}</strong>
        <div class="bg-background border-border flex h-3 overflow-hidden rounded-full border">
          <div class="bg-primary" style:width={100*cache.source_bytes/Math.max(cache.limit,cache.bytes)+'%'}></div>
          <div class="bg-muted-foreground" style:width={100*(cache.bytes-cache.source_bytes)/Math.max(cache.limit,cache.bytes)+'%'}></div>
        </div>
        <div class="row justify-between text-meta">
          <span><span class="text-primary">●</span> {t('spRaw')} · {cache.sources} · {size(cache.source_bytes)}</span>
          <span>● {t('spDone')} · {cache.entries-cache.sources} · {size(cache.bytes-cache.source_bytes)}</span>
        </div>
      {/if}
      <div class="row"><label>{t('spBudget')} <input type="number" min="1" max="1048576" bind:value={audio.cache_mib}/></label>
        <Button size="sm" variant="outline" disabled={!!busy || audio.cache_mib !== saved.cache_mib} onclick={() => run('prune')}>{t('spPrune')}</Button>
        <Button size="sm" variant="outline" disabled={!!busy} data-clear onclick={() => confirm={action:'clear',value:'',title:t('clear')}}>{t('clear')}</Button>
        <Button size="sm" variant="ghost" onclick={() => call('openCache',{}).catch(e=>error=message(e))}>{t('spOpen')}</Button>
      </div>
      {#if saved.cache_mib !== audio.cache_mib}<p class="text-meta">{t('spSaveLimit')}</p>{/if}
    </section>
  {/if}
</div>
{#if confirm}
  <Confirm title={confirm.title} label={t(confirm.action === 'clear' ? 'clear' : confirm.action === 'add' ? 'install':confirm.action)}
    description={confirm.action === 'clear' ? t('spAll') : t('spRisk') + ' ' + used(confirm.value)}
    onAnswer={yes => {if (yes && confirm) void run(confirm.action,confirm.value);confirm=undefined}}/>
{/if}

<style>
  .speech :global(section) { display:grid; gap:12px; min-width:0; padding:15px 16px; border:1px solid var(--border); background:var(--card); border-radius:14px }
  .speech :global(h2) { font-weight:600; font-size:15px }
  .speech :global(.row) { display:flex; flex-wrap:wrap; gap:8px; align-items:center; min-width:0 }
  .speech :global(.fields) { display:grid; gap:12px; grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr)) }
  .speech :global(.fields.connection) {grid-template-columns:repeat(auto-fit,minmax(min(100%,140px),1fr))}
  .speech :global(.row > input.flex-1), .speech :global(.row > select.flex-1) {flex-basis:160px}
  .speech :global(.fields label) { display:grid; gap:5px; min-width:0 }
  .speech :global(select), .speech :global(input:not([aria-invalid])) { min-width:0; max-width:100%; height:35px; border:1px solid var(--input); border-radius:8px; padding:0 9px; background:var(--background); text-overflow:ellipsis }
  .speech :global(summary) { cursor:pointer; font-weight:500; color:var(--muted-foreground) }
  .speech :global(section > *) { min-width:0 }
</style>
