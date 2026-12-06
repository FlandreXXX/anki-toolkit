<script lang="ts">
  import { call, message, type Config, type EntryView, type Reading, type Tone } from './bridge';
  import ColorField from '$lib/components/ColorField.svelte';
  import NumberControl from '$lib/components/NumberControl.svelte';
  import { displayRanges, type ContourStyle } from '$lib/pitch/contour';
  import PitchContour from '$lib/components/PitchContour.svelte';
  import { Button } from '$lib/components/ui/button/index.js';
  import { Input } from '$lib/components/ui/input/index.js';
  import * as Select from '$lib/components/ui/select/index.js';
  import { Switch } from '$lib/components/ui/switch/index.js';
  import { cn } from '$lib/utils';

  let { config = $bindable(), dictionaryRevision, contourStyle, choice = $bindable(), custom = $bindable() }: {
    config: Config; dictionaryRevision: number; contourStyle: ContourStyle; choice: string; custom: string;
  } = $props();

  type Sample = {
    id: string; term: string; reading: string; morae: string[];
    tones: readonly Tone[]; following: Tone | null; note: string;
  };

  /** Характерные контуры: крайние формы, короткие и длинные чтения, границы. */
  const samples: Sample[] = [
    { id: 'mayuge', term: '眉毛', reading: 'まゆげ', morae: ['ま', 'ゆ', 'げ'], tones: ['H', 'L', 'L'], following: 'L', note: 'Высокий → низкий, падение на первой море' },
    { id: 'hoshizora', term: '星空', reading: 'ほしぞら', morae: ['ほ', 'し', 'ぞ', 'ら'], tones: ['L', 'H', 'H', 'H'], following: null, note: 'Низкий → высокий, тон после слова неизвестен' },
    { id: 'fudan', term: '普段', reading: 'ふだん', morae: ['ふ', 'だ', 'ん'], tones: ['H', 'L', 'L'], following: 'L', note: 'Короткое чтение с падением' },
    { id: 'butsurigaku', term: '物理学', reading: 'ぶつりがく', morae: ['ぶ', 'つ', 'り', 'が', 'く'], tones: ['L', 'H', 'H', 'L', 'L'], following: 'L', note: 'Низкий → высокий → низкий' },
    { id: 'gense', term: '現世', reading: 'げんせ', morae: ['げ', 'ん', 'せ'], tones: ['H', 'L', 'L'], following: 'L', note: 'Включает отдельную мору ん' },
    { id: 'kuukou', term: '国際空港', reading: 'こくさいくうこう', morae: ['こ', 'く', 'さ', 'い', 'く', 'う', 'こ', 'う'], tones: ['L', 'H', 'H', 'H', 'H', 'H', 'L', 'L'], following: 'L', note: 'Длинное чтение из восьми мор' },
    { id: 'ki', term: '木', reading: 'き', morae: ['き'], tones: ['H'], following: 'L', note: 'Одна мора' },
  ];

  const lightContrast = { high: '#a23864', low: '#2759bd' };
  const presetsHigh = ['#f1a3bf', '#f06292', '#e05575', lightContrast.high, '#d9b9c7'];
  const presetsLow = ['#7fb4e8', '#42a5f5', '#5d8fd6', lightContrast.low, '#9aa7b8'];

  let response = $state<Reading | null>(null);
  let error = $state('');
  let waiting = $state(false);
  let composing = $state(false);
  let personal = $state<EntryView | null>(null);
  let personalError = $state('');
  let personalLoading = $state(false);
  let request = 0;

  $effect(() => {
    if (choice !== 'example') return;
    const revision = dictionaryRevision;
    let active = true;
    personal = null;
    personalError = '';
    personalLoading = true;
    const current = () => active && revision === dictionaryRevision;
    void call('personalExample', {}).then(
      (item) => { if (current()) personal = item; },
      (reason: unknown) => { if (current()) personalError = message(reason); },
    ).finally(() => { if (current()) personalLoading = false; });
    return () => { active = false; };
  });

  const sample = $derived(samples.find((item) => item.id === choice));
  const preview = $derived.by(() => {
    if (choice === 'custom') {
      const variant = response?.variants[response.selected ?? -1];
      return {
        term: response?.term ?? null,
        reading: response?.display_reading ?? null,
        morae: response?.morae ?? [],
        tones: (variant?.contour?.tones ?? []) as readonly (Tone | null)[],
        following: (variant?.contour?.following_tone ?? null) as Tone | null,
        note: null as string | null,
      };
    }
    if (choice === 'example') {
      const current = personal;
      const contour = current?.contours[0];
      return {
        term: current?.entry.term ?? null,
        reading: current?.entry.reading ?? null,
        morae: current?.morae ?? [],
        tones: (contour?.tones ?? []) as readonly (Tone | null)[],
        following: (contour?.following_tone ?? null) as Tone | null,
        note: 'Из моих слов' as string | null,
      };
    }
    return {
      term: sample?.term ?? null,
      reading: sample?.reading ?? null,
      morae: sample?.morae ?? [],
      tones: sample?.tones ?? [],
      following: sample?.following ?? null,
      note: sample?.note ?? null,
    };
  });

  const ready = $derived(preview.morae.length > 0);
  const hidden = $derived(
    !config.pitch_accent.enabled
      ? 'Модуль выключен: контур не рисуется, чтение остаётся.'
      : config.display.outline_width === 0
        ? 'Толщина линии 0: контур скрыт, чтение остаётся.'
        : null,
  );

  const options = $derived([
    ...samples.map((item) => ({ value: item.id, label: item.term })),
    { value: 'example', label: 'Из моих слов' },
    { value: 'custom', label: 'Свой запрос' },
  ]);

  function clearPreview() {
    request++;
    response = null;
    error = '';
    waiting = false;
  }

  async function load() {
    const query = custom.trim();
    if (!query || composing) return;
    clearPreview();
    const current = request;
    waiting = true;
    try {
      const result = await call('analyze', { query });
      if (current !== request) return;
      const found = result.readings.find((item) => item.selected !== null) ?? result.readings[0] ?? null;
      response = found;
      if (!found || !found.variants.some((variant) => variant.contour)) {
        error = result.diagnostic?.message ?? result.readings[0]?.diagnostic?.message
          ?? 'Для предпросмотра нужен найденный акцент.';
      }
    } catch (reason) {
      if (current === request) error = message(reason);
    } finally {
      if (current === request) waiting = false;
    }
  }
</script>

<div class="appearance-page grid gap-3">
  <header>
    <h1 class="text-[23px] leading-tight font-semibold tracking-[-0.025em]">Оформление</h1>
    <p class="text-meta mt-0.5">Настройте отображение японского тонального акцента.</p>
  </header>

  <div class="border-border flex items-center justify-between gap-4 border-b pb-2.5">
    <div class="min-w-0">
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-[14px] font-medium">Тональный акцент</span>
        <span class={cn('rounded-full px-1.5 py-0.5 text-[11px] font-medium',
          config.pitch_accent.enabled ? 'bg-selected text-primary' : 'bg-muted text-muted-foreground')}>
          {config.pitch_accent.enabled ? 'включён' : 'выключен'}
        </span>
      </div>
      <p class="text-meta mt-0.5">Показывать контур в предпросмотре и списке слов.</p>
    </div>
    <Switch aria-label="Тональный акцент" bind:checked={config.pitch_accent.enabled} />
  </div>

  <section class="preview border-border bg-card min-w-0 rounded-xl border" aria-label="Предпросмотр">
    <div class="preview-header border-border flex flex-wrap items-center justify-between gap-2 border-b px-4 py-1.5">
      <span class="text-muted-foreground text-[13px] font-medium">Предпросмотр</span>
      <Select.Root type="single" value={choice} onValueChange={(next) => { if (next && choice !== next) { choice = next; clearPreview(); } }}>
        <Select.Trigger class="h-8 w-[min(240px,56vw)] justify-between text-[13px]" aria-label="Пример предпросмотра">
          {options.find((item) => item.value === choice)?.label ?? 'Пример'}
        </Select.Trigger>
        <Select.Content>
          {#each options as option (option.value)}
            <Select.Item value={option.value} label={option.label}>{option.label}</Select.Item>
          {/each}
        </Select.Content>
      </Select.Root>
    </div>

    <div data-testid="appearance-preview" class="grid min-w-0 grid-cols-[minmax(0,1fr)] items-center gap-2 px-4 py-3 text-center">
      {#if choice === 'custom'}
        <form class="mx-auto flex w-full max-w-md gap-2" onsubmit={(event) => { event.preventDefault(); void load(); }}
          oncompositionstart={() => composing = true} oncompositionend={() => composing = false}>
          <Input class="min-w-0" aria-label="Запрос для предпросмотра" placeholder={'Например, {眉毛}'}
            lang="ja" bind:value={custom} oninput={clearPreview} />
          <Button type="submit" disabled={waiting || composing || !custom.trim()}>{waiting ? 'Ищем…' : 'Показать'}</Button>
        </form>
      {/if}
      {#if ready}
        <PitchContour
          morae={preview.morae}
          tones={preview.tones}
          following={preview.following}
          size="hero"
          style={contourStyle}
          enabled={config.pitch_accent.enabled}
          class="preview-reading"
          label={preview.reading ?? undefined}
        />
        {#if preview.term}<p class="wrap-anywhere text-[19px] text-muted-foreground" lang="ja">{preview.term}</p>{/if}
      {/if}
      {#if choice === 'example' && !ready}
        <p class="text-meta wrap-anywhere" role={personalError ? 'alert' : 'status'}>
          {personalError || (personalLoading ? 'Загружаем запись…' : 'В «Моих словах» пока нет записей.')}
        </p>
      {:else if error || waiting || !ready}
        <p class="text-meta wrap-anywhere" role={error ? 'alert' : 'status'}>
          {error || (waiting ? 'Ищем акцент…' : choice === 'custom'
            ? 'Введите запрос для предпросмотра.'
            : 'Для выбранного примера акцент недоступен.')}
        </p>
      {:else if hidden}
        <p class="text-meta">{hidden}</p>
      {:else if preview.note}
        <details class="text-meta mx-auto text-left">
          <summary class="cursor-pointer">{sample ? 'Демонстрационный контур' : 'Рисунок акцента'}</summary>
          <p>{preview.note}</p>
        </details>
      {/if}
    </div>
  </section>

  <div class="grid gap-x-6 gap-y-2 sm:grid-cols-2">
    <ColorField label="Высокий тон" bind:value={config.display.high_tone_color}
      presets={presetsHigh} contrast={lightContrast.high} />
    <ColorField label="Низкий тон" bind:value={config.display.low_tone_color}
      presets={presetsLow} contrast={lightContrast.low} />
  </div>

  <div class="border-border grid gap-0 rounded-xl border px-4 py-0.5">
    <div class="border-border setting-row flex items-center gap-4 border-b py-1.5">
      <span class="w-[128px] flex-none text-[13.5px] font-medium">Толщина линии</span>
      <NumberControl id="outline_width" label="Толщина" bind:value={config.display.outline_width}
        range={displayRanges.outline_width} step={0.1} unit="px" />
    </div>
    <div class="border-border setting-row flex items-center gap-4 border-b py-1.5">
      <span class="w-[128px] flex-none text-[13.5px] font-medium">Скругление</span>
      <NumberControl id="corner_radius" label="Скругление" bind:value={config.display.corner_radius}
        range={displayRanges.corner_radius} step={0.5} unit="px" />
    </div>
    <div class="border-border setting-row flex items-center gap-4 border-b py-1.5">
      <span class="w-[128px] flex-none text-[13.5px] font-medium">Отступ от текста</span>
      <NumberControl id="padding" label="Отступ" bind:value={config.display.padding}
        range={displayRanges.padding} step={0.5} unit="px" />
    </div>
    <div class="setting-row flex items-center gap-4 py-1.5">
      <span class="w-[128px] flex-none text-[13.5px] font-medium">Масштаб</span>
      <NumberControl id="font_scale" label="Масштаб" bind:value={config.display.font_scale}
        range={displayRanges.font_scale} step={0.01} unit="%" percent />
    </div>
  </div>

</div>

<style>
  :global(.preview-reading) {
    max-height: clamp(112px, 30vh, 214px);
  }

  :global(.preview-reading[data-scroll-y]) {
    --contour-overflow-y: auto;
  }

  @media (max-width: 560px) {
    .setting-row {
      gap: 8px;
    }

    .setting-row > span {
      width: 7em;
    }
  }

  @media (max-height: 580px) {
    .preview {
      position: sticky;
      top: 0;
      z-index: 2;
    }

    .preview-header,
    [data-testid='appearance-preview'] {
      padding-block: 4px;
    }

    .preview-header {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
    }

    .preview-header :global(button) {
      width: 100%;
      min-width: 0;
    }

    :global(.preview-reading) {
      max-height: clamp(72px, 21vh, 132px);
    }
  }
</style>
