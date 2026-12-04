<script lang="ts">
  import { ArrowLeft, ArrowRight, Plus, Search, Trash2 } from '@lucide/svelte';
  import { call, message, type Entry, type EntryPage, type EntryView } from './bridge';
  import Confirm from './Confirm.svelte';
  import Graph from './Graph.svelte';

  let { query = $bindable(), page = $bindable(), onEdit }: {
    query: string; page: number; onEdit: (entry?: EntryView) => void;
  } = $props();
  let result = $state<EntryPage | null>(null);
  let loading = $state(true);
  let removing = $state(false);
  let error = $state('');
  let toRemove = $state<Entry | null>(null);
  let revision = $state(0);
  let request = 0;
  let first = true;

  $effect(() => {
    const value = query;
    const index = page;
    const refresh = revision >= 0 && first;
    const current = ++request;
    const timer = setTimeout(async () => {
      error = '';
      loading = true;
      try {
        const response = await call('entries', { query: value, page: index, refresh });
        if (current !== request) return;
        first = false;
        result = response;
        if (response.page !== index) page = response.page;
      } catch (reason) {
        if (current === request) error = message(reason);
      } finally {
        if (current === request) loading = false;
      }
    }, first ? 0 : 120);
    return () => { clearTimeout(timer); request++; };
  });

  async function remove(entry: Entry) {
    error = '';
    removing = true;
    try {
      await call('removeEntry', { entry });
      first = true;
      revision++;
    } catch (reason) {
      error = message(reason);
    } finally {
      removing = false;
    }
  }

  async function edit(row: EntryView) {
    try {
      onEdit(await call('entry', { entry: row.entry }));
    } catch (reason) {
      error = message(reason);
    }
  }
</script>

<header class="section-header row-between">
  <div><h1>Мои слова</h1><p>Собственные чтения и варианты акцента.</p></div>
  <button class="button primary" onclick={() => onEdit()}><Plus size={17} /> Добавить слово</button>
</header>
<div class="search">
  <Search size={17} aria-hidden="true" />
  <input aria-label="Поиск по написанию или чтению" placeholder="Поиск по написанию или чтению…"
    value={query} oninput={(event) => { query = event.currentTarget.value; page = 0; }}>
</div>
{#if error}
  <p class="notice error" role="alert">{error}</p>
  <button class="button" onclick={() => { first = true; revision++; }}>Повторить</button>
{/if}
{#if loading && !result}<p class="muted" role="status">Загружаем записи…</p>
{:else if result}
  <p class="list-count" data-testid="word-count" aria-live="polite">
    {query.trim() ? `Найдено ${result.matched} из ${result.total}` : `Записей: ${result.total}`}
  </p>
  {#if !result.total}
    <p class="empty">Ваш словарь пока пуст. Добавьте слово или откройте редактор из проверки.</p>
  {:else if !result.matched}
    <div class="empty"><p>По этому запросу ничего не найдено.</p>
      <button class="button" onclick={() => { query = ''; page = 0; }}>Очистить поиск</button>
    </div>
  {:else}
    <ul class="clean-list" aria-busy={loading}>
      {#each result.entries as row (JSON.stringify([row.entry.term, row.entry.reading]))}
        <li class="word-row">
          <div class="word-pair"><strong lang="ja">{row.entry.term}</strong><span lang="ja">{row.entry.reading}</span></div>
          <div class="word-preview">
            <Graph mini morae={row.morae} tones={row.contours[0].tones} following={row.contours[0].following_tone} />
            {#if row.entry.positions.length > 1}<small>{row.entry.positions.length} вар.</small>{/if}
          </div>
          <div class="actions">
            <button class="button" disabled={removing} onclick={() => void edit(row)}>Изменить</button>
            <button class="button icon ghost" title="Удалить запись" aria-label={`Удалить ${row.entry.term} — ${row.entry.reading}`}
              disabled={removing} onclick={() => toRemove = row.entry}><Trash2 size={16} /></button>
          </div>
        </li>
      {/each}
    </ul>
    {#if result.matched > result.page_size}
      <div class="pagination actions">
        <button class="button icon" aria-label="Предыдущая страница" disabled={!page || loading} onclick={() => page--}><ArrowLeft size={16} /></button>
        <span>{result.page + 1} из {Math.ceil(result.matched / result.page_size)}</span>
        <button class="button icon" aria-label="Следующая страница" disabled={(page + 1) * result.page_size >= result.matched || loading} onclick={() => page++}><ArrowRight size={16} /></button>
      </div>
    {/if}
  {/if}
{/if}
{#if toRemove}
  <Confirm title="Удалить слово?" description={`Запись «${toRemove.term} — ${toRemove.reading}» будет удалена из ваших слов.`}
    label="Удалить" onAnswer={(confirmed) => { if (confirmed && toRemove) void remove(toRemove); toRemove = null; }} />
{/if}
