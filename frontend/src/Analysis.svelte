<script module lang="ts">
  type Mode = 'auto' | 'single' | 'all' | 'raw';
  export type AnalysisForm = { mode: Mode; term: string; readings: string; raw: string };
</script>

<script lang="ts">
  import { t } from '$lib/i18n';
  import {
    ChevronDown, CircleAlert, CircleCheck, CircleDashed, CircleHelp, Plus, Search,
  } from '@lucide/svelte';
  import { call, message, type Analysis, type EntryView, type Reading, type Variant } from './bridge';
  import type { AnalysisQuery } from './analysis-query.svelte';
  import type { ContourStyle } from '$lib/pitch/contour';
  import PitchContour from '$lib/components/PitchContour.svelte';
  import { Button } from '$lib/components/ui/button/index.js';
  import { Input } from '$lib/components/ui/input/index.js';
  import { cn } from '$lib/utils';

  let { form = $bindable(), analysis, onEdit, contourStyle }: {
    contourStyle: ContourStyle;
    form: AnalysisForm;
    analysis: AnalysisQuery;
    onEdit: (entry: EntryView, existing: boolean) => void;
  } = $props();

  const labels: Record<string, string> = {
    found: t('found'),
    partial: t('partial'),
    not_found: t('notFound'),
    reading_mismatch: t('mismatch'),
    invalid_input: t('invalid'),
    dictionary_unavailable: t('noPitchDictionary'),
    invalid_accent: t('badAccent'),
    no_accent: t('noAccent'),
    no_accent_dictionary: t('noPitchDictionary'),
    reading_not_found: t('noReading'),
    no_reading_dictionary: t('noReadings'),
    dictionary_error: t('readFailed'),
  };
  const tones: Record<string, { kind: 'success' | 'info' | 'warning' | 'error'; icon: typeof CircleCheck }> = {
    found: { kind: 'success', icon: CircleCheck },
    partial: { kind: 'info', icon: CircleHelp },
    not_found: { kind: 'info', icon: CircleDashed },
    reading_mismatch: { kind: 'info', icon: CircleDashed },
    no_accent: { kind: 'warning', icon: CircleAlert },
    invalid_accent: { kind: 'warning', icon: CircleAlert },
    invalid_input: { kind: 'warning', icon: CircleAlert },
    dictionary_unavailable: { kind: 'error', icon: CircleAlert },
    no_accent_dictionary: { kind: 'error', icon: CircleAlert },
    no_reading_dictionary: { kind: 'error', icon: CircleAlert },
    dictionary_error: { kind: 'error', icon: CircleAlert },
  };
  const reasons: Record<string, string> = {
    all: t('checkedAll'),
    explicit: t('explicit'),
    only_reading: t('onlyReading'),
    user_priority: t('personalFirst'),
    reading_commonness: t('commonReading'),
    reading_frequency_group: t('frequentReading'),
    spelling_commonness: t('commonSpelling'),
    spelling_frequency_group: t('frequentSpelling'),
    usage_restriction: t('restricted'),
    source_order: t('ordered'),
    no_usable_reading: t('unusable'),
  };

  let editError = $state.raw<{ result: Analysis; message: string } | null>(null);
  let editRequest = 0;
  let composing = $state(false);
  let alive = true;

  $effect(() => () => { alive = false; });

  /** Сформировать запрос на существующем строгом контракте ядра, не меняя лингвистику. */
  const composed = $derived.by(() => {
    if (form.mode === 'raw') return form.raw;
    const name = form.term.trim();
    if (!name) return '';
    if (form.mode === 'auto') return `{${name}}`;
    if (form.mode === 'all') return `*{${name}}`;
    const list = form.readings.split(',').map((item) => item.trim()).filter(Boolean).join(',');
    return list ? `${list}{${name}}` : '';
  });
  const ready = $derived(Boolean(composed.trim()));
  const result = $derived(analysis.current?.result ?? null);
  const pending = $derived(analysis.current?.pending ?? false);
  const error = $derived(analysis.current?.error || (editError?.result === result ? editError.message : ''));
  const status = $derived(result ? (tones[result.status] ?? { kind: 'info' as const, icon: CircleHelp }) : null);

  $effect(() => {
    if (!composing) analysis.refresh(composed);
  });
  function check() {
    if (ready && !composing) void analysis.check(composed);
  }

  async function edit(row: Reading, variant: Variant) {
    const { term: name, reading } = row;
    const contour = variant.contour;
    const checked = analysis.current;
    const analyzed = checked?.result;
    if (!name || !reading || !contour || !analyzed) return;
    const opening = ++editRequest;
    const current = () => alive && opening === editRequest && analysis.current === checked;
    editError = null;
    try {
      const existing = await call('existing', { term: name, reading });
      if (!current()) return;
      const view: EntryView = {
        entry: { term: name, reading, positions: [contour.tones.join('') + (contour.following_tone ?? '')] },
        morae: row.morae, contours: [contour],
      };
      onEdit(existing ?? view, Boolean(existing));
    } catch (reason) {
      if (current()) editError = { result: analyzed, message: message(reason) };
    }
  }

  function invalidate() {
    analysis.clear();
    editError = null;
  }

  function reset() {
    invalidate();
    form.term = form.readings = form.raw = '';
  }

  const toneClasses: Record<string, string> = {
    success: 'border-primary/45 bg-primary/10 text-primary',
    info: 'border-border bg-muted text-foreground',
    warning: 'border-warning/45 bg-warning/12 text-warning',
    error: 'border-destructive/45 bg-destructive/10 text-destructive',
  };
</script>

<div class="grid gap-4">
  <header>
    <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">{t('analysis')}</h1>
    <p class="text-meta mt-1">{t('analysisIntro')}</p>
  </header>

  <form class="border-border bg-card grid gap-3 rounded-xl border p-4" onsubmit={(event) => { event.preventDefault(); check(); }}
    oncompositionstart={() => composing = true} oncompositionend={() => composing = false}>
    <fieldset class="grid min-w-0 gap-1.5">
      <legend class="text-[13px] font-medium">{t('mode')}</legend>
      <div class="flex flex-wrap gap-1.5" role="radiogroup" aria-label={t('mode')}>
        {#each [
          { value: 'auto', label: t('auto') },
          { value: 'single', label: t('specify') },
          { value: 'all', label: t('all') },
          { value: 'raw', label: t('raw') },
        ] as option (option.value)}
          <label
            data-mode={option.value}
            class={cn(
              'flex h-9 cursor-pointer items-center rounded-lg border px-2.5 text-[12.5px] transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring',
              form.mode === option.value
                ? 'border-primary bg-selected text-primary font-medium'
                : 'border-border text-muted-foreground hover:bg-accent',
            )}
          >
            <input class="sr-only" type="radio" name="analysis-mode" value={option.value}
              checked={form.mode === option.value} onchange={() => { form.mode = option.value as Mode; invalidate(); }} />
            {option.label}
          </label>
        {/each}
      </div>
    </fieldset>

    {#if form.mode !== 'raw'}
      <label class="grid min-w-0 gap-1.5">
        <span class="text-[13px] font-medium">{t('spelling')}</span>
        <Input class="h-9 text-[15px]" id="analysis-term" lang="ja" bind:value={form.term}
          placeholder={t('termHint')} oninput={invalidate} />
      </label>
    {/if}

    {#if form.mode === 'single'}
      <label class="grid gap-1.5">
        <span class="text-[13px] font-medium">{t('readings')}</span>
        <Input lang="ja" bind:value={form.readings} oninput={invalidate} placeholder={t('readingsHint')}
          aria-label={t('comma')} />
        <span class="text-meta">{t('separate')}</span>
      </label>
    {:else if form.mode === 'raw'}
      <label class="grid gap-1.5">
        <span class="text-[13px] font-medium">{t('query')}</span>
        <Input lang="ja" id="analysis-input" bind:value={form.raw} oninput={invalidate} placeholder={t('rawHint')}
          aria-label={t('raw')} />
        <span class="text-meta">
          {t('formats')} <code>{'{眉毛}'}</code>, <code>{'まゆげ{眉毛}'}</code>, <code>{'はな,はなび{花}'}</code>, <code>{'*{花}'}</code>
        </span>
      </label>
    {/if}

    <div class="flex flex-wrap items-center justify-end gap-2">
      <div class="flex items-center gap-2">
        {#if result || error || composed || pending}
          <Button type="button" variant="ghost" size="sm" onclick={reset}>{t('clear')}</Button>
        {/if}
        <Button type="submit" disabled={!ready || pending || composing}><Search size={15} /> {pending ? t('checking') : t('check')}</Button>
      </div>
    </div>
  </form>

  {#if error}
    <p class="notice error" role="alert">{error}</p>
  {/if}

  {#if result}
    <section class="analysis-results grid min-w-0 wrap-anywhere gap-3" aria-live="polite">
      <div
        class={cn('flex items-start gap-2.5 rounded-xl border px-4 py-3', toneClasses[status?.kind ?? 'info'])}
        data-testid="analysis-result"
        data-status={result.status}
        data-request={analysis.current?.request ?? 0}
        role="status"
      >
        {#if status}
          {@const Icon = status.icon}
          <Icon size={17} class="mt-0.5 flex-none" aria-hidden="true" />
        {/if}
        <div class="min-w-0">
          <strong class="text-[13.5px]">{labels[result.status] ?? t('result')}</strong>
          {#if result.diagnostic}<p class="mt-0.5 text-[12.5px] opacity-90">{result.diagnostic.message}</p>{/if}
          {#if result.reason && reasons[result.reason]}
            <p class="mt-0.5 text-[12.5px] opacity-90">{reasons[result.reason]}</p>
          {/if}
        </div>
      </div>

      {#each result.readings as row (row)}
        {@const preferred = row.variants[row.selected ?? -1]}
        {#if row.term}
          <article class="border-border bg-card rounded-xl border" data-reading>
            <header class="border-border flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5">
              <div class="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
                <strong class="text-[18px] font-semibold" lang="ja">{row.term}</strong>
                {#if !preferred?.contour}
                  <span class="text-muted-foreground text-[14px]" lang="ja">{row.display_reading}</span>
                {/if}
              </div>
              {#if preferred?.contour}
                <Button variant="outline" size="sm" onclick={() => void edit(row, preferred)}>
                  <Plus size={14} /> {preferred.source === 'user' ? t('editMine') : t('addMine')}
                </Button>
              {/if}
            </header>

            {#if preferred?.contour}
              <div class="flex justify-center px-4 pt-4">
                <PitchContour morae={row.morae} tones={preferred.contour.tones}
                  following={preferred.contour.following_tone} size="hero"
                  style={contourStyle} />
              </div>
              <p class="text-meta px-4 pt-3 pb-4">
                {t('source', { source: preferred.source })}{preferred.source !== 'user' ? ` · ${preferred.revision}` : ''}
              </p>
            {:else}
              <p class="px-4 py-3 text-[13.5px]">{labels[row.status] ?? t('noContour')}</p>
            {/if}

            {#if row.variants.some((_, index) => index !== row.selected)}
              <details class="border-border border-t px-4 py-2.5">
                <summary class="text-muted-foreground hover:text-foreground flex cursor-pointer items-center gap-1.5 text-[12.5px]">
                  <ChevronDown size={14} aria-hidden="true" /> {t('otherPatterns')}
                </summary>
                <div class="grid gap-3 pt-2">
                  {#each row.variants as variant, index (variant)}
                    {#if index !== row.selected}
                      <div>
                        <div class="flex flex-wrap items-center justify-between gap-2">
                          <p class="text-meta">{variant.source}</p>
                          {#if variant.contour}
                            <Button variant="ghost" size="sm" onclick={() => void edit(row, variant)}>
                              {t('openEditor')}
                            </Button>
                          {/if}
                        </div>
                        {#if variant.contour}
                          <div class="flex justify-center py-2">
                            <PitchContour morae={row.morae} tones={variant.contour.tones}
                              following={variant.contour.following_tone}
                              style={contourStyle} />
                          </div>
                        {:else}
                          <p class="text-meta">{variant.diagnostic?.message ?? t('unavailable')}</p>
                        {/if}
                      </div>
                    {/if}
                  {/each}
                </div>
              </details>
            {/if}

            {#if row.diagnostic}
              <details class="border-border border-t px-4 py-2.5">
                <summary class="text-muted-foreground hover:text-foreground flex cursor-pointer items-center gap-1.5 text-[12.5px]">
                  <ChevronDown size={14} aria-hidden="true" /> {t('readingDetails')}
                </summary>
                <div class="pt-2">
                  <p class="text-[12.5px]">{row.diagnostic.message}</p>
                  <code class="text-meta">{row.diagnostic.kind} {row.diagnostic.dictionary_kind ?? ''}</code>
                </div>
              </details>
            {/if}
          </article>
        {/if}
      {/each}

      {#if result.candidates.some((candidate) => candidate.decision !== 'selected') || result.reason || result.diagnostic}
        <details class="border-border rounded-xl border px-4 py-2.5">
          <summary class="text-muted-foreground hover:text-foreground flex cursor-pointer items-center gap-1.5 text-[12.5px]">
            <ChevronDown size={14} aria-hidden="true" /> {t('selection')}
          </summary>
          <div class="grid gap-1.5 pt-2">
            {#if result.candidates.some((candidate) => candidate.decision !== 'selected')}
              <p class="text-[12.5px]">{t('others')}
                <span lang="ja">{result.candidates.filter((item) => item.decision !== 'selected').map((item) => item.reading).join('、')}</span>
              </p>
            {/if}
            {#if result.reason || result.diagnostic}
              <code class="text-meta">{result.reason ?? result.diagnostic?.kind} {result.diagnostic?.dictionary_kind ?? ''}</code>
            {/if}
          </div>
        </details>
      {/if}
    </section>
  {/if}
</div>

<style>
  details > summary::marker,
  details > summary::-webkit-details-marker {
    display: none;
    content: '';
  }
</style>
