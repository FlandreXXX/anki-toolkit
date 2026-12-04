<script lang="ts">
  import { onMount, tick } from 'svelte';
  import { BookOpen, CircleHelp, ExternalLink, Palette, Search, SunMoon, Waves } from '@lucide/svelte';
  import AnalysisPanel from './Analysis.svelte';
  import Appearance from './Appearance.svelte';
  import Confirm from './Confirm.svelte';
  import Dictionaries from './Dictionaries.svelte';
  import Editor from './Editor.svelte';
  import Words from './Words.svelte';
  import { BridgeError, call, connect, message, start, type Analysis, type Config, type Entry,
    type EntryView, type Initial, type Progress, type Sources, type Update } from './bridge';

  type Page = 'appearance' | 'dictionaries' | 'words' | 'analysis' | 'about';
  type SourceAction = 'install' | 'verify' | 'rebuild' | 'update' | 'removeSource';
  const pages = [
    { id: 'appearance', title: 'Оформление', icon: Palette },
    { id: 'dictionaries', title: 'Словари', icon: BookOpen },
    { id: 'words', title: 'Мои слова', icon: Waves },
    { id: 'analysis', title: 'Проверка слов', icon: Search },
    { id: 'about', title: 'О дополнении', icon: CircleHelp },
  ] as const;
  const stages: Record<string, string> = {
    download: 'Загрузка', validate: 'Проверка архива', import: 'Индексация',
    verify: 'Проверка целостности', rebuild: 'Восстановление индекса',
  };
  const units: Record<string, string> = { bytes: 'байт', banks: 'разделов', records: 'записей' };

  let current = $state<Page>('appearance');
  let initial = $state<Initial | null>(null);
  let config = $state<Config | null>(null);
  let saved = $state('');
  let error = $state('');
  let notice = $state('');
  let saving = $state(false);
  let confirmation = $state<'close' | 'cancel-settings' | null>(null);
  let importReplacement = $state<string | null>(null);
  let content = $state<HTMLElement>();
  let sourceData = $state<Sources | null>(null);
  let updates = $state<Record<string, Update>>({});
  let checking = $state<string | null>(null);
  let operation = $state<{ id: number; label: string; cancellable: boolean } | null>(null);
  let progress = $state<Progress | null>(null);
  let query = $state('');
  let page = $state(0);
  let analysisQuery = $state('');
  let analysisResult = $state<Analysis | null>(null);
  let editor = $state<{ initial?: EntryView; previous: Entry | null; returnTo: Page } | null>(null);
  const dirty = $derived(config !== null && JSON.stringify(config) !== saved);
  const valid = $derived(config !== null && Object.values(config.display).every((value) =>
    typeof value === 'string' ? /^#[0-9a-f]{6}$/i.test(value) : Number.isFinite(value)));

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
      importReplacement = (event as CustomEvent<{ id: string }>).detail.id;
    }
    window.addEventListener('anki-toolkit:closeRequested', requestClose);
    window.addEventListener('anki-toolkit:progress', onProgress);
    window.addEventListener('anki-toolkit:confirmImport', onReplacement);
    return () => {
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
    try {
      sourceData = await call('sources', {});
      if (automatic && checking === null && JSON.parse(saved).dictionaries.check_for_updates
        && sourceData.sources.some((item) => item.revision && item.channel !== 'local')
        && await call('claimCheck', {})) void checkUpdates();
    } catch (reason) {
      error = message(reason);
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
    config = { ...$state.snapshot(initial.defaults), dictionaries: {
      ...initial.defaults.dictionaries, data_dir: config.dictionaries.data_dir,
    } };
    error = notice = '';
  }

  function requestClose() {
    if (document.querySelector('[role="alertdialog"]')) return;
    if (dirty || editor || operation) confirmation = 'close';
    else void call('close', {});
  }

  function handleConfirmation(confirmed: boolean) {
    const action = confirmation;
    confirmation = null;
    if (!confirmed) return;
    if (action === 'close') void call('close', {});
    if (action === 'cancel-settings') {
      config = JSON.parse(saved) as Config;
      error = '';
      notice = 'Черновик настроек сброшен.';
    }
  }

  async function checkUpdates(id?: string) {
    if (checking !== null) return;
    checking = id ?? '*';
    try {
      for (const item of await call('check', id ? { id } : {})) {
        updates[item.source_id] = item;
      }
    } catch (reason) {
      if (!(reason instanceof BridgeError && reason.diagnostic.kind === 'cancelled')) error = message(reason);
    } finally {
      checking = null;
    }
  }

  async function runOperation<T>(
    label: string, task: { id: number; result: Promise<T> }, cancellable: boolean,
    success: (value: T) => string = () => 'Изменения применены.',
  ) {
    operation = { id: task.id, label, cancellable };
    progress = null;
    error = notice = '';
    try {
      notice = success(await task.result);
      await reloadSources();
    } catch (reason) {
      if (reason instanceof BridgeError && reason.diagnostic.kind === 'cancelled') notice = 'Операция отменена.';
      else error = message(reason);
    } finally {
      operation = progress = null;
      importReplacement = null;
    }
  }

  function sourceAction(action: SourceAction, id: string, replace = false) {
    if (operation) return;
    if (action === 'update') {
      void runOperation('Обновление словаря', start('update', { id, replace }), true, (value) => {
        updates[id] = value.check;
        if (value.check.error) throw new Error(value.check.error.message);
        if (!value.result) return 'Обновление недоступно.';
        delete updates[id];
        return 'Словарь обновлён.';
      });
      return;
    }
    const labels = {
      install: ['Установка словаря', 'Словарь установлен.'],
      verify: ['Проверка целостности', 'Целостность словаря подтверждена.'],
      rebuild: ['Восстановление словаря', 'Словарь восстановлен.'],
      removeSource: ['Удаление словаря', 'Словарь удалён.'],
    } as const;
    if (action === 'removeSource') delete updates[id];
    void runOperation(labels[action][0], start(action, { id }), action !== 'removeSource', () => labels[action][1]);
  }

  function openEditor(item?: EntryView, existing = Boolean(item)) {
    error = notice = '';
    editor = { initial: item, previous: existing ? item?.entry ?? null : null, returnTo: current };
    void tick().then(() => { if (content) content.scrollTop = 0; });
  }

  async function completeEditor(written: boolean) {
    const returnTo = editor?.returnTo ?? 'words';
    editor = null;
    navigate(returnTo);
    if (written) {
      notice = 'Запись сохранена.';
      if (returnTo === 'analysis' && analysisQuery) {
        try {
          const value = analysisQuery;
          const result = await call('analyze', { query: value });
          if (current === 'analysis' && analysisQuery === value) analysisResult = result;
        } catch (reason) {
          error = message(reason);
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

{#if initial && config}
  <div class="shell" data-ready="true">
    <header class="topbar">
      <div class="brand"><span class="mark"><Waves size={19} strokeWidth={2} /></span><strong>Anki Toolkit</strong></div>
      <label class="theme"><SunMoon size={17} aria-hidden="true" />
        <select aria-label="Тема оформления" bind:value={config.appearance.theme}>
          <option value="inherit">Как в Anki</option>
          <option value="light">Светлая</option>
          <option value="dark">Тёмная</option>
        </select>
      </label>
    </header>
    <div class="workspace">
      <nav aria-label="Разделы настроек">
        {#each pages as pageItem}
          <button class:active={current === pageItem.id} class="nav-button" class:about={pageItem.id === 'about'}
            aria-current={current === pageItem.id ? 'page' : undefined} aria-label={pageItem.title} title={pageItem.title}
            disabled={Boolean(editor) && current !== pageItem.id} onclick={() => navigate(pageItem.id)}>
            <pageItem.icon size={18} strokeWidth={1.8} /><span>{pageItem.title}</span>
          </button>
        {/each}
      </nav>
      <main bind:this={content} tabindex="-1">
        <div class="content">
          {#if error}<p class="notice error" role="alert">{error}</p>{/if}
          {#if notice}<p class="notice" role="status">{notice}</p>{/if}
          {#if operation}
            <div class="operation row-between" role="status">
              <div>
                <strong>{progress ? stages[progress.phase] : operation.label}</strong>
                {#if progress?.total !== null && progress?.total !== undefined && progress.total > 0}
                  <small>{progress.completed} / {progress.total} {units[progress.unit]}</small>
                  <progress value={progress.completed} max={progress.total} aria-label="Ход операции"></progress>
                {:else}<progress aria-label="Ход операции"></progress>{/if}
              </div>
              {#if operation.cancellable}
                <button class="button" onclick={() => operation && void call('cancel', { id: operation.id })}>Прервать</button>
              {/if}
            </div>
          {/if}
          {#if editor}<Editor initial={editor.initial} previous={editor.previous} onDone={(written) => void completeEditor(written)} />
          {:else if current === 'appearance'}<Appearance bind:config examples={initial.examples} />
          {:else if current === 'dictionaries'}
            <Dictionaries bind:config data={sourceData} {updates} busy={Boolean(operation)} {checking}
              onAction={sourceAction} onCheck={(id) => void checkUpdates(id)}
              onOrder={(order) => void runOperation('Изменение приоритета', start('priority', { order }), false)}
              onImport={(id) => void runOperation('Импорт словаря', start('import', id ? { id } : {}),
                true, (value) => value ? 'Словарь импортирован.' : 'Импорт отменён.')}
              onWords={() => navigate('words')} />
            {#if !sourceData && error}<button class="button" onclick={() => void reloadSources(true)}>Повторить</button>{/if}
          {:else if current === 'words'}<Words bind:query bind:page onEdit={openEditor} />
          {:else if current === 'analysis'}<AnalysisPanel bind:query={analysisQuery} bind:result={analysisResult} onEdit={openEditor} />
          {:else}
            <header class="section-header"><h1>О дополнении</h1></header>
            <div class="about-product">
              <span class="mark"><Waves size={24} /></span>
              <div><h2>Anki Toolkit</h2><p>Версия {initial.version}</p></div>
            </div>
            <p>Настройка тонального акцента японских слов и управление локальными словарями.</p>
            <p>Лицензия GNU AGPL v3 или более поздняя.</p>
            <a class="button" href="https://github.com/FlandreXXX/anki-toolkit" rel="noreferrer">GitHub <ExternalLink size={15} /></a>
            <details class="about-details"><summary>Среда и данные</summary>
              <dl><dt>Каталог словарей</dt><dd>{initial.directory}</dd></dl>
              <button class="button" onclick={async () => {
                try { await call('openDirectory', {}); } catch (reason) { error = message(reason); }
              }}>Открыть каталог</button>
            </details>
          {/if}
        </div>
      </main>
    </div>
    {#if !editor}
      <footer class="footer">
        <button class="button ghost" disabled={saving} onclick={reset}>По умолчанию</button>
        <span class="dirty-note" aria-live="polite">{dirty ? 'Есть несохранённые настройки' : ''}</span>
        <div class="actions">
          <button class="button" disabled={saving} onclick={() => dirty ? confirmation = 'cancel-settings' : requestClose()}>
            {dirty ? 'Отмена' : 'Закрыть'}
          </button>
          <button class="button primary" disabled={!dirty || !valid || saving} onclick={() => void save()}>Сохранить</button>
        </div>
      </footer>
    {/if}
  </div>
{:else}
  <div class="boot" role={error ? 'alert' : 'status'}>{error || 'Загружаем настройки…'}</div>
{/if}

{#if confirmation === 'close'}
  <Confirm title="Закрыть окно?" label="Закрыть"
    description={operation ? 'Выполняющаяся операция получит запрос на отмену. Несохранённые правки будут потеряны.'
      : 'Несохранённые правки будут потеряны.'} onAnswer={handleConfirmation} />
{:else if confirmation === 'cancel-settings'}
  <Confirm title="Отменить правки настроек?" label="Отменить правки"
    description="Будут восстановлены последние сохранённые настройки." onAnswer={handleConfirmation} />
{:else if importReplacement}
  <Confirm title="Заменить установленный словарь?" label="Заменить"
    description={`Файл заменит данные источника «${importReplacement}» после успешной проверки.`}
    onAnswer={(confirmed) => { importReplacement = null; void call('importDecision', { confirmed }); }} />
{/if}
