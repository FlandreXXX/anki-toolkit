import type { Unit } from '../bridge';
import { formatter } from './format';
import messages from '../../../src/anki_toolkit/anki/messages.json';

const language = document.querySelector<HTMLMetaElement>('meta[name="anki-toolkit-locale"]')?.content;
export const locale = language === 'ru' || language === 'zh-Hans' ? language : 'en';
document.documentElement.lang = locale;
export const plural = new Intl.PluralRules(locale);
const format = formatter(locale);

export function t(key: keyof typeof messages, args?: Record<string, string | number>) {
  return format(messages[key], args);
}

/** Форма единицы по числу: единственный владелец склонений для прогресса и размеров. */
export function unit(unit: Unit, total: number) {
  switch (plural.select(total)) {
    case 'one': return t(`${unit}One`);
    case 'few': return t(`${unit}Few`);
    default: return t(unit);
  }
}
