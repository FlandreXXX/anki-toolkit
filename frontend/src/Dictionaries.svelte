<script lang="ts">
  import { ArrowDown, ArrowUp, BookOpen, Download, Ellipsis, FileUp, Library, RefreshCw, ShieldCheck } from '@lucide/svelte';
  import { call, type Config, type Source, type Sources, type Update } from './bridge';
  import Confirm from './Confirm.svelte';

  type Action = 'install' | 'verify' | 'rebuild' | 'update' | 'removeSource';
  let { config = $bindable(), data, updates, busy, checking, onAction, onCheck, onOrder, onImport, onWords }: {
    config: Config; data: Sources | null; updates: Record<string, Update>; busy: boolean;
    checking: string | null;
    onAction: (action: Action, id: string, replace?: boolean) => void;
    onCheck: (id: string) => void; onOrder: (order: string[]) => void;
    onImport: (id?: string) => void; onWords: () => void;
  } = $props();
  let confirm = $state<{ title: string; description: string; label: string; run: () => void } | null>(null);
  let menu = $state<string | null>(null);
  let importId = $state('');
  const capabilities: Record<string, string> = { pitch: 'Тональный акцент', readings: 'Чтения', meanings: 'Значения' };
  const states: Record<string, string> = {
    installed: 'Установлен', absent: 'Не установлен', archive_missing: 'Архив отсутствует',
    index_missing: 'Индекс отсутствует', index_mismatch: 'Индекс не совпадает с архивом',
    index_unavailable: 'Индекс недоступен',
  };
  const updateLabels: Record<Update['status'], string> = {
    available: 'Есть обновление', current: 'Актуальная ревизия', unsupported: 'Обновляется из файла',
    unknown: 'Обновление проверить не удалось',
  };

  function move(index: number, offset: number) {
    if (!data) return;
    const order = data.priority.slice();
    [order[index], order[index + offset]] = [order[index + offset], order[index]];
    onOrder(order);
  }

  function remove(source: Source) {
    menu = null;
    confirm = {
      title: 'Удалить словарь?',
      description: `«${source.title}» и его данные будут удалены из Anki Toolkit.`,
      label: 'Удалить',
      run: () => onAction('removeSource', source.id),
    };
  }

  function replace(source: Source) {
    menu = null;
    confirm = {
      title: 'Заменить текущую ревизию?',
      description: `«${source.title}» будет заново загружен и проверен перед заменой.`,
      label: 'Заменить',
      run: () => onAction('update', source.id, true),
    };
  }
</script>

<header class="section-header row-between">
  <div><h1>Словари</h1><p>Источники чтений и тонального акцента.</p></div>
  <button class="button" disabled={busy} onclick={() => onImport()}><FileUp size={17} /> Импортировать файл…</button>
</header>
{#if data}
  {#if !data.priority.length}<p class="empty">Словари ещё не установлены. Выберите источник или импортируйте файл.</p>{/if}
  <ul class="clean-list sources">
    {#each data.sources as source (source.id)}
      {@const update = updates[source.id]}
      {@const local = source.format === 'user'}
      <li class="source-row">
        <div class="source-head">
          <div class="source-icon">{#if source.capabilities.includes('pitch')}<BookOpen size={19} />{:else}<Library size={19} />{/if}</div>
          <div class="source-name">
            <h2>{source.title}</h2>
            <p>{source.capabilities.map((item) => capabilities[item]).join(' · ')}</p>
          </div>
          <div class="actions source-actions">
            {#if local}
              <button class="button" onclick={onWords}>Мои слова</button>
            {:else if source.state === 'absent'}
              <button class="button" disabled={busy} onclick={() => onAction('install', source.id)}><Download size={16} /> Установить</button>
            {:else}
              {#if update?.status === 'available'}
                <button class="button primary" disabled={busy} onclick={() => onAction('update', source.id)}><RefreshCw size={16} /> Обновить</button>
              {:else if source.state !== 'installed' && source.state !== 'archive_missing'}
                <button class="button" disabled={busy} onclick={() => onAction('rebuild', source.id)}>Восстановить</button>
              {:else}
                <button class="button" disabled={busy} onclick={() => onAction('verify', source.id)}><ShieldCheck size={16} /> Проверить</button>
              {/if}
              <button class="button icon" aria-label={`Действия: ${source.title}`} title="Другие действия"
                aria-expanded={menu === source.id} onclick={() => menu = menu === source.id ? null : source.id}><Ellipsis size={18} /></button>
            {/if}
          </div>
        </div>
        <p class="source-status" data-state={source.state}>
          <span class="status-dot"></span>
          {states[source.state] ?? 'Требуется проверка'}
          {#if source.revision && !local}<span>· {source.revision}</span>{/if}
          {#if checking === source.id || checking === '*'}<span>· Проверяем обновления…</span>
          {:else if update}<span>· {updateLabels[update.status]}{update.status === 'available' && update.external_revision ? ` (${update.external_revision})` : ''}</span>{/if}
        </p>
        {#if update?.error}<p class="error">{update.error.message}</p>{/if}
        {#if menu === source.id}
          <div class="source-menu actions">
            <button class="button" disabled={checking !== null} onclick={() => { onCheck(source.id); menu = null; }}>Проверить обновления</button>
            <button class="button" disabled={busy} onclick={() => { onAction('verify', source.id); menu = null; }}>Проверить целостность</button>
            <button class="button" disabled={busy || source.state === 'archive_missing'} onclick={() => { onAction('rebuild', source.id); menu = null; }}>Восстановить словарь</button>
            <button class="button" disabled={busy || source.channel === 'local'} onclick={() => replace(source)}>Заменить ту же ревизию…</button>
            <button class="button danger" disabled={busy} onclick={() => remove(source)}>Удалить…</button>
          </div>
        {/if}
        {#if source.archive || source.attribution || source.origin || source.license}
          <details class="source-details"><summary>Сведения</summary>
            {#if source.attribution}<p>{source.attribution}</p>{/if}
            <dl>
              <dt>Идентификатор</dt><dd>{source.id}</dd>
              {#if source.origin}<dt>Происхождение</dt><dd>{source.origin}</dd>{/if}
              {#if source.license}<dt>Лицензия</dt><dd>{source.license}</dd>{/if}
              {#if source.issue}<dt>Диагностика</dt><dd>{source.issue}</dd>{/if}
              {#if source.archive}
                <dt>Размер архива</dt><dd>{new Intl.NumberFormat('ru').format(source.archive.size)} байт</dd>
                <dt>SHA-256</dt><dd><code>{source.archive.sha256}</code></dd>
              {/if}
            </dl>
          </details>
        {/if}
      </li>
    {/each}
  </ul>
  {#if data.priority.length}
    <details class="priority">
      <summary>Приоритет источников</summary>
      <ol class="clean-list">
        {#each data.priority as id, i (id)}
          {@const source = data.sources.find((item) => item.id === id)}
          <li class="row-between">
            <span>{i + 1}. {source?.title ?? id}</span>
            <div class="actions">
              <button class="button icon" aria-label={`Выше: ${source?.title ?? id}`} disabled={!i || busy} onclick={() => move(i, -1)}><ArrowUp size={16} /></button>
              <button class="button icon" aria-label={`Ниже: ${source?.title ?? id}`} disabled={i === data.priority.length - 1 || busy} onclick={() => move(i, 1)}><ArrowDown size={16} /></button>
            </div>
          </li>
        {/each}
      </ol>
    </details>
  {/if}
{:else}<p class="muted" role="status">Загружаем источники…</p>{/if}
<div class="setting-row updates-setting">
  <span>Проверять обновления автоматически</span>
  <label class="switch" aria-label="Проверять обновления автоматически">
    <input type="checkbox" bind:checked={config.dictionaries.check_for_updates}><span></span>
  </label>
</div>
<details class="advanced-import">
  <summary>Импорт с собственным идентификатором</summary>
  <form class="inline-form" onsubmit={(event) => {
    event.preventDefault();
    if (importId.trim()) onImport(importId.trim());
  }}>
    <input aria-label="Идентификатор источника" placeholder="Например, local-accent" maxlength="80"
      bind:value={importId} required>
    <button class="button" disabled={busy}>Выбрать файл…</button>
  </form>
</details>
{#if confirm}
  <Confirm title={confirm.title} description={confirm.description} label={confirm.label}
    onAnswer={(confirmed) => { if (confirmed) confirm?.run(); confirm = null; }} />
{/if}
