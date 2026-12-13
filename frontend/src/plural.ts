export const plural = (count: number, noun: string, pluralNoun = `${noun}s`) =>
  `${count.toLocaleString()} ${count === 1 ? noun : pluralNoun}`
