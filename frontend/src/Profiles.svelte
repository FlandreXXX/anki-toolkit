<script lang="ts">
  import { Button } from '$lib/components/ui/button';
  import { Copy, Pencil, RotateCcw, Trash2 } from '@lucide/svelte';
  import { t } from '$lib/i18n';
  import type { Config, Profile, Voice } from './bridge';
  import { profileModel, profileVoice } from './audio-models';
  import { validProfile } from './audio-validation';
  import Confirm from './Confirm.svelte';
  import Sample from './Sample.svelte';
  import Effects from './Effects.svelte';

  let {audio = $bindable(),models,defaults,onModels,onDraft}: {
    audio:Config['audio']; models?:Voice[]; defaults:Profile; onModels:()=>void; onDraft:(edited?:boolean)=>void;
  } = $props();
  let selected = $state('');
  let names = $derived(Object.keys(audio.profiles ?? {}));
  let name = $derived(names.includes(selected) ? selected : names[0]);
  let creation = $state<Profile>();
  let profile = $derived(creation ?? audio.profiles?.[name]);
  const actions = [
    {key:'spCopy',icon:Copy},{key:'spRename',icon:Pencil},
    {key:'spRestore',icon:RotateCcw},{key:'delete',icon:Trash2},
  ] as const;
  let action = $state<'spNew'|typeof actions[number]['key']>();
  let draft = $state('');
  let target = $state('');
  let duplicate = $derived(names.includes(draft.trim()));
  let nameError = $derived(duplicate && (action !== 'spRename' || draft !== target));
  let invalid = $derived(!draft.trim() || duplicate || (!!creation && !validProfile(creation)));
  $effect(() => {
    if (creation) onDraft(!!draft || JSON.stringify(creation) !== JSON.stringify(defaults));
    return () => onDraft();
  });
  function cancel() {
    creation = undefined;
    action = undefined;
    draft = '';
    target = '';
  }
  let model = $derived(profileModel(models, profile));
  let voice = $derived(profileVoice(models, profile));
  let voiceUnavailable = $derived(
    profile?.style_id !== null && profile?.style_id !== undefined
    && models !== undefined && !voice);
  let speakers = $derived(model?.speakers.filter(s=>s.styles.some(v=>v.type === 'talk')) ?? []);
  let speaker = $derived(voice?.speaker ?? speakers.find(s=>s.styles.some(v=>v.id === profile?.style_id)) ?? speakers[0]);
  let styles = $derived(speaker?.styles.filter(v=>v.type === 'talk') ?? []);
  function choose(id: string) {
    if (!profile) return;
    profile.model = id;
    profile.style_id = models?.find(v=>v.uuid===id)?.speakers.flatMap(s=>s.styles).find(s=>s.type==='talk')?.id ?? null;
  }
  function apply() {
    if (action !== 'delete' && action !== 'spRestore' && invalid) return;
    const next = draft.trim();
    const profiles = {...audio.profiles};
    const source = profiles[target];
    if (action === 'delete' || action === 'spRename') {
      delete profiles[target];
      for (const key of ['word_profile','sentence_profile'] as const) {
        if (audio[key] === target) audio[key] = action === 'delete' ? null : next;
      }
    }
    if (action === 'delete') audio.profiles = profiles;
    else {
      const value = action === 'spRestore' && source
        ? {...defaults, model: source.model ?? null, style_id: source.style_id ?? null}
        : creation ?? source;
      if (!value) return;
      const result = action === 'spRestore' ? target : next;
      audio.profiles = {...profiles,[result]:$state.snapshot(value)};
      selected = result;
    }
    cancel();
  }
</script>

{#if !creation}
<div class="row">
  {#if profile}
    <select title={name} class="flex-1" aria-label={t('spName')} value={name} data-profile-select onchange={e=>selected=e.currentTarget.value}>
      {#each names as item (item)}<option value={item}>{item}</option>{/each}
    </select>
  {/if}
  <div class="flex items-center gap-1">
    <Button size="sm" variant="outline" data-profile="spNew" onclick={()=>{cancel(); creation=$state.snapshot(defaults); action='spNew'}}>{t('spNew')}</Button>
    {#if profile}
      {#each actions as item (item.key)}
        {#if item.key === 'spRestore'}<span class="bg-border mx-1 h-5 w-px"></span>{/if}
        <Button size="icon-sm" variant="ghost" data-profile={item.key} aria-label={t(item.key)} title={t(item.key)}
          onclick={()=>{target=name; action=item.key; draft=item.key === 'spRename'?name:''}}>
          <item.icon size={16}/>
        </Button>
      {/each}
    {/if}
  </div>
</div>
{/if}
{#if action === 'delete' || action === 'spRestore'}
  <Confirm title={action === 'spRestore' ? t('spRestoreTitle') : target}
    description={action === 'spRestore' ? target : t('spRemove')} label={t(action)}
    onAnswer={yes=>{if(yes) apply();else action=undefined}}/>
{:else if action}
  <form class="row" onsubmit={e=>{e.preventDefault();apply()}}>
    <input class="flex-1" aria-label={t('spName')} placeholder={t('spName')} bind:value={draft} aria-invalid={nameError} data-profile-name/>
    <Button size="sm" type="submit" data-profile-submit disabled={invalid}>{t(action)}</Button>
    <Button size="sm" type="button" variant="ghost" onclick={cancel}>{t('cancel')}</Button>
  </form>
  {#if nameError}<p class="notice error" role="alert">{t('spDuplicate')}</p>{/if}
{/if}
{#if profile}
  {#key creation ?? name}
    <section>
      <div class="fields">
        <label>{t('spVoice')}
          <select title={model?.name ?? profile.model ?? undefined} value={model?.uuid ?? profile.model ?? ''} data-field="voice" onchange={e=>choose(e.currentTarget.value)}>
            {#if !model}<option value={profile.model ?? ''} disabled>{profile.model ? t('spUnavailable')+' · '+profile.model:t('spSelect')}</option>{/if}
            {#each models ?? [] as v (v.uuid)}<option value={v.uuid}>{v.name}</option>{/each}
          </select>
        </label>
        {#if speakers.length>1}
          <label>{t('spSpeaker')}
            <select value={speaker.uuid} data-field="speaker" onchange={e=>{if(profile)profile.style_id=speakers.find(s=>s.uuid===e.currentTarget.value)?.styles.find(v=>v.type==='talk')?.id ?? null}}>
              {#each speakers as s (s.uuid)}<option value={s.uuid}>{s.name}</option>{/each}
            </select>
          </label>
        {/if}
        <label>{t('spStyle')}
          <select bind:value={profile.style_id} data-field="style">
            {#if !styles.some(s=>s.id===profile?.style_id)}<option disabled value={profile.style_id}>{t('spUnavailable')} {profile.style_id ?? ''}</option>{/if}
            {#each styles as s (s.id)}<option value={s.id}>{s.name}</option>{/each}
          </select>
        </label>
      </div>
      {#if !models?.length}<div><Button size="sm" variant="outline" onclick={onModels}>{t('spModels')}</Button></div>{/if}
      {#if voiceUnavailable}<p class="notice error" data-voice-warning>{t('spVoiceUnavailable')}</p>{/if}
      <Sample {profile} available={!voiceUnavailable && validProfile(profile)}/>
    </section>
    <Effects bind:profile {defaults}/>
  {/key}
{/if}
