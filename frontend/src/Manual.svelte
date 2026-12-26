<script lang="ts">
  import { onMount, tick } from 'svelte';
  import { Search } from '@lucide/svelte';
  import { Button } from '$lib/components/ui/button/index.js';
  import { Input } from '$lib/components/ui/input/index.js';
  import { t } from '$lib/i18n';
  import { BridgeError, call, start, message, type Frequency, type Identity } from './bridge';

  let { busy, onInstall, ready = $bindable() }: { ready?: boolean; busy: boolean; onInstall: () => Promise<void> } = $props();

  let componentError = $state(false);
  let error = $state('');
  let text = $state('');
  let unit = $state('auto');
  let explicitUnit = 'auto';
  let reading = $state('');
  let pos = $state('');
  let sublemma = $state('');
  let chosenLemma = $state('');
  let composing = $state(false);
  let refine = $state(false);
  let exactSublemma = false;
  let pending = $state(0);
  let result = $state<Frequency>();
  const score = $derived(result?.score ?? result?.preliminary);
  const statuses: Record<string, string> = {
    complete: t('freqComplete'), personal: t('personal'), preliminary: t('freqPreliminary'),
    unavailable: t('freqMissing'), incomplete: t('freqIncomplete'), not_listed: t('freqNotListed'),
    ambiguous: t('freqAmbiguous'), unresolved: t('freqUnresolved'), unconfirmed: t('freqUnconfirmed'),
    insufficient: t('freqInsufficient')
  };

  function sourceName(id: string) {
    return id === 'bccwj-suw' ? 'BCCWJ' : id === 'cejc-suw' ? 'CEJC' : id;
  }

  function explanation(row: Frequency['evidence'][number]) {
    const source = sourceName(row.source);
    if (row.status === 'unavailable') return t('freqUnavailableSource', { source });
    if (row.status === 'not_listed') return t('freqAbsentLemma', { source });
    return t('freqNoTotal', { source });
  }

  onMount(() => {
    call('morphology', {}).then(value => ready = value).catch(reason => { componentError = true; error = message(reason); });
    return cancel;
  });

  function cancel() {
    const id = pending;
    pending = 0;
    result = undefined;
    componentError = false;
    error = '';
    if (id) void call('cancel', { id }).catch(reason => error = message(reason));
  }

  async function check() {
    if (composing || pending || busy || !text.trim()) return;
    cancel();
    const filter = (value: string) => unit === 'expression' ? null : value.trim() || null;
    const lemma = filter(chosenLemma);
    const task = start('frequency', { text: text.trim(), unit, reading: filter(reading), pos: filter(pos), sublemma: filter(sublemma),
      ...(lemma ? { lemma } : {}),
      ...(exactSublemma && unit !== 'expression' ? { exact_sublemma: true } : {}) });
    pending = task.id;
    try {
      const answer = await task.result;
      if (pending === task.id) {
        result = answer;
        await tick();
        document.querySelector('[data-frequency]')?.scrollIntoView({ block: 'nearest' });
      }
    } catch (reason) {
      if (pending === task.id) {
        error = message(reason);
        componentError = reason instanceof BridgeError && reason.diagnostic.location === 'sudachi';
      }
    } finally {
      if (pending === task.id) pending = 0;
    }
  }

  function choose(candidate: Identity) {
    reading = candidate.reading ?? '';
    pos = candidate.pos ?? '';
    sublemma = candidate.sublemma ?? '';
    chosenLemma = candidate.lemma;
    exactSublemma = candidate.sublemma === null;
    unit = candidate.unit;
    refine = true;
    void check();
  }

  function clearCandidate() {
    chosenLemma = '';
    exactSublemma = false;
  }

  function change() {
    unit = explicitUnit;
    clearCandidate();
    if (reading || pos || sublemma) {
      reading = '';
      pos = '';
      sublemma = '';
    }
    cancel();
  }
</script>

<section class="grid min-w-0 gap-3">
  <h2 class="font-semibold">{t('manualCheck')}</h2>
  {#if ready === undefined && !error}<p class="text-meta">{t('loading')}</p>{/if}
  {#if ready === false || componentError}
    <p class="text-meta">{t('morphInfo')}</p>
    <Button class="w-fit" size="sm" variant="outline" disabled={busy} onclick={onInstall}>{t('morphInstall')}</Button>
  {/if}
  {#if ready}
    <form class="grid min-w-0 gap-2" oninput={cancel} onsubmit={(e) => {e.preventDefault(); void check();}}
      oncompositionstart={() => composing = true} oncompositionend={() => composing = false}>
      <div class="flex min-w-0 gap-2">
        <Input lang="ja" bind:value={text} placeholder={t('freqPrompt')} aria-label={t('freqPrompt')}
          maxlength={512} oninput={change}/>
        {#if pending}<Button type="button" variant="outline" onclick={cancel}>{t('cancel')}</Button>
        {:else}<Button type="submit" variant="outline" disabled={busy || !text.trim() || composing}><Search size={14}/>{t('check')}</Button>{/if}
      </div>
      <details bind:open={refine}>
        <summary class="text-meta cursor-pointer">{t('refine')}</summary>
        <div class="mt-2 grid min-w-0 gap-2 sm:grid-cols-2">
          <label class="grid gap-1">{t('unitType')}
            <select class="border-input bg-muted h-9 min-w-0 rounded-md border px-2" bind:value={unit} onchange={(event) => { explicitUnit = event.currentTarget.value; clearCandidate(); }}>
              <option value="auto">{t('auto')}</option><option value="word">{t('wordUnit')}</option><option value="expression">{t('exprUnit')}</option>
            </select>
          </label>
          {#if unit !== 'expression'}
            <label>{t('reading')}<Input bind:value={reading} lang="ja" oninput={clearCandidate}/></label>
            <label>{t('partOfSpeech')}<Input bind:value={pos} oninput={clearCandidate}/></label>
            <label>{t('sublemma')}<Input bind:value={sublemma} lang="ja" oninput={clearCandidate}/></label>
          {/if}
        </div>
      </details>
    </form>
  {/if}
  {#if error}<p role="alert" class="notice error">{error}</p>{/if}
  {#if pending}<progress class="w-full" aria-label={t('progress')}></progress>{/if}
  {#if pending}<p role="status" class="text-meta">{t('checking')}</p>{/if}
  {#if result}
    {@const gaps = result.evidence.filter(row => row.status !== 'match')}
    <article role="status" data-frequency={result.status} class="bg-background grid min-w-0 gap-2 rounded-lg p-4 wrap-anywhere">
      {#if score != null}
        <p class={['w-fit rounded-md px-2 py-1 text-[13px] font-semibold', result.status === 'preliminary' ? 'bg-primary text-primary-foreground' : 'bg-accent']}>{statuses[result.status]}</p>
      {/if}
      <div class="flex items-start justify-between gap-3">
        <div>
          <strong lang="ja" class="text-[21px]">{result.identity?.lemma ?? result.normalized}</strong>
          {#if result.identity || result.unit === 'expression' && result.status !== 'unresolved'}
            <p class="text-meta">{[result.identity?.reading, t(result.unit === 'expression' ? 'exprUnit' : 'wordUnit')].filter(Boolean).join(' · ')}</p>
          {/if}
        </div>
        {#if score != null}
          <div data-score class="shrink-0 text-right">
            <strong class={['text-[30px] leading-none tabular-nums', result.status === 'complete' && 'text-success']}>{score}</strong>
            <span class="text-meta"> / 100</span>
          </div>
        {/if}
      </div>
      {#if score != null}
        <div class="bg-accent h-2 overflow-hidden rounded-full"><div class={['h-full rounded-full', result.status === 'complete' ? 'bg-success' : 'bg-primary']} style:width={score + '%'}></div></div>
        <div class="text-meta flex flex-wrap justify-between gap-1">
          <span class={[score < 35 && 'text-foreground font-bold']}>{t('freqRare')}</span>
          {#if score >= 35 && score < 70}<strong class="text-foreground">{t('freqMedium')}</strong>{/if}
          <span class={[score >= 70 && 'text-foreground font-bold']}>{t('freqCommon')}</span>
        </div>
      {/if}
      {#if (result.status === 'incomplete' || result.status === 'preliminary') && gaps.length}
        {#each gaps as row (row.source)}<p>{explanation(row)}</p>{/each}
      {:else if score == null}
        <p>{statuses[result.status] ?? t('freqUnresolved')}</p>
      {/if}
      {#if result.status === 'ambiguous'}
        {#each result.candidates as candidate (JSON.stringify(candidate))}
          <Button class="h-auto min-h-11 flex-wrap justify-start gap-x-3 gap-y-1 py-2 text-left whitespace-normal" variant="outline" disabled={busy} onclick={() => choose(candidate)}>
            <span lang="ja">{candidate.lemma} · <b class="text-[16px]">{candidate.reading}</b></span>
            {#if candidate.pos || candidate.sublemma}<span class="text-meta" lang="ja">· {[candidate.pos, candidate.sublemma].filter(Boolean).join(' · ')}</span>{/if}
            <span class="text-meta">· {t(candidate.unit === 'expression' ? 'exprUnit' : 'wordUnit')}</span>
          </Button>
        {/each}
      {/if}
      <details class="text-meta">
        <summary class="cursor-pointer">{t('details')}</summary>
        {#if result.identity?.pos || result.identity?.sublemma}
          <p lang="ja">{[result.identity.pos, result.identity.sublemma].filter(Boolean).join(' · ')}</p>
        {/if}
        <p>{result.normalized} · {result.reference === 'user' ? t('personal') : result.reference === 'bccwj-cejc' ? result.profile.version : result.reference === 'tatoeba-sudachi-a' ? 'Tatoeba · Sudachi A' : sourceName(result.reference)}</p>
        {#each result.evidence as row (row.source)}
          <p>{row.source} · {row.count ?? '—'} / {row.tokens ?? '—'}</p>
        {/each}
        {#each Object.entries(result.revisions) as [id, revision] (id)}
          <p>{id} · {revision[0]}</p>
        {/each}
      </details>
    </article>
  {/if}
</section>
