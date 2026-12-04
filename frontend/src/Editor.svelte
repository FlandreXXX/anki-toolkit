<script lang="ts">
  import { tick, untrack } from 'svelte';
  import { ArrowDown, ArrowLeft, ArrowUp, Plus, Trash2 } from '@lucide/svelte';
  import { call, message, type Entry, type EntryView, type Position, type Tone } from './bridge';
  import Confirm from './Confirm.svelte';
  import Graph from './Graph.svelte';

  type Draft = { id: number; tones: (Tone | null)[]; following: Tone | null; original?: Position };
  let { initial, previous, onDone }: {
    initial?: EntryView; previous: Entry | null; onDone: (saved: boolean) => void;
  } = $props();
  let nextId = 0;
  const starting = untrack(() => initial);
  let term = $state(starting?.entry.term ?? '');
  let reading = $state(starting?.entry.reading ?? '');
  let morae = $state(starting?.morae.slice() ?? []);
  let rows = $state<Draft[]>(starting?.contours.map((contour, index) => ({
    id: ++nextId, tones: contour.tones.slice(), following: contour.following_tone,
    original: starting?.entry.positions[index],
  })) ?? []);
  let busy = $state(false);
  let segmenting = $state(false);
  let readingError = $state('');
  let error = $state('');
  let pendingMorae = $state<{ reading: string; morae: string[] } | null>(null);
  let acceptedReading = $state(starting?.entry.reading ?? '');
  let attempted = $state(false);
  let request = 0;
  let termInput: HTMLInputElement;
  const hasTones = $derived(rows.some((row) => row.following || row.tones.some(Boolean)));

  $effect(() => {
    void tick().then(() => termInput?.focus());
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
    attempted = true;
    if (!term.trim() || !morae.length || !rows.length || reading !== acceptedReading
        || rows.some((row) => row.tones.includes(null))) return;
    error = '';
    busy = true;
    try {
      const positions = rows.map((row) => row.original ?? row.tones.join('') + (row.following ?? ''));
      await call('saveEntry', { entry: { term, reading, positions }, previous });
      onDone(true);
    } catch (reason) {
      error = message(reason);
    } finally {
      busy = false;
    }
  }

  function setFollowing(row: Draft, tone: Tone | null) {
    if (row.following !== tone) row.original = undefined;
    row.following = tone;
  }
</script>

<button class="button ghost back" onclick={() => onDone(false)} disabled={busy}><ArrowLeft size={17} /> Мои слова</button>
<header class="section-header editor-heading">
  <h1>{previous ? 'Редактирование записи' : 'Новое слово'}</h1>
</header>
<form class="editor-form" onsubmit={(event) => { event.preventDefault(); void save(); }}>
  <div class="editor-fields">
    <label>Написание
      <input bind:this={termInput} bind:value={term} lang="ja" maxlength="1024" disabled={busy}
        aria-invalid={attempted && !term.trim()}>
      {#if attempted && !term.trim()}<small class="error">Введите написание.</small>{/if}
    </label>
    <label>Чтение
      <input value={reading} lang="ja" maxlength="1024" disabled={busy}
        aria-invalid={Boolean(readingError) || (attempted && !reading.trim())}
        oninput={(event) => { reading = event.currentTarget.value; void segment(reading); }}>
      {#if readingError}<small class="error">{readingError}</small>
      {:else if attempted && !reading.trim()}<small class="error">Введите чтение.</small>{/if}
    </label>
  </div>
  {#if !morae.length && !readingError}<p class="empty">Введите чтение, чтобы задать тоны мор.</p>{/if}
  {#if !rows.length && morae.length}<p class="empty">Добавьте хотя бы один вариант.</p>{/if}
  {#each rows as row, index (row.id)}
    <section class="variant">
      <header class="row-between">
        <h2>Вариант {index + 1} <small>{index === 0 ? 'Предпочтительный' : 'Альтернативный'}</small></h2>
        <div class="actions">
          <button type="button" class="button icon" aria-label="Поднять вариант" title="Поднять вариант"
            onclick={() => move(index, -1)} disabled={index === 0 || busy}><ArrowUp size={16} /></button>
          <button type="button" class="button icon" aria-label="Опустить вариант" title="Опустить вариант"
            onclick={() => move(index, 1)} disabled={index === rows.length - 1 || busy}><ArrowDown size={16} /></button>
          <button type="button" class="button icon" aria-label="Удалить вариант" title="Удалить вариант"
            onclick={() => rows = rows.filter((item) => item.id !== row.id)} disabled={busy}><Trash2 size={16} /></button>
        </div>
      </header>
      <Graph {morae} tones={row.tones} following={row.following} onTone={(i, tone) => {
        if (row.tones[i] !== tone) row.original = undefined;
        row.tones[i] = tone;
      }} />
      <div class="following-controls">
        <span>Тон после слова</span>
        <div class="actions" role="group" aria-label={`Тон после слова, вариант ${index + 1}`}>
          {#each [{ value: 'H', label: 'Высокий' }, { value: 'L', label: 'Низкий' },
            { value: null, label: 'Неизвестен' }] as tone}
            <button type="button" class="button toggle" aria-pressed={row.following === tone.value}
              onclick={() => setFollowing(row, tone.value as Tone | null)}>{tone.label}</button>
          {/each}
        </div>
      </div>
      {#if attempted && row.tones.includes(null)}<p class="error">Задайте тон каждой моры этого варианта.</p>{/if}
    </section>
  {/each}
  {#if error}<p class="notice error" role="alert">{error}</p>{/if}
  <div class="row-between editor-actions">
    <button class="button" type="button" disabled={!morae.length || reading !== acceptedReading || busy}
      onclick={() => rows.push(blank())}><Plus size={16} /> Добавить вариант</button>
    <div class="actions">
      <button class="button" type="button" disabled={busy} onclick={() => onDone(false)}>Отмена</button>
      <button class="button primary" disabled={segmenting || busy}>{busy ? 'Сохранение…' : 'Сохранить запись'}</button>
    </div>
  </div>
</form>
{#if pendingMorae}
  <Confirm title="Сбросить тоны мор?" description="Новое чтение меняет состав мор. Варианты останутся, их тоны нужно будет задать заново."
    label="Сбросить тоны" onAnswer={(confirmed) => {
      if (confirmed && pendingMorae) applyMorae(pendingMorae.morae, pendingMorae.reading);
      else reading = acceptedReading;
      pendingMorae = null;
    }} />
{/if}
