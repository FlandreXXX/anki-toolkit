<script lang="ts">
  /** Числовой контрол: ползунок и точный ввод с единицей в одной строке. */
  import { Slider } from '$lib/components/ui/slider/index.js';

  let {
    id,
    label,
    value = $bindable(),
    min,
    max,
    step,
    unit,
  }: {
    id: string;
    label: string;
    value: number;
    min: number;
    max: number;
    step: number;
    unit: string;
  } = $props();

  const clamped = (input: number) => Math.min(max, Math.max(min, input));
</script>

<div class="flex min-w-0 flex-1 items-center gap-3">
  <div class="min-w-0 flex-1 py-2">
    <Slider
      {id}
      aria-label={label}
      type="single"
      {min}
      {max}
      step={Math.max(step, 0.01)}
      value={clamped(value)}
      onValueChange={(next) => { value = clamped(next); }}
    />
  </div>
  <label class="border-input bg-background focus-within:ring-ring/40 flex h-9 flex-none items-center rounded-lg border px-2 focus-within:ring-2">
    <span class="sr-only">{label}, точное значение</span>
    <input
      class="w-14 border-0 bg-transparent p-0 text-right text-[13px] tabular-nums outline-none"
      aria-label={`${label}, точное значение`}
      type="number"
      {min}
      {max}
      step="any"
      value={Number(value.toFixed(3))}
      oninput={(event) => {
        const next = event.currentTarget.valueAsNumber;
        if (Number.isFinite(next)) value = clamped(next);
      }}
    />
    <span class="text-meta flex-none pl-0.5">{unit}</span>
  </label>
</div>

<style>
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }

  input[type='number']::-webkit-inner-spin-button,
  input[type='number']::-webkit-outer-spin-button {
    appearance: none;
    margin: 0;
  }
</style>
