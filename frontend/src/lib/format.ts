type Message = { ru: string; en?: string; 'zh-Hans'?: string };
type Parameters = Record<string, string | number>;

export function formatter(language: string) {
  const locale = language === 'ru' || language === 'zh-Hans' ? language : 'en';
  const numbers = new Intl.NumberFormat(locale, { maximumFractionDigits: 20 });
  return (item: Message, args: Parameters = {}) => {
    const template = item[locale] || item.en || item.ru;
    return template.replace(/\{(\w+)\}/g, (_, name: string) => {
      const value = args[name];
      return typeof value === 'number' ? numbers.format(value) : value;
    });
  };
}
