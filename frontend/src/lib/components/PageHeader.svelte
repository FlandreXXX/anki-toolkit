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
    title: string;
    description?: string;
    children?: Snippet;
    actions?: Snippet;
    class?: string;
  } = $props();
</script>

<header class={cn('flex flex-wrap items-start justify-between gap-3', className)}>
  <div class="min-w-0">
    <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">{title}</h1>
    {#if description}<p class="text-meta mt-1">{description}</p>{/if}
  </div>
  {#if actions}<div class="flex flex-wrap items-center gap-2">{@render actions()}</div>{/if}
</header>
