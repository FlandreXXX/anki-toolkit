<script lang="ts">
  import { onMount, onDestroy, tick } from 'svelte';
  import { AudioLines, FileOutput, Search } from '@lucide/svelte';
  import { Button } from '$lib/components/ui/button';
  import { t } from '$lib/i18n';
  import { call, message, start, type AudioResult, type BulkAction, type BulkResult, type Deck, type Progress } from './bridge';

  let { working = $bindable(), disabled, dirty, cache, refresh }: {
    working:boolean; disabled:boolean; dirty:boolean; cache:AudioResult['cache']; refresh:()=>void;
  } = $props();
  let decks = $state<Deck[]>();
  let deck = $state('');
  let target = $state('');
  let mode = $state('all');
  let panel: HTMLElement;
  let generationPanel: HTMLElement;
  let opened = $state(false);
  let replace = $state(false);
  let scan = $state<BulkResult>();
  let preview = $state<BulkResult>();
  let generated = $state<BulkResult>();
  let exported = $state<BulkResult>();
  let error = $state('');
  let copying = $state(false);
  let progress = $state<Progress & Partial<BulkResult>>();
  let locked = $derived(disabled || working || dirty || !decks);
  let ready = $derived(preview && !preview.errors ? preview : undefined);
  let job = 0;
  let disposed = false;

  function reset() {
    scan = preview = generated = exported = undefined;
    error = '';
  }
  $effect(() => {
    if (cache || dirty) {
      scan = preview = undefined;
    }
  });
  onMount(() => {
    window.addEventListener('anki-toolkit:progress', update);
    void call('decks',{}).then(result => decks = result.decks).catch(e => error = message(e));
    return () => window.removeEventListener('anki-toolkit:progress', update);
  });
  function stop() {
    if (job) void call('cancel',{id:job}).catch(e => error = message(e));
  }
  onDestroy(() => { disposed = true; stop(); });
  function update(event: Event) {
    const item = (event as CustomEvent<Progress>).detail;
    if (item.id === job) progress = item;
  }
  async function run(operation: BulkAction) {
    if (locked) return;
    copying = operation === 'preview' || operation === 'export';
    const token = (copying ? preview : scan)?.token ?? '';
    working = true;
    progress = undefined;
    reset();
    const task = start('bulkAudio',{operation, deck:copying ? target : deck,
      mode:copying ? 'all' : mode, replace:copying && replace, token});
    job = task.id;
    void tick().then(() => {
      if (!disposed && job === task.id) (copying ? panel : generationPanel).scrollIntoView({block:'nearest'});
    });
    try {
      const result = await task.result;
      if (disposed) return;
      if (operation === 'scan') scan = result;
      if (operation === 'preview') preview = result;
      if (operation === 'generate') generated = result;
      if (operation === 'export') exported = result;
      await tick();
      if (!disposed) (copying ? panel : generationPanel).scrollIntoView({block:'end'});
    } catch (reason) {
      error = message(reason);
    } finally {
      working = false;
      job = 0;
      if (!disposed && operation === 'generate') refresh();
    }
  }
</script>



{#snippet options()}
  <option value="">{t('bulkDeck')}</option>
  {#each decks ?? [] as item (item.id)}<option value={item.id}>{item.name}</option>{/each}
{/snippet}

{#snippet status(result?: BulkResult)}
  {#if result?.skipped}<p>{t('bulkSkipped',{skipped:result.skipped})}</p>{/if}
  {#if result?.error}<p class="wrap-anywhere text-destructive">{result.error.message}</p>{/if}
  {#if result?.cancelled}<p>{t('cancelled')}</p>{/if}
{/snippet}

{#snippet activity(isExport:boolean)}
  {#if copying === isExport && error}<p role="alert" class="wrap-anywhere text-destructive" data-bulk-error>{error}</p>{/if}
  {#if working && copying === isExport}
    <div class="row" data-bulk-progress>
      <span role="status">{t(progress?.phase === 'fill' ? isExport ? 'bulkExport' : 'bulkWorking' : 'bulkChecking')}
        {#if progress?.total} · {progress.completed} / {progress.total}{/if}</span>
      <progress class="h-2 min-w-24 flex-1 overflow-hidden rounded-full accent-primary" aria-label={t('progress')} max={progress?.total || 1} value={progress?.completed}></progress>
      <Button size="sm" variant="outline" onclick={stop}>{t('spStop')}</Button>
      {#if !isExport && progress?.generated !== undefined}
        <small class="basis-full">{t('bulkDone',{ready:progress.ready ?? 0,generated:progress.generated,source:progress.source ?? 0,
          errors:progress.errors ?? 0,left:(progress.total ?? 0)-progress.completed+(progress.errors ?? 0)})}</small>
      {/if}
    </div>
  {/if}
{/snippet}

<section data-bulk bind:this={generationPanel}>
  <h2>{t('bulkTitle')}</h2>
  <div class="fields">
    <label>{t('chooseDeck')}
      <select title={decks?.find(d=>d.id===deck)?.name} disabled={working} bind:value={deck} onchange={reset}>{@render options()}</select>
    </label>
    <label>{t('bulkType')}
      <select disabled={working} bind:value={mode} onchange={reset}>
        <option value="all">{t('bulkAll')}</option>
        <option value="word">{t('spWord')}</option>
        <option value="sentence">{t('spSentence')}</option>
      </select>
    </label>
  </div>
  {#if dirty}<p class="text-meta">{t('bulkSave')}</p>{/if}
  <div class="row">
    <Button size="sm" variant="outline" disabled={locked} data-bulk-scan onclick={() => run('scan')}><Search/>{t('scanNotes')}</Button>
    <Button size="sm" disabled={locked || !scan?.missing} data-generate onclick={() => run('generate')}><AudioLines/>{t('bulkGenerate')}</Button>
  </div>
  {@render activity(false)}
  {#if scan || generated}
    <div role="status" data-bulk-summary>
      {#if scan}<p>{t('bulkScan',{found:scan.found,unique:scan.unique,ready:scan.ready,missing:scan.missing})}</p>{/if}
      {#if generated}
        <p>{t('bulkDone',{ready:generated.ready+generated.hit,generated:generated.generated,source:generated.source,
          errors:generated.errors,left:generated.missing-generated.generated-generated.source-generated.hit})}</p>
      {/if}
      {@render status(scan ?? generated)}
    </div>
  {/if}
</section>
<section data-export bind:this={panel}>
  <h2>{t('bulkExport')}</h2>
  <Button size="sm" variant="outline" aria-expanded={opened} disabled={working} data-setup onclick={async () => { opened = !opened; replace = false; reset(); await tick(); panel.scrollIntoView({block:'nearest'}); }}><FileOutput/>{t('bulkSetup')}</Button>
  {#if opened}
    <div class="grid min-w-0 gap-3 rounded-lg border border-primary bg-background p-3">
      <div class="fields">
        <label>{t('chooseDeck')}
          <select disabled={working} title={decks?.find(d=>d.id===target)?.name} bind:value={target} onchange={reset}>{@render options()}</select>
        </label>
      </div>
      <label class="flex items-center gap-2"><input class="accent-primary size-4" type="checkbox" disabled={working} bind:checked={replace} onchange={reset}/>{t('bulkReplace')}</label>
      {#if preview || exported}
        {const result = $derived(preview ?? exported!)}
        <div role="status" data-export-summary>
          {#if preview}
            <p>{t('bulkFiles',{files:result.files,existing:result.existing,missing:result.missing})}</p>
            {#if !result.errors}
              {#if result.notes}<p>{t('bulkLinks',{notes:result.notes})}</p>
              {:else if result.files}<p>{t('bulkUnused')}</p>{/if}
            {/if}
          {:else}
            <p>{t('bulkCopied',{copied:result.copied,files:result.files,changed:result.changed})}</p>
          {/if}
          {#if result.missing}<p>{t('bulkMissing')}</p>{/if}
          {#if !result.errors && result.ambiguous}<p>{t('bulkUnsafe',{ambiguous:result.ambiguous})}</p>{/if}
          {@render status(result)}
        </div>
      {/if}
      {@render activity(true)}
      <div class="row">
        <Button size="sm" disabled={locked || (!!ready && ready.files === ready.existing && !ready.notes)} data-copy onclick={() => run(ready ? 'export' : 'preview')}>{t(ready ? 'confirm' : 'bulkCopy')}</Button>
        <Button size="sm" variant="outline" disabled={working} onclick={() => { opened = replace = false; reset(); }}>{t('cancel')}</Button>
      </div>
    </div>
  {/if}
</section>
