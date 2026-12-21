<script lang="ts">
  import { locale, t, unit } from '$lib/i18n';
  import {
    ArrowDown, ArrowUp, BookOpen, ChevronDown, Download, Ellipsis, FileUp, Library,
    RefreshCw, ShieldCheck, Trash2,
  } from '@lucide/svelte';
  import type { Config, Source, Sources, Update } from './bridge';
  import Confirm from './Confirm.svelte';
  import { Button } from '$lib/components/ui/button/index.js';
  import { Input } from '$lib/components/ui/input/index.js';
  import * as DropdownMenu from '$lib/components/ui/dropdown-menu/index.js';
  import { Switch } from '$lib/components/ui/switch/index.js';
  import { cn } from '$lib/utils';

  type Action = 'install' | 'verify' | 'rebuild' | 'update' | 'removeSource';

  let { config = $bindable(), data, updates, busy, checking, checkBusy, onAction, onCheck, onOrder, onImport, onWords }: {
    config: Config; data: Sources | null; updates: Record<string, Update>; busy: boolean;
    checking: string | null;
    checkBusy: boolean;
    onAction: (action: Action, id: string, replace?: boolean) => void;
    onCheck: (id: string) => void; onOrder: (order: string[]) => void;
    onImport: (id?: string) => void; onWords: () => void;
  } = $props();

  let confirm = $state<{ title: string; description: string; label: string; run: () => void } | null>(null);
  let importId = $state('');
  let advanced = $state(false);

  const capabilities: Record<string, string> = {
    pitch: t('pitch'), readings: t('readings'), meanings: t('meanings'), frequency: t('frequency'),
  };
  const states: Record<string, { label: string; tone: 'ok' | 'wait' | 'bad' }> = {
    installed: { label: t('installed'), tone: 'ok' },
    absent: { label: t('absent'), tone: 'wait' },
    archive_missing: { label: t('archiveMissing'), tone: 'bad' },
    index_missing: { label: t('indexMissing'), tone: 'bad' },
    index_mismatch: { label: t('indexMismatch'), tone: 'bad' },
    index_unavailable: { label: t('indexUnavailable'), tone: 'bad' },
  };
  const updateLabels: Record<Update['status'], string> = {
    available: t('available'), current: t('current'),
    unsupported: t('local'), unknown: t('checkFailed'),
  };

  const humanSize = (bytes: number) => {
    const units = [t('b'), t('kb'), t('mb'), t('gb')];
    let value = bytes;
    let index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
    return `${value.toLocaleString(locale, { minimumFractionDigits: index ? 1 : 0, maximumFractionDigits: index ? 1 : 0 })} ${units[index]}`;
  };

  function move(index: number, offset: number) {
    if (!data) return;
    const order = data.priority.slice();
    [order[index], order[index + offset]] = [order[index + offset], order[index]];
    onOrder(order);
  }

  function downloadCorpus(source: Source) {
    confirm = { title: source.title, description: [source.attribution, source.license, t(source.format === 'tatoeba' ? 'tatoebaTerms' : 'ninjalTerms'), source.revision ? t('replaceBody', {source: source.title}) : ''].filter(Boolean).join(' · '),
      label: t('downloadCorpus'), run: () => onAction('install', source.id, Boolean(source.revision)) };
  }

  function importCorpus(source: Source) {
    if (source.format !== 'tatoeba') return onImport(source.id);
    confirm = { title: source.title, description: t('tatoebaBody'), label: t('confirmOrigin'), run: () => onImport(source.id) };
  }

  function remove(source: Source) {
    confirm = {
      title: t('removeTitle'),
      description: t('removeBody', { title: source.title }),
      label: t('delete'),
      run: () => onAction('removeSource', source.id),
    };
  }

  function replace(source: Source) {
    confirm = {
      title: t('revisionTitle'),
      description: t('revisionBody', { title: source.title }),
      label: t('replace'),
      run: () => onAction('update', source.id, true),
    };
  }
</script>

<div class="grid gap-4">
  <header class="flex flex-wrap items-start justify-between gap-3">
    <div class="min-w-0">
      <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">{t('dictionaries')}</h1>
      <p class="text-meta mt-1">{t('dictionaryIntro')}</p>
    </div>
    <Button variant="outline" size="sm" disabled={busy} onclick={() => onImport()}>
      <FileUp size={15} /> {t('importFile')}
    </Button>
  </header>

  {#if data}
    {#if !data.sources.some((source) => source.archive)}
      <p class="border-border bg-card text-meta rounded-xl border px-4 py-8 text-center">
        {t('noSources')}
      </p>
    {/if}

    <ul class="clean-list sources grid gap-2.5">
      {#each data.sources as source (source.id)}
        {@const update = updates[source.id]}
        {@const local = source.format === 'user'}
        {@const corpus = source.format === 'ninjal' || source.format === 'tatoeba'}
        {@const state = states[source.state] ?? { label: t('needsCheck'), tone: 'wait' as const }}
        <li data-source={source.id} class="source-row border-border bg-card rounded-xl border px-3 py-2.5">
          <div class="source-heading flex flex-wrap items-start gap-2.5">
            <span class="bg-muted text-muted-foreground grid size-8 flex-none place-items-center rounded-lg">
              {#if source.capabilities.includes('pitch')}<BookOpen size={17} />{:else}<Library size={17} />{/if}
            </span>

            <div class="min-w-0 flex-1 wrap-anywhere">
              <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <h2 class="text-[14.5px] font-semibold">{source.title}</h2>
              </div>
              <p class="text-meta mt-0.5">{[...source.capabilities.map((item) => capabilities[item]), !source.revision && source.edition].filter(Boolean).join(' · ')}</p>
              <p class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12.5px]" data-state={source.state}>
                <span class="inline-flex items-center gap-1.5">
                  <span class={cn('size-1.5 rounded-full',
                    state.tone === 'ok' ? 'bg-success' : state.tone === 'bad' ? 'bg-destructive' : 'bg-input')}></span>
                  {state.label}
                </span>
                {#if source.revision && !local}
                  <span class="text-meta break-all font-mono">{source.revision}</span>
                {/if}
                {#if checking === source.id || checking === '*'}
                  <span class="text-muted-foreground">· {t('checkingUpdates')}</span>
                {:else if update}
                  <span class="text-muted-foreground">· {updateLabels[update.status]}{update.status === 'available' && update.external_revision ? ` (${update.external_revision})` : ''}</span>
                {/if}
              </p>
              {#if update?.error}<p class="text-destructive mt-1 text-[12.5px]">{update.error.message}</p>{/if}
            </div>

            <div class="source-actions flex flex-none flex-wrap items-center gap-1.5">
              {#if local}
                <Button variant="outline" size="sm" onclick={onWords}>{t('words')}</Button>
                {#if ['index_missing', 'index_mismatch', 'index_unavailable'].includes(source.state)}
                  <Button variant="outline" size="sm" disabled={busy} onclick={() => onAction('rebuild', source.id)}>
                    {t('repair')}
                  </Button>
                {/if}
              {:else if corpus && source.state === 'absent'}
                <Button size="sm" data-install={source.id} disabled={busy} onclick={() => downloadCorpus(source)}><Download size={14} />{t('install')}</Button>
                <Button size="icon-sm" variant="outline" data-corpus={source.id} disabled={busy} aria-label={t('chooseFile')} title={t('chooseFile')} onclick={() => importCorpus(source)}><FileUp size={14}/></Button>
              {:else if source.state === 'absent'}
                <Button size="sm" data-install={source.id} disabled={busy} onclick={() => onAction('install', source.id)}>
                  <Download size={14} /> {t('install')}
                </Button>
              {:else}
                {#if corpus && source.state === 'archive_missing'}
                  <Button size="sm" disabled={busy} onclick={() => importCorpus(source)}>{t('chooseFile')}</Button>
                {:else if update?.status === 'available'}
                  <Button size="sm" disabled={busy} onclick={() => onAction('update', source.id)}>
                    <RefreshCw size={14} /> {t('update')}
                  </Button>
                {:else if source.state !== 'installed' && source.state !== 'archive_missing'}
                  <Button variant="outline" size="sm" disabled={busy} onclick={() => onAction('rebuild', source.id)}>
                    {t('repair')}
                  </Button>
                {:else}
                  <Button variant="outline" size="sm" disabled={busy} onclick={() => onAction('verify', source.id)}>
                    <ShieldCheck size={14} /> {t('check')}
                  </Button>
                {/if}
                <DropdownMenu.Root>
                  <DropdownMenu.Trigger>
                    {#snippet child({ props })}
                      <Button {...props} variant="ghost" size="icon-sm"
                        aria-label={t('sourceActions', { title: source.title })} title={t('more')}>
                        <Ellipsis size={16} />
                      </Button>
                    {/snippet}
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Content align="end" class="w-56">
                    {#if corpus}
                      <DropdownMenu.Item disabled={busy} onSelect={() => downloadCorpus(source)}>{t('downloadCorpus')}</DropdownMenu.Item>
                      <DropdownMenu.Item disabled={busy} onSelect={() => importCorpus(source)}>{t('chooseFile')}</DropdownMenu.Item>
                    {:else}
                    <DropdownMenu.Item disabled={busy || checkBusy}
                      onSelect={() => onCheck(source.id)}>{t('checkUpdates')}</DropdownMenu.Item>
                    {/if}
                    <DropdownMenu.Item disabled={busy}
                      onSelect={() => onAction('verify', source.id)}>{t('checkIntegrity')}</DropdownMenu.Item>
                    <DropdownMenu.Item disabled={busy || source.state === 'archive_missing'}
                      onSelect={() => onAction('rebuild', source.id)}>{t('repairDictionary')}</DropdownMenu.Item>
                    {#if !corpus}<DropdownMenu.Item disabled={busy || source.channel === 'local'}
                      onSelect={() => replace(source)}>{t('sameRevision')}</DropdownMenu.Item>{/if}
                    <DropdownMenu.Separator />
                    <DropdownMenu.Item disabled={busy} class="text-destructive" onSelect={() => remove(source)}>
                      <Trash2 size={14} /> {t('remove')}
                    </DropdownMenu.Item>
                  </DropdownMenu.Content>
                </DropdownMenu.Root>
              {/if}
            </div>
          </div>

          {#if source.archive || source.attribution || source.origin || source.license}
            <details class="source-details border-border mt-1.5 open:border-t open:pt-1.5">
              <summary class="text-muted-foreground hover:text-foreground flex w-fit cursor-pointer items-center gap-1 text-[12.5px]">
                <ChevronDown size={13} aria-hidden="true" /> {t('details')}
              </summary>
              <div class="grid wrap-anywhere gap-1.5 pt-2 text-[12.5px]">
                {#if corpus}
                  <strong>{[source.edition,source.file].filter(Boolean).join(' · ')}</strong>
                  <p>{t(source.format === 'tatoeba' ? 'tatoebaTerms' : 'ninjalTerms')}</p>
                {/if}
                {#if source.attribution}<p class="text-muted-foreground">{source.attribution}</p>{/if}
                <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
                  <dt class="text-muted-foreground">{t('id')}</dt><dd class="font-mono break-all">{source.id}</dd>
                  {#if source.origin}<dt class="text-muted-foreground">{t('origin')}</dt><dd class="break-all">{source.origin}</dd>{/if}
                  {#if source.license}<dt class="text-muted-foreground">{t('license')}</dt><dd class="break-all">{source.license}</dd>{/if}
                  {#if source.issueMessage}<dt class="text-muted-foreground">{t('diagnostics')}</dt><dd class="break-all">{source.issueMessage}</dd>{/if}
                  {#if source.archive}
                    <dt class="text-muted-foreground">{t('archiveSize')}</dt>
                    <dd class="tabular-nums">{humanSize(source.archive.size)} · {new Intl.NumberFormat(locale).format(source.archive.size)} {unit('bytes', source.archive.size)}</dd>
                    <dt class="text-muted-foreground">SHA-256</dt><dd><code class="font-mono break-all">{source.archive.sha256}</code></dd>
                  {/if}
                </dl>
              </div>
            </details>
          {/if}
        </li>
      {/each}
    </ul>

    {#if data.priority.length}
      <details class="priority border-border bg-card rounded-xl border px-4 py-3">
        <summary class="text-muted-foreground hover:text-foreground flex w-fit cursor-pointer items-center gap-1.5 text-[13px] font-medium">
          <ChevronDown size={14} aria-hidden="true" /> {t('priority')}
        </summary>
        <p class="text-meta mt-1.5">{t('priorityHelp')}</p>
        <ol class="mt-2 grid gap-1">
          {#each data.priority as id, i (id)}
            {@const source = data.sources.find((item) => item.id === id)}
            <li class="border-border flex items-center justify-between gap-2 border-b py-1.5 last:border-0">
              <span class="flex min-w-0 items-baseline gap-2 text-[13px]">
                <span class="text-muted-foreground tabular-nums">{i + 1}.</span>
                <span class="truncate">{source?.title ?? id}</span>
              </span>
              <div class="flex flex-none items-center gap-1">
                <Button variant="ghost" size="icon-sm" aria-label={t('up', { title: source?.title ?? id })}
                  disabled={!i || busy} onclick={() => move(i, -1)}><ArrowUp size={14} /></Button>
                <Button variant="ghost" size="icon-sm" aria-label={t('down', { title: source?.title ?? id })}
                  disabled={i === data.priority.length - 1 || busy} onclick={() => move(i, 1)}><ArrowDown size={14} /></Button>
              </div>
            </li>
          {/each}
        </ol>
      </details>
    {/if}
  {:else}
    <p class="text-meta" role="status">{t('loadingSources')}</p>
  {/if}

  <div class="border-border bg-card flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3">
    <div class="min-w-0">
      <p class="text-[13.5px] font-medium">{t('autoCheck')}</p>
      <p class="text-meta mt-0.5">{t('autoHelp')}</p>
    </div>
    <Switch aria-label={t('autoCheck')} bind:checked={config.dictionaries.check_for_updates} />
  </div>

  <details class="advanced-import border-border rounded-xl border px-4 py-3" bind:open={advanced}>
    <summary class="text-muted-foreground hover:text-foreground flex w-fit cursor-pointer items-center gap-1.5 text-[13px]">
      <ChevronDown size={14} aria-hidden="true" /> {t('importId')}
    </summary>
    <form class="mt-3 flex flex-wrap items-end gap-2" onsubmit={(event) => {
      event.preventDefault();
      if (importId.trim()) onImport(importId.trim());
    }}>
      <label class="grid min-w-[200px] flex-1 gap-1.5">
        <span class="text-meta">{t('sourceId')}</span>
        <Input placeholder={t('idHint')} bind:value={importId} required />
      </label>
      <Button type="submit" variant="outline" disabled={busy}>{t('chooseFile')}</Button>
    </form>
  </details>
</div>

{#if confirm}
  <Confirm title={confirm.title} description={confirm.description} label={confirm.label}
    onAnswer={(confirmed) => { if (confirmed) confirm?.run(); confirm = null; }} />
{/if}

<style>
  @media (max-width: 560px) {
    .source-heading {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
    }

    .source-actions {
      grid-column: 2;
    }
  }

  details > summary::marker,
  details > summary::-webkit-details-marker {
    display: none;
    content: '';
  }
</style>
