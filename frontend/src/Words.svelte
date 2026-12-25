<script lang="ts">
  import { plural, t } from '$lib/i18n';
  import { ArrowLeft, ArrowRight, Ellipsis, Pencil, Plus, Search, Trash2 } from '@lucide/svelte';
  import { call, message, type Entry, type EntryPage, type EntryView, type Tone } from './bridge';
  import Confirm from './Confirm.svelte';
  import type { ContourStyle } from '$lib/pitch/contour';
  import PitchContour from '$lib/components/PitchContour.svelte';
  import { Button } from '$lib/components/ui/button/index.js';
  import { Input } from '$lib/components/ui/input/index.js';
  import * as DropdownMenu from '$lib/components/ui/dropdown-menu/index.js';

  let { query = $bindable(), page = $bindable(), onEdit, onRemove, contourStyle, enabled, dictionaryRevision, busy }: {
    contourStyle: ContourStyle;
    enabled: boolean;
    query: string; page: number; dictionaryRevision: number; busy: boolean;
    onEdit: (entry?: EntryView) => void; onRemove: (entry: Entry) => Promise<void>;
  } = $props();

  let result = $state<EntryPage | null>(null);
  let loading = $state(true);
  let removing = $state(false);
  let searchError = $state('');
  let actionError = $state<{ message: string; label: string; retry: () => void } | null>(null);
  let toRemove = $state<Entry | null>(null);
  let composing = false;
  let reload = $state(0);
  let request = 0;
  let editRequest = 0;
  let first = true;

  $effect(() => () => { editRequest++; });

  $effect(() => {
    const value = query;
    const index = page;
    const refresh = first;
    const timer = scheduleSearch(value, index, refresh, reload, dictionaryRevision);
    return () => { clearTimeout(timer); request++; };
  });

  function scheduleSearch(value: string, index: number, refresh: boolean, reloadCount: number, revision: number) {
    const current = ++request;
    return setTimeout(async () => {
      if (current !== request || reloadCount !== reload || revision !== dictionaryRevision) return;
      searchError = '';
      loading = true;
      try {
        const response = await call('entries', { query: value, page: index, refresh });
        if (current !== request || revision !== dictionaryRevision) return;
        first = false;
        result = response;
        if (response.page !== index) page = response.page;
      } catch (reason) {
        if (current === request && revision === dictionaryRevision) searchError = message(reason);
      } finally {
        if (current === request && revision === dictionaryRevision) loading = false;
      }
    }, first ? 0 : 130);
  }

  async function remove(entry: Entry) {
    editRequest++;
    actionError = null;
    removing = true;
    try {
      await onRemove(entry);
    } catch (reason) {
      actionError = { message: message(reason), label: t('retryDelete'),
        retry: () => toRemove = entry };
    } finally {
      removing = false;
    }
  }

  async function edit(row: EntryView) {
    const current = ++editRequest;
    const revision = dictionaryRevision;
    actionError = null;
    try {
      const item = await call('entry', { entry: row.entry });
      if (current === editRequest && revision === dictionaryRevision) onEdit(item);
    } catch (reason) {
      if (current === editRequest && revision === dictionaryRevision) actionError = { message: message(reason),
        label: t('retryOpen'), retry: () => void edit(row) };
    }
  }

  function add() {
    editRequest++;
    onEdit();
  }

  const contour = (row: EntryView) => ({
    morae: row.morae,
    tones: (row.contours[0]?.tones ?? []) as readonly Tone[],
    following: row.contours[0]?.following_tone ?? null,
  });
</script>

<div class="grid gap-4">
  <header class="flex flex-wrap items-start justify-between gap-3">
    <div class="min-w-0">
      <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">{t('words')}</h1>
      <p class="text-meta mt-1">{t('wordsIntro')}</p>
    </div>
    <Button size="sm" onclick={add}><Plus size={15} /> {t('addWord')}</Button>
  </header>

  <label class="relative block">
    <Search size={16} class="text-muted-foreground pointer-events-none absolute top-1/2 left-3 -translate-y-1/2" aria-hidden="true" />
    <span class="sr-only">{t('search')}</span>
    <Input class="h-9 pl-9" aria-label={t('search')}
      placeholder={t('searchHint')}
      value={query}
      oncompositionstart={() => composing = true}
      oninput={(event) => {
        if (!composing) { query = event.currentTarget.value; page = 0; }
      }}
      oncompositionend={(event) => {
        composing = false;
        query = event.currentTarget.value;
        page = 0;
      }} />
  </label>

  {#if actionError}
    <div class="notice error flex flex-wrap items-center justify-between gap-2" role="alert">
      <span class="min-w-0 wrap-anywhere">{actionError.message}</span>
      <Button variant="outline" size="sm" disabled={busy || removing} onclick={actionError.retry}>{actionError.label}</Button>
    </div>
  {/if}
  {#if searchError}
    <div class="notice error flex flex-wrap items-center justify-between gap-2" role="alert">
      <span class="min-w-0 wrap-anywhere">{searchError}</span>
      <Button variant="outline" size="sm" onclick={() => { first = true; reload++; }}>{t('refresh')}</Button>
    </div>
  {/if}

  {#if loading && !result}
    <p class="text-meta" role="status">{t('loadingWords')}</p>
  {:else if result}
    <div class="flex flex-wrap items-baseline justify-between gap-2">
      <p class="text-meta tabular-nums" data-testid="word-count" data-total={result.total} aria-live="polite">
        {query.trim() ? t('matched', { matched: result.matched, total: result.total }) : t('total', { total: result.total })}
      </p>
    </div>

    {#if !result.total}
      <div class="border-border bg-card rounded-xl border px-4 py-10 text-center">
        <p class="text-[13.5px]">{t('empty')}</p>
        <p class="text-meta mt-1">{t('emptyHelp')}</p>
        <Button class="mt-3" size="sm" onclick={add}><Plus size={15} /> {t('addWord')}</Button>
      </div>
    {:else if !result.matched}
      <div class="border-border bg-card rounded-xl border px-4 py-10 text-center empty">
        <p class="text-[13.5px]">{t('noMatches')}</p>
        <Button class="mt-3" variant="outline" size="sm" onclick={() => { query = ''; page = 0; }}>{t('clearSearch')}</Button>
      </div>
    {:else}
      <div class="border-border rounded-xl border" aria-busy={loading}>
        <table class="w-full table-fixed border-collapse text-[13.5px]">
          <thead>
            <tr class="bg-card text-muted-foreground text-left text-[12px] uppercase tracking-wide">
              <th class="w-[30%] px-3 py-2 font-medium">{t('spelling')}</th>
              <th class="px-2 py-2 font-medium">{t('readingPitch')}</th>
              <th class="w-[23%] px-1 py-2 text-center font-medium wrap-anywhere">{t('frequency')}</th>
              <th class="w-[72px] px-2 py-2"><span class="sr-only">{t('actions')}</span></th>
            </tr>
          </thead>
          <tbody>
            {#each result.entries as row (JSON.stringify(row.entry))}
              <tr class="border-border hover:bg-accent/40 border-t align-middle">
                <td class="px-3 py-1 wrap-anywhere">
                  <div class="word-pair flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <strong class="text-[16px] font-semibold" lang="ja">{row.entry.term}</strong>
                    {#if row.entry.unit === 'expression'}<small class="text-meta">{t('exprUnit')}</small>{/if}
                    {#if row.entry.pos || row.entry.sublemma}<small class="text-meta">{[row.entry.pos, row.entry.sublemma].filter(Boolean).join(' · ')}</small>{/if}
                  </div>
                </td>
                <td class="px-2 py-1">
                  <div class="flex min-w-0 items-center gap-2">
                    {#if row.contours.length && row.morae.length}
                      <PitchContour
                        morae={row.morae}
                        tones={contour(row).tones}
                        following={contour(row).following}
                        size="compact"
                        style={contourStyle}
                        {enabled}
                        label={row.entry.reading}
                      />
                    {:else}
                      <span class="wrap-anywhere text-[14px]"><span lang="ja">{row.entry.reading}</span> <span class="text-meta">{t('noAccent')}</span></span>
                    {/if}
                    {#if row.entry.positions.length > 1}
                      <span class="bg-muted text-muted-foreground flex-none rounded-full px-1.5 py-0.5 text-[11px] tabular-nums">
                        {t(plural.select(row.entry.positions.length) === 'one' ? 'variantOne' : 'variants', { count: row.entry.positions.length })}
                      </span>
                    {/if}
                  </div>
                </td>
                <td class="text-center tabular-nums"><span class={row.entry.frequency == null ? "text-muted-foreground" : "bg-selected text-primary rounded-full px-2 py-1 font-medium"}>{row.entry.frequency ?? "—"}</span></td>
                <td class="px-2 py-2">
                  <div class="flex items-center justify-end">
                    <Button variant="ghost" size="icon-sm" aria-label={t('editEntry', { term: row.entry.term, reading: row.entry.reading })}
                      title={t('edit')} disabled={busy || removing} onclick={() => void edit(row)}>
                      <Pencil size={14} />
                    </Button>
                    <DropdownMenu.Root>
                      <DropdownMenu.Trigger>
                        {#snippet child({ props })}
                          <Button {...props} variant="ghost" size="icon-sm"
                            aria-label={t('entryActions', { term: row.entry.term, reading: row.entry.reading })} title={t('more')}>
                            <Ellipsis size={15} />
                          </Button>
                        {/snippet}
                      </DropdownMenu.Trigger>
                      <DropdownMenu.Content align="end">
                        <DropdownMenu.Item disabled={busy || removing}
                          onSelect={() => toRemove = row.entry}>
                          <Trash2 size={14} /> {t('removeEntry')}
                        </DropdownMenu.Item>
                      </DropdownMenu.Content>
                    </DropdownMenu.Root>
                  </div>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>

      {#if result.matched > result.page_size}
        <div class="flex items-center justify-center gap-3">
          <Button variant="outline" size="icon-sm" aria-label={t('prev')}
            disabled={!page || loading} onclick={() => page--}><ArrowLeft size={15} /></Button>
          <span class="text-meta tabular-nums">{t('page', { page: result.page + 1, pages: Math.ceil(result.matched / result.page_size) })}</span>
          <Button variant="outline" size="icon-sm" aria-label={t('next')}
            disabled={(page + 1) * result.page_size >= result.matched || loading}
            onclick={() => page++}><ArrowRight size={15} /></Button>
        </div>
      {/if}
    {/if}
  {/if}
</div>

{#if toRemove}
  <Confirm title={t('deleteTitle')} description={t('deleteBody', { term: toRemove.term, reading: toRemove.reading })}
    label={t('delete')} onAnswer={(confirmed) => { if (confirmed && toRemove) void remove(toRemove); toRemove = null; }} />
{/if}
