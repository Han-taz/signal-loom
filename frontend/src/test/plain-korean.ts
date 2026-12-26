/**
 * Finds text on a Korean screen that was written for a program or for an English reader.
 * `render-app.tsx` runs it on every state that any screen test reaches, and check-layout.mjs on the built app.
 *
 * Put `data-code` on text that the owner has to type or copy exactly, such as formula words.
 * Put `data-original` on words quoted from outside, such as the title of an article.
 */
export function rawTextIn(root: Element): string[] {
  const RULES: readonly [name: string, pattern: RegExp][] = [
    ["code", /\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/],
    ["code", /\b[a-z]+(?:-[a-z0-9]+)*-[0-9a-f]{8,}\b/],
    ["enum value", /\b[A-Z]{2,}(?:_[A-Z0-9]+)+\b/],
    ["symbol key", /\b(?:KRX|NXT|NASDAQ|NYSE|AMEX):[A-Z0-9.]+/],
    ["time zone", /\bUTC\b/],
    ["timestamp", /\d{4}-\d\d-\d\dT\d\d:\d\d/],
    ["broken value", /\bundefined\b|\bNaN\b|\[object |\$\{/],
    ["long decimal", /\d\.\d{7,}/],
    ["English sentence", /^[^가-힣]*\b[A-Za-z][a-z']+(?: [A-Za-z][a-z']+){3,}[^가-힣]*$/],
  ];
  // The chat quotes what its tools were asked and what the web says. React Flow shows its own English
  // help for one render, before it reads ours.
  const SKIP = "script, style, code, textarea, [data-code], [data-original], #pane-panel-ai, [id^=react-flow__]";
  const place = (element: Element | null) => element ? `${element.closest("[data-testid]")?.getAttribute("data-testid") ?? ""} <${element.tagName.toLowerCase()}>` : "?";
  const found = new Set<string>();
  const check = (text: string, element: Element | null) => {
    if (!text.trim() || element?.closest(SKIP)) return;
    for (const [name, pattern] of RULES) {
      const match = pattern.exec(text);
      if (match) found.add(`${name}: “${match[0].trim().slice(0, 80)}” in “${text.trim().slice(0, 160)}” at ${place(element)}`);
    }
  };
  const walker = document.createTreeWalker(root, 4);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) check(node.nodeValue ?? "", node.parentElement);
  for (const element of [root, ...root.querySelectorAll("[title], [aria-label], [placeholder], [alt]")]) {
    for (const name of ["title", "aria-label", "placeholder", "alt"]) check(element.getAttribute(name) ?? "", element);
  }
  return [...found];
}

const seen = new Set<string>();

/** Checks every state the page goes through while a Korean test runs. `test-setup.ts` fails the test for what it finds. */
export function watchForRawText(): void {
  const scan = () => { if (typeof document !== "undefined" && document.documentElement.lang !== "en") rawTextIn(document.body).forEach((item) => seen.add(item)); };
  new MutationObserver(scan).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["title", "aria-label", "placeholder", "alt"] });
}

/** What was found since the last call. */
export function takeRawText(): string[] {
  const found = [...seen];
  seen.clear();
  return found;
}
