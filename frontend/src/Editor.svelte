<script lang="ts">
  import { t } from '$lib/i18n';
  import { untrack } from 'svelte';
  import { ArrowLeft, Plus, Trash2, ArrowUp, ArrowDown } from '@lucide/svelte';
  import { call, message, type Entry, type EntryView, type Position, type Tone } from './bridge';
  import Confirm from './Confirm.svelte';
  import type { ContourStyle } from '$lib/pitch/contour';
  import PitchContour from '$lib/components/PitchContour.svelte';
  import { Button } from '$lib/components/ui/button/index.js';
  import { Input } from '$lib/components/ui/input/index.js';
  import { cn } from '$lib/utils';

  type Draft = { id: number; tones: (Tone | null)[]; following: Tone | null; original?: Position };

  let { initial, previous, returnTo = 'words', onDone, onDirty, onSaving, contourStyle }: {
    contourStyle: ContourStyle;
    initial?: EntryView;
    previous: Entry | null;
    returnTo?: 'appearance' | 'speech' | 'dictionaries' | 'words' | 'analysis' | 'tools' | 'about';
    onDone: (saved: boolean) => void;
    onDirty?: (dirty: boolean) => void;
    onSaving: (saving: boolean) => void;
  } = $props();

  const backLabels: Record<string, string> = {
    words: t('words'), analysis: t('analysis'), dictionaries: t('dictionaries'),
    appearance: t('appearance'), speech: t('speech'), about: t('about'), tools: t('tools'),
  };

  const starting = untrack(() => initial);
  const initialRows = (): Draft[] => (starting?.contours ?? []).map((contour, index) => ({
    id: index,
    tones: contour.tones.slice() as (Tone | null)[],
    following: contour.following_tone,
    original: starting?.entry.positions[index],
  }));

  let nextId = starting?.contours.length ?? 0;
  let term = $state(starting?.entry.term ?? '');
  let reading = $state(starting?.entry.reading ?? '');
  let morae = $state(starting?.morae.slice() ?? []);
  let rows = $state<Draft[]>(initialRows());
  let frequency = $state(starting?.entry.frequency?.toString() ?? '');
  let unit = $state(starting?.entry.unit ?? 'word');
  let pos = $state(starting?.entry.pos ?? '');
  let sublemma = $state(starting?.entry.sublemma ?? '');
  const expression = $derived(unit === 'expression');
  const score = $derived(frequency === '' ? null : Number(frequency));
  const invalid = $derived(score !== null && (!Number.isInteger(score) || score < 0 || score > 100));
  let busy = $state(false);
  let composing = $state(false);
  let segmenting = $state(false);
  let readingError = $state('');
  let error = $state('');
  let pendingMorae = $state<{ reading: string; morae: string[] } | null>(null);
  let acceptedReading = $state(starting?.entry.reading ?? '');
  let attempted = $state(false);
  let confirmLeave = $state(false);
  let request = 0;
  let termNode = $state<HTMLInputElement | null>(null);

  const snapshot = (state: { term: string; reading: string; rows: Draft[] }) => JSON.stringify([
    state.term, state.reading, state.rows.map((row) => [row.tones, row.following]),
  ]);
  const baseline = snapshot({ term: starting?.entry.term ?? '', reading: starting?.entry.reading ?? '', rows: initialRows() });
  const dirty = $derived(snapshot({ term, reading, rows }) !== baseline
    || score !== (starting?.entry.frequency ?? null) || unit !== (starting?.entry.unit ?? 'word')
    || pos !== (starting?.entry.pos ?? '') || sublemma !== (starting?.entry.sublemma ?? ''));
  const hasTones = $derived(rows.some((row) => row.following || row.tones.some(Boolean)));

  $effect(() => {
    onDirty?.(dirty);
  });

  $effect(() => {
    termNode?.focus();
  });

  function blank(): Draft {
    return { id: ++nextId, tones: morae.map(() => null), following: null };
  }

  function applyMorae(next: string[], value: string) {
    morae = next;
    acceptedReading = value;
    rows = Array.from({ length: Math.max(rows.length, 1) }, blank);
  }

  async function segment(value: string) {
    const current = ++request;
    error = readingError = '';
    if (!value.trim()) {
      segmenting = false;
      if (hasTones) readingError = t('enterReading');
      else { rows = []; morae = []; acceptedReading = ''; }
      return;
    }
    segmenting = true;
    try {
      const result = await call('segment', { reading: value });
      if (current !== request) return;
      if (JSON.stringify(result.morae) === JSON.stringify(morae)) {
        acceptedReading = value;
      } else if (hasTones) {
        pendingMorae = { reading: value, morae: result.morae };
      } else {
        applyMorae(result.morae, value);
      }
    } catch (reason) {
      if (current === request) readingError = message(reason);
    } finally {
      if (current === request) segmenting = false;
    }
  }

  function remove(id: number) {
    rows = rows.filter((item) => item.id !== id);
    if (!rows.length && !reading.trim()) {
      morae = [];
      acceptedReading = '';
      readingError = '';
      pendingMorae = null;
    }
  }

  function move(index: number, offset: number) {
    const ordered = rows.slice();
    [ordered[index], ordered[index + offset]] = [ordered[index + offset], ordered[index]];
    rows = ordered;
  }

  async function save() {
    if (busy || composing || segmenting || pendingMorae) return;
    attempted = true;
    if (!term.trim() || invalid || (score === null && !hasTones) || reading !== acceptedReading
        || (hasTones && rows.some((row) => row.tones.includes(null)))) return;
    error = '';
    busy = true;
    onSaving(true);
    try {
      const positions = (hasTones ? rows : []).map((row) => row.original ?? row.tones.join('') + (row.following ?? ''));
      await call('saveEntry', { entry: { term, reading, positions, frequency: score, unit,
        pos: score === null || expression ? null : pos.trim() || null,
        sublemma: score === null || expression ? null : sublemma.trim() || null }, previous });
      onDone(true);
    } catch (reason) {
      error = message(reason);
    } finally {
      busy = false;
      onSaving(false);
    }
  }

  function setFollowing(row: Draft, tone: Tone | null) {
    if (row.following !== tone) row.original = undefined;
    row.following = tone;
  }

  /** Неизменённая запись закрывается сразу: подтверждение не должно быть бессмысленным. */
  function leave() {
    if (busy) return;
    if (dirty) confirmLeave = true;
    else onDone(false);
  }
</script>

<div class="grid max-w-3xl grid-cols-[minmax(0,1fr)] gap-4">
  <button class="text-muted-foreground hover:text-foreground inline-flex w-fit items-center gap-1.5 text-[13px]"
    onclick={leave} disabled={busy}>
    <ArrowLeft size={15} /> {backLabels[returnTo] ?? t('words')}
  </button>

  <header>
    <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">
      {previous ? t('editing') : t('newWord')}
    </h1>
    <p class="text-meta mt-1">{t('editorIntro')}</p>
  </header>

  <form class="grid grid-cols-[minmax(0,1fr)] gap-4" onsubmit={(event) => { event.preventDefault(); void save(); }}
    oncompositionstart={() => composing = true} oncompositionend={() => composing = false}>
    <div class="grid gap-3 sm:grid-cols-2">
      <label class="grid gap-1.5">
        <span class="text-[13px] font-medium">{t('spelling')}</span>
        <Input bind:ref={termNode} bind:value={term} lang="ja" disabled={busy}
          class="h-10 text-[16px]" aria-invalid={attempted && !term.trim()} />
        {#if attempted && !term.trim()}<small class="text-destructive text-[12px]">{t('enterTerm')}</small>{/if}
      </label>
      <label class="grid gap-1.5">
        <span class="text-[13px] font-medium">{t('reading')}</span>
        <Input value={reading} lang="ja" disabled={busy || expression}
          class="h-10 text-[16px]" aria-invalid={Boolean(readingError) || (attempted && score === null && !reading.trim())}
          oncompositionend={(event) => {
            reading = event.currentTarget.value;
            void segment(reading);
          }}
          oninput={(event) => {
            const value = event.currentTarget.value;
            if (!composing && value !== reading) {
              reading = value;
              void segment(reading);
            }
          }} />
        {#if readingError}<small class="text-destructive text-[12px]">{readingError}</small>
        {:else if attempted && score === null && !reading.trim()}<small class="text-destructive text-[12px]">{t('enterReading')}</small>{/if}
      </label>
    </div>

    <div class="grid gap-3 sm:grid-cols-2">
      <label class="grid gap-1.5 text-[13px] font-medium">{t('freqRange')}
        <Input type="number" min="0" max="100" step="1" placeholder="—" value={frequency} disabled={busy}
          oninput={(event) => frequency = event.currentTarget.value} aria-invalid={invalid} />
      </label>
      <label class="grid gap-1.5 text-[13px] font-medium">{t('unitType')}
        <select class="border-input bg-muted h-9 rounded-md border px-3" bind:value={unit} disabled={busy || Boolean(reading) || hasTones}>
          <option value="word">{t('wordUnit')}</option><option value="expression">{t('exprUnit')}</option>
        </select>
      </label>
    </div>
    {#if !expression && score !== null}
      <details open={Boolean(starting?.entry.pos || starting?.entry.sublemma)}>
        <summary class="text-meta cursor-pointer">{t('partOfSpeech')} · {t('sublemma')}</summary>
        <div class="mt-2 grid gap-3 sm:grid-cols-2">
          <label>{t('partOfSpeech')}<Input bind:value={pos} disabled={busy} /></label>
          <label>{t('sublemma')}<Input bind:value={sublemma} disabled={busy} /></label>
        </div>
      </details>
    {/if}
    {#if attempted && (invalid || (expression && score === null))}
      <p class="text-destructive" role="alert">{t('freqRange')}</p>
    {/if}
    {#if !expression && !morae.length && !readingError}
      <p class="text-meta">{t('needReading')}</p>
    {/if}
    {#if !rows.length && morae.length && score === null}
      <p class="text-meta">{t('needVariant')}</p>
    {/if}

    {#each rows as row, index (row.id)}
      <section class="border-border bg-card rounded-xl border" data-variant>
        <header class="border-border flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5">
          <div class="flex items-center gap-2">
            <h2 class="text-[14px] font-semibold">{t('variant', { number: index + 1 })}</h2>
            <span class={cn('rounded-full px-2 py-0.5 text-[11px] font-medium',
              index === 0 ? 'bg-selected text-primary' : 'bg-muted text-muted-foreground')}>
              {index === 0 ? t('preferred') : t('alternative')}
            </span>
          </div>
          <div class="flex items-center gap-1">
            <Button type="button" variant="ghost" size="icon-sm" aria-label={t('raiseVariant')} title={t('raiseVariant')}
              onclick={() => move(index, -1)} disabled={index === 0 || busy}><ArrowUp size={14} /></Button>
            <Button type="button" variant="ghost" size="icon-sm" aria-label={t('lowerVariant')} title={t('lowerVariant')}
              onclick={() => move(index, 1)} disabled={index === rows.length - 1 || busy}><ArrowDown size={14} /></Button>
            <Button type="button" variant="ghost" size="icon-sm" aria-label={t('deleteVariant')} title={t('deleteVariant')}
              onclick={() => remove(row.id)} disabled={busy}><Trash2 size={14} /></Button>
          </div>
        </header>

        <div class="variant-body grid min-w-0 items-center gap-3 px-4 py-3">
          <div class="min-w-0">
            <PitchContour
              {morae}
              tones={row.tones}
              following={row.following}
              style={contourStyle}
              interactive
              disabled={busy}
              label={t('variant', { number: index + 1 })}
              onTone={(position, tone) => {
                if (row.tones[position] !== tone) row.original = undefined;
                row.tones[position] = tone;
              }}
            />
          </div>

          <div class="grid min-w-0 gap-1.5">
            <span class="text-meta">{t('following')}</span>
            <div class="flex flex-wrap gap-1.5" role="group" aria-label={t('followingVariant', { number: index + 1 })}>
              {#each [{ value: 'H' as Tone, label: t('high') }, { value: 'L' as Tone, label: t('low') },
                { value: null, label: t('unknown') }] as tone (tone.value)}
                <button type="button"
                  class={cn('h-7 rounded-md border px-2 text-[12px] transition-colors',
                    row.following === tone.value
                      ? 'border-primary bg-selected text-primary font-medium'
                      : 'border-border text-muted-foreground hover:bg-accent')}
                  aria-pressed={row.following === tone.value}
                  disabled={busy}
                  onclick={() => setFollowing(row, tone.value)}>{tone.label}</button>
              {/each}
            </div>
          </div>
        </div>
        {#if attempted && (hasTones || score === null) && row.tones.includes(null)}
          <p class="text-destructive px-4 pb-3 text-[12px]" role="alert">{t('needPitch')}</p>
        {/if}
      </section>
    {/each}

    {#if error}<p class="notice error" role="alert">{error}</p>{/if}

    <div class="editor-footer flex flex-wrap items-center justify-between gap-3">
      <Button type="button" variant="outline" size="sm"
        disabled={expression || !morae.length || reading !== acceptedReading || busy}
        onclick={() => rows.push(blank())}><Plus size={15} /> {t('addVariant')}</Button>
      <div class="editor-actions flex flex-wrap items-center justify-end gap-2">
        {#if dirty}<span class="editor-dirty text-meta">{t('unsaved')}</span>{/if}
        <Button type="button" variant="ghost" size="sm" disabled={busy} onclick={leave}>{t('cancel')}</Button>
        <Button type="submit" disabled={segmenting || busy || composing}>{busy ? t('saving') : t('saveEntry')}</Button>
      </div>
    </div>
  </form>
</div>

{#if pendingMorae}
  <Confirm title={t('resetTonesTitle')} label={t('resetTones')}
    description={t('resetTonesBody')}
    onAnswer={(confirmed) => {
      if (confirmed && pendingMorae) applyMorae(pendingMorae.morae, pendingMorae.reading);
      else reading = acceptedReading;
      pendingMorae = null;
    }} />
{/if}

{#if confirmLeave}
  <Confirm title={t('leaveTitle')} label={t('leave')}
    description={t('leaveBody')}
    onAnswer={(confirmed) => { confirmLeave = false; if (confirmed) onDone(false); }} />
{/if}

<style>
  @media (max-height: 710px) {
    .editor-footer {
      display: contents;
    }

    .editor-actions {
      position: sticky;
      bottom: 0;
      z-index: 1;
      background: var(--background);
      border-top: 1px solid var(--border);
      padding: 8px 0;
      gap: 4px 8px;
    }

    .editor-dirty {
      flex-basis: 100%;
      text-align: right;
    }
  }

  @media (min-width: 760px) {
    .variant-body {
      grid-template-columns: minmax(0, 1fr) auto;
    }
  }

</style>
