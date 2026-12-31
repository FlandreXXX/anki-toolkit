import type { Profile, Voice } from './bridge';

/** Модель, от которой зависит профиль: явный UUID или единственная модель со стилем. */
export function profileModel(models: Voice[] | undefined, profile: Profile | null | undefined) {
  if (!profile || !models) return undefined;
  if (profile.model) return models.find(model => model.uuid === profile.model);
  if (profile.style_id === null || profile.style_id === undefined) return undefined;
  const matches = models.filter(model =>
    model.speakers.some(speaker =>
      speaker.styles.some(style => style.type === 'talk' && style.id === profile.style_id)));
  return matches.length === 1 ? matches[0] : undefined;
}

export type ResolvedVoice = {
  model: Voice;
  speaker: Voice['speakers'][number];
  style: Voice['speakers'][number]['styles'][number];
};

/** Голос, однозначный для синтеза: единственное совпадение стиля и модели. */
export function profileVoice(
  models: Voice[] | undefined,
  profile: Profile | null | undefined,
): ResolvedVoice | undefined {
  if (!profile || !models || profile.style_id === null || profile.style_id === undefined)
    return undefined;
  const matches = models.flatMap(model =>
    model.speakers.flatMap(speaker =>
      speaker.styles
        .filter(style => style.type === 'talk' && style.id === profile.style_id)
        .map(style => ({model,speaker,style}))));
  if (matches.length !== 1) return undefined;
  if (profile.model && matches[0].model.uuid !== profile.model) return undefined;
  return matches[0];
}

export function profileUsesModel(
  models: Voice[] | undefined,
  profile: Profile | null | undefined,
  id: string,
) {
  return profileModel(models, profile)?.uuid === id;
}
