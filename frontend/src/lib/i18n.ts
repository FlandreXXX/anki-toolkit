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
