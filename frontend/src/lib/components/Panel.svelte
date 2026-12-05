<script lang="ts">
  import { cn } from '$lib/utils';
  import type { Snippet } from 'svelte';

  let {
    title,
    description,
    children,
    actions,
    class: className,
  }: {
    title?: string;
    description?: string;
    children?: Snippet;
    actions?: Snippet;
    class?: string;
  } = $props();
</script>

<section class={cn('bg-card border-border rounded-xl border', className)}>
  {#if title || description || actions}
    <header class="border-border flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3">
      <div class="min-w-0">
        {#if title}<h2 class="text-[15px] font-semibold">{title}</h2>{/if}
        {#if description}<p class="text-meta">{description}</p>{/if}
      </div>
      {#if actions}<div class="flex items-center gap-2">{@render actions()}</div>{/if}
    </header>
  {/if}
  <div class="min-w-0">
    {@render children?.()}
  </div>
</section>
