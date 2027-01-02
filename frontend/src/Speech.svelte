<script lang="ts">
  import { onMount, onDestroy, untrack } from 'svelte';
  import { AudioLines, Cpu, Trash2, Database, RefreshCw, SlidersHorizontal, Loader2 } from '@lucide/svelte';
  import { Button } from '$lib/components/ui/button';
  import { AlertDialog, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '$lib/components/ui/alert-dialog/index.js';
  import { Switch } from '$lib/components/ui/switch';
  import { t, locale, unit } from '$lib/i18n';
  import { BridgeError, call, message, start, type AudioAction, type AudioResult, type Config, type Profile, type Voice } from './bridge';
  import { modelVoice, profileUsesModel } from './audio-models';
  import { AUDIO_RANGES, numberIn, validEndpoint } from './audio-validation';
  import Confirm from './Confirm.svelte';
  import Profiles from './Profiles.svelte';
  import BulkAudio from './BulkAudio.svelte';
  import Sample from './Sample.svelte';

  type Audio = Config['audio'];
  type SpeechTab = 'settings'|'profiles'|'models'|'cache';
  let { audio = $bindable(), saved, defaults, onDraft, leaveProfile }: {
    audio: Audio; saved: Audio; defaults: Profile;
    onDraft: (edited?:boolean)=>void; leaveProfile: (leave:()=>void)=>void;
  } = $props();
  const tabs: {id: SpeechTab; label: Parameters<typeof t>[0]}[] = [
    {id:'settings', label:'spSettings'}, {id:'profiles', label:'spProfiles'},
    {id:'models', label:'spModels'}, {id:'cache', label:'spCache'},
  ];
  const states = { missing:'spMissing', stopped:'spStopped', ready:'spReady', starting:'spStarting', external:'spConnected', unresponsive:'spUnresponsive' } as const;
  const operationErrors: Partial<Record<AudioAction, Parameters<typeof t>[0]>> = {
    status:'spConnectError', start:'spStartError', restart:'spStartError',
    add:'spInstallError', clear:'spClearError', prune:'spClearError',
  };
  const selfContainedErrors = new Set(['audio.model', 'audio.gpu_unavailable']);
  const cancellable: AudioAction[] = ['status','verify','support','list','hub','check','stats'];
  const assignments = ['word_profile','sentence_profile'] as const;
  let tab = $state<SpeechTab>('settings');
  let engine = $state<AudioResult['engine']>();
  let models = $state<Voice[]>();
  let support = $state(false);
  let missing = $state<string[]>([]);
  let cache = $state<AudioResult['cache']>();
  let hub = $state<AudioResult['hub']>();
  let busy = $state<AudioAction>();
  let bulkBusy = $state(false);
  let job = 0;
  let error = $state('');
  let note = $state('');
  let noteTimer: ReturnType<typeof setTimeout> | undefined;
  type LicenseView = { title: string; type: string; text: string | null; source: string; url?: string | null; name: string };
  let license = $state<LicenseView>();
  let licenseNote = $state('');
  const HUB = 'https://hub.aivis-project.com/aivm-models/';
  let configure = $state(false);
  let adding = $state(false);
  let source = $state('');
  let origin = $state('hub');
  function closeInstall() {
    adding = false;
    source = '';
    hub = undefined;
    origin = 'hub';
  }
  let sample = $state<Voice>();
  let confirm = $state<{action: 'add'|'update'|'delete'|'clear'; value:string; title:string; expected?:string; server:string}>();
  let ready = $derived(engine?.state === 'ready' || engine?.state === 'external');
  let starting = $derived(busy === 'start' || busy === 'restart' || engine?.state === 'starting');
  let transitioning = $derived(starting || busy === 'stop' || busy === 'install' || busy === 'update-engine');
  let statusText = $derived(starting ? t('spStarting')
    : transitioning ? t('spWait') : engine ? t(states[engine.state]) : busy ? t('spWait') : t('spError'));
  const connection = (a: Audio) => JSON.stringify([a.endpoint,a.executable,a.port,a.device,a.threads,a.timeout]);
  let pending = $derived(connection(audio) !== connection(saved));
  let savedKey = $derived(connection(saved) + saved.cache_mib);
  let disposed = false;
  let previous = '';
  let reload = false;
  let generation = 0;

  $effect(() => {
    const key = savedKey;
    if (previous && previous !== key) {
      generation++;
      engine = undefined;
      models = undefined;
      cache = undefined;
      hub = undefined;
      sample = undefined;
      confirm = undefined;
      cancel();
      untrack(refresh);
    }
    previous = key;
  });
  function ask(action: 'add'|'update'|'delete'|'clear', value: string, title: string, expected?: string) {
    confirm = { action, value, title, expected, server: savedKey };
  }
  function notify(text: string, duration = 4000) {
    if (noteTimer) clearTimeout(noteTimer);
    note = text;
    noteTimer = setTimeout(() => { noteTimer = undefined; note = ''; }, duration);
  }
  function clearNote() {
    if (noteTimer) clearTimeout(noteTimer);
    noteTimer = undefined;
    note = '';
  }
  function clearMessages() {
    error = '';
    clearNote();
  }
  function hubSource() {
    return hub?.source || (hub ? HUB + hub.uuid : '');
  }
  function showLicense(view: LicenseView) {
    license = view;
    licenseNote = '';
  }
  function hubLicense() {
    if (!hub) return;
    showLicense({ title: `${hub.name} · ${hub.version}`, type: hub.license_type,
      text: hub.license_text, source: hubSource(), url: hub.license_url, name: hub.name });
  }
  function modelLicense(model: Voice, type: string) {
    showLicense({ title: model.name, type, text: model.license,
      source: model.source_url || HUB + model.uuid, name: model.name });
  }
  function customLicense(value: string | null) {
    if (!value) return false;
    const trimmed = value.trim();
    return trimmed.includes('\n') || trimmed.length > 80;
  }
  async function copyLicense() {
    if (!license?.text) return;
    try {
      await call('copyText', { text: license.text });
      licenseNote = t('spCopied');
    } catch (reason) { licenseNote = message(reason); }
  }
  async function saveLicense() {
    if (!license?.text) return;
    try {
      const path = await call('saveText', { text: license.text, name: `${license.name}.txt` });
      if (path) licenseNote = t('spLicenseSaved');
    } catch (reason) { licenseNote = message(reason); }
  }
  function openExternal(url: string, inModal = false) {
    void call('openUrl', { url }).catch(reason => {
      if (inModal) licenseNote = message(reason);
      else error = message(reason);
    });
  }
  onMount(refresh);
  onDestroy(() => { disposed = true; cancel(); if (noteTimer) clearTimeout(noteTimer); });

  function cancel() {
    if (job && cancellableOnClose(busy)) void call('cancel',{id:job});
  }
  function cancellableOnClose(action: AudioAction | undefined) {
    return !!action && cancellable.includes(action);
  }
  function cancellableManually(action: AudioAction | undefined) {
    return action === 'status' || action === 'verify' || action === 'support';
  }
  function refresh() {
    if (busy) {
      reload = true;
      if (tab === 'cache') cancel();
    }
    else void run(tab === 'cache' ? 'stats' : 'status');
  }
  function change(next: SpeechTab) {
    if (next !== tab) leaveProfile(() => selectTab(next));
  }
  function selectTab(next: SpeechTab) {
    tab = next;
    sample = undefined;
    clearMessages();
    if (next === 'cache' || !engine || (ready && !models) || engine.state === 'starting') refresh();
  }
  function used(id: string) {
    return Object.keys({...saved.profiles,...audio.profiles}).filter(name =>
      [audio,saved].some(a => profileUsesModel(models, a.profiles?.[name], id)));
  }
  async function request(operation: AudioAction, value = '', expected?: string) {
    busy = operation;
    const task = start('audio',{operation,value,expected});
    job = task.id;
    return task.result;
  }
  async function loadModels(expected: number) {
    if (disposed || expected !== generation) return;
    if (tab !== 'cache' && (engine?.state === 'ready' || engine?.state === 'external')) {
      const listed = await request('list');
      if (expected !== generation || disposed) return;
      models = listed.models;
    }
  }
  async function status(expected = generation) {
    if (disposed || expected !== generation) return;
    support = false;
    engine = undefined;
    models = undefined;
    sample = undefined;
    const result = await request('status');
    if (expected !== generation || disposed) return;
    engine = result.engine;
    missing = result.missing ?? [];
    await loadModels(expected);
  }
  async function run(action: AudioAction, value = '', expected?: string) {
    if (busy) return;
    clearMessages();
    const executable = audio.executable;
    const started = generation;
    try {
      if (action === 'status') return await status();
      const result = await request(action,value,expected);
      if (disposed || started !== generation) return;
      if (result.cache) {
        cache = result.cache;
        if (action !== 'stats') notify(t('spRemoved') + ' · ' + cache.removed +
          (cache.bytes > cache.limit ? ' · ' + t('spOver') : ''));
      } else if (result.hub) hub = result.hub;
      else if (result.engine) {
        support = false;
        engine = result.engine;
        missing = result.missing ?? missing;
        sample = undefined;
        await loadModels(started);
      }
      else if (result.model) {
        const item = result.model;
        models = models?.map(m => m.uuid === item.uuid ? item : m);
        notify(item.name + ' · ' + t(item.update_available ? 'spAvailable' : 'spChecked'));
      } else if (action === 'discover' && audio.executable === executable) audio.executable = result.details?.executable ?? null;
      else if (action === 'verify') notify([result.details?.version,result.details?.executable].join(' · '));
      else {
        closeInstall();
        if (action === 'add' || action === 'update' || action === 'delete')
          notify(t(action === 'add' ? 'spAdded' : action === 'update' ? 'spUpdated' : 'spDeleted'));
        sample = undefined;
        await status();
      }
    } catch (reason) {
      if (disposed || started !== generation) return;
      if (action === 'add') hub = undefined;
      support = reason instanceof BridgeError && reason.diagnostic.kind === 'audio.psutil';
      const context = busy && operationErrors[busy];
      const detailed = reason instanceof BridgeError && selfContainedErrors.has(reason.diagnostic.kind);
      if (support && action !== 'support') error = t('spSupport');
      else if (context && reason instanceof BridgeError && reason.diagnostic.kind === 'unexpected') error = t(context);
      else error = context && !detailed ? t(context) + ' ' + message(reason) : message(reason);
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
      if (model) ask('add', file, file);
      else audio.executable = file;
    } catch (reason) { error = message(reason); }
  }
  function reveal(element: HTMLElement) {
    element.scrollIntoView({block:'nearest'});
  }
  function count(total: number) {
    return total.toLocaleString(locale)+' '+unit('records',total);
  }
  function size(bytes: number) {
    return (bytes / 1048576).toLocaleString(locale,{maximumFractionDigits:2}) + ' ' + t('spMiB');
  }
  function consequences(id: string) {
    return used(id).map(name => {
      const roles = assignments.filter(key => [audio,saved].some(a =>
        a[key] === name && profileUsesModel(models, a.profiles?.[name], id)));
      return '• ' + [name,...roles.map(key => t(key === 'word_profile' ? 'spWord' : 'spSentence'))].join(' · ');
    });
  }
</script>

{#snippet detail(label: string, value?: string | null)}
  {#if value}<div class="min-w-0"><dt class="text-meta">{label}</dt><dd class="select-text">{value}</dd></div>{/if}
{/snippet}

<div class={["speech grid min-w-0 gap-3", {storage:tab === 'cache'}]}>
  <h1 class="text-[23px] leading-tight font-semibold tracking-[-0.025em]">{t('speech')}</h1>
  <div class="row border-border border-b pb-2">
    {#each tabs as item (item.id)}
      <Button size="sm" variant="ghost" disabled={bulkBusy} data-audio-tab={item.id} aria-pressed={tab === item.id}
        class="text-muted-foreground" onclick={() => change(item.id)}>{t(item.label)}</Button>
    {/each}
  </div>
  {#if busy}
    <div role="status" class="notice toast row wrap-anywhere">{busy === 'start' || busy === 'restart' ? t('spStarting') : t('spWait')}
      {#if cancellableManually(busy)}<Button size="sm" variant="ghost" onclick={cancel}>{t('stop')}</Button>{/if}
    </div>
  {/if}
  {#if error}<div class="notice error wrap-anywhere" role="alert" data-notice {@attach reveal}>{error}</div>{/if}
  {#if support && tab !== 'cache'}<div><Button size="sm" disabled={!!busy} onclick={() => run('support')}>{t('install')} psutil</Button></div>{/if}
  {#if note}<div class="notice toast wrap-anywhere" role="status" data-notice>{note}</div>{/if}
  {#if tab !== 'cache' && pending}<p class="notice">{t('spPending')}</p>{/if}
  {#if (tab === 'settings' || tab === 'profiles') && missing.length}<p class="notice error">{t('spTools')} · {missing.join(', ')}</p>{/if}
  {#if tab === 'settings'}
    <div class="row justify-between py-1">
      <div class="min-w-0 flex-1"><strong>{t('spDynamic')}</strong>
        <span class="bg-selected text-primary ml-1 rounded-full px-2 py-1 text-[11px]">{audio.enabled ? t('spOn') : t('spOff')}</span>
        <p class="text-meta mt-1">{t('spHint')}</p>
      </div>
      <Switch aria-label={t('spDynamic')} bind:checked={audio.enabled}/>
    </div>
    <section>
      <div class="row"><Cpu size={17}/><h2>AivisSpeech Engine</h2>
        <span class="ml-auto inline-flex items-center gap-1.5" data-engine>
          {#if transitioning}
            <Loader2 size={13} class="text-primary motion-safe:animate-spin" aria-hidden="true"/>
          {:else}
            <span class={['size-2 rounded-full', ready ? 'bg-success' : !engine && !busy || engine?.state === 'unresponsive' ? 'bg-destructive' : 'bg-muted-foreground']}></span>
          {/if}
          {statusText}
        </span>
        <Button size="icon-sm" variant="ghost" title={t('spRefresh')} aria-label={t('spRefresh')} disabled={!!busy} onclick={refresh}><RefreshCw size={15}/></Button>
      </div>
      {#if saved.endpoint}<p class="text-meta">{t('spPrivacy')}</p>{/if}
      <p class="text-meta wrap-anywhere">{[saved.endpoint ? t('spExternal') : t('spLocal'),engine?.version,engine?.device?.toUpperCase(),engine?.endpoint ?? saved.endpoint ?? engine?.executable].filter(Boolean).join(' · ')}</p>
      {#if engine?.state === 'ready' || engine?.state === 'external'}
        <details><summary data-diagnostics>{t('spDiagnose')}</summary>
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
          {:else if ready || engine?.state === 'unresponsive'}
            <Button size="sm" variant="outline" disabled={!!busy} onclick={() => run('stop')}>{t('spStop')}</Button>
            <Button size="sm" variant="outline" disabled={!!busy} onclick={() => run('restart')}>{t('spRestart')}</Button>
          {/if}
          {#if engine?.state === 'stopped'}<Button size="sm" variant="ghost" disabled={!!busy} onclick={() => run('verify')}>{t('spDiagnose')}</Button>{/if}
        {/if}
        <Button size="sm" variant="outline" aria-expanded={configure} data-configure onclick={() => configure = !configure}><SlidersHorizontal size={14}/>{t('spConfigure')}</Button>
      </div>
      {#if configure}
        <div class={['fields border-border border-t pt-3', {connection:audio.endpoint === null, external:audio.endpoint !== null}]}>
          <label>{t('spMode')}<select value={audio.endpoint !== null ? 'api':'local'} onchange={e => audio.endpoint = e.currentTarget.value === 'api' ? saved.endpoint ?? '' : null}>
            <option value="local">{t('spLocal')}</option><option value="api">{t('spExternal')}</option>
          </select></label>
          {#if audio.endpoint !== null}
            <label>{t('spAddress')}<input bind:value={audio.endpoint} title={audio.endpoint} placeholder="https://…" aria-invalid={!validEndpoint(audio.endpoint)} data-field="endpoint"/></label>
          {:else}
            <label>{t('spDevice')}<select bind:value={audio.device}><option value="cpu">CPU</option><option value="gpu">GPU</option></select></label>
            <div class="grid col-span-full gap-1.5">
              <label for="engine-path">{t('spPath')}</label>
              <div class="row">
                <input id="engine-path" class="flex-1" placeholder={t('spAuto')} title={audio.executable ?? engine?.executable ?? t('spAuto')} value={audio.executable ?? ''} oninput={e => audio.executable = e.currentTarget.value || null}/>
                <Button variant="outline" size="sm" onclick={() => pick(false)}>{t('spFile')}</Button>
                <Button variant="ghost" size="sm" disabled={!!busy} onclick={() => run('discover')}>{t('spFind')}</Button>
              </div>
            </div>
          {/if}
          <div class="fields col-span-full">
            {#if audio.endpoint === null}
              <label>{t('spPort')}<input type="number" min={AUDIO_RANGES.port[0]} max={AUDIO_RANGES.port[1]} aria-invalid={!numberIn(audio.port,...AUDIO_RANGES.port,true)} bind:value={audio.port} data-field="port"/></label>
              <label>{t('spThreads')}<input type="number" min={AUDIO_RANGES.threads[0]} max={AUDIO_RANGES.threads[1]} aria-invalid={!numberIn(audio.threads,...AUDIO_RANGES.threads,true)} bind:value={audio.threads} data-field="threads"/></label>
            {/if}
            <label>{t('spTimeout')}<input type="number" min={AUDIO_RANGES.timeout[0]} max={AUDIO_RANGES.timeout[1]} aria-invalid={!numberIn(audio.timeout,...AUDIO_RANGES.timeout,true)} bind:value={audio.timeout} data-field="timeout"/></label>
          </div>
          {#if audio.endpoint !== null && !saved.endpoint}<p class="text-meta col-span-full">{t('spPrivacy')}</p>{/if}
        </div>
      {/if}
    </section>
    <section>
      <h2>{t('spCard')}</h2>
      <div class="fields">
        {#each assignments as key (key)}
          <label>{t(key === 'word_profile' ? 'spWord':'spSentence')}
            <select title={audio[key] ?? undefined} bind:value={audio[key]} data-field={key}><option value={null}>{t('spNone')}</option>
              {#each Object.keys(audio.profiles ?? {}) as name (name)}<option value={name}>{name}</option>{/each}
            </select>
          </label>
        {/each}
      </div>
      <div><Button size="sm" variant="outline" onclick={() => change('profiles')}>{t('spManage')}</Button></div>
    </section>
  {:else if tab === 'profiles'}
    {#key connection(saved)}
      <Profiles {onDraft} bind:audio {models} {defaults} onModels={() => change('models')}/>
    {/key}
  {:else if tab === 'models'}
    <div class="row">
      <h2 class="mr-auto">{t('spCatalog')}</h2>
      <div class="row">
        <Button size="sm" variant="outline" disabled={!!busy} onclick={refresh}>{t('refresh')}</Button>
        {#if !adding || !models}<Button size="sm" disabled={!models || !!busy} data-add onclick={() => adding=true}>{t('spAdd')}</Button>{/if}
      </div>
    </div>
    {#if adding && models}
      <section data-install>
        <div class="row justify-between">
          <h2>{t('spAddTitle')}</h2>
          <Button size="sm" variant="ghost" disabled={!!busy} onclick={closeInstall}>{t('cancel')}</Button>
        </div>
        <div class="fields">
          <label>{t('spSelectSource')}
            <select disabled={!!busy} bind:value={origin} onchange={() => {source='';hub=undefined}}>
              <option value="hub">AivisHub</option><option value="https">HTTPS · AIVMX</option>
              <option value="file">{t('spLocalFile')}</option>
            </select>
          </label>
          {#if origin !== 'file'}
            <label>{origin === 'hub' ? t('spSource') : t('spLink')}
              <input placeholder={origin === 'https' ? 'https://…/model.aivmx' : ''} bind:value={source} oninput={() => hub=undefined} disabled={!!busy}/>
            </label>
          {/if}
        </div>
        {#if hub}
          <div class="grid gap-1 wrap-anywhere" data-license>
            <strong>{hub.name} · {hub.version}</strong>
            <p data-license-type>{t('license')} · {hub.license_type}</p>
            <div class="row">
              {#if hub.license_url}
                <Button size="sm" variant="outline" data-license-url onclick={() => { const url = hub?.license_url; if (url) openExternal(url); }}>{t('spLicenseOpen')} ↗</Button>
              {:else if hub.license_text}
                <Button size="sm" variant="outline" data-license-terms onclick={hubLicense}>{t('spLicenseTerms')}</Button>
              {/if}
              <Button size="sm" variant="ghost" data-license-source onclick={() => openExternal(hubSource())}>AivisHub ↗</Button>
            </div>
          </div>
        {/if}
        <div>
          {#if origin === 'file'}
            <Button size="sm" disabled={!!busy} onclick={() => pick(true)}>{t('spFile')}</Button>
          {:else if origin === 'hub' && !hub}
            <Button size="sm" data-install-check disabled={!!busy || !source.trim()} onclick={() => run('hub',source.trim())}>{t('check')}</Button>
          {:else}
            <Button size="sm" data-install-confirm disabled={!!busy || (!hub && (!/^https:\/\//i.test(source) || source.toLowerCase().startsWith('https://hub.aivis-project.com/')))}
              onclick={() => ask('add', hub?.uuid ?? source, hub?.name ?? source, hub?.fingerprint)}>{t('install')}</Button>
          {/if}
        </div>
      </section>
    {/if}
    {#if !models && !busy}<p class="notice">{t('spNoCatalog')}</p>
    {:else if models?.length === 0}<p class="text-meta">{t('spEmpty')}</p>{/if}
    {#each models ?? [] as model (model.uuid)}
      {const linked = $derived(used(model.uuid))}
      {const previewVoice = $derived(modelVoice(models, model))}
      <section data-model={model.uuid}>
        <div class="row">
          <AudioLines class="text-muted-foreground mt-1 self-start" size={17}/>
          <div class="grid min-w-0 flex-[1_1_230px] gap-1 wrap-anywhere">
            <h2>{model.name}</h2>
            {#if linked.length}<p class="text-meta">{t('spUsed')} · {linked.join(', ')}</p>{/if}
            <p class="text-[13px]"><span class="bg-success mr-1 inline-block size-2 rounded-full"></span>
              {t('spInstalled')} · {model.loaded ? t('spMemory'):t('spDisk')}</p>
          </div>
          <Button size="sm" variant="outline" aria-expanded={sample?.uuid === model.uuid} disabled={!!busy}
            onclick={() => sample = sample?.uuid === model.uuid ? undefined : model}>{t('spListen')}</Button>
        </div>
        {#if sample?.uuid === model.uuid}
          {#if previewVoice}
            <Sample profile={{...defaults,model:previewVoice.model.uuid,style_id:previewVoice.style.id}}/>
          {:else}<p class="notice error" data-voice-warning>{t('spVoiceUnavailable')}</p>{/if}
        {/if}
        <details class="border-border border-t pt-2"><summary>{t('details')}</summary>
          <div class="grid gap-3 pt-2 wrap-anywhere">
            <dl class="fields">
              {@render detail(t('spVersion'),model.version)}
              {@render detail(t('spArchitecture'),model.architecture)}
              {@render detail(t('license'),model.license ? customLicense(model.license) ? t('spLicenseCustom') : model.license : null)}
              {@render detail('UUID',model.uuid)}
              {#if model.update_available}{@render detail(t('spAvailable'),model.latest_version)}{/if}
            </dl>
            {#if model.license || model.source_url}
              <div class="row">
                {#if customLicense(model.license)}
                  <Button size="sm" variant="outline" data-model-license
                    onclick={() => modelLicense(model, t('spLicenseCustom'))}>{t('spLicenseTerms')}</Button>
                {/if}
                {#if model.source_url}
                  <Button size="sm" variant="ghost" data-model-source onclick={() => openExternal(model.source_url!)}>AivisHub ↗</Button>
                {/if}
              </div>
            {/if}
            {#each model.speakers as speaker (speaker.uuid)}
              <dl class="fields">
                {@render detail(t('spSpeaker'),speaker.name)}
                {@render detail(t('spStyles'),speaker.styles.map(v=>v.name).join(', '))}
                {@render detail(t('spLanguages'),speaker.languages?.join(', '))}
              </dl>
            {/each}
            <div class="row">
              <Button size="sm" variant="outline" disabled={!!busy} onclick={() => run(model.loaded?'unload':'load',model.uuid)}>{model.loaded?t('spUnload'):t('spLoad')}</Button>
              <Button size="sm" variant="outline" disabled={!!busy} onclick={() => run('check',model.uuid)}>{t('spCheck')}</Button>
              {#if model.update_available}<Button size="sm" disabled={!!busy} onclick={() => ask('update', model.uuid, model.name)}>{t('update')}</Button>{/if}
              <Button size="sm" variant="ghost" class="text-destructive" data-delete disabled={!!busy} onclick={() => ask('delete', model.uuid, model.name)}><Trash2 size={14}/>{t('remove')}</Button>
            </div>
          </div>
        </details>
      </section>
    {/each}
  {:else}
    <section>
      <div class="row"><Database size={16}/><h2 class="mr-auto">{t('spCacheTitle')}</h2>
        <Button size="sm" variant="ghost" disabled={bulkBusy || !!busy} onclick={refresh}>{t('spRefreshStats')}</Button>
      </div>
      {#if cache}
        <strong>{t('spUsage',{used:size(cache.bytes), limit:size(cache.limit)})}</strong>
        {#if cache.bytes > cache.limit}<span class="text-destructive">{t('spExceeded')}</span>{/if}
        <div class="bg-background border-border flex h-3 overflow-hidden rounded-full border">
          <div class="bg-primary" style:width={100*cache.source_bytes/Math.max(1,cache.limit,cache.bytes)+'%'}></div>
          <div class="bg-muted-foreground" style:width={100*(cache.bytes-cache.source_bytes)/Math.max(1,cache.limit,cache.bytes)+'%'}></div>
        </div>
        <div class="row justify-between text-meta">
          <span><span class="text-primary">●</span> {t('spRaw')} · {count(cache.sources)} · {size(cache.source_bytes)}</span>
          <span>● {t('spDone')} · {count(cache.entries-cache.sources)} · {size(cache.bytes-cache.source_bytes)}</span>
        </div>
      {/if}
      <div class="fields"><label>{t('spBudget')}<input type="number" min={AUDIO_RANGES.cache_mib[0]} max={AUDIO_RANGES.cache_mib[1]} aria-invalid={!numberIn(audio.cache_mib,...AUDIO_RANGES.cache_mib,true)} bind:value={audio.cache_mib} data-field="cache_mib"/></label></div>
      <div class="row">
        <Button size="sm" variant="outline" disabled={bulkBusy || !!busy || audio.cache_mib !== saved.cache_mib} data-prune onclick={() => run('prune')}>{t('spPrune')}</Button>
        <Button size="sm" variant="outline" disabled={bulkBusy || !!busy} data-clear onclick={() => ask('clear', '', t('spClearTitle'))}><Trash2 size={14}/>{t('spClear')}</Button>
        <Button size="sm" variant="ghost" onclick={() => call('openCache',{}).catch(e=>error=message(e))}>{t('spOpen')}</Button>
      </div>
      {#if saved.cache_mib !== audio.cache_mib}<p class="text-meta">{t('spSaveLimit')}</p>{/if}
    </section>
    {#key JSON.stringify(saved)}
      <BulkAudio bind:working={bulkBusy} disabled={!!busy} dirty={JSON.stringify(audio) !== JSON.stringify(saved)}
        {cache} {refresh}/>
    {/key}
  {/if}
</div>
{#if license}
  <AlertDialog open={true} onOpenChange={(next) => { if (!next) license = undefined; }}>
    <AlertDialogContent class="max-w-2xl">
      <AlertDialogHeader class="min-w-0">
        <AlertDialogTitle class="wrap-anywhere">{license.title}</AlertDialogTitle>
        <AlertDialogDescription>{t('license')} · {license.type}</AlertDialogDescription>
      </AlertDialogHeader>
      {#if license.text}
        <pre class="bg-background border-border max-h-[50dvh] overflow-auto rounded-lg border p-3 text-[12.5px] whitespace-pre-wrap select-text" tabindex="0" data-license-text>{license.text}</pre>
      {/if}
      <div class="row">
        {#if license.text}
          <Button size="sm" variant="outline" data-license-copy onclick={copyLicense}>{t('spLicenseCopy')}</Button>
          <Button size="sm" variant="outline" data-license-save onclick={saveLicense}>{t('spSaveLicense')}</Button>
        {/if}
        {#if license.url}
          <Button size="sm" variant="outline" data-license-url onclick={() => license?.url && openExternal(license.url, true)}>{t('spLicenseOpen')} ↗</Button>
        {/if}
        <Button size="sm" variant="ghost" data-license-source onclick={() => openExternal(license!.source, true)}>AivisHub ↗</Button>
      </div>
      {#if licenseNote}<p class="text-meta wrap-anywhere" role="status" data-license-note>{licenseNote}</p>{/if}
      <AlertDialogFooter class="shrink-0">
        <Button size="sm" onclick={() => license = undefined}>{t('close')}</Button>
      </AlertDialogFooter>
    </AlertDialogContent>
  </AlertDialog>
{/if}
{#if confirm}
  {const affected = $derived(consequences(confirm.value))}
  <Confirm title={confirm.action === 'clear' ? confirm.title : t(confirm.action === 'delete' ? 'spDeleteTitle' : confirm.action === 'update' ? 'spUpdateTitle' : 'spAddTitle')} label={t(confirm.action === 'clear' ? 'clear' : confirm.action === 'add' ? 'install':confirm.action)}
    description={confirm.action === 'clear' ? t('spAll') : [confirm.title,
      confirm.action === 'add' ? t('spReplace') : t('spRisk'),
      affected.length ? [t('spUsed'),...affected].join('\n') : ''].filter(Boolean).join('\n\n')}
    onAnswer={yes => {
      const pending = confirm;
      confirm = undefined;
      if (yes && pending && pending.server === savedKey) void run(pending.action,pending.value,pending.expected);
    }}/>
{/if}

<style>
  .speech :global(button[aria-pressed="true"]) {
    color:var(--primary); background:var(--selected); box-shadow:inset 0 0 0 1px currentColor;
  }
  .speech :global(button[aria-pressed]:hover) { text-decoration:underline; text-underline-offset:3px }
  .speech :global(button[aria-pressed]:active) { transform:translateY(1px) }
  .speech :global(button:focus-visible) { outline:2px solid var(--primary); outline-offset:2px }
  .speech :global(section) { display:grid; gap:12px; min-width:0; padding:15px 16px; border:1px solid var(--border); background:var(--card); border-radius:14px }
  .speech.storage :global(section) { gap:9px; padding-block:12px }
  .speech :global(h2) { font-weight:600; font-size:15px }
  .speech :global(.row) { display:flex; flex-wrap:wrap; gap:8px; align-items:center; min-width:0 }
  .speech :global(.fields) { display:grid; gap:12px; grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr)) }
  .speech :global(.fields.connection) {grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr))}
  .fields.external {grid-template-columns:minmax(0,12rem) minmax(0,1fr) minmax(0,8rem)}
  .fields.external > .fields {display:contents}
  @media(max-width:650px){.fields.external{grid-template-columns:minmax(0,1fr)}}
  .speech :global(.row > input.flex-1), .speech :global(.row > select.flex-1) {flex-basis:160px}
  .speech :global(form.row > input[data-profile-name]) {flex-basis:0}
  .speech :global(input::placeholder) { color:var(--muted-foreground) }
  .speech :global(.fields label) { display:grid; gap:5px; min-width:0 }
  .speech :global(label:not(.number-control) > input),
  .speech :global(label:not(.number-control) > select),
  .speech :global(.row > input),
  .speech :global(.row > select),
  .speech :global(.sample-heading > select) { min-width:0; max-width:100%; height:35px; border:1px solid var(--input); border-radius:8px; padding:0 9px; background:var(--background); text-overflow:ellipsis }
  .speech :global(input[aria-invalid="true"]) { border-color: var(--destructive) }
  .speech :global(summary) { cursor:pointer; font-weight:500; color:var(--muted-foreground) }
  .speech :global(section > *) { min-width:0 }
</style>
