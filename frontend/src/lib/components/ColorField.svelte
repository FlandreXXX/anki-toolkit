<script lang="ts">
  /** Готовые цвета, произвольный цвет и ввод HEX. */
  import { Input } from '$lib/components/ui/input/index.js';
  import { cn, validHex } from '$lib/utils';

  let {
    label,
    value = $bindable(),
    presets,
    contrast,
  }: {
    label: string;
    value: string;
    presets: readonly string[];
    contrast: string;
  } = $props();

  const valid = $derived(validHex(value));
  const safe = $derived(valid ? value : '#000000');
  const selected = $derived(valid && presets.some((item) => item.toLowerCase() === value.toLowerCase()));
</script>

<div class="grid gap-2">
  <span class="text-[13.5px] font-medium">{label}</span>
  <div class="flex flex-wrap items-center gap-1.5">
    {#each presets as preset (preset)}
      <button
        type="button"
        class={cn(
          'size-7 rounded-lg border-2 transition-transform outline-offset-2 hover:scale-105 focus-visible:outline-2 focus-visible:outline-ring',
          preset.toLowerCase() === value.toLowerCase()
            ? 'border-foreground' : 'border-transparent',
        )}
        style:background={preset}
        aria-label={`${label}: ${preset}`}
        title={preset === contrast ? 'Контрастный цвет для светлого фона' : undefined}
        aria-pressed={preset.toLowerCase() === value.toLowerCase()}
        onclick={() => { value = preset; }}
      ></button>
    {/each}
    <label
      class={cn(
        'border-border relative grid size-7 cursor-pointer place-items-center overflow-hidden rounded-lg border-2 border-dashed outline-offset-2 focus-within:outline-2 focus-within:outline-ring',
        selected && 'opacity-60',
      )}
      title="Произвольный цвет"
    >
      <span class="sr-only">{label}: произвольный цвет</span>
      <span class="from-primary to-muted-foreground size-3 rounded-full bg-gradient-to-br"></span>
      <input
        class="absolute inset-0 cursor-pointer opacity-0"
        type="color"
        aria-label={`${label}: выбрать произвольный цвет`}
        value={safe}
        oninput={(event) => { value = event.currentTarget.value; }}
      />
    </label>
    <Input
      class="h-7 w-[86px] flex-none font-mono text-[12px]"
      spellcheck="false"
      aria-label={`HEX: ${label}`}
      aria-invalid={!valid}
      value={value}
      oninput={(event) => {
        const next = event.currentTarget.value;
        value = validHex(next) ? next.toLowerCase() : next;
      }}
    />
  </div>
  {#if !valid}<p class="text-[12px] text-destructive">Введите цвет в формате #RRGGBB.</p>{/if}
</div>
