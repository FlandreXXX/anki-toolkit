<script lang="ts">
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
    pitch: 'Тональный акцент', readings: 'Чтения', meanings: 'Значения',
  };
  const states: Record<string, { label: string; tone: 'ok' | 'wait' | 'bad' }> = {
    installed: { label: 'Установлен', tone: 'ok' },
    absent: { label: 'Не установлен', tone: 'wait' },
    archive_missing: { label: 'Архив отсутствует', tone: 'bad' },
    index_missing: { label: 'Индекс отсутствует', tone: 'bad' },
    index_mismatch: { label: 'Индекс не совпадает с архивом', tone: 'bad' },
    index_unavailable: { label: 'Индекс недоступен', tone: 'bad' },
  };
  const updateLabels: Record<Update['status'], string> = {
    available: 'Есть обновление', current: 'Актуальная ревизия',
    unsupported: 'Обновляется из файла', unknown: 'Обновление проверить не удалось',
  };

  const humanSize = (bytes: number) => {
    const units = ['Б', 'КБ', 'МБ', 'ГБ'];
    let value = bytes;
    let index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index += 1; }
    return `${value.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
  };

  function move(index: number, offset: number) {
    if (!data) return;
    const order = data.priority.slice();
    [order[index], order[index + offset]] = [order[index + offset], order[index]];
    onOrder(order);
  }

  function remove(source: Source) {
    confirm = {
      title: 'Удалить словарь?',
      description: `«${source.title}» и его данные будут удалены из Anki Toolkit.`,
      label: 'Удалить',
      run: () => onAction('removeSource', source.id),
    };
  }

  function replace(source: Source) {
    confirm = {
      title: 'Заменить текущую ревизию?',
      description: `«${source.title}» будет заново загружен и проверен перед заменой.`,
      label: 'Заменить',
      run: () => onAction('update', source.id, true),
    };
  }
</script>

<div class="grid gap-4">
  <header class="flex flex-wrap items-start justify-between gap-3">
    <div class="min-w-0">
      <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">Словари</h1>
      <p class="text-meta mt-1">Источники чтений и тонального акцента. Операции применяются сразу.</p>
    </div>
    <Button variant="outline" size="sm" disabled={busy} onclick={() => onImport()}>
      <FileUp size={15} /> Импортировать файл…
    </Button>
  </header>

  {#if data}
    {#if !data.priority.length}
      <p class="border-border bg-card text-meta rounded-xl border px-4 py-8 text-center">
        Словари ещё не установлены. Выберите источник или импортируйте файл.
      </p>
    {/if}

    <ul class="clean-list sources grid gap-2.5">
      {#each data.sources as source (source.id)}
        {@const update = updates[source.id]}
        {@const local = source.format === 'user'}
        {@const state = states[source.state] ?? { label: 'Требуется проверка', tone: 'wait' as const }}
        <li class="source-row border-border bg-card rounded-xl border px-3 py-2.5">
          <div class="source-heading flex flex-wrap items-start gap-2.5">
            <span class="bg-muted text-muted-foreground grid size-8 flex-none place-items-center rounded-lg">
              {#if source.capabilities.includes('pitch')}<BookOpen size={17} />{:else}<Library size={17} />{/if}
            </span>

            <div class="min-w-0 flex-1 wrap-anywhere">
              <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <h2 class="text-[14.5px] font-semibold">{source.title}</h2>
              </div>
              <p class="text-meta mt-0.5">{source.capabilities.map((item) => capabilities[item]).join(' · ')}</p>
              <p class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12.5px]" data-state={source.state}>
                <span class="inline-flex items-center gap-1.5">
                  <span class={cn('size-1.5 rounded-full',
                    state.tone === 'ok' ? 'bg-success' : state.tone === 'bad' ? 'bg-destructive' : 'bg-input')}></span>
                  {state.label}
                </span>
                {#if source.revision && !local}
                  <span class="text-meta font-mono">{source.revision}</span>
                {/if}
                {#if checking === source.id || checking === '*'}
                  <span class="text-muted-foreground">· Проверяем обновления…</span>
                {:else if update}
                  <span class="text-muted-foreground">· {updateLabels[update.status]}{update.status === 'available' && update.external_revision ? ` (${update.external_revision})` : ''}</span>
                {/if}
              </p>
              {#if update?.error}<p class="text-destructive mt-1 text-[12.5px]">{update.error.message}</p>{/if}
            </div>

            <div class="source-actions flex flex-none flex-wrap items-center gap-1.5">
              {#if local}
                <Button variant="outline" size="sm" onclick={onWords}>Мои слова</Button>
                {#if ['index_missing', 'index_mismatch', 'index_unavailable'].includes(source.state)}
                  <Button variant="outline" size="sm" disabled={busy} onclick={() => onAction('rebuild', source.id)}>
                    Восстановить
                  </Button>
                {/if}
              {:else if source.state === 'absent'}
                <Button size="sm" disabled={busy} onclick={() => onAction('install', source.id)}>
                  <Download size={14} /> Установить
                </Button>
              {:else}
                {#if update?.status === 'available'}
                  <Button size="sm" disabled={busy} onclick={() => onAction('update', source.id)}>
                    <RefreshCw size={14} /> Обновить
                  </Button>
                {:else if source.state !== 'installed' && source.state !== 'archive_missing'}
                  <Button variant="outline" size="sm" disabled={busy} onclick={() => onAction('rebuild', source.id)}>
                    Восстановить
                  </Button>
                {:else}
                  <Button variant="outline" size="sm" disabled={busy} onclick={() => onAction('verify', source.id)}>
                    <ShieldCheck size={14} /> Проверить
                  </Button>
                {/if}
                <DropdownMenu.Root>
                  <DropdownMenu.Trigger>
                    {#snippet child({ props })}
                      <Button {...props} variant="ghost" size="icon-sm"
                        aria-label={`Действия: ${source.title}`} title="Другие действия">
                        <Ellipsis size={16} />
                      </Button>
                    {/snippet}
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Content align="end" class="w-56">
                    <DropdownMenu.Item disabled={busy || checkBusy}
                      onSelect={() => onCheck(source.id)}>Проверить обновления</DropdownMenu.Item>
                    <DropdownMenu.Item disabled={busy}
                      onSelect={() => onAction('verify', source.id)}>Проверить целостность</DropdownMenu.Item>
                    <DropdownMenu.Item disabled={busy || source.state === 'archive_missing'}
                      onSelect={() => onAction('rebuild', source.id)}>Восстановить словарь</DropdownMenu.Item>
                    <DropdownMenu.Item disabled={busy || source.channel === 'local'}
                      onSelect={() => replace(source)}>Заменить ту же ревизию…</DropdownMenu.Item>
                    <DropdownMenu.Separator />
                    <DropdownMenu.Item disabled={busy} class="text-destructive" onSelect={() => remove(source)}>
                      <Trash2 size={14} /> Удалить…
                    </DropdownMenu.Item>
                  </DropdownMenu.Content>
                </DropdownMenu.Root>
              {/if}
            </div>
          </div>

          {#if source.archive || source.attribution || source.origin || source.license}
            <details class="source-details border-border mt-1.5 open:border-t open:pt-1.5">
              <summary class="text-muted-foreground hover:text-foreground flex w-fit cursor-pointer items-center gap-1 text-[12.5px]">
                <ChevronDown size={13} aria-hidden="true" /> Сведения
              </summary>
              <div class="grid wrap-anywhere gap-1.5 pt-2 text-[12.5px]">
                {#if source.attribution}<p class="text-muted-foreground">{source.attribution}</p>{/if}
                <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
                  <dt class="text-muted-foreground">Идентификатор</dt><dd class="font-mono break-all">{source.id}</dd>
                  {#if source.origin}<dt class="text-muted-foreground">Происхождение</dt><dd class="break-all">{source.origin}</dd>{/if}
                  {#if source.license}<dt class="text-muted-foreground">Лицензия</dt><dd class="break-all">{source.license}</dd>{/if}
                  {#if source.issue}<dt class="text-muted-foreground">Диагностика</dt><dd class="break-all">{source.issue}</dd>{/if}
                  {#if source.archive}
                    <dt class="text-muted-foreground">Размер архива</dt>
                    <dd class="tabular-nums">{humanSize(source.archive.size)} · {new Intl.NumberFormat('ru').format(source.archive.size)} байт</dd>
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
          <ChevronDown size={14} aria-hidden="true" /> Приоритет источников
        </summary>
        <p class="text-meta mt-1.5">Чем выше источник, тем раньше берётся его вариант акцента.</p>
        <ol class="mt-2 grid gap-1">
          {#each data.priority as id, i (id)}
            {@const source = data.sources.find((item) => item.id === id)}
            <li class="border-border flex items-center justify-between gap-2 border-b py-1.5 last:border-0">
              <span class="flex min-w-0 items-baseline gap-2 text-[13px]">
                <span class="text-muted-foreground tabular-nums">{i + 1}.</span>
                <span class="truncate">{source?.title ?? id}</span>
              </span>
              <div class="flex flex-none items-center gap-1">
                <Button variant="ghost" size="icon-sm" aria-label={`Выше: ${source?.title ?? id}`}
                  disabled={!i || busy} onclick={() => move(i, -1)}><ArrowUp size={14} /></Button>
                <Button variant="ghost" size="icon-sm" aria-label={`Ниже: ${source?.title ?? id}`}
                  disabled={i === data.priority.length - 1 || busy} onclick={() => move(i, 1)}><ArrowDown size={14} /></Button>
              </div>
            </li>
          {/each}
        </ol>
      </details>
    {/if}
  {:else}
    <p class="text-meta" role="status">Загружаем источники…</p>
  {/if}

  <div class="border-border bg-card flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3">
    <div class="min-w-0">
      <p class="text-[13.5px] font-medium">Проверять обновления автоматически</p>
      <p class="text-meta mt-0.5">При открытии раздела сверяются ревизии уже установленных словарей.</p>
    </div>
    <Switch aria-label="Проверять обновления автоматически" bind:checked={config.dictionaries.check_for_updates} />
  </div>

  <details class="advanced-import border-border rounded-xl border px-4 py-3" bind:open={advanced}>
    <summary class="text-muted-foreground hover:text-foreground flex w-fit cursor-pointer items-center gap-1.5 text-[13px]">
      <ChevronDown size={14} aria-hidden="true" /> Импорт с собственным идентификатором
    </summary>
    <form class="mt-3 flex flex-wrap items-end gap-2" onsubmit={(event) => {
      event.preventDefault();
      if (importId.trim()) onImport(importId.trim());
    }}>
      <label class="grid min-w-[200px] flex-1 gap-1.5">
        <span class="text-meta">Идентификатор источника</span>
        <Input placeholder="Например, local-accent" bind:value={importId} required />
      </label>
      <Button type="submit" variant="outline" disabled={busy}>Выбрать файл…</Button>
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
