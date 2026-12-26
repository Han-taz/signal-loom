export const STORAGE_THEME_KEY = "signalloom.theme";
export const STORAGE_PALETTE_KEY = "signalloom.market_palette";

/**
 * Runs in <head> before the first paint, so a saved theme never flashes. ThemeProvider applies the
 * same rules after hydration. Not a client module: the root layout needs the string itself.
 */
export const THEME_SCRIPT = `(function(){var d=document.documentElement,t,p;try{t=localStorage.getItem("${STORAGE_THEME_KEY}");p=localStorage.getItem("${STORAGE_PALETTE_KEY}")}catch(e){}
d.dataset.theme=t==="light"||t==="dark"?t:matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light";d.dataset.marketPalette=p==="global"?"global":"kr"})()`;
