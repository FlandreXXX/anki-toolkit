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

function uniqueVoice(
  models: Voice[],
  model: string | null | undefined,
  styleId: number | null | undefined,
): ResolvedVoice | undefined {
  if (styleId === null || styleId === undefined) return undefined;
  const matches = models.flatMap(item =>
    item.speakers.flatMap(speaker =>
      speaker.styles
        .filter(style => style.type === 'talk' && style.id === styleId)
        .map(style => ({model:item,speaker,style}))));
  if (matches.length !== 1) return undefined;
  if (model && matches[0].model.uuid !== model) return undefined;
  return matches[0];
}

/** Голос, однозначный для синтеза: единственное совпадение стиля и модели. */
export function profileVoice(
  models: Voice[] | undefined,
  profile: Profile | null | undefined,
): ResolvedVoice | undefined {
  if (!profile || !models) return undefined;
  return uniqueVoice(models, profile.model, profile.style_id);
}

/** Первый однозначный разговорный стиль модели для предпросмотра из каталога. */
export function modelVoice(
  models: Voice[] | undefined,
  model: Voice,
): ResolvedVoice | undefined {
  if (!models) return undefined;
  for (const speaker of model.speakers) {
    for (const style of speaker.styles) {
      if (style.type !== 'talk') continue;
      const voice = uniqueVoice(models, model.uuid, style.id);
      if (voice) return voice;
    }
  }
  return undefined;
}

export function profileUsesModel(
  models: Voice[] | undefined,
  profile: Profile | null | undefined,
  id: string,
) {
  return profileModel(models, profile)?.uuid === id;
}
