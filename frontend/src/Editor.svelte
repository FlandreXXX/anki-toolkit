<script lang="ts">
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
    returnTo?: 'appearance' | 'dictionaries' | 'words' | 'analysis' | 'about';
    onDone: (saved: boolean) => void;
    onDirty?: (dirty: boolean) => void;
    onSaving: (saving: boolean) => void;
  } = $props();

  const backLabels: Record<string, string> = {
    words: 'Мои слова', analysis: 'Проверка слов', dictionaries: 'Словари',
    appearance: 'Оформление', about: 'О дополнении',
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
  const dirty = $derived(snapshot({ term, reading, rows }) !== baseline);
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
      readingError = 'Введите чтение.';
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

  function move(index: number, offset: number) {
    const ordered = rows.slice();
    [ordered[index], ordered[index + offset]] = [ordered[index + offset], ordered[index]];
    rows = ordered;
  }

  async function save() {
    if (busy || composing || segmenting || pendingMorae) return;
    attempted = true;
    if (!term.trim() || !morae.length || !rows.length || reading !== acceptedReading
        || rows.some((row) => row.tones.includes(null))) return;
    error = '';
    busy = true;
    onSaving(true);
    try {
      const positions = rows.map((row) => row.original ?? row.tones.join('') + (row.following ?? ''));
      await call('saveEntry', { entry: { term, reading, positions }, previous });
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
    <ArrowLeft size={15} /> {backLabels[returnTo] ?? 'Мои слова'}
  </button>

  <header>
    <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">
      {previous ? 'Редактирование записи' : 'Новое слово'}
    </h1>
    <p class="text-meta mt-1">Написание, чтение и тон каждой моры. Запись сохраняется отдельной кнопкой.</p>
  </header>

  <form class="grid grid-cols-[minmax(0,1fr)] gap-4" onsubmit={(event) => { event.preventDefault(); void save(); }}
    oncompositionstart={() => composing = true} oncompositionend={() => composing = false}>
    <div class="grid gap-3 sm:grid-cols-2">
      <label class="grid gap-1.5">
        <span class="text-[13px] font-medium">Написание</span>
        <Input bind:ref={termNode} bind:value={term} lang="ja" disabled={busy}
          class="h-10 text-[16px]" aria-invalid={attempted && !term.trim()} />
        {#if attempted && !term.trim()}<small class="text-destructive text-[12px]">Введите написание.</small>{/if}
      </label>
      <label class="grid gap-1.5">
        <span class="text-[13px] font-medium">Чтение</span>
        <Input value={reading} lang="ja" disabled={busy}
          class="h-10 text-[16px]" aria-invalid={Boolean(readingError) || (attempted && !reading.trim())}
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
        {:else if attempted && !reading.trim()}<small class="text-destructive text-[12px]">Введите чтение.</small>{/if}
      </label>
    </div>

    {#if !morae.length && !readingError}
      <p class="text-meta">Введите чтение, чтобы задать тоны мор.</p>
    {/if}
    {#if !rows.length && morae.length}
      <p class="text-meta">Добавьте хотя бы один вариант.</p>
    {/if}

    {#each rows as row, index (row.id)}
      <section class="border-border bg-card rounded-xl border" data-variant>
        <header class="border-border flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5">
          <div class="flex items-center gap-2">
            <h2 class="text-[14px] font-semibold">Вариант {index + 1}</h2>
            <span class={cn('rounded-full px-2 py-0.5 text-[11px] font-medium',
              index === 0 ? 'bg-selected text-primary' : 'bg-muted text-muted-foreground')}>
              {index === 0 ? 'Предпочтительный' : 'Альтернативный'}
            </span>
          </div>
          <div class="flex items-center gap-1">
            <Button type="button" variant="ghost" size="icon-sm" aria-label="Поднять вариант" title="Поднять вариант"
              onclick={() => move(index, -1)} disabled={index === 0 || busy}><ArrowUp size={14} /></Button>
            <Button type="button" variant="ghost" size="icon-sm" aria-label="Опустить вариант" title="Опустить вариант"
              onclick={() => move(index, 1)} disabled={index === rows.length - 1 || busy}><ArrowDown size={14} /></Button>
            <Button type="button" variant="ghost" size="icon-sm" aria-label="Удалить вариант" title="Удалить вариант"
              onclick={() => rows = rows.filter((item) => item.id !== row.id)} disabled={busy}><Trash2 size={14} /></Button>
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
              label={`Вариант ${index + 1}`}
              onTone={(position, tone) => {
                if (row.tones[position] !== tone) row.original = undefined;
                row.tones[position] = tone;
              }}
            />
          </div>

          <div class="grid min-w-0 gap-1.5">
            <span class="text-meta">Тон после слова</span>
            <div class="flex flex-wrap gap-1.5" role="group" aria-label={`Тон после слова, вариант ${index + 1}`}>
              {#each [{ value: 'H' as Tone, label: 'Высокий' }, { value: 'L' as Tone, label: 'Низкий' },
                { value: null, label: 'Неизвестен' }] as tone}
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
        {#if attempted && row.tones.includes(null)}
          <p class="text-destructive px-4 pb-3 text-[12px]" role="alert">Задайте тон каждой моры этого варианта.</p>
        {/if}
      </section>
    {/each}

    {#if error}<p class="notice error" role="alert">{error}</p>{/if}

    <div class="editor-footer flex flex-wrap items-center justify-between gap-3">
      <Button type="button" variant="outline" size="sm"
        disabled={!morae.length || reading !== acceptedReading || busy}
        onclick={() => rows.push(blank())}><Plus size={15} /> Добавить вариант</Button>
      <div class="editor-actions flex flex-wrap items-center justify-end gap-2">
        {#if dirty}<span class="editor-dirty text-meta">Есть несохранённые изменения</span>{/if}
        <Button type="button" variant="ghost" size="sm" disabled={busy} onclick={leave}>Отмена</Button>
        <Button type="submit" disabled={segmenting || busy || composing}>{busy ? 'Сохранение…' : 'Сохранить запись'}</Button>
      </div>
    </div>
  </form>
</div>

{#if pendingMorae}
  <Confirm title="Сбросить тоны мор?" label="Сбросить тоны"
    description="Новое чтение меняет состав мор. Варианты останутся, их тоны нужно будет задать заново."
    onAnswer={(confirmed) => {
      if (confirmed && pendingMorae) applyMorae(pendingMorae.morae, pendingMorae.reading);
      else reading = acceptedReading;
      pendingMorae = null;
    }} />
{/if}

{#if confirmLeave}
  <Confirm title="Уйти без сохранения?" label="Уйти без сохранения"
    description="Введённые написание, чтение и тоны мор будут потеряны."
    onAnswer={(confirmed) => { confirmLeave = false; if (confirmed) onDone(false); }} />
{/if}

<style>
  @media (max-height: 580px) {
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
