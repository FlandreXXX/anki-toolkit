<script module lang="ts">
  import type { Batch as BatchResult } from './bridge';

  let report = $state<BatchResult>();
  let snapshot = $state('');
  let reportGeneration = $state(0);
</script>

<script lang="ts">
  import { onMount } from 'svelte';
  import { ChartNoAxesColumnIncreasing, ChevronDown, Plus, Pencil, Trash2 } from '@lucide/svelte';
  import { t } from '$lib/i18n';
  import { Button } from '$lib/components/ui/button/index.js';
  import { Input } from '$lib/components/ui/input/index.js';
  import { AlertDialog, AlertDialogContent, AlertDialogTitle, AlertDialogFooter, AlertDialogDescription } from '$lib/components/ui/alert-dialog/index.js';
  import { call, start, type Batch, message, type Config, type Collection, type Rule } from './bridge';
  import Resolution from './Resolution.svelte';
  import { frequencyQueue } from './frequencyQueue';
  import { review } from './review.svelte';
  import Manual from './Manual.svelte';

  let { config = $bindable(), busy, onInstall, dictionaryRevision, frequencyRevision, dirty, runOperation }: {
    dirty: boolean;
    runOperation: (label: string, task: { id: number; result: Promise<Batch> }, cancellable: boolean,
      success: (value: Batch) => null) => Promise<void>;
    config: Config; busy: boolean; onInstall: () => Promise<void>; dictionaryRevision: number;
    frequencyRevision: number;
  } = $props();
  let ready = $state<boolean>();
  let reviewing = $state(false);
  let confirming = $state(false);
  const current = $derived(JSON.stringify([config.frequency, dictionaryRevision]));
  const plan = $derived(snapshot === current && reportGeneration === frequencyRevision ? report : undefined);
  const queue = $derived(plan && frequencyQueue(plan, value => {
    if (value.id===report?.id) report=value;
  }));
  const counts = $derived((plan ?? report)?.counts ?? {});

  $effect(() => {
    if (report && reportGeneration !== frequencyRevision) {
      report = undefined;
      snapshot = '';
    }
  });

  function processNotes(fill: boolean) {
    if (blocked || (fill && !plan?.valid)) return;
    if (!fill && Object.keys(review.drafts).length) {
      if (!window.confirm(t('reviewDiscard'))) return;
      review.drafts={};
    }
    confirming = false;
    const task = fill && plan ? start('fill', { id: plan.id, confirmed: true }) : start('scan', {});
    report = undefined;
    snapshot = current;
    reportGeneration = frequencyRevision;
    void runOperation(fill ? t('fillNotes') : t('scanNotes'), task, true, value => {
      report = value;
      return null;
    });
  }

  let context = $state<Collection>();
  let error = $state('');
  let editing = $state(false);
  let index = $state(-1);
  let model = $state('');
  let source = $state('');
  let contextField = $state('');
  let targets = $state<string[]>([]);
  let advanced = $state(false);
  let fields = $state(true);
  let tag = $state(false);
  let prefix = $state('');
  const selected = $derived(context?.types.find(item => item.model === model));
  const rules = $derived(config.frequency.rules);
  const local = $derived(rules.filter(rule => rule.collection === context?.collection));
  const valid = $derived(selected && source && (fields || tag) && (!fields || targets.length)
    && (!fields || !targets.includes(contextField)) && (!tag || /^[^\s\p{C}:]+(?:::[^\s\p{C}:]+)*$/u.test(prefix)));
  const stale = (rule: Rule) => !context?.types.some(item => item.model === rule.model
    && item.schema === rule.schema && item.name === rule.name);
  const blocked = $derived(!ready || busy || dirty || !local.length || local.some(stale));
  const available = (id: string) => (index >= 0 && rules[index]?.model === id)
    || !local.some(rule => rule.model === id);

  async function refresh() {
    error = '';
    try { context = await call('noteTypes', {}); }
    catch (reason) { error = message(reason); }
  }
  onMount(() => { void refresh(); });

  async function edit(rule?: Rule) {
    await refresh();
    if (!context || error) return;
    index = rule ? rules.indexOf(rule) : -1;
    model = rule ? rule.model : '';
    source = rule && !stale(rule) ? rule.source : '';
    contextField = rule && !stale(rule) ? rule.context ?? '' : '';
    targets = rule && !stale(rule) ? [...rule.targets] : [];
    fields = !rule || rule.targets.length > 0;
    tag = rule?.prefix != null;
    prefix = rule?.prefix ?? t('frequency');
    advanced = tag;
    editing = true;
  }

  function apply() {
    if (!context || !selected || !valid) return;
    const rule = { collection: context.collection, model, name: selected.name, schema: selected.schema,
      source, targets: fields ? [...targets] : [], prefix: tag ? prefix : null, ...(contextField ? {context:contextField} : {}) };
    if (index < 0) rules.push(rule);
    else rules[index] = rule;
    editing = false;
  }
</script>

<div class="grid min-w-0 gap-4">
  <header>
    <h1 class="text-[22px] leading-tight font-semibold tracking-[-0.02em]">{t('tools')}</h1>
    <p class="text-meta mt-1">{t('toolsIntro')}</p>
  </header>
  <details open class="bg-card border-border min-w-0 rounded-xl border p-4">
    <summary class="flex cursor-pointer items-center gap-2 text-[16px] font-semibold">
      <ChartNoAxesColumnIncreasing class="text-muted-foreground" size={18}/>{t('freqTitle')}
      <ChevronDown class="ml-auto" size={16}/>
    </summary>
    <p class="text-meta mt-2">{t('freqIntro')}</p>
    <section class="border-border my-4 grid min-w-0 gap-3 border-y py-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h2 class="font-semibold">{t('noteTypes')}</h2>
        <Button size="sm" variant="outline" disabled={!context || busy} onclick={() => edit()}><Plus size={14}/>{t('addRule')}</Button>
      </div>
      {#if error}
        <p role="alert">{error} <Button size="sm" onclick={refresh}>{t('retry')}</Button></p>
      {:else if !context}<p class="text-meta">{t('loading')}</p>
      {:else if !local.length}<p class="text-meta">{t('emptyRules')}</p>{/if}
      {#each local as rule (rule.model)}
        <article class="bg-accent flex items-start justify-between gap-2 rounded-lg p-3 wrap-anywhere">
          <div class="grid min-w-0 gap-1">
            <strong>{rule.name}</strong>
            <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
              <dt class="text-meta">{t('sourceField')}</dt><dd>{rule.source}</dd>
              {#if rule.targets.length}
                <dt class="text-meta">{t('targetFields')}</dt>
                <dd>{#each rule.targets as field (field)}<div>{field}</div>{/each}</dd>
              {/if}
              {#if rule.context}<dt class="text-meta">{t('reviewField')}</dt><dd>{rule.context}</dd>{/if}
              {#if rule.prefix}<dt class="text-meta">{t('tag')}</dt><dd>{rule.prefix}::…</dd>{/if}
            </dl>
            {#if stale(rule)}<p class="text-destructive">{t('staleRule')}</p>{/if}
          </div>
          <div class="flex">
            <Button size="icon-sm" variant="ghost" aria-label={t('edit')} onclick={() => edit(rule)}><Pencil size={14}/></Button>
            <Button size="icon-sm" variant="ghost" aria-label={t('delete')} onclick={() => rules.splice(rules.indexOf(rule),1)}><Trash2 size={14}/></Button>
          </div>
        </article>
      {/each}
      <div>
        <label><input type="checkbox" aria-describedby="overwrite-help" bind:checked={config.frequency.overwrite}/> {t('overwriteValues')}</label>
        <p id="overwrite-help" class="text-meta mt-1">{t('overwriteHelp')}</p>
      </div>
      <div class="grid grid-cols-2 gap-2">
        <Button data-scan variant="outline" disabled={blocked} onclick={() => processNotes(false)}>{t('scanNotes')}</Button>
        <Button data-fill disabled={blocked || !plan?.valid} onclick={() => confirming = true}>{t('fillNotes')}</Button>
      </div>
      {#if dirty}<p class="text-meta">{t('saveFirst')}</p>{/if}
      {#if report}
        <div role="status" data-batch={report.state} class="grid gap-1">
          {#if report.state === 'failed'}<strong>{t('batchFailed')}</strong>
          {:else if report.state === 'cancelled'}<strong>{t('cancelled')}</strong>{/if}
          <p>{t('batchTotals', {total: counts.total ?? 0, ready: counts.ready ?? 0, written: counts.written ?? 0})}</p>
          <p class="text-meta">{t('batchSkipped', {same: counts.same ?? 0, protected: counts.protected ?? 0,
            manual: (counts.ambiguous ?? 0) + (counts.preliminary ?? 0), missing: (counts.missing ?? 0) + (counts.empty ?? 0) + (counts.invalid ?? 0),
            stale: counts.stale ?? 0, errors: counts.error ?? 0})}</p>
          {#if counts.unsafe}<p>{t('reviewRisk',{count:counts.unsafe})}</p>{/if}
        </div>
        {#if plan}
          <Button data-review variant="outline" disabled={blocked || !counts.review} onclick={()=>reviewing=true}>{t('reviewOpen',{count:counts.review ?? 0})}</Button>
        {/if}
      {/if}
    </section>
    {#key dictionaryRevision}<Manual bind:ready {busy} {onInstall}/>{/key}
  </details>
</div>

{#if reviewing && queue}
  <Resolution {queue} bind:drafts={review.drafts} close={()=>reviewing=false}/>
{/if}

<AlertDialog bind:open={confirming}>
  <AlertDialogContent class="bg-card gap-3 rounded-xl p-5">
    <AlertDialogTitle>{t('fillNotes')}</AlertDialogTitle>
    <AlertDialogDescription>{t('batchConfirm', {ready: counts.ready ?? 0,
      skipped: (counts.total ?? 0) - (counts.ready ?? 0), replacements: counts.replacements ?? 0})}</AlertDialogDescription>
    <AlertDialogFooter>
      <Button variant="outline" onclick={() => confirming = false}>{t('cancel')}</Button>
      <Button data-confirm-fill disabled={blocked || !plan?.valid} onclick={() => processNotes(true)}>{t('confirm')}</Button>
    </AlertDialogFooter>
  </AlertDialogContent>
</AlertDialog>

<AlertDialog bind:open={editing}>
  <AlertDialogContent class="bg-card gap-3 rounded-xl p-5">
    <AlertDialogTitle>{t('ruleHeading')}</AlertDialogTitle>
    <AlertDialogDescription class="sr-only">{t('saveRuleHint')}</AlertDialogDescription>
    <div class="grid min-h-0 grid-cols-[minmax(0,1fr)] gap-3 overflow-y-auto pr-1 wrap-anywhere">
      <label class="grid gap-1 font-medium">{t('noteType')}
        <select bind:value={model} onchange={() => {source = ''; contextField=''; targets = [];}}>
          <option value="">—</option>
          {#each context?.types ?? [] as item (item.model)}
            <option value={item.model} disabled={!available(item.model)}>{item.name}</option>
          {/each}
        </select>
      </label>
      <label class="grid gap-1 font-medium">{t('sourceField')}
        <select bind:value={source} disabled={!selected} onchange={(e) => targets = targets.filter(v => v !== e.currentTarget.value)}>
          <option value="">—</option>
          {#each selected?.fields ?? [] as field (field)}<option value={field}>{field}</option>{/each}
        </select>
        <small class="text-meta font-normal">{t('ruleHint')}</small>
      </label>
      <label class="grid gap-1 font-medium">{t('reviewField')}
        <select bind:value={contextField} disabled={!selected}>
          <option value="">—</option>
          {#each selected?.fields ?? [] as field (field)}
            <option value={field} disabled={fields && targets.includes(field)}>{field}</option>
          {/each}
        </select>
      </label>
      <label class="border-border border-t pt-3"><input type="checkbox" bind:checked={advanced} onchange={(e) => { if (!e.currentTarget.checked) { fields = true; tag = false; } }}/> {t('advancedRule')}</label>
      {#if advanced}<label><input type="checkbox" bind:checked={fields}/> {t('writeFields')}</label>{/if}
      {#if fields && selected}
        <fieldset class="bg-accent grid min-w-0 gap-2 rounded-lg p-3">
          <legend class="text-meta">{t('targetFields')}</legend>
          {#each selected?.fields ?? [] as field (field)}
            <label class="rounded-md px-2 py-1 has-disabled:bg-muted has-disabled:text-muted-foreground has-disabled:cursor-not-allowed"><input type="checkbox" disabled={source === field || contextField === field} value={field} bind:group={targets}/> {field}{#if source === field} · {t('sourceField')}{/if}</label>
          {/each}
        </fieldset>
      {/if}
      {#if advanced}
        <label><input type="checkbox" bind:checked={tag}/> {t('writeTag')}</label>
        {#if tag}<label class="grid gap-1">{t('tagPrefix')}<Input bind:value={prefix}/></label>{/if}
      {/if}
      {#if valid}
        <div class="border-border grid gap-1 border-t pt-3">
          <p class="text-meta">{t('exampleScore')}</p>
          {#if fields}{#each targets as field (field)}<p class="flex justify-between gap-2">{field}<strong>78</strong></p>{/each}{/if}
          {#if tag}<p class="flex justify-between gap-2">{t('tag')}<strong>{prefix}::78</strong></p>{/if}
        </div>
      {:else if source}<p class="text-meta">{t('saveRuleHint')}</p>{/if}
    </div>
    <AlertDialogFooter>
      <Button variant="outline" onclick={() => editing = false}>{t('cancel')}</Button>
      <Button disabled={!valid} onclick={apply}>{t('save')}</Button>
    </AlertDialogFooter>
  </AlertDialogContent>
</AlertDialog>

<style>
  select { min-width: 0; width: 100%; background: var(--accent); border: 1px solid var(--input); border-radius: 7px; padding: 8px; }
  input { accent-color: var(--primary); vertical-align: middle; margin-right: 5px; }
  details[open] > summary :global(svg:last-child) { transform: rotate(180deg); }
</style>
