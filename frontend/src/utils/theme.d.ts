export type Theme = 'light' | 'dark'
export function getPreferredTheme(): Theme
export function applyTheme(theme: Theme): Theme
export function initTheme(): Theme
