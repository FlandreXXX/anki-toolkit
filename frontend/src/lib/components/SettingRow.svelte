<script lang="ts">
  /** Строка настройки: подпись, текущее значение и контрол в общей сетке. */
  import { cn } from '$lib/utils';
  import type { Snippet } from 'svelte';

  let {
    label,
    for: target,
    value,
    hint,
    children,
    class: className,
  }: {
    label: string;
    for?: string;
    value?: Snippet;
    hint?: string;
    children: Snippet;
    class?: string;
  } = $props();
</script>

<div class={cn('grid gap-x-4 gap-y-2', className)}>
  <div class="flex items-baseline justify-between gap-3">
    <label class="text-[13.5px] font-medium" for={target}>{label}</label>
    {#if value}<div class="text-meta tabular-nums">{@render value()}</div>{/if}
  </div>
  {@render children()}
  {#if hint}<p class="text-meta">{hint}</p>{/if}
</div>
