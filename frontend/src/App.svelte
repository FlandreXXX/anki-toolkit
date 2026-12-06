<script lang="ts">
  import { onMount, tick } from 'svelte';
  import {
    BookOpen,
    CircleHelp,
    ExternalLink,
    FolderOpen,
    Loader2,
    Palette,
    RotateCcw,
    Search,
    SunMoon,
    Waves,
  } from '@lucide/svelte';
  import AnalysisPanel, { type AnalysisForm } from './Analysis.svelte';
  import Appearance from './Appearance.svelte';
  import Confirm from './Confirm.svelte';
  import Dictionaries from './Dictionaries.svelte';
  import Editor from './Editor.svelte';
  import Words from './Words.svelte';
  import {
    BridgeError, call, connect, message, start,
    type Analysis, type Config, type Entry, type EntryView, type Initial, type Phase,
    type Progress, type Sources, type Unit, type Update,
  } from './bridge';
  import { Button } from '$lib/components/ui/button/index.js';
  import * as Select from '$lib/components/ui/select/index.js';
  import { cn, validHex } from '$lib/utils';

  type Page = 'appearance' | 'dictionaries' | 'words' | 'analysis' | 'about';
  type SourceAction = 'install' | 'verify' | 'rebuild' | 'update' | 'removeSource';

  const pages = [
    { id: 'appearance', title: 'Оформление', icon: Palette },
    { id: 'dictionaries', title: 'Словари', icon: BookOpen },
    { id: 'words', title: 'Мои слова', icon: Waves },
    { id: 'analysis', title: 'Проверка слов', icon: Search },
  ] as const;
  const themes = [
    { value: 'inherit', label: 'Как в Anki' },
    { value: 'light', label: 'Светлая' },
    { value: 'dark', label: 'Тёмная' },
  ] as const;
  const stages: Record<Phase, string> = {
    download: 'Загрузка', validate: 'Проверка архива', import: 'Индексация',
    verify: 'Проверка целостности', rebuild: 'Восстановление индекса',
  };
  const units: Record<Unit, string> = { bytes: 'байт', banks: 'разделов', records: 'записей' };

  let current = $state<Page>('appearance');
  let initial = $state<Initial | null>(null);
  let config = $state<Config | null>(null);
  let saved = $state('');
  let error = $state('');
  let notice = $state('');
  let saving = $state(false);
  let confirmation = $state<'close' | 'discard-settings' | 'reset' | null>(null);
  let importReplacement = $state<{ id: number; source: string } | null>(null);
  let content = $state<HTMLElement>();
  let sourceData = $state<Sources | null>(null);
  let updates = $state<Record<string, Update>>({});
  let checking = $state<{ source: string; generation: number } | null>(null);
  let operation = $state<{ id: number; label: string; cancellable: boolean } | null>(null);
  let progress = $state<Progress | null>(null);
  let query = $state('');
  let page = $state(0);
  let previewChoice = $state('mayuge');
  let previewQuery = $state('');
  let analysisForm = $state<AnalysisForm>({ mode: 'auto', term: '', readings: '', raw: '' });
  let analysisQuery = $state('');
  let analysisResult = $state<Analysis | null>(null);
  let editor = $state<{ initial?: EntryView; previous: Entry | null; returnTo: Page } | null>(null);
  let editorDirty = $state(false);
  let editorSaving = $state(false);
  let dictionaryRevision = $state(0);
  let sourceRequest = $state(0);
  let checkRequest = 0;
  let closing = $state(false);

  const contourStyle = $derived(config && {
    highColor: config.display.high_tone_color,
    lowColor: config.display.low_tone_color,
    width: config.display.outline_width,
    radius: config.display.corner_radius,
    padding: config.display.padding,
    fontScale: config.display.font_scale,
  });
  const dirty = $derived(config !== null && JSON.stringify(config) !== saved);
  const valid = $derived(config !== null && Object.values(config.display).every((value) =>
    typeof value === 'string' ? validHex(value) : Number.isFinite(value)));
  const theme = $derived(config?.appearance.theme ?? 'inherit');
  const immediate = $derived(current === 'words' || current === 'dictionaries' || Boolean(editor));

  $effect(() => {
    document.documentElement.dataset.theme = config?.appearance.theme === 'inherit'
      ? (initial?.dark ? 'dark' : 'light') : (config?.appearance.theme ?? 'light');
    document.documentElement.lang = 'ru';
  });

  onMount(() => {
    async function initialize() {
      try {
        await connect();
        const value = await call('initialize', {});
        initial = value;
        config = structuredClone(value.config);
        saved = JSON.stringify(value.config);
        await tick();
      } catch (reason) {
        error = message(reason);
      }
    }
    void initialize();
    function onProgress(event: Event) {
      const item = (event as CustomEvent<Progress>).detail;
      if (item.id === operation?.id) progress = item;
    }
    function onReplacement(event: Event) {
      const replacement = (event as CustomEvent<{ id: number; source: string }>).detail;
      if (replacement.id === operation?.id && !closing) importReplacement = replacement;
    }
    function onKeydown(event: KeyboardEvent) {
      if (event.key === 'Escape' && (event.isComposing || event.keyCode === 229)) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    }
    window.addEventListener('keydown', onKeydown, true);
    window.addEventListener('anki-toolkit:closeRequested', requestClose);
    window.addEventListener('anki-toolkit:progress', onProgress);
    window.addEventListener('anki-toolkit:confirmImport', onReplacement);
    return () => {
      window.removeEventListener('keydown', onKeydown, true);
      window.removeEventListener('anki-toolkit:closeRequested', requestClose);
      window.removeEventListener('anki-toolkit:progress', onProgress);
      window.removeEventListener('anki-toolkit:confirmImport', onReplacement);
    };
  });

  function navigate(next: Page, focus = true) {
    current = next;
    error = notice = '';
    if (next === 'dictionaries') void reloadSources(true);
    if (focus) void tick().then(() => { if (content) { content.scrollTop = 0; content.focus(); } });
  }

  async function reloadSources(automatic = false) {
    const request = ++sourceRequest;
    const check = checkRequest;
    try {
      const data = await call('sources', {});
      if (request !== sourceRequest) return;
      sourceData = data;
      const canCheck = () => request === sourceRequest && check === checkRequest
        && current === 'dictionaries' && !operation && checking === null;
      if (automatic && canCheck() && JSON.parse(saved).dictionaries.check_for_updates
        && data.sources.some((item) => item.revision && item.channel !== 'local')
        && await call('claimCheck', {}) && canCheck()) void checkUpdates();
    } catch (reason) {
      if (request === sourceRequest && check === checkRequest && current === 'dictionaries') error = message(reason);
    }
  }

  async function save() {
    if (!config || saving) return;
    saving = true;
    error = notice = '';
    try {
      const requested = $state.snapshot(config);
      const stored = await call('saveConfig', { config: requested });
      saved = JSON.stringify(stored);
      if (JSON.stringify(config) === JSON.stringify(requested)) config = stored;
      notice = 'Настройки сохранены.';
    } catch (reason) {
      error = message(reason);
    } finally {
      saving = false;
    }
  }

  function reset() {
    if (!initial || !config) return;
    config = {
      ...$state.snapshot(initial.defaults),
      dictionaries: { ...initial.defaults.dictionaries, data_dir: config.dictionaries.data_dir },
    };
    error = notice = '';
  }

  function requestClose() {
    if (saving || editorSaving || closing) return;
    if (document.querySelector('[role="alertdialog"]')) return;
    if (dirty || editorDirty || operation) confirmation = 'close';
    else void call('close', {});
  }

  function leaveEditor() {
    editorDirty = false;
    void completeEditor(false);
  }

  function handleConfirmation(confirmed: boolean) {
    const action = confirmation;
    confirmation = null;
    if (!confirmed) return;
    if (action === 'close') {
      if (operation) {
        closing = true;
        if (operation.cancellable) void cancelOperation(operation.id);
      } else void call('close', {});
    }
    if (action === 'discard-settings') {
      config = JSON.parse(saved) as Config;
      error = '';
      notice = 'Несохранённые настройки отменены.';
    }
    if (action === 'reset') {
      reset();
      notice = 'Настройки возвращены к значениям по умолчанию. Сохраните их, чтобы применить.';
    }
  }

  async function checkUpdates(id?: string) {
    if (checking !== null || operation) return;
    const request = ++checkRequest;
    const sources = sourceRequest;
    const isCurrent = () => request === checkRequest && sources === sourceRequest;
    checking = { source: id ?? '*', generation: sources };
    try {
      const items = await call('check', id ? { id } : {});
      if (isCurrent()) for (const item of items) updates[item.source_id] = item;
    } catch (reason) {
      if (isCurrent() && current === 'dictionaries'
          && !(reason instanceof BridgeError && reason.diagnostic.kind === 'cancelled')) error = message(reason);
    } finally {
      if (request === checkRequest) checking = null;
    }
  }

  async function cancelOperation(id: number) {
    try {
      await call('cancel', { id });
      if (importReplacement?.id === id) importReplacement = null;
    } catch (reason) {
      closing = false;
      error = message(reason);
    }
  }

  function finishOperation(id: number) {
    if (operation?.id !== id) return;
    if (importReplacement?.id === id) importReplacement = null;
    operation = progress = null;
    if (closing) void call('close', {});
  }

  function dictionaryChanged() {
    dictionaryRevision++;
    sourceRequest++;
  }

  async function runOperation<T>(
    label: string, task: { id: number; result: Promise<T> }, cancellable: boolean,
    success: (value: T) => string | null = () => 'Изменения применены.',
  ) {
    sourceRequest++;
    operation = { id: task.id, label, cancellable };
    progress = null;
    error = notice = '';
    try {
      const result = success(await task.result);
      if (operation) operation.cancellable = false;
      if (result !== null) {
        notice = result;
        dictionaryChanged();
      }
      if (!closing) await reloadSources();
    } catch (reason) {
      if (reason instanceof BridgeError && reason.diagnostic.kind === 'cancelled') notice = 'Операция отменена.';
      else error = message(reason);
    } finally {
      finishOperation(task.id);
    }
  }

  function sourceAction(action: SourceAction, id: string, replace = false) {
    if (operation) return;
    if (action === 'update') {
      void runOperation('Обновление словаря', start('update', { id, replace }), true, (value) => {
        if (value.result) {
          delete updates[id];
          return 'Словарь обновлён.';
        }
        updates[id] = value.check;
        if (value.check.error) throw new Error(value.check.error.message);
        notice = 'Обновление недоступно.';
        return null;
      });
      return;
    }
    const labels = {
      install: ['Установка словаря', 'Словарь установлен.'],
      verify: ['Проверка целостности', 'Целостность словаря подтверждена.'],
      rebuild: ['Восстановление словаря', 'Словарь восстановлен.'],
      removeSource: ['Удаление словаря', 'Словарь удалён.'],
    } as const;
    void runOperation(labels[action][0], start(action, { id }), action !== 'removeSource', () => {
      if (action === 'removeSource' || action === 'install') delete updates[id];
      return labels[action][1];
    });
  }

  async function removeEntry(entry: Entry) {
    if (operation) throw new Error('Дождитесь завершения текущего изменения словаря.');
    sourceRequest++;
    const task = start('removeEntry', { entry });
    operation = { id: task.id, label: 'Удаление записи', cancellable: false };
    try {
      await task.result;
      dictionaryChanged();
      if (current === 'dictionaries' && !closing) await reloadSources();
    } finally {
      finishOperation(task.id);
    }
  }

  function openEditor(item?: EntryView, existing = Boolean(item)) {
    error = notice = '';
    editorDirty = false;
    editor = { initial: item, previous: existing ? item?.entry ?? null : null, returnTo: current };
    void tick().then(() => { if (content) content.scrollTop = 0; });
  }

  async function completeEditor(written: boolean) {
    const returnTo = editor?.returnTo ?? 'words';
    editor = null;
    editorDirty = false;
    if (written) dictionaryChanged();
    navigate(returnTo);
    if (written) {
      notice = 'Запись сохранена.';
      if (returnTo === 'analysis' && analysisQuery) {
        const value = analysisQuery;
        const previous = analysisResult;
        try {
          const result = await call('analyze', { query: value });
          if (analysisQuery === value && analysisResult === previous) analysisResult = result;
        } catch (reason) {
          if (current === 'analysis' && analysisQuery === value && analysisResult === previous) {
            error = message(reason);
          }
        }
      }
    }
  }
</script>

<svelte:window onkeydown={(event) => {
  if (event.key === 'Escape' && !document.querySelector('[role="alertdialog"]') && !event.defaultPrevented) {
    event.preventDefault();
    requestClose();
  }
}} />

{#if initial && config && contourStyle}
  <div class="shell" data-ready="true">
    <header class="border-border bg-background flex h-14 flex-none items-center justify-between gap-4 border-b px-4">
      <div class="flex min-w-0 items-center gap-2.5">
        <span class="bg-selected text-primary grid size-8 place-items-center rounded-lg">
          <Waves size={18} strokeWidth={2} />
        </span>
        <strong class="truncate text-[15px] font-semibold tracking-[-0.01em]">Anki Toolkit</strong>
      </div>
      <Select.Root type="single" value={theme} onValueChange={(next) => {
        if (next) config!.appearance.theme = next as Config['appearance']['theme'];
      }}>
        <Select.Trigger
          class="h-8 gap-1.5 border-transparent bg-transparent px-2 text-[13px] text-muted-foreground hover:bg-accent"
          aria-label="Тема оформления"
        >
          <SunMoon size={15} aria-hidden="true" />
          <span>{themes.find((item) => item.value === theme)?.label}</span>
        </Select.Trigger>
        <Select.Content>
          {#each themes as option (option.value)}
            <Select.Item value={option.value} label={option.label}>{option.label}</Select.Item>
          {/each}
        </Select.Content>
      </Select.Root>
    </header>

    <div class="workspace">
      <nav class="bg-sidebar border-sidebar-border flex flex-col gap-1 border-r px-2.5 py-3" aria-label="Разделы настроек">
        {#each pages as item}
          <button
            class={cn(
              'flex min-h-9 items-center gap-2.5 rounded-lg px-2.5 text-left text-[13.5px] whitespace-nowrap transition-colors',
              current === item.id
                ? 'bg-sidebar-accent text-sidebar-accent-foreground font-semibold'
                : 'text-sidebar-foreground hover:bg-accent hover:text-foreground',
            )}
            aria-current={current === item.id ? 'page' : undefined}
            aria-label={item.title}
            title={item.title}
            disabled={Boolean(editor) && current !== item.id}
            onclick={() => navigate(item.id)}
          >
            <item.icon size={17} strokeWidth={1.8} class="flex-none" /><span class="nav-label">{item.title}</span>
          </button>
        {/each}
        <button
          class={cn(
            'mt-auto flex min-h-9 items-center gap-2.5 rounded-lg px-2.5 text-left text-[13.5px] whitespace-nowrap transition-colors',
            current === 'about'
              ? 'bg-sidebar-accent text-sidebar-accent-foreground font-semibold'
              : 'text-sidebar-foreground hover:bg-accent hover:text-foreground',
          )}
          aria-current={current === 'about' ? 'page' : undefined}
          aria-label="О дополнении"
          title="О дополнении"
          disabled={Boolean(editor)}
          onclick={() => navigate('about')}
        >
          <CircleHelp size={17} strokeWidth={1.8} class="flex-none" /><span class="nav-label">О дополнении</span>
        </button>
      </nav>

      <main bind:this={content} tabindex="-1">
        <div class="content">
          {#if error}<p class="notice error mb-3.5" role="alert">{error}</p>{/if}
          {#if notice}<p class="notice mb-3.5" role="status">{notice}</p>{/if}
          {#if operation}
            <div class="notice operation mb-3.5 flex items-center justify-between gap-3" role="status">
              <div class="min-w-0">
                <strong class="flex items-center gap-2 text-[13.5px]">
                  <Loader2 size={14} class="animate-spin" aria-hidden="true" />
                  {progress ? stages[progress.phase] ?? 'Неизвестный этап операции' : operation.label}
                </strong>
                {#if progress?.total !== null && progress?.total !== undefined && progress.total > 0}
                  <small>{progress.completed} / {progress.total} {units[progress.unit] ?? 'единица неизвестна'}</small>
                  <progress value={progress.completed} max={progress.total} aria-label="Ход операции"></progress>
                {:else}<progress aria-label="Ход операции"></progress>{/if}
              </div>
              {#if operation.cancellable}
                <Button variant="outline" size="sm" disabled={closing}
                  onclick={() => operation && void cancelOperation(operation.id)}>
                  Прервать
                </Button>
              {/if}
            </div>
          {/if}
          {#if editor}
            <Editor
              {contourStyle}
              initial={editor.initial}
              previous={editor.previous}
              returnTo={editor.returnTo}
              onDirty={(value) => editorDirty = value}
              onSaving={(value) => editorSaving = value}
              onDone={(written) => written ? void completeEditor(true) : leaveEditor()}
            />
          {:else if current === 'appearance'}
            <Appearance {contourStyle} bind:config {dictionaryRevision}
              bind:choice={previewChoice} bind:custom={previewQuery} />
          {:else if current === 'dictionaries'}
            <Dictionaries bind:config data={sourceData} {updates} busy={Boolean(operation)}
              checking={checking?.generation === sourceRequest ? checking.source : null}
              checkBusy={checking !== null}
              onAction={sourceAction} onCheck={(id) => void checkUpdates(id)}
              onOrder={(order) => {
                if (!operation) void runOperation('Изменение приоритета', start('priority', { order }), false);
              }}
              onImport={(id) => {
                if (!operation) void runOperation('Импорт словаря', start('import', id ? { id } : {}),
                  true, (value) => {
                    if (value) { updates = {}; return 'Словарь импортирован.'; }
                    notice = 'Импорт отменён.';
                    return null;
                  });
              }}
              onWords={() => navigate('words')} />
            {#if !sourceData && error}
              <Button variant="outline" onclick={() => void reloadSources(true)}>Повторить</Button>
            {/if}
          {:else if current === 'words'}
            <Words {contourStyle} enabled={config.pitch_accent.enabled} bind:query bind:page
              {dictionaryRevision} busy={Boolean(operation)} onEdit={openEditor} onRemove={removeEntry} />
          {:else if current === 'analysis'}
            <AnalysisPanel bind:form={analysisForm} {contourStyle} bind:query={analysisQuery} bind:result={analysisResult} onEdit={openEditor} />
          {:else}
            <div class="grid max-w-[640px] gap-5">
              <header>
                <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">О дополнении</h1>
                <p class="text-meta mt-1">Сведения о продукте и окружении.</p>
              </header>
              <div class="border-border bg-card rounded-xl border p-5">
                <div class="flex items-center gap-3">
                  <span class="bg-selected text-primary grid size-11 place-items-center rounded-xl">
                    <Waves size={22} strokeWidth={1.9} />
                  </span>
                  <div>
                    <h2 class="text-[17px] font-semibold">Anki Toolkit</h2>
                    <p class="text-meta">Версия {initial.version}</p>
                  </div>
                </div>
                <p class="mt-4 text-[13.5px]">
                  Настройка тонального акцента японских слов и управление локальными словарями.
                  Оформление действует только внутри дополнения.
                </p>
                <p class="text-meta mt-2">Лицензия GNU AGPL v3 или более поздняя.</p>
                <div class="mt-4 flex flex-wrap gap-2">
                  <Button variant="outline" size="sm" onclick={() => {
                    window.open('https://github.com/FlandreXXX/anki-toolkit', '_blank', 'noreferrer');
                  }}>
                    GitHub <ExternalLink size={14} />
                  </Button>
                  <Button variant="outline" size="sm" onclick={async () => {
                    try { await call('openDirectory', {}); } catch (reason) { error = message(reason); }
                  }}>
                    <FolderOpen size={14} /> Открыть каталог
                  </Button>
                </div>
              </div>
              <dl class="border-border grid gap-2 rounded-xl border px-4 py-3 text-[13px]">
                <div class="flex flex-wrap justify-between gap-2">
                  <dt class="text-muted-foreground">Каталог словарей</dt>
                  <dd class="max-w-full wrap-anywhere min-w-0 font-mono text-[12px]">{initial.directory}</dd>
                </div>
              </dl>
            </div>
          {/if}
        </div>
      </main>
    </div>

    {#if !editor}
      <footer class="border-border bg-background action-bar flex min-h-[52px] flex-none items-center gap-2 border-t px-4 py-1.5">
        <span class="footer-note text-meta flex min-w-0 items-center gap-1.5 truncate" aria-live="polite">
          {#if dirty}<RotateCcw size={13} class="flex-none" aria-hidden="true" /> Есть несохранённые настройки
          {:else if immediate}Операции этого раздела применяются сразу
          {:else}Настройки сохранены{/if}
        </span>
        <div class="footer-actions ml-auto flex flex-wrap items-center justify-end gap-1.5">
          {#if dirty}
            <Button variant="ghost" size="sm" disabled={saving}
              onclick={() => confirmation = 'reset'}>По умолчанию</Button>
            <Button variant="outline" size="sm" disabled={saving}
              aria-label="Отменить правки" onclick={() => confirmation = 'discard-settings'}>
              <span class="discard-long">Отменить правки</span><span class="discard-short">Отменить</span>
            </Button>
            <Button size="sm" disabled={!valid || saving} onclick={() => void save()}>
              {saving ? 'Сохранение…' : 'Сохранить'}
            </Button>
          {:else}
            <Button variant="outline" size="sm" disabled={saving}
              onclick={() => confirmation = 'reset'}>По умолчанию</Button>
          {/if}
          <Button variant="ghost" size="sm" disabled={saving || closing} onclick={requestClose}>Закрыть</Button>
        </div>
      </footer>
    {/if}
  </div>
{:else}
  <div class="boot" role={error ? 'alert' : 'status'}>
    {#if !error}<Loader2 size={18} class="animate-spin" aria-hidden="true" />{/if}
    {error || 'Загружаем настройки…'}
  </div>
{/if}

{#if confirmation === 'close'}
  <Confirm title="Закрыть окно?" label="Закрыть"
    description={operation
      ? operation.cancellable
        ? 'Окно закроется после завершения операции. Отменить можно только ещё не применённые изменения. Несохранённые правки будут потеряны.'
        : 'Окно закроется после завершения операции. Несохранённые правки будут потеряны.'
      : editorDirty
        ? 'Несохранённая запись будет потеряна.'
        : 'Несохранённые правки будут потеряны.'} onAnswer={handleConfirmation} />
{:else if confirmation === 'discard-settings'}
  <Confirm title="Отменить правки настроек?" label="Отменить правки"
    description="Будут восстановлены последние сохранённые настройки. Записи слов и установленные словари не затрагиваются."
    onAnswer={handleConfirmation} />
{:else if confirmation === 'reset'}
  <Confirm title="Вернуть настройки по умолчанию?" label="По умолчанию"
    description="Будут сброшены цвета и метрики контура, тема и авто­проверка обновлений. Каталог словарей и записи слов останутся. Изменения вступят в силу после сохранения."
    onAnswer={handleConfirmation} />
{:else if importReplacement}
  <Confirm title="Заменить установленный словарь?" label="Заменить"
    description={`Файл заменит данные источника «${importReplacement.source}» после успешной проверки.`}
    onAnswer={async (confirmed) => {
      const id = importReplacement?.id;
      if (id === undefined) return;
      try {
        await call('importDecision', { id, confirmed });
        if (importReplacement?.id === id) importReplacement = null;
      } catch (reason) {
        if (importReplacement?.id === id) error = message(reason);
      }
    }} />
{/if}

<style>
  .shell {
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto;
    grid-template-columns: minmax(0, 1fr);
    height: 100%;
    max-width: 100vw;
    overflow: hidden;
  }

  .workspace {
    display: grid;
    grid-template-columns: 214px minmax(0, 1fr);
    min-height: 0;
  }

  main {
    min-width: 0;
    min-height: 0;
    overflow: auto;
    scrollbar-gutter: stable;
  }

  main:focus {
    outline: none;
  }

  .content {
    max-width: 1000px;
    margin: 0 auto;
    padding: 14px 24px 16px;
  }

  .operation small {
    color: var(--muted-foreground);
  }

  .operation progress {
    display: block;
    width: min(250px, 42vw);
    height: 7px;
    margin-top: 6px;
    accent-color: var(--primary);
  }

  .boot {
    display: grid;
    grid-auto-flow: column;
    place-content: center;
    align-items: center;
    gap: 8px;
    min-height: 100%;
    padding: 24px;
    color: var(--muted-foreground);
    font-size: 13px;
  }

  @media (max-width: 780px) {
    .workspace {
      grid-template-columns: 56px minmax(0, 1fr);
    }

    .nav-label {
      display: none;
    }

    nav button {
      justify-content: center;
      padding-inline: 0;
    }

    .content {
      padding: 18px 16px 22px;
    }
  }

  .discard-short {
    display: none;
  }

  @media (max-width: 700px) {
    .discard-short {
      display: inline;
    }

    .discard-long {
      display: none;
    }

    .action-bar {
      display: grid;
      gap: 4px;
      padding-inline: 8px;
    }

    .footer-note {
      padding-inline: 4px;
    }

    .footer-actions :global(button) {
      padding-inline: 8px;
    }
  }

  @media (max-width: 560px) {
    .content {
      padding: 14px 12px 18px;
    }
  }

  @media (max-height: 580px) {
    main:has(:global(.appearance-page)) {
      scroll-padding-top: min(185px, 47vh);
    }

    main:has(:global(.editor-actions)) {
      scroll-padding-bottom: 60px;
    }
  }
</style>
