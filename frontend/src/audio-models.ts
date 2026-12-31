import type { Profile, Voice } from './bridge';

/** Однозначно сопоставленная модель голоса по UUID или стилю разговора. */
export function profileVoice(models: Voice[] | undefined, profile: Profile | null | undefined) {
  if (!profile || !models) return undefined;
  if (profile.model) return models.find(model => model.uuid === profile.model);
  if (profile.style_id === null || profile.style_id === undefined) return undefined;
  const matches = models.filter(model =>
    model.speakers.some(speaker =>
      speaker.styles.some(style => style.type === 'talk' && style.id === profile.style_id)));
  return matches.length === 1 ? matches[0] : undefined;
}

export function profileUsesModel(
  models: Voice[] | undefined,
  profile: Profile | null | undefined,
  id: string,
) {
  return profileVoice(models, profile)?.uuid === id;
}
