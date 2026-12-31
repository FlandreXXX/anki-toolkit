<script lang="ts">
  import { locale, t, unit } from '$lib/i18n';
  import { onMount, tick } from 'svelte';
  import {
    BookOpen,
    CircleHelp,
    ExternalLink,
    FolderOpen,
    Loader2,
    Palette, AudioLines,
    RotateCcw,
    Search,
    Waves, Wrench,
  } from '@lucide/svelte';
  import AnalysisPanel, { type AnalysisForm } from './Analysis.svelte';
  import { AnalysisQuery } from './analysis-query.svelte';
  import Speech from './Speech.svelte';
  import Appearance from './Appearance.svelte';
  import Confirm from './Confirm.svelte';
  import Dictionaries from './Dictionaries.svelte';
  import Editor from './Editor.svelte';
  import { closeDescription, review } from './review.svelte';
  import Tools from './Tools.svelte';
  import Words from './Words.svelte';
  import {
    BridgeError, call, connect, message, start,
    type Config, type Entry, type EntryView, type Initial, type Phase, type Profile,
    type Progress, type Sources, type Update,
  } from './bridge';
  import { Button } from '$lib/components/ui/button/index.js';
  import { cn, validHex } from '$lib/utils';

  type Page = 'appearance' | 'speech' | 'dictionaries' | 'words' | 'analysis' | 'tools' | 'about';
  type SourceAction = 'install' | 'verify' | 'rebuild' | 'update' | 'removeSource';

  const pages = [
    { id: 'appearance', title: t('appearance'), icon: Palette },
    { id: 'speech', title: t('speech'), icon: AudioLines },
    { id: 'dictionaries', title: t('dictionaries'), icon: BookOpen },
    { id: 'words', title: t('words'), icon: Waves },
    { id: 'analysis', title: t('analysis'), icon: Search },
    { id: 'tools', title: t('tools'), icon: Wrench },
  ] as const;
  const stages: Record<Phase, string> = {
    scan: t('scanNotes'), fill: t('fillNotes'),
    download: t('download'), validate: t('validate'), import: t('index'),
    verify: t('verify'), rebuild: t('reindex'),
  };

  let current = $state<Page>('appearance');
  let initial = $state<Initial | null>(null);
  let config = $state<Config | null>(null);
  let saved = $state('');
  let error = $state('');
  let notice = $state('');
  let saving = $state(false);
  let confirmation = $state<'close' | 'discard-settings' | 'reset' | null>(null);
  type ImportPrompt = { id: number; source: string; origin: boolean };
  let importPrompt = $state<ImportPrompt | null>(null);
  let content = $state<HTMLElement>();
  let sourceData = $state<Sources | null>(null);
  let updates = $state<Record<string, Update>>({});
  let checking = $state<{ source: string; generation: number } | null>(null);
  let operation = $state<{ id: number; label: string; cancellable: boolean } | null>(null);
  let progress = $state<Progress | null>(null);
  let query = $state('');
  let page = $state(0);
  let previewChoice = $state('mayuge');
  let previewQuery = $state('');
  let analysisForm = $state<AnalysisForm>({ mode: 'auto', term: '', readings: '', raw: '' });
  let editor = $state<{ initial?: EntryView; previous: Entry | null; returnTo: Page } | null>(null);
  let editorDirty = $state(false);
  let editorSaving = $state(false);
  let dictionaryRevision = $state(0);
  let frequencyRevision = $state(0);
  let savedFrequency = '';
  let sourceRequest = $state(0);
  let checkRequest = 0;
  let closing = $state(false);
  const analysis = new AnalysisQuery(() => dictionaryRevision);
  const previewAnalysis = new AnalysisQuery(() => dictionaryRevision);

  const contourStyle = $derived(config && {
    highColor: config.display.high_tone_color,
    lowColor: config.display.low_tone_color,
    width: config.display.outline_width,
    radius: config.display.corner_radius,
    padding: config.display.padding,
    fontScale: config.display.font_scale,
  });
  const dirty = $derived(config !== null && JSON.stringify(config) !== saved);
  function numberIn(value: unknown, low: number, high: number, integer = false) {
    return typeof value === 'number' && Number.isFinite(value)
      && (!integer || Number.isInteger(value)) && value >= low && value <= high;
  }
  function validProfile(profile: Profile) {
    if (!profile || typeof profile !== 'object') return false;
    const rates = [32000,44100,48000];
    const bitrates = [32,40,48,56,64,80,96,112,128,160,192,224,256,320];
    if (!numberIn(profile.speed,.5,2) || !numberIn(profile.tempo,0,2)
      || !numberIn(profile.pitch,-.15,.15) || !numberIn(profile.expression,0,2)
      || !numberIn(profile.volume,0,2) || !numberIn(profile.before,0,5)
      || !numberIn(profile.after,0,5) || !numberIn(profile.lufs,-70,-5)
      || !numberIn(profile.peak_dbtp,-9,0) || typeof profile.normalize !== 'boolean'
      || !rates.includes(profile.source_rate) || !rates.includes(profile.rate)
      || !Number.isInteger(profile.source_rate) || !Number.isInteger(profile.rate)
      || ![1,2].includes(profile.source_channels) || ![1,2].includes(profile.channels)
      || !Number.isInteger(profile.source_channels) || !Number.isInteger(profile.channels)
      || !bitrates.includes(profile.kbps) || !Number.isInteger(profile.kbps)
      || (profile.format !== 'mp3' && profile.format !== 'wav')
      || (profile.style_id !== null && !(Number.isInteger(profile.style_id) && profile.style_id >= 0))
      || (profile.model !== null && typeof profile.model !== 'string')) return false;
    const nyquist = Math.min(profile.source_rate,profile.rate)/2;
    if (!Array.isArray(profile.eq) || !profile.eq.every(band =>
      band && typeof band === 'object'
      && numberIn(band.hz,20,20000) && band.hz < nyquist
      && numberIn(band.db,-24,24) && numberIn(band.q,.1,30))) return false;
    if (profile.compressor !== null) {
      const c = profile.compressor;
      if (!c || typeof c !== 'object'
        || !numberIn(c.threshold,1/1024,1) || !numberIn(c.ratio,1,20)
        || !numberIn(c.attack_ms,.01,2000) || !numberIn(c.release_ms,.01,9000)
        || !numberIn(c.knee,1,8) || !numberIn(c.makeup,1,64)) return false;
    }
    return true;
  }
  function validAudio(audio: Config['audio']) {
    if (!audio || typeof audio !== 'object') return false;
    if (!numberIn(audio.port,1,65535,true) || !numberIn(audio.threads,0,1024,true)
      || !numberIn(audio.timeout,1,3600,true) || !numberIn(audio.cache_mib,1,1048576,true)
      || (audio.device !== 'cpu' && audio.device !== 'gpu')
      || typeof audio.enabled !== 'boolean') return false;
    if (audio.endpoint !== null) {
      if (typeof audio.endpoint !== 'string'
        || !/^https?:\/\/[a-z0-9.\[\]:-]+$/i.test(audio.endpoint)
        || audio.endpoint.endsWith(':')) return false;
      const host = audio.endpoint.replace(/^https?:\/\//i,'')
        .replace(/:\d+$/,'').replace(/^\[|\]$/g,'').toLowerCase();
      const loopback = host === 'localhost' || host === '::1' || host.startsWith('127.');
      if (/^http:\/\//i.test(audio.endpoint) && !loopback) return false;
    }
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
  const valid = $derived(config !== null
    && Object.values(config.display).every((value) =>
      typeof value === 'string' ? validHex(value) : Number.isFinite(value))
    && validAudio(config.audio));
  const immediate = $derived(current === 'words' || current === 'dictionaries' || Boolean(editor));

  $effect(() => {
    if (initial) document.documentElement.dataset.theme = initial.dark ? 'dark' : 'light';
  });

  onMount(() => {
    async function initialize() {
      try {
        await connect();
        const value = await call('initialize', {});
        initial = value;
        config = structuredClone(value.config);
        saved = JSON.stringify(value.config);
        savedFrequency = JSON.stringify(value.config.frequency);
        await tick();
      } catch (reason) {
        error = message(reason);
      }
    }
    void initialize();
    function onTheme(event: Event) {
      if (initial) initial.dark = (event as CustomEvent<boolean>).detail;
    }
    window.addEventListener('anki-toolkit:theme', onTheme);
    function onProgress(event: Event) {
      const item = (event as CustomEvent<Progress>).detail;
      if (item.id === operation?.id) progress = item;
    }
    function onImportPrompt(event: Event) {
      const prompt = (event as CustomEvent<ImportPrompt>).detail;
      if (prompt.id === operation?.id && !closing) importPrompt = prompt;
    }
    function onKeydown(event: KeyboardEvent) {
      if (event.key === 'Escape' && (event.isComposing || event.keyCode === 229)) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    }
    window.addEventListener('keydown', onKeydown, true);
    window.addEventListener('anki-toolkit:closeRequested', requestClose);
    window.addEventListener('anki-toolkit:progress', onProgress);
    window.addEventListener('anki-toolkit:confirmImport', onImportPrompt);
    return () => {
      window.removeEventListener('anki-toolkit:theme', onTheme);
      analysis.clear();
      previewAnalysis.clear();
      window.removeEventListener('keydown', onKeydown, true);
      window.removeEventListener('anki-toolkit:closeRequested', requestClose);
      window.removeEventListener('anki-toolkit:progress', onProgress);
      window.removeEventListener('anki-toolkit:confirmImport', onImportPrompt);
    };
  });

  function navigate(next: Page, focus = true) {
    current = next;
    error = notice = '';
    if (next === 'dictionaries') void reloadSources(true);
    if (focus) void tick().then(() => { if (content) { content.scrollTop = 0; content.focus(); } });
  }

  async function reloadSources(automatic = false, keepError = false) {
    const request = ++sourceRequest;
    const check = checkRequest;
    try {
      const data = await call('sources', {});
      if (request !== sourceRequest) return;
      sourceData = data;
      const canCheck = () => request === sourceRequest && check === checkRequest
        && current === 'dictionaries' && !operation && checking === null;
      if (automatic && canCheck() && JSON.parse(saved).dictionaries.check_for_updates
        && data.sources.some((item) => item.revision && item.channel !== 'local')
        && await call('claimCheck', {}) && canCheck()) void checkUpdates();
    } catch (reason) {
      if (request === sourceRequest && check === checkRequest && current === 'dictionaries' && !keepError) error = message(reason);
    }
  }

  async function save() {
    if (!config || saving) return;
    saving = true;
    error = notice = '';
    try {
      const requested = $state.snapshot(config);
      const stored = await call('saveConfig', { config: requested });
      const storedFrequency = JSON.stringify(stored.frequency);
      if (storedFrequency !== savedFrequency) {
        savedFrequency = storedFrequency;
        frequencyRevision++;
      }
      saved = JSON.stringify(stored);
      if (JSON.stringify(config) === JSON.stringify(requested)) config = stored;
      notice = t('saved');
    } catch (reason) {
      error = message(reason);
    } finally {
      saving = false;
    }
  }

  function reset() {
    if (!initial || !config) return;
    if (current === 'speech') {
      config.audio = $state.snapshot(initial.defaults.audio);
      return;
    }
    config = {
      ...$state.snapshot(initial.defaults),
      appearance: config.appearance,
      audio: config.audio,
      frequency: config.frequency,
      dictionaries: { ...initial.defaults.dictionaries, data_dir: config.dictionaries.data_dir },
    };
    error = notice = '';
  }

  function requestClose() {
    if (saving || editorSaving || closing) return;
    if (document.querySelector('[role="alertdialog"]')) return;
    if (dirty || editorDirty || operation || Object.keys(review.drafts).length) confirmation = 'close';
    else void call('close', {});
  }

  function leaveEditor() {
    editorDirty = false;
    completeEditor(false);
  }

  function handleConfirmation(confirmed: boolean) {
    const action = confirmation;
    confirmation = null;
    if (!confirmed) return;
    if (action === 'close') {
      if (operation) {
        closing = true;
        if (operation.cancellable) void cancelOperation(operation.id);
      } else void call('close', {});
    }
    if (action === 'discard-settings') {
      config = JSON.parse(saved) as Config;
      error = '';
      notice = t('discarded');
    }
    if (action === 'reset') {
      reset();
      notice = t('resetDone');
    }
  }

  async function checkUpdates(id?: string) {
    if (checking !== null || operation) return;
    const request = ++checkRequest;
    const sources = sourceRequest;
    const isCurrent = () => request === checkRequest && sources === sourceRequest;
    checking = { source: id ?? '*', generation: sources };
    try {
      const items = await call('check', id ? { id } : {});
      if (isCurrent()) for (const item of items) updates[item.source_id] = item;
    } catch (reason) {
      if (isCurrent() && current === 'dictionaries'
          && !(reason instanceof BridgeError && reason.diagnostic.kind === 'cancelled')) error = message(reason);
    } finally {
      if (request === checkRequest) checking = null;
    }
  }

  async function cancelOperation(id: number) {
    try {
      await call('cancel', { id });
      if (importPrompt?.id === id) importPrompt = null;
    } catch (reason) {
      closing = false;
      error = message(reason);
    }
  }

  function finishOperation(id: number) {
    if (operation?.id !== id) return;
    if (importPrompt?.id === id) importPrompt = null;
    operation = progress = null;
    if (closing) void call('close', {});
  }

  function dictionaryChanged() {
    dictionaryRevision++;
    sourceRequest++;
  }

  async function runOperation<T>(
    label: string, task: { id: number; result: Promise<T> }, cancellable: boolean,
    success: (value: T) => string | null = () => t('applied'),
  ) {
    sourceRequest++;
    operation = { id: task.id, label, cancellable };
    progress = null;
    error = notice = '';
    try {
      const result = success(await task.result);
      if (operation) operation.cancellable = false;
      if (result !== null) {
        notice = result;
        dictionaryChanged();
      }
      if (!closing) await reloadSources();
    } catch (reason) {
      if (reason instanceof BridgeError && reason.diagnostic.kind === 'cancelled') notice = t('cancelled');
      else error = message(reason);
      finishOperation(task.id);
      if (!closing) await reloadSources(true, true);
    } finally {
      finishOperation(task.id);
    }
  }

  async function runMutation<T>(
    label: string, task: { id: number; result: Promise<T> }, cancellable: boolean,
    success: (value: T) => string | null = () => t('applied'),
  ) {
    // Любая мутация хоста сбрасывает его план до выполнения, даже при ошибке.
    frequencyRevision++;
    await runOperation(label, task, cancellable, success);
  }

  function sourceAction(action: SourceAction, id: string, replace = false, expected: string | null = null) {
    if (operation) return;
    if (action === 'update') {
      void runMutation(t('updating'), start('update', { id, replace }), true, (value) => {
        if (value.result) {
          delete updates[id];
          return t('updated');
        }
        updates[id] = value.check;
        if (value.check.error) throw new BridgeError(value.check.error);
        notice = t('noUpdate');
        return null;
      });
      return;
    }
    const labels = {
      install: [t('installing'), t('installedNotice')],
      verify: [t('verify'), t('verified')],
      rebuild: [t('rebuilding'), t('rebuilt')],
      removeSource: [t('removing'), t('removed')],
    } as const;
    void runMutation(labels[action][0], start(action, action === 'install' && replace ? { id, replace, expected } : { id }), action !== 'removeSource', () => {
      if (action === 'removeSource' || action === 'install') delete updates[id];
      return labels[action][1];
    });
  }

  async function removeEntry(entry: Entry) {
    if (operation) throw new BridgeError({ kind: 'busy', message: t('waitChange') });
    sourceRequest++;
    const task = start('removeEntry', { entry });
    operation = { id: task.id, label: t('deletingEntry'), cancellable: false };
    try {
      await task.result;
      dictionaryChanged();
      if (current === 'dictionaries' && !closing) await reloadSources();
    } finally {
      finishOperation(task.id);
      frequencyRevision++;
    }
  }

  function openEditor(item?: EntryView, existing = Boolean(item)) {
    error = notice = '';
    editorDirty = false;
    editor = { initial: item, previous: existing ? item?.entry ?? null : null, returnTo: current };
    void tick().then(() => { if (content) content.scrollTop = 0; });
  }

  function completeEditor(written: boolean) {
    const returnTo = editor?.returnTo ?? 'words';
    editor = null;
    editorDirty = false;
    if (written) dictionaryChanged();
    navigate(returnTo);
    if (written) notice = t('entrySaved');
  }
</script>

<svelte:window onkeydown={(event) => {
  if (event.key === 'Escape' && !document.querySelector('[role="alertdialog"]') && !event.defaultPrevented) {
    event.preventDefault();
    requestClose();
  }
}} />

{#if initial && config && contourStyle}
  <div class="shell" data-ready="true">
    <header class="border-border bg-background flex h-14 flex-none items-center justify-between gap-4 border-b px-4">
      <div class="flex min-w-0 items-center gap-2.5">
        <span class="bg-selected text-primary grid size-8 place-items-center rounded-lg">
          <Waves size={18} strokeWidth={2} />
        </span>
        <strong class="truncate text-[15px] font-semibold tracking-[-0.01em]">Anki Toolkit</strong>
      </div>
    </header>

    <div class="workspace">
      <nav class="bg-sidebar border-sidebar-border flex flex-col gap-1 border-r px-2.5 py-3" aria-label={t('sections')}>
        {#each pages as item (item.id)}
          <button
            class={cn(
              'flex min-h-9 items-center gap-2.5 rounded-lg px-2.5 text-left text-[13.5px] whitespace-nowrap transition-colors',
              current === item.id
                ? 'bg-sidebar-accent text-sidebar-accent-foreground font-semibold'
                : 'text-sidebar-foreground hover:bg-accent hover:text-foreground',
            )}
            data-section={item.id}
            aria-current={current === item.id ? 'page' : undefined}
            aria-label={item.title}
            title={item.title}
            disabled={Boolean(editor) && current !== item.id}
            onclick={() => navigate(item.id)}
          >
            <item.icon size={17} strokeWidth={1.8} class="flex-none" /><span class="nav-label">{item.title}</span>
          </button>
        {/each}
        <button
          class={cn(
            'mt-auto flex min-h-9 items-center gap-2.5 rounded-lg px-2.5 text-left text-[13.5px] whitespace-nowrap transition-colors',
            current === 'about'
              ? 'bg-sidebar-accent text-sidebar-accent-foreground font-semibold'
              : 'text-sidebar-foreground hover:bg-accent hover:text-foreground',
          )}
          data-section="about"
          aria-current={current === 'about' ? 'page' : undefined}
          aria-label={t('about')}
          title={t('about')}
          disabled={Boolean(editor)}
          onclick={() => navigate('about')}
        >
          <CircleHelp size={17} strokeWidth={1.8} class="flex-none" /><span class="nav-label">{t('about')}</span>
        </button>
      </nav>

      <main bind:this={content} tabindex="-1">
        <div class="content">
          {#if error}<p class="notice error mb-3.5" role="alert">{error}</p>{/if}
          {#if notice}<p class="notice mb-3.5" role="status">{notice}</p>{/if}
          {#if operation}
            <div class="notice operation mb-3.5 flex items-center justify-between gap-3" role="status">
              <div class="min-w-0">
                <strong class="flex items-center gap-2 text-[13.5px]">
                  <Loader2 size={14} class="animate-spin" aria-hidden="true" />
                  {progress ? stages[progress.phase] ?? t('unknownPhase') : operation.label}
                </strong>
                {#if progress?.total !== null && progress?.total !== undefined && progress.total > 0}
                  <small>{progress.completed.toLocaleString(locale)} / {progress.total.toLocaleString(locale)} {unit(progress.unit, progress.total)}</small>
                  <progress value={progress.completed} max={progress.total} aria-label={t('progress')}></progress>
                {:else}<progress aria-label={t('progress')}></progress>{/if}
              </div>
              {#if operation.cancellable}
                <Button variant="outline" size="sm" disabled={closing}
                  onclick={() => operation && void cancelOperation(operation.id)}>
                  {t('stop')}
                </Button>
              {/if}
            </div>
          {/if}
          {#if editor}
            <Editor
              {contourStyle}
              initial={editor.initial}
              previous={editor.previous}
              returnTo={editor.returnTo}
              onDirty={(value) => editorDirty = value}
              onSaving={(value) => { editorSaving = value; if (!value) frequencyRevision++; }}
              onDone={(written) => written ? completeEditor(true) : leaveEditor()}
            />
          {:else if current === 'appearance'}
            <Appearance {contourStyle} bind:config {dictionaryRevision} analysis={previewAnalysis}
              bind:choice={previewChoice} bind:custom={previewQuery} />
          {:else if current === 'speech'}
            <Speech bind:audio={config.audio} defaults={initial.profile} saved={JSON.parse(saved).audio} />
          {:else if current === 'dictionaries'}
            <Dictionaries bind:config data={sourceData} {updates} busy={Boolean(operation)}
              checking={checking?.generation === sourceRequest ? checking.source : null}
              checkBusy={checking !== null}
              onAction={sourceAction} onCheck={(id) => void checkUpdates(id)}
              onOrder={(order) => {
                if (!operation) void runMutation(t('changingPriority'), start('priority', { order }), false);
              }}
              onImport={(id) => {
                if (!operation) void runMutation(t('importing'), start('import', id ? { id } : {}),
                  true, (value) => {
                    if (value) { updates = {}; return t('imported'); }
                    notice = t('importCancelled');
                    return null;
                  });
              }}
              onWords={() => navigate('words')} />
            {#if !sourceData && error}
              <Button variant="outline" onclick={() => { error = ''; void reloadSources(true); }}>{t('retry')}</Button>
            {/if}
          {:else if current === 'words'}
            <Words {contourStyle} enabled={config.pitch_accent.enabled} bind:query bind:page
              {dictionaryRevision} busy={Boolean(operation)} onEdit={openEditor} onRemove={removeEntry} />
          {:else if current === 'tools'}
            <Tools bind:config {dictionaryRevision} {frequencyRevision} {dirty} {runOperation} busy={Boolean(operation)} onInstall={() => runMutation(t('morphInstall'), start('installMorphology', {}), true)} />
          {:else if current === 'analysis'}
            <AnalysisPanel bind:form={analysisForm} {contourStyle} {analysis} onEdit={openEditor} />
          {:else}
            <div class="grid max-w-[640px] gap-5">
              <header>
                <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">{t('about')}</h1>
                <p class="text-meta mt-1">{t('aboutIntro')}</p>
              </header>
              <div class="border-border bg-card rounded-xl border p-5">
                <div class="flex items-center gap-3">
                  <span class="bg-selected text-primary grid size-11 place-items-center rounded-xl">
                    <Waves size={22} strokeWidth={1.9} />
                  </span>
                  <div>
                    <h2 class="text-[17px] font-semibold">Anki Toolkit</h2>
                    <p class="text-meta">{t('version', { version: initial.version })}</p>
                  </div>
                </div>
                <p class="mt-4 text-[13.5px]">
                  {t('summary')}
                  {t('scope')}
                </p>
                <p class="text-meta mt-2">{t('licenseText')}</p>
                <div class="mt-4 flex flex-wrap gap-2">
                  <Button variant="outline" size="sm" onclick={() => {
                    window.open('https://github.com/FlandreXXX/anki-toolkit', '_blank', 'noreferrer');
                  }}>
                    GitHub <ExternalLink size={14} />
                  </Button>
                  <Button variant="outline" size="sm" onclick={async () => {
                    try { await call('openDirectory', {}); } catch (reason) { error = message(reason); }
                  }}>
                    <FolderOpen size={14} /> {t('openFolder')}
                  </Button>
                </div>
              </div>
              <dl class="border-border grid gap-2 rounded-xl border px-4 py-3 text-[13px]">
                <div class="flex flex-wrap justify-between gap-2">
                  <dt class="text-muted-foreground">{t('folder')}</dt>
                  <dd class="max-w-full wrap-anywhere min-w-0 font-mono text-[12px]">{initial.directory}</dd>
                </div>
              </dl>
            </div>
          {/if}
        </div>
      </main>
    </div>

    {#if !editor}
      <footer class="border-border bg-background action-bar flex min-h-[52px] flex-none items-center gap-2 border-t px-4 py-1.5">
        <span class="footer-note text-meta flex min-w-0 items-center gap-1.5 truncate" aria-live="polite">
          {#if dirty}<RotateCcw size={13} class="flex-none" aria-hidden="true" /> {t('dirty')}
          {:else if immediate}{t('immediate')}
          {:else}{t('clean')}{/if}
        </span>
        <div class="footer-actions ml-auto flex flex-wrap items-center justify-end gap-1.5">
          {#if dirty}
            <Button variant="ghost" size="sm" disabled={saving}
              onclick={() => confirmation = 'reset'}>{t('defaults')}</Button>
            <Button variant="outline" size="sm" disabled={saving}
              aria-label={t('discard')} onclick={() => confirmation = 'discard-settings'}>
              <span class="discard-long">{t('discard')}</span><span class="discard-short">{t('discardShort')}</span>
            </Button>
            <Button size="sm" disabled={!valid || saving} onclick={() => void save()}>
              {saving ? t('saving') : t('save')}
            </Button>
          {:else}
            <Button variant="outline" size="sm" disabled={saving}
              onclick={() => confirmation = 'reset'}>{t('defaults')}</Button>
          {/if}
          <Button variant="ghost" size="sm" disabled={saving || closing} onclick={requestClose}>{t('close')}</Button>
        </div>
      </footer>
    {/if}
  </div>
{:else}
  <div class="boot" role={error ? 'alert' : 'status'}>
    {#if !error}<Loader2 size={18} class="animate-spin" aria-hidden="true" />{/if}
    {error || t('loading')}
  </div>
{/if}

{#if confirmation === 'close'}
  <Confirm title={t('closeTitle')} label={t(operation ? 'close' : 'closeDiscard')} cancel={t('closeContinue')}
    description={operation
      ? operation.cancellable
        ? t('closePending')
        : t('closeBusy')
      : closeDescription(Object.keys(review.drafts).length > 0, editorDirty, dirty)} onAnswer={handleConfirmation} />
{:else if confirmation === 'discard-settings'}
  <Confirm title={t('discardTitle')} label={t('discard')}
    description={t('discardBody')}
    onAnswer={handleConfirmation} />
{:else if confirmation === 'reset'}
  <Confirm title={t('resetTitle')} label={t('defaults')}
    description={current === 'speech' ? t('speechReset') : t('resetBody')}
    onAnswer={handleConfirmation} />
{:else if importPrompt}
  {#key importPrompt}
    <Confirm title={importPrompt.origin ? 'Tatoeba' : t('replaceTitle')} label={t(importPrompt.origin ? 'confirmOrigin' : 'replace')}
      description={t(importPrompt.origin ? 'tatoebaBody' : 'replaceBody', { source: importPrompt.source })}
      onAnswer={async (confirmed) => {
        const prompt = importPrompt;
        if (!prompt) return;
        const { id } = prompt;
        try {
          await call('importDecision', { id, confirmed, origin: prompt.origin });
          if (importPrompt === prompt) importPrompt = null;
        } catch (reason) {
          if (importPrompt === prompt) error = message(reason);
        }
      }} />
  {/key}
{/if}

<style>
  .shell {
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto;
    grid-template-columns: minmax(0, 1fr);
    height: 100%;
    max-width: 100vw;
    overflow: hidden;
  }

  .workspace {
    display: grid;
    grid-template-columns: 214px minmax(0, 1fr);
    min-height: 0;
  }

  main {
    min-width: 0;
    min-height: 0;
    overflow: auto;
    scrollbar-gutter: stable;
  }

  main:focus {
    outline: none;
  }

  .content {
    max-width: 1000px;
    margin: 0 auto;
    padding: 14px 24px 16px;
  }

  .operation small {
    color: var(--muted-foreground);
  }

  .operation progress {
    display: block;
    width: min(250px, 42vw);
    height: 7px;
    margin-top: 6px;
    accent-color: var(--primary);
  }

  .boot {
    display: grid;
    grid-auto-flow: column;
    place-content: center;
    align-items: center;
    gap: 8px;
    min-height: 100%;
    padding: 24px;
    color: var(--muted-foreground);
    font-size: 13px;
  }

  @media (max-width: 780px) {
    .workspace {
      grid-template-columns: 56px minmax(0, 1fr);
    }

    .nav-label {
      display: none;
    }

    nav button {
      justify-content: center;
      padding-inline: 0;
    }

    .content {
      padding: 18px 16px 22px;
    }
  }

  .discard-short {
    display: none;
  }

  @media (max-width: 700px) {
    .discard-short {
      display: inline;
    }

    .discard-long {
      display: none;
    }

    .action-bar {
      display: grid;
      gap: 4px;
      padding-inline: 8px;
    }

    .footer-note {
      padding-inline: 4px;
    }

    .footer-actions :global(button) {
      padding-inline: 8px;
    }
  }

  @media (max-width: 560px) {
    .content {
      padding: 14px 12px 18px;
    }
  }

  @media (max-height: 440px) {
    nav { overflow-y: auto; padding-block: 4px; gap: 1px; }
    nav button { min-height: 30px; padding-block: 4px; }
  }

  @media (max-height: 580px) {
    main:has(:global(.appearance-page)) {
      scroll-padding-top: min(185px, 47vh);
    }

    main:has(:global(.editor-actions)) {
      scroll-padding-bottom: 60px;
    }
  }
</style>
