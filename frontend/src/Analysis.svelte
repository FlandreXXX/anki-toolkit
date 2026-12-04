<script lang="ts">
  import { Plus, Search } from '@lucide/svelte';
  import { call, message, type Analysis, type EntryView, type Reading, type Variant } from './bridge';
  import Graph from './Graph.svelte';

  let { query = $bindable(), result = $bindable(), onEdit }: {
    query: string; result: Analysis | null; onEdit: (entry: EntryView, existing: boolean) => void;
  } = $props();
  let pending = $state(false);
  let error = $state('');
  let request = 0;
  let alive = true;
  const labels: Record<string, string> = {
    found: 'Акцент найден',
    partial: 'Найдена часть акцентов',
    not_found: 'Слово не найдено',
    reading_mismatch: 'Для этого чтения акцент не найден',
    invalid_input: 'Проверьте запрос',
    dictionary_unavailable: 'Словарь акцентов недоступен',
    invalid_accent: 'В словаре нет пригодного варианта',
    no_accent: 'Акцент не найден',
    no_accent_dictionary: 'Словарь акцентов недоступен',
    reading_not_found: 'Чтение не найдено',
    no_reading_dictionary: 'Словарь чтений недоступен',
    dictionary_error: 'Не удалось прочитать словарь',
  };
  $effect(() => () => { alive = false; });

  async function check() {
    const current = ++request;
    pending = true;
    error = '';
    try {
      const analyzed = await call('analyze', { query });
      if (alive && current === request) result = analyzed;
    } catch (reason) {
      if (alive && current === request) error = message(reason);
    } finally {
      if (current === request) pending = false;
    }
  }
  async function edit(row: Reading, variant: Variant) {
    const { term, reading } = row;
    const contour = variant.contour;
    if (!term || !reading || !contour) return;
    error = '';
    try {
      const existing = await call('existing', { term, reading });
      if (!alive) return;
      const view: EntryView = {
        entry: { term, reading, positions: [contour.tones.join('') + (contour.following_tone ?? '')] },
        morae: row.morae, contours: [contour],
      };
      onEdit(existing ?? view, Boolean(existing));
    } catch (reason) {
      if (alive) error = message(reason);
    }
  }
</script>

<header class="section-header"><h1>Проверка слов</h1><p>Посмотрите, какое чтение и акцент выбраны из ваших словарей.</p></header>
<form class="inline-form" onsubmit={(event) => { event.preventDefault(); void check(); }}>
  <label class="sr-only" for="analysis-input">Запрос</label>
  <input lang="ja" id="analysis-input" bind:value={query} maxlength="8192" placeholder={'Например, {眉毛}'}>
  <button class="button primary"><Search size={16} /> Проверить</button>
</form>
<p class="hint">Форматы <code>{'{眉毛}'}</code>, <code>{'まゆげ{眉毛}'}</code>, <code>{'はな,はなび{花}'}</code> или <code>{'*{花}'}</code></p>
{#if pending}<p role="status" class="notice">Проверяем запрос…</p>{/if}
{#if error}<p class="notice error" role="alert">{error}</p>{/if}
{#if result}
  <section class="analysis-results" aria-live="polite">
    <div class="result-summary" data-testid="analysis-result" data-status={result.status}>
      <strong>{labels[result.status] ?? 'Результат проверки'}</strong>
      {#if result.diagnostic}<p>{result.diagnostic.message}</p>{/if}
    </div>
    {#each result.readings as row}
      {@const preferred = row.variants[row.selected ?? -1]}
      {#if row.term}
        <article class="variant">
          <header class="row-between">
            <div class="word-pair"><strong lang="ja">{row.term}</strong><span lang="ja">{row.display_reading}</span></div>
            {#if preferred?.contour}
              <button class="button" onclick={() => void edit(row, preferred)}>
                <Plus size={16} /> {preferred.source === 'user' ? 'Изменить мой вариант' : 'Добавить в мои слова'}
              </button>
            {/if}
          </header>
          {#if preferred?.contour}
            <Graph morae={row.morae} tones={preferred.contour.tones} following={preferred.contour.following_tone} />
            <p class="muted">Источник — {preferred.source}{preferred.source !== 'user' ? ` · ${preferred.revision}` : ''}</p>
          {:else}
            <p>{labels[row.status] ?? 'Нет тонального контура'}</p>
          {/if}
          {#if row.variants.some((_, index) => index !== row.selected)}
            <details>
              <summary>Другие варианты акцента</summary>
              {#each row.variants as variant, index}
                {#if index !== row.selected}
                  <div class="alternative">
                    <p class="muted">{variant.source}</p>
                    {#if variant.contour}
                      <Graph morae={row.morae} tones={variant.contour.tones} following={variant.contour.following_tone} />
                      <button class="button" onclick={() => void edit(row, variant)}>Открыть в редакторе</button>
                    {:else}<p>{variant.diagnostic?.message ?? 'Контур недоступен.'}</p>{/if}
                  </div>
                {/if}
              {/each}
            </details>
          {/if}
          {#if row.diagnostic}
            <details><summary>Диагностика чтения</summary><p>{row.diagnostic.message}</p>
              <code>{row.diagnostic.kind} {row.diagnostic.dictionary_kind ?? ''}</code></details>
          {/if}
        </article>
      {/if}
    {/each}
    {#if result.candidates.some((candidate) => candidate.decision !== 'selected') || result.reason || result.diagnostic}
      <details>
        <summary>Выбор чтения и диагностика</summary>
        {#if result.candidates.some((candidate) => candidate.decision !== 'selected')}
          <p>Другие чтения — <span lang="ja">{result.candidates.filter((item) => item.decision !== 'selected').map((item) => item.reading).join('、')}</span></p>
        {/if}
        {#if result.reason || result.diagnostic}
          <code>{result.reason ?? result.diagnostic?.kind} {result.diagnostic?.dictionary_kind ?? ''}</code>
        {/if}
      </details>
    {/if}
  </section>
{/if}
