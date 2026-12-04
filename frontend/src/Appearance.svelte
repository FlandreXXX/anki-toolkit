<script lang="ts">
  import { SlidersHorizontal } from '@lucide/svelte';
  import { call, message, type Config, type EntryView, type Reading } from './bridge';
  import Graph from './Graph.svelte';

  let { config = $bindable(), examples }: { config: Config; examples: EntryView[] } = $props();
  let exampleIndex = $state(0);
  let custom = $state('');
  let response = $state<Reading | null>(null);
  let error = $state('');
  let waiting = $state(false);
  let request = 0;
  const colors = [
    { key: 'high_tone_color', label: 'Высокий тон' },
    { key: 'low_tone_color', label: 'Низкий тон' },
  ] as const;
  const sliders = [
    { key: 'outline_width', label: 'Толщина', max: 8, min: 0, step: 0.1, unit: 'px', factor: 1 },
    { key: 'corner_radius', label: 'Скругление', max: 24, min: 0, step: 0.1, unit: 'px', factor: 1 },
    { key: 'padding', label: 'Отступ', max: 32, min: 0, step: 0.1, unit: 'px', factor: 1 },
    { key: 'font_scale', label: 'Масштаб', max: 300, min: 50, step: 1, unit: '%', factor: 100 },
  ] as const;
  const selectedExample = $derived(examples[exampleIndex]);
  const contour = $derived(exampleIndex < 0
    ? response?.variants[response.selected ?? -1]?.contour : selectedExample?.contours[0]);
  const morae = $derived(exampleIndex < 0 ? response?.morae ?? [] : selectedExample?.morae ?? []);
  const term = $derived(exampleIndex < 0 ? response?.term : selectedExample?.entry.term);
  const colorValid = (value: string) => /^#[0-9a-f]{6}$/i.test(value);

  async function loadCustom() {
    const current = ++request;
    error = '';
    response = null;
    waiting = true;
    try {
      const result = await call('analyze', { query: custom });
      if (current !== request) return;
      response = result.readings.find((reading) => reading.selected !== null) ?? null;
      if (!response) error = result.diagnostic?.message
        ?? result.readings[0]?.diagnostic?.message ?? 'Для предпросмотра нужен найденный акцент.';
    } catch (reason) {
      if (current === request) error = message(reason);
    } finally {
      if (current === request) waiting = false;
    }
  }
</script>

<header class="section-header">
  <h1>Оформление</h1>
  <p>Настройте, как выглядит тональный акцент.</p>
</header>
<div class="setting-row module-row">
  <div class="setting-label"><SlidersHorizontal size={18} /><strong>Тональный акцент</strong></div>
  <label class="switch" aria-label="Тональный акцент"><input type="checkbox" bind:checked={config.pitch_accent.enabled}><span></span></label>
</div>
<section class="preview" aria-label="Предпросмотр">
  <div class="preview-toolbar">
    <strong>Предпросмотр</strong>
    <select aria-label="Пример предпросмотра" bind:value={exampleIndex}>
      {#each examples as example, index}
        <option value={index}>{example.entry.term} · {example.entry.reading}</option>
      {/each}
      <option value={-1}>Свой запрос</option>
    </select>
  </div>
  {#if exampleIndex < 0}
    <form class="inline-form" onsubmit={(event) => { event.preventDefault(); void loadCustom(); }}>
      <input aria-label="Запрос для предпросмотра" placeholder={'Например, {眉毛}'} bind:value={custom}>
      <button class="button" disabled={waiting}>Показать</button>
    </form>
  {/if}
  {#if term && contour}
    <div class="preview-sample" data-testid="appearance-preview">
      <Graph {morae} tones={contour.tones} following={contour.following_tone}
        appearance={config.display} enabled={config.pitch_accent.enabled} />
      <div class="sample-word" lang="ja">{term}</div>
    </div>
  {:else if error}
    <p class="notice error" role="alert">{error}</p>
  {:else if exampleIndex < 0}
    <p class="muted preview-empty">{waiting ? 'Ищем акцент…' : 'Введите запрос, чтобы увидеть его контур.'}</p>
  {/if}
</section>
<div class="appearance-controls">
  <div class="color-grid">
    {#each colors as color}
      <label class="color-field">
        <span>{color.label}</span>
        <span class="color-value">
          <input type="color" aria-label={`Выбрать цвет: ${color.label}`}
            value={colorValid(config.display[color.key]) ? config.display[color.key] : '#000000'}
            oninput={(event) => config.display[color.key] = event.currentTarget.value}>
          <input type="text" spellcheck="false" maxlength="7" bind:value={config.display[color.key]}
            aria-label={`HEX: ${color.label}`} aria-invalid={!colorValid(config.display[color.key])}>
        </span>
        {#if !colorValid(config.display[color.key])}<small class="error">Введите цвет в формате #RRGGBB.</small>{/if}
      </label>
    {/each}
  </div>
  {#each sliders as slider}
    {@const value = Number((config.display[slider.key] * slider.factor).toFixed(8))}
    <div class="slider-row">
      <label for={slider.key}>{slider.label}</label>
      <input id={slider.key} type="range" min={slider.min} max={slider.max} step={slider.step} {value}
        oninput={(event) => config.display[slider.key] = event.currentTarget.valueAsNumber / slider.factor}>
      <span class="number-field">
        <input aria-label={`${slider.label}, точное значение`} type="number" step="any"
          min={slider.min} max={slider.max} {value}
          oninput={(event) => config.display[slider.key] = event.currentTarget.valueAsNumber / slider.factor}>
        <span>{slider.unit}</span>
      </span>
    </div>
  {/each}
</div>
