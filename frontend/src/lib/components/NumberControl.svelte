<script lang="ts">
  import { t } from '$lib/i18n';
  /** Ползунок и поле точного ввода с единицей измерения. */
  import { Slider } from '$lib/components/ui/slider/index.js';

  let {
    id,
    label,
    value = $bindable(),
    range,
    step,
    unit,
    percent = false,
  }: {
    id: string;
    label: string;
    value: number;
    range: readonly [number, number];
    step: number;
    unit: string;
    percent?: boolean;
  } = $props();

  const display = (number: number) => percent ? Number(`${number}e2`) : number;
  const low = $derived(display(range[0]));
  const high = $derived(display(range[1]));
  const shown = $derived(display(value));
  // Bits UI привязывает бегунок к шагу. Поле и черновик сохраняют дробь целиком.
  const ticks = $derived(1 / display(step));
  const sliderValue = $derived(Math.round(shown * ticks) / ticks);
  let invalid = $state(false);

  function setValue(next: number) {
    value = percent ? Number(`${next}e-2`) : next;
  }
</script>

<div class="relative flex min-w-0 flex-1 items-center gap-3">
  <div class="min-w-0 flex-1 py-2">
    <Slider
      {id}
      aria-label={label}
      type="single"
      min={low}
      max={high}
      step={display(step)}
      value={sliderValue}
      onValueChange={(next) => {
        if (next !== sliderValue) {
          invalid = false;
          setValue(next);
        }
      }}
    />
  </div>
  <label class={['number-control bg-background focus-within:ring-ring/40 flex h-9 flex-none items-center rounded-lg border px-2 focus-within:ring-2', invalid ? 'border-destructive' : 'border-input']}>
    <span class="sr-only">{t('exact', { label })}</span>
    <input
      class="w-16 border-0 bg-transparent p-0 text-right text-[13px] tabular-nums outline-none"
      aria-label={t('exact', { label })}
      type="number"
      min={low}
      max={high}
      step="any"
      value={shown}
      aria-invalid={invalid}
      aria-describedby={invalid ? `${id}-input-error` : undefined}
      oninput={(event) => {
        const next = event.currentTarget.valueAsNumber;
        invalid = !Number.isFinite(next) || next < low || next > high;
        if (!invalid) setValue(next);
      }}
      onblur={(event) => {
        if (invalid) event.currentTarget.value = String(shown);
        invalid = false;
      }}
    />
    <span class="text-meta flex-none pl-0.5">{unit}</span>
  </label>
  {#if invalid}
    <p id={`${id}-input-error`} class="bg-popover text-destructive border-border absolute right-0 bottom-full z-10 rounded border px-2 py-1 text-[12px]" role="status">
      {t('range', { low, high })}
    </p>
  {/if}
</div>

<style>
  input[type='number']::-webkit-inner-spin-button,
  input[type='number']::-webkit-outer-spin-button {
    appearance: none;
    margin: 0;
  }
</style>
