type Message = { ru: string; en?: string; 'zh-Hans'?: string };
type Parameters = Record<string, string | number>;

export function formatter(language: string) {
  const locale = language === 'ru' || language === 'zh-Hans' ? language : 'en';
  const numbers = new Intl.NumberFormat(locale, { maximumFractionDigits: 20 });
  return (item: Message, args: Parameters = {}) => {
    const template = item[locale] || item.en || item.ru;
    // Та же грамматика имени параметра, что в Python-проверке каталогов.
    return template.replace(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (literal, name: string) => {
      const value = args[name];
      // Пропущенный аргумент оставляет исходный литерал: `undefined` не показывается.
      if (value === undefined) return literal;
      return typeof value === 'number' ? numbers.format(value) : String(value);
    });
  };
}
